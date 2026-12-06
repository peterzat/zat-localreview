#!/usr/bin/env python3
"""Show where llama.cpp's --fit would place a profile on this GPU.

llama-server logs its fit decisions only at trace level, and a layer moved
to the CPU is visible in the default log only when it is an attention layer
(a hybrid model's recurrent layers move silently). This runs
llama-fit-params with the profile's context, slots, KV types and fit margin
and prints its estimate and placement. It needs an idle card: the answer
depends on free VRAM at the moment it runs. The MTP draft is not counted
(llama-fit-params does not take -md); add its file size by hand.

  bench/fitcheck.py qwen38-27b
  bench/fitcheck.py qwen38-27b --extra "-ctk q8_0 -ctv q8_0"
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from zlr import profiles, server  # noqa: E402

PASS = {"-ctk", "-ctv", "--cache-type-k", "--cache-type-v", "-ub", "-b", "--swa-full"}


def estimate(prof, timeout=120):
    """{device: (model, context, compute) MiB} from llama-fit-params for a
    resolved profile, or None if it cannot run. The draft is not included."""
    args, keep, i = prof["args"], [], 0
    while i < len(args):
        if args[i] in PASS and i + 1 < len(args):
            keep += args[i:i + 2]
            i += 2
        else:
            i += 1
    binary = Path(server.server_bin()).with_name("llama-fit-params")
    argv = [str(binary), "-m", prof["model"], "-c", str(prof["ctx"]),
            "-np", str(prof["slots"]), "-fa", "on", "--fit-target", "512",
            "--fit-print", "on"] + keep
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    rows = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 4 and all(x.isdigit() for x in parts[1:]):
            rows[parts[0]] = tuple(int(x) for x in parts[1:])
    return rows or None


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("profile", choices=sorted(profiles.PROFILES))
    ap.add_argument("--ctx", type=int)
    ap.add_argument("--slots", type=int)
    ap.add_argument("--extra", default="")
    a = ap.parse_args()
    p = profiles.resolve(a.profile)
    args = p["args"] + a.extra.split()
    keep, i = [], 0
    while i < len(args):
        if args[i] in PASS and i + 1 < len(args):
            keep += args[i:i + 2]
            i += 2
        elif args[i] in PASS:
            keep.append(args[i])
            i += 1
        else:
            i += 1
    binary = Path(server.server_bin()).with_name("llama-fit-params")
    argv = [str(binary), "-m", p["model"], "-c", str(a.ctx or p["ctx"]),
            "-np", str(a.slots or p["slots"]), "-fa", "on",
            "--fit-target", "512", "--fit-print", "on"] + keep
    print("$ " + " ".join(argv), flush=True)
    if p.get("draft"):
        print(f"(MTP draft not counted: {os.path.getsize(p['draft']) / 2**30:.2f} GiB)",
              flush=True)
    return subprocess.run(argv).returncode


if __name__ == "__main__":
    sys.exit(main())
