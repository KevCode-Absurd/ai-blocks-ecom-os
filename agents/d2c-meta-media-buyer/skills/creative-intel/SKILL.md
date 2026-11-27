---
name: creative-intel
description: Isolated worker. Ranks ads and creative types by gross profit and attention (hook and hold rates), finds what winners share by format, angle, copy and audience slice, and writes briefs for the creative agents. Returns compact JSON only.
---

# creative-intel

**Job:** say what to make next, from what actually made money for this brand.

## Run
`scripts/creative_stats.py <workspace>` writes `outputs/creative-intel/creative_stats.json`:
- every ad with spend, purchases, value, estimated gross profit (product named in the ad or campaign -> category margin), hook rate (3-second plays / impressions), hold rate (thruplays / 3-second plays), CTR, CPM, months live;
- tags from name and copy: format (video / static / carousel / catalog), angle words (gift, festive, navaratna or birthstone, sale or offer, founder, UGC, product demo), offer present, copy length;
- winners vs losers by tag, and by age x gender cell where ad-level breakdowns exist;
- creative half-life: months until an ad's CTR fell 30% from its first month.

`scripts/gemini_tag.py <workspace>` labels every downloaded asset in `creative_library/media/assets/` against `taxonomy.json` (hook type, talent, product, offer, proof, occasion, angle, production, pacing, language, text density, 1-5 scores, transcript). The model sees only the media, never the results, so labels cannot be biased by which ads won. Already-tagged assets are skipped.

`scripts/creative_regression.py <workspace> [--min-spend 40000]` writes the maths the narrative must rest on:
- `funnel_decomposition.json`: how much of the CPA gap between ads comes from CPM, click rate and conversion rate (shares add to 1; a negative CPM share means pricier impressions bought cheaper purchases, as with warm audiences).
- `attention.json` + `hook_quintiles.csv`: hook and hold rates against click rate, conversion rate, CPA and ROAS, weighted by spend, controlling for video length and campaign role. Check `hook_definition`: 3-second plays when available, else 2-second, else the 25%-watched proxy.
- `trait_effects.csv`: every trait (format, role, product, copy features, Gemini tags) against the rest, with a bootstrap 90% interval and a 10% false-discovery flag. Only `discovery_fdr10 = true` traits may be called a pattern; the rest are hunches to test.
- `trait_model.json`: the discovered traits in one weighted regression with role and year controls, so overlapping traits are not double-counted.
- `fatigue.csv`: click rate and ROAS by month since launch.

`scripts/gemini_script.py <workspace>` maps every distinct video into timed beats (hook, problem, product reveal, detail, try-on, social proof, credibility, offer, price, urgency, gift moment, story, CTA, sign-off), plus archetype, hook promise, first line, seconds to product / offer / CTA, pacing and ending. Writes `creative_library/script_beats/`. Like the labels, the model never sees results.

`scripts/creative_deep.py <workspace>` is the deep pass (outputs in `outputs/creative-intel/deep/`). Every comparison is an **index**: value earned / value expected at the ROAS of the same month and the same role (prospecting, retargeting, catalogue), so sale seasons and retargeting's easy buyers cancel out.
- `creative_profiles.csv`: every label value (hook type, angle, talent, offer, proof, script archetype, hook promise, opening sequence, product-by-second, length band, aspect ratio, copy features...) with hook rate, hold rate, click rate, conversion rate, ROAS, index and range.
- `hook_quadrants.csv`: each hook type as stops-and-sells, stops-but-does-not-sell, sells-without-stopping-many, or neither.
- `segment_traits.csv` / `placement_traits.csv`: the same labels inside each age-gender group and each placement (index like-for-like by role). `segment_mix.csv`: where each label's money lands.
- `script_beats_compare.csv`, `script_template.json`, `script_sequences.csv`: which beats and timings the top third of video ads share against the bottom third.
- `length_curve.csv`: length bands, plus how the index changes when length doubles.
- `copy_same_media.csv`, `copy_variants.csv`, `copy_models.json`: copy isolated three ways. Same image or video with different text; text variants inside the same dynamic ad (Meta's asset breakdown, the cleanest); and copy features within the same angle.

`scripts/creative_similarity.py <workspace>` builds the lookalike index (`outputs/creative-intel/similarity/index.json`): every library ad with its labels, beat sequence, what it shows and says (embedded for meaning) and its results. The `similar_ads` tool answers "ads like this winner" (by ad id) and "ads like this concept" (by description): each lookalike with its index, how the lookalikes did as a group, which labels the winning lookalikes have more of, and, when the same image or video ran in several ads, how far their results spread (a wide spread means the placement and audience mattered more than the creative). Use it to check a new brief against the account's own history before recommending it.

Thresholds (library spend floor, minimum ads and spend per label, false-discovery rate, Gemini model) come from `tuning.yaml`, which the brand can override.

## Isolation
Runs as a stateless sub-call. It may read video frames and transcripts (from `creative_library/`) but returns only the JSON above plus briefs, so nothing heavy enters the orchestrator.

## What you write
1. Creative DNA: 3-5 traits the profitable ads share, each with the number behind it and whether it is a discovery or a hunch.
   Separate attention from buying: if hook/hold rise with CPA (viewers, not buyers), say which tags those ads share.
2. What to stop making (traits of the money-losers).
3. Three briefs (angle, format, hook in the first 3 seconds, proof, offer, CTA, audience slice), each tied to a finding and a card.
   Build each brief's beat order and timings from `script_template.json`, and pick its audience and placement from `segment_traits.csv` / `placement_traits.csv`.
4. Copy notes: what the copy isolation says, naming which of the three tests it comes from. Same-ad variants outrank same-media pairs, which outrank within-angle.
Rows marked firm are patterns. Everything else is a test to run, never a rule.

## Per-format models
`scripts/creative_format_models.py <workspace>` (after creative_regression.py): one spend-weighted model per format (image, video, carousel, dynamic, catalogue) of log POAS and log ROAS, controlling for the share of the ad's spend on sale days, funnel role and launch year; 90% ranges by resampling ads and a false-discovery bar. Refit on everyday ads only: a trait firm in all ads but not in everyday ads is a sale-season effect. Every ad gets a window (sale, evergreen, mixed); sale-window ads in the top quarter of their format and above POAS 1.0 are `sale_only_winner` and are offered only before the next sale, never as an everyday relaunch. Writes `format_models.json`, `format_trait_effects.csv`, `ad_windows.csv`.

## Visual elements and who they work for
`scripts/visual_tag.py <workspace> [--engine auto|gemini|claude] [--agree 20]` labels `taxonomy.json` `v2_fields` (shot type, shoot style, talent gender, people, setting, background, lighting, styling, body area, product scale, colour mood, text overlay) into `creative_library/tags_v2/`. Gemini when a key is found, else Claude on the owner's plan from the image or six keyframes. `--agree` labels the same assets with both and flags fields under 70% agreement as unreliable.
`scripts/creative_cells.py <workspace>` crosses every element (v1, v2, format, CTA button) with age-gender, age-gender x format and placement x format, each against its own month, segment or placement, format and funnel stage. `element_winners.json` holds the firm cells in words and the CTA reading. Briefs take their audience, placement and format from firm cells only.
