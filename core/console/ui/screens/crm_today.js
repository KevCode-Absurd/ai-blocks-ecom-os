// Sales today (agency CRM, PRD-11): the day's calls, follow-ups that are late, due today and due this week, no-shows to
// chase, new leads, clients part way through giving access, and the pipeline by stage.
// GET /api/desk/crm/today; POST activity/done, lead/update (next step done). Agency installs only. Styles: screens/crm.css.
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 9.5h17M8 3v4M16 3v4"/><path d="m9 14.5 2 2 4-4"/></svg>';

  async function render(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    el.classList.add("crm");
    if (!C.isAgency(ctx)) { C.notAgency(el); return; }
    K.skeleton(el, "dashboard");
    let T;
    try { await C.meta(); T = await C.get("today"); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load the day", hint: e.message }); return; }
    const N = T.numbers;
    const reload = () => render(el, ctx);

    el.replaceChildren(K.takeaway({
      status: N.overdue ? `${N.overdue} late` : "On track",
      verdict: N.overdue ? "attention" : "good",
      numbers: [
        { id: "crm-open", label: "Open leads", value: String(N.open), sub: `${N.hot} hot`, help: "Leads not won, lost or in nurture." },
        { id: "crm-pipe", label: "Pipeline", value: C.money(N.pipeline_value, { short: true }), sub: "monthly value, open", help: "The monthly value of every open lead added up." },
        { id: "crm-calls", label: "Calls today", value: String(N.calls_today), sub: N.calls_today ? "see below" : "none booked" },
        { id: "crm-due", label: "Follow-ups due", value: String(N.overdue + N.due_today), sub: `${N.overdue} late, ${N.due_week} later this week` },
        { id: "crm-won", label: "Won this month", value: String(N.won_month), sub: C.money(N.won_month_value, { short: true }) + " a month" },
      ],
      tools: [
        h("button", { class: "btn line sm", type: "button", onclick: async () => { if (await C.leadForm()) reload(); } }, "Add lead"),
        K.rowMenu([
          { label: "Bring in leads", hint: "Paste or import a list", onClick: () => C.importDrawer(() => reload()) },
          { label: "CRM settings", onClick: () => C.settingsDrawer(reload) },
        ], "More sales actions"),
      ],
    }));

    async function doneTask(x, btn) {
      btn.disabled = true;
      try {
        if (x.kind === "task") await C.post("activity/done", { id: x.id, done: true });
        else await C.post("lead/update", { id: x.lead_id, patch: { next_action: "", next_action_date: "" } });
        UI.toast("Marked done. Set the next step on the lead.", "ok", { action: { label: "Open lead", onClick: () => (location.hash = C.leadHref(x.lead_id)) } });
        reload();
      } catch (e) { UI.toast(e.message, "err"); btn.disabled = false; }
    }

    const fuRow = (x, late) => h("li", { class: "crm-li" },
      h("span", { class: ["crm-due", late && "late"] }, C.day(x.due)),
      h("span", { class: "crm-li-main" }, C.leadLink(x.lead_id, x.brand_name), x.hot ? h("span", { class: "crm-hot", title: "Hot" }, "Hot") : null,
        h("small", { class: "muted" }, x.text, x.owner ? ` · ${x.owner}` : "")),
      x.stage ? C.stageChip(x.stage) : null,
      h("button", { class: "btn text sm", type: "button", onclick: (e) => doneTask(x, e.currentTarget) }, "Done"));
    const list = (rows, late, empty) => rows.length ? h("ol", { class: "crm-list" }, rows.map((x) => fuRow(x, late)))
      : h("p", { class: "muted crm-small" }, empty);

    const callRows = T.calls.length ? h("ol", { class: "crm-list" }, T.calls.map((c) => h("li", { class: "crm-li" },
      h("span", { class: "crm-due num" }, (c.starts_at || "").slice(11, 16) || "-"),
      h("span", { class: "crm-li-main" }, C.leadLink(c.lead_id, c.brand_name), h("small", { class: "muted" }, [c.title, c.contact_name, c.owner].filter(Boolean).join(" · "))),
      K.chip(c.status === "booked" ? "Booked" : c.status === "done" ? "Done" : c.status === "no_show" ? "No-show" : "Canceled", c.status === "no_show" ? "attention" : "line"),
      c.join_url && /^https:\/\//.test(c.join_url) ? h("a", { class: "btn line sm", href: c.join_url, target: "_blank", rel: "noopener noreferrer" }, "Join") : null)))
      : h("p", { class: "muted crm-small" }, "No calls today.");

    const leadMini = (d, sub) => h("li", { class: "crm-li" },
      h("span", { class: "crm-li-main" }, C.leadLink(d.id, d.brand_name), h("small", { class: "muted" }, sub(d))), C.stageChip(d.stage));

    const onb = T.onboarding.length ? h("ol", { class: "crm-list" }, T.onboarding.map((o) => {
      const items = o.items || {};
      const got = Object.values(items).filter((v) => v && ["received", "verified", "not_needed"].includes(v.status)).length;
      const total = ((C.META && C.META.items) || []).length || 7;
      return h("li", { class: "crm-li" }, h("span", { class: "crm-li-main" }, h("a", { class: "crm-lead-a", href: "#crm-onboarding/" + encodeURIComponent(o.id) }, o.brand_name || o.brand_id),
        h("small", { class: "muted" }, o.status === "ready" ? "Ready to create the client" : `Updated ${C.when(o.updated_at)}`)), C.progress(got, total));
    })) : h("p", { class: "muted crm-small" }, "No client is giving access right now.");

    const maxN = Math.max(1, ...T.by_stage.map((s) => s.n));
    const stages = h("ol", { class: "crm-stages" }, T.by_stage.map((s) => h("li", null,
      h("a", { href: "#crm-pipeline", onclick: () => UI.store.set("crm-stage", s.stage) }, s.label),
      h("span", { class: "crm-bar", "aria-hidden": "true" }, h("i", { style: { width: `${(100 * s.n) / maxN}%` } })),
      h("b", { class: "num" }, String(s.n)), h("span", { class: "num muted" }, s.value ? C.money(s.value, { short: true }) : ""))));

    K.layout(el, "crm-today", [
      K.card({ id: "calls", title: "Calls today", span: 6, body: callRows }),
      K.card({ id: "late", title: "Late follow-ups", sub: String(T.overdue.length), span: 6, help: "Next steps whose date has passed, oldest first. Hot leads first on the same day.", body: list(T.overdue, true, "Nothing late.") }),
      K.card({ id: "due", title: "Due today", sub: String(T.today.length), span: 6, body: list(T.today, false, "Nothing due today.") }),
      K.card({ id: "week", title: "Later this week", sub: String(T.week.length), span: 6, body: list(T.week, false, "Nothing else this week.") }),
      K.card({ id: "noshow", title: "No-shows to chase", sub: String(T.no_shows.length), span: 6, help: "Leads who missed a call and have not booked again.",
        body: T.no_shows.length ? h("ol", { class: "crm-list" }, T.no_shows.map((d) => leadMini(d, (x) => [x.contact_name, x.email].filter(Boolean).join(" · ")))) : h("p", { class: "muted crm-small" }, "No one to chase.") }),
      K.card({ id: "new", title: "New this week", sub: String(T.new_week.length), span: 6,
        body: T.new_week.length ? h("ol", { class: "crm-list" }, T.new_week.slice(0, 12).map((d) => leadMini(d, (x) => [C.label(C.META.sources, x.source), C.day(x.created_at)].join(" · ")))) : h("p", { class: "muted crm-small" }, "No new leads this week.") }),
      K.card({ id: "onboarding", title: "Giving access", span: 6, help: "Clients who signed and are filling in the access page.", body: onb }),
      K.card({ id: "stages", title: "By stage", span: 6, help: "Every lead, by stage, with its monthly value.", body: stages }),
    ]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "crm-today", label: "Sales today", icon: ICON, render, keywords: "crm sales follow ups calls leads agency today",
    when: (s) => !!(s.brand && s.brand.install === "agency"),
    about: "Your sales day: calls, follow-ups that are late or due, no-shows to chase, new leads and clients giving access." });
})();
