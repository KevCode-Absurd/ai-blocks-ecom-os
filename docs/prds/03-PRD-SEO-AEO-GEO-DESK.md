# PRD-03: SEO, AEO & GEO Visibility Desk (Frontshelf-Aligned)

## Goal
Build Desk 3 (`#seo-geo`, `#seo-audit`, `#seo-content`) to measure and grow how D2C brands rank across both Google/Bing organic search and AI Answer/Generative Engines (OpenAI ChatGPT, Google Gemini, Anthropic Claude, plus Perplexity/Grok tracking), translating AI & search gaps directly into cited publisher/directory outreach, factual source fixes, technical/AI-crawler fixes, and high-intent organic pages & free tools.

## 1. AEO / GEO Visibility, Wrong-Facts Detector & Publisher Outreach (`#seo-geo`)
Inspired by D2C Answer Engine Optimization workflows (including Frontshelf patterns):
- **5-Stage Buyer Question Planner (up to 50 prompts)**: Builds neutral, non-branded + comparison buyer questions from Brand Brain category, SKUs, customer language, and pain points across:
  1. `tof_problem` (problem/symptom discovery)
  2. `tof_exploration` (category exploration)
  3. `mof_comparison` (Brand vs Competitor / Best alternatives)
  4. `bof_consideration` (trusted recommendations)
  5. `bof_purchase` (ready-to-buy / pricing / availability queries)
- **Multi-Engine Search-Grounded Runner**: Queries **OpenAI** (`web_search_preview`), **Google Gemini** (`google_search`), and **Anthropic Claude** (`web_search` tool, capped calls) with budget guardrails. Retains raw grounded answers, detects brand mention + rank/position, extracts inline third-party citations, and preserves unmeasured error states honestly without fabricating zero-fills.
- **Competitor Map & Weekly Rival Notes**: Extracts which rival brands AI engines recommend instead of the active brand, tracks rival share-of-mentions, and diffs consecutive runs ("Rival X newly cited on query Y").
- **Wrong-Facts-in-AI Detector (Fix at the Source)**: Audits brand-mentioning AI answers against Brand Brain ground truth (pricing, active offers/bundles, COD/shipping terms, product specs, banned claims) -> flags stale or wrong AI facts with exact source-fix recommendations (PDP copy fix, JSON-LD `Offer` fix, or publisher correction draft).
- **Cited Publisher & Directory Outreach**: Filters brand-absent third-party citations, excludes owned domains, strips tracking query params (`utm_*`, `fbclid`, `gclid`, `ref`), inspects target article headings/author/contact cues, generates editable fact-grounded pitches & directory listing packs with frozen `brain_hash` + run evidence (edits survive re-scans), status pipeline (`new`, `reviewed`, `contacted`, `featured`, `dismissed`), JSON/CSV/MD export, and Month-over-Month / Run-over-Run visibility diff.
- **AI Referrals & Search Console Telemetry**: Tracks AI answer referral sessions (`chatgpt.com`, `claude.ai`, `perplexity.ai`, `gemini.google.com`, `copilot.microsoft.com`) and Google Search Console clicks/impressions via CSV/JSON import or telemetry snapshots.

## 2. Technical SEO, AI-Crawler & `llms.txt` Audit (`#seo-audit`)
- Bounded live site crawler (HTTP + Firecrawl fallback) checking:
  - **AI Crawler Readiness**: `robots.txt` policies for `GPTBot`, `OAI-SearchBot`, `ClaudeBot`, `PerplexityBot`, `Google-Extended`.
  - **`llms.txt` Standard**: Checks `/llms.txt` presence + **1-Click Brand Brain `llms.txt` Generator** summarizing brand overview, hero products, approved specs/pricing, policies, and canonical links for AI crawlers.
  - **Crawl, Meta & Internal Links**: `sitemap.xml`, HTTP status, canonical tags, title/meta descriptions, H1 hierarchy, image `alt` coverage, word count, internal broken links, OpenGraph tags.
  - **E-Commerce Schema (`JSON-LD`)**: `Product`, `Offer` (price, currency, availability), `AggregateRating`, `BreadcrumbList`, `FAQPage`, `Organization`.
  - **AI-Slop / Thin & Stale Page Detector**: Flags generic thin pages for content refresh alongside prioritized Before/After HTML & Shopify Liquid code fixes.

## 3. On-Brand Content, Comparison & Free-Tool Studio (`#seo-content`)
- Generates organic assets in the brand's exact voice (Brand Brain + crawled copy) across 7 formats:
  1. `blog_post` (answer-first SEO/AEO article)
  2. `comparison` (`Brand vs Competitor` from `competitors.md`)
  3. `alternatives` (`Best Competitor Alternatives`)
  4. `buying_guide` / `styling_guide`
  5. `free_tool` (embeddable interactive HTML/JS calculator/finder tool tailored to brand category to earn links & AI recommendations)
  6. `programmatic_batch` (structured programmatic SEO page pack across SKUs x buyer use-cases)
  7. `collection_copy_faq` & `page_refresh` (stale page rewrite)
- Enforces zero em dashes, auto-generates `Article`/`FAQPage`/`SoftwareApplication` JSON-LD, scores AEO quotability & voice compliance, and exports Markdown / HTML / Shopify Blog JSON.
