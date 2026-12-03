# CS329Z Lectures 13 and 15: evals, benchmarks, LLM judges (study notes for D2C OS)

Sources: lecture13.pdf (71 slides) and lecture15.pdf (88 slides). I read every slide's text and viewed every figure-heavy slide as an image. Caveats: the L15 PDF ends at slide 88 (pass@k vs pass^k). It has no slides on judge-prompt templates, harness design or Anthropic's 8-step roadmap, so those ideas here come from the slides that exist. The text layer of L15 s72-74 repeats Agent-as-a-Judge captions by mistake; the figures show the real content. The "4-tuple" maps to the slides as problem statement + environment + verification (L13 s32-36), plus the protocol's termination and budget rules (s37).

---

## 1. Slide-by-slide digest

### Lecture 13: Evaluation Fundamentals & Benchmark Design

**What a benchmark is (s1-24)**
- s1-4: Roadmap. Nothing taught so far (frameworks, memory, optimisation) counts unless you can measure whether it helped.
- s5-10: Loss is not task skill. Classic eval is response = LM(prompt) scored against gold (SQuAD, MultiNLI, T5), bundled into suites (GLUE, MMLU, HELM).
- s11-17: Evals moved through exams, chat, safety and agents. Exam sets keep saturating (MMLU, MMLU-Pro, GPQA, HLE), so each needs a harder, cleaner successor.
- s18-23: Chat evals use win rate/Elo (AlpacaEval, Arena; length control raises Arena correlation to 0.98). Safety evals (HarmBench, AIR-Bench) measure refusals by risk type.
- s24: A benchmark is prompts plus a metric, in many shapes.

**Why benchmarks matter (s25-28)**
- s26-27: Benchmarks give measurement, direction and a common language ("+5 on X").
- s28: Goodhart's law: a measure that becomes a target stops measuring. Grade on length and you get long essays.

**Agent benchmarks: task + protocol (s29-50)**
- s30-31: Agent evals differ on every axis: the input is a task plus an environment, the interaction is many action/observation turns, and the output is a trajectory plus a changed state. The verifier reads the final state and, optionally, the trajectory.
- s32-33: Benchmark = task formulation (problem statement, environment, verification) + evaluation protocol.
- s34-35: Problem statements range from fully specified (WebShop) to bare goals (CodeClash), and Tau-bench reveals the goal through a simulated user. Environments range from text games to a full VM. The initial assets must be stated.
- s36: Verification is a 2x2: binary or continuous, against a fixed reference or relative to others (unit tests, state checks, partial credit, net worth, Elo).
- s37: The protocol sets attempts per task, how a rollout ends (turns, wall clock, budget, or the agent stopping), model settings, the harness, tools and internet, aggregation, and which costs are reported. This is where the stopping criteria live.
- s38-50: Case studies, from TextWorld and WebShop through SWE-bench, WebArena, Tau-bench (policy + simulated user, graded on final DB state), Terminal-Bench, OSWorld, CodeClash, BrowseComp, VendingBench (a business run over days, scored by net worth) and AIRS-bench. VendingBench plus Tau-bench is the closest model for D2C OS.

**What makes a benchmark good (s51-62)**
- s52-53: Seven properties pull against each other: challenging, natural, discriminative, easy to run, easy to verify, interpretable, durable. Benchmarks are living software that says what a system can and cannot do.
- s54-56: Challenging: stay in the window between launch and saturation. Natural: real requests, not puzzles. Discriminative: scores bunched at 89-92 say nothing, a spread does.
- s57-58: Easy to run means one script with config on the CLI. Easy to verify is the hard one: on open tasks, LLM judges favour length and their own style, live metrics are slow, and heuristics are sparse.
- s59-60: Interpretable: the trajectory shows the failing step. Durable: private splits, refreshed tasks, robust graders.
- s61-62: Lifecycle (propose, adapt, saturate, replace) and a checklist.

