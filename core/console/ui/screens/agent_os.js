/* Agents (#agent-os), a tab of the Board place (PRD 21): the agent roster. Who does what, which model each uses, when it
   runs, who receives its briefs, and what the board says about it (cards waiting, done, rejected; rules the owner taught
   it). No approve buttons here: every proposal is a card on the Agent Board (#board), where it is approved or rejected.
   Reads GET /api/desk/agents/overview (reads only: the cycle runs on the board's "Ask agents for ideas" or nightly).
   Writes POST /api/desk/agents/save and /api/desk/agents/recipient. Styles: agent_os.css (aos-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, toast } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="18" r="2.5"/><circle cx="19" cy="18" r="2.5"/><path d="M10.8 7.2 6.3 15.8M13.2 7.2l4.5 8.6M7.5 18h9"/></svg>';
  const AUTONOMY = { ask: "Asks before acting", observe: "Observes and reports", auto: "Auto within limits" };
  const CHANNEL = { in_app: "In the app", email: "Email", slack: "Slack", whatsapp: "WhatsApp" };
  const S = { data: null };

  function when(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    return Number.isNaN(+d) ? String(iso) : d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  }

  async function render(el, ctx) {
    const api = ctx.api || UI.api;
    el.classList.add("aos-shell");
    K.skeleton(el, "dashboard");

    async function load() {
      S.data = await api("/api/desk/agents/overview", { fresh: true });
      draw();
    }

    function openEditAgent(ag) {
      let nameIn, domIn, scopeSel, autoSel, schedIn, modIn, stepIn, mandIn, enChk;
      UI.modal({
        title: `Edit Agent · ${ag.name}`,
        body(b) {
          nameIn = h("input", { class: "field", type: "text", value: ag.name || "" });
          domIn = h("input", { class: "field", type: "text", value: ag.domain || "" });
          scopeSel = h("select", { class: "field" }, [
            ["founder", "Founder Executive Brief"],
            ["meta_buyer", "Meta Media Buyer"],
            ["google_buyer", "Google Media Buyer"],
            ["creative_ops", "Creative & Ops"],
            ["all", "All Recipients"],
          ].map(([v, l]) => h("option", { value: v, selected: ag.audience_scope === v || null }, l)));
          autoSel = h("select", { class: "field" }, [
            ["ask", "Ask before acting"],
            ["observe", "Observe & report only"],
            ["auto", "Auto within guardrails"],
          ].map(([v, l]) => h("option", { value: v, selected: ag.autonomy === v || null }, l)));
          schedIn = h("input", { class: "field", type: "text", value: ag.schedule || "" });
          modIn = h("input", { class: "field", type: "text", value: ag.model || "" });
          stepIn = h("input", { class: "field", type: "number", min: "0", max: "50", value: String(ag.max_budget_step_pct || 0) });
          mandIn = h("textarea", { class: "field", rows: "3" }, ag.mandate || "");
          enChk = h("input", { type: "checkbox", checked: ag.enabled !== false || null });

          b.append(
            h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px", marginBottom: "10px" } },
              h("div", { class: "cc-field" }, h("label", null, "Agent name"), nameIn),
              h("div", { class: "cc-field" }, h("label", null, "Domain"), domIn),
              h("div", { class: "cc-field" }, h("label", null, "Comms routing scope"), scopeSel),
              h("div", { class: "cc-field" }, h("label", null, "Autonomy mode"), autoSel),
              h("div", { class: "cc-field" }, h("label", null, "Schedule"), schedIn),
              h("div", { class: "cc-field" }, h("label", null, "Model / Engine"), modIn)),
            h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } },
              h("div", { class: "cc-field" }, h("label", null, "Max daily budget step (%)"), stepIn),
              h("div", { class: "cc-field" }, h("label", null, "Standing mandate / instructions"), mandIn),
              h("label", { style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12.5px" } }, enChk, "Agent enabled"))
          );
        },
        actions: [
          { label: "Cancel", kind: "line" },
          {
            label: "Save agent",
            kind: "primary",
            onClick: async () => {
              try {
                const r = await api("/api/desk/agents/save", {
                  method: "POST",
                  body: {
                    id: ag.id,
                    tier: ag.tier,
                    name: nameIn.value.trim(),
                    domain: domIn.value.trim(),
                    audience_scope: scopeSel.value,
                    autonomy: autoSel.value,
                    schedule: schedIn.value.trim(),
                    model: modIn.value.trim(),
                    max_budget_step_pct: parseInt(stepIn.value, 10) || 0,
                    mandate: mandIn.value.trim(),
                    enabled: enChk.checked,
                  },
                });
                S.data.config = r.config;
                toast(`Saved ${r.agent.name}.`, "ok");
                draw();
              } catch (e) { toast(e.message, "err"); return false; }
            },
          },
        ],
      });
    }

    function openEditRecipient(rec) {
      const r = rec || { id: "", name: "", role: "meta_buyer", scope_label: "Meta Ads Only", channel: "in_app", address: "", enabled: true };
      let nameIn, roleSel, scopeIn, chSel, addrIn, enChk;
      UI.modal({
        title: rec ? `Edit Recipient · ${r.name}` : "Add Comms Recipient",
        body(b) {
          nameIn = h("input", { class: "field", type: "text", value: r.name || "", placeholder: "e.g. Meta Media Buyer" });
          roleSel = h("select", { class: "field" }, [
            ["founder", "Founder / Executive"],
            ["meta_buyer", "Meta Media Buyer"],
            ["google_buyer", "Google Media Buyer"],
            ["creative_ops", "Creative & Ops"],
          ].map(([v, l]) => h("option", { value: v, selected: r.role === v || null }, l)));
          scopeIn = h("input", { class: "field", type: "text", value: r.scope_label || "", placeholder: "What this person receives" });
          chSel = h("select", { class: "field" }, [
            ["in_app", "In-App Brief"],
            ["email", "Email"],
            ["slack", "Slack"],
            ["whatsapp", "WhatsApp"],
          ].map(([v, l]) => h("option", { value: v, selected: (r.channel || "in_app") === v || null }, l)));
          addrIn = h("input", { class: "field", type: "text", value: r.address || "", placeholder: "email / Slack #channel / WhatsApp number" });
          enChk = h("input", { type: "checkbox", checked: r.enabled !== false || null });

          b.append(
            h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px", marginBottom: "10px" } },
              h("div", { class: "cc-field" }, h("label", null, "Name"), nameIn),
              h("div", { class: "cc-field" }, h("label", null, "Brief role"), roleSel),
              h("div", { class: "cc-field" }, h("label", null, "Delivery channel"), chSel),
              h("div", { class: "cc-field" }, h("label", null, "Destination address"), addrIn)),
            h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } },
              h("div", { class: "cc-field" }, h("label", null, "Scope label"), scopeIn),
              h("label", { style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12.5px" } }, enChk, "Receive daily & EOD briefs"))
          );
        },
        actions: [
          { label: "Cancel", kind: "line" },
          {
            label: "Save recipient",
            kind: "primary",
            onClick: async () => {
              try {
                const res = await api("/api/desk/agents/recipient", {
                  method: "POST",
                  body: {
                    id: r.id,
                    name: nameIn.value.trim(),
                    role: roleSel.value,
                    scope_label: scopeIn.value.trim(),
                    channel: chSel.value,
                    address: addrIn.value.trim(),
                    enabled: enChk.checked,
                  },
                });
                S.data.config = res.config;
                toast(`Saved routing for ${res.recipient.name}.`, "ok");
                draw();
              } catch (e) { toast(e.message, "err"); return false; }
            },
          },
        ],
      });
    }

    function stat(label, n, href) {
      const st = { display: "inline-flex", gap: "4px", alignItems: "baseline", fontSize: "11.5px", color: "var(--muted)", textDecoration: "none" };
      const kids = [h("b", { style: { color: "var(--text)", fontWeight: "600" } }, String(n || 0)), h("span", null, label)];
      return href && n ? h("a", { class: "aos-stat", href, style: st }, ...kids) : h("span", { class: "aos-stat", style: st }, ...kids);
    }

    function agentCard(ag) {
      const b = (S.data.board || {})[ag.id] || {};
      const link = "#board?agent=" + encodeURIComponent(ag.id);
      const card = h("div", { class: ["aos-agent", ag.tier === "orchestrator" && "orch", ag.enabled === false && "off"] },
        h("div", { class: "aos-ag-top" }, h("span", { class: "aos-ag-name" }, ag.name),
          h("button", { type: "button", class: "btn text sm", onclick: () => openEditAgent(ag) }, "Edit")),
        h("div", { class: "aos-ag-meta" },
          h("span", null, ag.domain || ""), h("span", null, "· " + (ag.model || "no model")), h("span", null, "· " + (ag.schedule || "no schedule")),
          h("span", null, "· " + (AUTONOMY[ag.autonomy] || ag.autonomy || "")), ag.enabled === false ? h("span", null, "· off") : null),
        ag.mandate ? h("p", { class: "aos-ag-mandate" }, ag.mandate) : null,
        h("div", { class: "aos-stats", style: { display: "flex", flexWrap: "wrap", gap: "4px 12px", marginTop: "4px" } },
          stat("waiting", b.proposed, link), stat("working", (b.approved || 0) + (b.executing || 0), link), stat("done", b.done, link),
          stat("rejected", b.rejected, link), stat(b.rules === 1 ? "rule taught" : "rules taught", b.rules)),
        h("a", { class: "aos-link", href: link, style: { fontSize: "12px", color: "var(--text-2)" } }, "See its cards on the board →"));
      return card;
    }

    function draw() {
      const cfg = S.data.config || { agents: [], recipients: [] };
      const loop = S.data.loop || {};
      const others = Object.keys(S.data.board || {}).filter((id) => !cfg.agents.some((a) => a.id === id));
      const roster = h("section", { class: "aos-card" },
        h("div", { class: "aos-hd" },
          h("div", null, h("h3", null, "Agents"), h("p", { class: "aos-sub" },
            loop.never_run ? "The specialists have not been asked for ideas yet. Ask them from the board."
              : "Last asked for ideas " + (when(loop.generated_at) || "—") + ". Their proposals are cards on the board.")),
          h("a", { class: "btn line sm", href: "#board" }, "Open the board")),
        h("div", { class: "aos-spec-grid" }, cfg.agents.map(agentCard)),
        others.length ? h("p", { class: "aos-sub" }, "Also posting to the board: ",
          ...others.map((id, i) => [i ? ", " : "", h("a", { href: "#board?agent=" + encodeURIComponent(id) }, id.replace(/_/g, " "))]).flat()) : null);
      const recips = h("section", { class: "aos-card" },
        h("div", { class: "aos-hd" },
          h("div", null, h("h3", null, "Who gets the briefs"), h("p", { class: "aos-sub" }, "Each person gets the brief for their role. Nothing is sent from this screen.")),
          h("button", { type: "button", class: "btn line sm", onclick: () => openEditRecipient(null) }, "Add a person")),
        h("table", { class: "t aos-rec-table" },
          h("thead", null, h("tr", null, ["Name", "Role", "Receives", "Channel", ""].map((x) => h("th", null, x)))),
          h("tbody", null, (cfg.recipients || []).map((r) => h("tr", { class: r.enabled === false ? "off" : null },
            h("td", null, r.name), h("td", null, String(r.role || "").replace(/_/g, " ")), h("td", null, r.scope_label || ""),
            h("td", null, (CHANNEL[r.channel] || r.channel || "") + (r.address ? " · " + r.address : "")),
            h("td", null, h("button", { type: "button", class: "btn text sm", onclick: () => openEditRecipient(r) }, "Edit")))))));
      el.replaceChildren(roster, recips);
    }

    try { await load(); }
    catch (e) {
      K.emptyState(el, { art: "calm", title: "Could not load the agents: " + e.message, action: { label: "Retry", onClick: () => render(el, ctx) } });
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "agent-os",
    label: "Agents",
    icon: ICON,
    render,
    keywords: "agents roster models schedules specialists orchestrator comms recipients",
    about: "The agent roster: who does what, which model each uses, when it runs and who gets its briefs. Their proposals are cards on the Board.",
  });
})();
