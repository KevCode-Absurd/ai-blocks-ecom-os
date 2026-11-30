# PRD — Full-Stack Claude Copilot Chat & Scheduled Actions Engine

- **Status**: Approved for Implementation
- **Owner**: Media Buyer Agent Team
- **Date**: 2026-11-30
- **Scope**: `core/console/scheduler.py`, `core/console/copilot.py`, `core/console/serve.py`, `core/console/desk_routes.py`, `core/models.py`, `core/console/ui/screens/chat.js`, `core/console/ui/screens/chat.css`, `core/console/ui/index.html`, `core/console/ui/lib.js`

---

## 1. Problem Statement & Goals

Media buyers need a single ChatGPT-style conversational interface inside the product that:
1. **Knows the entire brand stack**: live Today snapshot, 7d/30d warehouse performance, active & paused Meta campaigns/ad sets/ads, all 13 Living Brand Playbooks (including Landing Pages & Routing), Creative Studio v6 ideas, pending actions/levers, and DuckDB cohorts/SKUs.
2. **Connects directly to Claude + Meta MCP**: runs on the owner's Claude subscription (`core/models.py` `copilot` job — configurable in **Settings → Models**, zero Anthropic API billing by default) and executes Meta changes through the audited `controls.py` → Claude Code + Meta MCP path with read-back verification.
3. **Executes both immediate and scheduled actions**: e.g., *"Turn off all BFCM campaigns at midnight tonight and turn on the Evergreen campaign at 6 AM tomorrow"*, *"Cut Campaign X budget by 20% at 11 PM"*, *"Pause losing campaigns now"*, or *"Set up a new launch draft for our top category"*.
4. **Works everywhere without losing context**: dedicated full-screen **Copilot** (`#chat`) workspace in the Daily Desk sidebar **plus** a global **Ask Copilot (`Ctrl+J`)** slide-over drawer available from any screen (carrying the current screen & date range as live context).
5. **Safe & Auditable**: Claude proposes interactive Action Cards inside the chat showing exact matched Meta IDs, spend/ROAS, target time (editable inline), and live vs dry-run badge. One click confirms & schedules (or executes immediately); every scheduled job runs automatically in the console's 15-second background scheduler daemon with countdown, Run Now, Reschedule, and Cancel controls.

---

## 2. Ticket Breakdown

| Ticket | Area | Files | Acceptance Criteria |
|---|---|---|---|
| **C1** | Persistent Scheduled Actions Engine + `copilot` Model Setting | `core/console/scheduler.py`, `core/console/serve.py`, `core/models.py` | Atomic JSON job store (`scheduled_actions.json`), 15s background daemon thread started by `serve.py`, real execution via `controls.create(...)` (Claude + Meta MCP) for `pause`/`restart`/`budget` plus `reminder`, `tick_once` unit-testable, `"copilot"` job added to `models.TASKS` (default `claude-sonnet-5-5` on `plan`). |
| **C2** | Full-Stack Claude Copilot Brain & Conversation Store | `core/console/copilot.py`, `core/console/desk_routes.py` | Multi-thread persistence (`copilot_threads.json`), fast `<250ms` full-stack context assembly (time/tz, live today, 30d/7d KPIs, active/paused campaigns with exact Meta IDs, 13 playbooks, scheduled jobs, optional DuckDB cohort/SKU lookup), Claude prompt producing plain-English advice + structured `actions` JSON cards, `/api/desk/copilot/*` routes. |
| **C3** | ChatGPT-Style `#chat` Screen + Global `Ctrl+J` Copilot Dock | `core/console/ui/screens/chat.js`, `core/console/ui/screens/chat.css`, `core/console/ui/index.html`, `core/console/ui/lib.js` | Full `#chat` screen with thread list, starter prompts, rich Markdown + tables, interactive Action Cards (editable schedule time, 1-click Confirm & Schedule / Run Now / Cancel / Open Launch), live Scheduled Actions sidebar with countdown timers, voice mic button, AND global `Ctrl+J` / header Copilot drawer on every screen. |
| **C4** | End-to-End Tests, Live Verification, Push & Desktop Build | `core/test/test_copilot_scheduler.py`, desktop exe | Unit + integration tests for scheduler daemon, midnight execution, Copilot context/action parsing, and model routing; live Claude chat + schedule test; Browser Visual QA on `#chat` + global dock; pushed to `origin` + `neon`; desktop app rebuilt & live-verified. |

---

## 3. Guardrails
- Zero hardcoded brand/client names anywhere under `core/` (`test_phase0_contracts.py`).
- Never use Anthropic API billing when `connection == "plan"`; all Meta writes route through `controls.create(...)` (respecting `read` dry-run vs `draft`/`publish` live mode and logging to `decision_ledger` + `controls.jsonl`).
- Zero breaking changes to existing screens or tests.
