# PRD: Live Sync, Speak-to-Launch Studio, Deep Plan Next & Stock-Ticker Activity (v3)

**Product**: AI Blocks Media Buyer (Neon Console & Windows Desktop App)
**Owner / Brand Verified On**: Gehna (`act_577226564072364`, INR, POAS_EXACT)
**Execution Model**:
- **Meta reads & writes**: User's **Claude subscription** (`claude -p` headless CLI with `ANTHROPIC_API_KEY` stripped so Claude Pro/Max OAuth + `claude.ai` Meta MCP connector run natively — zero Anthropic API billing).
- **Creative image/video scanning & copy ideation**: **`GEMINI_API_KEY`** (`gemini-2.5-flash` / `gemini-2.0-flash`, compact structured JSON prompts, cached by file hash for speed & minimal token spend).
- **Full write access**: Console & desktop app support `read` / `draft` / `publish` modes (`mode: publish` enabled for Gehna), with explicit **Save as Meta Draft** vs **Publish live to Meta** controls and a forward-compatible **Autonomy Level** guardrail (`draft_only`, `human_review_publish`, `autonomous_guardrailed`).

---

## 1. Root-Cause Diagnosis (Fixed First)

| Issue | Root Cause | Fix |
|---|---|---|
| **Launch screen shows `"Could not read the launch defaults"` in installed desktop `.exe`** (plus broken Impact/Sim, Signals, and Learn/Versions in `.exe`) | `core/desktop/build.py` bundled `app/core/` into the PyInstaller package but omitted `app/agents/`. `core/act/launch_defaults.py` threw `FileNotFoundError` looking for `app/agents/d2c-meta-media-buyer/launch_defaults.yaml`. | Stage `agents/` (filtered for clean non-secret files, ~1.5 MB) into `app/agents/` in `core/desktop/build.py` and verify in `build.check()`. Also sync `launch.py`, `mcp_runner.py`, and `meta_mcp.py` from `v2` so `/api/desk/launch/status` and live Meta media uploads work end-to-end. |
| **Gehna data stopped at `2026-11-28`** (missing 29 Nov & live 30 Nov) | The 30 Nov morning sync ran in `"reload only"` mode (structure only) without pulling Meta daily insights via Claude MCP, Metabase orders for 29 Nov, or COGS. | Build a unified **Refresh All Data** pipeline (`POST /api/desk/sync/all` + `GET /api/desk/sync/status`) that runs Meta MCP pull (via Claude subscription) → Metabase daily pull → COGS Google Sheet & metal index → DuckDB rebuild → cache invalidation, and run it live on Gehna. |

---

## 2. Core Features & UX Specification

### 2.1 Global 1-Click Refresh All Data & Per-Source Freshness (T1)
- **Header & Overview control**: A compact **Refresh** button in the top bar (and Data screen) with a live per-source freshness pill/popover showing:
  - **Meta**: latest complete day + today live status
  - **Store (Metabase)**: latest order date
  - **COGS (Sheet)**: latest refresh date & gold-rate status
- **Backend (`POST /api/desk/sync/all`, `GET /api/desk/sync/status`)**:
  - Runs asynchronously in a background thread under a single-flight lock (never blocks UI reads).
  - Step 1: Pull Meta missing days (`meta_mcp.plan` → `mcp_runner` via Claude CLI subscription → `meta_mcp.ingest`) + live today snapshot.
  - Step 2: Pull Store orders from Metabase (`metabase.fetch`) + daily metal cost index + COGS Google Sheet (`sync.fetch_costs`).
  - Step 3: Load landing files + rebuild DuckDB warehouse (`dlt_sources.load` + `models.build`) + invalidate server `GET` caches.
  - Emits every step to the activity log / stock-ticker bar so the user sees live progress (`Syncing Meta… → Pulling Metabase orders… → Updating COGS… → Rebuilding warehouse… → Done`).

