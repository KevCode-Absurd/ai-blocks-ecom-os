---
name: media-buyer-setup
description: Set up the AI Meta media buyer (the Meta ads area of AI Blocks D2C OS) for a D2C brand, ads side only, in one guided pass. For an agency or freelancer running a client's ads, or an owner who only wants the ads managed. Asks every question up front (country, store platform, payments, cash on delivery, tax, shipping, product cost, Google Analytics, brand documents), skips what does not apply, connects each source read-only, works out break-even ROAS and the target, checks the numbers tie out, and turns on the always-on agent. Use when someone says "set up the media buyer", "add a client brand", "onboard a brand for ads", "just the ads", or opens a fresh install as an agency. If the owner wants profit and loss, cash, stock or net income too, use founder-brand-setup instead.
---

# Set up the media buyer for a brand (ads only)

You are setting up the AI media buyer for one brand. The job is the ads: spend where it earns more than it costs,
pause what loses, and say why. That needs four things to be right: the ad account, the orders, the margin per order,
and break-even ROAS. It does not need the whole business (stock, rent, loans, cash). That is `founder-brand-setup`.
The other areas (Google ads, creative, SEO, pages, email and SMS) can be turned on later: `docs/START_HERE.md`, step 8.

**Which skill?** If the person running this owns the brand and wants net income, cash or stock, stop and use
`founder-brand-setup`. If you are not sure, ask one question: "Do you want only the ads managed, or also the
whole-business view: profit and loss, cash and stock?"

Ask everything once, early, so the person can then mostly watch. Do not ask anything a file or a signed-in page
already answers: read it.

Work from the pack folder (it has `core/`, `agents/`, `clients/`). Use the pack's Python (`.venv`) for every command.
If `.venv` is missing, have them run `setup.cmd` (Windows) or `bash setup.sh` (Mac, Linux) first.

## Hard rules

- **Read-only everywhere.** Meta, the store, the courier panel, the gateway, Google Analytics, Sheets and Docs are
  only read. Nothing in the ad account changes without a yes in the console's approval path.
- **Never ask for or type a password, key or token.** The person pastes keys into `clients/<brand>/.env` themselves.
  Never read `.env` aloud. If a page needs a sign-in, ask them to sign in to it in your browser and carry on after.
- **No customer data in files.** No names, emails, phone numbers or street addresses. State and postal code are fine.
- **Facts come from a person or a source, never a guess.** A margin, a fee or a price is an answer or something read
  from a bill or export. When you must estimate, write it down as an estimate and put it on the open-questions list.
- **The client's data is the client's.** For an agency, use the access the brand gave (partner access in Meta's
  Business settings, a staff or collaborator login on the store). Never ask the brand to share its own password.
- **Plain words.** Grade 8 reading level. One decision per question. Offer choices.

## Step 1: the brand folder

