# PRD-10: A full demo brand, and a client pack anyone can install

Status: in build (3 Dec 2026). Owner: the founder. Builder: Claude Code.

## Why

Two of our brands (an Indian jewellery brand and an Indian child-safety brand) are real but small, and some screens
stay empty for them (Google Ads, retention, big Meta history). We cannot show the whole app end to end, and we cannot
hand the app to a new client without sitting next to them.

So two things:

1. **A demo brand** that fills every screen. A large, profitable US brand (about $10M a year, gross margin about 70%,
   net margin about 25% after ads and running costs), on Shopify, with Meta and Google Ads. Its ads are real public
   ads (from the Meta Ad Library), analysed for real by the Gemini creative pipeline. Every spend, sale, order and
   customer number is made up by a seeded generator and says so on screen. It lives in `clients/<demo>/` like any
   brand, so it never leaves the machine and is never committed.
2. **A client pack**: one zip a client (an agency or a founder) can install alone. It holds the app, a README that
   explains everything, an INSTRUCTIONS file that sets it up step by step, and two Claude skills (agency mode and
   founder mode) that ask the setup questions and do the work. It runs three ways: a web app they log into through a
   Cloudflare Tunnel, their own server (Docker or a plain Linux box), or the Windows desktop app.

## What "done" looks like

- Open the app, pick the demo brand, and every screen shows data that adds up: Founder (money view), Overview, Ads
  Manager, Profit, Google, Mix, Creative library, Retention, Stock, Shipping, Signals, Lift, Lessons, Pacing.
- The money ties out the way it does for a real brand: Meta campaign days add up to the account, order lines match the
  store's monthly report within 1%, and the numbers checker (`numbers_engine.verify_standard_windows`) passes.
