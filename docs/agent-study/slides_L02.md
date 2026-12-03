# CS329Z Lecture 2: LLMs for Builders (176 slides)

All 176 slides read (figure slides rendered and viewed). Repo: ai-blocks-ecom-os at 7391de6; no repo_map.md existed yet.

## 1. Slide-by-slide digest

**Framing (1-5).** 1 title. 2 the "LLM stack" pyramid: agents sit on top of adaptation (fine-tuning, RLHF) and engineering (pretraining, kernels). 3-5 we build at the top, but model internals explain the limits we design around. Goals: know the design choices, then how they constrain apps.

**What a language model is (6-23).**
- 6-9: an LM gives a probability to a token sequence as a product of next-token probabilities (log-sum in practice). Why it matters: every output is a sample, not a lookup.
- 10-13: generative vs discriminative. LMs are generative, so we can sample from them.
- 14-19: sampling walk-through: each step is a probability table; we need not take the top token (greedy, top-p, top-k).
- 20: temperature rescales the distribution (lower is sharper).
- 21: beam search keeps several partial paths (diagram).
- 22: pick decoding per task. Math and code want low temperature; creative work wants diversity; beam search costs more time and memory.
- 23: further reading.

**Architecture (24-91).**
- 24-32: history (n-grams, RNNs, LSTMs, 2017 Transformer); decoder-only build-up from token plus position embeddings.
- 33-49: one attention layer. Layer norm, Q/K/V projections, the causal mask (a token can only see earlier tokens), scaled softmax, weighted sum of V, output projection, residual add. Then multi-head: several Q/K/V sets, concatenated, projected.
- 50-60: stack the blocks (attention + feed-forward, each with norm and residual) N times, then the LM head and a softmax at every position.
- 61-62: attention needs O(1) sequential steps, so training parallelises on GPUs, but its cost grows O(n²) in length. Long context is expensive by design.
- 63-83: linear attention: drop the softmax, keep one running state updated per token (an RNN-like fixed memory). Much faster and leaner as length grows.
- 84 (RULER figure): but recall falls off a cliff with length. Llama2, RWKV and Mamba all drop toward 0 by 8k on needle tasks.
- 85: the context limit comes from position embeddings the model was trained on, not from the maths.
- 86-87: full attention lets every token see every earlier token, with a KV cache that grows O(n). Linear attention squeezes the past into a constant-size state, which hurts long context.
- 88-90: real models mix the two (DeltaNet with sliding-window or global layers; Kimi K3 mixes latent attention and linear attention). Adding even a few global layers lifts retrieval from 22.7 to 32.7.
- 91: why this matters for agents. Agents handle very long contexts, inference cost is a design input, and the harness should be shaped around a model's strengths and weaknesses.

**Training (92-118).**
- 92-100: the loss is next-token cross-entropy.
- 101-107: pretraining data: extraction, filters, dedup (DCLM keeps about 1.4% of the pool), domain sets, and mixes tuned on small proxy runs. 105 shows how messy raw web text is.
- 108-111: midtraining. Shift the mix toward target domains; repeating domain data in pretraining beats fine-tuning alone and forgets less.
- 112-115: post-training: instruction tuning, then RLHF. Human feedback is noisy and rewards sycophancy.
- 116: RLVR. Use a reward you can check (unit tests, exact match, system state, Lean proofs). Strong for math and code; the verifier has to be designed carefully.
- 117-118: agent-specific training (SWE-smith makes synthetic bug-fix tasks from real repos). The scaffold changes scores a lot for the same model.

