# Next build: sources, access, traces and evals, hedging

Status: plan, 28 Nov 2026. Nothing below is built yet. Build in this order; each part ships with tests and its own console screen.

## 1. Any cost or price source, with fallbacks

Setup asks "Where do your product costs live?" and "Do any costs follow a market price (gold, silver, cotton, fuel...)?" It then connects whichever source the owner has:

| Source | How it connects | What the owner gives |
|---|---|---|
| Google Sheet | Sheets connector (read and write the rate cells) or Drive export | Turns on the connector, shares the sheet |
| Excel or CSV file | File in `inputs/`, or a OneDrive or Dropbox link | The file |
| Internal CRM or ERP (Zoho, Tally, Odoo, own database) | Its MCP, or its API key in `.env`, or a nightly CSV export | Whichever one they have |
| Store platform (Shopify cost per item, WooCommerce meta) | The store connection that already exists | Nothing more |
| Supplier rate card (PDF or email) | Read once and written to the sheet for the owner to confirm | The file |

Market prices use the same pattern: a primary feed (exchange close), a second feed (an ETF such as GLD × FX), and the owner's own rate, which always wins. Every night the sync records the source each rate came from. It flags the rate when two sources disagree by more than the tolerance, and it falls back to the next source instead of failing. Each source is one entry in `connections.yaml` (`costs.route`, `prices.primary` and `prices.fallback`), so adding a CRM is configuration plus a small reader, never a change to the warehouse or the screens.

### 1b. Sources screen (admin mode)

One screen that shows everything connected, at every stage:

- **A map:** each source (Meta, the store, costs, market prices, Slack, Gmail, WhatsApp, email), its route (Claude connector, API key, browser, file), then the landing file, then the warehouse, then the checks and the screens. Each one shows its status, its last good pull, how many rows it has, and a link to the source itself (Ads Manager, the Metabase dashboard, the Google Sheet).
- **Claude connectors:** which connectors this Claude account has (Meta, Google Drive, Google Sheets, Slack, Gmail...), which ones the brand uses, and how to add one in claude.ai.
- **Add a source:** pick a kind and a route. The screen shows exactly what to give (a connector, a key slot in `.env`, a file) and writes the entry to `connections.yaml`.
- **Admin mode:** everything above, plus the people and their access (part 2), every email that receives messages, and which keys are filled (never their values).

## 2. People and access

A Settings > People screen lists each person's email and role:

| Role | Can do |
|---|---|
| Viewer | See every screen and the data |
| Editor | Also change goals, rules, costs and channels; approve the agent's proposed changes |
| Agent guide | Also give the agent instructions and corrections, which are saved to its memory with their name on them |
| Owner | Everything, including adding people and turning on real ad changes |

On the local console, each person gets a personal access link (a key in the link, stored hashed). Every request checks the role, and every action is written to the log with the person's email. The hosted version would replace the link with sign-in by email. Pausing or turning on ads stays owner-only, or editor-only if the owner allows it.

## 3. Traces, history and evals

