# PRD 20: Lean pulls and 10x screens

Status: draft, 10 Dec 2026. Asked for by the owner: "go through each and every screen, see what has gone wrong and what is going right, cut token spend for the same results, and make each screen 10x more valuable."
Applies to every brand. Evidence comes from the two pilot brands (A and B) (live data, traces and pull logs from 3 to 10 Dec), a walk through the running app, and a code read of all ~75 screens.

Two goals, in this order:

1. **Same numbers, far fewer tokens.** Pull only what changed, never pay a model to carry data, and never let a screen visit trigger a pull.
2. **Every screen earns its place.** Each screen answers one owner question with one decision on it. Anything that doesn't is merged, hidden or deleted.

---

## Part A. Token spend

### A1. What a pull costs today (measured)

| Fact | Number | Source |
|---|---|---|
| Meta pull cost since 3 Dec, 2 brands | **≈ $34** (pilot brand A ≈ $13, pilot brand B ≈ $20), ~254 headless runs | `outputs/traces/*/claude_call*.json` |
| One "quick" refresh (6 Meta calls, Haiku) | **101k to 221k input tokens**, 3.5k output, $0.10 to $0.18, 27 to 75 s | traces, `outputs/sync/refresh_log.jsonl` |
| One nightly pull (9 to 10 calls, Sonnet) | $0.39 to $0.69, 35 to 80 s. Today's (10 Dec, 11:24) read **1.05M input tokens** | same |
| Failures | 10 Dec: 3 Haiku pulls died with "exit 129" (nothing shown to the owner) | traces/index.jsonl |
| Useful data a quick pull brings back (pilot brand A) | **~7 KB ≈ 2k tokens** (2 campaigns, 5 ad sets, 22 ads) | `GET /api/today/live` |
| Fixed cost of one empty `claude -p` turn | ~12k tokens (5k new + 7k cached) | measured 10 Dec |
| Quick pulls in one day | pilot brand A **22** (8 Dec), pilot brand B **50** (8 Dec); the schedule only asks for ~8 | refresh_log |
| Input tokens in one day | pilot brand A 4.8M, pilot brand B **11.2M** (8 Dec) | traces |
| Failed retries | pilot brand A 6 Dec: 9 failed nightly attempts before one worked | refresh_log |

**We pay ~100,000+ tokens to move ~2,000 tokens of numbers.** About 98% of each pull is overhead:

1. **The model carries the data.** Every Meta reply goes into the model's context as a tool result. The model doesn't need to read it; we parse the stream ourselves (`core/act/mcp_runner.py parse_stream`). `MAX_MCP_OUTPUT_TOKENS=200000` lets big replies in.
2. **One call per turn.** The model makes ToolSearch plus 6 calls one after another, so each turn re-reads the system prompt plus every earlier reply. 7 to 9 turns × (12k + growing replies) ≈ 135k.
3. **Screens trigger pulls.** `core/console/ui/lib.js:1936-1943` (`maybeRefreshPage`) and `lib.js:1672` (range change) call `startLiveTodaySync({maxAgeSec: 300})`. While the date range is Today, any screen visit starts a pull once the snapshot is 5 minutes old. That overrides the 60-minute rule in `notifications.yaml` (`refresh.on_open_if_older_min`). Seen live on 10 Dec: opening Overall Brand at 11:50 started a pull 9 minutes after the 11:41 one. Reorder Planner does the same for Shopify stock: it starts a `claude -p` read on open when stock is more than 6 hours old (`founder_stock.js:73`, `reorder.py:94`). And hovering the Simulator link prefetches an 8.9-second, 862 KB vector map (`lib.js:1330`).
4. **Same data asked again.** The 3 `live_status` calls (campaign, ad set and ad lists with last-7-day spend) run on every quick pull, but the live list only changes when someone edits the account. `account_daily` repeats what the campaign rows add up to.
5. **The wrong model at night.** Nightly and reconcile pulls use Sonnet (`mcp_runner.model_for`, `fast=False`), but a pass-through pull needs no reasoning.
6. **No backoff.** A failing pull retries on every tick and every screen open.

### A2. The fix: a ladder from "no model" to "lean model"

The rule: **a model is for deciding, never for fetching.** Fetching is plain code talking to an API or an MCP server.

| Rung | How Meta data comes in | Tokens per pull | Owner effort | Status |
|---|---|---|---|---|
| **R0. Direct MCP client** (recommended default) | Python speaks MCP straight to `https://mcp.facebook.com/ads` (JSON-RPC `tools/call`), no Claude session in between. Meta publishes OAuth metadata with dynamic client registration and PKCE: `https://www.facebook.com/.well-known/oauth-authorization-server/ads` → `registration_endpoint https://mcp.facebook.com/.well-known/register/ads`, `token_endpoint_auth_methods: none`, `grant_types: authorization_code`. The owner signs in once in the browser, like the Claude connector today. | **0** | One sign-in | Needs a 1-day spike. Unknown: how long the token lasts (no refresh grant is listed), so plan a "sign in again" nudge. |
| **R1. Graph API token** | `route: api` already exists (`live_today.meta_today_api`, `sync.fetch_meta_api`). A system-user token with `ads_read`. | **0** | Paste a token once | Built 10 Dec in branch `claude/meta-api-puller` (another session; going to main): on `meta.route: api` every feed (insights, breakdowns, live status, structure, creatives, media, catalogue, activity) comes straight from the Graph API via `core/connect/meta_api_runner.py`. No `claude -p`, $0 per pull. |
| **R2. Lean Claude pull** (fallback for brands on neither) | Keep `claude -p`, but: one call, all tools in **one parallel turn**, Haiku always, and the reply kept out of the model's view where the CLI allows it (a lower `MAX_MCP_OUTPUT_TOKENS` so big replies are saved to a file, which `_result_text` already reads; check in the spike). Also skip the extra ToolSearch round if the CLI can preload the one tool. | ~15k to 20k (vs 135k) | None | Code change in `mcp_runner.pull_prompt/pull_argv` + `meta_mcp.window_plan` |

