# PRD: the Meta ads desk (the media buyer's desk)

Written 29 Nov 2026; built. This is the spec of the Meta Ads area of AI Blocks D2C OS (the Meta Ads group in the
sidebar). Code comments cite its section numbers, so keep them stable. The other areas are specified in `docs/prds/`;
how they fit together is `docs/SPEC.md`.

## 1. The problem

A D2C media buyer opens Meta Ads Manager to answer four questions, and Ads Manager answers none of them quickly:

1. **Am I making money today?** Revenue, ad spend, gross profit, profit after ads, orders.
2. **What are my live campaigns doing, and what should I do to each one right now?**
3. **What is working inside them?** Placements, ages, genders, regions, audiences, structure, formats, angles, copy.
4. **What should I launch or test next, and what do I need from the creative team and the client?**

Our console has most of the data and rules for this, spread over 30+ screens. It shows too much, explains in
paragraphs, lists 11 campaigns when 3 are live, can't apply a plan in one click, and loads 60+ files on every
visit. This PRD turns it into one desk a media buyer can run the account from, without being a data scientist.

## 2. Who it is for

- **The media buyer** (agency or in-house) running one or more D2C brands on Meta. Knows the vocabulary (CBO,
  ABO, broad, LAL, BOF), wants decisions, hates clutter and slow screens.
- **The brand owner**, who reads the headline numbers and the client brief, and approves big changes.
- **The creative team**, who receives the creative brief.

## 3. The goal the product optimises

The buyer sets the account goal, and every ranking, lever and recommendation follows it:

| Priority | Options | Default |
|---|---|---|
| First | Gross profit after ads · Revenue · ROAS · New customers | Gross profit after ads |
| Second, third | The remaining three, in order | Revenue, then ROAS |
| Guard rails | Floors that must hold while chasing the first goal (min ROAS, max loss a day, max budget step) | From the brand's rules |

"Scale fast" means: chase revenue as the first goal, and hold the floors. "Protect profit" means: gross profit
first. One strategy line on the Overview says which mode is on and links to change it.

Only sales campaigns (OUTCOME_SALES, catalogue sales) count toward the goal. Traffic, awareness and engagement
campaigns are set aside in one row: "2 campaigns don't aim at sales. Why are they running?" The buyer can
record the reason, and they then stay quiet.

## 4. Principles

