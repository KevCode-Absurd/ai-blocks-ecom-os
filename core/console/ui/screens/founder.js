/* Founder: what is left after everything (docs/founder-mode/PRD.md). Only for a brand whose founder.yaml turns founder
   mode on (api.brand() founder_mode; the screen's when() keeps it out of the nav otherwise). One screen, ten tabs:
   Overview (headline numbers, month chart, warnings, sources, owner assumptions), P&L, Unit economics, Orders, Cash flow,
   Balance sheet, GST, Shipping & RTO, COGS (bill of materials, recipe editor, price an order) and Settings (owner costs).
   Reads GET /api/desk/founder?start=&end= (core/console/founder_routes.py), /api/desk/founder/cogs and
   /api/desk/founder/settings; writes POST desk/founder/recipe, desk/founder/settings, desk/founder/cogs/price.
   Every estimate carries a small "est." tag and a dotted underline whose tooltip names the assumption.
   The tab lives in the address (#founder/pl). Styles: screens/founder.css (prefix fd-). */
(() => {
  "use strict";
  const { h, fmt, toast, dates } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="7" width="17" height="12.5" rx="2"/><path d="M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7"/><path d="M3.5 12.5h17"/><path d="M11 12.5v2h2v-2"/></svg>';
  const TABS = [["overview", "Overview"], ["pl", "P&L"], ["unit", "Unit economics"], ["orders", "Orders"], ["cash", "Cash flow"],
    ["balance", "Balance sheet"], ["gst", "GST"], ["shipping", "Shipping & RTO"], ["cogs", "COGS"], ["settings", "Settings"]];
  const PERIODS = [["all", "All time"], ["90d", "90d"], ["30d", "30d"], ["14d", "14d"], ["7d", "7d"], ["this_month", "This month"], ["last_month", "Last month"], ["custom", "Custom"]];
  /* India brands see GST, RTO and COD; every other brand sees sales tax and returns. */
  const isIndia = () => fmt.currency() === "INR";
  const tabLabel = (id, label) => isIndia() ? label : ({ gst: "Sales tax", shipping: "Shipping & returns" }[id] || label);
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const PL_KEYS = new Set(["gross_profit", "contribution", "contribution_after_marketing", "ebitda", "profit_before_tax", "net_income"]);
  // what each estimate assumes, when the engine does not say (a line's own `note` wins)
  const EST_NOTE = {
    returns: "Orders still on the road are counted at the brand's own RTO rate for their payment mode.",
    net_revenue: "Includes the expected value of orders still on the road (some will come back).",
    gross_profit: "Built on net revenue, which includes the expected value of open orders.",
    shipping: "Courier charges from the wallet passbook; orders with no charge yet use recent averages, and orders on the road add the return freight and COD fee changes they may still bring.",
    ship_forward: "Orders with no courier charge yet use the average forward freight of recent orders for the same payment mode and zone.",
    ship_cod_fee: "A COD fee is booked only when the courier billed it; it is reversed if the parcel comes back, so open orders carry that chance.",
    ship_rto: "Orders on the road carry their chance of coming back times the brand's average return freight.",
    ship_weight: "Courier weight-dispute charges, as billed. The owner expects most of them back.",
    cod_remittance_fee: "The courier's fee on each COD payout, on the payout date.",
    payment_fees: "Gateway fee rate on what prepaid customers paid, until the gateway's own export is landed.",
    platform_fees: "From the platform's bills; orders it has not billed yet use the current rate.",
    contribution: "Uses estimated shipping and the expected value of open orders.",
    contribution_after_marketing: "Uses estimated shipping and the expected value of open orders.",
    rto_cost: "Return freight expected from orders that may still come back.",
    cash: "Worked out from the cash flow, not read from a bank statement.",
    cash_in_cod: "COD counts as cash on delivery (no courier payout file yet).",
    output_gst: "GST on open orders is weighted by the chance they are delivered.",
    net_payable: "Uses GST on open orders weighted by the chance they are delivered.",
  };
  const DEFAULT_EST = "Estimate: part of this number is a forecast for orders that are not finished yet.";
  const OWNER_NOTE = "The owner's own number, from Founder > Settings (founder.yaml).";
  const ASSUME = { prepaid_discount_per_order: "Prepaid discount per order", "payment_gateway.fee_pct": "Gateway fee",
    "returns.method": "How open orders are counted", "returns.fallback_rto_rate": "Fallback RTO rates", marketing_other: "Other marketing" };

  const st = { tab: "overview", period: "all", customStart: null, customEnd: null, ueWin: "all_time", ueMode: "all", data: null,
    ord: { mode: "all", outcome: "all", excluded: false, q: "", sort: "date", dir: -1, limit: 200 } };

  /* ------------------------------------------------------------------ small helpers */
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const monthLabel = (m, year = false) => { const [y, mm] = String(m).split("-"); return MON[+mm - 1] ? `${MON[+mm - 1]}${year ? " " + y : ""}` : m; };
  const humanize = (k) => { const s = String(k).replace(/_/g, " ").replace(/\bpct\b/, "%").replace(/\brto\b/i, "RTO").replace(/\bcod\b/i, "COD").replace(/\bavg\b/, "avg."); return s.charAt(0).toUpperCase() + s.slice(1); };
  const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
  function periodRange(p) {
    const t = todayIso(), first = t.slice(0, 8) + "01";
    if (p === "90d") return { start: dates.add(t, -89), end: t };
    if (p === "30d") return { start: dates.add(t, -29), end: t };
    if (p === "14d") return { start: dates.add(t, -13), end: t };
    if (p === "7d") return { start: dates.add(t, -6), end: t };
    if (p === "this_month") return { start: first, end: t };
    if (p === "last_month") { const e = dates.add(first, -1); return { start: e.slice(0, 8) + "01", end: e }; }
    if (p === "custom" && st.customStart && st.customEnd && st.customStart <= st.customEnd) return { start: st.customStart, end: st.customEnd };
    return null;
  }
  const money = (v) => fmt.inrFull(v);
  const bracket = (v) => (ok(v) ? (Math.round(Math.abs(+v)) === 0 ? fmt.inrFull(0) : `(${fmt.inrFull(Math.abs(+v))})`) : "—");
  /** a number cell: money in brackets for costs, red/green and a sign only for profit and loss */
  function amount(v, { cost = false, pl = false, short = false } = {}) {
    if (!ok(v)) return h("span", { class: "fd-na" }, "—");
    if (cost) return h("span", null, bracket(v));
    if (pl) {
      const n = +v, cls = Math.round(n) > 0 ? "fd-pos" : Math.round(n) < 0 ? "fd-neg" : null;
      return h("span", { class: cls }, short ? fmt.inr(n, { sign: true }) : fmt.inrFull(n, { sign: true }));
    }
    return h("span", null, short ? fmt.inr(v) : money(v));
  }
  /** wrap a value node as an estimate: dotted underline + "est." tag, tooltip names the assumption */
  function est(node, note) {
    const w = h("span", { class: "fd-estv" }, node, h("sup", { class: "fd-est", "aria-hidden": "true" }, "est."));
    K.tip(w, { title: "Estimate", body: note || DEFAULT_EST });
    return w;
  }
  function basisWrap(node, basis, note) {
    if (basis === "estimate") return est(node, note);
    return node;
  }
  function labelCell(line) {
    const lab = h("span", { class: "fd-lab" }, line.label || humanize(line.key));
    if (line.basis === "owner") K.tip(lab, { title: "Owner's number", body: line.note || OWNER_NOTE });
    else if (line.basis === "estimate") {
      const t = h("span", { class: "fd-lab" }, lab, h("span", { class: "fd-est fd-est-l" }, "est."));
      K.tip(t, { title: "Estimate", body: line.note || EST_NOTE[line.key] || DEFAULT_EST });
      return t;
    }
    return lab;
  }
  const pill = (text, kind) => h("span", { class: ["pill", kind] }, text);
  const tw = (table, cls) => h("div", { class: ["fd-tw", cls] }, table);
  function empty(el, title, hint) { return K.emptyState(el, { art: "chart", title, hint }); }

  /* ------------------------------------------------------------------ statements (P&L, cash flow, GST) */
  /** months as columns + Total (+ % of net revenue); subtotals bold, costs in brackets */
  function statement(sec, { pct = true, closing = null, costKeys = null, plKeys = PL_KEYS, bifurcate = false } = {}) {
    const months = sec.months || [];
    const cols = 2 + months.length + (pct ? 1 : 0);
    const head = h("tr", null, h("th", { class: "fd-sl" }, "Line"), ...months.map((m) => h("th", { class: "n" }, monthLabel(m, months.length > 12 || m.slice(5) === "01" || m === months[0]))),
      h("th", { class: "n fd-tot" }, "Total"), pct ? h("th", { class: "n" }, "% of net revenue") : null);
    const rows = [];
    let lastSec = null;
    for (const ln of (sec.lines || [])) {
      if (bifurcate && ln.section && ln.section !== lastSec) {
        lastSec = ln.section;
        const secLabel = ln.section === "fixed" ? "Fixed costs & subscriptions (pro-rated by month)" : "Direct & variable (orders + ads)";
        rows.push(h("tr", { class: "fd-hd" }, h("td", { colspan: cols }, secLabel)));
      }
      const isCost = costKeys ? costKeys.has(ln.key) : ln.kind === "cost";
      const isPl = plKeys.has(ln.key) || (ln.kind === "subtotal" && !isCost && plKeys === null);
      const cell = (v) => basisWrap(amount(v, { cost: isCost, pl: isPl }), ln.basis, ln.note || EST_NOTE[ln.key]);
      const displayLine = ln.key === "contribution_after_marketing" ? { ...ln, label: "Profit after ads" } : ln;
      rows.push(h("tr", { class: [ln.kind === "subtotal" && "fd-sub", `fd-l${ln.level || 0}`] },
        h("td", { class: "fd-sl" }, labelCell(displayLine)),
        ...months.map((m) => h("td", { class: "n num" }, amount((ln.values || {})[m], { cost: isCost, pl: isPl }))),
        h("td", { class: "n num fd-tot" }, cell(ln.total)),
        pct ? h("td", { class: "n num fd-pct" }, ok(ln.pct_of_net_revenue) ? (isPl ? fmt.pct(+ln.pct_of_net_revenue) : fmt.pct(Math.abs(+ln.pct_of_net_revenue))) : "—") : null));
    }
    if (closing) {
      const last = months.length ? closing[months[months.length - 1]] : null;
      rows.push(h("tr", { class: "fd-sub fd-close" }, h("td", { class: "fd-sl" }, "Closing cash"),
        ...months.map((m) => h("td", { class: "n num" }, amount(closing[m], { pl: true }))), h("td", { class: "n num fd-tot" }, amount(last, { pl: true })),
        pct ? h("td") : null));
    }
    return tw(h("table", { class: "t wide fd-st" }, h("thead", null, head), h("tbody", null, rows)));
  }

  /* ------------------------------------------------------------------ Overview */
  function headline(d) {
    const H = d.headline || {}, inc = d.income_statement || {}, months = inc.months || [];
    const line = (k) => (inc.lines || []).find((x) => x.key === k);
    const spark = (k) => { const l = line(k); return l ? months.map((m) => +(l.values || {})[m] || 0) : null; };
    const labs = months.map((m) => monthLabel(m, true));
    const share = ok(H.estimate_share) && +H.estimate_share > 0 ? ` ${fmt.pct(H.estimate_share)} of net revenue is still an estimate (orders on the road).` : "";
    const rto = H.rto_rate || {};
    const r = d.range || {};
    const isSingleDay = Boolean(r.start && r.end && r.start === r.end);
    const periodDays = ok(H.period_days) ? +H.period_days : (isSingleDay ? 1 : null);
    const fixedTot = ok(H.fixed_costs_total) ? +H.fixed_costs_total : 0;
    const periodText = r.start && r.end
      ? (isSingleDay ? `on ${fmt.date(r.start, { year: true })}` : `${fmt.range(r.start, r.end)}`)
      : r.start ? `since ${fmt.date(r.start, { year: true })}` : "";
    const since = periodText;
    const catalog = [
      { id: "net_revenue", name: "Net revenue", group: "Money", note: isIndia() ? "Collected from real orders, minus returns and GST" : "Collected from real orders, minus returns and sales tax",
        make: () => ({ id: "fd-nr", label: "Net revenue", num: H.net_revenue, fmt: (v) => fmt.inr(v), spark: spark("net_revenue"), labels: labs, sub: isIndia() ? "after GST and returns" : "after sales tax and returns",
          help: (isIndia() ? "What customers paid on real orders (owner test orders left out), minus the prepaid discount, returns and GST." : "What customers paid on real orders (owner test orders left out), minus returns and sales tax.") + share }) },
      { id: "gross_profit", name: "Gross profit", group: "Money", note: "Net revenue minus the cost of goods",
        make: () => ({ id: "fd-gp", label: "Gross profit", num: H.gross_profit, fmt: (v) => fmt.inr(v, { sign: true }), spark: spark("gross_profit"), labels: labs,
          sub: ok(H.net_revenue) && +H.net_revenue ? `${fmt.pct(H.gross_profit / H.net_revenue)} margin` : null, help: "Net revenue minus what the goods cost (bill of materials)." }) },
      { id: "cam", name: "Profit after ads", group: "Money", note: "Direct profit after GST, COGS, shipping, fees and ads",
        make: () => ({ id: "fd-cam", label: "Profit after ads", num: H.contribution_after_marketing, fmt: (v) => fmt.inr(v, { sign: true }), spark: spark("contribution_after_marketing"), labels: labs,
          sub: "before fixed costs", help: "Direct order economics: net revenue minus COGS, shipping/RTO freight, payment fees and ads. Monthly subscriptions and fixed overhead are bifurcated separately." }) },
      { id: "fixed", name: "Fixed costs", group: "Money", note: "Subscriptions and overhead pro-rated over the month",
        make: () => ({ id: "fd-fix", label: "Fixed costs", num: fixedTot, fmt: (v) => fmt.inr(v),
          sub: isSingleDay ? "pro-rated / month" : (periodDays && periodDays <= 31 ? `pro-rated (${periodDays}d)` : "subscriptions & opex"),
          help: "Subscriptions (Shopify, Shiprocket, Workspace, apps) and recurring fixed costs divided equally across each month's days, plus any dated one-off costs." }) },
      { id: "net_income", name: "Net income", group: "Money", note: "Profit after ads minus pro-rated fixed costs and tax",
        make: () => ({ id: "fd-ni", label: "Net income", num: H.net_income, fmt: (v) => fmt.inr(v, { sign: true }), spark: spark("net_income"), labels: labs,
          sub: isSingleDay ? `after ${fmt.inr(fixedTot)}/day fixed` : since,
          help: "Profit after ads minus pro-rated monthly fixed costs, one-off costs and tax." }) },
      { id: "cash", name: "Cash", group: "Money", note: "Cash worked out from the cash flow",
        make: () => ({ id: "fd-cash", label: "Cash (est.)", num: H.cash, fmt: (v) => fmt.inr(v), sub: "from the cash flow", help: EST_NOTE.cash }) },
      { id: "orders", name: "Real orders", group: "Orders", note: "Orders after owner test orders are left out",
        make: () => ({ id: "fd-ord", label: "Real orders", num: H.orders_real, fmt: fmt.num, sub: ok(H.orders_excluded) && +H.orders_excluded ? `${fmt.num(H.orders_excluded)} test orders left out` : "no test orders",
          help: "Store orders, without the owner's own test orders and orders cancelled before shipping." }) },
      { id: "rto", name: "RTO rate", group: "Orders", note: "Share of finished orders that came back",
        make: () => isIndia() ? ({ id: "fd-rto", label: "RTO: COD · prepaid", value: `${fmt.pct(rto.cod)} · ${fmt.pct(rto.prepaid)}`, sub: "of finished orders",
          help: "Share of finished orders (delivered or returned) that came back to you. Returned orders save GST and return COGS to stock; only forward + reverse freight are lost." }) : ({ id: "fd-rto", label: "Return rate", value: fmt.pct(rto.prepaid), sub: "of finished orders",
          help: "Share of finished orders that came back to you. Returned goods go back to stock; the shipping both ways is lost." }) },
      { id: "cac", name: "Meta CAC", group: "Marketing", note: "Meta spend per real order",
        make: () => ({ id: "fd-cac", label: "Meta CAC", num: H.cac_meta, fmt: (v) => fmt.inr(v), sub: ok(H.meta_spend) ? `${fmt.inr(H.meta_spend)} on Meta` : null,
          help: "Meta ad spend ÷ real orders. Meta's own claimed sales are never used here." }) },
      { id: "be", name: "Break-even ROAS", group: "Marketing", note: "Meta ROAS needed to break even at today's price",
        make: () => ({ id: "fd-be", label: "Break-even ROAS (now)", value: fmt.roas(H.breakeven_roas, { exact: true }),
          sub: ok(H.breakeven_roas_blended) ? `blended since launch ${fmt.roas(H.breakeven_roas_blended, { exact: true })}` : "store price ÷ break-even CAC",
          help: "Measured from your own orders and bills at today's price, mix, RTO and courier costs. Below this ROAS each order's contribution does not pay for the Meta spend it took to get it. The media buyer judges Meta against this number." }) },
      { id: "wd", name: "If disputes come back", group: "Money", note: "Net income if the weight-dispute charges are refunded",
        make: () => ({ id: "fd-wd", label: "If disputes refunded", num: H.net_income_if_weight_disputes_refunded, fmt: (v) => fmt.inr(v, { sign: true }),
          sub: ok(H.weight_disputes) ? `${fmt.inr(H.weight_disputes)} under dispute` : null,
          help: "Net income if the courier refunds the weight-dispute charges. They stay booked as a cost until they come back." }) },
      { id: "recv", name: "COD with the courier", group: "Money", note: "Delivered COD not yet paid out",
        make: () => ({ id: "fd-recv", label: "COD with the courier", num: H.cod_receivable, fmt: (v) => fmt.inr(v), sub: "delivered, not paid out yet",
          help: "Cash on delivery the courier has collected on delivered orders but not yet paid out to you." }) },
    ];
    const ni = +H.net_income || 0, cam = +H.contribution_after_marketing || 0;
    const text = since ? `Business ledger · ${since}` : "Business ledger";
    return K.takeaway({
      headline: { text },
      verdict: isSingleDay ? (cam >= 0 ? "good" : "bad") : (ni >= 0 ? "good" : cam >= 0 ? "attention" : "bad"),
      status: isSingleDay ? (cam >= 0 ? "Profitable after ads" : "Losing after ads") : (ni >= 0 ? "Making money" : cam >= 0 ? "Covers ads, not fixed costs" : "Losing money"),
      say: "Real money only: store orders minus test orders, never Meta's claimed sales." + share,
      notes: (d.warnings || []).slice(0, 3),
      metricsKey: "founder", max: 10, catalog,
      defaults: ["net_revenue", "gross_profit", "cam", "fixed", "net_income", "cash", "orders", "rto", "cac", "be"],
    });
  }

  function monthsCard(d) {
    const inc = d.income_statement || {}, months = inc.months || [], box = h("div");
    const v = (k, m) => { const l = (inc.lines || []).find((x) => x.key === k); return l ? Math.abs(+(l.values || {})[m] || 0) : 0; };
    const card = K.card({ id: "months", title: "Where each month's net revenue went", span: 8, body: box,
      help: "Each column is one month's net revenue, split into goods, shipping and fees, marketing, fixed costs and what was left." });
    if (!months.length) { empty(box, "No months yet"); return card; }
    const rows = months.map((m) => {
      const goods = v("cogs", m), ship = v("shipping", m) + v("cod_remittance_fee", m) + v("payment_fees", m) + v("platform_fees", m);
      const mkt = v("marketing_meta", m) + v("marketing_influencer", m) + v("marketing_other", m);
      const fixed = ["opex_employees", "opex_software", "opex_rent", "opex_professional", "opex_other", "opex_one_off"].reduce((a, k) => a + v(k, m), 0);
      const ni = (() => { const l = (inc.lines || []).find((x) => x.key === "net_income"); return l ? +(l.values || {})[m] || 0 : 0; })();
      return { label: monthLabel(m, true), short: monthLabel(m), parts: { goods, ship, mkt, fixed, left: Math.max(0, ni) } };
    });
    K.charts.stacked(box, rows, { keys: [{ key: "goods", name: "Goods" }, { key: "ship", name: "Shipping and fees" }, { key: "mkt", name: "Marketing" },
      { key: "fixed", name: "Fixed costs" }, { key: "left", name: "Left over" }],
    colors: ["var(--s5)", "var(--s3)", "var(--c1)", "var(--s6)", "var(--pos)"], fmt: (x) => fmt.inr(x), labelCol: "Month", height: 250,
    label: "Net revenue by month, split by where it went" });
    return card;
  }

  function niCard(d) {
    const inc = d.income_statement || {}, months = inc.months || [], box = h("div");
    const l = (inc.lines || []).find((x) => x.key === "net_income");
    const card = K.card({ id: "ni", title: "Net income by month", span: 4, body: box, help: "Green months made money after everything; red months lost money." });
    if (!l || !months.length) { empty(box, "No months yet"); return card; }
    K.charts.vbars(box, months.map((m) => { const x = +(l.values || {})[m] || 0; return { label: monthLabel(m, true), short: monthLabel(m), value: x, tone: x >= 0 ? "pos" : "neg" }; }),
      { fmt: (x) => fmt.inr(x, { sign: true }), labelCol: "Month", valueCol: "Net income", height: 250, label: "Net income by month" });
    return card;
  }

  function waterfallCard(d) {
    const inc = d.income_statement || {}, box = h("div");
    const t = (k) => { const l = (inc.lines || []).find((x) => x.key === k); return l ? +l.total || 0 : 0; };
    const card = K.card({ id: "wf", title: "From gross sales to net income", span: 12, body: box,
      help: "The whole period: what came in, then each cost that came off. Estimates (open orders, missing freight) are inside these totals." });
    if (!(inc.lines || []).length) { empty(box, "No income statement yet"); return card; }
    const opex = ["opex_employees", "opex_software", "opex_rent", "opex_professional", "opex_other", "opex_one_off", "depreciation", "income_tax"].reduce((a, k) => a + Math.abs(t(k)), 0);
    K.charts.waterfall(box, [
      { label: "Gross sales", value: t("gross_sales"), total: true },
      { label: "Discounts", value: -Math.abs(t("discounts")) },
      { label: "Returns", value: -Math.abs(t("returns")), note: "estimate for open orders" },
      { label: isIndia() ? "GST" : "Sales tax", value: -Math.abs(t("gst_collected")) },
      { label: "Net revenue", value: t("net_revenue"), total: true },
      { label: "Goods", value: -Math.abs(t("cogs")) },
      { label: "Shipping", value: -Math.abs(t("shipping")) },
      { label: "Fees", value: -(Math.abs(t("cod_remittance_fee")) + Math.abs(t("payment_fees")) + Math.abs(t("platform_fees"))) },
      { label: "Marketing", value: -(Math.abs(t("marketing_meta")) + Math.abs(t("marketing_influencer")) + Math.abs(t("marketing_other"))) },
      { label: "Profit after ads", value: t("contribution_after_marketing"), total: true },
      { label: "Fixed & tax", value: -opex, note: "subscriptions pro-rated by month" },
      { label: "Net income", value: t("net_income"), total: true },
    ], { height: 260, label: "From gross sales to net income" });
    return card;
  }

  function warningsCard(d, ctx, reload) {
    const items = (d.warning_items && d.warning_items.length)
      ? d.warning_items
      : (d.warnings || []).map((w) => ({ key: "", text: String(w) }));
    const resolved = d.resolved_warnings || [];
    const box = h("div", { class: "fd-wbox" });
    let showResolved = false;

    const renderList = () => {
      box.replaceChildren();
      if (items.length) {
        const ul = h("ul", { class: "fd-warn" });
        for (const it of items) {
          const li = h("li", { class: "fd-wrow" });
          const main = h("div", { class: "fd-wmain" },
            h("span", { class: "fd-wtxt" }, it.text),
            h("button", {
              type: "button",
              class: "btn line sm fd-wbtn",
              onclick: () => openComposer(),
            }, "Resolve"));
          const formHost = h("div", { class: "fd-wform", hidden: true });
          const openComposer = () => {
            if (!formHost.hidden) { formHost.hidden = true; formHost.replaceChildren(); return; }
            const ta = h("textarea", {
              class: "field fd-wta",
              rows: "2",
              maxlength: "600",
              placeholder: "Add context (e.g. refunded via gateway, courier dispute approved, already accounted for…)",
            });
            const topicChk = h("input", { type: "checkbox" });
            const memChk = h("input", { type: "checkbox", checked: true });
            const saveBtn = h("button", { type: "button", class: "btn primary sm" }, "Save & resolve");
            const cancelBtn = h("button", { type: "button", class: "btn text sm", onclick: () => { formHost.hidden = true; formHost.replaceChildren(); } }, "Cancel");
            const submit = async () => {
              const note = ta.value.trim();
              if (!note) { toast("Add a short note explaining the context.", "warn"); ta.focus(); return; }
              saveBtn.disabled = true;
              saveBtn.textContent = "Saving…";
              try {
                await ctx.api("/api/desk/founder/warnings/resolve", {
                  method: "POST",
                  body: { key: it.key || undefined, text: it.text, note, match_topic: !!topicChk.checked, save_to_memory: !!memChk.checked },
                });
                toast(memChk.checked ? "Resolved & saved context to AI memory." : "Resolved with context.", "ok");
                await reload();
              } catch (e) {
                saveBtn.disabled = false;
                saveBtn.textContent = "Save & resolve";
                toast(e.message || "Could not save resolution.", "err");
              }
            };
            saveBtn.addEventListener("click", submit);
            ta.addEventListener("keydown", (ev) => {
              if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") { ev.preventDefault(); submit(); }
              else if (ev.key === "Escape") { formHost.hidden = true; formHost.replaceChildren(); }
            });
            formHost.replaceChildren(
              ta,
              h("div", { class: "fd-wopts" },
                h("label", { class: "fd-wchk" }, memChk, h("span", null, "Save to AI memory")),
                h("label", { class: "fd-wchk" }, topicChk, h("span", null, "Stay resolved if counts change"))),
              h("div", { class: "fd-wacts" }, saveBtn, cancelBtn));
            formHost.hidden = false;
            ta.focus();
          };
          li.append(h("span", { class: "fd-wi", "aria-hidden": "true" }, "!"), h("div", { class: "fd-wcol" }, main, formHost));
          ul.append(li);
        }
        box.append(ul);
      } else {
        box.append(h("p", { class: "fd-muted" }, resolved.length ? "All checks resolved." : "No warnings."));
      }

      if (resolved.length) {
        const tog = h("button", {
          type: "button",
          class: "btn text sm fd-wres-tog",
          "aria-expanded": String(showResolved),
          onclick: () => { showResolved = !showResolved; renderList(); },
        }, showResolved ? `Hide resolved (${resolved.length})` : `Show resolved (${resolved.length})`);
        box.append(h("div", { class: "fd-wres-bar" }, tog));

        if (showResolved) {
          const rlist = h("ul", { class: "fd-warn fd-warn-res" });
          for (const r of resolved) {
            const editHost = h("div", { class: "fd-wform", hidden: true });
            const openEdit = () => {
              if (!editHost.hidden) { editHost.hidden = true; editHost.replaceChildren(); return; }
              const ta = h("textarea", { class: "field fd-wta", rows: "2", maxlength: "600" });
              ta.value = r.note || "";
              const saveBtn = h("button", { type: "button", class: "btn primary sm" }, "Update context");
              const cancelBtn = h("button", { type: "button", class: "btn text sm", onclick: () => { editHost.hidden = true; editHost.replaceChildren(); } }, "Cancel");
              saveBtn.addEventListener("click", async () => {
                const note = ta.value.trim();
                if (!note) { toast("Context note cannot be empty.", "warn"); return; }
                saveBtn.disabled = true;
                try {
                  await ctx.api("/api/desk/founder/warnings/resolve", {
                    method: "POST",
                    body: { key: r.key, text: r.text, note, match_topic: !!r.match_topic, save_to_memory: false },
                  });
                  toast("Context updated.", "ok");
                  await reload();
                } catch (e) { saveBtn.disabled = false; toast(e.message, "err"); }
              });
              editHost.replaceChildren(ta, h("div", { class: "fd-wacts" }, saveBtn, cancelBtn));
              editHost.hidden = false;
              ta.focus();
            };
            const reopenBtn = h("button", {
              type: "button",
              class: "btn text sm",
              onclick: async () => {
                try {
                  await ctx.api("/api/desk/founder/warnings/reopen", { method: "POST", body: { key: r.key } });
                  toast("Reopened check.", "ok");
                  await reload();
                } catch (e) { toast(e.message, "err"); }
              },
            }, "Reopen");
            const editBtn = h("button", { type: "button", class: "btn text sm", onclick: openEdit }, "Edit");
            const when = r.resolved_at ? `${fmt.date(r.resolved_at)} ${String(r.resolved_at).slice(11, 16)}` : "";
            rlist.append(h("li", { class: "fd-wrow is-res" },
              h("span", { class: "fd-wi is-ok", "aria-hidden": "true" }, "✓"),
              h("div", { class: "fd-wcol" },
                h("div", { class: "fd-wmain" },
                  h("span", { class: "fd-wtxt" }, r.text),
                  h("span", { class: "fd-wrbtns" }, editBtn, reopenBtn)),
                h("div", { class: "fd-wnote" },
                  h("b", null, "Context: "), r.note || "",
                  h("small", { class: "fd-wmeta" }, [when, r.saved_to_memory ? "Saved to AI memory" : null, r.match_topic ? "Topic rule" : null].filter(Boolean).join(" · "))),
                editHost)));
          }
          box.append(rlist);
        }
      }
    };
    renderList();

    const sub = items.length
      ? `${items.length}${resolved.length ? ` · ${resolved.length} resolved` : ""}`
      : (resolved.length ? `${resolved.length} resolved` : null);
    return K.card({ id: "warn", title: "Check these", span: 6, body: box, sub, help: "Resolve items with context so your ledger notes and AI memory stay up to date." });
  }

  function sourcesCard(d) {
    const S = d.sources || [];
    const t = h("table", { class: "t fd-src" }, h("thead", null, h("tr", null, h("th", null, "Source"), h("th", { class: "n" }, "Rows"), h("th", null, "Newest"), h("th", null, "Status"), h("th", null, "Note"))),
      h("tbody", null, S.map((s) => h("tr", null, h("td", null, s.name), h("td", { class: "n num" }, fmt.num(s.rows)), h("td", { class: "num" }, s.last ? fmt.date(s.last, { year: true }) : "—"),
        h("td", null, pill(s.status === "ok" ? "OK" : s.status === "warn" ? "Check" : String(s.status || "—"), s.status === "ok" ? "pos" : s.status === "warn" ? "warn" : "neg")),
        h("td", { class: "fd-note" }, s.note || "")))));
    return K.card({ id: "sources", title: "Where the numbers come from", span: 6, body: S.length ? tw(t) : h("p", { class: "fd-muted" }, "No sources listed."),
      help: "Every file the report reads, how many rows it has and its newest day." });
  }

  function assumptionValue(v, key = "") {
    if (v === null || v === undefined) return "—";
    const k = String(key || "").toLowerCase();
    if (typeof v === "number") {
      if (/_days$/.test(k)) return `${fmt.num(v)} days`;
      if (/_orders$|_count$|_kits$|_units$/.test(k)) return fmt.num(v);
      return v > 0 && v < 1 ? fmt.pct(v) : fmt.inrFull(v);
    }
    if (typeof v === "object") return Object.entries(v).map(([kk, x]) => `${humanize(kk)} ${typeof x === "number" && x < 1 ? fmt.pct(x) : x}`).join(" · ");
    return String(v).replace(/_/g, " ");
  }
  function assumptionsCard(d, go) {
    const A = d.assumptions || [];
    const t = h("table", { class: "t fd-asm" }, h("thead", null, h("tr", null, h("th", null, "Assumption"), h("th", null, "Value"), h("th", null, "Source"), h("th", null, "In their words"), h("th", null, "Date"))),
      h("tbody", null, A.map((a) => h("tr", null, h("td", null, ASSUME[a.key] || humanize(String(a.key).split(".").pop())), h("td", { class: "num" }, assumptionValue(a.value, a.key)),
        h("td", null, a.basis === "owner" ? pill("Owner", "hold") : a.basis === "estimate" ? pill("Estimate", "warn") : pill("Fact", "pos")),
        h("td", { class: "fd-note" }, a.said ? `“${a.said}”` : ""), h("td", { class: "num" }, a.date ? fmt.date(a.date) : "")))));
    return K.card({ id: "assume", title: "Owner facts and assumptions", span: 12, body: A.length ? tw(t) : h("p", { class: "fd-muted" }, "None yet."),
      tools: [h("button", { type: "button", class: "btn line sm", onclick: () => go("settings") }, "Change in Settings")],
      help: "Facts the systems do not record, in the owner's words, and the rules used for estimates. Owner facts win over the data." });
  }

  /** Interactive zero-latency profit simulator: drag Meta CAC, COD RTO %, Prepaid mix % or Monthly orders
      to see exact unit contribution, break-even ROAS and monthly net profit update live. */
  function profitLeversCard(d) {
    const be = (d.break_even || {}).current, H = d.headline || {};
    if (!be || !be.per_mode) return null;
    const pm = be.per_mode || {};
    const cod = pm.cod || {}, pre = pm.prepaid || {};
    const codDel = +(cod.delivered || {}).contribution || 0, codRtoCost = +(cod.rto || {}).contribution || 0;
    const preDel = +(pre.delivered || {}).contribution || 0, preRtoCost = +(pre.rto || {}).contribution || 0;
    const basePreRto = ok(pre.rto_rate) ? +pre.rto_rate : 0.03;
    const baseCodRto = ok(cod.rto_rate) ? +cod.rto_rate : 0.12;
    const basePreMix = ok((be.mix || {}).prepaid) ? +be.mix.prepaid : 0.4;
    const baseCac = ok(H.cac_meta) && +H.cac_meta > 0 ? Math.round(+H.cac_meta) : Math.round(+be.cac || 1000);
    const af = be.after_fixed_costs || {};
    const fixedMo = ok(af.fixed_costs_month) ? +af.fixed_costs_month : 0;
    const baseOrders = Math.max(10, Math.round(+af.orders_per_month || ((+H.orders_real || 30) / Math.max(1, ((d.income_statement || {}).months || []).length))));
    const price = ok(be.price) && +be.price > 0 ? +be.price : 1000;
    const metaVal = ok(be.meta_value_per_purchase) && +be.meta_value_per_purchase > 0 ? +be.meta_value_per_purchase : price;

    const sim = { cac: baseCac, codRto: +(baseCodRto * 100).toFixed(1), preMix: Math.round(basePreMix * 100), orders: baseOrders };
    const evalSim = (x) => {
      const rCod = x.codRto / 100, mPre = x.preMix / 100, mCod = 1 - mPre;
      const expCod = (1 - rCod) * codDel + rCod * codRtoCost;
      const expPre = (1 - basePreRto) * preDel + basePreRto * preRtoCost;
      const contrib = mPre * expPre + mCod * expCod;
      const netPerOrder = contrib - x.cac;
      const monthlyNet = netPerOrder * x.orders - fixedMo;
      const beRoas = contrib > 0 ? metaVal / contrib : null;
      return { contrib, netPerOrder, monthlyNet, beRoas, beCac: Math.max(0, contrib) };
    };
    const base = evalSim(sim);

    const outBox = h("div", { class: "fd-sim-out" });
    const sliders = h("div", { class: "fd-sim-grid" });
    const inputs = {};
    const vals = {};

    const drawOut = () => {
      const cur = evalSim(sim);
      const diff = cur.monthlyNet - base.monthlyNet;
      const changed = Math.abs(diff) >= 50 || Math.abs(cur.contrib - base.contrib) >= 1;
      const cells = [
        { lab: "Contribution / order", v: fmt.inrFull(cur.contrib, { sign: true }), tone: cur.contrib >= 0 ? "pos" : "neg",
          sub: changed ? `was ${fmt.inrFull(base.contrib)}` : "before Meta ads" },
        { lab: "Break-even ROAS", v: cur.beRoas ? fmt.roas(cur.beRoas, { exact: true }) : "—", tone: null,
          sub: `b/e CAC ${fmt.inrFull(cur.beCac)}` },
        { lab: "Left / order after Meta", v: fmt.inrFull(cur.netPerOrder, { sign: true }), tone: cur.netPerOrder >= 0 ? "pos" : "neg",
          sub: `at ${fmt.inrFull(sim.cac)} CAC` },
        { lab: "Monthly profit (after fixed)", v: fmt.inr(cur.monthlyNet, { sign: true }), tone: cur.monthlyNet >= 0 ? "pos" : "neg",
          sub: changed ? `${fmt.inr(diff, { sign: true })}/mo vs current` : `${fmt.num(sim.orders)} orders · ${fmt.inr(fixedMo)} fixed` },
      ];
      outBox.replaceChildren(...cells.map((c) => h("div", { class: "fd-sim-kpi" },
        h("span", { class: "fd-sim-kl" }, c.lab),
        h("b", { class: ["fd-sim-kv", "num", c.tone && ("fd-" + c.tone)] }, c.v),
        h("small", { class: "fd-sim-ks num" }, c.sub))));
    };

    const addSlider = (key, label, min, max, step, fmtVal, note) => {
      const vEl = h("b", { class: "num" }, fmtVal(sim[key]));
      const inp = h("input", { type: "range", min: String(min), max: String(max), step: String(step), value: String(sim[key]), "aria-label": label });
      inp.addEventListener("input", () => { sim[key] = +inp.value; vEl.textContent = fmtVal(sim[key]); drawOut(); });
      inputs[key] = inp; vals[key] = { el: vEl, fmt: fmtVal };
      sliders.append(h("label", { class: "fd-sim-sl" },
        h("span", { class: "fd-sim-sh" }, h("span", null, label), vEl),
        inp,
        note ? h("small", null, note) : null));
    };

    const cacMin = Math.max(100, Math.round(Math.min(baseCac, +be.cac || baseCac) * 0.4 / 50) * 50);
    const cacMax = Math.max(cacMin + 500, Math.round(Math.max(baseCac, +be.cac || baseCac) * 1.5 / 50) * 50);
    addSlider("cac", "Meta CAC (spend ÷ real orders)", cacMin, cacMax, 25, (v) => fmt.inrFull(v), `Current ${fmt.inrFull(baseCac)} · b/e ${fmt.inrFull(be.cac)}`);
    if (isIndia()) addSlider("codRto", "COD RTO rate", 0, Math.max(35, Math.ceil(baseCodRto * 100 + 10)), 0.5, (v) => `${(+v).toFixed(1)}%`, `Current ${(baseCodRto * 100).toFixed(1)}%`);
    if (isIndia()) addSlider("preMix", "Prepaid order share", 0, 100, 1, (v) => `${Math.round(v)}%`, `Current ${Math.round(basePreMix * 100)}% prepaid`);
    addSlider("orders", "Real orders / month", Math.max(10, Math.round(baseOrders * 0.4)), Math.max(baseOrders * 3, 200), 5, (v) => fmt.num(v), `Current ~${fmt.num(baseOrders)}/mo`);

    const resetBtn = h("button", { type: "button", class: "btn line sm", onclick: () => {
      sim.cac = baseCac; sim.codRto = +(baseCodRto * 100).toFixed(1); sim.preMix = Math.round(basePreMix * 100); sim.orders = baseOrders;
      for (const k of Object.keys(inputs)) { inputs[k].value = String(sim[k]); vals[k].el.textContent = vals[k].fmt(sim[k]); }
      drawOut();
    } }, "Reset to actuals");
    const beBtn = h("button", { type: "button", class: "btn line sm", onclick: () => {
      const target = Math.max(cacMin, Math.min(cacMax, Math.round((+be.cac || baseCac) / 25) * 25));
      sim.cac = target; inputs.cac.value = String(target); vals.cac.el.textContent = vals.cac.fmt(target); drawOut();
    } }, "Test b/e CAC");

    drawOut();
    return K.card({
      id: "levers-sim",
      title: "What moves profit? (live unit simulator)",
      span: 12,
      tools: [beBtn, resetBtn],
      help: (isIndia() ? "Slide Meta CAC, COD RTO, prepaid share or order volume." : "Slide Meta CAC or order volume.") + " Uses your exact current delivered contribution and " + (isIndia() ? "RTO" : "return") + " cost from the ledger — nothing is saved.",
      body: h("div", { class: "fd-sim" }, outBox, sliders),
    });
  }

  function overview(el, d, go, ctx, reload) {
    el.append(headline(d));
    K.layout(el, "founder", [profitLeversCard(d), waterfallCard(d), monthsCard(d), niCard(d), warningsCard(d, ctx, reload), sourcesCard(d), assumptionsCard(d, go)].filter(Boolean));
  }

  /* ------------------------------------------------------------------ P&L, cash flow, balance sheet, GST */
  function plTab(el, d) {
    const inc = d.income_statement || {};
    if (!(inc.lines || []).length) return empty(el, "No income statement yet");
    const H = d.headline || {}, sv = ((d.sensitivity || {}).shipping_rates_include_gst) || null;
    const pDays = ok(H.period_days) ? +H.period_days : null;
    const kp = [
      K.kpi({ id: "fd-pl-cam", label: "Profit after ads", num: H.contribution_after_marketing, fmt: (v) => fmt.inr(v, { sign: true }),
        sub: "direct: orders + ads", help: "Net revenue minus COGS, shipping/RTO, payment fees and ads — before monthly subscriptions and fixed overhead." }),
      K.kpi({ id: "fd-pl-fix", label: "Fixed costs", num: H.fixed_costs_total, fmt: (v) => fmt.inr(v),
        sub: pDays && pDays <= 31 ? `pro-rated (${pDays}d)` : "subscriptions & opex",
        help: "Monthly subscriptions and recurring fixed costs divided equally across each month's calendar days, plus one-off costs." }),
      K.kpi({ id: "fd-pl-ni", label: "Net income", num: H.net_income, fmt: (v) => fmt.inr(v, { sign: true }), sub: "after fixed & tax" }),
    ];
    if (ok(H.net_income_if_weight_disputes_refunded) && +H.weight_disputes > 0) kp.push(K.kpi({ id: "fd-pl-wd", label: "If disputes refunded", num: H.net_income_if_weight_disputes_refunded,
      fmt: (v) => fmt.inr(v, { sign: true }), sub: `${fmt.inr(H.weight_disputes || 0)} under dispute`, help: EST_NOTE.ship_weight }));
    if (sv && ok(sv.net_income_other_reading)) kp.push(K.kpi({ id: "fd-pl-gst", label: sv.setting ? "If courier figures were before GST" : "If courier figures included GST",
      num: sv.net_income_other_reading, fmt: (v) => fmt.inr(v, { sign: true }), sub: sv.owner_confirmed ? "the owner confirmed the reading used" : "owner to confirm which is right",
      help: `${sv.note} Shipping as shown: ${fmt.inrFull(sv.shipping_as_shown)} now, ${fmt.inrFull(sv.shipping_as_shown_other_reading)} under the other reading.` }));
    el.append(K.kpis(kp));
    el.append(K.card({ id: "pl", title: "Income statement", span: 12, body: statement(inc, { bifurcate: true }),
      sub: `${(inc.months || []).length} month${(inc.months || []).length === 1 ? "" : "s"}`, help: "Direct order & ad costs sit above Profit after ads; subscriptions and fixed costs are pro-rated across each month below." }));
  }

  function cashTab(el, d) {
    const cf = d.cash_flow || {};
    if (!(cf.lines || []).length) return empty(el, "No cash flow yet");
    const months = cf.months || [], cl = cf.closing_cash || {};
    const last = months.length ? cl[months[months.length - 1]] : null;
    el.append(K.kpis([K.kpi({ id: "fd-cl", label: "Closing cash (est.)", num: last, fmt: (v) => fmt.inr(v), sub: months.length ? `end of ${monthLabel(months[months.length - 1], true)}` : null, help: EST_NOTE.cash })]));
    el.append(K.card({ id: "cf", title: "Cash flow", span: 12, body: statement(cf, { pct: false, closing: cl, plKeys: new Set(["operating", "investing", "financing", "net_change"]) }),
      help: "Money in and out by month: prepaid at order, COD when delivered, stock when bought, GST paid the month after. Costs in brackets." }));
  }

  function balanceTab(el, d) {
    const b = d.balance_sheet;
    if (!b) return empty(el, "No balance sheet yet");
    const T = b.totals || {}, chk = +b.check || 0, good = Math.abs(chk) < 1;
    const sec = (title, rows, total) => [h("tr", { class: "fd-hd" }, h("td", { colspan: 2 }, title)),
      ...(rows || []).map((r) => h("tr", { class: "fd-l1" }, h("td", { class: "fd-sl" }, labelCell(r)), h("td", { class: "n num" }, basisWrap(amount(r.value), r.basis, r.note || EST_NOTE[r.key])))),
      h("tr", { class: "fd-sub" }, h("td", { class: "fd-sl" }, `Total ${title.toLowerCase()}`), h("td", { class: "n num" }, amount(total)))];
    const t = h("table", { class: "t wide fd-st fd-bs" }, h("thead", null, h("tr", null, h("th", null, `As of ${fmt.date(b.as_of, { year: true })}`), h("th", { class: "n" }, "Amount"))),
      h("tbody", null, sec("Assets", b.assets, T.assets), sec("Liabilities", b.liabilities, T.liabilities), sec("Equity", b.equity, T.equity)));
    const badge = h("span", { class: ["fd-check", good ? "ok" : "bad"], role: "status" }, good ? "✓ Balances" : `Off by ${fmt.inrFull(chk)}`);
    K.tip(badge, { title: "Balance check", body: `Assets ${fmt.inrFull(T.assets)} − liabilities ${fmt.inrFull(T.liabilities)} − equity ${fmt.inrFull(T.equity)} = ${fmt.inrFull(chk)}. It must be 0.` });
    el.append(K.card({ id: "bs", title: "Balance sheet", span: 12, tools: [badge], body: tw(t),
      help: "What the business owns, what it owes, and the founder's share. Assets must equal liabilities plus equity." }));
  }

  function gstTab(el, d) {
    const g = d.gst || {};
    if (!(g.lines || []).length) return empty(el, "No GST ledger yet");
    const LAB = { output_gst: "Output GST on sales", itc_ads: "Input credit: Meta ads", itc_cogs: "Input credit: goods", itc_shipping: "Input credit: shipping",
      itc_gateway: "Input credit: payment fees", net_payable: "Net GST payable" };
    const sec = { months: g.months, lines: g.lines.map((l) => ({ ...l, label: l.label || LAB[l.key] || humanize(l.key), kind: l.key === "net_payable" ? "subtotal" : l.key.startsWith("itc") ? "cost" : "revenue", level: l.key === "net_payable" || l.key === "output_gst" ? 0 : 1 })) };
    const np = g.lines.find((l) => l.key === "net_payable");
    el.append(K.kpis([K.kpi({ id: "fd-gstp", label: "Net GST for the period", num: np ? np.total : null, fmt: (v) => fmt.inr(v), sub: np && +np.total < 0 ? "credit carried forward" : "to pay", help: "Output GST on sales minus the input credit on ads, goods, shipping and fees. Below 0 is credit you carry forward." })]));
    el.append(K.card({ id: "gst", title: "GST ledger", span: 12, body: statement(sec, { pct: false, plKeys: new Set() }),
      help: "Input credits are in brackets: they come off the GST you collected. Input credit on goods is a simple 18% of the cost of goods sold." }));
  }

  /* ------------------------------------------------------------------ Unit economics */
  const UE_ROWS = [["orders", "Orders", "count"], ["price", "Price (incl. GST)"], ["discount", "Discount", "cost"], ["gst", "GST", "cost"], ["net_revenue", "Net revenue", "sub"],
    ["cogs", "Goods", "cost"], ["ship_forward", "Forward freight", "cost"], ["cod_fee", "COD fee", "cost"], ["weight", "Weight-dispute charges", "cost"],
    ["rto_cost", "RTO return freight (expected)", "cost"], ["gateway", "Gateway fee", "cost"], ["platform", "Platform transaction fee", "cost"],
    ["cod_remittance_fee", "COD remittance fee", "cost"], ["contribution", "Contribution", "pl"],
    ["cac_meta", "Meta CAC", "cost"], ["contribution_after_marketing", "After marketing", "pl"]];
  const OUT_ROWS = [["orders", "Orders", "count"], ["price", "Price (incl. GST)"], ["collected", "Collected"], ["gst", "GST paid", "cost"],
    ["gst_saved", "GST saved (not owed)", "back"], ["net_revenue", "Net revenue", "sub"],
    ["cogs", "Goods", "cost"], ["cogs_recovered", "Goods returned to stock", "back"], ["packaging_lost", "Goods lost on return", "cost"],
    ["ship_forward", "Forward freight", "cost"],
    ["cod_fee_charged", "COD fee charged", "cost"], ["cod_fee_reversed", "COD fee reversed", "back"], ["weight", "Weight-dispute charges", "cost"],
    ["rto_freight", "Return freight", "cost"], ["gateway", "Gateway fee", "cost"], ["platform", "Platform fee", "cost"],
    ["cod_remittance_fee", "COD remittance fee", "cost"], ["contribution", "Left per order", "pl"]];
  const CASES = [["cod_delivered", "COD, delivered"], ["prepaid_delivered", "Prepaid, delivered"], ["cod_rto", "COD, comes back (RTO)"], ["prepaid_rto", "Prepaid, comes back (RTO)"]];
  const pct1 = (v) => (ok(v) ? `${(+v * 100).toFixed(1)}%` : "—");

  /** one case of the current break-even model as waterfall steps (economic basis: costs before GST where it is credited) */
  function caseSteps(pm, key) {
    const [mode, kind] = key.split("_");
    const m = (pm || {})[mode] || {};
    if (kind === "delivered") {
      const x = m.delivered || {};
      return [{ label: "Price", value: +x.price || 0, total: true }, { label: "Discount", value: -Math.abs(+x.discount || 0) }, { label: isIndia() ? "GST" : "Sales tax", value: -Math.abs(+x.gst || 0) },
        { label: "Net revenue", value: +x.net_revenue || 0, total: true }, { label: "Goods", value: -Math.abs(+x.goods || 0) },
        { label: "Freight", value: -Math.abs(+x.forward_freight || 0) }, { label: "COD fee", value: -Math.abs(+x.cod_fee || 0) },
        { label: "Weight", value: -Math.abs(+x.weight || 0), note: "under dispute" }, { label: "Gateway", value: -Math.abs(+x.gateway || 0) },
        { label: "Platform", value: -Math.abs(+x.platform || 0) }, { label: "Payout fee", value: -Math.abs(+x.cod_remittance_fee || 0) },
        { label: "Left", value: +x.contribution || 0, total: true }];
    }
    const x = m.rto || {};
    return [{ label: "Freight out", value: -Math.abs(+x.forward_freight || 0) }, { label: "COD fee", value: -Math.abs(+x.cod_fee_charged || 0) },
      { label: "Fee reversed", value: Math.abs(+x.cod_fee_reversed || 0) }, { label: "Return freight", value: -Math.abs(+x.rto_freight || 0) },
      { label: "Goods lost", value: -Math.abs(+x.packaging_lost || 0) }, { label: "Weight", value: -Math.abs(+x.weight || 0) },
      { label: "Gateway", value: -Math.abs(+x.gateway || 0) }, { label: "Platform", value: -Math.abs(+x.platform || 0) },
      { label: "One RTO costs", value: +x.contribution || 0, total: true }];
  }

  function breakEvenCards(el, d) {
    const be = d.break_even;
    if (!be || !be.current) return;
    const c = be.current, b = be.blended || {}, pm = c.per_mode || {}, af = c.after_fixed_costs || {}, wr = c.if_weight_disputes_refunded || {};
    el.append(K.kpis([
      K.kpi({ id: "fd-be-now", label: "Break-even ROAS now", value: fmt.roas(c.roas, { exact: true }), sub: `cost per order ${fmt.inr(c.cac)} at ${fmt.inr(c.price)}`,
        help: "Today's kit price, the last 30 days' prepaid/COD mix, your RTO rates and your courier bills. The media buyer judges Meta against this." }),
      K.kpi({ id: "fd-be-bl", label: "Blended since launch", value: fmt.roas(b.roas, { exact: true }), sub: `cost per order ${fmt.inr(b.cac)}, ${fmt.num(b.orders)} orders`,
        help: b.note || "Every real order since launch, at both prices." }),
      K.kpi({ id: "fd-be-fx", label: "After fixed costs", value: fmt.roas(af.roas, { exact: true }), sub: `${fmt.inr(af.fixed_costs_month)} a month over ${fmt.num(af.orders_per_month)} orders`,
        help: af.note || "Fixed monthly costs spread over the current order rate." }),
      K.kpi({ id: "fd-be-wd", label: "If disputes come back", value: fmt.roas(wr.roas, { exact: true }), sub: `cost per order ${fmt.inr(wr.cac)}`, help: EST_NOTE.ship_weight }),
    ]));
    // blended vs current, side by side
    const modeCell = (m, f) => h("td", { class: "n num" }, f((pm[m] || {})));
    const rowsBE = [
      ["Kit price (what Meta records)", money(c.price), "—"],
      ["Break-even cost per order (CAC)", money(c.cac), money(b.cac)],
      ["Break-even ROAS", fmt.roas(c.roas, { exact: true }), fmt.roas(b.roas, { exact: true })],
      ["ROAS on Meta's own value per purchase", fmt.roas(c.roas_at_meta_value, { exact: true }), fmt.roas(b.roas, { exact: true })],
      ["Meta value per purchase", money(c.meta_value_per_purchase), money(b.meta_value_per_purchase)],
      ["Store gross per order", money(c.store_gross_per_order), money(b.store_gross_per_order)],
      ["Prepaid share of orders", pct1((c.mix || {}).prepaid), "—"],
    ];
    const cmp = h("table", { class: "t fd-gt" }, h("thead", null, h("tr", null, h("th", null, ""), h("th", { class: "n" }, `Current (last ${c.window_days} days)`), h("th", { class: "n" }, "Blended since launch"))),
      h("tbody", null, rowsBE.map(([a, x, y]) => h("tr", null, h("td", null, a), h("td", { class: "n num" }, x), h("td", { class: "n num" }, y)))));
    const modes = h("table", { class: "t fd-gt" }, h("thead", null, h("tr", null, h("th", null, "Per order, current"), h("th", { class: "n" }, "COD"), h("th", { class: "n" }, "Prepaid"))),
      h("tbody", null,
        h("tr", null, h("td", null, "Collected"), modeCell("cod", (x) => money(x.collected)), modeCell("prepaid", (x) => money(x.collected))),
        h("tr", null, h("td", null, "RTO rate"), modeCell("cod", (x) => pct1(x.rto_rate)), modeCell("prepaid", (x) => pct1(x.rto_rate))),
        h("tr", null, h("td", null, "Left when delivered"), modeCell("cod", (x) => amount((x.delivered || {}).contribution, { pl: true })), modeCell("prepaid", (x) => amount((x.delivered || {}).contribution, { pl: true }))),
        h("tr", null, h("td", null, "One RTO costs"), modeCell("cod", (x) => amount((x.rto || {}).contribution, { pl: true })), modeCell("prepaid", (x) => amount((x.rto || {}).contribution, { pl: true }))),
        h("tr", { class: "fd-sub" }, h("td", null, "Expected per order placed"), modeCell("cod", (x) => amount(x.expected_contribution, { pl: true })), modeCell("prepaid", (x) => amount(x.expected_contribution, { pl: true })))));
    el.append(K.card({ id: "be", title: "Break-even: blended and current", span: 12, body: h("div", { class: "fd-recon" }, tw(cmp), tw(modes)),
      help: be.basis + " " + (be.roas_base || "") }));
    // per-order cost waterfall
    let pick = "cod_delivered";
    const wf = h("div");
    const wfHint = h("p", { class: "fd-hint" });
    const drawWf = () => {
      K.charts.waterfall(wf, caseSteps(pm, pick), { height: 260, label: "One order's money, current price" });
      const [mode, kind] = pick.split("_");
      const x = ((pm || {})[mode] || {})[kind] || {};
      wfHint.textContent = kind === "rto"
        ? `No GST owed (${money(x.gst_saved)} saved) · goods back to stock (${money(x.cogs_recovered)} COGS recovered) · loss = forward (${money(x.forward_freight)}) + reverse freight (${money(x.rto_freight)}).`
        : "Costs before GST where it is credited back.";
    };
    const seg = K.seg(CASES.map(([value, label]) => ({ value, label })), pick, (v) => { pick = v; drawWf(); }, { small: true, label: "Case" });
    el.append(K.card({ id: "bewf", title: "Where one order's money goes (current)", span: 12, body: h("div", null, wf, wfHint), tools: [seg.el],
    help: "From today's price and your courier bills. Pick a case: a delivered COD or prepaid order, or one that comes back." }));
    drawWf();
    // price periods and inputs
    const per = h("table", { class: "t fd-gt" }, h("thead", null, h("tr", null, h("th", null, "Kit price"), h("th", null, "From"), h("th", null, "To"), h("th", { class: "n" }, "Kit orders"),
      h("th", { class: "n" }, "Left per order"), h("th", { class: "n" }, "Meta value / purchase"), h("th", { class: "n" }, "Break-even ROAS"))),
    h("tbody", null, (be.price_periods || []).map((p) => h("tr", { class: [p.current && "fd-sub"] }, h("td", { class: "num" }, money(p.price) + (p.current ? " (now)" : "")),
      h("td", { class: "num" }, fmt.date(p.from)), h("td", { class: "num" }, fmt.date(p.to)), h("td", { class: "n num" }, fmt.num(p.orders)),
      h("td", { class: "n num" }, money(p.contribution_per_order)), h("td", { class: "n num" }, money(p.meta_value_per_purchase)),
      h("td", { class: "n num" }, fmt.roas(p.breakeven_roas, { exact: true }))))));
    const inp = h("table", { class: "t fd-gt" }, h("thead", null, h("tr", null, h("th", null, "Input"), h("th", { class: "n" }, "Value"), h("th", null, "Source"), h("th", null, "From"))),
      h("tbody", null, (c.inputs || []).map((x) => h("tr", null, h("td", null, x.name),
        h("td", { class: "n num" }, ok(x.value) && +x.value < 1 && +x.value > 0 ? pct1(x.value) : money(x.value)),
        h("td", null, x.basis === "owner" ? pill("Owner", "hold") : x.basis === "estimate" ? pill("Estimate", "warn") : pill("Fact", "pos")),
        h("td", { class: "fd-note" }, x.source || "")))));
    el.append(K.card({ id: "beper", title: "Price periods", span: 6, body: tw(per), help: "Read from the orders themselves: each run of the same single-kit price. The newest is today's price." }));
    el.append(K.card({ id: "beinp", title: "What the current break-even uses", span: 6, body: tw(inp), help: "Every input, measured from your data or stated by you. Nothing is assumed." }));
  }

  function unitTab(el, d) {
    const u = d.unit_economics || {}, by = u.by_mode || {};
    if (!Object.keys(by).length) return empty(el, "No unit economics yet");
    breakEvenCards(el, d);
    const modes = [["prepaid", "Prepaid"], ["cod", "COD"], ["all", "All orders"]].filter(([k]) => by[k]);
    const tableBox = h("div"), wfBox = h("div");
    const draw = () => {
      const head = h("tr", null, h("th", null, "Per order"), ...modes.map(([, l]) => h("th", { class: "n" }, l)));
      const rows = UE_ROWS.map(([k, lab0, kind]) => { const lab = isIndia() ? lab0 : ({ price: "Price", gst: "Sales tax" }[k] || lab0); return h("tr", { class: [(kind === "sub" || kind === "pl") && "fd-sub"] },
        h("td", { class: "fd-sl" }, k === "rto_cost" ? est(h("span", null, lab), EST_NOTE.rto_cost) : lab),
        ...modes.map(([m]) => {
          const x = ((by[m] || {})[st.ueWin] || {})[k];
          return h("td", { class: "n num" }, kind === "count" ? fmt.num(x) : amount(x, { cost: kind === "cost", pl: kind === "pl" }));
        })); });
      tableBox.replaceChildren(tw(h("table", { class: "t wide fd-st fd-ue" }, h("thead", null, head), h("tbody", null, rows))));
      const x = (by[st.ueMode] || by.all || {})[st.ueWin] || {};
      if (!ok(x.price)) { empty(wfBox, "No orders in this window"); return; }
      K.charts.waterfall(wfBox, [
        { label: "Price", value: +x.price, total: true }, { label: "Discount", value: -Math.abs(+x.discount || 0) }, { label: isIndia() ? "GST" : "Sales tax", value: -Math.abs(+x.gst || 0) },
        { label: "Net revenue", value: +x.net_revenue || 0, total: true }, { label: "Goods", value: -Math.abs(+x.cogs || 0) }, { label: "Shipping", value: -Math.abs(+x.shipping || 0) },
        { label: "Fees", value: -(Math.abs(+x.gateway || 0) + Math.abs(+x.platform || 0) + Math.abs(+x.cod_remittance_fee || 0)) }, { label: "RTO", value: -Math.abs(+x.rto_cost || 0), note: "expected (estimate)" },
        { label: "Contribution", value: +x.contribution || 0, total: true }, { label: "Meta CAC", value: -Math.abs(+x.cac_meta || 0) },
        { label: "After ads", value: +x.contribution_after_marketing || 0, total: true },
      ], { height: 260, label: "One order, from price to what is left after Meta" });
    };
    const winSeg = K.seg([{ value: "last_14d", label: "Last 14 days" }, { value: "all_time", label: "All time" }], st.ueWin, (v) => { st.ueWin = v; draw(); }, { small: true, label: "Window" });
    const modeSeg = K.seg(modes.map(([v, label]) => ({ value: v, label })), st.ueMode, (v) => { st.ueMode = v; draw(); }, { small: true, label: "Payment mode" });
    el.append(K.card({ id: "ue", title: "One order, by payment mode (as the P&L shows it)", span: 12, body: tableBox, tools: [winSeg.el],
      help: "Average per real order, shipping as the P&L shows it. RTO cost is the return freight you can expect, so it is an estimate. Meta CAC = Meta spend ÷ real orders." }));
    el.append(K.card({ id: "uewf", title: "Where one order's money goes (actual orders)", span: 12, body: wfBox, tools: [modeSeg.el],
      help: "Price at the top; each cost comes off until what is left after Meta." }));
    draw();
    const bo = u.by_outcome || {};
    const cases = CASES.filter(([k]) => bo[k]);
    if (cases.length) {
      const t = h("table", { class: "t wide fd-st" }, h("thead", null, h("tr", null, h("th", { class: "fd-sl" }, "Finished orders, average"), ...cases.map(([, l]) => h("th", { class: "n" }, l)))),
        h("tbody", null, OUT_ROWS.map(([k, lab, kind]) => h("tr", { class: [(kind === "sub" || kind === "pl") && "fd-sub"] }, h("td", { class: "fd-sl" }, lab),
          ...cases.map(([c]) => { const v = (bo[c] || {})[k]; return h("td", { class: "n num" }, kind === "count" ? fmt.num(v) : kind === "back" ? amount(Math.abs(+v || 0)) : amount(v, { cost: kind === "cost", pl: kind === "pl" })); })))));
      el.append(K.card({ id: "ueout", title: "Delivered vs returned, from real orders", span: 12, body: tw(t),
        help: "What a delivered order really left and what one return to origin really cost, end to end, from the courier bills. Shipping as the P&L shows it." }));
    }
  }

  /* ------------------------------------------------------------------ Orders */
  const ORD_COLS = [["order", "Order"], ["date", "Date"], ["mode", "Mode"], ["outcome", "Outcome"], ["products", "Products"], ["collected", "Collected", "n"],
    ["net_revenue", "Net revenue", "n"], ["cogs", "Goods", "n"], ["shipping", "Shipping", "n"], ["gateway", "Fee", "n"], ["p_rto", "RTO chance", "n"],
    ["contribution", "Contribution", "n"], ["state", "State"], ["courier", "Courier"]];
  const OUTCOME = { delivered: "Delivered", rto: "Returned (RTO)", returned: "Returned", open: "On the road", cancelled: "Cancelled" };
  function ordersTab(el, d) {
    const all = d.orders || [];
    if (!all.length) return empty(el, "No orders yet");
    const O = st.ord, box = h("div"), sum = h("div", { class: "fd-osum" });
    const search = h("input", { class: "field fd-q", type: "search", placeholder: "Order, product or state", value: O.q, "aria-label": "Search orders" });
    let qT = 0;
    search.addEventListener("input", () => { clearTimeout(qT); qT = setTimeout(() => { O.q = search.value.trim().toLowerCase(); O.limit = 200; draw(); }, 150); });
    const exc = h("label", { class: "fd-chk" }, h("input", { type: "checkbox", checked: O.excluded || null, onchange: (e) => { O.excluded = e.target.checked; draw(); } }), "Show test orders");
    const draw = () => {
      let R = all.filter((o) => (O.excluded || !o.excluded) && (O.mode === "all" || o.mode === O.mode)
        && (O.outcome === "all" || o.outcome === O.outcome || (O.outcome === "rto" && o.outcome === "returned"))
        && (!O.q || [o.order, o.products, o.state, o.courier].some((x) => String(x || "").toLowerCase().includes(O.q))));
      const key = O.sort, num = ORD_COLS.find((c) => c[0] === key)?.[2] === "n";
      R = R.slice().sort((a, b) => { const x = a[key], y = b[key]; return (num ? (+x || 0) - (+y || 0) : String(x || "").localeCompare(String(y || ""))) * O.dir; });
      const tot = (k) => R.filter((o) => !o.excluded).reduce((a, o) => a + (+o[k] || 0), 0);
      sum.replaceChildren(h("span", null, h("b", { class: "num" }, fmt.num(R.length)), " orders"), h("span", null, "Net revenue ", h("b", { class: "num" }, fmt.inr(tot("net_revenue")))),
        h("span", null, "Contribution ", amount(tot("contribution"), { pl: true, short: true })));
      const head = h("tr", null, ORD_COLS.map(([k, lab, n]) => h("th", { class: n, "aria-sort": O.sort === k ? (O.dir < 0 ? "descending" : "ascending") : "none" },
        h("button", { type: "button", class: "fd-sort", onclick: () => { if (O.sort === k) O.dir *= -1; else { O.sort = k; O.dir = n ? -1 : 1; } draw(); } }, lab, O.sort === k ? (O.dir < 0 ? " ▼" : " ▲") : ""))));
      const rows = R.slice(0, O.limit).map((o) => {
        const open = o.outcome === "open", pr = ok(o.p_rto) && +o.p_rto > 0 ? (+o.p_rto >= 1 ? "100%" : fmt.pct(o.p_rto)) : "—";
        const openNote = `Still on the road: counted at a ${pr} chance of coming back (the ${String(o.mode).toUpperCase()} RTO rate).`;
        const shipNote = o.shipping_basis === "estimate" ? (o.shipping_note ? `Estimate: ${o.shipping_note}.` : EST_NOTE.shipping) : null;
        const cell = (k) => {
          const v = o[k];
          if (k === "order") { const t = h("span", { class: "fd-on" }, v, o.excluded ? h("span", { class: "fd-tag" }, "test") : null); if (o.excluded && (o.excluded_reason || o.exclude_reason)) K.tip(t, `Left out: ${o.excluded_reason || o.exclude_reason}`); return t; }
          if (k === "date") return fmt.date(v);
          if (k === "mode") return String(v || "").toUpperCase() === "COD" ? "COD" : "Prepaid";
          if (k === "outcome") { const t = h("span", { class: ["fd-out", `o-${v}`] }, OUTCOME[v] || humanize(v || "—")); if (o.status && o.status !== v) K.tip(t, humanize(o.status)); return t; }
          if (k === "p_rto") return open ? est(h("span", null, pr), openNote) : pr;
          if (k === "shipping") return shipNote ? est(amount(v), shipNote) : amount(v);
          if (k === "net_revenue" || k === "contribution") {
            const a = amount(v, { pl: k === "contribution" });
            if (open) return est(a, openNote);
            if (k === "contribution" && o.outcome === "rto") {
              K.tip(a, { title: "Return package (RTO)", body: `GST saved ${fmt.inrFull(o.gst_saved)} · COGS back to stock ${fmt.inrFull(o.cogs_recovered)} · Loss = forward (${fmt.inrFull(o.shipping_forward)}) + reverse freight (${fmt.inrFull(o.shipping_rto)}).` });
            }
            return a;
          }
          if (k === "cogs" && open) return est(amount(v), openNote);
          if (["collected", "gateway", "cogs"].includes(k)) return amount(v);
          return v || "—";
        };
        return h("tr", { class: [o.excluded && "fd-ex"] }, ORD_COLS.map(([k, , n]) => h("td", { class: [n, n && "num", k === "products" && "fd-prod"] }, cell(k))));
      });
      const more = R.length > O.limit ? h("button", { type: "button", class: "btn line sm fd-more", onclick: () => { O.limit += 300; draw(); } }, `Show ${fmt.num(Math.min(300, R.length - O.limit))} more`) : null;
      box.replaceChildren(tw(h("table", { class: "t wide fd-st fd-ord" }, h("thead", null, head), h("tbody", null, rows)), "fd-tall"), more);
      if (!R.length) empty(box, "No orders match", "Try another filter.");
    };
    const modeSeg = K.seg([{ value: "all", label: "All" }, { value: "cod", label: "COD" }, { value: "prepaid", label: "Prepaid" }], O.mode, (v) => { O.mode = v; O.limit = 200; draw(); }, { small: true, label: "Payment mode" });
    const outSeg = K.seg([{ value: "all", label: "All" }, { value: "delivered", label: "Delivered" }, { value: "rto", label: "RTO" }, { value: "open", label: "On the road" }, { value: "cancelled", label: "Cancelled" }],
      O.outcome, (v) => { O.outcome = v; O.limit = 200; draw(); }, { small: true, label: "Outcome" });
    el.append(K.card({ id: "orders", title: "Every order", span: 12, cls: "fd-ocard",
      help: "One row per store order with what it really left. Orders on the road are counted at their expected value (est.). Test orders are left out of every total; tick Show test orders to see them.",
      body: h("div", { class: "fd-ob" }, h("div", { class: "fd-filters" }, modeSeg.el, outSeg.el, search, exc), sum, box) }));
    draw();
  }

  /* ------------------------------------------------------------------ Shipping & RTO */
  function fmtBy(k, v) {
    if (v === null || v === undefined || v === "") return "—";
    if (typeof v !== "number" && !ok(v)) return k === "mode" ? (String(v).toLowerCase() === "cod" ? "COD" : humanize(v)) : /_/.test(String(v)) ? humanize(v) : String(v);
    if (/rate|pct|share|p_rto/.test(k)) return fmt.pct(v);
    if (/^(orders|count|n|rto|finished|delivered|returned|open|shipments|returns)$|_count$|_orders$/.test(k)) return fmt.num(v);
    return fmt.inrFull(v);
  }
  function genericTable(rows, { small = 10 } = {}) {
    if (!rows || !rows.length) return h("p", { class: "fd-muted" }, "Nothing here yet.");
    const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))];
    const textCol = (k) => rows.every((r) => r[k] === null || r[k] === undefined || typeof r[k] !== "number");
    return tw(h("table", { class: "t fd-gt" }, h("thead", null, h("tr", null, cols.map((k) => h("th", { class: textCol(k) ? null : "n" }, humanize(k))))),
      h("tbody", null, rows.map((r) => {
        const n = ok(r.finished) ? +r.finished : ok(r.orders) ? +r.orders : null;
        return h("tr", null, cols.map((k) => {
          const td = h("td", { class: textCol(k) ? null : "n num" }, fmtBy(k, r[k]));
          if (/rto_rate/.test(k) && n !== null && n < small && ok(r[k])) { td.classList.add("fd-small"); K.tip(td, { title: "Small sample", body: `Only ${n} finished orders: this rate can swing a lot.` }); }
          return td;
        }));
      }))));
  }
  function shippingTab(el, d) {
    const s = d.shipping || {};
    if (!Object.keys(s).length) return empty(el, "No shipping data yet");
    const a = s.avg_last_14d || {}, re = (d.headline || {}).rto_economics || null;
    const shipKpis = [
      K.kpi({ id: "fd-s-cod", label: "COD freight, last 14 days", num: a.cod, fmt: (v) => fmt.inr(v), sub: "average per order", help: "Average courier charge per COD order shipped in the last 14 days (freight, COD fee if billed, weight charges)." }),
      K.kpi({ id: "fd-s-pre", label: "Prepaid freight, last 14 days", num: a.prepaid, fmt: (v) => fmt.inr(v), sub: "average per order", help: "Average forward freight per prepaid order shipped in the last 14 days." }),
      K.kpi({ id: "fd-s-rc", label: "RTO rate: COD", value: fmt.pct((d.headline || {}).rto_rate?.cod), sub: "finished orders" }),
      K.kpi({ id: "fd-s-rp", label: "RTO rate: prepaid", value: fmt.pct((d.headline || {}).rto_rate?.prepaid), sub: "finished orders" }),
    ];
    if (re && (re.gst_saved > 0 || re.cogs_recovered > 0 || re.reverse_freight_lost > 0)) {
      shipKpis.push(
        K.kpi({ id: "fd-s-gsts", label: "GST saved on RTO", num: re.gst_saved, fmt: (v) => fmt.inr(v), sub: "not owed on returns", help: re.note }),
        K.kpi({ id: "fd-s-cogsr", label: "COGS returned to stock", num: re.cogs_recovered, fmt: (v) => fmt.inr(v), sub: "recovered inventory", help: re.note }),
        K.kpi({ id: "fd-s-rtol", label: "RTO freight loss", num: (+re.forward_freight_lost || 0) + (+re.reverse_freight_lost || 0), fmt: (v) => fmt.inr(v), sub: "forward + reverse only", help: "Only forward freight and reverse freight are lost on returned orders; GST is saved and goods return to stock." })
      );
    }
    el.append(K.kpis(shipKpis));
    const rc = s.reconciliation;
    if (rc && rc.available) {
      const kv = (rows) => tw(h("table", { class: "t fd-gt" }, h("tbody", null, rows.map(([a, v, cls]) => h("tr", { class: cls || null }, h("td", null, a), h("td", { class: "n num" }, v))))));
      const pc = rc.passbook_by_category || {};
      const CAT = [["forward_freight", "Forward freight"], ["awb_reassign_reversal", "AWB re-assign reversals"], ["cancel_credit", "Cancelled shipment credits"],
        ["cod_fee", "COD fees charged"], ["cod_fee_reversed", "COD fees reversed (RTO)"], ["weight_extra_forward", "Weight disputes, forward"],
        ["weight_extra_rto", "Weight disputes, return leg"], ["rto_freight", "RTO return freight"]];
      const cp = rc.cod_payouts || {}, cs = s.courier_stats || {}, wt = s.weight_dispute_totals || {};
      const tied = Math.abs(+rc.difference || 0) < 0.5;
      const badge = h("span", { class: ["fd-check", tied ? "ok" : "bad"], role: "status" }, tied ? "✓ Ties to the passbook" : `Off by ${fmt.inrFull(rc.difference)}`);
      const extra = (rc.reassign_extra_credits || []).reduce((acc, x) => acc + (+x.extra_credit || 0), 0);
      el.append(K.card({ id: "recon", title: "Courier passbook vs the books", span: 12, tools: [badge], body: h("div", { class: "fd-recon" },
        h("div", null, h("h4", null, "Passbook, by category"), kv([...CAT.map(([k, l]) => [l, money(pc[k])]), ["Passbook total", money(rc.passbook_total), "fd-sub"]])),
        h("div", null, h("h4", null, "What the books carry"), kv([["Booked on real orders", money(rc.booked_on_orders)], ["Not on a real order", money(rc.booked_not_on_a_real_order)],
          ["Difference", money(rc.difference), "fd-sub"], ["Still expected (estimates)", money(rc.estimates_on_top)], ["Shipping in the P&L", money(rc.as_the_pnl_shows), "fd-sub"],
          ["Orders billed / on quotes / estimated", `${fmt.num(rc.orders_billed)} / ${fmt.num(rc.orders_on_shipment_quotes)} / ${fmt.num(rc.orders_estimated)}`]]),
        h("p", { class: "fd-hint" }, rc.units || "")),
        h("div", null, h("h4", null, "COD payouts"), kv([["COD on delivered orders", money(cp.cod_delivered)], ["Paid out by the courier", money(cp.cod_payable)],
          ["COD remittance fee", money(cp.deduction)], ["Moved to the courier wallet", money(cp.moved_to_wallet)], ["Sent to the bank", money(cp.remitted)],
          ["Not paid out yet", money(cp.not_yet_paid_out), "fd-sub"], ["Payouts", fmt.num(cp.payouts)]])),
        h("div", null, h("h4", null, "COD fees and disputes"), kv([["Shipped COD orders", fmt.num(rc.cod_orders_shipped)], ["Billed a COD fee", fmt.num(cs.cod_orders_billed_a_fee)],
          ["Average fee billed", money(cs.cod_fee_avg)], ["Disputes rejected by the courier", money(wt.rejected)], ["Disputes accepted", money(wt.accepted)],
          ["Return-leg weight charges", money(wt.return_leg)], ["Under dispute in total", money(wt.total), "fd-sub"]]),
        extra ? h("p", { class: "fd-hint" }, `AWB re-assignments gave back ${fmt.inrFull(extra)} more than the old AWB's posted charges.`) : null)),
      help: "Every wallet passbook row is booked once: on its order, or as a charge not tied to a real order. Estimates are what is still to come on orders on the road." }));
    }
    const cards = [["rto_by_mode", "RTO by payment mode", 6], ["by_mode", "Freight by payment mode", 6], ["by_courier", "By courier", 6], ["by_zone", "By zone", 6],
      ["rto_by_state", "RTO by state", 6], ["by_state", "Freight by state", 6], ["open_orders", "Orders on the road", 12], ["open", "Orders on the road", 12],
      ["weight_disputes", "Weight disputes", 12]];
    const known = new Set([...cards.map((c) => c[0]), "avg_last_14d"]);
    for (const [k, v] of Object.entries(s)) if (!known.has(k) && Array.isArray(v)) cards.push([k, humanize(k), 12]);
    K.layout(el, "founder-ship", cards.filter(([k]) => Array.isArray(s[k])).map(([k, title, span]) => K.card({ id: k, title, span, body: genericTable(s[k]),
      sub: `${s[k].length}`, help: k.startsWith("rto") ? "Counts are shown so a small sample is visible: a rate from a handful of orders can swing a lot." :
        k === "weight_disputes" ? "Every weight charge from the passbook: rejected means you disputed it and the courier said no; accepted means it was accepted. The owner expects most back." :
        "Courier charges as the P&L shows them: freight, COD fees billed, weight charges and return freight." })), { edit: false });
  }

  /* ------------------------------------------------------------------ COGS */
  async function cogsTab(el, d, ctx, { fresh = false } = {}) {
    K.skeleton(el, "dashboard");
    let c;
    try { c = await ctx.api("/api/desk/founder/cogs", { fresh }); } catch (e) { c = { ...(d.cogs || {}), editable: false }; }
    el.replaceChildren();
    if (c.enabled === false) return empty(el, "No costs yet", c.why);
    const bom = c.bom || [], recipes = c.recipes || [];
    const comps = c.components || bom.map((b) => b.component);
    const bomT = h("table", { class: "t fd-gt" }, h("thead", null, h("tr", null, h("th", null, "Component"), h("th", null, "Unit"), h("th", { class: "n" }, "Unit cost"), h("th", { class: "n" }, "In one kit"),
      h("th", { class: "n" }, "Kit line cost"), h("th", null, "From"), h("th", null, "Source"))),
    h("tbody", null, bom.map((b) => h("tr", null, h("td", null, humanize(b.component)), h("td", null, b.unit || ""), h("td", { class: "n num" }, money(b.unit_cost)), h("td", { class: "n num" }, fmt.num(b.pieces_per_kit)),
      h("td", { class: "n num" }, money(b.kit_line_cost)), h("td", { class: "num" }, b.valid_from ? fmt.date(b.valid_from) : ""), h("td", { class: "fd-note" }, b.source || ""))),
    h("tr", { class: "fd-sub" }, h("td", { colspan: 4 }, "One full kit"), h("td", { class: "n num" }, money(c.kit_cost)), h("td"), h("td"))));
    const recT = h("table", { class: "t fd-gt" }, h("thead", null, h("tr", null, h("th", null, "Product"), h("th", null, "What is inside"), h("th", { class: "n" }, "Goods cost"), h("th"))),
      h("tbody", null, recipes.map((r) => h("tr", null, h("td", { class: "fd-prod" }, r.product),
        h("td", { class: "fd-note" }, (r.components || []).length ? r.components.map((x) => `${humanize(x.component)} ×${fmt.num(x.qty)}`).join(", ") : "nothing with a stock cost"),
        h("td", { class: "n num" }, money(r.unit_cogs)),
        h("td", { class: "n" }, c.editable ? h("button", { type: "button", class: "btn line sm", onclick: () => editRecipe(r, comps, ctx, () => cogsTab(el, d, ctx, { fresh: true })) }, "Edit") : null)))));
    el.append(K.kpis([K.kpi({ id: "fd-kit", label: "One full kit", num: c.kit_cost, fmt: (v) => fmt.inrFull(v), sub: "bill of materials, before GST" }),
      K.kpi({ id: "fd-pack", label: "Packaging for loose parts", num: c.part_order_packaging, fmt: (v) => fmt.inrFull(v), sub: "added once to an order with no kit", help: OWNER_NOTE })]));
    K.layout(el, "founder-cogs", [
      K.card({ id: "price", title: "Price an order", span: 12, body: priceTool(recipes, ctx), help: "Pick products and how many: goods cost updates automatically. Loose parts with no kit add the packaging cost once." }),
      K.card({ id: "recipes", title: "What is inside each product", span: 12, body: recipes.length ? tw(recT) : h("p", { class: "fd-muted" }, "No recipes yet."),
        sub: `${recipes.length}`, help: c.editable ? "Edit a product to change how many of each part it holds. Saving rewrites that product's rows in inputs/sku_recipe.csv (a .bak keeps the old file)." : "Read from the report; add inputs/sku_recipe.csv to edit." }),
      K.card({ id: "bom", title: "Bill of materials", span: 12, body: bom.length ? tw(bomT) : h("p", { class: "fd-muted" }, "No bill of materials yet."), sub: `${bom.length} parts`,
        help: "The cost of each part, before GST, from the owner's product sheet (inputs/bom.csv)." }),
    ], { edit: false });
  }

  function editRecipe(r, comps, ctx, done) {
    const rows = (r.components || []).map((x) => ({ component: x.component, qty: x.qty }));
    UI.modal({ title: `What is inside: ${r.product}`, body(b) {
      const list = h("div", { class: "fd-rec" });
      const draw = () => {
        list.replaceChildren(...rows.map((x, i) => h("div", { class: "fd-rr" },
          h("select", { class: "field", "aria-label": "Part", onchange: (e) => { x.component = e.target.value; } },
            comps.map((cname) => h("option", { value: cname, selected: cname === x.component || null }, humanize(cname)))),
          h("input", { class: "field fd-qty", type: "number", min: "0", step: "1", value: x.qty, "aria-label": `How many ${humanize(x.component)}`, oninput: (e) => { x.qty = e.target.value; } }),
          h("button", { type: "button", class: "icon-btn", "aria-label": `Remove ${humanize(x.component)}`, onclick: () => { rows.splice(i, 1); draw(); } }, "×"))),
        h("button", { type: "button", class: "btn line sm", onclick: () => { rows.push({ component: comps.find((cname) => !rows.some((y) => y.component === cname)) || comps[0], qty: 1 }); draw(); } }, "+ Add a part"));
      };
      b.append(h("p", { class: "fd-muted" }, "How many of each part go into one unit of this product."), list);
      draw();
    }, actions: [
      { label: "Cancel" },
      { label: "Save", kind: "primary", async onClick() {
        const res = await ctx.api("/api/desk/founder/recipe", { method: "POST", body: { product: r.product, components: rows.map((x) => ({ component: x.component, qty: +x.qty })) } });
        toast(`Saved. ${r.product} now costs ${fmt.inrFull(res.recipe ? res.recipe.unit_cogs : 0)} in goods.`, "ok");
        done();
      } },
    ] });
  }

  function priceTool(recipes, ctx) {
    const items = [{ product: recipes[0] ? recipes[0].product : "", qty: 1 }];
    const list = h("div", { class: "fd-rec" }), out = h("div", { class: "fd-pout" });
    let tmr = 0;
    const schedRun = () => { clearTimeout(tmr); tmr = setTimeout(run, 140); };
    const draw = () => list.replaceChildren(...items.map((x, i) => h("div", { class: "fd-rr" },
      h("select", { class: "field", "aria-label": "Product", onchange: (e) => { x.product = e.target.value; schedRun(); } },
        recipes.map((r) => h("option", { value: r.product, selected: r.product === x.product || null }, r.product))),
      h("input", { class: "field fd-qty", type: "number", min: "1", step: "1", value: x.qty, "aria-label": "Quantity", oninput: (e) => { x.qty = e.target.value; schedRun(); } }),
      items.length > 1 ? h("button", { type: "button", class: "icon-btn", "aria-label": "Remove", onclick: () => { items.splice(i, 1); draw(); schedRun(); } }, "×") : h("span"))));
    const run = async () => {
      if (!recipes.length) return;
      try {
        const r = await ctx.api("/api/desk/founder/cogs/price", { method: "POST", body: { items: items.map((x) => ({ product: x.product, qty: Math.max(1, +x.qty || 1) })) } });
        out.replaceChildren(tw(h("table", { class: "t fd-gt" }, h("thead", null, h("tr", null, h("th", null, "Product"), h("th", { class: "n" }, "Qty"), h("th", { class: "n" }, "Each"), h("th", { class: "n" }, "Cost"))),
          h("tbody", null, (r.lines || []).map((l) => h("tr", null, h("td", null, l.product), h("td", { class: "n num" }, fmt.num(l.qty)), h("td", { class: "n num" }, money(l.unit_cogs)), h("td", { class: "n num" }, money(l.cost)))),
            h("tr", { class: "fd-sub" }, h("td", { colspan: 3 }, "Goods cost of this order"), h("td", { class: "n num" }, money(r.total)))))));
      } catch (e) { toast(e.message, "err"); }
    };
    draw();
    if (!recipes.length) return h("p", { class: "fd-muted" }, "Add recipes first.");
    run();
    return h("div", { class: "fd-price" }, list, h("div", { class: "fd-pact" },
      h("button", { type: "button", class: "btn line sm", onclick: () => { items.push({ product: recipes[0].product, qty: 1 }); draw(); schedRun(); } }, "+ Add a product")), out);
  }

  /* ------------------------------------------------------------------ Settings */
  async function settingsTab(el, ctx, reload, { fresh = false } = {}) {
    K.skeleton(el, "dashboard");
    let r;
    try { r = await ctx.api("/api/desk/founder/settings", { fresh }); } catch (e) { el.replaceChildren(); return empty(el, "Settings could not load", e.message); }
    el.replaceChildren();
    if (r.enabled === false) return empty(el, "Founder mode is off", r.why);
    const S = r.settings || {};
    const num = (key, label, { pct = false, hint } = {}) => {
      const v = S[key];
      const inp = h("input", { class: "field", type: "number", min: "0", step: pct ? "0.1" : "1", name: key, value: ok(v) ? (pct ? +(v * 100).toFixed(2) : v) : "", "aria-label": label });
      inp.dataset.pct = pct ? "1" : "";
      return h("label", { class: "fd-f" }, h("span", null, label, pct ? " (%)" : " (₹)"), inp, hint ? h("small", null, hint) : null);
    };
    const fixed = h("div", { class: "fd-fg" }, num("opex_monthly.employees", "Employees"), num("opex_monthly.software", "Software and apps"), num("opex_monthly.rent_and_utilities", "Rent and utilities"),
      num("opex_monthly.professional_fees", "Professional fees", { hint: "accountant, legal" }), num("opex_monthly.other", "Other"));
    const rto = S["returns.fallback_rto_rate"] || {};
    const pricing = h("div", { class: "fd-fg" }, num("pricing.prepaid_discount_per_order", "Prepaid discount per order", { hint: "taken off every prepaid order" }),
      num("payment_gateway.fee_pct", "Gateway fee", { pct: true, hint: "on prepaid orders" }),
      num("platform_fee.fee_pct", "Platform transaction fee", { pct: true, hint: "on the store price of prepaid orders; billed fees win" }));
    const shipGst = h("input", { type: "checkbox", checked: S["gst.shipping_rates_include_gst"] ? true : null, "aria-label": "Courier figures include GST" });
    pricing.append(h("label", { class: "fd-chk" }, shipGst, "Courier (passbook) amounts already include 18% GST"));
    const rtoBox = h("div", { class: "fd-fg" },
      (() => { S["returns.fallback_rto_rate.cod"] = rto.cod; return num("returns.fallback_rto_rate.cod", "Fallback RTO: COD", { pct: true, hint: "used until 10 orders have finished" }); })(),
      (() => { S["returns.fallback_rto_rate.prepaid"] = rto.prepaid; return num("returns.fallback_rto_rate.prepaid", "Fallback RTO: prepaid", { pct: true }); })());
    const mkt = (S.marketing_other || []).map((x) => ({ ...x }));
    const loans = (S["capital.loans"] || []).map((x) => ({ ...x }));
    const mBox = h("div", { class: "fd-rows" }), lBox = h("div", { class: "fd-rows" });
    const rowInput = (o, k, type, label, attrs = {}) => h("input", { class: "field", type, value: o[k] ?? "", "aria-label": label, placeholder: label, ...attrs,
      oninput: (e) => { o[k] = type === "number" ? e.target.value : e.target.value; } });
    const drawM = () => mBox.replaceChildren(...mkt.map((o, i) => h("div", { class: "fd-row fd-row-m" },
      rowInput(o, "date", "date", "Date"), rowInput(o, "channel", "text", "Channel", { list: "fd-ch" }), rowInput(o, "item", "text", "What it was"),
      rowInput(o, "amount", "number", "Amount (₹)", { min: "0" }),
      h("label", { class: "fd-chk" }, h("input", { type: "checkbox", checked: o.gst_included || null, onchange: (e) => { o.gst_included = e.target.checked; } }), "incl. GST"),
      h("button", { type: "button", class: "icon-btn", "aria-label": "Remove this row", onclick: () => { mkt.splice(i, 1); drawM(); } }, "×"))),
    h("datalist", { id: "fd-ch" }, ["influencer", "google", "events", "print", "other"].map((x) => h("option", { value: x }))),
    h("button", { type: "button", class: "btn line sm", onclick: () => { mkt.push({ date: todayIso(), channel: "influencer", item: "", amount: "", gst_included: false }); drawM(); } }, "+ Add marketing"));
    const drawL = () => lBox.replaceChildren(...loans.map((o, i) => h("div", { class: "fd-row fd-row-l" },
      rowInput(o, "name", "text", "Who lent it"), rowInput(o, "amount", "number", "Amount (₹)", { min: "0" }), rowInput(o, "date", "date", "Date"),
      h("button", { type: "button", class: "icon-btn", "aria-label": "Remove this loan", onclick: () => { loans.splice(i, 1); drawL(); } }, "×"))),
    h("button", { type: "button", class: "btn line sm", onclick: () => { loans.push({ name: "", amount: "", date: todayIso() }); drawL(); } }, "+ Add a loan"));
    drawM(); drawL();
    const eq = S["capital.founder_equity_in"];
    const eqIn = h("input", { class: "field", type: "number", min: "0", step: "1", value: ok(eq) ? eq : "", placeholder: "blank = work it out", "aria-label": "Founder money in" });
    const capital = h("div", { class: "fd-fg" }, h("label", { class: "fd-f" }, h("span", null, "Founder money in (₹)"), eqIn, h("small", null, "Leave blank and the report works out what you must have put in.")));
    const form = h("form", { class: "fd-form", onsubmit: (e) => e.preventDefault() });
    const val = (name) => { const i = form.querySelector(`input[name="${name}"]`); if (!i || i.value === "") return null; return i.dataset.pct ? +i.value / 100 : +i.value; };
    const save = h("button", { type: "submit", class: "btn primary" }, "Save settings");
    save.addEventListener("click", async () => {
      const body = { opex_monthly: {}, pricing: {}, payment_gateway: {}, platform_fee: {}, gst: { shipping_rates_include_gst: !!shipGst.checked }, returns: { fallback_rto_rate: {} }, capital: {} };
      const pf = val("platform_fee.fee_pct"); if (pf !== null) body.platform_fee.fee_pct = pf;
      for (const k of ["employees", "software", "rent_and_utilities", "professional_fees", "other"]) body.opex_monthly[k] = val(`opex_monthly.${k}`) ?? 0;
      const pd = val("pricing.prepaid_discount_per_order"); if (pd !== null) body.pricing.prepaid_discount_per_order = pd;
      const fee = val("payment_gateway.fee_pct"); if (fee !== null) body.payment_gateway.fee_pct = fee;
      for (const m of ["cod", "prepaid"]) { const x = val(`returns.fallback_rto_rate.${m}`); if (x !== null) body.returns.fallback_rto_rate[m] = x; }
      body.marketing_other = mkt.map((o) => ({ date: o.date, channel: o.channel || "other", item: o.item, amount: +o.amount || 0, gst_included: !!o.gst_included }));
      body.capital.loans = loans.map((o) => ({ name: o.name, amount: +o.amount || 0, date: o.date }));
      body.capital.founder_equity_in = eqIn.value === "" ? null : +eqIn.value;
      for (const k of Object.keys(body)) if (body[k] && typeof body[k] === "object" && !Array.isArray(body[k]) && !Object.keys(body[k]).length) delete body[k];
      if (body.returns && !Object.keys(body.returns.fallback_rto_rate).length) delete body.returns;
      save.disabled = true;
      try {
        const res = await ctx.api("/api/desk/founder/settings", { method: "POST", body });
        toast(res.comments_kept ? "Saved. The report is up to date; founder.yaml.bak keeps the old file." : "Saved (the file was rewritten; founder.yaml.bak keeps the old one with its notes).", "ok");
        await reload();
      } catch (e) { toast(e.message, "err"); }
      finally { save.disabled = false; }
    });
    const sec = (title, sub, body) => h("section", { class: "fd-fs" }, h("h3", null, title), sub ? h("p", { class: "fd-muted" }, sub) : null, body);
    form.append(
      sec("Fixed costs a month", "Costs you pay every month whatever you sell. They come off after marketing.", fixed),
      sec("Discounts and fees", null, pricing),
      sec("Returns", "When too few orders have finished, open orders use these RTO rates.", rtoBox),
      sec("Other marketing", "Influencers, events and anything that is not Meta.", mBox),
      sec("Money in", "For the cash flow and balance sheet.", h("div", null, capital, h("h4", { class: "fd-h4" }, "Loans"), lBox)),
      h("div", { class: "fd-save" }, save, h("span", { class: "fd-muted" }, "Owner only. A copy of the old founder.yaml is kept as founder.yaml.bak.")));
    el.append(K.card({ id: "settings", title: "Owner settings", span: 12, body: form, help: "Facts only you know. Saving updates founder.yaml in the brand folder and rebuilds the report." }));
  }

  /* ------------------------------------------------------------------ render */
  const reqDates = (r) => (r && r.live && r.asked ? { from: r.asked.from, to: r.asked.to } : { from: r && r.from, to: r && r.to });
  async function load(ctx, { fresh = false } = {}) {
    const cr = (ctx && ctx.range) || {};
    const rd = reqDates(cr);
    const isMax = cr.preset === "max";
    const q = !isMax && rd.from && rd.to ? `?start=${encodeURIComponent(rd.from)}&end=${encodeURIComponent(rd.to)}` : "";
    return ctx.api(`/api/desk/founder${q}`, { fresh });
  }

  async function render(el, ctx) {
    const want = (ctx.params || [])[0];
    if (want && TABS.some(([id]) => id === want)) st.tab = want;
    K.skeleton(el, "dashboard");
    let d;
    try { d = await load(ctx); } catch (e) { el.replaceChildren(); return empty(el, "The founder report could not load", e.message); }
    st.data = d;
    el.replaceChildren();
    el.classList.add("fd");
    if (!d || d.enabled === false) {
      const box = h("div");
      el.append(K.card({ id: "off", title: "Founder mode", span: 12, body: box }));
      return K.emptyState(box, { art: "box", title: "No founder report", hint: (d && d.why) || "Founder mode is off for this brand." });
    }
    const body = h("div", { class: "fd-body" });
    const tabs = h("div", { class: "seg fd-tabs", role: "tablist", "aria-label": "Founder views" });
    const go = (id) => { st.tab = id; history.replaceState(null, "", id === "overview" ? "#founder" : `#founder/${id}`); drawTabs(); drawBody(); };
    const tabBadge = (id) => {
      if (id === "overview" && (d.warnings || []).length) return { text: String(d.warnings.length), cls: "warn" };
      if (id === "orders" && ok((d.headline || {}).orders_open) && +d.headline.orders_open > 0) return { text: String(d.headline.orders_open), cls: "hold" };
      if (id === "balance" && d.balance_sheet && Math.abs(+d.balance_sheet.check || 0) < 1) return { text: "✓", cls: "ok" };
      return null;
    };
    function drawTabs() {
      tabs.replaceChildren(...TABS.map(([id, label]) => {
        const bg = tabBadge(id);
        return h("button", { type: "button", role: "tab", "aria-selected": String(st.tab === id), "aria-pressed": String(st.tab === id),
          onclick: () => { if (st.tab !== id) go(id); } }, tabLabel(id, label), bg ? h("span", { class: ["fd-tb", bg.cls] }, bg.text) : null);
      }));
    }
    const reload = async () => { st.data = d = await load(ctx, { fresh: true }); drawTabs(); drawBody(); };
    function drawBody() {
      body.replaceChildren();
      body.classList.remove("fd-in"); void body.offsetWidth; body.classList.add("fd-in");
      const t = st.tab;
      if (t === "overview") overview(body, d, go, ctx, reload);
      else if (t === "pl") plTab(body, d);
      else if (t === "unit") unitTab(body, d);
      else if (t === "orders") ordersTab(body, d);
      else if (t === "cash") cashTab(body, d);
      else if (t === "balance") balanceTab(body, d);
      else if (t === "gst") gstTab(body, d);
      else if (t === "shipping") shippingTab(body, d);
      else if (t === "cogs") cogsTab(body, d, ctx);
      else if (t === "settings") settingsTab(body, ctx, reload);
    }
    const r = d.range || {};
    const metaText = r.start && r.end
      ? (r.start === r.end ? fmt.date(r.start, { year: true }) : `${fmt.date(r.start, { year: true })} – ${fmt.date(r.end, { year: true })}`)
      : d.as_of ? `as of ${fmt.date(d.as_of, { year: true })}` : null;
    const qbar = K.quickRangeBar(ctx, { metaText });
    const bar = h("div", { class: "fd-bar" }, tabs);
    drawTabs();
    el.append(qbar, bar, body);
    drawBody();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "founder", label: "Founder", icon: ICON, render, dates: true, keywords: "p&l profit loss balance sheet cash flow gst cogs unit economics rto founder",
    when: (s) => !!(s && s.brand && s.brand.founder_mode),
    about: "What is left after everything: GST, goods, shipping, returns, fees, marketing and fixed costs. Real store orders only; every estimate is marked." });
})();
