# PRD 21: Agent Board, Ad Analytics, and the mothership pass

Date: 10 Dec 2026. Repo: ai-blocks-ecom-os. Follows PRD 20 (lean pulls, 10x screens) and replaces its kill list.

## Why

The owner's direction (10 Dec):

- The console is a mothership. Keep every module, make each one work at its best, and scope modules per brand or agency later. Nothing gets deleted because one brand doesn't use it.
- Every screen does one job. There is one way to do each thing. No two screens overlap.
- Everything the agents do lands on one Kanban board. Cards move from proposal to done, either by the orchestrator (when automation allows) or by the owner dragging them. A drag is the trigger for the orchestrator.
- Rejections teach the agents. The orchestrator decides whether a rejection is specific to this case or a general rule, and writes it to the right memory file.
- Screens never pull paid data when opened. Pulls happen nightly or on a Refresh button.
- No made-up data anywhere.

## Measured starting point (see PRD 20 for detail)

- Agent Command's Approve only wrote `outputs/agents_os/daily_loop.json`. It never reached the real queue (`outputs/act/tickets.json` + `decision_ledger`). One pilot brand's 4 and the other's 5 proposals sat in "waiting".
- Ad Library promised previews, hook/hold metrics and tags, but showed a copy of the Ads Manager tree. 699 KB per 7-day load.
- Influencers invented creators when no scraper key was set.
- Coherence word-matched: 21 open flags, 0 resolved, the 10.36x best ad flagged critical.
- Email/Slack approval cards were sent with zero replies back, because the links point to this laptop.
- `lib.js` pulled from Meta on screen visits (maybeRefreshPage, range change, boot) whenever the snapshot was over 5 minutes old.

## What we build

### 1. Agent Board (Kanban) and the orchestrator loop

**One board per brand.** It replaces the Action Queue list and Agent Command's private approve buttons. Both old routes (`#actions`, `#agent-os`) open the board.

Columns: **Proposed → Approved → Executing → Done**, plus **Rejected** (collapsed by default). Each card carries:

- the agent that proposed it;
- kind (Meta action, creative brief, coherence fix, influencer outreach, retention send, SEO fix, stock hide, and so on);
- why, the money at stake, confidence, safety checks;
- links to the screen and entity it touches;
- a history of moves, comments and results.

**Automation level** (per brand, shown on the board):

- **Manual:** only a person moves cards. A drag to Approved triggers the orchestrator.
- **Assist** (default): the orchestrator approves cards that the autonomy dial already allows ("auto" action types within their limits). Everything else waits for a person.
- **Auto:** the orchestrator approves every card that passes the safety validators and the autonomy limits. Launches, placements and locations still always ask (`DEFAULT_LIMITS` max_per_day 0). Hard ceilings still apply.

**The orchestrator watches the board.** On every move it acts:

- **Approved:** route the card to its executor. Meta tickets go through `api.decide` and then the existing deployer, so there is still one decision ledger. Other kinds go to their desk's executor (creative brief → Creative Studio job; coherence fix → task for the owning desk; outreach → CRM deal). The card moves to Executing, then Done with the result, or back to Approved with an error.
- **Rejected:** a reason is required. The orchestrator classifies it:
  - **Specific** (only this case): the note goes to the brand's memory (`clients/<brand>/memory/facts.md` or that agent's brand notes) tied to the entity.
  - **General** (a rule): the note goes to the agent's `memory.md` (`clients/<brand>/memory/agents/<agent>.md`), where the agent reads it before its next proposal. A repeated override becomes an interview question (existing behaviour).

  The classification uses Claude on the owner's plan (`claude -p`, Haiku), with a keyword fallback when no model is reachable. It is logged on the card.
- **Comment:** the comment is passed to the proposing agent as feedback. The agent may revise the card, which becomes a new version on the same card.

**All agents post proposals to the board** through one function: `core.orchestrator.board.post_card(...)`. The sources wired in this PRD:

- daily Meta run tickets;
- Agent OS specialists;
- Plan Next;
- Coherence;
- Influencers (outreach);
- Catalog stock (hide/show);
- Retention (sends);
- SEO / LP fixes, where a desk already produces a fix list.

