/* Settings, Channels: Email, Slack, WhatsApp and Teams, each connected or not (from the brand's .env, as set or not set:
   values never leave the server), a Connect guide with the exact .env lines to copy, "Use for approvals", and a
   Send test button that stays off, with the reason beside it, while the brand's sending switch is off.
   window.ChannelsPanel(onPick(id)) returns the panel; settings.js puts it in its Channels section and redraws it on a pick.
   Reads GET /api/channels. Writes only POST /api/channels/test (refused on the server too while sending is off). */
(() => {
  "use strict";
  const { h } = window.UI;
  const ICO = {
    email: '<rect x="3.5" y="5.5" width="17" height="13" rx="2"/><path d="M4 7l8 6 8-6"/>',
    slack: '<path d="M9 3.5v17M15 3.5v17M3.5 9h17M3.5 15h17"/>',
    whatsapp: '<path d="M4 20l1.3-4A8 8 0 1 1 8 18.7z"/>',
    teams: '<rect x="3.5" y="6.5" width="11" height="11" rx="2"/><path d="M7 9.5h5M9.5 9.5v5.5"/><circle cx="18" cy="8" r="2.2"/><path d="M16 12h4v4a2 2 0 0 1-4 0"/>',
  };
  const svg = (paths) => h("span", { class: "chn-ico", html: `<svg viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>` });

  async function test(c, api, btn) {
    btn.disabled = true;
    try {
      const r = await api("/api/channels/test", { method: "POST", body: { channel: c.id } });
      if (r.sent) window.UI.toast(`Test sent to ${c.label}. Check that it arrived.`, "ok");
      else window.UI.toast(r.why || "Not sent.", "warn", { ms: 6000 });
    } catch (e) { window.UI.toast(e.message, "err"); }
    finally { btn.disabled = false; }
  }

  function card(c, d, api, onPick, reload) {
    const K = window.K;
    const why = c.can_test ? null : c.why_not;
    const whyShort = !c.connected ? "Set up first" : !d.send ? "Sending is off" : "One step left";
    const testBtn = h("button", { type: "button", class: "btn line sm", disabled: !c.can_test || null, title: c.connected ? (why || `Send one test message to you on ${c.label}`) : whyShort,
      "aria-describedby": why ? `chn-why-${c.id}` : null }, "Send test");
    if (c.can_test) testBtn.addEventListener("click", () => test(c, api, testBtn));
    // not connected: Set up is the one action. Connected: Send test stays visible, Edit and Use for approvals sit in ⋯
    const setup = K && K.setup && !c.connected ? K.setup.button(c.id, { onDone: reload }) : null;
    const items = [
      c.connected && K && K.setup ? { label: "Edit", onClick: () => K.setup.open(c.id, { onDone: reload }) } : null,
      c.in_use ? null : { label: "Use for approvals", onClick: () => onPick(c.id) },
    ].filter(Boolean);
    const more = items.length ? K.rowMenu(items, `More for ${c.label}`) : null;
    return h("article", { class: ["chn", c.connected && "ok", c.in_use && "use"] },
      h("header", { class: "chn-h" }, svg(ICO[c.id] || ""), h("b", null, c.label),
        h("span", { class: "grow" }),
        c.in_use ? h("span", { class: "chn-tag" }, "Approvals go here") : null),
      h("div", { class: "chn-state" },
        h("i", { class: ["chn-dot", c.connected && "on"], "aria-hidden": "true" }),
        h("span", null, c.connected ? "Connected" : "Not connected")),
      c.connected && c.approve_keys.length ? h("p", { class: "chn-small" }, c.approve_ready ? "Approve buttons ready" : "Approve buttons not ready",
        c.approve_ready ? null : K.help("Run Edit again to turn on Approve and Reject buttons.")) : null,
      c.connected && (c.notes || []).length ? h("p", { class: "chn-small" }, "One more step", K.help((c.notes || []).join(" "))) : null,
      h("div", { class: "chn-act" },
        setup,
        h("span", { class: "grow" }), c.connected ? testBtn : null, more),
      why ? h("p", { class: "chn-why", id: `chn-why-${c.id}` }, whyShort, c.connected ? K.help(why) : null) : null);
  }

  window.ChannelsPanel = function ChannelsPanel(onPick) {
    const api = window.UI.api;
    const box = h("div", { class: "chn-wrap" });
    async function load() {
      window.UI.skeleton(box, ["tile", "tile", "tile", "tile"]);
      let d;
      try { d = await api("/api/channels"); }
      catch (e) { window.UI.empty(box, { title: "Could not read the channels", hint: e.message, icon: "error" }); return; }
      box.replaceChildren(
        h("p", { class: ["chn-send", d.send && "on"] }, h("i", { "aria-hidden": "true" }),
          d.send ? "Sending is on: messages go to you only." : "Sending is off. Nothing leaves this computer.",
          d.send ? null : window.K.help("Send test stays off until you turn sending on in the Agent screen.")),
        h("div", { class: "chn-grid" }, d.channels.map((c) => card(c, d, api, onPick, load))));
    }
    load();
    return box;
  };
})();
