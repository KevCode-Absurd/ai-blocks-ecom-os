# PRD-09: AI Blocks D2C OS, lean, fast and premium

Date: 2 Dec 2026. Owner: the founder. Status: done 3 Dec 2026 (tickets T10.1 to T10.9).

## 1. What we are making

Two apps, two jobs:

| App | Who it is for | What it does | Where it lives |
|---|---|---|---|
| AI Blocks Media Buyer | Brands and agencies that want Meta ads run for profit | Meta ads only: read the account, plan, approve, launch | Its own repo (`meta-media-buyer-agent`), unchanged by this PRD |
| **AI Blocks D2C OS** (this repo) | Founders who want the whole brand in one place | Brand Brain, Meta and Google ads, creative, landing pages and CRO, SEO, email/SMS/WhatsApp/push, stock and reorder, founder money view | `ai-blocks-ecom-os` |

The D2C OS is the premium app. It must feel like one product, not a pile of desks.

Order of what matters, when two goals clash:

1. **Value and the owner's experience** (right answers, on brand, clear screens).
2. **Speed** (time to first screen, time to an answer, time to a finished email or page).
3. **Cost** (model tokens on the owner's plan, number of model and tool calls).

## 2. Language and stack decision

We keep the stack. We change how it is used.

| Layer | Today | Decision | Why |
|---|---|---|---|
| Engine (maths, data, desks) | Python 3.11, DuckDB, pandas | Keep | Heavy data work already runs inside DuckDB (C++). Python time is small next to model time. A rewrite would cost months and risk the tested maths (1,300+ tests). |
| Model calls | `claude -p` on the owner's plan | Keep, make leaner | No API key, by rule. Cut context and run independent checks side by side. |
| Console server | Python `ThreadingHTTPServer`, gzip, one JS and one CSS bundle, ETags | Keep | Local, single user. Most time is in the handlers, not the server. |
| Console UI | Plain JS, no build step | Keep | No bundler to break. Fast enough when screens load only the data they show. |
| Desktop app | pywebview (Edge WebView2) plus PyInstaller | Keep | Tauri (Rust) would give a smaller window shell, but it still needs the Python engine beside it. |
| Phone | None | **Add an installable web app (PWA)** | The console already fits small screens. A manifest and a service worker make it installable from the phone's browser. No second codebase. |

The real latency is in model calls (a designed email takes about 3 minutes; the rest of the app answers in well under a second). So the work goes there first.

## 3. Speed and cost targets

Each ticket measures before and after, and writes the numbers in its report.

| Path | Target |
|---|---|
| Console cold open (bundle download and first screen) | under 1.5 s on this laptop |
| Any read screen (GET API) | under 300 ms at p50 for both local brands; anything slower is cached or trimmed |
| Designed email | at least 25% faster, same checks, same quality |
| Tokens per model call | no unneeded context: no project files, memory or settings loaded into a one-shot call |
| Full test suite | faster, with no test dropped that guards money, safety or the brand wall |

## 4. Clean-up rules

Delete:

- Build outputs and stale generated files that are tracked (for example the root `PACK.json`, a pack manifest from 29 Nov).
- Handoff notes and PRDs that later work has replaced (one current PRD set lives in `docs/prds/`).
- Docs that repeat each other. Merge them into a small set with one clear job each.
- Dead code: functions, routes, screens and CSS that nothing calls. Prove it with a search before deleting.
- Caches on disk (`__pycache__`, `.pytest_cache`) and anything git should ignore but does not.

Keep:

- Every safety rule, guardrail, ledger and test that guards money, safety, privacy or the brand wall.
- Everything in `clients/` (never tracked, never touched).
- Anything another file still uses.

## 5. The premium console

- One name everywhere: **AI Blocks D2C OS** (window title, page title, desktop app, setup scripts, README).
- Black and white, premium and calm (Linear and Polar style). Green and red only for profit and loss. Purple for other highlights.
- Every screen: a clear title, one main action, a real empty state, loading that never jumps.
- Ctrl+K reaches every screen and action. Phone layout keeps the five main screens one tap away.
- Installable on a phone (PWA) and as a desktop app.

## 6. Tickets

| Ticket | Owner | Scope |
|---|---|---|
| T10.1 | Coordinator | This PRD, the tickets, the final review, full test run, README, push |
| T10.2 | Repo hygiene and docs | Root files, `docs/` (not `docs/prds/`), console and desktop PRD files, `.gitignore`, setup and open scripts, `.claude/commands`; merge and delete stale docs; rename to AI Blocks D2C OS |
| T10.3 | Content desks A | `landing_desk.py`, `creative_desk.py` and their routes' engine calls: line-by-line review, dead code, slow paths, model calls and prompt size |
| T10.4 | Content desks B | `retention_desk.py`, `seo_desk.py`, `google_ads_desk.py`, `ai_writer.py`, `ai_design.py`, `brand_grounding.py`, `brand_brain.py`, `coherence.py`, `experiment_log.py`: same review; designed email faster (checks side by side) |
| T10.5 | Core platform | `core/models.py` (leaner `claude -p` calls), `core/act`, `connect`, `memory`, `sim`, `knowledge`, `runtime`, `alwayson`, `pack`, `orchestrator`, `eval`, `expert`, `governance`, `capi`, `learn`, the other engine files, `workers/` |
| T10.6 | Console server | `core/console/*.py`, `core/desktop/*.py`: time every GET route on both brands, fix the slow ones, startup time, desktop app name, PWA file serving |
| T10.7 | Console UI | `core/console/ui/**`: premium polish, rename, PWA manifest and service worker, dead CSS and JS, first-paint speed |
| T10.8 | Agents, knowledge, tests | `agents/**`, `knowledge/**`, test infrastructure (`conftest.py`, fixtures, contract tests): dead files, slowest tests report |
| T10.9 | Coordinator | Browser check of both brands, desktop app build, server running for the owner |

## 7. Done means

- Full test suite green, `node --check` clean on every UI file, `py_compile` clean.
- Before and after numbers for every target in section 3.
- No client name in `core/`, `docs/`, `knowledge/` or tests. Nothing under `clients/` tracked.
- README rewritten for AI Blocks D2C OS. Pushed to GitHub `main` (no production deploy).
