# PRD 17 — D2C OS 10× Blueprint: Radical Interpretability, Zero-CLI Control Plane & Multi-Agent Operating System (30-Stage Roadmap)

> **Status:** Active Master Roadmap (Stages 1–6 implemented in Wave 1; Stages 7–30 sequenced for rapid execution)
> **Scope:** Entire AI Blocks D2C OS application (`core/console`, `core/orchestrator`, `core/alwayson`, `core/sim`, `core/connect`, `core/console/ui`)
> **North Star:** A founder or media buyer opens D2C OS, understands in **under 5 seconds** what made money, what lost money, what formats/creatives/structures work, and what to launch or fix next — and can edit **every API key, `.env` variable, MCP server, data sync, and specialist agent directly in the UI** without ever opening Claude Code or a terminal.

---

## 1. Ruthless App-Wide Audit: Where D2C OS Currently Goes Wrong

Before building 30 stages, we audited all **74 UI screens**, **58 backend console modules**, **12 always-on modules**, **23 connect modules**, and **4 simulator modules**. Here is the unvarnished diagnosis of what hurts interpretability, economic value, and end-to-end autonomy today:

| # | Current Failure Mode | Where It Lives | Why It Hurts Economic Outcomes & UX | Verdict |
|---|---|---|---|---|
| **A1** | **Severe Screen Sprawl (74 screens in 10 nav groups)** | `ui/lib.js` (`ORDER`, `GROUP_ORDER`), `ui/screens/*` | Users face 74 loosely overlapping screens (`today` vs `brand-overview` vs `founder`, `actions` vs `approvals` vs `plan`, `sources` vs `data` vs `setup`, `agent` vs `chat` vs `memory` vs `learn` vs `lessons` vs `log` vs `traces`). Cognitive overload kills daily habit. | **CONSOLIDATE** into 5 focused workspaces + progressive disclosure (`Core` vs `Deep Dive`), keeping every legacy `#hash` working via clean routing/tabs. |
| **A2** | **Dead-End `₹0` First Impression When Warehouse Lags Today** | `lib.js` (`defaultRange`), `brand_overview.js`, `today.js`, `manager.js` | When wall-clock today (`6 Dec`) has no synced live rows yet while warehouse has data through `3 Dec`, landing on Today shows `₹0` and `"Meta Ads: Not connected"` — making a healthy brand look broken. | **FIX IMMEDIATELY**: Auto-detect stale live day, show clear synced-window fallback banner + 1-click **"Sync Now"** or **"Jump to latest synced day"**. |
| **A3** | **Read-Only `.env`, No In-App MCP Manager, Claude Code Dependency** | `sources.js`, `sources.py`, `settings.js`, `agent.js` | Admin panel says *"Read only here"* for `.env` keys; connectors say *"Add it in claude.ai, Settings > Connectors"* and rely on `claude mcp list`; dry-run says *"switched in tuning.yaml, not here"*. Users are forced back into terminal/Claude Code. | **ELIMINATE CLI DEPENDENCY**: Build a full **Control Plane** (`#control-center`) with masked `.env`/API Vault + live Test button, full MCP Server CRUD + health probe, editable interactive Signal Flow Map, and 1-click Sync per source. |
| **A4** | **Silent / Scattered Breakages** | Spread across `sources.js`, `sync_desk.py`, `capi.js`, `agent.js` | If a token expires, a CSV is stale, an MCP server is unreachable, or a sync fails, users only discover it after clicking into buried setup screens. | **FIX IMMEDIATELY**: Unified `/api/desk/control/health` scanner + persistent subtle **Health Pill** in the shell (`All healthy` / `N broken · Fix →`) with direct 1-click repair links. |
| **A5** | **Monolithic Single-Agent UI Instead of Specialist → Orchestrator → Comms** | `agent.js`, `core/alwayson/comms.py` | Today's `Agent` screen shows one generic loop (`PULL → CHECK → PROPOSE → YOU → ACT`). Meta Ads, Google Ads, Store/Inventory, Retention, Creative, and Simulator do not appear as distinct inspectable/editable specialist agents, nor is there a dedicated **Orchestrator** prioritizing across them and handing off to a pure **Comms Agent** that routes role-specific crisp briefs (Meta buyer gets Meta, Google buyer gets Google, Founder gets P&L + top moves). | **BUILD AGENT COMMAND (`#agent-os`)**: Explicit **Specialists → Orchestrator → Comms → Recipients** architecture, interactive editable topology, and closed **Yesterday → Executed → Today + Simulator Feedback → EOD Recap** daily loop. |
| **A6** | **Simulator Needs Instant Brand/Campaign/Format Structure & Personality** | `simulator_v2.js`, `vector_store.py` | The Spend × ROAS Quadrant + Vector Similarity Arcs fixed scatter readability, but users still want an immediate 3-second read on **Brand Creative DNA**: *What worked, What didn't, What to launch next*, which **creative formats & hooks** drive profit, and a Vector Space with visual craft, personality, glow, and spotlight interactivity. | **UPGRADE SIMULATOR**: Add **Brand & Creative DNA Playbook** (What Worked / What Didn't / Launch Next + interactive Format × Angle profit matrix) + expressive constellation spotlight & pulsing live-ad beacons on the Vector Map. |
| **A7** | **Low-Economic-Value / Unpriced Noise** | `actions.js` (`—` impact rows), `traces.js`, `history.js`, `coherence.js`, `models.js` | Proposals with `—` economic impact force users to guess priority; internal debug screens (`traces`, `models`, `valuerules`, `history`, `learn`, `lessons`) sit at the same visual tier as money-making screens. | **PRUNE & PRICE**: Every action displays an explicit ₹/mo profit impact or Simulator-estimated range; demote diagnostic screens into collapsible **Diagnostics / Lab** or merge into Control Plane. |
| **A8** | **Overlapping / Confusing Data Viz Contrast** | `actions.js` donut (two near-identical greys), dense multi-table screens | Several legacy screens still pack 6+ tables without hierarchy or use indistinguishable grey slices. | **STANDARDIZE**: High-contrast clean visual hierarchy, generous whitespace, strict 3-to-5 metric takeaways, full-screen expand (`⤢`) on every analytical card. |