Cards are de-duplicated by `dedupe_key`.

**Board API contract** (all builders code against this):

```python
# core/orchestrator/board.py
STAGES = ("proposed", "approved", "executing", "done", "rejected")
LEVELS = ("manual", "assist", "auto")
post_card(root, *, agent: str, kind: str, title: str, why: str = "", module: str = "",
          payload: dict | None = None, money_at_stake: float | None = None, confidence: str | None = None,
          dedupe_key: str | None = None, links: list[dict] | None = None, ticket_id: str | None = None) -> dict
move_card(root, card_id: str, to: str, *, by: str, note: str = "") -> dict   # fires orchestrator.on_move
comment(root, card_id: str, *, by: str, text: str) -> dict
list_cards(root, stage: str | None = None) -> list[dict]
get_level(root) -> str ; set_level(root, level: str, by: str) -> dict
register_executor(kind: str, fn)   # fn(root, card) -> {"ok": bool, "result": str, "links": [...]}
```

- Storage: `clients/<brand>/outputs/board/board.json` holds the cards. `events.jsonl` holds the append-only history.
- Meta tickets keep `decision_ledger` as the source of truth for approved/rejected. The board mirrors it.
- Routes:
  - `GET desk/board`;
  - `POST desk/board/move`, `desk/board/comment`, `desk/board/level`, `desk/board/tick`, `desk/board/propose`.

  `desk/board/propose` asks every agent for fresh ideas, as a button and nightly.

### 2. Ad Analytics (was Ad Library)

One place a media buyer learns what works. Its parts:

- **Creatives gallery:**
  - One tile per creative: thumbnail, format, creative type tags (gifting, founder ad, UGC, product demo, offer, festive…), spend, ROAS against break-even, profit, hook rate (3-second views ÷ impressions), hold rate (ThruPlays or 15-second views ÷ 3-second views), CTR, CPM, frequency and a fatigue flag.
  - Sort and filter by any of these.
  - Only creatives that spent in the chosen dates are shown.
- **Hover** shows the script, transcript or primary text, the headline, and every ad and campaign that uses the creative.
- **Click** opens a drawer with:
  - the daily trend and this creative's breakdowns (age, gender, placement);
  - a link to preview the ad (Meta `preview_shareable_link` or Ads Manager deep link);
  - a link to the brand's Meta Ad Library page;
  - "Make a brief from this", which posts a card to the board.
- **Combine view:** pick any two dimensions from age, gender, placement/platform, region, audience type, creative format, creative type tag, hook style, offer and product. You get a heat grid of spend, ROAS, profit and orders, with low-spend cells dimmed. Combinations Meta can't provide (for example age × placement) are greyed out, and hovering says why.
- **Breakdowns** (the old Analysis screen) live here as a tab. They don't live anywhere else.
- **Data contract:**
  - The nightly pull fetches only yesterday's and today's numbers. Everything older is already in the warehouse.
  - Thumbnails, scripts and tags are fetched only for creative ids the warehouse has never seen.
  - The pull is one model call on the MCP route ($0 on the API route). Code does all the joins and maths. Screens read the database only.

### 3. Influencers & UGC: real data only

- **Never invent creators.** With no scraper connected, the screen says so and offers "Connect a scraper" and "Analyse one link".
- **Scraper choices:**
  - Firecrawl is the default. It uses `FIRECRAWL_API_KEY` from the brand or workspace `.env` (already present). The free tier is 1,000 credits a month.
  - Apify (`APIFY_API_KEY`).
  - An MCP connector (Firecrawl or Apify MCP through `claude -p`).
- **Discovery:** search, then scrape real profile pages. Store the source URL and fetch time with each creator. Show credits used per run, with a per-run cap.
- **Keys** never go in a URL query string.
- **CRM** (deals, contracts) is unchanged. Outreach ideas post to the board.

### 4. Coherence: a one-time baseline, then new ads only

