<div align="center">

# AI Blocks D2C Town

**Run your whole D2C store from one calm 9am brief — Meta &amp; Google Ads, Creative Studio &amp; Video Pipelines, Landing Pages &amp; CRO, SEO/AEO, Retention, Stock, and True Profit.**

[![Interactive Product Tour](https://img.shields.io/badge/Live_Tour-useaiblocks.com%2Fd2c%2Ffounders-2FAE6A?style=for-the-badge)](https://useaiblocks.com/d2c/founders)
[![Instant Demo](https://img.shields.io/badge/Try_It-1--Command_Demo_Brand-6A3DF0?style=for-the-badge)](#try-it-in-60-seconds)
[![Cloud BYOC](https://img.shields.io/badge/Deploy-Local_%7C_Desktop_%7C_Cloudflare_BYOC-1F2B37?style=for-the-badge)](#run-it-anywhere)

<a href="https://useaiblocks.com/d2c/founders">
  <img src="https://useaiblocks.com/d2c/shots/town-light/town-1200.webp" alt="AI Blocks D2C Town" width="100%" />
</a>

</div>

---

## The Problem It Solves

Sales live in Shopify. Ad spend lives in Meta and Google. Product costs live in spreadsheets. Creatives live in Drive folders. Every morning, founders, media buyers, and creative teams jump across eight tabs — none of the numbers agree, fatigued ads quietly burn cash, and editors guess what to make next.

**AI Blocks D2C Town puts your entire store on one reconciled source of truth** so specialist agents do the daily rounds overnight, check each other's work, and hand your team one short list of high-impact decisions at 9am. **Nothing goes live without human approval.**

---

## What Your Team Actually Gets Out of It

<details open>
<summary><strong>For the Creative Strategist &amp; Video Editor — Ship More Winning Ads, Faster</strong></summary>

- **Know exactly why past ads won:** Breaks historical video ads into unbiased visual tags and timestamped script beats (3-second hook, problem, reveal, social proof, offer, CTA) so editors replicate winning structures instead of guessing.
- **18 data-backed test concepts on demand:** Generates diverse ready-to-shoot campaign concepts matched to winning funnel stages and landing pages, with **1-click Google Docs briefs** ready for designers and editors.
- **Static &amp; video creative production:** Produces brand-matched static ad batches, hook/overlay variations, and 6-stage video prototypes with custom creator references.
- **Brand Brain claim protection:** Automatically checks every script, headline, overlay, landing page, and email against verified product facts, offers, and banned claims before anyone reviews it.

</details>

<details open>
<summary><strong>For the Meta Media Buyer — Cut Waste Early &amp; Scale on True Profit</strong></summary>

- **Test new creatives before spending $1:** Compares uploaded videos and proposed campaigns against your account's historical winners and burners to flag likely fatigue vs. hold-up pre-spend.
- **Spot winners &amp; bleeders on Day 3–7:** Identifies which early metrics (thumbstop, watch depth, CTR, ATC cost) reliably predict Day 14–28 ROAS and profit in your specific account.
- **Scale on true profit (POAS), not inflated ROAS:** Ranks every ad by actual gross profit after COGS, shipping, and refunds — and shows diminishing-returns budget curves so you know where extra spend prints profit vs. saturates.
- **Train Meta's algorithm on real margin:** Optional **Profit CAPI** streams real confirmed order gross profit (`AIB_GrossProfit` &amp; `AIB_GrossProfit_NewCustomer`) back to Meta without touching your store's native `Purchase` pixel.
- **Zero-error launches &amp; 1-tap moves:** Finished creatives drop straight into Launch Studio with naming, UTMs, and landing pages pre-loaded — ready for 1-tap approval in Slack, WhatsApp, or the console.

</details>

<details open>
<summary><strong>For the Founder &amp; Agency — Calm Mornings &amp; Plugged Profit Leaks</strong></summary>

- **Did yesterday actually make money?** Every morning at 9am, see exactly what you kept from every `$100` in sales after ad spend, product costs, shipping, payment fees, and refunds.
- **Catch silent leaks before they compound:** Flags ads still pushing out-of-stock SKUs, landing pages contradicting ad promises, rising refund cohorts, and wasted Google Search spend.
- **Full-funnel growth in one place:** Connects paid ads directly to brand-guided Landing Pages &amp; CRO audits, Open-SEO &amp; AI Search (AEO/GEO) visibility, draft-only Klaviyo/WhatsApp retention flows, and SKU reorder cash forecasting.
- **Built for single brands or 40+ brand agencies:** Includes a multi-brand Agency Matrix, automated Leak Audits, and role-scoped embeddable Client Portals.

</details>

---

## Core Guarantees

1. **No made-up numbers.** Every profit metric, cohort, scaling curve, and backtest is computed deterministically from your store and ad accounts.
2. **Zero-LLM data syncing.** Daily syncs from Meta, Shopify, Klaviyo, Google Ads, and GA4 run in code at `$0` LLM token cost.
3. **Human approval on every change.** Budgets, launches, store edits, and customer messages wait in an approval queue (console, Slack, or WhatsApp) with hard safety guardrails and instant undo.
4. **Draft-only customer messaging.** Retention flows and campaigns are pushed strictly as drafts — never sent autonomously.
5. **You own your data.** Every brand lives privately on your machine or inside your own encrypted Cloudflare R2 bucket.

---

## Try It in 60 Seconds

Ships with a **pre-populated 90-day synthetic D2C demo brand** (`clients/example-brand/`) so you can explore every screen immediately without connecting live credentials:

```bash
python -m core.console clients/example-brand --port 8767
```

Open `http://127.0.0.1:8767` to inspect **D2C Town**, **Brand Overview**, **Creative Studio &amp; Video Pipeline**, **Pre-Spend Creative Simulator &amp; Early Signals**, **Launch Studio**, **Approvals**, and **Founder Profit**.

---

## Run It Anywhere

| Mode | Best For | How to Launch |
|---|---|---|
| **Local Console** | Instant testing &amp; local-first teams | `setup.cmd` (Windows) · `bash setup.sh` (Mac/Linux) · `python -m core.console clients/<brand> --port 8767` |
| **Native Desktop App &amp; Mobile PWA** | Zero-latency daily operator use | `python -m core.desktop` (or add to Home Screen over HTTPS tunnel) |
| **Online Cloud BYOC (Cloudflare)** | Agencies &amp; remote teams (`~$5–$7/mo` for 1–40+ brands) | 3-minute self-hosted setup in [deploy/cloudflare/README.md](deploy/cloudflare/README.md) with custom domain, encrypted OAuth vault, client portals &amp; 1-tap Slack/WhatsApp approvals |

Full documentation: [docs/START_HERE.md](docs/START_HERE.md) · [docs/README.md](docs/README.md) · Live product showcase: [useaiblocks.com/d2c/founders](https://useaiblocks.com/d2c/founders)
