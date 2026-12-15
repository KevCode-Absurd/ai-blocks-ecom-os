/* Simulator screen shell: mounts the 5 Predictive Creative Vector Simulator v2 views
   (Vector Map, Live Campaigns, Upload & Test, Proposed Campaigns, Growth Lab). Nothing here talks to Meta. */
(() => {
  "use strict";
  const ID = "simulator";
  const PRIMARY_TABS = [
    { value: "vector", label: "Vector Map" },
    { value: "live", label: "Live Campaigns" },
    { value: "upload", label: "Upload & Test" },
    { value: "proposed", label: "Proposed Campaigns" },
    { value: "lab", label: "Growth Lab" },
  ];
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  };
  let activeTab = store.get("aib-sim-ptab") || "vector";

  async function render(el, ctx) {
    const api = (p, o) => ((ctx && ctx.api) || window.UI.api)(p, o);
    if (!PRIMARY_TABS.some((t) => t.value === activeTab)) activeTab = "vector";

    el.innerHTML = `<div class="sim2-shell">
      <div class="simulator-head"><div id="sim-ptabs"></div></div>
      <div id="sim-global-dates"></div>
      <div id="sim2-stage"></div>
    </div>`;

    const stage = el.querySelector("#sim2-stage");
    const ptabsEl = el.querySelector("#sim-ptabs");
    const globalDatesEl = el.querySelector("#sim-global-dates");

    const mountPrimary = (tab, preselect) => {
      activeTab = PRIMARY_TABS.some((t) => t.value === tab) ? tab : "vector";
      store.set("aib-sim-ptab", activeTab);
      // the five modes are the last level of the path in the title (and links in the sidebar), not a row of pills. PRD 26.
      ptabsEl.replaceChildren(window.K.views(PRIMARY_TABS, activeTab, (v) => mountPrimary(v), { label: "Simulator mode" }).el);
      if (!window.SIM2) {
        stage.innerHTML = '<div class="sim2-card"><p class="sim2-neg">The simulator did not load.</p></div>';
        return;
      }
      if (SIM2.mountGlobalDateBar) {
        SIM2.mountGlobalDateBar(globalDatesEl, () => mountPrimary(activeTab));
      }
      const nav = {
        switchTab: (nextTab, opts) => mountPrimary(nextTab, opts),
        refreshGlobalBar: () => SIM2.mountGlobalDateBar && SIM2.mountGlobalDateBar(globalDatesEl, () => mountPrimary(activeTab)),
      };
      if (activeTab === "vector") {
        SIM2.renderVectorTab(stage, api, (eid, lvl) => mountPrimary("live", { entity_id: eid, level: lvl }), nav);
      } else if (activeTab === "live") {
        SIM2.renderLiveTab(stage, api, preselect, nav);
      } else if (activeTab === "upload") {
        SIM2.renderUploadTab(stage, api, preselect, nav);
      } else if (activeTab === "proposed") {
        SIM2.renderProposedTab(stage, api, preselect, nav);
      } else if (activeTab === "lab" && SIM2.renderGrowthLabTab) {
        SIM2.renderGrowthLabTab(stage, api, nav);
      }
    };

    mountPrimary(activeTab);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: ID,
    label: "Simulator",
    icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1"/><path d="M3 4.5v4h4"/><path d="M12 7.5V12l3 2"/></svg>',
    render,
    keywords: "vector map creative similarity what-if live forecast upload optimize proposed campaign growth lab",
    about: "Map your ads, forecast live campaigns, and test new ads before launch. Nothing here talks to Meta.",
  });
})();
