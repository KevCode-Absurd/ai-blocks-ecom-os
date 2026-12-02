# PRD-00: AI Blocks E-Commerce OS — Master Architecture & Integration Spec

## 1. Product Vision
Expand the verified D2C Meta Media Buyer Console (`meta-media-buyer-agent`) into an enclosed, closed-loop 6-Area Operating System for D2C e-commerce brands (`ai-blocks-ecom-os`), anchored by one canonical **Living Brand Brain**, one **Overall Brand Revenue Truth Hub**, and one **Cross-Domain Coherence Engine**:

1. **Overall Brand Hub & Living Brand Brain** (`#brand-overview`, `#brandbrain`, `#coherence`, `#founder`, `#mix`) — Canonical overall store revenue, blended ad spend (`Meta + Google + other`), blended MER/POAS/CAC, Founder business ledger, 9-file Living Brand Brain (voice, avatars, catalog, competitors, learnings, winners, assets), and Cross-Domain Coherence Scorecard. Automatically updated when experiments win, ads perform, or decisions change.
2. **Desk 1A: Meta Ads Media Buying Desk** (`#today`, `#manager`, `#actions`, `#analysis`, `#plan`, `#launch`, `#playbooks`) — Existing profit-verified Meta Ads cockpit (defaults to Meta-attributed revenue with optional Overall Store revenue toggle), connected directly to Creative Desk (`Send to Creative Desk`) and Coherence Scorecard.
3. **Desk 1B: Google Ads Media Buying Desk** (`#google-overview`, `#google-keywords`, `#google-audit`) — Multi-account Google Ads API / CSV / GA4 Bridge cockpit (strictly blank/connect-ready when unconnected with zero confounded numbers; defaults to Google-attributed revenue with Overall Store toggle), 4-Tier Intent Keyword & Negative Mining + Objection Research Miner, Past Headline & Bidding Analyzer, Merchant Center 70-char Title Optimizer, and 5-Gate Retail Scaling Checklist.
4. **Desk 2: Creative Desk** (`#creative-static`, `#creative-video`, `#creative-google`, `#creative-influencers`) — Cross-platform (`Meta` / `Google PMax & YouTube` / `Both`) Static Ad Studio, 6-Stage Video Ad Pipeline, Google RSA / PMax / Shopping Ad Copy Studio (grounded in Brand Brain & past Google headlines/bids with Google Ads Editor CSV export), and Influencer Discovery, Review-Style Analysis, Product-Matched Scripts & Deal/Contract Manager.
5. **Desk 3: SEO / AEO / GEO Desk** (`#seo-geo`, `#seo-audit`, `#seo-content`) — 5-Stage AI Answer Engine Visibility across OpenAI, Gemini, and Anthropic + Cited Publisher Outreach, Technical Site/AI-Crawler SEO Audit with code fixes, and On-Brand Organic Content Studio.
6. **Desk 4: Landing Pages, CRO & Speed Desk** (`#lp-builder`, `#lp-cro`, `#lp-speed`) — Google PageSpeed / Lighthouse / GTmetrix benchmarking & Dead-App Bloat Detection + Regression-Tested Codebase Optimizer, URL Cloner + 5-Template Funnel Builder (PDP, Advertorial, 5 Reasons Why, Interactive Quiz, Offer LP) with HTML & Shopify OS 2.0 `.zip` exports, and 10-Point CRO Audit + Microsoft Clarity/Hotjar Heatmap Intelligence & A/B Tracker.
8. **Desk 5: Retention Desk** (`#ret-overview`, `#ret-email`, `#ret-flows`, `#ret-messages`): Klaviyo, WhatsApp Business and OneSignal connections, on-brand Email Studio, the 9 core flows sized to the brand's stage, SMS, WhatsApp and push composers with compliance checks, and one-click push of drafts (never sends). See PRD-08.
7. **Cross-Domain Coherence & Closed-Loop Bus** (`#coherence`) — Audits alignment across **Ad Creative <-> Audience/Intent Targeting <-> Destination Landing Page**, flags persona/offer/message mismatches, and keeps Overall Brand, Meta Ads, Google Ads, Creative, SEO, and Landing Pages synchronized through a shared feedback bus and Atlas Copilot.

