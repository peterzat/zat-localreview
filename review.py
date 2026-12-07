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
to stop it outright.

Environment:
  ZLR_PROFILE      model profile (default: see DEFAULT_PROFILE)
  ZLR_MODE         reasoning mode for the profile (default: profile's first)
  ZLR_DEADLINE     seconds before review.py returns what it has (default 270;
                   review-external.sh kills the provider at 300)
  ZLR_SLEEP_IDLE   idle seconds before the server unloads the model (1800)
"""

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from zlr import client, context, findings, profiles, reviewer, server  # noqa: E402

DEFAULT_PROFILE = "gemma4-union3"  # zlr/profiles.py; chosen by the December 2026 bakeoff
TAG = "[local]"
START_TIMEOUT = 120.0


def status(msg):
    print(f"{TAG} {msg}", file=sys.stderr, flush=True)


def env_number(name, default, cast=float):
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        val = cast(raw)
    except ValueError:
        status(f"ignoring {name}={raw!r}: not a number")
        return default
    if val <= 0:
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
    signalled on the strength of a stale pidfile."""
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip() == "llama-server"
    except OSError:
        return False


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


def ensure_server(prof, deadline=None):
    """Return the socket path of a server running prof, starting one if
    needed. Holds a lock so concurrent reviews start at most one server.
    Every wait ends by the review deadline, so a wedged load costs the
    review its local findings, not zat.env's whole provider timeout."""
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
            return sock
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
                return sock
            except RuntimeError:
                if wait < START_TIMEOUT:
                    # The deadline, not a stall, ended the wait: leave the
                    # load running for the next review.
                    raise
                status("server is not answering; restarting it")
                signal_and_wait(pid, 9)
        sleep_idle = int(env_number("ZLR_SLEEP_IDLE", 1800, int))
        t0 = time.monotonic()
        proc = server.start(prof, sock, rd / "server.log", detach=True,
                            sleep_idle=sleep_idle)
        pidfile.write_text(f"{proc.pid} {prof['name']}\n")
        server.wait_ready(sock, proc, timeout=left())
        status(f"started {prof['name']} in {time.monotonic() - t0:.1f}s")
        return sock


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

    try:
        sock = ensure_server(prof, deadline)
        # zat.env runs the reviewer from the repo under review, so the
        # working tree holds the diff's new side; context.add checks that
        # before using it (an `external` range may not match).
        result = reviewer.review(str(sock), prof, system_prompt, user_input,
                                 deadline=deadline,
                                 read_file=context.working_tree_reader(os.getcwd()))
    except Exception as e:  # fail-open: any failure costs only local findings
        status(f"review failed: {type(e).__name__}: {str(e)[:300]}")
        return 0

    for note in result["notes"]:
        status(note)
    if all(c["finish"] == "not-run" for c in result["chunks"]):
        # Nothing was reviewed (no chunk fit, every chunk failed, or the
        # deadline came first): a clean verdict here would be false.
        status(f"{prof['name']} -- no chunk was reviewed, skipping")
        return finish(result["complete"])
    found = result["findings"]
    print(findings.render(found), flush=True)
    gen = sum(c["completion_tokens"] or 0 for c in result["chunks"])
    status(f"{prof['name']} ({prof['mode']}) -- {len(result['chunks'])} chunks, "
           f"{gen} tokens out, {time.monotonic() - t_start:.1f}s"
           f"{'' if result['complete'] else ', PARTIAL'} -- local inference -- $0.00")
    return finish(result["complete"])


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
