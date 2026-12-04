/* Overview (screen id "today"): am I making money, and what do I do to each live campaign (PRD-buyer-desk.md 5.1).
   Top to bottom: "Today so far" live strip (when Today is picked; customizable via K.metricStrip, prefs.metrics.today_live),
   the headline tiles (customizable via K.takeaway + direct drag-and-drop, saved in prefs.metrics.overview; from /api/today,
   following the date picker), the goal line (Change opens the goal sheet), the live sales campaigns (GET /api/desk/overview:
   one card each with its structure, spend, revenue, the goal metric vs its target, a 14-day trend, what the agent is doing
   now and the top lever, plus Analyse (the brief inline) and Apply (window.Levers)), campaigns that are on but not delivering
   (Pause it, Ignore), campaigns that don't aim at sales (one reason, then quiet), and one quiet line of what waits elsewhere.
   Styles: screens/today.css (prefix td- and ov-). */
(() => {
  "use strict";
  const { h, fmt, dates } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/></svg>';
  const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  const REFRESH = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/></svg>';
  const qs = (r) => `from=${encodeURIComponent(r.from)}&to=${encodeURIComponent(r.to)}`;
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const html = (s) => h("span", { html: s, style: { display: "contents" } });
  const profitOf = (d) => (ok(d.gross_profit) && ok(d.spend) ? d.gross_profit - d.spend : null);

  /** "BL - TOF - Diwali Sale - Foundation campaign - 24/10" -> {name: "Diwali Sale - Foundation campaign", stage: "TOF"} */
  function parseName(full) {
    let raw = String(full || "").trim();
    let stage = null;
    const leadStage = raw.match(/^(TOF|MOF|BOF)\s*[-–—_]\s*/i);
    if (leadStage) { stage = leadStage[1].toUpperCase(); raw = raw.slice(leadStage[0].length); }
    const parts = raw.split(/\s+[-–—]\s+/);
    if (!stage && parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) { stage = parts[1].toUpperCase(); parts.splice(0, 2); }
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) parts.pop();
    return { name: parts.join(" - ") || full, stage };
  }
  const ago = (iso) => {
    const t = Date.parse(iso); if (!Number.isFinite(t)) return "";
    const m = Math.max(0, Math.round((Date.now() - t) / 60000));
    if (m < 2) return "just now";
    if (m < 60) return `${m} min ago`;
    if (m < 48 * 60) return `${Math.round(m / 60)} h ago`;
    return `${Math.round(m / 1440)} days ago`;
  };
  const metricFmt = (m) => (m === "cpa" ? (v) => fmt.inr(v) : (v) => fmt.roas(v, { exact: true }));
  const btn = (label, onClick, cls = "line") => h("button", { type: "button", class: ["btn", "sm", cls], onclick: onClick }, label);

  /* ------------------------------------------------------------------ the headline tiles */
  /* Every tile the Overview can show. The person picks up to MAX and reorders them via K.takeaway's direct
     drag-and-drop or "Edit metrics" drawer; saved in prefs.metrics.overview. Missing numbers are skipped. */
  const MAX = 12;
  const DEFAULT = ["ad_revenue", "spend", "gp_ads", "pa", "orders", "roas", "poas"];
  const REV_MODE_KEY = "aib-meta-rev-mode";
  const getRevMode = () => {
    try {
      const st = window.UI && window.UI.store;
      if (st && st.get) return st.get(REV_MODE_KEY, "platform") === "overall" ? "overall" : "platform";
      return localStorage.getItem(REV_MODE_KEY) === "overall" ? "overall" : "platform";
    } catch (e) {
      return "platform";
    }
  };
  const setRevMode = (mode) => {
    const clean = mode === "overall" ? "overall" : "platform";
    try {
      const st = window.UI && window.UI.store;
      if (st && st.set) st.set(REV_MODE_KEY, clean);
      else localStorage.setItem(REV_MODE_KEY, clean);
    } catch (e) { /* noop */ }
    return clean;
  };
  const pct2 = (v) => (+v).toFixed(2) + "%";
  const pct1 = (v) => (+v).toFixed(1) + "%";
  const storeSpark = (S, key) => (S && S.some((d) => ok(d[key])) ? S.map((d) => (ok(d[key]) ? d[key] : null)) : undefined);
  const CATALOG = [
    { id: "ad_revenue", name: "Revenue", note: "Sales Meta says its ads brought in", group: "Core", make: (x) => (
      x.mode === "overall"
        ? (ok(x.st.revenue) && {
            label: K.label("Store Revenue", "Total store revenue across all channels in these dates. [[store-sales]]"),
            num: x.st.revenue, fmt: (v) => fmt.inr(v), delta: x.sc.revenue,
            sub: ok(x.k.revenue) ? `Overall store sales (${fmt.inr(x.k.revenue)} Meta)` : "Overall store sales",
            spark: storeSpark(x.S, "store_revenue"),
          })
        : {
            label: K.label("Revenue", "Sales Meta credits to its ads, in these days. [[revenue]]"), num: x.k.revenue, fmt: (v) => fmt.inr(v),
            delta: x.c.revenue, sub: ok(x.st.revenue) ? `${fmt.inr(x.st.revenue)} store` : null, spark: x.S.map((d) => d.revenue),
          }
    ) },
    { id: "spend", name: "Ad spend", note: "What Meta charged", group: "Core", make: (x) => ({
      label: K.term("spend"), num: x.k.spend, fmt: (v) => fmt.inr(v), delta: x.c.spend, good: "none", spark: x.S.map((d) => d.spend) }) },
    { id: "gp_ads", name: "Gross profit", note: "Gross profit on the sales from ads", group: "Profit", make: (x) => (
      x.mode === "overall"
        ? (ok(x.st.gross_profit) && !x.hidden && {
            label: K.label("Store Gross profit", "Total store gross profit after product, shipping and fees. [[gross-profit]]"),
            num: x.st.gross_profit, fmt: (v) => fmt.inr(v), delta: x.sc.gross_profit,
            sub: "Overall store margin", spark: storeSpark(x.S, "store_gross_profit"),
          })
        : (ok(x.k.gross_profit) && {
            label: K.label("Gross profit", "Ad sales minus product, shipping and fees, at the store's margin each day. [[gross-profit]]"),
            num: x.k.gross_profit, fmt: (v) => fmt.inr(v), delta: x.c.gross_profit, spark: x.S.map((d) => d.gross_profit),
          })
    ) },
    { id: "pa", name: "Profit after ads", note: "Gross profit minus ad spend", group: "Profit", make: (x) => (
      x.mode === "overall"
        ? (ok(x.storePa) && !x.hidden && {
            label: K.term("pa"), num: x.storePa, fmt: (v) => fmt.inr(v, { sign: true }),
            sub: "Store gross profit - Meta spend",
            help: "Overall store gross profit minus Meta ad spend, these days. [[profit-after-ads]]",
          })
        : (ok(x.k.profit_after_ads) && {
            label: K.term("pa"), num: x.pa, fmt: (v) => fmt.inr(v, { sign: true }), delta: x.c.profit_after_ads,
            spark: x.S.map(profitOf), help: "Gross profit on ad sales minus ad spend, these days. [[profit-after-ads]]",
          })
    ) },
    { id: "orders", name: "Orders", note: "Purchases Meta counts", group: "Core", make: (x) => (
      x.mode === "overall"
        ? (ok(x.st.orders) && {
            label: K.label("Store Orders", "Total store orders across all channels in these dates. [[orders]]"),
            num: x.st.orders, fmt: fmt.num, delta: x.sc.orders,
            sub: ok(x.k.purchases) ? `Overall store (${fmt.num(x.k.purchases)} Meta)` : "Overall store orders",
            spark: storeSpark(x.S, "store_orders"),
          })
        : {
            label: K.label("Orders", "Purchases Meta counts from its ads. [[orders]]"), num: x.k.purchases, fmt: fmt.num, delta: x.c.purchases,
            sub: ok(x.st.orders) ? `${fmt.num(x.st.orders)} store` : null, spark: x.S.map((d) => d.purchases),
          }
    ) },
    { id: "roas", name: "Meta ROAS", note: "Meta-attributed sales ÷ Meta ad spend", group: "Core", make: (x) => (
      x.mode === "overall"
        ? (ok(x.mer) && {
            label: K.term("mer"), value: fmt.roas(x.mer, { exact: true }), delta: x.sc.mer,
            sub: "store ÷ ad spend", help: "Overall store sales divided by ad spend (Blended MER). [[mer]]",
          })
        : {
            label: K.term("roas"), value: fmt.roas(x.k.roas, { exact: true }), delta: x.c.roas, sub: ok(x.be) ? `b/e ${fmt.roas(x.be, { exact: true })}` : "Meta sales ÷ spend",
            spark: x.S.map((d) => d.roas), sparkFmt: (v) => fmt.roas(v, { exact: true }),
          }
    ) },
    { id: "poas", name: "Meta POAS", note: "Gross profit on Meta sales ÷ Meta ad spend", group: "Profit", make: (x) => (
      x.mode === "overall"
        ? (ok(x.storePoas) && !x.hidden && {
            label: K.label("Store POAS", "Overall store gross profit divided by Meta ad spend. [[poas]]"),
            value: fmt.roas(x.storePoas, { exact: true }), sub: "store GP ÷ Meta spend",
          })
        : (ok(x.k.profit_roas) && !x.hidden && {
            label: K.term("poas"), value: fmt.roas(x.k.profit_roas, { exact: true }), delta: x.c.profit_roas, sub: "1.00× break-even",
            spark: x.S.map((d) => (ok(d.gross_profit) && d.spend ? d.gross_profit / d.spend : null)), sparkFmt: (v) => fmt.roas(v, { exact: true }),
          })
    ) },
    { id: "revenue", name: "Store revenue", note: "Every order in your store, from ads or not", group: "Store", make: (x) => ok(x.st.revenue) && {
      label: K.label("Store revenue", "Every order in your store these days, from ads or not. [[store-sales]]"), num: x.st.revenue,
      fmt: (v) => fmt.inr(v), delta: x.sc.revenue, spark: x.S.map((d) => d.store_revenue) } },
    { id: "gp", name: "Store gross profit", note: "Store sales minus product, shipping and other costs", group: "Profit", make: (x) => ok(x.st.gross_profit) && {
      label: K.label("Store gross profit", "Store sales minus product cost, shipping, fees and losses. Before ad spend. [[gross-profit]]"),
      num: x.st.gross_profit, fmt: (v) => fmt.inr(v), delta: x.sc.gross_profit, sub: "all store orders" } },
    { id: "mer", name: "Blended return (MER)", note: "All store sales ÷ ad spend", group: "Store", make: (x) => ok(x.st.mer) && {
      label: K.term("mer"), value: fmt.roas(x.st.mer, { exact: true }), delta: x.sc.mer, sub: "store ÷ spend" } },
    { id: "store_orders", name: "Store orders", note: "Every order in your store", group: "Store", make: (x) => ok(x.st.orders) && {
      label: "Store orders", num: x.st.orders, fmt: fmt.num, delta: x.sc.orders, spark: x.S.map((d) => d.store_orders) } },
    { id: "aov", name: "Average order value", note: "Store revenue ÷ store orders", group: "Store", make: (x) => ok(x.st.aov) && {
      label: K.term("aov"), num: x.st.aov, fmt: (v) => fmt.inr(v), delta: x.sc.aov, sub: "store" } },
    { id: "ad_aov", name: "Ad AOV", note: "Meta-attributed sales ÷ Meta-attributed orders", group: "Core", make: (x) => ok(x.k.ad_aov) && {
      label: K.label("Ad AOV", "Average order value on sales Meta credits to ads."), num: x.k.ad_aov, fmt: (v) => fmt.inr(v),
      delta: x.c.ad_aov, sub: "from ads" } },
    { id: "cpa", name: "Cost per order", note: "Ad spend ÷ orders from ads", group: "Core", make: (x) => ok(x.k.cpa) && {
      label: K.term("cpa"), value: fmt.inr(x.k.cpa), delta: x.c.cpa, good: "down" } },
    { id: "cpm", name: "Cost per 1,000 views", note: "What reach costs", group: "Traffic", make: (x) => ok(x.k.cpm) && {
      label: K.term("cpm"), value: fmt.inr(x.k.cpm), delta: x.c.cpm, good: "down" } },
    { id: "cpc", name: "Cost per click", note: "Ad spend ÷ link clicks", group: "Traffic", make: (x) => ok(x.k.cpc) && {
      label: K.term("cpc"), value: fmt.inr(x.k.cpc), delta: x.c.cpc, good: "down" } },
    { id: "ctr", name: "Link CTR", note: "Link clicks ÷ impressions", group: "Traffic", make: (x) => ok(x.k.ctr) && {
      label: K.term("ctr"), value: pct2(x.k.ctr), delta: x.c.ctr } },
    { id: "impressions", name: "Impressions", note: "Total times your ads were shown", group: "Traffic", make: (x) => ok(x.k.impressions) && {
      label: K.label("Impressions", "Total times your ads were shown across Meta placements."), num: x.k.impressions, fmt: fmt.num, delta: x.c.impressions } },
    { id: "reach", name: "Reach", note: "Unique people who saw your ads", group: "Traffic", make: (x) => ok(x.k.reach) && {
      label: K.label("Reach", "Estimated unique people who saw your ads at least once."), num: x.k.reach, fmt: fmt.num, delta: x.c.reach } },
    { id: "frequency", name: "Frequency", note: "Average times each person saw your ads", group: "Traffic", make: (x) => ok(x.k.frequency) && {
      label: K.label("Frequency", "Impressions ÷ reach. Rising frequency can signal audience fatigue."), value: (+x.k.frequency).toFixed(2) + "×",
      delta: x.c.frequency, good: "down" } },
    { id: "link_clicks", name: "Link clicks", note: "Clicks on ad links to your store", group: "Traffic", make: (x) => ok(x.k.link_clicks) && {
      label: K.label("Link clicks", "Clicks on links within your ads that led to destinations on or off Meta."), num: x.k.link_clicks, fmt: fmt.num, delta: x.c.link_clicks } },
    { id: "lpv", name: "Landing page views", note: "Clicks that loaded your landing page", group: "Funnel", make: (x) => ok(x.k.lpv) && {
      label: K.term("lpv"), num: x.k.lpv, fmt: fmt.num, delta: x.c.lpv } },
    { id: "cost_per_lpv", name: "Cost per LPV", note: "Ad spend ÷ landing page views", group: "Funnel", make: (x) => ok(x.k.cost_per_lpv) && {
      label: K.label("Cost per LPV", "What each loaded landing page view cost."), value: fmt.inr(x.k.cost_per_lpv), delta: x.c.cost_per_lpv, good: "down" } },
    { id: "atc", name: "Add to cart", note: "People who added a product to cart", group: "Funnel", make: (x) => ok(x.k.atc) && {
      label: K.term("atc"), num: x.k.atc, fmt: fmt.num, delta: x.c.atc } },
    { id: "cost_per_atc", name: "Cost per ATC", note: "Ad spend ÷ add-to-cart events", group: "Funnel", make: (x) => ok(x.k.cost_per_atc) && {
      label: K.label("Cost per ATC", "What each add-to-cart event cost."), value: fmt.inr(x.k.cost_per_atc), delta: x.c.cost_per_atc, good: "down" } },
    { id: "ic", name: "Initiate checkout", note: "People who started checkout from ads", group: "Funnel", make: (x) => ok(x.k.ic) && {
      label: K.label("Initiate checkout", "Checkout starts Meta attributes to your ads."), num: x.k.ic, fmt: fmt.num, delta: x.c.ic } },
    { id: "cvr", name: "Click → Order CVR", note: "Purchases ÷ link clicks", group: "Funnel", make: (x) => ok(x.k.cvr) && {
      label: K.label("Click → Order CVR", "Share of link clicks that turned into purchases."), value: pct2(x.k.cvr), delta: x.c.cvr } },
    { id: "lpv_cvr", name: "LPV → Order CVR", note: "Purchases ÷ landing page views", group: "Funnel", make: (x) => ok(x.k.lpv_cvr) && {
      label: K.label("LPV → Order CVR", "Share of landing page views that turned into purchases."), value: pct2(x.k.lpv_cvr), delta: x.c.lpv_cvr } },
    { id: "thumbstop", name: "Thumbstop rate (3s)", note: "3-second video views ÷ impressions", group: "Video", make: (x) => ok(x.k.thumbstop_rate) && {
      label: K.label("Thumbstop rate", "3-second video plays ÷ impressions. Measures opening hook strength."), value: pct1(x.k.thumbstop_rate),
      delta: x.c.thumbstop_rate, sub: "3s views ÷ imp" } },
    { id: "hook_hold", name: "Hook hold rate", note: "ThruPlays ÷ 3-second video views", group: "Video", make: (x) => ok(x.k.hook_hold_rate) && {
      label: K.label("Hook hold rate", "ThruPlays ÷ 3-second video views. Measures how well video keeps viewers watching."), value: pct1(x.k.hook_hold_rate),
      delta: x.c.hook_hold_rate, sub: "ThruPlays ÷ 3s" } },
  ];

  const reqDates = (r) => (r && r.live && r.asked ? { from: r.asked.from, to: r.asked.to } : { from: r.from, to: r.to });

  function rangeBar(ctx, t, live) {
    const rd = reqDates(ctx.range || {});
    const metaText = rd.from && rd.to
      ? (rd.from === rd.to
          ? (t && t.today_only ? `Live · ${fmt.date(rd.from, { year: true })}` : fmt.date(rd.from, { year: true }))
          : `${fmt.range(rd.from, rd.to)} (${dates.days(rd.from, rd.to)}d)`)
      : null;
    const refreshedAt = (t && t.today_live_as_of) || (live && live.snapshot && live.snapshot.as_of) || null;
    return K.quickRangeBar(ctx, { metaText, refreshedAt });
  }

  function overviewHeadline(t, ov, liveMode, revMode) {
    const waiting = +(ov && ov.waiting) || 0;
    const overall = revMode === "overall";
    const title = liveMode
      ? (overall ? "Today's overall store" : "Today's performance")
      : (overall ? "Overall store summary" : "Performance summary");
    return { text: title, action: waiting ? { label: `${waiting} waiting`, href: "#actions" } : null };
  }

  function isTooEarlyToday(t) {
    if (!t || !t.today_only || !t.kpis) return false;
    const hour = parseInt(String(t.today_live_as_of || "").slice(11, 13), 10);
    const spend = +t.kpis.spend || 0;
    const purchases = +t.kpis.purchases || 0;
    if (purchases === 0 && ((Number.isFinite(hour) && hour < 10) || spend < 1500)) return true;
    if (Number.isFinite(hour) && hour < 6 && spend < 3000) return true;
    return false;
  }

  function header(t, tools, ov, liveMode, revMode = getRevMode()) {
    // Migrate any saved legacy merged "return" tile into separate "roas" and "poas" tiles seamlessly.
    try {
      const saved = K.prefs && K.prefs.get && K.prefs.get("metrics.overview");
      if (Array.isArray(saved) && saved.includes("return")) {
        const next = [];
        for (const id of saved) {
          for (const repl of (id === "return" ? ["roas", "poas"] : [id])) {
            if (!next.includes(repl)) next.push(repl);
          }
        }
        K.prefs.set && K.prefs.set("metrics.overview", next.slice(0, MAX));
      }
    } catch (e) { /* noop */ }
    const k = t.kpis || {}, c = t.change || {}, S = t.series || [], be = t.breakeven_roas, lab = S.map((d) => d.date);
    const st = t.store || {}, sc = st.change || {};
    const pa = ok(k.profit_after_ads) ? +k.profit_after_ads : null, gap = ok(be) && ok(k.roas) && be ? k.roas / be - 1 : null;
    const storePa = ok(st.gross_profit) && ok(k.spend) ? (+st.gross_profit - +k.spend) : null;
    const mer = ok(st.mer) ? +st.mer : (ok(st.revenue) && ok(k.spend) && +k.spend > 0 ? +st.revenue / +k.spend : null);
    const storePoas = ok(st.gross_profit) && ok(k.spend) && +k.spend > 0 ? +st.gross_profit / +k.spend : null;
    const early = isTooEarlyToday(t);
    const x = { k, c, S, be, st, sc, pa, storePa, mer, storePoas, mode: revMode, hidden: !!t.money_hidden };
    const resolvedCatalog = CATALOG.map((m) => {
      const spec = m.make(x);
      return {
        id: m.id,
        name: m.name,
        note: m.note,
        group: m.group,
        available: Boolean(spec),
        make: () => (spec ? { id: "td-" + m.id, labels: lab, ...spec } : null),
      };
    });
    const headline = overviewHeadline(t, ov, liveMode, revMode);
    const baseOpts = {
      headline,
      metricsKey: "overview",
      catalog: resolvedCatalog,
      defaults: DEFAULT,
      max: MAX,
      editLabel: "Edit metrics",
      tools,
    };
    if (t.money_hidden && !ok(k.profit_after_ads)) {
      const node = K.takeaway({ ...baseOpts, verdict: "neutral", status: "Profit hidden by the owner",
        notes: (t.alerts || []).map((a) => a.text).filter((y) => !/break-even|profit/i.test(y)) });
      node.classList.add("td-tiles");
      return node;
    }
    const overallMode = revMode === "overall";
    const activePa = overallMode && storePa !== null ? storePa : pa;
    const verdict = early ? "neutral" : activePa === null ? "neutral" : activePa < 0 ? "bad" : (!overallMode && gap !== null && gap < 0) ? "attention" : "good";
    const status = early ? "Too early to judge"
      : (overallMode && storePa !== null)
        ? (storePa < 0 ? "Store loss after Meta ads" : storePa > 0 ? "Store profit after Meta ads" : "Break-even")
      : gap !== null ? `${Math.round(Math.abs(gap) * 100)}% ${gap < 0 ? "below" : "above"} break-even`
      : activePa === null ? (liveMode ? "Live today" : "Profit unavailable")
      : activePa < 0 ? "Estimated loss" : activePa > 0 ? "Estimated profit" : "Break-even";
    const say = early ? `Meta purchases lag 2-4h early in the day, so ${fmt.currency() === "INR" ? "Rs 0" : fmt.inr(0)} sales right after start is normal.`
      : (overallMode && storePa !== null)
        ? (liveMode
            ? `Today's overall store gross profit minus Meta spend: ${fmt.inr(storePa, { sign: true })} est.`
            : `Overall store gross profit minus Meta spend: ${fmt.inr(storePa, { sign: true })} over ${S.length} day${S.length === 1 ? "" : "s"}.`)
      : pa === null ? "Profit needs Meta sales and store cost data."
      : liveMode ? `Today's live ad numbers (${fmt.inr(pa, { sign: true })} est. after ads at store margin).`
      : `Estimated profit after ads: ${fmt.inr(pa, { sign: true })} over ${S.length} day${S.length === 1 ? "" : "s"}.`;
    const node = K.takeaway({
      ...baseOpts,
      verdict,
      status,
      say,
      notes: (t.alerts || []).map((a) => a.text).filter((y) => !/under break-even/i.test(y)),
    });
    node.classList.add("td-tiles");
    return node;
  }

  /* ------------------------------------------------------------------ Founder Business Pulse (only when brand.founder_mode) */
  function founderPulseCard(fd, scopeLabel) {
    if (!fd || fd.enabled === false || !fd.headline) return null;
    const H = fd.headline || {};
    const rto = H.rto_rate || {};
    const ni = +H.net_income || 0, cam = +H.contribution_after_marketing || 0;
    const cac = ok(H.cac_meta) ? +H.cac_meta : null, beCac = ok(H.breakeven_cac) ? +H.breakeven_cac : null;
    const cacOk = cac !== null && beCac !== null ? cac <= beCac : null;
    const tiles = [
      { label: "Net income", value: fmt.inr(ni, { sign: true }), tone: ni >= 0 ? "pos" : "neg",
        sub: ok(H.net_income_if_weight_disputes_refunded) && ok(H.weight_disputes) && +H.weight_disputes > 0
          ? `${fmt.inr(H.net_income_if_weight_disputes_refunded, { sign: true })} if disputes back` : `${fmt.num(H.orders_real || 0)} real orders` },
      { label: "Profit after ads", value: fmt.inr(cam, { sign: true }), tone: cam >= 0 ? "pos" : "neg",
        sub: "before fixed costs" },
      { label: "Real Meta CAC", value: cac !== null ? fmt.inr(cac) : "—", tone: cacOk === null ? null : cacOk ? "pos" : "neg",
        sub: beCac !== null ? `b/e ${fmt.inr(beCac)} (${fmt.roas(H.breakeven_roas, { exact: true })})` : "Meta spend ÷ real orders" },
      { label: "RTO (COD · prepaid)", value: `${fmt.pct(rto.cod)} · ${fmt.pct(rto.prepaid)}`, tone: null,
        sub: ok(H.orders_open) && +H.orders_open > 0 ? `${fmt.num(H.orders_open)} orders on road` : "finished orders" },
      { label: "COD with courier", value: ok(H.cod_receivable) ? fmt.inr(H.cod_receivable) : "—", tone: null,
        sub: ok(H.cash) ? `cash est. ${fmt.inr(H.cash)}` : "delivered, awaiting payout" },
    ];
    const grid = h("div", { class: "td-fp-grid" }, tiles.map((x) => h("div", { class: "td-fp-cell" },
      h("span", { class: "td-fp-l" }, x.label),
      h("b", { class: ["td-fp-v", "num", x.tone && ("is-" + x.tone)] }, x.value),
      h("small", { class: "td-fp-s num" }, x.sub))));
    const links = h("div", { class: "td-fp-links" },
      h("a", { class: "btn line sm", href: "#founder/pl" }, "P&L"),
      h("a", { class: "btn line sm", href: "#founder/unit" }, "Unit economics"),
      h("a", { class: "btn line sm", href: "#founder/orders" }, "Orders"),
      h("a", { class: "btn line sm", href: "#founder/cogs" }, "COGS"));
    return K.card({
      id: "ov-founder",
      title: "Business pulse",
      sub: scopeLabel || null,
      span: 12,
      cls: "td-fp",
      help: "Real store ledger after GST, COGS, shipping, RTO, fees, ads and fixed costs.",
      tools: [links],
      body: grid,
    });
  }

  /* ------------------------------------------------------------------ today so far: a live, read-only snapshot (the Today date pick) */
  function liveState(ctx, first, onDone) {
    const L = { data: first, box: null, editSlot: null, onState: null, timer: null, be: null, moneyHidden: false };
    L.running = () => !!(L.data && L.data.state === "running");
    const poll = () => { clearTimeout(L.timer); L.timer = setTimeout(async () => {
      try {
        L.data = await ctx.api("/api/today/live");
        if (L.running()) return poll();
        L.onState && L.onState(false); drawLive(L);
        UI.toast(L.data.state === "failed" ? "Could not read today: " + (L.data.message || "") : "Live Meta campaigns & today's numbers synced.", L.data.state === "failed" ? "err" : "ok");
        if (L.data.state !== "failed" && onDone) onDone();
      } catch (e) { L.onState && L.onState(false); }
    }, 2000); };
    L.start = async ({ quiet = false } = {}) => {
      if (L.running()) return;
      try {
        L.data = await ctx.api("/api/today/live", { method: "POST", body: {} });
        L.onState && L.onState(L.running()); drawLive(L);
        if (L.running()) { if (!quiet) UI.toast("Syncing live Meta campaigns & today's numbers…"); poll(); }
        else if (L.data.state === "failed" && !quiet) UI.toast(L.data.message || "Could not read today.", "err");
      } catch (e) { if (!quiet) UI.toast(e.message, "err"); }
    };
    if (L.running()) poll();
    return L;
  }
  function liveBlock(L) {
    const ref = h("button", { type: "button", class: "btn line sm td-ref", disabled: L.running() || null }, html(REFRESH), h("span", null, L.running() ? "Refreshing…" : "Refresh"));
    K.tip(ref, "Pull today’s numbers from Meta (read only).");
    ref.addEventListener("click", () => L.start());
    L.onState = (busy) => { ref.disabled = busy || null; ref.lastChild.textContent = busy ? "Refreshing…" : "Refresh"; };
    L.earlyPill = h("span", { class: "pill hold td-early-pill", hidden: true }, "Too early to judge");
    K.tip(L.earlyPill, "Meta purchases lag 2–4h early in the day, so ₹0 sales right after midnight is normal. [[attribution]]");
    L.asOf = h("span", { class: "td-asof num" });
    L.editSlot = h("span", { class: "td-edit-slot" });
    L.box = h("div");
    const sec = h("section", { class: "card td-live", "aria-label": "Today so far" },
      h("header", { class: "card-h" }, h("h2", null, "Today so far"), K.help("Account totals for today from Meta, read live. Campaign and ad rows are read a few seconds apart, so the top numbers are the account total. The rest of the screen shows whole days."), L.earlyPill, L.asOf, L.editSlot, ref), L.box);
    drawLive(L);
    return sec;
  }
  function isTooEarly(s) {
    if (!s || !s.meta) return false;
    const m = s.meta;
    const hour = parseInt(String(s.as_of || "").slice(11, 13), 10);
    const spend = +m.spend || 0;
    const purchases = +m.purchases || 0;
    if (purchases === 0 && ((Number.isFinite(hour) && hour < 10) || spend < 1500)) return true;
    if (Number.isFinite(hour) && hour < 6 && spend < 3000) return true;
    return false;
  }
  function drawLive(L) {
    if (!L.box) return;
    const d = L.data || {}, s = d.fresh ? d.snapshot : null;
    L.box.replaceChildren();
    if (L.editSlot) L.editSlot.replaceChildren();
    if (L.asOf) L.asOf.textContent = s ? `Meta · updated ${String(s.as_of || "").slice(11, 16)}` : "";
    const early = isTooEarly(s);
    if (L.earlyPill) L.earlyPill.hidden = !early;
    if (!s) {
      K.emptyState(L.box, { art: "calm", title: L.running() ? "Reading today's numbers from Meta…" : "Not read yet today",
        hint: d.state === "failed" && d.message ? d.message : null, action: L.running() ? null : { label: "Refresh today", onClick: () => L.start() } });
      return;
    }
    const m = s.meta || {}, st = s.store;
    const liveCpa = ok(m.cpa) ? +m.cpa : (ok(m.spend) && +m.purchases > 0 ? +m.spend / +m.purchases : null);
    const liveCpm = ok(m.cpm) ? +m.cpm : (ok(m.spend) && +m.impressions > 0 ? (+m.spend * 1000) / +m.impressions : null);
    const liveCpc = ok(m.cpc) ? +m.cpc : (ok(m.spend) && +m.link_clicks > 0 ? +m.spend / +m.link_clicks : null);
    const liveCtr = ok(m.ctr) ? +m.ctr : (+m.impressions > 0 && ok(m.link_clicks) ? (+m.link_clicks * 100) / +m.impressions : null);
    const liveCvr = ok(m.cvr) ? +m.cvr : (+m.link_clicks > 0 && ok(m.purchases) ? (+m.purchases * 100) / +m.link_clicks : null);
    const liveAov = ok(m.aov) ? +m.aov : (+m.purchases > 0 && ok(m.revenue) ? +m.revenue / +m.purchases : null);
    const storeAov = st && +st.orders > 0 && ok(st.revenue) ? +st.revenue / +st.orders : null;
    const liveMer = st && ok(st.revenue) && +m.spend > 0 ? +st.revenue / +m.spend : null;

    const liveCatalog = [
      { id: "spend", name: "Spend", note: "Account total Meta has charged so far today", group: "Core", make: () => ({
        id: "lv-spend", label: K.term("spend"), value: fmt.inr(m.spend), sub: early ? "Day just started" : "account total" }) },
      { id: "rev", name: "Revenue", note: "Account total ad-attributed sales Meta reports today", group: "Core", make: () => ({
        id: "lv-rev", label: "Revenue", value: early && !(+m.revenue > 0) ? "—" : fmt.inr(m.revenue), sub: early ? "Lags 2–4h" : "account total" }) },
      { id: "roas", name: "Meta ROAS", note: "Meta-attributed sales ÷ Meta ad spend today", group: "Core", make: () => ({
        id: "lv-roas", label: K.term("roas"), value: early ? "—" : ok(m.roas) ? fmt.roas(m.roas, { exact: true }) : "—", sub: early ? "Too early" : null }) },
      { id: "orders", name: "Orders", note: "Account total purchases Meta counts today", group: "Core", make: () => ({
        id: "lv-orders", label: "Orders", value: early && !(+m.purchases > 0) ? "—" : fmt.num(m.purchases), sub: early ? "Early read" : "account total" }) },
      { id: "store", name: "Store revenue", note: "Every order in your store today", group: "Store", make: () => ({
        id: "lv-store", label: "Store revenue", value: st ? fmt.inr(st.revenue) : "—", sub: st ? `${fmt.num(st.orders)} orders` : "Loads overnight" }) },
      { id: "cpa", name: "Cost per order (CPA)", note: "Today's spend ÷ Meta purchases", group: "Efficiency", make: () => (
        early ? { id: "lv-cpa", label: K.term("cpa"), value: "—", sub: "Too early" }
          : ok(liveCpa) ? { id: "lv-cpa", label: K.term("cpa"), value: fmt.inr(liveCpa) } : null) },
      { id: "cpm", name: "Cost per 1,000 views (CPM)", note: "What reach is costing today", group: "Traffic", make: () => (
        ok(liveCpm) ? { id: "lv-cpm", label: K.term("cpm"), value: fmt.inr(liveCpm) } : null) },
      { id: "cpc", name: "Cost per link click (CPC)", note: "Today's spend ÷ link clicks", group: "Traffic", make: () => (
        ok(liveCpc) ? { id: "lv-cpc", label: K.term("cpc"), value: fmt.inr(liveCpc) } : null) },
      { id: "ctr", name: "Link CTR", note: "Today's link clicks ÷ impressions", group: "Traffic", make: () => (
        ok(liveCtr) ? { id: "lv-ctr", label: K.term("ctr"), value: pct2(liveCtr) } : null) },
      { id: "cvr", name: "Click → Order CVR", note: "Today's purchases ÷ link clicks", group: "Funnel", make: () => (
        early ? { id: "lv-cvr", label: "Click → Order CVR", value: "—", sub: "Too early" }
          : ok(liveCvr) ? { id: "lv-cvr", label: "Click → Order CVR", value: pct2(liveCvr) } : null) },
      { id: "aov", name: "Meta AOV", note: "Today's ad revenue ÷ ad purchases", group: "Core", make: () => (
        early ? { id: "lv-aov", label: "Meta AOV", value: "—", sub: "Too early" }
          : ok(liveAov) ? { id: "lv-aov", label: "Meta AOV", value: fmt.inr(liveAov) } : null) },
      { id: "impressions", name: "Impressions", note: "Times your ads were shown today", group: "Traffic", make: () => (
        ok(m.impressions) ? { id: "lv-impressions", label: "Impressions", value: fmt.num(m.impressions) } : null) },
      { id: "clicks", name: "Link clicks", note: "Ad link clicks today", group: "Traffic", make: () => (
        ok(m.link_clicks) ? { id: "lv-clicks", label: "Link clicks", value: fmt.num(m.link_clicks) } : null) },
      { id: "store_orders", name: "Store orders", note: "Every order placed in your store today", group: "Store", make: () => (
        st && ok(st.orders) ? { id: "lv-store_orders", label: "Store orders", value: fmt.num(st.orders) } : null) },
      { id: "store_aov", name: "Store AOV", note: "Today's store revenue ÷ store orders", group: "Store", make: () => (
        ok(storeAov) ? { id: "lv-store_aov", label: "Store AOV", value: fmt.inr(storeAov) } : null) },
      { id: "mer", name: "Blended MER (today)", note: "Today's store revenue ÷ ad spend", group: "Efficiency", make: () => (
        ok(liveMer) ? { id: "lv-mer", label: K.term("mer"), value: fmt.roas(liveMer, { exact: true }), sub: "store ÷ spend" } : null) },
    ];
    if (!L.moneyHidden) {
      liveCatalog.push({
        id: "poas",
        name: "Meta POAS (est.)",
        note: "Estimated gross profit on Meta sales ÷ Meta ad spend today",
        group: "Profit",
        make: () => {
          if (!ok(L.be) || !(+L.be > 0) || !(+m.spend > 0)) return null;
          const gp = (ok(m.revenue) ? +m.revenue : 0) / +L.be;
          return {
            id: "lv-poas",
            label: K.term("poas"),
            value: early ? "—" : fmt.roas(gp / +m.spend, { exact: true }),
            sub: early ? "Too early" : "1.00× break-even",
          };
        },
      });
      liveCatalog.push({
        id: "est_pa",
        name: "Est. profit after ads",
        note: "Ad sales at store break-even margin minus today's spend",
        group: "Profit",
        make: () => {
          if (!ok(L.be) || !(+L.be > 0) || !(+m.spend > 0)) return null;
          const est = ((ok(m.revenue) ? +m.revenue : 0) / +L.be) - (+m.spend);
          return {
            id: "lv-est_pa",
            label: "Est. profit after ads",
            value: early ? "—" : fmt.inr(est, { sign: true }),
            sub: early ? "Too early" : "at store margin",
          };
        },
      });
    }

    const strip = K.metricStrip({
      key: "today_live",
      title: "Today so far metrics",
      sub: "Drag to rearrange or add/remove live metrics for today. Saved automatically.",
      catalog: liveCatalog,
      defaults: ["spend", "rev", "roas", "orders", "store"],
      max: 10,
      cols: 5,
    });
    if (L.editSlot) L.editSlot.replaceChildren(strip.editBtn);
    L.box.append(strip.el);
  }

  /* ------------------------------------------------------------------ the goal line and its sheet */
  const GOALS = ["gp_after_ads", "revenue", "roas", "new_customers"];
  function goalLine(ov, ctx, redraw) {
    const g = ov.goal || {}, f = g.floors || {};
    const extra = ok(f.max_budget_step_pct) ? `budget steps up to ${+f.max_budget_step_pct}%` : null;
    const second = (g.order || []).slice(1, 3).map((id) => (g.labels || {})[id] || id).join(", then ");
    const line = h("div", { class: "ov-goal" },
      h("span", { class: "ov-goal-k" }, "Goal"),
      h("span", { class: "ov-goal-t" }, [g.mode_line, extra].filter(Boolean).join(", ")),
      K.help({ title: "The goal", body: `Every ranking and lever follows it.${second ? ` After the first goal: ${second}.` : ""}`, more: "goal" }),
      h("button", { type: "button", class: "btn text sm ov-goal-b", onclick: () => goalSheet(ov, ctx, redraw) }, "Change"));
    return line;
  }
  function goalSheet(ov, ctx, redraw) {
    const g = ov.goal || {}, L = g.labels || {}, f = g.floors || {}, d = g.defaults || {};
    const order = (g.order || GOALS).slice();
    const sel = [0, 1, 2].map((i) => h("select", { class: "field", "aria-label": ["First", "Second", "Third"][i] + " priority" },
      GOALS.map((id) => h("option", { value: id, selected: order[i] === id || null }, L[id] || id))));
    sel.forEach((s, i) => s.addEventListener("change", () => {   // a pick takes the place of the one it moved: no repeats
      const was = order[i], now = s.value, j = order.indexOf(now);
      order[j] = was; order[i] = now;
      sel.forEach((x, k) => { x.value = order[k]; });
    }));
    const num = (v, o) => h("input", { class: "field", type: "number", inputmode: "decimal", value: ok(v) ? v : "", ...o });
    const minRoas = num(f.min_roas, { step: "0.1", min: "0", placeholder: ok(d.min_roas) ? String(d.min_roas) : "none", "aria-label": "Lowest ROAS" });
    const maxLoss = num(f.max_daily_loss, { step: "500", min: "0", placeholder: "none", "aria-label": "Most loss a day" });
    const step = num(f.max_budget_step_pct, { step: "1", min: "1", max: "20", placeholder: ok(d.max_budget_step_pct) ? String(d.max_budget_step_pct) : "20", "aria-label": "Largest budget step" });
    const row = (label, el, tipText) => h("label", { class: "ov-gs-row" }, h("span", null, label, tipText ? K.help(tipText) : null), el);
    UI.modal({ title: "Goal", body: (el) => el.append(h("div", { class: "ov-gs" },
      h("p", { class: "ov-gs-h" }, "Priorities", K.help({ body: "What the agent chases first, second and third.", more: "priorities" })),
      row("First", sel[0]), row("Second", sel[1]), row("Third", sel[2]),
      h("p", { class: "ov-gs-h" }, "Floors", K.help({ body: "Limits that hold while chasing the first goal. Empty means none.", more: "floors" })),
      row("Lowest ROAS", minRoas), row("Most loss a day (₹)", maxLoss), row("Largest budget step (%)", step, "At most 20%: the hard rule."))),
      actions: [{ label: "Cancel", kind: "text" }, { label: "Save", kind: "primary", onClick: async () => {
        const val = (x) => (x.value.trim() === "" ? null : +x.value);
        await ctx.api("/api/desk/goal", { method: "POST", body: { order, floors: { min_roas: val(minRoas), max_daily_loss: val(maxLoss), max_budget_step_pct: val(step) } } });
        UI.toast("Goal saved. Rankings follow it now.", "ok");
        redraw();
      } }] });
  }

  /* ------------------------------------------------------------------ live campaigns */
  /* a 14-day line of the goal metric with its target as a dashed line; hover works like UI.charts.spark */
  function trendSvg(vals, target, days, f, label) {
    const W = 112, H = 28, pad = 3, v = vals.map((x) => (ok(x) ? +x : null)), pts = v.map((y, i) => [i, y]).filter((p) => p[1] !== null);
    if (pts.length < 2) return `<svg class="spark ov-spark" viewBox="0 0 ${W} ${H}" role="img" aria-label="Not enough days to draw a trend"></svg>`;
    let lo = Math.min(...pts.map((p) => p[1]), ok(target) ? +target : Infinity), hi = Math.max(...pts.map((p) => p[1]), ok(target) ? +target : -Infinity);
    if (hi === lo) { hi += 1; lo -= 1; }
    const X = (i) => (i / (v.length - 1)) * W, Y = (y) => pad + (1 - (y - lo) / (hi - lo)) * (H - pad * 2);
    let d = "", pen = false;
    v.forEach((y, i) => { if (y === null) { pen = false; return; } d += (pen ? "L" : "M") + X(i).toFixed(1) + " " + Y(y).toFixed(1); pen = true; });
    const [lx, ly] = [X(pts[pts.length - 1][0]), Y(pts[pts.length - 1][1])];
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    const texts = v.map((y) => (y === null ? "no spend" : f(y)));
    return `<svg class="spark ov-spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(label)}" data-t="${esc(JSON.stringify(texts))}" data-l="${esc(JSON.stringify(days))}">` +
      (ok(target) ? `<line class="ov-tgt" x1="0" x2="${W}" y1="${Y(+target).toFixed(1)}" y2="${Y(+target).toFixed(1)}" vector-effect="non-scaling-stroke"/>` : "") +
      `<path class="ln" d="${d}" style="stroke:var(--violet)"/><line class="hair" x1="0" x2="0" y1="0" y2="${H}" style="display:none"/>` +
      `<path class="end" d="M${lx.toFixed(1)} ${ly.toFixed(1)}h0" style="stroke:var(--violet);stroke-width:5;stroke-linecap:round" vector-effect="non-scaling-stroke"/></svg>`;
  }

  function leverNode(lv, unit, pending) {
    if (!lv) return h("span", { class: "ov-lv muted" }, pending ? "Working out…" : "Hold: nothing to change yet");
    const e = ok(lv.effect_week_inr) ? +lv.effect_week_inr : 0;
    const eff = e ? h("b", { class: "ov-eff num" }, `${fmt.inr(e, { sign: true })}/wk`) : null;
    if (eff) K.tip(eff, { body: e > 0 ? `About this much more ${unit || "return"} a week. An estimate, not a forecast.`
      : `About this much less ${unit || "return"} a week, the price of holding the floor. An estimate.`, more: "effect-per-week" });
    return h("span", { class: "ov-lv" }, h("span", { class: "ov-lv-t" }, lv.text), eff);
  }

  function campCard(c, ov, ctx, redraw) {
    const n = parseName(c.name), f = metricFmt(c.metric), lab = ov.metric_label || "ROAS";
    const under = ok(c.value) && ok(c.target) ? (c.metric === "cpa" ? c.value > c.target : c.value < c.target) : null;
    const struct = [c.budget_level, ok(c.daily_budget) ? `${fmt.inr(c.daily_budget)}/day` : null].filter(Boolean).join(" · ");
    const structEl = h("small", { class: "ov-st" }, struct || "Budget unknown");
    K.tip(structEl, { body: `${c.budget_level === "ABO" ? "Budget set on each ad set" : c.budget_level === "CBO" ? "One budget for the whole campaign" : "Budget type unknown"}${ok(c.live_adsets) ? `; ${c.live_adsets} ad set${c.live_adsets === 1 ? "" : "s"} and ${c.live_ads} ad${c.live_ads === 1 ? "" : "s"} on` : ""}.`, more: "cbo-abo" });
    const stage = n.stage ? h("span", { class: "ov-stage" }, n.stage) : null;
    if (stage) K.tip(stage, { body: { TOF: "Top of funnel: reaching new people.", MOF: "Middle of funnel: people who engaged.", BOF: "Bottom of funnel: people close to buying." }[n.stage], more: "funnel-stage" });
    const pctOfTarget = ok(c.value) && ok(c.target) && +c.target > 0
      ? Math.max(0, Math.min(100, (c.metric === "cpa" ? +c.target / Math.max(1, +c.value) : +c.value / (+c.target * 1.25)) * 100))
      : null;
    const barEl = pctOfTarget !== null
      ? h("span", { class: "ov-bar", "aria-hidden": "true" },
          h("i", { class: under ? "dn" : "up", style: { width: Math.max(4, pctOfTarget).toFixed(0) + "%" } }),
          h("b", { class: "ov-bar-mk", style: { left: c.metric === "cpa" ? "100%" : "80%" } }))
      : null;
    if (barEl) K.tip(barEl, `${f(c.value)} vs ${ov.target_label || "target"} ${f(c.target)}. [[break-even-roas]]`);
    const mv = h("dd", { class: "num" }, under === null ? null : h("span", { class: ["ov-ar", under ? "dn" : "up"], "aria-label": under ? "under target" : "at or over target" }, under ? "▼" : "▲"), ok(c.value) ? f(c.value) : "—",
      ok(c.target) ? h("small", null, `${ov.target_label || "target"} ${f(c.target)}`) : null, barEl);
    const st = c.stance || {};
    const doing = h("span", { class: ["ov-doing", "t-" + (st.tone || "neutral")] }, h("i", { "aria-hidden": "true" }), st.href ? h("a", { href: st.href }, st.text) : st.text);
    if (st.detail) K.tip(doing, { body: st.detail, more: "stance" });
    const lever = h("span", { class: "ov-next" }, h("span", { class: "ov-k" }, "Top lever"), leverNode(c.top_lever, ov.effect_unit, c.lever_pending));
    const x = h("div", { class: "ov-x", hidden: true });
    let open = null;
    const aBtn = btn("Why", () => toggle("brief")), pBtn = btn("Levers", () => toggle("apply"), "primary");
    K.tip(aBtn, "Short breakdown of what works and what leaks. [[inline-brief]]");
    K.tip(pBtn, "Review and apply changes — nothing hits Meta until you confirm. [[levers]]");
    aBtn.setAttribute("aria-expanded", "false"); pBtn.setAttribute("aria-expanded", "false");
    function toggle(kind) {
      if (open === kind) { open = null; x.hidden = true; x.replaceChildren(); }
      else { open = kind; x.hidden = false; kind === "brief" ? drawBrief(x, c, ov, ctx) : drawApply(x, c, ov, ctx, redraw); }
      aBtn.setAttribute("aria-expanded", String(open === "brief")); pBtn.setAttribute("aria-expanded", String(open === "apply"));
      aBtn.classList.toggle("on", open === "brief");
    }
    const winRange = ov && ov.window && ov.window.from && ov.window.to ? ov.window : null;
    const isTodayWin = winRange && winRange.from === winRange.to && c.metrics_source === "today_live";
    const spLabel = isTodayWin ? "Spend (today)" : "Spend";
    const revLabel = isTodayWin ? "Revenue (today)" : "Revenue";
    const card = h("article", { class: "ov-c", dataset: { id: c.id } },
      h("div", { class: "ov-c-top" },
        h("div", { class: "ov-nm" }, h("div", { class: "ov-nm-1" }, stage, h("b", { title: c.name }, n.name)), structEl),
        h("dl", { class: "ov-nums" },
          h("div", null, h("dt", null, spLabel), h("dd", { class: "num" }, fmt.inr(c.spend))),
          h("div", null, h("dt", null, revLabel), h("dd", { class: "num" }, fmt.inr(c.revenue))),
          h("div", null, h("dt", null, K.term(c.metric === "poas" ? "poas" : c.metric === "cpa" ? "cpa" : "roas")), mv)),
        h("div", { class: "ov-tr" }, html(trendSvg(c.trend || [], c.target, ov.trend_days || [], f, `${n.name}: ${lab} by day, last 14 days`)), h("small", null, c.launched_today ? "New today" : "14d trend"))),
      h("div", { class: "ov-c-bot" },
        h("span", { class: "ov-now" }, h("span", { class: "ov-k" }, "Stance"), doing),
        lever,
        h("span", { class: "ov-btns" }, aBtn, pBtn)),
      x);
    card._lever = (lv) => { c.top_lever = lv; c.lever_pending = false; lever.lastChild.replaceWith(leverNode(lv, ov.effect_unit, false)); };
    card.addEventListener("pointerenter", () => { if (!card._pre) { card._pre = ctx.api(`/api/desk/brief?id=${encodeURIComponent(c.id)}`).catch(() => null); } }, { once: true });
    return card;
  }

  async function drawBrief(x, c, ov, ctx) {
    x.replaceChildren(h("div", { class: "ov-x-h" }, h("b", null, "Brief"), K.help({ body: "3 to 5 lines from the numbers: what works, what doesn't, what to do.", more: "inline-brief" })),
      h("p", { class: "muted ov-load" }, "Reading the numbers…"));
    let b = null;
    try { b = await ctx.api(`/api/desk/brief?id=${encodeURIComponent(c.id)}`); }
    catch (e) { x.lastChild.textContent = "Could not read the brief: " + e.message; return; }
    if (!x.isConnected || x.hidden) return;
    const list = h("ul", { class: "ov-lines" }, (b.lines || []).map((l) => h("li", null, l)));
    const tools = h("div", { class: "ov-x-tools" },
      h("a", { class: "btn line sm", href: `#analysis/${encodeURIComponent(c.id)}` }, "Full analysis", html(ARROW)));
    if (ov.has && ov.has.explain) {
      const ai = btn("Explain with AI", async () => {
        ai.disabled = true; ai.textContent = "Writing…";
        try {
          const r = await ctx.api("/api/desk/explain", { method: "POST", body: { scope: c.id, kind: "brief" } });
          const text = r && (r.text || r.prose || r.summary || (Array.isArray(r.lines) ? r.lines.join(" ") : ""));
          if (!text) { ai.disabled = false; ai.textContent = "Explain with AI"; UI.toast((r && r.error) || "The AI gave no text. Try again later.", "err"); return; }
          list.replaceWith(h("p", { class: "ov-prose" }, text));
          ai.remove();
          tools.append(h("small", { class: "muted" }, "Written by AI from these numbers"));
        } catch (e) {
          if (/404|no desk route/i.test(e.message)) { ai.remove(); return; }
          ai.disabled = false; ai.textContent = "Explain with AI"; UI.toast(e.message, "err");
        }
      });
      K.tip(ai, { body: "Rewrites the brief as plain prose. It adds no numbers.", more: "explain-ai" });
      tools.append(ai);
    }
    if (b.early) tools.append(h("small", { class: "muted" }, "Early read: few purchases so far"));
    x.replaceChildren(x.firstChild, list, tools);
  }

  async function drawApply(x, c, ov, ctx, redraw) {
    const head = h("div", { class: "ov-x-h" }, h("b", null, "Levers"), K.help({ body: "Pick what to change. Nothing changes in Meta until you confirm.", more: "levers" }));
    const box = h("div", { class: "ov-lev" });
    x.replaceChildren(head, box);
    if (window.Levers && typeof window.Levers.mount === "function") {
      window.Levers.mount(box, { campaignId: c.id, onApplied: () => redraw() });
      return;
    }
    box.append(h("p", { class: "muted ov-load" }, "Reading the levers…"));   // the levers screen is not loaded: the top ones, read only
    let rows = [];
    try {
      const d = await ctx.api(`/api/desk/levers?id=${encodeURIComponent(c.id)}`);
      rows = (d && d.levers || []).map((lv) => ({ text: `${lv.verb || lv.kind} ${lv.target_name || ""}`.trim(), eff: lv.effect_week_inr }));
    } catch (e) {
      try {
        const b = await ctx.api(`/api/desk/brief?id=${encodeURIComponent(c.id)}`);
        rows = (b && b.top_levers || []).map((lv) => ({ text: `${({ pause: "Pause", restart: "Turn on", budget: "Set budget on", exclude_placement: "Exclude", shift_budget: "Move budget to", test: "Test" })[lv.kind] || lv.kind} ${lv.name}`, eff: lv.effect_week_inr }));
      } catch (e2) { rows = []; }
    }
    box.replaceChildren(
      rows.length ? h("ul", { class: "ov-lines" }, rows.slice(0, 5).map((r) => h("li", null, r.text,
        ok(r.eff) && +r.eff ? h("span", { class: "muted num" }, ` · ${fmt.inr(r.eff, { sign: true })} a week`) : null)))
        : h("p", { class: "muted" }, "No levers for this campaign yet."),
      h("div", { class: "ov-x-tools" }, h("a", { class: "btn line sm", href: `#analysis/${encodeURIComponent(c.id)}` }, "Open in Analysis", html(ARROW))));
  }

  function spendMixStrip(live) {
    let win = 0, lose = 0, other = 0;
    for (const c of live) {
      const sp = +c.spend || 0;
      if (!sp) continue;
      if (ok(c.value) && ok(c.target)) {
        const under = c.metric === "cpa" ? c.value > c.target : c.value < c.target;
        under ? (lose += sp) : (win += sp);
      } else { other += sp; }
    }
    const tot = win + lose + other;
    if (!tot) return null;
    const pWin = (win / tot) * 100, pLose = (lose / tot) * 100, pOth = (other / tot) * 100;
    const el = h("div", { class: "ov-mix", role: "img", "aria-label": `${Math.round(pWin)}% of live spend on target, ${Math.round(pLose)}% below target` },
      h("div", { class: "ov-mix-bar" },
        win > 0 ? h("i", { class: "pos", style: { width: pWin.toFixed(1) + "%" } }) : null,
        lose > 0 ? h("i", { class: "neg", style: { width: pLose.toFixed(1) + "%" } }) : null,
        other > 0 ? h("i", { class: "oth", style: { width: pOth.toFixed(1) + "%" } }) : null),
      h("div", { class: "ov-mix-leg num" },
        h("span", null, h("i", { class: "pos" }), `${Math.round(pWin)}% on target`, win > 0 ? ` (${fmt.inr(win)})` : ""),
        h("span", null, h("i", { class: "neg" }), `${Math.round(pLose)}% below target`, lose > 0 ? ` (${fmt.inr(lose)})` : "")));
    K.tip(el, "Share of live campaign spend above vs below your target floor. [[break-even-roas]]");
    return el;
  }

  function liveCard(ov, ctx, redraw) {
    const live = (ov.campaigns && ov.campaigns.live) || [];
    const src = ov.status_source === "meta_live" ? "Meta" : "last pull";
    const fresh = h("span", { class: "ov-fresh" }, `${src}${ov.status_as_of ? " · " + ago(ov.status_as_of) : ""}`);
    K.tip(fresh, { body: "Live status from Meta on each pull and Refresh.", more: "live-campaigns" });
    const list = h("div", { class: "ov-list" });
    const cards = live.map((c) => campCard(c, ov, ctx, redraw));
    const mix = spendMixStrip(live);
    if (mix) list.append(mix);
    if (cards.length) list.append(...cards);
    else K.emptyState(list, { art: "calm", title: "No live sales campaigns", hint: "No active campaign spent in the last 7 days." });
    const card = K.card({ id: "ov-live", title: `Live campaigns${live.length ? ` (${live.length})` : ""}`, span: 12, cls: "ov-livecard",
      help: { body: "Active in Meta with spend in the last 7 days. Sales campaigns only.", more: "live-campaigns" },
      tools: [fresh], body: list });
    card._cards = cards;
    return card;
  }

  /* ------------------------------------------------------------------ on but not delivering, not sales */
  function ndCard(ov, ctx, redraw) {
    const items = (ov.campaigns && ov.campaigns.not_delivering) || [];
    if (!items.length) return null;
    const list = h("ul", { class: "ov-rows" }, items.map((c) => {
      const n = parseName(c.name);
      const pause = btn("Pause it", () => UI.modal({ title: `Pause ${n.name}?`,
        body: (el) => el.append(h("p", null, `It is on but has not spent since ${c.last_spend_date ? fmt.date(c.last_spend_date) : "a while"}. Pausing stops it starting again by surprise. You can turn it back on any time.`)),
        actions: [{ label: "Cancel", kind: "text" }, { label: "Pause it", kind: "primary", onClick: async () => {
          const r = await ctx.api("/api/controls", { method: "POST", body: { level: "campaign", entity_id: c.id, action: "pause", why: "On but not delivering" } });
          UI.toast((r && r.result) || "Pause sent.", "ok");
          redraw();
        } }] }));
      const ign = btn("Ignore", async () => {
        try { await ctx.api("/api/desk/ignore", { method: "POST", body: { id: c.id, days: 30 } }); UI.toast("Hidden for 30 days.", "ok"); redraw(); }
        catch (e) { UI.toast(e.message, "err"); }
      }, "text");
      K.tip(ign, "Hide it here for 30 days. It stays on in Meta.");
      return h("li", null, h("span", { class: "ov-rn" }, h("b", { title: c.name }, n.name),
        h("small", null, [c.budget_level && ok(c.daily_budget) ? `${c.budget_level} ${fmt.inr(c.daily_budget)}/day` : null,
          c.last_spend_date ? `last spend ${fmt.date(c.last_spend_date)}` : "never spent"].filter(Boolean).join(" · "))),
      h("span", { class: "ov-btns" }, pause, ign));
    }));
    return K.card({ id: "ov-nd", title: `On but not delivering (${items.length})`, span: 12, cls: "ov-small",
      help: { body: "Switched on in Meta, but no spend in the last 7 days.", more: "not-delivering" }, body: list });
  }

  function nsCard(ov, ctx, redraw) {
    const items = (ov.campaigns && ov.campaigns.non_sales) || [];
    if (!items.length) return null;
    const input = h("input", { class: "field ov-why", type: "text", maxlength: "300", placeholder: "Why are they running?", "aria-label": "Why are they running?" });
    const save = btn("Save", async () => {
      if (!input.value.trim()) { input.focus(); return; }
      try { await ctx.api("/api/desk/non-sales", { method: "POST", body: { ids: items.map((c) => c.id), reason: input.value.trim() } }); UI.toast("Saved. They stay quiet now.", "ok"); redraw(); }
      catch (e) { UI.toast(e.message, "err"); }
    });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") save.click(); });
    const names = h("small", { class: "ov-ns-n" }, items.map((c) => parseName(c.name).name).join(" · "));
    return K.card({ id: "ov-ns", title: `${items.length} campaign${items.length === 1 ? " doesn't" : "s don't"} aim at sales`, span: 12, cls: "ov-small",
      help: { body: "Traffic, awareness or engagement campaigns. They don't count toward the goal.", more: "non-sales-campaigns" },
      body: h("div", { class: "ov-ns" }, names, h("div", { class: "ov-ns-f" }, input, save)) });
  }

  /* ------------------------------------------------------------------ below the fold: what waits elsewhere */
  function moreLine(ov, imp, vrCount) {
    const n = +ov.waiting || 0, table = imp && imp.headline ? +imp.headline.total_per_month || 0 : 0, vr = +vrCount || 0;
    if (!n && !table && !vr) return null;
    return h("nav", { class: "ov-more", "aria-label": "Waiting elsewhere" },
      n ? h("a", { href: "#actions" }, h("b", { class: "num" }, String(n)), ` approval${n === 1 ? "" : "s"} waiting`, html(ARROW)) : null,
      table ? h("a", { href: "#actions" }, h("b", { class: "num" }, fmt.inr(table)), " a month on the table", html(ARROW)) : null,
      vr ? h("a", { href: "#valuerules" }, h("b", { class: "num" }, String(vr)), ` value rule set${vr === 1 ? "" : "s"} ready`, html(ARROW)) : null);
  }

  /* ------------------------------------------------------------------ render */
  async function render(el, ctx) {
    K.skeleton(el, "dashboard");
    // Every metric on Overview (including Founder Business Pulse) dynamically follows the exact picked date range.
    const r = reqDates(ctx.range || {});
    const liveMode = !!(ctx.range && (ctx.range.preset === "today" || (ctx.range.live && r.from === r.to)));
    const isMax = !!(ctx.range && ctx.range.preset === "max");
    const isFounder = !!(ctx.brand && ctx.brand.founder_mode && !window.UI.moneyHidden);
    const tok = (el._ovTok = (el._ovTok || 0) + 1);
    const founderQs = isFounder && !isMax && r.from && r.to ? `?start=${encodeURIComponent(r.from)}&end=${encodeURIComponent(r.to)}` : "";
    const [t, ov, live, fd] = await Promise.all([
      ctx.api(`/api/today?${qs(r)}`).catch(() => null),
      ctx.api(`/api/desk/overview?${qs(r)}`).catch((e) => ({ error: e.message })),
      liveMode ? ctx.api("/api/today/live").catch(() => null) : null,
      isFounder ? ctx.api(`/api/desk/founder${founderQs}`).catch(() => null) : null,
    ]);
    // Secondary non-blocking reads (simulator impact & value rules count)
    const impP = (ctx.impact ? ctx.impact() : ctx.api("/api/impact")).catch(() => null);
    const vrP = ctx.api("/api/desk/value-rules").catch(() => null);
    el.replaceChildren();
    el.classList.add("td2");
    K.pageInfo({ body: "Am I making money, and what do I do to each live campaign? Every metric follows the date range.", more: "overview" });
    const redraw = () => render(el, ctx);

    // Quick 1-click timeframe selector + Facebook-style Last Refreshed & Refresh button
    el.append(rangeBar(ctx, t, live));

    // If user selected a historical day (e.g. Yesterday) not yet in the warehouse, never show another day's numbers
    const missingDay = !liveMode && ctx.range && ctx.range.missing_data && (!t || !t.kpis || !ok(t.kpis.spend));
    if (missingDay) {
      const askedLbl = r.from === r.to ? fmt.date(r.from, { year: true }) : fmt.range(r.from, r.to);
      const dataToLbl = ctx.brand && ctx.brand.data_to ? fmt.date(ctx.brand.data_to, { year: true }) : "earlier";
      el.append(h("div", { class: "ov-goal", style: { justifyContent: "space-between" } },
        h("span", null, `${askedLbl} isn't synced yet (daily data through ${dataToLbl}).`),
        h("button", { type: "button", class: "btn primary sm", onclick: () => window.UI.reconcileYesterday && window.UI.reconcileYesterday() }, `Sync ${askedLbl}`)));
    }

    // Unified top headline & customizable KPI tiles - ALWAYS reflecting the selected date range
    const cohPill = h("a", { class: "btn line sm coh-pill", href: "#coherence", hidden: true },
      h("i", { class: "coh-pill-dot", "aria-hidden": "true" }),
      h("span", null, "Coherence"));
    let revMode = getRevMode();
    const brandHubLink = h("a", {
      class: "btn line sm",
      href: "#brand-overview",
      hidden: revMode !== "overall",
      title: "Open Overall Brand Executive Hub",
    }, "Open Overall Brand Hub ->");
    let headerNode = null;
    const revSeg = K.seg(
      [
        { value: "platform", label: "Meta attributed" },
        { value: "overall", label: "Overall store" },
      ],
      revMode,
      (next) => {
        revMode = setRevMode(next);
        brandHubLink.hidden = revMode !== "overall";
        if (headerNode && headerNode.isConnected && t && t.series && t.series.length) {
          const updated = header(t, liveTools, ov, liveMode, revMode);
          headerNode.replaceWith(updated);
          headerNode = updated;
        }
      },
      { small: true, label: "Revenue attribution mode" }
    );
    const liveTools = [revSeg.el, brandHubLink, cohPill];

    if (t && t.series && t.series.length) {
      headerNode = header(t, liveTools, ov, liveMode, revMode);
      el.append(headerNode);
    } else if (liveMode) {
      const L = liveState(ctx, live, redraw);
      L.be = t && ok(t.breakeven_roas) ? +t.breakeven_roas : null;
      L.moneyHidden = !!(t && t.money_hidden) || !!window.UI.moneyHidden;
      const lb = liveBlock(L);
      const qbar = el.querySelector(".k-qbar, .td-qbar");
      if (qbar) {
        const meta = qbar.querySelector(".k-qbar-meta");
        for (const node of liveTools) meta ? qbar.insertBefore(node, meta) : qbar.append(node);
      }
      el.append(lb);
    } else {
      const qbar = el.querySelector(".k-qbar, .td-qbar");
      if (qbar) {
        const meta = qbar.querySelector(".k-qbar-meta");
        for (const node of liveTools) meta ? qbar.insertBefore(node, meta) : qbar.append(node);
      }
      el.append(K.card({ id: "ov-none", title: "No ad days in these dates", span: 12, body: (b) => K.emptyState(b, { art: "chart", title: "No ad days in this range",
        hint: t && t.data_to ? `Warehouse daily reports run through ${fmt.date(t.data_to, { year: true })}.` : null,
        action: { label: "Show last 30 days", onClick: () => (window.UI.setRange ? window.UI.setRange("30d") : location.reload()) } }) }));
    }

    // Non-blocking Coherence Pill hydration
    ctx.api("/api/desk/coherence/summary").then((sum) => {
      if (!el.isConnected || el._ovTok !== tok) return;
      const c = sum && sum.coherence;
      if (!c) return;
      const open = Number(c.open_mismatches || 0);
      const crit = Number(c.critical_flags || 0);
      const sc = c.overall_score;
      const lbl = c.audited && sc != null
        ? `Coherence ${sc}% · ${open ? `${open} mismatch${open === 1 ? "" : "es"}` : "Aligned"} →`
        : "Coherence · Audit funnel →";
      const tone = !c.audited ? "" : (crit > 0 || sc < 60 ? "is-bad" : (open > 0 || sc < 80 ? "is-warn" : "is-good"));
      cohPill.className = ["btn", "line", "sm", "coh-pill", tone].filter(Boolean).join(" ");
      cohPill.lastChild.textContent = lbl;
      cohPill.title = "Inspect Ad <-> Targeting <-> Landing Page coherence";
      cohPill.hidden = false;
    }).catch(() => {});

    if (ov && !ov.error) el.append(goalLine(ov, ctx, redraw));
    if (!ov || ov.error) {
      el.append(K.card({ id: "ov-live", title: "Live campaigns", span: 12, body: (b) => K.emptyState(b, { art: "plug", title: "Couldn't load the campaigns", hint: ov && ov.error }) }));
      return;
    }
    const lc = liveCard(ov, ctx, redraw);
    const founderLabel = founderQs
      ? (r.from === r.to ? fmt.date(r.from, { year: true }) : fmt.range(r.from, r.to))
      : (fd && fd.range && fd.range.start ? `since ${fmt.date(fd.range.start, { year: true })}` : "all time");
    const fpCard = isFounder ? founderPulseCard(fd, founderLabel) : null;
    K.layout(el, "overview", [fpCard, lc, ndCard(ov, ctx, redraw), nsCard(ov, ctx, redraw)].filter(Boolean));

    let curImp = null, curVr = 0;
    let more = moreLine(ov, null, 0);
    if (more) el.append(more);
    const updateMore = () => {
      if (!el.isConnected || el._ovTok !== tok) return;
      const next = moreLine(ov, curImp, curVr);
      if (!next) return;
      if (more && more.isConnected) more.replaceWith(next); else el.append(next);
      more = next;
    };
    impP.then((imp) => { curImp = imp; updateMore(); });
    vrP.then((vr) => { curVr = ((vr && vr.adsets) || []).filter((a) => (a.rules || []).length).length; updateMore(); });

    // levers that need a full analysis arrive after first paint (this also warms each campaign's brief for Analyse)
    const pending = ov.campaigns.live.filter((c) => c.lever_pending).map((c) => c.id);
    if (pending.length) {
      ctx.api(`/api/desk/overview/levers?ids=${encodeURIComponent(pending.join(","))}`).then((res) => {
        for (const card of lc._cards) { const id = card.dataset.id; if (res && res.levers && id in res.levers) card._lever(res.levers[id]); }
      }).catch(() => { for (const card of lc._cards) if (pending.includes(card.dataset.id)) card._lever(null); });
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "today", label: "Meta Overview", icon: ICON, render, dates: true, keywords: "home today overview meta ads live campaigns",
    about: "Am I making money on Meta, and what do I do to each live campaign?" });
})();
