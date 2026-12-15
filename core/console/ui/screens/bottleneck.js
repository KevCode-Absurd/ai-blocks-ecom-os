/* Bottleneck analysis (#bottleneck, PRD 27): walks from net sales down a tree of formulas to the one lever that moved,
   checks up to three likely causes, and tracks one fix with a date to judge it.
   API: GET /api/desk/bottleneck?compare=&customers=[&from=&to=&vs=&cmp_from=&cmp_to=], POST /api/desk/bottleneck/track,
   POST /api/desk/bottleneck/stop. The "A vs B" dates line opens the header's date picker (UI.rangePicker) with
   "Compare to": the previous period (default), the same period last year, or custom days.
   Styles: screens/bottleneck.css (prefix bn-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h16l-6 8v6l-4 2v-8z"/></svg>';
  const ABOUT = {
    title: "Bottleneck analysis",
    body: "Why net sales moved: the page walks from net sales down to the one lever that moved, checks the likely causes, and gives one fix with a date to judge it.",
  };
  // rng: the owner's own dates from the picker {preset, from, to, vs, cmpFrom, cmpTo}; null keeps the default (last 7 days vs the 7 before)
  const S = { data: null, token: 0, busy: false, acting: "", compare: "week", customers: "all", sel: [], rng: null };
  let ROOT = null, CTX = null, WRAP = null, TREE = null;

  /* ------------------------------------------------------------------ small helpers */
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const noDash = (s) => String(s === null || s === undefined ? "" : s).replace(/\s*\u2014\s*/g, ", ").trim();
  const day = (iso) => (iso ? fmt.date(String(iso).slice(0, 10)) : "");
  const range = (w) => (w && w.from && w.to ? `${day(w.from)} to ${day(w.to)}` : "");
  const intl = () => (typeof fmt.intl === "function" ? fmt.intl() : false);
  const whole = (v) => new Intl.NumberFormat(intl() ? "en-US" : "en-IN", { maximumFractionDigits: 0 }).format(Math.round(v));
  const MINUS = "−";
  const neg = (txt, v) => (v < 0 ? MINUS + txt.replace(/^-/, "") : txt);
  /** a node's value in its own format: money, count, pct (share of gross sales) or rate */
  function val(v, f) {
    if (!ok(v)) return "n/a";
    const x = +v, a = Math.abs(x);
    if (f === "money") return K.money(x);
    if (f === "count") return neg(whole(a), x);
    if (f === "pct") return neg(`${(a * 100).toFixed(1)}%`, x);
    // conversion-like rates (~0.02) as a percent; tiny ones (orders per click) keep two significant digits; others (units per order) as 1.52
    if (f === "rate") return neg(a >= 1 ? a.toFixed(2) : a === 0 || a >= 0.001 ? `${(a * 100).toFixed(2)}%` : `${+(a * 100).toPrecision(2)}%`, x);
    return String(x);
  }
  const fmtOf = (f) => (v) => val(v, f);
  const VS_TEXT = { previous: "vs the days before", year: "vs the same days last year", custom: "vs the days you picked" };
  const vsOf = () => { const c = (S.data && S.data.compare) || {}; return c.vs || (c.yoy ? "year" : "previous"); };
  const vsText = () => VS_TEXT[vsOf()] || VS_TEXT.previous;
  /** ▲▼ change; the arrow is good when the money impact is positive (sign -1 nodes: a rise is bad) */
  function deltaEl(pct, impact, n) {
    // a share of gross sales (discount rate, return rate) reads better as a points move than as a % of a %
    if (n && n.fmt === "pct" && ok(n.now) && ok(n.before)) {
      const pts = (+n.now - +n.before) * 100, imp = ok(impact) ? +impact : 0;
      const r = Math.round(pts * 10) / 10;
      const dir = r === 0 || imp === 0 ? "" : imp > 0 ? "up" : "down";
      const txt = r === 0 ? "0 pts" : `${r > 0 ? "+" : MINUS}${Math.abs(r).toFixed(1)} pts`;
      return h("span", { class: ["delta", dir, r < 0 ? "fall" : "rise"], title: vsText(), "aria-label": `${txt} ${vsText()}` }, txt);
    }
    if (!ok(pct)) return h("span", { class: "delta" });
    const imp = ok(impact) ? +impact : 0;
    const good = imp === 0 ? "none" : (imp > 0) === (+pct > 0) ? "up" : "down";
    return K.delta(+pct, good, { title: vsText() });
  }
  /** money moved: green up, red down (the only red and green on the page) */
  function impactEl(v) {
    if (!ok(v) || Math.round(+v) === 0) return h("span", { class: "bn-imp" }, K.money(0));
    return h("span", { class: ["bn-imp", +v > 0 ? "bn-up" : "bn-down"] }, K.money(+v, { sign: true }));
  }
  function shareText(s) {
    if (!ok(s)) return "";
    if (+s > 1.005) return "More than all of the change";
    if (+s < -0.005) return "Pushed the other way";
    return `${Math.round(+s * 100)}% of the change`;
  }
  function netShare(s) {
    if (!ok(s)) return "";
    if (+s > 1.005) return "more than all of the change";
    if (+s < -0.005) return `${Math.round(-s * 100)}% against the change`;
    return `${Math.round(+s * 100)}% of the change`;
  }
  const sentence = (t) => { const x = noDash(t); return !x ? "" : /[.?]$/.test(x) ? x : `${x}.`; };
  function addDays(n) {
    const t = new Date();
    t.setDate(t.getDate() + Math.max(1, Math.round(+n || 7)));
    const p = (x) => String(x).padStart(2, "0");
    return `${t.getFullYear()}-${p(t.getMonth() + 1)}-${p(t.getDate())}`;
  }

  /* ------------------------------------------------------------------ data */
  function chainOf(ids, root) {
    if (!root || !root.id) return [];
    const out = [root.id];
    let cur = root;
    const list = Array.isArray(ids) ? ids : [];
    for (const id of list.slice(list[0] === root.id ? 1 : list.length)) {
      const c = (cur.children || []).find((x) => x && x.id === id);
      if (!c) break;
      out.push(id); cur = c;
    }
    return out;
  }
  // the chain the page opens on: the path to the bottleneck; with no bottleneck, what drove the rise
  function startChain(d) {
    const root = d && d.tree;
    if (!root) return [];
    const path = chainOf(d.path, root);
    if (path.length > 1 || d.bottleneck) return path;
    const drv = chainOf(d.drivers, root);
    return drv.length > 1 ? drv : path;
  }
  function findNode(root, id) {
    if (!root) return null;
    if (root.id === id) return root;
    for (const c of root.children || []) { const f = findNode(c, id); if (f) return f; }
    return null;
  }
  const sortKids = (n) => (n.children || []).filter((c) => c && c.id).slice().sort((a, b) => Math.abs(+b.impact || 0) - Math.abs(+a.impact || 0));

  const rangeBody = () => (S.rng ? { from: S.rng.from, to: S.rng.to, vs: S.rng.vs, cmp_from: S.rng.cmpFrom, cmp_to: S.rng.cmpTo } : null);
  const url = () => {
    const q = new URLSearchParams({ compare: S.compare, customers: S.customers });
    const r = rangeBody();
    if (r) for (const [k, v] of Object.entries(r)) if (v) q.set(k, v);
    return `/api/desk/bottleneck?${q}`;
  };
  function accept(d) {
    S.data = d || {};
    if (S.data.compare && S.data.compare.key) S.compare = S.data.compare.key;
    if (S.data.customers) S.customers = S.data.customers;
    S.sel = startChain(S.data);
  }
  function setBusy(on) {
    S.busy = on;
    if (!WRAP) return;
    WRAP.classList.toggle("is-busy", on);
    if (on) WRAP.setAttribute("aria-busy", "true"); else WRAP.removeAttribute("aria-busy");
    const line = WRAP.querySelector(".k-load-line");
    if (line) line.classList.toggle("is-on", on);
  }
  // a picker changed: keep the old page on screen, quietly busy, then swap in the new one
  async function reload() {
    const my = ++S.token;
    setBusy(true);
    let d;
    try { d = await CTX.api(url(), { fresh: true }); } catch (e) {
      if (my !== S.token) return;
      setBusy(false);
      K.toast(e.message || "Could not reload", "err");
      return;
    }
    if (my !== S.token || !ROOT || !ROOT.isConnected) return;
    accept(d);
    S.busy = false;
    draw();
  }
  async function act(key, path, body, okMsg) {
    S.acting = key; draw();
    try {
      const r = await CTX.api(path, { method: "POST", body });
      const my = ++S.token;
      const d = await CTX.api(url(), { fresh: true });
      if (my === S.token) accept(d);
      K.toast(typeof okMsg === "function" ? okMsg(r) : okMsg, "ok");
    } catch (e) { K.toast(e.message || "That did not work", "err"); }
    S.acting = "";
    if (ROOT && ROOT.isConnected) draw();
  }
  function trackFix() {
    const bn = S.data && S.data.bottleneck;
    if (!bn) return;
    const hyps = bn.hypotheses || [];
    const hyp = bn.best || (hyps[0] && hyps[0].id);
    if (!hyp) return;
    act("track", "/api/desk/bottleneck/track", { node: bn.id, hypothesis: hyp, compare: S.compare, customers: S.customers, range: rangeBody() },
      (r) => (r && r.fix && r.fix.check_on ? `Fix tracked. Check it on ${day(r.fix.check_on)}.` : "Fix tracked."));
  }
  function stopFix() {
    act("stop", "/api/desk/bottleneck/stop", {}, "Stopped tracking. It stays in your past fixes.");
  }

  /* ------------------------------------------------------------------ 2. the running fix */
  function fixLine(d) {
    const f = d.fix;
    if (!f) return null;
    const what = noDash(f.title || f.label || f.fix || "One change");
    const tipBody = [sentence(f.fix), f.label ? `Lever: ${noDash(f.label)}.` : "", f.time_to_fix ? `Time to see it work: ${noDash(f.time_to_fix)}.` : "",
      f.started ? `Started ${day(f.started)}.` : ""].filter(Boolean).join(" ");
    return h("div", { class: "bn-fixline", role: "status" },
      h("i", { class: "bn-fdot", "aria-hidden": "true" }),
      h("span", { class: "bn-fixtxt" }, "Tracking a fix for: ", h("b", null, what), f.check_on ? ` · check on ${day(f.check_on)}` : ""),
      tipBody ? K.help({ title: "The fix you are tracking", body: tipBody }) : null,
      h("span", { class: "bn-grow" }),
      K.rowMenu([{ label: "Stop tracking", danger: true, onClick: stopFix }], "Fix actions"));
  }

  /* ------------------------------------------------------------------ 1. the two pickers */
  /** the "A vs B" dates line: it opens the date picker (dates, then Compare to), so the dates are the control */
  function rangePick(d) {
    const c = d.compare || {};
    // across two years both sides name their year (6 Dec 2026 to 12 Dec 2026 vs 6 Dec 2025 to 12 Dec 2025)
    const yr = (w) => (w && w.from ? String(w.from).slice(0, 4) + String(w.to).slice(0, 4) : "");
    const yday = (iso) => fmt.date(String(iso).slice(0, 10), { year: true });
    const both = c.now && c.before && yr(c.before) !== yr(c.now);
    const side = (w) => (both ? `${yday(w.from)} to ${yday(w.to)}` : range(w));
    const when = c.now && c.before ? `${side(c.now)} vs ${side(c.before)}` : noDash(c.label);
    if (!when) return null;
    const VS_NAME = { previous: "the previous period", year: "the same period last year", custom: "the days you picked" };
    const btn = h("button", { type: "button", class: "bn-range bn-range-btn num",
      "aria-label": `Dates: ${when}. Compared with ${VS_NAME[vsOf()] || VS_NAME.previous}. Change dates` }, when);
    btn.title = [`Compared with ${VS_NAME[vsOf()] || VS_NAME.previous}.`, d.as_of ? `Data up to ${day(d.as_of)}.` : "", "Click to change."].filter(Boolean).join(" ");
    const wrap = h("span", { class: "bn-range-wrap" }, btn);
    if (UI.rangePicker) {
      UI.rangePicker({
        btn, host: wrap, compare: true, label: "Dates to compare",
        get: () => ({ preset: (S.rng && S.rng.preset) || "custom", from: c.now && c.now.from, to: c.now && c.now.to,
          vs: vsOf(), cmpFrom: c.before && c.before.from, cmpTo: c.before && c.before.to }),
        onApply: (p) => { S.rng = p; reload(); },
      });
    }
    return wrap;
  }
  function controls(d) {
    const showCus = !(d.sources && d.sources.customers === false);
    const cus = showCus ? K.seg([
      { value: "all", label: "All" },
      { value: "new", label: "New" },
      { value: "returning", label: "Returning" },
    ], S.customers, (v) => { S.customers = v; reload(); }, { small: true, label: "Customers" }) : null;
    return h("div", { class: "bn-ctl" },
      cus ? h("div", { class: "bn-ctl-g" }, h("span", null, "Customers"), cus.el) : null,
      rangePick(d));
  }
  /** a window with no orders: say so (with the dates) instead of a tree of zeros */
  function emptyBlock(d) {
    const c = d.compare || {}, w = d.empty === "before" ? c.before : c.now;
    const box = h("div", { class: "bn-empty" });
    const long = (iso) => fmt.date(String(iso).slice(0, 10), { year: true });
    const start = d.data_from ? ` Your orders start ${long(d.data_from)}.` : "";
    K.emptyState(box, { art: "calm", title: "No data for that period",
      hint: `No orders from ${w ? `${long(w.from)} to ${long(w.to)}` : "those days"}.${d.empty === "before" ? start : ""} Pick other dates, or compare with the previous period.` });
    return box;
  }

  /* ------------------------------------------------------------------ 3. the answer */
  const SEASON = { seasonal: "Seasonal", structural: "Not seasonal", both: "Seasonal, but worse than last year", flat: "Flat vs last year" };
  function answer(d) {
    const hd = d.headline || {}, src = d.sources || {};
    const before = vsOf() === "year" ? "last year" : "was";
    const num = (id, label, x, f, help) => (x && ok(x.now) ? {
      id: `bn-${id}`, label, num: +x.now, fmt: fmtOf(f), delta: ok(x.pct) ? +x.pct : null, good: "up", deltaTitle: vsText(),
      sub: ok(x.before) ? `${before} ${val(x.before, f)}` : null, help,
    } : null);
    const nums = [num("net", "Net sales", hd.net, "money", "Gross sales minus discounts, returns and tax, plus shipping charged.")];
    if (src.sessions !== false && hd.sessions && ok(hd.sessions.now)) nums.push(num("sessions", "Sessions", hd.sessions, "count", "Visits to the store."));
    else nums.push(num("orders", "Orders", hd.orders, "count", "Store orders. Connect GA4 to split them into sessions and conversion rate."));
    if (hd.cvr && ok(hd.cvr.now)) nums.push(num("cvr", "Conversion rate", hd.cvr, "rate", "Orders divided by sessions."));
    nums.push(num("aov", "Order value", hd.aov, "money", "Average gross sales per order."));
    const mode = d.mode || "none";
    const verdict = mode === "fall" ? "bad" : mode === "drag" ? "attention" : "good";
    const status = d.bottleneck ? (mode === "drag" ? "Biggest drag found" : "Bottleneck found") : mode === "fall" ? "No single lever" : "Nothing holding sales back";
    const c = d.compare || {};
    const take = K.takeaway({
      id: "bottleneck", metricsKey: "bottleneck", editable: false, max: 4, verdict, status,
      headline: d.sentence ? { text: noDash(d.sentence), verdict } : null,
      say: [noDash(c.label), d.as_of ? `Data up to ${day(d.as_of)}` : ""].filter(Boolean).join(". "),
      numbers: nums.filter(Boolean),
      loading: S.busy,
    });
    const chips = [];
    const ss = hd.season || {};
    if (ss.verdict && SEASON[ss.verdict]) {
      const ch = K.chip(SEASON[ss.verdict], "neutral");
      K.tip(ch, { title: "Seasonal check", body: [sentence(ss.text), ok(ss.ly_pct) ? `The same weeks last year moved ${fmt.delta(+ss.ly_pct) || "0%"}.` : ""].filter(Boolean).join(" ") });
      chips.push(ch);
    }
    if (hd.drove === "new" || hd.drove === "returning") {
      const ch = K.chip(hd.drove === "new" ? "Mostly new customers" : "Mostly returning customers", "neutral");
      K.tip(ch, hd.drove === "new" ? "Most of the change came from first-time buyers. New drops point to paid and cold traffic."
        : "Most of the change came from repeat buyers. Returning drops point to email and owned channels.");
      chips.push(ch);
    }
    return h("div", { class: "bn-answer" }, take, chips.length ? h("div", { class: "bn-chips" }, chips) : null);
  }

  /* ------------------------------------------------------------------ 4. walk the tree */
  function nodeTip(n) {
    const parts = [...new Set([n.help, n.note, n.season && n.season.text].map(sentence).filter(Boolean))];
    if (ok(n.before)) parts.push(`Before: ${val(n.before, n.fmt)}.`);
    return { title: noDash(n.label), body: parts.join(" ") };
  }
  function nodeCard(n, level, d) {
    const bn = d.bottleneck;
    const sel = S.sel[level] === n.id;
    const isBn = bn && bn.id === n.id;
    const card = h("div", {
      class: ["bn-node", sel && "is-sel", n.on_path && "is-path", isBn && "is-bn"],
      role: "button", tabindex: "0", "aria-pressed": sel ? "true" : "false", dataset: { id: n.id, lv: String(level) },
      "aria-label": `${noDash(n.label)}: ${val(n.now, n.fmt)}`,
    },
      h("div", { class: "bn-node-h" }, h("span", { class: "bn-node-l", title: noDash(n.label) }, noDash(n.label)), K.help(nodeTip(n))),
      h("div", { class: "bn-node-v" }, h("b", null, val(n.now, n.fmt)), deltaEl(n.pct, n.impact, n)),
      level > 0 ? h("div", { class: "bn-share" },
        h("span", { class: "bn-bar", "aria-hidden": "true" }, h("i", { style: { width: `${Math.round(Math.max(0, Math.min(1, ok(n.share) ? +n.share : 0)) * 100)}%` } })),
        h("small", null, shareText(n.share))) : h("div", { class: "bn-share" }, h("small", null, noDash((d.compare || {}).label))),
      h("div", { class: "bn-node-f" }, impactEl(n.impact),
        isBn ? h("span", { class: "bn-mark" }, d.mode === "drag" ? "Biggest drag" : "Bottleneck") : null));
    const go = () => pick(level, n.id);
    card.addEventListener("click", (e) => { if (e.target.closest && e.target.closest("button")) return; go(); });
    card.addEventListener("keydown", (e) => {
      if (e.target !== card) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); }
    });
    return card;
  }
  function pick(level, id) {
    const d = S.data || {};
    const path = startChain(d);
    S.sel = path[level] === id && path.slice(0, level).every((x, i) => x === S.sel[i]) ? path.slice() : S.sel.slice(0, level).concat(id);
    drawTree();
    if (!TREE) return;
    const back = [...TREE.querySelectorAll(".bn-node")].find((x) => x.dataset.id === id && x.dataset.lv === String(level));
    if (back) back.focus({ preventScroll: true });
  }
  function drawTree() {
    const d = S.data || {};
    if (!TREE || !d.tree) return;
    const root = d.tree;
    const levels = [h("div", { class: "bn-level", style: { "--lv": "0" } }, h("div", { class: "bn-row" }, nodeCard(root, 0, d)))];
    let cur = root, i = 0;
    while (cur && (cur.children || []).length && i < 12) {
      const kids = sortKids(cur);
      levels.push(h("div", { class: ["bn-level", "has-up"], style: { "--lv": String(i + 1) } },
        h("div", { class: "bn-lvl-h" }, `Inside ${noDash(cur.label)}`),
        h("div", { class: "bn-row" }, kids.map((k) => nodeCard(k, i + 1, d)))));
      cur = kids.find((k) => k.id === S.sel[i + 1]) || null;
      i += 1;
    }
    // where the person is against where the engine landed
    const bn = d.bottleneck, last = S.sel[S.sel.length - 1];
    const look = h("p", { class: "bn-look" });
    if (bn && last && last !== bn.id) {
      const at = findNode(root, last);
      const noun = d.mode === "drag" ? "biggest drag" : "bottleneck";
      look.append(`You're looking at ${noDash(at ? at.label : last)}. The engine's ${noun} is ${noDash(bn.label)}. `,
        h("button", { type: "button", class: "bn-link", onclick: () => { S.sel = startChain(d); drawTree(); } }, "Go back to it"));
    }
    TREE.replaceChildren(h("div", { class: "bn-tree" }, levels), look);
  }
  function treeCard(d) {
    if (!d.tree) return null;
    TREE = h("div", { class: "bn-tree-wrap" });
    drawTree();
    return K.card({
      id: "bn-tree", title: "Walk the tree", expand: false, body: TREE,
      help: "Each box is one number and the parts it is made of sit below it. The page opens already walked down to the lever that moved most. The bar shows each part's share of the change one level up. Click any box to open it.",
    });
  }

  /* ------------------------------------------------------------------ 5. the bottleneck card */
  const VERD = { holds: ["Holds", "holds"], cant: ["Can't check", "cant"], killed: ["Killed", "killed"] };
  function evidence(bn) {
    const s = bn.series || {};
    const pts = (arr) => (Array.isArray(arr) ? arr : []).map((p, i) => ({ x: i + 1, y: p && ok(p.v) ? +p.v : null })).filter((p) => ok(p.y));
    const series = [
      { name: "Now", color: "var(--violet)", points: pts(s.now) },
      { name: "Before", color: "var(--muted)", points: pts(s.before) },
      { name: "Last year", color: "var(--bn-ly)", points: pts(s.ly) },
    ].filter((x) => x.points.length);
    const box = h("div", { class: "bn-ev" });
    if (!series.length) { box.append(h("p", { class: "bn-sub" }, "No daily numbers for this lever.")); return box; }
    K.charts.line(box, series, { yFmt: fmtOf(bn.fmt), xFmt: (x) => `Day ${x}`, height: 180, dualAxis: false, legend: true, label: `${noDash(bn.label)} by day` });
    return box;
  }
  function bandsBlock(b) {
    if (!b || !Array.isArray(b.edges) || !b.edges.length) return null;
    const sum = (xs) => (Array.isArray(xs) ? xs : []).reduce((t, x) => t + (+x || 0), 0);
    const na = +b.na || sum(b.a) || 1, nb = +b.nb || sum(b.b) || 1;   // a = now, b = before
    const rows = b.edges.map((e, i) => ({ lo: e, hi: b.edges[i + 1], now: (+((b.a || [])[i]) || 0) / na, before: (+((b.b || [])[i]) || 0) / nb }));
    const top = Math.max(0.01, ...rows.flatMap((r) => [r.now, r.before]));
    const pc = (x) => `${(x * 100).toFixed(1)}%`;
    const body = h("div", { class: "bn-stack" },
      h("div", { class: "bn-bands", role: "img", "aria-label": "Share of orders in each order value band, before and now" },
        rows.map((r) => h("div", { class: "bn-band", title: `${ok(r.hi) ? `${K.money(r.lo)} to ${K.money(r.hi)}` : `${K.money(r.lo)} and up`}: before ${pc(r.before)}, now ${pc(r.now)} of orders` },
          h("i", { class: "b", style: { height: `${Math.round((100 * r.before) / top)}%` } }),
          h("i", { class: "n", style: { height: `${Math.round((100 * r.now) / top)}%` } }),
          h("small", null, K.money(r.lo))))),
      h("div", { class: "bn-key" }, h("span", { class: "bn-sw b" }), "Before", h("span", { class: "bn-sw n" }), "Now"));
    return K.disclose({ summary: "Order value curve", hint: "Share of orders in each price band", body });
  }
  function hypList(bn) {
    const hyps = (bn.hypotheses || []).slice(0, 3);
    if (!hyps.length) return h("p", { class: "bn-sub" }, "No likely cause to check for this lever yet.");
    return h("ul", { class: "bn-hyps" }, hyps.map((x) => {
      const [lab, cls] = VERD[x.verdict] || VERD.cant;
      const best = bn.best && x.id === bn.best;
      return h("li", { class: ["bn-hyp", `v-${cls}`, best && "is-best"] },
        h("span", { class: "bn-dot", "aria-hidden": "true" }),
        h("div", { class: "bn-hyp-b" },
          h("div", { class: "bn-hyp-t" }, h("b", null, noDash(x.title)), h("span", { class: "bn-verd" }, lab), best ? h("span", { class: "bn-best" }, "Most likely") : null),
          x.reason ? h("span", { class: "bn-hyp-r" }, noDash(x.reason)) : null));
    }));
  }
  function bottleneckCard(d) {
    const bn = d.bottleneck;
    if (!bn) {
      const calm = d.mode === "fall" ? "No single lever explains the change in this window" : "Nothing is holding sales back in this window";
      return h("p", { class: "bn-calm" }, h("i", { "aria-hidden": "true" }), calm);
    }
    const drag = d.mode === "drag";
    const hyps = bn.hypotheses || [];
    const running = Boolean(d.fix);
    const checkOn = day(addDays(bn.days));
    const btn = h("button", {
      type: "button", class: "btn primary sm",
      disabled: running || Boolean(S.acting) || !hyps.length || null,
      onclick: trackFix,
    }, S.acting === "track" ? "Tracking..." : "Track this fix");
    const btnWrap = h("span", { class: "bn-btnwrap", title: running ? "One change at a time" : null }, btn);
    K.tip(btnWrap, running ? { title: "One change at a time", body: "A fix is already running. Stop it or wait for its check date first." }
      : { title: "Track this fix", body: `Logs this one change and checks it on ${checkOn}. Change nothing else until then, so you know what worked.` });
    const fix = h("div", { class: "bn-fix" },
      bn.loop ? h("div", { class: "bn-loop" }, K.chip("May be a loop", "attention"), h("span", null, noDash(bn.loop))) : null,
      h("small", { class: "bn-cap" }, "The fix"),
      h("p", { class: "bn-fix-t" }, noDash(bn.fix || "No fix named yet.")),
      bn.time_to_fix ? h("p", { class: "bn-sub" }, `Time to see it work: ${noDash(bn.time_to_fix)}`) : null,
      h("div", { class: "bn-act" }, btnWrap));
    const stat = h("div", { class: "bn-stat" },
      h("span", null, "Before ", h("b", null, val(bn.before, bn.fmt))),
      h("span", null, "Now ", h("b", null, val(bn.now, bn.fmt))),
      h("span", null, "On net sales ", impactEl(bn.impact)));
    const left = h("div", { class: "bn-stack" }, stat, evidence(bn), bandsBlock(bn.bands));
    const right = h("div", { class: "bn-stack" }, h("small", { class: "bn-cap" }, "Likely causes, each checked"), hypList(bn), fix);
    const sub = [bn.fmt === "pct" && ok(bn.now) && ok(bn.before) ? deltaEl(null, 0, bn).textContent : fmt.delta(bn.pct), netShare(bn.share_of_net)].filter(Boolean).join(" · ");
    return K.card({
      id: "bn-card", title: `${drag ? "Biggest drag" : "Bottleneck"}: ${noDash(bn.label)}`, sub, expand: false,
      help: drag ? "Sales rose, but this lever pulled the other way the most. The chart shows each day of this window against the window before."
        : "The lever at the end of the walk. The chart shows each day of this window against the window before, and last year when there is one.",
      body: h("div", { class: "bn-bn" }, left, right),
    });
  }

  /* ------------------------------------------------------------------ 6. new vs returning */
  function splitBlock(d) {
    const sp = d.split;
    if (!sp) return null;
    const rows = [["new", "New customers"], ["returning", "Returning customers"]].filter(([k]) => sp[k] && (ok(sp[k].now) || ok(sp[k].before)));
    if (!rows.length) return null;
    const top = Math.max(1, ...rows.flatMap(([k]) => [Math.abs(+sp[k].now || 0), Math.abs(+sp[k].before || 0)]));
    const w = (v) => `${Math.round((100 * Math.abs(+v || 0)) / top)}%`;
    const body = h("div", { class: "bn-stack" },
      h("div", { class: "bn-split" }, rows.map(([k, label]) => {
        const x = sp[k];
        return h("div", { class: "bn-sp-row" },
          h("span", { class: "bn-sp-l" }, label),
          h("span", { class: "bn-sp-bars", "aria-hidden": "true" },
            h("i", { class: "b", style: { width: w(x.before) } }), h("i", { class: "n", style: { width: w(x.now) } })),
          h("span", { class: "bn-sp-v" }, K.money(x.now)),
          deltaEl(x.pct, x.change),
          impactEl(x.change));
      })),
      h("div", { class: "bn-key" }, h("span", { class: "bn-sw b" }), "Before", h("span", { class: "bn-sw n" }), "Now"));
    const drove = d.headline && d.headline.drove;
    return K.disclose({ summary: "New vs returning", hint: "Net sales by customer type", meta: drove === "new" ? "Mostly new" : drove === "returning" ? "Mostly returning" : null, body, cls: "bn-disc" });
  }

  /* ------------------------------------------------------------------ 7. how it works */
  const STEPS = [
    ["Revenue equation", "Net sales is gross sales minus discounts, returns and tax, plus shipping charged. Gross sales is sessions times conversion rate times order value."],
    ["New vs returning", "The change is split by customer type. Returning drops point to email and owned channels. New drops point to paid and cold traffic."],
    ["Seasonal or structural", "Each number is checked against the same weeks last year, so a normal seasonal swing is not treated as a problem."],
    ["Walk the tree", "Each number opens into the parts it is made of. The page follows the part that moved most, down to one lever. A part under 15% of the change is never followed."],
    ["Three hypotheses", "At that lever it names up to three likely causes."],
    ["Try to kill them", "Each cause is checked against your data. It holds, it is killed, or it can't be checked yet, with what is missing."],
    ["Fix and time to fix", "The fix comes with how long it takes to show in sales, so you don't give up on it too early."],
    ["One change at a time", "Track one fix with a check date. Change nothing else until then, so you learn what worked."],
  ];
  function footer(d) {
    const cautions = (d.cautions || []).map(noDash).filter(Boolean);
    const past = (d.past_fixes || []).filter(Boolean).slice().reverse();
    const body = (el) => el.append(h("div", { class: "bn-drawer" },
      h("ol", { class: "bn-steps" }, STEPS.map(([t, x]) => h("li", null, h("b", null, t), h("span", null, x)))),
      cautions.length ? h("h3", null, "Read with care") : null,
      cautions.length ? h("ul", { class: "bn-list" }, cautions.map((c) => h("li", null, c))) : null,
      past.length ? h("h3", null, "Past fixes") : null,
      past.length ? h("ul", { class: "bn-list" }, past.map((f) => h("li", null,
        h("b", null, noDash(f.title || f.fix || "A fix")),
        [f.label ? ` on ${noDash(f.label)}` : "", f.started ? ` · started ${day(f.started)}` : "",
          f.stopped ? ` · stopped ${day(f.stopped)}` : f.check_on ? ` · check on ${day(f.check_on)}` : ""].join("")))) : null));
    return h("div", { class: "bn-foot" }, K.details({ title: "How it works", sub: "Bottleneck analysis in eight steps", body }, "How it works"));
  }

  /* ------------------------------------------------------------------ the page */
  function draw() {
    const d = S.data;
    if (!d || !ROOT) return;
    TREE = null;
    if (d.ready === false) {
      WRAP = null;
      K.emptyState(ROOT, { art: "plug", title: "Not enough data yet", hint: noDash(d.reason) || "Connect the store so orders come in." });
      return;
    }
    WRAP = d.empty ? h("div", { class: ["bn", S.busy && "is-busy"] }, fixLine(d), controls(d), emptyBlock(d), footer(d))
      : h("div", { class: ["bn", S.busy && "is-busy"] },
        fixLine(d), controls(d), answer(d), treeCard(d), bottleneckCard(d), splitBlock(d), footer(d));
    ROOT.replaceChildren(WRAP);
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    let d;
    try { d = await CTX.api(url(), { fresh: true }); } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load the bottleneck analysis", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    accept(d);
    S.busy = false;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "bottleneck", label: "Bottleneck analysis", icon: ICON, render, about: ABOUT.body,
    keywords: "bottleneck analysis revenue down why diagnose tree net sales sessions conversion rate order value aov new returning seasonal structural hypotheses fix root cause",
  });
})();
