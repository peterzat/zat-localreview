"""Merge several samples of one review: union (min_votes=1) or agreement.

Measured December 2026 (Gemma 4 26B-A4B, judged recall on 53 real defects,
per-defect detection rates over 5 single-sample runs): one sample finds 9.6
on average; the union of 3 samples is expected to find 13.0; requiring 2
of 3 to agree, 9.4 (a production run found 9); all 3, 6.5. Agreement keeps
the defects a model finds reliably and drops the ones it finds now and
then, so it does not raise recall. It cuts little noise either, because a
model repeats its mistakes across samples. The union is the recall lever;
its cost is about 50% more noise (one 3-sample trio: 3.45 judged-invalid
findings per review against 2.3).

Two findings are the same when they name the same file within LINE_SLACK
lines (diff lines are numbered, so samples cite the same lines). Each
sample contributes at most one finding to a cluster, and a finding with no
location is never merged. A cluster is reported in the earliest sample's
wording. The match is by location only: two samples raising different
problems within LINE_SLACK lines merge, and the later wording is dropped,
even when the dropped one is a BLOCK or WARN and the kept one a NOTE.

Wording a cluster by its most severe member instead was measured (December
2026, replayed on the stored samples of three union runs): no judged-found
finding was lost, but the 21 previously-missed defect sets it changed
stayed missed, and invalid findings per review rose from 3.05 to 3.18. It
was not adopted.
"""

LINE_SLACK = 2


def cluster(per_sample):
    """per_sample: {sample: [finding dict]} -> list of clusters, each a list
    of (sample, finding) with at most one finding per sample."""
    items = sorted(((s, f) for s, fs in per_sample.items() for f in fs),
                   key=lambda x: (x[1]["path"], x[1]["line"], x[0]))
    clusters = []
    for s, f in items:
        if not f["path"]:  # no location: nothing to match it by
            clusters.append([(s, f)])
            continue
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
