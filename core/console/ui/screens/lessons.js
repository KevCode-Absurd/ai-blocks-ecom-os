/* Lessons: what has this account proven: what to kill, what to scale, how hard to push, who and what to show?
   Read from the stored history (GET /api/lessons), never from a fresh pull. "Recompute" posts /api/lessons/refresh.
   Linear direction (28 Nov): the metric header (spend in Kill, in Scale, the scale step, audiences never tried, firm
   creative cells; one status label; Recompute), then cards the person can move or hide (K.layout "lessons"):
     ks       kill or scale: every prospecting ad (spend on a log scale, bubble = spend, CPA up to 4x target), cut and scale lines
     mix      spend by zone (donut) and the rule's numbers
     effects  effect sizes with intervals: budget step bands (90%), audience types per doubling of spend (95%),
              firm creative cells (90%), each a bar from zero with its range
     coverage audience coverage grid (scaled, tested, under-tested, never tried); ideas and firm lists in drawers
     budget   every past budget change as a dot, the median per step size with its 90% range, the learned step
     curve    ROAS as an ad set's spend grows, per audience type
     elements creative element x age-gender heatmap (outlined = firm, faded = a hunch), the CTA share, lists in drawers
   Every explanation sits behind an (i). Charts draw at the card's width and redraw on resize; hover any mark. */
