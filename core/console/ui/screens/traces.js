/* Traces: what the agent ran, step by step; what it cost; one history of everyone's moves; and the saved evals.
   Linear direction (28 Nov). Four tabs (#traces, #traces/overview, #traces/history, #traces/evals; #traces/run/<id> opens
   one run). Each tab opens with a metric header (K.takeaway) and then cards the person can move or hide (K.layout, one
   layout per tab):
   1. Runs: runs per day for 30 days (stacked: done, failed), runs by kind (donut), run time (histogram), the slowest
      runs, and every traced run as a dense table with a duration bar. Choose a run for its drawer: the inputs, a Gantt
      timeline of its steps on the run's own clock, its run checks, the stepper (tool calls, rule checks, proposals),
      the raw JSON and Review (owner only, off unless act.review_runs: a model's view).
   2. Overview: the one meter for today, 7 or 30 days: Claude spend per day, error rate per day, calls per tool, runs by
      kind, models, memory calls, the slowest steps and the run checks that failed.
   3. History: agent proposals and actions, your approvals and rejections, people's instructions and notes, and Meta's
      own changes (Ads Manager's activity log), by kind and by who, then the filtered timeline with pages.
   4. Evals: the pass rate on every eval run, pass vs fail, the release gate (unit tests, saved cases, 7 days of run
      checks; accept a failure with a reason), cases that newly fail, every case and the rubric. No model grades anything.
   Reads GET /api/traces, /api/trace/<id>, /api/history, /api/evals, /api/traces/overview, /api/evals/gate. Writes POST
   /api/evals/run, /api/traces/dry_run, /api/evals/gate/run, /api/evals/gate/ack, /api/traces/<id>/review.
   Styles: screens/traces.css (prefix tr-). */
