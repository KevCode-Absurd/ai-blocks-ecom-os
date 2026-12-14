---
name: paid-ads-health-score
description: "Score an online store's paid ads accounts (Meta, Google, TikTok) from 0 to 100 with a letter grade, from plain CSV exports and screenshots, no API needed. Five areas (tracking, money, structure, creative, audiences) are scored with pass, partial or fail checks tied to evidence; critical failures are shown as blockers, unknowns lower coverage instead of the score, and several platforms roll up by spend share. The score is withheld until gross profit per purchase can be computed and capped when tracking is broken. Returns blockers, quick wins ranked by points per minute with the projected score after them, and a tiered plan the owner approves. Use monthly or when taking over accounts."
---

# Paid ads health score for a store

**You get:** a 0 to 100 health score with a letter grade for Meta, Google and TikTok, area and check tables tied to evidence, and an action plan with owners and access levels.

A score is useful when it moves for the right reasons and cannot be gamed by tidy settings. This one is gated on the store's own profit, capped by tracking truth, and every point traces to a row in an export. For the full Meta investigation behind a low score, hand over to `store-meta-audit`.

## When to use

- Monthly check across all paid channels, to see whether things are improving.
- Taking over a store's ad accounts and needing one clear view in a day.
- After a round of fixes, to show what moved.
- The owner asks "how healthy are our ads?" and wants one number with reasons.

## Not for

- A deep Meta audit with money at stake per finding: use `store-meta-audit`.
- Why results changed this week: use `store-results-drop-diagnosis`.
- Daily alerts: use `ad-early-warning-watch`.
- Pixel and Conversions API repair: use `store-meta-capi`.

## What you need

**Required (plain exports work)**

- Shopify order export, last 60 days: Created at, Name, Total, Discount amount, Shipping, Lineitem sku, Lineitem quantity, Customer ID or email, Financial status, Cancelled at.
- Costs per SKU (product, shipping, payment fees, pick-pack, return rate) or gross profit per purchase.
- Meta export, last 30 days, ad level, plus the prior 4 weeks for baselines: campaign, ad set, ad, delivery, spend, impressions, reach, frequency, CPM, CTR (link), 3-second video plays, purchases, purchase value, cost per purchase, attribution setting.
- Screenshots: Events Manager overview and purchase event (match quality, deduplication, server events); exclusions on prospecting ad sets.

**Optional**

- Google Ads campaign, conversion action (primary or secondary, source) and search terms reports; TikTok campaign export; stock by SKU; customer list size and match rate.

**Missing input:** score what you can; unknown checks drop out and coverage falls. Under 70% coverage the score is provisional, with the missing inputs listed at the top.

**Access.** Level 1, read (exports, or read-only connector access the owner grants). Fixes need level 2 or 3 and a yes per change.

## Before you start: the gates

1. **Money gate.** Gross profit per purchase can be computed: price after discount minus product cost, shipping, fees, pick-pack and returns. Fail: withhold the score; score tracking only and make "get costs" the first action.
2. **Tracking cap.** If tracking scores under half its points, the overall grade is capped at D; data comes before structure and creative.
3. **Confidence.** Lower confidence and say so if the account is under 14 days old or a major change landed in the window (new site, new pixel, big launch).
4. **Cash and capacity.** The plan only includes fixes the owner can pay for and staff this month; the rest moves to a later tier.

## Steps

### 1. Compute the money frame

