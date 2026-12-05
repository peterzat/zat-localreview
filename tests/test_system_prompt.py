"""bench/system.txt is a snapshot of the prompt zat.env's review-external.sh
sends. The bakeoff is only meaningful if it scores what production sends, so
flag drift (re-snapshot and re-baseline when this fails)."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
LIVE = Path.home() / "src" / "zat.env" / "bin" / "review-external.sh"


@pytest.mark.skipif(not LIVE.exists(), reason="zat.env not checked out")
def test_snapshot_matches_zat_env():
    m = re.search(r"^SYSTEM_PROMPT='(.*?)'$", LIVE.read_text(), re.S | re.M)
    assert m, "SYSTEM_PROMPT not found in review-external.sh"
    assert (REPO / "bench" / "system.txt").read_text() == m.group(1) + "\n"