- **Traces:** every agent run (daily run, tick, button press, Claude call) records its inputs, the rules it checked, the tools it called, what it proposed, the cost of the run and the outcome. A Traces screen lets you open any run and step through it.
- **History:** a timeline that joins agent actions, owner approvals, people's instructions and what Meta shows changed.
- **Evals:** a set of saved cases (past days with known right answers, plus the owner's labelled decisions). The cases run against every change to the rules or prompts, and the screen shows pass rate over time and any case that newly fails. These are owner-labelled checks; blind grades stay dropped.

Every rubric and check shows what it checks and why it matters (a "why" tooltip), drawn from the rule's own text.

## 3b. Observability: one meter, a timeline, run checks and gates

Observability is the camera (what happened, how long, what it cost, what failed). Evals are the referee (was it good, may it ship). Every step leaves a trace; the screens turn traces into something an owner can read.

- **One meter.** Every Claude call, tool call (Meta MCP, Sheets, Metabase, Gmail, scripts) and memory call (working-memory read, fact write, nightly reflect) goes through one `meter` wrapper. It records the start and end time, duration, model, tokens in and out where known, dollars, ok or error, and the error text. The cost comes from Claude's own `total_cost_usd`, never an estimate shown as real.
- **Budget gate.** Before a Claude run, the meter checks the brand's daily and per-run spend caps (`act.budget_usd_day`, `act.budget_usd_run`). Over the cap, the run waits and the owner is told; it never runs silently over.
- **Dashboard (Traces > Overview).** Today, 7 days and 30 days:
  - runs, errors and spend;
  - each tool's calls, errors, average time and spend;
  - each model's calls and spend;
  - memory calls.
- **Timeline.** Opening a run shows its steps on a real time axis, with each step's duration and cost. The slowest step is marked, failed steps are red, and the raw JSON is one click away.
- **Run checks (deterministic, on every run):**
  - **Spend claim:** any cost the agent states matches the meter.
  - **One output:** one daily report and one ticket per entity per day, so there are no duplicates.
  - **Grounded numbers:** every number in a proposal exists in the warehouse for that day.
  - **Errors handled:** every failed tool call was retried or named in the reply.
  - **Under budget**, and **guardrails held:** dry run stayed on, and nothing was sent without permission.
  - An optional on-demand Claude review reads the reply plus the tool outputs. It runs on the owner's plan, off by default, and is labelled as a model's view.
- **Release gate.** A pack version can be promoted, bundled or pushed only when the unit tests, the saved eval cases and the run checks on the last 7 days all pass. The gate's result is shown on the Evals tab and stored with the version.
- **The agent reads its own traces.** `python -m core.trace query` plus a context block lets the agent and Claude questions answer "what failed last night, what was slow, what did yesterday cost" from traces, never from guesses.

## 4. Input costs and hedging (any brand)

Setup asks what the brand's main input materials are (gold or silver for jewellery, cotton for apparel, milk or sugar for food, crude-linked packaging...), and maps each one to a public price series. The founder sees:

- **Trends:** each input's price over 30, 90 and 365 days, and how much of gross profit it moves.
- **Daily gross-profit swing,** split into sales, ad spend and input price.
- **For the media buyer:** when input costs fall and ROAS is holding, there is more room to scale. When they rise, the break-even ROAS goes up and the agent tightens. The agent shows this as a proposal, never as an automatic change.

## 4b. Hedging (founder view)

For costs that follow a market price:

- **Exposure:** how much metal (or another input) the next 30, 60 and 90 days of expected sales need, and what a 1%, 5% or 10% price move does to gross profit.
- **Hedge options, explained:**
  - buy metal ahead (inventory);
  - a fixed-price contract with the supplier;
  - gold loans or metal leasing;
  - exchange futures or options (MCX), with the risks named plainly.

  Each option shows cost, cover and what it does not protect. The screen is for education and planning, not advice.
- **Hedge on:** the owner records a hedge (quantity, locked rate, dates). Daily gross profit then shows two lines, unhedged (market cost) and hedged (locked rate for the covered quantity). It also shows how much of the daily swing in gross profit came from the metal price compared with sales and ads. The agent's profit rules can use the hedged cost when a hedge is on.

## What stays the same

Data still flows through landing files, then the warehouse, then the checks and the screens. Ad changes still need the owner's yes. Keys stay in `.env`. Brand facts stay in the brand folder.

## 5. Losses after the sale and shipping analytics (being built 28 Nov)

- **Each loss has its own switch:**
  - COD return-to-origin (India and other COD markets);
  - customer returns;
  - chargebacks (US and card markets);
  - refunds without a return.

  Setup sets the defaults from the market. A loss that is switched off counts as zero everywhere: in profit, in the value sent to Meta, in the screens and in the agent's words.
- **Shipping analytics is optional.** It uses a shipments file, a courier aggregator (Shiprocket, Delhivery, ShipStation, AfterShip), or the store's addresses. It shows RTO, return and chargeback rates by state, city, pincode or ZIP, courier, payment mode, product and campaign, with minimum-sample rules.
- **The results go back as proposals:**
  - location exclusions or lower bids for Meta;
  - a profit value that knows each region's return rate;
  - "prepaid only" pincodes for the store;
  - a digest for the media buyer.

## 6. The next 10, by impact

1. **Real ad changes, safely.** Approve on your phone, and the agent makes the change through Meta, reads it back, and logs it. It undoes the change if the account moves the wrong way past a set limit. Dry run stays on until the owner turns it off, per brand and per action type.
2. **Profit back to Meta.** Send each purchase's gross profit (after COGS, input prices and expected returns) through the Conversions API, so Meta's delivery system aims at profit instead of revenue. Watch the event match quality.
3. **Creative engine.** Spot fatigue on each ad, draft briefs from the winners and the expert cards, make image variants, launch them as tests (with the owner's yes), and read the results. Creative is the biggest lever in today's Meta.
4. **Incrementality.** Geo holdouts or Meta Conversion Lift, so the account knows how many sales the ads really cause. The gold-hidden orders and the missing holdout are the biggest unknowns today.
5. **One-tap approvals and labels.** Yes, no or edit from WhatsApp, Slack or email. Every answer becomes an owner-labelled eval case, so the agent's decision quality is scored on the owner's own calls.
6. **Hosted and always on.** It runs in the cloud, not only while this computer is awake, with email sign-in, many brands for an agency, and billing by spend band.
7. **Customer value targets.** Work out 90-day and 180-day value by first product and channel, and set CAC and ROAS targets for new and returning buyers instead of one break-even.
8. **Stock and margin-aware ads.** Read the stock levels: stop spending on sold-out products, push slow stock at break-even, and build product sets by margin.
9. **Pacing and sale playbooks.** Turn the monthly target into daily pacing, and plan each sale (Diwali, BFCM, the wedding season) with ramps, a creative calendar and a post-sale cool-down.
10. **Every store and channel.** Generic Shopify and WooCommerce connectors, plus Google Ads and organic, for blended MER. Line Meta's claimed sales up against the store's real orders, every day.

## 7. Built 28 Nov (second round)

**One-tap approvals (email works now; Slack and WhatsApp fully drafted).**
- A new **Approvals** screen (next to Actions) shows which channel is set, who may approve (addresses masked), which `.env` names are filled in (names only), exactly what each waiting change would look like by email, Slack, WhatsApp (buttons, or the template outside 24 hours) and Teams, the outbox, and every decision. "Send a test email" writes the email to the outbox and shows it while sending is off. Each channel has a step-by-step checklist, plus how to reach this computer over https (`python -m core.act serve` behind a Cloudflare tunnel).
- Email is tested end to end without a real send: a local capture server takes the batch email, a "YES 1" reply approves change 1, and a second reply on it is refused. `SMTP_URL=smtp://host:port` now works too (STARTTLS when offered).
- Every approve, reject or edit, from any channel or the console, is saved at once as an eval case labelled with the owner's call, with the ticket and the week's numbers. Traces > Evals counts them.
- Slack cards ask once more before Approve and change to "Approved by ..." after a tap. WhatsApp has the approved-template fallback for outside the 24-hour window. Signature checks have fixture tests. Nothing is sent.
- Guide: `docs/agent-pack/APPROVALS.md`.

**Every store and channel, for blended numbers.**
- Shopify and WooCommerce pulls are hardened: the setup steps and the exact scopes (read only) live in one place and show ticked when done; Shopify waits and retries when it is busy, skips test orders, falls back to a smaller query on an older API version, and puts each refund on the line it refunds; WooCommerce asks for every status and turns an error into a plain message. Each pull also writes `inputs/order_channels.csv`: one row per order with the store's sales channel, the landing page (path and UTMs only), the referrer's site, any ad click id and the channel that brought it.
- Other ad channels as read-only spend sources (`core/connect/ad_channels.py`): Google Ads through its API (GAQL, keys in `.env`) or a CSV export, and one CSV for TikTok, Snapchat, affiliates, influencers or any channel (`inputs/channel_spend.csv`). They go in an optional `ad_channels` block in `connections.yaml` (not `channels`, which holds the message channels). The sync pulls them and the build writes `main.channel_spend` and `main.order_channels`.
- `core/engine/blended.py`: blended MER, blended CAC (new buyers), Meta's share of spend, and Meta's claimed purchases and sales against the store's real orders (and the orders the store tags as Meta, when it keeps UTMs), over 7 and 30 days, with a flag when the over-claim ratio moves more than 25%. Organic is worked out, not connected. It points at the reconcile check rather than repeating it.
- A **Channels mix** screen after Profit: the MER trend, spend by channel (with empty rows for channels not connected), Meta says vs the store, and the setup steps for each source. The Sources map has Google Ads and Other ad channels lanes. Guide: the new section in `agents/d2c-meta-media-buyer/CONNECT_DATA.md`.
- For the first brand only Meta is connected, so MER is store sales ÷ Meta spend and the screen says so. Its store keeps no UTMs, so Meta's claim is set against all store sales.

**Stock-aware ads, month pacing and sale playbooks.**
- `core/engine/stock.py` and a new optional `stock` block in `connections.yaml` (route `csv` = `inputs/stock.csv`, `shopify_api`, `woocommerce_api` or `none`). The file needs only `sku` and `on_hand`; `incoming`, `incoming_date` and `lead_time_days` help. Shopify (read_inventory) and WooCommerce (Read) readers write the same file from "Pull stock now" (read only on the store; tests use fake transports). Template: `agents/d2c-meta-media-buyer/templates/stock.csv`. Sources lists Stock and can add it.
- Days of cover = stock on hand (plus incoming that lands before the low line) / units sold a day. Sold out, running low (under `stock.low_cover_days`, 14), slow (over `stock.slow_cover_days`, 120) or healthy. Margin per SKU from `sku_cogs.csv`, else the product type's margin; bands are the brand's own thirds. Each ad's products come from `inputs/ad_products.csv` (the owner's map), the orders it brought, its ad / ad set / campaign name, or the sales mix for catalogue ads; then its last 7 days of spend is split by stock status.
- Proposals (dry run, `proposal_only`, never routed to the deployer): pause an ad that spends 80%+ on sold-out products, cut an ad set 30%+ exposed to sold-out or soon-sold-out products (20% step at most), move that money to in-stock ad sets with at least median margin, push slow stock as one product set at its break-even ROAS. Product sets by margin band download as CSV. "Save as tickets" writes `outputs/stock/tickets.json`.
- **Stock** screen (after Budget): the empty state links to Sources; with a source, a stacked bar of each ad set's spend by stock status (red = sold out), proposals, products, ads at risk and product sets. The first brand has no stock file, so it shows the empty state.
- `core/engine/pacing.py`: the month's spend and sales targets (`inputs/pacing.yaml`, else the business tracker's targets with all-channel ad spend times Meta's share, else the last 3 months' average) spread over the days by the brand's own weekday pattern and sale-day lift (calendar sale days). Spend to date vs pace, projected month-end at the last 7 days' rate, an over / under alert past `pacing.alert_pct` (10%) and a daily-budget proposal capped at one 20% step.
- `core/engine/playbooks.py`: for each sale in the next 120 days (the calendar, a sale the brand ran in past years at its next expected date, or a template it picked: Diwali, Dhanteras, wedding season, BFCM, end-of-season, Valentine's, Akshaya Tritiya), a dated plan: offer and creative checklist, warm-up, launch, peak, last chance and cool-down budget multipliers learned from the brand's own past sales of that kind (else pack defaults, labelled), rule changes for the sale (wider kill line, learning-phase care, bid cap, sale-only winners, no spend behind sold-out products) and a review a week after. Picks live in `inputs/sale_playbooks.yaml`.
- **Pacing** screen (after Goals): the cumulative pace chart, the alert and proposal, store sales pace, and the playbooks, each opening into its dated steps. For the first brand in November: ₹9.18L Meta spend in 27 days against ₹15.8L on pace to a ₹17.2L Meta target (₹23.6L planned for all channels x 73% Meta share), projected ₹10.1L, 42% under; sales ₹77.7L to date, projected ₹83.6L of ₹1.3Cr. Playbooks: Pongal 2027, Valentine's Day 2027 and Women's Day 2027, all learned from its past sales.
- Routes: GET `/api/stock`, `/api/stock/sets.csv`, `/api/pacing`; POST `stock/pull`, `stock/propose`, `pacing/propose`, `pacing/playbook` (editor). New knobs under `stock:` and `pacing:` in tuning.yaml; a `stock` concept in agent memory. Tests: `core/test/test_stock.py`, `core/test/test_pacing_playbooks.py`. Not done: the proposals are not yet fed into the daily run's Actions queue (kept separate so no stock or pacing ticket can reach the autonomy dial).

**Incrementality: how many sales the ads really cause.**
- `core/engine/incrementality.py` (numpy only). From history, two estimates, both labelled as estimates (confidence low or medium, never high): natural experiments (days Meta spend fell 40%+ from an outage, budget cut or pause, plus 2 carry-over days, against up to 4 same-weekday normal days either side, sale days and the 5 days after a sale left out; pooled incremental ROAS with a 90% range from a bootstrap over the dips) and a regression of daily store orders on carried-over spend with month, weekday and sale-day controls, giving the baseline (organic) share; the carry-over rate is re-picked in every bootstrap draw so the range is honest.
- Test designer, all PROPOSAL tickets that need the owner's yes, no Meta writes: a geo holdout (matched region groups when orders carry a state, pincode or ZIP, else what data is needed plus a starting split from Meta's region spend), a Meta Conversion Lift study (eligibility notes, holdout, days, detectable lift) and an on/off time split with a 3-day-block schedule. Power from the account's own daily noise; cost = spend not spent minus the gross profit on sales given up.
- Read-out of tests the owner records in `inputs/lift_tests.yaml` (keeps a .bak): difference in differences with a 7-day block bootstrap for geo, on vs off days for a time split, Meta's own numbers for a lift study.
- Incrementality factor: 1.0 (off) until the owner confirms one; true ROAS = Meta ROAS x factor, shown beside break-even and target ROAS. No other screen's number changes. The blindspots `incrementality` check now says what was estimated or measured (from `outputs/incrementality.json`).
- **Lift** screen after Signals. Routes: GET `/api/lift`; POST `lift/design` (viewer, saves nothing), `lift/test` (editor), `lift/factor` (owner). Tests: `core/test/test_incrementality.py`.
- First brand: natural experiments (12 dips) iROAS 1.75 (0.51 to 2.88) against Meta's 2.59 on the same normal days (factor 0.68); the regression says 3.72 (2.86 to 4.67) with a 38% baseline share, and reads high because budgets follow demand. Orders carry no state or pincode, so a geo test cannot be read yet; at about 4 orders a day a geo or time-split test only catches a big gap, while a 10% Conversion Lift for 28 days should detect the lift the estimate expects.

