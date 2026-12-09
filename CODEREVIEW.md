## Review — 2026-12-09 (commit: 6f657e1)

**Summary:** Refresh review of 1 unpushed commit against origin/main (13 files, +699/-85). The commit adds a free-VRAM check before the model loads (zlr/gpu.py, review.py check_vram), quotes the server's logged error when it dies (zlr/server.py last_error), counts failed chunks as PARTIAL, and treats a zombie as dead in pid_alive. It also updates the docs. Every changed file is in the focus set. Tests: 100 passed at baseline, 101 after one /codefix cycle (one test added). Both WARNs fixed; the post-fix security pass found nothing new.

**External reviewers:**
[local] started gemma4-union3 in 4.0s
[local] gemma4-union3 (off) -- 13 chunks, 3496 tokens out, 30.8s -- local inference -- $0.00
OpenAI, Google: none configured.

**Built-in review:**
`/code-review high`: 8 findings, 8 kept after Step 6 (2 WARN, 6 NOTE; several merged with findings from other finders).

### Findings

[WARN] zlr/gpu.py:24 — nvidia-smi output is decoded strictly (`text=True`). A process on the card whose name or path is not valid UTF-8 raises UnicodeDecodeError, which is not a QueryError, so check_vram (review.py:131, 140) does not catch it. On the sleeping-server path compute_apps runs on every review, so a free card fails the review ("review failed: UnicodeDecodeError") when it should load or print "cannot read free VRAM". (also claude-code, also security)
  Evidence: `subprocess.run(argv, ..., capture_output=True, text=True, timeout=TIMEOUT)`; check_vram catches only `gpu.QueryError`.
  Fixed.

[WARN] review.py:86 — pid_alive reads `/proc/<pid>/stat` with strict `read_text()`. This commit calls it outside the fail-open try, in the except handler (review.py:249) and after the review (review.py:258). If the dead server's PID has been reused by a process whose comm is not valid UTF-8, UnicodeDecodeError escapes main(), and review.py exits 1 with a traceback. That breaks the "exit 0 always" contract and loses the partial findings. The chance is low, the fix is one argument. (claude-code, also security)
  Evidence: `stat = Path(f"/proc/{pid}/stat").read_text()` catches only OSError; review.py:249 runs inside `except Exception`, and review.py:258 runs after the try.
  Fixed.

[NOTE] zlr/gpu.py:27 — On TimeoutExpired, `subprocess.run` kills nvidia-smi and then waits with no bound. If nvidia-smi is stuck in the driver (uninterruptible sleep), review.py hangs past its deadline until review-external.sh kills it at 300 s. Separately, review.py:137: when the sleeping-server compute_apps call fails, `apps` stays None, so a low-memory card queries again and waits out a second 10 s timeout while it holds the start lock. (security, also claude-code)

[NOTE] review.py:144 — The GPU-busy status line names other processes on the card by executable base name. /codereview copies local status lines into CODEREVIEW.md, which is committed, so a binary named after a private project would land in a public repo's history. `python` is the likely case. Requires a user decision; not for /codefix: list only pid and MiB, or record the base-name listing under Accepted Risks. (security)

