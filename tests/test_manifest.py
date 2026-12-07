import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
import bakeoff  # noqa: E402


def write(path, obj):
    path.write_text(json.dumps(obj))
    return path


def test_public_manifest_alone_when_no_private_file(tmp_path, monkeypatch):
    monkeypatch.setattr(bakeoff, "DEFECTS_PATH",
                        write(tmp_path / "defects.json", {"defects": [{"id": "a"}]}))
    monkeypatch.setattr(bakeoff, "PRIVATE_MANIFEST", tmp_path / "missing.json")
    m = bakeoff.load_manifest()
    assert [d["id"] for d in m["defects"]] == ["a"]
    assert m["clean"] == []


def test_private_entries_are_appended(tmp_path, monkeypatch):
    monkeypatch.setattr(bakeoff, "DEFECTS_PATH", write(
        tmp_path / "defects.json",
        {"defects": [{"id": "a"}], "clean": [{"repo": "pub", "sha": "1"}]}))
    monkeypatch.setattr(bakeoff, "PRIVATE_MANIFEST", write(
        tmp_path / "private.json",
        {"defects": [{"id": "b"}], "clean": [{"repo": "priv", "sha": "2"}]}))
    m = bakeoff.load_manifest()
    assert [d["id"] for d in m["defects"]] == ["a", "b"]
    assert [c["repo"] for c in m["clean"]] == ["pub", "priv"]


def test_committed_manifest_names_no_private_entries():
    m = json.loads(bakeoff.DEFECTS_PATH.read_text())
    assert all(d["label"] != "(private repo)" for d in m["defects"])
    assert all("note" in c for c in m["clean"])
