# PRD — Creative Studio v6: 15–20 Strategy Ideas, Landing Page Playbook (#13), On-Demand Opus Briefs & 1-Click Google Docs

- **Status**: Approved for Implementation
- **Owner**: Media Buyer Agent Team
- **Date**: 2026-11-30
- **Scope**: `core/models.py`, `core/console/playbooks.py`, `core/console/launch_studio.py`, `core/console/creative_studio.py`, `core/console/ui/screens/plan.js`, `core/console/ui/screens/plan.css`, `core/console/ui/screens/playbooks.js`

---

## 1. Problem Statement & Goals

Media buyers and brand founders currently get 5 static creative test ideas in `#plan` (Creative Studio) and a template-based Markdown brief. They need:
1. **Breadth without overwhelm**: **15–20 diverse campaign & creative strategies** (formats, angles, funnel stages, audiences, and landing page routing), displayed cleanly **5 at a time** with a **"Show more"** expansion and filters.
2. **Continuous replenishment**: When a recommended campaign is launched or dismissed, it moves out of the active queue and a **fresh idea automatically replaces it**.
3. **Landing Page Routing Playbook (#13)**: Empirical analysis of **Homepage / General vs Category / Collection vs Specific Product Page (PDP) vs Sale/Event LP** performance (ROAS, AOV, LPV CVR, Spend, Funnel Stage breakdown, untested gaps) from Meta's historical `destination_url` data — so every creative idea and launch explicitly recommends *which landing page* to build for. (Landing Page CRO/redesign remains a separate future product.)
4. **On-Demand Deep Structured Briefs (Settings-Configurable Model)**: Clicking **"Generate Brief"** on any idea invokes the owner's configured model (default **Claude Opus 5.5 via Claude subscription**, adjustable in **Settings → Models** to Sonnet, Gemini, OpenAI, etc.) using Gemini's visual/copy analysis + all 13 Playbooks + DuckDB numbers to produce a plain-language, section-by-section brief for **Media Buyer**, **Designer**, and **Copywriter** (including flexible visual/script outlines — never overly rigid — and links/thumbnails to winning reference creatives).
5. **1-Click Share & Google Docs Export**: One click to **Copy formatted brief** (rich HTML + Markdown), **Create & Open in Google Docs** (via connected Google Drive CLI with clean HTML/Doc fallback), or **Download `.md` / Print PDF**.
6. **Speed & Cost Discipline**:
   - Use **Gemini 4 Hydrogen / Neon** (with proper thought-part handling and Flash fallback) in a single batched call for the 18-idea generation (<15s, ~\$0.01–\$0.03).
   - Generate deep Opus briefs **on-demand** per clicked idea and cache locally so re-opens are instant (0ms, \$0).
   - Never use Anthropic API billing when Claude subscription (`plan`) is selected.

---

## 2. Ticket Breakdown & Ownership

| Ticket | Area | Files | Acceptance Criteria |
|---|---|---|---|
| **T1** | Playbook #13: Landing Pages & Routing | `core/console/playbooks.py`, `core/console/ui/screens/playbooks.js` | Brand-agnostic URL classifier (`homepage_general`, `category_collection`, `product_pdp`, `sale_event_lp`, `search_or_other`), ROAS/AOV/CVR table, LP×Stage breakdown, top/worst URLs, untested gap detection, `landing_page_summary()` & `recommend_landing_page()` helpers. Playbooks count = 13. |
| **T2** | Settings-Level Model Routing & Gemini Hydrogen/Neon Support | `core/models.py`, `core/console/launch_studio.py` | Add `creative_briefs` (default `claude-opus-5-5` on `plan`) and `creative_analysis` jobs to `models.TASKS`. Filter Gemini `thought` parts cleanly. Prefer `gemini-4-hydrogen` → `gemini-4-neon` → `gemini-flash-latest` for Creative Studio analysis/ideation when not overridden in `models.yaml`. |
| **T3** | Creative Studio v6 Engine (18 Ideas, Reference Creatives, On-Demand Opus Briefs, Replenishment, Google Docs Export) | `core/console/creative_studio.py` | Generate 18 diverse ideas (formats × strategies × LP types × stages) with matched winning reference creatives (`ad_name`, `roas`, `spend`, `thumbnail_url`, `destination_url`) and `suggested_landing_page`. On-demand AI brief via `models.complete(root, "creative_briefs", ...)` with Media Buyer, Designer, Flexible Script/Visual Outline & Copywriter sections. `POST /api/desk/studio/status`, `POST /api/desk/studio/replenish`, `POST /api/desk/studio/export_gdoc`. |
| **T4** | Creative Studio UI & Shareable Brief Drawer | `core/console/ui/screens/plan.js`, `core/console/ui/screens/plan.css` | Show 5 ideas initially + "Show more (N more)" toggle + clean filter pills (Format, Stage, LP Type, Active/Launched). Reference creative preview chip + suggested landing page link on every card. "Generate Brief (Model)" CTA, "Mark Launched & Replace", rich Brief Drawer with Copy Formatted, 1-Click Create Google Doc, Download `.md`, Regenerate, and Settings → Models shortcut. |
| **T5** | Tests, Speed/Cost Benchmarks, Repo Sync & Desktop App Build | `core/test/test_playbooks.py`, `core/test/test_models.py`, `core/test/test_launch_studio.py`, desktop exe | All unit & integration tests pass, live brand benchmark verified (latency, token/cost, 13 playbooks, 18 ideas, Opus brief, replenishment, UI QA), pushed to `origin` + `neon`, desktop exe rebuilt & live-verified. |

---

## 3. Non-Goals & Guardrails
- No brand names hardcoded anywhere in `core/` (`test_phase0_contracts.py`).
- No Meta Advantage+ creative enhancements enabled (`OPT_OUT` locked).
- Landing page CRO / redesign recommendations are explicitly out of scope (separate future product); this release focuses strictly on **landing page destination routing & performance proof**.