**Inference (119-148).**
- 119-123: prefill (the whole prompt in parallel, compute-bound) vs decode (one token at a time, memory-bandwidth-bound). The roofline model explains why.
- 124-133: during decode, old K/V are kept and reused. That is the KV cache.
- 134-135: time to first token comes from prefill; time per output token from decode.
- 136-137: speculative decoding: a small draft model proposes, the big model verifies in one pass; best in predictable domains.
- 138: **test-time scaling.** You can buy accuracy with more inference compute.
- 139: chain-of-thought prompting fixes arithmetic errors by writing the steps out.
- 140-141: reasoning models think at length, catch their own mistakes ("wait, that's not right") and correct them.
- 142: reasoning effort levels (low, medium, max) trace a cost-vs-score curve on an agent benchmark. More effort costs more and scores higher, with diminishing returns.
- 143: some models take effort as a system-prompt setting.
- 144: how labs train effort control: a token-count penalty λ, or reward -1 for wrong answers that blow the budget, or distilling high/med/low teachers into one student.
- 145-146: repeated sampling. Coverage (pass@k) rises steadily with k, so a small model with many samples can beat a big model with one, as long as a verifier can pick the right answer (problems: coverage, then precision).
- 147-148: without a verifier, use self-consistency: sample several reasoning paths and take the majority answer. ARC accuracy rises from about 43 to 54 with 40 paths; "sample then rank" barely helps.

**LLMs for agents: structured I/O (149-159).**
- 149-150: section start. Agent parts: planning, memory, an LLM core, tools and actions, all acting on an environment.
- 151-152: compound AI systems need a **shared contract** for how parts talk to each other.
- 153-154: constrained decoding. Turn a regex or JSON schema into a state machine so the model cannot emit invalid tokens. SGLang compresses fixed runs (like `{"summary": "`) into single jumps, so structure comes nearly free and throughput rises.
- 155-156: DSPy signatures. Typed inputs and outputs (str, Optional, Literal enums) compile into a prompt with field markers and per-field format notes. The contract is declared once and validated.
- 157: for closed decisions, a classifier head on embeddings is cheaper and more reliable than free text.
- 158: "System One" models are classifiers over candidate actions, for fast decisions.
- 159: tool calling (Toolformer) is structured output: the model emits a call, the system runs it and puts the result back inline.

**Context engineering (160-173).**
- 160-161: prompt engineering is one turn; context engineering means choosing, each turn, what from docs, tools, memory, history and instructions goes into a finite window.
- 162: an agent's context holds the system prompt, message history, memories, tool results and attached files.
- 163-164: **context rot.** On aggregation tasks (OOLONG), every frontier model's score falls steadily from 8k to 128k+ tokens. Several sit near the random baseline at long lengths. Longer is worse even inside the window.
- 165: there is no single right way. Experiment.
- 166: avoid bloat in tools. A 4-tool harness (Pi) matches or beats heavier harnesses on Terminal-Bench, often at lower cost.
- 167: avoid bloat in content. Retrieve the relevant memories or files instead of loading everything (RAG next lecture).
- 168-169: **add sequentially.** Append to context; do not insert at the front or middle. That moves positions and throws away the KV/prompt cache for everything after it.
- 170: test context choices empirically with benchmarks.
- 171: compaction is a hard trade-off. Keep too much and you compact again soon; drop too much and you lose key context. Example: an agent's compaction dropped a "confirm before acting" instruction and it bulk-deleted a user's email.
- 172-173: Recursive LMs keep the huge input as a variable in a REPL and let the model call sub-LMs on slices. RLM(GPT-5-mini) scores 51% vs GPT-5's 34% at 263k tokens.

**Close (174-176).** Recap; next lecture is RAG.

## 2. Best practices and design rules (testable)

1. **Declare an output contract per LLM call** (typed fields, enums) and validate every reply in code (152, 155-156).
2. **Prefer constrained or schema-enforced decoding** over "please return JSON" plus a lenient parser, when the runtime offers it (153-154).
3. **Use classifiers or enums for closed decisions** (kill/scale/hold, intent labels), not free text (157-158).
4. **Tool arguments are structured output too.** Give tools typed schemas, not a free dict (159).
5. **Spend test-time compute where a verifier exists.** Sample N, then verify (rules, tests, state checks) and keep the best. Coverage grows with N (145-146).
6. **Without a verifier, use self-consistency.** Majority vote over several samples on short, discrete answers (147-148).
7. **Set reasoning effort per job.** Low for routine reads, high for money decisions; measure the cost/score curve (142-144).
8. **Keep context small and relevant.** Accuracy falls with length well before the window limit, so set a budget per call and retrieve instead of dumping (163-164, 167).
9. **Fewest tools that do the job.** Each tool's description is permanent context (166).
10. **Stable prefix, append-only growth.** Put static instructions first, then slow-changing memory, then the per-call data and question last. Never put changing values (dates, counts) near the top (168-169).
11. **Compaction must keep standing instructions and safety rules verbatim.** Test that they survive (171).
12. **Treat context choices as experiments.** Change one thing, run the bench, keep it only if scores rise (165, 170).
13. **For very long inputs, give the model a handle, not the text** (a file or REPL variable it can slice and query), rather than truncating (172-173).
14. **Match decoding to the task.** Low randomness for numbers and code, more for creative variety (22).

