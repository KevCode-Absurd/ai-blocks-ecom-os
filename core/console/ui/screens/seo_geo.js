/* AEO / GEO Visibility, Wrong-Facts Detector, Competitor Map & Cited Outreach (#seo-geo).
   Styles: screens/seo_geo.css (prefix sg-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M3.8 12h16.4M12 3.5c2.6 2.5 4 5.4 4 8.5s-1.4 6-4 8.5c-2.6-2.5-4-5.4-4-8.5s1.4-6 4-8.5z"/></svg>';
  const ABOUT = {
    title: "AEO / GEO Visibility",
    body: "Track brand mention rate, rank, citations, competitor share, and factual errors across OpenAI, Gemini, and Claude over 5 buyer funnel stages, then convert cited sources into publisher outreach.",
  };

  const STAGE_SHORT = {
    tof_problem: "TOF Problem",
    tof_exploration: "TOF Explore",
    mof_comparison: "MOF Compare",
    bof_consideration: "BOF Consider",
    bof_purchase: "BOF Purchase",
  };

  const S = {
    data: null,
    token: 0,
    tab: "visibility",
    engines: { openai: true, gemini: true, claude: true },
    maxCalls: 30,
    budgetUsd: 2.0,
    stageFilter: "all",
    wfFilter: "open",
    outKindFilter: "all",
    outStatusFilter: "all",
    outAbsentOnly: false,
    newPromptStage: "tof_exploration",
    newPromptText: "",
    planCountPerStage: 4,
    telPeriod: new Date().toISOString().slice(0, 7),
    telCsv: "",
    telChatgpt: 0,
    telPerplexity: 0,
    telGemini: 0,
    telClaude: 0,
    telCopilot: 0,
    telGscClicks: 0,
    telGscImpr: 0,
    busy: "",
  };
  let ROOT = null, CTX = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  async function copyText(text, label = "Text") {
    const val = noEmDash(text);
    try {
      await navigator.clipboard.writeText(val);
      K.toast(`${label} copied to clipboard.`, "ok");
    } catch (e) {
      const ta = h("textarea", { style: { position: "fixed", opacity: "0" } });
      ta.value = val;
      document.body.append(ta);
      ta.select();
      try { document.execCommand("copy"); K.toast(`${label} copied.`, "ok"); }
      catch (err) { K.toast("Copy failed; select text manually.", "warn"); }
      ta.remove();
    }
  }

  async function reloadState() {
    S.data = await CTX.api("/api/desk/seo/geo/state", { fresh: true });
  }

  async function runPlanQueries() {
    S.busy = "plan";
    draw();
    try {
      const res = await CTX.api("/api/desk/seo/geo/plan_queries", {
        method: "POST",
        body: { count_per_stage: Number(S.planCountPerStage || 4) },
      });
      await reloadState();
      K.toast(`Planned ${res.count || 0} buyer questions across 5 funnel stages.`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not plan queries", "err");
    }
    S.busy = "";
    draw();
  }

  async function runVisibilityScan() {
    const picked = Object.keys(S.engines).filter((k) => S.engines[k]);
    if (!picked.length) {
      K.toast("Select at least one AI engine.", "warn");
      return;
    }
    S.busy = "run";
    draw();
    try {
      const res = await CTX.api("/api/desk/seo/geo/run", {
        method: "POST",
        body: {
          engines: picked,
          max_calls: Number(S.maxCalls || 30),
          budget_usd: Number(S.budgetUsd || 2.0),
        },
      });
      await reloadState();
      const r = res.run || {};
      const msg = r.total_measured
        ? `Scan finished: ${r.mentioned_count}/${r.total_measured} measured (${r.mention_rate}% mention rate).`
        : `Scan finished (${r.unmeasured_count || 0} unmeasured; check API keys).`;
      K.toast(msg, r.total_measured ? "ok" : "warn");
    } catch (e) {
      K.toast(e.message || "Visibility run failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function inspectUrl(url) {
    S.busy = `insp_${url}`;
    draw();
    try {
      const res = await CTX.api("/api/desk/seo/geo/inspect", {
        method: "POST",
        body: { url },
      });
      await reloadState();
      if (res.ok) K.toast("Inspected page headings & contact cues.", "ok");
      else K.toast(res.error || "Inspection blocked or failed", "warn");
      return res;
    } catch (e) {
      K.toast(e.message || "Inspect failed", "err");
      return null;
    } finally {
      S.busy = "";
      draw();
    }
  }

  function openAnswerDrawer(row) {
    UI.drawer({
      title: `${String(row.engine || "").toUpperCase()} Answer`,
      sub: `${row.stage_label || row.stage} · ${row.query}`,
      tags: [
        { label: row.status === "measured" ? (row.brand_mentioned ? `Mentioned${row.mention_rank ? ` #${row.mention_rank}` : ""}` : "Brand Absent") : String(row.status || "unmeasured"), kind: row.brand_mentioned ? "pos" : "hold" },
        row.sentiment && row.sentiment !== "unmeasured" ? { label: `Sentiment: ${row.sentiment}`, kind: row.sentiment === "positive" ? "pos" : (row.sentiment === "cautionary" ? "neg" : "hold") } : null,
      ].filter(Boolean),
      width: 560,
      body(el) {
        if (row.error) {
          el.append(h("div", { class: "sg-drawer-sec" },
            h("strong", null, "Provider Status"),
            h("p", { class: "muted" }, noEmDash(row.error))));
        }
        el.append(h("div", { class: "sg-drawer-sec" },
          h("strong", null, "Raw Grounded Response"),
          h("pre", { class: "sg-pre" }, noEmDash(row.answer || "No measured answer recorded."))));
        const comps = row.competitors_mentioned || [];
        if (comps.length) {
          el.append(h("div", { class: "sg-drawer-sec" },
            h("strong", null, "Competitors Named"),
            h("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap" } }, comps.map((c) => K.chip(c, "neutral")))));
        }
        const cits = row.citations || [];
        el.append(h("div", { class: "sg-drawer-sec", style: { borderBottom: "0" } },
          h("strong", null, `Citations (${cits.length})`),
          cits.length
            ? h("ul", { class: "sg-notes" }, cits.map((c) => h("li", null,
              h("a", { href: c.canonical_url, target: "_blank", rel: "noopener" }, c.title || c.canonical_url),
              c.is_owned ? " (Owned)" : "")))
            : h("p", { class: "muted" }, "No external citations extracted.")));
      },
    });
  }

  function openOutreachDrawer(rec) {
    let cur = { ...rec };
    const closeDrawer = UI.drawer({
      title: cur.title || cur.domain || "Publisher Outreach",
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

          const cnameIn = h("input", { class: "field sm", type: "text", value: cur.contact_name || "", placeholder: "Author / Editor name" });
          cnameIn.addEventListener("input", () => { cur.contact_name = cnameIn.value; });

          const cemailIn = h("input", { class: "field sm", type: "email", value: cur.contact_email || "", placeholder: "editor@publication.com" });
          cemailIn.addEventListener("input", () => { cur.contact_email = cemailIn.value; });

          const subjIn = h("input", { class: "field sm", type: "text", value: cur.subject || "", placeholder: "Email / pitch subject" });
          subjIn.addEventListener("input", () => { cur.subject = subjIn.value; });

          const bodyTa = h("textarea", { class: "sg-ta", placeholder: "Click 'Draft Grounded Pitch' or write custom outreach..." });
          bodyTa.value = cur.body || "";
          bodyTa.addEventListener("input", () => { cur.body = bodyTa.value; });

          const notesTa = h("textarea", { class: "sg-ta", style: { minHeight: "64px" }, placeholder: "Internal outreach notes..." });
          notesTa.value = cur.notes || "";
          notesTa.addEventListener("input", () => { cur.notes = notesTa.value; });

          const inspBox = insp ? h("div", { class: "sg-wf-box" },
            h("small", null, "Inspected Page Metadata"),
            h("div", null, h("b", null, "Title: "), noEmDash(insp.title || "-")),
            insp.author ? h("div", null, h("b", null, "Author: "), noEmDash(insp.author)) : null,
            (insp.h2 && insp.h2.length) ? h("div", null, h("b", null, "H2s: "), noEmDash(insp.h2.slice(0, 4).join(" | "))) : null,
            (insp.contact_cues && (insp.contact_cues.emails?.length || insp.contact_cues.social?.length))
              ? h("div", null, h("b", null, "Contacts: "), [...(insp.contact_cues.emails || []), ...(insp.contact_cues.social || [])].join(", "))
              : null) : h("p", { class: "muted", style: { fontSize: "12px" } }, "Not inspected yet. Click Inspect URL to pull headings and author/contact cues.");

          el.replaceChildren(
            h("div", { class: "sg-drawer-sec" },
              h("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap", alignItems: "center" } },
                h("button", {
                  type: "button",
                  class: "btn line sm",
                  onclick: async () => {
                    const r = await inspectUrl(cur.canonical_url);
                    if (r && r.inspection) {
                      cur.inspection = r.inspection;
                      if (!cur.contact_name && r.inspection.author) cur.contact_name = r.inspection.author;
                      if (!cur.contact_email && r.inspection.contact_cues?.emails?.[0]) cur.contact_email = r.inspection.contact_cues.emails[0];
                      renderDrawerBody();
                    }
                  },
                }, "Inspect URL"),
                h("button", {
                  type: "button",
                  class: "btn line sm",
                  onclick: async () => {
                    const r = await CTX.api("/api/desk/seo/geo/outreach", {
                      method: "POST",
                      body: { url: cur.canonical_url, prepare_pitch: true, force_regenerate: true, kind: cur.kind },
                    });
                    cur = r.outreach || cur;
                    await reloadState();
                    draw();
                    renderDrawerBody();
                    K.toast("Drafted fact-grounded pitch.", "ok");
                  },
                }, "Draft Grounded Pitch"),
                h("button", {
                  type: "button",
                  class: "btn line sm",
                  onclick: () => copyText(`Subject: ${cur.subject || ""}\n\n${cur.body || ""}`, "Outreach pitch"),
                }, "Copy Pitch")),
              inspBox,
              h("div", { style: { fontSize: "11px", color: "var(--faint)" } },
                `Brain hash: ${String(cur.brain_hash || "").slice(0, 10)} · Evidence: ${(cur.evidence_urls || [cur.canonical_url]).join(", ")}`)),
            h("div", { class: "sg-drawer-sec", style: { borderBottom: "0" } },
              h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px" } },
                h("label", { class: "sg-fl" }, h("span", null, "Kind"), kindSel),
                h("label", { class: "sg-fl" }, h("span", null, "Pipeline Status"), statusSel),
                h("label", { class: "sg-fl" }, h("span", null, "Contact Name"), cnameIn),
                h("label", { class: "sg-fl" }, h("span", null, "Contact Email"), cemailIn)),
              h("label", { class: "sg-fl" }, h("span", null, "Subject"), subjIn),
              h("label", { class: "sg-fl" }, h("span", null, "Editable Pitch (Safe Export Only - Never Auto-Sent)"), bodyTa),
              h("label", { class: "sg-fl" }, h("span", null, "Notes"), notesTa),
              h("div", { style: { display: "flex", gap: "8px", justifyContent: "flex-end" } },
                h("button", {
                  type: "button",
                  class: "btn primary sm",
                  onclick: async () => {
                    try {
                      await CTX.api("/api/desk/seo/geo/outreach", {
                        method: "POST",
                        body: {
                          url: cur.canonical_url,
                          prepare_pitch: false,
                          patch: {
                            kind: cur.kind,
                            status: cur.status,
                            contact_name: noEmDash(cur.contact_name),
                            contact_email: noEmDash(cur.contact_email),
                            subject: noEmDash(cur.subject),
                            body: noEmDash(cur.body),
                            notes: noEmDash(cur.notes),
                          },
                        },
                      });
                      await reloadState();
                      K.toast("Outreach draft saved (preserved across re-scans).", "ok");
                      closeDrawer();
                      draw();
                    } catch (e) {
                      K.toast(e.message || "Could not save draft", "err");
                    }
                  },
                }, "Save Draft"))));
        };
        renderDrawerBody();
      },
    });
  }

  function headerTakeaway(d) {
    const sum = d.summary || {};
    const mr = sum.mention_rate;
    const delta = sum.run_delta_pts;
    const prov = d.providers || {};
    const activeKeys = ["openai", "gemini", "claude"].filter((k) => prov[k]).length;

    return K.takeaway({
      verdict: mr != null && mr >= 40 ? "good" : (sum.wrong_facts_open > 0 ? "attention" : "neutral"),
      status: `${activeKeys}/3 live AI keys · ${sum.prompt_count || 0} prompts`,
      say: `Brand Brain ${String(d.brain_hash || "").slice(0, 8)} synced for ${d.brand_name || "brand"}.`,
      numbers: [
        {
          id: "sg-rate",
          label: "Brand Mention Rate",
          value: mr != null ? `${mr}%` : "—",
          sub: mr != null
            ? `${sum.mentioned_count || 0}/${sum.total_measured || 0} measured${sum.unmeasured_count ? ` (${sum.unmeasured_count} unmeasured)` : ""}`
            : "Unmeasured (run AI scan)",
        },
        {
          id: "sg-delta",
          label: "Run-over-Run Delta",
          value: delta != null ? `${delta > 0 ? "+" : ""}${delta} pts` : "First run",
          sub: sum.latest_run_id ? `Run ${String(sum.latest_run_id).slice(-6)}` : "Run scan to baseline",
        },
        {
          id: "sg-wf",
          label: "Wrong Facts Flagged",
          num: Number(sum.wrong_facts_open || 0),
          fmt: fmt.num,
          sub: `${sum.wrong_facts_total || 0} total detected`,
        },
        {
          id: "sg-out",
          label: "Publishers Queued",
          num: Number(sum.outreach_queued || 0),
          fmt: fmt.num,
          sub: `${sum.outreach_total || 0} third-party citations`,
        },
        {
          id: "sg-ref",
          label: "AI Referrals",
          num: Number(sum.ai_referrals_total || 0),
          fmt: fmt.num,
          sub: `${fmt.num(sum.gsc_clicks_total || 0)} GSC clicks`,
        },
      ],
    });
  }

  function visibilityTab(d) {
    const latest = d.latest_run || null;
    const chk = (eng, label) => {
      const cb = h("input", { type: "checkbox", checked: !!S.engines[eng] });
      cb.addEventListener("change", () => { S.engines[eng] = !!cb.checked; });
      const hasKey = !!(d.providers || {})[eng];
      return h("label", { class: "sg-chk" }, cb, h("span", null, `${label}${hasKey ? "" : (eng === "claude" ? " (Claude app not found)" : " (no key)")}`));
    };
    const callsIn = h("input", { class: "field sm num", type: "number", min: "1", max: "100", value: String(S.maxCalls) });
    callsIn.addEventListener("input", () => { S.maxCalls = Number(callsIn.value) || 30; });
    const budIn = h("input", { class: "field sm num", type: "number", min: "0", step: "0.5", value: String(S.budgetUsd) });
    budIn.addEventListener("input", () => { S.budgetUsd = Number(budIn.value) || 2.0; });

    const controlsCard = K.card({
      id: "sg-controls",
      title: "Multi-Engine Search-Grounded Visibility Scan",
      span: 12,
      sub: "Missing provider keys remain Unmeasured cleanly without fabricated scores",
      tools: [
        h("a", { class: "btn line sm", href: "/api/desk/seo/geo/export?format=csv", download: "aeo-geo-pack.csv" }, "Export CSV"),
        h("a", { class: "btn line sm", href: "/api/desk/seo/geo/export?format=md", download: "aeo-geo-pack.md" }, "Export MD"),
        h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runPlanQueries },
          S.busy === "plan" ? "Planning..." : "Plan 5-Stage Prompts"),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runVisibilityScan },
          S.busy === "run" ? "Scanning..." : "Run Visibility Scan"),
      ],
      body: h("div", { class: "sg-run-row" },
        h("div", { class: "sg-checks" },
          chk("openai", "OpenAI Search"),
          chk("gemini", "Gemini Grounding"),
          chk("claude", "Claude Web Search (your plan)")),
        h("label", { class: "sg-fl", style: { width: "110px" } }, h("span", null, "Max Calls"), callsIn),
        h("label", { class: "sg-fl", style: { width: "110px" } }, h("span", null, "Budget ($)"), budIn)),
    });

    if (!latest || !(latest.results || []).length) {
      return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, controlsCard,
        K.emptyState(null, {
          art: "search",
          title: "No visibility scan run yet",
          hint: "Plan 5-stage buyer questions from Brand Brain, then run a multi-engine visibility scan.",
          action: { label: "Plan 5-Stage Prompts", onClick: runPlanQueries },
        }));
    }

    // Group results by query_id
    const byQuery = new Map();
    for (const r of latest.results || []) {
      if (S.stageFilter !== "all" && r.stage !== S.stageFilter) continue;
      if (!byQuery.has(r.query_id)) {
        byQuery.set(r.query_id, { query_id: r.query_id, query: r.query, stage: r.stage, stage_label: r.stage_label, engines: {}, cites: 0 });
      }
      const row = byQuery.get(r.query_id);
      row.engines[r.engine] = r;
      row.cites += (r.citations || []).filter((c) => !c.is_owned).length;
    }

    const stageSel = h("select", { class: "field sm" },
      h("option", { value: "all" }, "All 5 Funnel Stages"),
      ...(d.funnel_stages || []).map((st) => h("option", { value: st.id, selected: S.stageFilter === st.id || null }, st.label)));
    stageSel.addEventListener("change", () => { S.stageFilter = stageSel.value; draw(); });

    const renderCell = (res) => {
      if (!res) return h("span", { class: "muted" }, "-");
      if (res.status !== "measured") {
        return h("button", {
          type: "button",
          class: "sg-cell-btn unm",
          title: res.error || "Unmeasured",
          onclick: () => openAnswerDrawer(res),
        }, res.status === "error" ? "Error" : "Unmeasured");
      }
      if (res.brand_mentioned) {
        return h("button", {
          type: "button",
          class: "sg-cell-btn hit",
          onclick: () => openAnswerDrawer(res),
        }, `Named${res.mention_rank ? ` #${res.mention_rank}` : ""}`);
      }
      return h("button", {
        type: "button",
        class: "sg-cell-btn abs",
        onclick: () => openAnswerDrawer(res),
      }, "Absent");
    };

    const matrixCard = K.card({
      id: "sg-matrix",
      title: "5-Stage AI Visibility Matrix",
      span: 12,
      sub: "Click any cell to inspect raw grounded answer & citations",
      tools: [stageSel],
      body: h("div", { class: "sg-tw" },
        h("table", { class: "t wide" },
          h("thead", null, h("tr", null,
            h("th", null, "Stage"),
            h("th", null, "Buyer Question"),
            h("th", null, "OpenAI"),
            h("th", null, "Gemini"),
            h("th", null, "Claude"),
            h("th", { class: "n" }, "3rd-Party Cites"))),
          h("tbody", null, [...byQuery.values()].map((row) => h("tr", null,
            h("td", null, h("span", { class: "sg-stage-badge" }, STAGE_SHORT[row.stage] || row.stage)),
            h("td", null, noEmDash(row.query)),
            h("td", null, renderCell(row.engines.openai)),
            h("td", null, renderCell(row.engines.gemini)),
            h("td", null, renderCell(row.engines.claude)),
            h("td", { class: "n num" }, String(row.cites))))))),
    });

    const comps = latest.competitor_map || [];
    const compBarEl = h("div");
    if (comps.length) {
      UI.charts.bars(compBarEl, comps.slice(0, 8).map((c) => ({
        label: c.name,
        value: c.mention_count,
        title: `${c.share_pct}% of measured answers (${c.brand_absent_count} brand-absent)`,
      })), { label: "Competitor Mentions", labelCol: "Competitor", valueCol: "Mentions", sort: true });
    } else {
      compBarEl.append(h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No rival brands detected in measured answers yet."));
    }

    const compCard = K.card({
      id: "sg-comps",
      title: "Competitor Map",
      span: 6,
      sub: "Brands recommended instead of or alongside yours",
      tools: [
        comps[0] ? h("button", {
          type: "button",
          class: "btn line sm",
          onclick: () => {
            try { sessionStorage.setItem("aib-seo-content-prefill", JSON.stringify({ content_type: "comparison", competitor: comps[0].name })); } catch (e) { /* noop */ }
            CTX.go("#seo-content");
          },
        }, "Compare in Studio →") : null,
      ].filter(Boolean),
      body: compBarEl,
    });

    const notes = latest.rival_notes || [];
    const notesCard = K.card({
      id: "sg-notes",
      title: "Weekly Rival Notes (Run-over-Run Diff)",
      span: 6,
      sub: latest.run_delta?.prev_run_id ? `Compared vs ${latest.run_delta.prev_run_id}` : "Baseline run",
      body: notes.length
        ? h("ul", { class: "sg-notes" }, notes.map((n) => h("li", null, noEmDash(n))))
        : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "Run a second scan after source fixes to track newly gained/lost queries and rival URLs."),
    });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } },
      controlsCard,
      matrixCard,
      h("div", { class: "sg-grid-2" }, compCard, notesCard));
  }

  function wrongFactsTab(d) {
    const wfAll = d.wrong_facts || [];
    const filtSel = h("select", { class: "field sm" },
      ["all", "open", "resolved", "dismissed"].map((s) => h("option", { value: s, selected: S.wfFilter === s || null }, s.charAt(0).toUpperCase() + s.slice(1))));
    filtSel.addEventListener("change", () => { S.wfFilter = filtSel.value; draw(); });

    const list = wfAll.filter((w) => S.wfFilter === "all" || (w.status || "open") === S.wfFilter);
    const barCard = K.card({
      id: "sg-wf-bar",
      title: "Wrong-Facts-in-AI Detector (Fixed at the Source)",
      span: 12,
      sub: "Compares brand-mentioning AI answers against Brand Brain prices, offers, policies & active SKUs",
      tools: [filtSel],
    });

    if (!list.length) {
      return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, barCard,
        K.emptyState(null, { art: "calm", title: "No wrong facts in this view", hint: "Brand-mentioning AI answers match Brand Brain ground truth (or run a visibility scan first)." }));
    }

    const updateWf = async (id, status) => {
      try {
        await CTX.api("/api/desk/seo/geo/wrong_fact", { method: "POST", body: { id, status } });
        await reloadState();
        K.toast(`Marked wrong fact as ${status}.`, "ok");
        draw();
      } catch (e) { K.toast(e.message || "Update failed", "err"); }
    };

    const cards = h("div", { class: "sg-wf-list" }, list.map((wf) => h("article", { class: "sg-wf-card" },
      h("div", { class: "sg-wf-head" },
        h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
          K.chip(wf.mismatch_type, wf.severity === "high" ? "bad" : "attention"),
          K.chip(wf.source_fix_action || "PDP Copy Fix", "neutral"),
          h("strong", { style: { fontSize: "13px" } }, `${String(wf.engine || "").toUpperCase()} · ${noEmDash(wf.query)}`)),
        K.chip(wf.status || "open", wf.status === "resolved" ? "good" : "neutral")),
      h("div", { class: "sg-wf-cmp" },
        h("div", { class: "sg-wf-box" }, h("small", null, "AI Stated"), h("span", null, noEmDash(wf.ai_claim))),
        h("div", { class: "sg-wf-box" }, h("small", null, "Brand Brain Truth"), h("span", null, noEmDash(wf.brand_brain_truth)))),
      h("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap" } },
        h("button", { type: "button", class: "btn line sm", onclick: () => copyText(`${wf.source_fix_action}: ${wf.brand_brain_truth} (AI said: ${wf.ai_claim})`, "Source fix note") }, "Copy Fix Note"),
        wf.status !== "resolved" ? h("button", { type: "button", class: "btn primary sm", onclick: () => updateWf(wf.id, "resolved") }, "Mark Resolved") : null,
        wf.status !== "dismissed" ? h("button", { type: "button", class: "btn text sm", onclick: () => updateWf(wf.id, "dismissed") }, "Dismiss") : null))));

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, barCard, cards);
  }

  function outreachTab(d) {
    const all = d.outreach || [];
    const kindSel = h("select", { class: "field sm" },
      [["all", "All Types"], ["article", "Articles / Guides"], ["directory", "Directories / Lists"]].map(([v, l]) =>
        h("option", { value: v, selected: S.outKindFilter === v || null }, l)));
    kindSel.addEventListener("change", () => { S.outKindFilter = kindSel.value; draw(); });

    const stSel = h("select", { class: "field sm" },
      [["all", "All Statuses"], ...(d.outreach_statuses || []).map((s) => [s, s])].map(([v, l]) =>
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
      title: "Cited Publisher & Directory Outreach",
      span: 12,
      sub: "Third-party URLs sorted by engine/query frequency and high-intent funnel stage (tracking params stripped)",
      tools: [
        kindSel,
        stSel,
        h("label", { class: "sg-chk" }, absChk, h("span", null, "Brand Absent Only")),
        h("a", { class: "btn line sm", href: "/api/desk/seo/geo/export?format=json", download: "aeo-geo-pack.json" }, "Export Pack"),
      ],
      body: rows.length
        ? h("div", { class: "sg-tw" },
          h("table", { class: "t wide" },
            h("thead", null, h("tr", null,
              h("th", null, "Cited Page / Domain"),
              h("th", null, "Kind"),
              h("th", null, "Engines"),
              h("th", { class: "n" }, "Obs"),
              h("th", { class: "n" }, "Priority"),
              h("th", null, "Status"),
              h("th", null, "Actions"))),
            h("tbody", null, rows.map((o) => h("tr", null,
              h("td", null,
                h("div", { style: { fontWeight: "600" } }, noEmDash(o.title || o.domain)),
                h("a", { href: o.canonical_url, target: "_blank", rel: "noopener", style: { fontSize: "11.5px", color: "var(--muted)" } }, o.canonical_url)),
              h("td", null, K.chip(o.kind || "article", "neutral")),
              h("td", null, (o.engines || []).join(", ") || "-"),
              h("td", { class: "n num" }, String(o.observation_count || 0)),
              h("td", { class: "n num" }, String(o.priority_score || 0)),
              h("td", null, K.chip(o.status || "new", o.status === "featured" ? "good" : (o.status === "contacted" ? "attention" : "neutral"))),
              h("td", null, h("div", { style: { display: "flex", gap: "6px" } },
                h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: () => inspectUrl(o.canonical_url) }, "Inspect"),
                h("button", { type: "button", class: "btn primary sm", onclick: () => openOutreachDrawer(o) }, o.body ? "Edit Pitch" : "Draft Pitch"))))))))
        : K.emptyState(null, { art: "inbox", title: "No cited third-party URLs match filters", hint: "Run a visibility scan to aggregate cited articles and directories." }),
    });

    return h("div", null, card);
  }

  function promptsAndTelemetryTab(d) {
    const prompts = d.prompts || [];
    const stSel = h("select", { class: "field sm" },
      (d.funnel_stages || []).map((st) => h("option", { value: st.id, selected: S.newPromptStage === st.id || null }, st.label)));
    stSel.addEventListener("change", () => { S.newPromptStage = stSel.value; });

    const qIn = h("input", { class: "field sm", type: "text", placeholder: "Add custom buyer question (max 50 total)...", value: S.newPromptText });
    qIn.addEventListener("input", () => { S.newPromptText = qIn.value; });

    const addPrompt = async () => {
      if (!S.newPromptText.trim()) { K.toast("Enter a question first.", "warn"); return; }
      try {
        await CTX.api("/api/desk/seo/geo/plan_queries", {
          method: "POST",
          body: { action: "add", stage: S.newPromptStage, query: noEmDash(S.newPromptText.trim()) },
        });
        S.newPromptText = "";
        await reloadState();
        K.toast("Custom prompt added.", "ok");
        draw();
      } catch (e) { K.toast(e.message || "Could not add prompt", "err"); }
    };

    const promptCard = K.card({
      id: "sg-prompts-card",
      title: `Buyer Questions (${prompts.length}/50)`,
      span: 12,
      sub: "Discovery stages (TOF) remain unbranded; toggle, edit, or add custom questions",
      tools: [
        h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runPlanQueries }, "Re-Plan from Brand Brain"),
      ],
      body: h("div", { style: { display: "grid", gap: "12px" } },
        h("div", { style: { display: "grid", gridTemplateColumns: "210px 1fr auto", gap: "8px", alignItems: "center" } },
          stSel,
          qIn,
          h("button", { type: "button", class: "btn primary sm", onclick: addPrompt }, "Add Prompt")),
        h("div", { class: "sg-prompt-list" }, prompts.map((p) => h("div", { class: ["sg-prompt-row", p.enabled === false && "off"] },
          h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flex: "1", minWidth: "220px" } },
            h("span", { class: "sg-stage-badge" }, STAGE_SHORT[p.stage] || p.stage),
            h("span", { style: { fontSize: "12.5px" } }, noEmDash(p.query))),
          h("div", { style: { display: "flex", gap: "6px" } },
            h("button", {
              type: "button",
              class: "btn line sm",
              onclick: async () => {
                await CTX.api("/api/desk/seo/geo/plan_queries", {
                  method: "POST",
                  body: { action: "toggle", prompt_id: p.id, enabled: p.enabled === false },
                });
                await reloadState();
                draw();
              },
            }, p.enabled === false ? "Enable" : "Disable"),
            h("button", {
              type: "button",
              class: "btn text sm",
              onclick: async () => {
                await CTX.api("/api/desk/seo/geo/plan_queries", {
                  method: "POST",
                  body: { action: "delete", prompt_id: p.id },
                });
                await reloadState();
                draw();
              },
            }, "Delete")))))),
    });

    // Telemetry card
    const tel = d.telemetry || {};
    const periods = tel.periods || [];
    const latestP = periods[0] || {};
    const aiMap = latestP.ai_referrals || {};

    const mkNum = (lbl, key) => {
      const inp = h("input", { class: "field sm num", type: "number", min: "0", value: String(S[key] || 0) });
      inp.addEventListener("input", () => { S[key] = Number(inp.value) || 0; });
      return h("label", { class: "sg-fl" }, h("span", null, lbl), inp);
    };
    const perIn = h("input", { class: "field sm", type: "text", value: S.telPeriod, placeholder: "YYYY-MM" });
    perIn.addEventListener("input", () => { S.telPeriod = perIn.value; });
    const csvTa = h("textarea", { class: "sg-ta", style: { minHeight: "70px" }, placeholder: "Optional CSV import (columns: source,sessions,query,clicks,impressions,position,period)..." });
    csvTa.value = S.telCsv;
    csvTa.addEventListener("input", () => { S.telCsv = csvTa.value; });

    const saveTel = async () => {
      try {
        const body = S.telCsv.trim()
          ? { csv: S.telCsv.trim(), period: S.telPeriod }
          : {
            period: S.telPeriod,
            ai_referrals: {
              chatgpt: S.telChatgpt,
              perplexity: S.telPerplexity,
              gemini: S.telGemini,
              claude: S.telClaude,
              copilot: S.telCopilot,
            },
            gsc: { clicks: S.telGscClicks, impressions: S.telGscImpr },
          };
        await CTX.api("/api/desk/seo/geo/referrals", { method: "POST", body });
        S.telCsv = "";
        await reloadState();
        K.toast("AI referrals & Search Console snapshot saved.", "ok");
        draw();
      } catch (e) { K.toast(e.message || "Telemetry import failed", "err"); }
    };

    const chartEl = h("div");
    const refRows = Object.entries(aiMap).filter(([, v]) => Number(v) > 0).map(([k, v]) => ({ label: k, value: Number(v) }));
    if (refRows.length) {
      UI.charts.bars(chartEl, refRows, { label: "AI Referral Sessions", sort: true });
    } else {
      chartEl.append(h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No AI referral sessions logged yet. Import CSV or enter period counts below."));
    }

    const telCard = K.card({
      id: "sg-tel-card",
      title: "AI Referrals & Google Search Console Telemetry",
      span: 12,
      sub: "Track ChatGPT / Perplexity / Gemini / Claude referrals alongside GSC organic clicks",
      tools: [
        h("button", { type: "button", class: "btn primary sm", onclick: saveTel }, "Record / Import Snapshot"),
      ],
      body: h("div", { style: { display: "grid", gap: "14px" } },
        chartEl,
        h("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))", gap: "8px" } },
          h("label", { class: "sg-fl" }, h("span", null, "Period (YYYY-MM)"), perIn),
          mkNum("ChatGPT", "telChatgpt"),
          mkNum("Perplexity", "telPerplexity"),
          mkNum("Gemini", "telGemini"),
          mkNum("Claude", "telClaude"),
          mkNum("Copilot", "telCopilot"),
          mkNum("GSC Clicks", "telGscClicks"),
          mkNum("GSC Impressions", "telGscImpr")),
        h("label", { class: "sg-fl" }, h("span", null, "Or Paste CSV Export"), csvTa),
        (tel.gsc_queries && tel.gsc_queries.length) ? h("div", { class: "sg-tw" },
          h("table", { class: "t" },
            h("thead", null, h("tr", null, h("th", null, "Top GSC Query"), h("th", { class: "n" }, "Clicks"), h("th", { class: "n" }, "Impressions"), h("th", { class: "n" }, "CTR %"), h("th", { class: "n" }, "Avg Pos"))),
            h("tbody", null, tel.gsc_queries.slice(0, 15).map((q) => h("tr", null,
              h("td", null, noEmDash(q.query)),
              h("td", { class: "n num" }, fmt.num(q.clicks)),
              h("td", { class: "n num" }, fmt.num(q.impressions)),
              h("td", { class: "n num" }, q.ctr != null ? `${q.ctr}%` : "-"),
              h("td", { class: "n num" }, q.position != null ? String(q.position) : "-")))))) : null),
    });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, promptCard, telCard);
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const sum = d.summary || {};
    const tabs = K.seg([
      { value: "visibility", label: "Visibility Matrix" },
      { value: "wrong_facts", label: `Wrong Facts & Fixes (${sum.wrong_facts_open || 0})` },
      { value: "outreach", label: `Publisher Outreach (${(d.outreach || []).length})` },
      { value: "prompts", label: `Prompts & AI Referrals (${sum.prompt_count || 0})` },
    ], S.tab, (v) => { S.tab = v; draw(); });

    let body = null;
    if (S.tab === "visibility") body = visibilityTab(d);
    else if (S.tab === "wrong_facts") body = wrongFactsTab(d);
    else if (S.tab === "outreach") body = outreachTab(d);
    else body = promptsAndTelemetryTab(d);

    ROOT.replaceChildren(h("div", { class: "sg-wrap" },
      headerTakeaway(d),
      h("div", { class: "sg-bar" }, tabs.el),
      body));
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
      K.emptyState(el, {
        art: "plug",
        title: "Could not load AEO / GEO Desk",
        hint: e.message,
        action: { label: "Try again", onClick: () => render(el, ctx) },
      });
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
    keywords: "aeo geo chatgpt gemini claude perplexity visibility citations outreach wrong facts",
  });
})();
