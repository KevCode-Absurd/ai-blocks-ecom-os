# 24/7 Cloud Architecture, Exact Pricing & Setup Guide

Local laptop mode remains the default (`python -m core.console` or the Windows Desktop App). This guide covers the **optional** 24/7 cloud runtime (`core/cloud/`) so your data warehouse, intraday `[yesterday, today]` sync, nightly close, and Always-On agent keep running automatically even when your laptop is shut off.

---

## 1. Architecture: Why Local NVMe DuckDB + Cloudflare R2 Beats a Remote Cloud DB

1. **Query speed (1-5 ms vs 50-200 ms):** Every D2C OS screen executes 5-15 analytical SQL queries against `warehouse.duckdb`. Keeping DuckDB on the container or VM's local NVMe disk right next to Python makes every screen render in milliseconds with zero network hops and zero compute-hour billing cliffs.
2. **Free durable cloud warehouse storage (Cloudflare R2 Free Tier = \$0/mo):**
   - **10 GB/month free storage**, **\$0 egress forever**, 1M writes/mo, 10M reads/mo.
   - `core/cloud/r2_sync.py` checkpoints DuckDB, packs `warehouse.duckdb` + `memory/` + `inputs/` + `outputs/sync/` (explicitly excluding `.env` secrets and lock files), verifies SHA-256, and pushes/pulls snapshots across restarts or between cloud and laptop (`python -m core.cloud push|pull <brand>`).
   - Compare with **MotherDuck Lite**: 10 GB storage, only **10 Pulse CU-hours/month** free, and the paid Business tier jumps straight to **\$250/month**. Local NVMe DuckDB + R2 Free avoids both WAN latency and the \$250/mo cliff.
3. **One unified 24/7 process (`python -m core.cloud run`):**
   - Runs the Console HTTP server on `0.0.0.0:$PORT` (automatic non-localhost personal-link authentication via `core/console/access.py`).
   - Runs the multi-brand `core.alwayson` supervisor across every active non-demo brand in `clients/` (auto-initializes timers for `job:daily`, `job:refresh`, `job:brief`, `job:watch`, `job:memory_reflect`).
   - Exposes `POST /api/cloud/cron` (fail-closed `X-Cloud-Cron-Secret` header) for scheduled Cloudflare Cron Triggers (`refresh`, `nightly`, `tick`) + automatic R2 snapshot flush.
   - Connects seamlessly to the Windows Desktop App via `--cloud-url https://<your-host>` (or `AIB_CLOUD_URL` env var), skipping local Python/DuckDB startup altogether.
4. **Fast headless cloud pulls (2-5 seconds, zero Claude clicks):**
   - In cloud mode, configure read-only direct API tokens in each brand's `.env`:
     - Meta: `meta.route: api` + `META_ACCESS_TOKEN` (read-only `ads_read` system user token; verified by `core/connect/meta_pull.py`).
     - Shopify: `store.route: shopify_api` + `SHOPIFY_ACCESS_TOKEN` (`read_orders`, `read_products`, `read_customers`; `core/connect/store_api.py`).
     - Metabase / Custom API: already direct HTTP over HTTPS.
   - Check readiness anytime with: `python -m core.cloud doctor`.

---

## 2. Exact Monthly Cost Comparison (Official Pricing Pages)

| Option | Compute & Storage | Warehouse Persistence | Monthly Cost (Est.) | Best For |
| :--- | :--- | :--- | :--- | :--- |
| **A. Cloudflare Containers + R2 + Cron** *(uses existing \$5/mo Workers Paid)* | `basic` (1 GiB RAM, 4 GB disk) or `standard-1` (4 GiB RAM, 8 GB disk); wakes on HTTP + Cron, sleeps after 10m idle | Cloudflare R2 Free (10 GB, \$0 egress) | **\$0.35 - \$2.00 / mo** extra on top of existing \$5/mo Workers Paid *(or ~\$7/mo extra if `basic` never sleeps 24/7)* | **Fastest path if you already pay \$5/mo for Cloudflare Workers Paid**; zero new vendor signups |
| **B. Oracle Cloud Always Free ARM + Cloudflare Tunnel + R2** | 2 OCPU Ampere ARM, 12 GB RAM, 200 GB NVMe block storage (24/7 never-sleep) | Local 200 GB NVMe + R2 Free backup | **\$0.00 / mo** | Strictly \$0/mo always-hot 24/7 never-sleep server (requires OCI account + occasional capacity retry on signup) |
| **C. Hetzner Cloud CX23 + Cloudflare Tunnel + R2** | 2 vCPU x86, 4 GB RAM, 40 GB NVMe, 20 TB traffic (24/7 never-sleep) | Local 40 GB NVMe + R2 Free backup | **EUR 5.49 (~ \$6.49 / mo)** flat cap | Simplest 5-minute dedicated 24/7 never-sleep Linux VPS with zero cold starts |
| **D. Fly.io (`shared-cpu-1x` + 5 GB Volume)** | 1 shared vCPU, 512 MB-1 GB RAM, 5 GB NVMe volume | Persistent Fly Volume (\$0.15/GB) + R2 | **~\$4.50 - \$7.45 / mo** | Managed container PaaS without managing a VPS |
| **E. Railway Hobby** | Always-on container (billed per vCPU-s & GB-s; \$5 credit included) | 5 GB volume (\$0.15/GB) | **~\$5.00 - \$10.00 / mo** | Simple Git-push container hosting |
| **F. Azure App Service Linux (B1)** | 1 dedicated core, 1.75 GB RAM, 10 GB storage | Azure storage + R2 | **~\$13.14 / mo** | Teams already standardized on Azure (already wired in `.github/workflows/deploy-azure-webapp.yml`) |

