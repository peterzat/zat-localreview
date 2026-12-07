"""Output normalization: anything that reaches stdout must match zat.env's
^\\[(BLOCK|WARN|NOTE)\\] filter, and a formatting slip must not lose a finding."""

import re
import time

import pytest

from zlr import findings

CONSUMER = re.compile(r"^\[(BLOCK|WARN|NOTE)\] ")


@pytest.mark.parametrize("line,path,lineno,sev", [
    ("[BLOCK] src/a.py:42 -- bad", "src/a.py", 42, "BLOCK"),
    ("- [WARN] src/a.py:7 -- bad", "src/a.py", 7, "WARN"),
    ("* **[BLOCK]** `src/a.py:3` - bad", "src/a.py", 3, "BLOCK"),
    ("1. [NOTE] b/lib/x.sh:10: bad", "lib/x.sh", 10, "NOTE"),
    ("[WARN] a/x.c:5-9 — bad", "x.c", 5, "WARN"),
    ("  [BLOCK] hooks/pre-push.sh:12 -- unquoted $1", "hooks/pre-push.sh", 12, "BLOCK"),
    ("[BLOCK] bin/x.sh:267,272 -- bad", "bin/x.sh", 267, "BLOCK"),
    ("[WARN] `a.py:76-77, 89` -- bad", "a.py", 76, "WARN"),
])
def test_parse_variants(line, path, lineno, sev):
    f = findings.parse_line(line)
    assert f == {"severity": sev, "path": path, "line": lineno, "desc": f["desc"]}
    assert f["desc"].endswith("bad") or "unquoted" in f["desc"]
    assert CONSUMER.match(findings.format_finding(f))


def test_unlocated_finding_is_kept():
    f = findings.parse_line("[WARN] the retry loop never terminates")
    assert f["line"] == 0 and f["path"] == ""
    assert findings.format_finding(f) == "[WARN] the retry loop never terminates"


@pytest.mark.parametrize("line", [
    "No issues found.", "Here are my findings:", "", "[INFO] x.py:1 -- y",
    "BLOCK x.py:1 -- missing brackets", "[BLOCK]",
])
def test_non_findings_dropped(line):
    assert findings.parse_line(line) is None


def test_think_block_stripped():
    text = "<think>\n[BLOCK] fake.py:1 -- thought, not output\n</think>\n[WARN] a.py:2 -- real"
    assert [f["path"] for f in findings.parse(text)] == ["a.py"]


def test_merge_dedupes_in_order():
    merged = findings.merge(["[WARN] a.py:1 -- x\n[BLOCK] b.py:2 -- y",
                             "[WARN] a.py:1 -- x\nNo issues found."])
    assert [(f["path"], f["line"]) for f in merged] == [("a.py", 1), ("b.py", 2)]


def test_render():
    assert findings.render([]) == "No issues found."
    out = findings.render(findings.merge(["- **[BLOCK]** `a.py:3` -- y"]))
    assert out == "[BLOCK] a.py:3 -- y"
    assert all(CONSUMER.match(l) for l in out.splitlines())


def test_long_token_parses_in_linear_time():
    # A degenerate output line; the old location regex took about a minute.
    t = time.monotonic()
    f = findings.parse_line("[WARN] " + "a" * 100_000 + " -- x")
    assert time.monotonic() - t < 1.0
    assert f["line"] == 0


def test_line_list_description_is_clean():
    f = findings.parse_line("[NOTE] review.py:76-77, 89 -- encode is called twice")
    assert f["desc"] == "encode is called twice"
