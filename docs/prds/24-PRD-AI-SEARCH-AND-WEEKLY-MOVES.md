# PRD 24: AI search for D2C brands, and this week's Meta moves

Status: built 10 Dec 2026. Builds on PRD 22 (Early signals) and PRD 23 (AEO Query Board, SEO Launch & Watch).

## 1. Why

PRD 23 listed the next 20 things that add the most value. The owner asked for twelve of them now, and for the AEO
board to do what dedicated AI-visibility tools do, made specific to D2C brands. The reference was an AI-visibility
platform for brands; what it offers, in its own terms, is: buyer questions tracked per AI; each answer labelled
picked first, mentioned or missing for you and each rival; a recommendation ranking; what the AIs praise, criticise or
get wrong; the pages behind each answer grouped by owner, with earned-media pitches; drafts tested before publishing;
CMS publishing; product facts and structured data for shopping agents; campaigns that show which changes moved which
answers; and an audit trail.

What a D2C brand needs from that list, and what it does not:

| Their feature | Here | Why |
|---|---|---|
| Picked first / mentioned / missing, recommendation ranking | **Rivals** tab | The owner's question is "who does ChatGPT send my buyer to". |
| Brand perception | **What AI says** tab + SEO desk wrong facts | A wrong price or return policy in an answer loses the sale. |
| Citations by owner, earned media with pitches | **Sites to reach** + **Outreach** tracker | Most D2C citations are publishers, marketplaces and listings. |
| Product facts for agents | **Shopping agents** check + fix pack | Shopping agents read Offer, price, stock, returns, shipping from markup. |
| Campaigns | **Campaigns** tab | Did the gift-guide pages move the gift questions? |
| Audit trail | **Changes** tab log | What happened when. |
| Weekly tracking | **Weekly rerun** + 9 a.m. brief line | |
| CMS publishing of drafts | Content Studio **Send to store as a draft** | Shopify only, unpublished, owner click. |
| Simulating hundreds of drafts against AI answers | Left out | Costly per brand and unproven; reruns on real answers show what moved. |
| Per-audience pages and tone capture | Left out | The Brand Brain already holds avatars and voice. |

## 2. AEO Query Board additions (`#seo-aeo-board`, `core/engine/aeo_insights.py`)

All read from answers already saved in geo.json. No model calls except the weekly rerun.

1. **Next moves.** Up to five, ranked by money at stake: the top reachable site you are missing from (not yet
   pitched), an open wrong fact, the most valuable question lost since the last run, missing product facts for
   shopping agents, and the rival picked first most often.
2. **Rivals.** You, the Brand Brain's rivals and rivals the owner adds. Per brand: picked first % (first brand the
   answer names), named %, share of question value where named, per AI and per stage. "You rank 4 of 6." Other
   brands the answers keep naming (3+ answers, generic words and places filtered) can be tracked with one click.
3. **What AI says.** Every sentence naming you, tagged praise / concern / neutral by word lists in
   `core/templates/seo/aeo_value.json` (`insights`). Labelled as a word check, not a judgement.
