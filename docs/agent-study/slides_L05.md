# CS329Z Lecture 5: Frameworks & Orchestration (notes for AI Blocks D2C OS)

Source: lecture05.pdf, 132 slides (all read; slides that are only a code screenshot or figure were rendered and viewed).
Repo paths below are relative to `ai-blocks-ecom-os/`.

## 1. Slide-by-slide digest

### Opening (S1-8)
- **S1-8** Title, admin, PyTorch poll; backprop by hand vs `loss.backward()`: frameworks hide plumbing you must still understand. Objectives and agenda.

### What "engineering" agents means (S9-18)
- **S10-13** Three pillars: Data (rollouts, demos, feedback), System (model, workflow, agent), Eval + metric (pass rate, judge, cost/latency). Engineering means all three; you cannot improve a system without data and a metric.
- **S14** Agency spectrum: Model (one call: provider APIs, LiteLLM), Workflow (code owns control flow: DSPy, LangGraph), Agent (model owns it: SWE-agent, OpenHands).
- **S15-16** A second axis sits above the spectrum: reliability (Temporal) and observability (Langfuse, MLflow). Lecture parts 1/2/3 map onto workflow, agent, reliability+observability.
- **S17-18** These tools are widely used (stars, job ads); recap.

### Workflow frameworks: DSPy (S19-51)
- **S20-22** DSPy: Signatures (inputs/outputs), Modules (how to fulfil them, with normal code), Optimizers (tune prompts/weights to a metric).
- **S24-28** String signatures drift in format ("positive", "Negative", "negative"); typed, described, nullable fields fix it.
- **S29-34** Modules: swap the inference strategy without changing the contract; compose two small typed LLM calls with plain Python branching (stop when no event) into one calendar-writing module.
- **S35-36** Optimizers bring back the three pillars: data + metric + program.
- **S37-39** Data: 50 emails with gold labels, seeded 30/20 split. Metric: score 1 only if date, start and duration all match; it also returns textual feedback on what was wrong (GEPA uses the feedback). Free-text fields are deliberately not graded.
- **S40-44** Big model scores 100%; a small model scores 55% before, 100% after GEPA with ~100 metric calls; the only thing changed is the instruction text. Lesson: a good metric plus feedback can make a cheap model match an expensive one.
- **S45-48** One-line agents: ReAct with calendar tools; RLM slices a huge inbox held as a variable.
- **S49-51** ReAct and RLM diagrams; DSPy summary.

### Workflow frameworks: LangGraph (S52-77)
- **S53-58** Shared State, Start/End, Nodes (read state, return what changed), Edges (some conditional). An agent is a two-node LLM/Tools loop over message state.
- **S60-65** Demo: Pydantic structured output, TypedDict state, one node, compile, invoke.
- **S66-77** A plain Python `route()` sends non-event emails to END; `create_agent` builds the tool loop. Recap: you choose where the model decides; improvement needs data and evals.

### Open-source harnesses (S78-89)
- **S80-81** Harness = planning, memory, LLM, tools, actions in a loop; each trades success, cost, latency and user control differently.
- **S82** mini-SWE-agent: bash only, append-only history, each command a fresh subprocess. Simple, reproducible.
- **S83** OpenHands: every step is an event written as its own JSON file; the prompt is rebuilt from events each step; a persistent tmux shell; a stuck detector stops the run after 4 identical action/result repeats.
- **S84** Pi: four tools, tiny prompt, no permissions, branchable tree history, no sub-agents.
- **S85** OpenClaw: wakes itself every 30 minutes (heartbeat turn, replies NO_REPLY to stay quiet), one long-lived gateway process owns all channels, identity from Markdown files (AGENTS/SOUL/IDENTITY/USER/MEMORY.md), a 3 AM job distils the day's notes into MEMORY.md.
- **S86** Terminal-Bench 2: same model, different harness, large swings in success and cost (e.g. Haiku 31% to 48%). The harness matters.
- **S87-88** Meta-Harness: an agent reads a folder of all past harness code, traces and scores, proposes a new harness, evaluates it, stores everything, repeats; beats hand-built harnesses. Lesson: keep all past runs on disk so the next run can learn from them.

