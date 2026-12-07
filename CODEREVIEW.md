## Review — 2026-12-07 (commit: ec8f32a)

**Summary:** Full review of 9 unpushed commits against origin/main (22 files, +357/-83): follow-ups to the first review (KV-full retry, deadline-bounded server start, runtime dir under ~/.cache, model revision pin, linear location regex, line-list parsing, manifest validation, docs), plus one /codefix cycle. Tests: 73 passed before, 74 after (one contract test added). No BLOCKs. One WARN remains and needs a user decision.

**External reviewers:**
[local] gemma4-union3 (off) -- 22 chunks, 4309 tokens out, 31.2s -- local inference -- $0.00
[qwen] Gemma 4 26B-A4B (3-sample union) -- local inference -- $0.00

**Built-in review:**
`/code-review high`: 8 findings, 8 kept after Step 6 (1 WARN, 7 NOTE).

### Findings

[WARN] review.py:186 — A review the deadline cut off before any chunk finished prints "No issues found.", which zat.env relays as a clean verdict for an unreviewed diff. (also security) Requires a user decision; not for /codefix.
  Evidence: The guard at review.py:181 that suppresses stdout when no chunk ran applies only when `result["complete"]` is True. On the deadline path, `findings.render([])` prints NO_ISSUES. This diff makes that path easier to reach: ensure_server now returns as soon as the server is ready, even when that is a few seconds before the deadline, where before a late start ran past 300 s and zat.env discarded the output. A server whose /health is ok but whose chat requests hang reaches the same output. tests/test_review_contract.py:164 (`test_deadline_returns_partial_promptly`) asserts the current output, so it was a deliberate choice.
  Suggested fix: choose one, and update that test to match. (a) Print nothing on stdout when the review is incomplete and no chunk finished (the narrow twin of the earlier fix to the complete case). (b) Print nothing whenever the review is incomplete and found nothing (security's proposal; it also drops a partial clean verdict on a review where some chunks ran).

[WARN] review.py:117 — A server that was still loading was SIGKILLed and restarted when the deadline, not a real stall, ended the readiness wait. (also claude-code) Fixed.

[NOTE] review.py:122 — A consequence of the fix above: with ZLR_DEADLINE at or below about 120 s, every wait on a server that is not answering is cut short by the deadline, so no review restarts a wedged server; it stays until `./gpu-release`. Under the default 270 s the restart path is unchanged. (security)

[NOTE] zlr/reviewer.py:120 — The note "N chunk(s) hit a full KV cache; retried one at a time" is added before the retry runs, so it also appears when the deadline stops the retry before any chunk is sent again. Adding it after the retry drain, with the number of chunks that completed, would be accurate. (claude-code)

[NOTE] zlr/server.py:41 — Without XDG_RUNTIME_DIR, server.log is now on persistent disk under ~/.cache and is appended to without rotation, so it grows across reboots. integration/integration-guide.md:72 still describes the log as being in tmpfs. (claude-code)

[NOTE] zlr/server.py:41 — The fallback socket path is `<XDG_CACHE_HOME>/zat-localreview-run/zat-localreview/llama.sock`. A cache path longer than about 59 bytes exceeds the 107-byte AF_UNIX limit, and the only symptom is a generic "not ready" failure. The default path is 65 bytes. (claude-code)

[NOTE] zlr/server.py:41 — The fallback directory survives reboots, unlike tmpfs and the old /tmp location, so a stale server.pid survives too. pid_alive (review.py:69) matches by process name only, so if a recycled PID belongs to another llama-server (a bakeoff server), the stale-socket path can SIGKILL it. Unlikely. (low confidence)

[NOTE] zlr/hfcache.py:29 — With a revision pinned, resolve() accepts only that snapshot. A machine that cached the model at another snapshot loses local review (fail-open, "run setup.sh" on stderr) until setup.sh is re-run. This machine has c099eb48. This is the intended behavior; the README could say that setup.sh must be re-run after updating. (claude-code)

[NOTE] zlr/vote.py:38 — Unlocated findings are never merged, so in the union profile three samples that raise the same unlocated problem in different words give three lines (findings.merge drops only exact duplicates). The commit reports that all 128 unlocated findings in the union runs were line lists, which now parse, so this should be rare. (claude-code)

[NOTE] bench/validate_corpus.py:53 — SHA and REPO_NAME, and the field check, are copied from bench/bakeoff.py:55, and the two copies can drift. (also claude-code) Both patterns end in `$`, which accepts a trailing newline; that is harmless here, but `\Z` or `fullmatch` would be exact. (qwen) `{7,40}` lowercase also refuses SHA-256 repositories and uppercase ids, and one bad entry stops every bench script. (claude-code)

[NOTE] setup.sh:25 — pip is upgraded to its latest version, the dev tools are unpinned, profiles other than the default are not revision-pinned, and no content hash is recorded for model files. (security; narrowed since the last review)

[NOTE] bench/merge_corpus.py:35 — `--private` is now required but is still a denylist. A typo or a missing name sends that repo's labels and evidence, which quote private code, into the tracked bench/defects.json. (security; narrowed since the last review)

[NOTE] zlr/vote.py:13 — The union still merges by location only, so a NOTE can hide a BLOCK within 2 lines (the prior review's WARN). The user measured the alternative and chose not to adopt it; see Accepted Risks.

External reviewer (qwen tag; this repo's own gemma4-union3) raised 25 findings (11 BLOCK, 12 WARN, 2 NOTE). Each was checked against the code. All but one are invalid: for example `left()` is floored at 1.0 s (review.py:100), `lstat` does not raise on a dangling link (hfcache.py:40), REPO_NAME cannot contain `/` (validate_corpus.py:59), and the line-list regex intentionally keeps only the first line (findings.py:24). The exception, the `$` trailing-newline point, is merged into the validate_corpus.py NOTE.

### Fixes Applied

- [WARN] review.py:117 — (also claude-code) the "alive but not answering" branch records its wait; when the wait was shorter than START_TIMEOUT (the deadline ended it), it re-raises without signalling the server, so the load continues for the next review. Kill and restart still follow a full START_TIMEOUT wait. New contract test `test_loading_server_not_killed_at_deadline`.

### Accepted Risks

- zlr/vote.py: the union keeps a cluster's earliest wording, by location only, even when a later member is more severe. Measured in December 2026 and not adopted (vote.py docstring, README "Limitations"). Accepted 2026-12-07.
- Author attribution in LICENSE, NOTICE and README (Apache-2.0, intended). Recorded in SECURITY.md Accepted Risks, 2026-12-07.

---
*Prior review (2026-12-07): first-ever full review of the whole tree at 9c30500; three WARNs fixed, two WARNs (KV-cache exhaustion, union severity loss) and 11 NOTEs left for decision. This push resolves the KV-cache WARN with a retry, settles the union WARN as an accepted risk, and fixes most of the NOTEs.*

<!-- REVIEW_META: {"date":"2026-12-07","commit":"ec8f32a","reviewed_up_to":"ec8f32a1ecfa25dbc316a664c01ef36df4c86071","base":"origin/main","tier":"full","block":0,"warn":1,"note":12} -->
