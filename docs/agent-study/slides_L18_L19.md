# CS329Z L18 (Coding agents) and L19 (Proactive agents), applied to AI Blocks D2C OS

All slides read: L18 has 84 and L19 has 59. Slides that are mostly figures were viewed as images. Repo paths are relative to `ai-blocks-ecom-os/`, with line numbers per file. `notes/repo_map.md` does not exist yet.

## 1. Slide-by-slide digest

### L18: Coding and software agents
- **1-4** Roadmap and the product landscape (Claude Code, Codex, OpenHands, Devin and others). Thesis: evaluation and agent design evolved together.
- **5-7** ReAct and the CoALA loop. A coding agent = ReAct with a terminal as the environment and bash as the action space. The SWE-agent figure puts an **Agent-Computer Interface (ACI)** between the LM and the computer. That layer is where the design leverage is.
- **8-11** Evaluation uses terminal tasks scored by hidden tests. A ProgramBench trajectory shows each output deciding the next action.
- **12-25** History, from compilers and program synthesis to neural code models. The spec format and the metric shaped what got built.
- **27-33** Text similarity is a poor metric. HumanEval checks with unit tests, and agents write a different solution each time. **Judge outcomes, not form.**
- **34-41** Coding is interactive. InterCode treats code as the action and execution as the observation. Every model gains from "try again" over a single turn (slide 40). **Feedback loops beat one-shot.**
- **42-49** Real repositories are much harder. SWE-bench (2,294 issue/PR pairs) started near 4%, and performance falls with longer input.
- **50-52** Models moved from one-shot generation to developing inside a terminal. Performance depends on *how the model touches the environment*.
- **53-55** The RAG baseline. Raw terminal output is noisy for LMs: they act in discrete steps, are thrown off by noise, and cannot use GUIs. They still benefit from tools built for them.
- **56-57** SWE-agent: LM-friendly commands (search, view, edit) and LM-friendly feedback. "Harness", "scaffold" and "ACI" mean the same thing.
- **58** (figure) Edit tool with a **linter**: show the change, refuse edits that break syntax and say "NOT applied, fix it". With bash only, edits fail silently.
- **59** (figure) Search: one **summarized** result list, plus "too many results, narrow the query". Paging and grep floods waste turns.
- **60** (figure) Cascading failures. Collapse old observations, drop malformed turns, **say so when there is no output**.
- **61-62** SWE-agent reached 12.5% against RAG's 1.3%. Ablations: lint-edit 18.0 vs no edit 10.3; summarized search 18.0 vs iterative 12.0; a **100-line viewer beats the full file (12.7)**; the last 5 observations beat the full history. **Bounded context wins.**
- **63** Trajectory analysis: most failures are wrong implementations or no recovery after a bad edit. Read the traces.
- **64-71** The family of scaffolds. AutoCodeRover (constrained RAG). OpenHands (event stream plus sandbox). **Agentless** (a fixed localize, repair, validate workflow that is competitive and cheap). SWE-Search (tree search with backtracking). **mini-SWE-agent** (100 lines of bash are enough once models are strong). live-SWE-agent (writes its own tools).
- **72-73** Gains follow model capability. Stronger models need less babysitting, and scaffold ideas get trained into models.
- **75-82** Benchmarks keep moving (SWE-bench variants, Terminal-Bench, MLE-bench, ProgramBench, CyBench). In **SWE-sweep, the agent must find its own work**.
- **84** Summary: execution-based evaluation, interaction and ACI design drove progress.

