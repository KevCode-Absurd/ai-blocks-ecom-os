# How AI Blocks D2C OS works, end to end

This guide follows one brand from the moment you unzip the pack to the moment the app proposes its first change. It
says where every number comes from, what runs when, what the AI may do, and what it may never do.

Some examples use a **demo brand**: a large US games brand that sells on Shopify and runs Meta and Google ads. Its
products, prices and ads are public. **Every sales, spend, order, customer and cost number of the demo brand is made
up** by the demo generator (section 12). Use it to learn the app, never as a benchmark.

Contents

1. The big picture
2. What is in the folder
3. From download to first screen
4. How data gets in
5. The warehouse and the checks
6. The daily cycle
7. The console, area by area
8. Where each number comes from
9. The agents: how they decide
10. The safety rules, and where they live in code
11. Agency mode and founder mode
12. The demo brand and the demo generator
13. Running it: tunnel, server, desktop
14. When something looks wrong

## 1. The big picture

The app is a folder of Python code, playbook cards and agents. It runs on a computer or server you control. Your
Claude plan (Pro or Max, through Claude Code) does the AI work. Your data never leaves your machine except to the
sources it reads from and to Claude when the AI is asked a question.

```
 sources (read only)            your machine                                        you
 ------------------            ------------------------------------------------    -----------------
 Meta Ads           ---+       clients/<brand>/                                    console in a
 Shopify orders     ---+--->     inputs/, meta/        (raw files, one per source)  browser, phone
 Google Ads export  ---+           |                                                or desktop app
 GA4                ---+           v                                                     ^
 courier, gateway   ---+         warehouse.duckdb      (one database per brand)          |
 email tool         ---+           |                                                     |
 stock, costs       ---+           v                                                     |
                                 engines (profit, pacing, stock, creative, ...) --> outputs/ --+
                                   |                                                     |
                                   v                                                     |
                                 agents (propose)  --> Actions screen --> your yes --> Meta (dry run first)
```

Three ideas hold it together:

- **One folder per brand.** Everything about a brand lives in `clients/<brand>/`: its keys, raw files, database,
  memory, lessons and outputs. Code refuses paths outside that folder, so two brands can never mix.
- **Code does the maths, AI does the words.** Every number is computed by code you can run again. The AI explains,
  writes and designs. It never invents a number.
- **Nothing changes without your yes.** Agents propose. You approve in the console. Even then, changes stay a dry run
  until you switch dry runs off for that brand.

## 2. What is in the folder

| Path | What it is |
|---|---|
| `README.md`, `INSTRUCTIONS.md`, `HOW_IT_WORKS.md` | What the app is, how to install it, and this guide |
| `skills/d2c-os-agency.zip`, `skills/d2c-os-founder.zip` | The two Claude skills that run the setup with you |
| `setup.cmd`, `setup.ps1`, `setup.sh` | Create the Python environment and install everything |
| `open-console.cmd`, `open-console.sh` | Open the console for the active brand |
| `AI Blocks D2C OS.exe` | The Windows desktop app (a window around the same console) |
| `deploy/tunnel/` | Scripts that put the console on the web through a Cloudflare Tunnel |
| `deploy/server/` | Dockerfile, docker-compose, systemd units and a Caddy example for your own server |
| `core/` | The app: connectors, warehouse, engines, console, agents runner, safety gates |
| `agents/d2c-meta-media-buyer/` | The media buyer agent: its skills, setup questions, tuning knobs and scripts |
| `knowledge/` | Playbook cards: short rules from practitioners, each with its source and when it applies |
| `clients/example-brand/` | A blank brand to copy. Your brands go next to it |
| `agency/` | The brand list for agency mode (made on first setup) |
| `docs/` | Longer guides: data contract, permissions, agency, operating, spec |
| `CLAUDE.md`, `.claude/` | How Claude Code behaves in this folder, and its slash commands |

A brand folder, once set up:

