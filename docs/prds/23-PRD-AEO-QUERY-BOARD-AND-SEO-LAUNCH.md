# PRD 23: AEO Query Board and SEO Launch & Watch

Status: built 10 Dec 2026. Screens `#seo-aeo-board` and `#seo-launch` in the SEO & AEO hub.
Code: `core/engine/aeo_queries.py`, `core/engine/seo_launch.py`, `core/templates/seo/aeo_value.json`,
`core/console/seo_desk_routes.py`, `core/console/ui/screens/aeo_board.*`, `core/console/ui/screens/seo_launch.*`.
Tests: `core/test/test_aeo_query_board.py`.

## 1. Why

The AEO / GEO tab (PRD 03) already asks buyer questions on ChatGPT, Gemini and Claude and scores the answers. Owners
asked for four things it did not do:

1. **Questions sorted by money.** Which questions are worth winning for *this* business, by stage of intent, and
   including city questions when the brand has a shop ("best jeweller in <city>", "<category> shop near <area>").
2. **Control over the list.** Pick 10, 30 or 50; see them by stage; edit, add, move, switch off or delete any one.
3. **The answers side by side.** The same question on ChatGPT, Gemini and Claude next to each other.
4. **Who to reach.** Every site the answers cite, ranked so that a site controlling many valuable questions where the
   brand is missing comes first, with the right move for that kind of site.

The owner also shared a long new-domain SEO playbook. Section 4 keeps what applies to a D2C store and drops the rest.

## 2. AEO Query Board (`#seo-aeo-board`)

### 2.1 Where the brand sells
`detect_presence` reads the Brand Brain (competitor files skipped) for store words ("flagship store", "showroom",
"boutique", "outlet", "store on/in") with a city from `aeo_value.json` within ~90 characters, plus a street or area
("<Name> Road", "<Name> Nagar", "<Name> Mall"). A city in another country counts only when it appears next to a store
word twice. Result: `online` or `omnichannel`, cities, areas, country, and the lines it read. The owner can override
(`save_presence`) or go back to the Brand Brain (`reset_presence`).

### 2.2 Five stages of intent

| Stage | Funnel | Base value | Examples |
|---|---|---|---|
| Has a problem | Top | 16 | "how to choose <product> for <occasion>", a pain in the shopper's words |
| Exploring options | Top | 36 | "best <product> in <country>", "top <category> brands in <city>" |
| Comparing | Middle | 52 | "alternatives to <rival>", "<rival> vs <rival>", "is <rival> worth it" |
| Choosing where to buy | Bottom | 68 | "most trusted <seller> in <city>", "best online store to buy <product>" |
| Ready to buy | Bottom | 80 | "<product> under <price>", "<seller> near <area>", "<category> on EMI", "buy ... with cash on delivery" |

Value (1 to 100) = base x reasons, each shown on hover: names a store city or area (x1.2 at choose/buy, x1.1
otherwise); near-me with a store (x1.15) or near-me without one (x0.7); names a price or a way to pay (x1.1); names a
rival (x1.1); a best-selling product (x1.1); a high-ticket occasion (x1.1). It ranks closeness to a sale, not search
volume, and says so on screen.

Default split for 30 questions: 15% / 20% / 20% / 20% / 25%. Inside a stage the highest value wins, one per template
before a second from the same template, so the list stays varied. Questions the owner typed or edited are kept on
every rebuild and count toward the total. Five questions that name the brand are added when they fit under the cap;
they feed the wrong-facts check only and sit in their own row.

