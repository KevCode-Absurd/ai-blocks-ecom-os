/* Actions: the agent's order blotter. One question: which proposals deserve a yes first, and how much money rides on each?
   Hero: money at stake on the waiting tickets, ranked. Then the blotter: waiting tickets full size (approve, or reject with a
   one-line reason logged as the owner's override), decided ones as ledger rows. Status tabs filter it. A drawer holds the
   full detail. Keys: J/K or arrows move, A approve, R or S reject, Enter opens the detail.
   Reads GET /api/actions and the decision times from /api/impact. Writes only POST /api/actions/decide. */
(() => {
  "use strict";
  const { h, fmt, info, hover, tip } = window.UI;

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
    const el = h("div", { class: ["ax-money", e.kind === "cost" ? "neg" : "pos", big && "big"] },
      h("b", { class: "num" }, (e.est ? "≈ " : "") + fmt.inr(signed(e), { sign: true })),
      h("small", null, "/mo · " + KIND_WORD[e.kind]));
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
      h("span", { class: "ax-ba-t" }, h("i", { style: { width: Math.max(v ? 1.5 : 0, (v / max) * 100) + "%" } })),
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
    return h("span", { class: "ax-conf", title: `Agent confidence: ${c}` },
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
    window.UI.skeleton(el, ["big", "row", "big", "big"]);
    let data;
    try { data = await api("/api/actions"); } catch (e) { window.UI.empty(el, { title: "Could not load actions", hint: e.message, icon: "error" }); return; }
    let justDecided = null;
    let tab = store.get(TAB_KEY);
    if (!TABS.some((t) => t.id === tab)) tab = "waiting";
    if (tab === "waiting" && !data.items.some((x) => x.status === "waiting") && data.items.length) tab = "all";

    const weight = (x) => { const v = signed(effect(x)); return v === null ? -Infinity : v; };
    const sorted = () => [...data.items].sort((a, b) => weight(b) - weight(a) || (b.spend ?? 0) - (a.spend ?? 0));

    /* ------------------------------------------------ hero: money at stake, ranked */
    function hero(waiting) {
      const priced = waiting.filter((x) => effect(x));
      const total = priced.reduce((s, x) => s + signed(effect(x)), 0);
      const anyEst = priced.some((x) => effect(x).est);
      const top = priced[0];
      let take;
      if (!waiting.length) take = "Nothing needs a yes. The agent checks again at its next daily run.";
      else if (top) {
        const e = effect(top), sn = shortName(top);
        take = `Start with ${shortId(top.ticket_id)}: ${(TYPE_WORD[top.action] || top.action).toLowerCase()} “${sn.name}” ${e.kind === "cost" ? "costs" : e.kind === "save" ? "saves" : "adds"} ` +
          `${e.est ? "≈ " : ""}${fmt.inr(e.value)}/mo` + (ok(top.roas_window) && ok(top.breakeven_roas) ? `. It runs at ${fmt.roas(top.roas_window, { exact: true })} against ${fmt.roas(top.breakeven_roas, { exact: true })} break-even.` : ".");
      } else take = `${waiting.length} waiting, none priced: tests and creative work are judged when they read out.`;

      const maxV = Math.max(1, ...priced.map((x) => effect(x).value));
      const rows = waiting.map((a, i) => {
        const e = effect(a), sn = shortName(a);
        const row = h("button", { type: "button", class: ["ax-rk", !e && "none"], style: { "--i": i }, onclick: () => jump(a.ticket_id),
          "aria-label": `${shortId(a.ticket_id)} ${side(a)} ${sn.name}: ${e ? fmt.inr(signed(e), { sign: true }) + " a month" : "not priced"}. Go to the ticket.` },
          h("span", { class: "ax-rk-id num" }, shortId(a.ticket_id)),
          h("span", { class: "ax-side" }, side(a)),
          h("span", { class: "ax-rk-n" }, h("span", null, sn.name), sn.stage ? h("small", null, sn.stage) : null),
          h("span", { class: "ax-rk-t" }, e ? h("i", { class: e.kind === "cost" ? "neg" : "pos", style: { width: Math.max(2, (e.value / maxV) * 100) + "%" } }) : h("i", { class: "na" })),
          h("b", { class: ["ax-rk-v", "num", e && (e.kind === "cost" ? "neg-t" : "pos-t")] }, e ? (e.est ? "≈ " : "") + fmt.inr(signed(e), { sign: true }) : "not priced"));
        hover(row, () => tip.rows(`${shortId(a.ticket_id)} · ${TYPE_WORD[a.action] || a.action}`, [
          e ? { value: (e.est ? "≈ " : "") + fmt.inr(signed(e), { sign: true }), color: e.kind === "cost" ? "var(--neg)" : "var(--pos)", name: "a month · " + KIND_WORD[e.kind] }
            : { value: "not priced", color: "var(--line-2)", name: "judged when it reads out" },
          ...(ok(a.roas_window) && ok(a.breakeven_roas) ? [{ value: fmt.roas(a.roas_window, { exact: true }), color: a.roas_window < a.breakeven_roas ? "var(--neg)" : "var(--pos)", name: `ROAS · break-even ${fmt.roas(a.breakeven_roas, { exact: true })}` }] : []),
          ...(ok(a.spend) ? [{ value: fmt.inr(a.spend), color: "var(--line-2)", name: "spent in the window" }] : [])]));
        return row;
      });

      return h("section", { class: "card ax-hero", "aria-label": "Money at stake" },
        h("div", { class: "ax-hero-l" },
          h("span", { class: "ax-k" }, "At stake · waiting on you", info("What the waiting proposals are worth a month if you approve them, net of any that cost money. " + EST_NOTE)),
          h("b", { class: ["ax-big", priced.length && total > 0 ? "pos-t" : priced.length && total < 0 ? "neg-t" : null] },
            priced.length ? (anyEst ? "≈ " : "") + fmt.inr(total, { sign: true }) : String(waiting.length),
            h("small", null, priced.length ? "/mo" : waiting.length === 1 ? " proposal" : " proposals")),
          h("p", { class: "ax-take" }, take),
          h("div", { class: "ax-flags" },
            data.dry_run ? h("span", { class: "ax-flag" }, h("i", { class: "ax-dry" }), "Dry run · nothing goes to Meta") : h("span", { class: "ax-flag live" }, h("i", { class: "ax-dry" }), "Live"),
            data.day ? h("span", { class: "ax-flag num" }, "Run " + fmt.date(data.day)) : null,
            waiting.length ? h("span", { class: "ax-flag num" }, `${waiting.length} waiting · ${priced.length} priced`) : null)),
        h("div", { class: "ax-rank" },
          h("div", { class: "ax-rank-h" }, h("span", null, "Ranked by money a month"), h("span", { class: "num" }, "₹/mo")),
          waiting.length ? h("div", { class: "ax-rank-l" }, rows) : h("p", { class: "ax-calm" }, html(CHECK), "Inbox zero.")));
    }

    /* ------------------------------------------------ the blotter */
    function ticket(a) {
      const busy = () => el2.classList.contains("busy");
      const facts = ok(a.spend) ? h("span", { class: "ax-fact num" }, fmt.inr(a.spend) + " spent · " + fmt.num(a.purchases ?? 0) + ((a.purchases ?? 0) === 1 ? " order" : " orders")) : null;
      const viz = [budgetBA(a), roasScale(a.roas_window, a.breakeven_roas), picture(a)].filter(Boolean);
      const el2 = h("article", { class: ["ax-tk", a.ticket_id === justDecided && "just"], tabindex: "0", "data-id": a.ticket_id, role: "listitem",
        "aria-label": `${shortId(a.ticket_id)} ${side(a)}: ${a.title}` },
        h("div", { class: "ax-tk-l" },
          h("span", { class: "ax-type" }, iconEl(a.action)),
          h("span", { class: "ax-id num", title: a.ticket_id }, shortId(a.ticket_id)),
          h("span", { class: "ax-side" }, side(a)),
          h("span", { class: "ax-chip" }, "Pending")),
        h("div", { class: "ax-tk-m" },
          h("h3", { title: a.title }, a.title),
          a.why ? h("p", { class: "ax-why", title: a.why }, a.why) : null,
          viz.length ? h("div", { class: "ax-viz" }, viz) : null,
          h("div", { class: "ax-meta" }, confidence(a.confidence), overdue(a), checks(a.checks), simChip(a.sim_note), facts)),
        h("div", { class: "ax-tk-r" },
          money(a, { big: true }),
          h("div", { class: "ax-btns" },
            h("button", { class: "btn primary sm", type: "button", "data-do": "approve", onclick: () => { if (!busy()) decide(a, "approved", el2); } }, "Approve"),
            h("button", { class: "btn line sm", type: "button", "data-do": "reject", onclick: () => { if (!busy()) decide(a, "rejected", el2); } }, "Reject"),
            h("button", { class: "btn text sm", type: "button", "data-do": "open", onclick: () => openDrawer(a) }, "Details"))));
      if (S.shown.has(a.ticket_id)) el2.classList.add("seen");  // only the first appearance animates
      else S.shown.add(a.ticket_id);
      return el2;
    }

    function ledger(list) {
      const tb = h("tbody");
      for (const a of list) {
        const d = S.decisions[a.ticket_id];
        const at = S.decidedAt[a.ticket_id] || (d && d.at ? fmt.date(d.at) : "");
        const e = effect(a);
        const st = a.status;
        tb.append(h("tr", { class: ["ax-row", a.ticket_id === justDecided && "just"], tabindex: "0", "data-id": a.ticket_id, onclick: () => openDrawer(a) },
          h("td", { class: "num ax-l-id", title: a.ticket_id }, shortId(a.ticket_id)),
          h("td", null, h("span", { class: "ax-side" }, side(a))),
          h("td", { class: "ax-l-nm" }, h("b", { title: a.title }, a.title)),
          h("td", { class: ["n", e && (e.kind === "cost" ? "neg-t" : "pos-t")] }, e ? (e.est ? "≈ " : "") + fmt.inr(signed(e), { sign: true }) : "—"),
          h("td", null, h("span", { class: ["ax-st", st] }, st === "approved" ? html(CHECK) : null, chipWord(st)),
            st === "approved" && data.dry_run ? h("span", { class: "ax-tag" }, "not live") : null),
          h("td", { class: "n muted" }, at)));
      }
      return h("section", { class: "card ax-led", "aria-label": "Decided" },
        h("div", { class: "card-h" }, h("h2", null, "Decided", h("span", { class: "n num" }, String(list.length))),
          info("Every proposal you approved or rejected, and what the agent did on its own or kept as a draft. Click a row for the detail.")),
        h("div", { class: "tw" }, h("table", { class: "led" },
          h("thead", null, h("tr", null, h("th", null, "Proposal"), h("th", null, "Side"), h("th", null, "Action"), h("th", { class: "n" }, "₹/mo"), h("th", null, "Status"), h("th", { class: "n" }, "When"))),
          tb)));
    }

    function bar(items) {
      const counts = Object.fromEntries(TABS.map((t) => [t.id, items.filter((x) => t.test(x.status)).length]));
      const segBox = h("div", { class: "ax-tabs" });
      window.UI.charts.segmented(segBox, TABS.map((t) => ({ value: t.id, label: `${t.label} ${counts[t.id]}` })), tab,
        (v) => { tab = v; store.set(TAB_KEY, v); draw(); }, { label: "Show" });
      return h("div", { class: "ax-bar" }, segBox, h("span", { class: "grow" }),
        h("p", { class: "ax-keys", "aria-hidden": "true" }, h("kbd", null, "J"), h("kbd", null, "K"), " move ", h("kbd", null, "A"), " approve ",
          h("kbd", null, "R"), " reject ", h("kbd", null, "↵"), " detail"));
    }

    function draw() {
      const items = sorted();
      const waiting = items.filter((x) => x.status === "waiting");
      const T = TABS.find((t) => t.id === tab) || TABS[0];
      const shown = items.filter((x) => T.test(x.status));
      const open = shown.filter((x) => x.status === "waiting");
      const closed = shown.filter((x) => x.status !== "waiting");
      const parts = [hero(waiting), bar(items)];
      if (open.length) parts.push(h("div", { class: "ax-list", role: "list", "aria-label": "Waiting proposals" }, open.map(ticket)));
      if (closed.length) parts.push(ledger(closed));
      if (!shown.length) parts.push(h("p", { class: "ax-calm card" }, html(CHECK), tab === "waiting" ? "Nothing needs a yes right now." : `Nothing ${T.label.toLowerCase()} yet.`));
      el.replaceChildren(...parts);
    }

    function jump(id) {
      let t = el.querySelector(".ax-tk" + sel(id));
      if (!t) { tab = "waiting"; store.set(TAB_KEY, tab); draw(); t = el.querySelector(".ax-tk" + sel(id)); }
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
      if (cardEl && cardEl.isConnected && cardEl.classList.contains("ax-tk")) {
        cardEl.style.height = cardEl.offsetHeight + "px";
        cardEl.getBoundingClientRect();
        cardEl.classList.add("ax-out");
        cardEl.style.height = "0px";
        await new Promise((r) => setTimeout(r, reduced() ? 0 : 240));
      }
      a.status = decision;
      justDecided = a.ticket_id;
      draw();
      if (ctx.refreshBadges) ctx.refreshBadges();
      if (window.UI.refreshTape) window.UI.refreshTape();
      const nextId = next && next.dataset && next.dataset.id;
      const focusTo = (nextId && el.querySelector(sel(nextId))) || el.querySelector(".ax-tk");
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
    const ITEMS = ".ax-tk, .ax-row";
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
    if (data.items.some((x) => x.status !== "waiting")) loadDecisions().then(() => { if (el.isConnected) draw(); });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "actions", label: "Actions", icon: ICON, render,
    badge: async (ctx) => {
      const d = await ((ctx && ctx.api) || window.UI.api)("/api/actions");
      return d.items.filter((x) => x.status === "waiting").length;
    },
  });
})();
