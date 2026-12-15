/* Log: every move the agent and the owner made, as a Linear-style activity feed. Linear direction (28 Nov).
   Metric header: moves (sparkline per day), proposed and approved money a month, changes stopped by rules, Ads Manager
   changes. Cards the person can move or hide:
   1. Activity: one column per day, stacked by kind (greys, named in the legend and on hover); choose a day to read only it.
   2. By kind: a donut of the moves. 3. When: a weekday x time-of-day heatmap. 4. By who: ranked bars (choose one to filter).
   5. Every move: the feed, grouped by day: an avatar for who, "who verb what", status, reference, money, time. One
      timeline of the agent's runs and always-on ticks, proposals and checks, your decisions and dry runs, data syncs,
      and the last 30 days of Meta's activity log. Filter by kind (chips), by who, by dates, or by typing. A row with
      detail opens in place.
   Reads GET /api/log?limit=&activity_days=30. Nothing here writes. Styles: screens/log.css (prefix lg-). */
(() => {
  "use strict";
  const { h, fmt, hover, tip } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1.2"/><circle cx="4" cy="12" r="1.2"/><circle cx="4" cy="18" r="1.2"/></svg>';
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  /* v = the feed's verb; w = the kind's name; g = the group it stacks in on the chart */
  const KIND = {
    sync: { v: "pulled", w: "Data syncs", g: "data" }, daily_run: { v: "ran", w: "Daily runs", g: "data" }, run: { v: "ran", w: "Agent runs", g: "data" },
    tick: { v: "woke", w: "Always-on ticks", g: "data" },
    check: { v: "checked", w: "Rule checks", g: "check" }, proposal: { v: "proposed", w: "Proposals", g: "propose" },
    approval: { v: "approved", w: "Approved", g: "decide" }, rejection: { v: "turned down", w: "Turned down", g: "decide" },
    executed: { v: "did", w: "Sent to Meta or dry run", g: "act" }, outcome: { v: "measured", w: "Outcomes", g: "act" },
    autonomy: { v: "set", w: "Control", g: "set" }, rule: { v: "adopted", w: "Rules adopted", g: "set" }, cost_edit: { v: "edited", w: "Cost edits", g: "set" },
    meta_change: { v: "changed", w: "Ads Manager changes", g: "meta" },
  };
  const GROUPS = [
    { id: "data", w: "Pull and run", c: "var(--s3)" }, { id: "check", w: "Check", c: "var(--s4)" }, { id: "propose", w: "Propose", c: "var(--s6)" },
    { id: "decide", w: "Your call", c: "var(--c1)" }, { id: "act", w: "Act and measure", c: "var(--s5)" }, { id: "set", w: "Settings", c: "var(--s2)" }];
  const WHO = { agent: "Agent", owner: "You", autonomy: "Auto", brand: "Ads Manager", meta: "Meta" };
  const whoName = (x) => (x.who === "brand" && x.actor ? String(x.actor).split(" ")[0] : WHO[x.who] || x.who || "—");
  const PAGE = 80;
  const KEY = "aib-log-kinds";
  const day = (at) => String(at || "").slice(0, 10);
  const hhmm = (at) => String(at || "").slice(11, 16);
  const verb = (k) => (KIND[k] ? KIND[k].v : String(k || "").replace(/_/g, " "));
  const cap = (t) => String(t).charAt(0).toUpperCase() + String(t).slice(1);
  const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  function render(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    el.classList.add("lg");
    K.skeleton(el, "dashboard");
    return api("/api/log?limit=3000&activity_days=30").then((data) => draw(el, data), (e) => K.emptyState(el, { art: "search", title: "Could not load the log: " + e.message }));
  }

  function draw(el, data) {
    const every = data.items || [];
    if (!every.length) { K.emptyState(el, { art: "inbox", title: "No moves yet", action: { label: "Open Traces", href: "#traces" } }); return; }
    let kinds = new Set();
    try { kinds = new Set(JSON.parse(window.UI.store.get(KEY) || "[]")); } catch (e) { kinds = new Set(); }
    let who = "all", shown = PAGE, q = "", pick = null, from = "", to = "";
    const all = every.filter((x) => x.kind !== "meta_change");   // the chart and the money: the agent's and your moves
    const changes = every.filter((x) => x.kind === "meta_change");
    const open = new Set();

    /* ------------------------------------------------------------ numbers */
    const M = data.money || {};
    const n = (k) => all.filter((x) => x.kind === k).length;
    const blocked = all.filter((x) => x.kind === "check" && x.status === "BLOCK").length;
    const days = [...new Set(all.map((x) => day(x.at)))].sort();
    const last = days[days.length - 1] || day(every[0].at);
    const span = [];
    for (let d = window.UI.dates.add(last, -29); d <= last; d = window.UI.dates.add(d, 1)) span.push(d);
    const first = span.find((d) => d >= (days[0] || last)) || span[0];
    const cols = span.filter((d) => d >= first || span.length - span.indexOf(d) <= 14);   // at least two weeks, at most 30 days
    const byDay = new Map(cols.map((d) => [d, {}]));
    for (const x of all) { const b = byDay.get(day(x.at)); if (b) { const g = (KIND[x.kind] || { g: "data" }).g; b[g] = (b[g] || 0) + 1; } }
    const tot = (b) => Object.values(b).reduce((a, c) => a + c, 0);
    const peak = Math.max(1, ...[...byDay.values()].map(tot));
    const inSpan = cols.reduce((a, d) => a + tot(byDay.get(d)), 0);
    const activeDays = cols.filter((d) => tot(byDay.get(d)) > 0).length;

    el.replaceChildren(K.takeaway({
      verdict: "neutral",
      status: `${activeDays} of ${cols.length} days active`,
      numbers: [
        { id: "lg-moves", label: "Moves", num: inSpan, fmt: fmt.num, sub: `${cols.length} days`, spark: cols.map((d) => tot(byDay.get(d))), labels: cols,
          help: "Every move the agent and you made: runs, rule checks, proposals, decisions and settings." },
        { id: "lg-prop", label: "Proposed", value: fmt.inr(M.proposed_per_month || 0), sub: `/mo · ${M.proposals_unique || n("proposal")} ideas`,
          help: "Gross profit a month at stake in the agent's proposals. A proposal made again in a later run counts once; different proposals can still overlap." },
        { id: "lg-appr", label: "Approved", value: fmt.inr(M.approved_per_month || 0), sub: `/mo · ${n("approval")} yes · ${n("rejection")} no`,
          help: `Money at stake on the proposals you approved. Turned down: ${fmt.inr(M.rejected_per_month || 0)}/mo.` },
        { id: "lg-stop", label: "Stopped by rules", num: blocked, fmt: fmt.num, sub: "never reached you",
          help: "Proposals the hard rules stopped before they reached you (a budget step over 20%, scaling while tracking is not clean)." },
        { id: "lg-meta", label: "Ads Manager changes", num: changes.length, fmt: fmt.num, sub: `${changes.filter((x) => x.who === "brand").length} people · ${changes.filter((x) => x.who === "meta").length} Meta`,
          help: "Ads Manager changes in the last 30 days: by your team, apps or Meta. In the feed, not the chart." },
      ],
    }));

    /* ------------------------------------------------------------ 1. activity by day (choose a day) */
    const chart = h("div", { class: "lg-cols", role: "group", "aria-label": "Moves per day, stacked by kind. Choose a day to read only it." });
    const tickAt = (d, i) => i === 0 || i === cols.length - 1 || (window.UI.dates.dow(d) === 0 && i >= 3 && i <= cols.length - 4);
    const colBtns = cols.map((d, i) => {
      const b = byDay.get(d), t = tot(b);
      const btn = h("button", { type: "button", class: ["lg-col", !t && "zero"], "aria-pressed": "false", disabled: !t || null, "aria-label": `${fmt.date(d)}: ${t} moves` },
        h("span", { class: "lg-stack", style: { height: ((t / peak) * 100).toFixed(1) + "%" } },
          GROUPS.filter((g) => b[g.id]).map((g) => h("i", { style: { flexGrow: String(b[g.id]), background: g.c } }))),
        h("span", { class: "lg-col-x num" }, tickAt(d, i) ? fmt.date(d) : ""));
      if (t) hover(btn, () => tip.rows(`${fmt.weekday(d)} ${fmt.date(d)} · ${t} moves`, GROUPS.filter((g) => b[g.id]).map((g) => ({ value: String(b[g.id]), color: g.c, name: g.w }))));
      btn.addEventListener("click", () => { pick = pick === d ? null : d; shown = PAGE; paintCols(); paint(); });
      return btn;
    });
    chart.append(h("div", { class: "lg-grid", "aria-hidden": "true" }, h("span", { class: "num" }, String(peak)), h("span", { class: "num" }, String(Math.round(peak / 2))), h("span", { class: "num" }, "0")), h("div", { class: "lg-bars" }, colBtns));
    function paintCols() { colBtns.forEach((b, i) => b.setAttribute("aria-pressed", String(cols[i] === pick))); chart.classList.toggle("picked", !!pick); }
    const legend = h("ul", { class: "legend lg-legend", "aria-label": "Legend" }, GROUPS.filter((g) => cols.some((d) => byDay.get(d)[g.id])).map((g) => h("li", null, h("i", { class: "k box", style: { background: g.c } }), g.w)));

    /* ------------------------------------------------------------ 2-4. by kind, when, by who */
    const kindBox = h("div");
    K.charts.donut(kindBox, GROUPS.map((g) => ({ name: g.w, value: all.filter((x) => (KIND[x.kind] || { g: "data" }).g === g.id).length, color: g.c })),
      { center: fmt.num(all.length), sub: "moves", size: 132, label: "Moves by kind" });
    const heat = h("div");
    const hours = [0, 3, 6, 9, 12, 15, 18, 21];
    const grid = DOW.map(() => hours.map(() => 0));
    for (const x of all) {
      const d = day(x.at), hh = +String(x.at || "").slice(11, 13);
      if (!d || !Number.isFinite(hh)) continue;
      const dw = (window.UI.dates.dow(d) + 6) % 7;   // dates.dow: 0 = Sunday
      grid[dw][Math.min(7, Math.floor(hh / 3))]++;
    }
    K.charts.heatmap(heat, { rows: DOW, cols: hours.map((x) => `${String(x).padStart(2, "0")}h`), values: grid.map((r) => r.map((v) => v || null)) },
      { fmt: (v) => `${v} moves`, rowLabel: "Day", name: "moves", label: "Moves by weekday and time of day", low: "few", high: "many" });
    const whoBox = h("div");
    const whoCount = {};
    for (const x of every) whoCount[x.who] = (whoCount[x.who] || 0) + 1;

    /* ------------------------------------------------------------ 5. the feed */
    const chipsBox = h("span", { class: "lg-chips", role: "group", "aria-label": "Show kinds", style: { margin: 0 } });
    const search = h("input", { type: "search", class: "field lg-q", placeholder: "Find a move, reference or campaign", "aria-label": "Search the log" });
    const dFrom = h("input", { type: "date", class: "field lg-d", "aria-label": "From day", min: day(every[every.length - 1].at), max: day(every[0].at) });
    const dTo = h("input", { type: "date", class: "field lg-d", "aria-label": "To day", min: day(every[every.length - 1].at), max: day(every[0].at) });
    const onDates = () => { from = dFrom.value || ""; to = dTo.value || ""; shown = PAGE; paint(); };
    dFrom.addEventListener("change", onDates); dTo.addEventListener("change", onDates);
    let qt = 0;
    search.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { q = search.value.trim().toLowerCase(); shown = PAGE; paint(); }, 150); });
    const feed = h("div", { class: "lg-feed" });
    const count = h("span", { class: "k-sub num", "aria-live": "polite" });
    const more = h("div", { class: "lg-more" });

    // PRD 26: kinds are a "+ Kind" dropdown that adds a chip (click the chip to drop it), not a row of pill buttons.
    // Several kinds can still be on at once.
    function chips() {
      chipsBox.replaceChildren();
      const present = Object.keys(KIND).filter((k) => (data.counts || {})[k]);
      const byVerb = new Map();   // one entry per word: "ran" covers daily runs and agent runs
      for (const k of present) byVerb.set(KIND[k].v, (byVerb.get(KIND[k].v) || []).concat(k));
      const off = [];
      for (const [v, ks] of byVerb) {
        const on = ks.every((k) => kinds.has(k)), cnt = ks.reduce((a, k) => a + (data.counts[k] || 0), 0);
        if (!on) { off.push([v, ks, cnt]); continue; }
        const b = h("button", { type: "button", class: "lg-chip", "aria-pressed": "true", "aria-label": `Stop showing only ${v}` }, cap(v), h("b", { class: "num" }, String(cnt)), h("span", { "aria-hidden": "true" }, "×"));
        K.tip(b, ks.map((k) => KIND[k].w).join(" and "));
        b.addEventListener("click", () => { ks.forEach((k) => kinds.delete(k)); save(); chips(); paint(); });
        chipsBox.append(b);
      }
      if (off.length) {
        const sel = h("select", { class: "field lg-kind", "aria-label": "Show only a kind" },
          h("option", { value: "" }, kinds.size ? "+ Kind" : `All kinds (${every.length})`),
          off.map(([v, , cnt], i) => h("option", { value: String(i) }, `${cap(v)} (${cnt})`)));
        sel.addEventListener("change", () => { const o = off[+sel.value]; if (!sel.value || !o) return; o[1].forEach((k) => kinds.add(k)); save(); chips(); paint(); });
        chipsBox.prepend(sel);
      }
    }
    function save() { window.UI.store.set(KEY, JSON.stringify([...kinds])); }

    function row(x) {
      const id = `${x.at}|${x.kind}|${x.title}`;
      const isOpen = open.has(id);
      const money = ok(x.money) && +x.money ? +x.money : null;
      const st = x.kind === "check" ? (x.status === "BLOCK" ? h("span", { class: "lg-st stop" }, h("i"), "blocked") : null)
        : x.status === "FAIL" || x.status === "failed" || (+x.errors || 0) > 0 ? h("span", { class: "lg-st err" }, h("i"), x.errors ? `${x.errors} errors` : "failed")
        : x.status === "dry_run" ? h("span", { class: "lg-st" }, "dry run") : null;
      const name = whoName(x);
      const r = h("div", { class: ["lg-r", isOpen && "open", x.detail && "has"], role: "listitem", tabindex: x.detail ? "0" : null, "aria-expanded": x.detail ? String(isOpen) : null },
        h("span", { class: ["lg-av", "w-" + x.who], "aria-hidden": "true" }, name.charAt(0).toUpperCase()),
        h("span", { class: "lg-tx" }, h("b", { title: x.actor || WHO[x.who] || x.who }, name), h("span", { class: "lg-vb" }, verb(x.kind)),
          h("span", { class: "lg-title" }, String(x.title || "").replace(/\s+/g, " ")), st),
        h("span", { class: "lg-id num" }, x.ticket_id && /^T-/.test(x.ticket_id) ? x.ticket_id.replace(/^T-\d{4}-/, "") : ""),
        h("span", { class: "lg-m num" }, money !== null ? fmt.inr(money, { sign: true }) + "/mo" : ""),
        h("time", { class: "lg-t num" }, hhmm(x.at)));
      const toggle = () => { if (!x.detail) return; isOpen ? open.delete(id) : open.add(id); paint(); };
      r.addEventListener("click", toggle);
      r.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
      const out = [r];
      if (isOpen && x.detail) {
        out.push(h("div", { class: "lg-det" },
          h("div", null, x.detail),
          x.skills && x.skills.length ? h("div", { class: "lg-tags" }, x.skills.map((sk) => h("span", { class: "pill line" }, sk))) : null,
          x.knobs ? h("div", { class: "lg-tags" }, Object.entries(x.knobs).map(([k, v]) => h("span", { class: "pill line num" }, `${k.split(".").pop().replace(/_/g, " ")} ${v}`))) : null,
          x.confidence ? h("div", { class: "lg-tags" }, h("span", { class: "pill line" }, `${x.confidence} confidence`)) : null));
      }
      return out;
    }
    function paint() {
      const rows = every.filter((x) => (!kinds.size || kinds.has(x.kind)) && (who === "all" || x.who === who) && (!pick || day(x.at) === pick) &&
        (!from || day(x.at) >= from) && (!to || day(x.at) <= to) &&
        (!q || `${x.title} ${x.detail || ""} ${x.ticket_id || ""} ${x.actor || ""} ${verb(x.kind)}`.toLowerCase().includes(q)));
      count.textContent = (rows.length === every.length ? String(every.length) : `${rows.length} of ${every.length}`) + (pick ? ` · ${fmt.date(pick)}` : "");
      feed.replaceChildren();
      more.replaceChildren();
      if (!rows.length) { K.emptyState(feed, { art: "search", title: "No moves match", action: { label: "Clear filters", onClick: clear } }); return; }
      let cur = null, list = null;
      for (const x of rows.slice(0, shown)) {
        if (day(x.at) !== cur) {
          cur = day(x.at);
          const cnt = rows.filter((r) => day(r.at) === cur).length;
          feed.append(h("h3", { class: "lg-day" }, `${fmt.weekday(cur)} ${fmt.date(cur, { year: cur.slice(0, 4) !== last.slice(0, 4) })}`, h("span", { class: "num" }, String(cnt))));
          list = h("div", { class: "lg-list", role: "list" });
          feed.append(list);
        }
        list.append(...row(x));
      }
      if (rows.length > shown) {
        const b = h("button", { type: "button", class: "btn line sm" }, `Show ${Math.min(PAGE, rows.length - shown)} more`, h("span", { class: "muted num" }, ` of ${rows.length - shown}`));
        b.addEventListener("click", () => { shown += PAGE; paint(); });
        more.append(b);
      }
    }

    const whoSeg = K.seg([{ value: "all", label: "Everyone" }, { value: "agent", label: "Agent" }, { value: "owner", label: "You" }, { value: "autonomy", label: "Auto" },
      { value: "brand", label: "Ads Manager" }, { value: "meta", label: "Meta" }], who, (v) => { who = v; shown = PAGE; paint(); }, { small: true, label: "Who" });
    function clear() { kinds.clear(); save(); who = "all"; whoSeg.set("all"); q = ""; search.value = ""; pick = null; from = to = ""; dFrom.value = dTo.value = ""; paintCols(); chips(); paint(); }
    chips();
    const feedCard = K.card({ id: "feed", title: "Every move", span: 12, cls: "lg-led", tools: [whoSeg.el],
      help: "Newest first, grouped by day. Choose a row to open its detail.",
      body: h("div", null, h("div", { class: "lg-frow" }, chipsBox, search, h("div", { class: "lg-dates", role: "group", "aria-label": "Dates" }, dFrom, h("span", { class: "muted" }, "to"), dTo)), feed, more) });
    feedCard.querySelector(".card-h h2").after(count);
    window.UI.charts.bars(whoBox, Object.entries(whoCount).map(([k, v]) => ({ label: WHO[k] || k, value: v, id: k })), { sort: true, label: "Moves by who", labelCol: "Who", valueCol: "Moves",
      onClick: (x) => { who = who === x.id ? "all" : x.id; whoSeg.set(who); shown = PAGE; paint(); feedCard.scrollIntoView({ behavior: "smooth", block: "start" }); } });
    paint();

    K.layout(el, "log", [
      K.card({ id: "activity", title: "Activity", span: 8, hero: true, sub: `${cols.length} days`, tools: [legend], body: chart,
        help: "Moves per day, by kind. Choose a day to filter the feed." }),
      K.card({ id: "kinds", title: "By kind", span: 4, body: kindBox, help: "The agent's and your moves in these days, by kind." }),
      K.card({ id: "when", title: "When", span: 8, body: heat, help: "Moves by weekday and three-hour slot of the day. Darker is more." }),
      K.card({ id: "who", title: "By who", span: 4, body: whoBox, help: "Every move by who made it, Ads Manager changes included. Choose a bar to filter the feed." }),
      feedCard,
    ]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "log", label: "Log", icon: ICON, render, keywords: "activity tape ledger",
    about: "Every move the agent and you made, plus Ads Manager changes, in one feed." });
})();
