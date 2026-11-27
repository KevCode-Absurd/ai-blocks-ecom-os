---
name: simulator
description: Replays the brand's own history with the pack's base rules, day by day and without hindsight, to show what each rule would have earned or lost, which knobs suit this brand, and what the rules flag today. The agent asks it before proposing a pause, a placement exclusion or a budget pattern. Code in core/sim.
---

# simulator

**Job:** tell the agent and the owner, with the brand's own numbers, whether a rule has earned its keep before
anyone acts on it.

## When to call it
- Every morning before the daily run proposes anything: `python -m core.sim agent <brand> now` (cached per data day).
  The daily run puts each rule's replay record on its approval cards.
- Before proposing a knob change or a new rule for a brand: `python -m core.sim agent <brand> whatif --rule <rule>
  --knobs '<json>' --test-from <date>`.
- When the owner asks "what would X have saved": `python -m core.sim run <brand> --test-from <date>` or the picker page
  `python -m core.sim serve <brand>` (http://127.0.0.1:8766).

## What it replays
- Campaigns, ad sets, ads and placements, day by day, from the warehouse. Ad x day and campaign x placement x day
  come from a one-time backfill (one connector call per month, as far back as Meta keeps), then a nightly top-up of
  the last 7 days (`python -m core.pack sync <brand> --plan`). Nothing is pulled twice.
- The pack's pause rule (`below_bar`): pause under the lower of break-even ROAS and 0.75x the account's own 7-day
  ROAS, over 14 days, from day 14; plus no purchase after 3x target CPA. The old break-even rule and the
  account-baseline rule stay in the replay for comparison.
- Placements never include Facebook or Instagram feed, and only one under 15% of account spend may be excluded.
  Meta credits sales to placements by its own attribution, which undercounts Reels and Stories that assist a later
  sale: test a large exclusion with a Meta A/B test before making it.

## How to read it
- **Recommend**: the rule made money in the replay over the last 12 months, at least as much as the pack defaults.
  Lean on it.
- **Recommend, keep the defaults**: it made money, and the pack defaults beat the learner's monthly picks. The agent
  uses the defaults.
- **Not yet**: the early-read model has not passed its own held-out test this month.
- **Avoid**: it lost money in the replay. Do not use it to justify a ticket for this brand. If a hard or baseline rule
  still raises the ticket, say on the card that the replay disagrees, and why.
- Two ways to count paused money: **moved** (the budget goes to the rest of the account at its ROAS that day, x 0.8) and
  **cut** (not spent). When account ROAS sits under break-even, cut makes almost every pause look good; state which
  one a number uses.

## The brand's goal (core/sim/goals.py)
- The owner picks what the agent optimises for: revenue, gross profit, ROAS or orders, in a priority order with
  weights, plus floors it may not cross to win (account ROAS never under a share of break-even, gross profit or
  revenue falls at most a set %). Kept in `clients/<brand>/goal.yaml`; the pack default is profit first.
- The goal's rubric scores any outcome: the weighted sum of each metric's change in percent (gross profit's percent is
  of gross profit before ad spend, so a rupee of revenue moved counts the same in both); an outcome past a floor scores
  nothing. The same rubric picks, walk-forward, the pause bar's knobs and whether freed money is moved or not spent.
  A knob leaves today's setting only when it wins by `goals.switch_margin_points` on the months before.
- Test before setting: `python -m core.sim goal <brand> --preset revenue` (or `--priority revenue gross_profit
  --weights 70 30 --max-gp-drop-pct 10`) prints the rubric, the replay against today's rules and every other goal on
  the same months, and writes a downloadable report (`outputs/goals/`). `--set --by <name> --why "..."` adopts it:
  goal.yaml, the knobs in tuning.yaml (inside the pack's ranges), freed-money counting in sim_rules.yaml, a brief in
  `knowledge/goal.md`, and a `goal_set` ledger event. The console's Goals screen does the same.
- On every ticket, say what it does to the goal's metrics in the goal's order (revenue first when revenue leads).
  Tickets are ranked by `goal_points`.
- When the goal-tuned knobs do not beat today's rules on the same months, the verdict keeps today's pause settings;
  the goal still sets freed money, the scale bar and ticket order. Say so.

## What drives the goal: the regression bench (core/sim/bench.py)
- One click, deterministic (numpy, no model): explain ROAS, gross profit, profit per rupee, revenue, orders or cost per
  sale with drivers the owner picks (levers, funnel steps, creative signals, calendar), at campaign weeks, ad weeks or
  account days. Reports R², adjusted R², R² on held-out weeks (the honest one), each driver's share of R², effects
  with 90% ranges, and which effects are firm.
- Video and the click path: hook rate (3-second plays / impressions), hold rate (ThruPlays / 3-second plays),
  watched 25% (per impression), kept to 50% / 75% / the end (of those who reached 25%), average watch time, click
  rate, outbound click rate, click-to-page rate (landing page views / clicks). Meta gives 3-second plays for campaigns
  and ad sets, not single ads: use 'Ad set months' for hook rate and 'watched 25%' as the hook on 'Ad months'. A
  question that uses a video measure is read among video ads only, and the result says what share of spend that is.
- Meta's quality, engagement-rate and conversion-rate rankings exist only for recent days. The sync saves one
  snapshot of the last 7 days each day (`meta/ad_rankings.csv`); `bench.rankings` reads the newest next to each ad's
  sales; they join ad weeks as drivers once about 8 weeks are held. A below-average conversion ranking points at the
  offer, price or page; engagement at the hook; quality at the creative or the page after the click.
- ROAS is CPM, click rate, conversion and order value multiplied together; a model of those parts is flagged as an
  identity. Its shares say which step moves ROAS most, not what causes it.
- Drivers the owner tracks (`knowledge/tracked_drivers.yaml`) are read every day against the 12 weeks before
  (`bench.watch`); mention a tracked driver that moved the wrong way. A finding the owner turns into a rule is an
  authority-1 card with the regression as its evidence.
- A pattern is not a cause. A firm driver with a large share and a positive held-out R² is a candidate for a test
  (experiment manager), not a reason to act on its own.

## Never
- Never change, round or extrapolate a simulator number in prose. Quote it.
- Never call a hindsight-ceiling number something the agent could have earned.
- Never change a rule's knobs because the simulator suggests it. The owner adopts knobs
  (`python -m core.sim adopt <brand> <rule> --by <name>`), which writes the brand's tuning.yaml and logs it.
- Never present scenario gains as additive; rules overlap.
- Never change the brand's goal. The owner sets it, with a reason, after seeing the test.
- Never quote in-sample R² as how well a driver predicts; quote the held-out R².
- Never read a hook or hold effect as true for all ads: it was measured among video ads only.
