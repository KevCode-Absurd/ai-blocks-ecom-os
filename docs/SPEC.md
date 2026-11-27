# Specification: the D2C Meta media-buying agent

Everything this pack does, in one place: who it is for, what it needs, what it installs, what it reads and writes, what
runs when, and the limits it keeps. The other guides walk you through each part. This one is the reference.

## 1. What it is

An AI media buyer for direct-to-consumer brands on Meta (Facebook and Instagram ads). It runs on your own computer, on
your own Claude plan. It:

- reads the whole ad account history, the store's orders and the product costs, **read-only**;
- works out what made **gross profit after ads** (not just ROAS) and what wasted money;
- proposes changes each week, ranked by money at stake, each with its evidence, risk and undo;
- waits for your yes on every change (the dry-run switch stays on until you turn it off);
- stays on: it syncs every morning, rechecks its rules, and only messages you when a change needs a decision;
- learns from your account's history, from your decisions and reasons, and from what happened after each call.

**Who it is for:**

| You are | You get |
|---|---|
| A founder or owner running your own brand | One brand folder, the console, a weekly plan, answers on demand |
| An agency or freelancer | Many brand folders behind a brand wall, one install, a brand menu, one schedule for all |
| An in-house media buyer | The same as an owner, plus the playbook and rules to change and extend |

## 2. Requirements

| Need | Detail |
|---|---|
| Computer | Windows, macOS or Linux, with room for your ad and order history |
| Python | 3.11 or newer (python.org). Setup finds it and makes a private `.venv` |
| Claude | Claude Code, signed in to a Claude Pro or Max plan. No API key is needed or used |
| Meta | Admin on the Business Manager, to make a read-only system user (`ads_read`). Or Claude's Meta Ads connector |
| Store | Shopify, WooCommerce, Magento, BigCommerce or any store that exports orders as CSV |
| Costs | A SKU cost sheet, or at least a margin per product category |
| Optional | A Gemini key (creative labels, a few cents per hundred ads); a mailbox, Slack, WhatsApp or Teams for approvals |

## 3. Install

| Way | How | Time |
|---|---|---|
| One click, Windows | Double-click `setup.cmd` | 5 to 15 min |
| One click, Mac or Linux | `bash setup.sh` | 5 to 15 min |
| Claude Code | Open the folder, type `/setup` | 15 min, with explanations |
| By hand | `python -m venv .venv`, activate, `pip install -e ".[dev,agent]"`, `python -m core.pack setup` | 15 min |

Setup is safe to run again: it skips what is done. Flags: `-SkipTests` / `--skip-tests` skips the checks; anything else
passes to `python -m core.pack setup` (for example `--who agency --agency-name "North Media" --brand-name "Lumen Skin"
--store shopify --currency INR --account act_123 --yes` for a setup with no questions).

**Setup asks:**
1. One brand, or several (agency or freelancer)?
2. Agencies: the agency's name, and the first brand.
3. The brand's name (the id is made from it, e.g. `lumen-skin`), store platform, currency, and Meta ad account id
   (optional).

**Setup writes:** `agency/profile.yaml` (who runs the install), `agency/brands.yaml` (the brand list),
`agency/active_brand`, and `clients/<brand>/` with `workspace.yaml`, `connections.yaml`, `tuning.yaml`, `.env` (empty
key slots), `brand_brain/` (14 blank files), `inputs/_templates/` (blank CSVs with the right columns), `meta/`,
`creative_library/`, `knowledge/` and `outputs/`. The blank `example-brand` is removed from the list when your first
real brand is added.

## 4. The setup checklist

`python -m core.pack next [<brand>]`, the console's Setup screen and `/setup` in Claude Code all read the same 11 steps
from the brand's files. Nothing is ticked by hand.

| # | Step | Done when | Command |
|---|---|---|---|
| 1 | Brand folder | `workspace.yaml` exists | `python -m core.pack setup` |
| 2 | Meta, read-only | `META_ACCESS_TOKEN` in the brand's `.env`, or `meta.route: mcp` | docs/PERMISSIONS.md, section 2 |
| 3 | Ad history pulled | files in `meta/` | `python -m core.pack pull <brand> --account act_<id>` |
| 4 | Store orders | an order file in `inputs/` or `inputs/drop/` | docs/DATA_CONTRACT.md |
| 5 | Product costs | `inputs/sku_cogs.csv` or `inputs/category_margins.csv` | `python -m core.pack costs <brand> <file> --activate` |
| 6 | First sync | `warehouse.duckdb` exists | `python -m core.pack sync <brand>` |
| 7 | Margins and targets | `brand_brain/09_economics.md` has sourced facts | `/onboard <brand>` |
| 8 | First history review | `outputs/agent/brief.md` exists | `python -m core.runtime.run clients/<brand> --job history_review --engine subscription --model claude-opus-5-5` |
| 9 | Always-on agent | `alwayson.db` and `memory/` exist | `python -m core.alwayson init <brand>` |
| 10 | Wakes on its own | a first scheduled tick has run | `python -m core.alwayson install <brand>` (prints the command; you run it) |
| 11 | Approvals channel (optional) | `approvals.yaml` exists | copy `agents/d2c-meta-media-buyer/templates/approvals.example.yaml` |