---

## 2. Design Principles (The 10× Bar)

1. **5-Second Economic Clarity:** Every primary screen answers three questions above the fold: *(1) Are we making money? (2) What worked & what's leaking? (3) What single action moves the most profit right now?*
2. **Whitespace, Contrast & Calm Precision:** Linear-inspired visual discipline (Inter + tabular numerals, crisp 1px hairlines, clear light/dark parity, green/red strictly for profit/loss, violet accent for focus/selection/vector intelligence) **plus** tasteful visual personality where data comes alive (interactive vector constellations, glowing active nodes, live animated flow pipes).
3. **Zero-CLI Self-Sufficiency:** Every secret, `.env` slot, API endpoint, MCP server, sync trigger, specialist prompt, guardrail, and comms recipient is inspectable, testable, and editable inside D2C OS.
4. **Role-Scoped Crisp Comms:** Never dump a 4-page wall of text. Orchestrator ranks by economic impact + Simulator forecast; Comms routes a crisp 5-bullet brief to the exact owner (Meta Buyer, Google Buyer, Founder, Creative/Ops).
5. **Closed Feedback Loop:** Every day closes the loop: *Yesterday's Truth → Yesterday's Agent Actions → Today's Orchestrated Plan (with Simulator forecast) → EOD Outcome & Learning*.

---

## 3. The 30-Stage 10× Roadmap

### Phase I — Crystal-Clear Interpretability & Visual Personality (Stages 1–6) · *Wave 1 (Implementing Now)*

- **Stage 1 · Brand Creative DNA & Simulator Visual Personality (`#simulator`)**
  - Add an instant **"What Worked · What Didn't · Launch Next"** executive synthesis strip and interactive **Format × Angle Profit Matrix** directly inside the Simulator.
  - Upgrade the Vector Space canvas with visual personality: radial constellation spotlight on selection, subtle breathing pulse rings on live open ads, smooth animated similarity arcs, and interactive hover dimming so the underlying structure of the brand's creatives jumps off the screen.
