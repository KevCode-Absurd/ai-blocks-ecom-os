/* AEO / GEO: are you named, recommended and cited when shoppers ask AI? (#seo-geo)
   Scoreboard, Collect by hand (paste answers from the AI apps), Fix list, Wrong facts, Outreach, Questions.
   Scoring method adapted from openaeo (MIT, openaeo contributors): see core/engine/aeo_score.py.
   Styles: screens/seo_geo.css (prefix sg-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M3.8 12h16.4M12 3.5c2.6 2.5 4 5.4 4 8.5s-1.4 6-4 8.5c-2.6-2.5-4-5.4-4-8.5s1.4-6 4-8.5z"/></svg>';
  const ABOUT = {
    title: "AEO / GEO",
    body: "Ask AI what shoppers ask before they know you. See who gets named, recommended and cited, and what to fix first.",
  };

  const TYPE_SHORT = {
    best: "Best", persona: "Who it's for", alternatives: "Alternatives", vs: "Rival vs rival",
    price: "Price", howto: "How-to", branded: "Names you",
  };
  const LOST_KIND = { wrong_facts: "bad", open_ground: "good", cited_not_picked: "attention", named_not_picked: "attention", not_in_running: "neutral" };

  const S = {
    data: null,
    token: 0,
    tab: "scoreboard",
    runId: "",
    engines: { openai: true, gemini: true, claude: true },
    maxCalls: 30,
    budgetUsd: 2.0,
    typeFilter: "all",
    wfFilter: "open",
    outKindFilter: "all",
    outStatusFilter: "all",
    outAbsentOnly: false,
    fixFilter: "open",
    shipUrl: {},
    pasteEngine: "chatgpt",
    pasteSample: 1,
    pasteText: {},
    newPromptType: "best",
    newPromptWords: "category",
    newPromptText: "",
    editPromptId: "",
    editPromptType: "best",
    editPromptWords: "category",
    editPromptText: "",
    planCount: 24,
    ncwText: null,
    telPeriod: new Date().toISOString().slice(0, 7),
    telCsv: "",
    tel: { chatgpt: 0, perplexity: 0, gemini: 0, claude: 0, copilot: 0 },
    telGscClicks: 0,
    telGscImpr: 0,
    busy: "",
  };
  let ROOT = null, CTX = null;

  const noEmDash = (s) => String(s || "").replace(/—/g, " - ");
  const pct = (v) => (v == null ? "-" : `${v}%`);
  const engineLabel = (d, e) => ((d.engine_labels || {})[e] || e);
  // PRD 26: downloads live in menus, so a menu item clicks a throwaway link
  const download = (href, name) => { const a = h("a", { href, download: name, hidden: true }); document.body.append(a); a.click(); a.remove(); };
  // a small range with its value shown, for counts with sensible bounds
  const knob = (label, { min, max, step = 1, value, fmt: f = String, onChange }) => {
    const out = h("b", { class: "num" }, f(value));
    const inp = h("input", { type: "range", min, max, step, value, "aria-label": label,
      oninput: () => { out.textContent = f(+inp.value); onChange(+inp.value); } });
    return h("label", { class: "sg-fl sg-knob" }, h("span", null, label), h("span", { class: "sg-knob-row" }, inp, out));
  };
  const onOff = (on, label, onChange) => {
    const box = h("span", { class: "sg-sw" });
    const t = UI.charts.toggle(box, { on, onChange });
    t.input.setAttribute("aria-label", label);
    box.title = label;
    return box;
  };

  async function copyText(text, label = "Text") {
    const val = noEmDash(text);
    try {
      await navigator.clipboard.writeText(val);
      K.toast(`${label} copied.`, "ok");
    } catch (e) {
      const ta = h("textarea", { style: { position: "fixed", opacity: "0" } });
      ta.value = val;
      document.body.append(ta);
      ta.select();
      try { document.execCommand("copy"); K.toast(`${label} copied.`, "ok"); }
      catch (err) { K.toast("Copy failed; select the text by hand.", "warn"); }
      ta.remove();
    }
  }

  async function reloadState() {
    S.data = await CTX.api("/api/desk/seo/geo/state", { fresh: true });
    if (S.runId && !(S.data.runs || []).some((r) => r.id === S.runId)) S.runId = "";
  }

  async function post(path, body, okMsg) {
    try {
      const res = await CTX.api(path, { method: "POST", body });
      await reloadState();
      if (okMsg) K.toast(typeof okMsg === "function" ? okMsg(res) : okMsg, "ok");
      draw();
      return res;
    } catch (e) {
      K.toast(e.message || "That did not work", "err");
      return null;
    }
  }

  function currentRun(d) {
    const runs = d.runs || [];
    return (S.runId && runs.find((r) => r.id === S.runId)) || runs[0] || null;
  }

  async function runPlanQueries() {
    S.busy = "plan";
    draw();
    await post("/api/desk/seo/geo/plan_queries", { count: Number(S.planCount || 24) },
      (res) => `Wrote ${(res.neutral_count || 0) + (res.branded_count || 0)} questions.`);
    S.busy = "";
    draw();
  }

  async function runVisibilityScan() {
    const picked = Object.keys(S.engines).filter((k) => S.engines[k]);
    if (!picked.length) { K.toast("Pick at least one engine.", "warn"); return; }
    S.busy = "run";
    draw();
    try {
      const res = await CTX.api("/api/desk/seo/geo/run", {
        method: "POST",
        body: { engines: picked, max_calls: Number(S.maxCalls || 30), budget_usd: Number(S.budgetUsd || 2.0) },
      });
      S.runId = "";
      await reloadState();
      const r = res.run || {};
      K.toast(r.neutral_measured
        ? `Done: named in ${r.mentioned_count}/${r.neutral_measured} answers (${r.mention_rate}%).`
        : "Done, but nothing was measured. Check set-up or paste answers.",
      r.neutral_measured ? "ok" : "warn");
    } catch (e) {
      K.toast(e.message || "The run failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function inspectUrl(url) {
    S.busy = `insp_${url}`;
    draw();
    try {
      const res = await CTX.api("/api/desk/seo/geo/inspect", { method: "POST", body: { url } });
      await reloadState();
      if (res.ok) K.toast("Read the page's headings and contact details.", "ok");
      else K.toast(res.error || "Could not read that page", "warn");
      return res;
    } catch (e) {
      K.toast(e.message || "Could not read that page", "err");
      return null;
    } finally {
      S.busy = "";
      draw();
    }
  }

  function resultLabel(d, r) {
    if (!r) return null;
    if (r.status !== "measured") return { text: r.status === "error" ? "Error" : "Not measured", cls: "unm" };
    const recs = r.recommended_confirmed && Array.isArray(r.recommended) ? r.recommended : (r.recommended_guess || []);
    const i = recs.indexOf(d.brand_name);
    if (i >= 0) return { text: `Picked ${i + 1} of ${recs.length}`, cls: "hit" };
    if (r.brand_mentioned) return { text: "Named, not picked", cls: "abs" };
    return { text: recs.length ? "Not named" : "Nobody picked", cls: "abs" };
  }

  function openAnswerDrawer(d, run, row) {
    const lab = resultLabel(d, row) || { text: "-" };
    const recs = row.recommended_confirmed && Array.isArray(row.recommended) ? row.recommended : (row.recommended_guess || []);
    const lost = (d.lost_reasons || []).find((x) => x.id === row.lost_reason);
    let closeDrawer = null;
    closeDrawer = UI.drawer({
      title: `${row.engine_label || engineLabel(d, row.engine)}${row.sample > 1 ? ` (sample ${row.sample})` : ""}`,
      sub: `${TYPE_SHORT[row.type] || row.type} · ${row.query}`,
      tags: [
        { label: lab.text, kind: lab.cls === "hit" ? "pos" : "hold" },
        row.own_site_cited ? { label: "Your site cited", kind: "pos" } : null,
        row.source === "pasted" ? { label: "Pasted by hand", kind: "hold" } : null,
      ].filter(Boolean),
      width: 580,
      body(el) {
        if (row.error) {
          el.append(h("div", { class: "sg-drawer-sec" }, h("strong", null, "Not measured", K.help(noEmDash(row.error)))));
        }
        if (row.status === "measured" && row.kind !== "branded") {
          const recIn = h("input", { class: "field sm", type: "text", value: recs.join(", "), placeholder: "Brands it recommends, in order (empty if none)" });
          el.append(h("div", { class: "sg-drawer-sec" },
            h("strong", null, "Who this answer recommends",
              K.help(row.recommended_confirmed ? "You confirmed this list." : "Our guess from the answer. Fix it if wrong; your list wins.")),
            recIn,
            h("div", { style: { display: "flex", gap: "8px" } },
              h("button", {
                type: "button", class: "btn primary sm",
                onclick: async () => {
                  const list = recIn.value.split(",").map((s) => s.trim()).filter(Boolean);
                  const res = await post("/api/desk/seo/geo/score",
                    { run_id: run.id, query_id: row.query_id, engine: row.engine, sample: row.sample || 1, recommended: list },
                    "Saved. Numbers updated.");
                  if (res && typeof closeDrawer === "function") closeDrawer();
                },
              }, "Save list"),
              row.recommended_confirmed ? h("button", {
                type: "button", class: "btn text sm",
                onclick: () => post("/api/desk/seo/geo/score",
                  { run_id: run.id, query_id: row.query_id, engine: row.engine, sample: row.sample || 1, reset: true }, "Back to our guess."),
              }, "Use our guess") : null),
            lost ? h("div", { class: "sg-wf-box" }, h("small", null, "Why you lost it"), h("span", null, lost.label, lost.fix ? K.help(lost.fix) : null)) : null,
            (row.skipped_other_company || []).length
              ? h("div", { class: "sg-wf-box" }, h("small", null, "Skipped: another company with your name"),
                ...(row.skipped_other_company || []).map((s) => h("span", null, noEmDash(s))))
              : null));
        }
        el.append(h("div", { class: "sg-drawer-sec" },
          h("strong", null, "The full answer"),
          h("pre", { class: "sg-pre" }, noEmDash(row.answer || "No answer recorded."))));
        const cits = row.citations || [];
        el.append(h("div", { class: "sg-drawer-sec", style: { borderBottom: "0" } },
          h("strong", null, `Links in the answer (${cits.length})`),
          cits.length
            ? h("ul", { class: "sg-notes" }, cits.map((c) => h("li", null,
              h("a", { href: c.canonical_url, target: "_blank", rel: "noopener" }, c.title || c.canonical_url),
              c.is_owned ? " (your site)" : "")))
            : h("p", { class: "muted" }, "No links.", K.help("Answers with no links often come from the model's memory, not a search."))));
      },
    });
  }

  function openOutreachDrawer(rec) {
    let cur = { ...rec };
    const closeDrawer = UI.drawer({
      title: cur.title || cur.domain || "Outreach",
      sub: cur.canonical_url,
      tags: [
        { label: cur.kind || "article", kind: "hold" },
        { label: cur.status || "new", kind: cur.status === "featured" ? "pos" : "hold" },
      ],
      width: 580,
      body(el) {
        const renderDrawerBody = () => {
          const insp = cur.inspection || null;
          const kindSel = h("select", { class: "field sm" },
            ["article", "directory"].map((k) => h("option", { value: k, selected: (cur.kind || "article") === k || null }, k)));
          kindSel.addEventListener("change", () => { cur.kind = kindSel.value; });
          const statusSel = h("select", { class: "field sm" },
            ["new", "reviewed", "contacted", "featured", "dismissed"].map((st) => h("option", { value: st, selected: (cur.status || "new") === st || null }, st)));
          statusSel.addEventListener("change", () => { cur.status = statusSel.value; });
          const cnameIn = h("input", { class: "field sm", type: "text", value: cur.contact_name || "", placeholder: "Author or editor name" });
          cnameIn.addEventListener("input", () => { cur.contact_name = cnameIn.value; });
          const cemailIn = h("input", { class: "field sm", type: "email", value: cur.contact_email || "", placeholder: "editor@publication.com" });
          cemailIn.addEventListener("input", () => { cur.contact_email = cemailIn.value; });
          const subjIn = h("input", { class: "field sm", type: "text", value: cur.subject || "", placeholder: "Pitch subject" });
          subjIn.addEventListener("input", () => { cur.subject = subjIn.value; });
          const bodyTa = h("textarea", { class: "sg-ta", placeholder: "Click 'Draft pitch' or write your own..." });
          bodyTa.value = cur.body || "";
          bodyTa.addEventListener("input", () => { cur.body = bodyTa.value; });
          const notesTa = h("textarea", { class: "sg-ta", style: { minHeight: "64px" }, placeholder: "Notes..." });
          notesTa.value = cur.notes || "";
          notesTa.addEventListener("input", () => { cur.notes = notesTa.value; });

          const inspBox = insp ? h("div", { class: "sg-wf-box" },
            h("small", null, "What the page says about itself"),
            h("div", null, h("b", null, "Title: "), noEmDash(insp.title || "-")),
            insp.author ? h("div", null, h("b", null, "Author: "), noEmDash(insp.author)) : null,
            (insp.h2 && insp.h2.length) ? h("div", null, h("b", null, "Headings: "), noEmDash(insp.h2.slice(0, 4).join(" | "))) : null,
            (insp.contact_cues && (insp.contact_cues.emails?.length || insp.contact_cues.social?.length))
              ? h("div", null, h("b", null, "Contacts: "), [...(insp.contact_cues.emails || []), ...(insp.contact_cues.social || [])].join(", "))
              : null) : h("p", { class: "muted", style: { fontSize: "12px" } }, "Not read yet.", K.help("Read page pulls its headings and contact details."));

          el.replaceChildren(
            h("div", { class: "sg-drawer-sec" },
              h("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" } },
                h("button", {
                  type: "button", class: "btn line sm",
                  onclick: async () => {
                    const r = await inspectUrl(cur.canonical_url);
                    if (r && r.inspection) {
                      cur.inspection = r.inspection;
                      if (!cur.contact_name && r.inspection.author) cur.contact_name = r.inspection.author;
                      if (!cur.contact_email && r.inspection.contact_cues?.emails?.[0]) cur.contact_email = r.inspection.contact_cues.emails[0];
                      renderDrawerBody();
                    }
                  },
                }, "Read page"),
                h("button", {
                  type: "button", class: "btn line sm",
                  onclick: async () => {
                    const r = await CTX.api("/api/desk/seo/geo/outreach", {
                      method: "POST",
                      body: { url: cur.canonical_url, prepare_pitch: true, force_regenerate: true, kind: cur.kind },
                    });
                    cur = r.outreach || cur;
                    await reloadState();
                    draw();
                    renderDrawerBody();
                    K.toast("Drafted a pitch from your brand facts.", "ok");
                  },
                }, "Draft pitch"),
                h("button", { type: "button", class: "btn line sm", onclick: () => copyText(`Subject: ${cur.subject || ""}\n\n${cur.body || ""}`, "Pitch") }, "Copy pitch")),
              inspBox,
              h("div", { style: { fontSize: "11px", color: "var(--faint)" } }, `Seen in ${(cur.evidence_urls || [cur.canonical_url]).length} answer link(s)`,
                K.help(`Brand files ${String(cur.brain_hash || "").slice(0, 10)}. Seen in: ${(cur.evidence_urls || [cur.canonical_url]).join(", ")}`))),
            h("div", { class: "sg-drawer-sec", style: { borderBottom: "0" } },
              h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px" } },
                h("label", { class: "sg-fl" }, h("span", null, "Kind"), kindSel),
                h("label", { class: "sg-fl" }, h("span", null, "Status"), statusSel),
                h("label", { class: "sg-fl" }, h("span", null, "Contact name"), cnameIn),
                h("label", { class: "sg-fl" }, h("span", null, "Contact email"), cemailIn)),
              h("label", { class: "sg-fl" }, h("span", null, "Subject"), subjIn),
              h("label", { class: "sg-fl" }, h("span", null, "Pitch", K.help("You send it. Nothing is sent from here.")), bodyTa),
              h("label", { class: "sg-fl" }, h("span", null, "Notes"), notesTa),
              h("div", { style: { display: "flex", gap: "8px", justifyContent: "flex-end" } },
                h("button", {
                  type: "button", class: "btn primary sm",
                  onclick: async () => {
                    try {
                      await CTX.api("/api/desk/seo/geo/outreach", {
                        method: "POST",
                        body: {
                          url: cur.canonical_url,
                          prepare_pitch: false,
                          patch: {
                            kind: cur.kind, status: cur.status,
                            contact_name: noEmDash(cur.contact_name), contact_email: noEmDash(cur.contact_email),
                            subject: noEmDash(cur.subject), body: noEmDash(cur.body), notes: noEmDash(cur.notes),
                          },
                        },
                      });
                      await reloadState();
                      K.toast("Saved. Your edits stay when you rerun.", "ok");
                      closeDrawer();
                      draw();
                    } catch (e) {
                      K.toast(e.message || "Could not save", "err");
                    }
                  },
                }, "Save"))));
        };
        renderDrawerBody();
      },
    });
  }

  function headerTakeaway(d) {
    const base = d.summary || {};
    // A run picked on the Scoreboard drives the numbers here too, so the two never disagree.
    const picked = S.runId ? (d.runs || []).find((r) => r.id === S.runId) : null;
    const ps = (picked && picked.score) || null;
    const sum = ps ? {
      ...base,
      neutral_measured: ps.answers, mentioned_count: ps.named, mention_rate: ps.named_rate,
      recommended_count: ps.recommended, recommended_rate: ps.recommended_rate,
      cited_count: ps.cited, cited_rate: ps.cited_rate, first_place: ps.first_place,
      up_for_grabs: (ps.up_for_grabs || []).length,
      run_delta_pts: (picked.run_delta || {}).mention_rate_delta_pts, run_delta_within_noise: (picked.run_delta || {}).within_noise,
    } : base;
    const prov = d.providers || {};
    const live = ["openai", "gemini", "claude"].filter((k) => prov[k]).length;
    const n = sum.neutral_measured || 0;
    const delta = sum.run_delta_pts;
    return K.takeaway({
      verdict: sum.recommended_rate != null && sum.recommended_rate >= 30 ? "good" : (sum.wrong_facts_open > 0 ? "attention" : "neutral"),
      status: `${live}/3 engines ready · ${sum.neutral_prompt_count || 0} questions`,
      say: n
        ? `Out of ${n} answers to questions that don't name ${d.brand_name || "you"}: named in ${sum.mentioned_count || 0}, recommended in ${sum.recommended_count || 0}, your site cited in ${sum.cited_count || 0}.${delta != null ? ` Change since the last comparable run: ${delta > 0 ? "+" : ""}${delta} pts${sum.run_delta_within_noise ? " (within normal noise)" : ""}.` : ""}`
        : "No answers yet. Run the questions or paste answers.",
      numbers: [
        { id: "sg-named", label: "Named", value: pct(sum.mention_rate), sub: n ? `${sum.mentioned_count || 0}/${n} answers` : "Not measured yet", help: "Answers to questions that don't name you." },
        { id: "sg-rec", label: "Recommended", value: pct(sum.recommended_rate), sub: n ? `${sum.first_place || 0} in first place` : "Not measured yet" },
        { id: "sg-cited", label: "Your site cited", value: pct(sum.cited_rate), sub: n ? `${sum.cited_count || 0}/${n} answers` : "Not measured yet" },
        { id: "sg-open", label: "Up for grabs", num: Number(sum.up_for_grabs || 0), fmt: fmt.num, sub: "recommend nobody" },
        { id: "sg-fix", label: "Fixes to do", num: Number(sum.actions_open || 0), fmt: fmt.num, sub: `${sum.actions_shipped || 0} shipped · ${sum.wrong_facts_open || 0} wrong facts` },
      ],
    });
  }

  // ------------------------------------------------------------------ Scoreboard

  function controlsCard(d) {
    const redraw = async () => { try { await reloadState(); } catch (e) { /* keep the last state */ } draw(); };
    const chk = (eng, label) => {
      const cb = h("input", { type: "checkbox", checked: !!S.engines[eng] });
      cb.addEventListener("change", () => { S.engines[eng] = !!cb.checked; });
      const ready = !!(d.providers || {})[eng];
      if (!ready && eng !== "claude") return h("span", { class: "sg-chk" }, h("span", null, label), K.setup.button(eng, { onDone: redraw }));
      return h("label", { class: "sg-chk" }, cb, h("span", null, `${label}${ready ? "" : " (not found)"}`),
        ready ? null : K.help("Claude runs on your plan. Open the Claude app on this computer."));
    };
    const callsIn = knob("Max calls", { min: 1, max: 100, value: S.maxCalls, onChange: (v) => { S.maxCalls = v || 30; } });
    const budIn = h("input", { class: "field sm num", type: "number", min: "0", step: "0.5", value: String(S.budgetUsd) });
    budIn.addEventListener("input", () => { S.budgetUsd = Number(budIn.value) || 2.0; });
    return K.card({
      id: "sg-controls",
      title: "Ask the questions",
      span: 12,
      help: "Engines not set up stay 'not measured'. Nothing is made up. API answers can differ from the apps, so paste a few by hand too.",
      tools: [
        K.rowMenu([
          { label: S.busy === "plan" ? "Writing questions..." : "Write questions", hint: "From your brand files", disabled: !!S.busy, onClick: runPlanQueries },
          { label: "Export CSV", onClick: () => download("/api/desk/seo/geo/export?format=csv", "aeo-geo-pack.csv") },
          { label: "Export report", onClick: () => download("/api/desk/seo/geo/export?format=md", "aeo-geo-pack.md") },
        ], "More actions"),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runVisibilityScan }, S.busy === "run" ? "Asking..." : "Run now"),
      ],
      body: h("div", { class: "sg-run-row" },
        h("div", { class: "sg-checks" }, chk("claude", "Claude (your plan)"), chk("openai", "OpenAI (API)"), chk("gemini", "Gemini (API)")),
        callsIn,
        h("label", { class: "sg-fl", style: { width: "110px" } }, h("span", null, "Budget ($)"), budIn)),
    });
  }

  function runPicker(d) {
    const runs = d.run_index || [];
    if (runs.length < 2) return null;
    const sel = h("select", { class: "field sm" }, runs.map((r, i) => h("option", { value: r.id, selected: (S.runId || runs[0].id) === r.id || null },
      `${String(r.created_at || "").slice(0, 10)} · ${r.source === "pasted" ? "pasted by hand" : "auto"} · ${r.neutral_measured || 0} answers${i === 0 ? " (latest)" : ""}`)));
    sel.addEventListener("change", () => { S.runId = sel.value; draw(); });
    return sel;
  }

  function scoreboardTab(d) {
    const run = currentRun(d);
    const ctrl = controlsCard(d);
    if (!run || !(run.results || []).length) {
      return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, ctrl,
        K.emptyState(null, {
          art: "search",
          title: "No answers yet",
          hint: "Write questions, then run them or paste answers.",
          action: { label: "Write questions", onClick: runPlanQueries },
        }));
    }
    const sc = run.score || {};
    const engines = run.engines || [];
    const typeSel = h("select", { class: "field sm" },
      h("option", { value: "all" }, "All question types"),
      ...(d.question_types || []).map((t) => h("option", { value: t.id, selected: S.typeFilter === t.id || null }, t.label)));
    typeSel.addEventListener("change", () => { S.typeFilter = typeSel.value; draw(); });

    const byQuery = new Map();
    for (const r of run.results || []) {
      if ((r.sample || 1) !== 1) continue;
      if (S.typeFilter !== "all" && r.type !== S.typeFilter) continue;
      if (!byQuery.has(r.query_id)) byQuery.set(r.query_id, { query: r.query, type: r.type, words: r.words, kind: r.kind, engines: {} });
      byQuery.get(r.query_id).engines[r.engine] = r;
    }
    const cell = (r) => {
      const lab = resultLabel(d, r);
      if (!lab) return h("span", { class: "muted" }, "-");
      return h("button", { type: "button", class: `sg-cell-btn ${lab.cls}`, title: r.error || "", onclick: () => openAnswerDrawer(d, run, r) },
        lab.text, r.own_site_cited ? h("span", { class: "sg-dot", title: "Your site cited" }) : null);
    };
    const rowsFor = (kind) => [...byQuery.values()].filter((q) => (kind === "branded") === (q.kind === "branded"));
    const table = (rows) => h("div", { class: "sg-tw" },
      h("table", { class: "t wide" },
        h("thead", null, h("tr", null, h("th", null, "Type"), h("th", null, "Question"), ...engines.map((e) => h("th", null, engineLabel(d, e))))),
        h("tbody", null, rows.map((q) => h("tr", null,
          h("td", null, h("span", { class: "sg-stage-badge" }, TYPE_SHORT[q.type] || q.type), q.words ? h("div", { class: "sg-sub" }, `${q.words} words`) : null),
          h("td", null, noEmDash(q.query)),
          ...engines.map((e) => h("td", null, cell(q.engines[e]))))))));

    const neutralRows = rowsFor("neutral");
    const brandedRows = rowsFor("branded");
    const matrixCard = K.card({
      id: "sg-matrix",
      title: "Questions that don't name you",
      span: 12,
      sub: `${sc.answers || 0} answers`,
      help: "These make the score, first sample only. A green dot means your site was cited. Click a cell to read the answer.",
      tools: [runPicker(d), typeSel].filter(Boolean),
      body: neutralRows.length ? table(neutralRows) : h("p", { class: "muted" }, "No answers of this type in this run."),
    });
    const brandedCard = brandedRows.length ? K.card({
      id: "sg-branded",
      title: "Questions that name you",
      span: 12,
      help: "Not counted in the score. Used to catch wrong prices, policies and products.",
      body: table(brandedRows),
    }) : null;

    // Why you lost
    const lostRows = (d.lost_reasons || []).map((lr) => ({ ...lr, count: (sc.lost_reasons || {})[lr.id] || 0, ex: (sc.lost_examples || {})[lr.id] }));
    const lostCard = K.card({
      id: "sg-lost",
      title: "Why you lost answers",
      span: 6,
      help: "One suggested reason per lost answer. Each reason has its own fix.",
      tools: [h("button", { type: "button", class: "btn line sm", onclick: () => { S.tab = "fixes"; draw(); } }, "Open fix list")],
      body: h("div", { class: "sg-lost" }, lostRows.map((lr) => h("div", { class: "sg-lost-row" },
        h("div", null, K.chip(`${lr.label} · ${lr.count}`, lr.count ? (LOST_KIND[lr.id] || "neutral") : "neutral"),
          lr.ex ? K.help(`e.g. ${noEmDash(lr.ex)}`) : null),
        lr.fix ? h("div", { class: "sg-sub" }, "Fix", K.help(lr.fix)) : null))),
    });

    // Share of voice
    const sov = sc.share_of_voice || [];
    const sovEl = h("div");
    if (sov.length) {
      UI.charts.bars(sovEl, sov.slice(0, 8).map((s) => ({ label: s.name, value: s.count, title: `${s.pct}% of all recommendations` })),
        { label: "Recommendations", labelCol: "Brand", valueCol: "Recommended", sort: true });
    } else {
      sovEl.append(h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No brand was recommended in these answers yet."));
    }
    const comps = run.competitor_map || [];
    const sovCard = K.card({
      id: "sg-sov",
      title: "Share of voice",
      span: 6,
      sub: sc.brand_share_pct != null ? `You: ${sc.brand_share_pct}% of recommendations` : "Who the answers recommend",
      help: (sc.positions || []).length ? `Your places: ${sc.positions.slice(0, 6).join(", ")}` : "Who the answers recommend.",
      tools: [comps[0] ? h("button", {
        type: "button", class: "btn line sm",
        onclick: () => {
          try { sessionStorage.setItem("aib-seo-content-prefill", JSON.stringify({ content_type: "comparison", competitor: comps[0].name })); } catch (e) { /* noop */ }
          CTX.go("#seo-content");
        },
      }, `Compare with ${comps[0].name}`) : null].filter(Boolean),
      body: h("div", { style: { display: "grid", gap: "10px" } },
        sovEl,
        (sc.untracked || []).length ? h("p", { class: "sg-sub" }, `${sc.untracked.length} rival(s) you don't track`,
          K.help(`Recommended twice or more: ${(sc.untracked || []).map((u) => `${u.name} (${u.count})`).join(", ")}. Add them to your competitors file.`)) : null),
    });

    // Up for grabs + compare with last run
    const grabs = sc.up_for_grabs || [];
    const grabCard = K.card({
      id: "sg-grabs",
      title: `Up for grabs (${grabs.length})`,
      span: 6,
      help: "Answers that recommend no brand. A clear page can win them.",
      body: grabs.length
        ? h("ul", { class: "sg-notes" }, grabs.slice(0, 12).map((g) => h("li", null, `${noEmDash(g.query)} (${engineLabel(d, g.engine)})`)))
        : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "Every answer recommended someone."),
    });
    const delta = run.run_delta || {};
    const notes = run.rival_notes || [];
    const lv = delta.levels || {};
    const deltaCard = K.card({
      id: "sg-delta",
      title: "Since the last comparable run",
      span: 6,
      sub: delta.comparable ? `vs run ${String(delta.prev_run_id || "").slice(-6)}${delta.within_noise ? " · normal noise" : ""}` : "No comparable run yet",
      help: "Runs compare only when they asked the same questions on the same engines, the same way.",
      body: h("div", { style: { display: "grid", gap: "8px" } },
        delta.comparable ? h("div", { class: "sg-levels" },
          [["Site read", lv.read_your_site], ["Named", lv.named], ["Recommended", lv.recommended], ["First place", lv.first_place]].map(([l, v]) =>
            h("div", { class: "sg-level" }, h("small", null, l), h("b", null, v == null ? "-" : `${v > 0 ? "+" : ""}${v}`)))) : null,
        notes.length ? h("ul", { class: "sg-notes" }, notes.map((n) => h("li", null, noEmDash(n)))) : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "Run again after you ship fixes to see what moved.")),
    });

    // Rerun log
    const log = d.rerun_log || [];
    const logCard = log.length ? K.card({
      id: "sg-log",
      title: "Rerun log",
      span: 12,
      help: "One row per run. Compare a row only with the run it names.",
      body: h("div", { class: "sg-tw" }, h("table", { class: "t wide" },
        h("thead", null, h("tr", null, ["Date", "How", "Answers", "Named", "Recommended", "Cited", "First", "Nobody picked", "Top rival", "Compared with", "Change", "Shipped since"].map((c) => h("th", null, c)))),
        h("tbody", null, log.slice(0, 15).map((r) => h("tr", null,
          h("td", null, r.date), h("td", null, r.source === "pasted" ? "by hand" : (r.engines || []).map((e) => engineLabel(d, e)).join(", ")),
          h("td", { class: "n num" }, String(r.answers)), h("td", { class: "n num" }, String(r.named)),
          h("td", { class: "n num" }, String(r.recommended)), h("td", { class: "n num" }, String(r.cited)),
          h("td", { class: "n num" }, String(r.first_place)), h("td", { class: "n num" }, String(r.up_for_grabs)),
          h("td", null, r.top_rival ? `${r.top_rival} (${r.top_rival_recommended})` : "-"),
          h("td", null, r.compared_with ? String(r.compared_with).slice(-6) : "-"),
          h("td", null, r.named_delta_pts == null ? "-" : `${r.named_delta_pts > 0 ? "+" : ""}${r.named_delta_pts} pts${r.within_noise ? " (noise)" : ""}`),
          h("td", { class: "n num" }, String(r.shipped_since))))))),
    }) : null;

    const more = [brandedCard && K.details({ title: "Questions that name you", body: (el) => el.append(brandedCard) }, "Questions that name you"),
      logCard && K.details({ title: "Rerun log", body: (el) => el.append(logCard) }, "Rerun log")].filter(Boolean);
    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } },
      ctrl, matrixCard,
      h("div", { class: "sg-grid-2" }, lostCard, sovCard),
      h("div", { class: "sg-grid-2" }, grabCard, deltaCard),
      more.length ? h("div", { style: { display: "flex", gap: "12px", flexWrap: "wrap" } }, more) : null);
  }

  // ------------------------------------------------------------------ Collect by hand

  function collectTab(d) {
    const prompts = (d.prompts || []).filter((p) => p.enabled !== false);
    const today = new Date().toISOString().slice(0, 10);
    const pastedRun = (d.runs || []).find((r) => r.source === "pasted" && r.round_date === today) || null;
    const have = new Map();
    for (const r of (pastedRun && pastedRun.results) || []) have.set(`${r.query_id}|${r.engine}|${r.sample || 1}`, r);

    const engSel = h("select", { class: "field sm" }, (d.paste_engines || []).map((e) => h("option", { value: e.id, selected: S.pasteEngine === e.id || null }, e.label)));
    engSel.addEventListener("change", () => { S.pasteEngine = engSel.value; draw(); });
    const sampSel = h("select", { class: "field sm" }, [1, 2, 3].map((n) => h("option", { value: String(n), selected: S.pasteSample === n || null }, `Sample ${n}`)));
    sampSel.addEventListener("change", () => { S.pasteSample = Number(sampSel.value) || 1; draw(); });

    const copyPack = async () => {
      try {
        const pack = await CTX.api("/api/desk/seo/geo/paste_pack", { fresh: true });
        copyText(pack.markdown || "", "Paste pack");
      } catch (e) { K.toast(e.message || "Could not build the paste pack", "err"); }
    };

    const howCard = K.card({
      id: "sg-paste-how",
      title: "Collect answers by hand",
      span: 12,
      help: "The apps shoppers use answer differently from the APIs. Pasting answers shows the real picture, at no cost.",
      tools: [
        K.menuBtn({ label: "Paste pack", items: [
          { label: "Copy paste pack", hint: "Every question, ready to paste", onClick: copyPack },
          { label: "Download paste pack", onClick: () => download("/api/desk/seo/geo/paste_pack?download=1", "aeo-paste-pack.md") },
        ] }),
      ],
      body: h("div", { style: { display: "grid", gap: "10px" } },
        K.details({ title: "Collect answers by hand", body: (el) => el.append(h("ol", { class: "sg-notes" },
          h("li", null, "Open a temporary or private chat in the app (ChatGPT: Temporary Chat; Google: the AI Mode tab)."),
          h("li", null, "Paste one question per chat. Copy the full answer with the app's copy button so the links come too."),
          h("li", null, "Paste it below under the same question, pick the app, and save. It is scored the same way as every other answer."),
          h("li", null, "Questions marked 'ask 3 times' are close to buying. Ask them in 3 fresh chats and save samples 1, 2 and 3. Only sample 1 counts in the score."))) }, "How to collect"),
        h("div", { class: "sg-run-row" },
          h("label", { class: "sg-fl", style: { width: "200px" } }, h("span", null, "App"), engSel),
          h("label", { class: "sg-fl", style: { width: "120px" } }, h("span", null, "Sample"), sampSel),
          h("span", { class: "sg-sub" }, pastedRun ? `Today's round: ${(pastedRun.results || []).length} answers saved.` : "No answers saved today.",
            K.help("Answers pasted today go into one round. A new day starts a new round.")))),
    });

    const nearTypes = new Set(["alternatives", "vs", "price", "best"]);
    const rows = prompts.map((p) => {
      const key = `${p.id}|${S.pasteEngine}|${S.pasteSample}`;
      const saved = have.get(key);
      const ta = h("textarea", { class: "sg-ta", style: { minHeight: "70px" }, placeholder: saved ? "Saved. Paste a new answer to update it." : "Paste the full answer here..." });
      ta.value = S.pasteText[key] || "";
      ta.addEventListener("input", () => { S.pasteText[key] = ta.value; });
      const lab = saved ? resultLabel(d, saved) : null;
      return h("div", { class: "sg-paste-row" },
        h("div", { class: "sg-paste-q" },
          h("span", { class: "sg-stage-badge" }, TYPE_SHORT[p.type] || p.type),
          p.kind !== "branded" && nearTypes.has(p.type) ? h("span", { class: "sg-sub" }, "ask 3 times") : null,
          h("button", { type: "button", class: "sg-q sg-q-copy", title: "Click to copy the question", onclick: () => copyText(p.query, "Question") }, noEmDash(p.query))),
        ta,
        h("div", { style: { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" } },
          h("button", {
            type: "button", class: "btn primary sm", disabled: !!S.busy,
            onclick: async () => {
              const text = (S.pasteText[key] || "").trim();
              if (text.length < 20) { K.toast("Paste the full answer first.", "warn"); return; }
              const res = await post("/api/desk/seo/geo/answers", { prompt_id: p.id, engine: S.pasteEngine, sample: S.pasteSample, text: noEmDash(text) }, "Saved and scored.");
              if (res) { delete S.pasteText[key]; draw(); }
            },
          }, "Save answer"),
          saved ? h("button", { type: "button", class: "sg-cell-btn " + (lab ? lab.cls : ""), onclick: () => openAnswerDrawer(d, pastedRun, saved) }, lab ? lab.text : "Saved") : null,
          saved ? h("button", {
            type: "button", class: "btn text sm",
            onclick: () => post("/api/desk/seo/geo/answers", { prompt_id: p.id, engine: S.pasteEngine, sample: S.pasteSample, delete: true }, "Removed."),
          }, "Remove") : null));
    });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, howCard,
      prompts.length ? h("div", { class: "sg-paste-list" }, rows)
        : K.emptyState(null, { art: "search", title: "No questions yet", hint: "Write questions first.", action: { label: "Write questions", onClick: runPlanQueries } }));
  }

  // ------------------------------------------------------------------ Fix list

  function fixesTab(d) {
    const all = d.action_cards || [];
    const sel = h("select", { class: "field sm" }, [["open", "To do"], ["shipped", "Shipped"], ["dismissed", "Dismissed"], ["all", "All"]].map(([v, l]) =>
      h("option", { value: v, selected: S.fixFilter === v || null }, l)));
    sel.addEventListener("change", () => { S.fixFilter = sel.value; draw(); });
    const list = all.filter((c) => S.fixFilter === "all" || (c.status || "open") === S.fixFilter);
    const head = K.card({
      id: "sg-fix-head",
      title: "Fix list",
      span: 12,
      help: "From the latest run, wrong facts and site check. Ranked by answers it could move, near-buying questions first.",
      tools: [sel, h("button", { type: "button", class: "btn line sm", onclick: () => post("/api/desk/seo/geo/actions", { rebuild: true }, "Fix list rebuilt.") }, "Rebuild")],
    });
    if (!list.length) {
      const winning = all.length === 0 && (d.summary || {}).neutral_measured > 0;
      return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, head,
        K.emptyState(null, {
          art: "calm",
          title: winning ? "Nothing to fix from this run" : "No cards in this view",
          hint: winning ? "Add harder questions or more apps to find gaps." : "Run the questions or paste answers.",
        }));
    }
    const cards = h("div", { class: "sg-wf-list" }, list.map((c) => {
      const urlIn = h("input", { class: "field sm", type: "url", placeholder: "URL of the page you shipped (optional)", value: S.shipUrl[c.id] || "" });
      urlIn.addEventListener("input", () => { S.shipUrl[c.id] = urlIn.value; });
      const draft = c.draft || {};
      return h("article", { class: "sg-wf-card" },
        h("div", { class: "sg-wf-head" },
          h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
            K.chip(c.impact || "low", c.impact === "high" ? "bad" : (c.impact === "medium" ? "attention" : "neutral")),
            K.chip(c.type, "neutral"),
            c.gap ? h("span", { class: "sg-sub" }, c.gap) : null,
            h("strong", { style: { fontSize: "13px" } }, noEmDash(c.title))),
          K.chip(c.status || "open", c.status === "shipped" ? "good" : "neutral")),
        h("div", { class: "sg-wf-cmp" },
          h("div", { class: "sg-wf-box" }, h("small", null, "Why", c.why ? K.help(noEmDash(c.why)) : null), c.who_wins ? h("span", null, h("b", null, "Who wins now: "), noEmDash(c.who_wins)) : null),
          h("div", { class: "sg-wf-box" }, h("small", null, "Deliver this"), h("span", null, noEmDash(c.deliverable)),
            c.shipped_url ? h("span", null, h("b", null, "Shipped: "), h("a", { href: c.shipped_url, target: "_blank", rel: "noopener" }, c.shipped_url)) : null)),
        h("details", null, h("summary", { class: "sg-sub" }, `Evidence (${(c.evidence || []).length})${(c.target_prompts || []).length ? ` · ${(c.target_prompts || []).length} questions` : ""}`),
          h("ul", { class: "sg-notes" }, (c.evidence || []).map((e) => h("li", null, noEmDash(e)))),
          (c.sources || []).length ? h("ul", { class: "sg-notes" }, (c.sources || []).map((u) => h("li", null, h("a", { href: u, target: "_blank", rel: "noopener" }, u)))) : null),
        h("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" } },
          (c.status || "open") === "open" ? urlIn : null,
          (c.status || "open") === "open" ? h("button", {
            type: "button", class: "btn primary sm",
            onclick: () => post("/api/desk/seo/geo/actions", { card_id: c.id, status: "shipped", shipped_url: (S.shipUrl[c.id] || "").trim() }, "Marked shipped."),
          }, "Mark shipped") : null,
          K.rowMenu([
            draft.content_type ? {
              label: "Draft in Content Studio",
              onClick: () => {
                try { sessionStorage.setItem("aib-seo-content-prefill", JSON.stringify(draft)); } catch (e) { /* noop */ }
                CTX.go("#seo-content");
              },
            } : null,
            draft.outreach_url ? {
              label: "Open pitch",
              onClick: () => {
                const rec = (d.outreach || []).find((o) => o.canonical_url === draft.outreach_url) || { canonical_url: draft.outreach_url };
                openOutreachDrawer(rec);
              },
            } : null,
            (c.status || "open") === "open"
              ? { label: "Dismiss", onClick: () => post("/api/desk/seo/geo/actions", { card_id: c.id, status: "dismissed" }, "Dismissed.") }
              : { label: "Reopen", onClick: () => post("/api/desk/seo/geo/actions", { card_id: c.id, status: "open" }, "Back on the list.") },
          ], "Fix actions")));
    }));
    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, head, cards);
  }

  // ------------------------------------------------------------------ Wrong facts

  function wrongFactsTab(d) {
    const wfAll = d.wrong_facts || [];
    const filtSel = h("select", { class: "field sm" },
      ["all", "open", "resolved", "dismissed"].map((s) => h("option", { value: s, selected: S.wfFilter === s || null }, s.charAt(0).toUpperCase() + s.slice(1))));
    filtSel.addEventListener("change", () => { S.wfFilter = filtSel.value; draw(); });
    const list = wfAll.filter((w) => S.wfFilter === "all" || (w.status || "open") === S.wfFilter);
    const barCard = K.card({
      id: "sg-wf-bar",
      title: "Wrong facts in AI answers",
      span: 12,
      help: "Answers that name you, checked against your brand files. Fix your own pages first, then the sites they cite.",
      tools: [filtSel],
    });
    if (!list.length) {
      return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, barCard,
        K.emptyState(null, { art: "calm", title: "No wrong facts here", hint: "Answers match your brand files, or none yet." }));
    }
    const updateWf = (id, status) => post("/api/desk/seo/geo/wrong_fact", { id, status }, `Marked ${status}.`);
    const cards = h("div", { class: "sg-wf-list" }, list.map((wf) => h("article", { class: "sg-wf-card" },
      h("div", { class: "sg-wf-head" },
        h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
          K.chip(String(wf.mismatch_type || "").replace(/_/g, " "), wf.severity === "high" ? "bad" : "attention"),
          K.chip(wf.source_fix_action || "Product page fix", "neutral"),
          h("strong", { style: { fontSize: "13px" } }, `${engineLabel(d, wf.engine)} · ${noEmDash(wf.query)}`)),
        K.chip(wf.status || "open", wf.status === "resolved" ? "good" : "neutral")),
      h("div", { class: "sg-wf-cmp" },
        h("div", { class: "sg-wf-box" }, h("small", null, "AI said"), h("span", null, noEmDash(wf.ai_claim))),
        h("div", { class: "sg-wf-box" }, h("small", null, "Your brand files say"), h("span", null, noEmDash(wf.brand_brain_truth)))),
      h("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" } },
        wf.status !== "resolved" ? h("button", { type: "button", class: "btn primary sm", onclick: () => updateWf(wf.id, "resolved") }, "Mark fixed") : null,
        K.rowMenu([
          { label: "Copy fix note", onClick: () => copyText(`${wf.source_fix_action}: ${wf.brand_brain_truth} (AI said: ${wf.ai_claim})`, "Fix note") },
          wf.status !== "dismissed" ? { label: "Dismiss", onClick: () => updateWf(wf.id, "dismissed") } : null,
        ], "Wrong fact actions")))));
    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, barCard, cards);
  }

  // ------------------------------------------------------------------ Outreach

  function outreachTab(d) {
    const all = d.outreach || [];
    const kindSel = h("select", { class: "field sm" },
      [["all", "All kinds"], ["article", "Articles and guides"], ["directory", "Directories and lists"]].map(([v, l]) =>
        h("option", { value: v, selected: S.outKindFilter === v || null }, l)));
    kindSel.addEventListener("change", () => { S.outKindFilter = kindSel.value; draw(); });
    const stSel = h("select", { class: "field sm" },
      [["all", "All statuses"], ...(d.outreach_statuses || []).map((s) => [s, s])].map(([v, l]) =>
        h("option", { value: v, selected: S.outStatusFilter === v || null }, l)));
    stSel.addEventListener("change", () => { S.outStatusFilter = stSel.value; draw(); });
    const absChk = h("input", { type: "checkbox", checked: !!S.outAbsentOnly });
    absChk.addEventListener("change", () => { S.outAbsentOnly = !!absChk.checked; draw(); });
    const rows = all.filter((o) => {
      if (S.outKindFilter !== "all" && o.kind !== S.outKindFilter) return false;
      if (S.outStatusFilter !== "all" && o.status !== S.outStatusFilter) return false;
      if (S.outAbsentOnly && !o.brand_absent) return false;
      return true;
    });
    const card = K.card({
      id: "sg-out-card",
      title: "Sites the answers cite",
      span: 12,
      help: "Pages the answers link to, ranked by how often they appear and how close to buying. Your own site is left out.",
      tools: [
        kindSel, stSel,
        h("label", { class: "sg-chk" }, absChk, h("span", null, "Only where you're not named")),
        h("a", { class: "btn line sm", href: "/api/desk/seo/geo/export?format=json", download: "aeo-geo-pack.json" }, "Export"),
      ],
      body: rows.length
        ? h("div", { class: "sg-tw" },
          h("table", { class: "t wide" },
            h("thead", null, h("tr", null,
              h("th", null, "Page"), h("th", null, "Kind"), h("th", null, "Engines"), h("th", null, "Question types"),
              h("th", { class: "n" }, "Seen"), h("th", { class: "n" }, "Priority"), h("th", null, "Status"), h("th", null, ""))),
            h("tbody", null, rows.map((o) => h("tr", null,
              h("td", null,
                h("div", { style: { fontWeight: "600" } }, noEmDash(o.title || o.domain)),
                h("a", { href: o.canonical_url, target: "_blank", rel: "noopener", style: { fontSize: "11.5px", color: "var(--muted)" } }, o.canonical_url)),
              h("td", null, K.chip(o.kind || "article", "neutral")),
              h("td", null, (o.engines || []).map((e) => engineLabel(d, e)).join(", ") || "-"),
              h("td", null, (o.types || []).map((t) => TYPE_SHORT[t] || t).join(", ") || "-"),
              h("td", { class: "n num" }, String(o.observation_count || 0)),
              h("td", { class: "n num" }, String(o.priority_score || 0)),
              h("td", null, K.chip(o.status || "new", o.status === "featured" ? "good" : (o.status === "contacted" ? "attention" : "neutral"))),
              h("td", null, h("div", { style: { display: "flex", gap: "6px", alignItems: "center" } },
                h("button", { type: "button", class: "btn primary sm", onclick: () => openOutreachDrawer(o) }, o.body ? "Edit pitch" : "Draft pitch"),
                K.rowMenu([{ label: "Read page", hint: "Pull its headings and contacts", disabled: !!S.busy, onClick: () => inspectUrl(o.canonical_url) }], "Page actions"))))))))
        : K.emptyState(null, { art: "inbox", title: "No cited pages match", hint: "Run the questions or paste answers." }),
    });
    return h("div", null, card);
  }

  // ------------------------------------------------------------------ Questions, same-name settings, referrals

  function questionsTab(d) {
    const prompts = d.prompts || [];
    const typeSel = h("select", { class: "field sm" }, (d.question_types || []).map((t) => h("option", { value: t.id, selected: S.newPromptType === t.id || null }, t.label)));
    typeSel.addEventListener("change", () => { S.newPromptType = typeSel.value; });
    const wordsSel = h("select", { class: "field sm" }, [["category", "Category words"], ["buyer", "Buyer words"]].map(([v, l]) => h("option", { value: v, selected: S.newPromptWords === v || null }, l)));
    wordsSel.addEventListener("change", () => { S.newPromptWords = wordsSel.value; });
    const qIn = h("input", { class: "field sm", type: "text", placeholder: "Add a question a shopper would ask (max 50)...", value: S.newPromptText });
    qIn.addEventListener("input", () => { S.newPromptText = qIn.value; });
    const countIn = knob("How many", { min: 7, max: 45, value: Math.min(45, Math.max(7, S.planCount)), onChange: (v) => { S.planCount = v || 24; } });

    const addPrompt = async () => {
      if (!S.newPromptText.trim()) { K.toast("Type a question first.", "warn"); return; }
      const res = await post("/api/desk/seo/geo/plan_queries",
        { action: "add", type: S.newPromptType, words: S.newPromptWords, query: noEmDash(S.newPromptText.trim()) },
        (r) => ((r.prompts || []).slice(-1)[0] || {}).kind === "branded" ? "Added. It names your brand, so it only checks facts." : "Added.");
      if (res) { S.newPromptText = ""; draw(); }
    };
    qIn.addEventListener("keydown", (e) => { if (e.key === "Enter") addPrompt(); });

    const startEdit = (p) => {
      S.editPromptId = p.id;
      S.editPromptType = p.type || "best";
      S.editPromptWords = p.words || "category";
      S.editPromptText = p.query || "";
      draw();
    };
    const cancelEdit = () => { S.editPromptId = ""; draw(); };
    const saveEdit = async (p) => {
      const q = noEmDash(String(S.editPromptText || "").trim());
      if (!q) { K.toast("Question text cannot be empty.", "warn"); return; }
      const res = await post("/api/desk/seo/geo/plan_queries",
        { action: "edit", prompt_id: p.id, type: S.editPromptType, words: S.editPromptWords, query: q },
        (r) => {
          const updated = (r.prompts || []).find((x) => x.id === p.id);
          return updated && updated.kind === "branded" ? "Saved. It names your brand, so it only checks facts." : "Question updated.";
        });
      if (res) { S.editPromptId = ""; draw(); }
    };

    const renderPromptRow = (p) => {
      if (S.editPromptId === p.id) {
        const eType = h("select", { class: "field sm", "aria-label": "Question type" },
          (d.question_types || []).map((t) => h("option", { value: t.id, selected: S.editPromptType === t.id || null }, t.label)));
        eType.addEventListener("change", () => { S.editPromptType = eType.value; });
        const eWords = h("select", { class: "field sm", "aria-label": "Word style" },
          [["category", "Category words"], ["buyer", "Buyer words"]].map(([v, l]) => h("option", { value: v, selected: S.editPromptWords === v || null }, l)));
        eWords.addEventListener("change", () => { S.editPromptWords = eWords.value; });
        const eText = h("input", { class: "field sm", type: "text", value: S.editPromptText, "aria-label": "Question text" });
        eText.addEventListener("input", () => { S.editPromptText = eText.value; });
        eText.addEventListener("keydown", (e) => {
          if (e.key === "Enter") saveEdit(p);
          if (e.key === "Escape") cancelEdit();
        });
        setTimeout(() => { eText.focus(); eText.select(); }, 0);
        return h("div", { class: ["sg-prompt-row", "editing", p.enabled === false && "off"] },
          h("div", { style: { display: "grid", gridTemplateColumns: "150px 140px 1fr auto auto", gap: "8px", alignItems: "center", width: "100%" } },
            eType, eWords, eText,
            h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: () => saveEdit(p) }, "Save"),
            h("button", { type: "button", class: "btn text sm", onclick: cancelEdit }, "Cancel")));
      }
      return h("div", { class: ["sg-prompt-row", p.enabled === false && "off"] },
        h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flex: "1", minWidth: "220px", cursor: "pointer" }, title: "Double-click to edit", ondblclick: () => startEdit(p) },
          h("span", { class: "sg-stage-badge" }, TYPE_SHORT[p.type] || p.type),
          p.words ? h("span", { class: "sg-sub" }, `${p.words} words`) : null,
          h("span", { style: { fontSize: "12.5px" } }, noEmDash(p.query))),
        h("div", { style: { display: "flex", gap: "10px", alignItems: "center" } },
          onOff(p.enabled !== false, "Ask this question in runs", (on) => post("/api/desk/seo/geo/plan_queries", { action: "toggle", prompt_id: p.id, enabled: on })),
          K.rowMenu([
            { label: "Edit", onClick: () => startEdit(p) },
            { label: "Delete", danger: true, onClick: () => post("/api/desk/seo/geo/plan_queries", { action: "delete", prompt_id: p.id }) },
          ], "Question actions")));
    };

    const neutral = prompts.filter((p) => p.kind !== "branded").length;
    const promptCard = K.card({
      id: "sg-prompts-card",
      title: `Buyer questions (${prompts.length}/50)`,
      span: 12,
      sub: `${neutral} scored · ${prompts.length - neutral} fact checks`,
      help: "Questions that don't name you make the score. Ones with your brand name only check facts.",
      tools: [
        countIn,
        h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runPlanQueries }, "Rewrite from brand files"),
      ],
      body: h("div", { style: { display: "grid", gap: "12px" } },
        h("div", { style: { display: "grid", gridTemplateColumns: "170px 150px 1fr auto", gap: "8px", alignItems: "center" } }, typeSel, wordsSel, qIn,
          h("button", { type: "button", class: "btn primary sm", onclick: addPrompt }, "Add")),
        h("div", { class: "sg-prompt-list" }, prompts.map(renderPromptRow))),
    });

    // Same-name companies
    const ncw = (d.settings || {}).not_confused_with || [];
    if (S.ncwText == null) S.ncwText = ncw.map((e) => [e.name, ...(e.terms || [])].join(", ")).join("\n");
    const ncwTa = h("textarea", { class: "sg-ta", style: { minHeight: "70px" }, placeholder: "One per line: name, then its words.\nExample: Acme Anvils, anvil, cartoon" });
    ncwTa.value = S.ncwText;
    ncwTa.addEventListener("input", () => { S.ncwText = ncwTa.value; });
    const ncwCard = K.card({
      id: "sg-ncw",
      title: "Other companies with your name",
      span: 12,
      help: "A mention near these words is not counted as you. Saved answers are scored again when you save.",
      tools: [h("button", {
        type: "button", class: "btn primary sm",
        onclick: () => {
          const entries = String(S.ncwText || "").split("\n").map((ln) => ln.split(",").map((s) => s.trim()).filter(Boolean))
            .filter((xs) => xs.length).map(([name, ...terms]) => ({ name, terms }));
          S.ncwText = null;
          post("/api/desk/seo/geo/settings", { not_confused_with: entries }, "Saved. Answers scored again.");
        },
      }, "Save")],
      body: ncwTa,
    });

    // Referrals
    const tel = d.telemetry || {};
    const latestP = (tel.periods || [])[0] || {};
    const aiMap = latestP.ai_referrals || {};
    const mkNum = (lbl, key) => {
      const inp = h("input", { class: "field sm num", type: "number", min: "0", value: String(S.tel[key] || 0) });
      inp.addEventListener("input", () => { S.tel[key] = Number(inp.value) || 0; });
      return h("label", { class: "sg-fl" }, h("span", null, lbl), inp);
    };
    const mkGsc = (lbl, key) => {
      const inp = h("input", { class: "field sm num", type: "number", min: "0", value: String(S[key] || 0) });
      inp.addEventListener("input", () => { S[key] = Number(inp.value) || 0; });
      return h("label", { class: "sg-fl" }, h("span", null, lbl), inp);
    };
    const perIn = h("input", { class: "field sm", type: "text", value: S.telPeriod, placeholder: "YYYY-MM" });
    perIn.addEventListener("input", () => { S.telPeriod = perIn.value; });
    const csvTa = h("textarea", { class: "sg-ta", style: { minHeight: "70px" }, placeholder: "Paste a CSV export..." });
    csvTa.value = S.telCsv;
    csvTa.addEventListener("input", () => { S.telCsv = csvTa.value; });
    const saveTel = async () => {
      const body = S.telCsv.trim()
        ? { csv: S.telCsv.trim(), period: S.telPeriod }
        : { period: S.telPeriod, ai_referrals: { ...S.tel }, gsc: { clicks: S.telGscClicks, impressions: S.telGscImpr } };
      const res = await post("/api/desk/seo/geo/referrals", body, "Visits saved.");
      if (res) { S.telCsv = ""; draw(); }
    };
    const chartEl = h("div");
    const refRows = Object.entries(aiMap).filter(([, v]) => Number(v) > 0).map(([k, v]) => ({ label: k, value: Number(v) }));
    if (refRows.length) UI.charts.bars(chartEl, refRows, { label: "Visits from AI assistants", sort: true });
    else chartEl.append(h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No visits from AI assistants logged yet."));
    const telCard = K.card({
      id: "sg-tel-card",
      title: "Visits from AI assistants and Google",
      span: 12,
      help: "Counts visits from the main AI assistant sites. Many AI visits have no referrer, so this undercounts.",
      tools: [h("button", { type: "button", class: "btn primary sm", onclick: saveTel }, "Save")],
      body: h("div", { style: { display: "grid", gap: "14px" } },
        chartEl,
        h("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))", gap: "8px" } },
          h("label", { class: "sg-fl" }, h("span", null, "Month (YYYY-MM)"), perIn),
          mkNum("ChatGPT", "chatgpt"), mkNum("Perplexity", "perplexity"), mkNum("Gemini", "gemini"), mkNum("Claude", "claude"), mkNum("Copilot", "copilot"),
          mkGsc("Google clicks", "telGscClicks"), mkGsc("Google impressions", "telGscImpr")),
        h("label", { class: "sg-fl" }, h("span", null, "Or paste a CSV", K.help("Columns like period, source or utm_source, sessions, query, clicks, impressions, position.")), csvTa),
        (tel.gsc_queries && tel.gsc_queries.length) ? h("div", { class: "sg-tw" },
          h("table", { class: "t" },
            h("thead", null, h("tr", null, h("th", null, "Top Google search"), h("th", { class: "n" }, "Clicks"), h("th", { class: "n" }, "Impressions"), h("th", { class: "n" }, "CTR %"), h("th", { class: "n" }, "Avg position"))),
            h("tbody", null, tel.gsc_queries.slice(0, 15).map((q) => h("tr", null,
              h("td", null, noEmDash(q.query)),
              h("td", { class: "n num" }, fmt.num(q.clicks)),
              h("td", { class: "n num" }, fmt.num(q.impressions)),
              h("td", { class: "n num" }, q.ctr != null ? `${q.ctr}%` : "-"),
              h("td", { class: "n num" }, q.position != null ? String(q.position) : "-")))))) : null),
    });
    // PRD 26: a rarely used setting, so it sits behind one row until opened
    const ncwBox = K.disclose({ summary: "Other companies with your name", meta: ncw.length ? `${ncw.length} saved` : null, open: !!S.ncwOpen, body: ncwCard });
    ncwBox.addEventListener("toggle", () => { S.ncwOpen = ncwBox.open; });
    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, promptCard, ncwBox, telCard);
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const sum = d.summary || {};
    const tabs = K.views([
      { value: "scoreboard", label: "Scoreboard" },
      { value: "collect", label: "Collect by hand" },
      { value: "fixes", label: `Fix list (${sum.actions_open || 0})` },
      { value: "wrong_facts", label: `Wrong facts (${sum.wrong_facts_open || 0})` },
      { value: "outreach", label: `Outreach (${(d.outreach || []).length})` },
      { value: "questions", label: `Questions (${sum.prompt_count || 0})` },
    ], S.tab, (v) => { S.tab = v; draw(); }, { label: "AEO / GEO views" });
    let body = null;
    if (S.tab === "scoreboard") body = scoreboardTab(d);
    else if (S.tab === "collect") body = collectTab(d);
    else if (S.tab === "fixes") body = fixesTab(d);
    else if (S.tab === "wrong_facts") body = wrongFactsTab(d);
    else if (S.tab === "outreach") body = outreachTab(d);
    else body = questionsTab(d);
    ROOT.replaceChildren(h("div", { class: "sg-wrap" }, headerTakeaway(d), tabs.el, body));
  }

  async function render(el, ctx) {
    ROOT = el;
    CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try {
      await reloadState();
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load AEO / GEO", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "seo-geo",
    label: "AEO / GEO",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "aeo geo chatgpt gemini claude perplexity copilot ai mode visibility recommended cited share of voice paste answers fix list wrong facts outreach",
  });
})();
