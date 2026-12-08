# AI Blocks E-Commerce OS — Execution Tickets

| Ticket | Phase | PRD | Owner | Deliverable | Status |
|---|---|---|---|---|---|
| T0.1 | Phase 0 | PRD-00 | Coordinator | Fork `meta-media-buyer-agent` to `ai-blocks-ecom-os` & create private GitHub repo | DONE |
| T0.2 | Phase 0 | PRD-00 | Coordinator | Create `core/env_util.py` shared-key & Brand-Wall-safe `.env` loader | DONE |
| T0.3 | Phase 0 | PRD-00 | Coordinator | Write `docs/prds/00..05` PRDs and `TICKETS.md` | DONE |
| T0.4 | Phase 0 | PRD-00 | Coordinator | Upgrade `lib.js`, `kit.js`, `index.html`, `serve.py` for 4-Desk navigation & inline binary/HTML | DONE |
| T1.1 | Phase 1 | PRD-01 | Brand Brain Engineer | `core/engine/brand_brain.py` (9 files, zero-em-dash lint, grounding review, context compiler, auto-updates) | DONE |
| T1.2 | Phase 1 | PRD-01 | Brand Brain Engineer | `core/console/brand_brain_routes.py` + `desk_routes.py` registration | DONE |
| T1.3 | Phase 1 | PRD-01 | Brand Brain Engineer | `core/console/ui/screens/brandbrain.js/.css` + `index.html` registration | DONE |
| T1.4 | Phase 1 | PRD-01 | Brand Brain Engineer | Hydrate 9-file Brand Brains + assets for both configured local brands cleanly | DONE |
| T1.5 | Phase 1 | PRD-01 | Brand Brain Engineer | `core/test/test_brand_brain.py` + Brand Wall & syntax gate | DONE |
| T2.1 | Phase 2 | PRD-02 | Creative Desk Engineer | `core/engine/creative_desk.py` (Static Sprint/Recreate/PDP/Photoshoot, 6-Stage Video Pipeline, Influencer engine) | DONE |
| T2.2 | Phase 2 | PRD-02 | Creative Desk Engineer | `core/console/creative_desk_routes.py` + `desk_routes.py` registration | DONE |
| T2.3 | Phase 2 | PRD-02 | Creative Desk Engineer | `creative_static.js/.css`, `creative_video.js/.css`, `creative_influencers.js/.css` + `plan.js` handoff | DONE |
| T2.4 | Phase 2 | PRD-02 | Creative Desk Engineer | `core/test/test_creative_desk.py` + Brand Wall & syntax gate | DONE |
| T3.1 | Phase 3 | PRD-03 | SEO & AEO/GEO Engineer | `core/engine/seo_desk.py` (Frontshelf-aligned AEO/GEO runner, wrong-facts, rival map, outreach, `llms.txt` crawler, content/tool studio) | DONE |
| T3.2 | Phase 3 | PRD-03 | SEO & AEO/GEO Engineer | `core/console/seo_desk_routes.py` + `desk_routes.py` registration | DONE |
| T3.3 | Phase 3 | PRD-03 | SEO & AEO/GEO Engineer | `seo_geo.js/.css`, `seo_audit.js/.css`, `seo_content.js/.css` + `index.html` registration | DONE |
| T3.4 | Phase 3 | PRD-03 | SEO & AEO/GEO Engineer | `core/test/test_seo_desk.py` + Brand Wall & syntax gate | DONE |
| T4.1 | Phase 4 | PRD-04 | Landing, CRO & Speed Engineer | `core/engine/landing_desk.py` (Speed + Code Optimizer/Tests, URL Cloner + 5 Funnels + OS 2.0 `.zip`, CRO + Heatmaps) | DONE |
| T4.2 | Phase 4 | PRD-04 | Landing, CRO & Speed Engineer | `core/console/landing_desk_routes.py` + `desk_routes.py` registration | DONE |
| T4.3 | Phase 4 | PRD-04 | Landing, CRO & Speed Engineer | `lp_builder.js/.css`, `lp_cro.js/.css`, `lp_speed.js/.css` + `index.html` registration | DONE |
| T4.4 | Phase 4 | PRD-04 | Landing, CRO & Speed Engineer | `core/test/test_landing_desk.py` + Brand Wall & syntax gate | DONE |
| T5.1 | Phase 5 | PRD-05 | Coherence & Integration Engineer | `core/engine/coherence.py` + `coherence_routes.py` + Copilot context enrichment | DONE |
| T5.2 | Phase 5 | PRD-05 | Coherence & Integration Engineer | `coherence.js/.css` + inline Coherence badges on Media Buyer & Landing Pages | DONE |
| T5.3 | Phase 5 | PRD-05 | Coherence & Integration Engineer | `core/test/test_coherence.py` + Brand Wall & syntax gate | DONE |
| T6.1 | Phase 6 | All | Coordinator | Full `pytest` suite + `node --check` + `py_compile` across repo | DONE |
| T6.2 | Phase 6 | All | Coordinator | Live browser QA across both configured brands on every new & existing desk | DONE |
| T6.3 | Phase 6 | All | Coordinator | Push clean `main` branch to `KevCode-Absurd/ai-blocks-ecom-os` | DONE |
| T7.1 | Phase 7 | PRD-06 | Coordinator | Write `06-PRD-OVERALL-BRAND-AND-GOOGLE-ADS.md`, update `00-MASTER-PRD.md` and `TICKETS.md` | DONE |
| T7.2 | Phase 7 | PRD-06 | Overall Brand & Navigation Engineer | `brand_overview.py` + routes + `brand_overview.js/.css` + `today.js` revenue toggle + 6-Area Nav (`lib.js`, `kit.js`, `index.html`) + `test_brand_overview.py` | DONE |
| T7.3 | Phase 7 | PRD-06 | Google Ads Engine & API Engineer | `core/engine/google_ads_desk.py` + `core/console/google_ads_routes.py` + `test_google_ads_desk.py` (unconnected blank state, GA4 bridge, CSV/API, 4-tier keywords & negatives, headlines/titles/bidding/5-gate audit) | DONE |
| T7.4 | Phase 7 | PRD-06 | Google Ads Desk UI Engineer | `google_overview.js/.css`, `google_keywords.js/.css`, `google_audit.js/.css` | DONE |
| T7.5 | Phase 7 | PRD-06 | Creative Desk Google & Cross-Platform Engineer | Cross-platform `platform` option on static/video + Google Ad Copy Studio (`creative_desk.py`, `creative_desk_routes.py`, `creative_google.js/.css`) + tests | DONE |
| T7.6 | Phase 7 | PRD-06 | Coherence, Copilot & Sources Integration Engineer | Wire Google Ads & Overall Brand into `coherence.py`, `copilot.py`, `chat.js`, `sources.py` + tests | DONE |
| T7.7 | Phase 7 | All | Coordinator & Browser QA Verifier | Full `pytest`, `node --check`, `py_compile`, Bundles refresh, Dual-brand truth gate check, live Browser QA | DONE |
| T7.8 | Phase 7 | All | Coordinator | Update `TICKETS.md` DONE and push clean `main` branch to `origin` | DONE |
| T8.1 | Phase 8 | PRD-07 | Coordinator | Write `07-PRD-GROUNDED-RAG-SKILLS-AND-RECURSIVE-LOOP.md` (with Skool/Drive integration matrix), update `00-MASTER-PRD.md` & `TICKETS.md` | DONE |
| T8.2 | Phase 8 | PRD-07 | Multi-Domain RAG Engineer | Distill verified `ecomos-sources` + Skool frameworks into `knowledge/playbooks/{creative,landing_cro,google_ads,seo_aeo}/*.jsonl`; extend `playbook_card.schema.json`, `card_retriever.py`, and add `core/knowledge/desk_rag.py` | DONE |
| T8.3 | Phase 8 | PRD-07 | Brand Grounding Engineer | `core/engine/brand_grounding.py` (historical corpus compiler, voice fingerprint, `ai-copy-blacklist` linter, past script vault), routes in `brand_brain_routes.py`, UI panels in `brandbrain.js/.css` | DONE |
| T8.4 | Phase 8 | PRD-07 | Grounded Creative Engineer | Upgrade `creative_desk.py`, `creative_desk_routes.py`, `creative_{static,video,google,influencers}.js/.css` with brand-grounded copy/scripts, `iterate_winner`, 8 Levers, 5-Headline Angles, 5-beat UGC, Strategic Audit, Video Presets, Hook Pack & grounding receipts | DONE |
| T8.5 | Phase 8 | PRD-07 | Site Mirror & CRO Evolution Engineer | Upgrade `landing_desk.py`, `landing_desk_routes.py`, `lp_cro.js/.css`, `lp_builder.js/.css` with `crawl_site_snapshot`, 3-Stage Gradual CRO Evolution Ladder, Live Before/After patched iframe preview, `faithful_mirror`, and Shopify Liquid export | DONE |
| T8.6 | Phase 8 | PRD-07 | Recursive Experiment Engineer | `core/engine/experiment_log.py` + `core/console/experiment_log_routes.py` + `experiment_log.js/.css` (`#experiment-log`) with cross-desk tracking, lineage chains, probability scoring, `card_outcomes` & `recent-changes.md` feedback | DONE |
| T8.7 | Phase 8 | PRD-07 | Platform Integration Engineer | Integrate RAG, Site Snapshot CRO, Grounding Coverage & Recursive Experiment Log into `copilot.py`, `chat.js`, `coherence.py`, `sources.py`, `lib.js`, `kit.js`, `index.html` | DONE |
| T8.8 | Phase 8 | All | QA & Verification Lead | New tests (`test_multi_domain_rag.py`, `test_brand_grounding.py`, `test_cro_evolution.py`, `test_experiment_log.py`), extended `test_creative_desk.py` / `test_copilot_scheduler.py`, full `pytest`, `py_compile`, `node --check`, Bundles, dual-brand truth check, live Browser QA | DONE |
| T8.9 | Phase 8 | All | Coordinator | Mark `T8.1`–`T8.9` DONE in `TICKETS.md`, verify clean git status (zero `clients/` tracked), commit & push `main` | DONE |
| T9.1 | Phase 9 | PRD-08 | Coordinator | Write `08-PRD-RETENTION-EMAIL-SMS-WHATSAPP-PUSH.md`, update `00-MASTER-PRD.md` and `TICKETS.md` | DONE |
| T9.2 | Phase 9 | PRD-08 | Retention Knowledge Engineer | `knowledge/playbooks/email_sms/ecomos_email.jsonl` (EM cards from 14-EML, 17-CXP, Skool email docs), `knowledge/retention/*.json`, schema/retriever/desk_rag `email_sms` domain, `test_retention_knowledge.py` | DONE |
| T9.3 | Phase 9 | PRD-08 | Retention Engine Engineer | `core/engine/retention_desk.py` (brand kit, Email Studio HTML + checks, flows by stage, SMS/WhatsApp/push composers + checks, calendar, audit, push orchestration) + `test_retention_desk.py` | DONE |
| T9.4 | Phase 9 | PRD-08 | Messaging Platforms Engineer | `core/connect/messaging_platforms.py` (Klaviyo read + draft writes, WhatsApp template submit, OneSignal templates, DLT/BSP exports), `runtime/klaviyo_via_mcp.md`, `test_messaging_platforms.py` | DONE |
| T9.5 | Phase 9 | PRD-08 | Retention Console Engineer | `retention_desk_routes.py`, `ret_overview`, `ret_email`, `ret_flows`, `ret_messages` screens, nav group Email & SMS, routes test | DONE |
| T9.6 | Phase 9 | PRD-08 | Coordinator | Copilot, Coherence, Sources and Experiment Log integration | DONE |
| T9.7 | Phase 9 | All | Coordinator & QA | Full `pytest`, `node --check`, `py_compile`, browser QA on both local brands, commit and push `main` | DONE |
| T9.8 | Phase 9 | Founder PRD | Founder Stock Engineer | Founder-mode Stock & reorder screen: `core/engine/reorder.py` (trend forecast with damping, weekday pattern, sold-out days left out and a 14-day back-test; order-by dates, quantities with MOQ and case pack, weekly make plan, BOM parts, warehouses, cash check, dead stock), `reorder_routes.py`, `founder_stock.js/.css`, `test_reorder.py` | DONE |
| T9.9 | Phase 9 | All desks | Coordinator | AI writes, Brand Brain checks: `core/engine/ai_writer.py` (write, rule check, model check, one repair, drop what is still flagged), new model tasks `copywriting` and `brand_check`; used by emails, flows, SMS, WhatsApp, push, landing pages, SEO and ad copy; labelled template fallback when no model is reachable | DONE |
| T9.10 | Phase 9 | Founder PRD | Founder Stock Engineer | Live stock from the store: Shopify connector route (`shopify_mcp.pull_stock`), per-location rows, daily `stock_history.csv`, "Read stock from Shopify" on the Stock screen, finished kits counted toward their parts, kit cash not counted twice | DONE |
| T9.11 | Phase 9 | All desks | Coordinator | AI designs, Brand Brain checks: `core/engine/ai_design.py` (design guide + theme + live site as context; sanitize, fact check every visible line, brand basics, design-guide "never" rules, one repair), model task `design`; AI-designed emails with fixed footer and "Describe a change"; landing pages and image-ad art direction designed by AI | DONE |
| T10.1 | Phase 10 | PRD-09 | Coordinator | Write `09-PRD-LEAN-FAST-PREMIUM.md` and these tickets; final review, full test run, README, push `main` | DONE |
| T10.2 | Phase 10 | PRD-09 | Repo Hygiene & Docs | Root files, `docs/` (not `docs/prds/`), console/desktop PRD files, `.gitignore`, setup/open scripts, `.claude/commands`: merge and delete stale docs, rename to AI Blocks D2C OS | DONE |
| T10.3 | Phase 10 | PRD-09 | Content Desks A | `landing_desk.py`, `creative_desk.py` + tests: line-by-line review, dead code, slow paths, model calls and prompt size | DONE |
| T10.4 | Phase 10 | PRD-09 | Content Desks B | `retention_desk.py`, `seo_desk.py`, `google_ads_desk.py`, `ai_writer.py`, `ai_design.py`, `brand_grounding.py`, `brand_brain.py`, `coherence.py`, `experiment_log.py` + tests; designed email faster | DONE |
| T10.5 | Phase 10 | PRD-09 | Core Platform | `core/models.py` (leaner `claude -p`), `core/{act,connect,memory,sim,knowledge,runtime,alwayson,pack,orchestrator,eval,expert,governance,capi,learn}`, other engine files, `workers/` | DONE |
| T10.6 | Phase 10 | PRD-09 | Console Server | `core/console/*.py`, `core/desktop/*.py`: time every GET route on both brands, fix slow ones, startup, desktop app name, PWA serving | DONE |
| T10.7 | Phase 10 | PRD-09 | Console UI | `core/console/ui/**`: premium polish, rename, PWA manifest + service worker, dead CSS/JS, first paint | DONE |
| T10.8 | Phase 10 | PRD-09 | Agents, Knowledge & Tests | `agents/**`, `knowledge/**`, test infrastructure: dead files, slowest tests report | DONE |
| T10.9 | Phase 10 | PRD-09 | Coordinator | Browser check of both brands, desktop app build, server running for the owner | DONE (desktop exe not rebuilt this phase) |

