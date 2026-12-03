# Setting up AI Blocks D2C OS, step by step

This page takes you from the unzipped folder to the app running with your first brand. Pick one of the three ways in
step 2, do only that part, then go on to step 4.

**The easy way:** let Claude do it with you. Do step 1, add one of the two skills (step 3), open Claude in this folder
and say **"set me up"**. Claude asks where it should run, does the install with you, then asks the setup questions.
You still type your own passwords and keys: Claude never asks for them.

**Time:** 30 to 60 minutes to install. Connecting your data and the first review take longer, mostly waiting.

## 1. Before you start

You need:

- **A Claude plan** (Pro or Max). The app's AI runs on it. You never need an API key.
- **Admin on your Meta Business account**, to make a read-only user for the ad account.
- **Your store's orders** (a store key or an export) and **your product costs** (a cost sheet, or a margin per
  product type).
- **This folder unzipped** somewhere simple, such as `Documents\AI Blocks D2C OS` on Windows or `~/aiblocks` on a Mac.
  Keep everything in it together. Do not move single files out.

## 2. Pick how it runs

| Way | Pick it when | Go to |
|---|---|---|
| **A. A web app on your own computer, through a Cloudflare Tunnel** | You want it on your phone or shared with your team, and your computer is on during the day | Part A |
| **B. Your own server** | You want it always on, with your laptop closed. Best for agencies | Part B |
| **C. The Windows desktop app** | You work on one Windows laptop and want it to feel like an app | Part C |

You can change later: your brand folders (`clients/`) move with you.

---

## Part A. A web app through a Cloudflare Tunnel

### A1. Install Python 3.11

- **Windows:** go to https://www.python.org/downloads/ , pick the newest **3.11** release, and run the "Windows
  installer (64-bit)". On the first screen, tick **"Add python.exe to PATH"**, then **Install Now**. Check: open
  PowerShell and type `py -3.11 --version`. It should say `Python 3.11.x`.
