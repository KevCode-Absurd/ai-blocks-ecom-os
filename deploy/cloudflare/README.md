# Deploy D2C OS to Your Own Cloudflare (BYOC Agency Kit)

Run the entire D2C OS inside **your own Cloudflare account** with **zero dependency on `useaiblocks.com`**.

- **100% private data:** DuckDB warehouses, Brand Brain files, and encrypted OAuth tokens live strictly in your private Cloudflare R2 bucket.
- **Zero-LLM daily data sync:** Direct Python MCP connects to Meta Ads, Shopify, Google Ads, and GA4 with `$0` LLM cost.
- **Self-hosted OAuth:** Your Worker serves `/oauth/mcp-client.json` directly from your own domain.
- **Encrypted OAuth persistence:** `.mcp_oauth/` tokens are encrypted with AES-256-GCM (`AIB_VAULT_KEY`) before syncing to R2, so you never re-authenticate after cold restarts.
- **Typical cost:** `~$5-$7/month` on Cloudflare Workers Paid + R2 (covers 1 to 40+ brands).

---

## 3-Minute Setup

### Prerequisites
1. A [Cloudflare Workers Paid](https://dash.cloudflare.com) account (`$5/mo`) with R2 enabled.
2. Create an R2 API Token (`R2 -> Manage R2 API Tokens -> Create API Token`, Object Read & Write) and note the Access Key ID, Secret Access Key, and your 32-character Cloudflare Account ID.
3. Node.js 20+ and Docker Desktop running locally.

### Windows (PowerShell)
```powershell
cd deploy/cloudflare
powershell -ExecutionPolicy Bypass -File .\setup-agency.ps1
```

### macOS / Linux
```bash
cd deploy/cloudflare
bash ./setup-agency.sh
```

The script automatically:
1. Signs into your Cloudflare account via Wrangler.
2. Creates your private R2 bucket and configures `wrangler.jsonc`.
3. Generates a cryptographically strong `AIB_VAULT_KEY` (AES-256-GCM OAuth vault) and `AIB_CRON_SECRET`.
4. Uploads all Wrangler secrets and deploys your Worker + Container.

---

## Custom Domain (e.g. `app.youragency.com`)

Add your domain in `wrangler.jsonc` (must be an active zone in your Cloudflare account):

```jsonc
"routes": [
  { "pattern": "app.youragency.com", "custom_domain": true }
]
```

Then set `AIB_PUBLIC_ORIGIN` to `https://app.youragency.com` so OAuth callbacks and `/oauth/mcp-client.json` advertise your brand domain.

---

## Embed Inside Your Agency or Client Website

1. Set the `AIB_EMBED_ORIGINS` secret to the comma-separated website origins allowed to embed your console:
   ```bash
   printf 'https://portal.youragency.com,https://clientbrand.com' | npx wrangler secret put AIB_EMBED_ORIGINS
   ```
2. Open **Settings -> People & access** inside the console.
3. Pick a 1-click **Role Preset** (`Client Portal`, `Media Buyer`, `Creative Team`, or `Agency Owner`) to create a personal access link.
4. Copy the ready-made **Portal Button HTML** or **Iframe Embed (`?embed=1`)** snippet directly into your website or client portal.

---

## 1-Tap Slack & WhatsApp Approvals

1. Open **Board -> Approval channels**.
2. Copy the signed webhook URLs shown on the screen:
   - **Slack Interactivity Request URL:** `https://<your-domain>/hooks/approvals/<brand>/slack`
   - **WhatsApp Cloud API Webhook URL:** `https://<your-domain>/hooks/approvals/<brand>/whatsapp`
3. Paste into your Slack App (Interactivity & Shortcuts) or Meta WhatsApp Cloud API app. Every button tap is cryptographically verified and writes straight to your approval ledger.
