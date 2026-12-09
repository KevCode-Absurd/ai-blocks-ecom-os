# PRD 19: Oracle, the forecast engine that checks itself

Status: Asked for by the owner on 9 Dec 2026, building. Applies to every brand. Meta first; Google plugs into the same engine when its data arrives.

## 1. The problem

The simulator (PRDs 13 to 16) can already draw a forecast for a live campaign, a new creative and a proposed campaign. But its numbers come from hand-set formulas (`w_own = n/(n+10)`, `fatigue_accel = 0.25`, elasticity clamped to 0.35 to 1.0). Nothing saves a forecast, and nothing checks it against what really happened. So nobody can say how good a forecast is, and the engine never gets better.

The owner wants one engine, the **Oracle**, that:

1. Forecasts every live campaign, ad set and ad over a date range the user picks: spend, revenue, ROAS, POAS and gross profit, with an honest range.
2. Answers "what if": a bigger or smaller budget, cutting weak ads, and optimizations such as dropping a placement or narrowing age or gender.
3. Forecasts a **new creative** before launch, inside an existing campaign or in a new one, with and without optimizations.
4. Proposes **new creative concepts** with a predicted ROAS, and can turn a concept into a sample image, a script, and an AI UGC video job.
5. Learns. It looks at the past as if it were standing on an earlier day, predicts what came next, checks the real result, and tunes itself to shrink the error. It then does the same thing every day going forward.

Goal: get as close to an oracle as the data allows, and always show how close we are.

## 2. The idea in one picture

```
 as-of data (only what was known on day T)
        |
        v
  layered model  ---- forecast for T+1..T+H ----> prediction ledger
        ^                                                |
        |                                         real results arrive
   tune + calibrate  <---- error, by layer and slice ----+
```

Every forecast, in the past (backtest) and from today on (live ledger), goes through the same loop.

## 3. Honest limits (what the data can and cannot tell us)

| Limit | What it means | What we do |
|---|---|---|
| Orders do not carry ad UTMs | Revenue per ad is Meta's attributed purchase value, not store revenue | Forecast Meta revenue. Gross profit = Meta revenue x as-of gross margin minus spend. Show the store-level check beside it. |
| Budget history is campaign level only (411 changes) | Ad set budgets are unknown | Budget dials work at campaign level (the account is almost all campaign budget). |
| Targeting, funnel stage and creative tags are today's snapshot | Small look-ahead risk on settings | Tags describe the creative, not its results, so they are safe. Funnel stage rarely changes; we note it. |
| Conversions settle for up to 7 days | The last days look worse than they will be | The backtest never scores a window that ends in the last 3 days. Live forecasts mark the last 3 days as unsettled. |
| Breakdowns (placement, age, gender) are observational | Meta moves spend at the margin, so "what if we excluded X" cannot be measured from history | Show a range between two bounds (drop vs reallocate) and label it a test idea. When the owner applies one, the ledger scores it later. |
| New creative before launch | Even Meta's own study reached R squared of about 0.21 with 100k ads | Show a range and a hit rate ("similar ads: 3 in 10 beat break-even"), never one promise. |
| Few festivals per year | One Diwali cannot set a campaign's festive effect | Event effects are learned at account level only, with wide ranges. |

## 4. Data contract (channel-agnostic)

`core/oracle/panel.py` builds one daily panel for any channel:

`channel, level (account|campaign|adset|ad), entity_id, parent ids, date, spend, revenue, purchases, impressions, clicks, promo flag`

plus entity facts: first day, funnel pool, format, creative features, campaign start. Meta reads `main.meta_daily_insights`, `main.adset_audiences`, `main.meta_creatives`, `main.ad_elements`, `main.budget_events`, `main.sales_calendar`, `main.orders_enriched`, and `raw.meta_campaign_daily_by_placement`. A Google adapter maps Google campaign and ad group rows into the same panel; with no Google rows it returns an empty panel and the screen says so.

