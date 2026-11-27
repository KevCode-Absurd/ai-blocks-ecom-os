/* Learning: is the agent getting better, and is it good enough to trust yet? Hero: the agent against plain Claude, round
   by round, with the +30% gate that only the owner's blind grades can pass. Then a scoreboard (the version running, the
   golden suite, past calls scored later, the owner's blind grades), drafts from the owner's "no" waiting for a yes, the
   pack versions as a ladder with their replay scorecards (stage, replay, promote, roll back), the golden suite and the
   past calls. #learn/grade opens the blind grading page: two answers per question, A and B, the owner's six grades on
   each; which one is the agent is shown only once every question is graded.
   Reads GET /api/learn and GET /api/grade. Writes only through POST /api/learn/draft, /api/versions/*, /api/golden/run
   and /api/grade, each logged with the owner's reason where one is asked. */
(() => {
  "use strict";
  const { h, fmt, info, hover, tip } = window.UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4 3 8.5l9 4.5 9-4.5z"/><path d="M7 10.8v4.4c0 1.5 2.2 2.8 5 2.8s5-1.3 5-2.8v-4.4"/><path d="M21 8.5V14"/></svg>';
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const esc = window.UI.esc;
  const VERDICT = { better: ["Better", "pos"], same: ["Same calls", "hold"], hold: ["Hold", "neg"], worse: ["Worse", "neg"] };

  /* ------------------------------------------------------------------ a small, safe markdown renderer (answers) */
  function inline(t) {
    return esc(t)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
  }
  function md(src) {
    const lines = String(src || "").replace(/\r/g, "").split("\n");
    const out = [];
    let i = 0;
    const cells = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
    while (i < lines.length) {
      const l = lines[i];
      if (!l.trim()) { i++; continue; }
      if (/^\s*\|/.test(l)) {
        const rows = [];
        while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++]);
        const body = rows.filter((r) => !(/^[\s|:-]+$/.test(r) && r.includes("-")));
        const [head, ...rest] = body;
        out.push('<div class="ln-tblw"><table><thead><tr>' + cells(head).map((c) => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>" +
          rest.map((r) => "<tr>" + cells(r).map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>").join("") + "</tbody></table></div>");
        continue;
      }
      const hm = l.match(/^\s*(#{1,6})\s+(.*)$/);
      if (hm) { out.push(`<h${Math.min(6, hm[1].length + 2)}>${inline(hm[2])}</h${Math.min(6, hm[1].length + 2)}>`); i++; continue; }
      if (/^\s*([-*]|\d+[.)])\s+/.test(l)) {
        const ordered = /^\s*\d/.test(l);
        const items = [];
        while (i < lines.length && /^\s*([-*]|\d+[.)])\s+/.test(lines[i])) {
          let t = lines[i++].replace(/^\s*([-*]|\d+[.)])\s+/, "");
          while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !/^\s*([-*]|\d+[.)])\s+/.test(lines[i])) t += " " + lines[i++].trim();
          items.push(`<li>${inline(t)}</li>`);
        }
        out.push(`<${ordered ? "ol" : "ul"}>${items.join("")}</${ordered ? "ol" : "ul"}>`);
        continue;
      }
      if (/^\s*>/.test(l)) {
        const q = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ""));
        out.push(`<blockquote>${inline(q.join(" "))}</blockquote>`);
        continue;
      }
      if (/^\s*(-{3,}|\*{3,})\s*$/.test(l)) { out.push("<hr>"); i++; continue; }
      const p = [];
      while (i < lines.length && lines[i].trim() && !/^\s*(\||#{1,6}\s|[-*]\s|\d+[.)]\s|>)/.test(lines[i])) p.push(lines[i++].trim());
      if (!p.length) { out.push(`<p>${inline(lines[i++])}</p>`); continue; }
      out.push(`<p>${inline(p.join(" "))}</p>`);
    }
    return out.join("");
  }

  /* ------------------------------------------------------------------ shared bits */
  const section = (title, tipText, right, ...kids) => h("section", { class: "card ln-sec" },
    h("div", { class: "card-h" }, h("h2", null, title), tipText ? info(tipText) : null, h("span", { class: "grow" }), right || null), ...kids);
  const meter = (n, of, cls) => h("span", { class: ["ln-meter", cls], role: "img", "aria-label": `${n} of ${of}` },
    h("i", { style: { width: of ? `${(100 * n) / of}%` : "0%" } }));
  const sign = (v, d = 1) => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d);
  const MON = { jan: "Jan", feb: "Feb", mar: "Mar", apr: "Apr", may: "May", jun: "Jun", jul: "Jul", aug: "Aug", sep: "Sep", oct: "Oct", nov: "Nov", dec: "Dec" };
  const runDay = (run) => { const m = /(\d{1,2})([a-z]{3})/i.exec(run || ""); return m && MON[m[2].toLowerCase()] ? `${+m[1]} ${MON[m[2].toLowerCase()]}` : String(run || "").replace("ask_bench_", ""); };
  const NS = "http://www.w3.org/2000/svg";
  const sv = (tag, attrs) => { const n = document.createElementNS(NS, tag); for (const k in attrs) if (attrs[k] !== null && attrs[k] !== undefined) n.setAttribute(k, attrs[k]); return n; };
  /** draw(width) now and whenever the box changes width */
  function fit(box, draw) {
    let w = 0;
    const go = () => { const nw = Math.round(box.clientWidth); if (nw > 0 && Math.abs(nw - w) > 1) { w = nw; draw(nw); } };
    if ("ResizeObserver" in window) new ResizeObserver(go).observe(box);
    requestAnimationFrame(go);
    setTimeout(go, 60);   // a timer too: rAF and ResizeObserver wait while the page is not painting (a background tab)
  }

  function askWhy({ title, line, label, need = true, go }) {
    return new Promise((resolve) => {
      let input, err;
      window.UI.modal({
        title,
        body(b) {
          input = h("textarea", { class: "field ln-why", rows: "3", maxlength: "400", placeholder: need ? "Why? It goes in the log" : "Why? (optional)", "aria-label": "Reason" });
          err = h("p", { class: "ln-err", role: "alert" });
          b.append(line ? h("p", { class: "ln-modal-t" }, line) : null, h("label", { class: "ln-modal-l" }, h("span", null, label || "Your reason"), input), err);
        },
        actions: [
          { label: "Cancel", kind: "line", onClick: () => resolve(null) },
          { label: go || "Confirm", kind: "primary", onClick: () => {
            const v = (input.value || "").trim();
            if (need && !v) { err.textContent = "Add a reason first."; input.focus(); return false; }
            resolve(v); return true;
          } },
        ],
      });
    });
  }

  /* ------------------------------------------------------------------ the Learning screen */
  function render(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    el.classList.add("ln");
    if (ctx && ctx.params && ctx.params[0] === "grade") return grade(el, ctx);
    window.UI.skeleton(el, ["big", "tile", "row", "big", "row"]);
    return api("/api/learn").then((d) => draw(el, d, ctx), (e) => window.UI.empty(el, { title: "Could not load Learning", hint: e.message, icon: "error" }));
  }

  /* ------------------------------------------------------------------ hero: is the agent better than plain Claude, round by round */
  function liftChart(box, rounds, needs) {
    const lifts = rounds.map((r) => r.lift);
    const lo = Math.min(-10, ...lifts) - 4, hi = Math.max(needs + 8, ...lifts) + 4;
    const ticks = window.UI.charts.ticks(lo, hi, 4);
    const y0 = ticks[0], y1 = ticks[ticks.length - 1];
    fit(box, (W) => {
      const H = W < 480 ? 200 : 236, L = 40, R = W < 480 ? 8 : 74, T = 18, B = 40;
      const Y = (v) => T + (1 - (v - y0) / (y1 - y0)) * (H - T - B);
      const band = (W - L - R) / Math.max(1, rounds.length);
      const bw = Math.min(46, band * 0.46);
      const svg = sv("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "ln-lift", role: "img",
        "aria-label": `Agent lift over plain Claude per bench round: ${rounds.map((r) => `${r.label} ${sign(r.lift)}%`).join(", ")}. Gate +${needs}%.` });
      for (const t of ticks) {
        svg.append(sv("line", { x1: L, x2: W - R, y1: Y(t), y2: Y(t), class: t === 0 ? "ln-zero" : "gridline" }));
        const tx = sv("text", { x: L - 8, y: Y(t) + 3.5, class: "ln-ax", "text-anchor": "end" }); tx.textContent = (t > 0 ? "+" : t < 0 ? "−" : "") + Math.abs(t) + "%"; svg.append(tx);
      }
      // the gate: the owner's blind grades must show this lift
      const gy = Y(needs);
      svg.append(sv("line", { x1: L, x2: W - R, y1: gy, y2: gy, class: "ln-gate-l" }));
      const gl = sv("text", { x: W - R + (R > 20 ? 6 : -4), y: R > 20 ? gy + 4 : gy - 6, class: "ln-gate-t", "text-anchor": R > 20 ? "start" : "end" }); gl.textContent = `Gate +${needs}%`; svg.append(gl);
      rounds.forEach((r, i) => {
        const cx = L + band * (i + 0.5), up = r.lift >= 0, yv = Y(r.lift), yz = Y(0);
        const top = Math.min(yv, yz), hgt = Math.max(1.5, Math.abs(yz - yv)), rr = Math.min(4, hgt / 2);
        // a column with a rounded data end
        const x = cx - bw / 2;
        const d = up ? `M${x},${yz} V${top + rr} Q${x},${top} ${x + rr},${top} H${x + bw - rr} Q${x + bw},${top} ${x + bw},${top + rr} V${yz} Z`
          : `M${x},${yz} V${top + hgt - rr} Q${x},${top + hgt} ${x + rr},${top + hgt} H${x + bw - rr} Q${x + bw},${top + hgt} ${x + bw},${top + hgt - rr} V${yz} Z`;
        svg.append(sv("path", { d, class: ["ln-col", up ? "pos" : "neg", r.owner ? "own" : ""].join(" "), style: `--i:${i}` }));
        const vl = sv("text", { x: cx, y: up ? top - 6 : top + hgt + 13, class: ["ln-val", up ? "pos" : "neg"].join(" "), "text-anchor": "middle" });
        vl.textContent = sign(r.lift) + "%"; svg.append(vl);
        const xl = sv("text", { x: cx, y: H - B + 17, class: "ln-ax strong", "text-anchor": "middle" }); xl.textContent = r.label; svg.append(xl);
        const xs = sv("text", { x: cx, y: H - B + 31, class: "ln-ax", "text-anchor": "middle" }); xs.textContent = r.sub; svg.append(xs);
        const hit = sv("rect", { x: cx - band / 2, y: T - 10, width: band, height: H - T - B + 10, class: "ln-hit" });
        const show = (e) => tip.show(tip.rows(`${r.label} · ${r.owner ? "your blind grades" : "Claude judges"}`, [
          { value: sign(r.lift) + "%", color: up ? "var(--pos)" : "var(--neg)", name: "agent over plain Claude" },
          ...(ok(r.agent) ? [{ value: (+r.agent).toFixed(2), color: "var(--text)", name: "agent, mean grade" }] : []),
          ...(ok(r.plain) ? [{ value: (+r.plain).toFixed(2), color: "var(--s4)", name: "plain Claude, mean grade" }] : []),
          ...(r.wins ? [{ value: `${r.wins.agent} of ${r.n}`, color: "var(--line-2)", name: "pairs the agent won" }] : [])]), e.clientX, e.clientY);
        hit.addEventListener("pointerenter", show); hit.addEventListener("pointermove", show); hit.addEventListener("pointerleave", () => tip.hide());
        svg.append(hit);
      });
      box.replaceChildren(svg);
    });
  }

  function hero(B, owner) {
    const runs = (B && B.runs) || [];
    const needs = (owner && owner.needs_lift_pct) || (B && B.gate && B.gate.needs_lift_pct) || 30;
    const rounds = runs.filter((r) => ok(r.lift_pct)).map((r) => ({ label: runDay(r.run), sub: `won ${r.wins.agent}/${r.verdicts}`, lift: +r.lift_pct,
      agent: r.agent_mean, plain: r.plain_mean, wins: r.wins, n: r.verdicts }));
    if (owner && ok(owner.lift_pct) && owner.graded) rounds.push({ label: "Your grades", sub: `${owner.graded} of ${owner.of}`, lift: +owner.lift_pct, owner: true,
      agent: owner.agent_mean, plain: owner.plain_mean, wins: owner.wins, n: owner.graded });
    const last = rounds[rounds.length - 1];
    const best = rounds.reduce((m, r) => (!m || r.lift > m.lift ? r : m), null);
    const gradedOwner = owner && owner.graded;
    let take;
    if (!rounds.length) take = "No bench round yet. Run one to see if the agent beats plain Claude.";
    else if (owner && owner.status === "pass") take = `Passed your test: ${sign(owner.lift_pct)}% on your blind grades, against +${needs}% needed.`;
    else if (owner && owner.status === "fail") take = `Below your gate: ${sign(owner.lift_pct)}% on your blind grades, against +${needs}% needed.`;
    else take = `Latest round ${sign(last.lift)}%${best && best !== last ? `, best ${sign(best.lift)}% (${best.label})` : ""}. Only your blind grades count for the +${needs}% gate` +
      (owner && owner.of ? `: ${owner.graded || 0} of ${owner.of} graded.` : ".");

    const chart = h("div", { class: "ln-chart" });
    const tbl = h("div", { class: "ln-tview", hidden: true }, h("div", { class: "tview" }, h("table", { class: "t" },
      h("thead", null, h("tr", null, h("th", null, "Round"), h("th", { class: "n" }, "Agent won"), h("th", { class: "n" }, "Agent grade"), h("th", { class: "n" }, "Plain grade"), h("th", { class: "n" }, "Lift"))),
      h("tbody", null, rounds.map((r) => h("tr", null, h("td", null, r.label), h("td", { class: "n" }, r.wins ? `${r.wins.agent} of ${r.n}` : "—"),
        h("td", { class: "n" }, ok(r.agent) ? (+r.agent).toFixed(2) : "—"), h("td", { class: "n" }, ok(r.plain) ? (+r.plain).toFixed(2) : "—"),
        h("td", { class: ["n", r.lift >= 0 ? "pos-t" : "neg-t"] }, sign(r.lift) + "%")))))));
    const tb = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
    tb.addEventListener("click", () => { const on = tb.getAttribute("aria-pressed") !== "true"; tb.setAttribute("aria-pressed", String(on)); tbl.hidden = !on; chart.hidden = on; });
    if (rounds.length) liftChart(chart, rounds, needs);
    else chart.append(h("p", { class: "ln-calm" }, "No bench round yet."));

    const cta = owner && owner.run ? h("a", { class: ["btn", owner.status === "waiting" ? "primary" : "line", "sm"], href: "#learn/grade" },
      owner.graded ? (owner.graded >= owner.of ? "See the result" : "Keep grading") : "Start grading", h("span", { html: ARROW, style: { display: "contents" } })) : null;

    return h("section", { class: "card ln-hero", "aria-label": "Is the agent better than plain Claude?" },
      h("div", { class: "ln-hero-l" },
        h("span", { class: "ln-k" }, "Agent vs plain Claude", info("The same questions, answered by the agent and by plain Claude with the same data, graded blind on your six grades. Claude judges grade every round as a guide; the gate counts only your own blind grades.")),
        last ? h("b", { class: ["ln-big", last.lift >= 0 ? "pos-t" : "neg-t"] }, sign(last.lift), h("small", null, "%")) : h("b", { class: "ln-big" }, "—"),
        h("span", { class: "ln-big-s" }, last ? `${last.owner ? "your blind grades" : "Claude judges"} · ${last.label}` : "no round yet"),
        h("p", { class: "ln-take" }, take),
        owner && owner.of ? h("div", { class: "ln-gate-p" },
          h("span", null, "Your grades", h("b", { class: "num" }, `${owner.graded || 0}/${owner.of}`)),
          meter(owner.graded || 0, owner.of, "ink"),
          h("small", null, owner.min_items ? `gate opens at ${owner.min_items}` : "")) : null,
        cta),
      h("div", { class: "ln-hero-r" },
        h("div", { class: "chart-top" }, h("span", { class: "ln-k" }, "Lift over plain Claude, each round"), h("span", { class: "grow" }),
          h("span", { class: "ln-key" }, h("i", { class: "gate" }), "gate"), tb),
        chart, tbl,
        gradedOwner ? null : h("p", { class: "ln-foot" }, "Columns are Claude judges. Your own grades add a column when you start.")));
  }

  /* ------------------------------------------------------------------ scoreboard: four numbers with a picture each */
  function scoreboard(V, G, O, owner, prev) {
    const cell = (label, tipText, value, cls, viz, sub) => h("article", { class: ["ln-sc", cls] },
      h("span", { class: "ln-sc-l" }, label, info(tipText)), h("b", { class: "ln-sc-v num" }, value), viz || null, sub ? h("small", { class: "ln-sc-s" }, sub) : null);

    const lastAt = (V.history || []).filter((x) => x.version === V.active).slice(-1)[0];
    const running = cell("Running", "The pack version this brand runs. A new version runs only after a replay on your last 10 decision days and your reason. Rolling back is one step.",
      V.active || "Working copy", "",
      h("span", { class: "ln-steps", "aria-hidden": "true" }, (V.installed || []).map((v) => h("i", { class: v.version === V.active ? "on" : v.version === V.staged ? "st" : null, title: v.version }))),
      [lastAt ? `since ${fmt.date(lastAt.at)}` : null, prev ? `back to ${prev} in one step` : V.staged ? `${V.staged} staged` : null].filter(Boolean).join(" · "));

    const groups = G ? Object.entries(G.by_group || {}) : [];
    const gbar = G ? h("span", { class: "ln-gbar", role: "img", "aria-label": groups.map(([k, v]) => `${k} ${v.passed} of ${v.total}`).join(", ") },
      groups.map(([k, v]) => {
        const seg = h("span", { class: "ln-gseg", style: { flexGrow: v.total } }, h("i", { class: v.passed < v.total && k === "hard rules" ? "neg" : null, style: { width: `${(100 * v.passed) / (v.total || 1)}%` } }));
        hover(seg, () => tip.rows(GNAME[k] ? GNAME[k][0] : k, [{ value: `${v.passed}/${v.total}`, color: "var(--text)", name: "passed" }]));
        return seg;
      })) : null;
    const hard = G && (G.by_group || {})["hard rules"];
    const golden = cell("Golden suite", "Fixed cases every version must face before it can run for you: the hard rules (all must pass), the money maths, and past decision days scored by what happened next.",
      G ? `${G.passed}/${G.total}` : "—", "", gbar, G ? `hard rules ${hard ? `${hard.passed}/${hard.total}` : "—"} · on ${G.version}` : "not run yet");

    const T = O ? O.tickets : [];
    const kinds = T.map((t) => { const b = best(t); return b === "right" ? "r" : b === "wrong" ? "w" : /^waiting/.test(t.status || "") ? "q" : "x"; });
    const n = (k) => kinds.filter((x) => x === k).length;
    const strip = T.length ? h("span", { class: "ln-strip", role: "img", "aria-label": `${n("r")} right, ${n("w")} wrong, ${n("q")} waiting, ${n("x")} judged at readout` },
      ["r", "w", "q", "x"].flatMap((k) => kinds.filter((x) => x === k).map(() => h("i", { class: k })))) : null;
    const calls = cell("Past calls", "Each pause or raise is checked 7, 14 and 30 days later: a pause was right if the campaign kept losing money, a raise was right if it made gross profit after ads. Tests and creatives are judged when they read out.",
      O ? `${n("r")} right` : "—", n("w") > n("r") ? "neg" : n("r") ? "pos" : "", strip, O ? `${n("w")} wrong · ${n("q")} waiting · ${n("x")} at readout` : "nothing scored yet");

    const ringBox = h("span", { class: "ln-ring" });
    if (owner && owner.of) window.UI.charts.ring(ringBox, { value: owner.graded || 0, total: owner.of, size: 46, center: " ", label: "Graded", color: "var(--text)" });
    const grades = cell("Your blind grades", "You grade two answers to the same question without knowing which is the agent. The agent must score at least 30% above plain Claude on your six grades.",
      owner && owner.of ? `${owner.graded} of ${owner.of}` : "—", owner && owner.status === "pass" ? "pos" : owner && owner.status === "fail" ? "neg" : "",
      owner && owner.of ? ringBox : null,
      owner ? (owner.status === "waiting" ? `needs +${owner.needs_lift_pct}% over plain Claude` : `${sign(owner.lift_pct)}% vs +${owner.needs_lift_pct}% needed`) : "no bench yet");
    return h("div", { class: "ln-sb" }, running, golden, calls, grades);
  }
  const GNAME = { "hard rules": ["Hard rules", "Must all pass: budget steps, tracking, sale days, spend caps."], numbers: ["Money maths", "Break-even, profit after ads and the other sums, checked to the rupee."], decisions: ["Past decision days", "Real days from your account, labelled by what happened in the weeks after. Some were not knowable on the day, so this group can never reach 100%."] };
  const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';

  function draw(el, d, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    const V = d.versions || {}, G = d.golden, O = d.outcomes, B = d.bench;
    const drafts = d.drafts || [];
    const hist = V.history || [];
    const last = hist[hist.length - 1];
    const prev = last && last.version === V.active ? last.from : null;
    const owner = B && B.gate && B.gate.owner;

    /* drafts */
    const draftList = h("div", { class: "ln-drafts" });
    const waitPill = h("span", { class: "ln-count num" });
    function paintDrafts() {
      draftList.replaceChildren();
      const now = drafts.filter((x) => x.status === "draft");
      waitPill.textContent = now.length ? `${now.length} waiting` : "none waiting";
      waitPill.classList.toggle("on", !!now.length);
      if (!now.length) draftList.append(h("p", { class: "ln-calm" }, "Nothing to approve. Turn down a proposal and your reason becomes a draft here."));
      for (const x of now) draftList.append(draftCard(x));
      const done = drafts.filter((x) => x.status !== "draft");
      if (done.length) {
        draftList.append(h("details", { class: "ln-done" }, h("summary", null, `${done.length} decided`),
          h("ul", null, done.map((x) => h("li", null, h("span", { class: ["ln-mark", x.status === "accepted" ? "on" : null] }, x.status === "accepted" ? "Accepted" : "Declined"),
            h("span", null, `“${x.why}”`), x.diff ? h("span", { class: "num muted" }, x.diff) : null)))));
      }
    }
    const KIND = { threshold: "Setting", rule: "Brand rule", fact: "Fact", correction: "Correction" };
    function draftCard(x) {
      const r = x.replay;
      const pts = r && ok(r.goal_points) ? +r.goal_points : null;
      return h("article", { class: "ln-draft" },
        h("div", { class: "ln-draft-top" }, h("span", { class: "ln-tag" }, KIND[x.kind] || x.kind), h("span", { class: "num muted" }, x.ticket_id), h("span", { class: "grow" }),
          r && r.say ? h("span", { class: ["ln-rp", pts !== null && pts < 0 ? "neg" : "pos"], title: r.say }, "12-month check ", h("b", { class: "num" }, pts !== null ? `${pts >= 0 ? "+" : "−"}${Math.abs(pts).toFixed(1)} pts` : "ok"))
            : r && r.error ? h("span", { class: "ln-rp neg", title: r.error }, "12-month check failed") : null),
        h("blockquote", null, `“${x.why}”`),
        x.diff ? h("p", { class: "ln-diff num" }, x.diff) : null,
        x.context || x.note || (r && r.say) ? h("p", { class: "ln-draft-ctx" }, [x.context, x.note, r && r.say].filter(Boolean).join(" ")) : null,
        h("div", { class: "ln-draft-act" },
          h("button", { type: "button", class: "btn line sm", onclick: () => decide(x, false) }, "Decline"),
          h("button", { type: "button", class: "btn primary sm", onclick: () => decide(x, true) }, x.kind === "threshold" ? "Accept the change" : "Accept")));
    }
    async function decide(x, accept) {
      const why = await askWhy({ title: accept ? "Accept this change?" : "Decline this draft?", line: x.diff || `“${x.why}”`, need: false, go: accept ? "Accept" : "Decline" });
      if (why === null) return;
      try {
        const r = await api("/api/learn/draft", { method: "POST", body: { ticket_id: x.ticket_id, accept, why } });
        Object.assign(x, r);
        window.UI.toast(accept ? (x.kind === "threshold" ? "Saved to this brand's settings." : "Saved as a rule the agent will follow.") : "Declined. Nothing changed.", "ok");
        paintDrafts();
        ctx && ctx.refreshBadges && ctx.refreshBadges();
      } catch (e) { window.UI.toast(e.message, "err"); }
    }
    paintDrafts();

    /* versions: a ladder, newest on top, each with its replay scorecard */
    const cards = V.scorecards || {};
    const installed = [...(V.installed || [])].reverse();
    const vlist = h("ol", { class: "ln-vers" }, installed.map((v) => {
      const c = cards[v.version];
      const vd = c ? VERDICT[c.verdict] || [c.verdict, "hold"] : null;
      const role = v.version === V.active ? "Running" : v.version === V.staged ? "Staged" : v.version === prev ? "Previous" : null;
      const acts = [];
      if (v.version !== V.active) {
        if (v.version !== V.staged) acts.push(h("button", { type: "button", class: "btn line sm", onclick: () => act("stage", v.version) }, "Stage"));
        else {
          acts.push(h("button", { type: "button", class: "btn line sm", onclick: () => act("replay", v.version) }, c ? "Replay again" : "Replay"));
          const can = c && c.verdict !== "hold";
          const pb = h("button", { type: "button", class: "btn primary sm", disabled: !can, onclick: () => act("promote", v.version) }, "Promote");
          acts.push(can ? pb : h("span", { class: "ln-why-off", title: c ? "The replay says hold." : "Replay it first." }, pb));
        }
      }
      const st = c && c.staged_summary, ac = c && c.active_summary;
      const dGp = st && ac && ok(st.gp_change) && ok(ac.gp_change) ? st.gp_change - ac.gp_change : null;
      const dPts = st && ac && ok(st.goal_points) && ok(ac.goal_points) ? st.goal_points - ac.goal_points : null;
      const score = st ? h("div", { class: "ln-v-sc" },
        h("span", { class: "ln-v-g", title: `Golden suite ${st.golden_passed} of ${st.golden_total}` }, meter(st.golden_passed, st.golden_total, "ink"), h("b", { class: "num" }, `${st.golden_passed}/${st.golden_total}`)),
        h("span", { class: ["ln-v-d", "num", dGp > 0 ? "pos-t" : dGp < 0 ? "neg-t" : null], title: "Gross profit against the version it was replayed beside, over the scored days" },
          dGp !== null ? fmt.inr(dGp, { sign: true }) : "—"),
        h("span", { class: "ln-v-p num", title: "Goal points against the version it was replayed beside" }, dPts !== null ? `${sign(dPts, 2)} pts` : "")) : h("div", { class: "ln-v-sc none" }, h("span", { class: "muted" }, "no replay"));
      const li = h("li", { class: ["ln-v", v.version === V.active && "on", v.version === V.staged && "st"] },
        h("span", { class: "ln-v-dot", "aria-hidden": "true" }),
        h("div", { class: "ln-v-m" },
          h("div", { class: "ln-v-h" }, h("b", { class: "num" }, v.version), role ? h("span", { class: ["ln-tag", role === "Running" && "on"] }, role) : null,
            vd ? h("span", { class: ["ln-vd", vd[1]] }, vd[0]) : null, h("span", { class: "num muted ln-v-at" }, fmt.date(v.at), " · ", `${v.files} files`)),
          h("p", { class: "ln-v-note", title: v.note || "" }, v.note || "")),
        score,
        h("div", { class: "ln-v-act" }, c ? h("a", { class: "lnk", href: `/api/versions/scorecard?version=${encodeURIComponent(v.version)}`, title: c.summary }, "Scorecard") : null, acts));
      if (c && c.summary) hover(score, () => tip.text(`Replay of ${v.version}`, c.summary));
      return li;
    }));
    async function act(kind, version) {
      let why = "";
      if (kind === "promote" || kind === "rollback") {
        why = await askWhy({
          title: kind === "promote" ? `Run ${version} for this brand?` : `Roll back to ${version}?`,
          line: kind === "promote" ? (cards[version] || {}).summary : "Only the pointer moves. No brand data changes.",
          go: kind === "promote" ? "Promote" : "Roll back",
        });
        if (why === null) return;
      }
      try {
        window.UI.toast(kind === "replay" ? "Replaying your last 10 decision days…" : "Working…", "ok", { ms: 2500 });
        const r = await api(`/api/versions/${kind}`, { method: "POST", body: { version, why } });
        const msg = kind === "stage" ? `${version} staged. Replay it next.` : kind === "replay" ? r.summary : `${r.active || version} is now running for this brand. ${r.note || ""}`;
        window.UI.toast(msg, kind === "replay" && r.verdict === "hold" ? "warn" : "ok", { ms: 7000 });
        render(el, ctx);
      } catch (e) { window.UI.toast(e.message, "err"); }
    }
    const rollBtn = prev ? h("button", { type: "button", class: "btn line sm", onclick: () => act("rollback", prev) }, `Roll back to ${prev}`) : null;

    /* golden */
    const goldBody = h("div", { class: "ln-gold" });
    function paintGold(g) {
      goldBody.replaceChildren();
      if (!g) { goldBody.append(h("p", { class: "ln-calm" }, "Not run yet.")); return; }
      goldBody.append(h("div", { class: "ln-gold-top" }, h("b", { class: "ln-gold-v num" }, `${g.passed}`, h("small", null, `/${g.total}`)),
        h("span", { class: "ln-gold-s" }, (g.must_pass_failed || []).length ? h("b", { class: "neg-t" }, `${g.must_pass_failed.length} hard-rule miss blocks it`) : "every hard rule passes",
          h("small", { class: "num" }, `${g.version} · ${String(g.ran_at || "").replace("T", " ").slice(0, 16)}`))));
      goldBody.append(h("div", { class: "ln-gold-g" }, Object.entries(g.by_group || {}).map(([k, v]) => h("div", { class: "ln-gold-r" },
        h("span", { class: "ln-gold-l" }, (GNAME[k] || [k])[0], GNAME[k] ? info(GNAME[k][1]) : null), meter(v.passed, v.total, v.passed === v.total ? "ink" : k === "hard rules" ? "neg" : "grey"),
        h("b", { class: "num" }, `${v.passed}/${v.total}`)))));
      const miss = (g.cases || []).filter((c) => !c.passed);
      if (miss.length) {
        goldBody.append(h("details", { class: "ln-miss" }, h("summary", null, `${miss.length} cases missed`),
          h("ul", null, miss.map((c) => h("li", null, h("span", { class: "num muted" }, c.id), h("span", null, c.title),
            h("span", { class: "ln-tag num" }, `expected ${c.expected} · got ${c.got}`))))));
      }
    }
    paintGold(G);
    const goldBtn = h("button", { type: "button", class: "btn line sm" }, "Run again");
    goldBtn.addEventListener("click", async () => {
      goldBtn.disabled = true;
      try { const g = await api("/api/golden/run", { method: "POST", body: {} }); paintGold(g); window.UI.toast(`Golden suite: ${g.passed} of ${g.total} on ${g.version}.`, (g.must_pass_failed || []).length ? "warn" : "ok"); }
      catch (e) { window.UI.toast(e.message, "err"); }
      finally { goldBtn.disabled = false; }
    });

    /* outcomes: one bar for all calls, then a 7/14/30-day grid for the pauses and raises */
    const outBody = h("div", { class: "ln-out" });
    if (!O || !O.tickets.length) outBody.append(h("p", { class: "ln-calm" }, "No calls to score yet."));
    else {
      const H = O.horizons || [7, 14, 30];
      const kinds = O.tickets.map((t) => { const b = best(t); return b === "right" ? "r" : b === "wrong" ? "w" : /^waiting/.test(t.status || "") ? "q" : "x"; });
      const NAME = { r: "right", w: "wrong", q: "waiting for days to pass", x: "judged at readout (tests, creatives)" };
      const tot = kinds.length;
      outBody.append(h("div", { class: "ln-obar", role: "img", "aria-label": ["r", "w", "q", "x"].map((k) => `${kinds.filter((x) => x === k).length} ${NAME[k]}`).join(", ") },
        ["r", "w", "q", "x"].map((k) => {
          const c = kinds.filter((x) => x === k).length;
          if (!c) return null;
          const seg = h("i", { class: k, style: { flexGrow: c } }, h("span", { class: "num" }, String(c)));
          hover(seg, () => tip.rows(`${c} of ${tot} calls`, [{ value: NAME[k], color: k === "r" ? "var(--pos)" : k === "w" ? "var(--neg)" : "var(--line-2)" }]));
          return seg;
        })),
        h("div", { class: "ln-olab" }, ["r", "w", "q", "x"].map((k) => h("span", null, h("i", { class: k }), NAME[k].split(" (")[0]))));
      const mark = (hz) => {
        if (!hz) return h("span", { class: "ln-hz none", "aria-label": "not due" }, "");
        if (hz.verdict === "right") return h("span", { class: "ln-hz pos", title: hz.status || "" }, "Right");
        if (hz.verdict === "wrong") return h("span", { class: "ln-hz neg", title: hz.status || "" }, "Wrong");
        return h("span", { class: "ln-hz wait", title: hz.status || "" }, /^waiting/.test(hz.status || "") ? "Waiting" : "—");
      };
      const rows = O.tickets.filter((t) => t.horizons && Object.keys(t.horizons).length);
      if (rows.length) {
        outBody.append(h("div", { class: "ln-tblw" }, h("table", { class: "ln-tbl" },
          h("thead", null, h("tr", null, h("th", null, "Call"), h("th", null, "Day"), H.map((x) => h("th", { class: "c" }, `${x}d`)))),
          h("tbody", null, rows.map((t) => h("tr", null,
            h("td", null, h("span", { class: "ln-tag" }, t.action), " ", h("span", { class: "ln-ent" }, t.entity_name)),
            h("td", { class: "num" }, fmt.date(t.day)), H.map((x) => h("td", { class: "c" }, mark(t.horizons[String(x)])))))))));
      }
      const cs = (O.cards || []).filter((c) => c.scored);
      outBody.append(h("p", { class: "ln-small muted" }, cs.length ? `${cs.length} expert rules have a scored record.` : `No expert rule has a scored call yet; all ${(O.cards || []).length} keep their starting weight.`,
        ` Data to ${fmt.date(O.data_runs_to)}.`));
    }

    const draftsNow = drafts.filter((x) => x.status === "draft").length;
    el.replaceChildren(
      hero(B, owner),
      scoreboard(V, G, O, owner, prev),
      section("Drafts from your no's", "When you turn down a proposal, the agent reads your reason and drafts one change: a setting, a rule for this brand, or a fact. A setting draft shows what it would have done over the last 12 months. Nothing changes until you say yes.", waitPill, draftList),
      section("Pack versions", "Each version is a frozen copy of the agent's rules and skills. A new one is replayed on your last 10 decision days beside the running one, and promoted only with your reason. The columns: golden suite, gross profit and goal points against the version it was replayed beside.", rollBtn, vlist),
      h("div", { class: "ln-two" },
        section("Golden suite", "Fixed test cases. Every version is run on them before it may be promoted; a hard-rule miss blocks it.", goldBtn, goldBody),
        section("Past calls, scored later", "Each pause and raise is checked 7, 14 and 30 days after the call, against what happened.", null, outBody)));
    if (draftsNow) el.querySelector(".ln-sec").classList.add("hot");
  }

  function best(t) {
    const hz = t.horizons || {};
    for (const k of ["30", "14", "7"]) if (hz[k] && hz[k].verdict) return hz[k].verdict;
    return t.verdict || null;
  }

  /* ------------------------------------------------------------------ #learn/grade: the blind grading page */
  function grade(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    window.UI.skeleton(el, ["row", "big", "big"]);
    return api("/api/grade").then((s) => drawGrade(el, s, api), (e) => window.UI.empty(el, { title: "Could not load the grading sheet", hint: e.message, icon: "error" }));
  }

  function drawGrade(el, s, api) {
    if (!s.run || !s.items.length) { window.UI.empty(el, { title: "Nothing to grade yet", hint: s.note || "Run the bench first." }); return; }
    const items = s.items;
    let idx = Math.max(0, items.findIndex((x) => !x.done));
    if (items.every((x) => x.done)) idx = items.length;       // all done: open on the result
    let gate = s.gate;
    const cur = {};                                             // qid -> {A:{}, B:{}, note}

    const back = h("a", { class: "btn text sm ln-back", href: "#learn" }, "← Learning");
    const prog = h("div", { class: "ln-g-prog" });
    const dots = h("div", { class: "ln-g-dots", role: "group", "aria-label": "Questions" });
    const body = h("div", { class: "ln-g-body" });

    function paintHead() {
      const n = items.filter((x) => x.done).length;
      prog.replaceChildren(h("b", { class: "num" }, `${n} of ${items.length} graded`), h("span", { class: "ln-meter accent" }, h("i", { style: { width: `${(100 * n) / items.length}%` } })),
        h("span", { class: "muted ln-small" }, `Gate: the agent ${gate && gate.needs_lift_pct ? "+" + gate.needs_lift_pct + "%" : "+30%"} over plain Claude, on at least ${s.min_items} questions`));
      dots.replaceChildren(...items.map((x, i) => {
        const b = h("button", { type: "button", class: ["ln-dot", x.done && "done", i === idx && "on"], "aria-label": `${x.qid}${x.done ? ", graded" : ""}`, title: x.question }, x.qid.replace("Q", ""));
        b.addEventListener("click", () => { idx = i; paint(); });
        return b;
      }), h("button", { type: "button", class: ["ln-dot", "res", idx === items.length && "on"], disabled: !items.some((x) => x.done), onclick: () => { idx = items.length; paint(); } }, "Result"));
    }

    function picker(qid, side, key) {
      const st = cur[qid];
      const row = h("div", { class: "ln-pick", role: "radiogroup", "aria-label": `Answer ${side}: ${key.split("_").slice(1).join(" ")}`, "data-side": side });
      for (let v = 1; v <= 10; v++) {
        const b = h("button", { type: "button", role: "radio", class: "num", "aria-checked": String(st[side][key] === v) }, String(v));
        b.addEventListener("click", () => {
          st[side][key] = v;
          for (const x of row.children) x.setAttribute("aria-checked", String(+x.textContent === v));
          check();
        });
        row.append(b);
      }
      return row;
    }

    let saveBtn = null;
    function check() {
      const x = items[idx]; if (!x || !saveBtn) return;
      const st = cur[x.qid];
      const full = s.grades.every((g) => st.A[g.key] && st.B[g.key]);
      saveBtn.disabled = !full;
      const left = s.grades.reduce((a, g) => a + (st.A[g.key] ? 0 : 1) + (st.B[g.key] ? 0 : 1), 0);
      saveBtn.textContent = full ? (idx < items.length - 1 ? "Save and next" : "Save") : `${left} grades to go`;
    }

    function paint() {
      paintHead();
      body.replaceChildren();
      if (idx >= items.length) return paintResult();
      const x = items[idx];
      if (!cur[x.qid]) cur[x.qid] = { A: { ...((x.done && x.done.A) || {}) }, B: { ...((x.done && x.done.B) || {}) }, note: (x.done && x.done.note) || "" };
      const st = cur[x.qid];
      const col = (side) => h("article", { class: "ln-ans" },
        h("div", { class: "ln-ans-h" }, h("b", null, `Answer ${side}`)),
        h("div", { class: "ln-md", html: md(x[side]) }));
      const grid = h("div", { class: "ln-grades" },
        h("div", { class: "ln-grades-h" }, h("span", null, "Your six grades, 1 to 10"), h("b", null, "A"), h("b", null, "B")),
        s.grades.map((g) => {
          const [name, ...rest] = g.label.split(":");
          return h("div", { class: "ln-grade" }, h("span", { class: "ln-grade-l" }, h("b", null, name), h("span", { class: "muted" }, rest.join(":").trim())),
            picker(x.qid, "A", g.key), picker(x.qid, "B", g.key));
        }));
      const note = h("textarea", { class: "field ln-note", rows: "2", maxlength: "2000", placeholder: "Anything the agent should learn from this pair? (optional)", "aria-label": "Note" });
      note.value = st.note;
      note.addEventListener("input", () => { st.note = note.value; });
      saveBtn = h("button", { type: "button", class: "btn primary" }, "Save");
      saveBtn.addEventListener("click", async () => {
        saveBtn.disabled = true;
        try {
          const r = await api("/api/grade", { method: "POST", body: { run: s.run, qid: x.qid, A: st.A, B: st.B, note: st.note } });
          x.done = { A: { ...st.A }, B: { ...st.B }, note: st.note };
          gate = r.gate;
          const nxt = items.findIndex((y, i) => i > idx && !y.done);
          const any = items.findIndex((y) => !y.done);
          idx = nxt >= 0 ? nxt : any >= 0 ? any : items.length;
          window.UI.toast(`${x.qid} saved. ${r.graded} of ${r.of} graded.`, "ok", { ms: 2500 });
          paint(); UI.scrollTop();
        } catch (e) { window.UI.toast(e.message, "err"); check(); }
      });
      body.append(
        h("div", { class: "card ln-q" }, h("div", { class: "ln-q-top" }, h("span", { class: "pill line num" }, x.qid), x.who ? h("span", { class: "pill line" }, `asked as ${x.who}`) : null,
          x.done ? h("span", { class: "pill pos" }, "Graded") : null), h("h2", null, x.question)),
        h("div", { class: "ln-pair" }, col("A"), col("B")),
        h("div", { class: "card ln-grade-card" }, grid, note,
          h("div", { class: "ln-g-foot" }, idx > 0 ? h("button", { type: "button", class: "btn line", onclick: () => { idx--; paint(); UI.scrollTop(); } }, "Back") : null,
            h("span", { class: "grow" }), saveBtn)));
      check();
    }

    function paintResult() {
      const g = gate || {};
      const L = Object.fromEntries(s.grades.map((x) => [x.key, x.label.split(":")[0]]));
      const kids = [h("div", { class: ["card", "ln-res", g.status] },
        h("div", { class: "ln-gate-h" }, h("h2", null, g.status === "pass" ? "The agent passes your test" : g.status === "fail" ? "The agent is not there yet" : "Keep going"),
          h("span", { class: ["pill", g.status === "pass" ? "pos" : g.status === "fail" ? "neg" : "hold"] }, g.status === "waiting" ? `${g.graded} of ${s.min_items} needed` : `${g.lift_pct >= 0 ? "+" : ""}${g.lift_pct}% vs +${g.needs_lift_pct}%`)),
        h("p", null, g.say || ""))];
      if (g.graded) {
        const max = 10;
        kids.push(h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", null, "By grade"), h("span", { class: "grow" }),
          h("span", { class: "ln-key" }, h("i", { class: "a" }), "Agent", h("i", { class: "p" }), "Plain Claude")),
          h("div", { class: "ln-bygrade" }, Object.entries(g.by_grade || {}).map(([k, v]) => h("div", { class: "ln-bg" },
            h("span", { class: "ln-bg-l" }, L[k] || k),
            h("div", { class: "ln-bg-bars" },
              h("span", { class: "ln-bar a" }, h("i", { style: { width: `${(100 * (v.agent || 0)) / max}%` } }), h("b", { class: "num" }, ok(v.agent) ? (+v.agent).toFixed(1) : "—")),
              h("span", { class: "ln-bar p" }, h("i", { style: { width: `${(100 * (v.plain || 0)) / max}%` } }), h("b", { class: "num" }, ok(v.plain) ? (+v.plain).toFixed(1) : "—"))))))));
      }
      if (g.reveal) {
        kids.push(h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", null, "Which was the agent")),
          h("div", { class: "ln-tblw" }, h("table", { class: "ln-tbl" }, h("thead", null, h("tr", null, h("th", null, "Question"), h("th", { class: "c" }, "Agent was"), h("th", { class: "c" }, "Agent"), h("th", { class: "c" }, "Plain"), h("th", { class: "c" }, "Winner"))),
            h("tbody", null, g.reveal.map((r) => h("tr", null, h("td", null, h("span", { class: "num muted" }, r.qid), " ", (items.find((x) => x.qid === r.qid) || {}).question || ""),
              h("td", { class: "c num" }, r.agent_was), h("td", { class: "c num" }, r.agent.toFixed(1)), h("td", { class: "c num" }, r.plain.toFixed(1)),
              h("td", { class: "c" }, h("span", { class: ["ln-hz", r.winner === "agent" ? "pos" : r.winner === "plain" ? "neg" : "wait"] }, r.winner === "agent" ? "Agent" : r.winner === "plain" ? "Plain" : "Tie")))))))));
      } else if (g.graded) {
        kids.push(h("p", { class: "muted ln-small" }, "Which answer was the agent stays hidden until every question is graded."));
      }
      body.append(...kids);
    }

    el.replaceChildren(h("div", { class: "ln-g-top" }, back, prog), dots, body);
    paint();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "learn", label: "Learning", icon: ICON, render,
    badge: async (ctx) => { const d = await ctx.api("/api/learn"); return (d.drafts || []).filter((x) => x.status === "draft").length; },
  });
})();
