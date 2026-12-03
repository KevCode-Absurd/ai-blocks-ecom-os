# Building Applications with AI Agents (Albada, 2025) - Part 3 notes: Chapters 7-8

Source: `C:/aib/agent-study/book/part3_ch7-8.txt` (book pages 135-204), read in full. Summary in my own words; short quotes only.

---

## Chapter 7: Learning in Agentic Systems

**Framing.** "Learning" here means the system gets better at its job through contact with its environment. The author says it is useful but optional: it costs extra design, evaluation and monitoring, so add it only where the gain pays for that. There are two families. **Non-parametric** learning changes what goes into the prompt (examples, reflections, rules) and leaves the model alone. **Parametric** learning changes model weights (SFT, DPO, RFT/RLVR). Start with non-parametric.

### 1. Exemplar learning (non-parametric)
- **Key idea:** score each run, keep the good ones, and feed them back as few-shot examples.
- **Fixed vs dynamic:** fixed examples are hard-coded into the prompt. Dynamic selection pulls only the most relevant stored examples at run time (by type, keyword or semantic search), so the prompt doesn't grow without limit.
- **Case-based store:** each record holds the *problem*, the *solution applied*, and the *outcome*, plus any feedback. For a new problem the agent finds similar past cases and adapts what worked.
- **Why it matters:** a well-established, cheap, transparent gain. It can apply to the whole task or to one sub-step.

### 2. Reflexion
- **Key idea:** after a *failed* attempt, the agent writes a short self-critique and a corrected plan. The next attempt reads the most recent reflections first.
- **Loop:** act, then log the full trial (actions, observations, pass/fail) to persistent storage. On failure, build a reflection prompt, save the reflection, and inject it on the next similar run.
- **Prompt design that matters:** (a) tell the model to focus on strategic mistakes and not re-describe the environment; (b) restate the original goal; (c) include the full action/observation transcript ending in a FAIL status; (d) end with a "Plan:" cue so the output is short and easy to parse.
- **Bounded memory:** the sample code keeps only the last ~3 reflections per task so context stays small.

### 3. Experiential learning (ExpeL)
- **Key idea:** go beyond per-task reflections. Gather insights *across* many experiences into a short, maintained list of general rules.
- **Rule maintenance ops:** ADD (a new distinct rule), EDIT (make a rule more general or better), AGREE/upvote (rule was relevant), REMOVE (contradicts or duplicates another rule). Rules not touched carry forward.
- **Contrastive extraction:** pull insights by comparing successful and failed trials of similar tasks.
- **Promotion and demotion:** rules move between candidate, promoted and demoted lists based on whether outcomes hit targets. The book's example uses KPI reports (bounce rate, cart abandonment, AOV). Humans can edit promoted rules.
- **Why it matters:** it handles **non-stationary environments**. When the world shifts, the rule list shifts too. That is close to the D2C reality, where audiences, creatives and seasons keep changing.

### 4. Parametric learning: fine-tuning
- **When to fine-tune:** you need deep domain jargon or a strict style; you need the same output format every time; tool/API calls must be very precise; you have hundreds to thousands of curated examples and the budget; and you can manage a retraining schedule.
- **When to hold off:** you are still prototyping or have low volume; new base models may soon beat your tuned model; you are short on compute or labelling budget. The author's rule is to not fine-tune when in doubt.
- **Methods:**
  - *SFT*: (prompt, ideal response) pairs. Best for classification, structured output, fixing instruction failures. The worked example teaches function calling: when to call a tool, and when **not** to (hypotheticals like "imagine it's snowing").
  - *Vision fine-tuning*: image-label pairs.
  - *DPO*: (prompt, chosen, rejected) pairs. Shapes tone, style and quality preferences.
  - *RFT / RLVR*: sample several outputs, score them with any verifiable grader (rule checks, scoring model, human), then update the policy. Good when you can build a reliable scorer.
- **Small models:** cheap, fast, easy to inspect and retrain. Once tuned, they can match large models on narrow tasks. Leaders change within months.
- **Schema discipline, even without fine-tuning:** define each tool's name, argument types and return shape in machine-readable schemas, and **validate every proposed call against the schema before running it**. Reject or correct mismatches.

**Conclusion:** combine non-parametric agility with targeted parametric changes, sized to real constraints.

---

## Chapter 8: From One Agent to Many

### 1. How many agents?
- **Start with one agent.** It is simpler, cheaper and has lower latency. Move to more only when complexity, toolset size or coordination needs outgrow it.
- **Main failure point of a single agent:** tool selection gets worse as the tool count grows. The 16-tool supply-chain agent is the example.
- **Before splitting:** try hierarchical tool groups or semantic tool selection.
- **Multi-agent benefits:** specialisation (narrower prompt plus toolset means fewer selection errors), parallelism, adaptability, and isolating faults (one agent's API outage doesn't stop the rest).
- **Multi-agent costs:** coordination, chatter, duplicated effort, and **conflicts when agents pursue overlapping goals**. These need conflict-resolution rules.
- **Worked pattern:** a supervisor routes each query to one of three specialists, each with its own tools and prompt. Routing uses a one-word output, and **an unmatched name falls back to END**.

