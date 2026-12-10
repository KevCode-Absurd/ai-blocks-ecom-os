/* Flows (#ret-flows, #ret-flows/<flow key>): the flow plan in build order, one flow's trigger, filters, exits and steps
   as a timeline, Generate all messages, and Push flow to Klaviyo as a draft (preview, then confirm).
   Repeat buyers (10 Dec): the Collectors and Gifters segments from store orders (masked customers), each flow's email
   and WhatsApp sequences side by side, Write with AI, Ask to send (a Board approval card) and Push as draft.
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

  const S = { token: 0, plan: null, state: null, key: "", flow: null, msgs: new Map(), channels: null, category: "", busy: "",
    rb: null, rbKey: "collector_next_piece", rbBusy: "" };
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
    S.rb = await CTX.api("/api/desk/ret/repeat", { fresh: true }).catch((e) => ({ error: e.message || "Could not load repeat buyers." }));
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

  /* ---------------------------------------------------------------- repeat buyers: collectors and gifters */
  const RB_FLOWS = [["collector_next_piece", "Collectors: the next piece"], ["gifter_occasion", "Gifters: the next occasion"]];
  const rbFlow = () => R().arr(S.rb && S.rb.flows).find((f) => f.flow_key === S.rbKey) || null;
  const dateText = (iso) => {
    if (!iso) return "";
    const d = new Date(`${iso}T00:00:00`);
    return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  };

  async function rbReload() {
    S.rb = await CTX.api("/api/desk/ret/repeat", { fresh: true }).catch(() => S.rb);
  }

  async function rbWrite() {
    S.rbBusy = "write"; draw();
    try {
      await CTX.api("/api/desk/ret/repeat/write", { method: "POST", body: { flow_key: S.rbKey } });
      await rbReload();
      const f = rbFlow() || {};
      const off = [f.email, f.whatsapp].some((c) => c && c.state === "needs_writer");
      K.toast(off ? "The writer was not reachable, so nothing was written. See the note in each column." : "Both sequences are written. Read every message before you ask to send.", off ? "warn" : "ok");
    } catch (e) { K.toast(e.message || "Could not write the messages.", "err"); }
    S.rbBusy = ""; draw();
  }

  async function rbAsk() {
    const f = rbFlow() || {};
    const chans = ["email", "whatsapp"].filter((c) => f[c] && f[c].state === "written");
    if (!chans.length) { K.toast("Write the messages first.", "warn"); return; }
    S.rbBusy = "ask"; draw();
    try {
      const r = await CTX.api("/api/desk/ret/repeat/ask", { method: "POST", body: { flow_key: S.rbKey, channel: chans.length === 2 ? "both" : chans[0] } });
      K.toast(R().noDash((r && r.message) || "Approval card posted. Nothing was sent."), "ok", { action: { label: "Open Board", onClick: () => { location.hash = "#board"; } } });
    } catch (e) { K.toast(e.message || "Could not post the approval card.", "err"); }
    S.rbBusy = ""; draw();
  }

  /** push each draft in turn through the shared preview-then-confirm modal; nothing is sent to customers */
  function rbPush(channel) {
    const f = rbFlow() || {};
    const c = f[channel] || {};
    const list = channel === "email"
      ? [c.flow_id ? { platform: "klaviyo", objectType: "flow", objectId: c.flow_id, title: "Push the email flow to Klaviyo as a draft" } : null,
        ...R().arr(c.campaign_email_ids).map((id) => ({ platform: "klaviyo", objectType: "email", objectId: id, title: "Push the dated email to Klaviyo as a draft campaign" }))].filter(Boolean)
      : R().arr(c.steps).filter((s) => s.message_id).map((s) => ({ platform: "whatsapp", objectType: "whatsapp", objectId: s.message_id, title: `Submit WhatsApp step ${s.step} for Meta's review` }));
    if (!list.length) { K.toast("Write the messages first.", "warn"); return; }
    const next = (i) => { if (i < list.length) R().push(CTX, { ...list[i], onDone: () => next(i + 1) }); };
    next(0);
  }

  function rbSegment(seg, kind) {
    if (!seg) return null;
    const isC = kind === "collectors";
    const facts = isC
      ? [seg.median_gap_days ? `They usually come back every ${seg.median_gap_days} days.` : "",
        seg.due_now ? `${seg.due_now} are due for their next message now.` : "",
        R().arr(seg.top_lines).length ? `Lines they collect: ${R().arr(seg.top_lines).map((l) => `${R().noDash(l.line)} (${l.customers})`).join(", ")}.` : ""]
      : [R().arr(seg.signals_seen).length ? `Gift signs found: ${R().arr(seg.signals_seen).map((x) => `${R().noDash(x.signal)} (${x.customers})`).join(", ")}.` : "",
        seg.next_occasion ? `Next big gifting day: ${R().noDash(seg.next_occasion.name)} on ${dateText(seg.next_occasion.date)}. The reminder goes on ${dateText(seg.next_occasion.remind_on)}.` : "No upcoming gifting day was found for this market."];
    const rows = R().arr(seg.samples);
    const table = rows.length ? h("table", { class: "rfl-rb-table" },
      h("thead", null, h("tr", null, h("th", null, "Customer"), h("th", null, "Why they are here"), h("th", null, isC ? "Next message" : "Next reminder"))),
      h("tbody", null, rows.map((r) => h("tr", null,
        h("td", { class: "num" }, R().noDash(r.ref)),
        h("td", null, R().noDash(r.why)),
        h("td", null, isC ? [dateText(r.next_message_on), " ", r.status === "due now" ? R().dot("Due now", "draft") : null]
          : dateText(r.thank_you_on || r.same_date_reminder_on) + (r.thank_you_on ? " (thank-you)" : " (same date next year)"))))))
      : h("p", { class: "ret-muted" }, "Nobody in this group yet.");
    return h("div", { class: "rfl-rb-seg" },
      h("div", { class: "rfl-rb-segh" }, h("strong", null, isC ? "Collectors" : "Gifters"), h("span", { class: "rfl-rb-count num" }, String(seg.count || 0))),
      h("p", { class: "ret-muted" }, R().noDash(seg.rule || "")),
      facts.filter(Boolean).map((t) => h("p", { class: "rfl-rb-fact" }, t)),
      table,
      rows.length && (seg.count || 0) > rows.length ? h("small", { class: "ret-muted" }, `Showing ${rows.length} of ${seg.count}.`) : null);
  }

  function rbStepEmail(s) {
    return h("li", { class: "rfl-rb-step" },
      h("div", { class: "rfl-sh" }, h("strong", null, `Email ${s.step}`), s.campaign ? K.chip("Dated email", "line") : null),
      h("small", { class: "ret-muted" }, R().noDash(s.timing || "")),
      h("small", null, R().noDash(s.goal || "")),
      s.subject ? h("div", { class: "rfl-msg" },
        h("strong", null, R().noDash(s.subject)),
        s.preview_text ? h("small", { class: "ret-muted" }, R().noDash(s.preview_text)) : null,
        s.heading ? h("strong", null, R().noDash(s.heading)) : null,
        h("p", null, R().noDash(s.body || "")),
        s.cta_label ? h("span", { class: "rfl-rb-btn" }, R().noDash(s.cta_label)) : null,
        s.email_id ? h("a", { class: "btn text sm", href: `#ret-email/${encodeURIComponent(s.email_id)}` }, "Open in Email studio") : null)
        : h("small", { class: "ret-muted" }, "Not written yet."),
      R().arr(s.errors).length ? R().checks({ errors: s.errors, warnings: [] }) : null);
  }

  function rbStepWa(s) {
    return h("li", { class: "rfl-rb-step" },
      h("div", { class: "rfl-sh" }, h("strong", null, `WhatsApp ${s.step}`), K.chip(s.category === "UTILITY" ? "Utility" : "Marketing", "line")),
      h("small", { class: "ret-muted" }, R().noDash(s.timing || "")),
      h("small", null, R().noDash(s.goal || "")),
      s.body ? h("div", { class: "rfl-msg" },
        h("p", null, R().noDash(s.body)),
        s.footer ? h("small", { class: "ret-muted" }, R().noDash(s.footer)) : null,
        R().arr(s.buttons).length ? h("div", { class: "rfl-rb-btns" }, R().arr(s.buttons).map((b) => h("span", { class: "rfl-rb-btn" }, R().noDash(b)))) : null,
        h("small", { class: "ret-muted" }, `Fills in: ${R().arr(s.variables).map((v, i) => `{{${i + 1}}} ${v}`).join(", ")}`),
        s.message_id ? h("a", { class: "btn text sm", href: `#ret-messages/${encodeURIComponent(s.message_id)}` }, "Edit on SMS, WhatsApp & push") : null)
        : h("small", { class: "ret-muted" }, "Not written yet."),
      R().arr(s.errors).length ? R().checks({ errors: s.errors, warnings: [] }) : null);
  }

  function rbColumn(f, channel) {
    const c = f[channel] || {};
    const isWa = channel === "whatsapp";
    const state = c.state === "written" ? R().dot("Written", "ok") : c.state === "needs_writer" ? R().dot("Needs the writer", "miss") : R().dot("Not written", "");
    const push = c.state === "written" ? h("button", { type: "button", class: "btn line sm", disabled: !!S.rbBusy || null, onclick: () => rbPush(channel) },
      isWa ? "Push as draft (submit for review)" : "Push as draft to Klaviyo") : null;
    return h("div", { class: "rfl-rb-col" },
      h("div", { class: "rfl-rb-colh" }, h("strong", null, isWa ? "WhatsApp sequence" : "Email sequence"), state, h("span", { class: "grow" }), push),
      c.state === "needs_writer" && c.error ? h("p", { class: "rfl-note" }, R().noDash(c.error)) : null,
      isWa ? h("ul", { class: "rfl-rb-rules" }, R().arr(f.whatsapp_rules).map((r) => h("li", null, R().noDash(r)))) : null,
      h("ol", { class: "rfl-rb-steps" }, R().arr(c.steps).map(isWa ? rbStepWa : rbStepEmail)),
      R().arr(c.notes).length ? h("ul", { class: "rfl-rb-rules" }, R().arr(c.notes).map((n) => h("li", null, R().noDash(n)))) : null);
  }

  function repeatCard() {
    if (!S.rb) return null;
    if (S.rb.error) {
      return K.card({ id: "rfl-rb", title: "Repeat buyers", body: h("p", { class: "ret-muted" }, R().noDash(S.rb.error)) });
    }
    const seg = S.rb.segments || {};
    const f = rbFlow();
    const tabs = h("div", { class: "rfl-rb-tabs", role: "tablist" }, RB_FLOWS.map(([k, label]) =>
      h("button", { type: "button", role: "tab", class: ["rfl-pi", k === S.rbKey && "on"], "aria-selected": k === S.rbKey ? "true" : "false",
        onclick: () => { S.rbKey = k; draw(); } }, label)));
    const written = f && ["email", "whatsapp"].some((c) => f[c] && f[c].state === "written");
    const write = h("button", { type: "button", class: "btn primary sm", disabled: !!S.rbBusy || null, onclick: rbWrite },
      S.rbBusy === "write" ? "Writing..." : (written ? "Write with AI again" : "Write with AI"));
    const ask = h("button", { type: "button", class: "btn line sm", disabled: !!S.rbBusy || !written || null, onclick: rbAsk,
      title: written ? "Posts an approval card on the Board. Nothing is sent." : "Write the messages first." }, S.rbBusy === "ask" ? "Asking..." : "Ask to send");
    const flowBody = f ? h("div", { class: "rfl-body" },
      h("dl", { class: "rfl-facts" },
        h("div", null, h("dt", null, "Who gets it"), h("dd", null, `${f.segment_size || 0} ${f.segment === "gifters" ? "gifters" : "collectors"}`)),
        h("div", null, h("dt", null, "Goal"), h("dd", null, R().noDash(f.goal || ""))),
        h("div", null, h("dt", null, "Skips people who"), h("dd", null, R().arr(f.filters).map((x) => R().noDash(R().txt(x))).join("; ") || "No filter"))),
      h("div", { class: "rfl-rb-cols" }, rbColumn(f, "email"), rbColumn(f, "whatsapp"))) : null;
    return K.card({ id: "rfl-rb", title: "Repeat buyers",
      sub: `From ${R().noDash(seg.source || "store orders")}${seg.market_label ? `, ${seg.market_label}` : ""}`,
      help: "People who already bought, in two groups. Collectors come back for more from the same line. Gifters buy for someone else. AI writes every message and the Brand Brain checks the facts. Nothing is sent from here: Ask to send puts an approval card on the Board, and Push as draft only makes drafts and templates for review.",
      tools: [ask, write],
      body: h("div", { class: "rfl-body" },
        h("p", { class: "ret-safe" }, h("strong", null, "Nothing is sent from this screen. "), "Customers show as short masked references. Email addresses and phone numbers never show here."),
        h("div", { class: "rfl-rb-segs" }, rbSegment(seg.collectors, "collectors"), rbSegment(seg.gifters, "gifters")),
        R().arr(seg.notes).length ? h("ul", { class: "rfl-rb-rules" }, R().arr(seg.notes).map((n) => h("li", null, R().noDash(n)))) : null,
        tabs, flowBody) });
  }

  function draw() {
    if (!ROOT || !S.plan) return;
    ROOT.replaceChildren(header(), h("div", { class: "rfl-grid" }, planCard(), flowCard()), repeatCard() || "");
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
    keywords: "flows welcome abandoned cart checkout browse post purchase review winback vip sunset replenishment klaviyo automation repeat buyers collectors gifters gift occasion whatsapp",
  });
})();
