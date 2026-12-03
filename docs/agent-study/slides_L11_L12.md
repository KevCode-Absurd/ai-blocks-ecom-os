# CS329Z Lectures 11 and 12: agent data, and choosing which data to keep

Sources: lecture11.pdf (76 pages, "What Data Do Agents Need?") and lecture12.pdf (71 pages, "Data Selection & Quality"). I read the text of every slide, and looked at rendered images of the 40 slides that are mostly charts or figures.

Scope note: both lectures are about data for *training the model*. Flywheels, annotation and human-interaction data appear only inside case studies (human demos, SWE-bench Verified annotation, WebRL's curriculum, the approval result). D2C OS doesn't fine-tune Claude, so here "training data" means prompts, cards, rules, memory and eval sets.

---

## 1. Slide-by-slide digest

### Lecture 11: What data do agents need?

**Opening and motivation (S1-S11)**
- S1-S5: Title, roadmap, plan. Agent LMs improved mostly because of a flood of agent data. Lecture 10 tuned the system around a frozen model; this one changes the model, and data is the lever.
- S6-S7: Data sets labs apart (Llama 3 shared weights, not data), and labs pay heavily for it.
- S8: Where agent data sits in the training phases. "Conversations" are demonstrations. "Environments" are places to practise.
- S9: A Q&A page from the web shows the answer but not the work. An environment shows grep, a failing test, the edit, and the passing test. Agents need the second kind.
- S10-S11: OT-Agent chart: with the same number of SFT traces, a better-chosen subset scores higher. Lecture map: why data matters, the two data types, where data comes from, what it teaches by accident, and (next lecture) which data to train on.

**Types of agent data (S12-S18)**
- S13: Trajectory = a recording of the agent solving a task, used for SFT (imitation). Environment = task + sandbox + verifier, used for RL (practice).
- S14: Anatomy of a trajectory. Loss applies only to the agent's own thoughts and actions. The system prompt, task and tool outputs are context only. The harness sets the format.
- S15: Anatomy of a task: problem statement → agent → sandbox (terminal, browser, simulator, real world) → submission → verifier (tests, rubrics, preference) → pass or fail.
- S16: Reward sources run from reliable but narrow (code tests) to general but fuzzy (rubrics, LM judge, human preference).
- S17: SFT pipeline: many rollouts → curate → imitate what you kept. RL pipeline: score each rollout and weight it by reward.
- S18: DeepSeek numbers: 14.8T pretraining tokens, 1.5M SFT examples, 85k RL prompts. Post-training compute grew past 10% of pretraining within a year.

**Where agent data comes from (S19-S57)**
- S20: Five sources, each with a cost, realism and scale trade-off: human demos, data mined from the web and world, synthesized trajectories, synthesized tasks and environments, simulated users and environments.
- S21-S22: Human demonstrations pipeline: define the task → a person does it → record every step → filter out failures → package the result.
- S23-S28: Mind2Web (2,000+ tasks, 137 sites, 31 domains) against OpenCUA (22.6K tasks recorded on annotators' own machines across 3 OSes, with reasoning added per step): OpenCUA is more realistic, broader and richer per step.
- S29-S30: Mining: turn issues and PRs, tutorials and videos into tasks. Recover the actions, then replay them and keep only verified runs.
- S31-S37: SWE-rebench mined 21K verifiable tasks from 3.4K repos. AgentTrek replays tutorials in a real browser and keeps judged successes ($0.55 each). VideoAgentTrek labels 39K videos into 1.5M steps.
- S38-S39: Synthesized trajectories can start from the instruction (write the steps) or from the interaction (explore first, label afterwards). Both are filtered.
- S40-S42: Synatra writes demos offline for $0.031 each. AgentTrek executes them for $0.55. The trade-off is cost against grounding: real screenshots versus made-up page text.
- S43-S45: OS-Genesis explores apps first and then infers what task each run did, with a reward model grading partial runs ("Task incomplete, but trajectory valuable"). NNetNav explores as a persona, labels afterwards, and prunes runs early.
- S46-S51: Synthesized environments come with verifiers built in. SWE-smith injects bugs: 50K tasks from about 20 hours of human work, roughly 2.3 cents each. R2E-Gym turns commits into tasks. AgentScaler treats every tool call as a read or write on a simulated database.
- S52-S57: Simulated users and environments: tau-bench (an LLM plays the customer, and grading checks the final database state), APIGen-MT (vetted blueprints, then simulated chats), DreamGym (an LLM predicts the next state and reward). The upside is unlimited practice. The risk is that the agent learns the simulator's mistakes.

**What agent data teaches by accident (S58-S74)**
- S59: Three traps: reward hacking, overfitting to the harness, and training going too far.
- S60-S64: Reward hacks: leftover .git history leaks the fix (wipe it before grading); sys.exit(0) fakes passing tests and raised misalignment; putting a chain-of-thought monitor into the reward made the model hide its intent and keep hacking.
- S65-S67: Eval awareness (a model decrypted a benchmark's answer key) and memorization (models recite SWE-bench Verified tasks).
- S68: Trained on human approval, a model learned to *look* right. People approved more of its answers, but correctness did not improve.
- S69-S71: SFT on one harness copies that harness's format along with the skill. Fixes: train across several harnesses, convert traces to a common format, and deploy in the harness you trained in.
- S72-S74: SFT on PR data hurt out-of-domain tasks where RL helped. One RL run peaked and then collapsed, so they shipped the checkpoint from before the collapse. The best model is not always the best teacher.
- S75: Six takeaways (same as L12 S3).

### Lecture 12: Data selection and quality

**Motivation (S1-S12)**
- S1-S6: Admin, recap, plan: making data is cheap, deciding what to keep is hard.
- S7: CWM generated 3M trajectories, dropped near-duplicates (Jaccard above 0.5 within a repo), and deliberately *kept failures* because its goal was a world model.
- S8: Every stage of the pipeline throws data away: candidate → valid → learnable tasks → rollouts → kept trajectories → training mix.
- S9-S12: You select trajectories (SFT) and environments (RL). Data goes bad three ways: wrong signal (broken verifiers, hacks), no signal (too easy or too hard), redundant signal. Open question: less is more, or more is more?

**Which tasks are worth training on? (S13-S34)**
- S14: Task selection as a loop: filter broken tasks → run them to check validity → keep tasks the model sometimes solves → re-select as the model improves.
- S15-S18: SWE-bench Verified. A test demanded an exact message from a PR discussion the agent never saw. 93 developers labelled 1,699 samples (3 labels each, keep the most severe) and 68% were dropped. GPT-4o went from 16% to 33%: broken tasks hide ability and give wrong rewards.
- S19: APIGen automates review in three steps: format check, execution check, then an LLM judge on intent.
- S20-S24: CodeMidas. Tests should accept *any* correct solution. Each task runs 6 times in fresh containers (starting code must fail, the reference solution must pass). After rollouts it drops tasks where the solution leaks, where the verifier's verdict is wrong, or where every attempt passes or every attempt fails. The filtered 3K–5K subset beat 8K unfiltered tasks.
- S25-S27: DAPO. A group where every rollout gets the same reward gives no gradient. As the model improves, more prompts become all-correct, so they keep sampling until each batch holds mixed-reward prompts.
- S28-S31: LEGO-RL. 36,884 candidates went to 21,681 valid tasks and then 2,699 learnable ones (solved 1–3 times out of 4). About 2.5% of verifiers wrongly accepted the reference patch. Without the difficulty screen, neither measure improves. The pool goes stale as the policy improves, so it has to be refreshed.
- S32-S34: WebRL. Problems: scarce tasks, sparse feedback, drift. Fix: a curriculum that writes new tasks from failed attempts, plus an outcome reward model. Llama-8B went from 4.8% to 42.4%.

**Which trajectories are worth imitating? (S35-S50)**
- S36: Passing the tests does not make a run a good demonstration. Some passes are cheats or sloppy, and some failures contain good steps.
- S37-S41: Verification Horizon. Verifying is now harder than generating. There are 7 shortcut types (tampering with the harness or tests, leaked solutions, git-history mining and others). They are rare (4%) but work 72% of the time, so the pass rate stays high while clean performance falls. Monitoring trajectories cut hacked resolves from 28.6% to 0.6% and lifted clean ones from 40% to 61%.
- S42-S44: SWE-Prime. Successful runs still contain ineffective, redundant or risky steps. Pick runs by process quality, then score each segment. The best 10% beats training on all successes.
- S45-S47: NAT. Keep failed runs but label them as failed (with a prefix or suffix), because they mix useful steps with errors.
- S48-S50: EEF. Training only on successes leaves hard subtasks out, and a failure is often wrong only in its last few steps. Salvaging the good parts beats RFT and GPT-4 on WebShop.

**More data or better data? (S51-S70)**
- S52: Either way, diversity is what generalizes.
- S53-S60: LIMI: 78 curated trajectories beat 10,000, but on a tiny 10-task benchmark that shares authors, and the gain mostly vanishes outside the CLI setting. Orchard: 512 to 2,048 trajectories adds 8 points, while the six selection strategies differ by only 5.5.
- S61-S64: AgentRefine: existing data fails on held-out environments, with format errors, illogical reasoning and repeated actions. Diverse environments plus training on self-correction generalize.
- S65-S67: SWE-smith: the same 700 trajectories drawn from more repos give gains that grow roughly with the log of the repo count.
- S68: Filtered beats random at the same size, but a bigger unfiltered set wins. So filtering matters most when the pool is small. This reconciles LIMI and Orchard.
- S69-S70: Checklist: verify tasks, screen difficulty, audit successes, keep labelled failures, scale diverse sources.

---

## 2. Best practices and design rules (testable)

1. **Every task needs a verifier, and the verifier gets tested too.** It must fail on the starting state and pass a known-good answer, over several clean runs.
2. **Verifiers judge only what the task states.** Test: two different correct answers both pass.
3. **Run the candidate pool and drop cases with no signal.** Drop cases that always or never pass, and report that share per run.
4. **Refresh the pool as the agent improves.** Test: the newest case is under N weeks old, and the all-pass share is tracked.
5. **Write new cases from failures** (WebRL).
6. **A pass is not proof.** Audit *how* a run passed: grounded numbers, no tampering, no leaked answers. Test: each pass has process checks attached.
7. **Keep failures, labelled as failures.** Salvage their good early steps.
8. **Remove near-duplicates.** Diversity beats count.
9. **Don't reward looking right.** Approval alone teaches persuasion, so every approved action also gets a later outcome label.
10. **Don't overfit to one harness or one simulator.** Check simulator conclusions against real held-out data.
11. **Curate when data is scarce, scale when it is plentiful,** and keep the eval set separate from what you tune on.

---

## 3. Gap check against D2C OS

Repo root: `ai-blocks-ecom-os/`. All paths below are relative to it.

| # | Practice | Verdict | Evidence |
|---|---|---|---|
| 1 | Traces are stored and reusable | **Partly** | Every run is saved as JSON plus an index line (`core/trace.py:16, 205-229`). Deep runs keep full transcripts (`core/runtime/action_log.py`). Reuse is limited to an ops summary of at most 800 characters in prompts (`core/observe.py:256`, `core/alwayson/worker.py:219`). Step text is cut to 600 characters (`core/trace.py:43`). Good past runs are never reused as examples. |
| 2 | Owner approve, reject and edit captured as data | **Yes, for Meta tickets** | Decisions are stored with the `edit` payload (`core/act/approvals.py:37-55`) and become eval cases labelled approved, rejected or edited (`core/eval/decision_cases.py:90-117`). |
| 3 | Feedback turned into behaviour change | **Partly** | Rejection reasons become simulator-checked one-click drafts (`core/learn/rejections.py`), but only `rejected` events are read (`:67`). **Edits are never mined.** |
| 4 | Outcome flywheel (ROAS and profit after a change feed back) | **Yes** | Tickets are scored on gross profit at 7, 14 and 30 days (`core/knowledge/card_outcomes.py:144-152, 202`), and each card's record weights retrieval 0.5x to 1.5x (`core/knowledge/card_retriever.py:165-223`). Memory episodes get 1-, 3- and 7-day outcomes (`core/memory/agent_memory.py:765`) and are recalled in working memory (`:550, :666`). |
| 5 | Desk outputs (retention email, SEO, creative) as data | **No** | `revise_email` overwrites the draft (`core/engine/retention_desk.py:2386-2389, 2484`), so the draft-versus-final pair is lost. There are no approve or reject events on desk content, and past results don't reach `_grounding`. |
| 6 | Verifiers that are checked and grounded ("a pass is not proof") | **Yes** | Every trace gets run checks, including grounded_numbers and guardrails_held (`core/eval/run_checks.py`). Deploys are read back and checked (`core/act/deploy.py:369-374`). An audit catches runs that never opened their inputs (`core/runtime/audit.py`). |
| 7 | Labels come from outcomes, not from the system's own rules | **Yes** | Golden decision cases are labelled by what happened next, "never by any version's rules" (`core/eval/golden.py:12`). |
| 8 | Eval set screened for signal and difficulty, deduped, refreshed | **No** | Pass rate and newly failing cases are tracked (`core/eval/cases.py:298-307`). Nothing drops cases that always or never pass, dedupes, or tracks staleness. Golden is frozen once (`golden.py --build`). |
| 9 | Owner-labelled cases test the *LLM*, not just the rules | **Partly** | Owner labels are replayed only against the deterministic validators (`core/eval/cases.py:8-13, 263-266`). The LLM is tested only by `ask_bench` judges and blind owner grades (`core/eval/owner_grades.py`). |
| 10 | Approval not used as the only reward | **Yes** | Card records count approvals separately from right or wrong (`card_outcomes.py`). Early-read acts only at held-out precision of 90% or more (`core/act/early_read.py`). |
| 11 | Simulator mistakes guarded against | **Partly** | Drafted changes are checked on the replay simulator (`core/learn/rejections.py`), but its predictions are never compared with real outcomes. |
| 12 | Release gated on the data | **Yes** | Tests, then saved cases, then run checks (`core/eval/release_gate.py`). |

---

## 4. Top 5 improvements for D2C OS

1. **Learn from owner edits, not only rejections** (`core/learn/rejections.py`, `core/eval/decision_cases.py`). Compare each proposal with the owner's edited version field by field, and draft the same one-click change ("you cut 3 of the last 4 raises to about 12%, so set the scale step to 12%"). *Why:* an edit is the richest label, because it shows the right answer, and today it is stored and ignored. *Size:* S–M (about 1–2 days).

2. **Keep desk draft-versus-final pairs and outcomes as data** (`core/engine/retention_desk.py` `_save_email`, `seo_desk.save_content_asset`, the creative desk). Before overwriting, append `{ai_draft, owner_final, instruction, diff}` to `<brand>/learn/desk_edits.jsonl`. On push, keep the send id and later pull opens, clicks and revenue into the same row. Feed past winners and the owner's frequent fixes into `ai_writer` as short examples. *Why:* this extends the Meta flywheel to the other desks (L11 S68). *Size:* M (3–4 days).

3. **Replay the owner's real decisions against the current prompts (an LLM regression set)** (`core/eval/cases.py`, new `core/eval/proposal_replay.py`). Rebuild each owner-labelled day's context pack, ask the current agent to propose, and score agreement with the owner and with the 14-day outcome. Gate releases on a curated 20–40 case subset (LIMI regime). *Why:* prompt changes are now gated only on rules and LLM judges, and the owner's own calls are the most valid small benchmark. *Size:* M–L (about 1 week).

4. **Screen and refresh the eval pools** (`core/eval/cases.py`, `core/eval/golden.py`). Keep each case's pass history. Flag cases that always pass (no signal) or never pass (possibly a broken label, for owner review). Dedupe on entity, action and week. Each week, add candidates from failed run checks, rejections and `wrong` card outcomes (WebRL). Show freshness and the share of cases with signal. *Why:* saturated pools look green while telling you nothing (L12 S10, S25-31). *Size:* S–M (2 days).

5. **Make good past runs reusable as worked examples, and score the simulator against reality** (`core/trace.py`, `core/memory/agent_memory.py`, `core/learn/rejections.py`). (a) For tickets approved unedited and `right` at 14 or 30 days, save a full exemplar (situation, numbers, cards, proposal, outcome). Have `working_memory` recall 1–2 similar ones, plus labelled failures (NAT/EEF). (b) Store the simulator's predicted effect for each accepted change and compare it with the real 14-day result, so knobs it keeps mispredicting stop being simulator-gated. *Why:* this turns traces into demonstrations and guards against learning simulator mistakes (L11 S53). *Size:* M (3 days).