### 2. Swarms
Many simple agents follow local rules, and useful behaviour emerges from their interactions. They scale and have no single point of failure, but they are hard to predict and observe. Use them when robustness matters more than precision.

### 3. Principles for adding agents
- **Task decomposition:** clear subtask boundaries, no overlap.
- **Specialisation:** roles matched to strengths.
- **Parsimony:** use the fewest agents that work. Before adding one, ask whether an existing agent could take the role.
- **Coordination:** explicit communication protocols plus conflict resolution.
- **Robustness:** redundancy and fallbacks for failures and downtime.
- **Efficiency:** weigh each agent's value against its compute and coordination cost.

### 4. Coordination strategies
| Strategy | Gist | Strength | Weakness | Fit |
|---|---|---|---|---|
| Democratic | Equal agents reach consensus | Robust, no single point of failure | Slow, chatty, hard to implement | Sensor networks, collaborative robotics |
| Manager (supervisor) | Central agent assigns tasks, resolves conflicts | Fast decisions, clear ownership, simple comms | Single point of failure, bottleneck, less adaptive | Structured ops, support centres |
| Hierarchical | Multi-level managers; top plans, bottom executes | Scales, redundancy, clear authority | Design complexity, propagation delay | Large supply chains |
| Actor-critic | Actor generates candidates; critic gates on a rubric and loops | Better quality for extra compute | Cost | When **evaluation is easier than generation** |
| ADAS / Meta Agent Search | A meta-agent writes agent code, tests it, archives the winners | Discovers designs that transfer across domains and models | Safety and alignment of self-designed agents | Research frontier |

**Actor-critic details:** use it when a clear rubric exists, extra generations are affordable, and the task is fuzzy or generative. The sample critic scores feasibility, cost and risk from 1-10, accepts above 8, and otherwise sends feedback back to the actor. Only the approved plan's tools are executed.

**ADAS/MAS:** a meta-agent reads an archive of past agents, writes new agent code, refines it by reflection, tests it on validation data (with debug retries), and archives it with a fitness score. The resulting agents beat hand-built baselines and transferred across domains and models. The author warns about safety and asks for autonomy balanced with constraint.

### 5. Communication techniques
- **Local vs distributed:** in one process, direct calls or in-memory queues are fine. Once agents are split across processes, messaging must be explicit, asynchronous and fault-tolerant.
- **A2A protocol (Google):** each agent publishes an **Agent Card** (JSON with identity, capabilities, input/output schemas, endpoint, auth methods, version), served at a well-known path. Agents find each other through a registry, run a handshake to check version and capability, then exchange JSON-RPC 2.0 requests. The reference transport is HTTP, but the protocol is transport-agnostic. **Caveat:** it is early. Authorization, rate limits, trust and abuse resistance are unsolved, so expect gaps.
- **Message brokers / event buses** (Kafka, Redis Streams, RabbitMQ, NATS): the supervisor publishes tasks to a topic, and specialists in separate processes consume them and post replies. Benefits: loose coupling, independent scaling, replay of missed messages, observability. Costs: eventual consistency, harder error handling, reply timeouts.
- **Actor frameworks (Ray, Orleans, Akka):** each agent is a stateful actor that handles messages one at a time, so there are no races. The Ray example creates one actor per (session, specialist), which isolates sessions. Worth it beyond roughly 10-20 agents. Overkill for small setups.
- **Workflow engines:** Temporal gives durable workflows with per-step timeouts, retries, checkpointing and **resume from the last good step**. Signals let a run pause for human input. Airflow suits scheduled batch DAGs. The value is idempotency and recoverability around unreliable APIs, LLM calls and **human approvals**.

### 6. State and persistence
- Options: relational/KV databases (flexible, but you manage consistency yourself), vector stores (semantic recall), object storage (cheap, for immutable artifacts, needs separate indexing), and stateful orchestration frameworks (automatic recovery, but lock-in).
- Match storage to memory type: **episodic** (task-scoped, can be short-lived), **semantic** (long-term, durable and searchable), **workflow durability** (checkpointed progress).

**Conclusion:** set the agent count by complexity and cost-benefit, and treat coordination and communication as first-class design choices.

---

## Anti-patterns and failure modes the author warns about