### Orchestration and telemetry (S90-122) — durable execution
- **S92-93** METR: the task length models can finish keeps doubling; long runs need reliable infrastructure and logs.
- **S94-98** Temporal model: Activities are units that can fail (LLM calls, I/O); Workflows link them and must be deterministic; Workers run both; a Server keeps task queues and the execution history in storage. The history, not the worker's memory, is the truth.
- **S100-101** Activities: the DSPy extract, emoji pick and calendar write each become a `@activity.defn`.
- **S102** Workflow: calls each activity through `execute_activity` with a start-to-close timeout (1 min) and a RetryPolicy (1 s initial interval, 5 attempts). The workflow itself does no LLM calls or I/O because Temporal replays it from the record.
- **S103-106** A worker registers both on a task queue. Run with a workflow id (`calendar-1`); every step is recorded and visible on a timeline in the local UI. A workflow id names one durable execution.
- **S107-111** Retries: an activity that raises "503" twice succeeds on attempt 3; the server retries it per policy, the workflow code never sees the failure; the timeline shows the retries.
- **S112-114** Server-based timing: a ReminderWorkflow runs a child calendar workflow, then `workflow.sleep(seconds)`; a workflow can sleep for months in one line. The demo cancels the worker mid-sleep; status stays RUNNING with no worker alive.
- **S115-117** A new worker comes back; the timer fires; the LLM steps are not re-run (results come from history); the calendar has one Lab meeting, not two. This is the core durability property: replay without repeating side effects.
- **S118-121** MLflow, LangSmith, Langfuse: per-call traces, latency percentiles, cost per model, feedback/eval scores.
- **S122** Recap: orchestration keeps agents reliable, observability makes them debuggable; evals, monitoring and durable execution separate engineering from building.

### Best practices (S123-132)
- **S124** Keep it simple: not every task needs an agent; choose tools with care; with enough data, optimise end to end.
- **S125** Make failures observable and recoverable: trace calls, state changes and errors; set timeouts, retry limits and budgets; monitor state; hand errors back to the agent so it tries another way.
- **S126** Shepherd: a meta-agent watches an agent's trace, can intercept, revert and fork it; gains on several benchmarks.
- **S127-128** Ground design choices in evals; pick metrics (accuracy, cost, latency); test typical tasks, edge cases and failures. Build your own domain eval rather than climbing public coding benchmarks.
- **S129** Limits: abstractions hide details (know what is under the hood, "show me the prompt"); failures in compound systems are hard to place, so read traces; frameworks add dependencies.
- **S130-132** Recap: build-run-evaluate-improve cycle; start simple; design for failure; use evidence.

## 2. Best practices and design rules (testable)

1. **Typed I/O contracts for every model call**, with an explicit "none found" value. Test: output that does not parse never reaches downstream code.
2. **Control flow in code, judgment in the model.** Test: a run's path can be listed from code alone.
3. **Split work into activities that can fail and a deterministic coordinator.** All I/O and model calls live in activities; the coordinator only sequences them. Test: replaying the coordinator from its journal makes zero network or model calls.
4. **Journal every activity result; replay instead of redo.** After a crash, finished steps are read from storage. Test: kill the process mid-run, restart, and count model calls and external writes: completed steps show zero repeats.
5. **Every side effect is idempotent under a stable key.** Test: running the same approved change twice leaves Meta in the same state and the ledger with one `executed` row.
6. **Retry policy per activity**: start-to-close timeout, backoff, max attempts, non-retryable error types. Test: a fake 503 twice then success yields one success and two logged retries; a fifth failure yields a visible dead item.
7. **Durable timers and long sleeps.** Test: stop the worker past a follow-up's due time, restart: exactly one event.
8. **Heartbeat and liveness**: a scheduled wake-up, silent when there is nothing to say (NO_REPLY); someone notices when the heartbeat stops. Test: the console shows "agent not running" when the last tick is older than two intervals.
9. **Stuck detection and budgets**: cap model calls, dollars and wall time; stop after N identical action/result pairs. Test: an injected repeating tool loop ends at the cap with a named reason.
10. **Trace everything as it happens**: model calls, tool calls, state changes, errors, cost, latency. Test: a hard kill still leaves a partial trace marked interrupted.
11. **Keep all past runs as data** (code version, trace, score) for later runs to learn from.
12. **Domain evals drive changes**: gold set, strict metric with feedback text, train/test split, before/after scores.

