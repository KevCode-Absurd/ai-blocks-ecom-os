# Run it on your own server

For an agency (or a founder) who wants the app on all day and night, with the laptop closed. Two ways:

| Way | Pick it when | Files |
|---|---|---|
| **Docker** | You want the simplest install and updates. Any Linux server with Docker | `Dockerfile`, `docker-compose.yml` |
| **A plain Linux box** | You do not want Docker, or the box is small | `aib-console.service`, `aib-alwayson.service`, `aib-alwayson.timer` |

Either way, put **Caddy** (`Caddyfile`) or a **Cloudflare Tunnel** (`deploy/tunnel/`) in front for https. The console
only listens on the server's `127.0.0.1`, so nothing reaches it except through Caddy or the tunnel, and every visitor
signs in.

A small cloud server is enough: 2 CPUs, 4 GB of memory and 40 GB of disk for a few brands (about $5 to $20 a month at
Hetzner, DigitalOcean, Lightsail and the like). Pick a region near you.

## The AI runs on your Claude plan

The app's writing, questions and reviews run `claude -p`, the Claude Code CLI, signed in to the owner's Claude plan
(Pro or Max). The server needs that sign-in once. **Never use an Anthropic API key.** The app removes any API key from
its own environment before it calls Claude, so it cannot bill an API account by mistake.

Two ways to sign in:

1. **Sign in once on the server (best).** Docker: `docker compose -f deploy/server/docker-compose.yml run --rm console claude`.
   Plain box: `sudo -u aib -H claude`. Claude Code prints a link: open it on your own computer, sign in to your plan,
   paste the code back. Then type `/exit`. The sign-in is kept (Docker: in the `claude-config` volume).
2. **A long-lived token.** On a computer where you are signed in, run `claude setup-token`. Docker: copy
   `claude.env.example` to `claude.env` next to it, paste the token after `CLAUDE_CODE_OAUTH_TOKEN=`, and
   `chmod 600 claude.env`. Plain box: put the same line in a file only `aib` can read and add
   `EnvironmentFile=` with its path to both service files. The token covers writing, questions and reviews. If you
   pull Meta data through Claude's Meta Ads connector (not a Meta token), use the full sign-in (1) as well.

## Docker, step by step

You need Docker with the Compose plugin (`docker compose version` should work). Run every command from the pack
folder (the one with `core/` and `setup.sh`).

```bash
# 1. Build the image (5 to 10 minutes the first time). AIB_UID keeps the brand folders owned by you.
AIB_UID=$(id -u) docker compose -f deploy/server/docker-compose.yml build

# 2. Sign Claude in to the owner's plan, once (see above). Type /exit when it says you are signed in.
docker compose -f deploy/server/docker-compose.yml run --rm console claude

# 3. Set up your first brand: the same questions as on a laptop.
docker compose -f deploy/server/docker-compose.yml run --rm console python -m core.pack setup

# 4. Set the console password for that brand (agencies: once for every brand).
docker compose -f deploy/server/docker-compose.yml run --rm console python -m core.console.access password clients/<brand>

# 5. Start the console and the always-on agent, then check both are up.
docker compose -f deploy/server/docker-compose.yml up -d
docker compose -f deploy/server/docker-compose.yml ps
```

**You should see** two services, `console` (healthy) and `alwayson`, both running. Then set up Caddy (below) or a
tunnel, and open your address.

Keys for each brand go in `clients/<brand>/.env` on the server, written by you with a text editor (`nano`). Never
paste a key into chat. To set up more of a brand (connect Meta, add orders, the Brand Brain), the easiest way is
Claude Code on the server, in the pack folder, with the `d2c-os-agency` or `d2c-os-founder` skill. It runs the same
commands through `docker compose run --rm console ...`.

**The always-on agent** runs `python -m core.alwayson tick all` every 15 minutes (set `AIB_TICK_SECONDS` to change
it). Before the first start, set each brand up for it once:
`docker compose -f deploy/server/docker-compose.yml run --rm console python -m core.alwayson init all`.
It never sends a message until the owner turns sending on, and never changes the ad account without the owner's yes.

**Updating:** unzip the new pack over the old one (your `clients/` and `agency/` folders stay), then
`docker compose -f deploy/server/docker-compose.yml up -d --build`.