- A meaning check by a model (Claude on the plan, or Gemini with its key) instead of word matching.
- It runs once over every ad that has spent, then only when a new ad or creative appears (sync detects a new creative id), plus a Check now button. It never runs nightly or when the screen opens.
- **Price and offer:** compare the ad with its own landing product page, not a collection page.
- House-style rules (em dashes and so on) are not flags.
- Real mismatches post to the board as fix cards.

### 5. Approvals by email (reply loop that works)

- **The approval email** lists numbered cards. The owner replies in plain words ("yes 1 3, no 2 because …").
- **Replies:**
  - The always-on worker reads replies from the agent mailbox over IMAP, using the existing `AGENT_EMAIL` / `AGENT_EMAIL_APP_PASSWORD`.
  - It accepts replies only from listed approvers.
  - It parses them (existing `parse_comms_reply`, with a rules fallback) and moves the board cards. A short confirmation goes back.
  - No public URL is needed.
- **Signed links** still work when `APPROVAL_PUBLIC_URL` is set (for example a Cloudflare tunnel). Slack buttons work when the Slack app has interactivity.
- **The Approval channels screen** shows channel setup, the outbox, and per-card chips like "sent by email 2×, answered".
- **Sending** stays under the owner's existing go-live switch.

### 6. People and module permissions (mothership scoping)

- **Per brand:** `clients/<brand>/modules.yaml` switches modules on or off. All are on by default.
- **Per person:** a list of modules they can open. The owner always has everything.
- **Contract:**
  - `GET desk/modules` returns `{catalog:[{id,label,hub}], brand_enabled:{id:bool}, allowed:[ids for this user]}`.
  - `POST desk/modules/brand` and `POST desk/modules/person`.
- **Enforcement:** the navigation hides what's off. The server answers 403 for routes of modules a person can't open.
- **People screen:** add a person, pick a role, and tick their modules.

### 7. One way to do each thing (navigation, mutually exclusive and collectively exhaustive)

Navigation moves only. Every module stays reachable, with old `#hash` links redirected.

| Place | Tabs |
|---|---|
| **Board** | Board · Agents (roster, models, schedules, always-on) · Approval channels |
| **Meta Ads** | Overview · Ads Manager · Ad Analytics (Creatives, Combine, Breakdowns) · Launch & Playbooks · Budget & Pacing · Signals & CAPI · Account History |
| **Google Ads** | kept as its own place |
| **Creative Studio** | Static · Video · Influencers & UGC · Google Ad Copy |
| **SEO & AEO** · **Landing Pages & CRO** · **Retention** | as now |
| **Profit & Costs** | Campaign Profit · Founder P&L · Unit Costs · Input Costs · Shipping & RTO · Stock & Reorder |
| **Brand Brain** | Brand files · Coherence · Memory & Lessons · Evals |
| **Experiments** | as now |
| **Agency** | Brand Portfolio · CRM |
| **Settings** | Workspace · Brand setup (the one add-brand flow) · People & permissions · Modules · System & Connections · Sources · Data, Rules, Log & Traces |

Rules:

- **Proposals live only on the Board.** Plan Next and other desks post cards. They have no approve buttons of their own.
- **Brand Setup Wizard** becomes the one add-brand flow. "+ Add a new brand" and Brand Intake both open it. It asks the real cost questions (COGS sheet, gold rate, prepaid discount, break-even). It does not start the agent loop by itself.
- **No "not yet proven" labels.** Explanations go in hover text and the guide.
- **No pulls when a screen opens.** Each screen gets a Refresh button. Reorder Planner, Coherence, Technical Audit, Agent Command and Overall Brand stop pulling when opened.
- **No made-up data.** Town lines come only from real events. Template creators are gone.

### 8. Town app

The Town home shows the board:

- Agents walk to the board when they post a card.
- The owner's house shows cards waiting for a yes.
- Clicking a building opens that agent's cards.
- Every line comes from a real board event (no scripted lines).

The desktop app is rebuilt and reinstalled after the merge.

## Tickets

