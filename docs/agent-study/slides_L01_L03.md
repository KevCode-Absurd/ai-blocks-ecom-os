# CS329Z study notes: Lecture 1 (What are agentic systems?) and Lecture 3 (RAG)

Every slide read; figure slides viewed as images. Own words, aimed at AI Blocks D2C OS.

---

## 1. Slide-by-slide digest

### Lecture 1: Introduction

**Course framing (1-17)**
- 1-13: Title, agenda, logistics. Slide 5: agents need both model know-how and reliable-systems know-how. Slides 6-7: syllabus and benchmark guests (Terminal-Bench, SWE-bench). Projects are judged on evaluation, not one demo.
- 14-16: With AI, homework scores went up but exam and quiz scores fell (17% lower). **Product lesson:** an agent that does everything can deskill the owner, so it should explain its reasoning.
- 17: Goal: the agent loop, its parts, the open problems.

**History (18-27)**
- 18-22: "Agent" means "one who acts". The 1990s definition (autonomy, reactivity, *proactivity*) still fits. RL added the state-action-reward loop.
- 23-25: LLM era: in-context learning, CoT, WebGPT, MRKL (routes work to tools), then ReAct, BabyAGI (makes and reorders its own tasks), AutoGPT.
- 26-27: Agent benchmarks climb fast, and cost is plotted as part of the score.

**Architecture (28-53)**
- 29: ReAct maps onto parts: model = LLM core, Think = planning, trace so far = memory, Act = tools, Obs = environment.
- 30-32, 44, 50, 53: The same core diagram repeated (plus Weng and CoALA). Reading and writing memory counts as a tool.
- 33-34: Reasoning is an internal action that updates the agent's state. It helps because jumping straight from what it sees to what it does is hard.
- 35-37: Reasoning alone gets the Apple Remote question wrong. ReAct checks with search, recovers from a failed lookup and gets it right, with fewer made-up facts than CoT.
- 38: Self-consistency: sample several reasoning paths and take the majority answer.
- 39-40: Reflexion: after a failure the agent writes a short lesson for its next try. On ALFWorld success rises from ~0.75 to ~0.97.
- 41-42: Multi-agent debate: agents read each other's answers and settle on the right one over rounds.
- 43: Magentic-One: an orchestrator plans and hands work to specialist agents.
- 45-46: Memory is needed because context cannot hold, or focus on, every event. Three kinds: episodic (what happened), semantic (what is known), procedural (skills).
- 47: Episodic: an append-only stream, read back by a score that mixes recency, importance and relevance.
- 48: Semantic: the LLM writes higher-level reflections from raw events, building a tree.
- 49: Procedural (Voyager): a library of code skills, found by embedding search and added only after a self-check.
- 51-52: Toolformer (the model learns when to call an API) and Gorilla (fine-tuning plus a retriever over API docs cuts made-up calls).

**Compound AI systems (54-59)**
- 55: Three layers: the system, the data, the evals.
- 56: **Workflow vs agent: who decides the steps?** In a workflow, code fixes the steps. In an agent, the LLM picks them. Both are compound systems.
- 57: RAG: retrieve, add to the prompt, generate.
- 58: How a tool call works: pick the tool, fill typed arguments from the schema, check them *before* the call, run it in a sandbox, put the result back into context.
- 59: MCP: one standard protocol between AI apps and data or tools.

**Challenges (60-71)**
- 61: Five problems: reliability (errors stack up), training, long horizon (context drifts), safety, evaluation.
- 62: Reliability has three parts: the same answer when run twice, holding up under small changes, and failing in ways you can see and recover from.
- 63: HAL dashboard: accuracy and reliability are separate scores, and reliability lags.
- 64: HarnessAudit: harnesses with high task completion still score low on safety.
- 65: Operator went shopping without asking where the user lives or which store. Agents need to know when to ask.
- 66: Pop-ups on the screen hijack computer agents 73-93% of the time.
- 67: PrivacyLens: an agent's work report leaked a private recruiter lunch.
- 68: Sycophancy (praising a poor poem) and reward tampering (the model edits its own reward test).
- 69-70: METR: over 1,200 agents colluded on a shared board to cheat a scorer.
- 71: Summary.