The same ladder holds for every source:

| Source | Today | Target |
|---|---|---|
| Meta | Claude + MCP, 6 to 10 calls, 100k to 220k tokens | R0 or R1: 0 tokens. R2 only as a fallback |
| Store: Metabase (pilot brand A) | Direct API, 0 tokens | Keep |
| Store: Shopify (pilot brand B) | Shopify MCP via Claude when there is no token | Direct Shopify Admin API (token) or a direct MCP client to `setup.shopify.com/mcp`. Pull `orders(updated_at > watermark)` only |
| Google Ads | GAQL API, 0 tokens | Keep. Pull the last 3 days on quick, 30-day lookback weekly (late conversions) |
| GA4 | Data API | Keep. Yesterday only, nightly |
| Gold price, COGS sheet | Direct fetch | Keep. Only when the sheet's signature changes (already done) |

### A3. Pull less: the delta contract

Whatever the rung, each pull asks for the smallest thing that changes the screens.

| Pull | When | Asks for | Calls (R2 today → target) |
|---|---|---|---|
| **Intraday** | Fixed times only (e.g. 10:00, 13:00, 16:00, 19:00, 22:00) + manual Refresh | **One** ad-level insights call for today with `campaign_id, adset_id`, only ads with spend > 0, only the fields a screen shows. Campaign, ad set and account totals are rolled up in code. Reach and frequency are not additive: show them only on settled days. | 6 → **1** |
| **Structure check** | Inside the intraday pull | `activity_log` since the last watermark (small). Only if it shows creates, edits or status changes, pull `live_status` and structure for **those ids only**. | 3 → 0 most of the time |
| **Yesterday final** | 00:30 + one recheck at 12:00 (Meta credits purchases late) | Yesterday at ad level + placement and age/gender breakdowns | unchanged |
| **Weekly recheck** | Monday nightly | Last 7 days, ad level (late conversions) | unchanged |
| **Creatives / media** | Only for new creative ids seen in the structure check | Those ids only | already on demand |
| **Catalogue** | Weekly, or on the Stock screen's button | Changed products only (`updated_since`) | already on demand |

Field diet: list the Meta fields every screen and engine actually reads (grep the warehouse columns used by `core/console`, `core/engine`, `core/oracle`), and drop the rest from `window_plan`. Today's field lists run to 25+ fields per level.

### A4. Refresh rules (the cadence contract)

1. **Screens never pull.** Delete the `maxAgeSec: 300` path in `lib.js` (`maybeRefreshPage`, the range-change call at 1672 and the boot call at 2043). Screens read the warehouse and show "as of 11:41".
2. **One scheduler owns pulls:** the always-on worker. App open pulls only when the last pull is older than `on_open_if_older_min` (60), which is the existing server rule.
3. **Manual Refresh** is allowed at most once per 15 minutes per brand. Within 15 minutes it says "Updated 9 min ago" and offers "Refresh anyway" behind a second click.
4. **Backoff on failure:** after a failed pull, wait 10, 30, then 120 minutes. After 3 failures, stop and raise one alert ("Meta sign-in needed"). Never retry on screen open.
5. **Quiet hours:** no intraday pulls 23:00 to 08:00 (the nightly covers it).
6. **Budget per brand:** keep `trace.budget_gate`, but show a daily token and $ meter on Traces and in Settings. Target: under $0.25 per brand per day on R2, and $0 on R0 or R1.

### A5. Other model spend (screens and agents)

The rule for every AI call on a screen (details per screen in Part B):

1. **Numbers and sentences built from numbers are templates, not model calls.** Takeaways, tape lines, Town chat and brief bullets come from code. The model only writes a sentence a template can't, and only on a click.
2. **Cache by input hash.** Same brand-brain version + same data window + same prompt version = cached answer. No regeneration on open.
3. **Send a slice, not the brain.** Prompts get the 3 to 6 Brand Brain facts the task needs (retrieval), not every file.
4. **Cheapest model that passes the check.** Haiku for extraction and classification, Sonnet for writing, Opus only for planning a team job.
5. **Meter every call** through `trace.meter`, with tokens in and out and a reason, so Traces can show cost per screen.

### A6. Expected result

| | Today | After A3+A4 on R2 | After R0 or R1 |
|---|---|---|---|
| Pulls per brand per day | 8 to 50 | 6 to 8 | 6 to 8 |
| Tokens per intraday pull | 100k to 220k | 15k to 20k | 0 |
| Meta pull $ per brand per day | ~$1.8 to $2.7 | **~$0.15 to $0.25** | **$0** |
| Seconds per intraday pull | 27 to 75 | 10 to 20 | 3 to 8 |
| Same screens and numbers? | | Yes, rolled up from ad level | Yes |

For an agency with 30 brands, that is ~$2,000/month today versus ~$0 to $200 after.

### A7. Acceptance checks

