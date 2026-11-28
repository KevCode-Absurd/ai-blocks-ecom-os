# Connect your data

The agent keeps its own copy of your numbers in one file per brand: `clients/<brand>/warehouse.duckdb`. It reads that
copy for every answer, so it never has to ask Meta or your store the same question twice. Once a day the sync adds only
what is new. This page shows the two ways to connect Meta, the ways to connect your store, and how to run the sync.

Pick your routes in `clients/<brand>/connections.yaml`. Keys go in `clients/<brand>/.env`. That file never leaves your
computer, and no other brand can read it.

## Meta: two routes

| | Meta Ads connector (no token) | Read-only token |
|---|---|---|
| Setup | Add the Meta Ads connector to Claude (or your AI) and sign in | Make a token in Meta Business settings (below) |
| Runs | While your AI is open: it fetches, the sync loads | On its own, every morning |
| Gets | Account, campaign and ad days (ads in small batches), account changes | The same, in fewer calls |
| Set | `meta: {route: mcp, account_id: act_...}` | `meta: {route: api, account_id: act_...}` and `META_ACCESS_TOKEN=` in `.env` |

**Connector route, step by step**

1. `python -m core.pack sync <brand> --plan` writes `outputs/sync/meta_mcp_plan.json`. It lists the exact read-only
   calls to make and the dates for each. It only asks for new days, plus the last 28 days again (Meta adds late
   purchases to recent days).
2. Ask your AI: "Run the Meta sync plan for `<brand>`." It makes those calls and saves each answer, untouched, into
   `meta/incoming/` with `python -m core.connect.mcp_capture`.
3. `python -m core.pack sync <brand>` folds the answers in, loads the warehouse and writes `outputs/sync/sync_report.md`.

Two things the sync checks for you on this route:
- **Days that don't add up.** If a day's campaigns add up to less than the account, the next plan asks for that day
  again. If it is still short after that, the money sat in a campaign you have since deleted (the connector cannot list
  it). The report says so, and the plan stops asking.
