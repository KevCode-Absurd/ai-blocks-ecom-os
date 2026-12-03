# How AI Blocks D2C OS works

What the app does, area by area, how each part works, what runs when, and the promises it keeps. The other guides
each walk you through one job (see [README.md](README.md)). This one is the reference.

## 1. What it is

One app that runs a direct-to-consumer brand from one place, on your own computer, on your own Claude plan. It:

- reads your ad accounts, store orders, product costs and other sources, **read-only** by default;
- works out what made **gross profit after ads** (not just ROAS) and what wasted money;
- keeps one **Brand Brain**: the facts, voice and look of the brand, which every area reads and checks against;
- writes ads, emails, pages and articles with AI, then checks every line against the Brand Brain's facts;
- proposes changes ranked by money at stake, each with its evidence, risk and undo;
- waits for your yes on every change (dry run stays on until you turn it off);
- stays on: it syncs every morning, rechecks its rules, and only messages you when a change needs a decision;
- learns from your history, from your decisions and reasons, and from what happened after each call.

| You are | You get |
|---|---|
| A founder running your own brand | One brand folder, the console, a weekly plan, answers on demand, the money view |
| An agency or freelancer | Many brand folders behind a brand wall, one install, a brand menu, one schedule for all |
| An in-house team | The same as a founder, plus the playbooks and rules to change and extend |

A separate ads-only app, AI Blocks Media Buyer, lives in its own repo. This repo is the full OS.

## 2. The areas

Each area is an engine module (maths and data), a routes module the console calls, and one or more console screens
(`core/console/ui/screens/`). Every area reads the same brand folder.

| Area | Console group | What it does | Engine |
|---|---|---|---|
| Overall brand | top of the sidebar | Store revenue, blended ad spend across channels, blended MER and CAC, the founder headline, Brand Brain health | `core/engine/brand_overview.py`, `blended.py` |
| Brand Brain | top | The brand's facts, voice, products, customers, competitors and winning ads; the checker for every claim | `brand_brain.py`, `brand_grounding.py` |
| Coherence | top | Checks that the ad, the audience and the landing page say the same thing; ranks the gaps | `coherence.py` |
| Tests log | top | One change at a time (v1, v2, v3) in every area, with each result fed back to the playbooks | `experiment_log.py` |
| Meta ads | Meta Ads | Overview, Ads Manager, actions, analysis, plan next, launch, playbooks; the always-on media buyer | `core/console/desk*.py`, `launch*.py`, `playbooks.py`; the agent in `agents/d2c-meta-media-buyer/` |
| Google ads | Google Ads | Read-only sync or CSV, search terms and negatives, feed titles, headline checks, margin-based targets | `google_ads_desk.py` |
| Creative | Creative desk | Static ads, a staged video pipeline, Google ad copy, creators and influencers | `creative_desk.py`, `ai_design.py` |
| SEO and AEO | SEO & AEO | How AI answer engines see the brand, technical SEO, on-brand articles | `seo_desk.py` |
| Landing pages and CRO | Landing & CRO | Page speed, page builds from a URL or a template, CRO audits and tests, a Shopify theme section pack | `landing_desk.py` |
| Retention | Email & SMS | Email, flow, SMS, WhatsApp and push drafts, an audit and a calendar; push to Klaviyo and others as drafts | `retention_desk.py` |
| Founder money | Founder (when on) | P&L after tax and returns, cash flow, balance sheet, unit economics, shipping and RTO, a COGS calculator | `founder.py` |
| Stock and reorder | Founder (when on) | A sales forecast per product and part: when to order, how many, what it costs | `reorder.py`, `stock.py` |
| Weekly review, setup and data | Weekly review, Setup & data | Profit, budget, pacing, stock, signals, lift, simulator, lessons, costs, sources, memory, logs, settings | many, see `core/console/` |

**Who writes the copy.** AI writes and designs every email, page, article and ad (`core/engine/ai_writer.py`, the
"copywriting" job in `core/models.py`). The Brand Brain is only the source of facts and the checker: a number, price,
offer or strong claim the facts do not hold is caught and sent back. With no model reachable, a fact-only template
writes the draft and the draft says so.

