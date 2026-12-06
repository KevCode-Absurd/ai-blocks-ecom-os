# AI Blocks D2C OS

**A local-first multi-agent operating system for D2C brands** — paid media, creative production, 3D creative vector simulation, landing pages & CRO, SEO/AEO/GEO, retention, inventory, and profitability in one console.

[![Stack](https://img.shields.io/badge/Stack-Python%203.11%20%7C%20DuckDB%20%7C%20Plain%20JS-111111?style=flat-square)](#architecture)
[![Tests](https://img.shields.io/badge/Tests-1%2C558%2B%20passing-15803D?style=flat-square)](#verification)
[![Demo](https://img.shields.io/badge/Demo-1--Command%20Synthetic%20Brand-0A66C2?style=flat-square)](#instant-end-to-end-demo)

AI handles writing, art direction, and synthesis. A shared **Brand Brain** checks every claim, number, and tone against ground truth. **Code does all the math**, and **nothing goes live without owner approval**.

---

## Instant End-to-End Demo

This repository ships with a **pre-populated, 100% synthetic demo brand** (`clients/example-brand/`) containing 90 days of Meta Ads, creative formats, 3-second video hooks, store orders with 30/60/90-day repeat cohorts, COGS, fatigue alerts, and a ready Multi-Agent Daily Loop:

```bash
python -m core.console clients/example-brand --port 8767
```

Open `http://127.0.0.1:8767` to inspect **Overall Brand (Morning Coffee)**, **Agent Command**, **Campaign Structure**, **Predictive Creative Vector Simulator & Growth Lab**, **Control Plane (Zero-CLI `.env`, MCPs, OAuth, Guardrails & Audit Undo)**, and **Agency Matrix**.

---

## Key Capabilities

### 1. Predictive 3D Creative Vector Map & Trajectory Simulator (`core/sim/`)
Connects ad hooks, formats, and targeting directly to historical scaling and fatigue outcomes before spending budget on new creatives ([PRDs 13–16](docs/prds/13-PRD-CREATIVE-VECTOR-SPACE-ENGINE.md)):
- **Semantic / Creative Space (`v_sem`):** 768-d embeddings combining visual tags (`ad_elements`: hook, angle, pacing, captions, voiceover, aspect ratio), copy, script beats, and targeting context with structured attributes.
- **Behavioral / Performance Space (`v_perf`):** Encodes realized ROAS vs. account baseline, gross profit margin after ads, multi-week lifecycle decay (`decay_lambda`), spend-scaling elasticity, and frequency/fatigue slopes.
- **Joint 3D Projection & Pre-Spend Simulation:** Pure NumPy PCA projects ads, ad sets, and campaigns into a deterministic 3D vector space (`core/sim/vector_store.py`) so newly uploaded creatives (`upload_sim.py`) or proposed campaigns (`proposed_sim.py`) map onto historical winners/burners in <5ms.
- **Honest 30-Day Walk-Forward Backtest:** Scores predictions strictly using data `<= cutoff_date` against realized 30-day ROAS, revenue, and hold-up vs. taper-off trajectories.

### 2. Always-On Operations, Guardrails & Zero-CLI Control Plane (`core/alwayson/`, `core/console/`)
- **Hands-Free Sync & Quiet Morning Brief ([PRD 12](docs/prds/12-PRD-HANDS-FREE-SYNC-AND-QUIET-EMAILS.md)):** Incremental headless read-only sync (today + yesterday) with a communications agent that scores pending items P0–P4 on revenue, cost, brand, confidence, and urgency into one daily brief — with every number checked against warehouse facts.
- **Zero-CLI Control Plane ([PRD 17](docs/prds/17-PRD-10X-D2C-OS-30-STAGE-ROADMAP.md)):** Manage `.env` / API keys, MCP servers with live health probes, OAuth connectors, guardrails, and full audit/undo trails straight from the UI.
- **Brand Brain Fact & Design Checker:** Every generated ad, email, and landing page is checked against brand facts, offers, banned claims, and design guidelines before surfacing for review.

### 3. Unified D2C Desks

| Desk | What It Covers |
|---|---|
| **Overview & Brand Brain** | Store revenue, blended ad spend, MER, CAC, and contribution profit alongside the shared Brand Brain (facts, voice, products, offers, design guide). |
| **Meta Ads** | Live today view, profit-by-ad analysis, ranked weekly action plan, campaign structure, launch studio, and playbooks — every change gated by approval. |
| **Google Ads** | Account audit, keyword and negative mining, and performance overview (CSV/GA4-ready). |
| **Creative** | AI art-directed static image ads, video scripts, Google ad copy, influencer briefs, and creative similarity tracking. |
| **Landing Pages & CRO** | Brand-guided HTML/Shopify landing pages, CRO audits, and speed diagnostics. |
| **SEO / AEO / GEO** | Technical site audits, AI answer-engine visibility checks, and on-brand articles. |
| **Retention (Email, SMS, WhatsApp, Push)** | Stage-aware flows and campaigns pushed to Klaviyo, WhatsApp, or OneSignal as **drafts only**. |
| **Founder (Inventory & Profit)** | Live store stock, MOQ/case-pack reorder forecasts, cash requirements, and net profit after every cost. |

---

## Core Engineering Guarantees

1. **No math in the model.** Every KPI, cohort, elasticity curve, and backtest runs deterministically in Python and DuckDB. The LLM explains and synthesizes; it never invents numbers.
2. **No change without approval.** Ads, budgets, pages, and store edits wait in an approval queue, protected by deterministic safety guardrails in code (e.g., blocking budget increases when tracking is degraded) plus audit undo.
3. **Draft-only customer messaging.** Retention flows and campaigns are pushed as drafts and never sent to customers autonomously.
4. **Local-first privacy.** Each brand lives in git-ignored `clients/<brand>/`; credentials stay local in `.env` and are never logged.

---

## Getting Started

**One-command setup:**
- **Windows:** double-click `setup.cmd`
- **Mac / Linux:** `bash setup.sh`
- **Claude Code:** open this folder and run `/setup`

**Launch the console:**
```bash
open-console.cmd                                   # Windows
bash open-console.sh                               # Mac or Linux
python -m core.console clients/<brand> --port 8767 # Any brand, any port
python -m core.desktop                             # Native desktop window
```

> **Mobile / PWA:** Place the console behind an HTTPS tunnel (Cloudflare Tunnel or Tailscale Funnel), sign in, and choose **Add to Home Screen**.

Full guides: [docs/START_HERE.md](docs/START_HERE.md) · Index: [docs/README.md](docs/README.md)

---

## Architecture

| Path | Responsibility |
|---|---|
| `core/sim/` | Dual-Space Creative Vector Store (`vector_store.py`), live/upload/proposed simulators, and walk-forward backtests |
| `core/engine/` | Deterministic desk engines (profit, stock, ads, creative, CRO, SEO, retention) + AI writer/designer with Brand Brain checks |
| `core/alwayson/` | Headless incremental sync (`autosync.py`), priority comms agent (`comms.py`), and morning briefs (`brief.py`) |
| `core/console/` | Python console server, Control Plane APIs, and plain-JS PWA UI (`core/console/ui/`) |
| `core/connect/`, `core/act/` | Read-only data connectors (Meta, Shopify, Klaviyo, etc.) and guarded action executors |
| `core/memory/`, `core/knowledge/` | Persistent agent memory and grounded playbook retrieval |
| `agents/d2c-meta-media-buyer/` | Meta media-buying agent rules, skills, and prompts |
| `knowledge/` | Structured playbook cards across all desks |
| `docs/prds/` | Architecture & product PRDs ([00](docs/prds/00-MASTER-PRD.md)–[17](docs/prds/17-PRD-10X-D2C-OS-30-STAGE-ROADMAP.md)) |

**Stack:** Python 3.11, DuckDB, pandas, NumPy (zero heavy ML framework dependencies), plain JavaScript (zero build step), and pywebview for desktop. See [docs/prds/09-PRD-LEAN-FAST-PREMIUM.md](docs/prds/09-PRD-LEAN-FAST-PREMIUM.md) for latency and token budgets.

---

## Verification

```bash
python -m pytest core/test -q
python -m core.pack doctor <brand>
```
