"""review.py's contract with zat.env's call_local, against a fake server.

stdout carries only finding lines or "No issues found."; stderr carries
status; the exit code is always 0; and a review that would overrun its
deadline returns what it has, promptly, instead of being killed (a killed
provider's stdout is discarded by review-external.sh).
"""

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FAKE = REPO / "tests" / "fake-llama-server" / "llama-server"
CONSUMER = re.compile(r"^\[(BLOCK|WARN|NOTE)\] ")

DIFF = """=== COMMITS ===
abc123 add things

=== DIFF ===
diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@ -1,1 +1,2 @@
 x = 1
+y = eval(input())
diff --git a/src/b.py b/src/b.py
--- a/src/b.py
+++ b/src/b.py
@@ -1,1 +1,2 @@
 z = 1
+w = 2
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    hub = tmp_path / "hub"
    # A fake cached model file so the profile resolves.
    snap = hub / "models--fake--repo" / "snapshots" / "rev"
    snap.mkdir(parents=True)
    (snap / "m.gguf").write_text("x")
    (hub / "models--fake--repo" / "refs").mkdir()
    (hub / "models--fake--repo" / "refs" / "main").write_text("rev")
    e = dict(os.environ, XDG_RUNTIME_DIR=str(run), HF_HUB_CACHE=str(hub),
             ZLR_LLAMA_SERVER=str(FAKE), ZLR_PROFILE="test-fake",
             PYTHONPATH=str(REPO))
    (tmp_path / "system.txt").write_text("You are a reviewer.\n")
    (tmp_path / "input.txt").write_text(DIFF)
    yield e, tmp_path
    pidfile = run / "zat-localreview" / "server.pid"
    if pidfile.exists():
        try:
            os.kill(int(pidfile.read_text().split()[0]), signal.SIGKILL)
        except (OSError, ValueError):
            pass


def run_review(e, tmp, profile_extra="", **extra):
    env = dict(e, **extra)
    # Register the fake profile in-process via a sitecustomize shim.
    shim = tmp / "shim"
    shim.mkdir(exist_ok=True)
    (shim / "sitecustomize.py").write_text(
        "from zlr import profiles\n"
        "profiles.PROFILES['test-fake'] = {'model': ('fake/repo', 'm.gguf'),"
        " 'ctx': 32768, 'slots': 2, 'args': [], 'sampling': {}, 'modes': ['default']"
        + profile_extra + "}\n")
    env["PYTHONPATH"] = f"{shim}:{env['PYTHONPATH']}"
    t = time.monotonic()
    p = subprocess.run([sys.executable, str(REPO / "review.py"),
                        "--system", str(tmp / "system.txt"),
                        "--input", str(tmp / "input.txt")],
                       env=env, capture_output=True, text=True, timeout=120)
    return p, time.monotonic() - t


def test_findings_per_file(env):
    e, tmp = env
    p, _ = run_review(e, tmp)
    assert p.returncode == 0, p.stderr
    lines = p.stdout.strip().splitlines()
    assert lines == ["[WARN] src/a.py:1 -- fake finding",
                     "[WARN] src/b.py:1 -- fake finding"]
    assert "[local] test-fake" in p.stderr


def test_messy_output_normalized(env):
    e, tmp = env
    p, _ = run_review(e, tmp, FAKE_MODE="messy")
    assert p.returncode == 0
    assert all(CONSUMER.match(l) for l in p.stdout.strip().splitlines())
    assert p.stdout.count("fake finding") == 2


def test_server_reused_between_reviews(env):
    e, tmp = env
    run_review(e, tmp)
    p, _ = run_review(e, tmp)
    assert "started" not in p.stderr


def test_server_crash_fails_open(env):
    e, tmp = env
    p, _ = run_review(e, tmp, FAKE_MODE="crash")
    assert p.returncode == 0
    assert p.stdout == ""
    assert "[local] review failed" in p.stderr


def test_full_kv_cache_chunks_are_retried_alone(env):
    e, tmp = env
    p, _ = run_review(e, tmp, FAKE_MODE="kvfull")
    assert p.returncode == 0
    assert "retrying them one at a time" in p.stderr
    assert "A chunk failed" not in p.stderr
    assert p.stdout.startswith("[WARN] ")


def test_all_chunks_failed_is_not_clean(env):
    e, tmp = env
    p, _ = run_review(e, tmp, FAKE_MODE="error")
    assert p.returncode == 0
    assert p.stdout == ""
    assert "no chunk was reviewed" in p.stderr


def test_server_load_stops_at_deadline(env):
    e, tmp = env
    p, wall = run_review(e, tmp, FAKE_MODE="hang", FAKE_SLEEP="60", ZLR_DEADLINE="4")
    assert p.returncode == 0
    assert wall < 15, f"took {wall:.1f}s; the server wait ignored the deadline"
    assert p.stdout == ""
    assert "[local] review failed" in p.stderr


def test_loading_server_not_killed_at_deadline(env):
    e, tmp = env
    run_review(e, tmp, FAKE_MODE="hang", FAKE_SLEEP="60", ZLR_DEADLINE="4")
    pidfile = Path(e["XDG_RUNTIME_DIR"]) / "zat-localreview" / "server.pid"
    pid = int(pidfile.read_text().split()[0])
    p, _ = run_review(e, tmp, FAKE_MODE="hang", FAKE_SLEEP="60", ZLR_DEADLINE="4")
    assert p.returncode == 0
    assert p.stdout == ""
    assert "restarting" not in p.stderr
    assert Path(f"/proc/{pid}/comm").read_text().strip() == "llama-server"
    assert int(pidfile.read_text().split()[0]) == pid


def test_deadline_returns_partial_promptly(env):
    e, tmp = env
    p, wall = run_review(e, tmp, FAKE_MODE="slow", FAKE_SLEEP="30", ZLR_DEADLINE="4")
    assert p.returncode == 0
    assert wall < 15, f"took {wall:.1f}s; abandoned requests held the process"
    assert "Deadline reached" in p.stderr
    # No chunk finished, so there is no verdict to give, not a clean one.
    assert p.stdout == ""
    assert "no chunk was reviewed" in p.stderr


def test_no_room_for_input_is_not_clean(env):
    e, tmp = env
    # The fake tokenizer counts words; this leaves no budget in a 16k slot.
    (tmp / "system.txt").write_text("word " * 20000)
    p, _ = run_review(e, tmp)
    assert p.returncode == 0
    assert p.stdout == ""
    assert "no chunk was reviewed" in p.stderr


def test_non_utf8_input_exits_zero(env):
    e, tmp = env
    (tmp / "input.txt").write_bytes(DIFF.encode().replace(b"w = 2", b"w = '\xff\xfe'"))
    p, _ = run_review(e, tmp)
    assert p.returncode == 0, p.stderr
    assert p.stdout.startswith("[WARN] ")


def test_empty_input(env):
    e, tmp = env
    (tmp / "input.txt").write_text("  \n")
    p, _ = run_review(e, tmp)
    assert p.returncode == 0 and p.stdout.strip() == "No issues found."


def test_bad_args_exit_zero():
    p = subprocess.run([sys.executable, str(REPO / "review.py"), "--bogus"],
                       capture_output=True, text=True)
    assert p.returncode == 0 and p.stdout == ""


def test_missing_model_fails_open(env):
    e, tmp = env
    p, _ = run_review(e, tmp, HF_HUB_CACHE=str(tmp / "nowhere"))
    assert p.returncode == 0 and p.stdout == ""
    assert "unusable" in p.stderr


def test_samples_merged_by_vote(env):
    e, tmp = env
    p, _ = run_review(e, tmp, profile_extra=", 'ctx': 65536, 'slots': 4, 'samples': 3, 'vote': 2",
                      FAKE_MODE="vote")
    assert p.returncode == 0, p.stderr
    lines = p.stdout.strip().splitlines()
    assert lines == ["[WARN] src/a.py:1 -- fake finding",
                     "[WARN] src/b.py:1 -- fake finding"], p.stdout + p.stderr
