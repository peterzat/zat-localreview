## Review — 2026-12-07 (commit: 9c30500)

**Summary:** First-ever review before the first push: the whole committed tree (63 files, 9,343 lines) against the empty tree, plus one /codefix cycle. Tests: 58 passed before, 59 after (one contract test added). No BLOCKs; two WARNs remain that need a user decision and a bakeoff run.

**External reviewers:**
[local] started gemma4-union3 in 23.8s
[local] A single hunk exceeded the chunk budget and was truncated
[local] 63 files packed into 34 chunks
[local] A chunk failed: ServerError: HTTP 500: Context size has been exceeded. (x2)
[local] gemma4-union3 (off) -- 34 chunks, 16533 tokens out, 195.1s -- local inference -- $0.00
[qwen] Gemma 4 26B-A4B (3-sample union) -- local inference -- $0.00

**Built-in review:**
`/code-review high`: 3 findings, 2 kept after Step 6 (both NOTE; one style finding dropped). It reviewed only HEAD~1.

### Findings

[WARN] zlr/reviewer.py:189 — Production reviews of large diffs lose whole chunks to KV-cache exhaustion. Requires a user decision; not for /codefix.
  Evidence: This review's own run of review.py (gemma4-union3) on the 63-file diff logged `Context size has been exceeded` twice. server.log shows two concurrent requests (tasks 115 and 153) each with a ~27.9K-token prompt and three child slots, while released slots still held ~11K cached tokens each; llama-server then failed every in-flight task. chunk_budget() assumes the concurrent requests own all 65,536 cells, but production sends `cache_prompt=True` (reviewer.py:230) while the bakeoff always ran `cache_prompt=False` (bakeoff.py:340), so the measured configuration never exercised retained slot caches.
  Suggested fix: choose one, then re-run the bakeoff on the production profile: (a) `cache_prompt=False` in production to match what was measured, if that frees cells on release; (b) a safety margin in chunk_budget; (c) retry a context-exceeded chunk once after in-flight requests drain. Add a fake-server mode that 500s on large prompts.

[WARN] zlr/vote.py:418 — The union (vote=1) drops later samples' findings by location alone, ignoring severity and the unlocated case. Requires a user decision; not for /codefix.
  Evidence: `vote.vote([[NOTE a.py:10 "adds helper"], [BLOCK a.py:11 "command injection"], []], 1)` returns only the NOTE. README says many NOTEs merely describe the change, so a descriptive NOTE can suppress a real BLOCK/WARN within 2 lines. Findings with no parseable location (path "", line 0) all share one cluster, so a later sample's distinct unlocated finding is dropped. README documents location merging, not the severity loss.
  Suggested fix: keep the most severe member of a cluster (or cluster per severity), and never cluster line-0 findings. Either changes what gemma4-union3 does, so it needs a bakeoff run.

[WARN] review.py:95 — A replacement server was started before the old one exited, so `--fit` could measure VRAM the old process still held and silently spill layers to host RAM. (also qwen) Fixed.

[WARN] review.py:154 — When no chunk returned a result, review.py printed "No issues found.", which call_local relays as a clean verdict for an unreviewed diff. Fixed.

[WARN] zlr/server.py:24 — The `/tmp` runtime-dir fallback checked only the leaf, via `stat` (follows symlinks), and never the parent's owner. (security) Fixed.

[NOTE] zlr/server.py:34 — The fallback name `/tmp/zat-localreview-<uid>` is still predictable: with XDG_RUNTIME_DIR unset, another local user can pre-create it and make every local review fail open until reboot. Denial of service only. Also, a 0755 parent left from before the fix is now refused until `chmod 700` or reboot, and no test covers the fallback path or `_check_private_dir`. (security)

[NOTE] NOTICE:2 — Author's full name (NOTICE, LICENSE:188) and GitHub username (NOTICE:5, README.md) are committed. This is the intended Apache-2.0 attribution, and the repo already lives under that username; add to Accepted Risks if intended. (security; WARN in SECURITY.md, classified NOTE here)

[NOTE] zlr/findings.py:18 — `_LOC` backtracks quadratically on long runs without whitespace or colon (a 24,000-char line took 8.8 s), and parsing happens after the deadline check. ``[^\s`:](?:[^\s`]*[^\s`:])?`` is linear. (security, low confidence)

[NOTE] setup.sh:70 — Model weights are fetched by repo and filename with no revision or hash pin, and hfcache.resolve accepts any cached snapshot with that filename; pip dev tools are unpinned. (security)

[NOTE] bench/merge_corpus.py:22 — The private-repo filter is a denylist defaulting to empty; running without `--private` would write private repos' evidence into the tracked defects.json. (security)

[NOTE] bench/bakeoff.py:158 — Manifest commit ids reach `git log`/`git show` without `--end-of-options` or a hex check. (security, low confidence)

[NOTE] integration/integration-guide.md:59 — The secret-skip proposal argues from the server log only; finding text can quote a secret and is copied into CODEREVIEW.md. (security, low confidence)

[NOTE] zlr/hfcache.py:443 — `sorted(..., key=lambda p: p.stat().st_mtime)` raises FileNotFoundError on a dangling snapshot symlink even when the refs/main candidate exists; review.py then skips the review as "profile unusable".

[NOTE] review.py:83 — ensure_server is not bounded by ZLR_DEADLINE (lock wait 120 s + wait_ready 120 s + start 120 s can pass the 300 s kill). The outcome equals fail-open, so impact is low.

[NOTE] README.md:12 — Re-running the bakeoff elsewhere needs the corpus repos cloned under ~/src/<repo> (git_case_input uses check=True), and a public clone scores 35 defects and 12 clean commits, not 53 and 18, so its numbers are not comparable to the tables. Neither is stated. (claude-code)

[NOTE] README.md:130 — The workload table says requests run "4 at a time"; the shipped gemma4-union3 runs 2 requests of 3 samples on 6 slots.

External reviewer (qwen tag; this repo's own gemma4-union3) raised 134 findings (43 BLOCK, 56 WARN, 35 NOTE). About half target the planted bugs in bench/fixtures or files inside the zat.env corpus patches, which are test data. The rest were checked against the code and are invalid (for example setup.sh:55, server.py:83, reviewer.py:83, context.py:97, setup.sh:70), except review.py:90/102, merged into the review.py:95 WARN.

### Fixes Applied

- [WARN] review.py:95 — new `signal_and_wait()`; a profile switch escalates SIGTERM to SIGKILL, and every kill waits (up to 10 s) for the process to exit before `server.start()`. ProcessLookupError counts as exited.
- [WARN] review.py:154 — when the review completed but no chunk ran, stdout stays empty and stderr says `no chunk was reviewed, skipping`; the deadline path is unchanged. Fake server gained an `error` mode; new test `test_all_chunks_failed_is_not_clean`.
- [WARN] zlr/server.py:24 — `_check_private_dir()` lstat-checks the leaf always and the `/tmp` parent on the fallback (real directory, owned by the user, mode 0700); gpu-release mirrors the checks with `find -P` and exits 1 on failure.

### Accepted Risks

None.

<!-- REVIEW_META: {"date":"2026-12-07","commit":"9c30500","reviewed_up_to":"9c305007058517df3c72207c2ed0c75333d83d1b","base":"4b825dc642cb6eb9a060e54bf8d69288fbee4904","tier":"full","block":0,"warn":2,"note":11} -->
