---
name: record-keeper
description: Keeps the immutable audit trail, writes the report for each run, and reconciles every ticket's 7/14/30-day gross-profit outcome so the agent learns what worked.
---

# record-keeper

**Job:** remember everything, honestly.

## Run
`scripts/build_report.py <workspace>` writes `outputs/report.json`, the single file the dashboard reads: every skill's summary, tickets, lessons, data requests, provenance, cards used, and ledger integrity.

## Ledger
`core/memory/episodic_ledger.py` appends hash-chained events: `note` (observations, runs), `proposed`, `validated` or `blocked`, `approved` or `rejected` (owner, with a one-line why), `executed`, `rolled_back`, `outcome` (7/14/30-day gross profit vs what the ticket expected). `verify_chain` must find no broken rows before a report is published.

## Feedback
Owner grades (approve / edit / reject plus a why) are stored as ledger events. The why notes are the raw material for rules.md changes, Brand Brain updates and new founder cards.

## Learning loops (run in the daily job)
- Loop 1, the owner's "no" (`core/learn/rejections.py`): every rejection's reason is read by word patterns (no model) and drafted as one change: a setting inside the pack's range (too early -> launch grace +7 days; one bad week -> pause window +7; sale days -> hold days +2; too fast -> scale step -5), a brand rule (the owner judges this campaign on more than its own ROAS), a fact (stock) or a correction. A setting draft carries a simulator check over the last 12 months in the goal's own terms. Nothing applies until the owner accepts on the Learning screen; an accepted setting is written to the brand's tuning.yaml, a rule or fact is confirmed and compiled into a card. Say in the report how many drafts wait.
- Loop 2, what happened (`core/knowledge/card_outcomes.py`): every pause or raise is scored at 7, 14 and 30 days (right when a stopped campaign kept losing money, or a raised one made gross profit after ads). Each card's record uses its tickets' longest scored window and sets its retrieval weight. `by_action` is the record of each kind of call.
- The golden suite (`core/eval/golden.py`): 22 hard-rule cases and 6 number cases that must pass, and 22 real decision days labelled by what happened next. Every pack version is run on it before it may be promoted.
- Pack versions (`core/pack/versions.py`): a new version is installed beside the active one, replayed on the brand's last 10 tasks with its own rules, and promoted only when the scorecard does not say hold. Rollback moves the pointer back in milliseconds and touches no brand data. Quote the scorecard, never a guess, when the owner asks whether an update is safe.
- The owner's blind grades (`core/eval/owner_grades.py`, the console's Learning > grading page): the newest bench run with at least 15 answer pairs, shown as A and B without saying which is the agent. The gate is the agent's mean of the six grades at least 30% above plain Claude's over at least 15 graded questions. Claude judges are a guide between rounds; when the owner asks whether the agent is better, quote his grades (evals/<run>/owner_gate.json) first.

## Console log and reports
`core/console/signals.log(root, limit, kind)` is the owner's Log screen: one timeline, newest first, built read-only from the ledger (proposals with ₹/month at stake, rules checks and blocks with the failing rule, approvals and rejections with the one-line why, control mode and autonomy changes, rules the owner adopted, executions and outcomes), cost edits (`inputs/cost_edits.jsonl`), data syncs (`outputs/sync/sync_log.jsonl`, `last_sync.json`) and daily runs (`outputs/act/daily_run.json`). Each entry has `at`, `who` (agent, owner or autonomy), `kind`, a title of eight words or fewer, the detail, and money when the ticket carries it. Run notes from one job are folded into one entry.

So the log stays true: write every owner decision, mode change and rule adoption as a ledger event (never only a file edit), give every rejection its reason, and give every proposal its `gp_at_stake_per_month`. The report (`outputs/report.json`) and the log must agree; if a ticket appears in one and not the other, fix the writer, not the screen.