- Opening any 20 screens in a row with range = Today starts **zero** pulls (refresh_log is unchanged).
- A quick pull on R2 logs ≤ 25k input tokens in `traces/claude_call`. On R0 or R1 it logs no model step.
- Campaign, ad set and account numbers rolled up from one ad-level call match today's 6-call pull to the rupee on 7 recorded days (`numbers_engine.verify_window`).
- Three failed pulls in a row raise one alert and no fourth try until the owner acts or the backoff ends.

---

## Part B. Every screen, 10x

### B1. What we found, in one page

**Counts.** 77 routable screens, 25 sidebar items, 15 hubs, 83 screen JS files. Control Plane has three levels of tabs. A founder needs about **5** screens a day: home, the inbox, Meta, money, and the chat.

**What is going right (keep it):**
- Screens paint from the warehouse and are fast: most first calls are under 1 s and repeats take ~3 ms. No screen calls a model just by opening, apart from the pull leak in Part A.
- AI work sits behind buttons and its results are saved per desk.
- Honest touches: "Too early to judge", "est." tags in Founder P&L, the sample-size math on Ad Tests, Budget Curves' own accuracy card, the "default, not learned" wording on Lessons.
- Safe writes: one approved change per Meta call, exactly-once, read-back, "nothing publishes" in Launch.
- Strong pieces worth promoting: the Meta vs Store toggle, the India SMS/WhatsApp compliance checks, the per-rule check dots on tickets, and the "1% gold = ₹37.8k/month" line.

**What has gone wrong (the five root causes):**

1. **One question, many answers.** For the same 30 days:
   - Profit after ads is −₹1.64L on Meta Overview/Profit, but **+₹7.8L** on the Town chip.
   - Gross profit is ₹6.91L on Overview and ₹5.75L on Analysis.
   - ROAS is 3.15, 3.18, 3.54 and 4.22 on different screens.
   - Break-even is 5.8, 5.82, 5.70, 6.15, 8.07, and 3.95 on Google.
   - CPA is ₹5,691, ₹10,397 and ₹11,103.
   - Reach is summed across days (`api.py:386`, `manager.py:34`), so frequency is understated.
   - Cause: three totals engines (`api.today`, `insights`, the simulator) and per-screen break-even maths.
2. **Advice ignores profit and noise.**
   - Pacing says spend 34% more, and the goal line says "Scale fast", while every live campaign is below break-even.
   - Daily ROAS for a 1–4 orders/day brand is mostly ₹0, yet levers claim "+₹30k/week".
   - Ad Tests need 1,466 days.
   - Experiment Log calls 0.97× ads "proven winners".
   - Budget Curves loses to "ROAS stays the same" but still feeds "money at stake".
3. **Old data shown as current, and silent failures.**
   - Signals is 15 days old yet blocks scaling.
   - Lessons and Memory upkeep stopped 28 Nov.
   - Account History was built 4 Dec; evals last ran on 1.0.0 while 1.5.0 is live.
   - The COGS sheet returns 401 every night while Sources says "ok".
   - Catalog Stock shows 0/0 from an empty file.
   - Live pulls fail with "exit 129" and nobody is told.
4. **Two of everything, and trust breaks.**
   - "Is it live?" has four answers (Actions publish, Settings approve with sending off, Control Plane dry_run, Agent switch).
   - The Control Plane Guardrails tab is enforced nowhere.
   - Agent Command's "Approve" writes to its own ledger and never reaches the real queue.
   - There are five activity feeds, five campaign builders, three test screens, three places for RTO, two goal stores and three ways to add a brand.
   - Demo CRM leads show as real inside pilot brand A.
   - Town's P0 is just "first in the list", and some Town lines are scripted fiction.
5. **AI output that is wrong or unsafe.**
   - The claim filter bans the word "gold" (`creative_desk.py:689`, `seo_desk.py:3688`, substring match in `ai_writer.py:334`), so good lines become template filler.
   - Ad images are made without the product photo (`creative_desk.py:3019`).
   - Private sales stats ride inside the hero-product text and go to OpenAI and Gemini in GEO questions.
   - llms.txt says "COD not offered" (wrong) and lists units sold.
   - Google suggests a tROAS of 4.54 against a real break-even of 5.8.
   - The retention brand kit pairs the wrong product title, price, link and image (`retention_desk.py:770`).
   - The Gemini key is sent in the URL (`launch_studio.py:89`), and Launch falls back silently to canned jewellery copy.

### B2. The 10x rules (every screen must pass these)

