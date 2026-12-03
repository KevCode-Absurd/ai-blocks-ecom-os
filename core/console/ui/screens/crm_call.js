// One recorded sales call (#crm-calls/<id>), opened from Calls, a lead or a coaching link. The transcript with a
// timeline of markers (objections, buying signals, price, rivals, the next step, missed moments), the rubric panel
// (click a quote to jump to its line), what went well and wrong, objections and how they were handled, the follow-up
// email as a DRAFT to copy (never sent), and the suggested stage, which moves only when someone clicks Apply.
// "Copy clip" copies a few lines with emails and phone numbers taken out. Keys: j and k step through the markers.
// GET /api/desk/crm/call?id | clip?id&i; POST transcript/score | transcript/rep | lead/update. Loaded by crm_calls.js.
(function () {
  const KIND = {
    objection: "Objection", signal: "Buying signal", price: "Price", rival: "Rival", next: "Next step", missed: "Missed moment", quote: "Rubric quote",
  };

  async function page(el, ctx, id) {
    const h = UI.h, K = window.K, C = window.CRMUI, CC = window.CRMCALLS;
    let D;
    try { D = await C.get("call", { id }); }
    catch (e) { K.emptyState(el, { art: "inbox", title: "Could not open this call", hint: e.message, action: { label: "All calls", href: "#crm-calls" } }); return; }
    const reload = () => page(el, ctx, id);
    const call = D.call, rv = D.review || null, segs = call.segments || [], L = D.lead;
    const repSpk = D.rep_speaker;
    const T = segs.map((g) => g.t).filter((t) => typeof t === "number");
    const span = T.length ? Math.max(...T) || 1 : segs.length || 1;
    const pos = (i) => (T.length && typeof segs[i]?.t === "number" ? segs[i].t / span : i / Math.max(1, segs.length - 1));
    const clock = (t) => (typeof t === "number" ? `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}` : "");

    // ---- markers on the timeline and the lines
    const marks = [];
    const add = (i, kind, label) => { if (Number.isInteger(i) && i >= 0 && i < segs.length) marks.push({ i, kind, label }); };
    if (rv) {
      for (const o of rv.objections || []) add(o.i, "objection", o.label);
      for (const s of rv.buying_signals || []) add(s.i, "signal", "Buying signal");
      for (const m of rv.missed || []) add(m.i, "missed", m.should_ask);
      const M = rv.metrics || {};
      for (const p of M.price || []) add(p.i, "price", "Price talk");
      for (const p of M.competitors || []) add(p.i, "rival", "Another agency");
      if (M.next_step && M.next_step.i !== null && M.next_step.i !== undefined) add(M.next_step.i, "next", M.next_step.has_date ? "Next step with a date" : "Next step, no date");
    }
    marks.sort((a, b) => a.i - b.i);
    const byLine = new Map();
    for (const m of marks) { if (!byLine.has(m.i)) byLine.set(m.i, []); byLine.get(m.i).push(m); }

    // ---- the transcript
    const lines = h("ol", { class: "crm-lines", "aria-label": "Transcript" });
    segs.forEach((g, i) => {
      const tags = (byLine.get(i) || []).map((m) => h("span", { class: ["crm-mk", "mk-" + m.kind] }, KIND[m.kind]));
      const clip = h("button", { class: "btn text sm crm-clip", type: "button", title: "Copy these lines with emails and phone numbers taken out" }, "Copy clip");
      clip.addEventListener("click", async () => {
        try { const r = await C.get("clip", { id, i }); C.copy(`${r.brand}, ${r.title}\n${r.text}`, "Clip copied"); } catch (e) { UI.toast(e.message, "err"); }
      });
      lines.append(h("li", { class: ["crm-ln", g.s === repSpk && "rep"], dataset: { i: String(i) }, tabindex: "-1" },
        h("span", { class: "crm-ln-t num" }, clock(g.t)),
        h("div", { class: "crm-ln-b" }, h("div", { class: "crm-ln-h" }, h("b", null, g.s || "Speaker"), tags, h("span", { class: "grow" }), clip), h("p", null, g.x))));
    });
    function jump(i) {
      const li = lines.querySelector(`[data-i="${i}"]`);
      if (!li) return;
      lines.querySelectorAll(".flash").forEach((x) => x.classList.remove("flash"));
      li.classList.add("flash");
      li.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
      li.focus({ preventScroll: true });
      cur = marks.findIndex((m) => m.i === i);
    }
    let cur = -1;
    const timeline = h("div", { class: "crm-ctl", role: "group", "aria-label": "Moments in this call" },
      h("span", { class: "crm-ctl-line", "aria-hidden": "true" }),
      marks.map((m) => h("button", { type: "button", class: ["crm-ctl-m", "mk-" + m.kind], style: { left: `${(100 * pos(m.i)).toFixed(2)}%` },
        title: `${clock(segs[m.i].t) || "line " + (m.i + 1)}: ${KIND[m.kind]}${m.label && m.label !== KIND[m.kind] ? ", " + m.label : ""}`,
        "aria-label": `${KIND[m.kind]} at ${clock(segs[m.i].t) || "line " + (m.i + 1)}`, onclick: () => jump(m.i) })));
    const legend = h("div", { class: "crm-ctl-key" }, [...new Set(marks.map((m) => m.kind))].map((k) => h("span", { class: ["crm-mk", "mk-" + k] }, KIND[k])),
      marks.length ? h("span", { class: "muted crm-small" }, "j and k step through them") : h("span", { class: "muted crm-small" }, "No moments marked yet."));
    const onKey = (e) => {
      if (!el.isConnected) { removeEventListener("keydown", onKey); return; }
      if (e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")) return;
      if (!marks.length || (e.key !== "j" && e.key !== "k")) return;
      cur = e.key === "j" ? Math.min(marks.length - 1, cur + 1) : Math.max(0, cur - 1);
      jump(marks[cur].i);
    };
    addEventListener("keydown", onKey);
    addEventListener("hashchange", () => removeEventListener("keydown", onKey), { once: true });

    // ---- the rubric panel
    const dots = (s) => h("span", { class: "crm-dots", "aria-label": s === null ? "does not count" : `${s} of 5` },
      [1, 2, 3, 4, 5].map((n) => h("i", { class: s !== null && n <= s ? "on" : null })));
    const rubric = h("div", { class: "crm-rub" });
    if (!rv) rubric.append(h("p", { class: "muted crm-small" }, "Not scored yet."));
    else {
      rubric.append(h("div", { class: "crm-rub-top" }, h("div", { class: "crm-rub-score" }, h("b", { class: "num" }, String(Math.round(rv.score))), h("span", null, "out of 100")),
        h("div", { class: "crm-rub-meta muted crm-small" }, `${(D.rubrics.find((r) => r.id === rv.rubric) || {}).title || rv.rubric}`, h("br"),
          rv.method === "claude" ? "Scored by Claude" : "Scored by rules", ` on ${C.day(rv.at)}`)));
      if (rv.note) rubric.append(h("p", { class: "crm-note" }, rv.note));
      rubric.append(h("ol", { class: "crm-rub-list" }, rv.criteria.map((c) => h("li", { class: c.na ? "na" : null },
        h("div", { class: "crm-row" }, h("b", null, c.title), h("span", { class: "grow" }), c.na ? h("span", { class: "muted crm-small" }, "Does not count") : dots(c.score),
          h("span", { class: "muted crm-small num", title: "How much this counts" }, `x${c.weight}`)),
        c.why ? h("p", { class: "crm-small" }, c.why) : null,
        c.quote ? h("button", { type: "button", class: "crm-quote", onclick: () => jump(c.i), title: "Jump to this line" },
          h("span", { class: "num" }, clock(c.t) || "line"), " ", `"${c.quote}"`) : null,
        h("details", { class: "crm-good" }, h("summary", null, "What a 5 looks like"), h("p", { class: "crm-small" }, c.good))))));
    }

    // ---- actions
    const scoreBtn = h("button", { class: "btn primary sm", type: "button" }, rv && rv.method === "claude" ? "Score again with Claude" : "Score with Claude");
    const rubSel = C.sel(D.rubrics.map((r) => ({ id: r.id, label: r.title })), rv ? rv.rubric : D.rubrics[0] && D.rubrics[0].id, { "aria-label": "Rubric" });
    scoreBtn.addEventListener("click", async () => {
      scoreBtn.disabled = true; scoreBtn.textContent = "Claude is reading the call...";
      try { const r = await C.post("transcript/score", { id, ai: true, rubric: rubSel.value }); UI.toast(r.method === "claude" ? "Scored by Claude." : "Claude was not reachable, so the rules scored it."); reload(); }
      catch (e) { UI.toast(e.message, "err"); scoreBtn.disabled = false; scoreBtn.textContent = "Score with Claude"; }
    });
    const rulesBtn = h("button", { class: "btn line sm", type: "button", onclick: async () => {
      try { await C.post("transcript/score", { id, ai: false, rubric: rubSel.value }); UI.toast("Scored with the rules."); reload(); } catch (e) { UI.toast(e.message, "err"); }
    } }, "Rules only");
    let repSel = null;
    if (D.scope.all) {
      const names = [...new Set([...(C.META.settings.reps || []).map((r) => r.name), call.rep].filter(Boolean))];
      repSel = C.sel([{ id: "", label: "No rep" }, ...names.map((n) => ({ id: n, label: n }))], call.rep || "", { "aria-label": "Rep on this call" });
      repSel.addEventListener("change", async () => { try { await C.post("transcript/rep", { id, rep: repSel.value }); UI.toast("Rep saved. Scored again."); reload(); } catch (e) { UI.toast(e.message, "err"); } });
    }

    // ---- review lists
    const list = (items, fn, empty) => (items && items.length ? h("ul", { class: "crm-plain" }, items.map(fn)) : h("p", { class: "muted crm-small" }, empty));
    const jumpLink = (i, t, text) => (Number.isInteger(i) ? h("button", { type: "button", class: "crm-quote", onclick: () => jump(i) }, h("span", { class: "num" }, clock(t) || "line"), " ", text) : h("span", null, text));
    const handledChip = (x) => K.chip(x === "good" ? "Handled well" : x === "weak" ? "Weak answer" : "Left open", x === "good" ? "line" : "neutral", { icon: false });

    const objCard = rv ? list(rv.objections, (o) => h("li", { class: "crm-obj" },
      h("div", { class: "crm-row" }, h("b", null, o.label), h("span", { class: "grow" }), handledChip(o.handled)),
      jumpLink(o.i, o.t, `"${o.quote}"`),
      o.answer ? h("p", { class: "crm-small" }, h("span", { class: "muted" }, "Answer: "), jumpLink(o.answer_i, segs[o.answer_i] && segs[o.answer_i].t, o.answer)) : null,
      o.handled !== "good" && o.better ? h("p", { class: "crm-small" }, h("span", { class: "muted" }, "Try: "), o.better) : null), "No objections came up.") : null;

    // follow-up draft: the owner copies it; nothing is sent
    const fu = rv && rv.follow_up;
    const fuSubj = fu ? h("input", { class: "field", value: fu.subject || "", "aria-label": "Subject" }) : null;
    const fuBody = fu ? h("textarea", { class: "field crm-msg", rows: 10, "aria-label": "Draft email" }, fu.body || "") : null;
    const fuBox = fu ? h("div", { class: "crm-form" }, h("p", { class: "crm-note" }, h("b", null, "Draft, not sent. "), "Edit it, copy it and send it from your own email."),
      C.field("Subject", fuSubj), fuBody, h("div", { class: "crm-row end" },
        h("button", { class: "btn line sm", type: "button", onclick: () => C.copy(`${fuSubj.value}\n\n${fuBody.value}`, "Draft copied") }, "Copy draft")))
      : h("p", { class: "muted crm-small" }, "Score the call to get a draft.");

    // suggested stage: moves only on Apply
    const sug = rv && rv.suggested_stage;
    // only a move forward (or out to Lost or Nurture) from an open stage; a review saved earlier may point behind where the lead is now
    const FLOW = ["new", "booked", "discovery", "audit", "proposal", "negotiation", "won"];
    const ahead = (to, from) => !["won", "lost"].includes(from) && (["lost", "nurture"].includes(to) ? to !== from : FLOW.indexOf(to) > FLOW.indexOf(from));
    const stageBox = sug && sug.to && ahead(sug.to, L.stage) ? h("div", { class: "crm-sug" },
      h("p", null, "Move ", C.leadLink(L.id, L.brand_name), " from ", C.stageChip(L.stage), " to ", C.stageChip(sug.to), "?"),
      h("p", { class: "muted crm-small" }, sug.why),
      h("div", { class: "crm-row" }, h("button", { class: "btn primary sm", type: "button", onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true;
        try { await C.post("lead/update", { id: L.id, patch: { stage: sug.to } }); UI.toast(`Moved to ${C.stageLabel(sug.to)}.`); reload(); }
        catch (err) { UI.toast(err.message, "err"); b.disabled = false; }
      } }, "Apply"))) : h("p", { class: "muted crm-small" }, "No stage change suggested. The lead is ", C.stageChip(L.stage), ".");

    // metrics
    const M = (rv && rv.metrics) || {};
    const spk = (M.speakers || []).map((s) => h("li", null, h("span", null, s.name, s.name === repSpk ? h("small", { class: "muted" }, " (rep)") : null),
      h("span", { class: "crm-bar", "aria-hidden": "true" }, h("i", { style: { width: `${s.share}%` } })), h("b", { class: "num" }, `${Math.round(s.share)}%`)));
    const metricsBox = rv ? h("div", { class: "crm-form" },
      h("ol", { class: "crm-spk" }, spk),
      h("dl", { class: "crm-dl" },
        h("dt", null, "Longest the rep talked"), h("dd", { class: "num" }, M.longest_monologue_s !== undefined ? `${M.longest_monologue_s} s` : "-"),
        h("dt", null, "Questions the rep asked"), h("dd", { class: "num" }, String(M.questions ?? "-")),
        h("dt", null, "Questions the prospect asked"), h("dd", { class: "num" }, String(M.prospect_questions ?? "-")),
        h("dt", null, "Filler words"), h("dd", { class: "num" }, M.fillers_per_100 !== undefined ? `${M.fillers} (${M.fillers_per_100} per 100 words)` : "-"),
        h("dt", null, "Price talk"), h("dd", { class: "num" }, String((M.price || []).length)),
        h("dt", null, "Other agencies named"), h("dd", { class: "num" }, String((M.competitors || []).length)))) : h("p", { class: "muted crm-small" }, "Not scored yet.");

    const meta = [call.rep || "No rep", C.when(call.started_at || call.created_at), CC.mins(call.duration_s), CC.srcLabel(call.source), call.demo ? "demo" : ""].filter(Boolean).join(" · ");
    el.replaceChildren(
      h("div", { class: "crm-call-head" },
        h("a", { class: "btn text sm", href: "#crm-calls" }, "All calls"),
        h("div", { class: "crm-call-title" }, h("h1", null, call.title || "Call"),
          h("p", { class: "crm-row wrap" }, C.leadLink(L.id, L.brand_name), C.stageChip(L.stage), h("span", { class: "muted crm-small" }, meta))),
        h("div", { class: "crm-row wrap crm-call-tools" }, repSel, rubSel, rulesBtn, scoreBtn)));
    K.layout(el, "crm-call", [
      K.card({ id: "tx", title: "Transcript", sub: `${segs.length} lines`, span: 7, cls: "crm-tx-card",
        help: "The rep's lines are marked. Markers on the bar are moments worth a look: click one, or press j and k.", body: h("div", null, timeline, legend, lines) }),
      K.card({ id: "rub", title: "Rubric", span: 5, cls: "crm-rub-card", help: "Each part of the call scored 1 to 5 with the line that shows it. Click a quote to jump to it. A score with no quote from the call is capped at 2.", body: rubric }),
      K.card({ id: "well", title: "What went well", span: 6, body: rv ? list(rv.went_well, (x) => h("li", null, x), "Nothing stood out yet.") : null }),
      K.card({ id: "wrong", title: "What to work on", span: 6, body: rv ? list(rv.went_wrong, (x) => h("li", null, x), "Nothing weak stood out.") : null }),
      rv && rv.summary ? K.card({ id: "sum", title: "Summary", span: 12, body: h("p", { class: "crm-small" }, rv.summary) }) : null,
      K.card({ id: "obj", title: "Objections", span: 6, help: "What worried the prospect, and whether the rep asked what was behind it and answered with proof.", body: objCard }),
      K.card({ id: "missed", title: "Missed moments", span: 6, help: "The prospect opened a door and the rep did not ask about it.", body: rv ? list(rv.missed, (m) => h("li", null, jumpLink(m.i, m.t, `"${m.they_said}"`), h("p", { class: "crm-small" }, h("span", { class: "muted" }, "Could ask: "), m.should_ask)), "None found.") : null }),
      K.card({ id: "sig", title: "Buying signals and risks", span: 6, body: rv ? h("div", { class: "crm-form" },
        list(rv.buying_signals, (s) => h("li", null, jumpLink(s.i, s.t, `"${s.quote}"`)), "No buying signals heard."),
        h("h3", { class: "crm-h3" }, "Risks"), list(rv.risks, (x) => h("li", null, x), "None flagged.")) : null }),
      K.card({ id: "next", title: "Next steps", span: 6, body: rv ? h("div", { class: "crm-form" }, list(rv.next_steps, (x) => h("li", null, x), "No next step was said."), stageBox) : null }),
      K.card({ id: "fu", title: "Follow-up email", span: 7, body: fuBox }),
      K.card({ id: "met", title: "Talk and questions", span: 5, body: metricsBox }),
    ].filter(Boolean), { edit: false });
  }

  window.CRMCALL = { page };
})();