| Path in `clients/<brand>/` | What it holds |
|---|---|
| `workspace.yaml` | Brand id, currency, store platform, market |
| `connections.yaml` | How each source gets in (API, connector, CSV). Never keys |
| `.env` | The keys. Git ignores it. The app never prints it |
| `brand_brain.json`, `brand_brain/*.md` | The Brand Brain: facts, voice, products, customers, margins, each with a source |
| `founder.yaml` | Founder mode settings: tax, fees, monthly costs, stock buys, loans |
| `goal.yaml`, `tuning.yaml` | The business goal, and the brand's overrides of the agent's knobs |
| `inputs/` | Raw files from the store, costs, Google, GA4, courier, stock, calendar |
| `meta/` | Raw files from Meta: structure, daily and monthly results, breakdowns, creatives |
| `creative_library/` | Every ad's media, copy and AI labels |
| `warehouse.duckdb` | The brand's database, rebuilt from the raw files |
| `outputs/` | Everything the engines and agents write: reports, proposals, traces |
| `memory/` | What the brand has taught the agent, and the decision ledger |

## 3. From download to first screen

This is the path a new client takes. [INSTRUCTIONS.md](INSTRUCTIONS.md) has every command.

1. **Unzip** the pack to a folder you will keep (for example `C:\D2C-OS` or `~/d2c-os`).
2. **Install the two tools it needs**: Python 3.11 and Claude Code. Sign Claude Code in to your Claude plan once (run
   `claude` in a terminal). The app never asks for an Anthropic API key.
3. **Run setup**: double-click `setup.cmd` on Windows, or `bash setup.sh` on Mac or Linux. It builds `.venv` and
   installs the app. It warns if your Python is not 3.11.
4. **Add the skill to Claude**: in Claude, add `skills/d2c-os-founder.zip` (one brand) or `skills/d2c-os-agency.zip`
   (many brands). Open Claude Code in the folder and say "set me up".
5. **Answer the setup interview.** The skill first asks where the app will run (tunnel, server or desktop) and does
   that install. Then it asks about the brand, one short question at a time: the store, the ad account, how you
   want costs read, your margins or cost sheet, your goal (profit first or growth first), your tax and fees (founder
   mode), and who else should see the console. Every answer is saved with its date, as "(owner, date)".
6. **Connect the sources.** For each source the skill shows the least access it needs and where to paste the key.
   Keys go in `clients/<brand>/.env`, never in chat. Meta can come through Claude's Meta Ads connector instead of a
   token.
7. **First sync**: `python -m core.pack sync <brand>`. It pulls history, builds the warehouse, runs every check and
   prints a sync report (section 5).
8. **Open the console**: `open-console.cmd`, the desktop app, or your tunnel address. Set the brand's console
   password the first time.
9. **Build the Brand Brain and run the first review**: in Claude Code, `/onboard <brand>`, then the history review
   (the command is in INSTRUCTIONS.md, section 4).
10. **Turn on the always-on agent** (optional, recommended): `python -m core.alwayson init <brand>`, then
    `python -m core.alwayson install <brand>` (or `all` in agency mode). From then on the daily cycle (section 6)
    runs by itself.

The first screen you see is the brand overview: revenue, ad spend across channels, MER and cost per new customer.

## 4. How data gets in

Each source has a route in `connections.yaml`. Every route reads only.

