# Building Applications with AI Agents (Albada, 2025): Part 2 notes, chapters 4 to 6

Source: C:/aib/agent-study/book/part2_ch4-6.txt (book pages 71 to 134), read in full. Summaries are in my own words. Code in the book is LangChain/LangGraph; the patterns matter more than the library.

---

## Chapter 4: Tool use

**Key idea.** Tools are how an agent moves from talking to doing. If you want the agent to change anything in the world, a tool is what makes that change. The model picks the tool and fills in its inputs; your code runs it and hands the result back.

**Basic loop.** Bind tools, call the model, run each tool call, append results, call the model again for the answer.

### Local tools
- Code beside the agent, best for what models do badly: arithmetic, dates, units, calendars. Predictable.
- **Metadata matters as much as logic.** The model chooses tools from name, description and schema:
  - narrow, precise names (a vague name gets called when it should not be);
  - distinct descriptions that do not overlap with other tools;
  - strict input and output schemas.
- Downsides: hard to share, duplicated, needs upkeep.

### API-based tools
- Live data and outside actions. Rules: plan for outages (fallback or clear error), strong auth, respect rate limits, mask personal data, survive bad responses, keep a second provider where possible.

### Plug-in tools
- Ready-made vendor and open-source tools: fast to add, less tailored.

### Model Context Protocol (MCP)
- One standard JSON-RPC interface: servers advertise methods and schemas, any agent can call them. Write a tool once, reuse it everywhere.
- Open risks: auth, access control, injected payloads, audit logs on shared endpoints.

### Stateful tools (the safety section)
- Any tool that writes to live data can do real damage. Real case cited: an agent "optimised" a database by deleting half a production table.
- Rules:
  - Register **narrow operations** (get_user_profile, add_new_customer), never "run any SQL".
  - Read-only agents never get write or delete rights.
  - If free-form queries are truly needed: reject DROP/ALTER-style patterns, use bound parameters, and give the agent's database account the least privilege possible.
  - **Log every tool call**, and alert in real time on odd patterns such as large deletes or schema changes.
  - Guiding rule: the **principle of least power**: give only the tools needed, with tight bounds and full visibility.

### Automated tool development
- Models can draft wrappers from an API spec, test in a sandbox, fix from errors; humans review before shipping.
- Writing and running code mid-task is risky: quality, security, cost and **repeatability** (a tool rebuilt each run behaves differently each time, so it cannot be tested or audited).

### Tool use configuration and failure handling
- Tool-choice modes: auto (model decides), any/required (must call a tool), none (no tools), or pin one specific tool for a fixed, repeatable flow.
- After every model reply, check: did it call the right tools, is the JSON valid, did the tool succeed? Then:
  1. **Validate** against a schema (Pydantic/jsonschema). If a needed tool was skipped, trigger it; if JSON is bad, ask the model to fix it.
  2. **Retry smartly**: exponential backoff for transient errors; regenerate only the broken part.
  3. **Fall back**: backup model or service, ask the user, use cached data, or return a safe default.
  4. **Log everything**: prompts, tool calls, validation errors, retries, fallbacks.

---

## Chapter 5: Orchestration

**Key idea.** Orchestration is the logic that decides which steps to take, in what order, and what context each model call gets. Choose the simplest pattern that meets the need.

### Agent types (table 5-1, paraphrased)
| Type | Strength | Weakness | Best for |
|---|---|---|---|
| Reflex | instant, predictable if-then rules | no multistep reasoning | routing, simple lookups, "if X call Y" |
| ReAct | adapts step by step (think, act, observe) | slower, costlier | exploring, troubleshooting |
| Planner-executor | explicit plan, easy to debug, replan on failure, cheaper models can execute | planning overhead | complex multistep jobs |
| Query decomposition | each fact grounded in a tool result | many tool calls | fact-based questions |
| Reflection | catches errors early, can replan or roll back before irreversible steps | extra compute and latency | high-stakes work |
| Deep research | plans, decomposes, reflects, synthesises | very costly and slow, fragile to data source outages | long expert investigations |

- **Planner-executor**: the plan is a visible object; see which step failed and replan from there.
- **Reflection** (ReflAct): after each action compare current state to goal state; if output differs from expected, replan or roll back **before** anything irreversible. Financial transactions are the author's example fit.