(() => {
  "use strict";
  const { h, fmt, info } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="5" r="2"/><circle cx="6" cy="12" r="2"/><circle cx="6" cy="19" r="2"/><path d="M6 7v3M6 14v3M11 5h9M11 12h9M11 19h6"/></svg>';
  const TABS = [{ value: "runs", label: "Runs" }, { value: "overview", label: "Overview" }, { value: "history", label: "History" }, { value: "evals", label: "Evals" }];
  const ms = (v) => (v === null || v === undefined ? "—" : v >= 60000 ? `${(v / 60000).toFixed(1)}m` : v >= 1000 ? `${(v / 1000).toFixed(v >= 10000 ? 0 : 1)}s` : `${Math.round(v)}ms`);
  const secs = (v) => (v === null || v === undefined ? "—" : v >= 60 ? `${(v / 60).toFixed(1)}m` : `${(+v).toFixed(v < 10 ? 1 : 0)}s`);
  const usdK = (v) => (v === null || v === undefined ? "—" : "$" + (+v).toFixed(v && v < 0.1 ? 3 : 2));
  const day = (at) => String(at || "").slice(0, 10);
  const hhmm = (at) => String(at || "").slice(11, 16);
  const when = (at) => (at ? `${fmt.date(day(at))} ${hhmm(at)}` : "—");
  const usd = (v) => (v ? "$" + (+v).toFixed(v < 0.1 ? 3 : 2) : "—");
  const okN = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const KIND = (k) => {
    const s = String(k || "");
    if (s === "daily_run") return "Daily run";
    if (s === "claude_call") return "Claude call";
    if (s === "evals") return "Eval run";
    if (s.startsWith("tick:")) return "Always-on · " + s.slice(5).replace(/^job:/, "").replace(/^watch:/, "watch ").replace(/_/g, " ");
    if (s.startsWith("button:")) return "Button · " + s.slice(7).replace(/_/g, " ");
    return s.replace(/_/g, " ");
  };
  const GROUP = { daily_run: "Daily runs", tick: "Always-on", button: "Buttons", claude_call: "Claude calls", evals: "Evals" };
  const tone = (st) => (st === "done" || st === "PASS" ? "ok" : st === "failed" || st === "BLOCK" ? "bad" : "off");
  const dot = (t, label) => h("i", { class: ["tr-dot", t], role: "img", "aria-label": label || t });
  const fail = (el, title) => (e) => K.emptyState(el, { art: "search", title: `${title}: ${e.message}` });
  /** every day from a to b (iso), inclusive */
  function span(a, b) { const out = []; for (let d = a; d <= b; d = window.UI.dates.add(d, 1)) out.push(d); return out; }
  const median = (a) => { const v = a.filter(okN).map(Number).sort((x, y) => x - y); if (!v.length) return null; const m = v.length >> 1; return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2; };

  function render(el, ctx) {
    el.classList.add("tr");
    const [tab0, a, b] = ctx.params || [];
    const tab = TABS.some((t) => t.value === tab0) ? tab0 : "runs";
    const bar = h("div", { class: "tr-tabs" });
    const body = h("div", { class: "tr-body" });
    el.replaceChildren(bar, body);
    bar.append(K.seg(TABS, tab, (v) => ctx.go(v === "runs" ? "traces" : "traces/" + v), { label: "Traces tabs", small: true }).el);
    if (tab === "history") return historyTab(body, ctx);
    if (tab === "evals") return evalsTab(body, ctx);
    if (tab === "overview") return overviewTab(body, ctx);
    return runsTab(body, ctx, a === "run" ? b : (tab0 === "run" ? a : null));
  }

  /* ================================================================== 1. Runs */
  function runsTab(el, ctx, openId) {
    K.skeleton(el, "dashboard");
    let filter = { kind: "", status: "" }, offset = 0;
    const load = () => ctx.api(`/api/traces?limit=50&offset=${offset}` + (filter.kind ? `&kind=${encodeURIComponent(filter.kind)}` : "")
      + (filter.status ? `&status=${filter.status}` : ""));
    return Promise.all([load(), ctx.api("/api/traces?limit=500")]).then(([d, all]) => {
      if (!all.total) return noRuns(el, ctx, d.dry_run);
      draw(d, all);
      if (openId) openRun(ctx, openId);
    }, fail(el, "Could not read the runs"));

    function draw(d, all) {
      const items = all.items || [];
      const last = items.length ? day(items[0].started) : window.UI.dates.iso(Date.now());
      const days = span(window.UI.dates.add(last, -29), last);
      const by = new Map(days.map((x) => [x, { n: 0, bad: 0, cost: 0 }]));
      for (const r of items) { const b = by.get(day(r.started)); if (b) { b.n++; if (r.status === "failed") b.bad++; b.cost += +r.cost_usd || 0; } }
      const V = [...by.values()];
      const n30 = V.reduce((a, b) => a + b.n, 0), bad = V.reduce((a, b) => a + b.bad, 0), cost = V.reduce((a, b) => a + b.cost, 0);
      const daily = items.find((r) => r.kind === "daily_run");
      const med = median(items.map((r) => r.seconds));
      el.replaceChildren(K.takeaway({
        verdict: bad ? "bad" : "good",
        status: bad ? `${bad} failed` : "None failed",
        numbers: [
          { id: "tr-runs", label: "Runs, 30 days", num: n30, fmt: fmt.num, sub: ((k) => `${k} active day${k === 1 ? "" : "s"}`)(days.filter((x) => by.get(x).n).length), spark: days.map((x) => by.get(x).n), labels: days,
            help: "The daily run, always-on ticks (a watch that found nothing keeps no record), console buttons, Claude calls and eval runs." },
          { id: "tr-fail", label: "Failed", num: bad, fmt: fmt.num, sub: n30 ? `${fmt.pct(bad / n30)} of runs` : null },
          { id: "tr-cost", label: "Claude cost", value: usd(cost), sub: "notional on a plan", spark: days.map((x) => by.get(x).cost), labels: days, sparkFmt: usd,
            help: "What the Claude calls in these runs would cost, from Claude's own total_cost_usd. On a subscription it is notional." },
          { id: "tr-med", label: "Median run", value: secs(med), sub: `${items.length} runs` },
          { id: "tr-daily", label: "Last daily run", value: daily ? fmt.date(day(daily.started)) : "—", sub: daily ? hhmm(daily.started) : "none yet" },
        ],
      }));
      const dry = dryButton(d.dry_run, ctx, () => ctx.go("traces"));

      const perDay = h("div");
      K.charts.stacked(perDay, days.map((x) => ({ label: fmt.date(x), parts: { ok: by.get(x).n - by.get(x).bad, bad: by.get(x).bad } })),
        { keys: [{ key: "ok", name: "Done" }, { key: "bad", name: "Failed" }], colors: ["var(--s5)", "var(--neg)"], height: 220, label: "Runs per day, done and failed", labelCol: "Day" });
      const kinds = Object.entries(all.kinds || {});
      const groups = {};
      for (const [k, n] of kinds) { const g = k.split(":")[0]; groups[g] = (groups[g] || 0) + n; }
      const kindBox = h("div");
      K.charts.donut(kindBox, Object.entries(groups).map(([g, n]) => ({ name: GROUP[g] || g, value: n })), { center: fmt.num(all.total), sub: "runs", size: 132, label: "Runs by kind" });
      const durBox = h("div");
      const durs = items.filter((r) => okN(r.seconds)).map((r) => ({ value: +r.seconds, label: `${KIND(r.kind)} ${when(r.started)}` }));
      if (durs.length > 1) K.charts.hist(durBox, durs, { fmt: secs, unit: "runs", xLabel: "Seconds per run", height: 200, label: "How long runs take" });
      else K.emptyState(durBox, { art: "chart", title: "Too few timed runs" });
      const slowBox = h("div");
      const slow = items.filter((r) => okN(r.seconds)).sort((x, y) => y.seconds - x.seconds).slice(0, 6);
      if (slow.length) window.UI.charts.bars(slowBox, slow.map((r) => ({ label: `${KIND(r.kind)} · ${when(r.started)}`, value: +r.seconds, id: r.id, color: r.status === "failed" ? "var(--neg)" : "var(--s5)" })),
        { fmt: secs, label: "Slowest runs", labelCol: "Run", valueCol: "Time", onClick: (x) => openRun(ctx, x.id) });
      else K.emptyState(slowBox, { art: "chart", title: "No timed runs" });

      K.layout(el, "traces-runs", [
        K.card({ id: "perday", title: "Runs per day", span: 8, hero: true, sub: "30 days", tools: dry ? [dry] : null, body: perDay,
          help: "One column a day for the last 30 days, split into runs that finished and runs that failed. Hover a day for the counts." }),
        K.card({ id: "kinds", title: "By kind", span: 4, body: kindBox, help: "Every traced run, by what started it." }),
        listCard(d, all),
        K.card({ id: "dur", title: "Run time", span: 6, body: durBox, help: "How many runs took how long. The solid line is the mean, the dashed line the median." }),
        K.card({ id: "slow", title: "Slowest runs", span: 6, body: slowBox, help: "The longest runs. Choose one for its timeline." }),
      ]);
    }

    function listCard(d, all) {
      const kinds = Object.entries(all.kinds || {}).sort((x, y) => y[1] - x[1]);
      const groups = {};
      for (const [k, n] of kinds) { const g = k.split(":")[0]; groups[g] = (groups[g] || 0) + n; }
      const kindSeg = K.seg([{ value: "", label: "All" }, ...Object.keys(groups).map((g) => ({ value: g, label: GROUP[g] || g }))], filter.kind,
        (v) => { filter.kind = v; offset = 0; reload(); }, { small: true, label: "Kind" });
      const failBtn = h("button", { type: "button", class: "tr-chip", "aria-pressed": String(filter.status === "failed"), onclick: () => { filter.status = filter.status === "failed" ? "" : "failed"; offset = 0; reload(); } }, "Failed only");
      const maxS = Math.max(1, ...d.items.map((r) => +r.seconds || 0));
      const rows = d.items.map((r) => {
        const sum = h("td", { class: "tr-sum" }, h("span", null, r.summary ? String(r.summary).replace(/\*\*/g, "") : `${r.steps} steps`));
        if (r.summary && r.summary.length > 80) K.tip(sum, String(r.summary).replace(/\*\*/g, ""));
        const tr = h("tr", { tabindex: "0", "aria-label": `${KIND(r.kind)}, ${when(r.started)}, ${r.status}. Open its steps.` },
          h("td", { class: "num tr-when" }, when(r.started)),
          h("td", null, h("span", { class: "tr-st" }, dot(tone(r.status), r.status), KIND(r.kind))),
          sum,
          h("td", { class: "n" }, String(r.steps)),
          h("td", { class: "n" }, r.rules_pass || r.rules_block ? `${r.rules_pass} / ${r.rules_block}` : "—"),
          h("td", { class: "n" }, String(r.tools || 0)),
          h("td", { class: "n" }, usd(r.cost_usd)),
          h("td", { class: "tr-dur" }, h("span", { class: "tr-dbar" }, h("i", { class: r.status === "failed" ? "bad" : null, style: { width: `${Math.max(2, (100 * (+r.seconds || 0)) / maxS).toFixed(1)}%` } })),
            h("span", { class: "num" }, okN(r.seconds) ? secs(+r.seconds) : "—")));
        const open = () => openRun(ctx, r.id);
        tr.addEventListener("click", open);
        tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
        return tr;
      });
      const th = (t, cls, tipText) => { const c = h("th", { scope: "col", class: cls || null }, t); if (tipText) K.tip(c, tipText); return c; };
      const more = d.total > offset + d.items.length || offset > 0 ? h("div", { class: "tr-page" },
        h("button", { type: "button", class: "btn line sm", disabled: offset === 0 || null, onclick: () => { offset = Math.max(0, offset - 50); reload(); } }, "Newer"),
        h("span", { class: "muted num" }, `${offset + 1}–${offset + d.items.length} of ${d.total}`),
        h("button", { type: "button", class: "btn line sm", disabled: offset + d.items.length >= d.total || null, onclick: () => { offset += 50; reload(); } }, "Older")) : null;
      const body = h("div", null, d.items.length ? h("div", { class: "tr-tw" }, h("table", { class: "led tr-runs" },
        h("thead", null, h("tr", null, th("When"), th("Run"), th("Outcome"), th("Steps", "n"), th("Rules", "n", "Rule checks passed / blocked."), th("Tools", "n", "Tool calls in the run."),
          th("Cost", "n", "What the run's Claude calls would cost (notional on a plan)."), th("Time", null, "How long the run took, against the longest on this page."))),
        h("tbody", null, rows))) : K.emptyState(null, { art: "search", title: "No runs match" }), more);
      return K.card({ id: "list", title: "Runs", span: 12, sub: String(d.total), cls: "tr-list", tools: [kindSeg.el, failBtn], body,
        help: "Every run the agent made, newest first. Choose one for its inputs, its timeline, its rule checks and every step." });
    }
    function reload() {
      Promise.all([load(), ctx.api("/api/traces?limit=500")]).then(([d, all]) => {
        const old = el.querySelector('[data-card="list"]');
        if (old) old.replaceWith(listCard(d, all));
      }).catch((e) => K.toast(e.message, "err"));
    }
  }

  /* ================================================================== 2. Overview (the one meter) */
  function overviewTab(el, ctx) {
    let days = 30;
    function load() {
      K.skeleton(el, "dashboard");
      return ctx.api(`/api/traces/overview?days=${days}`).then(paint, fail(el, "Could not read the overview"));
    }
    function table(cols, rows, label) {
      return h("div", { class: "tr-tw" }, h("table", { class: "led", "aria-label": label },
        h("thead", null, h("tr", null, cols.map((c, i) => h("th", { scope: "col", class: i ? "n" : null }, c)))),
        h("tbody", null, rows)));
    }
    function paint(d) {
      const b = d.budget || {};
      const D = span(d.from || window.UI.dates.add(d.to, -(d.days - 1)), d.to || window.UI.dates.iso(Date.now()));
      const bd = new Map((d.by_day || []).map((x) => [x.day, x]));
      const period = K.seg([{ value: 1, label: "Today" }, { value: 7, label: "7d" }, { value: 30, label: "30d" }], days, (v) => { days = v; load(); }, { small: true, label: "Period" });
      el.replaceChildren(K.takeaway({
        verdict: d.errors || b.over ? "bad" : "good",
        status: b.over ? "Over budget" : d.errors ? `${d.errors} failed` : "No errors",
        notes: b.over && b.why ? [b.why] : [],
        numbers: [
          { id: "ov-runs", label: "Runs", num: d.runs, fmt: fmt.num, sub: d.days === 1 ? "today" : `${d.days} days`, spark: D.map((x) => (bd.get(x) || {}).runs || 0), labels: D },
          { id: "ov-err", label: "Error rate", value: d.runs ? fmt.pct(d.errors / d.runs) : "—", sub: `${d.error_steps} failed steps`,
            help: "Runs that failed, out of all runs in the period. Failed steps counts every step that failed, also inside runs that finished." },
          { id: "ov-usd", label: "Claude spend", value: usdK(d.spend_usd), sub: "notional", spark: D.map((x) => (bd.get(x) || {}).usd || 0), labels: D, sparkFmt: usdK,
            help: d.spend_basis || "Claude's own total_cost_usd per call. A call without a figure is not counted, never estimated." },
          { id: "ov-mem", label: "Memory calls", num: d.memory.calls, fmt: fmt.num, sub: d.memory.errors ? `${d.memory.errors} failed` : "reads, writes, reflect" },
          { id: "ov-cap", label: "Today vs cap", value: `${usdK(b.spent_today_usd)} / ${usdK(b.day_cap_usd)}`, sub: `per run ${usdK(b.run_cap_usd)}`,
            help: "Today's Claude spend against the day's cap. A run stops before it passes the per-run cap." },
        ],
      }));
      const spendBox = h("div");
      K.charts.trend(spendBox, D.map((x) => ({ x, y: (bd.get(x) || {}).usd || 0 })), { window: 7, yFmt: usdK, name: "Claude spend", height: 240, label: "Claude spend per day with a 7-day average" });
      const errBox = h("div");
      window.UI.charts.line(errBox, [{ name: "Error rate", points: D.filter((x) => (bd.get(x) || {}).runs).map((x) => ({ x, y: bd.get(x).errors / bd.get(x).runs })), area: true }],
        { yFmt: (v) => fmt.pct(v), height: 200, yMin: 0, label: "Share of runs that failed, by day" });
      const toolBox = h("div");
      if ((d.tools || []).length) window.UI.charts.bars(toolBox, d.tools.map((r) => ({ label: r.name, value: r.calls, title: `${r.errors} errors · avg ${ms(r.avg_ms)} · ${usdK(r.usd)}`, color: r.errors ? "var(--neg)" : "var(--c1)" })),
        { sort: true, label: "Calls per tool", labelCol: "Tool", valueCol: "Calls" });
      else K.emptyState(toolBox, { art: "plug", title: "No tool calls" });
      const kindBox = h("div");
      if ((d.by_kind || []).length) K.charts.donut(kindBox, d.by_kind.map((k) => ({ name: KIND(k.kind), value: k.runs })), { center: fmt.num(d.runs), sub: "runs", size: 132, label: "Runs by kind" });
      else K.emptyState(kindBox, { art: "chart", title: "No runs" });
      const models = (d.models || []).map((r) => h("tr", null, h("td", null, r.model), h("td", { class: "n" }, fmt.num(r.calls)),
        h("td", { class: "n" }, fmt.num(r.errors)), h("td", { class: "n" }, ms(r.avg_ms)),
        h("td", { class: "n" }, r.tokens_in !== undefined ? `${fmt.num(r.tokens_in)} / ${fmt.num(r.tokens_out || 0)}` : "—"), h("td", { class: "n" }, usdK(r.usd))));
      const memBox = h("div");
      if ((d.memory.by_name || []).length) window.UI.charts.bars(memBox, d.memory.by_name.map((r) => ({ label: r.name.replace(/_/g, " "), value: r.calls, title: `${r.errors} errors · avg ${ms(r.avg_ms)}` })),
        { sort: true, label: "Memory calls", labelCol: "Call", valueCol: "Calls" });
      else K.emptyState(memBox, { art: "box", title: "No memory calls" });
      const slowBox = h("div");
      if ((d.slowest || []).length) window.UI.charts.bars(slowBox, d.slowest.map((r, i) => ({ label: r.name, value: r.ms, id: i, title: `${KIND(r.kind)} · ${when(r.at)}${r.timing === "after the run" ? " · written after the run" : ""}`, color: r.ok === false ? "var(--neg)" : "var(--s5)" })),
        { fmt: ms, label: "Slowest steps", labelCol: "Step", valueCol: "Took", onClick: (x) => openRun(ctx, d.slowest[x.id].trace) });
      else K.emptyState(slowBox, { art: "chart", title: "No timed steps" });
      const checks = (d.checks_failed || []).map((c) => h("li", { class: "tr-row" }, dot("bad", "failed"),
        h("b", null, c.id.replace(/_/g, " ")), h("span", { class: "muted num" }, `${c.runs} runs`), h("span", { class: "grow" }),
        ...c.traces.slice(0, 3).map((t) => h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, t) }, "Open run"))));
      K.layout(el, "traces-overview", [
        K.card({ id: "spend", title: "Claude spend per day", span: 8, hero: true, tools: [period.el], body: spendBox,
          help: "Every Claude call, tool call and memory call goes through one meter. Bars are each day's spend; the line is the 7-day average." }),
        K.card({ id: "kinds", title: "Runs by kind", span: 4, body: kindBox }),
        K.card({ id: "tools", title: "Calls per tool", span: 6, sub: String((d.tools || []).length), body: toolBox, help: "Meta MCP calls, Metabase, Sheets, the cost index, scripts. Hover a bar for errors, average time and spend." }),
        K.card({ id: "errors", title: "Error rate", span: 6, body: errBox, help: "Share of each day's runs that failed. Days without runs are left out." }),
        K.card({ id: "slow", title: "Slowest steps", span: 6, body: slowBox, help: "The longest steps. Choose one to open its run. A step written after the run ended carries its phase's time." }),
        K.card({ id: "memory", title: "Memory calls", span: 6, sub: String(d.memory.calls), body: memBox, help: "Working-memory reads, fact writes and the nightly reflect, also those made outside a run." }),
        K.card({ id: "models", title: "Models", span: 6, sub: String((d.models || []).length), help: "Claude calls by model: the console's headless runs, the always-on agent's questions and run reviews.",
          body: models.length ? table(["Model", "Calls", "Errors", "Avg", "Tokens in / out", "Spend"], models, "Models") : K.emptyState(null, { art: "chart", title: "No Claude calls" }) }),
        K.card({ id: "checks", title: "Run checks that failed", span: 6, sub: String((d.checks_failed || []).length),
          help: "Checks in code on every finished run: spend claims, duplicates, numbers from the data, errors handled, budget and safety switches. Open a run for each check's why.",
          body: checks.length ? h("ul", { class: "tr-rows" }, checks) : K.emptyState(null, { art: "calm", title: "Every run check passed" }) }),
      ]);
    }
    return load();
  }

  function dryButton(dr, ctx, after) {
    if (!dr || !dr.available) return null;
    const av = dr.available;
    const b = h("button", { type: "button", class: "btn line sm", disabled: !av.ok || dr.state === "running" || null, title: av.ok ? av.what : av.why },
      dr.state === "running" ? "Dry run running…" : "Run a dry run now");
    b.addEventListener("click", async () => {
      b.disabled = true; b.textContent = "Dry run running…";
      try {
        await ctx.api("/api/traces/dry_run", { method: "POST", body: {} });
        const poll = async () => {
          const d = await ctx.api("/api/traces?limit=1");
          if (d.dry_run.state === "running") return setTimeout(poll, 2500);
          K.toast(d.dry_run.message || "Done", d.dry_run.state === "failed" ? "err" : "ok");
          after && after(d.dry_run);
        };
        setTimeout(poll, 2500);
      } catch (e) { K.toast(e.message, "err"); b.disabled = false; b.textContent = "Run a dry run now"; }
    });
    return h("span", { class: "tr-dry" }, b, info(av.ok ? av.what : av.why, { label: "About the dry run" }));
  }

  function noRuns(el, ctx, dr) {
    const av = (dr && dr.available) || {};
    K.emptyState(el, { art: "chart", title: "No runs traced yet" });
    const btn = dryButton(dr, ctx, () => ctx.go("traces"));
    const box = el.querySelector(".k-empty");
    if (box) { box.append(btn || h("span", { class: "muted" }, av.why ? `Dry run not available: ${av.why}` : "")); K.tip(box.querySelector("h3"), "Runs are recorded from now on: the daily run, always-on ticks, console buttons and Claude calls. Nothing older is made up."); }
  }

  /* ------------------------------------------------------------ one run: the stepper */
  function openRun(ctx, id) {
    window.UI.drawer({ title: "Run", sub: id, width: "min(760px, 100vw)", body(b) {
      window.UI.skeleton(b, ["row", "row", "row", "row"]);
      ctx.api("/api/trace/" + encodeURIComponent(id)).then((r) => runBody(b, r, ctx), (e) => window.UI.empty(b, { title: "Could not open this run", hint: e.message, icon: "error" }));
    } });
  }

  function kv(k, v) { return v === null || v === undefined || v === "" ? null : h("div", { class: "tr-kv" }, h("span", null, k), h("b", null, v)); }
  function text(v) { return v === null || v === undefined ? "" : typeof v === "string" ? v : JSON.stringify(v, null, 1); }

  function runBody(b, r, ctx) {
    const dr = b.closest(".drawer");
    if (dr) { const t = dr.querySelector(".dr-t h2"); if (t) t.textContent = KIND(r.kind); const s = dr.querySelector(".dr-t p"); if (s) s.textContent = `${when(r.started)} · ${r.status}${r.dry_run ? " · dry run" : ""}`; }
    const steps = r.steps || [];
    const rules = steps.filter((s) => s.type === "rule");
    const blocks = rules.filter((s) => s.status === "BLOCK").length;
    const o = r.outcome || {};
    const head = h("section", { class: "dr-sec tr-head" },
      h("p", { class: ["tr-say", r.status === "failed" && "bad"] }, text(o.summary) || r.status),
      kv("Started", when(r.started)), kv("Took", r.seconds !== null && r.seconds !== undefined ? `${r.seconds}s` : null),
      kv("Steps", `${steps.length}` + (r.steps_dropped ? ` (+${r.steps_dropped} not kept)` : "")),
      kv("Rule checks", rules.length ? `${rules.length - blocks - rules.filter((s) => s.status === "SKIP").length} passed, ${blocks} blocked, ${rules.filter((s) => s.status === "SKIP").length} did not apply` : null),
      kv("Claude cost", r.cost_usd ? usd(r.cost_usd) : "none"), kv("Dry run", r.dry_run === null || r.dry_run === undefined ? null : r.dry_run ? "on: nothing sent to Meta" : "off"),
      r.parent ? h("div", { class: "tr-kv" }, h("span", null, "Started by"), h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, r.parent) }, r.parent)) : null,
      (r.children || []).length ? h("div", { class: "tr-kv" }, h("span", null, "Started"), h("span", null, r.children.map((c) => h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, c) }, c)))) : null);
    const ins = h("details", { class: "tr-in" }, h("summary", null, "Inputs"), h("pre", null, text(r.inputs)));
    const extra = Object.keys(o).filter((k) => k !== "summary").length ? h("details", { class: "tr-in" }, h("summary", null, "Outcome detail"),
      h("pre", null, text(Object.fromEntries(Object.entries(o).filter(([k]) => k !== "summary"))))) : null;
    const ol = h("ol", { class: "tr-steps", "aria-label": "Steps, in order" }, steps.map((s) => stepItem(s, ctx)));
    const raw = h("details", { class: "tr-in" }, h("summary", null, "Raw JSON"), h("pre", null, JSON.stringify(Object.fromEntries(Object.entries(r).filter(([k]) => k !== "timeline")), null, 1)));
    b.replaceChildren(head, timelineSec(r), checksSec(r), reviewSec(r, b, ctx), ins, extra || "",
      h("section", { class: "dr-sec" }, h("h3", null, "Steps"), steps.length ? ol : h("p", { class: "muted" }, "No steps recorded.")), raw);
  }

  /* run checks: one chip each, the why on hover */
  function checksSec(r) {
    const cs = r.checks || [];
    if (!cs.length) return "";
    const chips = cs.map((c) => {
      const t = c.passed === true ? "ok" : c.passed === false ? (c.acknowledged ? "off" : "bad") : "off";
      const word = c.passed === true ? "pass" : c.passed === false ? (c.acknowledged ? "accepted" : "failed") : "n/a";
      const chip = h("span", { class: ["tr-rc", "tr-ck", t], tabindex: "0" }, dot(t, word), c.id.replace(/_/g, " "), h("small", null, word));
      return window.UI.why(chip, { label: c.id, what: c.what || c.detail, why: c.why });
    });
    const bad = cs.filter((c) => c.passed === false && !c.acknowledged);
    return h("section", { class: "dr-sec" }, h("h3", null, "Run checks"), h("div", { class: "tr-rr" }, chips),
      ...cs.filter((c) => c.passed === false || c.passed === null).map((c) => h("p", { class: ["tr-d", c.passed === false ? "" : "muted"] },
        h("b", null, c.id.replace(/_/g, " ") + ": "), c.detail || "")),
      bad.length ? null : h("p", { class: "tr-d muted" }, "Checked by code on the run as recorded. Hover a chip for what it checks and why it matters."));
  }

  /* the timeline: steps on the run's own time axis */
  function timelineSec(r) {
    const tl = r.timeline;
    if (!tl || !(tl.steps || []).some((s) => s.ms !== null && s.ms !== undefined)) return "";
    const rows = tl.steps.filter((s) => s.ms !== null && s.ms !== undefined || s.ok === false || s.type === "tool" || s.type === "memory");
    const end = Math.max(1, tl.total_ms || 0, ...rows.map((s) => (s.t_ms || 0) + (s.ms || 0)));
    const slow = tl.steps.find((s) => s.slowest);
    const list = h("ol", { class: "tr-tl", "aria-label": "Timeline: each step's start and duration" }, rows.map((s) => {
      const left = Math.min(100, ((s.t_ms || 0) / end) * 100), w = s.ms ? Math.max(0.6, (s.ms / end) * 100) : 0;
      const bar = h("span", { class: "tr-tl-track" }, h("i", { class: ["tr-tl-bar", s.ok === false && "bad", s.slowest && "slow", !s.ms && "pt", s.timing === "after the run" && "late"],
        style: { left: left.toFixed(2) + "%", width: w ? Math.min(100 - left, w).toFixed(2) + "%" : null } }));
      return h("li", { class: ["tr-tl-r", s.ok === false && "bad"] }, h("span", { class: "tr-tl-n", title: s.name }, s.name),
        bar, h("span", { class: "tr-tl-v num" }, s.ms !== null && s.ms !== undefined ? ms(s.ms) : "·", s.usd ? " · " + usdK(s.usd) : "", s.slowest ? h("b", null, " slowest") : null));
    }));
    list.prepend(h("li", { class: "tr-tl-r tr-tl-ax", "aria-hidden": "true" }, h("span"), h("span", { class: "tr-tl-track" },
      [0, 0.25, 0.5, 0.75, 1].map((p) => h("small", { class: "num", style: { left: `${p * 100}%` } }, ms(end * p)))), h("span")));
    return h("section", { class: "dr-sec" }, h("div", { class: "tr-l" }, h("h3", null, "Timeline"), info("Each step on the run's own clock: where the bar starts is when the step started, its length is how long it took. Red is a failed step; the slowest is marked. A pale bar was written after the run ended (its phase's time)."),
      h("span", { class: "grow" }), h("span", { class: "tr-sub num" }, `${ms(end)}` + (slow ? ` · slowest ${slow.name} ${ms(slow.ms)}` : ""))), list);
  }

  /* the optional review: owner only, off unless act.review_runs, labelled a model's view */
  function reviewSec(r, b, ctx) {
    const av = r.review_available || {};
    const rv = r.review;
    const btn = h("button", { type: "button", class: "btn line sm", "data-role": "owner", disabled: !av.ok || null, title: av.ok ? "Ask Claude, on your plan, to read this run's reply and tool outputs" : av.why }, rv ? "Review again" : "Review");
    btn.addEventListener("click", async () => {
      btn.disabled = true; btn.textContent = "Reviewing…";
      try {
        await ctx.api(`/api/traces/${encodeURIComponent(r.id)}/review`, { method: "POST", body: {} });
        const nr = await ctx.api("/api/trace/" + encodeURIComponent(r.id));
        runBody(b, nr, ctx);
      } catch (e) { K.toast(e.message, "err"); btn.disabled = false; btn.textContent = "Review"; }
    });
    return h("section", { class: "dr-sec tr-rv" }, h("div", { class: "tr-l" }, h("h3", null, "Review"), h("span", { class: "pill line" }, "a model's view"),
      info("Optional. Claude reads this run's reply and tool outputs and says what looks wrong. It runs on your plan (never an API key), costs one Claude call, and is only a model's view: the run checks above are the code's own. Off until act.review_runs is true."),
      h("span", { class: "grow" }), btn),
      rv ? h("div", { class: "tr-rvb" }, h("p", { class: "tr-d" }, rv.ok ? rv.text : `The review did not finish: ${rv.error}`),
        h("p", { class: "tr-d muted" }, `${when(rv.at)} · ${rv.model}` + (rv.usd ? ` · ${usdK(rv.usd)}` : ""))) : (!av.ok ? h("p", { class: "tr-d muted" }, av.why) : null));
  }

  function stepItem(s, ctx) {
    const t = h("span", { class: "tr-t num" }, s.t !== undefined ? `+${(+s.t).toFixed(s.t < 10 ? 1 : 0)}s` : hhmm(s.at));
    if (s.type === "rule") {
      const st = s.status || "SKIP";
      const lab = h("span", { class: "tr-rule" }, String(s.rule || ""));
      if (s.why_rule) window.UI.why(lab, s.why_rule);
      return h("li", { class: ["tr-s", "rule", tone(st)] }, h("i", { class: "tr-mk", "aria-hidden": "true" }),
        h("div", { class: "tr-c" }, h("div", { class: "tr-l" }, dot(tone(st), st), lab, h("span", { class: ["tr-v", tone(st)] }, st === "PASS" ? "pass" : st === "BLOCK" ? "blocked" : "did not apply"),
          s.ticket ? h("code", null, s.ticket) : null, s.case ? h("span", { class: "muted" }, s.case) : null, h("span", { class: "grow" }), t),
          s.why ? h("p", { class: "tr-d" }, s.why) : null));
    }
    if (s.type === "tool") {
      return h("li", { class: ["tr-s", "tool", s.ok === false ? "bad" : ""] }, h("i", { class: "tr-mk", "aria-hidden": "true" }),
        h("div", { class: "tr-c" }, h("div", { class: "tr-l" }, h("b", { class: "tr-k" }, "Tool"), h("span", { class: "tr-n" }, s.name),
          s.ok === false ? h("span", { class: "tr-v bad" }, "failed") : s.ok ? h("span", { class: "tr-v ok" }, "ok") : null,
          s.cost_usd ? h("span", { class: "muted num" }, usd(s.cost_usd)) : null, s.seconds ? h("span", { class: "muted num" }, `${s.seconds}s`) : null, h("span", { class: "grow" }), t),
          s.args !== undefined && s.args !== null ? h("details", { class: "tr-x" }, h("summary", null, "Arguments"), h("pre", null, text(s.args))) : null,
          s.result !== undefined && s.result !== null ? h("details", { class: "tr-x" }, h("summary", null, "Result"), h("pre", null, text(s.result))) : null));
    }
    if (s.type === "proposal") {
      return h("li", { class: ["tr-s", "prop"] }, h("i", { class: "tr-mk", "aria-hidden": "true" }),
        h("div", { class: "tr-c" }, h("div", { class: "tr-l" }, h("b", { class: "tr-k" }, "Proposed"), h("span", { class: "tr-n" }, `${String(s.action || "change").replace(/_/g, " ")}: ${s.entity || ""}`),
          s.ticket_id ? h("code", null, s.ticket_id) : null, s.route ? h("span", { class: "pill line" }, String(s.route).replace(/_/g, " ")) : null, h("span", { class: "grow" }), t),
          s.why ? h("p", { class: "tr-d" }, s.why) : null,
          s.card || s.deploy ? h("p", { class: "tr-d muted" }, [s.card ? `card: ${s.card}${s.card_sent ? ", sent" : ", in the outbox"}` : null, s.deploy].filter(Boolean).join(" · ")) : null));
    }
    const child = s.name === "child run" && s.detail && s.detail.trace;
    return h("li", { class: ["tr-s", "step", s.ok === false ? "bad" : ""] }, h("i", { class: "tr-mk", "aria-hidden": "true" }),
      h("div", { class: "tr-c" }, h("div", { class: "tr-l" }, h("b", { class: "tr-k" }, child ? "Started" : "Step"),
        child ? h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, child) }, KIND(s.detail.kind) + " ↗") : h("span", { class: "tr-n" }, s.name),
        s.ok === false ? h("span", { class: "tr-v bad" }, "problem") : null, h("span", { class: "grow" }), t),
        !child && s.detail !== null && s.detail !== undefined && s.detail !== "" ? (typeof s.detail === "string" ? h("p", { class: "tr-d" }, s.detail)
          : h("details", { class: "tr-x" }, h("summary", null, "Detail"), h("pre", null, text(s.detail)))) : null));
  }

  /* ================================================================== 3. History */
  const WHO = [{ value: "", label: "Everyone" }, { value: "agent", label: "Agent" }, { value: "owner", label: "You" }, { value: "people", label: "Instructions" }, { value: "meta", label: "Meta" }];
  const HK = { proposal: "Proposed", check: "Checked", executed: "Done", outcome: "Measured", run: "Agent run", trace: "Run", approval: "Approved",
    rejection: "Turned down", autonomy: "Control", rule: "Rule", instruction: "Instruction", note: "Note", fact: "Told it", meta_change: "Meta change", "person action": "Console use" };

  function historyTab(el, ctx) {
    const f = { who: "", kind: "", q: "", from: "", to: "", offset: 0, days: 90 };
    K.skeleton(el, "dashboard");
    const whoSeg = K.seg(WHO, "", (v) => { f.who = v; f.offset = 0; load(); }, { label: "Who", small: true });
    const q = h("input", { type: "search", class: "field tr-q", placeholder: "Words, ticket or campaign", "aria-label": "Search history" });
    let qt = 0;
    q.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { f.q = q.value.trim(); f.offset = 0; load(); }, 250); });
    const from = h("input", { type: "date", class: "field tr-d", "aria-label": "From" }), to = h("input", { type: "date", class: "field tr-d", "aria-label": "To" });
    from.addEventListener("change", () => { f.from = from.value; f.offset = 0; load(); });
    to.addEventListener("change", () => { f.to = to.value; f.offset = 0; load(); });
    const daysSeg = K.seg([{ value: 30, label: "30d" }, { value: 90, label: "90d" }, { value: 365, label: "1y" }, { value: 3650, label: "All" }], 90,
      (v) => { f.days = v; f.offset = 0; load(true); }, { label: "How much of Meta's activity log", small: true });
    const chips = h("div", { class: "tr-chips", role: "group", "aria-label": "Kinds" });
    const out = h("div", { class: "tr-hl" });
    let drawn = false;

    function head(d) {
      const g = d.groups || {}, tot = d.total || 0;
      const kinds = d.kinds.filter((k) => d.counts[k]).map((k) => ({ label: HK[k] || k, value: d.counts[k], id: k }));
      el.replaceChildren(K.takeaway({
        verdict: "neutral", status: d.first ? `${fmt.date(d.first)} – ${fmt.date(d.last)}` : "No history",
        numbers: [
          { id: "hi-tot", label: "Moves", num: tot, fmt: fmt.num, sub: `${d.activity_days} days of Meta` },
          { id: "hi-agent", label: "Agent", num: g.agent || 0, fmt: fmt.num, sub: tot ? fmt.pct((g.agent || 0) / tot) : null },
          { id: "hi-you", label: "You", num: g.owner || 0, fmt: fmt.num, sub: "decisions" },
          { id: "hi-people", label: "Instructions", num: g.people || 0, fmt: fmt.num, sub: "notes and use", help: "What people told it: the instructions log, notes, owner facts in its memory, and console use." },
          { id: "hi-meta", label: "Meta changes", num: g.meta || 0, fmt: fmt.num, sub: "Ads Manager", help: "Changes Meta's activity log shows in Ads Manager: by people on your team, by apps, or by Meta itself." },
        ],
      }));
      const kindBox = h("div");
      window.UI.charts.bars(kindBox, kinds, { sort: true, label: "Moves by kind", labelCol: "Kind", valueCol: "Moves",
        onClick: (x) => { f.kind = f.kind === x.id ? "" : x.id; f.offset = 0; load(); out.scrollIntoView({ behavior: "smooth", block: "start" }); } });
      const whoBox = h("div");
      K.charts.donut(whoBox, [{ name: "Agent", value: g.agent || 0 }, { name: "You", value: g.owner || 0 }, { name: "Instructions", value: g.people || 0 }, { name: "Meta", value: g.meta || 0 }],
        { center: fmt.num(tot), sub: "moves", size: 132, label: "Moves by who" });
      K.layout(el, "traces-history", [
        K.card({ id: "kinds", title: "By kind", span: 8, hero: true, body: kindBox, help: "Every kind of move in the history. Choose a bar to show only that kind in the timeline." }),
        K.card({ id: "who", title: "By who", span: 4, body: whoBox }),
        K.card({ id: "timeline", title: "Timeline", span: 12, tools: [whoSeg.el, daysSeg.el],
          help: "One timeline: what the agent proposed and did, what you approved or turned down, what people told it, and what Meta shows changed in Ads Manager. Emails are masked.",
          body: h("div", null, h("div", { class: "tr-frow" }, q, from, h("span", { class: "muted" }, "to"), to), chips, out) }),
      ]);
      drawn = true;
    }
    function load(again) {
      const qs = new URLSearchParams({ limit: 60, offset: f.offset, activity_days: f.days });
      for (const k of ["who", "kind", "q", "from", "to"]) if (f[k]) qs.set(k, f[k]);
      return ctx.api("/api/history?" + qs).then((d) => { if (!drawn || (again && !f.who && !f.kind && !f.q && !f.from && !f.to)) head(d); paint(d); }, fail(drawn ? out : el, "Could not read the history"));
    }
    function paint(d) {
      chips.replaceChildren(h("button", { type: "button", class: "tr-chip", "aria-pressed": String(!f.kind), onclick: () => { f.kind = ""; f.offset = 0; load(); } }, "All kinds"),
        ...d.kinds.filter((k) => d.counts[k]).map((k) => h("button", { type: "button", class: "tr-chip", "aria-pressed": String(f.kind === k),
          onclick: () => { f.kind = f.kind === k ? "" : k; f.offset = 0; load(); } }, HK[k] || k, h("b", { class: "num" }, fmt.num(d.counts[k])))));
      if (!d.total) { K.emptyState(out, { art: "search", title: "Nothing matches", action: { label: "Clear filters", onClick: () => { Object.assign(f, { who: "", kind: "", q: "", from: "", to: "", offset: 0 }); q.value = from.value = to.value = ""; whoSeg.set(""); load(); } } }); return; }
      const byDay = new Map();
      for (const x of d.items) { const k = day(x.at); if (!byDay.has(k)) byDay.set(k, []); byDay.get(k).push(x); }
      out.replaceChildren(
        ...[...byDay.entries()].map(([dd, xs]) => h("div", { class: "tr-day" }, h("h3", null, dd ? `${fmt.weekday(dd)} ${fmt.date(dd)}` : "No date", h("span", { class: "num" }, String(xs.length))),
          h("ul", { class: "tr-hist" }, xs.map((x) => histRow(x, ctx))))),
        h("div", { class: "tr-page" },
          h("button", { type: "button", class: "btn line sm", disabled: f.offset === 0 || null, onclick: () => { f.offset = Math.max(0, f.offset - 60); load(); } }, "Newer"),
          h("span", { class: "muted num" }, `${f.offset + 1}–${f.offset + d.items.length} of ${fmt.num(d.total)}`),
          h("button", { type: "button", class: "btn line sm", disabled: f.offset + d.items.length >= d.total || null, onclick: () => { f.offset += 60; load(); } }, "Older")));
    }
    return load();
  }

  function histRow(x, ctx) {
    const st = x.status === "BLOCK" || x.status === "failed" || x.status === "FAIL" ? "bad" : x.kind === "approval" ? "ok" : x.kind === "rejection" ? "bad" : "off";
    const who = x.group === "owner" ? "You" : x.group === "people" ? (x.actor || "owner") : x.group === "meta" ? (x.actor || "Meta") : "Agent";
    const title = h("span", { class: "tr-htt" }, x.title);
    if (x.detail) K.tip(title, { title: HK[x.kind] || x.kind, body: x.detail });
    return h("li", { class: ["tr-hr", "g-" + x.group] },
      h("span", { class: ["tr-av", "g-" + x.group], "aria-hidden": "true" }, String(who).charAt(0).toUpperCase()),
      h("span", { class: "tr-ht" }, h("b", { class: "tr-who" }, who), h("span", { class: "tr-hk" }, (HK[x.kind] || x.kind).toLowerCase()), st !== "off" ? dot(st, x.status || x.kind) : null, title,
        x.ticket_id ? h("code", null, x.ticket_id) : null,
        x.money ? h("span", { class: "num muted" }, `${fmt.inr(x.money)}/mo`) : null,
        x.trace ? h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, x.trace) }, "Open run") : null),
      h("span", { class: "tr-t num" }, hhmm(x.at)));
  }

  /* ================================================================== 4. Evals */
  function evalsTab(el, ctx) {
    K.skeleton(el, "dashboard");
    return Promise.all([ctx.api("/api/evals"), ctx.api("/api/evals/gate").catch(() => null)])
      .then(([d, g]) => paintEvals(el, d, g, ctx), fail(el, "Could not read the evals"));
  }

  /* the release gate: unit tests, saved cases, 7 days of run checks */
  const PART = { unit_tests: "Unit tests", eval_cases: "Saved cases", run_checks: "Run checks, 7 days" };
  function gateBody(box, g, ctx) {
    const last = g.last;
    const running = g.state && g.state.state === "running";
    const run = (tests) => async (ev) => {
      const b = ev.currentTarget;
      b.disabled = true;
      try {
        await ctx.api("/api/evals/gate/run", { method: "POST", body: { tests } });
        const poll = async () => {
          const ng = await ctx.api("/api/evals/gate");
          if (ng.state && ng.state.state === "running") { gateBody(box, ng, ctx); return setTimeout(poll, 3000); }
          K.toast(ng.state.message || "Done", ng.last && ng.last.passed ? "ok" : "warn");
          gateBody(box, ng, ctx);
        };
        setTimeout(poll, 1200);
      } catch (e) { K.toast(e.message, "err"); b.disabled = false; }
    };
    const btnRun = h("button", { type: "button", class: "btn primary sm", "data-role": "editor", disabled: running || null, onclick: run("run") }, running ? "Running…" : "Run the gate");
    const btnRec = h("button", { type: "button", class: "btn line sm", "data-role": "editor", disabled: running || null, onclick: run("recorded"),
      title: "Uses the last unit-test run for this exact code instead of running the tests again" }, "Recorded tests");
    const parts = last ? Object.entries(last.parts || {}).map(([k, p]) => {
      const detail = k === "unit_tests" ? (p.counts && Object.keys(p.counts).length ? Object.entries(p.counts).map(([a, n]) => `${n} ${a}`).join(", ") : p.why || (p.passed ? "passed" : "failed"))
        : k === "eval_cases" ? (p.cases ? `${p.pass} / ${p.cases}` : p.why || "no cases") : `${(p.open_failures || []).length} open in ${p.runs || 0} runs` + (p.acknowledged ? `, ${p.acknowledged} accepted` : "");
      const name = window.UI.why(h("b", { tabindex: "0" }, PART[k] || k), { label: PART[k], why: (g.parts_why || {})[k] });
      const li = h("li", { class: "tr-row" }, dot(p.passed ? "ok" : "bad", p.passed ? "pass" : "fail"), name, h("span", { class: "grow" }),
        h("span", { class: "num muted" }, detail), h("span", { class: "tr-v" }, p.passed ? "pass" : "fail"));
      if (!p.passed && p.why) K.tip(li, p.why);
      return li;
    }) : [];
    const open = (g.run_checks_now && g.run_checks_now.open) || [];
    const fails = open.map((fx) => {
      const accept = h("button", { type: "button", class: "btn text sm", "data-role": "editor" }, "Accept…");
      accept.addEventListener("click", () => {
        const why = h("textarea", { class: "field", rows: 3, placeholder: "Why this failure is fine (it goes in the log)", "aria-label": "Why" });
        window.UI.modal({ title: `Accept ${fx.check.replace(/_/g, " ")}`, body: (m) => m.append(h("p", { class: "tr-d" }, fx.detail || ""), why), actions: [
          { label: "Cancel", kind: "text" },
          { label: "Accept", kind: "primary", onClick: async () => {
            try { await ctx.api("/api/evals/gate/ack", { method: "POST", body: { trace: fx.trace, check: fx.check, why: why.value } }); K.toast("Accepted. Run the gate again.", "ok"); gateBody(box, await ctx.api("/api/evals/gate"), ctx); }
            catch (e) { K.toast(e.message, "err"); return false; }
          } }] });
      });
      const chip = window.UI.why(h("span", { class: "tr-rc bad", tabindex: "0" }, dot("bad", "failed"), fx.check.replace(/_/g, " ")), { label: fx.check, what: (g.what || {})[fx.check], why: (g.why || {})[fx.check] });
      const li = h("li", { class: "tr-row" }, chip, h("span", { class: "muted num" }, `${KIND(fx.kind)} · ${when(fx.started)}`), h("span", { class: "grow" }),
        h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, fx.trace) }, "Open run"), accept);
      if (fx.detail) K.tip(li, fx.detail);
      return li;
    });
    const hist = (g.history || []).slice(0, 12).reverse();
    box.replaceChildren(
      h("div", { class: "tr-gtop" },
        h("span", { class: "tr-gst" }, last && !running ? dot(last.passed ? "ok" : "bad", last.passed ? "passed" : "not passed") : null,
          h("b", null, running ? "Running" : last ? (last.passed ? "Passed" : "Not passed") : "Not run yet"),
          last ? h("span", { class: "muted num" }, `${when(last.at)}${last.version ? " · " + last.version : ""}`) : null),
        hist.length ? h("span", { class: "tr-ghist", "aria-label": "Recent gate results, oldest first" }, hist.map((x) => { const i = h("i", { class: x.passed ? "ok" : "bad" }); K.tip(i, `${when(x.at)} · ${x.passed ? "passed" : "not passed"} · ${x.by}`); return i; })) : null,
        h("span", { class: "grow" }), btnRec, btnRun),
      parts.length ? h("ul", { class: "tr-rows" }, parts) : "",
      fails.length ? h("div", null, h("h3", { class: "tr-gh" }, "Open run-check failures"), h("ul", { class: "tr-rows" }, fails)) : "");
  }

  function runEvals(ctx, el, btn, g) {
    btn.disabled = true; btn.textContent = "Running…";
    return ctx.api("/api/evals/run", { method: "POST", body: { seed: true } }).then((r) => {
      const s = r.seeded || {};
      K.toast(`${r.run.passed} of ${r.run.cases} cases pass` + (s.added ? `; ${s.added} new from the ledger` : ""), r.run.newly_failing.length ? "warn" : "ok");
      paintEvals(el, r.summary, g, ctx);
    }, (e) => { K.toast(e.message, "err"); btn.disabled = false; btn.textContent = "Run evals"; });
  }

  function paintEvals(el, d, g, ctx) {
    const btn = h("button", { type: "button", class: "btn primary sm", "data-role": "editor" }, d.cases ? "Run evals" : "Save cases and run");
    btn.addEventListener("click", () => runEvals(ctx, el, btn, g));
    const help = "A case is a past day from the decision ledger with an answer known to be right: a change you approved or turned down, or what the hard rules said about a proposal that day, rule by rule. Each run re-checks every case with the rules this console runs now, and records the rules and prompts version. No model grades anything.";
    const runs = d.runs || [];
    const lr = d.last_run || runs[runs.length - 1] || null;
    const nf = (d.latest || []).filter((r) => r.newly_failing);
    const failing = (d.latest || []).filter((r) => !r.pass);
    const gl = g && g.last;
    el.replaceChildren(K.takeaway({
      verdict: !d.cases ? "neutral" : nf.length || (gl && !gl.passed) ? "bad" : d.needs_run ? "attention" : "good",
      status: !d.cases ? "No cases yet" : d.needs_run ? "Rules changed: run again" : nf.length ? `${nf.length} newly failing` : "All stable",
      numbers: [
        { id: "ev-rate", label: "Pass rate", value: lr ? fmt.pct(lr.rate) : "—", sub: lr ? `${lr.passed} / ${lr.cases}` : null,
          spark: runs.map((r) => r.rate), labels: runs.map((r) => day(r.at)), sparkFmt: (v) => fmt.pct(v), help },
        { id: "ev-cases", label: "Cases", num: d.cases || 0, fmt: fmt.num, sub: d.not_run_yet ? `${d.not_run_yet} new` : Object.keys(d.by_source || {}).map((k) => (k === "owner_label" ? "your decisions" : "rule outcomes")).join(", ") || null },
        { id: "ev-nf", label: "Newly failing", num: nf.length, fmt: fmt.num, sub: `${failing.length} failing in all`,
          help: "Cases that passed on the run before and fail now: a change to the rules or prompts changed a past answer." },
        { id: "ev-gate", label: "Release gate", value: gl ? (gl.passed ? "Passed" : "Not passed") : "Not run", sub: gl ? fmt.date(day(gl.at)) : null,
          help: "A pack version can be promoted or bundled only when the unit tests, the saved cases and the run checks on the last 7 days all pass." },
        { id: "ev-runs", label: "Eval runs", num: runs.length, fmt: fmt.num, sub: lr ? `v ${lr.version}` : null },
      ],
    }));
    const chart = h("div");
    if (runs.length) window.UI.charts.line(chart, [{ name: "Pass rate", points: runs.map((r, i) => ({ x: i + 1, y: r.rate })) }],
      { yFmt: (v) => fmt.pct(v), xFmt: (x) => { const r = runs[x - 1]; return r ? `${when(r.at)} · ${r.version}` : String(x); }, height: 220, yMin: 0, yMax: 1, label: "Pass rate per eval run" });
    else K.emptyState(chart, { art: "chart", title: "No eval run yet", action: { label: "Run evals", onClick: () => btn.click() } });
    const split = h("div");
    if (d.cases) K.charts.donut(split, [{ name: "Pass", value: (d.latest || []).length - failing.length, color: "var(--pos)" }, { name: "Fail", value: failing.length, color: "var(--neg)" }],
      { center: lr ? fmt.pct(lr.rate) : "—", sub: "pass", size: 132, label: "Cases passing and failing on the last run" });
    else K.emptyState(split, { art: "box", title: "No cases yet" });
    const gateBox = h("div", { class: "tr-gate" });
    if (g) gateBody(gateBox, g, ctx); else K.emptyState(gateBox, { art: "search", title: "Could not read the release gate" });
    K.layout(el, "traces-evals", [
      K.card({ id: "rate", title: "Pass rate over time", span: 8, hero: true, tools: [btn], body: chart, help }),
      K.card({ id: "split", title: "Last run", span: 4, body: split, help: "Cases passing and failing on the last eval run." }),
      K.card({ id: "gate", title: "Release gate", span: 12, body: gateBox,
        help: "Unit tests, saved cases and the run checks on the last 7 days must all pass before a pack version is promoted or bundled. A failed run check you accept (with a reason) no longer blocks it. The dots are the last gate results." }),
      K.card({ id: "newly", title: "Newly failing", span: 12, sub: String(nf.length), help: "Cases that passed on the run before and fail now. Check each one is on purpose.",
        body: nf.length ? h("ul", { class: "tr-cases" }, nf.map(caseRow)) : K.emptyState(null, { art: "calm", title: failing.length ? `None new · ${failing.length} still failing` : "None" }) }),
      casesCard(d),
      rubricCard(d.rubric),
    ]);
  }

  function caseRow(r) {
    const li = h("li", { class: "tr-case" },
      dot(r.pass ? "ok" : "bad", r.pass ? "pass" : "fail"),
      h("span", { class: "tr-ct" }, r.title || r.id),
      h("span", { class: "tr-src" }, r.source === "owner_label" ? "yours" : "rule"),
      h("span", { class: "tr-rr" }, (r.rules || []).filter((x) => x.status !== "PASS").slice(0, 3).map((x) => window.UI.why(h("span", { class: ["tr-rc", tone(x.status)] }, dot(tone(x.status), x.status), x.label), x.why)),
        (r.rules || []).length ? (() => { const n = h("span", { class: "tr-src num" }, `${(r.rules || []).filter((x) => x.status === "PASS").length}/${r.rules.length} rules`);
          K.tip(n, { title: "Rules on the day", body: r.rules.map((x) => `${x.label}: ${String(x.status).toLowerCase()}`).join(" · ") }); return n; })() : null),
      h("span", { class: "muted num tr-cd" }, r.day ? fmt.date(r.day) : ""));
    K.tip(li.querySelector(".tr-ct"), { title: r.ticket_id || r.id, body: [r.why, r.label_from ? "Label from " + r.label_from : null].filter(Boolean).join(" · ") });
    return li;
  }

  function casesCard(d) {
    const rows = (d.latest || []).slice().sort((a, b) => (a.pass === b.pass ? String(b.day).localeCompare(String(a.day)) : a.pass ? 1 : -1));
    let shown = 20;
    const ul = h("ul", { class: "tr-cases" });
    const more = h("button", { type: "button", class: "btn line sm" }, "Show more");
    const paint = () => { ul.replaceChildren(...rows.slice(0, shown).map(caseRow)); more.hidden = shown >= rows.length; };
    more.addEventListener("click", () => { shown += 40; paint(); });
    paint();
    return K.card({ id: "cases", title: "Cases on the last run", span: 12, sub: String(rows.length),
      help: "Failing cases first. Each rule chip shows what that rule said on the day; hover it for what the rule checks and why it matters. Hover a case for its label.",
      body: rows.length ? h("div", null, ul, rows.length > shown ? h("div", { class: "tr-page" }, more) : null) : K.emptyState(null, { art: "inbox", title: "No run yet" }) });
  }

  function rubricCard(rubric) {
    const list = (rubric || []).map((r) => {
      const name = h("span", { class: "tr-rid num" }, r.id);
      window.UI.why(name, r);
      return h("li", { class: "tr-rb" }, h("span", { class: ["tr-rdot", r.hard ? "hard" : "on"], "aria-label": r.hard ? "checked in code" : "guide" }), name, h("span", { class: "tr-rw" }, r.what),
        h("span", { class: "muted num" }, r.cases ? `${r.cases} checks` : ""));
    });
    return K.card({ id: "rubric", title: "Rubric", span: 12, sub: String(list.length),
      help: "The rules every answer is held to, in the pack's own words. A filled dot is checked in code and can never be overridden; a hollow one is guidance. Hover a rule number for what it checks and why.",
      body: list.length ? h("ul", { class: "tr-rubric" }, list) : K.emptyState(null, { art: "box", title: "No rubric" }) });
  }

  window.SCREENS.push({ id: "traces", label: "Traces", icon: ICON, render, keywords: "runs evals history steps overview",
    about: "What the agent ran, step by step, and what it cost; one history of everyone's moves; and the saved evals that check its past answers." });
})();
