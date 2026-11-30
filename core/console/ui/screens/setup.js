/* Setup: how far this brand is from a working agent, built with the kit (kit.js).
   1. The takeaway: ready or not, steps done, the next step, one action (copy the next command).
   2. The track: every step as a node on one line (done filled, the next ringed, optional dashed); hover a node for what
      it gives, choose it for the exact command in a drawer. Under 860px the track turns into a vertical stepper.
   3. The next step with its command to copy. 4. The full checklist (the command behind each row).
   5. For an agency, every brand's progress, one click to switch.
   Reads GET /api/setup and /api/brands. Nothing here writes, except switching brand (POST /api/brands/switch), which
   only changes which brand the console shows. Styles: screens/setup.css (prefix su-). */
(() => {
  "use strict";
  const { h, toast } = window.UI;
  const K = window.K;
  const P = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const ICON = P('<path d="M4 6h10M4 12h7M4 18h10"/><path d="m15.5 11 2 2 4-4"/>');
  const COPY = P('<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 4H6a2 2 0 0 0-2 2v10"/>');
  const TICK = P('<path d="m5 12.5 4.5 4.5L19 7.5"/>');
  const STEP_ICON = {
    folder: '<path d="M3.5 7.5h6l2 2h9v9h-17z"/>',
    meta_access: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    meta_history: '<path d="M4 19V5M4 19h16M8 15l3-4 3 2 4-6"/>',
    orders: '<path d="M5 7h14l-1.5 11h-11z"/><path d="M9 7a3 3 0 0 1 6 0"/>',
    costs: '<circle cx="12" cy="12" r="8"/><path d="M9.5 9.5h4a1.5 1.5 0 0 1 0 3h-3a1.5 1.5 0 0 0 0 3h4M12 7.5v1.5M12 15.5V17"/>',
    warehouse: '<ellipse cx="12" cy="6.5" rx="7" ry="2.5"/><path d="M5 6.5v11c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-11M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5"/>',
    economics: '<path d="M4 20h16M7 16v-5M12 16V7M17 16v-8"/>',
    review: '<path d="M6 3.5h9l3.5 3.5v13.5H6z"/><path d="M9 11h6M9 14.5h6M9 18h3.5"/>',
    alwayson: '<rect x="5" y="8" width="14" height="11" rx="3.5"/><path d="M12 4.5V8M9.5 13h.01M14.5 13h.01M9.5 16.2h5"/>',
    schedule: '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
    approvals: '<path d="M4 6h16v10H8l-4 4z"/><path d="m9 11 2 2 4-4"/>',
    losses: '<path d="M4 12h10M10 6l-6 6 6 6"/><path d="M18 5v14"/>',
  };
  const iconOf = (s) => P(STEP_ICON[s.id] || STEP_ICON.folder);

  async function copy(text) {
    try { await navigator.clipboard.writeText(text); toast("Copied"); } catch (e) { toast("Select the text and copy it", "warn"); }
  }
  const copyBtn = (text) => h("button", { class: "icon-btn su-copy", type: "button", "aria-label": "Copy the command", html: COPY, onclick: () => copy(text) });
  const cmdBox = (s, big) => h("div", { class: ["su-cmd", big && "big"] }, h("code", {}, s.cmd), copyBtn(s.cmd));
  const word = (s, next) => (s.status === "done" ? "Done" : next ? "Next" : s.optional ? "Optional" : "To do");
  const kind = (s, next) => (s.status === "done" ? "good" : next ? "attention" : "neutral");

  function stepDrawer(s, next) {
    const done = s.status === "done";
    window.UI.drawer({ title: s.title, sub: word(s, next),
      body(b) {
        b.append(h("section", { class: "dr-sec su-dr" },
          h("div", { class: "su-dr-top" }, K.chip(word(s, next), kind(s, next)), h("span", { class: "muted" }, "Gives you " + s.gives)),
          h("h3", null, done ? "How it was done" : "Run this"), cmdBox(s, !done && next),
          s.note ? h("p", { class: "su-note" }, s.note) : null));
      } });
  }

  /* ------------------------------------------------------------------ the track: one node per step */
  function track(c, nextId) {
    const steps = c.steps || [];
    const need = steps.filter((s) => !s.optional), doneN = need.filter((s) => s.status === "done").length;
    const ol = h("ol", { class: "su-track", style: { "--n": String(steps.length) }, "aria-label": `${doneN} of ${need.length} steps done` },
      steps.map((s, i) => {
        const done = s.status === "done", next = s.id === nextId;
        const node = h("button", { type: "button", class: ["su-node", done && "done", next && "next", s.optional && "opt"],
          "aria-label": `${i + 1}. ${s.title}: ${word(s, next).toLowerCase()}`, onclick: () => stepDrawer(s, next) },
          h("span", { class: "su-dot", html: done ? TICK : iconOf(s) }),
          h("span", { class: "su-nl" }, h("b", null, s.title), h("small", null, word(s, next).toLowerCase())));
        K.tip(node, { title: s.title, body: `Gives you ${s.gives}. Choose it for the command.` });
        return h("li", { class: ["su-ti", done && "done", next && "next", s.optional && "opt"] }, node);
      }));
    const bar = h("div", { class: "su-prog", role: "img", "aria-label": `${Math.round((100 * doneN) / (need.length || 1))}% done` },
      h("i", { style: { width: `${need.length ? (100 * doneN) / need.length : 0}%` } }));
    return K.card({ id: "track", title: "The path", span: 12, hero: true, sub: `${doneN} of ${need.length} done`,
      help: "Each dot is a step. Filled is done, the ringed one is next, dashed is optional. Hover a step for what it gives; choose it for the exact command.",
      body: h("div", null, bar, ol) });
  }

  function stepRow(s, next) {
    const done = s.status === "done";
    return h("li", { class: ["su-step", done && "done", next && "next", s.optional && "opt"] },
      h("span", { class: "su-dot", html: done ? TICK : iconOf(s) }),
      h("div", { class: "su-body" },
        h("div", { class: "su-t" }, K.tip(h("b", {}, s.title), { title: s.title, body: "Gives you " + s.gives }), s.optional ? h("small", {}, "optional") : null, h("span", { class: "grow" }),
          next ? null : h("button", { type: "button", class: "btn text sm su-how", onclick: () => stepDrawer(s, next) }, done ? "How" : "Command"),
          K.chip(word(s, next), kind(s, next))),
        !done && next ? cmdBox(s) : null,
        !done && next && s.note ? h("p", { class: "su-note" }, s.note) : null));
  }

  async function switchTo(id) {
    await window.UI.api("/api/brands/switch", { method: "POST", body: { brand: id } });
    location.hash = "#setup";
    location.reload();
  }

  async function render(el) {
    el.classList.add("su");
    K.skeleton(el, "dashboard");
    let c, br;
    try { [c, br] = await Promise.all([window.UI.api("/api/setup"), window.UI.api("/api/brands").catch(() => null)]); }
    catch (e) { K.emptyState(el, { art: "plug", title: "Could not read the setup", hint: e.message }); return; }
    const steps = c.steps || [];
    const nextId = c.next && c.next.id;
    const left = c.total - c.done;
    const optLeft = steps.filter((s) => s.optional && s.status !== "done");
    const brands = br && (br.brands || []).length > 1 ? br.brands : null;
    el.replaceChildren(K.takeaway({
      say: c.ready ? `${c.name} is set up. The agent syncs each morning and only speaks when a change needs your yes.` : `${left} step${left === 1 ? "" : "s"} to a working agent.`,
      verdict: c.ready ? "good" : "attention", status: c.ready ? "Ready" : `${left} to go`,
      numbers: [
        { id: "su-done", label: "Steps done", value: `${c.done} / ${c.total}`, sub: c.ready ? "every step needed" : `${Math.round((100 * c.done) / (c.total || 1))}%` },
        { id: "su-next", label: "Next", value: c.next ? c.next.title : "—", sub: c.next ? (c.next.optional ? "optional" : "needed") : "nothing left", help: c.next ? `Gives you ${c.next.gives}.` : null },
        { id: "su-opt", label: "Optional left", value: String(optLeft.length), sub: optLeft.length ? `${optLeft.length} extra` : "none",
          help: "Optional steps add more, like losses after the sale. The agent works without them." + (optLeft.length ? " Left: " + optLeft.map((s) => s.title).join(", ") + "." : "") },
        brands ? { id: "su-brands", label: "Brands", value: String(brands.length), sub: `${brands.filter((b) => b.ready).length} ready` } : null,
      ],
      action: { label: c.ready ? "Connect sources" : "Connect sources in app →", onClick: () => { location.hash = "#sources"; } },
      more: { title: "Guided setup with Atlas AI", label: "Ask Atlas AI to help", body: (b) => b.append(
        h("p", null, "Connect whichever sources this brand uses on ", h("a", { href: "#sources" }, "Sources"), " (Meta Ads, Shopify, WooCommerce, Shiprocket, COGS Sheet, or CSV). Every source is optional — the platform uses whatever you connect."),
        h("p", null, "You can also open ", h("a", { href: "#chat" }, "Atlas AI"), " to ask setup questions or run ", h("code", null, "/setup"), " in Claude Code.")) },
    }));
    const cards = [track(c, nextId)];
    if (br) {
      cards.push(K.card({ id: "brands", title: br.agency ? `${br.agency}: brands` : "Your brands", span: 12,
        help: "Each brand runs in its own isolated workspace. Switch anytime or add a new brand right here.",
        tools: [h("button", { type: "button", class: "btn primary sm", onclick: () => window.UI.openAddBrand && window.UI.openAddBrand() }, "+ Add a new brand")],
        body: h("div", { class: "su-grid" }, ...(br.brands || []).map((b) => {
          const [d, t] = String(b.setup || "0/0").split("/").map(Number);
          const card = h("button", { class: ["su-b", b.id === br.current && "cur", b.ready && "rdy"], type: "button", disabled: b.id === br.current },
            h("div", { class: "su-b-top" }, h("b", {}, b.label), h("small", { class: "num" }, b.id === br.current ? "active" : (b.ready ? "ready" : `${b.setup}`))),
            h("span", { class: "su-bar" }, h("i", { style: { width: `${t ? (100 * d) / t : 0}%` } })));
          card.addEventListener("click", () => switchTo(b.id).catch((e) => toast(e.message, "err")));
          return card;
        })) }));
    }
    if (c.next) {
      cards.push(K.card({ id: "next", title: "Next step", span: 12, help: "Connect directly in Sources or run the command below.",
        tools: [h("a", { class: "btn primary sm", href: "#sources" }, "Open Sources →")],
        body: h("div", { class: "su-next" },
          h("div", { class: "su-next-t" }, h("span", { class: "su-dot big", html: iconOf(c.next) }), h("div", null, h("b", null, c.next.title), h("small", null, c.next.gives))),
          cmdBox(c.next, true), c.next.note ? h("p", { class: "su-note" }, c.next.note) : null) }));
    }
    cards.push(K.card({ id: "steps", title: "Checklist", span: 12, sub: `${c.done}/${c.total}`,
      help: "Every step in order. Connect any source directly in Sources, or choose Command for the CLI equivalent.",
      body: h("ol", { class: "su-steps" }, ...steps.map((s) => stepRow(s, s.id === nextId))) }));
    K.layout(el, "setup", cards);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "setup", label: "Setup", icon: ICON, render, keywords: "onboarding install steps",
    about: "How far this brand is from a working agent: every step in order, the next command to run, and each brand's progress for an agency.",
    badge: async (ctx) => { const c = await ((ctx && ctx.api) || window.UI.api)("/api/setup"); return c.total - c.done; },
  });
})();
