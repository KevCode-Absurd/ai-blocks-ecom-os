# PRD: Autonomous Launch Intelligence & Full Inline Editability (v6)

**Product**: AI Blocks Media Buyer (`meta-media-buyer-agent`)  
**Scope**: Strictly Autonomous Launch Studio (`#launch` — `core/console/launch_studio.py`, `core/console/launch.py`, `core/console/ui/screens/launch.js`, `core/console/ui/screens/launch.css`, and Launch tests). No other screens are modified.

---

## 1. Problem Statement

Real-world media buying tests on Autonomous Launch (`#launch`) surfaced six structural gaps between how an experienced D2C media buyer thinks and how the Launch builder currently behaves:

1. **Mismatched aspect ratios forced into Carousel**: Dropping 1 vertical Story creative (`9:16`) + 1 Feed creative (`4:5` or `1:1`) incorrectly defaulted to `Carousel (2 cards)` even when the creative analyzer noted the ratios were mismatched. Furthermore, dropping a mixed batch (e.g., 5 `9:16` Stories + 5 `1:1`/`4:5` Feed images) could not automatically split into **5 Story/Reels individual ads** + **1 five-card Feed Carousel**.
2. **Funnel Stage ↔ Audience contradiction (`TOF` + `Retargeting`)**: Gemini's post-adset stage override (`ai_out["stage"]`) or a creative scan hint could emit a `TOF` campaign with `Retargeting` ad sets and broad `25–65` prospecting demographics.
3. **Sale / Event intelligence missing & wrongly routed to "Add to Existing Campaign"**: Time-bound promotional creatives (e.g., Black Friday / BFCM, Flash Sale, Festive Countdown) did not automatically pull the active sale name/context from live running campaigns, website offers, and `brand_brain/05_offers_and_calendar.md`, nor enforce `launch_mode = "new_campaign"` (dedicated sale ads must never be mixed into evergreen campaigns).
4. **No Campaign Schedule (Start Date / End Date / Auto-Off)**: Buyers launching time-bound sale ads (e.g., BFCM ending after Cyber Monday) had no inline way to set a start date and an automatic turn-off end date.
5. **Incomplete inline editability & missing Value Rules lever**: The Launch proposal screen allowed editing only 4 campaign fields and 4 ad-set fields, showed static non-reactive KPI tiles, lacked a **Value Rules** lever (attach/toggle brand Value Rule Sets), lacked inline **Placements** checkboxes, **Exclusions**, **ABO budget**, **Optimize-for**, **CTA**, and **Visual Archetype** editing, and tucked **Headlines** into the bottom of Primary Copy rather than giving Headlines their own dedicated editable section.
6. **Multi-brand Playbook isolation assurance**: Every brand's playbooks, copy repositories, website contexts, sale signals, and launch drafts must remain strictly isolated under `clients/<brand>/` with zero cross-brand leakage.

---

## 2. Deterministic Intelligence Rules

### 2.1 Creative Aspect-Ratio & Placement-Split Intelligence (`organize_creatives` + `autonomous_plan`)

Every uploaded or Drive-imported creative is classified deterministically by measured aspect ratio:
- **`stories_reels`**: `aspect == "9:16"` → targets `REELS_STORIES_POS` (`instagram:reels`, `instagram:story`, `facebook:facebook_reels`, `facebook:story`), excluding brand losing placements.
- **`feeds`**: `aspect in ("1:1", "4:5", "16:9")` → targets `FEED_POS` (`instagram:stream`, `facebook:feed`, `instagram:explore`, `instagram:explore_home`, `instagram:profile_feed`, `facebook:profile_feed`, `facebook:marketplace`, `facebook:video_feeds`), excluding brand losing placements.

**Hard Format & Ad Set Consolidation Matrix (deterministic guard always overrides contradictory LLM output)**:

