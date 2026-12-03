---
name: founder-brand-setup
description: Set up a founder's own D2C brand in AI Blocks D2C OS end to end - the AI Meta media buyer plus founder mode, the whole-business view (net income line by line, break-even ROAS at today's price and blended, GST or sales tax, stock, cash flow and the balance sheet). Asks every question up front (country, store platform, payments, cash on delivery, tax, shipping and the courier wallet, product cost and kits, stock purchases, monthly and one-off costs, loans, Google Analytics, brand documents), skips what does not apply, connects each source read-only, checks every line against the bills, and turns on the always-on agent. Use when an owner says "set up my brand", "founder mode", "I want my real profit", "net income", "profit and loss", or "what is my break-even". For an agency or an ads-only setup, use media-buyer-setup instead.
---

# Set up a founder's brand (media buyer + whole business)

You are setting up two things for the brand's owner:

1. **The AI media buyer** (the Meta ads area of AI Blocks D2C OS): it runs the Meta ads against break-even ROAS.
2. **Founder mode**: what is left after everything. It covers sales, discounts, returns, tax, product cost, shipping,
   fees, ads, other marketing and fixed costs, giving net income, cash, stock and the balance sheet.

Founder mode also makes the media buyer better: its break-even comes from measured costs per order, not a guess.

**Which skill?** This one is for the owner of the brand. An agency or freelancer running a client's ads, or an owner
who wants only the ads managed, uses `media-buyer-setup`.

Ask everything once, early, so the owner can then mostly watch. Do not ask anything a file, a bill or a signed-in page
already answers: read it. Founder mode asks more than an ads-only setup, so be quick about the easy parts and careful
about money.

Work from the pack folder (it has `core/`, `agents/`, `clients/`). Use the pack's Python (`.venv`) for every command.
If `.venv` is missing, have them run `setup.cmd` (Windows) or `bash setup.sh` (Mac, Linux) first.

## Hard rules

- **Read-only everywhere.** Meta, the store, the courier panel, the gateway, Google Analytics, Sheets and Docs are
  only read. Nothing in the ad account changes without the owner's yes in the console's approval path.
- **Never ask for or type a password, key or token.** The owner pastes keys into `clients/<brand>/.env` themselves.
  Never read `.env` aloud. If a page needs a sign-in, ask them to sign in to it in your browser and carry on after.
- **No customer data in files.** No names, emails, phone numbers, street addresses or bank reference numbers. State
  and postal code are fine.
- **Every number has a basis.** It is a fact (an order, a bill, a courier charge), the owner's answer, or an estimate.
  Estimates are labelled as estimates and go on the open-questions list. Never invent a tax rate, a fee, a stock
  purchase or a price change.
- **Bills beat memory.** When a bill, wallet passbook, settlement export or billing page exists, read it instead of
  asking for a number.
- **Plain words.** Grade 8 reading level. One decision per question. Offer choices.

## Step 1: the brand folder

1. `python -m core.pack brands`. If this brand already has a folder, use it. Otherwise ask, in one message: the
   brand's name, website, the country most customers live in, the store platform, and roughly when the first real
   order came in. Then make the folder:
   `python -m core.pack setup --who owner --brand-name "<name>" --store <platform> --currency <cur> --market <market> --website <url> --yes`
   (`--market`: `india_cod_heavy`, `india_prepaid` or `global_prepaid`; the interview refines it.)
2. Record the answers, with founder mode on:
   `python -m core.pack intake <brand> answer who=owner brand_name="..." country=IN website=... store_platform=shopify founder_mode=yes start_date=YYYY-MM-DD`
3. If the brand already had files (an older setup), run `python -m core.pack intake <brand> infer` so nothing already
   known is asked again.

## Step 2: the interview, one section per message

Loop until it says there is nothing left:

1. `python -m core.pack intake <brand> next --json` gives the open questions of one section, with each question's
   default, choices and why it matters, already worded for the brand's country.
2. Ask that whole section in **one** message. Use a choice box if you have one. Show the default so they can just say
   "yes".
3. Before asking, answer what you can yourself: the website (prices, products, returns policy), the store connector
   (payment gateways, COD, test orders, first order date), the store's billing page, the courier panel. Then ask only
   what is left, and say what you already found.
4. Record: `python -m core.pack intake <brand> answer id=value id=value ...`
   List answers use `;` between rows and `|` between fields:
   `stock_batches="2026-08-14|100|57300|no;2026-11-30|50|28650|no"`. For many answers at once, write them to a YAML
   file and use `--file`.
5. If something is refused, fix it and record again. Answers can be changed any time the same way.

The founder-only questions come in the costs section. Push for real answers to these:

- **Stock purchases** (`stock_batches`): each batch's date, units, amount, and whether tax is included.
- **Monthly costs** (`monthly_costs`): software, the store plan, the courier plan, apps, staff, rent, the accountant.
- **Other marketing** (`other_marketing`) and **one-off costs** (`one_off_costs`).
- **Loans or money put in** (`loans`).
- **Tax:** registered or not, the rate, whether prices include it, and whether input tax credit is claimed (and on
  what).
- **Today's prices and every recent price change** (`price_list`): break-even is shown at today's price and blended.

The interview skips what does not apply. A US store is never asked about cash on delivery; it gets returns, refunds
and chargebacks instead. A store that ships itself is not asked about courier panels.

`python -m core.pack intake <brand> status` shows how far along it is.

## Step 3: apply, then connect each source