**As-of rule:** a forecast made at origin T reads only rows dated on or before T, budget events on or before T, gross margin from orders on or before T, events whose start is on or before T or that are on the published calendar, and neighbours (for new creatives) launched before T.

## 5. Funnel pools (the retargeting rule)

Retargeting and past-buyer campaigns show high ROAS because they reach people who were about to buy and because of last-click style attribution. That high ROAS is not a reason to do more of it.

- Every ad set gets a pool from its targeting: **prospecting** (TOF: broad, interest, lookalike), **retargeting** (MOF, BOF, MOF+BOF), **past buyers** (retention). A campaign takes the pool of most of its spend.
- Priors, similar-ad neighbours and "what works" lessons are computed **inside a pool only**. A prospecting ad is never compared with a retargeting ad.
- Concepts and proposals are prospecting by default. The Oracle only suggests a retargeting campaign when the prospecting pool is saturated (marginal ROAS below break-even at current spend) and the retargeting pool is under 15% of spend, and even then it shows the incrementality discount.
- ROAS for retargeting is shown twice: as Meta reports it, and adjusted by an incrementality factor (default 0.5, prospecting 1.0), replaced by the brand's own lift tests when it has them.

## 6. The model, layer by layer

Each layer is kept only if the backtest shows it lowers the error. The ablation table on the Accuracy tab shows each layer's gain.

| Layer | What it does | Formula (short) | Tuned by backtest |
|---|---|---|---|
| L0 Naive | Yardsticks: last 7 days ROAS, last 28 days ROAS | `roas = rev7 / spend7` | none |
| L1 Spend | Spend if nothing changes | recent daily spend x H, campaign budget if known | half-life |
| L2 Recency + shrinkage | The core ROAS estimate. Recent days count more; thin entities borrow from their parent | `roas = (sum w*rev + k*parent) / (sum w*spend + k)`, `w = 0.5^(age/h)` | half-life h, prior strength k |
| L3 Calendar | Sale and festival days | `x (1 + share_event_days x (m_event - 1))`, `m_event` learned from past events only | on/off, weight |
| L4 Fatigue | Ads wear out with age | `x ((1 + age_end/tau) / (1 + age_now/tau))^-delta` | delta, tau |
| L5 Budget | Diminishing returns when spend rises | `roas(S) = roas_now x (S / S_now)^(b - 1)`, b shrunk to the pool's b | pooled b |
| L6 Similar creatives | Prior for a new or young ad from its nearest past ads (same pool) | `r = sum w_j r_j / (sum w_j + kappa)`, `w_j = exp(sim/T)` | K, T, kappa |
| L7 Incrementality | Discount retargeting | `iROAS = IF x ROAS` | from lift tests only |
| L8 Optimizations | Placement, age, gender dials | drop bound and reallocate bound, reallocated spend earns `b x` average ROAS | logged and scored when applied |
| L9 Calibration | Honest ranges | p10, p50, p90 from past log-errors, by level, horizon and data size | coverage target 80% |

Revenue, ROAS, POAS and gross profit all come from the same draws: `revenue = spend x roas`, `GP = revenue x margin - spend`, `POAS = revenue x margin / spend`.

## 7. How the Oracle learns

**Origins.** Every Monday from 120 days after the first data day to H + 3 days before the last. For the first brand that is about 140 origins.

**Splits in time.** Oldest 60% of origins = **train** (tune the knobs by hill climbing). Next 20% = **validation** (pick the winner, fit the ranges). Newest 20% = **holdout** (read once per release, the number we quote).

**Two scoring modes.**
- *Efficiency mode (headline):* given the spend that really happened, how close was revenue? This scores ROAS and the budget curve on real budget changes.
- *Plan mode:* forecast spend too, assuming nothing changes. Scored only where the budget did not change.

**Metrics.**
- Revenue WAPE = `sum |pred - actual| / sum actual` (spend-weighted ROAS error), by level and horizon.
- Skill vs naive = `1 - WAPE_oracle / WAPE_naive7`. Positive means we beat "just use last week".
- Bias (are we too high or too low on average).
- Range coverage: share of actuals inside p10 to p90 (target 78 to 82%).
- Pinball loss at p10, p50, p90.
- Keep or cut accuracy for ads: precision and recall of "this ad will be below break-even over the next 14 days".
- New creative: rank correlation and AUC for "beats break-even" on ads launched after each origin.