- **Ad-level days.** The connector returns only about 90 real ad-days per call and fills the rest of a bigger answer
  with zeros, without saying so. So the plan packs ads into small calls (at most about 90 ad-days each, sized from each
  ad's monthly spend). The loader keeps only the ad-days whose campaign adds up to the campaign's own spend that day,
  and asks again, one ad at a time, for any ad that came back short.

**Token route, step by step**

1. In Meta Business settings, go to Users, then System users, and add a system user with the Employee role.
2. Click Add assets, choose your ad account, and give it "View performance" only.
3. Click Generate new token. Choose your app and tick `ads_read` only. Do not tick `ads_management`: the puller refuses
   any token that can make changes.
4. Paste it into `clients/<brand>/.env` as `META_ACCESS_TOKEN=...`, then set `route: api` in `connections.yaml`.
5. `python -m core.pack sync <brand>`.

## Your store

The agent needs each day's orders: what sold, for how much, and what was refunded. Setup asks how it can read them.
Pick the first option you can do; each one after it is more work or less exact.

| Option | Route in `connections.yaml` | What you do | How fresh |
|---|---|---|---|
| 1. A read-only key from your store | `shopify_api` or `woocommerce_api` | **Shopify:** Settings > Apps > Develop apps > Create an app, give it `read_orders` (and `read_products`) only, install it, copy the Admin API token. Put `SHOPIFY_ACCESS_TOKEN=` in the brand's `.env` and `domain: yourshop.myshopify.com` in `connections.yaml`. **WooCommerce:** Settings > Advanced > REST API > Add key, permission Read. Put `WOO_CONSUMER_KEY=` and `WOO_CONSUMER_SECRET=` in `.env`. | Every night by itself |
| 2. A connector in your Claude | store route stays as it is, the nightly Claude run reads through the connector | If your store or BI tool has an MCP connector (Shopify, Metabase and others), add it in Claude (Settings > Connectors) and sign in once. The nightly Claude run reads yesterday's orders through it. No key on this computer. | Every night, while the Claude app is open |
| 3. Your Metabase (or another BI tool), by key | `csv_drop` plus a `store.metabase` block | Ask your Metabase admin for an API key in a read-only group, or a read-only user. Put `METABASE_API_KEY=` (or `METABASE_USERNAME=` and `METABASE_PASSWORD=`) in `.env`. In `store.metabase`, list the dashboard and the saved questions for daily sales, orders by payment mode, refunds and SKUs sold (see `core/connect/metabase.py`). | Every night by itself |
| 4. Your Metabase, through the browser you are signed in to | the same `store.metabase` block, no key | If you are signed in to Metabase in the browser Claude uses, the nightly Claude run opens it, runs the same saved questions for yesterday, and lands the result (`python -m core.connect.metabase <brand> --browser-js`, then `--from-json`). The first time, it pulls your whole history. | Every night, while the Claude app is open |
| 5. Drop an export | `csv_drop` | Download your orders export (any store or BI tool) and drop it in `inputs/drop/`. Describe its columns once in `inputs/store_mapping.yaml` (start from `preset: shopify_orders_export`). | Whenever you drop one |
| 6. A direct feed | ask us | Your developer posts each confirmed order, or gives a read-only database view. Needed only for live profit events to Meta on stores that are not Shopify. | Live |

You can combine them: an export for the full history (with order ids and customers), then option 1, 3 or 4 for each new day.

The sync never asks your store for names, emails, phones or addresses. Customer ids are scrambled with your brand id
before they are saved, so they cannot be matched across brands.

Also add your store's own monthly report as `inputs/store_monthly.csv`. The agent treats it as the truth for revenue,
and the sync checks every other number against it.

## Product costs

- **Best (exact profit):** a sheet with `sku, unit_cogs, valid_from`. Save it as `inputs/sku_cogs.csv`, or keep it in a
  Google Sheet and put its id in `connections.yaml` under `costs.google_sheet_id`. A private sheet is read each night
  by the Claude run through the Google Drive connector; a sheet shared "anyone with the link can view" is also read by
  the sync on its own.
- **Costs that follow a market price** (gold, silver, cotton, a currency): keep the sheet's costs at one day's price
  and describe the link in `inputs/cost_index_rules.yaml` (share of each cost that moves, and which price). Every
  night the sync adds the day's price and costs each order at the price of its own day (`core/engine/cost_index.py`).
- **Good (estimated profit):** margin by category in `inputs/category_margins.csv`.
- **None yet:** the agent works on ROAS and MER, and says so on every number.

## Profit events to Meta (optional)

Everything in this agent works without this step: reading your account, profit analysis, pause and scale rules,
tickets, creative work, reports and, from Phase 7, making changes to ads. This step only adds one more thing: Meta is
told each order's gross profit, so it can learn to find buyers who make you money rather than buyers who spend most.

It needs a Conversions API token for your dataset (Events Manager, Settings), which most brands never make. Skip it
until you want Meta to optimise for profit. When you do:
1. Easiest: Shopify. Add one webhook to the profit worker (`workers/profit-capi-worker/README.md`). No developer needed.
2. Any other store: a developer points your order system at the worker (yours, or ask us to do it).

It ships switched off (dry run). Test events and going live each need your yes.

## Run it every day

- On your computer: `python -m core.pack sync <brand>` from Task Scheduler (Windows) or cron (Mac and Linux), at the
  time in `connections.yaml` (`schedule.daily_at`).
- In the cloud: the deploy files (coming in Phase 10) run the same command on a schedule.
- With the connector route, the morning sync loads what your AI fetched the last time it ran the plan.

## Making changes to ads

The sync only reads. Changes come from tickets: the agent proposes one, or you press Pause or Turn on in the console's
Ads screen. Each one is approved by you first. What happens next depends on two settings:

| `act.dry_run` | Meta route | What a yes does |
|---|---|---|
| true (the default) | any | Records "would pause ..." in the log. Nothing reaches Meta. |
| false | `mcp` (the Meta Ads connector in your Claude) | Starts Claude on this computer (`claude -p`), allowed to use only the one Meta tool the change needs. It makes the change, reads the status back to check it took, and the result lands in the log. If Claude Code is not installed, the change waits for the next Claude run. |
| false | `api` | Uses a Marketing API token with `ads_management` (not built yet; the change waits). |

The Ads screen has a "Check Meta connection" button that makes one read-only call the same way, so you can see it work
before you turn dry run off. Turn dry run off only by asking Claude to do it, and only after a week of dry-run tickets
you agree with.
