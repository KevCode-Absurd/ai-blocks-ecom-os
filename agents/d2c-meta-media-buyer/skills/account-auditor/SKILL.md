---
name: account-auditor
description: Audit account structure, budget fragmentation, learning phase, creative volume, frequency and wasted spend against the brand's spend tier, with the rupee impact of each leak.
---

# account-auditor

**Job:** a ranked list of leaks, each with rupees at stake and the card or rule behind it.

## Run
`scripts/audit_checks.py <workspace>` writes `outputs/account-auditor/audit.json`, one row per check:
- **Fragmentation**: active ad sets vs `floor(weekly budget / (target CPA x 50))` (an ad set needs about 50 conversions a week to leave learning).
- **Spend concentration**: share of spend in the top 1/3/5 ads; how many ads ever got real spend.
- **Creative volume**: new ads launched per month vs what the spend tier needs.
- **Frequency and CPM** trend by month.
- **Wasted spend**: ads that spent at least 1.5x target CPA with zero purchases; campaigns below 1.0 POAS for 3+ months.
- **Objective fit**: campaigns not optimising for purchases.
- **ROAS traps** from data-analyst.

`scripts/blindspots.py <workspace>` writes `outputs/account-auditor/blindspots.json`: the questions a rupee-only read never
asks. Each check is flag, ok or unknown, with what it found, why it matters and what would settle it. It runs weekly and in the
daily run.
- **Buyers vs rupees**: orders, units, new customers and Meta purchases over rolling 12-month windows next to revenue and ROAS.
  With a cost index (`inputs/cost_index_*`), revenue and ROAS are also given at today's price level, because a metal or
  commodity rally lifts rupees while buyers fall.
- **Entry price**: share of items sold under the old entry price point.
- **Product lines**: each line's margin after order costs, its own break-even ROAS, and the spend and ROAS of campaigns
  named after it. It flags high-margin lines with no spend and lines whose campaigns run below their own break-even.
- **Incrementality**: whether any holdout or lift test has been read out (`experiments` table).
- **Existing customers**: repeat buyers' share of sales, and how many live ad sets exclude customers or purchasers.
- **View-through**: whether purchases counted from views alone are measured.
- **Audience sizes**: pixel audiences far smaller than the account's monthly reach (masked size, or a pixel that is not
  filling them).
- **Tracking tags**: share of store orders with a UTM source. Without it, campaigns are judged at the store's average margin.
- **Payment mix**: cash-on-delivery share now vs a year earlier.
- **Stated numbers**: break-even ROAS written in `brand_brain/*.md`, and `target_roas` in brand_brain.json, vs the
  computed break-even. A section marked superseded is skipped.
- **Goal floor**: a goal with no profit floor while its own replay loses gross profit.

Quote blindspot flags before the top leaks when they bear on the question (rules.md 32).

## Use the cards
Pull the brand-filtered cards for each check and cite them by id. Cards that do not fit the brand's spend tier are already filtered out; do not reach for advice meant for a bigger account.

## What you write
Top 5 leaks, each with: what, rupees per month, evidence (numbers from audit.json), the fix, and the card or rule id. Then one line per area (tracking, structure, creative, budget, offers).
