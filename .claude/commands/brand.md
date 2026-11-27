---
description: List the brands, or switch to one
argument-hint: "[brand id]"
---

If `$ARGUMENTS` is empty, run `python -m core.pack brands` and show the list in a short table (brand, currency, store,
which one is active), with `python -m core.pack next <brand>` progress for each.

Otherwise run `python -m core.pack switch $ARGUMENTS` and confirm, in one line, that every command and the console now
read and write only `clients/$ARGUMENTS/`. If the console is open, tell them to reload it (or use the brand menu at the
top left).
