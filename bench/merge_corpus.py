#!/usr/bin/env python3
"""Merge mined defect files into bench/defects.json.

Entries from private repos keep only what the bakeoff needs (commit, path,
line window, class); their labels and evidence quote private code and go to
bench/cache/defects-private.json, which is gitignored.

  bench/merge_corpus.py group-a.json group-b.json group-c.json
"""
import json
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
PRIVATE = set()  # private repo names are kept out of the public repo
KEEP = ("id", "repo", "intro_sha", "fix_sha", "path", "start", "end",
        "severity", "class", "locality")

defects, clean, private_detail = [], [], []
for f in sys.argv[1:]:
    m = json.loads(Path(f).read_text())
    for d in m["defects"]:
        if d["repo"] in PRIVATE:
            defects.append({k: d[k] for k in KEEP} | {"label": "(private repo)"})
            private_detail.append(d)
        else:
            defects.append({k: d[k] for k in KEEP} | {"label": d["label"],
                                                       "evidence": d["evidence"]})
    for c in m.get("clean", []):
        entry = {"repo": c["repo"], "sha": c["sha"]}
        if c["repo"] not in PRIVATE:
            entry["note"] = c.get("note", "")
        clean.append(entry)
ids = [d["id"] for d in defects]
assert len(ids) == len(set(ids)), "duplicate defect ids"
out = {"_comment": [
    "Real defects: the commit that introduced each, a later commit that fixed it,",
    "and the defect's line window in new-file numbering of the introducing commit.",
    "Mined 2026-12-05 by SZZ-style tracing; validate with bench/validate_corpus.py.",
    "Private-repo entries omit labels and evidence (see bench/merge_corpus.py)."],
    "defects": defects, "clean": clean}
(BENCH / "defects.json").write_text(json.dumps(out, indent=1) + "\n")
(BENCH / "cache").mkdir(exist_ok=True)
(BENCH / "cache" / "defects-private.json").write_text(json.dumps(private_detail, indent=1))
print(f"{len(defects)} defects ({len(private_detail)} private), {len(clean)} clean")
