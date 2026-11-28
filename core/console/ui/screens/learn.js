/* Learning: is the agent getting better, and can its new versions be trusted? Linear direction (28 Nov).
   Metric header: the version running, the golden suite, past calls right, drafts waiting, versions installed. Cards the
   person can move or hide: drafts from the owner's "no" (dense rows, accept or decline), each version's replay score as
   bars (golden pass rate, gross profit or goal points against the version it was replayed beside), the golden suite by
   group (missed cases in a drawer), the version ladder as a dense table (stage, replay, promote, roll back, scorecard),
   past calls as a donut and the 7/14/30-day verdicts as stacked columns.
   (The blind bench and the owner's grading page left this screen on 28 Nov at the owner's call; the grading code in
   core/eval/owner_grades.py stays.)
   Reads GET /api/learn. Writes only through POST /api/learn/draft, /api/versions/* and /api/golden/run, each logged with
   the owner's reason where one is asked. Styles: screens/learn.css (prefix ln-). */
(() => {
  "use strict";
  const { h, fmt } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4 3 8.5l9 4.5 9-4.5z"/><path d="M7 10.8v4.4c0 1.5 2.2 2.8 5 2.8s5-1.3 5-2.8v-4.4"/><path d="M21 8.5V14"/></svg>';
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const VERDICT = { better: ["Better", "good"], same: ["Same calls", "neutral"], hold: ["Hold", "bad"], worse: ["Worse", "bad"] };
  const GNAME = { "hard rules": ["Hard rules", "Must all pass: budget steps, tracking, sale days, spend caps."], numbers: ["Money maths", "Break-even, profit after ads and the other sums, checked to the rupee."], decisions: ["Past decision days", "Real days from your account, labelled by what happened in the weeks after. Some were not knowable on the day, so this group can never reach 100%."] };
  const sign = (v, d = 1) => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d);
  const KIND = { threshold: "Setting", rule: "Brand rule", fact: "Fact", correction: "Correction" };
  const th = (txt, tipText, cls) => { const c = h("th", { scope: "col", class: cls || null }, txt); if (tipText) K.tip(c, tipText); return c; };
  function best(t) {
    const hz = t.horizons || {};
    for (const k of ["30", "14", "7"]) if (hz[k] && hz[k].verdict) return hz[k].verdict;
    return t.verdict || null;
  }
  const callKind = (t) => { const b = best(t); return b === "right" ? "r" : b === "wrong" ? "w" : /^waiting/.test(t.status || "") ? "q" : "x"; };

  function askWhy({ title, line, label, need = true, go }) {
    return new Promise((resolve) => {
      let input, err;
      window.UI.modal({
        title,
        body(b) {
          input = h("textarea", { class: "field ln-why", rows: "3", maxlength: "400", placeholder: need ? "Why? It goes in the log" : "Why? (optional)", "aria-label": label || "Reason" });
          err = h("p", { class: "ln-err", role: "alert" });
          b.append(line ? h("p", { class: "ln-modal-t" }, line) : null, input, err);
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

  function render(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    el.classList.add("ln");
    K.skeleton(el, "dashboard");
    return api("/api/learn").then((d) => draw(el, d, ctx), (e) => K.emptyState(el, { art: "chart", title: "Could not load Learning: " + e.message }));
  }

  function draw(el, d, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    const V = d.versions || {}, G = d.golden, O = d.outcomes;
    const drafts = d.drafts || [];
    const hist = V.history || [];
    const last = hist[hist.length - 1];
    const prev = last && last.version === V.active ? last.from : null;
    const cards = V.scorecards || {};
    const T = O ? O.tickets || [] : [];
    const kinds = T.map(callKind);
    const n = (k) => kinds.filter((x) => x === k).length;

    /* ------------------------------------------------------------ actions */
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
        K.toast(kind === "replay" ? "Replaying your last 10 decision days…" : "Working…", "ok", { ms: 2500 });
        const r = await api(`/api/versions/${kind}`, { method: "POST", body: { version, why } });
        const msg = kind === "stage" ? `${version} staged. Replay it next.` : kind === "replay" ? r.summary : `${r.active || version} is now running. ${r.note || ""}`;
        K.toast(msg, kind === "replay" && r.verdict === "hold" ? "warn" : "ok", { ms: 7000 });
        render(el, ctx);
      } catch (e) { K.toast(e.message, "err"); }
    }

    /* ------------------------------------------------------------ the metric header */
    const lastAt = hist.filter((x) => x.version === V.active).slice(-1)[0];
    const hard = G && (G.by_group || {})["hard rules"];
    const waiting = drafts.filter((x) => x.status === "draft").length;
    const scored = n("r") + n("w");
    const hardMiss = G && (G.must_pass_failed || []).length;
    el.replaceChildren(K.takeaway({
      verdict: hardMiss ? "bad" : waiting ? "attention" : "good",
      status: hardMiss ? `${hardMiss} hard-rule miss` : waiting ? `${waiting} draft${waiting === 1 ? "" : "s"} waiting` : `${V.active || "Working copy"} running`,
      numbers: [
        { id: "ln-ver", label: "Running", value: V.active || "Working copy", sub: lastAt ? `since ${fmt.date(lastAt.at)}` : null,
          help: "The pack version this brand runs. A new version runs only after a replay on your last 10 decision days and your reason. Rolling back is one step." },
        { id: "ln-gold", label: "Golden suite", value: G ? `${G.passed}/${G.total}` : "—", sub: hard ? `hard ${hard.passed}/${hard.total}` : "not run",
          help: "Fixed cases every version must face before it can run for you: the hard rules (all must pass), the money maths, and past decision days scored by what happened next." },
        { id: "ln-calls", label: "Calls right", value: scored ? fmt.pct(n("r") / scored) : "—", sub: `${n("r")} right · ${n("w")} wrong`,
          help: "Each pause or raise is checked 7, 14 and 30 days later: a pause was right if the campaign kept losing money, a raise was right if it made gross profit after ads. Tests and creatives are judged when they read out." },
        { id: "ln-drafts", label: "Drafts waiting", num: waiting, fmt: fmt.num, sub: `${drafts.length - waiting} decided`,
          help: "When you turn down a proposal, the agent reads your reason and drafts one change: a setting, a rule or a fact. Nothing changes until you say yes." },
        { id: "ln-n", label: "Versions", num: (V.installed || []).length, fmt: fmt.num, sub: prev ? `back to ${prev}` : V.staged ? `${V.staged} staged` : null,
          help: "Each version is a frozen copy of the agent's rules and skills." },
      ],
      action: prev ? { label: `Roll back to ${prev}`, onClick: () => act("rollback", prev) } : null,
    }));

    /* ------------------------------------------------------------ drafts */
    const draftList = h("div", { class: "ln-drafts" });
    function paintDrafts() {
      draftList.replaceChildren();
      const now = drafts.filter((x) => x.status === "draft");
      if (!now.length) K.emptyState(draftList, { art: "calm", title: "No drafts waiting" });
      for (const x of now) draftList.append(draftRow(x));
      const done = drafts.filter((x) => x.status !== "draft");
      if (done.length) draftList.append(h("div", { class: "ln-done" }, h("button", { type: "button", class: "btn text sm", onclick: () => decidedDrawer(done) }, `${done.length} decided`)));
    }
    function decidedDrawer(done) {
      window.UI.drawer({ title: "Decided drafts", sub: `${done.length}`, body(b) {
        b.append(h("ul", { class: "ln-dl" }, done.map((x) => h("li", null, K.chip(x.status === "accepted" ? "Accepted" : "Declined", x.status === "accepted" ? "good" : "neutral"),
          h("span", null, `“${x.why}”`), x.diff ? h("small", { class: "num" }, x.diff) : null))));
      } });
    }
    function draftRow(x) {
      const r = x.replay;
      const pts = r && ok(r.goal_points) ? +r.goal_points : null;
      const why = h("span", { class: "ln-dw" }, `“${x.why}”`);
      K.tip(why, { title: KIND[x.kind] || x.kind, body: [x.why, x.context, x.note, r && r.say].filter(Boolean).join(" ") });
      return h("article", { class: "ln-draft" },
        h("span", { class: "ln-tag" }, KIND[x.kind] || x.kind), why,
        x.diff ? h("code", { class: "ln-diff" }, x.diff) : h("span"),
        r && r.say ? h("span", { class: "ln-rp num" }, h("i", { class: pts !== null && pts < 0 ? "dn" : "up" }, pts !== null && pts < 0 ? "▼" : "▲"), pts !== null ? `${sign(pts)} pts` : "ok")
          : r && r.error ? h("span", { class: "ln-rp num", title: r.error }, "check failed") : h("span"),
        h("span", { class: "ln-da" },
          h("button", { type: "button", class: "btn text sm", onclick: () => decide(x, false) }, "Decline"),
          h("button", { type: "button", class: "btn primary sm", onclick: () => decide(x, true) }, "Accept")));
    }
    async function decide(x, accept) {
      const why = await askWhy({ title: accept ? "Accept this change?" : "Decline this draft?", line: x.diff || `“${x.why}”`, need: false, go: accept ? "Accept" : "Decline" });
      if (why === null) return;
      try {
        const r = await api("/api/learn/draft", { method: "POST", body: { ticket_id: x.ticket_id, accept, why } });
        Object.assign(x, r);
        K.toast(accept ? (x.kind === "threshold" ? "Saved to this brand's settings." : "Saved as a rule the agent will follow.") : "Declined. Nothing changed.", "ok");
        paintDrafts();
        ctx && ctx.refreshBadges && ctx.refreshBadges();
      } catch (e) { K.toast(e.message, "err"); }
    }
    paintDrafts();
    const draftsCard = K.card({ id: "drafts", title: "Drafts from your no's", span: 12, sub: waiting ? String(waiting) : null, body: draftList,
      help: "When you turn down a proposal, the agent reads your reason and drafts one change: a setting, a rule for this brand, or a fact. A setting draft shows its 12-month replay in goal points. Nothing changes until you say yes." });

    /* ------------------------------------------------------------ replay scores by version */
    const installed = V.installed || [];
    const scoreBox = h("div", { class: "ln-big" });
    const row = (v) => { const c = cards[v.version]; const st = c && c.staged_summary, ac = c && c.active_summary; return { v, c, st, ac }; };
    const VIEWS = {
      golden: { label: "Golden", f: (v) => fmt.pct(v), get: ({ st }) => (st && st.golden_total ? st.golden_passed / st.golden_total : null) },
      gp: { label: "Gross profit", f: (v) => fmt.inr(v, { sign: true }), get: ({ st, ac }) => (st && ac && ok(st.gp_change) && ok(ac.gp_change) ? st.gp_change - ac.gp_change : null) },
      pts: { label: "Goal points", f: (v) => sign(v, 1), get: ({ st, ac }) => (st && ac && ok(st.goal_points) && ok(ac.goal_points) ? st.goal_points - ac.goal_points : null) },
    };
    let view = window.UI.store.get("aib-learn-view") || "golden";
    if (!VIEWS[view]) view = "golden";
    function paintScores() {
      const V0 = VIEWS[view];
      const rows = installed.map(row).map((r) => ({ label: r.v.version, value: V0.get(r), tone: view === "golden" ? (r.v.version === V.active ? null : "muted") : null, note: r.c ? (VERDICT[r.c.verdict] || [r.c.verdict])[0] : "no replay" }))
        .filter((r) => ok(r.value)).map((r) => ({ ...r, tone: r.tone !== undefined && r.tone !== null ? r.tone : r.value < 0 ? "neg" : null }));
      if (!rows.length) { K.emptyState(scoreBox, { art: "chart", title: "No replays yet" }); return; }
      K.charts.vbars(scoreBox, rows, { fmt: V0.f, height: 240, label: `${V0.label} by version`, labelCol: "Version", valueCol: V0.label,
        mark: view === "golden" && G ? { value: G.passed / G.total, label: `Now ${fmt.pct(G.passed / G.total)}` } : null });
    }
    const seg = K.seg(Object.entries(VIEWS).map(([value, x]) => ({ value, label: x.label })), view, (v) => { view = v; window.UI.store.set("aib-learn-view", v); paintScores(); }, { small: true, label: "Score" });
    const scoresCard = K.card({ id: "scores", title: "Replay score by version", span: 8, hero: true, tools: [seg.el], body: scoreBox,
      help: "Each version replayed on your last 10 decision days beside the version running then. Golden: the share of golden cases passed. Gross profit and goal points: the difference against the version it was replayed beside. The running version is in the accent colour." });
    paintScores();

    /* ------------------------------------------------------------ golden suite by group */
    const goldBox = h("div", { class: "ln-gold" });
    function paintGold(g) {
      goldBox.replaceChildren();
      if (!g) { K.emptyState(goldBox, { art: "chart", title: "Not run yet" }); return; }
      const groups = Object.entries(g.by_group || {});
      const ring = h("div", { class: "ln-ring" });
      K.charts.donut(ring, [{ name: "Passed", value: g.passed, color: "var(--accent)" }, { name: "Missed", value: g.total - g.passed, color: "var(--s3)" }],
        { center: `${g.passed}/${g.total}`, sub: g.version, size: 116, label: "Golden suite" });
      const bars = h("div", { class: "ln-gb" }, groups.map(([k, v]) => {
        const lab = h("span", { class: "ln-gl" }, (GNAME[k] || [k])[0]);
        if (GNAME[k]) K.tip(lab, GNAME[k][1]);
        return h("div", { class: "ln-gr" }, lab, h("span", { class: "ln-meter" }, h("i", { style: { width: `${(100 * v.passed) / (v.total || 1)}%` } })), h("b", { class: "num" }, `${v.passed}/${v.total}`));
      }));
      const miss = (g.cases || []).filter((c) => c && !c.passed);
      goldBox.append(ring, bars, miss.length ? h("button", { type: "button", class: "btn text sm ln-miss", onclick: () => missDrawer(miss) }, `${miss.length} missed`) : null);
    }
    function missDrawer(miss) {
      window.UI.drawer({ title: "Missed golden cases", sub: `${miss.length}`, body(b) {
        b.append(h("ul", { class: "ln-dl" }, miss.map((c) => h("li", null, h("span", { class: "num" }, c.id), h("span", null, c.title), h("small", { class: "num" }, `expected ${c.expected} · got ${c.got}`)))));
      } });
    }
    paintGold(G);
    const goldBtn = h("button", { type: "button", class: "btn line sm" }, "Run again");
    goldBtn.addEventListener("click", async () => {
      goldBtn.disabled = true;
      try { const g = await api("/api/golden/run", { method: "POST", body: {} }); paintGold(g); K.toast(`Golden suite: ${g.passed} of ${g.total} on ${g.version}.`, (g.must_pass_failed || []).length ? "warn" : "ok"); }
      catch (e) { K.toast(e.message, "err"); }
      finally { goldBtn.disabled = false; }
    });
    const goldCard = K.card({ id: "golden", title: "Golden suite", span: 4, tools: [goldBtn], body: goldBox,
      help: "Fixed test cases. Every version is run on them before it may be promoted; a hard-rule miss blocks it. Hover a group for what it checks." });

    /* ------------------------------------------------------------ the version ladder */
    const vtb = h("tbody");
    [...installed].reverse().forEach((v) => {
      const { c, st, ac } = row(v);
      const vd = c ? VERDICT[c.verdict] || [c.verdict, "neutral"] : null;
      const role = v.version === V.active ? "Running" : v.version === V.staged ? "Staged" : v.version === prev ? "Previous" : null;
      const acts = [];
      if (v.version !== V.active) {
        if (v.version !== V.staged) acts.push(h("button", { type: "button", class: "btn text sm", onclick: () => act("stage", v.version) }, "Stage"));
        else {
          acts.push(h("button", { type: "button", class: "btn text sm", onclick: () => act("replay", v.version) }, c ? "Replay again" : "Replay"));
          const can = c && c.verdict !== "hold";
          const pb = h("button", { type: "button", class: "btn primary sm", disabled: !can, onclick: () => act("promote", v.version) }, "Promote");
          if (!can) K.tip(pb, c ? "The replay says hold." : "Replay it first.");
          acts.push(pb);
        }
      }
      const dGp = VIEWS.gp.get({ st, ac }), dPts = VIEWS.pts.get({ st, ac });
      const note = h("span", { class: "ln-vn" }, v.note || "");
      if (v.note) K.tip(note, v.note);
      vtb.append(h("tr", { class: [v.version === V.active && "on"] },
        h("td", { class: "ln-vv" }, h("span", { class: ["ln-vdot", v.version === V.active && "on"], "aria-hidden": "true" }), h("b", { class: "num" }, v.version), role ? h("small", null, role) : null),
        h("td", { class: "ln-vnc" }, note),
        h("td", null, vd ? K.chip(vd[0], vd[1]) : h("span", { class: "muted" }, "—")),
        h("td", { class: "ln-vg" }, st ? h("span", { class: "ln-vgw" }, h("span", { class: "ln-meter sm" }, h("i", { style: { width: `${(100 * st.golden_passed) / (st.golden_total || 1)}%` } })), h("b", { class: "num" }, `${st.golden_passed}/${st.golden_total}`)) : "—"),
        h("td", { class: "n" }, dGp !== null ? h("span", null, Math.round(dGp) ? h("i", { class: ["ln-ar", dGp > 0 ? "up" : "dn"] }, dGp > 0 ? "▲" : "▼") : null, fmt.inr(dGp, { sign: true })) : "—"),
        h("td", { class: "n" }, dPts !== null ? `${sign(dPts, 2)}` : "—"),
        h("td", { class: "num" }, fmt.date(v.at)),
        h("td", { class: "ln-va" }, c ? h("a", { class: "btn text sm", href: `/api/versions/scorecard?version=${encodeURIComponent(v.version)}`, title: c.summary || "" }, "Scorecard") : null, acts)));
    });
    const versCard = K.card({ id: "versions", title: "Versions", span: 12, sub: String(installed.length),
      help: "Each version is a frozen copy of the agent's rules and skills. A new one is staged, replayed on your last 10 decision days beside the running one, and promoted only with your reason. ΔGP and Δ points are against the version it was replayed beside.",
      body: h("div", { class: "tw" }, h("table", { class: "led ln-vt" },
        h("thead", null, h("tr", null, th("Version"), th("Note"), th("Replay", "The replay's verdict against the version it was replayed beside."), th("Golden", "Golden cases passed in the replay."),
          th("ΔGP", "Gross profit against the version it was replayed beside, over the scored days.", "n"), th("Δ points", "Goal points against the version it was replayed beside.", "n"), th("Installed"), h("th"))),
        vtb)) });

    /* ------------------------------------------------------------ past calls */
    const callsBox = h("div");
    const NAME = { r: "Right", w: "Wrong", q: "Waiting", x: "At readout" };
    if (!T.length) K.emptyState(callsBox, { art: "calm", title: "No calls to score yet" });
    else K.charts.donut(callsBox, [{ name: NAME.r, value: n("r"), color: "var(--accent)" }, { name: NAME.w, value: n("w"), color: "var(--neg)" }, { name: NAME.q, value: n("q"), color: "var(--s4)" }, { name: NAME.x, value: n("x"), color: "var(--s2)" }],
      { center: String(T.length), sub: "calls", size: 132, label: "Past calls by verdict" });
    const callsCard = K.card({ id: "calls", title: "Past calls", span: 6, body: callsBox, sub: O ? `to ${fmt.date(O.data_runs_to)}` : null,
      help: "Right and wrong are pauses and raises checked 7, 14 and 30 days after the call. Waiting: not enough days yet. At readout: tests and creatives, judged when they read out." });

    const hzBox = h("div");
    const H = Array.isArray(O && O.horizons) ? O.horizons : [7, 14, 30];
    const hzRows = H.map((x) => {
      const parts = { right: 0, wrong: 0, waiting: 0 };
      for (const t of T) { const z = (t.horizons || {})[String(x)]; if (!z) continue; if (z.verdict === "right") parts.right++; else if (z.verdict === "wrong") parts.wrong++; else parts.waiting++; }
      return { label: `${x} days`, parts };
    });
    if (!hzRows.some((r) => r.parts.right + r.parts.wrong + r.parts.waiting)) K.emptyState(hzBox, { art: "chart", title: "No pause or raise to check yet" });
    else K.charts.stacked(hzBox, hzRows, { keys: [{ key: "right", name: "Right" }, { key: "wrong", name: "Wrong" }, { key: "waiting", name: "Waiting" }],
      colors: ["var(--accent)", "var(--neg)", "var(--s3)"], height: 200, label: "Calls by days after", labelCol: "Checked after" });
    const scoredCards = (O && O.cards || []).filter((c) => c.scored).length;
    const hzCard = K.card({ id: "horizons", title: "Checked after 7, 14, 30 days", span: 6, body: hzBox, sub: `${scoredCards}/${(O && O.cards || []).length} rules scored`,
      help: "Each pause and raise, checked 7, 14 and 30 days after the call against what happened. An expert rule earns weight only from scored calls." });

    K.layout(el, "learn", [waiting ? draftsCard : null, scoresCard, goldCard, versCard, callsCard, hzCard, waiting ? null : draftsCard]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "learn", label: "Learning", icon: ICON, render,
    about: "Is the agent getting better? Versions replayed on your own days, the golden test suite, past calls scored later, and drafts from your no's.",
    badge: async (ctx) => { const d = await ctx.api("/api/learn"); return (d.drafts || []).filter((x) => x.status === "draft").length; },
  });
})();
