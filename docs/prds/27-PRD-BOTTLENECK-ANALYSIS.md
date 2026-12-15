# PRD 27: Bottleneck analysis

Status: building, 15 Dec 2026. Branch `claude/bottleneck-analysis`. Owner: Kevin.
Visual version of this PRD (mockups and the tree): see the artifact link in the release note.

## 1. The problem

Revenue is down 12% and there is a meeting on Monday. Most people panic, change the ads, make 60 suggestions, and none of them fix the real cause. Revenue is a symptom. Something moved first, then revenue fell.

The fix is a fixed method that walks from revenue down a tree of formulas to the one lever that moved, names the likely causes, tries to kill each one, and then changes one thing with a clear time to see it work.

## 2. Who it is for and the job

- A founder or marketing manager on Monday morning: "Why did revenue fall last week, and what is the one thing we should fix?"
- An agency media buyer who has to explain a drop to a client with numbers, not guesses ("it's always creative").

Done means: in under a minute the screen says which lever moved, how much of the change it explains, whether it is seasonal, which customer type it hit, the three likely causes with each one checked, and the one fix with a date to judge it.

## 3. The method (from the source, step by step)

| Step | What the screen does | Why |
|---|---|---|
| 1. Revenue equation | Net sales = gross sales − discounts − returns − tax + shipping charged. Revenue = sessions × conversion rate × order value. Shows which line moved. | Net sales can fall with sessions, CVR and AOV all flat: returns spiked, a discount code spread, or more sales came from a taxed region. |
| 2. New vs returning | Splits the change into new-customer and returning-customer revenue. | Returning drops point to email and owned channels; new drops point to paid and cold traffic. |
| 3. Seasonal or structural | Compares the same week last year. Marks a move as seasonal, structural, or both (seasonal but worse than last year). | Do not "fix" a normal seasonal swing; do not write off a real problem as seasonality. |
| 4. Walk the tree | Opens the moved metric into its own formula, finds which part moved, and keeps going to a leaf. | A good strategist sees the one straight line through 600 trees. |
| 5. Three hypotheses | At the leaf, names up to three likely causes from a fixed library. | There is rarely one guaranteed reason. |
| 6. Try to kill them | Runs a data check on each hypothesis: Killed, Holds, or Can't check (with what data is missing). | Present the survivor, not a list of guesses. |
| 7. Fix + time to fix | Proposes the fix and the expected time to see revenue respond (instant, days, weeks). | Without a time, people give up on a fix too early and try the next thing. |
| 8. One change at a time | "Track this fix" logs one change with a check date; the screen shows it until the date passes and then re-runs the tree. | Changing two things at once means you never learn which worked. |

## 4. The tree (formulas the engine walks)

```
Net sales                       = gross sales − discounts − returns − tax + shipping charged
└─ Gross sales (revenue)        = sessions × conversion rate × order value
   ├─ Sessions                  = real sessions + bot sessions
   │  └─ by source              = Meta + Google + email + direct + organic + other
   │     └─ Meta clicks         = spend ÷ CPC
   │        ├─ Spend            (pulled spend?  → which campaigns, why: efficiency, frequency)
   │        └─ CPC              = CPM ÷ CTR
   │           ├─ CPM           leaves: targeting, objective, ad quality, frequency and fatigue (ads launched)
   │           └─ CTR           leaves: creative fatigue, hook, offer
   ├─ Conversion rate           = funnel: click → landing view → product view → add to cart → checkout → purchase
   │  └─ by page / product / platform (always name one)
   │     leaves: site or offer change, landing page mix, ad-to-page match, stock and size breaks, competitor price
   └─ Order value               = units per order × average unit price × (1 − discount rate) × (1 − return rate) + shipping
      ├─ Units per order        leaves: bundle offer, cross-sell, landing page, stock-out of add-on items
      ├─ Average unit price     leaves: price change or markdown, product mix
      └─ Order value histogram  which price band lost orders, and what is in those baskets
```

How each level picks the branch: every node is a formula, so the change splits exactly.

