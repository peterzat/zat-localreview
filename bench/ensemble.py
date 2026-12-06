#!/usr/bin/env python3
"""Score multi-sample review rules from repeated bakeoff runs.

Runs of one model catch different defects, so reviewing a diff k times and
merging could raise recall; agreement between samples could cut the noise
the union adds. This scores those rules offline, from a result file with
several reps and the verdicts judge.py already holds, without new GPU runs.

Findings from the k reps of one case are clustered by file and line (within
LINE_SLACK; diff lines are numbered, so samples cite the same lines). Rules:
  rep N     one sample alone
  union     every cluster
  vote>=m   clusters raised by at least m different reps

Judged recall: a defect counts under a rule when a finding a judge marked as
naming it belongs to a cluster the rule keeps. Noise: judged-invalid and
judged-minor findings per review on the clean and real suites, one per
kept cluster (the cluster's verdict is its members' most common one).

  bench/ensemble.py bench/results/s4-gemma4-annot-x3.json
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from zlr import findings  # noqa: E402
import bakeoff  # noqa: E402
import judge  # noqa: E402

LINE_SLACK = 2


def cluster(per_rep):
    """per_rep: {rep: [finding dict]} -> list of clusters, each a list of
    (rep, finding). A finding joins a cluster on the same file within
    LINE_SLACK lines that has no finding from its rep yet."""
    items = sorted(((r, f) for r, fs in per_rep.items() for f in fs),
                   key=lambda x: (x[1]["path"], x[1]["line"], x[0]))
    clusters = []
    for rep, f in items:
        for c in clusters:
            head = c[0][1]
            if (head["path"] == f["path"] and abs(head["line"] - f["line"]) <= LINE_SLACK
                    and rep not in {r for r, _ in c}):
                c.append((rep, f))
                break
        else:
            clusters.append([(rep, f)])
    return clusters


def actionable(lines):
    out = []
    for l in lines:
        f = findings.parse_line(l)
        if f and f["severity"] in ("BLOCK", "WARN"):
            out.append(f)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("result")
    a = ap.parse_args()
    res = json.loads(Path(a.result).read_text())
    reps = sorted({r["rep"] for r in res["rows"]})
    manifest = json.loads(bakeoff.DEFECTS_PATH.read_text())
    defects = judge.defect_details(manifest)

    # Recall verdicts for this result's sets: (rep, defect id) -> found finding text
    rkey = json.loads((judge.RDIR / "key.json").read_text())
    rver = {}
    for p in judge.RVERDICTS.glob("*.json"):
        for v in json.loads(p.read_text()):
            rver[v["set"]] = v
    found_text, judged_sets = {}, set()
    by_id = {d["id"]: d for d in defects}
    for sid, k in rkey.items():
        if k["label"] != res["label"]:
            continue
        judged_sets.add((k["rep"], k["defect"]))
        v = rver.get(sid)
        if v and v["verdict"] == "found" and v.get("finding") is not None:
            sets = judge.recall_sets(res, by_id[k["defect"]])
            fs = sets.get(k["rep"], [])
            if v["finding"] < len(fs):
                found_text[(k["rep"], k["defect"])] = fs[v["finding"]]

    # Precision verdicts by (repo, sha, finding text)
    pkey_file = judge.DIR / "items.json"
    registry = json.loads(pkey_file.read_text()) if pkey_file.exists() else {}
    pver = {}
    for p in judge.VERDICTS.glob("*.json"):
        for v in json.loads(p.read_text()):
            pver[v["id"]] = v["verdict"]
    verdict_of = {(r["repo"], r["sha"], r["finding"]): pver.get(fid)
                  for fid, r in registry.items()}

    rules = [f"rep {r}" for r in reps] + ["union"] + [f"vote>={m}" for m in range(2, len(reps) + 1)]

    def keep(rule, c):
        reps_in = {r for r, _ in c}
        if rule.startswith("rep "):
            return int(rule[4:]) in reps_in
        if rule == "union":
            return True
        return len(reps_in) >= int(rule[6:])

    def members_for(rule, c):
        if rule.startswith("rep "):
            return [(r, f) for r, f in c if r == int(rule[4:])]
        return c

    recall = Counter()
    noise = defaultdict(Counter)
    kept = Counter()
    n_noise_reviews = 0
    cases = defaultdict(dict)
    for row in res["rows"]:
        cases[(row["suite"], row["name"])][row["rep"]] = row
    for (suite, name), rows in cases.items():
        per_rep = {r: actionable(row["findings"]) for r, row in rows.items()}
        clusters = cluster(per_rep)
        if suite == "defects":
            for rule in rules:
                kept[rule] += sum(keep(rule, c) for c in clusters)
            for d in defects:
                if f"{d['repo']}@{d['intro_sha'][:10]}" != name:
                    continue
                hits = {findings.format_finding(findings.parse_line(found_text[(r, d["id"])]))
                        for r in reps if (r, d["id"]) in found_text}
                for rule in rules:
                    if any(keep(rule, c) and any(findings.format_finding(f) in hits
                                                 for _, f in members_for(rule, c))
                           for c in clusters):
                        recall[rule] += 1
        elif suite in ("clean", "real"):
            n_noise_reviews += 1
            commit = judge.commit_of(next(iter(rows.values())), manifest)
            for rule in rules:
                for c in clusters:
                    if not keep(rule, c):
                        continue
                    vs = [verdict_of.get((commit[0], commit[1], findings.format_finding(f)))
                          for _, f in members_for(rule, c)]
                    vs = [v for v in vs if v]
                    noise[rule][Counter(vs).most_common(1)[0][0] if vs else "unjudged"] += 1

    missing = sum(1 for r in reps for d in defects if (r, d["id"]) not in judged_sets)
    print(f"{res['label']}: {len(reps)} reps, {n_noise_reviews} noise reviews"
          + (f"; {missing} rep/defect sets not in the recall pool" if missing else ""))
    print(f"{'rule':10}{'judged recall':>15}{'findings/commit':>17}"
          f"{'invalid/review':>16}{'minor/review':>14}{'unjudged':>10}")
    n_commits = sum(1 for (s, _) in cases if s == "defects")
    for rule in rules:
        nz = noise[rule]
        print(f"{rule:10}{recall[rule]:>12}/53{kept[rule] / n_commits:>17.1f}"
              f"{nz['invalid'] / n_noise_reviews:>16.2f}{nz['minor'] / n_noise_reviews:>14.2f}"
              f"{nz['unjudged']:>10}")


if __name__ == "__main__":
    sys.exit(main())
