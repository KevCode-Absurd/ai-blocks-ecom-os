#!/usr/bin/env bash
# AI Blocks D2C OS - 1-Click Deploy to Your Own Cloudflare (macOS / Linux)
# Run from deploy/cloudflare/:  bash ./setup-agency.sh
# Sets up a private Cloudflare Worker + Container + R2 bucket with zero dependency on useaiblocks.com.

set -euo pipefail

rand_secret() {
  python3 -c 'import secrets; print(secrets.token_urlsafe(36))'
}

echo ""
echo "=== AI Blocks D2C OS - Bring Your Own Cloudflare Setup ==="
echo "Everything runs inside YOUR Cloudflare account (~\$5-\$7/mo)."
echo ""

command -v node >/dev/null 2>&1 || { echo "Node.js 20+ is required."; exit 1; }
command -v docker >/dev/null 2>&1 || echo "[warn] Docker not on PATH; make sure Docker is running before deploy."

if [ ! -d "./node_modules" ]; then
  echo "Installing Cloudflare Wrangler..."
  npm install
fi

if ! npx wrangler whoami >/dev/null 2>&1; then
  npx wrangler login
fi

read -r -p "Worker name (default: agency-d2c-os): " WORKER_NAME
WORKER_NAME="${WORKER_NAME:-agency-d2c-os}"

read -r -p "Private R2 bucket name (default: ${WORKER_NAME}-warehouse): " BUCKET_NAME
BUCKET_NAME="${BUCKET_NAME:-${WORKER_NAME}-warehouse}"

read -r -p "Public URL (e.g. https://os.youragency.com or leave blank for workers.dev): " PUBLIC_ORIGIN
read -r -p "Website domains allowed to embed in iframe (optional, comma-separated): " EMBED_ORIGINS
read -r -p "First brand slug (default: my-brand): " DEFAULT_BRAND
DEFAULT_BRAND="${DEFAULT_BRAND:-my-brand}"

read -r -p "Owner console password (leave blank to auto-generate): " CONSOLE_PASS
if [ -z "$CONSOLE_PASS" ]; then
  CONSOLE_PASS="$(rand_secret)"
  echo "[generated] Save this Owner Password safely: $CONSOLE_PASS"
fi

read -r -p "Cloudflare R2 S3 Access Key ID: " R2_ACCESS_KEY
read -r -s -p "Cloudflare R2 S3 Secret Access Key: " R2_SECRET_KEY
echo ""
read -r -p "Cloudflare Account ID (32-char hex): " CF_ACCOUNT_ID

npx wrangler r2 bucket create "$BUCKET_NAME" >/dev/null 2>&1 || true

python3 - "$WORKER_NAME" "$BUCKET_NAME" "$PUBLIC_ORIGIN" <<'PY'
import re, sys
from pathlib import Path

worker, bucket, origin = sys.argv[1], sys.argv[2], sys.argv[3]
p = Path("wrangler.jsonc")
txt = p.read_text(encoding="utf-8")
txt = re.sub(r'"name"\s*:\s*"[^"]+"', f'"name": "{worker}"', txt, count=1)
txt = re.sub(r'"AIB_R2_BUCKET"\s*:\s*"[^"]+"', f'"AIB_R2_BUCKET": "{bucket}"', txt)
txt = re.sub(r'"bucket_name"\s*:\s*"[^"]+"', f'"bucket_name": "{bucket}"', txt)
if origin.startswith("https://"):
    host = origin.removeprefix("https://").split("/")[0]
    if not host.endswith(".workers.dev"):
        txt = re.sub(r'"pattern"\s*:\s*"[^"]+"', f'"pattern": "{host}"', txt)
p.write_text(txt, encoding="utf-8")
PY

put_secret() {
  local name="$1"
  local val="$2"
  [ -z "$val" ] && return 0
  printf '%s' "$val" | npx wrangler secret put "$name" >/dev/null
  echo "[secret] $name set"
}

put_secret "AIB_VAULT_KEY" "$(rand_secret)"
put_secret "AIB_CRON_SECRET" "$(rand_secret)"
put_secret "AIB_CONSOLE_PASSWORD_JSON" "{\"owner\":\"$CONSOLE_PASS\"}"
put_secret "AIB_DEFAULT_BRAND" "$DEFAULT_BRAND"
put_secret "AIB_CLOUD_BRANDS" "$DEFAULT_BRAND"
put_secret "AIB_PUBLIC_ORIGIN" "$PUBLIC_ORIGIN"
put_secret "AIB_EMBED_ORIGINS" "$EMBED_ORIGINS"
put_secret "AIB_R2_ACCESS_KEY_ID" "$R2_ACCESS_KEY"
put_secret "AIB_R2_SECRET_ACCESS_KEY" "$R2_SECRET_KEY"
put_secret "CLOUDFLARE_ACCOUNT_ID" "$CF_ACCOUNT_ID"

echo ""
echo "Deploying Cloudflare Worker + Container..."
npx wrangler deploy --containers-rollout=immediate

echo ""
echo "=== Done! Your private D2C OS is live ==="
if [ -n "$PUBLIC_ORIGIN" ]; then
  echo "Open:  $PUBLIC_ORIGIN"
  echo "OAuth: $PUBLIC_ORIGIN/oauth/mcp-client.json"
fi
echo "Next step: Open Settings -> Connections and click Sign in on Meta Ads, Shopify, and Google Ads."
