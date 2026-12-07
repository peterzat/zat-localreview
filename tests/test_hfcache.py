import os

from zlr import hfcache


def snapshot(hub, rev, name, target=None):
    d = hub / "models--org--m" / "snapshots" / rev
    d.mkdir(parents=True, exist_ok=True)
    if target is None:
        (d / name).write_text("weights")
    else:
        os.symlink(target, d / name)
    return d / name


def test_pinned_revision_is_strict(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    snapshot(tmp_path, "aaa", "m.gguf")
    assert hfcache.resolve("org/m", "m.gguf", "bbb") is None
    assert hfcache.resolve("org/m", "m.gguf", "aaa").endswith("aaa/m.gguf")


def test_dangling_snapshot_link_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    snapshot(tmp_path, "new", "m.gguf", target=str(tmp_path / "missing-blob"))
    good = snapshot(tmp_path, "old", "m.gguf")
    assert hfcache.resolve("org/m", "m.gguf") == str(good)
    assert hfcache.resolve("org/m", "m.gguf", "new") is None