| Uploaded Creative Mix | Default Format (`recommended_format`) | Default Ad Set & Ad Architecture (Single Consolidated Ad Set) |
|---|---|---|
| 1 creative | `individual` | **1 Ad Set** (e.g. `Broad - Stories & Reels 9:16` or `Broad - Feeds & Explore`) |
| Mixed `9:16` + Feed where feed count is 1 (e.g., **1 Story + 1 Feed**) | `individual` (**never** `carousel`) | **1 Consolidated Ad Set** (`Broad - Stories, Reels & Feeds`, `TOF · Broad`, all safe Story/Reels + Feed placements enabled on the ad set level) containing **both Individual Ads** (`9:16` Story ad + `4:5`/`1:1` Feed ad, each tagged with its placement family — zero learning fragmentation!). Optional 1-click toggle to split into 2 placement ad sets if desired. |
| Mixed `9:16` + Feed where feed count ≥ 2 with carousel/sequence cues OR same-ratio feed images ≥ 3 (e.g., **5 Stories + 5 Feed**) | `split` (**Mixed Formats in 1 Ad Set**) | **1 Consolidated Ad Set** (`Broad - Stories, Reels & Feeds`, `TOF · Broad`) containing **`N` Individual Story/Reels (`9:16`) Ads** + **1 `M`-card Feed Carousel Ad** (up to 10 cards, locked card order) together in the same ad set. Optional 1-click toggle to split into 2 placement ad sets. |
| Mixed `9:16` + Feed where feed count ≥ 2 without carousel cues | `individual` (with 1-click option to switch to `split`) | **1 Consolidated Ad Set** (`Broad - Stories, Reels & Feeds`) containing all Individual Ads, with "Combine Feed ads into Carousel" available for the Feed images only |
| Pure Feed (`1:1` or `4:5`, `n ≥ 2`) | `carousel` when carousel cues / file sequence / `n ≥ 3` same-ratio images, else `individual` | **1 Ad Set** (`Broad - Feeds & Explore`) |
| Pure `9:16` Stories/Reels (`n ≥ 2`) | `individual` | **1 Ad Set** (`Broad - Stories & Reels 9:16`) with Individual Ads |

**Invariants**:
- `carousel` is **never** auto-selected when a batch mixes `9:16` with `4:5`/`1:1`.
- **Single Ad Set by Default**: Mixed ratios stay consolidated in **1 Broad Ad Set** (`TOF`) with combined safe placements differentiated at the ad-set placement checklist, preventing learning-phase fragmentation and audience self-competition. Buyers can toggle **`Split into 2 Placement Ad Sets`** with 1 click anytime if they want hard placement-level budget separation.

---

### 2.2 Funnel Stage ↔ Audience Consistency

- `TOF` (Top of Funnel / Prospecting) **never** defaults to `retargeting`. When stage is `TOF`, audience defaults to the brand's best prospecting preset (`broad` or `lookalike`, defaulting to `broad`) with past-buyer exclusions attached.
- `BOF` (Bottom of Funnel) defaults to `retargeting` (falling back to `broad` only if the brand has no retargeting audiences).
- `MOF` defaults to `lookalike` or `broad`.
- **Single Reconciliation Point**: If Gemini returns a refined `stage`, stage and ad-set audience presets (`preset`, `include`, `exclusions`, ad-set name) are reconciled **before** returning the draft — never leaving a `TOF` campaign with `retargeting` ad sets.
- **UI Consistency**: Changing Campaign Stage in the inline editor automatically offers/applies aligned audience presets on ad sets, and flags any manual `TOF` + `Retargeting` mismatch with an inline warning chip.

---

### 2.3 Active Sale / Event Detection, Mandatory New Campaign & Schedule

