# Improving it: for builders

AI Blocks D2C OS gets better three ways: from your account (automatically), from you (the expert layer), and from
changes you make to the code, rules and prompts. Measure every change before you trust it. Sections 1 to 7 cover the
Meta agent; section 8 covers working on the code of any area.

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

## 8. Working on the code

Map: area engines in `core/engine/`, the console server and routes in `core/console/`, the plain-JS UI in
`core/console/ui/` (one `screens/<id>.js` and `.css` per screen, each pushed onto `window.SCREENS`), tests in
`core/test/`. The current product plan is `docs/prds/`; UI rules are `core/console/DESIGN.md`.

Run only the tests for your area while you work, then the full suite once:

```bash
python -m pytest core/test/test_<area>.py -q -p no:cacheprovider
python -m pytest core/test -q -p no:cacheprovider
```

Tests run with `ECOMOS_AI_OFF=1` (set in `core/test/conftest.py`) and pass fake writer and checker functions, so they
never call a model or the network. Keep it that way.

Contracts the tests guard (keep them passing):

- **Brand wall.** No client name, domain or SKU in `core/`, `agents/`, `docs/`, `knowledge/` or tests
  (`test_phase0_contracts.py`). Brand facts live only in `clients/<brand>/`, which git ignores.
- **Guide links.** Every `/guide#x`, `[[x]]` and `more: "x"` in `core/console/ui/**/*.js` must be an anchor in
  `core/console/guide.md` (`test_desk_guide.py`). Never rename an anchor that is in use.
- **UI bundle.** Every JS file in `ui/index.html` is wrapped in its own function, passes `node --check`, and bundles
  cleanly with `core/console/bundle.py` (`test_desk_speed.py`).
- **Model calls** go through `core/models.complete` on the owner's Claude plan (`claude -p`). Never add an API key
  path. `core/act/mcp_runner.py` strips `ANTHROPIC_API_KEY` and the OAuth token names (`NOT_FOR_CHILD`) before it
  starts a child `claude`, so connector reads and writes run on the owner's plan.
- **Query strings.** `?k=` is reserved for share-link keys in `core/console/serve.py`; use another name (for example
  `?limit=`) in any GET route.
- **Safety.** Never weaken `rules.md`, `validators.py`, dry run defaults, `alwayson.send`, approvals, or the
  hash-chained ledger and expert log. Write no copy into fixed templates: AI writes, the Brand Brain checks.
- **Writing.** Plain English, grade 8 to 9, no em dashes, in UI text, generated copy and docs.
