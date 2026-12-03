# CS329Z Lectures 9 and 10: Optimization, and Terminal-Bench / Harbor

Sources: lecture09.pdf (125 pages) and lecture10.pdf (64 pages). I read all the text and the rendered figure slides. `R/` = the `ai-blocks-ecom-os` repo.

## 1. Slide-by-slide digest

### Lecture 9: Optimization (Yang, Ryan, Yang)

**Framing (p1-11)**
- p1-2: Title and admin.
- p3: On PaLM 2, "Take a deep breath..." scores 80.2% against 71.8% for "Let's think step by step". Wording moves accuracy about 8 points, so search for it rather than guess.
- p4-6: Thesis: optimization states intent through data and evals. Agenda follows.
- p7-8: Three pillars: data (rollouts, demos, feedback), the system, and a metric (pass rate, judge, cost). You need all three.
- p9: Prompt work still pays as "last mile" adaptation to your exact setting.
- p10: Optimize when you have domain evals, examples say what a prompt cannot, or there are too many parts to tune by hand.
- p11: Gains: reliability, domain fit, lower cost, learning from past runs, adapting to change.

**Context optimization: few-shot (p12-22)**
- p13-14: Few-shot = examples in context, no weight change.
- p15-18: Lu et al. 2022: example order alone swings results. Scoring orders by label entropy on an unlabelled probe set nearly matches the best order, with no labels.
- p19: Chain of thought helps, but labelled examples rarely come with written reasoning.
- p20: STaR: keep rationales that reach the right answer (hint on failures), fine-tune on them.
- p21-22: DSPy bootstrap: keep traces the metric passes, then random-search example sets on a dev set. Self-bootstrapped examples beat human reasoning (GSM8K, GPT-3.5: 24% to 64.7%).

**Context optimization: reflective (p23-69)**
- p24-25: OPRO: show past instructions with scores and ask for a better one. It finds odd winners like "deep breath".
- p26: MIPROv2: bootstrap examples, propose grounded instructions, search the combinations with a Bayesian surrogate.
- p27-34: Iris walkthrough: keep a full trace, rationale included, only when the metric passes.
- p35-47: The proposer sees a program summary, a data summary, good traces and one random "tip" (persona, high stakes, concise), and writes candidate instructions, some strange ("save the endangered iris").
- p48-63: Sample an instruction and an example set, run a minibatch, update beliefs, run a full eval now and then. Cheap, and it separates "what to say" from "what to show".
- p64: TextGrad: a written critique of the output flows back through each prompt like a gradient (77.8% to 91.9%).
- p65: GEPA: a candidate pool with per-task scores. Take a parent from the Pareto frontier, reflect on minibatch feedback, write a child, keep it only if it improves. Lineages can merge.
- p66-67: PAPILLON privacy pipeline: the prompt gains explicit strategies and the score rises from 82 to 97.6.
- p68: GEPA plus merge is best on average across six benchmarks (+13 against +5.6 for MIPROv2).
- p69: Summary. Bootstrapping and then searching examples is strong. Running the task, reflecting and writing the lesson into the prompt is strong. A Pareto-frontier pool helps.

**Weight optimization (p70-104)**
- p71-73: Recap of SFT and instruction tuning.
- p74-77: SFT for agents: fine-tune a student on a teacher's successful runs. Task diversity matters, and it keeps scaling with data.
- p78-79: FireAct. Llama-2-13B fine-tuned on GPT-4 runs beats prompted GPT-3.5.
- p80-82: RL for agents: an external verifier scores the student's outcome. Verifiability is key.
- p83-93: PPO needs four models and per-token values. GRPO drops the value model and z-scores rewards within a group.
- p94-95: DeepSeek-R1. GRPO matches or beats PPO.
- p96-103: On-policy distillation: the teacher scores every token of the student's own runs ("coaching on a game you played"). It beat RL on Qwen3 (74.4 against 67.6) for a tenth of the GPU hours.
- p104: Summary table of the three methods.

