# PRD-05: Cross-Domain Coherence & Closed-Loop Intelligence Bus

## Goal
Ensure the Creative Desk, Meta Ads Media Buyer Desk, SEO/AEO Desk, and Landing Page / CRO Desk operate as one aligned funnel rather than disconnected silos, eliminating ad-to-landing-page scent breaks and audience mismatches.

## 1. Ad <-> Targeting <-> Landing Page Coherence Scorecard (`#coherence`)
For active/top Meta campaigns/ads paired with their Ad Set targeting specs and destination Landing Page (live store URL or built Funnel LP):
- **Five Scored Dimensions (`0-100` each + weighted Overall Score)**:
  1. **Audience / Persona Alignment**: Verifies ad demographic/interest targeting (age bracket, gender, gifting vs self-purchase intent) matches both Brand Brain target avatar AND landing page framing.
  2. **Message & Hook-to-Headline Scent**: Checks that core ad hook promise & keywords appear prominently in the landing page above-the-fold H1/subheadline.
  3. **Offer & Price Parity**: Verifies price, discount %, free shipping/COD threshold, and bundle names match between ad copy and landing page.
  4. **Brand Voice & Visual Continuity**: Checks Brand Brain guardrails, zero em dashes, and visual theme alignment.
  5. **Proof & Objection Coverage**: Verifies the buyer avatar's top objection raised in ad copy is answered by social proof/FAQ above or near fold on the destination page.
- **Hybrid Scoring Engine**: Deterministic Python structural & semantic matcher (fast, repeatable, offline-testable) + optional Gemini deep multimodal/semantic audit (`deep_gemini: true`).
- **Ranked Mismatch Queue & Direct Cross-Desk Links**: Every flagged mismatch shows `Ad says | Targeting says | LP says`, severity (`critical`, `high`, `medium`), and direct 1-click links (`Fix on LP Builder`, `Adjust Creative`, `Inspect in Ads Manager`) plus `Mark Resolved` logging back to Brand Brain.

## 2. Surfacing Across Both Media Buyer & Landing Desks
- Dedicated `#coherence` screen in the top hub.
- Compact live **Coherence Pill / Drawer** embedded in Media Buyer Desk (`today.js` / `manager.js`) AND Landing Pages Desk (`lp_builder.js` / `lp_cro.js`).
- **Closed-Loop Event Bus**: Records key cross-desk handoffs (`creative_to_launch`, `cro_winner_to_brain`, `coherence_resolved`, `meta_winner_to_brain`, `seo_question_to_creative`) into `outputs/coherence/loop_events.jsonl`.
- **Atlas Copilot Awareness**: Injects a concise Brand Brain Diagnosis + 4-Desk Summary + Top Coherence Mismatches packet into Copilot context (`core/console/copilot.py`).
