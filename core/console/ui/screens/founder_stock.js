/* Stock & reorder (founder mode, ticket T9.8): a sales forecast per product and part, when to order or start making
   more, how many, what it costs, and where the stock sits. Only for a brand whose founder.yaml turns founder mode on
   (the same when() as Founder). Linear direction, black and white; red only for a cash shortfall.
     header     order now, order soon, cash needed, slow stock tied up, forecast accuracy (back-test)
     needs      what to add so the plan is complete (stock counts, lead times, costs)
     order      the "Order by" table, soonest first: trend sparkline, confidence, quantity, cost, landing day, Mark as
                ordered. A row opens a drawer with the big chart (sales vs forecast), the reason and every number's source
     parts      the bill of materials: pieces per kit, kits you can make now, parts to buy
     plan       units to make or buy per item per week for the next weeks
     places     stock and cover per warehouse, and transfers when one is low and another has spare
     cash       cash needed vs cash on hand, and which orders go first when it is short
     slow       stock with no sale in 30+ days or far too much cover, at cost
     orders     orders marked here (counted as incoming until received or cancelled)
     events     upcoming sales and launches, and the multiplier the plan uses for each
   Settings live in a drawer (owner). Read-only: it suggests, it never places a purchase order.
   Reads GET /api/desk/reorder/plan. Writes POST desk/reorder/settings (owner), desk/reorder/mark_ordered and
   desk/reorder/order_status (editor). Export: GET /api/desk/reorder/export.csv. Styles: screens/founder_stock.css (fs-). */