`_detect_active_sale_context(root, note, scans, site, running_campaigns)` inspects four brand-local sources (never cross-brand):
1. **Buyer's spoken/typed brief** (`note`)
2. **Creative scan signals & filenames** (`offer_visible`, `hook`, `visual_summary`, `product`, original filename — e.g., `Countdown`, `BFCM`, `Black Friday`, `Cyber Monday`, `Flash Sale`, `Festive`, `Diwali`, `End of Season`)
3. **Live running Meta campaigns** (`running_campaigns` names from Playbook #11 — e.g., active `BFCM` or seasonal sale campaigns currently running in the ad account)
4. **Live website context & Brand Brain calendar** (`playbooks/website_context.json` offers/banners + `brand_brain/05_offers_and_calendar.md`)

**Enforced Sale Rules**:
- **Auto-pull Sale Name & Context**: Injects the detected sale event (e.g., `Black Friday Sale` / `BFCM`) into campaign naming, copy generation prompt, and rationale badge (`Active sale detected: Black Friday Sale · from running campaigns & creative`).
- **Playbook #11 Sale Override (`new_campaign` enforced)**: Whenever a sale/promotional creative is detected — unless the buyer explicitly writes `"add to existing campaign"` — `placement_recommendation.mode` is forced to `"new_campaign"` with a clear explanation that dedicated sale creatives must not be diluted inside evergreen campaigns and need independent budget & end-date shutoff.
- **Campaign Schedule (Start Date & End Date / Auto-Off)**:
  - `draft.campaign.schedule`: `{start_date, start_time, end_date, end_time, auto_pause_on_end}`.
  - For detected sale campaigns, suggests an end date when inferable (e.g., Cyber Monday for Black Friday/BFCM, or calendar end date, otherwise prompts the buyer to pick an end date).
  - Validated in `launch.check()` (`end_date` must not precede `start_date`; warns if a sale campaign has no end date).
  - On live creation (`launch.create()` → `_run_live_one()`), when `end_date` and `auto_pause_on_end` are enabled and Meta returns the created `campaign_id`, automatically schedules a brand-scoped `pause` action via `core.console.scheduler.add_job()` at `YYYY-MM-DDTHH:MM:00` so the sale turns off automatically. In dry-run/draft mode, the planned auto-pause schedule is displayed in the preview without mutating Meta.

---

### 2.4 Value Rules Integration in Launch

- `autonomous_plan()` reads the brand's Value Rules proposals (`outputs/value_rules/proposals.json`) and previously attached rule set IDs (`outputs/value_rules/actions.jsonl`) via `value_rules_routes`.
- Returns `value_rules_context`: available proposals summary, known `rule_set_ids`, and whether Value Rules are recommended for this brand.
- Draft carries `draft.campaign.value_rules = {enabled: bool, mode: "off" | "attach_id" | "remind_after_launch", rule_set_id: str, note: str}` and optional per-adset override.
- Buyers can toggle Value Rules directly inside the Autonomous Launch proposal, select a known `rule_set_id` or enter a Meta Rule Set ID, or jump straight to `#value-rules` to view the brand's setup sheet.

---

### 2.5 100% Inline-Editable Autonomous Proposal UI (`launch.js` + `launch.css`)

Every parameter displayed on the proposal screen is directly editable in place without leaving the proposal view, and every summary KPI tile reacts live to edits:

1. **Campaign Card**:
   - **Live KPI Strip**: Budget & Structure (`₹X/day · CBO/ABO`), Funnel & Audience (`TOF · Broad 25–65`), Placements summary, Schedule (`Starts Today · Auto-off Mon 01 Dec` or `Always on`), Value Rules (`Off` / `Rule Set #...` / `Apply after launch`), Optimize For (`ROAS first` / `POAS` / `GP/order`), Visual Archetype, and 30d Baseline ROAS.
   - **Inline Campaign Editor** (always 1-click accessible via "Edit campaign" or clicking KPI tiles): Campaign Name (with live full brand-convention preview), Stage (`TOF`/`MOF`/`BOF`), Daily Budget, Budget Structure (`CBO`/`ABO`), Optimize For (`ROAS`/`POAS`/`GP per order`), Visual Archetype label, Launch Mode (`New Campaign` vs `Add to Existing`), Conversion Goal (`VALUE` vs `OFFSITE_CONVERSIONS`), **Schedule Bar** (`Start Date`, `End Date`, `End Time`, `Auto-pause at end date` toggle + quick chips), and **Value Rules Bar**.
2. **Ad Set Cards**:
   - Inline Edit panel exposes: **Ad Set Name**, **Audience Preset** (`Broad`/`Lookalike`/`Retargeting`), **Custom Audiences** multi-select (for Lookalike/Retargeting), **Gender**, **Age Min / Max**, **ABO Daily Budget** (when ABO), **Interactive Placements Checkboxes** (with 1-click `Stories & Reels 9:16`, `Feeds & Explore`, `All Safe` presets), **Past-Buyer Exclusions Checkboxes**, and **Value Rules** override.
   - Per-Ad inline editing: **Ad Name**, **CTA dropdown**, **Destination URL + site page selector**, and **Ad Set assignment**.
   - **Combine into Carousel** is enabled ONLY when ≥2 bound ads share compatible non-`9:16` feed aspect ratios.
3. **Dedicated Separate Headlines Card** (alongside Primary Copy Card):
   - Primary Copy Card: toggleable, inline-editable primary text variants + sample-copy regenerator + RAG winners & flops disclosures.
   - **Dedicated Headlines & Descriptions Card**: standalone collapsible card with per-headline checkbox, inline text input, live `<= 40` char counter badge, remove button, `+ Add headline` button, and editable Descriptions row (`<= 30` chars). In `split` mode, Carousel per-card headlines live inside the Feed Carousel deck while Individual Story/Reels ads use the dedicated Headlines card.

---

## 3. Multi-Brand Isolation Guarantee

- Playbooks (`core/console/playbooks.py`) store all generated `.md` playbooks, `ad_copy_repo.json`, `website_context.json`, and `site_catalog.json` strictly inside `clients/<brand>/playbooks/` and key in-memory caches on `str(root.resolve())`.
- Sale detection, Value Rules lookups, Launch defaults, uploads, drafts, and scheduled auto-pause actions all resolve strictly against the active brand's `root` directory.

---

## 4. Verification Plan

1. **Automated Unit Tests (`core/test/test_launch_intelligence.py`)**:
   - `1 Story (9:16) + 1 Feed (4:5)` → `recommended_format == "individual"` (even if mocked LLM returns `"carousel"`), builds 2 placement-routed ad sets (`REELS_STORIES_POS` vs `FEED_POS`) with strict `adset_indexes`.
   - `5 Stories (9:16) + 5 Feed (1:1)` → `recommended_format == "split"`, builds 2 ad sets: 5 individual Story/Reels ads in Ad Set 1 + 1 five-card Feed Carousel in Ad Set 2.
   - Active sale / BFCM detected from running campaigns / website / creative filename → pulls sale event name, forces `launch_mode == "new_campaign"`, suggests schedule end date.
   - `TOF` stage never defaults to `retargeting` (even when LLM returns `stage: "TOF"` after a `retargeting` scan hint).
   - Schedule validation in `launch.check()` + auto-pause job creation on `launch.create()` when `end_date` + `auto_pause_on_end` are set.
   - Value Rules context loaded from brand's `outputs/value_rules/proposals.json`.
   - Brand isolation test: Brand A's playbooks and sale context never leak into Brand B.
2. **Regression & Contract Suite**: `test_desk_launch.py`, `test_phase0_contracts.py` (including Brand Wall check), and `node --check` on `launch.js`.
3. **Desktop Build & Live Browser Verification**: Rebuild `AI Blocks Media Buyer.exe`, deploy to `%LOCALAPPDATA%\AIBlocks\AIBlocks-MediaBuyer`, and verify `#launch` end-to-end in the live running app.
