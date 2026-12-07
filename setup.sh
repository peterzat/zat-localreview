#!/usr/bin/env bash
# Idempotent setup for zat-localreview. Safe to re-run after `git pull`.
#
#   1. .venv with dev tools (review.py itself is standard-library only)
#   2. llama.cpp at the pinned commit, built for CUDA sm_89, in vendor/
#   3. the production profile's model files, into the shared HF cache
#
# Usage: ./setup.sh [--profile NAME]   (default: review.py's DEFAULT_PROFILE)
set -euo pipefail

# Pinned engine. Bump deliberately, then re-run the bakeoff (bench/PROTOCOL.md).
LLAMA_CPP_REPO="https://github.com/ggml-org/llama.cpp.git"
LLAMA_CPP_COMMIT="fac2b1567e5ad734819fb2d30287d7e64721255d"
CUDA_ARCH="89"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${HERE}"
PROFILE=""
if [[ "${1:-}" == "--profile" ]]; then PROFILE="${2:?--profile needs a name}"; fi

echo "==> Python venv"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q cmake ninja huggingface_hub pytest

echo "==> llama.cpp ${LLAMA_CPP_COMMIT:0:10}"
mkdir -p vendor
if [[ ! -d vendor/llama.cpp/.git ]]; then
  git clone -q --filter=blob:none "${LLAMA_CPP_REPO}" vendor/llama.cpp
fi
if [[ "$(git -C vendor/llama.cpp rev-parse HEAD)" != "${LLAMA_CPP_COMMIT}" ]]; then
  git -C vendor/llama.cpp fetch -q origin "${LLAMA_CPP_COMMIT}"
  git -C vendor/llama.cpp checkout -q --detach "${LLAMA_CPP_COMMIT}"
fi
BIN=vendor/llama.cpp/build-cuda/bin/llama-server
if [[ ! -x "${BIN}" ]] || ! "${BIN}" --version 2>&1 | grep -q "commit ${LLAMA_CPP_COMMIT:0:9}"; then
  (
    cd vendor/llama.cpp
    export PATH="${HERE}/.venv/bin:/usr/local/cuda/bin:${PATH}"
    cmake -B build-cuda -G Ninja -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES="${CUDA_ARCH}" \
      -DGGML_NATIVE=ON -DLLAMA_CURL=OFF -DCMAKE_BUILD_TYPE=Release >/dev/null
    cmake --build build-cuda -j "$(nproc)" --target llama-server llama-bench >/dev/null
  )
fi
"${BIN}" --version 2>&1 | head -1

echo "==> Model files"
.venv/bin/python - "${PROFILE}" <<'EOF'
import subprocess, sys
sys.path.insert(0, ".")
import review
from zlr import hfcache, profiles
name = sys.argv[1] or review.DEFAULT_PROFILE
p = profiles.PROFILES[name]
for key in ("model", "draft"):
    if not p.get(key):
        continue
    repo, fname, *rev = p[key]
    rev = rev[0] if rev else None
    files = [fname]
    if "-00001-of-" in fname:  # split GGUF: fetch every shard
        n = int(fname.split("-of-")[1].split(".")[0])
        files = [fname.replace("-00001-of-", f"-{i:05d}-of-") for i in range(1, n + 1)]
    for f in files:
        if hfcache.resolve(repo, f, rev):
            print(f"  cached  {repo}/{f}")
            continue
        print(f"  fetch   {repo}/{f}" + (f" @ {rev[:12]}" if rev else ""))
        subprocess.run([".venv/bin/hf", "download", repo, f, "--quiet"]
                       + (["--revision", rev] if rev else []), check=True)
print(f"profile {name} ready")
EOF

echo "==> Done. Configure zat.env per integration/integration-guide.md."
