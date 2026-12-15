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
      summary: "Start on Overall Brand: store sales, ad spend, profit after ads and setup leaks, before you touch a campaign.",
      target: "#brand-overview",
      cta: "Open Overall Brand",
      guideAnchor: "overview",
      steps: [
        "Check yesterday's sales, MER and profit after ads.",
        "Run Setup Check for broken links and sold-out ads.",
        "Approve, tweak or reject moves in Actions.",
      ],
    },
    {
      id: "today",
      category: "Meta Ads",
      title: "2. Run Meta Ads End-to-End",
      shot: "/static/guide-shots/meta-ads.webp",
      summary: "All of Meta in one tabbed place: overview, Ads Manager, launch, plans, playbooks, pacing, budgets, value rules and profit CAPI.",
      target: "#today",
      cta: "Open Meta Ads",
      guideAnchor: "overview",
      steps: [
        "Check Overview; run Drop Diagnosis if ROAS dips.",
        "Inspect campaigns in Ads Manager or build a paused draft.",
        "Launch paused campaigns; set budget floors in Pacing.",
      ],
    },
    {
      id: "creative-static",
      category: "Creative & Video",
      title: "3. Create Static & Video Ads",
      shot: "/static/guide-shots/creative-video.webp",
      summary: "On-brand static ads, a 6-stage video pipeline (hooks, scripts, storyboards, avatars, renders), creators and Google ad copy.",
      target: "#creative-video",
      cta: "Open Video Ads",
      guideAnchor: "creative-studio",
      steps: [
        "Make static ad sprints or winner variations.",
        "Make a hook, script, storyboard and video clip.",
        "Track creators, results and contracts.",
      ],
    },
    {
      id: "seo-geo",
      category: "SEO & AI Search",
      title: "4. Win Search and AI Answers",
      shot: "/static/guide-shots/seo-geo.webp",
      summary: "See if AI answers name your brand, check AI bots can read your store, and write fact-checked SEO content.",
      target: "#seo-geo",
      cta: "Open SEO & AEO/GEO",
      guideAnchor: "seo-aeo-geo",
      steps: [
        "Plan buyer questions and work the AI answer fix list.",
        "Run Technical Audit for bot access and missing tags.",
        "Draft fact-checked articles in Content Studio.",
      ],
    },
    {
      id: "lp-builder",
      category: "Landing Pages & CRO",
      title: "5. Build Landing Pages & Boost Speed",
      shot: "/static/guide-shots/lp-builder.webp",
      summary: "Turn paid clicks into orders: build or clone landing pages, find friction with heatmaps, and fix page speed.",
      target: "#lp-builder",
      cta: "Open Landing Pages",
      guideAnchor: "landing-pages-cro",
      steps: [
        "Build or clone a landing page.",
        "Import heatmaps and fix the top of the page.",
        "Check page speed and apply safe fixes.",
      ],
    },
    {
      id: "ret-overview",
      category: "Retention",
      title: "6. Automate Email, Flows, SMS & WhatsApp",
      shot: "/static/guide-shots/retention.webp",
      summary: "More repeat sales: channel health checks, on-brand emails, core lifecycle flows, and checked SMS, WhatsApp and push messages.",
      target: "#ret-overview",
      cta: "Open Retention",
      guideAnchor: "retention-desk",
      steps: [
        "Spot missing Welcome, Cart or Winback flows.",
        "Make, check and export on-brand emails.",
        "Launch flows and SMS, WhatsApp or push messages.",
      ],
    },
    {
      id: "profit",
      category: "Profit & Stock",
      title: "7. Track True Profit, P&L & Reorders",
      shot: "/static/guide-shots/profit.webp",
      summary: "What stays in the bank after product cost, shipping, COD returns, fees and taxes. Never spend on sold-out items.",
      target: "#profit",
      cta: "Open Profit & P&L",
      guideAnchor: "screen-profit",
      steps: [
        "Review campaign profit (POAS) and the founder P&L.",
        "Keep margins and shipping rates right in Costs & Stock.",
        "Hide sold-out ads and export reorders.",
      ],
    },
    {
      id: "brandbrain",
      category: "Intelligence",
      title: "8. Brand Brain, Simulator & Tests",
      shot: "/static/guide-shots/simulator.webp",
      summary: "Keep every ad, page and email factually consistent, test creatives in the Simulator before spending, and log every test.",
      target: "#brandbrain",
      cta: "Open Brand Brain",
      guideAnchor: "screen-simulator",
      steps: [
        "Keep Brand Brain files and assets up to date.",
        "Run Coherence Loop to catch price or offer mismatches.",
        "Predict creatives in Simulator; log test results.",
      ],
    },
    {
      id: "control-center",
      category: "Control Plane & Agency",
      title: "9. Connections, Sync, Agents & CRM",
      shot: "/static/guide-shots/control-center.webp",
      summary: "Connections, cloud sync, data tables, always-on agents, and the multi-brand agency and sales CRM.",
      target: "#control-center",
      cta: "Open Control Plane",
      guideAnchor: "screen-sources",
      steps: [
        "Connect services and cloud sync with Set up.",
        "Upload CSVs or inspect data tables.",
        "Manage client brands, pipeline and calls.",
      ],
    },
  ];

  const GLOSSARY = [
    { term: "ROAS", plain: "Return on Ad Spend", cat: "Profit & Ads", meaning: "Ad sales divided by ad spend. Good for ranking ads, but it ignores product cost, shipping and returns.", formula: "Ad Sales / Ad Spend", link: "#today", anchor: "roas" },
    { term: "POAS", plain: "Profit per 1 of Ad Spend", cat: "Profit & Ads", meaning: "Gross profit on ad orders divided by ad spend. Above 1.0x, ads make money after costs.", formula: "Gross Profit / Ad Spend", link: "#profit", anchor: "poas" },
    { term: "MER", plain: "Store Return", cat: "Profit & Ads", meaning: "All store sales divided by all ad spend. Not fooled by ad platforms counting the same sale twice.", formula: "Store Sales / Ad Spend", link: "#brand-overview", anchor: "mer" },
    { term: "Break-Even ROAS", plain: "Lowest ROAS that loses nothing", cat: "Profit & Ads", meaning: "The ROAS where gross profit equals ad spend. Below it, every order loses cash.", formula: "1 / Gross Margin (50% = 2.0x)", link: "#profit", anchor: "break-even-roas" },
    { term: "Profit After Ads", plain: "Contribution Profit", cat: "Profit & Ads", meaning: "What stays after product cost, shipping, returns, payment fees and ad spend.", formula: "Gross Profit - Ad Spend", link: "#profit", anchor: "profit-after-ads" },
    { term: "CPA", plain: "Cost per Order", cat: "Profit & Ads", meaning: "Ad spend needed to win one order. Compare it with your gross profit per order.", formula: "Ad Spend / Orders", link: "#manager", anchor: "cpa" },
    { term: "AOV", plain: "Average Order Value", cat: "Profit & Ads", meaning: "Average sales per order. Bundles and upsells raise it and lower your break-even CPA.", formula: "Sales / Orders", link: "#brand-overview", anchor: "aov" },
    { term: "CPM / CTR / CPC", plain: "Attention and Clicks", cat: "Profit & Ads", meaning: "CPM: cost per 1,000 views. CTR: clicks per view. CPC: cost per click. Low CTR often means a weak hook.", formula: "CPC = Spend / Clicks", link: "#analysis", anchor: "ctr" },
    { term: "Hook & Hold Rate", plain: "Video Stopping Power", cat: "Creative & Video", meaning: "Hook rate: share who watch past 3 seconds. Hold rate: share who stay to 15 seconds. Fix the hook first.", formula: "3s Views / Impressions", link: "#creative-video", anchor: "video-ads" },
    { term: "72h New-Ad Shield", plain: "Don't kill fresh ads early", cat: "Meta Guardrails", meaning: "New ads are protected for 72 hours, so normal early swings do not trigger a pause.", formula: "Age < 72h: no auto-pause", link: "#today", anchor: "meta-guardrails" },
    { term: "20% Budget Step", plain: "Safe Scaling Rule", cat: "Meta Guardrails", meaning: "Changing a winning budget by more than about 20% at once can reset learning and raise CPA.", formula: "Max step = 20% of daily budget", link: "#pacing", anchor: "budget-step" },
    { term: "Profit CAPI", plain: "Profit sent to Meta", cat: "Meta Guardrails", meaning: "Sends each order's gross profit, not its revenue, to Meta, so bidding chases high-margin orders.", formula: "Event Value = Order Gross Profit", link: "#capi", anchor: "screen-capi" },
    { term: "Value Rules", plain: "Bid changes by segment", cat: "Meta Guardrails", meaning: "Meta rules that bid more for profitable regions, ages or placements and less for low-margin ones.", formula: "Bid change -50% to +50%", link: "#valuerules", anchor: "analysis" },
    { term: "AEO / GEO", plain: "Getting named by AI answers", cat: "SEO & Pages", meaning: "Making your store easy for AI answers to find, trust and recommend: readable pages, right facts, cited mentions.", formula: "Named rate = answers naming you / all", link: "#seo-geo", anchor: "seo-aeo-geo" },
    { term: "llms.txt", plain: "Brand index for AI bots", cat: "SEO & Pages", meaning: "A short file at your site root that tells AI bots your main products, facts and pages.", formula: "yourstore.com/llms.txt", link: "#seo-audit", anchor: "seo-aeo-geo" },
    { term: "CRO & Heatmaps", plain: "Conversion Rate Optimization", cat: "SEO & Pages", meaning: "Raising the share of visitors who buy, by fixing friction that scroll and click maps reveal.", formula: "CVR = Orders / Page Views", link: "#lp-cro", anchor: "landing-pages-cro" },
    { term: "Core Web Vitals", plain: "Page Speed Scores", cat: "SEO & Pages", meaning: "Google's real-user speed scores: load time, tap response and layout shift.", formula: "LCP < 2.5s | INP < 200ms | CLS < 0.1", link: "#lp-speed", anchor: "landing-pages-cro" },
    { term: "RTO", plain: "Undelivered COD orders", cat: "Costs & Stock", meaning: "Cash on delivery orders refused at the door. You lose shipping both ways and the ad spend.", formula: "RTO % = Undelivered COD / All COD", link: "#shipping", anchor: "screen-shipping" },
    { term: "Days of Cover", plain: "Stock Runway", cat: "Costs & Stock", meaning: "How many days stock lasts at today's sales pace. Reorder before it drops below supplier lead time.", formula: "Units on Hand / Daily Units Sold", link: "#founder-stock", anchor: "screen-stock" },
    { term: "Coherence Loop", plain: "Cross-desk fact check", cat: "Intelligence", meaning: "Checks ads, pages, emails and SEO copy against Brand Brain, so prices, offers and claims match.", formula: "Zero price or offer mismatch", link: "#coherence", anchor: "coherence-loop" },
    { term: "Incrementality Lift", plain: "Sales caused by ads", cat: "Intelligence", meaning: "How many orders would not have happened without ads, measured with holdout tests.", formula: "(Test - Control) / Control", link: "#lift", anchor: "screen-lift" },
  ];

  const FUNNEL_STAGES = [
    { step: "Stage 1", title: "Attract Demand", desc: "Reach new buyers on paid and organic channels.", links: [["Meta Ads", "#today"], ["Google Ads", "#google-overview"], ["SEO & AEO/GEO", "#seo-geo"]] },
    { step: "Stage 2", title: "Produce Winning Creatives", desc: "Static ads, video ads, creators and Google copy, grounded in Brand Brain.", links: [["Static Ads", "#creative-static"], ["Video Ads", "#creative-video"], ["Influencers", "#creative-influencers"], ["Simulator", "#simulator"]] },
    { step: "Stage 3", title: "Convert Clicks to Orders", desc: "Better landing pages, less friction, faster store.", links: [["Page Builder", "#lp-builder"], ["CRO & Heatmaps", "#lp-cro"], ["Site Speed", "#lp-speed"]] },
    { step: "Stage 4", title: "Retain & Multiply LTV", desc: "Turn first buyers into repeat buyers with email, flows, SMS and WhatsApp.", links: [["Retention", "#ret-overview"], ["Email Studio", "#ret-email"], ["Flows", "#ret-flows"], ["SMS / WhatsApp", "#ret-messages"]] },
    { step: "Stage 5", title: "Protect Cash & Stock", desc: "True profit, founder P&L, costs, shipping, returns and reorders.", links: [["Profit & P&L", "#profit"], ["Founder P&L", "#founder"], ["Costs & Stock", "#costs"], ["Reorder Planner", "#founder-stock"]] },
    { step: "Stage 6", title: "Compound Knowledge", desc: "Feed every result back into Brand Brain, tests and always-on agents.", links: [["Brand Brain", "#brandbrain"], ["Coherence", "#coherence"], ["Experiment Log", "#experiment-log"], ["Agent Command", "#agent-os"]] },
  ];

  function loadChecks() {
    try { return JSON.parse(store.get(CHECK_KEY) || "{}") || {}; } catch (e) { return {}; }
  }
  function saveChecks(obj) {
    store.set(CHECK_KEY, JSON.stringify(obj));
  }

  function isDarkTheme() {
    return document.documentElement.getAttribute("data-theme") === "dark";
  }
  function shotUrl(base, dark = isDarkTheme()) {
    if (!base) return "";
    return dark ? base.replace(/\.webp$/, "-dark.webp") : base;
  }

  function openLightbox(wf) {
    modal({
      title: wf.title,
      body(el) {
        let dark = isDarkTheme();
        const img = h("img", { class: "gh-lightbox-img", src: shotUrl(wf.shot, dark), alt: wf.title });
        const seg = K.seg(
          [{ value: "dark", label: "Dark mode" }, { value: "light", label: "Light mode" }],
          dark ? "dark" : "light",
          (v) => { dark = v === "dark"; img.src = shotUrl(wf.shot, dark); },
          { small: true, label: "Screenshot theme" }
        );
        el.append(
          h("div", { style: { display: "flex", justifyContent: "flex-end", marginBottom: "8px" } }, seg.el),
          img,
          h("p", { class: "gh-summary", style: { marginTop: "10px" } }, wf.title, K.help(wf.summary))
        );
      },
      actions: [
        { label: "Close", kind: "line" },
        { label: wf.cta, kind: "primary", onClick: ({ close }) => { close(); location.hash = wf.target; } },
      ],
    });
  }

  function buildCalculator() {
    const state = { aov: 1800, costPct: 45, spend: 10000, orders: 18 };
    const aovIn = h("input", { class: "field sm num", type: "number", min: "100", step: "50", value: String(state.aov) });
    // a percent with natural bounds is a slider that shows its value (PRD 26)
    const costBox = h("div", { class: "gh-calc-field" });
    const costIn = UI.charts.slider(costBox, { min: 5, max: 95, step: 1, value: state.costPct, label: "COGS + Shipping + Fees", fmt: (v) => v + "%", onInput: () => recalc() });
    const spendIn = h("input", { class: "field sm num", type: "number", min: "100", step: "500", value: String(state.spend) });
    const ordIn = h("input", { class: "field sm num", type: "number", min: "1", step: "1", value: String(state.orders) });
    const out = h("div", { class: "gh-calc-out" });

    function recalc() {
      const aov = Math.max(1, Number(aovIn.value) || 0);
      const costPct = Math.min(99, Math.max(1, Number(costIn.get()) || 0));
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

    for (const inp of [aovIn, spendIn, ordIn]) inp.addEventListener("input", recalc);
    recalc();

    return h("section", { class: "gh-calc" },
      h("div", { class: "gh-card-head" },
        h("h3", null, "ROAS, POAS & Break-Even Calculator", K.help("Change any number. Product cost sets break-even ROAS; POAS above 1.0x means profit.")),
        h("span", { class: "gh-tag" }, "Try your own numbers")),
      h("div", { class: "gh-calc-grid" },
        h("label", { class: "gh-calc-field" }, `Average Order Value (${fmt.sym()})`, aovIn),
        costBox,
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
      // PRD 26: the screen's views are the last level of the path title and links in the sidebar, not a tab row
      const views = K.views([
        { value: "workflows", label: "Visual Walkthroughs" },
        { value: "glossary", label: "Glossary & Calculator" },
        { value: "funnel", label: "Full Funnel Map" },
      ], S.tab, (id) => { S.tab = id; S.cat = "All"; S.q = ""; draw(); }, { label: "Guide views" });
      const top = h("div", { class: "gh-top" },
        views.el,
        h("div", { class: "gh-search-row" },
          h("a", { class: "btn line sm", href: "/guide", target: "aib-guide" }, "Open Full Reference Guide")));

      const body = h("div", { class: "gh-shell" }, top);

      if (S.tab === "workflows") {
        const cats = ["All", ...new Set(WORKFLOWS.map((w) => w.category))];
        const qIn = h("input", {
          class: "field sm gh-search",
          type: "search",
          placeholder: "Filter walkthroughs (video, seo, stock)",
          value: S.q,
          oninput: (e) => { S.q = e.target.value; renderWfList(); },
        });
        // a category filter is one pick from a list: a dropdown next to the search, not a row of pills (PRD 26)
        const pills = h("select", { class: "field sm gh-cat", "aria-label": "Category" },
          cats.map((c) => h("option", { value: c, selected: S.cat === c || null }, c === "All" ? "All categories" : c)));
        pills.addEventListener("change", () => { S.cat = pills.value; draw(); });
        const grid = h("div", { class: "gh-grid" });

        function renderWfList() {
          const q = S.q.trim().toLowerCase();
          const list = WORKFLOWS.filter((w) => (S.cat === "All" || w.category === S.cat)
            && (!q || `${w.title} ${w.summary} ${w.category} ${w.steps.join(" ")}`.toLowerCase().includes(q)));
          grid.replaceChildren(...list.map((wf) => {
            const img = h("img", {
              class: "gh-shot",
              src: shotUrl(wf.shot),
              dataset: { shotBase: wf.shot },
              alt: wf.title,
              loading: "lazy",
              onerror: () => {
                if (img.src !== wf.shot && img.src.includes("-dark.webp")) { img.src = wf.shot; return; }
                img.style.display = "none";
              },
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
              h("div", { class: "gh-card-head" }, h("h3", null, wf.title, K.help(wf.summary)), h("span", { class: "gh-tag" }, wf.category)),
              stepsEl,
              h("div", { class: "gh-card-foot" },
                h("a", { class: "btn primary sm", href: wf.target }, wf.cta),
                h("a", { class: "hub-guide-link", href: `/guide#${wf.guideAnchor}`, target: "aib-guide" }, "Deep docs")));
          }));
        }

        renderWfList();
        body.append(h("div", { class: "gh-search-row" }, qIn, pills), grid);
      } else if (S.tab === "glossary") {
        const cats = ["All", ...new Set(GLOSSARY.map((g) => g.cat))];
        const qIn = h("input", {
          class: "field sm gh-search",
          type: "search",
          placeholder: "Search a term (ROAS, POAS, RTO)",
          value: S.q,
          oninput: (e) => { S.q = e.target.value; renderGloss(); },
        });
        // a category filter is one pick from a list: a dropdown next to the search, not a row of pills (PRD 26)
        const pills = h("select", { class: "field sm gh-cat", "aria-label": "Category" },
          cats.map((c) => h("option", { value: c, selected: S.cat === c || null }, c === "All" ? "All categories" : c)));
        pills.addEventListener("change", () => { S.cat = pills.value; draw(); });
        const grid = h("div", { class: "gh-gloss-grid" });

        function renderGloss() {
          const q = S.q.trim().toLowerCase();
          const list = GLOSSARY.filter((g) => (S.cat === "All" || g.cat === S.cat)
            && (!q || `${g.term} ${g.plain} ${g.meaning} ${g.cat} ${g.formula}`.toLowerCase().includes(q)));
          grid.replaceChildren(...list.map((g) => h("article", { class: "gh-term-card" },
            h("div", { class: "gh-card-head" }, h("h3", null, `${g.term}: ${g.plain}`, K.help(g.meaning)), h("span", { class: "gh-tag" }, g.cat)),
            h("div", { class: "gh-term-formula" }, g.formula),
            h("div", { class: "gh-card-foot" },
              h("a", { class: "btn line xs", href: g.link }, "Open screen"),
              h("a", { class: "hub-guide-link", href: `/guide#${g.anchor}`, target: "aib-guide" }, "Learn more")))));
        }

        renderGloss();
        body.append(buildCalculator(), h("div", { class: "gh-search-row" }, qIn, pills), grid);
      } else {
        body.append(
          h("p", { class: "gh-summary" }, "Each tool in its funnel stage.", K.help("Every tool maps to one stage, with no overlap. Click a pill to open it.")),
          h("div", { class: "gh-funnel" }, FUNNEL_STAGES.map((st) => h("section", { class: "gh-stage" },
            h("span", { class: "gh-stage-num" }, st.step),
            h("h3", { style: { margin: 0, fontSize: "15px" } }, st.title, K.help(st.desc)),
            h("div", { class: "gh-stage-links" }, st.links.map(([lbl, href]) => h("a", { class: "btn line xs", href }, lbl)))))));
      }

      el.append(body);
    }

    draw();
    if (typeof MutationObserver !== "undefined") {
      const obs = new MutationObserver(() => {
        if (!el.isConnected) { obs.disconnect(); return; }
        el.querySelectorAll("img.gh-shot[data-shot-base]").forEach((im) => {
          im.src = shotUrl(im.dataset.shotBase);
        });
      });
      obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "guide",
    label: "Guide & Glossary",
    icon: ICON,
    render,
    keywords: "guide glossary help how to screenshots walkthrough calculator roas poas mer seo landing video tutorial",
    about: "Walkthroughs with screenshots and checklists, a profit calculator, and a plain-words glossary.",
  });
})();
