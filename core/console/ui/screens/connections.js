/* Settings > Connections: progressive disclosure, 1-click Direct Python MCP default.
   Shows one clear next step at the top, active/core connections cleanly below with a single action
   per tile, and tucks optional MCPs, manual API keys, and engine overrides into disclosures.
   All backend endpoints and features remain 100% intact (core/console/mcp_routes.py).
   Names only; no secret or token value ever reaches the page.
   Styles: screens/connections.css (prefix cn-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  const { h } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 7V4M15 7V4M7 7h10v4a5 5 0 0 1-10 0z"/><path d="M12 16v4"/></svg>';
  const GROUPS = ["Ads", "Store", "Search", "Messages", "AI"];
  const CORE_MCP_IDS = new Set(["meta", "shopify"]);
  const WORD = { connected: "Connected", broken: "Check failed", partial: "Half done", off: "Not connected" };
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
    if (mode === "claude") return s.connected ? "Signed in, paused while Claude fallback is on" : "Paused while Claude fallback is on";
    if (s.ready) {
      const srcTag = s.auth_source === "agency" ? "Agency sign-in, " : "";
      if (s.auth === "oauth2") {
        const writeTag = s.supports_write ? (s.has_write_scope ? "pause and publish ready, " : "read only, ") : "";
        return `${srcTag}${writeTag}zero AI cost`;
      }
      if (s.auth === "bearer") {
        const keyInfo = s.auth_source === "env" && s.env_key ? `${s.env_key}, ` : "key saved, ";
        return `${srcTag}${keyInfo}zero AI cost`;
      }
      return `${srcTag}connected directly, zero AI cost`;
    }
    if (s.auth === "oauth2") return s.url ? "1-click browser sign-in, zero AI cost" : "Add server URL to connect";
    if (s.env_key) return `Paste API key or set ${s.env_key}`;
    return "Finish quick setup";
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
    const box = h("div", { class: "cn-drawer" });

    const renderBody = () => {
      const btnClose = h("button", { class: "btn line sm", type: "button", onClick: onClose }, "Close");

      if (!editTarget) {
        // Default fast path: 1-step paste URL or JSON, with presets and manual form tucked below
        const ta = h("textarea", {
          class: "cn-textarea",
          rows: 4,
          placeholder: 'Paste any remote MCP URL (e.g. https://mcp.stripe.com) or a mcpServers JSON block'
        });
        const scopeSel = h("select", { class: "cn-input" },
          h("option", { value: "brand" }, "This brand only (Recommended)"),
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

        const manualBox = buildManualForm(mcp, catalog, null, onDone);
        // a pick from a list is a dropdown, not a row of pills (PRD 26)
        let presetChips = null;
        if (catalog.length) {
          const presetSel = h("select", { class: "cn-input", "aria-label": "Pick a popular server" },
            h("option", { value: "" }, "Pick a popular server..."),
            ...catalog.map((p, i) => h("option", { value: String(i), title: p.note || p.label }, p.label.replace(" MCP", ""))));
          presetSel.addEventListener("change", () => {
            const p = catalog[+presetSel.value];
            if (!presetSel.value || !p) return;
            manualBox.fillPreset(p);
            manualDisclosure.open = true;
            manualBox.focusUrl();
          });
          presetChips = h("div", { class: "cn-presets" }, h("span", { class: "cn-preset-lbl" }, "Or start from a popular server:"), presetSel);
        }

        const manualDisclosure = K.disclose({
          summary: "Configure manually (URL, auth type, API key, headers)",
          hint: "Only needed if you want to set a custom ID, Bearer token, or HTTP headers.",
          open: false,
          body: manualBox.el,
        });

        box.replaceChildren(
          h("div", { class: "cn-drawer-head" },
            h("div", null,
              h("b", null, "Add or paste any MCP server", K.help("Paste a remote MCP URL or a Claude / Cursor JSON block. Secrets stay local in .mcp_oauth."))),
            btnClose),
          ta,
          h("div", { class: "cn-form-foot" },
            h("label", { class: "cn-inline-field" }, h("span", null, "Save for"), scopeSel),
            submitBtn),
          ...(presetChips ? [presetChips] : []),
          manualDisclosure
        );
        return;
      }

      // Edit mode for an existing server
      const manualBox = buildManualForm(mcp, catalog, editTarget, onDone);
      box.replaceChildren(
        h("div", { class: "cn-drawer-head" },
          h("div", null,
            h("b", null, `Edit ${editTarget.label || editTarget.id}`, K.help("Update the server URL or key, or reset it to the default."))),
          btnClose),
        manualBox.el
      );
    };

    renderBody();
    return box;
  }

  function buildManualForm(mcp, catalog, editTarget, onDone) {
    const idIn = h("input", { class: "cn-input", placeholder: "e.g. stripe, google_ads", value: editTarget ? editTarget.id : "", disabled: Boolean(editTarget) });
    const labelIn = h("input", { class: "cn-input", placeholder: "e.g. Stripe MCP", value: editTarget ? (editTarget.label || "") : "" });
    const urlIn = h("input", { class: "cn-input", placeholder: "https://mcp.example.com/mcp", value: editTarget ? (editTarget.url || "") : "" });
    const authIn = h("select", { class: "cn-input" },
      h("option", { value: "oauth2" }, "OAuth 2.1 (1-click sign-in, recommended)"),
      h("option", { value: "bearer" }, "API Key / Bearer token"),
      h("option", { value: "none" }, "Open / custom headers only")
    );
    authIn.value = editTarget ? (editTarget.auth || "oauth2") : "oauth2";
    const groupIn = h("select", { class: "cn-input" },
      ...["Ads", "Store", "Search", "Messages", "AI", "Custom"].map((g) => h("option", { value: g }, g))
    );
    groupIn.value = editTarget ? (editTarget.group || "Custom") : "Custom";
    const tokenIn = h("input", { class: "cn-input", type: "password", placeholder: "Paste API key or Bearer token (stored in .mcp_oauth)" });
    const clientIdIn = h("input", { class: "cn-input", placeholder: "Optional public OAuth Client ID (e.g. Meta App ID for PKCE)", value: editTarget ? (editTarget.client_id || "") : "" });
    const envIn = h("input", { class: "cn-input", placeholder: "e.g. STRIPE_API_KEY", value: editTarget ? (editTarget.env_key || "") : "" });
    const hdrIn = h("textarea", { class: "cn-textarea cn-textarea-sm", rows: 2, placeholder: "X-API-Key: your-key (one per line)" });
    const scopeSel = h("select", { class: "cn-input" },
      h("option", { value: "brand" }, "This brand only (Recommended)"),
      ...(mcp.agency_available ? [h("option", { value: "agency" }, "All agency brands")] : [])
    );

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
          client_id: clientIdIn.value.trim(),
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

    const showKeyFirst = editTarget && editTarget.auth === "bearer";
    const showClientIdFirst = editTarget && editTarget.id === "meta";
    const callbackHint = `${window.location.origin}/oauth/mcp/callback`;
    const advFields = K.disclose({
      summary: "More options (group, OAuth Client ID, .env variable, custom headers)",
      open: false,
      body: h("div", { class: "cn-form-grid" },
        h("label", { class: "cn-field" }, h("span", null, "Server ID"), idIn),
        h("label", { class: "cn-field" }, h("span", null, "Group"), groupIn),
        ...(showClientIdFirst ? [] : [h("label", { class: "cn-field cn-span-2" }, h("span", null, "OAuth Client ID (optional, for servers without open DCR)"), clientIdIn)]),
        h("label", { class: "cn-field" }, h("span", null, ".env variable name (optional)"), envIn),
        ...(showKeyFirst ? [] : [h("label", { class: "cn-field" }, h("span", null, "API key / Bearer token (optional)"), tokenIn)]),
        h("label", { class: "cn-field cn-span-2" }, h("span", null, "Custom headers (optional)"), hdrIn)
      ),
    });

    const el = h("div", { class: "cn-manual-form" },
      h("div", { class: "cn-form-grid" },
        h("label", { class: "cn-field" }, h("span", null, "Display name"), labelIn),
        h("label", { class: "cn-field" }, h("span", null, "Sign-in method"), authIn),
        h("label", { class: "cn-field cn-span-2" }, h("span", null, "Remote MCP URL"), urlIn),
        ...(showClientIdFirst ? [h("label", { class: "cn-field cn-span-2" },
          h("span", null, `Meta Developer App ID (OAuth Client ID — whitelist ${callbackHint} in Facebook Login)`),
          clientIdIn)] : []),
        ...(showKeyFirst ? [h("label", { class: "cn-field cn-span-2" }, h("span", null, "API key / Bearer token"), tokenIn)] : [])
      ),
      advFields,
      h("div", { class: "cn-form-foot" },
        h("label", { class: "cn-inline-field" }, h("span", null, "Save for"), scopeSel),
        h("div", { class: "cn-btn-row" }, ...footBtns))
    );

    return {
      el,
      fillPreset(p) {
        idIn.value = p.id || "";
        labelIn.value = p.label || "";
        urlIn.value = p.url || "";
        authIn.value = p.auth || "oauth2";
        groupIn.value = p.group || "Custom";
        envIn.value = p.env_key || "";
      },
      focusUrl() { setTimeout(() => urlIn.focus(), 40); },
    };
  }

  function buildAgencyPanel(el, mcp, startConnectFn, onReload, onClose) {
    const box = h("div", { class: "cn-drawer cn-agency-box" });
    let discovered = null;
    let importJob = null;

    const metaSrv = (mcp.servers || []).find((s) => s.id === "meta");
    const shopSrv = (mcp.servers || []).find((s) => s.id === "shopify");
    const hasAgencyAuth = Boolean((metaSrv && metaSrv.agency_connected) || (shopSrv && shopSrv.agency_connected));
    let agStep = hasAgencyAuth ? 2 : 1;

    const pollImport = () => {
      stopImportPoll();
      importPollTimer = setInterval(async () => {
        if (!el.isConnected) { stopImportPoll(); return; }
        try {
          importJob = await UI.api("/api/desk/mcp/agency/import_status", { fresh: true });
          renderPanel();
          if (!importJob || importJob.state !== "running") stopImportPoll();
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
        } else {
          agStep = 3;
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

      const stepper = h("div", { class: "cn-ag-steps", role: "tablist" },
        ...[
          [1, "1. Sign in once"],
          [2, "2. Find accounts"],
          [3, "3. Create & import"],
        ].map(([n, lbl]) => h("button", {
          type: "button",
          class: `cn-ag-step${agStep === n ? " is-on" : ""}${agStep > n ? " is-done" : ""}`,
          onClick: () => { if (n <= 2 || (discovered && discovered.suggestions && discovered.suggestions.length)) { agStep = n; renderPanel(); } },
        }, lbl)));

      const children = [
        h("div", { class: "cn-drawer-head" },
          h("div", null,
            h("b", null, "Agency multi-brand setup", K.help("Sign in once, find every ad account and store, and set up separate brands within rate limits."))),
          btnClose),
        stepper
      ];

      if (agStep === 1) {
        const metaBtn = h("button", { class: "btn primary sm", type: "button" },
          metaSrv && metaSrv.agency_connected ? "Reconnect Meta Business" : "Connect Meta Business (Recommended)");
        metaBtn.addEventListener("click", () => startConnectFn(
          metaSrv || { id: "meta", label: "Meta Ads MCP" }, metaBtn, { scope: "agency", allow_writes: true }
        ));
        const shopBtn = h("button", { class: "btn line sm", type: "button" },
          shopSrv && shopSrv.agency_connected ? "Reconnect Shopify Agency" : "Also connect Shopify (optional)");
        shopBtn.addEventListener("click", () => startConnectFn(
          shopSrv || { id: "shopify", label: "Shopify MCP" }, shopBtn, { scope: "agency", allow_writes: false }
        ));
        const nextBtn = h("button", { class: "btn line sm", type: "button", onClick: () => { agStep = 2; renderPanel(); } }, "Next: Find accounts ->");

        children.push(
          h("div", { class: "cn-ag-stage" },
            h("p", { class: "cn-help-line" }, hasAgencyAuth
              ? "Agency sign-in is active. Continue to Step 2 to scan all accessible ad accounts and stores."
              : "Start by signing in with your agency Meta Business account. We request read and publish access once."),
            h("div", { class: "cn-btn-row" }, metaBtn, shopBtn, hasAgencyAuth ? nextBtn : null))
        );
      } else if (agStep === 2) {
        const scanBtn = h("button", { class: "btn primary sm", type: "button" }, "Discover all accounts & stores");
        scanBtn.addEventListener("click", () => runDiscover(scanBtn));
        const backBtn = h("button", { class: "btn line sm", type: "button", onClick: () => { agStep = 1; renderPanel(); } }, "Back to sign-in");

        children.push(
          h("div", { class: "cn-ag-stage" },
            h("p", { class: "cn-help-line" }, "Click once to list every Meta ad account and Shopify store attached to your sign-in."),
            h("div", { class: "cn-btn-row" }, scanBtn, backBtn))
        );
      } else if (agStep === 3 && discovered && Array.isArray(discovered.suggestions) && discovered.suggestions.length) {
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
        const provBtn = h("button", { class: "btn primary sm", type: "button" }, "Create brands & start safe import");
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
            provBtn.textContent = "Create brands & start safe import";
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

  function buildMetaPastePanel(onDone, onClose) {
    const box = h("div", { class: "cn-drawer" });
    const btnClose = h("button", { class: "btn line sm", type: "button", onClick: onClose }, "Close");
    const promptPre = h("textarea", { class: "cn-textarea cn-textarea-sm", rows: 5, readonly: true, value: "Loading minimal prompt for missing Meta days..." });
    const copyBtn = h("button", { class: "btn line sm", type: "button" }, "Copy prompt");
    const pasteIn = h("textarea", {
      class: "cn-textarea",
      rows: 5,
      placeholder: 'Paste Claude\'s raw JSON reply here (e.g. {"account_daily": {...}, "campaign_daily": {...}} or {"ad_entities": [...]})'
    });
    const importBtn = h("button", { class: "btn primary sm", type: "button" }, "Import & update spend");
    const statusLine = h("p", { class: "cn-help-line" }, "Zero Claude CLI tokens: pulls only the missing days (account + campaign KPIs) and updates the warehouse in place.");

    UI.api("/api/desk/mcp/meta/paste_prompt", { fresh: true }).then((res) => {
      promptPre.value = res.prompt || "";
      if (res.window && res.window.length === 2) {
        statusLine.textContent = `Missing window: ${res.window[0]} to ${res.window[1]} (${res.calls || 2} minimal calls — no ad-level bloat).`;
      }
    }).catch((e) => {
      promptPre.value = "";
      statusLine.textContent = e.message || "Could not build Meta prompt (check meta.account_id in connections.yaml).";
    });

    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(promptPre.value || "");
        copyBtn.textContent = "Copied!";
        if (K.toast) K.toast("Minimal Meta prompt copied — paste into Claude.");
        setTimeout(() => { copyBtn.textContent = "Copy prompt"; }, 1800);
      } catch (_) {
        promptPre.select();
        document.execCommand("copy");
        if (K.toast) K.toast("Prompt selected & copied.");
      }
    });

    importBtn.addEventListener("click", async () => {
      const text = pasteIn.value.trim();
      if (!text) { if (K.toast) K.toast("Paste Claude's JSON response first.", "bad"); return; }
      importBtn.disabled = true;
      importBtn.textContent = "Importing...";
      try {
        const res = await UI.api("/api/desk/mcp/meta/paste_ingest", { method: "POST", body: { text } });
        const days = (res.past_days || []).length;
        const msg = `Imported ${days} past day(s)${res.today_saved ? " + today live" : ""}${res.meta_latest ? ` (Meta fresh to ${res.meta_latest})` : ""}.`;
        if (K.toast) K.toast(msg);
        pasteIn.value = "";
        onDone();
      } catch (e) {
        importBtn.disabled = false;
        importBtn.textContent = "Import & update spend";
        if (K.toast) K.toast(e.message || "Could not import pasted Meta JSON.", "bad");
      }
    });

    box.replaceChildren(
      h("div", { class: "cn-drawer-head" },
        h("div", null,
          h("b", null, "Fallback: Paste Meta spend from Claude"),
          statusLine),
        btnClose),
      h("label", { class: "cn-field" },
        h("span", null, "1. Copy this minimal prompt into Claude (only missing days, zero fluff)"),
        promptPre),
      h("div", { class: "cn-form-foot" }, h("span"), copyBtn),
      h("label", { class: "cn-field" },
        h("span", null, "2. Paste Claude's JSON answer here"),
        pasteIn),
      h("div", { class: "cn-form-foot" }, h("span"), importBtn)
    );
    return box;
  }

  function renderDirectMcp(el, mcp, catalog, onReload) {
    if (!mcp || !Array.isArray(mcp.servers) || !mcp.servers.length) return { sections: [] };
    const mode = mcp.mode || "direct";
    const readyCount = mcp.servers.filter((s) => s.connected).length;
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
        const isLocal = /^(127\.0\.0\.1|localhost|\[?::1\]?)$/i.test(window.location.hostname || "");
        const openInSystemBrowser = Boolean(window.pywebview) && isLocal;
        const res = await UI.api("/api/desk/mcp/connect", {
          method: "POST",
          body: { server: srv.id, open_browser: openInSystemBrowser, allow_writes: allowWrites, scope, origin: window.location.origin }
        });
        if (res.error) throw new Error(res.error);
        if (res.authorize_url) {
          if (!openInSystemBrowser) window.open(res.authorize_url, "_blank", "noopener,noreferrer");
          btn.textContent = "Waiting for sign-in...";
          if (K.toast) K.toast(`Finish signing in to ${srv.label} in your browser.`);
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
        const msg = e.message || `Could not start sign-in for ${srv.label}.`;
        if (K.toast) K.toast(msg, "bad");
        if (/client id|dynamic registration/i.test(msg)) openEdit(srv);
      }
    };

    const disconnect = async (srv) => {
      try {
        const scope = srv.auth_source === "agency" ? "agency" : "brand";
        await UI.api("/api/desk/mcp/disconnect", { method: "POST", body: { server: srv.id, scope } });
        if (K.toast) K.toast(`Signed out of ${srv.label}.`);
        onReload();
      } catch (e) {
        if (K.toast) K.toast(e.message || `Could not disconnect ${srv.label}.`, "bad");
      }
    };

    const showTools = async (srv) => {
      drawerSlot.replaceChildren(h("div", { class: "cn-drawer" }, h("p", { class: "cn-help-line" }, `Loading live tools from ${srv.label}...`)));
      drawerSlot.scrollIntoView({ behavior: "smooth", block: "nearest" });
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
      drawerSlot.scrollIntoView({ behavior: "smooth", block: "nearest" });
    };
    const openAgencyDrawer = () => {
      drawerSlot.replaceChildren(buildAgencyPanel(el, mcp, startConnect, onReload, () => drawerSlot.replaceChildren()));
      drawerSlot.scrollIntoView({ behavior: "smooth", block: "nearest" });
    };
    const openPasteDrawer = () => {
      drawerSlot.replaceChildren(buildCustomMcpPanel(mcp, catalog, null, onReload, () => drawerSlot.replaceChildren()));
      drawerSlot.scrollIntoView({ behavior: "smooth", block: "nearest" });
    };
    const openMetaPasteDrawer = () => {
      drawerSlot.replaceChildren(buildMetaPastePanel(onReload, () => drawerSlot.replaceChildren()));
      drawerSlot.scrollIntoView({ behavior: "smooth", block: "nearest" });
    };

    const autoPanel = sessionStorage.getItem("aib_cn_panel");
    if (autoPanel === "agency" && mcp.agency_available) {
      sessionStorage.removeItem("aib_cn_panel");
      openAgencyDrawer();
    } else if (autoPanel === "paste") {
      sessionStorage.removeItem("aib_cn_panel");
      openPasteDrawer();
    }

    // Build ONE focused next-step spotlight at the top (lazy-user mode: 1 clear button)
    const metaSrv = mcp.servers.find((s) => s.id === "meta");
    const shopSrv = mcp.servers.find((s) => s.id === "shopify");
    const otherMenu = K.menuBtn({
      label: "Other options",
      size: "md",
      items: [
        mcp.agency_available ? {
          label: "Agency multi-brand setup",
          hint: "Sign in once and auto-create all client brands",
          onClick: openAgencyDrawer,
        } : null,
        {
          label: "Fallback: Paste Meta spend from Claude",
          hint: "Copy minimal prompt for missing days, paste JSON — zero CLI tokens",
          onClick: openMetaPasteDrawer,
        },
        {
          label: "Paste custom MCP URL or JSON",
          hint: "Add Stripe, GA4, HubSpot, Notion, or any remote MCP",
          onClick: openPasteDrawer,
        },
      ],
    });

    let heroCard;
    if (metaSrv && !metaSrv.connected) {
      const cta = h("button", { type: "button", class: "btn primary" }, "Connect Meta Ads (Recommended)");
      cta.addEventListener("click", () => startConnect(metaSrv, cta));
      heroCard = K.nextStep({
        kicker: "Step 1 of 2",
        title: "Connect Meta Ads in 1 click",
        hint: "Sign in once in your browser. Zero API keys, zero AI token cost. Pause, restart, and publish ads directly.",
        action: cta,
        secondary: otherMenu,
      });
    } else if (shopSrv && !shopSrv.connected) {
      const cta = h("button", { type: "button", class: "btn primary" }, "Connect Shopify Store (Recommended)");
      cta.addEventListener("click", () => startConnect(shopSrv, cta));
      heroCard = K.nextStep({
        kicker: "Step 2 of 2",
        title: "Connect Shopify in 1 click",
        hint: "Meta Ads is ready. Connect your store next so every campaign is measured on real orders and profit.",
        action: cta,
        secondary: otherMenu,
      });
    } else {
      heroCard = K.nextStep({
        done: true,
        kicker: `${readyCount} of ${mcp.servers.length} connected`,
        title: "Core connections are live",
        hint: "Syncs and ad actions talk directly to each MCP server with zero AI token cost.",
        action: { label: "+ Add or paste MCP", onClick: openPasteDrawer },
        secondary: mcp.agency_available ? { label: "Agency multi-brand setup", onClick: openAgencyDrawer } : null,
      });
    }

    // Build clean single-action tiles (no 4-button clutter!)
    const buildTile = (s) => {
      const statusCls = s.ready ? "connected" : (s.connected ? "partial" : "off");
      let actionEl;
      if (s.connected) {
        const items = [];
        if (s.auth === "oauth2" && s.supports_write && !s.has_write_scope) {
          items.push({
            label: "Enable pause & publish",
            hint: "Upgrade sign-in so you can manage ads directly",
            onClick: () => startConnect(s, actionEl, { allow_writes: true, scope: s.auth_source === "agency" ? "agency" : "brand" }),
          });
        }
        items.push({ label: "Inspect live tools", hint: "See every tool this server exposes", onClick: () => showTools(s) });
        items.push({ label: "Edit server settings", hint: "Change URL, key, or custom headers", onClick: () => openEdit(s) });
        if (s.auth === "oauth2") {
          items.push({ label: "Disconnect", hint: "Remove saved sign-in token", danger: true, onClick: () => disconnect(s) });
        }
        actionEl = K.menuBtn({ label: "Manage", items });
      } else if (s.auth === "oauth2" && s.url) {
        // one primary (Connect); settings sit behind the row's ⋯ menu (PRD 26)
        const cBtn = h("button", { class: "btn primary sm", type: "button" }, "Connect");
        cBtn.addEventListener("click", () => startConnect(s, cBtn));
        actionEl = h("div", { class: "cn-btn-row" }, cBtn,
          K.rowMenu([{ label: "Edit server settings", hint: "Configure URL or OAuth Client ID", onClick: () => openEdit(s) }], `More for ${s.label || s.id}`));
      } else {
        const eBtn = h("button", { class: "btn line sm", type: "button" }, "Set up");
        eBtn.addEventListener("click", () => openEdit(s));
        actionEl = eBtn;
      }

      const tip = `${s.url || ""}${s.note ? " | " + s.note : ""}`.trim();
      return h("li", { class: `cn-tile cn-mcp-tile is-${statusCls}` },
        h("span", { class: "cn-dot", "aria-hidden": "true" }),
        h("div", { class: "cn-name" }, h("b", null, s.label || s.id), h("small", null, mcpSubtitle(s, mode))),
        K.help(tip || s.label || s.id),
        h("div", { class: "cn-actions" }, actionEl));
    };

    const primaryServers = mcp.servers.filter((s) => s.connected || CORE_MCP_IDS.has(s.id));
    const extraServers = mcp.servers.filter((s) => !s.connected && !CORE_MCP_IDS.has(s.id));

    const activeSection = h("section", { class: "cn-section" },
      h("div", { class: "cn-sec-head" },
        h("h3", null, "Your connections"),
        h("span", { class: "cn-count num" }, `${readyCount} connected`)),
      h("ul", { class: "cn-list cn-mcp-list" }, ...primaryServers.map(buildTile)));

    const extraDisclosure = extraServers.length
      ? K.disclose({
          summary: "More MCP servers",
          hint: "Connect email, web scraping, or paste any custom remote MCP server.",
          meta: `${extraServers.length} available`,
          open: false,
          // "+ Add or paste MCP" lives once, on the next-step card at the top (PRD 26: no duplicate buttons)
          body: [
            h("ul", { class: "cn-list cn-mcp-list" }, ...extraServers.map(buildTile)),
          ],
        })
      : null;

    const engineSel = h("select", { class: "cn-input cn-engine-sel", "aria-label": "MCP runner mode" },
      h("option", { value: "direct", selected: mode === "direct" || null }, "Direct Python MCP (Recommended, zero AI cost)"),
      h("option", { value: "claude", selected: mode === "claude" || null }, "Claude CLI Fallback (uses Claude plan)")
    );
    engineSel.addEventListener("change", () => switchMode(engineSel.value));

    const engineDisclosure = K.disclose({
      summary: "Connection engine",
      hint: "Direct Python MCP talks straight to each server with zero AI tokens. Only switch if you need Claude CLI fallback.",
      meta: mode === "direct" ? "Direct Python (Recommended)" : "Claude CLI Fallback",
      open: false,
      body: h("label", { class: "cn-field cn-engine-field" }, h("span", null, "Active runner"), engineSel),
    });

    return {
      sections: [heroCard, drawerSlot, activeSection, extraDisclosure].filter(Boolean),
      engineDisclosure,
    };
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
      return h("section", { class: "cn-group" }, h("h4", null, g), h("ul", { class: "cn-list" }, ...list.map(tile)));
    }).filter(Boolean);

    const mcpView = renderDirectMcp(el, mcp, catalog, () => render(el));

    const manualDisclosure = groups.length
      ? K.disclose({
          summary: "Manual API keys & optional integrations",
          hint: "Google Search Console, GA4, WhatsApp, Slack, shipping, or manual API tokens.",
          meta: `${on} of ${flows.length} configured`,
          open: false,
          body: h("div", { class: "cn-legacy-grid" }, ...groups),
        })
      : null;

    el.replaceChildren(
      h("div", { class: "cn-wrap" },
        ...mcpView.sections,
        manualDisclosure,
        mcpView.engineDisclosure
      )
    );
    if (off) off();
    off = K.setup.on(() => { if (el.isConnected) render(el); });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "connections", label: "Connections", icon: ICON, render,
    keywords: "connections keys tokens oauth mcp direct custom paste agency brands import set up connect meta shopify klaviyo firecrawl apify stripe google ads ga4 hubspot slack notion env" });
})();
