# zat-localreview

Local code reviewer for zat.env's `/codereview` (Step 5.5), run by
`review-external.sh` as its local provider next to the cloud reviewers. It
serves one model with llama.cpp on this machine's RTX 4000 SFF Ada and reviews
a diff one file per request, fanned out across server slots.

Successor to `~/src/qwen-2.5-localreview` (vLLM, Qwen2.5-Coder-14B-AWQ,
August 2026). Rebuilt in December 2026 because the model field and the
tooling both moved: the 2026 dense models carry a 248K vocabulary whose
embeddings AWQ leaves in BF16, the strongest new models are MoE or hybrid
attention that fit this card only as GGUF or with experts in host RAM, and
llama.cpp now has multi-token-prediction drafting and Unix-socket serving.

## Status

The reviewer is **Gemma 4 26B-A4B** (unsloth UD-Q4_K_XL GGUF with its MTP
draft), thinking off, diff lines numbered, each file reviewed by three
samples whose findings are all kept (profile `gemma4-union3`, the
default). On 53 real defects from repos on this machine, 46 of which got
past `/codereview` when they were written, blind judges found it names 14;
on defect-free diffs it raises about 3 findings per review that are wrong.
The slowest corpus case, a 29-file commit, took 59 s. The low-noise alternative,
`gemma4-think2k` (2048-token thinking budget), finds about 9.5 with under
one wrong finding per review, and takes up to 4.5 minutes.

The choice, the measurements behind it, and the candidates that lost are
under "Choosing the model". `bench/PROTOCOL.md` is the decision rule and its
two amendments.

## Install

```bash
./setup.sh            # venv, llama.cpp at the pinned commit, model files
.venv/bin/pytest -q   # fast tests, no GPU
```

Then configure zat.env per `integration/integration-guide.md`.

## How a review runs

1. zat.env runs `review.py --system FILE --input FILE`.
2. `review.py` starts (or reuses) one `llama-server` per user on a Unix
   socket in `$XDG_RUNTIME_DIR/zat-localreview/`. An idle server unloads the
   model after 30 minutes and reloads it on the next request.
3. Each diff line is prefixed with its line number in the new file
   (`zlr/annotate.py`), so the model copies line numbers instead of
   counting them from hunk headers.
4. The diff is split per file (per hunk for files too large for a request),
   each chunk gets the commit preamble, and chunks run in parallel.
5. Each chunk is answered three times from one prompt (llama-server's `n`),
   and every finding any answer raised is kept, with findings at the same
   file and line merged (`zlr/vote.py`; see below).
6. Findings are normalized to `[SEVERITY] file:line -- description`, merged,
   and printed. At 270 s `review.py` returns what it has, because zat.env
   discards the output of a provider it kills at 300 s.

### Several samples per file (union and agreement)

A profile can ask for several answers to each file's review and merge
them (`samples` and `vote` in `zlr/profiles.py`; `zlr/vote.py`).

1. The reviewer asks the model the same question `samples` times. The
   model samples at its normal temperature, so the answers differ.
   llama-server's `n` parameter processes the prompt once and generates the
   answers in parallel slots, so three answers cost about a third more time
   than one, not three times as much.
2. Findings from different answers that name the same file within 2 lines
   are treated as one finding. Diff lines are numbered, so answers cite the
   same line for the same issue.
3. A finding is kept when at least `vote` answers raised it, worded as the
   earliest answer worded it. `vote` 1 keeps everything any answer raised
   (the union); `vote` 2 of 3 keeps what a majority agree on.

Example, three answers for one file:

| Answer | Findings |
|---|---|
| A | `a.py:10` unquoted variable; `a.py:40` missing timeout |
| B | `a.py:11` unquoted variable (different wording) |
| C | `b.py:5` race on the state file |

The union keeps `a.py:10` (A's wording; B's `a.py:11` merges into it),
`a.py:40` and `b.py:5`. Two-of-three agreement keeps only `a.py:10`.

Why the union raises recall: the model does not find a given defect every
time. Over five runs of Gemma 4, some defects were found in all five and
others once or twice. A defect found one time in five has a 49% chance of
appearing in at least one of three answers (1 - 0.8^3). Agreement does the
opposite: it drops exactly those occasional finds, so it does not raise
recall (measured below), and it removes little noise because the model
repeats its mistakes.

What the union costs: each answer's mistakes also get through, about a
third more invalid findings per review, fewer than three times as many
because answers often make the same mistake at the same spot and those
merge.

Limitation: merging is by location. If two answers raise different
problems within 2 lines of each other, the union keeps only the first
wording, and the second is lost.

## Scope: a reviewer, not a coding model

This repo chooses and serves a model for one workload: the external review
step of zat.env's `/codereview`, alongside cloud reviewers, on this card.
That focus is intentional. The bakeoff answers "which model finds the most
real defects in a diff within 270 s here", and the serving setup (parallel
slots, one file per request, thinking off, a hard deadline) is shaped by that
workload. It does not answer "which model is the best local coding agent on
this card", and the winner here should not be assumed to be that model too.

