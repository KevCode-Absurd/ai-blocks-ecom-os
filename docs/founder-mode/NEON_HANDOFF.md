# Founder mode, a second brand, and setup for any brand: handoff for Neon

Updated 1 Dec 2026. Branch `claude/peach-bucket-founder`. Read `docs/founder-mode/PRD.md` first: it holds the money
model, the `report()` JSON contract and the tickets. This file says what shipped, where it lives, how it was checked,
and what is still open.

## What shipped

1. **Founder mode** (any brand with `founder.yaml` and `founder_mode: true`). It shows a solo founder the whole
   business, not just the ads:
   - statements: P&L after GST, discounts and returns; income statement; balance sheet; cash flow; GST ledger
   - order views: unit economics, open-order RTO forecasts, shipping
   - tools: a COGS and part-order price calculator
   - net income from the actual bills, every cost on its own line
   - break-even ROAS at today's price and blended over all orders
2. **A second brand on the console**, built the same way as the first. It runs on 3 months of data and syncs Meta
   only through the connector.
3. **Ledger-grade costs.** The courier wallet (passbook), COD payouts, the store platform's bills and the payment
   gateway are the ground truth. Each of these lands as a file, and the P&L is built from those files.
4. **Creative library and Gemini pipeline** for connector-only brands. It covers the library, tags, scripts, trait
   tests, fatigue and placements. Its output feeds the Creative Studio ideas and the playbooks.
5. **Google Analytics 4**, read only from the owner's signed-in tab. It lands traffic, the site funnel, geography and
   device data, and landing pages. It also gives a weekly GA vs store vs Meta check, and site conversion by segment
   for value rules.
6. **Value rules** per ad set: a database of segment results (age, gender, placement, device, region) and proposed
   rules. The owner applies them in one guided flow through the console's approval path, never automatically.
7. **A setup interview and two setup skills for any brand.** Every question is asked once, up front, and branches on
   country, store platform, payments, shipping and the data the brand can share. The answers become the brand's files
   and a step-by-step plan. There are two skills:
   - `media-buyer-setup`: ads only, for an agency or an owner who only wants the ads;
   - `founder-brand-setup`: a founder's own brand, the media buyer plus founder mode.

## Files

### Founder mode and the ledger

| Area | File | What it does |
|---|---|---|
| Landers | `core/connect/founder_ingest.py` | Turns the store orders JSON, the Shiprocket pull, the wallet passbook and COD remittances, the platform bills (`--platform-billing`) and the BOM into `inputs/orders.csv`, `order_lines.csv`, `shipments.csv`, `shipping_ledger.csv`, `cod_remittances.csv`, `platform_billing.csv` and `bom.csv`. No PII lands. `--browser-js` prints the read-only script for a signed-in Shiprocket tab. |
| Engine | `core/engine/founder.py` | `report(root, start, end)` builds the statements. `pack_breakeven(root)` gives the current and blended break-even, which `pause_rules`, `decision_replay` and `retro_attribution` now use. `price_items()` is the COGS calculator. Run it with `python -m core.engine.founder clients/<brand>`. |
| Console | `core/console/founder_routes.py`, `ui/screens/founder.js/.css` | `GET /api/desk/founder` plus the cogs, settings and recipe routes. The Founder screen shows only when the brand has founder mode on (the `when(state)` hook in `lib.js`). |
| Meta | `core/connect/meta_monthly.py`, `meta_breakdowns.py`, `meta_mcp.py`, `meta_structure.py`, `mcp_capture.py` | Connector-only brands get monthly files rolled up from the daily ones. Age/gender, device, region and placement breakdowns come through the connector plan, as does a one-time `--backfill` of ad × day and creatives. |
| Tests | `core/test/test_founder.py`, `test_founder_routes.py`, `test_meta_breakdowns.py` | Synthetic brands only. |

How the ledger works (owner rules, all generic settings in `founder.yaml`):

- **Courier amounts.** Wallet amounts include 18% GST (`gst.shipping_rates_include_gst: true`), so the credit is
  18/118 of each amount. Per-shipment quotes overcount COD fees: on the reference brand the courier billed the COD fee
  on only 20 of 77 COD orders, so only the wallet books it.
- **COD payouts.** The fee the courier keeps from each payout (the "COD remittance fee") is its own cost line.
- **Weight disputes.** They are booked as a cost on their own line. The report also shows net income if they are
  refunded.