Product words come from the catalog and best sellers (a best seller counts five times; the hero product's kind leads).
When the catalog has no everyday product noun, the category itself is the product.

### 2.3 The run
`start_run` asks every enabled question on each chosen AI in a background thread: ChatGPT through the OpenAI API
(web search), Gemini through the Gemini API (Google Search grounding), Claude through the Claude CLI on the owner's
plan (never an API key). 4 / 4 / 3 answers at once. Progress is written to `outputs/seo_desk/aeo_job.json` and the
screen polls every 3 seconds. An AI without a key is skipped up front and named; a failed call is saved as failed with
its real error (for example a key out of credit), never as a made-up answer. The answers then go through the AEO desk's
one scoring path (`seo_desk.run_geo_visibility` with the collected answers), so the AEO / GEO tab, the fix list,
wrong facts and outreach all update too.

### 2.4 Side by side
For each question: three columns (ChatGPT, Gemini, Claude) with Named #n / Not named / Failed, the brands named in
order (the brand highlighted), the answer text with the brand and rivals marked, and the pages it used. Filter by stage
or "only where an AI left you out". The newest measured answer per question and AI is used, so a partial rerun still
fills the grid.

### 2.5 Sites to reach
Every cited page is grouped by site. Gemini's Google redirect links are resolved by their title. Each site gets:

- **Reach** = sum over the questions it appears in of value x (1 + 0.5 per extra AI that cites it) x (1.0 if the brand
  is missing from that answer, 0.3 if named).
- **Kind** from `aeo_value.json`: forum, video, marketplace, local listing, social, reference, review site, publisher,
  a rival's own site, the brand's own site. Each kind has its move (answer the thread with disclosure and no link,
  send a piece for review, list best sellers, claim the listing, pitch the editor, win it with your own comparison page).
- A stage heat strip, which AIs cite it, rivals named alongside it, the questions (you named or missing) and the pages.

Rivals' sites, the brand's own site and encyclopedias sink to the bottom. Forum threads are listed separately as
"threads the AIs already read".

## 3. API

```
GET  /api/desk/seo/aeo/board            everything the screen draws
GET  /api/desk/seo/aeo/job              run progress
POST /api/desk/seo/aeo/plan             {count: 10|30|50, keep_custom}
POST /api/desk/seo/aeo/query            {action: add|edit|delete|toggle|stage, id, query, stage}
POST /api/desk/seo/aeo/presence         {mode, cities, areas, country} | {reset: true}
POST /api/desk/seo/aeo/run              {engines, query_ids}
GET  /api/desk/seo/launch/state
POST /api/desk/seo/launch/run
POST /api/desk/seo/launch/manual        {id, done}
POST /api/desk/seo/launch/gsc           {csv, period}
```

## 4. SEO Launch & Watch (`#seo-launch`)

### 4.1 Kept from the playbook, as live checks (read only)
1. One canonical host: http/https x www/non-www all reach one final address in one hop.
2. No leftover noindex (meta robots or X-Robots-Tag) on the home, a product and a collection page.
3. Canonical tag = page address = sitemap URL (https, one host, no parameters).
4. A sitemap index split by page type, listed in robots.txt.
5. lastmod dates that change only when a page changes (warn when 80%+ share one date).
6. WebSite structured data with name and alternateName.
7. Organization (or Store) structured data with a logo and sameAs profiles.
8. A favicon of 48 px or more.
9. Real `<a href>` links to products and collections in the raw HTML.
10. Google, Bing and the AI search bots allowed in robots.txt.

AI bot rules by path, llms.txt, product schema and price-in-HTML stay on the Technical Audit tab.

### 4.2 Kept, as owner set-up steps (ticked by hand)
Search Console Domain property; submit every child sitemap; request indexing for the home page then top pages; look at
the rendered product page in URL Inspection; Bing Webmaster Tools import; IndexNow; Cloudflare AI crawler settings;
a GA4 "AI assistants" channel; the Generative AI report monthly; saved brand / non-brand filters.

### 4.3 Kept, as the weekly watch
Paste a Search Console Queries.csv: brand vs non-brand (regex built from the brand's names and one-letter typos),
non-brand share of impressions, questions Google already shows the store for, and queries in positions 11 to 30 by
impressions ("improve these pages first"). The brand, question and AI-assistants regexes are ready to copy.

### 4.4 Kept, as pages to build
A store page per city (LocalBusiness markup) when the brand has shops; "<product> for <occasion>"; "<product> under
<price>"; "<rival> alternative"; "<brand> vs <rival>"; a trust page (certification, returns, delivery, payment). Each
lists the question it should win and the supporting questions from the AEO board and Search Console, with a link into
Content Studio.

### 4.5 Kept, as community
Threads the AIs already cite (from the board's last run), forums and video sites in AI answers, and the posting rules
(search the problem not the product, read the rules, 9 to 1, disclose, lead with the answer, no link, no fake reviews).

### 4.6 Left out, and why
Picking a brand-new name and domain, a five-page starter site, Hacker News, dev.to / Hashnode / Medium cross-posting,
and growth on X: these fit a new software product, not an established store. Programmatic SEO is not offered until the
store has unique data for each page. Rank trackers are not used as the scoreboard; Search Console is.

## 5. Honesty and limits
- Value is a closeness-to-sale score, not search volume. Volumes need a keyword source (Search Console, Google Ads
  Keyword Planner); Search Console data is used where it has been imported.
- Answers change between runs and between people. One run is a sample; rerun before acting on a single answer.
- An AI without a key, or out of credit, shows as failed with its own error. Nothing is filled in.
- Launch checks read the live site only; nothing is changed or posted.
- No client names in code, tests or docs (brand wall). City lists, product nouns and site kinds are data.

## 6. Next 20 things to get more value from the app

1. **Kill or keep alerts from Early signals.** New ads with 2 or more red flags after day 3 go into the 9 a.m. brief
   and the Board with a one-tap pause approval, and the spend saved is counted.
2. **Pull Meta's 25% / 50% / 75% video watch rates** so early signals can judge "% viewed", not only 3-second plays.
3. **Weekly AEO rerun with a diff** in the morning brief: questions you lost, a rival newly named, a site that started
   citing you.
4. **Outreach tracker on Sites to reach:** a drafted pitch per site, status, and a check on the next rerun of whether
   the brand is now named where that site is cited.
5. **Fix packs for launch-check fails:** exact WebSite / Organization JSON-LD, canonical tags, favicon set and sitemap
   split for the store's platform (Shopify Liquid or a custom front end), ready to paste.
6. **Connect Search Console and GA4 directly** instead of CSV paste, so brand vs non-brand, page 2-3 queries and the
   AI-assistants channel trend weekly on their own.
7. **Publish from Content Studio** to the store as drafts (approval first) for the pages-to-build list.
8. **Daily budget moves by POAS:** shift spend between campaigns using break-even ROAS per category and the last 7
   days, as approvals.
9. **Creative fatigue dates:** frequency and CTR decay per ad give a refresh date, and the creative studio gets the
   brief before the drop.
10. **Next briefs from winning elements:** the account lessons' winning hooks, formats and offers turn into five new
    ad briefs with image drafts each week.
11. **Holdout test planner:** a one-click geo or audience holdout with a reading date, for brands that have never
    measured incrementality.
12. **Signal health monitor:** purchase events sent vs real orders every day; alert when the server sends more
    purchases than the store records, since that teaches Meta the wrong buyers.
13. **Repeat-buyer flows:** post-purchase email and WhatsApp sequences for collectors and gifters, with send approval.
14. **Custom-order pipeline:** enquiry to quote to order, for brands where made-to-order is a large share of sales.
15. **Store visits from ads:** offline conversions or store-visit reads so a brand with a shop sees what Meta drives
    in person.
16. **One weekly owner scorecard:** five numbers and the one decision needed, on one page and in one email.
17. **Small-account priors:** category benchmarks so a brand with few ads still gets early signals and budget advice.
18. **Approve from the phone:** reply to the brief or a WhatsApp message to approve or decline a Board card.
19. **AI cost meter per brand:** monthly model and API spend per screen, with caching where answers repeat.
20. **30-minute onboarding:** setup interview, Brand Brain, first AEO run, launch checks and the first brief as one
    guided checklist, for new brands and for sales demos.
