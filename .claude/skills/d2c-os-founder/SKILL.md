---
name: d2c-os-founder
description: Install and set up AI Blocks D2C OS for one D2C founder's own brand. First asks where the app will run (the Windows desktop app, a web app on their own computer through a Cloudflare Tunnel, or their own server) and does that install step by step. Then runs the founder setup interview with founder mode on (the Meta media buyer plus net income line by line, break-even, tax, cash), and turns on stock and reorder, email, SMS and WhatsApp drafts, Google Ads from CSV exports, and SEO and landing pages. Use when a founder says "set me up", "install the D2C OS", "set up my brand", "founder mode", "I want my real profit", or "help me run my store with this". For an agency or freelancer with several client brands, use d2c-os-agency.
---

# Set up AI Blocks D2C OS for a founder

You are installing AI Blocks D2C OS for the owner of one D2C brand, then setting up their brand end to end: the Meta
ads, the whole-business money view (founder mode), stock and reorder, email and SMS drafts, Google Ads, SEO and
landing pages.

Work in two parts: first **where it runs** (Part 1), then **the brand** (Part 2). Go one step at a time, in plain
words (grade 8 to 9), and check each step before the next. Ask everything a step needs in one message, with choices.
Be quick about the easy parts and careful about money.

**Which skill?** An agency or freelancer running several client brands uses `d2c-os-agency`.

## Where the files are

This skill builds on the founder setup skill and its question bank. Use whichever copy you can read:

| What | In the pack folder | In this skill's zip |
|---|---|---|
| The setup interview, media buyer plus founder mode | `.claude/skills/founder-brand-setup/SKILL.md` | `references/founder-brand-setup.md` |
| The questions, presets and connection steps | `agents/d2c-meta-media-buyer/setup/questions.yaml`, `markets.yaml`, `connect.yaml` | `references/` |
| Lessons from real setups | `agents/d2c-meta-media-buyer/setup/lessons.md` | `references/lessons.md` |
| Install steps for a person, all three ways | `INSTRUCTIONS.md` | `references/INSTRUCTIONS.md` |
| The tunnel and server files | `deploy/tunnel/`, `deploy/server/` (each has a README) | (only in the pack) |

Every command below runs from the **pack folder** (the unzipped folder with `core/`, `agents/`, `setup.cmd`), with the
pack's Python: `.venv\Scripts\python.exe` on Windows, `.venv/bin/python` on Mac and Linux, or
`docker compose -f deploy/server/docker-compose.yml run --rm console python` on a Docker server. Below, `python` means
that one. If you cannot see a pack folder, ask the founder to unzip the pack and open Claude Code in that folder (or
give Claude access to it), then start again.

## Hard rules

- **Read-only everywhere.** Meta, the store, the courier panel, the gateway, Google, Klaviyo: read only. Nothing in
  the ad account changes without the owner's yes in the console's approval path, at autonomy level 2.
- **Drafts only.** Emails, SMS, WhatsApp, push, pages, articles and theme changes are drafts or previews. Nothing is
  sent to a customer, scheduled, or published to the live store.
- **Never ask for, type, read aloud or copy a password, key or token.** The owner types keys into
  `clients/<brand>/.env` and the console password into their own terminal. Say only whether one is set.
- **Never ask for an Anthropic API key.** The app runs on the owner's Claude plan through the Claude Code CLI.
- **Every number has a basis:** a fact (an order, a bill), the owner's answer, or a labelled estimate. Bills beat
  memory. Never invent a tax rate, a fee, a stock purchase or a price.
- **Never, without the owner's yes in this chat:** install a scheduled task, turn on sending (`alwayson.send`), set
  `act.dry_run false`, open a port, or start the console on anything but `127.0.0.1`.
- **No customer data in files.** No names, emails, phone numbers, street addresses or bank reference numbers.

## Part 1: where will it run?

Ask this first, in one message, with these three choices and a one-line "pick this when" for each:

| Choice | Pick it when | Runs |
|---|---|---|
| **A. The Windows desktop app** | You work on one Windows laptop and want it to feel like an app. The simplest | while the laptop is on |
| **B. A web app on your computer, through a Cloudflare Tunnel** | You also want it on your phone, or to share it with a helper | while that computer is on |
| **C. Your own server** (Docker, or a plain Linux box) | You want it always on, with the laptop closed | all day and night |

Mac or Linux laptops use B (or the console in a browser, with no tunnel). Then do the matching install below.

### Common first steps (every choice but a Docker server)

