---
name: media-buyer-setup
description: Set up the AI Meta media buyer for a new D2C brand from start to finish in one guided pass. Asks every question up front (country, store platform, payments, cash on delivery, tax, shipping, costs, Google Analytics, brand documents), skips the ones that do not apply, writes the brand's files, connects each data source read-only, checks the numbers tie out, and turns on the always-on agent. Use when someone has just installed the pack, the desktop app or the console and says "set up", "onboard my brand", "add a brand", "get started", or opens a fresh install.
---

# Set up the AI media buyer for a brand

You are setting up the media buyer for one brand. The owner should answer everything once, early, and then mostly
watch. Do not make them come back to be asked one thing at a time. Do not ask anything a file or a signed-in page
already answers: read it.

Work from the pack folder (it has `core/`, `agents/`, `clients/`). Use the pack's Python (`.venv`) for every command.
If `.venv` is missing, have them run `setup.cmd` (Windows) or `bash setup.sh` (Mac, Linux) first.

## Hard rules

- **Read-only everywhere.** Meta, the store, the courier panel, the payment gateway, Google Analytics, Sheets and
  Docs are only read. Nothing in the ad account changes without the owner's yes in the console's approval path.
- **Never ask for or type a password, key or token.** The owner pastes keys into `clients/<brand>/.env` themselves.
  Never read `.env` aloud. If a page needs a sign-in, ask them to sign in to it in your browser and carry on after.
- **No customer data in files.** No names, emails, phone numbers or street addresses. State and postal code are fine.
- **Facts come from the owner or a source, never a guess.** A tax rate, a fee, a stock purchase or a price change is
  the owner's answer or something read from a bill or export. When you must estimate, write it down as an estimate
  and put it on the open-questions list.
- **Plain words.** Write for a busy founder at a grade 8 reading level. One decision per question. Offer choices.

## Step 1: the brand folder and the first answers

1. `python -m core.pack brands`. If this brand already has a folder, use it. Otherwise ask, in one message:
   who they are (own brand, or an agency), the brand's name, website, the country most customers live in, and the
   store platform. Then make the folder:
   `python -m core.pack setup --who <owner|agency> --brand-name "<name>" --store <platform> --currency <cur> --market <market> --website <url> --yes`
   (`--market`: `india_cod_heavy`, `india_prepaid` or `global_prepaid`; the interview refines it.)
2. Record those answers in the interview:
   `python -m core.pack intake <brand> answer who=owner brand_name="..." country=IN website=... store_platform=shopify`
3. If the brand already had files (an older setup), run `python -m core.pack intake <brand> infer` so nothing they
   already told you is asked again.

## Step 2: the interview, one section per message

Loop until it says there is nothing left:

1. `python -m core.pack intake <brand> next --json` gives the open questions of one section, with each question's
   default, choices and why it matters, already worded for the brand's country.
2. Ask that whole section in **one** message. Use a choice box if you have one. Show the default so they can just say
   "yes". Say the one-line "why" only when the question is surprising.
3. Before asking, try to answer it yourself: the website (prices, products, returns policy), the store connector
   (payment gateways, COD, test orders, first order date), a signed-in billing page. Then ask only what is left, and
   say what you already found ("I see Razorpay and COD on your checkout; is that all?").
4. Record: `python -m core.pack intake <brand> answer id=value id=value ...`
   Multi and list answers: `gateways="razorpay;cashfree"`, `stock_batches="2026-08-14|100|57300|no;2026-11-30|50|28650|no"`.
   For many answers at once, write them to a YAML file and use `--file`.
5. If something is refused, fix it and record again. Answers can be changed any time the same way.

The interview skips what does not apply. A US store is never asked about cash on delivery or failed COD deliveries;
it gets returns, refunds and chargebacks instead. A store that ships itself is not asked about courier panels. The
whole-business questions (stock, monthly costs, loans) come only when the owner wants founder mode.

`python -m core.pack intake <brand> status` shows how far along it is.

## Step 3: apply, then connect each source

1. `python -m core.pack intake <brand> apply`. It writes `workspace.yaml`, `connections.yaml`, `founder.yaml` (with
   founder mode), the losses after the sale, and `clients/<brand>/setup/plan.md`.
   - It fills only what is missing. If a file already has the owner's own comments, it is not rewritten: the plan's
     "Merge by hand" section lists what to add, and `setup/<file>.proposed.yaml` holds it. Merge those yourself with
     an edit, keeping every comment.
2. Open `setup/plan.md` and work down "Connect, in this order". For each source: do the steps marked for you, ask the
   owner only for the steps marked "you" (adding a connector, signing in, pasting a key into `.env`), then check that
   the files it lands exist and have rows.
