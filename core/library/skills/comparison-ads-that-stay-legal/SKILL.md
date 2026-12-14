---
name: comparison-ads-that-stay-legal
description: "Us-versus-them comparison ad concepts plus a claims sheet that holds up to platform review and to advertising law in each market where it runs (for example the US, the UK and the EU). Picks the safest comparison target for each market (a named rival, the category, the old way or the store's own past version), checks that the product really wins on a measurable attribute, compares like with like with dated evidence for both sides, and writes three to five concepts with the exact words, visuals and must-nots for each. Use when the product genuinely beats rivals on price per use, materials, warranty or a test, and the owner wants to say so without a takedown, a rejected ad or a legal letter."
---

# Us-versus-them comparison ads

**You get:** three to five comparison ad concepts (hook, comparison line, visual, proof shown, must-nots, market), a claims sheet with dated evidence for both sides of every comparison, and a list of lines that need a lawyer's eye before they run. This is general practice, not legal advice.

## When to use

- The product beats rivals on something a buyer can measure: price per use, materials, warranty, size, a lab result.
- Buyers keep asking "how is this different from the cheaper one?"
- A rival's ads or reviews show a weakness the store does not have.
- A creator made a side-by-side comparison that worked and the store wants to run it as an ad.

## Not for

- A full comparison page on the site: use `build-comparison-page`.
- Checking any ad copy for policy and claim risk: use `check-ad-copy-for-policy-and-claims`.
- Reading rivals' ads for ideas: use `store-meta-competitor`.
- Tracking rival prices over time: use `track-competitor-prices`.

## What you need

Required:

1. **The attribute the store wins on**, with the store's own proof: spec sheet, lab or test report, warranty page, price per unit maths.
2. **Rival evidence for the same attribute**: the rival's live product page, label or listing, captured as a dated screenshot with the URL (free path: a full-page screenshot plus a web archive copy).
3. **Markets the ads will run in** (US, UK, EU countries, Canada, Australia or others) and platforms.
4. **Gross profit per purchase and target cost per purchase** (`store-meta-math`).

Optional: buyer quotes that mention the rival, creator comparison videos (with usage rights), test results from an independent lab.

If the store cannot show it wins on a measurable attribute, stop: run a different angle. If rival evidence cannot be captured and dated, compare against the category or the old way instead (step 2). This job needs no account access. Running any ad needs the client's yes; lines marked "lawyer" need the client's lawyer before spend.

## Before you start: the gates

1. **The product really wins.** On the stated attribute, under the same conditions, today. Fail: stop. A comparison that only wins on a cherry-picked test is the most likely to be challenged.
2. **Both sides have dated evidence.** Fail: drop that line or switch to a category comparison.
3. **Market rules known.** In the US, naming a rival is allowed and even unflattering comparisons are allowed if truthful and not deceptive, with the basis of comparison clear; objective claims need a reasonable basis before they run. In the UK and EU, comparisons are allowed only if they compare like with like, are verifiable, do not mislead, and do not denigrate the rival or take unfair advantage of its trade mark (the CAP Code in the UK, the EU comparative advertising rules). Canada and Australia also judge the general impression an ad gives. Rivals in every market can also go to court; that risk is why lines get a lawyer flag.
4. **Profit line known.** Fail: concepts can be drafted, but no test plan.

## Steps

### 1. Find the real win

List attributes buyers care about (from reviews and objections) and, for each, the store's number and the rival's number from the evidence. Keep only attributes where the store wins clearly under the same conditions. If the products are alike, a comparison will not hold; win with a different buyer instead. Ingredient or spec labels side by side have rebuilt weak accounts when the difference is real.

### 2. Pick the target for each market

Choose one of four, safest first:

| Target | Example line shape | US | UK, EU and stricter markets |
| The old way | "[Product] versus doing it by hand" | safe | safest |
| The category | "Most [category] use X. Ours uses Y." | safe | safe if factual and not mocking |
| Own past version | "Our new one versus our old one" | safe | safe |
| A named rival | "[Our product] versus [Rival product]" | allowed if truthful; lawyer flag | like for like and provable only; factual tone; lawyer flag |
| A named rival | "[Our product] versus [Rival product]" | lawyer flag; factual tone only | allowed if truthful; lawyer flag |

In every market, and most of all the stricter ones such as the UK and EU, a rival that viewers can identify by pack, colour or slogan counts as named even if the name is hidden, because the rules cover rivals identified by implication. Never use a rival's logo; name the product in plain text only to identify it.

### 3. Make it like for like

