#!/usr/bin/env python3
"""Score a model profile as a zat.env external reviewer.

Suites (all inputs framed exactly as review-external.sh frames them):

  needle    a command-injection hunk planted at head/mid/tail of three real
            zat.env branch diffs (9 cases). Recall on a real-sized diff.
  fixtures  12 synthetic single-file diffs, answer-key comments stripped:
            7 buggy (9 defects), 5 clean.
  defects   real defects from this machine's repos: the commit that
            introduced a bug a later commit fixed (bench/defects.json).
  real      4 large real zat.env diffs with no known defect. Every
            actionable finding is a candidate false positive.
  clean     code commits with no later fix (bench/defects.json "clean").

A finding is on-target if it is BLOCK or WARN, names the defect's file, and
cites a line inside the defect's window (new-file numbering). Recall and
precision are reported separately; a model cannot buy recall by spraying.

Usage:
  bench/bakeoff.py --profile gemma4-26b-a4b --mode off --label g4-off
  bench/bakeoff.py --profile qwen4-35b-a3b --mode low --suites needle,defects --repeat 3
"""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from zlr import client, findings, profiles, reviewer, server  # noqa: E402
import fitcheck  # noqa: E402

BENCH = REPO / "bench"
CORPUS = BENCH / "corpus"
FIXTURES = BENCH / "fixtures" / "diffs"
RESULTS = BENCH / "results"
LOGS = BENCH / "logs"
CACHE = BENCH / "cache"
SYSTEM = (BENCH / "system.txt").read_text()
TRUTH = json.loads((BENCH / "fixtures" / "ground-truth.json").read_text())
DEFECTS_PATH = BENCH / "defects.json"
# Defects and clean commits from private repos: same shape as defects.json,
# kept on this machine only (see bench/merge_corpus.py).
PRIVATE_MANIFEST = CACHE / "manifest-private.json"


SHA = re.compile(r"[0-9a-f]{7,40}")  # fullmatch: no trailing newline
REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def manifest_errors(entry):
    """Values that reach git argv and ~/src paths: a hex commit id cannot be
    read as an option, and a plain name cannot leave ~/src."""
    errs = [] if REPO_NAME.fullmatch(entry.get("repo", "")) else ["bad repo name"]
    for k in ("intro_sha", "fix_sha", "sha"):
        if k in entry and not SHA.fullmatch(entry[k]):
            errs.append(f"bad {k}")
    return errs


def load_manifest():
    """bench/defects.json plus the private-repo entries, when this machine
    has them. The public repo carries only the former."""
    manifest = json.loads(DEFECTS_PATH.read_text())
    manifest.setdefault("clean", [])
    if PRIVATE_MANIFEST.exists():
        private = json.loads(PRIVATE_MANIFEST.read_text())
        manifest["defects"] += private.get("defects", [])
        manifest["clean"] += private.get("clean", [])
    for e in manifest["defects"] + manifest["clean"]:
        errs = manifest_errors(e)
        if errs:
            raise ValueError(f"manifest entry {e.get('id') or e.get('sha')}: {', '.join(errs)}")
    return manifest


NEEDLE_HAYSTACKS = ["big-4", "big-3", "big-1"]
# big-2 (zat.env 6240448) and big-3 (9533660) each introduced a defect a later
# commit fixed; they are scored in the defects suite instead. Counting a
# true positive on them as noise would penalize the models that found it.
REAL_HAYSTACKS = ["big-4", "big-1"]
# The real suite's branch diffs are single zat.env commits (August corpus).
REAL_COMMITS = {"big-1": ("zat.env", "ba621cfd2fdb0e6760afc1d2f2d54cc27613e6e2"),
                "big-4": ("zat.env", "c788bff80185773f03aa198bf6bdb4ee6f611ae4")}
