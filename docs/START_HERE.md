# Start here: from the zip to an agent that runs itself

This is the one path from an unzipped folder to a working Meta media buyer. By the end, it keeps its own data up to
date, learns from your account and your decisions, and talks to you in the console. Each step says what to do, what
you should see, and where to read more.

**Time:** about 2 hours of your attention, spread over a day. Most of it is getting access to your data.
**Cost:** your Claude plan (Pro or Max). A Gemini key is optional, at a few cents per hundred ads.

| Step | What you end up with | Time |
|---|---|---|
| 0. Before you start | the accounts and tools in hand | 10 min |
| 1. Install and set up (one click) | the code runs, its tests pass, your brand folder is made | 15 min |
| 2. Agencies: more brands | one folder per brand, a brand menu in the console | 5 min a brand |
| 3. Connect your data (read-only) | a Meta token, your orders, your costs | 30 to 60 min |
| 4. First sync | your warehouse, built once | 5 to 30 min, unattended |
| 5. Tell it about the business | margins, targets, voice | 30 min |
| 6. First history review | what made money, what wasted it, this week's plan | 20 to 40 min, unattended |
| 7. Open the console | every screen with your numbers | 2 min |
| 8. Switch on the always-on agent | it wakes itself, syncs daily, tells you when to act | 10 min |
| 9. Approvals in your own channel | yes/no from email, Slack or WhatsApp | 15 min |
| 10. Week to week | 15 minutes a week | |

---

## 0. Before you start

You need:
- **A computer you control:** Windows, macOS or Linux, with Python 3.11 or newer (python.org).
- **Claude Code, signed in to your Claude plan.** Install it from claude.com/claude-code, run `claude` once in a
  terminal and sign in. The agent thinks on your plan, and no API key is needed or used.
- **Admin on your Meta Business account**, so you can make a read-only system user (step 3).
- **Your store orders:** a Shopify or WooCommerce order export, or API access.
- **Your product costs**, or at least a margin per category.

Everything about your brand stays in `clients/<brand>/` on your computer. Git ignores it, and it never leaves the
machine unless you copy it somewhere.

## 1. Install and set up: one click

Unzip into an empty folder, then:

| Computer | Do this |
|---|---|
| **Windows** | Double-click **`setup.cmd`** |
| **Mac or Linux** | Open a terminal in the folder and run `bash setup.sh` |
| **Claude Code** | Open the folder in Claude Code and type **`/setup`**. It runs the same steps with you and explains each one |

Setup does five things, and you can run it again any time (it skips what is done):
1. finds Python 3.11 or newer;
2. makes a private environment in `.venv` and installs the agent;
3. runs the agent's checks (every test should pass);
4. checks that Claude Code is installed;
5. asks who you are, then makes your first brand folder.

**The questions it asks:**

| Question | Why |
|---|---|
| Do you run your own brand, or ads for several brands (agency or freelancer)? | An agency install keeps every brand behind its own wall, with a brand menu in the console |
| Agencies: your agency's name, and which brand to set up first | You add the others later with `python -m core.pack add-brand` |
| The brand's name, store platform and currency | The folder `clients/<brand>/`, and how sales are read |
| The Meta ad account id (`act_...`, in the Ads Manager address bar) | So the history pull knows where to read. You can add it later |

**You should see** a checklist like this, with the next step and its command:

```
Lumen Skin (lumen-skin): 1 of 10 setup steps done
  [x] Brand folder           a private home for this brand's data
  [ ] Meta, read-only        the agent can read the ad account
  ...
Next: Meta, read-only
  put META_ACCESS_TOKEN in clients/lumen-skin/.env (docs/PERMISSIONS.md, section 2)
```

Run `python -m core.pack next` at any time to see it again. The console's **Setup** screen shows the same path.

The brand folder holds a blank brand brain, input templates, settings, `connections.yaml` (where the data comes from)
and a `.env` file with empty slots for your keys. Keys go in that file, and nowhere else.

**Doing it by hand instead:**

```bash
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -e ".[dev,agent]"
python -m pytest core/test -q
python -m core.pack setup
```

On Windows, if any command prints `UnicodeEncodeError`, run `$env:PYTHONIOENCODING="utf-8"` in PowerShell first.

## 2. Running several brands (agencies)

Skip this if you run one brand. Each brand you add gets its own folder, keys, data, memory and schedule. A run for one
brand cannot read another brand's folder: the code refuses it.

```bash
python -m core.pack add-brand          # the same questions, for the next brand
python -m core.pack brands             # the list; * marks the brand every command uses
python -m core.pack switch <brand>     # change the active brand
```

In the console, the brand name at the top left becomes a menu: pick a brand to switch. The whole guide for agencies is
[AGENCY.md](AGENCY.md).