4. **Outreach tracker.** "Draft a pitch" on any site to reach uses the SEO desk's grounded pitch
   (`seo_desk.upsert_outreach_draft`) plus the questions that site shapes. Statuses drafted, sent, replied, won,
   dropped (mirrored to the SEO desk's outreach list). On "sent" the board stores how many answers citing the site
   named you; every later run shows the move. Nothing is sent from the app.
5. **Campaigns.** Name + questions. "After" = runs newer than the newest run when the campaign started (start date
   as a fallback). Named % before and after, for the campaign's questions and for the rest, with a caution that small
   groups move by chance.
6. **Shopping agents.** Five product pages from the sitemap (a product sitemap's URLs are trusted whatever their
   shape), read without JavaScript. Ten facts: Product, price + currency, availability, SKU/GTIN, brand, images,
   return policy, shipping, ratings, a real description; plus llms.txt and an open product feed. Platform-aware fix
   pack: Shopify Liquid JSON-LD, or a generic block with "render it on the server" for Next.js and others.
7. **Changes and log.** Per question and AI, the newest answer against the one before: won, lost, rival newly
   named, sites newly cited or dropped. A log of runs, pitches, campaigns and checks.
8. **Weekly rerun.** Off by default. When on, the always-on watcher (every 15 minutes) starts the run on the chosen
   day after 6 a.m., once, skipping an AI that failed every answer last time. Each finished run writes
   `outputs/aeo/owner_queue.json`, which the morning brief reads (only for 36 hours).

API: `GET desk/seo/aeo/insights`; `POST desk/seo/aeo/{rival, pitch, pitch/update, campaign, agents, weekly, geo/check, geo/rewrite}`.

### 2a. Make pages quotable (`core/engine/aeo_geo.py`), from the GEO study

Source: Aggarwal et al., "GEO: Generative Engine Optimization", KDD 2024, doi 10.1145/3637528.3671900. They rewrote one
of the five sources behind 10,000 questions (GEO-bench) and measured how much of the AI answer used it.

| Method | Lift, position-adjusted words (simulated engine) | Here |
|---|---|---|
| Quotations | +41% (Perplexity about +21%) | Quotes check; rewrite uses page quotes or quotes the owner pastes, word for word |
| Statistics | +31% (Perplexity up to +37% on impression) | Numbers per 100 words; store order counts rounded down offered as real numbers |
| Fluency | +28% | Sentence length |
| Cite sources | +28% | Named certificates, labs, standards, press; outbound links |
| Keyword stuffing | -8% | Most repeated question word over 2.5% of words is flagged |

- Per question type (the study's per-category results): statistics lead for best, comparison, alternatives and
  persona questions; cited sources for price and branded (factual) questions; quotations for how-to (explanation).
- Lower-ranked sources gained most (fifth result: cite sources +115%, quotations +100%, statistics +98%); the top
  result lost. That is the small D2C store's position against marketplaces, so this is the lever the tab sells.
- Rivals gains **Share of answer**: the study's position-adjusted word count applied to brand names (words of
  sentences naming the brand x e^(-position/sentences), over the answer's words; shared sentences split equally).
- The rewrite (AI writes, Brand Brain checks) may only use the page, the Brand Brain, the store's own order counts and
  pasted quotes; a quote not found in those is flagged; missing facts become [ADD: ...] gaps. Nothing is published.
- Not tested in the study: product or shopping questions. The method-to-question mapping for those is our reading.

## 3. SEO hub additions

- **Fix packs on SEO Launch & Watch.** Every failed check gets the code to paste and where (WebSite and
  Organization JSON-LD from the Brand Brain, canonical tag, favicon set, robots lines, an honest sitemap note).
- **Search Console and GA4, direct.** `core/connect/google_search.py`: OAuth refresh token or a service account.
  The pull fills the same rows the CSV import did, so the weekly watch is unchanged; GA4 adds AI-assistant sessions.
- **Publish from Content Studio.** `core/connect/store_write.py` creates an unpublished Shopify page or blog post
  (needs `write_content`); the owner's click is the approval; one draft per asset.

## 4. This week's moves (`#weekly-moves`, Meta hub, `core/engine/weekly_moves.py`)

1. **Budget moves by profit.** Last 7 days per live campaign (the owner picks 7, 14, 30, 60 or 90; `?days=`): profit per rupee = gross profit / spend (break-even
   1.00). Winner 1.15+ with 3+ purchases, loser under 0.85, campaigns under 3% of spend left alone. Winner and
   loser: move 20% of the loser's daily budget to the best winner. Only losers: cut the worst two by 20%. Only
   winners: add 20% to the best. Board kind `budget_move`; a yes runs `controls.create` (validators, 3x step
   limit, dry run). Campaigns with ad set budgets are refused with the reason. Cards post once a day after 8 a.m.
2. **Creative refresh dates.** Per live ad: impression-weighted 14-day click-rate trend against its best 3-day
   stretch; refresh when the trend reaches 70% of that best ("now" if already there). Frequency 3.5+ flagged.
   "Brief a replacement" posts a creative brief card.
3. **Briefs from winning elements.** The firm winners in `outputs/creative-intel/element_winners.json` are paired
   into five briefs; the AI writes and the Brand Brain checks (`ai_writer.write_checked`). Mondays on their own, or
   on a click. With no model the pairs show and the copy waits.
4. **Purchase check.** Meta purchases against store orders per day (added to `api.profit` `meta_vs_store`): more
   than the store (duplicates), none for two days while the store sells (stopped), or Meta's share of orders halving.
   Flags go into the brief.
5. **Holdout planner.** From `incrementality.lift`: geo holdout if orders carry a region, else Meta Conversion
   Lift, else time split; the shortest option that detects half of Meta's effect, else the longest with a warning.
   Start next Monday, read a week after the end. "Save the plan" records it on Incrementality & Lift.

API: `GET desk/moves/state`; `POST desk/moves/{budget/propose, briefs/write, briefs/send, fatigue/brief, holdout/save}`.

## 4a. Value rules planned (`#valuerules`, `core/engine/value_rules_plan.py`)

Builds on the per ad set engine (`value_rules.py`: shrinkage, Meta's limits, rule order, eligibility, setup sheet,
attach through the ledger). Owner picks a goal (`poas` profit per rupee, default when break-even is known; `roas`;
`aov` sales value per order, Meta's own meaning of a value rule) and a look-back (7 to 730 days, or all history with
recent months weighted fully and older ones at the tuning weight).

1. **Account rule set.** All campaigns pooled per group, empirical-Bayes shrinkage. A universal rule also needs
   cross-campaign agreement (spend share of campaigns where the group beat that campaign's own average, at least
   `agree_min` 0.55 over at least 3 campaigns) and no recent-vs-older flip. Otherwise "per campaign". Up to 8 rules.
2. **Live campaigns.** Hierarchical estimate: each campaign's log ratio pulled toward the account's value for the
   same group with tau measured from how far campaigns really differ (floor 0.08, cap 0.60). Rules tagged against
   the first account rule that covers the same people. "Attach to this campaign" runs `apply(step attach)` for each
   eligible ad set with the campaign (or account) rules recorded on the ticket.
3. **New campaign.** Learn from similar campaigns (name-word overlap), the account, or picked campaigns; pooled and
   pulled toward the account; setup sheet; the rule set ID goes on Launch.
4. **Past campaigns.** Leave one campaign out, rebuild the account set with the same checks, score each person
   group (finest grid per axis) on the one rule Meta would give it. Hit rate and median lift are the realistic
   numbers; "if Meta fully shifts" (spend moves by (1 + change)) is an upper bound.
5. **Window.** Monthly breakdown rows count by their share of days in the window; placement uses campaign x day.
   Store orders by state are filtered to the window. Meta returns no purchases on region breakdowns, so location
   rules come from store orders and stay account-wide.

API: `GET desk/value-rules/plan?basis=&days=`; `POST desk/value-rules/plan/new`, `POST desk/value-rules/plan/attach`
(owner). First result on a large account takes about 5 seconds; after that it is served from memory, and when the
warehouse changes the last answer is shown while a fresh one is worked out in the background.

## 5. Elsewhere

- **Video watch rates.** 25/50/75/100% watched counts on the ad-day pull (both routes), stored, and judged in
  Early signals ("not pulled yet" until the next pull).
- **Repeat buyers** (Flows screen): collectors and gifters from store orders, email and WhatsApp sequences written
  by the AI and checked by the Brand Brain, "Ask to send" as a Board card, "Push as draft" only. Nothing is sent.

## 6. Honesty and limits

- Tone tags are word lists. Rival names are found by name match in the answer text.
- Campaign before/after is a comparison, not a controlled test.
- Fatigue dates are a straight-line trend; a promotion or a season can move them.
- Budget moves use Meta-credited revenue times the store's margin; they inherit Meta's attribution.
- The shopping-agent check reads five pages; a store with many templates should check one of each.
- Nothing sends a pitch, an email, a WhatsApp message or a budget change without the owner's yes.
