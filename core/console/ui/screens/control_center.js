/* Control Plane (#control-center): Zero-CLI .env Vault, Native MCP Manager, Editable Signal Flow & Health Diagnostics. */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, toast } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="2.2"/><circle cx="15" cy="12" r="2.2"/><circle cx="11" cy="18" r="2.2"/></svg>';

  const S = {
    tab: "flow",
    selectedNodeId: null,
    highlightKey: null,
    health: null,
    env: null,
    mcp: null,
    flow: null,
    oauth: null,
    guardrails: null,
    configs: null,
    audit: null,
    cloud: null,
  };

  async function render(el, ctx) {
    const api = ctx.api || UI.api;
    const paramTab = (ctx.params && ctx.params[0]) || null;
    if (paramTab && ["flow", "env", "mcp", "cloud", "guardrails", "sync", "audit"].includes(paramTab)) S.tab = paramTab;
    if (ctx.params && ctx.params[1] && S.tab === "env") S.highlightKey = ctx.params[1];

    el.classList.add("cc-shell");
    K.skeleton(el, "dashboard");

    async function ensureTab(tabId, force = false) {
      const jobs = [];
      if (force || !S.health) jobs.push(api("/api/desk/control/health").then((v) => { S.health = v; if (window.AIB_HEALTH_REFRESH) window.AIB_HEALTH_REFRESH(v); }));
      if (tabId === "flow" && (force || !S.flow)) jobs.push(api("/api/desk/control/flow").then((v) => { S.flow = v; }));
      if (tabId === "env" && (force || !S.env)) jobs.push(api("/api/desk/control/env").then((v) => { S.env = v; }));
      if (tabId === "env" && (force || !S.oauth)) jobs.push(api("/api/desk/control/oauth/status").catch(() => ({ providers: [] })).then((v) => { S.oauth = v; }));
      if (tabId === "mcp" && (force || !S.mcp)) jobs.push(api("/api/desk/control/mcp").then((v) => { S.mcp = v; }));
      if (tabId === "cloud" && (force || !S.cloud)) jobs.push(api("/api/desk/control/cloud").catch(() => null).then((v) => { S.cloud = v; }));
      if (tabId === "guardrails" && (force || !S.guardrails)) jobs.push(api("/api/desk/control/guardrails").catch(() => ({ guardrails: {} })).then((v) => { S.guardrails = v; }));
      if (tabId === "guardrails" && (force || !S.configs)) jobs.push(api("/api/desk/control/configs").catch(() => ({ configs: [] })).then((v) => { S.configs = v; }));
      if (tabId === "audit" && (force || !S.audit)) jobs.push(api("/api/desk/control/audit?limit=40").catch(() => ({ entries: [] })).then((v) => { S.audit = v; }));
      if (jobs.length) await Promise.all(jobs);
    }

    async function loadAll() {
      await ensureTab(S.tab, true);
      draw();
    }

    async function runSync(mode, btn) {
      if (btn) { btn.disabled = true; btn.dataset.old = btn.textContent; btn.textContent = "Running…"; }
      try {
        const res = await api("/api/desk/control/sync", { method: "POST", body: { mode } });
        toast(res.message || `Sync (${mode}) triggered.`, res.ok === false ? "warn" : "ok", { ms: 5000 });
        await loadAll();
      } catch (e) {
        toast(e.message || "Sync failed", "err");
      } finally {
        if (btn && btn.isConnected) { btn.disabled = false; btn.textContent = btn.dataset.old || "Sync"; }
      }
    }

    function openAddKeyModal() {
      let kIn, vIn;
      UI.modal({
        title: "Add custom .env variable",
        body(b) {
          kIn = h("input", { class: "field", type: "text", placeholder: "e.g. KLAVIYO_API_KEY", autocomplete: "off" });
          vIn = h("input", { class: "field", type: "password", placeholder: "Paste secret or value", autocomplete: "new-password" });
          b.append(
            h("div", { class: "cc-field", style: { marginBottom: "10px" } }, h("label", null, "Variable name (UPPER_SNAKE_CASE)"), kIn),
            h("div", { class: "cc-field" }, h("label", null, "Value (stored privately in this brand's .env)"), vIn)
          );
        },
        actions: [
          { label: "Cancel", kind: "line" },
          {
            label: "Save key",
            kind: "primary",
            onClick: async () => {
              const key = kIn.value.trim().toUpperCase();
              const value = vIn.value.trim();
              if (!key || !value) { toast("Enter both a key name and value.", "warn"); return false; }
              try {
                const r = await api("/api/desk/control/env/save", { method: "POST", body: { key, value } });
                S.env = r.env;
                toast(`Saved ${key} to .env.`, "ok");
                await loadAll();
              } catch (e) {
                toast(e.message, "err");
                return false;
              }
            },
          },
        ],
      });
    }

    function openMcpModal(existing) {
      const s = existing || { id: "", name: "", domain: "custom", transport: "http", url: "", command: "", args: [], enabled: true, env_keys: [], notes: "" };
      let nameIn, idIn, domSel, trSel, urlIn, cmdIn, argsIn, envIn, notesIn, enChk;
      UI.modal({
        title: existing ? `Edit MCP Server · ${s.name}` : "Add Native MCP Server",
        body(b) {
          nameIn = h("input", { class: "field", type: "text", value: s.name || "", placeholder: "e.g. Meta Ads MCP" });
          idIn = h("input", { class: "field", type: "text", value: s.id || "", placeholder: "auto-generated if blank", disabled: existing && !existing.is_template ? true : null });
          domSel = h("select", { class: "field" }, [
            ["meta_ads", "Meta Ads Specialist"],
            ["google_ads", "Google Ads Specialist"],
            ["store_commerce", "Store & Profit Specialist"],
            ["retention_crm", "Retention & CRM Specialist"],
            ["creative_lab", "Creative Studio Specialist"],
            ["custom", "General / Custom"],
          ].map(([v, l]) => h("option", { value: v, selected: s.domain === v || null }, l)));
          trSel = h("select", { class: "field" }, [
            ["http", "HTTP (Streamable MCP)"],
            ["sse", "SSE (Server-Sent Events)"],
            ["stdio", "Local Stdio Command"],
          ].map(([v, l]) => h("option", { value: v, selected: (s.transport || "http") === v || null }, l)));
          urlIn = h("input", { class: "field", type: "text", value: s.url || "", placeholder: "https://mcp.example.com/sse" });
          cmdIn = h("input", { class: "field", type: "text", value: s.command || "", placeholder: "npx or python" });
          argsIn = h("input", { class: "field", type: "text", value: (s.args || []).join(" "), placeholder: "-y @modelcontextprotocol/server-..." });
          envIn = h("input", { class: "field", type: "text", value: (s.env_keys || []).join(", "), placeholder: "META_ACCESS_TOKEN, META_AD_ACCOUNT_ID" });
          notesIn = h("input", { class: "field", type: "text", value: s.notes || "", placeholder: "What this MCP server connects to" });
          enChk = h("input", { type: "checkbox", checked: s.enabled !== false || null });

          const urlRow = h("div", { class: "cc-field" }, h("label", null, "Server URL (HTTP / SSE)"), urlIn);
          const cmdRow = h("div", { class: "cc-field" }, h("label", null, "Executable command (Stdio)"), cmdIn);
          const argRow = h("div", { class: "cc-field" }, h("label", null, "Command arguments"), argsIn);
          const syncVis = () => {
            const isStdio = trSel.value === "stdio";
            urlRow.style.display = isStdio ? "none" : "flex";
            cmdRow.style.display = isStdio ? "flex" : "none";
            argRow.style.display = isStdio ? "flex" : "none";
          };
          trSel.onchange = syncVis;
          syncVis();

          b.append(
            h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px", marginBottom: "10px" } },
              h("div", { class: "cc-field" }, h("label", null, "Server name"), nameIn),
              h("div", { class: "cc-field" }, h("label", null, "Server ID"), idIn),
              h("div", { class: "cc-field" }, h("label", null, "Assigned specialist"), domSel),
              h("div", { class: "cc-field" }, h("label", null, "Transport"), trSel)),
            h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } },
              urlRow, cmdRow, argRow,
              h("div", { class: "cc-field" }, h("label", null, "Linked .env key names (comma separated)"), envIn),
              h("div", { class: "cc-field" }, h("label", null, "Notes"), notesIn),
              h("label", { style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12.5px" } }, enChk, "Enabled for Specialist Agents"))
          );
        },
        actions: [
          { label: "Cancel", kind: "line" },
          {
            label: "Save & Test",
            kind: "primary",
            onClick: async () => {
              try {
                const r = await api("/api/desk/control/mcp/save", {
                  method: "POST",
                  body: {
                    id: idIn.value.trim(),
                    name: nameIn.value.trim(),
                    domain: domSel.value,
                    transport: trSel.value,
                    url: urlIn.value.trim(),
                    command: cmdIn.value.trim(),
                    args: argsIn.value.trim(),
                    env_keys: envIn.value.trim(),
                    notes: notesIn.value.trim(),
                    enabled: enChk.checked,
                  },
                });
                toast(`Saved ${r.server.name} · ${r.probe.detail}`, r.probe.ok ? "ok" : "warn", { ms: 5500 });
                await loadAll();
              } catch (e) {
                toast(e.message, "err");
                return false;
              }
            },
          },
        ],
      });
    }

    function renderFlowTab() {
      const H = S.health || { issues: [], overall: "ok" };
      const F = S.flow || { stages: [] };
      const allNodes = F.stages.flatMap((st) => st.nodes || []);
      if (!S.selectedNodeId && allNodes.length) S.selectedNodeId = allNodes[0].id;
      const selNode = allNodes.find((n) => n.id === S.selectedNodeId) || allNodes[0];

      const issuesBox = H.issues.length
        ? h("section", { class: "cc-issues" },
            h("div", { class: "cc-issues-hd" },
              h("h3", null, h("i", { class: ["cc-dot", H.overall] }), `${H.issues.length} item${H.issues.length > 1 ? "s" : ""} needing attention`),
              h("span", { style: { fontSize: "12px", color: "var(--muted)" } }, "Fix directly in-app — no terminal needed")),
            h("div", { class: "cc-issue-list" }, H.issues.map((it) =>
              h("div", { class: ["cc-issue-row", it.severity] },
                h("div", { class: "cc-issue-main" },
                  h("div", { class: "cc-issue-title" }, h("i", { class: ["cc-dot", it.severity] }), h("span", null, it.title), h("span", { class: "cc-tag" }, it.area)),
                  h("div", { class: "cc-issue-detail" }, it.detail)),
                h("button", {
                  type: "button",
                  class: "btn primary sm",
                  onclick: (e) => {
                    if (it.fix_tab === "env") { S.tab = "env"; S.highlightKey = it.fix_target; ensureTab("env").then(draw); }
                    else if (it.fix_tab === "mcp") { S.tab = "mcp"; ensureTab("mcp").then(draw); }
                    else if (it.fix_target === "vectors") { runSync("vectors", e.currentTarget); }
                    else { runSync("live", e.currentTarget); }
                  },
                }, it.fix_label || "Fix →")))))
        : h("section", { class: "cc-issues" },
            h("div", { class: "cc-issues-hd" },
              h("h3", null, h("i", { class: "cc-dot ok" }), "All systems healthy — zero broken connectors or stale gates"),
              h("button", { type: "button", class: "btn line sm", onclick: (e) => runSync("live", e.currentTarget) }, "Refresh live")));

      const flowGrid = h("div", { class: "cc-flow-grid" }, F.stages.map((st) =>
        h("div", { class: "cc-stage" },
          h("div", { class: "cc-stage-h" }, st.label),
          ...(st.nodes || []).map((nd) =>
            h("button", {
              type: "button",
              class: ["cc-node", nd.id === S.selectedNodeId && "sel"],
              onclick: () => { S.selectedNodeId = nd.id; draw(); },
            },
            h("div", { class: "cc-node-top" },
              h("span", { class: "cc-node-name" }, nd.label),
              h("i", { class: ["cc-dot", nd.status], title: nd.status })),
            h("div", { class: "cc-node-met num" }, nd.metric),
            h("div", { class: "cc-node-sub" }, nd.sub))))));

      let insp = null;
      if (selNode) {
        const cfg = selNode.config || {};
        const schedIn = h("input", { type: "text", value: cfg.schedule || "" });
        const routeIn = h("input", { type: "text", value: cfg.route || "" });
        const enSel = h("select", null,
          h("option", { value: "true", selected: cfg.enabled !== false || null }, "Enabled"),
          h("option", { value: "false", selected: cfg.enabled === false || null }, "Paused"));
        insp = h("div", { class: "cc-inspector" },
          h("div", { class: "cc-field" },
            h("label", null, "Selected flow node"),
            h("div", { style: { fontSize: "14px", fontWeight: "600", padding: "6px 0", display: "flex", alignItems: "center", gap: "8px" } },
              h("i", { class: ["cc-dot", selNode.status] }), selNode.label)),
          h("div", { class: "cc-field" }, h("label", null, "Status"), enSel),
          h("div", { class: "cc-field" }, h("label", null, "Schedule / Trigger"), schedIn),
          h("div", { class: "cc-field" }, h("label", null, "Route / Engine"), routeIn),
          h("div", { class: "cc-actions" },
            h("button", {
              type: "button",
              class: "btn primary sm",
              onclick: async () => {
                try {
                  const r = await api("/api/desk/control/flow/node", {
                    method: "POST",
                    body: { id: selNode.id, enabled: enSel.value === "true", schedule: schedIn.value.trim(), route: routeIn.value.trim() },
                  });
                  S.flow = r.flow;
                  toast(`Updated ${selNode.label} configuration.`, "ok");
                  draw();
                } catch (e) { toast(e.message, "err"); }
              },
            }, "Save node"),
            h("button", {
              type: "button",
              class: "btn line sm",
              onclick: (e) => {
                if (selNode.sync_action === "mcp") { S.tab = "mcp"; ensureTab("mcp").then(draw); }
                else if (selNode.sync_action === "agents") { location.hash = "#agent-os"; }
                else runSync(selNode.sync_action || "live", e.currentTarget);
              },
            }, selNode.sync_action === "mcp" ? "Manage MCPs →" : selNode.sync_action === "agents" ? "Open Agent Command →" : "Sync / Run Now"),
            (cfg.env_keys && cfg.env_keys.length)
              ? h("button", {
                  type: "button",
                  class: "btn text sm",
                  onclick: () => { S.tab = "env"; S.highlightKey = cfg.env_keys[0]; ensureTab("env").then(draw); },
                }, `Edit ${cfg.env_keys[0]} →`)
              : null));
      }

      return h("div", { class: "cc-shell" },
        issuesBox,
        h("section", { class: "cc-flow-wrap" },
          h("div", { class: "cc-card-hd" },
            h("div", null,
              h("h3", null, "Live Signal & Agent Flow Map"),
              h("p", { style: { margin: "2px 0 0", fontSize: "12px", color: "var(--muted)" } }, "Click any node to edit its schedule, route, or API keys — or trigger an immediate sync.")),
            h("div", { class: "cc-actions" },
              h("button", { type: "button", class: "btn line sm", onclick: (e) => runSync("live", e.currentTarget) }, "Sync Live Now"),
              h("button", { type: "button", class: "btn primary sm", onclick: (e) => runSync("agents", e.currentTarget) }, "Run Orchestrator Cycle"))),
          flowGrid,
          insp));
    }

    function openOAuthConnectModal(prov) {
      let tokIn, accIn, ttlIn;
      UI.modal({
        title: `Connect ${prov.name}`,
        body(b) {
          tokIn = h("input", { class: "field", type: "password", placeholder: `Paste ${prov.env_token}` });
          accIn = h("input", { class: "field", type: "text", placeholder: `Optional ${prov.env_account}` });
          ttlIn = h("input", { class: "field", type: "number", value: String(prov.days_until_expiry || 60), min: "1", max: "730" });
          b.append(
            h("p", { style: { margin: "0 0 10px", fontSize: "12.5px", color: "var(--muted)" } },
              "Authorize in provider portal (", h("a", { href: prov.auth_url, target: "_blank", rel: "noopener" }, "open OAuth console ↗"), "), then paste token below to save & track expiry."),
            h("div", { class: "cc-field", style: { marginBottom: "8px" } }, h("label", null, `Token (${prov.env_token})`), tokIn),
            h("div", { class: "cc-field", style: { marginBottom: "8px" } }, h("label", null, `Account / Store (${prov.env_account})`), accIn),
            h("div", { class: "cc-field" }, h("label", null, "Token expiry countdown (days)"), ttlIn)
          );
        },
        actions: [
          { label: "Cancel", kind: "line" },
          {
            label: "Save & Connect",
            kind: "primary",
            onClick: async () => {
              if (!tokIn.value.trim()) { toast("Paste a token first.", "warn"); return false; }
              try {
                const r = await api("/api/desk/control/oauth/connect", {
                  method: "POST",
                  body: { provider: prov.id, token: tokIn.value.trim(), account: accIn.value.trim(), ttl_days: parseInt(ttlIn.value, 10) || 60 },
                });
                toast(`Connected ${prov.name} (expires ${r.expires_at}).`, "ok");
                await loadAll();
              } catch (e) { toast(e.message, "err"); return false; }
            },
          },
        ],
      });
    }

    async function openMcpPlayground(srv) {
      let info;
      try { info = await api("/api/desk/control/mcp/tools", { method: "POST", body: { id: srv.id } }); }
      catch (e) { toast(e.message, "err"); return; }
      const tools = info.tools || [];
      let toolSel, argsIn, outPre;
      UI.modal({
        title: `MCP Tool Playground · ${srv.name}`,
        body(b) {
          toolSel = h("select", { class: "field", style: { width: "100%", maxWidth: "100%" } }, tools.map((t) => h("option", { value: t.name }, t.name)));
          const toolDesc = h("div", { style: { fontSize: "12px", color: "var(--muted)", marginBottom: "8px" } }, (tools[0] && tools[0].description) || "");
          argsIn = h("textarea", { class: "field", rows: "3" }, JSON.stringify((tools[0] && tools[0].sample_args) || {}, null, 2));
          outPre = h("pre", { style: { margin: 0, padding: "10px", borderRadius: "7px", background: "var(--bg)", border: "1px solid var(--line)", fontSize: "11.5px", maxHeight: "200px", overflow: "auto" } }, "Click Run Tool Call to inspect live JSON response.");
          toolSel.onchange = () => {
            const t = tools.find((x) => x.name === toolSel.value);
            toolDesc.textContent = (t && t.description) || "";
            argsIn.value = JSON.stringify((t && t.sample_args) || {}, null, 2);
          };
          b.append(
            h("div", { class: "cc-field", style: { marginBottom: "6px" } }, h("label", null, "Select MCP Tool"), toolSel),
            toolDesc,
            h("div", { class: "cc-field", style: { marginBottom: "8px" } }, h("label", null, "JSON Arguments"), argsIn),
            outPre
          );
        },
        actions: [
          { label: "Close", kind: "line" },
          {
            label: "Run Tool Call",
            kind: "primary",
            onClick: async () => {
              let parsed = {};
              try { parsed = JSON.parse(argsIn.value || "{}"); } catch { toast("Invalid JSON arguments.", "warn"); return false; }
              try {
                const res = await api("/api/desk/control/mcp/call", { method: "POST", body: { id: srv.id, tool: toolSel.value, args: parsed } });
                outPre.textContent = JSON.stringify(res, null, 2);
                toast(`Called ${toolSel.value} (${res.latency_ms}ms).`, "ok");
              } catch (e) { toast(e.message, "err"); }
              return false;
            },
          },
        ],
      });
    }

    function renderEnvTab() {
      const E = S.env || { groups: [], set_count: 0, total: 0 };
      const oauthProvs = (S.oauth && S.oauth.providers) || [];
      const oauthBar = oauthProvs.length
        ? h("section", { class: "cc-card" },
            h("div", { class: "cc-card-hd" },
              h("h3", null, "1-Click OAuth & Token Expiry Monitor"),
              h("span", { style: { fontSize: "12px", color: "var(--muted)" } }, "Proactive expiry alerts surface automatically in the shell Health Pill")),
            h("div", { class: "cc-sync-grid" }, oauthProvs.map((p) =>
              h("div", { class: "cc-sync-tile" },
                h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" } },
                  h("h4", { style: { display: "inline-flex", alignItems: "center", gap: "7px" } }, h("i", { class: ["cc-dot", p.status] }), p.name),
                  h("span", { class: "cc-tag num" }, p.connected ? (p.days_until_expiry != null ? `${p.days_until_expiry}d left` : "Active") : "Not connected")),
                h("p", null, p.connected ? `Account linked: ${p.account_linked ? "Yes" : "Add account ID"}` : `Scopes: ${(p.scopes || []).join(", ")}`),
                h("div", { class: "cc-actions", style: { marginTop: "auto" } },
                  h("button", { type: "button", class: ["btn", "sm", p.connected ? "line" : "primary"], onclick: () => openOAuthConnectModal(p) }, p.connected ? "Renew / Edit" : "Connect OAuth"))))))
        : null;
      const topBar = h("div", { class: "cc-card-hd" },
        h("div", null,
          h("h3", null, `Private API Keys & .env Vault (${E.set_count}/${E.total} configured)`),
          h("p", { style: { margin: "2px 0 0", fontSize: "12px", color: "var(--muted)" } }, "Stored locally in this brand's .env with automatic .bak backups. Raw secret values are never sent back to the browser.")),
        h("div", { class: "cc-actions" },
          h("button", { type: "button", class: "btn primary sm", onclick: openAddKeyModal }, "+ Add Custom Key")));

      const grid = h("div", { class: "cc-env-groups" }, E.groups.map((grp) =>
        h("section", { class: "cc-card" },
          h("div", { class: "cc-card-hd" },
            h("h3", null, grp.name),
            h("span", { class: ["cc-badge", grp.set_count ? "good" : null] }, `${grp.set_count}/${grp.total} set`)),
          ...grp.items.map((item) => {
            const inp = h("input", {
              type: item.secret ? "password" : "text",
              autocomplete: item.secret ? "new-password" : "off",
              placeholder: item.set ? `Current: ${item.preview} (enter new value to replace)` : `Paste ${item.name}`,
            });
            return h("div", { class: ["cc-env-row", S.highlightKey === item.name && "hl"] },
              h("div", { class: "cc-env-top" },
                h("div", { class: "cc-env-name" },
                  h("i", { class: ["cc-dot", item.set ? "ok" : "off"] }),
                  h("span", null, item.label),
                  h("code", null, item.name)),
                h("span", { class: "cc-tag" }, item.set ? `${item.source} · ${item.preview}` : "Not set")),
              h("div", { class: "cc-env-edit" },
                inp,
                h("button", {
                  type: "button",
                  class: "btn primary sm",
                  onclick: async (e) => {
                    const val = inp.value.trim();
                    if (!val) { toast(`Paste a value for ${item.name} first.`, "warn"); inp.focus(); return; }
                    e.currentTarget.disabled = true;
                    try {
                      await api("/api/desk/control/env/save", { method: "POST", body: { key: item.name, value: val } });
                      inp.value = "";
                      toast(`Saved ${item.name}.`, "ok");
                      await loadAll();
                    } catch (err) { toast(err.message, "err"); e.currentTarget.disabled = false; }
                  },
                }, "Save"),
                h("button", {
                  type: "button",
                  class: "btn line sm",
                  onclick: async () => {
                    try {
                      const r = await api("/api/desk/control/test", { method: "POST", body: { target: item.name } });
                      toast(r.detail, r.ok ? "ok" : "warn");
                    } catch (err) { toast(err.message, "err"); }
                  },
                }, "Test"),
                item.set && item.source === "brand"
                  ? h("button", {
                      type: "button",
                      class: "btn text sm",
                      onclick: async () => {
                        if (!confirm(`Remove ${item.name} from this brand's .env?`)) return;
                        try {
                          await api("/api/desk/control/env/delete", { method: "POST", body: { key: item.name } });
                          toast(`Removed ${item.name}.`, "ok");
                          await loadAll();
                        } catch (err) { toast(err.message, "err"); }
                      },
                    }, "Clear")
                  : null),
              h("div", { class: "cc-env-hint" }, item.hint));
          }))));

      return h("div", { class: "cc-shell" }, oauthBar, topBar, grid);
    }

    function renderMcpTab() {
      const M = S.mcp || { servers: [], imported: [] };
      const topBar = h("div", { class: "cc-card-hd" },
        h("div", null,
          h("h3", null, "Native MCP Server Registry"),
          h("p", { style: { margin: "2px 0 0", fontSize: "12px", color: "var(--muted)" } }, "Add, edit, toggle, and probe HTTP, SSE, or local Stdio MCP servers directly inside AI Blocks D2C Town with zero Claude Code setup required.")),
        h("div", { class: "cc-actions" },
          h("button", { type: "button", class: "btn primary sm", onclick: () => openMcpModal(null) }, "+ Add MCP Server")));

      const cards = h("div", { class: "cc-mcp-grid" }, (M.servers || []).map((srv) => {
        const stTone = !srv.enabled ? "off" : (srv.status === "connected" || srv.status === "reachable" || srv.status === "ready" || srv.status === "configured") ? "ok" : (srv.status === "unconfigured" ? "warn" : "broken");
        return h("article", { class: ["cc-mcp-card", !srv.enabled && "disabled"] },
          h("div", { class: "cc-card-hd" },
            h("div", { style: { display: "flex", alignItems: "center", gap: "8px" } },
              h("i", { class: ["cc-dot", stTone] }),
              h("h3", null, srv.name)),
            h("span", { class: "cc-tag" }, srv.enabled ? (srv.status || "enabled") : "Disabled")),
          h("div", { class: "cc-mcp-meta" },
            h("span", { class: "cc-tag" }, String(srv.transport || "http").toUpperCase()),
            h("span", { class: "cc-tag" }, `Agent: ${srv.domain || "custom"}`),
            srv.is_template ? h("span", { class: "cc-tag" }, "Starter template") : null),
          h("div", { style: { fontSize: "12px", color: "var(--muted)", wordBreak: "break-all" } },
            srv.transport === "stdio"
              ? (srv.command ? `${srv.command} ${(srv.args || []).join(" ")}` : "Click Edit to set command")
              : (srv.url || "Click Edit to configure endpoint URL")),
          srv.last_error ? h("div", { style: { fontSize: "12px", color: "var(--neg)" } }, srv.last_error) : null,
          srv.notes ? h("div", { style: { fontSize: "12px", color: "var(--muted)" } }, srv.notes) : null,
          h("div", { class: "cc-actions", style: { marginTop: "auto", paddingTop: "4px" } },
            h("button", { type: "button", class: "btn primary sm", onclick: () => openMcpModal(srv) }, "Edit"),
            h("button", { type: "button", class: "btn line sm", onclick: () => openMcpPlayground(srv) }, "Tools Playground"),
            h("button", {
              type: "button",
              class: "btn line sm",
              onclick: async (e) => {
                e.currentTarget.disabled = true;
                try {
                  const r = await api("/api/desk/control/mcp/test", { method: "POST", body: { id: srv.id } });
                  toast(`${srv.name}: ${r.probe.detail}`, r.ok ? "ok" : "warn", { ms: 5000 });
                  await loadAll();
                } catch (err) { toast(err.message, "err"); e.currentTarget.disabled = false; }
              },
            }, "Test"),
            !srv.is_template
              ? h("button", {
                  type: "button",
                  class: "btn text sm",
                  onclick: async () => {
                    if (!confirm(`Delete MCP server "${srv.name}"?`)) return;
                    try {
                      await api("/api/desk/control/mcp/delete", { method: "POST", body: { id: srv.id } });
                      toast(`Deleted ${srv.name}.`, "ok");
                      await loadAll();
                    } catch (err) { toast(err.message, "err"); }
                  },
                }, "Delete")
              : null));
      }));

      return h("div", { class: "cc-shell" }, topBar, cards);
    }

    function renderGuardrailsTab() {
      const g = (S.guardrails && S.guardrails.guardrails) || { control_mode: "dry_run", max_daily_spend_delta_pct: 20, roas_kill_floor: 1.8, max_auto_actions_per_day: 3, require_simulator_positive: true, pause_on_stockout_days: 5 };
      const modeSel = h("select", { class: "field" }, [
        ["dry_run", "Dry Run (Propose & Ask — Zero Live Ad Spend Writes)"],
        ["live_publish", "Live Publish (Requires CONFIRM LIVE gate)"],
      ].map(([v, l]) => h("option", { value: v, selected: g.control_mode === v || null }, l)));
      const stepIn = h("input", { class: "field", type: "number", min: "5", max: "50", value: String(g.max_daily_spend_delta_pct) });
      const floorIn = h("input", { class: "field", type: "number", step: "0.1", min: "0.5", max: "10", value: String(g.roas_kill_floor) });
      const maxActIn = h("input", { class: "field", type: "number", min: "0", max: "25", value: String(g.max_auto_actions_per_day) });
      const stockIn = h("input", { class: "field", type: "number", min: "1", max: "30", value: String(g.pause_on_stockout_days) });
      const simChk = h("input", { type: "checkbox", checked: g.require_simulator_positive !== false || null });

      const guardCard = h("section", { class: "cc-card" },
        h("div", { class: "cc-card-hd" },
          h("h3", null, "Agent Guardrails & Budget Circuit-Breaker"),
          h("span", { class: "cc-tag" }, g.control_mode === "live_publish" ? "LIVE PUBLISH" : "DRY-RUN SAFE")),
        h("div", { class: "cc-inspector" },
          h("div", { class: "cc-field" }, h("label", null, "Execution Mode"), modeSel),
          h("div", { class: "cc-field" }, h("label", null, "Max Daily Spend Delta (%)"), stepIn),
          h("div", { class: "cc-field" }, h("label", null, "ROAS Kill Floor (×)"), floorIn),
          h("div", { class: "cc-field" }, h("label", null, "Max Auto-Actions / Day"), maxActIn),
          h("div", { class: "cc-field" }, h("label", null, "Auto-Pause on Stockout (< N days)"), stockIn),
          h("label", { style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12.5px" } }, simChk, "Require Simulator positive forecast")),
        h("div", { class: "cc-actions" },
          h("button", {
            type: "button", class: "btn primary sm",
            onclick: async () => {
              let confirmPhrase = "";
              if (modeSel.value === "live_publish" && g.control_mode !== "live_publish") {
                confirmPhrase = prompt('Type "CONFIRM LIVE" to enable live publish mode:') || "";
                if (confirmPhrase.trim().toUpperCase() !== "CONFIRM LIVE") { toast("Live publish cancelled.", "warn"); return; }
              }
              try {
                await api("/api/desk/control/guardrails", {
                  method: "POST",
                  body: {
                    control_mode: modeSel.value,
                    max_daily_spend_delta_pct: parseInt(stepIn.value, 10) || 20,
                    roas_kill_floor: parseFloat(floorIn.value) || 1.8,
                    max_auto_actions_per_day: parseInt(maxActIn.value, 10) || 3,
                    pause_on_stockout_days: parseInt(stockIn.value, 10) || 5,
                    require_simulator_positive: simChk.checked,
                    confirm_phrase: confirmPhrase,
                  },
                });
                toast("Guardrails saved to tuning.yaml (backup + audit recorded).", "ok");
                await loadAll();
              } catch (e) { toast(e.message, "err"); }
            },
          }, "Save Guardrails")));

      const cfgs = (S.configs && S.configs.configs) || [];
      const cfgCard = h("section", { class: "cc-card" },
        h("div", { class: "cc-card-hd" },
          h("h3", null, "Inline Workspace & Config Editor (Zero YAML CLI)"),
          h("span", { style: { fontSize: "12px", color: "var(--muted)" } }, "Every save validates YAML, writes a .bak snapshot, and logs to Audit Undo")),
        h("div", { class: "cc-sync-grid" }, cfgs.map((c) =>
          h("div", { class: "cc-sync-tile" },
            h("div", { style: { display: "flex", justifyContent: "space-between", gap: "6px", alignItems: "center" } },
              h("h4", null, c.label),
              h("span", { class: "cc-tag" }, c.name)),
            h("p", null, c.hint),
            h("div", { class: "cc-actions", style: { marginTop: "auto" } },
              h("button", {
                type: "button", class: "btn primary sm",
                onclick: () => {
                  let ta;
                  UI.modal({
                    title: `Edit ${c.name}`,
                    body(b) {
                      ta = h("textarea", { class: "field", rows: "12", style: { fontFamily: "monospace", fontSize: "12px" } }, c.raw || "");
                      b.append(ta);
                    },
                    actions: [
                      { label: "Cancel", kind: "line" },
                      {
                        label: "Validate & Save",
                        kind: "primary",
                        onClick: async () => {
                          try {
                            await api("/api/desk/control/configs/save", { method: "POST", body: { name: c.name, raw: ta.value } });
                            toast(`Saved ${c.name} (backup created).`, "ok");
                            await loadAll();
                          } catch (e) { toast(e.message, "err"); return false; }
                        },
                      },
                    ],
                  });
                },
              }, "Edit Inline"),
              c.has_backup
                ? h("button", {
                    type: "button", class: "btn line sm",
                    onclick: async () => {
                      await api("/api/desk/control/configs/rollback", { method: "POST", body: { name: c.name } });
                      toast(`Restored ${c.name} from .bak snapshot.`, "ok");
                      await loadAll();
                    },
                  }, "Rollback .bak")
                : null)))));

      return h("div", { class: "cc-shell" }, guardCard, cfgCard);
    }

    function renderAuditTab() {
      const entries = (S.audit && S.audit.entries) || [];
      return h("section", { class: "cc-card" },
        h("div", { class: "cc-card-hd" },
          h("h3", null, "Immutable Audit Trail & 1-Click Undo Time-Machine"),
          h("span", { class: "cc-tag num" }, `${entries.length} recorded changes`)),
        entries.length
          ? h("div", { class: "cc-issue-list" }, entries.map((e) =>
              h("div", { class: "cc-issue-row" },
                h("div", { class: "cc-issue-main" },
                  h("div", { class: "cc-issue-title" },
                    h("i", { class: ["cc-dot", e.reverted ? "off" : (e.kind === "undo" ? "warn" : "ok")] }),
                    e.summary || `${e.kind} · ${e.target}`,
                    e.reverted ? h("span", { class: "cc-tag" }, "Reverted") : null),
                  h("div", { class: "cc-issue-detail num" }, `${e.at} · by ${e.actor} · target: ${e.target}`)),
                e.rollback && !e.reverted
                  ? h("button", {
                      type: "button", class: "btn line sm",
                      onclick: async (ev) => {
                        ev.currentTarget.disabled = true;
                        try {
                          const r = await api("/api/desk/control/audit/undo", { method: "POST", body: { id: e.id } });
                          toast(r.message || "Change reverted.", "ok");
                          await loadAll();
                        } catch (err) { toast(err.message, "err"); ev.currentTarget.disabled = false; }
                      },
                    }, "Undo / Rollback")
                  : null)))
          : h("p", { style: { margin: 0, fontSize: "12.5px", color: "var(--muted)" } }, "Every .env edit, guardrail update, YAML config change, and queued action is logged here with 1-click Undo."));
    }

    function renderCloudTab() {
      const C = S.cloud;
      if (!C) {
        return h("section", { class: "cc-card" }, h("p", { style: { margin: 0, color: "var(--muted)" } }, "Cloud settings are loading..."));
      }
      const cfg = Object.assign({
        mode: "local",
        provider: "cloudflare",
        url: "",
        r2_bucket: "d2c-os-warehouse",
        r2_prefix: "d2c-os",
        account_id: "",
        auto_backup: true,
        schedule: "every_3h",
      }, C.config || {});
      const isCloud = cfg.mode === "cloud";
      const providers = C.providers || [];
      const checks = C.checks || [];
      const steps = C.steps || [];
      const secretsSet = C.secrets_set || {};
      const snap = C.last_snapshot || {};

      async function saveCloudPayload(payload, btn, msg) {
        if (btn) btn.disabled = true;
        try {
          const r = await api("/api/desk/control/cloud/save", { method: "POST", body: payload });
          S.cloud = r.cloud || S.cloud;
          toast(msg || r.message || "Cloud connection saved to connections.yaml.", "ok");
          await loadAll();
        } catch (e) {
          toast(e.message || "Could not save cloud settings.", "err");
        } finally {
          if (btn && btn.isConnected) btn.disabled = false;
        }
      }

      async function triggerR2Sync(direction, btn) {
        if (btn) { btn.disabled = true; btn.dataset.old = btn.textContent; btn.textContent = direction === "push" ? "Syncing..." : "Pulling..."; }
        try {
          const r = await api("/api/desk/control/cloud/sync", { method: "POST", body: { direction, force: true } });
          S.cloud = r.cloud || S.cloud;
          toast(r.message || "Cloud snapshot synced.", r.ok ? "ok" : "err", { ms: 5000 });
          await loadAll();
        } catch (e) {
          toast(e.message || "Cloud snapshot sync failed.", "err");
        } finally {
          if (btn && btn.isConnected) { btn.disabled = false; btn.textContent = btn.dataset.old || "Sync"; }
        }
      }

      const modeCard = h("section", { class: "cc-card" },
        h("div", { class: "cc-card-hd" },
          h("h3", null, "Where AI Blocks D2C Town Runs: Local Computer vs. 24/7 Cloud"),
          h("span", { class: ["cc-tag", isCloud ? "ok" : ""] }, isCloud ? `24/7 Cloud (${cfg.provider})` : "Local Only ($0/mo)")),
        h("p", { style: { margin: "0 0 12px", fontSize: "12.5px", color: "var(--muted)" } },
          "Keep everything on this computer for free, or turn on 24/7 Cloud so yesterday + today syncs, nightly close, and your Always-On agent run automatically even while your laptop is shut off."),
        h("div", { class: "cc-cloud-modes" },
          h("div", { class: ["cc-cloud-mode", !isCloud && "on"] },
            h("div", { class: "cc-cloud-mode-hd" },
              h("h4", null, "Run Locally (Default)"),
              h("span", { class: "cc-tag" }, "$0 / mo")),
            h("p", null, "DuckDB warehouse, syncs, and AI runs stay on this computer. Data refreshes when you open the app or press Refresh."),
            h("button", {
              type: "button",
              class: !isCloud ? "btn line sm" : "btn primary sm",
              disabled: !isCloud,
              onclick: (e) => saveCloudPayload({ mode: "local", sync_desktop: true }, e.currentTarget, "Switched back to Local Computer mode."),
            }, !isCloud ? "Active Mode" : "Switch to Local Only")),
          h("div", { class: ["cc-cloud-mode", isCloud && "on"] },
            h("div", { class: "cc-cloud-mode-hd" },
              h("h4", null, "Turn On 24/7 Cloud"),
              h("span", { class: "cc-tag" }, "~$0.35 - $2/mo extra on Cloudflare")),
            h("p", null, "Runs 24/7 in the cloud with NVMe DuckDB + free Cloudflare R2 warehouse storage (10 GB, $0 egress) and automated Cron syncs."),
            h("button", {
              type: "button",
              class: isCloud ? "btn line sm" : "btn primary sm",
              disabled: isCloud,
              onclick: (e) => saveCloudPayload({ mode: "cloud", provider: cfg.provider }, e.currentTarget, "24/7 Cloud mode enabled. Complete the connection fields below."),
            }, isCloud ? "Active Mode" : "Turn On 24/7 Cloud"))));

      const provSel = h("select", { class: "field" }, providers.map((p) =>
        h("option", { value: p.id, selected: cfg.provider === p.id ? true : null }, `${p.name} (${p.cost})`)));
      const schedSel = h("select", { class: "field" }, [
        ["every_3h", "Every 3 hours + 00:30 UTC nightly close (recommended)"],
        ["hourly", "Every hour + 00:30 UTC nightly close"],
        ["nightly_only", "Nightly close only (00:30 UTC)"],
      ].map(([v, l]) => h("option", { value: v, selected: cfg.schedule === v ? true : null }, l)));
      const urlIn = h("input", { class: "field", type: "url", value: cfg.url || "", placeholder: "https://os.yourdomain.com" });
      const acctIn = h("input", { class: "field", type: "text", value: cfg.account_id || "", placeholder: "Cloudflare Account ID (32-char hex)" });
      const bucketIn = h("input", { class: "field", type: "text", value: cfg.r2_bucket || "d2c-os-warehouse", placeholder: "d2c-os-warehouse" });
      const prefixIn = h("input", { class: "field", type: "text", value: cfg.r2_prefix || "d2c-os", placeholder: "d2c-os" });
      const r2KeyIn = h("input", { class: "field", type: "password", autocomplete: "new-password", placeholder: secretsSet.AIB_R2_ACCESS_KEY_ID ? "Saved in .env (leave blank to keep)" : "Paste R2 Access Key ID" });
      const r2SecIn = h("input", { class: "field", type: "password", autocomplete: "new-password", placeholder: secretsSet.AIB_R2_SECRET_ACCESS_KEY ? "Saved in .env (leave blank to keep)" : "Paste R2 Secret Access Key" });
      const cronIn = h("input", { class: "field", type: "password", autocomplete: "new-password", placeholder: secretsSet.AIB_CRON_SECRET ? "Saved in .env (leave blank to keep)" : "Random secret for Cloudflare Cron Triggers" });
      const autoBakChk = h("input", { type: "checkbox", checked: cfg.auto_backup !== false ? true : null });
      const syncDeskChk = h("input", { type: "checkbox", checked: isCloud && Boolean(cfg.url) ? true : null });

      const activeProv = providers.find((p) => p.id === cfg.provider) || providers[0];
      const connCard = h("section", { class: "cc-card" },
        h("div", { class: "cc-card-hd" },
          h("h3", null, "Cloud Connection & R2 Warehouse Sync (connections.yaml)"),
          h("span", { class: "cc-tag num" }, `Warehouse: ${C.warehouse_mb || 0} MB ${C.fits_r2_free_tier_10gb ? "(fits 10 GB R2 free tier)" : ""}`)),
        activeProv
          ? h("p", { style: { margin: "0 0 12px", fontSize: "12.5px", color: "var(--muted)" } }, `${activeProv.name}: ${activeProv.summary} Warehouse: ${activeProv.warehouse}.`)
          : null,
        h("div", { class: "cc-cloud-grid" },
          h("div", { class: "cc-field" }, h("label", null, "Cloud Provider"), provSel),
          h("div", { class: "cc-field" }, h("label", null, "Automated Sync Schedule"), schedSel),
          h("div", { class: "cc-field" }, h("label", null, "Cloud Console URL (HTTPS)"), urlIn),
          h("div", { class: "cc-field" }, h("label", null, "Cloudflare Account ID (non-secret)"), acctIn),
          h("div", { class: "cc-field" }, h("label", null, "Cloudflare R2 Bucket"), bucketIn),
          h("div", { class: "cc-field" }, h("label", null, "R2 Key Prefix"), prefixIn),
          h("div", { class: "cc-field" }, h("label", null, "R2 Access Key ID (write-only -> .env)"), r2KeyIn),
          h("div", { class: "cc-field" }, h("label", null, "R2 Secret Access Key (write-only -> .env)"), r2SecIn),
          h("div", { class: "cc-field" }, h("label", null, "Cron Trigger Secret (write-only -> .env)"), cronIn)),
        h("div", { class: "cc-cloud-checks" },
          h("label", null, autoBakChk, " Automatically push DuckDB & Always-On snapshots to R2 after cloud syncs"),
          h("label", null, syncDeskChk, " Point the Windows Desktop App at this Cloud URL when Cloud mode is active")),
        h("div", { class: "cc-actions", style: { marginTop: "12px", flexWrap: "wrap" } },
          h("button", {
            type: "button",
            class: "btn primary sm",
            onclick: (e) => saveCloudPayload({
              mode: isCloud ? "cloud" : "local",
              provider: provSel.value,
              schedule: schedSel.value,
              url: urlIn.value.trim(),
              account_id: acctIn.value.trim(),
              r2_bucket: bucketIn.value.trim(),
              r2_prefix: prefixIn.value.trim(),
              auto_backup: Boolean(autoBakChk.checked),
              sync_desktop: Boolean(syncDeskChk.checked),
              secrets: {
                AIB_R2_ACCESS_KEY_ID: r2KeyIn.value.trim(),
                AIB_R2_SECRET_ACCESS_KEY: r2SecIn.value.trim(),
                AIB_CRON_SECRET: cronIn.value.trim(),
              },
            }, e.currentTarget),
          }, "Save Cloud Connection"),
          h("button", {
            type: "button",
            class: "btn line sm",
            disabled: !C.r2_ready,
            title: C.r2_ready ? "Checkpoint DuckDB + alwayson.db and upload snapshot to R2" : "Save Account ID, R2 Bucket, and R2 keys first",
            onclick: (e) => triggerR2Sync("push", e.currentTarget),
          }, "Push Warehouse to Cloud Now"),
          h("button", {
            type: "button",
            class: "btn line sm",
            disabled: !C.r2_ready,
            onclick: (e) => triggerR2Sync("pull", e.currentTarget),
          }, "Pull Snapshot from Cloud"),
          snap.sha256_prefix
            ? h("span", { class: "cc-tag num", style: { marginLeft: "auto" } }, `Last R2 snapshot: ${snap.sha256_prefix} · ${snap.updated_at || ""}`)
            : null));

      const readyCard = h("section", { class: "cc-card" },
        h("div", { class: "cc-card-hd" },
          h("h3", null, "Cloud Readiness Checklist"),
          h("span", { class: "cc-tag num" }, `${checks.filter((c) => c.ok).length}/${checks.length} ready`)),
        h("div", { class: "cc-issue-list" }, checks.map((c) =>
          h("div", { class: "cc-issue-row" },
            h("div", { class: "cc-issue-main" },
              h("div", { class: "cc-issue-title" },
                h("i", { class: ["cc-dot", c.ok ? "ok" : "warn"] }),
                c.label),
              h("div", { class: "cc-issue-detail" }, c.detail)),
            !c.ok && c.fix_href
              ? h("a", { class: "btn line sm", href: c.fix_href }, "Fix")
              : h("span", { class: "cc-tag" }, c.ok ? "Ready" : "Pending")))));

      const guideCard = h("section", { class: "cc-card" },
        h("div", { class: "cc-card-hd" },
          h("h3", null, "Step-by-Step Setup Instructions"),
          h("span", { class: "cc-tag" }, `${steps.filter((s) => s.done).length}/${steps.length} complete`)),
        h("div", { class: "cc-issue-list" }, steps.map((st) =>
          h("div", { class: "cc-cloud-step" },
            h("div", { class: "cc-cloud-step-hd" },
              h("span", { class: ["cc-cloud-num", st.done && "done"] }, st.done ? "✓" : String(st.step)),
              h("div", { style: { flex: "1" } },
                h("div", { class: "cc-issue-title" }, st.title),
                h("div", { class: "cc-issue-detail" }, st.why)),
              st.action_href
                ? h("a", { class: "btn line sm", href: st.action_href }, st.action_label || "Open")
                : null),
            st.command
              ? h("div", { class: "cc-cloud-cmd" },
                  h("code", null, st.command),
                  h("button", {
                    type: "button",
                    class: "btn text sm",
                    onclick: async () => {
                      try {
                        await navigator.clipboard.writeText(st.command);
                        toast("Command copied.", "ok");
                      } catch {
                        toast("Select and copy the command manually.", "warn");
                      }
                    },
                  }, "Copy"))
              : null))));

      return h("div", { class: "cc-shell" }, modeCard, connCard, readyCard, guideCard);
    }

    function renderSyncTab() {
      const tiles = [
        { mode: "live", title: "Sync Today Live", desc: "Pulls read-only intraday spend & store orders so Today, Brand Overview, and Ads Manager stay current.", btn: "Sync Live" },
        { mode: "all", title: "Full Multi-Source Sync", desc: "Runs Meta + Store + COGS ingest and rebuilds warehouse.duckdb end-to-end.", btn: "Run Full Sync" },
        { mode: "vectors", title: "Rebuild Creative Vector Space", desc: "Re-embeds all creatives (Gemini 768d / Offline TF-IDF) and refreshes Quadrant & 3D Vector clusters.", btn: "Rebuild Vectors" },
        { mode: "agents", title: "Run Orchestrator & Comms Cycle", desc: "Executes all Specialist Agents, scores actions with Simulator, and regenerates role-routed Comms briefs.", btn: "Run Agents" },
      ];
      return h("section", { class: "cc-card" },
        h("div", { class: "cc-card-hd" },
          h("h3", null, "Manual Sync & Pipeline Triggers"),
          h("div", { style: { display: "flex", gap: "8px", alignItems: "center" } },
            h("button", { type: "button", class: "btn line sm", onclick: () => { S.tab = "cloud"; ensureTab("cloud").then(draw); } }, "Configure 24/7 Cloud →"),
            h("button", { type: "button", class: "btn text sm", onclick: () => { S.tab = "env"; ensureTab("env").then(draw); } }, "API Keys & Connectors →"))),
        h("div", { class: "cc-sync-grid" }, tiles.map((t) =>
          h("div", { class: "cc-sync-tile" },
            h("h4", null, t.title),
            h("p", null, t.desc),
            h("div", { style: { marginTop: "auto" } },
              h("button", { type: "button", class: "btn primary sm", onclick: (e) => runSync(t.mode, e.currentTarget) }, t.btn))))));
    }

    function draw() {
      const H = S.health || { overall: "ok", summary: "Checking…", broken_count: 0, warn_count: 0, ok_count: 0 };
      const E = S.env;
      const M = S.mcp;
      const C = S.cloud;
      const cloudMode = (C && C.config && C.config.mode) || "local";

      const header = K.takeaway({
        verdict: H.overall === "broken" ? "bad" : H.overall === "warn" ? "attention" : "good",
        status: H.summary,
        numbers: [
          { id: "cc-health", label: "Broken items", value: String(H.broken_count), sub: `${H.warn_count} warnings · ${H.ok_count} ok` },
          { id: "cc-env", label: ".env Keys", value: E ? `${E.set_count}/${E.total}` : "Open tab", sub: "stored locally" },
          { id: "cc-mcp", label: "MCP Servers", value: M ? String(M.enabled_count) : "Open tab", sub: M ? `${(M.servers || []).length} registered` : "loads on demand" },
          { id: "cc-cloud", label: "Runtime Mode", value: cloudMode === "cloud" ? "24/7 Cloud" : "Local", sub: cloudMode === "cloud" ? ((C && C.config && C.config.provider) || "cloudflare") : "$0 on this PC" },
        ],
        action: { label: "Sync Live Now", onClick: (e) => runSync("live", e && e.currentTarget) },
      });

      const auditCnt = ((S.audit && S.audit.entries) || []).length;
      const tabDefs = [
        ["flow", "Signal Flow & Health", H.issues && H.issues.length ? String(H.issues.length) : "OK", H.broken_count ? "bad" : "good"],
        ["env", "API Keys & OAuth", E ? `${E.set_count}/${E.total}` : null, null],
        ["mcp", "MCP Servers", M ? String(M.enabled_count) : null, null],
        ["cloud", "24/7 Cloud & Local", cloudMode === "cloud" ? "Cloud" : "Local", cloudMode === "cloud" ? "good" : null],
        ["guardrails", "Guardrails & Configs", null, null],
        ["sync", "Sync & Pipelines", null, null],
        ["audit", "Audit & Undo", auditCnt ? String(auditCnt) : null, null],
      ];
      const tabBar = h("div", { class: "cc-tabs", role: "tablist" }, tabDefs.map(([id, label, badge, tone]) =>
        h("button", {
          type: "button",
          role: "tab",
          class: ["cc-tab", S.tab === id && "on"],
          "aria-selected": String(S.tab === id),
          onclick: () => { S.tab = id; ensureTab(id).then(draw); },
        }, label, badge ? h("span", { class: ["cc-badge", tone] }, badge) : null)));

      const body = S.tab === "env" ? renderEnvTab()
        : S.tab === "mcp" ? renderMcpTab()
        : S.tab === "cloud" ? renderCloudTab()
        : S.tab === "guardrails" ? renderGuardrailsTab()
        : S.tab === "sync" ? renderSyncTab()
        : S.tab === "audit" ? renderAuditTab()
        : renderFlowTab();

      el.replaceChildren(header, tabBar, body);
    }

    try {
      await loadAll();
    } catch (e) {
      el.replaceChildren();
      K.emptyState(el, { art: "plug", title: "Could not load Control Plane: " + e.message, action: { label: "Retry", onClick: () => render(el, ctx) } });
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "control-center",
    label: "Control Plane",
    icon: ICON,
    render,
    keywords: "env api keys secrets mcp servers sync flow health broken diagnostics connectors",
    about: "Edit every API key, .env variable, MCP server, and data/agent flow node directly inside AI Blocks D2C Town, see anything broken, and trigger syncs immediately.",
  });
})();