| Source | Routes | Lands in |
|---|---|---|
| Meta Ads | `api` (read-only token), `mcp` (Claude's Meta Ads connector) | `meta/campaigns.csv`, `adsets.csv`, `ads.csv`, `creatives.csv`, daily and monthly insights, breakdowns by age and gender, placement, device and region, `activity_log.csv` |
| Store orders | `shopify` API, the Claude Shopify connector, or `csv_drop` | `inputs/order_lines.csv` (one row per line, a hashed customer id, UTMs), `store_monthly.csv`, `store_daily.csv` |
| Product costs | `csv`, a Google Sheet, or a bill of materials | `inputs/sku_cogs.csv`, `cost_assumptions.csv`, `bom.csv`, `sku_recipe.csv` |
| Google Ads | CSV exports (API when connected) | `inputs/channel_spend_google_ads.csv`, `inputs/google_ads/` |
| Google Analytics 4 | read-only export or browser pull | `inputs/ga4/` |
| Courier, gateway | API or exports | `inputs/shipments.csv`, `shipping_ledger.csv`, `gateway_ledger.csv` |
| Email and SMS tool | read-only API | `outputs/retention_desk/platform/` (a snapshot of flows and campaigns) |
| Stock | store API or CSV | `inputs/stock.csv`, `stock_history.csv` |
| Calendar | the owner, plus a market calendar | `inputs/sales_calendar.csv` |

Rules every connector keeps:

- **No personal data lands.** Names, emails, phones and addresses are refused at the door (`core/connect/landing.py`
  stops the file). Customers are a one-way hash.
- **History is fetched once.** After the first pull, each sync fetches only the new days, plus Meta's last 7 days
  again (Meta keeps crediting sales for 7 days after a click).
- **Missing data never stops a run.** The app falls back (for example, a margin per category instead of exact costs),
  marks every number that used the fallback, and writes the question to ask you in `outputs/data_requests.md`.

## 5. The warehouse and the checks

`python -m core.pack sync <brand>` turns the raw files into `warehouse.duckdb`:

1. **Load.** Each file loads into a raw table. Every row gets a fingerprint, so only new or changed rows are written.
   Store files are the truth for orders: an order that left the file leaves the warehouse too.
2. **Build models.** Orders get their product cost, shipping, fees and gross profit (`core/engine/workspace.py`).
   Channel spend is blended across Meta and Google. The calendar marks sale days.
3. **Check.** The sync report shows each check. On the demo brand:

```
- Meta: campaigns add up to the account on 701 of 701 days (total gap 0.0%).
- Meta file vs warehouse spend: 2,496,786.04 vs 2,496,786.04.
- Duplicate rows: none.
- Revenue in the warehouse vs your report (inputs/store_monthly.csv): 0.0% apart.
- Order lines vs that report: 23 of 23 full months within 1%.
- Fresh to: Meta 2026-12-02 (1 day behind), orders 2026-12-02.
- Margin tier: POAS_EXACT.
```

(Demo numbers, made up.) If a check fails, the report says which one and what to do, and the console shows a warning
on every screen that uses those numbers.

**Margin tier** says how good the profit numbers are: `POAS_EXACT` (a cost for every product), `CATEGORY` (a margin
per category), or `FLAT` (one margin for all). Profit screens show the tier next to every profit number.

## 6. The daily cycle

With the always-on agent installed, a scheduler on your machine runs these steps. They are scripts, so they do not
use your Claude plan. The AI only runs when there is something to explain or decide.

| When | What runs | Command it uses |
|---|---|---|
| 07:00 every day | Sync: new days from every source, rebuild, checks | `core.pack sync` |
| right after | Engines: profit by ad, pacing, stock cover, sold-out products still spending, signal health, value rules | `core.pack run`, `core.act daily` |
| right after | Proposals: each one with money at stake, evidence, risk, and how to undo it | written to the Actions screen |
| every 5 minutes | Looks for your approvals and carries them out (dry run until you switch it off) | `core.alwayson tick` |
| Monday | The weekly review: what worked, what to stop, lessons for the brand's memory | the Lessons and Learning screens |

You get a message only when a change needs your yes or a step failed. A laptop that was asleep at 07:00 catches up
within 12 hours.

## 7. The console, area by area

The console runs on `127.0.0.1` (only your machine) and is reached through the desktop app, a tunnel or your server.
The sidebar groups screens as below. Ctrl+K finds any screen.

**The brand at a glance**

| Screen | What it shows |
|---|---|
| Brand overview | Store revenue, ad spend by channel, MER (sales over all ad spend), cost per new customer, trend by month |
| Brand Brain | Facts, voice, products, customers, offers, competitors, design, margins. Each fact shows its source |
| Coherence | Where the Brand Brain, the store and the ads disagree (prices, offers, claims) |
| Founder (money view) | Profit after every cost, line by line, then cash flow and a balance sheet (founder mode) |
| Stock and reorder | Days of cover per product, when to reorder and how many, the cash it needs (founder mode) |
| Channels mix | Spend and sales by channel, blended MER, new versus returning customers |
| Copilot | Ask anything about the brand. Answers cite the numbers they used |

**Meta Ads**

| Screen | What it shows |
|---|---|
| Today | Spend, sales, return on ad spend and profit so far today against the same weekday last week |
| Ads manager | Every campaign, ad set and ad with spend, sales, ROAS, profit after product cost, and status |
| Actions | The agent's proposals. Approve or reject each one, with a reason |
| Analysis | Why results moved: the drivers (spend, CPM, click rate, conversion rate, order value) and where |
| Plan next | A ranked plan for the week: what to scale, cut, test and launch |
| Launch | A launch studio: build a campaign from the brand's defaults. Saved as a draft |
| Playbooks | The rules the agent follows, with the card each comes from |

**Google Ads**: an overview by campaign, search terms to block and keyword ideas, an account audit, feed title fixes
and headline checks.

**Creative desk**: image ads art-directed from the brand guide, video scripts, Google ad copy, influencer briefs. The
creative library behind it labels every ad (section 8).

**SEO and AEO**: how AI answer engines describe the brand, a site audit with fixes, article drafts.

**Landing and CRO**: page drafts from the brand guide and live site, a conversion audit, page speed. Exports as HTML
or a Shopify section, never published by the app.

**Email and SMS**: an overview of flows and campaigns from the email tool, email and SMS drafts, missing flows sized
to the brand. Drafts only.

**Weekly review**

| Screen | What it shows |
|---|---|
| Profit | Gross profit after ads for every campaign, ad set and ad. The kill line and scale line come from your margins |
| Budget | Where the next dollar should go, using spend curves for each campaign |
| Pacing | Spend against the month's plan, and the sales target |
| Stock | Ads still spending on products that are sold out or about to be |
| Experiments | Tests running and their results |
| Signals | Pixel and Conversions API health: match quality, coverage, duplicates, delay |
| Lift | How much of Meta's claimed sales are really extra (holdouts and tests) |
| Simulator | What happens to profit if you move budget, change price or change the margin |
| Lessons | What the account has taught the agent, with the evidence |
| Value rules | Which audiences, places and ages are worth more, from the brand's own orders |
| Agent, Approvals, Goals | The agent's runs, the approval history, and the business goal |

**Setup and data**: Data (every source and its freshness), Sources, Input costs, Shipping, Costs, Profit to Meta
(Conversions API), Memory, Learning, Rules, Log, Traces (every AI run with its cost), People (who sees what), Setup and
Settings.

## 8. Where each number comes from

| Number | Computed from | Code |
|---|---|---|
| Revenue | Order lines: price paid after discount, before tax and shipping charged. Refunds are taken off for net revenue | `core/engine/workspace.py` |
| Gross profit | Net revenue minus product cost (exact per SKU, or the category margin), shipping, packing and payment fees | `core/engine/workspace.py` |
| ROAS | Meta's purchase value over spend, at the brand's attribution setting (usually 7-day click, 1-day view) | warehouse models |
| Profit after ads | Gross profit of the sales Meta claims, minus spend. Meta's claim is a floor; the store total is a ceiling | `core/engine/profit` |
| Break-even ROAS | The ROAS at which profit after ads is zero, from your real margins | `core/engine/founder.py` |
| MER | Store revenue over all ad spend (Meta plus Google) | warehouse models |
| Founder P&L | Every order's money: price, discount, tax, refund, product cost (bill of materials), shipping (courier ledger), gateway fee (gateway ledger), platform bills, ads, monthly costs, stock buys, loans | `core/engine/founder.py` |
| Stock cover | On hand plus incoming, over the last 30 days of unit sales | `core/engine/stock.py` |
| Creative labels | AI labels on each ad (hook, angle, offer, format, people shown, text on screen, video beats) | `creative-intel` scripts |
| What wins | A regression of each label on results, with seasonality and role removed, 90% ranges, and a false-discovery check | `creative_regression.py`, `creative_deep.py` |

**The creative pipeline** reads each ad's video or image and copy and asks Gemini (a key you add once) to label it:

1. `gemini_tag.py`: hook, angle, offer, format, talent, setting.
2. `gemini_script.py`: each video as beats with timestamps (hook, problem, demo, proof, offer, call to action).
3. `visual_tag.py`: shot type, style, text on screen.
4. `offer_scan.py`: which offer each ad carries.
5. `creative_regression.py`: which labels sell, judged against the same month and the same campaign role.
6. `creative_deep.py`: what wins for which age and gender, in which placement, at which video length, with which copy.

A label is only called a winner when it is "firm": its 90% range stays above 1.0 after the false-discovery check.

## 9. The agents: how they decide

The media buyer agent reads the outputs of the engines, the brand's goal and the playbook cards, then writes
proposals. Each proposal has:

- the change (for example "raise ad set X budget from $900 to $1,080 a day");
- the money at stake and the evidence (numbers with their source);
- the risk, and how to undo it;
- the playbook card it follows.

Code gates check every proposal before you see it. Examples: no budget rise above the brand's 48-hour limit (20% by
default), no budget rise while tracking is in doubt, no spend on sold-out products, a kill only after enough spend to
judge (a multiple of the target cost per order).