- **Mac:** download the macOS installer for 3.11 from the same page and run it. Check: `python3.11 --version`.
- **Linux:** `sudo apt-get install python3.11 python3.11-venv` (or your system's package). Check: `python3.11 --version`.

### A2. Install Claude Code and sign in

1. Install it from https://claude.com/claude-code (follow the steps for your system).
2. Open a terminal (PowerShell on Windows, Terminal on Mac) and type `claude`.
3. Pick "Claude account" and sign in to your Claude plan in the browser window that opens. Then type `/exit`.

Check: `claude --version` prints a version number.

### A3. Run setup

- **Windows:** double-click **`setup.cmd`** in this folder.
- **Mac or Linux:** open a terminal in this folder and run `bash setup.sh`.

Setup makes a private Python environment (`.venv`), installs the app, runs its checks (every test should pass), checks
Claude Code, then asks who you are and makes your first brand folder. Answer the questions; skip what you do not know
yet. When it asks "Open the console now?", say yes to try it on this computer.

### A4. Install cloudflared

- **Windows:** in PowerShell, `winget install --id Cloudflare.cloudflared`, then open a new PowerShell window.
- **Mac:** `brew install cloudflared` (get Homebrew from https://brew.sh if you do not have it).
- **Linux:** the package for your system from
  https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/

Check: `cloudflared --version`.

### A5. Start the tunnel

- **Windows:** in PowerShell, in this folder: `powershell -ExecutionPolicy Bypass -File deploy\tunnel\start-tunnel.ps1`
- **Mac or Linux:** `bash deploy/tunnel/start-tunnel.sh`

The first time, it asks you to set a **console password** for your brand (10 or more characters, typed twice, never
shown). Agencies: it also lists every other brand without one. Set one for each, because whoever opens the link signs
in to the brand that is active.

Then it starts the console (on this computer only) and prints a link like `https://some-words.trycloudflare.com`.
Open it on your phone, sign in with the password, and choose "Add to Home screen". Leave the window open: closing it
stops the link.

### A6. For real use: a fixed address with Cloudflare Access

A quick link changes every time and anyone with it reaches the sign-in page. For a fixed address on your own domain,
where only people you name can reach the sign-in page, follow `deploy/tunnel/README.md`, "For real use". It takes
about 20 minutes, once.

Now go to step 3.

---

## Part B. Your own server

Pick **Docker** (simplest) or **a plain Linux box**. Both are written out in full in `deploy/server/README.md`. The
short version for Docker:

### B1. Get a server and Docker

1. Rent a small Linux server (Ubuntu 24.04, 2 CPUs, 4 GB memory, 40 GB disk) from any cloud company.
2. Install Docker with its Compose plugin: https://docs.docker.com/engine/install/ . Check: `docker compose version`.
3. Copy this folder to the server (for example with `scp` or an SFTP app), into `/opt/aiblocks-d2c-os`.

### B2. Build, sign in, set up

Run these from the folder, one at a time:

```bash
cd /opt/aiblocks-d2c-os
AIB_UID=$(id -u) docker compose -f deploy/server/docker-compose.yml build
docker compose -f deploy/server/docker-compose.yml run --rm console claude
docker compose -f deploy/server/docker-compose.yml run --rm console python -m core.pack setup
docker compose -f deploy/server/docker-compose.yml run --rm console python -m core.console.access password clients/<brand>
docker compose -f deploy/server/docker-compose.yml up -d
```

- The `claude` line signs Claude in to your plan, once. It prints a link: open it on your own computer, sign in, and
  paste the code back. Type `/exit` when done. (Or use a long-lived token from `claude setup-token`, see
  `deploy/server/README.md`. Never an API key.)
- `<brand>` is the short brand id setup printed (also in `python -m core.pack brands`).
- Agencies: run the password line once for every brand.

Check: `docker compose -f deploy/server/docker-compose.yml ps` shows `console` and `alwayson` running.

### B3. https

Point your domain at the server, install Caddy, and use `deploy/server/Caddyfile`. Or use a named Cloudflare Tunnel
with Cloudflare Access (`deploy/tunnel/README.md`). Never open port 8767 on the server's firewall.

### B4. Backups

Set up the nightly copy of `clients/` and `agency/` in `deploy/server/README.md`, "Backups". The backup holds your
keys: keep it encrypted.

Now go to step 3.

---

## Part C. The Windows desktop app

### C1. Install Python 3.11 and Claude Code

Do A1 (Windows) and A2. **Use Python 3.11.** The desktop app is built on Python 3.11, and it uses this folder's
`.venv` for its jobs only when the versions match. Setup picks 3.11 first and warns you if it could not find it.

### C2. Run setup

Double-click **`setup.cmd`**, as in A3.

### C3. Put the desktop app in the right place

If this folder already has **`AI Blocks D2C OS.exe`** at its top, skip to C4.

Otherwise you have a separate file named like `AIBlocks-D2C-OS-<version>-win64.zip`. Unzip it **inside this folder**,
so you get:

```
AI Blocks D2C OS\              (this folder: it has core\, agents\, clients\, .venv\, setup.cmd)
  AIBlocks-D2C-OS\
    AI Blocks D2C OS.exe
    app\
```

The app looks for the folder above it that holds `core\` and `.venv\`, and uses that code, your brands and your
`.venv`. Unzipped anywhere else, it runs on its own copy and cannot see your brands.

### C4. Open it

Double-click **`AI Blocks D2C OS.exe`**. Right-click its taskbar icon and pick "Pin to taskbar". It opens the console
in its own window, on this computer only. If Windows SmartScreen says it does not know the app, check that the pack
came from the person or company you expected, then pick "More info" and "Run anyway".

Now go to step 3.

---

## 3. Add the skills to Claude (optional, recommended)

The `skills/` folder has two skills. Pick one:

| Skill | For |
|---|---|
| `d2c-os-agency.zip` | Agencies, freelancers and media buyers running several brands |
| `d2c-os-founder.zip` | One founder running their own brand |

- **In the Claude app (claude.ai or Claude desktop):** open Settings, then Capabilities, then Skills. Choose "Upload
  skill" and pick the zip. Turn it on. Then give Claude access to this folder and say **"set me up"**.
- **In Claude Code:** the skills are already in this folder (`.claude/skills/`), so Claude Code finds them when you
  open it here. To use them in any folder, unzip the zip into your own skills folder: `%USERPROFILE%\.claude\skills\`
  on Windows, `~/.claude/skills/` on Mac and Linux. Then open Claude Code in this folder and say **"set me up"**.

The skill asks where the app will run, does that part with you, then runs the setup interview: every question once,
up front, with what does not apply to you skipped.

## 4. Set up your brand

If you used a skill, it does this with you. Otherwise, follow `docs/START_HERE.md` from step 3:

1. **Connect your data, read-only.** Meta (`docs/PERMISSIONS.md`, section 2), orders and product costs
   (`docs/DATA_CONTRACT.md`). Keys go in `clients/<brand>/.env`, typed by you in a text editor. Never paste a key
   into chat.
2. **First sync:** `python -m core.pack sync <brand>`, then `python -m core.pack doctor <brand>`.
3. **The Brand Brain:** in Claude Code, `/onboard <brand>`.
4. **The first review:** `python -m core.runtime.run clients/<brand> --job history_review --engine subscription --model claude-opus-5-5`
   (20 to 40 minutes on your plan).
5. **The always-on agent:** `python -m core.alwayson init <brand>`, then `python -m core.alwayson install <brand>`
   prints one command for you to run (agencies: `init all` and `install all`). On a Docker server it is already
   running.
6. **The other areas:** Google ads, creative, SEO, landing pages, email and SMS, and the founder money view
   (`docs/START_HERE.md`, step 8).

Use this folder's Python for every command: `.venv\Scripts\python.exe` on Windows, `.venv/bin/python` on Mac and
Linux, or `docker compose -f deploy/server/docker-compose.yml run --rm console python` on a Docker server.

## 5. Agencies: more brands

```
python -m core.pack add-brand           # the same questions, for the next client
python -m core.pack brands              # the list; * marks the active brand
python -m core.pack switch <brand>      # work on another brand
python -m core.console.access password clients/<brand>     # its console password
```

Each client gets its own read-only Meta user and token, in its own `clients/<brand>/.env`. Add each client's people
on the console's People screen, with that brand active. The whole guide: `docs/AGENCY.md`.

## 6. Agencies: the CRM (optional)

The console's **Clients & pipeline** screens work as soon as the install is in agency mode. To get the most from them:

1. Open **Pipeline > CRM settings** (owner). Add your agency name and email, the **public web address** (your tunnel,
   so clients can open signing and access links), and your **sales reps**, one a line: `Name, email, manager`.
2. Bring in leads with **Bring in leads** (CSV, Calendly, Google Calendar, Meta lead forms).
3. For calls, open **Calls > Sources**. The owner confirms recording consent first. Then add the keys for the
   recorder you use to `agency/.env` with a text editor (the list is on that screen and in `CRM.md`), or upload
   transcript files.
4. To see it all working first, press **Add demo data** on Calls. **Clear demo data** takes it out again.

The full guide: `CRM.md`.

## If something goes wrong

| What you see | What to do |
|---|---|
| "Python 3.11 is not installed" | Do A1, then open a new terminal window and run setup again |
| `py` is not recognised | Python was installed without the launcher. Reinstall 3.11 and tick "Add python.exe to PATH" |
| A check failed in setup | Send the lines above it to whoever gave you this pack |
| "claude: not found" | Do A2, then open a new terminal window |
| "cloudflared is not installed" | Do A4, then open a new terminal window |
| The link asks for a password, and yours fails | The console is on another brand. Each brand has its own password |
| The desktop app opens but jobs fail | Your `.venv` is not Python 3.11. Install 3.11, delete `.venv`, run `setup.cmd` again |
| The desktop app shows no brands | It was unzipped outside this folder. Move it inside (C3) |
| Docker: `console` keeps restarting | No brand yet. Run the `core.pack setup` line in B2 |
| Anything else | `python -m core.pack doctor <brand>`, and see `README.md`, "Troubleshooting" |
