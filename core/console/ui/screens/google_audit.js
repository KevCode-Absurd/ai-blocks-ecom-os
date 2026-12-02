/* Google Ads Feed Titles, RSA Headlines & Margin-Backed Bidding Audit (#google-audit).
   Styles: screens/google_audit.css (prefix gaud-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 11l3 3L20 6"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9"/></svg>';
  const DASH = fmt.num(null);
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  const VERTICALS = [
    { value: "general", label: "General (Type -> Material -> Colour -> Size -> Brand)" },
    { value: "jewelry_accessories", label: "Jewelry & Accessories (Type -> Material -> Colour -> Size -> Brand)" },
    { value: "fashion_apparel", label: "Fashion & Apparel (Brand + Type + Key Feature + Model + Colour/Size)" },
    { value: "electronics", label: "Electronics (Brand + Model Number + Type + Colour)" },
    { value: "seasonal", label: "Seasonal / Gifting (Brand + Attributes + Type)" },
  ];

  const ANGLE_META = [
    { key: "benefit", label: "Benefit" },
    { key: "social_proof", label: "Proof" },
    { key: "offer", label: "Offer" },
    { key: "urgency_cta", label: "CTA" },
    { key: "material_spec", label: "Material/Spec" },
    { key: "keyword_match", label: "Keyword Match" },
    { key: "brand", label: "Brand" },
  ];

  const S = {
    data: null,
    vertical: "general",
    headlinesText: "",
    descriptionsText: "",
    keywordsText: "",
    simAov: 1200,
    simMarginPct: 45,
    simCvrPct: 2.0,
    simSeeded: false,
    busy: "",
    token: 0,
  };
  let ROOT = null;
  let CTX = null;

  async function copyText(text, label = "Title") {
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
      catch (err) { K.toast("Copy failed; select text manually.", "warn"); }
      ta.remove();
    }
  }

  async function reloadState() {
    S.data = await CTX.api("/api/desk/google/audit", { fresh: true });
    if (S.data.title_optimizations && S.data.title_optimizations.vertical) {
      S.vertical = S.data.title_optimizations.vertical;
    }
    const bg = S.data.bidding_guardrails || {};
    if (!S.simSeeded) {
      if (ok(bg.gross_margin_pct)) S.simMarginPct = Number(bg.gross_margin_pct);
      if (ok(bg.max_cpc_cap_estimate) && ok(bg.gross_margin_ratio) && +bg.gross_margin_ratio > 0) {
        S.simAov = Math.round(+bg.max_cpc_cap_estimate / (+bg.gross_margin_ratio * 0.02));
      }
      S.simSeeded = true;
    }
  }

  function openCsvImportModal(defaultKind = "feed") {
    const kindSel = h("select", { class: "field sm" },
      h("option", { value: "feed", selected: defaultKind === "feed" || null }, "Merchant Center Feed (feed.csv)"),
      h("option", { value: "ads_assets", selected: defaultKind === "ads_assets" || null }, "Ads / RSA Assets (ads_assets.csv)"));
    const fileIn = h("input", { class: "field", type: "file", accept: ".csv,.tsv,.txt" });
    const ta = h("textarea", { class: "gaud-ta", placeholder: "Or paste Merchant Feed / Ads Assets CSV rows..." });

    fileIn.addEventListener("change", async () => {
      const f = fileIn.files && fileIn.files[0];
      if (!f) return;
      try { ta.value = await f.text(); } catch (e) { K.toast("Could not read file.", "err"); }
    });

    UI.modal({
      title: "Import Feed or RSA Assets CSV",
      body(el) {
        el.append(h("div", { class: "gaud-modal-form" },
          h("label", { class: "gaud-fl" }, h("span", null, "Report Type"), kindSel),
          h("label", { class: "gaud-fl" }, h("span", null, "Choose CSV File"), fileIn),
          h("label", { class: "gaud-fl" }, h("span", null, "CSV Content (Paste Fallback)"), ta)));
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Import CSV",
          kind: "primary",
          async onClick() {
            let txt = ta.value;
            if (!txt.trim() && fileIn.files && fileIn.files[0]) txt = await fileIn.files[0].text();
            if (!txt.trim()) {
              K.toast("Select or paste CSV content first.", "warn");
              return false;
            }
            try {
              const res = await CTX.api("/api/desk/google/import_csv", {
                method: "POST",
                body: { kind: kindSel.value, csv_text: txt },
              });
              await reloadState();
              K.toast(`Imported ${fmt.num(res.rows || 0)} rows.`, "ok");
              draw();
              return true;
            } catch (e) {
              K.toast(e.message || "CSV import failed.", "err");
              return false;
            }
          },
        },
      ],
    });
  }

  async function runAnalyzeHeadlines({ useImported = false } = {}) {
    const hls = useImported ? [] : S.headlinesText.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
    const descs = useImported ? [] : S.descriptionsText.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
    const kws = S.keywordsText.split(/[\r\n,]+/).map((x) => x.trim()).filter(Boolean);
    const hasImported = Boolean(S.data && S.data.ads_assets_summary && S.data.ads_assets_summary.rows > 0);
    if (!useImported && !hls.length && !descs.length && !hasImported) {
      K.toast("Paste past headlines/descriptions or import ads_assets.csv first.", "warn");
      return;
    }
    S.busy = "headlines";
    draw();
    try {
      const body = {};
      if (hls.length) body.headlines = hls;
      if (descs.length) body.descriptions = descs;
      if (kws.length) body.bidding_keywords = kws;

      const res = await CTX.api("/api/desk/google/audit/headlines", { method: "POST", body });
      await reloadState();
      K.toast(`Headline audit complete: ${res.score}/100 (${res.headlines_count} headlines).`, "ok");
    } catch (e) {
      K.toast(e.message || "Headline audit failed.", "err");
    }
    S.busy = "";
    draw();
  }

  async function runOptimizeTitles() {
    S.busy = "titles";
    draw();
    try {
      const res = await CTX.api("/api/desk/google/audit/optimize_titles", {
        method: "POST",
        body: { vertical: S.vertical },
      });
      await reloadState();
      K.toast(`Optimized ${res.count || 0} catalog title(s) (avg 70-char score ${res.avg_first_70_score}/100).`, "ok");
    } catch (e) {
      K.toast(e.message || "Title optimization failed.", "err");
    }
    S.busy = "";
    draw();
  }

  function upgradeInGoogleCopy(audit) {
    const payload = {
      source: "google_audit",
      score: audit ? audit.score : null,
      missing_angles: audit ? (audit.missing_angles || []) : [],
      over_limit_headlines: audit ? (audit.over_limit_headlines || 0) : 0,
      generic_weak: audit ? (audit.generic_weak || []) : [],
      bidding_keywords: audit ? (audit.bidding_keywords_checked || []) : [],
      recommendations: audit ? (audit.recommendations || []) : [],
      existing_headlines: audit ? (audit.headlines || []).map((x) => x.text) : [],
      saved_at: new Date().toISOString(),
    };
    UI.store.set("aib-google-copy-handoff", JSON.stringify(payload));
    K.toast("Loaded RSA audit gaps into Google Copy Studio.", "ok");
    CTX.go("creative-google");
  }

  function buildTakeaway(d) {
    const bg = d.bidding_guardrails || {};
    const hidden = !!(d.money_hidden || UI.moneyHidden);
    const ha = d.headline_audit;
    const to = d.title_optimizations;
    const ready = d.ready_gates_count || 0;
    const tot = d.total_gates || 5;

    return K.takeaway({
      id: "gaud-takeaway",
      verdict: ready === tot ? "good" : (ready >= 2 ? "attention" : "neutral"),
      status: `${ready}/${tot} scaling gates ready`,
      say: "5-Gate Retail Scaling checklist, RSA copy audit, Merchant 70-char titles & margin-backed tROAS guardrails.",
      numbers: [
        {
          id: "gaud-gates",
          label: "5-Gate Readiness",
          value: `${ready}/${tot}`,
          sub: ready === tot ? "Ready to scale" : "Resolve warn/blocked gates",
        },
        {
          id: "gaud-rsa",
          label: "RSA Audit Score",
          value: ha ? `${ha.score}/100` : DASH,
          sub: ha ? `${ha.headlines_count} headlines · ${ha.keyword_inclusion_pct}% kw match` : "Audit past headlines",
        },
        {
          id: "gaud-titles",
          label: "70-Char Title Score",
          value: to ? `${to.avg_first_70_score}/100` : DASH,
          sub: to ? `${to.count} SKUs (${to.vertical})` : `${d.catalog_count || 0} catalog SKUs`,
        },
        {
          id: "gaud-be",
          label: K.label("Break-Even / tROAS", "Margin-derived break-even ROAS and recommended cold-start tROAS."),
          num: null,
          value: hidden ? undefined : (ok(bg.breakeven_roas) ? fmt.roas(bg.breakeven_roas, { exact: true }) : DASH),
          sub: hidden
            ? undefined
            : (ok(bg.recommended_target_roas) ? `Target ${fmt.roas(bg.recommended_target_roas, { exact: true })}` : "Add COGS / store orders"),
        },
      ],
      tools: [
        h("a", { class: "btn line sm", href: "#google-overview" }, "<- Overview"),
        h("a", { class: "btn line sm", href: "#google-keywords" }, "Keywords ->"),
      ],
    });
  }

  function scrollCard(id) {
    const el = document.querySelector(`[data-card="${id}"]`);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function gateActionNode(g) {
    if (g.id === "feed_health") {
      return [
        h("button", { type: "button", class: "btn line sm", onclick: () => scrollCard("gaud-titles") }, "Optimize Titles"),
        h("button", { type: "button", class: "btn text sm", onclick: () => openCsvImportModal("feed") }, "Import Feed"),
      ];
    }
    if (g.id === "conversion_tracking") {
      return [h("button", { type: "button", class: "btn line sm", onclick: () => CTX.go("google-overview") }, "Check GA4 & Tracking ->")];
    }
    if (g.id === "brand_nonbrand_separation") {
      return [h("button", { type: "button", class: "btn line sm", onclick: () => CTX.go("google-keywords") }, "Manage Brand Negatives ->")];
    }
    if (g.id === "creative_velocity") {
      return [
        h("button", { type: "button", class: "btn line sm", onclick: () => scrollCard("gaud-headlines") }, "Audit Headlines"),
        h("button", { type: "button", class: "btn text sm", onclick: () => upgradeInGoogleCopy(S.data?.headline_audit) }, "Copy Studio ->"),
      ];
    }
    return [h("button", { type: "button", class: "btn line sm", onclick: () => scrollCard("gaud-bidding") }, "Bidding Guardrails")];
  }

  function gatesCard(d) {
    const gates = d.scaling_gates || [];
    const chipFor = (st) => {
      if (st === "pass") return K.chip("Pass", "good");
      if (st === "warn") return K.chip("Warn", "attention");
      return K.chip("Blocked", "bad");
    };

    return K.card({
      id: "gaud-gates-card",
      title: "5-Gate Retail Scaling Readiness",
      span: 12,
      sub: `${d.ready_gates_count || 0} of ${d.total_gates || 5} passed`,
      body: h("div", { class: "gaud-gates" }, gates.map((g) => h("article", { class: ["gaud-gate", `is-${g.status || "fail"}`] },
        h("div", null,
          h("div", { class: "gaud-gate-h" },
            h("span", { class: "gaud-gate-num" }, `Gate ${g.gate}`),
            chipFor(g.status)),
          h("div", { class: "gaud-gate-title", style: { marginTop: "4px" } }, noEmDash(g.title)),
          h("div", { class: "gaud-gate-detail", style: { marginTop: "6px" } }, noEmDash(g.detail))),
        h("div", { class: "gaud-gate-foot" }, ...gateActionNode(g))))),
    });
  }

  function headlinesCard(d) {
    const ads = d.ads_assets_summary || {};
    const audit = d.headline_audit || null;

    const hlTa = h("textarea", {
      class: "gaud-ta",
      placeholder: "Paste Past Headlines (one per line, max 30 chars each)...\nExample:\nLeakproof 500ml Steel Tumbler\n18h Ice Cold Commuter Mug\nFree Shipping Across India",
    });
    hlTa.value = S.headlinesText;
    hlTa.addEventListener("input", () => { S.headlinesText = hlTa.value; });

    const descTa = h("textarea", {
      class: "gaud-ta",
      placeholder: "Paste Descriptions (one per line, max 90 chars each)...",
    });
    descTa.value = S.descriptionsText;
    descTa.addEventListener("input", () => { S.descriptionsText = descTa.value; });

    const kwIn = h("input", {
      class: "field sm",
      type: "text",
      value: S.keywordsText,
      placeholder: "Target bidding keywords (comma-separated, optional)...",
    });
    kwIn.addEventListener("input", () => { S.keywordsText = kwIn.value; });

    const strengths = Object.entries(ads.ad_strength || {}).map(([k, v]) => `${k}: ${v}`).join(", ");
    const importedBanner = ads.rows > 0
      ? h("div", { class: "gaud-rsa-banner" },
        h("div", null,
          h("b", { style: { fontSize: "13px" } }, `Imported RSA Assets Ready (${ads.rows} ad row(s))`),
          h("div", { class: "muted", style: { fontSize: "12px" } }, `${ads.headlines_count || 0} headlines · ${ads.descriptions_count || 0} descriptions${strengths ? ` · Ad Strength (${strengths})` : ""}`)),
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: S.busy === "headlines" || null,
          onclick: () => runAnalyzeHeadlines({ useImported: true }),
        }, S.busy === "headlines" ? "Analyzing..." : "Audit Imported RSA CSV"))
      : null;

    let resultNode = null;
    if (audit) {
      const cov = audit.angle_coverage || {};
      const stat = (lbl, val, sub) => h("div", { class: "gaud-stat" },
        h("span", null, lbl),
        h("b", { class: "num" }, val),
        sub ? h("small", null, sub) : null);

      const allLines = [
        ...(audit.headlines || []).map((x) => ({ ...x, kind: "Headline" })),
        ...(audit.descriptions || []).map((x) => ({ ...x, kind: "Description" })),
      ];

      resultNode = h("div", { class: "gaud-audit-res" },
        h("div", { class: "gaud-audit-stats" },
          stat("Audit Score", `${audit.score}/100`, `${audit.headlines_count} HL · ${audit.descriptions_count} Desc`),
          stat("Keyword Inclusion", `${audit.keyword_inclusion_pct}%`, `${(audit.matched_keywords || []).length} / ${(audit.bidding_keywords_checked || []).length} keywords`),
          stat("Length Violations", String((audit.over_limit_headlines || 0) + (audit.over_limit_descriptions || 0)), `${audit.over_limit_headlines || 0} HL >30 · ${audit.over_limit_descriptions || 0} Desc >90`),
          stat("Duplicates / Weak", `${(audit.duplicates || []).length} / ${(audit.generic_weak || []).length}`, "Jaccard >75% / generic")),
        h("div", { class: "gaud-angles" },
          h("span", { class: "muted", style: { fontSize: "12px", fontWeight: "500" } }, "Angle Coverage:"),
          ...ANGLE_META.map((a) => {
            const cnt = Number(cov[a.key] || 0);
            return K.chip(`${a.label}${cnt > 0 ? ` (${cnt})` : " (Missing)"}`, cnt > 0 ? "good" : "neutral");
          })),
        (audit.duplicates && audit.duplicates.length)
          ? h("div", { class: "gaud-note" },
            h("strong", null, "Near-Duplicate Headlines: "),
            audit.duplicates.map((dp) => `"${noEmDash(dp.a)}" vs "${noEmDash(dp.b)}" (${Math.round((dp.jaccard || 0) * 100)}% overlap)`).join(" | "))
          : null,
        (audit.recommendations && audit.recommendations.length)
          ? h("ul", { class: "gaud-recs" }, audit.recommendations.map((rec) => h("li", null, noEmDash(rec))))
          : null,
        allLines.length
          ? h("div", { class: "gaud-tw" },
            h("table", { class: "led gaud-tbl" },
              h("thead", null, h("tr", null,
                h("th", null, "Type"),
                h("th", null, "Asset Copy"),
                h("th", { class: "n" }, "Chars"),
                h("th", null, "Detected Angles"),
                h("th", null, "Status"))),
              h("tbody", null, allLines.map((row) => h("tr", null,
                h("td", null, K.chip(row.kind, "neutral")),
                h("td", null, noEmDash(row.text)),
                h("td", { class: "n num" }, K.chip(`${row.char_count}/${row.limit}`, row.over_limit ? "bad" : "good")),
                h("td", null, h("div", { style: { display: "flex", gap: "4px", flexWrap: "wrap" } },
                  (row.angles && row.angles.length)
                    ? row.angles.map((an) => K.chip(an, "line"))
                    : K.chip("No clear angle", "neutral"))),
                h("td", null, row.over_limit
                  ? K.chip(`+${row.excess_chars} over limit`, "bad")
                  : (row.is_generic_weak ? K.chip("Generic / Weak", "attention") : K.chip("OK", "good"))))))))
          : null);
    }

    return K.card({
      id: "gaud-headlines",
      title: "Past Headlines & RSA Analyzer",
      span: 12,
      sub: "Checks 30/90 char limits, angle diversity, duplicates & keyword fit",
      tools: [
        h("button", { type: "button", class: "btn line sm", onclick: () => openCsvImportModal("ads_assets") }, "Import RSA CSV"),
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: S.busy === "headlines" || null,
          onclick: () => runAnalyzeHeadlines({ useImported: false }),
        }, S.busy === "headlines" ? "Analyzing..." : "Analyze Headlines"),
        h("button", {
          type: "button",
          class: "btn line sm",
          onclick: () => upgradeInGoogleCopy(audit),
        }, "Upgrade in Google Copy Studio ->"),
      ],
      body: h("div", null,
        importedBanner,
        h("div", { class: "gaud-rsa-grid" },
          h("label", { class: "gaud-fl" }, h("span", null, "Past Headlines (one per line, <=30 chars)"), hlTa),
          h("label", { class: "gaud-fl" }, h("span", null, "Past Descriptions (one per line, <=90 chars)"), descTa)),
        h("label", { class: "gaud-fl", style: { marginTop: "10px" } }, h("span", null, "Target Bidding Keywords"), kwIn),
        resultNode),
    });
  }

  function renderHighlightedTitle(title) {
    const clean = noEmDash(title || "");
    const first70 = clean.slice(0, 70);
    const rest = clean.slice(70);
    return h("span", null,
      h("span", { class: "gaud-zone70", title: "First 70 characters: primary Google Shopping matching zone" }, first70),
      rest ? h("span", { class: "gaud-zone-mark" }, "70c") : null,
      rest ? h("span", { class: "gaud-zone-rest" }, rest) : null);
  }

  function titleOptimizerCard(d) {
    const to = d.title_optimizations || null;
    const items = (to && Array.isArray(to.items) && to.items.length) ? to.items : null;
    const catItems = d.catalog_items || [];

    const vertSel = h("select", { class: "field sm", "aria-label": "Title optimization vertical" },
      VERTICALS.map((v) => h("option", { value: v.value, selected: S.vertical === v.value || null }, v.label)));
    vertSel.addEventListener("change", () => { S.vertical = vertSel.value; });

    let bodyNode;
    if (items) {
      bodyNode = h("div", null,
        h("div", { class: "gaud-note" },
          `Highlighted segment shows the critical first 70-character Google Shopping matching zone. Average 70-char density score: ${to.avg_first_70_score}/100 across ${to.count} SKU(s).`),
        h("div", { class: "gaud-tw" },
          h("table", { class: "led gaud-tbl" },
            h("thead", null, h("tr", null,
              h("th", null, "SKU"),
              h("th", null, "Original Title"),
              h("th", null, "Optimized Title (First 70-Char Matching Zone Highlighted)"),
              h("th", { class: "n" }, "Chars"),
              h("th", { class: "n" }, "70c Score"),
              h("th", null, "Copy"))),
            h("tbody", null, items.map((it) => h("tr", null,
              h("td", null, h("b", null, noEmDash(it.id || "-")), h("div", { class: "muted", style: { fontSize: "11px" } }, noEmDash(it.source || "catalog"))),
              h("td", null, noEmDash(it.original_title || "")),
              h("td", null, renderHighlightedTitle(it.optimized_title)),
              h("td", { class: "n num" }, K.chip(`${it.char_count}/150`, it.char_count <= 150 ? "good" : "bad")),
              h("td", { class: "n num" }, `${it.first_70_score}/100`),
              h("td", null, h("button", {
                type: "button",
                class: "btn line sm",
                onclick: () => copyText(it.optimized_title, "Optimized title"),
              }, "Copy"))))))));
    } else if (catItems.length) {
      bodyNode = h("div", null,
        h("div", { class: "gaud-note" },
          `Loaded ${catItems.length} catalog item(s) (${d.has_feed ? "Merchant Feed + Brand Brain" : "Brand Brain catalog"}). Pick your vertical and click Optimize Catalog Titles to front-load the 70-character matching zone.`),
        h("div", { class: "gaud-tw" },
          h("table", { class: "led gaud-tbl" },
            h("thead", null, h("tr", null,
              h("th", null, "SKU"),
              h("th", null, "Current Title"),
              h("th", null, "Source"),
              h("th", { class: "n" }, "Chars"))),
            h("tbody", null, catItems.slice(0, 12).map((it) => h("tr", null,
              h("td", null, h("b", null, noEmDash(it.id || "-"))),
              h("td", null, noEmDash(it.title || "")),
              h("td", null, K.chip(it.source === "feed_csv" ? "Feed CSV" : "Brand Brain", "neutral")),
              h("td", { class: "n num" }, String((it.title || "").length))))))));
    } else {
      bodyNode = K.emptyState(null, {
        art: "box",
        title: "No catalog or Merchant Feed SKUs found yet",
        hint: "Import Merchant Center feed.csv or populate Brand Brain products to optimize 70-char Shopping titles.",
        action: { label: "Import Feed CSV", onClick: () => openCsvImportModal("feed") },
      });
    }

    return K.card({
      id: "gaud-titles",
      title: "Merchant Center 70-Char Product Title Optimizer",
      span: 12,
      sub: `${d.catalog_count || 0} SKU(s)`,
      tools: [
        vertSel,
        h("button", { type: "button", class: "btn line sm", onclick: () => openCsvImportModal("feed") }, "Import Feed CSV"),
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: S.busy === "titles" || !catItems.length || null,
          onclick: runOptimizeTitles,
        }, S.busy === "titles" ? "Optimizing..." : "Optimize Catalog Titles"),
      ],
      body: bodyNode,
    });
  }

  function biddingGuardrailsCard(d) {
    const bg = d.bidding_guardrails || {};
    const hidden = !!(d.money_hidden || UI.moneyHidden);
    const drift = bg.aug_2026_troas_drift_warning || {};

    const stat = (lbl, val, sub) => h("div", { class: "gaud-stat" },
      h("span", null, lbl),
      h("b", { class: "num" }, val),
      sub ? h("small", null, sub) : null);

    let metricsSection;
    if (hidden) {
      metricsSection = h("div", null,
        h("div", { class: "gaud-bid-grid" },
          stat("Store Gross Margin", "Hidden by the owner", "Costs are private"),
          stat("Break-Even ROAS", "Hidden by the owner", "Costs are private"),
          stat("Cold-Start tROAS", "Hidden by the owner", "Costs are private"),
          stat("Actual Google ROAS", ok(bg.actual_roas) ? fmt.roas(bg.actual_roas, { exact: true }) : DASH, "Imported/synced Google Ads"),
          stat("Monthly Conversions", ok(bg.monthly_conversions) ? fmt.num(bg.monthly_conversions) : DASH, "Normalized 30d run rate")),
        h("div", { class: "gaud-note" }, noEmDash(bg.rationale || "Margin-backed tROAS guardrails are hidden because costs and profit are private.")));
    } else {
      const aovIn = h("input", { class: "field sm num", type: "number", min: "1", value: String(S.simAov) });
      const gmIn = h("input", { class: "field sm num", type: "number", min: "1", max: "95", step: "0.5", value: String(S.simMarginPct) });
      const cvrIn = h("input", { class: "field sm num", type: "number", min: "0.1", max: "25", step: "0.1", value: String(S.simCvrPct) });
      const capOut = h("div", { class: "gaud-stat" });

      const paintCap = () => {
        const capVal = (Number(S.simAov) || 0) * ((Number(S.simMarginPct) || 0) / 100) * ((Number(S.simCvrPct) || 0) / 100);
        capOut.replaceChildren(
          h("span", null, "Calculated Max CPC Cap"),
          h("b", { class: "num" }, capVal > 0 ? fmt.inr(capVal) : DASH),
          h("small", null, "AOV x Gross Margin x Expected CVR"));
      };
      aovIn.addEventListener("input", () => { S.simAov = Number(aovIn.value) || 0; paintCap(); });
      gmIn.addEventListener("input", () => { S.simMarginPct = Number(gmIn.value) || 0; paintCap(); });
      cvrIn.addEventListener("input", () => { S.simCvrPct = Number(cvrIn.value) || 0; paintCap(); });
      paintCap();

      metricsSection = h("div", null,
        h("div", { class: "gaud-bid-grid" },
          stat("Store Gross Margin", ok(bg.gross_margin_pct) ? `${bg.gross_margin_pct}%` : DASH, noEmDash(bg.gross_margin_source || "unavailable")),
          stat("Break-Even ROAS", ok(bg.breakeven_roas) ? fmt.roas(bg.breakeven_roas, { exact: true }) : DASH, "1 / gross margin"),
          stat("Cold-Start tROAS (15% room)", ok(bg.cold_start_target_roas) ? fmt.roas(bg.cold_start_target_roas, { exact: true }) : DASH, "Floor once >=15 conv/mo"),
          stat("Recommended tROAS", ok(bg.recommended_target_roas) ? fmt.roas(bg.recommended_target_roas, { exact: true }) : DASH, ok(bg.actual_roas) ? `Actual ${fmt.roas(bg.actual_roas, { exact: true })}` : "10-15% headroom"),
          stat("Portfolio Max CPC Cap", ok(bg.max_cpc_cap_estimate) ? fmt.inr(bg.max_cpc_cap_estimate) : DASH, "At 2% CVR & store AOV"),
          stat("Monthly Conversions", ok(bg.monthly_conversions) ? fmt.num(bg.monthly_conversions) : DASH, (bg.monthly_conversions || 0) >= 50 ? "Mature tROAS volume" : "Target 50+/mo for tight tROAS")),
        h("div", { class: "gaud-note" },
          h("div", null, noEmDash(bg.rationale || "")),
          bg.max_cpc_cap_guidance ? h("div", { class: "muted", style: { marginTop: "4px" } }, noEmDash(bg.max_cpc_cap_guidance)) : null),
        h("div", { class: "gaud-cpc-calc" },
          h("label", { class: "gaud-fl" }, h("span", null, "Portfolio Helper: Target AOV"), aovIn),
          h("label", { class: "gaud-fl" }, h("span", null, "Gross Margin %"), gmIn),
          h("label", { class: "gaud-fl" }, h("span", null, "Expected CVR %"), cvrIn),
          capOut));
    }

    const driftBox = h("div", { class: ["gaud-drift", drift.active && "is-active"] },
      h("div", { class: "gaud-drift-h" },
        h("b", null, noEmDash(drift.title || "August 2026 Budget-Limited tROAS Drift Guardrail")),
        K.chip(drift.active ? "Drift Risk Active" : "Guardrail", drift.active ? "attention" : "neutral")),
      h("p", null, noEmDash(drift.detail || "Keep daily budget >= 2x target CPA / avg conversion value and leave 10-15% tROAS headroom below actual ROAS.")));

    return K.card({
      id: "gaud-bidding",
      title: "Margin-Backed Bidding & tROAS Guardrails",
      span: 12,
      sub: "Margin floor + Portfolio Max CPC cap + Aug 2026 drift rule",
      body: h("div", null, metricsSection, driftBox),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    ROOT.replaceChildren();
    ROOT.classList.add("gaud");
    ROOT.append(buildTakeaway(d));
    K.layout(ROOT, "google-audit", [
      gatesCard(d),
      headlinesCard(d),
      titleOptimizerCard(d),
      biddingGuardrailsCard(d),
    ]);
  }

  async function render(el, ctx) {
    ROOT = el;
    CTX = ctx;
    const my = ++S.token;
    K.pageInfo("5-Gate Retail Scaling Readiness, Past Headlines & RSA analyzer, 70-char Shopping Title Optimizer, and margin-backed tROAS guardrails.");
    K.skeleton(el, "dashboard");
    try {
      await reloadState();
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, {
        art: "plug",
        title: "Could not load Feed & Bidding Audit",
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
    id: "google-audit",
    label: "Feed & Bidding",
    icon: ICON,
    render,
    keywords: "google merchant feed titles headlines rsa bidding troas 5 gate",
    about: "5-Gate Retail Scaling Readiness checklist, RSA past headline analyzer, Merchant Center 70-char product title optimizer, and margin-backed tROAS guardrails.",
  });
})();
