# PRD 15: Simulator Path 2 — Upload & Pre-Launch Creative Simulator (With vs Without Optimizations)

Status: Approved, implementing (6 Dec 2026). Builds on PRD 13 (`core/sim/vector_store.py`) and Gemini Vision (`core/console/launch_studio.py`).

## 1. The problem

Before spending budget on a brand-new creative or a newly assembled campaign (e.g., 1 single hero image/video, or a batch of 6–10 creatives including Post + Story pairs), the founder or media buyer wants to know:
1. Where does this creative sit in the brand's **Creative Vector Space** compared to every past winner and loser?
2. What is its most likely outcome bucket, ROAS, Revenue, and Gross Profit trajectory over time and across budgets — both as an **individual creative** and as a **consolidated multi-creative campaign**?
3. What is the exact performance difference **Without Optimizations** (launching raw/unoptimized) vs **With Account-Learned Optimizations** (applying the brand's own historical winners across placements, targeting, campaign structure, and Meta creative enhancements OFF)?

## 2. End-to-end pipeline

### 2.1 Creative Ingestion & Gemini 4 Neon Vision Scan
- Accepts **1 to 20 uploaded creatives** (images/videos via base64 upload or selected local sample files), optional copy/headline, target daily budget, horizon (`7/14/30/60d`), and audience hint.
- Calls **Gemini 4 Neon** (cascade: `gemini-4-neon` -> `gemini-4-hydrogen` -> `gemini-flash-latest` -> `gemini-3-flash-preview`, SHA-256 cached in `outputs/sim/upload_scan_cache.json`; deterministic filename/dimension/metadata fallback when `ECOMOS_AI_OFF=1` or offline) to extract structured creative attributes matching `ad_elements`:
  - `product_category`, `angle`, `hook_type`, `shoot_style`, `shot_type`, `setting`, `talent`, `text_overlay`, `offer_present`, `aspect_ratio`, `format`, `thumb_stop_score` (1–10), `product_clarity_score` (1–10), `brand_fit_score` (1–10), `visual_summary`, `strengths`, `risks`, and `recommended_placement_bucket` (`9:16 Reels/Stories` vs `4:5 / 1:1 Feed`).

### 2.2 Vector Projection & Performance Bucket Mapping
- Encodes each uploaded creative's Gemini visual analysis + copy + metadata into `v_sem` using the exact same `gemini-embedding-001` + structured encoder from PRD 13.
- Projects it onto the frozen SVD basis to produce live 3D `(x, y, z)` and 2D `(x, y)` coordinates so it renders immediately as a highlighted star node on the brand's Vector Space Map!
- Runs cosine k-NN against historical ads in `v_sem` to retrieve the top lookalikes, computes similarity-weighted expected Day-1..H ROAS, decay slope `lambda`, elasticity `b`, confidence band `(p20, p80)`, and empirical **Performance Bucket** (`evergreen_scaler`, `fast_burner`, `steady_core`, `sub_breakeven`).

### 2.3 Single Creative vs Consolidated Multi-Creative Campaign Aggregation
When a user uploads a batch of `N` creatives (e.g., 10 creatives = 5 Post + 5 Story pairs):
- Each creative is simulated individually (so you can inspect every single asset's rank, bucket, and lookalikes).
- **Consolidated Campaign Model**: Meta does NOT split spend equally (`1/N`) across ads in a campaign — Meta's auction concentrates spend into the top 20–30% of ads. We model realistic **winner-take-most spend allocation** (temperature-scaled softmax over each creative's predicted early ROAS × thumb-stop/clarity score, regularized for aspect-ratio placement diversity), plus a modest **creative-diversity fatigue cushion** (batches with >= 3 distinct angles/formats decay slower than single-ad campaigns).
- Computes the consolidated campaign trajectory (`spend`, `roas`, `revenue`, `gross_profit`) over time and across budgets.

### 2.4 Empirical "With Optimizations" vs "Without Optimizations" Split
Every lever's lift is measured empirically from the brand's own DuckDB history + Playbooks (clamped to conservative, realistic bounds so the simulator never exaggerates):
1. **Baseline (Without Optimizations)**: Raw historical performance of the semantic lookalike cohort run under generic/unoptimized defaults (mixed placements, default Advantage+ creative enhancements ON, untested audience/placement mix).
2. **With Account-Learned Optimizations**: Applies multiplicative, empirically measured lifts from the brand's warehouse & playbooks:
   - **Placement & Aspect Routing**: Matching 9:16 assets to Reels/Stories and 4:5/1:1 assets to Feed vs mismatched placements.
   - **Audience / Demographic Fit**: Targeting the brand's proven winning age range, gender, and audience type (`adset_audiences` empirical lift vs broad/unfiltered).
   - **Campaign Placement Structure**: Applying the brand's empirical *Existing vs New Campaign* rule (avoiding spend starvation or learning-phase dilution).
   - **Advantage+ Creative Enhancements OFF**: Applying the account's empirical ON vs OFF ROAS lift (locking off auto-crop, auto-music, text-translations, AI touchups).
   - **Optimal Starting Budget Pacing**: Launching inside the historically proven high-efficiency spend band for this creative bucket.
- Returns **both full trajectories side-by-side** (`without_opt`, `with_opt`, and exact `delta`: extra ROAS, extra Revenue, extra Gross Profit over the horizon) plus an itemized **Optimization Breakdown** showing each lever's source and lift!

## 3. API & Screen specification

- **Module**: `core/sim/upload_sim.py`
- **Endpoints**:
  - `POST /api/desk/sim2/upload/simulate` — Accepts `{files: [{name, mime, data_b64?, path?, width?, height?}], daily_budget, horizon_days, campaign_name?, objective?, cutoff?}` and returns per-creative scans, 3D/2D map coordinates, lookalikes, single-creative curves, consolidated campaign curves, and the itemized `without_opt` vs `with_opt` split.
  - `GET /api/desk/sim2/sample_files` — Lists optional local creative files available for quick testing (safe read-only metadata, never leaks outside allowed directories).
- **UI Tab ("Upload & Test")**:
  - Drag-and-drop uploader (single image/video or multi-creative campaign batch) + budget & horizon controls + "Simulate".
  - Gemini 4 Neon creative breakdown cards (thumbnail preview, visual tags, scores, predicted bucket, nearest past winners).
  - Live mini Vector Map highlighting where the uploaded creative(s) landed in the brand's creative universe.
  - Toggle between **Consolidated Campaign** and any **Individual Creative**.
  - **With vs Without Optimizations** comparison chart (ROAS / Revenue / Gross Profit over time + budget sensitivity) and itemized lift waterfall card.

## 4. Tickets (PRD 15)
- **T15.1**: Gemini 4 Neon Vision creative scanner (`upload_sim.py`) with SHA-256 disk cache, aspect-ratio parser, and offline deterministic fallback.
- **T15.2**: Live `v_sem` encoding, frozen-basis 3D/2D coordinate projection, bucket classifier, and Meta winner-take-most consolidated campaign aggregator.
- **T15.3**: Empirical brand-history optimization lift engine (placements, demographics/audiences, campaign structure, enhancements OFF, budget pacing) computing `without_opt` vs `with_opt` trajectories + `/api/desk/sim2/upload/simulate` route.
- **T15.4**: Upload & Test UI tab (drag-and-drop batch uploader with client-side image resize, live Vector Map overlay, Single vs Consolidated toggle, With vs Without Optimizations chart & waterfall).