3. Some owners will have a source you did not plan for (a copy doc, a reviews export, a second ad channel). Read it
   and file what it says in `brand_brain/` with its source. Ask at the end of setup: "Anything else I should read?"

## Step 4: check the numbers before anyone trusts them

Do not report a number until it ties out. For each source, compare against the source's own total:

- **Meta:** `python -m core.pack sync <brand>` then `python -m core.pack doctor <brand>`. Every day's ads add up to the
  account's spend. Report the gap; it should be 0.
- **Orders:** count and revenue for one full month equal the store's own report. Test orders are excluded.
- **Shipping:** the courier wallet or invoice total equals what the panel shows. Per-shipment quotes are not costs;
  the wallet (passbook) is. Check whether the courier's amounts already include tax before adding any.
- **Platform and gateway fees:** from the bills or the settlement export, not a rate guess, when those exist.
- **Google Analytics:** the property's tag id matches the one on the store's pages, and its purchases are in the same
  range as the store's orders. An empty property under the wrong Google login is common: check each login.

With founder mode: `python -m core.engine.founder clients/<brand>`, then walk the owner through net income line by
line (sales, discounts, returns, tax, product cost, shipping by type, fees, ads, other marketing, fixed costs) and
the break-even ROAS at the current price and blended over all orders. Ask them to confirm or correct each line.

## Step 5: the first review and always-on

1. `python -m core.runtime.run clients/<brand> --job history_review --engine subscription --model claude-opus-5-5`.
   It is the heaviest run (20 to 40 minutes on their plan). Say so first.
2. With a Gemini key in `.env`: `python -m core.connect.creative_library clients/<brand>`, then
   `python -m core.pack run <brand>` for the creative analysis and playbooks.
3. `python -m core.alwayson init <brand>`, then `python -m core.alwayson install <brand> --every <minutes>`. It prints
   one command; the owner runs it. You never install a scheduled task yourself.
4. Write the nightly task from the plan's "The nightly task runs" list, in that order, ending with
   `python -m core.pack sync <brand>` (and `python -m core.engine.founder clients/<brand>` with founder mode).

## Step 6: hand over

Tell the owner, in a few lines: what is connected, what is still open (from the plan's "Still open" list and any
estimate you had to make), the break-even ROAS, and where to look (the console at http://127.0.0.1:8767, and
`clients/<brand>/outputs/agent/brief.md` for this week's plan). End with the one decision that is theirs to make next.

Never, without the owner's yes in this chat: turn on sending, set `act.dry_run false`, install a scheduled task, or
call any tool that changes the ad account, the store or the courier panel.

## Lessons from real setups (keep adding)

These come from brands already set up. Each is a question to ask or a check to run, never a fact about a brand.

- **Off-store discounts.** Some brands give prepaid buyers a discount at the payment step, so the store shows the full
  price but less is collected. Ask; otherwise revenue is overstated on every prepaid order.
- **Test orders.** Owners test their own checkout. Ask for the order numbers and the name they used, and exclude them.
- **Courier wallets include tax.** In India, aggregator wallet amounts usually already include GST. Adding GST on top
  overstates shipping. Check one invoice.
- **COD fees are not always billed.** The courier's per-shipment quote can include a COD fee the wallet never charged.
  Book what the wallet shows.
- **COD payout fees.** Couriers can keep a fee from each COD cash payout (a COD remittance fee). It is its own cost line.
- **Weight disputes.** Couriers sometimes bill a far heavier weight than the box. Book them as a cost, show net income
  with and without them, and ask whether the owner is disputing them.
- **Platform fees.** A hosted store can charge a fee on every order paid through another gateway, plus a monthly plan
  (sometimes discounted for the first months) and app charges. Read the billing page instead of guessing.
- **Price changes.** Break-even depends on today's price. Ask for every recent price change with its date, and show
  break-even at the current price and blended over all orders.
- **Stock purchases.** Ask for each batch (date, units, amount, tax included or not). Without them, stock and cash
  flow go wrong (stock can even show negative).
- **Google Analytics under another login.** The live property is often under the brand-domain Google login, with an
  empty property under the owner's personal login.
- **Refunds on cancelled prepaid orders.** Ask whether paid-then-cancelled orders were refunded.
- **Young accounts.** Under 120 days of data, some analyses (goal replay, ad-level trait tests) cannot run yet. Say
  when they open instead of showing thin numbers as firm.
- **Ad URL tags.** Check that every ad's URL parameters are plain (not URL-encoded) and name the campaign the same way
  Meta does, or GA cannot tie its sessions to the right campaign.
- **Internal traffic in GA.** Owner and team test checkouts inflate desktop conversion. Suggest excluding internal
  traffic in GA (the owner's call; never change GA settings yourself).