**Optimization with agents (p105-116)**
- p107-109: Darwin Gödel Machine: an archive of self-modifying agents. Both self-modification and returning to older parents were needed.
- p110-111: Meta-Harness: a meta-agent reads every past attempt (code, traces, scores) and picks the next edit. It beat hand-written harnesses.
- p112-115: Auto-research: propose, commit, run; keep or `git reset`; log to results.tsv. 15 of 83 changes were kept.
- p116: Agents optimize well, so the metric is what you must guard.

**Which strategy (p117-125)**
- p118-120: BetterTogether alternates prompts and weights. GEPA gains with hundreds of rollouts where GRPO needs ~25k. Weight tuning needs more data but keeps scaling.
- p121-122: Use context optimization for API-only models, quick reruns and costly environments. Use weights when prompting fails, to distil, or when context bloats.
- p123-125: Summary.

### Lecture 10: Evaluating agents, Terminal-Bench and Harbor (Shaw, Marten)

- p1-16: Software went from people writing rules (deductive) to ML learning them from examples (inductive). The lifecycle became objective→eval→experiment→optimize, repeated.
- p17-28: Agents and generated code are black boxes to judge empirically. Swap a regex for an LLM call and outputs, not rules, are the truth, so the evaluator is the new engineer.
- p29-37: Terminal-Bench: bash as the universal tool. Wide reach (7M+ runs).
- p38: A task is three files: the instruction, a Dockerfile, and tests with many specific asserts (watertight, volume, inertia...).
- p39-40: Harbor lets anyone build their own benchmark, with evals as the source of truth.
- p41-42: Single-turn evals against agent evals. Definitions: task, trial, benchmark, verifier, trajectory, eval harness, agent harness.
- p43: A task folder holds instruction.md, task.toml, environment/, solution/ and tests/. It does not depend on which agent runs it, and it is portable and self-contained.
- p44-46: Writing tasks: instruction and verifier must match, resist hacking, be realistic and fair. Fully specified but short and natural.
- p47-48: Environments: real services over mocks, bake in network dependencies, realistic inputs.
- p49-50: Verifiers. They classify outcomes on the final state. Think about false positives and false negatives. Each requirement in the instruction gets one check. Prefer code checks and use judges where you must. Comparison table: code graders against model graders against human graders.
- p51-53: Reward hacking: lock down the agent and run the verifier apart, on the artifacts only. A model once used a Lean kernel bug to fake a proof. The oracle should act as an agent would, not hard-code the answer.
- p54-55: Anthropic's roadmap: start early with manual tests, write unambiguous tasks, cover positive and negative cases, build a robust harness, design graders with care, read trajectories, watch for saturation, maintain the suite.
- p56-58: Eval infra must be reliable, reproducible, parallel and portable. One rollout engine serves test, train and prod.
- p59: Task QA. Tasks break in subtle ways, so run static checks, an agent judge, an oracle agent, frontier agents, cheat agents, and a judge that reads the trajectories.
- p60: CI/CD. Tasks are software and have bugs. Usage surfaces flakiness, infrastructure noise, new model behaviour, false negatives and reward hacks.
- p61: Versioning in three parts. Change the environment and you must rerun. Change the verifier and you only regrade. Change metadata and old results stay valid.
- p62-63: Keep full receipts per row (trajectory, logs, artifacts, reward). Automated evals, prod monitoring, transcript review and human studies each cover a different blind spot.

## 2. Best practices and design rules (testable)

1. **No metric, no optimization.** Every tuned job has data, a pinned system version and a metric logged per run. (L9 p8)
2. **Bootstrap examples from verified successes only.** Use outputs that passed the metric or got owner approval, never failures. (p21-34)
3. **Search, don't hand-pick.** Pick instructions and example sets by held-out score. (p26-63)
4. **Reflect in words.** Turn feedback into specific prompt edits. Keep a child only if it beats its parent on a minibatch, then the full set. (p64-65)
5. **Pareto pool.** Keep every variant that is best on some task type. (p65-68)
6. **Hill-climb with revert and a log.** (p113-114)
7. **Guard the metric.** The optimizer cannot edit the verifier or the cases, and the verifier runs in its own environment. (p116; L10 p51)
8. **One check per requirement.** Code checks first, a judge only where code cannot check. (L10 p49)
9. **Cover negative cases** where the right answer is "don't act" or "I don't know". (L10 p55)
10. **Task QA.** The oracle passes and a cheat attempt fails. (L10 p59)
11. **Version tasks and verifiers apart.** A verifier change means a regrade, an environment change a rerun. (L10 p61)
12. **Repeat trials.** Report pass@k and pass^k. (L10 p42, p56)
13. **Full receipts.** Keep the trajectory, artifacts and reward for every trial, and read them. (L10 p62)
14. **Context over weights** for subscription-only models with costly environments. (L9 p121)

