"""zlr/gpu.py's parsing of nvidia-smi, against tests/fake-nvidia-smi."""

from pathlib import Path

import pytest

from zlr import gpu

FAKE_DIR = Path(__file__).resolve().parent / "fake-nvidia-smi"


@pytest.fixture(autouse=True)
def fake_smi(monkeypatch):
    monkeypatch.setenv("PATH", str(FAKE_DIR))
    for k in ("FAKE_SMI_FREE", "FAKE_SMI_APPS", "FAKE_SMI_FAIL", "FAKE_SMI_LOG"):
        monkeypatch.delenv(k, raising=False)


def test_free_sums_gpus(monkeypatch):
    monkeypatch.setenv("FAKE_SMI_FREE", "19800\n4000")
    assert gpu.free_mib() == 23800


def test_unreadable_free_is_an_error(monkeypatch):
    monkeypatch.setenv("FAKE_SMI_FREE", "[N/A]")
    with pytest.raises(gpu.QueryError, match="unreadable"):
        gpu.free_mib()


def test_apps_by_base_name(monkeypatch):
    monkeypatch.setenv("FAKE_SMI_APPS", "4242,/home/u/p/.venv/bin/python,8192;"
                                        "77,/opt/odd,name,[N/A];No running processes found")
    apps = gpu.compute_apps()
    assert apps == [(4242, "python", 8192), (77, "odd,name", None)]
    assert [gpu.describe(a) for a in apps] == ["4242 python 8192 MiB", "77 odd,name ? MiB"]


def test_apps_name_not_utf8(monkeypatch):
    monkeypatch.setenv("FAKE_SMI_APPS", "4242,/opt/bad\udcffname,512")
    assert gpu.compute_apps() == [(4242, "bad\ufffdname", 512)]


def test_no_apps(monkeypatch):
    assert gpu.compute_apps() == []


def test_failure_quotes_nvidia_smi(monkeypatch):
    monkeypatch.setenv("FAKE_SMI_FAIL", "9")
    with pytest.raises(gpu.QueryError, match="exited with status 9: Failed to initialize NVML"):
        gpu.free_mib()


def test_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(gpu.QueryError, match="nvidia-smi not found"):
        gpu.free_mib()
