#!/usr/bin/env python3
"""Per-defect view of bakeoff results: recall by class and locality, and
which defects each config caught.

  bench/breakdown.py bench/results/s2-*.json
  bench/breakdown.py --matrix bench/results/s2-*.json
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from zlr import findings  # noqa: E402
import bakeoff  # noqa: E402


def hits(res, manifest):
    """{defect id: fraction of reps with a near hit} for one result file."""
    by_case = defaultdict(list)
    for r in res["rows"]:
        if r["suite"] == "defects":
            by_case[r["name"]].append(r)
    out = {}
    for d in manifest["defects"]:
        rows = by_case.get(f"{d['repo']}@{d['intro_sha'][:10]}")
        if not rows:
            continue
        n = 0
        for r in rows:
            fs = [findings.parse_line(l) for l in r["findings"]]
            n += any(f and f["severity"] in ("BLOCK", "WARN")
                     and bakeoff.path_matches(f["path"], d["path"])
                     and d["start"] - bakeoff.NEAR <= f["line"] <= d["end"] + bakeoff.NEAR
                     for f in fs)
        out[d["id"]] = n / len(rows)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--matrix", action="store_true", help="per-defect rows")
    a = ap.parse_args()
    manifest = json.loads(bakeoff.DEFECTS_PATH.read_text())
    runs = [(json.loads(Path(f).read_text())) for f in a.files]
    runs = [(r["label"], hits(r, manifest)) for r in runs]
    runs = [(l, h) for l, h in runs if h]
    if not runs:
        sys.exit("no defects-suite rows in these files")
    defs = manifest["defects"]
    for key in ("class", "locality", "severity"):
        groups = sorted({d[key] for d in defs})
        print(f"{key:14}" + "".join(f"{g[:12]:>14}" for g in groups))
        for label, h in runs:
            cells = []
            for g in groups:
                ids = [d["id"] for d in defs if d[key] == g and d["id"] in h]
                cells.append(f"{sum(h[i] for i in ids):.0f}/{len(ids)}")
            print(f"{label[:14]:14}" + "".join(f"{c:>14}" for c in cells))
        print()
    if a.matrix:
        width = max(len(d["id"]) for d in defs)
        print(" " * width + "  " + "  ".join(l[:10].ljust(10) for l, _ in runs))
        for d in defs:
            cells = [("-" if d["id"] not in h else f"{h[d['id']]:.2f}") for _, h in runs]
            if any(c not in ("-", "0.00") for c in cells):
                print(d["id"].ljust(width) + "  " + "  ".join(c.ljust(10) for c in cells))


if __name__ == "__main__":
    sys.exit(main())
