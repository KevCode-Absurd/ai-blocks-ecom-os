# How the agents work

Checked against the code on 10 Dec 2026. Paths are from the repo root, and a brand's own files are under
`clients/<brand>/`. Where something is promised in a PRD but not built, this guide says so.

## The short version

- **Nothing changes in Meta, the store or anyone's inbox without a yes.** A yes can come from the Board, an email
  reply or Slack. The only exception is the Board's **Auto** level, and even that still goes through the autonomy dial,
  hard ceilings and the safety validators.
- **Most agents are rules, not AI.** The media buyer's tickets, the watchers, the Oracle and the new performance
  analyst are all plain arithmetic on the warehouse. AI writes the words (the brief, decision memos, Atlas answers),
  sorts rejections, checks ads against pages (Coherence) and runs investigations.
- **AI runs on your Claude plan.** It goes through `claude -p` with API keys removed (`core/models.py` `_claude_plan`,
  L438-483). Each task's model comes from `clients/<brand>/models.yaml` or the defaults in `core/models.py` `TASKS`:

| Task | Default model |
|---|---|
| owner_comms (the brief, decision memos) | Sonnet |
| copilot (Atlas) | Opus |
| questions | Opus |
| creative briefs | Opus |
| brand_check | Sonnet |
| sorting a rejection | Haiku |

## Where everything lives (per brand)

| What | Where | Holds |
|---|---|---|
| The data | `warehouse.duckdb` | Meta and store tables, plus `decision_ledger`: every proposed, validated, approved, rejected, executed and outcome row, hash-chained so it can't be quietly edited |
| The always-on agent's state | `alwayson.db` (SQLite) | events, timers, runs, outbox, digest, feedback, kv (on/off), heartbeat |
| Long-term memory | `memory/` | `memory.db` (facts, episodes, search), `facts.md` (you can edit it; it is read back), `episodes.md`, `instructions.md`, `progress/`, `reported.md` |
| What each agent learned from you | `memory/agents/<agent>.md` | "Rules" (general) and "Cases" (one-off), from Board rejections |
| The Board | `outputs/board/board.json`, `events.jsonl` | every card and every move, comment and result |
| Media buyer tickets | `outputs/act/tickets.json`, `daily_run.json` | the day's proposed Meta changes and how each was routed |
| Morning briefs | `outputs/alwayson/brief/<day>.html/.txt` | every brief that went out |
| Comms log | `outputs/comms/log.jsonl` | every item sent, its score, and every decision with its reason |
| Oracle | `outputs/oracle/oracle.duckdb`, `outputs/oracle/early_signals/` | forecasts, scores, model versions, early-signals results |
| Settings | `tuning.yaml`, `connections.yaml`, `notifications.yaml`, `models.yaml`, `outputs/act/mode.json` | dry run, autonomy, schedules, channels, models |

The agent's own instructions (its "skills") are the pack: `agents/d2c-meta-media-buyer/`. That folder holds
`agent.yaml`, `rules.md`, `jobs.yaml`, `always_on.yaml`, `skills/*/SKILL.md` with their scripts, `validators.py`,
`tuning.yaml` (defaults) and `sim_rules.yaml`. The pack never names a brand: brand facts live only in `clients/<brand>/`.

## How it runs: the always-on loop

**The trigger.** Windows Task Scheduler runs "AIBlocks D2C OS always-on <brand>" at log-on and every 15 minutes. It
calls `python -m core.alwayson tick` through a hidden script (`clients/<brand>/install_always_on.ps1`).

**On and off.**
- Each brand has one switch: `python -m core.alwayson on|off <brand>`. It is stored as kv `agent_on` in
  `alwayson.db`; when it is off, a tick does nothing.
- The first pilot brand was switched on 28 Nov.

**Each tick** (`core/alwayson/__main__.py` L115-135):
1. Fires timers that are due.
2. Runs up to 50 queued jobs.
3. Sends the outbox.
4. Writes `outputs/alwayson/last_tick.json`.

If the laptop was asleep, it catches up: a missed timer still runs if it is less than 12 hours late, and the daily
run is forced if it is 26 hours late.

**The timers each brand has today:**

| Timer | When | What it does |
|---|---|---|
| daily_run | 00:45 (the first pilot brand), 00:50 (the second pilot brand) | nightly pull, the media buyer's rules and tickets, then the Board's "propose" |
| morning_brief | 09:00 | the brief (below) |
| approvals_watch | every 5 min | any new yes in the ledger: makes the change (deploy), then the Board tick |
| email_replies | every 10 min | reads your replies to the brief (YES 1, NO 2 because ...) |
| weekly_review | Mon 08:00 | creative labels, slices, regressions, kill or scale, audiences |
| memory_reflect | 00:35 (the second pilot brand only) | tidies memory: fills outcomes, merges duplicates, promotes patterns |