## 3. Gap check against D2C OS

Paths are relative to the ai-blocks-ecom-os repo.

| # | Practice | Status | Evidence |
|---|---|---|---|
| 1 | Output contract + code validation (rule 1) | **Partly** | `core/engine/ai_writer.py:57` asks for "only one JSON object that matches the SCHEMA", but the schema is a free-text string (`:311`). The reply goes through a lenient `parse_json` (`:106-138`) and only `isinstance(data, dict)` is checked (`:317`). There are no field, type or enum checks. A second parser lives in `core/expert/__init__.py:192`. `jsonschema` is used only for pack config files (`core/pack/contracts.py:79`, `core/memory/brand_brain.py:195`), never on model replies. |
| 2 | Constrained / enforced decoding (rule 2) | **No** | `core/models.py:451-454` calls `claude -p ... --output-format json` with no `--json-schema`, though the installed CLI supports `--json-schema <schema>` (checked with `claude --help`). Gemini paths already use `responseMimeType: application/json` (`core/console/launch_studio.py:98`). |
| 3 | Typed tool arguments (rule 4) | **Partly** | `core/runtime/tools.py:182` `draft_ticket(ticket: dict[str, Any])`: the ticket's shape lives only in SKILL.md prose. It is checked afterwards by domain validators (`:197`), which is good, but a malformed ticket costs a full turn. |
| 4 | Verifier-backed checks (rule 5) | **Yes (single sample)** | `ai_writer.write_checked` (`:300-361`) runs rules, then a model brand check, then one repair pass. `validators.run_all` gates tickets (`tools.py:197`). This is a real verifier, but only one draft is ever made. There is no best-of-N (no matches for best_of/self-consistency/majority in `core`). |
| 5 | Self-consistency on discrete calls (rule 6) | **No** | Kill/scale/hold judgements and checker verdicts are single samples. Nothing votes. |
| 6 | Effort per job (rule 7) | **No** | No `--effort` anywhere (grep). Model choice per job exists (`core/models.py:178-197`), so the hook is there; effort is not a knob. |
| 7 | Context budget + relevance ranking (rule 8) | **Yes** | `core/memory/agent_memory.py:611-616` `working_memory(budget_chars=6000)` orders core memory, then facts (ranked by overlap with the situation, `:653-657`), then similar episodes, then cards, with per-section shares (`:632-646`). One-shot calls strip settings/CLAUDE.md for a lean context (`core/models.py:403-408`: measured 2,336 down to 687 tokens). |
| 8 | Truncation vs handles (rule 13) | **Partly** | Agent runs read files just in time with offset/limit (`core/runtime/ask.py:51`, `subscription.py:154`), which is good. But one-shot paths hard-cut the head of long inputs: `core/crm/coach.py:446` slices a call transcript at `[:70000]`, which silently drops the end of long calls, often where next steps are agreed. `core/engine/creative_desk.py:1752` cuts the design guide at `[:10000]`. Neither logs what was cut. |
| 9 | Stable prefix, changing data last (rule 10) | **Mostly** | The question goes last after memory (`core/alwayson/worker.py:222-225`). The ask system prompt puts `Today is {today}` and the autonomy level on line 3 (`agents/d2c-meta-media-buyer/runtime/ask.md:3`, filled at `core/runtime/ask.py:48`), ahead of about 16 KB of static rules.md. So the cached prefix breaks at line 3 every day. It costs little today (asks are rare) but matters as the always-on loop calls more often. |
| 10 | Few tools (rule 9) | **Yes** | Ask runs get Read/Glob/Grep plus 5 MCP tools, with Bash/Write/Web disallowed (`core/runtime/ask.py:84-86`). One-shot calls get `--tools ""` (`core/models.py:452`). |
| 11 | Compaction keeps standing rules (rule 11) | **Partly / untested** | Long job runs use the Agent SDK with `max_turns` (`subscription.py:179`) and rely on its built-in compaction. rules.md is in the system prompt (`:151-152`), so it survives compaction. No test checks that approvals or "never" rules hold after a compaction in a long run. |
| 12 | Empirical context evals (rule 12) | **Yes** | `core/eval/ask_bench.py`, `memory_bench.py`, `release_gate.py`, `owner_grades.py`. |
| 13 | Decoding per task (rule 14) | **N/A for Claude** | `core/runtime/agent.py:82`: newer Claude models reject non-default temperature. Effort is the lever left. |
| 14 | Proactive AI | **Note** | `core/alwayson/worker.py:3-5`: timers start scripts only; AI runs when a person asks. Safe, but it caps proactivity. |

