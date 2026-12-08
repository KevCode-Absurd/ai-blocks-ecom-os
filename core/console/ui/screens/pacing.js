/* Pacing: is the month's spend (and sales) on track, and what each coming sale needs, day by day (Linear direction, 28 Nov).
   Metric header (spend to date, projected month-end vs target, needed a day, sales to date, profit after ads), then cards
   the person can move or hide:
   1. Spend pace: cumulative spend against the weighted pace line to the target, with the projection to month-end and a
      ±1 sd band around it (the band widens with the days left). Table toggle.
   2. Month-end vs target: bullet charts for spend and sales (projected vs target).
   3. Weekday weights: the brand's own weekday pattern as bars, the sale-day weight beside it.
   4. Sales pace (same chart, smaller) and the alert with the pace proposal (dry run, never sent).
   5. Sale playbooks: a Gantt timeline of every coming sale's phases (shade = budget step), then each playbook's dated
      steps, rules and phase budgets in a fold; the templates the brand can pick.
   Reads GET /api/pacing. Writes POST /api/pacing/propose and /api/pacing/playbook (editor). Styles: screens/pacing.css (pc-). */
(() => {
  "use strict";
  const { h, fmt, dates } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20 20 4"/><path d="M4 20h16"/><path d="M4 20V4"/><circle cx="14" cy="10" r="1.5"/></svg>';
  const S = (tag, attrs, ...kids) => h("svg:" + tag, attrs, ...kids);
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const STATE = { over: ["Over pace", "attention"], under: ["Under pace", "attention"], on_pace: ["On pace", "good"], none: ["No target", "neutral"] };
  const MON = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const monthName = (m) => { const [y, mm] = String(m).split("-").map(Number); return MON[mm - 1] + " " + y; };
  const KIND = { budget: "Budget", creative: "Creative", offer: "Offer", check: "Check" };
  const WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const PHASE = { prep: "Prep", warm_up: "Warm-up", launch: "Launch", peak: "Peak", last_chance: "Last chance", cool_down: "Cool-down" };

  function render(el, ctx) {
    el.classList.add("pc-scr");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/pacing").then((d) => draw(el, d, ctx),
      (e) => K.emptyState(el, { art: "chart", title: "Could not read the pace", action: { label: "Try again", onClick: () => render(el, ctx) } }));
  }

  /* ------------------------------------------------------------------ the metric header */
  function header(d, ctx) {
    const sp = d.spend || {}, rv = d.revenue || {}, pf = d.profit || null, st = STATE[sp.state] || STATE.none;
    const days = sp.days || [];
    const lab = days.filter((r) => ok(r.actual)).map((r) => r.date);
    const rvDays = rv.days || [];
    const rvLab = rvDays.filter((r) => ok(r.actual)).map((r) => r.date);
    const status = ok(sp.gap_pct) && sp.state !== "on_pace" ? `${Math.round(Math.abs(sp.gap_pct) * 100)}% ${sp.gap_pct < 0 ? "under" : "over"} target` : st[0];
    const proposals = d.proposals || [];
    const playbooks = d.playbooks || [];
    const remBudget = ok(sp.target) && ok(sp.to_date) ? +sp.target - +sp.to_date : null;
    const totalDays = (ok(sp.days_done) ? +sp.days_done : 0) + (ok(sp.days_left) ? +sp.days_left : 0);
    const catalog = [
      { id: "to_date", name: "Spend to date", group: "Spend", note: "Month-to-date ad spend against target",
        make: () => ({ id: "pc-to", label: `${K.word("spend")} to date`, num: sp.to_date, fmt: (v) => fmt.inr(v), sub: ok(sp.target) ? `of ${fmt.inr(sp.target)}` : null,
          spark: days.filter((r) => ok(r.actual)).map((r) => r.cum_actual), labels: lab,
          help: `${K.word("spend")} this month so far, against the month's target. ${d.targets && d.targets.source ? "Target: " + d.targets.source + "." : ""}` }) },
      { id: "projected", name: "Projected spend", group: "Spend", note: "Month-end spend at the last 7 days' rate",
        make: () => ({ id: "pc-proj", label: "Projected", num: sp.projected, fmt: (v) => fmt.inr(v), delta: sp.gap_pct, good: "none", deltaTitle: "vs the month's target",
          sub: "month-end", help: "Where the month lands at the last 7 days' rate. The arrow compares it with the target." }) },
      { id: "need_day", name: "Needed a day", group: "Pace", note: "Daily spend needed over remaining days to hit target",
        make: () => ({ id: "pc-need", label: "Needed a day", value: ok(sp.need_day) ? fmt.inr(sp.need_day) : "—", sub: ok(sp.run_rate_day) ? `now ${fmt.inr(sp.run_rate_day)}` : null,
          help: `What each of the ${sp.days_left || 0} days left would have to spend to land on the target.` }) },
      { id: "revenue", name: "Store sales", group: "Sales", note: "Month-to-date store sales vs target",
        make: () => ({ id: "pc-rev", label: "Store sales", num: rv.to_date, fmt: (v) => fmt.inr(v), delta: rv.gap_pct, deltaTitle: "projected vs the sales target",
          sub: ok(rv.target) ? `of ${fmt.inr(rv.target)}` : null, spark: rvDays.filter((r) => ok(r.actual)).map((r) => r.cum_actual), labels: rvLab }) },
      { id: "profit", name: "Profit after ads", group: "Profit", note: "Month-to-date gross profit minus ad spend",
        make: () => (pf ? { id: "pc-pf", label: "Profit after ads", num: pf.to_date, fmt: (v) => fmt.inr(v, { sign: true }), sub: ok(pf.projected) ? `${fmt.inr(pf.projected, { sign: true })} proj.` : null,
          help: ok(pf.target) ? `Gross profit after ad spend, against ${fmt.inr(pf.target)}.` : "Gross profit after ad spend so far. Set a profit target in inputs/pacing.yaml to pace it." } : null) },
      { id: "remaining", name: "Remaining budget", group: "Budget", note: "Month spend target minus spend to date",
        make: () => (remBudget !== null ? { id: "pc-rem", label: "Remaining budget", num: remBudget, fmt: (v) => fmt.inr(v), sub: remBudget < 0 ? "over target" : ok(sp.days_left) ? `${sp.days_left}d left` : null,
          help: "Spend target minus spend to date. Negative means spend has already passed the month's target." } : null) },
      { id: "run_rate", name: "Daily run rate", group: "Pace", note: "Current average daily spend (last 7 days)",
        make: () => (ok(sp.run_rate_day) ? { id: "pc-run", label: "Daily run rate", num: sp.run_rate_day, fmt: (v) => fmt.inr(v), sub: ok(sp.need_day) ? `need ${fmt.inr(sp.need_day)}/d` : "last 7d avg",
          help: "Average daily ad spend over the last 7 days, used to project month-end." } : null) },
      { id: "spend_pct", name: "Budget spent %", group: "Budget", note: "Share of the monthly spend target used so far",
        make: () => (ok(sp.to_date) && ok(sp.target) && +sp.target > 0 ? { id: "pc-spct", label: "Budget spent", value: fmt.pct(+sp.to_date / +sp.target),
          sub: totalDays ? `${sp.days_done ?? 0}/${totalDays} days` : null,
          help: "Spend to date ÷ monthly spend target." } : null) },
      { id: "proj_rev", name: "Projected sales", group: "Sales", note: "Projected month-end store sales vs target",
        make: () => (ok(rv.projected) ? { id: "pc-prv", label: "Projected sales", num: rv.projected, fmt: (v) => fmt.inr(v), delta: rv.gap_pct, deltaTitle: "vs the sales target",
          sub: ok(rv.target) ? `target ${fmt.inr(rv.target)}` : "month-end",
          help: "Where store sales land at month-end at the current pace." } : null) },
      { id: "proj_pf", name: "Projected profit", group: "Profit", note: "Projected month-end profit after ads",
        make: () => (pf && ok(pf.projected) ? { id: "pc-ppf", label: "Projected profit", num: pf.projected, fmt: (v) => fmt.inr(v, { sign: true }),
          sub: ok(pf.target) ? `target ${fmt.inr(pf.target)}` : "month-end",
          help: "Projected gross profit after ad spend by month-end." } : null) },
      { id: "mtd_mer", name: "MTD MER", group: "Efficiency", note: "Month-to-date store sales ÷ ad spend",
        make: () => (ok(rv.to_date) && ok(sp.to_date) && +sp.to_date > 0 ? { id: "pc-mer", label: K.term("mer"), value: fmt.roas(+rv.to_date / +sp.to_date, { exact: true }),
          sub: ok(rv.projected) && ok(sp.projected) && +sp.projected > 0 ? `${fmt.roas(+rv.projected / +sp.projected, { exact: true })} proj.` : "month to date",
          help: "Month-to-date store sales ÷ month-to-date ad spend." } : null) },
      { id: "days_left", name: "Days left", group: "Calendar", note: "Remaining days in the current pacing month",
        make: () => (ok(sp.days_left) ? { id: "pc-days", label: "Days left", num: sp.days_left, fmt: fmt.num,
          sub: `${sp.days_done ?? 0} done${sp.weights && sp.weights.sale_days_this_month ? ` · ${sp.weights.sale_days_this_month} sale` : ""}`,
          help: "Days remaining in the month, alongside days elapsed and scheduled sale days." } : null) },
      { id: "proposals", name: "Pacing proposals", group: "Actions", note: "Open pacing and sale-playbook tickets ready to save",
        make: () => ({ id: "pc-props", label: "Proposals", num: proposals.length, fmt: fmt.num,
          sub: playbooks.length ? `${playbooks.length} upcoming sale${playbooks.length === 1 ? "" : "s"}` : "dry run",
          help: "Budget pacing and sale-playbook proposals ready to save as tickets." }) },
    ];
    return K.takeaway({
      verdict: st[1], status,
      say: [d.takeaway, d.alert && d.alert.kind !== "on_pace" ? d.alert.text : null].filter(Boolean).join(" "),
      metricsKey: "pacing",
      defaults: ["to_date", "projected", "need_day", "revenue", "profit"],
      max: 10,
      catalog,
      action: proposals.length ? { label: "Save as tickets", onClick: () => saveTickets(ctx) } : null,
      more: { title: "How the pace is worked out", body: (b) => b.append(
        h("section", { class: "dr-sec" }, h("h3", null, "Method"), h("p", null, d.method || "")),
        h("section", { class: "dr-sec" }, h("h3", null, "Target"), h("p", null, (d.targets && d.targets.source) || "Not set.")),
        h("section", { class: "dr-sec" }, h("h3", null, "Data"), h("p", null, `To ${fmt.date(d.as_of, { year: true })}.`))) },
    });
  }

  async function saveTickets(ctx) {
    try { const r = await ctx.api("/api/pacing/propose", { method: "POST", body: {} }); K.toast(`${r.saved} proposals saved to ${r.file}. Dry run: nothing goes to Meta.`, "ok"); }
    catch (e) { K.toast(e.message, "err"); }
  }

  /* ------------------------------------------------------------------ the pace chart: to date, pace, projection with a band */
  /** daily sd of the last 14 actual days: the projection band is ±sd × √(days ahead) */
  function bandOf(p) {
    const act = (p.days || []).filter((r) => ok(r.actual)).map((r) => +r.actual).slice(-14);
    if (act.length < 3) return () => 0;
    const m = act.reduce((a, x) => a + x, 0) / act.length;
    const sd = Math.sqrt(act.reduce((a, x) => a + (x - m) ** 2, 0) / (act.length - 1));
    const last = (p.days || []).reduce((a, r, i) => (ok(r.actual) ? i : a), -1);
    return (i) => (i > last ? sd * Math.sqrt(i - last) : 0);
  }
  function paceChart(p, label, height) {
    const el = h("div", { class: "chart k-chart pc-chart" });
    const days = p.days || [];
    const band = bandOf(p);
    const body = h("div", { class: "pc-cb", role: "img", "aria-label": label });
    const legend = h("ul", { class: "legend", "aria-label": "Legend" },
      h("li", null, h("i", { class: "k", style: { background: "var(--c1)" } }), "To date"),
      h("li", null, h("i", { class: "k pc-k-dash" }), "Pace"),
      h("li", null, h("i", { class: "k pc-k-dot" }), "Projected"),
      h("li", null, h("i", { class: "k band" }), "±1 sd"));
    const tableBtn = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
    let tv = null;
    tableBtn.addEventListener("click", () => {
      const on = tableBtn.getAttribute("aria-pressed") !== "true";
      tableBtn.setAttribute("aria-pressed", String(on));
      body.hidden = on;
      if (on) {
        tv = h("div", { class: "tview" }, h("table", { class: "t" },
          h("thead", null, h("tr", null, ["Day", "Weight", "Day's pace", "Actual", "To date", "Pace to date", "Projected"].map((c, i) => h("th", { scope: "col", class: i ? "n" : null }, c)))),
          h("tbody", null, days.map((r) => h("tr", null, h("td", null, `${fmt.weekday(r.date)} ${fmt.date(r.date)}`), h("td", { class: "n" }, (+r.weight).toFixed(2)),
            [r.pace_day, r.actual, r.cum_actual, r.pace, r.cum_projected].map((v) => h("td", { class: "n" }, ok(v) ? fmt.inr(v) : "—")))))));
        el.append(tv);
      } else if (tv) { tv.remove(); tv = null; }
    });
    el.append(h("div", { class: "chart-top" }, legend, tableBtn), body);
    function paint() {
      body.replaceChildren();
      if (!days.length) { body.append(h("p", { class: "muted" }, "No days this month yet.")); return; }
      const W = Math.max(280, body.clientWidth || 720), H = height;
      const vals = days.flatMap((r, i) => [r.pace, r.cum_actual, ok(r.cum_projected) ? +r.cum_projected + band(i) : null]).filter(ok).map(Number).concat(ok(p.target) ? [+p.target] : []);
      const tk = window.UI.charts.ticks(0, Math.max(1, ...vals), 4);
      const hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => fmt.inr(v).length)) * 6.6 + 10, mr = 12, mt = 12, mb = 26;
      const n = days.length, X = (i) => ml + (i / Math.max(1, n - 1)) * (W - ml - mr), Y = (v) => mt + (1 - v / hi) * (H - mt - mb);
      const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, tabindex: "0" });
      const ax = S("g", { class: "axis" });
      for (const v of tk) { svg.append(S("line", { class: "gridline", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v) })); ax.append(S("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, fmt.inr(v))); }
      const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor((W - ml - mr) / 70))));
      days.forEach((r, i) => {
        if ((i % every && i !== n - 1) || (i !== n - 1 && n - 1 - i < every * 0.6)) return;
        ax.append(S("text", { x: X(i), y: H - 6, "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle" }, fmt.date(r.date)));
      });
      svg.append(ax);
      const path = (fn) => {
        const pts = days.map((r, i) => (ok(fn(r, i)) ? [X(i), Y(+fn(r, i))] : null)).filter(Boolean);
        return pts.length > 1 ? pts.map((q, i) => (i ? "L" : "M") + q[0].toFixed(1) + " " + q[1].toFixed(1)).join("") : null;
      };
      // the projection band: cum_projected ± sd √k
      const proj = days.map((r, i) => (ok(r.cum_projected) ? i : -1)).filter((i) => i >= 0);
      if (proj.length > 1) {
        const up = proj.map((i, k) => `${k ? "L" : "M"}${X(i).toFixed(1)} ${Y(+days[i].cum_projected + band(i)).toFixed(1)}`).join("");
        const dn = proj.slice().reverse().map((i) => `L${X(i).toFixed(1)} ${Y(Math.max(0, +days[i].cum_projected - band(i))).toFixed(1)}`).join("");
        svg.append(S("path", { class: "k-band", d: up + dn + "Z" }));
      }
      if (ok(p.target)) {
        svg.append(S("line", { class: "mk", x1: ml, x2: W - mr, y1: Y(+p.target), y2: Y(+p.target) }));
        svg.append(S("text", { class: "mk-l", x: ml + 6, y: Y(+p.target) - 6 }, `Target ${fmt.inr(p.target)}`));
      }
      const pp = path((r) => r.pace), pa = path((r) => r.cum_actual), pj = path((r) => r.cum_projected);
      if (pp) svg.append(S("path", { class: "pc-pace", d: pp }));
      if (pj) svg.append(S("path", { class: "pc-proj", d: pj }));
      if (pa) svg.append(S("path", { class: "pc-act", d: pa }));
      const li = days.reduce((a, r, i) => (ok(r.cum_actual) ? i : a), -1);
      if (li >= 0) svg.append(S("circle", { class: "pc-end", cx: X(li), cy: Y(+days[li].cum_actual), r: 4 }));
      const hair = S("line", { class: "hair", y1: mt, y2: H - mb, style: "display:none" });
      const hit = S("rect", { x: ml, y: 0, width: W - ml - mr, height: H, fill: "transparent" });
      svg.append(hair, hit);
      const tip = window.UI.tip;
      let cur = -1;
      const at = (i, cx, cy) => {
        cur = Math.max(0, Math.min(n - 1, i)); const r = days[cur];
        hair.setAttribute("x1", X(cur)); hair.setAttribute("x2", X(cur)); hair.style.display = "";
        const b = svg.getBoundingClientRect(), k = b.width / W;
        tip.show(tip.rows(`${fmt.weekday(r.date)} ${fmt.date(r.date)} · weight ${(+r.weight).toFixed(2)}`, [
          ok(r.cum_actual) ? { value: fmt.inr(r.cum_actual), color: "var(--c1)", name: "to date" } : null,
          ok(r.cum_projected) && !ok(r.cum_actual) ? { value: fmt.inr(r.cum_projected), color: "var(--text)", name: "projected" } : null,
          ok(r.cum_projected) && !ok(r.cum_actual) && band(cur) ? { value: `${fmt.inr(Math.max(0, r.cum_projected - band(cur)))} – ${fmt.inr(+r.cum_projected + band(cur))}`, color: "transparent", name: "±1 sd" } : null,
          ok(r.pace) ? { value: fmt.inr(r.pace), color: "var(--s4)", name: "on pace" } : null,
          ok(r.actual) ? { value: fmt.inr(r.actual), color: "transparent", name: "that day" } : null].filter(Boolean)), cx ?? b.left + X(cur) * k, cy ?? b.top + mt * k);
      };
      hit.addEventListener("pointermove", (e) => { const rc = svg.getBoundingClientRect(), px = (e.clientX - rc.left) * (W / rc.width); at(Math.round(((px - ml) / (W - ml - mr)) * (n - 1)), e.clientX, e.clientY); });
      hit.addEventListener("pointerleave", () => { hair.style.display = "none"; tip.hide(); });
      svg.addEventListener("keydown", (e) => { if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); at((cur < 0 ? li : cur) + (e.key === "ArrowRight" ? 1 : -1)); } });
      svg.addEventListener("blur", () => { hair.style.display = "none"; tip.hide(); });
      body.append(svg);
    }
    requestAnimationFrame(paint);
    if ("ResizeObserver" in window) { let w = 0; new ResizeObserver((en) => { const nw = Math.round(en[0].contentRect.width); if (Math.abs(nw - w) > 2) { w = nw; paint(); } }).observe(body); }
    return el;
  }

  function spendCard(d) {
    const sp = d.spend, st = STATE[sp.state] || STATE.none;
    return K.card({ id: "spend", title: `${K.word("spend")}, ${monthName(d.month)}`, span: 8, hero: true, sub: st[0],
      help: (d.method || "") + (d.targets && d.targets.source ? " Target: " + d.targets.source + "." : "") + " The shaded band is ±1 standard deviation of the daily spend, widening with each day left.",
      body: paceChart(sp, "Month spend to date against the pace to the target", 300) });
  }

  /* ------------------------------------------------------------------ month-end vs target: bullets */
  function bulletCard(d) {
    const sp = d.spend || {}, rv = d.revenue || {}, pf = d.profit;
    const body = h("div", { class: "pc-bul" });
    const row = (label, p) => {
      const b = h("div", { class: "pc-bi" });
      K.charts.bullet(b, { label, value: p.projected, target: ok(p.target) ? p.target : null, fmt: (v) => fmt.inr(v), good: "up" });
      return b;
    };
    body.append(row(K.word("spend"), sp), row("Store sales", rv));
    if (pf && ok(pf.target)) body.append(row("Profit after ads", pf));
    body.append(K.stats([
      { label: "Days done", value: String(sp.days_done ?? "—") },
      { label: "Days left", value: String(sp.days_left ?? "—") },
      { label: "Sale days", value: String((sp.weights && sp.weights.sale_days_this_month) || 0), help: "Sale days this month, weighted up in the pace." },
    ]));
    return K.card({ id: "bullets", title: "Month-end vs target", span: 4, body,
      help: "Each bar is where the month is projected to land; the tick is the target. Hover for the exact numbers." });
  }

  /* ------------------------------------------------------------------ weekday weights */
  function weightsCard(d) {
    const w = (d.spend && d.spend.weights) || {};
    const box = h("div");
    const rows = WD.map((x, i) => ({ label: x, value: +((w.weekday || {})[i] ?? (w.weekday || {})[String(i)] ?? 1) }));
    K.charts.vbars(box, rows, { fmt: (v) => (+v).toFixed(2) + "×", height: 180, mark: { value: 1, label: "average day" }, label: "Weekday weight of spend", labelCol: "Weekday", valueCol: "Weight" });
    const body = h("div", null, box, K.stats([
      { label: "Sale day", value: `×${(+w.sale_weight || 1).toFixed(2)}`, help: w.sale_weight_from === "default" ? "Default: no sale days in the history." : "From your own sale days." },
      { label: "Normal day", value: ok(w.base_per_day) ? fmt.inr(w.base_per_day) : "—" },
      { label: "History", value: `${(w.normal_days || 0) + (w.sale_days || 0)}d`, help: `${w.normal_days || 0} normal days and ${w.sale_days || 0} sale days in the history.` },
    ]));
    return K.card({ id: "weights", title: "Weekday weights", span: 4, body,
      help: "Each day's share of the month comes from the brand's own weekday pattern: above 1× spends more than an average day. Sale days get their own weight." });
  }

  function revenueCard(d) {
    const rv = d.revenue, st = STATE[rv.state] || STATE.none;
    return K.card({ id: "revenue", title: "Store sales pace", span: 8, sub: st[0],
      help: "Store sales (all orders) to date, against the sales target spread the same way as spend.",
      body: paceChart(rv, "Month sales to date against the pace to the target", 220) });
  }

  /* ------------------------------------------------------------------ alert + the pace proposal */
  function proposalsCard(d, ctx) {
    const items = d.proposals || [];
    const pace = items.filter((t) => t.action === "pace_budget");
    const body = h("div", { class: "pc-prop" });
    if (!d.alert) K.emptyState(body, { art: "calm", title: "No target, no alert" });
    else {
      const a = d.alert;
      const head = h("div", { class: "pc-al" }, h("i", { class: ["pc-dot", a.kind === "on_pace" ? "ok" : "warn"], "aria-hidden": "true" }), h("b", null, (STATE[a.kind] || STATE.none)[0]));
      K.tip(head, a.text);
      body.append(head);
      for (const t of pace) {
        const ev = t.evidence || {};
        const row = h("div", { class: "pc-tk", tabindex: "0" }, h("span", { class: "pc-tkk" }, "Budget"), h("b", null, t.entity_name),
          h("span", { class: "pc-tkn num" }, ok(t.cut_pct) ? `${t.cut_pct}% step` : ""));
        K.tip(row, { title: t.entity_name, body: `${t.why} Back out: ${t.rollback_trigger}` });
        body.append(row, K.stats([
          { label: "Run rate", value: ok(ev.run_rate_day) ? fmt.inr(ev.run_rate_day) : "—", sub: "a day" },
          { label: "Needed", value: ok(ev.need_day) ? fmt.inr(ev.need_day) : "—", sub: "a day" },
        ]));
      }
      const others = items.filter((t) => t.action !== "pace_budget").length;
      if (others) body.append(h("p", { class: "pc-more num" }, `+${others} sale plans`));
    }
    const save = h("button", { type: "button", class: "btn line sm", "data-role": "editor", onclick: async () => { save.disabled = true; await saveTickets(ctx); save.disabled = false; } }, "Save as tickets");
    return K.card({ id: "alert", title: "Alert", span: 4, tools: items.length ? [save] : null, body,
      help: "The pace alert and the proposal that lands the month. Proposal only, dry run: nothing goes to Meta. Hover a row for the reason." });
  }

  /* ------------------------------------------------------------------ sale playbooks: a Gantt timeline */
  function phaseRanges(pb) {
    const steps = (pb.steps || []).slice().sort((a, b) => (a.date < b.date ? -1 : 1));
    const out = [];
    for (const s of steps) {
      const last = out[out.length - 1];
      if (last && last.phase === s.phase) { last.to = s.date; last.steps.push(s); continue; }
      if (last && dates.add(s.date, -1) >= last.from) last.to = dates.add(s.date, -1);
      out.push({ phase: s.phase, from: s.date, to: s.date, steps: [s] });
    }
    const mult = Object.fromEntries((pb.phases || []).map((x) => [x.id, x]));
    return out.map((r) => ({ ...r, ph: mult[r.phase] || null }));
  }
  function gantt(d) {
    const items = d.playbooks || [];
    const el = h("div", { class: "pc-gantt" });
    const all = items.flatMap((pb) => [pb.start, pb.end, ...(pb.steps || []).map((s) => s.date)]).filter(Boolean).sort();
    if (!all.length) return el;
    const from = d.today && d.today < all[0] ? d.today : all[0], to = all[all.length - 1];
    const span = Math.max(1, dates.days(from, to) + 1);
    const at = (iso) => (dates.days(from, iso) / span) * 100;
    const wid = (a, b) => Math.max(0.6, ((dates.days(a, b) + 1) / span) * 100);
    const lvl = (m) => (ok(m) ? 1 + Math.max(0, Math.min(4, Math.round((+m - 0.7) / 0.28))) : 0);
    // month ticks
    const ticks = h("div", { class: "pc-gx", "aria-hidden": "true" });
    for (let dd = from.slice(0, 8) + "01"; dd <= to; dd = dates.add(dd.slice(0, 8) + "28", 4).slice(0, 8) + "01") {
      if (dd < from || (d.today >= from && Math.abs(at(dd) - at(d.today)) < 5)) continue;
      ticks.append(h("span", { style: { left: at(dd) + "%" } }, fmt.date(dd).split(" ")[1] || dd.slice(5, 7)));
    }
    if (d.today >= from) ticks.append(h("span", { class: "now", style: { left: at(d.today) + "%" } }, "Today"));
    el.append(h("div", { class: "pc-gr pc-gh" }, h("span"), ticks));
    for (const pb of items) {
      const track = h("div", { class: "pc-gt" });
      if (d.today >= from) track.append(h("i", { class: "pc-gnow", style: { left: at(d.today) + "%" } }));
      track.append(h("i", { class: "pc-gsale", style: { left: at(pb.start) + "%", width: wid(pb.start, pb.end) + "%" } }));
      for (const r of phaseRanges(pb)) {
        const bar = h("i", { class: ["pc-gb", r.phase === "prep" ? "prep" : "l" + lvl(r.ph && r.ph.mult)], tabindex: "0",
          style: { left: at(r.from) + "%", width: wid(r.from, r.to) + "%" }, "aria-label": `${pb.name}, ${PHASE[r.phase] || r.phase}: ${fmt.range(r.from, r.to)}` });
        K.tip(bar, { title: `${PHASE[r.phase] || r.phase} · ${fmt.range(r.from, r.to)}`,
          body: [r.ph && ok(r.ph.mult) ? `Budget ×${(+r.ph.mult).toFixed(2)}${pb.base_daily_spend ? ` ≈ ${fmt.inr(pb.base_daily_spend * r.ph.mult)} a day` : ""}.` : null,
            ...r.steps.map((s) => `${fmt.date(s.date)} · ${KIND[s.kind] || s.kind}: ${s.text}`)].filter(Boolean).join("\n") });
        track.append(bar);
      }
      for (const s of pb.steps || []) track.append(h("i", { class: ["pc-gs", "k-" + s.kind], style: { left: at(s.date) + "%" }, "aria-hidden": "true" }));
      const name = h("span", { class: "pc-gn" }, h("b", null, pb.name), h("small", { class: "num" }, pb.days_to_start > 0 ? `in ${pb.days_to_start}d` : pb.days_to_start === 0 ? "today" : "on now"));
      K.tip(name, { title: pb.name, body: `${fmt.range(pb.start, pb.end)}. ${pb.source_label}. ${pb.learned_label}` });
      el.append(h("div", { class: "pc-gr" }, name, track));
    }
    el.append(h("ul", { class: "legend pc-gl" },
      h("li", null, h("i", { class: "k", style: { background: "var(--raise)" } }), "Prep"),
      h("li", null, h("i", { class: "k", style: { background: "var(--seq1)" } }), "Lower budget"),
      h("li", null, h("i", { class: "k", style: { background: "var(--seq5)" } }), "Higher budget"),
      h("li", null, h("i", { class: "k pc-k-sale" }), "Sale days")));
    return el;
  }

  function playbookItem(pb) {
    const sum = h("summary", null, h("span", { class: "pc-pbn" }, pb.name), h("span", { class: "num muted" }, fmt.range(pb.start, pb.end)),
      h("span", { class: "pc-tag" }, pb.learned ? "Learned" : "Default steps"));
    const phases = h("table", { class: "led pc-ph" },
      h("thead", null, h("tr", null, ["Phase", "Budget", "A day", "From"].map((c, i) => h("th", { scope: "col", class: i === 1 || i === 2 ? "n" : null }, c)))),
      h("tbody", null, (pb.phases || []).map((x) => h("tr", null, h("td", { "data-label": "Phase" }, x.label),
        h("td", { class: "n", "data-label": "Budget" }, "×" + (+x.mult).toFixed(2)),
        h("td", { class: "n", "data-label": "A day" }, pb.base_daily_spend ? fmt.inr(pb.base_daily_spend * x.mult) : "—"),
        h("td", { "data-label": "From", class: "muted" }, x.from === "default" ? "pack default" : x.n ? `${x.n} past sale${x.n > 1 ? "s" : ""}` : x.from)))));
    const steps = h("ol", { class: "pc-steps" }, (pb.steps || []).map((s) => {
      const li = h("li", { class: "pc-step" }, h("span", { class: "num pc-sd" }, `${fmt.weekday(s.date)} ${fmt.date(s.date)}`),
        h("span", { class: "pc-tag" }, KIND[s.kind] || s.kind), h("span", { class: "pc-stt" }, s.text),
        h("span", { class: "num pc-sv" }, ok(s.daily_spend) ? fmt.inr(s.daily_spend) : ""));
      return li;
    }));
    const rules = h("ul", { class: "pc-rules" }, (pb.rules || []).map((r) => h("li", null, r.text)));
    return h("details", { class: "pc-pb" }, sum,
      h("div", { class: "pc-pbb" }, h("div", { class: "pc-pbg" }, h("div", null, h("h3", null, "Budget by phase"), phases), h("div", null, h("h3", null, "Rules during the sale"), rules)),
        h("h3", null, "Dated steps"), steps));
  }

  function playbooksCard(d) {
    const items = d.playbooks || [];
    const body = h("div", { class: "pc-pbs" });
    if (!items.length) K.emptyState(body, { art: "chart", title: `No sale in the next ${d.horizon_days} days` });
    else body.append(gantt(d), h("div", { class: "pc-pbl" }, items.map(playbookItem)));
    return K.card({ id: "playbooks", title: "Sale playbooks", span: 12, sub: items.length ? `${items.length} in ${d.horizon_days}d` : null, body,
      help: `Sales starting in the next ${d.horizon_days} days: from your calendar, the ones you ran in past years at their next expected date, and templates you pick. `
        + "Bars are each phase; a deeper shade is a bigger budget step, learned from your own past sales where you have them (else the pack defaults). Hover a bar for its dated steps. All proposals." });
  }

  function templatesCard(d, ctx, reload) {
    const list = h("ul", { class: "pc-tpl" }, (d.templates || []).map((t) => {
      const box = h("input", { type: "checkbox", "data-role": "editor" });
      box.checked = !!t.picked;
      box.addEventListener("change", async () => {
        box.disabled = true;
        try { await ctx.api("/api/pacing/playbook", { method: "POST", body: { template: t.id, on: box.checked } }); K.toast(`${t.name} ${box.checked ? "picked" : "dropped"}.`, "ok"); reload(); }
        catch (e) { K.toast(e.message, "err"); box.checked = !box.checked; box.disabled = false; }
      });
      const name = h("label", { class: "pc-tl" }, box, h("span", null, t.name));
      K.tip(name, t.what + (t.in_your_calendar ? " In your calendar before." : ""));
      return h("li", null, name, h("span", { class: "num muted" }, t.next_start ? fmt.range(t.next_start, t.next_end) : "—"),
        t.in_your_calendar ? h("span", { class: "pc-tag" }, "In calendar") : h("span"));
    }));
    return K.card({ id: "templates", title: "Templates", span: 8, sub: `${(d.templates || []).filter((t) => t.picked).length} picked`, body: list,
      help: "Generic sale plans in the pack. Pick the ones your brand runs; set your own dates in inputs/sale_playbooks.yaml." });
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    el.replaceChildren(header(d, ctx));
    K.layout(el, "pacing", [spendCard(d), bulletCard(d), revenueCard(d), proposalsCard(d, ctx), playbooksCard(d), weightsCard(d), templatesCard(d, ctx, reload)]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "pacing", label: "Pacing", icon: ICON, render, keywords: "pace month target budget sale playbook diwali bfcm festive calendar",
    about: "Is this month's spend and sales on track for the target, and what each coming sale needs, phase by phase." });
})();
