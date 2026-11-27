---
description: Set up the Meta media-buying agent from scratch, one step at a time (one brand or an agency)
argument-hint: "[brand id, to continue a brand already started]"
---

Walk the owner from this unzipped folder to a working, always-on agent. Go one step at a time, in plain words (grade 8
to 9), and check each step before moving on. Follow `docs/START_HERE.md`; this is the short version.

1. **Installed?** If `.venv` is missing, tell them to double-click `setup.cmd` (Windows) or run `bash setup.sh`
   (Mac, Linux), and stop until it finishes. Otherwise use `.venv` for every command.
2. **Who and which brand.** Run `python -m core.pack brands`. If there is no brand yet (or only `example-brand`), ask
   in one message:
   - Are you running your own brand, or ads for several brands (agency or freelancer)?
   - If an agency: your agency's name, and which brand to set up first.
   - The brand's name, its store platform (shopify, woocommerce, magento, bigcommerce, custom), its currency, its
     website, and its Meta ad account id (`act_...`, from the Ads Manager address bar; it can come later).
   Then run `python -m core.pack setup --who <owner|agency> [--agency-name "..."] --brand-name "..." --store ... --currency ... [--website ...] [--account act_...] --yes`.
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
   - **First history review:** it is the heaviest run on their plan (20 to 40 minutes). Say so, then run
     `python -m core.runtime.run clients/<brand> --job history_review --engine subscription --model claude-opus-5-5`.
   - **Always-on:** `python -m core.alwayson init <brand>`. For the schedule, run `python -m core.alwayson install <brand>`
     (or `install all` for an agency) and show them the command it prints. They run it themselves; you never install a
     scheduled task.
4. After each step, run `python -m core.pack next` again and say what is done and what is next.
5. When it is all done, tell them to open the console (`open-console.cmd`, `bash open-console.sh`, or
   `python -m core.console`) at http://127.0.0.1:8767, and to read this week's plan in `clients/<brand>/outputs/agent/brief.md`.

Never, without the owner's yes in this chat: turn on sending (`alwayson.send`), set `act.dry_run false`, install a
scheduled task, or call any Meta tool that changes the ad account.
