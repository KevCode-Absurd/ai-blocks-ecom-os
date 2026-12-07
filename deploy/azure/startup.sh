#!/usr/bin/env bash
set -euo pipefail

PORT="${PORT:-8767}"
BRAND_DIR="${AIB_BRAND_DIR:-clients/example-brand}"

exec python -m core.console "$BRAND_DIR" --host 0.0.0.0 --port "$PORT"
