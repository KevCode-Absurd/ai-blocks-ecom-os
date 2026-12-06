# AI Blocks D2C OS

Run your whole D2C brand from one console: ads, creative, landing pages, SEO, email and SMS, stock and profit.
AI does the writing and the design. Your Brand Brain keeps it true and on brand. Nothing goes live without your yes.

It runs on your own computer, on your own Claude plan. Your brand data never leaves your folder.

> Only want Meta ads run for profit? That is **AI Blocks Media Buyer**, a separate, smaller app. This one is the
> full operating system.

## What it does

| Area | What you get |
|---|---|
| **Overview and Brand Brain** | Store revenue, blended ad spend, MER and CAC in one place. The Brand Brain holds your facts, voice, products, offers and design guide. It checks every word and design the AI makes for wrong claims and off-brand tone. |
| **Meta Ads** | Today, the ads manager, profit by ad, a ranked weekly plan, the launch studio and playbooks. Every change waits for your approval. |
| **Google Ads** | Overview, keyword and negative mining, account audit (works from CSV or GA4 until the API is connected). |
| **Creative** | AI art-directed image ads, video scripts, Google ad copy, influencer briefs and deals. |
| **Landing pages and CRO** | AI-designed landing pages from your brand guide and live site, a CRO audit, speed checks, HTML and Shopify exports. |
| **SEO and AI search** | Site audit with fixes, AI answer visibility, on-brand articles. |
| **Email, SMS, WhatsApp, push** | AI-designed emails and flows sized to your stage. Pushed to Klaviyo, WhatsApp or OneSignal as drafts only. It never sends to customers. |
| **Founder** | Live stock from your store, reorder dates and quantities, cash needed, profit after every cost. |

## Try the included Demo Brand (Instant End-to-End Preview)

This repository ships with a **pre-populated, 100% synthetic demo brand** (`clients/example-brand/`) containing 90 days of Meta Ads, creative formats, 3s video hooks, store orders with 30/60/90-day repeat cohorts, COGS, fatigue alerts, and a ready Multi-Agent Daily Loop so you can explore the entire D2C OS end-to-end immediately after cloning:

```bash
python -m core.console clients/example-brand --port 8767
```

Open http://127.0.0.1:8767 to inspect **Overall Brand (Morning Coffee)**, **Agent Command**, **Campaign Structure**, **Predictive Creative Vector Simulator & Growth Lab**, **Control Plane (Zero-CLI .env, MCPs, OAuth, Guardrails & Audit Undo)**, and **Agency Matrix**. When you're ready to connect your own brand, open **Brand Setup Wizard** (`#onboarding`) — and you can delete `clients/example-brand/` anytime.

## Start

**Windows:** double-click `setup.cmd`. **Mac or Linux:** `bash setup.sh`. **Claude Code:** open this folder and type
`/setup`. It installs everything, asks whether you run one brand or several, makes your first brand folder and shows
what is left to do.

Then open the console:

```
open-console.cmd                                   # Windows
bash open-console.sh                               # Mac or Linux
python -m core.console clients/<brand> --port 8767 # any brand, any port
```

It opens at http://127.0.0.1:8767. For a desktop window instead: `python -m core.desktop`.

**On your phone:** put the console behind an https tunnel (Cloudflare Tunnel or Tailscale Funnel), open the link,
sign in with your web password, then choose "Add to Home screen". It opens like an app.

New here? Follow [docs/START_HERE.md](docs/START_HERE.md). Every guide, one job each: [docs/README.md](docs/README.md).

## The promises it keeps

1. **No change without your yes.** Ads, emails, pages and store changes are drafts until you approve them. Safety
   checks in code block risky changes (for example, no budget rise while tracking is in doubt).
2. **Never sends to customers.** Email, SMS, WhatsApp and push go to the platforms as drafts.
3. **No maths in the model.** Every number comes from code or a query you can rerun. The AI explains; it does not
   invent numbers.
4. **AI writes and designs, the Brand Brain checks.** Every line is checked against your facts and voice before you
   see it. Anything still wrong is removed and flagged.
5. **Your data stays yours.** Each brand lives in `clients/<brand>/`, which git ignores. Keys live in `.env` and are
   never printed.

## How it is built

| Path | What it is |
|---|---|
| `core/engine/` | The desks and the maths: profit, stock, ads, creative, landing pages, SEO, retention, the AI writer and designer |
| `core/console/` | The console server (Python) and its routes |
| `core/console/ui/` | The console screens (plain JavaScript, no build step), installable as a phone app |
| `core/desktop/` | The desktop app |
| `core/connect/`, `core/act/` | Read-only data pulls (Meta, Shopify, Klaviyo and more) and guarded actions |
| `core/memory/`, `core/knowledge/` | What the agent remembers, and how it finds the playbook cards it draws on |
| `agents/d2c-meta-media-buyer/` | The Meta ads agent: rules, skills and prompts |
| `knowledge/` | Playbook cards for every desk |
| `docs/` | Guides. Product plans are in `docs/prds/` |
| `clients/<brand>/` | Your brand's private workspace (not in git) |

**Stack:** Python 3.11, DuckDB and pandas for the maths; plain JavaScript for the console; Claude on your plan for
writing, design and checks. Why this stack, and the speed and cost targets:
[docs/prds/09-PRD-LEAN-FAST-PREMIUM.md](docs/prds/09-PRD-LEAN-FAST-PREMIUM.md).

## Check it

```
python -m pytest core/test -q
python -m core.pack doctor <brand>
```
