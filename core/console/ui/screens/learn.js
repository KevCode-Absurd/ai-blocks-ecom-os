/* Learning: is the agent getting better, and can its new versions be trusted? A scoreboard (the version running, the
   golden suite, past calls scored later), drafts from the owner's "no" waiting for a yes, the pack versions as a ladder
   with their replay scorecards (stage, replay, promote, roll back), the golden suite and the past calls.
   (The blind bench and the owner's grading page left this screen on 28 Nov at the owner's call; the grading code in
   core/eval/owner_grades.py stays.)
   Reads GET /api/learn. Writes only through POST /api/learn/draft, /api/versions/* and /api/golden/run, each logged with
   the owner's reason where one is asked. */
(() => {
  "use strict";
  const { h, fmt, info, hover, tip } = window.UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4 3 8.5l9 4.5 9-4.5z"/><path d="M7 10.8v4.4c0 1.5 2.2 2.8 5 2.8s5-1.3 5-2.8v-4.4"/><path d="M21 8.5V14"/></svg>';
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const VERDICT = { better: ["Better", "pos"], same: ["Same calls", "hold"], hold: ["Hold", "neg"], worse: ["Worse", "neg"] };

  /* ------------------------------------------------------------------ shared bits */
  const section = (title, tipText, right, ...kids) => h("section", { class: "card ln-sec" },
    h("div", { class: "card-h" }, h("h2", null, title), tipText ? info(tipText) : null, h("span", { class: "grow" }), right || null), ...kids);
  const meter = (n, of, cls) => h("span", { class: ["ln-meter", cls], role: "img", "aria-label": `${n} of ${of}` },
    h("i", { style: { width: of ? `${(100 * n) / of}%` : "0%" } }));
  const sign = (v, d = 1) => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d);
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
    window.UI.skeleton(el, ["big", "tile", "row", "big", "row"]);
    return api("/api/learn").then((d) => draw(el, d, ctx), (e) => window.UI.empty(el, { title: "Could not load Learning", hint: e.message, icon: "error" }));
  }

  /* ------------------------------------------------------------------ scoreboard: three numbers with a picture each */
  function scoreboard(V, G, O, prev) {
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

    return h("div", { class: "ln-sb three" }, running, golden, calls);
  }
  const GNAME = { "hard rules": ["Hard rules", "Must all pass: budget steps, tracking, sale days, spend caps."], numbers: ["Money maths", "Break-even, profit after ads and the other sums, checked to the rupee."], decisions: ["Past decision days", "Real days from your account, labelled by what happened in the weeks after. Some were not knowable on the day, so this group can never reach 100%."] };

  function draw(el, d, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    const V = d.versions || {}, G = d.golden, O = d.outcomes;
    const drafts = d.drafts || [];
    const hist = V.history || [];
    const last = hist[hist.length - 1];
    const prev = last && last.version === V.active ? last.from : null;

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
      scoreboard(V, G, O, prev),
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

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "learn", label: "Learning", icon: ICON, render,
    badge: async (ctx) => { const d = await ctx.api("/api/learn"); return (d.drafts || []).filter((x) => x.status === "draft").length; },
  });
})();
