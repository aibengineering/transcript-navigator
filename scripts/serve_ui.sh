#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

uv run --managed-python --python 3.12 python src/serve_ui.py "$@"