### L19: Proactive agents (the main lecture)
- **3** Goal: explain how an agent uses context to *decide when to help*, and how to judge that decision.
- **4-5** The 2026 wave of always-on personal agents. Why now: better intent reading, cheap background runs, MCP, memory.
- **6-8** Reactive agents wait for full instructions. Proactive ones anticipate, fill in goals nobody stated, and keep an evolving model of the user. "Would you like me to schedule it?" "Yes." Benefits: productivity, less prompting, background work.
- **9** Good Regulator theorem: whatever regulates a system must contain a model of it. **Proactivity requires a user model.**
- **10** GOMS/KLM model how an expert reaches a goal, the forerunner of predicting next actions.
- **11** Maes' interface agents learn from past actions and use **confidence thresholds** to choose between suggesting and acting automatically.
- **12** Horvitz: act or not act against goal present or absent. Expected utility over p(G|E) gives a **threshold p\*** for acting.
- **13** The 12 mixed-initiative principles: real added value, uncertainty about goals, **attention and timing**, cost/benefit, ask about key uncertainties, easy to call up and stop, **minimize the cost of bad guesses**, match how far to go to how certain the agent is, refine together, social fit, memory of recent interactions, learn by watching. This is the checklist.
- **15-16** The loop is Perceive, Model, Predict, Act. Parts: **Trigger**, Environment, Memory, Planning, **Interrupt gate**, LLM, Tools, Actions (suggestions, briefs), **Feedback** (accepts and rejects update memory).
- **17-18** OpenClaw: an always-on home gateway between a phone chat app and a cloud model. Agent = Instructions + Skills + MCP + Automations.
- **19-20** Anthropic's always-on design: **inbox, timers, memory, permissions, outbox**. It sleeps at zero tokens until an event arrives. Each run is short, state persists, every tool call is checked, and a run may say nothing.
- **22** Three designs compared. OpenClaw: messages and markdown. Anthropic: events and memory files. GUM: screen activity and **propositions with confidence**.
- **24-26** GUM/GUMBO: from screens, infer "procrastinating on slides" plus "favourite student", then draft a message to the student. Pipeline: observe and audit (a contextual-integrity check drops a bank statement), propose, retrieve, revise (merge, update confidence).
- **27** **When to suggest:** interrupt if P·B − (1−P)·C_FP > −P·C_FN. Clippy shows that C_FP is real.
- **28-29** GUM is 76% accurate and **under-confident**, so the gate errs on the safe side. Users rated only 10% of suggestions perfect and 46% useful. **Even good systems are useful about half the time.**
- **32-38** Next action prediction: predict the next h events from the last k. NAPsack holds 1,800 h of screen use. LongNAP retrieves habits that are weeks old and is rewarded by "watching and waiting", with no labels. It beats baselines by 39%. **Some users are far more predictable.**
- **40** Evaluate **timing**, **relevance**, **boundaries** (what never to suggest) and **outcome**.
- **41-43** ProactiveBench: the prediction can be "nothing", and the reward is accept or reject given whether help was needed. A reward model reaches 91.8% F1. Most models have **false-alarm rates of 50-65%**: over-eagerness is the default.
- **44-45** Scoring timing and content separately: *when* is easier (recall up to 96%) than *what* (intent accuracy 28-38%).
- **46-47** Coco: an always-on **observer** emits `{observation, user_intent, rationale, need_support}` and triggers an **executor** only when needed. The user can accept, ignore or modify.
- **48** Learning signal 1 is user reactions: thumbs, dismiss, edits, direct asks. These map to four cells: correct, false alarm, missed, correct silence.
- **49** Learning signal 2 is workflow heuristics (repetition, being stuck). The help comes with a check: "spot-check two rows".
- **50** One week of personalization: **timing F1 0.199 to 0.515 (2.6x)**. Timing can be learned per user.
- **52-54** Trust comes first. Issues: contextual privacy, always-on capture, bystanders, sensitive inference, disclosure nobody asked for, prompt injection. Fixes: integrity check, **minimal local capture**, redaction, opt-in topics, **confirm before sharing**, **untrusted-content isolation**.
- **55-56** A local GPU runs the observer in real time and trains it on feedback in the background.
- **57-58** **Timing is the hard part.** Open questions: when to interrupt, how to tell help was useful, what to forget, safe action, cost, whose agent it is, bystanders.