## Phase 11: demo brand and client pack (PRD-10)

| Ticket | Phase | PRD | Owner | Deliverable | Status |
|---|---|---|---|---|---|
| T11.1 | Phase 11 | PRD-10 | Coordinator | Currency follows the brand: `api.brand()` and the UI money formatter use the brand's currency (USD shows $, K and M) | DONE |
| T11.2 | Phase 11 | PRD-10 | Data Engineer | `core/demo/` seeded generator: reads `clients/<brand>/demo_spec.yaml`, writes every raw Meta, store, cost, Google, GA4, shipping, stock, calendar and retention file, runs the sync | DONE |
| T11.3 | Phase 11 | PRD-10 | Data Engineer | Demo brand spec and brand files (Brand Brain, theme, goal, founder, tuning, offline connections); economics checked against the spec | DONE |
| T11.4 | Phase 11 | PRD-10 | Creative Engineer | Real Ad Library ads into the creative library; Gemini tag, script beats, visual tags, regression and deep pass on the demo brand | DONE |
| T11.5 | Phase 11 | PRD-10 | Coordinator | Agent outputs (pack run, act daily, value rules, desks) and a screen-by-screen browser check with numbers tied out | DONE (pack run, act daily, value rules; Overall Brand, Meta and Founder screens checked in the browser) |
| T11.6 | Phase 11 | PRD-10 | Release Engineer | Bundle fix (root files and `.claude/` reach the pack; generic only) | DONE |
| T11.7 | Phase 11 | PRD-10 | Release Engineer | `deploy/tunnel/` (Cloudflare Tunnel), `deploy/server/` (Docker, compose, systemd, Caddy), Windows desktop notes and Python 3.11 pin | DONE |
| T11.8 | Phase 11 | PRD-10 | Release Engineer | Two skills (`d2c-os-agency`, `d2c-os-founder`), pack `README.md` and `INSTRUCTIONS.md`, skills zipped into the pack | DONE |
| T11.9 | Phase 11 | PRD-10 | Coordinator | How-it-works document, end to end, with demo brand examples | DONE |
| T11.10 | Phase 11 | PRD-10 | Coordinator | Tests (generator ties out, currency, bundle has no client data), full suite, browser QA | DONE (full suite green except one data-freshness check on a live brand between syncs) |

