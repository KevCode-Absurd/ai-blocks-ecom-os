/* Settings > Connections (PRD 25): every service the console can use, one tile each, grouped.
   Also manages Direct Python MCP connections (zero-LLM default): 1-click OAuth sign-in, adding or pasting
   custom remote MCP servers, inspecting live MCP tools, write-scope access for pausing/restarting/publishing
   ads, and Agency multi-brand auto-discovery with rate-limit-safe dynamic import.
   Data: GET /api/desk/setup/list and /api/desk/mcp/* (core/console/mcp_routes.py).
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
  let importPollTimer = null;
  let onOAuthMsg = null;

  function stopPoll() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
    if (onOAuthMsg) { window.removeEventListener("message", onOAuthMsg); onOAuthMsg = null; }
  }

  function stopImportPoll() {
    if (importPollTimer) { clearInterval(importPollTimer); importPollTimer = null; }
  }

  function mcpSubtitle(s, mode) {
    if (mode === "claude") return s.connected ? "Signed in, paused while Claude mode is on" : "Paused while Claude mode is on";
    if (s.ready) {
      const srcTag = s.auth_source === "agency" ? "Agency sign-in, " : "";
      if (s.auth === "oauth2") {
        const writeTag = s.supports_write ? (s.has_write_scope ? "pause and publish ready, " : "read only, ") : "";
        const toolTag = s.tools_count ? `${s.tools_count} tools, ` : "";
        return `${srcTag}${writeTag}${toolTag}zero AI cost`;
      }
      if (s.auth === "bearer") {
        const keyInfo = s.auth_source === "env" && s.env_key ? `${s.env_key}, ` : "key saved, ";
        return `${srcTag}${keyInfo}zero AI cost`;
      }
      return `${srcTag}connected directly, zero AI cost`;
    }
    if (s.auth === "oauth2") return s.url ? "Click Connect to sign in once" : "Click Edit to add server URL";
    if (s.env_key) return `Add ${s.env_key} or click Edit to paste a key`;
    return "Click Edit to finish setup";
  }

  function parseHeaderLines(raw) {
    const out = {};
    for (const line of String(raw || "").split(/\r?\n/)) {
      const t = line.trim();
      if (!t || !t.includes(":")) continue;
      const idx = t.indexOf(":");
      const k = t.slice(0, idx).trim();
      const v = t.slice(idx + 1).trim();
      if (k && v) out[k] = v;
    }
    return out;
  }

  function buildCustomMcpPanel(mcp, catalog, editTarget, onDone, onClose) {
    let tab = editTarget ? "form" : "paste";
    const box = h("div", { class: "cn-drawer" });

    const renderBody = () => {
      const btnPaste = h("button", {
        class: `cn-tab${tab === "paste" ? " is-on" : ""}`, type: "button",
        onClick: () => { tab = "paste"; renderBody(); }
      }, "Paste URL or JSON");
      const btnForm = h("button", {
        class: `cn-tab${tab === "form" ? " is-on" : ""}`, type: "button",
        onClick: () => { tab = "form"; renderBody(); }
      }, editTarget ? `Edit ${editTarget.label || editTarget.id}` : "Quick add or presets");
      const btnClose = h("button", { class: "btn line sm", type: "button", onClick: onClose }, "Close");

      const head = h("div", { class: "cn-drawer-head" },
        h("div", { class: "cn-tabs" }, btnPaste, btnForm),
        btnClose);

      if (tab === "paste") {
        const ta = h("textarea", {
          class: "cn-textarea",
          rows: 6,
          placeholder: 'Paste a remote MCP URL (https://mcp.stripe.com) or a JSON config snippet like:\n{\n  "mcpServers": {\n    "stripe": { "url": "https://mcp.stripe.com" }\n  }\n}'
        });
        const scopeSel = h("select", { class: "cn-input" },
          h("option", { value: "brand" }, "This brand only"),
          ...(mcp.agency_available ? [h("option", { value: "agency" }, "All agency brands")] : [])
        );
        const submitBtn = h("button", { class: "btn primary sm", type: "button" }, "Import MCP");
        submitBtn.addEventListener("click", async () => {
          const text = ta.value.trim();
          if (!text) { if (K.toast) K.toast("Paste an MCP URL or JSON snippet first.", "bad"); return; }
          submitBtn.disabled = true;
          submitBtn.textContent = "Importing...";
          try {
            const res = await UI.api("/api/desk/mcp/paste", { method: "POST", body: { text, scope: scopeSel.value } });
            if (K.toast) K.toast(`Added ${res.count || 1} MCP server(s).`);
            onDone();
          } catch (e) {
            submitBtn.disabled = false;
            submitBtn.textContent = "Import MCP";
            if (K.toast) K.toast(e.message || "Could not import pasted MCP.", "bad");
          }
        });
        box.replaceChildren(
          head,
          h("p", { class: "cn-help-line" }, "Paste any remote Streamable HTTP MCP URL or a Claude / Cursor mcpServers JSON block. API keys and headers stay encrypted in .mcp_oauth and are never shown again."),
          ta,
          h("div", { class: "cn-form-foot" },
            h("label", { class: "cn-inline-field" }, h("span", null, "Save for"), scopeSel),
            submitBtn)
        );
        return;
      }

      // Tab 2: Quick add presets + manual edit form
      const idIn = h("input", { class: "cn-input", placeholder: "e.g. stripe, google_ads", value: editTarget ? editTarget.id : "", disabled: Boolean(editTarget) });
      const labelIn = h("input", { class: "cn-input", placeholder: "e.g. Stripe MCP", value: editTarget ? (editTarget.label || "") : "" });
      const urlIn = h("input", { class: "cn-input", placeholder: "https://mcp.example.com/mcp", value: editTarget ? (editTarget.url || "") : "" });
      const authIn = h("select", { class: "cn-input" },
        h("option", { value: "oauth2" }, "OAuth 2.1 (1-click sign-in)"),
        h("option", { value: "bearer" }, "API Key / Bearer token"),
        h("option", { value: "none" }, "Open / custom headers only")
      );
      authIn.value = editTarget ? (editTarget.auth || "oauth2") : "oauth2";
      const groupIn = h("select", { class: "cn-input" },
        ...["Ads", "Store", "Search", "Messages", "AI", "Custom"].map((g) => h("option", { value: g }, g))
      );
      groupIn.value = editTarget ? (editTarget.group || "Custom") : "Custom";
      const tokenIn = h("input", { class: "cn-input", type: "password", placeholder: "Optional API key or Bearer token (stored in .mcp_oauth)" });
      const envIn = h("input", { class: "cn-input", placeholder: "Optional .env key name (e.g. STRIPE_API_KEY)", value: editTarget ? (editTarget.env_key || "") : "" });
      const hdrIn = h("textarea", { class: "cn-textarea cn-textarea-sm", rows: 2, placeholder: "Optional extra headers, one per line: X-API-Key: your-key" });
      const scopeSel = h("select", { class: "cn-input" },
        h("option", { value: "brand" }, "This brand only"),
        ...(mcp.agency_available ? [h("option", { value: "agency" }, "All agency brands")] : [])
      );

      const presetRow = !editTarget && catalog.length
        ? h("div", { class: "cn-presets" },
            h("span", { class: "cn-preset-lbl" }, "Quick presets:"),
            ...catalog.map((p) => {
              const chip = h("button", { class: "cn-chip-btn", type: "button", title: p.note || p.label }, p.label.replace(" MCP", ""));
              chip.addEventListener("click", () => {
                idIn.value = p.id || "";
                labelIn.value = p.label || "";
                urlIn.value = p.url || "";
                authIn.value = p.auth || "oauth2";
                groupIn.value = p.group || "Custom";
                envIn.value = p.env_key || "";
              });
              return chip;
            }))
        : null;

      const saveBtn = h("button", { class: "btn primary sm", type: "button" }, editTarget ? "Save changes" : "Add MCP");
      saveBtn.addEventListener("click", async () => {
        const sid = idIn.value.trim().toLowerCase().replace(/[^a-z0-9_-]+/g, "_");
        if (!sid) { if (K.toast) K.toast("Enter a server id.", "bad"); return; }
        if (!urlIn.value.trim()) { if (K.toast) K.toast("Enter the remote MCP server URL.", "bad"); return; }
        saveBtn.disabled = true;
        saveBtn.textContent = "Saving...";
        try {
          const body = {
            server: sid,
            label: labelIn.value.trim() || sid,
            url: urlIn.value.trim(),
            auth: authIn.value,
            group: groupIn.value,
            env_key: envIn.value.trim() || "",
            scope: scopeSel.value,
          };
          if (tokenIn.value.trim()) body.bearer_token = tokenIn.value.trim();
          const hdrs = parseHeaderLines(hdrIn.value);
          if (Object.keys(hdrs).length) body.headers = hdrs;
          await UI.api("/api/desk/mcp/configure", { method: "POST", body });
          if (K.toast) K.toast(`Saved ${body.label}.`);
          onDone();
        } catch (e) {
          saveBtn.disabled = false;
          saveBtn.textContent = editTarget ? "Save changes" : "Add MCP";
          if (K.toast) K.toast(e.message || "Could not save MCP server.", "bad");
        }
      });

      const footBtns = [saveBtn];
      if (editTarget) {
        const rmBtn = h("button", { class: "btn line sm", type: "button" }, editTarget.builtin ? "Reset to default" : "Remove MCP");
        rmBtn.addEventListener("click", async () => {
          rmBtn.disabled = true;
          try {
            await UI.api("/api/desk/mcp/remove", { method: "POST", body: { server: editTarget.id, scope: scopeSel.value } });
            if (K.toast) K.toast(editTarget.builtin ? `Reset ${editTarget.label} to default.` : `Removed ${editTarget.label}.`);
            onDone();
          } catch (e) {
            rmBtn.disabled = false;
            if (K.toast) K.toast(e.message || "Could not remove MCP.", "bad");
          }
        });
        footBtns.unshift(rmBtn);
      }

      box.replaceChildren(
        head,
        ...(presetRow ? [presetRow] : []),
        h("div", { class: "cn-form-grid" },
          h("label", { class: "cn-field" }, h("span", null, "Server ID"), idIn),
          h("label", { class: "cn-field" }, h("span", null, "Display name"), labelIn),
          h("label", { class: "cn-field cn-span-2" }, h("span", null, "Remote MCP URL"), urlIn),
          h("label", { class: "cn-field" }, h("span", null, "Sign-in method"), authIn),
          h("label", { class: "cn-field" }, h("span", null, "Group"), groupIn),
          h("label", { class: "cn-field" }, h("span", null, "API key / Bearer token (optional)"), tokenIn),
          h("label", { class: "cn-field" }, h("span", null, ".env variable name (optional)"), envIn),
          h("label", { class: "cn-field cn-span-2" }, h("span", null, "Custom headers (optional)"), hdrIn)
        ),
        h("div", { class: "cn-form-foot" },
          h("label", { class: "cn-inline-field" }, h("span", null, "Save for"), scopeSel),
          h("div", { class: "cn-btn-row" }, ...footBtns))
      );
    };

    renderBody();
    return box;
  }

  function buildAgencyPanel(el, mcp, startConnectFn, onReload, onClose) {
    const box = h("div", { class: "cn-drawer cn-agency-box" });
    let discovered = null;
    let importJob = null;

    const metaSrv = (mcp.servers || []).find((s) => s.id === "meta");
    const shopSrv = (mcp.servers || []).find((s) => s.id === "shopify");

    const pollImport = () => {
      stopImportPoll();
      importPollTimer = setInterval(async () => {
        if (!el.isConnected) { stopImportPoll(); return; }
        try {
          importJob = await UI.api("/api/desk/mcp/agency/import_status", { fresh: true });
          renderPanel();
          if (!importJob || importJob.state !== "running") {
            stopImportPoll();
          }
        } catch (_) { /* ignore transient poll errors */ }
      }, 2000);
    };

    const runDiscover = async (btn) => {
      btn.disabled = true;
      btn.textContent = "Scanning accounts...";
      try {
        discovered = await UI.api("/api/desk/mcp/agency/discover", { method: "POST", body: {} });
        if (!discovered.suggestions || !discovered.suggestions.length) {
          const errs = Object.values(discovered.errors || {}).join(" ");
          if (K.toast) K.toast(errs || "No accounts or stores found yet. Connect Meta or Shopify first.", "bad");
        }
        renderPanel();
      } catch (e) {
        if (K.toast) K.toast(e.message || "Could not discover accounts.", "bad");
      } finally {
        btn.disabled = false;
        btn.textContent = "Discover all accounts & stores";
      }
    };

    const renderPanel = () => {
      const btnClose = h("button", { class: "btn line sm", type: "button", onClick: () => { stopImportPoll(); onClose(); } }, "Close");
      const metaBtn = h("button", { class: "btn primary sm", type: "button" },
        metaSrv && metaSrv.agency_connected ? "Reconnect Meta (Agency)" : "1. Connect Meta (Agency, Read + Publish)");
      metaBtn.addEventListener("click", () => startConnectFn(
        metaSrv || { id: "meta", label: "Meta Ads MCP" }, metaBtn, { scope: "agency", allow_writes: true }
      ));

      const shopBtn = h("button", { class: "btn line sm", type: "button" },
        shopSrv && shopSrv.agency_connected ? "Reconnect Shopify (Agency)" : "Connect Shopify (Agency)");
      shopBtn.addEventListener("click", () => startConnectFn(
        shopSrv || { id: "shopify", label: "Shopify MCP" }, shopBtn, { scope: "agency", allow_writes: false }
      ));

      const scanBtn = h("button", { class: "btn primary sm", type: "button" }, "2. Discover all accounts & stores");
      scanBtn.addEventListener("click", () => runDiscover(scanBtn));

      const children = [
        h("div", { class: "cn-drawer-head" },
          h("div", null,
            h("b", null, "Agency multi-brand setup"),
            h("p", { class: "cn-help-line" }, "Sign in once at the agency level. We detect all accessible Meta ad accounts and Shopify stores, separate them into isolated client brands, and import data one by one within rate limits.")),
          btnClose),
        h("div", { class: "cn-btn-row" }, metaBtn, shopBtn, scanBtn)
      ];

      if (discovered && Array.isArray(discovered.suggestions) && discovered.suggestions.length) {
        const rows = [];
        const selections = discovered.suggestions.map((s) => ({ ...s, selected: true }));

        selections.forEach((item) => {
          const chk = h("input", { type: "checkbox", checked: true });
          chk.addEventListener("change", () => { item.selected = chk.checked; });
          const nameIn = h("input", { class: "cn-input cn-input-sm", value: item.brand_name || "" });
          nameIn.addEventListener("input", () => { item.brand_name = nameIn.value; });
          const domIn = h("input", { class: "cn-input cn-input-sm", placeholder: "store.myshopify.com", value: item.shopify_domain || "" });
          domIn.addEventListener("input", () => { item.shopify_domain = domIn.value; });

          rows.push(h("div", { class: "cn-ag-row" },
            chk,
            nameIn,
            h("span", { class: "cn-tag" }, item.meta_account_id || "No Meta account"),
            domIn,
            h("span", { class: "cn-tag" }, item.currency || "USD"),
            h("span", { class: `cn-badge${item.already_exists ? " is-ok" : ""}` }, item.already_exists ? "Already set up" : "New brand")
          ));
        });

        const startChk = h("input", { type: "checkbox", checked: true });
        const provBtn = h("button", { class: "btn primary sm", type: "button" }, "3. Create brands & start safe import");
        provBtn.addEventListener("click", async () => {
          const picked = selections.filter((x) => x.selected);
          if (!picked.length) { if (K.toast) K.toast("Pick at least one brand.", "bad"); return; }
          provBtn.disabled = true;
          provBtn.textContent = "Setting up brands...";
          try {
            const res = await UI.api("/api/desk/mcp/agency/provision", {
              method: "POST",
              body: { brands: picked, start_import: startChk.checked, stagger_seconds: 3.0 }
            });
            const cCount = (res.created || []).length;
            const uCount = (res.updated || []).length;
            if (K.toast) K.toast(`Ready: ${cCount} created, ${uCount} updated.`);
            if (res.import_job) {
              importJob = res.import_job;
              if (importJob.state === "running") pollImport();
            }
            renderPanel();
            onReload();
          } catch (e) {
            provBtn.disabled = false;
            provBtn.textContent = "3. Create brands & start safe import";
            if (K.toast) K.toast(e.message || "Could not set up brands.", "bad");
          }
        });

        children.push(
          h("div", { class: "cn-ag-list" }, ...rows),
          h("div", { class: "cn-form-foot" },
            h("label", { class: "cn-inline-field" }, startChk, h("span", null, "Start rate-limit-safe background import right away")),
            provBtn)
        );
      }

      if (importJob && importJob.items && importJob.items.length) {
        const cancelBtn = importJob.state === "running"
          ? h("button", {
              class: "btn line sm", type: "button",
              onClick: async () => {
                await UI.api("/api/desk/mcp/agency/import_cancel", { method: "POST", body: {} });
                stopImportPoll();
                importJob = await UI.api("/api/desk/mcp/agency/import_status", { fresh: true });
                renderPanel();
              }
            }, "Stop queue")
          : null;
        children.push(
          h("div", { class: "cn-imp-box" },
            h("div", { class: "cn-drawer-head" },
              h("b", null, `Dynamic import (${importJob.completed || 0} of ${importJob.total || 0} done, ${importJob.state})`),
              ...(cancelBtn ? [cancelBtn] : [])),
            h("ul", { class: "cn-imp-list" },
              ...importJob.items.map((it) => h("li", { class: `cn-imp-item is-${it.state}` },
                h("b", null, it.brand_id),
                h("span", { class: "cn-badge" }, it.state),
                h("small", null, it.message || "")))))
        );
      }

      box.replaceChildren(...children);
    };

    // Load any running import status right away
    UI.api("/api/desk/mcp/agency/import_status", { fresh: true }).then((st) => {
      if (st && st.items && st.items.length) {
        importJob = st;
        renderPanel();
        if (st.state === "running") pollImport();
      }
    }).catch(() => {});

    renderPanel();
    return box;
  }

  function renderDirectMcp(el, mcp, catalog, onReload) {
    if (!mcp || !Array.isArray(mcp.servers) || !mcp.servers.length) return null;
    const mode = mcp.mode || "direct";
    const readyCount = mcp.servers.filter((s) => s.connected).length;
    const modeNote = mode === "direct"
      ? "Direct Python MCP is on by default. Syncs, pausing, restarting, and publishing ads talk straight to each server with zero AI token cost."
      : "Claude CLI fallback is on. Switch back to Direct Python MCP to run syncs and ad actions with zero AI token cost.";

    const drawerSlot = h("div", { class: "cn-drawer-slot" });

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

    const startConnect = async (srv, btn, opts = {}) => {
      const origLabel = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Opening...";
      try {
        const allowWrites = opts.allow_writes !== undefined
          ? Boolean(opts.allow_writes)
          : Boolean(srv.id === "meta" && srv.supports_write);
        const scope = opts.scope || "brand";
        const res = await UI.api("/api/desk/mcp/connect", {
          method: "POST",
          body: { server: srv.id, open_browser: false, allow_writes: allowWrites, scope, origin: window.location.origin }
        });
        if (res.error) throw new Error(res.error);
        if (res.authorize_url) {
          window.open(res.authorize_url, "_blank", "noopener,noreferrer");
          btn.textContent = "Waiting for sign-in...";
          if (K.toast) K.toast(`Finish signing in to ${srv.label} in the browser tab.`);
          stopPoll();
          onOAuthMsg = (ev) => {
            if (ev && ev.data && ev.data.type === "aib-mcp-oauth-done" && el.isConnected) {
              setTimeout(() => { if (el.isConnected) onReload(); }, 600);
            }
          };
          window.addEventListener("message", onOAuthMsg);
          let ticks = 0;
          pollTimer = setInterval(async () => {
            ticks += 1;
            if (!el.isConnected || ticks > 60) { stopPoll(); return; }
            try {
              const cur = await UI.api("/api/desk/mcp/status", { fresh: true });
              const hit = (cur.servers || []).find((x) => x.id === srv.id);
              const done = scope === "agency" ? (hit && hit.agency_connected) : (hit && hit.connected);
              if (done) {
                stopPoll();
                if (K.toast) K.toast(`${srv.label} is connected.`);
                onReload();
              } else if (hit && hit.login_error) {
                stopPoll();
                btn.disabled = false;
                btn.textContent = origLabel;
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
        btn.textContent = origLabel;
        if (K.toast) K.toast(e.message || `Could not start sign-in for ${srv.label}.`, "bad");
      }
    };

    const disconnect = async (srv, btn) => {
      btn.disabled = true;
      btn.textContent = "Disconnecting...";
      try {
        const scope = srv.auth_source === "agency" ? "agency" : "brand";
        await UI.api("/api/desk/mcp/disconnect", { method: "POST", body: { server: srv.id, scope } });
        if (K.toast) K.toast(`Signed out of ${srv.label}.`);
        onReload();
      } catch (e) {
        btn.disabled = false;
        btn.textContent = "Disconnect";
        if (K.toast) K.toast(e.message || `Could not disconnect ${srv.label}.`, "bad");
      }
    };

    const showTools = async (srv) => {
      drawerSlot.replaceChildren(h("div", { class: "cn-drawer" }, h("p", { class: "cn-help-line" }, `Loading live tools from ${srv.label}...`)));
      try {
        const res = await UI.api("/api/desk/mcp/tools", { method: "POST", body: { server: srv.id } });
        if (!res.ok) throw new Error(res.error || "Could not list tools");
        const list = (res.tools_detail && res.tools_detail.length)
          ? res.tools_detail
          : (res.tools || []).map((name) => ({ name, description: "" }));
        const closeBtn = h("button", { class: "btn line sm", type: "button", onClick: () => drawerSlot.replaceChildren() }, "Close");
        drawerSlot.replaceChildren(
          h("div", { class: "cn-drawer" },
            h("div", { class: "cn-drawer-head" },
              h("b", null, `${srv.label} tools (${list.length})`),
              closeBtn),
            h("ul", { class: "cn-tools-list" },
              ...list.slice(0, 60).map((t) => h("li", null, h("code", null, t.name), t.description ? h("small", null, t.description) : null))))
        );
      } catch (e) {
        drawerSlot.replaceChildren();
        if (K.toast) K.toast(e.message || `Could not list tools for ${srv.label}.`, "bad");
      }
    };

    const openEdit = (srv) => {
      drawerSlot.replaceChildren(buildCustomMcpPanel(mcp, catalog, srv, onReload, () => drawerSlot.replaceChildren()));
    };

    const tiles = mcp.servers.map((s) => {
      const statusCls = s.ready ? "connected" : (s.connected ? "partial" : "off");
      const actions = [];
      if (s.auth === "oauth2") {
        if (s.connected) {
          if (s.supports_write && !s.has_write_scope) {
            const upBtn = h("button", { class: "btn primary sm", type: "button", title: "Reconnect with write permission so you can pause, restart, and publish ads" }, "Enable Act");
            upBtn.addEventListener("click", () => startConnect(s, upBtn, { allow_writes: true, scope: s.auth_source === "agency" ? "agency" : "brand" }));
            actions.push(upBtn);
          }
          const tBtn = h("button", { class: "btn line sm", type: "button" }, "Tools");
          tBtn.addEventListener("click", () => showTools(s));
          actions.push(tBtn);
          const dBtn = h("button", { class: "btn line sm", type: "button" }, "Disconnect");
          dBtn.addEventListener("click", () => disconnect(s, dBtn));
          actions.push(dBtn);
        } else {
          const cBtn = h("button", { class: "btn primary sm", type: "button" }, "Connect");
          cBtn.addEventListener("click", () => startConnect(s, cBtn));
          actions.push(cBtn);
        }
      } else {
        if (s.connected) {
          const tBtn = h("button", { class: "btn line sm", type: "button" }, "Tools");
          tBtn.addEventListener("click", () => showTools(s));
          actions.push(tBtn);
        }
      }
      const eBtn = h("button", { class: "btn line sm", type: "button" }, "Edit");
      eBtn.addEventListener("click", () => openEdit(s));
      actions.push(eBtn);

      const tip = `${s.url || ""}${s.note ? " | " + s.note : ""}`.trim();
      return h("li", { class: `cn-tile cn-mcp-tile is-${statusCls}` },
        h("span", { class: "cn-dot", "aria-hidden": "true" }),
        h("div", { class: "cn-name" }, h("b", null, s.label || s.id), h("small", null, mcpSubtitle(s, mode))),
        K.help(tip || s.label || s.id),
        h("div", { class: "cn-actions" }, ...actions));
    });

    const btnDirect = h("button", {
      class: `cn-mode-btn${mode === "direct" ? " is-on" : ""}`, type: "button",
      onClick: () => switchMode("direct")
    }, "Direct Python MCP (Default)");
    const btnClaude = h("button", {
      class: `cn-mode-btn${mode === "claude" ? " is-on" : ""}`, type: "button",
      onClick: () => switchMode("claude")
    }, "Claude CLI Fallback");

    const openAgencyDrawer = () => {
      drawerSlot.replaceChildren(buildAgencyPanel(el, mcp, startConnect, onReload, () => drawerSlot.replaceChildren()));
    };
    const openPasteDrawer = () => {
      drawerSlot.replaceChildren(buildCustomMcpPanel(mcp, catalog, null, onReload, () => drawerSlot.replaceChildren()));
    };

    const addBtn = h("button", {
      class: "btn primary sm", type: "button",
      onClick: openPasteDrawer
    }, "+ Add or paste MCP");

    const agencyBtn = mcp.agency_available
      ? h("button", {
          class: "btn line sm", type: "button",
          onClick: openAgencyDrawer
        }, "Agency multi-brand setup")
      : null;

    const autoPanel = sessionStorage.getItem("aib_cn_panel");
    if (autoPanel === "agency" && mcp.agency_available) {
      sessionStorage.removeItem("aib_cn_panel");
      openAgencyDrawer();
    } else if (autoPanel === "paste") {
      sessionStorage.removeItem("aib_cn_panel");
      openPasteDrawer();
    }

    const quickSteps = h("ol", { class: "cn-steps" },
      h("li", null,
        h("span", { class: "cn-step-num", "aria-hidden": "true" }, "1"),
        h("div", { class: "cn-step-copy" }, h("b", null, "Connect in 1 click"), h("small", null, "Click Connect on Meta Ads or Shopify below and approve in your browser tab."))),
      h("li", null,
        h("span", { class: "cn-step-num", "aria-hidden": "true" }, "2"),
        h("div", { class: "cn-step-copy" }, h("b", null, "Paste any extra MCP"), h("small", null, "Click + Add or paste MCP to add Stripe, GA4, HubSpot, or any custom URL or JSON."))),
      h("li", null,
        h("span", { class: "cn-step-num", "aria-hidden": "true" }, "3"),
        h("div", { class: "cn-step-copy" }, h("b", null, "Agency multi-brand"), h("small", null, "Click Agency multi-brand setup to sign in once, split ad accounts into brands, and import safely.")))
    );

    return h("section", { class: "cn-group cn-mcp-box" },
      h("div", { class: "cn-mcp-head" },
        h("div", null,
          h("h3", null, `Direct MCP connections (${readyCount} of ${mcp.servers.length} ready)`),
          h("p", { class: "cn-mcp-note" }, modeNote)),
        h("div", { class: "cn-mcp-tools" },
          addBtn,
          ...(agencyBtn ? [agencyBtn] : []),
          h("div", { class: "cn-mode", role: "group", "aria-label": "MCP runner mode" }, btnDirect, btnClaude))),
      quickSteps,
      drawerSlot,
      h("ul", { class: "cn-list cn-mcp-list" }, ...tiles));
  }

  async function render(el) {
    stopPoll();
    stopImportPoll();
    K.pageInfo("Keys and sign-in tokens stay on this computer, in the brand's own folder (or shared agency vault). They are never shown again.");
    K.skeleton(el, "dashboard");
    let d, mcp = null, catalog = [];
    try {
      const [setupRes, mcpRes, catRes] = await Promise.all([
        UI.api("/api/desk/setup/list", { fresh: true }),
        UI.api("/api/desk/mcp/status", { fresh: true }).catch(() => null),
        UI.api("/api/desk/mcp/catalog").catch(() => null),
      ]);
      d = setupRes;
      mcp = mcpRes;
      catalog = (catRes && Array.isArray(catRes.catalog)) ? catRes.catalog : [];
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
    const mcpSection = renderDirectMcp(el, mcp, catalog, () => render(el));
    const legacyHead = groups.some(Boolean)
      ? h("div", { class: "cn-legacy-head" },
          h("h3", null, "Manual API Keys & Optional Integrations"),
          h("p", null, "Only needed if you prefer manual API keys or want to add Search Console, WhatsApp, Slack, or shipping tokens."))
      : null;
    el.replaceChildren(
      h("p", { class: "cn-count num" }, `${on} of ${flows.length} manual integrations configured`),
      h("div", { class: "cn-wrap" }, ...[mcpSection, legacyHead, ...groups].filter(Boolean)));
    if (off) off();
    off = K.setup.on(() => { if (el.isConnected) render(el); });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "connections", label: "Connections", icon: ICON, render,
    keywords: "connections keys tokens oauth mcp direct custom paste agency brands import set up connect meta shopify klaviyo firecrawl apify stripe google ads ga4 hubspot slack notion env" });
})();