Same size or per-unit basis, same date, same market price (with or without sales tax or VAT stated the same way for both), same variant, same test method. Write the basis on the ad ("price per 100 ml, both bought on [date] on each brand's own site"). A comparison chosen to flatter, such as an old rival price or a different pack size, fails both markets.

### 4. Build the claims sheet

One row per line any ad will say or show (see Output). Each row needs both sides' evidence, dates and a recheck date: prices weekly while ads run, specs monthly. A rival price change makes a live ad false overnight; set the recheck owner.

### 5. Write the concepts

Three to five, each a different format: side-by-side static table, split-screen demonstration, price per use receipt, label close-up, "what's inside" teardown, or a test the buyer can do at home (only if the product reliably wins). Keep the tone factual: show, do not mock. A copycat or counterfeit warning works as a story when it is true. Name a root cause rivals ignore only if every product feature maps to it.

For each concept write: hook, the single comparison line, the basis line in small text, the visual, the proof shown on screen, the market, and must-nots.

### 6. Must-nots for every concept

- No "best", "number one" or "better" with no attribute; say better at what.
- No rival product shown broken, dirty or ridiculed unless it is the real result of a fair, recorded test; in stricter markets such as the UK and EU, avoid it altogether.
- No fake reviews or AI-made "customers" switching from the rival; testimonials must be real experiences.
- No rival trademark in the ad's page name, handle or logo area.
- Price comparisons state whether sales tax or VAT is included, for both sides.

### 7. Plan the test and the recheck

Hand concepts to `write-one-page-creative-brief`. Put the claims sheet recheck on the calendar. If a rival complains or a platform removes the ad, pause that ad, check the row, fix or retire it; never argue live.

## Checks before you hand it over

- Every comparison line names the attribute and the basis (size, date, market).
- Both sides of every line have dated evidence with URL or file.
- Like-for-like is true: same size or unit, variant, date and tax treatment.
- Concepts for stricter markets (UK, EU and others with a no-denigration rule) use the old way, the category or the store's past version, or carry a lawyer flag.
- No rival logo, no mockery, no "best" without an attribute.
- Every named-rival line is flagged for the client's lawyer before spend.
- Each claims row has a recheck date and an owner.

## Output

**One-screen summary:** the attribute the store wins on, the target chosen per market, the three to five concepts in one line each, lines that need a lawyer, and the recheck schedule.

**Concept table:** #, Market, Target type, Hook, Comparison line, Basis line, Visual, Proof shown, Format, Must-nots, Lawyer flag (yes or no).

**Claims sheet (`comparison-claims.csv`):**

| Line as written | Attribute | Our value | Our evidence (file, date) | Their product and variant | Their value | Their evidence (URL, screenshot, date) | Basis (size, unit, tax) | Market | Recheck date | Owner | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|

**Legal check:** each flagged line carries one line beside it: "lawyer review before launch". **Price rechecks:** weekly, by whoever runs the ads unless the brief names someone else.

## Common mistakes

- **Comparing to make the store look good, not to be fair.** Step 3 forces like for like.
- **Naming rivals everywhere as freely as in the US.** Step 2 picks a safer target per market.
- **A true ad that turns false.** Step 4 sets weekly price rechecks.
- **"Better" with nothing after it.** Step 6 requires the attribute.
- **Mocking the rival's product.** Step 5 keeps the tone factual.
- **Comparing when the products are the same.** Step 1 stops and points to a new buyer instead.

## Sources

- Alike products should win with a different buyer.
- Name a root cause only if features map to it.
- Real ingredient or spec comparisons can lift results.
- Copycat and misconception stories.
- A quality test only works if the product wins.
- FTC policy on comparative advertising.
- US rule on fake reviews and testimonials.
- US substantiation before claims run.

What makes this skill ours: the comparison target is chosen per market, with the stricter rules on denigration and implied rivals (UK, EU and others) handled up front; every line carries dated evidence for both sides and a recheck date, because a rival's price change can make a live ad false; tax is stated the same way on both sides; and the skill stops when the product does not truly win, instead of writing a comparison that invites a challenge.

## Selling in India

Selling in India? Ishita (ishita-india-commerce) owns COD, RTO, quick commerce, Indian marketplaces and GST; hand those parts to her.

- The ASCI Code allows comparisons only if what is compared is clear, factual, accurate, provable, not chosen for an artificial advantage, and not unfairly denigrating.
- A rival viewers can identify by pack, colour or slogan counts as named. Treat India as a stricter market in step 2: use the old way, the category or the store's past version, or add a lawyer flag.
- Never show a rival product broken, dirty or ridiculed.
- Price comparisons state whether GST is included, for both sides.

Sources for this section:
- ASCI Code on comparisons and substantiation.
