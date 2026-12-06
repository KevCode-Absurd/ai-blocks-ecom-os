# PRD 14: Simulator Path 1 — Live Campaigns, Ad Sets & Ads Trajectory Forecasting

Status: Approved, implementing (6 Dec 2026). Builds on PRD 13 (`core/sim/vector_store.py`).

## 1. The problem

Media buyers and founders need to look at what is running right now — across **Campaigns**, **Ad Sets**, and **individual Ads** — and know:
1. Which live ads will **hold up** on ROAS and gross profit vs which ones are about to **taper off** (creative/audience fatigue)?
2. What happens to a single isolated ad, an ad set, or the full composite campaign over the next 7, 14, 30, or 60 days if we **keep, scale up, or cut** daily budget?
3. Why does the simulator believe that (grounded in the ad's own recent trend, its own historical budget-change behavior, and the most similar past ads in Dual Vector Space)?

## 2. Composite modeling & forecasting math

### 2.1 Hierarchy & Composite Roll-Up
- **Ad level**: Each active ad (spent in the last 14 days up to `cutoff_date`) gets its own day-by-day forecast curve `(day_offset = 1..H)` for `spend`, `roas`, `revenue`, `gross_profit`, and confidence interval `(p20, p80)`.
- **Ad Set level**: Composite sum of its active constituent ads. When the user scales an ad set's budget by factor `m`, budget flows proportionally to each ad's recent delivery share (adjusted for fatigue/marginal ROAS), and ad-set ROAS / revenue / gross profit are computed from the summed composite — never a blind top-level average.
- **Campaign level**: Composite sum of its active ad sets (and therefore its constituent ads). Users can drill down Campaign -> Ad Set -> Single Ad isolation in one click.

### 2.2 Own-Performance Overweighting + Dual-Space Lookalike Shrinkage
For an individual live ad `i` at current age `age_i` (days active) and target daily spend `S_target`:
1. **Own Anchor (`R_own`)**: Exponentially-weighted trailing ROAS over the last 7–21 active days (excluding extreme promo-day spikes when `is_promo_day` is flagged), capturing current live momentum.
2. **Dual-Space Neighbor Cohort**: Top-K historical ads from `vector_store` (weighted by `0.5 * sim_sem + 0.5 * sim_perf` when the ad has >= 7 active days, shifting toward `sim_sem` when younger).
3. **Decay / Fatigue Rate (`lambda_i`)**:
   - Own observed decay slope `lambda_own` (from daily ROAS & frequency progression over the ad's active window).
   - Cohort median decay slope `lambda_cohort` from the matching age window (`age_i` to `age_i + H`).
   - **Shrinkage overweighting own data**:
     `w_own = min(0.85, n_active_days / (n_active_days + 10))`
     `lambda_eff = w_own * lambda_own + (1 - w_own) * lambda_cohort`
4. **Budget-Scaling Elasticity (`b_i`)**:
   - Combines the entity's own observed budget-change elasticity (from daily spend variance + `meta_activity_log` budget edits) with the neighbor cohort's elasticity and the account pooled elasticity `b_pooled`, clamped to `[0.35, 1.0]`.
   - At daily spend `S_target` vs baseline `S_now`: scale multiplier `M_scale = (S_target / S_now)^(b_i - 1)`.
   - Higher budgets also accelerate frequency buildup and fatigue slightly (`fatigue_accel = 1 + 0.25 * max(0, S_target / S_now - 1)`).
5. **Day-by-Day Trajectory (`t = 1..H`)**:
   - `ROAS(t) = R_base * M_scale * exp(-lambda_eff * fatigue_accel * t)`
   - `Revenue(t) = S_target * ROAS(t)`
   - `GrossProfit(t) = Revenue(t) / breakeven_roas - S_target`
   - **Confidence Band (`p20`, `p80`)**: Derived from the empirical dispersion (weighted IQR) of the neighbor cohort's realized trajectories plus the entity's own day-to-day volatility, widening cleanly with `sqrt(t)` and with extrapolation outside the historical spend range.

### 2.3 Trajectory Health Classification
Every live ad, ad set, and campaign receives a plain-English verdict:
- **Holds up**: Projected 30d ROAS stays >= 90% of current ROAS and >= break-even ROAS.
- **Gradual taper**: Projected 30d ROAS declines 10%–25% (monitor & plan fresh creatives).
- **Fast taper**: Projected 30d ROAS drops > 25% or crosses below break-even within the horizon (rotate / cap spend).
- **Below break-even**: Already losing money after ads; scaling worsens gross profit.

## 3. API & Screen specification

- **Module**: `core/sim/live_forecast.py`
- **Endpoints**:
  - `GET /api/desk/sim2/live?cutoff=&horizon=30&backtest=0` — Full live hierarchy (Campaigns -> Ad Sets -> Ads), summary KPIs, hold-up vs taper-off counts, and default trajectories.
  - `POST /api/desk/sim2/live/forecast` — `{entity_id, level, daily_budget?, budget_mult?, horizon_days?, cutoff?}` returning full day-by-day trajectory (`roas`, `revenue`, `gp`, `p20`, `p80`), own-vs-cohort weight breakdown, constituent breakdown (for campaign/adset), and top similar historical ads with their realized curves.
- **UI Tab ("Live Campaigns")**:
  - Expandable hierarchical selector: Campaign -> Ad Set -> Isolated Ad with live daily spend, trailing ROAS, and Hold-up / Taper-off status dot.
  - Metric switcher (`ROAS`, `Revenue`, `Gross Profit`), Horizon selector (`7d`, `14d`, `30d`, `60d`), and interactive Daily Budget slider + quick buttons (`-30%`, `Today`, `+25%`, `+50%`, `2x`).
  - Dual-panel view: SVG trajectory chart (past trailing window + future forecast + p20–p80 band + break-even line) + "Why this forecast" evidence card showing own weight vs neighbor weight and top lookalike historical creatives.

## 4. Tickets (PRD 14)
- **T14.1**: Live entity discovery & hierarchical Ad -> Ad Set -> Campaign tree builder up to `cutoff_date`.
- **T14.2**: Own-overweighted trajectory & budget-elasticity forecaster (`live_forecast.py`) with `meta_activity_log` budget-change awareness and confidence bands.
- **T14.3**: Backtest validation hook (30d holdout comparison of predicted vs actual live trajectories) + `/api/desk/sim2/live*` routes.
- **T14.4**: Interactive Live Campaigns tab UI (hierarchy tree, single-ad isolation, budget slider, ROAS/Revenue/Gross Profit chart, lookalike drawer).
