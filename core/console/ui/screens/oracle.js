/* Oracle (#oracle): the forecast engine that checks itself (docs/prds/19-PRD-ORACLE.md, section 9).
   Six tabs: Live campaigns, New creative, Concepts, Accuracy, Early signals (PRD 22), How it works.
   Reads GET /api/desk/oracle/live | ads | options | accuracy | concepts | coldstart | early-signals and POST scenario | creative |
   concepts/generate | retrain (owner). Every number on the page comes from those answers; nothing here publishes,
   launches or spends. Styles: screens/oracle.css (prefix or-). Green and red only for money up or down. */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, s, fmt } = UI;
  const ID = "oracle";
  const ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17"/><path d="M12 3.5c2.6 2.4 3.8 5.2 3.8 8.5s-1.2 6.1-3.8 8.5c-2.6-2.4-3.8-5.2-3.8-8.5s1.2-6.1 3.8-8.5z"/></svg>';
  const ABOUT = {
    title: "Oracle",
    body: "Forecasts for every live campaign with an honest range, what-ifs for budget and placements, new creatives before launch, new concepts, and a record of how close past forecasts came. Nothing here publishes or spends.",
  };
  const TABS = [
    { value: "live", label: "Live campaigns" },
    { value: "creative", label: "New creative" },
    { value: "concepts", label: "Concepts" },
    { value: "accuracy", label: "Accuracy" },
    { value: "early", label: "Early signals" },
    { value: "how", label: "How it works" },
  ];
  const LEVEL = { campaign: "Campaigns", adset: "Ad sets", ad: "Ads" };
  const LEVEL_ONE = { campaign: "campaign", adset: "ad set", ad: "ad" };
  const KIND = { placement: "Placements", age: "Age bands", gender: "Gender" };
  const MINUS = "−";

  /* ---------------------------------------------------------------- small formatters (no em dashes, "n/a" for gaps) */
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const money = (v) => (ok(v) ? fmt.inr(v) : "n/a");
  const moneyFull = (v) => (ok(v) ? fmt.inrFull(v) : "n/a");
  const rx = (v) => (ok(v) ? (+v).toFixed(2) + "×" : "n/a");
  const pct = (v) => (ok(v) ? Math.round(+v * 100) + "%" : "n/a");
  const pct1 = (v) => (ok(v) ? (Math.round(+v * 1000) / 10).toString() + "%" : "n/a");
  const signPct = (v) => (ok(v) ? (+v > 0 ? "+" : +v < 0 ? MINUS : "") + Math.abs(Math.round(+v)) + "%" : "n/a");
  const day = (iso) => (iso ? fmt.date(iso) : "n/a");
  const dayY = (iso) => (iso ? fmt.date(iso, { year: true }) : "n/a");
  const span = (a, b) => (a && b ? `${day(a)} to ${dayY(b)}` : "n/a");
  const pl = (v, full) => (ok(v) ? h("span", { class: +v >= 0 ? "or-pos" : "or-neg" }, (full ? fmt.inrFull : fmt.inr)(v, { sign: true }))
    : h("span", { class: "or-muted" }, "n/a"));
  const plText = (v) => (ok(v) ? fmt.inr(v, { sign: true }) : "n/a");
  const rng = (a, b, f) => (ok(a) && ok(b) ? `${f(a)} to ${f(b)}` : "n/a");
  const pretty = (k) => {
    const t = String(k || "").replace(/_/g, " ").replace(/\s+/g, " ").trim();
    return t ? t.charAt(0).toUpperCase() + t.slice(1) : "n/a";
  };
  const bias = (v) => (!ok(v) ? "n/a" : Math.abs(+v) < 0.01 ? "About right" : `Too ${+v < 0 ? "low" : "high"} by ${pct(Math.abs(+v))}`);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private window */ } },
  };

  /* ---------------------------------------------------------------- state */
  let ROOT = null, CTX = null, STAGE = null, GEN = 0;
  const S = {
    tab: store.get("aib-oracle-tab") || "live",
    range: { preset: 14, from: null, to: null },
    live: null,
    camp: {},            // campaign id -> {open, mult, ex: {placement:Set, age:Set, gender:Set}, scen, ads, opts, seq, busy, ...}
    acc: null, retrain: { busy: false, started: 0, timer: 0 },
    concepts: null, gen: {},            // concept id -> {busy, kind, res, err}
    cr: { campaign: "", budget: "", from: "", to: "", files: [], describe: { format: "single_image", text: "" }, ex: { placement: new Set(), age: new Set(), gender: new Set() }, opts: null, busy: false, res: null, err: null },
    cold: undefined,
    es: null,            // early signals: {segment, target, window, horizon, data, sort}
  };
  const api = (p, o) => ((CTX && CTX.api) || UI.api)(p, o);

  function hiddenView(el, d) {
    K.emptyState(el, { art: "calm", title: "Hidden for your role", hint: (d && d.why) || "The owner keeps these numbers private." });
  }
  function failView(el, title, e, retry) {
    K.emptyState(el, { art: "plug", title, hint: (e && e.message) || String(e || ""), action: retry ? { label: "Try again", onClick: retry } : null });
  }
  const callout = (...kids) => h("div", { class: "or-callout" }, ...kids);
  const note = (text) => (text ? h("p", { class: "or-note" }, text) : null);
  function stats(items) {
    return h("div", { class: "or-stats" }, items.filter(Boolean).map((it) => {
      const lbl = h("span", { class: "or-stat-l" }, it.label);
      if (it.help) K.tip(lbl, it.help);
      return h("div", { class: "or-stat" }, lbl, h("b", { class: "num" }, it.value), it.sub ? h("small", null, it.sub) : null);
    }));
  }
  const badge = (text, cls) => h("span", { class: ["or-badge", cls] }, text);
  const verdictBadge = (v) => badge(v || "n/a", { Keep: "or-v-keep", Watch: "or-v-watch", Cut: "or-v-cut" }[v] || "or-v-watch");
  function thumb(adId, label) {
    const fb = () => h("span", { class: "or-thumb or-thumb-fb" }, (label || "Ad").slice(0, 3).toUpperCase());
    if (!adId || !/^\d+$/.test(String(adId))) return fb();
    const img = h("img", { class: "or-thumb", loading: "lazy", alt: label || "Ad", src: `/api/desk/creative/thumb?id=${encodeURIComponent(adId)}` });
    img.addEventListener("error", () => img.replaceWith(fb()));
    return img;
  }

  /* ---------------------------------------------------------------- the forecast chart: history, then the forecast band */
  function bandChart(el, { history, revenue, p10, p90, days, start, asOf, be, dailySpend, base }) {
    const box = h("div", { class: "or-chart" });
    el.replaceChildren(box);
    const hr = (history && history.revenue) || [], hs = (history && history.spend) || [];
    const n = hr.length;
    const H = 220, mt = 14, mb = 26, mr = 12;
    const hDays = hr.map((_, i) => UI.dates.add(asOf, i - n + 1));
    const fDays = [];
    for (let i = 0; i < (days || 0); i++) fDays.push(UI.dates.add(start, i));
    const d50 = ok(revenue) && days ? revenue / days : null, d10 = ok(p10) && days ? p10 / days : null, d90 = ok(p90) && days ? p90 / days : null;
    const dBase = base && ok(base.revenue) && days ? base.revenue / days : null;
    const beDay = ok(be) && ok(dailySpend) ? be * dailySpend : null;
    const avg7 = hr.map((_, i) => { const a = hr.slice(Math.max(0, i - 6), i + 1); return a.reduce((x, y) => x + (+y || 0), 0) / a.length; });
    const all = [...hr, d90, beDay, d50, dBase].filter(ok).map(Number);
    const draw = () => {
      box.replaceChildren();
      const W = Math.max(320, box.clientWidth || 640);
      const tk = UI.charts.ticks(0, Math.max(1, ...all), 4);
      const lo = tk[0], hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => money(v).length)) * 6.9 + 12;
      const N = n + fDays.length + (fDays.length && n ? 1 : 0);
      const step = (W - ml - mr) / Math.max(1, N);
      const X = (i) => ml + i * step + step / 2;
      const Y = (v) => mt + (1 - (v - lo) / (hi - lo || 1)) * (H - mt - mb);
      const f0 = n + (fDays.length && n ? 1 : 0);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", class: "or-svg",
        "aria-label": `Daily revenue for the last ${n} days, then the forecast for ${fDays.length} days with its range` });
      const ax = s("g", { class: "or-ax" });
      for (const v of tk) {
        svg.append(s("line", { class: "or-grid", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v) }));
        ax.append(s("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, money(v)));
      }
      if (fDays.length) svg.append(s("rect", { class: "or-fzone", x: ml + f0 * step, y: mt, width: fDays.length * step, height: H - mt - mb }));
      const bw = Math.max(1, Math.min(14, step - 2));
      hr.forEach((v, i) => {
        if (!ok(v) || +v <= 0) return;
        svg.append(s("rect", { class: "or-col", x: X(i) - bw / 2, y: Y(+v), width: bw, height: Math.max(1, Y(0) - Y(+v)), rx: Math.min(2, bw / 2) }));
      });
      if (n > 1) svg.append(s("path", { class: "or-ln", d: avg7.map((v, i) => (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(v).toFixed(1)).join("") }));
      if (fDays.length) {
        const xa = ml + f0 * step, xb = ml + (f0 + fDays.length) * step;
        if (ok(d10) && ok(d90)) svg.append(s("rect", { class: "or-band", x: xa, y: Y(d90), width: xb - xa, height: Math.max(1, Y(d10) - Y(d90)) }));
        if (ok(dBase) && Math.abs(dBase - d50) > 0.5) svg.append(s("line", { class: "or-base", x1: xa, x2: xb, y1: Y(dBase), y2: Y(dBase) }));
        if (ok(d50)) svg.append(s("line", { class: "or-p50", x1: xa, x2: xb, y1: Y(d50), y2: Y(d50) }));
        if (ok(beDay)) {
          svg.append(s("line", { class: "or-be", x1: xa, x2: xb, y1: Y(beDay), y2: Y(beDay) }));
          svg.append(s("text", { class: "or-be-l", x: xb - 4, y: Y(beDay) - 6, "text-anchor": "end" }, "Break-even"));
        }
        svg.append(s("text", { class: "or-zone-l", x: xa + 6, y: mt + 12 }, "Forecast"));
      }
      // x labels: first and last history day, first and last forecast day
      const lab = (i, t, anchor) => ax.append(s("text", { x: X(i), y: H - 8, "text-anchor": anchor }, t));
      if (n) { lab(0, day(hDays[0]), "start"); lab(n - 1, day(hDays[n - 1]), fDays.length ? "middle" : "end"); }
      if (fDays.length) lab(f0 + fDays.length - 1, day(fDays[fDays.length - 1]), "end");
      svg.append(ax);
      const hit = s("rect", { x: ml, y: 0, width: W - ml - mr, height: H, fill: "transparent" });
      const hair = s("line", { class: "or-hair", y1: mt, y2: H - mb, style: "display:none" });
      svg.append(hair, hit);
      hit.addEventListener("pointermove", (e) => {
        const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * (W / r.width);
        const i = Math.max(0, Math.min(N - 1, Math.floor((px - ml) / step)));
        hair.setAttribute("x1", X(i)); hair.setAttribute("x2", X(i)); hair.style.display = "";
        let head, rows;
        if (i < n) {
          head = dayY(hDays[i]);
          rows = [{ value: moneyFull(hr[i]), name: "revenue", color: "var(--s4)" }, { value: moneyFull(hs[i]), name: "spend" },
            { value: moneyFull(avg7[i]), name: "7-day average revenue", color: "var(--text)", rule: true }];
        } else if (i >= f0) {
          head = `${dayY(fDays[i - f0])} (forecast)`;
          rows = [{ value: moneyFull(d50), name: "revenue a day, middle", color: "var(--text)", rule: true },
            { value: rng(d10, d90, moneyFull), name: "likely range", color: "var(--accent-soft)" },
            ok(beDay) ? { value: moneyFull(beDay), name: "break-even revenue a day", rule: true } : null,
            ok(dBase) && Math.abs(dBase - d50) > 0.5 ? { value: moneyFull(dBase), name: "at today's budget", rule: true } : null].filter(Boolean);
        } else { hair.style.display = "none"; UI.tip.hide(); return; }
        UI.tip.show(UI.tip.rows(head, rows), e.clientX, e.clientY);
      });
      hit.addEventListener("pointerleave", () => { hair.style.display = "none"; UI.tip.hide(); });
      box.append(svg);
    };
    draw();
    if (window.ResizeObserver) { let w0 = box.clientWidth; new ResizeObserver(() => { if (Math.abs(box.clientWidth - w0) > 4) { w0 = box.clientWidth; draw(); } }).observe(box); }
    const legend = h("div", { class: "or-legend" },
      h("span", null, h("i", { class: "or-k-col" }), "Revenue each day"),
      h("span", null, h("i", { class: "or-k-ln" }), "7-day average"),
      h("span", null, h("i", { class: "or-k-p50" }), "Forecast, middle"),
      h("span", null, h("i", { class: "or-k-band" }), "Likely range (1 in 10 lower, 1 in 10 higher)"),
      ok(beDay) ? h("span", null, h("i", { class: "or-k-be" }), "Break-even") : null,
      ok(dBase) && Math.abs(dBase - d50) > 0.5 ? h("span", null, h("i", { class: "or-k-base" }), "At today's budget") : null);
    el.append(legend);
  }

  /* ---------------------------------------------------------------- lines over time (Accuracy tab), with a cap for wild weeks */
  function timeChart(el, pts, { shadeFrom, shadeLabel } = {}) {
    const box = h("div", { class: "or-chart" });
    el.replaceChildren(box);
    const P = pts.filter((p) => p && p.date);
    if (P.length < 2) { box.append(note("Not enough weeks to draw yet.")); return; }
    const ora = P.map((p) => (ok(p.wape) ? +p.wape : null)), nai = P.map((p) => (ok(p.naive) ? +p.naive : null));
    const vals = [...ora, ...nai].filter(ok).sort((a, b) => a - b);
    const q90 = vals[Math.floor(vals.length * 0.9)] || 1;
    const cap = Math.max(...ora.filter(ok), q90) * 1.1;
    const clipped = vals.some((v) => v > cap);
    const draw = () => {
      box.replaceChildren();
      const W = Math.max(320, box.clientWidth || 640), H = 230, mt = 16, mb = 26, mr = 12;
      const tk = UI.charts.ticks(0, cap, 4);
      const hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => pct(v).length)) * 6.9 + 12;
      const X = (i) => ml + (i / (P.length - 1)) * (W - ml - mr);
      const Y = (v) => mt + (1 - Math.min(v, hi) / (hi || 1)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", class: "or-svg",
        "aria-label": "Forecast error each week compared with the simple guess" });
      const si = shadeFrom ? P.findIndex((p) => p.split === shadeFrom) : -1;
      if (si >= 0) {
        const xa = si ? (X(si - 1) + X(si)) / 2 : ml;
        svg.append(s("rect", { class: "or-fzone", x: xa, y: mt, width: W - mr - xa, height: H - mt - mb }));
        if (shadeLabel) svg.append(s("text", { class: "or-zone-l", x: xa + 6, y: mt + 12 }, shadeLabel));
      }
      const ax = s("g", { class: "or-ax" });
      for (const v of tk) {
        svg.append(s("line", { class: "or-grid", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v) }));
        ax.append(s("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, pct(v)));
      }
      const every = Math.max(1, Math.ceil(P.length / Math.max(2, Math.floor((W - ml - mr) / 90))));
      P.forEach((p, i) => {
        if (i % every && i !== P.length - 1) return;
        if (i !== P.length - 1 && P.length - 1 - i < every * 0.6) return;
        ax.append(s("text", { x: X(i), y: H - 8, "text-anchor": i === 0 ? "start" : i === P.length - 1 ? "end" : "middle" }, day(p.date)));
      });
      svg.append(ax);
      const path = (arr, cls) => {
        const d = arr.map((v, i) => (ok(v) ? `${i && ok(arr[i - 1]) ? "L" : "M"}${X(i).toFixed(1)} ${Y(v).toFixed(1)}` : "")).join("");
        svg.append(s("path", { class: cls, d }));
        arr.forEach((v, i) => { if (ok(v) && v > hi) svg.append(s("path", { class: "or-clip", d: `M${X(i) - 4} ${mt + 6}L${X(i)} ${mt - 1}L${X(i) + 4} ${mt + 6}Z` })); });
      };
      path(nai, "or-ln-2");
      path(ora, "or-ln");
      const hair = s("line", { class: "or-hair", y1: mt, y2: H - mb, style: "display:none" });
      const hit = s("rect", { x: ml - 6, y: 0, width: W - ml - mr + 12, height: H, fill: "transparent" });
      svg.append(hair, hit);
      hit.addEventListener("pointermove", (e) => {
        const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * (W / r.width);
        const i = Math.max(0, Math.min(P.length - 1, Math.round(((px - ml) / (W - ml - mr)) * (P.length - 1))));
        hair.setAttribute("x1", X(i)); hair.setAttribute("x2", X(i)); hair.style.display = "";
        UI.tip.show(UI.tip.rows(`Week of ${dayY(P[i].date)} (${P[i].split === "holdout" ? "holdout" : "validation"})`, [
          { value: pct(ora[i]), name: "Oracle off by", color: "var(--text)", rule: true },
          { value: pct(nai[i]), name: "last 4 weeks' ROAS off by", color: "var(--s4)", rule: true }]), e.clientX, e.clientY);
      });
      hit.addEventListener("pointerleave", () => { hair.style.display = "none"; UI.tip.hide(); });
      box.append(svg);
    };
    draw();
    if (window.ResizeObserver) { let w0 = box.clientWidth; new ResizeObserver(() => { if (Math.abs(box.clientWidth - w0) > 4) { w0 = box.clientWidth; draw(); } }).observe(box); }
    el.append(h("div", { class: "or-legend" },
      h("span", null, h("i", { class: "or-k-ln" }), "Oracle"),
      h("span", null, h("i", { class: "or-k-ln2" }), "Simple guess (last 4 weeks' ROAS)"),
      shadeLabel ? h("span", null, h("i", { class: "or-k-zone" }), shadeLabel) : null,
      clipped ? h("span", null, h("i", { class: "or-k-clip" }), "Off the top of the chart (hover for the number)") : null));
  }

  /* ================================================================ TAB 1: LIVE CAMPAIGNS */
  function rangeQs() {
    const r = S.range;
    return r.from && r.to ? `from=${encodeURIComponent(r.from)}&to=${encodeURIComponent(r.to)}` : "";
  }
  function firstDay() { return S.live && S.live.as_of ? UI.dates.add(S.live.as_of, 1) : null; }
  function setPreset(n) {
    const f = firstDay();
    S.range = { preset: n, from: f, to: f ? UI.dates.add(f, n - 1) : null };
  }
  function campState(id) {
    return S.camp[id] || (S.camp[id] = { open: false, mult: 1, ex: { placement: new Set(), age: new Set(), gender: new Set() }, scen: null, ads: null, opts: null, seq: 0, busy: false, showAll: {} });
  }
  const exBody = (ex) => ({ placement: [...ex.placement], age: [...ex.age], gender: [...ex.gender] });
  const exCount = (ex) => ex.placement.size + ex.age.size + ex.gender.size;

  async function loadLive() {
    const qs = rangeQs();
    return api(`/api/desk/oracle/live?level=campaign${qs ? "&" + qs : ""}`, { fresh: true });
  }

  async function mountLive(stage, gen) {
    if (!S.live) K.skeleton(stage, "dashboard");
    let d;
    try { d = await loadLive(); } catch (e) { if (gen === GEN) failView(stage, "Could not load the forecasts", e, () => mount()); return; }
    if (gen !== GEN) return;
    if (d && d.hidden) { hiddenView(stage, d); return; }
    if (!d || !d.ok) { K.emptyState(stage, { art: "chart", title: "No forecasts yet", hint: (d && (d.reason || d.error)) || "The Oracle needs ad data first." }); return; }
    const first = !S.live;
    S.live = d;
    if (first && !S.range.from) S.range = { preset: S.range.preset, from: d.start, to: d.end };
    for (const id of Object.keys(S.camp)) { const c = S.camp[id]; c.scen = null; c.ads = null; }
    drawLive(stage);
    for (const r of d.rows || []) {
      const c = S.camp[r.id];
      if (c && c.open) openCampaign(r.id, true);
    }
  }

  function rowView(r) { const c = S.camp[r.id]; return (c && c.scen && c.scen.scenario) || r; }

  function totalsFrom(d) {
    const changed = (d.rows || []).some((r) => { const c = S.camp[r.id]; return c && c.scen && c.scen.scenario && Math.abs((c.mult || 1) - 1) > 1e-9; });
    if (!changed) return { ...d.totals, changed: false };
    let sp = 0, rv = 0, gp = 0;
    for (const r of d.rows || []) { const v = rowView(r); sp += +v.spend || 0; rv += +v.revenue || 0; gp += +v.gross_profit || 0; }
    return { spend: sp, revenue: rv, roas: sp ? rv / sp : null, gross_profit: gp, poas: sp && ok(d.margin) ? (rv * d.margin) / sp : null, changed: true };
  }

  function liveHeader(d) {
    const t = totalsFrom(d);
    const be = d.breakeven_roas;
    const sub = t.changed ? "with your budget what-ifs" : `${d.days} days, ${span(d.start, d.end)}`;
    return K.takeaway({
      id: "oracle-live", editable: false,
      numbers: [
        { id: "or-spend", label: "Forecast spend", value: money(t.spend), sub },
        { id: "or-rev", label: "Forecast revenue", value: money(t.revenue), sub: "Meta's reported sales" },
        { id: "or-roas", label: "ROAS", value: rx(t.roas), sub: ok(be) ? `break-even ${rx(be)}` : null },
        { id: "or-gp", label: "Gross profit after ads", value: pl(t.gross_profit), sub: "revenue x margin, minus spend" },
        { id: "or-poas", label: "POAS", value: rx(t.poas), sub: "1.00× means you break even" },
      ],
      verdict: ok(t.roas) && ok(be) ? (t.roas >= be ? "good" : "bad") : "neutral",
      status: ok(t.roas) && ok(be) ? (t.roas >= be ? "Above break-even" : "Below break-even") : "Forecast",
    });
  }

  function accuracyText(d) {
    const a = d.accuracy;
    if (!a) return "The Oracle has not checked its past forecasts yet. Open the Accuracy tab to run the check.";
    const parts = [`In past weeks, ${a.horizon}-day revenue forecasts were off by ${pct(a.wape)} on average`
      + (ok(a.naive) ? ` (just repeating the last 4 weeks' ROAS was off by ${pct(a.naive)}).` : ".")];
    if (ok(a.noise_floor)) parts.push(`A perfect forecast would still be off by about ${pct(a.noise_floor)}, because big orders arrive by chance.`);
    if (ok(a.gap_closed)) parts.push(`The Oracle has closed ${pct(a.gap_closed)} of the gap between the simple guess and that floor.`);
    if (ok(a.coverage80)) parts.push(`The real result landed inside the range ${pct(a.coverage80)} of the time.`);
    return parts.join(" ");
  }

  function rangeBar(d) {
    const bar = h("div", { class: "or-range" });
    const segBox = h("div");
    const opts = [{ value: 7, label: "Next 7 days" }, { value: 14, label: "Next 14 days" }, { value: 30, label: "Next 30 days" }, { value: "custom", label: "Custom" }];
    const minDay = firstDay();
    const fromIn = h("input", { type: "date", class: "field", value: S.range.from || "", min: minDay || null, "aria-label": "Forecast from" });
    const toIn = h("input", { type: "date", class: "field", value: S.range.to || "", min: minDay || null, "aria-label": "Forecast to" });
    const custom = h("div", { class: ["or-custom", S.range.preset === "custom" ? null : "or-hide"] }, h("label", null, "From", fromIn), h("label", null, "To", toIn),
      h("button", { type: "button", class: "btn line sm", onclick: () => {
        if (!fromIn.value || !toIn.value) { K.toast("Pick both days first.", "warn"); return; }
        S.range = { preset: "custom", from: fromIn.value, to: toIn.value };
        mount();
      } }, "Show"));
    UI.charts.segmented(segBox, opts, S.range.preset, (v) => {
      if (v === "custom") { S.range.preset = "custom"; custom.classList.remove("or-hide"); return; }
      setPreset(v);
      mount();
    }, { label: "Forecast days", small: true });
    bar.append(segBox, custom, h("span", { class: "or-range-l" }, `Forecast for ${span(d.start, d.end)} (${d.days} days)`));
    return bar;
  }

  function modelBadge(m) {
    const learner = m === "learned";
    const el = badge(`Model: ${learner ? "Learner" : "Structural"}`, "or-v-keep");
    el.title = learner ? "The learner beat the main model on real results, so it sets these numbers now." : "The main (structural) model sets these numbers. The learner runs beside it and takes over only if it does better on real results.";
    return el;
  }
  function drawLive(stage) {
    const d = S.live;
    const head = h("div", { class: "or-slot" }, liveHeader(d));
    S.headSlot = head;
    const strip = h("div", { class: "or-acc" },
      h("p", { class: "or-acc-main" }, accuracyText(d)),
      h("p", { class: "or-acc-sub" },
        `Data up to ${dayY(d.as_of)}. Meta keeps adding sales for a few days, so the newest ${d.unsettled_days} days still look a little low.`,
        ok(d.event_share) && d.event_share > 0 ? ` ${pct(d.event_share)} of the forecast days are sale or festival days.` : "",
        d.version ? ` Model version ${d.version}.` : ""),
      d.model || (d.rows || []).some((r) => r.model) ? h("p", { class: "or-acc-badge" }, modelBadge(d.model || (d.rows.find((r) => r.model) || {}).model)) : null);
    const rows = d.rows || [];
    const table = h("table", { class: "t or-t" },
      h("thead", null, h("tr", null,
        h("th", null, "Campaign"), h("th", null, "Funnel pool"),
        th("Spend, last 7 days", "What the campaign spent in the 7 days up to the last day of data."),
        th("Forecast spend", "Spend over the days you picked if the budget stays where it is (or moves as you set it below)."),
        th("ROAS (likely range)", "The middle forecast, then the range: 1 in 10 weeks came in lower, 1 in 10 higher."),
        th("Revenue", "Meta's reported sales over the days you picked."),
        th("Gross profit", "Revenue times your margin, minus ad spend."),
        th("POAS", "Gross profit from ads for each unit of spend. Above 1.00× makes money."),
        h("th", null, "How sure"))),
      h("tbody", null, rows.map((r) => campaignRows(r))));
    const tableCard = K.card({ id: "or-live-table", title: "Live campaigns", span: 12,
      help: "Open a campaign to move its budget, see its ads, and try optimizations. Nothing here changes your ads.",
      body: rows.length ? h("div", { class: "tw" }, table) : note("No campaign spent in the last 7 days.") });
    stage.replaceChildren(head, strip, rangeBar(d), h("div", { class: "k-grid" }, tableCard));
  }
  function th(label, help, cls = "n") {
    const t = h("th", { class: cls }, label);
    K.tip(t, help);
    return t;
  }

  function mainCells(r, c) {
    const v = rowView(r);
    const grade = badge(v.grade || r.grade || "n/a", "or-grade");
    K.tip(grade, v.grade_why || r.grade_why || "");
    const name = h("button", { type: "button", class: "or-name", "aria-expanded": String(!!c.open), onclick: () => toggleCampaign(r.id) },
      h("span", { class: "or-chev", html: UI.icons.chev }), h("span", { class: "or-name-t", title: r.name }, r.name));
    return [
      h("td", { class: "or-camp" }, name, Math.abs(c.mult - 1) > 1e-9 ? h("small", { class: "or-mult" }, `Budget ${signPct((c.mult - 1) * 100)}`) : null),
      h("td", null, r.pool_label || pretty(r.pool)),
      h("td", { class: "n" }, money(r.spend_7d)),
      h("td", { class: "n" }, money(v.spend)),
      h("td", { class: "n" }, h("b", null, rx(v.roas)), h("small", { class: "or-rng" }, rng(v.roas_p10, v.roas_p90, rx))),
      h("td", { class: "n" }, money(v.revenue)),
      h("td", { class: "n" }, pl(v.gross_profit)),
      h("td", { class: "n" }, rx(v.poas)),
      h("td", null, grade),
    ];
  }

  function campaignRows(r) {
    const c = campState(r.id);
    c.row = r;
    c.tr = h("tr", { class: ["or-row", c.open && "or-open"] }, mainCells(r, c));
    c.panel = h("div", { class: "or-panel" });
    c.detail = h("tr", { class: ["or-detail", c.open ? null : "or-hide"] }, h("td", { colspan: "9" }, c.panel));
    if (c.open) drawPanel(r.id);
    return [c.tr, c.detail];
  }

  function refreshRow(id) {
    const c = S.camp[id];
    if (!c || !c.tr) return;
    c.tr.replaceChildren(...mainCells(c.row, c));
    c.tr.classList.toggle("or-open", !!c.open);
    if (S.headSlot) S.headSlot.replaceChildren(liveHeader(S.live));
  }

  function toggleCampaign(id) {
    const c = campState(id);
    c.open = !c.open;
    c.detail.classList.toggle("or-hide", !c.open);
    refreshRow(id);
    if (c.open) openCampaign(id);
  }

  async function openCampaign(id, force) {
    const c = campState(id);
    drawPanel(id);
    const qs = rangeQs();
    const jobs = [];
    if (!c.scen || force) jobs.push(runScenario(id, { quiet: true }));
    if (!c.ads || force) {
      jobs.push(api(`/api/desk/oracle/ads?campaign_id=${encodeURIComponent(id)}${qs ? "&" + qs : ""}`, { fresh: true })
        .then((a) => { c.ads = a; }).catch((e) => { c.ads = { error: e.message }; }).then(() => drawPanel(id)));
    }
    if (!c.opts) {
      jobs.push(api(`/api/desk/oracle/options?campaign_id=${encodeURIComponent(id)}`)
        .then((o) => { c.opts = o; }).catch((e) => { c.opts = { error: e.message }; }).then(() => drawPanel(id)));
    }
    await Promise.all(jobs);
  }

  async function runScenario(id, { quiet } = {}) {
    const c = campState(id);
    const seq = ++c.seq;
    c.busy = true;
    paintBusy(id);
    try {
      const res = await api("/api/desk/oracle/scenario", { method: "POST", body: { campaign_id: id, budget_mult: c.mult, from: S.range.from, to: S.range.to, exclude: exBody(c.ex) } });
      if (seq !== c.seq) return;
      if (res && res.hidden) { c.scen = { hidden: true, why: res.why }; }
      else if (!res || !res.ok) { c.scen = null; if (!quiet) K.toast((res && (res.reason || res.error)) || "The what-if did not run.", "warn"); }
      else c.scen = res;
    } catch (e) {
      if (seq !== c.seq) return;
      K.toast(e.message || "The what-if did not run.", "err");
    }
    c.busy = false;
    refreshRow(id);
    drawPanel(id);
  }

  function paintBusy(id) {
    const c = S.camp[id];
    if (c && c.panel) c.panel.classList.toggle("or-busy", !!c.busy);
  }

  let tickTimer = 0;
  function drawPanel(id) {
    const c = S.camp[id];
    if (!c || !c.panel || !c.open) return;
    const r = c.row, d = S.live;
    if (c.scen && c.scen.hidden) { hiddenView(c.panel, c.scen); return; }
    const v = rowView(r);
    // 1. budget slider + forecast chart
    const sliderBox = h("div", { class: "or-slider" });
    UI.charts.slider(sliderBox, {
      min: -50, max: 100, step: 5, value: Math.round((c.mult - 1) * 100), label: "Budget change",
      fmt: (x) => (x > 0 ? "+" : x < 0 ? MINUS : "") + Math.abs(x) + "%", left: MINUS + "50%", right: "+100%",
      hint: (x) => (ok(r.daily_spend) ? `About ${moneyFull(r.daily_spend * (1 + x / 100))} a day, against ${moneyFull(r.daily_spend)} now.` : ""),
      onChange: (x) => { c.mult = 1 + x / 100; runScenario(id); },
    });
    const chartBox = h("div");
    const facts = stats([
      { label: "Forecast ROAS", value: rx(v.roas), sub: rng(v.roas_p10, v.roas_p90, rx) },
      { label: `What the next ${fmt.unit()} earns`, value: rx(v.marginal_roas), help: "Marginal ROAS: the sales from one more unit of budget. It falls as the budget grows." },
      { label: "Break-even ROAS", value: rx(d.breakeven_roas) },
      r.pool !== "prospecting" ? { label: "ROAS after the retargeting discount", value: rx(v.incremental_roas), help: "Retargeting reaches people who were about to buy anyway, so only part of its reported ROAS is extra sales." } : null,
      { label: "Revenue range", value: rng(v.revenue_p10, v.revenue_p90, money) },
      { label: "Gross profit range", value: h("span", null, pl(v.gross_profit_p10), " to ", pl(v.gross_profit_p90)) },
    ]);
    const forecastCard = h("section", { class: "or-sub" },
      h("div", { class: "or-sub-h" }, h("h3", null, "Budget and forecast"), c.busy ? h("span", { class: "or-spin", "aria-label": "Updating" }) : null),
      sliderBox, facts, chartBox);
    bandChart(chartBox, { history: r.history, revenue: v.revenue, p10: v.revenue_p10, p90: v.revenue_p90, days: d.days, start: d.start, asOf: d.as_of,
      be: d.breakeven_roas, dailySpend: v.daily_spend, base: Math.abs(c.mult - 1) > 1e-9 ? r : null });

    // 2. budget curve
    const curveCard = h("section", { class: "or-sub" }, h("div", { class: "or-sub-h" }, h("h3", null, "Budget curve")));
    const cv = c.scen && c.scen.curve;
    if (!cv || !(cv.points || []).length) curveCard.append(note(c.busy ? "Working it out..." : "No budget curve for this campaign."));
    else {
      const box = h("div");
      curveCard.append(box);
      UI.charts.line(box, [
        { name: "ROAS", points: cv.points.map((p) => ({ x: p.mult, y: p.roas })) },
        { name: `What the next ${fmt.unit()} earns`, points: cv.points.map((p) => ({ x: p.mult, y: p.marginal_roas })), color: "var(--s4)" },
      ], { yFmt: (y) => rx(y), xFmt: (x) => `${x}× budget`, marks: ok(d.breakeven_roas) ? [{ y: d.breakeven_roas, label: "Break-even" }] : [],
        notes: [ok(cv.best_mult_for_profit) ? { x: cv.best_mult_for_profit, label: "Most profit" } : null].filter(Boolean),
        height: 180, label: "ROAS and next-unit ROAS by budget", legend: true, dualAxis: false });
      curveCard.append(h("div", { class: "tw" }, h("table", { class: "t or-t or-t-sm" },
        h("thead", null, h("tr", null, h("th", null, "Budget"), h("th", { class: "n" }, "Spend"), h("th", { class: "n" }, "Revenue"), h("th", { class: "n" }, "ROAS"), h("th", { class: "n" }, "Gross profit"))),
        h("tbody", null, cv.points.map((p) => h("tr", { class: p.mult === cv.best_mult_for_profit ? "or-best" : null },
          h("td", null, `${p.mult}×`, p.mult === cv.best_mult_for_profit ? h("small", { class: "or-tag" }, "most profit") : null),
          h("td", { class: "n" }, money(p.spend)), h("td", { class: "n" }, money(p.revenue)),
          h("td", { class: "n" }, rx(p.roas)), h("td", { class: "n" }, pl(p.gross_profit))))))));
      curveCard.append(note([cv.note, ok(cv.b) ? `Each extra ${fmt.unit()} earns about ${(+cv.b).toFixed(2)} of what the average ${fmt.unit()} earns now (give or take ${ok(cv.b_sd) ? (+cv.b_sd).toFixed(2) : "n/a"}).` : ""].filter(Boolean).join(" ")));
    }

    // 3. optimizations
    const optCard = h("section", { class: "or-sub" }, h("div", { class: "or-sub-h" }, h("h3", null, "Optimizations"), badge("Test ideas", "or-v-watch")));
    const o = c.opts;
    if (!o) optCard.append(note("Loading the tick boxes..."));
    else if (o.hidden) optCard.append(note(o.why));
    else if (o.error) optCard.append(note(o.error));
    else {
      optCard.append(note(`Tick what you would leave out. Shares and ROAS are from ${o.since ? "the days since " + day(o.since) : "the last 4 weeks"}. Meta moves spend at the edges, so each tick shows two bounds, not one promise.`));
      const groups = h("div", { class: "or-opt-groups" });
      for (const kind of ["placement", "age", "gender"]) {
        const items = o[kind] || [];
        if (!items.length) continue;
        const all = !!c.showAll[kind];
        const shown = all ? items : items.slice(0, 8);
        groups.append(h("fieldset", { class: "or-opt" }, h("legend", null, KIND[kind]),
          shown.map((it) => {
            const cb = h("input", { type: "checkbox", "aria-label": `Leave out ${pretty(it.key)}` });
            cb.checked = c.ex[kind].has(it.key);
            cb.addEventListener("change", () => {
              if (cb.checked) c.ex[kind].add(it.key); else c.ex[kind].delete(it.key);
              clearTimeout(tickTimer);
              tickTimer = setTimeout(() => runScenario(id), 300);
            });
            return h("label", { class: "or-opt-row" }, cb, h("span", { class: "or-opt-k", title: it.key }, pretty(it.key)),
              h("span", { class: "or-opt-s num" }, pct1(it.share)), h("span", { class: "or-opt-r num" }, rx(it.roas)));
          }),
          items.length > 8 ? h("button", { type: "button", class: "btn text sm", onclick: () => { c.showAll[kind] = !all; drawPanel(id); } }, all ? "Show fewer" : `Show all ${items.length}`) : null));
      }
      if (!groups.childNodes.length) groups.append(note("No placement, age or gender spend found for this campaign."));
      optCard.append(h("div", { class: "or-opt-head" }, h("span", null, "Leave out"), h("span", null, "Share of spend"), h("span", null, "ROAS")), groups);
      optCard.append(leversView(c.scen, exCount(c.ex)));
    }

    // 4. ads
    const adsCard = h("section", { class: "or-sub or-sub-wide" }, h("div", { class: "or-sub-h" }, h("h3", null, "Ads in this campaign")));
    const a = c.ads;
    if (!a) adsCard.append(note("Loading the ads..."));
    else if (a.hidden) adsCard.append(note(a.why));
    else if (a.error) adsCard.append(note(a.error));
    else {
      if (a.rank_note) adsCard.append(callout(h("b", null, "Read this first. "), a.rank_note));
      const ar = a.rows || [];
      adsCard.append(ar.length ? h("div", { class: "tw" }, h("table", { class: "t or-t or-ads" },
        h("thead", null, h("tr", null, h("th", null, "Call"), h("th", null, "Ad"),
          th("Spend, last 7 days", "What the ad spent in the 7 days up to the last day of data."),
          th("ROAS, last 7 days", "Meta's reported sales divided by spend, last 7 days."),
          th("Forecast ROAS", "The middle forecast for the days you picked, then the likely range."),
          th("Share of campaign", "Meta's own split of the campaign's spend, last 7 days."),
          h("th", null, "Why"))),
        h("tbody", null, ar.map((x) => h("tr", null,
          h("td", null, verdictBadge(x.verdict)),
          h("td", { class: "or-adname", title: x.name }, x.name),
          h("td", { class: "n" }, money(x.spend_7d)), h("td", { class: "n" }, rx(x.roas_7d)),
          h("td", { class: "n" }, rx(x.roas), h("small", { class: "or-rng" }, rng(x.roas_p10, x.roas_p90, rx))),
          h("td", { class: "n" }, pct(x.share_of_campaign_7d)),
          h("td", { class: "or-why" }, x.why || ""))))))
        : note("No ad in this campaign spent in the last 7 days."));
    }
    c.panel.replaceChildren(h("div", { class: "or-panel-grid" }, forecastCard, curveCard, optCard, adsCard));
    paintBusy(id);
  }

  function leverBound(title, b, sub) {
    return h("div", { class: "or-bound" }, h("span", { class: "or-bound-t" }, title), sub ? h("small", null, sub) : null,
      h("dl", null,
        h("dt", null, "Spend"), h("dd", null, money(b.spend)),
        h("dt", null, "Revenue"), h("dd", null, money(b.revenue)),
        h("dt", null, "ROAS"), h("dd", null, rx(b.roas)),
        h("dt", null, "Gross profit"), h("dd", null, pl(b.gross_profit))));
  }
  function leversView(scen, ticked) {
    const box = h("div", { class: "or-levers" });
    if (!ticked) return box;
    const lv = (scen && scen.levers) || [];
    if (!lv.length) { box.append(note(scen ? "Nothing to measure for these ticks: they had no spend, or they are all of it." : "Working it out...")); return box; }
    for (const l of lv) {
      box.append(h("div", { class: "or-lever" },
        h("div", { class: "or-lever-h" }, badge(l.label || "Test idea", "or-v-watch"),
          h("b", null, `${KIND[l.kind] || pretty(l.kind)}: leave out ${(l.excluded || []).map(pretty).join(", ")}`)),
        h("p", { class: "or-lever-p" }, `They take ${pct1(l.share_of_spend)} of spend and bring ${pct1(l.share_of_revenue)} of revenue. Their ROAS is ${rx(l.excluded_roas)} against ${rx(l.rest_roas)} for the rest.`),
        h("div", { class: "or-bounds" },
          l.drop ? leverBound("If the spend just goes away", l.drop, "Lower revenue") : null,
          l.reallocate ? leverBound("If Meta moves it to what is left", l.reallocate, "Higher revenue") : null),
        note(l.note)));
    }
    const rw = scen.range_with_levers;
    if (rw) box.append(h("p", { class: "or-lever-sum" }, `With these tests, revenue lands between ${money(rw.revenue_low)} and ${money(rw.revenue_high)}.`));
    return box;
  }

  /* ================================================================ TAB 2: NEW CREATIVE */
  function readFile(file) {
    return new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => {
        const url = String(reader.result || "");
        if (!file.type.startsWith("image/")) {
          resolve({ name: file.name, mime: file.type || "application/octet-stream", data_b64: url.includes(",") ? url.split(",")[1] : "", previewUrl: "", size_kb: Math.round(file.size / 1024) });
          return;
        }
        const img = new Image();
        img.onload = () => {
          const w0 = img.naturalWidth, h0 = img.naturalHeight, sc = Math.min(1, 960 / Math.max(w0, h0, 1));
          const cv = document.createElement("canvas");
          cv.width = Math.max(1, Math.round(w0 * sc)); cv.height = Math.max(1, Math.round(h0 * sc));
          cv.getContext("2d").drawImage(img, 0, 0, cv.width, cv.height);
          const jpg = cv.toDataURL("image/jpeg", 0.84);
          resolve({ name: file.name, mime: "image/jpeg", data_b64: jpg.split(",")[1], previewUrl: jpg, width: w0, height: h0, size_kb: Math.round(file.size / 1024) });
        };
        img.onerror = () => resolve({ name: file.name, mime: file.type, data_b64: url.split(",")[1] || "", previewUrl: "" });
        img.src = url;
      };
      reader.readAsDataURL(file);
    });
  }

  async function ensureLive() {
    if (S.live) return S.live;
    const d = await loadLive();
    if (d && d.ok) { S.live = d; if (!S.range.from) S.range = { preset: S.range.preset, from: d.start, to: d.end }; }
    return d;
  }

  async function loadCreativeOptions() {
    const R = S.cr;
    const live = S.live && S.live.ok ? S.live.rows || [] : [];
    const ids = R.campaign && R.campaign !== "new" ? [R.campaign] : live.map((r) => r.id);
    if (!ids.length) { R.opts = { placement: [], age: [], gender: [] }; return; }
    const res = await Promise.all(ids.map((cid) => api(`/api/desk/oracle/options?campaign_id=${encodeURIComponent(cid)}`).catch(() => null)));
    const merged = {};
    for (const kind of ["placement", "age", "gender"]) {
      const m = new Map();
      for (const o of res) for (const it of (o && o[kind]) || []) {
        const cur = m.get(it.key) || { key: it.key, spend: 0, rev: 0 };
        cur.spend += +it.spend || 0; cur.rev += (+it.spend || 0) * (+it.roas || 0);
        m.set(it.key, cur);
      }
      const tot = [...m.values()].reduce((a, b) => a + b.spend, 0);
      merged[kind] = [...m.values()].sort((a, b) => b.spend - a.spend).map((x) => ({ key: x.key, spend: x.spend, share: tot ? x.spend / tot : 0, roas: x.spend ? x.rev / x.spend : null }));
    }
    R.opts = merged;
  }

  async function mountCreative(stage, gen) {
    K.skeleton(stage, "dashboard");
    let d;
    try { d = await ensureLive(); } catch { d = null; }
    if (gen !== GEN) return;
    if (d && d.hidden) { hiddenView(stage, d); return; }
    const R = S.cr;
    if (!R.campaign) R.campaign = (S.live && S.live.rows && S.live.rows[0] && S.live.rows[0].id) || "new";
    if (!R.from && S.live) { R.from = S.live.start; R.to = S.live.end; }
    if (S.cold === undefined) {
      S.cold = null;
      api("/api/desk/oracle/coldstart").then((c) => { S.cold = c; if (S.tab === "creative" && gen === GEN) drawCreative(stage); }).catch(() => { S.cold = null; });
    }
    if (!R.opts) { try { await loadCreativeOptions(); } catch { R.opts = { placement: [], age: [], gender: [] }; } }
    if (gen !== GEN) return;
    drawCreative(stage);
  }

  function coldView() {
    const c = S.cold;
    if (!c || c.hidden || c.ok === false) return null;
    const rep = c.report || c;
    const v = rep.verdict || {};
    const words = v.words || [];
    const hk = (rep.holdout && rep.holdout.knn) || {};
    if (!words.length && !ok(hk.spearman_r)) return null;
    return callout(
      h("b", null, v.passes_prd_o5 === false ? "Read this first: similar past ads barely predict a new ad here. " : "How well this works on new ads it has not seen: "),
      words.join(" "),
      ok(hk.ads) ? h("span", { class: "or-callout-sub" }, `Checked on ${fmt.num(hk.ads)} new ads launched after each test day.`) : null);
  }

  function drawCreative(stage) {
    const R = S.cr;
    const live = (S.live && S.live.rows) || [];
    const sel = h("select", { class: "field", "aria-label": "Campaign" },
      live.map((r) => h("option", { value: r.id, selected: R.campaign === r.id || null }, r.name)),
      h("option", { value: "new", selected: R.campaign === "new" || null }, "New campaign (prospecting)"));
    sel.addEventListener("change", async () => {
      R.campaign = sel.value; R.ex = { placement: new Set(), age: new Set(), gender: new Set() }; R.opts = null;
      const gen = GEN;
      try { await loadCreativeOptions(); } catch { R.opts = { placement: [], age: [], gender: [] }; }
      if (gen === GEN) drawCreative(stage);
    });
    const camp = live.find((r) => r.id === R.campaign);
    const budget = h("input", { type: "number", class: "field", min: "0", step: "100", value: R.budget, placeholder: camp && ok(camp.daily_spend) ? `Now ${moneyFull(camp.daily_spend)} a day` : "Typical for the pool",
      "aria-label": "Daily budget for the new creative" });
    budget.addEventListener("input", () => { R.budget = budget.value; });
    const minDay = firstDay();
    const fromIn = h("input", { type: "date", class: "field", value: R.from || "", min: minDay || null, "aria-label": "From" });
    const toIn = h("input", { type: "date", class: "field", value: R.to || "", min: minDay || null, "aria-label": "To" });
    fromIn.addEventListener("change", () => { R.from = fromIn.value; });
    toIn.addEventListener("change", () => { R.to = toIn.value; });

    const fileIn = h("input", { type: "file", class: "field", multiple: true, accept: "image/*,video/*", "aria-label": "Upload creatives" });
    const chips = h("div", { class: "or-files" });
    const drawChips = () => chips.replaceChildren(...R.files.map((f, i) => h("span", { class: "or-file" },
      f.previewUrl ? h("img", { src: f.previewUrl, alt: "" }) : h("span", { class: "or-thumb or-thumb-fb" }, (f.mime || "").startsWith("video") ? "VID" : "FILE"),
      h("span", { class: "or-file-n", title: f.name }, f.name),
      h("button", { type: "button", class: "btn text sm", "aria-label": `Remove ${f.name}`, onclick: () => { R.files.splice(i, 1); drawChips(); } }, "Remove"))));
    fileIn.addEventListener("change", async () => {
      const list = [...(fileIn.files || [])].slice(0, 20);
      for (const f of list) R.files.push(await readFile(f));
      fileIn.value = "";
      drawChips();
    });
    drawChips();
    const fmtSel = h("select", { class: "field", "aria-label": "Format" },
      [["single_image", "Image"], ["video", "Video"], ["carousel", "Carousel"]].map(([v, l]) => h("option", { value: v, selected: R.describe.format === v || null }, l)));
    fmtSel.addEventListener("change", () => { R.describe.format = fmtSel.value; });
    const txt = h("textarea", { class: "field", rows: "3", placeholder: "Or describe it: the hook, the angle and the main copy.", "aria-label": "Describe the creative" });
    txt.value = R.describe.text;
    txt.addEventListener("input", () => { R.describe.text = txt.value; });

    const optBox = h("div", { class: "or-opt-groups" });
    const o = R.opts || {};
    for (const kind of ["placement", "age", "gender"]) {
      const items = (o[kind] || []).slice(0, kind === "placement" ? 10 : 12);
      if (!items.length) continue;
      optBox.append(h("fieldset", { class: "or-opt" }, h("legend", null, KIND[kind]), items.map((it) => {
        const cb = h("input", { type: "checkbox", "aria-label": `Leave out ${pretty(it.key)}` });
        cb.checked = R.ex[kind].has(it.key);
        cb.addEventListener("change", () => { if (cb.checked) R.ex[kind].add(it.key); else R.ex[kind].delete(it.key); });
        return h("label", { class: "or-opt-row" }, cb, h("span", { class: "or-opt-k", title: it.key }, pretty(it.key)),
          h("span", { class: "or-opt-s num" }, pct1(it.share)), h("span", { class: "or-opt-r num" }, rx(it.roas)));
      })));
    }
    const runBtn = h("button", { type: "button", class: "btn primary", disabled: R.busy || null, onclick: () => runCreative(stage) }, R.busy ? "Forecasting..." : "Forecast this creative");
    const form = K.card({ id: "or-cr-form", title: "The creative and where it runs", span: 12,
      help: "Upload an image or video, or describe it. Pick a live campaign or a new one, a daily budget and the days. Nothing is launched.",
      body: h("div", { class: "or-form" },
        h("div", { class: "or-form-grid" },
          h("label", { class: "or-fld" }, h("span", null, "Campaign"), sel),
          h("label", { class: "or-fld" }, h("span", null, "Daily budget"), budget),
          h("label", { class: "or-fld" }, h("span", null, "From"), fromIn),
          h("label", { class: "or-fld" }, h("span", null, "To"), toIn)),
        h("div", { class: "or-form-grid or-form-2" },
          h("div", { class: "or-fld" }, h("span", null, "Upload (image or video)"), fileIn, chips),
          h("div", { class: "or-fld" }, h("span", null, "Or describe it"), fmtSel, txt)),
        h("div", { class: "or-fld" }, h("span", null, "Optimizations to try (tick what you would leave out)"),
          optBox.childNodes.length ? optBox : note("No placement, age or gender data for this choice yet.")),
        h("div", { class: "or-actions" }, runBtn, h("span", { class: "or-muted" }, "Nothing here publishes or spends."))) });
    const cards = [form];
    if (R.err) cards.push(K.card({ id: "or-cr-err", title: "The forecast did not run", span: 12, body: note(R.err) }));
    if (R.res) cards.push(...creativeResult(R.res));
    stage.replaceChildren(...[coldView(), h("div", { class: "k-grid" }, cards)].filter(Boolean));
  }

  async function runCreative(stage) {
    const R = S.cr;
    if (R.busy) return;
    const desc = R.describe.text.trim();
    if (!R.files.length && !desc) { K.toast("Upload a creative or describe it first.", "warn"); return; }
    const isNew = R.campaign === "new";
    const ex = exBody(R.ex);
    const body = {
      campaign_id: isNew ? null : R.campaign, new_campaign: isNew,
      daily_budget: ok(R.budget) ? +R.budget : 0, from: R.from || null, to: R.to || null,
      optimizations: exCount(R.ex) ? ex : null,
    };
    if (R.files.length) body.files = R.files.map((f) => ({ name: f.name, mime: f.mime, data_b64: f.data_b64, width: f.width, height: f.height }));
    else body.ad_like = { format: R.describe.format, primary_text: desc };
    R.busy = true; R.err = null;
    drawCreative(stage);
    const gen = GEN;
    try {
      const res = await api("/api/desk/oracle/creative", { method: "POST", body });
      if (res && res.hidden) { R.res = null; R.err = res.why; }
      else if (!res || res.ok === false) { R.res = null; R.err = (res && (res.reason || res.error)) || "No forecast came back."; }
      else R.res = res;
    } catch (e) { R.res = null; R.err = e.message; }
    R.busy = false;
    if (gen === GEN && S.tab === "creative") drawCreative(stage);
  }

  const q3 = (o, f) => (o && ok(o.p50) ? `${f(o.p50)} (${rng(o.p10, o.p90, f)})` : "n/a");
  function summaryTable(cols) {
    const rows = [
      ["Spend", (x) => money(x.spend && x.spend.p50)],
      ["ROAS", (x) => q3(x.roas, rx)],
      ["Revenue", (x) => q3(x.revenue, money)],
      ["Gross profit", (x) => (x.gross_profit ? h("span", null, pl(x.gross_profit.p50), h("small", { class: "or-rng" }, `${plText(x.gross_profit.p10)} to ${plText(x.gross_profit.p90)}`)) : "n/a")],
      ["POAS", (x) => q3(x.poas, rx)],
    ];
    return h("div", { class: "tw" }, h("table", { class: "t or-t or-t-fit" },
      h("thead", null, h("tr", null, h("th", null, ""), cols.map((c) => h("th", { class: "n" }, c.label)))),
      h("tbody", null, rows.map(([lbl, f]) => h("tr", null, h("td", null, lbl), cols.map((c) => h("td", { class: "n" }, c.data ? f(c.data) : "n/a")))))));
  }

  function creativeResult(r) {
    const out = [];
    const f = r.forecast || r.without_optimizations || {};
    const place = r.placement || {};
    const where = place.mode === "existing" ? `Inside ${place.campaign_name || "the campaign"}` : "In a new campaign";
    const sure = r.how_sure || {};
    const be = r.breakeven_roas;
    const head = h("div", { class: "or-cr-head" },
      h("div", { class: "or-cr-big" },
        h("span", { class: "or-stat-l" }, "Likely ROAS range"),
        h("b", { class: "num" }, f.roas ? rng(f.roas.p10, f.roas.p90, rx) : "n/a"),
        h("small", null, f.roas ? `middle ${rx(f.roas.p50)}, never a promise` : ""),
        ok(be) ? h("small", null, `break-even ${rx(be)}`) : null),
      h("div", { class: "or-cr-meta" },
        sure.grade ? h("p", { class: "or-sure-big" }, badge(`How sure: ${sure.grade}`, sure.grade === "Rough" ? "or-v-cut" : "or-v-keep"), " ", sure.why || "") : null,
        r.hit_rate ? h("p", { class: "or-hit" }, [r.hit_rate.beat_breakeven_words, r.hit_rate.beat_campaign_words].filter(Boolean).join(" ")) : null,
        h("p", null, h("b", null, where), `, ${r.pool_label || "prospecting"} pool, ${r.days || "n/a"} days (${span(r.start, r.end)})`,
          ok(r.daily_budget) ? `, about ${moneyFull(r.daily_budget)} a day.` : "."),
        r.relative_effect && r.relative_effect.words ? h("p", { class: "or-muted" }, r.relative_effect.words) : null,
        r.money_hidden ? h("p", { class: "or-muted" }, "Money figures are hidden for your role.") : null));
    out.push(K.card({ id: "or-cr-res", title: "Forecast for this creative", span: 12,
      help: "A range and a hit rate from similar past ads in the same funnel pool. Read it as odds, not a promise.",
      body: h("div", null, head, summaryTable([{ label: "Without optimizations", data: f }].concat(r.with_optimizations ? [{ label: "With optimizations", data: r.with_optimizations }] : [])),
        r.honest_limits ? callout(r.honest_limits) : null,
        (r.notes || []).length ? h("ul", { class: "or-bullets" }, r.notes.map((n) => h("li", null, n))) : null) }));

    const alts = r.alternatives || {};
    const ev = r.existing_vs_new || {};
    if (alts.existing || alts.new || ev.words) {
      out.push(K.card({ id: "or-cr-evn", title: "Existing campaign or a new one", span: 6,
        help: "The same creative, forecast inside the campaign you picked and in a brand-new campaign.",
        body: h("div", null,
          ev.words ? h("p", { class: "or-p" }, ev.words) : null,
          ok(ev.multiplier) ? stats([{ label: "New-campaign effect", value: `${(+ev.multiplier).toFixed(2)}×`, sub: rng(ev.low, ev.high, (v) => (+v).toFixed(2) + "×") },
            ok(ev.n_new) ? { label: "Launches compared", value: `${fmt.num(ev.n_new)} new, ${fmt.num(ev.n_existing)} existing` } : null]) : null,
          (alts.existing || alts.new) ? summaryTable([alts.existing ? { label: "Existing campaign", data: alts.existing } : null, alts.new ? { label: "New campaign", data: alts.new } : null].filter(Boolean)) : null) }));
    }
    const lv = r.optimizations || [];
    if (lv.length) {
      out.push(K.card({ id: "or-cr-opt", title: "Optimizations", span: 6, help: "Each tick is a test idea with two bounds.",
        body: h("div", { class: "or-levers" }, lv.map((l) => h("div", { class: "or-lever" },
          h("div", { class: "or-lever-h" }, badge(l.label || "Test idea", "or-v-watch"), h("b", null, `${KIND[l.kind] || pretty(l.kind)}: leave out ${(l.excluded || []).map(pretty).join(", ")}`)),
          l.measured ? h("p", { class: "or-lever-p" }, `They take ${pct1(l.share_of_spend)} of spend and bring ${pct1(l.share_of_revenue)} of revenue. ROAS ${rx(l.excluded_roas)} against ${rx(l.rest_roas)} for the rest.`) : null,
          l.measured && l.low && l.high ? h("div", { class: "or-bounds" },
            h("div", { class: "or-bound" }, h("span", { class: "or-bound-t" }, "If the spend just goes away"), h("small", null, `Spend ${signPct((l.low.spend_mult - 1) * 100)}, revenue ${signPct((l.low.revenue_mult - 1) * 100)}`)),
            h("div", { class: "or-bound" }, h("span", { class: "or-bound-t" }, "If Meta moves it to what is left"), h("small", null, `Spend ${signPct((l.high.spend_mult - 1) * 100)}, revenue ${signPct((l.high.revenue_mult - 1) * 100)}`))) : null,
          note(l.note)))) }));
    }
    const nb = r.neighbours || [];
    if (nb.length) {
      out.push(K.card({ id: "or-cr-nb", title: "Nearest past ads", span: 12,
        help: "The past ads most like this one, in the same funnel pool, with what they really did in their first days.",
        body: h("div", { class: "or-nb" }, nb.map((n) => h("div", { class: "or-nb-card" },
          thumb(n.ad_id, n.format || "ad"),
          h("div", { class: "or-nb-body" },
            h("b", { title: n.name }, n.name || "Ad"),
            h("small", null, [n.campaign, n.launched ? `launched ${dayY(n.launched)}` : null].filter(Boolean).join(", ")),
            stats([
              { label: "Looks alike", value: pct(n.similarity) },
              { label: `ROAS, first ${n.days_seen || 14} days`, value: rx(n.first14_roas), sub: `spend ${money(n.first14_spend)}` },
              { label: "Against its campaign", value: signPct(n.vs_campaign_pct), sub: `campaign ${rx(n.campaign_roas_same_days)}` },
            ]),
            n.beat_breakeven === true ? badge("Beat break-even", "or-v-keep") : n.beat_breakeven === false ? badge("Below break-even", "or-v-watch") : null)))) }));
    }
    const files = ((r.creative || {}).files) || [];
    if (files.length) {
      out.push(K.card({ id: "or-cr-scan", title: "What the scan saw", span: 12,
        body: h("ul", { class: "or-bullets" }, files.map((x) => h("li", null, h("b", null, x.name || "File"), ": ",
          [x.format, x.aspect_ratio, x.hook_type && `hook ${pretty(x.hook_type)}`, x.angle && `angle ${pretty(x.angle)}`, x.talent && `talent ${pretty(x.talent)}`].filter(Boolean).join(", "),
          x.visual_summary ? `. ${x.visual_summary}` : ""))) }));
    }
    return out;
  }

  /* ================================================================ TAB 3: CONCEPTS */
  async function mountConcepts(stage, gen) {
    if (!S.concepts) K.skeleton(stage, "dashboard");
    let d;
    try { d = await api("/api/desk/oracle/concepts"); } catch (e) { if (gen === GEN) failView(stage, "Could not load the concepts", e, () => mount()); return; }
    if (gen !== GEN) return;
    if (d && d.hidden) { hiddenView(stage, d); return; }
    S.concepts = d;
    if (!S.live) { try { await ensureLive(); } catch { /* break-even is optional here */ } }
    if (gen !== GEN) return;
    drawConcepts(stage);
  }

  function drawConcepts(stage) {
    const d = S.concepts || {};
    const list = Array.isArray(d) ? d : d.concepts || [];
    const be = S.live && S.live.ok ? S.live.breakeven_roas : null;
    const top = h("div", { class: "or-acc" },
      h("p", { class: "or-acc-main" }, d.retargeting_note || "Concepts are for prospecting: people who do not know the brand yet."),
      h("p", { class: "or-acc-sub" }, [
        ok(d.pool_roas_next_14_days) ? `The ${String(d.pool_label || "prospecting").toLowerCase()} pool is forecast at ${rx(d.pool_roas_next_14_days)} for the next 14 days.` : "",
        ok(be) ? ` Break-even is ${rx(be)}.` : "",
        " Nothing here publishes or spends: buttons only save files or a draft job for you to review."].join("")));
    if (!list.length) {
      stage.replaceChildren(top, h("div", null));
      K.emptyState(stage.lastChild, { art: "box", title: "No concepts yet", hint: (d && (d.reason || d.error)) || "The Oracle needs tagged prospecting ads first." });
      return;
    }
    const cards = list.map((c) => conceptCard(c, be));
    const how = d.model && d.model.how ? K.card({ id: "or-cc-how", title: "How concepts are built", span: 12, body: note(d.model.how) }) : null;
    stage.replaceChildren(top, h("div", { class: "or-cc-grid" }, cards), how ? h("div", { class: "k-grid" }, how) : "");
  }

  function conceptCard(c, be) {
    const r = c.roas || {};
    const g = S.gen[c.id] || {};
    const btn = (kind, label) => h("button", { type: "button", class: "btn line sm", "data-role": "owner", disabled: g.busy || null, onclick: () => generate(c.id, kind) },
      g.busy && g.kind === kind ? "Working..." : label);
    const ev = c.evidence_ad_ids || c.evidence || [];
    const el = c.elements || {};
    const sure = typeof c.how_sure === "string" ? c.how_sure : (c.how_sure && (c.how_sure.why || c.how_sure.grade)) || "";
    const card = h("section", { class: "card or-cc" },
      h("div", { class: "or-cc-h" }, h("h3", null, c.title || "Concept"), h("span", { class: "or-cc-tags" }, c.mix ? h("span", { class: "or-tag" }, c.mix === "proven" ? "Proven mix" : c.mix === "untried" ? "Untried mix" : pretty(c.mix)) : null, ok(c.relative_effect_pct) ? h("span", { class: "or-tag" }, `${signPct(c.relative_effect_pct)} vs its campaign`) : null)),
      c.idea ? h("p", { class: "or-p" }, c.idea) : null,
      h("div", { class: "or-cc-roas" },
        h("div", null, h("span", { class: "or-stat-l" }, "Predicted ROAS range"), h("b", { class: "num" }, rng(r.p10, r.p90, rx)), h("small", null, `middle ${rx(r.p50)}, never a promise`)),
        ok(be) ? h("div", null, h("span", { class: "or-stat-l" }, "Break-even"), h("b", { class: "num" }, rx(be)), h("small", null, ok(r.p50) ? (r.p50 >= be ? "middle is above it" : "middle is below it") : "")) : null),
      Object.keys(el).length ? h("div", { class: "or-chips" }, Object.entries(el).map(([k, v]) => h("span", { class: "or-chip" }, `${pretty(k)}: ${pretty(v)}`))) : null,
      (c.why || []).length ? h("div", null, h("span", { class: "or-stat-l" }, "Why"), h("ul", { class: "or-bullets" }, (Array.isArray(c.why) ? c.why : [c.why]).map((w) => h("li", null, w)))) : null,
      ev.length ? h("div", null, h("span", { class: "or-stat-l" }, `Evidence ads${ok(c.tried) ? `, this exact mix tried ${c.tried} times` : ""}`),
        h("div", { class: "or-ev" }, ev.slice(0, 6).map((a) => thumb(typeof a === "object" ? a.ad_id : a, "ad")))) : null,
      sure ? h("p", { class: "or-sure" }, h("b", null, "How sure: "), sure) : null,
      h("div", { class: "or-actions" }, btn("image", "Sample image"), btn("script", "Script"), btn("ugc", "Send to AI UGC")),
      genResult(g));
    return card;
  }

  function genResult(g) {
    if (!g || (!g.res && !g.err)) return null;
    if (g.err) return h("div", { class: "or-gen" }, note(g.err));
    const r = g.res;
    const box = h("div", { class: "or-gen" });
    if (r.hidden) { box.append(note(r.why)); return box; }
    if (r.ok === false) { box.append(note(r.reason || r.error || "Nothing came back.")); return box; }
    const status = r.status ? pretty(r.status) : r.ok ? "Done" : "";
    box.append(h("div", { class: "or-gen-h" }, badge(status || "Done", "or-v-keep"), r.kind ? h("span", { class: "or-muted" }, { image: "Sample image", script: "Script", ugc: "AI UGC job" }[r.kind] || r.kind) : null));
    if (r.note) box.append(h("p", { class: "or-p" }, r.note));
    if (r.script && Array.isArray(r.script.beats)) {
      box.append(h("ol", { class: "or-script" }, r.script.beats.map((b) => h("li", null, h("b", null, b.beat || ""), h("span", null, b.say ? `Say: ${b.say}` : ""), h("small", null, b.show ? `Show: ${b.show}` : "")))));
    } else if (typeof r.text === "string") box.append(h("pre", { class: "or-pre" }, r.text));
    if (r.prompt) box.append(h("details", null, h("summary", null, "Image prompt"), h("p", { class: "or-p" }, r.prompt)));
    if ((r.notes || []).length) box.append(h("ul", { class: "or-bullets" }, r.notes.map((n) => h("li", null, n))));
    if (r.video_project_id) box.append(h("p", { class: "or-muted" }, `Saved in the Creative desk as video project ${r.video_project_id}.`));
    const pics = (r.paths || []).filter((p) => /\.(png|jpe?g|webp)$/i.test(p));
    if (pics.length) box.append(h("div", { class: "or-gen-pics" }, pics.map((p) => h("img", { class: "or-gen-img", alt: "Sample image", loading: "lazy", src: `/api/desk/oracle/concepts/file?path=${encodeURIComponent(p)}` }))));
    if ((r.paths || []).length) box.append(h("div", { class: "or-paths" }, h("span", { class: "or-stat-l" }, "Saved files"), r.paths.map((p) => h("code", null, p))));
    return box;
  }

  async function generate(id, kind) {
    const g = S.gen[id] = { busy: true, kind };
    redrawConcepts();
    try {
      g.res = await api("/api/desk/oracle/concepts/generate", { method: "POST", body: { concept_id: id, kind } });
      g.err = null;
    } catch (e) { g.err = e.message; g.res = null; }
    g.busy = false;
    redrawConcepts();
  }
  function redrawConcepts() { if (S.tab === "concepts" && STAGE) drawConcepts(STAGE); }

  /* ================================================================ TAB 4: ACCURACY */
  async function mountAccuracy(stage, gen) {
    if (!S.acc) K.skeleton(stage, "dashboard");
    let d;
    try { d = await api("/api/desk/oracle/accuracy", { fresh: true }); } catch (e) { if (gen === GEN) failView(stage, "Could not load the accuracy report", e, () => mount()); return; }
    if (gen !== GEN) return;
    S.acc = d;
    drawAccuracy(stage);
  }

  function retrainBtn() {
    const R = S.retrain;
    const secs = R.busy ? Math.round((Date.now() - R.started) / 1000) : 0;
    return h("button", { type: "button", class: "btn line sm", "data-role": "owner", disabled: R.busy || null, onclick: retrain },
      R.busy ? `Re-running... ${secs}s (about 90s)` : "Re-run the backtest");
  }
  async function retrain() {
    const R = S.retrain;
    if (R.busy) return;
    R.busy = true; R.started = Date.now();
    redrawAccuracy();
    R.timer = setInterval(() => { const b = document.querySelector("[data-or-retrain]"); if (b) b.replaceChildren(retrainBtn()); }, 1000);
    try {
      const r = await api("/api/desk/oracle/retrain", { method: "POST", body: {} });
      if (r && r.ok) K.toast(r.promoted ? `New version ${r.version} is now in use (${r.reason || "it won"}).` : `Checked. The current version stays (${r.reason || "the new one did not win"}).`, "ok");
      else K.toast((r && (r.error || r.reason)) || "The backtest did not finish.", "warn");
    } catch (e) { K.toast(e.message || "The backtest did not finish.", "err"); }
    clearInterval(R.timer);
    R.busy = false;
    S.live = null;
    if (S.tab === "accuracy" && STAGE) mountAccuracy(STAGE, GEN); else redrawAccuracy();
  }
  function redrawAccuracy() { if (S.tab === "accuracy" && STAGE && S.acc) drawAccuracy(STAGE); }

  function drawAccuracy(stage) {
    const d = S.acc || {};
    if (d.hidden) { hiddenView(stage, d); return; }
    const rep = d.report;
    if (!d.trained || !rep) {
      stage.replaceChildren(h("div"), h("div", { class: "or-actions", "data-or-retrain": "" }, retrainBtn()));
      K.emptyState(stage.firstChild, { art: "chart", title: "The Oracle has not checked itself yet", hint: "Run the backtest once. It looks at the past as if standing on earlier days, forecasts, and scores itself. It takes about 90 seconds." });
      return;
    }
    const hold = rep.holdout || {};
    const key = hold["campaign:14"] ? "campaign:14" : Object.keys(hold)[0];
    const hk = hold[key] || {};
    const bestNaive = (v) => [v.wape_naive7, v.wape_naive28].filter(ok).reduce((a, b) => Math.min(a, b), Infinity);
    const head = K.takeaway({
      id: "oracle-acc", editable: false,
      numbers: [
        { id: "or-a-w", label: `${pretty(LEVEL_ONE[hk.level] || "campaign")} ${hk.h || ""}-day error`, value: pct(hk.wape), sub: "holdout weeks", help: "How far off revenue forecasts were, on average, on weeks the Oracle never tuned on." },
        { id: "or-a-n", label: "Simple guess error", value: pct(isFinite(bestNaive(hk)) ? bestNaive(hk) : null), sub: "best of last week or last 4 weeks" },
        { id: "or-a-f", label: "Perfect forecast floor", value: pct(hk.noise_floor), sub: "big orders arrive by chance" },
        { id: "or-a-g", label: "Gap closed", value: pct(hk.gap_closed), sub: "from simple guess to the floor" },
        { id: "or-a-c", label: "Inside the range", value: pct(hk.coverage80), sub: "aim is about 80%" },
      ],
      verdict: ok(hk.gap_closed) && hk.gap_closed > 0 ? "good" : "attention",
      status: rep.promoted ? "In use" : "Checked, not promoted",
      tools: [h("span", { "data-or-retrain": "" }, retrainBtn())],
    });

    const levels = ["campaign", "adset", "ad"];
    const hz = [...new Set(Object.values(hold).map((v) => v.h))].sort((a, b) => a - b);
    const headline = K.card({ id: "or-a-head", title: "How close the forecasts were", span: 12,
      help: "Scored on the newest weeks (the holdout), read once per version. Error is how far off revenue was, as a share of real revenue.",
      body: h("div", null,
        ok(hk.wape) ? h("p", { class: "or-p" }, `On the newest weeks, ${hk.h}-day ${LEVEL_ONE[hk.level] || "campaign"} forecasts were off by ${pct(hk.wape)} on average. The best simple guess was off by ${pct(bestNaive(hk))}, and even a perfect forecast would be off by about ${pct(hk.noise_floor)}. So the Oracle closed ${pct(hk.gap_closed)} of the gap it could close. It was ${bias(hk.bias).toLowerCase()} on average, and the real result landed inside the range ${pct(hk.coverage80)} of the time.`) : null,
        h("div", { class: "tw" }, h("table", { class: "t or-t" },
          h("thead", null, h("tr", null, h("th", null, "Level"), th("Days ahead", "How far ahead the forecast looked."),
            th("Oracle off by", "Average error on revenue, as a share of real revenue."),
            th("Last week's ROAS", "The error if you just repeat last week's ROAS."), th("Last 4 weeks' ROAS", "The error if you just repeat the last 4 weeks' ROAS."),
            th("Perfect forecast floor", "Even a perfect forecast misses by this much, because big orders arrive by chance."),
            th("Gap closed", "How much of the distance from the best simple guess to the floor the Oracle covered."),
            th("Bias", "Whether forecasts ran high or low on average.", null),
            th("Inside the range", "How often the real result fell inside the likely range. The aim is about 80%."),
            th("Forecasts", "How many forecasts were scored."))),
          h("tbody", null, levels.flatMap((lv) => hz.map((hh) => {
            const v = hold[`${lv}:${hh}`];
            if (!v) return null;
            return h("tr", null, h("td", null, LEVEL[lv]), h("td", { class: "n" }, String(hh)), h("td", { class: "n" }, h("b", null, pct(v.wape))),
              h("td", { class: "n" }, pct(v.wape_naive7)), h("td", { class: "n" }, pct(v.wape_naive28)), h("td", { class: "n" }, pct(v.noise_floor)),
              h("td", { class: "n" }, pct(v.gap_closed)), h("td", null, bias(v.bias)), h("td", { class: "n" }, pct(v.coverage80)), h("td", { class: "n" }, fmt.num(v.n)));
          }).filter(Boolean)))))) });

    const overTime = K.card({ id: "or-a-time", title: "Error over time", span: 12,
      help: "Each point is one Monday: how far off the 14-day campaign forecasts made that day were, against the simple guess.",
      body: (el) => timeChart(el, rep.over_time || [], { shadeFrom: "holdout", shadeLabel: "Holdout weeks (the number we quote)" }) });

    const abl = rep.ablation || [];
    const full = abl.find((a) => a.key === "full") || {};
    const cell = (a, lv) => {
      if (!ok(a[lv])) return h("td", { class: "n" }, "n/a");
      const dlt = a["delta_" + lv];
      return h("td", { class: "n" }, pct1(a[lv]), ok(dlt) && a.key !== "full" ? h("small", { class: "or-rng" }, Math.abs(dlt) < 0.0005 ? "no change" : `${dlt > 0 ? "+" : MINUS}${(Math.abs(dlt) * 100).toFixed(1)} pts`) : null);
    };
    const ablation = K.card({ id: "or-a-abl", title: "What each layer adds", span: 8,
      help: "Each row turns one part of the model off and re-scores it. A plus means the error goes up without that part, so the part helps.",
      body: h("div", { class: "tw" }, h("table", { class: "t or-t" },
        h("thead", null, h("tr", null, h("th", null, "Model"), h("th", { class: "n" }, "Campaigns"), h("th", { class: "n" }, "Ad sets"), h("th", { class: "n" }, "Ads"),
          ok(full.campaign_event_windows) ? th("Campaigns, sale weeks", "Campaign error on windows that hold sale or festival days.") : null)),
        h("tbody", null, abl.map((a) => h("tr", { class: a.key === "full" ? "or-best" : null }, h("td", null, a.label || pretty(a.key)),
          cell(a, "campaign"), cell(a, "adset"), cell(a, "ad"),
          ok(full.campaign_event_windows) ? h("td", { class: "n" }, pct1(a.campaign_event_windows)) : null))))) });
    const matters = K.card({ id: "or-a-wm", title: "What matters most", span: 4,
      body: (rep.what_matters || []).length ? h("ul", { class: "or-bullets" }, rep.what_matters.map((w) => h("li", null, w))) : note("Not worked out yet.") });

    const b = rep.budget || {};
    const budget = K.card({ id: "or-a-bud", title: "Budget curve", span: 6,
      help: "How sales grow when the budget grows, learned from past budget changes compared with the rest of the pool.",
      body: h("div", null,
        stats([{ label: "Next-unit share", value: ok(b.b) ? (+b.b).toFixed(2) : "n/a", sub: ok(b.sd) ? `give or take ${(+b.sd).toFixed(2)}` : null, help: "What one more unit of budget earns, as a share of what the average unit earns now." },
          { label: "Budget changes used", value: ok(b.n) ? fmt.num(b.n) : "n/a" },
          ok(b.raw_b) ? { label: "From the raw data alone", value: (+b.raw_b).toFixed(2), sub: ok(b.raw_se) ? `give or take ${(+b.raw_se).toFixed(2)}` : null } : null]),
        ok(b.b) ? h("p", { class: "or-p" }, `When a campaign's budget goes up, each extra ${fmt.unit()} earns about ${Math.round(b.b * 100)}% of what the average ${fmt.unit()} earns now.`
          + (ok(b.raw_b) ? ` The raw data alone said ${Math.round(b.raw_b * 100)}%, which is noisy, so it is pulled toward a safer middle value.` : "")) : null) });

    const rk = (rep.rank && rep.rank.ad) || {};
    const rank = K.card({ id: "or-a-rank", title: "Ranking ads inside a campaign", span: 6,
      help: "For pairs of ads in the same campaign: how often each rule picked the one that really did better over the next weeks. A coin flip gets 50%.",
      body: (el) => {
        const rows = [["Oracle", rk.oracle], ["Last week's ROAS", rk.naive7], ["Last 4 weeks' ROAS", rk.naive28], ["Meta's own spend split", rk.meta_share]].filter((x) => ok(x[1]));
        if (!rows.length) { el.append(note("Not scored yet.")); return; }
        const box = h("div"); el.append(box);
        UI.charts.bars(box, rows.map(([label, value]) => ({ label, value })), { fmt: pct1, mark: { value: 0.5, label: "Coin flip" }, max: 1, label: "Share of ad pairs ranked right", labelCol: "Rule", valueCol: "Right" });
        el.append(note(`Scored on ${fmt.num(rk.pairs)} pairs of ads. Every rule is barely better than a coin flip, so treat Cut as a small test, not a verdict.`));
      } });

    const pools = rep.pools || [];
    const poolCard = K.card({ id: "or-a-pools", title: "Funnel pools", span: 6,
      help: "Every ad set is put in a pool by who it targets. Ads are only compared inside their own pool. Retargeting ROAS looks high because it reaches people who were about to buy.",
      body: pools.length ? h("div", { class: "tw" }, h("table", { class: "t or-t" },
        h("thead", null, h("tr", null, h("th", null, "Pool"), h("th", { class: "n" }, "Spend, 90 days"), h("th", { class: "n" }, "Revenue, 90 days"), h("th", { class: "n" }, "ROAS"), h("th", { class: "n" }, "Share of spend"))),
        h("tbody", null, pools.map((p) => h("tr", null, h("td", null, p.label || pretty(p.pool)), h("td", { class: "n" }, money(p.spend_90d)), h("td", { class: "n" }, money(p.revenue_90d)),
          h("td", { class: "n" }, rx(p.roas_90d)), h("td", { class: "n" }, pct(p.share))))))) : note("No pools yet.") });

    const sp = rep.splits || {};
    const dt = rep.data || {};
    const splitRow = (k, lbl, what) => (sp[k] ? h("tr", null, h("td", null, lbl), h("td", null, span(sp[k].from, sp[k].to)), h("td", { class: "n" }, fmt.num(sp[k].n)), h("td", null, what)) : null);
    const version = K.card({ id: "or-a-ver", title: "Version and test weeks", span: 6,
      body: h("div", null,
        stats([{ label: "Version", value: rep.version || "n/a", sub: rep.made_at ? `made ${dayY(rep.made_at)}` : null },
          { label: "Status", value: rep.promoted ? "In use" : "Not promoted", sub: rep.promotion_reason || null },
          ok(rep.seconds) ? { label: "Run time", value: `${Math.round(rep.seconds)}s` } : null,
          dt.from ? { label: "Data", value: span(dt.from, dt.to), sub: dt.entities ? `${fmt.num(dt.entities.campaign)} campaigns, ${fmt.num(dt.entities.ad)} ads` : null } : null]),
        h("div", { class: "tw" }, h("table", { class: "t or-t or-t-sm" },
          h("thead", null, h("tr", null, h("th", null, "Weeks"), h("th", null, "Dates"), h("th", { class: "n" }, "Mondays"), h("th", null, "Used for"))),
          h("tbody", null, splitRow("train", "Train", "tuning the knobs"), splitRow("validation", "Validation", "picking the winner and fitting the ranges"), splitRow("holdout", "Holdout", "the number we quote, read once"))))) });

    const lv = d.live || {};
    const ledger = K.card({ id: "or-a-led", title: "Live forecasts so far", span: 12,
      help: "Every day the Oracle saves its forecasts, then scores them once their days have passed and settled. This proves it live, not just on the past.",
      body: (lv.by || []).length ? h("div", { class: "tw" }, h("table", { class: "t or-t" },
        h("thead", null, h("tr", null, h("th", null, "Level"), h("th", { class: "n" }, "Days ahead"), h("th", { class: "n" }, "Scored"), h("th", { class: "n" }, "Oracle off by"), h("th", { class: "n" }, "Simple guess off by"), h("th", { class: "n" }, "Better than the guess by"), h("th", { class: "n" }, "Inside the range"))),
        h("tbody", null, lv.by.map((x) => h("tr", null, h("td", null, LEVEL[x.level] || pretty(x.level)), h("td", { class: "n" }, String(x.horizon)), h("td", { class: "n" }, fmt.num(x.n)),
          h("td", { class: "n" }, pct(x.wape)), h("td", { class: "n" }, pct(x.naive)), h("td", { class: "n" }, pct(x.skill)), h("td", { class: "n" }, pct(x.coverage80)))))))
        : note(lv.note || "No live forecast has been scored yet.") });

    stage.replaceChildren(head, h("div", { class: "k-grid" }, headline, overTime, ablation, matters, budget, rank, poolCard, version, ledger, ...learnedCards(rep, lv)));
  }

  /* ---------------------------------------------------------------- what data helps (the learner) */
  const GROUP = {
    recent: "Recent results (3 to 112 days)", funnel: "Clicks, add to cart, checkout, CPM", parent: "Campaign and pool trend",
    store: "Store sales, all channels", season: "Season, sales and festivals", budget: "Budget changes", structure: "Campaign set-up",
    placement: "Placements", audience: "Age and gender", creative: "Creative (format, copy, Gemini tags)", cost: "Gold price", horizon: "Forecast length",
  };
  const groupName = (g) => GROUP[g] || pretty(g || "");
  const MODEL_NAME = { oracle: "Structural model", learned: "Learner" };
  const pe = (v) => (ok(v) ? (+v * 100).toFixed(1) + "%" : "n/a");
  const pts = (v) => (ok(v) ? (Math.abs(+v) * 100).toFixed(1) + " pts" : "n/a");
  /* lower error is better: a positive drop means the source helped */
  const dropText = (drop) => (!ok(drop) ? "n/a" : Math.abs(drop) < 0.0005 ? "no change" : drop > 0 ? `${pts(drop)} better` : `${pts(drop)} worse`);
  const WORD = { roas: "ROAS", cpm: "CPM", ctr: "CTR", cpc: "CPC", aov: "order value", atc: "add to cart", cvr: "conversion", freq: "frequency",
    impr: "impressions", el: "", log: "", fmt: "format", pct: "%", inr: "", "10g": "per 10g", x: "×", ic: "checkout", pov: "POV", n: "count" };
  const FEAT = {
    planned_spend_ratio: "Planned spend vs recent spend", struct_roas_log: "Structural model's ROAS", age_log: "Days since it started",
    month_cos: "Time of year", month_sin: "Time of year (second part)", horizon_log: "Forecast length", discount_window: "Discount in the forecast days",
    last_budget_step: "Size of the last budget change", gold_26w_change: "Gold price change, 26 weeks", gold_4w_change: "Gold price change, 4 weeks",
    gold_inr_10g: "Gold price", orders_28d_log: "Orders, last 28 days", spend_28d_log: "Spend, last 28 days",
  };
  function featName(f) {
    if (FEAT[f]) return FEAT[f];
    const sur = /^(campaign_|pool_)?surprise_(\d+)d$/.exec(f || "");
    if (sur) return `${sur[1] === "campaign_" ? "Campaign's" : sur[1] === "pool_" ? "Pool's" : ""} last ${sur[2]} days vs forecast`.trim().replace(/^l/, "L");
    let t = String(f || "").replace(/_(\d+)_(\d+)(?=_|$)/, " $1 vs $2 days").replace(/_(\d+)d(?=_|$)/, " $1 days").replace(/_(\d+)w(?=_|$)/, " $1 weeks").replace(/_(\d+)(?=_|$)/, " $1 days");
    t = t.split(/[_\s]+/).map((w) => (w in WORD ? WORD[w] : w)).filter(Boolean).join(" ").replace(/\s+%/, "%").trim();
    return t ? t.charAt(0).toUpperCase() + t.slice(1) : String(f);
  }

  function stepChart(el, P) {
    const box = h("div", { class: "or-chart" });
    el.append(box);
    const draw = () => {
      box.replaceChildren();
      const vals = P.map((p) => p.v);
      const lo = Math.min(...vals), hi0 = Math.max(...vals), pad = Math.max((hi0 - lo) * 0.25, 0.002);
      const tk = UI.charts.ticks(Math.max(0, lo - pad), hi0 + pad, 4);
      const y0 = tk[0], y1 = tk[tk.length - 1];
      const W = Math.max(300, box.clientWidth || 520), H = 200, mt = 18, mb = 26, mr = 16;
      const ml = Math.max(...tk.map((v) => pe(v).length)) * 6.9 + 12;
      const X = (i) => ml + (P.length === 1 ? 0.5 : i / (P.length - 1)) * (W - ml - mr);
      const Y = (v) => mt + (1 - (v - y0) / ((y1 - y0) || 1)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", class: "or-svg", "aria-label": "Validation error as data sources are added one by one" });
      const ax = s("g", { class: "or-ax" });
      for (const v of tk) {
        svg.append(s("line", { class: "or-grid", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v) }));
        ax.append(s("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, pe(v)));
      }
      P.forEach((p, i) => ax.append(s("text", { x: X(i), y: H - 8, "text-anchor": P.length > 1 && i === 0 ? "start" : P.length > 1 && i === P.length - 1 ? "end" : "middle" }, i ? `+${i}` : "Start")));
      svg.append(ax);
      const d = P.map((p, i) => (i ? `H${X(i).toFixed(1)}V${Y(p.v).toFixed(1)}` : `M${X(0).toFixed(1)} ${Y(p.v).toFixed(1)}`)).join("");
      svg.append(s("path", { class: "or-ln", d }));
      P.forEach((p, i) => {
        const dot = s("circle", { class: "or-dot", cx: X(i), cy: Y(p.v), r: 3.5 });
        dot.addEventListener("pointermove", (e) => UI.tip.show(UI.tip.rows(i ? `Step ${i}: added ${p.label}` : p.label, [{ value: pe(p.v), name: "validation error", color: "var(--text)", rule: true }]), e.clientX, e.clientY));
        dot.addEventListener("pointerleave", () => UI.tip.hide());
        svg.append(dot, s("text", { class: "or-dot-l", x: X(i), y: Y(p.v) - 8, "text-anchor": P.length > 1 && i === 0 ? "start" : P.length > 1 && i === P.length - 1 ? "end" : "middle" }, pe(p.v)));
      });
      box.append(svg);
    };
    draw();
    if (window.ResizeObserver) { let w0 = box.clientWidth; new ResizeObserver(() => { if (Math.abs(box.clientWidth - w0) > 4) { w0 = box.clientWidth; draw(); } }).observe(box); }
  }

  function learnedCards(rep, live) {
    const L = rep.learned;
    const sec = h("div", { class: "or-sec" }, h("h3", null, "What data helps"),
      h("p", null, "On top of the main (structural) model sits a learner. It looks at every other kind of data we have and tries to correct the forecast. Each source is kept only if it lowers the error on the validation weeks."));
    if (!L || L.ok === false) {
      return [sec, K.card({ id: "or-a-ln-none", title: "The learner", span: 12, body: note((L && L.reason) || "The learner has not been built yet. Re-run the check to build it.") })];
    }
    const kept = new Set(L.groups || []);
    const base = ok(L.base_validation) ? +L.base_validation : null;

    /* 1. each source alone vs the structural model */
    const single = Object.entries(L.single_source || {}).filter(([, v]) => ok(v)).map(([g, v]) => ({ g, v: +v, drop: ok(base) ? base - v : null }))
      .sort((a, b) => (b.drop ?? -Infinity) - (a.drop ?? -Infinity));
    const maxAbs = Math.max(0.0005, ...single.map((r) => Math.abs(r.drop || 0)));
    const alone = K.card({ id: "or-a-ln-one", title: "Each data source on its own", span: 6,
      help: "The learner was given one source at a time. Lower error is better. A bar to the right means that source alone made the forecast better than the structural model; to the left, worse.",
      body: single.length ? h("div", null,
        h("p", { class: "or-p" }, `The structural model alone was off by ${pe(base)} on the validation weeks.`),
        h("div", { class: "or-dbars", role: "list" },
          h("div", { class: "or-dbar or-dbar-h", "aria-hidden": "true" }, h("span", null, "Source"), h("span", { class: "or-dbar-ends" }, h("span", null, "Worse"), h("span", null, "Better")), h("span", { class: "n" }, "Error"), h("span", { class: "n" }, "Change")),
          single.map((r) => {
            const w = ok(r.drop) ? (Math.abs(r.drop) / maxAbs) * 50 : 0;
            const good = (r.drop || 0) > 0;
            return h("div", { class: ["or-dbar", kept.has(r.g) ? "or-kept" : null], role: "listitem" },
              h("span", { class: "or-dbar-l" }, groupName(r.g), kept.has(r.g) ? badge("kept", "or-v-keep") : null),
              h("span", { class: "or-dbar-t" }, h("i", { class: "or-dbar-mid" }), h("i", { class: "or-dbar-b", style: `${good ? "left:50%" : `left:${50 - w}%`};width:${Math.max(w, 0.6)}%` })),
              h("span", { class: "n" }, pe(r.v)), h("span", { class: "n or-muted" }, dropText(r.drop)));
          })),
        note(kept.size ? `Kept: ${[...kept].map(groupName).join(", ")}. A source that helps alone can still be dropped if it adds nothing once the others are in.` : "No source beat the structural model, so none was kept."))
        : note("Not scored yet.") });

    /* 2. step line as sources are added in order */
    const sel = (L.selection || []).filter((x) => ok(x.validation)).slice().sort((a, b) => a.step - b.step);
    const P = sel.map((x) => ({ label: x.step === 0 || !x.added ? "Structural model alone" : groupName(x.added), v: +x.validation }));
    const steps = K.card({ id: "or-a-ln-steps", title: "Adding sources one by one", span: 6,
      help: "Each step adds the source that lowers the validation error most. It stops when no source helps any more.",
      body: (el) => {
        if (!P.length) { el.append(note("Not scored yet.")); return; }
        stepChart(el, P);
        el.append(h("div", { class: "tw" }, h("table", { class: "t or-t or-t-sm" },
          h("thead", null, h("tr", null, h("th", { class: "n" }, "Step"), h("th", null, "Added"), h("th", { class: "n" }, "Error"), h("th", { class: "n" }, "Change"))),
          h("tbody", null, P.map((p, i) => h("tr", null, h("td", { class: "n" }, i ? `+${i}` : "Start"), h("td", null, p.label),
            h("td", { class: "n" }, pe(p.v)), h("td", { class: "n" }, i ? dropText(P[i - 1].v - p.v) : "")))))));
        if (ok(L.alpha)) el.append(note(`Live, the learner's correction is used at ${pct(L.alpha)} strength, so it can only nudge the main forecast.`));
      } });

    /* 3. holdout: structural vs with the learner */
    const gain = ok(L.structural_mean) && ok(L.holdout_mean) ? +L.structural_mean - +L.holdout_mean : null;
    const aov = (rep.data && rep.data.aov) || L.aov;
    const hk = Object.keys(L.holdout || {}).filter((k) => ok(L.holdout[k])).sort((a, b) => {
      const [la, ha] = a.split(":"), [lb, hb] = b.split(":");
      return ["campaign", "adset", "ad"].indexOf(la) - ["campaign", "adset", "ad"].indexOf(lb) || +ha - +hb;
    });
    const holdout = K.card({ id: "or-a-ln-hold", title: "On the holdout weeks", span: 4,
      help: "The newest weeks, which neither model was tuned on. Error is the average across levels and forecast lengths.",
      body: h("div", null,
        stats([{ label: "Structural alone", value: pe(L.structural_mean), sub: bias(L.structural_bias) },
          { label: "With the learner", value: pe(L.holdout_mean), sub: bias(L.holdout_bias) }]),
        ok(gain) ? h("p", { class: "or-p" }, Math.abs(gain) < 0.0005
          ? `With the learner on top, the error did not change (${pe(L.holdout_mean)}).`
          : gain > 0 ? `With the learner on top, the error went from ${pe(L.structural_mean)} to ${pe(L.holdout_mean)}. So the learner helps by about ${pts(gain)}.`
            : `With the learner on top, the error went from ${pe(L.structural_mean)} to ${pe(L.holdout_mean)}. So the learner made it worse by ${pts(gain)}.`) : null,
        ok(L.holdout_bias) && ok(L.structural_bias) && Math.abs(L.holdout_bias) > Math.abs(L.structural_bias) + 0.01
          ? h("p", { class: "or-p" }, `But it is more one-sided: on average it is ${bias(L.holdout_bias).toLowerCase()}, against ${bias(L.structural_bias).toLowerCase()} for the structural model alone.`) : null,
        h("p", { class: "or-p" }, ok(aov)
          ? `Most of what is left is chance: one order is worth about ${money(aov)}, so a few lucky orders swing a week.`
          : "Most of what is left is chance: one order is a big share of a week's sales, so a few lucky orders swing a week."),
        hk.length ? h("details", { class: "or-more" }, h("summary", null, "By level"), h("div", { class: "tw" }, h("table", { class: "t or-t or-t-sm" },
          h("thead", null, h("tr", null, h("th", null, "Level"), h("th", { class: "n" }, "Days"), h("th", { class: "n" }, "Structural"), h("th", { class: "n" }, "With learner"))),
          h("tbody", null, hk.map((k) => { const [lv, hh] = k.split(":"); return h("tr", null, h("td", null, LEVEL[lv] || pretty(lv)), h("td", { class: "n" }, hh), h("td", { class: "n" }, pe((L.structural || {})[k])), h("td", { class: "n" }, pe(L.holdout[k]))); }))))) : null) });

    /* 4. champion vs challenger */
    const champ = !!L.live_champion;
    const bym = (live && live.by_model) || [];
    const champion = K.card({ id: "or-a-ln-champ", title: "Champion and challenger", span: 4,
      help: "Two models run side by side on live forecasts. Only one sets the numbers you see.",
      body: h("div", null,
        h("div", { class: "or-champ" }, h("span", { class: "or-stat-l" }, "In charge now"), badge(champ ? "Learner" : "Structural model", champ ? "or-v-cut" : "or-v-keep")),
        h("p", { class: "or-p" }, "The learner logs its own forecast every day. It takes over only when it beats the main model by 1 point on real results."),
        L.live_note ? callout(h("p", { class: "or-p" }, L.live_note)) : null,
        bym.length ? h("div", { class: "tw" }, h("table", { class: "t or-t or-t-sm" },
          h("thead", null, h("tr", null, h("th", null, "Model"), h("th", { class: "n" }, "Scored"), h("th", { class: "n" }, "Off by"))),
          h("tbody", null, bym.map((x) => h("tr", null, h("td", null, MODEL_NAME[x.model] || pretty(x.model)), h("td", { class: "n" }, fmt.num(x.n)), h("td", { class: "n" }, pe(x.wape)))))))
          : note("No live forecast from either model has been scored yet.")) });

    /* 5. top signals */
    const top = (L.gain || []).filter((g) => Array.isArray(g) && ok(g[1])).slice(0, 10);
    const gmax = Math.max(1e-9, ...top.map((g) => +g[1]));
    const feats = K.card({ id: "or-a-ln-feat", title: "Signals the learner leans on", span: 4,
      help: "The 10 signals that moved the learner's corrections most, as a share of all its splits. Leaning on a signal does not prove it causes sales.",
      body: top.length ? h("ol", { class: "or-feats" }, top.map(([f, v]) => h("li", { title: f },
        h("span", { class: "or-feat-l" }, featName(f)), h("span", { class: "or-feat-t" }, h("i", { style: `width:${Math.max(2, (+v / gmax) * 100)}%` })), h("span", { class: "n" }, pe(v)))))
        : note("No signals yet.") });

    return [sec, alone, steps, holdout, champion, feats];
  }

  /* ================================================================ TAB 5: EARLY SIGNALS (docs/prds/22-PRD-EARLY-SIGNALS.md)
     Which first-days numbers go with a better ROAS later. Reads GET /api/desk/oracle/early-signals only (read only, no
     pulls, no AI); one request per control change. Explanations sit behind (i), never as lines on the page. */
  const ES_KEY = "aib-oracle-early";
  const ES_LABEL = {
    ctr: "Click-through rate", cpm: "Cost per 1,000 views", cpc: "Cost per click", lpv_rate: "Clicks that loaded the page",
    cost_per_lpv: "Cost per page view", atc_rate: "Page views that added to cart", cost_per_atc: "Cost per add to cart",
    atc_per_1k: "Adds to cart per 1,000 views", ic_rate: "Carts that started checkout", cost_per_ic: "Cost per checkout started",
    frequency: "Times each person saw it", early_roas: "ROAS in the first days", hook_rate: "Video starts per view",
    hold_rate: "Watched to the end per view", avg_watch_s: "Average watch time", sale_share: "Share of first days on sale",
    p25_rate: "Plays watched to 25%", p50_rate: "Plays watched to 50%", p75_rate: "Plays watched to 75%",
  };
  const ES_SEG = { all: "All ads", video: "Video ads", static: "Static image ads", carousel: "Carousel ads", catalog: "Catalog (DPA) ads", dynamic: "Dynamic creative ads" };
  const ES_TARGET = { roas: "ROAS", poas: "POAS", profit: "Profit after ads", revenue: "Revenue", purchases: "Purchases", beat_be: "Beat break-even" };
  const ES_STRENGTH = { strong: "Strong link", moderate: "Moderate link", weak: "Weak link", none: "No clear link" };
  const ES_VERDICT = { strong: "good", moderate: "good", weak: "attention", none: "neutral" };
  const ES_COLS = [
    { key: "label", label: "Signal", help: "The number, worked out from the ad's first days with spend." },
    { key: "better", label: "Better", help: "Which way goes with a better result later: ▲ higher or ▼ lower." },
    { key: "cv_r2", label: "Explains", n: true, help: "How much of the ups and downs in the later result this one number explains, checked on ads it was not fitted on (5-fold cross-check)." },
    { key: "spearman", label: "Rank link", n: true, help: "Rank correlation from −1 to +1: do ads that rank higher on this number also rank higher later? 0 means no link." },
    { key: "p", label: "Evidence", help: "Clear: under 1 in 100 that a link this strong is chance. Likely: under 1 in 20. Unclear: more than that." },
    { key: "n", label: "Ads", n: true, help: "Ads that had this number in their first days." },
  ];

  function esPrefs() {
    let p = {};
    try { p = JSON.parse(store.get(ES_KEY) || "{}") || {}; } catch { p = {}; }
    return {
      segment: typeof p.segment === "string" && p.segment ? p.segment : "all",
      target: typeof p.target === "string" && p.target ? p.target : "roas",
      window: [3, 5, 7].includes(+p.window) ? +p.window : 3,
      horizon: [14, 28].includes(+p.horizon) ? +p.horizon : 28,
      level: ["ad", "adset", "campaign"].includes(p.level) ? p.level : "ad",
      mode: p.mode === "advanced" ? "advanced" : "basic",
    };
  }
  function esState() { return S.es || (S.es = { ...esPrefs(), data: null, feat: null, sort: { key: "cv_r2", desc: true } }); }
  function esSave() { const E = esState(); store.set(ES_KEY, JSON.stringify({ segment: E.segment, target: E.target, window: E.window, horizon: E.horizon, level: E.level, mode: E.mode })); }
  function esQuery() {
    const E = esState();
    return `/api/desk/oracle/early-signals?segment=${encodeURIComponent(E.segment)}&target=${encodeURIComponent(E.target)}`
      + `&window=${encodeURIComponent(E.window)}&horizon=${encodeURIComponent(E.horizon)}&level=${encodeURIComponent(E.level)}`;
  }
  function esSet(key, v) {
    const E = esState();
    if (E[key] === v) return;
    E[key] = v;
    if (key !== "mode") E.feat = null;
    esSave();
    if (key === "mode" && E.data) { UI.tip.hide(); drawEarly(STAGE); return; }   // the answer holds both views: no request
    mount();
  }

  /* numbers in their own units: inr (money), pct (a 0..1 share), x (a ratio), s (seconds), n (a count per 1,000) */
  function esFmt(v, unit) {
    if (!ok(v)) return "n/a";
    const x = +v, a = Math.abs(x);
    if (unit === "inr") return a < 100 && Math.round(x * 10) / 10 !== Math.round(x) ? (x < 0 ? MINUS : "") + fmt.sym() + (Math.round(a * 10) / 10).toFixed(1) : money(x);
    if (unit === "pct") return fmt.pct(x);
    if (unit === "x") return x.toFixed(2) + "×";
    if (unit === "s") return x.toFixed(1) + "s";
    if (unit === "n") return a < 10 ? x.toFixed(2) : a < 100 ? x.toFixed(1) : fmt.num(x);
    return a < 10 ? x.toFixed(2) : fmt.num(x);
  }
  const esRange = (lo, hi, unit) => (!ok(lo) && !ok(hi) ? "n/a" : `${esFmt(lo, unit)}–\u200b${esFmt(hi, unit)}`);
  const esExplains = (v) => (!ok(v) ? "n/a" : +v <= 0 ? "0%" : +v < 0.01 ? "<1%" : Math.round(+v * 100) + "%");
  const esP = (p) => (!ok(p) ? "n/a" : +p < 0.01 ? "clear" : +p < 0.05 ? "likely" : "unclear");
  const esRho = (v) => (ok(v) ? (+v > 0 ? "+" : +v < 0 ? MINUS : "") + Math.abs(+v).toFixed(2) : "n/a");
  const esDir = (better) => (better === "lower" ? "▼" : better === "higher" ? "▲" : "");

  /* how far plays got (25/50/75%) that the answer could not show: never pulled, or too few ads with it yet. Shown as
     words, never as 0. [] outside the video segment, where no video number is judged. */
  function esDepthMissing(d, shown, lv) {
    const vd = (d.data || {}).video_depth;
    if (!vd || !vd.applies) return [];
    const have = new Set(shown);
    const why = vd.pulled ? `Pulled from ${vd.since ? dayY(vd.since) : "recently"}; too few ${(lv || ES_LVL.ad)[1]} with it yet` : "Not pulled yet";
    return (vd.features || []).filter((f) => f && f.id && !have.has(f.id))
      .map((f) => ({ id: f.id, label: f.label || ES_LABEL[f.id] || pretty(f.id), why, pulled: !!vd.pulled }));
  }
  const ES_DEPTH_HELP = "Plays that reached 25%, 50% or 75% of the video, out of the 3-second plays (plays started when Meta gave no 3-second count). The next Meta pull asks for them; days pulled before that stay blank, not zero.";

  /* feature id -> {label, better, unit, control}: the answer's own words first, then the PRD's plain names */
  function esMeta(d) {
    const m = new Map();
    for (const x of [...(d.watch || []), ...(d.singles || [])]) if (x && x.feature && !m.has(x.feature)) m.set(x.feature, x);
    if (d.scatter && d.scatter.feature && !m.has(d.scatter.feature)) m.set(d.scatter.feature, d.scatter);
    return (f) => {
      const x = m.get(f) || {};
      return { label: x.label || ES_LABEL[f] || pretty(f), better: x.better || null, unit: x.unit || null, control: !!x.control || f === "sale_share" };
    };
  }

  async function mountEarly(stage, gen) {
    const E = esState();
    const body = h("div", { class: "or-es-body" });
    stage.replaceChildren(esControls(E.data && E.data.options), body);
    K.skeleton(body, "dashboard");
    let d;
    try { d = await api(esQuery()); } catch (e) { if (gen === GEN) failView(body, "Could not load the early signals", e, () => mount()); return; }
    if (gen !== GEN) return;
    if (d && d.hidden) { hiddenView(body, d); return; }
    if (!d || !d.ok) { K.emptyState(body, { art: "chart", title: "No early signals yet", hint: (d && (d.reason || d.error)) || "The Oracle needs ad data first." }); return; }
    const p = d.params || {};
    if (typeof p.segment === "string" && p.segment) E.segment = p.segment;
    if (typeof p.target === "string" && p.target) E.target = p.target;
    if (ok(p.window)) E.window = +p.window;
    if (ok(p.horizon)) E.horizon = +p.horizon;
    if (typeof p.level === "string" && p.level) E.level = p.level;
    esSave();
    E.data = d;
    drawEarly(stage);
  }

  function esControls(o) {
    const E = esState();
    o = o || {};
    const fld = (label, ctl, help) => h("div", { class: "or-es-fld" }, h("span", { class: "or-es-fl" }, label, help || null), ctl);
    let segs = (o.segments || []).filter((x) => x && x.id);
    if (!segs.length) segs = Object.keys(ES_SEG).map((id) => ({ id, label: ES_SEG[id], enough: true }));
    if (!segs.some((x) => x.id === E.segment)) segs = [{ id: E.segment, label: ES_SEG[E.segment] || pretty(E.segment) }, ...segs];
    const segSel = h("select", { class: "field", "aria-label": "Segment" }, segs.map((x) => h("option", {
      value: x.id, selected: x.id === E.segment || null, disabled: x.enough === false && x.id !== E.segment ? true : null,
    }, `${x.label || ES_SEG[x.id] || pretty(x.id)}${ok(x.ads) ? ` (${fmt.num(x.ads)} ${(ES_LVL[E.level] || ES_LVL.ad)[1]})` : ""}`)));
    segSel.addEventListener("change", () => esSet("segment", segSel.value));
    let tgts = (o.targets || []).filter((x) => x && x.id);
    if (!tgts.length) tgts = Object.keys(ES_TARGET).map((id) => ({ id, label: ES_TARGET[id] }));
    if (!tgts.some((x) => x.id === E.target)) tgts = [{ id: E.target, label: ES_TARGET[E.target] || pretty(E.target) }, ...tgts];
    const tgtSel = h("select", { class: "field", "aria-label": "Target" }, tgts.map((x) => h("option", { value: x.id, selected: x.id === E.target || null }, x.label || ES_TARGET[x.id] || pretty(x.id))));
    tgtSel.addEventListener("change", () => esSet("target", tgtSel.value));
    const cur = tgts.find((x) => x.id === E.target) || {};
    const tgtHelp = K.help({ title: cur.label || "Target", body: fmt.cur(cur.note || "What the later days are judged on. Break-even ROAS comes from your margin.") });
    const wins = (o.windows && o.windows.length ? o.windows : [3, 5, 7]).map(Number);
    const hors = (o.horizons && o.horizons.length ? o.horizons : [14, 28]).map(Number);
    const winBox = h("div"), horBox = h("div");
    UI.charts.segmented(winBox, wins.map((w) => ({ value: w, label: `${w} days` })), E.window, (v) => esSet("window", v), { label: "First days", small: true });
    UI.charts.segmented(horBox, hors.map((x) => ({ value: x, label: `Next ${x}` })), E.horizon, (v) => esSet("horizon", v), { label: "Judged over", small: true });
    const modeBox = h("div");
    UI.charts.segmented(modeBox, [{ value: "basic", label: "Basic" }, { value: "advanced", label: "Advanced" }], E.mode, (v) => esSet("mode", v), { label: "View", small: true });
    const lvls = (o.levels && o.levels.length ? o.levels : [{ id: "ad", label: "Ads" }, { id: "adset", label: "Ad sets" }, { id: "campaign", label: "Campaigns" }]);
    const lvlSel = h("select", { class: "field", "aria-label": "Judge" }, lvls.map((x) => h("option", { value: x.id, selected: x.id === E.level || null }, x.label || pretty(x.id))));
    lvlSel.addEventListener("change", () => esSet("level", lvlSel.value));
    return h("div", { class: "or-es-ctl" },
      fld("View", modeBox, K.help("Basic: plain links between each early number and the result later, red flags, and new ads to check. Advanced: which one, two or three numbers together explain the most, fitted and cross-checked.")),
      fld("Judge", lvlSel, K.help("Judge single ads, ad sets or campaigns, each from its own first day with spend. An ad set or campaign takes the format of its ad with the most spend.")),
      fld("Segment", segSel, K.help("One format. A segment needs at least 25 that qualify; smaller ones can't be picked.")),
      fld("Target", tgtSel, tgtHelp),
      fld("First days", winBox, K.help("The early window: the ad's first days with spend, counted from its first day with spend.")),
      fld("Judged over", horBox, K.help("The days right after the first days. The first days are never part of it, so an early number can't predict itself.")));
  }

  function drawEarly(stage) {
    const E = esState(), d = E.data;
    if (E.mode !== "advanced" && d.basic) { drawBasic(stage); return; }
    const meta = esMeta(d);
    const hd = d.headline || {};
    const none = hd.strength === "none" || !(hd.features || []).length;
    const cards = [none ? esNone(d) : esHeadline(d, meta), esWatch(d, meta), esCombos(d, meta)];
    const singles = esSingles(d, meta), scatter = esScatter(d, meta);
    if (singles && scatter) { cards.push(singles, scatter); }
    else if (singles || scatter) { const one = singles || scatter; one.dataset.span = "12"; cards.push(one); }
    cards.push(esCompare(d, meta));
    stage.replaceChildren(esControls(d.options), esHeader(d), h("div", { class: "k-grid" }, cards.filter(Boolean)));
  }

  function esHeader(d) {
    const dt = d.data || {}, hd = d.headline || {}, p = d.params || {};
    const ex = dt.excluded || {};
    const left = [["too_little_early_spend", "too little spend in the first days"], ["too_little_outcome_spend", "too little spend afterwards"],
      ["outcome_window_not_complete", "too new to judge"], ["other_segment", "in another segment"], ["other_campaign", "in other campaigns"]]
      .filter(([k]) => ok(ex[k]) && +ex[k] > 0).map(([k, t]) => `${fmt.num(ex[k])} ${t}`);
    const n = (hd.set && hd.set.length ? hd.set : hd.features || []).length;
    const strength = hd.strength || "none";
    return K.takeaway({
      id: "oracle-early", editable: false,
      numbers: [
        { id: "or-es-ads", label: "Ads used", value: ok(dt.ads_used) ? fmt.num(dt.ads_used) : "n/a", sub: ok(dt.ads_seen) ? `of ${fmt.num(dt.ads_seen)} seen` : null,
          help: `Ads with at least ${money(dt.min_early_spend)} spent in their first ${p.window || "few"} days and ${money(dt.min_outcome_spend)} in the ${p.horizon || ""} days after.` },
        { id: "or-es-r2", label: "Explains", value: esExplains(hd.cv_r2), sub: n ? `${n} signal${n > 1 ? "s" : ""} together` : null,
          help: "How much of the ups and downs in the later result the best set of early numbers explains, checked on ads it was not fitted on. It is a link, not proof of cause." },
        { id: "or-es-be", label: "Break-even ROAS", value: rx(dt.breakeven_roas), sub: "from your margin", help: "ROAS where gross profit equals ad spend. Beat break-even means the later days were above it." },
      ],
      verdict: ES_VERDICT[strength] || "neutral",
      status: ES_STRENGTH[strength] || pretty(strength),
      say: fmt.cur(hd.text || ""),
      notes: [dt.first_day ? `Data ${span(dt.first_day, dt.last_day)}${d.computed_at ? `, worked out ${dayY(d.computed_at)}${d.cached ? " (saved answer)" : ""}` : ""}.` : null,
        left.length ? `Left out: ${left.join(", ")}.` : null, d.how ? fmt.cur(d.how) : null].filter(Boolean),
    });
  }

  function esChip(f, meta, w) {
    const m = meta(f);
    const chip = h("span", { class: "or-es-chip" }, h("b", null, m.label),
      m.control ? h("span", { class: "or-es-dir" }, "control")
        : m.better ? h("span", { class: "or-es-dir" }, h("i", { "aria-hidden": "true" }, esDir(m.better)), `${m.better} is better`) : null);
    const th = w ? esThresholds(w, m) : null;
    if (m.control) K.tip(chip, "Allowed for, so sale days don't flatter an ad. Never a signal to watch.");
    else if (th) K.tip(chip, () => UI.tip.rows(m.label, th));
    return chip;
  }
  /* the good and bad edges: lower-is-better signals carry good_below / bad_above, higher-is-better ones good_above / bad_below */
  function esThresholds(w, m) {
    const unit = w.unit || m.unit;
    const rows = (w.better || m.better) === "higher"
      ? [ok(w.good_above) ? { value: `above ${esFmt(w.good_above, unit)}`, name: "good", color: "var(--up)" } : null,
        ok(w.bad_below) ? { value: `${esFmt(w.bad_below, unit)} or less`, name: "weak", color: "var(--down)" } : null]
      : [ok(w.good_below) ? { value: `${esFmt(w.good_below, unit)} or less`, name: "good", color: "var(--up)" } : null,
        ok(w.bad_above) ? { value: `above ${esFmt(w.bad_above, unit)}`, name: "weak", color: "var(--down)" } : null];
    const r = rows.filter(Boolean);
    return r.length ? r : null;
  }
  function esHeadline(d, meta) {
    const hd = d.headline || {};
    return K.card({ id: "or-es-head", title: "What to watch", span: 12,
      help: fmt.cur(d.how || "The best one, two or three early numbers together. A bigger set wins only if it explains at least 2 points more than a smaller one."),
      body: h("div", { class: "or-es-hl" }, h("p", { class: "or-es-hl-t" }, fmt.cur(hd.text || "")),
        h("div", { class: "or-es-chips" }, [...(hd.features || []), ...(hd.controls || []).filter((f) => !(hd.features || []).includes(f))]
          .map((f) => esChip(f, meta, (d.watch || []).find((w) => w && w.feature === f))))) });
  }
  function esNone(d) {
    const hd = d.headline || {};
    return K.card({ id: "or-es-none", span: 12, body: K.emptyState(null, { art: "calm", title: fmt.cur(hd.text || "No early number reliably predicts the result here.") }) });
  }

  function esWatch(d, meta) {
    const w = (d.watch || []).filter((x) => x && x.feature);
    if (!w.length) return null;
    const p = d.params || {};
    return K.card({ id: "or-es-watch", title: `Watch these in the first ${p.window || esState().window} days`, span: 12,
      help: "Ads are split into four equal groups by each number in their first days. Each bar is the share of that group that beat break-even ROAS in the days after. Hover a bar for the ads and the middle ROAS.",
      body: h("div", { class: "or-es-watch" }, w.map((x) => esWatchRow(x, meta, p))) });
  }
  function esWatchRow(x, meta, p) {
    const m = meta(x.feature);
    const unit = x.unit || m.unit;
    const QN = ["Lowest quarter", "Second quarter", "Third quarter", "Highest quarter"];
    const qs = (x.quartiles || []).slice().sort((a, b) => (+a.q || 0) - (+b.q || 0));
    const byRoas = qs.length > 0 && qs.every((q) => !ok(q.beat_be_share));
    const roasMax = Math.max(1e-9, ...qs.map((q) => (ok(q.median_outcome_roas) ? +q.median_outcome_roas : 0)));
    const bars = h("div", { class: "or-es-q", role: "list", "aria-label": `${byRoas ? "Middle ROAS later" : "Share that beat break-even"}, by quarter of ${m.label}` }, qs.map((q, i) => {
      // without a break-even ROAS the share is missing: the bars show the middle ROAS later instead
      const v = byRoas ? (ok(q.median_outcome_roas) ? Math.max(0, +q.median_outcome_roas) / roasMax : null)
        : ok(q.beat_be_share) ? Math.max(0, Math.min(1, +q.beat_be_share)) : null;
      const shown = byRoas ? rx(q.median_outcome_roas) : pct(v);
      const r = esRange(q.lo, q.hi, unit);
      const col = h("div", { class: "or-es-qc", role: "listitem", tabindex: "0", "aria-label": `${r.replace("\u200b", "")}: ${shown} ${byRoas ? "middle ROAS later" : "beat break-even"}` },
        h("b", { class: "num" }, shown),
        h("span", { class: "or-es-qt" }, h("i", { style: `height:${v === null ? 0 : Math.max(2, v * 100)}%` })),
        h("small", { class: "num" }, r));
      K.tip(col, () => UI.tip.rows(`${QN[(+q.q || i + 1) - 1] || "Quarter"}: ${r.replace("\u200b", "")}`, [
        byRoas ? null : { value: pct(v), name: "beat break-even later", color: "var(--c1)" },
        { value: rx(q.median_outcome_roas), name: p.horizon ? `middle ROAS, next ${p.horizon} days` : "middle ROAS later" },
        { value: fmt.num(q.ads), name: "ads" }].filter(Boolean)));
      return col;
    }));
    return h("div", { class: "or-es-wr" },
      h("div", { class: "or-es-wl" }, esChip(x.feature, meta, x), x.line ? h("p", null, fmt.cur(x.line)) : null),
      qs.length ? bars : null);
  }

  function esCombos(d, meta) {
    const c = d.combos || {};
    const cols = ["1", "2", "3"].map((k) => ({ k, rows: (c[k] || []).filter(Boolean).slice(0, 5) })).filter((x) => x.rows.length);
    if (!cols.length) return null;
    const key = (fs) => (fs || []).slice().sort().join("|");
    const hd = d.headline || {};
    const head = key(hd.set && hd.set.length ? hd.set : hd.features);
    const big = Math.max(0.05, ...cols.flatMap((x) => x.rows.flatMap((r) => (r.terms || []).map((t) => Math.abs(+t.std_coef || 0)))));
    return K.card({ id: "or-es-combos", title: "Best combinations", span: 12,
      help: "Every set of one, two and three early numbers was fitted across ads and scored on ads it was not fitted on. The top 5 of each size. Bars are the weight of each number in its set: ▲ more of it goes with a better result, ▼ less of it. Pairs that say the same thing are skipped.",
      body: h("div", { class: "or-es-cb" }, cols.map(({ k, rows }) => h("div", { class: "or-es-cbc" },
        h("h3", null, k === "1" ? "1 signal" : `${k} signals`),
        h("ol", { class: "or-es-cbl" }, rows.map((r, i) => esComboItem(r, i, meta, big, head && key(r.features) === head)))))) });
  }
  function esComboItem(r, i, meta, big, isHead) {
    const terms = (r.terms && r.terms.length ? r.terms : (r.features || []).map((f) => ({ feature: f })));
    const ex = h("span", { class: "or-es-ex" }, "explains ", h("b", { class: "num" }, esExplains(r.cv_r2)));
    K.tip(ex, () => UI.tip.rows("This set", [
      { value: esExplains(r.cv_r2), name: "explained, cross-checked", color: "var(--c1)", rule: true },
      { value: ok(r.r2) ? (+r.r2).toFixed(2) : "n/a", name: "R² on the ads it was fitted on" },
      { value: ok(r.adj_r2) ? (+r.adj_r2).toFixed(2) : "n/a", name: "adjusted R²" },
      { value: ok(r.max_vif) ? (+r.max_vif).toFixed(1) : "n/a", name: "largest overlap (VIF)" },
      { value: fmt.num(r.n), name: "ads" }]));
    return h("li", { class: ["or-es-ci", isHead && "or-es-on"] },
      h("div", { class: "or-es-ci-h" }, h("span", { class: "or-es-rank" }, String(i + 1)), ex),
      terms.map((t) => {
        const m = meta(t.feature), c = ok(t.std_coef) ? +t.std_coef : null;
        const w = c === null ? 0 : (Math.abs(c) / big) * 50;
        const row = h("div", { class: "or-es-term" },
          h("span", { class: "or-es-term-l" }, m.label),
          h("span", { class: "or-es-tb", "aria-hidden": "true" }, h("i", { class: "or-es-tb-mid" }),
            c === null ? null : h("i", { class: "or-es-tb-b", style: `${c >= 0 ? "left:50%" : `left:${50 - w}%`};width:${Math.max(w, 1)}%` })),
          h("span", { class: "or-es-tg" }, c === null ? "" : c >= 0 ? "▲" : "▼"));
        K.tip(row, () => UI.tip.rows(m.label, [
          { value: c === null ? "n/a" : (c > 0 ? "+" : c < 0 ? MINUS : "") + Math.abs(c).toFixed(2), name: c === null ? "weight" : c >= 0 ? "weight: more goes with better" : "weight: less goes with better", color: "var(--c1)" },
          { value: esP(t.p), name: "evidence" }]));
        return row;
      }));
  }

  function esSingles(d, meta) {
    const rows = (d.singles || []).filter((x) => x && x.feature);
    if (!rows.length) return null;
    const box = h("div", { class: "tw" });
    const draw = () => {
      const E = esState(), st = E.sort;
      const val = {
        label: (x) => meta(x.feature).label.toLowerCase(), better: (x) => x.better || "",
        cv_r2: (x) => (ok(x.cv_r2) ? +x.cv_r2 : -Infinity), spearman: (x) => (ok(x.spearman) ? Math.abs(+x.spearman) : -Infinity),
        p: (x) => (ok(x.p) ? -x.p : -Infinity), n: (x) => (ok(x.n) ? +x.n : -Infinity),
      }[st.key] || ((x) => x.cv_r2);
      const sorted = rows.slice().sort((a, b) => {
        const va = val(a), vb = val(b);
        const c = typeof va === "string" ? va.localeCompare(vb) : va - vb;
        return st.desc ? -c : c;
      });
      const head = ES_COLS.map((c) => {
        const on = st.key === c.key;
        const b = h("button", { type: "button", class: ["or-es-th", on && "on"], "aria-label": `Sort by ${c.label}` },
          c.label, h("span", { class: "or-es-arr", "aria-hidden": "true" }, on ? (st.desc ? "↓" : "↑") : ""));
        K.tip(b, c.help);
        b.addEventListener("click", () => {
          if (st.key === c.key) st.desc = !st.desc;
          else { st.key = c.key; st.desc = c.key !== "label" && c.key !== "better"; }
          UI.tip.hide();
          draw();
        });
        return h("th", { scope: "col", class: c.n ? "n" : null, "aria-sort": on ? (st.desc ? "descending" : "ascending") : null }, b);
      });
      const gone = esDepthMissing(d, rows.map((x) => x.feature));
      box.replaceChildren(h("table", { class: "t or-t or-es-tbl" },
        h("thead", null, h("tr", null, head)),
        h("tbody", null, sorted.map((x) => {
          const m = meta(x.feature);
          const tag = m.control ? h("span", { class: "or-tag" }, "control") : null;
          if (tag) K.tip(tag, "Used only to account for sale days. Never a signal to watch.");
          const pw = esP(x.p);
          return h("tr", null,
            h("td", { class: "or-es-sig" }, m.label, tag),
            h("td", null, x.better ? h("span", { class: "or-es-dir" }, h("i", { "aria-hidden": "true" }, esDir(x.better)), x.better) : "n/a"),
            h("td", { class: "n" }, h("b", null, esExplains(x.cv_r2))),
            h("td", { class: "n" }, esRho(x.spearman)),
            h("td", null, h("span", { class: `or-es-ev or-es-ev-${pw.replace("/", "")}` }, pw)),
            h("td", { class: "n" }, ok(x.n) ? fmt.num(x.n) : "n/a"));
        }), gone.map((g) => {
          const td = h("td", { class: "or-es-muted", colspan: String(ES_COLS.length - 1) }, g.why);
          K.tip(td, ES_DEPTH_HELP);
          return h("tr", { class: "or-es-depth-gone" }, h("td", { class: "or-es-sig or-es-muted" }, g.label), td);
        }))));
    };
    draw();
    return K.card({ id: "or-es-singles", title: "Every signal on its own", span: 6,
      help: "Each early number fitted alone against the later result. Click a column to sort.", body: box });
  }

  function esScatter(d, meta) {
    const sc = d.scatter;
    if (!sc || !(sc.points || []).length) return null;
    const m = meta(sc.feature);
    const p = d.params || {};
    return K.card({ id: "or-es-scatter", title: `${sc.label || m.label} against later ROAS`, span: 6,
      help: `Each dot is one ad: its ${(sc.label || m.label).toLowerCase()} in the first ${p.window || ""} days, against its ROAS in the ${p.horizon || ""} days after (log scale). Bigger dot, more spend. Hover a dot for the ad.`,
      body: (el) => esScatterChart(el, sc, (d.data || {}).breakeven_roas, p, sc.unit || m.unit, sc.label || m.label) });
  }
  function esScatterChart(el, sc, be, p, unit, xName, lab) {
    lab = lab || { good: "Beat break-even later", bad: "Did not", tip: "beat break-even" };
    const P = (sc.points || []).filter((q) => q && ok(q.x) && ok(q.y) && +q.y >= 0).map((q) => ({ ...q, x: +q.x, y: +q.y, sp: ok(q.spend) ? Math.max(0, +q.spend) : 0 }));
    const box = h("div", { class: "or-chart" });
    el.append(box);
    if (!P.length) { box.append(note("No ads to plot.")); return; }
    const xs = P.map((q) => q.x).sort((a, b) => a - b);
    const qx = (f) => xs[Math.max(0, Math.min(xs.length - 1, Math.round((xs.length - 1) * f)))];
    const logX = xs[0] > 0 && qx(0.95) / Math.max(1e-12, qx(0.05)) > 25;
    const LX = (v) => (logX ? Math.log10(v) : v);
    const LY = (v) => Math.log10(Math.max(0, v) + 0.1);
    const ymax = Math.max(1, ...P.map((q) => q.y), ok(be) ? +be : 0);
    const cand = [0, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500];
    const top = cand.find((t) => t >= ymax) || ymax;
    const yt = cand.filter((t) => t <= top && (t !== 0.5 || top <= 20));
    const spMax = Math.max(1, ...P.map((q) => q.sp));
    const ext = Math.max(...P.map((q) => LX(q.x))), exb = Math.min(...P.map((q) => LX(q.x)));
    const xLabel = `${xName}, first ${p.window || ""} days`.replace(/\s+days$/, " days");
    const yLabel = `ROAS, next ${p.horizon || ""} days`;
    const draw = () => {
      box.replaceChildren();
      const W = Math.max(300, box.clientWidth || 560), H = 280, mt = 18, mb = 36, mr = 14;
      const ml = Math.max(...yt.map((t) => esTick(t).length)) * 6.9 + 14;
      let x0 = exb, x1 = ext;
      if (x0 === x1) { x0 -= logX ? 0.5 : Math.abs(x0) * 0.1 || 1; x1 += logX ? 0.5 : Math.abs(x1) * 0.1 || 1; }
      const pad = (x1 - x0) * 0.05; x0 -= pad; x1 += pad;
      let xt;
      if (logX) {
        xt = [];
        for (let e = Math.floor(x0) - 1; e <= Math.ceil(x1) + 1; e++) for (const k of [1, 2, 5]) { const v = k * 10 ** e; if (Math.log10(v) >= x0 && Math.log10(v) <= x1) xt.push(v); }
      } else {
        xt = UI.charts.ticks(x0, x1, 4).filter((v) => v >= x0 && v <= x1);
      }
      const room = Math.max(2, Math.floor((W - ml - mr) / 72));
      if (xt.length > room) { const every = Math.ceil(xt.length / room); xt = xt.filter((_, i) => i % every === 0); }
      const X = (v) => ml + ((LX(v) - x0) / (x1 - x0 || 1)) * (W - ml - mr);
      const y0 = LY(0), y1 = LY(top);
      const Y = (v) => mt + (1 - (LY(v) - y0) / (y1 - y0 || 1)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", class: "or-svg",
        "aria-label": `${xLabel} against ${yLabel}, one dot per ad` });
      const ax = s("g", { class: "or-ax" });
      for (const t of yt) {
        svg.append(s("line", { class: "or-grid", x1: ml, x2: W - mr, y1: Y(t), y2: Y(t) }));
        ax.append(s("text", { x: ml - 8, y: Y(t) + 4, "text-anchor": "end" }, esTick(t)));
      }
      const xf = (v) => (unit === "pct" ? fmt.pct(v) : unit === "inr" ? money(v) : String(+(+v).toPrecision(3)) + (unit === "x" ? "×" : unit === "s" ? "s" : ""));
      xt.forEach((v) => ax.append(s("text", { x: X(v), y: H - 20, "text-anchor": "middle" }, xf(v))));
      ax.append(s("text", { class: "or-es-axl", x: W - mr, y: H - 4, "text-anchor": "end" }, xLabel + (logX ? " (log scale)" : "")));
      ax.append(s("text", { class: "or-es-axl", x: ml, y: 10, "text-anchor": "start" }, yLabel));
      svg.append(ax);
      if (ok(be) && +be <= top) svg.append(s("line", { class: "or-be", x1: ml, x2: W - mr, y1: Y(+be), y2: Y(+be) }));
      const dots = P.slice().sort((a, b) => b.sp - a.sp).map((q) => {
        const col = q.beat_be ? "var(--pos)" : "var(--neg)";
        const c = s("circle", { class: "or-es-dot", cx: X(q.x), cy: Y(q.y), r: 3 + Math.sqrt(q.sp / spMax) * 8, style: `fill:${col};stroke:${col}` });
        svg.append(c);
        return { q, c, col, cx: X(q.x), cy: Y(q.y) };
      });
      if (ok(be) && +be <= top) svg.append(s("text", { class: "or-be-l or-es-halo", x: W - mr - 4, y: Y(+be) - 6, "text-anchor": "end" }, `Break-even ${rx(be)}`));
      const hit = s("rect", { x: 0, y: 0, width: W, height: H, fill: "transparent", style: "cursor:crosshair" });
      svg.append(hit);
      let cur = null;
      const show = (dd, e) => {
        if (cur) cur.c.classList.remove("hot");
        cur = dd;
        if (!dd) { UI.tip.hide(); return; }
        dd.c.classList.add("hot");
        UI.tip.show(UI.tip.rows(dd.q.ad_name || dd.q.ad_id || "Ad", [
          { value: rx(dd.q.y), name: yLabel, color: dd.col },
          { value: esFmt(dd.q.x, unit), name: xLabel },
          { value: money(dd.q.spend), name: "spend" },
          { value: dd.q.beat_be ? "yes" : "no", name: lab.tip }]), e.clientX, e.clientY);
      };
      hit.addEventListener("pointermove", (e) => {
        const r = svg.getBoundingClientRect(), k = W / (r.width || W), px = (e.clientX - r.left) * k, py = (e.clientY - r.top) * k;
        let best = null, bd = 900;
        for (const dd of dots) { const q = (dd.cx - px) ** 2 + (dd.cy - py) ** 2; if (q < bd) { bd = q; best = dd; } }
        show(best, e);
      });
      hit.addEventListener("pointerleave", () => show(null));
      box.append(svg);
    };
    draw();
    if (window.ResizeObserver) { let w0 = box.clientWidth; new ResizeObserver(() => { if (Math.abs(box.clientWidth - w0) > 4) { w0 = box.clientWidth; draw(); } }).observe(box); }
    el.append(h("div", { class: "or-legend" },
      h("span", null, h("i", { class: "or-es-k or-es-k-pos" }), lab.good),
      h("span", null, h("i", { class: "or-es-k or-es-k-neg" }), lab.bad),
      h("span", null, h("i", { class: "or-es-k or-es-k-size" }), "Bigger dot, more spend"),
      ok(be) ? h("span", null, h("i", { class: "or-k-be" }), "Break-even") : null));
  }
  const esTick = (t) => (t === 0.5 ? "0.5×" : `${t}×`);

  function esCompare(d, meta) {
    const rows = (d.compare || []).filter((x) => x && x.segment);
    if (!rows.length) return null;
    const curSeg = (d.params || {}).segment || esState().segment;
    const name = (r) => r.label || ES_SEG[r.segment] || pretty(r.segment);
    return K.card({ id: "or-es-cmp", title: "Compare formats", span: 12,
      help: "One row per segment with enough ads: its best single early number and its best set. Click a row to open that segment.",
      body: h("div", { class: "tw" }, h("table", { class: "t or-t or-es-cmp" },
        h("thead", null, h("tr", null, h("th", null, "Segment"), th("Ads", "Ads that qualify in this segment."),
          h("th", null, "Best signal"), th("Explains", "How much the best single number explains, cross-checked."),
          h("th", null, "Best set"), th("Explains", "How much the best set of one to three numbers explains, cross-checked."))),
        h("tbody", null, rows.map((r) => {
          const on = r.segment === curSeg;
          const go = () => { if (!on) esSet("segment", r.segment); };
          const tr = h("tr", { class: ["or-es-cr", on && "or-best"], tabindex: "0", "aria-current": on ? "true" : null, "aria-label": on ? `${name(r)}, open now` : `Open ${name(r)}` },
            h("td", null, h("b", null, name(r))),
            h("td", { class: "n" }, ok(r.ads) ? fmt.num(r.ads) : "n/a"),
            h("td", null, r.best_single ? meta(r.best_single).label : "n/a"),
            h("td", { class: "n" }, esExplains(r.best_single_cv_r2)),
            h("td", { class: "or-es-set" }, (r.best_set || []).length ? r.best_set.map((f) => meta(f).label).join(" + ") : "n/a"),
            h("td", { class: "n" }, h("b", null, esExplains(r.best_set_cv_r2))));
          tr.addEventListener("click", go);
          tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
          return tr;
        })))) });
  }

  /* ---------------------------------------------------------------- the Basic view: plain links, red flags, new ads
     Reads d.basic from the same answer: correlations, flags {rule, buckets, check}, new {rows}, dots, compare. */
  const ES_LINK = { strong: "Strong", moderate: "Moderate", weak: "Weak", none: "No clear link" };
  const ES_LVL = { ad: ["ad", "ads"], adset: ["ad set", "ad sets"], campaign: ["campaign", "campaigns"] };
  const ES_STATUS = {
    likely_below: ["Likely below typical", "or-es-st-bad"], watch: ["Watch", "or-es-st-watch"],
    on_track: ["On track", "or-es-st-ok"], too_early: ["Too little spend yet", "or-es-st-early"],
  };
  function esOutFmt(v, unit) {
    if (!ok(v)) return "n/a";
    if (unit === "x") return rx(v);
    if (unit === "inr") return money(v);
    if (unit === "pct") return pct(v);
    return fmt.num(v);
  }
  const esCap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);

  function drawBasic(stage) {
    const E = esState(), d = E.data, b = d.basic || {};
    const lv = ES_LVL[(d.params || {}).level || E.level] || ES_LVL.ad;
    const rows = (b.correlations || []).filter((r) => r && r.feature);
    if (!E.feat || !rows.some((r) => r.feature === E.feat)) E.feat = rows.length ? rows[0].feature : null;
    const head = esBasicHeader(d, b, lv);
    if (!b.enough) {
      const none = K.card({ id: "or-es-none", span: 12, body: K.emptyState(null, { art: "calm", title: fmt.cur((b.headline || {}).text || "Not enough to judge yet.") }) });
      stage.replaceChildren(esControls(d.options), head, h("div", { class: "k-grid" }, [none, esGrid(d, b)].filter(Boolean)));
      return;
    }
    const detail = h("div", { class: "or-es-detail k-grid", style: "grid-column:1 / -1" });
    const drawDetail = () => { UI.tip.hide(); detail.replaceChildren(...[esQuarters(d, b, lv), esDots(d, b, lv)].filter(Boolean)); };
    const links = esLinks(d, b, lv, (f) => { E.feat = f; links.querySelectorAll && links.querySelectorAll(".or-es-lr").forEach((el) => el.classList.toggle("on", el.dataset.f === f)); drawDetail(); });
    drawDetail();
    stage.replaceChildren(esControls(d.options), head, h("div", { class: "k-grid" },
      [links, esFlags(d, b, lv), detail, esNew(d, b, lv), esGrid(d, b)].filter(Boolean)));
  }

  function esBasicHeader(d, b, lv) {
    const dt = d.data || {}, p = d.params || {}, hd = b.headline || {}, tg = b.target || {};
    const ex = dt.excluded || {};
    const left = [["too_little_early_spend", "too little spend in the first days"], ["too_little_outcome_spend", "too little spend afterwards"],
      ["outcome_window_not_complete", "too new to judge"], ["other_segment", "in another segment"], ["other_campaign", "in other campaigns"]]
      .filter(([k]) => ok(ex[k]) && +ex[k] > 0).map(([k, t]) => `${fmt.num(ex[k])} ${t}`);
    const chk = b.flags && b.flags.check;
    const typical = p.target === "beat_be"
      ? { id: "or-es-be", label: "Break-even ROAS", value: rx(dt.breakeven_roas), sub: "from your margin", help: "ROAS where gross profit equals ad spend." }
      : { id: "or-es-typ", label: `Typical ${tg.label || "result"} later`, value: esOutFmt(tg.typical, tg.unit), sub: `the middle ${lv[0]}, next ${p.horizon || ""} days`,
          help: `Half the ${lv[1]} did better than this over the ${p.horizon || ""} days after their first days, half did worse. "Above typical" means better than this.` };
    return K.takeaway({
      id: "oracle-early-basic", editable: false,
      headline: hd.text ? { text: fmt.cur(hd.text) } : null,
      numbers: [
        { id: "or-es-ads", label: `${esCap(lv[1])} used`, value: ok(dt.ads_used) ? fmt.num(dt.ads_used) : "n/a", sub: ok(dt.ads_seen) ? `of ${fmt.num(dt.ads_seen)} seen` : null,
          help: `${esCap(lv[1])} with at least ${money(dt.min_early_spend)} spent in their first ${p.window || "few"} days and ${money(dt.min_outcome_spend)} in the ${p.horizon || ""} days after.` },
        typical,
        { id: "or-es-held", label: "Red flags on newer " + lv[1], value: chk ? (chk.held ? "Held" : "Did not hold") : "n/a",
          sub: chk ? `${fmt.num(chk.test)} newest ${lv[1]}` : "not enough to check",
          help: `The red-flag rule was built again on the older ${lv[1]} only, then tried on the newest ones it never saw. Held means ${lv[1]} with red flags did at least 10 points worse there too.` },
      ],
      verdict: ES_VERDICT[hd.strength] || "neutral",
      status: ES_STRENGTH[hd.strength] || pretty(hd.strength || "none"),
      say: fmt.cur(hd.text || ""),
      notes: [dt.first_day ? `Data ${span(dt.first_day, dt.last_day)}${d.computed_at ? `, worked out ${dayY(d.computed_at)}${d.cached ? " (saved answer)" : ""}` : ""}.` : null,
        left.length ? `Left out: ${left.join(", ")}.` : null, b.how ? fmt.cur(b.how) : null].filter(Boolean),
    });
  }

  /* one row per early number: which way it goes with the later result, and how strongly (rank correlation) */
  function esLinks(d, b, lv, pick) {
    const E = esState(), p = d.params || {}, tg = b.target || {};
    const rows = (b.correlations || []).filter((r) => r && r.feature);
    const big = Math.max(0.3, ...rows.map((r) => Math.abs(+r.rho || 0)));
    const list = h("div", { class: "or-es-links", role: "list" }, rows.map((r) => {
      const rho = ok(r.rho) ? +r.rho : 0, none = r.link === "none";
      const w = (Math.abs(rho) / big) * 50;
      const dir = none ? "No clear link" : `${r.better === "higher" ? "Higher" : "Lower"} is better`;
      const tag = h("span", { class: "or-tag" }, r.stage_label || "");
      const odd = r.surprise ? h("span", { class: "or-es-odd" }, "why?") : null;
      if (odd) K.tip(odd, r.surprise);
      const row = h("div", { class: ["or-es-lr", none && "or-es-lr-none", r.feature === E.feat && "on"], role: "listitem", tabindex: "0", dataset: { f: r.feature },
        "aria-label": `${r.label}: ${dir}, rank correlation ${esRho(r.rho)}` },
        h("span", { class: "or-es-ll" }, h("b", null, r.label), tag, odd),
        h("span", { class: "or-es-ld" }, none ? dir : h("span", null, h("i", { "aria-hidden": "true" }, esDir(r.better)), dir)),
        h("span", { class: "or-es-tb", "aria-hidden": "true" }, h("i", { class: "or-es-tb-mid" }),
          h("i", { class: "or-es-tb-b", style: `${rho >= 0 ? "left:50%" : `left:${50 - w}%`};width:${Math.max(w, 0.6)}%` })),
        h("span", { class: "or-es-lv num" }, esRho(r.rho)),
        h("span", { class: `or-es-lw or-es-lw-${r.link}` }, ES_LINK[r.link] || r.link),
        h("span", { class: "or-es-ln num" }, fmt.num(r.n)));
      K.tip(row, () => UI.tip.rows(r.label, [
        { value: esRho(r.rho), name: "rank correlation, −1 to +1", color: "var(--c1)", rule: true },
        { value: ES_LINK[r.link] || r.link, name: "link" },
        { value: fmt.num(r.n), name: lv[1] },
        { value: fmt.cur(r.line || ""), name: "" }]));
      const go = () => pick(r.feature);
      row.addEventListener("click", go);
      row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
      return row;
    }), esDepthMissing(d, rows.map((r) => r.feature), lv).map((g) => {
      const row = h("div", { class: "or-es-lr or-es-lr-none or-es-depth-gone", role: "listitem", "aria-label": `${g.label}: ${g.why}` },
        h("span", { class: "or-es-ll" }, h("b", null, g.label), h("span", { class: "or-tag" }, "Video")),
        h("span", { class: "or-es-ld" }, g.why),
        h("span", { class: "or-es-tb", "aria-hidden": "true" }, h("i", { class: "or-es-tb-mid" })),
        h("span", { class: "or-es-lv num" }, "n/a"),
        h("span", { class: "or-es-lw or-es-lw-none" }, g.pulled ? "Too few yet" : "Not pulled yet"),
        h("span", { class: "or-es-ln num" }, ""));
      K.tip(row, ES_DEPTH_HELP);
      return row;
    }));
    const head = h("div", { class: "or-es-lr or-es-lh", "aria-hidden": "true" },
      h("span", null, "Early number"), h("span", null, "Which way"), h("span", { class: "or-es-lhb" }, h("span", null, "worse"), h("span", null, "better")),
      h("span", { class: "num" }, "Link"), h("span", null, ""), h("span", { class: "num" }, esCap(lv[1])));
    return K.card({ id: "or-es-links", title: `How each early number moves with later ${tg.label || "ROAS"}`, span: 12,
      help: `Rank correlation from −1 to +1 between each number in the first ${p.window || ""} days and the ${(tg.label || "result").toLowerCase()} over the next ${p.horizon || ""} days. Bars right of the middle: more of it goes with a better result. Left: less of it does. Strong is 0.4 or more, moderate 0.25, weak 0.1, and only if it is unlikely to be chance. Click a row to see its quarters and dots below.`,
      body: h("div", { class: "or-es-lwrap" }, head, list) });
  }

  function esFlags(d, b, lv) {
    const f = b.flags, p = d.params || {};
    if (!f || !(f.rule || []).length) {
      return K.card({ id: "or-es-flags", title: "Red flags", span: 12, body: K.emptyState(null, { art: "calm", title: "No number known before a sale has a clear enough link to flag here." }) });
    }
    const good = (b.target || {}).good || "ended above the typical one";
    const bk = (f.buckets || []).filter((x) => x);
    const names = (x) => (x.flags === 0 ? "No red flags" : x.plus ? `${x.flags} or more` : x.flags === 1 ? "1 red flag" : `${x.flags} red flags`);
    const bars = h("div", { class: "or-es-fb", role: "list" }, bk.map((x) => {
      const v = ok(x.good_share) ? Math.max(0, Math.min(1, +x.good_share)) : null;
      const row = h("div", { class: "or-es-fbr", role: "listitem", tabindex: "0", "aria-label": `${names(x)}: ${pct(v)} ${good}, ${fmt.num(x.ads)} ${lv[1]}` },
        h("span", { class: "or-es-fbl" }, names(x)),
        h("span", { class: "or-es-fbt" }, h("i", { class: x.flags >= 2 ? "bad" : x.flags === 1 ? "mid" : "ok", style: `width:${v === null ? 0 : Math.max(1, v * 100)}%` })),
        h("b", { class: "num" }, pct(v)),
        h("small", { class: "num" }, `${fmt.num(x.ads)} ${lv[1]}`));
      K.tip(row, () => UI.tip.rows(names(x), [
        { value: pct(v), name: good, color: "var(--c1)" },
        { value: rx(x.median_roas), name: `middle ROAS, next ${p.horizon || ""} days` },
        ok(x.beat_be_share) ? { value: pct(x.beat_be_share), name: "beat break-even" } : null,
        { value: fmt.num(x.ads), name: lv[1] }].filter(Boolean)));
      return row;
    }));
    const chk = f.check;
    return K.card({ id: "or-es-flags", title: `Red flags in the first ${p.window || ""} days`, span: 12,
      help: `A ${lv[0]} gets a red flag for each number below where it lands in the worst quarter of past ${lv[1]}. Up to ${f.rule.length} numbers known before any sale, strongest link first, skipping any that repeat a stronger one.${f.rule.some((x) => x.fixed) ? ` On video ${lv[1]}, plays watched to 75% is always checked: the bottom quarter gets a flag.` : ""} The bars show the share of past ${lv[1]} with that many flags that ${good}.`,
      body: h("div", { class: "or-es-fl2" },
        h("div", { class: "or-es-rules" }, h("h3", null, "A red flag is"), h("ul", null, f.rule.map((x) => h("li", null, fmt.cur(x.text))))),
        h("div", { class: "or-es-fbw" }, h("h3", null, `Share that ${good}`), bars,
          f.line ? h("p", { class: "or-es-fline" }, fmt.cur(f.line)) : null,
          chk ? h("p", { class: ["or-es-chk", chk.held ? "held" : "nothold"] }, h("b", null, chk.held ? "Held on newer " + lv[1] + ". " : "Did not hold on newer " + lv[1] + ". "),
            fmt.cur(chk.line || "")) : null)) });
  }

  function esQuarters(d, b, lv) {
    const E = esState(), p = d.params || {};
    const r = (b.correlations || []).find((x) => x.feature === E.feat);
    if (!r) return null;
    const good = (b.target || {}).good || "ended above the typical one";
    const QN = ["Lowest quarter", "Second quarter", "Third quarter", "Highest quarter"];
    const qs = (r.quartiles || []).slice().sort((a, c) => (+a.q || 0) - (+c.q || 0));
    const bars = h("div", { class: "or-es-q", role: "list", "aria-label": `Share that ${good}, by quarter of ${r.label}` }, qs.map((q, i) => {
      const v = ok(q.good_share) ? Math.max(0, Math.min(1, +q.good_share)) : null;
      const rr = esRange(q.lo, q.hi, r.unit);
      const col = h("div", { class: "or-es-qc", role: "listitem", tabindex: "0", "aria-label": `${rr.replace("\u200b", "")}: ${pct(v)}` },
        h("b", { class: "num" }, pct(v)),
        h("span", { class: "or-es-qt" }, h("i", { style: `height:${v === null ? 0 : Math.max(2, v * 100)}%` })),
        h("small", { class: "num" }, rr));
      K.tip(col, () => UI.tip.rows(`${QN[(+q.q || i + 1) - 1] || "Quarter"}: ${rr.replace("\u200b", "")}`, [
        { value: pct(v), name: good, color: "var(--c1)" },
        { value: rx(q.median_roas), name: `middle ROAS, next ${p.horizon || ""} days` },
        ok(q.beat_be_share) ? { value: pct(q.beat_be_share), name: "beat break-even" } : null,
        { value: fmt.num(q.ads), name: lv[1] }].filter(Boolean)));
      return col;
    }));
    return K.card({ id: "or-es-quarters", title: `${r.label}: four equal groups`, span: 4,
      help: `Past ${lv[1]} split into four equal groups by ${r.label.toLowerCase()} in their first ${p.window || ""} days, lowest on the left. Each bar is the share that ${good}. With no link, every bar sits near the overall share.`,
      body: h("div", { class: "or-es-qwrap" }, bars, r.line ? h("p", { class: "or-es-qline" }, fmt.cur(r.line)) : null,
        r.surprise ? h("p", { class: "or-es-qline or-es-muted" }, fmt.cur(r.surprise)) : null) });
  }

  function esDots(d, b, lv) {
    const E = esState(), p = d.params || {}, dt = d.dots || b.dots;
    const r = (b.correlations || []).find((x) => x.feature === E.feat);
    if (!r || !dt || !dt.units || !dt.x || !dt.x[r.feature]) return null;
    const xs = dt.x[r.feature];
    const sc = { feature: r.feature, label: r.label, unit: r.unit,
      points: dt.units.map((u, i) => ({ ad_id: u.id, ad_name: u.name, x: xs[i], y: u.roas, spend: u.spend, beat_be: u.good })).filter((q) => ok(q.x)) };
    const good = (b.target || {}).good || "ended above the typical one";
    return K.card({ id: "or-es-dots", title: `${r.label} against later ROAS`, span: 8,
      help: `Each dot is one ${lv[0]}: its ${r.label.toLowerCase()} in the first ${p.window || ""} days, against its ROAS in the ${p.horizon || ""} days after (log scale). Bigger dot, more spend. Hover a dot for its name.`,
      body: (el) => esScatterChart(el, sc, (d.data || {}).breakeven_roas, p, r.unit, r.label,
        { good: esCap(good), bad: "Did not", tip: good }) });
  }

  function esNew(d, b, lv) {
    const nw = b.new, f = b.flags, p = d.params || {};
    if (!nw || !f) return null;
    const rows = (nw.rows || []).filter(Boolean);
    const title = `New ${lv[1]} to check now`;
    const help = `${esCap(lv[1])} that started spending since ${nw.since ? dayY(nw.since) : "the last few days"} and still spent on the last day or the day before, checked against the red flags on their first ${p.window || ""} days so far. Two or more flags: likely below typical. These are odds from past ${lv[1]}, not a verdict.`;
    if (!rows.length) return K.card({ id: "or-es-new", title, span: 12, help, body: K.emptyState(null, { art: "calm", title: `No new ${lv[1]} in this segment started in the last ${(p.window || 3) + 7} days.` }) });
    const rule = f.rule || [];
    const good = (b.target || {}).good || "ended above the typical one";
    const tbl = h("table", { class: "t or-t or-es-new" },
      h("thead", null, h("tr", null, h("th", null, esCap(lv[0])), th("Day", "Days with spend so far, out of the first days."), th("Spend", "Spent so far in the first days."),
        rule.map((x) => th(x.label, `Red flag: ${x.text}.`)), th("Flags", "Red flags so far, out of the numbers that could be checked."), h("th", null, "Read"))),
      h("tbody", null, rows.map((r) => {
        const st = ES_STATUS[r.status] || [pretty(r.status), ""];
        const chip = h("span", { class: ["or-es-st", st[1]] }, st[0]);
        if (ok(r.past_good_share)) K.tip(chip, `Past ${lv[1]} with ${r.flags} red flag${r.flags === 1 ? "" : "s"}: ${pct(r.past_good_share)} ${good}${ok(r.past_units) ? ` (${fmt.num(r.past_units)} ${lv[1]})` : ""}.`);
        return h("tr", null,
          h("td", { class: "or-es-nm" }, h("b", null, r.name), r.campaign && lv[0] !== "campaign" ? h("small", null, r.campaign) : null),
          h("td", { class: "n" }, `${r.day} of ${r.of}`),
          h("td", { class: "n" }, money(r.spend)),
          rule.map((x) => {
            const v = (r.values || []).find((y) => y.feature === x.feature) || {};
            return h("td", { class: ["n", v.flag && "or-es-bad"] }, ok(v.value) ? esFmt(v.value, x.unit) : "n/a");
          }),
          h("td", { class: "n" }, `${r.flags} of ${r.checked}`),
          h("td", null, chip));
      })));
    return K.card({ id: "or-es-new", title, span: 12, help, body: h("div", { class: "tw" }, tbl) });
  }

  /* the same links for every segment at once: rows are early numbers, columns are segments */
  function esGrid(d, b) {
    const c = b.compare || {};
    const segs = (c.rows || []).filter((x) => x && x.segment);
    const feats = (c.features || []).filter(Boolean);
    if (!segs.length || !feats.length) return null;
    const cur = (d.params || {}).segment || esState().segment;
    const cell = (sg, f) => {
      const v = sg.rho ? sg.rho[f] : null, w = sg.link ? sg.link[f] : null;
      if (!ok(v)) return h("td", { class: "n or-es-gc" }, "n/a");
      const a = Math.min(1, Math.abs(+v) / 0.5);
      const td = h("td", { class: ["n", "or-es-gc", w === "none" && "or-es-gc-none"],
        style: w === "none" ? null : `background:color-mix(in srgb, var(--c1) ${Math.round(a * 38)}%, transparent)` }, esRho(v));
      K.tip(td, `${(c.labels || {})[f] || f}, ${sg.label}: ${esRho(v)} (${(ES_LINK[w] || w || "").toLowerCase()})`);
      return td;
    };
    const headCells = segs.map((sg) => {
      const on = sg.segment === cur;
      const go = () => { if (!on) esSet("segment", sg.segment); };
      const bt = h("button", { type: "button", class: ["or-es-gh", on && "on"], "aria-current": on ? "true" : null, "aria-label": on ? `${sg.label}, open now` : `Open ${sg.label}` }, sg.label, h("small", null, `${fmt.num(sg.units)}`));
      bt.addEventListener("click", go);
      return h("th", { scope: "col", class: "n" }, bt);
    });
    return K.card({ id: "or-es-grid", title: "Compare formats", span: 12,
      help: "The rank correlation of each early number with the later result, for every format with enough to judge. Darker means a stronger link; grey means no clear link. Click a format to open it.",
      body: h("div", { class: "tw" }, h("table", { class: "t or-t or-es-gt" },
        h("thead", null, h("tr", null, h("th", null, "Early number"), headCells)),
        h("tbody", null, feats.map((f) => h("tr", null, h("td", null, (c.labels || {})[f] || f), segs.map((sg) => cell(sg, f))))))) });
  }

  /* ================================================================ TAB 6: HOW IT WORKS */
  const LOOP = [
    ["Stand on an earlier day", "The Oracle picks a past Monday and hides everything after it. It may only use what was known that day: spend, sales, budgets, margins and the sale calendar."],
    ["Forecast what comes next", "From there it forecasts the next days for every campaign, ad set and ad: spend, revenue, ROAS and gross profit, each with a likely range."],
    ["Check the real result", "Then it looks at what really happened and measures how far off it was, by level, by how far ahead it looked, and by funnel pool."],
    ["Tune the knobs", "It tries small changes, such as how fast old days fade or how much a young ad borrows from its campaign. A change is kept only if it lowers the error on weeks it did not tune on."],
    ["Quote an honest number", "The newest weeks are kept aside and read once per version. That is the error shown on the Accuracy tab, next to a simple guess and a perfect-forecast floor."],
    ["Do it again every day", "From today on, every forecast is saved. Once its days have passed and the sales have settled, it is scored. A new version only replaces the old one if it wins."],
  ];
  const LIMITS = [
    ["Orders do not carry ad tags", "Revenue per ad is the sales Meta reports, not what the store saw.", "The Oracle forecasts Meta's reported sales. Gross profit is that revenue times your margin, minus spend."],
    ["Budget history is only kept per campaign", "Ad set budgets are not known.", "Budget dials work at the campaign level."],
    ["Targeting and creative tags are today's copy", "Settings may have been different in the past.", "Tags describe the creative, not its results, so they are safe to use. Funnel pools rarely change."],
    ["Sales keep arriving for a few days", "The newest days look worse than they will.", "Past checks never score the newest days, and live forecasts mark them as still settling."],
    ["Placement, age and gender splits are what Meta chose", "Meta moves spend at the edges, so the past cannot say what leaving one out would do.", "Each tick shows two bounds and is labelled a test idea. If you run it, the Oracle scores it later."],
    ["New creatives have no history", "Even Meta's own large study could explain only a small part of new-ad results before launch.", "A new creative gets a range and a hit rate from similar past ads, never one promise."],
    ["Few festivals each year", "One festival cannot set a campaign's festive lift.", "Sale and festival effects are learned for the whole account, with wide ranges."],
  ];
  const EARLY = [
    ["Split each ad's life in two", "Its first 3, 5 or 7 days with spend, then the next 14 or 28 days. Only the later days are judged, so an early number can never predict itself."],
    ["Basic: read the links", "Each early number gets a rank correlation with the later result: higher or lower is better, and how strongly. Past ads are split into four equal groups on it to show the odds plainly."],
    ["Basic: count red flags", "Up to four of the clearest numbers known before any sale become red flags at the worst quarter's edge. The rule is re-built on older ads and checked on the newest ones it never saw, then used on ads that started in the last few days."],
    ["Advanced: test every set", "Each one alone, then every pair and trio, is fitted across ads. The score is how much of the later result it explains on ads it was not fitted on."],
    ["Prefer the simpler set", "A bigger set wins only if it explains at least 2 points more than a smaller one."],
    ["Read it as odds", "A link is not proof of cause. When the best set explains under 5%, the tab says no early number predicts the result."],
  ];
  function drawHow(stage) {
    const loop = K.card({ id: "or-h-loop", title: "The loop", span: 12,
      body: h("ol", { class: "or-loop" }, LOOP.map(([t, x], i) => h("li", null, h("span", { class: "or-loop-k" }, String(i + 1)), h("div", null, h("b", null, t), h("p", null, x))))) });
    const pools = K.card({ id: "or-h-pools", title: "Funnel pools", span: 12,
      body: h("div", null,
        h("p", { class: "or-p" }, "Every ad set is put in a pool by who it reaches: prospecting (new people), retargeting (people who visited or added to cart), or past buyers. A campaign takes the pool where most of its money goes."),
        h("p", { class: "or-p" }, "Ads are only compared with ads in the same pool. Retargeting shows a high ROAS because it reaches people who were about to buy, so that ROAS is not a reason to do more of it. Retargeting ROAS is shown twice: as Meta reports it, and after a discount for sales that would have happened anyway."),
        h("p", { class: "or-p" }, "New concepts are for prospecting. The Oracle only suggests more retargeting when prospecting is already full and retargeting is a small share of spend.")) });
    const early = K.card({ id: "or-h-early", title: "Early signals", span: 12,
      help: "Which numbers from an ad's first days go with a better ROAS later, so a call can be made before purchases pile up.",
      body: h("ol", { class: "or-loop" }, EARLY.map(([t, x], i) => h("li", null, h("span", { class: "or-loop-k" }, String(i + 1)), h("div", null, h("b", null, t), h("p", null, x))))) });
    const limits = K.card({ id: "or-h-limits", title: "Honest limits", span: 12,
      help: "What the data can and cannot tell us, and what the Oracle does about it.",
      body: h("div", { class: "tw" }, h("table", { class: "t or-t or-limits" },
        h("thead", null, h("tr", null, h("th", null, "Limit"), h("th", null, "What it means"), h("th", null, "What we do"))),
        h("tbody", null, LIMITS.map(([a, b, c]) => h("tr", null, h("td", null, h("b", null, a)), h("td", null, b), h("td", null, c)))))) });
    const safe = K.card({ id: "or-h-safe", title: "What it will never do", span: 12,
      body: h("ul", { class: "or-bullets" },
        h("li", null, "It never changes a budget, pauses an ad or launches anything. Every slider and tick box is a what-if."),
        h("li", null, "The concept buttons only save files or a draft job in the Creative desk for you to check."),
        h("li", null, "It never spends money. Anything that would spend or publish needs your own click somewhere else.")) });
    stage.replaceChildren(h("div", { class: "k-grid" }, loop, pools, early, limits, safe));
  }

  /* ================================================================ shell */
  function mount() {
    if (!STAGE) return;
    const gen = ++GEN;
    UI.tip.hide();
    if (S.tab === "live") mountLive(STAGE, gen);
    else if (S.tab === "creative") mountCreative(STAGE, gen);
    else if (S.tab === "concepts") mountConcepts(STAGE, gen);
    else if (S.tab === "accuracy") mountAccuracy(STAGE, gen);
    else if (S.tab === "early") mountEarly(STAGE, gen);
    else drawHow(STAGE);
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    K.pageInfo(ABOUT);
    if (!TABS.some((t) => t.value === S.tab)) S.tab = "live";
    const tabs = h("div", { class: "or-tabs" });
    STAGE = h("div", { class: "or-stage" });
    ROOT.replaceChildren(h("div", { class: "or" }, tabs, STAGE));
    UI.charts.segmented(tabs, TABS, S.tab, (v) => { S.tab = v; store.set("aib-oracle-tab", v); mount(); }, { label: "Oracle sections" });
    requestAnimationFrame(() => {   // on a phone the tab row scrolls: keep the open tab in view
      const b = tabs.querySelector('[aria-pressed="true"]');
      if (b && tabs.scrollWidth > tabs.clientWidth) tabs.scrollLeft += Math.max(0, b.getBoundingClientRect().right - tabs.getBoundingClientRect().right + 12);
    });
    mount();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: ID, label: "Oracle", icon: ICON, render, about: ABOUT.body,
    keywords: "oracle forecast predict budget what if scenario keep cut ads new creative concepts accuracy backtest roas range break-even funnel pool early signals first days predict winning ad",
  });
})();
