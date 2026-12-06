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

## Amendment 2, December 6: fit the reviewer to /codereview as it runs

Made at the user's direction after the first screen: the goal is the best
reviewer for this workflow, one worth leaving on for every review, and the
gates should follow from how `/codereview` runs rather than from a fixed
number. Measured from 143 `/codereview` runs in `~/src` repos over the last
120 days (Claude Code transcripts):

- Step 5.5 is reached a median 17.6 minutes after the review starts
  (p10 3.1, p90 29.8; 77 runs).
- The built-in `/code-review high`, started in the background at Step 3,
  takes a median 3.9 minutes and has usually finished (median 10.7 minutes)
  before Step 5.5, so it hides no external-review time.
- No cloud reviewer is configured on this machine. The local reviewer is
  Step 5.5's only provider, so today its whole run adds to the review
  (median review, fix loops included: 36 minutes).
- External review waits for Steps 4 and 5 only because of the secret-skip
  rule, which protects against sending a secret to a cloud provider. A
  reviewer that sends nothing off the machine could start at Step 2 in the
  background, like `/security`, and in the median review finish unseen.

Changes:

1. **Time.** The gate is 10 minutes end to end on every corpus case. Within
   it, wall time is a cost reported beside quality, not a pass/fail line.
   What it costs in production depends on the integration: all of it at
   Step 5.5 as today; nothing below the time to Step 5.5 if zat.env
   launches the local reviewer at Step 2 (`integration/integration-guide.md`).
2. **Elimination.** A config is dropped only for a hard limit (fit, format,
   the 10-minute gate) or when it is dominated: no better on judged recall
   and worse on noise or time. Configs set aside under the 270 s gate are
   reopened (Qwen3.8-27B, Qwen4 with reasoning, Gemma 4 with a 4K thinking
   budget, Flint).
3. **Overhead.** Noise is counted as judged-invalid findings per review,
   the cost Step 6 pays for each one. Levers that cut it (a verification
   pass, filtering) are in scope.
4. **Inference path.** For finalists, the serving configuration (engine,
   quantization, speculative decoding, slots, batch sizes) is part of the
   search and is measured on the same suites.

Ranking stays: judged recall, then judged-invalid findings per review, then
time.
