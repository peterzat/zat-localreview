import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
import ensemble  # noqa: E402


def f(path, line):
    return {"severity": "WARN", "path": path, "line": line, "desc": "x"}


def test_cluster_joins_nearby_findings_from_different_reps():
    cs = ensemble.cluster({0: [f("a.py", 10)], 1: [f("a.py", 12)], 2: [f("a.py", 30)]})
    sizes = sorted(len(c) for c in cs)
    assert sizes == [1, 2]


def test_cluster_keeps_one_finding_per_rep():
    cs = ensemble.cluster({0: [f("a.py", 10), f("a.py", 11)], 1: [f("a.py", 10)]})
    assert sorted(len(c) for c in cs) == [1, 2]
    assert all(len({r for r, _ in c}) == len(c) for c in cs)


def test_cluster_separates_files():
    cs = ensemble.cluster({0: [f("a.py", 10)], 1: [f("b.py", 10)]})
    assert len(cs) == 2