**Finding: some default timers are missing on both brands.** The pack's defaults
(`agents/d2c-meta-media-buyer/always_on.yaml`) also list these, but neither brand has them:
- **watch**, every 15 minutes: the rule watchers. Without it, they only run when something queues them.
- **quick_refresh**, every 30 minutes: today's numbers. This is a Meta pull, so it costs plan tokens.
- **observe**, at 10:30 and 17:30: an AI look at the day.
- **digest**, at 19:30: an evening note. It stays quiet while the morning brief is on.

Both brands were set up before these were added, and setup only adds timers once.

## The agents, one by one

### 1. Media buyer (the daily run): rules, no AI

- **Code:** `core/act/refresh.py` (L68-255), the pack's skill scripts (`build_tickets.py`, bid ladder, placements,
  structure, early read, shipping, reconcile), `core/act/autonomy.py`, `core/act/deploy.py`.
- **Context:** the warehouse (Meta at account, campaign, ad set and ad level by day, breakdowns, store orders, costs),
  `tuning.yaml`, break-even ROAS from your margin, and the Playbook Cards.
- **What it does:** it makes tickets (pause, reduce, scale, exclude placements or locations, refresh creative, launch a
  test, and so on).
  - Each ticket goes through the validators (`validators.py`), which can BLOCK it.
  - Then the autonomy dial routes it: ask_owner (needs your yes), view_only (you do it in Ads Manager), write_now or
    draft_only.
  - New brands start view only, with every action set to "ask".
- **Acting, exactly once:** `deploy.execute` (L369-417) checks for an approval first.
  - In dry run it only writes `outputs/act/dry_run/<ticket>.json`.
  - An `executed_at` guard stops a second run.
  - Live, it goes through the Meta connector or the API and reads the change back to verify it.
  - The first pilot brand's `act.dry_run` is false (live, each change only on your click).
- **Known mismatch:** the Board's "Meta change" text reads Ads Manager mode from `outputs/act/mode.json`, but the
  deployer reads `act.dry_run` from tuning. The two can disagree.
- **Learning:** `core/learn/rejections.py` sorts your rejection reasons (too early, sale, stock, and so on) into
  draft rule changes, replays each in the simulator, and saves them to `outputs/learn/drafts.json`. Only your own
  decision writes them into `tuning.yaml`.

### 2. Watchers and the interrupt gate: rules, no AI

- **Watchers** (`core/alwayson/watchers.py`) look at the last 15 days against the 14-day median. They flag:
  - data_stale
  - spend_jump (1.5x)
  - roas_drop and orders_drop (to 0.6x)
  - spend_no_sales
  - conversions_pending

  Each signal fires at most once a day per thing (`signal:<type>:<entity>:<day>`).
- **Gate** (`core/alwayson/gate.py`) decides whether a signal is worth interrupting you now. It learns from your
  "useful / not useful" ratings in the `feedback` table, and it is capped at 3 interrupts a day and kept out of quiet
  hours. Anything not sent now waits in the digest for the morning brief.
- **Observer** (`core/alwayson/observer.py`) is an AI run, capped at 10 a day. It is used for urgent signals (when the
  observer is on) and for the observe timers. It can write progress notes, up to 5 follow-up timers and suggestions
  only. The first pilot brand's "did 9 Dec purchases get filled in" follow-up on 12 Dec came from here.

### 3. The communications agent and the morning brief

- **Code:** `core/alwayson/comms.py` (collect, score, write, check, read replies), `core/alwayson/brief.py` (layout),
  and `core/alwayson/brief_insights.py` (the performance analyst, new on 10 Dec).
- **What it collects:**
  - the media buyer's tickets that wait for you
  - the analyst's changes
  - other desks' `outputs/<desk>/owner_queue.json`. No desk writes this file yet, so it is always empty.
  - the digest (what the watchers noticed)
  - notes held for the brief

  Anything you already decided is dropped (it checks the ledger), and the same notice from two days is shown once.
- **Scoring:** 0.35 x money (sales or cost) + 0.15 x brand + 0.25 x urgency + 0.25 x confidence, giving P0 to P4.
- **Writing:**
  1. One Sonnet call writes every item and a 2-3 sentence opening.
  2. Code checks that every number in the words is in that item's facts.
  3. A second read flags anything unclear or overstated, and flagged items are rewritten once.
  4. If an item is still flagged, it falls back to the plain rules text. If the opening is flagged, a plain opening
     built from the numbers is used.

  Numbers in the tables never pass through a model.
