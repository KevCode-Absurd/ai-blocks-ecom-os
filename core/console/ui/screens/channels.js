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

  async function copy(text, node) {
    try { await navigator.clipboard.writeText(text); window.UI.toast("Copied. Paste it into the .env file.", "ok"); }
    catch (e) {
      const r = document.createRange(); r.selectNodeContents(node); const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      window.UI.toast("Selected: press Ctrl+C to copy.", "warn");
    }
  }

  function connect(c, d) {
    window.UI.modal({
      title: `Connect ${c.label}`,
      body(b) {
        const pre = h("pre", { class: "chn-env num" }, c.env_lines);
        b.append(
          h("ol", { class: "chn-steps" }, c.steps.map((s) => h("li", null, s))),
          h("p", { class: "chn-file" }, "Open ", h("code", null, d.env_file), d.env_exists ? "" : " (make the file if it is not there)", " and add:"),
          h("div", { class: "chn-envbox" }, pre, h("button", { type: "button", class: "btn line sm", onclick: () => copy(c.env_lines, pre) }, "Copy")),
          h("ul", { class: "chn-keys" }, c.keys.concat(c.or || []).map((k) => h("li", null, h("code", null, k.name), h("span", { class: ["chn-set", k.set && "on"] }, k.set ? "set" : "not set"), h("span", { class: "muted" }, k.what)))),
          c.approve_keys && c.approve_keys.length ? h("p", { class: "chn-more" }, "For Approve and Reject buttons, also add: ",
            c.approve_keys.map((k, i) => [i ? ", " : "", h("code", null, k.name), k.set ? " (set)" : ""])) : null,
          h("p", { class: "chn-more muted" }, "Put the values after the = sign with no quotes. The console only checks whether each one is set; it never shows them. Nothing is sent until you turn sending on."));
      },
      actions: [{ label: "Done", kind: "primary" }],
    });
  }

  async function test(c, api, btn) {
    btn.disabled = true;
    try {
      const r = await api("/api/channels/test", { method: "POST", body: { channel: c.id } });
      if (r.sent) window.UI.toast(`Test sent to ${c.label}. Check that it arrived.`, "ok");
      else window.UI.toast(r.why || "Not sent.", "warn", { ms: 6000 });
    } catch (e) { window.UI.toast(e.message, "err"); }
    finally { btn.disabled = false; }
  }

  function card(c, d, api, onPick) {
    const why = c.can_test ? null : c.why_not;
    const testBtn = h("button", { type: "button", class: "btn line sm", disabled: !c.can_test || null, title: why || `Send one test message to you on ${c.label}`,
      "aria-describedby": why ? `chn-why-${c.id}` : null }, "Send test");
    if (c.can_test) testBtn.addEventListener("click", () => test(c, api, testBtn));
    const have = c.keys.filter((k) => k.set).length;
    return h("article", { class: ["chn", c.connected && "ok", c.in_use && "use"] },
      h("header", { class: "chn-h" }, svg(ICO[c.id] || ""), h("b", null, c.label),
        h("span", { class: "grow" }),
        c.in_use ? h("span", { class: "chn-tag" }, "Approvals go here") : null),
      h("div", { class: "chn-state" },
        h("i", { class: ["chn-dot", c.connected && "on"], "aria-hidden": "true" }),
        h("span", null, c.connected ? "Connected" : "Not connected"),
        h("span", { class: "chn-n num" }, `${have} of ${c.keys.length} keys set`)),
      h("ul", { class: "chn-kl" }, c.keys.map((k) => h("li", null, h("code", null, k.name), h("span", { class: ["chn-set", k.set && "on"] }, k.set ? "set" : "not set")))),
      c.connected && c.approve_keys.length ? h("p", { class: "chn-small" }, c.approve_ready ? "Approve and Reject buttons are ready." : "Messages work. Buttons need " + c.approve_keys.filter((k) => !k.set).map((k) => k.name).join(", ") + ".") : null,
      (c.notes || []).map((n) => h("p", { class: "chn-small" }, n)),
      h("div", { class: "chn-act" },
        h("button", { type: "button", class: ["btn", c.connected ? "text" : "primary", "sm"], onclick: () => connect(c, d) }, c.connected ? "How it is set up" : "Connect"),
        c.in_use ? null : h("button", { type: "button", class: "btn text sm", onclick: () => onPick(c.id) }, "Use for approvals"),
        h("span", { class: "grow" }), testBtn),
      why ? h("p", { class: "chn-why", id: `chn-why-${c.id}` }, why) : null);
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
          d.send ? "Sending is on: tests and messages go to you only." : "Sending is off, so nothing leaves this computer and Send test stays off. Turn sending on from the Agent screen when you are ready."),
        h("div", { class: "chn-grid" }, d.channels.map((c) => card(c, d, api, onPick))));
    }
    load();
    return box;
  };
})();
