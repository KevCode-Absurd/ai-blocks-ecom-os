# Handoff to Claude — AI Blocks Media Buyer (30 Nov 2026)

**Canonical Repository**: `https://github.com/KevCode-Absurd/meta-media-buyer-agent` (branch: `main`, merged from `neon/ui-ux-redesign`)
**Mirror / Dev Fork**: `https://github.com/KevCode-Absurd/meta-media-buyer-agent-neon` (`neon/ui-ux-redesign`)
**Installed Windows Desktop App**: `C:\Users\kevin\AppData\Local\AIBlocks\AIBlocks-MediaBuyer\AI Blocks Media Buyer.exe`
**Verified Brand**: Gehna (`clients/gehna`, gitignored — `act_577226564072364`, INR, `POAS_EXACT`, `mode: publish`)

---

## 1. Executive Summary of What Changed & Merged

All UI/UX redesign work, speed/token optimizations, desktop packaging fixes, live multi-source sync fixes, **Speak-to-Launch Studio**, deeper **Plan next**, and live **Stock-Ticker + Meta-style Refresh Bar** have been merged cleanly into `meta-media-buyer-agent` (`main`) so there is ONE unified codebase.

### Execution & Model Architecture (Owner's Explicit Directives)
- **Full write access granted**: `clients/gehna/outputs/act/mode.json` is set to `{"mode": "publish"}`.
- **Meta MCP reads & writes use the owner's Claude subscription (NOT Anthropic API)**:
  - `core/act/mcp_runner.py` (`child_env()`) explicitly strips `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, and `CLAUDE_CODE_OAUTH_TOKEN` before spawning `claude -p`, so every Meta MCP read/write runs on the owner's local Claude subscription and loads `claude.ai` Meta MCP tools.
- **Creative image/video scanning & copy ideation use `GEMINI_API_KEY`**:
  - `core/console/launch_studio.py` calls Gemini Flash REST API directly (`gemini-flash-latest` → `gemini-3-flash-preview` → `gemini-3.1-flash-lite` → `gemini-2.5-flash-lite`, zero heavy SDK needed inside PyInstaller) with SHA-256 hash caching (`outputs/launch/scan_cache.json`). Note: `gemini-2.5-flash` and `gemini-2.0-flash` return 404 on this key.

---

## 2. Key Bugs Diagnosed & Fixed

1. **Packaged Desktop `.exe` Launch / Signals / Impact / Versions Crash**:
   - *Cause*: `core/desktop/build.py` bundled `app/core/` without `app/agents/`, causing `FileNotFoundError` for `agents/d2c-meta-media-buyer/launch_defaults.yaml` (`"Could not read the launch defaults"`), `pause_rules.py`, `signal_check.py`, and `agent.yaml`.
   - *Fix*: Added `stage_agents()` in `core/desktop/build.py` and bundled `agents/` cleanly alongside `core/` (0 client/secret files). Verified `launch.defaults`, `sync_desk.status`, `plan_next.board`, and `signals.signals` directly inside the built `.exe`.
2. **Gehna Data Freshness (`2026-11-28` → `2026-11-29` complete + `2026-11-30` live)**:
   - *Cause*: Morning sync ran in `"reload only"` mode; `clients/gehna/.env` had empty `METABASE_USERNAME`/`METABASE_PASSWORD` while parent `.env` used `METABASE_USER`.
   - *Fix*: Added `METABASE_USER` alias in `core/connect/metabase.py`, populated Gehna's local `.env` (gitignored), ran full Meta MCP pull (`9/9` calls via Claude CLI in `40.9 s`), Metabase pull through `2026-11-29`, COGS (`3,290` SKUs), warehouse rebuild (`17,327` rows), and live `2026-11-30` snapshot (`12.7 s`).
3. **Calendar Hover/Selection Contrast Bug**:
   - *Cause*: `.dp-d:hover:not(:disabled)` had higher CSS specificity than `.dp-d.edge`, overwriting white background with dark gray while keeping black text (`color: var(--bg)`).
   - *Fix*: Scoped hover rule to `.dp-d:hover:not(:disabled):not(.edge)` and added crisp `.dp-d.edge:hover` contrast in `core/console/ui/app.css`.
4. **Brand Logo Monochrome Filter**:
   - *Fix*: Removed `filter: grayscale(1) brightness(.68) contrast(2.85)` on `.head--today .mk-av img` so the brand's actual colorful logo renders vividly.
5. **Pack Version Log Spam**:
   - *Fix*: Deduplicated `[pack] <brand> pins version ...` warning per `(brand, version)` in `core/pack/versions.py`.

---

## 3. New Modules, Routes & UI Capabilities

| Area | Files | Endpoints / Behavior |
|---|---|---|
| **Global Sync & Meta-Style Top Bar** | `core/console/sync_desk.py`, `core/console/ui/lib.js`, `core/console/ui/app.css` | `GET /api/desk/sync/status` (nocache), `POST /api/desk/sync/all`. Top bar displays live scrolling stock-ticker of last 10 events (pauses on hover, pulses live during sync), Meta-style `Updated today at HH:MM` badge, and `Refresh` button (click = fast ~10s Today live Meta MCP + Metabase refresh; right-click = menu for Today live vs Full sync). |
| **Today-First Overview & Startup Splash** | `core/console/ui/index.html`, `core/console/ui/screens/today.js`, `core/console/ui/app.css` | Animated AI Blocks 4-block splash fades smoothly on boot. When `Today` is picked, `Today so far` renders at the top and auto-refreshes live Meta MCP + Metabase numbers on startup if older than 5 min. `Goal` bar tucked cleanly below KPI tiles. |
| **Living Brand Playbooks (`#playbooks`, v5)** | `core/console/playbooks.py`, `core/console/sync_desk.py`, `core/console/ui/screens/playbooks.js`, `playbooks.css`, `docs/PRD-two-way-playbooks-creative-studio-v5.md` | **11 living, editable playbooks** auto-created on client onboarding and auto-refreshed weekly (`sync_desk.py` → `playbooks.refresh_if_due`): `ad_copy`, `creative_archetypes`, `creative_formats`, `campaign_structure`, **`launch_placement` (Existing vs New Campaign — 24m starvation & pre-7d/post-14d ROAS uplift)**, `audiences`, `demographics`, `placements`, **`enhancements` (empirical ON vs OFF ROAS proof + 22 locked `OPT_OUT` toggles)**, `learnings`, `live_context`. |
| **Two-Way Creative Studio (`#plan`, v5)** | `core/console/creative_studio.py`, `core/console/ui/screens/plan.js`, `plan.css` | `GET /api/desk/studio/state`, `POST /api/desk/studio/analyze` (24-month element ROAS lift + Gemini synthesis of boosters, killers & customer avatars), `POST /api/desk/studio/generate` (reverse-engineers **5 ready-to-test Creative Campaigns** with demographics, psychographics, winning elements & bare-bones script), `POST /api/desk/studio/brief` (1-click agency Designer Brief drawer with Copy / Download `.md`), `POST /api/desk/studio/attach` (closed-loop drop-in of finished creative/Drive link straight into `#launch` Proposal Tree). |
| **Autonomous Zero-Friction Launch (`#launch`, v5)** | `core/console/launch_studio.py`, `core/console/launch.py`, `core/console/ui/screens/launch.js`, `launch.css`, `manager.js` | `POST /api/desk/launch/autonomous`, `POST /api/desk/launch/transcribe` (Gemini Flash multimodal audio transcription), `GET /api/desk/launch/history`. Single-drop/Drive-link hero + **Speak mic button** + `%` budget directive (`"start with 5% budget"`) + 3 objectives (`ROAS first`, `Profit margin`, `Gross profit / order`) → Gemini Vision visual-archetype scan + all 11 Playbooks + **Playbook #11 Existing vs New Campaign selector** + archetype-matched RAG → 1-click `Save as Meta Draft` or `Publish live to Meta`. |
| **Meta Enhancements Locked OFF** | `agents/d2c-meta-media-buyer/launch_defaults.yaml`, `core/console/launch.py` | 22 Advantage+ Creative enhancements & auto-translations (`text_translation`, `standard_enhancements`, `advantage_plus_creative`, `text_optimizations`, `enhance_cta`, `music`, `image_touchups`, `video_auto_crop`, etc.) explicitly opted out in `degrees_of_freedom_spec` on every created ad. |
| **Deeper `Plan next` Board** | `core/console/plan_next.py`, `core/console/ui/screens/plan.js`, `plan.css` | Added 3 data-backed **Ready-to-Launch Campaign Blueprints** (`blueprints`) with 1-click `Load in Launch →` pre-fill (`sessionStorage["aib-launch-blueprint"]`) + **Creative Production Queue** (`production_queue`). |
| **UI/UX & Speed Polish** | `docs/UI-UX-IMPROVEMENTS-NEON.md`, `core/console/explain.py`, `serve.py`, `lib.js`, `kit.css` | 3-tier collapsible sidebar, mobile 5-tab bottom bar + `More` drawer (`0px` overflow at `390px`), `Spent in range` default in Ads Manager, client-side `INFLIGHT` dedupe + 25 s `READ_CACHE`, `-22.8%` AI explain prompt tokens. |