## 3. Gap check against D2C OS

| # | Practice | Verdict | Evidence |
|---|---|---|---|
| 1 | Durable queue and state outside the process | **Yes** | `core/alwayson/store.py:3-14,24-48`: SQLite WAL with events, timers, runs, outbox, waits, kv. Events dedupe on `UNIQUE(source, external_id)` (`store.py:75-82`). |
| 2 | Resume after a crash | **Partly** | `store.recover()` puts claimed events back to pending at every tick/serve start (`store.py:85-87`, `__main__.py:289-291`, `:156`). A replayed run reuses its row so its reply keeps the same outbox key (`store.py:131-138`). But the whole handler reruns from the top: the daily run is one long function with ~15 phases (`core/act/refresh.py:82-254`) and no per-phase journal, so a crash in the route phase redoes sync, rules and routing. The LangGraph checkpoint is only on the paid `deepagents` engine with a fresh `thread_id` per run, so it never resumes (`core/runtime/run.py:168-175`); the default subscription engine has none (`run.py:138-158`). |
| 3 | Idempotent side effects | **Partly** | Outbox: idempotency key per run (`outbox.py:22-28`), same text not resent within a week. Timers: occurrence-keyed event ids (`timers.py:6-8,108`). Approvals watcher skips tickets already `executed` (`worker.py:114-126`). Gap: `deploy.execute()` calls `executor.run(plan)` and only then writes `executed` (`core/act/deploy.py:322-353`); it never checks `executed_record()` (`deploy.py:377`) first and writes no "executing" intent. A crash between the Meta write and the ledger write, then `recover()`, re-runs `core.act deploy` via `h_approval` (`worker.py:139-156`, `core/act/__main__.py:109-113`): a second live write is possible once the token route is on. |
| 4 | Retry policy with backoff | **Partly** | Outbox has real backoff then dead-letter (`outbox.py:19,82-92`). The plan's rate limit and the daily AI cap defer the event (`worker.py:201-202,236-237,305-308`). Some HTTP connectors retry 429/5xx (`core/connect/ad_channels.py:185-190`). But any other handler exception marks the events `failed` immediately with no retry (`worker.py:309-317`), and a failed sync inside the daily run is just recorded and the run continues on stale data (`refresh.py:93-98`) until tomorrow. |
| 5 | Poison events, attempt caps, timeouts | **Partly** | `attempts` only rises on defer (`store.py:126`); `recover()` has no cap, so an event that kills the process each time loops forever. Subprocess timeouts exist (3 h for jobs, 10 min for deploy: `worker.py:90,146`), not per phase. |
| 6 | Single worker, durable timers, catch-up | **Yes** | OS file lock per brand (`__main__.py:36-53`); timers with time zones, 12 h catch-up for missed occurrences when the laptop was off (`timers.py:6-8,91-114`); `serve` sleeps until the next timer (`__main__.py:194-200`). |
| 7 | Heartbeat liveness visible to owner | **Partly** | Each tick writes `last_tick.json` (`__main__.py:96-114`) and the console shows it (`core/console/controls.py:826-835`), but nothing flags a stale heartbeat (Task Scheduler stopped, laptop asleep) or lists what was skipped. |
| 8 | Tracing model/tool calls, cost, errors | **Yes, but not crash-safe** | `core/trace.py:1-23` meters every model/tool/memory call with tokens, usd, ok and error, with redaction; budget gates at day/run (`trace.py:579`, used at `worker.py:208`). But the trace is held in memory and written only in `save()` at the end (`trace.py:208-229`, `:259-281`): a hard kill loses the trace of exactly the run you need to debug. |
| 9 | Traces fed back to the agent | **Yes** | `observe.trace_context()` (`core/observe.py:256`) puts recent failures, slow steps and cost into the question prompt (`worker.py:217-219`). |
| 10 | Separate data / system / evals | **Yes** | Data in DuckDB warehouse; system in `core/act`, `core/runtime`, `core/alwayson`; evals in `core/eval/` with deterministic run checks on every trace (`core/eval/run_checks.py:1-15`) and a release gate of tests + saved cases + run checks (`core/eval/release_gate.py:1-12`). |
| 11 | Stuck detection / loop caps | **Partly** | `max_turns` / model-call limits exist (`runtime/run.py:143,173-175`); no repeat detector (no matches for repeat/stuck logic in `core/runtime/`). |
| 12 | Typed I/O contracts | **Partly** | Tickets pass validators before routing (`refresh.py:126,176-179`); numbers come from scripts. The ask path returns free text (`worker.py:239`). |

