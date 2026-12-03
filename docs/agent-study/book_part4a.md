# Book notes: Part 4a, Chapters 9-10

Source: Michael Albada, *Building Applications with AI Agents* (O'Reilly, 2025), Ch. 9 "Validation and Measurement" and Ch. 10 "Monitoring in Production". Summary in my own words, aimed at AI Blocks D2C OS. The book's running example is an e-commerce support agent refunding a cracked mug, then multi-item orders, cancellations and address changes, which is close to our domain.

---

## Chapter 9: Validation and Measurement

### Measurement is the keystone
**Idea.** You cannot tell whether a change helps without a fixed, repeatable score. Start from "hero scenarios", the few high-priority use cases, and choose metrics that track them.
**Why.** Without it, teams fool themselves: progress from eyeballing outputs is often illusory, and regressions slip through.
**Practices.** Mix numbers (accuracy, latency, precision/recall) with qualitative signals (satisfaction). For text, exact match fails because right answers vary in wording; use semantic similarity or rubric judges. Run evals automatically whenever code, prompts or the model change, and keep one source of truth over time. Keep sampling outputs for human review, especially in high-stakes areas.

### Evals inside the lifecycle
Every new tool or workflow should ship with new eval cases. The set grows into a "living specification" of what the agent must handle. Track historical results so a gain in one place that costs a loss elsewhere is visible.

### Building and scaling eval sets
**Idea.** Each case records the full **input state** (order record, conversation so far) and the **expected final state** (tool calls with exact parameters, plus phrases the final message must contain). That makes scoring automatic. The book's case: a two-item order where only the mug is damaged; the right answer refunds only the mug's price and confirms timing. Refunding the whole order shows up as a parameter error.
**Growing the set.** Hand-written cases from domain experts paired with engineers; cases mined from production logs; model-generated variants (added ambiguity, rare phrasing, mutated passing cases) reviewed by a human; targeted stress cases via adversarial prompting, one-word counterfactual edits, and blended intents. Tag cases with failure type and coverage area. Public benchmarks only give context; domain agents need custom ones.

### Component evaluation
- **Tools.** Cover happy paths plus rare, malformed and hostile inputs. Test output, latency, resource use and error handling. Same input, same output unless randomness is intended. Mock external APIs to reproduce rare, costly edge cases. Rerun the full suite on every tool change.
- **Planning.** Run canonical workflows end to end, extract the tool calls, and compare with expected calls using **tool recall** (all needed calls made?), **tool precision** (no unneeded calls?) and **parameter accuracy** (right IDs and amounts?). Low recall means a missed action; low precision means a misread goal; parameter errors mean weak grounding. Test ambiguity, contradictions, missing fields, failed tool calls, and consistency across reruns.
- **Memory.** Verify exact storage and retrieval, now and later. Stress with duplicates and malformed entries. Measure retrieval accuracy@k. Make sure stale facts and look-alike but irrelevant items are not returned. Benchmark speed as memory grows; simulate outages and corruption.
- **Learning.** Confirm feedback actually changes rules or parameters; test on held-out and adversarial cases; simulate distribution shifts and check for "catastrophic forgetting".

### Holistic evaluation
- **End to end.** Score full journeys with tool recall, precision, parameter accuracy, phrase recall and a task-success flag; extend to latency, load and graceful degradation (fallback or escalate).
- **Consistency.** Behaviour should stay aligned across rephrasings (e.g., always ask for a photo before refunding) and not contradict earlier statements in long sessions. Use LLM judges with few-shot good/bad examples, actor-critic pairs, and human review.
- **Coherence.** Build on prior context without making the user repeat themselves; follow a goal-directed sequence; do not drop dependencies.
- **Hallucination.** Ground outputs in trusted, current data; audit the knowledge base; compare predictions with actual outcomes; use human review for high-stakes output; weigh accuracy gains against inference cost.
- **Unexpected inputs.** Malformed IDs, typos, blended intents, partial service failures. The agent should clarify, decline or escalate, never act on bad input or leak data.

### Preparing for deployment
Set explicit criteria (the book's example: at least 95% tool recall on refund and cancel cases), use checklists across tools, planning, memory, learning and integrations, and enforce with **gates** that block promotion on any regression, with human sign-off after a pilot and escalation when automated results are unclear. Plan rollout, monitor after launch, keep rollback fast.

### Chapter 9 anti-patterns
- Eyeballing outputs or gut feel instead of systematic eval.
- Static hand-made suites only: they overfit and miss the long tail.
- Narrow test cases: great offline, poor in production.
- **Metric overfitting**: chasing one score yields formulaic outputs that miss intent.
- Evaluation left to the end.
- Passing every test yet failing on out-of-distribution input (fix: keep refreshing data and inspecting by hand).
- Memory returning stale or look-alike facts; learning that forgets earlier skills.
- Proceeding with a tool call on ambiguous input instead of clarifying.

---

## Chapter 10: Monitoring in Production

### Monitoring is how you learn
**Idea.** Shipping is the halfway point. Agent failures are subtle: a tool call succeeds but feeds bad data on, a fluent answer misleads, a plan half-works. They rarely crash, so only watching reveals them.
**Practices.**
- **Failures become tests; great runs become golden paths.** Both feed a living regression corpus.
- **Separate real failures from noise** with a decision tree: meets the bar (e.g., score above 0.8)? Just watch trends. If not, rerun 3-5 times; mostly failing means a systematic bug. If not reproducible, compare variance with baseline: within bounds is normal variation (log for drift), outside is an anomaly to mitigate.
- Watch semantic signals (intent understood, right tool, fabricated content, abandonment), not just latency and errors.
- Keep agent metrics in the main observability pipeline, not a silo.
- Redact or hash personal data before logs leave the app; restrict and audit access.

**Metric taxonomy.** Infrastructure (CPU/memory, uptime, P50/P95/P99 latency); workflow (task success, tokens per workflow, tool success/failure, rate-limit hits, retries, fallbacks); output quality (tokens in/out, hallucination indicator, embedding drift); user feedback (rephrase rate, abandonment, ratings). Each metric should map to an action. Collect what detects meaningful change, not everything.

### Stacks and instrumentation
The book compares self-hostable stacks (Grafana + OpenTelemetry + Loki + Tempo; ELK; Arize Phoenix; SigNoz; Langfuse) and advises extending what you have. Instrument each step (plan, tool call, generation) as a trace span with tool name, latency, status, error, prompt version, token counts and confidence; add events for retries and fallbacks; emit JSON logs sharing trace and session IDs. Scope carefully: too much is noise, too little blocks root-cause work.

### Dashboards and alerts
Panels: tokens per agent per hour (verbosity regressions), P95 latency per tool and planning step, task success by workflow and **prompt version**, fallback rate by tool, query drift. Example alerts: hallucination rate above 5% in 30 minutes, more than three retry loops in a session, a key tool's latency up over 50%. Alerts matter because nobody watches dashboards all day.

### Patterns for shipping changes
- **Shadow mode**: the new version sees the same live inputs; outputs are logged, never served; compare behaviour.
- **Canary**: small slice gets the new version; compare by version tag; roll back fast.
- **Regression trace collection**: failed traces flow automatically into the test suite; a fix must make them pass.
- **Self-healing**: agents read their own telemetry and adapt: reroute after repeated tool failures, ask for clarification, skip optional steps when slow, defer to a human when confidence is low. Log every fallback to judge whether it helped.

### User feedback as a signal
Implicit (rephrasing, abandonment) and explicit (thumbs, ratings) feedback should be logged next to traces. Low-rated traces go into the eval set; repeated abandonment of a flow points to a planning or prompt fix.

### Distribution shifts
Inputs, terminology, APIs and the model itself change. Drift rarely errors; it shows as lower success and more fallbacks. Tools: **KS test** for continuous values (flag around statistic 0.1, p below 0.05); **KL divergence** for token or category distributions; **PSI** for categorical mixes such as tool usage (below 0.1 stable, 0.1-0.25 watch, above 0.25 act). Rules of thumb: accuracy down 5-10% over 24 hours, abandonment above 15%, retries in over 20% of sessions, embedding similarity to baseline below 0.8. Transient shifts need threshold or parsing tweaks; persistent ones (e.g., PSI above 0.25 for 48 hours) need workflow changes, validated by A/B test.

### Metric ownership
Agent output is the product, so its metrics are shared. Give each metric a clear owner (a RACI matrix), tag spans with product context (workflow ID, feature flag), and review telemetry together after launches. Do not accept "models are slow": latency usually comes from bloated prompts, needless retries and long plans.

### Chapter 10 anti-patterns
- Treating launch as done.
- Infrastructure-only monitoring that misses quiet semantic failures.
- Overreacting to normal variance, or missing real decline hidden in it.
- Agent metrics hidden in notebooks or side tabs.
- Raw personal data in logs.
- Normalising slowness until the whole product feels sluggish.
- A tool looping four times, then a vague answer, then abandonment: a product failure only traces reveal.
- Ignoring slow drift.

---

## Checks for our product

An agent system following these chapters would:

1. Keep a versioned eval set per agent (media buyer, retention, SEO, founder screens), each case holding a frozen input state (DuckDB snapshot or fixture) and an expected final state (actions with parameters, plus must-contain facts).
2. Score proposed actions with tool recall, tool precision and parameter accuracy (right ad set ID, right budget change), not only a prose grade.
3. Add eval cases in the same change that adds a tool, action type or workflow.
4. Rerun evals automatically when a prompt, skill, tool or model version changes, and block release on regression.
5. Store eval results per case over time, not just averages.
6. Include edge cases: missing Meta data for a day, stale COGS, sold-out SKU, contradictory owner rules, malformed IDs, blended requests.
7. Unit-test every puller and action tool with mocked Meta/Shopify/Metabase responses, including rate limits, partial failures and bad rows.
8. Test memory: superseded lessons or rules are never returned; retrieval accuracy@k is measured on a fixed query set.
9. Check that lesson/rule updates do not break previously passing cases.
10. Run key scenarios 3-5 times and report pass rate to separate bugs from variance.
11. Use an LLM judge with few-shot examples plus periodic owner review of sampled outputs.
12. Verify every figure and ID in an output against DuckDB before showing it.
13. Clarify, decline or escalate on ambiguous or invalid input instead of proposing an action.
14. Have written per-agent deployment criteria enforced by a release gate, with fast rollback.
15. Write a trace for every run: per step type, tool, redacted inputs, latency, tokens, status, error, prompt/skill/model version, run ID.
16. Track per-agent task success, retries, fallbacks, tool failures, tokens and duration.
17. Log owner approve/reject/edit per action, linked to the run trace.
18. Turn rejected proposals, failed runs and flagged outputs into regression cases, and save excellent runs as golden cases.
19. Alert the owner (console banner and desktop notification) on failed pulls, repeated run failures, retry loops or threshold breaches.
20. Detect drift in inputs and in the agent's action mix with PSI or KS against a rolling baseline.
21. Support shadow runs of a new prompt/model version that never reach the approval queue.
22. Fall back gracefully (last good data clearly marked stale, skip optional steps, hand to owner) and log each fallback.
23. Redact customer names, emails and phones in traces and logs.

---

## Ideas for D2C OS

1. **Action-level eval harness per desk.** `evals/<agent>/cases/*.json` with a frozen DuckDB snapshot as input and the expected actions (`pause_ad`, `shift_budget`, `send_campaign`) with parameters. Score tool recall, precision and parameter accuracy plus must-contain facts; run via `claude -p` on the subscription, 3 runs per case, report pass^k. This tests whether agents *execute the right action*, not just advise well.

2. **Approval queue as feedback and eval source.** Log every approve, reject or edit with a reason against the run trace. Rejections and heavy edits become draft regression cases (owner confirms in one click); approved actions with good outcomes become golden cases. This is how agents build on previous runs measurably.

3. **Run traces in DuckDB plus a Traces screen.** `runs` and `run_steps` tables (agent, trigger, step, tool, latency, tokens, status, error, prompt/skill/model version). Console panels: success, retries, fallbacks, tokens and duration per agent per day, split by version. DuckDB and the existing console are enough; no Grafana.

4. **Watchdog for the always-on layer.** In the 5-minute tick, check pull freshness for Meta/Shopify/Metabase, three consecutive failures, retry loops, token jumps above 50%. Raise a console banner and Windows toast so "always on" is never silently broken.

5. **Self-healing fallbacks with labels.** On repeated tool failure, use the last good snapshot and mark figures "stale since <date>", skip optional analysis, or post a "needs you" card instead of guessing. Log each fallback as a span event.

6. **Drift checks that tune autonomy.** Nightly PSI on spend mix and the agent's action mix, KS on CPM, CPA and order value, against a 28-day baseline. Past the "act" level, flag it in the morning brief and drop that agent to proposal-only until the owner reviews. Catches attribution changes, API field changes and seasonality early.

7. **Shadow mode for upgrades.** New skill pack or model runs beside the current one on the same nightly data for a few days; proposals go to a shadow table, not the approval queue; a compare page shows differences and eval scores before promotion.

8. **Deterministic grounding check.** Before a proposal reaches the owner, verify every number and entity ID against DuckDB. Mismatches block it and count toward a hallucination-rate metric and alert.

9. **Memory hygiene tests.** Fixed query set with expected lessons, retrieval accuracy@k, and tests that superseded rules (e.g., an old break-even ROAS) never come back, run in the release gate.

10. **Written release gate per agent.** Codify criteria (parameter accuracy at least 95% on budget cases, zero ungrounded figures, no golden-case regressions, pass^3 above a set line) in the release script, with owner sign-off last and one-command rollback to the previous pack.
