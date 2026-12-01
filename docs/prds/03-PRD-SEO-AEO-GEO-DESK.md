# PRD-03: SEO, AEO & GEO Visibility Desk

## Goal
Build Desk 3 (`#seo-geo`, `#seo-audit`, `#seo-content`) to measure and improve how D2C brands rank in both traditional search engines (Google SEO) and AI answer/generative engines (OpenAI ChatGPT, Google Gemini, Anthropic Claude) — turning visibility gaps directly into third-party publisher outreach and on-brand organic content.

## 1. AEO / GEO AI Visibility & Citation Outreach (`#seo-geo`)
- **5-Stage Buyer Query Planner**: Uses Brand Brain category, core products, customer language, and pain points to generate neutral buyer-journey prompts across 5 stages:
  1. `tof_problem` (unbranded pain/symptom discovery)
  2. `tof_exploration` (solution category exploration)
  3. `mof_comparison` (product type / competitor comparisons)
  4. `bof_consideration` (best-for recommendations)
  5. `bof_purchase` (trusted buying queries in brand region)
- **Multi-Engine Runner**: Queries **OpenAI** (`web_search_preview`), **Google Gemini** (`google_search` grounding), and **Anthropic Claude** (`web_search` tool, capped tool calls) with spend guardrails. Retains raw grounded answers, detects brand name/domain mentions, rank/sentiment, and extracts inline third-party citations. Failed/blocked queries stay unmeasured (never fabricated as zero).
- **Citation Gap & Publisher Outreach**:
  - Aggregates cited third-party articles where the active brand is **missing**, excludes the brand's own domains, strips tracking parameters (`utm_*`, `fbclid`, `gclid`, `ref`), and ranks publishers by citation count across engines/stages.
  - Inspects cited URLs (title, H1/headings, author/byline, contact clues, robots policy) and prepares editable outreach drafts grounded strictly in verified Brand Brain facts (`brain_hash` frozen so edits never get overwritten on re-scans).
  - Status workflow (`new`, `reviewed`, `contacted`, `featured`, `dismissed`), JSON/CSV/MD evidence export, and **Before vs After Re-Run** comparison.

## 2. End-to-End Technical SEO & AI-Crawler Audit (`#seo-audit`)
- Bounded live site crawler (HTTP + Firecrawl fallback) inspecting up to N store URLs + `robots.txt` + `sitemap.xml`:
  - **AI Crawler Access**: Explicit rules for `GPTBot`, `OAI-SearchBot`, `ClaudeBot`, `PerplexityBot`, `Google-Extended`.
  - **On-Page & Indexability**: HTTP status, canonical tags, duplicate/missing titles & meta descriptions, H1 hierarchy, image alt-text coverage, word count, internal broken links, OpenGraph coverage.
  - **E-Commerce Schema (`JSON-LD`)**: Validates `Product`, `Offer` (price, currency, availability), `AggregateRating`, `BreadcrumbList`, `FAQPage`, `Organization`.
  - **Prioritized Remediation Pack**: Before/After HTML & Shopify Liquid code snippets per finding + health scorecard.

## 3. On-Brand Content Studio (`#seo-content`)
- Generates long-form organic assets in the brand's exact voice (learned from Brand Brain + live site copy): `blog_post`, `comparison`, `buying_guide`, `collection_copy_faq`.
- Outputs editable Markdown/HTML, matching `Article` / `FAQPage` JSON-LD, internal links to Brand Brain products, quality/voice/AEO/zero-em-dash scorecard, and HTML/Markdown/Shopify Blog export.
