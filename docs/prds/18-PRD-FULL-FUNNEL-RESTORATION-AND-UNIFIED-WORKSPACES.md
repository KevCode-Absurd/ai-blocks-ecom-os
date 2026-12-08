# PRD-18: Full-Funnel Restoration, Unified Zero-Overlap Hubs & Interactive Visual Guide

**Status:** DONE
**Date:** 2026-12-08
**Owner:** AI Blocks D2C OS Core Team

---

## 1. Problem Statement & Root Cause

In commit `599603e`, 56 UI screen files (and 47 CSS files) that had previously been grouped under the collapsible **Lab & Archive** section were deleted from `core/console/ui/screens/`, while 100% of their backend Python engines and API routes (`seo_desk_routes.py`, `landing_desk_routes.py`, `creative_desk_routes.py`, `retention_desk_routes.py`, `google_ads_routes.py`, `founder_routes.py`, `crm_routes.py`, `launch_studio.py`, `plan_next.py`, `playbooks.py`, `capi_screen.py`, `value_rules_routes.py`, `coherence_routes.py`, `experiment_log_routes.py`, `guide.py`, etc.) remained active.

As a result, the entire built D2C growth funnel became unreachable in the UI:
- **Video Ads** (`creative_video.js`), **Influencers & UGC** (`creative_influencers.js`), and **Google Ad Copy** (`creative_google.js`) disappeared from Creative Studio.
- **SEO & AEO/GEO** (`seo_geo.js`, `seo_audit.js`, `seo_content.js`) disappeared completely.
- **Landing Pages, CRO & Site Speed** (`lp_builder.js`, `lp_cro.js`, `lp_speed.js`) disappeared completely.
- **Retention Studios** (`ret_email.js`, `ret_flows.js`, `ret_messages.js`) disappeared behind an overview-only screen.
- **Google Ads Deep Dives** (`google_keywords.js`, `google_audit.js`) disappeared.
- **Meta Ads Full Operations** (`launch.js`, `plan.js`, `playbooks.js`, `analysis.js`, `budget.js`, `pacing.js`, `goals.js`, `ads.js`, `valuerules.js`, `capi.js`, `signals.js`, `history.js`) disappeared.
- **Founder P&L, Stock & Operations** (`founder.js`, `founder_stock.js`, `stock.js`, `inputs.js`, `shipping.js`) disappeared.
- **Testing, Brand Memory & Coherence** (`coherence.js`, `experiment_log.js`, `experiments.js`, `lift.js`, `memory.js`, `lessons.js`, `learn.js`) disappeared.
- **Agency CRM & System Governance** (`crm_*.js`, `access.js`, `sources.js`, `data.js`, `rules.js`, `log.js`, `traces.js`, `agent.js`, `approvals.js`, `setup.js`) disappeared.

At the same time, simply dumping 76 flat links back into the left sidebar would overwhelm operators and create navigation confusion.

---

## 2. Core Product Principles

1. **100% Functionality Restored, Zero Features Lost:** All 56 archived screens are restored and wired to their live backend routes.
2. **Zero Overlap Between Sections:** Every capability has exactly ONE canonical home. No duplicate tabs, no duplicate Meta Ops screen (MetaGuard micro-features stay cleanly integrated into Meta Ads, Ads Manager, Creative Studio, and Settings).
3. **Consolidated Hub Workspaces with Sub-Tabs:** Instead of 76 confusing sidebar links, the left sidebar stays razor-sharp (~22 items across 5 groups). Related workflows live together inside one tabbed Hub workspace with plain-English "What to do here" orientation headers.
4. **Lazy On-Demand Screen Loading for Speed:** Restored specialist screens load on demand via `core/console/ui/hubs.js` (with hover prefetch and in-memory caching), keeping initial shell load fast and gzipped bundle size lean.
5. **100% Legacy `#hash` & Ctrl+K Compatibility:** Every old hash (`#creative-video`, `#seo-geo`, `#lp-builder`, `#ret-email`, `#launch`, `#founder`, `#crm-pipeline`, etc.) automatically opens its parent Hub on the exact tab, and Ctrl+K searches across all 76 screens.
6. **Interactive Visual Guide & Glossary:** Both an in-app `#guide` workspace and the standalone `/guide` reference page (linked by every "Learn more" tooltip) provide interactive walkthroughs, live ROAS/POAS/Break-even calculators, searchable plain-English glossary terms, and real console screenshots.
7. **Money Privacy & Guardrails Preserved:** All GP-1 through GP-8 invariants, `see_money: false` scrubbing, RBAC, zero em dashes, zero dead links, and TLA+ drift locks remain 100% intact.

---

## 3. Complete 56-Screen Restoration & Zero-Overlap Consolidation Map

