// Reps (agency CRM, PRD-11): one coaching card per salesperson, in name order. Coaching first, not a leaderboard: the
// two things to work on next (where the rep is furthest below the team, weighted by how much each part counts), what a
// 5 looks like, and short clips of teammates doing it well. Then the score trend, each rubric part against the team,
// talk share, questions, and win rate by call score (with how many deals it rests on).
// A rep sees only their own card; managers and the owner see the team and the weekly coaching note (a draft, not sent).
// GET /api/desk/crm/reps | clip?id&i | digest. Agency installs only. Styles: screens/crm.css.
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8" r="3.2"/><path d="M3.5 19.5a5.5 5.5 0 0 1 11 0"/><path d="M16 5.5a3 3 0 0 1 0 6M18 14.5a5 5 0 0 1 2.5 5"/></svg>';

  async function render(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI, CC = window.CRMCALLS;
    el.classList.add("crm");
    if (!C.isAgency(ctx)) { C.notAgency(el); return; }
    K.skeleton(el, "dashboard");
    let D;
    try { await C.meta(); D = await C.get("reps"); }
    catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load coaching", hint: e.message }); return; }
    const all = D.scope.all;

    const noteBtn = all ? h("button", { class: "btn line sm", type: "button", onclick: () => digest() }, "Weekly coaching note") : null;
    el.replaceChildren(K.takeaway({
      status: all ? `${D.reps.length} ${D.reps.length === 1 ? "rep" : "reps"}` : "Your coaching",
      numbers: [
        { id: "rp-team", label: "Team average", value: D.team.score === null ? "-" : String(Math.round(D.team.score)), sub: "out of 100" },
        { id: "rp-calls", label: "Calls scored", value: String(D.team.calls), sub: "every rep" },
      ],
      tools: noteBtn ? [noteBtn] : [],
    }), h("p", { class: "crm-note", role: "note" }, "Sorted by name. Use this page to pick one thing to practise next, not to rank people. Scores rest on the rubric in Learning, and every score points to a line in the call."));

    if (!D.reps.length) {
      const box = h("div");
      K.emptyState(box, { art: "inbox", title: all ? "No reps yet" : "No calls of yours yet",
        hint: all ? "Add your reps (name and email) in CRM settings, or add demo data on Calls. Cards fill in as calls are scored." :
          "Your card fills in once your calls are uploaded or pulled and your email is on your rep in CRM settings.",
        action: { label: "Open Calls", href: "#crm-calls" } });
      el.append(box);
      return;
    }

    const clipModal = async (m) => {
      try {
        const r = await C.get("clip", { id: m.tid, i: m.i });
        UI.modal({ title: `${m.rep || "A teammate"} with ${r.brand}`, body: (b) => {
          b.classList.add("crm-form");
          b.append(h("ol", { class: "crm-lines crm-lines-clip" }, r.lines.map((g) => h("li", { class: ["crm-ln", g.i === m.i && "flash"] },
            h("span", { class: "crm-ln-t num" }, g.t !== null && g.t !== undefined ? `${Math.floor(g.t / 60)}:${String(Math.floor(g.t % 60)).padStart(2, "0")}` : ""),
            h("div", { class: "crm-ln-b" }, h("b", null, g.s || "Speaker"), h("p", null, g.x))))),
          h("p", { class: "muted crm-small" }, "Emails and phone numbers are taken out of clips."));
        }, actions: [{ label: "Copy clip", kind: "text", onClick: () => { C.copy(r.text, "Clip copied"); return false; } }, { label: "Done", kind: "primary" }] });
      } catch (e) { UI.toast(e.message, "err"); }
    };

    const cards = D.reps.map((r) => {
      const trend = r.trend.length > 1 ? h("span", { class: "crm-spark", html: UI.charts.spark(r.trend.map((p) => p.score), { w: 160, h: 34, labels: r.trend.map((p) => p.week), fmt: (v) => Math.round(v), label: `${r.rep}: average score by week` }) })
        : h("span", { class: "muted crm-small" }, "A trend shows after two weeks of calls.");
      const focus = h("ol", { class: "crm-focus" }, r.focus.map((f, n) => h("li", null,
        h("div", { class: "crm-row" }, h("span", { class: "crm-focus-n num" }, String(n + 1)), h("b", null, f.title), h("span", { class: "grow" }),
          h("span", { class: "muted crm-small num" }, `${f.rep.toFixed(1)} vs team ${f.team !== null && f.team !== undefined ? f.team.toFixed(1) : "-"}`)),
        h("p", { class: "crm-small" }, h("span", { class: "muted" }, "What a 5 looks like: "), f.teach),
        f.learn_from.length ? h("div", { class: "crm-learn" }, h("span", { class: "muted crm-small" }, "Learn from:"),
          h("ul", { class: "crm-plain" }, f.learn_from.map((m) => h("li", null,
            h("button", { type: "button", class: "crm-quote", onclick: () => clipModal(m) }, `${m.rep}, ${m.brand}${m.won ? " (won)" : ""}: "${m.quote.slice(0, 140)}${m.quote.length > 140 ? "..." : ""}"`)))))
          : h("p", { class: "muted crm-small" }, "No teammate clip for this yet."))));
      const crit = h("ol", { class: "crm-vs" }, r.criteria.map((c) => h("li", null,
        h("span", { class: "crm-vs-l" }, c.title),
        h("span", { class: "crm-vs-bar", "aria-label": `${c.title}: ${c.rep.toFixed(1)} of 5, team ${c.team !== null && c.team !== undefined ? c.team.toFixed(1) : "-"}` },
          h("i", { style: { width: `${(100 * c.rep) / 5}%` } }), c.team !== null && c.team !== undefined ? h("b", { style: { left: `${(100 * c.team) / 5}%` }, title: "Team average" }) : null),
        h("span", { class: "num crm-small" }, c.rep.toFixed(1)))));
      const closedNote = r.closed < 5 ? `Only ${r.closed} closed ${r.closed === 1 ? "deal" : "deals"}: too few deals to read much into this yet.` : `${r.won} won of ${r.closed} closed.`;
      const win = h("div", { class: "crm-form" },
        r.win_by_score.length ? h("table", { class: "t crm-t" }, h("thead", null, h("tr", null, h("th", null, "Call score"), h("th", { class: "n" }, "Deals"), h("th", { class: "n" }, "Won"))),
          h("tbody", null, r.win_by_score.map((b) => h("tr", null, h("td", null, b.bucket), h("td", { class: "n num" }, String(b.n)), h("td", { class: "n num" }, b.rate === null ? "-" : `${b.rate}%`))))) : null,
        h("p", { class: "muted crm-small" }, closedNote));
      const recent = h("ul", { class: "crm-plain" }, r.recent.map((x) => h("li", null, h("a", { class: "crm-lead-a", href: "#crm-calls/" + encodeURIComponent(x.tid) }, x.brand),
        " ", h("span", { class: "muted crm-small" }, C.day(x.when)), " ", CC.scoreChip(x.score))));
      return K.card({ id: "rep-" + r.rep.replace(/\W+/g, "-").toLowerCase(), title: r.rep, span: 12, sub: `${r.calls} calls · average ${r.score === null ? "-" : Math.round(r.score)}`,
        body: h("div", { class: "crm-rep" },
          h("section", { class: "crm-rep-main" }, h("h3", { class: "crm-h3" }, "Coach on these next"), focus),
          h("section", { class: "crm-rep-side" },
            h("h3", { class: "crm-h3" }, "Score by week"), trend,
            h("dl", { class: "crm-dl" }, h("dt", null, "Talk share"), h("dd", { class: "num" }, r.talk_share === null ? "-" : `${Math.round(r.talk_share)}% (aim under 50%)`),
              h("dt", null, "Questions per call"), h("dd", { class: "num" }, r.questions === null ? "-" : String(r.questions))),
            h("h3", { class: "crm-h3" }, "Each part against the team"), crit,
            h("h3", { class: "crm-h3" }, "Win rate by call score"), win,
            h("h3", { class: "crm-h3" }, "Recent calls"), recent)) });
    });
    K.layout(el, "crm-reps", cards, { edit: false });

    function digest() {
      UI.drawer({ title: "Weekly coaching note", sub: "A draft to read out or paste into your team chat. Nothing is sent.", body: async (b) => {
        b.classList.add("crm-form");
        try {
          const r = await C.get("digest");
          const t = h("textarea", { class: "field crm-msg", rows: 18, "aria-label": "Coaching note" }, r.text);
          b.append(h("p", { class: "crm-note" }, h("b", null, "Draft, not sent. "), "Edit it, then copy it."), t,
            h("div", { class: "crm-row end" }, h("button", { class: "btn line sm", type: "button", onclick: () => C.copy(t.value, "Note copied") }, "Copy note")));
        } catch (e) { b.append(h("p", { class: "crm-warn" }, e.message)); }
      } });
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "crm-reps", label: "Coaching", icon: ICON, render, keywords: "crm reps coaching scorecards sales team talk ratio win rate agency",
    when: (s) => !!(s.brand && s.brand.install === "agency"),
    about: "One coaching card per salesperson: the two things to work on next, clips of teammates doing them well, and the trend." });
})();
