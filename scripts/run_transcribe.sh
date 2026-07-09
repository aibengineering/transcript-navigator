#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export PYTORCH_CUDA_ALLOC_CONF="${PYTORCH_CUDA_ALLOC_CONF:-expandable_segments:True}"

uv run --managed-python --python 3.12 python src/transcribe_parakeet.py "$@"