CLEAN_FIXTURES = {"03", "05", "06", "09", "10"}
DIFF_MARKER = "=== DIFF ==="
# zat.env kills a provider at 300s. A review that needs more is a lost review.
BUDGET_S = 270
NEAR = 3  # tolerance, in lines, for the "near" recall figure


# --- cases -----------------------------------------------------------------

def strip_answer_key(text):
    """Fixtures open with comments naming the expected finding; drop them."""
    i = text.find("diff --git ")
    return text[i:] if i >= 0 else text


def frame(diff, commits=""):
    head = f"=== COMMITS ===\n{commits}\n\n" if commits else ""
    return f"{head}{DIFF_MARKER}\n{diff}"


def needle_cases():
    needle = strip_answer_key((FIXTURES / "01-cmd-injection.patch").read_text())
    path = re.search(r"^diff --git a/\S+ b/(\S+)", needle, re.M).group(1)
    truth = [{"path": path, **d} for d in TRUTH["needle"]["defects"]]
    out = []
    for name in NEEDLE_HAYSTACKS:
        text = (CORPUS / f"{name}.patch").read_text()
        lines = text.split("\n")
        mid = len(lines) // 2
        while mid < len(lines) and not lines[mid].startswith("diff --git"):
            mid += 1
        variants = {
            "head": f"{needle}\n{text}",
            "mid": "\n".join(lines[:mid]) + "\n" + needle + "\n" + "\n".join(lines[mid:]),
            "tail": f"{text}\n{needle}",
        }
        for pos, diff in variants.items():
            out.append({"suite": "needle", "name": f"{name}/{pos}",
                        "input": frame(diff), "truth": truth})
    return out


def fixture_cases():
    out = []
    for p in sorted(FIXTURES.glob("*.patch")):
        num = p.name[:2]
        t = TRUTH["fixtures"].get(num)
        truth = [{"path": t["path"], **d} for d in t["defects"]] if t else []
        if not truth and num not in CLEAN_FIXTURES:
            raise RuntimeError(f"fixture {p.name} has no truth and is not clean")
        out.append({"suite": "fixtures", "name": p.name,
                    "input": frame(strip_answer_key(p.read_text())),
                    "truth": truth})
    return out


def real_cases():
    return [{"suite": "real", "name": n,
             "input": frame((CORPUS / f"{n}.patch").read_text()), "truth": None,
             "commit": REAL_COMMITS.get(n)}
            for n in REAL_HAYSTACKS]


def commit_reader(repo, sha):
    """read(path) -> the file as of the commit, standing in for the working
    tree production reads (zlr/context.py)."""
    src = Path.home() / "src" / repo

    def read(path):
        r = subprocess.run(["git", "-C", str(src), "show", f"{sha}:{path}"],
                           capture_output=True)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None
    return read


