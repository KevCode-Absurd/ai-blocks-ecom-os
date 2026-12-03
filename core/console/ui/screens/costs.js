// Costs, Linear direction (28 Nov): a metric header (store gross profit a month, kept / product cost / left after ads per
// ₹100, losses switched on; one status label), then cards the person can move or hide: the ₹100 waterfall (live edit
// preview), the cost mix (donut), the losses after the sale (one crisp switch each) and the editor (products, per
// order, margins). Explanations sit behind (i) and hovers. Prefix costs-.
// Costs: where ₹100 of sales goes. The hero is a waterfall from a ₹100 sale down through tax, product cost, shipping,
// gateway fees and failed COD deliveries to what the store keeps, then ads, then what is left. Below it: what each
// product costs, the per-order costs, and margins by category. Every edit previews its effect live on the waterfall
// and on gross profit a month before you save, applies from today unless you restate from a date (with a reason),
// and is logged. API: GET /api/costs, POST /api/costs/sku, POST /api/costs/assumption; reads /api/today for the month.
// "Losses after the sale" (Per order tab): each loss (COD RTO, returns, chargebacks, refunds where the item is kept) has
// its own switch, its numbers and a why. Off means zero everywhere and hidden here (no lever, no waterfall row).
// POST /api/costs/post_purchase {loss, on} | {loss, values} | {defaults: market}.
(function () {
  const K = window.K;
  const SVGNS = "http://www.w3.org/2000/svg";
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3.5 12.2V4.5a1 1 0 0 1 1-1h7.7l8.3 8.3a1.4 1.4 0 0 1 0 2l-6.7 6.7a1.4 1.4 0 0 1-2 0z"/><circle cx="8.2" cy="8.2" r="1.6"/></svg>';
  const PAGE = 50;
  const TAB_KEY = "aib-costs-tab";

  // per-order costs: plain label, slider range, and how a change moves gross profit a month
  // m = {orders, revenue} for one month; v0/v1 old/new value; all = every assumption's current value
  const FIXED = {
    shipping_per_order: { label: "Shipping", unit: "₹", min: 0, max: 1000, step: 10, ends: ["₹0", "₹1,000"],
      gp: (m, v0, v1) => -(v1 - v0) * m.orders, note: "Change × orders a month." },
    packaging_per_order: { label: "Packaging", unit: "₹", min: 0, max: 500, step: 5, ends: ["₹0", "₹500"],
      gp: (m, v0, v1) => -(v1 - v0) * m.orders, note: "Change × orders a month." },
    gateway_fee_pct_prepaid: { label: "Gateway fee", unit: "%", min: 0, max: 5, step: 0.1, ends: ["0%", "5%"], upto: true,
      gp: (m, v0, v1) => -((v1 - v0) / 100) * m.revenue, note: "Change × store sales a month. Upper bound: it applies to prepaid orders only." },
    rto_rate_of_cod_pct: { label: "COD not delivered", unit: "%", min: 0, max: 60, step: 1, ends: ["0%", "60%"], upto: true,
      gp: (m, v0, v1, all) => -((v1 - v0) / 100) * m.orders * (all.rto_cost_per_rto_order ?? 0), note: "Change × orders × failed-delivery cost. Upper bound: it applies to COD orders only." },
    rto_cost_per_rto_order: { label: "Failed delivery cost", unit: "₹", min: 0, max: 2000, step: 10, ends: ["₹0", "₹2,000"], upto: true,
      gp: (m, v0, v1, all) => -(v1 - v0) * m.orders * ((all.rto_rate_of_cod_pct ?? 0) / 100), note: "Change × orders × COD not-delivered rate. Upper bound: COD orders only." },
    chargeback_rate_pct_prepaid: { label: "Chargebacks", unit: "%", min: 0, max: 5, step: 0.1, ends: ["0%", "5%"], gp: null, note: "" },
    chargeback_fee: { label: "Chargeback fee", unit: "₹", min: 0, max: 2000, step: 1, ends: ["₹0", "₹2,000"], gp: null, note: "" },
    refund_no_return_rate_pct: { label: "Refunds, item kept", unit: "%", min: 0, max: 10, step: 0.1, ends: ["0%", "10%"], gp: null, note: "" },
    restock_loss_pct: { label: "Returns not resold", unit: "%", min: 0, max: 100, step: 5, ends: ["0%", "100%"], gp: null, note: "" },
    return_rate_pct: { label: "Expected return rate", unit: "%", min: 0, max: 50, step: 0.5, ends: ["0%", "50%"], gp: null, note: "" },
    reverse_shipping_per_return: { label: "Return pickup", unit: "₹", min: 0, max: 1000, step: 10, ends: ["₹0", "₹1,000"],
      gp: null, note: "No return rate on file, so no ₹ preview." },
    tax_pct_included_in_price: { label: "Tax in price", unit: "%", min: 0, max: 28, step: 0.5, ends: ["0%", "28%"],
      gp: (m, v0, v1) => m.revenue * (1 / (1 + v1 / 100) - 1 / (1 + v0 / 100)), note: "Store sales a month after tax at the new rate, minus after tax at the old rate." },
  };
  // simple line icons for the per-order costs (24x24, stroke currentColor)
  const FX_ICON = {
    shipping_per_order: '<path d="M2.5 7h11v9h-11z"/><path d="M13.5 10h4l3 3v3h-7"/><circle cx="6.5" cy="17.5" r="1.6"/><circle cx="17" cy="17.5" r="1.6"/>',
    packaging_per_order: '<path d="M4 8 12 4l8 4v8l-8 4-8-4z"/><path d="M4 8l8 4 8-4M12 12v8"/>',
    gateway_fee_pct_prepaid: '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M3 10h18M7 15h4"/>',
    rto_rate_of_cod_pct: '<path d="M9 7 5 11l4 4"/><path d="M5 11h9a5 5 0 0 1 0 10h-2"/>',
    rto_cost_per_rto_order: '<path d="M9 5 5 9l4 4"/><path d="M5 9h9a5 5 0 0 1 5 5"/><path d="M14 17h6M14 20h6"/>',
    reverse_shipping_per_return: '<path d="M21.5 7h-11v9h11z"/><path d="M10.5 10h-4l-3 3v3h7"/><circle cx="17.5" cy="17.5" r="1.6"/><circle cx="7" cy="17.5" r="1.6"/>',
    tax_pct_included_in_price: '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9.5 14.5l5-5"/><circle cx="9.7" cy="9.7" r=".9"/><circle cx="14.3" cy="14.3" r=".9"/>',
  };
  const ROW_ICON = {
    sale: '<path d="M4 7h16l-1.5 12h-13z"/><path d="M9 7a3 3 0 0 1 6 0"/>',
    product: '<path d="M6 4h12l3 5-9 11L3 9z"/><path d="M3 9h18M9 4l3 16 3-16"/>',
    kept: '<path d="M12 3v18M16.5 7.5c0-1.7-2-2.8-4.5-2.8S7.5 5.8 7.5 7.5 9.5 10 12 10.6s4.5 1.3 4.5 3.3-2 3-4.5 3-4.5-1-4.5-2.8"/>',
    ads: '<path d="M4 10v4h3l6 4V6l-6 4z"/><path d="M16.5 9a4 4 0 0 1 0 6"/>',
    left: '<path d="M4 18 10 12l3 3 7-7"/><path d="M15 8h5v5"/>',
  };
  ROW_ICON.tax = FX_ICON.tax_pct_included_in_price; ROW_ICON.ship = FX_ICON.shipping_per_order;
  ROW_ICON.gate = FX_ICON.gateway_fee_pct_prepaid; ROW_ICON.rto = FX_ICON.rto_rate_of_cod_pct;
  const icon = (paths, cls) => { const n = svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: cls || "costs-ico" }); n.innerHTML = paths; return n; };
  // which waterfall row an edit moves
  ROW_ICON.cb = '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M3 10h18M15 15l4-4M19 15l-4-4"/>';
  ROW_ICON.rnr = '<path d="M4 7h16l-1.5 12h-13z"/><path d="M9 13h6M12 10v6"/>';
  ROW_ICON.returns = FX_ICON.reverse_shipping_per_return;
  const LOSS_ICON = { cod_rto: FX_ICON.rto_rate_of_cod_pct, returns: FX_ICON.reverse_shipping_per_return, chargebacks: ROW_ICON.cb, refunds_no_return: ROW_ICON.rnr };
  const ROW_OF = { shipping_per_order: "ship", packaging_per_order: "ship", gateway_fee_pct_prepaid: "gate", rto_rate_of_cod_pct: "rto",
    rto_cost_per_rto_order: "rto", tax_pct_included_in_price: "tax", product: "product" };
  const LOG_WHAT = { sku_cost: "Product cost", assumption: "Per-order cost", enhancement: "Launch default", loss_switch: "Loss after the sale" };
  const MARKET_LABEL = { india_cod_heavy: "India, mostly COD", india_prepaid: "India, mostly prepaid", global_prepaid: "US and global, prepaid" };

  function svg(tag, attrs) {
    const n = document.createElementNS(SVGNS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    return n;
  }
  /** the "i" explanation: the kit's help button (hover or focus shows it, click pins it) */
  function info(text, o) { return K.help(text, o); }
  const store = { get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } } };
  const today = () => { const d = new Date(); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); };
  const yesterday = () => { const d = new Date(Date.now() - 864e5); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); };
  const titleCase = (s) => String(s || "").replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
  const fixedOf = (key, value) => FIXED[key] || { label: titleCase(key), unit: "", min: 0, max: Math.max(100, Math.ceil((value || 0) * 3)), step: 1, ends: ["0", ""], gp: null, note: "" };

  // a tiny step line of cost over time
  function stepLine(hist, w = 84, hgt = 22) {
    const pts = (hist || []).filter((x) => x.unit_cost != null || x.value != null).map((x) => ({ d: x.from || "", v: x.unit_cost ?? x.value }));
    const s = svg("svg", { viewBox: `0 0 ${w} ${hgt}`, class: "costs-step", "aria-hidden": "true", preserveAspectRatio: "none" });
    if (!pts.length) return s;
    const vs = pts.map((p) => p.v), lo = Math.min(...vs), hi = Math.max(...vs);
    const y = (v) => (hi === lo ? hgt / 2 : 3 + (1 - (v - lo) / (hi - lo)) * (hgt - 6));
    const n = pts.length, x = (i) => (n === 1 ? 0 : (i / n) * w);
    let d = `M0 ${y(pts[0].v).toFixed(1)}`;
    pts.forEach((p, i) => { if (i) d += ` H${x(i).toFixed(1)} V${y(p.v).toFixed(1)}`; });
    d += ` H${w - 4}`;
    s.append(svg("path", { d, class: "ln" }), svg("circle", { cx: w - 4, cy: y(pts[n - 1].v).toFixed(1), r: 3 }));
    return s;
  }

  async function render(el, ctx) {
    const h = UI.h, fmt = ctx.fmt || UI.fmt, api = ctx.api || UI.api;
    const full = (v) => (fmt.inrFull ? fmt.inrFull(v) : fmt.inr(v, { compact: false }));
    const money = (v) => fmt.inr(v, { sign: true });
    el.classList.add("costs");
    K.skeleton(el, "dashboard");

    const lossesOn = () => Object.fromEntries((((S.data || {}).post_purchase || {}).losses || []).map((l) => [l.id, !!l.on]));
    const S = { q: "", page: 0, tab: ["products", "fixed", "margins"].includes(store.get(TAB_KEY)) ? store.get(TAB_KEY) : "products",
      data: null, month: null, pending: null, pollT: null, lastFinished: null, skuRevTotal: null };

    try {
      const r = ctx.range || {};
      const rd = r.live && r.asked ? { from: r.asked.from, to: r.asked.to } : { from: r.from, to: r.to };
      const win = rd.from && rd.to ? `?from=${encodeURIComponent(rd.from)}&to=${encodeURIComponent(rd.to)}` : "";
      const [c, t] = await Promise.all([api("/api/costs"), api("/api/today" + win).catch(() => null)]);
      S.data = c;
      S.lastFinished = c.rebuild && c.rebuild.finished;
      if (t && t.store) {
        const days = Math.max(1, Math.round((new Date(t.to) - new Date(t.from)) / 864e5) + 1);
        const k = 30 / days;
        S.month = { orders: (t.store.orders || 0) * k, revenue: (t.store.revenue || 0) * k, gp: (t.store.gross_profit || 0) * k, days,
          roas: t.kpis && +t.kpis.roas > 0 ? +t.kpis.roas : null, spend: ((t.kpis && t.kpis.spend) || 0) * k, metaRev: ((t.kpis && t.kpis.revenue) || 0) * k };
      }
      S.skuRevTotal = c.skus.reduce((s, x) => s + (x.revenue || 0), 0) || null;
    } catch (e) {
      el.replaceChildren();
      K.emptyState(el, { art: "chart", title: "Could not load costs", action: { label: "Try again", onClick: () => render(el, ctx) } });
      console.warn(e);
      return;
    }

    // ------------------------------------------------------------ money previews

    // units a month for one product: its share of past sales × the store's sales a month ÷ its average price
    function skuGp(row, newCost) {
      if (!S.month || !row.units_sold || !row.revenue || !S.skuRevTotal || row.unit_cost == null) return null;
      const unitsMonth = row.units_sold * (S.month.revenue / S.skuRevTotal);
      return -(newCost - row.unit_cost) * unitsMonth;
    }
    const SKU_NOTE = "Estimate: cost change × units a month, from this product's share of past sales and the store's recent sales.";
    function fixedGp(a, v1) {
      const f = fixedOf(a.key, a.value);
      if (!S.month || !f.gp) return null;
      const all = Object.fromEntries(S.data.assumptions.map((x) => [x.key, x.value]));
      return f.gp(S.month, a.value, v1, all);
    }
    function gpChip(v, upto, note) {
      if (v == null || !isFinite(v)) return h("span", { class: "pill line costs-gp" }, "No ₹ preview");
      const el0 = h("span", { class: "pill line costs-gp" },
        Math.abs(v) < 1 ? null : h("span", { class: "costs-ar " + (v > 0 ? "up" : "down"), "aria-hidden": "true" }, v > 0 ? "▲" : "▼"),
        (upto ? "up to " : "≈ ") + money(Math.round(v)) + "/mo GP");
      if (note) K.tip(el0, note);
      return el0;
    }

    // ------------------------------------------------------------ hero: where ₹100 of sales goes

    const heroVal = h("b", { class: "num" });
    const heroDelta = h("span", { class: "costs-hero-d" });
    const rebuildPill = h("span", { class: "costs-rb", "aria-live": "polite" });
    const wf = h("div", { class: "costs-wf", role: "list", "aria-label": "Where ₹100 of sales goes" });
    const mixBox = h("div", { class: "costs-mix" });
    let flowCard = null, mixCard = null;
    const flowSub = (t) => { const x = flowCard && flowCard.querySelector(".k-sub"); if (x) x.textContent = t; };
    /** the cost mix of ₹100 of store sales: tax, product, delivery and fees, losses, kept */
    function drawMix(now) {
      if (!now) { K.emptyState(mixBox, { art: "chart", title: "No store sales" }); return; }
      const loss = (now.rto || 0) + (now.cb || 0) + (now.rnr || 0);
      const parts = [{ name: "Product", value: now.product, color: "var(--c1)" }, { name: "Tax", value: now.tax, color: "var(--s3)" },
        { name: "Delivery, fees", value: now.ship + now.gate, color: "var(--s5)" }, { name: "Losses", value: loss, color: "var(--neg)" },
        { name: "Kept", value: Math.max(0, now.kept), color: "var(--pos)" }];
      K.charts.donut(mixBox, parts, { center: p100(now.kept), sub: "kept", fmt: (v) => p100(v), size: 124, label: "Cost mix of ₹100 of store sales" });
      const sub = mixCard && mixCard.querySelector(".k-sub");
      if (sub) sub.textContent = `product ${p100(now.product)}`;
    }
    const p100 = (v) => { const a = Math.abs(v); return (v < -0.0001 && a >= 0.05 ? "−" : "") + fmt.sym() + (a >= 99.95 ? "100" : a.toFixed(1)); };

    /** the ₹100 split, from this window's store sales and orders and the per-order costs on file */
    function split() {
      if (!S.month || !S.month.revenue) return null;
      const A = Object.fromEntries(S.data.assumptions.map((x) => [x.key, +x.value || 0]));
      const L = lossesOn();
      for (const l of (S.data.post_purchase || {}).losses || []) for (const f of l.fields) A[f.key] = +f.value || 0;
      const R = S.month.revenue, N = S.month.orders;
      const tax = 100 * (1 - 1 / (1 + (A.tax_pct_included_in_price || 0) / 100));
      const ship = (100 * ((A.shipping_per_order || 0) + (A.packaging_per_order || 0)) * N) / R;
      const gate = A.gateway_fee_pct_prepaid || 0;
      const rto = L.cod_rto ? (100 * ((A.rto_rate_of_cod_pct || 0) / 100) * N * (A.rto_cost_per_rto_order || 0)) / R : null;
      const net = 1 / (1 + (A.tax_pct_included_in_price || 0) / 100);
      const kept = (100 * S.month.gp) / R;
      // a chargeback loses the fee and the sale (or, when the goods come back, about what the store keeps on a sale)
      const cb = L.chargebacks ? ((A.chargeback_rate_pct_prepaid || 0) / 100) * (100 * ((A.chargeback_fee || 0) * N) / R + (A.chargeback_goods_lost === 0 ? Math.max(0, kept) : 100 * net)) : null;
      const rnr = L.refunds_no_return ? ((A.refund_no_return_rate_pct || 0) / 100) * 100 * net : null;
      const product = Math.max(0, 100 - tax - ship - gate - (rto || 0) - (cb || 0) - (rnr || 0) - kept);
      const ads = S.month.roas ? 100 / S.month.roas : null;
      return { tax, ship, gate, rto, cb, rnr, kept, product, ads, left: ads === null ? null : kept - ads, R };
    }
    function drawFlow() {
      const base = split();
      wf.replaceChildren();
      if (!base) {
        flowSub("");
        K.emptyState(wf, { art: "chart", title: "No store sales in these days" });
        drawMix(null);
        return;
      }
      // a pending edit moves one cost row and, with it, what is kept and what is left
      const pend = S.pending != null && isFinite(S.pending) && Math.abs(S.pending) >= 1 ? S.pending : 0;
      const dk = (pend / base.R) * 100, row = ROW_OF[S.pendKey] || null;
      const now = { ...base };
      if (dk) { now.kept += dk; if (now.left !== null) now.left += dk; if (row && now[row] !== undefined) now[row] = Math.max(0, now[row] - dk); }
      const rows = [
        { id: "sale", label: "Sale", v: 100, total: true, note: "Every ₹100 a customer pays." },
        { id: "tax", label: "Tax in the price", v: -now.tax, was: -base.tax, note: "Tax included in the store price." },
        { id: "product", label: "Product cost", v: -now.product, was: -base.product, note: "What remains after tax, delivery, fees and what the store keeps: mostly what the products cost (the SKU costs below)." },
        { id: "ship", label: "Shipping and packing", v: -now.ship, was: -base.ship, note: "Per-order shipping and packaging × orders ÷ sales." },
        { id: "gate", label: "Gateway fee", v: -now.gate, was: -base.gate, upto: true, note: "At most: the fee applies to prepaid orders only." },
        base.rto !== null ? { id: "rto", label: "Failed COD", v: -now.rto, was: -base.rto, upto: true, note: "At most: undelivered COD orders × their cost, on COD orders only." } : null,
        base.cb !== null ? { id: "cb", label: "Chargebacks", v: -now.cb, was: -base.cb, upto: true, note: "At most: charged-back share × (fee + the sale), on prepaid orders only." } : null,
        base.rnr !== null ? { id: "rnr", label: "Refunds, item kept", v: -now.rnr, was: -base.rnr, note: "Share of orders refunded while the customer keeps the item × the sale after tax." } : null,
        { id: "kept", label: "Store keeps", v: now.kept, was: base.kept, total: true, money: true, note: "Gross profit per ₹100 of store sales over these days." },
      ].filter(Boolean);
      if (now.ads !== null) rows.push(
        { id: "ads", label: `Ads at ${fmt.roas(S.month.roas)} ROAS`, v: -now.ads, was: -base.ads, pm: S.month.spend, note: "Ad spend per ₹100 of sales Meta credits to the ads: 100 ÷ ROAS over these days." },
        { id: "left", label: "Left after ads", v: now.left, was: base.left, total: true, money: true, pm: (S.month.metaRev * now.kept) / 100 - S.month.spend, note: "What the store keeps minus the ads, per ₹100 Meta sells. The same model as profit after ads on Today and Profit." });
      const lo = Math.min(0, ...rows.filter((r) => r.total).flatMap((r) => [r.v, r.was ?? r.v])), hi = 100;
      const X = (v) => ((v - lo) / (hi - lo)) * 100;
      let cur = 0, curWas = 0;
      for (const r of rows) {
        let a, b, aw, bw;
        if (r.total) { a = Math.min(0, r.v); b = Math.max(0, r.v); aw = Math.min(0, r.was ?? r.v); bw = Math.max(0, r.was ?? r.v); cur = r.v; curWas = r.was ?? r.v; }
        else { a = cur + r.v; b = cur; aw = curWas + r.was; bw = curWas; cur = a; curWas = aw; }
        const moved = r.was !== undefined && Math.abs(r.v - r.was) > 0.005;
        const kind = r.money ? (r.v >= 0 ? "pos" : "neg") : r.total ? "ink" : r.id === "ads" ? "ads" : "cost";
        const track = h("span", { class: "costs-wf-t" },
          h("span", { class: "costs-wf-0", style: { left: X(0) + "%" }, "aria-hidden": "true" }),
          moved ? h("i", { class: "costs-wf-was", style: { left: X(aw) + "%", width: Math.max(0.3, X(bw) - X(aw)) + "%" } }) : null,
          h("i", { class: ["costs-wf-b", kind, r.upto && "upto"], style: { left: X(a) + "%", width: Math.max(0.4, X(b) - X(a)) + "%" } }));
        const perMonth = r.pm !== undefined ? Math.abs(r.pm) : (Math.abs(r.v) / 100) * base.R; // ads and what is left run on Meta's sales, the rest on the store's
        const el = h("div", { class: ["costs-wf-r", r.total && "total", moved && "moved", "r-" + r.id], role: "listitem", tabindex: "0",
          "aria-label": `${r.label}: ${p100(r.v)} of every ₹100${r.upto ? ", at most" : ""}, about ${fmt.inr(perMonth)} a month` },
          h("span", { class: "costs-wf-l" }, icon(ROW_ICON[r.id] || ROW_ICON.sale), h("span", { class: "costs-wf-n" }, r.label), r.upto ? h("small", null, "up to") : null),
          track,
          h("b", { class: ["costs-wf-v", "num"] }, moved ? h("s", null, p100(r.was)) : null, p100(r.v)),
          h("span", { class: "costs-wf-m num" }, fmt.inr(r.id === "left" ? r.pm : perMonth, { sign: r.id === "left" }) + "/mo"));
        UI.hover(el, () => {
          const out = UI.tip.rows(r.label, [{ value: p100(r.v), name: "of every ₹100" + (r.upto ? " (at most)" : ""), color: r.money ? `var(--${r.v >= 0 ? "pos" : "neg"})` : "var(--c2)" },
            { value: fmt.inr(r.pm !== undefined ? r.pm : perMonth, { sign: r.id === "left" }), name: r.pm !== undefined ? "a month, on Meta's sales" : "a month, on store sales", color: "transparent" }]);
          if (moved) out.push(h("div", { class: "t-p" }, `Was ${p100(r.was)} before your edit.`));
          out.push(h("div", { class: "t-p muted" }, r.note));
          return out;
        });
        wf.append(el);
      }
      // the card's short label and the cost mix follow the same numbers (and the pending edit)
      flowSub(now.left !== null ? `${p100(now.left)} left after ads` : `${p100(now.kept)} kept`);
      drawMix(now);
    }

    function setPending(v, upto, key) {
      S.pending = v; S.pendKey = key || null;
      heroDelta.replaceChildren();
      if (v != null && isFinite(v) && Math.abs(v) >= 1 && S.month) {
        const after = fmt.inr(S.month.gp + v) + "/mo";
        heroDelta.append(...(after !== heroVal.textContent ? [h("span", { class: "costs-arrow", "aria-hidden": "true" }, "→"), h("b", { class: "num" }, after)] : []), gpChip(v, upto));
        heroDelta.classList.add("on");
      } else heroDelta.classList.remove("on");
      drawFlow();
    }
    function drawRebuild() {
      const r = S.data.rebuild || {};
      rebuildPill.replaceChildren();
      if (r.state === "running") rebuildPill.append(h("span", { class: "pill hold k-chip" }, h("i", { class: "costs-pulse" }), "Recomputing profit"));
      else if (r.state === "failed") { const c = K.chip("Recompute failed", "bad"); K.tip(c, r.message || "The rebuild stopped."); rebuildPill.append(c); }
      else if (r.state === "done") { const c = K.chip("Profit up to date", "good"); K.tip(c, (r.message || "Recomputed") + (r.finished ? " " + r.finished.replace("T", " ") : "")); rebuildPill.append(c); }
    }
    heroVal.textContent = S.month ? fmt.inr(S.month.gp) + "/mo" : "–";
    const logBtn = h("button", { class: "btn line sm", type: "button", onclick: () => openLog() },
      (() => { const s = svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }); s.innerHTML = '<path d="M12 7v5l3 2"/><circle cx="12" cy="12" r="8.5"/>'; return s; })(),
      "Edit log", S.data.log.length ? h("span", { class: "costs-n num" }, String(S.data.log.length)) : null);
    flowCard = K.card({ id: "split", title: "Where ₹100 of sales goes", span: 8, hero: true, cls: "costs-flow", sub: " ",
      help: S.month ? `From the store's sales and orders over the chosen ${S.month.days} days and the per-order costs on file. Edit any cost below and the bars move before you save; a dashed box is the value before your edit. Hover a row for its ₹ a month.` : "No store sales in this window.",
      tools: [rebuildPill],
      body: (b) => b.append(wf, h("div", { class: "costs-hero" },
        h("span", { class: "costs-hero-l" }, "Gross profit a month", info(S.month ? `Store gross profit over the chosen ${S.month.days} days, scaled to 30 days. An edit shows its effect here before you save.` : "No store sales in this window.")),
        h("div", { class: "costs-hero-v" }, heroVal, heroDelta))) });
    mixCard = K.card({ id: "mix", title: "Cost mix", span: 4, body: mixBox, sub: " ",
      help: "The same ₹100 of store sales as shares: product cost, tax in the price, delivery and payment fees, the losses after the sale that are switched on, and what the store keeps." });
    drawRebuild();
    drawFlow();

    // ------------------------------------------------------------ the metric header
    function header() {
      const b = split(), A = S.data.assumptions, L = ((S.data.post_purchase || {}).losses || []);
      const guesses = [...A.filter((a) => /^guess/i.test(a.basis || "")).map((a) => fixedOf(a.key, a.value).label),
        ...L.filter((l) => l.on).flatMap((l) => l.fields.filter((f) => /^guess/i.test(f.basis || "")).map((f) => f.label))];
      const lossesOnCount = L.filter((l) => l.on).length;
      const lossP100 = b ? (b.rto || 0) + (b.cb || 0) + (b.rnr || 0) : null;
      const catMargins = (S.data.margins || []).filter((m) => m.product_group !== "*").length;
      const catalog = [
        { id: "gp", name: "Gross profit / mo", group: "Profit", note: "Monthly store gross profit at current costs",
          make: () => ({ id: "costs-gp", label: K.term("gp"), num: S.month ? S.month.gp : null, value: S.month ? null : "—", fmt: (v) => fmt.inr(v), sub: "a month",
            help: S.month ? `Store gross profit over the chosen ${S.month.days} days, scaled to 30 days.` : "No store sales in this window." }) },
        { id: "kept", name: "Kept per ₹100", group: "Unit economics", note: "Gross profit kept out of every ₹100 of store sales",
          make: () => ({ id: "costs-kept", label: "Kept per ₹100", value: b ? p100(b.kept) : "—", sub: "of store sales",
            help: "Gross profit per ₹100 of store sales: what is left after tax, product, delivery, fees and the losses switched on." }) },
        { id: "prod", name: "Product per ₹100", group: "Unit economics", note: "Product cost out of every ₹100 of store sales",
          make: () => ({ id: "costs-prod", label: "Product per ₹100", value: b ? p100(b.product) : "—", sub: `${fmt.num(S.data.sku_count)} products costed`,
            help: "What the products cost per ₹100 of store sales (the SKU costs under Products)." }) },
        { id: "left", name: "Left after ads", group: "Profit", note: "Kept minus ad spend per ₹100 of Meta sales",
          make: () => ({ id: "costs-left", label: "Left after ads", value: b && b.left !== null ? p100(b.left) : "—", sub: b && b.ads !== null ? `ads ${p100(b.ads)}` : "per ₹100",
            help: "What the store keeps minus the ads, per ₹100 Meta sells. The same model as profit after ads on Today and Profit." }) },
        { id: "loss", name: "Losses counted", group: "Losses", note: "Post-sale loss levers currently switched on",
          make: () => ({ id: "costs-loss", label: "Losses counted", value: L.length ? `${lossesOnCount}/${L.length}` : "—", sub: "after the sale",
            help: "Losses after the sale with their switch on: COD orders that come back, returns, chargebacks, refunds where the item is kept." }) },
        { id: "ads_p100", name: "Ads per ₹100", group: "Unit economics", note: "Ad spend per ₹100 of Meta-attributed sales",
          make: () => (b && b.ads !== null ? { id: "costs-ads", label: "Ads per ₹100", value: p100(b.ads), sub: S.month && S.month.roas ? `at ${fmt.roas(S.month.roas)} ROAS` : "of Meta sales",
            help: "Ad spend per ₹100 of sales Meta credits to ads: 100 ÷ ROAS over these days." } : null) },
        { id: "delivery_fees", name: "Delivery & fees / ₹100", group: "Unit economics", note: "Shipping, packaging and gateway fee per ₹100",
          make: () => (b ? { id: "costs-deliv", label: "Delivery & fees", value: p100(b.ship + b.gate), sub: `ship ${p100(b.ship)} · gate ${p100(b.gate)}`,
            help: "Shipping, packaging and prepaid gateway fees combined per ₹100 of store sales." } : null) },
        { id: "tax_p100", name: "Tax per ₹100", group: "Unit economics", note: "Tax included in every ₹100 of store sales",
          make: () => (b ? { id: "costs-tax", label: "Tax per ₹100", value: p100(b.tax), sub: "included in price",
            help: "Tax included in every ₹100 a customer pays." } : null) },
        { id: "losses_p100", name: "Losses per ₹100", group: "Losses", note: "RTO, chargeback and refund-kept cost per ₹100",
          make: () => (lossP100 !== null ? { id: "costs-lp100", label: "Losses per ₹100", value: p100(lossP100), sub: `${lossesOnCount} switch${lossesOnCount === 1 ? "" : "es"} on`,
            help: "Combined cost of all active post-sale losses per ₹100 of store sales." } : null) },
        { id: "be_roas", name: "Break-even ROAS", group: "Return", note: "Minimum ROAS where gross profit covers ad spend",
          make: () => (b && b.kept > 0 ? { id: "costs-be", label: K.term("be"), value: fmt.roas(100 / b.kept, { exact: true }), sub: `100 ÷ ${p100(b.kept)} kept`,
            help: "100 ÷ kept per ₹100: minimum ROAS needed for gross profit to pay for ad spend." } : null) },
        { id: "skus", name: "Costed SKUs", group: "Catalog", note: "Number of products with unit costs on file",
          make: () => (S.data.sku_count != null ? { id: "costs-skus", label: "Costed SKUs", num: S.data.sku_count, fmt: fmt.num, sub: `${fmt.num(catMargins)} category margins`,
            help: "Products with individual unit costs on file in the cost catalog." } : null) },
        { id: "month_rev", name: "Monthly store revenue", group: "Scale", note: "Store revenue over the chosen window, scaled to 30d",
          make: () => (S.month && S.month.revenue > 0 ? { id: "costs-rev", label: "Store revenue", num: S.month.revenue, fmt: (v) => fmt.inr(v),
            sub: `${fmt.num(Math.round(S.month.orders))} orders/mo`,
            help: `Store sales over the chosen ${S.month.days} days, scaled to 30 days.` } : null) },
        { id: "month_spend", name: "Monthly ad spend", group: "Scale", note: "Ad spend over the chosen window, scaled to 30d",
          make: () => (S.month && S.month.spend > 0 ? { id: "costs-sp", label: "Ad spend", num: S.month.spend, fmt: (v) => fmt.inr(v),
            sub: S.month.roas ? `${fmt.roas(S.month.roas)} ROAS` : "a month",
            help: `Ad spend over the chosen ${S.month.days} days, scaled to 30 days.` } : null) },
      ];
      return K.takeaway({
        verdict: !b ? "neutral" : b.left === null ? "neutral" : b.left < 0 ? "bad" : "good",
        status: !b ? "No store sales" : b.left === null ? "No ad data" : b.left < 0 ? "Loss after ads" : "Profit after ads",
        notes: guesses.length ? [`${guesses.length} costs are guesses: ${guesses.join(", ")}`] : [],
        metricsKey: "costs",
        defaults: ["gp", "kept", "prod", "left", "loss"],
        max: 10,
        catalog,
        action: { label: "Edit log", onClick: () => openLog() },
      });
    }
    let takeEl = null;
    const drawHeader = () => { const n = header(); if (takeEl && takeEl.isConnected) takeEl.replaceWith(n); takeEl = n; };
    drawHeader();

    // ------------------------------------------------------------ tabs

    const body = h("div", { class: "costs-body" });
    const tabs = h("div", { class: "seg costs-tabs", role: "tablist", "aria-label": "Cost areas" });
    function drawTabs() {
      const T = [["products", "Products", S.data.sku_count], ["fixed", "Per order", S.data.assumptions.length], ["margins", "Margins", S.data.margins.filter((m) => m.product_group !== "*").length]];
      tabs.replaceChildren(...T.map(([id, label, n]) => h("button", { type: "button", role: "tab", "aria-selected": String(S.tab === id), "aria-pressed": String(S.tab === id),
        onclick: () => { if (S.tab === id) return; closePop(); S.tab = id; store.set(TAB_KEY, id); setPending(null); drawTabs(); drawBody(); } },
        label, h("span", { class: "costs-n num" }, fmt.num(n)))));
    }
    function drawBody() {
      body.replaceChildren(S.tab === "products" ? products() : S.tab === "fixed" ? fixed() : margins());
    }

    const editorCard = K.card({ id: "editor", title: "What feeds the split", span: 12, cls: "costs-ed",
      help: "Edit what each product costs, the per-order costs and see the margins by category. Every edit previews on the waterfall before you save, applies from today unless you restate from a date (with a reason), and is logged.",
      tools: [tabs, logBtn], body: body });

    // ------------------------------------------------------------ products

    let searchT = null;
    function products() {
      const wrap = h("div", { class: "costs-prod" });
      const search = h("input", { class: "field costs-search", type: "search", placeholder: "Search name or SKU", value: S.q, "aria-label": "Search products",
        oninput: (e) => {
          clearTimeout(searchT);
          const q = e.target.value.trim();
          searchT = setTimeout(async () => {
            S.q = q; S.page = 0;
            try { const c = await api("/api/costs" + (q ? "?q=" + encodeURIComponent(q) : "")); S.data.skus = c.skus; drawTable(); }
            catch (err) { UI.toast(err.message, "err"); }
          }, 250);
        } });
      const tableBox = h("div", { class: "costs-tbox" });
      const pager = h("div", { class: "costs-pager" });
      const top = h("div", { class: "costs-bar" },
        h("label", { class: "costs-sbox" }, (() => { const s = svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }); s.innerHTML = '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4 4"/>'; return s; })(), search),
        h("span", { class: "costs-legend" }, h("i", { class: "costs-sw" }), "Sales", info("Bars show each product's past sales, so the products that matter most sit on top.")));

      function drawTable() {
        const rows = S.data.skus;
        const pages = Math.max(1, Math.ceil(rows.length / PAGE));
        S.page = Math.min(S.page, pages - 1);
        const slice = rows.slice(S.page * PAGE, S.page * PAGE + PAGE);
        const maxRev = Math.max(1, ...rows.map((r) => r.revenue || 0));
        if (!rows.length) {
          const e = h("div", {});
          K.emptyState(e, { art: "search", title: "No products match" });
          tableBox.replaceChildren(e); pager.replaceChildren(); return;
        }
        const tb = h("tbody", {}, slice.map((r) => {
          const cell = h("td", { class: "n edit costs-cost", tabindex: "0", "data-sku": r.sku, title: "Click to edit" }, h("span", { class: "num" }, full(r.unit_cost)));
          cell.addEventListener("click", (e) => { if (e.target === cell || e.target.parentNode === cell && e.target.tagName === "SPAN") editSku(r, cell); });
          cell.addEventListener("keydown", (e) => { if (e.target === cell && (e.key === "Enter" || e.key === "F2")) { e.preventDefault(); editSku(r, cell); } });
          const w = r.revenue ? Math.max(2, (r.revenue / maxRev) * 100) : 0;
          return h("tr", {},
            h("td", { class: "costs-name" },
              h("button", { class: "costs-title", type: "button", title: r.title || r.sku, onclick: () => openHistory(r) }, r.title || r.sku),
              h("span", { class: "costs-sub" }, h("span", { class: "num" }, r.sku),
                r.group ? h("span", { class: "costs-tag" }, r.group) : null,
                r.type ? h("span", { class: "costs-tag" }, r.type) : null)),
            h("td", { class: "costs-rev", title: r.revenue ? `${full(r.revenue)} sales, ${fmt.num(r.units_sold || 0)} units` : "No sales yet" },
              h("span", { class: "costs-revbar" }, h("i", { style: `width:${w}%` })), h("span", { class: "num" }, r.revenue ? fmt.inr(r.revenue) : "–")),
            cell,
            h("td", { class: "costs-hist" }, h("button", { class: "costs-histbtn", type: "button", "aria-label": `Cost history for ${r.title || r.sku}`, onclick: () => openHistory(r) },
              stepLine(r.history), h("span", { class: "num" }, r.history.length > 1 ? r.history.length + " costs" : r.from ? fmt.date(r.from) : ""))));
        }));
        tableBox.replaceChildren(h("table", { class: "costs-table" },
          h("thead", {}, h("tr", {}, h("th", {}, "Product"), h("th", {}, "Sales"), h("th", { class: "n" }, "Unit cost"), h("th", {}, "History"))), tb));
        const more = !S.q && S.data.sku_count > rows.length;
        pager.replaceChildren(
          h("span", { class: "num" }, `${fmt.num(S.page * PAGE + 1)}–${fmt.num(S.page * PAGE + slice.length)} of ${fmt.num(rows.length)}`),
          more ? h("span", { class: "costs-more" }, `Top ${fmt.num(rows.length)} by sales`, info(`Showing the ${rows.length} best sellers of ${S.data.sku_count.toLocaleString("en-IN")} products. Search to find any other.`)) : null,
          h("span", { class: "costs-pg" },
            h("button", { class: "btn line sm", type: "button", disabled: S.page === 0 || null, "aria-label": "Previous page", onclick: () => { S.page--; drawTable(); tableBox.scrollIntoView({ block: "nearest" }); } }, "‹"),
            h("button", { class: "btn line sm", type: "button", disabled: S.page >= pages - 1 || null, "aria-label": "Next page", onclick: () => { S.page++; drawTable(); tableBox.scrollIntoView({ block: "nearest" }); } }, "›")));
      }
      wrap.append(top, tableBox, pager);
      drawTable();
      return wrap;
    }

    function editSku(r, cell) {
      if (cell.classList.contains("editing")) return;
      closePop();
      cell.classList.add("editing");
      const input = h("input", { class: "num", inputmode: "decimal", value: String(r.unit_cost ?? ""), "aria-label": `Unit cost for ${r.title || r.sku}` });
      cell.replaceChildren(input);
      input.focus(); input.select();
      const restore = () => { cell.classList.remove("editing", "dirty"); cell.replaceChildren(h("span", { class: "num" }, full(r.unit_cost))); setPending(null); };
      input.addEventListener("input", () => { const v = parseFloat(input.value); setPending(isFinite(v) ? skuGp(r, v) : null, false, "product"); });
      let done = false;
      const commit = () => {
        if (done) return; done = true;
        const v = parseFloat(String(input.value).replace(/[^\d.]/g, ""));
        if (!isFinite(v) || v < 0) { restore(); if (input.value.trim()) UI.toast("Enter a cost in rupees.", "warn"); return; }
        if (v === r.unit_cost) { restore(); return; }
        cell.classList.remove("editing"); cell.classList.add("dirty");
        cell.replaceChildren(h("span", { class: "num" }, full(v)));
        const gp = skuGp(r, v);
        setPending(gp, false, "product");
        confirmPop(cell, { what: r.title || r.sku, from: full(r.unit_cost), to: full(v), gp, note: SKU_NOTE,
          onCancel: () => { restore(); cell.focus(); },
          onSave: async (o) => { await api("/api/costs/sku", { method: "POST", body: { sku: r.sku, unit_cost: v, ...o } }); afterSave(o); } });
      };
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); commit(); }
        else if (e.key === "Escape") { e.preventDefault(); done = true; restore(); cell.focus(); }
      });
      input.addEventListener("blur", () => setTimeout(() => { if (!done && document.activeElement !== input) commit(); }, 120));
    }

    // ------------------------------------------------------------ per-order (fixed) costs

    function fixed() {
      const grid = h("div", { class: "costs-fixed" }, S.data.assumptions.map(fixedCard));
      return h("div", { class: "costs-perorder" }, grid);
    }

    // ------------------------------------------------------------ losses after the sale: one switch each
    function lossesCard(pp) {
      const mk = pp.market || "";
      const sel = h("select", { class: "field sm", "aria-label": "Market defaults" },
        (pp.markets || []).map((m) => h("option", { value: m, selected: m === mk || null }, MARKET_LABEL[m] || m)));
      const useBtn = h("button", { class: "btn line sm", type: "button" }, "Use these defaults");
      useBtn.addEventListener("click", async () => {
        useBtn.disabled = true;
        try { await api("/api/costs/post_purchase", { method: "POST", body: { defaults: sel.value } }); afterSave({}); }
        catch (e) { UI.toast(e.message, "err"); useBtn.disabled = false; }
      });
      const odd = pp.losses.filter((l) => l.on !== l.suggested).map((l) => l.label);
      const sub = mk ? `${MARKET_LABEL[mk] || mk}${pp.cod_share_pct != null ? ` · ${(+pp.cod_share_pct).toFixed(0)}% COD` : ""}${odd.length ? ` · ${odd.length} off default` : ""}` : null;
      const card = K.card({ id: "losses", title: "Losses after the sale", span: 12, cls: "costs-loss", sub,
        help: "Money a paid order can still lose: COD orders that come back, returns, chargebacks, refunds where the item is kept. " +
          "Each has its own switch. Off means it counts as zero in every profit number, the profit sent to Meta and the agent's advice. " +
          "A switch applies to every day, past and future; a number applies from today unless you restate it." +
          (odd.length ? ` Different from the ${MARKET_LABEL[mk] || mk} defaults: ${odd.join(", ")}.` : ""),
        tools: [h("label", { class: "costs-loss-m" }, h("span", {}, "Market"), sel), useBtn,
          h("a", { class: "btn line sm", href: "#capi", title: "What profit each order would send to Meta, and the switch" }, "Profit to Meta")],
        body: h("div", { class: "costs-loss-list", role: "list" }, pp.losses.map(lossRow)) });
      return card;
    }
    function lossRow(l) {
      const row = h("article", { class: ["costs-loss-r", !l.on && "off"], role: "listitem" });
      const sw = h("span", { class: "costs-loss-sw" });
      UI.charts.toggle(sw, { on: l.on, label: "", onChange: async (on) => {
        try {
          await api("/api/costs/post_purchase", { method: "POST", body: { loss: l.id, on } });
          UI.toast(`${l.label}: ${on ? "on, counted in profit" : "off, not counted anywhere"}. Recomputing profit.`, "ok");
          afterSave({ quiet: true });
        } catch (e) { UI.toast(e.message, "err"); }
      } });
      sw.querySelector("input").setAttribute("aria-label", `${l.label}: ${l.on ? "on" : "off"}`);
      const top = h("div", { class: "costs-loss-t" }, sw, icon(LOSS_ICON[l.id] || ROW_ICON.sale, "costs-fx-i"),
        h("b", {}, l.label), info(l.why + ` Applies to ${l.applies}.`, { label: `Why ${l.label.toLowerCase()}` }),
        h("span", { class: "grow" }),
        l.on !== l.suggested ? K.chip(l.suggested ? "Usually on" : "Usually off", "line") : null);
      row.append(top);
      if (!l.on) { row.append(h("p", { class: "costs-loss-off" }, "Off · counted as zero")); return row; }
      const inputs = {};
      const save = h("button", { class: "btn primary sm", type: "button", disabled: true }, "Save");
      const fields = l.fields.map((f) => {
        const id = `costs-l-${f.key}`;
        let el;
        if (f.unit === "yes_no") {
          el = h("select", { id, class: "field sm" }, h("option", { value: "1", selected: f.value !== 0 || null }, "Yes"), h("option", { value: "0", selected: f.value === 0 || null }, "No"));
        } else {
          el = h("input", { id, class: "field costs-num", type: "number", min: f.min, step: f.step, value: f.value ?? "", placeholder: f.optional ? "auto" : "" });
        }
        el.addEventListener("input", () => { save.disabled = !Object.entries(inputs).some(([k, x]) => x.value !== "" && +x.value !== (l.fields.find((z) => z.key === k).value ?? NaN)); });
        el.addEventListener("change", () => el.dispatchEvent(new Event("input")));
        inputs[f.key] = el;
        const unit = f.unit === "%" ? "%" : f.unit === "money" ? fmt.sym().trim() : "";
        return h("label", { class: "costs-loss-f", for: id, title: f.basis || "" },
          h("span", {}, f.label, f.optional ? h("small", {}, " optional") : null),
          h("span", { class: "costs-loss-in" }, unit && unit !== "%" ? h("i", {}, unit) : null, el, unit === "%" ? h("i", {}, unit) : null),
          /^guess|^assumption/i.test(f.basis || "") ? (() => { const c = K.chip("Guess", "attention"); K.tip(c, f.basis); return c; })() : null);
      });
      save.addEventListener("click", () => {
        const values = Object.fromEntries(Object.entries(inputs).filter(([, x]) => x.value !== "").map(([k, x]) => [k, +x.value]));
        confirmPop(save, { what: l.label, from: "Now", to: Object.values(values).join(" / "), gp: null, note: "",
          onCancel: () => save.focus(),
          onSave: async (o) => { await api("/api/costs/post_purchase", { method: "POST", body: { loss: l.id, values, ...o } }); afterSave(o); } });
      });
      row.append(h("div", { class: "costs-loss-fs" }, fields, h("span", { class: "costs-fx-b" }, save)));
      return row;
    }
    function fixedCard(a) {
      const f = fixedOf(a.key, a.value);
      const id = "costs-a-" + a.key;
      const guess = /^guess/i.test(a.basis || ""), owner = /^owner/i.test(a.basis || "");
      const show = (v) => (f.unit === "%" ? (+v).toFixed(f.step < 1 ? 1 : 0).replace(/\.0$/, "") + "%" : full(v));
      const out = h("output", { class: "num", for: id }, show(a.value));
      const range = h("input", { id, type: "range", min: f.min, max: Math.max(f.max, a.value), step: f.step, value: a.value, "aria-label": f.label });
      const num = h("input", { class: "field costs-num", type: "number", min: f.min, step: f.step, value: a.value, "aria-label": f.label + " value" });
      const chip = h("span", { class: "costs-fx-gp" });
      const save = h("button", { class: "btn primary sm", type: "button", disabled: true }, "Save");
      const reset = h("button", { class: "btn text sm", type: "button", hidden: true }, "Reset");
      const card = h("article", { class: "costs-fx" + (guess ? " guess" : "") },
        h("header", {},
          FX_ICON[a.key] ? icon(FX_ICON[a.key], "costs-fx-i") : null, h("h3", {}, f.label), info((a.basis || "No basis recorded.") + (f.note ? " ₹ preview: " + f.note : "")),
          guess ? K.chip("Guess", "attention") : owner ? K.chip("From you", "line") : null,
          a.history && a.history.length > 1 ? stepLine(a.history, 48, 18) : null),
        h("div", { class: "lever costs-lever" }, h("label", { for: id, class: "sr" }, f.label), out,
          h("span", {}, f.ends[0]), range, h("span", {}, f.ends[1] || String(range.max))),
        h("div", { class: "costs-fx-f" }, num, chip, h("span", { class: "costs-fx-b" }, reset, save)));
      const fill = () => range.style.setProperty("--f", ((range.value - range.min) / (range.max - range.min || 1)) * 100 + "%");
      const sync = (v, from) => {
        v = Math.max(f.min, +v);
        if (from !== "range") range.value = v;
        if (from !== "num") num.value = v;
        out.textContent = show(v);
        fill();
        const changed = Math.abs(v - a.value) > 1e-9;
        card.classList.toggle("dirty", changed);
        save.disabled = !changed; reset.hidden = !changed;
        chip.replaceChildren(changed ? gpChip(fixedGp(a, v), f.upto, f.note) : h("span", { class: "costs-was num" }, a.from ? "Since " + fmt.date(a.from) : "Current"));
        setPending(changed ? fixedGp(a, v) : null, f.upto, a.key);
      };
      range.addEventListener("input", () => sync(range.value, "range"));
      num.addEventListener("input", () => { if (num.value !== "" && isFinite(+num.value)) sync(num.value, "num"); });
      reset.addEventListener("click", () => sync(a.value));
      save.addEventListener("click", () => {
        const v = +num.value;
        confirmPop(save, { what: f.label, from: show(a.value), to: show(v), gp: fixedGp(a, v), upto: f.upto, note: f.note,
          onCancel: () => save.focus(),
          onSave: async (o) => { await api("/api/costs/assumption", { method: "POST", body: { key: a.key, value: v, ...o } }); afterSave(o); } });
      });
      sync(a.value);
      return card;
    }

    // ------------------------------------------------------------ category margins (read-only)

    function margins() {
      const all = S.data.margins;
      const overall = all.find((m) => m.product_group === "*" && m.product_type === "*");
      const groups = [...new Set(all.filter((m) => m.product_group !== "*").map((m) => m.product_group))];
      const max = Math.max(10, ...all.map((m) => m.gross_margin_pct || 0));
      const scale = Math.ceil(max / 10) * 10;
      const isEst = (m) => /too few|fallback|all-gold|guess/i.test(m.basis || "");
      const wrap = h("div", { class: "costs-marg" },
        h("div", { class: "costs-bar" },
          h("ul", { class: "legend costs-mlegend" },
            h("li", {}, h("i", { class: "costs-sw solid" }), "Measured"),
            h("li", {}, h("i", { class: "costs-sw est" }), "Estimate"),
            overall ? h("li", {}, h("i", { class: "costs-sw line" }), "All products " + overall.gross_margin_pct + "%") : null),
          info("Gross margin: share of the sale price left after the product cost. Read-only here; it updates when product costs change.")));
      groups.forEach((g, gi) => {
        const rows = all.filter((m) => m.product_group === g).sort((a, b) => (b.gross_margin_pct || 0) - (a.gross_margin_pct || 0));
        const sec = h("section", { class: "costs-mgroup", style: `--gc:var(--s${7 - (gi % 4)})` },
          h("header", {}, h("i", { class: "costs-gdot", "aria-hidden": "true" }), h("h3", {}, g), h("span", { class: "pill line num" }, rows.length + (rows.length === 1 ? " type" : " types"))),
          h("div", { class: "costs-mrows", role: "list" }, rows.map((m) => {
            const est = isEst(m);
            return h("div", { class: "costs-mrow" + (est ? " est" : ""), role: "listitem", tabindex: "0", title: m.basis || "",
              "aria-label": `${m.product_type === "*" ? "Everything else" : m.product_type}: ${m.gross_margin_pct}%${est ? ", estimate" : ""}` },
              h("span", { class: "costs-ml" }, m.product_type === "*" ? "Everything else" : m.product_type),
              h("span", { class: "costs-mt" },
                h("i", { class: "costs-mb", style: `width:${((m.gross_margin_pct || 0) / scale) * 100}%` }),
                overall ? h("i", { class: "costs-mref", style: `left:${(overall.gross_margin_pct / scale) * 100}%` }) : null),
              h("b", { class: "num" }, (est ? "≈ " : "") + m.gross_margin_pct + "%"));
          })));
        wrap.append(sec);
      });
      return wrap;
    }

    // ------------------------------------------------------------ confirm popover

    let popEl = null;
    // closing without Save always runs the cancel, so a cell never stays marked as changed
    function closePop(saved) {
      if (!popEl) return;
      const p = popEl; popEl = null; p.remove();
      document.removeEventListener("mousedown", outside, true);
      if (!saved && p._cancel) p._cancel();
    }
    function outside(e) { if (popEl && !popEl.contains(e.target)) closePop(); }
    function confirmPop(anchor, o) {
      closePop();
      const date = h("input", { class: "field", type: "date", max: yesterday(), "aria-label": "Restate from" });
      const why = h("input", { class: "field costs-why", type: "text", maxlength: "200", placeholder: "Why? One line", "aria-label": "Reason" });
      const err = h("p", { class: "costs-err", role: "alert" });
      const restate = h("div", { class: "costs-restate", hidden: true },
        h("label", {}, h("span", {}, "From"), date), h("label", {}, h("span", {}, "Reason"), why),
        h("p", { class: "costs-warn" }, "! Rewrites profit from that date."));
      const toggle = h("button", { class: "btn text sm costs-rs", type: "button", "aria-expanded": "false",
        onclick: () => { const open = restate.hidden; restate.hidden = !open; toggle.setAttribute("aria-expanded", String(open)); toggle.textContent = open ? "Apply from today instead" : "Restate from a date…"; msg.textContent = open ? "Past days get the new cost too." : "Applies from today. Past days keep their cost."; if (open) date.focus(); place(); } },
        "Restate from a date…");
      const msg = h("p", { class: "costs-msg" }, "Applies from today. Past days keep their cost.");
      const ok = h("button", { class: "btn primary sm", type: "button" }, "Save");
      const cancel = h("button", { class: "btn line sm", type: "button" }, "Cancel");
      popEl = h("div", { class: "costs-pop", role: "dialog", "aria-label": "Confirm cost change" },
        h("div", { class: "costs-pop-what", title: o.what }, o.what),
        h("div", { class: "costs-pop-ch num" }, h("s", {}, o.from), h("span", { "aria-hidden": "true" }, "→"), h("b", {}, o.to)),
        gpChip(o.gp, o.upto, o.note), msg, restate, err,
        h("div", { class: "costs-pop-f" }, toggle, h("span", { class: "costs-pop-b" }, cancel, ok)));
      popEl._cancel = o.onCancel;
      document.body.append(popEl);
      function place() {
        const r = anchor.getBoundingClientRect(), pw = popEl.offsetWidth, ph = popEl.offsetHeight;
        let left = Math.min(Math.max(12, r.right - pw), innerWidth - pw - 12);
        let top = r.bottom + 8;
        if (top + ph > innerHeight - 12) top = Math.max(12, r.top - ph - 8);
        popEl.style.left = left + "px"; popEl.style.top = top + "px";
      }
      popEl._place = place;
      place();
      setTimeout(() => document.addEventListener("mousedown", outside, true), 0);
      popEl.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closePop(); } });
      cancel.addEventListener("click", () => closePop());
      ok.addEventListener("click", async () => {
        const body = {};
        if (!restate.hidden) {
          if (!date.value) { err.textContent = "Pick the date to restate from."; date.focus(); return; }
          if (date.value >= today()) { err.textContent = "Pick a past date, or apply from today."; date.focus(); return; }
          if (!why.value.trim()) { err.textContent = "Add a reason: it goes in the edit log."; why.focus(); return; }
          body.from = date.value; body.why = why.value.trim();
        }
        ok.disabled = true; ok.textContent = "Saving";
        try { await o.onSave(body); closePop(true); }
        catch (e) { ok.disabled = false; ok.textContent = "Save"; err.textContent = e.message; }
      });
      ok.focus();
    }

    // ------------------------------------------------------------ after a save: refresh, then watch the rebuild

    async function afterSave(o) {
      setPending(null);
      if (!o.quiet) UI.toast(o.from ? `Saved. Restated from ${fmt.date(o.from)}.` : "Saved. Applies from today.", "ok");
      S.data.rebuild = { ...(S.data.rebuild || {}), state: "running" };
      drawRebuild();
      await reload();
      poll();
    }
    async function reload() {
      try {
        const c = await api("/api/costs" + (S.q ? "?q=" + encodeURIComponent(S.q) : ""));
        const running = S.data.rebuild && S.data.rebuild.state === "running";
        S.data = c;
        if (running && c.rebuild.finished === S.lastFinished) S.data.rebuild = { ...c.rebuild, state: "running" };
        if (el.isConnected) { drawTabs(); drawBody(); drawRebuild(); refreshLogBtn(); drawFlow(); drawHeader(); drawLosses(); }
      } catch (e) { /* the warehouse can be busy mid-rebuild: the next poll tries again */ }
    }
    function poll() {
      clearTimeout(S.pollT);
      const started = Date.now();
      const tick = async () => {
        if (!el.isConnected) return;
        let r;
        try { r = (await api("/api/costs?q=" + encodeURIComponent("\u0000") /* matches no product: keeps the poll small */)).rebuild; } catch (e) { r = null; }
        if (r && r.state !== "running" && r.finished && r.finished !== S.lastFinished) {
          S.lastFinished = r.finished;
          await reload();
          S.data.rebuild = r;
          drawRebuild();
          if (r.state === "done") UI.toast("Profit recomputed with the new costs.", "ok");
          else UI.toast("Recompute failed: " + (r.message || "see the server log"), "err");
          return;
        }
        if (Date.now() - started > 15 * 60e3) { UI.toast("Recompute is taking long. Check back later.", "warn"); return; }
        S.pollT = setTimeout(tick, 2000);
      };
      S.pollT = setTimeout(tick, 2000);
    }

    // ------------------------------------------------------------ drawers: edit log and one product's cost history

    let closeDrawer = () => {};
    function drawer(title, sub, content) {
      closeDrawer = UI.drawer({ title, sub, body(b) { b.classList.add("costs-dr"); b.append(content); } }) || (() => {});
    }
    function logItem(x) {
      const name = x.what === "sku_cost" ? (S.data.skus.find((s) => s.sku === x.sku)?.title || x.sku)
        : x.what === "assumption" ? fixedOf(x.key).label : x.what === "enhancement" ? titleCase(x.name)
        : x.what === "loss_switch" ? (((S.data.post_purchase || {}).losses || []).find((l) => l.id === x.key) || { label: titleCase(x.key) }).label : titleCase(x.what);
      const isPct = x.what === "assumption" && fixedOf(x.key).unit === "%";
      const val = (v) => (v == null ? "–" : isPct ? v + "%" : full(v));
      const at = x.at ? new Date(x.at) : null;
      return h("li", { class: "costs-log-i" + (x.restate ? " restate" : "") },
        h("i", { class: "costs-log-dot", "aria-hidden": "true" }),
        h("div", { class: "costs-log-m" },
          h("span", { class: "costs-log-k" }, LOG_WHAT[x.what] || titleCase(x.what)),
          h("b", { class: "costs-log-n", title: name }, name),
          x.what === "enhancement" ? h("span", { class: "num" }, x.on ? "Turned on" : "Turned off")
            : x.what === "loss_switch" ? h("span", { class: "num" }, x.new ? "Turned on" : "Turned off")
            : h("span", { class: "costs-log-ch num" }, h("s", {}, val(x.old)), " → ", h("b", {}, val(x.new))),
          x.why ? h("span", { class: "costs-log-why" }, x.why) : null,
          h("span", { class: "costs-log-tags" },
            x.from ? h("span", { class: "pill line num" }, "From " + fmt.date(x.from)) : null,
            x.restate ? K.chip("Restated", "attention") : null,
            h("span", { class: "pill line" }, x.by || "owner"),
            at ? h("span", { class: "costs-log-at num" }, fmt.date(x.at) + " " + String(at.getHours()).padStart(2, "0") + ":" + String(at.getMinutes()).padStart(2, "0")) : null)));
    }
    function openLog() {
      const log = S.data.log || [];
      const list = log.length ? h("ol", { class: "costs-log" }, log.map(logItem)) : K.emptyState(null, { art: "inbox", title: "No edits yet" });
      drawer("Edit log", log.length ? log.length + (log.length === 1 ? " edit" : " edits") : "", list);
    }
    function openHistory(r) {
      const hist = r.history || [];
      const big = stepLine(hist, 360, 90);
      big.classList.add("big");
      const edits = (S.data.log || []).filter((x) => x.what === "sku_cost" && String(x.sku).toUpperCase() === r.sku);
      drawer(r.title || r.sku, r.sku, h("div", { class: "costs-hist-d" },
        h("div", { class: "costs-hist-now" }, h("span", {}, "Unit cost now"), h("b", { class: "num" }, full(r.unit_cost))),
        h("dl", { class: "costs-kv" },
          h("dt", {}, "Group"), h("dd", {}, [r.group, r.type].filter(Boolean).join(", ") || "–"),
          h("dt", {}, "Past sales"), h("dd", { class: "num" }, r.revenue ? full(r.revenue) + ", " + fmt.num(r.units_sold || 0) + " units" : "None yet"),
          h("dt", {}, "Effect of ₹100 more"), h("dd", {}, gpChip(skuGp(r, (r.unit_cost || 0) + 100), false, SKU_NOTE))),
        h("figure", { class: "costs-hist-fig" }, big, h("figcaption", { class: "costs-sub" }, hist.length > 1 ? hist.length + " costs over time" : "One cost so far")),
        h("ol", { class: "costs-hlist" }, [...hist].reverse().map((x, i) => h("li", { class: i === 0 ? "now" : "" },
          h("span", { class: "num" }, x.from ? fmt.date(x.from) : "From the start"), h("b", { class: "num" }, full(x.unit_cost)), i === 0 ? h("span", { class: "pill line" }, "Current") : null))),
        edits.length ? h("section", {}, h("h3", { class: "costs-h3" }, "Edits"), h("ol", { class: "costs-log" }, edits.map(logItem))) : null,
        h("button", { class: "btn primary", type: "button", onclick: () => {
          closeDrawer();
          if (S.tab !== "products") { S.tab = "products"; drawTabs(); drawBody(); }
          const c = el.querySelector(`td.costs-cost[data-sku="${CSS.escape(r.sku)}"]`);
          if (c) { c.scrollIntoView({ block: "center" }); c.click(); }
        } }, "Edit cost")));
    }
    function refreshLogBtn() {
      const n = logBtn.querySelector(".costs-n");
      if (n) n.remove();
      if (S.data.log.length) logBtn.append(h("span", { class: "costs-n num" }, String(S.data.log.length)));
    }

    // close floating bits when the screen goes away
    const onResize = () => { if (popEl && popEl._place) popEl._place(); };
    addEventListener("resize", onResize);
    addEventListener("scroll", onResize, true);
    const gone = new MutationObserver(() => { if (!el.isConnected) { closePop(); closeDrawer(); clearTimeout(S.pollT); removeEventListener("resize", onResize); removeEventListener("scroll", onResize, true); gone.disconnect(); } });
    gone.observe(document.body, { childList: true, subtree: true });

    drawTabs();
    drawBody();
    // the losses card is redrawn in place after a save (its switches change the split)
    let lossEl = S.data.post_purchase ? lossesCard(S.data.post_purchase) : null;
    function drawLosses() {
      if (!S.data.post_purchase) return;
      const n = lossesCard(S.data.post_purchase);
      if (lossEl && lossEl.isConnected) lossEl.querySelector(".k-body").replaceWith(n.querySelector(".k-body"));
      const sub = lossEl && lossEl.querySelector(".k-sub"), ns = n.querySelector(".k-sub");
      if (sub && ns) sub.textContent = ns.textContent;
    }
    el.replaceChildren(takeEl);
    K.layout(el, "costs", [flowCard, mixCard, lossEl, editorCard].filter(Boolean));
    if (S.data.rebuild && S.data.rebuild.state === "running") poll();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "costs", label: "Costs", icon: ICON, render, dates: true, keywords: "cogs sku product cost shipping rto returns chargebacks losses",
    about: "Where ₹100 of sales goes: tax, product cost, delivery, fees and the losses after the sale, down to what the store keeps and what is left after ads. Edit any cost and see its effect before you save; every edit is logged." });
})();
