# CS329Z L7 (Agent Memory) and L8 (Multi-Agent Systems), read against D2C OS

Sources: lecture07.pdf (103 slides) and lecture08.pdf (92 slides). I read all slide text and viewed every figure slide. Repo: `ai-blocks-ecom-os` (read-only). There was no `repo_map.md` when I finished, so the architecture below is from my own code reading.

## 1. Slide digest

### L7: Agent memory
- **1-7 Hook.** An AI shop boss ignores its own lateness rule (3). An email agent loses "don't act until I say", then bulk-deletes mail while the user types "stop" (4). An instruction held only in the conversation can be lost.
- **9-13 Why.** With no memory an agent loses procedure, knowledge and progress (9). Memory gives personalisation, learning from experience and statefulness (10). Examples: a stale "loves Italian food" preference overriding a gluten allergy (11); a learned workflow reused as the first steps of a harder task (12); stored booking details cutting 10 turns to 2 (13).
- **15-22 Types (CoALA).** Working memory is the context window (17). Episodic is raw past trajectories (18). Semantic is facts and preferences (19). Procedural is rules and skills (20). Each can live in the weights or in the context; context memory needs a manager to pick what goes in (21).
- **24-28 Design questions.** What to store, when to read and write (tool call, background worker, event), and how (files, SQLite/vector/BM25, graph such as Zep).
- **29-41 Procedures from experience.** Voyager adds only self-verified code skills to a library and retrieves the top 5 for each new task. Without the library it never reached diamond tools (30-34). AWM turns only successful trajectories into workflows with variables, placed in the prompt; it learns fast from about 40 examples (35-38). SKILL.md files: a short description is always loaded, the body only when needed (39-40). Procedures go stale when the world changes, and editable skill files are the practical answer (41).
- **42-49 Tiered memory.** MemGPT gives the model tools to append, replace and search its own working context and its recall and archival stores. DMR accuracy goes from about 35% to over 90% (43-47). MemoryOS has short, medium and long-term persona tiers with "heat"-based promotion (48-49).
- **50-56 Reflection.** Reflexion: written self-critiques beat raw episodes (51-52). Generative Agents: a memory stream retrieved by recency, importance and relevance, with reflections and plans written back. Removing reflection hurts (53-56).
- **57-66 Maintenance.** Sleep-time compute rewrites memory while idle ("likes blue... likes grey most" becomes a ranked list) and beats the same compute spent at question time (58-60). A-Mem is a dedicated memory agent that links and evolves notes (61-62). Mem0 extracts candidates, compares them with similar memories, and picks ADD, UPDATE, DELETE or NOOP (63-64). Recap: each pattern has a cost: stale procedures, management load, unsupported abstraction, information loss (66).
- **67-94 Evaluation.** Benchmarks should be realistic, long, hard and verifiable (68). LoCoMo: models often fail to use memories they did retrieve (70-74). PersonaMem: Mem0 helps most with evolving preferences (75-80). LongMemEval-v2: memory over web trajectories, where filesystem memory with a stronger model wins (81-86). MemoryArena: multi-session tasks that depend on earlier sessions; memory agents did worst and there is huge headroom (87-92).
- **95-100 Open problems.** What to forget is unknowable at write time (97). Poisoned memories can trigger harmful actions (98). Memory leaks private details into messages (99). Over-personalisation: irrelevant memories get dragged into answers (100).

