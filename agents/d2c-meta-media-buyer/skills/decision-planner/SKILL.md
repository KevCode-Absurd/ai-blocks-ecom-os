---
name: decision-planner
description: Turns findings into ranked Action Tickets (pause, scale, reduce, refresh creative, reallocate, test, hold), each with evidence, a counterfactual from the account's own history, a rollback trigger and a validator verdict. Also writes the lessons the account history teaches.
---

# decision-planner

**Job:** decide what to do this week, and learn from what was done before.

## Run
1. `scripts/history_lessons.py <workspace>` writes `outputs/decision-planner/lessons.json`: past decisions found in the activity log and spend changes (budget jumps, pauses, launches, sale-window ramps), what happened in the following weeks, and the counterfactual (for example "if this ROAS trap had been cut back in month 2, ₹X of gross profit saved").
2. `scripts/decision_replay.py <workspace>` writes `replay_events.csv` and `replay_summary.json`: every budget change, pause and launch in the activity log (Meta keeps about two years), the 7 days before against the 7 days after, with the account-wide change over the same days removed. Each call gets a verdict: scale-up `paid` / `held_but_unprofitable` / `broke`; cut `right_cut` / `cut_a_payer`; pause `right_pause` / `paused_a_winner` plus days late after the kill rule fired and the profit lost meanwhile; launch `paid_back` / `never_paid`. Use it to say which habits cost money, and to set this brand's own rules (how big a step held, how fast pauses must be).
3. `scripts/scenarios.py <workspace>` writes `response_curve.json`, `spend_scenarios.csv`, `sensitivity.csv`, `reallocation.csv`: how much to spend, which assumption moves profit most, and what moving spend between slices is worth. The data fits are reported but not trusted alone (budgets follow demand, which inflates them); decisions use a band of elasticities (0.6 / 0.8 / 1.0) and two incrementality levels, and only a `robust_verdict` that holds across the whole band may drive a ticket. Anything else becomes a lift-test proposal for experiment-manager.
4. `scripts/build_tickets.py <workspace>` writes `outputs/decision-planner/tickets.json`: candidate tickets from rules, each already run through `validators.py`. Campaign pause and scale tickets come from `scripts/pause_rules.py` (rules.md R24): launch window, a week under break-even, sale hold, overdue pauses, two-window scale test. Its verdict for every live campaign is in `outputs/decision-planner/pause_rules.csv`.

## Ticket shape
```json
{"ticket_id": "T-2026-11-20-001", "action": "reduce", "level": "campaign", "entity_id": "...", "entity_name": "...",
 "current_daily_budget": 12000, "proposed_daily_budget": 9600,
 "evidence": {"margin_mode": "POAS_ESTIMATED", "provenance": {"orders": "real"}, "spend": 0, "meta_roas": 0, "poas": 0, "target_cpa": 0},
 "cards": ["MB-BS-0012"], "counterfactual": "...", "confidence": "medium", "risk": "...", "rollback_trigger": "...",
 "validator": {"verdict": "PASS", "checks": []}}
```

## Rules
- A ticket with a validator BLOCK is shown as blocked with the reason; never argue it into PASS.
- Evidence from SIMULATED data cannot become a ticket (rule R16); it becomes a data request instead.
- Autonomy level 1: tickets are proposals only. Level 2: the owner approves, then the deployer prepares a dry-run diff.
- Budget tickets quote the scenario band: "spend less" only when every row of `by_elasticity` says so; the size of a cut is the smallest step the replay shows held (never more than the guardrails).
- Name the lesson from the replay that the ticket applies (for example "your +40% steps broke ROAS in 2 of 3 cases; this is +15%").
- Fewer, bigger tickets: 3-7 a week, ranked by rupees of gross profit at stake.

## Learned from this account
- `scripts/budget_response.py <workspace>`: every past budget change (runs of same-direction changes within 3 days count as one), ROAS in the 3 and 7 days after against the week before, net of the rest of the account and of the usual fall after a lucky week, pooled by step band. `budget_summary.json` holds the learned step; the pause rules use it when firm, never above R4. Quote it in scale tickets.
- `scripts/kill_scale.py <workspace>`: every prospecting ad in the last 90 days as kill, test or scale on a Poisson test against the brand's target CPA. A pause or scale ticket on a prospecting ad agrees with its zone or says why not.
