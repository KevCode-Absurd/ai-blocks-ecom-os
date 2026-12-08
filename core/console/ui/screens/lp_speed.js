/* Site Speed, Dead App Bloat & Codebase Optimizer (#lp-speed).
   Styles: screens/lp_speed.css (prefix lps-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 14l4-4"/><path d="M4.5 16.5a9 9 0 1 1 15 0"/><path d="M6.5 16.5h11"/></svg>';
  const ABOUT = {
    title: "Site Speed & Codebase Optimizer",
    body: "Benchmark PageSpeed Insights v5 / GTmetrix / Lighthouse JSON Core Web Vitals, uncover leftover Shopify app scripts and PNG/JPG WebP savings, and safely optimize a local theme directory with automated unit/regression tests and 1-click rollback.",
  };

  const S = {
    data: null,
    token: 0,
    url: "",
    strategy: "mobile",
    includeGtmetrix: false,
    importSrc: "lighthouse",
    importRaw: "",
    targetDir: "",
    selectedPatches: new Set(),
    previewRes: null,
    busy: "",
  };
  let ROOT = null, CTX = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  async function reloadState() {
    S.data = await CTX.api("/api/desk/lp/speed/state", { fresh: true });
    if (!S.url) S.url = (S.data.latest_benchmark && S.data.latest_benchmark.url) || S.data.store_url || "";
    if (!S.targetDir && S.data.latest_scan && S.data.latest_scan.target_dir) {
      S.targetDir = S.data.latest_scan.target_dir;
    }
    if (S.data.latest_scan && !S.selectedPatches.size) {
      for (const p of S.data.latest_scan.patches || []) S.selectedPatches.add(p.patch_id);
    }
  }

  async function runBenchmark() {
    if (!S.url.trim()) {
      K.toast("Enter a storefront URL first.", "warn");
      return;
    }
    S.busy = "bench";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/speed/benchmark", {
        method: "POST",
        body: { url: S.url.trim(), strategy: S.strategy, include_gtmetrix: !!S.includeGtmetrix },
      });
      await reloadState();
      const b = res.benchmark || {};
      const msg = b.performance_score != null
        ? `Speed Score ${b.performance_score}/100 · ${b.bloat?.third_party_app_count || 0} app scripts detected.`
        : `HTML bloat scan finished (${b.bloat?.third_party_app_count || 0} scripts, ${b.bloat?.non_webp_count || 0} non-WebP images).`;
      K.toast(msg, b.psi_status === "error" ? "warn" : "ok");
    } catch (e) {
      K.toast(e.message || "Speed benchmark failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function runImportJson() {
    if (!S.importRaw.trim()) {
      K.toast("Paste or upload Lighthouse / GTmetrix JSON first.", "warn");
      return;
    }
    S.busy = "imp";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/speed/import", {
        method: "POST",
        body: { payload: S.importRaw.trim(), source: S.importSrc },
      });
      await reloadState();
      K.toast(`Imported ${res.benchmark?.source || "benchmark"} (Score ${res.benchmark?.performance_score ?? "-"}).`, "ok");
    } catch (e) {
      K.toast(e.message || "JSON import failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function runScanCodebase() {
    if (!S.targetDir.trim()) {
      K.toast("Enter a local storefront/theme directory path.", "warn");
      return;
    }
    S.busy = "scan";
    S.previewRes = null;
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/speed/scan_codebase", {
        method: "POST",
        body: { target_dir: S.targetDir.trim() },
      });
      S.selectedPatches.clear();
      for (const p of res.patches || []) S.selectedPatches.add(p.patch_id);
      await reloadState();
      K.toast(`Scanned ${res.files_scanned || 0} file(s): ${res.summary?.patch_count || 0} safe patch(es) (~${res.summary?.estimated_kb_saved || 0} KB saved).`, "ok");
    } catch (e) {
      K.toast(e.message || "Codebase scan failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function runOptimize(applyFlag) {
    if (!S.targetDir.trim()) {
      K.toast("Enter a local project folder path first.", "warn");
      return;
    }
    S.busy = applyFlag ? "apply" : "preview";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/speed/optimize_codebase", {
        method: "POST",
        body: {
          target_dir: S.targetDir.trim(),
          apply: !!applyFlag,
          patch_ids: [...S.selectedPatches],
        },
      });
      S.previewRes = res;
      await reloadState();
      if (applyFlag) {
        K.toast(res.applied ? `Applied ${res.patches_count} patch(es) with .ecomos_bak backup (${res.run_id}).` : (res.error || "Apply blocked by regression tests."), res.applied ? "ok" : "err");
      } else {
        K.toast(`Dry-run regression suite: ${res.regression?.passed ? "PASSED" : "FAILED"}.`, res.regression?.passed ? "ok" : "err");
      }
    } catch (e) {
      K.toast(e.message || "Optimization failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function runRollback(runId) {
    S.busy = "rollback";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/speed/rollback", {
        method: "POST",
        body: { run_id: runId || "" },
      });
      S.previewRes = null;
      await reloadState();
      K.toast(`Rolled back ${(res.restored_files || []).length} file(s) from backup (${res.run_id}).`, "ok");
    } catch (e) {
      K.toast(e.message || "Rollback failed", "err");
    }
    S.busy = "";
    draw();
  }

  function headerTakeaway(d) {
    const b = d.latest_benchmark;
    const bl = (b && b.bloat) || {};
    const score = b && b.performance_score != null ? b.performance_score : null;
    return K.takeaway({
      verdict: score == null ? "neutral" : (score >= 80 ? "good" : (score >= 50 ? "attention" : "bad")),
      status: b ? `${b.strategy || "mobile"} · ${b.source || "scan"}` : "Ready to benchmark",
      say: b && b.psi_error ? b.psi_error : "Measure Core Web Vitals, third-party app bloat, and safely optimize local theme code.",
      numbers: [
        { id: "lps-score", label: "Perf Score", value: score != null ? `${score}/100` : "-", sub: b ? (b.psi_status || "-") : "PageSpeed / Import" },
        { id: "lps-lcp", label: "LCP", value: b && b.lcp_ms != null ? `${(b.lcp_ms / 1000).toFixed(2)}s` : "-", sub: "Target < 2.5s" },
        { id: "lps-apps", label: "App Scripts", num: Number(bl.third_party_app_count || 0), fmt: fmt.num, sub: `${bl.leftover_app_count || 0} likely leftover` },
        { id: "lps-sav", label: "Est. Savings", value: bl.estimated_total_savings_kb ? `${bl.estimated_total_savings_kb} KB` : "-", sub: `${bl.non_webp_count || 0} non-WebP imgs` },
      ],
    });
  }

  function benchmarkCard(d) {
    const urlIn = h("input", { class: "field sm", type: "url", placeholder: "https://yourbrand.com", value: S.url });
    urlIn.addEventListener("input", () => { S.url = urlIn.value; });

    const stratSeg = K.seg([
      { value: "mobile", label: "Mobile" },
      { value: "desktop", label: "Desktop" },
    ], S.strategy, (v) => { S.strategy = v; }, { small: true });

    const gtChk = h("input", { type: "checkbox", checked: !!S.includeGtmetrix });
    gtChk.addEventListener("change", () => { S.includeGtmetrix = !!gtChk.checked; });

    const b = d.latest_benchmark;
    const vitals = b ? h("div", { class: "lps-cwv-grid", style: { marginTop: "12px" } },
      [
        ["Performance", b.performance_score != null ? `${b.performance_score}/100` : "Unmeasured"],
        ["LCP", b.lcp_ms != null ? `${(b.lcp_ms / 1000).toFixed(2)}s` : "Unmeasured"],
        ["INP", b.inp_ms != null ? `${Math.round(b.inp_ms)}ms` : "Unmeasured"],
        ["CLS", b.cls != null ? String(b.cls) : "Unmeasured"],
        ["FCP", b.fcp_ms != null ? `${(b.fcp_ms / 1000).toFixed(2)}s` : "Unmeasured"],
        ["TTFB", b.ttfb_ms != null ? `${Math.round(b.ttfb_ms)}ms` : "Unmeasured"],
      ].map(([lbl, val]) => h("div", { class: "lps-cwv" }, h("small", null, lbl), h("strong", { class: "num" }, val)))) : null;

    // Import collapsible box
    const srcSel = h("select", { class: "field sm" },
      [{ v: "lighthouse", l: "Lighthouse JSON" }, { v: "gtmetrix", l: "GTmetrix JSON" }].map((x) => h("option", { value: x.v, selected: S.importSrc === x.v || null }, x.l)));
    srcSel.addEventListener("change", () => { S.importSrc = srcSel.value; });

    const impFile = h("input", { type: "file", accept: ".json", style: { display: "none" } });
    impFile.addEventListener("change", () => {
      const f = impFile.files && impFile.files[0];
      if (!f) return;
      const fr = new FileReader();
      fr.onload = () => { S.importRaw = String(fr.result || ""); draw(); };
      fr.readAsText(f);
    });

    const impTa = h("textarea", { class: "lps-ta", placeholder: "Paste Lighthouse JSON or GTmetrix summary JSON..." });
    impTa.value = S.importRaw;
    impTa.addEventListener("input", () => { S.importRaw = impTa.value; });

    const impDet = h("details", { style: { marginTop: "12px" } },
      h("summary", { style: { cursor: "pointer", fontSize: "12.5px", fontWeight: "600", color: "var(--muted)" } }, "Or Import Offline Lighthouse / GTmetrix JSON"),
      h("div", { style: { display: "grid", gap: "8px", marginTop: "8px" } },
        h("div", { style: { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" } },
          srcSel, impFile,
          h("button", { type: "button", class: "btn line sm", onclick: () => impFile.click() }, "Upload JSON"),
          h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runImportJson },
            S.busy === "imp" ? "Importing..." : "Import JSON")),
        impTa));

    return K.card({
      id: "lps-bench",
      title: "PageSpeed Insights, GTmetrix & Core Web Vitals",
      span: 12,
      body: h("div", null,
        h("div", { class: "lps-bar" },
          h("label", { class: "lps-fl" }, h("span", null, "Storefront / LP URL"), urlIn),
          stratSeg.el,
          h("label", { style: { display: "inline-flex", alignItems: "center", gap: "6px", fontSize: "12px", color: "var(--muted)", cursor: "pointer" } },
            gtChk, h("span", null, "Include GTmetrix")),
          h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runBenchmark },
            S.busy === "bench" ? "Running..." : "Run Speed Benchmark")),
        b && b.psi_error ? h("p", { style: { marginTop: "8px", fontSize: "12px", color: "var(--warn)" } }, `API Notice: ${noEmDash(b.psi_error)}`) : null,
        vitals,
        impDet),
    });
  }

  function bloatCard(d) {
    const b = d.latest_benchmark;
    const bl = (b && b.bloat) || {};
    const apps = bl.third_party_apps || [];
    const imgs = bl.non_webp_images || [];

    const appRows = apps.map((a) => h("tr", null,
      h("td", null, h("strong", null, noEmDash(a.app_name)), h("div", { class: "muted", style: { fontSize: "11px" } }, noEmDash(a.source))),
      h("td", null, K.chip(a.likely_leftover ? "Likely Leftover" : a.category, a.likely_leftover ? "bad" : "neutral")),
      h("td", null, a.shopify_script_tag_match ? K.chip("ScriptTag Match", "attention") : h("span", { class: "muted" }, "HTML Scan")),
      h("td", { class: "n num" }, `~${a.estimated_kb} KB`)));

    const imgRows = imgs.slice(0, 12).map((im) => h("tr", null,
      h("td", null, noEmDash(im.src)),
      h("td", null, K.chip(im.ext.toUpperCase() + " -> WebP", "attention")),
      h("td", null, `${im.estimated_orig_kb} KB -> ${im.estimated_webp_kb} KB`),
      h("td", { class: "n num" }, `-${im.estimated_saved_kb} KB`)));

    return K.card({
      id: "lps-bloat",
      title: `Dead-App Scripts & Image / Video WebP Savings (${apps.length} scripts, ${imgs.length} images)`,
      span: 12,
      body: (apps.length || imgs.length)
        ? h("div", { class: "lps-tw" },
          h("table", { class: "t" },
            h("thead", null, h("tr", null, h("th", null, "Detected Asset / Script"), h("th", null, "Status"), h("th", null, "Evidence / Size"), h("th", { class: "n" }, "Est. Savings"))),
            h("tbody", null, ...appRows, ...imgRows)))
        : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "Run a Speed Benchmark above to inspect live third-party scripts, Shopify ScriptTags, non-WebP images, and video preloads."),
    });
  }

  function codebaseCard(d) {
    const dirIn = h("input", { class: "field sm", type: "text", placeholder: "C:\\path\\to\\local-shopify-theme", value: S.targetDir });
    dirIn.addEventListener("input", () => { S.targetDir = dirIn.value; });

    const scan = d.latest_scan;
    const patches = (scan && scan.patches) || [];
    const prev = S.previewRes;
    const runs = d.optimization_runs || [];

    const patchTbl = patches.length ? h("div", { class: "lps-tw", style: { marginTop: "10px" } },
      h("table", { class: "t" },
        h("thead", null, h("tr", null, h("th", null, "Pick"), h("th", null, "File & Line"), h("th", null, "Optimization"), h("th", { class: "n" }, "Est. Saved"))),
        h("tbody", null, patches.map((p) => {
          const chk = h("input", { type: "checkbox", checked: S.selectedPatches.has(p.patch_id) });
          chk.addEventListener("change", () => {
            if (chk.checked) S.selectedPatches.add(p.patch_id);
            else S.selectedPatches.delete(p.patch_id);
          });
          return h("tr", null,
            h("td", null, chk),
            h("td", null, h("strong", null, noEmDash(p.file)), h("small", { class: "muted", style: { display: "block" } }, `Line ${p.line_start}`)),
            h("td", null, noEmDash(p.title), h("div", { class: "muted", style: { fontSize: "11px" } }, noEmDash(p.after_snippet).slice(0, 80))),
            h("td", { class: "n num" }, `${(p.estimated_bytes_saved / 1024).toFixed(1)} KB`));
        })))) : null;

    const regBlock = prev && prev.regression ? h("div", { style: { marginTop: "12px" } },
      h("div", { style: { display: "flex", alignItems: "center", gap: "8px", marginBottom: "6px" } },
        h("strong", { style: { fontSize: "13px" } }, "Automated Regression Suite"),
        K.chip(prev.regression.passed ? "ALL CHECKS PASSED" : "BLOCKED / FAILED", prev.regression.passed ? "good" : "bad")),
      h("div", { class: "lps-reg-list" }, (prev.regression.checks || []).map((c) => h("div", { class: "lps-reg-row" },
        h("div", null, h("strong", null, noEmDash(c.label)), h("div", { class: "muted", style: { fontSize: "11.5px" } }, noEmDash(c.detail))),
        K.chip(c.passed ? "Pass" : "Fail", c.passed ? "good" : "bad")))),
      (prev.diffs || []).map((df) => h("details", { style: { marginTop: "6px" } },
        h("summary", { style: { cursor: "pointer", fontSize: "12px", fontWeight: "600" } }, `Unified Diff: ${df.file} (${df.orig_bytes}B -> ${df.new_bytes}B)`),
        h("pre", { class: "lps-pre", style: { marginTop: "6px" } }, noEmDash(df.unified_diff))))) : null;

    const activeRun = runs.find((r) => !r.rolled_back);
    const runsBlock = runs.length ? h("div", { style: { marginTop: "12px", display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap", padding: "10px 12px", border: "1px solid var(--line)", borderRadius: "var(--r-md)" } },
      h("div", { style: { fontSize: "12.5px" } },
        activeRun
          ? `Latest backup ready: ${activeRun.run_id} (${(activeRun.files || []).length} files saved in .ecomos_bak)`
          : `Last run (${runs[0].run_id}) rolled back cleanly.`),
      activeRun ? h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: () => runRollback(activeRun.run_id) },
        S.busy === "rollback" ? "Rolling back..." : "1-Click Rollback") : null) : null;

    return K.card({
      id: "lps-codebase",
      title: "Regression-Tested Local Codebase Optimizer (Dry-Run Default + .bak Rollback)",
      span: 12,
      body: h("div", null,
        h("div", { class: "lps-bar" },
          h("label", { class: "lps-fl" }, h("span", null, "Local Theme / Storefront Project Directory"), dirIn),
          h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runScanCodebase },
            S.busy === "scan" ? "Scanning..." : "Scan Local Theme"),
          h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || !patches.length, onclick: () => runOptimize(false) },
            S.busy === "preview" ? "Testing..." : "Preview Diff & Run Tests"),
          h("button", {
            type: "button",
            class: "btn primary sm",
            disabled: !!S.busy || !patches.length || (prev && prev.regression && !prev.regression.passed),
            onclick: () => runOptimize(true),
          }, S.busy === "apply" ? "Applying..." : "Apply Safe Patches")),
        patchTbl,
        regBlock,
        runsBlock),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const wrap = h("div", { class: "lps-wrap" }, headerTakeaway(d));
    K.layout(wrap, "lp-speed", [benchmarkCard(d), bloatCard(d), codebaseCard(d)]);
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
        title: "Could not load Site Speed Desk",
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
    id: "lp-speed",
    label: "Site Speed",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "site speed pagespeed lighthouse gtmetrix cwv lcp inp cls webp codebase optimizer rollback",
  });
})();
