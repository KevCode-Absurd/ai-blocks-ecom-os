# PRD-08: Retention Desk (Email, SMS, WhatsApp and Push)

## 1. Why this desk
Phases 1 to 8 cover how a brand gets a first order: ads, creative, search, landing pages. This desk covers the
channels a brand owns after that: email, SMS, WhatsApp and push. It is where repeat orders come from.

The owner should be able to:
1. Connect Klaviyo (and WhatsApp Business, OneSignal) and see what is live, what is missing and what is losing money.
2. Build on-brand emails that pull colors, fonts, products, proof and voice from the Brand Brain, preview them on
   desktop, mobile and dark mode, and fix anything the checks flag.
3. Build the 9 core flows message by message (timing, triggers, exits, channel per step), sized to the brand's stage.
4. Write SMS, WhatsApp templates and push notifications that pass length and compliance checks for the market.
5. Push any of it to the platform as a draft in one click, after seeing the exact payload. Nothing is sent or scheduled
   to customers by this desk.

## 2. Hard contracts (same as PRD-00, plus)
- **Drafts only.** A push creates a Klaviyo template, draft campaign or draft flow, submits a WhatsApp template for
  Meta review, or creates a OneSignal template. It never schedules or sends a message to customers. Push routes are
  `role="owner"`, need `confirm: true`, and log every call to `outputs/retention_desk/push_log.jsonl` (payload hash,
  remote ids, who, when). A brand can turn platform writes off with `retention.platform_writes: false` in
  `clients/<slug>/brand.yaml` or `outputs/retention_desk/settings.json`.
- **Keys stay hidden.** `KLAVIYO_PRIVATE_API_KEY`, `WHATSAPP_TOKEN`, `WHATSAPP_BUSINESS_ACCOUNT_ID`,
  `ONESIGNAL_APP_ID`, `ONESIGNAL_API_KEY` are read from the brand's `.env` through `core/env_util.py`. Responses say
  only whether a key exists. Errors are scrubbed of keys and auth headers.
- **No invented offers or proof.** Offers, prices, discount codes and reviews come from the Brand Brain, the store
  data or the owner's input. If none exists, the email is written without one and the check says so.
- **Brand wall.** No brand names, domains or SKUs in `core/`, `knowledge/`, `docs/` or tracked tests.
- **Copy checks.** Every generated line passes `brand_grounding.lint_copy_quality` (no em dashes, no AI filler).
- **Every network call is injectable** (`transport=` / `fetcher=` / `dns_resolver=`). Tests never touch the network.

## 3. Sources
| Source | Goes into |
|---|---|
| `ecomos-sources/14-EML-email-lifecycle` (13 docs: Klaviyo courses, email strategy 2026, SMS strategy for $10M brands, SMS in 2026, RCS and LTV, email copywriting, email design) | `knowledge/playbooks/email_sms/ecomos_email.jsonl` cards; `knowledge/retention/*.json` |
| `ecomos-sources/17-CXP-post-purchase` (retention masterclass, delight journey, retention playbook) | post-purchase, review timing, loyalty and VIP cards; post-purchase and review flow steps |
| Skool AI CMO: Complete Email and SMS Flow Guide, Post-Purchase Flow, 50 Email Copy Frameworks, Klaviyo Audit Checklist, 12-Segment Cheat Sheet | flow blueprints, copy frameworks, segments, audit checklist |
| Skool AI CMO `email-design` skill (composition recipes, kit template, workhorse vs hero tiers) | email module vocabulary, recipes, art directions, bulletproof HTML rules |
| `ai-copy-blacklist.md` | already in `brand_grounding.py` |

Cards follow `_GENERATOR-CONTRACT.yaml` and PRD-07: 60 to 400 words, paraphrased (no 12-word copied spans), a source
per card, practitioner tier 3 at best, platform docs tier 1. Numbers in `benchmarks.json` must come from a card.

## 4. What gets built

### 4.1 Knowledge (`knowledge/playbooks/email_sms/`, `knowledge/retention/`)
- Cards with prefix `EM-` (schema pattern extended), domain `email_sms` in `card_retriever.DOMAIN_DIRS`, desk
  `retention` in `desk_rag.DESK_DOMAINS` (`["email_sms", "landing_cro"]`). Target 45 to 70 cards across flows,
  timing, segmentation, deliverability, list health, calendar and frequency caps, email copy, email design, SMS,
  WhatsApp, push, post-purchase, reviews, loyalty and VIP.
