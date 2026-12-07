## Review — 2026-12-07 (commit: 05fca73)

**Summary:** Refresh review of 1 unpushed commit against origin/main (7 files, +33/-23): no verdict when no chunk finished before the deadline, KV-cache note wording, fullmatch in manifest validation, integration guide log path. Tests: 74 passed at baseline, 76 after one /codefix cycle (two contract tests added). No BLOCKs; both WARNs fixed.

**External reviewers:**
[local] gemma4-union3 (off) -- 7 chunks, 1019 tokens out, 7.8s -- local inference -- $0.00
[qwen] Gemma 4 26B-A4B (3-sample union) -- local inference -- $0.00

**Built-in review:**
`/code-review high`: 5 findings, 5 kept after Step 6 (1 WARN, 4 NOTE).

### Findings

[WARN] review.py:181 — A review that produced zero chunks printed "No issues found.", a clean verdict for input the model never saw. The new guard `result["chunks"] and all(...)` skipped the empty case that the old `result["complete"] and all(...)` caught (`all([])` is True); zlr/chunking.py:132 returns `[]` when the system prompt leaves no budget. (also claude-code, also security) Fixed.

[WARN] review.py:151 — Input that was not valid UTF-8 made review.py exit 1 with a traceback, breaking the "exit 0 always" contract; the handler caught only OSError. Pre-existing. (security) Fixed.

[NOTE] review.py:150 — A consequence of the fix above: invalid bytes are replaced silently. In a Shift-JIS, Big5 or GBK file, a replaced lead byte can expose a trailing `\` that escapes a quote, so the model reads code as a string that Python executes (security reproduced this in-process; not tested against a real model). zat.env's other providers read the file through `jq --rawfile`, which replaces the same way. Suggested: decode strictly first, and on failure decode with replacement and print a status line, asserted in `test_non_utf8_input_exits_zero`. (security, low confidence)

[NOTE] review.py:187 — A partial review whose finished chunks found nothing still prints "No issues found."; PARTIAL appears only on stderr, which review-external.sh does not relay as part of the verdict. This is option (b) of the prior review's WARN; this commit chose (a). It is a deliberate choice but is not recorded under Accepted Risks: either record it there or adopt (b). (also claude-code, also security)

[NOTE] review.py:191 — PARTIAL marks only the deadline case. A hunk over the chunk budget is truncated at the first line that does not fit (zlr/chunking.py), a file whose `diff --git` line alone is over budget is dropped entirely, and a chunk that fails outright is skipped, yet the verdict prints without PARTIAL. Security confirmed that code after a long line in an oversized new file was never sent and stdout was an unmarked "No issues found." Pre-existing. (security)

[NOTE] integration/integration-guide.md:73 — The fallback path is split across two lines inside a code span, so it renders as `~/.cache/zat-localreview-run/ zat-localreview/` with a space, and it omits that zlr/server.py:40 uses `$XDG_CACHE_HOME` when set. `${XDG_CACHE_HOME:-~/.cache}/zat-localreview-run/zat-localreview/` on one line would be exact. (also claude-code)

[NOTE] bench/validate_corpus.py:59 — `bad_fields` has no test; the new trailing-newline case covers only bakeoff.manifest_errors, so the duplicated patterns (bakeoff.py:55) can drift silently. (also claude-code)

[NOTE] bench/bakeoff.py:62 — A manifest value that is not a string (null, int) raises TypeError from `fullmatch` without naming the entry, instead of the intended "bad repo name" / "bad sha" ValueError. Same at bench/validate_corpus.py:59. Pre-existing (`match` behaved the same); the scripts still stop. (claude-code)

[NOTE] 05fca73 — One commit carries four unrelated follow-ups (verdict guard, note wording, manifest regex, guide text). Each is a direct fix of a prior-review finding, a few lines long, and itemized in the commit message, so it is noted rather than blocked. (medium confidence)

[NOTE] Carried from the prior review, unchanged by this push: review.py:122 (deadline at or below about 120 s means a wedged server is never restarted); zlr/server.py:41 (fallback server.log grows without rotation; fallback socket path near the AF_UNIX limit; stale server.pid survives reboots); zlr/hfcache.py:29 (pinned revision requires re-running setup.sh); zlr/vote.py:38 (unlocated findings never merged); setup.sh:25 (unpinned tools); bench/merge_corpus.py:35 (`--private` denylist); integration/integration-guide.md:59 (keeping the local reviewer when a diff holds a secret). (security carried setup.sh, merge_corpus.py, and integration-guide.md:59.)

[NOTE] zlr/vote.py:13 — The union merges by location only, so a NOTE can hide a BLOCK within 2 lines. Accepted; see Accepted Risks.

External reviewer (qwen tag; this repo's own gemma4-union3) raised 6 findings (3 BLOCK, 3 WARN). Each was checked against the code; all are invalid. Every use of SHA and REPO_NAME calls `fullmatch` (bakeoff.py:62-64, validate_corpus.py:59-61), so the removed anchors allow no partial match; `os._exit` at review.py:203 is the documented design for abandoned request threads; `p.stdout == ""` is the contract being tested.

The prior review's WARN at review.py:186 (deadline before any chunk finished printed a clean verdict) is resolved by this commit, with `test_deadline_returns_partial_promptly` updated. The prior NOTE at zlr/reviewer.py:120 is resolved by the rewording.

### Fixes Applied

- [WARN] review.py:181 — (also claude-code, also security) dropped the `result["chunks"] and` term so an empty chunk list takes the "no chunk was reviewed, skipping" path with empty stdout. New contract test `test_no_room_for_input_is_not_clean` (20,000-word system prompt).
- [WARN] review.py:151 — (security) both input files are read with `read_text(errors="replace")`, so a diff with invalid UTF-8 is still reviewed and the exit status is 0. New contract test `test_non_utf8_input_exits_zero`.

### Accepted Risks

- zlr/vote.py: the union keeps a cluster's earliest wording, by location only, even when a later member is more severe. Measured in December 2026 and not adopted (vote.py docstring, README "Limitations"). Accepted 2026-12-07.
- Author attribution in LICENSE, NOTICE and README (Apache-2.0, intended). Recorded in SECURITY.md Accepted Risks, 2026-12-07.

---
*Prior review (2026-12-07): full review of 9 commits at ec8f32a; one WARN fixed (loading server killed at the deadline), one WARN left for a user decision (clean verdict when the deadline came before any chunk finished, resolved by this push with option (a)), and 12 NOTEs.*

<!-- REVIEW_META: {"date":"2026-12-07","commit":"05fca73","reviewed_up_to":"05fca73c8c7b7bfc3ec3977efab6bf2583ba1c44","base":"origin/main","tier":"refresh","block":0,"warn":2,"note":10} -->
