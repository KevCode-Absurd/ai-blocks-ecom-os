# PRD-07: Verified-Source RAG, Strict Brand-Truth Grounding, Full-Site Incremental CRO Evolution & Recursive Experiment Engine

## 1. Purpose & Problem Statement
While Phases 1–7 built the 6-Area D2C Operating System (`Overall Brand`, `Meta Ads`, `Google Ads`, `Creative Desk`, `SEO & AEO/GEO`, `Landing Pages & CRO`), three foundational intelligence upgrades are required so the system behaves like an elite D2C operator rather than a generic template generator:

1. **Multi-Domain Verified-Source Knowledge Base (RAG)**: Extend the existing scale-gated Playbook Card engine (`knowledge/playbooks/meta/*.jsonl`) across **Creative & Copy**, **Landing Pages & CRO & Speed**, **Google Ads**, and **SEO & AEO/GEO**, distilled strictly under `_GENERATOR-CONTRACT.yaml` rules (60–400 words, zero 12-word verbatim spans, strict tier rules, Twyman's Law discard gate, FIN/OPS preconditions, and `card_outcomes.py` win-rate weighting).
2. **Strict Brand-Truth Grounding & Anti-Slop Quality Gate**: Every static ad, video script, influencer brief, Google RSA, SEO piece, and CRO rewrite must pull directly from the brand's actual corpus (9-file Brand Brain + Ads Manager copy repo + creative analysis/tags + user-supplied past scripts/shoots + live website snapshot + past Experiment Log winners) and pass the deterministic `ai-copy-blacklist.md` linter (`brand_grounding.py`). Zero ungrounded AI filler.
3. **Full-Site Mirror & Gradual Incremental CRO Evolution**: Rather than inventing synthetic pages from scratch, download the real live store (homepage + collections + PDPs), extract real CSS tokens and section anatomy, and produce a **3-Stage Gradual Improvement Ladder** (Stage 1: 5 surgical quick wins -> Stage 2: 2–3 brand-faithful additive sections -> Stage 3: controlled structural tests) with a **Live Before/After Patched Snapshot Preview** overlaid directly on the downloaded storefront plus Shopify OS 2.0 Liquid export.
4. **Unified Cross-Desk Recursive Experiment Log**: Log every experiment across every desk (`baseline_ref`, `parent_experiment_id`, `mutation_axis`, cited RAG cards, probability score) and close the loop automatically when verdicts (`won` / `lost` / `inconclusive`) arrive by updating `card_outcomes.py`, appending dated learnings to `brand_brain/recent-changes.md`, and ranking the highest-probability next incremental single-variable mutations.

---

## 2. Skool & Drive Skills-to-Product Integration Matrix

### A. AI CMO Skills (`skool/AI CMO`)
| Source Skill | Software Integration Target | Role in Ecom OS |
|---|---|---|
| `brand-brain`, `brand-guide` | `core/engine/brand_brain.py`, `brand_grounding.py`, `#brandbrain` | 9-file living brand truth + historical copy/shoot corpus & visual token extraction |
| `recreate-winning-ads`, `static-ad-factory` | `creative_desk.py` `mode="iterate_winner"` + `#creative-static` | Extract 6-dimension Visual & Copy DNA from winning ads and generate 1-variable mutations |
| `scroll-stopper-static-ads`, `tof-statics`, `generate-50` | `creative_desk.py` + `ecomos_creative.jsonl` | Awareness-stage & scroll-stopper archetypes, batch sprint, safe-zone framing |
| `ugc-script`, `realistic-ai-ugc`, `ai-ugc-hooks`, `ai-satisfying-hooks` | `creative_desk.py` + `#creative-video` | 5-beat natural UGC spine (Hook, Setup, Demo, Turn underclaim, Soft CTA) + spoken cadence lint |
| `podcast-ad`, `talking-object-ad`, `zack-d-films-ads`, `claymation-ads` | `creative_desk.py` Video Format Presets | Production presets inside 6-Stage Video Pipeline with scene prompts |
| `strategic-audit`, `brief-v2`, `foreplay-creative-strategy` | `creative_desk.run_strategic_creative_audit` | Gap audit across desires, awareness stages, hook types, micro-personas, formats |
| `cro-brain`, `cro-audit` | `landing_desk.py` + `ecomos_cro.jsonl` + `#lp-cro` | Canonical DTC CRO checklists + live DOM diagnostic grading |
| `clone-from-screenshot` | `landing_desk.py` `crawl_site_snapshot` + `mode="faithful_mirror"` | Full-site capture, exact token/section mirror, live before/after patched snapshot iframe |
| `advertorial-v1`, `five-reasons-lp`, `five-reasons-lp-pro`, `shopify-liquid-themes` | `landing_desk.py` + Shopify OS 2.0 patch & `.zip` exporter | Funnel page builder + valid OS 2.0 `{% schema %}` Liquid snippet exporter |
| `ai-copy-blacklist.md` | `brand_grounding.lint_copy_quality` / `clean_slop_copy` | Deterministic blacklist linter across every generated text output |

### B. AI Operator & Knowledge Base (`skool/AI_Operator_Knowledge_Base`)
| Source Skill | Software Integration Target | Role in Ecom OS |
|---|---|---|
| `8 Design Levers`, `Layout Templates`, `Static Archetypes` | `creative_desk.py` + `#creative-static` | 8 structured visual levers (`mood`, `lighting`, `composition`, `angle`, `palette`, `photography_style`, `visual_density`, `typography_style`) |
| `5 Headline Angles`, `Ad Copy`, `Copy Frameworks`, `TEEP` | `creative_desk.py` `POST /api/desk/creative/headlines` + TEEP timeline | 5 rhetorical headline angles + second-by-second Trigger-Emotion-Evidence-Payoff timeline |
| `Hook x Hold Matrix`, `Andromeda Check`, `Creative Diversification` | `creative_desk.run_strategic_creative_audit` | Video 2x2 Hook vs Hold diagnosis + Andromeda entity/visual diversity scoring |
| `Keyword Tiers Heroes to Zombies`, `Search Term Intelligence`, `Quality Score` | `google_ads_desk.py` + `ecomos_google.jsonl` | 4-tier search intent triage, negative mining, objection mining |
| `Feedback Loops`, `SelfReflection`, `AB Test Designer` | `experiment_log.py` + `#experiment-log` | Math-first experiment tracking, card outcome weight updates, recursive child tests |

### C. Nuova Era AI Academy (`skool/Nuova Era AI Academy` & `AI Video School`)
| Source Skill | Software Integration Target | Role in Ecom OS |
|---|---|---|
| `Seedance 2.5 Prompter`, `Shot Architect`, `Nano Banana Pro`, `ElevenLabs Script Writer`, `Prompt Director` | `creative_desk.py` Video Prompt Pack exporter | Native bracketed scene prompts, 4-shot visual storyboards, ElevenLabs VO script formatting |

### D. Verified Drive Source Library (`ecomos-sources`, `_GENERATOR-CONTRACT.yaml`)
| Drive Folders | Repo Library Target | Strict Curation Filter Applied |
|---|---|---|
| `02-AVT`, `03-OFF`, `04-BRD`, `10-MCR`, `11-ADC` | `knowledge/playbooks/creative/ecomos_creative.jsonl` | Require margin math (OFF), trigger+quote (AVT), copy frameworks without SaaS tool fluff |
| `07-LPG`, `08-SPD`, `09-CRO` | `knowledge/playbooks/landing_cro/ecomos_cro.jsonl` | Separate page tactics (`LPG`) from statistical sample size/stopping rules (`CRO`) and field p75 (`SPD`); apply Twyman's Law against 20% CVR clickbait |
| `12-GAD` | `knowledge/playbooks/google_ads/ecomos_google.jsonl` | Modern search intent/negatives/PMax/feed rules; search terms as objection research |
| `15-SEO`, `16-AEO` | `knowledge/playbooks/seo_aeo/ecomos_seo_aeo.jsonl` | Collection consolidation, spec tables, 40-60 question citation panel measurement; drop "What is GEO?" filler |
| Explicitly Rejected | Excluded per `_GENERATOR-CONTRACT.yaml` | Dropshipping courses, generic leadership/team books, beginner tutorials, unverified "$X/mo" clickbait claims |

---

## 3. Data Models & Architecture

### 3.1 Multi-Domain RAG (`core/knowledge/desk_rag.py`)
- Extend `playbook_card.schema.json` with domain prefixes `CR`, `LP`, `GA`, `SA`, `OS` and domain-appropriate `skill` / `topic` / `platform_era` enums while keeping `MB-*` Meta cards 100% compatible.
- `card_retriever.load_cards(paths=None, domains=None)` defaults `domains=None` strictly to `meta/*.jsonl` so all Meta unit tests (`test_phase4_gate.py`, `test_expert.py`) remain untouched.
- `desk_rag.retrieve_for_desk(root, desk, query, *, skill=None, limit=6)` hard-filters cards against the active brand's `spend_tier`, `conversion_volume`, `aov_tier`, `market`, `cash`, and `team`, then ranks via hybrid BM25 + embeddings + authority + freshness + `card_outcomes.py` brand win/loss track record.

### 3.2 Brand-Truth Grounding & Anti-Slop Gate (`core/engine/brand_grounding.py`)
- Aggregates `brand_brain`, `playbooks/ad_copy_repo.json`, `playbooks/creative_analysis.json`, `creative_library/tags_v2/`, `brand_brain/reference_scripts.json`, `playbooks/website_context.json` + latest `site_snapshots`, DuckDB Meta winners, and `recursive_experiments.json`.
- `lint_copy_quality(text, grounding)` enforces `ai-copy-blacklist.md` rules (no em dashes, no false contrast stack, no parallel repetition stack, no triple short sentences, no rhetorical transition openers, no `"Imagine..."` openers, no AI cliché words, and zero brand banned claims).

### 3.3 Full-Site Mirror & Gradual CRO Evolution (`core/engine/landing_desk.py`)
- `crawl_site_snapshot(root, store_url, max_pages=10, fetcher=None)` captures multi-page storefront HTML, extracts CSS tokens + DOM section anatomy, and writes sanitized baseline previews under `clients/<slug>/outputs/landing_desk/site_snapshots/<snapshot_id>/`.
- `build_cro_evolution_ladder(root, snapshot_id, page_key)` emits:
  - `stage_1_quick_wins` (max 5 surgical changes)
  - `stage_2_section_additions` (2–3 additive sections styled from live CSS tokens)
  - `stage_3_structural_tests` (2 deeper hypothesis tests gated on Stage 1/2)
- `render_snapshot_preview(root, snapshot_id, page_key, tweak_ids)` overlays selected surgical CSS/HTML tweaks directly onto the captured live page so the user previews exact before/after changes before exporting Shopify OS 2.0 Liquid patches.

### 3.4 Unified Recursive Experiment Log (`core/engine/experiment_log.py`)
- Stores experiments in `outputs/desk/recursive_experiments.json` + `recursive_experiments_events.jsonl`, unifies Meta buyer & CRO experiments plus historical winners, tracks parent->child lineage (`v1 -> v2 -> v3`), scores probability of success (`0..100`), updates `card_outcomes.py` + `brand_brain/recent-changes.md` on verdict, and proposes ranked next incremental 1-variable tests.

---

## 4. Known Limits After Phase 8 (2 Dec 2026)
- **Template copy is rough on real brands.** The rule-based writers (headlines, hook pack, scripts) pass the linter but still glue brand-file fragments into awkward lines on both test brands. AI now writes this copy (T9.9), so this limit is closed. A model rewrite step over the grounded materials is the next quality step.
- **Scraped site text can be broken at the source.** `playbooks/website_context.json` holds cut-off strings (for example a review starting mid-word). Menu-like lines are now filtered out of offers and trust lines; the scraper itself was not changed.
- **Card license check needs the Drive sources.** All 145 new cards pass `card_compiler check` (schema, 60-400 words, tiers); the copied-text check needs `--sources` and was not run here.
- **Ladder stage in Coherence is inferred.** Stage counts as reached once a plan is built, then rises one step per winning Landing & CRO test in the experiment log (see `coherence.site_cro_signal`).
- **Creative questions pull Meta cards first** in Copilot because `desk_rag` ranks across both libraries.
- **Pre-existing test failure** `test_agent_memory.py::test_fts_search_and_no_embeddings_key` fails on the Phase 7 commit too; not caused by Phase 8.
