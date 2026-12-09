/* Unified Workspace Hub Engine (PRD-18):
   Consolidates all 56 restored archived screens + 20 active screens into zero-overlap tabbed Hubs,
   with lazy on-demand CSS/JS loading, hover prefetch, 100% legacy #hash deep-link routing,
   Ctrl+K full-catalog search, dynamic Date Picker control, and money-privacy enforcement. */
(() => {
  "use strict";

  /* ------------------------------------------------------------------ Lazy asset manifest for restored screens */
  const CRM_DEPS = ["screens/crm.css", "screens/crm_common.js", "screens/crm_call.js"];
  const ASSETS = {
    // Actions
    approvals: { js: "screens/approvals.js", css: "screens/approvals.css" },
    // Meta Ads
    launch: { js: "screens/launch.js", css: "screens/launch.css" },
    plan: { js: "screens/plan.js", css: "screens/plan.css" },
    playbooks: { js: "screens/playbooks.js", css: "screens/playbooks.css" },
    pacing: { js: "screens/pacing.js", css: "screens/pacing.css" },
    budget: { js: "screens/budget.js", css: "screens/budget.css" },
    goals: { js: "screens/goals.js", css: "screens/goals.css" },
    analysis: { js: "screens/analysis.js", css: "screens/analysis.css" },
    ads: { js: "screens/ads.js", css: "screens/ads.css" },
    valuerules: { js: "screens/valuerules.js", css: "screens/valuerules.css" },
    capi: { js: "screens/capi.js", css: "screens/capi.css" },
    signals: { js: "screens/signals.js", css: "screens/signals.css" },
    history: { js: "screens/history.js", css: "screens/history.css" },
    // Google Ads
    "google-keywords": { js: "screens/google_keywords.js", css: "screens/google_keywords.css" },
    "google-audit": { js: "screens/google_audit.js", css: "screens/google_audit.css" },
    // Creative Studio
    "creative-video": { js: "screens/creative_video.js", css: "screens/creative_video.css" },
    "creative-influencers": { js: "screens/creative_influencers.js", css: "screens/creative_influencers.css" },
    "creative-google": { js: "screens/creative_google.js", css: "screens/creative_google.css" },
    // SEO & AEO/GEO
    "seo-geo": { js: "screens/seo_geo.js", css: "screens/seo_geo.css" },
    "seo-audit": { js: "screens/seo_audit.js", css: "screens/seo_audit.css" },
    "seo-content": { js: "screens/seo_content.js", css: "screens/seo_content.css" },
    // Landing Pages & CRO
    "lp-builder": { js: "screens/lp_builder.js", css: "screens/lp_builder.css" },
    "lp-cro": { js: "screens/lp_cro.js", css: "screens/lp_cro.css" },
    "lp-speed": { js: "screens/lp_speed.js", css: "screens/lp_speed.css" },
    // Retention
    "ret-email": { js: "screens/ret_email.js", css: "screens/ret_email.css" },
    "ret-flows": { js: "screens/ret_flows.js", css: "screens/ret_flows.css" },
    "ret-messages": { js: "screens/ret_messages.js", css: "screens/ret_messages.css" },
    // Profit & Founder P&L
    founder: { js: "screens/founder.js", css: "screens/founder.css" },
    // Costs, Shipping & Stock
    inputs: { js: "screens/inputs.js", css: "screens/inputs.css" },
    shipping: { js: "screens/shipping.js", css: "screens/shipping.css" },
    stock: { js: "screens/stock.js", css: "screens/stock.css" },
    "founder-stock": { js: "screens/founder_stock.js", css: "screens/founder_stock.css" },
    // Brand Brain & Learning
    coherence: { js: "screens/coherence.js", css: "screens/coherence.css" },
    memory: { js: "screens/memory.js", css: "screens/memory.css" },
    lessons: { js: "screens/lessons.js", css: "screens/lessons.css" },
    learn: { js: "screens/learn.js", css: "screens/learn.css" },
    // Experiments & Lift
    "experiment-log": { js: "screens/experiment_log.js", css: "screens/experiment_log.css" },
    experiments: { js: "screens/experiments.js", css: "screens/experiments.css" },
    lift: { js: "screens/lift.js", css: "screens/lift.css" },
    // Control Plane & Governance
    sources: { js: "screens/sources.js", css: "screens/sources.css" },
    data: { js: "screens/data.js", css: "screens/data.css" },
    rules: { js: "screens/rules.js", css: "screens/rules.css" },
    log: { js: "screens/log.js", css: "screens/log.css" },
    traces: { js: "screens/traces.js", css: "screens/traces.css" },
    // Agent Command
    agent: { js: "screens/agent.js", css: "screens/agent.css" },
    // Agency & CRM
    "crm-today": { js: "screens/crm_today.js", deps: CRM_DEPS },
    "crm-pipeline": { js: "screens/crm_pipeline.js", deps: CRM_DEPS },
    "crm-calls": { js: "screens/crm_calls.js", deps: CRM_DEPS },
    "crm-reps": { js: "screens/crm_reps.js", deps: CRM_DEPS },
    "crm-learning": { js: "screens/crm_learning.js", deps: CRM_DEPS },
    "crm-contracts": { js: "screens/crm_contracts.js", deps: CRM_DEPS },
    "crm-onboarding": { js: "screens/crm_onboarding.js", deps: CRM_DEPS },
    access: { js: "screens/access.js", deps: CRM_DEPS },
    // Settings
    setup: { js: "screens/setup.js", css: "screens/setup.css" },
  };

  /* ------------------------------------------------------------------ Canonical Zero-Overlap Hub Definitions */
  const ICO_SEO = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M8 11h6M11 8v6"/></svg>';
  const ICO_LP = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 9v11"/></svg>';
  const ICO_EXP = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3h6M10 3v5.5L5.2 17a2 2 0 0 0 1.7 3h10.2a2 2 0 0 0 1.7-3L14 8.5V3"/><path d="M8 14h8"/></svg>';

  const HUBS = [
    {
      id: "actions",
      label: "Actions",
      guide: "screen-actions",
      tabs: [
        { id: "actions", label: "Action Queue", hint: "Review, edit, and approve pending budget, pause, and scale moves before anything touches Meta.", keywords: "actions queue approve reject pending moves" },
        { id: "approvals", label: "Email Approvals & Outbox", hint: "Send approval digests by email, inspect the outbox, and verify approval delivery.", keywords: "approvals email outbox digest test" },
      ],
    },
    {
      id: "today",
      label: "Meta Ads",
      guide: "overview",
      tabs: [
        { id: "today", label: "Overview", dates: true, hint: "Check daily Meta ROAS, profit after ads, live campaigns, and run Setup Check or Drop Diagnosis.", keywords: "meta overview today live campaigns roas poas setup check" },
        { id: "manager", label: "Ads Manager", dates: true, hint: "Inspect campaigns, ad sets, and ads side by side, adjust budgets safely, or launch a paused Draft Builder.", keywords: "ads manager campaigns adsets table filter draft" },
        {
          id: "launch-group",
          label: "Launch & Playbooks",
          defaultChild: "launch",
          children: [
            { id: "launch", label: "Launch Studio", hint: "Build compliant paused Meta campaigns with naming, exclusions, previews, and pre-flight checks.", keywords: "launch studio create campaign paused draft meta" },
            { id: "plan", label: "Plan Next", hint: "See prioritized creative and campaign next moves, generate creative briefs, and upload assets.", keywords: "plan next board creative brief client brief" },
            { id: "playbooks", label: "Playbooks", hint: "Manage your reusable Meta scaling, testing, and retargeting playbooks.", keywords: "playbooks rules templates scaling testing" },
          ],
        },
        {
          id: "budget-group",
          label: "Budget & Pacing",
          defaultChild: "pacing",
          children: [
            { id: "pacing", label: "Pacing", hint: "Track monthly spend pace against target and propose safe step adjustments.", keywords: "pacing monthly spend target run rate" },
            { id: "budget", label: "Budget Curves", hint: "Model diminishing returns across campaigns to allocate each next rupee where marginal profit is highest.", keywords: "budget curves diminishing returns marginal allocation" },
            { id: "goals", label: "Goals & Floors", hint: "Set target ROAS, CPA, or profit floors that guide every Meta recommendation.", keywords: "goals floors target roas cpa strategy mode" },
          ],
        },
        {
          id: "meta-deep",
          label: "Deep Dive & Signals",
          defaultChild: "analysis",
          children: [
            { id: "analysis", label: "Analysis", dates: true, hint: "Break down winners and leaks by placement, age, gender, region, audience, and creative element.", keywords: "analysis breakdown placements age gender regions funnel" },
            { id: "ads", label: "Ad Library", hint: "Browse synced Meta ads with visual previews, hook/hold metrics, and creative tags.", keywords: "ads library gallery visual tags hooks" },
            { id: "valuerules", label: "Value Rules", hint: "Create Meta Value Rules to bid higher on profitable segments and cap low-margin traffic.", keywords: "value rules bid adjustments segments" },
            { id: "capi", label: "Profit CAPI", hint: "Send gross-profit conversion values back to Meta so the algorithm optimizes for profit, not vanity revenue.", keywords: "capi profit to meta conversions api server side" },
            { id: "signals", label: "Signals & Compliance", hint: "Inspect pixel/CAPI event match quality, catalog health, and policy compliance checks.", keywords: "signals compliance emq pixel quality" },
            { id: "history", label: "Account History", hint: "Generate a full PDF/HTML historical audit of ad account performance and revenue trends.", keywords: "account history pdf report audit" },
          ],
        },
      ],
    },
    {
      id: "google-overview",
      label: "Google Ads",
      guide: "google-ads",
      tabs: [
        { id: "google-overview", label: "Overview", dates: true, hint: "Track Search, PMax, Standard Shopping, Demand Gen, and GA4 Search Bridge in one view.", keywords: "google ads overview pmax shopping search ga4" },
        { id: "google-keywords", label: "Keywords & Negatives", hint: "Mine search terms, block wasted spend with negative lists, and build 4-tier search blueprints.", keywords: "google keywords search terms negatives blueprint" },
        { id: "google-audit", label: "Feed & Bidding Audit", hint: "Optimize Merchant Center product titles, RSA headlines, and bidding guardrails.", keywords: "google audit feed merchant center titles bidding" },
      ],
    },
    {
      id: "creative-static",
      label: "Creative Studio",
      guide: "creative-studio",
      tabs: [
        { id: "creative-static", label: "Static Ads", hint: "Generate brand-grounded static sprints, winner iterations, PDP 12-slot sets, and photoshoot briefs.", keywords: "static ads studio sprint recreate winner pdp photoshoot" },
        { id: "creative-video", label: "Video Ads", hint: "Run the full 6-stage Video Ad pipeline: hook packs, scripts, storyboards, AI avatars, and clip renders.", keywords: "video ads ugc hooks script storyboard avatar clip render" },
        { id: "creative-influencers", label: "Influencers & UGC", hint: "Discover creators, score past UGC performance, track outreach deals, and manage contracts.", keywords: "influencers creators ugc outreach deals contracts" },
        { id: "creative-google", label: "Google Ad Copy", hint: "Generate brand-checked Search RSA headlines, descriptions, and PMax asset copy ready for export.", keywords: "google ad copy rsa headlines pmax text" },
      ],
    },
    {
      id: "seo-geo",
      label: "SEO & AEO/GEO",
      icon: ICO_SEO,
      standalone: true,
      about: "Grow organic Google and AI-answer visibility: track AEO/GEO citations, run technical audits and llms.txt checks, and publish brand-grounded SEO content.",
      guide: "seo-aeo-geo",
      tabs: [
        { id: "seo-geo", label: "AEO / GEO (AI Search)", hint: "Ask buyer questions that don't name you on Claude (your plan), OpenAI and Gemini (with keys), or paste answers from ChatGPT, Gemini, Perplexity, Google AI Mode and Copilot. See if you're named, recommended or cited, and what to fix.", keywords: "seo aeo geo ai search citations frontshelf outreach" },
        { id: "seo-audit", label: "Technical Audit", hint: "Check AI search bots can reach your pages and prices, then fix metadata, schema and indexing issues.", keywords: "seo technical audit crawl schema meta tags llms.txt" },
        { id: "seo-content", label: "Content Studio", hint: "Generate fact-checked, brand-voice SEO blogs, buying guides, and collection copy ready to export.", keywords: "seo content studio blog articles collection copy" },
      ],
    },
    {
      id: "lp-builder",
      label: "Landing Pages & CRO",
      icon: ICO_LP,
      standalone: true,
      about: "Turn ad clicks into orders: build or clone high-converting D2C landing pages, run CRO & heatmap audits, and optimize Core Web Vitals speed.",
      guide: "landing-pages-cro",
      tabs: [
        { id: "lp-builder", label: "Page Builder & Cloner", hint: "Build 5 D2C funnel page types, clone reference URLs, and export Shopify OS 2.0 sections grounded in Brand Brain.", keywords: "landing page builder cloner shopify funnel os 2.0 sections" },
        { id: "lp-cro", label: "CRO & Heatmaps", hint: "Audit conversion leaks above the fold, import heatmap findings, and prioritize high-lift CRO experiments.", keywords: "cro conversion rate optimization heatmaps audit funnel" },
        { id: "lp-speed", label: "Site Speed", hint: "Benchmark Core Web Vitals (LCP, INP, CLS), generate safe storefront speed fixes, and roll back anytime.", keywords: "site speed core web vitals lcp cls performance rollback" },
      ],
    },
    {
      id: "ret-overview",
      label: "Retention",
      guide: "retention-desk",
      tabs: [
        { id: "ret-overview", label: "Overview & Calendar", hint: "Check Klaviyo, WhatsApp, and OneSignal connections, flow coverage gaps, and your monthly campaign calendar.", keywords: "retention overview klaviyo calendar flows audit" },
        { id: "ret-email", label: "Email Studio", hint: "Design brand-kit emails with live preview, fact-checking, one-click revisions, and ESP export.", keywords: "email studio design html klaviyo newsletter" },
        { id: "ret-flows", label: "Automated Flows", hint: "Plan and generate Welcome, Abandoned Cart, Browse, Post-Purchase, and Winback lifecycle flows.", keywords: "retention flows welcome abandoned cart post purchase winback" },
        { id: "ret-messages", label: "SMS, WhatsApp & Push", hint: "Write compliant SMS, WhatsApp, and Push messages with character/segment counters and lint checks.", keywords: "sms whatsapp push messages compliance lint" },
      ],
    },
    {
      id: "profit",
      label: "Profit & P&L",
      guide: "screen-profit",
      tabs: [
        { id: "profit", label: "Campaign Profit (POAS)", dates: true, hint: "See true contribution profit after product cost, shipping, payment fees, returns, and ad spend per campaign.", keywords: "profit poas contribution margin waterfall campaign" },
        { id: "founder", label: "Founder P&L & Cash Flow", dates: true, hint: "Review full store P&L, Balance Sheet, Cash Flow, GST/Sales Tax, product recipes, and financial warnings.", keywords: "founder pnl balance sheet cash flow gst tax statements" },
      ],
    },
    {
      id: "costs",
      label: "Costs & Stock",
      guide: "screen-costs",
      tabs: [
        { id: "costs", label: "Unit Costs & COGS", dates: true, hint: "Maintain accurate SKU COGS, payment fees, and gross margins that power every profit calculation.", keywords: "costs cogs sku margin unit economics" },
        { id: "inputs", label: "Input Costs & Hedges", hint: "Track raw material / commodity cost shifts and active hedges affecting product margins.", keywords: "input costs raw materials gold commodity hedges" },
        { id: "shipping", label: "Shipping & RTO", hint: "Analyze courier costs, prepaid vs COD return-to-origin (RTO) loss, and PIN-code COD-off savings.", keywords: "shipping rto courier cod prepaid delivery" },
        { id: "stock", label: "Catalog Stock", hint: "Spot sold-out or broken-size SKUs still getting ad spend and auto-hide them from Meta catalog ads.", keywords: "catalog stock out of stock sold out hide ads" },
        { id: "founder-stock", label: "Reorder Planner", hint: "Forecast days of inventory cover, calculate reorder quantities, and export supplier purchase orders.", keywords: "reorder planner inventory stockout days cover po" },
      ],
    },
    {
      id: "brandbrain",
      label: "Brand Brain",
      guide: "screen-memory",
      tabs: [
        { id: "brandbrain", label: "Living Brand Brain", hint: "Edit the 9 canonical brand truth files, buyer avatars, product assets, and grounded RAG corpus.", keywords: "brand brain files avatars positioning assets rag" },
        { id: "coherence", label: "Coherence Loop", hint: "Catch message, price, or offer mismatches between Ads, Landing Pages, SEO, and Retention emails.", keywords: "coherence scorecard mismatch loop cross domain" },
        {
          id: "brain-mem",
          label: "Memory & Learning",
          defaultChild: "memory",
          children: [
            { id: "memory", label: "Brand Memory", hint: "Inspect and confirm persistent facts the AI remembers about your brand and customers.", keywords: "memory facts confirm brand rules" },
            { id: "lessons", label: "Performance Lessons", hint: "Review distilled lessons learned from past winning and losing campaigns.", keywords: "lessons insights history patterns" },
            { id: "learn", label: "Golden Evals & Versions", hint: "Run golden benchmark evals, review prompt drafts, and manage pack versions.", keywords: "learning golden evals prompt versions" },
          ],
        },
      ],
    },
    {
      id: "experiment-log",
      label: "Experiments & Lift",
      icon: ICO_EXP,
      standalone: true,
      about: "Run disciplined growth testing: log every hypothesis across ads, landing pages, and retention, manage Meta A/B tests, and measure true incrementality lift.",
      guide: "experiments",
      tabs: [
        { id: "experiment-log", label: "Experiment Log", hint: "Track cross-desk hypotheses, verdicts (Win / Loss / Inconclusive), and feed winners back into Brand Brain.", keywords: "experiment log hypothesis verdict iteration testing" },
        { id: "experiments", label: "Ad Tests", hint: "Draft and monitor structured Meta split tests and creative/audience experiments.", keywords: "ad tests ab split test meta experiments" },
        { id: "lift", label: "Incrementality & Lift", hint: "Design conversion/geo lift studies and calibrate Meta attribution against true incremental store sales.", keywords: "lift incrementality geo holdout calibration factor" },
      ],
    },
    {
      id: "control-center",
      label: "Control Plane",
      guide: "screen-sources",
      tabs: [
        { id: "control-center", label: "System & Connections", hint: "Manage .env API keys, OAuth, MCP servers, 24/7 Cloud sync, guardrails, and health diagnostics.", keywords: "control plane env keys mcp cloud sync health guardrails" },
        { id: "sources", label: "Sources & Uploads", hint: "Connect Shopify, WooCommerce, Shiprocket, Metabase, or drop CSV exports with auto-mapping.", keywords: "sources upload csv shopify metabase shiprocket connectors" },
        { id: "data", label: "Warehouse Data", hint: "Browse live DuckDB warehouse tables directly and download clean CSV slices.", keywords: "data warehouse duckdb tables csv browser" },
        {
          id: "gov-group",
          label: "Rules, Log & Traces",
          defaultChild: "rules",
          children: [
            { id: "rules", label: "Safety Rules", hint: "Inspect the active money guardrails, pause rules, and budget caps protecting your account.", keywords: "rules guardrails pause caps limits" },
            { id: "log", label: "Activity Log", hint: "Audit the full hash-chained ledger of every sync, proposal, approval, and executed change.", keywords: "log ledger audit trail history" },
            { id: "traces", label: "AI Traces & Evals", hint: "Inspect AI agent call traces, token usage, latency, and release eval gates.", keywords: "traces evals gate ai telemetry latency" },
          ],
        },
      ],
    },
    {
      id: "agent-os",
      label: "Agent Command",
      guide: "screen-agent",
      tabs: [
        { id: "agent-os", label: "Multi-Agent OS", hint: "Monitor your Specialist, Orchestrator, and Comms agents, live briefs, and autonomous workflows.", keywords: "agent os command specialists orchestrator comms" },
        { id: "agent", label: "Always-On Runs & Digest", hint: "Control background watchers, scheduled looks, quiet hours, and morning brief digests.", keywords: "always on agent watchers schedule digest runs" },
      ],
    },
    {
      id: "agency-matrix",
      label: "Agency & CRM",
      guide: "agency-crm",
      tabs: [
        { id: "agency-matrix", label: "Brand Portfolio", hint: "Monitor 30-day ROAS, connector health, and pending moves across all client workspaces with 1-click switch.", keywords: "agency matrix portfolio multi brand switch clients" },
        {
          id: "crm-sales",
          label: "Sales & Pipeline",
          defaultChild: "crm-today",
          children: [
            { id: "crm-today", label: "Sales Today", hint: "See today's agency calls, overdue follow-ups, no-shows, and new inbound leads.", keywords: "crm sales today follow ups leads" },
            { id: "crm-pipeline", label: "Pipeline", hint: "Move prospects through deal stages, log notes, and forecast retainer pipeline.", keywords: "crm pipeline deals stages retainer" },
          ],
        },
        {
          id: "crm-coach",
          label: "Calls & Coaching",
          defaultChild: "crm-calls",
          children: [
            { id: "crm-calls", label: "Sales Calls", hint: "Review recorded sales calls, objection breakdowns, and AI call scorecards.", keywords: "crm calls recordings objections scorecard" },
            { id: "crm-reps", label: "Rep Coaching", hint: "Track rep close rates, rubric scores, and targeted coaching priorities.", keywords: "crm reps coaching close rate" },
            { id: "crm-learning", label: "Sales Learning", hint: "Capture winning scripts, objection handlers, and deal lessons across the sales team.", keywords: "crm learning objection scripts" },
          ],
        },
        {
          id: "crm-onboard",
          label: "Contracts & Onboarding",
          defaultChild: "crm-contracts",
          children: [
            { id: "crm-contracts", label: "Contracts", hint: "Track proposals, e-sign agreements, and signed retainers.", keywords: "crm contracts proposals esign agreements" },
            { id: "crm-onboarding", label: "Client Onboarding", hint: "Track new client handoff progress from signed deal to live Meta/Store access.", keywords: "crm onboarding handoff progress" },
            { id: "access", label: "Access Checklist", hint: "Share and verify the client asset access checklist (Meta BM, Shopify, GA4, Klaviyo).", keywords: "access checklist bm permissions client" },
          ],
        },
      ],
    },
    {
      id: "settings",
      label: "Settings",
      guide: "screen-settings",
      tabs: [
        { id: "settings", label: "Workspace Settings", hint: "Configure appearance, plain vs expert terms, number style, notification channels, and AI models.", keywords: "settings appearance theme terms notifications models channels" },
        { id: "setup", label: "Brand Intake & Setup", hint: "Review or update brand intake details, market profile, and workspace configuration.", keywords: "setup intake brand profile switch" },
      ],
    },
  ];

  /* ------------------------------------------------------------------ Build fast lookup indexes */
  const HUB_BY_ID = new Map();
  const ROUTE_MAP = new Map();   // any screenId -> { hub, primaryTab, leafTab }
  const CHILD_ONLY = new Set();  // screenIds hidden from left sidebar (rendered inside their Hub)
  const LEAF_LIST = [];          // for Ctrl+K palette indexing

  for (const hub of HUBS) {
    HUB_BY_ID.set(hub.id, hub);
    for (const tab of hub.tabs) {
      if (tab.children && tab.children.length) {
        for (const ch of tab.children) {
          ROUTE_MAP.set(ch.id, { hub, primaryTab: tab, leafTab: ch });
          if (ch.id !== hub.id) CHILD_ONLY.add(ch.id);
          LEAF_LIST.push({ hub, primaryTab: tab, leafTab: ch });
        }
      } else {
        ROUTE_MAP.set(tab.id, { hub, primaryTab: tab, leafTab: tab });
        if (tab.id !== hub.id) CHILD_ONLY.add(tab.id);
        LEAF_LIST.push({ hub, primaryTab: tab, leafTab: tab });
      }
    }
  }

  /* ------------------------------------------------------------------ On-demand CSS / JS loader (cached) */
  const loadedCss = new Set();
  const loadedJs = new Map();

  function loadCss(href) {
    if (!href || loadedCss.has(href)) return Promise.resolve();
    if (document.querySelector(`link[rel="stylesheet"][href="${href}"]`)) {
      loadedCss.add(href);
      return Promise.resolve();
    }
    loadedCss.add(href);
    return new Promise((resolve) => {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = href;
      link.onload = () => resolve();
      link.onerror = () => resolve();
      document.head.appendChild(link);
    });
  }

  function loadJs(src) {
    if (!src) return Promise.resolve();
    if (loadedJs.has(src)) return loadedJs.get(src);
    if (document.querySelector(`script[src="${src}"]`)) {
      const p = Promise.resolve();
      loadedJs.set(src, p);
      return p;
    }
    const p = new Promise((resolve, reject) => {
      const sc = document.createElement("script");
      sc.src = src;
      sc.async = false;
      sc.onload = () => resolve();
      sc.onerror = () => {
        loadedJs.delete(src);
        reject(new Error(`Could not load ${src}`));
      };
      document.head.appendChild(sc);
    });
    loadedJs.set(src, p);
    return p;
  }

  async function ensureScreenLoaded(screenId) {
    const spec = ASSETS[screenId];
    if (!spec) return;
    if (spec.css) loadCss(spec.css);
    if (spec.deps && spec.deps.length) {
      for (const dep of spec.deps) {
        if (dep.endsWith(".css")) await loadCss(dep);
        else await loadJs(dep);
      }
    }
    if (spec.js) await loadJs(spec.js);
  }

  function prefetchScreen(screenId) {
    const spec = ASSETS[screenId];
    if (!spec) return;
    ensureScreenLoaded(screenId).catch(() => {});
  }

  function findRealScreen(screenId) {
    const list = window.SCREENS || [];
    for (let i = list.length - 1; i >= 0; i--) {
      const sc = list[i];
      if (sc && sc.id === screenId && !sc._hubPlaceholder) return sc;
    }
    return null;
  }

  /* ------------------------------------------------------------------ Register lightweight sidebar entries for pure-restored Hubs */
  window.SCREENS = window.SCREENS || [];
  for (const hub of HUBS) {
    if (!hub.standalone) continue;
    window.SCREENS.push({
      id: hub.id,
      label: hub.label,
      icon: hub.icon,
      about: hub.about,
      keywords: hub.tabs.map((t) => `${t.label} ${t.keywords || ""}`).join(" "),
      _hubPlaceholder: true,
      render: async () => {},
    });
  }

  /* ------------------------------------------------------------------ Render a Hub with active tab */
  async function renderHub(page, ctx, resolved, { moneyOff } = {}) {
    const { h, empty } = window.UI;
    const { hub, primaryTab, leafTab } = resolved;

    const visibleTabs = hub.tabs.filter((t) => {
      if (t.children) return t.children.some((c) => !(moneyOff && moneyOff(c.id)));
      return !(moneyOff && moneyOff(t.id));
    });

    const isTabSelected = (t) => t.id === primaryTab.id;
    const tabTargetId = (t) => (t.children ? (t.children.find((c) => !(moneyOff && moneyOff(c.id)))?.id || t.defaultChild) : t.id);

    const tabBar = h("div", { class: "hub-tabs", role: "tablist", "aria-label": `${hub.label} sections` },
      visibleTabs.map((t) => {
        const target = tabTargetId(t);
        const btn = h("button", {
          type: "button",
          role: "tab",
          class: "hub-tab",
          "aria-selected": String(isTabSelected(t)),
          dataset: { hubTab: target },
          onpointerenter: () => prefetchScreen(target),
          onclick: () => {
            if (target !== leafTab.id) location.hash = "#" + target;
          },
        }, t.label, t.children ? h("span", { class: "hub-tab-count" }, String(t.children.filter((c) => !(moneyOff && moneyOff(c.id))).length)) : null);
        return btn;
      }));

    let subBar = null;
    if (primaryTab.children && primaryTab.children.length > 1) {
      const visibleChildren = primaryTab.children.filter((c) => !(moneyOff && moneyOff(c.id)));
      subBar = h("div", { class: "hub-subtabs", role: "group", "aria-label": `${primaryTab.label} views` },
        visibleChildren.map((ch) => h("button", {
          type: "button",
          class: "hub-subpill",
          "aria-pressed": String(ch.id === leafTab.id),
          dataset: { hubSub: ch.id },
          onpointerenter: () => prefetchScreen(ch.id),
          onclick: () => {
            if (ch.id !== leafTab.id) location.hash = "#" + ch.id;
          },
        }, ch.label)));
    }

    const hintRow = leafTab.hint
      ? h("div", { class: "hub-hint-row" },
          h("span", { class: "hub-hint-text" },
            h("span", { class: "hub-hint-badge" }, leafTab.label),
            h("span", null, leafTab.hint)),
          h("span", { class: "hub-hint-links" },
            h("a", { class: "hub-guide-link", href: "#guide/" + encodeURIComponent(hub.id) }, "How this works"),
            hub.guide ? h("a", { class: "hub-guide-link", href: "/guide#" + hub.guide, target: "_blank", rel: "noopener" }, "Glossary") : null))
      : null;

    const stage = h("div", { class: "hub-stage", "data-hub-leaf": leafTab.id });
    const shell = h("div", { class: "hub-shell" },
      h("div", { class: "hub-header" },
        h("div", { class: "hub-top-row" }, tabBar),
        subBar,
        hintRow),
      stage);
    page.replaceChildren(shell);

    if (moneyOff && moneyOff(leafTab.id)) {
      empty(stage, { title: "Hidden by the owner", hint: "Costs and profit are private on this console.", icon: "empty" });
      return;
    }

    if (ASSETS[leafTab.id] && !findRealScreen(leafTab.id)) {
      stage.replaceChildren(h("div", { class: "hub-loading" }, h("span", { class: "hub-spin", "aria-hidden": "true" }), `Loading ${leafTab.label}...`));
      await ensureScreenLoaded(leafTab.id);
    }

    const sc = findRealScreen(leafTab.id);
    if (!sc || typeof sc.render !== "function") {
      empty(stage, { title: `${leafTab.label} could not load`, hint: "Reload the page to try again.", icon: "error" });
      return;
    }

    stage.replaceChildren();
    await sc.render(stage, ctx);
  }

  /* ------------------------------------------------------------------ Public API consumed by lib.js */
  window.AIB_HUBS = {
    HUBS,
    ASSETS,
    resolve(rawId) {
      const id = String(rawId || "").trim();
      return ROUTE_MAP.get(id) || null;
    },
    isChildOnly(screenId) {
      return CHILD_ONLY.has(screenId);
    },
    labelOf(hubId) {
      const hub = HUB_BY_ID.get(hubId);
      return hub ? hub.label : null;
    },
    usesDates(resolved) {
      if (!resolved) return false;
      if (resolved.leafTab && resolved.leafTab.dates !== undefined) return !!resolved.leafTab.dates;
      const sc = findRealScreen(resolved.leafTab.id);
      return !!(sc && sc.dates);
    },
    paletteItems({ moneyOff } = {}) {
      const out = [];
      for (const { hub, primaryTab, leafTab } of LEAF_LIST) {
        if (moneyOff && moneyOff(leafTab.id)) continue;
        // Skip the Hub's default root leaf because sorted() already adds the Hub itself
        if (leafTab.id === hub.id) continue;
        const pathLbl = primaryTab.children
          ? `${hub.label} > ${primaryTab.label} > ${leafTab.label}`
          : `${hub.label} > ${leafTab.label}`;
        out.push({
          g: hub.label,
          t: pathLbl,
          k: `${hub.label} ${primaryTab.label} ${leafTab.label} ${leafTab.keywords || ""} ${leafTab.hint || ""}`,
          run: () => { location.hash = "#" + leafTab.id; },
        });
      }
      return out;
    },
    prefetch(screenId) {
      prefetchScreen(screenId);
    },
    renderHub,
  };
})();
