# Building Applications with AI Agents (Albada, 2025): Part 1, Chapters 1-3

Notes for improving AI Blocks D2C OS, from the full text of chapters 1-3.

---

## Chapter 1: Introduction to Agents

### Defining agents
- **Key idea:** "Agent" is a spectrum; the test is real context-driven decisions, not a fixed script. "Agentic system" means the whole stack: model, tools, memory, orchestration, infrastructure.
- **Why it matters / practice:** Models emit structured function calls that an orchestrator executes, which turns advice into action.

### Pretraining and agent types
- One hosted model call replaces the old collect-data, train, deploy cycle. Seven practical agent types (business-task/RPA, conversational, research, analytics, developer, domain-specific, browser-using), plus voice and video. D2C OS mixes analytics, domain-specific and business-task agents.

### Model selection
- **Key idea:** Start with the latest general model from a leading provider; optimise later only if scale or cost demands it.
- **Practice:** Route easy, well-defined, latency- or cost-sensitive work to small cheap models and keep the big model for hard reasoning. Design for multiple models now ("the future is almost certainly multimodel").

### Synchronous to asynchronous
- **Key idea:** Agents work in the background and in parallel so work arrives pre-done (replies drafted, alerts already investigated). The human shifts from doing to reviewing; this is the core of "proactive".

### Workflows vs agents (decision rule)
Four factors: input variability, reasoning complexity, performance/compliance constraints, maintenance burden.
- Fixed, predictable inputs, strict latency, or audit-only logic: **plain code**.
- Known finite branches, explicit error checkpoints, retries with backoff, manager approval: **deterministic workflow**.
- Mainly Q&A over documents: **chatbot/RAG** (surfaces info, does not decide follow-ups).
- Unstructured or novel inputs, multistep plans that adapt to intermediate results, parallel subtasks, learning from feedback: **agent**.
- Table 1-2 contrasts these on input structure, explainability (agents need extra tooling), latency (agents are higher) and adaptability (agents highest).

