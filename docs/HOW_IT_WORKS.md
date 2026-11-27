# How it works

One agent, seven steps, three kinds of knowledge, and code that checks everything the model says.

## The shape

```
 your data (read-only)          the agent's knowledge               what you get
 ---------------------          ----------------------              -------------
 Meta ad account history  --->  analysis scripts (Python)   --->    weekly plan (tickets)
 store orders, margins          playbook cards (expert rules)       full analysis report
 owner's tracker, targets       your brand brain + your rules       answers to questions
 ad images and videos           memory of past runs and outcomes    a log of every action
                                         |
                                Claude (on your plan) reads,
                                checks, decides, explains
                                         |
                                safety checks in code  --->  waits for your yes
```

## The seven steps (one job run)

Each step is a **skill**: a short instruction file (`agents/<agent>/skills/<skill>/SKILL.md`) plus the scripts that do
its maths. The orchestrator runs the scripts, then builds a **context pack** for the step: the scripts' results, the
brand brain files that step needs, and the playbook cards that match it. The agent reads the pack, checks the numbers
it leans on against the raw data, and moves on.

| # | Skill | What it answers | Main analyses |
|---|---|---|---|
| 1 | signal-qa | Can we trust Meta's numbers? | Purchase events vs real store orders in the same dates; Meta's share of orders by month; spend vs your tracker; match quality |
| 2 | data-analyst | Did the ads make money, and who buys? | Gross profit by month and campaign; age, gender, placement, region; audience types like for like; customer value by first product; what people buy next |
| 3 | creative-intel | What makes an ad sell? | Every ad labelled (hook, angle, format, offer, length); each label tested against the rest in the same month and role; script beats; copy tested inside the same ad; fatigue |
| 4 | account-auditor | What is live, and what is set up wrong? | Live campaigns and budgets; fixed checks sized in rupees a month |
| 5 | decision-planner | What should change this week? | Every past raise, cut, pause and launch replayed against what happened next; spend scenarios; tickets |
| 6 | experiment-manager | What can we test, and how fast will we know? | Test budget, concepts per week, read-out dates |
| 7 | record-keeper | What did we learn, and what happened to past advice? | Which playbook cards led to good outcomes; the learnings file; the report and dashboard |

Jobs (`agents/<agent>/jobs.yaml`): **history_review** (first run: everything, all history), **weekly_review**
(Mondays: the same steps on fresh data, plus last week's outcomes), **daily_check** (tracking, pacing, ads past the
kill floor).

## The three kinds of knowledge

1. **Your data and the maths on it.** Every number comes from a script or a query. The agent can also run read-only
   Python on your files for a number no script wrote (orders in a date range, one campaign's spend). That Python cannot
   write, delete, use the network, or read anything outside your brand folder.
2. **The playbook** (`knowledge/playbooks/meta/*.jsonl`). Expert media-buying rules as cards: a claim, the reasoning,
   the steps, the exceptions, and when it applies. Before the agent sees them, cards are filtered to brands like yours
   (spend level, purchases a week, order value, market). Search uses words and, with a Gemini key, meaning. The number
   of cards per question is not fixed: strong matches come in full, possible ones as a one-line claim the agent can open.
   Each card carries its track record on your account once the agent has used it.
3. **You.** Your brand brain, and the rules, numbers, procedures and corrections you give it (the expert layer). Your
   rules rank above every library card.

## The checks that do not depend on the model

- **Validators** (`agents/<agent>/validators.py`): every proposal passes rules written in code. No budget rise while the
  tracking check is not clean; at most 20% every 48 hours; no kill before 1.5 times target cost per purchase; never
  above the brand's daily spend ceiling; nothing on simulated data. A blocked proposal says what blocks it, why, what
  you can still do today and what would clear it.
- **Tool guard**: the agent cannot write outside its output folder, cannot read keys, and cannot read superseded or
  test-value files.
- **Reviewer**: a second pass checks every number in the plan against the file it came from, and that budgets match
  what is live.
- **Number trace**: each run counts the plan's numbers and lists any it cannot trace to a source.
- **Action log**: every step the agent took, in plain words, hash-chained.

## Autonomy

| Level | What the agent may do | How you get there |
|---|---|---|
| 1, shadow (default) | Read, analyse, propose. You make every change yourself in Ads Manager. | Nothing to do |
| 2, approve each change | After your approval of one ticket, make exactly that change, with a before snapshot and a rollback | A separate write token, kept apart from the read token; see PERMISSIONS.md. Recommended only after four or more weeks of reviewing its proposals |

There is no level 3. The agent never changes your Purchase event.

## Asking it a question

```bash
python -m core.runtime.ask clients/<brand> "Should I raise my budget for Black Friday?"
```

It answers like a senior media buyer who knows your account: the answer first, then the actions ranked by rupees, then
why (your account's own history first), then what it could not check. It reads the latest analyses, checks numbers
against raw data, and runs Python where it needs a number no analysis has. Every file it read and every query it ran is
recorded.
