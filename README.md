# Your Meta media-buying agent

This folder is a complete AI media buyer for D2C brands on Meta (Facebook and Instagram ads). It reads your whole ad
account history, your store's orders and your margins. It works out what made gross profit and what wasted money, and
each week it proposes what to change. You approve or reject every proposal. Nothing in your ad account changes on its
own.

Everything is here: the code, the agent, its playbook, the guides, the memory and storage, and (in a brand pack) your
brand's data and results so far. It runs on your own computer and your own Claude plan. You can change any part of it.

## What you get each week

- **A plan** (`clients/<brand>/outputs/agent/brief.md`): what to do this week, ranked by rupees at stake, each with the
  evidence, the risk and how to undo it.
- **The full analysis** (`clients/<brand>/outputs/report/index.html`): every analysis the agent ran, in your brand's
  colours and fonts. Each section says why it was run, how it works, what your numbers show and what to do.
- **Answers on demand**: ask it any question about your account in plain words (`python -m core.runtime.ask`).
- **An always-on agent** (the console's Agent screen): it wakes on its own timers, syncs new data every morning,
  tells you only when a change needs your yes, answers your questions and remembers what you teach it.
- **A log of every action** (`clients/<brand>/outputs/agent/runs/<run>/actions.md`): every file it read, every
  number it computed, every rule it used, in order, hash-chained so nothing can be edited later.

## Start here

**Windows:** double-click `setup.cmd`. **Mac or Linux:** `bash setup.sh`. **Claude Code:** open this folder and type
`/setup`. It installs everything, asks whether you run one brand or several (agency), makes your first brand folder,
and shows the checklist of what is left. Then `open-console.cmd` (or `bash open-console.sh`) opens the console.

**New? Follow [docs/START_HERE.md](docs/START_HERE.md)**: one path from the unzipped folder to an agent that keeps
its own data fresh, learns from your account and talks to you in the console. The guides below go deeper on each step.

| Step | Guide | Time |
|---|---|---|
| 1. Install and set up (one click) | [docs/START_HERE.md](docs/START_HERE.md) | 15 min |
| Agencies: many brands | [docs/AGENCY.md](docs/AGENCY.md) | 5 min a brand |
| Everything it does, in one place | [docs/SPEC.md](docs/SPEC.md) | reference |
| 2. Give it read-only access | [docs/PERMISSIONS.md](docs/PERMISSIONS.md) | 30 min |
| 3. Make your brand folder, in your branding | [docs/ONBOARDING.md](docs/ONBOARDING.md) | 30 to 60 min |
| 4. Add your store data | [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) | depends on your store |
| 5. Run the first history review | [docs/OPERATING.md](docs/OPERATING.md) | 20 to 40 min, unattended |
| 6. Teach it how you think | [docs/EXPERT_INTERVIEW.md](docs/EXPERT_INTERVIEW.md) | 45 min, then 10 min a week |

Then read [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) to see the moving parts, [docs/MEMORY_AND_STORAGE.md](docs/MEMORY_AND_STORAGE.md)
for where everything is kept, and [docs/IMPROVING.md](docs/IMPROVING.md) to tune and extend it. If you are taking over
from someone, start with [docs/HANDOFF.md](docs/HANDOFF.md).

## The promises it keeps

1. **It only reads** your ad account until you decide otherwise. The setup uses a read-only Meta token, and the code
   refuses a token that can write.
2. **No change without your yes.** Every proposal passes safety checks written in code (no budget rise while tracking is
   in doubt, budgets rise at most 20% every two days, nothing rests on test or simulated data), then waits for you.
3. **No maths in the model.** Every number comes from a Python script or a query you can rerun. The model explains;
   it does not invent numbers. A reviewer pass checks each number in the plan against its source.
4. **Your data stays yours.** It lives in `clients/<brand>/` on your computer, which git ignores. Keys live in `.env`
   and are never printed.
5. **It learns from you.** Your rules, numbers and corrections rank above every library rule from the next run on.

## What is in this folder

| Path | What it is |
|---|---|
| `agents/d2c-meta-media-buyer/` | The agent: rules, skills, analysis scripts, prompts, tuning, jobs, data contract, templates |
| `core/` | The engine: profit maths, statistics, memory, card search, orchestrator, runtime, expert layer, evals |
| `knowledge/playbooks/meta/` | The playbook: expert media-buying rules as cards, filtered to brands like yours at run time |
| `clients/<brand>/` | Your brand's workspace: brand brain, inputs, Meta history, every output, memory. Private. |
| `docs/` | These guides |
| `setup.cmd`, `setup.sh` | One-click install and setup |
| `open-console.cmd`, `open-console.sh` | Open the console for the active brand |
| `.claude/commands/` | Claude Code commands: `/setup`, `/add-brand`, `/brand`, `/onboard`, `/weekly`, `/ask`, `/status` |
| `agency/` | Who runs this install, the brand list and the active brand |
| `CLAUDE.md` | Instructions Claude Code follows when it works in this folder |
| `PACK.json` | What was packed, what was left out and why, and a fingerprint of every file |