## 2. Hard Non-Negotiable Contracts
- **Brand Wall Isolation**: Zero client names, domains, SKUs, or client paths inside `core/`, `agents/`, `docs/`, or tracked tests. Every client lives strictly inside gitignored `clients/<slug>/`. Enforced by `core/test/test_phase0_contracts.py`.
- **Zero Em Dashes in Generated Brand Copy**: Never emit Unicode em dashes (`\u2014`) in any generated Brand Brain document, ad script, static prompt, outreach pitch, SEO article, or landing page copy.
- **No Unapproved Live Mutations**: Never mutate live Meta campaigns, publish directly to live Shopify themes, or auto-send emails/DMs to creators or publishers. All actions produce previewed drafts, exportable packages, or reversible local backups.
- **UI Consistency**: Dark/light neon design language from `app.css` / `kit.js`, concise copy (info tooltips over clutter), zero bundler required, valid vanilla JS (`node --check`), atomic JSON persistence inside `clients/<slug>/outputs/`.

## 3. Navigation & Architecture Layout
- **Python Backend Engine Modules**: `core/engine/{brand_overview,brand_brain,brand_grounding,google_ads_desk,creative_desk,seo_desk,landing_desk,coherence,experiment_log}.py`
- **Multi-Domain RAG Knowledge Modules**: `core/knowledge/{card_retriever,desk_rag,card_outcomes,card_compiler}.py` backed by verified Playbook Card JSONL libraries under `knowledge/playbooks/{meta,creative,landing_cro,google_ads,seo_aeo}/`
- **Route Modules** (`core/console/desk_routes.py`): `brand_overview_routes`, `brand_brain_routes`, `google_ads_routes`, `creative_desk_routes`, `seo_desk_routes`, `landing_desk_routes`, `coherence_routes`, `experiment_log_routes`
- **Console UI Screens** (`core/console/ui/screens/`): `brand_overview`, `brandbrain`, `experiment_log`, `coherence`, `google_overview`, `google_keywords`, `google_audit`, `creative_static`, `creative_video`, `creative_google`, `creative_influencers`, `seo_geo`, `seo_audit`, `seo_content`, `lp_builder`, `lp_cro`, `lp_speed`
- **Shared Key Handling**: `core/env_util.py` isolates store/Meta/Google secrets strictly per client `.env` and shares provider AI/media/crawl tool keys when running under workspace clients.

## 4. Sub-PRDs
- [PRD-01: Central Living Brand Brain](01-PRD-BRAND-BRAIN.md)
- [PRD-02: Creative Desk (Static, 6-Stage Video, Influencers)](02-PRD-CREATIVE-DESK.md)
- [PRD-03: SEO / AEO / GEO & Content Desk](03-PRD-SEO-AEO-GEO-DESK.md)
- [PRD-04: Landing Pages, CRO & Speed Desk](04-PRD-LANDING-CRO-SPEED-DESK.md)
- [PRD-05: Cross-Domain Coherence & Closed-Loop Bus](05-PRD-COHERENCE-LOOP.md)
- [PRD-06: Overall Brand Hub, Google Ads Desk & Cross-Platform Creative](06-PRD-OVERALL-BRAND-AND-GOOGLE-ADS.md)
- [PRD-07: Verified-Source RAG, Brand-Truth Grounding, Full-Site Incremental CRO & Recursive Experiment Engine](07-PRD-GROUNDED-RAG-SKILLS-AND-RECURSIVE-LOOP.md)
- [PRD-08: Retention Desk (Email, SMS, WhatsApp and Push)](08-PRD-RETENTION-EMAIL-SMS-WHATSAPP-PUSH.md)
- [Execution Tickets](TICKETS.md)