| Sidebar Group | Canonical Hub (Sidebar Item) | Consolidated In-Page Sub-Tabs (Zero Overlap) | Restored Screens Mapped |
|---|---|---|---|
| **Command** | Overall Brand (`#brand-overview`) | Executive cross-channel overview + MetaGuard Setup Check | *(Active)* |
| **Command** | Actions (`#actions`) | **Queue** (`actions`) · **Email Approvals & Outbox** (`approvals`) | `approvals.js` |
| **Command** | Ask Atlas AI (`#chat`) | Interactive Copilot & Scheduled Actions | *(Active)* |
| **Growth Channels** | Meta Ads (`#today`) | **Overview** (`today`) · **Ads Manager** (`manager`) · **Launch & Playbooks** (`launch`, `plan`, `playbooks`) · **Budget & Pacing** (`pacing`, `budget`, `goals`) · **Deep Dive & Signals** (`analysis`, `ads`, `valuerules`, `capi`, `signals`, `history`) | `launch`, `plan`, `playbooks`, `pacing`, `budget`, `goals`, `analysis`, `ads`, `valuerules`, `capi`, `signals`, `history` (12) |
| **Growth Channels** | Google Ads (`#google-overview`) | **Overview** (`google-overview`) · **Keywords & Negatives** (`google-keywords`) · **Feed & Bidding Audit** (`google-audit`) | `google_keywords`, `google_audit` (2) |
| **Growth Channels** | Creative Studio (`#creative-static`) | **Static Ads** (`creative-static`) · **Video Ads (6-Stage)** (`creative-video`) · **Influencers & UGC** (`creative-influencers`) · **Google Ad Copy** (`creative-google`) | `creative_video`, `creative_influencers`, `creative_google` (3) |
| **Growth Channels** | SEO & AEO/GEO (`#seo-geo`) | **AEO / GEO (AI Search)** (`seo-geo`) · **Technical Audit** (`seo-audit`) · **Content Studio** (`seo-content`) | `seo_geo`, `seo_audit`, `seo_content` (3) |
| **Growth Channels** | Landing Pages & CRO (`#lp-builder`) | **Page Builder & Cloner** (`lp-builder`) · **CRO & Heatmaps** (`lp-cro`) · **Site Speed** (`lp-speed`) | `lp_builder`, `lp_cro`, `lp_speed` (3) |
| **Growth Channels** | Retention (`#ret-overview`) | **Overview & Calendar** (`ret-overview`) · **Email Studio** (`ret-email`) · **Automated Flows** (`ret-flows`) · **SMS, WhatsApp & Push** (`ret-messages`) | `ret_email`, `ret_flows`, `ret_messages` (3) |
| **Growth Channels** | Channel Mix (`#mix`) | Cross-channel attribution, blended MER & spend share | *(Active)* |
| **Intelligence** | Profit & P&L (`#profit`) | **Campaign Profit (POAS)** (`profit`) · **Founder P&L & Cash Flow** (`founder`) | `founder` (1) |
| **Intelligence** | Costs & Stock (`#costs`) | **Unit Costs & COGS** (`costs`) · **Input Costs & Hedges** (`inputs`) · **Shipping & RTO** (`shipping`) · **Catalog Stock** (`stock`) · **Reorder Planner** (`founder-stock`) | `inputs`, `shipping`, `stock`, `founder_stock` (4) |
| **Intelligence** | Brand Brain (`#brandbrain`) | **Brand Brain** (`brandbrain`) · **Coherence Loop** (`coherence`) · **Memory** (`memory`) · **Lessons** (`lessons`) · **Learning & Evals** (`learn`) | `coherence`, `memory`, `lessons`, `learn` (4) |
| **Intelligence** | Creative Simulator (`#simulator`) | Predictive Creative Vector Space Engine (Live, Upload, Proposed) | *(Active)* |
| **Intelligence** | Experiments & Lift (`#experiment-log`) | **Experiment Log** (`experiment-log`) · **Ad Tests** (`experiments`) · **Incrementality & Lift** (`lift`) | `experiment_log`, `experiments`, `lift` (3) |
| **Control Plane** | Control Plane (`#control-center`) | **Control Center** (`control-center`: Flow, Env, MCP, Cloud, Guardrails, Sync, Audit) · **Sources & Uploads** (`sources`) · **Warehouse Data** (`data`) · **Rules** (`rules`) · **Activity Log** (`log`) · **AI Traces & Evals** (`traces`) | `sources`, `data`, `rules`, `log`, `traces` (5) |
| **Control Plane** | Agent Command (`#agent-os`) | **Multi-Agent OS** (`agent-os`) · **Always-On Runs & Digest** (`agent`) | `agent` (1) |
| **Control Plane** | Campaign Structure (`#brand-structure`) | Brand -> Funnel -> Campaign -> Ad Set -> Creative Format Tree | *(Active)* |
| **Control Plane** | Agency & CRM (`#agency-matrix`) | **Brand Portfolio** (`agency-matrix`) · **Sales Today** (`crm-today`) · **Pipeline** (`crm-pipeline`) · **Calls** (`crm-calls` + `crm_call`) · **Coaching** (`crm-reps`) · **Sales Learning** (`crm-learning`) · **Contracts** (`crm-contracts`) · **Client Onboarding** (`crm-onboarding`) · **Access Checklist** (`access`) | `crm_today`, `crm_pipeline`, `crm_calls`, `crm_call`, `crm_common`, `crm_reps`, `crm_learning`, `crm_contracts`, `crm_onboarding`, `access` (10) |
| **Workspace** | Guide & Glossary (`#guide`) | **Interactive Playbooks** (with screenshots & Try-It deep links) · **Live Metric Glossary & Calculators** · **Full Reference (`/guide`)** | *(New Interactive Hub + upgraded `/guide`)* |
| **Workspace** | Settings (`#settings`) | **Settings** (`settings`) · **Brand Intake & Setup** (`setup`) | `setup` (1) |
| **Workspace** | People (`#people`) | Team roles, access & money privacy | *(Active)* |
| **Workspace** | Brand Setup Wizard (`#onboarding`) | 3-minute zero-CLI onboarding wizard | *(Active)* |