[NOTE] zlr/server.py:117 — last_error quotes the log line verbatim. A line that carries an absolute path (for example llama-server's "failed to load model, '<path>'") would put the home directory into a status line and so into CODEREVIEW.md. This is unlikely in practice: profiles.resolve checks the model file exists, the trailing "exiting due to model loading error" line usually wins, and the ggml_abort form drops its path through the regex group. (claude-code, low confidence)

[NOTE] review.py:258 — The "(server exited: ...)" attribution can be missing or wrong. A server that is still releasing its CUDA context after its socket closed is not yet a zombie, so pid_alive is True and the reason is omitted. A concurrent review that replaced the server makes the quoted error that server's. Both affect only the status line. (also claude-code, medium confidence)

[NOTE] review.py:120 — ZLR_MIN_FREE_MIB's default (measured for gemma4-union3) applies to every profile, and the message says "<profile> needs 19800 MiB". A smaller ZLR_PROFILE would be skipped without need. Production runs only the default profile, and CLAUDE.md records that the value is per-profile. (also claude-code)

[NOTE] zlr/client.py:72 — sleeping() catches only OSError. http.client.HTTPException subclasses that are not OSError (IncompleteRead, BadStatusLine) escape and fail the review, though the docstring promises False. Fail-open still holds; health() has the same pattern. (also claude-code)

[NOTE] review.py:67 — With allow_zero, a negative ZLR_MIN_FREE_MIB is rejected as "must be positive", although 0 is accepted. (claude-code)

[NOTE] 6f657e1 — The commit bundles the GPU check and its failure diagnostics with a rewrite of integration-guide section 3, which records unrelated zat.env changes pushed 2026-12-08. The commit message itemizes both, and the guide change is documentation, so this is a NOTE, not a block. (medium confidence)

[NOTE] review.py:267 — Re-checked, still open: a partial review whose finished chunks found nothing prints "No issues found."; PARTIAL appears only on stderr. Failed chunks now take this path too. This is mitigated now that zat.env's Output Summary quotes partial status lines. (security)

[NOTE] review.py:270 — Re-checked: failed chunks now mark PARTIAL (`PARTIAL: N of M chunks failed`), which resolves that part of the prior NOTE. A hunk truncated to fit the chunk budget, or a file dropped for an oversized `diff --git` line, still yields a verdict without PARTIAL. (security)

[NOTE] review.py:216 — Re-checked, still open: input that is not valid UTF-8 is replaced without a status line. (security)

[NOTE] Carried from prior reviews, unchanged by this push: review.py:185 (a deadline at or below about 120 s means a wedged server is never restarted); zlr/server.py:41 (the fallback server.log grows without rotation, the fallback socket path is near the AF_UNIX limit, and a stale server.pid survives reboots); zlr/hfcache.py:29 (a pinned revision requires re-running setup.sh); zlr/vote.py:38 (unlocated findings are never merged); setup.sh:25 (unpinned tools); bench/merge_corpus.py:35 (`--private` denylist); bench/validate_corpus.py:59 (`bad_fields` untested); bench/bakeoff.py:62 (a non-string manifest value raises TypeError).

[NOTE] zlr/vote.py:13 — The union merges by location only, so a NOTE can hide a BLOCK within 2 lines. Accepted; see Accepted Risks.

Resolved since the prior review: integration/integration-guide.md:73 (the split fallback path; the text was removed in the section 3 rewrite) and integration/integration-guide.md:59 (the secret-skip proposal; zat.env now discards the local output when a diff holds a secret).

The local reviewer (`(local)`, this repo's gemma4-union3) raised 26 findings (6 BLOCK, 15 WARN, 5 NOTE). Each was checked against the code, and none was kept:
- `partition`/`rpartition` always return 3-tuples, so review.py:91 cannot raise IndexError.
- review.py:249 calls server_exit only when `log` is set.
- `failed += 1` runs in drain's own loop, not in a worker thread.
- gpu.py joins `r[1:-1]` precisely so names with commas parse (tests/test_gpu.py:31).
- The fake server's `self._send` is followed by `ANSWERED.set(); return`, and its `os._exit` calls are the intended crash simulation.
- The test suite targets Linux only.

### Fixes Applied

- [WARN] zlr/gpu.py:24 — (also claude-code, also security) `_query` passes `encoding="utf-8", errors="replace"` to subprocess.run in place of `text=True`. New test `test_apps_name_not_utf8`; the fake nvidia-smi writes its process list as bytes so a test can send 0xff.
- [WARN] review.py:86 — (claude-code, also security) pid_alive reads `/proc/<pid>/stat` with `errors="replace"`. A replaced byte can never equal "llama-server", so the recycled-PID guard is unchanged.

### Accepted Risks

- zlr/vote.py: the union keeps a cluster's earliest wording, by location only, even when a later member is more severe. Measured in December 2026 and not adopted (vote.py docstring, README "Limitations"). Accepted 2026-12-07.
- Author attribution in LICENSE, NOTICE and README (Apache-2.0, intended). Recorded in SECURITY.md Accepted Risks, 2026-12-07.

---
*Prior review (2026-12-07): Refresh review of 05fca73. It fixed two WARNs (a clean verdict for zero chunks, and a traceback on non-UTF-8 input) and left 10 NOTEs.*

<!-- REVIEW_META: {"date":"2026-12-09","commit":"6f657e1","reviewed_up_to":"6f657e184bccc5c052f907c13ad781411f0938e9","base":"origin/main","tier":"refresh","block":0,"warn":2,"note":13} -->
