/* Actions: the agent's proposals as a dense, Linear-style issue list (Linear direction, 28 Nov). One question: which
   proposals deserve a yes first, and how much money rides on each? Metric header (waiting, money at stake, checks passed,
   overdue, decided), then cards the person can move or hide:
   1. Proposals: one row per ticket (type, id, side, name, confidence meter, check dots, an impact bar and ₹ a month,
      Approve / Reject). Status tabs filter it; a row opens the full detail in a drawer.
   2. What waits: a donut of the waiting proposals by kind, with how sure the agent is.
   3. Money at stake: a histogram of every priced proposal's ₹ a month (mean and median marked).
   4. Safety checks: a heatmap of tickets × rules (passed, failed, skipped).
   Keys: J/K or arrows move, A approve, R or S reject, Enter opens the detail.
   Reads GET /api/actions and the decision times from /api/impact. Writes only POST /api/actions/decide. Styles: actions.css (ax-). */
(() => {
  "use strict";
  const { h, fmt, info, hover, tip } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M8.2 12.4l2.6 2.6 5-5.4"/></svg>';
  const TAB_KEY = "aib-actions-tab";
  const NS = "http://www.w3.org/2000/svg";

  // one 24px line icon per action type
  const TYPE = {
    pause: '<path d="M9 6.5v11M15 6.5v11"/>',
    kill: '<path d="M9 6.5v11M15 6.5v11"/>',
    restart: '<path d="M8 6.5v11l9-5.5z"/>',
    budget: '<path d="M4 17l5-5 4 4 7-7"/><path d="M15 9h5v5"/>',
    scale: '<path d="M4 17l5-5 4 4 7-7"/><path d="M15 9h5v5"/>',
    reduce: '<path d="M4 7l5 5 4-4 7 7"/><path d="M15 15h5v-5"/>',
    launch_test: '<rect x="4" y="5" width="16" height="14" rx="2.5"/><path d="M12 5v14"/>',
    duplicate_draft: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 4H6a2 2 0 0 0-2 2v10"/>',
    refresh_creative: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/>',
  };
  const TYPE_WORD = { pause: "Pause", kill: "Pause", restart: "Restart", budget: "Budget", scale: "Scale budget", reduce: "Cut budget",
    launch_test: "Test", duplicate_draft: "Draft copy", refresh_creative: "New creative" };
  const SIDE = { pause: "PAUSE", kill: "PAUSE", restart: "RESTART", budget: "BUDGET", scale: "SCALE", reduce: "CUT",
    launch_test: "TEST", duplicate_draft: "DRAFT", refresh_creative: "CREATIVE" };
  const STATUS = { waiting: "Waiting", approved: "Approved", rejected: "Rejected", write_now: "Done by agent", draft_only: "Saved as draft",
    blocked: "Blocked by a rule", view_only: "View only" };
  const TABS = [
    { id: "waiting", label: "Waiting", test: (s) => s === "waiting" },
    { id: "approved", label: "Approved", test: (s) => s === "approved" },
    { id: "rejected", label: "Rejected", test: (s) => s === "rejected" },
    { id: "done", label: "Done", test: (s) => !["waiting", "approved", "rejected"].includes(s) },
    { id: "all", label: "All", test: () => true },
  ];
  const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  const CHECK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';

  const S = { decidedAt: {}, decisions: {}, shown: new Set() };  // ticket_id -> "10:42" for decisions made in this session
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const html = (str) => h("span", { html: str, style: { display: "contents" } });
  const side = (a) => SIDE[a.action] || String(a.action || "action").split("_")[0].toUpperCase();
  const shortId = (id) => "#" + String(id || "").replace(/^T-\d{4}-/, "");
  const hhmm = (d = new Date()) => String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const store = window.UI.store;
  const sel = (id) => `[data-id="${CSS.escape(id)}"]`;

  function iconEl(type, cls) {
    const s = document.createElementNS(NS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", cls || "ax-ti"); s.setAttribute("aria-hidden", "true");
    s.innerHTML = TYPE[type] || '<circle cx="12" cy="12" r="3.5"/>';
    return s;
  }

  /** the quoted campaign in a title ("Pause “BL - TOF - New Video Ads - 18/11”") -> {name: "New Video Ads", stage: "TOF"} */
  function shortName(a) {
    const m = /[“"]([^”"]+)[”"]/.exec(a.title || "");
    const full = m ? m[1] : (a.entity || a.title || a.action || "");
    const parts = String(full).split(/\s+[-–—]\s+/);
    let stage = null;
    if (parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) { stage = parts[1].toUpperCase(); parts.splice(0, 2); }
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) parts.pop();
    return { name: parts.join(" - ") || full, stage };
  }

  // ---------------------------------------------------------------- the money: what this action is worth a month

  // At break-even ROAS gross profit equals spend, so profit after ads per rupee of spend is roas/breakeven − 1.
  function effect(a) {
    const t = a.action;
    const kind = ["pause", "kill", "reduce"].includes(t) || (a.budget_after != null && a.budget_now != null && a.budget_after < a.budget_now) ? "save" : "grow";
    if (a.gp_at_stake != null) return { kind, value: Math.abs(a.gp_at_stake), est: false };
    if (a.budget_now != null && a.roas_window != null && a.breakeven_roas) {
      const after = ["pause", "kill"].includes(t) ? 0 : (a.budget_after ?? a.budget_now);
      const v = (after - a.budget_now) * 30 * (a.roas_window / a.breakeven_roas - 1);
      if (Math.abs(v) >= 1) return { kind: v >= 0 ? kind : "cost", value: Math.abs(v), est: true };
    }
    return null;
  }
  const EST_NOTE = "Estimate: daily budget change × 30 days × profit per rupee of spend at this ROAS (ROAS ÷ break-even − 1).";
  const signed = (e) => (e ? (e.kind === "cost" ? -e.value : e.value) : null);
  const KIND_WORD = { save: "save", grow: "grow", cost: "costs" };

  function money(a, { big = false } = {}) {
    const e = effect(a);
    if (!e) return h("div", { class: ["ax-money", "none", big && "big"] }, h("b", { class: "num" }, "—"), h("small", null, "not priced"));
    const el = h("div", { class: ["ax-money", big && "big"] },
      h("b", { class: "num" }, (e.est ? "≈ " : "") + fmt.inr(signed(e), { sign: true })),
      h("small", null, h("span", { class: ["ax-ar", e.kind === "cost" ? "dn" : "up"], "aria-hidden": "true" }, e.kind === "cost" ? "▼" : "▲"), " /mo · " + KIND_WORD[e.kind]));
    hover(el, () => tip.text(e.est ? "Estimated" : "From the agent", e.est ? EST_NOTE : "Gross profit a month, from the agent."));
    return el;
  }

  // ---------------------------------------------------------------- small visuals

  /** ROAS against break-even on one scale: loss zone left of the tick, profit zone right, a dot for the ticket */
  function roasScale(roas, be) {
    if (!ok(roas) || !ok(be) || !(be > 0)) return null;
    const max = Math.max(be * 2, roas * 1.15);
    const at = (v) => Math.max(0, Math.min(100, (v / max) * 100));
    const loss = roas < be;
    const el = h("div", { class: ["ax-rs", loss ? "loss" : "gain"], role: "img", "aria-label": `ROAS ${fmt.roas(roas, { exact: true })} against break-even ${fmt.roas(be, { exact: true })}` },
      h("span", { class: "ax-rs-l" }, "ROAS"),
      h("span", { class: "ax-rs-t" },
        h("i", { class: "z neg", style: { width: at(be) + "%" } }), h("i", { class: "z pos", style: { left: at(be) + "%", right: "0" } }),
        h("i", { class: "be", style: { left: at(be) + "%" } }),
        h("i", { class: "v", style: { left: at(roas) + "%" } })),
      h("b", { class: "num" }, fmt.roas(roas, { exact: true })),
      h("span", { class: "ax-rs-be num" }, "BE " + fmt.roas(be, { exact: true })));
    hover(el, () => tip.rows("ROAS vs break-even", [{ value: fmt.roas(roas, { exact: true }), color: loss ? "var(--neg)" : "var(--pos)", name: "in the window" },
      { value: fmt.roas(be, { exact: true }), color: "var(--text)", name: "break-even", rule: true }]));
    return el;
  }

  /** Daily budget now and after, as two bars with the change */
  function budgetBA(a) {
    const type = a.action;
    if (!["budget", "scale", "reduce", "pause", "kill", "restart"].includes(type) || a.budget_now == null) return null;
    const now = +a.budget_now || 0, after = ["pause", "kill"].includes(type) ? 0 : +(a.budget_after ?? now);
    const max = Math.max(now, after, 1);
    const ch = now ? (after - now) / now : null;
    const row = (label, v, cls) => h("div", { class: ["ax-ba-r", cls] }, h("span", null, label),
      h("span", { class: "ax-ba-t" }, h("i", { class: cls === "after" ? "k-anim" : null, style: { width: Math.max(v ? 1.5 : 0, (v / max) * 100) + "%" } })),
      h("b", { class: "num" }, v === 0 ? "₹0" : fmt.inr(v)));
    return h("div", { class: "ax-ba", role: "img", "aria-label": `Daily budget ${fmt.inr(now)} to ${fmt.inr(after)}` },
      h("span", { class: "ax-ba-h" }, "Budget / day", ch != null ? h("span", { class: "num" }, after === 0 ? "off" : fmt.delta(ch)) : null),
      row("Now", now, "now"), row("After", after, "after"));
  }

  function picture(a) {
    const type = a.action;
    if (type === "launch_test" || type === "duplicate_draft") {
      return h("div", { class: "ax-pic", role: "img", "aria-label": "A split test that starts as a paused draft" },
        h("span", { class: "ax-split" }, h("i", null, "Now"), h("i", { class: "b" }, "Test")), h("small", null, "starts paused"));
    }
    if (type === "refresh_creative") {
      return h("div", { class: "ax-pic", role: "img", "aria-label": "Swap tired ads for new ones" },
        h("span", { class: "ax-ads" }, h("i", { class: "old" }), h("i", { class: "old" }), html(ARROW), h("i"), h("i")), h("small", null, "new ads from briefs"));
    }
    return null;
  }

  const CHECK_WORD = { PASS: "passed", SKIP: "skipped", FAIL: "failed" };
  /* Each check names a rule ("R3 max daily spend"). The rule's own words come from GET /api/rules (read once), so a
     hover or focus on a check says what it checks and why it matters. */
  let RULES = null, rulesP = null;
  function loadRules() {
    if (!rulesP) rulesP = window.UI.api("/api/rules").then((d) => { RULES = Object.fromEntries(((d && d.rules) || []).map((r) => [r.id, r])); }).catch(() => { RULES = {}; });
    return rulesP;
  }
  function ruleWhy(name) {
    const m = /^(R\d+)/.exec(String(name || ""));
    const r = m && RULES ? RULES[m[1]] : null;
    if (!r) return { id: m ? m[1] : null, label: name, what: name };
    const nums = (r.numbers || []).map((x) => `${x.label} ${x.value}`).join(", ");
    return { id: name, what: r.rule + (nums ? ` For this brand: ${nums}.` : ""),
      why: r.hard ? "Checked in code before every change: a change that fails it never reaches you or Meta." : "A guide for the agent's calls. You can override it with a reason, which is kept." };
  }
  function checks(list) {
    if (!list || !list.length) return null;
    const pass = list.filter((c) => c.status === "PASS").length;
    const fail = list.filter((c) => c.status === "FAIL").length;
    const el = h("span", { class: ["ax-checks", fail && "fail"], tabindex: "-1", role: "img", "aria-label": `${pass} of ${list.length} checks passed${fail ? `, ${fail} failed` : ""}` },
      h("span", { class: "ax-dots" }, list.map((c) => h("i", { class: (c.status || "").toLowerCase() }))),
      h("span", { class: "num" }, fail ? `${fail} failed` : `${pass}/${list.length} checks`));
    hover(el, () => tip.rows("Safety checks", list.map((c) => ({ value: CHECK_WORD[c.status] || c.status, name: c.rule,
      color: c.status === "PASS" ? "var(--text)" : c.status === "FAIL" ? "var(--neg)" : "var(--line-2)" }))));
    return el;
  }

  /** "Simulator: over the last 12 months this rule lost ₹92,175 ...; verdict avoid." -> {cls, amt, verdict, text} */
  function simRead(note) {
    if (!note) return null;
    const v = /verdict\s+(\w+)/i.exec(note);
    const verdict = v ? v[1].toLowerCase() : null;
    const m = /(lost|gained|made|added|saved)\s+₹\s?([\d,]+)/i.exec(note);
    const amt = m ? (/lost/i.test(m[1]) ? -1 : 1) * +m[2].replace(/,/g, "") : null;
    return { verdict, amt, cls: verdict === "avoid" || (amt !== null && amt < 0) ? "neg" : verdict === "recommend" || (amt !== null && amt > 0) ? "pos" : "hold",
      text: note.replace(/^Simulator:\s*/i, "").replace(/;?\s*verdict\s+\w+\.?$/i, "") };
  }
  function simChip(note) {
    const r = simRead(note);
    if (!r) return null;
    const el = h("span", { class: ["pill", r.cls, "ax-sim"] }, "Replay ",
      r.amt !== null ? h("b", { class: "num" }, fmt.inr(r.amt, { sign: true }) + "/12mo") : null, r.verdict ? " · " + r.verdict : "");
    hover(el, () => tip.text("12-month replay of this rule", r.text));
    return el;
  }

  function confidence(c) {
    if (!c) return null;
    const n = { low: 1, medium: 2, high: 3 }[c] || 0;
    return h("span", { class: "ax-conf", title: `Agent confidence: ${c}` }, h("span", { class: "ax-conf-l" }, "Confidence"),
      h("span", { class: "ax-meter", "aria-hidden": "true" }, [1, 2, 3].map((i) => h("i", { class: i <= n ? "on" : null }))),
      c === "low" ? "low · test first" : c);
  }
  const overdue = (a) => (a.days_overdue || 0) > 0 ? h("span", { class: "ax-tag" }, a.days_overdue + "d overdue") : null;
  const chipWord = (st) => (st === "waiting" ? "Pending" : st === "approved" ? "Approved" : st === "rejected" ? "Rejected" : STATUS[st] || st);

  // ---------------------------------------------------------------- screen

  async function render(el, ctx) {
    const api = ctx.api || window.UI.api;
    loadRules();
    el.classList.add("ax");
    K.skeleton(el, "dashboard");
    let data;
    try { data = await api("/api/actions"); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load actions", action: { label: "Try again", onClick: () => render(el, ctx) } }); return; }
    let justDecided = null;
    let tab = store.get(TAB_KEY);
    if (!TABS.some((t) => t.id === tab)) tab = "waiting";
    if (tab === "waiting" && !data.items.some((x) => x.status === "waiting") && data.items.length) tab = "all";

    const weight = (x) => { const v = signed(effect(x)); return v === null ? -Infinity : v; };
    const sorted = () => [...data.items].sort((a, b) => (a.status === "waiting" ? 0 : 1) - (b.status === "waiting" ? 0 : 1) || weight(b) - weight(a) || (b.spend ?? 0) - (a.spend ?? 0));

    /* ------------------------------------------------ the metric header */
    function header(waiting) {
      const priced = waiting.filter((x) => effect(x));
      const total = priced.reduce((s0, x) => s0 + signed(effect(x)), 0);
      const anyEst = priced.some((x) => effect(x).est);
      const top = priced[0] || waiting[0];
      const late = waiting.filter((x) => (x.days_overdue || 0) > 0).length;
      const allChecks = waiting.flatMap((x) => x.checks || []);
      const nPass = allChecks.filter((c) => c.status === "PASS").length, nFail = allChecks.filter((c) => c.status === "FAIL").length, nRun = allChecks.filter((c) => c.status !== "SKIP").length;
      const decided = data.items.filter((x) => x.status === "approved" || x.status === "rejected");
      const headlineText = !waiting.length
        ? "All clear — nothing is waiting for your approval right now."
        : priced.length
          ? `${waiting.length} proposal${waiting.length === 1 ? " waits" : "s wait"} for your yes, worth ${anyEst ? "about " : ""}${fmt.inr(total, { sign: true })}/mo if approved${nFail ? ` (${nFail} failed safety checks)` : nRun ? ` · ${nPass}/${nRun} checks passed` : ""}.`
          : `${waiting.length} proposal${waiting.length === 1 ? " waits" : "s wait"} for your yes (tests and creative refreshes — priced once they run)${nRun ? ` · ${nPass}/${nRun} safety checks passed` : ""}.`;
      return K.takeaway({
        headline: { text: headlineText, action: top ? { label: "Review first", onClick: () => jump(top.ticket_id) } : null },
        verdict: !waiting.length ? "good" : nFail ? "bad" : "attention",
        status: waiting.length ? `${waiting.length} need${waiting.length === 1 ? "s" : ""} you` : "All clear",
        say: waiting.length ? (priced.length ? `Worth ${anyEst ? "about " : ""}${fmt.inr(total)} a month if you approve the priced ones.` : "None of the waiting proposals moves money yet: tests and new creative are judged when they read out.") : "Nothing needs a yes. The agent checks again at its next run.",
        numbers: [
          { id: "ax-wait", label: "Waiting", value: String(waiting.length), sub: `${priced.length} priced`, help: "Proposals that wait for your yes. Nothing changes in the ad account without it." },
          { id: "ax-stake", label: "At stake", value: priced.length ? (anyEst ? "≈ " : "") + fmt.inr(total, { sign: true }) : "—", sub: priced.length ? "/mo" : "not priced",
            help: "What the waiting proposals are worth a month if you approve them, net of any that cost money. " + EST_NOTE },
          { id: "ax-checks", label: "Checks passed", value: nRun ? `${nPass}/${nRun}` : "—", sub: nFail ? `${nFail} failed` : `${allChecks.length - nRun} skipped`,
            help: "Safety rules checked in code before a change can reach Meta. Skipped checks do not apply to that kind of change. A change that fails one never goes out." },
          { id: "ax-late", label: "Overdue", value: String(late), sub: late ? "days late" : "on time", help: "Waiting proposals past the day the agent wanted an answer." },
          { id: "ax-done", label: "Decided", value: String(decided.length), sub: `${decided.filter((x) => x.status === "approved").length} approved · ${data.dry_run ? "dry run" : "live"}`,
            help: data.dry_run ? "Dry run is on: an approval is logged and checked, but no change is sent to Meta." : "Approved changes are sent to Meta." },
        ],
        action: top ? { label: "Review first", onClick: () => jump(top.ticket_id) } : null,
        more: { title: "How the money is worked out", body: (b) => b.append(
          h("section", { class: "dr-sec" }, h("h3", null, "Priced by the agent"), h("p", null, "When the agent knows the gross profit a change moves, that number is shown as is.")),
          h("section", { class: "dr-sec" }, h("h3", null, "Estimated (≈)"), h("p", null, EST_NOTE)),
          h("section", { class: "dr-sec" }, h("h3", null, "Not priced"), h("p", null, "Tests and new creative have no number until they read out. They are judged on the result.")),
          h("section", { class: "dr-sec" }, h("h3", null, "Keys"), h("p", null, "J or K move between proposals, A approves, R or S rejects with a reason, Enter opens the detail."))) },
      });
    }

    /* ------------------------------------------------ what waits: donut by kind */
    function mixCard(waiting) {
      const body = h("div", { class: "ax-mix" });
      const card = K.card({ id: "mix", title: "What waits", span: 4, body, help: "The waiting proposals by kind, and how sure the agent is about them. Low confidence means test it first." });
      if (!waiting.length) { K.emptyState(body, { art: "calm", title: "Inbox zero" }); return card; }
      const by = new Map();
      for (const a of waiting) { const w = TYPE_WORD[a.action] || a.action; by.set(w, (by.get(w) || 0) + 1); }
      const ring = h("div");
      K.charts.donut(ring, [...by.entries()].sort((a, b) => b[1] - a[1]).map(([name, value]) => ({ name, value })),
        { center: String(waiting.length), sub: "waiting", fmt: (v) => fmt.num(v), size: 120, label: "Waiting proposals by kind" });
      const conf = (c) => waiting.filter((x) => x.confidence === c).length;
      body.append(ring, K.stats([
        { label: "Sure", value: String(conf("high")), help: "High confidence: the numbers clearly back it." },
        { label: "Fairly sure", value: String(conf("medium")) },
        { label: "Test first", value: String(conf("low")), help: "Low confidence: the agent suggests a small test before a full change." },
      ]));
      return card;
    }

    /* ------------------------------------------------ money at stake: a histogram */
    function moneyCard() {
      const vals = data.items.map((a) => ({ a, e: effect(a) })).filter((x) => x.e).map((x) => ({ value: signed(x.e), label: `${shortId(x.a.ticket_id)} ${shortName(x.a).name}` }));
      const box = h("div");
      const card = K.card({ id: "money", title: "Money at stake", span: 4, sub: `${vals.length} priced`, body: box,
        help: "Every priced proposal (waiting and decided) by what it is worth a month. Solid line: mean; dashed: median. Below zero costs money. " + EST_NOTE });
      if (!vals.length) K.emptyState(box, UI.moneyHidden ? { art: "calm", title: "Hidden by the owner", hint: "Profit at stake is private." }
        : { art: "chart", title: "No rupee-priced proposals yet",
          hint: "Tests and creative refreshes don't carry a monthly rupee estimate until they run. Budget and pause levers are priced automatically.",
          action: { label: "Inspect campaign levers", href: "#analysis" } });
      else K.charts.hist(box, vals, { fmt: (v) => fmt.inr(v, { sign: true }), unit: "proposals", xLabel: "₹ a month", split: 0, splitLabel: "Costs money", height: 200, label: "Proposals by money a month" });
      return card;
    }

    /* ------------------------------------------------ safety checks: tickets × rules */
    function checksCard(list) {
      const rows = list.filter((a) => (a.checks || []).length).slice(0, 12);
      const rid = (c) => (/^(R\d+)/.exec(c.rule) || [null, c.rule])[1];
      const ids = [...new Set(rows.flatMap((a) => a.checks.map(rid)))];
      const box = h("div");
      const card = K.card({ id: "checks", title: "Safety checks", span: 4, sub: rows.length ? `${rows.length} × ${ids.length} rules` : null, body: box,
        help: "Each row is a proposal, each column a rule checked in code before a change can reach Meta. Shaded: passed. Red: failed (it never goes out). Blank: does not apply. Hover a cell for the rule." });
      if (!rows.length) { K.emptyState(box, { art: "calm", title: "No checks to show" }); return card; }
      const V = { PASS: 1, FAIL: -1 };
      const find = (a, id) => a.checks.find((x) => rid(x) === id);
      const values = rows.map((a) => ids.map((id) => { const c = find(a, id); return c && V[c.status] !== undefined ? V[c.status] : null; }));
      const notes = rows.map((a) => ids.map((id) => { const c = find(a, id); return c ? `${c.rule} · ${CHECK_WORD[c.status] || c.status}` : null; }));
      K.charts.heatmap(box, { rows: rows.map((a) => `${shortId(a.ticket_id)} ${side(a)}`), cols: ids, values, notes },
        { fmt: (v) => (v > 0 ? "passed" : v < 0 ? "failed" : "skipped"), rowLabel: "Proposal", low: "skipped", high: "passed", label: "Safety checks by proposal and rule" });
      return card;
    }

    /* ------------------------------------------------ the list: one dense row per ticket */
    function row(a, maxV) {
      const e = effect(a), sn = shortName(a), st = a.status, waiting = st === "waiting";
      const d = S.decisions[a.ticket_id];
      const at = S.decidedAt[a.ticket_id] || (d && d.at ? fmt.date(d.at) : "");
      const bar = h("span", { class: "ax-imp" }, e ? h("i", { class: ["k-anim", e.kind === "cost" && "cost"], style: { width: Math.max(3, (e.value / maxV) * 100) + "%" } }) : h("i", { class: "na" }));
      const nm = h("span", { class: "ax-nm" }, h("b", { title: a.title || sn.name }, sn.name), sn.stage ? h("small", null, sn.stage) : null);
      const mv = h("span", { class: "ax-mv" }, bar, h("b", { class: ["num", !e && "none"] }, e ? (e.est ? "≈ " : "") + fmt.inr(signed(e), { sign: true }) : "—"));
      const r = h("li", { class: ["ax-row", st, a.ticket_id === justDecided && "just"], tabindex: "0", "data-id": a.ticket_id, role: "listitem",
        "aria-label": `${shortId(a.ticket_id)} ${side(a)}: ${a.title}. ${e ? fmt.inr(signed(e), { sign: true }) + " a month" : "not priced"}.` },
        h("span", { class: "ax-type" }, iconEl(a.action)),
        h("span", { class: "ax-id num", title: a.ticket_id }, shortId(a.ticket_id)),
        h("span", { class: "ax-side" }, side(a)),
        nm,
        h("span", { class: "ax-cf" }, confidence(a.confidence)),
        h("span", { class: "ax-ck" }, checks(a.checks)),
        mv,
        waiting ? h("span", { class: "ax-btns" },
          h("button", { class: "btn sm ax-yes", type: "button", "data-do": "approve", onclick: () => { if (!r.classList.contains("busy")) decide(a, "approved", r); } }, "Approve"),
          h("button", { class: "btn text sm", type: "button", "data-do": "reject", onclick: () => { if (!r.classList.contains("busy")) decide(a, "rejected", r); } }, "Reject"))
          : h("span", { class: "ax-done" }, h("span", { class: ["ax-st", st] }, st === "approved" ? html(CHECK) : null, chipWord(st)),
            st === "approved" && data.dry_run ? h("span", { class: "ax-tag" }, "not live") : null, at ? h("span", { class: "ax-when num" }, at) : null));
      r.addEventListener("click", (ev) => { if (!ev.target.closest("button")) openDrawer(a); });
      K.tip(nm, { title: a.title, body: [a.why, (a.days_overdue || 0) > 0 ? `${a.days_overdue} days overdue.` : null, a.sim_note].filter(Boolean).join(" ") || "No reason given." });
      if (e) K.tip(mv, { title: e.est ? "Estimated" : "From the agent", body: `${(e.est ? "≈ " : "") + fmt.inr(signed(e), { sign: true })} a month · ${KIND_WORD[e.kind]}. ${e.est ? EST_NOTE : "Gross profit a month, from the agent."}` });
      return r;
    }

    function tabs(items) {
      const counts = Object.fromEntries(TABS.map((t) => [t.id, items.filter((x) => t.test(x.status)).length]));
      return K.seg(TABS.map((t) => ({ value: t.id, label: `${t.label} ${counts[t.id]}` })), tab,
        (v) => { tab = v; store.set(TAB_KEY, v); draw(); }, { small: true, label: "Show" }).el;
    }

    let drawn = false;
    function draw() {
      const items = sorted();
      const waiting = items.filter((x) => x.status === "waiting");
      const T = TABS.find((t) => t.id === tab) || TABS[0];
      const shown = items.filter((x) => T.test(x.status));
      const maxV = Math.max(1, ...items.map((x) => (effect(x) ? effect(x).value : 0)));
      const list = h("ul", { class: "ax-list", role: "list", "aria-label": "Proposals" }, shown.map((a) => row(a, maxV)));
      if (!shown.length) K.emptyState(list, { art: "calm", title: tab === "waiting" ? "Nothing needs a yes" : `Nothing ${T.label.toLowerCase()} yet`,
        action: tab !== "all" ? { label: "Show all", onClick: () => { tab = "all"; store.set(TAB_KEY, tab); draw(); } } : null });
      const queue = K.card({ id: "queue", title: "Proposals", span: 12, hero: true, cls: "ax-queue", body: list, tools: [tabs(items)],
        sub: data.day ? "run " + fmt.date(data.day) : null,
        help: "Waiting first, biggest money first. The bar is ₹ a month (grey: costs money; dashed: not priced yet). Hover a name for the agent's reason; click a row for the detail. Keys: J K move, A approve, R reject, Enter opens." });
      const cards = [queue, mixCard(waiting), moneyCard(), checksCard(waiting.length ? waiting : items)];
      const take = header(waiting);
      if (drawn) [take, ...cards].forEach((c) => c && c.classList.add("k-still"));   // only the first paint animates
      el.replaceChildren(take);
      K.layout(el, "actions", cards);
      drawn = true;
    }

    function jump(id) {
      let t = el.querySelector(".ax-row" + sel(id));
      if (!t) { tab = "all"; store.set(TAB_KEY, tab); draw(); t = el.querySelector(".ax-row" + sel(id)); }
      if (!t) return;
      t.scrollIntoView({ block: "center", behavior: reduced() ? "auto" : "smooth" });
      t.focus({ preventScroll: true });
      t.classList.remove("flash"); void t.offsetWidth; t.classList.add("flash");
    }

    // ------------------------------------------------------------ drawer: the full detail of one action

    let closeDrawer = () => {};
    function openDrawer(a) {
      const e = effect(a);
      const kv = (k, v) => (v == null || v === "" ? null : [h("dt", null, k), h("dd", null, v)]);
      const sim = simRead(a.sim_note);
      const activity = h("ul", { class: "ax-act" });
      const fillActivity = () => {
        const d = S.decisions[a.ticket_id];
        const at = d ? fmt.date(d.at) + " " + String(d.at).slice(11, 16) : S.decidedAt[a.ticket_id];
        activity.replaceChildren(
          at ? h("li", null, h("span", { class: "num" }, at), h("span", null, (STATUS[a.status] || a.status) + (d && d.by ? " by " + d.by : ""), d && d.why ? h("q", null, d.why) : null)) : null,
          a.status === "approved" && data.dry_run ? h("li", null, h("span", { class: "num" }, "Next"), h("span", null, "Goes live when dry run is off")) : null,
          a.status === "waiting" ? h("li", null, h("span", { class: "num" }, "Now"), h("span", null, "Waiting on you")) : null);
      };
      fillActivity();
      const go = (decision) => { const c = el.querySelector(sel(a.ticket_id)); closeDrawer(); decide(a, decision, c); };
      const facts = (a.facts || []).filter((f) => !/^Simulator:/i.test(f));
      const viz = [budgetBA(a), roasScale(a.roas_window, a.breakeven_roas), picture(a)].filter(Boolean);
      closeDrawer = window.UI.drawer({
        title: a.title,
        sub: `${shortId(a.ticket_id)} · ${TYPE_WORD[a.action] || a.action}`,
        tags: [{ label: chipWord(a.status), kind: a.status === "approved" ? "pos" : a.status === "rejected" ? "neg" : "hold" }],
        body(b) {
          b.classList.add("ax-dr");
          b.append(
            h("div", { class: "ax-dr-money" }, money(a, { big: true }), h("span", { class: "grow" }), confidence(a.confidence), overdue(a), e && e.est ? info(EST_NOTE) : null),
            a.why ? h("p", { class: "ax-dr-why" }, a.why) : null,
            viz.length ? h("div", { class: "ax-dr-viz" }, viz) : null,
            h("dl", { class: "kv ax-kv" },
              kv("For", a.entity), kv("Level", a.level),
              kv("Spend", ok(a.spend) ? fmt.inr(a.spend) : null), kv("Orders", ok(a.purchases) ? fmt.num(a.purchases) : null),
              kv("Budget", a.budget_now != null ? fmt.inr(a.budget_now) + " → " + (["pause", "kill"].includes(a.action) ? "₹0" : a.budget_after != null ? fmt.inr(a.budget_after) : "—") : null),
              kv("Route", a.route_why), kv("Undo", a.undo), kv("Reference", h("span", { class: "num" }, a.ticket_id))),
            sim ? h("section", { class: "dr-sec" }, h("h3", null, "12-month replay"), h("p", { class: ["dr-say", sim.cls === "hold" ? null : sim.cls] }, sim.text)) : null,
            facts.length ? h("section", { class: "dr-sec" }, h("h3", null, "Facts"), h("ul", { class: "ax-facts" }, facts.map((f) => h("li", null, f)))) : null,
            (a.checks || []).length ? h("section", { class: "dr-sec" }, h("h3", null, "Checks"),
              h("ul", { class: "ax-cl" }, a.checks.map((c) => window.UI.why(h("li", { class: (c.status || "").toLowerCase() }, h("i", { "aria-hidden": "true" }), h("span", null, c.rule), h("b", null, CHECK_WORD[c.status] || c.status)), ruleWhy(c.rule))))) : null,
            h("section", { class: "dr-sec" }, h("h3", null, "Activity"), activity),
            a.status === "waiting" ? h("div", { class: "ax-dr-f" },
              h("button", { class: "btn primary", type: "button", onclick: () => go("approved") }, "Approve"),
              h("button", { class: "btn line", type: "button", onclick: () => go("rejected") }, "Reject")) : null);
        },
      }) || (() => {});
      if (a.status !== "waiting" && !S.decisions[a.ticket_id]) loadDecisions().then(fillActivity);
    }

    // when each decision was made (from /api/impact), for the Decided rows and the drawer's activity list
    async function loadDecisions() {
      try {
        const d = ctx.impact ? await ctx.impact() : await api("/api/impact");
        for (const x of (d && d.decisions) || []) if (!S.decisions[x.ticket_id]) S.decisions[x.ticket_id] = x;
      } catch (e) { /* the endpoint is optional */ }
    }

    // ------------------------------------------------------------ decide

    async function decide(a, decision, cardEl) {
      if (cardEl && cardEl.classList.contains("busy")) return;
      let why = "";
      if (decision === "rejected") {
        why = await askReason(a);
        if (why == null) return;
      }
      if (cardEl) cardEl.classList.add("busy");
      try {
        await api("/api/actions/decide", { method: "POST", body: { ticket_id: a.ticket_id, decision, why } });
      } catch (e) {
        if (cardEl) cardEl.classList.remove("busy");
        window.UI.toast(e.message, "err");
        return;
      }
      S.decidedAt[a.ticket_id] = hhmm();
      const e = effect(a);
      window.UI.toast(decision === "approved"
        ? "Approved" + (e && e.kind !== "cost" ? `: ${e.est ? "≈ " : ""}${fmt.inr(e.value)}/mo` : "") + (data.dry_run ? ". Not live yet: dry run." : ".")
        : "Rejected. Your reason is logged.", "ok");
      const next = cardEl && cardEl.nextElementSibling;
      a.status = decision;
      justDecided = a.ticket_id;
      draw();
      if (ctx.refreshBadges) ctx.refreshBadges();
      if (window.UI.refreshTape) window.UI.refreshTape();
      const nextId = next && next.dataset && next.dataset.id;
      const focusTo = (nextId && el.querySelector(sel(nextId))) || el.querySelector(".ax-row.waiting");
      if (focusTo) focusTo.focus({ preventScroll: true });
      try {
        data = await api("/api/actions");
        if (!el.isConnected) return;
        const fid = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.id : null;
        draw();
        const f = fid && el.querySelector(sel(fid));
        if (f) f.focus({ preventScroll: true });
      } catch (err) { /* keep the local state */ }
    }

    function askReason(a) {
      return new Promise((resolve) => {
        let input, err, settled = false;
        const finish = (v) => { if (!settled) { settled = true; resolve(v); } };
        const submit = () => {
          const v = (input.value || "").trim();
          if (!v) { err.textContent = "Add a reason to reject."; input.focus(); return false; }
          finish(v);
          return true;
        };
        let close = null;
        close = window.UI.modal({
          title: "Reject this?",
          body(b) {
            input = h("input", { class: "field ax-reason", type: "text", maxlength: "200", placeholder: "Why not? One line", "aria-label": "Reason", autocomplete: "off" });
            err = h("p", { class: "ax-err", role: "alert" });
            b.append(h("p", { class: "ax-modal-t" }, h("span", { class: "num" }, shortId(a.ticket_id)), " ", a.title),
              h("label", { class: "ax-modal-l" }, h("span", null, "Logged as your override. The agent learns from it."), input), err);
            input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); if (submit() && typeof close === "function") close(); } });
            setTimeout(() => input.focus(), 30);
          },
          actions: [
            { label: "Cancel", kind: "line", onClick: () => { finish(null); } },
            { label: "Reject", kind: "primary", onClick: () => submit() },
          ],
        });
        // Escape or the backdrop closes the dialog without a button: treat that as cancel
        const watch = setInterval(() => { if (settled) return clearInterval(watch); if (input && !input.isConnected) { clearInterval(watch); finish(null); } }, 250);
      });
    }

    // ------------------------------------------------------------ keys: J/K move, A approve, R/S reject, Enter detail
    const ITEMS = ".ax-row";
    el.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.target.closest("input, textarea, select, [contenteditable]")) return;
      const c = e.target.closest(ITEMS);
      if (!c) return;
      const k = e.key.toLowerCase();
      const btn = (what) => c.querySelector(`[data-do="${what}"]`);
      if (k === "a" && btn("approve")) { e.preventDefault(); btn("approve").click(); }
      else if ((k === "r" || k === "s") && btn("reject")) { e.preventDefault(); btn("reject").click(); }
      else if ((e.key === "Enter" || k === "o") && e.target === c) {
        e.preventDefault();
        const item = data.items.find((x) => x.ticket_id === c.dataset.id);
        if (item) openDrawer(item);
      } else if (["arrowdown", "arrowup", "j", "k"].includes(k)) {
        const all = [...el.querySelectorAll(ITEMS)];
        const i = all.indexOf(c) + (k === "arrowdown" || k === "j" ? 1 : -1);
        if (all[i]) { e.preventDefault(); all[i].focus(); all[i].scrollIntoView({ block: "nearest" }); }
      }
    });
    // J or K from anywhere on this screen lands on the first ticket
    const anywhere = (e) => {
      if (!el.isConnected) { document.removeEventListener("keydown", anywhere); return; }
      if (e.ctrlKey || e.metaKey || e.altKey || (document.activeElement && document.activeElement.closest(ITEMS))) return;
      if (document.querySelector(".scrim, .drawer, .pal-scrim") || /input|textarea|select/i.test(e.target.tagName) || e.target.isContentEditable) return;
      if (e.key === "j" || e.key === "k") { const f = el.querySelector(ITEMS); if (f) { e.preventDefault(); f.focus(); f.scrollIntoView({ block: "nearest" }); } }
    };
    document.addEventListener("keydown", anywhere);

    draw();
    const linked = ctx.params?.[0] && data.items.find((item) => encodeURIComponent(item.ticket_id) === ctx.params[0]);
    if (linked && el.isConnected && location.hash === "#actions/" + ctx.params[0]) {
      el.querySelector(".ax-row" + sel(linked.ticket_id))?.focus({ preventScroll: true });
      openDrawer(linked);
      addEventListener("hashchange", () => closeDrawer(), { once: true });
    }
    if (data.items.some((x) => x.status !== "waiting")) loadDecisions().then(() => { if (el.isConnected && !linked) draw(); });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "actions", label: "Actions", icon: ICON, render,
    about: "The agent's proposed changes, biggest money first: approve, or reject with a reason it learns from. Nothing reaches the ad account without your yes.",
    badge: async (ctx) => {
      const d = await ((ctx && ctx.api) || window.UI.api)("/api/actions");
      return d.items.filter((x) => x.status === "waiting").length;
    },
  });
})();
