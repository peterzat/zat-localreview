#!/usr/bin/env python3
"""Tabulate bakeoff result files side by side.

  bench/compare.py bench/results/s1-*.json
  bench/compare.py --markdown bench/results/final-*.json
"""

import argparse
import json
import statistics
import sys
from pathlib import Path


def per_rep(rows, suite, key):
    reps = sorted({r["rep"] for r in rows})
    return [sum(r["m"].get(key, 0) for r in rows if r["suite"] == suite and r["rep"] == k)
            for k in reps]


def fmt_range(vals, total=None):
    if not vals:
        return "-"
    lo, hi = min(vals), max(vals)
    s = f"{lo}" if lo == hi else f"{lo}-{hi}"
    return f"{s}/{total}" if total is not None else s


def row_for(res):
    rows = res["rows"]
    suites = {r["suite"] for r in rows}
    reps = len({r["rep"] for r in rows}) or 1
    label = res["label"] + (f" (partial, {len(rows)} rows)" if res.get("partial") else "")
    out = {"label": label, "vram": res.get("vram_mib"), "load": res.get("load_s")}
    for s in ("needle", "defects", "fixtures"):
        if s in suites:
            total = sum(r["m"].get("defects", 0) for r in rows if r["suite"] == s and r["rep"] == 0)
            out[s] = fmt_range(per_rep(rows, s, "near"), total)
            out[s + "_exact"] = fmt_range(per_rep(rows, s, "found"))
    if "fixtures" in suites:
        clean_flag = [sum(1 for r in rows if r["suite"] == "fixtures" and r["rep"] == k
                          and not r["truth_n"] and r["m"]["actionable"]) for k in range(reps)]
        out["fix_fp"] = fmt_range(clean_flag, 5)
    for s in ("real", "clean"):
        if s in suites:
            n = sum(1 for r in rows if r["suite"] == s and r["rep"] == 0)
            out[s] = round(statistics.mean(per_rep(rows, s, "actionable")) / n, 1)
    walls = [r["wall"] for r in rows]
    out["wall_max"] = round(max(walls))
    out["over"] = sum(w > 270 for w in walls)  # zat.env's 300 s kill, today
    out["over600"] = sum(w > 600 for w in walls)  # PROTOCOL.md amendment 2 gate
    tps = [r["decode_tps"] for r in rows if r.get("decode_tps")]
    out["tps"] = round(statistics.median(tps)) if tps else None
    acc = [r["draft_accept"] for r in rows if r.get("draft_accept")]
    out["mtp"] = round(statistics.median(acc), 2) if acc else None
    out["capped"] = sum(r.get("length_capped", 0) for r in rows)
    return out


COLS = [("label", "config"), ("needle", "needle"), ("defects", "defects (near)"),
        ("defects_exact", "exact"), ("fixtures", "fixture defects"),
        ("fix_fp", "clean fixtures flagged"), ("real", "act/real diff"),
        ("clean", "act/clean diff"), ("wall_max", "max wall s"), ("over", ">270s"), ("over600", ">600s"),
        ("tps", "decode t/s"), ("mtp", "MTP accept"), ("capped", "capped"),
        ("vram", "VRAM MiB")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--markdown", action="store_true")
    a = ap.parse_args()
    table = [row_for(json.loads(Path(f).read_text())) for f in a.files]
    cols = [(k, h) for k, h in COLS if any(k in r for r in table)]
    if a.markdown:
        print("| " + " | ".join(h for _, h in cols) + " |")
        print("|" + "|".join("---" if k == "label" else "---:" for k, _ in cols) + "|")
        for r in table:
            print("| " + " | ".join(str(r.get(k, "-")) for k, _ in cols) + " |")
        return
    widths = [max(len(h), *(len(str(r.get(k, "-"))) for r in table)) for k, h in cols]
    print("  ".join(h.ljust(w) for (_, h), w in zip(cols, widths)))
    for r in table:
        print("  ".join(str(r.get(k, "-")).ljust(w) for (k, _), w in zip(cols, widths)))


if __name__ == "__main__":
    sys.exit(main())
