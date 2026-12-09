"""Review one input against a running llama-server.

Shared by review.py (production) and bench/bakeoff.py, so what is measured
is what ships.
"""

import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

from . import annotate, chunking, client, context, findings, hints, vote


# llama-server's error when no KV cells are free for a batch.
KV_FULL = "Context size has been exceeded"


def chunk_budget(profile, system_tokens):
    """Tokens one chunk's user message may use.

    The KV cache is unified across slots, so all requests running at once
    must fit together. A request with several samples processes its prompt
    once and the server shares those cells with the child slots, so it needs
    one prompt plus one output allowance (reasoning plus answer) per sample.
    With one sample per request this is ctx/slots, less the system prompt
    and the output allowance.
    """
    samples = profile.get("samples", 1)
    concurrent = max(1, profile["slots"] // samples)
    return (profile["ctx"] // concurrent - system_tokens
            - samples * profile["request"]["max_tokens"])


def review(sock, profile, system_prompt, user_input, deadline=None,
           request_timeout=600.0, cache_prompt=True, read_file=None):
    """Returns a dict: findings (list), chunks (per-chunk records), notes,
    wall (seconds), complete (False if the deadline cut chunks off), failed
    (chunks whose request failed; they are not reviewed either).

    read_file(path) returns a file's new version for context (zlr/context.py)
    when the profile asks for it; None means no file context."""
    t0 = time.monotonic()

    def count(text):
        return client.tokenize(sock, text)

    if profile.get("context") and read_file:
        user_input = context.add(user_input, read_file, **profile["context"])
    if profile.get("annotate"):
        user_input = annotate.annotate(user_input)
    if profile.get("hints"):
        user_input = hints.add(user_input)
    system_tokens = count(system_prompt)
    budget = chunk_budget(profile, system_tokens)
    chunks, notes = chunking.build_chunks(user_input, count, budget)
    records = [None] * len(chunks)
    params = dict(profile["request"])
    # The bench turns this off: needle cases share haystack files, and a
    # warm prefix cache would make later cases look faster than production.
    params["cache_prompt"] = cache_prompt
    # Several samples per chunk, merged by agreement (zlr/vote.py). The
    # server processes the prompt once and decodes the samples in parallel
    # slots, so each request occupies `samples` slots.
    samples = profile.get("samples", 1)
    min_votes = profile.get("vote", 1)
    if samples > 1:
        params["n"] = samples
    workers = max(1, profile["slots"] // samples)

    def run(i):
        t = time.monotonic()
        r = client.chat(sock, [{"role": "system", "content": system_prompt},
                               {"role": "user", "content": chunks[i]}],
                        params, timeout=request_timeout)
        r["wall"] = time.monotonic() - t
        return r

    complete = True
    failed = 0

    def drain(indices, n_workers, set_aside_full):
        """Run chunks n_workers at a time until done or the deadline. With
        set_aside_full, a chunk the server refused for want of KV space is
        returned for a retry instead of recorded as failed."""
        nonlocal complete, failed
        full = []
        pool = ThreadPoolExecutor(max_workers=n_workers)
        try:
            pending = {pool.submit(run, i): i for i in indices}
            while pending:
                timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
                done, _ = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
                for fut in done:
                    i = pending.pop(fut)
                    try:
                        records[i] = fut.result()
                    except Exception as e:  # one chunk failing must not lose the rest
                        if set_aside_full and KV_FULL in str(e):
                            full.append(i)
                        else:
                            failed += 1
                            notes.append(f"A chunk failed: {type(e).__name__}: {str(e)[:200]}")
                if deadline is not None and time.monotonic() >= deadline and pending:
                    complete = False
                    notes.append(f"Deadline reached: {len(pending) + len(full)} of "
                                 f"{len(chunks)} chunks not reviewed")
                    for fut in pending:
                        fut.cancel()
                    break
        except BaseException:  # an interrupt must not wait out in-flight requests
            complete = False
            raise
        finally:
            # Do not wait for abandoned in-flight requests; the server finishes
            # them on its own and the socket closes when they return.
            pool.shutdown(wait=complete, cancel_futures=True)
        return full

    full = drain(range(len(chunks)), workers, set_aside_full=True)
    if full and complete:
        # Measured on a 63-file diff (December 2026): two near-budget chunks
        # running together can fill the unified KV cache, prompt caching on
        # or off, and the server fails both. Each fits on its own.
        notes.append(f"{len(full)} chunk(s) hit a full KV cache; retrying them one at a time")
        drain(full, 1, set_aside_full=False)

    for r in records:
        if r and samples > 1:
            kept = vote.vote([findings.parse(c) for c in r["contents"]], min_votes)
            r["content"] = "\n".join(findings.format_finding(f) for f in kept)
    outputs = [r["content"] for r in records if r]
    for r in records:
        if r and "length" in r.get("finish_reasons", [r["finish_reason"]]):
            notes.append("A chunk hit its output cap; its findings may be cut short")
            break
    return {
        "findings": findings.merge(outputs),
        "chunks": [
            {"chars": len(c), "prompt_tokens": r["prompt_tokens"] if r else None,
             "completion_tokens": r["completion_tokens"] if r else None,
             "reasoning_chars": r.get("reasoning_chars", len(r["reasoning"])) if r else None,
             "finish": ("length" if "length" in r.get("finish_reasons", [r["finish_reason"]])
                        else r["finish_reason"]) if r else "not-run",
             "wall": r["wall"] if r else None,
             "timings": r["timings"] if r else None,
             "content": r["content"] if r else None,
             "samples": r["contents"] if r and samples > 1 else None}
            for c, r in zip(chunks, records)],
        "notes": notes,
        "wall": time.monotonic() - t0,
        "complete": complete,
        "failed": failed,
    }
