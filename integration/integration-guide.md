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

## 3. Recommended zat.env changes (for a zat.env session)

1. **Install template.** `zat.env-install.sh` writes a commented `Local
   (qwen)` block pointing at `~/src/qwen-2.5-localreview` and
   `Qwen/Qwen2.5-Coder-14B-Instruct-AWQ`. Point it at this repo and the
   chosen model. zat.env's README (the external-reviewers paragraph, and the
   Windows "not applicable" list) also describes the old Qwen reviewer.
2. **Provider name.** `call_local` tags findings `(qwen)`, prints status as
   `[qwen]`, and defaults `LOCAL_MODEL` to Qwen2.5-Coder. The reviewer is no
   longer necessarily a Qwen model. Suggest `(local)` and `[local]`.
   `review.py` already prefixes its status lines `[local]`; until the rename,
   `call_local` also prints its own `[qwen] <LOCAL_MODEL> -- local inference`
   line, because it looks for `[qwen]` in the script's stderr (seen in this
   repo's first review, December 2026). `tests/test-review-external.sh`
   asserts the `(qwen)` tag in its demux tests.
3. **Secret-skip rule.** `/codereview` Step 5.5 skips every external reviewer
   when the diff contains a secret, because the cloud providers would receive
   it. The local reviewer sends nothing off the machine, so it is safe to
   *run* before the secret check (item 4). Its *findings* are not: a finding
   can quote the secret, and findings are written to `CODEREVIEW.md`, which
   is committed and pushed. So keep the rule's outcome for the local
   reviewer too: when the secret check fires, discard its output. That needs
   a way to run `review-external.sh` with only the local provider (an option
   or an environment variable), and Step 5.5 wording for a provider whose
   output is dropped. Local logs: `llama-server` here logs to `server.log`
   in its 0700 runtime directory (`$XDG_RUNTIME_DIR/zat-localreview/`, a
   tmpfs; without a login session `~/.cache/zat-localreview-run/
   zat-localreview/`, which persists) and does not log prompt text at the
   default verbosity.

4. **Start the local reviewer at Step 2.** Measured over 143 `/codereview`
   runs in `~/src` (December 2026): Step 5.5 starts a median 17.6 minutes
   into a review (p10 3.1, p90 29.8), and the built-in `/code-review high`
   has usually finished 10 minutes before then, so nothing overlaps Step
   5.5 and the local reviewer's whole run adds to the review. External
   review waits until Step 5.5 only because the secret-skip rule must see
   Steps 4 and 5 first, and that rule exists because cloud providers would
   receive the diff. The local reviewer sends nothing off the machine.
   Launching it in the background at the end of Step 2, alongside
   `/security`, and collecting it at Step 5.5 would hide its run in most
   reviews. This needs `review-external.sh` (or the skill) to run the local
   provider on its own, a longer timeout for it than the 300 s cloud
   timeout, and the Step 5.5 wording to cover a provider that is already
   running. This repo's first review (December 2026) fits the pattern:
   Step 5.5 started 17 minutes in, after `/security`, and the local
   reviewer then ran alone for 3 min 16 s on a 63-file diff. Claude Code
   moved that Step 5.5 command to the background after 180 s; the review
   handled it, but the skill could launch it in the background explicitly.

## 4. Operating notes

- One `llama-server` per user, on a Unix socket in
  `$XDG_RUNTIME_DIR/zat-localreview/`. The first review after boot or after an
  idle unload pays the model load (see README for the measured time); later
  reviews reuse the loaded model.
- `./gpu-release` stops the server and frees the card.
- The GPU is assumed to be dedicated to this reviewer. Another CUDA process
  holding VRAM can make the model load with layers on the CPU, which is slower
  and may miss the deadline.