The two workloads load the hardware differently:

| | External review (this repo) | Coding agent |
|---|---|---|
| Requests | many independent ones, one per file, 4 at a time | one stream, turn after turn |
| Tokens | mostly input; answers are a few lines | heavy output: code, edits, reasoning |
| Context | a few thousand tokens per request | grows to 50-100K over a session |
| Time limit | 270 s per review, hard | none per turn |
| Thinking | off; it cost the time gate | affordable, probably worth it |
| Tools | none | every turn |
| Prompt cache | little reuse | prefix reuse across turns is the main speedup |

Some findings carry over to code generation on this card:

- **Fit.** Qwen4-35B-A3B is about 56B parameters in total, and its smallest
  quantization (21.3 GB) exceeds the card. With experts in host RAM, its
  prefill measured 260-530 tokens/s across slots, which would make long agent
  contexts slow too.
- **KV architecture.** Sliding-window and hybrid-attention models (Gemma 4,
  Qwen3.8) keep long contexts cheap. Full-attention Qwen3-Coder lost 40% of
  its decode speed by 16K tokens of depth, and at agent-length contexts its
  KV cache plus weights do not fit in 20 GB.
- **Dense models.** A dense 27B at 4 bits reads about 16 GB per token, which
  caps single-stream decode near 17 tokens/s at 280 GB/s before drafting.
  That is slow for long agent loops, whatever its quality.

Others do not:

- **Ranking.** The review ranking is measured with thinking off and no tool
  calls. An agent would think and call tools, and models trained for agentic
  coding (Qwen3-Coder, Devstral) may rank differently there. Tool-call
  reliability over long sessions, and llama.cpp's per-model tool-call
  parsing, are not measured here at all.
- **Cache reuse.** On sliding-window and hybrid models, llama.cpp cannot
  always reuse its prompt cache when a harness edits earlier context
  (compaction, trimmed tool output), and then re-reads the whole context.
  How often that happens in an agent session, and what it costs per turn, is
  unmeasured.

Using a local model as the coding agent would be a different deployment,
not another profile here. That model would write the code and run zat.env's
inline `/codereview` on its own work, and the external step would use only
the cloud reviewers. This reviewer would not be configured: on one 20 GB card
it would evict the coding model on every review, and a reviewer that is the
same model as the author shares its blind spots. Choosing that model would
take its own bakeoff: single-stream speed at 0, 32K and 64K tokens of
context; fixes for the defects in `bench/defects.json` generated in the agent
harness and checked against the real fix commits; and tool-call reliability
over long sessions.

## Choosing the model

The decision rule is `bench/PROTOCOL.md`, written before any candidate
results were read: gates on time (every case within 270 s), output format
and fit, then ranking by recall on real defects, needle recall, noise on
defect-free diffs, and fixture precision.

### Benchmark suites

- **defects**: 53 real defects in 51 commits from repos on this machine
  (Python, shell, Swift), each with the commit that introduced it, the
  commit that fixed it, and a line window. A hit is an actionable finding on
  the right file within 3 lines of the window. Private repos' diffs are
  materialized locally and never committed.
- **clean**: 18 commits with no later fix; actionable findings here are
  mostly noise.