1. `python -m core.pack brands`. If this brand already has a folder, use it. Otherwise ask, in one message:
   - Is this an agency or freelancer running a client's ads, or the brand's own owner? (Agency: your agency's name.)
   - The brand's name, website, the country most customers live in, and the store platform.
   Then make the folder:
   `python -m core.pack setup --who <agency|owner> [--agency-name "..."] --brand-name "<name>" --store <platform> --currency <cur> --market <market> --website <url> --yes`
   (`--market`: `india_cod_heavy`, `india_prepaid` or `global_prepaid`; the interview refines it.)
2. Record the answers, with founder mode off:
   `python -m core.pack intake <brand> answer who=agency brand_name="..." country=IN website=... store_platform=shopify founder_mode=no`
   With `founder_mode=no` the interview never asks about stock, monthly costs, one-off costs or loans.
3. If the brand already had files (an older setup), run `python -m core.pack intake <brand> infer` so nothing already
   known is asked again.

## Step 2: the interview, one section per message

Loop until it says there is nothing left:

1. `python -m core.pack intake <brand> next --json` gives the open questions of one section, with each question's
   default, choices and why it matters, already worded for the brand's country.
2. Ask that whole section in **one** message. Use a choice box if you have one. Show the default so they can just say
   "yes".
3. Before asking, answer what you can yourself: the website (prices, products, returns policy), the store connector
   (payment gateways, COD, test orders), the ad account. Then ask only what is left, and say what you already found
   ("I see Razorpay and COD on the checkout; is that all?").
4. Record: `python -m core.pack intake <brand> answer id=value id=value ...`
   Multi and list answers: `gateways="razorpay;cashfree"`. For many answers at once, write them to a YAML file and use
   `--file`.
5. If something is refused, fix it and record again. Answers can be changed any time the same way.

What matters most for an ads-only setup, so push for real answers here:

- **Product cost:** a cost sheet, a bill of materials for kits, or at least an average margin per category.
- **Shipping and failed deliveries:** cost per order, and for COD markets the return (RTO) rate.
- **Discounts and fees:** prepaid discounts, the gateway rate, the platform's fee per order.
- **Tax:** whether prices include tax, and whether the brand claims tax credit on ads and costs.
- **Today's prices** (the `price_list` question): the creative agent quotes them.

The interview skips what does not apply. A US store is never asked about cash on delivery; it gets returns, refunds
and chargebacks instead. A store that ships itself is not asked about courier panels.

`python -m core.pack intake <brand> status` shows how far along it is.

## Step 3: apply, then connect each source

1. `python -m core.pack intake <brand> apply`. It writes `workspace.yaml`, `connections.yaml`, the losses after the
   sale, and `clients/<brand>/setup/plan.md`.
   - It fills only what is missing. If a file already has comments, it is not rewritten: the plan's "Merge by hand"
     section lists what to add, and `setup/<file>.proposed.yaml` holds it. Merge those yourself, keeping every comment.
2. Open `setup/plan.md` and work down "Connect, in this order". Do the steps marked for you. Ask the person only for
   the steps marked "you" (adding a connector, signing in, pasting a key into `.env`, granting partner access). Then
   check that the files each source lands exist and have rows.
3. The minimum to start: **Meta** and **orders** and **product cost**. Shipping, GA4 and brand documents make it
   better and can come in the first week. Say which ones are still missing.

## Step 4: margins, break-even and the target

1. `/onboard <brand>` (or follow `agents/d2c-meta-media-buyer/runtime/onboard.md`). The part that matters is
   `brand_brain/09_economics.md`: contribution per order after product cost, shipping, failed deliveries, discounts,
   fees and tax; break-even ROAS (1 ÷ contribution margin on revenue); and the target ROAS.
2. Show the working, line by line, with where each number came from. Ask the person to confirm or correct each line.
   An agency confirms with the brand, not by guessing.
3. If prices changed recently, show break-even at today's price and blended over all orders.

## Step 5: check the numbers before anyone trusts them

Do not report a number until it ties out. For each source, compare with the source's own total:

- **Meta:** `python -m core.pack sync <brand>` then `python -m core.pack doctor <brand>`. Every day's ads add up to the
  account's spend. The gap should be 0.
- **Orders:** count and revenue for one full month equal the store's own report. Test orders are excluded.
- **Shipping:** the courier wallet or invoice total equals what the panel shows. Check whether its amounts already
  include tax.
- **Google Analytics:** the property's tag id matches the store's pages, and its purchases are in the same range as
  the store's orders.

## Step 6: the first review and always-on

1. `python -m core.runtime.run clients/<brand> --job history_review --engine subscription --model claude-opus-5-5`.
   It is the heaviest run (20 to 40 minutes on their plan). Say so first.
2. With a Gemini key in `.env`: `python -m core.connect.creative_library clients/<brand>`, then
   `python -m core.pack run <brand>` for the creative analysis and playbooks.
3. `python -m core.alwayson init <brand>`, then `python -m core.alwayson install <brand> --every <minutes>` (an agency
   with several brands: `install all`). It prints one command; the person runs it. You never install a scheduled task
   yourself.
4. Write the nightly task from the plan's "The nightly task runs" list, in that order, ending with
   `python -m core.pack sync <brand>` and the value rules step
   (`python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/value_rules.py clients/<brand>`).

## Step 7: hand over

Tell them, in a few lines: what is connected, what is still open (the plan's "Still open" list and any estimate you
made), break-even ROAS and the target, who approves changes (the brand or the agency), and where to look (the console
at http://127.0.0.1:8767, and `clients/<brand>/outputs/agent/brief.md` for this week's plan). End with the one decision
that is theirs to make next.

Never, without a yes in this chat: turn on sending, set `act.dry_run false`, install a scheduled task, or call any
tool that changes the ad account, the store or the courier panel.

## Lessons from real setups

Read `agents/d2c-meta-media-buyer/setup/lessons.md` (in a zipped skill: `references/lessons.md`) before Step 2, and
use every lesson tagged **[both]**. Skip the ones tagged **[founder]**. When this setup teaches something new, add it
to that file, so both setup skills learn it.
