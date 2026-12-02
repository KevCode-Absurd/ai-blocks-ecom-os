# PRD-06: Overall Brand Hub, Google Ads Media Buying Desk & Cross-Platform Creative Studio

## 1. Strategic Objective
Elevate `ai-blocks-ecom-os` from a Meta-first media buying cockpit into a true multi-channel D2C operating system where **Overall Brand Truth**, **Meta Ads**, **Google Ads**, **Creative Studio**, **SEO / AEO / GEO**, and **Landing Pages / CRO** share one canonical revenue truth gate, one Living Brand Brain, and one closed-loop execution bus.

### Grounding Playbooks & Reference Architecture
Synthesized from `ecomos-sources/12-GAD-google-ads` (`Google Ads for Ecommerce: The Complete Architecture & Operations Manual (2026 Edition)`, `_README-GAD.md`), `ecomos-sources/06-MEA-measurement` (`_README-MEA.md`), and the existing `core/connect/ad_channels.py`, `core/connect/ga4_ingest.py`, and `core/engine/blended.py` modules:
- **Four-Layer Retail Stack**: Hybrid **Standard Shopping** (precision SKU bid control) + **Performance Max** (multi-surface discovery, feed-only vs full-asset modes, strict brand exclusions) + **Demand Gen** (feed-powered mid-funnel YouTube/Discover) + **Brand / Non-Brand Search**.
- **Strict Brand vs Non-Brand Separation**: Prevent PMax and broad non-brand search from cannibalizing branded queries and inflating apparent ROAS (where brand often takes ~11% of spend and claims ~34% of conversions).
- **4-Tier Intent Keyword Taxonomy**:
  1. `tier1_transactional` (`[product] buy`, `online`, specific SKU/material/occasion) -> exact PDP routing.
  2. `tier2_comparison` (`vs`, `review`, `best`, `alternatives`) -> comparison copy & advertorial/comparison LPs.
  3. `tier3_problem_aware` (symptoms, gift/use-case/occasion queries) -> education/category routing + tighter negatives.
  4. `tier4_competitor` (rival brand terms) -> budget-capped isolated testing.
- **Objection & Research Mining**: Extract search terms containing `vs`, `review`, `problem`, `does it`, `safe`, `worth it`, `fake`, `real`, `original`, `return` and feed them straight into Creative Desk (`#creative-google`), SEO Content (`#seo-content`), Landing Page CRO (`#lp-cro`), and Brand Brain (`06_learnings.md`).
- **Merchant Center 70-Char Product Title Architecture**: Front-load matching commercial attributes within the first 70 characters (`Product Type -> Material -> Colour -> Fit/Size -> Key Feature -> Brand`), targeting 60-150 characters with vertical presets (`general`, `jewelry_accessories`, `fashion_apparel`, `electronics`, `seasonal`).
- **Margin-Backed Bidding & August 2026 Guardrails**: Derive Break-Even ROAS from real store gross margin (`founder_ledger` / `orders_daily`), set cold-start tROAS 10-15% below actual/breakeven room to avoid signal starvation, flag August 2026 budget-limited tROAS drift, and surface the **5-Gate Retail Scaling Readiness Checklist** (Feed Health, Conversion Tracking/Enhanced Conversions, Brand vs Non-Brand Separation, Creative Velocity, Bid Strategy Maturity).

---

## 2. Hard Truth & Attribution Contracts

### 2.1 Zero-Confounding Number Policy (Unconnected State Integrity)
- **Strict Honesty Guarantee**: When a brand has NO Google Ads API credentials, NO `main.channel_spend` Google rows, and NO `inputs/google_ads/*.csv`, all Google Ads spend/ROAS/click/conversion KPIs MUST remain `null` (rendered as `"—"`), with `status: "not_connected"`. Never synthesize, estimate, or copy Meta or Store numbers into Google Ads KPIs.
- **GA4 Partial Bridge State (`status: "ga4_only"`)**: When a brand has real Google Analytics 4 tables (`ga4.traffic_daily`, `ga4.landing_pages`, `ga4.funnel_daily`, `ga4.geo_daily`) but no linked Google Ads account, keep Google Ads paid KPIs honest at `"—"` while surfacing verified GA4 Google Search / organic / sitewide conversion and top landing page telemetry inside a clearly labeled **GA4 Bridge** panel.
- **Full Interactivity When Unconnected**: Even before connecting Google Ads, every brand retains full interactive access to:
  1. Connect Google Ads API / Customer ID modal & multi-report CSV importer (`Campaigns`, `Search Terms`, `Keywords`, `RSA Ads/Assets`, `Merchant Feed`).
  2. GA4 read-only pull helper & funnel bridge guide.
  3. Brand-Brain Pre-Launch Keyword & Negative Keyword Blueprint generator (clearly labeled `brand_brain_blueprint`).
  4. Past-Headlines & Bidding Analyzer + Merchant Feed Title Optimizer + Google RSA/PMax Ad Copy Studio.

### 2.2 Revenue Scope Rule (Platform Default + Overall Toggle)
- **Overall Brand Hub (`#brand-overview`)**: Canonical owner of overall Store Revenue (`orders_daily` / `founder` ledger with `numbers_engine` live overlay), Blended Ad Spend (`Meta + Google + other`), Blended MER (`Store Revenue / Total Ad Spend`), Blended POAS (`Store Gross Profit / Total Ad Spend`), Profit After All Ads, Unclaimed Revenue, and Cross-Desk Pulse.
- **Channel Desks Default to Platform Revenue (`revenue_mode="platform"`)**:
  - **Meta Ads Overview (`#today`)** defaults to Meta-attributed revenue, Meta ROAS, Meta POAS, and Meta Profit After Ads, with a clean segmented toggle (`Meta attributed` | `Overall store`) so operators can inspect Overall Store revenue / Blended MER in place without confusing platform credit with total business revenue.
  - **Google Ads Overview (`#google-overview`)** defaults to Google Ads `conversion_value`, Google ROAS, and Google margin-adjusted Profit/POAS, with the exact same toggle (`Google attributed` | `Overall store`) to view Overall Store revenue alongside Google performance.

