/* Unified Workspace Hub Engine (PRD-18, navigation pass PRD-21 section 7 / T11):
   One way to do each job: every screen lives in exactly one place (hub) and tab, mutually exclusive and collectively
   exhaustive. Screens load their CSS/JS on demand. Every old #hash still opens something (LEGACY below), the module
   switches (GET /api/desk/modules, PRD-21 section 6) hide places and tabs a brand or person has off, Ctrl+K searches
   the whole catalog, and the owner's money privacy hides cost screens.

   Places and tabs (PRD-21 section 7):
     Board            Board, Agents, Always-on, Approval channels
     Meta Ads         Overview, Ads Manager, Ad Analytics, Launch & Playbooks, Budget & Pacing, Signals & CAPI, Account History
     Google Ads       Overview, Keywords & Negatives, Feed & Bidding Audit, Ad Copy
     Creative Studio  Static, Video, Influencers & UGC
     SEO & AEO, Landing Pages & CRO, Retention, Experiments    as before
     Profit & Costs   Campaign Profit, Founder P&L, Unit Costs, Input Costs, Shipping & RTO, Stock & Reorder
     Brand Brain      Brand files, Coherence, Memory & Lessons, Evals
     Agency           Brand Portfolio, CRM
     Settings         Workspace, Brand setup, People & permissions, Modules, System & Connections, Sources,
                      Data, Rules, Log & Traces
   Explanations live in each tab's hover hint and the guide, never as badges in the navigation. */
