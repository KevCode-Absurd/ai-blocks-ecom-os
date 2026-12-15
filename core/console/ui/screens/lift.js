/* Lift: how many store sales Meta's ads really cause (incremental ROAS), not how many Meta takes credit for.
   Built with the kit (kit.js): the takeaway (best estimate against Meta's claim and break-even), key numbers, then cards
   the person can move or hide:
     methods   each estimate as a range bar (90% range, dot = estimate) against Meta's claim and the break-even line
     true      true ROAS = Meta ROAS x the incrementality factor (1.0 = off until the owner confirms one), as bullets
     organic   the regression baseline as a donut: orders that would come with Meta at zero
     dips      the natural experiments as a scatter (spend not spent against store orders lost); the table in a drawer
     design    the test designer (proposals only): the smallest effect each test can see by length (power / MDE chart)
     tests     running and finished tests with their read-outs;  record  the form that writes a test down
   Explanations live behind "?" popovers, hovers and drawers. Reads GET /api/lift. Writes POST /api/lift/test and
   /api/lift/factor; POST /api/lift/design re-sizes the tests and saves nothing. Nothing here writes to Meta. */
(() => {
  "use strict";
  const { h, fmt } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h16"/><path d="M7 16V9"/><path d="M12 16V5"/><path d="M17 16v-4"/><path d="M5 9h4M10 5h4M15 12h4"/></svg>';
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const S = (tag, attrs, ...kids) => h("svg:" + tag, attrs, ...kids);
  const x2 = (v) => fmt.roas(v, { exact: true });
  const range = (o) => (ok(o.low) && ok(o.high) ? `${x2(o.low)} to ${x2(o.high)}` : "no range yet");
  const pct0 = (v) => (ok(v) ? Math.round(+v * 100) + "%" : "—");
  const CONF = { high: "High confidence", medium: "Medium confidence", low: "Low confidence", none: "No estimate" };
  const CONF_KIND = { high: "good", medium: "neutral", low: "attention", none: "line" };
  const KIND = { geo_holdout: "Geo holdout", conversion_lift: "Meta Conversion Lift", time_split: "On/off time split" };
  const STATE = { planned: "Planned", running: "Running", finished: "Finished", cancelled: "Cancelled" };
  const STATE_KIND = { planned: "line", running: "attention", finished: "good", cancelled: "neutral" };
  const st = { plan: "geo", tab: "estimate" };   // the test the designer shows and the open tab; kept while moving between screens
  const TABS = [{ value: "estimate", label: "Estimate" }, { value: "evidence", label: "Evidence" }, { value: "test", label: "Test" }];
  const TAB_OF = { methods: "estimate", true: "estimate", organic: "estimate", daily: "evidence", dips: "evidence", design: "test", tests: "test", record: "test" };
  const whyText = (w) => (w ? { title: w.label, body: [w.what, w.why].filter(Boolean).join(" ") } : null);
  const sec = (title, ...kids) => h("section", { class: "dr-sec" }, title ? h("h3", null, title) : null, ...kids);
  const para = (t) => (t ? h("p", null, t) : null);
  const tipped = (el, text) => { if (el && text) { K.tip(el, text); el.tabIndex = 0; } return el; };

  function render(el, ctx) {
    el.classList.add("lf");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/lift").then((d) => draw(el, d, ctx),
      (e) => K.emptyState(el, { art: "chart", title: "Could not read the lift numbers", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } }));
  }

  /* ------------------------------------------------------------ the metric header */
  function takeaway(d, act) {
    const e = d.estimate || {}, rv = d.roas_view || {}, be = rv.breakeven_roas, rg = d.regression || {}, sd = d.spend_daily || [];
    if (!ok(e.iroas)) {
      return K.takeaway({ verdict: "neutral", status: "No estimate yet",
        say: "There is not enough history yet to tell what the ads add.",
        numbers: [{ id: "lf-meta", label: "Meta claims", value: x2(rv.meta_roas_30d), sub: "30 days" }],
        action: { label: "Plan a test", onClick: act.plan } });
    }
    const vsBe = ok(be) && +be ? e.iroas / be - 1 : null;
    const vsMeta = ok(rv.meta_roas_30d) && +rv.meta_roas_30d ? e.iroas / rv.meta_roas_30d - 1 : null;
    const verdict = !ok(be) ? "neutral" : ok(e.high) && e.high < be ? "bad" : ok(e.low) && e.low >= be ? "good" : "attention";
    const status = verdict === "bad" ? "Under break-even" : verdict === "good" ? "Pays back" : verdict === "attention" ? "Too close to call" : "Estimate";
    const notes = [];
    if (e.confidence && e.confidence !== "high") notes.push(CONF[e.confidence] || e.confidence);
    if (e.method !== "test") notes.push("From history, not a test");
    if (e.agree === false) notes.push("Methods disagree");
    const low = e.confidence === "low" || e.confidence === "none" || e.method !== "test";
    const last = sd.slice(-30);
    return K.takeaway({
      verdict, status, notes,
      say: `Best estimate ${x2(e.iroas)} in sales per ₹1 (likely ${range(e)}), against ${x2(rv.meta_roas_30d)} Meta claims${ok(be) ? ` and break-even ${x2(be)}` : ""}.`,
      numbers: [
        { id: "lf-iroas", label: "Incremental ROAS", value: x2(e.iroas), sub: `90% ${range(e)}`,
          help: { title: "Incremental ROAS", body: `Store sales the ads caused, per ₹1 of spend. From ${e.label || "history"}. ${e.label_note || ""}` } },
        { id: "lf-meta", label: "Meta claims", value: x2(rv.meta_roas_30d), delta: vsMeta, good: "none", deltaTitle: "the best estimate against Meta's claim", sub: "30 days",
          help: "Purchase value Meta credits to its ads ÷ spend, counting buyers who would have bought anyway. The arrow: the best estimate against it." },
        vsBe !== null ? { id: "lf-be", label: K.term("be"), value: x2(be), delta: vsBe, deltaTitle: "the best estimate against break-even", sub: "estimate vs b/e",
          help: "The ROAS where ad spend pays for itself in gross profit. The arrow: the best estimate against it." } : null,
        ok(rg.baseline_share) ? { id: "lf-org", label: "Would come anyway", value: pct0(rg.baseline_share), sub: `${pct0(rg.baseline_share_low)}–${pct0(rg.baseline_share_high)} of orders`,
          help: "Share of store orders the regression expects with Meta at zero (the organic baseline)." } : null,
        last.length > 1 ? { id: "lf-spend", label: "Meta spend a day", num: last[last.length - 1].spend, fmt: (v) => fmt.inr(v), sub: "30 days",
          spark: last.map((x) => x.spend), labels: last.map((x) => x.date), sparkFmt: (v) => fmt.inr(v), help: "Daily Meta spend. The dips in it are the natural experiments." } : null,
      ].filter(Boolean),
      action: low ? { label: "Plan a test", onClick: act.plan } : ok(d.suggested_factor) && !(d.factor || {}).confirmed ? { label: `Use factor ${(+d.suggested_factor).toFixed(2)}`, onClick: act.factor } : null,
      more: { title: "How lift is worked out", body: (b) => b.append(
        sec("The question", para("Meta counts every buyer who saw or clicked an ad. Some would have bought anyway. Incremental ROAS counts only the sales the ads caused.")),
        ...["natural", "regression", "geo", "lift", "time_split"].map((k) => d.why && d.why[k] ? sec(d.why[k].label, para(d.why[k].what), para(d.why[k].why)) : null),
        sec("True ROAS", para((d.roas_view || {}).rule)),
        sec("Data", para(`Store orders and Meta spend from ${fmt.date(d.from, { year: true })} to ${fmt.date(d.as_of, { year: true })}.`))) },
    });
  }

  /* ------------------------------------------------------------ daily spend and store orders (where the dips are) */
  function dailyCard(d) {
    const sd = d.spend_daily || [], box = h("div");
    let what = "spend";
    const draw = () => K.charts.trend(box, sd.map((x) => ({ x: x.date, y: what === "spend" ? x.spend : x.orders })),
      { yFmt: what === "spend" ? (v) => fmt.inr(v) : (v) => fmt.num(v), name: what === "spend" ? "Meta spend" : "Store orders", height: 220,
        label: what === "spend" ? "Meta spend by day with a 7-day average" : "Store orders by day with a 7-day average" });
    const seg = K.seg([{ value: "spend", label: "Spend" }, { value: "orders", label: "Orders" }], what, (v) => { what = v; draw(); }, { small: true, label: "Series" });
    const card = K.card({ id: "daily", title: "Spend and orders by day", span: 6, body: box, tools: [seg.el], sub: `${sd.length} days`,
      help: "Daily spend or orders with a 7-day average. A sharp spend dip is a natural experiment: if orders hold, the ads added less." });
    if (sd.length < 2) K.emptyState(box, { art: "chart", title: "Not enough days yet" }); else draw();
    return card;
  }

  /* ------------------------------------------------------------ methods: range bars against break-even */
  function methodRows(d) {
    const rows = [], rv = d.roas_view || {}, ne = d.natural || {}, rg = d.regression || {}, w = d.why || {};
    if (ok(rv.meta_roas_30d)) rows.push({ name: "Meta's claim", sub: "last 30 days", v: rv.meta_roas_30d, meta: true,
      why: { title: "Meta's own ROAS", body: "What Meta credits itself with: purchase value Meta attributes ÷ spend. Not a test." } });
    if (ok(ne.iroas)) rows.push({ name: "Natural experiments", sub: `${ne.n} spend dips`, v: ne.iroas, lo: ne.low, hi: ne.high, conf: ne.confidence, why: whyText(w.natural) });
    if (ok(rg.iroas)) rows.push({ name: "Regression", sub: `${fmt.num(rg.n)} days`, v: rg.iroas, lo: rg.low, hi: rg.high, conf: rg.confidence, why: whyText(w.regression) });
    for (const t of d.tests || []) {
      const r = t.readout || {};
      if (t.state === "finished" && ok(r.iroas)) rows.push({ name: KIND[t.kind] || t.kind, sub: `${fmt.date(t.start)} to ${fmt.date(t.end)}`, v: r.iroas, lo: r.low, hi: r.high,
        conf: r.confidence, test: true, why: { title: "A test you ran", body: "A planned test, read out. The safest base for the factor." } });
    }
    return rows;
  }
  function methodsCard(d) {
    const rows = methodRows(d), rv = d.roas_view || {}, be = rv.breakeven_roas;
    const box = h("div", { class: "lf-chart", role: "img", "aria-label": "Incremental ROAS by method, each with its 90% range, against Meta's claim and break-even" });
    const tableBtn = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
    let tv = null;
    tableBtn.addEventListener("click", () => {
      const on = tableBtn.getAttribute("aria-pressed") !== "true";
      tableBtn.setAttribute("aria-pressed", String(on));
      box.hidden = on;
      if (on) {
        tv = h("div", { class: "tview" }, h("table", { class: "t" },
          h("thead", null, h("tr", null, ["Method", "ROAS", "Low", "High", "Vs break-even", "Confidence"].map((c, i) => h("th", { scope: "col", class: i && i < 5 ? "n" : null }, c)))),
          h("tbody", null, rows.map((r) => h("tr", null, h("td", null, r.name), h("td", { class: "n" }, x2(r.v)),
            h("td", { class: "n" }, ok(r.lo) ? x2(r.lo) : "—"), h("td", { class: "n" }, ok(r.hi) ? x2(r.hi) : "—"),
            h("td", { class: "n" }, ok(be) ? fmt.delta(r.v / be - 1) : "—"),
            h("td", null, r.meta ? "Meta's claim" : CONF[r.conf] || "—"))))));
        box.after(tv);
      } else if (tv) { tv.remove(); tv = null; }
    });
    const tipRows = (r) => window.UI.tip.rows(r.name, [
      { value: x2(r.v), color: "var(--text)", name: r.meta ? "Meta's claim" : "incremental ROAS" },
      ok(r.lo) ? { value: range(r), color: "transparent", name: "90% range" } : null,
      ok(be) ? { value: `${r.v >= be ? "▲" : "▼"} ${fmt.delta(r.v / be - 1)}`, color: "transparent", name: "vs break-even" } : null,
      r.conf ? { value: CONF[r.conf], color: "transparent", name: "" } : null].filter(Boolean));
    function paint() {
      box.replaceChildren();
      if (!rows.length) { K.emptyState(box, { art: "chart", title: "Not enough data yet" }); return; }
      const W = Math.max(290, box.clientWidth || 800), narrow = W < 600;
      const rh = narrow ? 58 : 50, mt = 26, mb = 26, ml = narrow ? 8 : 200, mr = narrow ? 10 : 70;
      const H = mt + mb + rows.length * rh;
      const vals = rows.flatMap((r) => [r.v, r.lo, r.hi]).concat([be, 0]).filter(ok).map(Number);
      const tk = window.UI.charts.ticks(Math.min(0, ...vals), Math.max(...vals) * 1.08, narrow ? 4 : 6);
      const lo = tk[0], hi = tk[tk.length - 1];
      const X = (v) => ml + ((v - lo) / (hi - lo)) * (W - ml - mr);
      const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H });
      if (ok(be)) {   // the side of the line where ads pay for themselves
        svg.append(S("rect", { class: "lf-zone", x: X(be), y: mt - 6, width: Math.max(0, W - mr - X(be)), height: H - mt - mb + 6 }));
        svg.append(S("text", { class: "lf-zl", x: Math.min(W - mr - 4, X(be) + 8), y: H - mb - 6, "text-anchor": X(be) + 90 > W - mr ? "end" : "start" }, "pays back"));
      }
      for (const v of tk) {
        svg.append(S("line", { class: "gridline", x1: X(v), x2: X(v), y1: mt - 6, y2: H - mb }));
        svg.append(S("text", { class: "lf-tk", x: X(v), y: H - 8, "text-anchor": "middle" }, x2(v).replace(".00", "")));
      }
      if (ok(be)) {
        svg.append(S("line", { class: "lf-be", x1: X(be), x2: X(be), y1: mt - 12, y2: H - mb }));
        svg.append(S("text", { class: "lf-bel", x: X(be), y: mt - 16, "text-anchor": X(be) > W - 80 ? "end" : "middle" }, `Break-even ${x2(be)}`));
      }
      rows.forEach((r, i) => {
        const y = mt + i * rh + (narrow ? 32 : rh / 2);
        const g = S("g", { class: r.meta ? "lf-row meta" : "lf-row", tabindex: "0", role: "listitem",
          "aria-label": `${r.name}: ${x2(r.v)}${ok(r.lo) ? `, likely ${range(r)}` : ""}${ok(be) ? `, ${fmt.delta(r.v / be - 1)} against break-even` : ""}` });
        if (narrow) {
          g.append(S("text", { class: "lf-lab", x: ml, y: y - 16 }, r.name, S("tspan", { class: "lf-sub", dx: 8 }, r.sub || "")));
        } else {
          g.append(S("text", { class: "lf-lab", x: ml - 14, y: y - 2, "text-anchor": "end" }, r.name));
          g.append(S("text", { class: "lf-sub", x: ml - 14, y: y + 13, "text-anchor": "end" }, r.sub || ""));
        }
        if (ok(r.lo) && ok(r.hi)) g.append(S("rect", { class: "lf-rng", x: X(r.lo), y: y - 6, width: Math.max(4, X(r.hi) - X(r.lo)), height: 12, rx: 6 }));
        g.append(r.meta ? S("rect", { class: "lf-meta", x: X(r.v) - 6, y: y - 6, width: 12, height: 12, rx: 2, transform: `rotate(45 ${X(r.v)} ${y})` })
          : S("circle", { class: r.test ? "lf-dot test" : "lf-dot", cx: X(r.v), cy: y, r: 7 }));
        const right = (ok(r.hi) ? X(r.hi) : X(r.v)) + 10;
        const endAnchor = right + 48 > W;
        g.append(S("text", { class: "lf-val", x: endAnchor ? (ok(r.lo) ? X(r.lo) : X(r.v)) - 10 : right, y: y + 4, "text-anchor": endAnchor ? "end" : "start" }, x2(r.v)));
        const show = (e) => window.UI.tip.show(tipRows(r), e.clientX, e.clientY);
        g.addEventListener("pointermove", show);
        g.addEventListener("pointerleave", () => window.UI.tip.hide());
        g.addEventListener("focus", () => { const b = g.getBoundingClientRect(); show({ clientX: b.left + b.width / 2, clientY: b.top }); });
        g.addEventListener("blur", () => window.UI.tip.hide());
        svg.append(g);
      });
      box.append(svg);
    }
    const legend = h("ul", { class: "legend lf-leg", "aria-label": "Legend" },
      h("li", null, h("i", { class: "lf-k dot" }), "Estimate"),
      h("li", null, h("i", { class: "lf-k rng" }), "Likely range (90%)"),
      h("li", null, h("i", { class: "lf-k dia" }), "Meta's claim"),
      h("li", null, h("i", { class: "lf-k be" }), "Break-even"),
      h("li", null, h("i", { class: "lf-k zone" }), "Pays back"));
    const why = h("ul", { class: "lf-why" }, rows.filter((r) => r.why).map((r) => h("li", null, K.label(r.name, r.why))));
    const card = K.card({ id: "methods", title: "Incremental ROAS by method", span: 12, hero: true, sub: "90% ranges", cls: "lf-lead",
      help: { title: "Incremental ROAS by method", body: "Each row estimates the sales the ads cause per ₹1. Dot: estimate. Bar: likely range. Right of the dashed line, ads pay back." },
      tools: [tableBtn], body: (b) => b.append(h("div", { class: "lf-top" }, legend, why), box) });
    requestAnimationFrame(paint);
    if ("ResizeObserver" in window) { let w = 0; new ResizeObserver((en) => { const nw = Math.round(en[0].contentRect.width); if (Math.abs(nw - w) > 2) { w = nw; paint(); } }).observe(box); }
    return card;
  }

  /* ------------------------------------------------------------ true ROAS */
  function confirmFactor(d, ctx, reload) {
    const sug = d.suggested_factor;
    if (!ok(sug)) return;
    const why = h("textarea", { class: "field lf-whyf", rows: 3, maxlength: 300, placeholder: "Which test or estimate is this from, and why you trust it" });
    window.UI.modal({
      title: `Use incrementality factor ${(+sug).toFixed(2)}?`,
      body(el) {
        el.append(h("p", null, `True ROAS = Meta ROAS × ${(+sug).toFixed(2)} on every screen.`,
          K.help({ title: "Where it comes from", body: `${d.estimate.label} (${CONF[d.estimate.confidence] || ""}). Screens that read the factor change.` })),
        d.estimate.method !== "test" ? h("p", { class: "lf-warn" }, "From history, not a test.", K.help("A test read-out is a safer base for the factor.")) : null,
        h("label", { class: "lf-fl" }, h("span", null, "Why"), why));
      },
      actions: [{ label: "Cancel" }, { label: "Use this factor", kind: "primary", onClick: async () => {
        const r = await ctx.api("/api/lift/factor", { method: "POST", body: { value: sug, why: why.value.trim(), source: d.estimate.label } });
        window.UI.toast(`Factor ${r.factor.value} saved.`, "ok");
        reload();
      } }],
    });
  }
  function trueCard(d, ctx, reload) {
    const rv = d.roas_view || {}, f = d.factor || {}, sug = d.suggested_factor, be = rv.breakeven_roas;
    // the factor is on or off, so it is a switch (PRD 26). Turning it on still asks first (the modal), so the switch
    // stays off until that is saved; a newer suggestion while it is on gets one small "Use" button.
    const swBox = h("span", { class: "lf-sw" });
    const sw = window.UI.charts.toggle(swBox, { on: !!f.confirmed, label: f.confirmed || ok(sug) ? "Use the factor on every screen" : "No factor to use yet",
      onChange: async (on) => {
        if (on) { sw.set(false); confirmFactor(d, ctx, reload); return; }
        try {
          await ctx.api("/api/lift/factor", { method: "POST", body: { off: true, why: "turned off in the console" } });
          window.UI.toast("Factor off: true ROAS is Meta ROAS again.", "ok");
          reload();
        } catch (e) { sw.set(true); window.UI.toast(e.message, "err"); }
      } });
    if (!f.confirmed && !ok(sug)) sw.input.disabled = true;
    sw.input.setAttribute("aria-label", "Incrementality factor");
    const newer = f.confirmed && ok(sug) && Math.abs(+sug - +f.value) >= 0.005;
    const confirm = newer ? h("button", { type: "button", class: "btn line sm" }, `Use ${(+sug).toFixed(2)} instead`) : null;
    if (confirm) confirm.addEventListener("click", () => confirmFactor(d, ctx, reload));
    const max = Math.max(...[rv.meta_roas_30d, rv.true_roas_30d, rv.if_suggested, be, rv.target_roas].filter(ok).map(Number), 1) * 1.12;
    const b1 = h("div"), b2 = h("div"), b3 = h("div");
    const opt = { breakeven: be, target: ok(rv.target_roas) && rv.target_roas !== be ? rv.target_roas : null, max, fmt: x2 };
    K.charts.bullet(b1, { ...opt, value: rv.meta_roas_30d, label: "Meta claims", scale: false });
    const showIf = ok(rv.if_suggested) && !f.confirmed;
    K.charts.bullet(b2, { ...opt, value: rv.true_roas_30d, label: f.confirmed ? "True ROAS now" : "True ROAS now (factor off)", scale: !showIf });
    if (showIf) K.charts.bullet(b3, { ...opt, value: rv.if_suggested, label: "If the estimate is right" });
    return K.card({ id: "true", title: "True ROAS", span: 6, cls: "lf-true",
      help: { title: "How true ROAS is made", body: `true ROAS = Meta ROAS ${x2(rv.meta_roas_30d)} × factor ${(+rv.factor).toFixed(2)} = ${x2(rv.true_roas_30d)}. ${rv.rule || ""}` },
      tools: [tipped(K.chip(f.confirmed ? `Factor ${f.value} on` : "Factor off (1.0)", f.confirmed ? "good" : "line"), f.confirmed
        ? `Confirmed by ${f.set_by || "the owner"} on ${String(f.set_at || "").slice(0, 10)}. Source: ${f.source || "—"}.`
        : "No other screen changes until you confirm a factor.")],
      body: (b) => b.append(h("div", { class: "lf-bul" }, b1, b2, b3),
        h("div", { class: "lf-act" }, swBox, confirm)) });
  }

  /* ------------------------------------------------------------ the organic baseline (regression) */
  function organicCard(d) {
    const r = d.regression || {};
    if (!ok(r.iroas)) {
      const c = K.card({ id: "organic", title: "Would come anyway", span: 6, help: whyText((d.why || {}).regression) });
      K.emptyState(c.querySelector(".k-body"), { art: "chart", title: "Not enough days yet" });
      return c;
    }
    const donut = h("div");
    const organic = Math.max(0, (r.orders || 0) - (r.incremental_orders || 0));
    K.charts.donut(donut, [{ name: "Would come anyway", value: organic }, { name: "Caused by Meta", value: r.incremental_orders || 0 }],
      { center: pct0(r.baseline_share), sub: "organic", fmt: (v) => fmt.num(v) + " orders", size: 150,
        label: `${pct0(r.baseline_share)} of ${fmt.num(r.orders)} orders would come with Meta at zero` });
    const wr = whyText((d.why || {}).regression) || { title: "Regression", body: "" };
    return K.card({ id: "organic", title: "Orders that come without Meta", span: 6, cls: "lf-org", sub: "Upper bound for the ads",
      help: { title: wr.title, body: `${wr.body} An upper bound: budgets rise when sales are already good, so the ads may get extra credit.` },
      tools: [K.chip(CONF[r.confidence] || "—", CONF_KIND[r.confidence] || "line")],
      body: (b) => b.append(donut,
        K.stats([
          { label: "Range", value: `${pct0(r.baseline_share_low)}–${pct0(r.baseline_share_high)}`, help: "The likely range for the organic share (90%)." },
          { label: "iROAS", value: x2(r.iroas), help: `Orders per ₹ × the average order value ${fmt.inr(r.aov)}. Range ${range(r)}. From revenue directly: ${x2(r.iroas_revenue)}.` },
          { label: "Orders per ₹1L a day", value: fmt.num(r.orders_per_lakh), help: `Extra store orders for each ₹1 lakh of daily spend. Range ${fmt.num(r.orders_per_lakh_low)} to ${fmt.num(r.orders_per_lakh_high)}.` },
          { label: "Fit", value: ok(r.r2) ? `R² ${(+r.r2).toFixed(2)}` : "—", help: `Share of the daily swing in orders the model explains, over ${fmt.num(r.n)} days. Carry-over: ${pct0(r.adstock)}.` },
        ])) });
  }

  /* ------------------------------------------------------------ natural experiments: one dot per dip */
  function dipsCard(d) {
    const ne = d.natural || {}, P = ne.periods || [];
    const when = (p) => (p.start === p.end ? fmt.date(p.start, { year: true }) : `${fmt.date(p.start)} to ${fmt.date(p.end, { year: true })}`);
    const table = (b) => b.append(sec(null, h("div", { class: "lf-tw" }, h("table", { class: "t" },
      h("thead", null, h("tr", null, ["Dip", "Drop", "Spend not spent", "Orders lost", "iROAS", "Meta ROAS"].map((c, i) => h("th", { scope: "col", class: i ? "n" : null }, c)))),
      h("tbody", null, P.slice().reverse().map((p) => h("tr", null,
        h("td", null, when(p), h("small", { class: "lf-sm" }, `${p.kind}, ${p.days} day${p.days > 1 ? "s" : ""}`)),
        h("td", { class: "n" }, fmt.pct(p.drop_pct)), h("td", { class: "n" }, fmt.inr(p.spend_not_spent)), h("td", { class: "n" }, fmt.num(p.orders_lost)),
        h("td", { class: "n" }, ok(p.iroas) ? x2(p.iroas) : "—"), h("td", { class: "n" }, x2(p.meta_roas_normal)))))))),
      sec("How a dip is read", para(ne.rule), para("Orders lost: store orders under matched normal days (same weekday). A negative number means more orders than usual. iROAS = orders lost × average order value ÷ spend not spent."),
        ok(ne.iroas_revenue) ? para(`Straight from revenue the pooled iROAS is ${x2(ne.iroas_revenue)} (${x2(ne.low_revenue)} to ${x2(ne.high_revenue)}): revenue swings much more day to day than orders.`) : null));
    const box = h("div");
    const card = K.card({ id: "dips", title: "Natural experiments", span: 12, cls: "lf-dips", help: whyText((d.why || {}).natural),
      sub: ok(ne.iroas) ? `${ne.n} dips · ${fmt.inr(ne.spend_not_spent)} not spent` : null,
      tools: [K.chip(CONF[ne.confidence] || "No estimate", CONF_KIND[ne.confidence] || "line"), P.length ? K.details({ title: "Every spend dip", sub: `${P.length} dips found in the history`, body: table }, "All dips") : null].filter(Boolean),
      body: box });
    if (!P.length) { K.emptyState(box, { art: "search", title: "No clear spend dips found yet" }); return card; }
    K.charts.scatter(box, P.map((p) => ({ x: p.spend_not_spent, y: p.orders_lost, label: when(p),
      extra: [{ value: ok(p.iroas) ? x2(p.iroas) : "too small to read alone", name: "iROAS", color: "transparent" }, { value: `${p.kind}, ${fmt.pct(p.drop_pct)} drop`, name: "", color: "transparent" }] })),
    { xFmt: (v) => fmt.inr(v), yFmt: (v) => fmt.num(v), xLabel: "Spend not spent", yLabel: "Store orders lost", logX: true, height: 240,
      hline: { y: 0, label: "no change" }, label: "Each spend dip: spend not spent against store orders lost" });
    return card;
  }

  /* ------------------------------------------------------------ test designer: the smallest effect each test can see */
  const PLANS = [{ value: "geo", label: "Geo holdout" }, { value: "lift", label: "Conversion Lift" }, { value: "time", label: "Time split" }];
  const TICKET = { geo: "geo_holdout_test", lift: "conversion_lift_test", time: "time_split_test" };
  function designCard(d, ctx) {
    const e = d.estimate || {}, charts = window.UI.charts;
    const chartBox = h("div", { class: "lf-mde" }), side = h("div", { class: "lf-side" });
    let dz = d.design;
    // the three test settings are sliders that show their value; moving one re-sizes the tests (nothing is saved). PRD 26.
    const P0 = { share: 20, days: 28, hold: 10 };
    if (dz.geo && dz.geo.chosen) { P0.share = Math.round(dz.geo.chosen.share * 100); P0.days = dz.geo.chosen.days; }
    if (dz.lift && ok(dz.lift.holdout)) P0.hold = Math.round(dz.lift.holdout * 100);
    let busy = 0;
    const resize = async () => {
      const my = ++busy;
      try {
        const r = await ctx.api("/api/lift/design", { method: "POST", body: { share: share.get() / 100, days: days.get(), holdout: hold.get() / 100 } });
        if (my !== busy) return;
        dz = r;
        paint();
      } catch (er) { window.UI.toast(er.message, "err"); }
    };
    const lever = (label, tip, o) => {
      const box = h("div", { class: "lf-sl" });
      const sl = charts.slider(box, { label, ...o, onChange: resize });
      const lab = sl.el.querySelector("label");
      if (lab && tip) lab.append(" ", K.help(tip));
      return { sl, box };
    };
    const pctF = (v) => v + "%";
    const shareL = lever("Regions off", "Geo holdout: share of regions where Meta is switched off.", { min: 5, max: 50, step: 5, value: P0.share, fmt: pctF });
    const daysL = lever("Days", "How long the test runs.", { min: 7, max: 119, step: 7, value: P0.days, fmt: (v) => `${v} days` });
    const holdL = lever("Lift holdout", "Conversion Lift: share of people Meta keeps from seeing the ads.", { min: 5, max: 50, step: 5, value: P0.hold, fmt: pctF });
    const share = shareL.sl, days = daysL.sl, hold = holdL.sl;
    const form = h("div", { class: "lf-dform" }, shareL.box, daysL.box, holdL.box);

    function series(plan) {
      const T = { geo: dz.geo, lift: dz.lift, time: dz.time_split }[plan] || {};
      const opts = T.options || [];
      if (plan === "lift") {
        const by = [...new Set(opts.map((o) => o.holdout))];
        return { T, pct: true, s: by.map((hv, i) => ({ name: `${pct0(hv)} held out`, color: `var(--c${i + 1})`, points: opts.filter((o) => o.holdout === hv).map((o) => ({ x: o.days, y: o.mde_lift * 100 })) })),
          marks: ok(T.expected_lift) ? [{ y: T.expected_lift * 100, label: `Likely lift ${pct0(T.expected_lift)}` }] : [] };
      }
      if (plan === "geo") {
        const by = [...new Set(opts.map((o) => o.share))];
        return { T, s: by.map((sv, i) => ({ name: `${pct0(sv)} of regions off`, color: `var(--c${i + 1})`, points: opts.filter((o) => o.share === sv).map((o) => ({ x: o.days, y: o.mde_iroas })) })),
          marks: [ok(T.target_iroas) ? { y: T.target_iroas, label: `Needs to see ${x2(T.target_iroas)}` } : null, ok(T.meta_roas) ? { y: T.meta_roas, label: `Meta ${x2(T.meta_roas)}` } : null].filter(Boolean) };
      }
      const tgt = (dz.geo || {}).target_iroas;
      return { T, s: [{ name: "On/off days", color: "var(--c1)", points: opts.map((o) => ({ x: o.days, y: o.mde_iroas })) }],
        marks: [ok(tgt) ? { y: tgt, label: `Needs to see ${x2(tgt)}` } : null, ok(e.iroas) ? { y: e.iroas, label: `Best estimate ${x2(e.iroas)}` } : null].filter(Boolean) };
    }
    function costStats(c) {
      if (!c || !ok(c.spend_saved)) return null;
      return K.stats([
        { label: "Detects", value: ok(c.mde_iroas) ? x2(c.mde_iroas) : "—", sub: c.days ? `${c.days} days${ok(c.share) ? ` · ${pct0(c.share)} off` : ""}` : null,
          help: "The smallest incremental ROAS this test can tell apart from zero. Lower is better." },
        { label: "Spend not spent", value: fmt.inr(c.spend_saved), help: "Meta spend the test does not spend." },
        { label: "Sales given up", value: fmt.inr(c.revenue_lost), help: `Spend not spent × the incremental ROAS assumed (${x2(c.assumes_iroas)}).` },
        { label: "Profit after ads", value: fmt.inr(c.net_profit_effect, { sign: true }),
          help: `Spend saved minus the gross profit on the sales given up (gross margin ${fmt.pct(c.gp_margin)}).` },
      ]);
    }
    function steps(plan, T) {
      const list = (xs, tag = "ol") => (xs && xs.length ? h(tag, { class: "lf-steps" }, xs.map((s) => h("li", null, s))) : null);
      if (plan === "geo") {
        const g = T.groups || {};
        return [sec("Steps", list(T.steps)), g.test && g.test.length ? sec("Starting split",
          h("p", null, h("b", null, `Test (Meta off)${ok(g.test_share) ? " · " + fmt.pct(g.test_share) + " of orders" : ok(g.test_share_of_meta_spend) ? " · " + fmt.pct(g.test_share_of_meta_spend) + " of Meta spend" : ""}: `), g.test.join(", ")),
          h("p", null, h("b", null, "Control (Meta as usual): "), (g.control || []).join(", ")), para(g.note),
          ok(g.weekly_error_pct) ? para(`Before the test the two groups tracked within ${fmt.pct(g.weekly_error_pct)} a week (correlation ${g.weekly_corr}).`) : null) : null,
          sec("Power", para(T.power_note), para(`Target: an iROAS of ${x2(T.target_iroas)}, half of Meta's ${x2(T.meta_roas)} over 90 days.`))];
      }
      if (plan === "lift") return [sec("Who can run it", list(T.eligibility, "ul")), sec("Steps", list(T.steps)), sec("Cost", para(T.cost_note))];
      return [sec("Steps", list(T.steps)), T.schedule ? sec(`Schedule: ${T.schedule.days} days from ${fmt.date(T.schedule.start, { year: true })}`,
        para("Off on: " + (T.schedule.off_days || []).map((x) => fmt.date(x)).join(", "))) : null];
    }
    function paint() {
      const plan = st.plan, { T, s, marks, pct } = series(plan);
      const tk = Object.fromEntries((dz.tickets || []).map((x) => [x.action, x]))[TICKET[plan]];
      charts.line(chartBox, s, { xFmt: (v) => `${v} days`, yFmt: pct ? (v) => Math.round(v) + "%" : (v) => fmt.roas(v), marks, height: 250, yMin: 0, legend: true,
        label: pct ? "Smallest lift the study can see, by length" : "Smallest incremental ROAS the test can see, by length" });
      const pick = plan === "geo" ? T.chosen || T.recommended : plan === "time" ? T.recommended : null;
      const rec = plan === "geo" && T.recommended ? `Recommended: ${pct0(T.recommended.share)} of regions for ${T.recommended.days} days` : plan === "time" && T.recommended ? `Recommended: ${T.recommended.days} days, ${T.recommended.off_days} off` : null;
      side.replaceChildren(
        h("div", { class: "lf-ph" }, tk ? tipped(K.chip(`Proposal · ${tk.ticket_id}`, "line"), `Needs your yes. ${tk.meta_writes || "The agent changes nothing in Meta. You set the test up, then record it below."}`) : null,
          T.needs_data ? tipped(K.chip("Needs data", "attention"), T.needs_data) : null,
          T.verdict ? K.help({ title: "Read-out", body: T.verdict }) : null),
        rec ? h("div", { class: "lf-rec" }, h("span", null, "Recommended"), h("b", { class: "num" }, rec.replace(/^Recommended: /, ""))) : null,
        plan === "lift" ? K.stats([
          { label: "Detects a lift of", value: pct0(T.mde_lift), sub: `${pct0(T.holdout)} held out · ${T.days} days`, help: "The smallest lift in purchases the study can tell apart from zero. Lower is better." },
          { label: "Budget", value: fmt.inr(T.budget), sub: `${fmt.inr(T.spend_per_day)} a day`, help: "Your usual daily spend for the study's days. No extra budget." },
          { label: "Buyers a day", value: fmt.num(T.conversions_per_day), help: "Purchases a day the study can count." },
        ]) : costStats(pick),
        K.details({ title: PLANS.find((p) => p.value === plan).label, sub: "Proposal only · no Meta changes", body: (b) => b.append(...steps(plan, T).filter(Boolean)) }, "Steps and details"));
    }
    const segP = K.seg(PLANS, st.plan, (v) => { st.plan = v; paint(); }, { small: true, label: "Test" });
    const card = K.card({ id: "design", title: "Test designer", span: 12, cls: "lf-design",
      sub: "Smallest effect each test can see",
      help: { title: "Three ways to measure", body: "Each line is the smallest effect a test of that length can see. Under the target line, it settles the question. Proposals only." },
      tools: [segP.el],
      body: (b) => b.append(form, h("div", { class: "lf-dz" }, chartBox, side)) });
    requestAnimationFrame(paint);
    return card;
  }

  /* ------------------------------------------------------------ record a test + the tests */
  function recordCard(d, ctx, reload) {
    const id = (k) => `lf-r-${k}`;
    const fl = (k, label, el, hint) => h("label", { class: "lf-fl", for: id(k) }, h("span", null, label, hint ? K.help(hint) : null), el);
    const kind = h("select", { id: id("kind"), class: "field" }, Object.entries(KIND).map(([k, v]) => h("option", { value: k }, v)));
    const start = h("input", { id: id("start"), class: "field", type: "date" });
    const end = h("input", { id: id("end"), class: "field", type: "date" });
    const test = h("input", { id: id("test"), class: "field", type: "text", placeholder: "e.g. two states" });
    const ctrl = h("input", { id: id("ctrl"), class: "field", type: "text", placeholder: "blank = every other region" });
    const offs = h("input", { id: id("offs"), class: "field", type: "text", placeholder: "YYYY-MM-DD, YYYY-MM-DD" });
    const saved = h("input", { id: id("saved"), class: "field", type: "number", min: 0, step: "any", placeholder: "optional" });
    const mi = h("input", { id: id("mi"), class: "field", type: "number", step: "any", placeholder: "Meta's iROAS" });
    const ml = h("input", { id: id("ml"), class: "field", type: "number", step: "any", placeholder: "low" });
    const mh = h("input", { id: id("mh"), class: "field", type: "number", step: "any", placeholder: "high" });
    const mlift = h("input", { id: id("mlift"), class: "field", type: "number", step: "any", placeholder: "e.g. 35" });
    const note = h("input", { id: id("note"), class: "field", type: "text", maxlength: 300, placeholder: "optional" });
    const geoF = [fl("test", "Test regions (Meta off)", test), fl("ctrl", "Control regions", ctrl)];
    const tsF = [fl("offs", "Off days", offs, "Blank = the days spend fell under 30% of usual.")];
    const clF = [fl("mi", "Meta's iROAS", mi), fl("ml", "Range low", ml), fl("mh", "Range high", mh), fl("mlift", "Lift %", mlift)];
    const show = () => {
      for (const x of geoF) x.hidden = kind.value !== "geo_holdout";
      for (const x of tsF) x.hidden = kind.value !== "time_split";
      for (const x of clF) x.hidden = kind.value !== "conversion_lift";
    };
    kind.addEventListener("change", show);
    const save = h("button", { type: "button", class: "btn primary sm" }, "Record test");
    save.addEventListener("click", async () => {
      save.disabled = true;
      const body = { kind: kind.value, start: start.value, end: end.value, note: note.value.trim() };
      if (kind.value === "geo_holdout") { body.test_regions = test.value; if (ctrl.value.trim()) body.control_regions = ctrl.value; }
      if (kind.value === "time_split" && offs.value.trim()) body.off_days = offs.value;
      if (saved.value) body.spend_saved = +saved.value;
      if (kind.value === "conversion_lift") body.meta_result = { iroas: mi.value, low: ml.value, high: mh.value, lift_pct: mlift.value ? +mlift.value / 100 : "" };
      try {
        const r = await ctx.api("/api/lift/test", { method: "POST", body });
        window.UI.toast(`Test ${r.test.id} saved.`, "ok");
        reload();
      } catch (e) { window.UI.toast(e.message, "err"); save.disabled = false; }
    });
    show();
    return K.card({ id: "record", title: "Record a test", span: 12, cls: "lf-recc",
      help: "Write down a test you set up or ran. Nothing changes in Meta. The read-out runs once the end date is in the data.",
      body: h("div", { class: "lf-form" }, fl("kind", "Kind", kind), fl("start", "From", start), fl("end", "To", end), ...geoF, ...tsF, ...clF,
        fl("saved", "Spend not spent (₹)", saved), fl("note", "Note", note), h("div", { class: "lf-act" }, save)) });
  }

  function testsCard(d, ctx, reload) {
    const ts = d.tests || [];
    if (!ts.length) return null;
    const item = (t) => {
      const r = t.readout || {};
      const cancel = t.state === "planned" || t.state === "running" ? h("button", { type: "button", class: "btn text sm" }, "Cancel") : null;
      if (cancel) cancel.addEventListener("click", async () => {
        try { await ctx.api("/api/lift/test", { method: "POST", body: { id: t.id, kind: t.kind, start: t.start, end: t.end, status: "cancelled" } }); reload(); }
        catch (e) { window.UI.toast(e.message, "err"); }
      });
      const ro = t.state !== "finished" ? h("span", { class: "lf-sm" }, t.state === "running" ? "Read-out after the end date" : t.state === "planned" ? "Not started" : "")
        : r.ok ? (ok(r.iroas) ? h("span", { class: "lf-ro" }, h("b", { class: "num" }, x2(r.iroas)), h("span", { class: "lf-sm" }, ` likely ${range(r)} · Meta ${x2(r.meta_roas_before)} before`),
          ok(r.factor) ? K.chip(`factor ${(+r.factor).toFixed(2)}`, "line") : null, r.confidence ? K.chip(CONF[r.confidence] || "", CONF_KIND[r.confidence] || "line") : null)
          : h("span", { class: "lf-sm" }, `Orders lost ${fmt.num(r.orders_lost)} (${fmt.num(r.orders_lost_low)} to ${fmt.num(r.orders_lost_high)})`))
          : tipped(K.chip("Could not read", "attention"), r.note || "Could not read this test.");
      return h("li", null,
        h("div", { class: "lf-th" }, K.chip(STATE[t.state] || t.state, STATE_KIND[t.state] || "line"), h("b", null, KIND[t.kind] || t.kind),
          h("span", { class: "num lf-sm" }, `${fmt.date(t.start, { year: true })} to ${fmt.date(t.end, { year: true })}`),
          t.test_regions ? h("span", { class: "lf-sm" }, "Meta off in " + t.test_regions.join(", ")) : null, h("span", { class: "grow" }), cancel),
        ro);
    };
    return K.card({ id: "tests", title: "Your tests", span: 12, sub: `${ts.length} recorded`,
      help: "Geo tests: difference in differences. Time splits: on days against off days. Conversion Lift: Meta's own numbers.",
      body: h("ul", { class: "lf-tl" }, ts.slice().reverse().map(item)) });
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    el.replaceChildren();
    if (!d.ready) {
      el.append(K.takeaway({ say: d.note || "Lift needs daily store orders and Meta spend.", verdict: "neutral", status: "Waiting for data", numbers: [] }));
      const c = K.card({ id: "none", title: "Lift", help: d.note || "Lift needs daily store orders and Meta spend." });
      K.emptyState(c.querySelector(".k-body"), { art: "chart", title: "Not enough history to read lift", action: { label: "Connect data", href: "#sources" } });
      el.append(c);
      return;
    }
    const act = {
      plan: () => { if (act.show) act.show("test"); const c = el.querySelector('[data-card="design"]'); if (c) { c.scrollIntoView({ behavior: "smooth", block: "start" }); c.querySelector(".k-seg button")?.focus({ preventScroll: true }); } },
      factor: () => confirmFactor(d, ctx, reload),
    };
    el.append(takeaway(d, act));
    // one main thing at a time: the estimate leads; the evidence and the tests are the other views, named in the
    // path in the title and in the sidebar rather than a row of tabs on the page. PRD 26.
    const seg = K.views(TABS, st.tab, (v) => show(v), { label: "Lift views" });
    el.append(seg.el);
    const lay = K.layout(el, "lift", [methodsCard(d), trueCard(d, ctx, reload), organicCard(d), dailyCard(d), dipsCard(d), designCard(d, ctx),
      testsCard(d, ctx, reload), recordCard(d, ctx, reload)].filter(Boolean));
    const show = (v) => {
      st.tab = v;
      if (seg.get && seg.get() !== v && seg.set) seg.set(v);
      (lay.grid || el).querySelectorAll("[data-card]").forEach((c) => { c.hidden = (TAB_OF[c.dataset.card] || "estimate") !== v; });
    };
    act.show = show;
    show(st.tab);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "lift", label: "Lift", icon: ICON, render, keywords: "incrementality holdout geo test conversion lift iroas true roas baseline organic",
    about: "Store sales Meta's ads really cause per ₹1, against Meta's claim and break-even. Nothing here changes Meta." });
})();