## 3. Gap check against D2C OS

| # | Practice | Verdict | Evidence |
|---|---|---|---|
| 1 | Metric + data + versioned system for agent changes | **Yes (Meta) / No (other desks)** | Meta: a golden suite of 50 frozen cases labelled by what happened next (`R/core/eval/golden.py:1-15`), owner-labelled cases (`R/core/eval/cases.py:1-20`), and a promote gate that blocks on regressions (`R/core/pack/versions.py:375-381`). The retention, SEO and creative desks and `ai_writer` have no eval cases (grep finds none in `R/core/engine/retention_desk.py`). |
| 2 | Examples bootstrapped from approved or verified outcomes | **Partly** | Playbook Cards are reweighted by their real 7/14/30-day outcomes (`R/core/knowledge/card_outcomes.py:1-20`; `card_retriever.py:165-166,223`, weight 0.5-1.5). Working memory recalls similar past episodes with their outcomes (`R/core/memory/agent_memory.py:16`). But the copy writer has no examples: `WRITER_SYSTEM` (`R/core/engine/ai_writer.py:44`) sees only facts and voice, never past copy the owner approved or edited, even though edits are recorded (`R/core/eval/decision_cases.py:8,108`). |
| 3 | Instruction/prompt search scored on evals (MIPRO/GEPA) | **No** | `R/core/evals/README.md:3` promises a weekly `gepa_optimizer.py` (DSPy + GEPA), but the file does not exist. `dspy` is only an optional extra (`R/pyproject.toml:20`). Prompts and `SKILL.md` files are edited by hand (`R/docs/IMPROVING.md:28-50`). |
| 4 | Reflective feedback → proposed edit, owner-gated | **Partly** | `R/core/learn/rejections.py:1-20,130-198`: an owner's "no" plus their reason becomes a drafted change, checked on the brand's past with the simulator, and applied only after the owner accepts. But it reads the reason with regex (no model), it only moves a few numeric settings or adds rules and facts, and it never edits prompts or skills. |
| 5 | Hill-climb with revert + log | **Partly (manual)** | `core.pack replay-eval` / `promote` / `rollback` (`R/core/pack/versions.py:1-26`) shadow-replay the staged and active versions and refuse promotion on regressions. Every case run is logged (`clients/*/evals/runs.jsonl`). Nothing proposes changes automatically, so no loop runs. |
| 6 | Verifier independent of the agent; guard against reward hacking | **Yes** | The hard rules live in `agents/*/validators.py` and run as code. Golden decision labels come from later outcomes, "never by any version's rules" (`golden.py:10-13`). The plain arm of ask_bench sees only raw exports (`R/core/eval/ask_bench.py:4-9`). Run checks verify the claimed cost and numbers against the warehouse (`R/core/eval/run_checks.py:7,151`). |
| 7 | Negative / "don't act" cases | **Yes** | Golden "keep" cases where pause rules must stay quiet (`golden.py:13-15`). Memory bench has 5 questions memory cannot answer and counts false memories (`R/core/eval/memory_bench.py:1-15`). |
| 8 | Trajectory-level checks + full receipts | **Yes** | Six deterministic checks run on every trace (`run_checks.py:1-17`). Traces, ledger and per-case results are kept. The release gate counts check failures from the last 7 days (`R/core/eval/release_gate.py:1-15`). |
| 9 | Human calibration of LLM judges | **Partly** | Owner blind grades on the same six grades, a 15-item minimum and a +30% gate (`R/core/eval/owner_grades.py:1-25`). Two judges with the answer order swapped (`ask_bench.py:10,31`). Nothing measures how often the judges agree with the owner. |
| 10 | Repeated trials (pass^k) | **No** | No `trials`/`repeat`/pass^k anywhere in `R/core/eval/*.py`. Each ask-bench question is answered once per arm. |
| 11 | Task QA (oracle passes, cheat fails) + task/verifier versioning | **No** | Golden cases are frozen ("rebuild only on purpose", `golden.py:17`), but no oracle or cheat run checks each case. Cases carry no version stamp, so nothing separates a rerun from a regrade. |
| 12 | Proactive always-on loop | **Partly** | Scheduled jobs run scripts every day, and the AI runs only when a person asks (`R/core/alwayson/worker.py:3-17`, capped at `max_ai_runs_per_day`=10, `:50`). The scheduled path has no self-improvement job, such as a weekly optimizer. |

