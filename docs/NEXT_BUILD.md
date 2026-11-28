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