### 2.2 "Speak a Campaign into Existence" Launch Studio & Ads Manager CTA (T2, T3, T4)
- **Entry points**:
  1. Dedicated **Launch** screen (`#launch`) redesigned as a fast, visual-first **Studio + Classic 4-Step Builder** (zero dead clicks, zero text walls).
  2. Prominent **`+ Create campaign`** primary CTA button right in **Ads Manager** (`manager.js`) top bar that opens Launch Studio immediately.
- **Step 1 — Speak, Drop Creatives, or Import from Google Drive**:
  - **Voice + Natural Prompt bar**: Click **Speak** (Web Speech API `SpeechRecognition` / `webkitSpeechRecognition`) or type a 1-line brief (*"Launch a festive diamond ring video campaign targeting women 25-54 in Mumbai & Delhi, exclude weak placements"*).
  - **Multi-Creative Dropzone**: Drag & drop 1 or many images/videos (`.jpg`, `.png`, `.webp`, `.mp4`, `.mov`).
  - **Google Drive Link Importer (`POST /api/desk/launch/drive_import`)**:
    - Paste any Google Drive **folder URL** or **file URL** (or Google Doc URL for copy).
    - Downloads all media files into `clients/<brand>/outputs/launch/uploads/` using the connected `gdrive` CLI (authenticated Google OAuth) with automatic public-link HTTP fallback if needed.
    - Displays a clean visual **Creative Picker Grid** of all downloaded assets with checkboxes, thumbnails, file sizes, and detected aspect ratios so the user picks exactly which creatives to include in the campaign.
  - **Ad Copy Bank / Google Doc Box**: Paste ad copies (or paste a Google Doc link to fetch its text) into a collapsible **Copy bank** box.
- **Step 2 — Instant Creative Scan (Gemini Vision) & Aspect-Ratio Placement Routing (`POST /api/desk/launch/scan`)**:
  - Each uploaded/selected creative is inspected locally for exact dimensions & aspect ratio (`9:16` vertical, `4:5` portrait, `1:1` square, `16:9` landscape) and scanned via **`GEMINI_API_KEY`** (Gemini Flash, cached by SHA-256 hash so re-scans cost 0 tokens and <10 ms).
  - Returns crisp structured tags: `product`, `angle`, `hook`, `shot_type`, `talent`, `aspect_ratio`, `placement_family` (`reels_stories` for `9:16`, `feeds` for `1:1`/`4:5`), `recommended_stage` (`TOF`/`MOF`/`BOF`), and `recommended_audience` (`broad`/`retargeting`/`lookalike`).
  - **Smart Aspect-Ratio Routing**:
    - `9:16` assets automatically bind to **Reels & Stories** placements (`instagram:reels`, `instagram:story`, `facebook:facebook_reels`, `facebook:story`).
    - `1:1` and `4:5` assets automatically bind to **Feed & Explore** placements (`instagram:stream`, `facebook:feed`, `instagram:explore`, `instagram:profile_feed`, `facebook:profile_feed`).
    - When a user drops multiple creatives of mixed ratios, Launch Studio groups/maps them cleanly and flags any missing format (e.g., *"9:16 detected — optional 1:1/4:5 feed crop recommended"*) with a 1-click auto-crop helper (when `Pillow`/`ffmpeg` is available) or placement lock so vertical videos never bleed into awkward feed crops.