(() => {
  "use strict";

  /* ------------------------------------------------------------------ Lazy asset manifest for screens not in index.html */
  const CRM_DEPS = ["screens/crm.css", "screens/crm_common.js", "screens/crm_call.js"];
  const ASSETS = {
    // Board
    board: { js: "screens/board.js", css: "screens/board.css" },
    agent: { js: "screens/agent.js", css: "screens/agent.css" },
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
    // SEO & AEO
    "seo-research": { js: "screens/seo_research.js", css: "screens/seo_research.css" },
    "seo-aeo-board": { js: "screens/aeo_board.js", css: "screens/aeo_board.css" },
    "weekly-moves": { js: "screens/weekly_moves.js", css: "screens/weekly_moves.css" },
    bottleneck: { js: "screens/bottleneck.js", css: "screens/bottleneck.css" },
    "seo-geo": { js: "screens/seo_geo.js", css: "screens/seo_geo.css" },
    "seo-launch": { js: "screens/seo_launch.js", css: "screens/seo_launch.css" },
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
    // Profit & Costs
    founder: { js: "screens/founder.js", css: "screens/founder.css" },
    inputs: { js: "screens/inputs.js", css: "screens/inputs.css" },
    shipping: { js: "screens/shipping.js", css: "screens/shipping.css" },
    stock: { js: "screens/stock.js", css: "screens/stock.css" },
    "founder-stock": { js: "screens/founder_stock.js", css: "screens/founder_stock.css" },
    // Brand Brain
    coherence: { js: "screens/coherence.js", css: "screens/coherence.css" },
    memory: { js: "screens/memory.js", css: "screens/memory.css" },
    lessons: { js: "screens/lessons.js", css: "screens/lessons.css" },
    learn: { js: "screens/learn.js", css: "screens/learn.css" },
    // Experiments
    "experiment-log": { js: "screens/experiment_log.js", css: "screens/experiment_log.css" },
    experiments: { js: "screens/experiments.js", css: "screens/experiments.css" },
    lift: { js: "screens/lift.js", css: "screens/lift.css" },
    // Settings
    setup: { js: "screens/setup.js", css: "screens/setup.css" },
    connections: { js: "screens/connections.js", css: "screens/connections.css" },
    sources: { js: "screens/sources.js", css: "screens/sources.css" },
    data: { js: "screens/data.js", css: "screens/data.css" },
    rules: { js: "screens/rules.js", css: "screens/rules.css" },
    log: { js: "screens/log.js", css: "screens/log.css" },
    traces: { js: "screens/traces.js", css: "screens/traces.css" },
    // Agency & CRM
    "crm-today": { js: "screens/crm_today.js", deps: CRM_DEPS },
    "crm-pipeline": { js: "screens/crm_pipeline.js", deps: CRM_DEPS },
    "crm-calls": { js: "screens/crm_calls.js", deps: CRM_DEPS },
    "crm-reps": { js: "screens/crm_reps.js", deps: CRM_DEPS },
    "crm-learning": { js: "screens/crm_learning.js", deps: CRM_DEPS },
    "crm-contracts": { js: "screens/crm_contracts.js", deps: CRM_DEPS },
    "crm-onboarding": { js: "screens/crm_onboarding.js", deps: CRM_DEPS },
    access: { js: "screens/access.js", deps: CRM_DEPS },
    // Skills library
    library: { js: "screens/library.js", css: "screens/library.css" },
    "library-mine": { js: "screens/library.js", css: "screens/library.css" },
  };

  /* Screens whose first paint reads a lot (the Simulator's vector map is ~860 KB): never warmed on hover, only opened
     on click. */
  const NO_PREFETCH = new Set(["simulator", "oracle", "agent-os", "agency-matrix", "brand-structure", "founder-stock", "coherence", "seo-audit", "seo-aeo-board", "seo-launch", "seo-research", "weekly-moves", "bottleneck"]);

  /* ------------------------------------------------------------------ Places (hubs) and their tabs */
  /* Tonsky icon discipline: one unique silhouette per hub (no repeated magnifying glass or 2x2 grid). */
  const ICO_SEO = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M3.8 12h16.4M12 3.5a12 12 0 0 1 0 17M12 3.5a12 12 0 0 0 0 17"/></svg>';
  const ICO_LP = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 9v11"/></svg>';
  const ICO_EXP = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3h6M10 3v5.5L5.2 17a2 2 0 0 0 1.7 3h10.2a2 2 0 0 0 1.7-3L14 8.5V3"/><path d="M8 14h8"/></svg>';
  const ICO_BOARD = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="9.5" y="4" width="5" height="11" rx="1.5"/><rect x="16" y="4" width="5" height="7" rx="1.5"/></svg>';
  const ICO_LAUNCH = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 19c1.5-4 4-7 9-9l4-4 1 1-4 4c-2 5-5 7.5-9 9z"/><path d="M14 10l-4-4M7 14l-2-2M10 17l2 2"/></svg>';

  const ICO_NECK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h16l-6 7v6l-4 3v-9z"/></svg>';

  const ICO_LIB = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4v16M9.5 4v16"/><path d="M14 4.6l4.6 15"/><path d="M3 20h18"/></svg>';

  const HUBS = [
    {
      id: "board",
      label: "Board",
      icon: ICO_BOARD,
      standalone: true,
      about: "Every proposal from every desk is a card here. Agents move cards; you say yes or no. Nothing reaches an ad account, store or inbox without your yes.",
      guide: "screen-board",
      // the sidebar count: cards waiting for a yes (GET /api/desk/board is read only: no pull, no agent run)
      badge: async (ctx) => {
        const d = await ((ctx && ctx.api) || window.UI.api)("/api/desk/board");
        return (d && d.counts && d.counts.proposed) || 0;
      },
      tabs: [
        { id: "board", label: "Board", fallback: "actions", hint: "Every proposal as a card. Approve or reject.", keywords: "board kanban cards proposals approve reject queue actions inbox waiting" },
        { id: "agent-os", label: "Agents", hint: "Which agent does what, and when.", keywords: "agents roster models schedules specialists orchestrator comms" },
        { id: "agent", label: "Always-on", hint: "The always-on agent and its schedule.", keywords: "always on agent watchers schedule digest runs timers" },
        { id: "approvals", label: "Approval channels", hint: "How cards reach you for a yes.", keywords: "approvals email slack whatsapp outbox digest channels reply" },
      ],
    },
    {
      id: "bottleneck",
      label: "Bottleneck",
      icon: ICO_NECK,
      standalone: true,
      about: "Why net sales moved, traced down a tree of formulas to the one lever that changed, with three likely causes each checked, the fix and the time it needs.",
      guide: "bottleneck",
      tabs: [
        { id: "bottleneck", label: "Bottleneck analysis", hint: "Why net sales moved, and the one lever to fix.", keywords: "bottleneck analysis revenue down why diagnose tree net sales sessions conversion rate order value aov new returning seasonal structural hypotheses fix root cause" },
      ],
    },
    {
      id: "today",
      label: "Meta Ads",
      guide: "overview",
      tabs: [
        { id: "today", label: "Overview", dates: true, hint: "Today's Meta return, profit and live campaigns.", keywords: "meta overview today live campaigns roas poas setup check" },
        {
          id: "ad-analytics",
          label: "Account Insights",
          defaultChild: "analysis",
          children: [
            { id: "analysis", label: "Breakdowns", dates: true, hint: "What's working across placements, age & gender, audiences, CBO/ABO structure, and creatives.", keywords: "analysis insights breakdown placements age gender demographics regions funnel cbo abo structure" },
            { id: "ads", label: "Creatives", dates: true, hint: "Every ad with its hook, hold and return.", keywords: "ad analytics creatives gallery thumbnails hook hold combine library" },
          ],
        },
        { id: "weekly-moves", label: "This week's moves", hint: "This week's budget, ad and test moves.", keywords: "weekly moves budget profit poas reallocate fatigue refresh date creative tired briefs winning hooks elements purchase check signal duplicate events holdout lift test plan" },
        {
          id: "manager-group",
          label: "Ads Manager",
          defaultChild: "manager",
          children: [
            { id: "manager", label: "Campaigns", dates: true, hint: "Campaigns, ad sets and ads, judged on profit.", keywords: "ads manager campaigns adsets table filter" },
            { id: "brand-structure", label: "Funnel Spend", hint: "Spend and profit split by funnel stage, campaign, and ad.", keywords: "structure hierarchy funnel spend split tof mof bof campaign adset creative format tree" },
          ],
        },
        {
          id: "budget-group",
          label: "Budget & Pacing",
          defaultChild: "pacing",
          children: [
            { id: "pacing", label: "Pacing", hint: "Monthly spend pace against target.", keywords: "pacing monthly spend target run rate" },
            { id: "budget", label: "Budget Curves", hint: "Where more spend still pays, per campaign.", keywords: "budget curves diminishing returns marginal allocation step test" },
            { id: "goals", label: "Goals & Floors", hint: "The targets every proposal respects.", keywords: "goals floors target roas cpa strategy mode" },
          ],
        },
        {
          id: "signals-group",
          label: "Signals & CAPI",
          defaultChild: "signals",
          children: [
            { id: "signals", label: "Signals & Tracking", hint: "Pixel, Conversions API and catalog health.", keywords: "signals compliance emq pixel quality tracking" },
            { id: "capi", label: "Profit CAPI", hint: "Send profit to Meta as the purchase value.", keywords: "capi profit to meta conversions api server side" },
            { id: "valuerules", label: "Value Rules", hint: "Bid more on profitable people, less on others.", keywords: "value rules bid adjustments segments" },
          ],
        },
        { id: "history", label: "Account History", hint: "The account's whole history as a report.", keywords: "account history pdf report audit lifetime" },
      ],
    },
    {
      id: "launch",
      label: "Launch Studio",
      icon: ICO_LAUNCH,
      standalone: true,
      about: "Build and launch Meta campaigns (paused draft or live), plan next tests, and run your playbooks.",
      guide: "launch",
      tabs: [
        { id: "launch", label: "Build", hint: "Build paused or live Meta campaigns safely.", keywords: "launch studio create campaign paused live publish draft meta" },
        { id: "plan", label: "Plan Next", hint: "Next tests to run, with briefs.", keywords: "plan next creative brief client brief" },
        { id: "playbooks", label: "Playbooks", hint: "Reusable Meta playbooks.", keywords: "playbooks rules templates scaling testing" },
      ],
    },
    {
      id: "google-overview",
      label: "Google Ads",
      guide: "google-ads",
      tabs: [
        { id: "google-overview", label: "Overview", dates: true, hint: "Search, PMax, Shopping and Demand Gen.", keywords: "google ads overview pmax shopping search ga4 connect" },
        { id: "google-keywords", label: "Keywords & Negatives", hint: "Search terms, negatives and blueprints.", keywords: "google keywords search terms negatives blueprint" },
        { id: "google-audit", label: "Feed & Bidding Audit", hint: "Merchant Center and bidding checks.", keywords: "google audit feed merchant center titles bidding" },
        { id: "creative-google", label: "Ad Copy", hint: "Google ad text, ready to export.", keywords: "google ad copy rsa headlines pmax text" },
      ],
    },
    {
      id: "creative-static",
      label: "Creative Studio",
      guide: "creative-studio",
      tabs: [
        { id: "creative-static", label: "Static Ads", hint: "Static ads, iterations and product images.", keywords: "static ads studio sprint recreate winner pdp photoshoot" },
        { id: "creative-video", label: "Video Ads", hint: "Hooks, scripts and video ads.", keywords: "video ads ugc hooks script storyboard avatar clip render" },
        { id: "creative-influencers", label: "Influencers & UGC", hint: "Creators, their results and deals.", keywords: "influencers creators ugc outreach deals contracts" },
              ],
    },
    {
      id: "seo-geo",
      label: "SEO & AEO",
      icon: ICO_SEO,
      standalone: true,
      about: "Grow organic Google and AI-answer visibility: track whether AI answers name you, run technical audits and llms.txt checks, and publish brand-grounded SEO content.",
      guide: "seo-aeo-geo",
      tabs: [
        { id: "seo-geo", label: "AEO / GEO (AI Search)", hint: "Are you named when buyers ask AI?", keywords: "seo aeo geo ai search citations frontshelf outreach" },
        { id: "seo-research", label: "Keywords & Competitors", hint: "D2C commercial keywords, competitor collections, rank tracking and paid vs organic overlap.", keywords: "seo keywords competitors dataforseo open-seo rank tracker cannibalization collections pdp" },
        { id: "seo-aeo-board", label: "AEO Query Board", hint: "Money questions asked on ChatGPT, Gemini and Claude.", keywords: "aeo query board valuable questions funnel stages local city chatgpt gemini claude side by side sources sites outreach" },
        { id: "seo-audit", label: "Technical Audit", hint: "Can AI bots and Google read your store?", keywords: "seo technical audit crawl schema meta tags llms.txt" },
        { id: "seo-launch", label: "SEO Launch & Watch", hint: "Store search setup, checks and Search Console.", keywords: "seo launch canonical sitemap schema search console bing indexnow ga4 brand regex striking distance pages community reddit" },
        { id: "seo-content", label: "Content Studio", hint: "SEO blogs and collection copy.", keywords: "seo content studio blog articles collection copy" },
      ],
    },
    {
      id: "lp-builder",
      label: "Landing Pages & CRO",
      icon: ICO_LP,
      standalone: true,
      about: "Turn ad clicks into orders: build or clone D2C landing pages, run CRO and heatmap audits, and fix Core Web Vitals.",
      guide: "landing-pages-cro",
      tabs: [
        { id: "lp-builder", label: "Page Builder & Cloner", hint: "Build and export store pages.", keywords: "landing page builder cloner shopify funnel os 2.0 sections" },
        { id: "lp-cro", label: "CRO & Heatmaps", hint: "Where the page loses buyers.", keywords: "cro conversion rate optimization heatmaps audit funnel" },
        { id: "lp-speed", label: "Site Speed", hint: "Page speed and safe fixes.", keywords: "site speed core web vitals lcp cls performance rollback" },
      ],
    },
    {
      id: "ret-overview",
      label: "Retention",
      guide: "retention-desk",
      tabs: [
        { id: "ret-overview", label: "Overview & Calendar", hint: "Retention connections, gaps and calendar.", keywords: "retention overview klaviyo calendar flows audit" },
        { id: "ret-email", label: "Email Studio", hint: "Brand emails with preview and checks.", keywords: "email studio design html klaviyo newsletter" },
        { id: "ret-flows", label: "Automated Flows", hint: "Welcome, cart, winback and other flows.", keywords: "retention flows welcome abandoned cart post purchase winback" },
        { id: "ret-messages", label: "SMS, WhatsApp & Push", hint: "SMS, WhatsApp and push messages.", keywords: "sms whatsapp push messages compliance lint" },
      ],
    },
    {
      id: "profit",
      label: "Profit & Costs",
      guide: "screen-profit",
      tabs: [
        { id: "profit", label: "Campaign Profit", dates: true, hint: "Profit per campaign after every cost.", keywords: "profit poas contribution margin waterfall campaign" },
        { id: "founder", label: "Founder P&L", dates: true, hint: "The store's P&L, cash and GST.", keywords: "founder pnl balance sheet cash flow gst tax statements" },
        { id: "costs", label: "Unit Costs", dates: true, hint: "Product costs, fees and margins.", keywords: "costs cogs sku margin unit economics" },
        { id: "inputs", label: "Input Costs", hint: "Raw material prices and their effect on margin.", keywords: "input costs raw materials gold commodity hedges" },
        { id: "shipping", label: "Shipping & RTO", hint: "Courier costs and COD return losses.", keywords: "shipping rto courier cod prepaid delivery" },
        {
          id: "stock-group",
          label: "Stock & Reorder",
          defaultChild: "stock",
          children: [
            { id: "stock", label: "Catalog Stock", hint: "Sold-out products still getting ad spend.", keywords: "catalog stock out of stock sold out hide ads" },
            { id: "founder-stock", label: "Reorder Planner", hint: "Days of cover and what to reorder.", keywords: "reorder planner inventory stockout days cover po" },
          ],
        },
      ],
    },
    {
      id: "brandbrain",
      label: "Brand Brain",
      guide: "screen-memory",
      tabs: [
        { id: "brandbrain", label: "Brand files", hint: "The brand's facts, buyers and assets.", keywords: "brand brain files avatars positioning assets rag" },
        { id: "coherence", label: "Coherence", hint: "Do ads match their page, price and offer?", keywords: "coherence scorecard mismatch ad page match" },
        {
          id: "brain-mem",
          label: "Memory & Lessons",
          defaultChild: "memory",
          children: [
            { id: "memory", label: "Brand Memory", hint: "What the agents remember about the brand.", keywords: "memory facts confirm brand rules" },
            { id: "lessons", label: "Performance Lessons", hint: "What past campaigns taught.", keywords: "lessons insights history patterns" },
          ],
        },
        { id: "learn", label: "Evals", hint: "Evals, prompt drafts and versions.", keywords: "learning golden evals prompt versions" },
      ],
    },
    {
      id: "experiment-log",
      label: "Experiments & Lift",
      icon: ICO_EXP,
      standalone: true,
      about: "Disciplined testing: log every hypothesis across ads, landing pages and retention, manage Meta A/B tests, and measure true incremental lift.",
      guide: "experiments",
      tabs: [
        { id: "experiment-log", label: "Experiment Log", hint: "Every test and its verdict.", keywords: "experiment log hypothesis verdict iteration testing" },
        { id: "experiments", label: "Ad Tests", hint: "Meta split tests.", keywords: "ad tests ab split test meta experiments" },
        { id: "lift", label: "Incrementality & Lift", hint: "Check Meta's claims against real sales.", keywords: "lift incrementality geo holdout calibration factor" },
      ],
    },
    {
      id: "agency-matrix",
      label: "Agency",
      guide: "agency-crm",
      tabs: [
        { id: "agency-matrix", label: "Brand Portfolio", hint: "Every brand side by side.", keywords: "agency matrix portfolio multi brand switch clients" },
        {
          id: "crm",
          label: "CRM",
          defaultChild: "crm-today",
          children: [
            { id: "crm-today", label: "Sales Today", hint: "Today's calls and follow-ups.", keywords: "crm sales today follow ups leads" },
            { id: "crm-pipeline", label: "Pipeline", hint: "Prospects, deal stages and forecast.", keywords: "crm pipeline deals stages retainer" },
            { id: "crm-calls", label: "Sales Calls", hint: "Recorded sales calls, objections and call scorecards.", keywords: "crm calls recordings objections scorecard" },
            { id: "crm-reps", label: "Rep Coaching", hint: "Rep close rates, rubric scores and coaching priorities.", keywords: "crm reps coaching close rate" },
            { id: "crm-learning", label: "Sales Learning", hint: "Winning scripts, objection handlers and deal lessons.", keywords: "crm learning objection scripts" },
            { id: "crm-contracts", label: "Contracts", hint: "Proposals, e-sign agreements and signed retainers.", keywords: "crm contracts proposals esign agreements" },
            { id: "crm-onboarding", label: "Client Onboarding", hint: "New client handoff to live access.", keywords: "crm onboarding handoff progress" },
            { id: "access", label: "Access Checklist", hint: "The client access checklist.", keywords: "access checklist bm permissions client" },
          ],
        },
      ],
    },
    {
      id: "library",
      label: "Skills library",
      icon: ICO_LIB,
      standalone: true,
      about: "Skills, prompts, agents and workflows for an online store. Pick one, see what it makes, and install it in Claude on this computer.",
      guide: "skills-library",
      tabs: [
        { id: "library", label: "Library", hint: "Pick a job. See what it makes. Install it.", keywords: "skills library prompts agents workflows install download creative image ads video editing photo shoot landing page pdp brand brain email cro seo google meta" },
        { id: "library-mine", label: "My skills", hint: "What you installed, and your own folders.", keywords: "my skills installed own folder add claude" },
      ],
    },
    {
      id: "settings",
      label: "Settings",
      guide: "screen-settings",
      tabs: [
        { id: "settings", label: "Workspace", hint: "Look, words, numbers and AI models.", keywords: "settings appearance theme terms notifications models channels" },
        { id: "connections", label: "Connections", hint: "Connect your ads, store, search and messages.", keywords: "connections keys tokens set up connect meta shopify google klaviyo whatsapp gemini env" },
        {
          id: "brand-setup",
          label: "Brand setup",
          defaultChild: "setup",
          children: [
            { id: "setup", label: "Brand details", hint: "How far this brand is from ready.", keywords: "setup intake brand profile interview checklist" },
            { id: "onboarding", label: "Add a brand", hint: "Add a brand, its connections and costs.", keywords: "add new brand wizard onboard create workspace" },
          ],
        },
        { id: "people", label: "People & access", hint: "Who can open the console, their role, and website embed links.", keywords: "people access roles links team permissions modules embed iframe" },
        { id: "modules", label: "Modules", screen: "settings", focus: "modules", hint: "Turn modules on or off.", keywords: "modules switch on off brand features" },
        {
          id: "gov-group",
          label: "Advanced & Data",
          defaultChild: "data",
          children: [
            { id: "data", label: "Warehouse Data", hint: "Browse warehouse tables.", keywords: "data warehouse duckdb tables csv browser" },
            { id: "sources", label: "CSV & Sources", hint: "Store data sources and CSV drops.", keywords: "sources upload csv shopify metabase shiprocket connectors" },
            { id: "control-center", label: "System & Keys", hint: "Advanced keys, servers and health.", keywords: "control plane env keys mcp cloud sync health guardrails connections" },
            { id: "rules", label: "Safety Rules", hint: "Money guardrails, pause rules and budget caps.", keywords: "rules guardrails pause caps limits" },
            { id: "log", label: "Activity Log", hint: "Every change, in one ledger.", keywords: "log ledger audit trail history" },
            { id: "traces", label: "AI Traces", hint: "AI calls, cost and speed.", keywords: "traces evals gate ai telemetry latency" },
          ],
        },
      ],
    },
  ];

  /* Old #hashes that are no longer a tab of their own. Each opens the place that does that job now. Group (pill bar)
     ids open their first view. Everything else that was ever valid is still a tab id (see core/test/test_nav_map.py). */
  const LEGACY = {
    actions: "board",              // Action Queue folded into the Board (Town links use #actions)
    "agent-command": "agent-os",
    "meta-deep": "analysis",       // old "Deep Dive & Signals" group
    "launch-group": "launch",      // promoted to top-level Launch Studio hub
    "crm-sales": "crm-today",
    "crm-coach": "crm-calls",
    "crm-onboard": "crm-contracts",
    "control-plane": "control-center",
    "ad-library": "ads",
    "brand-intake": "setup",
    "add-brand": "onboarding",
    wizard: "onboarding",
  };

  /* Tabs that belong to one kind of brand. The same rule as the screen's own when(), known BEFORE its code loads, so a
     tab is hidden from the start instead of vanishing after its first visit (10 Dec: CRM tabs and Founder P&L went one
     by one as you clicked them). Keep in step with the when() in each screen file. */
  const AGENCY_ONLY = (s) => !!(s && s.brand && s.brand.install === "agency");
  const FOUNDER_ONLY = (s) => !!(s && s.brand && s.brand.founder_mode);
  const TAB_WHEN = {
    founder: FOUNDER_ONLY, "founder-stock": FOUNDER_ONLY,
    "crm-today": AGENCY_ONLY, "crm-pipeline": AGENCY_ONLY, "crm-calls": AGENCY_ONLY, "crm-reps": AGENCY_ONLY,
    "crm-learning": AGENCY_ONLY, "crm-contracts": AGENCY_ONLY, "crm-onboarding": AGENCY_ONLY,
  };

  /* ------------------------------------------------------------------ Build fast lookup indexes */
  const HUB_BY_ID = new Map();
  const ROUTE_MAP = new Map();   // any screenId -> { hub, primaryTab, leafTab }
  const CHILD_ONLY = new Set();  // screenIds hidden from left sidebar (rendered inside their Hub)
  const LEAF_LIST = [];          // for Ctrl+K palette indexing
  const ALIAS = new Map(Object.entries(LEGACY));

  for (const hub of HUBS) {
    HUB_BY_ID.set(hub.id, hub);
    for (const tab of hub.tabs) {
      if (tab.children && tab.children.length) {
        if (!ALIAS.has(tab.id)) ALIAS.set(tab.id, tab.defaultChild || tab.children[0].id);   // a group id opens its first view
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
  for (const k of ALIAS.keys()) CHILD_ONLY.add(k);   // an old id never shows in the sidebar on its own (e.g. actions.js)

  /** the id a hash should open now: old ids follow LEGACY (one hop, then the group default) */
  function canonical(rawId) {
    let id = String(rawId || "").trim();
    for (let i = 0; i < 3 && ALIAS.has(id) && !ROUTE_MAP.has(id); i++) id = ALIAS.get(id);
    return id;
  }

  /* ------------------------------------------------------------------ Module switches (PRD-21 section 6)
     GET /api/desk/modules -> {catalog:[{id,label,hub}], brand_enabled:{id:bool}, allowed:[ids]}. A module is one leaf
     tab (core/console/modules_routes.py reads the catalog from HUBS above). A catalog id that is not in `allowed` is
     hidden; a place whose every tab is hidden leaves the sidebar. Settings never goes (the way back to the switches).
     No answer (missing endpoint, error) = everything shows. */
  let BLOCKED = new Set();
  function setModules(m) {
    BLOCKED = new Set();
    if (!m || !Array.isArray(m.catalog) || !Array.isArray(m.allowed)) return;
    const allowed = new Set(m.allowed.map(String));
    for (const x of m.catalog) if (x && x.id != null && !allowed.has(String(x.id))) BLOCKED.add(String(x.id));
    BLOCKED.delete("settings");
  }
  /** a leaf tab (or a screen outside the hubs) this person or brand cannot open */
  function isBlocked(rawId) {
    return BLOCKED.size > 0 && BLOCKED.has(canonical(rawId));
  }
  /** a place every one of whose tabs is off */
  function hubBlocked(hubId) {
    if (!BLOCKED.size) return false;
    const hub = HUB_BY_ID.get(hubId);
    if (!hub) return BLOCKED.has(hubId);
    if (hub.id === "settings") return false;
    return hub.tabs.every((t) => (t.children ? t.children.every((c) => BLOCKED.has(c.id)) : BLOCKED.has(t.id)));
  }
  /** the first tab of id's place that is still open (a link to an off tab lands next door), or null */
  function firstOpen(rawId, extraOff) {
    const r = ROUTE_MAP.get(canonical(rawId));
    if (!r) return null;
    const off = (id) => BLOCKED.has(id) || !!(extraOff && extraOff(id));
    for (const t of r.hub.tabs) {
      for (const leaf of (t.children || [t])) if (!off(leaf.id)) return leaf.id;
    }
    return null;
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

  /** hover warms only a screen's own code (never its data), and never for heavy screens */
  function prefetchScreen(screenId) {
    const id = canonical(screenId);
    if (NO_PREFETCH.has(id)) return;
    const r = ROUTE_MAP.get(id);
    const target = r && r.leafTab.screen ? r.leafTab.screen : id;
    if (NO_PREFETCH.has(target) || !ASSETS[target]) return;
    ensureScreenLoaded(target).catch(() => {});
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
      badge: hub.badge,
    });
  }

  /* Learn more (PRD 25): each tab opens the guide at its own section (core/console/guide.md anchors); a tab with no
     section of its own opens its place's section. */
  const GUIDE_AT = {
    analysis: "analysis", connections: "connections", experiments: "experiments", launch: "launch", playbooks: "playbooks",
    valuerules: "valuerules", "weekly-moves": "weekly-moves", bottleneck: "bottleneck", today: "overview", manager: "screen-ads-manager", plan: "plan-next",
    learn: "screen-learning", coherence: "coherence-loop", "brand-structure": "structure", onboarding: "add-brand",
    "founder-stock": "screen-stock", mix: "screen-mix", simulator: "screen-simulator",
  };
  for (const id of ["ads", "agent", "approvals", "board", "budget", "capi", "costs", "data", "goals", "inputs", "lessons", "lift", "log", "memory",
    "pacing", "people", "profit", "rules", "settings", "setup", "shipping", "signals", "sources", "stock", "traces"]) GUIDE_AT[id] = "screen-" + id;
  const guideAt = (tab, hub) => tab.guide || GUIDE_AT[tab.id] || hub.guide || "top";

  /* ------------------------------------------------------------------ Render a Hub with active tab
     off(id): true for a tab this person or brand cannot open (money hidden, module off, screen's own when()). */
  /** The sidebar tree: under the current place, its tabs; under the current tab, its views. Links, so back works. */
  function clearTree() { for (const n of document.querySelectorAll("#rail .rail-tree")) n.remove(); }
  function drawTree(hub, tabs, primaryTab, leafTab, hidden, targetOf) {
    clearTree();
    const anchor = document.querySelector(`#rail a[data-id="${CSS.escape(hub.id)}"]`);
    if (!anchor || tabs.length < 2) return;
    const { h } = window.UI;
    const link = (id, label, cur, cls) => h("a", { href: "#" + id, class: cls, "aria-current": cur ? "page" : null,
      onpointerenter: () => prefetchScreen(id) }, h("span", { class: "lbl" }, label));
    const kids = [];
    for (const t of tabs) {
      const on = t.id === primaryTab.id;
      kids.push(link(targetOf(t), t.label, on && !(t.children && t.children.filter((c) => !hidden(c.id)).length > 1), ["rail-leaf", on && "open"]));
      const ch = t.children ? t.children.filter((c) => !hidden(c.id)) : [];
      if (on && ch.length > 1) kids.push(h("div", { class: "rail-tree-sub" }, ch.map((c) => link(c.id, c.label, c.id === leafTab.id, "rail-leaf sub"))));
    }
    anchor.after(h("div", { class: "rail-tree", role: "group", "aria-label": `${hub.label} tabs` }, kids));
  }

  async function renderHub(page, ctx, resolved, { moneyOff, off } = {}) {
    const { h, empty } = window.UI;
    const { hub, primaryTab, leafTab } = resolved;
    const hidden = (id) => !!((moneyOff && moneyOff(id)) || (off && off(id)) || isBlocked(id));

    const visibleTabs = hub.tabs.filter((t) => {
      if (t.children) return t.children.some((c) => !hidden(c.id));
      return !hidden(t.id);
    });

    const isTabSelected = (t) => t.id === primaryTab.id;
    const tabTargetId = (t) => (t.children ? (t.children.find((c) => !hidden(c.id))?.id || t.defaultChild) : t.id);

    // PRD 26: no tab rows on the page. The place opens into its tabs in the sidebar (a tree), and the title is the path:
    // "Meta Ads / Ad Analytics ▾ / Explore ▾". Every level is a link back up; the ▾ levels switch to a sibling.
    const go = (id) => { if (id && id !== leafTab.id) location.hash = "#" + id; };
    const visibleChildren = primaryTab.children ? primaryTab.children.filter((c) => !hidden(c.id)) : [];
    const switcher = (label, items, cur) => (items.length > 1
      ? h("select", { class: "crumb-sel", "aria-label": label, onchange: (e) => go(e.target.value) },
          items.map((it) => h("option", { value: it.id, selected: it.id === cur || null }, it.label)))
      : h("span", { class: "crumb-cur" }, items[0] ? items[0].label : ""));
    const titleEl = document.getElementById("screen-title");
    if (titleEl && hub.id !== "brand-overview") {
      const sep = () => h("span", { class: "crumb-sep", "aria-hidden": "true" }, "›");
      const parts = [h("a", { class: "crumb-home", href: "#" + hub.id, title: `${hub.label}: first tab` }, hub.label)];
      if (visibleTabs.length > 1) parts.push(sep(), switcher(`${hub.label} tab`, visibleTabs.map((t) => ({ id: tabTargetId(t), label: t.label })), tabTargetId(primaryTab)));
      if (visibleChildren.length > 1) parts.push(sep(), switcher(`${primaryTab.label} view`, visibleChildren, leafTab.id));
      titleEl.replaceChildren(...parts);
      titleEl.classList.add("crumb-path");
    }
    drawTree(hub, visibleTabs, primaryTab, leafTab, hidden, tabTargetId);

    // the tab's one-line hint lives in the (i) beside the path, not as a line of text on the page (PRD 26)
    const sinfo = document.getElementById("screen-info");
    // the hint and its guide section live in the (i), not on the screen (PRD 26)
    if (sinfo && leafTab.hint && window.UI.info) sinfo.replaceChildren(window.UI.info(leafTab.hint, { label: `About ${leafTab.label}`,
      render: () => [h("div", { class: "t-p" }, leafTab.hint),
        h("a", { class: "hub-guide-link", href: "/guide#" + guideAt(leafTab, hub), target: "aib-guide" }, "Learn more")] }));
    const hintRow = null;

    const stage = h("div", { class: "hub-stage", "data-hub-leaf": leafTab.id });
    const shell = h("div", { class: "hub-shell" },
      hintRow ? h("div", { class: "hub-header" }, hintRow) : null,
      stage);
    page.replaceChildren(shell);

    if (moneyOff && moneyOff(leafTab.id)) {
      empty(stage, { title: "Hidden by the owner", hint: "Costs and profit are private on this console.", icon: "empty" });
      return;
    }
    if (isBlocked(leafTab.id)) {
      empty(stage, { title: "This module is off", hint: "The owner can turn it on in Settings > Modules.", icon: "empty" });
      return;
    }

    // A tab may show another screen (Modules is a card on Workspace settings); a tab whose own file is not there yet
    // falls back to the screen that did its job before (Board -> the Action Queue).
    let realId = leafTab.screen || leafTab.id;
    if (ASSETS[realId] && !findRealScreen(realId)) {
      stage.replaceChildren(h("div", { class: "hub-loading" }, h("span", { class: "hub-spin", "aria-hidden": "true" }), `Loading ${leafTab.label}...`));
      await ensureScreenLoaded(realId).catch(() => {});
    }
    let sc = findRealScreen(realId);
    if ((!sc || typeof sc.render !== "function") && leafTab.fallback) {
      realId = leafTab.fallback;
      await ensureScreenLoaded(realId).catch(() => {});
      sc = findRealScreen(realId);
    }
    if (!sc || typeof sc.render !== "function") {
      empty(stage, { title: `${leafTab.label} could not load`, hint: "Reload the page to try again.", icon: "error" });
      return;
    }

    stage.replaceChildren();
    await sc.render(stage, ctx);
    if (leafTab.focus) {
      const card = stage.querySelector(`[data-card="${leafTab.focus}"]`) || stage.querySelector(`[data-card*="${leafTab.focus.replace(/s$/, "")}"]`);
      if (card) {
        const det = card.tagName === "DETAILS" ? card : card.closest("details");
        if (det) det.open = true;
        card.classList.add("hub-focus");
        requestAnimationFrame(() => card.scrollIntoView({ block: "start", behavior: "smooth" }));
      }
    }
  }

  /* ------------------------------------------------------------------ Public API consumed by lib.js */
  window.AIB_HUBS = {
    HUBS,
    ASSETS,
    LEGACY,
    resolve(rawId) {
      return ROUTE_MAP.get(canonical(rawId)) || null;
    },
    canonical,
    isChildOnly(screenId) {
      return CHILD_ONLY.has(screenId);
    },
    isBlocked,
    hubBlocked,
    firstOpen,
    setModules,
    labelOf(hubId) {
      const hub = HUB_BY_ID.get(hubId);
      return hub ? hub.label : null;
    },
    usesDates(resolved) {
      if (!resolved) return false;
      if (resolved.leafTab && resolved.leafTab.dates !== undefined) return !!resolved.leafTab.dates;
      const sc = findRealScreen(resolved.leafTab.screen || resolved.leafTab.id);
      return !!(sc && sc.dates);
    },
    paletteItems({ moneyOff, off } = {}) {
      const out = [];
      for (const { hub, primaryTab, leafTab } of LEAF_LIST) {
        if ((moneyOff && moneyOff(leafTab.id)) || (off && off(leafTab.id)) || isBlocked(leafTab.id)) continue;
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
    clearTree,
    whenFor: (id) => TAB_WHEN[id] || null,
  };
})();
