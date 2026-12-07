from zlr import vote


def f(path, line, desc="x"):
    return {"severity": "WARN", "path": path, "line": line, "desc": desc}


def test_keeps_findings_enough_samples_agree_on():
    samples = [[f("a.py", 10, "first"), f("a.py", 40)],
               [f("a.py", 11, "second")],
               [f("b.py", 5)]]
    kept = vote.vote(samples, 2)
    assert [(k["path"], k["line"], k["desc"]) for k in kept] == [("a.py", 10, "first")]


def test_one_vote_keeps_everything_once():
    samples = [[f("a.py", 10)], [f("a.py", 10)], [f("b.py", 5)]]
    assert len(vote.vote(samples, 1)) == 2


def test_unanimity():
    samples = [[f("a.py", 10)], [f("a.py", 12)], [f("a.py", 30)]]
    assert vote.vote(samples, 3) == []
    samples[2] = [f("a.py", 11)]
    assert len(vote.vote(samples, 3)) == 1


def test_one_sample_counts_once_per_cluster():
    samples = [[f("a.py", 10), f("a.py", 11)], [], []]
    assert vote.vote(samples, 2) == []


def test_unlocated_findings_never_merge():
    samples = [[f("", 0, "one")], [f("", 0, "two")], [f("", 0, "three")]]
    assert sorted(k["desc"] for k in vote.vote(samples, 1)) == ["one", "three", "two"]
    assert vote.vote(samples, 2) == []