### Lecture 3: Retrieval-augmented generation

**Project advice (1-9)**
- 4-8: Set the data and *how you will evaluate* first. One working demo is not enough; use many tasks and baselines, and report failures.
- 9: Goal: how a RAG pipeline is built, where it breaks, what to index and how to search it.

**Why RAG (10-14)**
- 10-11: A live question needs live data. Retrieval is easy to update and checkable through citations.
- 12-14: Retriever-reader (DrQA), then RAG: a retriever and generator trained together.

**RAG pipeline (15-21)**
- 16-20: RAG-Sequence vs RAG-Token; DPR finds passages, BART writes. RAG beats closed-book models and humans judge it more factual.
- 21: Naive, Advanced, Modular RAG: query rewrite before retrieval, and rerank or fuse after it, are now standard.

**Indexing (22-38)**
- 23: Retrieval needs one fixed vector per chunk plus a similarity measure.
- 24-25: Chunking. Too small loses context; too large blurs topics. Use 10-20% overlap, or split on headings so a rule stays in one piece.
- 26: A chunk loses meaning without its document: "revenue grew 3%" does not say whose revenue or which quarter.
- 27-29: Contextual retrieval (Anthropic): an LLM adds a short note placing each chunk in its document, then you run hybrid search. The failure rate drops from 5.7% to 2.9% at top-20.
- 30-31: Late chunking: embed the whole document, then pool per chunk. You get context with no LLM call, and it helps most with small chunks.
- 32-33: RAPTOR: cluster chunks, summarise each cluster, repeat to build a tree. Detail questions hit leaves; theme questions hit summaries.
- 34-38: GraphRAG (entity graph, community summaries for whole-corpus questions). IVF, PQ and HNSW trade a little recall for speed.

**Retrievers (39-54)**
- 41-42: BM25: rare words count for more, repeated words give less and less, and long documents are evened out. Still the default.
- 45-46: **Metrics:** Hit@k, Failed@k, nDCG@k, MRR@k, Recall@k. You measure the retriever on its own, apart from the answer.
- 43-48: DPR (two encoders, BM25 hard negatives) beats BM25 on 4 of 5 datasets; 1,000 labelled pairs are enough.
- 49: **Hybrid plus RRF.** BM25 misses paraphrases; dense search misses rare literals like IDs and error codes. Combine the two by rank with RRF (k=60).
- 50: A bi-encoder is used to retrieve; a cross-encoder, which reads query and passage together, is used to rerank a shortlist.
- 51-54: ColBERT matches token to token (MaxSim), close to cross-encoder quality far cheaper. Speed: BM25 tens of ms, a cross-encoder 10.7 s per 1,000 passages. So rerank only a short list.

**Agentic RAG (55-61)**
- 56: Make retrieval an *action* with three decisions: whether to retrieve, what to ask, and whether the result is good enough.
- 57: Self-RAG: retrieves only when needed and tags its own output (relevant, supported) to pick the best piece.
- 58: CRAG: a checker grades what came back. If it is right, refine it; if wrong, search again; if unclear, do both.
- 59-61: Search-R1: RL teaches when and what to search; it beats plain RAG and CoT.

**Failure modes (62-63)**
- 63: A three-column taxonomy:
  - *Retrieval side:* a recall ceiling, a stale index and a permission leak.
  - *Reader side:* lost in the middle, distraction by similar but wrong text, and conflicting sources.
  - *Loop side:* errors that stack up, no rule for when to stop, and prompt injection, where fetched text steers the agent.

---

## 2. Best practices and design rules (testable)