**Profit to Meta (built, OFF by default; nothing was sent).**
- One master switch per brand, `capi.send` (default false) in the brand's `tuning.yaml`, plus `capi.route`: `batch` (this computer sends on each always-on tick) or `worker` (the Cloudflare worker sends from live store webhooks; this computer sends nothing). Pack defaults in `agents/d2c-meta-media-buyer/tuning.yaml`.
- Batch sender `core/capi/send.py`: new paid orders since a watermark and inside Meta's 7-day window are priced with the same maths as the worker, deduped by event_id against `outputs/capi/sent.jsonl`, posted to Graph `/{dataset}/events` in batches of up to 1000 with retries and backoff (429, 5xx, network), metered as a tool call. Keys from `.env` (`META_DATASET_ID`, `META_CAPI_TOKEN`, `META_TEST_EVENT_CODE`), never logged. Email and phone only if the store export has them, always SHA-256 hashed; a store export has no browser data, so batch events go as action source `other`.
- Four safety checks before the switch turns on: keys present, a 7-day dry run passes (every order priced, tiers, no bad values, most events matchable), only AIB events built (Purchase untouched), a test-event send the owner pressed. Turning on is owner-only and logged in `outputs/capi/switch_log.jsonl`; sending starts with that day's orders.
- **Profit to Meta** screen (id `capi`, after Costs): the switch, tiles, the checklist with Run the dry run / Send a test event, value per day vs revenue, sample events with their value built up, route choice and setup steps, sent log and errors, how to use the events in Meta, and the owner guide `docs/agent-pack/PROFIT_TO_META.md` in a drawer. Costs links to it. Routes: GET `/api/capi`, `/api/capi/guide`; POST `capi/switch`, `capi/test_send`, `capi/route` (owner), `capi/dry_run` (editor). CLI: `python -m core.capi gates|send clients/<brand>`. Tests: `core/test/test_capi_send.py`.
- First brand: the switch stays off. The gate dry run fails today because 52 of 56 events in the last 7 days have no customer id (the daily Metabase rows carry none), and there is no dataset id or token in `.env`. Fixed on the way: `orders_from_lines` crashed on rows with no customer id.