- **Stage 2 · Zero-CLI Control Plane: `.env` & API Key Vault (`#control-center`)**
  - Full in-app `.env` editor (grouped by Meta, Google, Store/Metabase/Shopify, AI/Gemini, Comms, Custom) with masked values, add/update/delete, atomic `.bak` writes, and live **Test Key / Probe Connection** button. Never logs or returns raw secrets in read APIs.
- **Stage 3 · Native MCP Server Manager (`#control-center`)**
  - First-class in-app MCP Server registry (`clients/<brand>/config/mcp_servers.json`) supporting HTTP/SSE and local Stdio MCP servers: Add, Edit, Enable/Disable, Delete, inspect declared tools, and Test Reachability directly from the UI — completely independent of Claude Code.
- **Stage 4 · Interactive Editable Signal Flow Map & 1-Click Sync (`#control-center`)**
  - Visual left-to-right animated flow canvas: **Sources → Sync Engine → DuckDB Warehouse → Specialist Agents → Orchestrator → Comms → Recipients**.
  - Clicking any node opens an inline Inspector & Editor (edit API/MCP/schedule/thresholds, inspect last error, or click **Sync Now / Run Node** right there).
- **Stage 5 · Global System Health Scanner & Broken-Things Banner (Shell-Wide)**
  - Unified `GET /api/desk/control/health` evaluating every required API key, MCP server, data source freshness, warehouse check, and agent heartbeat.
  - Always-visible compact **Health Pill** in the shell (`Healthy` / `N broken · Fix`) so nothing silently fails.
- **Stage 6 · Multi-Agent OS: Specialists → Orchestrator → Comms + Daily Closed Loop (`#agent-os`)**
  - Explicit **6 Specialist Agents** (`Meta Ads`, `Google Ads`, `Store & Profit`, `Retention & CRM`, `Creative Studio`, `Simulator Oracle`), **1 Orchestrator Agent**, and **1 Comms Agent**.
  - Editable per-agent prompt/mandate, autonomy level, schedule, model tier, and budget guardrails right in the UI.
  - Role-routed **Comms Briefs** (Founder, Meta Media Buyer, Google Media Buyer, Creative & Ops) with strict conciseness.
  - Full **Daily Closed Loop** UI & engine: *Yesterday's Crisp Points → Yesterday's Agent Actions → Today's Orchestrated Proposals (enriched with Simulator predicted ROAS/Profit delta + 1-click Approve/Edit/Simulate) → EOD Recap & Feedback capture*.

### Phase II — App-Wide Declutter, Navigation & Economic Focus (Stages 7–12)

- **Stage 7 · Smart Date Fallback & Zero-Dead-End Dashboards**
  - Eliminate `₹0` landing screens when warehouse data lags wall-clock today across `#brand-overview`, `#today`, and `#manager`; display latest synced period context + 1-click Sync Live / Jump to Latest Day.