## 4. Top 5 improvements (small, local, stdlib + SQLite)

**1. Step journal for multi-step runs (Temporal-style replay without Temporal).**
Component: new `core/alwayson/journal.py` + a `steps` table in `alwayson.db` (run_id, step, attempt, status, input_hash, output_json or output_path, started, ended, error). Behaviour: `with journal.step(con, run_id, "sync") as s:` returns the stored output if that step already finished for this run, else runs it and records it. Wrap the phases of `refresh._run` (sync, rules, ladder, early_read, shipping, route, learning, write) and `h_job`. A recovered event reuses its run row (already true, `store.py:131-138`), so it skips finished phases. Why: survives laptop sleep/restart mid-run without redoing sync, model calls or owner cards; that is slide 115's "one Lab meeting, not two". Size: ~150 lines + tests, 1-2 days.

**2. Intent-then-commit for every external write.**
Component: `core/act/deploy.py execute()` and the outbox sender. Behaviour: before `executor.run`, (a) return early if `executed_record(con, ticket_id)` exists; (b) append an `executing` ledger event with an idempotency key (ticket_id + op + hash of `after`); (c) on startup, any `executing` without `executed` is reconciled by reading Meta's live state and recording the result, never by re-sending. Same pattern for card sends in `notify.send` (key by ticket_id + day). Why: a doubled budget change is the costliest failure. Size: ~60 lines + 3 tests, half a day. Do this before turning the token route on.

**3. Per-kind retry policy, poison cap and timeouts in the worker.**
Component: `core/alwayson/worker.py` and `store.py`. Behaviour: a `RETRY = {"job:daily": (60s, x2, 4), "approval": (30s, x2, 3), ...}` table; a generic exception defers with backoff (reuse `store.defer`) until max attempts, then `dead` with an owner message; a list of non-retryable errors (validator BLOCK, missing token) fails at once. `recover()` increments `attempts` and dead-letters events claimed more than N times. A sync failure inside the daily run triggers a re-sync timer in 30 min instead of waiting a day. Why: one transient error today costs a day of decisions. Size: ~80 lines, half a day.

**4. Crash-visible traces and a heartbeat alarm.**
Component: `core/trace.py`, `core/alwayson/__main__.py`, console Agent screen. Behaviour: `Trace.__init__` writes a stub `<id>.json` with status `running`; steps append to `<id>.steps.jsonl` with flush; `save()` folds them in. On recover, any trace still `running` with no live lock becomes `interrupted` and is listed by `observe.overview`. Each tick stores `heartbeat_at` in kv; the console shows "agent not running since 14:05; missed: daily run" when it is older than 2x the scheduler interval, and the morning message says what was skipped. Why: silent stops break "always on while the laptop is on". Size: ~100 lines, 1 day.

**5. Durable multi-day follow-up workflows that build on earlier runs.**
Component: a `workflows` table (id, kind, subject e.g. ticket or ad set, state JSON, step, next_at, status) driven by existing timers. Behaviour: after an approved change, start a `followup` workflow: wait 72 h (a timer, like `workflow.sleep`), read back the outcome from the warehouse, record it to memory (`agent_memory.remember_fact`), then either close or open the next ticket (scale again, roll back, try new creative), each step journalled via item 1. Why: turns one-shot daily proposals into a persistent plan per entity that learns from its own results; uses the timers, ledger and memory already in place. Size: ~200 lines + tests, 2-3 days.

Lower priority: an OpenHands-style repeat detector in `core/runtime/subscription.py` (stop after 4 identical call/result pairs).