- The demo brand shows dollars, not rupees, everywhere.
- The pack zip installs on a clean Windows machine with `setup.cmd`, and on Linux with `docker compose up`.
- No client data, key or private name is in the pack (the bundle's own scan passes).

## Part A: the demo brand

### A1. Dollars everywhere (currency follows the brand)

The console says INR for every brand once a warehouse exists (`core/console/api.py`, the `brand()` route) and the UI
formats money in lakh and crore with a rupee sign (`core/console/ui/lib.js`). Fix: the brand's currency comes from
`brand_brain.json identity.currency`, then `workspace.yaml`. The UI formats money with that currency's symbol and,
for non-INR, international grouping (K, M). Rupee labels baked into screen text use the brand's symbol.

### A2. A seeded generator (`core/demo/`)

`python -m core.demo build clients/<brand>` reads `clients/<brand>/demo_spec.yaml` (all brand facts live there, never
in `core/`) and writes the same raw files the real connectors write, then runs the normal sync
(`python -m core.pack sync <brand> --no-fetch`) so the real pipeline builds the warehouse. Same seed, same numbers.

What it writes (columns as the loaders expect, see `core/connect/dlt_sources.py`):

| Area | Files |
|---|---|
| Meta structure | `meta/campaigns.csv`, `adsets.csv`, `ads.csv`, `creatives.csv`, `activity_log.csv`, `ad_rankings.csv` |
| Meta results | `meta/insights_account_daily.csv`, `insights_campaign_daily.csv`, `insights_ad_daily.csv`, monthly by campaign, ad set and ad, breakdowns by age and gender, placement, device, US state, daily by placement, ad lifetime by age and gender, placement |
| Store | `inputs/order_lines.csv` (hashed customer id, UTMs that point at the real campaign and ad ids), `store_monthly.csv`, `store_daily.csv`, `sales_by_category_monthly.csv` |
| Costs | `inputs/sku_cogs.csv` (exact per SKU, USD), `cost_assumptions.csv` (US: no tax in price, card fees, returns, chargebacks) |
| Google Ads | `inputs/channel_spend_google_ads.csv`, `inputs/google_ads/{campaigns,search_terms,keywords,ads_assets,feed}.csv` |
| Web analytics | `inputs/ga4/{traffic_daily,funnel_daily,geo_daily,landing_pages}.csv` |
| Operations | `inputs/shipments.csv` (US carriers, ZIP, delivered, returned, chargeback), `stock.csv`, `stock_history.csv`, `sales_calendar.csv` (Black Friday, holidays, spring sale, launches), `business_tracker/targets_2026.csv` |
| Retention | an email and SMS platform snapshot (campaigns and flows) |
| Signals | `meta/signal.json` (pixel and Conversions API health) |
| Brand | `workspace.yaml`, `connections.yaml` (offline routes only), `brand_brain.json`, `brand_brain/*.md`, `brand_theme.json`, `goal.yaml`, `founder.yaml` (US: no GST, Shopify Payments fees), `tuning.yaml` (USD thresholds) |

The economics are set in the spec and the generator is checked against them: yearly revenue, monthly seasonality (a
big fourth quarter), average order value, product cost share, ad spend share by channel, Meta and Google return on ad
spend, refund and chargeback rates, new versus returning customers, and growth year on year.

The demo brand is **offline**: no tokens, no store domain that resolves, `meta.route: api` with no account, so no
refresh can reach Meta, Shopify or anyone else. The console shows "Demo brand: every number is made up" on every
screen.

### A3. Real ads, real analysis

The ads are the brand's public ads from the Meta Ad Library (copy, headline, image or video), saved under
`clients/<demo>/creative_library/`. The generator gives each one fake results that follow sensible patterns (some
hooks and formats win, most ads lose, winners fade). The creative pipeline then runs for real:
`gemini_tag.py` (hook, angle, offer, format), `gemini_script.py` (video beats with timestamps), `visual_tag.py`
(shot, style, setting, text on screen), then `creative_regression.py` and `creative_deep.py` (what wins, for whom,
where). Copy and headline analysis comes from the same steps (the copy is in `meta/creatives.csv`).

### A4. Fill the agent outputs

After the sync: `python -m core.pack run <brand>` and `python -m core.act daily <brand> --no-sync` (Actions, Signals,
Lessons, Analysis), the value rules, and the desks (Brand Brain, Creative, SEO and Landing work offline from the
brand files).

## Part B: the client pack

### B1. Fix the bundle

`core/pack/bundle.py` copies `docs/root/`, which does not exist, so the root README, CLAUDE.md, setup scripts,
open-console scripts and `.claude/` never reach the pack. Fix it, and refuse to build a client pack from anything but
`--generic` (no `clients/` folder in it).

### B2. Three ways to run it

| Way | Who | What ships |
|---|---|---|
| Web app through a Cloudflare Tunnel | an owner or agency who wants to open it from a phone or share it with a team, but keep it on their own computer | `deploy/tunnel/` scripts: set the console password, run the console on 127.0.0.1, run `cloudflared` (quick tunnel to try it, named tunnel plus Cloudflare Access for real use), keep both running |
| Own server | an agency that wants it always on | `deploy/server/`: Dockerfile, `docker-compose.yml` (console plus the always-on tick, `clients/` and `agency/` on a volume), a systemd unit and a Caddy example for a plain Linux box, how to sign the `claude` CLI in on the server, backups |
| Windows desktop app | a founder on one laptop | the existing desktop build (`python -m core.desktop build`), where to put it, Python 3.11 pinned so the app and the setup venv match |

### B3. Two skills

| Skill | For | Adds |
|---|---|---|
| `d2c-os-agency` | agencies and media buyers running many brands | brand picker and add-brand loop, one setup per client, people and links per client, a password per brand, `alwayson install all`, a weekly report per client, never carrying a fact between brands |
| `d2c-os-founder` | one D2C founder | the agency flow for one brand, plus the money view (costs, stock buys, monthly costs, loans, tax), stock and reorder, retention drafts, Google and SEO setup |

Both are built on the setup interview that already exists (`.claude/skills/media-buyer-setup`,
`founder-brand-setup`, `agents/d2c-meta-media-buyer/setup/questions.yaml`), and both start by asking where the app
will run (tunnel, server or desktop) and do that install.

### B4. Three files at the top of the pack

- `README.md`: everything about the app: what each area does, every screen, the data it reads, the modes, the safety
  rules, the three ways to run it, and what to do when something looks wrong.
- `INSTRUCTIONS.md`: setup step by step, for a person, for each of the three ways.
- `skills/`: the two skills as installable zips, each with `SKILL.md` and its references.

## Part C: the how-it-works document

One long document for the owner and for clients: what happens from the moment someone opens the app, area by area and
screen by screen, where each number comes from, how the daily sync works, how the agents decide and what they may
never do. It uses the demo brand for every example and says the demo numbers are made up.

## Rules this work keeps

- The demo brand's name, domain and SKUs live only in `clients/<demo>/`. `core/`, `docs/`, `knowledge/` and tests stay
  generic.
- No Meta, Shopify or Google write calls. The demo brand never calls anything.
- No keys copied between folders. Gemini uses the shared key the app already reads.
- Grade 8 to 9 writing, no em dashes.
