/* Settings > Connections (PRD 25): every service the console can use, one tile each, grouped. A tile shows connected
   or not and one button: "+ Set up" (opens the step-by-step dialog, wizard.js) or "Edit" once connected.
   Also shows Direct MCP connections (zero-LLM Python MCP SDK, default) with 1-click OAuth sign-in.
   Data: GET /api/desk/setup/list (core/console/setup_flows.py) and GET /api/desk/mcp/status (core/console/mcp_routes.py).
   Names only; no secret or token value ever reaches the page.
   Styles: screens/connections.css (prefix cn-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  const { h } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 7V4M15 7V4M7 7h10v4a5 5 0 0 1-10 0z"/><path d="M12 16v4"/></svg>';
  const GROUPS = ["Ads", "Store", "Search", "Messages", "AI"];
  const WORD = { connected: "Connected", broken: "Check failed", partial: "Half done", off: "" };
  let off = null;
  let pollTimer = null;

  function stopPoll() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  function mcpSubtitle(s, mode) {
    if (mode === "claude") return s.connected ? "Signed in, paused while Claude mode is on" : "Paused while Claude mode is on";
    if (s.ready) {
      if (s.auth === "oauth2") {
        return s.tools_count ? `Connected directly (${s.tools_count} tools, no AI cost)` : "Connected directly (no AI cost)";
      }
      return s.env_key ? `Key ready (${s.env_key}, no AI cost)` : "Connected directly (no AI cost)";
    }
    if (s.auth === "oauth2") return "Click Connect to sign in once";
    if (s.env_key) return `Add ${s.env_key} below to connect`;
    return "Not connected yet";
  }

  function renderDirectMcp(el, mcp, onReload) {
    if (!mcp || !Array.isArray(mcp.servers) || !mcp.servers.length) return null;
    const mode = mcp.mode || "direct";
    const readyCount = mcp.servers.filter((s) => s.connected).length;
    const modeNote = mode === "direct"
      ? "Direct Python MCP is on by default. Syncs and approved actions talk straight to each server with zero AI token cost."
      : "Claude CLI fallback is on. Switch back to Direct Python MCP to run syncs with zero AI token cost.";

    const switchMode = async (nextMode) => {
      if (nextMode === mode) return;
      try {
        await UI.api("/api/desk/mcp/mode", { method: "POST", body: { mode: nextMode } });
        if (K.toast) K.toast(nextMode === "direct" ? "Direct Python MCP is now the default." : "Switched to Claude CLI fallback.");
        onReload();
      } catch (e) {
        if (K.toast) K.toast(e.message || "Could not switch MCP mode.", "bad");
      }
    };

    const startConnect = async (srv, btn) => {
      btn.disabled = true;
      btn.textContent = "Opening...";
      try {
        const res = await UI.api("/api/desk/mcp/connect", { method: "POST", body: { server: srv.id, open_browser: false } });
        if (res.error) throw new Error(res.error);
        if (res.authorize_url) {
          window.open(res.authorize_url, "_blank", "noopener,noreferrer");
          btn.textContent = "Waiting for sign-in...";
          if (K.toast) K.toast(`Finish signing in to ${srv.label} in the browser tab.`);
          stopPoll();
          let ticks = 0;
          pollTimer = setInterval(async () => {
            ticks += 1;
            if (!el.isConnected || ticks > 60) { stopPoll(); return; }
            try {
              const cur = await UI.api("/api/desk/mcp/status", { fresh: true });
              const hit = (cur.servers || []).find((x) => x.id === srv.id);
              if (hit && hit.connected) {
                stopPoll();
                if (K.toast) K.toast(`${srv.label} is connected.`);
                onReload();
              } else if (hit && hit.login_error) {
                stopPoll();
                btn.disabled = false;
                btn.textContent = "Connect";
                if (K.toast) K.toast(hit.login_error, "bad");
              }
            } catch (_) { /* ignore transient poll errors */ }
          }, 2000);
        } else {
          if (K.toast) K.toast(res.note || `${srv.label} updated.`);
          onReload();
        }
      } catch (e) {
        btn.disabled = false;
        btn.textContent = "Connect";
        if (K.toast) K.toast(e.message || `Could not start sign-in for ${srv.label}.`, "bad");
      }
    };

    const disconnect = async (srv, btn) => {
      btn.disabled = true;
      btn.textContent = "Disconnecting...";
      try {
        await UI.api("/api/desk/mcp/disconnect", { method: "POST", body: { server: srv.id } });
        if (K.toast) K.toast(`Signed out of ${srv.label}.`);
        onReload();
      } catch (e) {
        btn.disabled = false;
        btn.textContent = "Disconnect";
        if (K.toast) K.toast(e.message || `Could not disconnect ${srv.label}.`, "bad");
      }
    };

    const tiles = mcp.servers.map((s) => {
      const statusCls = s.ready ? "connected" : (s.connected ? "partial" : "off");
      let act = null;
      if (s.auth === "oauth2") {
        if (s.connected) {
          const btn = h("button", { class: "btn btn-line btn-sm", type: "button" }, "Disconnect");
          btn.addEventListener("click", () => disconnect(s, btn));
          act = btn;
        } else {
          const btn = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "Connect");
          btn.addEventListener("click", () => startConnect(s, btn));
          act = btn;
        }
      } else {
        act = h("span", { class: "cn-tag" }, s.connected ? "Key set" : "Uses .env key");
      }
      const tip = `${s.url || ""}${s.note ? " | " + s.note : ""}`.trim();
      return h("li", { class: `cn-tile is-${statusCls}` },
        h("span", { class: "cn-dot", "aria-hidden": "true" }),
        h("div", { class: "cn-name" }, h("b", null, s.label || s.id), h("small", null, mcpSubtitle(s, mode))),
        K.help(tip || s.label || s.id), act);
    });

    const btnDirect = h("button", {
      class: `cn-mode-btn${mode === "direct" ? " is-on" : ""}`, type: "button",
      onClick: () => switchMode("direct")
    }, "Direct Python MCP (Default)");
    const btnClaude = h("button", {
      class: `cn-mode-btn${mode === "claude" ? " is-on" : ""}`, type: "button",
      onClick: () => switchMode("claude")
    }, "Claude CLI Fallback");

    return h("section", { class: "cn-group cn-mcp-box" },
      h("div", { class: "cn-mcp-head" },
        h("div", null,
          h("h3", null, `Direct MCP connections (${readyCount} of ${mcp.servers.length} ready)`),
          h("p", { class: "cn-mcp-note" }, modeNote)),
        h("div", { class: "cn-mode", role: "group", "aria-label": "MCP runner mode" }, btnDirect, btnClaude)),
      h("ul", { class: "cn-list" }, ...tiles));
  }

  async function render(el) {
    stopPoll();
    K.pageInfo("Keys and sign-in tokens stay on this computer, in the brand's own folder. They are never shown again.");
    K.skeleton(el, "dashboard");
    let d, mcp = null;
    try {
      const [setupRes, mcpRes] = await Promise.all([
        UI.api("/api/desk/setup/list", { fresh: true }),
        UI.api("/api/desk/mcp/status", { fresh: true }).catch(() => null),
      ]);
      d = setupRes;
      mcp = mcpRes;
    } catch (e) {
      K.emptyState(el, { art: "plug", title: "Could not load connections", hint: e.message, action: { label: "Try again", onClick: () => render(el) } });
      return;
    }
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
    const mcpSection = renderDirectMcp(el, mcp, () => render(el));
    el.replaceChildren(
      h("p", { class: "cn-count num" }, `${on} of ${flows.length} connected`),
      h("div", { class: "cn-wrap" }, ...[mcpSection, ...groups].filter(Boolean)));
    if (off) off();
    off = K.setup.on(() => { if (el.isConnected) render(el); });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "connections", label: "Connections", icon: ICON, render,
    keywords: "connections keys tokens oauth mcp direct set up connect meta shopify klaviyo firecrawl apify google search console ga4 whatsapp email slack gemini openai env" });
})();
