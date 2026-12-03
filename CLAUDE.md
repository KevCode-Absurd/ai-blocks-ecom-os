# Working in this folder (for Claude Code)

This is **AI Blocks D2C OS**: one app for a D2C brand. Brand Brain, Meta and Google ads, creative, landing pages and
CRO, SEO, email/SMS/WhatsApp/push, stock and reorder, and the founder money view. Brand workspaces are in
`clients/<brand>/`. Read `docs/README.md` (the guide index) and `docs/SPEC.md` before changing anything.

## Map
- Area engines: `core/engine/` (one `*_desk.py` or module per area). Meta agent: `agents/d2c-meta-media-buyer/`.
- Console server and routes: `core/console/*.py`. UI (plain JS, no build): `core/console/ui/`, one `screens/<id>.js`
  per screen. Desktop app: `core/desktop/`. Playbook cards: `knowledge/playbooks/<area>/`.
- Tests: `core/test/`. One area: `python -m pytest core/test/test_<area>.py -q -p no:cacheprovider`. All:
  `python -m pytest core/test -q`. Tests run with `ECOMOS_AI_OFF=1` and fake model callables.
- Current plans: `docs/prds/`. UI rules: `core/console/DESIGN.md`. Contracts the tests keep: `docs/IMPROVING.md` section 8.

## First run
If `.venv` is missing, or `python -m core.pack brands` shows no brand (or only `example-brand`), offer `/setup` before
anything else. The slash commands in `.claude/commands/` cover the common jobs: `/setup`, `/add-brand`, `/brand`,
`/onboard`, `/weekly`, `/ask`, `/status`.

## Which brand
One install can run many brands (an agency). Every command works on one brand; the active one is in
`agency/active_brand` (`python -m core.pack brands`). In an agency install, say which brand you are working on before
you run anything, and never carry a fact, a number or a file from one brand into another.

## Never
- Never call a Meta tool or endpoint that creates, updates, activates, pauses or deletes anything, unless the owner has
  approved that exact ticket in this session and the brand is at autonomy level 2. Read-only tools only by default.
- Never send, schedule or publish to customers or a live store (email, SMS, WhatsApp, push, theme, page). Drafts only.
- Never print, copy, log or paste a key or token (`.env`, `META_ACCESS_TOKEN`, `GEMINI_API_KEY`). Say only whether one exists.
- Never ask for an Anthropic API key. The app runs on the owner's Claude plan.
- Never edit the decision ledger (`warehouse.duckdb`, table `decision_ledger`) or the expert log (`expert/inputs.jsonl`)
  by hand. Both are hash-chained.
- Never use files in `brand_brain/archive/`, `inputs/simulated/` or names containing `_test` for an answer.
- Never move brand data out of `clients/<brand>/`, and never copy one brand's data into another's folder.
- Never put a client's name, domain or SKU in `core/`, `agents/`, `docs/`, `knowledge/` or tests.
- Never change a safety rule (`rules.md`, `validators.py`) or a guardrail setting without the owner asking.
- Never turn on `alwayson.send` or `act.dry_run false`, or install a scheduled task, without the owner's yes.

## Always
- Every number comes from a script, a query or read-only Python on the brand's files. No arithmetic in your head.
- Say what each number is, its dates and its source in plain words; Meta's claim is a floor, the store total a ceiling.
- Write for the owner at a grade 8 to 9 reading level, with no internal labels and no em dashes.
- AI writes the copy; the Brand Brain is only the source of facts and the checker. Model calls go through
  `core/models.complete` (`claude -p` on the owner's plan).

## Common tasks
| Task | Do this |
|---|---|
| Onboard a new business | Follow `agents/d2c-meta-media-buyer/runtime/onboard.md`, or the skills in `.claude/skills/` |
| Pull Meta data | `python -m core.pack pull <brand> --account act_<id>` (read-only token), or `agents/d2c-meta-media-buyer/runtime/meta_pull_via_connector.md` with the Meta Ads connector |
| Run the weekly review | `python -m core.runtime.run clients/<brand> --job weekly_review --engine subscription --model claude-opus-5-5` |
| Answer a question | `python -m core.runtime.ask clients/<brand> "<question>"`, or read the latest outputs and answer the same way |
| Interview the owner | Follow `agents/d2c-meta-media-buyer/runtime/interview.md` |
| Rebuild the report | `python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/build_owner_report.py clients/<brand>` |
| Build the account history report | `python -m core.pack history <brand>` (HTML + PDF in `clients/<brand>/outputs/account_history/`; console: Meta Ads > Account history) |
| Record a decision | `python -m core.pack.decide approve|reject <brand> <ticket> --why "..."` (the owner's words only) |
| Set up from scratch | Follow `docs/START_HERE.md` step by step with the owner |
| Switch on the always-on agent | `python -m core.alwayson init <brand>`, then `python -m core.alwayson install <brand>` (prints the scheduler command; the owner runs it) |
| See what the always-on agent is doing | `python -m core.alwayson status <brand>` or the console's Agent screen |
| Open the console | `python -m core.console` (http://127.0.0.1:8767) or `python -m core.desktop` |
| Check everything | `python -m core.pack doctor <brand>` and `python -m pytest core/test -q` |