### Principles for effective agentic systems
- **Scalability** (handle spikes), **modularity** (tools are not hardcoded into the agent service; a tool change should not need a full redeploy), **continuous learning** (feedback loops, in-context learning; without them the agent repeats the same mistake), **resilience** (retries and fallbacks so one failed API call does not crash the run), **future-proofing** (do not couple to one vendor's prompt format).

### Organising and frameworks
- Explore first, then standardise; share lessons from failures; keep governance light. Frameworks (LangGraph, the book's choice; AutoGen; CrewAI; OpenAI Agents SDK) are optional, and many teams call model APIs directly.

---

## Chapter 2: Designing Agent Systems

### First agent: scope a narrow slice
- **Key idea:** Worked example is e-commerce support: read a customer message and order record, pick one tool (refund, cancel, change address), call it with correct parameters, send a confirmation.
- **Scoping rule:** too narrow misses impact; too broad ("automate all support") drowns in edge cases; too vague ("improve satisfaction") has no success test. Pick a bounded workflow with concrete inputs, structured outputs and a tight feedback loop.
- **Code pattern:** state graph with one node: LLM pass 1 decides on a tool call, the tool runs, its result is appended as a tool message, LLM pass 2 writes the confirmation. The system prompt injects the order ID.

### Evaluate from day one
- "An untested agent is an untrusted agent." Minimum checks: right tool called, right parameters, clear confirmation. Then scale to hundreds of examples measuring tool precision/recall, parameter accuracy and task success. The book's repo has an eval dataset plus a batch eval script.

### Core components
- **Model selection:** big models for ambiguous multistep work, small ones for repetitive well-defined work; route by complexity or urgency. Benchmarks are only a guide: test price per performance on your own task and revisit the choice over time.
- **Tools:** three kinds: local (rules, calculations, local DB reads), API-based (external live data and actions), and MCP (structured context injected into the model). Each tool should be a self-contained module that can be added or swapped without touching the core agent.
- **Memory:** short-term (rolling context window for the current task) and long-term (databases, knowledge graphs, fine-tunes; preferences, historical performance). Management means indexing, separating relevant from irrelevant, weighting recent data, and forgetting stale detail.
- **Orchestration:** composes, schedules and supervises skills toward an objective. It should monitor progress and the environment, pause or reroute when conditions change, and plan incrementally: do a few steps, reassess, update the rest of the plan.

### Design trade-offs
- **Speed vs accuracy:** fast first answer, refined later.
- **Scalability:** (GPU-focused) priority queues, async execution, off-peak scheduling of non-urgent work.
- **Reliability:** fault tolerance (detect failures, recover, redundancy), consistency across scenarios, extensive testing (unit, integration, simulation, edge and adversarial cases), and production monitoring with feedback loops.
- **Cost:** development plus operational cost must be justified by value. Use lean models or plain rules where they match results; spend on sophistication only for critical tasks.

### Architecture patterns
- **Single agent** for narrow, well-defined work. **Multi-agent** gives specialisation, parallelism and redundancy, but brings coordination problems (duplicate or conflicting actions, resource contention), complexity and higher token use.

### Best practices
- **Iterative design:** small working prototype, feedback, refine, repeat.
- **Evaluation:** per-skill tests (correctness, boundary cases, domain metrics), generalisation to unseen tasks, task completion rate, explicit signals (accept/reject/edit, ratings) and implicit signals mined from logs. Experts review a sample to calibrate automated evals. Test end to end, from ingestion to output.
- **Real-world testing:** phased rollout, monitor KPIs (latency, accuracy, satisfaction, stability), feed findings back.

---

## Chapter 3: User Experience Design for Agentic Systems

### Modalities
- **Text:** clear and traceable, but weak on discoverability; fix with onboarding, capability reminders and suggestions. Be concise, keep context, fail with a fallback.
- **Graphical:** lowers cognitive load; dashboards of pending, done and errored tasks with colour and alert cues. Generative UI needs layout limits. GUIs blend autonomy with control: the agent offers options as buttons and the user picks.
- **Voice/video:** voice suits short hands-free actions (speech 150-180 wpm vs reading 250-300), so dense info belongs in text; video is still emerging.
- **Combining modalities:** carry state across channels (short alert now, detailed report later) and adapt length to each.

### The autonomy slider
- **Key idea:** Let users set autonomy per task: Manual, Ask (agent drafts, human approves each item), Agent (acts on routine items, notifies, escalates hard or sensitive ones). Preferences change with trust, familiarity, stakes and workload.
- **Design rules:** expose the levels in plain words; switching must be one click; each level has defined behaviour (in Auto the agent still posts status and offers a way to intervene); explain the risk and benefit of each level and require explicit confirmation before full autonomy on critical tasks; suggest moving up as reliability is shown (the book's example: after 10 successful manual uses, suggest Assist).
- **Why it matters:** the slider is a trust-building mechanism; one fixed level feels either underpowered or overbearing.

### Synchronous vs asynchronous
- Decide deliberately which experiences are sync and which async, so users never wait on a spinner for long work.
- **Sync:** low latency, brevity, typing/progress cues, ask clarifying questions instead of assuming.
- **Async:** always show what the agent is doing, what stage it is at, and when to expect the next update. Notify at start, give an ETA, deliver a concise actionable summary at the end. Keep historical context so the user never has to repeat themselves.
- **Proactive vs intrusive:** proactive outreach must be relevant and well-timed. Users control frequency, channels and escalation thresholds.

### Context retention and continuity
- "Context is UX." Persist state in a DB, not only memory, so it survives restarts; resume tasks hours or days later; if context is lost, ask rather than assume.
- **Personalisation:** remember preferences, adapt style, anticipate needs; be open about what is stored and allow reset.

### Capabilities, confidence, guidance
- Show capabilities with suggested-action buttons and capability cards; progressive disclosure; offer an alternative instead of a flat refusal.
- Signal confidence by statement, visual cue or behaviour (suggest rather than recommend when unsure); avoid both overconfidence and over-hedging.
- When input is ambiguous, ask a few focused questions, most important first, and say why.

### Failing gracefully and trust
- Admit the failure, explain, offer next steps; predefine fallbacks; keep progress; log and analyse recurring failures.
- Trust is "gained in drops and lost in buckets". Explain decisions without dumping reasoning; same input, same output; if an API drops, say so and offer a next step; never overpromise.

---

## Anti-patterns and failure modes the author warns about

1. Using an agent where plain code or a workflow would be cheaper and auditable (or calling a script an agent).
2. Scope too broad, too narrow or too vague; no measurable success test.
3. Shipping without evals.
4. Tools hardcoded into the agent, so each change needs a redeploy; tight coupling to one vendor.
5. No feedback loop, so the same mistake repeats.
6. No retry or fallback, so one failed API call kills the run.
7. Multi-agent sprawl: conflicting actions, token blowup.
8. Poor discoverability: users guess and get opaque rejections.
9. One-size-fits-all autonomy: underpowered or overbearing.
10. Long work done synchronously; async work with no status, ETA or update.
11. Intrusive or irrelevant proactive notifications.
12. Lost context mid-task, or hoarding context and risking privacy.
13. Overconfident wrong answers, or heavy hedging on trivial ones.
14. Silent failure or misleading output after a dependency fails; forcing a restart after failure.
15. Inconsistent answers to near-identical inputs; overpromising.

---

## Checks for our product

An agent system following these chapters would...

1. ...classify each D2C OS job as plain code, deterministic workflow, or agent, and use `claude -p` only where inputs are variable or the plan must adapt (data pulls, COGS math and threshold rules stay in code).
2. ...have a written, bounded success test for each agent (inputs, allowed tools/actions, expected output) rather than a vague goal.
3. ...have an eval set per agent that checks the right action was chosen, its parameters were correct and the output was right, and run it before each release.
4. ...define tools (Meta, Shopify, email, DuckDB queries) as separate modules that can be added or changed without editing agent prompts or core code.
5. ...retry transient failures (Meta API, Metabase pull, `claude -p` timeout) with backoff and fall back gracefully, so one failure does not abort the nightly run.
6. ...route cheap, well-defined steps to a smaller or faster model setting and keep the strongest model for judgement calls, with the model choice set in config, not hardcoded.
7. ...persist agent run state and task progress in DuckDB or files so a laptop sleep, restart or crash resumes where it stopped.
8. ...keep long-term memory of previous runs (decisions, outcomes, owner verdicts) and load the relevant, recent slice into each new run.
9. ...plan incrementally: act on a few steps, re-read fresh data, then update the remaining plan.
10. ...offer a per-agent (or per-action-type) autonomy setting with at least Manual / Ask / Auto, switchable in one click from the console.
11. ...in Auto mode, still post a status entry for every action and offer a way to stop or reverse it.
12. ...require explicit owner confirmation before raising autonomy on any spend, send or publish action, and explain the risk on that screen.
13. ...suggest raising autonomy for an action type only after a recorded streak of approved-without-edit results.
14. ...show, for every background job, its current stage, last run, next run, and expected finish time.
15. ...deliver async results as a concise, actionable summary with pending approvals at the top, not a raw log.
16. ...let the owner set notification frequency, channel and urgency thresholds for proactive alerts.
17. ...show a confidence or evidence level on each recommendation, and phrase low-confidence items as suggestions.
18. ...ask focused, prioritised clarifying questions when data is missing or conflicting, instead of guessing.
19. ...when a data source is stale or down, say so on the console and block or downgrade recommendations that depend on it, never fail silently.
20. ...capture owner feedback on each output (approve, reject, edit, plus a reason) and store it for evals and memory.
21. ...log failures in a structured way and review recurring failure patterns as input for fixes.
22. ...show each agent's capabilities and suggested next actions in the console, and offer an alternative when asked for something out of scope.
23. ...give consistent recommendations for the same data (fixed temperature or prompt, deterministic rules for thresholds).

---

## Ideas for D2C OS

1. **Autonomy slider per action type.** In the console approvals area, add Manual / Ask / Auto per action class (pause a losing ad set, budget change up to Y%, retention send to an existing segment, publish SEO page). Default Ask. Auto runs only within owner-set caps, logs, notifies and has undo/pause. Store in config with an audit trail.

2. **Earned-autonomy suggestions.** Track per action type unedited approvals and next-day outcomes. After a threshold (the book's example: 10), suggest Ask to Auto with the record shown; a reversal or bad outcome drops it back.

3. **Always-on job runner with visible state.** A persistent scheduler (runs while the laptop is on, resumes after sleep) with a DuckDB jobs table: agent, stage, started, ETA, last error, retries, next run. Console panel shows pending / running / done / failed.

4. **Pre-done work, not advice.** The morning queue holds ready-to-apply items: the exact Meta change payload, the finished email with segment and send time, the SEO draft. One click approves and executes via the connector. Output is an executable proposal object, not prose.

5. **Run memory and incremental replanning.** Write a run record per run (inputs, decisions, reasons, owner verdict, outcome N days later) to a `runs`/`lessons` table and feed relevant past records into each new `claude -p` call. Long jobs act, re-query DuckDB, then adjust the rest of the plan.

6. **Resilience and data-freshness gate.** Retry with backoff on every pull and `claude -p` call. A source-health table tracks last good pull per source; stale Meta/Shopify/COGS data shows a banner and blocks or downgrades dependent recommendations.

7. **Feedback capture feeding evals.** Approve / reject / edit plus a one-line reason on every proposal; rejections and edits become eval cases run per agent before shipping prompt or pack changes.

8. **Confidence and evidence on every card.** Each card shows confidence, the data window (spend, days, conversions) and the main reason; low sample size means "watch", not "do".

9. **Owner-controlled proactive alerts.** One settings screen for channel, quiet hours and thresholds (e.g. CPA 25% over target for 2 days, stock cover under 7 days); non-urgent items go to a daily digest.

10. **Code-vs-agent audit and model routing.** Move deterministic steps (threshold kills, COGS and margin math, pacing) into plain Python; keep `claude -p` for judgement, copy and diagnosis; route light steps to a faster model. Cuts subscription usage and adds predictability.
