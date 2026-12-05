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
    """Absolute path of repo/filename in the cache, or None if absent."""
    base = hub_dir() / ("models--" + repo.replace("/", "--"))
    if revision is None:
        ref = base / "refs" / "main"
        if ref.is_file():
            revision = ref.read_text().strip()
    candidates = []
    if revision:
        candidates.append(base / "snapshots" / revision / filename)
    snaps = base / "snapshots"
    if snaps.is_dir():
        candidates += sorted(snaps.glob(f"*/{filename}"),
                             key=lambda p: p.stat().st_mtime, reverse=True)
    for c in candidates:
        if c.exists():
            return str(c)
    return None
