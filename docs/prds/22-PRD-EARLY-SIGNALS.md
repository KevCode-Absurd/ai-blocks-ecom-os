# PRD 22: Early signals (which first-days numbers predict a winning ad)

Date: 10 Dec 2026. Repo: ai-blocks-ecom-os. Lives inside the Oracle (PRD 19) as a new tab, "Early signals".

## Why

The owner's ask (10 Dec), in short: a media buyer can't wait 14 to 20 days for enough purchases to judge a new ad. Find which
early numbers (the first few days) explain the ad's later ROAS, POAS, profit or revenue, so directionally right calls can be made
before purchases are statistically significant. Run it for the whole account and per format (video, static image, carousel,
catalog), with single-variable and multiple regressions, and show the best one, two and three signals together.

## The question, stated exactly

For every ad that has spent:

- **Early window**: the ad's first N days with spend (N = 3, 5 or 7; default 3), counted from its first day with spend.
- **Outcome window**: the next H days after the early window (H = 14 or 28; default 28). The early days are never part of the
  outcome, so the analysis cannot "predict" an outcome with itself.
- **Question**: which early-window numbers, alone or two or three together, best explain the outcome-window target, across ads?

Targets (dropdown):

| id | Target | Unit of analysis | Note |
|---|---|---|---|
| `roas` | ROAS in the outcome window (Meta purchase value / spend) | log(ROAS + 0.1), spend-weighted | default |
| `poas` | POAS = gross profit / ad spend = ROAS / break-even ROAS | same as ROAS | With one margin per brand, POAS ranks ads exactly like ROAS; the screen says so in the (i). |
| `profit` | Profit after ads (₹) = value / break-even ROAS − spend | signed log, unweighted | Scale matters: bigger ads make or lose more. |
| `revenue` | Revenue (₹) in the outcome window | log(1 + ₹), unweighted | |
| `purchases` | Purchases in the outcome window | log(1 + n), unweighted | |
| `beat_be` | Did the outcome window beat break-even ROAS? (yes/no) | linear probability, spend-weighted | Reported as a hit rate. |

Break-even ROAS comes from `core.engine.ad_analytics.breakeven(root)`. Without one, `poas`, `profit` and `beat_be` are not offered.

## Early signals (features)

Computed from early-window sums (never averages of daily ratios). Each is shown with a plain name.

