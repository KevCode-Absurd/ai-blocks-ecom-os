/* Lessons: what has this account proven: what to kill, what to scale, how hard to push, who and what to show?
   Read from the stored history (GET /api/lessons), never from a fresh pull. "Recompute" posts /api/lessons/refresh.
   1. Hero, kill or scale: every prospecting ad on one chart (spend on a log scale, bubble size = spend, CPA up to 4x
      target), with the cut and scale lines, and how much of the spend sits in each zone.
   2. Budget steps: every past budget change as a dot (net ROAS change after it), the median per step size, and the
      step the agent will use.
   3. Audiences: a coverage grid (scaled, tested, under-tested, never tried), ROAS as an ad set's spend grows per
      audience type, and what a doubling of spend does to ROAS.
   4. Creative elements: element x age-gender heatmap (outlined = firm, faded = a hunch), plus the CTA reading.
   Charts draw at the card's width and redraw on resize; hover on any mark for its numbers. */
(() => {
  "use strict";
  const { h, fmt, info, hover, tip } = window.UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19V5"/><path d="M4 19h16"/><circle cx="9" cy="14" r="1.6"/><circle cx="13" cy="10" r="1.6"/><circle cx="17" cy="7" r="1.6"/></svg>';
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const pct = (v) => ok(v) ? `${v >= 0 ? "+" : "−"}${Math.abs(Math.round(v * 100))}%` : "—";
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
  const section = (cls, title, tipText, right, ...kids) => h("section", { class: ["card", "ls-sec", cls] },
    h("div", { class: "card-h" }, h("h2", null, title), tipText ? info(tipText) : null, h("span", { class: "grow" }), right || null), ...kids);
  const take = (big, cls, label, line) => h("div", { class: "ls-take" }, h("b", { class: ["ls-take-v", cls] }, big), h("div", null, h("span", { class: "ls-take-l" }, label), line ? h("p", null, line) : null));
  const fold = (summary, ...kids) => h("details", { class: "ls-fold" }, h("summary", null, summary), ...kids);
  const calm = (t) => h("p", { class: "ls-calm" }, t);
  const ZW = { scale: "Scale", test: "Test", kill: "Kill" };

  /* ------------------------------------------------------------------ 1. kill or scale (the hero) */
  function killScale(K, again) {
    if (!K || !K.ads || !K.ads.length) return section("ls-hero", "Kill or scale", null, again, calm("No prospecting ads with spend in the window yet."));
    const Z = K.zones, T4 = K.target_cpa * 4;
    const killShare = Z.kill.share_of_spend, scaleShare = Z.scale.share_of_spend;
    const bad = killShare >= 0.15;
    const line = `${Z.kill.ads} ${Z.kill.ads === 1 ? "ad" : "ads"} and ${fmt.inr(Z.kill.spend)} past the cut line. ` +
      `Scale holds ${fmt.pct(scaleShare)}. In a healthy account, ${K.healthy}.`;

    const zbar = h("div", { class: "ls-zbar", role: "img", "aria-label": ["scale", "test", "kill"].map((z) => `${ZW[z]} ${fmt.pct(Z[z].share_of_spend)} of spend, ${Z[z].ads} ads`).join("; ") },
      ["scale", "test", "kill"].map((z) => {
        const seg = h("i", { class: z, style: { flexGrow: Math.max(Z[z].share_of_spend, 0.006) } });
        hover(seg, () => tip.rows(ZW[z], [{ value: fmt.pct(Z[z].share_of_spend), color: z === "kill" ? "var(--neg)" : z === "scale" ? "var(--pos)" : "var(--s4)", name: "of spend" },
          { value: fmt.inr(Z[z].spend), color: "var(--line-2)", name: `${Z[z].ads} ads` }]));
        return seg;
      }));
    const zlab = h("div", { class: "ls-zlab" }, ["scale", "test", "kill"].map((z) => h("span", { class: z }, h("i"), ZW[z], h("b", { class: "num" }, fmt.pct(Z[z].share_of_spend)), h("small", { class: "num" }, `${Z[z].ads} ads`))));
    const facts = h("dl", { class: "ls-facts" },
      h("div", null, h("dt", null, "Target CPA"), h("dd", { class: "num" }, fmt.inr(K.target_cpa))),
      h("div", null, h("dt", null, "No-sale cut"), h("dd", { class: "num" }, fmt.inr(K.no_purchase_kill_spend))),
      h("div", null, h("dt", null, "Top 2% of ads"), h("dd", { class: "num" }, fmt.pct(K.top_2pct_share_of_spend) + " of spend")),
      h("div", null, h("dt", null, "Sure"), h("dd", { class: "num" }, `${Math.round(K.certainty * 100)}%`)));

    const box = h("div", { class: "ls-plot ls-ks" });
    const xs = K.ads.map((a) => a.spend);
    const x0 = Math.log10(Math.max(1, Math.min(...xs) * 0.7)), x1 = Math.log10(Math.max(...xs, K.target_cpa * 10) * 1.25);
    const maxSp = Math.max(...xs);
    const cut = K.lines.filter((p) => ok(p.cut_cpa) && p.cut_cpa <= T4 * 1.5);
    const sc = K.lines.filter((p) => ok(p.scale_cpa));
    fit(box, (W) => {
      const small = W < 560;
      const H = small ? 320 : 420, L = small ? 44 : 70, R = 14, T = 8, B = 38, strip = 26;
      const X = (v) => L + (Math.log10(Math.max(v, 1)) - x0) / (x1 - x0) * (W - L - R);
      const top = T + strip + 6;
      const Y = (c) => top + (1 - Math.min(c, T4) / T4) * (H - top - B);
      const svg = sv("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "ls-svg", role: "img",
        "aria-label": `Kill or scale: ${K.ads.length} ads. ${line}` });
      // zones: kill above the cut line, scale below the scale line
      if (cut.length) svg.append(sv("path", { class: "ls-z-kill", d: `M${X(cut[0].spend)},${top} ` + cut.map((p) => `L${X(p.spend)},${Y(p.cut_cpa)}`).join(" ") + ` L${W - R},${Y(cut[cut.length - 1].cut_cpa)} L${W - R},${top} Z` }));
      if (sc.length) svg.append(sv("path", { class: "ls-z-scale", d: `M${X(sc[0].spend)},${H - B} ` + sc.map((p) => `L${X(p.spend)},${Y(p.scale_cpa)}`).join(" ") + ` L${W - R},${Y(sc[sc.length - 1].scale_cpa)} L${W - R},${H - B} Z` }));
      svg.append(sv("rect", { x: L, y: T, width: W - L - R, height: strip, rx: 3, class: "ls-nostrip" }));
      if (!small) svg.append(sv("text", { x: W - R - 8, y: T + 17, class: "ls-ax", "text-anchor": "end" }, `No purchase, or CPA over 4× target (${fmt.inr(T4)})`));
      else svg.append(sv("text", { x: L - 6, y: T + 17, class: "ls-ax", "text-anchor": "end" }, "none"));
      for (const m of [0, 1, 2, 3, 4]) {
        const y = Y(K.target_cpa * m);
        svg.append(sv("line", { x1: L, x2: W - R, y1: y, y2: y, class: m === 1 ? "ls-target" : "gridline" }));
        const k = (v) => (small && v >= 1000 ? `₹${Math.round(v / 1000)}K` : fmt.inr(v));
        svg.append(sv("text", { x: L - 6, y: y + 3.5, class: ["ls-ax", m === 1 && "strong"].filter(Boolean).join(" "), "text-anchor": "end" }, m === 1 && !small ? `Target ${fmt.inr(K.target_cpa)}` : k(K.target_cpa * m)));
      }
      for (let e = Math.ceil(x0); e <= Math.floor(x1); e++) {
        const x = X(10 ** e);
        svg.append(sv("line", { x1: x, x2: x, y1: top, y2: H - B, class: "gridline" }));
        svg.append(sv("text", { x, y: H - B + 16, class: "ls-ax", "text-anchor": "middle" }, fmt.inr(10 ** e)));
      }
      svg.append(sv("text", { x: W - R, y: H - 4, class: "ls-ax", "text-anchor": "end" }, "Spend per ad, log scale →"));
      svg.append(sv("text", { x: L, y: H - 4, class: "ls-ax", "text-anchor": "start" }, "↑ CPA"));
      const path = (pts, key, cls) => pts.length && svg.append(sv("path", { d: "M" + pts.map((p) => `${X(p.spend).toFixed(1)},${Y(p[key]).toFixed(1)}`).join(" L"), class: cls }));
      path(cut, "cut_cpa", "ls-cut"); path(sc, "scale_cpa", "ls-scale");
      const zl = (x, y, cls, t, anchor = "start") => svg.append(sv("text", { x, y, class: "ls-zone " + cls, "text-anchor": anchor }, t));
      zl(W - R - 10, top + 26, "kill", "KILL", "end");
      zl(W - R - 10, H - B - 12, "scale", "SCALE", "end");
      zl(L + 10, top + 22, "test", "TEST");
      if (cut.length > 3) { const p = cut[Math.min(Math.floor(cut.length / 3), cut.length - 1)]; svg.append(sv("text", { x: X(p.spend) + 6, y: Y(p.cut_cpa) - 6, class: "ls-lab kill" }, "cut line")); }
      if (sc.length > 3) { const p = sc[Math.floor(sc.length * 0.75)]; svg.append(sv("text", { x: X(p.spend), y: Y(p.scale_cpa) + 16, class: "ls-lab scale", "text-anchor": "middle" }, "scale line")); }
      // dots: biggest spend first so the small ones sit on top; size by spend
      const jit = (i) => ((i * 37) % 11) - 5;
      const order = K.ads.map((a, i) => [a, i]).sort((p, q) => q[0].spend - p[0].spend);
      for (const [a, i] of order) {
        const none = a.cpa === null || a.cpa > T4;
        const y = none ? T + strip / 2 + jit(i) * 0.9 : Y(a.cpa);
        const r = (small ? 2.6 : 3.2) + Math.sqrt(a.spend / maxSp) * (small ? 9 : 13);
        const c = sv("circle", { cx: X(a.spend).toFixed(1), cy: y.toFixed(1), r: r.toFixed(1), class: `ls-dot ${a.zone}`, style: `--d:${Math.min(i * 8, 400)}ms` });
        tipOn(c, () => tip.rows(a.ad, [
          { value: ZW[a.zone] || a.zone, color: a.zone === "kill" ? "var(--neg)" : a.zone === "scale" ? "var(--pos)" : "var(--s4)", name: a.ads > 1 ? `${a.ads} ads` : "" },
          { value: fmt.inr(a.spend), color: "var(--line-2)", name: "spent" },
          { value: a.cpa ? fmt.inr(a.cpa) : "no purchase", color: "var(--line-2)", name: `CPA · ${a.purchases} purchases` },
          { value: fmt.roas(a.roas, { exact: true }), color: ok(K.target_roas) && a.roas < K.target_roas ? "var(--neg)" : "var(--pos)", name: "ROAS" }]));
        svg.append(c);
      }
      box.replaceChildren(svg);
    });

    return h("section", { class: "card ls-hero", "aria-label": "Kill or scale" },
      h("div", { class: "ls-hero-l" },
        h("span", { class: "ls-k" }, `Kill or scale · ${K.days || ""} days`, info(`Each bubble is one prospecting ad (bigger = more spend), ${fmt.date(K.window[0])} to ${fmt.date(K.window[1])}. Target CPA ${fmt.inr(K.target_cpa)} comes from the ${K.target_source}${K.target_roas ? " " + fmt.roas(K.target_roas, { exact: true }) : ""}. ` +
          `The cut line is the CPA where an ad truly at target would have under a ${Math.round((1 - K.certainty) * 100)}% chance of so few purchases; the scale line is where it would have under a ${Math.round((1 - K.certainty) * 100)}% chance of so many. In between: not sure yet, keep spending. An ad with no purchase is cut after ${fmt.inr(K.no_purchase_kill_spend)}.`)),
        h("b", { class: ["ls-big", bad ? "neg-t" : null] }, String(Math.round(killShare * 100)), h("small", null, "%")),
        h("span", { class: "ls-big-s" }, "of prospecting spend sits in Kill"),
        h("p", { class: "ls-line" }, line),
        zbar, zlab, facts,
        again),
      h("div", { class: "ls-hero-r" }, box));
  }

  /* ------------------------------------------------------------------ 2. budget steps */
  function budget(Bd) {
    if (!Bd || !Bd.bands) return section("ls-budget", "Budget steps", null, null, calm("No budget changes in the activity log yet."));
    const bands = Bd.bands.filter((b) => b.changes_all > 0);
    const ups = bands.filter((b) => b.band !== "cut" && ok(b.net_roas_change));
    const held = ups.filter((b) => b.holds);
    const Lr = Bd.learned || {};
    let line;
    if (held.length) line = `Raises of ${held.map((b) => b.band).join(", ")} held ROAS here.`;
    else if (ups.length) { const v = ups.map((b) => b.net_roas_change); line = `No raise size held ROAS here: net ${pct(Math.max(...v))} to ${pct(Math.min(...v))} after each step.`; }
    else line = "Not enough clean raises to read yet.";

    const box = h("div", { class: "ls-plot" });
    fit(box, (W) => {
      const small = W < 520;
      const H = small ? 240 : 280, L = 46, R = 8, T = 12, B = small ? 44 : 40;
      const lo = -1, hi = 1.5;
      const bw = (W - L - R) / bands.length;
      const Y = (v) => T + (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * (H - T - B);
      const svg = sv("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "ls-svg", role: "img", "aria-label": `Budget steps. ${line}` });
      svg.append(sv("rect", { x: L, y: Y(0), width: W - L - R, height: Y(-0.1) - Y(0), class: "ls-tol" }));
      for (const v of [-1, -0.5, 0, 0.5, 1, 1.5]) {
        svg.append(sv("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: v === 0 ? "ls-zero" : "gridline" }));
        svg.append(sv("text", { x: L - 6, y: Y(v) + 3.5, class: "ls-ax", "text-anchor": "end" }, pct(v)));
      }
      bands.forEach((b, i) => {
        const cx = L + bw * (i + 0.5);
        if (Lr.band === b.band) svg.append(sv("rect", { x: cx - bw / 2 + 2, y: T, width: bw - 4, height: H - T - B, rx: 4, class: "ls-learn" }));
        Bd.steps.filter((d) => d.band === b.band && ok(d.net)).forEach((d, j) => {
          const c = sv("circle", { cx: cx + (((j * 53) % 29) - 14) * Math.min(1, bw / 90), cy: Y(d.net), r: small ? 2.2 : 2.8, class: d.clean ? "ls-bd clean" : "ls-bd" });
          tipOn(c, () => tip.rows(`${fmt.date(d.date, { year: true })} · ${d.name}`, [{ value: pct(d.step / 100), color: "var(--line-2)", name: `budget${d.n > 1 ? ` over ${d.n} changes` : ""}` },
            { value: pct(d.net), color: d.net >= 0 ? "var(--pos)" : "var(--neg)", name: d.clean ? "ROAS after, net" : "ROAS after (not clean)" }]));
          svg.append(c);
        });
        if (ok(b.net_roas_change)) {
          if (ok(b.ci90_lo) && ok(b.ci90_hi)) svg.append(sv("line", { x1: cx, x2: cx, y1: Y(b.ci90_lo), y2: Y(b.ci90_hi), class: "ls-ci" }));
          const m = sv("line", { x1: cx - bw * 0.3, x2: cx + bw * 0.3, y1: Y(b.net_roas_change), y2: Y(b.net_roas_change), class: b.net_roas_change >= 0 ? "ls-med pos" : "ls-med neg" });
          svg.append(m);
          const hit = sv("rect", { x: cx - bw * 0.34, y: Y(b.net_roas_change) - 8, width: bw * 0.68, height: 16, class: "ls-hit" });
          tipOn(hit, () => tip.rows(`Step ${b.band} · ${b.changes} clean changes`, [
            { value: pct(b.net_roas_change), color: b.net_roas_change >= 0 ? "var(--pos)" : "var(--neg)", name: "net ROAS, median" },
            { value: `${pct(b.ci90_lo)} to ${pct(b.ci90_hi)}`, color: "var(--line-2)", name: "90% range" },
            { value: ok(b.marginal_roas) ? fmt.roas(b.marginal_roas, { exact: true }) : "—", color: ok(b.marginal_roas) && ok(Bd.breakeven_roas) && b.marginal_roas >= Bd.breakeven_roas ? "var(--pos)" : "var(--neg)", name: "ROAS on the extra spend" },
            { value: ok(b.share_held) ? fmt.pct(b.share_held) : "—", color: "var(--line-2)", name: "held within 10%" }]));
          svg.append(hit);
        }
        svg.append(sv("text", { x: cx, y: H - B + 15, class: "ls-ax strong", "text-anchor": "middle" }, small ? b.band.replace("over ", ">").replace("%", "") : b.band));
        svg.append(sv("text", { x: cx, y: H - B + 29, class: "ls-ax", "text-anchor": "middle" }, small ? `${b.changes}` : `${b.changes} of ${b.changes_all}`));
      });
      box.replaceChildren(svg);
    });
    const rows = bands.filter((b) => b.band !== "cut").map((b) => h("tr", null, h("td", null, b.band), h("td", { class: "n" }, b.changes),
      h("td", { class: ["n", ok(b.net_roas_change) && (b.net_roas_change >= 0 ? "pos-t" : "neg-t")] }, pct(b.net_roas_change)), h("td", { class: "n" }, ok(b.ci90_lo) ? `${pct(b.ci90_lo)} to ${pct(b.ci90_hi)}` : "—"),
      h("td", { class: "n" }, ok(b.marginal_roas) ? fmt.roas(b.marginal_roas, { exact: true }) : "—"), h("td", { class: "n" }, ok(b.share_held) ? fmt.pct(b.share_held) : "—")));
    return section("ls-budget", "Budget steps", `Every past budget change (a run of same-direction changes within 3 days counts as one), and ROAS in the 3 days after against the week before, net of what the rest of the account did and of the usual fall after a lucky week. Solid dots are clean changes. The bar is the median per step size, the thin line its 90% range; the shaded band is within 10% of before. Break-even ROAS ${Bd.breakeven_roas ? fmt.roas(Bd.breakeven_roas, { exact: true }) : "—"}.`, null,
      take(`+${Lr.step_pct}%`, null, Lr.source === "account" ? (Lr.firm ? "scale step · learned here, firm" : "scale step · learned here, not firm yet") : "scale step · the default stands", line),
      Lr.why ? h("p", { class: "ls-why" }, Lr.why) : null,
      box,
      fold("By step size", h("div", { class: "tw" }, h("table", { class: "t" }, h("thead", null, h("tr", null, ...["Step", "Clean", "Net ROAS", "90% range", "ROAS on extra", "Held"].map((x, i) => h("th", { class: i ? "n" : null }, x)))), h("tbody", null, ...rows)))));
  }

  /* ------------------------------------------------------------------ 3. audiences */
  const LEVELS = ["under 0.5x", "0.5-0.8x", "usual (0.8-1.25x)", "1.25-2x", "2-4x", "over 4x"];
  const TYPE_C = { broad: "var(--c1)", lookalike: "var(--c2)", interest: "var(--c3)", retargeting: "var(--c4)", past_buyers: "var(--c5)", unknown: "var(--neutral)" };
  const VERD = { scaled: "scaled", tested: "tested", "under-tested": "under", "never tried": "never" };
  function audiences(A) {
    if (!A) return section("ls-aud", "Audiences", null, null, calm("No audience data yet."));
    const groups = {};
    A.coverage.forEach((c) => (groups[c.group] = groups[c.group] || []).push(c));
    const never = A.coverage.filter((c) => c.verdict === "never tried").length;
    const under = A.coverage.filter((c) => c.verdict === "under-tested").length;
    const cov = h("div", { class: "ls-cov", role: "list", "aria-label": "Audience coverage" }, Object.entries(groups).map(([g, list]) => h("div", { class: "ls-cov-g", role: "listitem" },
      h("span", { class: "ls-cov-h" }, g),
      h("span", { class: "ls-cov-c" }, list.map((c) => {
        const cell = h("i", { class: VERD[c.verdict] || "tested", tabindex: "0", "aria-label": `${c.family}: ${c.verdict}` });
        hover(cell, () => [...tip.rows(c.family, [{ value: c.verdict, color: c.verdict === "scaled" ? "var(--text)" : c.verdict === "never tried" ? "var(--line-2)" : "var(--s4)" },
          ...(c.spend ? [{ value: fmt.inr(c.spend), color: "var(--line-2)", name: `spent · ${c.adsets} ad sets` }, { value: fmt.roas(c.roas, { exact: true }), color: "var(--line-2)", name: `ROAS · last ${c.last || "—"}` }] : [])]),
          c.idea ? h("div", { class: "t-p" }, "Test: " + c.idea) : null]);
        return cell;
      })))));
    const legend = h("div", { class: "ls-cov-k" }, [["scaled", "Scaled"], ["tested", "Tested"], ["under", "Under-tested"], ["never", "Never tried"]].map(([k, t]) => h("span", null, h("i", { class: k }), t)));
    const ideas = A.coverage.filter((c) => c.idea);

    // ROAS as spend grows, per audience type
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
      svg.append(sv("text", { x: L, y: H - 3, class: "ls-ax" }, "Week's spend vs the ad set's usual week →"));
      const ends = [];
      types.forEach((t, k) => {
        const pts = LEVELS.map((lv) => A.curve.find((c) => c.type === t && c.level === lv)).filter((c) => c && ok(c.index));
        const col = TYPE_C[t] || `var(--c${(k % 6) + 1})`;
        const g = sv("g", { class: "ls-ser", style: `--col:${col}` });
        g.append(sv("path", { d: "M" + pts.map((p) => `${X(p.level).toFixed(1)},${Y(p.index).toFixed(1)}`).join(" L"), class: "ls-curve" }));
        pts.forEach((p) => {
          const c = sv("circle", { cx: X(p.level), cy: Y(p.index), r: 3.5, class: "ls-cdot" });
          tipOn(c, () => tip.rows(`${t} · ${p.level}`, [{ value: p.index.toFixed(2) + "×", color: p.index >= 1 ? "var(--pos)" : "var(--neg)", name: "its usual ROAS" },
            { value: `${ok(p.lo) ? p.lo.toFixed(2) : "—"}–${ok(p.hi) ? p.hi.toFixed(2) : "—"}`, color: "var(--line-2)", name: "90% range" },
            { value: String(p.adsets), color: "var(--line-2)", name: "ad sets" }]));
          g.append(c);
        });
        g.addEventListener("pointerenter", () => svg.classList.add("focus")); g.addEventListener("pointerleave", () => svg.classList.remove("focus"));
        svg.append(g);
        const last = pts[pts.length - 1];
        if (last) ends.push({ t, y: Y(last.index), x: X(last.level) });
      });
      ends.sort((a, b) => a.y - b.y);
      for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 12) ends[i].y = ends[i - 1].y + 12;   // labels do not collide
      ends.forEach((e) => svg.append(sv("text", { x: W - R + 8, y: e.y + 3.5, class: "ls-ax strong" }, e.t)));
      box.replaceChildren(svg);
    });

    // what a doubling of spend does to ROAS, per audience type
    const el = Object.entries(A.elasticity || {}).map(([t, e]) => ({ t, v: 2 ** e.roas_elasticity - 1, lo: 2 ** e.ci95[0] - 1, hi: 2 ** e.ci95[1] - 1, n: e.adsets, say: e.say }));
    const mx = Math.max(0.05, ...el.map((x) => Math.max(Math.abs(x.lo), Math.abs(x.hi))));
    const dbl = h("div", { class: "ls-dbl" }, el.sort((a, b) => a.v - b.v).map((x) => {
      const at = (v) => 50 + (v / mx) * 50;
      const row = h("div", { class: "ls-dbl-r", tabindex: "0" }, h("span", { class: "ls-dbl-l" }, x.t),
        h("span", { class: "ls-dbl-t" }, h("i", { class: "rng", style: { left: at(x.lo) + "%", width: (at(x.hi) - at(x.lo)) + "%" } }),
          h("i", { class: ["bar", x.v >= 0 ? "pos" : "neg"], style: x.v >= 0 ? { left: "50%", width: (at(x.v) - 50) + "%" } : { left: at(x.v) + "%", width: (50 - at(x.v)) + "%" } })),
        h("b", { class: ["num", x.v >= 0 ? "pos-t" : "neg-t"] }, pct(x.v)));
      hover(row, () => tip.rows(`${x.t} · ${x.n} ad sets`, [{ value: pct(x.v), color: x.v >= 0 ? "var(--pos)" : "var(--neg)", name: "ROAS per doubling of spend" },
        { value: `${pct(x.lo)} to ${pct(x.hi)}`, color: "var(--line-2)", name: "95% range" }]));
      return row;
    }));
    const worst = el.length ? el[0] : null;
    const firm = A.firm || {};
    return section("ls-aud", "Audiences", "Which audience types and settings have been tried, which never were, how ROAS moves as an ad set's spend grows, and the audience x age-gender and audience x placement x format combinations that are firmly better or worse. " + (A.caveats || []).join(" "), null,
      take(`${never}`, null, `of ${A.coverage.length} audience types never tried`, `${under ? `${under} more under-tested. ` : ""}Hover a square for its numbers and the test to run.`),
      cov, legend,
      h("h3", { class: "ls-h3" }, "ROAS as spend grows", info("Each line is an audience type. 1.00× = the ad set's usual ROAS. Read along: what happens to ROAS in weeks when the ad set spends more than usual.")),
      box,
      el.length ? h("h3", { class: "ls-h3" }, "Double the spend, ROAS moves", worst ? h("span", { class: "ls-h3-s" }, `${worst.t} drops most`) : null) : null,
      el.length ? dbl : null,
      ideas.length ? fold(`${ideas.length} audiences to test`, h("ul", { class: "ls-list" }, ideas.map((c) => h("li", null, h("b", null, c.family), " ", c.idea)))) : null,
      (firm.better || []).length ? fold(`${firm.better.length} firm: earns more`, h("ul", { class: "ls-list pos" }, firm.better.map((x) => h("li", null, x)))) : null,
      (firm.worse || []).length ? fold(`${firm.worse.length} firm: earns less`, h("ul", { class: "ls-list neg" }, firm.worse.map((x) => h("li", null, x)))) : null);
  }

  /* ------------------------------------------------------------------ 4. creative elements */
  const SEG_ORDER = (sg) => { const [g, a] = sg.split(" "); return (g === "female" ? 0 : g === "male" ? 100 : 200) + (parseInt(a, 10) || 99); };
  function elements(E) {
    if (!E || !E.heat || !E.heat.length) return section("ls-el", "Creative elements", null, null, calm("No labelled creatives yet."));
    const els = [...new Set(E.heat.map((c) => c.element))];
    let pick = els.includes("shot type") ? "shot type" : els.includes("shot (from v1 labels)") ? "shot (from v1 labels)" : els[0];
    const segs = [...new Set(E.heat.map((c) => c.segment))].sort((a, b) => SEG_ORDER(a) - SEG_ORDER(b));
    const box = h("div", { class: "ls-heatw" });
    const firmN = (e) => E.heat.filter((c) => c.element === e && c.firm).length;
    const chips = h("div", { class: "ls-chips", role: "group", "aria-label": "Element" }, els.map((e) => h("button", { class: "ls-chip", type: "button", "aria-pressed": String(e === pick), onclick: () => { pick = e; paint(); } },
      e, firmN(e) ? h("b", { class: "num" }, String(firmN(e))) : null)));
    const colour = (v) => {
      const t = Math.max(-1, Math.min(1, Math.log(v) / Math.log(2)));     // 0.5x .. 2x
      return t >= 0 ? `color-mix(in oklab, var(--pos) ${Math.round(10 + 70 * t)}%, var(--panel))` : `color-mix(in oklab, var(--neg) ${Math.round(10 + 70 * -t)}%, var(--panel))`;
    };
    function paint() {
      chips.querySelectorAll(".ls-chip").forEach((b) => b.setAttribute("aria-pressed", String(b.firstChild.textContent === pick)));
      const cells = E.heat.filter((c) => c.element === pick);
      const spendOf = (v) => cells.filter((c) => c.value === v).reduce((x, c) => x + c.spend, 0);
      const values = [...new Set(cells.map((c) => c.value))].sort((a, b) => spendOf(b) - spendOf(a));
      const grid = h("table", { class: "ls-heat" },
        h("thead", null, h("tr", null, h("th", null, ""), ...segs.map((sg) => h("th", { scope: "col" }, sg.replace("female", "F").replace("male", "M"))))),
        h("tbody", null, ...values.map((v) => h("tr", null, h("th", { scope: "row" }, v.replace(/_/g, " ")), ...segs.map((sg) => {
          const c = cells.find((x) => x.value === v && x.segment === sg);
          if (!c || !ok(c.index)) return h("td", { class: "na" }, "");
          const td = h("td", { class: c.firm ? "firm" : "hunch", tabindex: c.firm ? "0" : null, style: { background: colour(c.index) } }, c.index.toFixed(2));
          hover(td, () => tip.rows(`${pick} = ${v.replace(/_/g, " ")} · ${sg}`, [
            { value: c.index.toFixed(2) + "×", color: c.index >= 1 ? "var(--pos)" : "var(--neg)", name: c.firm ? "firm" : "a hunch to test" },
            { value: `${ok(c.lo) ? c.lo.toFixed(2) : "—"}–${ok(c.hi) ? c.hi.toFixed(2) : "—"}`, color: "var(--line-2)", name: "90% range" },
            { value: fmt.inr(c.spend), color: "var(--line-2)", name: `${c.units} ads` }]));
          return td;
        })))));
      box.replaceChildren(grid);
    }
    paint();
    const cta = E.cta || {};
    const firmAll = E.heat.filter((c) => c.firm).length;
    const top = ok(cta.top_share_of_spend) ? cta.top_share_of_spend : null;
    const topName = cta.ads ? Object.entries(cta.ads).sort((a, b) => b[1] - a[1])[0][0] : null;
    return section("ls-el", "Creative elements by who saw them", `What is in the image or video (shot type, shoot style, talent, hook, offer, length...) against results for each age-gender group. Index = what ads with this element earned per rupee against all ads shown to the same group in the same month and funnel stage; 1.30 = 30% more. Outlined cells are firm (90% range clear of 1 and past the false-discovery check); faded cells are hunches. ${E.ads_with_labels} ads carry labels. ` + (E.caveats || []).join(" "), null,
      h("div", { class: "ls-el-top" },
        take(`${firmAll}`, null, "firm cells across all elements", "Green earns more per rupee than the group's average ad, red less."),
        top !== null ? h("div", { class: "ls-cta", tabindex: "0" },
          h("span", { class: "ls-take-l" }, "CTA button"),
          h("span", { class: "ls-cta-bar" }, h("i", { style: { width: (top * 100).toFixed(1) + "%" } })),
          h("span", { class: "ls-cta-t" }, h("b", { class: "num" }, fmt.pct(top)), ` of spend on ${topName ? topName.replace(/_/g, " ").toLowerCase() : "one button"}`, top > 0.8 ? ": untested" : "")) : null),
      chips, box,
      h("div", { class: "ls-scale", "aria-hidden": "true" }, h("span", null, "0.5×"), h("i", { class: "n2" }), h("i", { class: "n1" }), h("i", { class: "z" }), h("i", { class: "p1" }), h("i", { class: "p2" }), h("span", null, "2×"),
        h("span", { class: "ls-scale-k" }, h("i", { class: "firm" }), "firm"), h("span", { class: "ls-scale-k" }, h("i", { class: "hunch" }), "hunch")),
      cta.reading ? fold("CTA reading", h("p", { class: "ls-why" }, cta.reading)) : null,
      (E.better || []).length ? fold(`${E.better.length} firm: earns more`, h("ul", { class: "ls-list pos" }, E.better.slice(0, 20).map((x) => h("li", null, x)))) : null,
      (E.worse || []).length ? fold(`${E.worse.length} firm: earns less`, h("ul", { class: "ls-list neg" }, E.worse.slice(0, 20).map((x) => h("li", null, x)))) : null);
  }

  /* ------------------------------------------------------------------ the screen */
  function render(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    el.classList.add("ls");
    window.UI.skeleton(el, ["big", "big", "big"]);
    return api("/api/lessons").then((d) => draw(el, d, ctx), (e) => window.UI.empty(el, { title: "Could not load Account lessons", hint: e.message, icon: "error" }));
  }

  function draw(el, d, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    const again = h("button", { class: "btn line sm ls-again", type: "button", title: "Re-read the stored history (seconds, no fresh pull)", onclick: async () => {
      again.disabled = true; again.textContent = "Recomputing…";
      try { await api("/api/lessons/refresh", { method: "POST", body: "{}" }); render(el, ctx); }
      catch (e) { window.UI.toast(e.message, "err"); again.disabled = false; again.textContent = "Recompute"; }
    } }, "Recompute");
    const errs = Object.entries(d.errors || {});
    el.replaceChildren(...[
      errs.length ? h("p", { class: "ls-err", role: "status" }, errs.map(([k, v]) => `${k}: ${v}`).join(" · ")) : null,
      killScale(d.kill_scale, again),
      h("div", { class: "ls-two" }, budget(d.budget), audiences(d.audiences)),
      elements(d.elements)].filter(Boolean));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "lessons", label: "Lessons", icon: ICON, render });
})();