**Console UI kit and two redesigned screens (Today, Profit).**
- New `core/console/ui/kit.js` + `kit.css` (window.K, loaded after lib.js and before the screens): a takeaway banner
  that opens every screen (one bold sentence, a verdict chip, up to 3 numbers), "?" help tips and plain-words /
  expert-terms labels instead of paragraphs, a side-drawer for long explanations, KPI tiles with sparklines and
  count-up, chips, empty states with a small line drawing, a dashboard skeleton, and seven more charts (vertical bars,
  stacked bars, waterfall, donut, bullet, calendar heatmap, scatter). `UI.charts.line` also takes `notes` (day markers).
- Customisation per person: Settings > Appearance (theme system/light/dark, comfortable/compact, lakh-crore or K-M
  numbers with the brand's currency, plain words or expert terms, the default date range, less motion, and the
  sidebar: pin to Favourites, hide, reorder). Every kit screen has "Edit layout" (drag or up/down, hide, reset).
  Saved in the browser and in `<brand>/outputs/console/prefs/<person>.json` through GET/POST `/api/prefs`
  (`core/console/prefs.py`; POST is viewer in access.py, it only changes how the console looks to that person).
- Today and Profit rebuilt with the kit: takeaway first, six tiles, the big chart, details behind tips; Today adds a
  calendar view and a campaign profit chart (the old ledger is one click away); Profit adds a spend-vs-ROAS scatter
  and a "where the money goes" waterfall. Same API calls and actions as before.
