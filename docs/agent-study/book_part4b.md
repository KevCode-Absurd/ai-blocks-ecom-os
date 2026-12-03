# Albada, Building Applications with AI Agents (2025): ch 11-13

Own-words notes. The source file's glossary, index and ch 10 tail add nothing new.

## Ch 11: Improvement Loops

**Key idea.** Failure is certain. What matters is whether the system learns from it. Improvement is a cycle: **feedback pipelines** (see and diagnose), **experimentation** (prove a fix is safe and better), **continuous learning** (make it stick). It is also a team habit: every fix gets a written reason and a metric. The running example is a security-operations agent with read tools (threat lookup, log queries) and acting tools (isolate host, send report), the same split we have.

**Feedback pipelines.** Automated pipelines watch every interaction, group similar failures and surface the big ones, so nobody reads raw logs. DSPy, Microsoft Trace and Automatic Prompt Optimization close the loop. A prompt runs, a judge scores it against a dataset, and an optimiser proposes a better prompt. Written feedback can flow back into prompt wording, step order and tool parameter validation. Pipelines should also act early: catch drift in inputs before it causes failures. Limit: they can't weigh strategy or context, so humans approve or override what they propose.

**Issue detection and root cause analysis (RCA).** Watch for one tool failing again and again, jumps in error rate or latency, dips in satisfaction, and differences between versions. RCA has four steps: rebuild the trace, find the exact part that broke, decide whether it is a one-off or a trend, and size the impact. Causes are often not technical: a task never clearly defined, a metric that rewards the wrong thing, or a workflow that no longer fits.

**Human-in-the-loop (HITL) review.** A structured escalation route, not just a safety net. Escalate on unexplained repeat errors, regulatory or ethical stakes, high-value failures, or tools that disagree. Rank cases by **uncertainty times consequence**. For uncertainty, ask the model for a 0-to-1 certainty score (escalate below about 0.7 to 0.8), or run 3 to 5 samples and escalate if they diverge. Tune the cutoff on past data so **fewer than about 10%** of cases reach a human. The review: reproduce, inspect the trace, size the impact, design a fix (for example a confirmation step on a risky tool). Log each decision and its reason. Reviewed cases build into a knowledge base.

**Prompt and tool refinement.** Prompt faults: vague, too broad (hallucination), too narrow, no boundaries or escalation rules. Fixes: clearer wording and output format, good and bad examples, splitting the task into steps, more context. Tool faults: wrong tool picked, malformed parameters, gaps in the toolset, chaining mismatches. Fix the tool's internal logic, its coverage and its output shape. Record every change as problem, change and metric. Test on held-out logs, then shadow or A/B, then monitor after release. Small prompt edits can have system-wide effects.

**Aggregate and prioritise.** One backlog from every source. Group duplicates, tag by root cause and component, link to traces. Rank by frequency, severity, feasibility, strategic fit and **recurrence risk**. Review it on a regular cycle.

**Experimentation.**
- **Shadow mode**: the new version sees the same inputs, but only its output is logged. Good for risky changes. It can't run approval steps, so replay past human answers instead.
- **Canary and blue/green**: gradual or switchable rollout.
- **A/B tests**: a clear metric, enough sample, no mixing between arms, short- and long-term tracking, sticky assignment for stateful agents. Check cases by hand too, because numbers mislead.
- **Bayesian bandits**: shift traffic toward winners. Only safe if the reward matches the real goal.

**Continuous learning.** In-context learning (examples, corrections and reasoning in the prompt) is instant and low-risk but **ephemeral**. Promote good lessons into permanent prompts and workflows. Offline retraining: curate traces and outcomes, update prompts, tools or adapters, validate offline and in shadow. Watch for overfitting to history.

**Anti-patterns:** no improvement loop at all; reading raw logs by hand; letting optimisers ship unreviewed; escalating so much that humans tune out; shipping prompt tweaks without regression or shadow tests; fixing symptoms ticket by ticket; optimising proxy rewards; lessons that vanish at session end.

## Ch 12: Protecting Agentic Systems

**Key idea.** Autonomy, probabilistic reasoning, adaptation and partial visibility widen the attack surface. Defend the model, the data and the agent, in layers, and keep doing it. Example: a dealer chatbot was tricked by prompt injection into offering a $76,000 car for $1.

**Human-oversight weaknesses:** **automation bias**, **alert fatigue**, **skill decay**, misaligned incentives (speed vs safety). Counter them with clear escalation, adaptive alerts and red-team training for operators.

**Threats:** direct and **indirect prompt injection** (instructions hidden in pages, docs or images the agent reads), leaks of data or the system prompt, jailbreaks, social engineering (fake "maintenance mode"), evasion via encoding, **JSON-disguised injection** (fake logs or config treated as trusted), and poisoned memory spreading between agents.

