# Improving it over time

The agent gets better three ways: from your account (automatically), from you (the expert layer), and from changes
you make to the agent itself. Measure every change before you trust it.

## 1. From the account, automatically

- Every weekly run rebuilds every analysis on fresh data, so its lessons follow the account.
- The record-keeper scores each approved proposal 7, 14 and 30 days later and credits the playbook cards behind it.
  Cards that keep working on your account rise in search; ones that do not, sink.
- The learnings summary is rebuilt each run from the latest numbers; replaced facts move to the archive.

## 2. From you

See [EXPERT_INTERVIEW.md](EXPERT_INTERVIEW.md). Rules, numbers, procedures, corrections and verdicts on past decisions
all go through one log, are confirmed by you, and compile into the places the agent reads.

## 3. Tuning its numbers

```bash
python -m core.pack tune <brand>                                     # every setting, its value, who set it and why
python -m core.pack tune <brand> creative.library_min_spend 25000    # set one for this brand
```

Values outside the allowed range are refused. Safety settings can only get stricter.

## 4. Changing the agent

Everything is plain files. Fork the agent first so your changes are yours:

```bash
python -m core.pack fork my-media-buyer --name "My Media Buyer"
```

Then edit `agents/my-media-buyer/`: `rules.md` (and `validators.py` for rules enforced in code), `skills/*/SKILL.md`
(how each step thinks), `skills/*/scripts/` (the maths), `runtime/*.md` (the prompts), `tuning.yaml`, `jobs.yaml`,
`skills/creative-intel/taxonomy.json` (the labels for your category). Point a brand at it with
`agent: my-media-buyer` in `clients/<brand>/workspace.yaml`.

## 5. Measuring a change

Never trust a change because the output reads better. Test it:

- `python -m pytest core/test -q`: the code still does what it promises.
- **Ask bench**: 20 real questions an owner or media buyer asks, answered by the agent and by plain Claude on the same
  raw data, graded blind by two judges on six owner grades (useful, readable, depth, new insight, brand fit, expertise).
  `python -m core.eval.ask_bench clients/<brand> <questions.json> <out_dir> <plain_snapshot_dir>`
  Run it before and after a change; keep the change only if it wins.
- Corrections you confirmed become regression cases (`clients/<brand>/evals/golden.jsonl`): every new version must pass them.

## 6. Adding your SKU costs

Put `inputs/sku_cogs.csv` in place (template in `inputs/_templates/`) and rerun. The margin tier moves from category
margins to SKU costs, and every profit number, proposal and the report update. Nothing else to change.

## 7. Sharing your version

```bash
python -m core.pack.bundle --generic                 # code, agent, playbook and guides, with a blank example brand
python -m core.pack.bundle <brand>                    # the same plus one brand's workspace, for its owner or a new operator
```

The build scans every file for keys, local paths and private names, and refuses to finish if it finds one.
