# zat-localreview

Local code reviewer for [zat.env](https://github.com/peterzat/zat.env)'s
`/codereview` (Step 5.5), run by `review-external.sh` as its local provider
next to the cloud reviewers. It serves one model with llama.cpp on one
GPU and reviews a diff one file per request, fanned out across server
slots. When another process holds enough VRAM to make loading the model
unreliable, it skips the review and says why (see "Sharing the GPU").

It is tuned for one machine: an RTX 4000 SFF Ada (20 GB, 280 GB/s, 70 W
cap), an i5-13500 with 62 GB of RAM, Ubuntu 22.04 and CUDA 13. The model
choice, slot counts and context sizes were measured there; on other
hardware, re-run the bakeoff before trusting them.

Successor to [qwen-2.5-localreview](https://github.com/peterzat/qwen-2.5-localreview)
(vLLM, Qwen2.5-Coder-14B-AWQ, August 2026). Rebuilt in December 2026 because the model field and the
tooling both moved: the 2026 dense models carry a 248K vocabulary whose
embeddings AWQ leaves in BF16, the strongest new models are MoE or hybrid
attention that fit this card only as GGUF or with experts in host RAM, and
llama.cpp now has multi-token-prediction drafting and Unix-socket serving.

## Status

The reviewer is **Gemma 4 26B-A4B** (unsloth UD-Q4_K_XL GGUF with its MTP
draft), thinking off, diff lines numbered, each file reviewed by three
samples whose findings are all kept (profile `gemma4-union3`, the
default). On 53 real defects from repos on this machine, 46 of which got
past `/codereview` when they were written, blind judges found it names 13
on average (10 to 15 over three runs); on defect-free diffs it raises about
3 findings per review that are wrong (2.95 to 3.15).
The slowest corpus case, a 29-file commit, took 59 s. The low-noise alternative,
`gemma4-think2k` (2048-token thinking budget), finds about 9.5 with under
one wrong finding per review, and takes up to 4.5 minutes.

End to end, `review.py` run from inside zat.env on a five-commit diff (5
files, 53 KB) loaded the model in 3.5 s and returned in 18.5 s, with every
stdout line in zat.env's `[SEVERITY] file:line -- description` form.

The choice, the measurements behind it, and the candidates that lost are
under "Choosing the model". `bench/PROTOCOL.md` is the decision rule and its
two amendments.

## Install

```bash
git clone https://github.com/peterzat/zat-localreview ~/src/zat-localreview
cd ~/src/zat-localreview
./setup.sh            # venv, llama.cpp at the pinned commit, model files at the measured revision
.venv/bin/pytest -q   # fast tests, no GPU
```

Then configure zat.env per `integration/integration-guide.md`.

## How a review runs

1. zat.env runs `review.py --system FILE --input FILE`.
2. `review.py` starts (or reuses) one `llama-server` per user on a Unix
   socket in `$XDG_RUNTIME_DIR/zat-localreview/`. An idle server unloads the
   model after 30 minutes and reloads it on the next request. Before the
   model loads, `review.py` checks free VRAM and skips the review when the
   card is busy.
3. Each diff line is prefixed with its line number in the new file
   (`zlr/annotate.py`), so the model copies line numbers instead of
   counting them from hunk headers.
4. The diff is split per file (per hunk for files too large for a request),
   each chunk gets the commit preamble, and chunks run in parallel, two at a
   time. A chunk the server refuses because two large chunks filled its KV
   cache together is retried on its own afterwards.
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

## Sharing the GPU

Other jobs on this machine sometimes hold VRAM. Before the model loads,
`review.py` reads free memory with `nvidia-smi`. Below `ZLR_MIN_FREE_MIB`
(19,800 MiB by default) it does not load the model, prints a status line
like this one, and exits 0 with no findings:

```
[local] GPU busy: 11659 MiB free, gemma4-union3 needs 19800 MiB; skipping. On the card: 762486 python 8352 MiB
```

- The check runs before a new server starts, and before the first request
  to a server that has unloaded its model to sleep. A sleeping server
  holds about 190 MiB of its own, which counts as free. An awake server
  already holds its memory and is not checked.
- If `nvidia-smi` is missing or fails, a status line says so and the model
  loads without the check. `ZLR_MIN_FREE_MIB=0` turns the check off.
- Processes on the card are listed by pid, executable name (no path) and
  memory.

The default admits an idle card (20,019 MiB free) and another process's
bare CUDA context, and little more, because loading beside anything
larger is unreliable. Measured December 2026 on a 7-file diff (zat.env
`4415f5c~3..4415f5c`) with the check off, after `./gpu-release`, while a
torch tensor in another process held memory:

| Free MiB | Outcome |
|---|---|
| 20,019 (idle) | normal, 21 to 23 s |
| 19,851 (bare torch context) | normal, 20 to 24 s, 3 runs |
| 19,799 | normal, 23 s |
| 19,747, 19,727, 19,697 | load failed: `cudaMalloc failed: out of memory` |
| 19,645, 19,595, 19,543 | normal, 22 to 25 s |
| 19,491 | load aborted: `CUDA error: out of memory` |
| 19,389, 19,339, 19,235 | normal, 24 to 26 s |
| 19,083 | load aborted: `CUDA error: out of memory` |
| 18,827 (1 GiB held) | load failed: `cudaMalloc failed: out of memory` |
| 11,659 (8 GiB held) | loaded, then aborted mid-review; 4 of 7 chunks failed |
| 5,515 (14 GiB held) | load failed: `cudaMalloc failed: out of memory` |

Earlier runs (December 8) with 4 GiB and 11 GiB held finished in 39 s
and 87 s. The cause is `--fit`: it sizes the model without the MTP draft
(`server.log`: "failed to measure the memory of the extra model, fitting
without it") and fills the card to its 512 MiB target. Whether the draft's
context and compute buffers then fit depends on where fit's split between
GPU and host RAM lands, so success and failure alternate as free memory
falls, and no threshold below an idle card picks out only the good bands.
Fitting with room for the draft (a larger `--fit-target`) might make
partial fits reliable; that changes the served configuration and has not
been measured.

When the server fails anyway, the status line says why:

- A server that exits while loading: `review failed: RuntimeError:
  llama-server exited with status 1: ggml_backend_cuda_buffer_type_alloc_buffer:
  allocating 132.17 MiB on device 0: cudaMalloc failed: out of memory`.
  The quoted line is the last out-of-memory error the server logged during
  this load or review, or else its last error.
- Chunks that fail mark the review PARTIAL, and if the server died, its
  error is named: `gemma4-union3 (off) -- 7 chunks, 411 tokens out, 35.6s,
  PARTIAL: 4 of 7 chunks failed (server exited: CUDA error: out of memory)
  -- local inference -- $0.00`.

zat.env's `/codereview` Output Summary quotes any local status line that
says skipped, failed, timed out or partial, so these are the lines the
user sees.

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
| Requests | many independent ones, one per file, 2 at a time (3 samples each) | one stream, turn after turn |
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

The decision rule is `bench/PROTOCOL.md`, written before any results were
read, and its two amendments, made after (each says why): rank by judged
recall rather than line-window recall (amendment 1), and set the gates from
how `/codereview` actually runs, with a 10-minute ceiling instead of 270 s
and elimination only for a hard limit or domination (amendment 2).

### How candidates were measured

Suites (`bench/bakeoff.py`):

- **defects**: 53 real defects in 51 commits from repos on this machine
  (28 Python, 14 shell, 5 Swift, among others), each with the commit that
  introduced it, the commit that fixed it, and a line window. 46 of them
  were introduced after the repo adopted `/codereview`. This repo's
  `bench/defects.json` lists the 35 defects and 12 clean commits from public
  repos; the 18 defects and 6 clean commits from private repos stay on that
  machine (`bench/merge_corpus.py`), as do the per-run results and the
  judges' verdicts, which quote private code. The numbers below cover all 53.
  Re-running the bakeoff needs the corpus repos cloned under `~/src`; a
  public clone can score only the 35 public defects.
- **clean**: 18 commits with no later fix, and **real**: two large branch
  diffs. Findings here are judged for precision.
- **needle** (a planted bug at the head, middle and tail of three large
  branch diffs) and **fixtures** (12 synthetic diffs): sanity checks. Every
  modern candidate passed them, so they do not rank anything.

Scoring:

- **Judged recall.** For each defect, a blind judge (a Claude agent with the
  repo, the recorded description and the fix commit) decides whether any of
  a config's findings on that file names the actual bug. Sets are
  anonymized and shuffled across configs (`bench/judge.py recall-pool`).
- **Judged precision.** Every actionable finding on the clean and real
  diffs is labeled defect, minor, invalid or unverifiable by a judge reading
  the code at that commit (`bench/judge.py pool`). Noise below is invalid
  findings per review over those 20 diffs: what Step 6 has to reject.
- **Why not line-window recall.** The original metric counted a defect as
  found when a finding landed within 3 lines of it. Every config's count
  matched what its findings would score placed at random on the file's
  added lines (`bench/breakdown.py --chance`): Gemma 4 19 against 18.0,
  Qwen3-Coder 36 against 37.5. It measured how many findings a model put on
  the file, not whether it found the bug.

### Results

Best measured configuration per model (judged recall of 53; noise per
defect-free review; findings per defect commit; slowest case):

| Model and config | recall | invalid / review | findings / commit | max wall | verdict |
|---|---:|---:|---:|---:|---|
| **Gemma 4 26B-A4B, union of 3 samples, lines numbered** | **13.0 (10 to 15, 3 runs)** | 3.05 | 11.1 | 59 s | **default** (`gemma4-union3`) |
| Gemma 4 26B-A4B, 2048-token thinking, lines numbered | 9.5 (8, 11) | 0.88 | 3.3 | 286 s | alternative (`gemma4-think2k`) |
| Gemma 4 26B-A4B, one sample | 9.6 (8 to 12, 5 runs) | 2.3 | 7.0 to 7.7 | 44 s | the baseline the levers move |
| Qwen3.8-27B, thinking off | 8 (11, 5) | 2.7 to 2.85 | 7.8 to 9.2 | 190 s | dominated |
| Qwen3.8-27B Fable-5 coding distill | 9 | 2.6 | 7.3 | 301 s | dominated |
| Nemotron 3.5 Lightning 30B-A3B | 10 | 13.5 actionable* | 41 | 92 s | dominated |
| Qwen4-35B-A3B, thinking off | 4 | 1.2 actionable* | 3.8 | 87 s | does not fit; low recall |
| gpt-oss-20b, reasoning low | 3 | 0.6 | 2.0 | 38 s | quiet because it finds little |
| Qwen3-Coder-30B-A3B | 1 | 14.1 actionable* | 51 | 169 s | volume without detection |
| Qwen2.5-Coder-14B (the August incumbent) | 0 | 0 | 0.1 | 46 s | finds nothing real |
| North Mini Code 1.0, 1024-token budget | not judged | 26.9 actionable* | 52 | 438 s | volume |
| Devstral Small 2 24B | stopped | | | over 600 s on 4 cases | over the gate |
| Ternary Bonsai 2.5 27B (Q2_0, 12 GB), one sample | 10.5 (13, 8) | 3.1 | 9.4 | 180 s | matches one Gemma 4 sample at 3x the time |
| Ternary Bonsai 2.5 27B, union of 3 samples | 10 | not judged | 17.0 | 396 s | dominated: 88 s median per commit (Gemma's union: 13 s), 3 cases past the 270 s deadline |
| Flint 1.1 Q3, 1024-token budget | 7 | 3.75 | 10.6 | 309 s | dominated; most chunks hit the output cap |

\* Actionable findings per clean diff, not judged; the volume settles it.

Gemma 4 levers (thinking off and diff lines numbered unless noted):

| Config | recall | invalid / review | minor / review | max wall |
|---|---:|---:|---:|---:|
| one sample (mean of 5 runs) | 9.6 | 2.3 | 0.8 | 44 s |
| union of 3 samples (3 runs) | 13.0 | 3.05 | 1.2 | 59 s |
| 2 of 3 samples agree | 9 | 2.20 | 0.55 | 56 s |
| file context (`zlr/context.py`) | 7 | 1.30 | 0.45 | 83 s |
| union of 3 with file context | 7 | 2.25 | 0.70 | 86 s |
| review hints in the prompt (`zlr/hints.py`) | 11 | 2.45 | 0.55 | 43 s |
| temperature 0.7 (vendor: 1.0) | 11 | 2.35 | 0.80 | 41 s |
| thinking, 2048-token budget (2 runs, one without numbering) | 9.5 | 0.88 | 0.20 | 286 s |
| thinking, 2048 tokens, union of 3 | | | | 613 s (over the gate) |

### What the measurements showed

- **The old incumbent was silent, not precise.** Qwen2.5-Coder-14B found
  all 9 needles and nothing real: 467 of its 473 per-file answers on real
  code were "No issues found." August kept it for having no false
  positives.
- **Volume is not detection.** Qwen3-Coder put 1533 findings on the 53
  defect files and named one defect; its findings were generic ("missing
  error handling") or wrong. Nemotron and North Mini Code behave the same
  way at 41 to 52 findings per commit.
- **Numbering diff lines fixes citations.** Without it, 6 of Gemma 4's 10
  correct findings pointed elsewhere, some by hundreds of lines (positions
  in the diff, not the file). With each line prefixed by its new-file
  number (`zlr/annotate.py`), it put all 9 needles on the exact line, at 14%
  more prompt tokens. A finding at the right line is one Step 6 can verify.
- **Samples of one model find different defects, so the union raises
  recall.** Over five runs, some defects were found every time and others
  once or twice; three samples catch more of the occasional ones (predicted
  13.0, measured 13.0 over three runs). Requiring samples to agree drops exactly those, so it
  does not raise recall (9), and it cuts little noise because the model
  repeats its mistakes. llama-server decodes the samples from one prefill,
  so three cost 37% more time, not three times. See "Several samples per
  file" above.
- **Thinking cuts noise; context and hints do not help.** A 2048-token
  thinking budget kept recall (9.5) and cut invalid findings by 60%. Showing
  the whole file around each change cut noise on one sample but halved the
  union's recall (14 to 7): with the file in view the model argues itself
  out of real bugs as well as false ones. Prompt rules aimed at the
  commonest mistakes changed nothing, and neither did a lower temperature.
- **Severity carries no signal.** Judges found BLOCKs no more often right
  than WARNs, so filtering by severity would not cut noise.
- **Dense models are slow here, and a silent spill made them look slower.**
  This card reads about 280 GB/s at a 70 W cap; a dense 27B at 4 bits reads
  15 GB per token. With `-c` set explicitly, llama.cpp's `--fit` moves
  layers to the CPU instead of shrinking the context, and says so only at
  trace level: the first Qwen3.8-27B runs had about 1.9 GB in host RAM. With
  a q8 KV cache it fits, and a 32-file commit took 129 s instead of 370 s.
  Every bakeoff run now records the fit estimate beside the VRAM it got
  (`bench/fitcheck.py`). Qwen4-35B-A3B is 56B parameters in all and cannot
  fit at any quantization.
- **Serving knobs, Gemma 4.** MTP drafting saves 13% overall (it slows
  prefill 5% and speeds decode more); adding n-gram drafting changes
  nothing; a single sample needs 4 slots, three samples 6.

### Why the union

Measured, the choice is between the union (13 of 53 on average, about 3
invalid findings per review, under a minute) and thinking (9.5, under one, up to
4.5 minutes). 46 of the 53 defects were introduced after their repo
adopted `/codereview`, so they are bugs the rest of the pipeline let
through, and each extra one the local reviewer names is one nothing else
caught. The cost of the union's extra noise is about two more findings
per review for Step 6 to reject, against the 0 to 10 findings the built-in
`/code-review high` already sends it; judges rejected these with a short
read of the code. The union is also the faster of the two.

### Limitations

- 53 defects is a small sample. One run's judged recall carries about 3
  defects of binomial noise, so differences of 2 or 3 between single runs
  are not evidence. The shipped config ran three times: judged recall 14,
  10 and 15, invalid findings per review 3.05, 3.15 and 2.95.
- Judges are Claude agents, the same family that triages in Step 6, and
  they disagree on some borderline findings (one that names the right code
  but the wrong consequence).
- The corpus is mostly Python and shell from this machine's repos; other
  languages are thinly covered.
- The union merges findings by location, so two different problems within
  2 lines of each other become one, in the earliest answer's wording, even
  when that is a NOTE and the dropped one a BLOCK. Wording a merged finding
  by its most severe member was measured instead: it found no more defects
  and added noise (3.18 invalid findings per review against 3.05).
- Judged findings on the defect commits that are not the known defect are
  not scored; some may be real bugs nobody recorded.
- Only BLOCK and WARN findings were judged. The model also emits NOTEs,
  some of which merely describe the change ("added helper `has_copy`");
  Step 6 sees those too.

### Not benchmarked

- **DeepSeek-V4.1-Flash-Coding** (nace-ai GGUF): 71.8 GB of weights plus a
  110.6 GB engram table. It does not fit in 20 GB of VRAM plus 62 GB of RAM
  at any offered quantization.

## License

Apache-2.0; see `LICENSE` and `NOTICE`.