The agent's knobs live in `agents/d2c-meta-media-buyer/tuning.yaml`, with a minimum and maximum for each. A brand can
override them in its own `tuning.yaml`, only inside those bounds. `python -m core.pack tune <brand>` lists every knob.

**Memory.** What the agent learns about a brand goes to `clients/<brand>/memory/`, with its evidence. Every decision
and your answer goes to the decision ledger, which the agent can read but never edit.

## 10. The safety rules, and where they live in code

| Rule | What it means | Where |
|---|---|---|
| No change without your yes | Agents propose. Changes need your approval and autonomy level 2 | `core/act/` gates |
| Dry run first | Approved changes are logged, not sent, until `act.dry_run` is false for that brand | brand `tuning.yaml` |
| Drafts only to customers | Email, SMS, WhatsApp, push, pages and theme changes are drafts. Nothing is sent or published | retention, landing and SEO desks |
| Keys stay in `.env` | Never printed, logged or copied | `core/env_util.py` |
| Your Claude plan only | The app removes any Anthropic API key from its own environment | agent runner |
| No personal data | Refused at the landing step | `core/connect/landing.py` |
| The brand wall | Code refuses paths outside the brand's folder | `core/pack` scope |
| Read-only sources | Every pull reads only | connectors |

## 11. Agency mode and founder mode

