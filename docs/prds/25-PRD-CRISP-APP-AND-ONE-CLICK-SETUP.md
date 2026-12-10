# PRD 25: A crisp app and one-click setup

Date: 10 Dec 2026. Status: shipped.

## 1. The problem

Screens explain themselves in paragraphs. Setup is a wall of steps: which key, which file, which line to paste in
`.env`. An owner opens a screen and reads before they can act. That is the opposite of what a busy founder needs.

## 2. The rule (the benchmark for every screen)

1. **No blocks of text.** No paragraph on any screen. A line of visible text is at most about 10 words. One sentence,
   never two.
2. **Learn more lives behind an (i).** Anything longer goes into `K.help(...)` (hover or tap), `K.tip(...)` on a label,
   or `K.pageInfo(...)` beside the page title. Long how-tos go to the guide (`/guide#...`), linked from the (i).
3. **Anything not set up shows one button.** `+ Set up`. Nothing else: no key names, no file paths, no steps on the
   screen.
4. **Setup is a step-by-step dialog.** One instruction per screen, Back and Next, a paste box when a value is needed,
   then a last screen that lists what was filled and a **Verify** button that really checks it works.
5. **Keys live in Settings > Connections.** One tile per service: connected or not, one button. Values never come back
   to the page.
6. **Plain words, grade 8, no em dashes, no brand names in shared code.**
7. **As simple as possible, but not simpler.** Cut words and clutter, never a number or a control the job needs.
8. **One big idea per screen.** Each tab does one job. It leads with one main thing; the rest sits behind a tab, a
   drawer or "How it works".
9. **Layers, by job.** Area, then channel, then the jobs inside it: Growth Channels > Meta Ads > Budget & Pacing >
   Pacing. Each channel holds everything that role needs (Meta for a Meta buyer, Google for a Google buyer, SEO & AEO
   for an SEO lead). Testing stays one place for every channel.
10. **The person can change what they see.** Edit metrics (the headline numbers), Edit layout (move or hide cards) and
    Edit chart (pick which lines a chart draws, up to 3), all saved per person.
11. **Learn more goes to the exact place.** Each tab's "Learn more" opens the guide at that tab's own section.

## 3. What we build

### 3.1 Shared pieces (core/console/ui/wizard.js, wizard.css)

- `K.wizard({title, steps, finish})`: the dialog. Progress bar, "2 of 6", Back / Next, Enter moves on, Esc closes.
  A step is `{title, text, link?, field?}`. The last screen lists each field (Added, Saved, Skipped, Missing) and runs
  `finish`; it shows Connected or the reason it is not.
- `K.setup.button(id)`: the one `+ Set up` button. `K.setup.gate(el, id)`: a slim "Not set up yet" line with the
  button, for a screen that cannot show anything without that connection.
- `K.help`, `K.tip`, `K.pageInfo` already exist in kit.js and are the (i).

### 3.2 Connections registry (core/console/setup_flows.py)

17 services, grouped Ads, Store, Search, Messages, AI: Meta Ads, Conversions API, Google Ads, Shopify, Metabase,
Shiprocket, Search Console and GA4, Klaviyo, WhatsApp, Email, Slack, Teams, Gemini, OpenAI, PageSpeed, Firecrawl,
Microsoft Clarity. Each has short steps, the fields to paste, and a real check:

| Service | Check (read only) |
| --- | --- |
| Meta Ads | reads the ad account name and currency |
| Conversions API | reads the dataset name |
| Shopify | reads shop.json |
| Metabase | reads the current user |
| Shiprocket | signs in |
| Search Console and GA4 | gets a Google token for the service account |
| Klaviyo | lists one list |
| WhatsApp | reads the sending number |
| Email | signs in to the mailbox |
| Slack, Teams | checks the address shape only (a real check would post a message) |
| Gemini, OpenAI, PageSpeed, Firecrawl | one read call |

Routes: `GET /api/desk/setup/list`, `GET /api/desk/setup/flow?id=`, `POST /api/desk/setup/save` (owner),
`POST /api/desk/setup/verify` (owner). Values are written to the brand's `.env` (with its backup and audit line); a
pasted Google JSON key goes to `clients/<brand>/secrets/` and the `.env` points at it. The approval-link secret is made
for the owner. A service that already works through Claude's connector (Meta by MCP) shows Connected without a key.

### 3.3 Settings > Connections (screens/connections.js)

A tile per service: a dot (green connected, red check failed, amber half done, grey off), the name, one short line, an
(i) with the last check's result, and one button: `+ Set up` or `Edit`.

### 3.4 Every screen, trimmed

Each screen is cut to the rule in section 2. Setup cards inside screens (Channels, Conversions API, Search Console,
Content Studio publish, Klaviyo, WhatsApp, Gemini, calls and calendar keys) become the one button. Explanations move
behind the (i). Empty states: a title of six words or fewer, a hint of ten or fewer.

### 3.5 Layers, editing and Learn more

- **Layers.** The sidebar already groups places by area (Growth Channels, Intelligence, Agency, Workspace); a place
  has tabs, a tab may have sub-views. Moved: Google Ad Copy now sits in Google Ads (it is a Google buyer's job), not in
  Creative Studio.
- **Edit chart.** `K.chart(el, {key, catalog, defaults, max})` in kit.js: a line chart with an "Edit chart" menu of
  every line it can draw. Saved in `prefs.charts[key]` (core/console/prefs.py keeps up to 6 per chart). Used on the
  daily trend charts (`brand_overview.js` and `google_overview.js`).
- **Learn more.** The tab header's two links ("How this works", "Glossary") become one "Learn more" link to
  `/guide#<that tab's section>` (hubs.js `GUIDE_AT`); a tab with no section opens its place's section.

### 3.6 Value rules setup in the guide

Making a value rule set in Ads Manager is a how-to, not screen text. It lives in the guide (`/guide#valuerules`),
step by step, and the attach flow is a step-by-step dialog: open Ads Manager, make the set from the sheet, paste its
ID, attach, verify.

### 3.7 Data asked for in the same message

- **Age, gender and device by day from Meta.** Pulled daily with the other breakdowns, so short look-backs (14 days)
  use exact days, not prorated months.
- **Video watch rates.** 25%, 50% and 75% mean the share of plays that reached that much of the video's length:
  Meta's `video_p25/p50/p75_watched_actions` over video plays (3-second plays only when there is no plays count).

## 4. Done when

- No screen has a visible paragraph. The scan (`scan.py`, words per visible string) finds no visible string over about
  12 words outside an (i), the guide or a code comment.
- Every "not set up" place shows one `+ Set up` button that opens the dialog.
- Every tab has one "Learn more" that lands on a guide section that exists.
- Daily trend charts have Edit chart; the choice survives a reload.
- The full test suite passes, and an end-to-end browser pass opens every place at desktop and phone width with no
  errors.
- Committed to main, pushed, the desktop app rebuilt, the console restarted.