**The Brand Brain** sits in `clients/<brand>/brand_brain/`. Nine files hold the living brain (`README.md`,
`brand-guidelines.md`, `products-and-positioning.md`, `customer-avatars.md`, `competitors.md`, `brain.md`,
`recent-changes.md`, `winning-ads.md`, `.claude/CLAUDE.md`, plus product images in `assets/`). The numbered files
`00` to `13` (identity, products, voice, offers and calendar, design, economics, tracking, learnings, open questions)
feed the ads engine; `09_economics.md` sets break-even ROAS and the kill and scale lines. Every fact carries a source:
`[observed]`, `[owner]`, `[inferred]` or `[missing]`. No source, no fact.

## 3. The Meta ads area in more depth

The Meta area is the oldest and deepest. A review runs seven steps. Each step is a **skill**: a short instruction
file (`agents/<agent>/skills/<skill>/SKILL.md`) plus the scripts that do its maths. The orchestrator runs the scripts,
then builds a **context pack** for the step: the results, the Brand Brain files that step needs, and the playbook
cards that match. The AI reads the pack, checks the numbers it leans on against raw data, and moves on.

| # | Skill | What it answers |
|---|---|---|
| 1 | signal-qa | Can we trust Meta's numbers? Purchases against real store orders, match quality |
| 2 | data-analyst | Did the ads make money, and who buys? Profit by month and campaign, audiences, customer value |
| 3 | creative-intel | What makes an ad sell? Every ad labelled and each label tested like for like; fatigue |
| 4 | account-auditor | What is live, and what is set up wrong? Fixed checks sized in money a month |
| 5 | decision-planner | What should change this week? Past moves replayed against what happened next; tickets |
| 6 | experiment-manager | What can we test, and when will we know? |
| 7 | record-keeper | What did we learn, and what happened to past advice? The report and dashboard |

Launch rules that hold (`core/console/launch*.py`, `agents/d2c-meta-media-buyer/launch_defaults.yaml`):

- Meta's Advantage+ creative changes and auto-translation (22 of them) are switched off on every ad we create.
- Mixed 9:16 and feed creatives stay in one broad ad set by default, and a carousel is never picked for a mixed
  batch. The buyer can split into two ad sets with one click.
- Top of funnel never defaults to a retargeting audience.
- A sale or event creative gets its own new campaign with an end date and an automatic pause, unless the buyer says
  to add it to an existing campaign.
- Every launch is logged with its pre-launch baseline and checked against what happened after.

