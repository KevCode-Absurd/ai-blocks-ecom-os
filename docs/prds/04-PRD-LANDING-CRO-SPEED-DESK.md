# PRD-04: Landing Pages, CRO & Speed Desk

## Goal
Build Desk 4 (`#lp-builder`, `#lp-cro`, `#lp-speed`) to eliminate conversion leaks from slow pages, dead apps, off-brand templates, and unoptimized UX hierarchy — grounded in Brand Brain data and heatmap/speed telemetry.

## 1. Site Speed & Codebase Optimization Agent (`#lp-speed`)
- **Benchmarking**: Live Google PageSpeed Insights v5 API (mobile + desktop Core Web Vitals: Performance score, LCP, INP, CLS, FCP, TTFB, diagnostics & byte savings) + GTmetrix API / raw Lighthouse JSON import.
- **Dead App & Asset Bloat Detector**: Scans live storefront HTML/scripts/styles, identifies leftover third-party app scripts (cross-checking Shopify ScriptTags/Apps API when token exists), quantifies oversized non-WebP/AVIF images, heavy video embeds, and missing `loading="lazy"`.
- **Codebase Optimization Agent & Regression Test Suite**:
  - Scans a local storefront/theme directory -> proposes deterministic, safe optimizations (remove orphaned app snippets, add `loading="lazy"`/`decoding="async"` below the fold, defer non-critical scripts, convert oversized PNG/JPG assets to WebP with Pillow & `<picture>` fallback).
  - Executes automated **Unit & Regression Tests** before/after every patch: balanced Liquid `{% if %}/{% endif %}` / `{% for %}` tags, balanced HTML structure, preserved add-to-cart/checkout form controls, intact asset paths, and measured total byte savings. Supports dry-run preview and reversible `.bak` apply/rollback.

## 2. URL Cloner & D2C Funnel Builder (`#lp-builder`)
- **Mode A — URL Structure Cloner**: Paste any landing page URL -> extracts section architecture & visual hierarchy -> rebuilds the page completely in the active Brand Brain's voice, colors, typography, real catalog SKUs, verified proof, and product imagery (never copying competitor claims).
- **Mode B — Specialized D2C Funnel Templates**:
  1. `pdp` — Conversion-engineered Product Detail Page
  2. `advertorial` — Editorial Native-Ad Pre-Sell Story Funnel (`advertorial-v1`)
  3. `five_reasons` — "5 Reasons Why" Listicle Funnel (`five-reasons-lp-pro`)
  4. `quiz` — Interactive Product Finder Quiz Funnel (deterministic branching rules, weighted SKU scoring, exclusions, tie-breaking, back/restart controls, honest no-match state linking to real Brand Brain products)
  5. `offer_lp` — Campaign / Bundle Offer Landing Page
- **Interactive Workbench**: Reorder/toggle/edit sections, revise individual blocks, preview live in isolated mobile/desktop iframe, enforce zero em dashes, and export as Standalone HTML OR installable **Shopify Online Store 2.0 Liquid Section Pack (`.zip`)** with valid `{% schema %}` JSON & install guide.

## 3. CRO Audit & Heatmap Intelligence (`#lp-cro`)
- **10-Point D2C CRO Audit**: Inspects mobile & desktop page evidence across 10 rubrics (Hero Clarity, Differentiation, Visual Proof, Offer & Pricing Transparency, Reviews/Trust, COD/Shipping/Returns Reversal, Mobile Sticky/Thumb CTA, FAQ/Objections, Distraction Hygiene, Cart/Checkout Friction). Uninspected interactive flows remain explicitly `Unassessed`.
- **Microsoft Clarity / Hotjar Heatmap Integration**: API connector + direct CSV/JSON import of scroll depth, click density, rage clicks, and dead clicks, mapping telemetry onto page sections.
- **Ranked Element-Move Plan & A/B Experiment Tracker**: Prioritized ICE-scored element moves + hypothesis-driven A/B tracker (`draft`, `running`, `won`, `lost`, `inconclusive`); winning tests automatically feed learnings into Brand Brain (`brain.md`).
