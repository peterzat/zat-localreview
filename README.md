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

Model selection is in progress. `review.py` ships a placeholder profile
until the bakeoff in `bench/` decides. Interim results are below.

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
3. The diff is split per file (per hunk for files too large for a slot), each
   chunk gets the commit preamble, and chunks run in parallel, one per slot.
4. Findings are normalized to `[SEVERITY] file:line -- description`, merged,
   and printed. At 270 s `review.py` returns what it has, because zat.env
   discards the output of a provider it kills at 300 s.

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

| Config | needle | defects (near) | act/clean diff | max wall s |
|---|---:|---:|---:|---:|
| Gemma 4 26B-A4B, thinking off | 9/9 | 19/53 | 2.5 | 38 |
| Qwen4-35B-A3B, thinking off | 8/9 | 11/53 | 1.2 | 87 |
| Qwen4-35B-A3B, reasoning low | 9/9 | stopped | | 317 |

Qwen4 with reasoning at `low` fails the time gate: on a 15-file branch diff
it took 317 s. With thinking off it is within budget, but fit places part of
its experts in host RAM, and it takes three to four times as long as Gemma 4
on the same needle diffs. Gemma 4 leads it on recall in every defect class
(security: 4 of 16 against 1 of 16) at under half the time.