## 4. Top 5 improvements for D2C OS

1. **Approved-output example bank for `ai_writer`.** *Component:* `core/engine/ai_writer.py` plus a new `core/learn/exemplars.py`. *Behaviour:* store each email, ad or LP draft the owner approves (as is, or after an edit, which `decision_cases.py:108` already records), with its brief and facts. Use FTS5 to retrieve the 2-3 closest approved pieces for the same job and brand, and add them to the writer prompt as examples, not facts, so `brand_check` still gates every claim. For an edited approval, use the owner's final text. *Why:* verified outputs make the best examples (L9 p21-34), and the copy desks learn nothing between runs today. *Size:* S-M, 1-2 days.

2. **Eval suites for the retention, SEO and creative desks in Harbor shape.** *Component:* `clients/<brand>/evals/copy_cases.jsonl` plus a runner in `core/eval/`. *Behaviour:* each case is a brief, facts and a schema. Each requirement gets one check (no number missing from facts, approved offer only, valid schema, banned words), mostly reusing the hard rules in `ai_writer`. Add one rubric judge for on-brand quality, calibrated to owner labels. Include negative cases where facts are missing, and QA each case: a good oracle answer passes and an invented-number answer fails. *Why:* there is no optimization without a metric (L9 p8), and every task needs mapped checks and QA (L10 p49, p59). *Size:* M, 3-4 days.

3. **Build the missing GEPA-style prompt optimizer, owner-gated.** *Component:* the `core/evals/gepa_optimizer.py` the README promises, as a weekly `alwayson` job on `claude -p`. *Behaviour:* reflect on failed golden, ask-bench and copy cases. Propose edits to `runtime/*.md`, `SKILL.md` and the writer prompt. Score each edit on a minibatch, then the full set. Keep a Pareto pool across job types, and stage the best as a pack version through the existing `replay-eval` and `promote` path, which needs the owner's yes. The optimizer can never touch the case files or the validators. Cap rollouts each week. *Why:* GEPA is the most sample-efficient lever when weights are off-limits (L9 p64-68, p119-121), and the promote gate already exists. *Size:* M-L, about 1 week.

4. **LLM reflection on rejections and edits.** *Component:* `core/learn/rejections.py`. *Behaviour:* keep the regex path. For reasons it cannot match, and for owner edits to copy, a reflection pass reads the ticket, the reason or diff, and the outcome. It drafts one specific change: a prompt line, a card, a rule, or a setting within its range. The change is tested on the simulator or the case suite before it reaches the owner's accept button. Track how many drafts get accepted. *Why:* TextGrad and GEPA turn feedback written in words into prompt edits (p64-65). Today a free-text reason becomes only a note on one ticket. *Size:* S-M, 2 days.

5. **Make the metric trustworthy before optimizing against it.** *Component:* `ask_bench.py`, `owner_grades.py`, `cases.py`, `golden.py`. *Behaviour:* run k=3 trials for any arm that calls a model, and report pass@k, pass^k and the variance. Measure how often each judge agrees with the owner's grades, and flag judges that drift. Stamp each case with task, verifier and metadata versions, so a verifier change only regrades and an environment change forces a rerun. Add an oracle run and a cheat run when a case is created. *Why:* noise or a drifting judge can promote a worse version, and the optimizer in #3 will exploit a weak metric (L9 p116; L10 p42, p59-61). *Size:* M, 3 days.