- **Platform fees.** The store platform's transaction fee applies only to orders paid through a third-party gateway.
  It is booked from the bills. The monthly plan's list price is used for the steady-state fixed-cost view.
- **Fixed costs.** Monthly software and other fixed costs go in `opex_items`, each as its own line.

### Creative library and Gemini

| File | What it does |
|---|---|
| `core/connect/creative_library.py` | Builds the library from local files only (no downloads): `ad_lifetime.csv`, `ad_monthly.csv`, `manifest.csv`, the copy library and a reconciliation README. It refuses to overwrite a library it did not build (`.built_by.json` marker). It runs on every sync before the warehouse load. |
| `core/console/creative_digest.py` | Turns the creative-intel outputs into prompt input and the "What Gemini Saw" playbook section. |
| `creative_regression.py`, `creative_deep.py`, `visual_tag.py`, `taxonomy.json`, `jobs.yaml`, pack `tuning.yaml` | Floors scale with the library floor. Steps skip with a reason when data is thin. Token logging is added. New angle, hook and talent values are added. The Gemini model names are now the `-latest` and 3.8/4 names (the 2.5 names return 404). |
| `core/console/creative_studio.py` | The ideas prompt (single and batched) gets the creative digest, **today's selling prices** (`current_prices()`: the setup interview's price list, else the price rows in `brand_brain/02_products.md`) and a rule against invented proof (no customer counts, ratings or named quotes not in the data). Before this, Gemini quoted the all-time AOV (₹2,999) as the price and wrote "10,000+ parents". After the fix, the 18 ideas use ₹2,799 and ₹2,500 and make no proof claims. |
| `core/test/test_creative_library.py` | 9 synthetic tests. |

### Google Analytics 4

| File | What it does |
|---|---|
| `core/connect/ga4_ingest.py` | `--browser-js` prints a read-only script for the signed-in GA4 tab. It calls the same internal reporting endpoint the GA screens use, pages through the results, and strips query strings, ids and PII in the page; it refuses city and any id dimension. The lander checks the landed files against GA's own totals, writes `inputs/ga4/*.csv` and loads a `ga4.*` warehouse schema on every sync (`core/memory/models.py`). It also writes `outputs/ga4/reconciliation.json` and `outputs/ga4/segment_conversion.csv`, using Meta's vocabulary for regions, devices and OS. |
| `core/console/sources.py` | A "Web analytics (GA4)" lane on the Sources screen. |
| `core/test/test_ga4_ingest.py` | 8 synthetic tests (parser, privacy guard, refused dimensions, reconciliation, segments, warehouse load). |

Refresh: run `--browser-js` in the GA tab, save `window.__aibGa4.text` to `inputs/source/ga4_pull.txt`, then run
`python -m core.connect.ga4_ingest clients/<brand>`. The nightly run cannot do this without the signed-in tab.

### Value rules

