/* Rules: what the agent follows right now, with this brand's own numbers, and what it has learned. Linear direction.
   Metric header: rules, fired in 30 days, changes stopped, dry run and sending. Cards the person can move or hide:
   rules by section (checked in code vs guides), the most-fired rules, the rule list as dense rows (status dot, id, the
   rule, this brand's numbers, a hit-count bar, last fired; the full text and where each number comes from in a drawer),
   and what it has learned (prospecting ads to cut / test / scale as a pie, the brand brain's learnings, the changes you
   accepted and your brand rules, the always-on memory).
   Rules checked in code can never be overridden; the others are guides an owner may override on a ticket with a reason.
   Reads GET /api/rules. Nothing here writes. Styles: screens/rules.css (prefix rl-). */
(() => {
  "use strict";
  const { h, fmt } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5h10a1.5 1.5 0 0 1 1.5 1.5v13.5l-6.5-3-6.5 3V6A1.5 1.5 0 0 1 7 4.5z"/><path d="M9 9h6M9 12h4"/></svg>';
  const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  const html = (s) => h("span", { html: s, style: { display: "contents" } });
  const when = (iso) => (iso ? `${fmt.date(iso.slice(0, 10))} ${iso.slice(11, 16)}` : "");
  const go = (href, label) => h("a", { class: "lnk", href }, label, html(ARROW));

  function render(el, ctx) {
    el.classList.add("rl");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/rules").then((d) => draw(el, d), (e) => K.emptyState(el, { art: "search", title: "Could not load the rules: " + e.message }));
  }

  function ruleDrawer(r) {
    const f = r.fired;
    window.UI.drawer({ title: r.id, sub: r.section, tags: [{ label: r.hard ? "Checked in code" : "Guide", kind: "hold" }], body(b) {
      b.append(h("p", { class: "rl-dfull" }, r.full || r.rule),
        r.numbers && r.numbers.length ? h("dl", { class: "rl-dnums" }, r.numbers.map((x) => h("div", null, h("dt", null, x.label), h("dd", { class: "num" }, x.value), h("small", null, "from " + x.from)))) : null,
        K.stats([{ label: "State", value: r.state }, { label: "Fired", value: f && f.times ? `${f.times}×` : "Not yet" }, { label: "Last", value: f && f.last ? when(f.last) : "—", sub: f && f.how }, { label: "Stopped", value: String((f && f.blocks) || 0) }]),
        h("p", { class: "rl-dnote" }, r.hard ? "Checked in code before every change. It cannot be overridden." : "A guide. You can override it on a proposal; your reason is kept."));
    } });
  }

  function draw(el, d) {
    let show = "all", q = "";
    const R = d.rules || [];
    const recent = R.filter((r) => r.fired && r.fired.last).sort((a, b) => (b.fired.last > a.fired.last ? 1 : -1));
    const blocks = R.reduce((a, r) => a + ((r.fired && r.fired.blocks) || 0), 0);
    const byN = Object.fromEntries(R.map((r) => [r.n, r]));
    const dry = byN[26], send = byN[34];
    const maxTimes = Math.max(1, ...R.map((r) => (r.fired && r.fired.times) || 0));
    const probs = d.tuning_problems || [];

    /* ------------------------------------------------------------ the metric header */
    el.replaceChildren(K.takeaway({
      verdict: probs.length ? "attention" : "good",
      status: probs.length ? `${probs.length} setting refused` : `Pack ${d.pack}`,
      notes: probs.length ? ["Brand settings refused, pack default used: " + probs.join("; ")] : [],
      numbers: [
        { id: "rl-n", label: "Rules", num: R.length, fmt: fmt.num, sub: `${d.counts.hard} in code`,
          help: "Rules checked in code run before every change and can never be overridden. The others guide its calls; you can override one on a proposal, with a reason that is kept." },
        { id: "rl-f", label: "Fired, 30 days", num: d.counts.fired_30d, fmt: fmt.num, sub: recent[0] ? `last ${recent[0].id} ${fmt.date(recent[0].fired.last.slice(0, 10))}` : "none yet",
          help: "A rule fires when the decision ledger shows it at work: checking or stopping a change, proposing a pause, or you changing a setting it reads." },
        { id: "rl-b", label: "Changes stopped", num: blocks, fmt: fmt.num, sub: "before reaching you",
          help: "Proposals a rule checked in code blocked. A blocked change never reaches you or Meta." },
        { id: "rl-dry", label: "Dry run", value: dry ? (/on/i.test(dry.state) ? "On" : "Off") : "—", sub: send ? send.state.toLowerCase() : null,
          help: "Dry run keeps every change away from Meta. Sending is whether the agent's messages leave this computer. Both are on the Settings and Agent screens." },
      ],
    }));

    /* ------------------------------------------------------------ rules by section */
    const secBox = h("div", { class: "rl-big" });
    const secs = [...new Set(R.map((r) => r.section || "Other"))];
    const secRows = secs.map((s) => ({ label: s, parts: { hard: R.filter((r) => (r.section || "Other") === s && r.hard).length, soft: R.filter((r) => (r.section || "Other") === s && !r.hard).length } }))
      .sort((a, b) => (b.parts.hard + b.parts.soft) - (a.parts.hard + a.parts.soft));
    K.charts.stacked(secBox, secRows, { keys: [{ key: "hard", name: "Checked in code" }, { key: "soft", name: "Guides" }], colors: ["var(--accent)", "var(--s3)"], height: 220, label: "Rules by section", labelCol: "Section" });
    const secCard = K.card({ id: "sections", title: "Rules by section", span: 8, hero: true, body: secBox, sub: `${secs.length} sections`,
      help: "How many rules guard each part of the work. Checked in code: run before every change, never overridden. Guides: shape its calls; you may override one with a reason." });

    /* ------------------------------------------------------------ most fired */
    const firedBox = h("div");
    const fr = R.filter((r) => r.fired && r.fired.times).sort((a, b) => b.fired.times - a.fired.times).slice(0, 8);
    if (!fr.length) K.emptyState(firedBox, { art: "calm", title: "No rule fired yet" });
    else window.UI.charts.bars(firedBox, fr.map((r) => ({ label: r.id, value: r.fired.times, title: `${r.rule} Last: ${r.fired.how}.`, id: r.id })),
      { fmt: (v) => `${v}×`, label: "Times fired", labelCol: "Rule", valueCol: "Times", onClick: (x) => ruleDrawer(R.find((r) => r.id === x.id)) });
    const firedCard = K.card({ id: "fired", title: "Most fired", span: 4, body: firedBox, help: "Times each rule showed up at work in the decision ledger. Choose a bar for the rule." });

    /* ------------------------------------------------------------ the rule list */
    const listBox = h("div", { class: "rl-list", role: "list" });
    const count = h("span", { class: "k-sub num", "aria-live": "polite" });
    const search = h("input", { type: "search", class: "field rl-q", placeholder: "Find a rule or a number", "aria-label": "Find a rule" });
    let qt = 0;
    search.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { q = search.value.trim().toLowerCase(); paint(); }, 120); });
    const seg = K.seg([{ value: "all", label: "All" }, { value: "hard", label: "In code" }, { value: "soft", label: "Guides" }, { value: "fired", label: "Fired" }],
      show, (v) => { show = v; paint(); }, { small: true, label: "Show" });

    function row(r) {
      const f = r.fired || {};
      const st = !/off/i.test(r.state) && r.on !== false ? (r.hard ? "hard" : "on") : "off";
      const nums = (r.numbers || []).slice(0, 2).map((x) => { const c = h("span", { class: "rl-num" }, h("span", null, x.label), h("b", { class: "num" }, x.value)); K.tip(c, `from ${x.from}`); return c; });
      const dot = h("span", { class: ["rl-dot", st], role: "img", "aria-label": r.state });
      const txt = h("span", { class: "rl-rule" }, r.rule);
      const btn = h("button", { type: "button", class: "rl-r", role: "listitem", onclick: () => ruleDrawer(r) },
        dot, h("span", { class: "rl-id num" }, r.id), txt,
        h("span", { class: "rl-nums" }, nums, (r.numbers || []).length > 2 ? h("span", { class: "rl-more num" }, `+${r.numbers.length - 2}`) : null),
        h("span", { class: "rl-hit" }, h("i", { style: { "--w": `${(100 * (f.times || 0)) / maxTimes}%` } }), h("b", { class: "num" }, f.times ? `${f.times}×` : "")),
        h("span", { class: ["rl-last", "num", f.last_block && f.last_block === f.last && "stop"] }, f.last ? fmt.date(f.last.slice(0, 10)) : "—"));
      K.tip(dot, r.state);
      window.UI.why(txt, { id: r.id, label: r.section, what: r.rule,
        why: (r.hard ? "Checked in code before every change, so it cannot be overridden." : "A guide for the agent's calls. You can override it on a proposal, and your reason is kept.") + (f.how ? ` Last: ${f.how}.` : "") });
      return btn;
    }
    function paint() {
      const rows = R.filter((r) => (show === "all" || (show === "hard" ? r.hard : show === "soft" ? !r.hard : r.fired && r.fired.last)) &&
        (!q || `${r.id} ${r.rule} ${r.full} ${(r.numbers || []).map((x) => x.label + " " + x.value).join(" ")}`.toLowerCase().includes(q)));
      count.textContent = rows.length === R.length ? String(R.length) : `${rows.length} of ${R.length}`;
      listBox.replaceChildren();
      if (!rows.length) { K.emptyState(listBox, { art: "search", title: "No rule matches" }); return; }
      let sec = null;
      for (const r of rows) {
        if (r.section !== sec) { sec = r.section; listBox.append(h("div", { class: "rl-sec" }, sec || "Other", h("span", { class: "num" }, String(rows.filter((x) => x.section === sec).length)))); }
        listBox.append(row(r));
      }
    }
    paint();
    const listCard = K.card({ id: "rules", title: "The rules now", span: 12, cls: "rl-card",
      help: `From the pack's rules.md (${d.pack}). Numbers come from this brand's files: brand_brain.json, tuning.yaml, goal.yaml and the latest job outputs. Accent dot: checked in code; hollow: a guide; grey: off. Choose a row for the full rule.`,
      tools: [search, seg.el],
      body: h("div", null, h("div", { class: "rl-head", "aria-hidden": "true" }, h("span"), h("span"), h("span", null, "Rule"), h("span", null, "This brand"), h("span", null, "Fired"), h("span", null, "Last")), listBox) });
    listCard.querySelector(".card-h h2").after(count);

    /* ------------------------------------------------------------ what it has learned */
    const L = d.learned || {};
    const A = L.account || {};
    const z = A.kill_scale || {};
    const zBox = h("div");
    if (z.kill || z.test || z.scale) K.charts.pie(zBox, [{ name: "Cut", value: z.kill || 0, color: "var(--neg)" }, { name: "Test", value: z.test || 0, color: "var(--s3)" }, { name: "Scale", value: z.scale || 0, color: "var(--accent)" }],
      { size: 110, label: "Prospecting ads to cut, test or scale" });
    else K.emptyState(zBox, { art: "chart", title: "No account lessons yet" });
    const acctCard = K.card({ id: "account", title: "From your account", span: 4, tools: [go("#lessons", "Lessons")],
      sub: A.window ? fmt.range(A.window[0], A.window[1]) : null,
      help: "What the account's own history taught it: which prospecting ads to cut, test or scale, the budget step, and the history lessons. The Lessons screen has the charts.",
      body: h("div", { class: "rl-acct" }, zBox, K.stats([
        A.budget_step ? { label: "Budget step", value: `${A.budget_step}%`, sub: A.budget_firm ? "learned" : "default", help: A.budget_firm ? "Learned from your account." : `The default for now: ${A.budget_changes || 0} past changes, too few clean ones to learn from.` } : null,
        A.lessons ? { label: "History lessons", value: String(A.lessons) } : null])) });

    const bb = L.brand_brain || {};
    const tline = (t) => { const li = h("li", null, h("span", null, t)); K.tip(li, t); return li; };
    const brainCard = K.card({ id: "brain", title: "Brand brain", span: 8, sub: bb.count ? String(bb.count) : null,
      help: `The learnings file in the brand brain${bb.file ? ` (${bb.file})` : ""}, rebuilt from the latest job outputs. The agent reads it before it answers. Hover a line for all of it.`,
      body: bb.count ? h("ul", { class: "rl-ul" }, (bb.top || []).map(tline)) : K.emptyState(null, { art: "box", title: "No learnings file yet" }) });

    const ad = L.adopted || [], br = L.brand_rules || [];
    const yours = [...ad.slice(0, 6).map((x) => { const li = h("li", null, h("time", { class: "num" }, fmt.date(x.at)), h("span", null, x.what || "A change")); if (x.why) K.tip(li, x.why); return li; }),
      ...br.map((x) => { const li = h("li", null, h("time", { class: "num" }, x.id || ""), h("span", null, x.text)); K.tip(li, x.text); return li; })];
    const yoursCard = K.card({ id: "yours", title: "Changes you accepted", span: 6, sub: String(ad.length + br.length), tools: [go("#learn", "Learning")],
      help: "Drafts from your no's that you said yes to, and your own brand rules. They outrank the playbook for this brand.",
      body: yours.length ? h("ul", { class: "rl-ul dated" }, yours) : K.emptyState(null, { art: "calm", title: "Nothing accepted yet" }) });

    const M = L.memory || {};
    const mem = [...(M.instructions || []).slice(0, 5).map((t) => { const li = h("li", null, h("time", { class: "num" }, "Rule"), h("span", null, t)); K.tip(li, t); return li; }),
      ...(M.notes || []).map((n) => { const li = h("li", null, h("time", { class: "num" }, fmt.date(n.at)), h("span", null, n.title)); K.tip(li, n.title); return li; })];
    const memCard = K.card({ id: "memory", title: "Always-on memory", span: 6, tools: [go("#agent", "Agent")],
      help: "Your standing instructions and the notes the always-on agent keeps. Edit them on the Agent screen.",
      body: mem.length ? h("ul", { class: "rl-ul dated" }, mem) : K.emptyState(null, { art: "inbox", title: "No standing instructions yet" }) });

    K.layout(el, "rules", [secCard, firedCard, listCard, acctCard, brainCard, yoursCard, memCard]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "rules", label: "Rules", icon: ICON, render, keywords: "playbook guardrails",
    about: "Every rule the agent follows, with this brand's own numbers, how often each fires, and what it has learned from your account and from you." });
})();