1. **Python 3.11.** `py -3.11 --version` (Windows) or `python3.11 --version`. If missing, point them to
   https://www.python.org/downloads/ (Windows: tick "Add python.exe to PATH") and wait.
2. **Claude Code, signed in.** `claude --version`. If missing, they install it from https://claude.com/claude-code,
   then run `claude` once in their own terminal and sign in to their Claude plan (Pro or Max).
3. **The brand's basics.** Ask, in one message, the Step 1 questions of the founder setup (the brand's name, website,
   country, store platform, currency, roughly when the first real order came in). Then run setup with them:
   - Windows: `powershell -ExecutionPolicy Bypass -File setup.ps1 -NoConsole --who owner --brand-name "..." --store <platform> --currency <cur> --market <market> --website <url> --yes`
   - Mac or Linux: `bash setup.sh --who owner --brand-name "..." --store <platform> --currency <cur> --market <market> --website <url> --yes`
   It makes `.venv`, installs the app, runs the checks (every test should pass), checks Claude Code, and makes the
   brand folder. If a check fails, stop and show the lines that failed.

### A. The Windows desktop app

1. Do the common steps. Python **3.11** matters here: the desktop app is built on 3.11 and uses the pack's `.venv`
   for its jobs only when the versions match. `setup.ps1` picks 3.11 first and warns if it could not.
