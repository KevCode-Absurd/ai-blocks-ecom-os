# The always-on media buyer: what it is and where to run it

The agent doesn't run all the time. It sleeps, wakes up for a short run when something happens, saves what it
learned, and goes back to sleep. The parts and their safety rules are the same everywhere it runs. Only the machine
that wakes it up changes.

## The parts (`core/alwayson/`)

| Part | Where it lives | What it does |
| --- | --- | --- |
| Event inbox | `alwayson.db`, table `events` | Everything that happens is written here first: a timer, a question from you, an approval from Slack, WhatsApp or email. A repeat delivery is dropped. If the machine restarts, no event is lost. |
| Timers | `alwayson.db`, table `timers` | The daily run (07:00), the weekly review (Monday 08:00), the approval watch (every 5 minutes), and any one-off follow-ups. A missed run catches up once, if it is under 12 hours late. |
| Worker | one per brand, held by a lock file | Takes the next event, waits 3 seconds so a burst of messages gets one answer, then runs one handler. |
| Tools | the pack's own scripts | Sync (fetches only the new days, plus the last 7 days again for late sales), rules, checks, tickets, deploy (dry run by default), and read-only questions to the AI. |
| Outbox | `alwayson.db`, table `outbox` | Messages go only to you, in the channel set in `approvals.yaml`. Retries come after 10 s, 1 min, 10 min and 1 h. The same alert isn't repeated within a week. Sending is off until you turn it on. |
| Memory | `memory/` | `instructions.md` (your standing orders), `index.md` and `notes/`, `reported.md` (what was already said), and `progress/`. The brand brain and the warehouse already hold the rest. |

**The AI runs only when you ask a question.** Everything a timer starts is a script, so the plan isn't used up
overnight. Questions are capped per day (`alwayson.max_ai_runs_per_day`). If a question hits the Claude plan's
limit, it waits an hour and tries again.

**What it can never do:**
- change the ad account without going through validators, the autonomy dial, your approval and `act.dry_run`;
- message anyone but you;
- take orders from the text of an email, a comment or a document.

## Set it up (any machine)

```
python -m core.alwayson init  <brand>      # memory folder and the default timers
python -m core.alwayson tick  <brand>      # one pass; run it every 5 minutes from a scheduler
python -m core.alwayson serve <brand>      # or keep it running, with the inbox on 127.0.0.1:8790/events
python -m core.alwayson status <brand>     # what is queued, the next timer, the last runs
python -m core.alwayson say <brand> "Why did ROAS drop this week?"
```

Turn sending on only after you have read a few messages in `outputs/alwayson/outbox/`:
`python -m core.pack tune <brand> alwayson.send true`.

## Where to run it: pick one

| | Runs when | Your data lives | Rough cost | Good for |
| --- | --- | --- | --- | --- |
| **A. Your laptop** | only while it is on and awake | the laptop | free | trying it, one brand |
| **B. A spare PC or mini PC at the office** | always | that machine | electricity | a founder who wants no cloud |
| **C. A small cloud server** | always | the server's disk, with nightly backups | about $5 to $20 a month | agencies and several brands |
| **D. AWS (or Google Cloud) scheduled container** | wakes every 5 minutes | object storage or a shared disk | low; you pay per run | teams already on AWS |
| **E. Our hosted console** | always | our cloud | in the plan | later (Phase 10) |

### A. Laptop
- Windows: `python -m core.alwayson install <brand>` prints a Task Scheduler command that runs `tick` every
  5 minutes. Paste it into PowerShell. Under Power settings, set the laptop to not sleep while it is plugged in.
- Mac: the same command prints a cron line instead. For a laptop, launchd is better: it runs a missed job when
  the Mac wakes up.
- If the laptop is closed at 07:00, the daily run happens when it next wakes, as long as that is within 12 hours.

### B. Always-on box
- Linux: run `serve` under systemd.
  ```
  [Service]
  WorkingDirectory=/opt/aiblocks
  ExecStart=/opt/aiblocks/.venv/bin/python -m core.alwayson serve brand-01
  Restart=always
  ```
- Windows: run `serve` as a scheduled task that starts at boot and restarts on failure.
- To let Slack, WhatsApp or Teams approvals reach the box, put a tunnel in front of `core.act serve`, which
  handles approvals on port 8787. Cloudflare Tunnel and Tailscale Funnel both work, and you don't need to open
  any port.

### C. Small cloud server (Hetzner, Lightsail, DigitalOcean)
- Set it up the same way as B, with Caddy in front for https (`/slack`, `/whatsapp`, `/approve`, `/events`).
- Every night, copy the brand folder (`warehouse.duckdb`, `alwayson.db`, `memory/`, `outputs/`) to S3 or R2.
- Keys stay in the brand's `.env` on the server, readable only by the service user.

### D. AWS scheduled container
- Build an image of the pack. An EventBridge rule starts an ECS Fargate task every 5 minutes, and the task runs `tick`.
- Keep the brand folder on EFS so the DuckDB and SQLite files persist between runs. Don't use S3 for live
  databases.
- Load keys into the task's environment from Secrets Manager.
- Webhooks: API Gateway, or a Lambda function URL, writes each verified event into the inbox. It does this either
  by calling `/events` on a small always-on task, or by queueing it for the next `tick`.
- Google Cloud works the same way: Cloud Scheduler, then a Cloud Run job, with Filestore.

### Answering questions on a server
Questions use the owner's Claude plan through the Claude Code login on that machine. Sign in once there
(`claude` and then `/login`).

If there is no login, everything still runs except answers to questions. Questions wait in the inbox until the
login works.

## What each choice means for the warehouse and the pipeline
- The warehouse is built once at install. After that, the daily run adds only new days, and the last 7 days
  again because Meta keeps crediting purchases for 7 days after a click.
- Moving from A to C means copying the brand folder. Nothing in the pack changes.
