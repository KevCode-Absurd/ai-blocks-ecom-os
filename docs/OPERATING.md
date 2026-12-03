# Running it week to week

The weekly rhythm for AI Blocks D2C OS. The always-on agent does most of this on its own once it is switched on
([START_HERE.md](START_HERE.md), step 9); the commands below are the same steps by hand.

## The rhythm

| When | What | Command | Time |
|---|---|---|---|
| Monday morning | Pull fresh Meta data (read-only) | `python -m core.pack pull <brand> --account act_<id>` (see PERMISSIONS.md) | 5 to 20 min |
| Monday | Weekly review: every analysis on fresh data, last week's outcomes, this week's plan | `python -m core.runtime.run clients/<brand> --job weekly_review --engine subscription --model claude-opus-5-5` | 20 to 40 min, unattended |
| Monday | Read the plan and the report; decide on each proposal | `python -m core.pack.decide list <brand>` | 15 min |
| Any day | Ask a question | `python -m core.runtime.ask clients/<brand> "..."` | 2 to 6 min |
| Daily (optional) | Tracking, pacing, ads past the kill floor | `python -m core.runtime.run clients/<brand> --job daily_check --engine subscription` | 5 min |
| Monthly | Add new store orders and costs; answer the agent's open questions | edit `inputs/`, `brand_brain/13_open_questions.md` | 20 min |

Runs use your Claude plan. A weekly review uses a fair share of a day's plan allowance; the daily check is light.

## The other areas, week to week

| When | Area | What to do |
|---|---|---|
| Monday | Overall and Coherence | Read the overall numbers; fix the top mismatch between an ad and its landing page |
| Weekly | Creative | Brief or make new ads for the angles the Meta review says are working; hand them to Launch |
| Weekly | Email and SMS | Check the audit and the calendar; review drafts, then push the ones you like to your platform as drafts |
| Weekly | SEO and pages | Check AI answer visibility and the speed report; review drafted articles and page fixes |
| Weekly | Tests log | Record what won or lost; the next single change is suggested for you |
| Weekly (founder mode) | Founder and stock | Read profit after everything and cash; check what to reorder and when |

Every area writes drafts and proposals only. You send, publish and order.

## Reading the plan

`clients/<brand>/outputs/agent/brief.md` starts with **This week, in short**: the few moves that matter, ranked by
rupees of gross profit at stake. Below it, every proposal has:

- **Evidence**: the numbers, with dates and sources (Meta's claim, which is a floor, or the store total, a ceiling).
- **Lesson from your history**: what happened when this account did something similar.
- **Cost and rollback**: what it costs if wrong and exactly how to undo it.
- **Safety checks**: passes, or blocked with the reason, what you can do today, and what clears the block.

The full analysis behind it is `clients/<brand>/outputs/report/index.html`, in your brand's design. Open it in any browser.

## Deciding

```bash
python -m core.pack.decide list    <brand>
python -m core.pack.decide approve <brand> T-2026-11-24-005 --why "15% off, 27 Nov to 1 Dec, code BF15"
python -m core.pack.decide reject  <brand> T-2026-11-24-006 --why "Men buy gifts in December; test in January"
```

Always give a reason. The agent reads it next run, and reasons are how it learns your judgement. At autonomy level 1
(the default) you then make an approved change yourself in Ads Manager; the next pull shows the agent it was made, and
the record-keeper scores the outcome 7, 14 and 30 days later.

## When the agent is wrong

Say so as a correction. It becomes a lesson in the brand brain and a test case every future version must pass:

```bash
python -m core.expert add <brand> --type correction "The plan said Rakhi has no spend, but Rakhi runs from the catalogue campaign; check ad set names, not campaign names."
python -m core.expert confirm <brand> EX-0007
python -m core.expert compile <brand>
```

## Checking what it did

- `clients/<brand>/outputs/agent/runs/<run>/actions.md`: every action of the run in plain words.
- `audit.json` in the same folder: steps run, numbers in the plan and any it could not trace, the sign-in used.
- `python -m core.pack.decide verify <brand>`: the decision ledger's chain.
