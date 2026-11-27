---
description: Run this week's review and walk the owner through the plan
argument-hint: "[brand id]"
---

Use the brand `$ARGUMENTS`, or the active brand. Say which brand first.

1. `python -m core.pack sync <brand>` (new days only, read-only), then `python -m core.pack doctor <brand>`. If a check
   fails, say what it means in money and stop until it is fixed or the owner says go on.
2. `python -m core.runtime.run clients/<brand> --job weekly_review --engine subscription --model claude-opus-5-5`.
3. Read `clients/<brand>/outputs/agent/brief.md` with them, one proposal at a time: the money at stake, the evidence,
   the risk and how to undo it. For each, ask approve or reject, and why.
4. Record each answer in their words only:
   `python -m core.pack.decide approve|reject <brand> <ticket> --why "..."`. Nothing changes in Meta: dry run stays on.
