/* Rules: what the agent follows right now, with this brand's own numbers, and what it has learned.
   1. One row per rule: its id, the rule in plain words, the numbers it uses for this brand (break-even ROAS, caps, pause
      bars from the brand's tuning and goal files), on or off, and when it last fired (from the decision ledger).
      Rules checked in code can never be overridden; the others are guides an owner may override on a ticket with a reason.
      Choose a row for the full text from the pack's rules.md.
   2. What it has learned: the account lessons (link to Lessons), the brand brain's learnings, the changes you accepted,
      your brand rules, and the always-on memory (link to Agent).
   Reads GET /api/rules. Nothing here writes. */
(() => {
  "use strict";
  const { h, fmt, info } = window.UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5h10a1.5 1.5 0 0 1 1.5 1.5v13.5l-6.5-3-6.5 3V6A1.5 1.5 0 0 1 7 4.5z"/><path d="M9 9h6M9 12h4"/></svg>';
  const when = (iso) => (iso ? `${fmt.date(iso.slice(0, 10))} ${iso.slice(11, 16)}` : "");

  function render(el, ctx) {
    el.classList.add("rl");
    window.UI.skeleton(el, ["tile", "tile", "tile", "row", "row", "row", "row"]);
    return ctx.api("/api/rules").then((d) => draw(el, d), (e) => window.UI.empty(el, { title: "Could not load the rules", hint: e.message, icon: "error" }));
  }

  function draw(el, d) {
    let show = "all", q = "";
    const open = new Set();
    const R = d.rules || [];
    const recent = R.filter((r) => r.fired && r.fired.last).sort((a, b) => (b.fired.last > a.fired.last ? 1 : -1));
    const blocks = R.reduce((a, r) => a + ((r.fired && r.fired.blocks) || 0), 0);
    const byN = Object.fromEntries(R.map((r) => [r.n, r]));
    const state = (n) => (byN[n] ? byN[n].state : "");

    /* ------------------------------------------------------------ the top: four numbers */
    const k = (label, v, sub, tipText, cls) => h("div", { class: ["rl-k", cls] }, h("span", { class: "rl-k-l" }, label, tipText ? info(tipText) : null), h("b", { class: "num" }, v), h("small", null, sub));
    const top = h("section", { class: "card rl-top", "aria-label": "Summary" },
      k("Rules it follows", String(R.length), `${d.counts.hard} checked in code`, "Rules checked in code run before every change and can never be overridden. The others guide its calls; you can override one on a proposal, with a reason that is kept."),
      k("Fired in 30 days", String(d.counts.fired_30d), recent[0] ? `last ${recent[0].id}, ${fmt.date(recent[0].fired.last.slice(0, 10))}` : "none yet", "A rule fires when the decision ledger shows it at work: checking or stopping a change, proposing a pause, or you changing a setting it reads."),
      k("Changes it stopped", String(blocks), blocks ? "before they reached you" : "nothing stopped yet", "Proposals a rule checked in code blocked. A blocked change never reaches you or Meta."),
      k("Safety", state(26) || "—", state(34) || "", "Dry run keeps every change away from Meta. Sending is whether the agent's messages leave this computer. Both are on the Settings and Agent screens."));

    /* ------------------------------------------------------------ the rules */
    const listBox = h("div", { class: "rl-list" });
    const count = h("span", { class: "rl-count num", "aria-live": "polite" });
    const search = h("input", { type: "search", class: "field rl-q", placeholder: "Find a rule or a number", "aria-label": "Find a rule" });
    let qt = 0;
    search.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { q = search.value.trim().toLowerCase(); paint(); }, 120); });
    const segBox = h("div");
    window.UI.charts.segmented(segBox, [{ value: "all", label: "All" }, { value: "hard", label: "Checked in code" }, { value: "soft", label: "Guides" }, { value: "fired", label: "Fired" }],
      show, (v) => { show = v; paint(); }, { small: true, label: "Show" });

    function row(r) {
      const isOpen = open.has(r.id);
      const f = r.fired;
      const fired = f && f.last ? h("span", { class: ["rl-fired", f.last_block && f.last_block === f.last && "stop"] },
        h("b", { class: "num" }, when(f.last)), h("span", null, f.how), f.times > 1 ? h("span", { class: "num muted" }, ` · ${f.times} times`) : null)
        : h("span", { class: "rl-fired none" }, "not yet");
      const tr = h("div", { class: ["rl-r", isOpen && "open"], role: "listitem" },
        h("button", { type: "button", class: "rl-r-b", "aria-expanded": String(isOpen), onclick: () => { isOpen ? open.delete(r.id) : open.add(r.id); paint(); } },
          h("span", { class: "rl-id num" }, r.id),
          h("span", { class: "rl-txt" }, h("span", { class: "rl-rule" }, r.rule),
            r.numbers && r.numbers.length ? h("span", { class: "rl-nums" }, r.numbers.map((x) => h("span", { class: "rl-num", title: `from ${x.from}` }, h("span", null, x.label), h("b", { class: "num" }, x.value)))) : null),
          h("span", { class: "rl-st" }, h("span", { class: ["rl-on", r.hard ? "hard" : null] }, h("i", { "aria-hidden": "true" }), r.state)),
          h("span", { class: "rl-last" }, fired)));
      window.UI.why(tr.firstChild, { id: r.id, label: r.section,
        what: r.numbers && r.numbers.length ? `${r.rule} For this brand: ${r.numbers.map((x) => `${x.label} ${x.value}`).join(", ")}.` : r.rule,
        why: (r.hard ? "Checked in code before every change, so it cannot be overridden." : "A guide for the agent's calls. You can override it on a proposal, and your reason is kept.") + " Choose the row for the full rule." });
      if (isOpen) tr.append(h("div", { class: "rl-full" }, h("p", null, r.full),
        h("p", { class: "muted" }, `${r.section} · ${r.hard ? "checked in code before every change; it cannot be overridden" : "a guide: you can override it on a proposal, and your reason is kept"}` +
          (f && f.last_block ? ` · last stopped a change ${when(f.last_block)}` : ""))));
      return tr;
    }
    function paint() {
      const rows = R.filter((r) => (show === "all" || (show === "hard" ? r.hard : show === "soft" ? !r.hard : r.fired && r.fired.last)) &&
        (!q || `${r.id} ${r.rule} ${r.full} ${(r.numbers || []).map((x) => x.label + " " + x.value).join(" ")}`.toLowerCase().includes(q)));
      count.textContent = rows.length === R.length ? `${R.length} rules` : `${rows.length} of ${R.length}`;
      listBox.replaceChildren();
      if (!rows.length) { listBox.append(h("p", { class: "rl-none" }, "No rule matches.")); return; }
      let sec = null;
      for (const r of rows) {
        if (r.section !== sec) { sec = r.section; listBox.append(h("h3", { class: "rl-sec" }, sec || "Other")); }
        listBox.append(row(r));
      }
    }
    const rulesCard = h("section", { class: "card rl-card", "aria-label": "The rules" },
      h("div", { class: "card-h" }, h("h2", null, "The rules now"), count, info(`From the pack's rules.md (${d.pack}). Numbers come from this brand's files: brand_brain.json, tuning.yaml, goal.yaml and the latest job outputs.`),
        h("span", { class: "grow" }), search, segBox),
      d.tuning_problems && d.tuning_problems.length ? h("p", { class: "rl-warn" }, "Some brand settings were refused and the pack default is used: " + d.tuning_problems.join("; ")) : null,
      h("div", { class: "rl-head", "aria-hidden": "true" }, h("span", null, "Rule"), h("span", null, "State"), h("span", null, "Last fired")),
      listBox);

    /* ------------------------------------------------------------ what it has learned */
    const L = d.learned || {};
    const A = L.account || {};
    const z = A.kill_scale || {};
    const block = (title, tipText, link, ...kids) => h("div", { class: "rl-lb" }, h("div", { class: "rl-lb-h" }, h("h3", null, title), tipText ? info(tipText) : null, h("span", { class: "grow" }), link || null), ...kids);
    const go = (href, label) => h("a", { class: "lnk", href }, label, " →");
    const zoneBar = (z.kill || z.test || z.scale) ? h("div", { class: "rl-zones", role: "img", "aria-label": `${z.kill || 0} to cut, ${z.test || 0} to test, ${z.scale || 0} to scale` },
      [["kill", "cut", "var(--neg)"], ["test", "test", "var(--s4)"], ["scale", "scale", "var(--pos)"]].map(([k2, w, c]) => z[k2] ? h("i", { style: { flexGrow: String(z[k2]), background: c }, title: `${z[k2]} ${w}` }) : null)) : null;
    const account = block("From your account", "What the account's own history taught it: which prospecting ads to cut, test or scale, how budget steps went, and the history lessons. The Lessons screen has the charts.", go("#lessons", "Lessons"),
      zoneBar,
      h("ul", { class: "rl-ul" },
        z.kill || z.test || z.scale ? h("li", null, h("b", { class: "num" }, `${z.kill || 0} cut · ${z.test || 0} test · ${z.scale || 0} scale`), ` prospecting ads${A.window ? `, ${fmt.range(A.window[0], A.window[1])}` : ""}`) : null,
        A.budget_step ? h("li", null, h("b", { class: "num" }, `${A.budget_step}% budget step`), A.budget_firm ? ", learned from your account" : `, the default for now${A.budget_changes ? ` (${A.budget_changes} past changes, too few clean ones to learn from)` : ""}`) : null,
        A.lessons ? h("li", null, h("b", { class: "num" }, `${A.lessons} history lessons`), " (scaling, slow kills and more)") : null));
    const bb = L.brand_brain || {};
    const brain = block("In the brand brain", "The learnings file in the brand brain, rebuilt from the latest job outputs. The agent reads it before it answers.", null,
      bb.count ? h("ul", { class: "rl-ul txt" }, bb.top.map((t) => h("li", null, t))) : h("p", { class: "rl-calm" }, "No learnings file yet."),
      bb.count > (bb.top || []).length ? h("p", { class: "muted rl-small" }, `${bb.count - bb.top.length} more in ${bb.file}`) : null);
    const ad = L.adopted || [], br = L.brand_rules || [];
    const yours = block("Changes you accepted", "Drafts from your no's that you said yes to, and your own brand rules. They outrank the playbook for this brand.", go("#learn", "Learning"),
      ad.length ? h("ul", { class: "rl-ul txt" }, ad.slice(0, 5).map((x) => h("li", null, h("b", { class: "num" }, fmt.date(x.at)), " ", x.what || "A change", x.why ? h("span", { class: "muted" }, ` · ${x.why.length > 160 ? x.why.slice(0, 158) + "…" : x.why}`) : null))) : null,
      br.length ? h("ul", { class: "rl-ul txt" }, br.map((x) => h("li", null, x.id ? h("span", { class: "num muted" }, x.id + " ") : null, x.text))) : null,
      !ad.length && !br.length ? h("p", { class: "rl-calm" }, "Nothing yet. Turn down a proposal with a reason and it becomes a draft you can accept.") : null);
    const M = L.memory || {};
    const mem = block("Always-on memory", "Your standing instructions and the notes the always-on agent keeps. Edit them on the Agent screen.", go("#agent", "Agent"),
      M.instructions && M.instructions.length ? h("ul", { class: "rl-ul txt" }, M.instructions.slice(0, 5).map((t) => h("li", null, t))) : h("p", { class: "rl-calm" }, "No standing instructions yet."),
      M.notes && M.notes.length ? h("ul", { class: "rl-ul txt notes" }, M.notes.map((n) => h("li", null, h("b", { class: "num" }, fmt.date(n.at)), " ", n.title))) : null);
    const learned = h("section", { class: "card rl-learn", "aria-label": "What it has learned" },
      h("div", { class: "card-h" }, h("h2", null, "What it has learned"), info("It learns only through you and your account: lessons from the account's history, drafts you accept, rules you write, and notes it keeps.")),
      h("div", { class: "rl-lgrid" }, account, brain, yours, mem));

    paint();
    el.replaceChildren(top, rulesCard, learned);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "rules", label: "Rules", icon: ICON, render });
})();