1. Adding learning without the evaluation and monitoring to justify it.
2. Putting every example in the prompt (cost, latency, noise). Retrieve selectively instead.
3. Unbounded reflection memory, or a rule list that piles up duplicates and contradictions.
4. Fine-tuning too early, on too little data, without a hold-out set, or just before a better base model ships.
5. Running LLM-proposed tool calls without schema validation.
6. One agent with too many tools.
7. Agents with overlapping goals and no conflict rule.
8. A supervisor that is a bottleneck or single point of failure. A router with no fallback.
9. Multi-agent latency where one agent would do. Consensus where speed matters.
10. In-memory orchestration for long jobs, so a crash loses or repeats steps.
11. Treating A2A as secure. Self-designing agents (ADAS) without constraints.
12. Message buses without timeouts or handling for eventual consistency.

---

## Checks for our product

An agent system following these chapters would:

1. Log every run as a structured trial (inputs, actions, tool results, outcome, owner feedback) in persistent storage.
2. Attach an outcome signal to each run: owner approve/reject or grade, plus the measured KPI result days later.
3. Store successful runs as (problem, solution, outcome) cases and inject only the few most relevant into new runs.
4. Write a short reflection (cause plus corrected plan) after a failed or rejected run, and inject recent reflections into the next run of that job type.
5. Bound injected memory (last N reflections, top K rules) so prompt size stays flat as history grows.
6. Maintain a general rule list with add/edit/upvote/remove operations and outcome-based promotion and demotion.
7. Detect and resolve duplicate or contradictory rules instead of appending them.
8. Let the owner view, edit, pin and delete learned rules in the UI.
9. Validate every proposed external action against a typed schema before approval or execution.
10. Avoid live API calls for hypothetical questions ("what if I doubled budget?").
11. Capture approved vs rejected and draft vs owner-edited pairs, but not fine-tune without enough volume and a hold-out set.
12. Keep each agent's tool list small and role-specific.
13. Route through a supervisor with constrained output and a defined fallback.
14. Have written precedence rules for agents touching the same resource (budget, stock, inbox).
15. Run a rubric-based critic before any spend/send/publish proposal reaches the owner, with capped retries.
16. Describe each agent's capabilities, inputs/outputs and approval-gated actions in a machine-readable manifest.
17. Pass work between agents through a durable task table, not only in-memory calls.
18. Checkpoint multi-step jobs and resume from the last finished step after a crash or sleep, with per-step timeouts and retry limits.
19. Hold human approval as a durable pause, so a later approval continues the same run.
20. Make actions idempotent and verify them by reading back from the platform after execution.
21. Isolate memory and run state per brand.
22. Prove each learning feature with a before/after score on a fixed eval set.

---

## Ideas for D2C OS

1. **Outcome-linked case bank (Meta buyer).** Each proposed action becomes a DuckDB `cases` row: account snapshot, action, owner decision, and the 3- and 7-day result after COGS from the nightly pull. Each run injects the 3-5 most similar cases (campaign type, spend band, signal pattern), with losing cases marked as negatives. Learning then rests on real profit, not taste alone.

2. **Reflexion on rejects and misses.** When the owner rejects a proposal (with an optional one-line reason), or an approved action misses its target, run a reflection prompt (goal, transcript, result, closing "Plan:" cue). Store it per desk and job type, inject the last 3 next time, and show it on the Lessons screen.

3. **ExpeL-style maintenance of account lessons.** A weekly job compares winning and losing cases and applies ADD/EDIT/AGREE/REMOVE to the lessons list. Each rule carries an upvote count and a last-confirmed date. Stale rules are demoted, which handles seasonality and fatigue. The owner can pin or delete rules. Brand facts stay in `clients/`, generic rules in the pack.

4. **Durable runner for the always-on layer.** `runs`/`steps` tables move each job through pull, analyse, draft, critic, await approval, execute, verify. The 5-minute tick resumes from the last finished step after sleep, shutdown or a `claude -p` failure, with timeouts and retry caps. Approval is a durable waiting state, so approving hours later continues the run without redoing analysis.

5. **Critic gate before the approval queue.** A separate `claude -p` critic scores each draft against the owner rubric: real numbers, break-even ROAS, stock, budget caps, banned offers, on-brand. Failures loop back at most twice. Critic scores become another learning signal.

6. **Typed, idempotent, verified actions.** Every executable action (budget change, pause, email send, Shopify edit) is emitted as JSON, validated with Pydantic, keyed for idempotency, approved, executed, then read back to confirm it landed. This is the safe route from advising to doing.

7. **Supervisor with cross-desk conflict rules.** A founder-desk router enforces written precedence through a shared `claims` table (resource, agent, until). Examples: no scaling a SKU the stock screen marks low; no retention discount while Meta runs full price on the same product. Desk toolsets stay narrow.

8. **Desk manifests plus a task table.** Each desk publishes a small JSON card (capabilities, I/O, allowed tools, approval-gated actions). Desks hand off through a `tasks` table, for example SEO asking retention for a launch email. This makes proactive cross-desk work visible and replayable without needing A2A.

9. **Learning on/off eval.** Run a frozen job set with and without cases, reflections and rules, graded blind on the owner rubric. Keep a memory feature only if it wins.
