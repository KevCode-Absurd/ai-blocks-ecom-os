# Memory and storage

Everything the agent knows about a business lives in that business's folder, `clients/<brand>/`. Nothing is kept in
the cloud, and nothing about one brand can reach another. Back the folder up like any business record.

## What is kept, where, and who writes it

| Memory | Where | What it holds | Written by | Can it be edited? |
|---|---|---|---|---|
| Brand brain | `brand_brain/00..13_*.md`, `brand_brain.json` | What the business is: products, customers, voice, offers, calendar, design, economics, tracking | Onboarding, the owner, the agent (with sources) | Yes, by hand; every fact keeps its source tag |
| Superseded facts | `brand_brain/archive/` | Old numbers replaced by better ones | The agent, when a fact is replaced | Kept for history; never read by the agent |
| Learnings | `brand_brain/12_learnings.md` | A summary rebuilt from the latest analyses each run, plus the owner's dated lessons below it | The record-keeper step (summary), the owner (lessons) | The summary is rebuilt; lessons are kept |
| Decision ledger | `warehouse.duckdb`, table `decision_ledger` (readable copy: `outputs/decision_ledger.jsonl`) | Every proposal, safety-check result, approval, change made and outcome, in order | The agent and the owner, through code only | **No.** Append-only and hash-chained: an edit breaks the chain and is caught |
| Expert log | `expert/inputs.jsonl` | Every rule, number, procedure, correction and interview answer the owner gives, with its status | The expert layer | **No.** Append-only and hash-chained; you retire an input, you do not delete it |
| Your rules as cards | `knowledge/expert_cards.jsonl`, `knowledge/founder_rules.jsonl` | Your confirmed rules, ranked above library cards | `python -m core.expert compile` | Rebuilt from the expert log |
| Settings | `tuning.yaml`, `workspace.yaml`, `brand_theme.json` | Your numbers (kill floor, test budget share...), the agent in use, currency, the brand's look | The owner | Yes; out-of-range values are refused |
| Card outcomes | `outputs/record-keeper/card_outcomes.json` | Which playbook cards were behind proposals that worked, and which were not | The record-keeper step | Rebuilt each run |
| Creative library | `creative_library/` | Every ad's copy, images, videos, labels and script maps, and a search index for "ads like this one" | The creative step | Rebuilt as ads are added |
| Analyses | `outputs/<skill>/` | Every script's results (JSON, CSV) and the context pack each step read | Each job run | Rebuilt each run |
| Runs | `outputs/agent/runs/<run>/` | `audit.json` (what ran, numbers traced, sign-in used) and `actions.md` / `actions.jsonl` (every action, hash-chained) | Each agent run | No |
| The report and plan | `outputs/report/index.html`, `outputs/agent/brief.md`, `agent_tickets.json` | What the owner reads | Each run | Rebuilt each run |
| Raw data | `meta/`, `inputs/` | The pulled Meta history and the store's files | The pull, the owner | Replace with fresh pulls; never edit by hand |
| Keys | `.env` | Meta token, Gemini key | The owner | Never shared, never printed, never packed |

## How the memory is used each run

1. The orchestrator reads the data contract and checks which inputs are present.
2. Scripts rebuild the analyses from the raw data, so every number is fresh.
3. The learnings summary is rebuilt from those analyses; old facts move to the archive.
4. Each step's context pack gets: its analyses, the brand brain files that step needs, your rules, and the playbook
   cards that match, each with its track record on this account.
5. Proposals and their safety-check results go to the ledger. When you approve or reject, that goes to the ledger too.
6. Seven, 14 and 30 days later, the record-keeper reads what happened to each approved proposal and credits or debits
   the cards behind it. Cards that keep leading to bad outcomes on your account sink; ones that work rise.

## Verifying nothing was tampered with

```bash
python -m core.expert verify <brand>      # the expert log's chain
```

and the ledger's chain is checked on every run. A broken chain is reported, never silently repaired.