- **needle**: one known bug planted at the head, middle and tail of three
  large branch diffs (the August test that exposed the recall collapse of
  single-prompt review).
- **fixtures**: 12 synthetic diffs (7 with a planted defect, 5 clean).
- **real**: two large real branch diffs, for noise and timing.

### Candidates

| Profile | Model | Weights | Notes |
|---|---|---|---|
| `qwen25-coder-14b` | Qwen2.5-Coder-14B-Instruct | Q4_K_M | incumbent, baseline |
| `qwen3-coder-30b-a3b` | Qwen3-Coder-30B-A3B-Instruct | UD-Q4_K_XL | MoE, full attention |
| `gemma4-26b-a4b` | Gemma 4 26B-A4B | UD-Q4_K_XL + MTP | MoE, sliding-window attention |
| `qwen38-27b` | Qwen3.8-27B | UD-Q4_K_M + MTP | dense, hybrid attention |
| `qwen38-27b-fable5` | Qwen3.8-27B Fable-5 coding distill | Q4_K_M | community fine-tune |
| `qwen4-35b-a3b` | Qwen4-35B-A3B | UD-Q4_K_S + MTP | MoE, hybrid; some experts in host RAM |
| `flint-1.1`, `flint-1.1-q4` | Flint 1.1 | UD-Q3_K_XL, Q4_K_M | |
| `nemotron35-lightning` | Nemotron 3.5 Lightning 30B-A3B | Q4_0 + MTP | |
| `north-mini-code` | North Mini Code 1.0 | UD-Q4_K_XL | |
| `devstral-small-2` | Devstral Small 2 24B | UD-Q4_K_XL | dense |
| `gpt-oss-20b` | gpt-oss-20b | MXFP4 | reasoning effort low/med/high |
| `bonsai25-27b` | Ternary Bonsai 2.5 27B | Q2_0 | ternary |

Not benchmarked:

- **DeepSeek-V4.1-Flash-Coding** (nace-ai GGUF): 71.8 GB of weights plus a
  110.6 GB engram table. It does not fit in 20 GB of VRAM plus 62 GB of RAM
  at any offered quantization.

### Interim results (one repetition each, December 5)

"near" counts a defect when an actionable finding on its file lands within 3
lines of it; "at random" is what the same number of findings would score
placed on the file's added lines at random (`bench/breakdown.py --chance`).
"judged" is the ranking metric since protocol amendment 1: blind judges
decided, per defect, whether any of the config's findings names the actual
bug.

| Config | judged | near | at random | findings per commit (mean / max) | act/clean diff | max wall s |
|---|---:|---:|---:|---:|---:|---:|
| Qwen2.5-Coder-14B (the August incumbent) | 0/53 | 0/53 | 0.4 | 0.1 / 4 | 0.0 | 46 |
| Gemma 4 26B-A4B, thinking off | 10/53 | 19/53 | 18.0 | 7.0 / 26 | 2.5 | 38 |
| Qwen4-35B-A3B, thinking off | 4/53 | 11/53 | 10.2 | 3.8 / 20 | 1.2 | 87 |
| Qwen3.8-27B, thinking off, 4 slots | 11/53 | 21/53 | 18.4 | 9.2 / 38 | 3.3 | 370 |
| Qwen3-Coder-30B-A3B | 1/53 | 36/53 | 37.5 | 51.2 / 320 | 14.1 | 169 |
| Gemma 4 26B-A4B, thinking off, diff lines numbered | 9/53 | 31/53 | 17.8 | 7.6 / 29 | 2.8 | 44 |
| Gemma 4 26B-A4B, thinking with a 2048-token budget | 8/53 | 8/53 | 8.1 | 3.3 / 14 | 1.1 | 286 |
| Qwen4-35B-A3B, reasoning low | stopped | | | | | 317 |
| Nemotron 3.5 Lightning 30B-A3B, thinking off, lines numbered | 10/53 | 42/53 | | 41.0 / 152 | 13.5 | 92 |
| gpt-oss-20b, reasoning low, lines numbered | 3/53 | 7/53 | 5.8 | 2.0 / 12 | 0.6 | 38 |
| Qwen3.8-27B Fable-5 coding distill, thinking off, lines numbered | 9/53 | 25/53 | | 7.3 / 35 | 3.3 | 301 |
| North Mini Code 1.0, 1024-token reasoning budget, lines numbered | not judged | 32/53 | | 51.6 / 245 | 26.9 | 438 |
| Devstral Small 2 24B, lines numbered | stopped | | | | | 613 |
| Flint 1.1 Q3, reasoning unbounded | stopped | | | | | 341 |

