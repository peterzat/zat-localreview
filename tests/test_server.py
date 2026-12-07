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
