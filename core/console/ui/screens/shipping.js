/* Shipping: where orders fail after the sale (optional data: inputs/shipments.csv, a courier, or the store's addresses).
   Linear direction (28 Nov), on the kit (kit.js):
   1. Metric header: RTO (or return / chargeback) rate, COD RTO rate, returned, money lost, finished orders; one status label.
   2. Rate by state or postcode area (ranked bars; the account rate is the mark; muted red = clearly above, grey = too
      few orders to call) and a heatmap of the rate by state x payment mode.
   3. Where orders fail: the table by state, city, postcode area, courier, payment, product, campaign (flags as dot + word).
   4. By courier (bars), campaigns into flagged areas (bars), money lost by state (donut).
   5. What to do, every part a proposal: to Meta (tickets for your yes in Actions; profit value and the exclusion list
      behind (i)), to the store (COD-off pincodes, a CSV), to the media buyers (the digest lines).
   Without shipping data: an empty state with one button (Sources > Add a source > Shipping) and the ways to connect it.
   Reads GET /api/shipping and GET /api/shipping/cod_off.csv. Writes nothing. Prefix shp-. */
(() => {
  "use strict";
  const UI = window.UI;
  const { h, fmt } = UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 7h11v9h-11z"/><path d="M13.5 10h4l3 3v3h-7"/><circle cx="6.5" cy="17.5" r="1.6"/><circle cx="17" cy="17.5" r="1.6"/><path d="M5 4.5h6"/></svg>';
  const DIMS = [["state", "State"], ["city", "City"], ["postal_prefix", "Postcode area"], ["courier", "Courier"],
    ["payment_mode", "Payment"], ["product_group", "Product"], ["campaign", "Campaign"]];
  const pct = (v) => (v === null || v === undefined || !isFinite(+v) ? "—" : (100 * +v < 10 && +v > 0 ? (100 * +v).toFixed(1) : Math.round(100 * +v)) + "%");
  const area = (r, dim) => (dim === "postal_prefix" && r.key !== "Unknown" ? r.key + "xxx" : r.label);
  let tdim = "state";

  function money(cur) {
    if (!cur || cur === "INR") return (v) => fmt.inr(v);
    let f;
    try { f = new Intl.NumberFormat(undefined, { style: "currency", currency: cur, maximumFractionDigits: 0 }); } catch (e) { f = null; }
    return (v) => (f ? f.format(+v || 0) : `${cur} ${Math.round(+v || 0)}`);
  }
  /** a flag as a dot + word: muted red dot for clearly higher, muted green for clearly lower, hollow when too few */
  function flag(r, d) {
    const [cls, word, why] = !r.enough ? ["off", "Too few", `Fewer than ${d.min_orders} finished orders: never flagged.`]
      : r.flag === "high" ? ["bad", "Higher", "The whole 95% range sits above the account rate."]
      : r.flag === "low" ? ["ok", "Lower", "The whole 95% range sits below the account rate."] : ["mid", "In line", "The 95% range overlaps the account rate."];
    const el = h("span", { class: "shp-fl" }, h("i", { class: cls }), word);
    K.tip(el, why);
    return el;
  }

  function render(el, ctx) {
    el.classList.add("shp");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/shipping").then((d) => draw(el, d, ctx),
      (e) => { el.replaceChildren(); K.emptyState(el, { art: "truck", title: "Could not read shipping", action: { label: "Try again", onClick: () => render(el, ctx) } }); console.warn(e); });
  }

  /* ------------------------------------------------------------ no shipping data yet */
  function empty(el, d, ctx) {
    const e = d.empty || {};
    const box = h("div", { class: "shp-eb" });
    K.emptyState(box, { art: "truck", title: e.title || "Connect shipping data to see where orders fail", action: { label: "Add a shipping source", onClick: () => ctx.go("sources/add/shipping") } });
    const main = K.card({ id: "connect", title: "Shipping data", span: 8, hero: true, body: box, help: e.hint || "" });
    const opts = K.card({ id: "ways", title: "Ways to connect", span: 4, sub: `${(e.options || []).length} options`,
      help: `The file lands as ${(d.source && d.source.file) || "inputs/shipments.csv"}. Hover a way for what it needs.`,
      body: h("ul", { class: "shp-ways" }, (e.options || []).map((o) => { const li = h("li", { tabindex: "0" }, h("span", { class: "shp-wi", html: ICON, "aria-hidden": "true" }), h("b", null, o.label)); K.tip(li, { title: o.label, body: o.detail }); return li; })) });
    opts.querySelector(".card-h").append(K.details({ title: "What the file needs", body: (b) => b.append(
      h("section", { class: "dr-sec" }, h("h3", null, "Columns"), h("div", { class: "shp-cols" },
        (e.columns || []).map((c) => h("code", { class: (e.required || []).includes(c) ? "req" : null }, c, (e.required || []).includes(c) ? " *" : "")))),
      h("section", { class: "dr-sec" }, h("h3", null, "Status words"), h("p", null, "Status is one of delivered, rto, returned, chargeback, in_transit or lost; a courier's own words (RTO Delivered, Returned to origin) are mapped. Names, phones and street addresses are dropped before the file lands. * = required."))) }, "Columns"));
    K.layout(el, "shipping", [main, opts]);
  }

  /* ------------------------------------------------------------ 1. the metric header */
  function header(d, cur) {
    const s = d.summary || {}, M = money(cur);
    const flagged = (d.by.state || []).filter((r) => r.flag === "high").length + (d.by.postal_prefix || []).filter((r) => r.flag === "high").length;
    const topState = (d.by.state || []).find((r) => r.flag === "high");
    const finished = isFinite(+s.finished) ? +s.finished : 0;
    const inTransit = isFinite(+s.in_transit) ? +s.in_transit : 0;
    const totalShipments = finished + inTransit;
    const codOrders = s.cod_orders != null && isFinite(+s.cod_orders) ? +s.cod_orders : null;
    const codShare = finished > 0 && codOrders !== null ? codOrders / finished : null;
    const prepaidOrders = finished > 0 && codOrders !== null ? Math.max(0, finished - codOrders) : null;
    const prepaidShare = finished > 0 && prepaidOrders !== null ? prepaidOrders / finished : null;
    const rtoCount = s.rto != null && isFinite(+s.rto) ? +s.rto : null;
    const failedCount = (+s.rto || 0) + (+s.returned || 0) + (+s.chargeback || 0) + (+s.lost || 0);
    const deliveredCount = s.delivered != null && isFinite(+s.delivered) ? +s.delivered : (finished > 0 ? Math.max(0, finished - failedCount) : null);
    const deliveredRate = finished > 0 && deliveredCount !== null ? deliveredCount / finished : null;
    const lossPerOrder = finished > 0 && s.money_lost != null && isFinite(+s.money_lost) ? +s.money_lost / finished : null;
    const codOffCount = ((d.proposals && d.proposals.store && d.proposals.store.rows) || []).length;
    const defaults = [
      "lead",
      s.cod_rto_rate != null ? "cod_rto" : null,
      s.returned ? "returned" : null,
      s.chargeback ? "chargeback" : null,
      "lost",
      "finished",
    ].filter(Boolean).slice(0, 5);
    const catalog = [
      { id: "lead", name: d.lead_label || "Lead failure rate", group: "Rates", note: "Primary post-sale failure rate across finished orders",
        make: () => ({ id: "shp-lead", label: d.lead_label, value: pct(d.account_rate), sub: `${fmt.num(s[d.lead] || 0)} orders`,
          help: "Share of finished orders that failed this way: RTO is an order that came back undelivered (return to origin)." }) },
      { id: "cod_rto", name: "COD RTO rate", group: "COD", note: "RTO rate on cash-on-delivery orders only",
        make: () => (s.cod_rto_rate != null ? { id: "shp-cod", label: "COD RTO", value: pct(s.cod_rto_rate), sub: `${fmt.num(s.cod_orders)} COD orders`,
          help: "RTO rate on cash-on-delivery orders only." } : null) },
      { id: "returned", name: "Return rate", group: "Rates", note: "Share of finished orders returned after delivery",
        make: () => (s.returned ? { id: "shp-ret", label: "Returned", value: pct(s.return_rate), sub: `${fmt.num(s.returned)} orders`,
          help: "Orders delivered to the customer and later returned." } : null) },
      { id: "chargeback", name: "Chargeback rate", group: "Rates", note: "Share of finished orders disputed via chargeback",
        make: () => (s.chargeback ? { id: "shp-cb", label: "Charged back", value: pct(s.chargeback_rate), sub: `${fmt.num(s.chargeback)} orders`,
          help: "Prepaid orders reversed through a payment dispute." } : null) },
      { id: "lost", name: "Shipping loss", group: "Loss", note: "Total money lost after the sale to RTOs, returns and chargebacks",
        make: () => ({ id: "shp-lost", label: "Lost", value: M(s.money_lost), sub: "after the sale",
          help: "Shipping both ways on each RTO, the profit and pickup on each return, the fee and the sale on each chargeback, the product cost of each lost parcel." }) },
      { id: "finished", name: "Finished orders", group: "Volume", note: "Orders that reached a final delivery or failure state",
        make: () => ({ id: "shp-fin", label: "Finished orders", num: s.finished, fmt: (v) => fmt.num(v),
          sub: s.from ? `${fmt.date(s.from)}–${fmt.date(s.to)}` : s.in_transit ? `${fmt.num(s.in_transit)} in transit` : null }) },
      { id: "delivered", name: "Delivered rate", group: "Rates", note: "Share of finished orders delivered and kept",
        make: () => (deliveredRate !== null ? { id: "shp-deliv", label: "Delivered rate", value: pct(deliveredRate), sub: `${fmt.num(deliveredCount)} delivered`,
          help: "Share of finished orders that reached the buyer without RTO, return or chargeback." } : null) },
      { id: "rto_rate", name: "Overall RTO rate", group: "Rates", note: "RTO share across all finished orders (COD + prepaid)",
        make: () => (finished > 0 && rtoCount !== null ? { id: "shp-rto", label: "RTO rate", value: pct(rtoCount / finished), sub: `${fmt.num(rtoCount)} RTO orders`,
          help: "Share of all finished orders returned to origin undelivered." } : null) },
      { id: "cod_share", name: "COD share", group: "COD", note: "Share of finished orders placed as cash on delivery",
        make: () => (codShare !== null ? { id: "shp-cod-sh", label: "COD share", value: pct(codShare), sub: `${fmt.num(codOrders)} COD orders`,
          help: "Cash-on-delivery orders ÷ all finished orders." } : null) },
      { id: "prepaid_share", name: "Prepaid share", group: "Payment", note: "Share of finished orders paid upfront",
        make: () => (prepaidShare !== null ? { id: "shp-pre-sh", label: "Prepaid share", value: pct(prepaidShare), sub: `${fmt.num(prepaidOrders)} prepaid`,
          help: "Prepaid orders ÷ all finished orders." } : null) },
      { id: "total_ship", name: "Total shipments", group: "Volume", note: "Finished orders plus shipments currently in transit",
        make: () => (totalShipments > 0 ? { id: "shp-tot", label: "Total shipments", num: totalShipments, fmt: (v) => fmt.num(v),
          sub: inTransit ? `${fmt.num(inTransit)} in transit` : "all finished",
          help: "Every shipment in the dataset, including parcels still in transit." } : null) },
      { id: "loss_per_order", name: "Loss per order", group: "Loss", note: "Average post-sale shipping loss per finished order",
        make: () => (lossPerOrder !== null ? { id: "shp-lpo", label: "Loss per order", value: M(lossPerOrder), sub: "per finished order",
          help: "Total post-sale loss ÷ finished orders." } : null) },
      { id: "flagged", name: "Flagged areas", group: "Risk", note: "States and postcode areas clearly above account rate",
        make: () => ({ id: "shp-flag", label: "Flagged areas", num: flagged, fmt: (v) => fmt.num(v),
          sub: codOffCount ? `${fmt.num(codOffCount)} COD-off pincodes` : "states & pincodes",
          help: "States and postcode areas whose 95% confidence range sits above the account failure rate." }) },
    ];
    return K.takeaway({
      verdict: flagged ? "attention" : "good",
      status: topState ? `${topState.label} ${pct(topState.rate)}` : flagged ? `${flagged} areas above` : "No area flagged",
      notes: (d.say || []).slice(0, 4),
      metricsKey: "shipping",
      defaults,
      max: 10,
      catalog,
      more: { title: "How the rates are worked out", body: (b) => b.append(h("section", { class: "dr-sec" }, h("h3", null, "Method"), h("p", null, d.method || "")),
        h("section", { class: "dr-sec" }, h("h3", null, "Flags"), h("p", null, `A row needs ${d.min_orders} finished orders before it can be flagged; Higher or Lower means the whole 95% Wilson range sits above or below the account's ${pct(d.account_rate)}.`))) },
    });
  }

  /* ------------------------------------------------------------ 2. rate by region + state x payment heatmap */
  function leadCard(d) {
    const useState = (d.by.state || []).some((r) => r.key !== "Unknown" && r.enough);
    const dim = useState ? "state" : "postal_prefix";
    const rows = (d.by[dim] || []).filter((r) => r.key !== "Unknown").slice(0, 16)
      .map((r) => ({ label: area(r, dim), value: r.rate, enough: r.enough,
        color: !r.enough ? "var(--s3)" : r.flag === "high" ? "var(--neg)" : "var(--c1)",
        title: `${r.orders} finished${r.enough ? ` · 95% ${pct(r.ci_low)}–${pct(r.ci_high)}` : " · too few to flag"}` }));
    rows.sort((a, b) => (!a.enough) - (!b.enough) || b.value - a.value);
    const box = h("div", { class: "shp-chart" });
    const card = K.card({ id: "lead", title: `${d.lead_label} by ${useState ? "state" : "postcode area"}`, span: 8, hero: true, body: box,
      sub: `account ${pct(d.account_rate)}`,
      help: `${d.method || ""} Red bars are clearly above the account rate (dashed line); grey bars have under ${d.min_orders} finished orders and are never flagged.` });
    UI.charts.bars(box, rows, { fmt: pct, label: card.getAttribute("aria-label"), labelCol: useState ? "State" : "Postcode area", valueCol: d.lead_label,
      mark: { value: d.account_rate, label: `Account ${pct(d.account_rate)}` } });
    return card;
  }
  function heatCard(d) {
    const box = h("div");
    const S = (d.by.state || []).filter((r) => r.key !== "Unknown" && r.orders > 0).slice(0, 10);
    const card = K.card({ id: "heat", title: "RTO by state and payment", span: 4, body: box,
      help: "RTO rate for each state, split into cash on delivery and prepaid orders. Darker is a higher rate. Hover for the orders behind each cell." });
    if (!S.length || !S.some((r) => r.cod_orders != null)) { K.emptyState(box, { art: "chart", title: "No state or payment column" }); return card; }
    const cell = (r, cod) => { const n = cod ? +r.cod_orders || 0 : r.orders - (+r.cod_orders || 0), x = cod ? +r.cod_rto || 0 : r.rto - (+r.cod_rto || 0); return n ? [x / n, `${x} of ${n} orders`] : [null, ""]; };
    K.charts.heatmap(box, { rows: S.map((r) => r.label), cols: ["COD", "Prepaid"],
      values: S.map((r) => [cell(r, true)[0], cell(r, false)[0]]), notes: S.map((r) => [cell(r, true)[1], cell(r, false)[1]]) },
    { fmt: pct, rowLabel: "State", label: "RTO rate by state and payment mode", diverging: false });
    return card;
  }

  /* ------------------------------------------------------------ 3. the table */
  function tableCard(d, cur) {
    const M = money(cur), box = h("div", { class: "shp-tw" });
    const show = { rto: d.summary.rto > 0, returned: d.summary.returned > 0, chargeback: d.summary.chargeback > 0 };
    const th = (c, i, why) => { const e = h("th", { scope: "col", class: i ? "n" : null }, c); if (why) K.tip(e, why); return e; };
    function paint() {
      const rows = d.by[tdim] || [];
      box.replaceChildren(rows.length ? h("table", { class: "led" },
        h("thead", null, h("tr", null, [th(DIMS.find((x) => x[0] === tdim)[1], 0), th("Finished", 1, "Orders that reached an end state (not in transit)."),
          show.rto && th("RTO", 1), show.returned && th("Returned", 1), show.chargeback && th("Charged back", 1),
          th(d.lead_label, 1), th("95% range", 1, "Wilson 95% range of the rate: where the true rate likely sits."),
          th("Lost", 1, "Shipping both ways on an RTO, the profit and pickup on a return, the fee and the sale on a chargeback."), h("th", { scope: "col" }, "Flag")].filter(Boolean))),
        h("tbody", null, rows.slice(0, 60).map((r) => h("tr", { class: !r.enough ? "dim" : null },
          h("td", null, area(r, tdim)),
          h("td", { class: "n" }, fmt.num(r.orders)),
          show.rto ? h("td", { class: "n" }, fmt.num(r.rto)) : null,
          show.returned ? h("td", { class: "n" }, fmt.num(r.returned)) : null,
          show.chargeback ? h("td", { class: "n" }, fmt.num(r.chargeback)) : null,
          h("td", { class: "n" }, h("b", null, pct(r.rate))),
          h("td", { class: "n muted" }, r.ci_low === null ? "—" : `${pct(r.ci_low)}–${pct(r.ci_high)}`),
          h("td", { class: "n" }, M(r.money_lost)),
          h("td", null, flag(r, d))))))
        : h("p", { class: "shp-none" }, "No such column in the shipping file."));
    }
    const seg = K.seg(DIMS.map(([value, label]) => ({ value, label })), tdim, (v) => { tdim = v; paint(); }, { small: true, label: "Break down by" });
    paint();
    return K.card({ id: "table", title: "Where orders fail", span: 12, tools: [seg.el], body: box,
      help: `Finished orders only. A row needs ${d.min_orders} finished orders before it can be flagged; Higher or Lower means the whole 95% range sits above or below the account's ${pct(d.account_rate)}.` });
  }

  /* ------------------------------------------------------------ 4. courier, campaigns, money lost */
  function courierCard(d) {
    const box = h("div"), cour = (d.by.courier || []).filter((r) => r.key !== "Unknown");
    const card = K.card({ id: "courier", title: "By courier", span: 4, body: box,
      help: "The same rate per courier; red is clearly above the account. Worth a word with that courier, or moving the worst pincodes to another." });
    if (!cour.length) { K.emptyState(box, { art: "truck", title: "No courier column" }); return card; }
    UI.charts.bars(box, cour.slice(0, 8).map((r) => ({ label: r.label, value: r.rate, color: !r.enough ? "var(--s3)" : r.flag === "high" ? "var(--neg)" : "var(--c1)", title: `${fmt.num(r.orders)} finished` })),
      { fmt: pct, mark: { value: d.account_rate }, label: "Rate by courier", labelCol: "Courier", valueCol: d.lead_label });
    return card;
  }
  function campaignCard(d) {
    const box = h("div"), camp = d.campaign_into_flagged || [];
    const card = K.card({ id: "campaigns", title: "Campaigns into flagged areas", span: 4, body: box,
      help: "For each Meta campaign (matched from the order's utm_campaign), the share of its finished orders that went to a flagged state or postcode area." });
    if (!camp.length) { K.emptyState(box, { art: "calm", title: (d.by.campaign || []).length > 1 ? "No campaign leans into a flagged area" : "Orders carry no utm_campaign" }); return card; }
    UI.charts.bars(box, camp.map((c) => ({ label: c.campaign, value: c.share, title: `${fmt.num(c.orders)} orders` })), { fmt: pct, label: "Share of orders into flagged areas", labelCol: "Campaign", valueCol: "Share" });
    return card;
  }
  function lostCard(d, cur) {
    const box = h("div", { class: "shp-donut" }), M = money(cur);
    const S = (d.by.state || []).filter((r) => r.money_lost > 0).sort((a, b) => b.money_lost - a.money_lost);
    const top = S.slice(0, 4).map((r) => ({ name: r.label, value: r.money_lost }));
    const rest = S.slice(4).reduce((a, r) => a + r.money_lost, 0);
    if (rest > 0) top.push({ name: "Other", value: rest });
    const card = K.card({ id: "lost", title: "Money lost by state", span: 4, body: box, help: "Where the money lost after the sale comes from: shipping both ways on RTOs, returns and chargebacks." });
    if (!top.length) { K.emptyState(box, { art: "calm", title: "Nothing lost yet" }); return card; }
    K.charts.donut(box, top, { center: M(d.summary.money_lost), sub: "lost", fmt: M, size: 120 });
    return card;
  }

  /* ------------------------------------------------------------ 5. proposals */
  function proposals(d, ctx, cur) {
    const P = d.proposals || {}, M = money(cur);
    const meta = P.meta || {}, tk = meta.tickets || [];
    const toMeta = K.card({ id: "to-meta", title: "To Meta", span: 4, sub: tk.length ? `${tk.length} proposals` : "none",
      help: `Location changes are proposals for your yes in Actions: nothing changes in Meta until you approve, and the agent never uploads a list. ${(P.capi || {}).text || ""}`,
      body: (b) => {
        if (tk.length) b.append(h("ul", { class: "shp-tk" }, tk.map((t) => { const li = h("li", null, h("span", { class: "shp-fl" }, h("i", { class: t.kind === "exclude" ? "bad" : "mid" }), t.kind === "exclude" ? "Exclude" : "Bid down"),
          h("b", null, t.change_text), h("span", { class: "num muted" }, `${M(t.gp_at_stake_per_month)}/mo`)); K.tip(li, `${t.why} (${t.ticket_id})`); return li; })),
        h("button", { type: "button", class: "btn line sm", onclick: () => ctx.go("actions") }, "Open Actions"));
        else K.emptyState(b, { art: "calm", title: "No location change proposed" });
        if ((P.audience || {}).text) b.append(K.details({ title: "Exclusion list", body: (x) => x.append(h("p", null, P.audience.text)) }, "Exclusion list"));
      } });
    const st = P.store || {};
    const toStore = K.card({ id: "to-store", title: "To the store", span: 4, sub: (st.rows || []).length ? `${st.rows.length} COD-off pincodes` : "none",
      help: `${st.text || ""} Pincodes with ${st.min_orders || 10}+ COD orders whose RTO rate is clearly above the store's COD average.`,
      body: (b) => {
        if (!(st.rows || []).length) { K.emptyState(b, { art: "calm", title: "No pincode to switch" }); return; }
        const box = h("div");
        b.append(box);
        UI.charts.bars(box, st.rows.slice(0, 8).map((r) => ({ label: `${r.pincode}${r.city ? " · " + r.city : ""}`, value: r.rto_rate, color: "var(--neg)", title: `${r.rto} of ${r.cod_orders} COD · ${M(r.money_lost)} lost` })),
          { fmt: pct, mark: { value: st.account_cod_rto_rate }, label: "COD RTO rate by pincode", labelCol: "Pincode", valueCol: "COD RTO" });
        if (st.has_csv) b.append(h("a", { class: "btn line sm", href: "/api/shipping/cod_off.csv", download: "" }, "Download CSV"));
      } });
    const toBuyers = K.card({ id: "to-buyers", title: "To the media buyers", span: 4, sub: `${(d.say || []).length} lines`,
      help: "These lines go in the daily report and the always-on message. Messages are held while the brand's sending switch is off.",
      body: (b) => ((d.say || []).length ? b.append(h("ul", { class: "shp-say-l" }, d.say.map((x) => h("li", null, x)))) : K.emptyState(b, { art: "calm", title: "Nothing to tell them today" })) });
    return [toMeta, toStore, toBuyers];
  }

  function draw(el, d, ctx) {
    el.replaceChildren();
    if (!d.connected) { empty(el, d, ctx); return; }
    const cur = d.currency || "INR";
    el.append(header(d, cur));
    K.layout(el, "shipping", [leadCard(d), heatCard(d), tableCard(d, cur), courierCard(d), campaignCard(d), lostCard(d, cur), ...proposals(d, ctx, cur)]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "shipping", label: "Shipping", icon: ICON, render, keywords: "rto ndr courier pincode zip chargeback returns delivery cod",
    about: "Where orders fail after the sale: return-to-origin (RTO), returns and chargebacks by state, pincode, courier and payment mode, and what to do about it. Needs shipping data; everything here is a proposal." });
})();
