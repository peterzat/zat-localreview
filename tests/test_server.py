import os
import subprocess
from pathlib import Path

import pytest

from zlr import server

REPO = Path(__file__).resolve().parent.parent


def test_runtime_dir_under_xdg(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    d = server.runtime_dir()
    assert d == run / "zat-localreview"
    assert d.stat().st_mode & 0o777 == 0o700


def test_fallback_is_private_and_under_the_cache(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    d = server.runtime_dir()
    assert d == tmp_path / "cache" / "zat-localreview-run" / "zat-localreview"
    for p in (d, d.parent):
        assert p.stat().st_mode & 0o777 == 0o700


def test_fallback_refuses_a_symlink_or_open_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    os.symlink(elsewhere, cache / "zat-localreview-run")
    with pytest.raises(RuntimeError):
        server.runtime_dir()
    os.unlink(cache / "zat-localreview-run")
    (cache / "zat-localreview-run").mkdir(mode=0o755)
    os.chmod(cache / "zat-localreview-run", 0o755)
    with pytest.raises(RuntimeError):
        server.runtime_dir()


def test_gpu_release_uses_the_same_fallback(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "XDG_RUNTIME_DIR"}
    env["XDG_CACHE_HOME"] = str(tmp_path / "cache")
    d = tmp_path / "cache" / "zat-localreview-run" / "zat-localreview"
    d.mkdir(parents=True)
    os.chmod(d.parent, 0o700)
    os.chmod(d, 0o700)
    (d / "server.pid").write_text("not-a-pid x\n")
    p = subprocess.run([str(REPO / "gpu-release")], env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert not (d / "server.pid").exists()  # found it and cleared the bad pidfile


LOAD_OOM = """\
0.00.722.152 E llama_init_from_model: failed to initialize the context: Gemma4Assistant requires ctx_other to be set (this warning is normal during memory fitting)
0.04.408.792 E ggml_backend_cuda_buffer_type_alloc_buffer: allocating 132.17 MiB on device 0: cudaMalloc failed: out of memory
0.04.408.797 E graph_reserve: failed to allocate compute buffers
0.04.410.180 E srv  server_run_i: exiting due to model loading error
"""


def test_last_error_prefers_out_of_memory(tmp_path):
    log = tmp_path / "server.log"
    log.write_text(LOAD_OOM)
    assert server.last_error(log) == ("ggml_backend_cuda_buffer_type_alloc_buffer: allocating "
                                      "132.17 MiB on device 0: cudaMalloc failed: out of memory")


def test_last_error_reads_only_past_the_offset(tmp_path):
    log = tmp_path / "server.log"
    log.write_text(LOAD_OOM)
    offset = server.log_size(log)
    with open(log, "a") as f:
        f.write("0.00.100.000 I srv  load_model: loading model\n"
                "0.00.200.000 E srv    load_model: failed to load model, 'm.gguf'\n"
                "0.00.200.001 E srv  server_run_i: exiting due to model loading error\n")
    assert server.last_error(log, offset) == "srv server_run_i: exiting due to model loading error"
    assert server.last_error(log, server.log_size(log)) is None


def test_last_error_skips_benign_and_continuation_lines(tmp_path):
    log = tmp_path / "server.log"
    log.write_text(
        "0.00.722.152 E llama_init_from_model: failed to initialize the context: "
        "requires ctx_other (this warning is normal during memory fitting)\n"
        "/src/ggml/src/ggml-cuda/ggml-cuda.cu:117: CUDA error\n"
        "0.43.870.020 E CUDA error: out of memory\n"
        "0.43.870.023 E   current device: 0, in function ggml_cuda_graph_launch_chunk\n"
        "/src/build/bin/libggml-base.so.1(ggml_abort+0x152)[0x7fc838832a22]\n")
    assert server.last_error(log) == "CUDA error: out of memory"


def test_last_error_finds_an_abort_without_a_log_prefix(tmp_path):
    log = tmp_path / "server.log"
    log.write_text("0.10.000.000 I slot launch_slot_: id  0 | task 1\n"
                   "/src/ggml/src/ggml.c:1234: GGML_ASSERT(n_tokens > 0) failed\n")
    assert server.last_error(log) == "GGML_ASSERT(n_tokens > 0) failed"


def test_last_error_without_a_log(tmp_path):
    assert server.last_error(tmp_path / "missing.log") is None