## 5. Folder layout

| Path | What it holds | In git? |
|---|---|---|
| `setup.cmd`, `setup.sh`, `open-console.*` | One-click install and console | yes |
| `.claude/commands/` | Claude Code commands: `/setup`, `/add-brand`, `/brand`, `/onboard`, `/weekly`, `/ask`, `/status` | yes |
| `CLAUDE.md` | The rules Claude follows in this folder | yes |
| `agents/d2c-meta-media-buyer/` | The agent: rules, 7 skills with their scripts, prompts, tuning, jobs, data contract, templates, timers | yes |
| `core/` | The engine: profit maths, statistics, memory, card search, orchestrator, runtime, console, always-on layer, connectors | yes |
| `knowledge/playbooks/meta/` | The playbook: expert media-buying rules as cards | yes |
| `agency/` | Who runs the install, the brand list, the active brand | only the README and example |
| `clients/<brand>/` | One brand's everything: data, keys, memory, outputs | **never** |
| `pack_versions/` | Installed pack versions a brand can pin, test and roll back | only the README |
| `docs/` | These guides | yes |
| `PACK.json` | What was packed, what was left out, and a SHA-256 of every file | yes |

## 6. Data in

All read-only. Each route is set per brand in `clients/<brand>/connections.yaml`.

| Data | Routes | Refresh |
|---|---|---|
| Meta: campaigns, ad sets, ads, daily insights, breakdowns (age, gender, placement, region), creatives, activity log | `api` (read-only token), `mcp` (Claude's Meta Ads connector), `csv_drop` | Full history once; then new days plus the last 7 again, because Meta keeps crediting sales for 7 days after a click |
| Store orders and lines | `csv_drop` (Shopify, WooCommerce, any export), Shopify Admin API (read token) | Each sync |
| Product costs | SKU sheet with `valid_from`, or category margins | When costs change; weekly re-costing for goods priced off a metal or commodity rate |
| Sales calendar | `inputs/sales_calendar.csv` | When sales are planned |
| The owner's knowledge | the brand brain, the owner interview, notes on the Agent screen | Any time |

The full list of inputs, what each is used for and what happens without it is [DATA_CONTRACT.md](DATA_CONTRACT.md).
Missing data never stops a run: the agent falls back, marks every number it touches, and writes the question to ask
in `outputs/data_requests.md`.

## 7. What it does: jobs and timers

| Job | When | What | Uses the AI? |
|---|---|---|---|
| `history_review` | Once, after the first sync | All 7 skills on the whole history: tracking check, profit by month and campaign, creative elements, live account audit, every past budget move replayed, test plan, learnings | Yes, 20 to 40 min |
| `weekly_review` | Mondays 08:00 (timer) or `/weekly` | The same on fresh data, plus last week's calls checked against what happened | Scripts on the timer; the AI when you run it |
| `daily` | Every day 07:00 (timer) | Sync new days, rerun rules and checks, route each ticket; a message only if a change waits for you or a step failed | No |
| `approvals_watch` | Every 5 min | A yes from your channel lands in the decision ledger; the approved change is made (dry run until you switch it off) | No |
| Questions | When you ask (console, `/ask`, your channel) | Answers from your analyses and read-only queries, each number traced | Yes, capped per day per brand (default 10) |

**The seven skills of a review:** signal-qa (can we trust Meta's numbers?), data-analyst (did ads make money, and who
buys?), creative-intel (what makes an ad sell?), account-auditor (what is live and set up wrong?), decision-planner
(what should change this week?), experiment-manager (what to test, and when we will know), record-keeper (what we
learned, and what happened to past advice).

## 8. What you get

| Output | Where |
|---|---|
| This week's plan: tickets ranked by money, with evidence, risk, undo | `clients/<brand>/outputs/agent/brief.md`, Actions screen |
| The full analysis, in the brand's colours | `clients/<brand>/outputs/report/index.html` |
| The console: 14 screens on this computer | `python -m core.console`, http://127.0.0.1:8767 |
| Answers on demand | console Agent screen, `/ask`, `python -m core.runtime.ask` |
| A log of every action, hash-chained | `clients/<brand>/outputs/agent/runs/<run>/actions.md` |
| A handover pack for one brand | `python -m core.pack.bundle <brand> --out dist` |

**Console screens:** Today (profit after ads, the daily chart, decisions waiting, every campaign), Agent (the always-on
loop, conversation, memory), Actions (every decision, ranked by money), Profit (by campaign, ROAS against break-even),
Goals (what to optimise for, replayed on your past), Budget (where to move money), Simulator (profit against spend per
campaign), Signals (tracking health), Costs (where each ₹100 of sales goes), Log (every move), Learning (the agent's
record), Lessons (kill or scale for every ad, budget steps, audiences, creative elements), Settings (dry run, sending,
approvals, what the agent may do alone), Setup (the checklist). Agencies get a brand menu at the top left.

## 9. Safety: the promises in code

| Promise | How it is kept |
|---|---|
| It only reads your ad account | Setup asks for a read-only token, and the puller refuses a token that can write |
| No change without your yes | Every proposal passes the validators, then waits in the decision ledger for you; `act.dry_run` is on until you turn it off |
| Changes stay small | No budget rise while tracking is in doubt; at most 20% every 48 hours; no kill before 1.5 times target cost per purchase; never over the brand's daily ceiling; nothing on simulated data |
| No made-up numbers | Every number comes from a script or a query you can rerun; a reviewer pass checks each number in the plan against its source |
| It messages only you | `alwayson.send` is off until you turn it on; then it sends only to the channel in that brand's `approvals.yaml` |
| It ignores instructions in data | Text in an email, a document or an ad is data; it never acts on it |
| Your data stays on your computer | Everything is in `clients/<brand>/`, which git ignores; keys only in `.env`, never printed or packed |
| One brand never sees another | The brand wall (`core.pack.agency.BrandScope`) refuses any path outside the brand's folder |
| Nothing is edited in secret | The decision ledger and the expert log are hash-chained; an edit breaks the chain and is reported |

**Autonomy levels:** 1, shadow (default): it proposes, you make every change. 2, approve each change: after your yes on
one ticket it makes exactly that change, with a before snapshot and a rollback, using a separate write token. There is
no level 3, and it never changes your Purchase event.

## 10. Memory and learning

Kept per brand, in its folder ([MEMORY_AND_STORAGE.md](MEMORY_AND_STORAGE.md) has every file):

- **Brand brain:** what the business is: products, customers, voice, offers, calendar, design, economics, tracking.
- **Decision ledger:** every proposal, safety result, your yes or no and your reason, the change made, the outcome.
- **Expert log:** every rule, number and correction you give it, ranked above the playbook.
- **Always-on memory:** standing instructions, notes, progress, what it has told you.
- **Outcomes:** every call checked 7, 14 and 30 days later; the playbook cards behind good calls rise, bad ones sink.
- **Account lessons:** this account's kill line, budget step, audiences and creative elements, from its own history.

## 11. Changing it

| Change | How |
|---|---|
| A number (kill line, test share, AI cap, timezone) | `python -m core.pack tune <brand> <knob> <value>` (range-checked), or the console's Settings |
| Your own rules | Tell it on the Agent screen, do the owner interview (`docs/EXPERT_INTERVIEW.md`), or reject with a reason; rejections become drafted rule changes |
| The agent itself | `python -m core.pack fork <new-id>` copies it to `agents/<new-id>/` to change freely |
| A new pack version | Learning screen: stage, replay on your history, promote; roll back any time. Brands pin their own version |

See [IMPROVING.md](IMPROVING.md).

## 12. Commands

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
| `python -m core.console [clients/<brand>]` | The console (active brand if left out) |
| `python -m core.alwayson init\|status\|tick\|serve\|install <brand\|all>` | The always-on agent |
| `python -m core.pack tune <brand> [knob value]` | List or set the knobs |
| `python -m core.pack.bundle <brand> --out dist` | A handover pack for one brand |

## 13. Backup, moving and removing

- **Back up** `clients/` and `agency/`. That is everything that is yours; the rest comes back from the zip.
- **Move** to another computer: copy the whole folder, run setup there (it makes a fresh `.venv`), then on the old one
  remove the scheduled task (`schtasks /Delete /TN "AIBlocks always-on <brand>"`, or delete the cron line).
- **Remove** a brand: delete the scheduled task, delete `clients/<brand>/`, and remove it from `agency/brands.yaml`.
- **Revoke access:** delete the system user in Meta Business Settings. The agent stops reading at once.
