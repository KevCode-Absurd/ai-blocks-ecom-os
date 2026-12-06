/* Agent Command (#agent-os): Specialist Agents -> Orchestrator -> Comms Agent + Closed Daily Loop. */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt, toast } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="18" r="2.5"/><circle cx="19" cy="18" r="2.5"/><path d="M10.8 7.2 6.3 15.8M13.2 7.2l4.5 8.6M7.5 18h9"/></svg>';

  const S = {
    role: "founder",
    data: null,
  };

  async function render(el, ctx) {
    const api = ctx.api || UI.api;
    el.classList.add("aos-shell");
    K.skeleton(el, "dashboard");

    async function load() {
      S.data = await api("/api/desk/agents/overview");
      draw();
    }

    async function runCycle(btn) {
      if (btn) { btn.disabled = true; btn.textContent = "Running cycle…"; }
      try {
        const r = await api("/api/desk/agents/run-cycle", { method: "POST", body: {} });
        if (S.data) S.data.loop = r.loop;
        toast("Orchestrator & Comms cycle refreshed with live Simulator replies.", "ok");
        draw();
      } catch (e) {
        toast(e.message, "err");
      } finally {
        if (btn && btn.isConnected) { btn.disabled = false; btn.textContent = "Run Orchestrator Cycle"; }
      }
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

    async function decideAction(actionId, decision) {
      let reason = "";
      if (decision === "rejected") {
        reason = prompt("Why dismiss this? (Saved to Orchestrator memory so agents learn):") || "";
      }
      try {
        const r = await api("/api/desk/agents/feedback", {
          method: "POST",
          body: { kind: "decision", action_id: actionId, decision, reason },
        });
        S.data.loop = r.loop;
        toast(decision === "approved" ? "Approved & logged to Orchestrator ledger." : "Dismissed — feedback saved to agent memory.", "ok");
        draw();
      } catch (e) { toast(e.message, "err"); }
    }

    function draw() {
      const cfg = (S.data && S.data.config) || { agents: [], recipients: [] };
      const loop = (S.data && S.data.loop) || { prioritized_actions: [], role_briefs: {}, yesterday: {}, eod_feedback: [] };
      const agents = cfg.agents || [];
      const specialists = agents.filter((a) => a.tier === "specialist");
      const orch = agents.find((a) => a.tier === "orchestrator");
      const comms = agents.find((a) => a.tier === "comms");
      const briefs = loop.role_briefs || {};
      const activeBrief = briefs[S.role] || briefs.founder || { yesterday_points: [], executed_yesterday: [], proposed_today: [], concise_headline: "" };
      const waitingActions = (loop.prioritized_actions || []).filter((a) => a.status === "waiting");
      const totalStake = waitingActions.reduce((s, a) => s + (+a.monthly_impact || 0), 0);

      const header = K.takeaway({
        verdict: waitingActions.length ? "attention" : "good",
        status: `${specialists.filter((a) => a.enabled).length} specialists → Orchestrator → Comms`,
        numbers: [
          { id: "aos-spec", label: "Specialists", value: `${specialists.filter((a) => a.enabled).length}/${specialists.length}`, sub: "1 per channel" },
          { id: "aos-prop", label: "Prioritized today", value: String(waitingActions.length), sub: `${(loop.prioritized_actions || []).length} total ranked` },
          { id: "aos-stake", label: "Profit at stake", num: totalStake, fmt: (v) => fmt.inr(v) + "/mo", sub: "Simulator scored" },
          { id: "aos-rec", label: "Comms routes", value: String((cfg.recipients || []).filter((r) => r.enabled).length), sub: "role-scoped briefs" },
        ],
        action: { label: "Run Orchestrator Cycle", onClick: (e) => runCycle(e && e.currentTarget) },
      });

      // 1. Visual 3-Tier Editable Architecture Card
      const agentTile = (ag, extraCls = "") => h("button", {
        type: "button",
        class: ["aos-agent", extraCls, !ag.enabled && "off"],
        onclick: () => openEditAgent(ag),
      },
      h("div", { class: "aos-ag-top" },
        h("span", { class: "aos-ag-name" }, ag.name),
        h("span", { class: ["aos-pill", ag.enabled ? "ok" : null] }, ag.enabled ? ag.autonomy : "off")),
      h("div", { class: "aos-ag-meta" }, h("span", null, ag.domain), h("span", null, "·"), h("span", null, ag.schedule)),
      h("div", { class: "aos-ag-mandate" }, ag.mandate));

      const topoCard = h("section", { class: "aos-card" },
        h("div", { class: "aos-hd" },
          h("div", null,
            h("h3", null, "Multi-Agent Architecture (Click any agent to edit)"),
            h("p", { class: "aos-sub" }, "Each domain has one dedicated Specialist. Only the Orchestrator ranks priorities; only the Comms Agent talks to people.")),
          h("a", { class: "btn line sm", href: "#control-center" }, "Edit APIs, .env & MCPs →")),
        h("div", { class: "aos-topo" },
          h("div", { class: "aos-tier" },
            h("div", { class: "aos-tier-h" }, h("span", null, "1 · Specialist Agents"), h("span", null, `${specialists.length} domains`)),
            h("div", { class: "aos-spec-grid" }, specialists.map((a) => agentTile(a)))),
          h("div", { class: "aos-tier" },
            h("div", { class: "aos-tier-h" }, h("span", null, "2 · Coordinator"), h("span", null, "Ranks by ₹ + Sim")),
            orch ? agentTile(orch, "orch") : null,
            h("div", { style: { fontSize: "11.5px", color: "var(--muted)", marginTop: "auto", padding: "8px", borderRadius: "6px", background: "var(--panel)", border: "1px solid var(--line)" } },
              "Merges every specialist's findings, attaches 30d Simulator forecasts, resolves cross-channel conflicts, and hands one ranked packet to Comms.")),
          h("div", { class: "aos-tier" },
            h("div", { class: "aos-tier-h" }, h("span", null, "3 · Comms Agent"), h("span", null, "Pure routing")),
            comms ? agentTile(comms) : null,
            h("div", { style: { fontSize: "11.5px", color: "var(--muted)", marginTop: "auto", padding: "8px", borderRadius: "6px", background: "var(--panel)", border: "1px solid var(--line)" } },
              "Routes Meta items to the Meta Media Buyer, Google items to the Google Media Buyer, and blended P&L + top moves to the Founder."))));

      // 2. Closed Daily Loop & Role-Routed Comms Preview
      const roleTabs = h("div", { class: "aos-roles", role: "tablist" }, [
        ["founder", "Founder Brief"],
        ["meta_buyer", "Meta Media Buyer"],
        ["google_buyer", "Google Media Buyer"],
        ["creative_ops", "Creative & Ops"],
      ].map(([rk, lbl]) => h("button", {
        type: "button",
        role: "tab",
        class: ["aos-role", S.role === rk && "on"],
        onclick: () => { S.role = rk; draw(); },
      }, lbl)));

      const ydayBox = h("div", { class: "aos-box" },
        h("div", { class: "aos-box-h" },
          h("h4", null, `1 · What Happened Yesterday (${activeBrief.day || "latest"})`),
          h("span", { class: "aos-pill" }, activeBrief.recipient || S.role)),
        (activeBrief.yesterday_points && activeBrief.yesterday_points.length)
          ? h("ul", { class: "aos-bullets" }, activeBrief.yesterday_points.map((pt) => h("li", null, pt)))
          : h("p", { class: "aos-sub" }, "No synced performance points yet for this role."));

      const execBox = h("div", { class: "aos-box" },
        h("div", { class: "aos-box-h" },
          h("h4", null, "2 · What Agents Did Yesterday"),
          h("span", { class: "aos-pill" }, `${(activeBrief.executed_yesterday || []).length} logged`)),
        (activeBrief.executed_yesterday && activeBrief.executed_yesterday.length)
          ? h("ul", { class: "aos-bullets" }, activeBrief.executed_yesterday.map((ex) =>
              h("li", null, h("b", null, ex.status.toUpperCase()), " ", ex.id, ex.note ? ` — ${ex.note}` : "", h("span", { style: { color: "var(--muted)" } }, ` (${ex.at})`))))
          : h("p", { class: "aos-sub" }, "No live changes executed yesterday (dry run or waiting on owner approval). Every approved decision is logged here automatically."));

      const propList = (activeBrief.proposed_today || []).length
        ? h("div", { class: "aos-actions" }, (activeBrief.proposed_today || []).map((a, idx) => {
            const prCls = String(a.priority || "P2").toLowerCase();
            const sim = a.simulator_reply || {};
            const decided = a.status === "approved" || a.status === "rejected" || a.status === "held";
            return h("div", { class: ["aos-act-card", prCls] },
              h("div", { class: "aos-act-top" },
                h("div", null,
                  h("div", { class: "aos-act-title" }, `${idx + 1}. ${a.title}`),
                  h("div", { class: "aos-act-why" }, a.why)),
                h("div", { class: "aos-pills" },
                  h("span", { class: ["aos-pill", prCls] }, a.priority || "P2"),
                  h("span", { class: "aos-pill" }, a.specialist_name || a.specialist_id),
                  a.monthly_impact > 0 ? h("span", { class: "aos-pill ok num" }, `${fmt.inr(a.monthly_impact)}/mo`) : null,
                  sim.fatigue_half_life_days ? h("span", { class: "aos-pill num" }, `~${sim.fatigue_half_life_days}d half-life`) : null,
                  decided ? h("span", { class: ["aos-pill", a.status === "approved" ? "ok" : null] }, a.status) : null)),
              sim.summary ? h("div", { class: "aos-sim-reply" },
                h("span", null, sim.summary),
                h("span", { class: "aos-pill" }, `Confidence: ${sim.confidence || "Medium"}`)) : null,
              h("div", { class: "aos-btns" },
                !decided ? h("button", { type: "button", class: "btn primary sm", onclick: () => decideAction(a.id, "approved") }, "Approve") : null,
                !decided ? h("button", { type: "button", class: "btn line sm", onclick: () => decideAction(a.id, "rejected") }, "Dismiss + Teach") : null,
                h("a", { class: "btn text sm", href: a.next_route || "#simulator" }, "Inspect in Simulator →")));
          }))
        : h("p", { class: "aos-sub" }, "Nothing pending for this role right now.");

      // Stage 14: Natural-Language Reply Bar + Live Comms Delivery
      const nlReplyIn = h("input", { class: "field", type: "text", placeholder: 'Reply to Comms Agent (e.g. "YES 1 2, hold 3, reject 4")' });
      const nlReplyBar = h("div", { style: { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap", marginTop: "10px" } },
        h("div", { style: { flex: "1", minWidth: "240px" } }, nlReplyIn),
        h("button", {
          type: "button", class: "btn primary sm",
          onclick: async () => {
            if (!nlReplyIn.value.trim()) { toast("Type a reply like 'YES 1, hold 2'.", "warn"); return; }
            try {
              const r = await api("/api/desk/agents/comms/reply", { method: "POST", body: { text: nlReplyIn.value.trim(), role: S.role } });
              S.data.loop = r.loop;
              toast(r.message, "ok");
              draw();
            } catch (e) { toast(e.message, "err"); }
          },
        }, "Execute Reply"),
        h("button", {
          type: "button", class: "btn line sm",
          onclick: async (ev) => {
            const btn = ev.currentTarget;
            if (btn) btn.disabled = true;
            try {
              const r = await api("/api/desk/agents/comms/deliver", { method: "POST", body: { role: S.role } });
              toast(r.receipt?.note || "Brief delivered.", "ok", { ms: 5000 });
            } catch (e) { toast(e.message, "err"); }
            finally { if (btn && btn.isConnected) btn.disabled = false; }
          },
        }, `Send ${activeBrief.recipient || "Role"} Brief`));

      // Stage 15: EOD Calibration Strip
      const cal = loop.calibration || null;
      const calRow = h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "10px", flexWrap: "wrap", paddingTop: "6px", borderTop: "1px solid var(--line)" } },
        h("span", { class: "aos-sub num" },
          cal
            ? `Calibration (${cal.day || "latest"}): ${cal.accuracy_pct}% forecast accuracy · MAE ${cal.mae_roas}× ROAS · Specialist weight ${cal.confidence_weight}`
            : "Run EOD Calibration to compare yesterday's Simulator forecasts against actual warehouse ROAS and tune agent weights."),
        h("button", {
          type: "button", class: "btn line sm",
          onclick: async (ev) => {
            const btn = ev.currentTarget;
            if (btn) btn.disabled = true;
            try {
              const r = await api("/api/desk/agents/calibrate", { method: "POST", body: {} });
              S.data.loop = r.loop;
              S.data.config = r.config;
              toast(`Calibrated: ${r.calibration.accuracy_pct}% accuracy (MAE ${r.calibration.mae_roas}×).`, "ok");
              draw();
            } catch (e) { toast(e.message, "err"); }
            finally { if (btn && btn.isConnected) btn.disabled = false; }
          },
        }, "Calibrate EOD Model"));

      // 4. EOD Recap & Feedback Capture
      const workedIn = h("input", { class: "field", type: "text", placeholder: "What worked today? (e.g. UGC video scaled cleanly at 7.2×)" });
      const didntIn = h("input", { class: "field", type: "text", placeholder: "What didn't work? (e.g. Broad carousel fatigued early)" });
      const eodBox = h("div", { class: "aos-box" },
        h("div", { class: "aos-box-h" },
          h("h4", null, "4 · End-of-Day Recap, Calibration & Feedback Loop"),
          h("span", { class: "aos-pill" }, `${(loop.eod_feedback || []).length} entries`)),
        h("div", { class: "aos-eod-form" },
          h("div", { class: "cc-field" }, h("label", null, "What worked today"), workedIn),
          h("div", { class: "cc-field" }, h("label", null, "What didn't work / feedback for tomorrow"), didntIn),
          h("button", {
            type: "button",
            class: "btn primary sm",
            onclick: async () => {
              if (!workedIn.value.trim() && !didntIn.value.trim()) { toast("Enter an EOD note first.", "warn"); return; }
              try {
                const r = await api("/api/desk/agents/feedback", {
                  method: "POST",
                  body: { kind: "eod", what_worked: workedIn.value.trim(), what_didnt: didntIn.value.trim() },
                });
                S.data.loop = r.loop;
                toast("EOD feedback saved — Orchestrator will weigh this tomorrow.", "ok");
                draw();
              } catch (e) { toast(e.message, "err"); }
            },
          }, "Log EOD Recap")),
        calRow,
        (loop.eod_feedback && loop.eod_feedback.length)
          ? h("ul", { class: "aos-bullets" }, loop.eod_feedback.slice().reverse().slice(0, 4).map((e) =>
              h("li", null,
                h("b", null, e.day), ": ",
                e.what_worked ? `Worked: ${e.what_worked}. ` : "",
                e.what_didnt ? `Didn't work: ${e.what_didnt}.` : "")))
          : null);

      const dailyCard = h("section", { class: "aos-card" },
        h("div", { class: "aos-hd" },
          h("div", null,
            h("h3", null, "Comms Agent · Daily Closed-Loop Brief"),
            h("p", { class: "aos-sub" }, activeBrief.concise_headline || "Crisp daily brief scoped strictly to each role.")),
          roleTabs),
        h("div", { class: "aos-loop-grid" }, ydayBox, execBox),
        h("div", { class: "aos-box" },
          h("div", { class: "aos-box-h" },
            h("h4", null, "3 · Today's Prioritized Actions + Simulator Reply"),
            h("span", { class: "aos-pill" }, `${(activeBrief.proposed_today || []).length} moves`)),
          propList,
          nlReplyBar),
        eodBox);

      // 3. Editable Comms Routing Table
      const recCard = h("section", { class: "aos-card" },
        h("div", { class: "aos-hd" },
          h("div", null,
            h("h3", null, "Comms Agent Routing (Who Gets What)"),
            h("p", { class: "aos-sub" }, "Meta reports go to the Meta Media Buyer, Google reports to the Google Media Buyer, and blended P&L to the Founder.")),
          h("button", { type: "button", class: "btn line sm", onclick: () => openEditRecipient(null) }, "+ Add Recipient")),
        h("table", { class: "aos-rec-table" },
          h("thead", null, h("tr", null, ["Recipient", "Role Scope", "Channel", "Destination", "Status", ""].map((t) => h("th", null, t)))),
          h("tbody", null, (cfg.recipients || []).map((r) =>
            h("tr", null,
              h("td", null, h("b", null, r.name)),
              h("td", null, r.scope_label || r.role),
              h("td", null, h("span", { class: "aos-pill" }, r.channel || "in_app")),
              h("td", null, r.address || h("span", { style: { color: "var(--muted)" } }, "In-app brief")),
              h("td", null, h("span", { class: ["aos-pill", r.enabled ? "ok" : null] }, r.enabled ? "Active" : "Paused")),
              h("td", { style: { textAlign: "right" } }, h("button", { type: "button", class: "btn text sm", onclick: () => openEditRecipient(r) }, "Edit")))))));

      el.replaceChildren(header, topoCard, dailyCard, recCard);
    }

    try {
      await load();
    } catch (e) {
      el.replaceChildren();
      K.emptyState(el, { art: "calm", title: "Could not load Agent Command: " + e.message, action: { label: "Retry", onClick: () => render(el, ctx) } });
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "agent-os",
    label: "Agent Command",
    icon: ICON,
    render,
    keywords: "orchestrator comms specialist agents meta google daily brief yesterday simulator feedback",
    about: "Manage dedicated Specialist Agents (Meta, Google, Store, Retention, Creative, Simulator), the Orchestrator Coordinator, and the role-routed Comms Agent Daily Loop.",
  });
})();