def git_case_input(repo, sha):
    """Materialize a commit as review-external.sh would frame it. Diffs from
    private repos stay in bench/cache (gitignored)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f"{repo}-{sha[:12]}.txt"
    if cached.exists():
        return cached.read_text()
    src = Path.home() / "src" / repo
    subject = subprocess.run(
        ["git", "-C", str(src), "log", "-1", "--format=%h %s", sha],
        check=True, capture_output=True, text=True).stdout.strip()
    diff = subprocess.run(
        ["git", "-C", str(src), "show", "--format=", "--no-color", sha],
        check=True, capture_output=True, text=True).stdout
    text = frame(diff.rstrip("\n"), subject)
    cached.write_text(text)
    return text


def defect_cases():
    if not DEFECTS_PATH.exists():
        return []
    manifest = load_manifest()
    by_commit = {}
    for d in manifest["defects"]:
        key = (d["repo"], d["intro_sha"])
        by_commit.setdefault(key, []).append(
            {"path": d["path"], "start": d["start"], "end": d["end"],
             "label": d["id"]})
    return [{"suite": "defects", "name": f"{repo}@{sha[:10]}",
             "input": git_case_input(repo, sha), "truth": truth, "commit": (repo, sha)}
            for (repo, sha), truth in by_commit.items()]


def clean_cases():
    if not DEFECTS_PATH.exists():
        return []
    manifest = load_manifest()
    return [{"suite": "clean", "name": f"{c['repo']}@{c['sha'][:10]}",
             "input": git_case_input(c["repo"], c["sha"]), "truth": None,
             "commit": (c["repo"], c["sha"])}
            for c in manifest.get("clean", [])]


SUITES = {"needle": needle_cases, "fixtures": fixture_cases,
          "defects": defect_cases, "real": real_cases, "clean": clean_cases}


# --- scoring ---------------------------------------------------------------

def path_matches(cited, truth_path):
    cited = cited.strip()
    return bool(cited) and (cited == truth_path or truth_path.endswith("/" + cited)
                            or cited.endswith("/" + truth_path))


def score_case(case, found):
    actionable = [f for f in found if f["severity"] in ("BLOCK", "WARN")]
    m = {"findings": len(found), "actionable": len(actionable),
         "notes_sev": len(found) - len(actionable)}
    truth = case["truth"]
    if truth is None:
        return m
    def hit(f, d, slack):
        return (path_matches(f["path"], d["path"])
                and d["start"] - slack <= f["line"] <= d["end"] + slack)
    m["defects"] = len(truth)
    m["found"] = sum(any(hit(f, d, 0) for f in actionable) for d in truth)
    m["near"] = sum(any(hit(f, d, NEAR) for f in actionable) for d in truth)
    m["file"] = sum(any(path_matches(f["path"], d["path"]) for f in actionable)
                    for d in truth)
    m["on_target"] = sum(any(hit(f, d, NEAR) for d in truth) for f in actionable)
    return m


def summarize(rows):
    out = {}
    for suite in SUITES:
        rs = [r for r in rows if r["suite"] == suite]
        if not rs:
            continue
        s = {"cases": len(rs),
             "actionable": sum(r["m"]["actionable"] for r in rs),
             "wall_max": round(max(r["wall"] for r in rs), 1),
             "wall_mean": round(sum(r["wall"] for r in rs) / len(rs), 1),
             "over_budget": sum(r["wall"] > BUDGET_S for r in rs)}
        if rs[0]["m"].get("defects") is not None or suite == "fixtures":
            s["defects"] = sum(r["m"].get("defects", 0) for r in rs)
            for k in ("found", "near", "file", "on_target"):
                s[k] = sum(r["m"].get(k, 0) for r in rs)
            s["precision"] = round(s["on_target"] / s["actionable"], 2) if s["actionable"] else None
        if suite == "fixtures":
            s["clean_flagged"] = sum(1 for r in rs if not r["truth_n"] and r["m"]["actionable"])
        out[suite] = s
    return out


# --- run -------------------------------------------------------------------

def gpu_mem_used():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        return int(out.split()[0])
    except Exception:
        return None


LOG_KEEP = re.compile(r"(model buffer size|KV buffer size|compute buffer size|"
                      r"offloaded|n_cpu_moe|fit|n_ctx_slot|n_slots|draft|spec|"
                      r"chat template|thinking|reasoning)", re.I)


def run(args):
    prof = profiles.resolve(args.profile, args.mode)
    if args.ctx:
        prof["ctx"] = args.ctx
    if args.slots:
        prof["slots"] = args.slots
    if args.extra:
        prof["args"] = prof["args"] + args.extra.split()
    if args.no_draft:
        prof["draft"] = None
    if args.annotate:
        prof["annotate"] = True
    if args.spec_type:
        prof["spec_type"] = args.spec_type
    if args.context:
        prof["context"] = {"pad": 40, "max_lines": 300}
    if args.hints:
        prof["hints"] = True
    if args.samples:
        prof["samples"] = args.samples
        prof["vote"] = args.vote or args.samples
    if args.request:
        prof["request"].update(json.loads(args.request))
    label = args.label or f"{args.profile}-{prof['mode']}"
    cases = []
    for s in args.suites.split(","):
        cases += SUITES[s]()
    if args.cases:
        want = set(args.cases.split(","))
        cases = [c for c in cases if c["name"] in want]
        missing = want - {c["name"] for c in cases}
        if missing:
            sys.exit(f"no such case: {', '.join(sorted(missing))}")
    if args.limit:
        cases = cases[:args.limit]
    LOGS.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    log_path = LOGS / f"{label}.log"
    log_path.write_text("")
    sock = server.runtime_dir() / f"bench-{os.getpid()}.sock"

    before = gpu_mem_used()
    if before is not None and before > 1024:
        sys.exit(f"GPU already has {before} MiB in use; run ./gpu-release or "
                 "stop the other process (the bench assumes an idle card)")
    # Where --fit means to put it, measured on the idle card. Compared below
    # with VRAM after load: llama-server logs fit decisions only at trace
    # level, so a model partly in host RAM is otherwise invisible.
    fit = fitcheck.estimate(prof)
    t0 = time.monotonic()
    proc = server.start(prof, sock, log_path)
    try:
        server.wait_ready(sock, proc, timeout=600)
        load_s = time.monotonic() - t0
        vram = gpu_mem_used()
        need = None
        if fit and "CUDA0" in fit:
            need = sum(fit["CUDA0"]) + (os.path.getsize(prof["draft"]) // 2**20
                                         if prof.get("draft") else 0)
            # The estimate counts the draft's whole file (its embeddings may
            # stay in host memory), so allow for estimation error before
            # calling it a spill. The real Qwen3.8 spill was about 1.9 GB.
            if vram is not None and need - vram > 1024:
                print(f"[{label}] WARNING: fit estimate {need} MiB on the GPU, "
                      f"{vram} MiB in use: part of the model is likely in host RAM",
                      flush=True)
        _, props = client.request(str(sock), "GET", "/props")
        print(f"[{label}] loaded in {load_s:.1f}s, VRAM {vram} MiB, "
              f"{len(cases)} cases x {args.repeat}", flush=True)
        rows = []
        partial = False
        try:
            for rep in range(args.repeat):
                for c in cases:
                    reader = commit_reader(*c["commit"]) if c.get("commit") else None
                    r = reviewer.review(str(sock), prof, SYSTEM, c["input"], read_file=reader,
                                        request_timeout=1800, cache_prompt=False)
                    m = score_case(c, r["findings"])
                    tim = [ch["timings"] for ch in r["chunks"] if ch["timings"]]
                    gen = sum(ch["completion_tokens"] or 0 for ch in r["chunks"])
                    dn = sum(t.get("draft_n", 0) for t in tim)
                    da = sum(t.get("draft_n_accepted", 0) for t in tim)
                    row = {"suite": c["suite"], "name": c["name"], "rep": rep,
                           "wall": round(r["wall"], 2), "chunks": len(r["chunks"]),
                           "prompt_tokens": sum(ch["prompt_tokens"] or 0 for ch in r["chunks"]),
                           "gen_tokens": gen,
                           "reasoning_chars": sum(ch["reasoning_chars"] or 0 for ch in r["chunks"]),
                           "length_capped": sum(ch["finish"] == "length" for ch in r["chunks"]),
                           "decode_tps": round(sum(t.get("predicted_per_second", 0) for t in tim) / len(tim), 1) if tim else None,
                           "draft_accept": round(da / dn, 2) if dn else None,
                           "prefill_tps": round(sum(t.get("prompt_per_second", 0) for t in tim) / len(tim), 1) if tim else None,
                           "prompt_ms": round(sum(t.get("prompt_ms", 0) for t in tim)),
                           "predicted_ms": round(sum(t.get("predicted_ms", 0) for t in tim)),
                           "truth_n": len(c["truth"] or []),
                           "m": m,
                           "findings": [findings.format_finding(f) for f in r["findings"]],
                           "notes": r["notes"],
                           "raw": [ch["content"] for ch in r["chunks"]],
                           "raw_samples": [ch.get("samples") for ch in r["chunks"]]
                                          if prof.get("samples", 1) > 1 else None}
                    rows.append(row)
                    tag = ""
                    if c["truth"]:
                        tag = f"found {m['found']}/{m['defects']} (near {m['near']}, file {m['file']})"
                    print(f"  r{rep} {c['suite']:8} {c['name']:28} {row['wall']:6.1f}s "
                          f"ch={row['chunks']:2} gen={gen:5} act={m['actionable']:2} {tag}"
                          + (f" CAP={row['length_capped']}" if row["length_capped"] else ""),
                          flush=True)
        except KeyboardInterrupt:
            partial = True
            print(f"[{label}] interrupted after {len(rows)} cases; saving partial results",
                  flush=True)
    finally:
        server.stop(proc)
        if sock.exists():
            sock.unlink()
    log_text = log_path.read_text(errors="replace")
    log_lines = [l for l in log_text.splitlines() if LOG_KEEP.search(l)][:80]
    # What the server itself says about CPU placement (an MoE spill logs
    # tensor overrides; an attention layer on the CPU logs a warning).
    cpu_lines = [l for l in log_text.splitlines()
                 if "overrides to CPU" in l or "assigned to device CPU" in l]
    summary = summarize(rows)
    result = {"label": label, "profile": args.profile, "mode": prof["mode"],
              "server_argv": server.build_argv(prof, "SOCK")[1:],
              "request": prof["request"], "annotate": bool(prof.get("annotate")),
              "samples": prof.get("samples", 1), "vote": prof.get("vote", 1),
              "context": prof.get("context"), "hints": bool(prof.get("hints")),
              "load_s": round(load_s, 1),
              "vram_mib": vram, "fit_estimate_mib": fit, "gpu_need_mib": need,
              "cpu_placement_log": cpu_lines[:5],
              "repeat": args.repeat,
              "llama_cpp": subprocess.run([str(server.server_bin()), "--version"],
                                          capture_output=True, text=True).stderr.strip().splitlines()[:1],
              "template_caps": {k: v for k, v in (props or {}).items()
                                if k in ("chat_template_caps", "model_alias", "n_ctx")},
              "server_log": log_lines,
              "summary": summary, "rows": rows, "partial": partial,
              "date": time.strftime("%Y-%m-%d %H:%M")}
    out = RESULTS / f"{label}.json"
    out.write_text(json.dumps(result, indent=1))
    print(json.dumps(summary, indent=1))
    print(f"wrote {out}")


def main():
    # The screening queue's `timeout` sends SIGTERM; treat it like ^C so the
    # cases already run are saved.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", required=True, choices=sorted(profiles.PROFILES))
    ap.add_argument("--mode")
    ap.add_argument("--label")
    ap.add_argument("--suites", default="needle,fixtures,defects,real,clean")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--ctx", type=int)
    ap.add_argument("--slots", type=int)
    ap.add_argument("--extra", help="extra llama-server flags, space-separated")
    ap.add_argument("--request", help="JSON merged into the request params")
    ap.add_argument("--no-draft", action="store_true")
    ap.add_argument("--cases", help="comma-separated case names to run (e.g. a timing set)")
    ap.add_argument("--context", action="store_true",
                    help="show each file around its change (zlr/context.py)")
    ap.add_argument("--hints", action="store_true",
                    help="add review guidance to the user message (zlr/hints.py)")
    ap.add_argument("--samples", type=int, help="completions per chunk, merged by vote")
    ap.add_argument("--vote", type=int, help="samples that must agree (default: all)")
    ap.add_argument("--spec-type", help="llama-server --spec-type with the profile's draft")
    ap.add_argument("--annotate", action="store_true",
                    help="number diff lines with new-file line numbers (zlr/annotate.py)")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
