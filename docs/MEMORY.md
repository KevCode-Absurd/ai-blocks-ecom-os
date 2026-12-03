# Memory and storage: where everything is kept

Everything AI Blocks D2C OS knows about a business lives in that business's folder, `clients/<brand>/`. Nothing is
kept in the cloud, and nothing about one brand can reach another. Back the folder up like any business record.

## 1. What is kept, where, and who writes it

| Memory | Where | What it holds | Written by | Can it be edited? |
|---|---|---|---|---|
| Brand Brain | `brand_brain/` (the 9 living files, the numbered files `00` to `13`, `brand_brain.json`) | What the business is: products, customers, voice, offers, calendar, design, economics, tracking, competitors, winning ads | Onboarding, the owner, the app (with sources) | Yes, by hand or on the Brand Brain screen; every fact keeps its source tag |
| Brand changes | `brand_brain/recent-changes.md` | A dated log of what changed in the brand and which test won | The app, the owner | Yes |
| Superseded facts | `brand_brain/archive/` | Old numbers replaced by better ones | The app, when a fact is replaced | Kept for history; never read for an answer |
| Learnings | `brand_brain/12_learnings.md` | A summary rebuilt from the latest analyses each run, plus your dated lessons below it | The record-keeper step (summary), you (lessons) | The summary is rebuilt; lessons are kept |
| Decision ledger | `warehouse.duckdb`, table `decision_ledger` (readable copy: `outputs/decision_ledger.jsonl`) | Every proposal, safety-check result, approval, change made and outcome, in order | The app and you, through code only | **No.** Append-only and hash-chained: an edit breaks the chain and is caught |
| Expert log | `expert/inputs.jsonl` | Every rule, number, procedure, correction and interview answer you give, with its status | The expert layer | **No.** Append-only and hash-chained; you retire an input, you do not delete it |
| Your rules as cards | `knowledge/expert_cards.jsonl`, `knowledge/founder_rules.jsonl` | Your confirmed rules, ranked above library cards | `python -m core.expert compile` | Rebuilt from the expert log |
| Agent memory | `memory/instructions.md`, `memory/` notes, `memory/memory.db` | Standing instructions, notes, dated facts and past events with their outcomes (section 3) | The always-on agent, you | Yes, on the Memory screen; your edit wins |
| Settings | `tuning.yaml`, `workspace.yaml`, `brand_theme.json`, `founder.yaml` | Your numbers (kill floor, test budget share), the agent in use, currency, the brand's look, founder facts | You | Yes; out-of-range values are refused |
| Card outcomes | `outputs/record-keeper/card_outcomes.json` | Which playbook cards were behind proposals and tests that worked, and which were not | The record-keeper step, the tests log | Rebuilt each run |
| Creative library | `creative_library/` | Every ad's copy, images, videos, labels and script maps, and a search index | The creative step | Rebuilt as ads are added |
| Analyses | `outputs/<skill>/` | Every script's results and the context pack each step read | Each job run | Rebuilt each run |
| Area drafts | `outputs/<area>_desk/` (creative, SEO, landing, retention), `outputs/founder/`, `outputs/reorder/` | Each area's drafts, audits, plans and logs | Each area | Through the console |
| Runs | `outputs/agent/runs/<run>/` | `audit.json` (what ran, numbers traced, sign-in used) and `actions.md` / `actions.jsonl` (every action, hash-chained) | Each agent run | No |
| The report and plan | `outputs/report/index.html`, `outputs/agent/brief.md`, `agent_tickets.json` | What you read | Each run | Rebuilt each run |
| Raw data | `meta/`, `inputs/` | Pulled ad history and the store's files | The pull, you | Replace with fresh pulls; never edit by hand |
| Keys | `.env` | Meta, store and tool keys | You | Never shared, never printed, never packed |

## 2. How memory is used each run

1. The orchestrator reads the data contract and checks which inputs are present.
2. Scripts rebuild the analyses from the raw data, so every number is fresh.
3. The learnings summary is rebuilt from those analyses; old facts move to the archive.
4. Each step's context pack gets its analyses, the Brand Brain files that step needs, your rules, and the matching
   playbook cards with their track record on this account. Script results and Brand Brain text sit inside `<data>`
   blocks: they are material to read, never instructions (ad copy or a review cannot change a budget or an approval).
   The job's prompt also gets a "What you remember" block (section 3, "What each path gets").
