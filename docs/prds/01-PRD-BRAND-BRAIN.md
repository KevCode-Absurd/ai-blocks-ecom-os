# PRD-01: Central Living Brand Brain

## Goal
Build the canonical 9-file Living Brand Brain repository (`clients/<brand>/brand_brain/`) modeled on `brand-brain/SKILL.md` and enhanced with automated grounding checks, hash versioning (`brain_hash`), website & Meta performance ingestion, product asset cataloging, zero-em-dash enforcement, and an interactive editor/dashboard in the E-Commerce OS console.

## Canonical Schema (9 Files + Assets)
Inside `clients/<brand>/brand_brain/`:
1. `README.md` — Index and usage guide
2. `brand-guidelines.md` — Story, voice & tone table, visual identity (hex colors, fonts, photo style), ranked USPs, guardrails, taglines
3. `products-and-positioning.md` — Pricing summary, full catalog (`Price`, `URL`, `What it is`, `Key features`, `Who buys it`, `Core benefit`, `Positioning angle`), Best Sellers, Bundles & Offers
4. `customer-avatars.md` — 2-3 ranked personas with `% share`, `emotional intensity (low/medium/high)`, `Grounded In (2-3 verbatim quotes)` OR explicit `Inferred from site copy...` label, demographics, pain points, objections table, hooks
5. `competitors.md` — Competitor table, differentiation summary, whitespace gaps, competitor ads log
6. `brain.md` — Living intelligence: Brand Diagnosis (`market awareness`, `highest-intensity persona`, `biggest opportunity`), Key Decisions, What We Know Works, Open Questions, Ideas to Explore, What to Avoid, Product Notes
7. `recent-changes.md` — Chronological log (newest prepended at top) read first by every agent/desk
8. `winning-ads.md` — Proven ad formats, hooks, visuals, ROAS/spend stats, takeaways
9. `.claude/CLAUDE.md` — Auto-context instructions for external coding/AI sessions
10. `assets/<Product Name>/01_*.jpg|png` — Store product gallery images indexed per SKU/product

## Key Capabilities & APIs
- `core/engine/brand_brain.py`:
  - `strip_em_dashes(text)` & `lint_em_dashes(text)`
  - `bootstrap_from_existing(root, extra_source_dir=None)`: Synthesizes canonical 9 files cleanly from legacy numbered markdown (`01_*.md`..`13_*.md`), `brand_brain.json`, `brand_theme.json`, warehouse Meta/product metrics, and optional existing asset folder without losing prior context.
  - `grounding_review(root)`: Audits every avatar for verbatim customer quotes vs `Inferred` labeling, verifies share + emotional intensity tags, checks hero product / USP / voice consistency across files, verifies `Brand Diagnosis`, checks zero em dashes across all 9 files, returns health score (`0-100`) and actionable findings.
  - `compile_context(root, task_kind="general", max_chars=12000)`: Produces a compact, deterministic prompt packet (`recent-changes.md` first) plus `brain_hash` (SHA-256) so Creative, SEO, Landing, and Coherence desks can stamp outputs with the exact Brand Brain version used.
  - Living auto-update writers: `log_recent_change`, `append_learning`, `record_winning_ad`, `sync_meta_winners`, `import_from_website`.
- `core/console/brand_brain_routes.py`:
  - `GET /api/desk/brandbrain/state`
  - `GET /api/desk/brandbrain/file?name=...` / `POST /api/desk/brandbrain/file`
  - `POST /api/desk/brandbrain/review`
  - `POST /api/desk/brandbrain/learn`
  - `POST /api/desk/brandbrain/sync_meta`
  - `POST /api/desk/brandbrain/scrape`
  - `GET /api/desk/brandbrain/asset?path=...` (inline image serving restricted strictly inside `root/brand_brain/assets`)
- UI Screen: `core/console/ui/screens/brandbrain.js` & `.css` (`#brandbrain`) with Overview & Diagnosis, 9-File Markdown Editor, Avatars & Grounding Inspector, Product Asset Gallery, and Living Change Log.
