# Teaching it how you think: the owner interview and the expert layer

The account history shows *what* you did. It cannot show *why*: what you saw that the numbers did not, which rule of
thumb you used, what you would do differently now. That knowledge lives in your head. The interview gets it out, one
real decision at a time, and turns each answer into something the agent uses from the next run. The interview
works on the Meta ads history; the rules and corrections you give also reach the other areas through the Brand
Brain and your rule cards.

## 1. The interview: your own calls, with the numbers

```bash
python -m core.expert interview <brand>              # the agent picks the calls worth asking about and phrases the questions
python -m core.expert interview <brand> --no-model   # the same, with plain templates and no use of your Claude plan
```

It reads your account's history (every budget raise, cut, pause and launch in Meta's change log, what happened in the
7 and 14 days after, campaigns left running while they lost money, how you ran each sale and festival) and picks the
decisions most worth asking about. They are ranked by **gross profit at stake**, never by spend. The bar is 1% of your
last year's ad spend; smaller cases are counted and can be shown with `--min-rupees 0`. There is no fixed number of
questions: a big account with a long history gets more.

It writes two files in `clients/<brand>/expert/`: `interview_<date>.md`, a sheet you can read and fill in, and
`interview_<date>.json`, the same in a form the code reads. Each case shows:

- **What happened**: the date, the campaign, the change, and the numbers before and after.
- **Why we ask**: what makes it worth your time (it cost or made money, or it is a habit you repeat).
- **One or two questions**, in the spirit of "what did you see, what did you expect, what told you, what would you
  do now?", each tagged with what your answer becomes.

The kinds of cases: mistakes (raises after which profit fell, pauses of campaigns still earning, losers left running),
wins (raises that paid, slow starters you kept that paid back), sale and festival ramps, your habits (how big you
raise, how long you wait before you switch off a loser, what you look at when you pause), contrasts (two similar
situations where you made opposite calls), and the agent's own numbers that are still at a general default.

## 2. Answering

Two ways, both fine:

- **On your own**: type under each question in the `.md` sheet. Short answers are fine; skip what you like.
- **With Claude**: open Claude Code in the pack folder and say *"run my interview"*. It follows
  `agents/d2c-meta-media-buyer/runtime/interview.md`: one case at a time, with its numbers. It asks a follow-up when an
  answer is vague ("what number would have made you wait?"), reads your answer back before saving it, and never puts
  words in your mouth.

Then:

```bash
python -m core.expert answers <brand> interview_<date>.json
```

Each answer becomes a **draft** linked to its case and numbers. Unanswered questions are listed for next time. Running
it again adds nothing twice; a changed answer replaces its earlier draft.

## 3. Confirming: nothing changes until you say so

```bash
python -m core.expert list <brand> --status draft
python -m core.expert show <brand> EX-0012
python -m core.expert confirm <brand> EX-0012          # or: reject <brand> EX-0012 --why "..."
python -m core.expert compile <brand>
```

Every input is kept in an append-only, hash-chained log (`clients/<brand>/expert/inputs.jsonl`). You never edit or
delete an input: you confirm it, reject it, or later retire it ("no longer true"). `compile` rebuilds everything the
agent reads from the confirmed inputs, so the log is the single source of truth.

## 4. What each answer becomes

| Your answer is a... | Example | It becomes | Where |
|---|---|---|---|
| **rule** | "Never raise budget the day after a sale spike" | A top-ranked card the agent sees before any library rule; a "hard" rule becomes a proposal for the code checks | `knowledge/expert_cards.jsonl` |
| **procedure** | "My Monday review: first I check..." | Steps loaded into that skill's context every run | `expert/procedures/<skill>/` |
| **threshold** | "For jewellery I kill at 2x target cost per sale" | Your number for that setting, checked against its allowed range | `tuning.yaml` |
| **correction** | "The plan said X; actually Y" | A dated lesson, plus a test case every future version must pass | `brand_brain/12_learnings.md`, `evals/golden.jsonl` |
| **case label** | "That pause was right: stock ran out" | Your verdict on a past call, which the decision planner reads | `expert/cases.jsonl` and `brand_brain/12_learnings.md` |
| **fact** | "Our agency needs 10 days for new creative" | A dated "owner said" note in the brand brain | `brand_brain/` |
| **preference** | "Answer A is better because..." | Calibration for the judges that grade the agent | `evals/preferences.jsonl` |

Safety rules can only get stricter. If an answer would break one (for example "raise 30% at once" against the 20% limit),
compile refuses it and says why. You can still change the rule itself, on purpose, in `rules.md`.

## 5. Adding judgement any time

You do not need an interview to teach it:

```bash
python -m core.expert add <brand> --type rule "Never run interest targeting for gifting campaigns"
python -m core.expert add <brand> --type procedure --file my_sale_ramp.md
python -m core.expert add <brand> --type threshold "Judge a budget change after 7 days, not 3"
```

Rejecting a proposal with a reason (`python -m core.pack.decide reject <brand> <ticket> --why "..."`) teaches it too.

## 6. How it learns from all of this

- Your confirmed rules rank above every library card, and each card shows its track record on your account.
- Proposals the agent makes are scored 7, 14 and 30 days after you approve them. Cards and rules behind good outcomes
  rise; ones behind bad outcomes sink.
- `python -m core.expert learn <brand>` reports how each of your rules and procedures has fared: how often the agent
  used it, the outcomes behind it, and which ones it has never used (usually a sign the wording needs work). When you
  have made the same kind of correction more than once, it suggests turning it into a rule for you to confirm.
- Rerun the interview every month or two: as the account builds new history, new calls become worth asking about.
