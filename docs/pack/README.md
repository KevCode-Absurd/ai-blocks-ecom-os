# AI Blocks D2C OS

Run your whole D2C brand from one place: Meta and Google ads, creative, landing pages, SEO, email and SMS, stock, and
your real profit. AI does the writing, the design and the analysis. Your Brand Brain keeps it true and on brand.
Nothing goes live without your yes.

It runs on a computer or server you control, on your own Claude plan. Your brand's data stays in your own folder.

**To install it, open [INSTRUCTIONS.md](INSTRUCTIONS.md)**, or add one of the two skills in `skills/` to Claude and
say "set me up". The rest of this page explains what the app is and how it works.

## What is in this folder

| Path | What it is |
|---|---|
| `INSTRUCTIONS.md` | Setup, step by step, for each of the three ways to run it |
| `skills/` | Two Claude skills that ask the setup questions and do the install with you: `d2c-os-agency.zip` and `d2c-os-founder.zip` |
| `setup.cmd`, `setup.sh` | One-click setup (Windows, and Mac or Linux) |
| `open-console.cmd`, `open-console.sh` | Open the console for the active brand |
| `deploy/` | The Cloudflare Tunnel scripts (`deploy/tunnel/`) and the server files (`deploy/server/`) |
| `core/`, `agents/`, `knowledge/` | The app: its maths, its agents, and the playbook cards it draws on |
| `clients/` | One folder per brand. `example-brand` is a blank example. Your brands go here |
| `docs/` | The full guides. Start with `docs/START_HERE.md` |
| `CLAUDE.md`, `.claude/` | How Claude Code works in this folder, and its slash commands (`/setup`, `/weekly`, `/ask`) |

## The areas

Every area reads the same brand folder, so what one learns, the others use.

| Area | What it does for you |
|---|---|
| **Brand Brain** | Holds your brand's facts, voice, products, customers, offers, competitors, look and margins. Every fact has a source: seen in your data, said by you, our reading to confirm, or missing. It checks every word and design the AI makes, and removes wrong claims before you see them |
| **Overview** | Store revenue, ad spend across channels, MER (sales divided by all ad spend), and cost per new customer, in one place |
| **Meta ads** | Today's numbers, an ads manager, profit by ad, a ranked plan for the week, a launch studio and playbooks. It works out what made money after ads and product costs, not just ROAS. The always-on media buyer watches the account every day |
| **Google ads** | An overview, search terms to block, keyword ideas, an account audit, feed title fixes and headline checks. Works from CSV exports until the Google Ads API is connected |
| **Creative** | Image ads art-directed by AI from your brand guide, video scripts, Google ad copy, influencer briefs and deals. A creative library that labels every ad (hook, offer, format, who is shown) and tests which labels sell |
| **Landing pages and CRO** | Page drafts designed from your brand guide and your live site, a conversion audit with ranked fixes, page speed checks, and exports as HTML or a Shopify section |
| **SEO and AI search** | A site audit with fixes, how AI answer engines (ChatGPT, Gemini, Perplexity) describe your brand, and on-brand article drafts |
| **Retention** | Email, SMS, WhatsApp and push drafts and flows sized to your stage, an audit and a calendar. Sent to Klaviyo, WhatsApp or OneSignal as drafts only |
| **Stock and reorder** | Live stock from your store, a sales forecast per product, when to reorder and how many, the cash it needs, and ads still spending on sold-out products |
| **Founder money view** | Profit after every cost, line by line: sales, discounts, returns, tax, product cost, shipping, fees, ads, other marketing and fixed costs. Cash flow and a balance sheet |
| **Profit** | Gross profit after ads for every campaign, ad set and ad, using your real product costs. The kill line and the scale line come from your own margins |

The console groups these in its sidebar: the brand at a glance, Meta Ads, Google Ads, Creative desk, SEO and AEO,
Landing and CRO, Email and SMS, Founder, Weekly review, and Setup and data. Ctrl+K finds any screen.

