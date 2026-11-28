/* Memory: what the agent remembers about this brand, what waits for the owner, and what a run will read.
   1. Counts: facts the agent knows, waiting for you, things that happened, how many have outcomes, facts replaced.
   2. Waiting for you: candidates (patterns the nightly review saw, guesses a run made) with their evidence and
      Confirm or Reject. The agent never uses a candidate until the owner confirms it.
   3. Facts the agent knows: search, filters by kind and source, grouped by kind or by what it is about; per row Edit,
      Retire and History (a drawer with every version). Add a fact of your own.
   4. Things that happened: dated changes, proposals and decisions with the ROAS change 1, 3 and 7 days later against
      the same number of days before. A chip is green or red by whether the change did its own job (a budget cut or
      pause that kept ROAS and saved spend is good; a raise or launch that brought more purchases without ROAS falling
      more than 10% is good); anything else stays neutral, with only the arrow and the number.
   5. What the agent will read: a campaign id and a situation in, the exact working memory text out.
   Reads GET /api/memory, /api/memory/search, /api/memory/fact/<id>/history, /api/memory/preview.
   Writes POST /api/memory/confirm|reject|retire|edit|add (all through core/memory/agent_memory.py; facts.md follows). */
(() => {
  "use strict";
  const { h, fmt, info } = window.UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4.5a3 3 0 0 0-3 3v.2A3 3 0 0 0 4.5 13a3 3 0 0 0 1.8 4.6A3 3 0 0 0 12 18V6a2.5 2.5 0 0 0-3-1.5z"/><path d="M15 4.5a3 3 0 0 1 3 3v.2a3 3 0 0 1 1.5 5.3 3 3 0 0 1-1.8 4.6A3 3 0 0 1 12 18"/><path d="M12 9.5h-2M12 13.5h2.5"/></svg>';
  const KIND_TIP = {
    preference: "How you like things done.",
    constraint: "A rule the agent must keep.",
    pattern: "Something that keeps happening in this account.",
    number: "A number, like a budget or your break-even ROAS.",
  };
  const HZ = ["1", "3", "7"];
  const state = { q: "", kind: "", source: "", group: "kind", factLimit: 100, epsLimit: 30, epsKind: "" };
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== "" && v !== null && v !== undefined).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const THIS_YEAR = String(new Date().getFullYear());
  const day = (iso) => (iso ? fmt.date(String(iso).slice(0, 10), { year: String(iso).slice(0, 4) !== THIS_YEAR }) : "—");
  const post = (ctx, act, body) => ctx.api("/api/memory/" + act, { method: "POST", body });
  const pctTxt = (c) => (c === null || c === undefined ? "—" : `${c > 0 ? "+" : c < 0 ? "−" : ""}${Math.abs(c).toFixed(Math.abs(c) < 10 ? 1 : 0)}%`);

  function render(el, ctx) {
    el.classList.add("mem");
    window.UI.skeleton(el, ["tile", "tile", "tile", "tile"]);
    return load(ctx).then((d) => draw(el, d, ctx), (e) => window.UI.empty(el, { title: "Could not read the memory", hint: e.message, icon: "error" }));
  }

  function load(ctx) {
    return ctx.api("/api/memory?" + qs({ kind: state.kind, source: state.source, limit: state.factLimit, eps_limit: state.epsLimit, episode_kind: state.epsKind }));
  }

  /* ------------------------------------------------------------ 1. counts */
  function counts(d) {
    const c = d.counts;
    const tile = (label, value, tipText, sub, cls) => h("div", { class: ["kpi", "card", cls] },
      h("span", { class: "kpi-l" }, label, info(tipText)), h("b", { class: "kpi-v num" }, fmt.num(value)), sub ? h("small", { class: "mem-ks" }, sub) : null);
    const share = c.episodes ? Math.round((c.episodes_with_outcomes / c.episodes) * 100) : 0;
    return h("section", { class: "kpis", "aria-label": "Memory counts" },
      tile("Facts the agent knows", c.facts_active, "Facts that are true today. The agent reads the ones about the campaigns in each decision, plus the account's.", d.last_reflect ? `last review ${day(d.last_reflect)}` : "no nightly review yet"),
      tile("Waiting for you", c.candidates, "Things the agent thinks it has learned. It does not use them until you confirm.", c.candidates ? "confirm or reject below" : "nothing waiting", c.candidates ? "mem-wait" : null),
      tile("Things that happened", c.episodes, "Every change, proposal and decision the agent knows about, with the date and who did it.", `${fmt.num(c.episodes_with_outcomes)} with outcomes (${share}%)`),
      tile("Replaced over time", c.facts_superseded_total, "Old versions of facts, kept so you can see what was true before. Open History on any fact.", `${fmt.num(c.retired)} retired, ${fmt.num(c.rejected)} rejected`));
  }

  /* ------------------------------------------------------------ outcome chips */
  /** What a change was for, from its action (or, for evidence rows, its words): "save" (cut, pause, delete) or "grow"
      (raise, launch, turn on). Anything else has no clear aim and its chips stay neutral. */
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
  const ok2 = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  /** Did the change do its own job? "pos", "neg" or "" (neutral). */
  function judge(aim, x) {
    const c = x.roas_change_pct;
    if (!aim || c === null || c === undefined) return "";
    const sp = ok2(x.spend_before) && ok2(x.spend_after) ? x.spend_after - x.spend_before : null;
    const pu = ok2(x.purchases_before) && ok2(x.purchases_after) ? x.purchases_after - x.purchases_before : null;
    if (aim === "save") {
      if (c < -5) return "neg";                       // ROAS fell: the cut cost more than it saved
      return sp !== null && sp < 0 ? "pos" : "";      // ROAS held and spend came down
    }
    if (c < -10) return "neg";                        // a raise that pushed ROAS down by more than 10%
    if (pu !== null && pu < 0) return "neg";          // spent more for fewer purchases
    return pu !== null && pu > 0 ? "pos" : "";        // more purchases at a ROAS that held
  }
  const AIM_WORD = { save: "Aim: save spend without losing ROAS.", grow: "Aim: more purchases with ROAS within 10%." };
  const VERDICT = { pos: "It did its job.", neg: "It did not do its job.", "": "No clear verdict." };
  function chip(h_, x, aim) {
    const done = x && x.status === "done";
    const t = done ? judge(aim, x) : "";
    const c0 = done ? x.roas_change_pct : null;
    const arrow = c0 > 0 ? "\u2191" : c0 < 0 ? "\u2193" : "";
    const c = h("span", { class: ["mem-oc", t, !done && "off"], tabindex: done ? "0" : null,
      "aria-label": `${h_} day${h_ === "1" ? "" : "s"} later: ${done ? (c0 === null || c0 === undefined ? "no ROAS" : "ROAS " + pctTxt(c0)) + ". " + VERDICT[t] : (x && x.status) || "not due yet"}` },
      h("small", null, h_ + "d"), h("b", { class: "num" }, done && c0 !== null && c0 !== undefined ? arrow + pctTxt(c0).replace(/^[+\u2212]/, "") : "—"));
    if (done) window.UI.hover(c, () => window.UI.tip.rows(`${h_} day${h_ === "1" ? "" : "s"} before and after` + (aim ? ` · ${VERDICT[t]}` : ""), [
      { value: `${fmt.roas(x.roas_before, { exact: true })} → ${fmt.roas(x.roas_after, { exact: true })}`, color: "var(--text)", name: "ROAS" },
      { value: `${fmt.inr(x.spend_before)} → ${fmt.inr(x.spend_after)}`, color: "var(--neutral)", name: "spend a day" },
      { value: `${fmt.num(x.purchases_before)} → ${fmt.num(x.purchases_after)}`, color: "var(--neutral)", name: "purchases" },
      ...(x.promo_days ? [{ value: String(x.promo_days), color: "var(--neutral)", name: "sale days in the windows" }] : []),
      ...(aim ? [{ value: "", color: "transparent", name: AIM_WORD[aim] }] : [])]));
    return c;
  }
  const chips = (o, action, what) => { const aim = aimOf(action, what); return h("span", { class: "mem-ocs" }, HZ.map((k) => chip(k, (o || {})[k], aim))); };

  /* ------------------------------------------------------------ 2. waiting for you */
  function waiting(d, ctx, reload) {
    const box = h("section", { class: "card mem-cands", "aria-label": "Waiting for you" },
      h("div", { class: "card-h" }, h("h2", null, "Waiting for you", d.candidates.length ? h("span", { class: "n num" }, String(d.candidates.length)) : null),
        info("The agent only uses one of these after you confirm it. Until then it is a guess: from the nightly review, which turns a pattern seen three times or more into a candidate, or from a run. Reject it and the agent drops it. A candidate nobody confirms is retired after 30 days.")));
    if (!d.candidates.length) {
      box.append(h("p", { class: "mem-none" }, "Nothing waiting. When the nightly review sees the same thing happen three times or more, it asks you here first."));
      return box;
    }
    box.append(h("div", { class: "mem-cl" }, d.candidates.map((f) => candCard(f, ctx, reload))));
    return box;
  }

  function candCard(f, ctx, reload) {
    const yes = h("button", { type: "button", class: "btn primary sm" }, "Confirm");
    const edit = h("button", { type: "button", class: "btn line sm" }, "Edit, then confirm");
    const no = h("button", { type: "button", class: "btn line sm" }, "Reject");
    edit.addEventListener("click", () => editModal(f, ctx, reload, { confirm: true }));
    yes.addEventListener("click", async () => {
      yes.disabled = no.disabled = true;
      try { await post(ctx, "confirm", { id: f.id }); window.UI.toast("Confirmed. The agent will use it from its next run.", "ok"); reload(); }
      catch (e) { window.UI.toast(e.message, "err"); yes.disabled = no.disabled = false; }
    });
    no.addEventListener("click", () => whyModal({ title: "Reject this?", text: f.statement, label: "Reject", kind: "danger",
      hint: "Optional: why it is wrong. The agent keeps your reason.",
      go: async (why) => { await post(ctx, "reject", { id: f.id, why }); window.UI.toast("Rejected. The agent will not use it.", "ok"); reload(); } }));
    const ev = f.evidence_read || [];
    return h("article", { class: "mem-cand" },
      h("p", { class: "mem-st" }, f.statement),
      h("div", { class: "mem-meta" },
        h("span", { class: "pill line" }, f.kind_label), h("span", null, f.source_label), h("span", { class: "num muted" }, "since " + day(f.since)),
        f.confidence !== null && f.confidence !== undefined ? h("span", { class: "num muted" }, `confidence ${Math.round(f.confidence * 100)}%`) : null,
        info("The agent only uses a candidate after you confirm it. Until then it stays out of every decision.", { label: "Why it waits for you" })),
      f.conflict ? h("p", { class: "mem-conf" }, "It disagrees with what you said: ", h("q", null, f.conflict.statement), ". Your fact stays unless you change it.") : null,
      ev.length ? h("details", { class: "mem-ev" },
        h("summary", null, `The evidence (${ev.length + (f.evidence_more || 0)})`),
        h("ul", null, ev.map((x) => h("li", null,
          h("span", { class: "num muted" }, x.date ? day(x.date) : x.ref),
          h("span", { class: "mem-evt" }, x.text),
          x.type === "episode" ? chips(x.outcome, x.action, x.text) : null))),
        f.evidence_more ? h("p", { class: "muted mem-more" }, `and ${f.evidence_more} more`) : null) : null,
      h("div", { class: "mem-act" }, yes, edit, no));
  }

  /* ------------------------------------------------------------ modals */
  function whyModal({ title, text, label, kind, hint, go }) {
    let ta;
    window.UI.modal({
      title,
      body(el) {
        ta = h("textarea", { class: "field mem-ta", rows: "3", placeholder: "Why (optional)", "aria-label": "Why (optional)" });
        el.append(h("p", { class: "mem-mq" }, text), h("label", { class: "mem-fl" }, h("span", null, hint), ta));
      },
      actions: [{ label: "Cancel", kind: "text" }, { label, kind, onClick: () => go(ta.value.trim()) }],
    });
  }

  /** Edit a fact's words. With {confirm: true} (a candidate): save the owner's words, then confirm, so the agent uses
      the edited version from its next run. The server's edit already makes the new version active; confirm runs only
      if what comes back is still waiting (or the words did not change). */
  function editModal(f, ctx, reload, { confirm = false } = {}) {
    let ta;
    window.UI.modal({
      title: confirm ? "Edit, then confirm" : "Edit this fact",
      body(el) {
        ta = h("textarea", { class: "field mem-ta", rows: "4", "aria-label": "The fact" });
        ta.value = f.statement;
        el.append(h("label", { class: "mem-fl" }, h("span", null, confirm
          ? "Put it in your own words. The agent uses your version from its next run; the original stays in its history."
          : "Change the words. The old version is kept in its history."), ta));
      },
      actions: [{ label: "Cancel", kind: "text" }, { label: confirm ? "Save and confirm" : "Save", kind: "primary", onClick: async () => {
        const v = ta.value.trim();
        if (!v) { window.UI.toast("Write the fact first.", "warn"); return false; }
        if (v === f.statement && !confirm) return true;
        let id = f.id, status = f.status;
        if (v !== f.statement) { const r = await post(ctx, "edit", { id: f.id, statement: v }); id = r.id; status = r.fact ? r.fact.status : "active"; }
        if (confirm && status === "candidate") await post(ctx, "confirm", { id });
        window.UI.toast(confirm ? "Confirmed in your words. The agent uses it from its next run." : "Saved. The old version is in its history.", "ok"); reload();
      } }],
    });
  }

  function addModal(d, ctx, reload) {
    let ta, kind, subj;
    window.UI.modal({
      title: "Add a fact",
      body(el) {
        ta = h("textarea", { class: "field mem-ta", rows: "3", placeholder: "For example: never raise a budget on a Friday", "aria-label": "The fact" });
        kind = h("select", { class: "field", "aria-label": "Kind" }, h("option", { value: "" }, "Let the agent decide"),
          Object.entries(KIND_TIP).map(([k]) => h("option", { value: k }, { preference: "Preference", constraint: "Rule", pattern: "Pattern", number: "Number" }[k])));
        subj = h("input", { class: "field", type: "text", placeholder: "account", "aria-label": "About", autocomplete: "off", spellcheck: "false" });
        el.append(h("label", { class: "mem-fl" }, h("span", null, "What should the agent know?"), ta),
          h("div", { class: "mem-two" },
            h("label", { class: "mem-fl" }, h("span", null, "Kind"), kind),
            h("label", { class: "mem-fl" }, h("span", null, "About", h("small", null, " a campaign or ad set id, or leave blank for the account")), subj)),
          h("p", { class: "muted mem-p" }, "It counts as something you said, so the agent uses it from its next run. If it replaces an older fact, the old one is kept in its history."));
      },
      actions: [{ label: "Cancel", kind: "text" }, { label: "Add", kind: "primary", onClick: async () => {
        const v = ta.value.trim();
        if (!v) { window.UI.toast("Write the fact first.", "warn"); return false; }
        const r = await post(ctx, "add", { statement: v, kind: kind.value, subject: subj.value.trim() });
        window.UI.toast(r.decision === "noop" ? "The agent already knew that." : r.decision === "supersede" ? "Added. It replaces an older fact, kept in its history." : r.decision === "retire" ? "Done. That fact is retired." : "Added.", "ok");
        reload();
      } }],
    });
  }

  /* ------------------------------------------------------------ history drawer */
  function historyDrawer(f, ctx) {
    window.UI.drawer({
      title: "History", sub: f.subject.label,
      tags: [{ label: f.kind_label, kind: "hold" }],
      body(b) {
        b.append(h("p", { class: "muted" }, "Loading…"));
        ctx.api(`/api/memory/fact/${f.id}/history`).then((r) => {
          const word = { active: "True now", candidate: "Waiting for you", superseded: "Replaced", retired: "Retired", rejected: "Rejected" };
          b.replaceChildren(h("p", { class: "mem-p muted" }, r.chain.length > 1 ? `${r.chain.length} versions, oldest first.` : "Only this version so far."),
            h("ol", { class: "mem-hist" }, r.chain.map((x) => h("li", { class: [x.id === r.current && "now"] },
              h("div", { class: "mem-hh" }, h("span", { class: ["pill", x.status === "active" ? "pos" : x.status === "candidate" ? "signal" : "hold"] }, word[x.status] || x.status),
                h("span", { class: "num muted" }, `${day(x.since)} – ${x.until ? day(x.until) : "now"}`), h("span", { class: "num muted" }, "F" + x.id)),
              h("p", { class: "mem-st" }, x.statement),
              h("p", { class: "mem-hs" }, x.source_label, x.source_by && x.source_by !== x.source ? ` (${x.source_by})` : "",
                x.changed_by ? ` · ${x.status} by ${x.changed_by}` : "", x.merged_into ? ` · merged into F${x.merged_into}` : ""),
              x.why ? h("p", { class: "mem-hs" }, "Why: ", x.why) : null))));
        }, (e) => b.replaceChildren(h("p", { class: "mem-msg bad" }, e.message)));
      },
    });
  }

  /* ------------------------------------------------------------ 3. facts */
  function factsCard(d, ctx, reload) {
    const box = h("section", { class: "card mem-facts", "aria-label": "Facts the agent knows" });
    const search = h("input", { class: "field", type: "search", placeholder: "Search facts and things that happened", "aria-label": "Search memory", value: state.q, autocomplete: "off" });
    const kindSel = h("select", { class: "field", "aria-label": "Kind" }, h("option", { value: "" }, "Every kind"),
      d.filters.kinds.map((k) => h("option", { value: k.id, selected: k.id === state.kind || null }, `${k.label} (${k.n})`)));
    const srcSel = h("select", { class: "field", "aria-label": "Source" }, h("option", { value: "" }, "Every source"),
      d.filters.sources.map((s) => h("option", { value: s.id, selected: s.id === state.source || null }, `${s.label} (${s.n})`)));
    const groupBox = h("span");
    const add = h("button", { type: "button", class: "btn line sm" }, "Add a fact");
    add.addEventListener("click", () => addModal(d, ctx, reload));
    const body = h("div", { class: "mem-fb" });
    window.UI.charts.segmented(groupBox, [{ value: "kind", label: "By kind" }, { value: "subject", label: "By what it is about" }], state.group,
      (v) => { state.group = v; paint(); }, { small: true, label: "Group facts" });
    let searchHits = null, qt = 0, token = 0;

    async function runSearch() {
      const my = ++token;
      state.q = search.value.trim();
      if (!state.q) { searchHits = null; paint(); epsPaint && epsPaint(null); return; }
      try {
        const r = await ctx.api("/api/memory/search?" + qs({ q: state.q, kind: state.kind, source: state.source }));
        if (my !== token) return;
        searchHits = r; paint(); epsPaint && epsPaint(r);
      } catch (e) { if (my === token) window.UI.toast(e.message, "err"); }
    }
    search.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(runSearch, 250); });
    kindSel.addEventListener("change", () => { state.kind = kindSel.value; state.factLimit = 100; state.q ? runSearch() : reload(); });
    srcSel.addEventListener("change", () => { state.source = srcSel.value; state.factLimit = 100; state.q ? runSearch() : reload(); });

    function row(f) {
      const live = f.status === "active";
      const btn = (label, fn, cls) => h("button", { type: "button", class: ["btn text sm", cls], onclick: (e) => { e.stopPropagation(); fn(); } }, label);
      return h("tr", null,
        h("td", { class: "mem-ft" }, h("span", null, f.statement),
          f.contradicted ? h("small", { class: "mem-bad" }, `The data disagrees: ${f.contradicted.metric} is ${f.contradicted.data} (checked ${day(f.contradicted.checked)})`) : null,
          live && f.replaced ? h("small", { class: "muted" }, "It replaced an older version. See History.") : null,
          !live ? h("small", { class: "muted" }, { superseded: "Replaced", retired: "Retired", rejected: "Rejected", candidate: "Waiting for you" }[f.status] || f.status, f.until ? ` ${day(f.until)}` : "") : null),
        h("td", { class: "mem-fa" }, f.subject.label),
        h("td", null, h("span", { class: "mem-k" }, f.kind_label, info(KIND_TIP[f.kind] || f.kind, { label: f.kind_label }))),
        h("td", { class: "mem-fs" }, f.source_label, f.source_by && f.source_by !== f.source ? h("small", null, f.source_by) : null),
        h("td", { class: "num" }, day(f.since)),
        h("td", { class: "n" }, String(f.use_count || 0)),
        h("td", { class: "mem-ra" },
          live ? btn("Edit", () => editModal(f, ctx, reload)) : null,
          live ? btn("Retire", () => whyModal({ title: "Retire this fact?", text: f.statement, label: "Retire", kind: "danger",
            hint: "It stops being true and nothing replaces it. The agent stops using it; the history keeps it. Optional: why.",
            go: async (why) => { await post(ctx, "retire", { id: f.id, why }); window.UI.toast("Retired. The agent stops using it.", "ok"); reload(); } })) : null,
          btn("History", () => historyDrawer(f, ctx))));
    }

    function paint() {
      const rows = searchHits ? searchHits.facts : d.facts.rows;
      const head = h("thead", null, h("tr", null, ["Fact", "About", "Kind", "Source", "Since", "Used", ""].map((c, i) => h("th", { scope: "col", class: i === 5 ? "n" : null }, c))));
      const groups = new Map();
      for (const f of rows) {
        const k = state.group === "kind" ? f.kind_label : f.subject.label;
        if (!groups.has(k)) groups.set(k, []);
        groups.get(k).push(f);
      }
      const keys = [...groups.keys()];
      if (state.group === "subject") keys.sort((a, b) => (groups.get(a)[0].subject.group === "account" ? -1 : 0) - (groups.get(b)[0].subject.group === "account" ? -1 : 0) || groups.get(b).length - groups.get(a).length);
      const tb = h("tbody", null, keys.map((k) => [h("tr", { class: "mem-g" }, h("th", { colspan: "7", scope: "rowgroup" }, k, h("span", { class: "num muted" }, String(groups.get(k).length)))), groups.get(k).map(row)]));
      const total = searchHits ? rows.length : d.facts.total;
      const more = !searchHits && d.facts.total > d.facts.rows.length
        ? h("button", { type: "button", class: "btn line sm", onclick: () => { state.factLimit += 100; reload(); } }, `Show more (${fmt.num(d.facts.total - d.facts.rows.length)} left)`) : null;
      body.replaceChildren(
        h("p", { class: "mem-say" }, searchHits ? `${fmt.num(total)} fact${total === 1 ? "" : "s"} match “${searchHits.q}”, old versions included.` : `${fmt.num(total)} fact${total === 1 ? "" : "s"} true today${state.kind || state.source ? " for these filters" : ""}.`),
        rows.length ? h("div", { class: "mem-tw" }, h("table", { class: "led mem-tbl" }, head, tb)) : h("p", { class: "mem-none" }, searchHits ? "No fact matches those words." : "No facts for these filters."),
        more ? h("div", { class: "mem-act" }, more) : "");
    }
    paint();
    box.append(
      h("div", { class: "card-h" }, h("h2", null, "Facts the agent knows", h("span", { class: "n num" }, fmt.num(d.counts.facts_active))),
        info("Each fact has a source (you, Meta's change log, the brand brain, the data) and the day it became true. When something changes, the new fact replaces the old one and the old one stays in its history. You can also edit memory/facts.md; your edits there win at the next nightly review."),
        h("span", { class: "grow" }), add),
      h("div", { class: "mem-bar" }, search, kindSel, srcSel, groupBox),
      body);
    let epsPaint = null;
    box.bindEpisodes = (fn) => { epsPaint = fn; if (state.q) runSearch(); };
    return box;
  }

  /* ------------------------------------------------------------ 4. things that happened */
  function episodesCard(d, ctx, reload) {
    const box = h("section", { class: "card mem-eps", "aria-label": "Things that happened" });
    const segBox = h("span");
    const kinds = d.episodes.kinds || [];
    window.UI.charts.segmented(segBox, [{ value: "", label: "All" }, ...kinds.map((k) => ({ value: k.id, label: k.label }))], state.epsKind,
      (v) => { state.epsKind = v; state.epsLimit = 30; reload(); }, { small: true, label: "Kind of event" });
    const list = h("div");
    function item(e) {
      return h("li", null,
        h("span", { class: "mem-ed num" }, day(e.date), e.at && e.at.length > 10 ? h("small", null, e.at.slice(11, 16)) : null),
        h("div", { class: "mem-ew" },
          h("p", null, h("span", { class: "pill line" }, e.kind_label), " ", e.what),
          e.why ? h("p", { class: "mem-why" }, "Why: ", e.why) : null),
        chips(e.outcome, e.action, e.what));
    }
    function paint(hits) {
      const rows = hits ? hits.episodes : d.episodes.rows;
      const more = !hits && d.episodes.total > d.episodes.rows.length
        ? h("button", { type: "button", class: "btn line sm", onclick: () => { state.epsLimit += 30; reload(); } }, `Show more (${fmt.num(d.episodes.total - d.episodes.rows.length)} left)`) : null;
      list.replaceChildren(
        h("p", { class: "mem-say" }, hits ? `${fmt.num(rows.length)} match “${hits.q}”.` : `${fmt.num(d.episodes.total)} in all, newest first.`),
        rows.length ? h("ul", { class: "mem-el" }, rows.map(item)) : h("p", { class: "mem-none" }, hits ? "Nothing that happened matches those words." : "Nothing recorded yet."),
        more ? h("div", { class: "mem-act" }, more) : "");
    }
    paint(null);
    box.append(
      h("div", { class: "card-h" }, h("h2", null, "Things that happened"),
        info("Changes in Meta, the agent's proposals and your decisions, with the date and who did it. The three numbers are the change in ROAS 1, 3 and 7 days later, against the same number of days before. Green means the change did its own job (a cut or pause kept ROAS and saved spend; a raise or launch brought more purchases without ROAS falling more than 10%), red means it did not, grey means no clear verdict. A dash is not due yet. Hover a number for spend and purchases."),
        h("span", { class: "grow" }), segBox),
      list);
    box.paint = paint;
    return box;
  }

  /* ------------------------------------------------------------ 5. what the agent will read */
  function previewCard(ctx) {
    const ent = h("input", { class: "field", type: "text", placeholder: "Campaign or ad set id (optional)", "aria-label": "Campaign or ad set id", autocomplete: "off", spellcheck: "false" });
    const sit = h("input", { class: "field", type: "text", placeholder: "The situation, for example: raise budget 25% before the sale", "aria-label": "The situation", autocomplete: "off" });
    const go = h("button", { type: "button", class: "btn primary sm" }, "Show");
    const out = h("div", { class: "mem-pv", "aria-live": "polite" }, h("p", { class: "muted mem-p" }, "Type a situation and press Show to see the exact text the agent gets."));
    async function run() {
      go.disabled = true;
      out.replaceChildren(h("p", { class: "muted mem-p" }, "Reading…"));
      try {
        const r = await ctx.api("/api/memory/preview?" + qs({ entity: ent.value.trim(), situation: sit.value.trim() }));
        out.replaceChildren(
          h("p", { class: "mem-say" }, `${fmt.num(r.chars)} of ${fmt.num(r.budget)} characters. `, r.sections.length ? `Parts: ${r.sections.join(", ")}.` : ""),
          h("pre", { class: "mem-pre" }, r.text || r.hint || "Nothing yet."));
      } catch (e) { out.replaceChildren(h("p", { class: "mem-msg bad" }, e.message)); }
      finally { go.disabled = false; }
    }
    go.addEventListener("click", run);
    for (const i of [ent, sit]) i.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
    return h("section", { class: "card mem-prev", "aria-label": "What the agent will read" },
      h("div", { class: "card-h" }, h("h2", null, "What the agent will read"),
        info("Before each decision the agent gets one block of memory: your standing instructions, the facts true today about the campaigns in the decision and the account, the most similar things that happened before with what came next, and the playbook cards for the situation. This shows that block word for word. Looking does not count as the agent using a fact.")),
      h("div", { class: "mem-bar" }, ent, sit, go),
      out);
  }

  function draw(el, d, ctx) {
    const reload = () => load(ctx).then((n) => draw(el, n, ctx), (e) => window.UI.toast(e.message, "err"));
    if (!d.exists) {
      el.replaceChildren(counts(d));
      const box = h("div");
      window.UI.empty(box, { title: "No memory yet", hint: d.hint });
      el.append(box);
      return;
    }
    const facts = factsCard(d, ctx, reload);
    const eps = episodesCard(d, ctx, reload);
    const c = d.counts, wait = c.candidates || 0;
    const take = h("p", { class: "mem-take" }, wait
      ? `${fmt.num(wait)} thing${wait === 1 ? "" : "s"} the agent thinks it learned ${wait === 1 ? "waits" : "wait"} for your yes. It works from ${fmt.num(c.facts_active)} facts, listed below.`
      : `Nothing waits for you. The agent works from ${fmt.num(c.facts_active)} facts, listed below.`);
    el.replaceChildren(take, counts(d), waiting(d, ctx, reload), facts, eps, previewCard(ctx));
    facts.bindEpisodes(eps.paint);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "memory", label: "Memory", icon: ICON, render, keywords: "facts remembers history",
    badge: async (ctx) => { const d = await ctx.api("/api/memory?counts=1"); return (d.counts || {}).candidates || 0; },
  });
})();