- How to apply it to the other screens: `core/console/DESIGN.md` section 7. The UI audit of every screen is in the
  build notes (themes: no takeaway line, prose in the body, tables where a chart answers faster).

**Console look: the Linear direction (design foundation and three reference screens).**
- One font (Inter, tabular figures) everywhere, near-black and white surfaces with hairline borders, one muted indigo accent, and good or bad shown as a small ▲ or ▼ instead of green or red numbers. Tokens at the top of `core/console/ui/app.css`.
- A Linear-style shell: a sidebar with the brand switcher and Ctrl K search at the top, grouped screens with labels, and the agent status and the light/dark switch at the foot; a one-row page header with a breadcrumb, the title, an (i) that explains the screen, the layout button and the dates.
- Every screen now opens with a row of headline numbers (with arrows and small trend lines) and one short status label; the old sentence moved into that label's (i).
- New charts for analysis: histogram, heatmap, box plot, bubble chart (profit and loss by size), pie, trend line with a 7-day average and band, and small multiples.
- Today, Profit and Ads are redone as the worked examples. The Ads API adds a read-only 7-day spend series per row for its sparklines. Rules for the other screens: `core/console/DESIGN.md` section 7.

**Console look: the Linear direction on Memory, Learning, Rules, Log, Traces, Settings, People and Setup.**
- Each of these screens now opens with the metric header (3-5 numbers, arrows, sparklines, one status word) and has an (i) by its title instead of a paragraph. Cards can be moved or hidden with Edit layout.
- Log: activity by day (choose a day to filter), moves by kind (donut), a weekday x time-of-day heatmap, moves by who, then a Linear-style feed (avatar, who, verb, what, money, time).
- Traces: Runs has runs per day (done vs failed), runs by kind, a run-time histogram, the slowest runs and the run table with a duration bar; a run's drawer leads with a Gantt timeline of its steps. Overview has Claude spend per day with a 7-day average, error rate, calls per tool, memory calls, slowest steps, models and failed run checks. History has moves by kind and by who above the feed. Evals has the pass-rate line, pass vs fail, the release gate with its recent results, and the cases.
- Settings: dry run, sending, control, actions that run alone and set-up progress in the header; the control dial, a set-up step track, the permission matrix with a Never/Ask/Auto share bar, channels, launch defaults and Appearance as cards.
- No API, route or number changed.

