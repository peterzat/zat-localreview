"""Resolve files in the shared Hugging Face cache without huggingface_hub.

Layout: ~/.cache/huggingface/hub/models--<org>--<name>/snapshots/<rev>/<file>,
with refs/main naming the revision. HF_HOME is deliberately not overridden on
this machine (ml-gpu.md), but it is honored here if set.
"""

import os
from pathlib import Path


def hub_dir():
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    home = os.environ.get("HF_HOME") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
        "huggingface")
    return Path(home) / "hub"


def resolve(repo, filename, revision=None):
    """Absolute path of repo/filename in the cache, or None if absent.

    With a revision (a commit hash), only that snapshot counts: a profile
    pins the file it was measured with. Without one, refs/main's snapshot is
    preferred, then the newest other snapshot that has the file. A snapshot
    entry whose blob is missing (an interrupted download) counts as absent."""
    base = hub_dir() / ("models--" + repo.replace("/", "--"))
    if revision:
        c = base / "snapshots" / revision / filename
        return str(c) if c.exists() else None
    candidates = []
    ref = base / "refs" / "main"
    if ref.is_file():
        candidates.append(base / "snapshots" / ref.read_text().strip() / filename)
    snaps = base / "snapshots"
    if snaps.is_dir():
        # lstat: a dangling symlink must sort, not raise.
        candidates += sorted(snaps.glob(f"*/{filename}"),
                             key=lambda p: p.lstat().st_mtime, reverse=True)
    for c in candidates:
        if c.exists():
            return str(c)
    return None