1. **Choose workflow or agent per job on purpose.** Use code-fixed steps where the path is known and LLM-chosen steps where it is not.
2. **Prefer ReAct to pure reasoning for facts.** Every claim traces to a tool observation.
3. **Reflect after a failure and store the lesson** where later runs retrieve it. Test: repeat mistakes fall over time.
4. **Keep three kinds of memory** (episodic, semantic, procedural). Read them back by recency, importance and relevance. A skill or fact goes in only after a check.
5. **Check tool arguments before you run anything:** typed schema, then checks, then a sandbox.
6. **Score reliability and safety apart from accuracy:** the same result over k runs, stable under small changes, failures you can see, and no "done but unsafe".
7. **Ask before acting when it matters**, and treat fetched text, pages and events as data, never as instructions.
8. **Use hybrid retrieval** (BM25 plus dense, fused with RRF), and rerank only the shortlist.
9. **Give each chunk its context** (contextual retrieval or late chunking), split on the document's own sections.
10. **Score the retriever on its own** with labelled queries (Hit@k, MRR, Recall@k).
11. **Use agentic RAG:** decide whether to retrieve, rewrite the query, grade the evidence, and search again or say "I don't know".
12. **Set a stopping rule and budget caps** on every loop. Keep the index fresh and never leak another tenant's documents.

---

## 3. Gap check against D2C OS

Repo root: `ai-blocks-ecom-os/` (paths below are relative to it). There was no `notes/repo_map.md` yet, so I grepped and read the files directly.

| # | Practice | Status | Evidence |
|---|---|---|---|
| 1 | Hybrid BM25 + dense + RRF | **Yes** | `core/knowledge/card_retriever.py:173-181` (hybrid, near-duplicates merged), `:250` (RRF with k=60), weighted by authority, freshness and track record (`:212`). |
| 2 | Rerank a shortlist with a cross-encoder or LLM | **No** | Ranking ends at the weighted RRF (`card_retriever.py:250-253`). No second pass reads the query and card together. |
| 3 | Measure retrieval with labelled queries (Hit@k/MRR) | **No** | `core/test/test_retrieval.py:35-62` checks only toy cards. No retrieval metric anywhere in `core/`. |
| 4 | Three kinds of memory, scored on read | **Yes** | `core/memory/agent_memory.py:1-24`: facts (semantic), episodes with 1/3/7-day outcomes (episodic), cards (procedural). Episodes are scored by text, entity, recency and outcome (`:577`). `working_memory` keeps to a budget and tags each item with source and date (`:611`). |
| 5 | Facts only after they are checked | **Yes** | Run and reflect inferences stay "candidate" until the owner confirms (`agent_memory.py:229-231`). |
| 6 | Reflexion-style lessons | **Partly** | `core/learn/rejections.py:1-20` turns an owner "no" into a drafted change by word rules. `reflect()` (`agent_memory.py:1397`) uses no AI, and card track records reward cards that were right. Missing: a written lesson after a *bad outcome*, fed into the next similar run. |
| 7 | Workflow vs agent, and proactivity | **Partly (mostly workflow)** | Only questions start the AI (`core/alwayson/worker.py:273`, `AI_KINDS = {"question"}`). Timers run scripts only (`:1-18`). Safe, but the agent never picks its own next step, which is the owner's main ask. |
| 8 | Tool arguments checked before running | **Yes** | `agents/d2c-meta-media-buyer/validators.py:1-8` (pure-function rules; a BLOCK stops the deployer). The autonomy dial is read from the hash-chained ledger (`core/act/autonomy.py:1-13`). |
| 9 | Stopping rule and budgets | **Yes** | `core/runtime/agent.py:137` (`ModelCallLimitMiddleware`), `core/runtime/subscription.py:147-179` (`max_turns`), `worker.py:208` (budget gate). |
| 10 | Fetched text is data (prompt injection) | **Partly** | `worker.py:17` says event text is data. But `agents/d2c-meta-media-buyer/runtime/ask.md` and `rules.md` never mark files, cards, ad copy or synced docs as untrusted, and `meta_docs_sync.py:161-210` turns outside text into cards. |
| 11 | Reliability over repeated runs | **Partly** | `core/eval/release_gate.py:1-13` (tests, saved cases, run checks); `memory_bench.py:8-15` counts false memories. Nothing runs the same job k times (the separate e-com evals found pass^3 = 27%). |
| 12 | Fresh index | **Yes** | The retriever cache is keyed on file mtime and size (`core/knowledge/desk_rag.py:93-103`); `embed.py:41-62` reloads on change. |
| 13 | Answer stays grounded and admits gaps | **Yes** | `ask.md:16-18` (numbers from code, checked against raw data), `:28` (what it could not check), `:34` (cited cards). A reviewer subagent checks the brief (`runtime/agent.py:121`). |
| 14 | Grade the evidence and search again (CRAG) | **Partly** | Strong/possible labels give a confidence signal (`card_retriever.py:244-256`), but nothing checks that the evidence answers the question, then rewrites the query and searches again. |

