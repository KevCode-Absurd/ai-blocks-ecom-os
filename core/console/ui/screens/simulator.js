/* Simulator screen: what the agent's rules would have earned (money first), what-if knobs with a live ₹ delta,
   one level down (placements, ad sets, ads, weekdays), and a replay of any period with every decision in a drawer.
   API: GET /api/sim/info, GET /api/sim/now[?fresh=1], POST /api/sim/run, POST /api/sim/whatif; the regression bench
   (view "What drives it"): GET /api/bench, POST /api/bench/run, /api/bench/track, /api/bench/rule. sim/run with
   write:false and whatif only compute; a replay and bench runs save under outputs/; bench track and rule write to the
   brand's knowledge/ and the decision ledger (on the owner's click). Nothing here talks to Meta. */
(() => {
  "use strict";
  const ID = "simulator";
  const K = window.K;
  const CAMPAIGN_RULES = ["below_bar", "below_breakeven", "below_baseline", "no_purchase"];
  const RULE_COLOR = { below_bar: "var(--c1)", below_breakeven: "var(--c2)", below_baseline: "var(--c3)", no_purchase: "var(--c4)", early_read: "var(--c5)", agent_policy: "var(--c6)" };

  /* ---------------------------------------------------------------- small helpers */
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  /** counts with the brand's grouping (1,23,456 for INR, 123,456 otherwise) */
  const NF = { format: (n) => new Intl.NumberFormat(UI.fmt.intl() ? "en-US" : "en-IN", { maximumFractionDigits: 0 }).format(n) };
  /** money in the brand's currency and number style (UI.fmt in lib.js): ₹1.2L for an INR brand, $120K for USD */
  function inr(v, { sign = false, compact = true } = {}) {
    if (v == null || Number.isNaN(+v)) return "–";
    return compact ? UI.fmt.inr(v, { sign }) : UI.fmt.inrFull(v, { sign });
  }
  /** fixed words written with ₹ or "rupee", in the brand's currency */
  const C = (s) => UI.fmt.cur(s);
  const full = (v) => inr(v, { compact: false, sign: true });
  const roas = (x) => (x == null ? "–" : (+x).toFixed(1) + "×");
  const money = (v) => `<span class="num ${v >= 0 ? "simulator-pos" : "simulator-neg"}" title="${esc(full(v))}">${esc(inr(v, { sign: true }))}</span>`;
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const pd = (s) => { const [y, m, d] = String(s).slice(0, 10).split("-").map(Number); return { y, m, d }; };
  const day = (s, year = false) => { if (!s) return "–"; const x = pd(s); return `${x.d} ${MON[x.m - 1]}${year ? " " + x.y : ""}`; };
  const msOf = (s) => { const x = pd(s); return Date.UTC(x.y, x.m - 1, x.d); };
  const isoOf = (ms) => new Date(ms).toISOString().slice(0, 10);
  function span(a, b) {
    if (!a || !b) return "–";
    const x = pd(a), y = pd(b);
    if (x.y !== y.y) return `${day(a, true)}–${day(b, true)}`;
    if (x.m === y.m) return `${x.d}–${y.d} ${MON[y.m - 1]} ${y.y}`;
    return `${day(a)}–${day(b)} ${y.y}`;
  }
  const monthsBack = (last, m) => { const x = pd(last); return isoOf(Date.UTC(x.y, x.m - 1 - m, 1)); };
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private window */ } },
  };
  /** (i) button: hover or focus shows the text (through the shell's tip). Markup, so it can sit inside template strings;
      UI.info returns a live node whose listeners would be lost in innerHTML. */
  function info(text) {
    return `<button type="button" class="info" aria-label="${esc(text)}" data-simtip="${esc(esc(text))}">i</button>`;
  }

  const ICON = {
    up: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1.5 11 10.5H1z" fill="currentColor"/></svg>',
    x: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    bang: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1.8v5.4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="6" cy="10" r="1.3" fill="currentColor"/></svg>',
    check: '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6.5l2.6 2.6L10 3.5" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    open: '<svg class="simulator-chev" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5 10.5 8 6 12.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    close: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>',
    plus: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3v10M3 8h10"/></svg>',
  };
  const VERDICT = {
    recommend: { cls: "pos", word: "Recommend", icon: ICON.up },
    avoid: { cls: "neg", word: "Avoid", icon: ICON.x },
    "not yet": { cls: "warn", word: "Not yet", icon: ICON.bang },
  };
  const pill = (v) => { const x = VERDICT[v] || VERDICT["not yet"]; return `<span class="pill ${x.cls}">${x.icon}${x.word}</span>`; };
  const SHORT = {
    below_bar: "Under the pause bar", below_breakeven: "Under break-even", below_baseline: "Under account ROAS",
    no_purchase: "Spend, no purchase", early_read: "Early read on launches", agent_policy: "All rules together",
    placements: "Weak placements", adsets: "Weak ad sets", ads: "Weak ads", weekdays: "Weak weekdays", goals: "Value or purchases",
  };
  const KNOB = {
    window_days: { q: "Days to judge on", v: (x) => `${x} days`, end: (x) => `${x}d`, hint: (x) => `ROAS over the last ${x} days decides.`, chip: (x) => `${x}-day window` },
    share_of_account: { q: "Bar vs account ROAS", v: (x) => `${x}×`, end: (x) => `${x}×`, hint: (x) => `Pause under ${x}× the account's 7-day ROAS.`, chip: (x) => `${x}× account ROAS` },
    share_of_baseline: { q: "Bar vs account ROAS", v: (x) => `${x}×`, end: (x) => `${x}×`, hint: (x) => `Pause under ${x}× the account's 7-day ROAS.`, chip: (x) => `${x}× account ROAS` },
    share_of_breakeven: { q: "Bar vs break-even", v: (x) => `${x}×`, end: (x) => `${x}×`, hint: (x) => `Pause under ${x}× break-even ROAS.`, chip: (x) => `${x}× break-even` },
    launch_days: { q: "Grace for new launches", v: (x) => `${x} days`, end: (x) => `${x}d`, hint: (x) => `Nothing is paused before day ${x}.`, chip: (x) => `from day ${x}` },
    cpa_multiple: { q: "Spend with no sale", v: (x) => `${x}× CPA`, end: (x) => `${x}×`, hint: (x) => `Pause after ${x}× target CPA with no purchase.`, chip: (x) => `${x}× target CPA` },
  };
  const knobChip = (k, v) => (KNOB[k] ? KNOB[k].chip(v) : `${k.replaceAll("_", " ")} ${v}`);
  const LINE_NAMES = { fixed_defaults: "Pack defaults", learned: "Learned, no hindsight", hindsight_best: "Hindsight ceiling",
    vs_breakeven: "Early read vs break-even", vs_account: "Early read vs account" };

  /* ---------------------------------------------------------------- module state (kept across visits) */
  const S = {
    ptab: store.get("aib-sim-ptab") || "vector", legacyReady: false,
    view: store.get("aib-sim-view") || "spend", info: null, now: null, cv: null,
    sp: { id: null, spend: null, mode: store.get("aib-sim-spmode") === "roas" ? "roas" : "profit" }, nowBusy: null, policy: null, run: null, runBusy: false,
    wi: { rule: null, months: 12, knobs: {}, cache: new Map(), sweepTok: 0 },
    rp: { view: "m6", from: null, to: null, money: "move", eff: 0.8, scen: null, table: false },
    bn: { info: null, res: null, busy: false, outcome: "roas", level: "campaign_week", drivers: [], months: 24, preset: null, loaded: false },
  };
  let api = null, root = null, cards = [];
  /** find inside the screen, or inside a card the person hid (K.layout keeps hidden cards out of the page; they are still filled) */
  const q = (sel) => (root && root.querySelector(sel)) || cards.map((c) => c.querySelector(sel)).find(Boolean) || null;
  const qa = (sel) => { const out = new Set(root ? root.querySelectorAll(sel) : []); cards.forEach((c) => c.querySelectorAll(sel).forEach((x) => out.add(x))); return [...out]; };

  function ensureCss() {
    if (document.querySelector(`link[data-screen-css="${ID}"]`) || document.querySelector(`link[href$="screens/${ID}.css"]`)) return;
    const l = document.createElement("link");
    l.rel = "stylesheet"; l.href = `/screens/${ID}.css`; l.dataset.screenCss = ID;
    document.head.append(l);
  }

  /* tooltip: elements with data-simtip (escaped markup we wrote). Uses the shell's tip when it is there. */
  let ownTip = null;
  const tipShow = (html, x, y) => {
    if (window.UI && UI.tip && UI.tip.show) { const d = document.createElement("div"); d.className = "t-p"; d.innerHTML = html; UI.tip.show(d, x, y); return; }
    if (!ownTip) { ownTip = document.createElement("div"); ownTip.className = "simulator-tip"; ownTip.setAttribute("role", "tooltip"); document.body.append(ownTip); }
    ownTip.innerHTML = html; ownTip.hidden = false;
    const r = ownTip.getBoundingClientRect();
    ownTip.style.left = Math.max(8, Math.min(innerWidth - r.width - 8, x - r.width / 2)) + "px";
    ownTip.style.top = (y - r.height - 14 < 8 ? y + 18 : y - r.height - 14) + "px";
  };
  const tipHide = () => { if (window.UI && UI.tip && UI.tip.hide) UI.tip.hide(); if (ownTip) ownTip.hidden = true; };
  function bindTips(scope) {
    scope.addEventListener("pointermove", (e) => { const t = e.target.closest("[data-simtip]"); if (t && scope.contains(t)) tipShow(t.dataset.simtip, e.clientX, e.clientY); else tipHide(); });
    scope.addEventListener("pointerleave", tipHide);
    scope.addEventListener("focusin", (e) => { const t = e.target.closest("[data-simtip]"); if (t) { const r = t.getBoundingClientRect(); tipShow(t.dataset.simtip, r.left + r.width / 2, r.top); } });
    scope.addEventListener("focusout", tipHide);
  }

  /* progress line for slow calls: returns stop() -> seconds */
  function progress(el, label, expectS) {
    const t0 = performance.now();
    el.innerHTML = `<div class="simulator-prog" role="status"><span>${esc(label)}</span><span class="simulator-bar"><i></i></span><span class="num">0 s</span></div>`;
    const bar = el.querySelector("i"), sec = el.querySelector(".num");
    const tick = () => {
      const s = (performance.now() - t0) / 1000;
      bar.style.setProperty("--p", (92 * (1 - Math.exp(-s / (expectS / 2.2)))).toFixed(1) + "%");
      sec.textContent = Math.round(s) + " s";
    };
    tick();
    const iv = setInterval(() => { if (!el.isConnected) { clearInterval(iv); return; } tick(); }, 500);
    return () => { clearInterval(iv); return (performance.now() - t0) / 1000; };
  }

  /* right-side drawer: label/value pairs, chips, a chart, a table */
  let drawerClose = null;
  function drawer(title, sub, html, after) {
    if (drawerClose) drawerClose();
    const before = document.activeElement;
    const scrim = document.createElement("div");
    scrim.className = "simulator-scrim";
    const d = document.createElement("aside");
    d.className = "simulator-drawer";
    d.setAttribute("role", "dialog"); d.setAttribute("aria-modal", "true"); d.setAttribute("aria-label", title);
    d.innerHTML = `<header class="simulator-dh"><div><h2>${esc(title)}</h2>${sub ? `<p>${sub}</p>` : ""}</div>
      <button type="button" class="icon-btn simulator-x" aria-label="Close">${ICON.close}</button></header><div class="simulator-db">${html}</div>`;
    document.body.append(scrim, d);
    bindTips(d);
    const key = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
      if (e.key === "Tab") {
        const f = [...d.querySelectorAll("button, [href], input, summary, [tabindex]:not([tabindex='-1'])")].filter((x) => !x.disabled && x.offsetParent);
        if (!f.length) return;
        if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
        else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
      }
    };
    function close() {
      if (!d.isConnected) return;
      document.removeEventListener("keydown", key, true);
      tipHide();
      d.classList.add("out"); scrim.classList.add("out");
      setTimeout(() => { d.remove(); scrim.remove(); }, reduced() ? 0 : 200);
      drawerClose = null;
      if (before && before.isConnected && before.focus) before.focus();
    }
    scrim.onclick = close;
    d.querySelector(".simulator-x").onclick = close;
    document.addEventListener("keydown", key, true);
    d.querySelector(".simulator-x").focus();
    drawerClose = close;
    if (after) after(d, close);
    return close;
  }

  const PRIMARY_TABS = [
    { value: "vector", label: "Vector Map" },
    { value: "live", label: "Live Campaigns" },
    { value: "upload", label: "Upload & Test" },
    { value: "proposed", label: "Proposed Campaigns" },
    { value: "lab", label: "Growth Lab" },
    { value: "legacy", label: "Rules & Replay" },
  ];

  /* ================================================================ render */
  async function render(el, ctx) {
    ensureCss();
    if (window.SIM2 && SIM2.ensureCss) SIM2.ensureCss();
    api = (p, o) => ((ctx && ctx.api) || window.UI.api)(p, o);
    if (!PRIMARY_TABS.some((t) => t.value === S.ptab)) S.ptab = "vector";
    if (!VIEWS.some((v) => v.value === S.view)) S.view = "spend";

    el.innerHTML = `<div class="sim2-shell">
      <div class="simulator-head"><div id="sim-ptabs"></div></div>
      <div id="sim-global-dates"></div>
      <div id="sim2-stage"></div>
      <div id="sim-legacy-wrap" hidden></div>
    </div>`;

    const stage = el.querySelector("#sim2-stage");
    const legacyWrap = el.querySelector("#sim-legacy-wrap");
    const ptabsEl = el.querySelector("#sim-ptabs");
    const globalDatesEl = el.querySelector("#sim-global-dates");
    S.legacyReady = false;

    const mountPrimary = (tab, preselect) => {
      S.ptab = tab;
      store.set("aib-sim-ptab", tab);
      UI.charts.segmented(ptabsEl, PRIMARY_TABS, S.ptab, (v) => mountPrimary(v), { label: "Simulator mode" });
      if (tab === "legacy") {
        globalDatesEl.hidden = true;
        stage.hidden = true;
        legacyWrap.hidden = false;
        if (!S.legacyReady) mountLegacy(legacyWrap, ctx);
        return;
      }
      globalDatesEl.hidden = false;
      legacyWrap.hidden = true;
      stage.hidden = false;
      if (!window.SIM2) {
        stage.innerHTML = '<div class="sim2-card"><p class="sim2-neg">Simulator v2 module failed to load.</p></div>';
        return;
      }
      if (SIM2.mountGlobalDateBar) {
        SIM2.mountGlobalDateBar(globalDatesEl, () => mountPrimary(S.ptab));
      }
      const nav = {
        switchTab: (nextTab, opts) => mountPrimary(nextTab, opts),
        refreshGlobalBar: () => SIM2.mountGlobalDateBar && SIM2.mountGlobalDateBar(globalDatesEl, () => mountPrimary(S.ptab)),
      };
      if (tab === "vector") {
        SIM2.renderVectorTab(stage, api, (eid, lvl) => mountPrimary("live", { entity_id: eid, level: lvl }), nav);
      } else if (tab === "live") {
        SIM2.renderLiveTab(stage, api, preselect, nav);
      } else if (tab === "upload") {
        SIM2.renderUploadTab(stage, api, preselect, nav);
      } else if (tab === "proposed") {
        SIM2.renderProposedTab(stage, api, preselect, nav);
      } else if (tab === "lab" && SIM2.renderGrowthLabTab) {
        SIM2.renderGrowthLabTab(stage, api, nav);
      }
    };

    mountPrimary(S.ptab);
  }

  async function mountLegacy(el, ctx) {
    S.legacyReady = true;
    K.skeleton(el, "dashboard");
    try {
      S.info = S.info || await api("/api/sim/info");
    } catch (e) {
      S.legacyReady = false;
      el.replaceChildren();
      const box = document.createElement("div");
      el.append(box);
      K.emptyState(box, { art: "plug", title: "The simulator could not start", action: { label: "Try again", onClick: () => mountLegacy(el, ctx) } });
      box.querySelector(".k-empty h3").title = e.message;
      return;
    }
    const I = S.info;
    el.innerHTML = `<div class="simulator-root" data-v="${esc(S.view)}">
      <div id="sim-hdr"></div>
      <div class="simulator-head"><div id="sim-view"></div><span class="simulator-meta">Data to ${esc(day(I.last_day, true))}</span></div>
    </div>`;
    root = el.firstElementChild;
    bindTips(root);
    const mk = (view, id, title, help, inner, o = {}) => {
      const c = K.card({ id, title, help, span: o.span || 12, hero: o.hero, cls: ["simulator-kc", o.bare && "simulator-bare"].filter(Boolean).join(" "), body: (b) => { b.innerHTML = inner; } });
      c.dataset.view = view;
      return c;
    };
    cards = [
      mk("spend", "sp", "Spend response curve", "One campaign's response curve: profit after ads a day (or ROAS) at each daily spend, fitted on its own past with sale days left out. The shaded band is the likely range from how far curves miss on this account. Drag on the chart or the budget lever to test a spend; the ring is today, the dot is the plan, hatched spend has never been tried.",
        `<div id="sim-spend"><div class="sk" style="height:420px"></div></div>`, { hero: true }),
      mk("spend", "spc", "Profit after ads a month, at today's spend", "Each live campaign at its current daily spend for 30 days, from its response curve. Click a bar to open its curve.",
        `<div id="sim-spc"></div>`),
      mk("advice", "band", "Rules together", "The campaign rules the agent recommends, replayed together over the last 12 months (each campaign counted once), how every rule scored, and what they would pause today.",
        `<div class="simulator-band" id="sim-band"><div class="sk" style="height:140px"></div><div class="sk" style="height:140px"></div></div>`),
      mk("advice", "ledger", "What each rule would have added", "Each rule replayed day by day over the last 12 months, knobs picked month by month by the learner (no hindsight). Bar: extra gross profit against what really happened. Tick: the pack's default knobs. Rules overlap, so gains do not add up. Click a row for the why.",
        `<div class="simulator-ledger" id="sim-ledger"><div class="sk" style="height:260px"></div></div>`, { hero: true }),
      mk("advice", "wi", "Try other knobs", "Drag a knob: the rule is replayed with those knobs over the period when you let go. Dots are every setting the pack allows; the agent never changes a knob until you adopt it.",
        `<div id="sim-wi"></div>`),
      mk("replay", "rp", "Replay a period", "The agent replays your account one day at a time, deciding with only what was known that day, then counts what really happened. Ctrl+Enter runs it.",
        `<div class="simulator-rp"><nav class="simulator-views" id="sim-views" aria-label="Saved views"></nav><div id="sim-ctl"></div></div>`),
      mk("replay", "results", "Replay results", null, `<div id="sim-results" class="simulator-root"></div>`, { bare: true }),
      mk("drivers", "bn", "Drivers", null, `<div class="simulator-root" id="bn"></div>`, { bare: true }),
    ];
    K.layout(root, "simulator", cards);
    UI.charts.segmented(q("#sim-view"), VIEWS, S.view, (v) => setView(v), { label: "View" });
    drawHeader();
    setupReplay();
    if (S.run) renderResults(S.run);
    if (S.now) renderAdvice(S.now); else loadAdvice(false);
    if (S.view === "drivers") loadBench();
    if (S.view === "spend" || S.cv) loadSpend();
  }

  /* ================================================================ the metric header (always first) */
  function flagList(r) {
    const flags = [];
    Object.entries(r.rules || {}).forEach(([id, x]) => x.verdict === "recommend" && x.fires_today.forEach((f) => flags.push({ name: f.campaign, why: f.why, rule: SHORT[id] })));
    Object.entries(r.levels || {}).forEach(([id, x]) => x.verdict === "recommend" && x.fires_today.forEach((f) => flags.push({ name: f.name, why: f.why, rule: SHORT[id] })));
    return flags;
  }
  let hdrRaf = 0, hdrT = 0;
  function drawHeader() {
    if (hdrRaf) cancelAnimationFrame(hdrRaf);
    clearTimeout(hdrT);
    hdrRaf = 0;
    const slot = root && root.querySelector("#sim-hdr");
    if (!slot || !S.info) return;
    const I = S.info, r = S.now, p = S.policy;
    const all = r ? allVerdicts(r) : [];
    const rec = all.filter((x) => x.verdict === "recommend").length, avoid = all.filter((x) => x.verdict === "avoid").length;
    const flags = r ? flagList(r).length : null;
    let plan = null;
    if (S.cv && S.sp.id != null && S.sp.spend != null) {
      const c = (S.cv.campaigns || []).find((x) => x.campaign_id === S.sp.id), be = +S.cv.breakeven_roas;
      if (c) plan = { d: (gpAt(c, S.sp.spend, be) - gpAt(c, c.spend_now, be)) * 30, name: parseName(c.campaign).name, moved: Math.abs(S.sp.spend - c.spend_now) >= 100 };
    }
    slot.replaceChildren(K.takeaway({
      verdict: !r ? "neutral" : p && p.gain > 0 ? "good" : p ? "attention" : "neutral",
      status: !r ? "Replaying" : !p ? "Scoring rules" : p.gain > 0 ? `${p.rules.length} rule${p.rules.length === 1 ? "" : "s"} earn` : "No rule earns yet",
      numbers: [
        { id: "sim-pol", label: "Rules, 12 months", value: p ? inr(p.gain, { sign: true }) : "—", sub: p ? `${p.pauses} pauses` : null,
          help: "Extra gross profit if the campaign rules the agent recommends had run together over the last 12 months, each campaign counted once" + (r ? `, replayed from ${day(r.record_from, true)}. Paused money ${r.money_mode === "move" ? "moved to the rest of the account" : "not spent"}.` : ".") },
        { id: "sim-rec", label: "Recommended", value: r ? `${rec}/${all.length}` : "—", sub: r ? `${avoid} to avoid` : null,
          help: "Rules and one-level-down checks the replay says earn money (recommend), against all of them. Avoid: they would have cost money." },
        { id: "sim-flag", label: "Flagged today", value: r ? String(flags) : "—", sub: r ? "to pause" : null,
          help: "Live campaigns, ad sets and ads the recommended rules would pause today. Nothing is paused without you." },
        { id: "sim-plan", label: "Spend plan", value: plan ? (plan.moved ? inr(plan.d, { sign: true }) : C("₹0")) : "—", sub: plan ? "a month vs today" : null,
          help: plan ? `Profit after ads change for ${plan.name} at the spend set on the curve, for 30 days.` : "Set a spend on the response curve to see the change." },
        { id: "sim-be", label: K.term("be"), value: roas(I.breakeven_roas), sub: `data to ${day(I.last_day)}`,
          help: `Break-even ROAS ${(+I.breakeven_roas).toFixed(2)}×: below it, gross profit does not cover the ad spend.` },
      ],
      action: { label: "Split the whole budget", href: "#budget" },
    }));
  }
  /* the spend plan moves on every drag frame: redraw the header at most once a frame (a timer backs up a paused frame) */
  const headerSoon = () => { if (hdrRaf) return; hdrRaf = requestAnimationFrame(drawHeader); hdrT = setTimeout(drawHeader, 150); };

  const VIEWS = [{ value: "spend", label: "Spend what-if" }, { value: "advice", label: "Rules" }, { value: "replay", label: "Replay" }, { value: "drivers", label: "Drivers" }];
  function setView(v) {
    S.view = v;
    store.set("aib-sim-view", v);
    if (root) root.dataset.v = v;
    if (v === "drivers") loadBench();
    if (v === "spend") loadSpend();
  }

  /* ================================================================ spend what-if: one campaign's response curve */
  /* GET /api/curves (read only). Profit after ads a day at spend s = s × ROAS(s) ÷ break-even − s. */
  function roasAt(c, s) {
    const p = c.curve || [];
    if (!p.length) return null;
    if (s <= p[0].spend) return p[0].roas;
    for (let i = 1; i < p.length; i++) {
      if (s <= p[i].spend) {
        const a = p[i - 1], b = p[i];
        if (!(a.roas > 0 && b.roas > 0)) return a.roas + (b.roas - a.roas) * (s - a.spend) / (b.spend - a.spend);
        const t = Math.log(s / a.spend) / Math.log(b.spend / a.spend);
        return Math.exp(Math.log(a.roas) + t * (Math.log(b.roas) - Math.log(a.roas)));
      }
    }
    return p[p.length - 1].roas;
  }
  function mrAt(c, s) {
    const p = c.curve || [];
    if (!p.length) return null;
    let best = p[0];
    for (const q of p) if (Math.abs(q.spend - s) < Math.abs(best.spend - s)) best = q;
    return best.marginal_roas;
  }
  const gpAt = (c, s, be) => (s <= 0 ? 0 : s * (roasAt(c, s) || 0) / be - s);
  /** "XX - TOF - Name - 16/10" -> {name, stage}. Generic: strips a stage tag and a trailing date only. */
  function parseName(fullName) {
    const parts = String(fullName || "").split(/\s+[-–—]\s+/);
    let stage = null;
    if (parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) { stage = parts[1].toUpperCase(); parts.splice(0, 2); }
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) parts.pop();
    return { name: parts.join(" - ") || fullName, stage };
  }
  const tickInr = (v) => (Math.abs(v) >= 1e5 ? inr(v) : UI.fmt.inrFull(Math.sign(v) * Math.round(Math.abs(v) / 100) * 100));
  function spTrust(cv) {
    const r = cv.curve_reliability || {};
    const err = r.median_30d_total_error, naive = r.naive_median_30d_total_error;
    return { low: err == null || naive == null || err >= naive || (r.direction_hit_share != null && r.direction_hit_share < 0.6), err: err ?? r.median_mape ?? 0.5 };
  }

  async function loadSpend() {
    const box = root && q("#sim-spend");
    if (!box) return;
    if (!S.cv) {
      try { S.cv = await api("/api/curves"); } catch (e) {
        box.innerHTML = `<div class="simulator-card"><h2 class="simulator-h2">Spend curves could not load</h2><p class="simulator-err">${esc(e.message)}</p></div>`;
        return;
      }
    }
    if (root && root.isConnected) drawSpend();
  }

  function spendCamps() {
    return S.cv.campaigns.filter((c) => c.live && (c.curve || []).some((p) => p.roas > 0)).sort((a, b) => (b.spend_now || 0) - (a.spend_now || 0));
  }

  function drawSpend() {
    const box = q("#sim-spend"), cv = S.cv, be = +cv.breakeven_roas, T = spTrust(cv);
    const camps = spendCamps();
    if (!camps.length) {
      K.emptyState(box, { art: "chart", title: "No live campaign has a curve yet", action: { label: "Open the rules", onClick: () => { setView("advice"); const sg = q("#sim-view"); if (sg) UI.charts.segmented(sg, VIEWS, "advice", (v) => setView(v), { label: "View" }); } } });
      const sc = q("#sim-spc"); if (sc) K.emptyState(sc, { art: "chart", title: "No curves yet" });
      return;
    }
    if (UI.campaignColor && UI.campaignColor.seed) UI.campaignColor.seed(camps.map((c) => c.campaign_id));
    const P = S.sp;
    let c = camps.find((x) => x.campaign_id === P.id) || camps[0];
    const pick = (cc) => {
      c = cc; P.id = cc.campaign_id;
      const sug = cc.target_spend != null && Math.abs(cc.target_spend - cc.spend_now) >= 100 ? cc.target_spend : cc.spend_now;
      P.spend = Math.round(sug / 100) * 100;
    };
    if (P.id !== c.campaign_id || P.spend == null) pick(c);
    box.innerHTML = `
      <section class="simulator-card simulator-sp" aria-label="Spend what-if">
        <div class="simulator-sp-top">
          <div class="simulator-camps" role="radiogroup" aria-label="Campaign" id="sp-camps">
            ${camps.map((x) => {
              const n = parseName(x.campaign), g = gpAt(x, x.spend_now, be);
              return `<button type="button" role="radio" class="simulator-camp" data-id="${esc(x.campaign_id)}" aria-checked="${x.campaign_id === c.campaign_id}" title="${esc(x.campaign)}">
                <span class="simulator-campn"><i style="background:${UI.campaignColor ? UI.campaignColor(x.campaign_id) : "var(--c1)"}"></i>${esc(n.name)}</span>
                <span class="simulator-campv num"><b>${esc(inr(x.spend_now))}</b>/day <em class="${g >= 0 ? "simulator-pos" : "simulator-neg"}">${esc(inr(g * 30, { sign: true }))}/mo</em></span>
              </button>`;
            }).join("")}
          </div>
          <div id="sp-mode"></div>
        </div>
        <div class="simulator-sp-body">
          <div class="simulator-sp-chart">
            <div class="simulator-sp-plot" id="sp-plot" role="img"></div>
            <div class="simulator-keys simulator-sp-keys" aria-hidden="true">
              <span><i class="k-ln"></i><b id="sp-k-line">Profit after ads a day</b></span><span><i class="k-band"></i>Likely range</span><span><i class="k-today"></i>Today</span><span><i class="k-plan"></i>Plan</span><span><i class="k-hatch"></i>Not tried yet</span>
            </div>
          </div>
          <div class="simulator-sp-side">
            <span class="simulator-lab">Profit after ads, a month ${info(`Change against today if the campaign runs at the plan's spend for 30 days. Profit after ads = revenue ÷ break-even ROAS ${roas(be)} − spend, from the campaign's response curve (fitted ${day(cv.from, true)}–${day(cv.to, true)}, sale days left out).`)}</span>
            <div class="simulator-sp-big num" id="sp-big"></div>
            <span class="simulator-sp-st" id="sp-take"></span>
            <div class="simulator-chips" id="sp-chips"></div>
            <div id="sp-lever"></div>
            <div class="simulator-sp-q" role="group" aria-label="Quick spends" id="sp-q"></div>
            <dl class="simulator-sp-tot" id="sp-tot"></dl>
          </div>
        </div>
      </section>`;
    const camp = () => c;
    const xMaxOf = (x) => Math.max(...(x.curve || []).map((p) => p.spend), x.spend_now || 0) ;
    let lever = null;
    const plot = box.querySelector("#sp-plot");
    const setSpend = (v, from) => {
      const mx = xMaxOf(camp());
      P.spend = Math.max(0, Math.min(mx, Math.round(v / 100) * 100));
      if (from !== "lever" && lever) lever.set(P.spend);
      update();
    };
    function buildLever() {
      const x = camp(), mx = Math.floor(xMaxOf(x) / 100) * 100;
      lever = UI.charts.slider(box.querySelector("#sp-lever"), { min: 0, max: mx, step: 100, value: Math.min(P.spend, mx), label: "Daily budget",
        left: C("₹0"), right: tickInr(mx), fmt: (v) => inr(v) + "/day", onInput: (v) => setSpend(v, "lever") });
      lever.el.classList.add("simulator-sp-lever");
      const q = box.querySelector("#sp-q");
      const opts = [
        { k: "Pause", v: 0 },
        { k: "−20%", v: x.spend_now * 0.8 },
        { k: "Today", v: x.spend_now },
        { k: "+20%", v: x.spend_now * 1.2 },
        ...(x.target_spend != null && Math.abs(x.target_spend - x.spend_now) >= 100 ? [{ k: "Suggested", v: x.target_spend, tip: x.why || "" }] : []),
      ];
      q.innerHTML = opts.map((o, i) => `<button type="button" class="simulator-qb" data-i="${i}" ${o.tip ? `data-simtip="${esc(esc(o.tip))}"` : ""}>${esc(o.k)}</button>`).join("");
      q.querySelectorAll("button").forEach((b) => (b.onclick = () => setSpend(opts[+b.dataset.i].v)));
    }
    UI.charts.segmented(box.querySelector("#sp-mode"), [{ value: "profit", label: "Profit" }, { value: "roas", label: "ROAS" }], P.mode,
      (v) => { P.mode = v; store.set("aib-sim-spmode", v); chart(); }, { small: true, label: "Chart" });
    box.querySelectorAll("#sp-camps .simulator-camp").forEach((b) => (b.onclick = () => {
      box.querySelectorAll("#sp-camps .simulator-camp").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
      pick(camps.find((x) => x.campaign_id === b.dataset.id));
      buildLever(); update();
    }));
    box.querySelector("#sp-camps").addEventListener("keydown", (e) => {
      if (!["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp"].includes(e.key)) return;
      const bs = [...box.querySelectorAll("#sp-camps .simulator-camp")], i = bs.indexOf(document.activeElement);
      if (i < 0) return;
      e.preventDefault();
      const n = bs[(i + (e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : bs.length - 1)) % bs.length];
      n.focus(); n.click();
    });

    /* the chart: hand-drawn SVG, redrawn on resize and theme */
    const NSV = "http://www.w3.org/2000/svg";
    let geo = null;
    function chart() {
      const x = camp(), W = Math.max(280, plot.clientWidth || 600), H = W < 520 ? 250 : 340;
      const L = 68, R = 16, Tp = 18, B = 30;
      const xMax = xMaxOf(x) * 1.02;
      const N = 140, pts = [], c0 = ((x.curve || [])[0] || {}).spend || 0;
      for (let i = 0; i <= N; i++) { const s = xMax * i / N; pts.push({ s, y: P.mode === "roas" ? (s < c0 ? null : roasAt(x, s)) : gpAt(x, s, be) }); }
      const valid = pts.filter((p) => p.y != null);
      /* likely range: revenue off by the account's typical curve miss (T.err) either way */
      const er = Math.max(0.05, Math.min(0.6, +T.err || 0.3));
      const bandAt = (s) => { if (s < c0 || s <= 0) return null; const r0 = roasAt(x, s); if (r0 == null) return null;
        return P.mode === "roas" ? [r0 * (1 - er), r0 * (1 + er)] : [s * r0 * (1 - er) / be - s, s * r0 * (1 + er) / be - s]; };
      const bnd = pts.map((p) => ({ s: p.s, b: bandAt(p.s) })).filter((p) => p.b);
      let lo, hi;
      if (P.mode === "roas") { lo = 0; hi = Math.max(be * 1.15, ...valid.map((p) => p.y), ...bnd.map((p) => p.b[1])); }
      else { lo = Math.min(0, ...valid.map((p) => p.y), ...bnd.map((p) => p.b[0])); hi = Math.max(0, ...valid.map((p) => p.y), ...bnd.map((p) => p.b[1])); const pad = (hi - lo) * 0.08 || 1; hi += pad; lo -= lo < 0 ? pad : 0; }
      const tk = UI.charts.ticks(lo, hi, 4); lo = Math.min(lo, tk[0]); hi = Math.max(hi, tk[tk.length - 1]);
      const X = (s) => L + (W - L - R) * s / xMax, Y = (v) => Tp + (H - Tp - B) * (1 - (v - lo) / (hi - lo || 1));
      geo = { X, Y, L, R, Tp, B, W, H, xMax };
      const path = valid.map((p, i) => `${i ? "L" : "M"}${X(p.s).toFixed(1)},${Y(p.y).toFixed(1)}`).join("");
      const bandPath = bnd.length > 1 ? bnd.map((p, i) => `${i ? "L" : "M"}${X(p.s).toFixed(1)},${Y(p.b[1]).toFixed(1)}`).join("") +
        bnd.slice().reverse().map((p) => `L${X(p.s).toFixed(1)},${Y(p.b[0]).toFixed(1)}`).join("") + "Z" : "";
      const y0 = Y(P.mode === "roas" ? be : 0);
      const [slo, shi] = x.spend_range_seen || [0, 0];
      const now = x.spend_now, yNow = P.mode === "roas" ? (x.roas_expected_now ?? roasAt(x, now)) : gpAt(x, now, be);
      const pl = P.spend, yPl = P.mode === "roas" ? (pl > 0 ? roasAt(x, pl) : null) : gpAt(x, pl, be);
      const gid = "spg" + Math.random().toString(36).slice(2, 7);
      const xt = UI.charts.ticks(0, xMax, W < 520 ? 3 : 5).filter((v) => v <= xMax);
      const yFmt = (v) => (P.mode === "roas" ? (+v).toFixed(1) + "×" : tickInr(v));
      const mrPath = P.mode === "roas" ? (x.curve || []).map((p, i) => `${i ? "L" : "M"}${X(p.spend).toFixed(1)},${Y(p.marginal_roas || 0).toFixed(1)}`).join("") : "";
      /* peak profit (only when it sits inside the curve, not at ₹0) */
      let peak = null;
      if (P.mode === "profit") { const m = valid.reduce((a, p) => (p.y > a.y ? p : a), valid[0]); if (m && m.s > xMax * 0.03 && m.s < xMax * 0.97) peak = m; }
      const dGp = gpAt(x, pl, be) - gpAt(x, now, be);
      const moved = Math.abs(pl - now) >= 100;
      plot.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">
        <defs>
          <pattern id="${gid}h" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" class="simulator-sp-hatch"/></pattern>
          <clipPath id="${gid}a"><rect x="0" y="0" width="${W}" height="${Math.max(0, y0).toFixed(1)}"/></clipPath>
          <clipPath id="${gid}b"><rect x="0" y="${y0.toFixed(1)}" width="${W}" height="${Math.max(0, H - y0).toFixed(1)}"/></clipPath>
        </defs>
        ${tk.map((v) => `<line class="gridline" x1="${L}" x2="${W - R}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}"/><text class="tick" x="${L - 8}" y="${(Y(v) + 3.5).toFixed(1)}" text-anchor="end">${esc(yFmt(v))}</text>`).join("")}
        ${xt.map((v) => `<text class="tick" x="${X(v).toFixed(1)}" y="${H - 10}" text-anchor="middle">${esc(v === 0 ? C("₹0") : tickInr(v))}</text>`).join("")}
        ${shi > 0 && X(shi) < W - R ? `<rect x="${X(shi).toFixed(1)}" y="${Tp}" width="${(W - R - X(shi)).toFixed(1)}" height="${H - Tp - B}" style="fill:url(#${gid}h)"/>` : ""}
        ${slo > 0 ? `<rect x="${L}" y="${Tp}" width="${Math.max(0, X(slo) - L).toFixed(1)}" height="${H - Tp - B}" style="fill:url(#${gid}h)"/>` : ""}
        ${P.mode === "roas" ? `<rect class="simulator-sp-loss" x="${L}" y="${y0.toFixed(1)}" width="${W - L - R}" height="${Math.max(0, H - B - y0).toFixed(1)}"/>` :
          `<path class="simulator-sp-ar pos" d="${path}L${X(valid[valid.length - 1].s).toFixed(1)},${y0.toFixed(1)}L${X(valid[0].s).toFixed(1)},${y0.toFixed(1)}Z" clip-path="url(#${gid}a)"/>
           <path class="simulator-sp-ar neg" d="${path}L${X(valid[valid.length - 1].s).toFixed(1)},${y0.toFixed(1)}L${X(valid[0].s).toFixed(1)},${y0.toFixed(1)}Z" clip-path="url(#${gid}b)"/>`}
        ${bandPath ? `<path class="simulator-sp-band" d="${bandPath}"/>` : ""}
        <line class="simulator-sp-zero" x1="${L}" x2="${W - R}" y1="${y0.toFixed(1)}" y2="${y0.toFixed(1)}"/>
        <text class="simulator-sp-zl" x="${W - R - 2}" y="${(y0 - 6).toFixed(1)}" text-anchor="end">${P.mode === "roas" ? "Break-even " + esc(roas(be)) : esc(C("Break-even ₹0"))}</text>
        ${mrPath ? `<path class="simulator-sp-mr" d="${mrPath}"/>` : ""}
        ${P.mode === "roas" ? `<path class="simulator-sp-ln ink" d="${path}"/>` : `<path class="simulator-sp-ln pos" d="${path}" clip-path="url(#${gid}a)"/><path class="simulator-sp-ln neg" d="${path}" clip-path="url(#${gid}b)"/>`}
        ${peak ? `<g class="simulator-sp-peak"><line x1="${X(peak.s).toFixed(1)}" x2="${X(peak.s).toFixed(1)}" y1="${(Y(peak.y) + 6).toFixed(1)}" y2="${y0.toFixed(1)}"/><text x="${X(peak.s).toFixed(1)}" y="${(Y(peak.y) - 9).toFixed(1)}" text-anchor="middle">Peak ${esc(tickInr(peak.s))}/day</text></g>` : ""}
        <line class="simulator-sp-guide" x1="${X(now).toFixed(1)}" x2="${X(now).toFixed(1)}" y1="${Tp}" y2="${H - B}"/>
        ${moved && yNow != null && yPl != null && P.mode === "profit" ? `<line class="simulator-sp-from" x1="${X(now).toFixed(1)}" x2="${X(pl).toFixed(1)}" y1="${Y(yNow).toFixed(1)}" y2="${Y(yNow).toFixed(1)}"/>
          <line class="simulator-sp-gap ${dGp >= 0 ? "pos" : "neg"}" x1="${X(pl).toFixed(1)}" x2="${X(pl).toFixed(1)}" y1="${Y(yNow).toFixed(1)}" y2="${Y(yPl).toFixed(1)}"/>` : ""}
        ${yNow != null ? `<circle class="simulator-sp-now" cx="${X(now).toFixed(1)}" cy="${Y(yNow).toFixed(1)}" r="6"/>
          <text class="simulator-sp-lab" x="${X(now).toFixed(1)}" y="${(Tp + 10).toFixed(1)}" text-anchor="${X(now) > W - 70 ? "end" : "middle"}">Today ${esc(tickInr(now))}</text>` : ""}
        ${yPl != null ? `<circle class="simulator-sp-plan" cx="${X(pl).toFixed(1)}" cy="${Y(yPl).toFixed(1)}" r="7"/>` : ""}
        ${yPl != null && moved ? `<text class="simulator-sp-lab plan" x="${X(pl).toFixed(1)}" y="${(Y(yPl) + (Y(yPl) > H - B - 24 ? -14 : 22)).toFixed(1)}" text-anchor="${X(pl) > W - 70 ? "end" : X(pl) < L + 40 ? "start" : "middle"}">Plan ${esc(tickInr(pl))}</text>` : ""}
        <line class="simulator-sp-hair" x1="0" x2="0" y1="${Tp}" y2="${H - B}" visibility="hidden"/>
        <circle class="simulator-sp-hdot" r="4" visibility="hidden"/>
      </svg>`;
      plot.setAttribute("aria-label", `${parseName(x.campaign).name}: ${P.mode === "roas" ? "ROAS" : "profit after ads a day"} by daily spend. Today ${inr(now)} a day; plan ${inr(pl)} a day, ${inr(dGp * 30, { sign: true })} a month.`);
      box.querySelector("#sp-k-line").textContent = P.mode === "roas" ? C("ROAS · dashed: next ₹ earns") : "Profit after ads a day";
    }

    /* hover crosshair + drag to set the plan */
    const svgPoint = (e) => {
      if (!geo) return null;
      const r = plot.getBoundingClientRect(), px = (e.clientX - r.left) * geo.W / r.width;
      return Math.max(0, Math.min(geo.xMax, (px - geo.L) / (geo.W - geo.L - geo.R) * geo.xMax));
    };
    const hoverAt = (e) => {
      const s = svgPoint(e); if (s == null) return;
      const x = camp(), svg = plot.querySelector("svg"); if (!svg) return;
      const ro = roasAt(x, s), g = gpAt(x, s, be), d = g - gpAt(x, x.spend_now, be);
      const hair = svg.querySelector(".simulator-sp-hair"), dot = svg.querySelector(".simulator-sp-hdot");
      const yv = P.mode === "roas" ? ro : g;
      hair.setAttribute("x1", geo.X(s)); hair.setAttribute("x2", geo.X(s)); hair.setAttribute("visibility", "visible");
      if (yv != null && s > 0) { dot.setAttribute("cx", geo.X(s)); dot.setAttribute("cy", geo.Y(yv)); dot.setAttribute("visibility", "visible"); } else dot.setAttribute("visibility", "hidden");
      const [slo, shi] = x.spend_range_seen || [0, 0];
      UI.tip.show(UI.tip.rows(inr(s) + "/day", [
        { value: inr(g * 30, { sign: true }), name: "profit after ads /mo", color: g >= 0 ? "var(--pos)" : "var(--neg)" },
        { value: inr(d * 30, { sign: true }), name: "vs today /mo", color: d >= 0 ? "var(--pos)" : "var(--neg)" },
        { value: s > 0 ? roas(ro) : "off", name: "ROAS", color: "var(--text)" },
        { value: s > 0 ? roas(mrAt(x, s)) : "–", name: C("next ₹ earns"), color: "var(--muted)", rule: true },
        ...(s > 0 && P.mode === "profit" ? (() => { const er = Math.max(0.05, Math.min(0.6, +T.err || 0.3)), r0 = ro || 0;
          return [{ value: `${inr((s * r0 * (1 - er) / be - s) * 30, { sign: true })} to ${inr((s * r0 * (1 + er) / be - s) * 30, { sign: true })}`, name: "likely range /mo", color: "var(--accent)" }]; })() : []),
        ...(s > 0 && (s > shi || s < slo) ? [{ value: "", name: "Not tried at this spend: a guess" }] : [])]), e.clientX, e.clientY);
    };
    let dragging = false;
    plot.addEventListener("pointerdown", (e) => { dragging = true; plot.setPointerCapture?.(e.pointerId); const s = svgPoint(e); if (s != null) setSpend(s); });
    plot.addEventListener("pointermove", (e) => { if (dragging) { const s = svgPoint(e); if (s != null) setSpend(s); } hoverAt(e); });
    const end = () => { dragging = false; };
    plot.addEventListener("pointerup", end); plot.addEventListener("pointercancel", end);
    plot.addEventListener("pointerleave", () => { if (!dragging) { UI.tip.hide(); const svg = plot.querySelector("svg"); if (svg) { svg.querySelector(".simulator-sp-hair").setAttribute("visibility", "hidden"); svg.querySelector(".simulator-sp-hdot").setAttribute("visibility", "hidden"); } } });

    function update() {
      const x = camp(), now = x.spend_now, pl = P.spend, n = parseName(x.campaign).name;
      const gN = gpAt(x, now, be), gP = gpAt(x, pl, be), d = gP - gN;
      const rN = x.roas_expected_now ?? roasAt(x, now), rP = pl > 0 ? roasAt(x, pl) : null;
      const vN = now * (rN || 0), vP = pl * (rP || 0);
      const moved = Math.abs(pl - now) >= 100;
      const big = box.querySelector("#sp-big");
      big.className = "simulator-sp-big num" + (T.low ? " simulator-dim" : "");
      big.innerHTML = `${moved ? `<span class="simulator-arw ${d >= 0 ? "up" : "down"}" aria-hidden="true">${d >= 0 ? "▲" : "▼"}</span>` : ""}${esc(moved ? inr(d * 30, { sign: true }) : C("₹0"))}<small>/mo</small>`;
      big.title = full(d * 30) + " a month";
      const allLoss = (x.curve || []).every((p) => p.roas < be);
      const take = !moved ? "At today's spend" : pl === 0 ? "Pause" : `${pl < now ? "Cut" : "Raise"} to ${inr(pl)}/day`;
      const st = box.querySelector("#sp-take");
      st.textContent = take;
      st.title = `${n}: ${!moved ? "drag the budget or the chart to test a spend" : pl === 0 ? `pausing ${gN < 0 ? "saves" : "gives up"} ${inr(Math.abs(gN) * 30)} a month` : `${d >= 0 ? "adds" : "costs"} ${inr(Math.abs(d) * 30)} a month after ads`}`;
      const [slo, shi] = x.spend_range_seen || [0, 0];
      const lo = (vP - vN) * (1 - T.err) / be - (pl - now), hi = (vP - vN) * (1 + T.err) / be - (pl - now);
      box.querySelector("#sp-chips").innerHTML = [
        moved && T.low ? `<span class="simulator-chip num" tabindex="0" data-simtip="${esc(esc(C(`Curves miss revenue by about ${Math.round(T.err * 100)}% on this account, more than a simple guess. Read the direction, not the rupees.`)))}">Low confidence · ${esc(inr(Math.min(lo, hi) * 30, { sign: true }))} to ${esc(inr(Math.max(lo, hi) * 30, { sign: true }))}</span>` : "",
        pl > 0 && (pl > shi || pl < slo) ? `<span class="simulator-chip" tabindex="0" data-simtip="${esc(esc(`It has run between ${inr(slo)} and ${inr(shi)} a day. Outside that the curve is a guess.`))}">${ICON.bang}Not tried at this spend</span>` : "",
        allLoss ? `<span class="simulator-chip" tabindex="0" data-simtip="${esc(esc("It loses money at every spend on its curve."))}">${ICON.bang}Loses at every spend</span>` : "",
      ].join("");
      const rMax = Math.max(be * 1.2, rN || 0, rP || 0);
      const p = (v) => (100 * Math.max(0, Math.min(rMax, v || 0)) / rMax).toFixed(1) + "%";
      const dl = (a, b, f) => (Math.abs(b - a) < 1 ? "no change" : f(b - a));
      box.querySelector("#sp-tot").innerHTML = `
        <div><dt>Spend /day</dt><dd class="num">${esc(inr(pl))}</dd><small class="num">${esc(dl(now, pl, (v) => inr(v, { sign: true })))}</small></div>
        <div><dt>ROAS</dt><dd class="num ${rP == null ? "" : rP < be ? "simulator-neg" : "simulator-pos"}">${esc(rP == null ? "off" : roas(rP))}</dd><small class="num">from ${esc(roas(rN))}</small>
          <span class="simulator-rtt" role="img" aria-label="ROAS ${esc(rP == null ? "off" : roas(rP))} against break-even ${esc(roas(be))}"><i class="ghost" style="left:${p(rN)}"></i>${rP != null ? `<i class="${rP < be ? "neg" : "pos"}" style="left:${p(rP)}"></i>` : ""}<b style="left:${p(be)}"></b></span></div>
        <div><dt>Revenue /day</dt><dd class="num">${esc(inr(vP))}</dd><small class="num">${esc(dl(vN, vP, (v) => inr(v, { sign: true })))}</small></div>
        <div><dt>Profit /day</dt><dd class="num ${gP >= 0 ? "simulator-pos" : "simulator-neg"}">${esc(inr(gP, { sign: true }))}</dd><small class="num">from ${esc(inr(gN, { sign: true }))}</small></div>`;
      box.querySelectorAll("#sp-q button").forEach((b) => b.setAttribute("aria-pressed", "false"));
      chart();
      headerSoon();
    }

    buildLever();
    update();
    drawSpc(camps, be, (id) => { const b = box.querySelector(`#sp-camps .simulator-camp[data-id="${CSS.escape(String(id))}"]`); if (b) { b.click(); b.scrollIntoView({ block: "nearest" }); } });
    if (window.ResizeObserver) {
      let w = plot.clientWidth;
      new ResizeObserver(() => { if (Math.abs(plot.clientWidth - w) > 1 && plot.isConnected) { w = plot.clientWidth; chart(); } }).observe(plot);
    }
  }

  /** every live campaign's profit after ads a month at today's spend, ranked (diverging bars) */
  function drawSpc(camps, be, onPick) {
    const el = q("#sim-spc");
    if (!el) return;
    UI.charts.bars(el, camps.map((x) => ({ label: parseName(x.campaign).name, value: Math.round(gpAt(x, x.spend_now, be) * 30), id: x.campaign_id })),
      { diverging: true, sort: true, fmt: (v) => inr(v, { sign: true }), labelCol: "Campaign", valueCol: "Profit after ads a month", label: "Profit after ads a month at today's spend, by campaign",
        onClick: (row) => onPick(row.id) });
  }

  /* ================================================================ advice */
  async function loadAdvice(fresh) {
    const band = q("#sim-band");
    const slot = band.querySelector("[data-prog]");
    let stop = null;
    if (fresh && slot) {
      stop = progress(slot, "Replaying 12 months with the latest data", 45);
      band.querySelector("[data-refresh]").disabled = true;
      qa("#sim-ledger").forEach((x) => (x.style.opacity = ".55"));
    }
    try {
      const p = S.nowBusy || api("/api/sim/now" + (fresh ? "?fresh=1" : ""));
      S.nowBusy = p;
      const r = await p;
      S.now = r;
      S.policy = null;
      S.wi.cache.clear();
      if (stop) stop();
      if (root && root.isConnected) renderAdvice(r);
      if (fresh && window.UI && UI.toast) UI.toast("Advice updated to " + day(r.data_through) + ".");
    } catch (e) {
      if (stop) stop();
      if (root && root.isConnected) {
        const short = /needs 120 days of data/.test(e.message || "");   // more days fix it, a retry does not
        q("#sim-band").innerHTML = `<div><h2 class="simulator-h2">No advice yet</h2><p class="simulator-err">${esc(e.message)}</p>
          ${short ? "" : `<button class="btn line sm" type="button" data-refresh>Try again</button>`}</div>`;
        if (!short) q("#sim-band [data-refresh]").onclick = () => loadAdvice(true);
      }
    } finally {
      S.nowBusy = null;
      if (root) qa("#sim-ledger").forEach((x) => (x.style.opacity = ""));
    }
  }

  /** The agent's own policy over the 12-month record: the campaign rules it recommends, together, each campaign
      counted once (scenario agent_policy). Cached per data day in this browser so it runs once a day. */
  async function policyGain(r) {
    const rules = [...CAMPAIGN_RULES, "early_read"].filter((id) => r.rules?.[id]?.verdict === "recommend");
    if (!rules.length) return { gain: 0, rules, pauses: 0 };
    const key = `aib-sim-policy:${r.data_through}:${r.record_from}:${r.money_mode}:${rules.join(",")}`;
    try { const c = JSON.parse(store.get(key) || "null"); if (c && typeof c.gain === "number") return c; } catch (e) { /* recompute */ }
    const res = await api("/api/sim/run", { method: "POST", body: { test_from: r.record_from, test_to: r.data_through, money: r.money_mode,
      scenarios: ["agent_policy"], policy_rules: rules, write: false } });
    const L = res.scenarios.agent_policy.lines.learned;
    const out = { gain: L.gain, pauses: L.pauses, spend_paused: L.spend_paused, rules };
    store.set(key, JSON.stringify(out));
    return out;
  }

  function allVerdicts(r) {
    return [...Object.values(r.rules || {}), r.placements, ...Object.values(r.levels || {}), r.weekdays].filter(Boolean);
  }

  function renderAdvice(r) {
    const all = allVerdicts(r);
    const n = { recommend: 0, "not yet": 0, avoid: 0 };
    all.forEach((x) => (n[x.verdict in n ? x.verdict : "not yet"] += 1));
    const flags = flagList(r);
    drawHeader();
    const band = q("#sim-band");
    band.innerHTML = `
      <div class="simulator-hero">
        <span class="simulator-lab">In the agent's policy ${info("The rules that earn money, run together over the last 12 months from " + day(r.record_from, true) + ". Their total is the first number at the top.")}</span>
        <div class="simulator-herosub" id="sim-policy-sub"><span class="sk" style="display:inline-block;height:24px;width:220px"></span></div>
        <span class="simulator-lab">Verdicts ${info("Every rule and check, by what the replay says: recommend (earns), not yet (unclear), avoid (would have cost money).")}</span>
        <div class="simulator-stack" role="img" aria-label="${n.recommend} recommend, ${n["not yet"]} not yet, ${n.avoid} avoid">
          ${n.recommend ? `<i class="pos" style="flex:${n.recommend}"></i>` : ""}${n["not yet"] ? `<i class="warn" style="flex:${n["not yet"]}"></i>` : ""}${n.avoid ? `<i class="neg" style="flex:${n.avoid}"></i>` : ""}
        </div>
        <div class="simulator-legend">
          <span><i class="simulator-sw" style="background:var(--pos)"></i><b>${n.recommend}</b>Recommend</span>
          <span><i class="simulator-sw" style="background:var(--s4)"></i><b>${n["not yet"]}</b>Not yet</span>
          <span><i class="simulator-sw" style="background:var(--neg)"></i><b>${n.avoid}</b>Avoid</span>
          <button class="btn line sm" type="button" data-refresh style="margin-left:auto">Ask again</button>
        </div>
        <div data-prog></div>
      </div>
      <div class="simulator-flags">
        <span class="simulator-lab">Flagged today ${info("Live campaigns, ad sets and ads the recommended rules would pause today. Hover a name for the reason.")}</span>
        <span class="simulator-flagnum num">${flags.length}</span>
        ${flags.length ? `<ul>${flags.slice(0, 4).map((f) => `<li data-simtip="${esc(`<b>${esc(f.rule)}</b><br>${esc(f.why)}`)}" tabindex="0">${esc(f.name)}</li>`).join("")}</ul>${flags.length > 4 ? `<span class="simulator-mute">and ${flags.length - 4} more</span>` : ""}`
          : `<span class="simulator-calm">${ICON.check}Nothing to pause</span>`}
      </div>`;
    band.querySelector("[data-refresh]").onclick = () => loadAdvice(true);
    const showPolicy = (p) => {
      const el = q("#sim-policy-sub");
      drawHeader();
      if (!el) return;
      el.innerHTML = p.rules.length
        ? `<span class="simulator-chips">${p.rules.map((id) => `<span class="simulator-chip simulator-tint" style="--t:${RULE_COLOR[id] || "var(--neutral)"}">${esc(SHORT[id])}</span>`).join("")}<span class="simulator-chip">${p.pauses} pauses</span></span>`
        : `<span class="simulator-mute">No rule earns money yet.</span>`;
    };
    if (S.policy) showPolicy(S.policy);
    else policyGain(r).then((p) => { S.policy = p; if (root && root.isConnected && S.now === r) showPolicy(p); })
      .catch((e) => { const el = root && q("#sim-policy-sub"); if (el) el.innerHTML = `<span class="simulator-err">${esc(e.message)}</span>`; });

    /* every rule, ranked by what it would have added: one diverging bar each (learned knobs), a tick for the pack
       defaults. Click a row for the why, the knobs and what it flags today. */
    const grid = (id) => (S.info.rules[id] || {}).grid || {};
    const items = [];
    Object.entries(r.rules || {}).forEach(([id, x]) => {
      const g = grid(id);
      const chips = Object.entries(x.knobs_now || {}).filter(([k]) => !k.startsWith("_") && (g[k] || []).length > 1).map(([k, v]) => `<span class="simulator-chip">${esc(knobChip(k, v))}</span>`);
      if (x.knobs_from === "defaults") chips.unshift(`<span class="simulator-chip">Pack defaults</span>`);
      items.push({ id, group: "c", color: RULE_COLOR[id], title: SHORT[id] || x.label, full: x.label, verdict: x.verdict, why: x.why, gain: x.gain_learned_12m, defaults: x.gain_defaults_12m,
        chips: chips.join(""), fires: x.fires_today.map((f) => ({ name: f.campaign, why: f.why })), noun: "campaign", tryIt: CAMPAIGN_RULES.includes(id) });
    });
    const pl = r.placements;
    if (pl) {
      const ex = pl.exclude_next_month || [];
      items.push({ id: "placements", group: "l", title: SHORT.placements, full: "Exclude weak placements", verdict: pl.verdict, why: pl.why, gain: pl.gain_learned_12m, defaults: pl.gain_defaults_12m,
        chips: ex.map((p) => `<span class="simulator-chip">${esc(p.replace(":", " · ").replaceAll("_", " "))}</span>`).join(""),
        nflag: ex.length, flagWord: ex.length ? `excludes ${ex.length} ${pl.grain === "daily" ? "today" : "next month"}` : "",
        foot: `<div class="simulator-fires"><b>${ex.length ? `Would exclude ${ex.length} ${pl.grain === "daily" ? "today" : "next month"}` : "Nothing to exclude"}</b></div>` });
    }
    Object.entries(r.levels || {}).forEach(([id, x]) => {
      const chips = Object.entries(x.by_rule || {}).map(([k, v]) => `<span class="simulator-chip">${esc(SHORT[k] || k)} <b class="num">${esc(inr(v, { sign: true }))}</b></span>`).join("");
      items.push({ id, group: "l", title: SHORT[id] || x.label, full: x.label, verdict: x.verdict, why: x.why, gain: x.gain_learned_12m, defaults: x.gain_defaults_12m,
        chips, fires: x.fires_today.map((f) => ({ name: f.name, why: f.why })), noun: (x.entity || "item").toLowerCase() });
    });
    if (r.weekdays) items.push({ id: "weekdays", group: "l", title: SHORT.weekdays, full: "Cut budgets on weak weekdays", verdict: r.weekdays.verdict, why: r.weekdays.why, gain: r.weekdays.gain_learned_12m, wd: r.weekdays });
    S.ledger = items;
    const ext = Math.max(1, ...items.flatMap((x) => [x.gain, x.defaults].filter((v) => v != null).map(Math.abs)));
    const P = (v) => 50 + 50 * v / ext;
    const row = (x) => {
      const v = VERDICT[x.verdict] || VERDICT["not yet"];
      const lo = Math.min(P(0), P(x.gain || 0)), w = Math.abs(P(x.gain || 0) - P(0));
      const nf = x.fires ? x.fires.length : x.nflag || 0;
      const fw = x.fires ? (nf ? `flags ${nf} today` : "") : x.flagWord || "";
      return `<div class="simulator-lrow" role="button" tabindex="0" data-item="${esc(x.id)}" aria-label="${esc(x.title)}: ${esc(v.word)}, ${esc(full(x.gain))} over 12 months. Open details.">
        <span class="simulator-lv ${v.cls}" aria-hidden="true">${v.icon}</span>
        <span class="simulator-ln"><b>${esc(x.title)}</b><small>${esc(v.word)}${fw ? ` · ${esc(fw)}` : ""}</small></span>
        <span class="simulator-trk2" data-simtip="${esc(`<b>${esc(full(x.gain))}</b> learned knobs${x.defaults != null ? `<br>${esc(full(x.defaults))} pack defaults` : ""}`)}">
          <span class="simulator-z" style="left:${P(0)}%"></span>
          <span class="simulator-bar2 ${x.gain >= 0 ? "p" : "n"}" style="left:${lo}%;width:${Math.max(w, 0.4)}%"></span>
          ${x.defaults != null ? `<span class="simulator-tick" style="left:${P(x.defaults)}%"></span>` : ""}
        </span>
        <span class="simulator-rval">${money(x.gain)}</span>${ICON.open}
      </div>`;
    };
    const byGain = (a, b) => (b.gain || 0) - (a.gain || 0);
    const cRows = items.filter((x) => x.group === "c").sort(byGain), lRows = items.filter((x) => x.group === "l").sort(byGain);
    const led = q("#sim-ledger");
    led.innerHTML = `
      <div class="simulator-row simulator-keyrow">
        <div class="simulator-keys"><span><i class="k-bar"></i>Learned</span><span><i class="k-def"></i>Pack defaults</span><span>12 months</span></div>
      </div>
      <div class="simulator-lg"><span class="simulator-lgh">Campaigns</span>${cRows.map(row).join("")}</div>
      ${lRows.length ? `<div class="simulator-lg"><span class="simulator-lgh">One level down</span>${lRows.map(row).join("")}</div>` : ""}`;
    led.querySelectorAll(".simulator-lrow").forEach((el) => {
      const open = () => openRule(el.dataset.item);
      el.onclick = open;
      el.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } };
    });
    renderWhatIf();
  }

  function vsBars(gain, def) {
    if (def == null) return "";
    const m = Math.max(1, Math.abs(gain), Math.abs(def));
    const bar = (v, ghost) => `<span class="simulator-trk"><i class="${v >= 0 ? "p" : "n"} ${ghost ? "ghost" : ""}" style="width:${(50 * Math.abs(v) / m).toFixed(1)}%"></i></span>`;
    return `<div class="simulator-vs" aria-label="Learned ${esc(full(gain))}, pack defaults ${esc(full(def))}">
      <div><span>Learned</span>${bar(gain)}<span class="num">${esc(inr(gain, { sign: true }))}</span></div>
      <div><span>Defaults</span>${bar(def, true)}<span class="num">${esc(inr(def, { sign: true }))}</span></div></div>`;
  }

  /** one rule in the drawer: why, learned vs defaults, knobs, what it flags today, and the knob tester */
  function openRule(id) {
    const x = (S.ledger || []).find((i) => i.id === id);
    if (!x) return;
    const whyTxt = x.why ? x.why.charAt(0).toUpperCase() + x.why.slice(1) + "." : "";
    const fires = x.fires ? `<div class="simulator-fires"><b>${x.fires.length ? `Flags ${x.fires.length} ${esc(x.noun)}${x.fires.length > 1 ? "s" : ""} today` : "Flags nothing today"}</b>
      ${x.fires.length ? `<ul>${x.fires.map((f) => `<li tabindex="0" data-simtip="${esc(esc(f.why))}">${esc(f.name)}</li>`).join("")}</ul>` : ""}</div>` : "";
    const html = `<div class="simulator-chips">${pill(x.verdict)}</div><p class="simulator-why">${esc(whyTxt)}</p>
      ${vsBars(x.gain, x.defaults)}
      ${x.wd ? weekdayChart(x.wd) : ""}
      ${x.chips ? `<div class="simulator-chips">${x.chips}</div>` : ""}
      ${fires}${x.foot || ""}
      ${x.tryIt ? `<div><button class="btn primary sm" type="button" data-try="${esc(x.id)}">Try other knobs</button></div>` : ""}`;
    drawer(x.title, esc(x.full) + " · 12 months", html, (d, close) => {
      const t = d.querySelector(".simulator-dh h2");
      t.insertAdjacentHTML("afterbegin", `<span class="simulator-big num ${x.gain >= 0 ? "simulator-pos" : "simulator-neg"}" style="display:block">${esc(inr(x.gain, { sign: true }))}</span>`);
      const b = d.querySelector("[data-try]");
      if (b) b.onclick = () => {
        close();
        selectRule(x.id, true);
        q("#sim-wi").scrollIntoView({ behavior: reduced() ? "auto" : "smooth", block: "start" });
      };
    });
  }

  function weekdayChart(wd) {
    const vals = Object.entries(wd.roas_now || wd.index_now || {});
    const wn = wd.window_now || {};
    const avg = wn.roas_without_sale_days || 0, be = +S.info.breakeven_roas;
    const mx = Math.max(...vals.map(([, v]) => v), avg, be) * 1.08 || 1;
    const per = wn.days_per_weekday || {};
    const y = (v) => (100 * v / mx).toFixed(1);
    return `<div class="simulator-wk" role="img" aria-label="Meta ROAS by weekday, last ${wn.days ?? 84} days, ${wn.sale_days_left_out ?? 0} sale days left out: ${esc(vals.map(([d, v]) => `${d} ${v}`).join(", "))}">
        <div class="simulator-wkplot">
          ${vals.map(([d, v]) => `<div class="simulator-col" tabindex="0" data-simtip="${esc(`<b>${esc(d)} ${esc(roas(v))}</b><br>${per[d] ?? "–"} days, sale days left out`)}"><div class="simulator-b ${v < be ? "low" : ""}" style="height:${Math.max(2, y(v))}%"></div></div>`).join("")}
          <div class="simulator-ref" style="bottom:${y(avg)}%"><span>Average ${esc(roas(avg))}</span></div>
          <div class="simulator-ref be" style="bottom:${y(be)}%"><span>Break-even ${esc(roas(be))}</span></div>
        </div>
        <div class="simulator-wkx">${vals.map(([d]) => `<small>${esc(d)}</small>`).join("")}</div>
        <span class="simulator-mute">Last ${wn.days ?? 84} days · ${wn.sale_days_left_out ?? 0} sale days left out</span>
      </div>`;
  }

  /* ================================================================ what-if */
  function wiWindow() {
    const I = S.info;
    return { from: S.wi.months === 12 && S.now?.record_from ? S.now.record_from : monthsBack(I.last_day, S.wi.months), to: I.last_day };
  }
  const sortedGrid = (rule) => Object.fromEntries(Object.entries((S.info.rules[rule] || {}).grid || {}).map(([k, v]) => [k, [...v].sort((a, b) => a - b)]));
  const keyOf = (rule, knobs) => `${rule}|${S.wi.months}|${S.now?.money_mode || "move"}|${Object.keys(knobs).filter((k) => !k.startsWith("_")).sort().map((k) => k + "=" + knobs[k]).join(",")}`;
  function combos(grid) {
    let out = [{}];
    Object.entries(grid).forEach(([k, vs]) => { out = out.flatMap((o) => vs.map((v) => ({ ...o, [k]: v }))); });
    return out;
  }
  const sameKnobs = (a, b) => a && b && Object.keys(a).every((k) => k.startsWith("_") || a[k] === b[k]);

  function selectRule(rule, keepPeriod) {
    S.wi.rule = rule;
    const x = S.now.rules[rule];
    S.wi.knobs = { ...(x.knobs_now || x.default_knobs) };
    Object.keys(S.wi.knobs).forEach((k) => k.startsWith("_") && delete S.wi.knobs[k]);
    if (!keepPeriod) S.wi.months = 12;
    renderWhatIf();
  }

  let wiPending = null, wiTimer = 0, wiSeq = 0;
  function whatif(rule, knobs) {
    const k = keyOf(rule, knobs);
    if (S.wi.cache.has(k)) return Promise.resolve(S.wi.cache.get(k));
    const w = wiWindow();
    const p = api("/api/sim/whatif", { method: "POST", body: { rule, knobs, test_from: w.from, test_to: w.to, money: S.now?.money_mode || "move" } })
      .then((r) => { S.wi.cache.set(k, r); return r; });
    S.wi.cache.set(k, p);
    p.catch(() => S.wi.cache.delete(k));
    return p;
  }

  function renderWhatIf() {
    const box = q("#sim-wi");
    if (!S.now) { box.innerHTML = ""; return; }
    const rules = CAMPAIGN_RULES.filter((r) => S.now.rules[r] && S.info.rules[r]);
    if (!S.wi.rule || !rules.includes(S.wi.rule)) { selectRule(rules[0], true); return; }
    const rule = S.wi.rule, g = sortedGrid(rule);
    const levers = Object.entries(g).filter(([, vs]) => vs.length > 1);
    const fixed = Object.entries(g).filter(([, vs]) => vs.length === 1);
    box.innerHTML = `
      <div class="simulator-row simulator-keyrow" style="margin-bottom:var(--sp-4)">
        <div class="seg simulator-seg" role="group" aria-label="Period" id="sim-wi-months">
          ${[3, 6, 12].map((m) => `<button type="button" data-m="${m}" aria-pressed="${S.wi.months === m}">${m} months</button>`).join("")}
        </div>
      </div>
      <div class="simulator-wi">
        <div class="simulator-knobs">
          <div class="simulator-rules" role="group" aria-label="Rule" id="sim-wi-rule">
            ${rules.map((r) => `<button type="button" data-r="${r}" aria-pressed="${r === rule}" style="--t:${RULE_COLOR[r]}" title="${esc(S.now.rules[r].label)}"><i></i>${esc(SHORT[r])}</button>`).join("")}
          </div>
          ${levers.map(([k, vs]) => {
            const i = Math.max(0, vs.indexOf(S.wi.knobs[k])), K = KNOB[k] || { q: k, v: String, end: String, hint: () => "" };
            return `<div class="lever" data-k="${k}"><label for="sim-k-${k}">${esc(K.q)}</label><output class="num" for="sim-k-${k}" tabindex="0" data-simtip="${esc(esc(K.hint(vs[i])))}">${esc(K.v(vs[i]))}</output>
              <span>${esc(K.end(vs[0]))}</span><input id="sim-k-${k}" type="range" min="0" max="${vs.length - 1}" step="1" value="${i}" aria-valuetext="${esc(K.v(vs[i]))}" style="--f:${(100 * i / (vs.length - 1)).toFixed(0)}%"><span>${esc(K.end(vs[vs.length - 1]))}</span>
              <p class="hint" hidden>${esc(K.hint(vs[i]))}</p></div>`;
          }).join("")}
          <div class="simulator-row" style="align-items:center">
            <button class="simulator-try" type="button" id="sim-wi-reset">Back to today's pick</button>
            ${fixed.length ? info(fixed.map(([k, vs]) => knobChip(k, vs[0])).join(", ") + ": fixed by the pack.") : ""}
          </div>
        </div>
        <div class="simulator-out" id="sim-wi-out" aria-live="polite"></div>
      </div>`;
    box.querySelectorAll("#sim-wi-rule button").forEach((b) => (b.onclick = () => selectRule(b.dataset.r, true)));
    box.querySelectorAll("#sim-wi-months button").forEach((b) => (b.onclick = () => { S.wi.months = +b.dataset.m; renderWhatIf(); }));
    box.querySelector("#sim-wi-reset").onclick = () => selectRule(rule, true);
    box.querySelectorAll(".lever").forEach((lv) => {
      const k = lv.dataset.k, vs = g[k], inp = lv.querySelector("input"), K = KNOB[k] || { v: String, hint: () => "" };
      const upd = () => {
        const v = vs[+inp.value];
        inp.style.setProperty("--f", (100 * inp.value / (vs.length - 1)).toFixed(0) + "%");
        lv.querySelector("output").textContent = K.v(v);
        lv.querySelector("output").dataset.simtip = esc(K.hint(v));
        inp.setAttribute("aria-valuetext", K.v(v));
        lv.querySelector(".hint").textContent = K.hint(v);
        S.wi.knobs[k] = v;
      };
      inp.addEventListener("input", () => { upd(); const c = S.wi.cache.get(keyOf(rule, S.wi.knobs)); if (c && !(c instanceof Promise)) drawOut(); else markStale(); });
      inp.addEventListener("change", () => { upd(); clearTimeout(wiTimer); wiTimer = setTimeout(runCurrent, 250); });
    });
    drawOut();
    runCurrent();
    sweep();
  }

  function markStale() { const b = q("#sim-wi-out .simulator-big"); if (b) b.classList.add("simulator-stale"); }

  async function runCurrent() {
    const rule = S.wi.rule, knobs = { ...S.wi.knobs }, seq = ++wiSeq;
    const x = S.now.rules[rule];
    try {
      wiPending = Promise.all([whatif(rule, knobs), whatif(rule, x.default_knobs), whatif(rule, x.knobs_now || x.default_knobs)]);
      await wiPending;
    } catch (e) {
      const o = root && q("#sim-wi-out");
      if (o && seq === wiSeq) o.insertAdjacentHTML("beforeend", `<p class="simulator-err">${esc(e.message)}</p>`);
      return;
    } finally { wiPending = null; }
    if (seq === wiSeq && root && root.isConnected) drawOut();
  }

  /* every knob setting for this rule and period, one call at a time (each ~0.1 s), so the whole field shows */
  async function sweep() {
    const tok = ++S.wi.sweepTok, rule = S.wi.rule;
    for (const kn of combos(sortedGrid(rule))) {
      if (tok !== S.wi.sweepTok || !root || !root.isConnected) return;
      if (wiPending) { try { await wiPending; } catch (e) { /* shown by runCurrent */ } }
      const c = S.wi.cache.get(keyOf(rule, kn));
      if (c) { if (c instanceof Promise) { try { await c; } catch (e) { /* skip */ } } continue; }
      try { await whatif(rule, kn); } catch (e) { continue; }
      if (tok === S.wi.sweepTok && root.isConnected) drawOut();
    }
  }

  function drawOut() {
    const o = q("#sim-wi-out");
    if (!o) return;
    const rule = S.wi.rule, x = S.now.rules[rule], g = sortedGrid(rule);
    const get = (kn) => { const c = S.wi.cache.get(keyOf(rule, kn)); return c && !(c instanceof Promise) ? c : null; };
    const cur = get(S.wi.knobs), def = get(x.default_knobs), pick = get(x.knobs_now || x.default_knobs);
    const all = combos(g), list = all.map((kn) => ({ kn, r: get(kn) })).filter((d) => d.r);
    if (!cur || !def) {
      if (!o.querySelector(".simulator-big")) o.innerHTML = `<div class="sk" style="height:64px;width:60%"></div><div class="sk" style="height:112px"></div><div class="sk" style="height:70px"></div>`;
      else markStale();
      return;
    }
    const w = wiWindow();
    const vals = [0, cur.gain, ...list.map((d) => d.r.gain), def.gain, pick?.gain].filter((v) => v != null);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    const pad = (hi - lo) * 0.08 || 1; lo -= pad; hi += pad;
    const X = (v) => (100 * (v - lo) / (hi - lo)).toFixed(2);
    const best = list.reduce((b, d) => (!b || d.r.gain > b.r.gain ? d : b), null);
    const lanes = [];
    const dots = [...list].sort((a, b) => a.r.gain - b.r.gain).map((d) => {
      const px = +X(d.r.gain);
      let lane = lanes.findIndex((l) => px - l > 2.4);
      if (lane < 0) lane = lanes.length < 5 ? lanes.length : 0;
      lanes[lane] = px;
      return { ...d, px, lane };
    });
    const tipOf = (kn, r) => esc(`<b>${esc(inr(r.gain, { sign: true }))}</b> · ${esc(inr(r.gain - def.gain, { sign: true }))} vs defaults<br>${esc(Object.entries(kn).filter(([k]) => (g[k] || []).length > 1).map(([k, v]) => knobChip(k, v)).join(", "))}<br>${r.pauses} pauses`);
    const samePick = sameKnobs(x.default_knobs, x.knobs_now || x.default_knobs);
    const delta = cur.gain - def.gain;
    o.innerHTML = `
      <div>
        <span class="simulator-lab">Against the pack defaults ${info("Extra gross profit with these knobs minus extra gross profit with the pack defaults, same period, same rule.")}</span>
        <div class="simulator-big num ${delta >= 0 ? "simulator-pos" : "simulator-neg"}" title="${esc(full(delta))}">${esc(inr(delta, { sign: true }))}</div>
        <div class="simulator-chips" style="margin-top:8px">
          <span class="simulator-chip">Total ${money(cur.gain)}</span>
          <span class="simulator-chip">${esc(span(w.from, w.to))}</span>
        </div>
      </div>
      <div class="simulator-line" role="img" aria-label="Every knob setting for this rule: ${list.length} of ${all.length} replayed. Yours ${esc(full(cur.gain))}.">
        <div class="simulator-axis"></div>
        <div class="simulator-zero" style="left:${X(0)}%"><span>${esc(C("₹0"))}</span></div>
        ${dots.map((d) => `<button type="button" class="simulator-dot ${best && d.kn === best.kn ? "best" : ""}" style="left:${d.px}%;top:${62 + (d.lane % 2 ? 1 : -1) * Math.ceil(d.lane / 2) * 12}px;--t:${RULE_COLOR[rule]}" data-kn="${esc(JSON.stringify(d.kn))}" data-simtip="${tipOf(d.kn, d.r)}" aria-label="Use this setting, ${esc(full(d.r.gain))}"></button>`).join("")}
        <div class="simulator-mk" style="left:${X(def.gain)}%"><span>${samePick ? "Defaults = today's pick" : "Pack defaults"}</span></div>
        ${pick && !samePick ? `<div class="simulator-mk dash up" style="left:${X(pick.gain)}%"><span>Today's pick</span></div>` : ""}
        <div class="simulator-you ${cur.gain >= 0 ? "" : "neg"}" style="left:${X(cur.gain)}%"></div>
      </div>
      <div class="simulator-keys">
        <span><i class="k-dot" style="--t:${RULE_COLOR[rule]}"></i>Each setting${list.length < all.length ? ` (${list.length} of ${all.length})` : ""}</span>
        <span><i class="k-best"></i>Best in hindsight</span>
        <span><i class="k-you ${cur.gain >= 0 ? "" : "neg"}"></i>Yours</span>
      </div>
      <div class="simulator-stats">
        <div class="simulator-stat"><span>Pauses</span><b>${cur.pauses}</b></div>
        <div class="simulator-stat"><span>Money paused</span><b title="${esc(inr(cur.spend_paused, { compact: false }))}">${esc(inr(cur.spend_paused))}</b></div>
        <div class="simulator-stat"><span>Its ROAS after ${info("What the paused money really earned afterwards. Break-even " + roas(S.info.breakeven_roas) + ".")}</span><b>${esc(roas(cur.roas_of_paused_spend))}</b></div>
      </div>
      ${S.wi.months === 12 && x.gain_learned_12m != null ? `<div class="simulator-chips"><span class="simulator-chip">Learner, month by month ${money(x.gain_learned_12m)}</span></div>` : ""}`;
    o.querySelectorAll(".simulator-dot").forEach((b) => (b.onclick = () => {
      S.wi.knobs = { ...S.wi.knobs, ...JSON.parse(b.dataset.kn) };
      qa("#sim-wi .lever").forEach((lv) => {
        const k = lv.dataset.k, inp = lv.querySelector("input"), K = KNOB[k] || { v: String, hint: () => "" };
        const i = g[k].indexOf(S.wi.knobs[k]);
        inp.value = i; inp.style.setProperty("--f", (100 * i / (g[k].length - 1)).toFixed(0) + "%");
        lv.querySelector("output").textContent = K.v(S.wi.knobs[k]); lv.querySelector(".hint").textContent = K.hint(S.wi.knobs[k]);
      });
      drawOut();
    }));
  }

  /* ================================================================ replay */
  function minDay() { return isoOf(msOf(S.info.first_day) + 120 * 864e5); }
  function savedViews() { try { return JSON.parse(store.get("aib-sim-views") || "[]").filter((v) => v && v.from && v.to); } catch (e) { return []; } }
  function views() {
    const I = S.info, mn = minDay();
    const out = [3, 6, 12, 24].map((m) => ({ id: "m" + m, label: `Last ${m} months`, from: monthsBack(I.last_day, m), to: I.last_day }));
    let y = pd(I.last_day).y;
    if (I.last_day < `${y}-11-15`) y -= 1;
    out.push({ id: "festive", label: "Festive season", from: `${y}-09-15`, to: `${y}-11-15` });
    savedViews().forEach((v, i) => out.push({ id: "s" + i, label: v.label || span(v.from, v.to), from: v.from, to: v.to, saved: i }));
    out.push({ id: "custom", label: "Custom", from: S.rp.from || monthsBack(I.last_day, 6), to: S.rp.to || I.last_day });
    return out.map((v) => ({ ...v, from: v.from < mn ? mn : v.from, to: v.to > I.last_day ? I.last_day : v.to })).filter((v) => v.from <= v.to);
  }

  function drawViews() {
    const R = S.rp, nav = q("#sim-views"), vs = views();
    if (!vs.some((v) => v.id === R.view)) R.view = "m6";
    nav.innerHTML = vs.map((v) => `<div class="simulator-view ${v.id === R.view ? "on" : ""}">
        <button type="button" data-id="${v.id}" aria-pressed="${v.id === R.view}"><b>${esc(v.label)}</b><small class="num">${v.id === "custom" ? "Pick dates" : esc(span(v.from, v.to))}</small></button>
        ${v.saved != null ? `<button type="button" class="simulator-unsave" data-unsave="${v.saved}" aria-label="Remove ${esc(v.label)}">${ICON.close}</button>` : ""}
      </div>`).join("") + (R.view === "custom" ? `<button type="button" class="simulator-save" id="sim-save">${ICON.plus}Save this view</button>` : "");
    nav.querySelectorAll("[data-id]").forEach((b) => (b.onclick = () => pickView(b.dataset.id)));
    nav.querySelectorAll("[data-unsave]").forEach((b) => (b.onclick = () => {
      const list = savedViews(); list.splice(+b.dataset.unsave, 1); store.set("aib-sim-views", JSON.stringify(list));
      if (R.view.startsWith("s")) R.view = "m6";
      drawViews(); pickView(R.view);
    }));
    const sv = nav.querySelector("#sim-save");
    if (sv) sv.onclick = () => {
      const list = savedViews();
      if (!list.some((v) => v.from === R.from && v.to === R.to)) list.push({ from: R.from, to: R.to, label: span(R.from, R.to) });
      store.set("aib-sim-views", JSON.stringify(list.slice(-6)));
      R.view = "s" + (Math.min(list.length, 6) - 1);
      drawViews();
      if (window.UI && UI.toast) UI.toast("View saved.");
    };
  }

  function pickView(id) {
    const R = S.rp, vs = views(), v = vs.find((x) => x.id === id) || vs[1] || vs[0];
    if (!v) return;
    R.view = v.id; R.from = v.from; R.to = v.to;
    drawViews();
    const box = q("#sim-ctl");
    box.querySelector("#sim-dates").hidden = v.id !== "custom";
    box.querySelector("#sim-from").value = R.from; box.querySelector("#sim-to").value = R.to;
    box.querySelector("#sim-period").textContent = span(R.from, R.to);
  }

  function setupReplay() {
    const I = S.info, R = S.rp;
    if (!R.scen) R.scen = new Set(I.scenarios.map((s) => s.id));
    const box = q("#sim-ctl"), mn = minDay();
    if (mn > I.last_day) {  // a young brand: rules need 120 days to learn from before the first day they judge
      const nav = q("#sim-views");
      if (nav) nav.innerHTML = "";
      box.innerHTML = `<div class="simulator-mute">The replay needs 120 days of data before the first day it judges. Data starts ${esc(day(I.first_day, true))}, so the replay opens on ${esc(day(mn, true))}.</div>`;
      return;
    }
    box.innerHTML = `
      <div class="simulator-ctl">
        <div>
          <span class="simulator-lab">Period ${info("Rules learn only from the days before each day they judge. The replay must start at least 120 days after the first day of data.")}</span>
          <b class="simulator-period num" id="sim-period"></b>
          <div class="simulator-dates" id="sim-dates" hidden>
            <input type="date" id="sim-from" class="field" aria-label="Start" min="${mn}" max="${I.last_day}"><span class="simulator-mute">to</span><input type="date" id="sim-to" class="field" aria-label="End" min="${mn}" max="${I.last_day}">
          </div>
        </div>
        <div>
          <span class="simulator-lab">Paused money ${info("Moved elsewhere: the budget stays the same and paused money goes to the rest of the account. Not spent: paused money is simply saved; under break-even (" + roas(I.breakeven_roas) + ") cutting nearly always looks good, so read it as the ceiling.")}</span>
          <div class="seg simulator-seg" role="group" aria-label="Paused money" id="sim-money">
            <button type="button" data-v="move" aria-pressed="${R.money === "move"}">Moved elsewhere</button>
            <button type="button" data-v="cut" aria-pressed="${R.money === "cut"}">Not spent</button>
          </div>
        </div>
        <div class="lever" id="sim-eff">
          <label for="sim-eff-in">Moved money earns ${info(C("Share of the rest of the account's ROAS that day. 80% is cautious: the next rupee usually earns a bit less than the average one."))}</label><output class="num" for="sim-eff-in"></output>
          <span>40%</span><input id="sim-eff-in" type="range" min="0.4" max="1.1" step="0.05" value="${R.eff}"><span>110%</span>
        </div>
      </div>
      <div class="simulator-scen" id="sim-scen" role="group" aria-label="Rules to replay">
        ${I.scenarios.map((s) => `<button type="button" class="simulator-tog" data-id="${esc(s.id)}" aria-pressed="${R.scen.has(s.id)}" title="${esc(s.label)}">${ICON.check}${esc(SHORT[s.id] || s.label)}</button>`).join("")}
      </div>
      <div class="simulator-runrow">
        <div id="sim-status" class="simulator-mute">About 15 seconds</div>
        <button class="btn primary" type="button" id="sim-go">Run replay</button>
      </div>`;
    const from = box.querySelector("#sim-from"), to = box.querySelector("#sim-to");
    [from, to].forEach((x) => (x.onchange = () => {
      if (from.value) R.from = from.value; if (to.value) R.to = to.value;
      if (R.from > R.to) [R.from, R.to] = [R.to, R.from];
      R.view = "custom"; pickView("custom");
    }));
    pickView(R.view);
    const eff = box.querySelector("#sim-eff-in"), effBox = box.querySelector("#sim-eff");
    const setEff = () => {
      R.eff = +eff.value;
      eff.style.setProperty("--f", (100 * (eff.value - 0.4) / 0.7).toFixed(0) + "%");
      effBox.querySelector("output").textContent = Math.round(R.eff * 100) + "%";
    };
    eff.oninput = setEff; setEff();
    const setM = (v) => {
      R.money = v;
      box.querySelectorAll("#sim-money button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
      effBox.classList.toggle("simulator-off", v !== "move"); eff.disabled = v !== "move";
    };
    box.querySelectorAll("#sim-money button").forEach((b) => (b.onclick = () => setM(b.dataset.v)));
    setM(R.money);
    box.querySelectorAll(".simulator-tog").forEach((b) => (b.onclick = () => {
      const on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      if (on) R.scen.add(b.dataset.id); else R.scen.delete(b.dataset.id);
      box.querySelector("#sim-go").disabled = S.runBusy || !R.scen.size;
    }));
    box.querySelector("#sim-go").onclick = runReplay;
    if (S.runBusy) box.querySelector("#sim-go").disabled = true;
    if (!document.__simulatorKeys) {
      document.__simulatorKeys = true;
      document.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && root && root.isConnected && S.view === "replay" && !S.runBusy) { e.preventDefault(); runReplay(); }
      });
    }
  }

  async function runReplay() {
    const R = S.rp, box = q("#sim-ctl"), go = box.querySelector("#sim-go");
    if (!R.scen.size) return;
    S.runBusy = true; go.disabled = true;
    const stop = progress(box.querySelector("#sim-status"), "Replaying every day", 16);
    const res = q("#sim-results");
    res.style.opacity = S.run ? ".5" : "";
    if (!S.run) res.innerHTML = `<div class="simulator-kpis">${'<div class="sk" style="height:92px"></div>'.repeat(4)}</div><div class="sk" style="height:360px"></div>`;
    try {
      const r = await api("/api/sim/run", { method: "POST", body: { test_from: R.from, test_to: R.to, money: R.money, efficiency: R.eff, scenarios: [...R.scen] } });
      const s = stop();
      S.run = r;
      if (root.isConnected) {
        renderResults(r);
        q("#sim-status").innerHTML = `<span class="simulator-calm">${ICON.check}Done in ${s.toFixed(0)} s</span>`;
        q("#sim-results").scrollIntoView({ behavior: reduced() ? "auto" : "smooth", block: "start" });
      }
    } catch (e) {
      stop();
      if (root.isConnected) {
        q("#sim-status").innerHTML = `<span class="simulator-err">${esc(e.message)}</span>`;
        if (!S.run) res.innerHTML = "";
      }
    } finally {
      S.runBusy = false; res.style.opacity = "";
      if (root.isConnected) q("#sim-go").disabled = !R.scen.size;
    }
  }

  function lineOf(s) {
    const L = s.lines || {};
    const learned = L.learned || L.vs_account || L.vs_breakeven;
    return { learned: learned?.gain, def: L.fixed_defaults?.gain, hind: L.hindsight_best?.gain, n: learned?.pauses };
  }

  function renderResults(r) {
    const a = r.actual, res = q("#sim-results");
    const rows = Object.entries(r.scenarios).filter(([, s]) => s.lines).map(([id, s]) => ({ id, s, ...lineOf(s) }))
      .filter((x) => x.learned != null).sort((x, y) => y.learned - x.learned);
    const ext = Math.max(1, ...rows.flatMap((x) => [x.learned, x.def, x.hind].filter((v) => v != null).map(Math.abs)));
    const P = (v) => 50 + 50 * v / ext;
    const best = rows[0];
    const be = r.breakeven_roas, below = a.roas < be;
    const goals = r.scenarios.goals;
    res.innerHTML = `
      <div class="simulator-resh">
        <div><span class="simulator-lab">Best rule, ${esc(span(r.test_from, r.test_to))} ${info("Paused money " + (r.money_mode === "move" ? `moved to the rest of the account at ${Math.round(r.move_efficiency * 100)}% of its ROAS.` : "not spent.") + " " + (r.caveats || []).join(" "))}</span>
          <div class="simulator-big num ${best && best.learned > 0 ? "simulator-pos" : "simulator-neg"}">${best ? esc(inr(best.learned, { sign: true })) : "–"}</div>
          <h3 class="simulator-h3">${best && best.learned > 0 ? esc(SHORT[best.id] || best.s.label) : "No rule beat what really happened"}</h3></div>
        <div class="simulator-kpis">
          <article class="kpi"><span class="kpi-l">Spend</span><b class="kpi-v num" title="${esc(inr(a.spend, { compact: false }))}">${esc(inr(a.spend))}</b></article>
          <article class="kpi"><span class="kpi-l">Meta revenue</span><b class="kpi-v num" title="${esc(inr(a.revenue, { compact: false }))}">${esc(inr(a.revenue))}</b></article>
          <article class="kpi"><span class="kpi-l">ROAS</span><b class="kpi-v num">${esc(roas(a.roas))}</b><span class="delta ${below ? "down" : "up"} num">${below ? "under" : "over"} ${esc(roas(be))}</span></article>
          <article class="kpi ${a.profit_after_ads >= 0 ? "money-pos" : "money-neg"}"><span class="kpi-l">Profit after ads</span><b class="kpi-v num ${a.profit_after_ads >= 0 ? "simulator-pos" : "simulator-neg"}" title="${esc(full(a.profit_after_ads))}">${esc(inr(a.profit_after_ads, { sign: true }))}</b></article>
        </div>
      </div>
      <div class="simulator-card">
        <div class="simulator-row" style="align-items:center">
          <div class="simulator-sec"><h3 class="simulator-h3">Extra gross profit by rule</h3>${info("Bars: learned knobs, no hindsight. Solid tick: pack defaults. Dashed tick: knobs picked on this very period (a ceiling the agent could not have reached). Scenarios overlap, so gains do not add up. Click a row for every decision.")}</div>
          <button type="button" class="tbl-btn" id="sim-asview" aria-pressed="${S.rp.table}">Table</button>
        </div>
        <div id="sim-rank-chart" ${S.rp.table ? "hidden" : ""}>
          <div class="simulator-keys" style="margin-top:var(--sp-3)"><span><i class="k-bar"></i>Learned</span><span><i class="k-def"></i>Pack defaults</span><span><i class="k-hind"></i>Hindsight</span></div>
          <div class="simulator-rank" role="list">
          ${rows.map((x) => {
            const lo = Math.min(P(0), P(x.learned)), w = Math.abs(P(x.learned) - P(0));
            return `<div class="simulator-rrow" role="button" tabindex="0" data-id="${esc(x.id)}" aria-label="${esc(x.s.label)}, ${esc(full(x.learned))}. Open decisions.">
              <div class="simulator-rname" title="${esc(x.s.label)}">${RULE_COLOR[x.id] ? `<i class="simulator-dotc" style="background:${RULE_COLOR[x.id]}"></i>` : `<i class="simulator-dotc"></i>`}<span>${esc(SHORT[x.id] || x.s.label)}<small>${x.n != null ? `${x.n} ${x.id === "placements" ? "exclusions" : "pauses"}` : x.s.lines?.vs_account ? "vs the account" : ""}</small></span></div>
              <div class="simulator-trk2" data-simtip="${esc(`<b>${esc(full(x.learned))}</b> learned${x.def != null ? `<br>${esc(full(x.def))} pack defaults` : ""}${x.hind != null ? `<br>${esc(full(x.hind))} hindsight` : ""}`)}">
                <span class="simulator-z" style="left:${P(0)}%"></span>
                <span class="simulator-bar2 ${x.learned >= 0 ? "p" : "n"}" style="left:${lo}%;width:${Math.max(w, 0.4)}%"></span>
                ${x.def != null ? `<span class="simulator-tick" style="left:${P(x.def)}%"></span>` : ""}
                ${x.hind != null ? `<span class="simulator-tick h" style="left:${P(x.hind)}%"></span>` : ""}
              </div>
              <div class="simulator-rval">${money(x.learned)}</div>${ICON.open}
            </div>`;
          }).join("")}
          </div>
        </div>
        <div id="sim-rank-table" ${S.rp.table ? "" : "hidden"} style="margin-top:var(--sp-3)">
          <div class="simulator-scroll"><table class="simulator-table"><thead><tr><th>Rule</th><th class="n">Learned</th><th class="n">Pack defaults</th><th class="n">Hindsight</th><th class="n">Pauses</th></tr></thead><tbody>
          ${rows.map((x) => `<tr><td class="nm">${esc(x.s.label)}</td><td class="n">${money(x.learned)}</td><td class="n">${x.def != null ? money(x.def) : "–"}</td><td class="n">${x.hind != null ? money(x.hind) : "–"}</td><td class="n">${x.n ?? "–"}</td></tr>`).join("")}
          </tbody></table></div>
        </div>
      </div>
      ${goals && goals.available ? `<div class="simulator-card"><div class="simulator-row" style="align-items:center"><div class="simulator-sec"><h3 class="simulator-h3">${SHORT.goals}</h3>${info(goals.note || "Each month the agent picks the goal that did better over the 6 months before.")}</div>
          <span class="pill hold">Right ${goals.months.filter((m) => m.pick_was_right).length} of ${goals.months.length} months</span></div>
          <div class="simulator-strip" style="margin-top:var(--sp-3)">${goals.months.map((m) => `<i class="${m.pick_was_right ? "w" : "l"}" tabindex="0" data-simtip="${esc(`<b>${esc(m.month)}</b><br>Picked ${esc(m.picked)}: value ${esc(roas(m.roas_value))}, purchases ${esc(roas(m.roas_purchases))}`)}"></i>`).join("")}</div></div>` : ""}`;
    res.querySelector("#sim-asview").onclick = (e) => {
      S.rp.table = !S.rp.table;
      e.currentTarget.setAttribute("aria-pressed", String(S.rp.table));
      res.querySelector("#sim-rank-chart").hidden = S.rp.table; res.querySelector("#sim-rank-table").hidden = !S.rp.table;
    };
    res.querySelectorAll(".simulator-rrow").forEach((row) => {
      const open = () => openDecisions(row.dataset.id, r);
      row.onclick = open;
      row.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } };
    });
  }

  /* ---------------------------------------------------------------- the decisions drawer */
  function decisionRows(s, mode) {
    return (s.decisions || []).map((d) => {
      const gain = d.gain ?? (mode === "cut" ? d.gain_if_cut : d.gain_if_moved);
      const call = String(d.call || "");
      const k = call.startsWith("right") ? "w" : call.startsWith("wrong") ? "l" : "";
      return { name: d.campaign ?? d.name, when: d.paused_on ?? (d.paused_after ? `after ${d.paused_after}` : ""), why: d.why ?? "month ROAS under the bar",
        after: d.spend_after, roas: d.roas_after, gain, k, call, rule: d.rule, knobs: d.knobs };
    });
  }

  /** Gain build-up: cumulative gain of the decisions by the day each was made. Soft area, one hue, hover crosshair. */
  function buildUp(ds, from, to, color) {
    const pts = ds.filter((d) => /^\d{4}-/.test(d.when)).sort((a, b) => (a.when < b.when ? -1 : 1));
    if (pts.length < 2) return "";
    const W = 520, H = 150, L = 6, R = 6, T = 12, B = 22;
    const x0 = msOf(from), x1 = Math.max(msOf(to), x0 + 864e5);
    let c = 0;
    const cum = [{ t: x0, v: 0 }];
    pts.forEach((d) => { c += d.gain || 0; cum.push({ t: msOf(d.when), v: c, d }); });
    cum.push({ t: x1, v: c });
    const lo = Math.min(0, ...cum.map((p) => p.v)), hi = Math.max(0, ...cum.map((p) => p.v)) || 1;
    const X = (t) => L + (W - L - R) * (t - x0) / (x1 - x0), Y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo || 1));
    let path = `M${X(cum[0].t).toFixed(1)},${Y(0).toFixed(1)}`;
    for (let i = 1; i < cum.length; i++) path += `H${X(cum[i].t).toFixed(1)}V${Y(cum[i].v).toFixed(1)}`;
    const area = path + `V${Y(0).toFixed(1)}Z`;
    const gid = "simg" + Math.random().toString(36).slice(2, 7);
    const hits = cum.slice(1, -1).map((p) => `<circle class="simulator-bu-pt" cx="${X(p.t).toFixed(1)}" cy="${Y(p.v).toFixed(1)}" r="3.5" style="fill:${color}"/>
      <rect class="simulator-bu-hit" x="${(X(p.t) - 6).toFixed(1)}" y="${T}" width="12" height="${H - T - B}" tabindex="0" data-simtip="${esc(`<b>${esc(inr(p.v, { sign: true }))}</b> so far, ${esc(day(p.d.when))}<br>${esc(p.d.name)} ${esc(inr(p.d.gain, { sign: true }))}`)}"/>`).join("");
    return `<figure class="simulator-bu" aria-label="Gain build-up: ${esc(full(c))} over ${pts.length} decisions">
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img">
        <defs><linearGradient id="${gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style="stop-color:${color};stop-opacity:.28"/><stop offset="1" style="stop-color:${color};stop-opacity:0"/></linearGradient></defs>
        <line class="simulator-bu-zero" x1="${L}" x2="${W - R}" y1="${Y(0).toFixed(1)}" y2="${Y(0).toFixed(1)}"/>
        <path d="${area}" style="fill:url(#${gid})"/>
        <path d="${path}" class="simulator-bu-ln" style="stroke:${color}"/>
        ${hits}
      </svg>
      <figcaption><span class="num">${esc(day(from))}</span><span class="num">${esc(day(to))}</span></figcaption>
    </figure>`;
  }

  function openDecisions(id, r) {
    const s = r.scenarios[id], mode = r.money_mode;
    const L = s.lines || {}, main = L.learned || L.vs_account || L.vs_breakeven || {};
    const ds = decisionRows(s, mode);
    const w = ds.filter((d) => d.k === "w").length, l = ds.filter((d) => d.k === "l").length;
    const color = RULE_COLOR[id] || "var(--c1)";
    const kv = (k, v) => `<div><dt>${k}</dt><dd>${v}</dd></div>`;
    let h = `<dl class="simulator-kv">
        ${Object.entries(L).map(([k, v]) => kv(esc(LINE_NAMES[k] || k), money(v.gain))).join("")}
        ${main.pauses != null ? kv(id === "placements" ? "Exclusions" : "Pauses", `<span class="num">${main.pauses}</span>`) : ""}
        ${main.spend_paused ? kv("Money paused", `<span class="num">${esc(inr(main.spend_paused))}</span>`) : ""}
        ${main.roas_of_paused_spend != null ? kv("Its ROAS after", `<span class="num">${esc(roas(main.roas_of_paused_spend))}</span>`) : ""}
      </dl>`;
    const tags = [];
    if (s.default_knobs) tags.push(...Object.entries(s.default_knobs).filter(([k]) => (sortedGrid(id)[k] || []).length > 1).map(([k, v]) => `<span class="simulator-chip simulator-tint" style="--t:var(--neutral)">Default ${esc(knobChip(k, v))}</span>`));
    if (s.hindsight_knobs) tags.push(...Object.entries(s.hindsight_knobs).filter(([k]) => (sortedGrid(id)[k] || []).length > 1).map(([k, v]) => `<span class="simulator-chip simulator-tint" style="--t:${color}">Hindsight ${esc(knobChip(k, v))}</span>`));
    if (s.by_rule) tags.push(...Object.entries(s.by_rule).map(([k, v]) => `<span class="simulator-chip simulator-tint" style="--t:${RULE_COLOR[k] || "var(--neutral)"}">${esc(SHORT[k] || k)} alone ${esc(inr(v.learned.gain, { sign: true }))}</span>`));
    if (s.entities) tags.push(`<span class="simulator-chip">${s.entities} ${esc((s.entity || "").toLowerCase())}s</span>`);
    if (tags.length) h += `<div class="simulator-chips">${tags.join("")}</div>`;
    if (ds.length) {
      h += `<div class="simulator-dsec"><div class="simulator-row" style="align-items:center"><h3 class="simulator-h3">Gain build-up</h3>
        <span class="simulator-strip" aria-label="${w} paid off, ${l} missed">${ds.map((d) => `<i class="${d.k}"></i>`).join("")}</span></div>
        ${buildUp(ds, r.test_from, r.test_to, color)}
        <div class="simulator-legend"><span><i class="simulator-sw" style="background:var(--pos)"></i><b>${w}</b>Paid off</span><span><i class="simulator-sw" style="background:var(--neg)"></i><b>${l}</b>Missed</span>${ds.length - w - l ? `<span><i class="simulator-sw" style="background:var(--neutral)"></i><b>${ds.length - w - l}</b>No spend after</span>` : ""}</div></div>
        <div class="simulator-scroll"><table class="simulator-table"><thead><tr><th></th><th>${esc(s.entity || "Campaign")}</th><th>${s.level === "placement" ? "Excluded" : "Paused"}</th><th class="n">Spend after</th><th class="n">ROAS after</th><th class="n">Gain</th></tr></thead><tbody>
        ${ds.map((d) => `<tr><td><span class="simulator-call ${d.k}" role="img" aria-label="${d.k === "w" ? "Paid off" : d.k === "l" ? "Missed" : "No spend after"}" data-simtip="${esc(esc(d.call || "No spend after"))}" tabindex="0"></span></td>
          <td class="nm"><span data-simtip="${esc(esc(d.why))}" tabindex="0">${esc(d.name)}</span></td><td class="n" style="text-align:left">${esc(/^\d{4}-/.test(d.when) ? day(d.when) : d.when)}</td>
          <td class="n">${esc(inr(d.after))}</td><td class="n">${esc(roas(d.roas))}</td><td class="n">${money(d.gain)}</td></tr>`).join("")}
        </tbody></table></div>`;
    }
    if (s.learned_by_month?.length) h += `<details class="simulator-det"><summary>Knobs each month</summary><div class="simulator-scroll"><table class="simulator-table"><thead><tr><th>Month</th><th>Knobs</th><th class="n">Score before</th></tr></thead><tbody>
      ${s.learned_by_month.map((m) => `<tr><td class="n" style="text-align:left">${esc(m.month)}</td><td>${esc(Object.entries(m.knobs || {}).filter(([k]) => !k.startsWith("_") && (sortedGrid(id)[k] || [0, 0]).length > 1).map(([k, v]) => knobChip(k, v)).join(", "))}</td><td class="n">${m.train_gain_of_pick != null ? money(m.train_gain_of_pick) : "–"}</td></tr>`).join("")}</tbody></table></div></details>`;
    if (id === "placements" && s.placements) h += `<details class="simulator-det" open><summary>Placements excluded</summary><div class="simulator-scroll"><table class="simulator-table"><thead><tr><th>Placement</th><th class="n">Months</th><th class="n">Spend then</th><th class="n">ROAS then</th><th class="n">Gain</th></tr></thead><tbody>
      ${s.placements.map((p) => `<tr><td>${esc(p.placement)}${p.already_in_launch_defaults ? ' <span class="simulator-chip">off at launch</span>' : ""}</td><td class="n">${p.months_excluded}</td><td class="n">${esc(inr(p.spend))}</td><td class="n">${esc(roas(p.roas_while_excluded))}</td><td class="n">${money(p.gain)}</td></tr>`).join("")}</tbody></table></div></details>`;
    if (id === "weekdays") {
      const bm = (L.learned || L.fixed_defaults || {}).by_month;
      if (bm?.length) h += `<div class="simulator-scroll"><table class="simulator-table"><thead><tr><th>Month</th><th>Weak days</th><th class="n">Spend cut</th><th class="n">Gain</th></tr></thead><tbody>
        ${bm.map((m) => `<tr><td class="n" style="text-align:left">${esc(m.month)}</td><td>${esc((m.weak_days || []).join(", ") || "none")}</td><td class="n">${esc(inr(m.spend_cut))}</td><td class="n">${money(m.gain)}</td></tr>`).join("")}</tbody></table></div>`;
    }
    if (id === "early_read" && s.models_by_month) {
      const key = mode === "move" ? "vs_account" : "vs_breakeven";
      h += `<details class="simulator-det"><summary>The model each month</summary><div class="simulator-scroll"><table class="simulator-table"><thead><tr><th>Month</th><th>Passed its test</th><th class="n">Launches</th><th>Strongest signals</th></tr></thead><tbody>
        ${(s.models_by_month[key] || []).map((m) => `<tr><td class="n" style="text-align:left">${esc(m.month)}</td><td><span class="simulator-call ${m.usable ? "w" : "l"}"></span> ${m.usable ? "Yes" : "No"}</td><td class="n">${m.n_train ?? "–"}</td><td>${esc((m.strongest_signals || []).slice(0, 3).map((x) => x.feature).join(", "))}</td></tr>`).join("")}</tbody></table></div></details>`;
    }
    const what = s.what || s.note || "";
    drawer(SHORT[id] || s.label, `${esc(span(r.test_from, r.test_to))} ${what ? info(what) : ""}`, h, (d) => {
      const t = d.querySelector(".simulator-dh h2");
      t.insertAdjacentHTML("afterbegin", `<span class="simulator-big num ${main.gain >= 0 ? "simulator-pos" : "simulator-neg"}" style="display:block">${esc(inr(main.gain, { sign: true }))}</span>`);
    });
  }

  /* ================================================================ what drives it: the regression bench */
  /* GET /api/bench, POST /api/bench/run, /api/bench/track, /api/bench/rule. Deterministic Python, no model tokens. */
  const GROUPS = [["lever", "Levers"], ["funnel", "Funnel"], ["creative", "Creative"], ["context", "Context"]];
  const READING = {
    holds: ["Holds", "Alone and with the other drivers it points the same way, about as strongly."],
    confounded: ["Confounded", "Alone it looks different: part of what it seemed to do was really another driver."],
    masked: ["Masked", "Alone it hides; once the other drivers are held level its effect shows."],
    neither: ["Neither", "Not clear alone or together."],
  };
  const RATE = new Set(["ctr", "lpv_rate", "atc_rate", "checkout_rate", "purchase_rate", "click_to_purchase", "hook_rate", "hold_rate"]);
  const RUPEE = new Set(["cpm", "cpc", "aov", "spend"]);
  const fmtVal = (k, v) => (v == null ? "–" : RATE.has(k) ? (v * 100).toFixed(v < 0.1 ? 2 : 1) + "%" : RUPEE.has(k) ? inr(v) : (+v).toFixed(2));
  const pct0 = (v) => (v == null ? "–" : Math.round(v * 100) + "%");

  /* colours by share of R² within one result, so the drivers that matter get the six hues and the tail is "Other" grey */
  function benchColor(res) {
    const m = new Map(), sh = res.share_of_explained || {};
    [...(res.drivers || [])].sort((a, b) => (sh[b] || 0) - (sh[a] || 0)).forEach((lab, i) => m.set(lab, i < 6 ? `var(--c${i + 1})` : "var(--neutral)"));
    return (lab) => m.get(lab) || "var(--neutral)";
  }
  const unitOf = (lv) => ({ account_day: "weeks", ad_week: "ads", ad_month: "ads", adset_month: "ad sets" })[lv] || "campaigns";
  const settingsOf = (res) => ({ outcome: res.outcome_id, drivers: res.asked, level: res.level, months: res.months });
  const isTracked = (driver, outcome) => (S.bn.info?.tracked || []).some((t) => t.driver === driver && t.outcome === outcome);

  async function loadBench(force) {
    const box = root && q("#bn");
    if (!box) return;
    const B = S.bn;
    if (!B.info || force) {
      if (!B.info) box.innerHTML = `<div class="sk" style="height:120px"></div><div class="sk" style="height:300px"></div>`;
      try {
        B.info = await api("/api/bench");
      } catch (e) {
        box.innerHTML = `<div class="simulator-card"><h2 class="simulator-h2">The bench could not load</h2><p class="simulator-err">${esc(e.message)}</p></div>`;
        return;
      }
      if (!B.loaded && B.info.last && B.info.last.status === "OK") {
        const l = B.info.last;
        B.res = l; B.outcome = l.outcome_id; B.level = l.level; B.drivers = [...(l.asked || [])]; B.months = l.months || 24;
      }
      B.loaded = true;
    }
    if (root && root.isConnected) drawBench();
  }

  function drawBench() {
    const B = S.bn, I = B.info, box = q("#bn");
    box.innerHTML = `
      <div id="bn-watch"></div>
      <div id="bn-rank"></div>
      <div class="simulator-sec"><h2 class="simulator-h2">Ask a question</h2>${info("One click runs a regression on this brand's own past: which drivers go with the outcome going up or down. Deterministic code, no model, nothing sent to Meta.")}</div>
      <div class="simulator-qs" role="list">${I.presets.map((p) => `<button type="button" role="listitem" class="simulator-q ${B.preset === p.id ? "on" : ""}" data-preset="${esc(p.id)}" data-simtip="${esc(esc(p.why))}">
          <b>${esc(p.label)}</b><span class="simulator-qm"><i>${esc((I.outcomes[p.outcome] || {}).label || p.outcome)}</i><i>${esc((I.levels[p.level] || {}).label || p.level)}</i></span></button>`).join("")}</div>
      <div class="simulator-card simulator-bld" id="bn-build"></div>
      <div id="bn-res" class="simulator-root"></div>`;
    box.querySelectorAll("[data-preset]").forEach((b) => (b.onclick = () => runPreset(b.dataset.preset)));
    drawWatch();
    drawRanks();
    drawBuilder();
    if (B.res) drawBenchResult(B.res);
  }

  /* ---------------------------------------------------------------- tracked strip */
  function drawWatch() {
    const el = q("#bn-watch");
    if (!el) return;
    const w = S.bn.info.watch;
    if (!Array.isArray(w) || !w.length) { el.innerHTML = Array.isArray(w) ? "" : `<p class="simulator-err">${esc((w && w.error) || "")}</p>`; return; }
    el.innerHTML = `<div class="simulator-watch">
      <span class="simulator-lab">The agent watches ${info("Each tracked driver for the whole account: the last 7 days against the 12 weeks before. Coloured by whether that move is good for its outcome, in the direction the regression found.")}</span>
      <div class="simulator-wl">${w.map((t) => {
        const cls = t.good == null ? "" : t.good ? "good" : "bad";
        return `<div class="simulator-wt ${cls}" data-simtip="${esc(esc(t.say || "No data this week"))}" tabindex="0">
          <span class="simulator-wtn">${esc(t.label)}<small>for ${esc(((S.bn.info.outcomes[t.outcome] || {}).label || t.outcome))}</small></span>
          <b class="num">${t.change == null ? "–" : esc((t.change > 0 ? "+" : t.change < 0 ? "−" : "") + Math.abs(Math.round(t.change * 100)) + "%")}</b>
          <small class="num">${esc(fmtVal(t.driver, t.last_7))} vs ${esc(fmtVal(t.driver, t.prev_12_weeks))}</small>
          <button type="button" class="simulator-untrack" data-untrack="${esc(t.driver)}" data-outcome="${esc(t.outcome)}" aria-label="Stop tracking ${esc(t.label)}">${ICON.close}</button>
        </div>`;
      }).join("")}</div></div>`;
    el.querySelectorAll("[data-untrack]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); untrack(b.dataset.untrack, b.dataset.outcome, b); }));
  }

  /* ---------------------------------------------------------------- Meta's rankings, newest snapshot */
  const RANK_TONE = { ABOVE_AVERAGE: "var(--accent)", AVERAGE: "var(--s4)", BELOW_AVERAGE_35: "color-mix(in srgb, var(--neg) 40%, var(--s3))",
    BELOW_AVERAGE_20: "color-mix(in srgb, var(--neg) 70%, var(--s3))", BELOW_AVERAGE_10: "var(--neg)", UNKNOWN: "var(--line-2)" };
  function drawRanks() {
    const el = q("#bn-rank");
    const k = S.bn.info.rankings;
    if (!el) return;
    if (!k || k.status !== "OK") { el.innerHTML = k && k.say ? `<p class="simulator-rk-none">No Meta rankings yet ${info(k.say)}</p>` : ""; return; }
    const cols = Object.values(k.by || {});
    const roasTxt = (v) => (v == null ? "–" : UI.fmt.sym() + (+v).toFixed(2));
    el.innerHTML = `<div class="simulator-card simulator-rk">
      <div class="simulator-sec"><h2 class="simulator-h2">Meta's rankings</h2>${info("Meta ranks each ad against ads that competed for the same people: quality (feedback and the page after the click), engagement (stops, reactions, clicks) and conversion (clicks that turn into the goal). Only ads with enough impressions get a rank. Meta keeps no history, so the agent saves a snapshot every day. Bars are shares of the last 7 days' spend; each band shows its Meta ROAS.")}
        <span class="simulator-chip num">7 days to ${esc(k.snapshot)}</span><span class="simulator-chip num">${esc(NF.format(k.snapshots_held))} snapshot${k.snapshots_held === 1 ? "" : "s"} held</span></div>
      <div class="simulator-rk-cols">${cols.map((c) => `<div class="simulator-rk-col">
          <b class="simulator-rk-name">${esc(c.label)}</b>
          <div class="simulator-rk-bar" role="img" aria-label="${esc(c.bands.map((b) => b.label + " " + pct0(b.spend_share)).join(", "))}">${c.bands.map((b) => `<i style="flex:${Math.max(b.spend_share, 0.006)};background:${RANK_TONE[b.band] || "var(--line-2)"}" tabindex="0" data-simtip="${esc(`<b>${esc(b.label)}</b><br>${esc(NF.format(b.ads))} ads · ${esc(pct0(b.spend_share))} of spend<br>ROAS ${esc(roasTxt(b.roas))} · ${esc(NF.format(b.orders))} sales${b.zero_sale_ads ? `<br>${esc(NF.format(b.zero_sale_ads))} ads with no sale` : ""}`)}"></i>`).join("")}</div>
          <ul class="simulator-rk-l">${c.bands.filter((b) => b.band !== "UNKNOWN").map((b) => `<li><i style="background:${RANK_TONE[b.band]}"></i>${esc(b.label)}<b class="num">${esc(roasTxt(b.roas))}</b></li>`).join("")}</ul>
        </div>`).join("")}</div>
      ${k.flags && k.flags.length ? `<div class="simulator-rk-flags"><span class="simulator-lab">Below average ${info(k.say)}</span>
        ${k.flags.slice(0, 6).map((f) => `<div class="simulator-rk-f" data-simtip="${esc(esc("Look at: " + f.fix))}" tabindex="0">
          <span class="simulator-rk-ad">${esc(f.ad)}</span>
          <span class="simulator-rk-tags">${f.low.map((l) => `<span class="pill neg">${esc(l)} ${esc(f.bands[l] || "")}</span>`).join("")}</span>
          <span class="num">${esc(inr(f.spend_7d))}</span><span class="pill ${f.orders_7d ? "hold" : "neg"} num">${esc(NF.format(f.orders_7d))} sale${f.orders_7d === 1 ? "" : "s"}</span>
        </div>`).join("")}</div>` : ""}
    </div>`;
  }

  async function untrack(driver, outcome, btn) {
    const t = (S.bn.info.tracked || []).find((x) => x.driver === driver && x.outcome === outcome) || {};
    btn.disabled = true;
    try {
      await api("/api/bench/track", { method: "POST", body: { outcome, level: t.level || "campaign_week", drivers: [driver], months: 24, track: [driver], on: false } });
      if (window.UI && UI.toast) UI.toast(`Stopped tracking ${t.label || driver}.`);
      await loadBench(true);
    } catch (e) {
      btn.disabled = false;
      if (window.UI && UI.toast) UI.toast(e.message, "err");
    }
  }

  /* ---------------------------------------------------------------- builder: drag a metric and drivers */
  function drawBuilder() {
    const B = S.bn, I = B.info, el = q("#bn-build");
    const cat = I.catalog[B.level] || [];
    const here = new Set(cat.map((d) => d.id));
    const all = new Map();
    Object.values(I.catalog).flat().forEach((d) => all.set(d.id, d));
    const levelsLabel = (ids) => ids.map((l) => (I.levels[l] || {}).label || l).join(", ");
    const chip = (d) => {
      const avail = here.has(d.id), on = B.drivers.includes(d.id);
      const tip = esc(`<b>${esc(d.label)}</b><br>${esc(d.why)}${d.identity ? "<br>A piece of ROAS itself." : ""}${avail ? "" : `<br>Only on ${esc(levelsLabel(d.levels))}.`}`);
      return `<button type="button" class="simulator-drv ${d.identity ? "id" : ""}" data-d="${esc(d.id)}" draggable="${avail}" aria-pressed="${on}" ${avail ? "" : 'aria-disabled="true"'} data-simtip="${tip}">${esc(d.label)}</button>`;
    };
    const o = I.outcomes[B.outcome] || {};
    el.innerHTML = `
      <div class="simulator-bldtop">
        <div class="simulator-slot" id="bn-slot" data-drop="o">
          <span class="simulator-lab">Explain this ${info("Drag a metric here, or click one below.")}</span>
          <b class="simulator-slotv">${esc(o.label || B.outcome)}</b>${info(o.why || "")}
        </div>
        <div class="simulator-bldctl">
          <div class="seg simulator-seg" role="group" aria-label="Level" id="bn-level">
            ${Object.entries(I.levels).map(([k, v]) => `<button type="button" data-l="${k}" aria-pressed="${B.level === k}" data-simtip="${esc(esc(v.why))}">${esc(v.label)}</button>`).join("")}
          </div>
          <div class="seg simulator-seg" role="group" aria-label="Months" id="bn-months">
            ${[12, 24, 36].map((m) => `<button type="button" data-m="${m}" aria-pressed="${B.months === m}">${m} months</button>`).join("")}
          </div>
        </div>
      </div>
      <div class="simulator-metrics" role="group" aria-label="Metrics">
        ${Object.entries(I.outcomes).map(([k, v]) => `<button type="button" class="simulator-met" data-o="${k}" draggable="true" aria-pressed="${B.outcome === k}" data-simtip="${esc(esc(v.why))}">${esc(v.label)}</button>`).join("")}
      </div>
      <div class="simulator-tray ${B.drivers.length ? "" : "empty"}" id="bn-tray" data-drop="d">
        <span class="simulator-lab">Using these ${info("Drag drivers here, or click them below. Click one here to take it out.")}</span>
        <div class="simulator-chips">${B.drivers.map((id) => {
          const d = all.get(id) || { id, label: id, levels: [] };
          const avail = here.has(id);
          return `<button type="button" class="simulator-pick ${avail ? "" : "off"}" data-rm="${esc(id)}" aria-label="Take out ${esc(d.label)}" ${avail ? "" : `data-simtip="${esc(esc("Not at this level; only on " + levelsLabel(d.levels || []) + "."))}"`}>${esc(d.label)}${ICON.close}</button>`;
        }).join("") || `<span class="simulator-mute">Drop drivers here</span>`}</div>
      </div>
      <div class="simulator-pal" id="bn-pal">
        ${GROUPS.map(([g, lab]) => {
          const ds = [...all.values()].filter((d) => d.group === g);
          return ds.length ? `<div class="simulator-palg"><span class="simulator-lab">${lab}</span><div class="simulator-chips">${ds.map(chip).join("")}</div></div>` : "";
        }).join("")}
      </div>
      <div class="simulator-runrow">
        <div id="bn-status" class="simulator-mute">A few seconds</div>
        <button class="btn primary" type="button" id="bn-go" ${B.drivers.some((d) => here.has(d)) && !B.busy ? "" : "disabled"}>Run</button>
      </div>`;
    const changed = () => { B.preset = null; qa(".simulator-q").forEach((q) => q.classList.remove("on")); drawBuilder(); };
    el.querySelectorAll("#bn-level button").forEach((b) => (b.onclick = () => { B.level = b.dataset.l; changed(); }));
    el.querySelectorAll("#bn-months button").forEach((b) => (b.onclick = () => { B.months = +b.dataset.m; changed(); }));
    el.querySelectorAll("[data-o]").forEach((b) => (b.onclick = () => { B.outcome = b.dataset.o; changed(); }));
    el.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = () => { B.drivers = B.drivers.filter((x) => x !== b.dataset.rm); changed(); }));
    el.querySelectorAll("#bn-pal [data-d]").forEach((b) => (b.onclick = () => {
      if (b.getAttribute("aria-disabled") === "true") return;
      const id = b.dataset.d;
      B.drivers = B.drivers.includes(id) ? B.drivers.filter((x) => x !== id) : [...B.drivers, id];
      changed();
    }));
    /* drag and drop (click does the same, and is what touch screens use) */
    el.querySelectorAll("[draggable=true]").forEach((b) => b.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("text/plain", b.dataset.o ? "o:" + b.dataset.o : "d:" + b.dataset.d);
      e.dataTransfer.effectAllowed = "copy";
      el.classList.add(b.dataset.o ? "drag-o" : "drag-d");
    }));
    if (!el.__dnd) { el.__dnd = true; el.addEventListener("dragend", () => el.classList.remove("drag-o", "drag-d")); }
    el.querySelectorAll("[data-drop]").forEach((z) => {
      z.addEventListener("dragover", (e) => { e.preventDefault(); z.classList.add("over"); });
      z.addEventListener("dragleave", () => z.classList.remove("over"));
      z.addEventListener("drop", (e) => {
        e.preventDefault(); z.classList.remove("over"); el.classList.remove("drag-o", "drag-d");
        const [k, v] = (e.dataTransfer.getData("text/plain") || "").split(":");
        if (k === "o" && z.dataset.drop === "o") { B.outcome = v; changed(); }
        else if (k === "d" && z.dataset.drop === "d" && !B.drivers.includes(v)) { B.drivers = [...B.drivers, v]; changed(); }
        else if (k === "o" && z.dataset.drop === "d" && window.UI && UI.toast) UI.toast("Metrics go in Explain this.", "warn");
      });
    });
    el.querySelector("#bn-go").onclick = () => runBench({ outcome: B.outcome, drivers: B.drivers.filter((d) => here.has(d)), level: B.level, months: B.months });
  }

  function runPreset(id) {
    const B = S.bn, p = B.info.presets.find((x) => x.id === id);
    if (!p || B.busy) return;
    B.preset = id; B.outcome = p.outcome; B.level = p.level; B.drivers = [...p.drivers];
    qa(".simulator-q").forEach((q) => q.classList.toggle("on", q.dataset.preset === id));
    drawBuilder();
    runBench({ preset: id, months: B.months });
  }

  async function runBench(body) {
    const B = S.bn;
    if (B.busy) return;
    B.busy = true;
    const go = q("#bn-go");
    if (go) go.disabled = true;
    const stop = progress(q("#bn-status"), "Running the regression", 6);
    const res = q("#bn-res");
    if (res) { res.style.opacity = B.res ? ".5" : ""; if (!B.res) res.innerHTML = `<div class="sk" style="height:160px"></div><div class="sk" style="height:260px"></div>`; }
    try {
      const r = await api("/api/bench/run", { method: "POST", body });
      const s = stop();
      B.res = r;
      if (root.isConnected) {
        drawBenchResult(r);
        q("#bn-status").innerHTML = r.status === "OK" ? `<span class="simulator-calm">${ICON.check}${s < 1.5 ? "Done" : `Done in ${s.toFixed(0)} s`}</span>` : `<span class="simulator-err">${esc(r.status)}</span>`;
        q("#bn-res").scrollIntoView({ behavior: reduced() ? "auto" : "smooth", block: "start" });
      }
    } catch (e) {
      stop();
      if (root.isConnected) { q("#bn-status").innerHTML = `<span class="simulator-err">${esc(e.message)}</span>`; if (!B.res && res) res.innerHTML = ""; }
    } finally {
      B.busy = false;
      if (root.isConnected) { const g = q("#bn-go"); if (g) g.disabled = !S.bn.drivers.length; const rr = q("#bn-res"); if (rr) rr.style.opacity = ""; }
    }
  }

  /* ---------------------------------------------------------------- result */
  function ring(v, label, help, kind) {
    const val = v == null ? null : +v;
    const fill = val == null ? 0 : Math.max(0, Math.min(1, val)) * 100;
    return `<figure class="simulator-ring ${kind || ""}" aria-label="${esc(label)} ${val == null ? "not measured" : pct0(val)}">
      <svg viewBox="0 0 42 42" aria-hidden="true"><circle class="trk" r="15.9" cx="21" cy="21"/><circle class="val" r="15.9" cx="21" cy="21" pathLength="100" stroke-dasharray="${fill.toFixed(1)} 100"/></svg>
      <figcaption><b class="num">${val == null ? "–" : esc((val < 0 ? "−" : "") + Math.round(Math.abs(val) * 100) + "%")}</b></figcaption>
      <span class="simulator-ringl">${esc(label)} ${info(help)}</span></figure>`;
  }

  function drawBenchResult(r) {
    const el = q("#bn-res");
    if (!el) return;
    if (r.status !== "OK") {
      el.innerHTML = `<div class="simulator-card"><h3 class="simulator-h3">This question did not run</h3><p class="simulator-err">${esc(r.status || "No result")}</p></div>`;
      return;
    }
    const col = benchColor(r), log = r.scale === "log", good_up = r.outcome_id !== "cpa";
    const ratio = r.r2 > 0 && r.r2_holdout != null ? r.r2_holdout / r.r2 : null;
    const hk = ratio == null ? "" : ratio >= 0.7 ? "good" : ratio >= 0.4 ? "mid" : "bad";
    const hw = ratio == null ? "" : ratio >= 0.7 ? "Holds up" : ratio >= 0.4 ? "Partly holds" : "Does not hold";
    const shares = Object.entries(r.share_of_explained || {}).sort((a, b) => b[1] - a[1]);
    /* effect chart */
    const effOf = (m) => (log ? [m.times, m.times_lo90, m.times_hi90] : [m.change, m.change_lo90, m.change_hi90]);
    const T = (v) => (log ? Math.log(Math.max(v, 1e-6)) : v);
    const ext = Math.max(1e-6, ...r.multiple.flatMap((m) => effOf(m).filter((v) => v != null).map((v) => Math.abs(T(v))))) * 1.08;
    const P = (v) => (50 + 50 * T(v) / ext).toFixed(2);
    const effTxt = (v) => (v == null ? "–" : log ? "×" + (+v).toFixed(2) : inr(v, { sign: true }));
    const tracked = (d) => isTracked(d, r.outcome_id);
    el.innerHTML = `
      <div class="simulator-card simulator-fit">
        <div class="simulator-rings">
          ${ring(r.r2, "R²", "Share of the ups and downs in " + r.outcome_label.toLowerCase() + " that these drivers explain, on the weeks it was fitted on.")}
          ${ring(r.r2_adj, "Adjusted", "R² with a small charge for each extra driver, so adding drivers cannot make it look better by itself.")}
          ${ring(r.r2_holdout, "Unseen data", "Fitted without some " + unitOf(r.level) + ", then scored on them. This is the honest one: it shows how much holds up on data the model never saw.", "hold " + hk)}
        </div>
        <div class="simulator-fith">
          ${hw ? `<span class="pill ${hk === "good" ? "pos" : hk === "mid" ? "warn" : "neg"}">${hk === "good" ? ICON.up : ICON.bang}${hw} on unseen ${unitOf(r.level)}</span>` : ""}
          <div class="simulator-chips">
            ${r.headline ? `<span class="simulator-lab">Reading ${info(r.headline)}</span>` : ""}
            <span class="simulator-chip">${esc(r.outcome_label)}</span><span class="simulator-chip">${esc(r.level_label)}</span>
            <span class="simulator-chip num">${esc(NF.format(r.rows || 0))} rows</span>
            ${r.period && r.period.from ? `<span class="simulator-chip num">${esc(span(r.period.from, r.period.to))}</span>` : ""}
            ${r.subset ? `<span class="simulator-chip" data-simtip="${esc(esc(r.subset.why))}">Video ads only · ${esc(pct0(r.subset.spend_share))} of spend</span>` : ""}
            ${info("Patterns in this brand's past, weighted by spend, with 90% ranges from resampling whole " + unitOf(r.level) + ". Not proof of cause: test a strong driver before it becomes a rule.")}
          </div>
        </div>
      </div>
      ${r.identity && r.identity.flag ? `<div class="simulator-ident" role="note">${ICON.bang}<div><b>R² is 1 by arithmetic</b></div>${info("ROAS split by funnel step, so R² is 1 by arithmetic. Read the shares as which step moves ROAS most, not as cause. " + (r.identity.note || ""))}</div>` : ""}
      <div class="simulator-card">
        <div class="simulator-sec"><h3 class="simulator-h3">Share of what it explains</h3>${info("Each driver's slice of R² (Shapley share): how much of what the model explains comes from it. Adds to 100%.")}</div>
        <div class="simulator-share" role="img" aria-label="${esc(shares.map(([k, v]) => `${k} ${pct0(v)}`).join(", "))}">
          ${shares.map(([k, v]) => `<i style="flex:${Math.max(v, 0.004)};background:${col(k)}" tabindex="0" data-simtip="${esc(`<b>${esc(pct0(v))}</b> ${esc(k)}`)}"></i>`).join("")}
        </div>
        <ul class="simulator-sharel">${shares.map(([k, v]) => `<li><i style="background:${col(k)}"></i>${esc(k)}<b class="num">${esc(pct0(v))}</b></li>`).join("")}</ul>
      </div>
      <div class="simulator-card">
        <div class="simulator-row" style="align-items:center">
          <div class="simulator-sec"><h3 class="simulator-h3">Effect of each driver</h3>${info(C((log ? "Times the outcome changes per step of the driver (per doubling, or the step named), others held level. ×1 means no effect. " : "Rupees of gross profit per step of the driver, others held level. ₹0 means no effect. ") + "The line is the 90% range. Solid: firm (passes the false-discovery bar). Hollow: not firm. Teal helps the goal, rose hurts it" + (good_up ? "." : " (cost per sale: lower is better).")))}</div>
          <div class="simulator-keys"><span><i class="k-firm"></i>Firm</span><span><i class="k-soft"></i>Not firm</span><span><i class="k-help"></i>Helps</span><span><i class="k-hurt"></i>Hurts</span></div>
        </div>
        <div class="simulator-eff" role="list">
          <div class="simulator-effax" aria-hidden="true"><span></span><span class="simulator-effaxt"><span class="simulator-effz" style="left:${P(log ? 1 : 0)}%">${log ? "×1" : esc(C("₹0"))}</span></span><span></span><span></span></div>
          ${r.multiple.map((m) => {
            const [e, lo, hi] = effOf(m);
            if (e == null) return "";
            const up = log ? e > 1 : e > 0, helps = up === good_up;
            const rd = READING[m.alone_vs_together] || null;
            const alone = m.single_times != null ? (log ? "×" + (+m.single_times).toFixed(2) : inr(m.single_times, { sign: true })) : "–";
            const tip = esc(`<b>${esc(effTxt(e))}</b> ${esc(m.per)}<br>90% range ${esc(effTxt(lo))} to ${esc(effTxt(hi))}<br>Alone ${esc(alone)}${m.vif != null ? `, overlap with others (VIF) ${esc((+m.vif).toFixed(1))}` : ""}`);
            return `<div class="simulator-er ${m.firm ? "firm" : "soft"} ${helps ? "help" : "hurt"}" role="listitem">
              <span class="simulator-ern"><i style="background:${col(m.driver)}"></i><span>${esc(String(m.term).replace("=", ": "))}<small>${esc(m.per)}</small></span></span>
              <span class="simulator-ert" tabindex="0" data-simtip="${tip}">
                <span class="simulator-erz" style="left:${P(log ? 1 : 0)}%"></span>
                ${lo != null && hi != null ? `<span class="simulator-err90" style="left:${Math.min(P(lo), P(hi))}%;width:${Math.max(0.6, Math.abs(P(hi) - P(lo))).toFixed(2)}%"></span>` : ""}
                <span class="simulator-erd" style="left:${P(e)}%"></span>
              </span>
              <b class="num simulator-erv ${helps ? "simulator-pos" : "simulator-neg"}">${esc(effTxt(e))}</b>
              ${rd ? `<span class="simulator-rd ${esc(m.alone_vs_together)}" tabindex="0" data-simtip="${esc(esc(rd[1]))}">${rd[0]}</span>` : "<span></span>"}
            </div>`;
          }).join("")}
        </div>
        ${(r.dropped || []).length ? `<div class="simulator-chips simulator-dropped"><span class="simulator-lab">Left out</span>${r.dropped.map((d) => `<span class="simulator-chip simulator-off" data-simtip="${esc(esc(d.why))}" tabindex="0">${esc(d.label)}: ${esc(d.why)}</span>`).join("")}</div>` : ""}
      </div>
      ${(r.focus || []).length ? `<div class="simulator-card">
        <div class="simulator-sec"><h3 class="simulator-h3">Focus on</h3>${info("Firm drivers, the largest share first. Track one and the agent watches it every day; make it a rule and the agent follows your sentence, with this regression as the evidence.")}</div>
        <div class="simulator-focus">${r.focus.map((f) => `<div class="simulator-fr">
            <span class="simulator-frs" style="background:${col(f.label)}"></span>
            <div class="simulator-frt"><p><b>${esc(f.label || f.driver)}</b> ${info(f.say || "")}</p>
              <div class="simulator-chips"><span class="simulator-chip num">${esc(pct0(f.share))} of R²</span>${f.lever ? `<span class="simulator-chip simulator-tint" style="--t:var(--c1)">A lever you move</span>` : ""}
                ${READING[f.reading] ? `<span class="simulator-rd ${esc(f.reading)}" tabindex="0" data-simtip="${esc(esc(READING[f.reading][1]))}">${READING[f.reading][0]}</span>` : ""}</div></div>
            <div class="simulator-fra">
              <button type="button" class="btn line sm simulator-trackb" data-track="${esc(f.driver)}" aria-pressed="${tracked(f.driver)}">${tracked(f.driver) ? ICON.check + "Tracked" : "Track"}</button>
              <button type="button" class="btn text sm" data-rule="${esc(f.driver)}">Make a rule</button>
            </div>
          </div>`).join("")}</div>
      </div>` : ""}`;
    el.querySelectorAll("[data-track]").forEach((b) => (b.onclick = () => trackDriver(r, b.dataset.track, b)));
    el.querySelectorAll("[data-rule]").forEach((b) => (b.onclick = () => makeRule(r, b.dataset.rule)));
  }

  async function trackDriver(r, driver, btn) {
    const on = btn.getAttribute("aria-pressed") !== "true";
    btn.disabled = true;
    try {
      const out = await api("/api/bench/track", { method: "POST", body: { ...settingsOf(r), track: [driver], on } });
      S.bn.info.tracked = out.tracked || S.bn.info.tracked;
      btn.setAttribute("aria-pressed", String(on));
      btn.innerHTML = on ? ICON.check + "Tracked" : "Track";
      const f = (r.focus || []).find((x) => x.driver === driver);
      if (window.UI && UI.toast) UI.toast(on ? `Tracked. The agent watches ${f ? f.label : driver} every day.` : `Stopped tracking ${f ? f.label : driver}.`);
      try { const fresh = await api("/api/bench"); S.bn.info = { ...S.bn.info, tracked: fresh.tracked, watch: fresh.watch }; drawWatch(); } catch (e) { /* the strip catches up next visit */ }
    } catch (e) {
      if (window.UI && UI.toast) UI.toast(e.message, "err");
    } finally { btn.disabled = false; }
  }

  function makeRule(r, driver) {
    const f = (r.focus || []).find((x) => x.driver === driver) || {};
    const send = async (text) => {
      await api("/api/bench/rule", { method: "POST", body: { ...settingsOf(r), driver, text } });
      if (window.UI && UI.toast) UI.toast("Added as your rule");
    };
    if (!(window.UI && UI.modal)) {
      const text = prompt("Your rule, in your own words", f.say || "");
      if (text && text.trim()) send(text.trim()).catch((e) => UI.toast && UI.toast(e.message, "err"));
      return;
    }
    let ta = null;
    UI.modal({
      title: "Make it a rule",
      body(el) {
        el.innerHTML = `<div class="simulator-rule">
          <label class="simulator-lab" for="bn-rule-t">Your rule, in your own words</label>
          <textarea id="bn-rule-t" class="field simulator-ta" rows="3"></textarea>
          <p class="simulator-mute">The agent follows it, with this regression as the evidence (${esc(r.level_label.toLowerCase())}, ${esc(span(r.period.from, r.period.to))}, R² ${esc(pct0(r.r2))}, unseen weeks ${esc(pct0(r.r2_holdout))}).</p></div>`;
        ta = el.querySelector("textarea");
        ta.value = f.say || "";
      },
      actions: [
        { label: "Cancel", kind: "text" },
        { label: "Add rule", kind: "primary", onClick: async () => {
          const text = (ta && ta.value || "").trim();
          if (!text) { if (UI.toast) UI.toast("Write the rule in one sentence first.", "warn"); return false; }
          await send(text);
          return true;
        } },
      ],
    });
  }

  /* ================================================================ register */
  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: ID,
    label: "Simulator",
    icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1"/><path d="M3 4.5v4h4"/><path d="M12 7.5V12l3 2"/></svg>',
    render,
    keywords: "vector map creative similarity what-if live forecast upload optimize proposed campaign response curve rules replay drivers regression",
    about: "Dual-space creative vector map (semantic and performance similarity), live campaign/ad-set/ad trajectory forecasts, pre-launch upload simulator (with vs without account optimizations), agent-proposed campaign forecasts vs account baseline, and historical rule replay. Nothing here talks to Meta.",
  });
})();
