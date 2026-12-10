/* Settings > Connections (PRD 25): every service the console can use, one tile each, grouped. A tile shows connected
   or not and one button: "+ Set up" (opens the step-by-step dialog, wizard.js) or "Edit" once connected.
   Data: GET /api/desk/setup/list (core/console/setup_flows.py). Names only; no value ever reaches the page.
   Styles: screens/connections.css (prefix cn-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  const { h } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 7V4M15 7V4M7 7h10v4a5 5 0 0 1-10 0z"/><path d="M12 16v4"/></svg>';
  const GROUPS = ["Ads", "Store", "Search", "Messages", "AI"];
  const WORD = { connected: "Connected", broken: "Check failed", partial: "Half done", off: "" };
  let off = null;

  async function render(el) {
    K.pageInfo("Keys stay on this computer, in the brand's own file. They are never shown again.");
    K.skeleton(el, "dashboard");
    let d;
    try { d = await UI.api("/api/desk/setup/list", { fresh: true }); }
    catch (e) { K.emptyState(el, { art: "plug", title: "Could not load connections", hint: e.message, action: { label: "Try again", onClick: () => render(el) } }); return; }
    if (!el.isConnected) return;
    const flows = d.flows || [];
    const on = flows.filter((f) => f.status === "connected").length;
    const tile = (f) => {
      const act = f.status === "off" || f.status === "partial"
        ? K.setup.button(f.id, { onDone: () => render(el) })
        : K.setup.button(f.id, { label: "Edit", kind: "line", onDone: () => render(el) });
      const tipText = f.check && f.check.detail ? f.check.detail : f.line;
      return h("li", { class: `cn-tile is-${f.status}` },
        h("span", { class: "cn-dot", "aria-hidden": "true" }),
        h("div", { class: "cn-name" }, h("b", null, f.name), h("small", null, f.via || WORD[f.status] || f.line)),
        K.help(tipText), act);
    };
    const groups = GROUPS.map((g) => {
      const list = flows.filter((f) => f.group === g);
      if (!list.length) return null;
      return h("section", { class: "cn-group" }, h("h3", null, g), h("ul", { class: "cn-list" }, ...list.map(tile)));
    });
    el.replaceChildren(
      h("p", { class: "cn-count num" }, `${on} of ${flows.length} connected`),
      h("div", { class: "cn-wrap" }, ...groups.filter(Boolean)));
    if (off) off();
    off = K.setup.on(() => { if (el.isConnected) render(el); });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "connections", label: "Connections", icon: ICON, render,
    keywords: "connections keys tokens set up connect meta shopify google search console ga4 klaviyo whatsapp email slack gemini openai env" });
})();