Nemotron 3.5 Lightning matches one Gemma 4 sample on judged recall (10)
with five times the findings (41 per commit, up to 152), so it is
dominated. gpt-oss-20b is quiet (0.6 judged-invalid findings per review)
because it finds little (3 of 53); Gemma 4 with a thinking budget is
nearly as quiet and finds almost three times as much. North Mini Code
always reasons: unbounded, it generated 40 to 43K tokens per 8-file diff
(440 to 496 s) with about 2.4 GB in host RAM, so it is re-screened with a
1024-token budget and a q8 KV cache.

The Qwen3.8-27B Fable-5 coding distill, a community fine-tune, reviews
like its base: 9 of 53 judged, 2.6 invalid findings per review, against
one Gemma 4 sample's 9.6 and 2.3, at a dense 27B's speed (its run also
spilled about 2.2 GB to host RAM, so its 301 s is pessimistic). North Mini
Code with a 1024-token budget raised 52 findings per commit and 27 per
defect-free diff, hit its output cap on 215 chunks and took up to 438 s;
at that volume its recall would not pay for the triage, so it was not
judged. Devstral Small 2 went over the 10-minute gate on 4 of the 60
cases it reached (11 over 270 s), with no spill (a dense 24B decoding long
answers), and was stopped.

Judged recall separates what line-window recall could not. Qwen3-Coder's
1533 findings on defect files named one real defect: it flags generic
concerns ("missing error handling for `codereview-marker hash`") or wrong
ones (`==` instead of `[[ ]]`) near the bug without naming the mechanism.
Gemma 4 and Qwen3.8-27B are close (10 and 11 of 53 from one run each) and
find different defects: of the 16 either one caught, they share 5.

**Numbering the diff lines fixes Gemma 4's citations.** With each diff line
prefixed by its new-file line number (`zlr/annotate.py`), Gemma 4 put all 9
needle findings on the exact line (0 of 9 without), and its near hits on
real defects rose from 19 to 31 against an unchanged random baseline of
about 18, with the same number of findings on the defect files (127 against
126). Its findings were aimed at the right code all along; the line numbers
it counted from the hunk headers were what drifted. A finding at the right
line is one Step 6 can verify where it points.

**Precision on defect-free code.** Blind judges labeled every actionable
finding the two leaders raised on the 18 clean commits and the 2 real branch
diffs (`bench/judge.py`), reading the code at each commit:

| Config | findings | defect | minor | invalid |
|---|---:|---:|---:|---:|
| Gemma 4 26B-A4B, thinking off | 54 | 0 | 13 | 41 |
| Gemma 4 26B-A4B, thinking off, diff lines numbered | 61 | 0 | 16 | 45 |
| Gemma 4 26B-A4B, thinking, 2048-token budget | 24 | 0 | 6 | 18 |
| Qwen3.8-27B, thinking off, 4 slots | 71 | 0 | 17 | 54 |

Both are wrong about three times in four on code with no known defect; the
rest are hardening or style points. The invalid findings repeat a few
patterns: a guard on the same or the previous line overlooked, code
reported missing from the diff when it is there, shell quoting or escaping
misread, and findings that argue themselves out of their own claim yet are
tagged WARN or BLOCK. Severity does not separate them: judges found BLOCKs
no more often right than WARNs. This is the noise `/codereview` Step 6 has
to triage. Per review on the 20 defect-free diffs, Gemma 4 sends about 2
invalid findings, Qwen3.8-27B 2.7, and Gemma 4 with a 2048-token thinking
budget 0.9, at a judged recall of 8 against 10 (within the run-to-run
spread below).