**Console look: the Linear direction on Data, Sources, Input costs, Shipping, Costs and Profit to Meta.**
- Every one opens with the metric header (3-5 numbers, arrows, sparklines, one status label) and has its explanation behind the (i) by the title; cards can be moved or hidden with Edit layout.
- Data: a 14-day freshness heat strip per source, source age against its limit, largest tables, table age by schema, tables by schema (donut), then the table browser.
- Sources: the flow map (source, how it comes, lands in, warehouse, checks, screens) with a status dot on every step, a status donut, rows and checks per source, then the table, apps, admin and Add a source.
- Input costs: price trend with a rolling average, gross profit per price move (sensitivity bars), the daily profit swing with its band, where the swing came from (waterfall), break-even against ROAS, exposure hedged vs open, the inputs table and the hedge form.
- Shipping: RTO by state (ranked bars against the account rate), RTO by state and payment mode (heatmap), the breakdown table, courier, campaigns into flagged areas and money lost by state; one empty state with one button when a brand has no shipping data.
- Costs: the ₹100 waterfall with the live edit preview, the cost mix (donut), the losses after the sale as one switch per tile, and the editor (products, per order, margins) with the edit log in its head.
- Profit to Meta: the four safety checks as a step track with their buttons, the switch card, what one order sends (price to value sent, as a waterfall), value sent vs revenue per day, orders by cost tier, losses counted, the route with its steps, the sent log and the five steps for using the events in Meta.

