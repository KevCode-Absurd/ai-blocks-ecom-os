/* 10-Point D2C CRO Audit, Clarity/Hotjar Heatmaps & A/B Tracker (#lp-cro).
   Styles: screens/lp_cro.css (prefix lpc-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19h16M7 15l4-4 3 3 5-6"/><circle cx="19" cy="8" r="1.5"/></svg>';
  const ABOUT = {
    title: "CRO Audit & Heatmap Intelligence",
    body: "Evaluate live storefronts or builder pages against 10 D2C CRO criteria (marking uninspected checkout flows honestly as Unassessed), import Microsoft Clarity / Hotjar heatmaps, prioritize ICE element moves, and sync winning A/B tests back to Brand Brain.",
  };

  const SAMPLE_HEATMAP_CSV = [
    "section,scroll_depth_pct,click_share_pct,rage_clicks,dead_clicks,mobile_dropoff_pct,desktop_dropoff_pct",
    "Hero Above Fold,98,34,1,2,14,9",
    "Benefits Grid,76,18,0,6,28,16",
    "Comparison Table,58,14,4,8,42,24",
    "Verified Reviews,42,12,0,1,58,35",
    "Offer & Guarantee FAQ,31,22,2,0,69,44",
  ].join("\n");

  const S = {
    data: null,
    token: 0,
    auditUrl: "",
    auditPageId: "",
    hmProvider: "clarity",
    hmRaw: "",
    expTitle: "",
    expHyp: "",
    expControl: "",
    expVariant: "",
    expMetric: "Conversion Rate",
    expSection: "hero",
    expStatus: "draft",
    expLift: "",
    expNotes: "",
    busy: "",
    cohSummary: null,
  };
  let ROOT = null, CTX = null, COH_PILL = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  async function reloadState() {
    S.data = await CTX.api("/api/desk/lp/cro/state", { fresh: true });
    if (!S.auditUrl) S.auditUrl = (S.data.latest_audit && S.data.latest_audit.target_kind === "url" ? S.data.latest_audit.target : "") || S.data.store_url || "";
  }

  async function runAudit() {
    if (!S.auditPageId && !S.auditUrl.trim()) {
      K.toast("Enter a storefront URL or pick a generated Builder page.", "warn");
      return;
    }
    S.busy = "audit";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/cro/audit", {
        method: "POST",
        body: S.auditPageId ? { page_id: S.auditPageId } : { url: S.auditUrl.trim() },
      });
      await reloadState();
      const a = res.audit || {};
      K.toast(`CRO Audit: ${a.score || 0}/100 (${a.covered_criteria || 0}/${a.total_criteria || 10} assessed, ${a.unassessed_count || 0} Unassessed).`, "ok");
    } catch (e) {
      K.toast(e.message || "CRO audit failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function runHeatmapImport() {
    S.busy = "hm";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/cro/heatmap_import", {
        method: "POST",
        body: { provider: S.hmProvider, raw_payload: S.hmRaw.trim() || null },
      });
      await reloadState();
      K.toast(`Imported ${res.heatmap?.provider || "heatmap"} telemetry across ${(res.heatmap?.sections || []).length} section(s).`, "ok");
    } catch (e) {
      K.toast(e.message || "Heatmap import failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function saveExperiment(payload) {
    S.busy = "exp";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/cro/experiments", {
        method: "POST",
        body: payload,
      });
      await reloadState();
      if (res.experiment?.status === "won" && res.experiment?.synced_to_brain) {
        K.toast("Experiment marked Won & synced to Brand Brain (brain.md + recent-changes.md).", "ok");
      } else {
        K.toast("Experiment saved.", "ok");
      }
    } catch (e) {
      K.toast(e.message || "Could not save experiment", "err");
    }
    S.busy = "";
    draw();
  }

  function applyCoherencePill(pill, sum) {
    if (!pill) return;
    const c = sum && sum.coherence;
    if (!c) { pill.hidden = true; return; }
    const open = Number(c.open_mismatches || 0);
    const lpOpen = Number(c.lp_open_mismatches || 0);
    const crit = Number(c.critical_flags || 0);
    const sc = c.overall_score;
    const countShown = lpOpen || open;
    const lbl = c.audited && sc != null
      ? `Coherence ${sc}% · ${countShown ? `${countShown} ${lpOpen ? "LP " : ""}mismatch${countShown === 1 ? "" : "es"}` : "Aligned"} →`
      : "Coherence · Audit funnel →";
    const tone = !c.audited ? "" : (crit > 0 || sc < 60 ? "is-bad" : (open > 0 || sc < 80 ? "is-warn" : "is-good"));
    pill.className = ["btn", "line", "sm", "coh-pill", tone].filter(Boolean).join(" ");
    pill.lastChild.textContent = lbl;
    pill.hidden = false;
  }

  function headerTakeaway(d) {
    const aud = d.latest_audit;
    const hm = d.latest_heatmap;
    const exps = d.experiments || [];
    const wonCnt = exps.filter((e) => e.status === "won").length;
    COH_PILL = h("a", { class: "btn line sm coh-pill", href: "#coherence", hidden: true },
      h("i", { class: "coh-pill-dot", "aria-hidden": "true" }),
      h("span", null, "Coherence"));
    if (S.cohSummary) applyCoherencePill(COH_PILL, S.cohSummary);
    return K.takeaway({
      verdict: aud ? (aud.score >= 80 ? "good" : aud.score >= 55 ? "attention" : "bad") : "neutral",
      status: aud ? `${aud.covered_criteria}/${aud.total_criteria} criteria assessed (${aud.unassessed_count} Unassessed)` : "Ready to audit",
      say: hm ? `Heatmap imported (${hm.provider}) with ${hm.total_rage_clicks} rage clicks.` : "Run 10-Point CRO Audit and import Clarity/Hotjar telemetry.",
      numbers: [
        { id: "lpc-score", label: "CRO Score", value: aud ? `${aud.score}/100` : "-", sub: aud ? `${aud.passed_count} passed` : "Assessed rubric" },
        { id: "lpc-unass", label: "Unassessed Flows", num: Number(aud ? aud.unassessed_count : 0), fmt: fmt.num, sub: "Never fabricated" },
        { id: "lpc-hm", label: "Avg Scroll Depth", value: hm ? `${hm.avg_scroll_depth_pct}%` : "-", sub: hm ? `${hm.total_rage_clicks} rage clicks` : "Clarity / Hotjar" },
        { id: "lpc-won", label: "Won A/B Tests", num: wonCnt, fmt: fmt.num, sub: `${exps.length} total tracked` },
      ],
      tools: [COH_PILL],
    });
  }

  function launcherCard(d) {
    const urlIn = h("input", { class: "field sm", type: "url", placeholder: "https://yourbrand.com/products/...", value: S.auditUrl });
    urlIn.addEventListener("input", () => { S.auditUrl = urlIn.value; });

    const pageSel = h("select", { class: "field sm" },
      h("option", { value: "" }, "-- Or audit a Builder Page --"),
      ...(d.builder_pages || []).map((p) => h("option", { value: p.id, selected: S.auditPageId === p.id || null }, `[${p.template_type}] ${noEmDash(p.title)}`)));
    pageSel.addEventListener("change", () => { S.auditPageId = pageSel.value; });

    return K.card({
      id: "lpc-launcher",
      title: "10-Point D2C CRO Audit Launcher",
      span: 12,
      body: h("div", { class: "lpc-bar" },
        h("label", { class: "lpc-fl" }, h("span", null, "Live Storefront / LP URL"), urlIn),
        h("label", { class: "lpc-fl" }, h("span", null, "Builder Funnel Page"), pageSel),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runAudit },
          S.busy === "audit" ? "Auditing..." : "Run 10-Point CRO Audit")),
    });
  }

  function rubricCard(d) {
    const aud = d.latest_audit;
    if (!aud) {
      return K.card({
        id: "lpc-rubric",
        title: "10-Point CRO Rubric",
        span: 12,
        body: h("p", { class: "muted", style: { fontSize: "12.5px" } }, "Run a CRO Audit above to score the 10 D2C conversion criteria."),
      });
    }
    return K.card({
      id: "lpc-rubric",
      title: `10-Point CRO Rubric (${aud.covered_criteria}/${aud.total_criteria} Assessed)`,
      span: 12,
      sub: noEmDash(aud.target),
      body: h("div", { class: "lpc-rubric" }, (aud.criteria || []).map((c) => {
        const chipKind = c.status === "passed" ? "good" : (c.status === "needs_work" ? "attention" : "neutral");
        const chipLbl = c.status === "passed" ? "Passed" : (c.status === "needs_work" ? "Needs Work" : "Unassessed");
        return h("div", { class: "lpc-crit" },
          h("div", { class: "lpc-crit-head" },
            h("strong", { style: { fontSize: "12.5px" } }, noEmDash(c.title)),
            K.chip(chipLbl, chipKind)),
          h("small", null, noEmDash(c.evidence)),
          h("small", { style: { color: "var(--faint)" } }, noEmDash(c.principle)));
      })),
    });
  }

  function heatmapCard(d) {
    const provSel = h("select", { class: "field sm" },
      [{ v: "clarity", l: "Microsoft Clarity" }, { v: "hotjar", l: "Hotjar" }].map((x) => h("option", { value: x.v, selected: S.hmProvider === x.v || null }, x.l)));
    provSel.addEventListener("change", () => { S.hmProvider = provSel.value; });

    const fileIn = h("input", { type: "file", accept: ".csv,.json", style: { display: "none" } });
    fileIn.addEventListener("change", () => {
      const f = fileIn.files && fileIn.files[0];
      if (!f) return;
      const fr = new FileReader();
      fr.onload = () => { S.hmRaw = String(fr.result || ""); draw(); };
      fr.readAsText(f);
    });

    const ta = h("textarea", { class: "lpc-ta", placeholder: "Paste Clarity/Hotjar CSV or JSON export (or upload file)..." });
    ta.value = S.hmRaw;
    ta.addEventListener("input", () => { S.hmRaw = ta.value; });

    const hm = d.latest_heatmap;
    const rightCol = hm
      ? h("div", { class: "lpc-sec-bars" },
        h("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap" } },
          K.chip(`${hm.provider.toUpperCase()} (${hm.source_mode})`, "line"),
          hm.mobile_dropoff_pct != null ? K.chip(`Mobile Drop-off: ${hm.mobile_dropoff_pct}%`, "attention") : null,
          hm.desktop_dropoff_pct != null ? K.chip(`Desktop Drop-off: ${hm.desktop_dropoff_pct}%`, "neutral") : null),
        ...(hm.sections || []).map((sec) => h("div", { class: "lpc-sec-item" },
          h("div", { style: { display: "flex", justifyContent: "space-between", gap: "8px", fontSize: "12.5px" } },
            h("strong", null, noEmDash(sec.section)),
            h("span", { class: "num" }, `Scroll ${sec.scroll_depth_pct}% · Clicks ${sec.click_share_pct}%`)),
          h("div", { class: "lpc-bar-track" }, h("div", { class: "lpc-bar-fill", style: { width: `${Math.min(100, sec.scroll_depth_pct || 0)}%` } })),
          (sec.rage_clicks > 0 || sec.dead_clicks > 0)
            ? h("small", { style: { color: "var(--down)" } }, `Alert: ${sec.rage_clicks} rage click(s), ${sec.dead_clicks} dead click(s)`)
            : null)))
      : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No heatmap data imported yet. Upload/paste a Clarity or Hotjar export (or click Load Sample CSV Format).");

    return K.card({
      id: "lpc-heatmap",
      title: "Clarity / Hotjar Heatmap Telemetry",
      span: 12,
      tools: [
        provSel,
        h("button", { type: "button", class: "btn line sm", onclick: () => { S.hmRaw = SAMPLE_HEATMAP_CSV; draw(); } }, "Load Sample Format"),
        h("button", { type: "button", class: "btn line sm", onclick: () => fileIn.click() }, "Upload CSV/JSON"),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runHeatmapImport },
          S.busy === "hm" ? "Importing..." : (d.providers?.clarity_api && !S.hmRaw.trim() ? "Sync Clarity API" : "Import Telemetry")),
      ],
      body: h("div", { class: "lpc-hm-grid" },
        h("div", { style: { display: "grid", gap: "8px" } }, fileIn, ta),
        rightCol),
    });
  }

  function movesCard(d) {
    const recs = d.recommendations || [];
    return K.card({
      id: "lpc-moves",
      title: `ICE-Ranked Element-Move Recommendations (${recs.length})`,
      span: 12,
      body: recs.length
        ? h("div", { class: "lpc-moves" }, recs.map((r) => h("div", { class: "lpc-move-card" },
          h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" } },
            K.chip(`ICE ${r.ice_score}`, r.ice_score >= 55 ? "good" : "attention"),
            h("small", { class: "muted" }, `I:${r.impact} · C:${r.confidence} · E:${r.ease}`)),
          h("strong", { style: { fontSize: "13px" } }, noEmDash(r.title)),
          h("div", { style: { fontSize: "12px", color: "var(--text-2)" } }, noEmDash(r.recommended_move)),
          h("small", { class: "muted" }, noEmDash(r.evidence)),
          h("button", {
            type: "button",
            class: "btn line sm",
            onclick: () => {
              S.expTitle = r.title;
              S.expHyp = r.recommended_move;
              S.expSection = r.target_section || "hero";
              S.expVariant = r.recommended_move;
              S.expStatus = "draft";
              draw();
              K.toast("Pre-filled A/B experiment form below.", "ok");
            },
          }, "Create A/B Test"))))
        : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "Run a CRO Audit or import heatmap data to generate prioritized ICE moves."),
    });
  }

  function experimentsCard(d) {
    const exps = d.experiments || [];
    const mkIn = (lbl, val, fn, ph = "") => {
      const inp = h("input", { class: "field sm", type: "text", value: val, placeholder: ph });
      inp.addEventListener("input", () => fn(inp.value));
      return h("label", { class: "lpc-fl" }, h("span", null, lbl), inp);
    };
    const stSel = h("select", { class: "field sm" },
      ["draft", "running", "won", "lost", "inconclusive"].map((x) => h("option", { value: x, selected: S.expStatus === x || null }, x.toUpperCase())));
    stSel.addEventListener("change", () => { S.expStatus = stSel.value; });

    const formRow = h("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: "8px", alignItems: "end", marginBottom: "14px" } },
      mkIn("Hypothesis", S.expHyp, (v) => { S.expHyp = v; }, "Moving guarantee under ATC lifts CVR..."),
      mkIn("Control", S.expControl, (v) => { S.expControl = v; }, "Current hero"),
      mkIn("Variant", S.expVariant, (v) => { S.expVariant = v; }, "Guarantee badge below ATC"),
      mkIn("Target Section", S.expSection, (v) => { S.expSection = v; }, "hero"),
      h("label", { class: "lpc-fl" }, h("span", null, "Status"), stSel),
      mkIn("Lift %", S.expLift, (v) => { S.expLift = v; }, "14.5"),
      mkIn("Notes / Learnings", S.expNotes, (v) => { S.expNotes = v; }, "Result summary..."),
      h("button", {
        type: "button",
        class: "btn primary sm",
        disabled: !!S.busy,
        onclick: () => saveExperiment({
          title: noEmDash(S.expTitle || S.expHyp.slice(0, 48)),
          hypothesis: noEmDash(S.expHyp),
          control_desc: noEmDash(S.expControl),
          variant_desc: noEmDash(S.expVariant),
          target_section: noEmDash(S.expSection),
          status: S.expStatus,
          lift_pct: S.expLift ? Number(S.expLift) : null,
          notes: noEmDash(S.expNotes),
        }),
      }, S.busy === "exp" ? "Saving..." : "Log A/B Test"));

    const tbl = exps.length ? h("div", { class: "lpc-tw" },
      h("table", { class: "t" },
        h("thead", null, h("tr", null, h("th", null, "Hypothesis"), h("th", null, "Section"), h("th", null, "Status"), h("th", { class: "n" }, "Lift %"), h("th", null, "Brand Brain"), h("th", null, "Action"))),
        h("tbody", null, exps.map((e) => h("tr", null,
          h("td", null, h("strong", null, noEmDash(e.title)), h("div", { class: "muted", style: { fontSize: "11.5px" } }, noEmDash(e.hypothesis))),
          h("td", null, noEmDash(e.target_section)),
          h("td", null, K.chip(e.status, e.status === "won" ? "good" : (e.status === "lost" ? "bad" : "neutral"))),
          h("td", { class: "n num" }, e.lift_pct != null ? `${e.lift_pct}%` : "-"),
          h("td", null, e.synced_to_brain ? K.chip("Synced to Brand Brain", "good") : h("span", { class: "muted" }, "Pending win")),
          h("td", null, e.status !== "won"
            ? h("button", { type: "button", class: "btn line sm", onclick: () => saveExperiment({ id: e.id, status: "won", lift_pct: e.lift_pct != null ? e.lift_pct : 10, notes: e.notes || "Verified lift in A/B test" }) }, "Mark Won")
            : h("span", { class: "muted", style: { fontSize: "11.5px" } }, "Logged"))))))) : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No A/B experiments logged yet.");

    return K.card({
      id: "lpc-exps",
      title: `A/B Experiment Tracker (${exps.length})`,
      span: 12,
      body: h("div", null, formRow, tbl),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const wrap = h("div", { class: "lpc-wrap" }, headerTakeaway(d), launcherCard(d));
    K.layout(wrap, "lp-cro", [rubricCard(d), heatmapCard(d), movesCard(d), experimentsCard(d)]);
    ROOT.replaceChildren(wrap);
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
        title: "Could not load CRO & Heatmaps",
        hint: e.message,
        action: { label: "Try again", onClick: () => render(el, ctx) },
      });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
    ctx.api("/api/desk/coherence/summary").then((sum) => {
      if (my !== S.token || !el.isConnected) return;
      S.cohSummary = sum || null;
      applyCoherencePill(COH_PILL, S.cohSummary);
    }).catch(() => {});
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "lp-cro",
    label: "CRO & Heatmaps",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "cro audit clarity hotjar heatmap scroll depth rage clicks ice ab test experiment",
  });
})();