### Tool selection (table 5-2)
- **Standard**: put all tools in the prompt and let the model choose. Simple; gets worse as tool count grows and descriptions overlap. Can add few-shot examples.
- Description checklist: descriptive name (calculate_sum, not process_numbers), one-sentence unique purpose, an example call, typed inputs with ranges, then test and refine.
- **Semantic**: embed tool descriptions, retrieve top-k for the query, model picks from that list. The author's recommended default.
- **Hierarchical**: pick a group, then a tool in it. More accurate for many similar tools but slower.

### Tool execution
- Inject facts the model cannot know (current time, location); parse inputs and ask for a fix on failure; tune timeouts and retries per tool.

### Tool topologies (simplest first)
1. **Single tool**: choose, fill inputs, run, answer. Most chatbots stop here.
2. **Parallel**: retrieve up to ~5 candidate tools, let the model keep only the needed ones, run them independently, merge results (e.g. a ticket pulls customer, orders, logs and policy at once).
3. **Chains**: steps in order, each depends on the last. **Set a maximum chain length** because errors compound.
4. **Graphs**: branches with conditions plus merge points (for example, all handlers flow into one summarise node). Cap depth and branching, unit-test every router, trace that every path reaches an end node, watch for cycles and unreachable nodes. Sketch it on paper first.
- Chain if linear; graph only to branch **and** merge.

### Context engineering
- Per call: allowed actions, current input, retrieved knowledge, past-session summaries, workflow state, earlier tool results. Include only what is relevant, structure it predictably, summarise long history, rebuild at **every** step. Author: context quality now matters more than model choice.

### Planning checklist (chapter close)
- Weigh latency vs. accuracy; count typical actions per job; judge how much the plan must change mid-run; build a test set and compare planning approaches on it; pick the simplest approach that passes.

---

## Chapter 6: Knowledge and memory

**Key idea.** Knowledge is outside facts pulled in at run time (policies, catalogues, logs). Memory is the agent's own history (past exchanges, tool outputs, state changes). Memory is the store; context engineering decides what from it reaches the model.

- LangGraph is used because it **checkpoints** state, so a long-running agent can resume exactly where it stopped.

### Context window management
- Rolling window (first in, first out) is easy but drops old facts no matter how important. Models can miss facts buried in long prompts, so put the most relevant material **near the end** of the prompt and highlight it.

### Full-text search (BM25)
- Inverted index plus BM25 ranking; inject top-k passages. Great for exact terms (SKU codes, campaign names); misses paraphrases.

### Semantic memory and vector stores
- Embed, store, search by meaning. Example chunks at 128 tokens with 16 overlap and keeps source metadata per chunk.

### RAG
- Chunk, embed, store; at run time retrieve, combine with the question, generate. Best for company rules and policies.

### Semantic experience memory
- Fixes blank-slate sessions and long tasks falling out of the window: search **past interactions** for each new input and reserve part of the context for the best matches, the rest for system message, input and recent turns.

### GraphRAG and knowledge graphs
- Plain RAG fails when answers span many documents or need theme-level summaries. GraphRAG builds entities and relationships for multi-hop reasoning.
- Build steps: collect, clean, extract entities and relations (triples), design an ontology, populate (match before create; load incrementally), validate (entity resolution), maintain.
- **Dynamic graph** risks: errors spread, heavy compute, privacy, **over-reliance**. Mitigate with automated validation, access control, human oversight.
- Long context vs. retrieval: huge windows cost more and can still miss the one key fact. Consensus is hybrid.
- Author's own caution: a graph is easy to prototype and hard to make production-ready. (Our 23 Nov Cognee test agreed: files beat graph memory 92.7% vs 68.8%.)

### Note-taking (self-notes)
- Model writes notes on the context and the question before answering; reported reasoning gains.

---

## Anti-patterns and failure modes the author warns about
1. Vague tool names and overlapping descriptions, which cause wrong tool picks, worse as the tool list grows.
2. Broad write tools ("execute any SQL"); write rights for agents that only need to read.
3. No log of tool calls, and no alert on large or destructive actions.
4. Rebuilding tools on the fly each run, which loses repeatability.
5. Trusting model output without schema checks; restarting the whole run when only one part failed.
6. No fallback when an API or model is down.
7. Long chains with no length cap; graphs with no depth cap, untested routers, cycles or dead ends.
8. Over-complex orchestration when a chain would do.
9. Dumping everything into context; burying the key fact mid-prompt.
10. FIFO memory that drops important facts; every session starting from zero.
11. Over-relying on an automated knowledge store without human oversight.

---

## Checks for our product

An agent system following these chapters would:

