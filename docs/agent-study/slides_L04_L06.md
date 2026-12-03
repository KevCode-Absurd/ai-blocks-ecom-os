# CS329Z Lectures 4 and 6: tool use, design patterns, context (study notes)

Slide numbers are PDF page numbers (L04's printed footers run one ahead after page 14). Repo paths are relative to
`ai-blocks-ecom-os/`. `notes/repo_map.md` did not exist when this was written, so the gap check reads the code directly.

## 1. Slide-by-slide digest

### Lecture 4: Tool Use and Function Calling

**RAG wrap-up (1-13)**
- 4, 13: RAG fails in three places: retrieval (recall ceiling, stale index, permission leaks), reading (lost in the middle, distraction, conflicting sources) and the loop (errors compound, no stopping rule, injected text steers the agent). This is the checklist for any agent that reads data.
- 5-7: Stuffing more documents does not help. Accuracy is U-shaped by position and RAG quality flattens after 10-20 docs while recall keeps rising. Pick fewer, better items.
- 8-10: Generated citations read well (utility about 4.5/5) but precision is about 75% and recall about 52%. Cited is not the same as grounded; check citations mechanically.
- 11-12: Needle-in-a-haystack heatmaps. Retrieval from long contexts gets worse with length and depth. Long context does not replace curation.

**Why tools (14-20)**
- 15-16: Models fail at large multiplication and multi-step puzzles as size grows (accuracy falls to about zero). Exact work belongs in code.
- 17: Three gaps tools close: what models cannot compute, what they never saw (new, long-tail, private data), and what they cannot reach (APIs, live state).
- 18-20: A tool is a function interface to an outside program; the model writes the call and arguments (tool types by category, calculator example).

**Learning to call tools (21-35)**
- 22-29: Toolformer: sample candidate API calls in text, run them, and keep only those that lower the loss on the next tokens. A tool call earns its place only if it improves the answer.
- 30-31: A 6B model with tools beats GPT-3 on math and fact tasks; the gain appears only past about 775M parameters.
- 32-35: ToolkenGPT treats each tool as a learned token and fills the arguments in a separate mode. It holds up as the tool count grows to 234, where in-context listing collapses. Too many tool descriptions in a prompt hurts selection.

**Scaling to many tools (36-45)**
- 37-38: ToolLLM: 16k RapidAPI APIs, an API retriever, and a fine-tuned LLaMA. When tools are many, retrieve the right few first.
- 39: GPT-4 and Claude invent a parameter or call the wrong library; Gorilla gets it right. Tool calls hallucinate like text does.
- 40-42: Gorilla: 1,645 API docs in JSON, 16k synthetic instruction pairs. Retrieval-aware training teaches the model to use or ignore retrieved docs.
- 43-44: Grade a call by matching its syntax tree to the real API. Retrieval cuts hallucination; with a perfect retriever even plain models do well. Most of the gain is in giving the right doc.
- 45: Summary table of what each method trains and its scale (5 to 16k tools).

**Standard interfaces (46-56)**
- 47: Two ways forward: change the model to fit the tools (fine-tune), or describe tools so any model can use them (schemas at runtime). The field chose the second.
- 48-50: REST (human docs, hand-written requests), then function calling (JSON schema; the harness validates and dispatches), then MCP (one protocol, discovery at runtime). The schema is the contract.
- 51-54: MCP host, clients and servers; `tools/list` returns name, description and input schema (with enums and required fields); `tools/call` returns a content array.
- 55-56: Wrap an OpenAPI spec as MCP tools in a few lines. Keep inbound auth (who may call the server) apart from outbound auth (the server's own token).

**Evaluating tool use (57-68)**
- 58-60: BFCL grades by syntax tree, by real execution and by state across turns. It covers multiple, parallel and irrelevant calls; the right answer is sometimes "no tool fits."
- 61-62: ToolBench builds tasks from real APIs, single-tool and multi-tool.
- 63: tau-bench: agent, tools, a domain policy and a simulated user; graded on the final database state, not on the words.
- 64-65: pass^k is the chance that all k tries succeed. It falls steeply with k (gpt-4o retail from about 61% at k=1 toward 25% at k=8). One good run proves little.
- 66-67: tau-bench has grown (tau2, knowledge, voice). Failure modes: Failure modes. One call: wrong tool, made-up arguments, made-up API. A chain: skipped prerequisite, wrong order, retrying the same failing call. A conversation: breaking policy, assuming instead of asking, passing once and failing on retry.
- 68: Recap.

### Lecture 6: Agent Design Patterns and Scaffolds

**Workflows vs agents (1-12)**
- 3-6: Patterns are half-built; you adapt them.
- 9-10: The question is where control flow lives: in code (workflow) or in the model (agent). Predictability falls as agency rises.
- 11-12: Same task both ways (fixed graph vs model-tools loop). Use workflows for repeatable structure and agents for exploration. Real systems mix both.

**Workflow patterns (13-30)**
- 14-15: Anthropic's five: prompt chaining, routing, parallelization, orchestrator-workers, evaluator-optimizer.
- 16: Chaining with a gate between steps trades latency for accuracy.
- 17: Routing sends each input to the right prompt or model, and can send easy cases to a cheaper model.
- 18: Parallelization: sectioning (split independent parts) or voting (same input several times, then aggregate).
- 19: Orchestrator-workers: subtasks are decided at run time, not fixed.
- 20: Evaluator-optimizer works only if feedback can be put clearly into words and the evaluator is able to judge.
- 21-25: STORM, a Wikipedia writer, is a composition of chaining, parallel perspectives and a writer-expert loop; the outline stage matters a lot.
- 26-29: Archon searches over arrangements of generator, fuser, critic, ranker and verifier. Gains scale with the inference budget. Arrangement is a tunable choice.

**Reasoning and acting patterns (31-54)**
- 32: The agent loop (LLM, action, environment, feedback, stop). You design how it reasons, not just which tools it has.
- 33-36: ReAct: thought, then action, then observation. It beats act-only and reason-only; reasoning before acting is still standard.
- 37-40: Reflexion: turn an outcome signal into a written lesson kept in memory for the next try. Success climbs over trials, and the written reflection is what helps, not raw past trajectories.
- 41: Self-critique with no outside signal can make answers worse. Reflexion works because it uses feedback from the environment.
- 42: CRITIC: give the verifier tools (search, code, APIs). Without tools the gain mostly disappears.
- 43-46: CodeAct: actions as code (loops, variables, library calls) succeed more often in fewer turns than JSON actions.
- 47-49: ReWOO: plan all tool calls with placeholders, run them, then solve. Higher accuracy with far fewer tokens. Planning turns agent runs back into workflows.
- 50-52: LLMCompiler: a DAG of calls run in parallel with replanning; about 1.4-3.7x faster at the same accuracy.
- 53-54: Recap: plan and parallelize; workflows still organise sub-agents.

**Context management (55-75)**
- 56-58: A context manager sits between the loop and the model. Context engineering means choosing what enters the window each turn; retrieval still decays with length.
- 59: Two principles: keep context focused (history does not all need to be there) and keep continuity (goals, constraints, progress, and KV-cache reuse).
- 61: Five patterns: persistent event log, memory offloading, compaction, observation masking, context isolation.
- 62-63: OpenHands: an append-only event log; every model input is rebuilt from it; outside observers can hook in.
- 64: MemGPT: write facts to memory or files so the window can be pruned, and search them later.
- 65: Compaction: the model summarises old turns, ideally as its own agentic step.
- 66-68: Observations are about 84% of a coding agent's tokens. Masking old tool outputs matches LLM summarising on solve rate at about half the cost.
- 69-70: Isolation: sub-agents with their own windows; progressive disclosure, where skill files are loaded only when needed.
- 71-75: The patterns stack (write, select, compress, isolate); real systems use them all.

**Pi case study (76-87)**
- 77-79: Pi is a minimal harness: no sub-agents, no permission checks, no plan mode. Default tools are read, bash, edit and write; everything else is a subset of bash.
- 80-81: ReAct loop over JSON tool calls; the conversation is a tree you can branch from. Context is rebuilt from the event log as system, summary, then the messages kept after the cut.
- 82-83: No safety at all: it runs with the process's own rights. A minimal design shifts all safety onto the person running it.

## 2. Design rules these lectures teach (testable)

**Tool design**
1. One clear name, a description that says when to use it and when not, and a JSON schema with types, enums and required fields. Test: every tool has a schema, and the prompt's tool list matches the registry.
2. Fewer tools in view. Retrieve or disclose tools and docs as needed rather than listing everything. Test: count of tools visible per run.
3. Errors are instructions. A failed call returns what went wrong and the valid options, so the next call can be fixed. Test: every error string names a fix.
4. Exact work goes in code: arithmetic, statistics and money never come from the model's head (L04 15-17).
5. Writes are idempotent and verified. A repeated call must not double-act; after a write, read back the state and compare. Test: run the same write twice and get one change.
6. Never blind-retry a call that reached the target. Back off, change the input or escalate (L04 67).
7. "No tool fits" and "ask the user" are valid outcomes (BFCL irrelevance, tau-bench interaction).
8. Grade on end state and on pass^k, not on one good transcript.
9. Keep the caller's rights apart from the tool's own credentials (inbound vs outbound auth).

**Which pattern when**
- Known, repeatable steps: a workflow (chaining with gates). Uncertain subtasks: orchestrator-workers. Open exploration: an agent loop.
- Routing for mixed inputs and to send easy cases to cheap models.
- Evaluator-optimizer only with articulable criteria and a capable judge. Give the judge tools (CRITIC). Self-critique without outside signal can hurt.
- Reflexion: turn real outcomes into written lessons stored for next time.
- Plan-then-execute (ReWOO or LLMCompiler) when calls are predictable: fewer tokens, parallel calls.
- Code as action when a task needs loops or many lookups.

**Context management**
- Rebuild inputs from an append-only event log. Offload facts to memory. Mask old tool outputs before summarising (cheaper, about as good). Isolate heavy reading in sub-agents with structured returns; load skills progressively. Keep goals, constraints and progress pinned across compaction.

## 3. Gap check against D2C OS

| # | Practice | Status | Evidence |
|---|---|---|---|
| 1 | Typed tool schemas, small tool set, no shell | Yes | `core/runtime/tools.py:61-238` defines 8 typed `@tool`s; `core/runtime/agent.py:26-27` excludes shell and the general-purpose sub-agent; `core/runtime/subscription.py:170` disallows Bash and web tools. |
| 2 | Prompt tool list matches the registry | Partly (bug) | `subscription.py:153-155` lists 7 `mcp__aib__` tools but leaves out `run_python`, which `tools.py:235` always registers. The model is told about a toolset that differs from the real one. |
| 3 | Errors say how to fix the call | Yes | `tools.py:77-78` returns the valid steps in order; `:79-80` "ALREADY RUN, read the pack instead"; `:104-105` explains the read-only SQL rule; `:115-116` passes the SQL error back. |
| 4 | Exact work in code | Yes | `agents/d2c-meta-media-buyer/runtime/prompt.md:19`; `tools.py:166-179` sandboxed `run_python`; scripts produce every number. |
| 5 | Idempotent writes plus read-back | Partly | Read-back after every write: `core/act/deploy.py:17-18, 369-374` (`verified` or `readback_mismatch`), and undo at `:198-213`. Event and outbox dedupe: `core/alwayson/store.py:25-30, 41`. But `deploy.execute` (`deploy.py:322-353`) does not check for an earlier `executed` event; only the worker's caller does (`core/alwayson/worker.py:116-123`). A manual `core.act deploy` run twice, or a `duplicate_draft`, could act twice. |
| 6 | No blind retries; ignore injected suggestions | Yes | `core/act/mcp_runner.py:29-30` never repeats a call that reached Meta; `:333` tells the session not to follow `next_actions` in results. Plan limit goes back to the queue, not a retry loop: `worker.py:236-238`. |
| 7 | Policy gates outside the model | Yes | `tools.py:196-200` validators log PASS or BLOCK in a hash-chained ledger; `:223-237` `meta_write` exists only at level 2 and refuses without approval; `agent.py:138` adds a human interrupt. Stronger than tau-bench's prompt-only policy. |
| 8 | Workflow where steps are known, agent where not | Yes | `jobs.yaml` holds fixed step chains (Tier 0 scripts first), and the agent judges within them (`prompt.md:12-16`). The always-on timer jobs are pure workflows (`worker.py:3-15`). |
| 9 | Evaluator-optimizer with a tool-using judge | Partly | The reviewer sub-agent has read tools and a typed verdict (`agent.py:121-125`, CRITIC-like). It is a single pass with no re-review after fixes (`prompt.md:16`), and no check that a `revise` verdict was resolved. |
| 10 | Reflexion: outcomes become lessons used next run | Partly | Episodes get 1/3/7-day outcomes (`core/memory/agent_memory.py:765`), and nightly `reflect` promotes patterns (`worker.py:181-184`). But `working_memory` is only fed to owner questions (`worker.py:216`) and the console; the scheduled job agent (`agent.py:86-92`, `core/runtime/run.py:131-135`) never sees last week's brief, which tickets were approved or rejected, or how they turned out. |
| 11 | Observation masking and compaction | No | `query_warehouse` returns every row with no cap (`tools.py:101, 120-121`); `run_python` returns all stdout (`:179`); the prompt says to read whole packs in 400-line chunks (`prompt.md:12`). Nothing truncates old tool outputs in long weekly runs. Working memory does have a character budget (`agent_memory.py:611-615`). |
| 12 | Context isolation and progressive disclosure | Yes | Skills load on demand (`agent.py:144`); `creative-intel` and `reviewer` run in their own windows with typed returns (`agent.py:115-126`). |
| 13 | Event log as source of truth | Yes | Append-only `decision_ledger`, always-on `events`/`runs`/`outbox` (`store.py:25-47`), full transcripts (`subscription.py:186`). |
| 14 | pass^k reliability in release gating | No | `core/eval/release_gate.py:120-125` gates on saved cases and the last 7 days of run checks; nothing repeats a case k times. |
| 15 | Proactive autonomy | Partly | The always-on loop runs, but the AI fires only on `question` events (`worker.py:3-4`, `AI_KINDS` at `:274`). Timers start scripts only, so the agent never decides on its own to investigate an anomaly. |

## 4. Top 5 improvements for D2C OS

1. **Feed each job run its own history (Reflexion).** In `core/runtime/agent.py:system_prompt` (and the subscription prompt), append a "last runs" block built from `agent_memory.working_memory` plus a ledger query: last brief's tickets, the owner's approve or reject reasons, and 3/7-day outcomes of executed ones. Add a "Lessons from last run" section to the brief. Why: the lectures show written lessons from real outcomes improve each trial, and the owner wants agents that build on past runs. Size: S-M (1-2 days, mostly prompt and query, plus a test).

2. **Make execution idempotent in the action itself.** In `core/act/deploy.execute`, refuse (or return the earlier result) when the ticket already has an `executed` event, and give each connector call an idempotency key stored in `mcp_queue.json`. Why: L04's failure modes and a safe "actually execute" path need double-action to be impossible at the action layer, not only in the worker's caller. Size: S (half a day plus tests).

3. **Mask observations in long runs.** Cap `query_warehouse` and `run_python` output (for example 200 rows or 20k chars, with the full result saved to `outputs/agent/obs/<n>.csv` and a pointer returned), and add middleware that shrinks tool results older than N turns to a one-line stub. Why: observations are most of an agent's tokens, and masking roughly halves cost with no loss. That matters on a subscription plan with a daily AI cap. Size: M (2-3 days).

4. **A proactive "investigate" event for the always-on loop.** When `refresh.run` finds an anomaly or a broken step, enqueue an `investigate:<key>` event handled by a read-only planned run (ReWOO-style: plan the queries, run them in parallel, write findings and tickets as drafts), deduped through `memory/reported.md`. Why: moves from "AI only when asked" (`worker.py:274`) to an agent that notices and digs in by itself, still behind the approval gates. Size: M-L (3-5 days).

5. **Close the evaluator loop and measure pass^k.** (a) Re-run the reviewer after fixes until `pass` or 2 rounds, and block `notify_owner` while the verdict is `revise` with untraced numbers. (b) Add `--repeat k` to the eval runner and a pass^3 line in `release_gate.py`. (c) Fix the missing `run_python` in the subscription prompt's tool list. Why: evaluator-optimizer only helps when its verdict gates the output, and tau-bench shows one passing run hides flakiness. Size: M (2-3 days).
