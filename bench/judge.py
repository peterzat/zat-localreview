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

Judged recall (PROTOCOL.md, amendment 1) works the same way per defect:

  bench/judge.py recall-pool bench/results/A.json bench/results/B.json
  (judges write bench/cache/judge-recall/verdicts/<batch>.json)
  bench/judge.py recall-score

Each (config, rep, defect) becomes an anonymous set of up to 20 of the
config's actionable findings on the defect file, nearest the window first.
Set ids are salted hashes, so later configs can be pooled without disturbing
verdicts already given. A set with no finding on the file is a miss without
judging. Recall verdicts, one object per set:
  {"set": id, "verdict": "found" | "missed", "finding": index or null,
   "why": short reason}

Precision verdicts, one object per finding id:
  defect        real problem in the committed code with a concrete bad
                outcome (wrong result, crash, security exposure, data loss)
  minor         factually right, but the consequence is cosmetic, unlikely,
                or hardening-only
  invalid       wrong: misreads the code, already handled, or not in the diff
  unverifiable  cannot be decided from the repository
"""

import argparse
import hashlib
import json
import random
import secrets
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
RDIR = bakeoff.CACHE / "judge-recall"
RVERDICTS = RDIR / "verdicts"
RECALL_SET_MAX = 20
RECALL_BATCH_DEFECTS = 8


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
    """Add configs' findings to the precision pool. Incremental: a finding
    already in the pool (same commit, same text) keeps its id and verdict,
    and only unjudged findings are written to batch files."""
    manifest = json.loads(bakeoff.DEFECTS_PATH.read_text())
    suites = set(args.suites.split(","))
    items, labels = {}, defaultdict(set)
    for path in args.files:
        res = json.loads(Path(path).read_text())
        for row in res["rows"]:
            if row["suite"] not in suites:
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
                k = (commit[0], commit[1], findings.format_finding(f))
                items[k] = {"repo": k[0], "sha": k[1], "finding": k[2]}
                labels[k].add(res["label"])
    DIR.mkdir(parents=True, exist_ok=True)
    VERDICTS.mkdir(exist_ok=True)
    reg_file, key_file = DIR / "items.json", DIR / "key.json"
    if reg_file.exists():
        registry = json.loads(reg_file.read_text())
    else:  # first incremental run: recover ids from the batch files
        registry = {}
        for b in DIR.glob("batch-*.json"):
            for x in json.loads(b.read_text()):
                registry[x["id"]] = {"repo": x["repo"], "sha": x["sha"], "finding": x["finding"]}
    key = json.loads(key_file.read_text()) if key_file.exists() else {}
    judged = set()
    for p in VERDICTS.glob("*.json"):
        judged |= {v["id"] for v in json.loads(p.read_text())}
    by_content = {(v["repo"], v["sha"], v["finding"]): fid for fid, v in registry.items()}
    n = max((int(fid[1:]) for fid in registry), default=-1) + 1
    rng = random.Random(args.seed + n)
    new_keys = [k for k in items if k not in by_content]
    rng.shuffle(new_keys)
    for k in new_keys:
        by_content[k] = f"f{n:04d}"
        registry[by_content[k]] = items[k]
        n += 1
    for k, ls in labels.items():
        fid = by_content[k]
        key[fid] = sorted(set(key.get(fid, [])) | ls)
    pending = [fid for fid in key if fid not in judged]
    by_commit = defaultdict(list)
    for fid in pending:
        r = registry[fid]
        by_commit[(r["repo"], r["sha"])].append({"id": fid, **r})
    batches, cur = [], []
    for commit in sorted(by_commit, key=lambda c: rng.random()):
        group = by_commit[commit]
        rng.shuffle(group)
        if cur and len(cur) + len(group) > args.batch_size:
            batches.append(cur)
            cur = []
        cur += group
    if cur:
        batches.append(cur)
    reg_file.write_text(json.dumps(registry, indent=1))
    key_file.write_text(json.dumps(key, indent=1))
    for old in DIR.glob("batch-*.json"):
        old.unlink()
    for i, b in enumerate(batches):
        (DIR / f"batch-{i:02d}.json").write_text(json.dumps(b, indent=1))
    counts = Counter(l for k in labels for l in labels[k])
    print(f"{len(pending)} findings to judge in {len(batches)} batches -> {DIR}")
    for label, c in sorted(counts.items()):
        print(f"  {label}: {c} findings")


def defect_details(manifest):
    """Defects with full descriptions; private ones live in bench/cache."""
    private = bakeoff.CACHE / "defects-private.json"
    full = {d["id"]: d for d in json.loads(private.read_text())} if private.exists() else {}
    return [dict(d, **full.get(d["id"], {})) for d in manifest["defects"]]


def recall_sets(res, defect):
    """{rep: [finding lines]} of actionable findings on the defect file,
    nearest the window first."""
    name = f"{defect['repo']}@{defect['intro_sha'][:10]}"
    out = {}
    for row in res["rows"]:
        if row["suite"] != "defects" or row["name"] != name:
            continue
        fs = [f for f in (findings.parse_line(l) for l in row["findings"])
              if f and f["severity"] in ("BLOCK", "WARN")
              and bakeoff.path_matches(f["path"], defect["path"])]
        def dist(f):
            if not f["line"]:
                return 10**6
            return max(defect["start"] - f["line"], f["line"] - defect["end"], 0)
        fs.sort(key=dist)
        out[row["rep"]] = [findings.format_finding(f) for f in fs[:RECALL_SET_MAX]]
    return out


def recall_pool(args):
    manifest = json.loads(bakeoff.DEFECTS_PATH.read_text())
    defects = defect_details(manifest)
    RDIR.mkdir(parents=True, exist_ok=True)
    RVERDICTS.mkdir(exist_ok=True)
    salt_file = RDIR / "salt"
    if not salt_file.exists():
        salt_file.write_text(secrets.token_hex(8))
    salt = salt_file.read_text().strip()
    key_file = RDIR / "key.json"
    key = json.loads(key_file.read_text()) if key_file.exists() else {}
    judged = set()
    for p in RVERDICTS.glob("*.json"):
        judged |= {v["set"] for v in json.loads(p.read_text())}
    pending = defaultdict(list)
    for path in args.files:
        res = json.loads(Path(path).read_text())
        for d in defects:
            for rep, fs in recall_sets(res, d).items():
                sid = "s" + hashlib.sha1(
                    f"{salt}|{res['label']}|{rep}|{d['id']}".encode()).hexdigest()[:10]
                key[sid] = {"label": res["label"], "rep": rep, "defect": d["id"],
                            "auto": None if fs else "missed"}
                if fs and sid not in judged:
                    pending[d["id"]].append({"set": sid, "findings": fs})
    key_file.write_text(json.dumps(key, indent=1))
    for old in RDIR.glob("batch-*.json"):
        old.unlink()
    rng = random.Random(args.seed)
    ids = sorted(pending)
    rng.shuffle(ids)
    by_id = {d["id"]: d for d in defects}
    fields = ("id", "repo", "intro_sha", "fix_sha", "path", "start", "end",
              "severity", "class", "label", "evidence")
    n = 0
    for i in range(0, len(ids), args.batch_defects):
        batch = []
        for did in ids[i:i + args.batch_defects]:
            sets = pending[did]
            rng.shuffle(sets)
            batch.append({"defect": {k: by_id[did].get(k) for k in fields}, "sets": sets})
        (RDIR / f"batch-{n:02d}.json").write_text(json.dumps(batch, indent=1))
        n += 1
    print(f"{sum(len(v) for v in pending.values())} sets to judge for "
          f"{len(ids)} defects in {n} batches -> {RDIR}")


def recall_score(args):
    key = json.loads((RDIR / "key.json").read_text())
    verdicts = {}
    for p in sorted(RVERDICTS.glob("*.json")):
        for v in json.loads(p.read_text()):
            if v.get("verdict") in ("found", "missed"):
                verdicts[v["set"]] = v["verdict"]
    per = defaultdict(lambda: defaultdict(Counter))
    for sid, k in key.items():
        per[k["label"]][k["rep"]][k["auto"] or verdicts.get(sid, "unjudged")] += 1
    print(f"{'config':28}{'judged recall':>16}{'unjudged':>10}")
    for label in sorted(per):
        reps = per[label]
        found = sorted(c["found"] for c in reps.values())
        total = sum(next(iter(reps.values())).values())
        un = sum(c["unjudged"] for c in reps.values())
        rng = f"{found[0]}" if found[0] == found[-1] else f"{found[0]}-{found[-1]}"
        print(f"{label[:28]:28}{rng + '/' + str(total):>16}{un:>10}")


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
    p.add_argument("--batch-size", type=int, default=BATCH, help="findings per judge batch")
    p.add_argument("--suites", default="clean,real")
    p.add_argument("--seed", type=int, default=0)
    sub.add_parser("score")
    p = sub.add_parser("recall-pool")
    p.add_argument("files", nargs="+")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--batch-defects", type=int, default=RECALL_BATCH_DEFECTS,
                   help="defects per judge batch")
    sub.add_parser("recall-score")
    a = ap.parse_args()
    {"pool": pool, "score": score, "recall-pool": recall_pool,
     "recall-score": recall_score}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