(() => {
  "use strict";
  const { h, fmt, hover, tip } = window.UI;
  const Kit = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19V5"/><path d="M4 19h16"/><circle cx="9" cy="14" r="1.6"/><circle cx="13" cy="10" r="1.6"/><circle cx="17" cy="7" r="1.6"/></svg>';
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const pct = (v) => ok(v) ? `${v >= 0 ? "+" : "−"}${Math.abs(Math.round(v * 100))}%` : "—";
  const pct0 = (v) => (ok(v) ? Math.round(v * 100) + "%" : "—");
  const arrow = (v) => (ok(v) ? (v >= 0 ? "▲ " : "▼ ") : "");
  const NS = "http://www.w3.org/2000/svg";
  const sv = (tag, attrs, text) => {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs) if (attrs[k] !== null && attrs[k] !== undefined) n.setAttribute(k, attrs[k]);
    if (text !== undefined) n.textContent = text;
    return n;
  };
  /** draw(width) now and whenever the box changes width */
  function fit(box, draw) {
    let w = 0;
    const go = () => { const nw = Math.round(box.clientWidth); if (nw > 0 && Math.abs(nw - w) > 1) { w = nw; draw(nw); } };
    if ("ResizeObserver" in window) new ResizeObserver(go).observe(box);
    requestAnimationFrame(go);
    setTimeout(go, 60);   // a timer too: rAF and ResizeObserver wait while the page is not painting (a background tab)
  }
  /** tooltip on an SVG mark */
  const tipOn = (node, fn) => {
    const show = (e) => tip.show(fn(), e.clientX, e.clientY);
    node.addEventListener("pointerenter", show); node.addEventListener("pointermove", show); node.addEventListener("pointerleave", () => tip.hide());
  };
  /** a "Table" toggle for a hand-drawn chart: swaps the chart box for a table (cols: [{label, n}], rows: [[text]]) */
  function tableBtn(box, build) {
    const b = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
    let tv = null;
    b.addEventListener("click", () => {
      const on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      box.hidden = on;
      if (on) {
        const t = build();
        tv = h("div", { class: "tview ls-tv" }, h("table", { class: "t" },
          h("thead", null, h("tr", null, t.cols.map((c) => h("th", { scope: "col", class: c.n ? "n" : null }, c.label)))),
          h("tbody", null, t.rows.map((r) => h("tr", null, r.map((v, i) => h("td", { class: t.cols[i] && t.cols[i].n ? "n" : null }, v)))))));
        box.after(tv);
      } else if (tv) { tv.remove(); tv = null; }
    });
    return b;
  }
  const list = (items, cls) => h("ul", { class: ["ls-list", cls] }, items.map((x) => h("li", null, x)));
  const drawer = (title, sub, body, label) => Kit.details({ title, sub, body: (b) => b.append(h("section", { class: "dr-sec" }, body)) }, label);
  const empty = (id, title, span, art = "chart") => { const c = Kit.card({ id, title, span }); Kit.emptyState(c.querySelector(".k-body"), { art, title: "Nothing to read yet" }); return c; };
  const ZW = { scale: "Scale", test: "Test", kill: "Kill" };
  const ZC = { scale: "var(--accent)", test: "var(--s4)", kill: "var(--neg)" };

  /* ------------------------------------------------------------------ the metric header */
  function header(d, recompute) {
    const KS = d.kill_scale || {}, Z = KS.zones || null, Bd = d.budget || {}, Lr = Bd.learned || {}, A = d.audiences || null, E = d.elements || null;
    const never = A ? A.coverage.filter((c) => c.verdict === "never tried").length : null;
    const firmAll = E && E.heat ? E.heat.filter((c) => c.firm).length : null;
    const killShare = Z ? Z.kill.share_of_spend : null;
    const bad = ok(killShare) && killShare >= 0.15;
    const errs = Object.entries(d.errors || {}).map(([k, v]) => `${k}: ${v}`);
    return Kit.takeaway({
      verdict: !Z ? "neutral" : bad ? "bad" : "good",
      status: !Z ? "No ads to read" : bad ? `${pct0(killShare)} of spend in Kill` : "Healthy split",
      say: Z ? `${Z.kill.ads} ${Z.kill.ads === 1 ? "ad" : "ads"} and ${fmt.inr(Z.kill.spend)} past the cut line. Scale holds ${fmt.pct(Z.scale.share_of_spend)}. In a healthy account, ${KS.healthy}.` : null,
      notes: errs,
      numbers: [
        Z ? { id: "ls-kill", label: "Spend in Kill", value: pct0(killShare), sub: `${Z.kill.ads} ads · ${fmt.inr(Z.kill.spend)}`,
          help: "Share of prospecting spend on ads past the cut line: their CPA is too high to be an ad that is really at target." } : null,
        Z ? { id: "ls-scale", label: "Spend in Scale", value: pct0(Z.scale.share_of_spend), sub: `${Z.scale.ads} ads`,
          help: `Share of prospecting spend on ads proven better than target. Healthy: ${KS.healthy}.` } : null,
        ok(Lr.step_pct) ? { id: "ls-step", label: "Scale step", value: `+${Lr.step_pct}%`, sub: Lr.source === "account" ? (Lr.firm ? "learned · firm" : "learned · not firm") : "default",
          help: Lr.why || "The budget raise the agent uses when it scales an ad set." } : null,
        A ? { id: "ls-never", label: "Never tried", value: `${never}/${A.coverage.length}`, sub: "audience types",
          help: "Audience types and settings this account has never spent on. Hover a square in Audience coverage for the test to run." } : null,
        E && E.heat ? { id: "ls-firm", label: "Firm creative cells", value: String(firmAll), sub: `${fmt.num(E.ads_with_labels)} labelled ads`,
          help: "Element × age-gender cells whose 90% range is clear of the group's average and that pass the false-discovery check." } : null,
      ].filter(Boolean),
      action: { label: "Recompute", onClick: recompute },
    });
  }

  /* ------------------------------------------------------------------ kill or scale (the hero) */
  function killScale(KS) {
    if (!KS || !KS.ads || !KS.ads.length) return empty("ks", "Kill or scale", 8, "search");
    const T4 = KS.target_cpa * 4;
    const box = h("div", { class: "ls-plot ls-ks" });
    const xs = KS.ads.map((a) => a.spend);
    const x0 = Math.log10(Math.max(1, Math.min(...xs) * 0.7)), x1 = Math.log10(Math.max(...xs, KS.target_cpa * 10) * 1.25);
    const maxSp = Math.max(...xs);
    const cut = KS.lines.filter((p) => ok(p.cut_cpa) && p.cut_cpa <= T4 * 1.5);
    const sc = KS.lines.filter((p) => ok(p.scale_cpa));
    fit(box, (W) => {
      const small = W < 560;
      const H = small ? 300 : 380, L = small ? 44 : 70, R = 14, T = 8, B = 38, strip = 26;
      const X = (v) => L + (Math.log10(Math.max(v, 1)) - x0) / (x1 - x0) * (W - L - R);
      const top = T + strip + 6;
      const Y = (c) => top + (1 - Math.min(c, T4) / T4) * (H - top - B);
      const svg = sv("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "ls-svg", role: "img",
        "aria-label": `Kill or scale: ${KS.ads.length} ads by spend and CPA, with the cut and scale lines` });
      if (cut.length) svg.append(sv("path", { class: "ls-z-kill", d: `M${X(cut[0].spend)},${top} ` + cut.map((p) => `L${X(p.spend)},${Y(p.cut_cpa)}`).join(" ") + ` L${W - R},${Y(cut[cut.length - 1].cut_cpa)} L${W - R},${top} Z` }));
      if (sc.length) svg.append(sv("path", { class: "ls-z-scale", d: `M${X(sc[0].spend)},${H - B} ` + sc.map((p) => `L${X(p.spend)},${Y(p.scale_cpa)}`).join(" ") + ` L${W - R},${Y(sc[sc.length - 1].scale_cpa)} L${W - R},${H - B} Z` }));
      svg.append(sv("rect", { x: L, y: T, width: W - L - R, height: strip, rx: 3, class: "ls-nostrip" }));
      if (!small) svg.append(sv("text", { x: W - R - 8, y: T + 17, class: "ls-ax", "text-anchor": "end" }, `No purchase, or CPA over 4× target (${fmt.inr(T4)})`));
      else svg.append(sv("text", { x: L - 6, y: T + 17, class: "ls-ax", "text-anchor": "end" }, "none"));
      for (const m of [0, 1, 2, 3, 4]) {
        const y = Y(KS.target_cpa * m);
        svg.append(sv("line", { x1: L, x2: W - R, y1: y, y2: y, class: m === 1 ? "ls-target" : "gridline" }));
        const k = (v) => (small && v >= 1000 ? `${fmt.sym()}${Math.round(v / 1000)}K` : fmt.inr(v));
        svg.append(sv("text", { x: L - 6, y: y + 3.5, class: ["ls-ax", m === 1 && "strong"].filter(Boolean).join(" "), "text-anchor": "end" }, m === 1 && !small ? `Target ${fmt.inr(KS.target_cpa)}` : k(KS.target_cpa * m)));
      }
      for (let e = Math.ceil(x0); e <= Math.floor(x1); e++) {
        const x = X(10 ** e);
        svg.append(sv("line", { x1: x, x2: x, y1: top, y2: H - B, class: "gridline" }));
        svg.append(sv("text", { x, y: H - B + 16, class: "ls-ax", "text-anchor": "middle" }, fmt.inr(10 ** e)));
      }
      svg.append(sv("text", { x: W - R, y: H - 4, class: "ls-ax", "text-anchor": "end" }, "Spend per ad, log scale"));
      svg.append(sv("text", { x: L, y: H - 4, class: "ls-ax", "text-anchor": "start" }, "CPA"));
      const path = (pts, key, cls) => pts.length && svg.append(sv("path", { d: "M" + pts.map((p) => `${X(p.spend).toFixed(1)},${Y(p[key]).toFixed(1)}`).join(" L"), class: cls }));
      path(cut, "cut_cpa", "ls-cut"); path(sc, "scale_cpa", "ls-scl");
      const zl = (x, y, cls, t, anchor = "start") => svg.append(sv("text", { x, y, class: "ls-zone " + cls, "text-anchor": anchor }, t));
      zl(W - R - 10, top + 22, "kill", "Kill", "end");
      zl(W - R - 10, H - B - 12, "scale", "Scale", "end");
      zl(L + 10, top + 20, "test", "Test");
      const jit = (i) => ((i * 37) % 11) - 5;
      const order = KS.ads.map((a, i) => [a, i]).sort((p, q) => q[0].spend - p[0].spend);
      for (const [a, i] of order) {
        const none = a.cpa === null || a.cpa > T4;
        const y = none ? T + strip / 2 + jit(i) * 0.9 : Y(a.cpa);
        const r = (small ? 2.6 : 3.2) + Math.sqrt(a.spend / maxSp) * (small ? 9 : 13);
        const c = sv("circle", { cx: X(a.spend).toFixed(1), cy: y.toFixed(1), r: r.toFixed(1), class: `ls-dot ${a.zone}`, style: `--d:${Math.min(i * 8, 400)}ms` });
        tipOn(c, () => tip.rows(a.ad, [
          { value: ZW[a.zone] || a.zone, color: ZC[a.zone] || "var(--s4)", name: a.ads > 1 ? `${a.ads} ads` : "" },
          { value: fmt.inr(a.spend), color: "transparent", name: "spent" },
          { value: a.cpa ? fmt.inr(a.cpa) : "no purchase", color: "transparent", name: `CPA · ${a.purchases} purchases` },
          { value: `${ok(KS.target_roas) ? arrow(a.roas - KS.target_roas) : ""}${fmt.roas(a.roas, { exact: true })}`, color: "transparent", name: "ROAS vs target" }]));
        svg.append(c);
      }
      box.replaceChildren(svg);
    });
    const legend = h("ul", { class: "legend ls-leg", "aria-label": "Legend" },
      ["scale", "test", "kill"].map((z) => h("li", null, h("i", { class: "k", style: { background: ZC[z], borderRadius: "50%" } }), ZW[z])),
      h("li", null, h("i", { class: "k dash" }), "Target CPA"));
    const tbl = tableBtn(box, () => ({ cols: [{ label: "Ad" }, { label: "Zone" }, { label: "Spend", n: true }, { label: "Purchases", n: true }, { label: "CPA", n: true }, { label: "ROAS", n: true }],
      rows: KS.ads.slice().sort((a, b) => b.spend - a.spend).map((a) => [a.ad, ZW[a.zone] || a.zone, fmt.inr(a.spend), fmt.num(a.purchases), a.cpa ? fmt.inr(a.cpa) : "—", fmt.roas(a.roas, { exact: true })]) }));
    return Kit.card({ id: "ks", title: "Kill or scale", span: 8, hero: true, sub: `${KS.ads.length} ads · ${KS.days || ""} days`, tools: [tbl],
      help: `Each bubble is one prospecting ad (bigger = more spend), ${fmt.date(KS.window[0])} to ${fmt.date(KS.window[1])}. Target CPA ${fmt.inr(KS.target_cpa)} comes from the ${KS.target_source}${KS.target_roas ? " " + fmt.roas(KS.target_roas, { exact: true }) : ""}. ` +
        `The cut line is the CPA where an ad truly at target would have under a ${Math.round((1 - KS.certainty) * 100)}% chance of so few purchases; the scale line is where it would have under a ${Math.round((1 - KS.certainty) * 100)}% chance of so many. In between: not sure yet, keep spending. An ad with no purchase is cut after ${fmt.inr(KS.no_purchase_kill_spend)}.`,
      body: (b) => b.append(legend, box) });
  }

  function mixCard(KS) {
    if (!KS || !KS.zones) return empty("mix", "Spend by zone", 4);
    const Z = KS.zones, box = h("div");
    Kit.charts.donut(box, ["scale", "test", "kill"].map((z) => ({ name: `${ZW[z]} (${Z[z].ads})`, value: Z[z].spend, color: ZC[z] })),
      { center: pct0(Z.kill.share_of_spend), sub: "in Kill", fmt: (v) => fmt.inr(v), size: 120, label: "Prospecting spend by kill, test and scale zone" });
    return Kit.card({ id: "mix", title: "Spend by zone", span: 4, help: `Prospecting spend split by where each ad sits. In a healthy account, ${KS.healthy}.`,
      body: (b) => b.append(box, Kit.stats([
        { label: "Target CPA", value: fmt.inr(KS.target_cpa), help: `From the ${KS.target_source}.` },
        { label: "No-sale cut", value: fmt.inr(KS.no_purchase_kill_spend), help: "An ad with no purchase is cut after this much spend." },
        { label: "Top 2% of ads", value: pct0(KS.top_2pct_share_of_spend), help: "Share of spend on the top 2% of ads by spend." },
        { label: "Sure", value: pct0(KS.certainty), help: "How sure the cut and scale lines are." },
      ])) });
  }

  /* ------------------------------------------------------------------ effect sizes with intervals */
  function effectRows(d) {
    const out = { budget: [], audience: [], creative: [] };
    const Bd = d.budget || {};
    for (const b of Bd.bands || []) if (ok(b.net_roas_change)) out.budget.push({ label: b.band === "cut" ? "Budget cut" : `Raise ${b.band}`, v: b.net_roas_change, lo: b.ci90_lo, hi: b.ci90_hi,
      n: `${b.changes} clean changes`, firm: !!b.firm, extra: ok(b.marginal_roas) ? `ROAS on the extra ${fmt.roas(b.marginal_roas, { exact: true })}` : null });
    const A = d.audiences || {};
    for (const [t, e] of Object.entries(A.elasticity || {})) out.audience.push({ label: t.replace(/_/g, " "), v: 2 ** e.roas_elasticity - 1, lo: 2 ** e.ci95[0] - 1, hi: 2 ** e.ci95[1] - 1,
      n: `${e.adsets} ad sets`, firm: (2 ** e.ci95[0] - 1) > 0 || (2 ** e.ci95[1] - 1) < 0 });
    const E = d.elements || {}, heat = (E.heat || []).filter((c) => ok(c.index));
    let cells = heat.filter((c) => c.firm);
    if (!cells.length) cells = heat.slice().sort((a, b) => Math.abs(b.index - 1) - Math.abs(a.index - 1)).slice(0, 12);
    for (const c of cells) out.creative.push({ label: `${c.value.replace(/_/g, " ")} · ${c.segment.replace("female", "F").replace("male", "M")}`, full: `${c.element} = ${c.value.replace(/_/g, " ")} · ${c.segment}`,
      v: c.index - 1, lo: ok(c.lo) ? c.lo - 1 : null, hi: ok(c.hi) ? c.hi - 1 : null, n: `${fmt.num(c.units)} ads · ${fmt.inr(c.spend)}`, firm: c.firm });
    for (const k of Object.keys(out)) out[k].sort((a, b) => b.v - a.v);
    return out;
  }
  const EFFECT = {
    budget: { label: "Budget steps", ci: "90%", what: "net ROAS change after the step", help: "Net change in ROAS in the 3 days after a budget change, against the week before, net of the rest of the account. Median per step size, bar = 90% range." },
    audience: { label: "Audiences", ci: "95%", what: "ROAS change per doubling of spend", help: "What doubling an ad set's weekly spend does to its ROAS, per audience type. Bar = 95% range." },
    creative: { label: "Creative", ci: "90%", what: "earned per ₹ vs the group's average ad", help: "Firm element × age-gender cells: what ads with this element earned per rupee against all ads shown to the same group (0% = average). Bar = 90% range." },
  };
  let effKind = null;
  function effectsCard(d) {
    const R = effectRows(d);
    const kinds = Object.keys(EFFECT).filter((k) => R[k].length);
    if (!kinds.length) return empty("effects", "Effect sizes", 8);
    if (!kinds.includes(effKind)) effKind = R.creative.some((r) => r.firm) ? "creative" : kinds[0];
    const box = h("div", { class: "ls-plot ls-eff" }), head = h("div", { class: "ls-effh" });
    function paint() {
      const rows = R[effKind], meta = EFFECT[effKind];
      head.replaceChildren(h("ul", { class: "legend", "aria-label": "Legend" },
        h("li", null, h("i", { class: "k", style: { background: "var(--accent)" } }), "Helps"),
        h("li", null, h("i", { class: "k", style: { background: "var(--neg)" } }), "Hurts"),
        h("li", null, h("i", { class: "k line", style: { background: "var(--text-2)" } }), `${meta.ci} range`)));
      const vals = rows.flatMap((r) => [r.v, r.lo, r.hi]).filter(ok);
      const mx = Math.max(0.05, ...vals.map(Math.abs));
      box.replaceChildren();
      fit(box, (W) => {
        const small = W < 520, lw = small ? Math.min(130, W * 0.38) : Math.min(220, W * 0.3), rw = 52, rh = 26, mt = 6, mb = 22;
        const H = mt + mb + rows.length * rh;
        const tk = window.UI.charts.ticks(-mx, mx, small ? 3 : 5);
        const lo = Math.min(tk[0], -mx), hi = Math.max(tk[tk.length - 1], mx);
        const X = (v) => lw + ((Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * (W - lw - rw);
        const svg = sv("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "ls-svg", role: "img", "aria-label": `Effect sizes: ${meta.what}` });
        for (const t of tk) {
          svg.append(sv("line", { x1: X(t), x2: X(t), y1: mt, y2: H - mb, class: t === 0 ? "ls-zero" : "gridline" }));
          svg.append(sv("text", { x: X(t), y: H - 6, class: "ls-ax", "text-anchor": "middle" }, pct(t)));
        }
        rows.forEach((r, i) => {
          const cy = mt + i * rh + rh / 2;
          const g = sv("g", { class: ["ls-ef", r.firm ? "firm" : "soft"].join(" "), tabindex: "0", "aria-label": `${r.full || r.label}: ${pct(r.v)}` });
          g.append(sv("rect", { x: 0, y: cy - rh / 2, width: W, height: rh, class: "ls-ef-bg" }));
          const name = r.label.length > (small ? 18 : 30) ? r.label.slice(0, small ? 17 : 29) + "…" : r.label;
          g.append(sv("text", { x: lw - 10, y: cy + 4, class: "ls-ef-l", "text-anchor": "end" }, name));
          g.append(sv("rect", { x: Math.min(X(0), X(r.v)), y: cy - 6, width: Math.max(1, Math.abs(X(r.v) - X(0))), height: 12, rx: 2, class: r.v >= 0 ? "ls-ef-b pos" : "ls-ef-b neg" }));
          if (ok(r.lo) && ok(r.hi)) {
            g.append(sv("line", { x1: X(r.lo), x2: X(r.hi), y1: cy, y2: cy, class: "ls-ef-ci" }));
            for (const v of [r.lo, r.hi]) g.append(sv("line", { x1: X(v), x2: X(v), y1: cy - 4, y2: cy + 4, class: "ls-ef-ci" }));
          }
          g.append(sv("text", { x: W - 4, y: cy + 4, class: "ls-ef-v", "text-anchor": "end" }, pct(r.v)));
          tipOn(g, () => tip.rows(r.full || r.label, [
            { value: `${arrow(r.v)}${pct(r.v)}`, color: r.v >= 0 ? "var(--accent)" : "var(--neg)", name: meta.what },
            ok(r.lo) ? { value: `${pct(r.lo)} to ${pct(r.hi)}`, color: "transparent", name: `${meta.ci} range` } : null,
            { value: r.firm ? "firm" : "not firm yet", color: "transparent", name: r.n },
            r.extra ? { value: r.extra, color: "transparent", name: "" } : null].filter(Boolean)));
          svg.append(g);
        });
        box.replaceChildren(svg);
      });
    }
    const seg = Kit.seg(kinds.map((k) => ({ value: k, label: `${EFFECT[k].label} ${R[k].length}` })), effKind, (v) => { effKind = v; paint(); const s0 = card.querySelector(".k-sub"); if (s0) s0.textContent = EFFECT[v].what; }, { small: true, label: "Lesson" });
    const tbl = tableBtn(box, () => ({ cols: [{ label: "Lesson" }, { label: "Effect", n: true }, { label: "Low", n: true }, { label: "High", n: true }, { label: "Firm" }, { label: "Based on" }],
      rows: R[effKind].map((r) => [r.full || r.label, pct(r.v), pct(r.lo), pct(r.hi), r.firm ? "yes" : "no", r.n]) }));
    const card = Kit.card({ id: "effects", title: "Effect sizes", span: 8, sub: EFFECT[effKind].what, tools: [seg.el, tbl],
      help: { title: "Effect sizes with intervals", body: Object.values(EFFECT).map((e) => `${e.label}: ${e.help}`).join(" ") + " Bars that clear the zero line with their whole range are firm." },
      body: (b) => b.append(head, box) });
    paint();
    return card;
  }

  /* ------------------------------------------------------------------ budget steps */
  function budgetCard(Bd) {
    if (!Bd || !Bd.bands) return empty("budget", "Budget steps", 6);
    const bands = Bd.bands.filter((b) => b.changes_all > 0);
    const Lr = Bd.learned || {};
    const box = h("div", { class: "ls-plot" });
    fit(box, (W) => {
      const small = W < 520;
      const H = small ? 240 : 270, L = 46, R = 8, T = 12, B = small ? 44 : 40;
      const lo = -1, hi = 1.5;
      const bw = (W - L - R) / bands.length;
      const Y = (v) => T + (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * (H - T - B);
      const svg = sv("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "ls-svg", role: "img", "aria-label": "Budget steps: net ROAS change after each past budget change, by step size" });
      svg.append(sv("rect", { x: L, y: Y(0), width: W - L - R, height: Y(-0.1) - Y(0), class: "ls-tol" }));
      for (const v of [-1, -0.5, 0, 0.5, 1, 1.5]) {
        svg.append(sv("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: v === 0 ? "ls-zero" : "gridline" }));
        svg.append(sv("text", { x: L - 6, y: Y(v) + 3.5, class: "ls-ax", "text-anchor": "end" }, pct(v)));
      }
      bands.forEach((b, i) => {
        const cx = L + bw * (i + 0.5);
        if (Lr.band === b.band) svg.append(sv("rect", { x: cx - bw / 2 + 2, y: T, width: bw - 4, height: H - T - B, rx: 4, class: "ls-learn" }));
        (Bd.steps || []).filter((x) => x.band === b.band && ok(x.net)).forEach((x, j) => {
          const c = sv("circle", { cx: cx + (((j * 53) % 29) - 14) * Math.min(1, bw / 90), cy: Y(x.net), r: small ? 2.2 : 2.8, class: x.clean ? "ls-bd clean" : "ls-bd" });
          tipOn(c, () => tip.rows(`${fmt.date(x.date, { year: true })} · ${x.name}`, [{ value: pct(x.step / 100), color: "transparent", name: `budget${x.n > 1 ? ` over ${x.n} changes` : ""}` },
            { value: `${arrow(x.net)}${pct(x.net)}`, color: "transparent", name: x.clean ? "ROAS after, net" : "ROAS after (not clean)" }]));
          svg.append(c);
        });
        if (ok(b.net_roas_change)) {
          if (ok(b.ci90_lo) && ok(b.ci90_hi)) svg.append(sv("line", { x1: cx, x2: cx, y1: Y(b.ci90_lo), y2: Y(b.ci90_hi), class: "ls-ci" }));
          svg.append(sv("line", { x1: cx - bw * 0.3, x2: cx + bw * 0.3, y1: Y(b.net_roas_change), y2: Y(b.net_roas_change), class: b.net_roas_change >= 0 ? "ls-med pos" : "ls-med neg" }));
          const hit = sv("rect", { x: cx - bw * 0.34, y: Y(b.net_roas_change) - 8, width: bw * 0.68, height: 16, class: "ls-hit" });
          tipOn(hit, () => tip.rows(`Step ${b.band} · ${b.changes} clean changes`, [
            { value: `${arrow(b.net_roas_change)}${pct(b.net_roas_change)}`, color: b.net_roas_change >= 0 ? "var(--accent)" : "var(--neg)", name: "net ROAS, median" },
            { value: `${pct(b.ci90_lo)} to ${pct(b.ci90_hi)}`, color: "transparent", name: "90% range" },
            { value: ok(b.marginal_roas) ? `${ok(Bd.breakeven_roas) ? arrow(b.marginal_roas - Bd.breakeven_roas) : ""}${fmt.roas(b.marginal_roas, { exact: true })}` : "—", color: "transparent", name: "ROAS on the extra spend vs b/e" },
            { value: ok(b.share_held) ? fmt.pct(b.share_held) : "—", color: "transparent", name: "held within 10%" }]));
          svg.append(hit);
        }
        svg.append(sv("text", { x: cx, y: H - B + 15, class: "ls-ax strong", "text-anchor": "middle" }, small ? b.band.replace("over ", ">").replace("%", "") : b.band));
        svg.append(sv("text", { x: cx, y: H - B + 29, class: "ls-ax", "text-anchor": "middle" }, small ? `${b.changes}` : `${b.changes} of ${b.changes_all}`));
      });
      box.replaceChildren(svg);
    });
    const tbl = tableBtn(box, () => ({ cols: [{ label: "Step" }, { label: "Clean", n: true }, { label: "Net ROAS", n: true }, { label: "90% range", n: true }, { label: "ROAS on extra", n: true }, { label: "Held", n: true }],
      rows: bands.filter((b) => b.band !== "cut").map((b) => [b.band, String(b.changes), `${arrow(b.net_roas_change)}${pct(b.net_roas_change)}`, ok(b.ci90_lo) ? `${pct(b.ci90_lo)} to ${pct(b.ci90_hi)}` : "—",
        ok(b.marginal_roas) ? fmt.roas(b.marginal_roas, { exact: true }) : "—", ok(b.share_held) ? fmt.pct(b.share_held) : "—"]) }));
    return Kit.card({ id: "budget", title: "Budget steps", span: 6, tools: [tbl],
      sub: ok(Lr.step_pct) ? `Step +${Lr.step_pct}% · ${Lr.source === "account" ? (Lr.firm ? "learned, firm" : "learned") : "default"}` : null,
      help: `Every past budget change (a run of same-direction changes within 3 days counts as one), and ROAS in the 3 days after against the week before, net of what the rest of the account did and of the usual fall after a lucky week. Solid dots are clean changes. The bar is the median per step size, the thin line its 90% range; the shaded band is within 10% of before. Break-even ROAS ${Bd.breakeven_roas ? fmt.roas(Bd.breakeven_roas, { exact: true }) : "—"}. ${Lr.why || ""}`,
      body: box });
  }

  /* ------------------------------------------------------------------ audiences */
  const LEVELS = ["under 0.5x", "0.5-0.8x", "usual (0.8-1.25x)", "1.25-2x", "2-4x", "over 4x"];
  const TYPE_C = { broad: "var(--c1)", lookalike: "var(--s5)", interest: "var(--s4)", retargeting: "var(--s6)", past_buyers: "var(--s3)", unknown: "var(--s2)" };
  const VERD = { scaled: "scaled", tested: "tested", "under-tested": "under", "never tried": "never" };
  function coverageCard(A) {
    if (!A) return empty("coverage", "Audience coverage", 4);
    const groups = {};
    A.coverage.forEach((c) => (groups[c.group] = groups[c.group] || []).push(c));
    const never = A.coverage.filter((c) => c.verdict === "never tried").length;
    const under = A.coverage.filter((c) => c.verdict === "under-tested").length;
    const cov = h("div", { class: "ls-cov", role: "list", "aria-label": "Audience coverage" }, Object.entries(groups).map(([g, items]) => h("div", { class: "ls-cov-g", role: "listitem" },
      h("span", { class: "ls-cov-h" }, g),
      h("span", { class: "ls-cov-c" }, items.map((c) => {
        const cell = h("i", { class: VERD[c.verdict] || "tested", tabindex: "0", "aria-label": `${c.family}: ${c.verdict}` });
        hover(cell, () => [...tip.rows(c.family, [{ value: c.verdict, color: c.verdict === "scaled" ? "var(--accent)" : c.verdict === "never tried" ? "transparent" : "var(--s4)" },
          ...(c.spend ? [{ value: fmt.inr(c.spend), color: "transparent", name: `spent · ${c.adsets} ad sets` }, { value: fmt.roas(c.roas, { exact: true }), color: "transparent", name: `ROAS · last ${c.last || "—"}` }] : [])]),
          c.idea ? h("div", { class: "t-p" }, "Test: " + c.idea) : null]);
        return cell;
      })))));
    const legend = h("div", { class: "ls-cov-k" }, [["scaled", "Scaled"], ["tested", "Tested"], ["under", "Under-tested"], ["never", "Never tried"]].map(([k, t]) => h("span", null, h("i", { class: k }), t)));
    const ideas = A.coverage.filter((c) => c.idea), firm = A.firm || {};
    const tools = [
      ideas.length ? drawer("Audiences to test", `${ideas.length} ideas`, list(ideas.map((c) => [h("b", null, c.family), " ", c.idea])), `${ideas.length} to test`) : null,
      (firm.better || []).length || (firm.worse || []).length ? drawer("Firm audience lessons", "Combinations firmly better or worse",
        h("div", null, (firm.better || []).length ? [h("h3", null, "Earns more"), list(firm.better, "pos")] : null, (firm.worse || []).length ? [h("h3", null, "Earns less"), list(firm.worse, "neg")] : null), "Firm") : null,
    ].filter(Boolean);
    return Kit.card({ id: "coverage", title: "Audience coverage", span: 4, sub: `${never} never tried${under ? ` · ${under} under` : ""}`, tools,
      help: "Which audience types and settings have been tried and which never were. Hover a square for its numbers and the test to run. " + (A.caveats || []).join(" "),
      body: (b) => b.append(cov, legend) });
  }

  function curveCard(A) {
    if (!A || !A.curve || !A.curve.length) return empty("curve", "ROAS as spend grows", 6);
    const types = [...new Set(A.curve.map((c) => c.type))].filter((t) => A.curve.filter((c) => c.type === t).length >= 3);
    const vals = A.curve.filter((c) => types.includes(c.type) && ok(c.index)).map((c) => c.index);
    const ymax = Math.min(2.5, Math.max(1.3, ...vals)), ymin = Math.max(0, Math.min(0.5, ...vals));
    const box = h("div", { class: "ls-plot" });
    fit(box, (W) => {
      const small = W < 520;
      const H = small ? 220 : 250, L = 40, R = small ? 74 : 96, T = 10, B = 34;
      const X = (lv) => L + (LEVELS.indexOf(lv) + 0.5) * (W - L - R) / LEVELS.length;
      const Y = (v) => T + (1 - (Math.max(ymin, Math.min(ymax, v)) - ymin) / (ymax - ymin)) * (H - T - B);
      const svg = sv("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "ls-svg", role: "img", "aria-label": "ROAS as an ad set's weekly spend grows, per audience type" });
      for (let v = Math.ceil(ymin * 4) / 4; v <= ymax + 1e-9; v += 0.25) {
        svg.append(sv("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: Math.abs(v - 1) < 1e-9 ? "ls-zero" : "gridline" }));
        svg.append(sv("text", { x: L - 6, y: Y(v) + 3.5, class: "ls-ax", "text-anchor": "end" }, v.toFixed(2) + "×"));
      }
      const SHORT = { "under 0.5x": "<0.5×", "usual (0.8-1.25x)": "usual", "over 4x": ">4×" };
      LEVELS.forEach((lv) => { if (!small || SHORT[lv]) svg.append(sv("text", { x: X(lv), y: H - B + 15, class: "ls-ax", "text-anchor": "middle" }, small ? SHORT[lv] : lv.replace("usual (0.8-1.25x)", "usual"))); });
      svg.append(sv("text", { x: L, y: H - 3, class: "ls-ax" }, "Week's spend vs the ad set's usual week"));
      const ends = [];
      types.forEach((t, k) => {
        const pts = LEVELS.map((lv) => A.curve.find((c) => c.type === t && c.level === lv)).filter((c) => c && ok(c.index));
        const col = TYPE_C[t] || `var(--s${(k % 5) + 2})`;
        const g = sv("g", { class: "ls-ser", style: `--col:${col}` });
        g.append(sv("path", { d: "M" + pts.map((p) => `${X(p.level).toFixed(1)},${Y(p.index).toFixed(1)}`).join(" L"), class: "ls-curve" }));
        pts.forEach((p) => {
          const c = sv("circle", { cx: X(p.level), cy: Y(p.index), r: 3.5, class: "ls-cdot" });
          tipOn(c, () => tip.rows(`${t} · ${p.level}`, [{ value: `${arrow(p.index - 1)}${p.index.toFixed(2)}×`, color: col, name: "its usual ROAS" },
            { value: `${ok(p.lo) ? p.lo.toFixed(2) : "—"}–${ok(p.hi) ? p.hi.toFixed(2) : "—"}`, color: "transparent", name: "90% range" },
            { value: String(p.adsets), color: "transparent", name: "ad sets" }]));
          g.append(c);
        });
        g.addEventListener("pointerenter", () => svg.classList.add("focus")); g.addEventListener("pointerleave", () => svg.classList.remove("focus"));
        svg.append(g);
        const last = pts[pts.length - 1];
        if (last) ends.push({ t, y: Y(last.index), x: X(last.level) });
      });
      ends.sort((a, b) => a.y - b.y);
      for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 12) ends[i].y = ends[i - 1].y + 12;   // labels do not collide
      ends.forEach((e) => svg.append(sv("text", { x: W - R + 8, y: e.y + 3.5, class: "ls-ax strong" }, e.t.replace(/_/g, " "))));
      box.replaceChildren(svg);
    });
    const tbl = tableBtn(box, () => ({ cols: [{ label: "Audience" }, ...LEVELS.map((lv) => ({ label: lv.replace("usual (0.8-1.25x)", "usual"), n: true }))],
      rows: types.map((t) => [t.replace(/_/g, " "), ...LEVELS.map((lv) => { const c = A.curve.find((x) => x.type === t && x.level === lv); return c && ok(c.index) ? c.index.toFixed(2) + "×" : "—"; })]) }));
    return Kit.card({ id: "curve", title: "ROAS as spend grows", span: 6, sub: "1.00× = usual", tools: [tbl],
      help: "Each line is an audience type. 1.00× = the ad set's usual ROAS. Read along: what happens to ROAS in weeks when the ad set spends more than usual.",
      body: box });
  }

  /* ------------------------------------------------------------------ creative elements */
  const SEG_ORDER = (sg) => { const [g, a] = sg.split(" "); return (g === "female" ? 0 : g === "male" ? 100 : 200) + (parseInt(a, 10) || 99); };
  function elementsCard(E) {
    if (!E || !E.heat || !E.heat.length) { const c = Kit.card({ id: "elements", title: "Creative elements by who saw them", span: 12 }); Kit.emptyState(c.querySelector(".k-body"), { art: "box", title: "No labelled creatives yet" }); return c; }
    const els = [...new Set(E.heat.map((c) => c.element))];
    let pick = els.includes("shot type") ? "shot type" : els.includes("shot (from v1 labels)") ? "shot (from v1 labels)" : els[0];
    const segs = [...new Set(E.heat.map((c) => c.segment))].sort((a, b) => SEG_ORDER(a) - SEG_ORDER(b));
    const box = h("div", { class: "ls-heatw" });
    const firmN = (e) => E.heat.filter((c) => c.element === e && c.firm).length;
    const chips = h("div", { class: "ls-chips", role: "group", "aria-label": "Element" }, els.map((e) => h("button", { class: "ls-chip", type: "button", "aria-pressed": String(e === pick), dataset: { el: e }, onclick: () => { pick = e; paint(); } },
      e, firmN(e) ? h("b", { class: "num" }, String(firmN(e))) : null)));
    const colour = (v) => {
      const t = Math.max(-1, Math.min(1, Math.log(v) / Math.log(2)));     // 0.5x .. 2x
      return t >= 0 ? `color-mix(in oklab, var(--accent) ${Math.round(8 + 62 * t)}%, var(--panel))` : `color-mix(in oklab, var(--neg) ${Math.round(8 + 55 * -t)}%, var(--panel))`;
    };
    function paint() {
      chips.querySelectorAll(".ls-chip").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.el === pick)));
      const cells = E.heat.filter((c) => c.element === pick);
      const spendOf = (v) => cells.filter((c) => c.value === v).reduce((x, c) => x + c.spend, 0);
      const values = [...new Set(cells.map((c) => c.value))].sort((a, b) => spendOf(b) - spendOf(a));
      const grid = h("table", { class: "ls-heat" },
        h("thead", null, h("tr", null, h("th", null, ""), ...segs.map((sg) => {
          const [g, a] = sg.split(" ");
          return h("th", { scope: "col", title: sg }, h("span", { class: "g" }, g === "female" ? "F" : g === "male" ? "M" : g), h("span", { class: "a" }, a || ""));
        }))),
        h("tbody", null, ...values.map((v) => h("tr", null, h("th", { scope: "row", title: v.replace(/_/g, " ") }, v.replace(/_/g, " ")), ...segs.map((sg) => {
          const c = cells.find((x) => x.value === v && x.segment === sg);
          if (!c || !ok(c.index)) return h("td", { class: "na" }, "");
          const td = h("td", { class: c.firm ? "firm" : "hunch", tabindex: c.firm ? "0" : null, style: { background: colour(c.index) } }, h("span", null, c.index.toFixed(2)));
          hover(td, () => tip.rows(`${pick} = ${v.replace(/_/g, " ")} · ${sg}`, [
            { value: `${arrow(c.index - 1)}${c.index.toFixed(2)}×`, color: c.index >= 1 ? "var(--accent)" : "var(--neg)", name: c.firm ? "firm" : "a hunch to test" },
            { value: `${ok(c.lo) ? c.lo.toFixed(2) : "—"}–${ok(c.hi) ? c.hi.toFixed(2) : "—"}`, color: "transparent", name: "90% range" },
            { value: fmt.inr(c.spend), color: "transparent", name: `${c.units} ads` }]));
          return td;
        })))));
      box.replaceChildren(grid);
    }
    paint();
    const cta = E.cta || {};
    const top = ok(cta.top_share_of_spend) ? cta.top_share_of_spend : null;
    const topName = cta.ads ? Object.entries(cta.ads).sort((a, b) => b[1] - a[1])[0][0] : null;
    const ctaEl = top !== null ? h("span", { class: "ls-cta", tabindex: "0" }, h("span", { class: "ls-cta-l" }, "CTA"), h("span", { class: "ls-cta-bar" }, h("i", { style: { width: (top * 100).toFixed(1) + "%" } })),
      h("b", { class: "num" }, pct0(top))) : null;
    if (ctaEl) Kit.tip(ctaEl, `${fmt.pct(top)} of spend on ${topName ? topName.replace(/_/g, " ").toLowerCase() : "one button"}${top > 0.8 ? ": untested" : ""}. ${cta.reading || ""}`);
    const tools = [ctaEl,
      (E.better || []).length || (E.worse || []).length ? drawer("Firm creative lessons", `${(E.better || []).length} earn more · ${(E.worse || []).length} earn less`,
        h("div", null, (E.better || []).length ? [h("h3", null, "Earns more"), list(E.better.slice(0, 20), "pos")] : null, (E.worse || []).length ? [h("h3", null, "Earns less"), list(E.worse.slice(0, 20), "neg")] : null), "Firm lessons") : null].filter(Boolean);
    const scale = h("div", { class: "ls-scale", "aria-hidden": "true" }, h("span", null, "0.5×"), h("i", { class: "n2" }), h("i", { class: "n1" }), h("i", { class: "z" }), h("i", { class: "p1" }), h("i", { class: "p2" }), h("span", null, "2×"),
      h("span", { class: "ls-scale-k" }, h("i", { class: "firm" }), "firm"), h("span", { class: "ls-scale-k" }, h("i", { class: "hunch" }), "hunch"));
    return Kit.card({ id: "elements", title: "Creative elements by who saw them", span: 12, sub: `${E.heat.filter((c) => c.firm).length} firm cells`, tools,
      help: `What is in the image or video (shot type, shoot style, talent, hook, offer, length...) against results for each age-gender group. Index = what ads with this element earned per rupee against all ads shown to the same group in the same month and funnel stage; 1.30 = 30% more. Outlined cells are firm (90% range clear of 1 and past the false-discovery check); faded cells are hunches. ${E.ads_with_labels} ads carry labels. ` + (E.caveats || []).join(" "),
      body: (b) => b.append(chips, box, scale) });
  }

  /* ------------------------------------------------------------------ the screen */
  function render(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    el.classList.add("ls");
    Kit.skeleton(el, "dashboard");
    return api("/api/lessons").then((d) => draw(el, d, ctx),
      (e) => { el.replaceChildren(); Kit.emptyState(el, { art: "chart", title: "Could not load Account lessons", action: { label: "Try again", onClick: () => render(el, ctx) } }); window.UI.toast(e.message, "err"); });
  }

  function draw(el, d, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    const recompute = async (ev) => {
      const b = ev && ev.currentTarget;
      if (b) { b.disabled = true; b.firstChild.textContent = "Recomputing…"; }
      try { await api("/api/lessons/refresh", { method: "POST", body: "{}" }); render(el, ctx); }
      catch (e) { window.UI.toast(e.message, "err"); if (b) { b.disabled = false; b.firstChild.textContent = "Recompute"; } }
    };
    el.replaceChildren(header(d, recompute));
    Kit.layout(el, "lessons", [killScale(d.kill_scale), mixCard(d.kill_scale), effectsCard(d), coverageCard(d.audiences), budgetCard(d.budget), curveCard(d.audiences), elementsCard(d.elements)]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "lessons", label: "Lessons", icon: ICON, render, keywords: "kill scale budget step audiences creative elements",
    about: "What this account's own history has proven: which ads to kill or scale, how big a budget step holds ROAS, which audiences were never tried, and which creative elements earn more for whom. Read from stored history; Recompute re-reads it." });
})();
