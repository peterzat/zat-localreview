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
FAKE_SMI_DIR = REPO / "tests" / "fake-nvidia-smi"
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
    # The fake nvidia-smi reports an idle card unless a test says otherwise,
    # so these tests never depend on the real GPU's state.
    e = dict(os.environ, XDG_RUNTIME_DIR=str(run), HF_HUB_CACHE=str(hub),
             ZLR_LLAMA_SERVER=str(FAKE), ZLR_PROFILE="test-fake",
             PYTHONPATH=str(REPO), FAKE_SMI_LOG=str(tmp_path / "smi.log"),
             PATH=f"{FAKE_SMI_DIR}:{os.environ.get('PATH', '')}")
    for k in ("ZLR_MIN_FREE_MIB", "ZLR_DEADLINE", "ZLR_MODE", "FAKE_MODE",
              "FAKE_SLEEPING", "FAKE_SMI_FREE", "FAKE_SMI_APPS", "FAKE_SMI_FAIL"):
        e.pop(k, None)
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


def server_pid(e):
    pidfile = Path(e["XDG_RUNTIME_DIR"]) / "zat-localreview" / "server.pid"
    return int(pidfile.read_text().split()[0]) if pidfile.exists() else None


def smi_calls(tmp):
    log = tmp / "smi.log"
    return log.read_text().splitlines() if log.exists() else []


BUSY = dict(FAKE_SMI_FREE="5000",
            FAKE_SMI_APPS="4242,/home/u/private-proj/.venv/bin/python,8192;"
                          "77,llama-server,198")


def test_busy_gpu_skips_without_loading(env):
    e, tmp = env
    p, _ = run_review(e, tmp, **BUSY)
    assert p.returncode == 0, p.stderr
    assert p.stdout == ""
    assert ("[local] GPU busy: 5000 MiB free, test-fake needs 19800 MiB; skipping. "
            "On the card: 4242 python 8192 MiB, 77 llama-server 198 MiB") in p.stderr
    assert "private-proj" not in p.stderr  # names only, no paths
    assert server_pid(e) is None and "started" not in p.stderr


def test_min_free_is_configurable(env):
    e, tmp = env
    p, _ = run_review(e, tmp, ZLR_MIN_FREE_MIB="6000", **BUSY)
    assert "test-fake needs 6000 MiB; skipping" in p.stderr
    p, _ = run_review(e, tmp, ZLR_MIN_FREE_MIB="4000", **BUSY)
    assert p.returncode == 0 and p.stdout.startswith("[WARN] "), p.stderr


def test_min_free_zero_turns_the_check_off(env):
    e, tmp = env
    p, _ = run_review(e, tmp, ZLR_MIN_FREE_MIB="0", **BUSY)
    assert p.returncode == 0 and p.stdout.startswith("[WARN] "), p.stderr
    assert smi_calls(tmp) == []


def test_without_nvidia_smi_loads_anyway(env):
    e, tmp = env
    empty = tmp / "emptybin"
    empty.mkdir()
    p, _ = run_review(e, tmp, PATH=str(empty))
    assert p.returncode == 0, p.stderr
    assert "[local] cannot read free VRAM (nvidia-smi not found); loading without the check" in p.stderr
    assert p.stdout.startswith("[WARN] ")


def test_nvidia_smi_failure_loads_anyway(env):
    e, tmp = env
    p, _ = run_review(e, tmp, FAKE_SMI_FAIL="9")
    assert p.returncode == 0, p.stderr
    assert ("[local] cannot read free VRAM (nvidia-smi exited with status 9: "
            "Failed to initialize NVML") in p.stderr
    assert p.stdout.startswith("[WARN] ")


def test_awake_server_needs_no_check(env):
    e, tmp = env
    run_review(e, tmp)
    (tmp / "smi.log").unlink()
    p, _ = run_review(e, tmp, **BUSY)
    assert p.stdout.startswith("[WARN] "), p.stderr
    assert "GPU busy" not in p.stderr
    assert smi_calls(tmp) == []