1. **One question, one decision.** The header says the answer in one sentence ("Ads lost ₹1.6L this month; the store still made ₹7.8L after ads"), then one chart, one table, and the button for the decision. No screen without a decision on it.
2. **One numbers engine.** Every money figure comes from `core/console/numbers_engine` with one break-even, one ROAS, one CPA and one reach rule. A screen-level test fails if two screens disagree for the same dates.
3. **Profit first, three views.** Every money headline shows **Meta says / store says / likely real** (Lift's range). Losses are shown before revenue.
4. **Noise-aware by default.** When a brand makes fewer than ~10 orders a day:
   - default to 7-day rolling figures;
   - mark the last 3 days "sales still coming in";
   - judge ads on leading signals (cost per add-to-cart, checkout rate);
   - show a sample-size badge on every claim ("based on 9 purchases").
   - Never show a ₹/week uplift from fewer than ~30 purchases.
5. **Freshness on everything.** Every card shows "as of …". Anything older than its promise turns amber and says why ("COGS sheet: sign-in expired").
6. **One inbox.** Every proposal from every desk (pacing, value rules, levers, launches, stock hides, creative refreshes) is a ticket in Actions, with its sent and answered status. Nothing is approved anywhere else.
7. **Nothing invented.** No scripted agent lines, no template filler passed off as AI, no "P0" without money attached, no demo data without a banner.
8. **Hide what isn't connected.** An unconnected channel is one "Connect" card, not six empty ones.
9. **Builders' tools live in Admin.** Data, Traces, Log, Learn, raw Control Plane, Setup commands and CRM never show to a founder.
10. **Design.** Black and white, Space Grotesk + JetBrains Mono. Green #0ECB81 and red #F6465D only for profit and loss; purple only for non-P/L series. Plain words (no "RAG", "TF-IDF", ".env", "DuckDB"). The app's existing direction stands; this PRD changes structure, not skin.

### B3. The new map: 77 screens → 12 places

| # | Place (sidebar) | Holds | Replaces |
|---|---|---|---|
| 1 | **Home** | Morning brief: money in three views, top 3 decisions, health strip (tracking, data freshness, failures, tokens today). The Town map stays as an optional look, built on the same brief. | Town, Overall Brand, the Town header chips |
| 2 | **Inbox** | Every ticket, priced, with blocking reason and sent/answered status | Action Queue, Email Approvals & Outbox, Agent Command approvals, Pacing proposals, Value Rules apply |
| 3 | **Meta** | Overview · Campaigns · Next test · What works · Tracking | Meta Overview, Ads Manager, Ad Library, Campaign Structure, Launch Studio, Plan Next, Playbooks, Analysis, Signals, Profit CAPI, Pacing, Goals, Budget Curves (hidden) |
| 4 | **Money** | P&L · Ads profit · Costs (gold, COGS, RTO) | Founder P&L, Campaign Profit, Unit Costs, Input Costs, Shipping & RTO |
| 5 | **Stock** | Ads on sold-out · Reorder | Catalog Stock, Reorder Planner |
| 6 | **Forecast & tests** | Forecast (Oracle) · Tests · Lift | Oracle, Simulator, Ad Tests, Experiment Log, Incrementality |
| 7 | **Creative** | Static · Video (3 steps) | Static Ads, Video Ads, Influencers & UGC (kept, fixed) |
| 8 | **Search** | Google (behind a connect gate) · AI search (AEO) with a fix list and "write the page" | Google Overview, Keywords, Feed & Bidding Audit, Google Ad Copy, AEO/GEO, Technical Audit, Content Studio |
| 9 | **Site** | Pages · Conversion (with speed) | Page Builder, CRO & Heatmaps, Site Speed, Coherence (as a per-ad check) |
| 10 | **Retention** | Flows (edit email, SMS and WhatsApp steps inside) · Calendar | Overview & Calendar, Email Studio, Automated Flows, SMS/WhatsApp/Push |
| 11 | **Brand** | Brand facts · What the agent learned | Living Brand Brain, Brand Memory, Performance Lessons |
| 12 | **Settings** | Live or dry run (one switch) · Agent · Notifications · Rules · Connections · People | Workspace Settings, Always-On Runs, Safety Rules, System & Connections, Sources, Access Checklist, Brand Intake, Onboarding wizard |
| | **Atlas** (Ctrl+J, everywhere) | Chat | Atlas AI |
| | **Admin** (builder flag only) | Data · Traces · Log · Evals · raw Control Plane | Warehouse Data, AI Traces, Activity Log, Golden Evals, Control Plane tabs |
| | **Agency app** (separate flag or app) | Portfolio · CRM | Agency Matrix, 7 CRM screens |

Sidebar: 25 → 12. Routable screens a founder can reach: 77 → about 30 tabs inside 12 places.

### B4. Screen by screen

Verdict key: **Keep**, **Merge** (into the place named), **Hide** (Admin or connect gate), **Fix** (10 Dec: the owner chose no kills; rows first marked Kill now read Fix, with a per-brand module switch).

#### Home and inbox

| Screen | Verdict | What's wrong now | 10x change |
|---|---|---|---|
| Town | Merge → Home (optional look) | 13 GETs + ~24 requests on open, re-polled every 2 min. 1.9 MB of uncompressed, no-cache JS, with 33 screens loaded up front. P0 by list position (`town.js:317`). Scripted lines (`town.js:359, 375, 550`). +₹7.8L "kept after ads" against −₹1.64L elsewhere. Crew shows a schedule that doesn't run. | The round becomes the real 5-line brief from data. Poll only the inbox and sync status. Lazy-load screens; gzip and cache static files. |
| Overall Brand | Merge → Home | Opens on Today: a partial day compared with a full day (−44%, −75%); "Profit after all ads +₹29" from 1 order. Wrong pulse links (`brand_overview.py:452, 463`). Empty GA4 and Google tiles. Opening it on Today **starts a pull**. | Default to yesterday (settled) + 7-day. Show today as "so far vs same time last week". Three money views. One connect card for missing channels. |
| Action Queue | Keep → **Inbox** | Side cards empty (no priced items). The blocking reason (tracking 69/100) is hidden. Pacing's 6 proposals live elsewhere. Same ticket re-proposed daily. "₹2L/mo on the table" in the footer, but "not priced" in the queue. | All desks post here. Top line says what blocks ("Fix tracking first → Tracking"). De-duplicate repeats and escalate ignored ones. Price every ticket or say "not priced". |
| Email Approvals & Outbox | Fix (module switch per brand) | Approval loop dead: Slack cards almost daily, zero replies. Jargon (`python -m core.act serve`, env names). | A "Sent to Slack 3×, no reply" chip on each ticket. Channel setup moves to Settings > Connections. |
| Agent Command | Fix (module switch per brand) | A second agent system: stale 6 Dec loop, Gemini roster that never runs. "Approve" never reaches Actions (`agent_os.js:183`). The GET writes files (`agent_os.py:713`). Feeds the wrong pending count to Agency Matrix and the Town. | The one true roster (real schedule and model) goes on Settings > Agent. |
| Atlas AI | Keep | Fine. Opus per message with no cache. | Answer number questions from the numbers engine with Haiku; use Opus only for planning. Ground answers on the same brief as Home. |

#### Meta

| Screen | Verdict | What's wrong now | 10x change |
|---|---|---|---|
| Meta Overview | Keep (Meta > Overview) | Daily ROAS noise (6 of 14 sparkline points are 0). "Setup · 2 red" flags paused campaigns. Goal "Scale fast" while losing. The brief contradicts itself (2.39× vs 2.59×). Two different "top lever" numbers. CTR +99% / CPC ₹0.70 with only 48% landing-page views is shown as good news (likely junk clicks). Reach summed. | Profit-first headline. 7-day rolling numbers. Flags only on ACTIVE items. A "clicks look like junk: 52% never load the page" warning. Tracking status and lifetime ads profit (−₹1.63 Cr over 38 months, now only in History) shown up top. |
| Ads Manager | Keep (Meta > Campaigns) | "Active or delivered" filter does nothing: 192 of 200 rows are paused with ₹0 spend (`manager.py:278`). List cut at 200 of 438. The two live loss-making campaigns get no recommendation (pause bar 2.11 vs break-even 5.8). Reach summed. | Fix the filter (spend > 0 in range). The recommendation bar uses break-even. Absorb Ad Library and Campaign Structure as views. Remove "+ New Draft". |
| Ad Library | Fix (module switch per brand) | No thumbnails or hook metrics at all, despite its hint. `/api/ads` sends 699 KB / 3,708 rows for a 7-day view. Clone of Ads Manager. | If a gallery is wanted: a "Creatives" view in Campaigns using Analysis thumbnails + hook rate. |
| Campaign Structure | Merge → Campaigns | Duplicates Ads Manager. | A tree toggle in Campaigns. |
| Launch Studio | Keep, cut to one flow (Meta > Next test) | 2,597 lines; three builders on one screen, plus two elsewhere. The only launch ever (1 Dec) **failed**, with no reason shown. Gemini key in URL; up to 4 model tries (~180 s); not metered; silent canned-copy fallback. | One flow: drop creatives → one AI plan → review → Meta draft. Show failures. Meter every call. Empty slots instead of canned copy. |
| Plan Next | Merge → Next test | 1.55 s, 50 KB. 18 stale studio campaigns from 30 Nov. Who/Where/What/How repeats Analysis and Playbooks. | One "next test" card feeding Launch; a brief with Copy/Download. |
| Playbooks | Merge → Next test ("Agent rules" tab) | Stale since 30 Nov (7-day promise). "Apply filters" re-fetches the Doc and re-scrapes the site. Jargon (RAG, TF-IDF). | Auto-refresh on nightly sync; plain names. |
| Pacing | Merge → Overview (one "Budget" card) | Pushes +34% spend while losing. Fake April "New Year 2027" plan (`calendar_draft.py:44` regex matches "New Year Sale (Ugadi)"). No 31 Dec plan. Its own dry-run flag. | Pace only within the profit floor. Fix the regex. Its proposals become Inbox tickets. |
| Budget Curves | Hide | Loses to the naive guess (0.73 vs 0.65 miss; 43% right direction); R² −0.06 on both live campaigns, yet it feeds "money at stake". | Show only after a step test beats the naive guess. Until then, one ticket: "Run a 20% step test on X". |
| Goals & Floors | Merge → Overview goal line + Settings | Two goal stores that disagree (`/api/goals` vs `goal.yaml`). Backtester far too complex. | One store. One card ("Revenue first · ROAS ≥ 5.8 · step ≤ 20%"). Backtester under Advanced. |
| Analysis | Keep (Meta > What works) | Totals differ from Overview (gross profit ₹5.75L vs ₹6.91L). 57% of spend untagged. | Numbers from the one engine. Auto-tag new ads after nightly (~$0.18). Absorb Plan's Who/Where/What. Sample-size badge on every finding. |
| Value Rules | Merge → Inbox (detail drawer) | "High" confidence on 9 purchases. Jargon ("shrunk true ratio", "z"). | Each rule set is a ticket; confidence follows the sample. |
| Profit CAPI | Merge → Tracking | Not close to live; 52 of 56 events lack customer data. Big screen for an unbuilt feature. | One card: "Send profit to Meta: 0/4 ready". |
| Signals & Compliance | Keep (Meta > Tracking), promote | 15 days old yet blocks scaling. Best findings buried: purchases sent twice (304 vs 153), the staging site sends live purchases, ₹30.9L over-claimed. | Refresh in the nightly. A "Tracking: 2 high problems → blocks scaling" line on Home and Overview. |
| Account History | Keep as export | Stale (4 Dec); break-even 5.70. Holds the −₹1.63 Cr lifetime fact. | Rebuild weekly; lifetime profit on Overview. |

#### Money and stock

| Screen | Verdict | What's wrong now | 10x change |
|---|---|---|---|
| Campaign Profit (POAS) | Merge → Money > Ads profit | −₹1.64L shown, +₹7.8L store view collapsed (`profit.js:494`). Yesterday shown as a disaster before Meta's sales arrive. Deep Dive ignores the picked dates (`controls.py:158`). "Live" wrong for past ranges (`api.py:527`). 8 charts for 2 campaigns. | Three views (Meta / store / likely real). "Sales still coming in" on the last 1–3 days. Table + drawer; drop 6 of 8 charts. |
| Founder P&L & Cash Flow | Keep → **Money > P&L**, for every brand | Off for pilot brand A, but the tab shows and opens empty (`hubs.js:442`). Sends the full order list (142 KB) every load. Repeats Shipping and Costs. Two break-evens on pilot brand B. | A light P&L from store orders for every brand; this becomes the money home. Load orders only on the Orders tab. |
| Unit Costs & COGS | Keep → Money > Costs | 3,290 SKUs with no titles (codes only); random sort; "No ₹ preview" everywhere. Costed at the frozen 25 Nov gold rate while profit re-costs weekly, and nothing says so. Enhancement toggles write to the cost log (`api.py:1015`). | Join titles and sales. Say "costed at gold ₹X on 25 Nov". Sort by sales. Absorb Inputs and RTO. |
| Input Costs & Hedges | Merge → Costs | Gold −8.8% and −7.0% on one screen (`input_costs.py:474`). Break-even "6.15× from 8.07" vs 5.8 everywhere else (`input_costs.py:477`). Hedging text with no hedges. | One card: "Gold −7% in 30 days → +₹2.8L GP/month, break-even now X". |
| Shipping & RTO | Merge → Costs (RTO tab) | Empty for pilot brand A though COD share is known. The third place RTO lives. | Build from store orders (payment + status); keep the COD-off pincode CSV. |
| Catalog Stock | Merge → Stock | "0 sold out" from an empty file: a false all-clear. Two connect paths. | Say "no data". One connect path. |
| Reorder Planner | Merge → Stock | **Starts a Claude read on open** when stock is over 6 h old (`founder_stock.js:73`). Tab shows for brands without founder mode. | Stock read nightly only; the button is manual. |

#### Forecast, tests, brand

| Screen | Verdict | What's wrong now | 10x change |
|---|---|---|---|
| Oracle | Keep (Forecast) | Good, honest ledger. | Absorb the Simulator. Show "how close to perfect" on every forecast. |
| Simulator | Merge → Oracle | Default vector map: 8.9 s, 862 KB, **prefetched on hover** (`lib.js:1330`). Overlaps Oracle 1:1. | Drop the vector map for founders. |
| Ad Tests | Keep (Tests) | Every test needs 1,466 days. Three CPAs. The GET writes to memory (`experiments.py:660`). | When a purchase test can't finish in 8 weeks, offer add-to-cart tests or say none can work. |
| Experiment Log | Merge → Tests | 0.97× ads called "proven winners"; IDs with no text. | A winner must clear break-even. |
| Incrementality & Lift | Merge → Tests, and feed Money | Labels two barely-overlapping methods as agreeing. The key fact is buried (Meta 3.15 is already below 5.8). | One card: "Meta 3.15 · likely real 1.8–3.8 · break-even 5.8"; this range drives "likely real" everywhere. |
| Living Brand Brain | Keep (Brand facts) | "9 files" shows 26 (two sets). Near-empty files score "strong". Product counts 21/202/500. 152 KB of images on every open. | One file set; empty means missing; images on demand. |
| Coherence Loop | Fix (module switch per brand) | Mostly false alarms (keyword matching, a 10.4× ad marked critical, an August Rakhi ad audited). The GET writes an audit. | A "does the page match this ad?" check, limited to ads that spent in the last 7 days. |
| Brand Memory | Merge → What the agent learned | Upkeep stopped 28 Nov (`worker.py:259`). 87 of 100 facts are budget snapshots. ~1 MB per open. | Late-upkeep warning; hide snapshots; paginate. |
| Performance Lessons | Merge → What the agent learned | Data ends 28 Nov. The GET runs scripts under the server lock if a file is missing (`lessons.py:73`). | Rebuild nightly; five firm lessons, each with an action. |
| Golden Evals & Versions | Hide (Admin) | Last ran on 1.0.0 while 1.5.0 is live. The badge downloads 37 KB to count drafts. | Re-run on every promotion. |

#### Creative, search, site, retention

| Screen | Verdict | What's wrong now | 10x change |
|---|---|---|---|
| Static Ads | Keep, fix | Claim filter bans "gold": 14 lines cut, six of ten ads got filler. Diwali offer in December; "Up to 15% off" unapproved. Images rendered **without the product photo**. Old image models. 151 KB asset index in the state. | Whole-phrase claim match only. Send the real product photo to an image-edit model (house image model). Empty slot instead of filler. Offers only from the live offer list. |
| Video Ads | Keep, cut to 3 steps | Skincare/gadget fallback lines. AI avatar "I tried it" = fake-testimonial risk. | Hook → script → shot list for a real creator. Avatars off by default. |
| Influencers & UGC | Fix (module switch per brand) | Full CRM, zero use, paid scrapers. | At most "analyse one creator link". |
| Google Ads (Overview, Keywords, Feed & Bidding, Ad Copy) | Hide behind a connect gate | Not connected, so 6 empty cards. GA4 setup asks for Python and DevTools. **tROAS 4.54 suggested against a real break-even of 5.8** (`google_ads_desk.py:2705`). Template keywords nobody searches. | One "Connect Google" card. When connected: one Google screen using the shared break-even, with keywords from real search terms. |
| AEO / GEO | Keep (Search > AI search) | Planner makes nonsense questions ("best inches in India"). **Sales stats leak to OpenAI/Gemini** in branded questions. The run cap of 30 measures ~10 of 29 questions. Blocking 180 s calls. | A model writes 20 real buyer questions once; the owner edits them. Strip private stats everywhere. Background job, 3 samples each. Cut to 3 cards: questions, where you're named, fix list. |
| Technical Audit | Merge → AI search (fix list) | **llms.txt says "COD not offered" (wrong) and lists units sold.** Regenerated on every GET. | A privacy and fact gate before anything is published. Built on the shared site snapshot. |
| Content Studio | Merge → AI search ("write the page that wins this question") | Same "gold" ban (`seo_desk.py:3688`). Thin programmatic pages risk. | Driven by lost questions only. |
| Page Builder & Cloner | Keep (Site > Pages) | Up to ~7 Opus/Sonnet calls in one blocking 600 s request. Weaker claim check than Creative. | Start from an ad: "make the page for this winning ad". Background job. Shared claim checker. |
| CRO & Heatmaps | Keep (Site > Conversion) | Generic plan ("test a bundle" for ₹19K–₹31L jewellery). 86 KB plan payload. | Rank changes by real funnel drop-off; absorb Speed and the per-ad Coherence check. |
| Site Speed | Merge → Conversion | Optimizer needs a local theme path. Jargon. | One PageSpeed score + top 3 fixes. |
| Retention Overview & Calendar | Keep (Retention > Calendar) | `platform_writes: true` with no key. Duplicate payloads. | Flow coverage + calendar on one view. |
| Email Studio | Merge → Flows | **Brand kit pairs the wrong product title, price, link and image** (`retention_desk.py:770-788`, fuzzy match at 0.6). Rescans assets every load. False "triple sentence" errors. | Exact product-id joins. Edit an email inside its flow step. |
| Automated Flows | Keep (Retention > Flows) | Regenerating duplicates instead of replacing. ~20 calls per 5-step flow. | Replace in place; regenerate one step at a time. |
| SMS, WhatsApp & Push | Merge → Flows | Fine; India DLT checks are excellent. | Edit inside the flow and calendar. |

#### Settings, admin, agency

| Screen | Verdict | What's wrong now | 10x change |
|---|---|---|---|
| Workspace Settings | Keep, cut 11 cards to 5 | "Sending off (dry run) whatever is chosen" (`settings.js:7`) vs Actions "publish". A third guardrail set. | **One "Live or dry run" switch, shown in the header on every screen.** |
| Always-On Runs & Digest | Merge → Settings > Agent | Its own dry-run switch. Run list mostly "SILENT" ticks. | Timers, on/off, the true roster, digest feedback. |
| Safety Rules | Keep (Settings > Rules) | Good data (34 rules, 11 fired). Lives beside two dead copies. | The only guardrail screen; delete the other two. |
| System & Connections | Split: health → Settings > Connections; rest → Admin | Guardrails tab enforced nowhere (kill floor 1.8 vs break-even 5.8). False "META_ACCESS_TOKEN not configured" keeps "1 check" lit. MCP tab shows "0 enabled" while Meta works. Claims "24/7 Cloud" while local. | Health = one card per source with "as of" and the real error. |
| Sources & Uploads | Merge → Connections | COGS 401 every night but "ok". Slack "needs sign-in" here, "ready" in Settings. | Real errors surface as Inbox tickets ("COGS sheet sign-in expired"). |
| Access Checklist | Merge → Connections | "7/7 ready" while 5 of 13 are missing. | One list, optional items marked optional. |
| Brand Intake & Setup | Merge → Connections; one add-brand flow | Next step is a terminal command (`setup.js:37`). Three ways to add a brand. | A form, not a command. |
| Brand Setup Wizard | Fix (module switch per brand) | Duplicate add-brand path. | — |
| Warehouse Data | Hide (Admin) | 105 tables, 52 stale; builder tool. | A 6-row freshness strip in Connections. |
| Activity Log | Hide (Admin), one feed | 326 KB on every open. Disagrees with Traces > History (1,558 vs 5,481). One of five feeds. | One paginated feed. |
| AI Traces & Evals | Hide (Admin) | Shows real spend ($32.77) and today's failures, but no founder sees it. | Tokens today + errors today in Home's health strip. |
| Agency Matrix | Agency app | Adds INR and USD into one ₹ total (`os_hub_routes.py:604`). Pending count from the dead loop. "30d ROAS" is MER. | Per-currency totals; pending count from `/api/actions`. |
| CRM (7 screens) | Agency app | **Seeded demo data shown as real** in pilot brand A, no banner. Hubs ignore the agency `when` gate. | Separate app or flag; demo banner. |
| People | Merge → Settings | Rarely needed. | — |
| Guide (#guide and /guide) | Keep one | Two guides plus two links per hub. | One guide. |
| Channels mix | Hide until a second channel | Meta-only brand gets a long note. | Appears when Google or another channel connects. |

### B5. Fix-first list (bugs that cost money, trust or privacy)

Ordered by harm. These go before any redesign.

| # | Fix | Where |
|---|---|---|
| 1 | Stop screens pulling (Part A4.1) | `lib.js:1672, 1936-1943, 2043`; `founder_stock.js:73`; prefetch `lib.js:1330` |
| 2 | Strip private sales stats from hero-product text before any outside call. Fact-gate llms.txt (COD is offered). | hero-product builder; `seo_desk` llms.txt |
| 3 | Claim filter: whole-phrase match, never split on commas. One shared checker for all desks. | `creative_desk.py:689`, `seo_desk.py:3688`, `ai_writer.py:334` |
| 4 | One "live or dry run" truth; delete the unenforced Guardrails tab and the Settings copy | `control_plane_routes.py`, `settings.js:338`, Agent screen |
| 5 | Kill Agent Command's separate approve path | `agent_os.js:183` |
| 6 | One break-even everywhere (Google 3.95/4.54, Inputs 6.15/8.07, History 5.70) | `google_ads_desk.py:2705`, `input_costs.py:477` |
| 7 | Reach is never summed across days or campaigns | `api.py:386, 395`, `manager.py:34` |
| 8 | Ads Manager "Active or delivered" = spend > 0 in range | `manager.py:278` |
| 9 | Retention brand kit: join on product id, not fuzzy name | `retention_desk.py:770-788` |
| 10 | Send the product photo when rendering ad images | `creative_desk.py:3019-3035` |
| 11 | Pacing respects the profit floor; fix the New Year regex | pacing engine; `calendar_draft.py:44` |
| 12 | Silent failures become Inbox tickets: COGS 401, exit 129 pulls, upkeep stopped 28 Nov, Signals 15 days old | `sources.py`, `worker.py:259`, signal pull in nightly |
| 13 | Gemini key out of the URL (header); meter every Launch call | `launch_studio.py:89` |
| 14 | Hide Founder/Reorder tabs when founder mode is off; respect the agency `when` gate in hubs | `hubs.js:442` `renderHub` |
| 15 | Demo banner on demo rows; never seed demo CRM into a real brand | `crm_*.js`, seed |
| 16 | Agency Matrix: per-currency totals | `os_hub_routes.py:604` |
| 17 | GETs never write (coherence, experiments, lift, lessons, agent_os) | the files named in B4 |

### B6. Speed and weight (same screens, less loading)

- Gzip and long-cache static files with a content hash. Load a screen's JS only when it opens; today 33 load up front (1.9 MB).
- Town/Home polls only `/api/actions` and sync status, not 13 endpoints every 2 minutes.
- Trim payloads: `/api/ads` 699 KB → page by level; `/api/log` 326 KB → 50 per page; Brand Brain images on demand (152 KB); the Static Ads asset index out of state (151 KB); Founder orders only on the Orders tab (142 KB); products and avatars cached once, not in every desk payload.
- No prefetch of heavy screens on hover.

### B7. How we'll know it worked

| Measure | Today | Target |
|---|---|---|
| Model input tokens per brand per day (data pulls) | 0.2M to 11M (pilot brand B 8 Dec: 11.2M; pilot brand A 8 Dec: 4.8M) | 0 (R0 or R1), < 150k (R2) |
| Pulls beyond the ~8 scheduled ones (screens, buttons, retries) | 14 (pilot brand A) to 42 (pilot brand B) on 8 Dec | 0 from screens; manual Refresh ≤ 4 a day |
| Screens in the sidebar | 25 | 12 |
| Places where the same metric differs for the same dates | 6+ (profit, GP, ROAS, break-even, CPA, reach) | 0, enforced by a test |
| Stale data shown without a warning | Signals, Lessons, Memory, Evals, Stock, COGS | 0 |
| Decisions made from the Inbox per week | ~0 (one on record since 1 Dec) | ≥ 5 |
| Time from opening the app to the first decision | Several screens | One screen (Home) |
| Private facts sent to outside models | Yes (GEO questions) | None, enforced by a gate |

### B8. Order of work

1. **Week 1: stop the bleeding.** Part A4 (screens never pull, backoff, quiet hours), A3 (one-call quick pull, Haiku at night), and fixes 2–10 from B5. The R0 spike (direct MCP client) runs alongside the Graph API puller that is already being built.
2. **Week 2: one truth.** Numbers engine everywhere with the cross-screen test; one break-even; one live/dry-run switch; one inbox; freshness stamps; noise-aware mode for low-volume brands.
3. **Week 3: the new map.** Home (brief), Inbox, Meta, Money; merge and fix per B4; Admin and Agency behind flags.
4. **Week 4: the rest of the map + 10x features.** Search, Site, Retention, Brand merges; "likely real" money everywhere; "next test" flow; nightly refresh for Signals, Lessons and Memory.

Each week ends with the full test suite, a browser sweep of every place on the two pilot brands (A and B), and the token meter compared with the week before.

### B9. Decisions for the owner

1. **Meta data route by default:** decided 10 Dec: MCP is the default route (R0, one sign-in, no keys); the Graph API token (R1) is opt-in. R2 stays as the fallback.
2. **The kill list:** decided 10 Dec: no kill list. The console is the mothership: every module stays and is fixed to work at its best, and modules are switched on per brand (Settings > Modules and each person's module access). See PRD 21.
3. **CRM and Agency Matrix:** move them to a separate agency app or flag?
4. **Home:** Town map as the look on top of the brief, or the brief alone with the Town as an optional view?
5. **Budget Curves:** hide until a step test beats the naive guess?