**Runs of one model find different defects.** Judged recall from one run is
8 to 11 of 53 for every leading config, a spread one run cannot resolve
(about 3 defects of binomial noise). Two Gemma 4 runs that differ only in
line numbering share 7 of their 10 and 9 finds; the three Gemma 4 runs
together find 15, and adding Qwen3.8-27B makes 19 of the 20 any config
found. Sampling variation is large enough that several samples per review
would raise recall, at a cost in noise that agreement between samples may
win back.

Three more Gemma 4 runs (thinking off, lines numbered) measured it
(`bench/ensemble.py`, which clusters the samples' findings by file and line
and scores each rule from the judges' verdicts):

| Rule | judged recall | findings per commit | invalid per review | minor per review |
|---|---:|---:|---:|---:|
| one sample (each of 3) | 12, 9, 8 | 7.2 to 7.7 | 2.25 to 2.45 | 0.75 to 0.85 |
| union of 3 | 14 | 11.4 | 3.45 | 0.95 |
| at least 2 of 3 agree | 12 | 6.9 | 2.20 | 0.65 |
| all 3 agree | 10 | 4.3 | 1.65 | 0.45 |

That one trio overstated voting. Estimating each defect's detection rate
from all five single-sample Gemma 4 runs instead: 37 defects were never
found, 6 were found in at least 4 of 5 runs, and 6 only once or twice. The
expected recall of one sample is 9.6; of the union of 3 samples, 13.0; of
"2 of 3 agree", 9.4; of "all 3", 6.5. A production run with 2-of-3 voting
found 9. Agreement keeps what the model finds reliably and drops what it
finds now and then, so it does not raise recall, and it cuts little noise
because models repeat their mistakes: judges found the same false claim
(an undefined variable that is a struct property, `exit 0` read as
"allow") in several samples. The union is the recall lever, at about 50%
more noise. llama-server's `n_cmpl` decodes several completions from one
prefill, so 3 samples on 6 slots took 37% longer than one sample on the 7
largest cases (218 s against 159 s), not three times as long.

**Levers, measured on Gemma 4 (thinking off unless noted; diff lines
numbered).** Judged recall on 53 real defects; judged-invalid and minor
findings per review on the 20 defect-free diffs:

| Config | judged recall | invalid / review | minor / review | max wall s |
|---|---:|---:|---:|---:|
| one sample (mean of 5 runs) | 9.6 | 2.3 | 0.8 | 44 |
| union of 3 samples | 14 | 3.05 | 1.05 | 59 |
| 2 of 3 samples agree | 9 | 2.20 | 0.55 | 56 |
| file context (`zlr/context.py`) | 7 | 1.30 | 0.45 | 83 |
| union of 3 with file context | 7 | 2.25 | 0.70 | 86 |
| review hints in the prompt (`zlr/hints.py`) | 11 | 2.45 | 0.55 | 43 |
| temperature 0.7 (vendor: 1.0) | 11 | 2.35 | 0.80 | 41 |
| thinking, 2048-token budget (lines not numbered) | 8 | 0.90 | 0.30 | 286 |
| thinking, 2048-token budget | 11 | 0.85 | 0.10 | 273 |

Over its two runs, thinking with a 2048-token budget found 9.5 defects on
average, the same as one sample without thinking (9.6), with 60% fewer
invalid findings (0.88 per review against 2.3) at about five times the
worst-case time (273 to 286 s against 44 s). It is the low-noise
operating point; the union of 3 samples is the high-recall one (about 45%
more defects, about a third more invalid findings, under a minute).

Two cheaper levers did nothing measurable. Four rules aimed at the
commonest invalid kinds (do not call a name undefined unless the diff
removes it; look for the guard; name the trigger; drop findings your own
reasoning dismisses) left noise where it was, 2.45 invalid per review, and
judges still saw the same mistakes. Temperature 0.7 instead of Gemma's 1.0
left it at 2.35. Recall in both (11) is inside the single-sample spread
(8 to 12). Both stay off; the profile keeps the vendor's sampling.

Thinking and the union do not combine within the time gate: 3 samples with
a 2048-token thinking budget took 283 to 613 s on the largest cases (613 s
on a 29-file commit, against the 10-minute gate), generating up to 141K
tokens for one review.

The union is the recall lever (14 measured against 13.0 predicted). File
context is not a free noise lever. On one sample it cut invalid findings by
45%, and the commonest invalid kind (a name reported undefined that is
defined earlier in the file) largely disappeared, but recall fell too, and
with the union it halved: 7 against 14, at the noise of a single sample
without context. Of the union's 14 finds, the context runs lost 6 and
gained 1; judges saw findings that named the right bug and then argued
that a guard prevents it. With the whole file in view the model talks
itself out of real problems as well as false ones. It doubles the prompt
tokens as well, so it stays in the code but off. Thinking cuts noise most. One run's judged recall carries
about 3 defects of binomial noise, and judges disagree on some borderline
findings (a finding that names the right code but the wrong consequence),
so single-run differences of 2 or 3 are not evidence.

Qwen3.8-27B's clean re-run (every layer on the GPU, q8 KV cache, lines
numbered) found 5 of 53, against 11 in its first run: 8 on average over
two runs, against Gemma 4's 9.6 over five, with more noise (2.85 invalid
per review) at three times the time. Under amendment 2 it is dominated.

