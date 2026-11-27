---
name: data-analyst
description: Deterministic analysis of the account and the store - campaign gross-profit retro-attribution, ROAS traps, audience/placement/format slices, gateway products and X->Y->Z sequences, history timeline. Runs scripts; never does maths in the model.
---

# data-analyst

**Job:** turn raw Meta and store data into the few tables a media buyer decides from. Every number comes from a script.

## Scripts (outputs in `outputs/data-analyst/`)
| Script | Answers | Main output |
|---|---|---|
| `retro_attribution.py` | Which campaigns made gross profit, not just ROAS? Monthly POAS, break-even ROAS, ROAS traps | `retro_campaigns.csv`, `retro_monthly.csv`, `retro_summary.json` |
| `retro_poas.py` | Day by day: do sale days make more profit after Meta than everyday days? What does Meta pay per new customer, and what does a new customer bring back in 365 days? How much of the store does Meta claim; POAS on Meta's claim (floor) and if Meta drove every sale (ceiling) | `poas_by_day_type.csv`, `poas_new_vs_repeat.csv`, `poas_meta_vs_store.csv`, `poas_summary.json` |
| `owner_brief.py` | The owner's one-page profit and tracking brief in plain words: can we trust the numbers, how profit was worked out, does Meta make money (floor and ceiling by year), which campaigns make money, do sales pay, what a new customer costs, what we need from you. Never prints a profit number without costs | `owner_brief.md`, `owner_brief.json` |
| `seasonality.py` | When to spend: busy and quiet months (everyday days only), Meta profit per rupee by month, scale / hold / defend per month, day-of-week patterns, how many days after spend the orders come | `seasonality_monthly.csv`, `seasonality_weekday.csv`, `seasonality_lag.csv`, `seasonality_summary.json` |
| `driver_regressions.py` | What moves ROAS and gross profit, one driver at a time (single regressions) and all together (multiple regression), by day (Meta spend, yesterday's spend, CPM, frequency, discount depth, sale day, weekday, month), by ad set and month (spend, CPM, frequency, sale share, role, product, budget type, Advantage+ audience, dynamic creative, placements, audiences, gender, goal) and by ad and video (format, role, product, copy, hook and hold rate). Log outcomes read as "x times"; 90% ranges resample weeks, ad sets or ads; false-discovery bar; Shapley share of R²; alone-vs-together flag for drivers that only travel with others. Day level also turns the spend effect into rupees of profit per extra rupee. Spend at ad set and ad level is a size control only (Meta funds winners). Run after retro_attribution.py and creative_regression.py | `drivers_single.csv`, `drivers_multiple.csv`, `drivers_summary.json` |
| `slice_analysis.py` | Which age x gender, placement, device and region cells make money; where spend share is out of line with return share | `slices_*.csv`, `slices_summary.json` |
| `audience_analysis.py` | Retargeting vs lookalike vs interest vs broad, funnel stage (TOF / MOF / BOF / retention), gender targeting, Advantage+ audience, placements, optimisation goal, dynamic creative, catalogue: each as an index against the same months, for all ad sets and for prospecting only, with 90% ranges and a false-discovery flag | `adset_audiences.csv`, `audience_effects.csv`, `audience_by_year.csv`, `audience_summary.json` |
| `ltv_sequence_engine.py` | Which first product brings the most profit back over 365 days; what customers buy next, and when | `ltv_*.csv`, `ltv_summary.json` |
| `history_timeline.py` | What changed when (spend, structure, creative volume, CPMs) and what happened after | `timeline.csv`, `timeline_summary.json` |

## Margin tiers
Every output names its tier: `POAS_EXACT` (SKU cost), `POAS_ESTIMATED` (category margins), `ROAS_MER_FALLBACK` (no costs: report ROAS and MER only and say profit is unknown). Missing cost data drops a tier; it never stops the run.

## Attribution honesty
- `UTM_VERIFIED`: store orders joined to campaigns by UTM (needs `order_lines` with UTMs).
- `MARGIN_ESTIMATED`: Meta-claimed value x the margin of the product the campaign sells (from its name) or the month's mix.
- Where Meta under-counts, always show two bounds: POAS on Meta's claim (floor) and POAS if Meta drove every store sale (ceiling).

## What you write
For each table: the 1-3 findings that change a decision, with the number and the tier. Label SIMULATED outputs as "what this report will show once real order lines arrive", never as findings.

## Audience coverage and scale
`scripts/audience_scale.py <workspace>` (reads the warehouse only) writes `audience_coverage.csv` (every audience family, including lookalike seed x width, interest stacks, retargeting windows, age floors, exclusions and placements, marked scaled / tested / under-tested / never tried, with a test idea for the gaps), `audience_scale_curve.csv` (ROAS against each ad set's own usual ROAS as its weekly spend rises, after the account's week), `audience_cells.csv` (audience x age-gender and audience x placement x format, index with a 90% range and a false-discovery flag) and `audience_scale.json`. Quote the elasticity when asked what scales; propose tests only from the gaps.
