/* Traces: what the agent did, step by step; one history of everyone's moves; and the saved evals.
   Three tabs (#traces, #traces/history, #traces/evals; #traces/run/<id> opens one run):
   1. Runs: runs per day for 30 days (grey; a failed run is a red tick), then every traced run, newest first: the daily
      run, always-on ticks, console buttons, Claude calls, eval runs. Choose one for its inputs, then its steps as a
      vertical stepper: each tool call, each rule check (green pass, red block, hollow not checked) with the rule's own
      "why", each proposal and its route, the cost and the outcome. No runs yet: the screen says so, and offers the
      daily run with dry run on (nothing sent) when that is safe.
   2. History: agent proposals and actions (the decision ledger), your approvals and rejections, people's instructions
      and notes (memory), and Meta's own changes (Ads Manager's activity log). Filter by who, kind, dates or words; pages.
   3. Evals: saved cases (past days with a known right answer: your labelled decisions, and the rules' past verdicts),
      the pass rate on every run with the rules and prompts version, cases that newly fail, and the rubric with each
      rule's "why". Run evals adds new ledger cases first. No model grades anything.
   4. Overview (#traces/overview): today, 7 days or 30 days from the one meter: runs, errors and spend; each tool's
      calls, errors, average time and spend; each model's calls and spend; memory calls; the slowest steps; run checks
      that failed; today's spend against the budget caps.
   A run's drawer also shows its timeline (each step on the run's own time axis, the slowest marked, failed steps red),
   its run checks as chips with their "why", the raw JSON, and Review (owner only, off unless act.review_runs: a
   model's view). The Evals tab starts with the release gate: unit tests, saved cases and 7 days of run checks.
   Reads GET /api/traces, /api/trace/<id>, /api/history, /api/evals, /api/traces/overview, /api/evals/gate. Writes POST
   /api/evals/run, /api/traces/dry_run, /api/evals/gate/run, /api/evals/gate/ack, /api/traces/<id>/review. */
