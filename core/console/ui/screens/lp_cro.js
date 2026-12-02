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
    // Store copy and step-by-step change plan (PRD-07 section 3.3)
    snaps: [],
    snapId: "",
    pageKey: "homepage",
    ladder: null,
    picked: new Set(),
    crawlUrl: "",
    crawlPages: "8",
    mirrorVp: "desktop",
  };
  let ROOT = null, CTX = null, COH_PILL = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  async function reloadState() {
    S.data = await CTX.api("/api/desk/lp/cro/state", { fresh: true });
    if (!S.auditUrl) S.auditUrl = (S.data.latest_audit && S.data.latest_audit.target_kind === "url" ? S.data.latest_audit.target : "") || S.data.store_url || "";
    if (!S.crawlUrl) S.crawlUrl = S.data.store_url || "";
    await loadSnapshots();
  }

  /* ---------------------------------------------------------------- store copy + change plan */
  const STAGES = [
    { n: 1, title: "Step 1: Quick fixes", tip: "Small changes to what is already on the page. Up to 5. The layout stays the same." },
    { n: 2, title: "Step 2: New sections", tip: "2 or 3 new sections added in your own colors and fonts. Nothing on the page is removed." },
    { n: 3, title: "Step 3: Bigger tests", tip: "Larger changes to run as a test. They open once you pick at least one change from step 1 and one from step 2, so you can tell what worked." },
  ];
  const tweaksOf = (n) => ((S.ladder && S.ladder.tweaks) || []).filter((t) => Number(t.stage) === n);
  const pickedIn = (n) => tweaksOf(n).some((t) => S.picked.has(t.id));
  const step3Open = () => pickedIn(1) && pickedIn(2);
  const curSnap = () => S.snaps.find((x) => x.snapshot_id === S.snapId) || null;

  function pickedIds() {
    const open = step3Open();
    return ((S.ladder && S.ladder.tweaks) || [])
      .filter((t) => S.picked.has(t.id) && (Number(t.stage) !== 3 || open))
      .map((t) => t.id);
  }
  function mirrorQuery(withTweaks) {
    const p = new URLSearchParams({ snapshot_id: S.snapId, page_key: S.pageKey });
    if (withTweaks) p.set("tweaks", pickedIds().join(","));
    return p.toString();
  }
  const beforeUrl = () => `/api/desk/lp/cro/snapshot/preview?${mirrorQuery(false)}`;
  const afterUrl = () => `/api/desk/lp/cro/snapshot/preview?${mirrorQuery(true)}`;
  const exportUrl = () => `/api/desk/lp/cro/snapshot/export?${mirrorQuery(true)}`;

  async function loadSnapshots() {
    try {
      const res = await CTX.api("/api/desk/lp/cro/snapshots", { fresh: true });
      S.snaps = res.snapshots || [];
    } catch (e) {
      S.snaps = [];
    }
    if (!S.snaps.some((x) => x.snapshot_id === S.snapId)) {
      S.snapId = S.snaps.length ? S.snaps[0].snapshot_id : "";
      S.pageKey = "homepage";
      S.ladder = null;
      S.picked = new Set();
    }
    if (S.snapId && !S.ladder) await loadLadder(false);
  }

  async function loadLadder(build) {
    if (!S.snapId) return;
    if (build) { S.busy = "ladder"; draw(); }
    try {
      const res = build
        ? await CTX.api("/api/desk/lp/cro/ladder", { method: "POST", body: { snapshot_id: S.snapId, page_key: S.pageKey } })
        : await CTX.api(`/api/desk/lp/cro/ladder?${new URLSearchParams({ snapshot_id: S.snapId, page_key: S.pageKey })}`, { fresh: true });
      S.ladder = res.ladder || null;
      const ids = new Set(((S.ladder && S.ladder.tweaks) || []).map((t) => t.id));
      S.picked = new Set([...S.picked].filter((id) => ids.has(id)));
      if (build) K.toast(`Change plan ready: ${ids.size} changes in 3 steps.`, "ok");
    } catch (e) {
      if (build) K.toast(e.message || "Could not build the change plan", "err");
      else S.ladder = null;
    }
    if (build) { S.busy = ""; draw(); }
  }

  async function runCrawl() {
    const url = (S.crawlUrl || "").trim();
    if (!url) {
      K.toast("Enter your store address first.", "warn");
      return;
    }
    S.busy = "crawl";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/cro/snapshot/crawl", {
        method: "POST",
        body: { store_url: url, max_pages: Number(S.crawlPages) || 8 },
      });
      S.snaps = res.snapshots || [];
      S.snapId = (res.snapshot && res.snapshot.snapshot_id) || (S.snaps[0] && S.snaps[0].snapshot_id) || "";
      S.pageKey = "homepage";
      S.ladder = null;
      S.picked = new Set();
      K.toast(`Copied ${res.snapshot?.pages_count || 0} page(s) from your store.`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not copy the store", "err");
    }
    S.busy = "";
    draw();
  }

  async function selectSnapshot(sid, pageKey) {
    S.snapId = sid;
    S.pageKey = pageKey || "homepage";
    S.ladder = null;
    S.picked = new Set();
    draw();
    await loadLadder(false);
    draw();
  }

  function fmtWhen(iso) {
    const d = new Date(iso || "");
    return isNaN(d) ? String(iso || "") : d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  }

  function mirrorCard() {
    const snap = curSnap();

    const urlIn = h("input", { class: "field sm", type: "url", placeholder: "https://yourstore.com", value: S.crawlUrl });
    urlIn.addEventListener("input", () => { S.crawlUrl = urlIn.value; });
    const pagesSel = h("select", { class: "field sm", "aria-label": "How many pages to copy" },
      ["4", "8", "12"].map((n) => h("option", { value: n, selected: S.crawlPages === n || null }, `${n} pages`)));
    pagesSel.addEventListener("change", () => { S.crawlPages = pagesSel.value; });

    const captureRow = h("div", { class: "lpc-mir-bar" },
      h("label", { class: "lpc-fl" }, K.label("Store address", "We copy your home page and a few key pages (collections, products, policies). Scripts on your pages never run here."), urlIn),
      h("label", { class: "lpc-fl" }, h("span", null, "Pages"), pagesSel),
      h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runCrawl },
        S.busy === "crawl" ? "Copying..." : "Copy my store"));

    const snapList = S.snaps.length
      ? h("div", { class: "lpc-snaps", role: "list" }, S.snaps.map((x) => h("button", {
        type: "button",
        role: "listitem",
        class: ["lpc-snap", x.snapshot_id === S.snapId && "active"],
        "aria-pressed": x.snapshot_id === S.snapId ? "true" : "false",
        onclick: () => { if (x.snapshot_id !== S.snapId) selectSnapshot(x.snapshot_id, "homepage"); },
      },
        h("strong", null, noEmDash(x.domain || x.store_url)),
        h("small", { class: "muted" }, `${fmtWhen(x.crawled_at)} \u00b7 ${x.pages_count} page${x.pages_count === 1 ? "" : "s"}`))))
      : h("p", { class: "muted lpc-note" }, "No copy of your store yet. Enter your store address and press Copy my store.");

    if (!snap) {
      return K.card({
        id: "lpc-mirror",
        title: "Store copy and step-by-step changes",
        help: "Copy your live store, pick small changes, and see your page before and after side by side. Then download the changes as a Shopify theme section.",
        span: 12,
        body: h("div", { class: "lpc-mir" }, captureRow, snapList),
      });
    }

    const pageSel = h("select", { class: "field sm", "aria-label": "Page" },
      (snap.pages || []).map((p) => h("option", { value: p.page_key, selected: p.page_key === S.pageKey || null },
        `${noEmDash(p.title || p.page_key).slice(0, 60)} (${p.page_type})`)));
    pageSel.addEventListener("change", () => selectSnapshot(S.snapId, pageSel.value));

    const tok = snap.design_tokens || {};
    const swatches = h("div", { class: "lpc-swatches" },
      ...[...(tok.accent_colors || []).slice(0, 2), ...(tok.backgrounds || []).slice(0, 1), ...(tok.text_colors || []).slice(0, 1)]
        .map((c) => K.tip(h("i", { class: "lpc-sw", style: { background: c } }), `Color found on your site: ${c}`)),
      tok.heading_font ? K.chip(String(tok.heading_font).split(",")[0].replace(/['"]/g, ""), "line") : null);

    const pageRow = h("div", { class: "lpc-mir-bar lpc-mir-bar2" },
      h("label", { class: "lpc-fl" }, h("span", null, "Page to improve"), pageSel),
      swatches,
      h("button", { type: "button", class: S.ladder ? "btn line sm" : "btn primary sm", disabled: !!S.busy, onclick: () => loadLadder(true) },
        S.busy === "ladder" ? "Building..." : (S.ladder ? "Rebuild change plan" : "Build change plan")));

    const body = h("div", { class: "lpc-mir" }, captureRow, snapList, pageRow);
    if (!S.ladder) {
      body.append(h("p", { class: "muted lpc-note" }, "Build the change plan to see up to 10 changes in 3 steps, based on your brand files."));
    } else {
      body.append(ladderAndPreview());
    }
    return K.card({
      id: "lpc-mirror",
      title: "Store copy and step-by-step changes",
      help: "Copy your live store, pick small changes, and see your page before and after side by side. Then download the changes as a Shopify theme section.",
      span: 12,
      body,
    });
  }

  function ladderAndPreview() {
    let afterFrame = null, exportLink = null, countEl = null, timer = 0;
    const stage3Boxes = [];
    const stage3Col = { el: null, lock: null };

    const refresh = () => {
      const open = step3Open();
      stage3Boxes.forEach(({ box, row }) => {
        box.disabled = !open;
        row.classList.toggle("locked", !open);
      });
      if (stage3Col.el) stage3Col.el.classList.toggle("locked", !open);
      if (stage3Col.lock) stage3Col.lock.hidden = open;
      const n = pickedIds().length;
      if (countEl) countEl.textContent = n ? `${n} change${n === 1 ? "" : "s"} picked` : "No changes picked";
      if (exportLink) {
        exportLink.href = exportUrl();
        exportLink.classList.toggle("is-off", !n);
        exportLink.setAttribute("aria-disabled", n ? "false" : "true");
      }
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (afterFrame && afterFrame.getAttribute("src") !== afterUrl()) afterFrame.src = afterUrl();
      }, 250);
    };

    const tweakRow = (t, stageN) => {
      const box = h("input", { type: "checkbox", checked: S.picked.has(t.id) || null, "aria-label": noEmDash(t.title) });
      const row = h("label", { class: "lpc-tw-row" },
        box,
        h("div", { class: "lpc-tw-main" },
          h("div", { class: "lpc-tw-head" },
            h("strong", null, noEmDash(t.title)),
            K.help({
              title: noEmDash(t.title),
              body: [
                `Now: ${noEmDash(t.current_reality)}`,
                `Change: ${noEmDash(t.proposed_change)}`,
                `Why: ${noEmDash(t.rationale)}`,
                t.expected_metric ? `Watch: ${noEmDash(t.expected_metric)}` : "",
              ].filter(Boolean).join(" "),
            })),
          t.new_copy ? h("small", { class: "lpc-tw-copy" }, `"${noEmDash(t.new_copy).replace(/^"+|"+$/g, "")}"`) : null,
          h("small", { class: "muted" }, noEmDash(t.effort))));
      box.addEventListener("change", () => {
        if (box.checked) S.picked.add(t.id); else S.picked.delete(t.id);
        refresh();
      });
      if (stageN === 3) stage3Boxes.push({ box, row });
      return row;
    };

    const cols = STAGES.map((st) => {
      const items = tweaksOf(st.n);
      const lock = st.n === 3 ? h("small", { class: "lpc-lock" }, "Pick one change from step 1 and one from step 2 to open this step.") : null;
      const col = h("section", { class: "lpc-stage" },
        h("div", { class: "lpc-stage-head" }, K.label(st.title, st.tip), h("span", { class: "muted" }, String(items.length))),
        lock,
        ...items.map((t) => tweakRow(t, st.n)));
      if (st.n === 3) { stage3Col.el = col; stage3Col.lock = lock; }
      return col;
    });

    const vpSeg = K.seg([
      { value: "desktop", label: "Desktop" },
      { value: "mobile", label: "Phone" },
    ], S.mirrorVp, (v) => {
      S.mirrorVp = v;
      frames.querySelectorAll("iframe").forEach((f) => f.classList.toggle("mobile", v === "mobile"));
    }, { small: true });

    const mkFrame = (src, title) => h("iframe", {
      class: ["lpc-frame", S.mirrorVp === "mobile" && "mobile"],
      src,
      title,
      // No allow-scripts: the captured page can never run code. Same origin only so the frame loads
      // (a fully empty sandbox is refused by some embedded browsers); the page also carries a no-script CSP.
      sandbox: "allow-same-origin",
      referrerpolicy: "no-referrer",
      loading: "lazy",
    });
    const beforeFrame = mkFrame(beforeUrl(), "Your page now");
    afterFrame = mkFrame(afterUrl(), "Your page with the picked changes");

    countEl = h("span", { class: "muted lpc-count" });
    exportLink = h("a", {
      class: "btn primary sm",
      href: exportUrl(),
      download: `${S.snapId}-${S.pageKey}-shopify-section.zip`,
      onclick: (e) => {
        if (!pickedIds().length) { e.preventDefault(); K.toast("Pick at least one change to download.", "warn"); }
      },
    }, "Download Shopify section (.zip)");

    const frames = h("div", { class: "lpc-frames" },
      h("figure", { class: "lpc-fig" },
        h("figcaption", null, h("strong", null, "Before"), h("a", { class: "btn text sm", href: beforeUrl(), target: "_blank", rel: "noopener" }, "Open \u2197")),
        beforeFrame),
      h("figure", { class: "lpc-fig" },
        h("figcaption", null, h("strong", null, "After"), h("span", { class: "muted" }, "your picked changes")),
        afterFrame));

    const out = h("div", { class: "lpc-mir" },
      h("div", { class: "lpc-stages" }, ...cols),
      h("div", { class: "lpc-mir-bar lpc-mir-tools" },
        countEl,
        h("span", { class: "grow" }),
        vpSeg.el,
        K.tip(exportLink, "A Shopify theme section, its CSS file and a plan file. Add it in Online Store, Themes, Edit code. Nothing on your live store changes until you do that.")),
      frames);
    refresh();
    return out;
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
    K.layout(wrap, "lp-cro", [mirrorCard(), rubricCard(d), heatmapCard(d), movesCard(d), experimentsCard(d)]);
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
    keywords: "cro audit clarity hotjar heatmap scroll depth rage clicks ice ab test experiment store copy mirror snapshot before after shopify liquid section",
  });
})();
