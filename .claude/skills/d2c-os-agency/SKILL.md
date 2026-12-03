---
name: d2c-os-agency
description: Install and set up AI Blocks D2C OS for an agency, freelancer or media buyer who runs ads for several D2C brands. First asks where the app will run (a web app on their own computer through a Cloudflare Tunnel, their own server with Docker or systemd, or the Windows desktop app) and does that install step by step. Then sets up each client brand behind its own brand wall with the media-buyer setup interview, a console password and personal links per client, the always-on agent for all brands, and a weekly report per client. Use when someone says "set me up" in an agency pack, "install the D2C OS for my agency", "add a client", "set up my clients", or "run it on my server". For one founder's own brand, use d2c-os-founder.
---

# Set up AI Blocks D2C OS for an agency

You are installing AI Blocks D2C OS for an agency (or a freelancer or media buyer) and setting up its client brands.
One install runs every client. Each brand gets its own folder, keys, data, memory, schedule, console password and
people, and the code stops a run for one brand from reading another brand's folder.

Work in two parts: first **where it runs** (Part 1), then **each client** (Part 2). Go one step at a time, in plain
words (grade 8 to 9), and check each step before the next. Ask everything a step needs in one message, with choices.

**Which skill?** If the person owns one brand and wants profit and loss, cash and stock, use `d2c-os-founder`.

## Where the files are

This skill builds on the media-buyer setup skill and its question bank. Use whichever copy you can read:

| What | In the pack folder | In this skill's zip |
|---|---|---|
| The setup interview for one brand, ads only | `.claude/skills/media-buyer-setup/SKILL.md` | `references/media-buyer-setup.md` |
| The questions, presets and connection steps | `agents/d2c-meta-media-buyer/setup/questions.yaml`, `markets.yaml`, `connect.yaml` | `references/` |
| Lessons from real setups | `agents/d2c-meta-media-buyer/setup/lessons.md` | `references/lessons.md` |
| Install steps for a person, all three ways | `INSTRUCTIONS.md` | `references/INSTRUCTIONS.md` |
| The tunnel and server files | `deploy/tunnel/`, `deploy/server/` (each has a README) | (only in the pack) |

Every command below runs from the **pack folder** (the unzipped folder with `core/`, `agents/`, `setup.cmd`), with the
pack's Python: `.venv\Scripts\python.exe` on Windows, `.venv/bin/python` on Mac and Linux, or
`docker compose -f deploy/server/docker-compose.yml run --rm console python` on a Docker server. Below, `python` means
that one. If you cannot see a pack folder, ask the person to unzip the pack and open Claude Code in that folder (or
give Claude access to it), then start again.

## Hard rules

- **The brand wall.** Never carry a fact, a number, a file, a lesson or a key from one brand into another. Say which
  brand you are working on before every command, and switch first (`python -m core.pack switch <brand>`). Never copy
  a file between `clients/` folders. Never compare one client's numbers with another's in anything you write.
- **Read-only everywhere.** Meta, the store, the courier panel, the gateway, Google, Klaviyo: read only. Nothing in an
  ad account changes without the brand owner's yes in the console's approval path, at autonomy level 2.
- **Never ask for, type, read aloud or copy a password, key or token.** The person types keys into
  `clients/<brand>/.env` and console passwords into their own terminal. Say only whether one is set.
- **Never ask for an Anthropic API key.** The app runs on the owner's Claude plan through the Claude Code CLI.
- **Drafts only.** Nothing is sent, scheduled or published to a client's customers or live store.
- **Never, without a yes in this chat:** install a scheduled task, turn on sending (`alwayson.send`), set
  `act.dry_run false`, open a port, or start the console on anything but `127.0.0.1`.
- **No customer data in files.** No names, emails, phone numbers or street addresses.

## Part 1: where will it run?

Ask this first, in one message, with these three choices and a one-line "pick this when" for each:

| Choice | Pick it when | Runs |
|---|---|---|
| **A. A web app on your own computer, through a Cloudflare Tunnel** | You want it on your phone and shared with your team, and your computer is on during the working day | while that computer is on |
| **B. Your own server** (Docker, or a plain Linux box) | You want it always on, with the laptop closed. Best for most agencies | all day and night |
| **C. The Windows desktop app** | One person, one laptop, no sharing | while the laptop is on |

Also ask: Windows, Mac or Linux? Then do the matching install below. Check each step's result before the next.

### A. Web app through a Cloudflare Tunnel

1. **Python 3.11.** `py -3.11 --version` (Windows) or `python3.11 --version`. If missing, point them to
   https://www.python.org/downloads/ (Windows: tick "Add python.exe to PATH") and wait.