(() => {
  "use strict";
  const { h, fmt, info } = window.UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="5" r="2"/><circle cx="6" cy="12" r="2"/><circle cx="6" cy="19" r="2"/><path d="M6 7v3M6 14v3M11 5h9M11 12h9M11 19h6"/></svg>';
  const TABS = [{ value: "runs", label: "Runs" }, { value: "overview", label: "Overview" }, { value: "history", label: "History" }, { value: "evals", label: "Evals" }];
  const ms = (v) => (v === null || v === undefined ? "—" : v >= 60000 ? `${(v / 60000).toFixed(1)}m` : v >= 1000 ? `${(v / 1000).toFixed(v >= 10000 ? 0 : 1)}s` : `${Math.round(v)}ms`);
  const usdK = (v) => (v === null || v === undefined ? "—" : "$" + (+v).toFixed(v && v < 0.1 ? 3 : 2));
  const day = (at) => String(at || "").slice(0, 10);
  const hhmm = (at) => String(at || "").slice(11, 16);
  const when = (at) => (at ? `${fmt.date(day(at))} ${hhmm(at)}` : "—");
  const usd = (v) => (v ? "$" + (+v).toFixed(v < 0.1 ? 3 : 2) : "—");
  const KIND = (k) => {
    const s = String(k || "");
    if (s === "daily_run") return "Daily run";
    if (s === "claude_call") return "Claude call";
    if (s === "evals") return "Eval run";
    if (s.startsWith("tick:")) return "Always-on · " + s.slice(5).replace(/^job:/, "").replace(/^watch:/, "watch ").replace(/_/g, " ");
    if (s.startsWith("button:")) return "Button · " + s.slice(7).replace(/_/g, " ");
    return s.replace(/_/g, " ");
  };
  const tone = (st) => (st === "done" || st === "PASS" ? "ok" : st === "failed" || st === "BLOCK" ? "bad" : "off");
  const dot = (t, label) => h("i", { class: ["tr-dot", t], role: "img", "aria-label": label || t });

  function render(el, ctx) {
    el.classList.add("tr");
    const [tab0, a, b] = ctx.params || [];
    const tab = TABS.some((t) => t.value === tab0) ? tab0 : "runs";
    const bar = h("div", { class: "tr-tabs" });
    const body = h("div", { class: "tr-body" });
    el.replaceChildren(bar, body);
    window.UI.charts.segmented(bar, TABS, tab, (v) => ctx.go(v === "runs" ? "traces" : "traces/" + v), { label: "Traces tabs" });
    if (tab === "history") return historyTab(body, ctx);
    if (tab === "evals") return evalsTab(body, ctx);
    if (tab === "overview") return overviewTab(body, ctx);
    return runsTab(body, ctx, a === "run" ? b : (tab0 === "run" ? a : null));
  }

  /* ================================================================== 4. Overview (the one meter) */
  function overviewTab(el, ctx) {
    let days = 1;
    const bar = h("div", { class: "tr-ovbar" });
    const out = h("div", { class: "tr-body" });
    el.replaceChildren(bar, out);
    window.UI.charts.segmented(bar, [{ value: 1, label: "Today" }, { value: 7, label: "7 days" }, { value: 30, label: "30 days" }], days,
      (v) => { days = v; load(); }, { label: "Period", small: true });
    function load() {
      window.UI.skeleton(out, ["row", "row", "row"]);
      return ctx.api(`/api/traces/overview?days=${days}`).then(paint, (e) => window.UI.empty(out, { title: "Could not read the overview", hint: e.message, icon: "error" }));
    }
    function table(cols, rows, label) {
      return h("div", { class: "tr-tw" }, h("table", { class: "led", "aria-label": label },
        h("thead", null, h("tr", null, cols.map((c, i) => h("th", { scope: "col", class: i ? "n" : null }, c)))),
        h("tbody", null, rows)));
    }
    function card(title, help, n, content) {
      return h("section", { class: "card", "aria-label": title },
        h("div", { class: "card-h" }, h("h2", null, title, n !== undefined ? h("span", { class: "n num" }, String(n)) : null), help ? info(help) : null), content);
    }
    function kpi(label, value, sub, bad) {
      return h("div", { class: "kpi" }, h("span", { class: "kpi-l" }, label), h("span", { class: ["kpi-v", "num", bad && "neg"] }, value),
        sub ? h("span", { class: "tr-sub", style: { gridColumn: "1/-1" } }, sub) : null);
    }
    function paint(d) {
      const b = d.budget || {};
      const span = d.days === 1 ? "today" : `the last ${d.days} days`;
      const say = `${d.runs} runs ${span}` + (d.errors ? `, ${d.errors} failed` : ", none failed") + `; ${usdK(d.spend_usd)} of Claude.`
        + (b.over ? ` Over budget: ${b.why}.` : "");
      const kpis = h("div", { class: "kpis" },
        kpi("Runs", fmt.num(d.runs), (d.by_kind || []).slice(0, 3).map((k) => `${KIND(k.kind)} ${k.runs}`).join(" · ")),
        kpi("Errors", fmt.num(d.errors), `${d.error_steps} failed steps`, d.errors > 0),
        kpi("Claude spend", usdK(d.spend_usd), "Claude's own figure per call"),
        kpi("Memory calls", fmt.num(d.memory.calls), d.memory.errors ? `${d.memory.errors} failed` : "reads, writes, reflect", d.memory.errors > 0),
        kpi("Today vs the cap", `${usdK(b.spent_today_usd)} / ${usdK(b.day_cap_usd)}`, `per run ${usdK(b.run_cap_usd)}`, !!b.over));
      const tools = (d.tools || []).map((r) => h("tr", null, h("td", null, r.name), h("td", { class: "n" }, fmt.num(r.calls)),
        h("td", { class: ["n", r.errors && "neg"] }, fmt.num(r.errors)), h("td", { class: "n" }, ms(r.avg_ms)), h("td", { class: "n" }, usdK(r.usd))));
      const models = (d.models || []).map((r) => h("tr", null, h("td", null, r.model), h("td", { class: "n" }, fmt.num(r.calls)),
        h("td", { class: ["n", r.errors && "neg"] }, fmt.num(r.errors)), h("td", { class: "n" }, ms(r.avg_ms)),
        h("td", { class: "n" }, r.tokens_in !== undefined ? `${fmt.num(r.tokens_in)} / ${fmt.num(r.tokens_out || 0)}` : "—"), h("td", { class: "n" }, usdK(r.usd))));
      const mem = (d.memory.by_name || []).map((r) => h("tr", null, h("td", null, r.name.replace(/_/g, " ")), h("td", { class: "n" }, fmt.num(r.calls)),
        h("td", { class: ["n", r.errors && "neg"] }, fmt.num(r.errors)), h("td", { class: "n" }, ms(r.avg_ms))));
      const slow = (d.slowest || []).map((r) => {
        const tr = h("tr", { tabindex: "0", class: "tr-click", "aria-label": `${r.name}, ${ms(r.ms)}. Open its run.` },
          h("td", null, h("span", { class: "tr-st" }, dot(r.ok === false ? "bad" : r.ok ? "ok" : "off", r.ok === false ? "failed" : "ok"), r.name)),
          h("td", { class: "n" }, KIND(r.kind)), h("td", { class: "n" }, when(r.at)), h("td", { class: "n" }, ms(r.ms) + (r.timing === "after the run" ? " *" : "")));
        const open = () => openRun(ctx, r.trace);
        tr.addEventListener("click", open);
        tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
        return tr;
      });
      const checks = (d.checks_failed || []).map((c) => h("li", { class: "tr-case bad" }, h("div", { class: "tr-l" }, dot("bad", "failed"),
        h("b", null, c.id.replace(/_/g, " ")), h("span", { class: "muted num" }, `${c.runs} run(s)`), h("span", { class: "grow" }),
        ...c.traces.slice(0, 3).map((t) => h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, t) }, "Open run")))));
      const none = (t) => h("p", { class: "muted tr-none" }, t);
      out.replaceChildren(
        h("section", { class: "card tr-hero", "aria-label": "Summary" }, h("div", { class: "card-h" }, h("h2", null, "What it ran and what it cost"),
          info("Every Claude call, tool call and memory call goes through one meter: start, end, duration, model, tokens where Claude reports them, and dollars from Claude's own total_cost_usd (the notional price on a plan). A call without a figure shows —, never an estimate.")),
          h("p", { class: ["tr-say", (d.errors || b.over) && "bad"] }, say), kpis),
        card("Tools", "Meta MCP calls, Metabase, Sheets, the cost index, scripts. Avg is the average time of calls that were timed.", (d.tools || []).length,
          tools.length ? table(["Tool", "Calls", "Errors", "Avg", "Spend"], tools, "Tools") : none("No tool calls in this period.")),
        card("Models", "Claude calls by model: the console's headless runs, the always-on agent's questions and run reviews.", (d.models || []).length,
          models.length ? table(["Model", "Calls", "Errors", "Avg", "Tokens in / out", "Spend"], models, "Models") : none("No Claude calls in this period.")),
        card("Memory calls", "Working-memory reads, fact writes and the nightly reflect. Calls made outside a run are counted too.", d.memory.calls,
          mem.length ? table(["Call", "Calls", "Errors", "Avg"], mem, "Memory calls") : none("No memory calls in this period.")),
        card("Slowest steps", "The ten longest steps. * means the step was written after the run ended, so its time is the phase's, not its own.", (d.slowest || []).length,
          slow.length ? h("div", { class: "tr-list" }, table(["Step", "Run", "When", "Took"], slow, "Slowest steps")) : none("No timed steps in this period.")),
        card("Run checks that failed", "Deterministic checks on every finished run: spend claims, duplicates, numbers from the data, errors handled, budget and safety switches. Open a run for each check's why.", (d.checks_failed || []).length,
          checks.length ? h("ul", { class: "tr-cases" }, checks) : none("None. Every run check passed or did not apply.")));
    }
    return load();
  }

  /* ================================================================== 1. Runs */
  function runsTab(el, ctx, openId) {
    window.UI.skeleton(el, ["big", "row", "row", "row"]);
    let filter = { kind: "", status: "" }, offset = 0;
    const load = () => ctx.api(`/api/traces?limit=50&offset=${offset}` + (filter.kind ? `&kind=${encodeURIComponent(filter.kind)}` : "")
      + (filter.status ? `&status=${filter.status}` : ""));
    return Promise.all([load(), ctx.api("/api/traces?limit=500")]).then(([d, all]) => {
      if (!all.total) return noRuns(el, ctx, d.dry_run);
      paint(d, all);
      if (openId) openRun(ctx, openId);
    }, (e) => window.UI.empty(el, { title: "Could not read the runs", hint: e.message, icon: "error" }));

    function paint(d, all) {
      el.replaceChildren(hero(all.items, d.dry_run, ctx), list(d, all));
    }
    function list(d, all) {
      const box = h("section", { class: "card tr-list", "aria-label": "Runs" });
      const kinds = Object.entries(all.kinds || {}).sort((x, y) => y[1] - x[1]);
      const groups = {};
      for (const [k, n] of kinds) { const g = k.split(":")[0]; groups[g] = (groups[g] || 0) + n; }
      const chips = h("div", { class: "tr-chips", role: "group", "aria-label": "Show kinds" },
        h("button", { type: "button", class: "tr-chip", "aria-pressed": String(!filter.kind), onclick: () => refilter("") }, "All", h("b", { class: "num" }, String(all.total))),
        Object.entries(groups).map(([g, n]) => h("button", { type: "button", class: "tr-chip", "aria-pressed": String(filter.kind === g),
          onclick: () => refilter(g) }, { daily_run: "Daily runs", tick: "Always-on", button: "Buttons", claude_call: "Claude calls", evals: "Evals" }[g] || g, h("b", { class: "num" }, String(n)))),
        h("span", { class: "grow" }),
        h("button", { type: "button", class: "tr-chip", "aria-pressed": String(filter.status === "failed"), onclick: () => { filter.status = filter.status === "failed" ? "" : "failed"; offset = 0; reload(); } }, "Failed only"));
      const rows = d.items.map((r) => {
        const tr = h("tr", { tabindex: "0", "aria-label": `${KIND(r.kind)}, ${when(r.started)}, ${r.status}. Open its steps.` },
          h("td", { class: "num" }, when(r.started)),
          h("td", null, h("span", { class: "tr-st" }, dot(tone(r.status), r.status), KIND(r.kind))),
          h("td", { class: "tr-sum" }, r.summary || h("span", { class: "muted" }, `${r.steps} steps`)),
          h("td", { class: "n" }, String(r.steps)),
          h("td", { class: "n" }, r.rules_pass || r.rules_block ? h("span", null, h("b", null, String(r.rules_pass)), " / ", h("b", { class: r.rules_block ? "neg" : null }, String(r.rules_block))) : "—"),
          h("td", { class: "n" }, String(r.tools || 0)),
          h("td", { class: "n" }, usd(r.cost_usd)),
          h("td", { class: "n" }, r.seconds === null || r.seconds === undefined ? "—" : `${(+r.seconds).toFixed(r.seconds < 10 ? 1 : 0)}s`));
        const open = () => openRun(ctx, r.id);
        tr.addEventListener("click", open);
        tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
        return tr;
      });
      const more = d.total > offset + d.items.length || offset > 0 ? h("div", { class: "tr-page" },
        h("button", { type: "button", class: "btn line sm", disabled: offset === 0 || null, onclick: () => { offset = Math.max(0, offset - 50); reload(); } }, "Newer"),
        h("span", { class: "muted num" }, `${offset + 1}–${offset + d.items.length} of ${d.total}`),
        h("button", { type: "button", class: "btn line sm", disabled: offset + d.items.length >= d.total || null, onclick: () => { offset += 50; reload(); } }, "Older")) : null;
      box.append(h("div", { class: "card-h" }, h("h2", null, "Runs", h("span", { class: "n num" }, String(d.total))),
        info("Every run the agent made: the daily run, always-on ticks (a watch that found nothing keeps no record), console buttons, Claude calls and eval runs. Rules shows checks passed / blocked. Cost is what the Claude calls in the run would cost (notional on a plan).")),
        chips, d.items.length ? h("div", { class: "tr-tw" }, h("table", { class: "led" },
          h("thead", null, h("tr", null, ["When", "Run", "Outcome", "Steps", "Rules", "Tools", "Cost", "Time"].map((c, i) => h("th", { scope: "col", class: i >= 3 ? "n" : null }, c)))),
          h("tbody", null, rows))) : h("p", { class: "muted tr-none" }, "No runs match."), more || "");
      return box;
    }
    function refilter(k) { filter.kind = k; offset = 0; reload(); }
    function reload() { load().then((d) => ctx.api("/api/traces?limit=500").then((all) => paint(d, all))).catch((e) => window.UI.toast(e.message, "err")); }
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
          window.UI.toast(d.dry_run.message || "Done", d.dry_run.state === "failed" ? "err" : "ok");
          after && after(d.dry_run);
        };
        setTimeout(poll, 2500);
      } catch (e) { window.UI.toast(e.message, "err"); b.disabled = false; b.textContent = "Run a dry run now"; }
    });
    return h("span", { class: "tr-dry" }, b, info(av.ok ? av.what : av.why, { label: "About the dry run" }));
  }

  function noRuns(el, ctx, dr) {
    const av = (dr && dr.available) || {};
    window.UI.empty(el, { title: "No runs traced yet", icon: "empty",
      hint: av.ok ? "Runs are recorded from now on: the daily run, always-on ticks, console buttons and Claude calls. Nothing older is made up. You can start the daily run now with dry run on: nothing goes to Meta and no message is sent."
        : "Runs are recorded from now on: the daily run, always-on ticks, console buttons and Claude calls. Nothing older is made up." + (av.why ? ` A dry run cannot start here: ${av.why}.` : "") });
    const btn = dryButton(dr, ctx, () => ctx.go("traces"));
    if (btn) el.querySelector(".empty").append(btn);
  }

  function hero(items, dr, ctx) {
    const last = items.length ? day(items[0].started) : window.UI.dates.iso(Date.now());
    const span = [];
    for (let d = window.UI.dates.add(last, -29); d <= last; d = window.UI.dates.add(d, 1)) span.push(d);
    const by = new Map(span.map((d) => [d, { n: 0, bad: 0, cost: 0 }]));
    for (const r of items) { const b = by.get(day(r.started)); if (b) { b.n++; if (r.status === "failed") b.bad++; b.cost += +r.cost_usd || 0; } }
    const peak = Math.max(1, ...[...by.values()].map((b) => b.n));
    const n30 = [...by.values()].reduce((a, b) => a + b.n, 0), bad = [...by.values()].reduce((a, b) => a + b.bad, 0);
    const cost = [...by.values()].reduce((a, b) => a + b.cost, 0);
    const daily = items.find((r) => r.kind === "daily_run");
    const cols = h("div", { class: "tr-cols", role: "img", "aria-label": `Runs per day for 30 days: ${n30} runs, ${bad} failed` },
      span.map((d, i) => {
        const b = by.get(d);
        const c = h("span", { class: "tr-col" }, h("span", { class: "tr-bar", style: { height: ((b.n / peak) * 100).toFixed(1) + "%" } },
          b.bad ? h("i", { class: "bad", style: { flexGrow: String(b.bad) } }) : null, b.n - b.bad ? h("i", { style: { flexGrow: String(b.n - b.bad) } }) : null),
          h("small", { class: "num" }, i === 0 || i === span.length - 1 ? fmt.date(d) : ""));
        if (b.n) window.UI.hover(c, () => window.UI.tip.rows(fmt.date(d), [{ value: String(b.n), name: "runs", color: "var(--s5)" },
          ...(b.bad ? [{ value: String(b.bad), name: "failed", color: "var(--neg)" }] : []), ...(b.cost ? [{ value: usd(b.cost), name: "Claude cost", color: "transparent" }] : [])]));
        return c;
      }));
    const say = `${n30} runs in 30 days` + (bad ? `, ${bad} failed` : ", none failed") + (cost ? `, ${usd(cost)} of Claude time` : ", no Claude cost")
      + (daily ? `. Last daily run ${when(daily.started)}: ${daily.summary || daily.status}.` : ". No daily run traced yet.");
    return h("section", { class: "card tr-hero", "aria-label": "Runs per day" },
      h("div", { class: "card-h" }, h("h2", null, "What the agent ran"), info("One column a day, last 30 days. A red part is a run that failed. Hover a day for the count and the cost."),
        h("span", { class: "grow" }), dryButton(dr, ctx, () => ctx.go("traces"))),
      h("p", { class: ["tr-say", bad && "bad"] }, say), cols);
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
    b.replaceChildren(head, checksSec(r), timelineSec(r), reviewSec(r, b, ctx), ins, extra || "",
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
      } catch (e) { window.UI.toast(e.message, "err"); btn.disabled = false; btn.textContent = "Review"; }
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

  /* ================================================================== 2. History */
  const WHO = [{ value: "", label: "Everyone" }, { value: "agent", label: "Agent" }, { value: "owner", label: "You" }, { value: "people", label: "Instructions" }, { value: "meta", label: "Meta" }];
  const HK = { proposal: "Proposed", check: "Checked", executed: "Done", outcome: "Measured", run: "Agent run", trace: "Run", approval: "Approved",
    rejection: "Turned down", autonomy: "Control", rule: "Rule", instruction: "Instruction", note: "Note", fact: "Told it", meta_change: "Meta change" };

  function historyTab(el, ctx) {
    const f = { who: "", kind: "", q: "", from: "", to: "", offset: 0, days: 90 };
    const top = h("section", { class: "card tr-hf", "aria-label": "Filters" });
    const out = h("section", { class: "card tr-hl", "aria-label": "History" });
    el.replaceChildren(top, out);
    const whoBox = h("div");
    window.UI.charts.segmented(whoBox, WHO, "", (v) => { f.who = v; f.offset = 0; load(); }, { label: "Who", small: true });
    const q = h("input", { type: "search", class: "field", placeholder: "Search words, ticket or campaign", "aria-label": "Search history" });
    let qt = 0;
    q.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { f.q = q.value.trim(); f.offset = 0; load(); }, 250); });
    const from = h("input", { type: "date", class: "field", "aria-label": "From" }), to = h("input", { type: "date", class: "field", "aria-label": "To" });
    from.addEventListener("change", () => { f.from = from.value; f.offset = 0; load(); });
    to.addEventListener("change", () => { f.to = to.value; f.offset = 0; load(); });
    const days = h("div");
    window.UI.charts.segmented(days, [{ value: 30, label: "Meta 30d" }, { value: 90, label: "90d" }, { value: 365, label: "1y" }, { value: 3650, label: "All" }], 90,
      (v) => { f.days = v; f.offset = 0; load(); }, { label: "How much of Meta's activity log", small: true });
    const chips = h("div", { class: "tr-chips", role: "group", "aria-label": "Kinds" });
    top.append(h("div", { class: "card-h" }, h("h2", null, "History"),
      info("One timeline: what the agent proposed and did (the decision ledger and its traced runs), what you approved or turned down, what people told it (notes, the instructions log, owner facts in its memory), and what Meta shows changed in Ads Manager (the activity log; choose how far back). Emails are shown masked.")),
      h("div", { class: "tr-frow" }, whoBox, q, from, to, days), chips);
    out.append(h("p", { class: "muted" }, "Loading…"));
    function load() {
      const qs = new URLSearchParams({ limit: 60, offset: f.offset, activity_days: f.days });
      for (const k of ["who", "kind", "q", "from", "to"]) if (f[k]) qs.set(k, f[k]);
      return ctx.api("/api/history?" + qs).then(paint, (e) => window.UI.empty(out, { title: "Could not read the history", hint: e.message, icon: "error" }));
    }
    function paint(d) {
      chips.replaceChildren(h("button", { type: "button", class: "tr-chip", "aria-pressed": String(!f.kind), onclick: () => { f.kind = ""; f.offset = 0; load(); } }, "All kinds"),
        ...d.kinds.filter((k) => d.counts[k]).map((k) => h("button", { type: "button", class: "tr-chip", "aria-pressed": String(f.kind === k),
          onclick: () => { f.kind = f.kind === k ? "" : k; f.offset = 0; load(); } }, HK[k] || k, h("b", { class: "num" }, String(d.counts[k])))));
      if (!d.total) { window.UI.empty(out, { title: "Nothing matches", hint: "Try fewer filters, or a longer stretch of Meta's activity log." }); return; }
      const g = d.groups || {};
      const byDay = new Map();
      for (const x of d.items) { const k = day(x.at); if (!byDay.has(k)) byDay.set(k, []); byDay.get(k).push(x); }
      out.replaceChildren(
        h("div", { class: "card-h" }, h("h2", null, "Timeline", h("span", { class: "n num" }, fmt.num(d.total))),
          h("span", { class: "tr-sub" }, `agent ${fmt.num(g.agent || 0)} · you ${fmt.num(g.owner || 0)} · instructions ${fmt.num(g.people || 0)} · Meta ${fmt.num(g.meta || 0)}`)),
        ...[...byDay.entries()].map(([dd, xs]) => h("div", { class: "tr-day" }, h("h3", { class: "num" }, dd ? `${fmt.weekday(dd)} ${fmt.date(dd)}` : "No date"),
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
    const li = h("li", { class: ["tr-hr", "g-" + x.group] },
      h("span", { class: "tr-t num" }, hhmm(x.at)),
      h("b", { class: "tr-hk" }, HK[x.kind] || x.kind),
      h("span", { class: "tr-who" }, x.group === "owner" ? "You" : x.group === "people" ? (x.actor || "owner") : x.group === "meta" ? (x.actor || "Meta") : "Agent"),
      h("span", { class: "tr-ht" }, st !== "off" ? dot(st, x.status || x.kind) : null, x.title,
        x.ticket_id ? h("code", null, x.ticket_id) : null,
        x.money ? h("span", { class: "num muted" }, `${fmt.inr(x.money)}/mo`) : null,
        x.trace ? h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, x.trace) }, "Open run") : null),
      x.detail ? h("p", { class: "tr-hd" }, x.detail) : null);
    return li;
  }

  /* ================================================================== 3. Evals */
  function evalsTab(el, ctx) {
    window.UI.skeleton(el, ["big", "row", "row"]);
    const gate = h("div", { class: "tr-body" });
    const rest = h("div", { class: "tr-body" });
    return ctx.api("/api/evals").then((d) => {
      el.replaceChildren(gate, rest);
      paintEvals(rest, d, ctx);
      gatePanel(gate, ctx);
    }, (e) => window.UI.empty(el, { title: "Could not read the evals", hint: e.message, icon: "error" }));
  }

  /* the release gate: unit tests, saved cases, 7 days of run checks */
  const PART = { unit_tests: "Unit tests", eval_cases: "Saved cases", run_checks: "Run checks, 7 days" };
  function gatePanel(el, ctx) {
    return ctx.api("/api/evals/gate").then((g) => paintGate(el, g, ctx), (e) => el.replaceChildren(h("p", { class: "muted" }, "Could not read the release gate: " + e.message)));
  }
  function paintGate(el, g, ctx) {
    const last = g.last;
    const running = g.state && g.state.state === "running";
    const run = (tests) => async (ev) => {
      const b = ev.currentTarget;
      b.disabled = true;
      try {
        await ctx.api("/api/evals/gate/run", { method: "POST", body: { tests } });
        const poll = async () => {
          const ng = await ctx.api("/api/evals/gate");
          if (ng.state && ng.state.state === "running") { paintGate(el, ng, ctx); return setTimeout(poll, 3000); }
          window.UI.toast(ng.state.message || "Done", ng.last && ng.last.passed ? "ok" : "warn");
          paintGate(el, ng, ctx);
        };
        setTimeout(poll, 1200);
      } catch (e) { window.UI.toast(e.message, "err"); b.disabled = false; }
    };
    const btnRun = h("button", { type: "button", class: "btn primary sm", "data-role": "editor", disabled: running || null, onclick: run("run") }, running ? "Running…" : "Run the gate");
    const btnRec = h("button", { type: "button", class: "btn line sm", "data-role": "editor", disabled: running || null, onclick: run("recorded"),
      title: "Uses the last unit-test run for this exact code instead of running the tests again" }, "Check with recorded tests");
    const parts = last ? Object.entries(last.parts || {}).map(([k, p]) => {
      const detail = k === "unit_tests" ? (p.counts && Object.keys(p.counts).length ? Object.entries(p.counts).map(([a, n]) => `${n} ${a}`).join(", ") : p.why || (p.passed ? "passed" : "failed")) + (p.how ? ` · ${p.how}` : "")
        : k === "eval_cases" ? (p.cases ? `${p.pass} of ${p.cases} pass` : p.why || "no cases") : `${(p.open_failures || []).length} open failure(s) in ${p.runs || 0} runs` + (p.acknowledged ? `, ${p.acknowledged} accepted` : "");
      const name = window.UI.why(h("b", { tabindex: "0" }, PART[k] || k), { label: PART[k], why: (g.parts_why || {})[k] });
      return h("li", { class: ["tr-case", p.passed ? "ok" : "bad"] }, h("div", { class: "tr-l" }, dot(p.passed ? "ok" : "bad", p.passed ? "pass" : "fail"), name,
        h("span", { class: "muted" }, detail)), !p.passed && p.why && k !== "unit_tests" ? h("p", { class: "tr-d" }, p.why) : null);
    }) : [];
    const open = (g.run_checks_now && g.run_checks_now.open) || [];
    const fails = open.map((f) => {
      const accept = h("button", { type: "button", class: "btn text sm", "data-role": "editor" }, "Accept…");
      accept.addEventListener("click", () => {
        const why = h("textarea", { class: "field", rows: 3, placeholder: "Why this failure is fine (it goes in the log)", "aria-label": "Why" });
        window.UI.modal({ title: `Accept ${f.check.replace(/_/g, " ")}`, body: (m) => m.append(h("p", { class: "tr-d" }, f.detail || ""), why), actions: [
          { label: "Cancel", kind: "text" },
          { label: "Accept", kind: "primary", onClick: async () => {
            try { await ctx.api("/api/evals/gate/ack", { method: "POST", body: { trace: f.trace, check: f.check, why: why.value } }); window.UI.toast("Accepted. Run the gate again.", "ok"); gatePanel(el, ctx); }
            catch (e) { window.UI.toast(e.message, "err"); return false; }
          } }] });
      });
      const chip = window.UI.why(h("span", { class: "tr-rc bad", tabindex: "0" }, dot("bad", "failed"), f.check.replace(/_/g, " ")), { label: f.check, what: (g.what || {})[f.check], why: (g.why || {})[f.check] });
      return h("li", { class: "tr-case bad" }, h("div", { class: "tr-l" }, chip, h("span", { class: "muted" }, `${KIND(f.kind)} · ${when(f.started)}`), h("span", { class: "grow" }),
        h("button", { type: "button", class: "btn text sm", onclick: () => openRun(ctx, f.trace) }, "Open run"), accept), f.detail ? h("p", { class: "tr-d" }, f.detail) : null);
    });
    const say = running ? (g.state.message || "Running…") : last ? `${last.passed ? "Passed" : "Not passed"} ${when(last.at)}` + (last.version ? ` on rules version ${last.version}` : "") + `. ${last.say}` : "The gate has not run on this brand yet.";
    el.replaceChildren(h("section", { class: "card tr-gate", "aria-label": "Release gate" },
      h("div", { class: "card-h" }, h("h2", null, "Release gate"),
        info("A pack version can be promoted or bundled only when the unit tests, the saved cases and the run checks on the last 7 days all pass. A failed run check you accept (with a reason) no longer blocks it. The result is kept with the version."),
        h("span", { class: "grow" }), btnRec, btnRun),
      h("p", { class: ["tr-say", last && !last.passed && !running && "bad"] }, last && !running ? dot(last.passed ? "ok" : "bad", last.passed ? "passed" : "not passed") : null, " ", say),
      parts.length ? h("ul", { class: "tr-cases" }, parts) : null,
      fails.length ? h("div", null, h("h3", { class: "tr-gh" }, "Open run-check failures"), h("ul", { class: "tr-cases" }, fails)) : null));
  }

  function runEvals(ctx, el, btn) {
    btn.disabled = true; btn.textContent = "Running…";
    return ctx.api("/api/evals/run", { method: "POST", body: { seed: true } }).then((r) => {
      const s = r.seeded || {};
      window.UI.toast(`${r.run.passed} of ${r.run.cases} cases pass` + (s.added ? `; ${s.added} new from the ledger` : ""), r.run.newly_failing.length ? "warn" : "ok");
      paintEvals(el, r.summary, ctx);
    }, (e) => { window.UI.toast(e.message, "err"); btn.disabled = false; btn.textContent = "Run evals"; });
  }

  function paintEvals(el, d, ctx) {
    const btn = h("button", { type: "button", class: "btn primary sm" }, d.cases ? "Run evals" : "Save cases from the ledger and run");
    btn.addEventListener("click", () => runEvals(ctx, el, btn));
    const help = "A case is a past day from the decision ledger with an answer known to be right: a change you approved or turned down, or what the hard rules said about a proposal that day, rule by rule. Each run re-checks every case with the rules this console runs now, and records the rules and prompts version. No model grades anything.";
    if (!d.cases) {
      window.UI.empty(el, { title: "No eval cases yet", hint: "Cases come only from real labels in the decision ledger: your approvals and rejections, and the rules' past verdicts. " + help });
      el.querySelector(".empty").append(btn);
      el.append(rubricCard(d.rubric));
      return;
    }
    const runs = d.runs || [];
    const lr = d.last_run;
    const pct = (v) => (v === null || v === undefined ? "—" : fmt.pct(v));
    const say = !lr ? `${d.cases} cases saved, not run yet.`
      : `${lr.passed} of ${lr.cases} cases pass (${pct(lr.rate)}) on rules version ${lr.version}` + (lr.newly_failing && lr.newly_failing.length ? `; ${lr.newly_failing.length} newly failing.` : ".")
        + (d.needs_run ? ` The rules or prompts changed since (now ${d.version_now}): run again.` : "");
    const chart = h("div", { class: "tr-chart" });
    const hero = h("section", { class: "card tr-hero", "aria-label": "Pass rate" },
      h("div", { class: "card-h" }, h("h2", null, "Pass rate over time"), info(help), h("span", { class: "grow" }),
        h("span", { class: "tr-sub num" }, Object.entries(d.by_source || {}).map(([k, n]) => `${n} ${k === "owner_label" ? "your decisions" : "rule outcomes"}`).join(" · ")), btn),
      h("p", { class: ["tr-say", lr && lr.newly_failing && lr.newly_failing.length && "bad"] }, say), chart);
    el.replaceChildren(hero, newlyCard(d), casesCard(d), rubricCard(d.rubric));
    if (runs.length) {
      requestAnimationFrame(() => window.UI.charts.line(chart, [{ name: "Pass rate", points: runs.map((r, i) => ({ x: i + 1, y: r.rate })) }],
        { yFmt: (v) => fmt.pct(v), xFmt: (x) => { const r = runs[x - 1]; return r ? `${when(r.at)} · ${r.version}` : String(x); }, height: 180, yMin: 0, label: "Pass rate per eval run" }));
    } else chart.append(h("p", { class: "muted" }, "Run the evals once to start the line."));
  }

  function newlyCard(d) {
    const nf = (d.latest || []).filter((r) => r.newly_failing);
    const failing = (d.latest || []).filter((r) => !r.pass);
    return h("section", { class: "card", "aria-label": "Newly failing" },
      h("div", { class: "card-h" }, h("h2", null, "Newly failing", h("span", { class: "n num" }, String(nf.length))),
        info("Cases that passed on the run before and fail now: a change to the rules or prompts changed a past answer. Check each one is on purpose.")),
      nf.length ? h("ul", { class: "tr-cases" }, nf.map(caseRow)) : h("p", { class: "muted tr-none" }, failing.length ? `None new. ${failing.length} case(s) still fail, listed below.` : "None. Every case that passed before still passes."));
  }

  function caseRow(r) {
    return h("li", { class: ["tr-case", r.pass ? "ok" : "bad"] },
      h("div", { class: "tr-l" }, dot(r.pass ? "ok" : "bad", r.pass ? "pass" : "fail"), h("b", null, r.title || r.id),
        h("span", { class: "pill line" }, r.source === "owner_label" ? "your decision" : "rule outcome"),
        h("span", { class: "muted num" }, r.day ? fmt.date(r.day) : ""), r.ticket_id ? h("code", null, r.ticket_id) : null),
      h("p", { class: "tr-d" }, r.why),
      (r.rules || []).length ? h("div", { class: "tr-rr" }, r.rules.map((x) => window.UI.why(h("span", { class: ["tr-rc", tone(x.status)] }, dot(tone(x.status), x.status), x.label, h("small", null, x.status.toLowerCase())), x.why))) : null,
      r.label_from ? h("p", { class: "tr-d muted" }, "Label from " + r.label_from) : null);
  }

  function casesCard(d) {
    const rows = (d.latest || []).slice().sort((a, b) => (a.pass === b.pass ? String(b.day).localeCompare(String(a.day)) : a.pass ? 1 : -1));
    let shown = 20;
    const ul = h("ul", { class: "tr-cases" });
    const more = h("button", { type: "button", class: "btn line sm" }, "Show more");
    const paint = () => { ul.replaceChildren(...rows.slice(0, shown).map(caseRow)); more.hidden = shown >= rows.length; };
    more.addEventListener("click", () => { shown += 40; paint(); });
    paint();
    return h("section", { class: "card", "aria-label": "Cases" },
      h("div", { class: "card-h" }, h("h2", null, "Cases on the last run", h("span", { class: "n num" }, String(rows.length))),
        info("Failing cases first. Each rule chip shows what that rule said on the day; hover it for what the rule checks and why it matters.")),
      rows.length ? ul : h("p", { class: "muted tr-none" }, "No run yet."), rows.length > shown ? h("div", { class: "tr-page" }, more) : null);
  }

  function rubricCard(rubric) {
    const list = (rubric || []).map((r) => {
      const name = h("span", { class: "tr-rid num" }, r.id);
      window.UI.why(name, r);
      return h("li", { class: "tr-rb" }, name, h("span", { class: "tr-rw" }, r.what),
        h("span", { class: "tr-rm" }, r.hard ? h("span", { class: "pill hold" }, "hard, in code") : h("span", { class: "pill line" }, "guidance"),
          r.cases ? h("span", { class: "muted num" }, `${r.cases} checks in cases`) : null));
    });
    return h("section", { class: "card", "aria-label": "Rubric" },
      h("div", { class: "card-h" }, h("h2", null, "Rubric", h("span", { class: "n num" }, String(list.length))),
        info("The rules every answer is held to, in the pack's own words. Hard rules are checked in code and can never be overridden. Hover a rule number for what it checks and why it matters.")),
      h("ul", { class: "tr-rubric" }, list));
  }

  window.SCREENS.push({ id: "traces", label: "Traces", icon: ICON, render, keywords: "runs evals history steps" });
})();