| # | Ticket | Owner (builder) | Files (exclusive) |
|---|---|---|---|
| T1 | Board store + API + orchestrator on_move + executors + rejection→memory classifier | A | `core/orchestrator/board.py`, `core/orchestrator/board_exec.py`, `core/orchestrator/feedback.py`, `core/console/board_routes.py`, `core/orchestrator/agent_os.py`, `core/test/test_board*.py` |
| T2 | Board screen (drag and drop, level switch, card drawer, Propose button) | A | `core/console/ui/screens/board.js`, `board.css`, `actions.js` (retire to board), `agent_os.js` |
| T3 | Mirror Meta tickets + Plan Next + stock into the board; worker tick | A | `core/act/approvals.py` (hook only), `core/console/plan_next.py`, `core/alwayson/worker.py` |
| T4 | Ad Analytics backend: creatives, combine, breakdowns, preview links | B | `core/console/ad_analytics_routes.py`, `core/engine/ad_analytics.py`, `core/test/test_ad_analytics.py` |
| T5 | Ad Analytics screen (gallery, hover, drawer, combine grid, breakdown tab) | B | `screens/ads.js`, `ads.css`, `analysis.js`, `analysis.css` |
| T6 | Delta-only creative pull: new creative ids only; numbers yesterday + today | B | `core/alwayson/autosync.py`, `core/connect/meta_mcp.py`, `core/connect/meta_api_runner.py` (creative bits) |
| T7 | Scraper layer (Firecrawl default, Apify, MCP); influencers real-only | C | `core/connect/scrapers.py`, `core/engine/creative_desk.py` (influencer parts), `creative_influencers.js/.css`, `core/test/test_scrapers.py` |
| T8 | Coherence v2: model check, baseline once, new ads only, cards to board | C | `core/engine/coherence.py`, `core/console/coherence_routes.py`, `coherence.js/.css`, `core/test/test_coherence*.py` |
| T9 | Email reply loop (IMAP), signed links via public URL, per-card sent/answered chips | D | `core/act/notify.py`, `core/act/inbox.py` (new), `core/console/approvals_screen.py`, `approvals.js/.css`, `core/test/test_email_replies.py` |
| T10 | Modules per brand + per-person module permissions, enforcement | D | `core/console/modules_routes.py` (new), `core/console/access.py`, `people.js/.css`, `settings.js` |
| T11 | Navigation pass: one way per job, redirects, Board place, no labels, module filtering | E | `core/console/ui/hubs.js`, `hubs.css`, `tour_steps.js`, `core/console/guide.md` |
| T12 | No pulls when a screen opens: lib.js, reorder, overall brand, technical audit | E | `core/console/ui/lib.js`, `founder_stock.js`, `brand_overview.js`, `seo_audit.js`, `os_hubs.js`, `core/console/os_hub_routes.py` |
| T13 | One add-brand flow (wizard with real cost questions, no loop start) | E | `os_hubs.js`, `setup.js`, `core/console/os_hub_routes.py` |
| T14 | Town reads the board; real events only; walk-to-board | F | `core/console/ui_town/*` |
| T15 | Full test suite, Town app rebuild, push to main | lead | — |

Shared registries: the lead adds new route modules to `desk_routes.MODULES` before the build starts. No builder edits another builder's files. Builders do not commit; the lead commits and pushes.

## What each module needs to work fully

| Module | Needs |
|---|---|
| Board + orchestrator | Nothing new. Claude on the plan for rejection classification (keyword fallback without it). |
| Ad Analytics | Nightly creative fields: thumbnail, video 3-second views, ThruPlays, preview link. The MCP route provides them. Gemini or Claude for tags and scripts of new creatives only. |
| Influencers | Firecrawl key (present, free 1,000 credits a month) or Apify key, or a scraper MCP. |
| Coherence | Claude on the plan or a Gemini key, plus landing pages reachable (Firecrawl or plain fetch). |
| Email approvals | `AGENT_EMAIL` + app password (present for both brands) with IMAP turned on in the mailbox, and listed approvers. A public URL is optional, for one-click links. |
| People permissions | Nothing new. |
| Google Ads | A Google Ads connection (developer token + OAuth) to show numbers. The screen stays visible with a connect panel. |