### 2.3 Brand Wall & Copy Hygiene
- Zero real client brand names, domains, or SKUs anywhere in `core/`, `agents/`, `docs/`, or tracked tests.
- Zero Unicode em dashes (`\u2014`) in any generated keywords, negatives, headlines, descriptions, feed titles, or Brand Brain entries.
- Strict Google Ads character enforcement: RSA Headlines `<= 30`, Long Headlines `<= 90`, Descriptions `<= 90`, Display Paths `<= 15`, Sitelink Titles `<= 25`, Sitelink Descriptions `<= 35`, Callouts `<= 25`, Merchant Feed Titles `<= 150`.

---

## 3. Navigation & Screen Architecture (6-Area OS)

Sidebar order (`core/console/ui/lib.js` & `kit.js` `DEFAULT_OPEN`):
1. **Top Un-grouped Hub (`Overall Brand`)**:
   - `brand-overview` (`Overall Brand` — default executive hub, cross-channel & full-OS launchpad)
   - `brandbrain` (`Brand Brain`)
   - `coherence` (`Coherence`)
   - `founder` (`Business Ledger` — shown when `founder_mode: true`)
   - `mix` (`Channels mix`)
   - `chat` (`Atlas Copilot`)
2. **`Meta Ads`**: `today` (`Meta Overview`), `manager` (`Ads Manager`), `actions`, `analysis`, `plan`, `launch`, `playbooks`
3. **`Google Ads`**: `google-overview` (`Google Overview`), `google-keywords` (`Keywords & Negatives`), `google-audit` (`Feed & Bidding`)
4. **`Creative desk`**: `creative-static` (`Static Ads Studio`), `creative-video` (`Video Ads Pipeline`), `creative-google` (`Google Ad Copy`), `creative-influencers` (`Influencers`)
5. **`SEO & AEO`**: `seo-geo`, `seo-audit`, `seo-content`
6. **`Landing & CRO`**: `lp-builder`, `lp-cro`, `lp-speed`
7. **`Weekly review`** (collapsible) & **`Setup & data`** (collapsible)

---

## 4. Technical Design Across Backend & UI

### 4.1 Overall Brand Hub (`core/engine/brand_overview.py`, `core/console/brand_overview_routes.py`)
- Endpoint: `GET /api/desk/brand/overview?from=...&to=...`
- Reuses `core.console.api.today(root, frm, to)` for store & Meta canonical truth (zero divergence with `numbers_engine`).
- Aggregates `main.channel_spend` by channel (`google_ads`, `tiktok`, `snap`, `pinterest`, `affiliate`, `influencer`, `other_paid`) over the selected date range.
- Aggregates `ga4.traffic_daily` & `ga4.funnel_daily` when present.
- Returns normalized KPIs, daily series (`store_revenue`, `meta_spend`, `google_spend`, `other_spend`, `total_spend`, `blended_mer`), channel matrix rows, `founder` snapshot when enabled, and desk readiness cards.

### 4.2 Google Ads Media Buying Desk (`core/engine/google_ads_desk.py`, `core/console/google_ads_routes.py`)
- Raw data storage inside client folder: `inputs/google_ads/{campaigns,search_terms,keywords,ads_assets,feed}.csv` + `inputs/channel_spend_google_ads.csv`.
- Outputs inside client folder: `outputs/google_ads_desk/{state.json,keyword_blueprint.json,negative_keywords.json,headline_audit.json,title_optimizations.json}`.
- Routes under `/api/desk/google/*`:
  - `GET /api/desk/google/state`, `GET /api/desk/google/overview`, `POST /api/desk/google/connect`, `POST /api/desk/google/import_csv`, `POST /api/desk/google/sync`
  - `GET /api/desk/google/keywords`, `POST /api/desk/google/keywords/blueprint`, `POST /api/desk/google/keywords/negatives`, `GET /api/desk/google/keywords/negatives.csv`, `POST /api/desk/google/keywords/to_creative`
  - `GET /api/desk/google/audit`, `POST /api/desk/google/audit/optimize_titles`, `POST /api/desk/google/audit/headlines`

### 4.3 Cross-Platform Creative Desk (`creative_desk.py`, `creative_google.js`)
- Add `platform` parameter (`"meta"` | `"google"` | `"both"`) on Static Ads (`4:5`/`9:16` vs PMax/Demand Gen `1.91:1`/`1:1`/`4:5`) and Video Pipeline (`Meta 3s thumbstop` vs `YouTube/Demand Gen 5s skip-proof hook`).
- Add **Google Ad Copy Studio** (`#creative-google`) supporting RSA Search, PMax Asset Group, Brand Defense, and Competitor Comparison copy packs grounded in Brand Brain + imported past headlines/keywords, complete with live Google Search SERP preview, character-limit meters, and Google Ads Editor CSV export.

### 4.4 Closed-Loop Bus, Copilot & Sources Integration
- `coherence.py`: `cross_desk_summary` exposes Google Ads connection & readiness metrics and optional Google asset <-> LP scoring when Google ads assets exist.
- `copilot.py` & `chat.js`: full-stack OS summary includes Overall Brand blended metrics, Google Ads state, and navigation links to all new screens.
- `sources.py`: map `google_ads`, `ad_channel`, and `web_analytics` to `brand-overview`, `google-overview`, `google-keywords`, `google-audit`.