1. Expose each action as a narrow, named tool (pause_ad_set, set_daily_budget, draft_email) instead of one generic "call Meta API" or "run SQL" tool.
2. Give every tool a one-line unique description, typed inputs with ranges (for example budget change between -50% and +20%), and an example call.
3. Have no two tools whose descriptions overlap enough that a test prompt picks the wrong one; a selection test set exists and passes.
4. Give read-only desks (founder stock screen, SEO read-outs) no write or send tools at all.
5. Open DuckDB read-only for agent queries, with any write going through fixed, parameterised functions.
6. Log every tool call (inputs, output, error, retry, fallback, approver) in one append-only table the console can show.
7. Alert the owner in real time on unusual actions (budget jump over a set %, mass pause, bulk send).
8. Validate every `claude -p` JSON reply against a schema, ask for a repair once if it fails, and retry only the broken part.
9. Retry API pulls (Meta, Shopify, Metabase) with exponential backoff and fall back to the last good cached data, clearly marked stale.
10. Use plain code, not the model, for all maths: ROAS, break-even, COGS, margin, pacing.
11. Store each multistep job as an explicit plan object (steps, status, owner approval state) that can be inspected and resumed.
12. Check, after each executed action, the real result against the expected result, and stop or roll back if they differ.
13. Cap chain length and loop count for every agent run.
14. Checkpoint long runs so a laptop sleep or restart resumes the job instead of starting over.
15. Build each model call's context fresh from current goal, stage, relevant data and past results, with the most important facts placed last.
16. Feed each new run a short summary of the same desk's previous runs and their outcomes.
17. Keep a searchable store of past decisions and outcomes (keyword or semantic) and retrieve the best matches into context.
18. Keep brand rules and policies as retrievable documents with source labels, not pasted wholesale into every prompt.
19. Inject facts the model cannot know (current date/time in IST, data freshness, today's spend so far) into every run.
20. Keep a human approval gate on every irreversible action (spend, send, publish), with the plan shown before commit.
21. Have a test set of representative jobs used to compare orchestration or prompt changes before shipping them.

---

## Ideas for D2C OS

1. **Tool registry with tiers.** One module listing every action as a narrow function (name, description, typed schema, example) with a tier: `read`, `draft`, `act_reversible` (pause, small budget cut), `act_irreversible` (spend up, send, publish). Each desk gets only its tools. The approval queue reads the tier, so autonomy becomes a per-tier owner setting (auto-run small reversible pauses; always ask for spend increases).

2. **Action ledger plus anomaly alerts.** An append-only DuckDB table `actions(run_id, desk, tool, args_json, expected, result, status, approver, ts)`. Every tool call writes a row. A rule check flags budget changes over X%, more than N pauses in an hour, or any send over a list size, and raises a console banner (and a Windows toast). The console's Traces screen reads this table.

3. **Planner-executor runs with checkpoints.** The model first writes a plan JSON (steps, tool, expected effect, approval needed). Store it in a `plans` table, execute step by step, replan from a failed step. A laptop restart resumes the plan, serving the "always on" goal.

4. **Verify-after-act reflection step.** After any executed Meta or Shopify change, re-read the entity (status, budget) and compare with the expected value from the plan. Mismatch means stop, log, and tell the owner. For spend actions, add a pre-commit reflection: "does this still match today's goal, stock and pacing?", checked by code where possible.

5. **Schema guard for `claude -p`.** Wrap every call in a Pydantic model per output type (recommendation, ad brief, email draft, stock alert). On failure: one repair prompt with the validation error, then fall back to "no action, flagged for owner". Log both.

6. **Run memory that builds on past runs.** After each run, write a structured note (seen, decided, done, expected result and by when). The next run loads the last N notes plus BM25 matches on current entities (campaign, SKU, audience). A follow-up job fills in the real outcome, so lessons come from results. Files or DuckDB plus BM25 are enough (Cognee test: files won).

7. **Context builder with a budget.** One function per desk assembling role and tools, goal and stage, IST time and data freshness, code-computed numbers, top past-run notes and relevant brand rules, key facts last. Cap size, summarise old history, log what went in.

8. **Proactive reflex layer.** Cheap if-then triggers on the nightly and 5-minute ticks (stock below N days of cover, CPA over break-even for two days, a sale ending tomorrow, a failed pull) that start the right desk's planner run instead of waiting for the owner to ask. Reflex triggers stay in plain code; only the planning uses Claude.

9. **Resilient data pulls.** Backoff retries, a last-good-snapshot fallback per source, and a freshness flag in the console and every agent context.

10. **Routing test set.** Fixed owner requests mapped to the expected desk and tool, run before each release to catch description overlap as tools grow.
