"""Review one input against a running llama-server.

Shared by review.py (production) and bench/bakeoff.py, so what is measured
is what ships.
"""

import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

from . import annotate, chunking, client, findings


def chunk_budget(profile, system_tokens):
    """Tokens one chunk's user message may use.

    The KV cache is unified across slots, so all slots running at once must
    fit together: each gets ctx/slots, less the system prompt and the
    request's output allowance (reasoning plus answer).
    """
    per_slot = profile["ctx"] // profile["slots"]
    return per_slot - system_tokens - profile["request"]["max_tokens"]


def review(sock, profile, system_prompt, user_input, deadline=None,
           request_timeout=600.0, cache_prompt=True):
    """Returns a dict: findings (list), chunks (per-chunk records), notes,
    wall (seconds), complete (False if the deadline cut chunks off)."""
    t0 = time.monotonic()

    def count(text):
        return client.tokenize(sock, text)

    if profile.get("annotate"):
        user_input = annotate.annotate(user_input)
    system_tokens = count(system_prompt)
    budget = chunk_budget(profile, system_tokens)
    chunks, notes = chunking.build_chunks(user_input, count, budget)
    records = [None] * len(chunks)
    params = dict(profile["request"])
    # The bench turns this off: needle cases share haystack files, and a
    # warm prefix cache would make later cases look faster than production.
    params["cache_prompt"] = cache_prompt

    def run(i):
        t = time.monotonic()
        r = client.chat(sock, [{"role": "system", "content": system_prompt},
                               {"role": "user", "content": chunks[i]}],
                        params, timeout=request_timeout)
        r["wall"] = time.monotonic() - t
        return i, r

    complete = True
    pool = ThreadPoolExecutor(max_workers=profile["slots"])
    try:
        pending = {pool.submit(run, i) for i in range(len(chunks))}
        while pending:
            timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
            done, pending = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
            for fut in done:
                try:
                    i, r = fut.result()
                    records[i] = r
                except Exception as e:  # one chunk failing must not lose the rest
                    notes.append(f"A chunk failed: {type(e).__name__}: {str(e)[:200]}")
            if deadline is not None and time.monotonic() >= deadline and pending:
                complete = False
                notes.append(f"Deadline reached: {len(pending)} of {len(chunks)} "
                             "chunks not reviewed")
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

    outputs = [r["content"] for r in records if r]
    for r in records:
        if r and r["finish_reason"] == "length":
            notes.append("A chunk hit its output cap; its findings may be cut short")
            break
    return {
        "findings": findings.merge(outputs),
        "chunks": [
            {"chars": len(c), "prompt_tokens": r["prompt_tokens"] if r else None,
             "completion_tokens": r["completion_tokens"] if r else None,
             "reasoning_chars": len(r["reasoning"]) if r else None,
             "finish": r["finish_reason"] if r else "not-run",
             "wall": r["wall"] if r else None,
             "timings": r["timings"] if r else None,
             "content": r["content"] if r else None}
            for c, r in zip(chunks, records)],
        "notes": notes,
        "wall": time.monotonic() - t0,
        "complete": complete,
    }
