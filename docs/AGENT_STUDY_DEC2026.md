# Agent study, 3 Dec 2026: what we checked, what changed, what is next

## Sources and method

- **Stanford CS329Z, Engineering AI Agents (Fall 2026)**: every slide deck posted up to week 11 (17 decks, lectures
  1 to 19). Each deck was read slide by slide by a subagent; the notes are in `docs/agent-study/slides_*.md`.
- **Albada, *Building Applications with AI Agents* (O'Reilly, 2025)**: all 13 chapters, read in four parts; notes in
  `docs/agent-study/book_part*.md`.
- **This repo**: a read-only map of every agent, desk, prompt, tool, memory store and trigger, with file:line
  references, in `docs/agent-study/repo_map.md`.

Each practice from the sources was checked against the code, not against the docs. A practice counts as "yes" only
when code enforces it and a test covers it.

## What we found

D2C OS is a deterministic analytics and rules engine with Claude calls added in four shapes:
1. One deep media-buyer run (a fixed pipeline with two subagents), started by hand.
2. A read-only "ask" agent.
3. Many single-shot `claude -p` writers (copy, brand check, copilot, briefs).
4. Headless one-tool sessions for Meta connector reads and writes.

The rules, validators, hash-chained ledger and owner approvals were already strong. The weak side was the agent
itself. It never woke unless a clock or the owner woke it, it forgot between runs, and a crash in the middle of a
Meta write could repeat that write.

## Scorecard

| Practice (source) | Before | Now |
| --- | --- | --- |
| Deterministic checks around the model; maths in code (L4, L9; book ch. 1, 5) | yes | yes |
| Human approval before money, sends, publishing (L13; book ch. 12) | yes | yes |
| Append-only, tamper-evident decision log (L13; book ch. 12) | yes | yes |
| Triggers from events, not only a clock (L19) | no | **yes**: watchers every 15 min raise signals |
| Proactive looks with a structured, checked result (L19; book ch. 3) | no | **yes**: observer JSON, schema checks, fallback |
| Interrupt only when the value beats the cost; batch the rest (L19; book ch. 3) | no | **yes**: gate + quiet hours + cap + evening digest |
| Learning from owner feedback (book ch. 3, 13) | partly (autonomy dial) | **yes**: useful / not useful feeds the gate |
| Episodic and procedural memory across runs (L7; book ch. 6, 7) | partly (notes, episodes) | **yes**: progress files, follow-up timers, job memory in every daily, weekly and history run |
| Durable execution: dedupe, retries, recovery (L5; book ch. 8) | partly (inbox dedupe) | **yes**: 3 capped retries, heartbeat, wake catch-up, missed daily run |
| Exactly-once side effects (L5, L13) | no | **yes**: intent note, read-back after a crash, no second write per ticket |
| Outside text is data, never instructions (L12; book ch. 12) | partly (some prompts) | **yes**: labelled `<data>` blocks that planted tags cannot close |
| Structured outputs with a schema, checked in code (L4; book ch. 4) | partly | **yes** for the AI writer and observer; prose elsewhere |
| Tool results sized for the context (L6; book ch. 4) | no | **yes**: 200-row cap, cut notices, head and tail of script output |
| Runs while the laptop is on, not only on a manual start (L19; book ch. 8) | partly (old repo task) | **yes**: one task per brand at log-on and every 15 min (needs the owner's OK to register) |
| Judge calibrated against the owner's own grades (L10, L11; book ch. 9) | no | no: roadmap |
| pass^k reliability on the eval set (L10) | partly (meta bench) | no for the other desks: roadmap |
| Prompt optimisation from labelled failures (L11, GEPA) | no | no: roadmap |
| Shared memory across desks (L7; book ch. 7) | no | no: roadmap |
| Skill library grown from wins (L8; book ch. 7) | no | no: roadmap |

## What shipped

**Branch `claude/agents-always-on`** (always-on agent, see `docs/ALWAYS_ON.md`):
- Watchers: data stale, spend jump, ROAS drop, orders drop, a campaign spending with no sale, and "conversions not
  landed yet" (so a half-loaded day is never called a crash).
- The observer: a read-only Claude look twice a day and after an urgent signal. It returns checked JSON, keeps a
  progress file per open task, and sets one follow-up timer per task (capped).
- The gate: P(useful) x money vs (1 - P) x cost of a ping, quiet hours, a daily cap, an urgent override, and an
  evening digest. The owner's "useful / not useful" ratings set P.
- Durability: a heartbeat, a "while you were away" catch-up after 6+ hours off, a late daily run if one was missed,
  and failed runs retried 3 times before the owner is told once.
- The install script: a Windows task at log-on and every 15 minutes, on battery, catching up after sleep, never two at
  once.
- The console's "On its own" card, with CLI `feedback` and `digest`.

**Branch `claude/agents-act-memory`** (safer actions, job memory):
- Exactly-once Meta writes: an intent note, a read-back instead of a blind retry, and no second executed row.
- Tool hygiene: row caps, cut notices, and every tool listed in the prompt.
- Untrusted text in `<data>` blocks across the agent, the ask agent and the writers.
- Job memory for daily, weekly and history runs, within a budget, recorded in the run.
- A JSON schema for every AI-writer reply, with one repair call.

**Tested on real data:** a copy of Gehna and Peach Bucket. One real observer look took 63 seconds. It found that both
everyday campaigns ran below break-even before the sale and that Foundation was over budget. It set its own follow-up
for 9 Dec, and nothing was changed in Meta.

## Roadmap (not built yet, in order of value)

1. **Judge vs owner calibration.** The owner grades 30 outputs; we measure the judge's agreement with those grades and
   tune its rubric until it agrees on at least 80%.
2. **pass^k on every desk.** Eval sets for the retention, SEO and landing desks, each case run 3 times, reported as
   pass^3, not as an average.
3. **Learning from owner edits.** When the owner rewrites a draft, store the diff as a lesson, so the writer stops
   repeating the same error.
4. **Prompt optimiser.** Labelled failures plus a GEPA-style reflect-and-rewrite loop on desk prompts, held-out set as
   the gate.
5. **Shared memory across desks.** One fact store (offer, stock, sale dates, banned claims) read by every desk.
6. **A skill library grown from wins.** A look or brief the owner rated useful becomes a reusable procedure.
7. **Approvals tied to the exact change.** The approval stores a hash of the payload; execution refuses a changed
   payload.
8. **A nightly ledger check.** Verify the hash chain every night and alert on a break.
9. **One stop button.** A single switch that pauses every timer, the outbox and all writes for a brand.
