# Integrating zat-localreview with zat.env

This repo never edits zat.env or `~/.config/claude-reviewers/.env`. This
guide lists what to change there, by hand or in a zat.env session.

## 1. Point the local provider at this repo

In `~/.config/claude-reviewers/.env` (owned by `zat.env-install.sh`):

```bash
# --- Local ---
LOCAL_REVIEW_SCRIPT=${HOME}/src/zat-localreview/review.py
LOCAL_REVIEW_VENV=${HOME}/src/zat-localreview/.venv
LOCAL_MODEL="Gemma 4 26B-A4B (3-sample union)"
```

`review-external.sh` sources this file under `set -a`, so the optional
`ZLR_*` settings below can go in the same file and reach `review.py`:

| Variable | Default | Effect |
|---|---|---|
| `ZLR_PROFILE` | `gemma4-union3` | model profile from `zlr/profiles.py`; `gemma4-think2k` is the low-noise alternative |
| `ZLR_MODE` | profile's first mode | reasoning mode (`off`, `low`, ...) |
| `ZLR_DEADLINE` | 270 | seconds before `review.py` returns partial findings |
| `ZLR_SLEEP_IDLE` | 1800 | idle seconds before the server unloads the model |
| `ZLR_MIN_FREE_MIB` | 19800 | free VRAM (MiB) needed before the model loads; below it the review is skipped; 0 turns the check off |

`LOCAL_REVIEW_VENV` must contain `bin/python3`; `./setup.sh` creates it.

Verify outside `/codereview`:

```bash
git -C ~/src/zat.env diff HEAD~1 > /tmp/d.txt
~/src/zat-localreview/.venv/bin/python3 ~/src/zat-localreview/review.py \
  --system ~/src/zat-localreview/bench/system.txt --input /tmp/d.txt
```

Then `/codereview external HEAD~1..HEAD` in any repo runs it through the
real path.

## 2. Keep the deadline below the provider timeout

`review-external.sh` kills a provider at `REVIEW_TIMEOUT` (300 s) and
discards its stdout, so a killed review loses every finding. `review.py`
returns what it has at `ZLR_DEADLINE` (270 s) instead. If `REVIEW_TIMEOUT`
changes, set `ZLR_DEADLINE` to at least 20 s less.

## 3. zat.env changes (done)

zat.env made the changes this section used to recommend, pushed
2026-12-08:

- `zat.env-install.sh`'s commented local block points at this repo and
  Gemma 4, not `~/src/qwen-2.5-localreview`.
- `call_local` tags findings `(local)` and prints status as `[local]`.
- `review-external.sh --providers` runs a subset of providers.
  `/codereview` starts the local reviewer in the background after Step 3
  with `--providers local` and collects it at Step 5.5, so its run overlaps
  the rest of the review.
- When the secret check fires, the local reviewer's output, findings and
  status alike, is deleted unread (`[local] Discarded (secret in diff).`):
  a finding can quote the secret, and `CODEREVIEW.md` is committed.
- A configured local reviewer that cannot run says why
  (`[local] Cannot run: ...`), and the Output Summary quotes any local
  status line that says it was skipped, could not run, timed out, failed,
  or returned partial results.

The local provider still runs under the shared `REVIEW_TIMEOUT` (300 s),
so section 2 still applies.

## 4. Operating notes

- One `llama-server` per user, on a Unix socket in
  `$XDG_RUNTIME_DIR/zat-localreview/`. The first review after boot or after an
  idle unload pays the model load (see README for the measured time); later
  reviews reuse the loaded model.
- `./gpu-release` stops the server and frees the card.
- Other jobs may hold VRAM. Before the model loads (a new server, or a
  sleeping one about to wake), `review.py` checks free VRAM and, below
  `ZLR_MIN_FREE_MIB`, skips with a status line naming the processes on the
  card:
  `[local] GPU busy: 11659 MiB free, gemma4-union3 needs 19800 MiB; skipping. On the card: 762486 python 8352 MiB`.
  Without `nvidia-smi` it loads as before and says so. README, "Sharing the
  GPU", has the measurements behind the default: a load beside more than
  another process's bare CUDA context sometimes fails or crashes
  mid-review.
- If the server dies mid-review anyway, the final status line marks the
  review PARTIAL, counts the failed chunks and quotes the server's error,
  for example `PARTIAL: 4 of 7 chunks failed (server exited: CUDA error:
  out of memory)`. A server that exits while loading has its logged error
  quoted in the `review failed` line.