## 2. Design rules (testable)

**ACI (L18)**
1. Tool output is bounded and summarized. On overflow, say "N results, narrow it" (slide 59). Test: no tool returns more than X KB.
2. Views are windowed (about 100 lines or rows) with a pointer to the next page (slide 62).
3. Guardrails at write time: an invalid write is refused, the agent is told why, and the state is unchanged (lint-on-edit, slide 58).
4. Empty output is always reported explicitly (slide 60).
5. Old observations are trimmed and failed turns dropped (slides 60, 62).
6. Choose a workflow or an agent on purpose, and ablate (slides 62, 68).
7. Judge outcomes with hidden checks, and read trajectories for failure modes (slides 30, 63).

**Proactivity (L19)**
1. Every trigger is an event in one inbox: timers *and* detectors on changes in the data (slides 16, 19).
2. Runs are short, state persists, and silence is a valid output (slide 20).
3. A gate based on expected utility with a C_FP the owner can tune. Below the line, use a digest, not a ping (slide 27).
4. The user model is a set of propositions with confidence. Inferences stay candidates until confirmed, and calibration is checked (slides 25, 28).
5. Feedback has four cells: accept, reject, **ignore or expire**, **edit**. Log them and report interrupt precision (false alarms), recall (missed needs) and acceptance (slides 41, 48, 50).
6. Score timing and content separately (slides 44-45).
7. How far an action goes matches how certain the agent is: suggest, then act within limits, and always ask for irreversible actions (slides 11-13).
8. Easy to call up and to stop: one off switch, and any pending item can be cancelled (principle 6).
9. Every suggestion carries *why now* and *how to check it* (slides 47, 49).
10. Privacy: minimal local capture, events treated as data, owner-only messaging, confirm before sharing (slide 54).
11. An attention budget: interruptions per day, quiet hours, batching (principle 3).

## 3. Gap check against D2C OS

