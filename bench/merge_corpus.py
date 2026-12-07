#!/usr/bin/env python3
"""Merge mined defect files into bench/defects.json.

Entries from the repos named by --private stay on this machine, in
bench/cache (gitignored): manifest-private.json holds them in the same shape
as defects.json (bakeoff.load_manifest merges it back in), and
defects-private.json holds their labels and evidence, which quote private
code. The public repo carries neither, nor the private repos' names.

  bench/merge_corpus.py --private repo-a,repo-b group-a.json group-b.json
"""
import argparse
import json
from pathlib import Path

BENCH = Path(__file__).resolve().parent
KEEP = ("id", "repo", "intro_sha", "fix_sha", "path", "start", "end",
        "severity", "class", "locality")

ap = argparse.ArgumentParser(description=__doc__,
                             formatter_class=argparse.RawDescriptionHelpFormatter)
# Required, so a forgotten flag cannot publish private entries ("" for none).
ap.add_argument("--private", required=True,
                help="comma-separated private repo names; their entries stay in bench/cache")
ap.add_argument("files", nargs="+")
a = ap.parse_args()
private = {r for r in a.private.split(",") if r}

pub = {"defects": [], "clean": []}
priv = {"defects": [], "clean": []}
private_detail = []
for f in a.files:
    m = json.loads(Path(f).read_text())
    for d in m["defects"]:
        if d["repo"] in private:
            priv["defects"].append({k: d[k] for k in KEEP} | {"label": "(private repo)"})
            private_detail.append(d)
        else:
            pub["defects"].append({k: d[k] for k in KEEP} | {"label": d["label"],
                                                             "evidence": d["evidence"]})
    for c in m.get("clean", []):
        if c["repo"] in private:
            priv["clean"].append({"repo": c["repo"], "sha": c["sha"]})
        else:
            pub["clean"].append({"repo": c["repo"], "sha": c["sha"],
                                 "note": c.get("note", "")})
ids = [d["id"] for d in pub["defects"] + priv["defects"]]
assert len(ids) == len(set(ids)), "duplicate defect ids"
out = {"_comment": [
    "Real defects: the commit that introduced each, a later commit that fixed it,",
    "and the defect's line window in new-file numbering of the introducing commit.",
    "Mined 2026-12-05 by SZZ-style tracing; validate with bench/validate_corpus.py.",
    "Entries from private repos are kept on this machine, in bench/cache",
    "(gitignored); see bench/merge_corpus.py."], **pub}
(BENCH / "defects.json").write_text(json.dumps(out, indent=1) + "\n")
cache = BENCH / "cache"
cache.mkdir(exist_ok=True)
(cache / "manifest-private.json").write_text(json.dumps(priv, indent=1) + "\n")
(cache / "defects-private.json").write_text(json.dumps(private_detail, indent=1))
print(f"{len(ids)} defects ({len(priv['defects'])} private), "
      f"{len(pub['clean']) + len(priv['clean'])} clean ({len(priv['clean'])} private)")
