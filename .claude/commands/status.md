---
description: Is everything working? Setup progress, data freshness, and what the always-on agent is doing
argument-hint: "[brand id | all]"
---

For `$ARGUMENTS` (a brand, `all`, or the active brand if empty), run and summarise in a short table, plain words:

- `python -m core.pack next <brand>`: setup steps done and the next one.
- `python -m core.pack doctor <brand>`: each data source present, a fallback, or missing, and what a gap costs.
- `python -m core.alwayson status <brand>`: the next wake-up, the last runs and whether they failed, and anything
  waiting on the owner.

End with the one thing to do next. For `all`, do this for every brand in `python -m core.pack brands`, one row each.
