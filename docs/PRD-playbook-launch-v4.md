# PRD: Playbook-Driven Zero-Friction Autonomous Launch (v4)

**Product**: AI Blocks Media Buyer (`meta-media-buyer-agent`)
**Core Philosophy**: Take 95% of media-buying configuration OFF the human's shoulders. Playbooks do the thinking at the backend; Launch is a single calm dropzone + 1-click review & publish.

---

## 1. The Paradigm Shift

| Before (v3) | Now (v4 — Playbook-Driven Autonomous Launch) |
|---|---|
| Media buyer sees a 4-step form with dozens of knobs (Objective, CBO/ABO, Budgets, Audiences, Ages, Placements, Copy Bank, Variants) | **Launch (`#launch`)**: Clean single action — **Drop creative(s) or paste a Google Drive link**, pick optional copy count (default `5 primary · 5 headlines`) & priority (`ROAS` or `Profit margin`), click **Create Campaign**. |
| Ad copies generated from ad-hoc pasted text or generic prompts | **Living Brand Playbooks (`#playbooks`)**: Dedicated editable backend intelligence layer built from (1) linked Google Doc ad copies, (2) last 60d + all-time winning warehouse ad copies, (3) real performance insights across formats/placements/audiences/budgets, and (4) live website promo/trust facts. |
| No structured learning loop on launches | **Launch History vs Baseline**: Every launch is logged with its pre-launch baseline ROAS and tracked against actual post-launch ROAS / spend / purchases to recursively improve playbooks. |

---

## 2. Architecture