(() => {
  "use strict";
  const { h, fmt, toast } = window.UI;
  const K = window.K;
  const S = (tag, attrs, ...kids) => h("svg:" + tag, attrs, ...kids);
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9l9-5 9 5v10H3z"/><path d="M7 19v-6h10v6"/><path d="M7 16h10"/></svg>';
  const ABOUT = "When to buy or make more stock, how many, and what it costs. It only suggests; it never places an order.";
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const NA = "n/a";
  const num = (v) => (ok(v) ? fmt.num(Math.round(+v)) : NA);
  const num1 = (v) => (ok(v) ? (Math.abs(+v) < 10 ? (+v).toFixed(1).replace(/\.0$/, "") : fmt.num(Math.round(+v))) : NA);
  const money = (v) => (ok(v) ? fmt.inrFull(v) : NA);
  const moneyS = (v) => (ok(v) ? fmt.inr(v) : NA);
  const pct = (v) => (ok(v) ? `${Math.round(+v * 100)}%` : NA);
  const day = (iso) => (iso ? fmt.date(iso) : NA);
  const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
  const daysFrom = (a, b) => Math.round((Date.parse(b + "T00:00:00Z") - Date.parse(a + "T00:00:00Z")) / 864e5);
  function rel(iso, asOf) {
    if (!iso) return "";
    const n = daysFrom(asOf || todayIso(), iso);
    if (n === 0) return "today";
    if (n === 1) return "tomorrow";
    if (n === -1) return "yesterday";
    return n > 0 ? `in ${n} days` : `${-n} days ago`;
  }
  const KIND = { product: "Product", part: "Part" };
  const ARROW = { up: "↑", down: "↓", flat: "→" };
  const tipped = (node, body, title) => { K.tip(node, title ? { title, body } : body); return node; };
  /** a server sentence as a short line: the first clause, cut to n words; the full text behind a tooltip */
  function brief(text, n = 9) {
    const s = String(text || "").trim();
    const first = s.split(/(?<=[.;:!?])\s/)[0].replace(/[.;:]$/, "");
    const w = first.split(/\s+/);
    const short = w.length > n ? `${w.slice(0, n).join(" ")}…` : first;
    const el = h("span", { class: "fs-brief" }, short);
    if (short !== s) K.tip(el, s);
    return el;
  }
  const st = { data: null };

  function render(el, ctx) {
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    return load(ctx).then((d) => { draw(el, d, ctx); }, (e) => K.emptyState(el, { art: "box", title: "Could not read the stock plan",
      hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } }));
  }
  /** read today's stock from the store (read only), then redraw. Only when the owner clicks "Read stock" (PRD-21 T12):
      opening the screen never starts a read; the nightly job keeps the counts current. */
  let reading = false;
  function readStock(ctx, quiet) {
    if (reading) return Promise.resolve();
    reading = true;
    const name = ((st.data || {}).stock_source || {}).store || "the store";
    if (!quiet) toast(`Reading stock from ${name}. This can take a minute.`);
    return ctx.api("/api/desk/reorder/refresh_stock", { method: "POST", body: {} })
      .then((r) => { toast(`Read ${fmt.num(r.skus || 0)} items from ${name}.`, "ok"); refresh(ctx); },
        (e) => toast(`Could not read stock from ${name}: ${e.message}`, "err"))
      .finally(() => { reading = false; });
  }
  const load = (ctx, fresh = false) => ctx.api("/api/desk/reorder/plan", { fresh }).then((d) => (st.data = d));

  /* ------------------------------------------------------------ empty and off */
  function emptyView(el, d, ctx) {
    const e = d.empty || {};
    const box = h("div", { class: "fs-empty" });
    const node = K.emptyState(box, { art: "box", title: e.title || "No stock count yet", hint: "Connect your store to plan stock." });
    const t = node.querySelector("h3");
    if (t && d.why) t.append(" ", K.help(d.why));
    node.append(K.setup.button("shopify", { onDone: () => refresh(ctx) }));
    el.append(K.card({ id: "empty", title: "Stock & reorder", span: 12, body: box,
      help: "Once stock is connected, each item gets a forecast, an order-by date, a quantity and its cost." }));
  }

  /* ------------------------------------------------------------ small pieces */
  function chip(status, label) { return h("span", { class: ["fs-st", "fs-" + status] }, label || status); }
  function conf(c) {
    const t = { high: "High confidence: 8+ weeks of sales that swing little from week to week.",
      medium: "Medium confidence: 4+ weeks of sales.", low: "Low confidence: a new item, or sales that jump around. Check the number." }[c] || "";
    return tipped(h("span", { class: ["fs-conf", "fs-c-" + (c || "low")] }, h("i", { "aria-hidden": "true" }), c || "low"), t);
  }
  function estTag(basis) {
    return tipped(h("sup", { class: "fs-est" }, "est."), basis || "Estimate");
  }
  function trendCell(p) {
    const wrap = h("span", { class: "fs-trend" });
    if (p.chart) wrap.append(spark(p.chart));
    if (ok(p.trend_pct)) {
      const a = h("span", { class: ["fs-arrow", "fs-" + (p.arrow || "flat")] }, `${ARROW[p.arrow] || ""} ${pct(Math.abs(p.trend_pct))}`);
      tipped(a, `About ${num1(p.now_rate)} a day in the last 2 weeks, against ${num1(p.then_rate)} a day 4 weeks before.`);
      wrap.append(a);
    } else wrap.append(h("small", { class: "fs-muted" }, ok(p.rate_per_day) ? `${num1(p.rate_per_day)}/day` : ""));
    return wrap;
  }

  /** weekly units: actual (solid) then forecast (dashed), one small line */
  function spark(c) {
    const W = 96, H = 26;
    const a = (c.weeks_actual || []).map((v) => (ok(v) ? +v : null)), f = (c.weeks_ahead || []).map((v) => (ok(v) ? +v : null));
    const all = a.concat(f).filter((v) => v !== null);
    const svg = S("svg", { class: "fs-spark", viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
      "aria-label": `Weekly units: last ${a.length} weeks and the next ${f.length} weeks forecast` });
    if (all.length < 2) return svg;
    const max = Math.max(...all) || 1, n = a.length + f.length;
    const X = (i) => 2 + (i * (W - 4)) / Math.max(1, n - 1), Y = (v) => H - 3 - (v / max) * (H - 6);
    const path = (vals, off) => { let d = "", pen = false; vals.forEach((v, i) => { if (v === null) { pen = false; return; } d += `${pen ? "L" : "M"}${X(i + off).toFixed(1)},${Y(v).toFixed(1)}`; pen = true; }); return d; };
    svg.append(S("path", { d: path(a, 0), class: "fs-sa" }));
    const lastA = [...a].reverse().find((v) => v !== null);
    if (f.length) svg.append(S("path", { d: (lastA !== undefined ? `M${X(a.length - 1).toFixed(1)},${Y(lastA).toFixed(1)}` : "") + path(f, a.length).replace(/^M/, lastA !== undefined ? "L" : "M"), class: "fs-sf" }));
    return svg;
  }

  /** the big chart: daily sales (gaps on sold-out days), the forecast made 14 days ago, and the forecast ahead */
  function bigChart(c, p) {
    const box = h("div", { class: "fs-big" });
    const past = (c.past || []).map((v) => (ok(v) ? +v : null)), ahead = (c.ahead || []).map((v) => (ok(v) ? +v : 0));
    const bt = (c.backtest || []).map((v) => (ok(v) ? +v : null));
    const p0 = Date.parse(c.past_start + "T00:00:00Z"), a0 = Date.parse(c.ahead_start + "T00:00:00Z"), b0 = Date.parse(c.backtest_start + "T00:00:00Z");
    const t1 = a0 + (ahead.length - 1) * 864e5;
    const vals = past.filter((v) => v !== null).concat(ahead, bt.filter((v) => v !== null));
    const max = Math.max(1, ...vals);
    function paint() {
      const W = Math.max(280, Math.round(box.clientWidth) || 560), H = 200, ml = 34, mr = 8, mt = 8, mb = 22;
      const X = (t) => ml + ((t - p0) / Math.max(1, t1 - p0)) * (W - ml - mr), Y = (v) => mt + (1 - v / max) * (H - mt - mb);
      const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
        "aria-label": `Units sold a day and the forecast for ${p.name}` });
      [0, max / 2, max].forEach((v) => {
        svg.append(S("line", { x1: ml, x2: W - mr, y1: Y(v), y2: Y(v), class: "fs-grid" }),
          S("text", { x: ml - 6, y: Y(v) + 3, "text-anchor": "end", class: "fs-ax" }, num1(v)));
      });
      past.forEach((v, i) => { if (v === null) { const x = X(p0 + i * 864e5); svg.append(S("rect", { x: x - 1.5, y: mt, width: 3, height: H - mt - mb, class: "fs-gap" })); } });
      const line = (arr, t0, cls) => { let d = "", pen = false; arr.forEach((v, i) => { if (v === null) { pen = false; return; } d += `${pen ? "L" : "M"}${X(t0 + i * 864e5).toFixed(1)},${Y(v).toFixed(1)}`; pen = true; }); svg.append(S("path", { d, class: cls })); };
      line(past, p0, "fs-la");
      if (bt.length) line(bt, b0, "fs-lb");
      line(ahead, a0, "fs-lf");
      const xt = X(a0);
      svg.append(S("line", { x1: xt, x2: xt, y1: mt, y2: H - mb, class: "fs-today" }), S("text", { x: xt + 4, y: mt + 9, class: "fs-ax" }, "today"));
      [[p0, c.past_start], [a0, c.ahead_start], [t1, new Date(t1).toISOString().slice(0, 10)]].forEach(([t, iso], i) =>
        svg.append(S("text", { x: X(t), y: H - 6, "text-anchor": i === 0 ? "start" : i === 2 ? "end" : "middle", class: "fs-ax" }, fmt.date(iso))));
      box.replaceChildren(svg);
    }
    requestAnimationFrame(paint); setTimeout(paint, 60);
    if ("ResizeObserver" in window) new ResizeObserver(() => paint()).observe(box);
    const legend = h("ul", { class: "legend fs-legend" },
      h("li", null, h("i", { class: "fs-k fs-ka" }), "Sold a day"),
      bt.length ? h("li", null, h("i", { class: "fs-k fs-kb" }), "Forecast made 14 days ago") : null,
      h("li", null, h("i", { class: "fs-k fs-kf" }), "Forecast"),
      past.some((v) => v === null) ? h("li", null, h("i", { class: "fs-k fs-kg" }), "Sold out (left out)") : null);
    return h("div", null, legend, box);
  }

  /* ------------------------------------------------------------ header */
  function header(d, ctx, openSettings) {
    const c = d.counts || {}, need = d.cash_needed || {}, dead = d.dead_stock || {}, acc = d.accuracy || {}, cash = d.cash || {};
    // one visible action (read stock, the day's job); the export and the settings sit in the ⋯ menu
    const exportCsv = () => { const a = h("a", { href: "/api/desk/reorder/export.csv", download: "", style: { display: "none" } }); document.body.append(a); a.click(); a.remove(); };
    const src = d.stock_source || {};
    const read = src.can_refresh ? tipped(h("button", { type: "button", class: "btn line sm", "data-role": "editor",
      onclick: () => readStock(ctx, false) }, `Read stock from ${src.store}`),
      src.stale ? `The counts are old. Reads today's counts from ${src.store}, read only. Also runs each night.`
        : `Reads today's counts from ${src.store}, read only. Also runs each night.`) : null;
    if (read && src.stale) read.classList.replace("line", "primary");
    const more = K.rowMenu([
      { label: "Export purchase list", hint: "CSV by supplier: quantity, cost, GST, order-by date", onClick: exportCsv },
      { label: "Stock settings", onClick: openSettings },
    ], "More stock actions");
    return K.takeaway({
      id: "fs-head", headline: d.takeaway,
      verdict: cash.short ? "bad" : (c.order_now_total ? "attention" : "good"),
      status: c.order_now_total ? `${c.order_now_total} to order now` : "Nothing urgent",
      say: (d.stock_source || {}).note,
      numbers: [
        { id: "fs-now", label: "Order now", num: c.order_now_total || 0, fmt: (v) => fmt.num(Math.round(v)),
          sub: c.sold_out ? `${c.sold_out} sold out` : `within ${d.settings.now_days} days`,
          help: `Items whose order-by day is past or within ${d.settings.now_days} days, and items sold out now.` },
        { id: "fs-soon", label: "Order soon", num: c.order_soon_total || 0, fmt: (v) => fmt.num(Math.round(v)), sub: `within ${d.settings.soon_days} days` },
        { id: "fs-cash", label: "Cash needed", num: need.total || 0, fmt: (v) => fmt.inr(v), sub: need.gst ? `incl. ${moneyS(need.gst)} GST` : "now and soon",
          help: `${need.gst_note || ""} Before GST: ${money(need.before_gst)}.${need.missing_cost ? ` ${need.missing_cost} items have no unit cost yet.` : ""}` },
        { id: "fs-dead", label: "Slow stock", num: dead.value || 0, fmt: (v) => fmt.inr(v), sub: `${num(dead.units)} units at cost`, help: dead.rule },
        { id: "fs-acc", label: "Forecast error", value: ok(acc.error_pct) ? pct(acc.error_pct) : NA, sub: ok(acc.daily_error_pct) ? `${pct(acc.daily_error_pct)} day by day` : "not enough history",
          help: acc.say },
      ],
      tools: [read, more].filter(Boolean),
      more: { title: "How it is worked out", body: (b) => b.append(...(d.method || []).map((m) => h("section", { class: "dr-sec" }, h("h3", null, m.name), h("p", null, m.formula)))) },
    });
  }

  function needsCard(d) {
    const items = [...(d.needs || []).map((t) => ["Add this", t]), ...(d.warnings || []).map((t) => ["Check", t])];
    if (!items.length) return null;
    return K.card({ id: "needs", title: "To make the plan complete", span: 12, sub: `${items.length}`,
      body: h("ul", { class: "fs-needs" }, items.map(([k, t]) => h("li", null, h("b", null, k), brief(t)))) });
  }

  /* ------------------------------------------------------------ the order-by table */
  function orderCard(d, ctx) {
    const rows = (d.items || []).filter((p) => p.status !== "idle");
    const asOf = d.as_of;
    const th = (t, n, tip) => { const e = h("th", { scope: "col", class: n ? "n" : null }, t); if (tip) K.tip(e, tip); return e; };
    const body = h("tbody", null, rows.map((p) => {
      const mark = h("button", { type: "button", class: "btn line sm", "data-role": "editor", disabled: p.on_hand === null || null },
        p.action === "make" ? "Mark as started" : "Mark as ordered");
      mark.addEventListener("click", (e) => { e.stopPropagation(); openItem(p, d, ctx, true); });
      const tr = h("tr", { class: "fs-row", tabindex: "0", "aria-label": `${p.name}: details` },
        h("td", null, h("div", { class: "fs-name" }, h("span", null, p.name), h("small", null, KIND[p.kind] || p.kind, p.supplier ? ` · ${p.supplier}` : "")), conf(p.confidence)),
        h("td", null, trendCell(p)),
        h("td", null, chip(p.status, p.status_label)),
        h("td", { class: "n" }, p.on_hand === null ? h("span", { class: "fs-muted" }, "add count") : h("span", null, num(p.on_hand), String(p.on_hand_basis || "").startsWith("estimate") ? estTag(p.on_hand_basis) : null)),
        h("td", { class: "n" }, ok(p.cover_days) ? `${num(p.cover_days)} days` : NA),
        h("td", null, p.order_by ? h("div", { class: "fs-by" }, h("span", null, day(p.order_by)), h("small", null, rel(p.order_by, asOf))) : NA),
        h("td", { class: "n" }, p.qty ? h("div", { class: "fs-by" }, h("b", null, num(p.qty)), ok(p.kits_equivalent) ? h("small", null, `${num1(p.kits_equivalent)} kits`) : null) : "0"),
        h("td", { class: "n" }, p.qty ? money(p.cash) : NA),
        h("td", null, p.qty ? day(p.lands_if_today) : NA),
        h("td", { class: "fs-act" }, p.qty ? mark : null));
      tr.addEventListener("click", () => openItem(p, d, ctx, false));
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") openItem(p, d, ctx, false); });
      return tr;
    }));
    const table = h("table", { class: "led fs-t" }, h("thead", null, h("tr", null,
      th("Item"), th("Trend", false, "Weekly units sold (solid) and the forecast (dashed). The arrow compares the last 2 weeks with 4 weeks before."),
      th("Status"), th("On hand", true), th("Lasts", true, "Days until what is on hand runs out, with incoming stock added on the day it lands."),
      th("Order by", false, "The last day to order (or start making) so new stock lands before you dip into the safety stock."),
      th("Suggested", true, "Sales until it lands plus your target cover and safety stock, minus stock and incoming. Rounded up to the pack."),
      th("Cost", true, "Quantity x unit cost, plus GST on the purchase."), th("Lands", false, "If you order today: today + lead time."), th(""))), body);
    return K.card({ id: "order", title: "Order by", span: 12, sub: `${rows.length} items · soonest first`, help: "Click a row for the chart, the reason and where every number comes from.",
      body: rows.length ? h("div", { class: "fs-tw" }, table) : K.emptyState(null, { art: "calm", title: "Nothing selling yet" }) });
  }

  /* ------------------------------------------------------------ one item: the drawer */
  function openItem(p, d, ctx, focusOrder) {
    const s = d.settings || {};
    window.UI.drawer({ title: p.name, sub: `${KIND[p.kind] || p.kind}${p.supplier ? " · " + p.supplier : ""} · ${p.action === "make" ? "you make it" : "you buy it"}`,
      tags: [{ label: p.status_label, kind: "hold" }, { label: `${p.confidence} confidence`, kind: "line" }], width: "min(640px, 100vw)",
      body: (b) => {
        if (p.chart) b.append(h("section", { class: "dr-sec" }, h("h3", null, "Sales and forecast"), bigChart(p.chart, p)));
        b.append(h("section", { class: "dr-sec" }, h("h3", null, "Why this forecast"), h("p", null, p.reason || "No sales history yet."),
          p.backtest ? h("p", { class: "fs-muted" }, `Back-test: forecast ${num(p.backtest.forecast)}, sold ${num(p.backtest.actual)} (off ${pct(p.backtest.error_pct)})`) : null));
        const row = (k, v, src) => h("div", null, h("dt", null, k), h("dd", null, v), src ? h("small", null, src) : null);
        b.append(h("section", { class: "dr-sec" }, h("h3", null, "The numbers"), h("dl", { class: "fs-dl" },
          row("On hand", num(p.on_hand), p.on_hand_basis),
          row("Incoming", num(p.incoming), (p.incoming_parts || []).map((x) => `${num(x.qty)} on ${day(x.date)} (${x.what}${x.date_given ? "" : ", date = lead time"})`).join("; ") || "Nothing on the way"),
          row("Forecast", `${num1(p.rate_per_day)} a day`, p.rate_basis),
          row("Lead time", `${p.lead_time_days} days`, p.lead_source),
          row("Safety stock", num(p.safety_stock), `${p.safety_basis}${ok(p.safety_days_equiv) ? ` (about ${num1(p.safety_days_equiv)} days)` : ""}`),
          row("Reorder point", num(p.reorder_point), "Forecast sales during the lead time + safety stock"),
          row("Runs out", p.runs_out ? `${day(p.runs_out)} (${num(p.cover_days)} days)` : NA, p.back_in ? `Sold out until ${day(p.back_in)}, when incoming stock lands` : "On hand, with incoming added on the day it lands"),
          row("Order by", p.order_by ? `${day(p.order_by)} (${rel(p.order_by, d.as_of)})` : NA, "Lands before the safety stock is used"),
          row("Suggested", `${num(p.qty)}${ok(p.kits_equivalent) ? ` (${num1(p.kits_equivalent)} kits)` : ""}`, `Needed ${num1(p.qty_raw)}; min ${num(p.moq)}, pack ${num(p.case_pack)} (${p.pack_source}); covers ${p.target_cover_days} days`),
          row("Unit cost", money(p.unit_cost), p.cost_basis),
          row("Cash", money(p.cash), ok(p.gst) && p.gst ? `${money(p.cost)} + ${money(p.gst)} GST` : "No GST added"),
          ok(p.margin_per_unit) ? row("Earns per unit", money(p.margin_per_unit), p.kind === "part" ? "Profit per piece in the products it goes into" : "Average price before GST minus unit cost") : null)));
        if (p.weeks && p.weeks.length) {
          b.append(h("section", { class: "dr-sec" }, h("h3", null, p.action === "make" ? "Make plan" : "Buy plan"),
            h("div", { class: "fs-scroll" }, h("table", { class: "t wide fs-wk" },
              h("thead", null, h("tr", null, h("th", null, "Week of"), h("th", { class: "n" }, "Sells"), h("th", { class: "n" }, p.action === "make" ? "Make" : "Lands"), h("th", null, "Start by"), h("th", { class: "n" }, "Left"))),
              h("tbody", null, p.weeks.map((w) => h("tr", null, h("td", null, day(w.week)), h("td", { class: "n" }, num(w.demand)), h("td", { class: "n" }, w.make ? h("b", null, num(w.make)) : ""),
                h("td", null, w.start_by ? day(w.start_by) + (w.late ? " (late)" : "") : ""), h("td", { class: "n" }, num(w.stock_end)))))))));
        }
        if (p.on_hand !== null) b.append(orderForm(p, d, ctx, focusOrder));
      } });
  }

  function orderForm(p, d, ctx, focus) {
    const qty = h("input", { type: "number", min: "1", step: "1", value: String(p.qty || p.case_pack || 1), class: "fs-in", "aria-label": "Quantity" });
    const when = h("input", { type: "date", value: p.lands_if_today || "", class: "fs-in", "aria-label": "Expected date" });
    const cost = h("input", { type: "number", min: "0", step: "0.01", value: ok(p.unit_cost) ? String(p.unit_cost) : "", class: "fs-in", "aria-label": "Unit cost before GST" });
    const note = h("input", { type: "text", maxlength: "200", placeholder: "Supplier, invoice or batch note", class: "fs-in", "aria-label": "Note" });
    const save = h("button", { type: "button", class: "btn primary sm", "data-role": "editor" }, p.action === "make" ? "Mark as started" : "Mark as ordered");
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        const r = await ctx.api("/api/desk/reorder/mark_ordered", { method: "POST", body: { item: p.key, qty: +qty.value, expected_date: when.value, unit_cost: cost.value === "" ? null : +cost.value, note: note.value } });
        toast(`${num(r.saved.qty)} of ${p.name} counted as incoming from ${day(r.saved.expected_date)}. ${r.note}`, "ok");
        refresh(ctx);
      } catch (e) { toast(e.message, "err"); save.disabled = false; }
    });
    const lab = (t, el) => h("label", { class: "fs-f" }, h("span", null, t), el);
    const sec = h("section", { class: "dr-sec fs-form" }, h("h3", null, p.action === "make" ? "Mark a production run" : "Mark as ordered"),
      h("p", { class: "fs-muted" }, "Recorded here only. No order is sent."),
      h("div", { class: "fs-fg" }, lab("Quantity", qty), lab("Expected on", when), lab("Unit cost before GST", cost), lab("Note", note)), save);
    if (focus) setTimeout(() => { sec.scrollIntoView({ block: "nearest" }); qty.focus(); }, 240);
    return sec;
  }

  /* ------------------------------------------------------------ parts */
  function partsCard(d) {
    const c = d.components;
    if (!c || !(c.rows || []).length) return null;
    const head = h("p", { class: "fs-lede" }, ok(c.kits_can_make)
      ? `${num(c.kits_can_make)} kits possible now · ${c.limited_by} runs out first`
      : "Count every part to see how many kits fit");
    const t = h("table", { class: "led" }, h("thead", null, h("tr", null, ["Part", "Per kit", "On hand", "Uses a day", "Lasts", "Order by", "Buy", "Kits worth", "Cost"].map((x, i) => h("th", { scope: "col", class: i && i !== 5 ? "n" : null }, x)))),
      h("tbody", null, c.rows.map((p) => h("tr", null, h("td", null, p.name), h("td", { class: "n" }, num1(p.pieces_per_kit)),
        h("td", { class: "n" }, p.on_hand === null ? "add count" : h("span", null, num(p.on_hand), String(p.on_hand_basis || "").startsWith("estimate") ? estTag(p.on_hand_basis) : null)),
        h("td", { class: "n" }, num1(p.rate_per_day)), h("td", { class: "n" }, ok(p.cover_days) ? `${num(p.cover_days)} days` : NA),
        h("td", null, p.order_by ? day(p.order_by) : NA), h("td", { class: "n" }, num(p.qty)), h("td", { class: "n" }, ok(p.kits_equivalent) ? num1(p.kits_equivalent) : NA),
        h("td", { class: "n" }, p.qty ? money(p.cash) : NA)))));
    return K.card({ id: "parts", title: "Parts and packaging", span: 12, sub: `kit cost ${money(c.kit_cost)} before ${window.UI.fmt.currency() === "INR" ? "GST" : "tax"}`,
      help: "From your bill of materials. Daily use = each product's forecast x pieces in its recipe. Kits worth = pieces to buy / pieces per kit.",
      body: h("div", null, head, h("div", { class: "fs-tw" }, t)) });
  }

  /* ------------------------------------------------------------ production plan */
  function planCard(d) {
    const pr = d.production || {};
    if (!(pr.rows || []).length) return null;
    const t = h("table", { class: "t wide fs-plan" },
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Item"), ...pr.weeks.map((w) => h("th", { scope: "col", class: "n" }, day(w))), h("th", { scope: "col", class: "n" }, "Total"))),
      h("tbody", null, pr.rows.map((r) => h("tr", null, h("td", null, h("div", { class: "fs-name" }, h("span", null, r.name), h("small", null, r.action === "make" ? "make" : "buy"))),
        ...r.weeks.map((w) => { const c = h("td", { class: ["n", w.make ? "fs-mk" : null, w.late ? "fs-late" : null] }, w.make ? num(w.make) : h("span", { class: "fs-muted" }, num(w.demand)));
          K.tip(c, w.make ? `Lands this week: ${num(w.make)}. Start by ${day(w.start_by)}${w.late ? " (passed: start now)" : ""}; sells ${num(w.demand)}, ${num(w.stock_end)} left.` : `Sells about ${num(w.demand)} this week; ${num(w.stock_end)} left at the end.`);
          return c; }),
        h("td", { class: "n" }, h("b", null, num(r.total_make)))))));
    return K.card({ id: "plan", title: "Make and buy plan", span: 12, sub: `${pr.weeks.length} weeks`,
      help: "Bold: batches that must land that week to stay above safety stock. Grey: forecast sales. Hover a week for its start-by date.",
      body: h("div", { class: "fs-scroll" }, t) });
  }

  /* ------------------------------------------------------------ places */
  function placesCard(d) {
    const L = d.locations;
    if (!L) return null;
    const sum = h("table", { class: "led" }, h("thead", null, h("tr", null, ["Place", "Items", "Units", "Value at cost", "Running low"].map((x, i) => h("th", { scope: "col", class: i ? "n" : null }, x)))),
      h("tbody", null, L.summary.map((r) => h("tr", null, h("td", null, r.location), h("td", { class: "n" }, num(r.items)), h("td", { class: "n" }, num(r.units)), h("td", { class: "n" }, money(r.value)), h("td", { class: "n" }, num(r.low))))));
    const moves = L.transfers.length ? h("ul", { class: "fs-moves" }, L.transfers.map((t) => h("li", null, tipped(h("b", null, `Move ${num(t.qty)} ${t.name}`), t.why || "Move"), ` from ${t.from} to ${t.to}. `, h("span", { class: "fs-muted" }, `After: ${num1(t.to_cover_after)} days at ${t.to}${ok(t.from_cover_after) ? `, ${num1(t.from_cover_after)} at ${t.from}` : ""}`))))
      : h("p", { class: "fs-muted" }, "No transfers needed");
    const low = L.rows.filter((r) => r.low);
    const detail = low.length ? h("div", { class: "fs-tw" }, h("table", { class: "led" }, h("thead", null, h("tr", null, ["Item", "Place", "On hand", "Lasts"].map((x, i) => h("th", { scope: "col", class: i > 1 ? "n" : null }, x)))),
      h("tbody", null, low.map((r) => h("tr", null, h("td", null, r.name), h("td", null, r.location), h("td", { class: "n" }, num(r.on_hand)), h("td", { class: "n" }, `${num1(r.cover_days)} days`)))))) : null;
    return K.card({ id: "places", title: "Warehouses", span: 12, sub: `${L.names.length} places`, help: L.shares_note,
      body: h("div", { class: "fs-stack" }, h("div", { class: "fs-tw" }, sum), h("h4", { class: "fs-h4" }, "Transfers"), moves, detail ? h("h4", { class: "fs-h4" }, "Running low by place") : null, detail) });
  }

  /* ------------------------------------------------------------ cash */
  function cashCard(d) {
    const c = d.cash || {};
    const stats = K.stats([
      { label: "Cash on hand", value: ok(c.balance) ? money(c.balance) : NA, help: c.source || c.why },
      { label: "Needed now and soon", value: money(c.needed) },
      ok(c.gap) ? { label: c.short ? "Short by" : "Left after", value: c.short ? money(c.gap) : money((c.balance || 0) - (c.needed || 0)), tone: c.short ? "neg" : null } : null,
    ]);
    const pri = c.priority || [];
    const t = pri.length ? h("div", { class: "fs-tw" }, h("table", { class: "led" }, h("thead", null, h("tr", null, ["#", "Item", "Cash", "Running total", "Fits"].map((x, i) => h("th", { scope: "col", class: [2, 3].includes(i) ? "n" : null }, x)))),
      h("tbody", null, pri.map((r, i) => h("tr", { class: r.fits === false ? "fs-out" : null }, h("td", null, String(i + 1)),
        h("td", null, h("div", { class: "fs-name" }, h("span", null, r.name), h("small", null, r.sells_out_before_new_stock ? "sells out before new stock could land" : `lasts ${num(r.cover_days)} days`))),
        h("td", { class: "n" }, money(r.cash)), h("td", { class: "n" }, money(r.running_total)), h("td", null, r.fits === null ? NA : r.fits ? "Yes" : "Not yet")))))) : h("p", { class: "fs-muted" }, "Nothing to pay for now or soon.");
    return K.card({ id: "cash", title: "Cash check", span: 6, help: c.rule, body: h("div", { class: "fs-stack" }, c.say ? h("p", { class: "fs-lede" }, brief(c.say)) : null, stats, t) });
  }

  /* ------------------------------------------------------------ slow stock */
  function slowCard(d) {
    const x = d.dead_stock || {};
    const rows = x.items || [];
    return K.card({ id: "slow", title: "Slow stock", span: 6, sub: rows.length ? `${money(x.value)} at cost` : "none", help: x.rule,
      body: rows.length ? h("div", { class: "fs-tw" }, h("table", { class: "led" }, h("thead", null, h("tr", null, ["Item", "On hand", "Last sale", "Value"].map((c, i) => h("th", { scope: "col", class: i && i !== 2 ? "n" : null }, c)))),
        h("tbody", null, rows.map((r) => h("tr", null, h("td", null, h("div", { class: "fs-name" }, h("span", null, r.name), h("small", null, r.status_label))), h("td", { class: "n" }, num(r.on_hand)),
          h("td", null, r.last_sold ? day(r.last_sold) : "never"), h("td", { class: "n" }, money(r.value))))))) : K.emptyState(null, { art: "calm", title: "No slow stock" }) });
  }

  /* ------------------------------------------------------------ marked orders and events */
  function ordersCard(d, ctx) {
    const o = d.orders || [];
    if (!o.length) return null;
    const setStatus = async (r, status) => { try { await ctx.api("/api/desk/reorder/order_status", { method: "POST", body: { id: r.id, status } }); toast(`${r.name}: ${status}.`, "ok"); refresh(ctx); } catch (e) { toast(e.message, "err"); } };
    const act = (r, status, label) => { const b = h("button", { type: "button", class: "btn text sm", "data-role": "editor" }, label);
      b.addEventListener("click", async () => { b.disabled = true; try { await ctx.api("/api/desk/reorder/order_status", { method: "POST", body: { id: r.id, status } }); toast(`${r.name}: ${status}.`, "ok"); refresh(ctx); } catch (e) { toast(e.message, "err"); b.disabled = false; } });
      return b; };
    return K.card({ id: "orders", title: "On the way (marked here)", span: 6, sub: `${o.length}`, help: "Orders and runs you marked. They count as incoming until received or cancelled.",
      body: h("ul", { class: "fs-ord" }, o.map((r) => h("li", null, h("div", null, h("b", null, `${num(r.qty)} ${r.name}`), h("small", null, ` due ${day(r.expected_date)}${r.counted ? "" : " · not counted"}`)),
        r.counted || !r.why ? null : h("small", { class: "fs-muted" }, brief(r.why)), h("div", { class: "fs-oa" }, act(r, "received", "Received"),
          K.rowMenu([{ label: "Cancel this order", danger: true, onClick: () => setStatus(r, "cancelled") }], `More for ${r.name}`))))) });
  }

  function eventsCard(d, openSettings) {
    const ev = d.events || [];
    if (!ev.length) return null;
    return K.card({ id: "events", title: "Sales and launches ahead", span: 6, help: "On event days the forecast is multiplied by its multiplier. Events without one are not planned for.",
      tools: [h("button", { type: "button", class: "btn text sm", "data-role": "owner", onclick: openSettings }, "Set multipliers")],
      body: h("ul", { class: "fs-ord" }, ev.map((e) => h("li", null, h("div", null, h("b", null, e.name), h("small", null, ` ${day(e.start)} to ${day(e.end)}`)),
        h("small", { class: "fs-muted" }, ok(e.multiplier) ? `Planned at ${e.multiplier}x the usual sales (${e.source})` : brief(e.say))))) });
  }

  /* ------------------------------------------------------------ settings drawer */
  function openSettings(d, ctx) {
    const s = d.settings || {};
    const names = (d.items || []).map((p) => [p.key, p.name]);
    window.UI.drawer({ title: "Stock settings", sub: "Saved for this brand", width: "min(640px, 100vw)", body: (b) => {
      const field = (label, input, hint) => h("label", { class: "fs-f" }, h("span", null, label, hint ? K.help(hint) : null), input);
      const sfield = (label, box, hint) => h("div", { class: "fs-f" }, h("span", null, label, hint ? K.help(hint) : null), box);
      const numIn = (v, attrs = {}) => h("input", { type: "number", class: "fs-in", value: ok(v) ? String(v) : "", ...attrs });
      const sl = h("select", { class: "fs-in" }, [0.9, 0.95, 0.98, 0.99].map((x) => h("option", { value: String(x), selected: Math.abs((s.service_level || 0.95) - x) < 1e-6 || null }, `${Math.round(x * 100)}%`)));
      // a short bounded range (a window in days, weeks, a percent) is a slider that shows its value; returns the range input
      const sliders = {};
      const slide = (k, v, min, max, unit, fallback) => {
        const box = h("div", { class: "fs-sl" });
        const r = window.UI.charts.slider(box, { min, max, step: 1, value: ok(v) ? Math.max(min, Math.min(max, Math.round(+v))) : fallback, label: "", fmt: (x) => `${x}${unit}` });
        sliders[k] = box;
        return r.input;
      };
      const f = { target_cover_days: numIn(s.target_cover_days, { min: 1, max: 365 }), safety_days: numIn(s.safety_days, { min: 0, max: 180 }),
        max_trend_per_month: slide("max_trend_per_month", ok(s.max_trend_per_month) ? Math.round(+s.max_trend_per_month * 100) : null, 0, 100, "%", 30), default_lead_time_days: numIn(s.default_lead_time_days, { min: 1, max: 365, placeholder: "not set" }),
        default_moq: numIn(s.default_moq, { min: 0 }), default_case_pack: numIn(s.default_case_pack, { min: 1 }), now_days: slide("now_days", s.now_days, 0, 30, " days", 3),
        soon_days: slide("soon_days", s.soon_days, 1, 90, " days", 14), dead_days: numIn(s.dead_days, { min: 7, max: 365 }), plan_weeks: slide("plan_weeks", s.plan_weeks, 4, 26, " weeks", 12) };
      b.append(h("section", { class: "dr-sec" }, h("h3", null, "Planning"), h("div", { class: "fs-fg" },
        field("Service level", sl, "Chance of not running out while an order is on its way. Higher keeps more safety stock."),
        field("Target cover (days)", f.target_cover_days, "Days of sales each order should cover after it lands, for example 45 or 60."),
        field("Default lead time (days)", f.default_lead_time_days, "Days from order (or start of making) to stock on the shelf."),
        field("Safety days for new items", f.safety_days, "Used when there is too little history to measure how much sales swing.")),
        K.disclose({ summary: "More planning settings", body: h("div", { class: "fs-fg" },
          sfield("Order now window", sliders.now_days), sfield("Order soon window", sliders.soon_days),
          sfield("Trend cap (a month)", sliders.max_trend_per_month, "The most the trend may add or take each month."),
          sfield("Weeks in the make plan", sliders.plan_weeks),
          field("Default minimum order", f.default_moq), field("Default case pack or batch", f.default_case_pack),
          field("Slow after (days with no sale)", f.dead_days)) })));
      // rows editors
      const rowsBox = (title, hint, cols, init, make) => {
        const list = h("div", { class: "fs-rows" });
        const add = (r = {}) => { const inputs = cols.map(([k, ph, type, opts]) => {
            if (type === "select") return h("select", { class: "fs-in", "data-k": k, "aria-label": ph }, h("option", { value: "" }, ph), (opts || []).map(([v, t]) => h("option", { value: v, selected: r[k] === v || null }, t)));
            return h("input", { class: "fs-in", "data-k": k, type: type || "text", placeholder: ph, "aria-label": ph, value: r[k] === undefined || r[k] === null ? "" : String(r[k]) }); });
          const rm = h("button", { type: "button", class: "btn text sm", "aria-label": "Remove row" }, "Remove");
          const line = h("div", { class: "fs-rw" }, ...inputs, rm);
          rm.addEventListener("click", () => line.remove());
          list.append(line); };
        init.forEach(add);
        const more = h("button", { type: "button", class: "btn line sm" }, "Add a row");
        more.addEventListener("click", () => add());
        b.append(h("section", { class: "dr-sec" }, h("h3", null, title, hint ? K.help(hint) : null), list, more));
        return () => [...list.children].map((line) => Object.fromEntries([...line.querySelectorAll("[data-k]")].map((i) => [i.dataset.k, i.value.trim()]))).filter((r) => Object.values(r).some((v) => v !== "")).map(make);
      };
      const nz = (v) => (v === "" ? null : +v);
      const getSup = rowsBox("Suppliers", "Lead time, minimum order and case pack or batch per supplier.",
        [["name", "Supplier"], ["lead_time_days", "Lead days", "number"], ["moq", "Min order", "number"], ["case_pack", "Case pack", "number"]],
        Object.entries(s.suppliers || {}).map(([n, v]) => ({ name: n, ...v })), (r) => r);
      const getItems = rowsBox("Per item", "Overrides for one product or part.",
        [["item", "Item", "select", names], ["supplier", "Supplier"], ["lead_time_days", "Lead days", "number"], ["moq", "Min order", "number"], ["case_pack", "Case pack", "number"], ["unit_cost", "Unit cost", "number"]],
        Object.entries(s.items || {}).map(([k, v]) => ({ item: k, ...v })), (r) => r);
      const getBumps = rowsBox("Sales, launches and festivals", "How many times the usual sales you expect on those days (2 = twice as much).",
        [["name", "Name"], ["start", "Start", "date"], ["end", "End", "date"], ["multiplier", "Multiplier", "number"]], s.bumps || [], (r) => r);
      const getShares = d.locations ? rowsBox("Share of sales by place", "Leave empty to split sales equally between places.",
        [["place", "Place", "select", d.locations.names.map((n) => [n, n])], ["share", "Share (0.6 = 60%)", "number"]],
        Object.entries(s.location_shares || {}).map(([k, v]) => ({ place: k, share: v })), (r) => r) : null;
      const save = h("button", { type: "button", class: "btn primary", "data-role": "owner" }, "Save settings");
      save.addEventListener("click", async () => {
        save.disabled = true;
        const body = { service_level: +sl.value };
        for (const [k, el] of Object.entries(f)) body[k] = el.value === "" ? (k === "default_lead_time_days" ? null : undefined) : +el.value;
        if (body.max_trend_per_month !== undefined) body.max_trend_per_month = body.max_trend_per_month / 100;
        Object.keys(body).forEach((k) => body[k] === undefined && delete body[k]);
        const rules = (r) => Object.fromEntries(Object.entries(r).filter(([k, v]) => v !== "" && k !== "name" && k !== "item").map(([k, v]) => [k, k === "supplier" ? v : nz(v)]));
        body.suppliers = Object.fromEntries(getSup().filter((r) => r.name).map((r) => [r.name, rules(r)]));
        body.items = Object.fromEntries(getItems().filter((r) => r.item).map((r) => [r.item, rules(r)]));
        body.bumps = getBumps().map((r) => ({ name: r.name, start: r.start, end: r.end, multiplier: nz(r.multiplier) }));
        if (getShares) body.location_shares = Object.fromEntries(getShares().filter((r) => r.place).map((r) => [r.place, nz(r.share)]));
        try { await ctx.api("/api/desk/reorder/settings", { method: "POST", body }); toast("Stock settings saved.", "ok"); refresh(ctx); }
        catch (e) { toast(e.message, "err"); save.disabled = false; }
      });
      b.append(h("div", { class: "fs-save" }, save));
    } });
  }

  /* ------------------------------------------------------------ the screen */
  let mounted = null;
  function refresh(ctx) { if (mounted) load(ctx, true).then((d) => draw(mounted, d, ctx)); }

  function draw(el, d, ctx) {
    mounted = el;
    el.replaceChildren();
    el.classList.add("fs-scr");
    if (d.enabled === false) {
      const n = K.emptyState(el, { art: "box", title: "Stock & reorder is off" });
      const t = n.querySelector("h3");
      if (t && d.why) t.append(" ", K.help(d.why));
      return;
    }
    if (!d.configured) { emptyView(el, d, ctx); return; }
    const settings = () => openSettings(d, ctx);
    el.append(header(d, ctx, settings));
    K.layout(el, "founder-stock", [needsCard(d), orderCard(d, ctx), partsCard(d), planCard(d), placesCard(d), cashCard(d), slowCard(d),
      ordersCard(d, ctx), eventsCard(d, settings)].filter(Boolean));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "founder-stock", label: "Stock & reorder", icon: ICON, render, about: ABOUT,
    keywords: "stock reorder purchase order warehouse inventory forecast production make buy parts bom moq lead time",
    when: (s) => !!(s && s.brand && s.brand.founder_mode) });
})();
