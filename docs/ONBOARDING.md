# Onboarding a business: its brand, its account, its agent

The agent is the same for every business. What makes it *yours* is the brand folder: `clients/<brand>/`. This guide
fills it. Do it once per business; after that the weekly job keeps it current.

## 1. Make the folder

```bash
python -m core.pack init <brand> --store shopify
```

`<brand>` is a short id with no spaces (for example `acme-silver`). Everything about this business lives under
`clients/<brand>/` and nowhere else.

## 2. The brand brain: what the business is

`clients/<brand>/brand_brain/` holds 14 short files. Each fact carries a source and a status: `[observed]` (seen in the
data, the site or the ads), `[owner]` (the owner said so), `[inferred]` (our reading, to confirm) or `[missing]`.
No source, no fact.

| File | Fill it from |
|---|---|
| 01 identity, 02 products, 04 voice, 06 proof | The website, product pages, About page, reviews |
| 03 customers | Meta's age, gender and region results, plus the store's customers |
| 05 offers and calendar | Past sales and offers, plus the category's festival and gifting calendar |
| **07 design** | The website's CSS, the logo, the best ads (see step 3) |
| 08 competitors | The Meta Ad Library |
| 09 economics | The owner's margins, costs and targets |
| 10 channels and tracking | Pixel, Conversions API, other channels |
| 11 ad copy history, 12 learnings | Filled by the agent from the account |
| 13 open questions | Filled by the agent; the owner answers them |

**Fastest way:** open Claude Code in the pack folder and say:
*"Onboard `<brand>`: the website is `<url>`. Follow `agents/d2c-meta-media-buyer/runtime/onboard.md`."*
Claude reads the site and the account, fills every file it can with sources, and lists what only the owner can answer.
It never guesses margins or promises; those come from the owner.

## 3. The brand's look

Every page the agent makes for this business (the full analysis report, the dashboard) uses the business's own colours
and fonts. They come from the colour table in `brand_brain/07_design.md`:

| Role | Name | Hex |
|---|---|---|
| Brand accent / buttons | Teal | #1A9E8F |
| Text | Navy | #1B2A41 |
| Secondary / highlight (sale bands, chips, reviews) | Coral | #E4572E |
| Page backgrounds (list the panel tint, then the page colour) | Sand, white | #F3E9DC, #FFFFFF |

and the type lines below it (`- Headings: **Font**`, `- Body and buttons: **Font**`). Take the hex values from the
site's CSS (`theme-color`, button and text colours) and the fonts from its `font-family` rules. Then:

```bash
python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/brand_theme.py clients/<brand>
```

writes `clients/<brand>/brand_theme.json`. It checks that text stays readable on the background (contrast 4.5 or
more) and darkens colours that are too light for text. To set the look by hand, edit `brand_theme.json` and add
`"locked": true`; the agent will never overwrite a locked theme.

## 4. Connect the ad account (read-only) and pull its history

Follow [PERMISSIONS.md](PERMISSIONS.md). It ends with the pull command, which fills `clients/<brand>/meta/` with up to
37 months of results (Meta's limit), the structure of every campaign, ad set and ad, the change history (about two years),
and the audience and placement splits.

## 5. Add the store's data

See [DATA_CONTRACT.md](DATA_CONTRACT.md). In order of value:

1. **Order lines** (one row per item sold: order id, customer id, date, product, price, status). This unlocks customer
   value, first-product payback, what people buy next, and the real-orders tracking check.
2. **Margins** by category (`inputs/category_margins.csv`), or better, a **SKU cost sheet** (`inputs/sku_cogs.csv`).
3. **Monthly store figures** and the **owner's tracker and targets**.

Remove names, emails, phone numbers and addresses before files go in. The agent needs a customer id, not a person.

## 6. First run

```bash
python -m core.runtime.run clients/<brand> --job history_review --engine subscription --model claude-opus-5-5
```

20 to 40 minutes, unattended. When it ends, open `clients/<brand>/outputs/report/index.html` and
`clients/<brand>/outputs/agent/brief.md`. Then do the owner interview ([EXPERT_INTERVIEW.md](EXPERT_INTERVIEW.md)).