### 2.1 Living Playbooks & Ad Copy RAG Engine (`core/console/playbooks.py`)
Stored per brand under `clients/<brand>/playbooks/` (gitignored):
- `config.json`: `{ad_copy_doc_url, website_url, auto_refresh_days: 7, last_refreshed_at, primary_metric: "roas" | "poas"}`
- `ad_copy_doc.md`: Local cached export of the brand's master Google Doc (e.g., `Ad Copies Gehna - 2`) fetched via `gdrive readonly export` (or public export fallback).
- `ad_copy_repo.json`: Scraped repository of all top-performing & last-60-day active ad copies from `main.meta_creatives` joined with `main.meta_daily_insights` (real ROAS, POAS, spend, purchases, format, video length, active flag).
- `website_context.json`: Live website offers, active sale banners (e.g., Black Friday picks), trust badges (BIS Hallmarked, 7-day returns, lifetime exchange), and product categories.
- **6 Editable Living Playbooks** (Markdown files editable in UI + auto-refreshed weekly or on 1-click **Refresh Playbooks**):
  1. `ad_copy.md` — **Ad Copy & Structure Playbook** (synthesized via **Claude subscription** from `ad_copy_doc.md` + top-ROAS running ads + copy length/offer insights: exact brand voice, hook structures, formatting, emojis/trust bullets, active sale framing, do/don't rules).
  2. `creative_formats.md` — **Creative Formats & Grouping Playbook** (Video vs Static vs Carousel vs Catalogue performance, 9:16 vs 4:5 vs 1:1 strategies, how to cluster multiple dropped creatives for maximum ROAS or Profit Margin).
  3. `placements.md` — **Placements & Enhancements Playbook** (winning vs excluded placements per format/aspect ratio; all 22 Meta Advantage+ creative enhancements & auto-translations locked OFF).
  4. `audiences.md` — **Audiences & Demographics Playbook** (Broad vs Retargeting vs Lookalike vs Interest performance, gender/age sweet spots, buyer exclusions, TOF/MOF/BOF routing).
  5. `budgets_structure.md` — **Budgets & Campaign Structure Playbook** (CBO vs ABO, median surviving launch budget, scale step cap, ads per ad set, naming template).
  6. `live_context.md` — **Live Promos & Active Account Context** (current active campaigns in last 60 days + live website promos/discounts so BFCM/festive ads automatically reflect active offers).

- **Similarity Search (RAG) Retriever (`retrieve_similar_copies(root, query, fmt, k=6)`)**:
  - Pure-Python TF-IDF / cosine similarity over `ad_copy_repo.json` + chunked sections of `ad_copy_doc.md`, boosted by real ROAS & format match.
  - Feeds the exact closest winning historical ad copies & doc examples directly into copy generation so generated ads match the brand's real winning voice — never generic AI fluff.

### 2.2 Autonomous Launch Engine (`core/console/launch_studio.py`)
- **`POST /api/desk/launch/autonomous`** (`role="owner"`):
  - Inputs: `{uploads?: [...], drive_url?: "...", n_primary?: 5, n_headlines?: 5, optimize_for?: "roas"|"poas", note?: ""}`
  - Backend pipeline (runs cleanly with live progress):
    1. If `drive_url` given → imports creatives via `gdrive readonly ls` + `gdrive readonly download` (and shows permission prompt message if Drive access is needed).
    2. **Gemini Vision (`GEMINI_API_KEY`)** analyzes every creative (image or video visual/audio/transcript, product, category, angle, hook, aspect ratio, promo/seasonal cues like BFCM).
    3. **Playbook & RAG Lookup**: Loads all 6 brand playbooks + runs `retrieve_similar_copies()` for each creative's detected product/angle/format + checks `live_context.md` (website promos & active 60d sale framing).
    4. **Autonomous Campaign Architect**:
       - Determines optimal campaign structure (`CBO` vs `ABO`), daily budget (ROAS-first or POAS/profit-margin weighted), funnel stage, and brand-convention campaign name.
       - Organizes single or multiple dropped creatives into optimal ad sets (grouping by aspect ratio `9:16` Reels/Stories vs `1:1`/`4:5` Feeds and format strategy — Video vs Static vs Carousel).
       - Sets exact audiences, gender, age ranges, exclusions, restricted manual placements, and locks all 22 Meta creative enhancements OFF.
       - Generates exact `n_primary` primary texts + `n_headlines` headlines + descriptions grounded in `ad_copy.md` + RAG examples + active website promos (using **Claude subscription** or **Gemini Flash**).
       - Returns the complete **Campaign Blueprint Tree** (with plain-English `why` citations pointing to the exact playbook rule for every choice) ready for 1-click **Save as Draft** or **Publish Live to Meta**, plus inline **Edit** overrides.
- **`GET /api/desk/launch/history`**:
  - Lists previous launches from `outputs/launch/launches.jsonl` enriched with live post-launch warehouse metrics (spend, purchases, ROAS) compared against the account's pre-launch 30-day baseline ROAS (`delta_vs_baseline`).

### 2.3 Ultra-Simple Frontend UX
1. **Launch (`#launch`)** — Calm, 2-mode screen:
   - **Mode A (Default Home)**:
     - Clean **"Launch your next campaign"** hero card: Drop creative(s) OR paste a Google Drive folder/file link + compact pill controls (`5 primary texts · 5 headlines`, `Goal: ROAS | Profit`) + primary **`Create campaign`** button.
     - Below: **Previous Launches vs Baseline ROAS** table (campaign name, status, spend, ROAS vs baseline delta, quick `"Open"` / `"Re-run"`).
     - Subtle link in header: **`Playbooks →`** (jumps to `#playbooks`) & `"Manual builder"` fallback toggle.
   - **Mode B (Autonomous Proposal Review)**:
     - Clean **Collapsible Campaign Tree** (no giant walls of form inputs!):
       - Campaign header card (Name, CBO/ABO, Budget, Goal, `Meta enhancements OFF` badge, inline **`Edit`** button).
       - Expandable Ad Set cards (Audience, Gender/Age, Exclusions, Restricted Placements, Playbook rationale, inline **`Edit`** button).
       - Expandable Ad cards inside each ad set (Creative thumbnail, detected Gemini tags, toggleable/editable Primary Texts & Headlines, RAG inspiration pill).
       - Sticky clean Action Footer: **`Save as Meta Draft`** | **`Publish Live to Meta`** (via Claude subscription + Meta MCP, with confirmation modal).
2. **Playbooks (`#playbooks`)** — Dedicated section in sidebar (`Daily desk` / `Weekly review`):
   - Top bar: Ad Copy Google Doc link (`Ad Copies Gehna - 2` connected + editable URL), Website URL (`gehnaindia.com`), Auto-refresh cadence (`Weekly`), and 1-click **`Refresh all playbooks`** button.
   - 6 clean Playbook cards/tabs (`Ad Copy`, `Creative Formats`, `Placements`, `Audiences & Demographics`, `Budgets & Structure`, `Live Promos & Site`) + **Ad Copy Repository** tab (searchable list of scraped top-ROAS running ads + Google Doc chunks).
   - Every Playbook has a clean **`Edit`** mode (saves straight to `clients/<brand>/playbooks/<name>.md`) so the owner/media buyer can refine any rule anytime.

---

## 3. Tickets

| Ticket | Owner | Files | Deliverable |
|---|---|---|---|
| **T1** | Backend — Playbooks & RAG | `core/console/playbooks.py`, `core/console/desk_routes.py` | Ad Copy Doc exporter (`gdrive readonly export`), 60d+all-time warehouse copy scraper, live website offer scraper, 6 living playbooks generator (with Claude subscription synthesis for `ad_copy.md`), TF-IDF similarity search RAG, GET/POST/PUT routes, auto-weekly staleness check. |
| **T2** | Backend — Autonomous Launch & History | `core/console/launch_studio.py`, `core/console/launch.py` | Fix `gdrive readonly` commands, add `POST /api/desk/launch/autonomous` (Gemini vision + RAG + all 6 playbooks -> complete campaign tree with rationale), add `GET /api/desk/launch/history` (launches vs pre-launch baseline ROAS). |
| **T3** | Frontend — Playbooks Screen | `core/console/ui/screens/playbooks.js`, `playbooks.css`, `index.html`, `lib.js`, `guide.md` | New `#playbooks` screen: source config (Ad Copy Doc + Website URL), 1-click Refresh Playbooks, 6 editable Playbook tabs, searchable Ad Copy Repository. |
| **T4** | Frontend — Ultra-Simple Launch UI | `core/console/ui/screens/launch.js`, `launch.css` | Simplified Launch home (Dropzone / Drive link + variants count + ROAS/Profit toggle + `Create campaign` + Previous Launches vs Baseline) → Autonomous Proposal Collapsible Tree with inline `Edit` + 1-click `Save as Draft` / `Publish Live` + optional `"Advanced editor"` switch. |
| **T5** | Real Data Build, Tests, QA & Desktop Release | `core/test/test_playbooks.py`, `clients/gehna/playbooks/*`, Desktop `.exe` | Generate REAL Gehna playbooks (including Claude-synthesized `ad_copy.md` from `Ad Copies Gehna - 2`), pass all pytest suites, stress-test autonomous launch + live browser QA, push to `meta-media-buyer-agent` (`main`), rebuild & reinstall Windows `.exe`. |