**Total Restored Files:** 56 / 56 JS + 47 / 47 CSS.
**Total Sidebar Items:** 23 clean workspaces across 5 groups (zero overlap, zero dead links).

---

## 4. Technical Design: Unified Workspace Hub Engine (`hubs.js`)

1. **Declarative Hub Registry (`window.AIB_HUBS`):** Maps each Hub ID to its tabs, optional sub-pills (for dense sections like Meta Deep Dive), plain-English action guide banner, and lazy asset manifests (`js`, `css`, `deps`).
2. **Zero-Friction Lazy Loader:**
   - Core screens stay in the single gzipped `/b/<hash>.js` bundle.
   - Restored specialist screens load on demand from `/screens/<name>.js` and `/screens/<name>.css` with promise deduplication, hover prefetching, and automatic dependency ordering (`crm_common.js` -> `crm_call.js` -> `crm_*.js`, `ret_overview.js` -> `ret_*.js`).
3. **Seamless Route & Hash Interception:**
   - `lib.js` checks `window.AIB_HUBS.resolve(id)` during routing.
   - Visiting `#creative-video`, `#seo-audit`, `#lp-cro`, `#manager`, `#founder`, etc., highlights the parent Hub in the sidebar, renders the Hub tab bar with the exact tab active, dynamically toggles the Date Picker if the active tab uses dates, and respects `MONEY_SCREENS` privacy.
   - Ctrl+K (`palette()`) indexes every Hub tab as `Hub Name > Tab Name` with full keyword matching.
4. **Interactive Visual Guide (`guide_hub.js` + `guide.py` + `guide.md`):**
   - Captures real headless screenshots of key workspaces (Overall Brand, Meta Ads, Creative Studio Video Ads, SEO & AEO/GEO, Landing Pages & CRO, Retention, Profit & P&L, Simulator) into `core/sim/static/guide-shots/`.
   - Embeds clickable zoomable screenshots, interactive step-by-step checklists (persisted in `localStorage`), live ROAS/POAS/Break-even ROAS calculator, and searchable plain-English glossary in both `#guide` and `/guide`.

---

## 5. Verification, Speed & Deployment Acceptance Criteria

- **Guards & Static Checks:** `check_guards.py`, `ast-grep`, `ruff`, `pyright`, `oxlint`, `node --check` on ALL JS files (including all 56 restored files) exit `0`.
- **Formal Specs & Drift Lock:** `verify_specs.py` and `check_drift.py` exit `0`.
- **Automated Tests:** Full `pytest` suite (unit + fuzz + 8 seeded-DB E2E + new Hub/Guide/Dead-Link tests) exits `0`.
- **Live Browser E2E & Speed Benchmark:** Start local console, visit all major Hubs & restored tabs (Meta Ads, Video Ads, SEO & AEO/GEO, Landing Pages & CRO, Retention, Profit/Founder, Costs/Stock, Brand Brain, Experiments, Control Plane, Agency CRM, Guide & Glossary), verify 0 console errors, 0 failed network requests, and fast load/tab-switch latencies.
- **Clean Repo & Deploy:** Remove stray caches/unwanted temp files, commit & push to GitHub (`main`, CI green), rebuild Windows Desktop App (`dist/AIBlocks-D2C-OS-0.1.0-win64.zip`), and deploy Cloudflare 24/7 Web App (`deploy/cloudflare`).