- **The brief, from 10 Dec:**
  1. Opening.
  2. Yesterday, against the 7-day average.
  3. The last 7 days against the 7 days before.
  4. Day by day.
  5. Campaigns: spend, share, ROAS, the week before, yesterday.
  6. The top 5-10 actions, numbered, each with the numbers, what to do, what it should do, how sure, and how to approve.
  7. Also worth knowing.
  8. Data sources.

  "Today so far" is gone.
- **The performance analyst** (rules, on the 7 days to yesterday, only for things still running yesterday):

| Finding | Rule | Suggested action |
|---|---|---|
| Losing ad set | at least 5% of spend, ROAS under 0.8x break-even | cut its budget |
| Ad not pulling its weight | at least 30% of its ad set's spend, under break-even, while a sibling ad beats it | pause the ad |
| Placement draining money | at least 5% of spend, under half of break-even | exclude it |
| Winner | at least 1.25x break-even with 5+ purchases, and above break-even yesterday | add budget |
| Fading campaign | ROAS down 30%+ at a similar spend | refresh creative; it says when a sale ended in between |

  It never repeats a change the media buyer already has a ticket for, and each of its changes also becomes a Board
  card.
- **Your replies:** a rules parser reads them first. The model is used only when you give a reason. A decision goes to
  the ledger (`core/act/approvals.record`, which refuses to decide twice) and from there to the Board. The reason is
  saved in `outputs/comms/log.jsonl`.

### 4. The Board and the orchestrator

- **Code:** `core/orchestrator/board.py`, `board_exec.py`, `feedback.py`, `explain.py`.
- **Cards** move Proposed → Approved → Executing → Done, or go to Rejected. Every agent posts through `post_card`.
  - The same `dedupe_key` updates a waiting card instead of adding a new one (the last 10 versions are kept).
  - Approving a card whose checks failed is blocked.
  - A rejection needs a one-line reason.
  - Meta tickets are decided in the ledger first, so the ledger stays the one truth.
- **What approval does, by kind:**

| Kind | On approval |
|---|---|
| Meta change | the deployer makes it at its next 5-minute check, under the validators and dry run |
| Stock hide/show | runs through the catalog stock tool |
| Creative brief | becomes a job for Creative Studio |
| Everything else, including the new analyst cards ("Meta idea") | handed to the owning desk's list (`outputs/board/handoffs/<desk>.jsonl`) and stays in Executing until someone marks it Done. A hand-over never claims the work was done. |

  **The analyst's changes are not made in Meta automatically yet.** The brief says so on every one.
- **Levels:**
  - Manual: only people move cards.
  - Assist (the default): the orchestrator approves only what the autonomy dial already allows.
  - Auto: the orchestrator approves what passes the validators and limits; launches, placements and locations still
    ask.
- **When it runs:**
  - The Board tick runs every 5 minutes. It mirrors tickets and the ledger, finishes executing cards and sorts
    rejections. It pulls no data.
  - "Propose" runs after the nightly run, or when you press "Ask agents for ideas". It asks every source and writes up
    to 12 decision memos with one Sonnet call.
- **Decision memos** (`core/orchestrator/explain.py`): headline, summary, why, the numbers, steps, pros and cons,
  confidence out of 10 with the reason, outcomes, what happens if nothing is done, what it touches, and the undo.
  A rules draft comes first, then AI rewrites it, and any number not in the facts keeps the rules version. They are
  cached in `outputs/comms/explained.json`.

### 5. How your input becomes memory

| You do this | It goes here | Who reads it back |
|---|---|---|
| Reject a Board card with a reason | Haiku sorts it as "specific" or "general" (keywords if AI is off). General: a rule in `memory/agents/<agent>.md`. Specific: a case there, plus a fact in `memory.db` / `facts.md`. | Shown on that agent's next card as "what you taught this agent". **No agent reads it before deciding what to propose (gap).** |
| Reject a Meta ticket (Board, email or Slack) | the ledger, then `core/learn/rejections.py` draft rule changes | You accept or decline each draft; only then does `tuning.yaml` change |
| Comment on a card | `outputs/board/inbox/<agent>.jsonl` | **Nothing reads it yet (gap).** PRD 21 says the agent may revise the card. |
| Send a note or question to the agent | `h_note` saves it as an owner fact in memory | questions, investigations, the observer and the Deep Agents runtime |
| Rate a ping useful or not | `feedback` table | the interrupt gate (P(useful)) |
| Edit `memory/facts.md` | read back into `memory.db` | the same as owner facts |
| Dismiss a Coherence flag with a reason | stored and logged | **The checker never reads it (gap).** |
| Setup interview answers | `clients/<brand>/` brand files and tuning | every agent that reads brand files |