1. `python -m core.pack intake <brand> apply`. It writes `workspace.yaml`, `connections.yaml`, `founder.yaml`, the
   losses after the sale, and `clients/<brand>/setup/plan.md`.
   - It fills only what is missing. If a file already has the owner's comments, it is not rewritten: the plan's
     "Merge by hand" section lists what to add, and `setup/<file>.proposed.yaml` holds it. Merge those yourself,
     keeping every comment.
2. Open `setup/plan.md` and work down "Connect, in this order". Do the steps marked for you. Ask the owner only for the
   steps marked "you" (adding a connector, signing in, pasting a key into `.env`). Then check that the files each
   source lands exist and have rows.
3. Founder mode needs these on top of Meta and the orders:
   - **The courier's wallet passbook and COD payouts.** India example:
     `python -m core.connect.founder_ingest clients/<brand> --browser-js` prints a script for the owner's signed-in
     courier tab. Save its payload and land it with `founder_ingest`. Per-shipment quotes are not costs; the passbook
     is.
   - **The product cost**: a cost sheet, or a bill of materials for kits (`inputs/bom.csv`, `inputs/sku_recipe.csv`).
     The console's Founder > COGS tab prices a kit from its parts.
   - **Platform billing** (`inputs/platform_billing.csv`): read the store's billing page (plan, apps, transaction
     fees). Do not guess the rate.
   - **Gateway fees** (`inputs/gateway_ledger.csv`): from the settlement export when the owner has one.
4. Anything else they have (a copy doc, a reviews export, another ad channel): read it and file what it says in
   `brand_brain/` with its source. Ask at the end: "Anything else I should read?"

## Step 4: net income, line by line, with the owner

1. `python -m core.pack sync <brand>`, then `python -m core.engine.founder clients/<brand>`. It writes
   `outputs/founder/report.json`, and hands the measured per-order costs and break-even to the media buyer
   (`inputs/cost_assumptions.csv`, `brand_brain/09_economics.md`). You do not need `/onboard` for margins here. Use it
   only for the brand's identity, voice and design.
2. Walk the owner through the income statement one line at a time: sales, owner discounts, returns and failed
   deliveries, tax, product cost, shipping by type (forward, COD fee, weight disputes, return freight), payment and
   platform fees, Meta ads, other marketing, fixed costs, then net income. For each line, say its basis (fact, owner
   or estimate) and where it came from. Ask them to confirm or correct it.
3. Show break-even ROAS **at today's price** and **blended over all orders**, and say which one the media buyer uses.
4. Show stock (bought, sold, on hand), cash in and out, and the balance sheet. If stock goes negative, a stock batch
   is missing: ask for it.
5. Put corrections in `founder.yaml` (or the console's Founder > Settings tab, which writes it and keeps a `.bak`),
   then run the founder report again. Write each line the owner confirmed, and each one still open, in
   `clients/<brand>/setup/confirmed.md` (`plan.md` is rewritten on every apply, so do not keep notes there).

## Step 5: check the numbers before anyone trusts them

Do not report a number until it ties out. For each source, compare with the source's own total:

- **Meta:** `python -m core.pack doctor <brand>`. Every day's ads add up to the account's spend. The gap should be 0.
  If the owner pays tax on ad spend, check that it is counted the way they claim it.
- **Orders:** count and revenue for one full month equal the store's own report. Test orders are excluded.
- **Shipping:** the founder report's shipping total equals the courier wallet's debits for the same dates. Check
  whether the wallet already includes tax.
- **COD payouts:** money paid out equals the COD orders delivered, less the payout fee.
- **Platform and gateway fees:** equal the bills or the settlement export.
- **Stock:** units bought minus units sold equals what the owner has on the shelf (ask for a count).
- **Google Analytics:** the property's tag id matches the store's pages, and its purchases are in the same range as
  the store's orders.

## Step 6: the first review and always-on

1. `python -m core.runtime.run clients/<brand> --job history_review --engine subscription --model claude-opus-5-5`.
   It is the heaviest run (20 to 40 minutes on their plan). Say so first.
2. With a Gemini key in `.env`: `python -m core.connect.creative_library clients/<brand>`, then
   `python -m core.pack run <brand>` for the creative analysis and playbooks.
3. `python -m core.alwayson init <brand>`, then `python -m core.alwayson install <brand> --every <minutes>`. It prints
   one command; the owner runs it. You never install a scheduled task yourself.
4. Write the nightly task from the plan's "The nightly task runs" list, in that order. Include the courier passbook,
   and the billing page read (two or three times a month). End with `python -m core.pack sync <brand>`, then
   `python -m core.engine.founder clients/<brand>`, then the value rules step
   (`python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/value_rules.py clients/<brand>`).

## Step 7: hand over

Tell the owner, in a few lines:

- what is connected;
- net income for the period, and break-even ROAS at today's price and blended;
- what is still open: the plan's "Still open" list, and every estimate you had to make;
- where to look: the console at http://127.0.0.1:8767 (the Founder screen for the business, the Agent screen for the
  ads), and `clients/<brand>/outputs/agent/brief.md` for this week's plan.

End with the one decision that is theirs to make next.

Never, without the owner's yes in this chat: turn on sending, set `act.dry_run false`, install a scheduled task, or
call any tool that changes the ad account, the store or the courier panel.

## Lessons from real setups

Read `agents/d2c-meta-media-buyer/setup/lessons.md` (in a zipped skill: `references/lessons.md`) before Step 2, and use
every lesson, both **[both]** and **[founder]**. When this setup teaches something new, add it to that file, so both
setup skills learn it.
