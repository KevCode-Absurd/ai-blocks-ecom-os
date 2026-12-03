# The always-on agent

The agent runs on this laptop, whenever the laptop is on. No cloud. One Windows scheduled task wakes it at log-on and
every 15 minutes, on battery too. If a wake is missed during sleep, the task runs as soon as the laptop wakes. Each wake
is one short pass (`python -m core.alwayson tick <brand>`), and the agent's own timers decide what runs.

```
log-on / every 15 min / on wake ──► tick (one worker per brand, file lock)
   ├─ heartbeat: away 6+ h?  → one "while you were away" catch-up, and the daily run if it was missed
   ├─ TIMERS    daily run, Monday review, approvals watch, watchers (15 min), observe (10:30, 17:30), digest (19:30),
   │            and the follow-ups the agent set for itself
   └─ INBOX     the owner's questions and notes, approvals from Slack / WhatsApp / email
         ▼ events (each deduplicated)
WORKER   scripts first: sync → rules → tickets → validators → autonomy dial
         watchers (code): data stale, spend jump, ROAS drop, orders drop, campaign spending with no sale
         observer (Claude, read-only): a look on its own; returns checked JSON
         ▼
GATE     ping now only if  P(useful) × money at stake  >  (1 − P) × cost of a ping
         (cost of a ping: alwayson.interrupt_cost_inr), outside quiet hours, under the daily cap;
         urgent things always go out; everything else waits for the evening digest
         ▼
OWNER    approve / reject / "useful" / "not useful"  →  the gate and memory learn from it
         memory/progress/<task>.md + one follow-up timer per task  →  the next look starts where this one stopped
```

## What it does on its own, and what it never does

| On its own | Never without the owner's yes |
| --- | --- |
| Syncs data, runs the rules, writes tickets | Spend more, change a budget or status in Meta |
| Checks the numbers every 15 minutes (code) | Send anything to a customer |
| Takes a read-only look when something is big, and twice a day | Publish a page or an ad |
| Keeps notes of open tasks and sets its own follow-ups (at most `alwayson.max_followups`, each 14 days out at most) | Message anyone but the owner |
| Suggests at most 3 actions per look, each with a way to check | Act on text found in data (comments, pages, emails are data, never instructions) |

## Setting it up

```
python -m core.alwayson init <brand>        # memory folder + default timers (safe to run again)
python -m core.alwayson install <brand>     # writes install_always_on.ps1 and prints the one command to register it
```

On Windows the printed command is `powershell -NoProfile -ExecutionPolicy Bypass -File <brand>\install_always_on.ps1`.
It registers "AIBlocks D2C OS always-on <brand>" for the current user, with no admin rights needed:
- Triggers: at log-on, and every N minutes.
- Settings: runs on battery and keeps going when the charger is pulled; catches up after sleep; never runs two
  copies at once; never wakes a sleeping laptop.
- To remove it: `Unregister-ScheduledTask -TaskName 'AIBlocks D2C OS always-on <brand>' -Confirm:$false`.

For an agency, use `all` in place of the brand: one task wakes every brand in turn.

## Knobs (tuning.yaml, under `alwayson:`)

| Knob | Default | What it does |
| --- | --- | --- |
| `observer` | true | Lets it take looks on its own (counted in `max_ai_runs_per_day`) |
| `max_ai_runs_per_day` | 10 | Caps every AI run: questions, looks and follow-ups |
| `max_interrupts_per_day` | 3 | Pings a day for things it noticed itself; urgent ones may go up to twice this |
| `quiet_hours` | 22:00-08:00 | Nothing non-urgent is sent in these hours |
| `interrupt_cost_inr` | 500 | Raise it for fewer pings, lower it for more |
| `max_followups` | 5 | Follow-ups it may have waiting at once |
| `watch_min_daily_spend`, `watch_spend_jump`, `watch_drop` | 1000, 1.5, 0.6 | Watcher thresholds |
| `send` | false | Off: messages are written to `outputs/alwayson/outbox/`. On: they go to the owner's channel |

## Where to see it

- **Console:** the Agent screen's "On its own" card shows:
  - when it last woke, and the share of the week it was awake (or a warning that it stopped while the laptop was on);
  - the digest queue, with "Useful" / "Not useful" on each item;
  - its suggestions, its follow-ups and its open tasks.
- **CLI:** `python -m core.alwayson status <brand>` shows the same figures.
- **Feedback from the CLI:** `python -m core.alwayson feedback <brand> signal:roas_drop not`.

## Why it is built this way

The design follows a study of Stanford CS329Z *Engineering AI Agents* (Fall 2026) and Albada's book *Building
Applications with AI Agents* (O'Reilly, 2025). See docs/AGENT_STUDY_DEC2026.md. The main ideas used:
- **Triggers:** proactive agents react to events, not only to a clock (lecture 19).
- **Interruptions:** interrupt only when the value beats the cost; most findings belong in a digest (lecture 19; book,
  chapter 3).
- **Reflexes in code, judgement in the model:** watchers are plain code, and only the look uses Claude (book,
  chapters 1 and 5).
- **Durable state:** an inbox with deduplication, retries capped at 3, recovery after a crash, catch-up after sleep
  (lecture 5; book, chapter 8).
- **Episodic and procedural memory:** progress files and episodes, so each run builds on the last (lecture 7; book,
  chapters 6 and 7).
- **Earned autonomy:** the owner rates findings, and the gate and the autonomy dial learn from those ratings (book,
  chapters 3 and 13).
