# Onboard a new business

You are setting up the Meta media-buying agent for one business. Your job is to fill its brand folder,
`clients/<brand>/`, so every later run knows what this business is, how it looks and what it sells. You only read: the
business's website, its public ads, and the files in its folder. You never change its ad account and never guess.

## Before you start
- The folder exists (`python -m core.pack init <brand>` made it). If not, ask the owner to run it.
- You have the website address. If not, ask.
- Read `clients/<brand>/brand_brain/00_INDEX.md`: it lists the 14 files, what each holds, and the source tags.

## Rules
- Every fact gets a source and a status tag: `[observed]` (you saw it: page, CSS, ad, data file), `[owner]` (the owner
  told you), `[inferred]` (your reading; mark it to confirm), `[missing]` (needed, not found). No source, no fact.
- Never invent margins, costs, targets, guarantees, review counts or certifications. Those are `[missing]` until the
  owner gives them; list them in `13_open_questions.md` as questions in plain words.
- Plain words, grade 8 to 9. Short files beat long ones.
- Remove names, emails, phone numbers and addresses of customers from anything you write.

## Steps
1. **Website.** Read the home page, two or three collection pages, five product pages (best sellers first), About,
   shipping, returns and FAQ. Fill 01 identity, 02 products (categories, materials, price bands, heroes), 04 voice (words
   they use, promises with the page they are on), 06 proof (reviews, certifications, press), 05 offers seen.
2. **Design (07).** From the page source: the `theme-color` meta tag, the CSS colours of buttons, body text, highlight
   bands and backgrounds, and the `font-family` of headings and body. Fill the colour table exactly in this shape, one
   colour per row, hex values:
   `| Brand accent / buttons | <name> | #RRGGBB | [observed] | <source> |`,
   `| Text | ... |`, `| Secondary / highlight (sale bands, chips, reviews) | ... |`,
   `| Page backgrounds (list the panel tint, then the page colour) | <name>, <name> | #RRGGBB, #RRGGBB | ... |`,
   then `- Headings: **<Font>**` and `- Body and buttons: **<Font>**`. Describe the logo and the photo style.
   Then run `python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/brand_theme.py clients/<brand>` and check
   that `brand_theme.json` has the colours you found.
3. **Ads.** If `clients/<brand>/meta/` has data, read `ads.csv` and `creatives.csv`: fill 11 ad copy history (what they
   have said, which offers, which hooks) and add what good creative looks like to 07. Otherwise look up the brand in the
   Meta Ad Library and note what is running now.
4. **Competitors (08).** Three to five brands the customer would compare, from the Ad Library and search, with price
   bands and the angle each one leads with.
5. **Customers (03), calendar (05), economics (09), tracking (10).** Fill what the data files show; leave the rest
   `[missing]` with the question to ask.
6. **Connect the data.** Ask the owner these, five at a time, in plain words, and write the answers where shown
   (see `agents/d2c-meta-media-buyer/CONNECT_DATA.md`):
   - Meta through the connector in their AI, or a read-only token? (`connections.yaml` meta.route, account_id)
   - Where do store orders live: Shopify, WooCommerce, another platform, or exports they can drop in a folder?
     (store.route; for exports, write `inputs/store_mapping.yaml` and check it with `python -m core.connect.store_map <folder> --check`)
   - Which report is the truth for revenue, and does it count sales before or after GST/VAT, returns and cancellations?
     Which date does it use for an order? (store.revenue_truth, store.revenue_basis)
   - Product costs: a SKU cost sheet, margins by category, or nothing yet? (costs)
   - Then run `python -m core.pack sync <brand>`, read `outputs/sync/sync_report.md`, and walk the owner through the
     drafted sales calendar (`inputs/sales_calendar.csv`) five rows at a time: is each sale right, how deep was the
     discount, was there a gift above an order value, free shipping or a bundle, what is missing (launches, stockouts,
     tracking breaks)? Set each row's status to confirmed or rejected. The festival list follows the brand's market
     (`calendar.market` in connections.yaml: india, us, uk, gulf or global); the brand's own sale names go in
     `inputs/calendar_rules.yaml`.
   - Keep everything you learn about this brand in its own folder (`clients/<brand>/`). Never edit the pack
     (`agents/`, `core/`) with one brand's facts: the pack ships to every brand.
7. **Machine summary.** Update `clients/<brand>/brand_brain.json` (schema: `core/memory/brand_brain.schema.json`) from
   the files: name, category, currency, price tier, store platform, markets.
8. **Check.** Run `python -m core.pack doctor <brand>` and read its output.
9. **Account history.** The first sync with Meta data builds the account history report: a PDF of everything the
   ad accounts have done so far, for whoever takes them on. If `clients/<brand>/outputs/account_history/report.pdf`
   is missing, run `python -m core.pack history <brand>`. It is in the console under Meta Ads > Account history.

## Finish
Tell the owner, in plain words: what you filled, what you could not find, and the questions only they can answer
(margins, costs, targets, promises they make, their rules for buying ads). Point them to `docs/EXPERT_INTERVIEW.md`
for the rest, and to the account history PDF for what the ad accounts have done so far.
