#!/usr/bin/env python3
"""Local code reviewer for zat.env's review-external.sh.

Contract (unchanged from qwen-2.5-localreview, so call_local works as is):

    <venv>/bin/python3 review.py --system SYSTEM_FILE --input INPUT_FILE

  stdout  finding lines, "[SEVERITY] file:line -- description", or exactly
          "No issues found."
  stderr  status lines, prefixed "[local]"
  exit    0 always (fail-open); a failure costs the local findings, never
          the review

The model runs in a llama-server started on first use and left running on a
Unix socket in $XDG_RUNTIME_DIR/zat-localreview/. It unloads the model after
ZLR_SLEEP_IDLE seconds idle and reloads on the next review. Run ./gpu-release
to stop it outright. Before the model loads (a new server, or a sleeping one
about to wake), review.py reads free VRAM with nvidia-smi and, when another
process holds enough of the card that the load would be unreliable, skips
with a status line naming the processes on the card.

Environment:
  ZLR_PROFILE      model profile (default: see DEFAULT_PROFILE)
  ZLR_MODE         reasoning mode for the profile (default: profile's first)
  ZLR_DEADLINE     seconds before review.py returns what it has (default 270;
                   review-external.sh kills the provider at 300)
  ZLR_SLEEP_IDLE   idle seconds before the server unloads the model (1800)
  ZLR_MIN_FREE_MIB free VRAM (MiB) the model needs before it loads (default
                   19800); below it the review is skipped; 0 turns the
                   check off
"""

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from zlr import client, context, findings, gpu, profiles, reviewer, server  # noqa: E402

DEFAULT_PROFILE = "gemma4-union3"  # zlr/profiles.py; chosen by the December 2026 bakeoff
TAG = "[local]"
START_TIMEOUT = 120.0
# Free VRAM the default profile needs before it loads. The 20 GB card shows
# 20,019 MiB free when idle. Measured December 2026 with another process
# holding memory, loads at 19,799 MiB free and above succeeded, and loads at
# 19,747, 19,727 and 19,697 failed. See README, "Sharing the GPU".
DEFAULT_MIN_FREE_MIB = 19800


def status(msg):
    print(f"{TAG} {msg}", file=sys.stderr, flush=True)


def env_number(name, default, cast=float, allow_zero=False):
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        val = cast(raw)
    except ValueError:
        status(f"ignoring {name}={raw!r}: not a number")
        return default
    if val < 0 or (val == 0 and not allow_zero):
        status(f"ignoring {name}={raw!r}: must be positive")
        return default
    return val


def read_pidfile(path):
    try:
        pid_s, name = path.read_text().split(maxsplit=1)
        return int(pid_s), name.strip()
    except (OSError, ValueError):
        return None, None


