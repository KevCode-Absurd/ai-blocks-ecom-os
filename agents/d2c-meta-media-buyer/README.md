# Profit-First Meta Media Buyer (agent pack)

An AI media buyer for D2C brands on Meta. It reads the whole ad account history, works out what made gross profit and what wasted money, and proposes this week's changes as tickets the owner approves. Every number comes from Python scripts; the model explains numbers, it never makes them.

This folder is the whole agent. Fork it, change anything, and run it on your own brand.

## Start in four commands

```bash
pip install -e .[dev]
python -m core.pack init my-brand --store shopify      # makes clients/my-brand/ with blank brand brain and templates
python -m core.pack doctor my-brand                    # what data is there, what is missing, what each gap costs
python -m core.pack run my-brand                       # history_review: every script, every skill, dashboard data
```

Data comes in read-only: the Meta Ads connection pulls the account history into `clients/my-brand/meta/`, and the store's monthly sales, margins and (best) order lines go in `inputs/`. `data_contract.yaml` lists every input, what it unlocks, and how to export it from Shopify, WooCommerce, Magento or a custom store. Anything missing is asked for in `outputs/data_requests.md`. Nothing is guessed silently.

## What is inside

| Path | What it is | Change it to |
|---|---|---|
| `agent.yaml` | Name, version, skills, autonomy | rename, add or drop skills |
| `rules.md` | The laws. **[hard]** rules are enforced in `validators.py` | add your own rules |
| `tuning.yaml` | Every number the agent uses, with its default and allowed range | set new defaults or ranges |
| `jobs.yaml` | Jobs (history review, weekly review, daily check): the skills and scripts in order, plus the playbook questions each step asks | add a job, reorder steps |
| `data_contract.yaml` | Every input, its file, what it unlocks, what to do when it is missing | support another store or data source |
| `brand_brain_map.yaml` | Which Brand Brain files each skill reads | give a skill more or less context |
| `skills/<skill>/SKILL.md` | How the skill thinks and what it must never do | change the judgement |
| `skills/<skill>/scripts/` | The maths | add an analysis |
| `skills/creative-intel/taxonomy.json` | The closed lists Gemini labels creatives with | add your category's hooks, angles, formats |
| `templates/` | Blank Brand Brain and input templates | match your business |

The engine the scripts share (`core/`) is the same for every fork: workspace and gross-profit maths, statistics, the Brand Brain loader, the playbook card search, the orchestrator and these pack commands.

## Tune for one brand, without forking

A brand overrides any knob in `clients/<brand>/tuning.yaml`. Anything it leaves out keeps the pack default.

```bash
python -m core.pack tune my-brand                                    # list every knob, its value and why it exists
python -m core.pack tune my-brand creative.library_min_spend 25000   # only ads with ₹25K+ enter the creative library
python -m core.pack tune my-brand spend.incrementality_band "[0.6, 0.9]"
```

Values outside the pack's range are refused. Safety rules can only get stricter: no budget jump above 20% in 48 hours, no kill before 1.5× target CPA, no autonomy above level 2.

## Fork to make it yours

```bash
python -m core.pack fork my-media-buyer --name "My Media Buyer"   # copies this folder to agents/my-media-buyer/
```

Then edit anything in `agents/my-media-buyer/`, and point a brand at it with `agent: my-media-buyer` in `clients/<brand>/workspace.yaml`. The fork records which agent and version it came from.

To share it, export a zip with no client data and no keys:

```bash
python -m core.pack export my-media-buyer
```

## The skills

| Skill | What it does |
|---|---|
| signal-qa | Checks that the pixel and Conversions API are trustworthy before anything else runs |
| data-analyst | Meta's claim against store sales, gross profit by month, audiences, funnel stage, age, gender and placement, each adjusted for season |
| creative-intel | Builds the creative library, labels every ad and maps every video's script with Gemini, then tests hooks, angles, scripts, length and copy against results, per audience and placement |
| account-auditor | Structure, learning phase, fatigue and hygiene against the brand's spend level |
| decision-planner | Replays every past budget, pause and launch call, models spend scenarios, writes this week's tickets |
| experiment-manager | Designs tests the budget can actually judge |
| deployer | After owner approval only: makes the exact approved change, with snapshots and rollback |
| record-keeper | Audit trail, reports and the dashboard data |

## Profit to Meta (off by default)

Sends each paid order's gross profit to the brand's Meta dataset as `AIB_GrossProfit` (and `AIB_GrossProfit_NewCustomer`),
beside the store's own `Purchase` event, which is never touched (rules.md R14). One switch per brand, `capi.send` in
`clients/<brand>/tuning.yaml`, default false; `capi.route` picks this computer (batch, on each always-on tick) or the
Cloudflare worker. Only the owner can turn it on, from the console's Profit to Meta screen, after four safety checks pass.
Owner guide: `docs/agent-pack/PROFIT_TO_META.md`. Code: `core/capi/` (maths and sender), `workers/profit-capi-worker/`.

## Guarantees every fork keeps

- No Meta write without a validated ticket and an owner approval in the ledger.
- No maths in the model.
- No ticket rests on simulated data.
- Brand data, keys and outputs stay in `clients/<brand>/`, which git ignores.

## What ships to every brand, and what stays with one brand

The pack is general D2C. Nothing in `agents/` or `core/` may name a client or assume one category or country
(a test fails if a client's name appears). Everything about one brand lives in `clients/<brand>/` and is learned
by asking the owner, never by editing the pack.

| Goes in the pack (every brand) | Stays in `clients/<brand>/` (one brand) |
|---|---|
| The questions to ask (`data_contract.yaml` asks, `runtime/onboard.md`) | The owner's answers (`connections.yaml`, `brand_brain/`, `tuning.yaml`) |
| Store presets (Shopify export, Shopify API, WooCommerce API) | That store's mapping (`inputs/store_mapping.yaml`) |
| Event lists: global, plus India, US, UK and Gulf festival presets | The brand's own sale names (`inputs/calendar_rules.yaml`) and its confirmed calendar |
| Safe defaults and ranges (`tuning.yaml`), privacy switch on | The brand's overrides, including turning order-level reads off |
| Checks and reports | The brand's warehouse, sync reports and decisions |

Products are described in two levels for any category: `product_group` (broad, e.g. Women, Skincare, Gold) and
`product_type` (narrow, e.g. Dresses, Serums, Earrings). A brand teaches the agent its own words for them in
`inputs/product_aliases.yaml`. Known gap: spend bands in the Brand Brain are in rupees (fixed in Phase 4).

