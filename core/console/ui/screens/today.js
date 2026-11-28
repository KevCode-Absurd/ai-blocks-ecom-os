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
  function header(t, act, imp) {
    const k = t.kpis, c = t.change || {}, S = t.series || [], be = t.breakeven_roas, lab = S.map((d) => d.date);
    const pa = +k.profit_after_ads || 0, gap = ok(be) && ok(k.roas) && be ? k.roas / be - 1 : null;
    const waiting = act ? act.items.filter((a) => a.status === "waiting") : [];
    const onTable = imp && imp.headline ? +imp.headline.total_per_month || 0 : null;
    return K.takeaway({
      verdict: pa < 0 ? "bad" : gap !== null && gap < 0 ? "attention" : "good",
      status: gap === null ? (pa < 0 ? "Losing money" : "Making money") : gap < 0 ? `${Math.round(-gap * 100)}% below break-even` : `${Math.round(gap * 100)}% above break-even`,
      say: `${pa < 0 ? "Ads lost" : "Ads made"} ${fmt.inr(Math.abs(pa))} after costs in ${S.length} days.` + (gap !== null ? ` ${K.word("roas")} ${fmt.roas(k.roas, { exact: true })} against break-even ${fmt.roas(be, { exact: true })}.` : ""),
      notes: (t.alerts || []).map((a) => a.text).filter((x) => !/under break-even/i.test(x)),
      numbers: [
        { id: "td-pa", label: K.term("pa"), num: pa, fmt: (v) => fmt.inr(v, { sign: true }), delta: c.profit_after_ads, sub: `${fmt.inr(k.gross_profit)} GP`,
          spark: S.map(profitOf), labels: lab, help: "Gross profit minus ad spend, every campaign, these days. The delta compares the same number of days before." },
        { id: "td-roas", label: K.term("roas"), value: fmt.roas(k.roas, { exact: true }), delta: c.roas, sub: ok(be) ? `b/e ${fmt.roas(be, { exact: true })}` : null,
          spark: S.map((d) => d.roas), labels: lab, sparkFmt: (v) => fmt.roas(v, { exact: true }) },
        { id: "td-spend", label: K.term("spend"), num: k.spend, fmt: (v) => fmt.inr(v), delta: c.spend, good: "none", spark: S.map((d) => d.spend), labels: lab },
        { id: "td-orders", label: "Orders", num: k.purchases, fmt: fmt.num, delta: c.purchases, sub: t.store ? `${fmt.num(t.store.orders)} in store` : null, spark: S.map((d) => d.purchases), labels: lab },
        onTable !== null ? { id: "td-table", label: "On the table", value: fmt.inr(onTable), sub: "/mo", help: "What the agent's rules would save or add each month. Nothing moves without your yes." }
          : { id: "td-cpa", label: K.term("cpa"), value: fmt.inr(k.cpa), delta: c.cpa, good: "down" },
      ],
      action: waiting.length ? { label: `${waiting.length} to approve`, onClick: () => document.querySelector('[data-card="waiting"] .td-ap')?.focus() } : null,
    });
  }

  /* ------------------------------------------------------------------ by day: trend with a rolling average */
  function chartCard(t) {
    const S = t.series || [], be = t.breakeven_roas, bands = saleBands(S);
    const chart = h("div", { class: "td-big" });
    const views = {
      profit() {
        K.charts.trend(chart, S.map((d) => ({ x: d.date, y: profitOf(d) })), { window: 7, yFmt: (v) => fmt.inr(v, { sign: true }), name: "Profit after ads", height: 280, label: "Profit after ads by day with a 7-day average" });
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
    let cur = UI.store.get("aib-today-chart") || "profit";
    if (!views[cur]) cur = "profit";
    const seg = K.seg([{ value: "profit", label: "Profit" }, { value: "roas", label: K.word("roas") }, { value: "sales", label: "Sales vs spend" }, { value: "calendar", label: "Calendar" }], cur,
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
    if (!camps.length) K.emptyState(box, { art: "chart", title: "No campaign spent in these days" });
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
    const r = ctx.range;
    const [t, p, imp, act, ag, log] = await Promise.all([
      ctx.api(`/api/today?${qs(r)}`),
      ctx.api(`/api/profit?${qs(r)}`).catch(() => null),
      (ctx.impact ? ctx.impact() : ctx.api("/api/impact")).catch(() => null),
      ctx.api("/api/actions").catch(() => null),
      ctx.api("/api/agent").catch(() => null),
      ctx.api("/api/log?limit=12").catch(() => null),
    ]);
    el.replaceChildren();
    if (!t || !t.series || !t.series.length) {
      K.emptyState(el, { art: "chart", title: "No ad days in this range",
        action: { label: "Show last 30 days", onClick: () => { UI.store.set("aib-range", "30d"); location.reload(); } } });
      return;
    }
    el.classList.add("td2");
    el.append(header(t, act, imp));
    K.layout(el, "today", [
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
