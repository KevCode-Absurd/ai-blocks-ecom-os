#!/usr/bin/env bash
set -euo pipefail

PORT="${PORT:-8767}"
if [[ "${AIB_CLOUD_MODE:-0}" == "1" ]]; then
  exec python -m core.cloud run --host 0.0.0.0 --port "$PORT"
fi

BRAND_DIR="${AIB_BRAND_DIR:-clients/example-brand}"
exec python -m core.console "$BRAND_DIR" --host 0.0.0.0 --port "$PORT"
