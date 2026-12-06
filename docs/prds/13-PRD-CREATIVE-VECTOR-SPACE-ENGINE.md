# PRD 13: Dual-Space Creative Vector Store & Trajectory Engine

Status: Approved, implementing (6 Dec 2026). Applies to every brand workspace in AI Blocks D2C OS.

## 1. The problem

The existing simulator (`core/sim/curves.py`) fits static campaign-level power-law curves (`revenue = a * spend^b`). It cannot answer:
- Which ads look, sound, and target like each other (**semantic similarity**)?
- Which ads actually scale, hold up, or fatigue the same way (**performance similarity**)?
- How does an ad set or campaign behave as a **bottom-up composite** of the creatives inside it?
- Where does a brand-new creative sit relative to the account's history before a single rupee is spent?

## 2. Core first-principles architecture

Every ad in a brand's warehouse (up to an explicit `cutoff_date`, default = latest warehouse date) is represented in **two coupled vector spaces** persisted in DuckDB (`clients/<brand>/warehouse.duckdb`, tables `sim_creative_vectors`, `sim_creative_trajectories`, `sim_vector_meta`):

### 2.1 Semantic / Creative Space (`v_sem`)
Encodes *what the creative is and who it targets*, independent of outcome:
1. **Text & Visual-Tag Embedding (768-d, L2-normalized)**: Built via `core/knowledge/embed.py` (`gemini-embedding-001`, cached in `creative_library/embeddings.json`), combining Gemini visual tags (`ad_elements`: angle, shoot style, shot type, setting, talent, product scale, hook, text overlay, pacing, captions, voiceover, aspect ratio), creative copy (`primary_text`, `headline`, `description`, `cta`, `format`), script beats (when present in `outputs/creative-intel/similarity/index.json`), and targeting context (`adset_audiences`: funnel stage, audience type, age range, gender, placements). Offline / `ECOMOS_AI_OFF=1` deterministic fallback: hashed char/word TF-IDF vector.
2. **Structured Attribute Vector (`v_struct`)**: One-hot / normalized numeric encoding of format, aspect ratio, funnel stage, audience type, age band, gender target, video length band, and top `ad_elements` attributes.
3. **Combined Semantic Vector**: L2-normalized concatenation `concat(0.75 * v_embed, 0.25 * v_struct)`.

### 2.2 Performance / Behavioral Space (`v_perf`)
Encodes *how the creative actually performed over time and budget*:
1. **Efficiency vs Baseline**: log(ROAS / account_baseline_roas), gross profit margin after ads `(revenue / break_even_roas - spend) / spend`.
2. **Lifecycle Retention / Decay Profile**: Normalized ROAS ratios across age buckets — Week 1 (days 1–7), Week 2 (days 8–14), Weeks 3–4 (days 15–30), Mature (days 31+), plus fitted exponential decay rate `decay_lambda` (positive = tapers off, near-zero = holds up, negative = improves out of learning).
3. **Spend-Scaling Elasticity**: Log-log ROAS sensitivity to daily spend changes observed on the ad and its parent ad set/campaign, enriched with explicit budget-change events from `meta_activity_log`.
4. **Funnel & Fatigue Signals**: Normalized CTR, CVR, AOV relative to account median, frequency slope (how fast frequency rises per active week), and spend scale (`log1p(total_spend)`).
5. **Standardized & L2-normalized** across all ads with >= 3 active days up to `cutoff_date`.

