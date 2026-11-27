# Brand Brain: index (template)

Brand: <name> (<domain>), brand id <brand-id>.
Last updated: <YYYY-MM-DD>.

Copy this folder to `clients/<brand-id>/brand_brain/` and fill it in. Client folders are gitignored, so brand facts never enter the repo. The machine summary that code reads is `clients/<brand-id>/brand_brain.json` (schema: `core/memory/brand_brain.schema.json`); these Markdown files explain and source it. Which skill loads which file: `agents/d2c-meta-media-buyer/brand_brain_map.yaml`.

Write at a grade 8 to 9 reading level. Every fact gets a source and a status tag. No source, no fact.

## Files

| File | What it holds | Read by |
|---|---|---|
| 01_identity.md | Story, positioning, price tier, years, store platform, markets, what makes the brand different | all skills; creative, copy |
| 02_products.md | Category, material and variant structure, price bands, collections, heroes and best sellers, AOV, category mix over time, returns | data-analyst, creative-intel, decision-planner, experiment-manager; creative, copy |
| 03_customers.md | Who buys (Meta age x gender, region, placement), new vs repeat, payment modes, personas, why they buy, occasions | data-analyst, creative-intel, account-auditor, decision-planner, experiment-manager; creative, copy |
| 04_voice.md | Voice, words to use and avoid, banned and risky claims, every store promise with its source, conflicts | creative-intel, deployer; creative, copy |
| 05_offers_and_calendar.md | Every offer seen, by year; the yearly calendar for the category joined to the brand's sales | data-analyst, decision-planner, experiment-manager, account-auditor; creative, copy |
| 06_proof.md | Reviews and quotes already used in public ads, certifications, counts, press | creative-intel; creative, copy |
| 07_design.md | Colours, fonts, logo, photo style, what good creative looks like for this brand | creative-intel; creative |
| 08_competitors.md | Who the brand competes with and how it differs | creative-intel, account-auditor; creative, copy |
| 09_economics.md | Margins, costs, AOV, gross profit per order, break-even ROAS, targets, channel spend split | data-analyst, account-auditor, decision-planner, experiment-manager, record-keeper, signal-qa |
| 10_channels_and_tracking.md | Ad accounts, pixel and CAPI, other channels, data systems, what to trust | signal-qa, data-analyst, account-auditor, deployer, record-keeper |
| 11_ad_copy_history.md | Patterns across all past copy: angles, hooks, offers, proof lines, CTAs, changes by year | creative-intel; creative, copy |
| 12_learnings.md | What the account history says; the record-keeper's dated log | decision-planner, account-auditor, experiment-manager, record-keeper, creative-intel |
| 13_open_questions.md | Missing data and owner questions, highest value first | all skills |
| sources/ | Clean copies of owner documents (ad-copy docs, brand books) | copy, creative-intel |

## Status tags

| Tag | Meaning |
|---|---|
| [observed] | Seen in data, the site, the ad account or the Ad Library |
| [owner] | The owner said it, or it is in an owner document |
| [inferred] | Worked out from other facts; a draft |
| [test-value] | A test or guessed number; never report it as real |
| [conflict] | Sources disagree; say which looks current and why |
| [missing] | Not known yet; listed in 13_open_questions.md |

## Source codes

List every source once here and give it a short code (for example `site:faq`, `orders-db`, `meta-api`, `tracker`). Include the file path or URL and the date it was pulled.

| Code | Where | Pulled |
|---|---|---|
| <code> | <path or URL> | <date> |

## Section status

Fill one row per section: present / partial / inferred / test value / conflict / missing.

| File | Section | Status |
|---|---|---|
| 01 | <section> | <status> |

## Rules for anyone editing

- Do not overwrite an [owner] fact with an [inferred] one; add a [conflict] note.
- Margins and costs stay [test-value] until the owner gives real ones; then update brand_brain.json and run `python -m pytest core/test -q`.
- Keep customer names only as they appear in the brand's own public ads.
- No secrets here: name an env var or connection, never paste a key or token.
- Never put another brand's facts into this template folder; it is committed code.