| # | Practice | Verdict | Evidence |
|---|---|---|---|
| 1 | Always-on loop (inbox, timers, worker, outbox, state) | **Yes** | SQLite events/timers/runs/outbox/waits/kv, with duplicates dropped (`core/alwayson/store.py:1-15, 25-48`). `tick` and `serve` with a wake event (`core/alwayson/__main__.py:96-114, 150-201`). A hidden Task Scheduler launcher (`:207-247`). Crash recovery (`store.py:85-87`). It mirrors slides 19-20. |
| 2 | Triggers beyond timers | **Partly** | Sources: timers, CLI and HTTP for question or note only (`__main__.py:22`), and watchers for ledger approvals and email (`core/alwayson/worker.py:104-161`). Default timers: daily 07:00, Monday review, 5-min approval watch (`agents/d2c-meta-media-buyer/always_on.yaml:4-23`). Nothing fires on spend spikes, stock-outs, CAPI failures or order drops. |
| 3 | Sleep and wake of the laptop | **Partly** | Missed occurrences catch up only if under 12 h old, and older ones are skipped silently (`core/alwayson/timers.py:6-9, 19`). There is no logon or resume trigger and no "while you were away" summary. |
| 4 | Interrupt gate | **Partly** | "Start quiet": SILENT unless something waits for the owner or failed (`worker.py:54-74`, `core/alwayson/outbox.py:22-25`). The same text is not sent twice within 7 days (`core/alwayson/memory.py:74-83`). Standing instruction "speak only when I must act" (`memory.py:20-28`). The rule is fixed, with no confidence or stake. |
| 5 | Interruption budget, quiet hours, digest | **No** | Not in `core/`. The only cap is AI runs per day (`worker.py:201`, tuning `alwayson.max_ai_runs_per_day`=10). Sending is off by default (`outbox.py:5-8, 66-70`). |
| 6 | Owner model from accept and reject | **Partly (strong base)** | Reject reasons are classified into drafted setting changes and replayed on the brand's past with the simulator (`core/learn/rejections.py:35-49, 92-116, 130-175`), then accepted or declined by the owner (`:178-203`). Each reject reason becomes an episode plus an owner fact (`core/act/approvals.py:155-171`). Facts have confidence and candidate status (`core/memory/agent_memory.py:1-20, 254`). Patterns are promoted (`:1267-1316`). Cards are weighted by approvals and outcomes (`core/knowledge/card_outcomes.py:1-17`). **Missing:** acceptance rate per rule and action, ignore or edit signals, and any feed into the gate. |
| 7 | Mixed initiative matched to certainty | **Yes** | view_only, then drafts_paused, then approve, with each action set to ask, auto or never, within limits (`core/act/autonomy.py:1-12, 37-49, 150-170`). The dial is trusted only from the ledger (`:92-104`). Launches always ask. **Missing:** suggesting a dial change from the acceptance history. |
| 8 | An agent-initiated observer | **No** | The AI runs only when a person asks (`worker.py:3-4, 273`; `always_on.yaml:3`). All proactive output comes from fixed rules. |
| 9 | Building on earlier runs | **Partly** | The `memory/progress/` folder exists (`memory.py:4-8, 30-34`) but only the instructions log writes there (`core/console/agent.py:214`). Working memory brings back facts and episodes (`worker.py:190-197`). The agent cannot set its own follow-up timer. |
| 10 | Feedback shown and editable | **Yes** | Candidates on the Memory screen. The `facts.md` mirror can be edited and the owner's edits win (`agent_memory.py:1310-1316`). Agent screen endpoints (`core/console/agent.py:1-14`). Off switch (`store.py:162-167`, `__main__.py:100-104`). |
| 11 | Privacy and untrusted content | **Yes** | Events treated as data (`worker.py:16-18`). Owner-only outbox with no recipient argument (`outbox.py:1-4`). Privacy wall with groups under 5 blanked (`core/memory/safe_query.py:1-35`). Writes limited to the output folder (`core/runtime/subscription.py:69-81`). |
| 12 | ACI: bounded tool output | **No** | `query_warehouse` returns every row ("no row cap") (`core/runtime/tools.py:98-120`). It does return SQL errors so the model can repair its query, and validators refuse bad writes (the equivalent of lint-on-edit). |
| 13 | All desks on the loop | **No** | Handlers and timers cover only the Meta buyer (`worker.py:271-272`). Retention, SEO and founder stock are not on it. |

**Bottom line:** Perceive and safety already match the lecture. The gaps are in Predict and Act: data triggers, a utility gate with a budget, a learned acceptance model, an observer that uses AI, and tasks that span runs.

## 4. Top improvements

1. **Data-change watchers** (`core/alwayson/watchers.py`, events `signal:*`). Each 15-minute tick runs cheap detectors: intraday pacing against the cap, ROAS or CPA moving sharply from the brand's own baseline, a SKU sold out while its ads still spend, CAPI events going silent, a drop in orders. The external id is `signal:<type>:<entity>:<date>`, so each fires at most once a day. *Why:* slide 16 says triggers are events *or* a schedule, and the agent is blind between daily runs. *Size:* M, since the detectors partly exist (live_today, stock, CAPI health).

2. **An interrupt gate** (`core/alwayson/gate.py`, used by `outbox.queue`). Ping now only if P·B − (1−P)·C_FP > −P·C_FN. B is the ticket's money at stake, C_FP an owner setting (about ₹500 to start), and P comes from item 3. Everything else waits for one daily **digest**. Add quiet hours and `max_interrupts_per_day` (3). Money being spent today, or something broken, overrides the gate. *Why:* slide 27, and slides 43 and 45 (false alarms of 50-65%). *Size:* M.

