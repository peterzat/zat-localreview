"""Merge several samples of one review by agreement.

Measured December 2026 (bench/ensemble.py, Gemma 4 26B-A4B, 3 samples):
one sample found 8 to 12 of 53 real defects; keeping only findings that at
least 2 of 3 samples raised found 12 at the same judged noise as one
sample (2.2 invalid findings per review), and requiring all 3 kept recall
at the single-sample mean while cutting noise by about 30%. Samples of one
model catch different defects, and a real finding recurs more often than a
mistaken one.

Two findings are the same when they name the same file within LINE_SLACK
lines (diff lines are numbered, so samples cite the same lines). Each
sample contributes at most one finding to a cluster.
"""

LINE_SLACK = 2


def cluster(per_sample):
    """per_sample: {sample: [finding dict]} -> list of clusters, each a list
    of (sample, finding) with at most one finding per sample."""
    items = sorted(((s, f) for s, fs in per_sample.items() for f in fs),
                   key=lambda x: (x[1]["path"], x[1]["line"], x[0]))
    clusters = []
    for s, f in items:
        for c in clusters:
            head = c[0][1]
            if (head["path"] == f["path"] and abs(head["line"] - f["line"]) <= LINE_SLACK
                    and s not in {t for t, _ in c}):
                c.append((s, f))
                break
        else:
            clusters.append([(s, f)])
    return clusters


def vote(samples, min_votes):
    """samples: one finding list per sample. Returns the findings at least
    min_votes samples agree on, each as worded by the earliest sample that
    raised it, ordered by file and line."""
    kept = []
    for c in cluster(dict(enumerate(samples))):
        if len({s for s, _ in c}) >= min_votes:
            kept.append(min(c, key=lambda x: x[0])[1])
    return sorted(kept, key=lambda f: (f["path"], f["line"]))
