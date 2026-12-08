// Learning (agency CRM, PRD-11): what the whole team's calls teach. The playbook (suggestions from the evidence that the
// owner approves, edits or rejects), objections ranked by how often they come up with the win rate when enough deals have
// closed, which rubric parts go with winning (won against lost, with how many deals, "too few deals" when it is), a
// library of winning moments, and the rubrics themselves (editable YAML, saved to agency/crm/rubrics/).
// Quotes here are short and have emails and phone numbers taken out.
// GET /api/desk/crm/learning | rubrics | clip?id&i; POST playbook/suggest | playbook/decide | rubric/save (owner).
// Agency installs only. Styles: screens/crm.css.
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H11v15H5.5A1.5 1.5 0 0 1 4 17.5zM20 5.5A1.5 1.5 0 0 0 18.5 4H13v15h5.5a1.5 1.5 0 0 0 1.5-1.5z"/></svg>';
  const OUT = { won: "won", lost: "lost" };

  async function render(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    el.classList.add("crm");
    if (!C.isAgency(ctx)) { C.notAgency(el); return; }
    K.skeleton(el, "dashboard");
    let D, R;
    try { await C.meta(); [D, R] = await Promise.all([C.get("learning"), C.get("rubrics")]); }
    catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load learning", hint: e.message }); return; }
    const reload = () => render(el, ctx);
    const owner = D.scope.role === "owner";
    const approved = D.playbook.filter((p) => p.status === "approved");
    const waiting = D.playbook.filter((p) => p.status === "suggested");

    const clip = async (tid, i, who) => {
      try {
        const r = await C.get("clip", { id: tid, i });
        UI.modal({ title: `${who || r.rep || "A rep"} with ${r.brand}`, body: (b) => b.append(h("ol", { class: "crm-lines crm-lines-clip" }, r.lines.map((g) => h("li", { class: ["crm-ln", g.i === i && "flash"] },
          h("div", { class: "crm-ln-b" }, h("b", null, g.s || "Speaker"), h("p", null, g.x)))))),
        actions: [{ label: "Copy clip", kind: "text", onClick: () => { C.copy(r.text, "Clip copied"); return false; } }, { label: "Done", kind: "primary" }] });
      } catch (e) { UI.toast(e.message, "err"); }
    };
    const quoteBtn = (tid, i, text, who) => h("button", { type: "button", class: "crm-quote", onclick: () => clip(tid, i, who) }, `"${text}"`);

    const findBtn = owner ? h("button", { class: "btn line sm", type: "button", onclick: async (e) => {
      const b = e.currentTarget; b.disabled = true;
      try { const r = await C.post("playbook/suggest"); UI.toast(r.added ? `${r.added} new suggestions.` : "Nothing new to suggest yet."); reload(); }
      catch (err) { UI.toast(err.message, "err"); b.disabled = false; }
    } }, "Find new suggestions") : null;

    el.replaceChildren(K.takeaway({
      status: D.closed ? `${D.won} won of ${D.closed} closed` : "No closed deals yet",
      numbers: [
        { id: "lr-closed", label: "Closed deals with calls", value: String(D.closed), sub: `${D.won} won` },
        { id: "lr-pb", label: "In the playbook", value: String(approved.length), sub: `${waiting.length} waiting for the owner` },
        { id: "lr-mo", label: "Winning moments", value: String(D.moments.length), sub: "scored 4 or 5 with a quote" },
      ],
      tools: findBtn ? [findBtn] : [],
    }));

    // ---- playbook
    const pbItem = (p) => {
      const body = h("p", { class: "crm-small" }, p.body);
      const tools = owner ? h("div", { class: "crm-row" },
        p.status !== "approved" ? h("button", { class: "btn primary sm", type: "button", onclick: () => decide(p, "approved") }, "Approve") : null,
        h("button", { class: "btn line sm", type: "button", onclick: () => edit(p) }, "Edit"),
        p.status !== "rejected" ? h("button", { class: "btn text sm", type: "button", onclick: () => decide(p, p.status === "approved" ? "suggested" : "rejected") }, p.status === "approved" ? "Take out" : "Reject") : null) : null;
      const ev = p.n ? h("span", { class: "muted crm-small num" }, p.kind === "objection" ? `${p.wins} won of ${p.n} closed` : `${p.n} deals`) : null;
      return h("li", { class: ["crm-pb", "pb-" + p.status] }, h("div", { class: "crm-row" }, h("b", null, p.title), h("span", { class: "grow" }), ev), body,
        tools);
    };
    async function decide(p, status, text) {
      try { await C.post("playbook/decide", { id: p.id, status, body: text }); UI.toast(status === "approved" ? "Added to the playbook." : status === "rejected" ? "Rejected." : "Taken out of the playbook."); reload(); }
      catch (e) { UI.toast(e.message, "err"); }
    }
    function edit(p) {
      const t = h("textarea", { class: "field crm-msg", rows: 6, "aria-label": "Playbook text" }, p.body);
      UI.modal({ title: p.title, body: (b) => { b.classList.add("crm-form"); b.append(t); },
        actions: [{ label: "Cancel", kind: "text" }, { label: "Save and approve", kind: "primary", onClick: async () => { await decide(p, "approved", t.value.trim()); } }] });
    }
    const pb = h("div", { class: "crm-form" },
      approved.length ? h("ol", { class: "crm-pb-list" }, approved.map(pbItem)) : h("p", { class: "muted crm-small" }, "Nothing approved yet."),
      waiting.length ? h("h3", { class: "crm-h3" }, owner ? "Suggested: approve, edit or reject" : "Suggested, waiting for the owner") : null,
      waiting.length ? h("ol", { class: "crm-pb-list" }, waiting.map(pbItem)) : null);

    // ---- objections
    const objs = D.objections.length ? h("ol", { class: "crm-obj-list" }, D.objections.map((o) => h("li", null,
      h("div", { class: "crm-row" }, h("b", null, o.label), h("span", { class: "grow" }),
        h("span", { class: "num crm-small" }, `${o.calls} ${o.calls === 1 ? "call" : "calls"}`),
        o.win_rate === null ? h("span", { class: "muted crm-small" }, `win rate: ${o.note}`) : h("b", { class: "num crm-small" }, `${o.win_rate}% won (${o.won} of ${o.closed})`)),
      h("p", { class: "muted crm-small" }, `Handled well ${o.handled.good || 0}, weak ${o.handled.weak || 0}, left open ${o.handled.missed || 0}.`),
      o.answers.length ? h("ul", { class: "crm-plain" }, o.answers.map((a) => h("li", null, h("span", { class: "muted" }, `${a.rep || "A rep"}, ${a.brand} (won): `), quoteBtn(a.tid, a.i, a.answer, a.rep)))) : null)))
      : h("p", { class: "muted crm-small" }, "No objections in scored calls yet.");

    // ---- criteria against winning
    const crit = D.criteria.length ? h("div", { class: "crm-tablewrap" }, h("table", { class: "t crm-t" },
      h("thead", null, h("tr", null, ["Part of the call", "Won deals", "Lost deals", "Gap", "Deals"].map((x, i) => h("th", { class: i ? "n" : null }, x)))),
      h("tbody", null, D.criteria.map((c) => h("tr", { class: c.enough ? null : "crm-faint" },
        h("td", null, c.title, c.enough ? null : h("small", { class: "muted crm-block" }, c.note)),
        h("td", { class: "n num" }, c.won_avg === null ? "-" : c.won_avg.toFixed(1)),
        h("td", { class: "n num" }, c.lost_avg === null ? "-" : c.lost_avg.toFixed(1)),
        h("td", { class: "n num" }, c.gap === null ? "-" : (c.gap > 0 ? "+" : "") + c.gap.toFixed(1)),
        h("td", { class: "n num" }, `${c.n_won} / ${c.n_lost}`)))))) : h("p", { class: "muted crm-small" }, "Shows once deals with scored calls are won or lost.");

    // ---- moments
    const kinds = [...new Map(D.moments.map((m) => [m.criterion, m.title])).entries()];
    const momBox = h("ol", { class: "crm-moments" });
    const momSel = C.sel([{ id: "", label: "Every part of the call" }, ...kinds.map(([id, t]) => ({ id, label: t }))], "", { "aria-label": "Part of the call" });
    const drawMoments = () => momBox.replaceChildren(...D.moments.filter((m) => !momSel.value || m.criterion === momSel.value).slice(0, 30).map((m) => h("li", null,
      h("div", { class: "crm-row" }, h("b", null, m.title), h("span", { class: "grow" }), h("span", { class: "muted crm-small" }, `${m.rep || "A rep"}, ${m.brand}`, m.outcome in OUT ? ` (${OUT[m.outcome]})` : "")),
      quoteBtn(m.tid, m.i, m.quote, m.rep))));
    momSel.addEventListener("change", drawMoments);
    drawMoments();

    // ---- rubrics
    const rub = h("div", { class: "crm-form" }, R.rubrics.map((r) => {
      const t = h("textarea", { class: "field crm-paste crm-yaml", rows: 16, "aria-label": `${r.title} rubric`, readonly: !owner || null, spellcheck: "false" }, r.text);
      const save = owner ? h("button", { class: "btn primary sm", type: "button", onclick: async (e) => {
        const b = e.currentTarget; b.disabled = true;
        try { await C.post("rubric/save", { text: t.value }); UI.toast("Rubric saved. New scores use it; press Score again on a call to rescore it."); }
        catch (err) { UI.toast(err.message, "err"); }
        finally { b.disabled = false; }
      } }, "Save rubric") : null;
      return h("details", { class: "crm-rubric" }, h("summary", null, h("b", null, r.title), " ", h("span", { class: "muted crm-small" }, `${r.criteria.length} parts${!r.builtin ? ", edited for your team" : ", the default"}`)),
        h("ul", { class: "crm-plain" }, r.criteria.map((c) => h("li", null, h("b", null, c.title), ` (counts x${c.weight}${c.applies_if ? ", only when an objection comes up" : ""}): `, c.good))),
        t, h("div", { class: "crm-row end" }, save));
    }), h("p", { class: "muted crm-small" }, "Each part has a weight (how much it counts), what a 5 looks like, and words that show it when Claude is not reachable. Every score needs a quote from the call. Saved rubrics live in agency/crm/rubrics/."));

    K.layout(el, "crm-learning", [
      K.card({ id: "pb", title: "Playbook", sub: String(approved.length), span: 12, help: "What the team agrees to do, from the evidence in calls. Suggestions only join it when the owner approves them.", body: pb }),
      K.card({ id: "obj", title: "Objections", span: 6, help: "Most common first. The win rate shows once at least 3 deals that raised it have closed.", body: objs }),
      K.card({ id: "crit", title: "What goes with winning", span: 6, help: "Each closed deal's average score for each part, won against lost. Read it only where both sides have enough deals.", body: crit }),
      K.card({ id: "mom", title: "Winning moments", sub: String(D.moments.length), span: 12, tools: momSel, help: "Lines that scored 4 or 5, won deals first. Click one to see it in its place.", body: momBox }),
      K.card({ id: "rub", title: "Rubrics", span: 12, body: rub }),
    ], { edit: false });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "crm-learning", label: "Learning", icon: ICON, render, keywords: "crm playbook objections winning moments rubric learning sales agency",
    when: (s) => !!(s.brand && s.brand.install === "agency"),
    about: "What the team's calls teach: the playbook, objections with win rates, what goes with winning, and the rubrics." });
})();
