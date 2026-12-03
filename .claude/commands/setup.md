---
description: Set up AI Blocks D2C OS from scratch, one step at a time (one brand or an agency)
argument-hint: "[brand id, to continue a brand already started]"
---

Walk the owner from this unzipped folder to a working, always-on agent. Go one step at a time, in plain words (grade 8
to 9), and check each step before moving on. Follow `docs/START_HERE.md`; this is the short version.

**Prefer one of the two full setup skills.** Both ask every question up front through the setup interview
(`python -m core.pack intake <brand> next|answer|apply`), skip what does not apply to the brand's country, store,
payments and shipping, then write `clients/<brand>/setup/plan.md` with each source's steps:

- `.claude/skills/media-buyer-setup/SKILL.md`: **ads only.** For an agency or freelancer running a client's ads, or an
  owner who only wants the ads managed. Ends with break-even ROAS and the target.
- `.claude/skills/founder-brand-setup/SKILL.md`: **a founder's own brand.** The media buyer plus founder mode: net
  income line by line, break-even at today's price and blended, tax, stock and cash.

If you cannot tell which, ask: "Only the ads managed, or also profit and loss, cash and stock?" Both read the shared
lessons in `agents/d2c-meta-media-buyer/setup/lessons.md`. Use the steps below only for a quick ads-only setup without
the interview.

1. **Installed?** If `.venv` is missing, tell them to double-click `setup.cmd` (Windows) or run `bash setup.sh`
   (Mac, Linux), and stop until it finishes. Otherwise use `.venv` for every command.
2. **Who and which brand.** Run `python -m core.pack brands`. If there is no brand yet (or only `example-brand`), ask
   in one message:
   - Are you running your own brand, or ads for several brands (agency or freelancer)?
   - If an agency: your agency's name, and which brand to set up first.
   - The brand's name, its store platform (shopify, woocommerce, magento, bigcommerce, custom), its currency, its
     website, and its Meta ad account id (`act_...`, from the Ads Manager address bar; it can come later).
   - Where it sells: India with mostly cash on delivery (`india_cod_heavy`), India mostly prepaid (`india_prepaid`;
     ask if they take any COD at all), or the US or elsewhere, prepaid by card (`global_prepaid`). This sets the losses
     after the sale: COD orders that come back (RTO) count in India; in the US there is usually no RTO, and chargebacks
     count instead. Each loss can be switched on or off later on the console's Costs screen.
   Then run `python -m core.pack setup --who <owner|agency> [--agency-name "..."] --brand-name "..." --store ... --currency ... --market <market> [--cod yes|no] [--website ...] [--account act_...] --yes`.
   For a brand made before this question existed: `python -m core.pack losses <brand> --market <market> [--cod yes|no]`.
   If `$ARGUMENTS` names a brand, continue that one instead (`python -m core.pack switch $ARGUMENTS`).
3. **The checklist.** Run `python -m core.pack next`. It lists every step, done or not, with the command for the next
   one. Work down it:
   - **Meta, read-only:** walk them through `docs/PERMISSIONS.md` section 2. They paste the token into
     `clients/<brand>/.env` themselves. Never ask them to paste a token into this chat, and never read `.env` aloud.
     If they would rather not make a token, use Claude's Meta Ads connector
     (`agents/d2c-meta-media-buyer/runtime/meta_pull_via_connector.md`) and set `meta.route: mcp` in
     `clients/<brand>/connections.yaml`.
   - **Ad history:** `python -m core.pack pull <brand> --account act_<id>` (read-only).
   - **Orders and costs:** help them export orders (`docs/DATA_CONTRACT.md`), drop the file in `inputs/drop/`, and add
     costs (`python -m core.pack costs <brand> <file> --activate`) or category margins.
   - **First sync:** `python -m core.pack sync <brand>`, then `python -m core.pack doctor <brand>`. Read the sync report
     with them: Meta's days add up, no duplicates, revenue matches their own report.
   - **Margins and targets:** run `/onboard <brand>`.
   - **Shipping data (optional):** if they have a courier (Shiprocket, Delhivery, ShipStation, AfterShip) or their
     store keeps delivery status, they can save `clients/<brand>/inputs/shipments.csv` (order_id and status at least).
     The console's Shipping screen then shows where orders fail and proposes location, COD and profit-value changes.
     Some brands will not have it; that is fine, everything else works without it.
   - **First history review:** it is the heaviest run on their plan (20 to 40 minutes). Say so, then run
     `python -m core.runtime.run clients/<brand> --job history_review --engine subscription --model claude-opus-5-5`.
   - **Always-on:** `python -m core.alwayson init <brand>`. Then ask two things in one message (a choice box if you have one):
     1. **Where should it run?**
        - **On this computer, in the background (free).** No windows pop up. It checks only while this computer is on
          and awake, and uses their own Claude plan. If the laptop is shut or asleep, checks wait until it wakes.
        - **Hosted by AI Blocks (paid, coming soon).** Runs all day and night with the laptop off, and sends approvals to
          their phone. It is not live yet: say so, offer to note their interest, and set up the free option for now.
        - **Only when I open it.** No schedule. Nothing runs until they open the console or ask here.
     2. **How often should it check?** Every 5, 15, 30 or 60 minutes. Suggest 15: enough for ad checks, lighter on
        battery and their plan. The daily sync and Monday review keep their own times either way.
     For the free option, run `python -m core.alwayson install <brand> --every <minutes>` (or `install all` for an agency)
     and show them the command it prints. On Windows it also writes `run_tick_hidden.vbs`, so the task runs with no
     window. They run the command themselves; you never install a scheduled task. To change how often later, run
     install again with a new `--every` and they run the new command (it replaces the old task).
4. After each step, run `python -m core.pack next` again and say what is done and what is next.
5. When it is all done, offer the other areas (Google ads, creative, SEO, pages, email and SMS): `docs/START_HERE.md`,
   step 8. Then tell them to open the console (`open-console.cmd`, `bash open-console.sh`, or
   `python -m core.console`) at http://127.0.0.1:8767, and to read this week's plan in `clients/<brand>/outputs/agent/brief.md`.

Never, without the owner's yes in this chat: turn on sending (`alwayson.send`), set `act.dry_run false`, install a
scheduled task, or call any Meta tool that changes the ad account.