| File | What it does |
|---|---|
| `core/engine/value_rules.py` | Compares each segment's value per rupee with its own ad set's average (or the campaign's, where Meta only breaks it down per campaign). See the rules after this table. |
| `agents/.../data-analyst/scripts/value_rules.py` | The job step, in `history_review` and `weekly_review`. It runs nightly after each sync (`core/act/refresh.py`). Run it with `python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/value_rules.py clients/<brand>`. |
| `core/console/value_rules_routes.py`, `ui/screens/valuerules.js/.css` | The Value rules screen. See "The apply flow" below. |
| `core/act/mcp_runner.py` | **New write permission, deliberately narrow.** Besides pause, budget and targeting, an ad set may now be sent exactly `{value_rule_set_id: "<digits>", value_rules_applied: true}` (attach) or `{value_rules_applied: false}` (detach). Inline `value_rules_spec` is refused. |
| `core/test/test_value_rules.py` | 25 tests: shrinkage, clamping, rule order and overlap, eligibility, RTO-adjusted state value, the GA4 long file, and the exact connector calls for attach, publish and detach (a fake runner; starting a process fails the test). |

How a segment becomes a rule:

- Small samples are shrunk toward the average.
- Location value comes from the store's orders: each order's contribution after product cost, shipping, GST and RTO,
  read from the founder report, set against Meta's spend by state. Meta returns no purchases by region.
- GA4's site conversion by state, device and OS is shown beside each rule as a second opinion. It never sets the
  percentage.
- A rule needs at least 5,000 spend, 10 sales (actual or expected), a change of at least 10%, and at least medium
  confidence.
- Changes are rounded to 5% and held between -50% and +50% by default. A narrower group sits above a broader one,
  and rules that add nothing are dropped.
- Settings live in the `value_rules:` block of `tuning.yaml`. A brand's own `tuning.yaml` can override them.
- Ad sets with a ROAS goal, a bid cap, or web + in-store are not eligible.
- Outputs: `outputs/value_rules/proposals.json` and `segment_stats.csv`, warehouse tables `value_rules.segment_stats`,
  `value_rules.proposals` and `value_rules.actions`, and `outputs/value_rules/actions.jsonl`.

The apply flow on the screen (each step goes through the approval path: permission level, an approved decision
ticket, the connector queue, then a receipt and a read-back):

1. **Apply to this ad set** shows the exact Ads Manager setup sheet. The Meta connector has no tool that creates a
   rule set, so the owner makes it in Ads Manager.
2. **Attach** (rule set ID pasted) stages the attach in Meta's draft.
3. **Publish** runs `ads_activate_entity`. It needs publish permission, and the screen warns that every staged change
   on that ad set goes live.
4. **Switch off** stages a detach, then publishes it.
5. **Readout** compares 14 days before and after, and says Keep, Too early or Suggest switching off.

Meta's limits:

- Bid changes go from -90% to +1000%; placements only from -50% to +300%.
- Up to 10 rules per set, and 6 rule sets per account.

Results on 1 Dec:

- **Gehna:** 5 ad sets have proposals. Examples:
  - Instagram Feed +50% and Facebook Reels -50% in the interest-stack campaign;
  - Women +40%;
  - Age 35-44 +50% on Broad Audiences.
  - These are worth roughly +4% to +22% return per rupee.
- **Peach Bucket:** none yet. About 150 sales is not enough evidence. The screen lists groups to watch: age 35-44,
  men 35-44, Instagram Reels and Uttar Pradesh. GA4 agrees on Android over iPhone (1.40x against 0.85x site
  conversion).

### Setup interview and skill (any brand)

| File | What it does |
|---|---|
| `agents/d2c-meta-media-buyer/setup/questions.yaml` | About 70 questions in 9 sections. Each has a type, a default, a "why" and a `when` condition (`all`/`any`/`not`/`in`/`has`/`beyond`). No question ever asks for a key or password; the loader refuses `secret: true`. |
| `agents/d2c-meta-media-buyer/setup/markets.yaml` | Country presets for IN, US, GB, EU, AE, AU, CA, SG and OTHER. Each sets the tax name, whether prices include tax, input credit, ads tax on top, whether COD is common, the losses market, gateways, couriers, and whether courier bills include tax. Every value is a starting point the owner confirms. |
| `agents/d2c-meta-media-buyer/setup/connect.yaml` | Per-route connection steps (Meta, store, platform bills, gateway, shipping, costs, GA4, brand docs, Gemini). Each entry says what it lands and what the nightly task runs. |
| `agents/d2c-meta-media-buyer/setup/lessons.md` | The shared "lessons from real setups" both skills read, about 28 so far. Each is a question to ask or a check to run, tagged **[both]** (it changes the margin, so it changes break-even) or **[founder]** (whole-business only). New lessons go here, once, so both skills learn them. |
| `core/pack/intake.py` | `python -m core.pack intake <brand> next\|answer\|infer\|apply\|status\|plan`. `python -m core.pack setup-skill [--kind both\|media-buyer-setup\|founder-brand-setup]` zips each skill with the question bank, presets, connection steps and lessons as references. See the notes after this table. |
| `.claude/skills/media-buyer-setup/SKILL.md` | **Ads only.** For an agency or freelancer running a client's ads, or an owner who wants only the ads. It records `founder_mode=no`, so the interview never asks about stock, fixed costs or loans. It pushes for the numbers that set the margin, sets margins and targets with `/onboard`, and ends with break-even ROAS and the target. It uses the **[both]** lessons. |
| `.claude/skills/founder-brand-setup/SKILL.md` | **A founder's own brand.** It records `founder_mode=yes`. It adds the courier passbook, the bill of materials, platform billing and the gateway ledger. It runs `core.engine.founder` and walks net income line by line with the owner, writing confirmations to `setup/confirmed.md`. It shows break-even at today's price and blended, and ties shipping, COD payouts, fees and stock to their sources. It uses every lesson. |
| `core/test/test_intake.py` | 13 synthetic tests. They cover an Indian COD store, a US card store, a self-shipping store, answer checks, apply on a new brand, never rewriting a commented file, infer and prices in prompts. They also check both skills (names, the founder mode each one records, pointing to each other), the tagged lessons, and the two zips. |

How `intake.py` behaves:

- Answers live in `clients/<brand>/setup/answers.yaml`, each with who gave it and when.
- `apply` fills only what is missing.
- A file with the owner's comments is never rewritten. The additions go to `setup/<file>.proposed.yaml` and to the
  plan's "Merge by hand" section.

## How it was checked (reference brand, 1 Dec)

- **Shipping.** The courier passbook ties to the books to the rupee.
- **Net income.** It is built from the bills, line by line. The owner's open items are listed below.
- **Break-even ROAS.** It is 2.21 at today's price and 2.11 blended. The earlier price period was 1.94.
- **Meta breakdowns.** Spend ratio is 1.0 in every month.
- **Creative library.** Ad lifetime = ad × month = account daily for 27 Aug to 30 Nov, a gap of 0.
- **GA4.**
  - Landed files equal GA's totals on events, purchases and revenue; sessions are within 5%, since GA estimates
    them.
  - GA purchases are within 1% of the store's real orders. Meta reports 13% fewer.
- **Value rules.** The agent recomputed Gehna's Instagram Feed and age figures from the raw CSVs, and they match. Peach
  Bucket's spend reconciles to 0.0% for every breakdown. GA4's segment file is read in its long format: paid-Meta
  scope, whole window.
- **Full run.** `python -m core.pack run peach-bucket` ran 36 of 36 steps with no errors.
- **Console.** The Founder, Value rules, Sources (GA4 lane working), Launch, Playbooks and Lessons screens were checked
  on the restarted console.
- **Tests.** The full suite (`python -m pytest core/test` on the pack's `.venv`) ran 926 tests: 920 passed, 6 skipped,
  none failed. The manifest was rebuilt (496 files).

## Where it shipped (1 Dec)

- **Git.** Commit `039b248` on `claude/peach-bucket-founder`, fast-forwarded into local `main`. It is not pushed: the
  owner pushes the private repo himself. Follow-up commits make the desktop build carry both setup skills.
  `knowledge/playbooks/meta/.embeddings.json` changes on every run and is left out on purpose.
- **Desktop app.** `python -m core.desktop build` → `dist/AIBlocks-MediaBuyer-0.1.0-win64.zip` (64 MB, nothing
  missing or forbidden). It was installed over `%LOCALAPPDATA%\AIBlocks\AIBlocks-MediaBuyer`; the previous copy is
  `AIBlocks-MediaBuyer.bak-1dec`. The build now copies both setup skills into the app as
  `agents/d2c-meta-media-buyer/setup/skills/<name>/SKILL.md`, next to `lessons.md` and the question bank. Checked: it starts, lists both brands, and the founder and
  value rules endpoints answer.
- **Console on 8767 (console.useaiblocks.com).** Port 8767 now runs this repo's console (`core.console.serve`) and
  opens on the brand in `agency/active.txt`. The brand menu switches brands, and each brand keeps its own password
  file.
  - The Task Scheduler task "AIB Gehna console" is unchanged. Its old script,
    `ai-building-blocks-meta/clients/brand-01/autostart_console.py`, is now a three-line launcher for
    `meta-media-buyer-agent/agency/autostart_console.py`. The old script is saved beside it as `.bak-1dec`.
  - `agency/autostart_console.py`, `agency/active.txt` and `agency/autostart.log` are machine-local and git-ignored.
  - Checked: the local API answers, the hosted address sends visitors to the sign-in page, and the hosted API
    refuses requests that are not signed in.
- **Gehna moved to this repo (1 Dec, owner's yes).** Gehna's data in `clients/gehna` runs to 29 Nov, one day ahead of
  the old folder, so nothing was copied back except `memory/reported.md` (the "already reported" log).
  - Nightly Claude task `gehna-nightly-sync`: every path now points to `clients/gehna` here, using the
    `../ai-building-blocks-meta/.venv` Python. It also refreshes value rules after the sync. The old prompt is not
    kept in the repo.
  - Always-on: a new Windows task "AIBlocks always-on gehna" (every 5 minutes) runs `clients/gehna/run_tick_hidden.vbs`.
    `run_tick.cmd` was rewritten for this repo; its old copy is `run_tick.cmd.bak-1dec`. The old task "AIBlocks
    always-on brand-01" is disabled, not deleted.
  - Checked: one tick ran cleanly (exit 0), and these commands work against `clients/gehna`: `sync gehna --plan`,
    the Metabase browser script, `media-plan` and the value rules step.
  - `ai-building-blocks-meta/clients/brand-01` is now a frozen archive.

## Rules that still hold

- No client names in `core/` or `agents/` (`test_the_pack_names_no_client_brand`). Brand facts live only in
  `clients/<brand>/`, which git ignores. That includes `setup/answers.yaml`.
- Read only on Meta, the store, the courier panel, the gateway and GA4. Live actions go only through the console's
  approval path, on the owner's click.
- Never type a password or key. The owner pastes keys into `clients/<brand>/.env`.
- No customer names, emails, phones or addresses in files. State and postal code are the finest location kept; GA4
  keeps region only.

## How the brand stays fresh

- **Nightly Claude task** `peach-bucket-nightly-sync` (00:50 IST), in this order:
  1. Meta plan calls through the connector.
  2. Shopify orders through the connector.
  3. Shiprocket (orders, passbook, remittances) through the signed-in tab.
  4. The BOM sheet.
  5. GA4 through the signed-in tab.
  6. `core.pack sync`, which also builds the creative library and loads GA4.
  7. `core.engine.founder`.
  8. The value rules refresh.

  The Shopify billing read runs on the 1st, 16th and 23rd. The task file
  (`~/.claude/scheduled-tasks/peach-bucket-nightly-sync/SKILL.md`) has all of these steps.
- **Windows task** `AIBlocks always-on peach-bucket`, every 5 minutes (`core.alwayson tick`).
- When the owner creates a Shiprocket API user, the credentials go in the brand's `.env` (typed by the owner). Then
  add an API route to `founder_ingest` so that step needs no browser.

## Open items

1. **Owner answers still needed:**
   - the Razorpay rate, or a settlement export saved as `inputs/gateway_ledger.csv`;
   - whether the Shopify bills carry a GST invoice;
   - the second stock batch's real date and amount (30 Nov is an estimate);
   - whether paid-then-cancelled prepaid orders #1012 and #1018 were refunded;
   - re-assigned AWB credits that give back slightly more than was charged.
2. **GA4 hygiene (owner decisions):**
   - some ads send URL-encoded campaign tags, so GA cannot match those campaigns;
   - internal or test traffic is not excluded, which inflates desktop conversion;
   - add-to-cart is rare next to checkout starts.
3. **Creative statistics are thin.** Only 8 ads clear the ₹5,000 library floor. Pooling by concept (same media) is
   the next generic upgrade.
4. **The ideas prompt ignores the brand's "never allowed" list.** Its hard-coded format list includes "Offer / Urgency",
   so one idea still pushes urgency against the brand's rule. Feed `brand_brain/05_offers_and_calendar.md`'s "Never
   allowed" line into the prompt.
5. **Value rules decisions for the owner:**
   - the -50% to +50% band (several Gehna rules hit the cap);
   - sharing one rule set across Gehna's four ad sets (6 sets per account);
   - location rules built from all-channel store orders;
   - re-pulling Gehna's November breakdowns, which were pulled on 20 Nov;
   - the first real Attach, which proves whether the connector accepts the two fields. The sheet route works by hand
     either way.
6. **Setup interview on the console.** The Setup screen does not show the interview yet; it is CLI and skill only.
   Next step: `GET /api/setup/intake` and a form on the Setup screen.
7. **The skills are first versions.** `founder-brand-setup` follows the Peach Bucket setup. `media-buyer-setup` follows
   Gehna's, minus founder mode. Both were dry-run on throwaway brands: an Indian agency client and a US founder
   brand. Neither has yet been run on a brand new to the pack. Keep adding lessons to `setup/lessons.md`.
8. **Goal replay** opens on 25 Dec (it needs 120 days of data).