1. **Numbers come from code; words can come from AI.** Every number, ranking, lever and confidence is
   computed deterministically from the warehouse and the rules. AI (Claude Sonnet, on the owner's plan) only
   turns those facts into plain sentences, and must not add a number the facts don't hold.
2. **One picture, one line, one button.** Each block leads with a chart or a number, one takeaway sentence
   built from the data, and the action. Help is a one-line tip, with "Learn more" to the reference guide.
3. **Only what needs attention.** Show the top 3 things per section, with the rest behind "Show all".
4. **Nothing changes in Meta without the buyer's click.** Levers are proposals. Applying them is one click,
   read back from Meta afterwards, and logged. Autonomy per lever type comes later, and is off by default.
5. **Fast.** The first screen in under 1 s on the public link, and any screen switch in under 300 ms.
6. **Generic.** Nothing brand-specific in the code. Brand facts live in `clients/<brand>/`.

## 5. The screens

The nav shrinks to the buyer's day. Everything else moves under "More".

```
Overview   Analysis   Plan next   Experiments   Launch   │  More ▾ (Profit, Costs, Data, Rules, Agent, Settings…)
```

### 5.1 Overview (the first screen)

```
┌ Goal: Gross profit after ads · Floors: ROAS ≥ 1.6, loss ≤ ₹5k/day                      [Change] ┐
│ Revenue   Ad spend   Gross profit   Profit after ads   Orders   ROAS        [Edit tiles]         │
│ ₹2.1L ▲   ₹78k ▼     ₹1.2L ▲        ₹42k ▲             164 ▲    2.7                              │
├ Live campaigns (3)                                                                               │
│ ● New Foundation Ads · CBO ₹15.5k/day   Spend ₹42k   POAS 1.4   Trend ▁▃▅   Doing: holding budget │
│   Next: raise budget 20% (+₹6k GP/wk)   [Analyse] [Apply]                                        │
│ ● Catalogue · Broad combo ...                                                                    │
│ ● New Video Ads · Scale test ... no spend for 4 days → check delivery                            │
├ On but not delivering (1): Rakhi Sale - Broad, last spend 24 Aug   [Pause it] [Ignore]            │
└ Not sales campaigns (0)                                                                          ┘
```

- **Tiles:** Revenue, Ad spend, Gross profit, Profit after ads, Orders, ROAS by default. The buyer picks
  which tiles show and their order. Saved per person.
- **Live campaign** = Meta status ACTIVE, at least one active ad set and ad, and spend in the last 7 days.
  Status is re-read from Meta on each daily pull, and when the buyer clicks Refresh (three read-only calls,
  written to `outputs/console/live_status.json`). Found 29 Nov: the old Overview called 11 campaigns live,
  because it counted zero-spend rows on the last day. The structure snapshot was also from 18 Nov, so it
  missed a campaign launched on 27 Nov and still listed one that had since been paused. Meta's own answer
  that day: 3 delivering, plus 1 switched on with ₹0 spend.
- **Each live campaign row:** structure (CBO/ABO and budget), spend, the goal metric, a 14-day trend,
  "what we're doing" (the agent's current stance), the top lever with its ₹ effect, and two buttons:
  - **Analyse** opens a short brief inline: 3 to 5 plain lines (what works, what doesn't, what to do), from
    the deterministic analysis. "Explain with AI" rewrites it as prose (Sonnet, cached per campaign per data day).
  - **Full analysis** opens the Analysis screen for that campaign.
- **On but not delivering:** campaigns that are ON but haven't spent in 7 days. One click to pause.

### 5.2 Analysis (per campaign, or the whole account)

The sections, in order of money at stake. Each is a card with one chart, one takeaway, the top 3 findings,
"Detail" (the full table) and "Explain with AI".

| Section | Data | Takeaway example |
|---|---|---|
| Placements | campaign/ad × placement | "Reels earns 2.1× ROAS on 38% of spend; Audience Network 0.6× on 9%" |
| Age and gender | age × gender | "Women 25-34 bring 52% of purchases at ₹410 CPA vs ₹690 account" |
| Regions and devices | region, device | |
| Audiences | ad set audiences (broad, interest, LAL, retargeting, past buyers) × funnel stage | "Broad beats interest stacks by 31% on cost per purchase across 26 ad sets" |
| Structure | CBO vs ABO, ad sets per campaign, ads per ad set, learning phase | "CBO campaigns hold ROAS 0.4 higher when scaled past ₹10k/day" |
| Budget and pacing | spend steps vs result after the step | "Raises above 20% reset learning 4 of 6 times" |
| Creatives | ad × elements (format, angle, hook, talent, shot type, length, offer) | "Model shots beat product-only shots: 2.4× vs 1.6× ROAS" |
| Copy | primary text and headline features (length, offer, emoji, price, language) | |
| Sale vs non-sale | every section, split by sale days from the sales calendar | "During sales, catalogue ads lead; outside sales, video leads" |

Every finding carries: the metric for the goal, its share of spend, how much data it rests on, and a
confidence label (Strong, Likely, Early) from a fixed rule (spend and purchase counts, gap size). Findings
under the "Early" bar are hidden by default.

**Creative analysis gating.** Creative findings need elements tagged on each ad. Tagging uses Gemini
(vision on images and video frames). Without `GEMINI_API_KEY`, the Creatives card shows what it can from
Meta's own fields (format, length, CTA, copy) and one line: "Add a Gemini key to tag angles, hooks and shots."

### 5.3 Levers (the action plan for a campaign)

From the Analysis screen, or Apply on the Overview. 5 to 10 levers per campaign, each one row:

```
[✓] Raise budget            ₹15,500 → [₹18,600]/day      +₹6.1k GP/wk   Strong   Rule: scale 20% when POAS ≥ 1.3 for 3 days
[✓] Pause ad                "Diwali model 3"              +₹2.0k GP/wk   Likely   ₹9k spent, 0.4× ROAS, 14 days
[ ] Exclude placement       Audience Network              +₹1.1k GP/wk   Likely
[✓] Restart ad              "Foundation UGC 2"            +₹0.8k GP/wk   Early
...
                                         [Reject all] [Apply 3 selected]
```

- Levers come from the existing rules (kill/scale, 20% step, fatigue, placement and audience findings).
  Each has a default value the buyer can edit before applying (budget amount, which ads).
- Kinds in v2: budget up or down, pause or restart a campaign, ad set or ad, and exclude a placement (as a
  draft change). Each kind runs through the existing `controls.py` path (one Meta connector call each,
  read back afterwards).
- Rejecting asks for an optional reason, which goes to memory so the same lever isn't re-proposed blindly.
- Apply shows one confirm sheet listing every change, then runs them in order and shows each result.

### 5.4 Plan next

A visual board of "what to launch next", built from the whole account's history, split by sale and
non-sale periods:

- **Who:** best audiences, ages, genders and regions, each with a bar and its ₹ effect.
- **Where:** placements to include or exclude.
- **What:** formats, angles, hooks, shot types, talent, lengths and offers that won, and what is missing
  (formats never tested).
- **How:** structure (CBO or ABO), launch budget, scale step, and test size, from the account's own budget history.

Two outputs, each with one click to copy or download:
- **Creative brief:** for the design team. Formats, angles, hooks, scripts, shot list, specs per placement,
  and counts.
- **Client brief:** "What we see / What we'll do / What we need from you" (assets, offers, stock, approvals).

Both briefs are drafted from the deterministic facts, and AI writes the prose.

### 5.5 Experiments

- **Suggested tests:** from gaps in the data (an angle never tried, a placement with no clean read). Each
  states a hypothesis, the metric, the size and length the account can afford, and a "Create draft" button.
- **Running and finished tests:** status and readout against the plan.
- **The ledger:** every test and every applied lever, with its result 7 days later, is written to memory
  (`decision_ledger`, lessons). Analysis and levers read it, so "we tried this and it failed" shows up next
  time.

### 5.6 Launch

A fast campaign builder that starts from the brand's defaults (`launch_defaults.yaml`) and the Plan next
board:

1. **Campaign:** objective, CBO or ABO, budget (suggested), name built from the naming convention.
2. **Ad sets:** audience presets (broad, LAL, retargeting), age, gender, placements (suggested), exclusions.
3. **Ads:** pick existing creatives or upload new ones, plus primary text and headline, with a preview per
   placement (Meta's ad preview).
4. **Review:** one screen with everything, and "Create in Meta as a draft". Nothing goes live until the buyer
   turns it on.

### 5.7 Reference guide

One long page at `/guide`, with one anchored section per metric, card, lever and rule. Every tooltip in the
console is one line plus "Learn more", which opens the guide at its anchor. The guide is generated from
one source file (`core/console/guide.md`) so it stays current with the code.

## 6. Speed

Measured 29 Nov on the live server:
- HTTP/1.0 with `Connection: close`, so no keep-alive.
- No compression.
- 33 CSS and 35 JS files load separately on every visit.
- Fonts come from Google's CDN.
- `/api/manager` takes 0.5 s and `/api/today` 0.2 to 0.7 s.

The plan, in order of gain per hour of work:

1. **One bundle.** At startup, the server concatenates the CSS into one file and the JS into one file
   (same order as index.html), gzips them, names them by content hash, and serves them with a one-year
   immutable cache. index.html points at the bundles. This turns 68 requests into 2.
2. **HTTP/1.1 keep-alive and gzip** for JSON and HTML.
3. **API cache.** Responses are cached in memory, keyed by endpoint, the query, and the warehouse's last
   load id. A new pull clears the cache. Repeat visits and screen switches become instant.
4. **Inter self-hosted** (one woff2), so there is no third-party round trip.
5. **Prefetch.** Overview data loads with the shell, and Analysis data starts loading on hover.

**Rust?** We checked. The time goes to round trips, uncompressed files and repeated warehouse queries, not to
Python itself. DuckDB already runs the heavy queries in native code. A Rust rewrite would cost weeks, split
the codebase in two, and save almost nothing that the five steps above don't. Revisit only if a single query
stays over 200 ms after caching.

**Token use.** AI runs only when the buyer clicks "Explain with AI" or asks for a brief. It runs on Sonnet,
with a compact facts payload (about 2 to 4k tokens) and no tools, and the result is cached per campaign per
data day.

## 7. Success measures

- On the Overview, a buyer can say what to do to each live campaign within 30 seconds of opening it.
- The Overview lists exactly the live sales campaigns (3 for the pilot brand on 29 Nov).
- Applying a plan of 3 levers takes 2 clicks.
- The first screen loads in under 1 s on the public link, and screen switches in under 300 ms.
- Every tooltip is one line, and every one links to a guide anchor.

## 8. Out of scope for v2

- Autonomous apply (levers stay one click).
- Generating the creatives themselves (that is the creative tool, next).
- Non-Meta channels on these screens.
- The desktop app (Phase 10).

## 9. Tickets

| # | Ticket | Files it owns | Depends on |
|---|---|---|---|
| T1 | Live campaign definition and the Overview rebuild (tiles, live rows, not-delivering, non-sales) | `core/console/desk.py`, `ui/screens/overview.*` | none |
| T2 | Insights engine: deterministic findings per section, confidence rule, sale/non-sale split, goal-aware ranking | `core/console/insights.py`, tests | none |
| T3 | Analysis screen: section cards, detail tables, inline brief | `ui/screens/analysis.*` | T2 |
| T4 | AI explain: Sonnet via `claude -p` on the owner's plan, facts-only prompt, cache. Gemini tagging gate for creatives | `core/console/explain.py` | T2 |
| T5 | Levers: generate 5-10 per campaign from rules and findings, edit, accept/reject, apply through controls.py | `core/console/levers.py`, `ui/screens/levers.*` | T2 |
| T6 | Plan next board, creative brief and client brief | `core/console/plan_next.py`, `ui/screens/plan.*` | T2, T4 |
| T7 | Experiments: suggested tests, the ledger, memory read-back | `core/console/experiments.py`, `ui/screens/experiments.*` | T2 |
| T8 | Launch builder: defaults, steps, placement preview, create paused | `core/console/launch.py`, `ui/screens/launch.*` | T6 |
| T9 | Reference guide and tooltip links | `core/console/guide.md`, `/guide` route, `K.tip` link | none |
| T10 | Speed: bundles, keep-alive, gzip, API cache, self-hosted font, prefetch | `serve.py`, `index.html` | none |
| T11 | Goal setting: first, second and third priority and floors, used by T1, T2, T5 | `core/console/goal_prefs.py` | none |
| T12 | Wiring, nav, end-to-end tests, UI checks, speed check before and after | `serve.py` routes, `lib.js` nav | all |