**Hill climbing.** Coordinate search over a small grid per knob (half-life 7/14/28/56/112, k, delta, tau, b, event weight, kappa), minimising train WAPE plus pinball. Keep a change only if validation improves. Small grids on purpose, to avoid fitting noise.

**Champion and challenger.** The chosen settings are saved with a version. A new version replaces the old only if it beats it on validation and is not worse on holdout. Every day the live ledger also runs the naive model as a shadow, so "better than naive" is proven live, not just in the backtest.

**Recency or seasonality, which matters more?** The tuned half-life says how fast the past goes stale. The ablation says how much the calendar layer helps on festival origins. Both are shown in plain words on the Accuracy tab.

## 8. The prediction ledger

`outputs/oracle/oracle.duckdb` (kept apart from the warehouse so the sync never waits on it):

- `oracle_versions(version, made_at, params_json, backtest_json)`
- `oracle_predictions(pred_id, made_at, as_of, version, model, channel, level, entity_id, entity_name, pool, horizon, start, end, scenario, assumed_spend, p10, p50, p90, naive_p50)`
- `oracle_scores(pred_id, scored_at, actual_spend, actual_revenue, err, inside_range)`

Daily job (`python -m core.oracle daily <brand>`), after the morning sync:
1. Score every prediction whose window ended 3 or more days ago.
2. Forecast every live entity for 7, 14 and 30 days, plus any scenario the owner applied.
3. Every Monday, re-run the backtest and the hill climb; promote a new version only if it wins.

## 9. Screens

One new screen, **Oracle**, under Intelligence, with five tabs. Black and white, green and red only for money up or down.

1. **Live campaigns.** A table like Ads Manager: campaign, pool, spend now, forecast spend, ROAS (p10 to p90), revenue, gross profit, POAS, a "how sure" grade. A date range picker (presets 7, 14, 30 days, or custom). Each row has a budget slider (-50% to +100%) and the chart updates: forecast line, range band, break-even line, marginal ROAS. Open a campaign to see its ads with **Keep, Watch or Cut** and the reason. An **Optimizations** panel with tick boxes like Ads Manager: placements, age bands, gender, Advantage+ creative enhancements. Each tick shows the low and high bound and is labelled "test idea".
2. **New creative.** Upload or pick a creative (uses the existing Gemini scan). Choose existing campaign (pick which) or new campaign, budget, dates, and optimization tick boxes. Shows the forecast range, the hit rate of similar ads, and the 5 nearest past ads with their real results.
3. **Concepts.** Concepts ranked by predicted ROAS, built from the creative elements that won inside the prospecting pool (hook, angle, format, talent, offer, setting) and combinations not yet tried enough. Each card: predicted ROAS range, why, evidence ads. Buttons: **Sample image**, **Write script**, **Send to AI UGC** (queues a UGC video job in the Creative desk with the script; nothing is published or spent without the owner).
4. **Accuracy.** Error by horizon and level, skill vs naive, range coverage, error over time (backtest and live), the ablation table, and the plain-English answer to "what matters most".
5. **How it works.** The loop in plain words and the honest limits table.

## 10. API

- `GET  /api/desk/oracle/live?from=&to=&level=campaign` : live forecasts with ranges.
- `POST /api/desk/oracle/scenario` `{campaign_id, budget_mult, from, to, exclude_placements[], ages[], genders[]}`
- `GET  /api/desk/oracle/ads?campaign_id=&from=&to=` : keep, watch or cut per ad.
- `POST /api/desk/oracle/creative` `{files? | ad_like?, campaign_id? | new_campaign, daily_budget, from, to, optimizations}`
- `GET  /api/desk/oracle/concepts`
- `POST /api/desk/oracle/concepts/generate` `{concept_id, kind: image|script|ugc}` (owner)
- `GET  /api/desk/oracle/accuracy`
- `POST /api/desk/oracle/retrain` (owner)