**Line-window recall measured volume, not detection.** Every config's near
count matches its random baseline. Most defect commits are small, so a
3-line margin covers much of a file's added lines, and any finding on the
right file tends to count. Qwen3-Coder's 36 came from 1533 findings on 53
defect files, up to 320 findings on one commit, much of it filler ("does
not handle complex numbers"; "potential division by zero ... though guard
clause prevents this"). The ranking metric is now judged recall: blind
judges decide, per defect, whether any of a config's findings names the
actual bug (`bench/PROTOCOL.md`, amendment 1).

The incumbent finds planted bugs (9/9 needles, 7/9 fixture defects) and
nothing real: 467 of its 473 per-file answers on the defect, clean and real
suites were "No issues found.", and none of its 8 findings on defect commits
was near a known defect. August kept it for having no false positives; on
real defects that precision came from silence.

Qwen4 with reasoning at `low` fails the time gate: on a 15-file branch diff
it took 317 s. With thinking off it is within budget, but fit places part of
its experts in host RAM, and it takes three to four times as long as Gemma 4
on the same needle diffs.

Flint 1.1 always reasons; its template has no switch or effort level. Left
unbounded it filled the 8192-token cap on most chunks and took 341 s on an
8-file diff, so it is re-screened with a 1024-token reasoning budget.

Qwen3.8-27B put every needle finding on the exact line, but it fails the
time gate at 4 slots: commits
touching 29 and 32 files took 311 s and 370 s. As a dense 27B it decodes at
about 10 tokens/s per slot, and with thinking off it reasons out loud in its
answer, so some chunks run to the 1536-token cap. At 8 slots (q8 KV cache,
16K tokens per slot) it was slower, not faster: on the 28 cases both
configs ran, 2088 s against 1806 s, and a 13-file diff took 272 s. Each
slot fell to about 6 tokens/s for only a small gain in aggregate decode,
and a review's wall time is set by its longest chunk, which got longer.
Both of those Qwen3.8 timings turned out to be wrong, though, and the
conclusion drawn from them (that a dense 27B cannot review a 30-file change
in 270 s here) with them. With `-c` set explicitly,
`--fit` cannot shrink the context and moves layers to the CPU instead, and
it says so only at trace level. `bench/fitcheck.py` asks llama-fit-params
on an idle card: at 4 slots with an f16 KV cache Qwen3.8 needs 20004 MiB
on the GPU before its 1311 MiB MTP draft, about 21.3 GB in all, and the run
held 19.4 GB, so roughly 1.9 GB of it ran from host RAM; at 8 slots it
needed 22.3 GB. With a q8 KV cache it needs about 19.4 GB and fits, and
the re-run with every layer on the GPU reviewed the 32-file commit in 129 s
(370 s spilled) and the 13-file one in 126 s (242 s); on the 39 cases first
compared, 1534 s against 2474 s. Flint 1.1 Q3 (19840 MiB) also spilled a little. Every
bakeoff run now records the fit estimate beside the VRAM it got and warns
when the model did not fit.