**Trustworthy scores (s63-71)**
- s64-66: Fair and reproducible: match the protocol (scaffold, budgets, settings, attempts, access) and pin versions. The chart shows the same model scoring 48%, 61% and 72% as scaffolding and best-of-5 change.
- s67: Transparent: report CI, cost per task, tokens and steps. A 70% vs 67% gap inside ±4-6% error bars, at 3x the cost, is not a win.
- s68: Honest: don't tune on the test set, don't cherry-pick the best of 10 runs, ship the system you measured.
- s69-71: Checklist and summary. No single eval is enough, so track several.

### Lecture 15: LLM-as-Judge & Evaluation Infrastructure

**Motivation (s1-11)**
- s4-7: Verify with code where you can (answer == gold, tests pass, order in DB). Many tasks have no single right output, though, and code misses quality, partial credit, alternative answers and process.
- s8: Graders have their own confusion matrix: a false negative when Opus 4.5 beat the tau2-bench grader's expected answer, a false positive when SWE-bench patches pass the registered tests but break others.
- s9-11: Nondeterminism. With 2/5 passes, the average hides coin-flip behaviour, "at least once" hides luck, and "every time" hides near misses.

**Grader types (s12-23)**
- s13: Code is cheap, fast and reliable but has no nuance. Humans are slow and expensive but high-nuance. LLM judges are fast and nuanced but only partly reliable. Each can read the final state, the trajectory, or both.
- s14-16: Code graders (regex, fail-to-pass/pass-to-pass tests, state checks, tool-call checks) are prescriptive and static, and anything untested counts as a pass.
- s17-19: Human graders (expert, crowd, pairwise, live use) are the gold standard but costly. They disagree with each other (report inter-annotator agreement) and can't be rerun exactly.
- s20-21: LLM judge formats: reference match, 1-10 rubric, pairwise, and assertions ("is this claim about the output true?"). The amount of judgment asked runs from "does it match" to open preference.
- s22-23: Judges inherit flaws from both sides: nondeterministic, biased and needing calibration. Combine graders: code where possible, an LLM where needed, humans sparingly. Aggregate as all-must-pass, weighted, or human-spot-checked.

**LLM-as-judge history (s24-68)**
- s25: Three phases: replace NLP metrics, match human preference, judge actions.
- s27-32: G-Eval (criteria, then evaluation steps, then a probability-weighted 1-5 score; 0.514 Spearman, but it favours LLM text) and GPTScore (describing the task and aspect makes scores more reliable).
- s33-35: The same questionnaire given to an LLM and to expert teachers produces matching rankings, but the LLM is more lenient. That matches the owner's own finding that "judges too lenient".
- s36-44: RLHF (Christiano, Learning to Summarize, InstructGPT): a judge learned from human comparisons can both score and reward.
- s45-48: MT-Bench/Arena tested three formats (pairwise, single grade, reference-guided). GPT-4 agrees with humans more than 80% of the time, about the human-to-human rate, but shows position, verbosity and self-preference bias: Claude-v1 picked the first answer 75% of the time.
- s49-51: Prometheus: a 13B judge trained on rubric + reference reaches 0.897 Pearson with humans. Rubric and reference answer inputs matter.
- s52-55: Pointwise rates each answer, pairwise picks one. Phase 3 judges actions and environments, not text.
- s56-59: WebVoyager: a GPT-4V judge reads the screenshot trajectory, agrees with humans 85.3% (kappa 0.70), and agreement rises as it sees more of the trajectory (k=1 gives 0.51, full gives 0.70). Some sites differ by more than 10 points.
- s60-63: Autonomous evaluation: VLM evaluators reach 74-93% agreement with oracle checks. Used as a reward with Reflexion-style retries, they improve WebArena by 29% relative.
- s64-66: Agent-as-a-Judge: a judge that explores the workspace gets about 90% agreement with experts vs about 70% for a plain LLM judge, at about 97% less cost.
- s67-68: Recap. Good enough to train with, but off by more than 10 points on some slices.