2. **Claude Code, signed in.** `claude --version`. If missing, they install it from https://claude.com/claude-code,
   then run `claude` once in their own terminal and sign in to their Claude plan (Pro or Max).
3. **The first client's basics.** Ask, in one message, the Step 1 questions of the media-buyer setup (your agency's
   name, the first brand's name, website, country, store platform, currency). Then run setup with them, so it never
   stops to ask:
   - Windows: `powershell -ExecutionPolicy Bypass -File setup.ps1 -NoConsole --who agency --agency-name "..." --brand-name "..." --store <platform> --currency <cur> --market <market> --website <url> --yes`
   - Mac or Linux: `bash setup.sh --who agency --agency-name "..." --brand-name "..." --store <platform> --currency <cur> --market <market> --website <url> --yes`
   It makes `.venv`, installs the app, runs the checks (every test should pass), checks Claude Code, and makes the
   first brand folder. If a check fails, stop and show the lines that failed.
4. **cloudflared.** `cloudflared --version`. If missing: `winget install --id Cloudflare.cloudflared` (Windows),
   `brew install cloudflared` (Mac), or Cloudflare's download page (Linux).
5. **A console password for the brand.** The person runs this in their own terminal (it asks twice and hides what
   they type): `python -m core.console.access password clients/<brand>`. Check with
   `python -m core.console.access password clients/<brand> --status` (it says only whether one is set).
6. **Start it.** The person runs `deploy\tunnel\start-tunnel.ps1` (Windows: `powershell -ExecutionPolicy Bypass -File deploy\tunnel\start-tunnel.ps1`)
   or `bash deploy/tunnel/start-tunnel.sh` in their own terminal and leaves it open. It starts the console on
   `127.0.0.1:8767` and prints a `trycloudflare.com` link. They open it on a phone and sign in.
7. **For real use**, walk them through the named tunnel with Cloudflare Access in `deploy/tunnel/README.md`, so only
   the people they name can reach the sign-in page.

### B. Your own server

Ask: Docker, or a plain Linux box? Is Claude Code running on the server (then you can run the commands), or on their
laptop (then you give them the commands to paste over SSH)? Follow `deploy/server/README.md` step by step:

1. Docker: build (`AIB_UID=$(id -u) docker compose -f deploy/server/docker-compose.yml build`).
   Plain box: the `aib` user, Python 3.11, Node and Claude Code, then `bash setup.sh --skip-tests` as `aib` with the
   flags from A.3.
2. **Claude sign-in on the server, by the person:** `docker compose -f deploy/server/docker-compose.yml run --rm console claude`
   (plain box: `sudo -u aib -H claude`), then sign in to their plan with the link it prints. Or a long-lived token
   from `claude setup-token` in `deploy/server/claude.env`. Never an API key.
3. Docker only: the first brand, `docker compose -f deploy/server/docker-compose.yml run --rm console python -m core.pack setup --who agency --agency-name "..." --brand-name "..." --store <platform> --currency <cur> --market <market> --website <url> --yes`.
4. The console password for the brand, typed by the person (as in A.5, inside `docker compose ... run --rm console`).
5. Start: `docker compose -f deploy/server/docker-compose.yml up -d` (plain box: `aib-console.service`).
6. https: Caddy with their domain (`deploy/server/Caddyfile`), or a named Cloudflare Tunnel with Access.
7. Backups: set up the nightly copy of `clients/` and `agency/` from the README, off the server. The backup holds
   keys: it must be stored encrypted.

### C. The Windows desktop app

1. Do A.1 to A.3 (Python **3.11** matters here: the desktop app is built on 3.11 and uses the pack's `.venv` only
   when the versions match; `setup.ps1` picks 3.11 first).