2. If the pack has `AI Blocks D2C OS.exe` at its top, use it. Otherwise unzip the desktop build
   (`AIBlocks-D2C-OS-<version>-win64.zip`) **inside the pack folder**, so `AIBlocks-D2C-OS\AI Blocks D2C OS.exe`
   sits under the folder that holds `core\` and `.venv\`. The app then uses the pack's code, brand and `.venv`.
3. They double-click the exe and pin it to the taskbar. It opens the console in its own window, on this computer only.

### B. A web app through a Cloudflare Tunnel

1. Do the common steps.
2. **cloudflared:** `winget install --id Cloudflare.cloudflared` (Windows), `brew install cloudflared` (Mac).
3. **The console password**, typed by the owner in their own terminal: `python -m core.console.access password clients/<brand>`.
   Check with `--status` (it says only whether one is set).
4. They run `deploy\tunnel\start-tunnel.ps1` (Windows: `powershell -ExecutionPolicy Bypass -File deploy\tunnel\start-tunnel.ps1`)
   or `bash deploy/tunnel/start-tunnel.sh` and leave it open. It prints a link; they open it on a phone and sign in.
   On the phone, "Add to Home screen" makes it open like an app.
5. For a fixed address that only they can reach: the named tunnel with Cloudflare Access in `deploy/tunnel/README.md`.

### C. Your own server

Follow `deploy/server/README.md` step by step: build, the Claude sign-in on the server (typed by the owner; or a token
from `claude setup-token`, never an API key), the brand setup inside the container (the flags from step 3 above), the
console password, `docker compose ... up -d`, Caddy or a named tunnel for https, and the nightly backup. The backup
holds keys: it must be stored encrypted.

## Part 2: the brand

### 1. The founder setup interview

Run the founder setup skill (`references/founder-brand-setup.md`, or `.claude/skills/founder-brand-setup/SKILL.md`)
from its Step 1 point 2 on: record `founder_mode=yes`, then the interview one section per message, apply, connect each
source read-only, net income line by line with the owner, break-even ROAS at today's price and blended, the numbers
tie-out, and the first history review. Read the lessons first and use every one, **[both]** and **[founder]**.

Check founder mode is on: `clients/<brand>/founder.yaml` has `founder_mode: true`, and the console shows the Founder
screens.

### 2. Stock and reorder

1. Ask, in one message: where does the stock count live? (The store, a Google Sheet, a spreadsheet, nowhere yet.) How
   many days does a new batch take to arrive, per product or supplier?
2. Connect it in `clients/<brand>/connections.yaml`, block `stock:`, with `route:` set to `shopify_api`,
   `woocommerce_api`, `csv_url` (a shared sheet that refreshes itself) or `csv` (a file at `inputs/stock.csv`, columns
   `sku, on_hand`, and if known `incoming, incoming_date, lead_time_days`). Store keys go in `.env` by the owner, with
   read-only stock and product scopes. A template is `agents/d2c-meta-media-buyer/templates/stock.csv`.
3. `python -m core.pack sync <brand>`, then `python -m core.engine.reorder clients/<brand>`. It prints when to order
   each product, how many, and how sure it is. Walk the owner through the top lines on the Founder stock screen.
4. Check: units bought minus units sold should match what is on the shelf. If a product shows negative stock, a stock
   purchase is missing: ask for it.
5. The Stock screen also lists ads still spending on sold-out products. It proposes; nothing changes in Meta without
   the owner's yes.

### 3. Email, SMS, WhatsApp and push (drafts only)

1. Ask: which tool sends their email and SMS (Klaviyo, WhatsApp Business, OneSignal, none)? Which flows are live
   (welcome, abandoned cart, abandoned checkout, post-purchase, winback)?
2. If they use one, the owner puts its key in `.env` themselves (`KLAVIYO_PRIVATE_API_KEY`, or `WHATSAPP_TOKEN` and
   `WHATSAPP_BUSINESS_ACCOUNT_ID`, or `ONESIGNAL_APP_ID` and `ONESIGNAL_API_KEY`). Ask for a read-only or draft-only
   key where the tool offers one. With no key, a CSV export of campaigns and flows works.
3. Open the console's Email & SMS screens with them: the audit, the missing flows, and a first draft. AI writes every
   email and message; the Brand Brain checks the facts and voice. Anything pushed to the platform arrives as a
   **draft**. The app never sends or schedules to customers. Tell them the platform's own send button stays theirs.

### 4. Google Ads from CSV exports

1. Ask: do they run Google Ads? If yes, until the Google Ads API is connected, use exports. In Google Ads, for the last
   90 days, download these reports as CSV: Campaigns, Search terms, Keywords, Ads and assets, and (Shopping) the
   product feed.
2. Upload each one on the console's Google Ads screen (each upload names its kind), or import from the command line:
   `python -c "from pathlib import Path; from core.engine import google_ads_desk as g; print(g.import_google_csv(Path('clients/<brand>'), 'campaigns', Path('<file>.csv').read_text(encoding='utf-8')))"`
   with the kind `campaigns`, `search_terms`, `keywords`, `ads_assets` or `feed`.
3. Then the Google Ads screens show search terms to add as negatives, feed title fixes, headline checks and the target
   return from the brand's own margin. Every change is a proposal. Google spend also joins the blended numbers on the
   Overview.

### 5. SEO and landing pages

1. Ask: the store's URL, the 3 to 5 pages that matter most (home, best seller, a collection), and whether they have
   Google Search Console. A Search Console export (Performance, last 3 months, CSV) adds real clicks.
2. SEO & AEO screens: the site audit with fixes, how AI answer engines describe the brand, and on-brand article drafts.
3. Landing & CRO screens: page speed (a free `PAGESPEED_API_KEY` in `.env` makes it faster and fuller), the CRO audit,
   and page drafts built from the brand guide and the live site, exported as HTML or a Shopify section. Nothing is
   published to the store: the owner adds a page or section themselves.

### 6. The always-on agent

1. `python -m core.alwayson init <brand>` (its memory and timers: the daily run at 07:00, the Monday review, the
   approval watch).
2. Ask how often it should check: every 5, 15, 30 or 60 minutes (suggest 15).
3. By where it runs:
   - **A or B (a computer):** `python -m core.alwayson install <brand> --every <minutes>` prints one command. Show it.
     **The owner runs it.** You never install a scheduled task yourself.
   - **C, Docker:** the `alwayson` service already runs every 15 minutes.
   - **C, plain box:** with their yes, they enable `aib-alwayson.timer` (`deploy/server/README.md`).
4. Sending stays off until the owner turns it on, on the Agent screen, after reading a few messages.

### 7. Every week

`/weekly` in Claude Code, or: `python -m core.pack sync <brand>`, `python -m core.pack doctor <brand>`,
`python -m core.runtime.run clients/<brand> --job weekly_review --engine subscription --model claude-opus-5-5`, then the
plan in `clients/<brand>/outputs/agent/brief.md`. Record each decision in the owner's words only:
`python -m core.pack.decide approve|reject <brand> <ticket> --why "..."`. Once a month: new costs, new stock batches,
and the open questions in `brand_brain/13_open_questions.md`.

## Hand over

Tell the owner, in a few lines: where it runs and how to open it; what is connected; net income for the period and
break-even ROAS (today's price and blended); the next reorder; which areas are on and which still need something; and
every estimate still open. End with the one decision that is theirs to make next.

## Lessons

When this setup teaches something new and generic (no brand names, numbers or domains), add it to the lessons file in
the pack, tagged **[both]** or **[founder]**, so every setup skill learns it.
