# PRD-02: Creative Desk (Static Ads, 6-Stage Video Pipeline & Influencers)

## Goal
Build the full end-to-end Creative Desk (`#creative-static`, `#creative-video`, `#creative-influencers`) powered by the Central Living Brand Brain and closed-loop connected to Desk 1 (Media Buyer Next 20 Ideas & Launch Studio).

## 1. Static Ads Studio (`#creative-static`)
- **Workflows**:
  - **Static Ad Sprint** (`generate-50` / `Static Ad Factory` / `scroll-stopper-static-ads`): Generate batches (5, 10, 20, or 50) diversified across awareness stages, buyer avatars, visual concepts (US vs Them, Sticky Note / Founder Note, Bento Features, Before/After, Bold Claim, Testimonial Frame), and Brand Brain colors/fonts.
  - **Recreate Winner** (`recreate-winning-ads`): Pull a winning ad from `winning-ads.md` or upload/describe a reference image -> extract Visual DNA -> generate fresh on-brand variations for target SKU.
  - **PDP Image Factory** (`PDP Image Factory`): Build 12 conversion-focused product page image slots (hero, callouts, ingredients/materials, comparison, how-to, lifestyle, trust, unboxing).
  - **Photoshoot Factory** (`Photoshoot Factory` / `instant-photoshoot`): Generate 10-15 cohesive campaign product/lifestyle image specs & renders from existing `brand_brain/assets/`.
- **Image Generation**: Adapter calling Gemini Imagen or OpenAI `gpt-image-1` when keys exist, storing rendered PNGs locally under `outputs/creative_desk/media/`, with dry-run / prompt-pack fallback.
- **Launch Handoff**: 1-click `Send to Media Buyer Launch` creates an actionable creative asset bundle ready for `launch_studio.py`.

## 2. Video Ads 6-Stage Pipeline (`#creative-video`)
Structured state-machine stored per video project in `clients/<slug>/outputs/creative_desk/video/<id>.json`:
- **Stage 1 — Script**: Build from scratch (product, avatar, target duration 15/30/45/60s, angle, 3 hook variants), paste own script, OR import an idea directly from Media Buyer (`Next 20 Ideas`) and flesh out using historical winning Meta video structures + Brand Brain voice. Zero em dashes enforced.
- **Stage 2 — Avatar**: Pick from Brand Avatar presets seeded from `customer-avatars.md` OR upload custom creator/avatar reference image (`avatar_upload`).
- **Stage 3 — Video Style**: Select format template (`ugc` Realistic AI UGC, `photorealistic` Brand Film, `animation_pixar` Talking Object, `podcast` Fake Podcast Ad, `claymation`, `comic_book`, `cgi_doc` Mechanism Mini-Doc).
- **Stage 4 — Character Sheets**: Extract every character & key object from script -> generate structured multi-angle Character Sheet consistency prompts (wardrobe, lighting, facial details, negative prompt) + optional reference sheet render.
- **Stage 5 — Storyboard**: Slice script into exact timed 5-second beats (`0-5s`, `5-10s`, `10-15s`, ...) matching target duration, specifying visual action, camera movement, spoken dialogue / VO, on-screen captions, SFX, and optional keyframe render.
- **Stage 6 — Prompts & Direct Clip Render**: Export per-beat prompts tailored for **Seedance 2.0**, **Higgsfield**, **Veo 3**, and **Kling**, plus 1-click direct API clip generation via `SEEDANCE_API_KEY` / `HIGGSFIELD_API_KEY` and `Send to Media Buyer Launch`.

## 3. Influencer & Creator Desk (`#creative-influencers`)
- **Creator Discovery**: Uses Brand Brain ICP, age/location/aesthetics, and niche filters -> discovers and scores fit via Apify (`APIFY_API_KEY`), Firecrawl (`FIRECRAWL_API_KEY`), and AI synthesis (with deterministic mockable adapters for offline tests).
- **Creator Analyzer & Product-Matched Script Generator**: Paste an Instagram handle or profile URL + optional bio/caption samples -> analyzes tone, hook pacing, and review style -> selects best-fit SKU from `products-and-positioning.md` -> generates a custom creator-native script + talking points.
- **Deals & Contracts**: Track creator pipeline (`discovered`, `shortlisted`, `outreach_sent`, `contracted`, `filmed`, `live`), calculate implied CPM/CPA, and generate editable usage-rights & whitelisting agreements (HTML/MD download).
