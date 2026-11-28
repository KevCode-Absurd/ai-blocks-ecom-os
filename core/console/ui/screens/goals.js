/* Goals: does the goal the agent follows beat today's rules, without crossing a line? (Linear direction, 28 Nov)
   Metric header (the lead metric and the second against what really happened, goal points, floors held, pauses right;
   one status label; "Use this goal"), then cards the person can move or hide: the trade-off scatter (every goal as a dot:
   revenue change across, gross profit change up) and next month's settings; the goal in force (ranked weight bars), the
   goal-points duel (this goal vs rules now) and the floors (bullets: where the replay landed against each limit); the
   builder (rank, weights, floors, freed budget, test); by metric; how it is scored; month by month; the decision record.
   API: GET /api/goals, POST /api/goals/test {goal}, POST /api/goals/set {goal, why, test_from, test_to},
   GET /api/goals/report?format=html|md. Setting a goal writes the brand's goal.yaml, tuning.yaml and the ledger;
   nothing here talks to Meta (dry run stays on, approvals still apply). Styles: goals.css (goals-). */
(() => {
  "use strict";
  const ID = "goals";
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><path d="M12 12h.01"/></svg>';
  const MINUS = "−";
  const ORDER = ["revenue", "gross_profit", "roas", "orders"];
  const COLOR = { revenue: "var(--c1)", gross_profit: "var(--c6)", roas: "var(--c2)", orders: "var(--c5)" };
  const LABEL = { revenue: "Revenue", gross_profit: "Gross profit", roas: "ROAS", orders: "Orders" };
  const FLOORS = {
    min_roas_x_breakeven: { label: "Account ROAS floor", min: 0.5, max: 1.5, step: 0.05, def: 1,
      out: (v) => (+v).toFixed(2) + "×", ends: ["0.5×", "1.5×"],
      hint: (v, be) => `${(+v).toFixed(2)}× break-even: account ROAS stays at or above ${(v * be).toFixed(2)}×.` },
    max_gross_profit_drop_pct: { label: "Max gross profit drop", min: 0, max: 30, step: 1, def: 10,
      out: (v) => `${v}%`, ends: ["0%", "30%"], hint: (v) => (+v === 0 ? "Gross profit may not fall at all." : `Gross profit may fall at most ${v}%.`) },
    max_revenue_drop_pct: { label: "Max revenue drop", min: 0, max: 30, step: 1, def: 15,
      out: (v) => `${v}%`, ends: ["0%", "30%"], hint: (v) => (+v === 0 ? "Revenue may not fall at all." : `Revenue may fall at most ${v}%.`) },
  };
  const FREED = [
    { value: "auto", label: "Let the goal pick", hint: "The test picks move or cut, whichever scores higher." },
    { value: "move", label: "Move to other campaigns", hint: "Paused money goes to the rest of the account." },
    { value: "cut", label: "Don't spend it", hint: "Paused money stays unspent, so total spend falls." },
  ];
  const FREED_INFO = "When the agent pauses a campaign, its budget is freed. Let the goal pick: the test tries both and keeps " +
    "whichever scores higher on the months before. Move to other campaigns: the money goes to the rest of the account, " +
    "earning about 0.8 × its recent ROAS. Don't spend it: the money is saved, so spend and revenue both fall.";
  const SVG = {
    up: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 10l4-4 4 4"/></svg>',
    down: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg>',
    x: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/></svg>',
    plus: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3.5v9M3.5 8h9"/></svg>',
    grip: '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="6" cy="4" r="1"/><circle cx="10" cy="4" r="1"/><circle cx="6" cy="8" r="1"/><circle cx="10" cy="8" r="1"/><circle cx="6" cy="12" r="1"/><circle cx="10" cy="12" r="1"/></svg>',
    check: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.2 6.4l2.5 2.5L9.8 3.6"/></svg>',
    cross: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 3l6 6M9 3 3 9"/></svg>',
    dl: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>',
    move: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6h7.5M7 3.5 9.5 6 7 8.5"/></svg>',
    cut: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 3l6 6M9 3 3 9"/></svg>',
    dash: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 6h6"/></svg>',
  };
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  /* module state, kept across visits to the screen */
  const S = { info: null, test: null, b: null, written: null, drag: null, pending: null, t0: 0, err: null };
  let R = {};            // nodes of the current render
  let h, fmt, api;

  /* ---------------------------------------------------------------- small helpers */
  const svgEl = (str, cls) => { const t = document.createElement("span"); t.innerHTML = str; const n = t.firstElementChild; n.setAttribute("class", cls || "gi"); return n; };
  const kids = (...xs) => xs.filter((x) => x !== null && x !== undefined && x !== false);   // replaceChildren() prints null
  const info = (text) => K.help(text);
  const sgnRoas = (v) => (Math.abs(v) < 0.005 ? "" : v > 0 ? "+" : MINUS) + Math.abs(v).toFixed(2) + "×";
  const sgnNum = (v) => (Math.round(v) > 0 ? "+" : "") + fmt.num(v);
  const chg = (m, v) => (m === "roas" ? sgnRoas(+v || 0) : m === "orders" ? sgnNum(+v || 0) : fmt.inr(+v || 0, { sign: true }));
  const tot = (m, v) => (m === "roas" ? fmt.roas(v, { exact: true }) : m === "orders" ? fmt.num(v) : fmt.inr(v));
  const pctTxt = (p) => fmt.delta((+p || 0) / 100) || "0%";
  const kind = (v) => (v > 0.0049 ? "up" : v < -0.0049 ? "down" : "");
  const monthName = (ym, year) => { const [y, m] = String(ym).split("-").map(Number); return MON[m - 1] + (year ? " " + y : ""); };
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const be = () => +((S.test && S.test.evaluation.breakeven_roas) || (S.info && S.info.breakeven_roas) || 0);

  /** integer shares of `total` in proportion to vals (largest remainder), so they always add up exactly */
  function share(vals, total) {
    const n = vals.length;
    if (!n) return [];
    let s = vals.reduce((a, v) => a + Math.max(0, +v || 0), 0);
    const v = s > 0 ? vals.map((x) => Math.max(0, +x || 0)) : vals.map(() => 1);
    s = s > 0 ? s : n;
    const raw = v.map((x) => (x / s) * total), fl = raw.map(Math.floor);
    let rem = total - fl.reduce((a, x) => a + x, 0);
    raw.map((x, i) => [x - fl[i], i]).sort((a, b) => b[0] - a[0]).forEach(([, i]) => { if (rem > 0) { fl[i] += 1; rem -= 1; } });
    return fl;
  }
  const rankPct = (n) => share(((S.info && S.info.rank_weights && (S.info.rank_weights[n] || S.info.rank_weights[String(n)])) || []).slice(0, n), 100);
  const floorDefault = (k) => { const d = S.info && S.info.floors && S.info.floors[k] && S.info.floors[k].default; return d == null ? FLOORS[k].def : +d; };

  /* ---------------------------------------------------------------- builder state */
  function fromGoal(g) {
    const pr = [...new Set((g.priority || []).filter((m) => ORDER.includes(m)))];
    if (!pr.length) pr.push("gross_profit");
    const ws = share(pr.map((m) => +((g.weights || {})[m]) || 0), 100);
    const w = Object.fromEntries(pr.map((m, i) => [m, ws[i]]));
    const rp = rankPct(pr.length);
    const floors = {}, mem = {};
    for (const k of Object.keys(FLOORS)) {
      const v = (g.floors || {})[k];
      floors[k] = v == null || v === "" ? null : +v;
      mem[k] = floors[k] == null ? floorDefault(k) : floors[k];
    }
    return { priority: pr, w, custom: pr.some((m, i) => w[m] !== rp[i]), floors, mem, freed: g.freed_budget || "auto" };
  }
  function goalOf(b) {
    const g = { priority: [...b.priority], weights: Object.fromEntries(b.priority.map((m) => [m, b.w[m] / 100])), floors: { ...b.floors }, freed_budget: b.freed };
    const p = (S.info && S.info.presets || []).find((x) => same(g, x));
    if (p) { g.name = p.name; g.label = p.label; }
    return g;
  }
  function same(a, b) {
    if (!a || !b) return false;
    const pa = a.priority || [], pb = b.priority || [];
    if (pa.length !== pb.length || pa.some((m, i) => m !== pb[i])) return false;
    if (pa.some((m) => Math.abs((+(a.weights || {})[m] || 0) - (+(b.weights || {})[m] || 0)) > 0.006)) return false;
    for (const k of Object.keys(FLOORS)) {
      const x = (a.floors || {})[k], y = (b.floors || {})[k];
      if ((x == null) !== (y == null)) return false;
      if (x != null && Math.abs(+x - +y) > 1e-6) return false;
    }
    return (a.freed_budget || "auto") === (b.freed_budget || "auto");
  }
  const dirty = () => !!(S.test && S.b && !same(goalOf(S.b), S.test.evaluation.goal));

  function setPriority(pr) {
    const b = S.b;
    b.priority = pr;
    const rp = rankPct(pr.length);
    b.w = Object.fromEntries(pr.map((m, i) => [m, rp[i]]));
    b.custom = false;
    drawRank(); drawWeights(); update();
  }
  function setWeight(m, v) {
    const b = S.b, others = b.priority.filter((x) => x !== m);
    if (!others.length) { b.w[m] = 100; return; }
    v = Math.max(0, Math.min(100, Math.round(v)));
    const rest = share(others.map((x) => b.w[x]), 100 - v);
    b.w[m] = v;
    others.forEach((x, i) => (b.w[x] = rest[i]));
    b.custom = true;
  }
  function loadGoal(g) {
    const mem = S.b ? S.b.mem : null;
    S.b = fromGoal(g);
    if (mem) for (const k of Object.keys(FLOORS)) if (S.b.floors[k] == null) S.b.mem[k] = mem[k];
    drawRank(); drawWeights(); drawFloors();
    if (R.freedSeg) { R.freedSeg.set(S.b.freed); freedHint(); }
    update();
  }

  /* ---------------------------------------------------------------- render */
  async function render(el, ctx) {
    h = UI.h; fmt = (ctx && ctx.fmt) || UI.fmt; api = (ctx && ctx.api) || UI.api;
    el.classList.add("goals");
    K.skeleton(el, "dashboard");
    try {
      S.info = await api("/api/goals");
    } catch (e) {
      K.emptyState(el, { art: "chart", title: "Goals could not load", action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (!S.test && S.info.last_test && S.info.last_test.evaluation) S.test = S.info.last_test;
    if (!S.b) S.b = fromGoal((S.test && S.test.evaluation.goal) || S.info.goal);

    R = { el };
    R.builderCard = buildBuilder();
    drawAll();
    drawRank(); drawWeights(); drawFloors(); update();
    if (S.pending) showProgress();
  }

  /** the metric header and every card, in the person's order; the builder card keeps its state across redraws */
  function drawAll() {
    const el = R.el;
    if (!el) return;
    const again = !!el.querySelector(".k-take");
    const take = header();
    const cards = [writtenCard(), ...resultTop(), nowCard(), replayCard(), floorsCard(), R.builderCard, ...resultCards()].filter(Boolean);
    if (again) [take, ...cards].forEach((c) => c !== R.builderCard && c.classList.add("k-still"));
    el.replaceChildren(take);
    K.layout(el, "goals", cards);
    update();
  }
  const resultsNode = () => (R.el && (R.el.querySelector('[data-card="tiles"]') || R.el.querySelector('[data-card="trade"]'))) || R.el;
  const scrollTo = (node, block = "start") => node && node.scrollIntoView({ behavior: reduced() ? "auto" : "smooth", block });

  /* ---------------------------------------------------------------- the metric header */
  function header() {
    const g = S.info.goal;
    if (!S.test) {
      const on = Object.values(g.floors || {}).filter((v) => v != null).length;
      return K.takeaway({ verdict: "neutral", status: "Not tested",
        say: "Replay a goal on the past year to see what it would have earned against today's rules.",
        numbers: [
          { id: "gl-goal", label: "Goal in force", value: g.label || "Goal", sub: g.adopted ? "set by you" : "pack default" },
          { id: "gl-metrics", label: "Metrics ranked", value: String((g.priority || []).length), sub: (g.priority || []).map((m) => LABEL[m]).slice(0, 2).join(" › ") },
          { id: "gl-floors", label: "Floors on", value: `${on}/${Object.keys(FLOORS).length}` },
        ],
        action: { label: "Test on past year", onClick: () => runTest() } });
    }
    const E = S.test.evaluation, G = E.goal_line, N = E.current_rules, lead = E.goal.priority[0] || "gross_profit";
    const sub2 = lead === "gross_profit" ? "revenue" : "gross_profit";
    const sg = +G.score || 0, sn = +N.score || 0, beats = sg > sn + 0.005, trails = sg < sn - 0.005;
    const breaks = G.breaks || [];
    const fl = E.goal.floors || {}, active = Object.keys(FLOORS).filter((k) => fl[k] != null).length;
    const D = E.decision_record || {}, right = +D.right || 0, wrong = +D.wrong || 0;
    const caveats = (E.caveats || []).join(" ");
    return K.takeaway({
      verdict: breaks.length ? "bad" : beats ? "good" : trails ? "attention" : "neutral",
      status: breaks.length ? "Crosses a floor" : beats ? "Beats today's rules" : trails ? "Trails today's rules" : "Ties today's rules",
      say: `${E.goal.label}, replayed on ${fmt.range(E.test_from, E.test_to)}. ${caveats}`,
      notes: breaks.length ? ["Crosses: " + breaks.join(", ")] : [],
      numbers: [
        { id: "gl-lead", label: `${LABEL[lead]} vs real`, value: chg(lead, G.change[lead]), sub: pctTxt(G.pct[lead]) + " · rank 1",
          help: `${LABEL[lead]} the tested goal adds over the replay, against what really happened on the same months.` },
        { id: "gl-sub", label: `${LABEL[sub2]} vs real`, value: chg(sub2, G.change[sub2]), sub: pctTxt(G.pct[sub2]) },
        { id: "gl-pts", label: "Goal points", value: (sg >= 0 ? "+" : MINUS) + Math.abs(sg).toFixed(1), sub: `rules now ${(sn >= 0 ? "+" : MINUS) + Math.abs(sn).toFixed(1)}`,
          help: "The score the test ranks by: each metric's % change against what really happened, times its weight. A result that crosses a floor scores nothing." },
        { id: "gl-floors", label: "Floors held", value: active ? `${active - breaks.length}/${active}` : "—", sub: active ? (breaks.length ? `${breaks.length} crossed` : "all hold") : "none set",
          help: "Lines the agent may never cross to win the goal, checked against the replay." },
        { id: "gl-right", label: "Pauses right", value: right + wrong ? `${right}/${right + wrong}` : "—", sub: right + wrong ? fmt.pct(right / (right + wrong)).replace(/\.\d+%/, "%") : "no pauses",
          help: ((E.rubric || {}).decision_call || "Each pause in the replay, judged on the real days after it.") },
      ],
      action: { label: "Use this goal", onClick: () => { if (dirty()) { UI.toast("Test your changes first.", "warn"); return; } openUse(); } },
    });
  }

  /* ---------------------------------------------------------------- the goal in force, the replay, the floors */
  function chipsOf(g, { small } = {}) {
    const pr = g.priority || [];
    return h("ol", { class: ["goals-chips", small && "sm"], "aria-label": "Priority order" }, pr.map((m, i) =>
      h("li", { class: "goals-chip", style: { "--mc": COLOR[m] } },
        h("span", { class: "goals-chip-n num" }, String(i + 1)), h("span", null, LABEL[m] || m),
        h("b", { class: "num" }, Math.round(((g.weights || {})[m] || 0) * 100) + "%"))));
  }
  /** ranked bars: rank number, metric, a bar as long as its weight, the weight */
  function rankBars(g) {
    const pr = g.priority || [];
    return h("ol", { class: "goals-rbars", "aria-label": "Priority order and weights" }, pr.map((m, i) => {
      const w = Math.round(((g.weights || {})[m] || 0) * 100);
      return h("li", { style: { "--mc": COLOR[m] }, "aria-label": `${i + 1}. ${LABEL[m] || m}, ${w}%` },
        h("span", { class: "goals-rbars-n num", "aria-hidden": "true" }, String(i + 1)),
        h("span", { class: "goals-rbars-l" }, LABEL[m] || m),
        h("span", { class: "goals-rbars-t", "aria-hidden": "true" }, h("i", { style: { width: w + "%" } })),
        h("b", { class: "num" }, w + "%"));
    }));
  }
  /** each floor of the tested goal against where the replay landed: a bullet (value vs the limit), holds or crossed */
  function floorChecks(E) {
    const fl = (E ? E.goal.floors : S.info.goal.floors) || {};
    const B = be();
    const rows = Object.entries(FLOORS).map(([k, F]) => {
      const lim = fl[k];
      if (lim == null) return h("li", { class: "goals-fc off" }, h("span", { class: "goals-fc-i", html: SVG.dash }), h("span", { class: "goals-fc-l" }, F.label), h("span", { class: "goals-fc-v" }, "Off"));
      let res = null, limit, txt, unit;
      if (k === "min_roas_x_breakeven") { limit = lim * B; res = E ? +E.goal_line.roas : null; unit = "x"; txt = `ROAS ${E ? fmt.roas(res, { exact: true }) : "—"} vs ${fmt.roas(limit, { exact: true })} floor`; }
      else {
        const m = k === "max_revenue_drop_pct" ? "revenue" : "gross_profit";
        limit = -lim; res = E ? +E.goal_line.pct[m] : null; unit = "%";
        txt = `${LABEL[m]} ${E ? pctTxt(res) : "—"} vs ${MINUS}${lim}% limit`;
      }
      const pass = res === null ? null : res >= limit - 1e-9;
      let meter = null;
      if (res !== null) {
        const lo = Math.min(limit, res, unit === "%" ? 0 : limit), hi = Math.max(limit, res, unit === "%" ? 0 : limit);
        const pad = (hi - lo || 1) * 0.18, a = lo - pad, b = hi + pad, X = (v) => ((v - a) / (b - a)) * 100;
        meter = h("span", { class: "goals-fc-m", "aria-hidden": "true" },
          h("i", { class: "goals-fc-bad", style: { width: X(limit) + "%" } }),
          h("i", { class: "goals-fc-lim", style: { left: X(limit) + "%" } }),
          h("i", { class: ["goals-fc-dot", pass ? "pos" : "neg"], style: { left: X(res) + "%" } }));
      }
      const li = h("li", { class: ["goals-fc", pass === true && "pass", pass === false && "fail"], tabindex: "0",
        "aria-label": `${F.label}: ${pass === null ? "not tested" : pass ? "holds" : "crossed"}. ${txt}` },
        h("span", { class: "goals-fc-i", html: pass === null ? SVG.dash : pass ? SVG.check : SVG.cross }),
        h("span", { class: "goals-fc-l" }, F.label),
        h("span", { class: "goals-fc-v" }, pass === null ? "Not tested" : pass ? "Holds" : "Crossed"),
        meter, h("small", { class: "goals-fc-s num" }, txt));
      UI.hover(li, () => UI.tip.text(F.label, txt + "."));
      return li;
    });
    return h("ul", { class: "goals-fcs" }, rows);
  }

  function nowCard() {
    const g = S.info.goal;
    const who = g.adopted
      ? h("p", { class: "goals-who" }, `Set by ${g.set_by || "owner"}`, g.set_at ? ` · ${fmt.date(g.set_at, { year: true })}` : "", g.why ? info("Why: " + g.why) : null)
      : h("p", { class: "goals-who" }, K.chip("Pack default"), info("No goal set for this brand yet, so the agent uses the pack default: profit first, then revenue. Every rule was written for it."));
    return K.card({ id: "now", title: "Goal in force", sub: g.label || "Goal", span: 4, cls: "goals-nowc",
      tools: [h("a", { class: "btn text sm", href: "#goals", onclick: (e) => { e.preventDefault(); scrollTo(R.builderCard); } }, "Change")],
      help: "What the agent optimises for now, in priority order. The % is each metric's weight in how the agent scores a result.",
      body: (b) => b.append(rankBars(g), who) });
  }

  function replayCard() {
    const box = h("div", { class: "goals-replay" });
    const card = K.card({ id: "replay", title: "Goal points", span: 4, body: box, sub: S.test ? S.test.evaluation.goal.label : null,
      help: "The tested goal and today's rules replayed on the same months. Goal points: each metric's change in % of what really happened, times its weight. Hover a bar for the change in each metric." });
    if (!S.test) { K.emptyState(box, { art: "chart", title: "Not tested yet", action: { label: "Test on past year", onClick: () => runTest() } }); return card; }
    const E = S.test.evaluation, G = E.goal_line, N = E.current_rules;
    const sg = +G.score || 0, sn = +N.score || 0, mx = Math.max(1e-9, Math.abs(sg), Math.abs(sn));
    const duel = (label, val, cls, tipName) => {
      const row = h("div", { class: ["goals-duel-r", cls], tabindex: "0", "aria-label": `${label}: ${val >= 0 ? "+" : MINUS}${Math.abs(val).toFixed(1)} goal points` },
        h("span", { class: "goals-duel-l" }, label),
        h("span", { class: "goals-duel-t" }, h("i", { class: val >= 0 ? "pos" : "neg", style: { width: (Math.abs(val) / mx) * 100 + "%" } })),
        h("b", { class: "num" }, (val >= 0 ? "+" : MINUS) + Math.abs(val).toFixed(1)));
      UI.hover(row, () => UI.tip.rows(tipName, ORDER.map((m) => ({ value: chg(m, (cls === "this" ? G : N).change[m]), name: (m === "roas" ? "ROAS" : LABEL[m].toLowerCase()), color: COLOR[m] }))));
      return row;
    };
    const times = sn > 0 && sg > 0 ? sg / sn : null;
    box.append(h("div", { class: "goals-duel", role: "group", "aria-label": "Goal points" },
      duel("This goal", sg, "this", E.goal.label), duel("Rules now", sn, "now", "Rules as they are now")),
      K.stats([{ label: "vs rules now", value: times ? `${times.toFixed(1)}×` : (sg - sn >= 0 ? "+" : MINUS) + Math.abs(sg - sn).toFixed(1) },
        { label: "Months", value: String((E.by_month || []).length) }, { label: "Pauses", value: String((E.decision_record || {}).pauses || 0) }]));
    return card;
  }

  function floorsCard() {
    const E = S.test ? S.test.evaluation : null;
    return K.card({ id: "floors", title: "Floors", span: 4, body: floorChecks(E),
      help: "Lines the agent may never cross to win the goal, each checked against the replay. The bar: the red part is past the limit, the tick is the limit, the dot is where the replay landed." });
  }

  /* ---------------------------------------------------------------- after "Use this goal": what was written */
  const KNOB_WORDS = {
    "decisions.pause_window_days": (v) => `Judge on ${v} days`,
    "decisions.pause_share_of_account": (v) => `Pause under ${Math.round(v * 100)}% of account ROAS`,
    "decisions.pause_share_of_breakeven": (v) => `Never pause above ${(v * be()).toFixed(1)}× ROAS`,
    "decisions.launch_grace_days": (v) => `New ads get ${v} days`,
    "decisions.no_purchase_cpa_multiple": (v) => `No sale after ${v}× CPA → pause`,
    "decisions.scale_headroom": (v) => `Raise budgets above ${(v * be()).toFixed(1)}× ROAS`,
  };
  const freedWords = (f) => (f === "cut" ? "Don't re-spend freed money" : "Move freed money to other campaigns");
  function writtenCard() {
    const w = S.written;
    if (!w) return null;
    const kn = Object.entries(w.knobs_written || {});
    const refused = Object.entries(w.refused || {});
    return K.card({ id: "written", title: "Goal set", sub: (w.goal && w.goal.label) || "Goal", span: 12, cls: "goals-written",
      tools: [K.chip("Nothing changes on Meta"), K.chip("Approvals still apply"),
        h("button", { type: "button", class: "icon-btn", "aria-label": "Hide", onclick: () => { S.written = null; drawAll(); } }, svgEl(SVG.x))],
      help: "The agent uses these settings from its next run. Setting a goal only changes the agent's own settings (goal.yaml, tuning.yaml) and logs it. Dry run stays on; you still approve every pause or budget change before anything reaches Meta.",
      body: (b) => b.append(...kids(
        h("ul", { class: "goals-written-l" },
          kn.map(([k, v]) => h("li", null, svgEl(SVG.check, "i"), h("span", null, KNOB_WORDS[k] ? KNOB_WORDS[k](v) : `${k} = ${v}`), h("code", { class: "num" }, k.replace("decisions.", "")))),
          h("li", null, svgEl(SVG.check, "i"), h("span", null, freedWords(w.freed_budget)), h("code", { class: "num" }, "money.count"))),
        refused.length ? h("p", { class: "goals-small" }, "Outside the safe range, not written: " + refused.map(([k, v]) => `${k.replace("decisions.", "")} ${v}`).join(", ")) : null)) });
  }

  /* ---------------------------------------------------------------- builder */
  function buildBuilder() {
    const card = h("div", { class: "goals-bb" });
    R.presets = h("div", { class: "goals-presets", role: "group", "aria-label": "Presets" });
    R.rank = h("ol", { class: "goals-rank", "aria-label": "Optimise for, in order" });
    R.pool = h("div", { class: "goals-pool", "aria-label": "Metrics not in use" });
    R.weights = h("div", { class: "goals-weights" });
    R.floors = h("div", { class: "goals-floors" });
    const freedSlot = h("div", { class: "goals-freed-seg" });
    R.freedHint = h("p", { class: "goals-small" });
    R.testBtn = h("button", { type: "button", class: "btn primary", onclick: runTest }, "Test on past year");
    R.prog = h("div", { class: "goals-prog-slot" });
    R.dirtyNote = h("span", { class: "goals-small goals-dirty", hidden: true }, "Changed since the last test");

    // presets
    for (const p of S.info.presets || []) {
      const bar = h("span", { class: "goals-pbar", "aria-hidden": "true" }, p.priority.map((m) => h("i", { style: { flex: String(p.weights[m] || 0), background: COLOR[m] } })));
      R.presets.append(h("button", { type: "button", class: "goals-preset", "aria-pressed": "false", dataset: { name: p.name },
        onclick: () => { loadGoal(p); UI.toast(`${p.label} loaded. Test it to see the ₹ effect.`); } }, h("span", null, p.label), bar));
    }

    // drop zones
    R.rank.addEventListener("dragover", (e) => {
      if (!S.drag || (S.drag.from === "pool" && S.b.priority.length >= 4)) return;
      e.preventDefault(); e.dataTransfer.dropEffect = "move"; mark(dropIndex(e));
    });
    R.rank.addEventListener("dragleave", (e) => { if (!R.rank.contains(e.relatedTarget)) clearMarks(); });
    R.rank.addEventListener("drop", (e) => {
      if (!S.drag) return;
      e.preventDefault();
      const { m, from } = S.drag, idx = dropIndex(e);
      clearMarks();
      const pr = S.b.priority.filter((x) => x !== m);
      let at = idx;
      if (from === "list" && S.b.priority.indexOf(m) < idx) at -= 1;
      if (from === "pool" && S.b.priority.length >= 4) return;
      pr.splice(Math.max(0, Math.min(pr.length, at)), 0, m);
      if (pr.join() !== S.b.priority.join()) setPriority(pr);
    });
    R.pool.addEventListener("dragover", (e) => { if (!S.drag || S.drag.from !== "list") return; e.preventDefault(); R.pool.classList.add("drop"); });
    R.pool.addEventListener("dragleave", (e) => { if (!R.pool.contains(e.relatedTarget)) R.pool.classList.remove("drop"); });
    R.pool.addEventListener("drop", (e) => {
      if (!S.drag || S.drag.from !== "list") return;
      e.preventDefault(); R.pool.classList.remove("drop");
      removeMetric(S.drag.m);
    });

    card.append(
      R.presets,
      h("div", { class: "goals-build" },
        h("div", { class: "goals-col" },
          h("div", { class: "goals-sub" }, h("h3", null, "Optimise for"), info("Drag metrics in and out, or use the buttons. Rank 1 weighs most. Keep 1 to 4 metrics.")),
          R.rank,
          h("div", { class: "goals-sub" }, h("h3", null, "Metrics"), info("Drag a metric into the list, or press +. Drag one back here to drop it.")),
          R.pool),
        h("div", { class: "goals-col" },
          h("div", { class: "goals-sub" }, h("h3", null, "Weights"), info("Weights follow the rank unless you move a slider. They always add up to 100%: moving one re-scales the others.")),
          R.weights)),
      h("div", { class: "goals-sub goals-sub-gap" }, h("h3", null, "Floors"), info("Lines the agent may never cross to win the goal. A result that crosses one scores nothing, whatever it gains. Each % is of what really happened.")),
      R.floors,
      h("div", { class: "goals-sub goals-sub-gap" }, h("h3", null, "Freed budget"), info(FREED_INFO)),
      h("div", { class: "goals-freed" }, freedSlot, R.freedHint),
      h("div", { class: "goals-run" }, R.testBtn,
        info("Replays the past 12 months. Each month's settings are picked only on the months before it, then counted on what really happened. About 10 seconds."),
        R.dirtyNote, R.prog));
    R.freedSeg = UI.charts.segmented(freedSlot, FREED.map((f) => ({ value: f.value, label: f.label })), S.b.freed, (v) => { S.b.freed = v; freedHint(); update(); }, { label: "Freed budget" });
    freedHint();
    R.builder = K.card({ id: "builder", title: "Build a goal", sub: "start from a preset", span: 12, cls: "goals-builder", body: card,
      help: "Rank what matters most. The agent scores every result by each metric's change in %, times its weight, and never crosses a floor to win." });
    return R.builder;
  }
  function freedHint() { const f = FREED.find((x) => x.value === S.b.freed) || FREED[0]; R.freedHint.textContent = f.hint; }

  function dragSrc(node, m, from) {
    node.draggable = true;
    node.addEventListener("dragstart", (e) => {
      S.drag = { m, from };
      e.dataTransfer.effectAllowed = "move";
      try { e.dataTransfer.setData("text/plain", m); } catch (x) { /* old browsers */ }
      node.classList.add("dragging"); R.builder.classList.add("is-drag", "from-" + from);
      UI.tip.hide();
    });
    node.addEventListener("dragend", () => { S.drag = null; node.classList.remove("dragging"); clearMarks(); R.builder.classList.remove("is-drag", "from-list", "from-pool"); R.pool.classList.remove("drop"); });
  }
  function dropIndex(e) {
    const items = [...R.rank.querySelectorAll(":scope > li.goals-r")];
    for (let i = 0; i < items.length; i++) { const r = items[i].getBoundingClientRect(); if (e.clientY < r.top + r.height / 2) return i; }
    return items.length;
  }
  function mark(idx) {
    const items = [...R.rank.querySelectorAll(":scope > li.goals-r")];
    items.forEach((li, i) => { li.classList.toggle("drop-before", i === idx); li.classList.toggle("drop-after", idx === items.length && i === items.length - 1); });
  }
  function clearMarks() { R.rank && R.rank.querySelectorAll(".drop-before, .drop-after").forEach((x) => x.classList.remove("drop-before", "drop-after")); }
  function removeMetric(m) {
    if (S.b.priority.length <= 1) { UI.toast("Keep at least one metric.", "warn"); return; }
    setPriority(S.b.priority.filter((x) => x !== m));
  }
  function move(m, d) {
    const pr = [...S.b.priority], i = pr.indexOf(m), j = i + d;
    if (j < 0 || j >= pr.length) return;
    [pr[i], pr[j]] = [pr[j], pr[i]];
    setPriority(pr);
    const btn = R.rank.querySelector(`li[data-m="${m}"] [data-d="${d}"]`) || R.rank.querySelector(`li[data-m="${m}"] button:not([disabled])`);
    if (btn) btn.focus();
  }

  function drawRank() {
    if (!R.rank) return;
    const b = S.b, n = b.priority.length;
    R.rank.replaceChildren(...b.priority.map((m, i) => {
      const ib = (svg, label, on, extra) => h("button", { type: "button", class: "goals-ib", "aria-label": label, disabled: !on, ...extra }, svgEl(svg));
      const li = h("li", { class: "goals-r", style: { "--mc": COLOR[m] }, dataset: { m } },
        h("span", { class: "goals-grip", "aria-hidden": "true" }, svgEl(SVG.grip)),
        h("span", { class: "goals-rk num", "aria-hidden": "true" }, String(i + 1)),
        h("span", { class: "goals-rl" }, LABEL[m]),
        h("b", { class: "goals-rw num" }, b.w[m] + "%"),
        h("span", { class: "goals-rb" },
          ib(SVG.up, `Move ${LABEL[m]} up`, i > 0, { onclick: () => move(m, -1), dataset: { d: "-1" } }),
          ib(SVG.down, `Move ${LABEL[m]} down`, i < n - 1, { onclick: () => move(m, 1), dataset: { d: "1" } }),
          ib(SVG.x, `Remove ${LABEL[m]}`, n > 1, { onclick: () => removeMetric(m) })));
      li.setAttribute("aria-label", `${i + 1}. ${LABEL[m]}, ${b.w[m]}%`);
      dragSrc(li, m, "list");
      return li;
    }));
    const rest = ORDER.filter((m) => !b.priority.includes(m));
    R.pool.replaceChildren(...rest.map((m) => {
      const why = (S.info.metrics[m] || {}).why || "";
      const card = h("div", { class: "goals-m", style: { "--mc": COLOR[m] } },
        h("span", { class: "goals-m-sw", "aria-hidden": "true" }),
        h("span", { class: "goals-m-l" }, LABEL[m]), info(LABEL[m] + ": " + why),
        h("button", { type: "button", class: "goals-ib goals-add", "aria-label": `Add ${LABEL[m]}`, disabled: b.priority.length >= 4,
          onclick: () => setPriority([...b.priority, m]) }, svgEl(SVG.plus)));
      dragSrc(card, m, "pool");
      return card;
    }));
    if (!rest.length) R.pool.append(h("p", { class: "goals-pool-empty" }, "All four in use. Drag one here to drop it."));
  }

  function drawWeights() {
    if (!R.weights) return;
    const b = S.b, box = R.weights;
    R.sl = {};
    R.stack = h("div", { class: "goals-stack", role: "img" });
    R.stackKey = h("ul", { class: "goals-stack-k" });
    R.follow = h("button", { type: "button", class: "btn text sm goals-follow", onclick: () => setPriority([...b.priority]) }, "Follow the rank");
    box.replaceChildren(R.stack, R.stackKey);
    for (const m of b.priority) {
      const slot = h("div", { class: "goals-w", style: { "--mc": COLOR[m] } });
      box.append(slot);
      const sl = UI.charts.slider(slot, { min: 0, max: 100, step: 1, value: b.w[m], label: LABEL[m], fmt: (v) => v + "%", left: "0%", right: "100%",
        onInput: (v) => {
          setWeight(m, v);
          for (const o of b.priority) if (o !== m && R.sl[o]) R.sl[o].set(b.w[o]);
          paintWeights(); update();
        } });
      const lab = slot.querySelector("label");
      if (lab) lab.prepend(h("i", { class: "goals-dot", "aria-hidden": "true" }));
      if (b.priority.length === 1) { sl.input.disabled = true; sl.input.title = "One metric carries all the weight"; }
      R.sl[m] = sl;
    }
    box.append(R.follow);
    paintWeights();
  }
  function paintWeights() {
    const b = S.b;
    R.stack.replaceChildren(...b.priority.filter((m) => b.w[m] > 0).map((m) => {
      const seg = h("i", { style: { flex: String(b.w[m]), background: COLOR[m] }, tabindex: "0", "aria-label": `${LABEL[m]} ${b.w[m]}%` });
      UI.hover(seg, () => UI.tip.rows("Weight", [{ value: b.w[m] + "%", name: LABEL[m], color: COLOR[m] }]));
      return seg;
    }));
    R.stack.setAttribute("aria-label", "Weight split: " + b.priority.map((m) => `${LABEL[m]} ${b.w[m]}%`).join(", "));
    R.stackKey.replaceChildren(...b.priority.map((m) => h("li", null, h("i", { style: { background: COLOR[m] } }), h("b", { class: "num" }, b.w[m] + "%"), LABEL[m])));
    R.rank.querySelectorAll("li.goals-r").forEach((li, i) => {
      const m = li.dataset.m, w = li.querySelector(".goals-rw");
      if (w) w.textContent = b.w[m] + "%";
      li.setAttribute("aria-label", `${i + 1}. ${LABEL[m]}, ${b.w[m]}%`);
    });
    R.follow.hidden = !b.custom;
  }

  function drawFloors() {
    if (!R.floors) return;
    const b = S.b;
    R.floors.replaceChildren(...Object.entries(FLOORS).map(([k, F]) => {
      const id = "goals-f-" + k;
      const on = b.floors[k] != null;
      const input = h("input", { id, type: "range", min: F.min, max: F.max, step: F.step, value: on ? b.floors[k] : b.mem[k], "aria-label": F.label });
      const out = h("output", { for: id, class: "num" });
      const hint = h("p", { class: "hint" });
      const tg = h("input", { type: "checkbox", role: "switch", "aria-label": F.label + ": on or off" });
      tg.checked = on;
      const wrap = h("div", { class: "goals-floor" });
      const paint = () => {
        const v = +input.value, live = tg.checked;
        input.style.setProperty("--f", ((v - F.min) / (F.max - F.min)) * 100 + "%");
        out.textContent = live ? F.out(v) : "Off";
        input.setAttribute("aria-valuetext", F.out(v));
        input.disabled = !live;
        wrap.classList.toggle("off", !live);
        hint.textContent = live ? F.hint(v, be()) : "No limit.";
      };
      tg.addEventListener("change", () => { b.floors[k] = tg.checked ? +input.value : null; paint(); update(); });
      input.addEventListener("input", () => { const v = +input.value; b.mem[k] = v; if (tg.checked) b.floors[k] = v; paint(); update(); });
      const apiLabel = (S.info.floors[k] || {}).label || F.label;
      wrap.append(
        h("div", { class: "goals-fh" }, h("label", { class: "sw" }, tg, h("i", { "aria-hidden": "true" }), h("span", null, F.label)), info(apiLabel + "."), out),
        h("div", { class: "lever" }, h("span", null, F.ends[0]), input, h("span", null, F.ends[1]), hint));
      paint();
      return wrap;
    }));
  }

  /** presets pressed, the follow-rank button, stale results and the adopt button */
  function update() {
    if (!R.builder) return;
    const g = goalOf(S.b);
    R.presets.querySelectorAll(".goals-preset").forEach((x) => { const p = (S.info.presets || []).find((q) => q.name === x.dataset.name); x.setAttribute("aria-pressed", String(!!p && same(g, p))); });
    const d = dirty();
    R.dirtyNote.hidden = !d || !!S.pending;
    R.el.classList.toggle("is-stale", d);
    if (R.stale) R.stale.hidden = !d;
    if (R.useBtn) { R.useBtn.disabled = d || !!S.pending; R.useBtn.title = d ? "Test your changes first" : ""; }
    R.testBtn.disabled = !!S.pending;
  }

  /* ---------------------------------------------------------------- test on the past year */
  function showProgress() {
    const slot = R.prog;
    if (!slot) return;
    const bar = h("i"), sec = h("span", { class: "num" }, "0 s");
    slot.replaceChildren(h("div", { class: "goals-prog", role: "status" }, h("span", null, "Replaying the past year"), h("span", { class: "goals-prog-bar" }, bar), sec));
    const tick = () => {
      if (!slot.isConnected || !S.pending) { clearInterval(iv); return; }
      const s = (performance.now() - S.t0) / 1000;
      bar.style.setProperty("--p", (94 * (1 - Math.exp(-s / 5))).toFixed(1) + "%");
      sec.textContent = Math.round(s) + " s";
    };
    const iv = setInterval(tick, 250);
    tick();
    R.el.classList.add("is-busy");
    update();
  }
  function runTest() {
    if (S.pending) return;
    const goal = goalOf(S.b);
    S.t0 = performance.now();
    S.err = null;
    S.pending = api("/api/goals/test", { method: "POST", body: { goal } })
      .then((r) => {
        S.test = r;
        UI.toast(`Tested ${r.evaluation.goal.label} on ${fmt.range(r.evaluation.test_from, r.evaluation.test_to)}.`);
        return true;
      })
      .catch((e) => { S.err = e.message; UI.toast(e.message, "err"); return false; })
      .finally(() => {
        S.pending = null;
        if (!R.el || !R.el.isConnected) return;
        R.prog.replaceChildren(S.err ? h("p", { class: "goals-small neg-t", role: "alert" }, S.err) : "");
        R.el.classList.remove("is-busy");
        drawAll();
        if (!S.err) scrollTo(resultsNode());
      });
    showProgress();
  }

  /* ---------------------------------------------------------------- results */
  /** the hero pair after a test: the trade-off scatter and next month's settings */
  function resultTop() {
    if (!S.test) return [];
    const E = S.test.evaluation, C = S.test.comparison || {};
    return [tradeCard(E, C), sideCard(E)];
  }
  function resultCards() {
    R.useBtn = null; R.stale = null;
    if (!S.test) return [K.card({ id: "tiles", title: "Results", span: 12, body: (b) => K.emptyState(b, { art: "chart", title: "No test yet", action: { label: "Test on past year", onClick: runTest } }) })];
    const E = S.test.evaluation;
    R.useBtn = h("button", { type: "button", class: "btn primary sm", onclick: openUse }, "Use this goal");
    const dl = (f, label) => h("a", { class: "btn line sm", href: `/api/goals/report?format=${f}`, download: "" }, svgEl(SVG.dl), label);
    R.stale = h("div", { class: "goals-stale", role: "status", hidden: true },
      svgEl(UI.icons.warn.replace('class="i" ', "")), h("span", null, `Results are for ${E.goal.label}`),
      h("button", { type: "button", class: "btn line sm", onclick: runTest }, "Test again"));
    const breaks = E.goal_line.breaks || [];
    const tilesC = K.card({ id: "tiles", title: "By metric", sub: fmt.range(E.test_from, E.test_to), span: 12, cls: "goals-resc",
      tools: [dl("html", "Report"), dl("md", "Markdown"), R.useBtn],
      help: "Each metric over the replay: the tested goal and today's rules, against what really happened on the same months. Hover a tile for the totals. " + (E.caveats || []).join(" "),
      body: (b) => b.append(...kids(R.stale,
        breaks.length ? h("p", { class: "goals-breaks" }, svgEl(UI.icons.warn.replace('class="i" ', "")), "Crosses a floor: " + breaks.join(", ")) : null,
        tiles(E))) });
    return [tilesC, rubricCard(E), monthsCard(E), decisionsCard(E)];
  }

  function tiles(E) {
    const G = E.goal_line, N = E.current_rules, A = E.actual;
    return h("div", { class: "goals-tiles" }, ORDER.map((m) => {
      const dG = +G.change[m] || 0, dN = +N.change[m] || 0, pG = +G.pct[m] || 0, pN = +N.pct[m] || 0;
      const vsN = m === "roas" ? G.roas - N.roas : G[m] - N[m];
      const rank = E.goal.priority.indexOf(m);
      const mx = Math.max(1e-9, Math.abs(dG), Math.abs(dN));
      const bar = (v, cls) => h("span", { class: "goals-dv-t" }, h("i", { class: ["goals-dv-b", v >= 0 ? "pos" : "neg", cls], style: { width: (Math.abs(v) / mx) * 50 + "%" } }));
      const why = (S.info.metrics[m] || {}).why || "";
      const t = h("article", { class: ["goals-tile", rank >= 0 && "in-goal"], style: { "--mc": COLOR[m] } },
        h("span", { class: "goals-tile-l" }, h("i", { class: "goals-dot", "aria-hidden": "true" }), LABEL[m],
          rank >= 0 ? h("span", { class: "goals-tile-r num", title: `Rank ${rank + 1} in this goal` }, "#" + (rank + 1)) : null,
          info(why + (m === "gross_profit" ? " The % is of gross profit before ad spend." : "") + " Change against what really happened over the same months.")),
        h("div", { class: "goals-tile-v" }, h("b", { class: ["num", dG > 0 ? "pos-t" : dG < 0 ? "neg-t" : ""] }, chg(m, dG)), h("span", { class: ["delta", "num", kind(pG)] }, pctTxt(pG))),
        h("div", { class: "goals-dv" },
          h("span", null, "Rules now"), bar(dN, "ghost"), h("span", { class: "num" }, chg(m, dN)),
          h("span", null, "This goal"), bar(dG), h("span", { class: "num" }, chg(m, dG))),
        h("span", { class: "goals-tile-n" }, "vs rules now ", h("b", { class: ["num", vsN > 0 ? "pos-t" : vsN < 0 ? "neg-t" : ""] }, chg(m, vsN)), h("span", { class: "num" }, " · " + pctTxt(pG - pN))));
      t.tabIndex = 0;
      UI.hover(t, () => UI.tip.rows(LABEL[m] + " over the year", [
        { value: tot(m, A[m]), name: "what really happened", color: "var(--neutral)" },
        { value: tot(m, N[m]), name: "rules as they are now", color: "var(--text)", rule: true },
        { value: tot(m, G[m]), name: "this goal", color: COLOR[m] }]));
      return t;
    }));
  }

  /* trade-off: every goal as a dot, revenue change across, gross-profit change up */
  function tradeCard(E, C) {
    let card = null;
    const pts = [];
    (C.goals || []).forEach((g, i) => pts.push({ kind: i === 0 ? "this" : "goal", label: g.label, g, x: +g.change.revenue, y: +g.change.gross_profit, color: COLOR[g.priority[0]] || "var(--neutral)", also: [] }));
    const cr = C.current_rules || E.current_rules;
    pts.push({ kind: "now", label: "Rules as they are now", g: cr, x: +cr.change.revenue, y: +cr.change.gross_profit, also: [] });
    pts.push({ kind: "actual", label: "What really happened", g: null, x: 0, y: 0, also: [] });
    const keyOf = (p) => Math.round(p.x / 2000) + "," + Math.round(p.y / 2000);
    const groups = new Map(), dots = [];
    for (const p of pts) {             // goals that land on the same spot share one dot (the tested goal comes first)
      if (p.kind === "now" || p.kind === "actual") { dots.push(p); continue; }
      const k = keyOf(p), f = groups.get(k);
      if (f) { f.also.push(p.label); continue; }
      groups.set(k, p); dots.push(p);
    }
    const order = { actual: 0, goal: 1, now: 2, this: 3 };
    dots.sort((a, b) => order[a.kind] - order[b.kind]);
    const body = h("div", { class: "goals-plot" });
    const tableBtn = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
    let tv = null;
    tableBtn.addEventListener("click", () => {
      const on = tableBtn.getAttribute("aria-pressed") !== "true";
      tableBtn.setAttribute("aria-pressed", String(on));
      body.hidden = on;
      if (on) {
        tv = h("div", { class: "tview" }, h("table", { class: "t" },
          h("thead", null, h("tr", null, ["Goal", "Revenue", "Gross profit", "ROAS", "Orders"].map((c, i) => h("th", { class: i ? "n" : null, scope: "col" }, c)))),
          h("tbody", null, pts.filter((p) => p.g).map((p) => h("tr", null, h("td", null, p.label + (p.kind === "this" ? " (tested)" : "")),
            ORDER.map((m) => h("td", { class: "n" }, chg(m, p.g.change[m]))))),
            h("tr", null, h("td", null, "What really happened"), ORDER.map((m) => h("td", { class: "n" }, tot(m, E.actual[m])))))));
        body.parentNode.append(tv);
      } else if (tv) { tv.remove(); tv = null; }
    });
    const legend = h("ul", { class: "legend goals-legend" },
      h("li", null, h("i", { class: "goals-k this", style: { "--mc": COLOR[E.goal.priority[0]] } }), "This goal"),
      h("li", null, h("i", { class: "goals-k goal" }), "Other goals"),
      h("li", null, h("i", { class: "goals-k now" }), "Rules as they are now"),
      h("li", null, h("i", { class: "goals-k act" }), "What really happened"));
    card = K.card({ id: "trade", title: "Trade-off", span: 8, hero: true, cls: "goals-trade", tools: [tableBtn], body: (bb) => bb.append(legend, body),
      help: "Each dot is a goal replayed on the same months: how much revenue (across) and gross profit (up) it adds against what really happened. Dot colour is the goal's first metric. Click a goal to load it." });
    const s = UI.s;
    const tipOf = (p) => {
      if (p.kind === "actual") return UI.tip.rows("What really happened", [{ value: tot("revenue", E.actual.revenue), name: "revenue", color: COLOR.revenue }, { value: tot("gross_profit", E.actual.gross_profit), name: "gross profit", color: COLOR.gross_profit }]);
      const rows = ORDER.map((m) => ({ value: chg(m, p.g.change[m]), name: m === "roas" ? "ROAS" : LABEL[m].toLowerCase(), color: COLOR[m] }));
      const out = UI.tip.rows(p.label + (p.also.length ? " · " + p.also.join(" · ") : ""), rows);
      if (p.g.breaks && p.g.breaks.length) out.push(h("div", { class: "t-p warn-t" }, "Crosses: " + p.g.breaks.join(", ")));
      if (p.kind === "goal") out.push(h("div", { class: "t-p muted" }, "Click to load it"));
      return out;
    };
    function draw() {
      body.replaceChildren();
      const W = Math.max(280, Math.round(body.clientWidth || 600)), narrow = W < 520, H = narrow ? 250 : 300;
      const xs = dots.map((p) => p.x).concat(0), ys = dots.map((p) => p.y).concat(0);
      const tx = UI.charts.ticks(Math.min(...xs), Math.max(...xs), narrow ? 3 : 5), ty = UI.charts.ticks(Math.min(...ys), Math.max(...ys), 4);
      const x0 = tx[0], x1 = tx[tx.length - 1], y0 = ty[0], y1 = ty[ty.length - 1];
      const yl = (v) => fmt.inr(v, { sign: true });
      const ml = Math.max(...ty.map((v) => yl(v).length)) * 6.9 + 14, mr = 18, mt = 28, mb = 44;
      const X = (v) => ml + ((v - x0) / (x1 - x0 || 1)) * (W - ml - mr), Y = (v) => mt + (1 - (v - y0) / (y1 - y0 || 1)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img",
        "aria-label": "Revenue change against gross profit change for each goal: " + dots.filter((p) => p.g).map((p) => `${p.label} ${fmt.inr(p.x, { sign: true })} revenue, ${fmt.inr(p.y, { sign: true })} gross profit`).join("; ") });
      if (x1 > 0 && y1 > 0) svg.append(s("rect", { class: "goals-q", x: X(0), y: mt, width: X(x1) - X(0), height: Y(0) - mt }));
      const ax = s("g", { class: "axis" });
      for (const v of ty) { svg.append(s("line", { class: "gridline", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v) })); ax.append(s("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, yl(v))); }
      for (const v of tx) { svg.append(s("line", { class: "gridline", x1: X(v), x2: X(v), y1: mt, y2: H - mb })); ax.append(s("text", { x: X(v), y: H - mb + 17, "text-anchor": v === x0 ? "start" : v === x1 ? "end" : "middle" }, fmt.inr(v, { sign: true }))); }
      svg.append(s("line", { class: "goals-zero", x1: ml, x2: W - mr, y1: Y(0), y2: Y(0) }), s("line", { class: "goals-zero", x1: X(0), x2: X(0), y1: mt, y2: H - mb }));
      ax.append(s("text", { class: "goals-axt", x: ml, y: 14, "text-anchor": "start" }, "Gross profit change ↑"),
        s("text", { class: "goals-axt", x: W - mr, y: H - 6, "text-anchor": "end" }, "Revenue change →"));
      if (x1 > 0 && y1 > 0) ax.append(s("text", { class: "goals-qt", x: W - mr - 6, y: mt + 14, "text-anchor": "end" }, "More of both"));
      svg.append(ax);
      for (const p of dots) {
        const cx = X(p.x), cy = Y(p.y), g = s("g", { class: ["goals-pt", p.kind].join(" "), tabindex: "0",
          role: p.kind === "goal" ? "button" : "img", "aria-label": p.g ? `${p.label}: revenue ${chg("revenue", p.x)}, gross profit ${chg("gross_profit", p.y)}` : p.label });
        if (p.kind === "actual") g.append(s("path", { d: `M${cx - 5} ${cy - 5}L${cx + 5} ${cy + 5}M${cx + 5} ${cy - 5}L${cx - 5} ${cy + 5}`, class: "goals-act" }));
        else if (p.kind === "now") g.append(s("circle", { cx, cy, r: 7, class: "goals-now-m" }));
        else if (p.kind === "this") g.append(s("circle", { cx, cy, r: 15, class: "goals-halo", style: `stroke:${p.color}` }), s("circle", { cx, cy, r: 9, class: "goals-dotm", style: `fill:${p.color}` }));
        else g.append(s("circle", { cx, cy, r: 6.5, class: "goals-dotm", style: `fill:${p.color}` }));
        if (p.kind === "this" || p.kind === "now") {
          const right = cx < W - 110, dy = p.kind === "this" ? -16 : 22;
          g.append(s("text", { class: "goals-pl", x: cx + (right ? 14 : -14), y: cy + dy, "text-anchor": right ? "start" : "end" }, p.kind === "this" ? "This goal" : "Rules now"));
        }
        g.append(s("circle", { cx, cy, r: 16, class: "goals-hit" }));
        g.addEventListener("pointermove", (e) => UI.tip.show(tipOf(p), e.clientX, e.clientY));
        g.addEventListener("pointerleave", () => UI.tip.hide());
        g.addEventListener("focus", () => { const r = g.getBoundingClientRect(); UI.tip.show(tipOf(p), r.left + r.width / 2, r.top); });
        g.addEventListener("blur", () => UI.tip.hide());
        if (p.kind === "goal") {
          const go = () => { const pr = (S.info.presets || []).find((x) => x.name === p.g.name); if (pr) { UI.tip.hide(); loadGoal(pr); UI.toast(`${pr.label} loaded. Test it to compare.`); scrollTo(R.builder); } };
          g.addEventListener("click", go);
          g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
        }
        svg.append(g);
      }
      body.append(svg);
    }
    let w0 = 0;
    const ro = new ResizeObserver(() => { if (!body.isConnected) { ro.disconnect(); return; } const w = Math.round(body.clientWidth); if (w && Math.abs(w - w0) > 1) { w0 = w; draw(); } });
    requestAnimationFrame(() => { ro.observe(body); });
    return card;
  }

  function sideCard(E) {
    const V = E.verdict || {}, use = !!V.use_goal_knobs;
    const cur = (E.current_rules && E.current_rules.knobs) || {};
    const kn = use ? (E.now.knobs || {}) : cur;
    const bb = kn.below_bar, np = kn.no_purchase, cb = cur.below_bar || {}, cn = cur.no_purchase || {};
    const freed = E.goal.freed_budget === "auto" ? (E.now.freed_budget || "move") : E.goal.freed_budget;
    const B = +E.breakeven_roas;
    const rows = [];
    const row = (text, was, tipText) => rows.push(h("li", null, svgEl(SVG.check, "i"), h("span", null, text),
      was != null ? h("span", { class: "pill warn goals-was" }, "was " + was) : h("span", { class: "goals-same" }, "same"), tipText ? info(tipText) : null));
    if (bb) {
      row(`Judge on ${bb.window_days} days`, bb.window_days !== cb.window_days ? `${cb.window_days} days` : null, "ROAS over this many days decides a pause.");
      row(`Pause under ${Math.round(bb.share_of_account * 100)}% of account ROAS`, bb.share_of_account !== cb.share_of_account ? `${Math.round(cb.share_of_account * 100)}%` : null,
        "The pause bar is the lower of break-even and this share of the account's 7-day ROAS.");
      row(`Never pause above ${(bb.share_of_breakeven * B).toFixed(1)}× ROAS`, bb.share_of_breakeven !== cb.share_of_breakeven ? `${(cb.share_of_breakeven * B).toFixed(1)}×` : null,
        `${bb.share_of_breakeven}× break-even (${B.toFixed(2)}×) caps the pause bar.`);
      row(`New ads get ${bb.launch_days} days`, bb.launch_days !== cb.launch_days ? `${cb.launch_days} days` : null, "Nothing new is paused before this day of its life.");
    } else rows.push(h("li", null, svgEl(SVG.check, "i"), h("span", null, "No new pauses under the ROAS bar"), info(E.now.note || "No setting kept every floor.")));
    if (np) row(`No sale after ${np.cpa_multiple}× CPA → pause`, np.cpa_multiple !== cn.cpa_multiple ? `${cn.cpa_multiple}×` : null, "A campaign that spends this many times the target cost per order with no purchase is paused.");
    row(freedWords(freed), freed !== cur.freed_budget ? (cur.freed_budget === "cut" ? "don't spend" : "move") : null,
      E.goal.freed_budget === "auto" ? "Picked by the test: it scored higher on the months before." : "Set by you in the goal.");
    const sh = E.scale_headroom || {};
    if (sh.value != null) rows.push(h("li", null, svgEl(SVG.check, "i"), h("span", null, `Raise budgets above ${(sh.value * B).toFixed(1)}× ROAS`), h("span", { class: "pill hold goals-was" }, "not replayed"), info(sh.why || "")));
    return K.card({ id: "verdict", title: "Next month", span: 4, cls: "goals-side",
      tools: [K.chip(use ? "Goal's settings" : "Today's settings", use ? "good" : "neutral")],
      help: (use ? "The goal's settings won the replay: from its next run the agent uses the settings below. " : "Today's settings stay; the goal only changes how the agent scores. ")
        + (V.why || "") + ` Picked on ${String(E.now.train_window || "the last 180 days")}.` + (E.now.note ? " " + E.now.note.charAt(0).toUpperCase() + E.now.note.slice(1) + "." : ""),
      body: (bb) => bb.append(h("ul", { class: "goals-do" }, rows)) });
  }

  function rubricCard(E) {
    const Rb = E.rubric || {};
    const ws = Rb.metrics || [];
    const fl = Rb.floors || [];
    const short = { min_roas_x_breakeven: "Account ROAS floor", max_gross_profit_drop_pct: "Max gross profit drop", max_revenue_drop_pct: "Max revenue drop" };
    return K.card({ id: "rubric", title: "How it's scored", span: 4, cls: "goals-rubric", help: Rb.score || "How the test scores a result.", body: (bb) => bb.append(
      h("ul", { class: "goals-rw-l" }, ws.map((x) => h("li", { style: { "--mc": COLOR[x.metric] } },
        h("span", { class: "goals-rw-n" }, h("i", { class: "goals-dot", "aria-hidden": "true" }), x.label, info(x.why)),
        h("span", { class: "goals-rw-t" }, h("i", { style: { width: Math.round(x.weight * 100) + "%" } })),
        h("b", { class: "num" }, Math.round(x.weight * 100) + "%")))),
      h("div", { class: "goals-sub" }, h("h3", null, "Floors")),
      fl.length ? h("ul", { class: "goals-fl-l" }, fl.map((x) => h("li", null, h("span", null, short[x.floor] || x.label, info(x.label + ".")), h("b", { class: "num" }, x.means))))
        : h("p", { class: "goals-small" }, "No floors: any result can win."),
      h("div", { class: "goals-sub" }, h("h3", null, "Freed budget"), info(FREED_INFO)),
      h("p", { class: "goals-small" }, (FREED.find((f) => f.value === Rb.freed_budget) || FREED[0]).label)) });
  }

  function monthsCard(E) {
    const lvl = (sa) => (sa == null ? 0 : sa <= 0.5 ? 1 : sa <= 0.75 ? 2 : 3);
    const cells = (E.by_month || []).map((x, i) => ({ ...x, head: monthName(x.month), year: i === 0 || x.month.endsWith("-01") ? "’" + x.month.slice(2, 4) : "" }));
    cells.push({ ...E.now, head: "Next", year: "", next: true });
    const cell = (c) => {
      const bb = c.knobs && c.knobs.below_bar, np = c.knobs && c.knobs.no_purchase, L = lvl(bb && bb.share_of_account);
      const same = c.note && c.note.startsWith("kept");
      const none = !bb;
      const el = h("div", { class: ["goals-mo", c.next && "next", none && "none"], tabindex: "0",
        "aria-label": `${c.next ? "Next month" : monthName(c.month, true)}: ${c.freed_budget === "cut" ? "don't spend freed money" : "move freed money"}, ${none ? "no new pauses" : `pause under ${Math.round(bb.share_of_account * 100)}% of account ROAS`}` },
        h("span", { class: "goals-mo-h" }, c.head, h("small", null, c.year || " ")),
        h("span", { class: ["goals-fb", c.freed_budget === "cut" ? "cut" : "move"] }, svgEl(c.freed_budget === "cut" ? SVG.cut : SVG.move), c.freed_budget === "cut" ? "Cut" : "Move"),
        h("span", { class: "goals-meter", "aria-hidden": "true" }, [1, 2, 3].map((k) => h("i", { class: k <= L ? "on" : null }))),
        h("span", { class: "goals-mo-d num" }, none ? "—" : `${bb.window_days}d`),
        same ? h("i", { class: "goals-mo-same", title: "Kept today's settings" }) : null);
      UI.hover(el, () => {
        const rows = [{ value: c.freed_budget === "cut" ? "Cut" : "Move", name: "freed budget", color: c.freed_budget === "cut" ? "var(--c2)" : "var(--c1)" }];
        if (bb) rows.push({ value: Math.round(bb.share_of_account * 100) + "%", name: "of account ROAS bar" }, { value: bb.window_days + " days", name: "judged on" },
          { value: bb.launch_days + " days", name: "grace for new ads" }, { value: (bb.share_of_breakeven * +E.breakeven_roas).toFixed(1) + "×", name: "never pause above" });
        if (np) rows.push({ value: np.cpa_multiple + "× CPA", name: "no-sale limit" });
        const out = UI.tip.rows(c.next ? "Next month" : monthName(c.month, true), rows);
        if (c.note) out.push(h("div", { class: "t-p muted" }, c.note.charAt(0).toUpperCase() + c.note.slice(1) + "."));
        return out;
      });
      return el;
    };
    return K.card({ id: "months", title: "Month by month", span: 8, cls: "goals-months", sub: `${(E.by_month || []).length} months`,
      help: "Before each month the goal picked its settings on the months before, never on hindsight. Bars show how strict the pause bar was; the dot means it kept today's settings. Hover a month for its settings.",
      body: (bb) => bb.append(
      h("div", { class: "goals-strip" }, cells.map(cell)),
      h("div", { class: "goals-strip-k" },
        h("span", null, h("span", { class: "goals-fb move" }, svgEl(SVG.move), "Move"), "freed money moved"),
        h("span", null, h("span", { class: "goals-fb cut" }, svgEl(SVG.cut), "Cut"), "not spent"),
        h("span", null, h("span", { class: "goals-meter" }, h("i", { class: "on" }), h("i"), h("i")), "lenient"),
        h("span", null, h("span", { class: "goals-meter" }, h("i", { class: "on" }), h("i", { class: "on" }), h("i", { class: "on" })), "strict"),
        h("span", null, h("i", { class: "goals-mo-same inline" }), "kept today's"))) });
  }

  function decisionsCard(E) {
    const D = E.decision_record || {}, right = +D.right || 0, wrong = +D.wrong || 0, n = +D.pauses || 0, other = Math.max(0, n - right - wrong);
    const top = [...(E.decisions || [])].sort((a, b) => Math.abs(b.goal_points || 0) - Math.abs(a.goal_points || 0)).slice(0, 8);
    const ringSlot = h("div", { class: "goals-ring" });
    const card = K.card({ id: "decisions", title: "Decision record", span: 12, cls: "goals-dec", sub: `${n} pauses`,
      help: ((E.rubric || {}).decision_call || "") + " Counted on the real days after each pause. Hover a pause for its spend and ROAS after.",
      body: (bb) => bb.append(
      h("div", { class: "goals-dec-top" }, ringSlot,
        h("div", { class: "goals-dec-n" },
          h("b", { class: "num" }, `${right} of ${right + wrong}`), h("span", null, "pauses were right"),
          h("div", { class: "goals-dec-bar", role: "img", "aria-label": `${right} right, ${wrong} wrong${other ? `, ${other} neither` : ""}` },
            right ? h("i", { class: "pos", style: { flex: String(right) } }) : null, wrong ? h("i", { class: "neg", style: { flex: String(wrong) } }) : null,
            other ? h("i", { class: "neu", style: { flex: String(other) } }) : null),
          h("ul", { class: "legend" }, h("li", null, h("i", { class: "k box", style: { background: "var(--pos)" } }), `${right} right`),
            h("li", null, h("i", { class: "k box", style: { background: "var(--neg)" } }), `${wrong} wrong`),
            other ? h("li", null, h("i", { class: "k box", style: { background: "var(--neutral)" } }), `${other} neither`) : null))),
      top.length ? h("div", { class: "goals-dl", role: "table", "aria-label": "Biggest decisions" },
        h("div", { class: "goals-dl-h", role: "row" }, h("span", { role: "columnheader" }, "Biggest pauses"), h("span", { role: "columnheader" }, "Revenue"), h("span", { role: "columnheader" }, "Gross profit"), h("span", { role: "columnheader" }, "Call")),
        top.map((d) => {
          const ok = d.call === "right";
          const r = h("div", { class: "goals-dl-r", role: "row", tabindex: "0" },
            h("span", { class: "goals-dl-c", role: "cell" }, h("b", { title: d.campaign }, d.campaign), h("small", { class: "num" }, `${fmt.date(d.paused_on, { year: true })} · ${d.rule === "no_purchase" ? "no sale" : "under the bar"} · ${d.freed_budget === "cut" ? "cut" : "moved"}`)),
            h("span", { class: ["num", d.revenue_change >= 0 ? "pos-t" : "neg-t"], role: "cell", "data-l": "Revenue" }, fmt.inr(d.revenue_change, { sign: true })),
            h("span", { class: ["num", d.gross_profit_change >= 0 ? "pos-t" : "neg-t"], role: "cell", "data-l": "Gross profit" }, fmt.inr(d.gross_profit_change, { sign: true })),
            h("span", { role: "cell" }, h("span", { class: ["pill", ok ? "pos" : d.call === "wrong" ? "neg" : "hold"] }, svgEl(ok ? SVG.check : SVG.cross, "i"), ok ? "Right" : d.call === "wrong" ? "Wrong" : "Neither")));
          UI.hover(r, () => UI.tip.rows(d.campaign, [
            { value: fmt.inr(d.spend_after), name: "spend after the pause", color: "var(--neutral)" },
            { value: fmt.roas(d.roas_after, { exact: true }), name: "its ROAS after (break-even " + fmt.roas(E.breakeven_roas, { exact: true }) + ")", color: "var(--text)", rule: true },
            { value: sgnNum(d.orders_change), name: "orders", color: COLOR.orders },
            { value: (d.goal_points > 0 ? "+" : "") + (+d.goal_points).toFixed(2), name: "goal points", color: "var(--text)" }]));
          return r;
        })) : h("p", { class: "goals-small" }, "No pauses in these months.")) });
    if (right + wrong) UI.charts.ring(ringSlot, { value: right, total: right + wrong, label: "right", color: "var(--pos)", size: 104 });
    return card;
  }

  /* ---------------------------------------------------------------- use this goal */
  function openUse() {
    if (!S.test || dirty()) return;
    const E = S.test.evaluation, g = E.goal;
    const ta = h("textarea", { class: "field goals-why", rows: "3", maxlength: "500", placeholder: "For example: festive season, we want reach over margin", "aria-label": "Why this goal?", required: true });
    const err = h("p", { class: "goals-small neg-t", role: "alert", hidden: true });
    const busy = h("p", { class: "goals-small", hidden: true }, "Testing once more and saving. About 10 seconds.");
    UI.modal({
      title: "Use this goal?",
      body: (el) => el.append(h("div", { class: "goals-use" },
        h("div", { class: "goals-m-goal" }, h("b", null, g.label), chipsOf(g, { small: true })),
        h("p", { class: "goals-small" }, `Over ${fmt.range(E.test_from, E.test_to)}: ${chg("revenue", E.goal_line.change.revenue)} revenue, ${chg("gross_profit", E.goal_line.change.gross_profit)} gross profit.`),
        h("label", { class: "goals-lab", for: "goals-why" }, "Why this goal?"), Object.assign(ta, { id: "goals-why" }),
        err, busy,
        h("div", { class: "goals-safe" }, K.chip("Nothing changes on Meta"), K.chip("Approvals still apply"),
          info("This writes the agent's own settings and logs the change with your reason. Dry run stays on; you still approve every action.")))),
      actions: [
        { label: "Cancel", kind: "text" },
        { label: "Use goal", kind: "primary", onClick: async ({ el }) => {
          const why = ta.value.trim();
          if (!why) { err.textContent = "Say why, in a few words. It goes in the log."; err.hidden = false; ta.focus(); return false; }
          err.hidden = true; busy.hidden = false; ta.disabled = true;
          try {
            const r = await api("/api/goals/set", { method: "POST", body: { goal: g, why, test_from: E.test_from, test_to: E.test_to } });
            S.written = r;
            UI.toast(`Goal set: ${(r.goal && r.goal.label) || g.label}. Nothing changes on Meta.`);
            try { S.info = await api("/api/goals"); } catch (e) { /* header keeps the old goal */ }
            if (R.el && R.el.isConnected) { drawAll(); scrollTo(R.el.querySelector('[data-card="written"]'), "nearest"); }
            return true;
          } catch (e) {
            busy.hidden = true; ta.disabled = false;
            err.textContent = e.message; err.hidden = false;
            return false;
          }
        } },
      ],
    });
  }

  window.SCREENS.push({ id: ID, label: "Goals", icon: ICON, render,
    about: "Rank what the agent optimises for (profit, revenue, ROAS, orders), set lines it may never cross, and replay the goal on the past year against today's rules before you adopt it. Nothing here talks to Meta." });
})();