| id | Plain name | Formula | Segments |
|---|---|---|---|
| `ctr` | Click-through rate | link clicks / impressions | all |
| `cpm` | Cost per 1,000 views | spend / impressions × 1000 | all |
| `cpc` | Cost per click | spend / link clicks | all |
| `lpv_rate` | Clicks that loaded the page | landing page views / link clicks | all |
| `cost_per_lpv` | Cost per page view | spend / landing page views | all |
| `atc_rate` | Page views that added to cart | add to cart / landing page views | all |
| `cost_per_atc` | Cost per add to cart | spend / add to cart | all |
| `atc_per_1k` | Adds to cart per 1,000 views | add to cart / impressions × 1000 | all |
| `ic_rate` | Carts that started checkout | initiate checkout / add to cart | all |
| `cost_per_ic` | Cost per checkout started | spend / initiate checkout | all |
| `frequency` | Times each person saw it | impressions / reach (early window) | all |
| `early_roas` | ROAS in the early window | value / spend | all (often 0: it is the thing we can't wait for) |
| `hook_rate` | Video starts per view | video plays / impressions | video |
| `hold_rate` | Watched to the end (ThruPlay) per view | thruplays / impressions | video |
| `avg_watch_s` | Average watch time (seconds) | spend-weighted mean of daily avg watch time | video |
| `sale_share` | Share of early days that were sale days | promo days / early days | control, all |

Rules:

- A ratio with a zero denominator is missing for that ad (not 0). Costs per event with zero events are missing.
- Skewed features (all costs, CPM, rates near 0) are log-transformed before fitting; the screen shows them in their own units.
- A feature is used in a segment only if at least 70% of that segment's ads have it.
- `sale_share` is a control: it may appear in a combination but is never sold as "a signal to watch".

## Which ads count

- Early-window spend at least `min_early_spend` (default: max(₹300, 0.2 × the brand's median ad's daily spend)).
- Outcome-window spend at least `min_outcome_spend` (default: max(₹1,000, 1 × AOV ÷ break-even ROAS)) so the outcome is not noise.
- The ad's first spend day is at least N + H days before the last day in the data (so the outcome window is complete).
- Segments with fewer than 25 qualifying ads are listed but marked "too few ads to say" and not fitted.

## Segments (dropdown)

From `main.meta_creatives` (or `meta/creatives.csv`): `format` and `product_set_id`.

| id | Label | Rule |
|---|---|---|
| `all` | All ads | everything |
| `video` | Video ads | format = video |
| `static` | Static image ads | format = single_image |
| `carousel` | Carousel ads | format = carousel |
| `catalog` | Catalog (DPA) ads | format = catalog_dpa or product_set_id set |
| `dynamic` | Dynamic creative ads | format = dynamic_creative |

Also a campaign filter: optional `campaign_ids` (comma-separated) to run on chosen campaigns only.

## The analysis

1. **Single signals.** For each feature: spend-weighted OLS of the transformed target on the transformed feature. Report the
   coefficient sign ("higher is better" or "lower is better"), R², cross-validated R² (5-fold, fixed seed), Spearman rank
   correlation, p-value (t-test on the slope), and n.
2. **Best combinations.** Exhaustive search over all 1-, 2- and 3-feature sets (about 600 fits). Score = cross-validated R²
   (5-fold, same folds for every set). Skip sets where two members correlate above 0.85 (they say the same thing). Report the top
   5 per size with standardized coefficients, p-values, in-sample R², adjusted R², CV R², and the largest VIF.
   The headline is the best set whose CV R² beats the best smaller set by at least 0.02; otherwise the smaller set wins
   ("simpler, nearly as good").
3. **What to watch (thresholds).** For the top 3 single signals (excluding controls): split ads into quartiles of the signal and
   report, per quartile, the signal range, ads, median outcome ROAS, and % of ads that beat break-even. Then one plain line each,
   for example: "Cost per add to cart under ₹420 in the first 3 days: 61% of these ads beat break-even later, against 18% above ₹1,100."
4. **Honesty.** Everything is association, not proof. CV R² is the number quoted, never in-sample R². If the best CV R² is under
   0.05, the headline says no early number reliably predicts the target in this segment. These notes go in the (i), not as
   caveat lines on the page (owner's rule).
5. **Compare segments.** One small table: per segment, n, best single signal and its CV R², best set and its CV R².

Pure numpy (no scipy or statsmodels in the app). The t-distribution p-value uses the regularized incomplete beta function.

## API contract (both tickets build against this)

`GET /api/desk/oracle/early-signals?segment=all&target=roas&window=3&horizon=28&campaign_ids=`

Read only, no pulls, no AI. Cached in `outputs/oracle/early_signals/<key>.json`, keyed by params + the warehouse file's mtime
and size. `nocache` (route attribute) is false; `?fresh=1` recomputes.

```json
{
  "ok": true,
  "params": {"segment": "video", "target": "roas", "window": 3, "horizon": 28, "campaign_ids": []},
  "options": {
    "segments": [{"id": "all", "label": "All ads", "ads": 412, "enough": true}],
    "targets": [{"id": "roas", "label": "ROAS", "note": "..."}],
    "windows": [3, 5, 7], "horizons": [14, 28]
  },
  "data": {"first_day": "2023-11-01", "last_day": "2026-12-09", "ads_seen": 1214, "ads_used": 412,
           "breakeven_roas": 5.8, "min_early_spend": 300, "min_outcome_spend": 1000,
           "excluded": {"too_little_early_spend": 300, "too_little_outcome_spend": 250, "outcome_window_not_complete": 40, "other_segment": 212}},
  "headline": {"text": "In the first 3 days of a video ad, watch cost per add to cart, click-through rate and video starts per view. Together they explain 31% of which ads earn a higher ROAS over the next 28 days.",
               "features": ["cost_per_atc", "ctr", "hook_rate"], "cv_r2": 0.31, "strength": "moderate"},
  "watch": [{"feature": "cost_per_atc", "label": "Cost per add to cart", "better": "lower", "unit": "inr",
             "good_below": 420, "bad_above": 1100,
             "line": "Cost per add to cart under ₹420 in the first 3 days: 61% of these ads beat break-even later, against 18% above ₹1,100.",
             "quartiles": [{"q": 1, "lo": 90, "hi": 420, "ads": 103, "median_outcome_roas": 6.4, "beat_be_share": 0.61}]}],
  "singles": [{"feature": "cost_per_atc", "label": "Cost per add to cart", "better": "lower", "unit": "inr",
               "r2": 0.19, "cv_r2": 0.17, "spearman": -0.44, "p": 0.0001, "n": 398, "coef": -0.52, "control": false}],
  "combos": {"1": [{"features": ["cost_per_atc"], "cv_r2": 0.17, "r2": 0.19, "adj_r2": 0.188, "n": 398, "max_vif": 1.0,
                    "terms": [{"feature": "cost_per_atc", "std_coef": -0.44, "p": 0.0001}]}],
             "2": [], "3": []},
  "scatter": {"feature": "cost_per_atc", "label": "Cost per add to cart", "unit": "inr",
              "points": [{"ad_id": "123", "ad_name": "...", "x": 380.0, "y": 5.2, "spend": 12000, "beat_be": true}]},
  "compare": [{"segment": "video", "label": "Video ads", "ads": 412, "best_single": "cost_per_atc", "best_single_cv_r2": 0.17,
               "best_set": ["cost_per_atc", "ctr", "hook_rate"], "best_set_cv_r2": 0.31}],
  "how": "Plain explanation of method, for the (i) popups.",
  "computed_at": "2026-12-10T16:00:00", "seconds": 1.2
}
```

When a segment has too few ads: `"ok": true`, `"headline": {"text": "Only 12 catalog ads qualify; at least 25 are needed.", "features": [], "cv_r2": null, "strength": "none"}`,
empty `singles`, `combos`, `watch`, and `scatter: null`. `compare` is always filled for every segment with enough ads.

Strength words: CV R² ≥ 0.30 "strong", ≥ 0.15 "moderate", ≥ 0.05 "weak", else "none".

`unit` is one of `inr`, `pct` (a 0..1 share shown as %), `x` (a ratio such as ROAS or frequency), `s` (seconds), `n` (a count per
1,000). The screen formats by unit.

## The screen: Oracle, tab "Early signals"

Same look as the rest of the console (Linear direction, kit.js components; no caveat lines on the page, explanations in (i)).

1. Controls row: Segment (with ad counts; segments without enough ads disabled), Target, First days (3 / 5 / 7),
   Judged over (next 14 / 28 days).
2. Metric header (`K.takeaway`): ads used, best set CV R² (as "explains 31%"), the strength word as the status label,
   break-even ROAS. `say` carries the headline sentence (shown in the (i)).
3. Headline card: the headline sentence, large, plus the three signals as chips with "lower is better" / "higher is better".
4. "Watch these in the first N days" card: one row per watched signal: the plain line, and a small quartile bar chart
   (bar = % beat break-even per quartile, label = range).
5. "Best combinations" card: three columns (1, 2, 3 signals), top 5 each: signals, "explains X%" (CV R²), and the standardized
   coefficients as small ▲/▼ bars.
6. "Every signal on its own" table: signal, better (▲ higher / ▼ lower), explains (CV R²), rank correlation, p-value (as
   "clear" < 0.01, "likely" < 0.05, "unclear"), ads. Sortable.
7. Scatter: the top signal (x) against outcome ROAS (y, log scale), dot size by spend, dot colour by beat break-even;
   horizontal line at break-even ROAS. Hover shows the ad name.
8. "Compare formats" table: the `compare` rows; clicking a row switches the segment.

Loading: one request per control change; a skeleton while loading; errors in the standard empty state.

## Tickets

| # | Ticket | Owner | Files |
|---|---|---|---|
| T1 | Engine: dataset (early and outcome windows per ad, segments, filters), features, transforms | engine agent | `core/oracle/early_signals.py` |
| T2 | Engine: stats (weighted OLS, p-values via incomplete beta, 5-fold CV, VIF, best-subset search, quartile thresholds, headline) | engine agent | same file |
| T3 | Route + cache + CLI (`python -m core.oracle early <brand> [--segment ...]`) | engine agent | `core/console/oracle_routes.py`, `core/oracle/__main__.py` |
| T4 | Engine tests on synthetic data with a planted signal (the planted feature must come first; noise features must not) | engine agent | `core/test/test_early_signals.py` |
| T5 | Screen: the "Early signals" tab in the Oracle | screen agent | `core/console/ui/screens/oracle.js`, `oracle.css` |
| T6 | Screen tests (node --check, the tab is registered, no pulls on open, renders the fixture) | screen agent | `core/test/test_oracle_screen.py` or the existing UI test |
| T7 | Integration: run on both pilot brands, read the results for sense, end-to-end in the browser, full suite, build | lead | — |

## Done means

- The tab opens in the Oracle with the four controls, and every segment with enough ads gives a result in under 5 seconds cold
  (cached after).
- On a synthetic panel with a planted signal, that signal ranks first single and is in the best set; pure-noise features have CV R² ≤ 0.02.
- The run on the pilot brands reads sensibly (signs match funnel logic: lower cost per add to cart better, and so on), and the
  headline numbers match a hand check of one segment.
- No AI calls, no pulls, no made-up numbers. Full test suite passes. App rebuilt.

## Addendum (10 Dec): Basic and Advanced views, and ads, ad sets or campaigns

The owner asked for plain correlations rather than "share explained": which early numbers (CPM, CPC, CTR, hook and
watch rates, cost per add to cart and so on) go with a better or worse result later, so an ad, ad set or campaign
can be judged before it burns money. The tab now opens on **Basic**; the fitted view above moved to **Advanced**.

- **Judge**: ads, ad sets or campaigns (`level=ad|adset|campaign`), each from its own first day with spend. An ad set
  or campaign takes the format of its ad with the most spend, so the format segments still work.
- **Links**: Spearman rank correlation of every early number with the later result on its own scale (ROAS, POAS,
  profit, revenue, purchases, or beat break-even), its p-value, and a word: strong 0.4+, moderate 0.25+, weak 0.1+,
  only if p < 0.05. Costs that rise with a better result (CPM, CPC) carry a short "why?" note.
- **Quarters**: four equal groups on the number; each shows the share that ended above the typical (median) unit.
- **Red flags**: up to 4 numbers known before any sale (not early ROAS), strongest first, skipping any whose rank
  correlation with a stronger one is above 0.7. A flag is landing in the worst quarter. Buckets of 0, 1, 2, 3+ flags
  show the share above typical. The whole recipe is re-built on the oldest 70% of units and checked on the newest
  30%; "held" means units with 2+ flags did at least 10 points worse there too.
- **New units to check**: units that started in the last window + 7 days and still spent on the last day or the day
  before, with their flags so far and the past odds for that many flags. Read only: nothing is paused.
- **Compare formats**: the rank correlation of every number for every format with enough units.
- Payload: `basic` = {enough, units, target, headline, correlations, flags {rule, buckets, line, check}, new, dots,
  compare, how}. Cache key carries a schema number so answers from an older build are never served.
- Not in the data yet: 25%/50% video watch rates (Meta's video_p25/p50 fields are not pulled). Hook rate uses
  3-second views where Meta gives them, else video plays.