---

## 4. Strict Contracts & Invariants (Keep Passing!)

1. **`core/test/test_phase0_contracts.py`**: NEVER put any client brand name anywhere in `core/` or `agents/` (tests aside).
2. **`core/test/test_desk_guide.py`**: Every `[[anchor]]`, `more: "..."`, or `/guide#...` in `core/console/ui/**/*.js` MUST exist in `core/console/guide.md`.
3. **`core/test/test_desk_speed.py`**: Every JS file in `index.html` must be IIFE-wrapped, pass `node --check`, and bundle cleanly with `core/console/bundle.py`.
4. **`core/test/test_channels_blended.py`**: `"mix"` must appear immediately after `"profit"` in `lib.js` `ORDER`.
5. **`core/act/mcp_runner.py`**: Keep `NOT_FOR_CHILD` stripping `ANTHROPIC_API_KEY` and `CLAUDE_CODE_OAUTH_TOKEN` so headless Claude uses the owner's Claude subscription + Meta connector.
6. **`core/console/serve.py` query params**: NEVER use `?k=` in any GET endpoint query string — `serve.py` reserves `?k=` for share-link authentication tokens and returns HTTP 403 otherwise (use `?limit=` instead).

---

## 5. Suggested Next Priorities for Claude + Antigravity Collaboration

1. **Sync `ai-building-blocks-meta-v2` Catalogue Stock & Incremental Media Pull**: If the owner wants the `Stock` screen's `"Hide sold-out products"` (`catalog_stock.py`, `meta_catalog.py`, `meta_structure.py`) from `claude/buyer-v2` brought into `meta-media-buyer-agent`, port those cleanly onto `main`.
2. **Real-World E2E Test of Drive Import + Live Meta Draft Creation**: Test pasting a real Gehna Google Drive folder link into Launch Studio → Gemini Vision scan → 9:16 vs 4:5 split → `Save as Draft` via Claude + Meta MCP → verify in Ads Manager that all 22 Advantage+ creative enhancements are OFF.
3. **Autonomous Launch Guardrail Runner**: Wire the persisted `outputs/act/autonomy.json` (`autonomous_guardrailed`, `max_daily_budget`) into `core/alwayson/` when the owner is ready to enable autonomous blueprint launches under daily spend & ROAS caps.
4. **Native Meta-Style Brand Switcher & Columns Preset in Ads Manager**: Add saved column presets (like `Columns: Gehna - Final`) and inline ad thumbnail hover previews matching the Ads Manager screenshots.