## 11. Build order and acceptance

| Phase | Ships | Done when |
|---|---|---|
| O1 | Panel, as-of rules, naive baselines, rolling backtest, metrics | Backtest runs on the brand in under 2 minutes; no window reads data after its origin (test) |
| O2 | L2 to L5, hill climb, ablation | Holdout campaign 14-day revenue WAPE beats naive 7-day; every kept layer shows a gain |
| O3 | L9 ranges, ledger, daily job | Holdout coverage of p10 to p90 within 75 to 85% |
| O4 | Live tab with budget and optimization dials, keep or cut | Matches the API; scenarios are logged |
| O5 | New creative (L6) with existing vs new campaign | Cold-start backtest shows rank correlation above 0 and beats the pool average |
| O6 | Concepts with sample image, script, AI UGC job | Buttons create files or jobs; nothing spends or publishes |
| O7 | Google adapter | Empty-state today; fills when Google rows exist |

## 12. Sources

Rolling-origin evaluation: Tashman 2000 (IJF); Hyndman, tsCV. Error measures: Hyndman and Koehler 2006 (MASE); Gilliland, Forecast Value Added. Calibration: Gneiting, Balabdaoui and Raftery 2007; Bracher et al. 2021 (interval score); Romano et al. 2019 (conformal quantile regression); Gibbs and Candes 2021 (adaptive conformal). Shrinkage: Agarwal et al. KDD 2007; eBay empirical Bayes case study. Wearout: Braun et al. 2013. Response curves: Google Meridian and Meta Robyn docs; Chan and Perry 2017 (selection bias in MMM). Cold start: Meta-Embedding (SIGIR 2019); Meta hook-period study (arXiv 2602.22299, R squared about 0.21). Incrementality: Haus Meta report (640 tests); Gordon, Moakler and Zettelmeyer 2023 (observational methods miss RCT lift); Sahni et al. 2019 (retargeting). Breakdown effect: Jon Loomer. Holidays: Taylor and Letham (Prophet). Ensembles: M5 competition.

## 13. First results (9 Dec 2026, first brand, Meta)

Backtest on 142 Monday origins: train 85 (Feb 2024 to Sep 2025), validation 28 (Oct 2025 to Apr 2026), holdout 29 (Apr to Nov 2026). Efficiency mode, revenue error at the spend that really happened.

| Level, horizon | Oracle error | Last 7 days | Last 28 days | Perfect-oracle floor | Gap closed | Bias | Inside p10 to p90 |
|---|---|---|---|---|---|---|---|
| Campaign, 14 days | 46% | 102% | 67% | 39% | 75% | -7% | 92% |
| Campaign, 30 days | 36% | 84% | 59% | 29% | 79% | -5% | 95% |
| Ad set, 14 days | 58% | 113% | 85% | 51% | 80% | -5% | 88% |
| Ad, 14 days | 68% | 122% | 97% | 58% | 75% | -13% | 91% |

"Gap closed" is how far we are from the best naive guess toward a perfect oracle (0% = naive, 100% = perfect). The floor is what a perfect oracle would still miss, because each order is big (single-purchase values vary with a spread of 1.2x their mean) and orders arrive by chance.

What the data said:
- **Borrowing is the biggest win.** Turning off shrinkage raises the error by 18 to 31 points. The tuned prior strength sits at the top of its range: a campaign's last few weeks are mostly noise around its funnel pool's long-run ROAS (pool half-life 448 days).
- **Recency vs seasonality:** recent days count, slowly (campaign half-life 112 days). The sale and festival layer helps ad sets and ads by 1 to 1.5 points, but not campaigns on festival weeks yet; one or two of each festival is too few.
- **Fatigue** helps ads by 1.1 points (strength 0.2, time scale 7 days).
- **Budget:** on plain history, the budget curve adds nothing, because budgets were raised on campaigns that were already working. From 57 clean budget changes compared with the rest of their pool, b = 0.60 (plus or minus 0.11): doubling a budget lowers ROAS by about 24%; the next rupee earns 0.6 x the average. The what-if dials use this b.
- **Ranking ads inside a campaign is close to a coin flip:** 57% of ad pairs ordered right by the Oracle, 56% by last week's ROAS, 58% by Meta's own spend split. So Keep, Watch or Cut uses both signals, needs 2+ expected orders before a Cut, and says plainly that a Cut is a test.
- **Attribution:** on Meta-reported sales, most ads sit below the brand's break-even ROAS of 5.82, so gross profit on these numbers is a floor, not the store's full picture.

