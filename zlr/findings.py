"""Parse, normalize, and merge reviewer output.

zat.env forwards only stdout lines matching ^\\[(BLOCK|WARN|NOTE)\\] and
silently drops the rest. A model that writes "- **[BLOCK]** `a.py:3` - ..." has
found something real and lost it to formatting. Normalizing here, before
anything reaches stdout, turns that class of loss into a non-event.
"""

import re

SEVERITIES = ("BLOCK", "WARN", "NOTE")
NO_ISSUES = "No issues found."

# Leading list/emphasis noise a model may put before the severity tag.
_LEAD = re.compile(r"^\s*(?:[-*+•]|\d+[.)])?\s*[*_`]*")
_SEV = re.compile(r"^\[(BLOCK|WARN|NOTE)\][*_`]*\s*(.*)$")
# path:line, path:line-line or a list (path:12,15 or path:12, 40-42),
# optionally in backticks, then a separator; the first line is the finding's.
# The path starts and ends with a non-colon character. Written so that a long
# token with no :line after it backtracks once along the token, not
# quadratically (a degenerate model output line can be tens of KB).
_LOC = re.compile(
    r"^`?(?P<path>[^\s`:](?:[^\s`]*[^\s`:])?):(?P<line>\d+)(?:[-–]\d+)?"
    r"(?:\s*,\s*\d+(?:[-–]\d+)?)*`?"
    r"\s*(?:--|—|–|-|:)\s*(?P<desc>.+)$")
_THINK = re.compile(r"<think>.*?</think>", re.S)


def strip_reasoning(text):
    """Drop any <think> block that leaked into the content field."""
    text = _THINK.sub("", text)
    if "</think>" in text:  # unterminated open tag consumed upstream
        text = text.split("</think>", 1)[1]
    return text


def _clean_path(path):
    path = path.strip("`'\"")
    for prefix in ("a/", "b/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
    return path


def parse_line(line):
    """Return a finding dict for one output line, or None.

    A severity-tagged line without a parseable location is still a finding
    (line 0): the contract forwards it, and dropping it would hide a real
    report behind a formatting slip.
    """
    s = _LEAD.sub("", line.strip(), count=1)
    m = _SEV.match(s)
    if not m:
        return None
    sev, rest = m.group(1), m.group(2).strip()
    if not rest:
        return None
    loc = _LOC.match(rest)
    if loc:
        return {"severity": sev, "path": _clean_path(loc.group("path")),
                "line": int(loc.group("line")),
                "desc": loc.group("desc").strip()}
    return {"severity": sev, "path": "", "line": 0, "desc": rest}


def parse(text):
    out = []
    for line in strip_reasoning(text).split("\n"):
        f = parse_line(line)
        if f:
            out.append(f)
    return out


def format_finding(f):
    if f["path"]:
        return f"[{f['severity']}] {f['path']}:{f['line']} -- {f['desc']}"
    return f"[{f['severity']}] {f['desc']}"


def merge(outputs):
    """Combine per-chunk outputs into canonical finding lines, deduplicated,
    in chunk order. Returns a list of finding dicts."""
    seen, merged = set(), []
    for text in outputs:
        for f in parse(text):
            key = (f["severity"], f["path"], f["line"], f["desc"])
            if key not in seen:
                seen.add(key)
                merged.append(f)
    return merged


def render(findings):
    """stdout text for review-external.sh."""
    if not findings:
        return NO_ISSUES
    return "\n".join(format_finding(f) for f in findings)
