/* Today: the desk, as an analytics view (Linear direction, 28 Nov). Opens with the metric header (five headline numbers
   with ▲▼ deltas and sparklines, one status label), then cards the person can move or hide: profit after ads by day with
   a 7-day rolling average and a ±1 sd band (or ROAS, sales vs spend, a calendar), the approvals queue as a dense list,
   the campaigns as a dense table with an inline profit sparkline per row (or ranked bars), money on the table and the
   agent. Reads /api/today, /api/profit, /api/impact, /api/actions, /api/agent and /api/log. The only write is a decision,
   through the same /api/actions/decide the Actions screen uses (J K move, Enter approve, S skip). Styles: screens/today.css
   (prefix td-) on top of app.css and kit.css. */
(() => {
  "use strict";
  const { h, fmt, charts, icons, dates } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/></svg>';
  const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  const qs = (r) => `from=${encodeURIComponent(r.from)}&to=${encodeURIComponent(r.to)}`;
  const sum = (a) => a.reduce((x, y) => x + (+y || 0), 0);
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const html = (s) => h("span", { html: s, style: { display: "contents" } });
  const KIND = { sync: "Pulled", daily_run: "Ran", run: "Ran", tick: "Woke", proposal: "Proposed", check: "Checked", approval: "Approved", rejection: "Skipped",
    executed: "Done", outcome: "Measured", autonomy: "Set", rule: "Rule", cost_edit: "Cost" };
  const SIDE = [[/pause/i, "Pause"], [/restart|resume/i, "Restart"], [/budget|scale|raise/i, "Budget"], [/test/i, "Test"],
    [/creative|refresh|duplicate|draft/i, "Creative"], [/bid/i, "Bid"], [/placement/i, "Placement"]];
  const side = (a) => { for (const [re, w] of SIDE) if (re.test(a.action || "")) return w; const w = String(a.action || "action").split("_")[0]; return w.charAt(0).toUpperCase() + w.slice(1); };

  /** "BL - TOF - Diwali Sale - Foundation campaign - 24/10" -> {name: "Diwali Sale - Foundation campaign", stage: "TOF"} */
  function parseName(full) {
    const parts = String(full || "").split(/\s+[-–—]\s+/);
    let stage = null;
    if (parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) { stage = parts[1].toUpperCase(); parts.splice(0, 2); }
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) parts.pop();
    return { name: parts.join(" - ") || full, stage };
  }
  function saleBands(series) {
    const out = [];
    for (const d of series) {
      if (!d.sale_day) continue;
      const last = out[out.length - 1];
      if (last && dates.add(last.to, 1) === d.date) last.to = d.date; else out.push({ from: d.date, to: d.date });
    }
    return out;
  }
  const when = (iso) => {
    const d = new Date(iso); if (isNaN(d)) return "";
    if (d.toDateString() === new Date().toDateString()) return d.toTimeString().slice(0, 5);
    return fmt.date(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`);
  };
  const profitOf = (d) => (ok(d.gross_profit) && ok(d.spend) ? d.gross_profit - d.spend : null);

  /* ------------------------------------------------------------------ the metric header */
  /* Every headline number Today can show. The person picks up to MAX and their order ("Edit metrics"); saved in
     prefs.metrics.today. A metric whose number is missing for this brand is skipped, never shown as a dash. */
  const MAX = 6;
  const DEFAULT = ["revenue", "pa", "roas", "spend", "orders", "table"];
  const CATALOG = [
    { id: "revenue", name: "Revenue", note: "Every order in your store, from ads or not", make: (x) => ok(x.st.revenue) && {
      label: "Revenue", num: x.st.revenue, fmt: (v) => fmt.inr(v), delta: x.sc.revenue, sub: ok(x.k.revenue) ? `${fmt.inr(x.k.revenue)} ads` : null,
      spark: x.S.map((d) => d.store_revenue), help: "Every order in your store these days, from ads or not. The delta compares the same number of days before." } },
    { id: "ad_revenue", name: "Revenue from ads", note: "Sales Meta says its ads brought in", make: (x) => ({
      label: "Revenue from ads", num: x.k.revenue, fmt: (v) => fmt.inr(v), delta: x.c.revenue, sub: "Meta's count", spark: x.S.map((d) => d.revenue),
      help: "Sales Meta credits to its ads (its attribution window). Usually more than the ads really caused." }) },
    { id: "pa", name: "Profit after ads", note: "Gross profit minus ad spend", make: (x) => ok(x.k.profit_after_ads) && {
      label: K.term("pa"), num: x.pa, fmt: (v) => fmt.inr(v, { sign: true }), delta: x.c.profit_after_ads, sub: `${fmt.inr(x.k.gross_profit)} GP`,
      spark: x.S.map(profitOf), help: "Gross profit minus ad spend, every campaign, these days. The delta compares the same number of days before." } },
    { id: "gp", name: "Gross profit", note: "Store sales minus product, shipping and other costs", make: (x) => ok(x.st.gross_profit) && {
      label: K.term("gp"), num: x.st.gross_profit, fmt: (v) => fmt.inr(v), delta: x.sc.gross_profit, sub: "all store orders",
      help: "Store sales minus product cost, shipping, fees and the losses you switched on. Before ad spend." } },
    { id: "roas", name: "Return on ad spend", note: "Meta's sales for each rupee of ads", make: (x) => ({
      label: K.term("roas"), value: fmt.roas(x.k.roas, { exact: true }), delta: x.c.roas, sub: ok(x.be) ? `b/e ${fmt.roas(x.be, { exact: true })}` : null,
      spark: x.S.map((d) => d.roas), sparkFmt: (v) => fmt.roas(v, { exact: true }) }) },
    { id: "poas", name: "Profit on ad spend", note: "Gross profit for each rupee of ads", make: (x) => ok(x.k.profit_roas) && {
      label: K.term("poas"), value: fmt.roas(x.k.profit_roas, { exact: true }), delta: x.c.profit_roas, sub: "1.00× = break-even",
      help: "Gross profit from ad orders ÷ ad spend. Under 1.00× the ads cost more than the profit they bring." } },
    { id: "mer", name: "Blended return (MER)", note: "All store sales ÷ ad spend", make: (x) => ok(x.st.mer) && {
      label: K.term("mer"), value: fmt.roas(x.st.mer, { exact: true }), delta: x.sc.mer, sub: "store ÷ spend",
      help: "Every store sale divided by ad spend. Does not trust Meta's attribution." } },
    { id: "spend", name: "Ad spend", note: "What Meta charged", make: (x) => ({
      label: K.term("spend"), num: x.k.spend, fmt: (v) => fmt.inr(v), delta: x.c.spend, good: "none", spark: x.S.map((d) => d.spend) }) },
    { id: "orders", name: "Orders from ads", note: "Purchases Meta counts", make: (x) => ({
      label: "Orders", num: x.k.purchases, fmt: fmt.num, delta: x.c.purchases, sub: ok(x.st.orders) ? `${fmt.num(x.st.orders)} in store` : null,
      spark: x.S.map((d) => d.purchases) }) },
    { id: "store_orders", name: "Store orders", note: "Every order in your store", make: (x) => ok(x.st.orders) && {
      label: "Store orders", num: x.st.orders, fmt: fmt.num, delta: x.sc.orders, spark: x.S.map((d) => d.store_orders) } },
    { id: "aov", name: "Average order value", note: "Store revenue ÷ store orders", make: (x) => ok(x.st.aov) && {
      label: K.term("aov"), num: x.st.aov, fmt: (v) => fmt.inr(v), delta: x.sc.aov, sub: "store" } },
    { id: "cpa", name: "Cost per order", note: "Ad spend ÷ orders from ads", make: (x) => ok(x.k.cpa) && {
      label: K.term("cpa"), value: fmt.inr(x.k.cpa), delta: x.c.cpa, good: "down" } },
    { id: "cpm", name: "Cost per 1,000 views", note: "What reach costs", make: (x) => ok(x.k.cpm) && {
      label: K.term("cpm"), value: fmt.inr(x.k.cpm), delta: x.c.cpm, good: "down" } },
    { id: "cpc", name: "Cost per click", note: "Ad spend ÷ link clicks", make: (x) => ok(x.k.cpc) && {
      label: K.term("cpc"), value: fmt.inr(x.k.cpc), delta: x.c.cpc, good: "down" } },
    { id: "table", name: "On the table", note: "What the agent's ideas would save or add a month", make: (x) => x.onTable !== null && {
      label: "On the table", value: fmt.inr(x.onTable), sub: "/mo", help: "What the agent's rules would save or add each month. Nothing moves without your yes." } },
  ];
  const BY = new Map(CATALOG.map((m) => [m.id, m]));
  const chosen = () => { const v = (K.prefs.get("metrics") || {}).today; return Array.isArray(v) && v.length ? v.filter((id) => BY.has(id)).slice(0, MAX) : DEFAULT; };

  function header(t, act, imp, tools) {
    const k = t.kpis, c = t.change || {}, S = t.series || [], be = t.breakeven_roas, lab = S.map((d) => d.date);
    const st = t.store || {}, sc = st.change || {};
    const pa = +k.profit_after_ads || 0, gap = ok(be) && ok(k.roas) && be ? k.roas / be - 1 : null;
    const waiting = act ? act.items.filter((a) => a.status === "waiting") : [];
    const onTable = imp && imp.headline ? +imp.headline.total_per_month || 0 : null;
    const x = { k, c, S, be, st, sc, pa, onTable };
    const numbers = chosen().map((id) => { const n = BY.get(id).make(x); return n ? { id: "td-" + id, labels: lab, ...n } : null; }).filter(Boolean);
    if (t.money_hidden && !ok(k.profit_after_ads)) return K.takeaway({   // costs and profit hidden by the owner: no profit verdict
      verdict: "neutral", status: "Profit hidden by the owner", numbers, max: MAX, tools,
      say: `${K.word("roas")} ${fmt.roas(k.roas, { exact: true })} on ${fmt.inr(k.spend)} of ads in ${S.length} days.`,
      notes: (t.alerts || []).map((a) => a.text).filter((y) => !/break-even|profit/i.test(y)),
      action: waiting.length ? { label: `${waiting.length} to approve`, onClick: () => document.querySelector('[data-card="waiting"] .td-ap')?.focus() } : null,
    });
    return K.takeaway({
      verdict: pa < 0 ? "bad" : gap !== null && gap < 0 ? "attention" : "good",
      status: gap === null ? (pa < 0 ? "Losing money" : "Making money") : gap < 0 ? `${Math.round(-gap * 100)}% below break-even` : `${Math.round(gap * 100)}% above break-even`,
      say: `${pa < 0 ? "Ads lost" : "Ads made"} ${fmt.inr(Math.abs(pa))} after costs in ${S.length} days.` + (gap !== null ? ` ${K.word("roas")} ${fmt.roas(k.roas, { exact: true })} against break-even ${fmt.roas(be, { exact: true })}.` : ""),
      notes: (t.alerts || []).map((a) => a.text).filter((y) => !/under break-even/i.test(y)),
      numbers, max: MAX, tools,
      action: waiting.length ? { label: `${waiting.length} to approve`, onClick: () => document.querySelector('[data-card="waiting"] .td-ap')?.focus() } : null,
    });
  }

  /* ------------------------------------------------------------------ edit metrics: pick and order the headline numbers */
  const PEN = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>';
  const REFRESH = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/></svg>';
  function editMetrics(onSave) {
    let ids = chosen().slice();
    let box = null;
    const save = (next) => { ids = next; K.prefs.set({ metrics: { ...(K.prefs.get("metrics") || {}), today: ids } }); onSave(); draw(); };
    function draw() {
      if (!box) return;
      const on = ids.map((id) => BY.get(id)), off = CATALOG.filter((m) => !ids.includes(m.id));
      const row = (m, i) => {
        const shown = i !== null;
        return h("li", { class: ["td-mrow", shown && "on"] },
          h("label", { class: "td-mchk" },
            h("input", { type: "checkbox", checked: shown || null, disabled: !shown && ids.length >= MAX ? true : null,
              onchange: () => save(shown ? ids.filter((y) => y !== m.id) : [...ids, m.id]) }),
            h("span", null, h("b", null, m.name), h("small", null, m.note))),
          shown ? h("span", { class: "td-mmv" },
            h("button", { type: "button", class: "icon-btn", "aria-label": `Move ${m.name} earlier`, disabled: i === 0 || null,
              onclick: () => { const o = ids.slice(); [o[i - 1], o[i]] = [o[i], o[i - 1]]; save(o); } }, "↑"),
            h("button", { type: "button", class: "icon-btn", "aria-label": `Move ${m.name} later`, disabled: i === ids.length - 1 || null,
              onclick: () => { const o = ids.slice(); [o[i + 1], o[i]] = [o[i], o[i + 1]]; save(o); } }, "↓")) : null);
      };
      box.replaceChildren(
        h("p", { class: "td-mhint" }, `Shown, in order · ${ids.length} of ${MAX}`),
        h("ol", { class: "td-mlist" }, on.map((m, i) => row(m, i))),
        h("p", { class: "td-mhint" }, ids.length >= MAX ? "More metrics · untick one to add another" : "More metrics"),
        h("ul", { class: "td-mlist" }, off.map((m) => row(m, null))),
        h("div", { class: "td-mfoot" }, h("button", { type: "button", class: "btn text sm", onclick: () => save(DEFAULT.slice()) }, "Reset to default")));
    }
    UI.drawer({ title: "Edit metrics", sub: "The headline numbers on Today, saved for you", width: 420,
      body: (el) => { box = h("div", { class: "td-medit" }); el.append(box); draw(); } });
  }

  function headerTools(L, redrawHeader) {
    const running = L.running();
    const ref = h("button", { type: "button", class: "btn line sm td-ref", disabled: running || null },
      html(REFRESH), h("span", null, running ? "Refreshing…" : "Refresh"));
    const snap = L.data && L.data.fresh ? L.data.snapshot : null;
    K.tip(ref, { title: "Refresh today", body: (snap ? `Today so far, as of ${snap.as_of.slice(11, 16)}. ` : "")
      + "Reads today's numbers so far from Meta (read only, about a minute). Whole days load overnight; Ads → Refresh data pulls them now." });
    ref.addEventListener("click", () => L.start());
    L.onState = (busy) => { ref.disabled = busy || null; ref.lastChild.textContent = busy ? "Refreshing…" : "Refresh"; };
    const edit = h("button", { type: "button", class: "btn text sm td-edm", onclick: () => editMetrics(redrawHeader) }, html(PEN), h("span", null, "Edit metrics"));
    return [ref, edit];
  }

  /* ------------------------------------------------------------------ today so far: a live, read-only snapshot (not in the warehouse) */
  function liveState(t, ctx, first) {
    const L = { data: first, box: null, onState: null, timer: null };
    L.running = () => !!(L.data && L.data.state === "running");
    const poll = () => { clearTimeout(L.timer); L.timer = setTimeout(async () => {
      try {
        L.data = await ctx.api("/api/today/live");
        if (L.running()) return poll();
        L.onState && L.onState(false); drawLive(t, L);
        UI.toast(L.data.state === "failed" ? "Could not read today: " + (L.data.message || "") : "Today's numbers are up to date.", L.data.state === "failed" ? "err" : "ok");
      } catch (e) { L.onState && L.onState(false); }
    }, 2000); };
    L.start = async ({ quiet = false } = {}) => {
      if (L.running()) return;
      try {
        L.data = await ctx.api("/api/today/live", { method: "POST", body: {} });
        L.onState && L.onState(L.running()); drawLive(t, L);
        if (L.running()) { if (!quiet) UI.toast("Reading today's numbers from Meta (read only)…"); poll(); }
        else if (L.data.state === "failed" && !quiet) UI.toast(L.data.message || "Could not read today.", "err");
      } catch (e) { if (!quiet) UI.toast(e.message, "err"); }
    };
    if (L.running()) poll();
    return L;
  }
  function liveCard(t, L, extra) {
    const asOf = h("span", { class: "td-asof num" });
    L.asOf = asOf;
    return K.card({ id: "live", title: "Today so far", span: 12, tools: [asOf, ...(extra || [])],
      help: "Today's numbers up to the last refresh, read from Meta (read only). Kept apart from the whole days above, so half a day never moves the rules or what the agent learns.",
      body: (el) => { L.box = el; drawLive(t, L); } });
  }
  function drawLive(t, L) {
    if (!L.box) return;
    const d = L.data || {}, s = d.fresh ? d.snapshot : null, be = t.breakeven_roas;
    L.box.replaceChildren();
    if (L.asOf) L.asOf.textContent = s ? `as of ${s.as_of.slice(11, 16)}` + (s.meta_source ? ` · ${s.meta_source}` : "") : "";
    if (!s) {
      K.emptyState(L.box, { art: "calm", title: L.running() ? "Reading today's numbers from Meta…" : "Not read yet today",
        hint: L.data && L.data.state === "failed" && L.data.message ? L.data.message
          : "Refresh reads today's spend, sales and orders so far from Meta. Read only, under a minute.",
        action: L.running() ? null : { label: "Refresh today", onClick: () => L.start() } });
      return;
    }
    const m = s.meta || {}, st = s.store;
    const yd = (t.series || []).find((x) => x.date === dates.add(d.date, -1));
    const ysub = (v, f) => (yd && ok(v) ? `yesterday ${f(v)}` : null);
    L.box.append(K.kpis([
      K.kpi({ id: "lv-spend", label: K.term("spend"), value: fmt.inr(m.spend), sub: ysub(yd && yd.spend, fmt.inr) }),
      K.kpi({ id: "lv-rev", label: "Revenue from ads", value: fmt.inr(m.revenue), sub: ysub(yd && yd.revenue, fmt.inr) }),
      K.kpi({ id: "lv-roas", label: K.term("roas"), value: ok(m.roas) ? fmt.roas(m.roas, { exact: true }) : "—", sub: ok(be) ? `b/e ${fmt.roas(be, { exact: true })}` : null }),
      K.kpi({ id: "lv-orders", label: "Orders from ads", value: fmt.num(m.purchases || 0), sub: ysub(yd && yd.purchases, fmt.num) }),
      K.kpi({ id: "lv-cpa", label: K.term("cpa"), value: ok(m.cpa) ? fmt.inr(m.cpa) : "—" }),
      st ? K.kpi({ id: "lv-store", label: "Store revenue", value: fmt.inr(st.revenue), sub: `${fmt.num(st.orders)} orders` + (st.source ? ` · ${st.source}` : "") })
        : K.kpi({ id: "lv-store", label: "Store revenue", value: "Overnight", sub: s.store_note || "store orders load with the nightly pull",
          help: "Today's store orders show here when the store can be read now: Shopify, WooCommerce, your own site's orders API, or Metabase with a key (Sources > Add a source). An export, or a Metabase opened in a signed-in browser, loads overnight." }),
    ], { cols: 6 }));
  }

  /* ------------------------------------------------------------------ by day: trend with a rolling average */
  function chartCard(t) {
    const S = t.series || [], be = t.breakeven_roas, bands = saleBands(S);
    const chart = h("div", { class: "td-big" });
    const views = {
      profit() {
        K.charts.trend(chart, S.map((d) => ({ x: d.date, y: profitOf(d) })), { window: 7, yFmt: (v) => fmt.inr(v, { sign: true }), name: "Profit after ads", pl: true, height: 280, label: "Profit after ads by day with a 7-day average" });
      },
      roas() {
        K.charts.trend(chart, S.map((d) => ({ x: d.date, y: d.roas })), { window: 7, yFmt: (v) => fmt.roas(v), name: K.word("roas"), height: 280,
          marks: ok(be) ? [{ y: be, label: `Break-even ${fmt.roas(be)}` }] : [], label: "ROAS by day with a 7-day average and break-even" });
      },
      sales() {
        charts.line(chart, [
          { name: K.word("meta"), points: S.map((d) => ({ x: d.date, y: d.revenue })), color: "var(--c1)", area: true },
          { name: K.word("spend"), points: S.map((d) => ({ x: d.date, y: d.spend })), color: "var(--c2)" },
          ...(ok(be) ? [{ name: "Break-even sales", kind: "target", points: S.map((d) => ({ x: d.date, y: d.spend * be })) }] : []),
        ], { yFmt: (v) => fmt.inr(v), bands, bandLabel: "Sale day", height: 280, label: "Meta sales, ad spend and the sales needed to break even, by day" });
      },
      calendar() {
        K.charts.calendar(chart, S.map((d) => ({ date: d.date, value: profitOf(d), note: d.sale_day ? "sale day" : null })),
          { fmt: (v) => fmt.inr(v, { sign: true }), name: "profit after ads", noteLabel: "sale day", label: "Profit after ads, one square a day" });
      },
    };
    const noProfit = !!t.money_hidden && !S.some((d) => ok(d.gross_profit));   // the owner hides profit: no profit views
    if (noProfit) { delete views.profit; delete views.calendar; }
    let cur = UI.store.get("aib-today-chart") || "profit";
    if (!views[cur]) cur = noProfit ? "roas" : "profit";
    const seg = K.seg([{ value: "profit", label: "Profit" }, { value: "roas", label: K.word("roas") }, { value: "sales", label: "Sales vs spend" }, { value: "calendar", label: "Calendar" }].filter((o) => views[o.value]), cur,
      (v) => { cur = v; UI.store.set("aib-today-chart", v); views[v](); }, { small: true, label: "Chart" });
    const card = K.card({ id: "chart", title: "By day", span: 8, hero: true, tools: [seg.el], body: chart,
      help: "Bars are each day; the line is the 7-day rolling average and the shaded band is ±1 standard deviation around it, so one odd day does not hide the trend. Loss days are in red." });
    views[cur]();
    return card;
  }

  /* ------------------------------------------------------------------ approvals: a dense queue */
  function waitCard(act, ctx) {
    const items = act ? act.items.filter((a) => a.status === "waiting") : [];
    const dry = !act || act.dry_run !== false;
    const list = h("ul", { class: "td-q", role: "list" });
    const count = h("span", { class: "td-n num" }, String(items.length));
    const card = K.card({ id: "waiting", title: "Approvals", span: 4, tools: [count, h("a", { class: "lnk", href: "#actions" }, "All", html(ARROW))], body: list,
      help: "The agent's proposed changes, biggest money first. Approve, or skip with a reason it learns from. Keys: J K move, Enter approve, S skip." });
    const left = () => list.querySelectorAll(".td-ap:not(.done)").length;
    async function decide(a, decision, el) {
      let why = "";
      if (decision === "rejected") {
        why = await new Promise((res) => {
          const ta = h("textarea", { class: "field tk-why", rows: 3, placeholder: "Why skip it? The agent learns from this." });
          UI.modal({ title: "Skip this one", body: (b) => { b.append(h("p", { class: "muted" }, a.title || a.entity), ta); setTimeout(() => ta.focus()); },
            actions: [{ label: "Cancel", kind: "text", onClick: () => res(null) },
              { label: "Skip it", kind: "primary", onClick: () => { if (!ta.value.trim()) { UI.toast("Add a short reason.", "warn"); return false; } res(ta.value.trim()); } }] });
        });
        if (why === null) return;
      }
      el.classList.add("busy");
      try { await ctx.api("/api/actions/decide", { method: "POST", body: { ticket_id: a.ticket_id, decision, why } }); }
      catch (e) { el.classList.remove("busy"); UI.toast(e.message, "err"); return; }
      el.classList.remove("busy"); el.classList.add("done");
      el.querySelector(".td-ab").replaceChildren(h("span", { class: "td-st" }, decision === "approved" ? "Approved" : "Skipped"));
      count.textContent = String(left());
      UI.toast(decision === "approved" ? "Approved" + (dry ? ". Not live: dry run." : ".") : "Skipped. Your reason is logged.", "ok");
      if (ctx.refreshBadges) ctx.refreshBadges();
      if (UI.refreshTape) UI.refreshTape();
    }
    if (!items.length) { K.emptyState(list, { art: "calm", title: "Nothing to approve" }); return card; }
    const money = (a) => (ok(a.gp_at_stake) ? +a.gp_at_stake : ok(a.revenue_at_stake) ? +a.revenue_at_stake : null);
    items.slice().sort((a, b) => Math.abs(money(b) || 0) - Math.abs(money(a) || 0)).slice(0, 8).forEach((a) => {
      const m = money(a);
      const title = h("span", { class: "td-at" }, a.title || a.entity || a.action);
      K.tip(title, { title: a.title || a.action, body: [a.why, a.confidence === "low" ? "Low confidence: test first." : null, ok(a.days_overdue) && a.days_overdue > 0 ? `${a.days_overdue} days overdue.` : null].filter(Boolean).join(" ") || "No reason given." });
      const el = h("li", { class: "td-ap", tabindex: "0", dataset: { id: a.ticket_id } },
        h("span", { class: "td-ak" }, side(a)), title,
        m !== null ? h("span", { class: "td-am num" }, fmt.inr(m, { sign: true })) : h("span", { class: "td-am0" }, a.confidence === "low" ? "Test first" : a.confidence ? `${a.confidence.charAt(0).toUpperCase() + a.confidence.slice(1)} confidence` : ""),
        h("span", { class: "td-ab" },
          h("button", { type: "button", class: "btn sm td-yes", onclick: () => decide(a, "approved", el), "aria-label": `Approve: ${a.title || a.action}` }, "Approve"),
          h("button", { type: "button", class: "btn text sm td-no", onclick: () => decide(a, "rejected", el), "aria-label": `Skip: ${a.title || a.action}` }, "Skip")));
      el.addEventListener("keydown", (e) => {
        if (e.target !== el) return;
        if (e.key === "Enter" && !el.classList.contains("done")) { e.preventDefault(); decide(a, "approved", el); }
        else if ((e.key === "s" || e.key === "S") && !el.classList.contains("done")) { e.preventDefault(); decide(a, "rejected", el); }
        else if (e.key === "j" || e.key === "ArrowDown") { e.preventDefault(); el.nextElementSibling?.focus(); }
        else if (e.key === "k" || e.key === "ArrowUp") { e.preventDefault(); el.previousElementSibling?.focus(); }
      });
      list.append(el);
    });
    if (items.length > 8) list.append(h("li", { class: "td-more" }, h("a", { class: "lnk", href: "#actions" }, `+${items.length - 8} more`)));
    return card;
  }

  /* ------------------------------------------------------------------ campaigns: dense table with inline sparklines */
  function ledgerTable(p, t) {
    const be = t.breakeven_roas;
    const camps = (p && p.campaigns ? p.campaigns : []).slice().sort((a, b) => b.spend - a.spend);
    const days = []; for (let d = t.from; d <= t.to; d = dates.add(d, 1)) days.push(d);
    const tb = h("tbody");
    const open = (c) => { location.hash = "#profit/" + encodeURIComponent(c.campaign_id); };
    for (const c of camps.slice(0, 14)) {
      const n = parseName(c.campaign), by = new Map((c.daily || []).map((x) => [x.date, x]));
      const pf = c.profit_after_ads || 0, freq = c.reach ? c.impressions / c.reach : null;
      const up = ok(be) && ok(c.roas) ? c.roas >= be : null;
      tb.append(h("tr", { tabindex: "0", onclick: () => open(c), onkeydown: (e) => { if (e.key === "Enter") open(c); } },
        h("td", { class: "nm" }, h("span", { class: "nm-w" }, h("span", { class: ["live-d", c.live && "on"], title: c.live ? "Spent on the last day" : "Not spending now" }),
          h("b", { title: c.campaign }, n.name), n.stage ? h("small", null, n.stage) : null)),
        h("td", { class: "n" }, fmt.inr(c.spend)),
        h("td", { class: "n" }, fmt.num(c.purchases)),
        h("td", { class: "n" }, fmt.inr(c.cpa)),
        h("td", { class: "n" }, up === null ? null : h("span", { class: ["td-ar", up ? "up" : "dn"], "aria-label": up ? "at or above break-even" : "below break-even" }, up ? "▲" : "▼"), fmt.roas(c.roas, { exact: true })),
        h("td", { class: "n" }, fmt.inr(pf, { sign: true })),
        h("td", { class: "n" }, ok(freq) ? freq.toFixed(1) : "—"),
        h("td", { class: "td-sp" }, html(charts.spark(days.map((d) => (by.get(d) ? by.get(d).profit : null)), { w: 120, h: 22, labels: days, fmt: (v) => fmt.inr(v, { sign: true }), label: `${n.name}: profit after ads by day`, color: pf < 0 ? "var(--neg)" : "var(--accent)" })))));
    }
    const T = p.totals || {};
    const th = (txt, key, cls, tipText) => { const c = h("th", { class: cls || null }, key ? K.term(key) : txt); if (tipText) K.tip(c, tipText); return c; };
    return h("div", { class: "tw" }, h("table", { class: "led td-led" },
      h("thead", null, h("tr", null, th("Campaign"), th("Spend", "spend", "n"), th("Orders", null, "n"), th("CPA", "cpa", "n"),
        th("ROAS", "roas", "n", ok(be) ? `▲ at or above break-even ${fmt.roas(be, { exact: true })}, ▼ below.` : null), th("Profit after ads", "pa", "n"), th("Freq", null, "n", "Impressions ÷ reach: how often each person saw the ads."),
        th("Profit by day", null, null, "One point a day. Hover for the day's profit after ads."))),
      tb,
      h("tfoot", null, h("tr", null, h("td", null, camps.length > 14 ? `Total · ${camps.length}` : "Total"), h("td", { class: "n" }, fmt.inr(T.spend)), h("td", { class: "n" }, fmt.num(T.purchases)),
        h("td", { class: "n" }, fmt.inr(T.purchases ? T.spend / T.purchases : null)), h("td", { class: "n" }, fmt.roas(T.roas, { exact: true })),
        h("td", { class: "n" }, fmt.inr(T.profit_after_ads, { sign: true })),
        h("td", { class: "n" }, T.reach ? (T.impressions / T.reach).toFixed(1) : "—"), h("td")))));
  }
  function campaignsCard(p, t) {
    const camps = (p && p.campaigns ? p.campaigns : []).slice();
    const box = h("div");
    const losing = camps.filter((c) => (c.profit_after_ads || 0) < 0).length;
    const views = {
      ledger() { box.replaceChildren(ledgerTable(p, t)); },
      bars() {
        const rows = camps.sort((a, b) => Math.abs(b.profit_after_ads || 0) - Math.abs(a.profit_after_ads || 0)).slice(0, 12)
          .map((c) => ({ label: parseName(c.campaign).name, value: c.profit_after_ads || 0, id: c.campaign_id, title: `${fmt.roas(c.roas, { exact: true })} · ${fmt.inr(c.spend)} spend` }))
          .sort((a, b) => b.value - a.value);
        charts.bars(box, rows, { diverging: true, label: "Profit after ads by campaign", labelCol: "Campaign", valueCol: "Profit after ads",
          onClick: (r) => { location.hash = "#profit/" + encodeURIComponent(r.id); } });
      },
    };
    let cur = UI.store.get("aib-today-camps2") || "ledger";
    if (!views[cur]) cur = "ledger";
    const seg = K.seg([{ value: "ledger", label: "Table" }, { value: "bars", label: "Ranked" }], cur, (v) => { cur = v; UI.store.set("aib-today-camps2", v); views[v](); }, { small: true, label: "Campaign view" });
    const card = K.card({ id: "campaigns", title: "Campaigns", sub: camps.length ? `${losing}/${camps.length} losing` : null, span: 12, cls: "td-camps",
      help: "Biggest spend first. Click a row for the campaign's detail on Profit.",
      tools: [seg.el, h("a", { class: "lnk", href: "#profit" }, "Profit", html(ARROW))], body: box });
    if (!p && t.money_hidden) K.emptyState(box, { art: "calm", title: "Hidden by the owner", hint: "Campaign profit is private. Ads shows spend and ROAS." });
    else if (!camps.length) K.emptyState(box, { art: "chart", title: "No campaign spent in these days" });
    else views[cur]();
    return card;
  }

  /* ------------------------------------------------------------------ money on the table */
  function tableCard(imp) {
    const H = imp.headline || {}, total = +H.total_per_month || 0;
    const levers = (imp.levers || []).filter((l) => l.kind !== "learn" && (+l.per_month || 0) > 0).sort((a, b) => b.per_month - a.per_month).slice(0, 6);
    const body = h("div", { class: "td-tab" });
    body.append(K.stats([{ label: "A month", value: fmt.inr(total) }, { label: "Save", value: fmt.inr(H.save_per_month || 0) }, { label: "Grow", value: fmt.inr(H.grow_per_month || 0) }]));
    const chart = h("div", { class: "td-lev" });
    body.append(chart);
    if (levers.length) charts.bars(chart, levers.map((l) => ({ label: l.label, value: +l.per_month, title: l.detail || "", go: l.go })), { fmt: (v) => fmt.inr(v), label: "Money by lever",
      labelCol: "Lever", valueCol: "A month", onClick: (r) => { location.hash = r.go || "#actions"; } });
    else K.emptyState(chart, { art: "calm", title: "Nothing to fix right now" });
    return K.card({ id: "table", title: "Money on the table", span: 6, body,
      help: "What the agent's rules would save or add each month, from the last 30 days and a 12-month replay. Nothing moves without your yes." });
  }

  /* ------------------------------------------------------------------ the agent */
  function agentCard(ag, log, act, p) {
    const online = !!(ag && ag.ready), dry = !act || act.dry_run !== false;
    const live = p && p.campaigns ? p.campaigns.filter((c) => c.live).length : null;
    const items = (log && log.items ? log.items : []).slice(0, 6);
    const body = h("div", null,
      K.stats([{ label: "Mode", value: dry ? "Dry run" : "Live" }, { label: "Watching", value: live !== null ? `${live} live` : "—" },
        { label: "Next check", value: ag && ag.next_timer ? when(ag.next_timer) : "—" }, { label: "AI today", value: ag ? `${ag.ai_today || 0}/${ag.max_ai || 0}` : "—" }]),
      h("ol", { class: "td-moves" }, items.length ? items.map((x) => {
        const li = h("li", null, h("time", { class: "num" }, when(x.at)), h("b", null, KIND[x.kind] || String(x.kind || "")), h("span", null, String(x.title || "").replace(/\s+/g, " ")));
        if (x.detail) K.tip(li, x.detail);
        return li;
      }) : h("li", { class: "muted" }, "Nothing yet.")));
    return K.card({ id: "agent", title: "Agent", span: 6, body,
      tools: [h("span", { class: ["ag-st", online && "on"] }, h("i"), online ? (ag.running ? "Working" : "Online") : "Off"), h("a", { class: "lnk", href: "#log" }, "Log", html(ARROW))] });
  }

  /* ------------------------------------------------------------------ render */
  async function render(el, ctx) {
    K.skeleton(el, "dashboard");
    // Today picked in the date menu: the headline is today so far, read live from Meta (the warehouse holds whole days
    // only); the cards below show the last 30 whole days for context.
    const liveMode = ctx.range.preset === "today";
    const r = liveMode ? { from: dates.add(ctx.range.to, -29), to: ctx.range.to } : ctx.range;
    const [t, p, imp, act, ag, log, live] = await Promise.all([
      ctx.api(`/api/today?${qs(r)}`),
      ctx.api(`/api/profit?${qs(r)}`).catch(() => null),
      (ctx.impact ? ctx.impact() : ctx.api("/api/impact")).catch(() => null),
      ctx.api("/api/actions").catch(() => null),
      ctx.api("/api/agent").catch(() => null),
      ctx.api("/api/log?limit=12").catch(() => null),
      ctx.api("/api/today/live").catch(() => null),
    ]);
    el.replaceChildren();
    if (!t || !t.series || !t.series.length) {
      K.emptyState(el, { art: "chart", title: "No ad days in this range",
        action: { label: "Show last 30 days", onClick: () => { try { sessionStorage.setItem("aib-range-pick", "30d"); } catch (e) { /* private window */ } location.reload(); } } });
      return;
    }
    el.classList.add("td2");
    const L = liveState(t, ctx, live);
    let hd = null, liveTools = null;
    const drawHeader = () => { const n = header(t, act, imp, headerTools(L, drawHeader)); if (hd) hd.replaceWith(n); else el.append(n); hd = n; };
    if (liveMode) {
      liveTools = [headerTools(L, () => {})[0]];
      // read today once per tab when the last read is from an earlier day or over 30 minutes old (read only, about a minute)
      const s = live && live.fresh ? live.snapshot : null, old = !s || (Date.now() - new Date(s.as_of).getTime()) > 30 * 60e3;
      const key = "aib-live-auto-" + ((live && live.date) || "");
      let done = null; try { done = sessionStorage.getItem(key); } catch (e) { done = "1"; }
      if (old && !L.running() && !done) { try { sessionStorage.setItem(key, "1"); } catch (e) { /* private window */ } L.start({ quiet: true }); }
    } else drawHeader();
    K.layout(el, "today", [
      liveCard(t, L, liveTools),
      chartCard(t),
      waitCard(act, ctx),
      campaignsCard(p, t),
      imp && imp.headline ? tableCard(imp) : null,
      agentCard(ag, log, act, p),
    ]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "today", label: "Today", icon: ICON, render, dates: true, keywords: "home overview",
    about: "The account at a glance for the dates you pick: profit after ads, the trend, what waits for your yes, and how each campaign is doing." });
})();