Next for the learning loop: adaptive ranges from the live ledger once 30+ live forecasts are scored, per-campaign budget curves once a campaign has 5+ clean changes, and planned budget step tests (+/-20% for two weeks) to measure b directly.

## 14. The learned layer: every other data source (added 9 Dec 2026)

Asked for by the owner: use all the data we have, not only spend and revenue. The structural model stays the base. On top of it sits a small boosted-tree learner (`core/oracle/learner.py`, plain numpy) that learns the base model's mistakes from 95 as-of features in 12 groups (`core/oracle/features.py`):

| Group | What it reads (only days up to the forecast day) |
|---|---|
| Recent results | how each campaign, ad set or ad beat or missed the forecast over 3, 7, 14, 28, 56 and 112 days; spend trend; age |
| Funnel | click rate, landing-page rate, add to cart, checkout, order value, CPM, frequency, 3-second video views, each vs its own month |
| Campaign and pool trend | the parent campaign's and funnel pool's recent surprise; the account's ROAS trend |
| Store sales | all-channel store sales and orders, recent vs month vs year; Meta's share of store sales |
| Season | time of year, sale days and discount in the window, days to the next sale, what the same weeks did last year |
| Budget | planned spend vs last week, days since the last budget change and its size |
| Campaign set-up | live ads in the campaign, share of the campaign, funnel pool |
| Placements | the campaign's last-28-day spend mix (reels, stories, feed, in-stream, other) and how reels did vs the rest |
| Age and gender | the last full months' age and gender mix, women vs men ROAS |
| Creative | format, video length, copy length, offer, price, question, emoji, Gemini tags (hook, talent, offer, scores) |
| Gold price | 4-week and 26-week change (jewellery prices follow it) |
| Forecast length | horizon and start offset |

How it is chosen, so it cannot fool us:
1. Sources are added one at a time, on the validation weeks only. A source stays only if it lowers validation error by at least 0.2 points.
2. The holdout is then scored the way the app runs: refit every 4 weeks on everything already known (an embargo drops any row whose window was still open).
3. It runs at half strength by default. Every day the ledger logs both forecasts for the same entity and window. The learner takes over only after 60+ matched forecasts show it at least 1 point better on real results, and it steps back if it falls behind (`live.champion_check`).

What the data said on the first brand:
- Validation error, structural alone: 0.686. Each source alone on top: recent 0.654, funnel 0.654, season 0.656, age and gender 0.659, creative 0.659, gold 0.660, placements 0.664, store sales 0.673.
- Kept, in order: recent results, season, budget, gold price, forecast length (validation 0.625, 9% better).
- Holdout with rolling refits: 0.575 to 0.567 at half strength. Bias moved from -8% to -14% (the learner aims at the typical week, which sits below the average when a few big orders land).
- So the extra data is real but small. Funnel, placement, audience and creative signals mostly repeat what recent results already say. The base model is already near the floor that chance sets (campaign 14-day error 46% vs a 39% floor), and no data source can remove the luck of a few big orders.
- All signals in at once, at full strength, was worse (0.619): the trees learned patterns that changed over time (gold trend, month). The step-by-step choice is what stops that.

The new-creative forecast (`core/oracle/creative.py`) is judged the same way and is weak today: similar past ads rank new ads at +0.12 on the holdout and not at all on validation, because 3 in 4 new ads get less than one order's worth of revenue in their first 14 days. The screen says "Rough" and shows the evidence.