**Model layer.** Model choice is a security choice: small tuned models are more predictable for high-stakes steps, and many systems mix the two. Defences: input validation, instruction anchoring and strict templates for outside input, PII anonymisation and banned-substring scanning (LLM Guard), **output validation against business rules**, rate limits, logging every model call, **sandboxing**. Benchmark guards with Lakera PINT or Microsoft BIPIA. **Red teaming** repeats (attack, evaluate, mitigate) with generated odd inputs, automated tools (DeepTeam, Garak, PyRIT) and humans, after every model or context change. **MAESTRO** threat modelling has seven layers, from the model up to the agent ecosystem. Map assets and entry points per layer, score the risks, and red-team the top ones. Threats cascade across layers: poisoned data leads to unauthorised actions.

**Data layer.** Encrypt at rest and in transit. **Minimise data**; pseudonymise. Set retention and deletion rules that cover logs, caches and intermediate files. **Provenance and integrity**: hash data on intake, check it again at each stage, use append-only logs, and verify freshness and consistency **before acting**. Keep secrets and PII out of logs and error messages. Use tamper-evident audit trails.

**Agent layer.** Tightly scoped role permissions per agent, reviewed on a schedule. A **policy layer that checks every action before it runs**. Isolated environments. Input and output validation. Rate limits and anomaly detection (for example a burst of API calls). Immutable logs. **Fail-safes** that drop to a safe state or escalate. External threats: dependency scanning and a software bill of materials (SBOM), context isolation, honeytokens, and an incident plan for shutting down a compromised agent. **Internal failures** are often worse: misaligned objectives, poor error handling (fall back to cache, notify, defer), so add **health checks** and let agents report ambiguity or missing data themselves. Example alert levels: more than 5% errors in an hour, sustained use above 80%, output drift. Use **idempotent operations** and all-or-nothing transactions, isolate dependencies, and prevent loops between agents. Chaos engineering (inject latency, corrupt data, crashes) and postmortems that feed back into the design.

**Anti-patterns:** treating outside content as instructions; broad permissions; secrets in logs; acting on unchecked or stale data; assuming a human reviewer is a full defence; red-teaming once; failures swallowed silently.

## Ch 13: Human-Agent Collaboration

**Key idea.** Calibrate autonomy (act, ask or defer) and **delegate progressively** as trust is earned. Plan how to repair trust after a mistake.

**Roles.** The human moves from **executor** (starts and reviews everything) to **reviewer** (spot-checks, needs exception flags and confidence scores) to **collaborator** (shared planning) to **governor** (sets policy, audits, needs policy screens and audit logs). Examples: JPMorgan's COiN contract tool, GitLab's security bot (risky cases go to named reviewers, and their feedback lowers false positives), and ZoomInfo widening Copilot only after hitting set targets (33% acceptance, 72% satisfaction). Lesson: **tie each autonomy step to measured trust signals.** Define success beyond speed: usefulness, reliability and fit with the workflow.

**Scope.** Scopes run personal, team, project, functional, organisational. Risk and governance rise with scope. Use **different policies per action type and scope**: a personal agent may send email on its own, a finance agent may need approval for every action. Bank of America's Erica shows its confidence and hands off to a human above an uncertainty threshold.

**Memory boundaries.** Memory is power and risk. Scope it, and let the agent explain what it remembers and why. Users can **see, switch off and delete** it. Never act on hidden or stale memory.

**Trust.** Trust builds slowly and breaks fast through overreach, silent failure or unpredictability. Klarna cut about 700 support roles, complaints rose, and it rehired people. Show confidence and the reasons behind a decision. Make trustworthiness visible through version numbers, change logs, audit trails and easy override. Provide **trust repair**: reset, retrain or narrow what the agent can do.

**Accountability and escalation.** Use frameworks such as the NIST AI RMF (govern, map, measure, manage) and run audits on a schedule. Keep **decision logs** (inputs, reasoning, outputs) plus interaction and failure logs, so anyone can answer why the agent acted and what data drove it. Set escalation thresholds by decision type, risk and confidence (for example, auto-approve purchases under $1,000). The person receiving an escalation gets context: what was tried, why it stopped, and what is needed. Resolved escalations feed back into policies and prompts. Escalation is part of autonomy, not a failure. Compliance belongs in the pipeline: automated gates that fail the build, and policy-as-code with tests. Closing advice: **Experiment** where risk is low, **Measure** with metrics set first, **Govern** early, **Scale** autonomy step by step.

**Anti-patterns:** full automation on day one; one autonomy rule for every action; hidden memory; escalations with no context or no feedback route; hiding uncertainty; no repair path.