## 3. Connect your data (read-only)

1. **Meta.** Make a system user with view-only access to the one ad account. Give it a token with `ads_read` only,
   and put the token in `clients/my-brand/.env` as `META_ACCESS_TOKEN`. The step-by-step, with screenshots of where
   to click, is in [PERMISSIONS.md](PERMISSIONS.md), section 2. The agent refuses a token that can write.
   **No token?** Claude's Meta Ads connector works instead: see
   `agents/d2c-meta-media-buyer/runtime/meta_pull_via_connector.md`.
2. **Orders.** Put your store's order export in `clients/my-brand/inputs/drop/`. Shopify and WooCommerce API access
   also works. Hash or drop customer names, emails and phones first ([PERMISSIONS.md](PERMISSIONS.md), section 4).
   Which columns the agent needs is in [DATA_CONTRACT.md](DATA_CONTRACT.md).
3. **Costs.** Add a SKU cost sheet (`sku, unit_cogs, valid_from`) with
   `python -m core.pack costs my-brand costs.csv --activate`. Without one, the agent uses the category margins you
   give it in step 5.
4. **Gemini (optional).** Put `GEMINI_API_KEY` in `.env`. It turns on the creative labels: shot type, shoot style,
   who is shown, hook and offer, for every ad.

The routes live in `clients/my-brand/connections.yaml`: `api` for a token, `mcp` for the connector, `csv_drop` for
files.

## 4. First sync: build the warehouse once

```bash
python -m core.pack pull my-brand --account act_<your ad account id>    # the full Meta history, read-only, once
python -m core.pack sync my-brand                                       # orders and costs in, warehouse built, checks
python -m core.pack doctor my-brand
```

**You should see** a sync report (`clients/my-brand/outputs/sync/sync_report.md`). Meta's days should add up, there
should be no duplicate rows, and revenue should match your own report. `doctor` lists each data source as present, a
fallback, or missing, and says what each gap costs. From here on, a sync only fetches the new days, plus the last 7
again because Meta keeps crediting sales for 7 days after a click. History is never fetched twice.

## 5. Tell it about the business

Fill the brand brain in `clients/my-brand/brand_brain/`. The most important part is **09 economics**: your margins,
your break-even ROAS, and the ROAS you are aiming for. The kill line, the scale line and every rupee figure come from
it. [ONBOARDING.md](ONBOARDING.md) explains each file and where its facts come from. To have Claude fill it with you,
open Claude Code in this folder and say:

> Follow agents/d2c-meta-media-buyer/runtime/onboard.md for clients/my-brand.

Then, optionally, do the 45-minute owner interview, so it learns how you think
([EXPERT_INTERVIEW.md](EXPERT_INTERVIEW.md)).

## 6. First history review

```bash
python -m core.runtime.run clients/my-brand --job history_review --engine subscription --model claude-opus-5-5
```

It rewinds the whole account and works out:
- what made gross profit and what wasted it;
- which audiences, creative elements and budget steps worked for you;
- the kill and scale lines for your target;
- this week's plan.

**You should see** `clients/my-brand/outputs/agent/brief.md` (the plan) and `outputs/report/index.html` (the full
analysis, in your colours). This is the heaviest run on your plan. Later runs are light.

## 7. Open the console

```bash
python -m core.console            # or double-click open-console.cmd (Windows), bash open-console.sh (Mac)
```

Open **http://127.0.0.1:8767**. It runs on your computer only. The screens:

| Screen | What it is for |
|---|---|
| **Setup** | How far this brand is from a working agent, and the next step to take |
| **Today** | Yesterday and the last 30 days in rupees of gross profit, not just ROAS |
| **Agent** | The always-on agent, live: what wakes it, what it is doing, the conversation, its memory, what it has learned |
| **Actions** | Every proposed change: evidence, money at stake, undo. Approve or reject, with a reason |
| **Goals, Budget, Simulator** | What to optimise for, budget curves, replaying a rule on your own history |
| **Signals, Costs, Log** | Tracking health, product costs, every action the agent took |
| **Learning** | Pack versions and their replay scores, past calls checked against what happened, your "no"s drafted as rule changes |
| **Lessons** | What your account taught it: kill or scale for every ad, budget steps, audiences, creative elements |
| **Settings** | Autonomy, the approval channel, optional features |

## 8. Switch on the always-on agent

On the **Agent** screen, press **Set it up**, or run `python -m core.alwayson init my-brand`. This creates:
- its memory folder, `clients/my-brand/memory/`;
- the daily run at 07:00, which syncs, reruns the rules and routes tickets;
- the weekly review, on Mondays at 08:00;
- an approval watch, every 5 minutes.