Gross profit per purchase per hero SKU; break-even cost per purchase (equal to it); new-customer orders, spend and acquisition cost from Shopify. For stores with pay on delivery or many refused deliveries, count delivered orders and subtract failed-delivery and return losses (practitioner default: the store's own failed-delivery rate).

### 2. Score each check

Pass earns full points, partial half, fail zero. Unknowns are left out of both earned and possible points. A fail marked **critical** is listed as a blocker even if the total looks fine. Record evidence: file, row, number.

**Tracking (30)**

| Check | Pts | Pass when |
|---|---|---|
| Meta purchases vs Shopify paid-social orders (critical) | 8 | Within about 20% over 30 days (practitioner default, test it) |
| Reporting window | 4 | Read on 7-day click or 7-day click plus 1-day engaged view; view-through can be 30 to 50% of reported return |
| Purchase event with value and currency | 4 | Both present |
| Server events, deduplication, test codes (critical) | 5 | Browser and server events share an event ID; no test code in a live tag |
| Google primary conversion (critical) | 5 | One primary purchase action from the store tag, not GA4 import |
| Google leaks | 4 | No Display in Search, no auto-apply, no broad match on Maximize Clicks |

**Money (20)**

| Check | Pts | Pass when |
|---|---|---|
| First-order gross profit / acquisition cost (critical) | 8 | 2 or more; partial 1 to 2; fail under 1 |
| New-customer revenue tracked | 4 | Owner reads new-customer revenue per ad spend |
| Spend matches stock | 4 | No SKU below reorder lead-time cover gets prospecting |
| Spend matches profit | 4 | Campaigns split where products' profit and cost per purchase differ widely |

**Structure (15)**

| Check | Pts | Pass when |
|---|---|---|
| Learning | 5 | Most spend sits near Meta's about 50 optimisation events in 7 days; partial if over a third is Learning limited |
| Campaign count | 5 | Campaigns exist for business reasons (country, category), not spend levels; one is fine |
| Google build | 5 | Search and Shopping first; Performance Max after about 100 purchases; brand 3 to 8% of spend, never over 10%; search terms reviewed and negatives added this month |

**Creative (20)**

| Check | Pts | Pass when |
|---|---|---|
| Distinct concepts | 4 | Enough winning concepts for the spend band |
| Spend concentration | 4 | No single concept above about 80% of spend |
| Fatigue | 4 | Cold ad frequency at or under 2, and link CTR on top ads no more than about 25% below each ad's own 4-week level (practitioner default) |
| New concepts and hit rate | 4 | A new concept in the last 30 days; hit rate tracked |
| Placement fit | 4 | Vertical 9:16 and 4:5 versions for top ads; video hook rate tracked |

**Audiences (15)**

| Check | Pts | Pass when |
|---|---|---|
| Customer exclusion | 5 | Existing customers excluded from prospecting |
| Customer frequency | 5 | Under about 7 per 30 days |
| Catalog ad share | 5 | Catalog and retargeting well below the about 70% of spend often found |

### 3. Total, grade, coverage, roll-up

Score = earned / possible x 100. Grades (practitioner default): A 85 and over, B 70 to 84, C 55 to 69, D 40 to 54, F under 40. Apply the tracking cap. Coverage = possible points / 100. With several platforms, score each and combine by spend share (60% Meta at 70 and 40% Google at 80 gives 74).

### 4. Rank the work

- **Blockers:** every critical fail, first.
- **Quick wins:** fixes under about 30 minutes that do not restart learning (exclusions, attribution column, test code removal, Display off). Rank by points regained per minute and show the projected score after them. Quick wins rarely lift a weak account far; say what the bigger work is.
- **Tiers:** this week (tracking and money), next two to four weeks (structure and audiences), this quarter (creative supply).

Each item: what changes, evidence, expected effect in money where possible, risk, owner, access level. Prefer targeted fixes over rebuilding; restructures reset learning.

### 5. Track over time

Save the check table with the date. Next month show the score change and which checks moved; a rise that came only from coverage is labelled so.

### 6. Name the one bottleneck behind the score

A score says how healthy the account is; the owner also needs the one thing holding growth back. After the roll-up:

- **Trend table first.** By month, for 24 months where the store has them: ad spend, new customers, cost per new customer, average order value, first-order gross profit (order value x that month's margin, never one flat margin) and first-order gross profit / cost per new customer. Read the ratio as one agency reads it: under 1 loses money on the first order; 1 to 2 is workable but needs repeat buying before scaling; 2 to 3 is the scale zone; over 3 may be leaving growth on the table.
- **Platforms alone cannot be judged.** With only platform exports and no store orders, write "MISSING: store numbers" and give no bottleneck.
- **Drill top down:** revenue, then new-customer volume or cost, then channel, campaign, ad set, ad. Stop at the first level where one number explains the change, with one piece of evidence.
- **Name one constraint** in this order: data (acquisition MER does not reconcile with platform ROAS; spend leaking to existing customers), then structure (campaigns without a one-sentence purpose, no test path), then creative. When creative is the constraint, say which one: volume (too few new ads), diversity (too few distinct concepts) or quality (hooks and scripts lose).
- **Size gate.** Under about 1 million a year in revenue, judge data and structure only; skip the creative split and the retention read.
- **Retention read** for larger stores: cohort gross profit at day 90, 180 and 365 against the store's own earlier cohorts, not a benchmark.
- **Coverage bands:** a platform score with under 60% of its check weight judged is not shown; 60 to 79% is provisional; 80% or more is graded. Never add conversions read on different windows (Meta 7-day and Google 30-day) into one total.

## Checks before you hand it over

1. The money gate passed, or the score is withheld with the reason.
2. Every point has file, row and number; unknowns excluded, coverage shown.
3. Critical fails appear as blockers; the tracking cap was applied where due.
4. Weights add to 100 and the arithmetic was rechecked by script.
5. Quick wins show minutes, points and the projected score.
6. Every action states its access level; nothing changes without a yes.
7. A plain settings checklist would not beat it: it reflects profit and tracking truth.
8. The hand-over names one bottleneck with one piece of evidence and the fix order data, then structure, then creative.
9. The monthly trend uses each month's own margin.

## Output

1. **One-screen summary:** score, grade, coverage, confidence, blockers, three quick wins, projected score.
2. **Area table:** area, earned, possible, percent; platform roll-up if several.
3. **Check table:** area, check, points, result, evidence.
4. **Action plan:** tier, action, evidence, expected effect, risk, minutes, owner, access level.
5. **Trend line** from month two; **hand-offs** to `store-meta-audit`, `store-meta-capi` or `store-meta-budget`.

## Common mistakes

- **Scoring an account whose profit is unknown.** Gate 1 withholds the score.
- **A good grade on broken tracking.** Gate 2 caps it; blockers show first.
- **Counting unknowns as fails.** Step 2 leaves them out and shows coverage.
- **Format quotas as health.** Checks reward results and fit, not a share of carousels.
- **Rebuilding everything on a low score.** Step 4 makes targeted fixes first.
- **Counting placed but undelivered orders as sales.** Step 1 uses delivered orders.
- **A score with no bottleneck.** The owner acts on one named constraint, not a number.

## Sources

- Gross margin is delivered cost.
- Data, then structure, then creative.
- Report Meta on 7-day click.
- 7-day click plus 1-day engaged view.
- A left-in test code hides conversions.
- One primary purchase action in Google.
- Common Google Ads leaks.
- First-purchase gross profit bands.
- New-customer revenue per ad spend.
- Tie spend to stock cover.
- Split campaigns by product economics.
- Campaigns for business complexity only.
- Performance Max after about 100 purchases.
- Brand spend 3 to 8%, never over 10%.
- Concepts needed by spend band.
- Cap one concept's share.
- Cold frequency above 2 signals fatigue.
- Track creative hit rate.
- Exclusions are hard controls.
- Customer frequency under 7 per 30 days.
- Catalog ads are often overweighted.
- Targeted fixes before rebuilds.
- First-order gross profit to CAC bands.

What makes this skill ours: the score is withheld until gross profit per purchase can be computed and capped when tracking fails; unknowns lower coverage instead of the score; every point carries file, row and number from plain exports across Meta, Google and TikTok; and stores with many failed deliveries are scored on delivered orders.

## Selling in India

Selling in India? Ishita (ishita-india-commerce) owns COD, RTO, quick commerce, Indian marketplaces and GST; hand those parts to her. For COD stores, count delivered orders and subtract RTO losses at the store's own RTO rate before scoring.