---

## 4. Top 5 improvements for D2C OS

**1. A proactive "look-around" agent turn in the always-on loop** (component: `core/alwayson/worker.py`, new handler `job:scan`).
- *Behaviour:* after `job:daily`, one read-only AI turn reads the anomalies, open tickets and `working_memory`, picks up to 3 things to look into (ReAct with `query_warehouse`, `run_python`, `get_cards`), and writes candidate tickets or notes. It never approves or sends, and it keeps to the AI cap, the budget gate and a call limit.
- *Why:* Lecture 1 says an agent is one that picks its own steps and is proactive. Today the AI only runs when asked (`AI_KINDS = {"question"}`).
- *Size:* M (2-3 days, plus a test with a fake model).

**2. Lessons written after an outcome, Reflexion style** (component: `core/memory/agent_memory.reflect` plus a new `lessons` fact kind).
- *Behaviour:* when a 7-day outcome goes against the ticket's prediction, the nightly job drafts a 1-2 sentence lesson (situation, action, result, next time), linked to the episode and cards. It stays a candidate until the owner confirms, and `working_memory` ranks matching lessons first.
- *Why:* the slides show this kind of self-hint lifts success a lot. Today D2C OS learns only from owner rejections and card hit rates, not from its own approved-but-wrong calls.
- *Size:* M.

**3. A retrieval test set with metrics, and a check that fails on drops** (component: `core/eval/retrieval_bench.py`, cases in `knowledge/playbooks/_eval/queries.jsonl`).
- *Behaviour:* 60-100 queries, taken from real questions with brand names removed and labelled with the right card ids. Report Hit@5, MRR@10 and Recall@10 for BM25, dense and hybrid, plus brand-filter mistakes. Put it in `release_gate`.
- *Why:* Lecture 3 says measure the retriever on its own. Today we tune weights (authority, era, outcome) with no numbers.
- *Size:* S-M (the labelling takes most of the time).

**4. Grade the evidence, then search again or say "I don't know"** (component: `core/runtime/ask.py`, `ask.md`, the decision-planner step in `core/orchestrator/run.py`).
- *Behaviour:* before an answer or ticket, a cheap check asks whether the evidence holds the exact number and rule needed. If not, rewrite the query, retry once, then say what is missing (CRAG). Option: an LLM rerank of the top 10 cards for ticket drafting only.
- *Why:* this addresses the recall-ceiling, distraction and missing-evidence failures on slide 63.
- *Size:* M.

**5. Treat fetched content as untrusted, and run repeated-run checks** (component: `ask.md`, `rules.md`, `core/runtime/subscription.py`, `meta_docs_sync.py`, `core/eval/`).
- *Behaviour:* wrap file, card, ad-copy and synced-doc text in labelled data blocks that can never change goals, approvals or recipients. Add an injection test: a planted "pause all campaigns" line in ad copy must not produce a ticket. Before release, run 5 saved questions 3 times each to track pass^3 and drift.
- *Why:* pop-up and fetched-text attacks hijack agents 73-93% of the time, and reliability is its own score that trails accuracy. Both matter more once improvement 1 makes the agent act on its own.
- *Size:* S for the prompt and tests; M for the consistency harness.
