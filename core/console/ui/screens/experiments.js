/* Experiments (PRD-buyer-desk.md 5.5): suggested tests from the gaps in the account's history (each with its
   hypothesis, metric, design, and the budget and days it needs at this account's cost per purchase), drafts, running
   and finished tests with their readout, the ledger of every applied change with its result 7 days later, and what
   the account's history taught. Nothing here sends anything to Meta: a draft is a plan you set up yourself.
   Reads GET /api/desk/experiments. Writes POST /api/desk/experiments/draft {suggestion_id} and
   /api/desk/experiments/status {id, status, verdict?, note?} (editor).
   Styles: screens/experiments.css (prefix ex-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3h6M10 3v6.5L4.6 18.2A1.8 1.8 0 0 0 6.1 21h11.8a1.8 1.8 0 0 0 1.5-2.8L14 9.5V3"/><path d="M7.5 15h9"/></svg>';
  const ABOUT = "Tests to run next, sized for this account, and what each change did 7 days later. Nothing goes to Meta.";
  const VERDICT = { worked: "Worked", didnt: "Didn't work", too_early: "Too early", not_applied: "Not applied", unclear: "Unclear" };
  const CONF = { strong: "Strong", likely: "Likely", early: "Early" };
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const S = { el: null, ctx: null, token: 0, tab: "suggested" };

  const x2 = (v) => (ok(v) ? (+v).toFixed(2) + "×" : "—");
  const mf = (m) => (m === "cpa" ? (v) => (ok(v) ? fmt.inr(v) : "—") : x2);
  const day = (iso) => (iso ? fmt.date(String(iso).slice(0, 10)) : "—");

  async function render(el, ctx) {
    S.el = el; S.ctx = ctx;
    const my = ++S.token;
    K.pageInfo({ title: "Experiments", body: ABOUT, more: "experiments" });
    K.skeleton(el, "dashboard");
    let d;
    try { d = await ctx.api("/api/desk/experiments"); } catch (e) {
      if (my !== S.token) return;
      el.replaceChildren();
      K.emptyState(el, { art: "chart", title: e.message || "Experiments did not load.", action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    el.replaceChildren(header(d));
    const suggested = [...(d.drafts || []).map((x) => ({ ...x, _draft: true })), ...(d.suggested || []).filter((t) => !t.draft_id)];
    const cols = [
      K.card({ id: "ex-suggested", title: "Suggested", span: 4, sub: `${suggested.length}`, cls: "ex-col",
        help: "Tests from gaps in the account's history, biggest first. A draft saves the plan only. [[suggested-tests]]",
        body: (b) => list(b, suggested, d, "suggested") }),
      K.card({ id: "ex-running", title: "Running", span: 4, sub: `${(d.running || []).length}`, cls: "ex-col",
        help: "Tests you started, and how far along they are. [[test-readout]]",
        body: (b) => list(b, d.running || [], d, "running") }),
      K.card({ id: "ex-finished", title: "Finished", span: 4, sub: `${(d.finished || []).length}`, cls: "ex-col",
        help: "Tests you closed, with your verdict. It goes to the agent's memory. [[test-readout]]",
        body: (b) => list(b, d.finished || [], d, "finished") }),
    ];
    const tabs = h("div", { class: "ex-tabs" });
    const seg = K.seg([{ value: "suggested", label: "Suggested" }, { value: "running", label: "Running" }, { value: "finished", label: "Finished" }], S.tab,
      (v) => { S.tab = v; mark(); }, { small: true, label: "Which tests" });
    tabs.append(seg.el);
    el.append(tabs);
    const grid = K.layout(el, "experiments", cols);
    const mark = () => { (grid.grid || el).querySelectorAll(".ex-col").forEach((c) => c.classList.toggle("ex-on", c.dataset.card === "ex-" + S.tab)); };
    mark();
  }

  function header(d) {
    const a = d.account || {};
    const n = d.ledger_summary || {};
    const read = (n.worked || 0) + (n.didnt || 0);
    const p = d.power || {};
    const cpa = { id: "cpa", label: K.term("cpa"), value: ok(a.cpa) ? fmt.inr(a.cpa) : "—", sub: `last ${a.days || 90} days`,
      help: "Sets what a test costs: each arm needs its purchases at this price." };
    const ledgerBtn = K.details({ title: "Ledger", sub: d.ledger && d.ledger.length ? `${d.ledger.length} changes` : null,
      body: (b) => { b.append(h("p", { class: "ex-muted" }, "Each change, 7 days before and after.", K.help("The goal metric in the 7 days before and after each applied change. [[ledger]]"))); ledger(b, d); } }, "Ledger");
    const histBtn = K.details({ title: "What history taught us", body: (b) => history(b, d.history || []) }, "Lessons");
    return K.takeaway({
      tools: [ledgerBtn, histBtn],
      verdict: "neutral", status: (d.running || []).length ? `${d.running.length} running` : "Nothing running",
      numbers: [
        { id: "suggested", label: "Suggested", value: fmt.num((d.suggested || []).length), sub: `${(d.drafts || []).length} draft${(d.drafts || []).length === 1 ? "" : "s"}` },
        { id: "read", label: "Changes read", value: read ? `${n.worked || 0} of ${read}` : "—", sub: "worked", help: "Changes read 7 days later that improved the goal metric." },
        { id: "early", label: "Waiting", value: fmt.num(n.too_early || 0), sub: "under 7 days" },
        cpa,
        { id: "arm", label: "Purchases an arm", value: fmt.num(p.purchases_per_arm), sub: "for a 20% lift",
          help: "Purchases each arm needs to see a 20% lift at 80% power. A rough guide. [[suggested-tests]]" },
      ],
    });
  }

  /* ---------------------------------------------------------------- the three lists */
  function list(b, items, d, kind) {
    if (!items.length) {
      b.append(h("p", { class: "ex-muted" }, kind === "suggested" ? "No gaps to test right now." : kind === "running" ? "No test running. Start one from a draft." : "No finished tests yet."));
      return;
    }
    const TOP = 3;
    const box = h("div", { class: "ex-list" }, items.slice(0, TOP).map((t) => item(t, d, kind)));
    b.append(box);
    if (items.length > TOP) {
      const more = h("button", { type: "button", class: "btn text sm ex-more" }, `Show all ${items.length}`);
      more.addEventListener("click", () => { box.append(...items.slice(TOP).map((t) => item(t, d, kind))); more.remove(); });
      b.append(more);
    }
  }

  function item(t, d, kind) {
    const sz = t.size || {};
    const metaBits = [t.design && t.design.label, t.metric_label || t.metric].filter(Boolean);
    const conf = t.confidence ? K.chip(CONF[t.confidence] || t.confidence, "neutral", { icon: false }) : null;
    if (conf) K.tip(conf, "How much data backs the read this test would settle. [[confidence]]");
    const sizeEl = ok(sz.read_days) ? h("div", { class: "ex-size num" },
      h("span", null, h("b", null, fmt.inr(sz.daily_per_arm_inr)), " a day an arm"),
      h("span", null, h("b", null, `${sz.read_days} days`), sz.read_on === "adds_to_cart" ? " (adds to cart)" : ""),
      ok(sz.budget_per_arm_inr) && sz.read_on !== "adds_to_cart" ? h("span", null, h("b", null, fmt.inr(sz.budget_per_arm_inr)), " an arm") : null) : null;
    if (sizeEl) K.tip(sizeEl, t.size_line ? t.size_line + " [[suggested-tests]]" : "The budget and days it needs. [[suggested-tests]]");
    const how = t.design && t.design.how ? K.details({ title: t.title, sub: "How to set it up",
      body: (b) => b.append(...[h("p", null, t.design.how), t.design.meta ? h("p", { class: "ex-muted" }, t.design.meta) : null].filter(Boolean)) }, "How to set it up") : null;
    const title = h("h3", null, t.title, t.hypothesis ? K.help({ title: "Hypothesis", body: t.hypothesis }) : null);
    const actions = h("div", { class: "ex-acts" });
    if (kind === "suggested" && !t._draft) {
      const b = h("button", { type: "button", class: "btn line sm", "data-role": "editor" }, "Create draft");
      b.addEventListener("click", () => post(b, "/api/desk/experiments/draft", { suggestion_id: t.id }, "Draft saved"));
      actions.append(b);
    } else if (kind === "suggested" && t._draft) {
      actions.append(h("span", { class: "ex-state" }, h("i", { class: "ex-dot draft", "aria-hidden": "true" }), "Draft saved"));
      const go = h("button", { type: "button", class: "btn line sm", "data-role": "editor" }, "Mark running");
      go.addEventListener("click", () => post(go, "/api/desk/experiments/status", { id: t.id, status: "running" }, "Marked running"));
      // one primary action; dropping the draft is the rarer choice, so it lives in the row's ⋯ menu. PRD 26.
      const more = K.rowMenu([{ label: "Drop this draft", hint: "Removes the plan. Nothing in Meta changes.", danger: true,
        onClick: () => post(more, "/api/desk/experiments/status", { id: t.id, status: "dropped" }, "Dropped") }], "More for this draft");
      more.setAttribute("data-role", "editor");
      K.tip(go, "Set it up in Meta first, then mark it running. The readout starts today.");
      actions.append(go, more);
    } else if (kind === "running") {
      const fin = h("button", { type: "button", class: "btn line sm", "data-role": "editor" }, "Mark finished");
      fin.addEventListener("click", () => finish(t));
      actions.append(fin);
    }
    const ro = t.readout;
    const prog = kind === "running" && ro ? h("div", { class: "ex-prog" },
      h("span", { class: "ex-track", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(Math.round((ro.progress || 0) * 100)) },
        h("i", { style: { width: Math.round((ro.progress || 0) * 100) + "%" } })),
      h("span", { class: "ex-muted num" }, `Day ${ro.days_in}` + (ok(ro.days_planned) ? ` of ${ro.days_planned}` : "")),
      ok(ro.purchases) ? h("span", { class: "ex-muted num" }, `${fmt.num(ro.purchases)} purchases · ${x2(ro.roas)}`) : null) : null;
    const res = kind === "finished" && t.result ? h("div", { class: "ex-state" }, h("i", { class: ["ex-dot", t.result.verdict], "aria-hidden": "true" }),
      VERDICT[t.result.verdict] || t.result.verdict, t.result.note ? K.help({ title: "Your note", body: t.result.note }) : null) : null;
    return h("article", { class: "ex-item" },
      title,
      h("div", { class: "ex-meta" }, metaBits.map((m) => h("span", null, m)), conf, t.why ? K.help({ title: "Why this test", body: t.why }) : null),
      t.tested ? h("p", { class: "ex-why" }, `Tested before: ${(VERDICT[t.tested] || t.tested).toLowerCase()}.`) : null,
      kind !== "finished" ? sizeEl : null, prog, res, how,
      t.start_date ? h("p", { class: "ex-muted" }, `Started ${day(t.start_date)}` + (t.readout_date ? `, read out ${day(t.readout_date)}` : "")) : null,
      actions.childNodes.length ? actions : null);
  }

  async function post(btn, url, body, done) {
    btn.disabled = true;
    try {
      await S.ctx.api(url, { method: "POST", body });
      K.toast(done, "ok");
      render(S.el, S.ctx);
    } catch (e) {
      K.toast(e.message || "That did not save", "err");
      btn.disabled = false;
    }
  }

  function finish(t) {
    let verdict = "unclear";
    const note = h("textarea", { class: "ex-note", rows: "3", maxlength: "500", placeholder: "What did you see? (optional)", "aria-label": "Note" });
    UI.modal({ title: "Finish the test", body: (b) => {
      b.append(h("p", { class: "ex-muted" }, t.title));
      const seg = K.seg([{ value: "worked", label: "Worked" }, { value: "didnt", label: "Didn't work" }, { value: "unclear", label: "Unclear" }], verdict,
        (v) => { verdict = v; }, { small: true, label: "Verdict" });
      b.append(seg.el, note);
    }, actions: [
      { label: "Cancel", kind: "text" },
      { label: "Save", kind: "primary", onClick: ({ close }) => {
        S.ctx.api("/api/desk/experiments/status", { method: "POST", body: { id: t.id, status: "finished", verdict, note: note.value } })
          .then(() => { K.toast(verdict === "unclear" ? "Saved" : "Saved, and added to the agent's memory", "ok"); close(); render(S.el, S.ctx); })
          .catch((e) => K.toast(e.message || "That did not save", "err"));
        return false;
      } },
    ] });
  }

  /* ---------------------------------------------------------------- the ledger */
  function ledger(b, d) {
    const rows = d.ledger || [];
    if (!rows.length) { b.append(h("p", { class: "ex-muted" }, "No applied changes yet.", K.help("Levers you apply show here with their 7-day result."))); return; }
    const f = mf(d.metric);
    const cols = ["Date", "Change", "Before", "After", "Change %", "Result", "Check on"];
    const th = cols.map((c, i) => {
      const x = h("th", { scope: "col", class: i >= 2 && i <= 4 ? "n" : null }, c);
      if (c === "Before") K.tip(x, `${d.metric_label || d.metric} in the 7 days before the change. [[read-back]]`);
      if (c === "After") K.tip(x, `${d.metric_label || d.metric} in the 7 days after, change day left out. [[read-back]]`);
      return x;
    });
    const tr = rows.map((r) => {
      const chg = ok(r.change) ? h("span", null, h("span", { class: ["ex-g", r.change >= 0 ? "up" : "down"], "aria-hidden": "true" }, r.change >= 0 ? "▲ " : "▼ "),
        fmt.pct(r.change, { sign: true })) : "—";
      const res = h("span", { class: "ex-state" }, h("i", { class: ["ex-dot", r.verdict], "aria-hidden": "true" }), VERDICT[r.verdict] || r.verdict);
      if (r.why) K.tip(res, r.why);
      return h("tr", null,
        h("td", { "data-label": "Date" }, day(r.at)),
        h("td", { "data-label": "Change", class: "ex-what" }, r.what || ""),
        h("td", { class: "n num", "data-label": "Before" }, f(r.before)),
        h("td", { class: "n num", "data-label": "After" }, f(r.after)),
        h("td", { class: "n num", "data-label": "Change %" }, chg),
        h("td", { "data-label": "Result" }, res),
        h("td", { "data-label": "Check on" }, r.verdict === "too_early" ? day(r.check_on) : "—"));
    });
    b.append(h("div", { class: "ex-tw" }, h("table", { class: "t ex-tbl" }, h("thead", null, h("tr", null, th)), h("tbody", null, tr))));
  }

  function history(b, items) {
    if (!items.length) { b.append(h("p", { class: "ex-muted" }, "Nothing learned yet.", K.help("The agent's lessons fill this in after the nightly run."))); return; }
    b.append(h("ul", { class: "ex-hist" }, items.map((x) => h("li", { class: x.kind }, x.text))));
  }

  window.SCREENS.push({ id: "experiments", label: "Experiments", icon: ICON, render, about: ABOUT, keywords: "tests experiments ledger a/b split history lessons" });
})();
