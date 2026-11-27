---
description: Add another brand to this install (agencies and freelancers)
argument-hint: "[brand name]"
---

Add a brand to this install. Each brand gets its own folder, keys, data and memory in `clients/<brand>/`, and the
brand wall stops any run for one brand from reading another's.

1. Ask for anything `$ARGUMENTS` does not give: the brand's name, store platform, currency, website and Meta ad
   account id (`act_...`, can come later).
2. Run `python -m core.pack add-brand --brand-name "..." --store ... --currency ... [--website ...] [--account act_...] --yes`.
3. Run `python -m core.pack brands` to show the list (the new brand is now active), then `python -m core.pack next` and
   carry on as in `/setup`, step 3, for this brand.
4. Remind them: this brand's keys go in its own `clients/<brand>/.env`. Never reuse another client's token. For one
   schedule that wakes every brand, `python -m core.alwayson install all` prints the command to run.