- Structured files the engine reads (schemas below): `flow_blueprints.json`, `copy_frameworks.json`,
  `segments.json`, `audit_checklist.json`, `email_recipes.json`, `compliance.json`, `benchmarks.json`.

`flow_blueprints.json`
```json
{"version": 1, "stages": {"starting": ["welcome", "abandoned_checkout", "post_purchase_education"],
                          "growing": ["...starting", "abandoned_cart", "browse_abandon", "review_request", "winback"],
                          "established": ["...all"]},
 "flows": [{"key": "welcome", "name": "Welcome series", "build_order": 1, "tier": "S", "min_stage": "starting",
            "trigger": {"type": "list|metric", "metric": "Subscribed to List"},
            "filters": ["Placed Order zero times since starting this flow"], "exit_conditions": ["Placed Order"],
            "goal": "...", "kpi": "...",
            "steps": [{"delay_hours": 0, "delay_from": "trigger|previous", "channel": "email|sms|whatsapp|push",
                       "goal": "...", "framework": "<copy_frameworks key>", "recipe": "<email_recipes key>",
                       "condition": null}],
            "category_notes": {"beauty": "...", "supplements": "...", "fashion": "...", "home": "...", "food": "...",
                               "pet": "...", "baby": "...", "fitness": "...", "jewelry": "..."},
            "cards": ["EM-..."]}]}
```
Flow keys: `welcome`, `abandoned_checkout`, `abandoned_cart`, `browse_abandon`, `post_purchase_education`,
`review_request`, `replenishment`, `winback`, `vip`, `sunset`.

`copy_frameworks.json`: `{"version":1,"frameworks":[{"key","name","kind":"subject|hook|cta|full_email","structure":[...],"best_for":[flow keys or "campaign"],"example_shape":"..."}]}`
(paraphrased structures, no copied example lines).
`segments.json`: `{"version":1,"segments":[{"key","name","group":"engagement|purchase|interest","definition","klaviyo_conditions":[...],"use_for"}]}` (12).
`audit_checklist.json`: `{"version":1,"checks":[{"key","area":"account|hygiene|flows|integration|deliverability|frequency","label","why","check":"api|dns|manual|data","fix","weight"}]}`
(the 15 Klaviyo settings, plus SPF, DKIM, DMARC, one-click unsubscribe, bulk-sender spam rate, sunset rule, frequency caps).
`email_recipes.json`: `{"version":1,"modules":[{"type","purpose","fields":[...]}],"recipes":[{"key","name","tier":"hero|workhorse","arc":[module types],"best_for":[...]}],"art_directions":[{"key","name","palette_rule","type_rule"}]}`.
`compliance.json`: `{"version":1,"sms":{"US":{...},"IN":{...},"UK":{...},"EU":{...},"global":{...}},"whatsapp":{...},"push":{...}}`
with consent rule, quiet hours, opt-out text, sender rules (India DLT header and `{#var#}` templates), limits.
`benchmarks.json`: `{"version":1,"items":[{"key","label","value","unit","stage","card":"EM-..."}]}`.

### 4.2 Engine (`core/engine/retention_desk.py`)
Storage under `clients/<slug>/outputs/retention_desk/`: `emails/<id>.json` (+ `.html`), `flows/<id>.json`,
`messages/<id>.json`, `audit.json`, `calendar.json`, `platform/<platform>_snapshot.json`, `push_log.jsonl`,
`settings.json`. Atomic JSON writes.

