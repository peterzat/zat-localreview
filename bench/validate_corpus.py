#!/usr/bin/env python3
"""Mechanically verify a real-defect manifest against the source repos.

For each defect:
  - intro_sha and fix_sha exist; the fix comes after the intro
  - path exists at intro_sha, and start..end is a valid window (<= 12 lines)
  - at least one line in the window is an added ('+') line of the intro diff
  - the fix commit touches the same file (possibly renamed)
  - the intro diff is <= 150 KB
For each clean commit: it exists and its diff is within size bounds.

Prints one line per entry and exits non-zero if any entry fails. Usage:
  bench/validate_corpus.py MANIFEST.json [MANIFEST.json ...]
"""

import json
import re
import subprocess
import sys
from pathlib import Path

SRC = Path.home() / "src"
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(SRC / repo), *args],
                       capture_output=True, text=True)
    return r.returncode, r.stdout


def added_lines(repo, sha, path):
    """New-file line numbers of '+' lines for path in commit sha."""
    rc, out = git(repo, "show", "--format=", "--no-color", "-U0", sha, "--", path)
    if rc != 0:
        return set()
    added, new_line = set(), None
    for line in out.split("\n"):
        m = HUNK.match(line)
        if m:
            new_line = int(m.group(1))
            continue
        if new_line is None or line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            added.add(new_line)
            new_line += 1
        elif line.startswith(" "):
            new_line += 1
    return added


SHA = re.compile(r"[0-9a-f]{7,40}")  # fullmatch: no trailing newline
REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def bad_fields(entry):
    """Values that reach git argv and ~/src paths (as bakeoff.manifest_errors)."""
    errs = [] if REPO_NAME.fullmatch(entry.get("repo", "")) else ["bad repo name"]
    errs += [f"bad {k}" for k in ("intro_sha", "fix_sha", "sha")
             if k in entry and not SHA.fullmatch(entry[k])]
    return errs


def check_defect(d):
    errs = bad_fields(d)
    if errs:
        return errs
    repo = d["repo"]
    for k in ("intro_sha", "fix_sha"):
        if git(repo, "cat-file", "-e", d[k] + "^{commit}")[0] != 0:
            errs.append(f"{k} missing")
    if errs:
        return errs
    if git(repo, "merge-base", "--is-ancestor", d["intro_sha"], d["fix_sha"])[0] != 0:
        errs.append("fix is not a descendant of intro")
    rc, blob = git(repo, "show", f"{d['intro_sha']}:{d['path']}")
    if rc != 0:
        errs.append("path not in intro commit")
    else:
        n = len(blob.split("\n"))
        if not (1 <= d["start"] <= d["end"] <= n):
            errs.append(f"window {d['start']}-{d['end']} outside file ({n} lines)")
        if d["end"] - d["start"] > 12:
            errs.append("window wider than 12 lines")
    added = added_lines(repo, d["intro_sha"], d["path"])
    if not any(d["start"] <= x <= d["end"] for x in added):
        errs.append("no added line in window")
    rc, touched = git(repo, "show", "--format=", "--name-only", "-M", d["fix_sha"])
    names = set(touched.split())
    if d["path"] not in names and not any(Path(n).name == Path(d["path"]).name for n in names):
        errs.append("fix does not touch the file")
    rc, diff = git(repo, "show", "--format=", d["intro_sha"])
    if len(diff.encode()) > 150_000:
        errs.append(f"intro diff {len(diff.encode())} bytes > 150000")
    return errs


def check_clean(c):
    errs = bad_fields(c)
    if errs:
        return errs
    if git(c["repo"], "cat-file", "-e", c["sha"] + "^{commit}")[0] != 0:
        return ["sha missing"]
    _, diff = git(c["repo"], "show", "--format=", c["sha"])
    n = len(diff.encode())
    return [] if 2_000 <= n <= 150_000 else [f"diff {n} bytes outside 2K-150K"]


def main(paths):
    bad = 0
    for p in paths:
        m = json.loads(Path(p).read_text())
        for d in m.get("defects", []):
            errs = check_defect(d)
            bad += bool(errs)
            print(f"{'FAIL' if errs else 'ok  '} {d['id']:40} {'; '.join(errs)}")
        for c in m.get("clean", []):
            errs = check_clean(c)
            bad += bool(errs)
            print(f"{'FAIL' if errs else 'ok  '} clean {c['repo']}@{c['sha'][:10]:30} {'; '.join(errs)}")
    print(f"{bad} failing entries")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