def test_sleeping_server_checked_before_it_wakes(env):
    e, tmp = env
    p, _ = run_review(e, tmp, FAKE_SLEEPING="1")
    assert p.stdout.startswith("[WARN] "), p.stderr
    pid = server_pid(e)
    p, _ = run_review(e, tmp, FAKE_SLEEPING="1", FAKE_SMI_FREE="5000",
                      FAKE_SMI_APPS=f"4242,python,14000;{pid},llama-server,188")
    assert p.returncode == 0 and p.stdout == ""
    assert ("[local] GPU busy: 5188 MiB free with the sleeping server's 188, "
            "test-fake needs 19800 MiB; skipping. On the card: 4242 python 14000 MiB, "
            f"{pid} llama-server 188 MiB") in p.stderr
    # Skipping leaves the sleeping server for the next review.
    assert server_pid(e) == pid
    assert Path(f"/proc/{pid}/comm").read_text().strip() == "llama-server"


def test_sleeping_server_counts_its_own_memory_as_free(env):
    e, tmp = env
    run_review(e, tmp, FAKE_SLEEPING="1")
    pid = server_pid(e)
    # 19,700 free plus the sleeping server's 188 clears 19,800; another
    # process's 188 would not.
    p, _ = run_review(e, tmp, FAKE_SLEEPING="1", FAKE_SMI_FREE="19700",
                      FAKE_SMI_APPS=f"{pid},llama-server,188")
    assert p.stdout.startswith("[WARN] "), p.stderr
    p, _ = run_review(e, tmp, FAKE_SLEEPING="1", FAKE_SMI_FREE="19700",
                      FAKE_SMI_APPS="4242,python,188")
    assert "GPU busy: 19700 MiB free, test-fake needs 19800 MiB" in p.stderr


def test_load_failure_quotes_the_server_log(env):
    e, tmp = env
    log = Path(e["XDG_RUNTIME_DIR"]) / "zat-localreview" / "server.log"
    log.parent.mkdir(mode=0o700)
    # An earlier server's error must not be blamed for this load.
    log.write_text("1.00.000.000 E CUDA error: out of memory (an older run)\n")
    p, _ = run_review(e, tmp, FAKE_MODE="loadoom")
    assert p.returncode == 0 and p.stdout == ""
    assert ("[local] review failed: RuntimeError: llama-server exited with status 1: "
            "ggml_backend_cuda_buffer_type_alloc_buffer: allocating 132.17 MiB on device 0: "
            "cudaMalloc failed: out of memory\n") in p.stderr


def test_server_death_mid_review_is_partial(env):
    e, tmp = env
    p, _ = run_review(e, tmp, FAKE_MODE="die")
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip() == "[WARN] src/a.py:1 -- fake finding"
    status = [l for l in p.stderr.splitlines() if "local inference" in l]
    assert len(status) == 1, p.stderr
    assert ", PARTIAL: 1 of 2 chunks failed (server exited: CUDA error: out of memory)" in status[0]


def test_server_death_before_any_chunk_says_why(env):
    e, tmp = env
    # One file only: its chunk is the one that kills the server.
    (tmp / "input.txt").write_text(DIFF[DIFF.index("diff --git a/src/b.py"):])
    p, _ = run_review(e, tmp, FAKE_MODE="die", FAKE_SLEEP="0")
    assert p.returncode == 0 and p.stdout == ""
    assert ("no chunk was reviewed: 1 of 1 chunks failed (server exited: "
            "CUDA error: out of memory); skipping") in p.stderr


def test_server_death_on_wake_says_why(env):
    e, tmp = env
    p, _ = run_review(e, tmp, FAKE_MODE="wakeoom")
    assert p.returncode == 0 and p.stdout == ""
    assert "[local] review failed: RemoteDisconnected" in p.stderr
    assert p.stderr.rstrip().endswith(
        "(server exited: ggml_backend_cuda_buffer_type_alloc_buffer: allocating 9000.00 MiB "
        "on device 0: cudaMalloc failed: out of memory)"), p.stderr


def test_dead_child_server_is_not_alive():
    import review
    p = subprocess.Popen([str(FAKE), "--host", "/nonexistent/sock"],
                         env=dict(os.environ, FAKE_MODE="hang", FAKE_SLEEP="30"))
    try:
        assert review.pid_alive(p.pid)
        os.kill(p.pid, signal.SIGKILL)
        # Not reaped yet: a zombie that still carries the name llama-server.
        for _ in range(50):
            if " Z " in Path(f"/proc/{p.pid}/stat").read_text():
                break
            time.sleep(0.1)
        assert not review.pid_alive(p.pid)
    finally:
        p.kill()
        p.wait()
