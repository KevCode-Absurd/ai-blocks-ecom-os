"""Walk-forward simulator: replay the account's own history with the pack's base rules and see what they would
have saved, without hindsight.

How it stays honest
- Every decision on day t uses only data up to day t (rolling windows end on t; the account baseline, target CPA
  and break-even are what was known then). Effects are the campaign's real spend and revenue after the decision.
- The rules are the pack's base rubric (agents/d2c-meta-media-buyer/sim_rules.yaml), never mined from the data.
  Only their knobs are tuned: for each test month the learner tries every knob setting on the months before it
  and carries the best one forward. "Hindsight best" (knobs picked on the test months themselves) is shown only as
  a ceiling, labelled as such.
- Two ways to count the money, both shown: the paused spend is cut (profit = spend saved minus revenue lost /
  break-even ROAS), or the spend moves to the rest of the account at the rest-of-account ROAS known that day,
  times an efficiency factor (default 0.8, because the next rupee earns less than the average one).
- All math is Python (numpy/pandas). No model, no randomness: the same inputs give the same answer.

Modules: engine.py (data, daily campaign rules, early read, learner), monthly.py (placements, ad set and ad
pauses, day-of-week budgets, optimisation goal), run.py (scenarios, outputs, learned rules), page.html (picker).

    python -m core.sim run clients/brand-01 --test-from 2026-05-01
    python -m core.sim learn clients/brand-01
    python -m core.sim serve clients/brand-01
"""