Public functions (routes call exactly these):
| Function | Returns |
|---|---|
| `get_state(root)` | connections, stage, flow coverage, last audit, email share, lists of emails, flows, messages, calendar, card count |
| `get_brand_kit(root)` | name, logo, colors, fonts, voice do and dont, products (id, title, price, url, image), offers, proof, store url, address, banned words, sources |
| `generate_email(root, payload, by="owner")` | email object. payload: `purpose` (campaign or flow), `goal`, `framework`, `recipe`, `art_direction`, `product_ids`, `offer`, `occasion`, `flow_key`, `step` |
| `revise_email(root, email_id, payload, by="owner")` | email object. payload: `module_index` + `fields`, or `subject` / `preview_text`, or `move` / `remove` / `add` a module |
| `render_email_preview(root, email_id, mode="desktop")` | HTML string (`desktop`, `mobile`, `dark`) |
| `export_email(root, email_id, fmt="html")` | `(bytes, content_type, filename)`; `html` or `json` |
| `lint_email(email, grounding=None)` | `{ok, errors, warnings, stats}` |
| `plan_flows(root)` | stage, recommended flows in build order with status (live on platform, draft here, missing), category notes, replenishment days from order data |
| `generate_flow(root, payload, by="owner")` | flow object with every step's message generated (email, SMS, WhatsApp or push). payload: `flow_key`, `channels`, `category` |
| `generate_message(root, payload, by="owner")` | message object. payload: `channel` (sms, whatsapp, push), `purpose`, `flow_key`, `product_ids`, `offer`, `jurisdiction` |
| `lint_sms(text, jurisdiction="global", kind="promotional")`, `lint_whatsapp(template)`, `lint_push(push)` | `{ok, errors, warnings, stats}` |
| `build_calendar(root, payload)` | dated campaign plan for N weeks with per-segment frequency caps and occasions |
| `run_audit(root, *, dns_resolver=None)` | score 0 to 100, every check with pass, fail or unknown and evidence, ranked fixes with cited cards |
| `pull_platform(root, platform, *, transport=None)` | read-only snapshot summary |
| `import_platform_csv(root, platform, kind, csv_text)` | snapshot summary from a Klaviyo CSV export |
| `preview_push(root, platform, object_type, object_id)` | exact payloads that would be sent, missing keys, warnings, `blocked` reason if any |
| `push_to_platform(root, platform, object_type, object_id, *, by, confirm, transport=None)` | remote ids and links; raises `ValueError` without `confirm` |
| `get_push_log(root)` | list of push records |

Objects:
- email: `{id, kind:"email", name, purpose, flow_key, step, subject, preview_text, framework, recipe, art_direction,
  modules:[{type, ...fields}], html, text_version, lint, grounding:{sources, product_ids, proof}, cards, created_at, updated_at, by}`.
  Module types: `header`, `hero`, `text`, `product_feature`, `product_grid`, `proof`, `offer`, `steps`, `faq`,
  `founder_note`, `cta`, `divider`, `footer`.
- message: `{id, kind:"sms"|"whatsapp"|"push", purpose, flow_key, step, jurisdiction, sms:{text} | whatsapp:{name,
  category, language, header, body, footer, buttons, examples} | push:{title, body, url, image}, lint, cards, ...}`.
- flow: `{id, kind:"flow", flow_key, name, trigger, filters, exit_conditions, stage, steps:[{index, delay_hours,
  delay_from, channel, goal, framework, condition, message_ref:{kind, id}}], cards, notes, ...}`.

Email HTML rules: table layout, 600px max, inline styles, web-safe font fallbacks behind brand fonts, every image
with alt text and width, bulletproof buttons, hidden preheader, dark-mode meta and colors, Klaviyo unsubscribe tag
`{% unsubscribe %}` and an address line in the footer, total size under 102 KB (Gmail clips above that).

Email checks: subject length (warn over 50, error over 90), preview text present (40 to 110), HTML size, alt text,
one primary call to action, https links, spam-trigger words, no em dashes, `lint_copy_quality`, offers and proof
traced to sources, image-to-text balance.

SMS checks: GSM-7 vs Unicode, segment count (160/153 and 70/67), brand name present, opt-out text where the market
needs it, quiet hours note, India DLT header and `{#var#}` form, link count. WhatsApp checks: lowercase snake_case
name, category, body up to 1024 characters, header and footer up to 60, numbered variables `{{1}}` in order and not
at the start or end, an example for each variable, button limits. Push checks: title up to 50, body up to 150,
https deep link.

Stage comes from the brand's own numbers (monthly orders or revenue from `brand_overview` / store data):
starting, growing or established. Replenishment days come from the median gap between a customer's repeat orders
of the same product, with the category default when there is too little data.

### 4.3 Platforms (`core/connect/messaging_platforms.py`)
- `platform_status(root)`: per platform, `has_key` and settings, never key values.
- Klaviyo (REST, `Authorization: Klaviyo-API-Key`, pinned `revision` header): read flows, campaigns, lists,
  segments, metrics, flow and campaign values reports (Placed Order as the conversion metric). Write drafts:
  templates (`editor_type: CODE`), draft email and SMS campaigns with the template assigned, and draft flows where
  the API allows (fall back to templates plus a flow spec file and say so).
