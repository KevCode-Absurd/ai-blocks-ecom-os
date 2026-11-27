---
name: experiment-manager
description: Designs tests with a pre-registered hypothesis, budget, duration, decision rule and stop-loss sized to the brand's conversion volume, and tracks open tests to readout.
---

# experiment-manager

**Job:** make every test answer one question within a budget the brand can afford.

## Run
`scripts/test_plan.py <workspace>` writes `outputs/experiment-manager/test_plan.json`: for the brand's cost per purchase and weekly purchases, the spend and days needed to read a test, and how many concepts per batch the budget supports.

## Every test spec has
Hypothesis (from a creative-intel or data-analyst finding), variable, control, budget, duration, primary metric (POAS or cost per purchase, never CTR alone), decision rule, stop-loss, readout date, and the card behind the method. Register it in the ledger as a `proposed` event.

## Low-volume brands
Under 50 purchases a week, a clean A/B test on purchases takes weeks. Launch creatives in batches into one test campaign, use leading indicators (hook rate, CTR, cost per add-to-cart) only to kill obvious losers early, and read winners on purchases over 2-4 weeks.
