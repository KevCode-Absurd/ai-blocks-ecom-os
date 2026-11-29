/* Memory: what the agent remembers about this brand, what waits for the owner, and what a run will read.
   Linear direction (28 Nov): metric header (facts true now, waiting, events, did its job at 7 days, replaced), then cards
   the person can move or hide: waiting for you (dense rows, evidence in a drawer), the 1/3/7-day ROAS effect of past
   changes as a histogram, facts by kind and by source as donuts, outcome verdicts as a pie, changes per week, the facts
   table (search, filters, group; Edit, Retire, History), things that happened (a dense feed with 1/3/7-day arrows) and
   what the agent will read (a situation in, the exact working-memory text out).
   A change "did its job" when: a cut or pause kept ROAS (no fall over 5%) and spend came down; a raise or launch brought
   more purchases without ROAS falling more than 10%. Anything else has no verdict.
   Reads GET /api/memory (plus up to 4 pages of changes for the charts), /api/memory/search, /api/memory/fact/<id>/history,
   /api/memory/preview. Writes POST /api/memory/confirm|reject|retire|edit|add. Styles: screens/memory.css (prefix mem-). */
(() => {
  "use strict";
  const { h, fmt } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4.5a3 3 0 0 0-3 3v.2A3 3 0 0 0 4.5 13a3 3 0 0 0 1.8 4.6A3 3 0 0 0 12 18V6a2.5 2.5 0 0 0-3-1.5z"/><path d="M15 4.5a3 3 0 0 1 3 3v.2a3 3 0 0 1 1.5 5.3 3 3 0 0 1-1.8 4.6A3 3 0 0 1 12 18"/><path d="M12 9.5h-2M12 13.5h2.5"/></svg>';
  const KIND_TIP = {
    preference: "How you like things done.",
    constraint: "A rule the agent must keep.",
    pattern: "Something that keeps happening in this account.",
    number: "A number, like a budget or your break-even ROAS.",
  };
  const HZ = ["1", "3", "7"];
  const state = { q: "", kind: "", source: "", group: "kind", factLimit: 100, epsLimit: 30, epsKind: "", hz: "7" };
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== "" && v !== null && v !== undefined).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const THIS_YEAR = String(new Date().getFullYear());
  const day = (iso) => (iso ? fmt.date(String(iso).slice(0, 10), { year: String(iso).slice(0, 4) !== THIS_YEAR }) : "—");
  const post = (ctx, act, body) => ctx.api("/api/memory/" + act, { method: "POST", body });
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const pctTxt = (c) => (!ok(c) ? "—" : `${c > 0 ? "+" : c < 0 ? "−" : ""}${Math.abs(c).toFixed(Math.abs(c) < 10 ? 1 : 0)}%`);
  const th = (txt, tipText, cls) => { const c = h("th", { scope: "col", class: cls || null }, txt); if (tipText) K.tip(c, tipText); return c; };

  /* ------------------------------------------------------------ outcomes: did a change do its own job? */
  const SAVE = /^(budget_down|pause|ads_pause|delete|ads_delete|kill)$/, GROW = /^(budget_up|scale|launch|launch_test|activate|ads_activate|reactivate|ads_reactivate)$/;
  function aimOf(action, what) {
    const a = String(action || "");
    if (SAVE.test(a)) return "save";
    if (GROW.test(a)) return "grow";
    const w = String(what || "").toLowerCase();
    if (/\b(lowered|cut|reduced|paused|deleted|turned off)\b/.test(w)) return "save";
    if (/\b(raised|increased|launched|turned on|activated|reactivated|scaled)\b/.test(w)) return "grow";
    return "";
  }
  /** "pos", "neg" or "" (no verdict) */
  function judge(aim, x) {
    const c = x.roas_change_pct;
    if (!aim || !ok(c)) return "";
    const sp = ok(x.spend_before) && ok(x.spend_after) ? x.spend_after - x.spend_before : null;
    const pu = ok(x.purchases_before) && ok(x.purchases_after) ? x.purchases_after - x.purchases_before : null;
    if (aim === "save") { if (c < -5) return "neg"; return sp !== null && sp < 0 ? "pos" : ""; }
    if (c < -10) return "neg";
    if (pu !== null && pu < 0) return "neg";
    return pu !== null && pu > 0 ? "pos" : "";
  }
  const AIM_WORD = { save: "Aim: save spend without losing ROAS.", grow: "Aim: more purchases with ROAS within 10%." };
  const VERDICT = { pos: "Did its job", neg: "Did not", "": "No verdict" };
  /** one horizon: "7d ▲ 12%" with only the arrow tinted by the verdict; hover for before and after */
  function chip(hz, x, aim) {
    const done = x && x.status === "done";
    const t = done ? judge(aim, x) : "";
    const c0 = done ? x.roas_change_pct : null;
    const c = h("span", { class: ["mem-oc", t, !done && "off"], tabindex: done ? "0" : null,
      "aria-label": `${hz} day${hz === "1" ? "" : "s"} later: ${done ? (ok(c0) ? "ROAS " + pctTxt(c0) : "no ROAS") + ". " + VERDICT[t] : (x && x.status) || "not due yet"}` },
      h("small", null, hz + "d"), done && ok(c0) ? h("i", { "aria-hidden": "true" }, c0 > 0 ? "▲" : c0 < 0 ? "▼" : "") : null,
      h("b", { class: "num" }, done && ok(c0) ? pctTxt(c0).replace(/^[+−]/, "") : "—"));
    if (done) window.UI.hover(c, () => window.UI.tip.rows(`${hz} day${hz === "1" ? "" : "s"} before and after` + (aim ? ` · ${VERDICT[t]}` : ""), [
      { value: `${fmt.roas(x.roas_before, { exact: true })} → ${fmt.roas(x.roas_after, { exact: true })}`, color: "var(--accent)", name: "ROAS" },
      { value: `${fmt.inr(x.spend_before)} → ${fmt.inr(x.spend_after)}`, color: "var(--s4)", name: "spend a day" },
      { value: `${fmt.num(x.purchases_before)} → ${fmt.num(x.purchases_after)}`, color: "var(--s4)", name: "purchases" },
      ...(x.promo_days ? [{ value: String(x.promo_days), color: "transparent", name: "sale days in the windows" }] : []),
      ...(aim ? [{ value: "", color: "transparent", name: AIM_WORD[aim] }] : [])]));
    return c;
  }
  const chips = (o, action, what) => { const aim = aimOf(action, what); return h("span", { class: "mem-ocs" }, HZ.map((k) => chip(k, (o || {})[k], aim))); };

  /* ------------------------------------------------------------ load */
  function render(el, ctx) {
    el.classList.add("mem");
    K.skeleton(el, "dashboard");
    return load(ctx).then((d) => draw(el, d, ctx), (e) => K.emptyState(el, { art: "search", title: "Could not read the memory: " + e.message }));
  }
  function load(ctx) {
    return ctx.api("/api/memory?" + qs({ kind: state.kind, source: state.source, limit: state.factLimit, eps_limit: state.epsLimit, episode_kind: state.epsKind }));
  }
  /** up to 800 recent changes (4 pages of 200) for the effect histogram, the verdicts and the weekly counts */
  let pool = null;
  function changes(ctx) {
    if (pool) return pool;
    pool = Promise.all([0, 200, 400, 600].map((o) => ctx.api("/api/memory?" + qs({ limit: 1, eps_limit: 200, eps_offset: o, episode_kind: "change" })).catch(() => null)))
      .then((pages) => pages.flatMap((p) => (p && p.episodes ? p.episodes.rows : [])));
    setTimeout(() => { pool = null; }, 60000);
    return pool;
  }

  /* ------------------------------------------------------------ the metric header */
  function header(d, eps) {
    const c = d.counts, wait = c.candidates || 0;
    const judged = eps.map((e) => { const x = (e.outcome || {})["7"]; return x && x.status === "done" ? judge(aimOf(e.action, e.what), x) : null; }).filter((v) => v === "pos" || v === "neg");
    const good = judged.filter((v) => v === "pos").length;
    const share = c.episodes ? c.episodes_with_outcomes / c.episodes : null;
    const acct = (d.facts.rows || []).filter((f) => f.subject && f.subject.group === "account").length;
    return K.takeaway({
      verdict: wait ? "attention" : "good",
      status: wait ? `${wait} waiting for you` : "Up to date",
      say: d.last_reflect ? `Last nightly review ${day(d.last_reflect)}.` : "No nightly review yet.",
      numbers: [
        { id: "mem-facts", label: "Facts true now", num: c.facts_active, fmt: fmt.num, sub: d.last_reflect ? `review ${day(d.last_reflect)}` : null,
          help: "Facts that are true today. Before each decision the agent reads the ones about the campaigns involved, plus the account's." },
        { id: "mem-wait", label: "Waiting for you", num: wait, fmt: fmt.num, sub: wait ? "confirm or reject" : "none",
          help: "Things the agent thinks it learned. It does not use one until you confirm it; one nobody confirms retires after 30 days." },
        { id: "mem-eps", label: "Events", num: c.episodes, fmt: fmt.num, sub: share !== null ? `${fmt.pct(share)} measured` : null,
          help: "Every change, proposal and decision the agent knows about, with the date and who did it. Measured: the ROAS 1, 3 and 7 days later is known." },
        judged.length ? { id: "mem-job", label: "Did its job, 7d", value: fmt.pct(good / judged.length), sub: `${good}/${judged.length} judged`,
          help: "Of recent changes with a 7-day verdict, the share that did their own job. A cut or pause: ROAS held and spend came down. A raise or launch: more purchases with ROAS within 10%." } : null,
        { id: "mem-old", label: "Replaced", num: c.facts_superseded_total, fmt: fmt.num, sub: `${fmt.num(c.retired)} retired · ${fmt.num(acct)} acct`,
          help: "Old versions of facts, kept so you can see what was true before. Open History on any fact." },
      ],
      action: wait ? { label: "Review", onClick: () => document.querySelector('[data-card="waiting"]')?.scrollIntoView({ behavior: "smooth", block: "start" }) } : null,
    });
  }

  /* ------------------------------------------------------------ waiting for you */
  function waitingCard(d, ctx, reload) {
    const list = h("div", { class: "mem-cl" });
    if (!d.candidates.length) K.emptyState(list, { art: "calm", title: "Nothing waiting" });
    else d.candidates.forEach((f) => list.append(candRow(f, ctx, reload)));
    return K.card({ id: "waiting", title: "Waiting for you", span: 12, sub: d.candidates.length ? String(d.candidates.length) : null,
      help: "The agent only uses one of these after you confirm it. The nightly review turns a pattern seen three times or more into a candidate; a run can add a guess too. Reject drops it. Unconfirmed candidates retire after 30 days.",
      body: list });
  }
  function candRow(f, ctx, reload) {
    const yes = h("button", { type: "button", class: "btn primary sm" }, "Confirm");
    const edit = h("button", { type: "button", class: "btn line sm" }, "Edit");
    const no = h("button", { type: "button", class: "btn text sm" }, "Reject");
    K.tip(edit, "Put it in your own words, then confirm.");
    edit.addEventListener("click", () => editModal(f, ctx, reload, { confirm: true }));
    yes.addEventListener("click", async () => {
      yes.disabled = no.disabled = true;
      try { await post(ctx, "confirm", { id: f.id }); K.toast("Confirmed. Used from the next run.", "ok"); reload(); }
      catch (e) { K.toast(e.message, "err"); yes.disabled = no.disabled = false; }
    });
    no.addEventListener("click", () => whyModal({ title: "Reject this?", text: f.statement, label: "Reject", kind: "danger",
      go: async (why) => { await post(ctx, "reject", { id: f.id, why }); K.toast("Rejected. The agent will not use it.", "ok"); reload(); } }));
    const nEv = (f.evidence_read || []).length + (f.evidence_more || 0);
    const evBtn = nEv ? h("button", { type: "button", class: "btn text sm mem-evb", onclick: () => evidenceDrawer(f) }, `Evidence · ${nEv}`) : null;
    const st = h("p", { class: "mem-st" }, f.statement);
    K.tip(st, f.statement);
    return h("article", { class: "mem-cand" },
      h("div", { class: "mem-cm" }, st,
        h("div", { class: "mem-meta" },
          K.chip(f.kind_label, "neutral"), h("span", null, f.source_label), h("span", { class: "num" }, day(f.since)),
          ok(f.confidence) ? h("span", { class: "mem-cf num" }, h("i", { style: { "--w": `${Math.round(f.confidence * 100)}%` } }), h("b", null, `${Math.round(f.confidence * 100)}%`)) : null,
          f.conflict ? K.chip("Disagrees with you", "attention") : null, evBtn)),
      h("div", { class: "mem-act" }, no, edit, yes));
  }
  function evidenceDrawer(f) {
    const ev = f.evidence_read || [];
    window.UI.drawer({ title: "Evidence", sub: f.kind_label + " · " + f.source_label, body(b) {
      b.append(h("p", { class: "mem-st" }, f.statement),
        f.conflict ? h("p", { class: "mem-hs" }, "Disagrees with what you said: ", h("q", null, f.conflict.statement), ". Your fact stays unless you change it.") : null,
        h("ul", { class: "mem-evl" }, ev.map((x) => h("li", null,
          h("span", { class: "num mem-hs" }, x.date ? day(x.date) : x.ref),
          h("span", { class: "mem-evt" }, x.text),
          x.type === "episode" ? chips(x.outcome, x.action, x.text) : null))),
        f.evidence_more ? h("p", { class: "mem-hs" }, `+${f.evidence_more} more`) : null);
    } });
  }

  /* ------------------------------------------------------------ modals */
  function whyModal({ title, text, label, kind, go }) {
    let ta;
    window.UI.modal({
      title,
      body(el) {
        ta = h("textarea", { class: "field mem-ta", rows: "3", placeholder: "Why (optional)", "aria-label": "Why (optional)" });
        el.append(h("p", { class: "mem-mq" }, text), ta);
      },
      actions: [{ label: "Cancel", kind: "text" }, { label, kind, onClick: () => go(ta.value.trim()) }],
    });
  }
  /** Edit a fact. With {confirm: true} (a candidate): save the owner's words, then confirm. The server's edit already makes
      the new version active; confirm runs only if what comes back is still waiting. */
  function editModal(f, ctx, reload, { confirm = false } = {}) {
    let ta;
    window.UI.modal({
      title: confirm ? "Edit, then confirm" : "Edit this fact",
      body(el) {
        ta = h("textarea", { class: "field mem-ta", rows: "4", "aria-label": "The fact" });
        ta.value = f.statement;
        el.append(ta, h("p", { class: "mem-hs" }, "The old version stays in its history."));
      },
      actions: [{ label: "Cancel", kind: "text" }, { label: confirm ? "Save and confirm" : "Save", kind: "primary", onClick: async () => {
        const v = ta.value.trim();
        if (!v) { K.toast("Write the fact first.", "warn"); return false; }
        if (v === f.statement && !confirm) return true;
        let id = f.id, status = f.status;
        if (v !== f.statement) { const r = await post(ctx, "edit", { id: f.id, statement: v }); id = r.id; status = r.fact ? r.fact.status : "active"; }
        if (confirm && status === "candidate") await post(ctx, "confirm", { id });
        K.toast(confirm ? "Confirmed in your words." : "Saved. The old version is in its history.", "ok"); reload();
      } }],
    });
  }
  function addModal(ctx, reload) {
    let ta, kind, subj;
    window.UI.modal({
      title: "Add a fact",
      body(el) {
        ta = h("textarea", { class: "field mem-ta", rows: "3", placeholder: "For example: never raise a budget on a Friday", "aria-label": "The fact" });
        kind = h("select", { class: "field", "aria-label": "Kind" }, h("option", { value: "" }, "Let the agent decide"),
          Object.keys(KIND_TIP).map((k) => h("option", { value: k }, { preference: "Preference", constraint: "Rule", pattern: "Pattern", number: "Number" }[k])));
        subj = h("input", { class: "field", type: "text", placeholder: "account, or a campaign / ad set id", "aria-label": "About", autocomplete: "off", spellcheck: "false" });
        el.append(h("label", { class: "mem-fl" }, h("span", null, "The fact"), ta),
          h("div", { class: "mem-two" }, h("label", { class: "mem-fl" }, h("span", null, "Kind"), kind), h("label", { class: "mem-fl" }, h("span", null, "About"), subj)));
      },
      actions: [{ label: "Cancel", kind: "text" }, { label: "Add", kind: "primary", onClick: async () => {
        const v = ta.value.trim();
        if (!v) { K.toast("Write the fact first.", "warn"); return false; }
        const r = await post(ctx, "add", { statement: v, kind: kind.value, subject: subj.value.trim() });
        K.toast(r.decision === "noop" ? "The agent already knew that." : r.decision === "supersede" ? "Added. It replaces an older fact." : r.decision === "retire" ? "Done. That fact is retired." : "Added.", "ok");
        reload();
      } }],
    });
  }

  /* ------------------------------------------------------------ history drawer */
  function historyDrawer(f, ctx) {
    window.UI.drawer({
      title: "History", sub: f.subject.label, tags: [{ label: f.kind_label, kind: "hold" }],
      body(b) {
        K.skeleton(b, ["row", "row", "row"]);
        ctx.api(`/api/memory/fact/${f.id}/history`).then((r) => {
          const word = { active: "True now", candidate: "Waiting", superseded: "Replaced", retired: "Retired", rejected: "Rejected" };
          b.replaceChildren(h("ol", { class: "mem-hist" }, r.chain.map((x) => h("li", { class: [x.id === r.current && "now"] },
            h("div", { class: "mem-hh" }, K.chip(word[x.status] || x.status, x.status === "active" ? "good" : x.status === "candidate" ? "attention" : "neutral"),
              h("span", { class: "num" }, `${day(x.since)} – ${x.until ? day(x.until) : "now"}`), h("span", { class: "num" }, "F" + x.id)),
            h("p", { class: "mem-st" }, x.statement),
            h("p", { class: "mem-hs" }, x.source_label, x.source_by && x.source_by !== x.source ? ` (${x.source_by})` : "",
              x.changed_by ? ` · ${x.status} by ${x.changed_by}` : "", x.merged_into ? ` · merged into F${x.merged_into}` : "", x.why ? ` · ${x.why}` : "")))));
        }, (e) => b.replaceChildren(h("p", { class: "mem-hs" }, e.message)));
      },
    });
  }

  /* ------------------------------------------------------------ charts */
  function effectCard(eps) {
    const box = h("div", { class: "mem-big" });
    const draw = () => {
      const vals = eps.map((e) => { const x = (e.outcome || {})[state.hz]; return x && x.status === "done" && ok(x.roas_change_pct) ? { value: +x.roas_change_pct, label: shortWhat(e) } : null; }).filter(Boolean);
      if (!vals.length) { K.emptyState(box, { art: "chart", title: "No measured changes yet" }); return; }
      K.charts.hist(box, vals, { fmt: (v) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(Math.round(v))}%`, xLabel: `ROAS change, ${state.hz} days after`, unit: "changes",
        marks: [{ value: 0, label: "No change" }], height: 240, label: `ROAS change ${state.hz} days after each change` });
    };
    const seg = K.seg(HZ.map((x) => ({ value: x, label: x + "d" })), state.hz, (v) => { state.hz = v; draw(); }, { small: true, label: "Days after" });
    const n = eps.filter((e) => ((e.outcome || {})["7"] || {}).status === "done").length;
    const card = K.card({ id: "effect", title: "Effect of changes on ROAS", span: 8, hero: true, sub: `${fmt.num(eps.length)} recent · ${fmt.num(n)} at 7d`, tools: [seg.el], body: box,
      help: "Each recent change in Ads Manager (budget, pause, launch) and the ROAS change 1, 3 or 7 days later against the same number of days before. Left of the zero line: ROAS fell. Solid line: mean; dashed: median. Hover a bar for the changes in it." });
    draw();
    return card;
  }
  const shortWhat = (e) => String(e.what || "").replace(/^\S+\s\S+\s/, "").slice(0, 60);
  function verdictCard(eps) {
    const box = h("div");
    const tally = { pos: 0, neg: 0, none: 0 };
    for (const e of eps) { const x = (e.outcome || {})["7"]; if (!x || x.status !== "done") continue; const t = judge(aimOf(e.action, e.what), x); tally[t || "none"]++; }
    const parts = [{ name: "Did its job", value: tally.pos, color: "var(--accent)" }, { name: "Did not", value: tally.neg, color: "var(--neg)" }, { name: "No verdict", value: tally.none, color: "var(--s3)" }];
    if (!(tally.pos + tally.neg + tally.none)) K.emptyState(box, { art: "chart", title: "No 7-day outcomes yet" });
    else K.charts.donut(box, parts, { center: tally.pos + tally.neg ? fmt.pct(tally.pos / (tally.pos + tally.neg)) : "—", sub: "did its job", size: 132, label: "Verdicts on recent changes at 7 days" });
    return K.card({ id: "verdicts", title: "Verdicts at 7 days", span: 4, body: box,
      help: "A cut or pause did its job when ROAS held (no fall over 5%) and spend came down. A raise or launch did when purchases rose and ROAS fell no more than 10%. Anything else has no verdict." });
  }
  function kindCard(d) {
    const box = h("div");
    const parts = (d.filters.kinds || []).map((k) => ({ name: k.label, value: k.n }));
    if (!parts.length) K.emptyState(box, { art: "box", title: "No facts yet" });
    else K.charts.donut(box, parts, { center: fmt.num(d.counts.facts_active), sub: "facts", size: 132, label: "Facts by kind" });
    return K.card({ id: "kinds", title: "Facts by kind", span: 4, body: box, help: "Numbers (budgets, break-even), rules, preferences and patterns. Hover a slice for the count." });
  }
  function sourceCard(d) {
    const box = h("div");
    const parts = (d.filters.sources || []).map((k) => ({ name: k.label, value: k.n }));
    if (!parts.length) K.emptyState(box, { art: "box", title: "No facts yet" });
    else K.charts.donut(box, parts, { center: String(parts.length), sub: "sources", size: 132, label: "Facts by source" });
    return K.card({ id: "sources", title: "Facts by source", span: 4, body: box, help: "Where each fact came from: you, Meta's change log, the brand brain or the data." });
  }
  function weeksCard(eps) {
    const box = h("div");
    const wk = (iso) => { const d = new Date(String(iso).slice(0, 10) + "T00:00:00"); const dow = (d.getDay() + 6) % 7; d.setDate(d.getDate() - dow); return d.toISOString().slice(0, 10); };
    const by = new Map();
    for (const e of eps) { if (!e.date) continue; const k = wk(e.date); by.set(k, (by.get(k) || 0) + 1); }
    const keys = [...by.keys()].sort().slice(-12);
    if (keys.length < 2) K.emptyState(box, { art: "chart", title: "Too few changes to chart" });
    else K.charts.vbars(box, keys.map((k) => ({ label: fmt.date(k), value: by.get(k), note: "changes" })), { fmt: fmt.num, height: 180, label: "Changes per week", labelCol: "Week of", valueCol: "Changes" });
    return K.card({ id: "weeks", title: "Changes per week", span: 4, body: box, help: "Changes in Ads Manager per week (Monday start), from the most recent changes the memory holds." });
  }

  /* ------------------------------------------------------------ facts */
  function factsCard(d, ctx, reload) {
    const search = h("input", { class: "field mem-q", type: "search", placeholder: "Search facts and events", "aria-label": "Search memory", value: state.q, autocomplete: "off" });
    const kindSel = h("select", { class: "field", "aria-label": "Kind" }, h("option", { value: "" }, "Every kind"),
      d.filters.kinds.map((k) => h("option", { value: k.id, selected: k.id === state.kind || null }, `${k.label} · ${k.n}`)));
    const srcSel = h("select", { class: "field", "aria-label": "Source" }, h("option", { value: "" }, "Every source"),
      d.filters.sources.map((x) => h("option", { value: x.id, selected: x.id === state.source || null }, `${x.label} · ${x.n}`)));
    const group = K.seg([{ value: "kind", label: "Kind" }, { value: "subject", label: "About" }], state.group, (v) => { state.group = v; paint(); }, { small: true, label: "Group facts by" });
    const add = h("button", { type: "button", class: "btn line sm", onclick: () => addModal(ctx, reload) }, "Add a fact");
    const body = h("div", { class: "mem-fb" });
    const count = h("span", { class: "k-sub num" });
    let searchHits = null, qt = 0, token = 0, epsPaint = null;

    async function runSearch() {
      const my = ++token;
      state.q = search.value.trim();
      if (!state.q) { searchHits = null; paint(); epsPaint && epsPaint(null); return; }
      try {
        const r = await ctx.api("/api/memory/search?" + qs({ q: state.q, kind: state.kind, source: state.source }));
        if (my !== token) return;
        searchHits = r; paint(); epsPaint && epsPaint(r);
      } catch (e) { if (my === token) K.toast(e.message, "err"); }
    }
    search.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(runSearch, 250); });
    kindSel.addEventListener("change", () => { state.kind = kindSel.value; state.factLimit = 100; state.q ? runSearch() : reload(); });
    srcSel.addEventListener("change", () => { state.source = srcSel.value; state.factLimit = 100; state.q ? runSearch() : reload(); });

    function row(f) {
      const live = f.status === "active";
      const btn = (label, fn) => h("button", { type: "button", class: "btn text sm", onclick: (e) => { e.stopPropagation(); fn(); } }, label);
      const txt = h("span", { class: "mem-ftx" }, f.statement);
      K.tip(txt, f.statement);
      const flag = f.contradicted ? h("span", { class: "mem-flag", tabindex: "0" }, "▼ data disagrees") : !live ? h("span", { class: "mem-flag off" }, { superseded: "Replaced", retired: "Retired", rejected: "Rejected", candidate: "Waiting" }[f.status] || f.status) : null;
      if (f.contradicted) K.tip(flag, `${f.contradicted.metric} is ${f.contradicted.data} (checked ${day(f.contradicted.checked)})`);
      const tr = h("tr", { tabindex: "0", onclick: (e) => { if (!e.target.closest("button")) historyDrawer(f, ctx); }, onkeydown: (e) => { if (e.key === "Enter" && e.target === tr) historyDrawer(f, ctx); } },
        h("td", { class: "mem-ft" }, h("span", { class: ["mem-dot", live ? "on" : "off"], "aria-hidden": "true" }), txt, flag),
        h("td", { class: "mem-fa" }, f.subject.label),
        h("td", null, f.kind_label),
        h("td", { class: "mem-fs" }, f.source_label),
        h("td", { class: "num" }, day(f.since)),
        h("td", { class: "n num" }, fmt.num(f.use_count || 0)),
        h("td", { class: "mem-ra" },
          live ? btn("Edit", () => editModal(f, ctx, reload)) : null,
          live ? btn("Retire", () => whyModal({ title: "Retire this fact?", text: f.statement, label: "Retire", kind: "danger",
            go: async (why) => { await post(ctx, "retire", { id: f.id, why }); K.toast("Retired. The agent stops using it.", "ok"); reload(); } })) : null,
          btn("History", () => historyDrawer(f, ctx))));
      return tr;
    }
    function paint() {
      const rows = searchHits ? searchHits.facts : d.facts.rows;
      const head = h("thead", null, h("tr", null, th("Fact"), th("About"), th("Kind", "Number, rule, preference or pattern."), th("Source", "You, Meta's change log, the brand brain, or the data."),
        th("Since", "The day it became true."), th("Used", "How many times a run read it.", "n"), h("th")));
      const groups = new Map();
      for (const f of rows) { const k = state.group === "kind" ? f.kind_label : f.subject.label; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(f); }
      const keys = [...groups.keys()];
      if (state.group === "subject") keys.sort((a, b) => (groups.get(a)[0].subject.group === "account" ? -1 : 0) - (groups.get(b)[0].subject.group === "account" ? -1 : 0) || groups.get(b).length - groups.get(a).length);
      const tb = h("tbody", null, keys.map((k) => [h("tr", { class: "mem-g" }, h("th", { colspan: "7", scope: "rowgroup" }, k, h("span", { class: "num" }, String(groups.get(k).length)))), groups.get(k).map(row)]));
      const total = searchHits ? rows.length : d.facts.total;
      count.textContent = searchHits ? `${fmt.num(total)} match` : `${fmt.num(total)}${state.kind || state.source ? " filtered" : ""}`;
      const more = !searchHits && d.facts.total > d.facts.rows.length
        ? h("button", { type: "button", class: "btn line sm", onclick: () => { state.factLimit += 100; reload(); } }, `Show more · ${fmt.num(d.facts.total - d.facts.rows.length)}`) : null;
      body.replaceChildren(rows.length ? h("div", { class: "tw" }, h("table", { class: "led mem-tbl" }, head, tb)) : K.emptyState(null, { art: "search", title: searchHits ? "No fact matches" : "No facts for these filters" }),
        more ? h("div", { class: "mem-more" }, more) : "");
    }
    paint();
    const card = K.card({ id: "facts", title: "Facts the agent knows", span: 12, cls: "mem-facts",
      help: "Each fact has a source and the day it became true. A new fact replaces the old one, which stays in its history. You can also edit memory/facts.md; your edits there win at the next nightly review.",
      tools: [add], body: h("div", null, h("div", { class: "mem-bar" }, search, kindSel, srcSel, group.el), body) });
    card.querySelector(".card-h h2").after(count);
    card.bindEpisodes = (fn) => { epsPaint = fn; if (state.q) runSearch(); };
    return card;
  }

  /* ------------------------------------------------------------ things that happened */
  function episodesCard(d, reload) {
    const kinds = d.episodes.kinds || [];
    const seg = K.seg([{ value: "", label: "All" }, ...kinds.map((k) => ({ value: k.id, label: k.label }))], state.epsKind,
      (v) => { state.epsKind = v; state.epsLimit = 30; reload(); }, { small: true, label: "Kind of event" });
    const list = h("div");
    const sub = h("span", { class: "k-sub num" });
    function item(e) {
      const what = h("span", { class: "mem-ewt" }, e.what);
      K.tip(what, { title: e.kind_label + (e.who ? " · " + e.who : ""), body: [e.what, e.why ? "Why: " + e.why : null].filter(Boolean).join(" ") });
      return h("li", null,
        h("time", { class: "num" }, day(e.date), e.at && e.at.length > 10 ? h("small", null, e.at.slice(11, 16)) : null),
        h("span", { class: "mem-ek" }, e.kind_label), what, chips(e.outcome, e.action, e.what));
    }
    function paint(hits) {
      const rows = hits ? hits.episodes : d.episodes.rows;
      sub.textContent = hits ? `${fmt.num(rows.length)} match` : fmt.num(d.episodes.total);
      const more = !hits && d.episodes.total > d.episodes.rows.length
        ? h("button", { type: "button", class: "btn line sm", onclick: () => { state.epsLimit += 30; reload(); } }, `Show more · ${fmt.num(d.episodes.total - d.episodes.rows.length)}`) : null;
      list.replaceChildren(rows.length ? h("ul", { class: "mem-el" }, rows.map(item)) : K.emptyState(null, { art: "inbox", title: hits ? "Nothing matches" : "Nothing recorded yet" }),
        more ? h("div", { class: "mem-more" }, more) : "");
    }
    paint(null);
    const card = K.card({ id: "events", title: "Things that happened", span: 8, tools: [seg.el], body: list,
      help: "Changes in Meta, the agent's proposals and your decisions, newest first. The three numbers are the ROAS change 1, 3 and 7 days later against the same days before; the arrow is tinted when the change did (or did not) do its job. Hover for spend and purchases." });
    card.querySelector(".card-h h2").after(sub);
    card.paint = paint;
    return card;
  }

  /* ------------------------------------------------------------ what the agent will read */
  function previewCard(ctx) {
    const ent = h("input", { class: "field", type: "text", placeholder: "Campaign or ad set id", "aria-label": "Campaign or ad set id", autocomplete: "off", spellcheck: "false" });
    const sit = h("input", { class: "field", type: "text", placeholder: "Situation, e.g. raise budget 25%", "aria-label": "The situation", autocomplete: "off" });
    const go = h("button", { type: "button", class: "btn primary sm" }, "Show");
    const meter = h("div", { class: "mem-pm" });
    const out = h("div", { class: "mem-pv", "aria-live": "polite" });
    K.emptyState(out, { art: "search", title: "Type a situation, press Show" });
    async function run() {
      go.disabled = true;
      K.skeleton(out, ["row", "row"]);
      try {
        const r = await ctx.api("/api/memory/preview?" + qs({ entity: ent.value.trim(), situation: sit.value.trim() }));
        const share = r.budget ? Math.min(1, r.chars / r.budget) : 0;
        meter.replaceChildren(h("span", { class: "mem-bar1" }, h("i", { style: { width: `${(share * 100).toFixed(1)}%` } })), h("span", { class: "num" }, `${fmt.num(r.chars)} / ${fmt.num(r.budget)} chars`));
        if (r.sections && r.sections.length) K.tip(meter, "Parts: " + r.sections.join(", "));
        out.replaceChildren(h("pre", { class: "mem-pre" }, r.text || r.hint || "Nothing yet."));
      } catch (e) { out.replaceChildren(h("p", { class: "mem-hs" }, e.message)); }
      finally { go.disabled = false; }
    }
    go.addEventListener("click", run);
    for (const i of [ent, sit]) i.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
    return K.card({ id: "preview", title: "What the agent will read", span: 4,
      help: "Before each decision the agent gets one block of memory: your standing instructions, today's facts about the campaigns in the decision and the account, the most similar past events with what came next, and the playbook cards. This shows that block word for word. Looking does not count as using a fact.",
      body: h("div", { class: "mem-prev" }, h("div", { class: "mem-pf" }, ent, sit, go), meter, out) });
  }

  /* ------------------------------------------------------------ render */
  async function draw(el, d, ctx) {
    const reload = () => load(ctx).then((n) => draw(el, n, ctx), (e) => K.toast(e.message, "err"));
    if (!d.exists) {
      el.replaceChildren();
      K.emptyState(el, { art: "box", title: "No memory yet", action: { label: "Open Setup", href: "#setup" } });
      return;
    }
    const eps = await changes(ctx);
    el.replaceChildren(header(d, eps));
    const facts = factsCard(d, ctx, reload);
    const events = episodesCard(d, reload);
    K.layout(el, "memory", [
      d.candidates.length ? waitingCard(d, ctx, reload) : null,
      effectCard(eps),
      verdictCard(eps),
      kindCard(d),
      sourceCard(d),
      weeksCard(eps),
      facts,
      events,
      previewCard(ctx),
      d.candidates.length ? null : waitingCard(d, ctx, reload),
    ]);
    facts.bindEpisodes(events.paint);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "memory", label: "Memory", icon: ICON, render, keywords: "facts remembers history",
    about: "What the agent remembers about this brand: facts it works from, guesses waiting for your yes, and how past changes turned out.",
    badge: async (ctx) => { const d = await ctx.api("/api/memory?counts=1"); return (d.counts || {}).candidates || 0; },
  });
})();