| | Agency | Founder |
|---|---|---|
| Brands | Many, with a brand menu at the top left | One |
| Founder screens | Off (each brand can turn them on in `founder.yaml`) | On |
| Setup | The media-buyer setup per client | The same, plus tax, fees, monthly costs, stock buys, loans |
| Always-on | `alwayson install all`: one schedule wakes every brand in turn | One brand |
| Passwords | One console password per brand; personal links per person | One |
| Skill | `d2c-os-agency` | `d2c-os-founder` |
| Sales CRM | On: leads, pipeline, calls, proposals, contracts, onboarding | Off |
| First-time checklist | Per new client, built from the access link the client fills in | One "what we can see" checklist for your own brand |

In agency mode a lesson from one client is never used on another. Each brand's memory, ledger and outputs stay in its
own folder.

**The agency CRM** (agency mode only) runs the path from first contact to a live client in the same app. Leads come
in from Calendly, Google Calendar and Meta lead forms. Sales calls come in as transcripts from Fireflies, Zoom, Google
Meet, other note takers, or a file you upload. Each call is scored against a rubric you can edit, with the exact quote
as evidence. Each salesperson gets a scorecard and two things to work on, and the team gets a library of what wins.
Proposals and contracts go out as signing links. When a signed client fills in the access link, the app creates the
new brand and its setup checklist. Nothing goes to a prospect until you click send. Full guide: `CRM.md`.