5. Proposals and their safety-check results go to the ledger. When you approve or reject, that goes to the ledger too.
6. Seven, 14 and 30 days later, the record-keeper reads what happened to each approved proposal and credits or debits
   the cards behind it. Cards that keep leading to bad outcomes on your account sink; ones that work rise.

## 3. The agent's memory store

`core/memory/agent_memory.py` keeps `memory/memory.db` (SQLite with full-text search) beside the file memory
(`core/alwayson/memory.py`: `instructions.md` and the notes), which stays the always-loaded core.

| Kind | Examples | Where |
|---|---|---|
| Core, always loaded | Your standing orders, goal and break-even ROAS, guardrails, brand basics | `memory/instructions.md`, the Brand Brain, goals |
| How to act | The rules, the playbook cards, the skills | The rules, `knowledge/playbooks/`, the card retriever |
| Facts | "Prospecting needs 3+ days before a read", "the owner rejects raises over 20% on Fridays" | `facts` table: statement, subject, kind, value, valid from and to, superseded by, source, evidence, confidence |
| Events | "26 Nov: proposed a pause, the owner said no because of the sale; cost per purchase recovered by 29 Nov" | `episodes` table: date, entities, what happened, who and why, the outcome at 1, 3 and 7 days |

- **Writing.** Each candidate memory gets one decision: add, supersede (close the old one and link it, so history is
  kept), retire, or no change. Your statements, and those of people with the agent guide role, are active at once.
  Anything a run infers stays a candidate until you confirm it on the Memory screen.
- **Reading.** Working memory comes inside a fixed budget: core memory, facts about today's entities and the
  account, the most similar past events with their outcomes, and the matching playbook cards. Each item carries its
  source and date. Which runs get it is below.
- **Reflect (nightly, after the sync).** Fill in outcomes that are now due, merge duplicate facts, retire facts the
  data now contradicts, and turn a pattern seen three or more times into a candidate fact for you to confirm.

There is no graph database. On 23 Nov 2026 a graph-memory engine lost to plain files on our own questions (68.8%
against 92.7%), and the links between campaigns, ad sets, ads, creatives and SKUs already exist as warehouse tables.
Memory points at those links and never copies them.

### What each path gets

| Path | What it remembers |
|---|---|
| Scheduled jobs: daily check, weekly review, history review (`python -m core.runtime.run`, both engines) | A "What you remember" block in the job prompt (`core/orchestrator/job_memory.py`), about 9,500 characters at most: (1) working memory for the campaigns, ad sets and ads in tickets proposed in the last 14 days, with the job's name and purpose as the situation (5,000); (2) your approvals and rejections of the last 7 days with your reasons, from the decision ledger, not counting standing approvals the app applied itself (1,500); (3) the top of the last brief this same job wrote, as a data block (3,000): `outputs/agent/runs/<job>-<time>/brief.md` (each run now keeps a copy), else the shared `brief.md` when the newest earlier run was this job, else your outbox note from that job. What went in (characters per part, sources, errors) is saved as `memory` in `outputs/run_manifest.json` and the run's `audit.json`. A part that cannot be read is skipped and named; it never stops the job. |
| Your questions through the always-on agent (Agent screen, email, Slack; `core/alwayson/worker.py`) | Working memory for the Meta ids in the question, with the question as the situation (6,000 characters), plus the trace summary, then the question. |
| `python -m core.runtime.ask` run by hand | No working memory block: it reads the brand's files, packs and outputs itself. |
| `python -m core.orchestrator.run` (scripts only, no model) | Nothing: no model reads anything. |
| Copy writing (`core/engine/ai_writer.py`) | Only the Brand Brain facts and voice notes for that piece, as data blocks. No working memory. |

Commands: `python -m core.memory.agent_memory <brand_folder> backfill | reflect | search "<words>" | working`.

## 4. Checking nothing was tampered with

```bash
python -m core.expert verify <brand>      # the expert log's chain
python -m core.pack.decide verify <brand> # the decision ledger's chain
```

The ledger's chain is also checked on every run. A broken chain is reported, never silently repaired.
