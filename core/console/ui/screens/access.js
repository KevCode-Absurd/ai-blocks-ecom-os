// Checklist (every install, PRD-11): what this app can reach for the brand, read from real state. Access (Meta, orders,
// costs, Google Ads, GA4, Klaviyo, courier), data (warehouse freshness, brand brain, setup answers) and running (Claude,
// always-on, console password, founder view). Keys are checked by name only; no value is ever read out. An agency picks
// any of its brands; a founder install opens here first while setup is not done.
// GET /api/desk/crm/checklist?brand=<id>; GET /api/brands (agency brand list). Exposes window.ACCESS_CHECK.list(c) for the
// Onboarding screen. Styles: screens/crm.css (crm-ac-).
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4.5" y="3.5" width="15" height="17" rx="2"/><path d="m8 9 1.5 1.5L12 8M8 15l1.5 1.5L12 14M14 9.5h3M14 15.5h3"/></svg>';
  const GROUPS = ["Access", "Data", "Running"];

  function list(c) {
    const h = UI.h, K = window.K;
    return h("div", { class: "crm-ac" }, GROUPS.map((g) => {
      const rows = c.items.filter((i) => i.group === g);
      if (!rows.length) return null;
      return h("section", { class: "crm-ac-g" }, h("h3", { class: "crm-h3" }, g), h("ol", { class: "crm-ac-list" }, rows.map((i) => h("li", { class: ["crm-ac-i", "s-" + i.status] },
        h("span", { class: "crm-ac-dot", "aria-hidden": "true" }),
        h("div", { class: "crm-ac-b" },
          h("b", null, i.title, i.optional ? h("small", { class: "muted" }, " optional") : null),
          h("small", { class: "muted crm-block" }, i.detail || ""),
          i.status !== "ok" && i.fix ? h("code", { class: "crm-ac-fix" }, i.fix) : null),
        K.chip(i.status === "ok" ? "Done" : i.status === "stale" ? "Old" : "Missing", i.status === "ok" ? "good" : i.status === "stale" ? "attention" : "line"),
        i.screen ? h("a", { class: "btn text sm", href: "#" + i.screen }, "Open") : null))));
    }));
  }

  async function render(el, ctx) {
    const h = UI.h, K = window.K;
    el.classList.add("crm");
    K.skeleton(el, "dashboard");
    const agency = !!(ctx.brand && ctx.brand.install === "agency");
    let brands = null;
    let pick = UI.store.get("crm-ac-brand") || "";
    if (agency) {
      try { brands = (await ctx.api("/api/brands", { fresh: true })).brands; } catch (e) { brands = null; }
      if (!brands || !brands.some((b) => b.id === pick)) pick = "";
    }
    let c;
    try { c = await ctx.api("/api/desk/crm/checklist" + (pick ? "?brand=" + encodeURIComponent(pick) : ""), { fresh: true }); }
    catch (e) { K.emptyState(el, { art: "inbox", title: "Could not read the checklist", hint: e.message }); return; }

    const tools = [h("button", { class: "btn line sm", type: "button", onclick: () => render(el, ctx) }, "Check again")];
    if (brands && brands.length > 1) {
      const s = h("select", { class: "field", "aria-label": "Brand" }, h("option", { value: "" }, "This brand"),
        brands.filter((b) => b.id !== (ctx.brand && ctx.brand.id)).map((b) => h("option", { value: b.id, selected: b.id === pick || null }, b.label)));
      s.addEventListener("change", () => { UI.store.set("crm-ac-brand", s.value); render(el, ctx); });
      tools.unshift(s);
    }
    const missing = c.items.filter((i) => !i.optional && i.status !== "ok");
    el.replaceChildren(K.takeaway({
      status: c.ready ? "Ready" : `${missing.length} to do`,
      verdict: c.ready ? "good" : "attention",
      numbers: [
        { id: "ac-done", label: "Needed items done", value: `${c.done}/${c.total}`, sub: c.name },
        { id: "ac-next", label: "Next", value: c.next ? c.next.title : "Nothing", sub: c.next ? (c.next.detail || "") : "every needed item is in" },
        { id: "ac-mode", label: "Install", value: c.mode === "agency" ? "Agency" : "Founder", sub: c.mode === "agency" ? "one console, many brands" : "one brand" },
      ],
      tools,
    }));
    const cards = [K.card({ id: "check", title: "What this app can reach", span: 12,
      help: "Read from this brand's files each time: connections.yaml, which keys are in .env (names only), the warehouse's newest day, the brand brain, setup answers and the agent's schedule.",
      body: list(c) })];
    if (c.setup_next) cards.push(K.card({ id: "setup", title: "Next setup step", span: 12, body: h("div", { class: "crm-form" },
      h("b", null, c.setup_next.title || ""), c.setup_next.cmd ? h("code", { class: "crm-ac-fix" }, c.setup_next.cmd) : null,
      h("a", { class: "btn text sm", href: "#setup" }, "Open Setup")) }));
    K.layout(el, "access", cards, { edit: false });
  }

  window.ACCESS_CHECK = { list };
  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "access", label: "Checklist", icon: ICON, render, keywords: "access checklist connections keys setup status permissions",
    about: "What this app can reach for the brand: each connection, key (by name only), data freshness and the agent's schedule." });
})();