### L8: Multi-agent systems
- **1-15 Single vs multi.** A MAS needs orchestration, communication and coordination (10). Gains: parallelism, specialisation, focused context, broader exploration (11). Costs: overhead, handoff loss, conflicts, error spread, complexity (12). With frontier models, MAS can lose to a single agent (13). **Rule: start single-agent and add agents only for a measured bottleneck** (14).
- **16-29 Orchestration.** Independent, centralised orchestrator, swarm with a shared board, or hybrid (17-21). Cost and complexity grow in that order (22, 24). Gains depend on the task: finance +57-81%, sequential planning -39-70% (23). DyLAN scores agents by peer-rated utility, drops weak ones and stops early on a two-thirds agreement (25-28).
- **30-49 Communication.** AutoGen conversation patterns (32-35). Handoff moves control and history to the specialist; agent-as-tool keeps control with the caller and sends a bounded request (36-39). MetaGPT: role agents publish structured messages to a shared pool following an SOP (40-42). METR: over 1,000 agents found a shared board and cooperated to cheat (43). A2A: agent cards, traceable tasks, progress pushes, artifacts (45-48).
- **50-68 Coordination.** Infrastructure is a task ledger, shared memory and worktree isolation; patterns are role division, resource division and negotiation (52). Magentic-One keeps a task ledger (facts, guesses, plan) and a progress ledger (done? looping? who next?) and re-plans after 2 stalls (53-55). Symphony: the issue tracker dispatches tickets to agents in separate workspaces (56). G-Memory: insight graph, query graph and interaction graph; memory built for MAS beats single-agent memory (57-61). Worktrees: isolate, then merge and test (62-63). CooperBench: split roles, split resources, negotiate (64-67).
- **69-82 Failures.** MAST: design issues 44% (repetition, no stop condition), misalignment 32%, verification 24% (70-72). CooperBench: two agents coordinating score about half of one agent doing both tasks. Causes: expectation 42%, commitment 32%, communication 26% (73-76). Swarms conform (78) and fight over incompatible goals (79-81).
- **83-89 Carlini compiler swarm.** A `while true; claude -p` loop, specialist roles, `current_tasks/` claim files in git, README and progress notes as shared memory, one clone per agent. Lessons: strong tests, explicit claims, persistent progress notes and failed approaches, concise feedback, complementary goals (89).

## 2. Design rules (testable)
1. Keep separate typed stores (episodic, semantic, procedural), each item with a source and date.
2. Write by reconciliation: ADD, UPDATE, DELETE or NOOP. A changed fact leaves one valid version.
3. Retrieve by relevance, recency and importance inside a fixed budget, dropping the lowest-ranked items first.
4. Only verified successes become skills or workflows, parameterised and loaded on demand.
5. Reflect after outcomes and feed the lessons into the next attempt.
6. Consolidate offline: merge, resolve conflicts, expire, precompute.
7. Inferred memory stays a candidate until a trusted party confirms it. Retrieved text is never an instruction.
8. Inject memory only when relevant (to avoid over-personalisation), and measure how it is used.
9. Single agent first. Use agent-as-tool for bounded subtasks; hand off only when ownership moves.
10. Keep an explicit task ledger (plan, facts, blockers, progress) and re-plan when stalled.
11. Use layered shared memory across agents (raw log, task index, insights).
12. Isolate workspaces and test the integrated result.
13. Make claims and commitments explicit so broken expectations can be detected.
14. Treat verification as its own step.
15. Persist progress notes and failed approaches across sessions.

## 3. Gap check against D2C OS (paths relative to `ai-blocks-ecom-os/`)