def pid_alive(pid):
    """True only for a live llama-server: a recycled PID must never be
    signalled on the strength of a stale pidfile. A server that died as this
    process's child keeps its name as a zombie until reaped; that is not
    alive either."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(errors="replace")
    except OSError:
        return False
    # "pid (comm) state ...", where comm may itself hold ") ".
    comm, _, rest = stat.partition(" (")[2].rpartition(") ")
    return comm == "llama-server" and rest[:1] not in ("Z", "X")


def signal_and_wait(pid, sig, polls=100):
    """Send sig to pid and poll up to polls * 0.1 s for it to exit. A pid
    that is already gone counts as exited."""
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        return True
    for _ in range(polls):
        if not pid_alive(pid):
            return True
        time.sleep(0.1)
    return False


class GpuBusy(Exception):
    """Too little free VRAM to load the model reliably: skip the review."""


def check_vram(prof, sleeping_pid=None):
    """Raise GpuBusy when the card has less free memory than the model
    needs. Measured December 2026, a load beside another process's memory
    can succeed, crash mid-review or fail outright, depending on how much
    it holds, so anything short of an essentially free card is a skip.
    Memory held by sleeping_pid, a sleeping server about to wake, counts as
    free: it is that server's own (about 190 MiB). Without nvidia-smi the
    load goes ahead, as before the check existed."""
    need = int(env_number("ZLR_MIN_FREE_MIB", DEFAULT_MIN_FREE_MIB, int, allow_zero=True))
    if need == 0:
        return
    try:
        free = gpu.free_mib()
    except gpu.QueryError as e:
        status(f"cannot read free VRAM ({e}); loading without the check")
        return
    apps, own = None, 0
    if sleeping_pid is not None:
        try:
            apps = gpu.compute_apps()
        except gpu.QueryError:
            pass
        own = sum(mib or 0 for pid, _, mib in apps or [] if pid == sleeping_pid)
        free += own
    if free >= need:
        return
    if apps is None:
        try:
            apps = gpu.compute_apps()
        except gpu.QueryError as e:
            apps = e
    on_card = (f"unknown ({apps})" if isinstance(apps, Exception)
               else ", ".join(map(gpu.describe, apps)) or "no process listed")
    credit = f" with the sleeping server's {own}" if own else ""
    raise GpuBusy(f"GPU busy: {free} MiB free{credit}, {prof['name']} needs "
                  f"{need} MiB; skipping. On the card: {on_card}")


def ensure_server(prof, deadline=None):
    """Return (socket path, pid) of a server running prof, starting one if
    needed. Holds a lock so concurrent reviews start at most one server.
    Every wait ends by the review deadline, so a wedged load costs the
    review its local findings, not zat.env's whole provider timeout.
    Raises GpuBusy rather than load the model onto a busy card."""
    def left():
        if deadline is None:
            return START_TIMEOUT
        return max(1.0, min(START_TIMEOUT, deadline - time.monotonic()))

    rd = server.runtime_dir()
    sock, pidfile = rd / "llama.sock", rd / "server.pid"
    with server.Lock(rd / "start.lock", timeout=left()):
        pid, running = read_pidfile(pidfile)
        alive = pid is not None and pid_alive(pid)
        if alive and running == prof["name"] and client.health(sock) == "ok":
            # An awake server already holds its memory. A sleeping one holds
            # about 200 MiB and reloads the model on the next request.
            if client.sleeping(sock):
                check_vram(prof, sleeping_pid=pid)
            return sock, pid
        if alive and running != prof["name"]:
            status(f"replacing running server ({running}) with {prof['name']}")
            # The new server's --fit sizes by free VRAM at startup, so the old
            # one must be gone first.
            if not signal_and_wait(pid, 15):
                signal_and_wait(pid, 9)
        elif alive:
            # Alive but not answering: still loading, or wedged.
            wait = left()
            try:
                server.wait_ready(sock, timeout=wait)
                return sock, pid
            except RuntimeError:
                if wait < START_TIMEOUT:
                    # The deadline, not a stall, ended the wait: leave the
                    # load running for the next review.
                    raise
                status("server is not answering; restarting it")
                signal_and_wait(pid, 9)
        check_vram(prof)
        sleep_idle = int(env_number("ZLR_SLEEP_IDLE", 1800, int))
        log = rd / "server.log"
        offset = server.log_size(log)
        t0 = time.monotonic()
        proc = server.start(prof, sock, log, detach=True, sleep_idle=sleep_idle)
        pidfile.write_text(f"{proc.pid} {prof['name']}\n")
        server.wait_ready(sock, proc, timeout=left(), log_path=log, log_offset=offset)
        status(f"started {prof['name']} in {time.monotonic() - t0:.1f}s")
        return sock, proc.pid


def main():
    t_start = time.monotonic()
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--system", required=True)
    ap.add_argument("--input", required=True)
    try:
        args = ap.parse_args()
    except SystemExit:
        status("bad arguments, skipping")
        return 0

    try:
        system_prompt = Path(args.system).read_text(errors="replace")
        user_input = Path(args.input).read_text(errors="replace")
    except OSError as e:
        status(f"cannot read input: {e}")
        return 0
    if not user_input.strip():
        print(findings.NO_ISSUES)
        return 0

    deadline = t_start + env_number("ZLR_DEADLINE", 270.0)
    name = os.environ.get("ZLR_PROFILE") or DEFAULT_PROFILE
    try:
        prof = profiles.resolve(name, os.environ.get("ZLR_MODE") or None)
    except (KeyError, ValueError, FileNotFoundError) as e:
        status(f"profile {name!r} unusable ({e}); run setup.sh, skipping")
        return 0

    pid, log, log_offset = None, None, 0
    try:
        sock, pid = ensure_server(prof, deadline)
        log = sock.with_name("server.log")
        log_offset = server.log_size(log)
        # zat.env runs the reviewer from the repo under review, so the
        # working tree holds the diff's new side; context.add checks that
        # before using it (an `external` range may not match).
        result = reviewer.review(str(sock), prof, system_prompt, user_input,
                                 deadline=deadline,
                                 read_file=context.working_tree_reader(os.getcwd()))
    except GpuBusy as e:
        status(str(e))
        return 0
    except Exception as e:  # fail-open: any failure costs only local findings
        # A sleeping server reloads the model on the first request, so it
        # can die of a failed load here too.
        died = f" ({server_exit(log, log_offset)})" if log and not pid_alive(pid) else ""
        status(f"review failed: {type(e).__name__}: {str(e)[:300]}{died}")
        return 0

    for note in result["notes"]:
        status(note)
    why = ""
    if result["failed"]:
        why = f"{result['failed']} of {len(result['chunks'])} chunks failed"
        if not pid_alive(pid):
            why += f" ({server_exit(log, log_offset)})"
    if all(c["finish"] == "not-run" for c in result["chunks"]):
        # Nothing was reviewed (no chunk fit, every chunk failed, or the
        # deadline came first): a clean verdict here would be false.
        status(f"{prof['name']} -- no chunk was reviewed"
               f"{': ' + why + ';' if why else ','} skipping")
        return finish(result["complete"])
    found = result["findings"]
    print(findings.render(found), flush=True)
    gen = sum(c["completion_tokens"] or 0 for c in result["chunks"])
    # A failed chunk was not reviewed, so the verdict covers part of the diff.
    partial = ""
    if why:
        partial = f", PARTIAL: {why}"
    elif not result["complete"]:
        partial = ", PARTIAL"
    status(f"{prof['name']} ({prof['mode']}) -- {len(result['chunks'])} chunks, "
           f"{gen} tokens out, {time.monotonic() - t_start:.1f}s{partial}"
           f" -- local inference -- $0.00")
    return finish(result["complete"])


def server_exit(log, offset):
    """'server exited: <its last error>', from what it logged after offset."""
    err = server.last_error(log, offset)
    return f"server exited{': ' + err if err else ''}"


def finish(complete):
    """Exit status 0. After an incomplete review, abandoned request threads
    would hold the interpreter open until review-external.sh's timeout kills
    it, and a killed provider's stdout is discarded. Exit now instead;
    closing the sockets also tells llama-server to cancel the abandoned work."""
    if not complete:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
