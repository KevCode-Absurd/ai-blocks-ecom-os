#!/usr/bin/env bash
# Open AI Blocks D2C OS from your phone or share it with your team, while it keeps running on this computer.
#
#   bash deploy/tunnel/start-tunnel.sh                    # quick tunnel, to try it
#   bash deploy/tunnel/start-tunnel.sh --named aib-d2c    # your named tunnel (deploy/tunnel/config.yml)
#   bash deploy/tunnel/start-tunnel.sh --port 8767
#
# What it does, in order:
#   1. checks that the active brand has a console password, and asks you to set one if not (agency installs: every
#      brand needs its own, because whoever opens the link signs in to the brand that is active);
#   2. starts the console on 127.0.0.1 (this computer only) if it is not already running;
#   3. runs cloudflared, which carries the https link to the console. Nothing listens on your network.
# Ctrl+C stops the tunnel. A console this script started keeps running; its log is deploy/tunnel/console.log.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PACK="$(cd "$HERE/../.." && pwd)"
cd "$PACK"
export PYTHONIOENCODING=utf-8
NAMED=""; PORT=8767
while [ $# -gt 0 ]; do
  case "$1" in
    --named) NAMED="$2"; shift 2;;
    --port) PORT="$2"; shift 2;;
    *) echo "unknown option: $1"; exit 2;;
  esac
done

PY="$PACK/.venv/bin/python"
[ -x "$PY" ] || { echo "Not installed yet: run  bash setup.sh  first, then run this again."; exit 1; }

# 1. Which brands, which one is active, and which have a console password.
ACTIVE="$("$PY" -c "from core.pack.agency import Agency; a = Agency(); ids = [b for b in a.ids() if (a.clients / b).is_dir()]; print(a.active() or (ids[0] if ids else ''))")"
ALL="$("$PY" -c "from core.pack.agency import Agency; a = Agency(); print(' '.join(b for b in a.ids() if (a.clients / b).is_dir()))")"
[ -n "$ACTIVE" ] || { echo "No brand yet. Run  bash setup.sh  (or python -m core.pack setup) first."; exit 1; }

has_password() {
  "$PY" -m core.console.access password "clients/$1" --status | "$PY" -c "import json, sys; sys.exit(0 if json.load(sys.stdin).get('set') else 1)"
}
set_password() {
  echo
  echo "Set the console password for $1. People who open the link sign in with it. Use 10 or more characters, and keep it out of chat and email."
  "$PY" -m core.console.access password "clients/$1"
}

echo "Active brand: $ACTIVE"
if ! has_password "$ACTIVE"; then
  set_password "$ACTIVE" || { echo "No password set, so no tunnel. Run this again when ready."; exit 1; }
fi
MISSING=""
for b in $ALL; do
  [ "$b" = "$ACTIVE" ] && continue
  has_password "$b" || MISSING="$MISSING $b"
done
if [ -n "$MISSING" ]; then
  echo
  echo "These brands have no console password yet:$MISSING"
  echo "If someone switches the console to one of them, people on the link cannot sign in until it has one."
  for b in $MISSING; do
    printf 'Set a password for %s now? (y/N) ' "$b"
    read -r ans || ans=n
    case "$ans" in y|Y) set_password "$b" || true;; esac
  done
fi

# 2. The console, on this computer only.
console_up() { "$PY" -c "import socket, sys; s = socket.socket(); s.settimeout(1); sys.exit(0 if s.connect_ex(('127.0.0.1', $PORT)) == 0 else 1)"; }
if console_up; then
  echo "The console is already running on http://127.0.0.1:$PORT"
else
  echo "Starting the console on http://127.0.0.1:$PORT (this computer only). Log: deploy/tunnel/console.log"
  nohup "$PY" -m core.console --host 127.0.0.1 --port "$PORT" >> "$HERE/console.log" 2>&1 &
  for _ in $(seq 1 30); do sleep 1; console_up && break; done
  console_up || { echo "The console did not start. Read deploy/tunnel/console.log."; exit 1; }
fi

# 3. The tunnel.
if ! command -v cloudflared >/dev/null 2>&1; then
  echo
  echo "cloudflared is not installed. Install it, then run this again:"
  echo "  Mac:    brew install cloudflared"
  echo "  Linux:  see https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
  exit 1
fi
echo
if [ -n "$NAMED" ]; then
  [ -f "$HERE/config.yml" ] || { echo "No deploy/tunnel/config.yml yet. Copy config.yml.example to config.yml and fill it in (see deploy/tunnel/README.md)."; exit 1; }
  echo "Running your named tunnel '$NAMED'. Its address is the hostname in config.yml. Ctrl+C stops it."
  exec cloudflared tunnel --config "$HERE/config.yml" run "$NAMED"
fi
echo "Starting a quick tunnel. Look below for a line with https://....trycloudflare.com: that is your link."
echo "The link changes every time. For a fixed address with Cloudflare Access in front, use a named tunnel."
echo "Ctrl+C stops it."
exec cloudflared tunnel --url "http://127.0.0.1:$PORT"
