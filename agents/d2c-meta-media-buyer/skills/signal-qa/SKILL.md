---
name: signal-qa
description: Before any analysis is trusted, check that Meta's numbers, the store's numbers and the owner's tracker agree, and that the pixel and Conversions API are healthy. Returns PASS, WARN or BLOCK_SCALE.
---

# signal-qa

**Job:** decide how far today's numbers can be trusted, and say so first.

## Run
`scripts/signal_check.py <workspace>` writes `outputs/signal-qa/signal.json`. Month by month it compares:
1. Meta spend (API) vs the owner's tracker spend (should match to ~1%).
2. Meta-claimed purchases and value vs store orders and sales (Meta's share of real orders).
3. Store DB sales vs the owner's tracker sales (two internal sources of truth).
4. Pixel/CAPI (from `meta/signal.json`, pulled read-only with the connector's dataset details, quality and stats tools): per shopping event, match quality, share of browser events matched to a server event (dedupe), share of browser events the server also sends, late events; server Purchase events vs real store orders over the same days (cut at the store export's last day).
5. Tracking blackouts: 3+ days in a row with real spend (at least half a typical cost per purchase) and no purchase recorded; months where Meta's share of store orders fell below half its usual level.

## Status rules (in the script, not in your head)
- **BLOCK_SCALE**: Meta claims more purchases than the store recorded, the pixel is inactive, Purchase EMQ below 6, or under 90% of browser Purchase events deduplicated.
- **WARN**: Meta's share of store orders moved more than 15 points month on month or fell below half its usual level, a tracking blackout, internal sales sources differ by more than 10%, a shopping event below EMQ 6 or 90% dedupe, server coverage under Meta's 75% goal, or the server sends 20%+ more Purchase events than the store took orders.
- **PASS**: otherwise.

## What you write
Three to five lines: the status, the one gap that matters most, and what it means for every other skill (for example "POAS on Meta's claim is a floor; true POAS sits between X and Y"). If an input is missing, quote the ask from `outputs/data_requests.md`; never fill the gap with a guess.

## Fix it: from a problem to a ticket

The console's Signals screen and `core/console/signals.py` give the same answer the owner sees: `signals(root)` (score 0-100 with its parts, problems sorted by severity, each with a fix), `knowledge(root)` (what Meta rewards now, checked against the brand's own numbers) and `compliance(root)` (every live ad through `core/governance/compliance_check.py`). Read those first; do not re-derive them by hand.

**You never change tracking yourself.** Pixel code, Conversions API senders, dataset settings, domain and traffic permissions, automatic matching and attribution settings are the owner's or their developer's to change. You diagnose, write the ticket, and check the fix afterwards with the read-only connector.

### Diagnose (any brand)
| Signal | Read it from | Healthy | Usual cause when not |
|---|---|---|---|
| Pixel firing | dataset details: `is_active`, `last_fired_time`, `server_last_fired_time` | active, fired in the last 2 days | theme or tag manager change removed the code |
| Server events (CAPI) | quality: `event_coverage` per event | 75%+ of browser events (Meta's goal) | event not wired into the server sender |
| Dedupe | quality: `dedupe_key_feedback` event_id coverage | 90%+ of browser Purchases matched | server and pixel send different or no event_id |
| Server count | stats by source, day by day: server per browser Purchase | about 1 | a second sender (app, plugin, server tag) added on the day the ratio jumped |
| Server vs orders | server Purchases vs store orders, same days | about 1 | server fires on the thank-you page, or on pending and cancelled orders |
| Match quality (EMQ) | quality: `composite_score` per event, `match_key_feedback` | 6+ on every shopping event, 8+ on Purchase | email, phone, external_id, fbp or fbc missing from the event |
| Test sites | stats by host | only the live store domain | staging or local sites using the live pixel |
| Meta vs store | `outputs/signal-qa/meta_vs_store_monthly.csv` | Meta below the store every month, share steady | over-claim: double counting or a wide view window; swings: tracking changed |
| Attribution | live ad sets' `attribution_setting` | decisions on 7-day click (1-day view only as a column) | defaults left on 1-day view |
| Totals | `outputs/sync/reconcile.json` | every window within 1% | a late correction on Meta's side: re-pull the window |

### What you propose
One ticket per problem, in the shape `signals()` returns: a title of six words or fewer, `fix.what` in one line, `fix.how` as numbered steps someone can follow without you, `who` (developer for code and settings, owner for decisions and access, agent for re-pulls and re-checks), and money only when it is a direct figure (Meta claiming more than the store took, spend on days tracking was dark, spend on ads a check blocks). Never put rupees on "sales lost to weak matching": it is not measurable. End every ticket with the check you will run to confirm it worked (for example "one test order shows one browser and one server Purchase with the same event ID", or "next week's stats show about 1 server Purchase per browser Purchase").

While any problem is high, signal QA stays below PASS and rule R6 holds: no scale or kill on Meta's numbers; budget-neutral tests may still go to the owner.

### Refresh
`signals()["refresh"]` lists the read-only connector calls with this brand's dataset id: `ads_get_dataset_details` (daily), `ads_get_dataset_quality` and `ads_get_dataset_stats` by source and by host (weekly, 28 days at most per call), and the reconcile totals (`ads_get_ad_entities`, weekly and monthly). Save each answer into `meta/signal.json` (or `meta/incoming/` through `core.connect.mcp_capture`), then re-run `scripts/signal_check.py`. Refresh a week after any fix ships, and at once when the pixel's last fired time is more than 2 days old or Meta's share of store orders swings.
