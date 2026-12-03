#!/usr/bin/env bash
# One-click setup of AI Blocks D2C OS for macOS and Linux:  bash setup.sh   (add --skip-tests to skip the checks)
# Makes a private Python environment in .venv, installs the app, checks it, then asks who you are and sets up your
# first brand. Run it again any time: it skips what is already done. It never asks for or prints a key.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8
SKIP=0; ARGS=()
for a in "$@"; do if [ "$a" = "--skip-tests" ]; then SKIP=1; else ARGS+=("$a"); fi; done
say() { printf '\n== %s\n' "$1"; }
echo "AI Blocks D2C OS setup"

say "1/5  Python"
PY=""
for c in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then echo "Python 3.11 or newer is not installed. Get it from https://www.python.org/downloads/ and run setup again."; exit 1; fi
echo "using $PY ($("$PY" -V))"

say "2/5  Private environment (.venv)"
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -e ".[dev,agent]"
echo "installed"

say "3/5  Checking the install"
if [ "$SKIP" = 1 ]; then echo "skipped (--skip-tests)"; else .venv/bin/python -m pytest core/test -q -x -p no:cacheprovider; fi

say "4/5  Claude Code (the AI runs on your Claude plan)"
if command -v claude >/dev/null 2>&1; then echo "found. If it is not signed in yet, run 'claude' once and sign in."
else echo "not found. Install it from https://claude.com/claude-code and sign in. Questions, reviews and writing need it."; fi

say "5/5  Your business"
.venv/bin/python -m core.pack setup ${ARGS[@]+"${ARGS[@]}"}

printf '\nOpen the console now? (Y/n) '
read -r open || open=n
case "$open" in n|N) echo "Later: bash open-console.sh";; *)
  ( sleep 2; (command -v open >/dev/null && open http://127.0.0.1:8767) || (command -v xdg-open >/dev/null && xdg-open http://127.0.0.1:8767) || true ) &
  echo "AI Blocks D2C OS at http://127.0.0.1:8767 (Ctrl+C to stop)"
  exec .venv/bin/python -m core.console;;
esac
