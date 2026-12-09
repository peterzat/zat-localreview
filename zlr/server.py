"""llama-server lifecycle: argv construction, start, readiness, stop.

The server listens on a Unix domain socket only (no TCP port, no network
exposure), in a 0700 directory under $XDG_RUNTIME_DIR. One server per user.
It is started on demand by the first review and left running; with
--sleep-idle-seconds it unloads the model (frees VRAM) after idling and
reloads from the page cache on the next request.
"""

import fcntl
import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path

from . import client

REPO = Path(__file__).resolve().parent.parent
DEFAULT_BIN = REPO / "vendor" / "llama.cpp" / "build-cuda" / "bin" / "llama-server"


def _check_private_dir(d):
    """lstat, so a symlink planted in place of d is refused, not followed."""
    st = os.lstat(d)
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()
            or (st.st_mode & 0o077)):
        raise RuntimeError(f"{d} must be a directory owned by you with mode 0700")


def runtime_dir():
    """$XDG_RUNTIME_DIR/zat-localreview, or, without a login session, the
    same under ~/.cache/zat-localreview-run: a fixed name in shared /tmp
    could be created first by another user to make every review fail."""
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        base = Path(xdg)
    else:
        cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
        base = Path(cache) / "zat-localreview-run"
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        _check_private_dir(base)
    d = base / "zat-localreview"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_private_dir(d)
    return d


def server_bin():
    return Path(os.environ.get("ZLR_LLAMA_SERVER") or DEFAULT_BIN)


def build_argv(profile, sock, binary=None, sleep_idle=None, log_file=None):
    """Full llama-server command line for a resolved profile.

    profile keys: model (path), draft (path or None), ctx (total KV tokens,
    shared across slots), slots, args (extra flags).
    """
    argv = [str(binary or server_bin()),
            "-m", profile["model"],
            "--host", str(sock), "--port", "8080",
            "-c", str(profile["ctx"]),
            "-np", str(profile["slots"]), "--kv-unified",
            "-fa", "on", "--jinja", "--no-webui",
            # The card is headless, and review.py loads only onto a card that
            # is essentially free (zlr/gpu.py): keep 512 MiB free instead of
            # fit's default 1 GiB, which pushed MoE experts to host RAM.
            "--fit-target", "512",
            "--alias", profile["name"]]
    if profile.get("draft"):
        # Explicit type: the auto-detected path aborts on the Gemma 4 MTP
        # sidecar in llama.cpp fac2b15 (GGML_ASSERT embd_state).
        argv += ["-md", profile["draft"],
                 "--spec-type", profile.get("spec_type", "draft-mtp")]
    if sleep_idle:
        argv += ["--sleep-idle-seconds", str(sleep_idle)]
    if log_file:
        argv += ["--log-file", str(log_file)]
    argv += list(profile.get("args", []))
    return argv


def log_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


# An error line in llama-server's log ("0.04.408.792 E message"; an indented
# message continues the line before it), or ggml_abort's "file:line: message",
# which reaches the log without a timestamp.
_ERROR_LINE = re.compile(r"^\d+(?:\.\d+)+ E (\S.*)$|^/\S+:\d+: (\S.*)$")


def last_error(log_path, offset=0, limit=256 * 1024):
    """The error line most telling of why llama-server failed, from what it
    logged after byte offset: the last that reports running out of memory,
    else the last error line; None when there is none. The line that comes
    last is usually a consequence ("exiting due to model loading error"),
    and out of memory is the failure this card sees."""
    try:
        with open(log_path, "rb") as f:
            f.seek(max(offset, log_size(log_path) - limit))
            text = f.read().decode(errors="replace")
    except OSError:
        return None
    errors = []
    for line in text.splitlines():
        m = _ERROR_LINE.match(line.strip())
        # --fit probes the draft model with a context that is expected to fail.
        if m and "this warning is normal" not in line:
            errors.append(m.group(1) or m.group(2))
    oom = [e for e in errors if "out of memory" in e]
    pick = (oom or errors or [None])[-1]
    return pick and " ".join(pick.split())[:200]


def wait_ready(sock, proc=None, timeout=300.0, poll=0.25, log_path=None, log_offset=0):
    """Return once the server answers /health. Raises RuntimeError if proc
    exits first (quoting the error it logged to log_path after log_offset)
    or after timeout seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            why = last_error(log_path, log_offset) if log_path else None
            raise RuntimeError(f"llama-server exited with status {proc.returncode}"
                               + (f": {why}" if why else ""))
        if client.health(sock) == "ok":
            return
        time.sleep(poll)
    raise RuntimeError(f"llama-server not ready after {timeout:.0f}s")


def start(profile, sock, log_path, detach=False, sleep_idle=None):
    """Launch llama-server. detach=True puts it in its own session so it
    outlives the review that started it."""
    sock = Path(sock)
    if sock.exists():
        sock.unlink()
    argv = build_argv(profile, sock, sleep_idle=sleep_idle)
    log = open(log_path, "ab")
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=log, start_new_session=detach,
                                close_fds=True)
    finally:
        log.close()
    return proc


def stop(proc, timeout=30.0):
    if proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


class Lock:
    """flock on a file in the runtime dir; serializes server startup."""

    def __init__(self, path, timeout):
        self.path, self.timeout, self.fd = Path(path), timeout, None

    def __enter__(self):
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(self.fd)
                    self.fd = None
                    raise TimeoutError(f"lock {self.path} held too long")
                time.sleep(0.1)

    def __exit__(self, *exc):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None