## Checks for our product

An agent system following these chapters would:

1. Log every run as a trace (inputs, data snapshot, prompt version, tool calls, output, decision) that can rebuild any past recommendation.
2. Group failures by type (pull error, tool error, rejected proposal, rollback) and show recurring clusters on one screen.
3. Keep one improvement backlog tagged by root cause and component, linked to traces.
4. Attach a certainty score and a rupee impact to every proposed action.
5. Decide whether to auto-run, ask or escalate from uncertainty times impact, and track the escalation rate.
6. Version every prompt and rule change with problem, change and metric, in a change log the owner can see.
7. Gate releases on a held-out set of past cases and fail on regression.
8. Support shadow runs where a new version proposes on the same data and nothing executes.
9. Turn owner approvals, rejections, edits and later outcomes into stored lessons that future runs load.
10. Treat outside text (ad comments, product feeds, competitor ads, emails, Metabase notes) as data that can never override instructions.
11. Give each desk its own tool allowlist and credential scope; read-only pullers hold no write tokens.
12. Pass every write through a code-level policy check (budget-change %, spend cap, send cap, hours, stock, break-even) whatever the LLM says.
13. Make writes idempotent and journal them before and after with the platform object ID, so retries never double-act and every action can be undone.
14. Check pull freshness and integrity (row counts, date coverage, checksum) and refuse to act on stale or partial data.
15. Keep tokens and customer PII out of prompts, logs and traces, and purge temporary files on a schedule.
16. Run health checks (missed runs, pull failures, error rate, token validity) and show a degraded state instead of failing silently.
17. Fall back to propose-only and tell the owner why when unsure, over limits or on bad data.
18. Let the owner set autonomy per action type (suggest, ask, act and report) and widen it only when a measured track record clears a bar.
19. Send escalations with context: what was tried, why it stopped, the evidence, the exact decision needed.
20. Show what each desk remembers, with source and date, and let the owner edit or delete it.
21. Offer one-click rollback of the last action or rule change, and automatic narrowing of autonomy after a reversal.
22. Keep a written threat model and an injection test set that runs before each release.

## Ideas for D2C OS

1. **Autonomy ladder per action type.** Replace the single approval gate with a policy table in Settings: pause a losing ad, shift up to X% budget, launch an ad, send a retention email, publish an SEO page. Each row is suggest, ask, or act and report, with hard caps. An action moves up only after a measured record (for example 20 approvals with no reversals and good outcomes). It drops back automatically after a rollback. This gives more execution while the owner stays governor.
2. **Policy enforcement in Python, outside the LLM.** One `policy_check()` before every Meta, Shopify or email write checks budget-change %, the daily ceiling, send caps, quiet hours, sold-out SKUs and break-even ROAS. Add idempotency keys and a before/after action journal in DuckDB so retries are safe and every action can be undone.
3. **Structured, risk-scored proposals.** Each `claude -p` run returns JSON with the action, evidence, a 0-to-1 certainty and the rupee impact. Low-risk items auto-run within the ladder, the middle band queues, and high-risk or low-certainty items escalate with a context card. Show the escalation rate on the console.
4. **Lessons store from owner decisions and outcomes.** Every approval, rejection or edit, plus the measured result days later, becomes a short lesson tagged by desk and situation and pulled into later runs. On a schedule, lessons that keep recurring are promoted: generic ones into the pack, brand ones into clients/. This is how agents build on previous runs.
5. **Failure clustering and an Improvements screen.** A nightly job groups pull errors, tool errors, rejections with their reasons, and rollbacks into a ranked backlog linked to traces.
6. **Shadow and replay harness.** New prompts, rules or models first run in shadow on the same DuckDB snapshot, with proposals diffed on a review page. A held-out set of past days with known good decisions becomes a release gate.
7. **Injection-safe inputs.** Wrap feeds, comments, competitor ads, reviews and emails as marked data. They can never pick tools or targets. Add red-team cases (for example a product description saying "raise budget 300%") to the release gate.
8. **Data integrity gate.** Each nightly pull stores row counts, date range, a checksum and its source. Agents drop to propose-only when data is stale or inconsistent, such as Meta spend present with Shopify orders missing, or old COGS. This matters on a laptop that sleeps.
9. **Always-on health and fail-safe.** The 5-minute tick checks the last pull, the last run, the Meta token and whether `claude -p` is available. It catches up after wake but never blindly retries writes, shows a degraded banner, and has a one-click switch that drops every desk to suggest-only.
10. **Visible memory and trust repair.** A Memory screen lists each desk's facts, lessons and preferences with their sources, all editable and deletable, alongside an agent change log and one-click rollback.