- **Step 3 — Auto-Build Campaign Plan & Copy Variants (`POST /api/desk/launch/ideate`)**:
  - Cross-references: (a) the user's spoken/typed prompt, (b) Gemini's creative scan tags, (c) pasted Copy Bank / Google Doc, and (d) Gehna's historical winning patterns from DuckDB (winning copy hooks, ROAS by audience/placement/age/gender, median winning launch budget, brand naming template `BL - {stage} - {name} - {dd/mm}`).
  - Generates **3–5 tailored Primary Text, Headline, and Description variants** matched to the creative + past winners, which the user can toggle, edit, or regenerate inline.
  - Pre-fills the entire campaign structure:
    - Campaign name (following brand convention), Objective (`OUTCOME_SALES`), CBO/ABO, data-backed daily budget.
    - Ad sets & audiences per creative fit (e.g., Broad women 25–65 excluding past buyers, or Retargeting / Lookalike when creative fits BOF/MOF).
    - **Restricted Placements**: auto-disables underperforming placements (Audience Network, Messenger, Right Column, Search, In-stream, Reels overlay, plus any brand-losing placement).
    - **Meta Advantage+ Creative Enhancements & Auto-Translation: LOCKED OFF** (`degrees_of_freedom_spec` opts out of all 22+ Meta creative mutations: `text_translation`, `text_optimizations`, `enhance_cta`, `image_touchups`, `image_uncrop`, `image_brightness_and_contrast`, `music`, `3d_animation`, `inline_comment`, `add_text_overlay`, `adapt_to_placement`, `video_auto_crop`, `standard_enhancements`, etc.). Shown clearly as a verified badge in Review.
- **Step 4 — Human Review, Draft vs Publish Live, & Autonomy Guardrails (`POST /api/desk/launch/create`, `POST /api/desk/launch/publish`)**:
  - Clean Review dashboard with inline editable levers (budget, audiences, placements, copy variants) + live visual ad preview (Feed `1:1`/`4:5` & Reels `9:16` tabs).
  - Explicit **Action Mode** selector:
    - **Save as Meta Draft (Paused)** *(default safe choice)* — uploads media + creates campaign, ad sets, creatives, and ads via Claude CLI + Meta MCP in Draft/Paused state.
    - **Publish Live to Meta** — creates everything via Claude CLI + Meta MCP, verifies IDs, and then activates (`ads_activate_entity` with `publish_as_active: true`) after an explicit human confirmation modal showing exact daily spend & objects.
  - **Autonomy Level Setting** (`draft_only` | `human_review` | `autonomous_guardrailed`): persisted in `clients/<brand>/outputs/act/autonomy.json` with configurable daily launch spend cap and pause guardrails so the platform is architected for future autonomous launches while honoring human review today.

### 2.3 Deeper, Actionable `Plan next` Board (T5)
- Keep the monochrome, non-verbose visual polish while making `Plan next` genuinely actionable:
  1. **Ready-to-Launch Campaign Blueprints** (3 concrete, data-backed cards at the top of `Plan next`):
     - e.g., *Scale Winning Format & Audience*, *High-ROAS Retargeting Refresh*, *Creative Angle / Placement Test*.
     - Each blueprint shows: target audience, locked placements, suggested daily budget, creative spec (`9:16` / `4:5`), estimated ₹/wk upside, and a **1-click `Load in Launch →`** button that pre-populates Launch Studio immediately!
  2. **Creative Production Queue**: A compact visual table/card specifying exact shoot/edit deliverables (Format, Aspect Ratio, Hook, Angle, Shot Type, Monthly Qty needed based on fatigue velocity).
  3. **Enriched Who / Where / What / How**: Highlight rupee impact (`+₹X/wk` or `save ₹X/wk`) on winning/losing bars + crisp action chips.

### 2.4 Live Stock-Ticker Style Activity Bar (T6)
- Upgrade the top `.tape` element into a sleek, monochrome **Stock-Ticker Activity Log**:
  - Streams the latest 10 events from `/api/log?limit=10` (sync pulls, Claude MCP calls, Meta reads/writes, Launch uploads, lever changes, budget shifts) as a smooth horizontal marquee ticker separated by crisp dots (`·`).
  - **Interactive**: pauses smoothly on hover/focus; clicking any ticker item opens `#log` filtered/scrolled to the activity history.
  - **Live Pulse**: displays a subtle pulsing `--violet` / `--ok` indicator dot whenever a sync, Claude MCP action, or Launch build is actively running, and switches to calm static status when idle.
  - Respects `prefers-reduced-motion` and the user's `motion: reduced` preference (falls back to crisp single-line latest-event cycling without scrolling).