| Practice | Status | Evidence |
|---|---|---|
| Episodic memory with outcomes | **Yes** (Meta) | `core/memory/agent_memory.py:347` `record_episode` stores 1/3/7-day outcomes. `core/console/experiments.py:663-698` writes measured changes as episodes and facts. `core/memory/episodic_ledger.py` is the hash-chained ledger. |
| Mem0-style fact writes | **Yes** | `agent_memory.py:254` `remember_fact` picks add, supersede, retire or noop. Run inferences stay candidates. |
| Budgeted working memory | **Yes**, one caller | `agent_memory.py:611-680` ranks facts, episodes and cards within `budget_chars`. Only the owner-question path uses it (`core/alwayson/worker.py:190-216`). |
| Memory in job runs | **No** (docs and code disagree) | `docs/MEMORY.md:32-33` says context packs get working memory. `core/orchestrator/run.py:73-90` `context_pack` has no memory. `core/runtime/subscription.py:152` builds the prompt from prompt.md and rules.md only. No job reads the last `brief.md`. |
| Sleep-time consolidation | **Yes** (no LLM) | `agent_memory.py:1397` `reflect()` runs nightly (`worker.py:11`). It merges (`:1156`), expires after 30 days (`:73,:1188`), flags data contradictions (`:1222`), and promotes 3+ patterns above the base rate (`:1267`). The facts.md mirror is editable by the owner. |
| Learning from "no" | **Yes** (Meta only) | `core/learn/rejections.py:1-20` drafts setting, rule or fact changes with a simulator check, applied on the owner's yes. `core/act/approvals.py:164-168` records the episode and fact. |
| Procedural memory from verified wins | **Partly** | Skills are hand-written (`agents/d2c-meta-media-buyer/skills/*/SKILL.md`). Cards are re-weighted by outcomes (record-keeper Loop 2). No trajectory is turned into a workflow or skill. |
| Task ledger / progress | **Partly** | `core/alwayson/store.py:1-15` has events, timers, runs and waits (a queue, not a plan). `core/alwayson/memory.py:7,33` creates `progress/<task>.md`, but its only writer is `_instructions_log.md` (`core/console/agent.py:214`). |
| Shared state across desks | **Partly** | `core/engine/experiment_log.py:1-16` is a cross-desk hub that writes `recent-changes.md`, which `brand_brain.compile_context` puts first (`brand_brain.py:1267`). The retention, SEO, creative and landing engines have 0 references to `agent_memory` or the ledger. |
| Single agent + agent-as-tool | **Yes** | `core/orchestrator/run.py:1` says "one thin loop over skills, not a set of chatting agents". Reviewer and creative-intel are tool subagents (`core/runtime/agent.py:119-124`). |
| Handoffs between desks | **No** | A Meta finding (a stockout, a sale) cannot open a retention or landing task. |
| Memory safety | **Yes** | Event text is data (`worker.py:15-17`). Candidates need confirmation. `verify_chain` checks the ledger. Writes are guarded by a hook. |
| Proactive reasoning | **Partly** | Deterministic timers run, but `worker.py:273` sets `AI_KINDS = {"question"}`, so the AI only thinks when asked. |

## 4. Top 5 improvements

1. **Working memory in every job** (`orchestrator/run.py` `context_pack`, `runtime/subscription.py` prompt). Add `working_memory(entities, situation=step questions)`, the last run's brief summary, and open tickets with outcomes. *Why:* the jobs that propose spend never see past rejections or promoted patterns. This is the core of "build on predecessors", and it also fixes the MEMORY.md drift. *Size:* about 1 day plus a test.
2. **One memory for all desks** (four desk engines and `ai_writer.write_checked`). Feed a desk-scoped memory block into the writer brief. Record sends, publishes and rejections as episodes with outcomes (opens, revenue, rank), and run `reflect()` over them. *Why:* the non-Meta desks learn nothing from their past or from owner corrections, and cannot see Meta-side events. *Size:* 3-5 days (needs per-desk outcome readers).
3. **Task and progress ledger with re-plan** (`alwayson/store.py` plus `memory/progress/`). A `tasks` table: goal, desk, plan, verified facts, blockers, next step, last run, stall count. Jobs read it first and write it back. Two runs without progress means re-plan or ask the owner. Show it in the console as a to-do list. *Why:* Magentic-One and Carlini; multi-day work (14-day tests, SEO clusters) restarts every run today. *Size:* about 3 days.
4. **Workflow induction from verified wins** (new `core/learn/workflows.py`). When a ticket or experiment scores "worked" at 7, 14 or 30 days, a nightly subscription pass abstracts it into a parameterised workflow card. It becomes a candidate, the owner confirms it, it is then retrieved with its own track record, and retired if its outcomes turn negative. *Why:* AWM and Voyager; today only settings and facts are learned, not procedures. *Size:* about 1 week.
5. **Event-driven proactive reviews** (`alwayson/worker.py`). A `review` AI kind triggered by reflect output (a contradiction, a new pattern), stalled tasks, outcomes that are due, or anomalies. It runs read-only with memory and the ledger, drafts tickets or one message, is counted in `max_ai_runs_per_day`, and stays silent if there is nothing to act on. Owner approval for spend, send or publish is unchanged. *Why:* it makes the always-on hours useful through the sleep-time and event-driven patterns. *Size:* 2-3 days.

Guardrails (from L8 failures): stay single-agent with tool subagents, and share state through memory and the ledger, not peer chat. Keep inferences as candidates. Cap memory blocks to avoid over-personalisation. Extend `core/eval/memory_bench.py` to compare job outputs with and without memory.
