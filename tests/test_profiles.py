import review
from zlr import hfcache, profiles, reviewer


def resolve(monkeypatch, name):
    monkeypatch.setattr(hfcache, "resolve", lambda repo, f, revision=None: f"/x/{f}")
    return profiles.resolve(name)


def test_default_is_the_measured_union(monkeypatch):
    p = resolve(monkeypatch, review.DEFAULT_PROFILE)
    assert review.DEFAULT_PROFILE == "gemma4-union3"
    assert (p["samples"], p["vote"], p["slots"], p["annotate"], p["mode"]) == (3, 1, 6, True, "off")
    assert p["request"]["reasoning_effort"] == "none"
    assert reviewer.chunk_budget(p, 1000) > 16000


def test_thinking_alternative_matches_the_bakeoff(monkeypatch):
    p = resolve(monkeypatch, "gemma4-think2k")
    assert p["request"]["reasoning_budget_tokens"] == 2048
    assert p["request"]["max_tokens"] == 2048 + profiles.ANSWER_TOKENS
    assert p["annotate"] and p.get("samples", 1) == 1
