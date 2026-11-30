# PRD v5 — Two-Way Playbook Engine, Existing-vs-New Campaign Intelligence & Creative Strategy Studio

**Repository**: `meta-media-buyer-agent` (`main`)
**Builds on**: [PRD-playbook-launch-v4.md](./PRD-playbook-launch-v4.md)
**Date**: 30 Nov 2026

---

## 1. Core Vision: A Two-Way Autonomous Media-Buying Street

A brand's accumulated ad history, live economics, and creative performance should power **both** directions automatically:

1. **Forward Street (Creative → Launch)**:
   - Media buyer drops creative(s) or a Drive link + optional spoken/typed context (including `%` budget directives like *"start with 5% of daily spend"*).
   - Engine consults all **11 brand-tuned Living Playbooks** (automatically created at client onboarding and kept fresh weekly or on demand).
   - Engine decides **Existing Running Campaign vs New Campaign**, **ABO vs CBO**, **Audiences & Demographics**, **Placements**, **Enhancements**, and **Archetype-matched Ad Copy** (modeling winners, avoiding past flops).
2. **Reverse Street (1–2 Yr Data + Playbooks → What Creatives to Build Next → Designer Brief → Drop-In Publish)**:
   - Deep **Gemini 2-Year Creative Analysis** scores every visual element, format, demographic, and psychographic pattern to identify what actually drives ROAS and Gross Profit per Order.
   - **Creative Studio** (inside **`#plan` — Plan next**) reverse-engineers **5 ready-to-test Creative Campaigns** specifying category/product or general focus, format, aspect ratio, customer avatar (demographics + psychographics), winning visual elements to include/avoid, and a bare-bones script.
   - 1-click **`Build Designer Brief`** produces a clean, shareable brief (Copy / Download Markdown / Print) for the creative designer.
   - When the finished creative comes back, the media buyer drags it **directly onto that specific test campaign card** — all context (category, avatar, script, ABO/CBO, Existing-vs-New campaign, demographics, placements, objective) flows straight into **`#launch`** ready for 1-click publish.

---

## 2. Playbook #11 & Enhancements Impact Proof

### 2.1 New Playbook: `launch_placement` (**Existing vs New Campaign**)
Computed dynamically per brand from the last 24 months of `main.meta_daily_insights`:
- **Spend & Starvation Rate**: Compares ads added to existing campaigns (`ad_start > campaign_start + 7d`) vs launched in new campaigns (`ad_start <= campaign_start + 7d`) — measuring `%` getting meaningful spend (`≥ ₹3,000`), `%` starved (`< ₹1,000`), median spend, and blended ROAS.
- **Pre-7d vs Post-14d Campaign Uplift**: For every injection event (`ad_start > campaign_start + 14d`, pre & post spend ≥ ₹5,000), measures:
  - How often overall campaign ROAS improved post-addition (avg Pre ROAS vs Post ROAS)
  - How often campaign daily spend scaled up and **sustained** ROAS (`≥ 95%` of pre-ROAS)
- **Active Running Campaigns Table**: Lists currently spending 7-day campaigns with daily spend and ROAS so Autonomous Launch can propose the exact target campaign when adding into an existing campaign makes sense.

### 2.2 Enhancements Help-vs-Hurt Proof (`enhancements` Playbook)
Queries `raw.meta_creatives.advantage_plus_creative_on` joined with `main.meta_daily_insights` to show exact brand-level **Enhancements OFF vs ON** ROAS, spend, and purchases (plus top enhancement bundles that hurt performance), alongside the 22 locked `OPT_OUT` toggles.

### 2.3 Auto-Onboarding & Weekly Auto-Refresh
- `core/console/sync_desk.py` triggers a non-blocking playbook refresh after any full/onboarding sync if playbooks do not yet exist or are older than `auto_refresh_days` (default `7` days), keeping every brand's 11 Playbooks fresh automatically while preserving custom owner edits.

### 2.4 Percentage Budget Overrides & Existing-Campaign Selection in `#launch`
- `_parse_buyer_directives` parses `%` budget phrases (e.g., `"budget of 5%"`, `"start with 5%"`, `"10% of daily spend"`) against the brand's 30-day average daily spend.
- `autonomous_plan` evaluates Playbook #11 + live 7d campaigns and emits `placement_recommendation` (`mode: "new_campaign" | "existing_campaign"`, `target_campaign_id`, `target_campaign_name`, `reason`, `running_campaigns`), with a clean toggle in the Proposal Tree.

---

## 3. Creative Studio: 2-Year Gemini Analysis, 5 Test Campaigns & Designer Briefs

New backend module: **`core/console/creative_studio.py`**
Storage (per brand, gitignored):
- `clients/<brand>/playbooks/creative_analysis.json` — 24-month statistical element ROAS lift matrix + Gemini-synthesized visual drivers, customer avatars & psychographics.
- `clients/<brand>/outputs/creative_studio/campaigns.json` — Persistent 5 Test Campaigns + generated Designer Briefs + lifecycle status (`planned` → `brief_sent` → `creative_ready` → `launched`).

### Routes
- `GET  /api/desk/studio/state` — Returns latest 2-year creative analysis summary, element ROAS lifts, saved 5 test campaigns, and freshness timestamp.
- `POST /api/desk/studio/analyze` — Runs 24-month warehouse element ROAS lift computation + 1 compact Gemini synthesis call (`gemini-flash-latest` / `gemini-2.5-pro` fallback), updates `creative_analysis.json`, and refreshes `creative_archetypes.md` & `learnings.md`.
- `POST /api/desk/studio/generate` — Generates **5 distinct, data-backed Creative Test Campaigns** using all 11 Playbooks + `creative_analysis.json` + category margins + sales calendar + optional buyer focus note.
- `POST /api/desk/studio/brief` — Builds/returns the structured **Creative Designer Brief** (Markdown + sections) for a specific test campaign and marks status `brief_sent`.
- `POST /api/desk/studio/attach` — Accepts uploaded creative filename(s) or a Drive URL dropped directly onto a specific test campaign card, attaches full campaign context, runs `launch_studio.autonomous_plan(...)`, marks status `creative_ready`, and returns the complete ready-to-publish proposal for `#launch`.

---

## 4. UI/UX & Performance Contracts
- **`#playbooks`**: Displays all **11 Living Playbooks** + searchable Ad Copy Repo with crisp table formatting, hover states, and 0px mobile overflow.
- **`#plan` ("Plan next")**: Clean top segmented switcher:
  1. **Creative Studio (Next Creatives & Briefs)** — Default view with 2-Year Gemini Creative Insights strip (`Analyze 2yr Creatives` button), **`Generate 5 Test Campaigns`** CTA, 5 rich campaign cards showing Avatar (Demographics + Psychographics), Winning Elements, Bare-Bones Script, Existing-vs-New Launch Tag, **`Build Designer Brief`** drawer/modal (Copy / Download `.md`), and an inline **Drop Finished Creative(s) Here → Launch** dropzone per card.
  2. **Account Patterns & Queue** — Existing What/Where/Who/How evidence cards, blueprints, and production queue preserved cleanly.
- **`#launch`**: Proposal Tree displays **`Launch Mode: New Campaign vs Add to Existing Campaign`** selector backed by Playbook #11, plus `%` budget directive support.
- **Speed & Hygiene**: Zero client brand names in `core/` or `agents/`; all JS files IIFE-wrapped, `node --check` clean, bundled cleanly via `core/console/bundle.py`; all unit/contract tests passing; verified in desktop dark/light & mobile `390px`.