- WhatsApp Cloud API: `POST /{WABA_ID}/message_templates` (submit for review only).
- OneSignal: `POST /templates` (no notification is sent).
- Exports for platforms with no write path: India DLT template CSV, WhatsApp BSP JSON, generic HTML.
- `build_payloads(platform, object, brand_kit)`: pure function used by preview and push, so the preview is exactly what is sent.
- `agents/d2c-meta-media-buyer/runtime/klaviyo_via_mcp.md`: how Claude Code reads and pushes drafts with the Klaviyo MCP connector instead of a key.

### 4.4 Console (`core/console/retention_desk_routes.py`, screens)
Nav group **Email & SMS** with 4 screens:
| Screen | id | What it shows |
|---|---|---|
| Retention | `ret-overview` | connections and Pull, stage, the 9 flows as live, draft or missing, audit score with ranked fixes, email share of revenue vs benchmark, calendar |
| Email studio | `ret-email` | brief form, live preview (desktop, mobile, dark), module editor, checks, sources used, Export and Push to Klaviyo |
| Flows | `ret-flows` | flow plan in build order, a flow's steps as a timeline with delays and channels, generate all messages, push |
| SMS, WhatsApp & push | `ret-messages` | channel tabs, composer, phone preview, live counters and checks, push or export |

Routes (`/api/desk/ret/...`): `GET state`, `GET brand_kit`, `POST pull`, `POST import`, `POST audit`,
`POST email/generate`, `POST email/revise`, `GET email/preview?id=&mode=`, `GET email/export?id=&format=`,
`GET flows/plan`, `POST flows/generate`, `POST message/generate`, `POST message/lint`, `POST calendar`,
`POST push/preview`, `POST push` (owner), `GET push/log`, `GET item?id=` (any saved email, flow or message).

### 4.5 Integration
Copilot gets a retention context block and the `retention` desk for RAG. Coherence checks that the offer in live
emails matches ads and landing pages. Sources lists the 3 platforms. Experiment log accepts `desk: "retention"`
(subject line and flow tests). Brand Brain `recent-changes.md` gets a line when a retention test wins.

## 5. Tests
`test_retention_knowledge.py` (cards pass `card_compiler check`, structured files load and cross-reference),
`test_retention_desk.py` (email build and checks, flows by stage, SMS, WhatsApp and push checks, audit with a fake
resolver, calendar caps, brand wall), `test_messaging_platforms.py` (payloads, fake transport, drafts only, keys never
in output, confirm required, writes off), routes test, `node --check` on screens, then browser QA on both local brands.

## 6. Not in this phase
Sending or scheduling to customers, live A/B result pulls from Klaviyo into the experiment log, RCS, a visual
drag-and-drop editor, and image generation for email heroes (the studio uses real product photos from the Brand Brain).

## 7. Known limits (2 Dec 2026)

- Klaviyo web links in push results (`/campaign/{id}/wizard`, `/flow/{id}/edit`, `/template/{id}/edit`) follow the usual Klaviyo URL shapes but were not checked against a live account. If one is wrong, the push itself still worked: open the item from Klaviyo's own list.
- The OneSignal `headings` field on templates is taken from the public API docs and was not checked against a live app.
- Copy is written by AI (the "Writing emails, pages and ads" model, Claude on the owner's plan by default). The AI picks the angle, the words and the layout. The Brand Brain is only the facts source and the checker: hard rules catch numbers, prices, offers and strong claims that are not in the facts, a second model checks claims and voice, one repair round runs, and any line still flagged is taken out with a note. If no model is reachable, the email is built from the old template and labelled "Template draft".
- Emails are designed by AI by default (the "Designing pages and emails" model). The AI lays out the whole email as its own HTML, with the brand's design guide (brand_brain/07_design.md), theme, logo and live site as context. Code checks it after: no scripts or forms, only the brand's own images and links, every visible line against the facts, and the logo, a brand colour and a brand font used; the design guide's own "never" rules are checked by a second model. The unsubscribe footer, the hidden preview line and the dark-mode tags are always added by code. The owner changes a designed email by describing the change, or switches it to the block editor.
- If design fails, the email falls back to AI-written blocks, then to the template, and a note says which.
- An AI email in blocks takes about 30 seconds; a designed email takes longer (see the live timing in TICKETS T9.11). Flow steps run four at a time.
- The engine never picks an offer by itself. Brand Brain offers are listed in the brief; the owner chooses one, or the email goes out with no offer and a note says so.
- Dark mode: logos sit on a white plate in dark mode so dark logos stay readable. Clients that force-invert colours (some Gmail apps) may still change the look.
- No push was made to a live Klaviyo, WhatsApp or OneSignal account in testing. All platform calls were tested with a fake transport.