---

## 3. Engineering Tickets

| Ticket | Scope | Primary Files | Acceptance Criteria |
|---|---|---|---|
| **T0** | Fix Desktop `.exe` bundling (`agents/`) & sync `v2` launch/MCP modules | `core/desktop/build.py`, `core/console/launch.py`, `core/act/mcp_runner.py`, `core/connect/meta_mcp.py`, `core/act/launch_defaults.py`, `agents/d2c-meta-media-buyer/launch_defaults.yaml` | `AI Blocks Media Buyer.exe` loads Launch, Signals, Impact, Learn with 0 `FileNotFoundError`; `/api/desk/launch/status` returns 200; `ANTHROPIC_API_KEY` stripped in `mcp_runner.child_env()`; `mode: publish` set for Gehna. |
| **T1** | Unified Multi-Source Sync + Global Refresh Button + Live Gehna Sync | `core/console/sync_desk.py`, `core/console/desk_routes.py`, `core/console/ui/lib.js`, `core/console/ui/app.css`, `core/console/ui/screens/today.js` | `POST /api/desk/sync/all` + `GET /api/desk/sync/status` syncs Meta (via Claude MCP), Metabase orders, COGS & DuckDB; Gehna warehouse updated past `2026-11-28` (29 Nov + live 30 Nov check); Refresh button + per-source freshness pill works in UI. |
| **T2** | Launch Studio Backend: Drive Import, Gemini Scan, Aspect-Ratio Routing, Copy Bank Ideation, Publish Live & Autonomy | `core/console/launch_studio.py`, `core/console/launch.py`, `core/act/mcp_runner.py`, `core/console/desk_routes.py` | Endpoints: `POST /api/desk/launch/drive_import`, `POST /api/desk/launch/scan`, `POST /api/desk/launch/ideate`, `POST /api/desk/launch/publish`, `GET/POST /api/desk/launch/autonomy`. All Meta enhancements locked OFF in `degrees_of_freedom_spec`. |
| **T3** | Launch Studio UI + Ads Manager `+ Create campaign` CTA | `core/console/ui/screens/launch.js`, `core/console/ui/screens/launch.css`, `core/console/ui/screens/manager.js`, `core/console/guide.md` | Voice speak + prompt bar, multi-creative dropzone, Google Drive link modal/importer with visual picker, Gemini scan badges, 9:16 vs 1:1/4:5 routing, Copy Bank + variant toggles, Meta Enhancements OFF lock badge, Draft vs Publish Live toggle + confirmation modal, Autonomy pill. Ads Manager has `+ Create campaign`. |
| **T4** | Deeper `Plan next` Board with 1-Click Launch Blueprints & Creative Queue | `core/console/plan_next.py`, `core/console/ui/screens/plan.js`, `core/console/ui/screens/plan.css` | 3 Ready-to-Launch Campaign Blueprints with 1-click `Load in Launch →` handoff (via `sessionStorage` / launch prefill), Creative Production Queue table, rupee-impact badges. |
| **T5** | Live Stock-Ticker Activity Bar | `core/console/ui/lib.js`, `core/console/ui/app.css` | Top `.tape` smoothly streams last 10 events, pauses on hover, shows live pulse when Claude/Sync/Launch runs, respects reduced-motion. |
| **T6** | Tests, Speed Audit, Live Browser QA, Git Push & Reinstalled Desktop `.exe` | `core/test/test_launch_studio.py`, `core/test/test_desktop.py`, `dist/AIBlocks-MediaBuyer-*.zip` | All `pytest core/test` pass 100%, `node --check` + `bundle.py` clean, Desktop/Mobile live browser QA pass, speed budgets maintained, pushed to private repo, rebuilt & reinstalled `.exe` verified on Gehna. |