## Phase 12: the agency CRM, call scoring and coaching (PRD-11)

| Ticket | Phase | PRD | Owner | Deliverable | Status |
|---|---|---|---|---|---|
| T12.1 | Phase 12 | PRD-11 | CRM Engineer | `core/crm/` store (SQLite, chained change log, migrations), install mode, `agency/.env` key file, `.gitignore` and pack wall | DONE |
| T12.2 | Phase 12 | PRD-11 | CRM Engineer | Lead intake: CSV, Calendly (CSV and signed webhook), Google Calendar (ICS file and feed), Meta lead forms (CSV and signed webhook), dedupe by email then domain | DONE |
| T12.3 | Phase 12 | PRD-11 | CRM Engineer | Proposals and contracts from templates, signing links, simple e-signature and signed record; access page and Create client; access Checklist for every install | DONE |
| T12.4 | Phase 12 | PRD-11 | Call Sources Engineer | `core/crm/sources.py`: Zoom, Google Meet, Fireflies pulls (read only), recorder webhook, VTT, SRT, TXT, DOCX, JSON and audio (faster-whisper, optional); match to lead and rep; consent gate | DONE (live services not tested) |
| T12.5 | Phase 12 | PRD-11 | Coaching Engineer | `core/crm/coach.py` and `core/crm/rubrics/`: editable rubrics, rules metrics and scoring, Claude scoring on the plan with quote checks, follow-up draft, suggested stage | DONE |
| T12.6 | Phase 12 | PRD-11 | Coaching Engineer | Rep scorecards, company learning (moments, objections with win rates, criteria against winning with sample sizes), playbook the owner approves, weekly coaching note draft | DONE |
| T12.7 | Phase 12 | PRD-11 | Console Engineer | `crm_routes.py` (rep scope from console roles, calls, call page, clips, uploads, pulls, rubrics, coaching, learning, demo), `public.py` calls webhook, role passed to desk routes | DONE |
| T12.8 | Phase 12 | PRD-11 | Console UI | Screens: Sales today, Pipeline (side panel, My leads, keys), Calls, call page, Coaching, Learning, Contracts, Onboarding, Checklist; `crm.css` | DONE |
| T12.9 | Phase 12 | PRD-11 | Data Engineer | `core/crm/demo.py`: 3 reps, 25 leads, about 35 calls, marked demo, seed and clear | DONE |
| T12.10 | Phase 12 | PRD-11 | QA | `test_crm.py`, `test_crm_console.py`, `test_crm_coach.py`; console, models, pack and desktop suites; browser check at desktop and phone widths | DONE |
| T12.11 | Phase 12 | PRD-11 | Docs | `docs/pack/CRM.md` (in the pack), this PRD, CRM sections in the pack README, INSTRUCTIONS and the agency skill | DONE |
| T12.12 | Phase 12 | PRD-11 | Coordinator | Link `CRM.md` from `HOW_IT_WORKS.md`, review, commit | DONE (linked; commit waits for the owner) |