- **Stage 8 · Navigation Rationalization (74 Screens → 5 Focused Hubs)**
  - Re-architect the sidebar into 5 crystal-clear primary pillars: **1. Command** (Overall Brand, Agent Command, Today's Decisions), **2. Growth Channels** (Meta, Google, Retention, Creative), **3. Intelligence** (Simulator & Vector DNA, Profit & Unit Economics), **4. Control Plane** (Flows, APIs, MCPs, Sync), **5. Workspace** (Brand Brain, People, Settings). Move low-frequency diagnostic/legacy views into a collapsible *Lab & Archive* drawer while preserving 100% URL compatibility.
- **Stage 9 · Actions Queue Economic Pricing & Contrast Overhaul (`#actions`)**
  - Guarantee every queued ticket shows an explicit `₹/mo` impact (falling back to Simulator estimate when rule-only) and upgrade donut/chart color differentiation so zero slices look identical.
- **Stage 10 · Unified Campaign & Brand Structure Explorer**
  - Interactive visual hierarchy tree (**Brand → Funnel Stage (TOF/MOF/BOF) → Campaign → Ad Set → Creative Format → Ad**) showing spend share, ROAS, profit bar, and health dot at every level with instant drill-down and pause/scale controls.
- **Stage 11 · Executive "Morning Coffee" 60-Second Mode (`#brand-overview`)**
  - Redesign Brand Overview top fold as a crisp 3-column executive card: **What Worked Yesterday**, **What Leaked Money**, **Top 3 Moves Today** — each with 1-click action or Simulator preview.
- **Stage 12 · Progressive Disclosure & Noise Elimination Audit**
  - Retire or merge redundant legacy screens (`approvals` → `actions`, `setup` + `data` + `sources` → `control-center` tabs, `learn` + `lessons` + `memory` → `brandbrain` Intelligence tab) behind seamless route redirects.

### Phase III — Deep Agent Autonomy, Simulator Feedback & Live Connectors (Stages 13–18)

- **Stage 13 · Live Simulator-in-the-Loop Scoring for Every Agent Proposal**
  - Wire `core/sim/live_forecast.py` and `core/sim/proposed_sim.py` directly into Orchestrator scoring so every budget scale, pause, or new-campaign proposal carries a real 30d/90d Simulator predicted ROAS, profit range (`p20–p80`), and fatigue half-life before Comms ever sends it.
- **Stage 14 · Two-Way Comms Delivery & Natural-Language Reply Execution**
  - Connect Comms Agent to live Slack, WhatsApp, Email (SMTP/Resend), and Webhook channels editable in UI; parse natural-language replies (`"YES 1 3, hold 2 until Friday"`) straight back into the decision ledger & agent memory.
- **Stage 15 · Real-Time EOD Feedback Calibration Loop**
  - Automated EOD job compares yesterday's Simulator predictions & executed actions against actual next-day warehouse truth, computing prediction MAE and updating each specialist agent's confidence weights & memory.
- **Stage 16 · Direct In-App OAuth & Token Refresh Flows (Zero Manual Copy-Paste)**
  - One-click Connect buttons for Meta Marketing API, Google Ads API, Shopify Admin API, and GA4 with automatic token expiry countdowns and proactive renewal alerts in the Health Pill.
- **Stage 17 · Live MCP Tool Playground & Custom Workflow Node Editor**
  - Inside `#control-center`, let users inspect every tool exposed by a connected MCP server, run a test call with live JSON preview, and bind any MCP tool to a specific Specialist Agent.
- **Stage 18 · Agent Guardrails & Visual Budget Safety Circuit-Breaker**
  - Visual slider/matrix editor for max daily spend delta, ROAS kill floor, max auto-actions/day, dry-run vs live publish switch (editable directly in UI with audit trail & password/confirmation gate — no `tuning.yaml` hand-editing).

### Phase IV — Creative Intelligence, Multi-Channel Unification & Forecasting Depth (Stages 19–24)

- **Stage 19 · Visual Creative Gallery Wall with Embedded Vector Thumbnails**
  - Lazy-loaded local thumbnail cache for creatives so hovering or expanding nodes in the Vector Space or Format Matrix shows the actual ad image/video frame cleanly without bloating the base `/space` API payload.
- **Stage 20 · Video Hook & Frame-Level Vector Similarity**
  - Extend `vector_store.py` with first-3-second video hook extraction (hook rate, hold rate, visual opening style) so video ads cluster by hook pattern + retention curve alongside static creatives.
- **Stage 21 · Cross-Channel Simulator (Meta + Google + Retention Blended MER)**
  - Expand Simulator from Meta-only to blended multi-channel budget allocation: drag a slider shifting ₹50k/mo between Meta Prospecting, Google Brand/PMax, and Retention flows and see predicted blended MER & contribution profit.
- **Stage 22 · Creative Fatigue Early-Warning Radar**
  - Automated daily detector flagging winning ads entering their predicted taper inflection 5–7 days *before* ROAS drops below break-even, automatically triggering Creative Studio Specialist to draft 3 replacement concepts.
- **Stage 23 · 1-Click "Winner Clone & Remix" Pipeline**
  - From any winning cluster or Quadrant "Hidden Gem" node, click **Clone DNA → Creative Studio** to generate on-brand static/video briefs inheriting the exact winning format, angle, and audience blueprint, then push straight into Upload Simulator for pre-launch scoring.
- **Stage 24 · Cohort LTV & Repeat-Purchase Profit Overlay**
  - Overlay 30/60/90-day customer LTV from store orders onto Acquisition ROAS so campaigns acquiring high-repeat cohorts aren't prematurely killed by Day-1 ROAS rules.

### Phase V — Speed, Craft, Multi-Brand Scale & Zero-Friction Operations (Stages 25–30)

- **Stage 25 · Sub-50ms Instant Navigation & Stale-While-Revalidate Client Cache**
  - Prefetch adjacent hub APIs on sidebar hover, use IndexedDB/memory SWR cache with instant paint + background refresh, and keep every primary screen interaction under 50ms perceived latency.
- **Stage 26 · Inline Editable Configuration Everywhere (No YAML Files Ever)**
  - Replace every remaining `workspace.yaml`, `connections.yaml`, `tuning.yaml`, `approvals.yaml`, and `founder.yaml` hand-edit instruction with validated inline form drawers + automatic versioned `.bak` rollback history.
- **Stage 27 · Agency Multi-Brand Command Matrix**
  - Single portfolio view across all client brands (`brand-a`, `brand-b`, `brand-c`, etc.) showing per-brand profit health, broken connectors, pending P0 Orchestrator actions, and 1-click brand switching.
- **Stage 28 · Interactive Guided Onboarding & Live Brand Setup Wizard**
  - 3-minute zero-CLI wizard for a brand-new client: paste store URL + connect Meta/Google/Store keys → auto-syncs first 90 days → builds Brand Brain + Creative Vector Space → runs first Orchestrator + Comms brief automatically.
- **Stage 29 · Immutable Audit Trail, Undo Time-Machine & Replay**
  - Every agent execution, `.env` change, MCP edit, and Orchestrator decision logged with before/after diff and 1-click **Rollback / Undo** for reversible config & campaign actions.
- **Stage 30 · Automated Nightly E2E Visual, Performance & Brand-Isolation Gate**
  - CI/local release gate enforcing 0 console errors at 1440px & 390px (light & dark), p95 API < 100ms, bundle integrity (0 unbundled files), 0 brand leakage, and Simulator backtest accuracy regression checks before any build/release.

---

## 4. Wave 1 Implementation Contract (Executing Now)

In this release cycle, we implement **Stages 1–7 & 9 end-to-end**:
1. **Simulator Personality & Brand/Format Structure (`core/console/ui/screens/simulator_v2.js`, `simulator_v2.css`, `core/sim/vector_store.py`)**
2. **Zero-CLI Control Plane Backend & UI (`core/console/control_plane_routes.py`, `core/console/ui/screens/control_center.js`, `control_center.css`)** — `.env`/API Vault + MCP Server CRUD + Editable Signal Flow + Live Sync + Global Health Scanner
3. **Multi-Agent OS Backend & UI (`core/orchestrator/agent_os.py`, `core/console/agents_os_routes.py`, `core/console/ui/screens/agent_os.js`, `agent_os.css`)** — 6 Specialist Agents + Orchestrator + Role-Routed Comms Agent + Closed Daily Loop with Simulator Feedback
4. **App-Wide Shell Polish (`core/console/ui/lib.js`, `app.css`, `index.html`, `actions.js`)** — Persistent Health Pill, cleaner prioritized navigation with `Agent Command` & `Control Plane` front-and-center, smart stale-date guidance, and `#actions` contrast/pricing polish.
5. **Comprehensive Automated Tests (`core/test/test_control_plane_and_agents_os.py`) & Live Browser Verification**.