Other Meta tools: the Copilot (the chat screen, or Ctrl+J on any screen) can plan actions now or at a set time;
scheduled actions run through the same approval path and respect dry run. Incrementality estimates stay labelled as
estimates, and the true-ROAS factor stays 1.0 until you confirm one. Stock proposals (sold-out products still
advertised) are proposals only. Profit to Meta (each order's gross profit sent through the Conversions API) is off
until you pass its four checks and switch it on ([PROFIT_TO_META.md](PROFIT_TO_META.md)).

The buyer desk's full spec is `core/console/PRD-buyer-desk.md`.

## 4. Three kinds of knowledge

1. **Your data and the maths on it.** Every number comes from a script or a query. The AI can also run read-only
   Python on your files for a number no script wrote. That Python cannot write, delete, use the network, or read
   outside your brand folder.
2. **The playbooks** (`knowledge/playbooks/<area>/`). Expert rules as cards: a claim, the reasoning, the steps, the
   exceptions, and when it applies. Cards are filtered to brands like yours (spend, orders a week, order value,
   market) before the AI sees them. Each card carries its track record on your account once used.
3. **You.** The Brand Brain, and the rules, numbers and corrections you give it ([EXPERT_INTERVIEW.md](EXPERT_INTERVIEW.md)).
   Your rules rank above every library card.

## 5. Data in

All read-only. Each route is set per brand in `clients/<brand>/connections.yaml`.

| Data | Routes | Refresh |
|---|---|---|
| Meta: campaigns, ad sets, ads, daily results, splits, creatives, change log | `api` (read-only token), `mcp` (Claude's Meta Ads connector), `csv_drop` | Full history once; then new days plus the last 7 again, because Meta keeps crediting sales for 7 days |
| Store orders and lines | CSV drop, Shopify or WooCommerce API (read scopes), Metabase | Each sync |
| Product costs | SKU sheet with `valid_from`, a Google Sheet, or category margins | When costs change; daily for goods priced off a metal or commodity rate |
| Google Ads, GA4, other ad channels | API, connector or CSV | Each sync, when connected |
| Email and messaging platforms | Klaviyo, WhatsApp Business, OneSignal (read, then drafts) | When you press Pull |
| Courier, gateway and platform bills (founder mode) | Files, a signed-in browser tab, or an API | Nightly when set up |
| Your knowledge | Brand Brain, the owner interview, notes on the Agent screen | Any time |

The ads engine's full input list is [DATA_CONTRACT.md](DATA_CONTRACT.md). Missing data never stops a run: the app
falls back, marks every number it touches, and writes the question to ask in `outputs/data_requests.md`. An area that
is not connected shows an empty state with the next step; it never borrows another area's numbers.

## 6. Jobs and timers

| Job | When | What | Uses the AI? |
|---|---|---|---|
| `history_review` | Once, after the first sync | All 7 Meta skills on the whole history | Yes, 20 to 40 min |
| `weekly_review` | Mondays 08:00, or `/weekly` | The same on fresh data, plus last week's calls checked | Scripts on the timer; the AI when you run it |
| `daily` | Every day 07:00 | Sync new days, rerun rules and checks, route each ticket; a message only if needed | No |
| `approvals_watch` | Every 5 min | A yes from your channel lands in the ledger; the change is made (dry run until you switch it off) | No |
| Questions and drafts | When you ask | Answers, emails, pages, articles, ads | Yes; the always-on agent is capped per day per brand (`alwayson.max_ai_runs_per_day`) |

The always-on layer lives in `core/alwayson/`. Scheduled work is scripts, so it does not use your plan overnight.

## 7. Safety: the promises in code

| Promise | How it is kept |
|---|---|
| It only reads your accounts | Setup asks for read-only access; the Meta puller refuses a token that can write |
| No change without your yes | Every proposal passes the validators, then waits in the decision ledger; `act.dry_run` is on until you turn it off |
| It never sends to your customers | Emails, SMS, WhatsApp and push are drafts; a push to a platform makes drafts only, after you see the exact payload |
| It never publishes for you | Pages, theme sections, articles and outreach are previews, exports or reversible local backups |
| Changes stay small | No budget rise while tracking is in doubt; at most 20% every 48 hours; no kill before 1.5 times target cost per purchase; never over the brand's daily ceiling; nothing on simulated data |
| No made-up numbers | Every number comes from a script or a query you can rerun; a reviewer pass checks each number in a plan |
| It messages only you | `alwayson.send` is off until you turn it on; then it sends only to the channel in that brand's `approvals.yaml` |
| It ignores instructions in data | Text in an email, a document, a page or an ad is data; it never acts on it |
| Your data stays on your computer | Everything is in `clients/<brand>/`, which git ignores; keys only in `.env`, never printed or packed |
| One brand never sees another | The brand wall (`core.pack.agency.BrandScope`) refuses any path outside the brand's folder |
| Nothing is edited in secret | The decision ledger and the expert log are hash-chained; an edit breaks the chain and is reported |

**Autonomy:** level 1, shadow (default): it proposes, you make every change. Level 2, approve each change: after your
yes on one ticket it makes exactly that change, with a before snapshot and a rollback, using a separate write token.
There is no level 3, and it never changes your Purchase event. Full detail: [PERMISSIONS.md](PERMISSIONS.md).

## 8. What you get

| Output | Where |
|---|---|
| The console | `python -m core.console` at http://127.0.0.1:8767, or the desktop app (`python -m core.desktop`) |
| This week's Meta plan: tickets ranked by money | `clients/<brand>/outputs/agent/brief.md`, the Actions screen |
| The full Meta analysis, in the brand's colours | `clients/<brand>/outputs/report/index.html` |
| Drafts from each area | `clients/<brand>/outputs/<area>_desk/`, and the area's screens |
| Answers on demand | the Agent screen, the Copilot, `/ask`, `python -m core.runtime.ask` |
| A log of every action, hash-chained | `clients/<brand>/outputs/agent/runs/<run>/actions.md` |

## 9. Folder layout

| Path | What it holds | In git? |
|---|---|---|
| `setup.cmd`, `setup.ps1`, `setup.sh`, `open-console.*` | One-click install and open | yes |
| `CLAUDE.md`, `.claude/commands/`, `.claude/skills/` | Rules and commands for Claude Code in this folder | yes |
| `core/engine/` | The area engines: maths, data, drafts | yes |
| `core/console/` | The console server and its routes; `ui/` is the plain-JS front end | yes |
| `core/` (the rest) | Sync, connectors, memory, card search, orchestrator, runtime, always-on, pack, desktop | yes |
| `core/test/` | The tests | yes |
| `agents/d2c-meta-media-buyer/` | The Meta agent: rules, 7 skills and their scripts, prompts, tuning, jobs, data contract | yes |
| `knowledge/playbooks/` | The playbook cards, one folder per area | yes |
| `workers/` | The optional Cloudflare worker for Profit to Meta | yes |
| `agency/` | Who runs the install, the brand list, the active brand | only the README and example |
| `clients/<brand>/` | One brand's everything: data, keys, memory, outputs | **never** |
| `pack_versions/` | Installed pack versions a brand can pin, test and roll back | only the README |
| `docs/` | These guides; `docs/prds/` holds the current product plans | yes |

## 10. Commands

| Command | What it does |
|---|---|
| `python -m core.pack setup` / `add-brand` / `next [brand]` | First run, add a brand, the checklist |
| `python -m core.pack brands` / `switch <brand>` | List brands, change the active one |
| `python -m core.pack pull <brand> --account act_<id>` | Read-only Meta history pull |
| `python -m core.pack sync <brand>` | New days in, warehouse rebuilt, checks, sync report |
| `python -m core.pack costs <brand> <file> --activate` | Match a SKU cost sheet to sold products |
| `python -m core.pack doctor <brand>` | Which data is present, a fallback, or missing |
| `python -m core.runtime.run clients/<brand> --job <job> --engine subscription --model claude-opus-5-5` | Run a review |
| `python -m core.runtime.ask clients/<brand> "<question>"` | Ask a question |
| `python -m core.pack.decide approve\|reject <brand> <ticket> --why "..."` | Record your decision |
| `python -m core.console [clients/<brand>]` | The console (the active brand if left out) |
| `python -m core.desktop` | The console in its own window |
| `python -m core.alwayson init\|status\|tick\|serve\|install <brand\|all>` | The always-on agent |
| `python -m core.pack tune <brand> [knob value]` | List or set the knobs |
| `python -m core.engine.founder clients/<brand>` | Rebuild the founder report |

## 11. Backup, moving and removing

- **Back up** `clients/` and `agency/`. That is everything that is yours; the rest comes back from the repo.
- **Move** to another computer: copy the folder, run setup there (it makes a fresh `.venv`), then on the old one
  remove the scheduled task (`schtasks /Delete /TN "AIBlocks always-on <brand>"`, or delete the cron line).
- **Remove** a brand: delete the scheduled task, delete `clients/<brand>/`, and remove it from `agency/brands.yaml`.
- **Revoke access:** delete the system user in Meta Business Settings, and remove the keys from the brand's `.env`.

## 12. Not in this version

- Hosted running: the computer must be on and awake for the nightly run.
- Placing purchase orders, publishing pages to a live store, or sending messages to customers. These stay with you.
- The setup interview runs in Claude Code (`/setup` and the two setup skills), not yet on the console's Setup screen.
