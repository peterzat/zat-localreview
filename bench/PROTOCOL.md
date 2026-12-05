# Bakeoff protocol, December 2026

Written before the candidate results were read, so the choice cannot be
fitted to whichever model happens to look best.

## What the reviewer is for

One of several finders in zat.env's `/codereview` Step 5.5. Its findings
reach Claude tagged with their provider and are triaged in Step 6, so a false
positive costs triage attention while a missed defect is gone for good. It
runs on the working-tree diff against the review base, alongside two cloud
reviewers, and `review-external.sh` kills it at 300 seconds.

## Gates (a candidate that fails any one is out)

1. **Time.** Every case in every suite completes within 270 s end to end on
   this card (RTX 4000 SFF Ada, 20 GB, 280 GB/s, 70 W), including chunk
   fan-out. One case over 270 s in production is a lost review.
2. **Format.** Findings parse after normalization (`zlr/findings.py`). A
   model whose real findings cannot be recovered from its output is unusable.
3. **Fit.** Loads on this card with the context the corpus needs, without
   a fallback that changes behavior between runs.

## Ranking (among candidates that pass the gates)

1. **Recall on real defects** (`defects` suite): defects with an actionable
   finding on the right file within 3 lines of the defect window. Exact-window
   and file-level counts are reported beside it.
2. **Needle recall** (9 cases): necessary, not sufficient. Every August
   config reached 9/9 once chunking was in.
3. **Noise**: actionable findings per diff on `real` and `clean` (no known
   defect). A model averaging more than 3 per clean diff is noted as a triage
   burden; it is not an automatic fail, because Step 6 triages.
4. **Fixture precision and recall**, line-anchored. Secondary: the fixtures
   are synthetic, and in August they did not separate plausible configs.

## Stability

Finalists run every suite at least 3 times. A recall range is reported, not
a best run. August's lesson: a config that scored 9/9 and then 1/9 on the same
cases was worse than one that was quietly consistent.

## Sampling and modes

Each model runs at its vendor's documented sampling. Reasoning models are
measured in at least two modes (off or low, and a bounded thinking mode),
because thinking trades the 270 s budget for recall and the right point on
that curve is an empirical question.

## Tie-breaks

Headroom against the time gate on the largest diffs, then VRAM headroom,
then provenance (a vendor release over an unaudited community fine-tune).

## Amendment 1, December 5, after the first screen

Made after reading results, so the reason is recorded here and the change
applies to every candidate alike.

**Line-window recall does not measure detection.** In the first screen
every config's near hits matched what its findings would score placed at
random on the defect file's added lines (`bench/breakdown.py --chance`):
Gemma 4 19 against 18.0, Qwen3.8-27B 21 against 18.4, Qwen3-Coder 36
against 37.5. Most defect commits are small, so a 3-line margin covers much
of a file's additions, and a config scores by putting findings on the file.
Qwen3-Coder put 1533 findings on the 53 defect files and up to 320 on one
commit.

**Ranking criterion 1 becomes judged recall.** A defect counts as found when
a judge, given the defect's recorded description and evidence (and the fix
commit), decides that one of the config's actionable findings on the defect
file names the same problem: the same root cause, located in the code that
has it, not merely the same file or a generic concern that happens to
cover it. The judge sees up to 20 of the config's findings on that file,
nearest the window first, with the config's identity hidden and its sets
mixed with other configs' in random order (`bench/judge.py recall-pool`).
Line-window recall stays in the tables beside its random baseline.

**Volume is reported.** Actionable findings per commit, mean and maximum,
go beside recall, because every finding costs triage in Step 6 and a
review with hundreds of findings buries the ones that matter.