- Products (sessions × CVR × AOV): log split. Share of a part = ln(now/before) of that part ÷ ln(now/before) of revenue. The parts add up to 100%.
- Net sales lines: net sales = gross sales × (1 − discount rate − return rate − tax rate + shipping rate). The log split first divides the change between gross sales and the kept share; the kept share then splits by how much each rate moved. So a discount line only shows as a drag when the discount rate rose, not when discounts grew with sales.
- Sums (sources): each part's money change ÷ the total change.
- No GA4 sessions: gross sales = orders × order value, and orders = Meta link clicks × orders per Meta click.
- Ratios down a funnel: each step's rate change, as a log share of the end-to-end rate.

The path picks the part with the biggest share in the direction of the change. A part under 15% of the change never becomes the path.

## 5. Loops to warn about

- CVR falls → Meta expects fewer purchases → CPM up → CPC up → fewer sessions (over 90 to 120 days).
- CVR falls → profit falls → spend is pulled → fewer sessions → revenue falls further.
- Real case from the source: size curves broke → CVR fell → spend pulled → sessions fell → the agency blamed creative → more creative spend → unprofitable.

When the tree finds sessions down because spend was pulled, and CVR also fell earlier, the screen says "this may be a loop: check CVR first".

## 6. Data cautions the screen shows (behind an (i))

- Shopify order value leaves out shipping charged; we add it back.
- Shopify changed how sessions are counted (multi-device); compare periods on the same side of the change.
- Bot traffic inflates sessions and sinks CVR, in either period. A "down" week may be a normal week after a bot week.

## 7. The screen

One place in the sidebar: **Bottleneck** (standalone, under Board). One tab: Bottleneck analysis.

Top to bottom, progressive disclosure:

1. **Answer line + 4 numbers**: "Net sales fell 12% vs the week before. Conversion rate explains 71%. Returning customers. Not seasonal." Numbers: net sales, sessions, conversion rate, order value, each with its change.
2. **Controls (only two)**: compare (last 7 days vs 7 before, last 30 vs 30 before, vs same week last year) and customers (all, new, returning).
3. **The tree**: Net sales at the left, children to the right. Each node: name, value, change, share of the change. The path to the bottleneck is drawn in ink; other nodes are faded. Click any node to open its children. Nothing else is shown until clicked.
4. **Bottleneck card**: the leaf, its evidence (one small chart: this period vs the last, plus last year), three hypotheses each with Killed / Holds / Can't check and the reason, the fix, and the time to fix.
5. **Track this fix** (one button): logs the change with its check date. A small "Fix in progress" line then sits at the top until the date passes.
6. **Seasonal check** sits inside each node's (i): this year's change vs the same weeks last year.
7. A "How it works" drawer with the 8 steps.

Design rules (PRD 26): path title, no pill rows, two dropdowns, one primary action, no jumping, explanations behind (i), green/red only for money up/down.

## 8. Tickets

| # | Ticket | Owner |
|---|---|---|
| T1 | Engine: period windows, net sales bridge, revenue equation, new vs returning, YoY | engine |
| T2 | Engine: sessions branch (bot check, sources, Meta clicks, spend, CPC, CPM, CTR, ads launched) | engine |
| T3 | Engine: conversion branch (funnel steps, page / product / platform split) | engine |
| T4 | Engine: order value branch (UPT, AUR, discount, returns, shipping, histogram, product mix) | engine |
| T5 | Engine: hypothesis library, kill checks, fixes and time to fix, loop warning | engine |
| T6 | Route `GET /api/desk/bottleneck?compare=&customers=` and `POST /api/desk/bottleneck/track` | console |
| T7 | Screen: answer line, numbers, tree, bottleneck card, track-this-fix, drawer | UI |
| T8 | Nav entry, guide section, tests (engine unit, route, UI smoke) | console |
| T9 | Release: GitHub main, 8767 console restart, desktop app rebuild | release |
| T10 | Deck sync with the deck session | release |

## 9. Out of scope for v1

- Google Trends and weather checks (named as "can't check" with the reason).
- Competitor price checks (named as "can't check").
- Writing changes to Meta or the store. The screen only diagnoses; a fix goes to the Board like every other proposal.