Now give it a way to wake itself:

| Choose | Do this | It runs |
|---|---|---|
| **This computer, in the background** (free, simplest) | `python -m core.alwayson install my-brand --every 15` prints one command (pick 5, 15, 30 or 60 minutes; 15 is the default). Paste it into a terminal: on Windows it sets up Task Scheduler with a hidden launcher, so no window pops up; on Mac or Linux it prints a cron line | at the gap you picked, only while the computer is on and awake; a missed 07:00 run catches up within 12 hours |
| **Hosted by AI Blocks** (paid, coming soon) | nothing to install | all day and night with the laptop off, approvals to your phone |
| **This computer, always running** | `python -m core.alwayson serve my-brand` in a terminal you leave open | continuously |
| **A server or the cloud** | see [ALWAYS_ON.md](../agents/d2c-meta-media-buyer/ALWAYS_ON.md): a mini PC, a $5–20 cloud server, or AWS | always, with the laptop closed |

**You should see**, on the Agent screen:
- the loop with live counts: timers, then inbox, worker, outbox, and you;
- the next wake-up time;
- after the first daily run, a message in the conversation. It speaks only when a change waits for your yes or a
  step failed.

Press **Run a pass now** to try it straight away. Ask it a question in the box; the answer appears in the thread
in 2 to 6 minutes. Use **Remember** to teach it a fact, such as your sale dates, a product you are pushing, or a rule.

What it will never do:
- change the ad account without your yes. Every change goes through the safety checks, then your approval, then the
  dry-run switch, which is on until you turn it off;
- message anyone but you;
- take instructions from the text of an email or a document.

The AI runs only when you ask something, up to 10 times a day by default. Its scheduled work is scripts, so it doesn't
use up your plan overnight.

## 9. Approvals in your own channel

Copy `agents/d2c-meta-media-buyer/templates/approvals.example.yaml` to `clients/my-brand/approvals.yaml` and pick a
channel.

**Email** is the easiest: one email a day lists every change waiting on you. Reply `YES` to approve all, `YES 1 3` for
some, or `NO 2` to reject one. You need a separate mailbox for the agent, with an app password in `.env`.

**Slack, WhatsApp and Teams** each need a small endpoint, `python -m core.act serve my-brand`, which the platform
reaches over https. On your own computer, run a tunnel in front of it, such as Cloudflare Tunnel or Tailscale Funnel.

Then, on the Agent screen, turn **Sending** on. Until then, every message waits on the screen, and nothing is sent.

When you have read a few dry runs and trust them, you can let approved changes go live. The setting is
`python -m core.pack tune my-brand act.dry_run false`. The autonomy dial on Settings controls which kinds of change
still need your yes.

## 10. Week to week

| When | What | Where |
|---|---|---|
| Every morning (automatic) | sync, rules, checks; a message only if you need to act | Agent screen, or your channel |
| When a message comes | approve or reject each change, and always give a reason | Actions screen, or a reply |
| Mondays (automatic) | the weekly review's scripts | Lessons and Learning screens |
| Any time | ask it anything; tell it what to remember | Agent screen |
| Monthly | new costs; answer its open questions | `inputs/`, `brand_brain/13_open_questions.md` |

**How it learns:**
1. Every call is checked 7, 14 and 30 days later against what really happened, and the playbook cards behind it move
   up or down.
2. Your rejections become drafted rule changes for you to accept.
3. Your notes and standing instructions are read before every answer.
4. The account's own history sets its numbers: step size, kill line, audiences and creative elements.

All of it shows on the Agent, Learning and Lessons screens.

## If something goes wrong

| What you see | Fix |
|---|---|
| `ModuleNotFoundError` | The environment is not active, or `pip install -e ".[dev,agent]"` didn't finish |
| The console says "No data yet" | Run step 4 (`python -m core.pack sync my-brand`) |
| Agent screen: "This brand's pack has no always-on layer yet" | The brand is pinned to an old pack version. Use Learning → stage, replay, promote |
| A question says "deferred" | The Claude plan's limit was hit, or today's AI cap was reached. It retries by itself |
| Agent says it cannot sign in | Run `claude` in a terminal and sign in to your plan |
| The daily run failed | Read the message, then `clients/my-brand/outputs/act/daily_run.md` |
| Something else | `python -m core.pack doctor my-brand`, then `python -m core.alwayson status my-brand` |

More: [HOW_IT_WORKS.md](HOW_IT_WORKS.md) (the moving parts), [MEMORY_AND_STORAGE.md](MEMORY_AND_STORAGE.md) (where
everything is kept), [IMPROVING.md](IMPROVING.md) (tuning and changing the agent), [OPERATING.md](OPERATING.md)
(running it by hand).
