/* Log: every move the agent and the owner made, as the full tape. Answers "what has it been doing, and what was it worth?"
   1. Activity: one column per day, stacked by kind (grey ramp, named in the legend and on hover); click a day to read only it.
      Beside it the money the moves carried: proposed, approved, turned down, stopped by a rule.
   2. The ledger: time, the verb in bold mono, who, what, ticket and money; grouped by day. One timeline of the agent's
      runs and always-on ticks, proposals and checks, your decisions and the Ads screen's dry runs, data syncs, and the
      last 30 days of Meta's activity log (who changed what in Ads Manager: a person, or Meta itself).
      Filter by kind (chips), by who, by dates, or by typing. A row with detail opens in place.
   Reads GET /api/log?limit=&activity_days=30. Nothing here writes. */
(() => {
  "use strict";
  const { h, fmt, info, hover, tip } = window.UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1.2"/><circle cx="4" cy="12" r="1.2"/><circle cx="4" cy="18" r="1.2"/></svg>';
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  /* verb = the tape's word; g = the group it stacks in on the chart */
  const KIND = {
    sync: { v: "Pulled", w: "Data syncs", g: "data" }, daily_run: { v: "Ran", w: "Daily runs", g: "data" }, run: { v: "Ran", w: "Agent runs", g: "data" },
    tick: { v: "Woke", w: "Always-on ticks", g: "data" },
    check: { v: "Checked", w: "Rule checks", g: "check" }, proposal: { v: "Proposed", w: "Proposals", g: "propose" },
    approval: { v: "Approved", w: "Approved", g: "decide" }, rejection: { v: "Skipped", w: "Turned down", g: "decide" },
    executed: { v: "Done", w: "Sent to Meta or dry run", g: "act" }, outcome: { v: "Measured", w: "Outcomes", g: "act" },
    autonomy: { v: "Set", w: "Control", g: "set" }, rule: { v: "Rule", w: "Rules adopted", g: "set" }, cost_edit: { v: "Cost", w: "Cost edits", g: "set" },
    meta_change: { v: "Changed", w: "Ads Manager changes", g: "meta" },
  };
  const GROUPS = [
    { id: "data", w: "Pull and run", c: "var(--s3)" }, { id: "check", w: "Check", c: "var(--s4)" }, { id: "propose", w: "Propose", c: "var(--s6)" },
    { id: "decide", w: "Your call", c: "var(--text)" }, { id: "act", w: "Act and measure", c: "var(--s5)" }, { id: "set", w: "Settings", c: "var(--s2)" }];
  const WHO = { agent: "Agent", owner: "You", autonomy: "Auto", brand: "Ads Manager", meta: "Meta" };
  const whoName = (x) => (x.who === "brand" && x.actor ? String(x.actor).split(" ")[0] : WHO[x.who] || x.who || "—");
  const PAGE = 80;
  const KEY = "aib-log-kinds";
  const day = (at) => String(at || "").slice(0, 10);
  const hhmm = (at) => String(at || "").slice(11, 16);
  const verb = (k) => (KIND[k] ? KIND[k].v : String(k || "").replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase()));

  function render(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    el.classList.add("lg");
    window.UI.skeleton(el, ["big", "row", "row", "row", "row"]);
    return api("/api/log?limit=3000&activity_days=30").then((data) => draw(el, data), (e) => window.UI.empty(el, { title: "Could not load the log", hint: e.message, icon: "error" }));
  }

  function draw(el, data) {
    const every = data.items || [];
    if (!every.length) { window.UI.empty(el, { title: "No moves yet", hint: "The agent's pulls, checks and proposals show here after its first run." }); return; }
    let kinds = new Set();
    try { kinds = new Set(JSON.parse(window.UI.store.get(KEY) || "[]")); } catch (e) { kinds = new Set(); }
    let who = "all", shown = PAGE, q = "", pick = null, from = "", to = "";
    const all = every.filter((x) => x.kind !== "meta_change");   // the chart and the money: the agent's and your moves
    const changes = every.filter((x) => x.kind === "meta_change");
    const open = new Set();

    /* ------------------------------------------------------------ the hero: activity by day + the money */
    const M = data.money || {};
    const n = (k) => all.filter((x) => x.kind === k).length;
    const blocked = all.filter((x) => x.kind === "check" && x.status === "BLOCK").length;
    const days = [...new Set(all.map((x) => day(x.at)))].sort();
    const last = days[days.length - 1];
    const span = [];
    for (let d = window.UI.dates.add(last, -29); d <= last; d = window.UI.dates.add(d, 1)) span.push(d);
    const first = span.find((d) => d >= days[0]) || span[0];
    const cols = span.filter((d) => d >= first || span.length - span.indexOf(d) <= 14);   // at least two weeks, at most 30 days
    const byDay = new Map(cols.map((d) => [d, {}]));
    for (const x of all) { const b = byDay.get(day(x.at)); if (b) { const g = (KIND[x.kind] || { g: "data" }).g; b[g] = (b[g] || 0) + 1; } }
    const tot = (b) => Object.values(b).reduce((a, c) => a + c, 0);
    const peak = Math.max(1, ...[...byDay.values()].map(tot));
    const inSpan = cols.reduce((a, d) => a + tot(byDay.get(d)), 0);
    const activeDays = cols.filter((d) => tot(byDay.get(d)) > 0).length;
    const busiest = cols.reduce((a, d) => (tot(byDay.get(d)) > tot(byDay.get(a)) ? d : a), cols[0]);

    const chart = h("div", { class: "lg-cols", role: "group", "aria-label": "Moves per day, stacked by kind. Choose a day to read only it." });
    const tick = (d, i) => i === 0 || i === cols.length - 1 || (window.UI.dates.dow(d) === 0 && i >= 3 && i <= cols.length - 4);   // first, last and Sundays clear of them
    const colBtns = cols.map((d, i) => {
      const b = byDay.get(d), t = tot(b);
      const btn = h("button", { type: "button", class: ["lg-col", !t && "zero", window.UI.dates.dow(d) >= 5 && "we"], "aria-pressed": "false", disabled: !t || null,
        "aria-label": `${fmt.date(d)}: ${t} moves` },
        h("span", { class: "lg-stack", style: { height: ((t / peak) * 100).toFixed(1) + "%" } },
          GROUPS.filter((g) => b[g.id]).map((g) => h("i", { style: { flexGrow: String(b[g.id]), background: g.c } }))),
        h("span", { class: "lg-col-x num" }, tick(d, i) ? fmt.date(d).replace(" ", " ") : ""));
      if (t) hover(btn, () => tip.rows(`${fmt.weekday(d)} ${fmt.date(d)} · ${t} moves`, GROUPS.filter((g) => b[g.id]).map((g) => ({ value: String(b[g.id]), color: g.c, name: g.w }))));
      btn.addEventListener("click", () => { pick = pick === d ? null : d; shown = PAGE; paintCols(); paint(); });
      return btn;
    });
    chart.append(h("div", { class: "lg-grid", "aria-hidden": "true" }, h("span", { class: "num" }, String(peak)), h("span", { class: "num" }, String(Math.round(peak / 2))), h("span", { class: "num" }, "0")), h("div", { class: "lg-bars" }, colBtns));
    function paintCols() { colBtns.forEach((b, i) => b.setAttribute("aria-pressed", String(cols[i] === pick))); chart.classList.toggle("picked", !!pick); }
    const legend = h("ul", { class: "legend lg-legend", "aria-label": "Legend" }, GROUPS.filter((g) => cols.some((d) => byDay.get(d)[g.id])).map((g) => h("li", null, h("i", { class: "k box", style: { background: g.c } }), g.w)));

    const kcell = (label, v, cls, tipText, sub) => h("div", { class: ["lg-k", cls] }, h("span", { class: "lg-k-l" }, label, info(tipText)), h("b", { class: "num" }, v), h("small", { class: "num" }, sub));
    const take = `${inSpan} moves on ${activeDays} of ${cols.length} days, busiest ${fmt.date(busiest)}. ` +
      (M.proposed_per_month ? `${M.proposals_unique || n("proposal")} proposals worth ${fmt.inr(M.proposed_per_month)}/mo; ${n("approval") ? `${n("approval")} approved` : "none approved yet"}.` : `${n("proposal")} proposals.`);
    const hero = h("section", { class: "card lg-hero", "aria-label": "Activity" },
      h("div", { class: "lg-hero-l" },
        h("div", { class: "card-h" }, h("h2", null, "Activity", h("span", { class: "n num" }, `${cols.length} days`)), info("Every move per day, stacked by kind. Choose a day to read only that day in the ledger below; choose it again to clear."), h("span", { class: "grow" }), legend),
        h("p", { class: "lg-take" }, take),
        chart),
      h("div", { class: "lg-ks" },
        kcell("Proposed", fmt.inr(M.proposed_per_month || 0), M.proposed_per_month > 0 ? "pos" : "", "Gross profit a month at stake in the agent's proposals. A proposal made again in a later run counts once; different proposals can still overlap.", `/mo · ${M.proposals_unique || 0} ideas`),
        kcell("Approved", fmt.inr(M.approved_per_month || 0), M.approved_per_month > 0 ? "pos" : "", "Money at stake on the proposals you approved.", `/mo · ${n("approval")} yes`),
        kcell("Turned down", fmt.inr(M.rejected_per_month || 0), "", "Money at stake on the proposals you rejected, each with your reason.", `/mo · ${n("rejection")} no`),
        kcell("Stopped by rules", String(blocked), blocked ? "stop" : "", "Proposals the hard rules stopped before they reached you (a budget step over 20%, scaling while tracking is not clean).", "never reached you"),
        kcell("Ads Manager changes", String(changes.length), "", "Changes in Ads Manager over the last 30 days of Meta's activity log: by people on your team, by apps, or by Meta itself. They are in the ledger below, not in the chart.",
          `${changes.filter((x) => x.who === "brand").length} by people · ${changes.filter((x) => x.who === "meta").length} by Meta`)));

    /* ------------------------------------------------------------ filters */
    const chipsBox = h("div", { class: "lg-chips", role: "group", "aria-label": "Show kinds" });
    const whoBox = h("div", { class: "lg-who" });
    const search = h("input", { type: "search", class: "field lg-q", placeholder: "Find a move, reference or campaign", "aria-label": "Search the log" });
    const dFrom = h("input", { type: "date", class: "field lg-d", "aria-label": "From day", min: day(every[every.length - 1].at), max: day(every[0].at) });
    const dTo = h("input", { type: "date", class: "field lg-d", "aria-label": "To day", min: day(every[every.length - 1].at), max: day(every[0].at) });
    const onDates = () => { from = dFrom.value || ""; to = dTo.value || ""; shown = PAGE; paint(); };
    dFrom.addEventListener("change", onDates); dTo.addEventListener("change", onDates);
    const dates = h("div", { class: "lg-dates", role: "group", "aria-label": "Dates" }, dFrom, h("span", { class: "muted" }, "to"), dTo);
    let qt = 0;
    search.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { q = search.value.trim().toLowerCase(); shown = PAGE; paint(); }, 150); });
    const tbody = h("tbody");
    const count = h("span", { class: "lg-count num", "aria-live": "polite" });
    const more = h("div", { class: "lg-more" });

    function chips() {
      chipsBox.replaceChildren();
      const present = Object.keys(KIND).filter((k) => (data.counts || {})[k]);
      const allBtn = h("button", { type: "button", class: "lg-chip all", "aria-pressed": String(!kinds.size) }, "All", h("b", { class: "num" }, String(every.length)));
      allBtn.addEventListener("click", () => { kinds.clear(); save(); chips(); paint(); });
      chipsBox.append(allBtn);
      const byVerb = new Map();   // one chip per word: Ran covers daily runs and agent runs
      for (const k of present) byVerb.set(KIND[k].v, (byVerb.get(KIND[k].v) || []).concat(k));
      for (const [v, ks] of byVerb) {
        const on = ks.every((k) => kinds.has(k)), cnt = ks.reduce((a, k) => a + (data.counts[k] || 0), 0);
        const b = h("button", { type: "button", class: "lg-chip", "aria-pressed": String(on), title: ks.map((k) => KIND[k].w).join(" and ") }, v, h("b", { class: "num" }, String(cnt)));
        b.addEventListener("click", () => { ks.forEach((k) => (on ? kinds.delete(k) : kinds.add(k))); save(); chips(); paint(); });
        chipsBox.append(b);
      }
    }
    function save() { window.UI.store.set(KEY, JSON.stringify([...kinds])); }

    /* ------------------------------------------------------------ the ledger */
    function row(x) {
      const id = `${x.at}|${x.kind}|${x.title}`;
      const isOpen = open.has(id);
      const money = ok(x.money) && +x.money ? +x.money : null;
      const st = x.kind === "check" ? (x.status === "BLOCK" ? h("span", { class: "lg-st stop" }, "blocked") : h("span", { class: "lg-st" }, "pass"))
        : x.status === "FAIL" || x.status === "failed" || (+x.errors || 0) > 0 ? h("span", { class: "lg-st err" }, x.errors ? `${x.errors} errors` : "failed")
        : x.status === "dry_run" ? h("span", { class: "lg-st" }, "dry run") : null;
      const tr = h("tr", { class: ["lg-r", isOpen && "open", x.detail && "has"], tabindex: x.detail ? "0" : null, "aria-expanded": x.detail ? String(isOpen) : null },
        h("td", { class: "lg-t num" }, hhmm(x.at)),
        h("td", { class: "lg-v" }, h("b", null, verb(x.kind))),
        h("td", { class: "lg-w" }, h("span", { class: ["lg-who-t", "w-" + x.who], title: x.actor || WHO[x.who] || x.who }, whoName(x))),
        h("td", { class: "lg-ti" }, h("span", { class: "lg-title" }, String(x.title || "").replace(/\s+/g, " ")), st),
        h("td", { class: "lg-id num" }, x.ticket_id && /^T-/.test(x.ticket_id) ? x.ticket_id.replace(/^T-\d{4}-/, "") : ""),
        h("td", { class: ["n", "lg-m", "num", money !== null && (money >= 0 ? "pos-t" : "neg-t")] }, money !== null ? fmt.inr(money, { sign: true }) + "/mo" : ""));
      const toggle = () => { if (!x.detail) return; isOpen ? open.delete(id) : open.add(id); paint(); };
      tr.addEventListener("click", toggle);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
      const out = [tr];
      if (isOpen && x.detail) {
        out.push(h("tr", { class: "lg-det" }, h("td", { colspan: "2" }), h("td", { colspan: "4" },
          h("p", null, x.detail),
          x.skills && x.skills.length ? h("div", { class: "lg-tags" }, x.skills.map((sk) => h("span", { class: "pill line" }, sk))) : null,
          x.knobs ? h("div", { class: "lg-tags" }, Object.entries(x.knobs).map(([k, v]) => h("span", { class: "pill line num" }, `${k.split(".").pop().replace(/_/g, " ")} ${v}`))) : null,
          x.confidence ? h("div", { class: "lg-tags" }, h("span", { class: "pill line" }, `${x.confidence} confidence`)) : null)));
      }
      return out;
    }

    function paint() {
      const rows = every.filter((x) => (!kinds.size || kinds.has(x.kind)) && (who === "all" || x.who === who) && (!pick || day(x.at) === pick) &&
        (!from || day(x.at) >= from) && (!to || day(x.at) <= to) &&
        (!q || `${x.title} ${x.detail || ""} ${x.ticket_id || ""} ${x.actor || ""} ${verb(x.kind)}`.toLowerCase().includes(q)));
      count.textContent = (rows.length === every.length ? `${every.length} moves` : `${rows.length} of ${every.length}`) + (pick ? ` · ${fmt.date(pick)} only (choose the day again to clear)` : "");
      tbody.replaceChildren();
      more.replaceChildren();
      if (!rows.length) {
        tbody.append(h("tr", null, h("td", { colspan: "6", class: "lg-none" }, "No moves match these filters. ",
          h("button", { type: "button", class: "btn text sm", onclick: () => { kinds.clear(); save(); who = "all"; whoSeg.set("all"); q = ""; search.value = ""; pick = null; from = to = ""; dFrom.value = dTo.value = ""; paintCols(); chips(); paint(); } }, "Clear filters"))));
        return;
      }
      let cur = null;
      for (const x of rows.slice(0, shown)) {
        if (day(x.at) !== cur) {
          cur = day(x.at);
          const cnt = rows.filter((r) => day(r.at) === cur).length;
          tbody.append(h("tr", { class: "lg-day" }, h("th", { colspan: "6", scope: "rowgroup" }, h("span", null, `${fmt.weekday(cur)} ${fmt.date(cur, { year: cur.slice(0, 4) !== last.slice(0, 4) })}`), h("span", { class: "num" }, `${cnt} moves`))));
        }
        tbody.append(...row(x));
      }
      if (rows.length > shown) {
        const b = h("button", { type: "button", class: "btn line sm" }, `Show ${Math.min(PAGE, rows.length - shown)} more`, h("span", { class: "muted num" }, ` of ${rows.length - shown}`));
        b.addEventListener("click", () => { shown += PAGE; paint(); });
        more.append(b);
      }
    }

    const whoSeg = window.UI.charts.segmented(whoBox, [{ value: "all", label: "Everyone" }, { value: "agent", label: "Agent" }, { value: "owner", label: "You" }, { value: "autonomy", label: "Auto" },
      { value: "brand", label: "Ads Manager" }, { value: "meta", label: "Meta" }],
      who, (v) => { who = v; shown = PAGE; paint(); }, { small: true, label: "Who" });
    chips();
    const ledger = h("section", { class: "card lg-led", "aria-label": "Every move" },
      h("div", { class: "card-h" }, h("h2", null, "Every move"), count, h("span", { class: "grow" }), search, dates, whoBox),
      chipsBox,
      h("div", { class: "lg-tw" }, h("table", { class: "led lg-tbl" },
        h("thead", null, h("tr", null, h("th", { scope: "col" }, "Time"), h("th", { scope: "col" }, "Move"), h("th", { scope: "col", class: "lg-w" }, "Who"), h("th", { scope: "col" }, "What"),
          h("th", { scope: "col", class: "lg-id" }, "Reference"), h("th", { scope: "col", class: "n" }, "Money"))),
        tbody)),
      more);
    el.replaceChildren(hero, ledger);
    paint();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "log", label: "Log", icon: ICON, render });
})();