### 2.3 Joint Space (`v_joint`) & Performance Buckets
- **Joint Space**: `L2(concat(0.55 * v_sem, 0.45 * v_perf))` so neighbors share both creative DNA and real-world trajectory behavior.
- **Empirical Performance Buckets** (assigned deterministically from each ad's lifecycle metrics relative to account break-even ROAS `be` and baseline ROAS):
  - `evergreen_scaler`: ROAS >= `be`, active >= 14d, low fatigue (`decay_lambda <= 0.015/day`).
  - `fast_burner`: Strong early ROAS (Week 1 >= `be`), then steep decay (`decay_lambda > 0.015/day` or Week 3–4 < 0.7× Week 1).
  - `steady_core`: Profitable or near break-even (`>= 0.85 * be`), moderate spend & stable delivery.
  - `sub_breakeven`: Consistently below `0.85 * be` after meaningful spend.
  - `early_signal`: Fewer than 7 active days or minimal spend (needs lookalike prior).

### 2.4 Hierarchical Roll-Up (Ad -> Ad Set -> Campaign)
- Ad Set vectors (`v_sem`, `v_perf`, `v_joint`) are **spend-weighted centroids** of their constituent ads (re-normalized to unit length), preserving full lineage (`child_ad_ids`, `spend_shares`, `dominant_bucket`).
- Campaign vectors are spend-weighted centroids of their constituent ad sets / ads.
- Every query works uniformly at `level=ad`, `level=adset`, or `level=campaign`.

### 2.5 3D & 2D Projection (Zero External ML Dependencies)
- Pure NumPy truncated SVD (PCA) projects `v_sem`, `v_perf`, and `v_joint` to deterministic 3D coordinates `(x, y, z)` scaled to `[-1, 1]` (plus 2D `(x, y)`), explaining variance cleanly with zero `sklearn`/`umap` dependency.
- Stores the projection basis `(mean, components_3d)` so **any newly uploaded creative** in PRD 15 can be projected onto the exact same 3D coordinate system in <5ms without re-fitting!

### 2.6 Cutoff Date & Honest 30-Day Walk-Forward Backtest
- Every build accepts `cutoff_date` (default: latest date in `meta_daily_insights`). No insight row or activity log event after `cutoff_date` is ever read.
- **Backtest mode** (`backtest=True`): sets `cutoff_date = max_date - 30 days`, predicts the next 30 days for every active ad/campaign using only data `<= cutoff_date`, and scores against actual realized outcomes (30-day ROAS MAPE, revenue error, direction hit rate, and hold-up vs taper-off classification accuracy, compared against a naive "flat trailing ROAS" baseline).

## 3. Data storage & API contract

- **Module**: `core/sim/vector_store.py`
- **DuckDB tables** (created idempotently per brand, keyed by `cutoff_date`):
  - `sim_vector_meta`: `cutoff_date`, `built_at`, `n_ads`, `n_adsets`, `n_campaigns`, `breakeven_roas`, `baseline_roas`, `embedding_mode`, `basis_json`, `backtest_json`.
  - `sim_creative_vectors`: `cutoff_date`, `level`, `entity_id`, `entity_name`, `campaign_id`, `campaign_name`, `adset_id`, `adset_name`, `format`, `funnel_stage`, `audience_type`, `bucket`, `is_live`, `active_days`, `first_day`, `last_day`, `spend`, `revenue`, `purchases`, `roas`, `gp`, `decay_lambda`, `elasticity_b`, `sem_xyz`, `perf_xyz`, `joint_xyz`, `v_sem_json`, `v_perf_json`, `summary_json`.
  - `sim_creative_trajectories`: `cutoff_date`, `ad_id`, `age_day`, `spend`, `revenue`, `roas`, `frequency`, `ctr`, `cvr`.
- **Console API** (`core/console/sim_v2_routes.py` via `desk_routes`):
  - `GET /api/desk/sim2/space?cutoff=&space=joint&level=ad&backtest=0&refresh=0`
  - `GET /api/desk/sim2/neighbors?entity_id=&level=ad&space=joint&cutoff=&limit=10`

## 4. Tickets (PRD 13)
- **T13.1**: DuckDB feature extraction & lifecycle trajectory builder (`meta_daily_insights`, `meta_creatives`, `ad_elements`, `adset_audiences`, `meta_activity_log`) with strict `cutoff_date` isolation.
- **T13.2**: Dual-space encoder (`v_sem` via `gemini-embedding-001` + structured features with deterministic offline fallback; `v_perf` lifecycle/elasticity/fatigue vector; `v_joint`), SVD 3D/2D projection + query projection basis.
- **T13.3**: Bottom-up Ad -> Ad Set -> Campaign centroid roll-up, bucket classifier, and cosine k-NN neighbor engine (reporting semantic similarity and performance similarity separately).
- **T13.4**: 30-day walk-forward backtest scorer + interactive 3D rotatable Canvas / 2D toggle Vector Space Explorer tab in `#simulator`.