## Two modes: agency and founder

| | Agency mode | Founder mode |
|---|---|---|
| **For** | Agencies, freelancers and media buyers running ads for several brands | One founder running their own brand |
| **Brands** | Many. A brand menu at the top left. Each brand has its own folder, keys, data, memory, schedule and console password | One |
| **Setup** | The media-buyer setup for each client: ads, orders, product cost, break-even | The founder setup: the same, plus stock buys, monthly costs, loans, tax and cash |
| **Founder screens** | Off (each brand can turn them on) | On: money view, stock and reorder |
| **People** | Per client: who sees which brand, with which role, and whether they see costs and profit | The founder, plus any helper they add |
| **Always-on agent** | One schedule wakes every brand in turn (`alwayson install all`) | One brand |
| **Weekly** | A review and a report per client | One review |
| **Skill** | `d2c-os-agency` | `d2c-os-founder` |

**The brand wall.** In agency mode, every brand lives only in `clients/<brand>/`. The code refuses any path outside the
brand's folder, so a run for one client can never read another's. Lessons stay with their brand: what one account
teaches is never used on another.

## Agencies: clients and pipeline (the CRM)

Agency installs also get a sales area in the console, under **Clients & pipeline**: a pipeline of leads (board, table
or calendar) fed by CSV, Calendly, Google Calendar and Meta lead forms; recorded sales calls from Zoom, Google Meet,
Fireflies, Fathom, tl;dv, Otter, Read.ai or a file, each scored against a rubric with a quote behind every score;
coaching cards for each salesperson and a playbook the owner approves; proposals and contracts with a signing link; and
an access page that collects what the app needs before **Create client**. Nothing is sent to a prospect from the
console: links and follow-up emails are drafts you copy. Calls stay in `agency/crm/` on your machine. The full guide is
[CRM.md](CRM.md).

## Three ways to run it

| Way | Pick it when | What you need |
|---|---|---|
| **A. A web app on your own computer, through a Cloudflare Tunnel** | You want it on your phone or shared with your team, and your computer is on during the day | Python 3.11, Claude Code, cloudflared (free) |
| **B. Your own server** (Docker, or a plain Linux box) | You want it always on, with your laptop closed. Best for agencies | A small Linux server (about $5 to $20 a month), Docker, a domain |
| **C. The Windows desktop app** | You work on one Windows laptop and want it to feel like an app | Python 3.11, Claude Code |

In every way, the console can only be reached from the machine it runs on (`127.0.0.1`). From anywhere else, people
come in through the tunnel or Caddy (https), and they must sign in: with the brand's console password, or with their
own personal link. Each way is written out in [INSTRUCTIONS.md](INSTRUCTIONS.md).

**Try it first with a made-up brand.** Before you connect anything, run `python -m core.demo example`, then
`python -m core.console clients/sample-card-co`. You get every screen filled with invented numbers, with a note on
each screen that says so. Delete the `clients/sample-card-co` folder when you are done.

## What data it needs

The minimum to start: **Meta** (a read-only token, or Claude's Meta Ads connector), your **orders** (a store key or an
export), and your **product costs** (a cost sheet, or a margin per category). Everything else makes it better and can
come later: shipping and returns, Google Ads, Google Analytics, your email tool, stock, your brand documents.

The full list, what each input is used for, and what happens when one is missing: [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md).
Missing data never stops a run. The app falls back, says so on every number it touches, and writes the question to
ask you in `outputs/data_requests.md`.

## The safety rules

1. **No change without your yes.** Nothing in Meta is created, changed, paused or deleted unless you approved that
   exact change and the brand is at autonomy level 2. Until then it proposes, with the money at stake, the evidence,
   the risk and how to undo it. Safety checks in code block risky changes (for example, no budget rise while tracking
   is in doubt). Approved changes stay a dry run until you switch the dry run off.