## 4. Top 5 improvements for D2C OS

1. **Schema-enforced JSON on every `claude -p` writer and checker call.** *Component:* `core/models.py:_claude_plan` and `complete()`, `core/engine/ai_writer.py`. *Behaviour:* add a `schema: dict | None` argument. When it is set, pass `--json-schema` (or the SDK's equivalent), read the structured result, and run `jsonschema` validation in code. On failure, send one repair message that quotes the validator's error. Move the writer's free-text SCHEMA strings to JSON Schema dicts with enums (for example `kind: claim|voice`). Then `parse_json` is only a fallback for other providers. *Why:* slides 152-156; no more silent "not JSON" drops or wrong-type fields. *Size:* M (about 8 callers).

2. **Typed `draft_ticket` (and `meta_write`) tool schemas.** *Component:* `core/runtime/tools.py:182`. *Behaviour:* replace `dict[str, Any]` with a Pydantic model or a JSON Schema built from the decision-planner ticket shape: action as an enum, entity_id, change_pct as a bounded number, why, evidence[]. Return field-level errors in the tool result. *Why:* slide 159; errors are caught at the boundary, before an owner sees a broken card. *Size:* S-M.

3. **Verifier-backed best-of-N for high-stakes drafts and votes for decisions.** *Component:* `ai_writer.write_checked`, ticket drafting in the daily/weekly review. *Behaviour:* for owner-facing creative and email copy, generate 2-3 drafts (in parallel, or one call asking for N variants). Score each with the existing rules plus brand check and keep the one with the fewest issues. For discrete calls such as kill/scale/hold or checker verdicts, sample 3 and take the majority; if they disagree, flag it "uncertain" on the card for the owner. Cap N with `trace.budget_gate`. *Why:* slides 145-148; we already own a good verifier but use it on only one sample. *Size:* M.

4. **Per-job effort setting next to model choice.** *Component:* `core/models.py` TASKS / models.yaml, `_claude_plan` argv, the `ClaudeAgentOptions` in `ask.py` and `subscription.py`. *Behaviour:* add `effort: low|medium|high|xhigh|max` per task, passed as `--effort`. Defaults: low for explain/run_reviews, high for weekly review and ticket drafting. Log it in traces and read the cost/score curve off the release-gate bench. *Why:* slides 142-144; it is the only decoding lever left on Claude and it maps to the owner's plan limits. *Size:* S.

5. **Context hygiene: stable prefix, no silent head-cuts, a compaction test.** *Component:* `agents/.../runtime/ask.md`, `core/runtime/ask.py:48`, `core/crm/coach.py:446`, `core/engine/creative_desk.py:1752`, a new test in `core/test`. *Behaviour:*
   - (a) Move `{today}`, the autonomy level and the losses note to the end of the system prompt, or into the user turn after rules.md, so the large static prefix caches across calls.
   - (b) Replace `[:N]` cuts with a shared `fit(text, budget)` helper. It keeps head and tail with a "[... X chars cut ...]" marker, or splits long transcripts into chunks and summarises each (the RLM idea). It also logs cut size in the trace.
   - (c) Add a long-run test that forces compaction and asserts that the rules.md "never" lines and the approval requirement still hold.

   *Why:* slides 163-164, 168-169 and 171 (the "confirm before acting" lost in compaction is exactly the failure that matters for spend/send/publish gates). *Size:* S for (a) and (b), M for (c).
