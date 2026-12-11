# AI Blocks D2C Town

**A full-stack multi-agent operating system for D2C brands and agencies** — Meta & Google Ads, AI Creative Studio & 6-stage video pipeline, 3D creative vector simulation, Oracle early-signal prediction, Profit CAPI, Landing/CRO, Open-SEO/AEO/GEO, retention, inventory, and true contribution profit in one unified console.

[![Live Showcase](https://img.shields.io/badge/Showcase-useaiblocks.com%2Fd2c%2Ffounders-15803D?style=flat-square)](https://useaiblocks.com/d2c/founders)
[![Stack](https://img.shields.io/badge/Stack-Python%203.11%20%7C%20DuckDB%20%7C%20Cloudflare%20%7C%20MCP-111111?style=flat-square)](#architecture)
[![Tests](https://img.shields.io/badge/Tests-168%20Test%20Suites%20%2B%20Worker%20Parity-0A66C2?style=flat-square)](#verification)
[![Deploy](https://img.shields.io/badge/Deploy-Local%20%7C%20Desktop%20%7C%20PWA%20%7C%20Cloudflare%20BYOC-F38020?style=flat-square)](#getting-started--deployment)

AI handles creative synthesis, video script decomposition, art direction, and strategic diagnosis. A shared **Brand Brain** fact-checks every claim, offer, and tone against ground truth. **Code does all the math**, **MCP syncs run at `$0` LLM cost**, and **nothing goes live without human approval**.

---

## Instant End-to-End Demo

This repository ships with a **pre-populated, 100% synthetic demo brand** (`clients/example-brand/`) containing 90 days of Meta Ads, creative formats, 3-second video hooks, store orders with 30/60/90-day repeat cohorts, COGS, fatigue alerts, and a ready Multi-Agent Daily Loop:

```bash
python -m core.console clients/example-brand --port 8767
```

Open `http://127.0.0.1:8767` to explore **D2C Town**, **Brand Overview**, **Agent Board**, **Creative Studio & Video Pipeline**, **3D Creative Vector Simulator & Oracle Early Signals**, **Launch Studio**, **Control Center (Zero-CLI `.env`, MCPs, OAuth, Guardrails & Audit Undo)**, and **Agency Matrix**.

---

## End-to-End Capabilities

### 1. Creative Studio v6, Video Pipeline & Blind Gemini Ad Intelligence (`core/engine/creative_desk.py`, `core/console/creative_studio.py`, `agents/.../creative-intel/`)
- **Creative Library & Copy Deduplication (`core/connect/creative_library.py`):** Maps every spending Meta ad to local MP4/image assets and deduplicates base copy, dynamic variants, and carousel cards.
- **Unbiased Gemini Tagging & Timestamped Script Beats (`gemini_tag.py`, `gemini_script.py`):** Analyzes each distinct video (by SHA-256) *without showing performance results* to extract visual tags, archetypes, hook promises, and timestamped beats (`hook`, `problem_or_desire`, `product_reveal`, `social_proof`, `offer`, `cta`).
- **Creative Studio v6:** Runs statistical element-level ROAS lift regressions, generates **18 ready-to-test creative campaign concepts** enriched with Playbook #13 landing-page routing and historical winning references, drafts on-demand deep briefs with **1-click Google Docs export**, auto-replenishes launched/dismissed ideas, and hands finished assets straight into **Autonomous Launch Studio**.
- **Static Ads Studio & 6-Stage Video Pipeline (PRD-02):** Brand-grounded static ad batches (PNG rendering), 6-stage video projects (MP4 clips + custom creator/avatar references), Google Ads copy, and real-only influencer discovery & deal tracking.

### 2. Predictive 3D Creative Vector Simulator & Oracle Early Signals (`core/sim/`, `core/oracle/`)
- **Dual-Space 3D Creative Vector Map ([PRDs 13–16](docs/prds/13-PRD-CREATIVE-VECTOR-SPACE-ENGINE.md)):** Couples 768-d semantic creative vectors (`v_sem`: visual tags, 3s hooks, scripts, copy, targeting) with behavioral trajectories (`v_perf`: realized ROAS vs. baseline, gross profit after ads, decay constant `decay_lambda`, spend elasticity) via pure NumPy PCA for `<5ms` pre-spend simulation and honest **30-day walk-forward backtests**.
- **Oracle Early Signals & Budget Curves ([PRDs 19, 22](docs/prds/22-PRD-EARLY-SIGNALS.md)):** Pure-NumPy statistical engine (WLS, t-distribution p-values, 5-fold CV R², VIF, Spearman, exhaustive 1/2/3-feature search) identifying which **first 3-, 5-, or 7-day signals** predict an ad's **14–28 day ROAS, POAS, profit, or revenue**, paired with spend-scaling budget response curves.

### 3. Zero-LLM Remote MCP Connectors & Profit CAPI Edge Worker (`core/connect/`, `workers/profit-capi-worker/`)
- **Code-Driven Zero-LLM MCP (`mcp_client.py`, `meta_mcp.py`, `shopify_mcp.py`):** Connects directly to **Meta Ads, Shopify, Klaviyo, Google Ads, GA4, Firecrawl, and Apify** (plus direct Meta Graph API, Shiprocket, and `dlt` loaders) at **`$0` LLM token cost**.
- **Self-Hosted OAuth & Encrypted R2 Vault:** Serves `/oauth/mcp-client.json` from your own domain and encrypts `.mcp_oauth/` tokens with AES-256-GCM (`AIB_VAULT_KEY`) in private Cloudflare R2 storage.
- **Profit CAPI Cloudflare Worker (`workers/profit-capi-worker/`):** Optional edge worker sending real order gross profit (`AIB_GrossProfit` & `AIB_GrossProfit_NewCustomer`) to Meta Conversions API so Meta optimizes for profit instead of top-line revenue — without touching the store's native `Purchase` event, verified by shared Python/JS parity tests.

### 4. Always-On Multi-Agent OS, 1-Tap Approvals & Guardrails (`core/alwayson/`, `core/orchestrator/`, `core/governance/`)
- **Hands-Free Operations ([PRDs 12, 21](docs/prds/21-PRD-AGENT-BOARD-AND-MOTHERSHIP.md)):** Incremental headless sync (`autosync.py`), quiet-day-aware watchers, Agent Board, and priority-scored **P0–P4 Morning Briefs** checked against warehouse facts.
- **1-Tap Slack & WhatsApp Approvals + Deterministic Guardrails:** Cryptographically signed Slack and WhatsApp approval webhooks write directly to the approval ledger; hard code guardrails, compliance checks, Brand Brain fact-checks, Coherence Loop alerts, hash-chained action logs, and audit undo protect every live action.

### 5. Unified D2C Desks & Agency Suite (85+ Console Screens)

| Desk / Module | What It Covers |
|---|---|
| **Overview & Brand Brain** | Store revenue, blended spend, MER, CAC, contribution profit, Coherence Loop cross-checks, and shared Brand Brain (facts, voice, SKUs, offers, design rules). |
| **Meta Ads & Launch Studio** | Live today pacing, POAS by ad, weekly ranked moves, kill/scale & pause rules, bid ladders, Value Rules, incrementality/lift, decision replay, and guarded Launch Studio. |
| **Google Ads** | Account audit, keyword & negative mining, and Google Ads / GA4 MCP overview. |
| **Creative Desk & Studio** | Blind Gemini video/image tagging, script-beat analysis, 18-idea Creative Studio v6, Static Ads Studio, 6-Stage Video Pipeline, Google Ads copy, and influencers. |
| **Landing Pages & CRO** | Brand-guided HTML/Shopify landing page builder, CRO audits, and speed diagnostics. |
| **Open-SEO, AEO & GEO** | Technical SEO audits, SEO Launch & Watch, **AEO Query Board** (AI search visibility across models), and on-brand content publishing ([PRDs 23–24](docs/prds/23-PRD-AEO-QUERY-BOARD-AND-SEO-LAUNCH.md)). |
| **Retention** | Stage-aware Email, SMS, WhatsApp, and Push flows pushed to Klaviyo, WhatsApp, or OneSignal strictly as **drafts only**. |
| **Founder Profit & Stock** | Live store stock, MOQ/case-pack reorder timelines, cash requirements, and net contribution profit after every cost. |
| **Agency CRM & Portals** | Multi-brand Agency Matrix, Leak Audit, CRM pipeline & call coach, and role-preset embeddable Client Portals (`?embed=1`). |

---

## Core Engineering Guarantees

1. **No math in the model.** Every KPI, POAS figure, cohort, elasticity curve, early-signal regression, and backtest runs deterministically in Python and DuckDB.
2. **Zero-LLM data plumbing.** Daily syncs and MCP/Graph API pulls run in pure code at `$0` LLM cost.
3. **No change without approval.** Ads, budgets, pages, and store edits wait in an approval queue (console, Slack, or WhatsApp), enforced by code guardrails and audit undo.
4. **Draft-only customer messaging.** Retention flows and campaigns are pushed strictly as drafts.
5. **Local-first & BYOC sovereignty.** Brand warehouses live in git-ignored `clients/<brand>/` or your own private Cloudflare R2 bucket — never shared across tenants.

---

## Getting Started & Deployment

**Local Setup (Windows / Mac / Linux):**
- **Windows:** double-click `setup.cmd` · **Mac / Linux:** `bash setup.sh` · **Claude Code:** run `/setup`

**Launch Modes:**
```bash
open-console.cmd                                   # Windows console
bash open-console.sh                               # Mac / Linux console
python -m core.console clients/<brand> --port 8767 # Any brand, any port
python -m core.desktop                             # Native desktop app (pywebview)
```

**Cloudflare BYOC Agency Kit (`~$5–$7/mo` for 1–40+ brands):**
Deploy the entire console, encrypted R2 OAuth vault, custom domain, embeddable portals, and 1-tap Slack/WhatsApp webhooks into your own Cloudflare account in 3 minutes — see [deploy/cloudflare/README.md](deploy/cloudflare/README.md).

Full guides: [docs/START_HERE.md](docs/START_HERE.md) · Index: [docs/README.md](docs/README.md) · Live showcase: [useaiblocks.com/d2c/founders](https://useaiblocks.com/d2c/founders)

---

## Architecture

| Path | Responsibility |
|---|---|
| `core/connect/` | Zero-LLM remote MCP client (Meta, Shopify, Klaviyo, Google Ads, GA4, Firecrawl, Apify), Graph API runners, `dlt` loaders, Creative Library |
| `core/engine/` | Deterministic desk engines (profit, stock, reorder, Meta ops, Creative Desk, Landing/CRO, Open-SEO/AEO/GEO, Retention, Coherence, Brand Brain) |
| `core/sim/` & `core/oracle/` | Dual-Space 3D Creative Vector Simulator, Early Signals statistical engine, Budget Response Curves, walk-forward backtests |
| `core/alwayson/` & `core/orchestrator/` | Headless incremental sync, watchers, Agent Board, P0–P4 morning briefs, multi-agent orchestration |
| `core/act/` & `core/governance/` | Guarded action executors, Slack/WhatsApp approval webhooks, compliance checks, bid ladders, reconciliation |
| `core/console/` & `core/desktop/` | Python server, Control Center APIs, 85+ plain-JS PWA screens (`core/console/ui/`), and `pywebview` desktop shell |
| `core/crm/` & `core/cloud/` | Agency CRM, Leak Audit, client portal access presets, AES-256-GCM encrypted R2 sync |
| `core/eval/` & `core/expert/` | Golden-task evals, decision/Q&A/memory benchmarks, bias auditor, release gates |
| `agents/d2c-meta-media-buyer/` | Meta media-buying agent skills (account auditor, Gemini creative intel, data analyst, decision planner, deployer, signal QA) |
| `workers/profit-capi-worker/` | Cloudflare Worker sending gross-profit (`AIB_GrossProfit`) events to Meta Conversions API |
| `deploy/cloudflare/` | One-script BYOC Cloudflare Workers + Containers + R2 deployment kit |
| `docs/prds/` | Architecture & product PRDs ([00](docs/prds/00-MASTER-PRD.md)–[25](docs/prds/25-PRD-CRISP-APP-AND-ONE-CLICK-SETUP.md)) |

**Stack:** Python 3.11, DuckDB, `dlt`, pandas, NumPy, Pydantic, Claude Agent SDK / Deep Agents / LangGraph (multi-provider routing), plain JavaScript (zero build step), `pywebview`, and Cloudflare Workers + R2.

---

## Verification

```bash
python -m pytest core/test -q          # 168 Python test suites
python -m core.pack doctor <brand>     # Brand warehouse & contract health check
cd workers/profit-capi-worker && npm test  # Profit CAPI worker + Python parity tests
```