3. **An acceptance model from the four feedback cells** (`core/learn/outcomes.py`). A Beta prior per (rule, action type, entity level), updated by approved, rejected, **expired** (a weak negative) and **edited** (partial credit, store the difference). It feeds P into the gate and writes facts with confidence ("you approve 92% of baseline pauses within 2 h"). A weekly calibration check like slide 28. When acceptance is high, it suggests changing the autonomy dial. *Size:* M. The data is already in the decision ledger.

4. **Approval cards that expire, with "why now" and "how to check"** (`core/act/notify.py`, `approvals.py`). Each card says what triggered it, the cost of waiting a day, and one way to verify it. It expires after N hours and is logged as `expired`. Log the minutes to decision. *Why:* Coco's rationale field (slide 47), help that comes with a check (slide 49), timing as a measurable result (slide 50). *Size:* S.

5. **An observer run** (timer `job:observe` at 09:30 and 16:30, plus on big signals; read-only; inside the daily AI cap). Claude reads the day's tickets, signals, facts and episodes. It returns `{observation, owner_intent, rationale, need_support, proposals[≤3]}` or SILENT. Proposals go through validators, the dial and the gate. *Why:* the dual-agent design (slide 47). Rules miss patterns across desks, such as "SKU A runs out in 6 days while its ad set is scaling and retention plans to email it". *Size:* M-L. Trace it so precision can be measured.

6. **Tasks that span runs and follow-ups the agent sets** (`memory/progress/<task>.md`, plus a capped agent call to `timers.add`). Anything with a later readout (a budget test, an early read on a launch, a creative batch) gets a progress file (goal, what was done, what to check, when) and at most one follow-up within 14 days. The next run reads the file first. *Why:* the owner's "build on its predecessors", and Horvitz's memory principle. *Size:* S-M.

7. **Wake-aware scheduling** (`__main__.py install`, `timers.py`). Add Task Scheduler triggers at logon, on unlock and on resume, as well as the interval. After a gap of 6 hours or more: sync, run the detectors over the gap, and send **one** "while you were away" digest, instead of silently skipping occurrences over 12 hours old. Show coverage in the console ("awake 61% of the last 7 days"). *Size:* S.

8. **ACI hygiene and coverage of all desks.** Cap `query_warehouse` at about 200 rows with "showing 200 of N: add WHERE/GROUP BY/LIMIT", and state explicitly when a query returns 0 rows (slides 59, 60, 62). Add timers and handlers for retention, SEO and founder stock, all behind the same gate and budget. *Size:* S for the cap, M for the desks.

### Sketch: "always on while the laptop is on"

```
logon / unlock / resume / every 15 min ──► tick (file lock, one worker per brand)
   ├─ gap > 6h? → sync + detectors over the gap → one "while you were away" digest
   ├─ TIMERS   daily run, Mon review, observe x2, agent follow-ups (capped)
   ├─ WATCHERS pacing, ROAS/CPA vs baseline, stock-out x live ads, CAPI silent, order drop
   └─ INBOX    owner questions/notes, approvals (Slack/WhatsApp/email)
          ▼ events (deduped)
WORKER: rules → tickets (every time)  |  OBSERVER (Claude, read-only, ≤2/day) → ≤3 proposals + rationale
          ▼
validators → autonomy dial (ask / auto within limits / never)
          ▼
GATE: P·B − (1−P)·C_FP > −P·C_FN, budget left, not quiet hours ? ping card (why now, how to check, expiry)
                                                               : daily digest or SILENT
          ▼
OWNER: approve / reject+reason / edit / ignore→expire
          ▼
ledger → acceptance model → P for the gate, candidate facts, suggested dial changes (owner confirms)
progress/<task>.md + follow-up timer → the next run builds on this one
```

The fixed limits stay as they are: the owner says yes before any spend, send or publish; the AI runs only on the owner's plan and within the daily cap; messages go to the owner only; one switch turns everything off.
