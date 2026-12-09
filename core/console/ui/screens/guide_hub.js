/* Interactive Guide & Glossary (#guide):
   Visual walkthroughs with clickable screenshots & persisted checklists,
   interactive ROAS/POAS/Break-even calculator, searchable D2C glossary,
   and full clickable D2C Funnel Map. Styles: screens/guide_hub.css (prefix gh-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt, modal, store } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v17H6.5A2.5 2.5 0 0 0 4 22z"/><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/></svg>';
  const CHECK_KEY = "aib-guide-checks-v1";

  const WORKFLOWS = [
    {
      id: "brand-overview",
      category: "Daily Routine",
      title: "1. Daily 5-Minute Morning Check",
      shot: "/static/guide-shots/brand-overview.webp",
      summary: "Start on Overall Brand to see true blended store sales, ad spend, profit after ads, and any red-flag setup leaks before touching a single campaign.",
      target: "#brand-overview",
      cta: "Open Overall Brand",
      guideAnchor: "overview",
      steps: [
        "Open Overall Brand and check yesterday's Store Sales, MER, and Profit after ads.",
        "Click Setup Check to verify zero broken links, out-of-stock ads, or stale promo copy.",
        "Open Actions Queue to approve, tweak, or reject any pending budget/pause moves.",
      ],
    },
    {
      id: "today",
      category: "Meta Ads",
      title: "2. Run Meta Ads End-to-End",
      shot: "/static/guide-shots/meta-ads.webp",
      summary: "Everything Meta lives inside one tabbed workspace: Overview, Ads Manager, Launch Studio, Plan Next, Playbooks, Pacing, Budget Curves, Analysis, Value Rules, and Profit CAPI.",
      target: "#today",
      cta: "Open Meta Ads",
      guideAnchor: "overview",
      steps: [
        "Check Meta Ads > Overview for live campaign health and run Drop Diagnosis if ROAS dips.",
        "Switch to Ads Manager to inspect campaigns/ad sets or build a paused Draft Builder.",
        "Use Launch & Playbooks to launch compliant paused campaigns, and Budget & Pacing to set floors.",
      ],
    },
    {
      id: "creative-static",
      category: "Creative & Video",
      title: "3. Create Static & Video Ads (6-Stage Pipeline)",
      shot: "/static/guide-shots/creative-video.webp",
      summary: "Build brand-grounded Static Ads, run the 6-stage Video Ads pipeline (hooks, scripts, storyboards, AI avatars, renders), manage Influencers & UGC, and generate Google Ad Copy.",
      target: "#creative-video",
      cta: "Open Video Ads",
      guideAnchor: "creative-studio",
      steps: [
        "Open Creative Studio > Static Ads to generate sprints or one-change winner iterations.",
        "Switch to Video Ads to create a hook pack, script, storyboard, avatar, and rendered clip.",
        "Use Influencers & UGC to track creator outreach, performance, and contracts.",
      ],
    },
    {
      id: "seo-geo",
      category: "SEO & AI Search",
      title: "4. Win Organic Search & AI Answers (SEO + AEO/GEO)",
      shot: "/static/guide-shots/seo-geo.webp",
      summary: "See if AI answers name, recommend or cite your brand on buyer questions that don't name you, check that AI bots can read your store, and write fact-checked SEO content.",
      target: "#seo-geo",
      cta: "Open SEO & AEO/GEO",
      guideAnchor: "seo-aeo-geo",
      steps: [
        "Open SEO & AEO/GEO > AEO / GEO to plan buyer questions, run them or paste answers by hand, and work through the fix list.",
        "Run Technical Audit to check AI bots can reach your pages and prices, and to catch missing schema or meta tags.",
        "Use Content Studio to draft Brand-Brain-checked articles and collection pages.",
      ],
    },
    {
      id: "lp-builder",
      category: "Landing Pages & CRO",
      title: "5. Build High-Converting Landing Pages & Boost Speed",
      shot: "/static/guide-shots/lp-builder.webp",
      summary: "Turn paid clicks into purchases: build 5 D2C funnel page types or clone reference URLs into Shopify OS 2.0 sections, audit heatmaps/CRO, and fix Core Web Vitals.",
      target: "#lp-builder",
      cta: "Open Landing Pages",
      guideAnchor: "landing-pages-cro",
      steps: [
        "Open Landing Pages & CRO > Page Builder & Cloner to generate or clone a landing page.",
        "Switch to CRO & Heatmaps to import heatmap signals and prioritize above-the-fold fixes.",
        "Run Site Speed to benchmark LCP/INP/CLS and apply safe optimizations with 1-click rollback.",
      ],
    },
    {
      id: "ret-overview",
      category: "Retention",
      title: "6. Automate Email, Flows, SMS & WhatsApp",
      shot: "/static/guide-shots/retention.webp",
      summary: "Increase repeat revenue with Klaviyo/WhatsApp/OneSignal health checks, designed brand-kit emails, core lifecycle flows, and linted SMS/WhatsApp/Push campaigns.",
      target: "#ret-overview",
      cta: "Open Retention",
      guideAnchor: "retention-desk",
      steps: [
        "Check Retention > Overview & Calendar to spot missing Welcome, Cart, or Winback flows.",
        "Use Email Studio to generate, preview, fact-check, and export brand-matched HTML emails.",
        "Use Automated Flows and SMS, WhatsApp & Push to launch compliant multi-channel touches.",
      ],
    },
    {
      id: "profit",
      category: "Profit & Stock",
      title: "7. Track True Profit, Founder P&L & Reorders",
      shot: "/static/guide-shots/profit.webp",
      summary: "Know what actually stays in the bank after product COGS, shipping, COD RTO losses, payment fees, and taxes - and never burn ad spend on sold-out SKUs.",
      target: "#profit",
      cta: "Open Profit & P&L",
      guideAnchor: "screen-profit",
      steps: [
        "Review Profit & P&L > Campaign Profit (POAS) and Founder P&L & Cash Flow.",
        "Keep SKU margins, raw input hedges, and shipping/RTO rates accurate in Costs & Stock.",
        "Check Catalog Stock to hide sold-out ads and Reorder Planner to export supplier POs.",
      ],
    },
    {
      id: "brandbrain",
      category: "Intelligence",
      title: "8. Ground Every Desk in Brand Brain, Simulator & Tests",
      shot: "/static/guide-shots/simulator.webp",
      summary: "Keep every ad, page, email, and article factually consistent via Brand Brain + Coherence Loop, test creatives in Vector Simulator before spending, and log every experiment.",
      target: "#brandbrain",
      cta: "Open Brand Brain",
      guideAnchor: "screen-simulator",
      steps: [
        "Keep Brand Brain files, avatars, and assets updated so AI outputs stay 100% on-brand.",
        "Run Brand Brain > Coherence Loop to catch price/offer mismatches across ads and pages.",
        "Predict creative outcomes in Simulator and log every test verdict in Experiments & Lift.",
      ],
    },
    {
      id: "control-center",
      category: "Control Plane & Agency",
      title: "9. Manage Keys, Sync, Agents & Multi-Brand CRM",
      shot: "/static/guide-shots/control-center.webp",
      summary: "Zero-CLI control over local .env keys, MCP servers, 24/7 Cloud sync, DuckDB warehouse tables, always-on agents, and the Agency Multi-Brand + Sales CRM hub.",
      target: "#control-center",
      cta: "Open Control Plane",
      guideAnchor: "screen-sources",
      steps: [
        "Connect API keys, OAuth, and 24/7 Cloud sync in Control Plane > System & Connections.",
        "Upload CSVs in Sources & Uploads or inspect raw tables in Warehouse Data.",
        "Manage multiple client brands, sales pipeline, calls, and onboarding in Agency & CRM.",
      ],
    },
  ];

  const GLOSSARY = [
    { term: "ROAS", plain: "Return on Ad Spend", cat: "Profit & Ads", meaning: "Sales attributed to your ads divided by ad spend. Useful for directional ranking, but ignores product costs, shipping, and returns.", formula: "Attributed Ad Sales / Ad Spend", link: "#today", anchor: "roas" },
    { term: "POAS", plain: "Profit per 1 unit of Ad Spend", cat: "Profit & Ads", meaning: "Gross profit earned on ad orders divided by ad spend. Above 1.0x means your ads are profitable after COGS, shipping, and fees.", formula: "Gross Profit / Ad Spend", link: "#profit", anchor: "poas" },
    { term: "MER", plain: "Marketing Efficiency Ratio (Store Return)", cat: "Profit & Ads", meaning: "Total store revenue across every channel divided by total paid ad spend. Immune to Meta or Google over-counting.", formula: "Total Store Sales / Total Ad Spend", link: "#brand-overview", anchor: "mer" },
    { term: "Break-Even ROAS", plain: "Minimum ROAS to Not Lose Money", cat: "Profit & Ads", meaning: "The exact ROAS where gross profit equals ad spend. Any campaign below this loses cash on every order.", formula: "1 / Gross Margin % (e.g. 50% margin = 2.0x)", link: "#profit", anchor: "break-even-roas" },
    { term: "Profit After Ads", plain: "Contribution Profit", cat: "Profit & Ads", meaning: "What stays in the business after paying for product COGS, shipping, RTO, payment fees, and ad spend.", formula: "Gross Profit - Ad Spend", link: "#profit", anchor: "profit-after-ads" },
    { term: "CPA", plain: "Cost per Order / Acquisition", cat: "Profit & Ads", meaning: "How much ad spend it takes to win one order. Always compare CPA against your gross profit per order.", formula: "Ad Spend / Orders", link: "#manager", anchor: "cpa" },
    { term: "AOV", plain: "Average Order Value", cat: "Profit & Ads", meaning: "Average revenue per order. Raising AOV via bundles or landing-page upsells lowers your break-even CPA.", formula: "Total Revenue / Total Orders", link: "#brand-overview", anchor: "aov" },
    { term: "CPM / CTR / CPC", plain: "Attention & Click Efficiency", cat: "Profit & Ads", meaning: "CPM is cost per 1,000 views; CTR is link clicks / impressions; CPC is cost per click. Low CTR usually means weak hook or creative fatigue.", formula: "CPC = Spend / Clicks | CTR = Clicks / Views", link: "#analysis", anchor: "ctr" },
    { term: "3s Hook Rate & Hold Rate", plain: "Video Stopping Power", cat: "Creative & Video", meaning: "Hook Rate is the % of viewers who watch past 3 seconds. Hold Rate is the % who stay to 15s/ThruPlay. Fix Hook first, then body script.", formula: "3s Views / Impressions | 15s Views / Impressions", link: "#creative-video", anchor: "video-ads" },
    { term: "72h New-Ad Shield", plain: "Don't Kill Fresh Ads Too Early", cat: "Meta Guardrails", meaning: "MetaGuard protects newly launched ads for their first 72 hours so normal learning volatility does not trigger premature pauses.", formula: "Age < 72h -> Protect from auto-pause", link: "#today", anchor: "meta-guardrails" },
    { term: "20% Budget Step", plain: "Safe Scaling Rule", cat: "Meta Guardrails", meaning: "Changing a winning Meta budget by more than ~20% at once can reset the learning phase and spike CPA.", formula: "Max single step = +/- 20% daily budget", link: "#pacing", anchor: "budget-step" },
    { term: "Profit CAPI", plain: "Margin-Based Conversions API", cat: "Meta Guardrails", meaning: "Sends server-side gross profit (not raw revenue) back to Meta so Meta's bidding algorithm chases high-margin orders.", formula: "Server Event Value = Order Gross Profit", link: "#capi", anchor: "screen-capi" },
    { term: "Value Rules", plain: "Bid Adjustments by Segment", cat: "Meta Guardrails", meaning: "Meta rules that bid higher for profitable regions, ages, or placements and lower for high-RTO or low-margin segments.", formula: "Segment Bid Multiplier (-50% to +50%)", link: "#valuerules", anchor: "analysis" },
    { term: "AEO / GEO", plain: "Answer & Generative Engine Optimization", cat: "SEO & Pages", meaning: "Making your store easy for AI answers to find, trust and recommend: readable pages, right facts, and mentions on the sites answers cite.", formula: "Named rate = answers that name you / answers to questions that don't name you", link: "#seo-geo", anchor: "seo-aeo-geo" },
    { term: "llms.txt", plain: "AI Crawler Brand Index", cat: "SEO & Pages", meaning: "A clean markdown index at your domain root telling AI search crawlers your core products, facts, and authoritative URLs.", formula: "https://yourbrand.com/llms.txt", link: "#seo-audit", anchor: "seo-aeo-geo" },
    { term: "CRO & Heatmaps", plain: "Conversion Rate Optimization", cat: "SEO & Pages", meaning: "Improving the % of landing-page visitors who add to cart and buy by fixing friction revealed by scroll depth and click maps.", formula: "CVR = Orders / Landing Page Views", link: "#lp-cro", anchor: "landing-pages-cro" },
    { term: "Core Web Vitals", plain: "LCP, INP & CLS Speed Scores", cat: "SEO & Pages", meaning: "Google's real-user speed metrics: Largest Contentful Paint (<2.5s), Interaction to Next Paint (<200ms), Layout Shift (<0.1).", formula: "LCP < 2.5s | INP < 200ms | CLS < 0.1", link: "#lp-speed", anchor: "landing-pages-cro" },
    { term: "RTO", plain: "Return to Origin (Undelivered COD)", cat: "Costs & Stock", meaning: "Cash-on-Delivery orders rejected at the doorstep. You lose two-way shipping AND ad spend, making real margin much lower than headline ROAS.", formula: "RTO % = Undelivered COD / Total COD", link: "#shipping", anchor: "screen-shipping" },
    { term: "Days of Cover", plain: "Inventory Runway", cat: "Costs & Stock", meaning: "How many days current stock lasts at current sales velocity. Reorder before Days of Cover drops below supplier lead time.", formula: "On-Hand Units / Avg Daily Units Sold", link: "#founder-stock", anchor: "screen-stock" },
    { term: "Coherence Loop", plain: "Cross-Desk Truth Check", cat: "Intelligence", meaning: "Automatically compares your Ads, Landing Pages, Emails, and SEO copy against Brand Brain so prices, offers, and claims never contradict.", formula: "Zero Offer/Price/Claim Drift Across Desks", link: "#coherence", anchor: "coherence-loop" },
    { term: "Incrementality Lift", plain: "True Causal Sales Gain", cat: "Intelligence", meaning: "Measures how many orders would NOT have happened without ads using geo or conversion holdout tests.", formula: "Lift = (Test Conv - Control Conv) / Control", link: "#lift", anchor: "screen-lift" },
  ];

  const FUNNEL_STAGES = [
    { step: "Stage 1", title: "Attract Demand", desc: "Capture intent and cold discovery across paid & organic channels.", links: [["Meta Ads", "#today"], ["Google Ads", "#google-overview"], ["SEO & AEO/GEO", "#seo-geo"]] },
    { step: "Stage 2", title: "Produce Winning Creatives", desc: "Ship static sprints, 6-stage video ads, UGC, and Google copy grounded in Brand Brain.", links: [["Static Ads", "#creative-static"], ["Video Ads", "#creative-video"], ["Influencers", "#creative-influencers"], ["Simulator", "#simulator"]] },
    { step: "Stage 3", title: "Convert Clicks to Orders", desc: "Build high-converting landing pages, remove CRO friction, and speed up storefronts.", links: [["Page Builder", "#lp-builder"], ["CRO & Heatmaps", "#lp-cro"], ["Site Speed", "#lp-speed"]] },
    { step: "Stage 4", title: "Retain & Multiply LTV", desc: "Turn first-time buyers into repeat customers via Email, Flows, SMS & WhatsApp.", links: [["Retention", "#ret-overview"], ["Email Studio", "#ret-email"], ["Flows", "#ret-flows"], ["SMS / WhatsApp", "#ret-messages"]] },
    { step: "Stage 5", title: "Protect Cash & Stock", desc: "Track true POAS, full Founder P&L, COGS, shipping/RTO, and inventory reorders.", links: [["Profit & P&L", "#profit"], ["Founder P&L", "#founder"], ["Costs & Stock", "#costs"], ["Reorder Planner", "#founder-stock"]] },
    { step: "Stage 6", title: "Compound Knowledge", desc: "Feed every verdict back into Brand Brain, Coherence, Experiments & Always-On Agents.", links: [["Brand Brain", "#brandbrain"], ["Coherence", "#coherence"], ["Experiment Log", "#experiment-log"], ["Agent Command", "#agent-os"]] },
  ];

  function loadChecks() {
    try { return JSON.parse(store.get(CHECK_KEY) || "{}") || {}; } catch (e) { return {}; }
  }
  function saveChecks(obj) {
    store.set(CHECK_KEY, JSON.stringify(obj));
  }

  function openLightbox(wf) {
    modal({
      title: wf.title,
      body(el) {
        el.append(
          h("img", { class: "gh-lightbox-img", src: wf.shot, alt: wf.title }),
          h("p", { class: "gh-summary", style: { marginTop: "10px" } }, wf.summary)
        );
      },
      actions: [
        { label: "Close", kind: "line" },
        { label: `${wf.cta} ->`, kind: "primary", onClick: ({ close }) => { close(); location.hash = wf.target; } },
      ],
    });
  }

  function buildCalculator() {
    const state = { aov: 1800, costPct: 45, spend: 10000, orders: 18 };
    const aovIn = h("input", { class: "field sm num", type: "number", min: "100", step: "50", value: String(state.aov) });
    const costIn = h("input", { class: "field sm num", type: "number", min: "5", max: "95", step: "1", value: String(state.costPct) });
    const spendIn = h("input", { class: "field sm num", type: "number", min: "100", step: "500", value: String(state.spend) });
    const ordIn = h("input", { class: "field sm num", type: "number", min: "1", step: "1", value: String(state.orders) });
    const out = h("div", { class: "gh-calc-out" });

    function recalc() {
      const aov = Math.max(1, Number(aovIn.value) || 0);
      const costPct = Math.min(99, Math.max(1, Number(costIn.value) || 0));
      const spend = Math.max(1, Number(spendIn.value) || 0);
      const orders = Math.max(0, Number(ordIn.value) || 0);
      const margin = (100 - costPct) / 100;
      const rev = aov * orders;
      const gp = rev * margin;
      const roas = rev / spend;
      const poas = gp / spend;
      const beRoas = 1 / margin;
      const profit = gp - spend;
      const cpa = orders > 0 ? spend / orders : 0;

      out.replaceChildren(
        h("div", { class: "gh-metric" }, h("span", null, "Break-Even ROAS"), h("b", { class: "num" }, fmt.roas(beRoas, { exact: true }))),
        h("div", { class: "gh-metric" }, h("span", null, "Your ROAS"), h("b", { class: ["num", roas >= beRoas ? "pos" : "neg"] }, fmt.roas(roas, { exact: true }))),
        h("div", { class: "gh-metric" }, h("span", null, "POAS (Profit / Spend)"), h("b", { class: ["num", poas >= 1 ? "pos" : "neg"] }, fmt.roas(poas, { exact: true }))),
        h("div", { class: "gh-metric" }, h("span", null, "CPA (Cost / Order)"), h("b", { class: "num" }, fmt.inr(cpa))),
        h("div", { class: "gh-metric" }, h("span", null, "Profit After Ads"), h("b", { class: ["num", profit >= 0 ? "pos" : "neg"] }, fmt.inr(profit, { sign: true })))
      );
    }

    for (const inp of [aovIn, costIn, spendIn, ordIn]) inp.addEventListener("input", recalc);
    recalc();

    return h("section", { class: "gh-calc" },
      h("div", { class: "gh-card-head" },
        h("h3", null, "Interactive ROAS, POAS & Break-Even Calculator"),
        h("span", { class: "gh-tag" }, "Try your own numbers")),
      h("p", { class: "gh-summary" }, "Change any number below to immediately see how product cost % sets your Break-Even ROAS and why POAS above 1.0x is the true profit line."),
      h("div", { class: "gh-calc-grid" },
        h("label", { class: "gh-calc-field" }, `Average Order Value (${fmt.sym()})`, aovIn),
        h("label", { class: "gh-calc-field" }, "COGS + Shipping + Fees (%)", costIn),
        h("label", { class: "gh-calc-field" }, `Ad Spend (${fmt.sym()})`, spendIn),
        h("label", { class: "gh-calc-field" }, "Orders from Ads", ordIn)),
      out);
  }

  async function render(el, ctx) {
    const focusParam = (ctx.params && ctx.params[0]) || "";
    const S = {
      tab: focusParam === "glossary" ? "glossary" : focusParam === "funnel" ? "funnel" : "workflows",
      cat: "All",
      q: "",
      checks: loadChecks(),
    };

    if (focusParam && WORKFLOWS.some((w) => w.id === focusParam)) {
      const wf = WORKFLOWS.find((w) => w.id === focusParam);
      if (wf) S.cat = wf.category;
    }

    function draw() {
      el.replaceChildren();
      const top = h("div", { class: "gh-top" },
        h("div", { class: "gh-tabs", role: "tablist" },
          [
            ["workflows", "Visual Walkthroughs"],
            ["glossary", "Glossary & Calculator"],
            ["funnel", "Full Funnel Map"],
          ].map(([id, lbl]) => h("button", {
            type: "button",
            role: "tab",
            class: "gh-tab",
            "aria-selected": String(S.tab === id),
            onclick: () => { S.tab = id; S.cat = "All"; S.q = ""; draw(); },
          }, lbl))),
        h("div", { class: "gh-search-row" },
          h("a", { class: "btn line sm", href: "/guide", target: "_blank", rel: "noopener" }, "Open Full Reference Guide")));

      const body = h("div", { class: "gh-shell" }, top);

      if (S.tab === "workflows") {
        const cats = ["All", ...new Set(WORKFLOWS.map((w) => w.category))];
        const qIn = h("input", {
          class: "field sm gh-search",
          type: "search",
          placeholder: "Filter walkthroughs (e.g. video, seo, landing, retention, stock)...",
          value: S.q,
          oninput: (e) => { S.q = e.target.value; renderWfList(); },
        });
        const pills = h("div", { class: "gh-pills" }, cats.map((c) => h("button", {
          type: "button",
          class: "gh-pill",
          "aria-pressed": String(S.cat === c),
          onclick: () => { S.cat = c; draw(); },
        }, c)));
        const grid = h("div", { class: "gh-grid" });

        function renderWfList() {
          const q = S.q.trim().toLowerCase();
          const list = WORKFLOWS.filter((w) => (S.cat === "All" || w.category === S.cat)
            && (!q || `${w.title} ${w.summary} ${w.category} ${w.steps.join(" ")}`.toLowerCase().includes(q)));
          grid.replaceChildren(...list.map((wf) => {
            const img = h("img", {
              class: "gh-shot",
              src: wf.shot,
              alt: wf.title,
              loading: "lazy",
              onerror: () => { img.style.display = "none"; },
            });
            const shotWrap = h("div", { class: "gh-shot-wrap", title: "Click to zoom screenshot", onclick: () => openLightbox(wf) },
              img,
              h("span", { class: "gh-shot-cap" }, "Click to zoom"));

            const stepsEl = h("ul", { class: "gh-steps" }, wf.steps.map((st, idx) => {
              const key = `${wf.id}:${idx}`;
              const done = !!S.checks[key];
              const cb = h("input", {
                type: "checkbox",
                checked: done || null,
                onchange: () => {
                  S.checks[key] = !!cb.checked;
                  saveChecks(S.checks);
                  li.classList.toggle("done", !!cb.checked);
                },
              });
              const li = h("li", null, h("label", { class: ["gh-step", done && "done"] }, cb, h("span", null, st)));
              return li;
            }));

            return h("article", { class: "gh-card" },
              shotWrap,
              h("div", { class: "gh-card-head" }, h("h3", null, wf.title), h("span", { class: "gh-tag" }, wf.category)),
              h("p", { class: "gh-summary" }, wf.summary),
              stepsEl,
              h("div", { class: "gh-card-foot" },
                h("a", { class: "btn primary sm", href: wf.target }, `${wf.cta} ->`),
                h("a", { class: "hub-guide-link", href: `/guide#${wf.guideAnchor}`, target: "_blank", rel: "noopener" }, "Deep docs")));
          }));
        }

        renderWfList();
        body.append(h("div", { class: "gh-search-row" }, qIn), pills, grid);
      } else if (S.tab === "glossary") {
        const cats = ["All", ...new Set(GLOSSARY.map((g) => g.cat))];
        const qIn = h("input", {
          class: "field sm gh-search",
          type: "search",
          placeholder: "Search any metric or term (ROAS, POAS, AEO, CRO, RTO, Hook Rate, CAPI)...",
          value: S.q,
          oninput: (e) => { S.q = e.target.value; renderGloss(); },
        });
        const pills = h("div", { class: "gh-pills" }, cats.map((c) => h("button", {
          type: "button",
          class: "gh-pill",
          "aria-pressed": String(S.cat === c),
          onclick: () => { S.cat = c; draw(); },
        }, c)));
        const grid = h("div", { class: "gh-gloss-grid" });

        function renderGloss() {
          const q = S.q.trim().toLowerCase();
          const list = GLOSSARY.filter((g) => (S.cat === "All" || g.cat === S.cat)
            && (!q || `${g.term} ${g.plain} ${g.meaning} ${g.cat} ${g.formula}`.toLowerCase().includes(q)));
          grid.replaceChildren(...list.map((g) => h("article", { class: "gh-term-card" },
            h("div", { class: "gh-card-head" }, h("h3", null, `${g.term} - ${g.plain}`), h("span", { class: "gh-tag" }, g.cat)),
            h("p", { class: "gh-summary" }, g.meaning),
            h("div", { class: "gh-term-formula" }, g.formula),
            h("div", { class: "gh-card-foot" },
              h("a", { class: "btn line xs", href: g.link }, "Open screen ->"),
              h("a", { class: "hub-guide-link", href: `/guide#${g.anchor}`, target: "_blank", rel: "noopener" }, "Learn more")))));
        }

        renderGloss();
        body.append(buildCalculator(), h("div", { class: "gh-search-row" }, qIn), pills, grid);
      } else {
        body.append(
          h("p", { class: "gh-summary" }, "Every capability in AI Blocks D2C OS maps to one stage of your growth funnel with zero overlap. Click any pill below to jump straight to that tool."),
          h("div", { class: "gh-funnel" }, FUNNEL_STAGES.map((st) => h("section", { class: "gh-stage" },
            h("span", { class: "gh-stage-num" }, st.step),
            h("h3", { style: { margin: 0, fontSize: "15px" } }, st.title),
            h("p", { class: "gh-summary" }, st.desc),
            h("div", { class: "gh-stage-links" }, st.links.map(([lbl, href]) => h("a", { class: "btn line xs", href }, lbl)))))));
      }

      el.append(body);
    }

    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "guide",
    label: "Guide & Glossary",
    icon: ICON,
    render,
    keywords: "guide glossary help how to screenshots walkthrough calculator roas poas mer seo landing video tutorial",
    about: "Interactive visual walkthroughs with screenshots, checklists, live ROAS/POAS calculator, and plain-English D2C glossary.",
  });
})();