### Cloudflare Containers Metered Math (On Workers Paid \$5/mo)
Included free every month in Workers Paid: **25 GiB-hrs memory**, **375 vCPU-min active CPU**, **200 GB-hrs disk**, **10M requests**, **5 Cron Triggers**, **1 TB egress (NA/EU) / 500 GB elsewhere**.
- Overage rates: Memory `\$0.0000025 / GiB-s`, active CPU `\$0.000020 / vCPU-s`, Disk `\$0.00000007 / GB-s`.
- Typical usage (~60 active hours/month: 5x/day 3-hour cron sync + 1x/night close + ~1.5h/day console browsing, `sleepAfter = "10m"`):
  - `basic` (1 GiB RAM, 4 GB disk): `(60 - 25) * 3600 * 0.0000025 = \$0.32` memory + `\$0.01` disk + `\$0.00` CPU = **~\$0.33 / month extra**.
  - `standard-1` (4 GiB RAM, 8 GB disk, recommended for ~1 GB DuckDB): `(240 - 25) * 3600 * 0.0000025 = \$1.94` memory + `\$0.07` disk + `\$0.00` CPU = **~\$2.01 / month extra**.

---

## 3. Step-by-Step Setup: Option A (Cloudflare Containers + R2 + Cron)

1. **Check local brand cloud-readiness:**
   ```bash
   python -m core.cloud doctor
   ```
   Ensure each active brand has:
   - An owner personal link in `people.yaml` (required when serving on `0.0.0.0`):
     ```bash
     python -m core.console.access add clients/<brand> owner@yourdomain.com owner
     ```
   - Read-only direct API tokens (`META_ACCESS_TOKEN`, `SHOPIFY_ACCESS_TOKEN`) in `clients/<brand>/.env` and `route: api` / `shopify_api` in `connections.yaml` for 2-5 second headless pulls.
2. **Create a Cloudflare R2 bucket & API token (in Cloudflare Dashboard -> R2 Object Storage):**
   - Create bucket `d2c-os-warehouse` (or reuse an existing bucket with prefix `d2c-os`).
   - Create an **R2 API Token** with **Object Read & Write** scoped to that bucket; save `Access Key ID` and `Secret Access Key`.
3. **Seed your existing local warehouses into R2 (one-time upload from your laptop):**
   ```bash
   export CLOUDFLARE_ACCOUNT_ID="<your-account-id>"
   export AIB_R2_BUCKET="d2c-os-warehouse"
   export AIB_R2_ACCESS_KEY_ID="<r2-access-key-id>"
   export AIB_R2_SECRET_ACCESS_KEY="<r2-secret-access-key>"

   python -m core.cloud push clients/<brand>
   ```
4. **Deploy the Cloudflare Worker + Container (`deploy/cloudflare/`):**
   ```bash
   cd deploy/cloudflare
   npm install
   npx wrangler login

   # Set runtime secrets once (never committed to git)
   npx wrangler secret put AIB_CRON_SECRET
   npx wrangler secret put CLOUDFLARE_ACCOUNT_ID
   npx wrangler secret put AIB_R2_ACCESS_KEY_ID
   npx wrangler secret put AIB_R2_SECRET_ACCESS_KEY

   # Edit wrangler.jsonc vars: set AIB_CLOUD_BRANDS="brand-a,brand-b" and AIB_DEFAULT_BRAND="brand-a"
   npm run deploy
   ```
5. **Attach your custom domain (free HTTPS):**
   - In Cloudflare Dashboard -> Workers & Pages -> `aib-d2c-os-cloud` -> Settings -> Domains & Routes -> Add Custom Domain (e.g. `os.yourdomain.com`).
6. **Open from Browser, Phone (PWA), or Windows Desktop App:**
   - Browser / Phone: open `https://os.yourdomain.com/?k=<your-owner-key>` once (sets HttpOnly cookie).
   - Desktop App (optional cloud mode):
     ```bash
     python -m core.desktop --cloud-url https://os.yourdomain.com
     ```
     Or set `"cloud_url": "https://os.yourdomain.com"` in `%LOCALAPPDATA%\AIBlocks\desktop\settings.json`.

---

## 4. Step-by-Step Setup: Option B/C (24/7 Never-Sleep VPS + Cloudflare Tunnel)

Use this if you want zero cold starts even after 10+ minutes idle (Oracle Cloud Always Free = **\$0/mo**, or Hetzner CX23 = **~EUR 5.49/mo**):

1. Provision an Ubuntu 24.04 VM with Docker + Docker Compose installed.
2. Clone the repository and copy `deploy/vps/.env.example` to `deploy/vps/.env`.
3. In Cloudflare Zero Trust -> Networks -> Tunnels -> Create a Tunnel -> copy the `CLOUDFLARE_TUNNEL_TOKEN` into `deploy/vps/.env`, and map your public hostname (e.g. `os.yourdomain.com`) to `http://d2c-os:8767`.
4. Pull your brand snapshots from R2 (or copy `clients/<brand>/` over SSH) and start the 24/7 stack:
   ```bash
   docker compose -f deploy/vps/docker-compose.yml --profile tunnel up -d --build
   ```
5. Verify health and live 24/7 supervisor status:
   ```bash
   curl https://os.yourdomain.com/healthz
   curl -H "X-Console-Key: <your-owner-key>" https://os.yourdomain.com/api/cloud/status
   ```
