# PRD 16: Simulator Path 3 — Agent-Proposed Campaign Simulator (vs Account Baseline)

Status: Approved, implementing (6 Dec 2026). Builds on PRD 13 (`core/sim/vector_store.py`) and integrates with `plan_next.py`, `creative_studio.py`, and `playbooks.py`.

## 1. The problem

When the AI media buyer proposes launching a new campaign — specifying **creative archetype/angle**, **target audience**, **age range**, **gender**, **placements**, and **daily budget** — the founder needs an immediate, honest answer before clicking Launch:
1. What **ROAS, Revenue, and Gross Profit** is this proposed campaign predicted to achieve over time (7/14/30/60 days) and across different budget tiers?
2. How does it compare directly to our **Current Account Baseline** (existing live baseline ROAS and profit trajectory)? What is the exact **`+%` lift over baseline**?
3. Which exact past ads and audience cohorts in the account back up that forecast?

## 2. Proposal synthesis & baseline benchmarking

### 2.1 Multi-Source Proposal Feed
`core/sim/proposed_sim.py` assembles a ranked slate of concrete, launch-ready campaign proposals from three grounded sources:
1. **Plan Next Blueprints** (`plan_next.py`): Existing data-backed campaign blueprints if present.
2. **Creative Studio Campaigns** (`creative_studio.py`): Reverse-engineered winning creative concepts with hooks, scripts, and demographics if present.
3. **Warehouse Vector-Cluster Opportunity Proposals** (always computed deterministically from DuckDB + PRD 13 Vector Store):
   - Mines the brand's `sim_creative_vectors` × `adset_audiences` × `meta_daily_insights` up to `cutoff_date` to discover **high-ROAS, low-fatigue creative clusters paired with winning audience/age/gender/placement pockets** that are currently under-allocated relative to live spend!
   - Generates 4–6 concrete proposals, each carrying:
     - `proposal_id`, `title`, `source` (`vector_opportunity` | `plan_next` | `creative_studio`)
     - `creative_angle`, `format_mix`, `target_audience`, `age_range`, `gender`, `placements`, `enhancements_off: true`
     - `recommended_daily_budget` (expressed both in currency and `%` of current account daily spend)
     - `evidence_ads` (the actual historical ads in that vector cluster + audience pocket).

### 2.2 Trajectory & Budget-Tier Simulation
For each proposed campaign:
1. Builds its synthetic semantic query vector `v_sem` from its creative archetype, format, funnel stage, audience, age/gender, and placements.
2. Retrieves the closest empirical cohort in `vector_store` (filtered/weighted by matching audience/demographic performance multipliers from `adset_audiences`).
3. Simulates two rich outputs:
   - **Time Trajectory (`day 1..H`)** at the recommended (or user-adjusted) daily budget: `roas`, `revenue`, `gp`, `p20`, `p80`.
   - **Budget Sensitivity Curve** across 5 budget tiers (e.g., `0.5x`, `1.0x`, `1.5x`, `2.0x`, `3.0x` of recommended budget): showing where ROAS holds above break-even and where marginal profit peaks.

### 2.3 Account Baseline Benchmark (`+%` Lift)
- Computes the brand's **Current Account Baseline** from trailing live campaigns (last 14–30 days up to `cutoff_date`):
  - `baseline_roas`, `baseline_daily_spend`, `baseline_daily_revenue`, `baseline_daily_gp`, and projected baseline trajectory over the same `H` days at the same budget level.
- For every proposal, reports:
  - `predicted_roas` vs `baseline_roas` -> **`roas_lift_pct`** (e.g. `+24.6% vs baseline`)
  - `predicted_gp_30d` vs `baseline_gp_30d` -> **`extra_gp_30d`** (net money delta over running the same spend at account baseline)
  - `payback_day` / break-even confidence and 3D map coordinates showing where the proposed campaign sits in the brand's creative space.
  - **1-click handoff**: `Load in Launch ->` writes the exact blueprint payload into `sessionStorage["aib-launch-blueprint"]` and navigates to `#launch` (never auto-publishes to Meta!).

## 3. API & Screen specification

- **Module**: `core/sim/proposed_sim.py`
- **Endpoints**:
  - `GET /api/desk/sim2/proposed?cutoff=&horizon=30` — Account baseline metrics + ranked agent-proposed campaigns with simulated trajectories, budget tiers, and `+%` lift over baseline.
  - `POST /api/desk/sim2/proposed/simulate` — `{proposal_id, daily_budget?, horizon_days?, audience_override?, age_range?, gender?, cutoff?}` for interactive "what-if" tuning of any proposed campaign.
- **UI Tab ("Proposed Campaigns")**:
  - Headline baseline strip (`Account Baseline ROAS`, `Break-even ROAS`, `Top Proposal Lift`, `Extra Monthly Profit`).
  - Selectable proposal cards showing creative angle, target audience / age / gender / placements, predicted ROAS, and **`+%` vs baseline** badge.
  - Interactive **Proposed vs Baseline** SVG chart (switchable between **Over Time (days)** and **Across Budgets**, and between **ROAS / Revenue / Gross Profit**), with interactive daily budget slider and demographic/audience tuning.
  - Supporting evidence table of historical lookalike ads + 1-click **Load in Launch ->** button.

## 4. Tickets (PRD 16)
- **T16.1**: Account baseline calculator & multi-source proposal aggregator (`plan_next` + `creative_studio` + DuckDB vector-cluster opportunity miner).
- **T16.2**: Proposal trajectory & budget-tier simulator (`proposed_sim.py`) with demographic/audience multipliers, `+%` lift over baseline, and confidence bands.
- **T16.3**: `/api/desk/sim2/proposed` and `/api/desk/sim2/proposed/simulate` endpoints in `sim_v2_routes.py`.
- **T16.4**: Proposed Campaigns UI tab (proposal cards, Proposed vs Baseline time & budget charts, interactive budget/audience tuning, and Launch handoff).
