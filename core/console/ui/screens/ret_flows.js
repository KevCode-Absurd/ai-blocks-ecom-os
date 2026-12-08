/* Flows (#ret-flows, #ret-flows/<flow key>): the flow plan in build order, one flow's trigger, filters, exits and steps
   as a timeline, Generate all messages, and Push flow to Klaviyo as a draft (preview, then confirm).
   Styles: screens/ret_flows.css (prefix rfl-); shared helpers from ret_overview.js (window.RetDesk). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;
  const R = () => window.RetDesk;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="12" r="2.5"/><path d="M6 8.5v7M8.3 7.2l7.4 3.6M8.3 16.8l7.4-3.6"/></svg>';
  const ABOUT = {
    title: "Flows",
    body: "The automated emails and messages the brand needs, in the order to build them for its stage. Pick a flow to see what starts it, who it skips, when it stops and every step with its timing and channel. Generate writes every message; push saves the flow to Klaviyo as a draft that nobody receives until you turn it on there.",
  };
  const CATEGORIES = ["beauty", "supplements", "fashion", "home", "food", "pet", "baby", "fitness", "jewelry"];
  const CHANNELS = [["email", "Email"], ["sms", "SMS"], ["whatsapp", "WhatsApp"], ["push", "Push"]];

  const S = { token: 0, plan: null, state: null, key: "", flow: null, msgs: new Map(), channels: null, category: "", busy: "" };
  let ROOT = null, CTX = null;

  const planFlows = () => R().arr(S.plan && (S.plan.flows || S.plan.recommended))
    .map((f, i) => ({ ...f, key: f.key || f.flow_key, order: f.build_order || i + 1 })).sort((a, b) => a.order - b.order);
  const blueprint = (key) => planFlows().find((f) => f.key === key) || null;
  const savedFor = (key) => R().arr(S.state && S.state.flows).filter((f) => f.flow_key === key)
    .sort((a, b) => String(b.updated_at || b.created_at || "").localeCompare(String(a.updated_at || a.created_at || "")))[0] || null;

  function delayText(st) {
    const hrs = Number(st.delay_hours || 0);
    const from = st.delay_from === "previous" ? "after the last step" : "after the trigger";
    if (!hrs) return st.index === 0 || st.delay_from !== "previous" ? "Right away" : "Right after the last step";
    if (hrs < 48) return `${Math.round(hrs * 10) / 10} hours ${from}`;
    const d = Math.floor(hrs / 24), h = Math.round(hrs - d * 24);
    if (!h) return `${d} days ${from}`;
    return `${d} days ${h} hours ${from}`;
  }
  const triggerText = (t) => {
    if (!t) return "Not set";
    if (typeof t === "string") return t;
    return [t.metric || t.list || t.name, t.type ? `(${t.type})` : ""].filter(Boolean).join(" ");
  };

  async function load() {
    const [plan, st] = await Promise.all([
      CTX.api("/api/desk/ret/flows/plan", { fresh: true }),
      CTX.api("/api/desk/ret/state", { fresh: true }).catch(() => ({})),
    ]);
    S.plan = plan || {};
    S.state = st || {};
  }

  async function selectFlow(key, { push = true } = {}) {
    S.key = key || "";
    S.flow = null;
    S.channels = null;
    if (push) { try { history.replaceState(null, "", `#ret-flows/${encodeURIComponent(S.key)}`); } catch (e) { /* ignore */ } }
    const saved = savedFor(S.key);
    if (saved && saved.id) {
      try {
        const f = await CTX.api(`/api/desk/ret/item?id=${encodeURIComponent(saved.id)}`, { fresh: true });
        if (f && (!f.kind || f.kind === "flow")) S.flow = f;
      } catch (e) { K.toast(e.message || "Could not open the saved flow.", "err"); }
    }
    draw();
    loadMessages();
  }

  /** fetch the SMS, WhatsApp and push messages of the open flow so their text shows inline */
  async function loadMessages() {
    const f = S.flow;
    if (!f) return;
    const refs = R().arr(f.steps).map((s) => s.message_ref).filter((r) => r && r.id && r.kind && r.kind !== "email" && !S.msgs.has(r.id));
    if (!refs.length) return;
    await Promise.all(refs.map(async (r) => {
      try { S.msgs.set(r.id, await CTX.api(`/api/desk/ret/item?id=${encodeURIComponent(r.id)}`, { fresh: true })); }
      catch (e) { S.msgs.set(r.id, { error: true }); }
    }));
    if (S.flow === f) draw();
  }

  async function generateAll() {
    if (!S.key) return;
    S.busy = "gen"; draw();
    try {
      const body = { flow_key: S.key };
      if (S.channels && S.channels.length) body.channels = S.channels;
      if (S.category) body.category = S.category;
      const f = await CTX.api("/api/desk/ret/flows/generate", { method: "POST", body });
      S.flow = f && f.flow ? f.flow : f;
      S.state = await CTX.api("/api/desk/ret/state", { fresh: true }).catch(() => S.state);
      S.plan = await CTX.api("/api/desk/ret/flows/plan", { fresh: true }).catch(() => S.plan);
      K.toast("Every message in this flow is written. Check each step.", "ok");
    } catch (e) { K.toast(e.message || "Could not build the flow.", "err"); }
    S.busy = ""; draw();
    loadMessages();
  }

  /* ---------------------------------------------------------------- plan list */
  function planCard() {
    const flows = planFlows();
    const stage = S.plan && (typeof S.plan.stage === "string" ? S.plan.stage : S.plan.stage && S.plan.stage.stage);
    const body = flows.length ? h("ol", { class: "rfl-plan" }, flows.map((f) => h("li", null,
      h("button", { type: "button", class: ["rfl-pi", f.key === S.key && "on"], "aria-current": f.key === S.key ? "true" : null, onclick: () => selectFlow(f.key) },
        h("span", { class: "rfl-n num" }, String(f.order)),
        h("span", { class: "rfl-pn" }, h("strong", null, R().noDash(f.name || R().humanize(f.key))),
          h("span", { class: "rfl-pm" }, R().flowStatus(f.status),
            f.min_stage ? h("small", { class: "rfl-stage" }, R().humanize(f.min_stage)) : null,
            f.tier ? h("small", { class: "ret-muted" }, `Tier ${f.tier}`) : null))))))
      : K.emptyState(null, { art: "inbox", title: "No flow plan yet", hint: "The plan needs the flow blueprints in knowledge/retention." });
    return K.card({ id: "rfl-plan", title: "Build order", sub: stage ? `Stage: ${R().humanize(stage)}` : "",
      help: "Build them top to bottom. The badge is the earliest stage a flow is worth building. Live runs on the platform now, Draft here is built on this desk, Missing is not built yet.",
      body });
  }

  /* ---------------------------------------------------------------- one flow */
  function stepNode(st, i) {
    const ref = st.message_ref || null;
    let msg = null;
    if (ref && ref.id) {
      if (ref.kind === "email") {
        msg = h("a", { class: "btn line sm", href: `#ret-email/${encodeURIComponent(ref.id)}` }, "Open in Email studio");
      } else {
        const m = S.msgs.get(ref.id);
        if (!m) msg = h("small", { class: "ret-muted" }, "Loading the message...");
        else if (m.error) msg = h("small", { class: "ret-muted" }, "Could not load this message.");
        else msg = messageText(m);
      }
    } else if (S.flow) {
      msg = h("small", { class: "ret-muted" }, "No message yet. Generate all messages.");
    }
    return h("li", { class: "rfl-step" },
      h("span", { class: "rfl-dot", "aria-hidden": "true" }),
      h("div", { class: "rfl-sb" },
        h("div", { class: "rfl-sh" },
          h("span", { class: "rfl-delay" }, delayText({ ...st, index: st.index ?? i })),
          K.chip(R().humanize(st.channel || "email"), "line"),
          st.framework ? h("small", { class: "ret-muted" }, R().humanize(st.framework)) : null),
        st.goal ? h("strong", { class: "rfl-goal" }, R().noDash(st.goal)) : null,
        st.condition ? h("small", { class: "ret-muted" }, `Only if: ${R().noDash(R().txt(st.condition))}`) : null,
        msg));
  }
  function messageText(m) {
    if (m.kind === "sms" || m.sms) return h("div", { class: "rfl-msg" }, h("p", null, R().noDash((m.sms && m.sms.text) || "")),
      h("a", { class: "btn text sm", href: `#ret-messages/${encodeURIComponent(m.id || "")}` }, "Edit on SMS, WhatsApp & push"));
    if (m.kind === "whatsapp" || m.whatsapp) {
      const w = m.whatsapp || {};
      return h("div", { class: "rfl-msg" }, w.header ? h("strong", null, R().noDash(R().txt(w.header))) : null,
        h("p", null, R().noDash(w.body || "")), w.footer ? h("small", { class: "ret-muted" }, R().noDash(w.footer)) : null,
        h("a", { class: "btn text sm", href: `#ret-messages/${encodeURIComponent(m.id || "")}` }, "Edit on SMS, WhatsApp & push"));
    }
    const p = m.push || {};
    return h("div", { class: "rfl-msg" }, h("strong", null, R().noDash(p.title || "")), h("p", null, R().noDash(p.body || "")),
      h("a", { class: "btn text sm", href: `#ret-messages/${encodeURIComponent(m.id || "")}` }, "Edit on SMS, WhatsApp & push"));
  }

  function channelPicker(bp) {
    if (!S.channels) {
      const fromSteps = [...new Set(R().arr((S.flow || bp || {}).steps).map((s) => s.channel).filter(Boolean))];
      S.channels = fromSteps.length ? fromSteps : ["email"];
    }
    return h("div", { class: "rfl-chans" }, CHANNELS.map(([v, label]) => {
      const box = h("input", { type: "checkbox", checked: S.channels.includes(v) || null });
      box.addEventListener("change", () => {
        const set = new Set(S.channels);
        if (box.checked) set.add(v); else set.delete(v);
        S.channels = CHANNELS.map((c) => c[0]).filter((c) => set.has(c));
      });
      return h("label", { class: "rfl-chan" }, box, h("span", null, label));
    }));
  }

  function flowCard() {
    const bp = blueprint(S.key);
    if (!S.key || (!bp && !S.flow)) {
      return K.card({ id: "rfl-flow", title: "Flow", body: K.emptyState(null, { art: "inbox", title: "Pick a flow from the build order" }) });
    }
    const f = S.flow || bp;
    const steps = R().arr(f.steps);
    const cat = S.category || (S.plan && S.plan.category) || "";
    const note = bp && bp.category_notes && cat ? bp.category_notes[cat] : "";
    const catSel = R().select(CATEGORIES, S.category, (v) => { S.category = v; draw(); }, { auto: "Category: auto" });
    const replen = S.key === "replenishment" && S.plan && S.plan.replenishment_days;
    const facts = h("dl", { class: "rfl-facts" },
      h("div", null, h("dt", null, "Starts when"), h("dd", null, R().noDash(triggerText(f.trigger)))),
      h("div", null, h("dt", null, "Skips people who"), h("dd", null, R().arr(f.filters).length ? R().arr(f.filters).map((x) => R().noDash(R().txt(x))).join("; ") : "No filter")),
      h("div", null, h("dt", null, "Stops when"), h("dd", null, R().arr(f.exit_conditions).length ? R().arr(f.exit_conditions).map((x) => R().noDash(R().txt(x))).join("; ") : "Runs to the end")),
      f.goal || (bp && bp.goal) ? h("div", null, h("dt", null, "Goal"), h("dd", null, R().noDash(f.goal || bp.goal))) : null,
      replen ? h("div", null, h("dt", null, "Refill timing"), h("dd", null, typeof replen === "object" ? R().txt(replen.days ?? replen.value ?? JSON.stringify(replen)) + " days" : `${replen} days`)) : null);
    const gen = h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy || null, onclick: generateAll },
      S.busy === "gen" ? "Writing..." : (S.flow ? "Generate all messages again" : "Generate all messages"));
    const push = S.flow ? h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || null,
      onclick: () => R().push(CTX, { platform: "klaviyo", objectType: "flow", objectId: S.flow.id, title: "Push flow to Klaviyo as draft",
        onDone: async () => { S.plan = await CTX.api("/api/desk/ret/flows/plan", { fresh: true }).catch(() => S.plan); draw(); } }) },
    "Push flow to Klaviyo as draft") : null;
    return K.card({ id: "rfl-flow", title: R().noDash(f.name || R().humanize(S.key)),
      sub: S.flow ? `Built ${R().when(S.flow.updated_at || S.flow.created_at)}` : "Blueprint, not built yet",
      help: "What starts this flow, who it skips, what stops it, and each step with its wait time and channel. SMS, WhatsApp and push steps show their words here; email steps open in the Email studio.",
      tools: [push, gen],
      body: h("div", { class: "rfl-body" },
        facts,
        h("div", { class: "rfl-opts" },
          h("span", { class: "ret-muted" }, "Channels"), channelPicker(bp), catSel),
        note ? h("p", { class: "rfl-note" }, h("strong", null, `${R().humanize(cat)}: `), R().noDash(note)) : null,
        steps.length ? h("ol", { class: "rfl-steps" }, steps.map(stepNode)) : h("p", { class: "ret-muted" }, "No steps in this blueprint."),
        S.flow ? h("div", { class: "rfl-src" }, R().sources(S.flow)) : null) });
  }

  function header() {
    const flows = planFlows();
    const live = flows.filter((f) => String(f.status || "").startsWith("live")).length;
    const drafts = flows.filter((f) => String(f.status || "").startsWith("draft")).length;
    const missing = flows.length - live - drafts;
    const stage = S.plan && (typeof S.plan.stage === "string" ? S.plan.stage : S.plan.stage && S.plan.stage.stage);
    return K.takeaway({
      verdict: !flows.length ? "neutral" : missing === 0 ? "good" : "attention",
      status: stage ? `Stage: ${R().humanize(stage)}` : "Flow plan",
      numbers: [
        { id: "rfl-live", label: "Live", value: String(live), sub: "on the platform" },
        { id: "rfl-draft", label: "Draft here", value: String(drafts), sub: "not pushed" },
        { id: "rfl-miss", label: "Missing", value: String(Math.max(0, missing)), sub: "to build" },
      ],
    });
  }

  function draw() {
    if (!ROOT || !S.plan) return;
    ROOT.replaceChildren(header(), h("div", { class: "rfl-grid" }, planCard(), flowCard()));
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    if (!R()) { K.emptyState(el, { art: "plug", title: "Flows could not start", hint: "ret_overview.js did not load. Reload the page." }); return; }
    try { await load(); } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load Flows", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    const want = ctx.params && ctx.params[0] ? decodeURIComponent(ctx.params[0]) : "";
    const first = planFlows()[0];
    await selectFlow(want || S.key || (first && first.key) || "", { push: false });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "ret-flows",
    label: "Flows",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "flows welcome abandoned cart checkout browse post purchase review winback vip sunset replenishment klaviyo automation",
  });
})();
