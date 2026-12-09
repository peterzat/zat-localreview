# zat-localreview

Local adversarial code reviewer for zat.env's `/codereview` Step 5.5, run by
`review-external.sh` as its local provider. Successor to
`~/src/qwen-2.5-localreview` (vLLM + Qwen2.5-Coder-14B), rebuilt in December
2026 on llama.cpp. README.md has the model choice and the measurements.

## Design couplings

- **zat.env's contract.** `review.py --system FILE --input FILE`; findings on
  stdout as `[SEVERITY] file:line -- description` or exactly `No issues
  found.`; status on stderr prefixed `[local]`; exit 0 always (fail-open).
  `review-external.sh` kills the provider at 300 s and discards its stdout,
  so review.py returns partial findings at `ZLR_DEADLINE` (270 s) instead.
- **This machine.** RTX 4000 SFF Ada (20 GB, 280 GB/s, 70 W cap, sm_89, no
  display), i5-13500, 62 GB RAM, CUDA 13.x, Python 3.10, Ubuntu 22.04. Other
  jobs sometimes hold VRAM: review.py checks free VRAM before the model
  loads and skips when the card is busy (README, "Sharing the GPU").
  `DEFAULT_MIN_FREE_MIB` in review.py was measured for the default profile
  on this card; re-measure it when the profile, its model files or
  llama.cpp change.

## Boundary with zat.env

This repo never modifies zat.env, and never reads or writes
`~/.config/claude-reviewers/.env` (zat.env's install owns it).
`integration/integration-guide.md` documents what zat.env should change; that
work happens in a zat.env session.

## Conventions

- `review.py` and `zlr/` are standard library only. The venv holds dev tools
  (cmake, ninja, huggingface_hub, pytest), not runtime dependencies.
- llama.cpp is pinned by commit in `setup.sh` and built into `vendor/`
  (gitignored). Bumping it means re-running the bakeoff on the production
  profile and diffing against the last result in `bench/results/`.
- Model files live in the shared HF cache (`~/.cache/huggingface`); never set
  `HF_HOME` per project. `zlr/hfcache.py` resolves them without
  huggingface_hub. The default profile pins its Hugging Face revision; a new
  model file means a new revision in `zlr/profiles.py` and a bakeoff run.
- The server listens on a Unix socket in `$XDG_RUNTIME_DIR/zat-localreview/`
  (mode 0700; `~/.cache/zat-localreview-run/` without a login session). No
  TCP port. `./gpu-release` stops it.
- Diffs are reviewed one file per request, fanned out across server slots
  (`zlr/chunking.py`). Single-prompt review of a branch diff measured a recall
  collapse in August 2026; do not regress to it.
- A profile in `zlr/profiles.py` is both what the bakeoff measures and what
  production runs. Change a profile only with a bakeoff run to back it.
- Each model runs at its vendor's sampling. Do not copy one model's
  temperature onto another.

## Testing

- `.venv/bin/pytest -q`: fast, no GPU. Covers output normalization, chunking,
  and review.py's contract against `tests/fake-llama-server/` and
  `tests/fake-nvidia-smi/`.
- `bench/bakeoff.py`: GPU, minutes to hours. Needs an idle card (run
  `./gpu-release` first). Results go to `bench/results/<label>.json`
  (gitignored: they quote private code); compare with `bench/compare.py`.
  `bench/PROTOCOL.md` is how a candidate is judged.
- `bench/defects.json` holds real defects from public repos on this machine,
  by commit. Entries from private repos live in
  `bench/cache/manifest-private.json` and `bench/cache/defects-private.json`
  (gitignored), merged in by `bakeoff.load_manifest()`; the repo is public,
  so never commit their names, paths, ids or diffs. Validate with
  `bench/validate_corpus.py bench/defects.json bench/cache/manifest-private.json`.
- Raw fixture text carries answer-key comments; the bakeoff strips them
  before review. Never score a model on unstripped fixtures.