## 12. The demo brand and the demo generator

The demo generator writes the same raw files the real connectors write, for a brand with no live accounts, so you can
see every screen full. Then it runs the normal sync, so the real pipeline builds the warehouse.

```
python -m core.demo example                           # a made-up brand (clients/sample-card-co), built and synced
python -m core.console clients/sample-card-co         # open it: every screen filled, every number made up
python -m core.demo build clients/<demo-brand>        # your own demo brand from its demo_spec.yaml
python -m core.demo check clients/<demo-brand>        # print revenue, margins and ad share per year
```

The quickest way to see the whole app before you connect anything is the first two lines. It takes a few minutes
and needs no account, key or internet.

What you need in the brand folder:

- `demo_spec.yaml` with `demo: true`: the brand, its yearly revenue and seasonality, order size, discounts, channels,
  Meta and Google campaigns with their return on spend, costs, the calendar, search terms and the brand's voice. Every
  brand fact lives here, never in the code. Start from `core/demo/example_spec.yaml`, a made-up brand.
- `inputs/source/products.json`: the store's public product list (titles, SKUs, prices).
- `inputs/source/ad_library/ads.json` and `creative_library/media/ad_library/`: public ads (copy, images, videos)
  from the Meta Ad Library.

The demo brand is offline on purpose: no token, no store domain, so nothing can reach Meta, Shopify or Google. Its
`workspace.yaml` says `demo: true`.

The demo brand in this guide, as the generator wrote it (all made up):

| | 2025 | 2026 to 2 Dec |
|---|---|---|
| Revenue | $8.27M | $8.70M (about $10.5M with December) |
| Orders | 210,308 | 217,553 |
| Average order | $39 | $40 |
| Gross margin | 70.2% | 70.4% |
| Meta spend, share of revenue | $1.22M, 14.9% | $1.28M, 14.8% |
| Google spend, share of revenue | $0.49M, 6.0% | $0.52M, 6.0% |
| Left after product cost, shipping, fees and ads | 39.1% | 39.4% |
| Net before tax, after fixed costs | 26.1% | 27.0% |

## 13. Running it: tunnel, server, desktop

| Way | How it works | Start it |
|---|---|---|
| Desktop app | A window around the console, on your Windows laptop. Runs while the laptop is on | `AI Blocks D2C OS.exe` |
| Cloudflare Tunnel | The console runs on your computer on `127.0.0.1:8767`. `cloudflared` gives it an https address. A quick tunnel to try it; a named tunnel on your own domain with Cloudflare Access for real use | `deploy/tunnel/start-tunnel.ps1` or `.sh` |
| Own server | Docker Compose runs two services: the console (published on the server's `127.0.0.1` only) and the always-on tick every 15 minutes. Caddy gives it https on your domain. `clients/` and `agency/` sit on a volume you back up | `docker compose up -d` in `deploy/server/` |

In every way, people from outside sign in with the brand's console password or their own personal link.

**Putting it on your own web address.** With a named tunnel: add your domain to Cloudflare, run
`cloudflared tunnel login`, create the tunnel, point a name such as `ads.yourbrand.com` at it in `config.yml`, and
protect it with Cloudflare Access (only your team's emails). With a server: point an `A` record for the same name at
the server, put that name in the `Caddyfile`, and Caddy gets the certificate by itself. The app is never installed
inside your store or your website: your website stays as it is, and the console lives at its own address.

## 14. When something looks wrong

| What you see | What to do |
|---|---|
| A screen says "No data yet" | Run the first sync: `python -m core.pack sync <brand>` |
| A number has a warning | Hover it: it names the check that failed or the fallback it used |
| Numbers look wrong | `python -m core.pack doctor <brand>` lists every source as present, a fallback, or missing |
| The daily run failed | Read `clients/<brand>/outputs/act/daily_run.md` |
| A question says "deferred" | The Claude plan's limit was reached. It retries by itself |
| The desktop app's jobs fail | `.venv` was made with a Python other than 3.11. Install 3.11, delete `.venv`, run setup again |
