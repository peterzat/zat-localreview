"""Free VRAM and the processes holding it, read with nvidia-smi.

review.py checks free memory before the model loads. Measured December
2026 with another process holding VRAM: --fit sizes the model without its
MTP draft, fills the card to its 512 MiB target, and the draft's context or
compute buffers then run out, at load or mid-review, at some held amounts
and not at others. So a load onto a card that is not essentially free is
unreliable, and review.py skips instead.
"""

import os
import subprocess

TIMEOUT = 10.0


class QueryError(RuntimeError):
    """nvidia-smi is missing, failed, or printed something unreadable."""


def _query(what, fields):
    argv = ["nvidia-smi", f"--query-{what}={fields}", "--format=csv,noheader,nounits"]
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                           encoding="utf-8", errors="replace", timeout=TIMEOUT)
    except FileNotFoundError:
        raise QueryError("nvidia-smi not found") from None
    except subprocess.TimeoutExpired:
        raise QueryError(f"nvidia-smi did not answer in {TIMEOUT:.0f}s") from None
    except OSError as e:
        raise QueryError(f"nvidia-smi: {e}") from None
    if p.returncode != 0:
        out = (p.stdout + p.stderr).strip().splitlines()
        raise QueryError(f"nvidia-smi exited with status {p.returncode}"
                         + (f": {out[-1][:200]}" if out else ""))
    return [[f.strip() for f in line.split(",")]
            for line in p.stdout.splitlines() if line.strip()]


def free_mib():
    """Free memory in MiB, summed over the GPUs nvidia-smi lists (llama.cpp
    spreads a model over every visible GPU)."""
    rows = _query("gpu", "memory.free")
    try:
        free = [int(r[0]) for r in rows]
    except (ValueError, IndexError):
        raise QueryError(f"unreadable free memory from nvidia-smi: {rows!r:.200}") from None
    if not free:
        raise QueryError("nvidia-smi listed no GPU")
    return sum(free)


def compute_apps():
    """(pid, name, MiB) for each compute process on the GPUs; MiB is None
    where nvidia-smi cannot say. The name is the executable's base name, so
    a status line carries no path."""
    apps = []
    for r in _query("compute-apps", "pid,process_name,used_memory"):
        if len(r) < 3 or not r[0].isdigit():
            continue
        name, mib = ",".join(r[1:-1]), r[-1]
        apps.append((int(r[0]), os.path.basename(name) or name,
                     int(mib) if mib.isdigit() else None))
    return apps


def describe(app):
    pid, name, mib = app
    return f"{pid} {name} {'?' if mib is None else mib} MiB"