**Memory rules** (`core/memory/agent_memory.py`):
- Your facts are active at once. Facts an agent infers wait as candidates.
- A new fact can add, replace or retire an old one.
- A pattern seen 3+ times, at least 50% of the time, and 10 points better than the base rate becomes a candidate rule.

**What an agent sees before it thinks** (`working_memory`, about 6,000 characters), in this order:
1. instructions and index
2. facts true today
3. 6 similar past episodes
4. 4 Playbook Cards

The Board, the brief writer and Atlas do **not** use this memory yet. Only questions, investigations, the observer and
the Deep Agents runtime do.

### 6. Coherence (ad against landing page): AI

- **Code:** `core/engine/coherence.py`.
- **How it checks:** one Sonnet call per new ad and page pair. It is reused while the ad and page content stay the
  same. Every flag must quote the ad and the page word for word.
- **When it runs:** after each sync, for new creatives, or when you press "Check now". The one-time baseline ran on
  10 Dec and checked 878 of 1,010.
- **What it posts:** one card per problem for ads running now, plus one "Past ads" summary card.

### 7. Oracle and Early signals: statistics, no AI

- **Code:** `core/oracle/`, with its own store at `outputs/oracle/oracle.duckdb`.
- **Forecasts:** a layered forecast plus a small learned model on its errors.
  - `daily()` scores matured forecasts and writes today's.
  - It retrains on Mondays, and keeps a new version only if it beats the old one on held-back weeks.
  - It switches between the two models once 60+ live pairs are scored and one is better by a point.
- **Early signals** (`core/oracle/early_signals.py`, new on 10 Dec): which first-days numbers predict an ad's later
  ROAS or profit, by format. It is read only and cached.
- The Oracle feeds screens and reports. No agent acts on it by itself.

### 8. Atlas (chat): AI

- **Code:** `core/console/copilot.py`.
- **Each message:** one Opus call, with the brand, the safety mode, live numbers and the last 12 turns. Threads are
  kept in `outputs/console/copilot_threads.json`.
- **Actions:** anything it does becomes a scheduled action or a ticket, which still needs approval.
- It does not use the long-term memory.
- **"Ask"** (`core/runtime/ask.py`) is the deeper read-only version. It uses the Claude Agent SDK and can read packs,
  the brand brain, Playbook Cards and SQL, but cannot write or browse.

### 9. Desks that post cards today

| Desk | When it posts | AI? |
|---|---|---|
| Meta Ads (tickets) | every Board tick and propose | no |
| Performance analyst (new) | each morning brief | no |
| Catalog stock hide/show | propose | no |
| Launch blueprints (Plan Next) | propose; launches always ask | no |
| Creative brief | when you press "Make a brief from this" | no |
| Influencer outreach | when you run discovery (top 3 by fit) | no |
| Coherence fixes | after a check | yes (Sonnet) |

Retention sends, SEO fixes and landing-page fixes have no card source yet (planned in PRD 21, not built).

## End to end

1. **Pull.** The nightly sync and the quick sync bring Meta and store data into the warehouse, and new creatives go to
   Coherence.
2. **Notice.** The watchers turn unusual moves into one event a day. The gate pings you now or holds it for the brief.
3. **Propose.** The nightly run makes tickets: validators first, then the autonomy dial, and each is logged in the
   ledger. Board "propose" turns tickets and other desks' ideas into cards with decision memos.
4. **Tell you.** The 09:00 brief carries yesterday, the last 7 days, campaigns and the top actions. The analyst's
   changes go on the Board too.
5. **You decide.** On the Board, by email reply or on Slack. The ledger records it.
6. **Act.** Within 5 minutes the deployer makes the approved Meta change, exactly once, with a read-back.
7. **Learn.**
   - Rejections become agent rules and cases, and tuning drafts you approve.
   - Outcomes score the Oracle and the card weights.
   - Your ratings tune the gate.
   - The memory reflect job tidies facts.

## Gaps worth fixing next

1. Neither brand has the watch, quick refresh or observe timers, so the watchers don't run on their own.
2. Agents don't read what you taught them before they propose. They only show it on the next card. Card comments and
   Coherence dismissal reasons aren't read at all.
3. The analyst's Board cards are hand-overs: approving one does not change Meta yet. The next step is to turn them into
   real media-buyer tickets so a yes runs through the deployer.
4. No watcher catches "every campaign paused / spend stopped". The second pilot brand has had no spend since 6 Dec, and only
   the brief's opening said so.
5. The Board's dry-run label and the deployer's dry-run setting come from two different files.
6. `brief.py` used to say "no AI". It now says the model writes the words and code checks the numbers.
