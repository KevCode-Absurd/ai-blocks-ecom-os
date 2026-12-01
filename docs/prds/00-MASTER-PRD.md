# PRD-00: AI Blocks E-Commerce OS — Master Architecture & Integration Spec

## 1. Product Vision
Expand the verified D2C Meta Media Buyer Console (`meta-media-buyer-agent`) into an enclosed, closed-loop 4-Desk Operating System for D2C e-commerce brands (`ai-blocks-ecom-os`), anchored by one canonical **Living Brand Brain** and one **Cross-Domain Coherence Engine**:

1. **Central Living Brand Brain** (`#brandbrain`) — Single source of truth for brand identity, voice guardrails, catalog & positioning, grounded customer avatars, competitors, learnings, winning ads, recent changes, and product image assets. Automatically updated when experiments win, Meta ads perform, or decisions change.
2. **Desk 1: Media Buyer Desk** (`#today`, `#founder`, `#manager`, `#plan`, `#launch`, ...) — Existing profit-verified Meta & Store cockpit preserved 100%, connected directly to Creative Desk (`Send to Creative Desk`) and Coherence Scorecard.
3. **Desk 2: Creative Desk** (`#creative-static`, `#creative-video`, `#creative-influencers`) — Static Ad Factory/Sprint/PDP/Photoshoot, 6-Stage Video Ad Pipeline (Script -> Avatar -> Style -> Character Sheets -> Storyboard -> Multi-Model Prompts & Direct Clip Render), and Influencer Discovery, Review-Style Analysis, Product-Matched Scripts & Deal/Contract Manager.
4. **Desk 3: SEO / AEO / GEO Desk** (`#seo-geo`, `#seo-audit`, `#seo-content`) — 5-Stage AI Answer Engine Visibility across OpenAI, Gemini, and Anthropic + Cited Publisher Outreach, Technical Site/AI-Crawler SEO Audit with code fixes, and On-Brand Organic Content Studio.
5. **Desk 4: Landing Pages, CRO & Speed Desk** (`#lp-builder`, `#lp-cro`, `#lp-speed`) — Google PageSpeed / Lighthouse / GTmetrix benchmarking & Dead-App Bloat Detection + Regression-Tested Codebase Optimizer, URL Cloner + 5-Template Funnel Builder (PDP, Advertorial, 5 Reasons Why, Interactive Quiz, Offer LP) with HTML & Shopify OS 2.0 `.zip` exports, and 10-Point CRO Audit + Microsoft Clarity/Hotjar Heatmap Intelligence & A/B Tracker.
6. **Cross-Domain Coherence & Closed-Loop Bus** (`#coherence`) — Audits alignment across **Ad Creative <-> Ad Set Audience Targeting <-> Destination Landing Page**, flags persona/offer/message mismatches, and keeps Media Buyer, Creative, SEO, and Landing Pages synchronized through a shared feedback bus and Atlas Copilot.

## 2. Hard Non-Negotiable Contracts
- **Brand Wall Isolation**: Zero client names, domains, SKUs, or client paths inside `core/`, `agents/`, `docs/`, or tracked tests. Every client lives strictly inside gitignored `clients/<slug>/`. Enforced by `core/test/test_phase0_contracts.py`.
- **Zero Em Dashes in Generated Brand Copy**: Never emit Unicode em dashes (`\u2014`) in any generated Brand Brain document, ad script, static prompt, outreach pitch, SEO article, or landing page copy.
- **No Unapproved Live Mutations**: Never mutate live Meta campaigns, publish directly to live Shopify themes, or auto-send emails/DMs to creators or publishers. All actions produce previewed drafts, exportable packages, or reversible local backups.
- **UI Consistency**: Dark/light neon design language from `app.css` / `kit.js`, concise copy (info tooltips over clutter), zero bundler required, valid vanilla JS (`node --check`), atomic JSON persistence inside `clients/<slug>/outputs/`.

## 3. Navigation & Architecture Layout
- **Python Backend Engine Modules**: `core/engine/{brand_brain,creative_desk,seo_desk,landing_desk,coherence}.py`
- **Route Modules** (`core/console/desk_routes.py`): `brand_brain_routes`, `creative_desk_routes`, `seo_desk_routes`, `landing_desk_routes`, `coherence_routes`
- **Console UI Screens** (`core/console/ui/screens/`): `brandbrain`, `creative_static`, `creative_video`, `creative_influencers`, `seo_geo`, `seo_audit`, `seo_content`, `lp_builder`, `lp_cro`, `lp_speed`, `coherence`
- **Shared Key Handling**: `core/env_util.py` isolates store/Meta secrets strictly per client `.env` and shares provider AI/media/crawl tool keys when running under workspace clients.

## 4. Sub-PRDs
- [PRD-01: Central Living Brand Brain](01-PRD-BRAND-BRAIN.md)
- [PRD-02: Creative Desk (Static, 6-Stage Video, Influencers)](02-PRD-CREATIVE-DESK.md)
- [PRD-03: SEO / AEO / GEO & Content Desk](03-PRD-SEO-AEO-GEO-DESK.md)
- [PRD-04: Landing Pages, CRO & Speed Desk](04-PRD-LANDING-CRO-SPEED-DESK.md)
- [PRD-05: Cross-Domain Coherence & Closed-Loop Bus](05-PRD-COHERENCE-LOOP.md)
- [Execution Tickets](TICKETS.md)