2. **Drafts only to customers.** Email, SMS, WhatsApp, push, pages and theme changes are drafts or previews. The app
   never sends, schedules or publishes to your customers or your live store.
3. **Keys stay in `.env`.** Each brand's keys live in `clients/<brand>/.env`, which git ignores. The app never prints,
   logs or copies them. Never paste a key into chat.
4. **Your Claude plan, never an API key.** The AI runs through Claude Code, signed in to your Claude plan (Pro or
   Max). The app removes any Anthropic API key from its own environment, so it can never bill an API account.
5. **No maths in the model.** Every number comes from code or a query you can run again. The AI explains numbers; it
   does not invent them. Meta's own sales claim is a floor; your store's total is a ceiling.
6. **Read-only by default.** Every data pull (Meta, store, courier, Google, email tool) reads only. Ask for read-only
   keys.

## The daily sync

Once the always-on agent is on, every morning at 07:00 it:

1. fetches the new days from each source (plus the last 7 days of Meta again, because Meta keeps crediting sales for
   7 days after a click). History is never fetched twice;
2. rebuilds the brand's warehouse and checks that Meta's days add up and that revenue matches the store;
3. reruns the rules: profit by ad, sold-out products, tracking health, pacing;
4. writes proposals for you, and messages you only when a change needs your yes or a step failed.

On Mondays it runs the weekly review. Every 5 minutes it checks for your approvals. All of this is scripts, so it does
not use up your Claude plan. The AI runs when you ask a question or run a review, up to 10 times a day per brand by
default. On a laptop it runs only while the laptop is on and awake; a missed 07:00 run catches up within 12 hours.

## Your week

| When | What | Where |
|---|---|---|
| Every morning (automatic) | Sync, rules, checks. A message only if you need to act | Agent screen |
| When a message comes | Approve or reject each change, with a reason | Actions screen |
| Monday (automatic) | The weekly review | Lessons and Learning screens |
| Any time | Ask it anything, or tell it what to remember | Agent screen, or `/ask` in Claude Code |
| Monthly | New costs and stock buys. Answer its open questions | Costs, Founder, `brand_brain/13_open_questions.md` |

## Troubleshooting

| What you see | What to do |
|---|---|
| `ModuleNotFoundError` | Setup did not finish. Run `setup.cmd` or `bash setup.sh` again |
| "No data yet" on a screen | Run the first sync: `python -m core.pack sync <brand>` |
| "No brand yet" | Run setup, or `python -m core.pack setup` |
| The console link asks you to sign in, and the password fails | The console is showing another brand. Each brand has its own password. Check the brand menu, or set that brand's password |
| A question says "deferred" | Your Claude plan's limit, or today's cap, was reached. It tries again by itself |
| "Cannot sign in" to Claude | Run `claude` in a terminal and sign in to your plan (on a server, see `deploy/server/README.md`) |
| The desktop app's jobs fail, but the console in a browser works | The `.venv` was made with a Python other than 3.11. Install 3.11, delete `.venv`, run `setup.cmd` again |
| The daily run failed | Read the message, then `clients/<brand>/outputs/act/daily_run.md` |
| Numbers look wrong | `python -m core.pack doctor <brand>`: it lists every source as present, a fallback, or missing, and what each gap costs |
| Anything else | `python -m core.pack doctor <brand>`, then `python -m core.alwayson status <brand>` |

## More

- [INSTRUCTIONS.md](INSTRUCTIONS.md): setup, step by step.
- [CRM.md](CRM.md): the agency CRM, call scoring and coaching.
- [docs/START_HERE.md](docs/START_HERE.md): from install to first use, in detail.
- [docs/SPEC.md](docs/SPEC.md): how every area works.
- [docs/PERMISSIONS.md](docs/PERMISSIONS.md): the least access to give, every key, approvals.
- [docs/AGENCY.md](docs/AGENCY.md): running many brands.
- [docs/OPERATING.md](docs/OPERATING.md): week-to-week use.