**Console look: the Linear direction on Actions, Approvals, Agent, Channels mix, Goals and Pacing.**
- Each opens with the metric header (3-5 numbers, one status label, one action) and has its explanation behind the (i) by the title; cards can be moved or hidden with Edit layout.
- Actions: a dense issue list (type, id, kind, name, confidence, checks, an impact bar with ₹ a month, Approve or Reject; J/K, A, R and Enter still work), what waits (donut), money at stake (histogram) and a proposal x rule heatmap of the safety checks.
- Approvals: the exact message per channel, channel readiness (keys and steps as meters; a row opens its steps), set-up steps, who may approve, what is filled in .env, outbox files by day, your calls (donut), decisions and the outbox. "Send a test email" is the header action.
- Agent: the loop diagram, a switches card (agent on/off, sending, dry run, last tick, next run), the thread, timers, wake-ups by hour (scripts vs AI), what woke it (donut), learned, memory and the run table. The 3-second refresh keeps drafts and does not re-animate.
- Channels mix and Pacing were already redone (MER trend with band, spend share donut, spend by week, claimed vs real; cumulative spend vs pace with a projection band, month-end bullets, weekday weights, sale-playbook Gantt).
- Goals: the trade-off scatter and next month's settings first, then the goal in force, the goal-points duel, the floors (value against each limit), the builder, results by metric, how it is scored, month by month and the decision record, all as cards.
- No API, route or number changed.

**Console look: the Linear direction on Budget, Stock, Simulator, Signals, Lift and Lessons.**
- Each opens with the metric header (3-5 numbers, arrows, one status label, one action) and has its explanation behind the (i) by the title; cards can be moved or hidden with Edit layout.
- Budget: profit after ads a month, spend, ROAS and revenue a day with arrows vs today and how far the curves miss in the header (it updates as the slider moves); the plan per campaign (slider, today vs plan bars, lock and pause), curve accuracy with the step test, what the next ₹ earns per campaign against break-even, the budget split today vs plan (stacked), step down or pause, and the response curves as small multiples.
- Stock: spend on sold-out products, sold out, running low, slow and proposals in the header; spend by stock status per ad set, the same as a donut, days of cover (histogram with the low and slow lines), margin by cover (bubbles), proposals, products (first 20, show all), ads on sold-out products and product sets. With no stock source: one line, one button, three steps and a faint preview.
- Signals: score, checks failing, fixes open, server per browser and purchase match quality in the header; the checks as dense rows with the 100-point strip, what rides on the tracking, the fix list, match quality, purchase events, ad checks, Meta vs store by month, Meta's share of sales and orders as a monthly heat strip, and where purchases fire (live vs test sites).
- Simulator, Lift and Lessons were finished in the first pass (response curve with its band and the plan point; iROAS ranges against break-even and Meta's claim with the test designer; kill-or-scale, effect sizes with intervals and the creative heatmap).
- No API, route or number changed.