## A plain Linux box, step by step

```bash
# as root, once
sudo useradd --system --create-home --home-dir /var/lib/aib --shell /bin/bash aib
sudo mkdir -p /opt/aiblocks-d2c-os && sudo chown aib:aib /opt/aiblocks-d2c-os
sudo apt-get install -y python3.11 python3.11-venv nodejs npm     # or your system's packages for Python 3.11 and Node 18+
sudo npm install -g @anthropic-ai/claude-code

# as aib: unzip the pack into /opt/aiblocks-d2c-os, then
sudo -u aib -H bash -c 'cd /opt/aiblocks-d2c-os && bash setup.sh --skip-tests'   # answer the setup questions; say n to "open the console"
sudo -u aib -H claude                                                           # sign in to the owner's plan, once
sudo -u aib -H bash -c 'cd /opt/aiblocks-d2c-os && .venv/bin/python -m core.console.access password clients/<brand>'

# the console, kept running
sudo cp deploy/server/aib-console.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now aib-console

# the always-on agent (ask the owner first)
sudo -u aib -H bash -c 'cd /opt/aiblocks-d2c-os && .venv/bin/python -m core.alwayson init all'
sudo cp deploy/server/aib-alwayson.service deploy/server/aib-alwayson.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now aib-alwayson.timer
```

Check: `systemctl status aib-console` says active, and `curl -sI http://127.0.0.1:8767` answers.

## https with Caddy

1. Point your domain (say `d2c.example.com`) at the server's address with an A record.
2. Install Caddy: https://caddyserver.com/docs/install
3. Copy `deploy/server/Caddyfile` to `/etc/caddy/Caddyfile`, put your domain in it, and `sudo systemctl reload caddy`.
4. Open `https://d2c.example.com`. Sign in with the brand's console password.

Only ports 80 and 443 need to be open on the server's firewall, for Caddy. Never open 8767. For an extra lock, use a
Cloudflare Tunnel with Cloudflare Access instead of Caddy (`deploy/tunnel/README.md`): then no port needs to be open
at all.

## Passwords and people

Each brand has its own console password (`python -m core.console.access password clients/<brand>`). In an agency, set
one for every brand: the console shows one brand at a time, and a visitor signs in to the brand that is active. Give
each team member a personal link with their own role on the People screen, and remove it when they leave.

## Backups

Everything that matters is in two folders: `clients/` (each brand's data, keys, warehouse, memory and outputs) and
`agency/` (the brand list). The code can always be unzipped again.

- **Every night**, copy both folders somewhere else. Stop the always-on agent first so no database is half-written:

  ```bash
  cd /opt/aiblocks-d2c-os   # or wherever the pack is
  docker compose -f deploy/server/docker-compose.yml stop alwayson     # plain box: sudo systemctl stop aib-alwayson.timer
  tar czf backups/aib-$(date +%F).tar.gz clients agency
  docker compose -f deploy/server/docker-compose.yml start alwayson    # plain box: sudo systemctl start aib-alwayson.timer
  ```

  Put that in a nightly cron job (for example at 02:30), make the `backups/` folder first, and send the file off the
  server (S3, R2, Backblaze or another server). Keep 14 days.
- **The backup holds keys** (`clients/<brand>/.env`). Store it encrypted, and only where the owner agrees.
- **Test a restore** once: unzip a backup into a fresh pack folder and open the console.
- The Claude sign-in is not in the backup. After a restore, sign in again.

## If something goes wrong

| What you see | Fix |
|---|---|
| `console` keeps restarting | No brand yet: run step 3. Then `docker compose ... logs console` |
| "Permission denied" on `clients/` | Build again with `AIB_UID=$(id -u)`, or `sudo chown -R $(id -u) clients agency` |
| Questions say the agent cannot sign in | Run the Claude sign-in again (step 2) |
| The address shows "Sign in", and the password fails | The console is on another brand, or that brand has no password yet |
| Caddy shows an error page | `systemctl status caddy`, and check the console answers on `http://127.0.0.1:8767` |
| The daily run did not happen | `docker compose ... logs alwayson`, then `python -m core.alwayson status <brand>` inside the console container |
