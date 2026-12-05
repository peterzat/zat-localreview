#!/usr/bin/env python3
"""Blind precision judging of bakeoff findings that no answer key covers.

Recall is scored against known defects; whether a finding on a defect-free
commit is noise or an unrecorded real bug needs a reader. This pools the
actionable findings of several configs, strips which config wrote each one,
shuffles them, and batches them by commit for judges to label against the
repo. Labels go back through the private key to per-config precision.

  bench/judge.py pool bench/results/A.json bench/results/B.json
  (judges write bench/cache/judge/verdicts/<batch>.json)
  bench/judge.py score

Everything lives in bench/cache/judge/ (gitignored): findings quote code
from private repos.

Verdicts, one object per finding id:
  defect        real problem in the committed code with a concrete bad
                outcome (wrong result, crash, security exposure, data loss)
  minor         factually right, but the consequence is cosmetic, unlikely,
                or hardening-only
  invalid       wrong: misreads the code, already handled, or not in the diff
  unverifiable  cannot be decided from the repository
"""

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from zlr import findings  # noqa: E402
import bakeoff  # noqa: E402

DIR = bakeoff.CACHE / "judge"
VERDICTS = DIR / "verdicts"
LABELS = ("defect", "minor", "invalid", "unverifiable")
# The real suite's branch diffs are single zat.env commits (August corpus).
REAL_COMMITS = {"big-1": ("zat.env", "ba621cfd2fdb0e6760afc1d2f2d54cc27613e6e2"),
                "big-4": ("zat.env", "c788bff80185773f03aa198bf6bdb4ee6f611ae4")}
BATCH = 30


def commit_of(row, manifest):
    if row["suite"] == "real":
        return REAL_COMMITS.get(row["name"])
    repo, short = row["name"].split("@")
    for d in manifest["defects"]:
        if d["repo"] == repo and d["intro_sha"].startswith(short):
            return repo, d["intro_sha"]
    for c in manifest["clean"]:
        if c["repo"] == repo and c["sha"].startswith(short):
            return repo, c["sha"]
    return None


def known_hit(f, repo, sha, manifest):
    return any(d["repo"] == repo and d["intro_sha"] == sha
               and bakeoff.path_matches(f["path"], d["path"])
               and d["start"] - bakeoff.NEAR <= f["line"] <= d["end"] + bakeoff.NEAR
               for d in manifest["defects"])


def pool(args):
    manifest = json.loads(bakeoff.DEFECTS_PATH.read_text())
    suites = set(args.suites.split(","))
    items, key = {}, {}
    for path in args.files:
        res = json.loads(Path(path).read_text())
        for row in res["rows"]:
            if row["suite"] not in suites or row["rep"] != 0:
                continue
            commit = commit_of(row, manifest)
            if not commit:
                continue
            for line in row["findings"]:
                f = findings.parse_line(line)
                if not f or f["severity"] not in ("BLOCK", "WARN"):
                    continue
                if row["suite"] == "defects" and known_hit(f, *commit, manifest):
                    continue  # already scored as recall
                text = findings.format_finding(f)
                k = (commit, text)
                if k not in items:
                    items[k] = {"repo": commit[0], "sha": commit[1], "finding": text}
                key.setdefault(k, set()).add(res["label"])
    rng = random.Random(args.seed)
    keys = list(items)
    rng.shuffle(keys)
    ids = {k: f"f{i:04d}" for i, k in enumerate(keys)}
    by_commit = defaultdict(list)
    for k in keys:
        by_commit[(items[k]["repo"], items[k]["sha"])].append({"id": ids[k], **items[k]})
    batches, cur = [], []
    for commit in sorted(by_commit, key=lambda c: rng.random()):
        group = by_commit[commit]
        if cur and len(cur) + len(group) > BATCH:
            batches.append(cur)
            cur = []
        cur += group
    if cur:
        batches.append(cur)
    DIR.mkdir(parents=True, exist_ok=True)
    VERDICTS.mkdir(exist_ok=True)
    if any(VERDICTS.glob("*.json")) and not args.force:
        sys.exit(f"{VERDICTS} holds verdicts keyed to the current ids; "
                 "move them aside or pass --force")
    for old in DIR.glob("batch-*.json"):
        old.unlink()
    for i, b in enumerate(batches):
        (DIR / f"batch-{i:02d}.json").write_text(json.dumps(b, indent=1))
    (DIR / "key.json").write_text(json.dumps(
        {ids[k]: sorted(v) for k, v in key.items()}, indent=1))
    counts = Counter(l for v in key.values() for l in v)
    print(f"{len(keys)} distinct findings in {len(batches)} batches -> {DIR}")
    for label, n in sorted(counts.items()):
        print(f"  {label}: {n}")


def score(args):
    key = json.loads((DIR / "key.json").read_text())
    verdicts = {}
    for p in sorted(VERDICTS.glob("*.json")):
        for v in json.loads(p.read_text()):
            if v.get("verdict") in LABELS:
                verdicts[v["id"]] = v["verdict"]
    missing = [i for i in key if i not in verdicts]
    per = defaultdict(Counter)
    for fid, labels in key.items():
        for label in labels:
            per[label][verdicts.get(fid, "unjudged")] += 1
    cols = LABELS + ("unjudged",)
    print(f"{'config':28}" + "".join(f"{c:>13}" for c in cols)
          + f"{'defect %':>10}{'useful %':>10}")
    for label in sorted(per):
        c = per[label]
        judged = sum(c[x] for x in ("defect", "minor", "invalid"))
        pd = f"{100 * c['defect'] / judged:.0f}" if judged else "-"
        pu = f"{100 * (c['defect'] + c['minor']) / judged:.0f}" if judged else "-"
        print(f"{label[:28]:28}" + "".join(f"{c[x]:>13}" for x in cols)
              + f"{pd:>10}{pu:>10}")
    if missing:
        print(f"\n{len(missing)} findings not yet judged")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pool")
    p.add_argument("files", nargs="+")
    p.add_argument("--suites", default="clean,real")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--force", action="store_true",
                   help="re-pool even though verdicts exist (their ids go stale)")
    sub.add_parser("score")
    a = ap.parse_args()
    {"pool": pool, "score": score}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