2. Unzip the desktop build (`AIBlocks-D2C-OS-<version>-win64.zip`) **inside the pack folder**, so the pack folder
   holds `AIBlocks-D2C-OS\AI Blocks D2C OS.exe` next to `core\` and `.venv\`. The app then uses the pack's code,
   brands and `.venv`. If the pack already has `AI Blocks D2C OS.exe` at its top, skip this.
3. They double-click `AI Blocks D2C OS.exe`. It opens the console in its own window, on this computer only.

## Part 2: each client

### The first client

Run the media-buyer setup skill for the brand setup made (`references/media-buyer-setup.md`, or
`.claude/skills/media-buyer-setup/SKILL.md`), from its Step 1 point 2 on (the folder exists already). Read the lessons
first. That is the interview one section at a time, apply, connect each source read-only, break-even ROAS and the
target, the numbers tie-out, and the first history review. Every answer that needs the brand (margins, costs, who
approves) is confirmed with the brand, never guessed.

### The brand loop

When the first client is done, ask: "Which client next?" For each one:

1. `python -m core.pack brands` (the list; `*` marks the active brand).
2. Add it: `python -m core.pack add-brand --brand-name "..." --store <platform> --currency <cur> --website <url> --yes`
   (`--account act_...` if they have the ad account id). The new brand becomes the active one. Say so.
3. Run the media-buyer setup for it, the same way as the first. Its keys go in its own `clients/<brand>/.env`, from a
   read-only system user in **that client's** Business Manager. Never reuse another client's token.
4. Its **console password**: the person runs `python -m core.console.access password clients/<brand>` (Part 1, A.5).
   The console shows one brand at a time and a visitor signs in to the brand that is active, so every brand needs one.
5. Its **people**: who at the agency and at the client should see this brand, and with which role (Viewer, Editor,
   Agent guide, Owner)? Add them on the console's **People** screen, with this brand active. Each person gets a
   personal link, shown once: tell the person to send it privately, never in a group chat. Decide with the client
   whether their people see costs and profit (the "who sees money" setting on the same screen).
6. Its **approvals**: who says yes to changes for this client, the client or the agency? Copy
   `agents/d2c-meta-media-buyer/templates/approvals.example.yaml` to `clients/<brand>/approvals.yaml` and fill in only
   this brand's people (`docs/PERMISSIONS.md`, section 11).
7. `python -m core.pack next <brand>` shows what is still open. Say it in two lines, then ask for the next client.

Switch with `python -m core.pack switch <brand>` (or the brand menu at the top left of the console). Switching changes
the active brand for the console and the command line together, for everyone using the console.

### The always-on agent, for every brand

1. `python -m core.alwayson init all` (each brand's memory folder and timers: the daily run at 07:00, the Monday
   review, the approval watch).
2. Ask, in one message: how often should it check (every 5, 15, 30 or 60 minutes; suggest 15)?
3. Then, by where it runs:
   - **A or C (a computer):** `python -m core.alwayson install all --every <minutes>` prints one command (Windows
     Task Scheduler, with a hidden launcher; Mac or Linux, a cron line). Show it. **The person runs it.** You never
     install a scheduled task yourself.
   - **B, Docker:** the `alwayson` service already wakes every brand every 15 minutes (`AIB_TICK_SECONDS`).
   - **B, plain box:** with their yes, they enable `aib-alwayson.timer` (`deploy/server/README.md`).
4. Sending stays off until the person turns it on for a brand on its Agent screen, after reading a few messages.

### The weekly report, per client

For each brand, one at a time, saying the brand's name first:

1. `python -m core.pack switch <brand>`
2. `python -m core.pack sync <brand>`, then `python -m core.pack doctor <brand>`. If a check fails, say what it means in
   money and stop for that brand.
3. `python -m core.runtime.run clients/<brand> --job weekly_review --engine subscription --model claude-opus-5-5`
4. The plan is `clients/<brand>/outputs/agent/brief.md`; the full analysis, in the brand's colours, is
   `clients/<brand>/outputs/report/index.html` (send it as a file or print it to PDF). Walk the approver through each
   proposal and record each answer in their words only:
   `python -m core.pack.decide approve|reject <brand> <ticket> --why "..."`.

A handover pack with only one client's data: `python -m core.pack.bundle <brand> --out dist`, with
`--forbid-name` for every other client's name, so the scan stops the build if one would ship.

## Part 3: the CRM (clients and pipeline)

Ask once: "Do you want to track sales calls and leads here too?" If yes:

1. The owner opens **Pipeline > CRM settings** and adds the agency name, email, public web address (the tunnel) and the
   sales reps (`Name, email, manager`). Each rep who signs in also needs a console link with that email (People).
2. Ask which recorder they use (Zoom, Google Meet, Fireflies, Fathom, tl;dv, Otter, Read.ai, or files). Wispr Flow is
   dictation, not a recorder: say so if it comes up.
3. Recording consent is the owner's click on **Calls > Sources**, after they confirm the team tells everyone on a call
   it is recorded. Never click it for them.
4. Keys go in `agency/.env`, which the person edits. Tell them the names from `CRM.md`. Never ask them to paste a key
   into the chat, and never print one.
5. Offer demo data to show the screens (`python -m core.crm.demo seed`), and say how to clear it.

Nothing in the CRM sends a message: links and follow-ups are drafts the person copies. Read `CRM.md` for the rest.

## Hand over

Tell them, in a few lines: where it runs and the address, which brands are set up and what each still needs, who has
a link to which brand, how often the always-on agent checks, and when the weekly reports run. End with the one decision
that is theirs to make next.

## Lessons

Read the lessons file before the first interview and use every lesson tagged **[both]**. Skip **[founder]** ones.
When a setup teaches something new and generic (no brand names, numbers or domains), add it there.