---

## Phase 13–16: Predictive Creative Vector Simulator (PRDs 13–16)

| Ticket | Phase | PRD | Owner | Scope | Status |
|---|---|---|---|---|---|
| T13.1 | Phase 13 | PRD-13 | Core Engine | DuckDB feature extraction & lifecycle trajectory builder with strict `cutoff_date` isolation (`core/sim/vector_store.py`) | DONE |
| T13.2 | Phase 13 | PRD-13 | Core Engine | Dual-space encoder (`v_sem` via `gemini-embedding-001` + structured features + offline fallback; `v_perf` lifecycle/elasticity/fatigue; `v_joint`) + SVD 3D/2D projection basis | DONE |
| T13.3 | Phase 13 | PRD-13 | Core Engine | Ad -> Ad Set -> Campaign spend-weighted centroid roll-up, bucket classifier, cosine k-NN neighbor engine, companion DuckDB persistence | DONE |
| T13.4 | Phase 13 | PRD-13 | Core + UI | 30-day walk-forward backtest scorer + interactive 3D rotatable Canvas / 2D toggle Vector Map tab in `#simulator` | DONE |
| T14.1 | Phase 14 | PRD-14 | Path 1 | Live entity discovery & hierarchical Campaign -> Ad Set -> Ad composite tree (`core/sim/live_forecast.py`) | DONE |
| T14.2 | Phase 14 | PRD-14 | Path 1 | Own-overweighted trajectory & budget-elasticity forecaster with `meta_activity_log` awareness, hold-up vs taper-off verdicts, p20/p80 bands | DONE |
| T14.3 | Phase 14 | PRD-14 | Path 1 | `/api/desk/sim2/live` and `/api/desk/sim2/live/forecast` routes + 30d backtest accuracy validation | DONE |
| T14.4 | Phase 14 | PRD-14 | Path 1 UI | Live Campaigns tab (composite tree, single-ad isolation, budget slider, horizon & ROAS/Revenue/GP chart, neighbor drawer) | DONE |
| T15.1 | Phase 15 | PRD-15 | Path 2 | Gemini 4 Neon Vision creative scanner (`core/sim/upload_sim.py`) with SHA-256 disk cache and offline deterministic fallback | DONE |
| T15.2 | Phase 15 | PRD-15 | Path 2 | Live `v_sem` encoding, frozen-basis 3D/2D map projection, Meta winner-take-most consolidated campaign batch aggregator | DONE |
| T15.3 | Phase 15 | PRD-15 | Path 2 | Empirical With vs Without Optimizations lift engine (placements, targeting, campaign placement, enhancements OFF, budget pacing) + `/api/desk/sim2/upload/simulate` | DONE |
| T15.4 | Phase 15 | PRD-15 | Path 2 UI | Upload & Test tab (single/batch drag-and-drop, Gemini breakdown cards, live Vector Map overlay, Single vs Consolidated, With vs Without chart & waterfall) | DONE |
| T16.1 | Phase 16 | PRD-16 | Path 3 | Account baseline calculator & multi-source proposal aggregator (`plan_next` + `creative_studio` + vector-cluster opportunity miner in `core/sim/proposed_sim.py`) | DONE |
| T16.2 | Phase 16 | PRD-16 | Path 3 | Proposal time-trajectory & budget-tier simulator with demographic/audience multipliers and `+%` lift vs account baseline | DONE |
| T16.3 | Phase 16 | PRD-16 | Path 3 | `/api/desk/sim2/proposed` and `/api/desk/sim2/proposed/simulate` routes | DONE |
| T16.4 | Phase 16 | PRD-16 | Path 3 UI | Proposed Campaigns tab (proposal cards, Proposed vs Baseline time & budget charts, interactive tuning, Load in Launch handoff) | DONE |
| T17.1 | Phase 17 | PRD-17 | Simulator Personality | Brand Creative DNA Playbook (What Worked / What Didn't / Launch Next), interactive Format × Angle profit matrix, and Vector Space constellation glow/beacons | DONE |
| T17.2 | Phase 17 | PRD-17 | Control Plane | Zero-CLI .env & API Key Vault backend + UI (masked preview, add/edit/delete, live connection test) | DONE |
| T17.3 | Phase 17 | PRD-17 | Control Plane | Native in-app MCP Server Registry (HTTP/SSE/Stdio add/edit/toggle/delete/probe, zero Claude CLI dependency) | DONE |
| T17.4 | Phase 17 | PRD-17 | Control Plane | Interactive editable Signal & Data Flow canvas (click node to inspect/edit/Sync Now) | DONE |
| T17.5 | Phase 17 | PRD-17 | System Health | Unified /api/desk/control/health scanner + persistent shell Health Pill surfacing broken keys/syncs/MCPs with 1-click Fix | DONE |
| T17.6 | Phase 17 | PRD-17 | Agent Command OS | 6 Specialist Agents + Orchestrator Agent + Role-Routed Comms Agent + Closed Daily Loop (Yesterday -> Executed -> Today + Simulator Feedback -> EOD Recap) | DONE |
| T17.7 | Phase 17 | PRD-17 | App Clarity | Smart stale-date awareness, decluttered primary navigation surfacing Command & Control Plane, and Actions contrast/pricing polish | DONE |
| T17.8 | Phase 17 | PRD-17 | Roadmap Stages 8 & 10-30 | All 30 stages shipped end-to-end: 5-hub nav, Brand Structure Explorer, Morning Coffee executive mode, Live 30d/90d Simulator replies, Two-Way Comms + NL reply parser, EOD calibration, OAuth expiry monitor, MCP Tool Playground, Guardrails + CONFIRM LIVE gate, Growth Lab (Creative Gallery, 3s Video Hooks, Blended MER, Fatigue Radar, Clone DNA, Cohort LTV), SWR hover prefetch, Inline YAML config editor + .bak rollback, Agency Multi-Brand Matrix, Guided Onboarding Wizard, Immutable Audit & 1-Click Undo, Stage 30 Release Gate (`core/test/test_release_gate.py`) | DONE |
| T18.1 | Phase 18 | PRD-18 | Full-Funnel Archive Audit & PRD-18 | Audit all 56 cut screens from `599603e`, verify backend route coverage, map zero-overlap Hub architecture & author `docs/prds/18-PRD-FULL-FUNNEL-RESTORATION-AND-UNIFIED-WORKSPACES.md` | DONE |
| T18.2 | Phase 18 | PRD-18 | Restore All 56 Archived Screens & 47 CSS Files | Restore all 56 JS and 47 CSS files from `c8ab0be`, validate `node --check`, remove dead references & ensure zero em dashes | DONE |
| T18.3 | Phase 18 | PRD-18 | Unified Hub Engine (`hubs.js` + `hubs.css`) & Zero-Overlap Shell | Build lazy-loading Hub Engine with sub-tabs, sub-pills, hover prefetch, plain-English action guidance, 100% legacy `#hash` compatibility, Ctrl+K deep-search, and `see_money` privacy enforcement | DONE |
| T18.4 | Phase 18 | PRD-18 | Interactive Visual Guide, Glossary & Live Screenshots | Build in-app `#guide` workspace (`guide_hub.js/.css`) + upgrade `/guide` (`guide.py`, `guide.md`) with SEO/Landing/Video/Retention/MetaGuard docs, live ROAS/POAS calculator, interactive checklists, and live console screenshots | DONE |
| T18.5 | Phase 18 | PRD-18 | Repo Cleanup & Zero-Overlap Regression Tests | Clean unwanted/stray files, replace stale dead-link regex with dynamic Hub-aware route validator, add full Hub/Guide test coverage | DONE |
| T18.6 | Phase 18 | PRD-18 | Full Verification, Live E2E & Speed Benchmarks | Pass all guards (`check_guards.py`, `ast-grep`, `ruff`, `pyright`, `oxlint`, `node --check`), TLA+ TLC specs, drift lock, full `pytest`, and headless live E2E + speed benchmarks (75/75 routes, 0 errors, 352ms boot, 99ms tab p50) | DONE |
| T18.7 | Phase 18 | PRD-18 | Ship Everywhere (GitHub, Cloud Web App & Windows Desktop) | Push verified commit to GitHub (`main`), rebuild Windows Desktop App (`python -m core.desktop build`), and deploy Cloudflare 24/7 Web App (`deploy/cloudflare`) | DONE |
