#!/usr/bin/env bash
# Open AI Blocks D2C OS for the active brand (macOS and Linux):  bash open-console.sh   (Ctrl+C to stop)
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { echo "Not installed yet: run  bash setup.sh"; exit 1; }
export PYTHONIOENCODING=utf-8
( sleep 2; (command -v open >/dev/null && open http://127.0.0.1:8767) || (command -v xdg-open >/dev/null && xdg-open http://127.0.0.1:8767) || true ) &
exec .venv/bin/python -m core.console "$@"