**Bias and validation (s69-82)**
- s71-74: Wang et al. found that swapping answer order flips verdicts (Vicuna's win rate swings between 2.5% and 82.5% depending on order). Three fixes: multiple evidence calibration (reason before scoring, sample k times), balanced position calibration (score both orders and average), and human-in-the-loop for the most uncertain cases (by entropy). Accuracy goes from 52.7% to 62.5%, and to 73.8% with 20% human review.
- s75-78: Length-controlled AlpacaEval regresses out the length difference. Gameability falls from 26% to 10% and Arena correlation rises from 0.94 to 0.98.
- s79-81: AutoMetrics: fewer than 100 human labels, candidate metrics plus generated judge criteria, and a regression to choose weights. Kendall correlation with humans is 33% better than a single LLM judge.
- s82: Biases are systematic (they lean the same way every time), so adding more samples does not cancel them. Calibrate against a small set of human labels from your own task.

**Nondeterminism (s83-88)**
- s85: pass@k is the chance at least one of k tries succeeds (unbiased estimator from n trials and c passes).
- s86: pass^k is the chance all k tries succeed, computed as C(c,k)/C(n,k).
- s87: Two agents with the same 50% average: A (coin flip) has pass@2 83% and pass^2 17%, while B (deterministic) has 50%/50%.
- s88: Use pass@k when a checker can pick the winner. Use pass^k when every attempt reaches a user or changes the world (purchases, emails). Always report k and n.

---

## 2. Best practices and design rules (testable)

1. **Every case defines all four parts:** request, environment (frozen snapshot + date), stopping rule (turns, wall clock, $), scorer. The schema rejects a case missing any of them.
2. **Code graders first.** Anything deterministic (numbers vs warehouse, offer exists, caps held, one ticket per entity) is checked by code. LLM judges handle only quality, insight and voice.
3. **Explicit aggregation:** all must-pass code checks AND judge ≥ pass line. Never blend these into one average.
4. **Grade state and trajectory:** what changed (tickets, sent flags, rows) as well as the text.
5. **Assertions before the score:** yes/no checkable claims, then reasoning, then a 1-10 grade.
6. **Position bias:** judge both orders. A win counts only when both agree. Report the conflict rate.
7. **Length bias:** instruct the judge against it and log lengths so you can check.
8. **Agent-as-judge:** the judge may query the data to verify numbers.
9. **Calibrate against owner labels:** 30-100 owner-graded items, with agreement, kappa and grade gap tracked per judge. A judge below threshold gates nothing.
10. **pass^k for acting agents:** n≥3 runs per case, reporting pass^k and pass@k with k and n stated.
11. **Report CI, cost and turns.** A gap inside the error bars is not a win.
12. **Held-out split:** never tune prompts or rules on it, and refresh it over time.
13. **Pinned versions:** model id, pack hash, snapshot and judge-prompt hash stored with each result.
14. **Regression gate:** block promotion if a must-pass case newly fails or the judged score drops beyond noise.

---

## 3. Gap check against D2C OS (ai-blocks-ecom-os)

| Practice | Status | Evidence |
|---|---|---|
| Release/regression gate exists | **Yes** | `core/eval/release_gate.py:1-14` (unit tests + saved cases + 7-day run checks, code fingerprint `:39-49`). `core/pack/bundle.py:410-413` refuses to bundle without a pass. `core/pack/versions.py:297-298,375` shadow replay + golden must-pass. `cases.py:297-298` flags newly failing cases. |
| Code graders before model graders | **Yes (Meta); partly elsewhere** | `golden.py:1-16` (50 no-cost cases). `run_checks.py:1-12` (grounded_numbers, under_budget, guardrails_held). `ai_writer.py:12-17` runs hard rules, then a model brand_check, but retention/SEO copy has no saved eval cases in `core/eval/`. |
| All four tuple parts per case | **Partly** | Rule cases hold the request and environment (`cases.py:197`) and a scorer (`:251-272`). Ask-bench has a question, snapshot and judges (`ask_bench.py:1-11`) but no per-case turn or $ limit. `max_turns` is only a runtime flag (`core/runtime/subscription.py:147,179`). |
| Labels from reality | **Yes** | `cases.py:14` ("Nothing is labelled by a model"). `decision_cases.py:1-13` (every owner approve/reject/edit becomes a case). `golden.py:11-15` (labelled by what happened next). |
| Position-bias control | **Partly** | `ask_bench.py:237-241` swaps the order only for the second judge, so model and position are confounded. No conflict rate (`ask_bench_report.py:69-71` just counts winners). |
| Length control | **Partly** | Instruction only (`ask_bench.py:137-138`). Lengths are not logged. |
| Agent-as-judge | **Yes** | Judges get Read/Grep/Bash on the snapshot and must spot-check numbers (`ask_bench.py:135-137,244,247`). |
| Owner rubric (1-10 + yes/no + pass line 7) | **Partly/no** | Six 1-10 grades (`owner_grades.py:26`, `ask_bench.py:148-154`). No yes/no assertions, and no pass line of 7 anywhere in `core/eval`. The gate is a +30% lift over plain Claude (`owner_grades.py:24-25,182`). |
| Judge calibrated vs owner | **No** | Owner grades (`owner_grades.py:152-192`) and Claude judges (`ask_bench.py:237-250`) sit side by side, but no agreement, kappa or gap is computed (no match for agree/kappa/calibrat in `core/eval`). |
| pass^k / repeated trials | **No** | One answer per arm per question (`ask_bench.py:230-235`). No pass^k or pass@k code anywhere. |
| Transparency | **Partly** | Version hashes (`cases.py:70-89`), metered cost, gate log. Bench means have no CI or cost per answer (`ask_bench_report.py:95`). |
| Advertised eval infra | **No** | `core/evals/README.md` lists promptfoo, blind_arena_app.py and gepa_optimizer.py. None of them exist. |

Overall: the Meta desk has an unusually strong code-graded eval layer: golden suite, ledger cases, run checks, shadow replay and release gate. The weak parts are all on the LLM-judged side: no calibration, no reliability measurement, the owner's own rubric shape is not encoded, and the retention and SEO desks have no evals.

---

## 4. Top 5 improvements for D2C OS

1. **Judge calibration report** (new `core/eval/judge_calibration.py` + an Evals-tab card). For every owner-graded ask-bench item, compare each Claude judge with the owner: agreement on "≥7 pass", Cohen's kappa, mean absolute gap per grade, and the lenience offset. A judge can gate only once kappa ≥ 0.6 on 30+ items. Why: s22, s33-35, s82. The owner already found the judges lenient. Size: S (~150 lines; the data already exists).

2. **Owner rubric in code: yes/no assertions + 1-10 + pass line 7** (`ask_bench.judge_prompt`, `owner_grades`, gate). Each grade gets 2-3 assertions (on brand? every number traceable? ranked by rupees? actionable today?). A pass means all must-pass assertions are yes and overall ≥7. Keep the +30% lift as secondary. Why: s20, s23, and the owner's standing rule. Size: S-M.

3. **pass^k reliability runs** (`ask_bench.py` + a decision-day replay). Run each case n=3-5 times and report pass@1, pass^3, score variance and cost, stating n and k. Gate anything that spends, sends or publishes on pass^k. Why: s9-10, s85-88. Owner trust depends on consistency. Size: M (mostly subscription time; run nightly on a small fixed set).

4. **Bias-controlled judging** (`ask_bench.judge`, report). Each judge sees both orders, a win needs both orders to agree, and the conflict rate and win rate by length bucket are reported. Why: s47-48, s71-78. Today model and position are confounded. Size: S.

5. **Four-part cases for the retention, SEO and copy desks + a true README** (`cases.py` schema, `copy_cases` seeded from owner edits and rejections of `ai_writer` drafts, the way `decision_cases` does for tickets). Each case stores the request, the snapshot (facts, brand-brain hash, date), the stop rule and the scorer (the `ai_writer.check` hard rules + a calibrated judge for voice and insight). Add them to the release gate and rewrite `core/evals/README.md`. Why: s32-37, s13-16, s60. Today a writer-prompt change ships with no regression signal. Size: M.
