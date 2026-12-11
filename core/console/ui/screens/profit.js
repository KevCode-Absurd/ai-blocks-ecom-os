/* Profit: which campaigns make money after ads, and where is the profit and loss? An analytics view (Linear direction,
   28 Nov): the metric header (profit after ads, ROAS, spend, gross profit, what the losers lost; one status label), then
   cards the person can move or hide: profit and loss by size (bubble scatter: spend vs ROAS, bubble = |profit|, quadrants
   at break-even and median spend; campaigns, or ad sets over 7 days), the ROAS distribution (histogram with mean, median
   and break-even), a weekday x week heatmap of daily profit, spend by profitable vs losing campaigns (donut), the profit
   waterfall, the spread of each campaign's daily profit (box plots), the campaign rows, Meta vs store and the funnel.
   A campaign opens its detail in a side drawer (#profit/<campaign_id> opens one directly). Reads /api/profit, and
   /api/ads for the ad-set views (optional). Styles: the Profit section of app.css plus screens/profit.css (prefix pfx-). */
(() => {
  "use strict";
  const { h, s: svgEl, fmt, charts, info, icons, hover, tip, campaignColor, dates } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><ellipse cx="9" cy="17.5" rx="5.5" ry="2.2"/><path d="M3.5 17.5v-3c0 1.2 2.5 2.2 5.5 2.2s5.5-1 5.5-2.2v3"/><path d="M3.5 14.5v-3c0 1.2 2.5 2.2 5.5 2.2s5.5-1 5.5-2.2v3"/><ellipse cx="9" cy="11.5" rx="5.5" ry="2.2"/><path d="M15.5 8.5 20 4M16.5 4H20v3.5"/></svg>';
  const SORT = '<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M5 8 1 2h8z"/></svg>';
  const html = (s) => h("span", { html: s, style: { display: "contents" } });
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const TIER = { POAS_EXACT: ["Exact costs", "pos", "Profit uses the real cost of every product sold."],
    POAS_ESTIMATED: ["Estimated costs", "warn", "Profit uses category margins, not exact product costs. Add SKU costs for exact profit."],
    ROAS_MER_FALLBACK: ["No costs yet", "neg", "No product costs yet, so profit is a rough guess. Add SKU costs in Costs."] };
  const STAGE = { TOF: "New buyers", MOF: "Warm buyers", BOF: "Retarget" };
  const WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  // keep the owner's choices while they move between screens
  const st = { view: "all", sort: "spend", dir: -1, days: "all", size: "campaign", sizeViz: "auto", dist: null };

  /** "BL - TOF - Diwali Sale - Foundation campaign - 24/10" -> {name: "Diwali Sale - Foundation campaign", stage: "TOF", made: "24/10"} */
  function parseName(full) {
    const parts = String(full || "").split(/\s+[-–—�]\s+/);
    let stage = null, made = null;
    if (parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) { stage = parts[1].toUpperCase(); parts.splice(0, 2); }
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) made = parts.pop();
    return { name: parts.join(" - ") || full, stage, made };
  }
  const median = (a) => { const v = a.filter(ok).map(Number).sort((x, y) => x - y); if (!v.length) return null; const m = (v.length - 1) / 2; return (v[Math.floor(m)] + v[Math.ceil(m)]) / 2; };

  /* ------------------------------------------------------------------ facts and the metric header */
  /** every campaign's day profit and spend added up, one point per day of the range */
  function accountDays(d) {
    const by = new Map();
    for (const c of d.campaigns || []) for (const x of c.daily || []) {
      const o = by.get(x.date) || { date: x.date, spend: 0, profit: 0 };
      o.spend += +x.spend || 0; o.profit += +x.profit || 0; by.set(x.date, o);
    }
    return [...by.values()].sort((a, b) => (a.date < b.date ? -1 : 1));
  }
  function facts(d) {
    const T = d.totals || {}, be = d.breakeven_roas, C = d.campaigns || [];
    const losers = C.filter((c) => c.profit_after_ads < 0), winners = C.filter((c) => c.profit_after_ads > 0);
    const noSaleC = C.filter((c) => !(c.purchases > 0));
    return { T, be, C, losers, winners, noSaleC,
      lost: losers.reduce((a, c) => a + c.profit_after_ads, 0), noSale: noSaleC.reduce((a, c) => a + (c.spend || 0), 0),
      pa: +T.profit_after_ads || 0, gap: ok(be) && ok(T.roas) && be ? T.roas / be - 1 : null,
      drag: losers.slice().sort((a, b) => a.profit_after_ads - b.profit_after_ads)[0],
      star: winners.slice().sort((a, b) => b.profit_after_ads - a.profit_after_ads)[0],
      tier: TIER[d.margin_tier] || [String(d.margin_tier || "Unknown costs").toLowerCase().replace(/_/g, " "), "hold", "How profit is costed for this brand."] };
  }
  function profitHeadline(d, F, days, pick) {
    if (!F.C.length) return { text: "Campaign profitability" };
    return {
      text: "Campaign profitability",
      action: F.drag ? { label: "Inspect worst", onClick: () => pick(F.drag) }
        : F.star ? { label: "Inspect top", onClick: () => pick(F.star) } : null,
    };
  }
  function header(d, pick) {
    const F = facts(d), days = accountDays(d), lab = days.map((x) => x.date);
    const T = F.T;
    const spend = ok(T.spend) ? +T.spend : null;
    const rev = ok(T.purchase_value) ? +T.purchase_value : null;
    const buys = ok(T.purchases) ? +T.purchases : null;
    const gp = ok(T.gross_profit) ? +T.gross_profit : null;
    const impr = ok(T.impressions) ? +T.impressions : null;
    const clicks = ok(T.link_clicks) ? +T.link_clicks : null;
    const lpv = ok(T.landing_page_views) ? +T.landing_page_views : null;
    const catalog = [
      { id: "pa", name: "Profit after ads", group: "Profit", note: "Gross profit on Meta sales minus ad spend",
        make: () => ({ id: "pf-pa", label: K.term("pa"), num: F.pa, fmt: (v) => fmt.inr(v, { sign: true }), sub: days.length === 1 ? fmt.date(days[0].date) : `${days.length} days`, spark: days.map((x) => x.profit), labels: lab, sparkFmt: (v) => fmt.inr(v, { sign: true }) }) },
      { id: "roas", name: "ROAS", group: "Return", note: "Sales Meta credits ÷ ad spend",
        make: () => ({ id: "pf-roas", label: K.term("roas"), value: fmt.roas(T.roas, { exact: true }), sub: ok(F.be) ? `b/e ${fmt.roas(F.be, { exact: true })}` : null,
          help: `Sales Meta credits ÷ ad spend. Below break-even (${fmt.roas(F.be, { exact: true })}) the gross profit does not cover the ads.` }) },
      { id: "spend", name: "Ad spend", group: "Spend", note: "Total ad spend across campaigns in range",
        make: () => ({ id: "pf-spend", label: K.term("spend"), num: T.spend, fmt: (v) => fmt.inr(v), sub: `${fmt.num(T.purchases)} orders`, spark: days.map((x) => x.spend), labels: lab }) },
      { id: "gp", name: "Gross profit", group: "Profit", note: "Gross profit on Meta sales before ad spend",
        make: () => ({ id: "pf-gp", label: K.term("gp"), num: T.gross_profit, fmt: (v) => fmt.inr(v), sub: `on ${fmt.inr(T.purchase_value)}` }) },
      { id: "lost", name: "Lost by losers", group: "Profit", note: "Combined loss from campaigns under break-even",
        make: () => ({ id: "pf-lost", label: "Lost by losers", value: fmt.inr(F.lost, { sign: true }), sub: `${F.losers.length}/${F.C.length} campaigns`,
          help: "What the campaigns whose gross profit did not cover their spend lost, added up." }) },
      { id: "poas", name: "POAS", group: "Return", note: "Gross profit per ₹1 of ad spend",
        make: () => (gp !== null && spend !== null && spend > 0 ? { id: "pf-poas", label: K.term("poas"), value: fmt.roas(gp / spend, { exact: true }), sub: "1.00× break-even",
          help: "Gross profit ÷ ad spend. Above 1× the ads pay for themselves." } : null) },
      { id: "revenue", name: "Meta revenue", group: "Sales", note: "Sales Meta credits to ads in this range",
        make: () => (rev !== null ? { id: "pf-rev", label: "Meta revenue", num: rev, fmt: (v) => fmt.inr(v), sub: buys !== null ? `${fmt.num(buys)} orders` : null,
          help: "Total purchase value Meta attributes to campaigns in this date range." } : null) },
      { id: "orders", name: "Meta orders", group: "Sales", note: "Purchases Meta attributes to ads",
        make: () => (buys !== null ? { id: "pf-orders", label: "Meta orders", num: buys, fmt: fmt.num, sub: spend !== null && buys > 0 ? `${fmt.inr(spend / buys)} CPA` : null,
          help: "Total purchases Meta credits to campaigns in this date range." } : null) },
      { id: "cpa", name: "Cost per order", group: "Efficiency", note: "Ad spend ÷ Meta orders",
        make: () => (spend !== null && buys !== null && buys > 0 ? { id: "pf-cpa", label: K.term("cpa"), num: spend / buys, fmt: (v) => fmt.inr(v), sub: `${fmt.num(buys)} orders`,
          help: "Average ad spend per Meta-attributed purchase." } : null) },
      { id: "aov", name: "Meta AOV", group: "Sales", note: "Average order value on Meta-attributed sales",
        make: () => (rev !== null && buys !== null && buys > 0 ? { id: "pf-aov", label: K.term("aov"), num: rev / buys, fmt: (v) => fmt.inr(v), sub: "Meta orders",
          help: "Meta revenue ÷ Meta orders." } : null) },
      { id: "margin", name: "Gross margin %", group: "Profit", note: "Gross profit as a share of Meta revenue",
        make: () => (gp !== null && rev !== null && rev > 0 ? { id: "pf-margin", label: "Gross margin", value: fmt.pct(gp / rev), sub: ok(F.be) ? `b/e ${fmt.roas(F.be, { exact: true })}` : "of Meta sales",
          help: "Gross profit ÷ Meta revenue: share of sales left after product, shipping, fees and returns, before ad spend." } : null) },
      { id: "winners", name: "Profitable campaigns", group: "Campaigns", note: "Campaigns making money after ads out of all spending",
        make: () => (F.C.length ? { id: "pf-win", label: "Profitable", value: `${F.winners.length}/${F.C.length}`, sub: F.noSaleC.length ? `${F.noSaleC.length} no sale` : `${F.losers.length} losing`,
          help: "Campaigns with positive profit after ads out of every campaign that spent in this range." } : null) },
      { id: "cpm", name: "CPM", group: "Funnel", note: "Cost per 1,000 ad impressions",
        make: () => (impr !== null && impr > 0 && spend !== null ? { id: "pf-cpm", label: K.term("cpm"), num: (spend * 1000) / impr, fmt: (v) => fmt.inr(v), sub: `${fmt.num(impr)} impr.`,
          help: "Ad spend × 1,000 ÷ impressions across all campaigns." } : null) },
      { id: "ctr", name: "Link CTR", group: "Funnel", note: "Share of impressions that clicked the link",
        make: () => (impr !== null && impr > 0 && clicks !== null && clicks > 0 ? { id: "pf-ctr", label: K.term("ctr"), value: fmt.pct(clicks / impr), sub: `${fmt.num(clicks)} clicks`,
          help: "Link clicks ÷ impressions across all campaigns." } : null) },
      { id: "lpv_cvr", name: "LPV → Order CVR", group: "Funnel", note: "Share of landing page views that purchased",
        make: () => (lpv !== null && lpv > 0 && buys !== null ? { id: "pf-lpv-cvr", label: "LPV → Order CVR", value: fmt.pct(buys / lpv), sub: `${fmt.num(lpv)} views`,
          help: "Meta orders ÷ landing page views across all campaigns." } : null) },
    ];
    return K.takeaway({
      headline: profitHeadline(d, F, days, pick),
      verdict: !F.C.length ? "neutral" : F.pa < 0 ? "bad" : F.gap !== null && F.gap < 0 ? "attention" : "good",
      status: !F.C.length ? "No spend" : F.gap === null ? (F.pa < 0 ? "Losing money" : "Making money") : F.gap < 0 ? `${Math.round(-F.gap * 100)}% below break-even` : `${Math.round(F.gap * 100)}% above break-even`,
      say: F.C.length ? `${F.winners.length} of ${F.C.length} campaigns make money after ads. ${F.tier[2]}` : "No campaign spent in these days.",
      notes: F.tier[1] === "pos" ? [] : [F.tier[0]],
      metricsKey: "profit",
      defaults: ["pa", "roas", "spend", "gp"],
      max: 8,
      catalog,
      action: null,
      more: { title: "How profit is worked out", body: (b) => b.append(
        h("section", { class: "dr-sec" }, h("h3", null, "Gross profit"), h("p", null, d.how || "Gross profit minus ad spend.")),
        h("section", { class: "dr-sec" }, h("h3", null, "Costs"), h("p", null, F.tier[2])),
        h("section", { class: "dr-sec" }, h("h3", null, "Break-even"), h("p", null, `Below ${fmt.roas(F.be, { exact: true })} a campaign's gross profit does not cover its ad spend.`))) },
    });
  }

  /* ------------------------------------------------------------------ profit and loss by size (bubble) */
  function adsetRows(ads, be) {
    if (!ads || !ads.rows) return [];
    return ads.rows.filter((r) => r.level === "adset" && +r.spend > 0).map((r) => {
      const profit = ok(r.poas) ? (+r.poas - 1) * +r.spend : ok(be) && ok(r.roas) && be ? (+r.roas / be - 1) * +r.spend : null;
      return { id: r.id, name: r.name, campaign_id: r.campaign_id || r.parent, spend: +r.spend, roas: ok(r.roas) ? +r.roas : 0, profit, purchases: +r.purchases || 0 };
    });
  }
  function rankedSizeList(box, pts, F, camp, pick) {
    const sortedPts = pts.slice().sort((a, b) => (a.size || 0) - (b.size || 0));
    const maxAbs = Math.max(1, ...sortedPts.map((p) => Math.abs(p.size || 0)));
    const list = h("div", { class: "pfx-rk", role: "list", "aria-label": "Ranked profit and loss" },
      sortedPts.map((p) => {
        const loss = (p.size || 0) < 0;
        const pct = Math.max(3, (Math.abs(p.size || 0) / maxAbs) * 100);
        const orders = p.c ? p.c.purchases || 0 : p.r ? p.r.purchases || 0 : 0;
        const clickable = !!p.c;
        const row = h(clickable ? "button" : "div", { type: clickable ? "button" : null, class: ["pfx-rk-r", clickable && "click"], role: "listitem",
          onclick: clickable ? () => pick(p.c) : null },
          h("div", { class: "pfx-rk-n" },
            h("b", { title: p.c ? p.c.campaign : p.label }, p.label),
            h("small", { class: "num" }, `${fmt.inr(p.x)} spend · ${fmt.num(orders)} order${orders === 1 ? "" : "s"} · ${fmt.roas(p.y, { exact: true })}${ok(F.be) ? ` (b/e ${fmt.roas(F.be, { exact: true })})` : ""}`)),
          h("div", { class: "pfx-rk-bar", "aria-hidden": "true" },
            h("span", { class: "pfx-rk-trk" }, h("i", { class: loss ? "neg" : "pos", style: { width: pct.toFixed(1) + "%" } }))),
          h("b", { class: ["pfx-rk-val", "num", loss ? "neg-t" : "pos-t"] }, fmt.inr(p.size, { sign: true })));
        return row;
      }));
    box.replaceChildren(list);
  }
  function bubbleCard(d, ads, pick) {
    const F = facts(d), box = h("div");
    const sets = adsetRows(ads, F.be);
    let vizSlot = null;
    const draw = () => {
      const camp = st.size !== "adset" || !sets.length;
      const pts = camp
        ? F.C.filter((c) => c.spend > 0).map((c) => ({ x: c.spend, y: c.roas || 0, size: c.profit_after_ads || 0, label: parseName(c.campaign).name, tone: (c.profit_after_ads || 0) < 0 ? "neg" : "pos", c,
          extra: [{ value: fmt.num(c.purchases || 0), name: "orders", color: "transparent" }] }))
        : sets.map((r) => ({ x: r.spend, y: r.roas, size: r.profit || 0, label: r.name, tone: (r.profit || 0) < 0 ? "neg" : "pos", r }));
      const useList = pts.length > 0 && pts.length < 5 && st.sizeViz !== "scatter";
      if (vizSlot) {
        vizSlot.hidden = !(pts.length > 0 && pts.length < 5);
        if (!vizSlot.hidden) {
          vizSlot.replaceChildren(K.seg([{ value: "list", label: "Ranked" }, { value: "scatter", label: "Scatter" }],
            useList ? "list" : "scatter", (v) => { st.sizeViz = v; draw(); }, { small: true, label: "Chart type" }).el);
        }
      }
      if (useList) { rankedSizeList(box, pts, F, camp, pick); return; }
      const medSpend = median(pts.map((p) => p.x));
      K.charts.bubble(box, pts, { xFmt: (v) => fmt.inr(v), yFmt: (v) => fmt.roas(v), sizeFmt: (v) => fmt.inr(v, { sign: true }), sizeLabel: camp ? "profit after ads" : "profit after ads, 7 days (est.)",
        xLabel: camp ? K.word("spend") : `${K.word("spend")}, 7 days`, yLabel: K.word("roas"), logX: true, height: 340,
        hline: ok(F.be) ? { y: F.be, label: `Break-even ${fmt.roas(F.be)}` } : null, vline: ok(medSpend) ? { x: medSpend, label: `Median ${fmt.inr(medSpend)}` } : null,
        quads: ["Small winners", "Big winners", "Small losers", "Big losers"],
        onClick: (p) => (p.c ? pick(p.c) : null), label: "Profit and loss by size: spend against ROAS, bubble size is profit or loss" });
    };
    vizSlot = h("span", { class: "pfx-viz-slot", hidden: true });
    const tools = [vizSlot, ...(sets.length ? [K.seg([{ value: "campaign", label: `Campaigns ${F.C.filter((c) => c.spend > 0).length}` }, { value: "adset", label: `Ad sets ${sets.length}` }], st.size,
      (v) => { st.size = v; st.sizeViz = "auto"; draw(); }, { small: true, label: "Level" }).el] : [])];
    const card = K.card({ id: "bubble", title: "Profit and loss by size", span: 8, hero: true, body: box, tools,
      help: "Each campaign (or 7-day ad set) by spend, ROAS and profit after ads. Click one for its detail." });
    draw();
    return card;
  }

  /* ------------------------------------------------------------------ distributions */
  function distCard(d, ads) {
    const F = facts(d), box = h("div"), sets = adsetRows(ads, F.be);
    // campaign-days: profit per ₹1 of spend each day (gross profit ÷ spend); 1.0 is break-even
    const cdays = F.C.flatMap((c) => (c.daily || []).filter((x) => +x.spend > 0).map((x) => ({ value: (+x.profit + +x.spend) / +x.spend, label: `${parseName(c.campaign).name} · ${fmt.date(x.date)}` })));
    if (!st.dist) st.dist = sets.length >= 6 ? "adset" : "cday";
    const draw = () => {
      if (st.dist === "adset" && sets.length) K.charts.hist(box, sets.map((r) => ({ value: r.roas, label: r.name })), { fmt: (v) => fmt.roas(v), xLabel: `${K.word("roas")}, 7 days`, unit: "ad sets",
        split: F.be, splitLabel: "Below break-even", marks: ok(F.be) ? [{ value: F.be, label: "b/e" }] : [], label: "ROAS across ad sets", height: 230 });
      else K.charts.hist(box, cdays, { fmt: (v) => fmt.sym() + v.toFixed(1), xLabel: fmt.cur("Gross profit per ₹1 of spend, per campaign-day"), unit: "campaign-days", split: 1, splitLabel: "Loses money",
        marks: [{ value: 1, label: "b/e" }], label: "Profit per rupee across campaign-days", height: 230 });
    };
    const tools = [K.seg([...(sets.length ? [{ value: "adset", label: "Ad sets" }] : []), { value: "cday", label: "Campaign-days" }], st.dist === "adset" && !sets.length ? "cday" : st.dist,
      (v) => { st.dist = v; draw(); }, { small: true, label: "Distribution" }).el];
    const card = K.card({ id: "dist", title: `${K.word("roas")} distribution`, span: 4, body: box, tools,
      help: "How returns spread. Solid line: mean; dashed: median; red bars sit below break-even." });
    draw();
    return card;
  }

  function heatCard(d) {
    const days = accountDays(d), box = h("div");
    const card = K.card({ id: "heat", title: "Daily profit by weekday", span: 8, body: box,
      help: "One cell per day, weeks across. Blue made money after ads, red lost it. Hover for the day." });
    if (!days.length) { K.emptyState(box, { art: "chart", title: "No days in this range" }); return card; }
    const first = dates.add(days[0].date, -dates.dow(days[0].date));
    const weeks = Math.ceil(dates.days(first, days[days.length - 1].date) / 7);
    const by = new Map(days.map((x) => [x.date, x]));
    const cols = [], values = WD.map(() => []), notes = WD.map(() => []);
    for (let w = 0; w < weeks; w++) {
      const ws = dates.add(first, w * 7); cols.push(fmt.date(ws));
      for (let k = 0; k < 7; k++) { const iso = dates.add(ws, k), x = by.get(iso); values[k].push(x ? x.profit : null); notes[k].push(x ? `${fmt.date(iso)} · ${fmt.inr(x.spend)} spend` : null); }
    }
    K.charts.heatmap(box, { rows: WD, cols, values, notes }, { fmt: (v) => fmt.inr(v, { sign: true }), rowLabel: "Weekday", label: "Profit after ads by weekday and week", name: "profit after ads" });
    return card;
  }

  function splitCard(d) {
    const F = facts(d), box = h("div");
    const win = F.C.filter((c) => (c.profit_after_ads || 0) >= 0 && c.purchases > 0), lose = F.C.filter((c) => (c.profit_after_ads || 0) < 0 && c.purchases > 0);
    const parts = [{ name: `Profit (${win.length})`, value: win.reduce((a, c) => a + (c.spend || 0), 0), color: "var(--pos)" },
      { name: `Loss (${lose.length})`, value: lose.reduce((a, c) => a + (c.spend || 0), 0), color: "var(--neg)" },
      { name: `No sale (${F.noSaleC.length})`, value: F.noSale, color: "var(--s4)" }];
    const tot = parts.reduce((a, p) => a + p.value, 0);
    const card = K.card({ id: "split", title: "Where the spend went", span: 4, body: box, help: "Ad spend split by campaigns that made money after ads, lost money, or sold nothing." });
    if (!tot) K.emptyState(box, { art: "chart", title: "No spend" });
    else K.charts.donut(box, parts, { center: fmt.pct(parts[0].value / tot).replace(/\.\d+%/, "%"), sub: "profitable", fmt: (v) => fmt.inr(v), size: 116, label: "Spend by profitable and losing campaigns" });
    return card;
  }

  function waterfallCard(d) {
    const T = d.totals || {}, box = h("div");
    const card = K.card({ id: "waterfall", title: "Profit build-up", span: 6, body: box,
      help: "From the sales Meta credits to profit after ads: product, shipping, fees and returns come off, then the ad spend." });
    if (!ok(T.purchase_value)) { K.emptyState(box, { art: "chart", title: "No sales yet" }); return card; }
    K.charts.waterfall(box, [
      { label: "Meta sales", value: T.purchase_value, total: true },
      { label: "Costs", value: -(T.purchase_value - (T.gross_profit || 0)), note: "product, shipping, fees, returns" },
      { label: "Gross profit", value: T.gross_profit, total: true },
      { label: "Ad spend", value: -(T.spend || 0) },
      { label: "After ads", value: T.profit_after_ads, total: true },
    ], { height: 240, label: "From Meta sales to profit after ads" });
    return card;
  }

  function spreadCard(d) {
    const F = facts(d), box = h("div");
    const top = F.C.filter((c) => (c.daily || []).filter((x) => +x.spend > 0).length >= 3).sort((a, b) => b.spend - a.spend).slice(0, 8);
    const card = K.card({ id: "spread", title: "Daily profit spread", span: 6, body: box,
      help: "Each row is a campaign's days. The box is the middle half, the line the median day. Right of zero made money." });
    if (!top.length) { K.emptyState(box, { art: "chart", title: "Not enough days" }); return card; }
    K.charts.box(box, top.map((c) => ({ label: parseName(c.campaign).name, values: c.daily.filter((x) => +x.spend > 0).map((x) => +x.profit) })),
      { fmt: (v) => fmt.inr(v, { sign: true }), mark: { value: 0 }, label: "Spread of daily profit after ads per campaign" });
    return card;
  }

  function mvsCard(d) {
    const ms = d.meta_vs_store || [], box = h("div");
    const metaT = ms.reduce((a, x) => a + (x.meta_revenue || 0), 0), storeT = ms.reduce((a, x) => a + (x.store_revenue || 0), 0);
    const card = K.card({ id: "mvs", title: "Meta says vs store", span: 8, body: box, sub: storeT ? `Meta claims ${fmt.pct(metaT / storeT).replace(/\.\d+%/, "%")}` : null,
      help: "Store = every order. Meta = sales it links to an ad. A wide gap means other channels sell too, or Meta misses some." });
    charts.line(box, [
      { name: "Store sales", color: "var(--c1)", area: true, points: ms.map((x) => ({ x: x.date, y: x.store_revenue })) },
      { name: "Meta says", color: "var(--c2)", points: ms.map((x) => ({ x: x.date, y: x.meta_revenue })) },
    ], { yFmt: (v) => fmt.inr(v), height: 220, label: "Store sales and Meta-credited sales by day", dualAxis: false });
    return card;
  }
  function funnelCard(d) {
    const box = h("div");
    const card = K.card({ id: "funnel", title: "Funnel", span: 4, body: box, help: "Every campaign together. Each number between bars is the share that moved on to the next step." });
    charts.funnel(box, (d.funnel || []).filter((x) => ok(x.value)), { label: "Funnel for all campaigns" });
    return card;
  }

  /* ------------------------------------------------------------------ saved views */
  const VIEWS = [
    { id: "all", label: "All campaigns", test: () => true },
    { id: "losing", label: "Losing money", test: (c) => c.profit_after_ads < 0 },
    { id: "best", label: "Best ROAS", test: (c, be) => ok(c.roas) && c.purchases > 0, top: 5 },
    { id: "live", label: "Live now", test: (c) => c.live },
  ];

  /* ------------------------------------------------------------------ a campaign's days: one column each, up for profit, down for loss */
  function lastDays(d, n = 30) {
    const out = [];
    if (!d.from || !d.to) return out;
    for (let x = d.from; x <= d.to; x = dates.add(x, 1)) out.push(x);
    return out.slice(-n);
  }
  function dayCols(c, days, mx) {
    const by = new Map((c.daily || []).map((x) => [x.date, x]));
    const step = 5, W = Math.max(step, days.length * step), H = 30, mid = H / 2;
    const up = days.filter((x) => by.get(x) && by.get(x).spend > 0 && by.get(x).profit >= 0).length;
    const live = days.filter((x) => by.get(x) && by.get(x).spend > 0).length;
    const svg = svgEl("svg", { class: "pfx-dc", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img",
      "aria-label": live ? `${up} of ${live} spending days made money` : "No spend in these days" });
    svg.append(svgEl("line", { class: "pfx-dc-z", x1: 0, x2: W, y1: mid, y2: mid }));
    days.forEach((iso, i) => {
      const x = by.get(iso);
      if (!x || !(x.spend > 0)) { svg.append(svgEl("rect", { class: "off", x: i * step + 1, y: mid - 0.5, width: step - 2, height: 1 })); return; }
      const hh = Math.max(1.2, Math.sqrt(Math.min(1, Math.abs(x.profit) / mx)) * (mid - 1)); // square root: small days stay visible
      svg.append(svgEl("rect", { class: x.profit >= 0 ? "p" : "l", x: i * step + 0.75, y: x.profit >= 0 ? mid - hh : mid, width: step - 1.5, height: hh, rx: 0.8 }));
    });
    svg.addEventListener("pointermove", (e) => {
      const r = svg.getBoundingClientRect(), i = Math.max(0, Math.min(days.length - 1, Math.floor(((e.clientX - r.left) / r.width) * days.length)));
      const x = by.get(days[i]);
      tip.show(tip.rows(fmt.date(days[i]), x && x.spend > 0
        ? [{ value: fmt.inr(x.profit, { sign: true }), name: "profit after ads", color: x.profit >= 0 ? "var(--pos)" : "var(--neg)" }, { value: fmt.inr(x.spend), name: "spend", color: "var(--line-2)" }]
        : [{ value: "no spend", color: "var(--line-2)" }]), r.left + ((i + 0.5) / days.length) * r.width, r.top);
    });
    svg.addEventListener("pointerleave", () => tip.hide());
    return svg;
  }

  /* ------------------------------------------------------------------ campaign rows */
  function rows(listEl, d, onPick, onSort) {
    const be = d.breakeven_roas;
    const view = VIEWS.find((v) => v.id === st.view) || VIEWS[0];
    let C = (d.campaigns || []).filter((c) => view.test(c, be));
    const key = { spend: (c) => c.spend || 0, profit: (c) => c.profit_after_ads || 0, roas: (c) => c.roas || 0 }[st.sort];
    C.sort((a, b) => (key(a) - key(b)) * st.dir);
    if (view.id === "best") C = C.sort((a, b) => b.roas - a.roas).slice(0, view.top);
    const all = d.campaigns || [];
    const maxSpend = Math.max(1, ...all.map((c) => c.spend || 0));
    const maxPf = Math.max(1, ...all.map((c) => Math.abs(c.profit_after_ads || 0)));
    const roasMax = Math.max(ok(be) ? be * 1.5 : 1, ...all.map((c) => c.roas || 0)) * 1.05;
    const days = lastDays(d), dset = new Set(days);
    const dayMax = Math.max(1, ...all.flatMap((c) => (c.daily || []).filter((x) => dset.has(x.date)).map((x) => Math.abs(+x.profit || 0))));
    const head = h("div", { class: "cmp-h", role: "row" },
      h("span", null, "Campaign"),
      ...[["spend", "Spend"], ["roas", "ROAS vs break-even"], ["profit", "Profit after ads"]].map(([k, l]) =>
        h("button", { type: "button", "aria-sort": st.sort === k ? (st.dir < 0 ? "descending" : "ascending") : "none",
          onclick: () => { if (st.sort === k) st.dir *= -1; else { st.sort = k; st.dir = -1; } if (onSort) onSort(); rows(listEl, d, onPick, onSort); } }, l, html(SORT))),
      h("span", { class: "pfx-dh" }, days.length === 1 ? fmt.date(days[0]) : `Last ${days.length} days`, info("One column a day: green up made money after ads, red down lost it. Same scale on every row.")),
      h("span"));
    const list = h("div", { class: "cmp-list", role: "list" });
    for (const c of C) {
      const n = parseName(c.campaign), color = campaignColor(c.campaign_id);
      const loss = ok(be) && c.roas < be, pf = c.profit_after_ads || 0;
      const row = h("button", { type: "button", class: "cmp-r", role: "listitem",
        "aria-label": `${n.name}: spend ${fmt.inr(c.spend)}, ROAS ${fmt.roas(c.roas)}, profit after ads ${fmt.inr(pf, { sign: true })}. Open details.` },
        h("span", { class: "cmp-n" }, h("i", { class: "dot", style: { background: color } }), h("b", { title: c.campaign }, n.name),
          h("small", null, n.stage ? h("span", { class: "stage" }, STAGE[n.stage] || n.stage) : null, c.live ? h("span", { class: "live" }, "Live") : h("span", { class: "live off" }, "Ended"))),
        h("span", { class: "cmp-sp" }, h("span", null, fmt.inr(c.spend)), h("i", { style: { width: Math.max(1, (c.spend / maxSpend) * 100) + "%", background: color } })),
        h("span", { class: "cmp-ro" }, h("span", { class: loss ? "neg-t" : "pos-t" }, fmt.roas(c.roas)),
          h("span", { class: "sc" }, ok(be) ? h("i", { class: "bem", style: { left: (be / roasMax) * 100 + "%" } }) : null,
            h("i", { class: "d", style: { left: Math.min(100, ((c.roas || 0) / roasMax) * 100) + "%", background: loss ? "var(--neg)" : "var(--pos)" } }))),
        h("span", { class: "cmp-pf" }, h("span", { class: "t" }, h("i", { class: pf >= 0 ? "pos" : "neg", style: { width: (Math.abs(pf) / maxPf) * 50 + "%" } })),
          h("b", { class: pf < 0 ? "neg-t" : "pos-t" }, fmt.inr(pf, { sign: true }))),
        h("span", { class: "pfx-days" }, days.length ? dayCols(c, days, dayMax) : null),
        html(icons.arrow.replace("<svg ", '<svg class="chev" ')));
      row.addEventListener("click", () => onPick(c));
      hover(row.querySelector(".cmp-ro"), () => tip.rows(n.name, [{ value: fmt.roas(c.roas, { exact: true }), name: "ROAS", color: loss ? "var(--neg)" : "var(--pos)" },
        { value: fmt.roas(be, { exact: true }), name: "break-even", color: "var(--text)", rule: true }]));
      list.append(row);
    }
    if (!C.length) {
      const e = h("div");
      UI.empty(e, { title: view.id === "losing" ? "No campaign is losing money" : "No campaigns here", hint: "Try another view or a longer date range.", icon: "empty" });
      list.append(e);
    }
    listEl.replaceChildren(head, list);
  }

  /* ------------------------------------------------------------------ campaign drawer */
  function openCampaign(c, d) {
    const n = parseName(c.campaign), be = d.breakeven_roas, T = d.totals;
    const pf = c.profit_after_ads || 0, loss = ok(be) && c.roas < be;
    const tags = [
      n.stage ? { label: STAGE[n.stage] || n.stage, kind: "signal" } : null,
      { label: c.live ? "Live" : "Ended", kind: c.live ? "pos" : "hold" },
      { label: pf >= 0 ? "Making money" : "Losing money", kind: pf >= 0 ? "pos" : "neg" },
      n.made ? { label: `Made ${n.made}`, kind: "hold" } : null,
    ].filter(Boolean);
    UI.drawer({ title: n.name, sub: `${fmt.date(c.first_day)}–${fmt.date(c.last_day)}`, tags, body(b) {
      const g = h("div");
      b.append(h("section", { class: "dr-sec dr-g" }, g,
        h("dl", { class: "kv" },
          h("dt", null, "Profit after ads"), h("dd", { class: pf < 0 ? "neg-t" : "pos-t" }, fmt.inr(pf, { sign: true })),
          h("dt", null, "Spend"), h("dd", null, fmt.inrFull(c.spend)),
          h("dt", null, "Meta says sales"), h("dd", null, fmt.inrFull(c.revenue)),
          h("dt", null, "Gross profit"), h("dd", null, fmt.inrFull(c.gross_profit)),
          h("dt", null, "Purchases"), h("dd", null, fmt.num(c.purchases)))));
      charts.gauge(g, { value: c.roas, mark: be, key: "cmp-" + c.campaign_id, label: "ROAS" });
      // insight: what would change the verdict
      const need = ok(be) && c.roas ? be / c.roas - 1 : null;
      if (ok(need)) {
        b.append(h("p", { class: ["dr-say", need > 0 ? "neg" : "pos"] },
          need > 0 ? `Needs ${Math.round(need * 100)}% more sales per ₹ to break even.` : `${Math.round(-need / (1 + need) * 100)}% above break-even.`));
      }
      if ((c.daily || []).length > 1) {
        const dc = h("div");
        b.append(h("section", { class: "dr-sec" }, h("h3", null, "Profit after ads by day"), dc));
        charts.columns(dc, c.daily.map((x) => ({ x: x.date, y: x.profit })), { name: "profit after ads", height: 160, label: `${n.name}: profit after ads by day` });
      }
      const t = (label, v, why) => h("div", { class: "tile" }, h("span", null, label, why ? info(why) : null), h("b", null, v));
      b.append(h("section", { class: "dr-sec" }, h("h3", null, "Cost of each step"),
        h("div", { class: "tiles" },
          t("CPM", fmt.inr(c.cpm), "Cost per 1,000 times your ad was shown."),
          t("Click rate", fmt.pct(c.ctr), "Link clicks ÷ times shown (CTR)."),
          t("Cost per click", fmt.inr(c.cpc)),
          t("Per landing view", fmt.inr(c.cost_per_lpv), "Cost for each person who loaded your page."),
          t("Per add to cart", fmt.inr(c.cost_per_atc)),
          t("Cart to sale", fmt.pct(c.atc_to_purchase), "Share of add-to-carts that became purchases."),
          t("Cost per sale", fmt.inr(c.cpa), "Spend ÷ purchases (CPA)."),
          t(fmt.cur("Profit per ₹1"), ok(c.profit_roas) ? fmt.sym() + (+c.profit_roas).toFixed(2) : "—", fmt.cur("Gross profit for each rupee of spend (profit ROAS).")))));
      // funnel, flagging the step that converts worst against the account
      const steps = [
        { step: "Impressions", value: c.impressions },
        { step: "Link clicks", value: ok(c.ctr) && c.impressions ? Math.round(c.ctr * c.impressions) : null },
        { step: "Landing views", value: c.lpv },
        { step: "Add to cart", value: c.add_to_cart },
        { step: "Purchase", value: c.purchases },
      ];
      const acc = { Impressions: T.impressions, "Link clicks": T.link_clicks, "Landing views": T.landing_page_views, "Add to cart": T.add_to_cart, Purchase: T.purchases };
      let flag = null, worst = 0.85;
      steps.forEach((s, i) => {
        if (!i || !ok(s.value) || !steps[i - 1].value) return;
        const mine = s.value / steps[i - 1].value, theirs = acc[steps[i - 1].step] ? acc[s.step] / acc[steps[i - 1].step] : null;
        if (theirs && mine / theirs < worst) { worst = mine / theirs; flag = i; }
      });
      const fb = h("div");
      b.append(h("section", { class: "dr-sec" }, h("h3", null, "Funnel", info("Each step as a share of the step before. The flagged step converts worst compared with the whole account.")), fb));
      charts.funnel(fb, steps.filter((s) => ok(s.value)), { flag, label: `${n.name} funnel` });
      b.append(h("p", { class: "dr-full" }, c.campaign));
    } });
  }

  /* ------------------------------------------------------------------ render */
  const reqDates = (r) => (r && r.live && r.asked ? { from: r.asked.from, to: r.asked.to } : { from: r && r.from, to: r && r.to });
  async function render(el, ctx) {
    K.skeleton(el, "dashboard");
    const [target, from, to] = ctx.params || [];
    const linkedPeriod = target && location.hash.split("/")[1] === target && from === ctx.range.asked.from && to === ctx.range.asked.to;
    if (linkedPeriod) st.days = "all";
    const rd = reqDates(ctx.range);
    const q = `from=${encodeURIComponent(rd.from)}&to=${encodeURIComponent(rd.to)}&days=${st.days}`;
    const d = await ctx.api(`/api/profit?${q}`);
    UI.campaignColor.seed((d.campaigns || []).map((c) => c.campaign_id)); // spend order: biggest campaigns get the first colours
    el.replaceChildren();
    el.classList.add("pfx");
    const pick = (c) => openCampaign(c, d);
    el.append(header(d, pick));
    if (!d.campaigns || !d.campaigns.length) {
      const e = K.card({ id: "none", title: "Campaigns" });
      K.emptyState(e.querySelector(".k-body"), { art: "search", title: "No campaign spent in these days",
        action: st.days !== "all" ? { label: "Show all days", onClick: () => { st.days = "all"; st.view = "all"; render(el, ctx); } } : null });
      el.append(e);
      return;
    }

    // the campaign rows: views, day type and sort sit in the card's head, above the rows they scope
    const listEl = h("div", { class: "cmp" });
    const counts = Object.fromEntries(VIEWS.map((v) => [v.id, v.id === "best" ? Math.min(v.top, d.campaigns.filter((c) => v.test(c)).length) : d.campaigns.filter((c) => v.test(c, d.breakeven_roas)).length]));
    if (!VIEWS.some((v) => v.id === st.view)) st.view = "all";
    const viewSeg = K.seg(VIEWS.map((v) => ({ value: v.id, label: `${v.label.replace(" campaigns", "")} ${counts[v.id]}` })), st.view,
      (v) => { st.view = v; rows(listEl, d, pick, sync); }, { small: true, label: "Saved views" });
    const daysSeg = K.seg([{ value: "all", label: "All days" }, { value: "sale", label: "Sale" }, { value: "nonsale", label: "Non-sale" }], st.days,
      (v) => { st.days = v; render(el, ctx); }, { small: true, label: "Day type" });
    const sortSeg = K.seg([{ value: "spend", label: "Spend" }, { value: "profit", label: "Profit" }, { value: "roas", label: "ROAS" }], st.sort,
      (v) => { st.sort = v; st.dir = -1; rows(listEl, d, pick, sync); }, { small: true, label: "Sort by" });
    const sync = () => sortSeg.set(st.sort);
    const camps = K.card({ id: "campaigns", title: "Campaigns", span: 12, body: listEl, cls: "pfx-camps",
      help: "Spend, ROAS against break-even, profit after ads and a column per day. Click a row for its detail.",
      tools: [viewSeg.el, daysSeg.el, sortSeg.el] });
    rows(listEl, d, pick, sync);

    const losing = (d.campaigns || []).filter((c) => (+c.profit || 0) < 0 && (+c.spend || 0) > 0)
      .sort((a, b) => (+a.profit || 0) - (+b.profit || 0));
    if (losing.length && K.nextStep) {
      const topLoss = losing[0];
      el.append(K.nextStep({
        kicker: `${losing.length} campaign${losing.length === 1 ? "" : "s"} below break-even`,
        title: `Biggest drag: ${topLoss.name}`,
        hint: `Lost ${fmt.inr(Math.abs(topLoss.profit || 0))} on ${fmt.inr(topLoss.spend || 0)} spend. Inspect its numbers or queue a pause.`,
        action: { label: "Inspect campaign", onClick: () => openCampaign(topLoss, d) },
        secondary: { label: "Open Board", href: "#board" },
      }));
    }

    K.layout(el, "profit", [camps]);

    const deepBody = h("div", { class: "pfx-deep-body" });
    let deepLoaded = false;
    const deep = h("details", { class: "mo-details pfx-deep", style: { marginTop: "16px" } },
      h("summary", null, "Deep-dive charts (8)"),
      deepBody);
    deep.addEventListener("toggle", async () => {
      if (!deep.open || deepLoaded) return;
      deepLoaded = true;
      deepBody.replaceChildren(h("p", { class: "muted", style: { padding: "12px 0" } }, "Loading deep-dive charts..."));
      const ads = await ctx.api("/api/ads").catch(() => null);
      if (!deepBody.isConnected) return;
      deepBody.replaceChildren();
      K.layout(deepBody, "profit-deep", [bubbleCard(d, ads, pick), splitCard(d), waterfallCard(d), mvsCard(d), funnelCard(d), heatCard(d), distCard(d, ads), spreadCard(d)]);
    });
    el.append(deep);

    // A campaign link opens its details. Preserve report dates for later changes to the Profit view.
    if (el.isConnected && target && location.hash.split("/")[1] === target) {
      const hit = d.campaigns.find((c) => encodeURIComponent(c.campaign_id) === target);
      if (linkedPeriod || hit) history.replaceState(null, "", linkedPeriod ? ["#profit", "", from, to].join("/") : "#profit");
      if (hit) openCampaign(hit, d);
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "profit", label: "Profit", icon: ICON, render, dates: true, keywords: "campaigns roas",
    about: "Which campaigns make money after ads and which lose it, which days pay, and how each campaign's profit is built." });
})();
