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

Pick the simplest option that works for you. Each one below needs more set-up than the one before it.

| Option | Who can do it | What you do |
|---|---|---|
| 1. Drop an export (any store) | Anyone | Download your orders export (Shopify, WooCommerce, Magento, your own site, Metabase, Excel) and drop it in `inputs/drop/` (route `csv_drop`). Describe its columns once in `inputs/store_mapping.yaml` (start from `preset: shopify_orders_export` or the example in `core/connect/store_map.py`). Do it weekly, or nightly if your store can email or save a scheduled export. |
| 2. Read-only key (Shopify, WooCommerce) | Anyone, 5 minutes | **Shopify** (`shopify_api`): Settings, Apps, Develop apps: make an app with `read_orders` only. Put `SHOPIFY_ACCESS_TOKEN=` in `.env` and `domain: yourshop.myshopify.com` in `connections.yaml`. **WooCommerce** (`woocommerce_api`): Settings, Advanced, REST API: add a key with Read permission. Put `WOO_CONSUMER_KEY=` and `WOO_CONSUMER_SECRET=` in `.env`. The sync then pulls new orders every day by itself. |
| 3. Direct feed from your order system | A developer (yours, or ask us to set it up) | Your system posts each confirmed order as it happens, or the sync reads a read-only database view. Needed only for live profit events (below) on stores that are not Shopify. |

The sync never asks your store for names, emails, phones or addresses. Customer ids are scrambled with your brand id
before they are saved, so they cannot be matched across brands.

Also add your store's own monthly report as `inputs/store_monthly.csv`. The agent treats it as the truth for revenue,
and the sync checks every other number against it.

## Product costs

- **Best (exact profit):** a sheet with `sku, unit_cogs, valid_from`. Save it as `inputs/sku_cogs.csv`, or share a
  Google Sheet ("anyone with the link can view") and put its id in `connections.yaml` under `costs.google_sheet_id`.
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

## Making changes to ads (coming in Phase 7)

This does not need the Conversions API token. Changes go through the Meta Ads connector (sign in, no token) or a
Marketing API token with `ads_management`. The sync only reads. Pausing, restarting, publishing or deleting ads through the connector or the API arrives in
Phase 7, behind control modes: view only, drafts that stay paused, owner-approved publish with a before-and-after
preview and one-click undo, and capped low-risk automation. Until then the agent proposes changes as tickets you approve.
