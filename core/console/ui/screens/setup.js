/* Setup: how far this brand is from a working agent. A progress ring (steps done of steps needed), then the path:
   one row per step, done steps ticked, the next step open with the exact command to copy. For an agency, every brand's
   progress sits underneath, one click to switch. Reads GET /api/setup and /api/brands. Nothing here writes, except
   switching brand (POST /api/brands/switch), which only changes which brand the console shows. */
(() => {
  "use strict";
  const { h, toast } = window.UI;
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
  };

  function ring(done, total) {
    const r = 46, c = 2 * Math.PI * r, f = total ? done / total : 0;
    return h("div", { class: "su-ring", role: "img", "aria-label": `${done} of ${total} steps done` },
      h("span", { html: `<svg viewBox="0 0 108 108" aria-hidden="true"><circle cx="54" cy="54" r="${r}" class="t"/>` +
        `<circle cx="54" cy="54" r="${r}" class="f" stroke-dasharray="${(c * f).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 54 54)"/></svg>`, style: { display: "contents" } }),
      h("div", { class: "su-ring-n" }, h("b", { class: "num" }, String(done)), h("small", { class: "num" }, `of ${total}`)));
  }

  function copyBtn(text) {
    const b = h("button", { class: "icon-btn su-copy", type: "button", "aria-label": "Copy the command", html: COPY });
    b.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(text); toast("Copied"); } catch (e) { toast("Select the text and copy it", "warn"); }
    });
    return b;
  }

  function stepRow(s, isNext) {
    const done = s.status === "done";
    return h("li", { class: ["su-step", done ? "done" : "", isNext ? "next" : "", s.optional ? "opt" : ""].filter(Boolean).join(" ") },
      h("span", { class: "su-dot", html: done ? TICK : P(STEP_ICON[s.id] || STEP_ICON.folder) }),
      h("div", { class: "su-body" },
        h("div", { class: "su-t" }, h("b", {}, s.title), s.optional ? h("small", {}, "optional") : null),
        h("p", { class: "su-g" }, s.gives),
        !done && isNext ? h("div", { class: "su-cmd" }, h("code", {}, s.cmd), copyBtn(s.cmd)) : null,
        !done && isNext && s.note ? h("p", { class: "su-note" }, s.note) : null,
        !done && !isNext ? h("code", { class: "su-cmd-s" }, s.cmd) : null));
  }

  async function switchTo(id) {
    await window.UI.api("/api/brands/switch", { method: "POST", body: { brand: id } });
    location.hash = "#setup";
    location.reload();
  }

  async function render(el) {
    const [c, br] = await Promise.all([window.UI.api("/api/setup"), window.UI.api("/api/brands").catch(() => null)]);
    const nextId = c.next && c.next.id;
    const left = c.total - c.done;
    const take = c.ready
      ? "Everything is connected. The agent syncs each morning and only speaks when a change needs your yes."
      : `${left} step${left === 1 ? "" : "s"} to a working agent. Next: ${c.next.title}.`;
    const hero = h("section", { class: "card su-hero" },
      ring(c.done, c.total),
      h("div", { class: "su-hero-t" },
        h("h2", {}, c.ready ? `${c.name} is set up` : `Setting up ${c.name}`),
        h("p", { class: "su-take" }, take),
        c.next ? h("div", { class: "su-cmd big" }, h("code", {}, c.next.cmd), copyBtn(c.next.cmd)) : null,
        h("p", { class: "su-hint" }, "Prefer to be walked through it? Open Claude Code in this folder and type ", h("code", {}, "/setup"), ".")));
    const path = h("section", { class: "card su-path" },
      h("header", { class: "card-h" }, h("h2", {}, "The path"), h("span", { class: "grow" }), h("span", { class: "su-count num" }, `${c.done}/${c.total}`)),
      h("ol", { class: "su-steps" }, ...c.steps.map((s) => stepRow(s, s.id === nextId))));
    const parts = [hero, path];
    if (br && (br.mode === "agency" || br.brands.length > 1)) {
      parts.push(h("section", { class: "card su-brands" },
        h("header", { class: "card-h" }, h("h2", {}, br.agency ? `${br.agency}: brands` : "Brands"), h("span", { class: "grow" }),
          h("code", { class: "su-cmd-s" }, "python -m core.pack add-brand")),
        h("div", { class: "su-grid" }, ...br.brands.map((b) => {
          const [d, t] = b.setup.split("/").map(Number);
          const card = h("button", { class: ["su-b", b.id === br.current ? "cur" : ""].join(" "), type: "button", disabled: b.id === br.current },
            h("b", {}, b.label), h("span", { class: "su-bar" }, h("i", { style: { width: `${t ? (100 * d) / t : 0}%` } })),
            h("small", { class: "num" }, b.ready ? "ready" : `${b.setup} steps`));
          card.addEventListener("click", () => switchTo(b.id).catch((e) => toast(e.message, "err")));
          return card;
        }))));
    }
    el.replaceChildren(h("div", { class: "su" }, ...parts));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "setup", label: "Setup", icon: ICON, render,
    badge: async (ctx) => { const c = await ((ctx && ctx.api) || window.UI.api)("/api/setup"); return c.total - c.done; },
  });
})();
