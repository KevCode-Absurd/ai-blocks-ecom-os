# Running many brands: agencies and freelancers

One install of AI Blocks D2C OS can run every brand you manage. Each brand gets its own folder, keys, data, memory, schedule and console
view, and the code stops any run for one brand from reading another brand's folder. A single-brand install is just an
agency with one brand, so you can start with one and add more later.

## Set up

1. Run setup (`setup.cmd`, `bash setup.sh`, or `/setup` in Claude Code) and pick **"I run ads for several brands"**.
   Give your agency's name and the brand you want to start with.
2. Finish that brand's checklist first (`python -m core.pack next`). The first brand teaches you the steps; the rest go
   faster.
3. Add the next brand:

```bash
python -m core.pack add-brand        # asks for the brand's name, store, currency, website and ad account
```

Or in Claude Code: `/add-brand Lumen Skin`.

## Day to day

| Task | Command | In the console |
|---|---|---|
| See every brand and its setup progress | `python -m core.pack brands` | The brand menu (top left), and the Setup screen |
| Work on one brand | `python -m core.pack switch <brand>` | Pick it in the brand menu |
| One brand's next setup step | `python -m core.pack next <brand>` | Setup screen |
| Is everything healthy? | `/status all` in Claude Code | Status bar, per brand |
| Wake every brand on a schedule | `python -m core.alwayson install all` (prints one command for you to run) | Agent screen, per brand |

Every command works on the **active brand** unless you name another. Switching in the console changes the active brand
for the command line too, and the other way round.

## The brand wall

- Each brand's data lives only in `clients/<brand>/`: its warehouse, brand brain, inputs, outputs, memory, decision
  ledger and `.env`.
- Code reaches brand files only through `core.pack.agency.BrandScope`, which refuses any path outside the brand's
  folder, including another brand's.
- Each brand's always-on worker holds its own lock (`clients/<brand>/alwayson.lock`). With `install all`, one task wakes
  the brands one after another, and a failure in one never stops the others.
- Lessons stay with their brand. What one account teaches the agent (kill lines, budget steps, audiences, creative
  elements) is learned from that account only. The shared playbook cards improve from outcomes, but they never carry
  one client's numbers into another's.

## Keys and access, per client

- Make a **separate read-only Meta system user and token for each client's ad account** (docs/PERMISSIONS.md,
  section 2), and put it in that brand's own `clients/<brand>/.env`. Never reuse one client's token for another.
- If a client gives you access through their Business Manager as a partner, the system user still lives in their
  Business Manager, with view-only access to their one ad account.
- Store exports and cost sheets go in that brand's `inputs/`. Hash or drop customer names, emails and phones first.

## Approvals per client

Each brand has its own `approvals.yaml`, so each client can approve their own changes in their own channel, or you can
approve all of them from one channel. The agent only ever messages the people listed in that brand's file.

## Reporting to a client

- The full analysis for a brand, in that brand's colours: `clients/<brand>/outputs/report/index.html`. Send it as a
  file, or print it to PDF.
- This week's plan: `clients/<brand>/outputs/agent/brief.md`.
- A handover pack with only that client's data: `python -m core.pack.bundle <brand> --out dist`. Its key scan stops the
  build if a key, a local path, or a name you pass with `--forbid-name` (say, your other clients) would ship.

## Billing your own time

The agent runs on your Claude plan. Scheduled work (sync, rules, checks) is scripts and does not use the plan. The AI runs
when you ask a question or run a review: one heavy history review per new brand, then a light weekly review each week.
Each brand also has a daily cap on AI runs (tuning `alwayson.max_ai_runs_per_day`), so one busy client cannot use up
the plan. If you run many brands, a Max plan gives more room than Pro.
