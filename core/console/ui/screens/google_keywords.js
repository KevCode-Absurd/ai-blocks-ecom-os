/* Google Ads Keywords, 4-Tier Intent, Negative Workbench & Objection Mining (#google-keywords).
   Styles: screens/google_keywords.css (prefix gkw-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M7 12h10M10 18h4"/></svg>';
  const DASH = fmt.num(null);
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  const TIERS = [
    { id: "all", label: "All" },
    { id: "tier1_transactional", label: "Tier 1 Transactional" },
    { id: "tier2_comparison", label: "Tier 2 Comparison" },
    { id: "tier3_problem_aware", label: "Tier 3 Problem-Aware" },
    { id: "tier4_competitor", label: "Tier 4 Competitor" },
    { id: "brand_defense", label: "Brand Defense" },
    { id: "irrelevant_waste", label: "Irrelevant / Waste" },
  ];

  const TIER_SHORT = {
    tier1_transactional: "Tier 1 Transactional",
    tier2_comparison: "Tier 2 Comparison",
    tier3_problem_aware: "Tier 3 Problem-Aware",
    tier4_competitor: "Tier 4 Competitor",
    brand_defense: "Brand Defense",
    irrelevant_waste: "Irrelevant / Waste",
  };

  const SCOPE_OPTIONS = ["All", "PMax", "Non-Brand Search", "Shopping"];

  const S = {
    data: null,
    catalogItems: [],
    product: "",
    focus: "",
    sourceTab: "",
    accountView: "search_terms",
    tierFilter: "all",
    search: "",
    negatives: [],
    negDirty: false,
    newTerm: "",
    newMatch: "phrase",
    newScope: "All",
    newReason: "",
    busy: "",
    token: 0,
  };
  let ROOT = null;
  let CTX = null;

  function formatNegToken(term, matchType) {
    const t = noEmDash(term || "").trim();
    if (!t) return "";
    if (matchType === "exact") return `[${t}]`;
    if (matchType === "phrase") return `"${t}"`;
    return t;
  }

  function tierChip(tier) {
    const lbl = TIER_SHORT[tier] || tier || "Unknown";
    if (tier === "tier1_transactional") return K.chip(lbl, "good");
    if (tier === "irrelevant_waste") return K.chip(lbl, "bad");
    if (tier === "tier2_comparison" || tier === "tier4_competitor") return K.chip(lbl, "attention");
    return K.chip(lbl, "neutral");
  }

  function cloneNegatives(items) {
    return (items || []).map((x) => ({
      term: noEmDash(x.term || ""),
      match_type: ["exact", "phrase", "broad"].includes(String(x.match_type || "").toLowerCase()) ? String(x.match_type).toLowerCase() : "phrase",
      campaign_scope: noEmDash(x.campaign_scope || "All") || "All",
      reason: noEmDash(x.reason || "Excluded negative keyword"),
      approved: x.approved !== false,
    }));
  }

  function hasNegativeInList(term, matchType) {
    const t = String(term || "").trim().toLowerCase();
    const m = String(matchType || "phrase").trim().toLowerCase();
    return S.negatives.some((n) => n.term.trim().toLowerCase() === t && n.match_type.toLowerCase() === m);
  }

  function stageNegativeItem(item) {
    const cleanTerm = noEmDash(item.term || "").trim();
    const mType = ["exact", "phrase", "broad"].includes(String(item.match_type || "").toLowerCase()) ? String(item.match_type).toLowerCase() : "phrase";
    if (!cleanTerm) return false;
    if (hasNegativeInList(cleanTerm, mType)) return false;
    S.negatives.unshift({
      term: cleanTerm,
      match_type: mType,
      campaign_scope: noEmDash(item.campaign_scope || "All") || "All",
      reason: noEmDash(item.reason || "Excluded negative keyword"),
      approved: item.approved !== false,
    });
    S.negDirty = true;
    return true;
  }

  async function reloadState({ syncNegatives = true } = {}) {
    const [kw, au] = await Promise.all([
      CTX.api("/api/desk/google/keywords", { fresh: true }),
      CTX.api("/api/desk/google/audit").catch(() => null),
    ]);
    S.data = kw;
    S.catalogItems = (au && Array.isArray(au.catalog_items)) ? au.catalog_items : [];
    if (!S.product && kw.blueprint && kw.blueprint.product) {
      S.product = kw.blueprint.product;
    } else if (!S.product && S.catalogItems.length) {
      S.product = S.catalogItems[0].title || "";
    }
    if (!S.sourceTab) {
      S.sourceTab = (kw.has_search_terms || kw.has_keywords) ? "account" : "blueprint";
    }
    if (!kw.has_search_terms && kw.has_keywords) {
      S.accountView = "keywords";
    }
    if (syncNegatives || !S.negDirty) {
      S.negatives = cloneNegatives(kw.saved_negatives);
      S.negDirty = false;
    }
  }

  function openImportModal() {
    const d = S.data || {};
    const kindSel = h("select", { class: "field sm" },
      h("option", { value: "search_terms" }, `Search Terms Report (${(d.search_terms || []).length} loaded)`),
      h("option", { value: "keywords" }, `Keywords Report (${(d.keywords || []).length} loaded)`));
    const fileIn = h("input", { class: "field", type: "file", accept: ".csv,.tsv,.txt" });
    const ta = h("textarea", { class: "gkw-ta", placeholder: "Or paste Google Ads Search Terms / Keywords CSV rows..." });

    fileIn.addEventListener("change", async () => {
      const f = fileIn.files && fileIn.files[0];
      if (!f) return;
      try { ta.value = await f.text(); } catch (e) { K.toast("Could not read CSV file.", "err"); }
    });

    UI.modal({
      title: "Import Search Terms or Keywords CSV",
      body(el) {
        el.append(h("div", { class: "gkw-modal-form" },
          h("p", { class: "muted", style: { fontSize: "12.5px" } }, "Upload a Search Terms or Keywords export from Google Ads to classify 4-tier intent, surface waste negatives, and detect objection queries."),
          h("label", { class: "gkw-fl" }, h("span", null, "Report Type"), kindSel),
          h("label", { class: "gkw-fl" }, h("span", null, "Choose CSV File"), fileIn),
          h("label", { class: "gkw-fl" }, h("span", null, "CSV Content (Paste Fallback)"), ta)));
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Import CSV",
          kind: "primary",
          async onClick() {
            let txt = ta.value;
            if (!txt.trim() && fileIn.files && fileIn.files[0]) {
              txt = await fileIn.files[0].text();
            }
            if (!txt.trim()) {
              K.toast("Select a CSV file or paste rows first.", "warn");
              return false;
            }
            try {
              const res = await CTX.api("/api/desk/google/import_csv", {
                method: "POST",
                body: { kind: kindSel.value, csv_text: txt },
              });
              S.sourceTab = "account";
              S.accountView = kindSel.value;
              await reloadState({ syncNegatives: false });
              K.toast(`Imported ${fmt.num(res.rows || 0)} ${kindSel.value.replace("_", " ")} rows.`, "ok");
              draw();
              return true;
            } catch (e) {
              K.toast(e.message || "Import failed.", "err");
              return false;
            }
          },
        },
      ],
    });
  }

  async function runGenerateBlueprint() {
    S.busy = "blueprint";
    draw();
    try {
      const res = await CTX.api("/api/desk/google/keywords/blueprint", {
        method: "POST",
        body: {
          product: S.product || undefined,
          focus: noEmDash(S.focus.trim()),
        },
      });
      await reloadState({ syncNegatives: false });
      S.sourceTab = "blueprint";
      K.toast(`Generated ${res.total_keywords || 0} blueprint keywords & ${(res.starter_negatives || []).length} starter negatives.`, "ok");
    } catch (e) {
      K.toast(e.message || "Blueprint generation failed.", "err");
    }
    S.busy = "";
    draw();
  }

  async function runSaveNegatives() {
    S.busy = "negatives";
    draw();
    try {
      const res = await CTX.api("/api/desk/google/keywords/negatives", {
        method: "POST",
        body: { items: S.negatives },
      });
      S.negDirty = false;
      await reloadState({ syncNegatives: true });
      K.toast(`Saved ${res.count || 0} negative keywords (${res.approved_count || 0} approved).`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not save negative keywords.", "err");
    }
    S.busy = "";
    draw();
  }

  async function sendToGoogleCopy(opts = {}) {
    const d = S.data || {};
    const query = noEmDash(opts.query || "").trim();
    const tier = opts.tier || "tier2_comparison";
    const product = noEmDash(opts.product || S.product || d.blueprint?.product || "").trim();

    let serverHandoff = null;
    if (query) {
      try {
        const res = await CTX.api("/api/desk/google/keywords/to_creative", {
          method: "POST",
          body: { query, tier, product: product || undefined },
        });
        serverHandoff = res.handoff || null;
      } catch (e) {
        K.toast(e.message || "Could not record creative handoff on server.", "warn");
      }
    }

    const payload = {
      source: "google_keywords",
      query: query || undefined,
      tier,
      creative_angle: noEmDash(opts.creative_angle || serverHandoff?.angle || ""),
      product,
      blueprint: d.blueprint ? {
        product: d.blueprint.product,
        tiers: d.blueprint.tiers,
      } : null,
      top_keywords: [
        ...(d.keywords || []).slice(0, 8).map((k) => k.keyword),
        ...(d.search_terms || []).filter((s) => s.intent_tier !== "irrelevant_waste").slice(0, 8).map((s) => s.search_term),
      ],
      objections: (d.objection_queries || []).slice(0, 5),
      handoff: serverHandoff,
      saved_at: new Date().toISOString(),
    };
    UI.store.set("aib-google-copy-handoff", JSON.stringify(payload));
    K.toast(query ? `Sent "${query}" to Google Copy Studio.` : "Sent keyword context to Google Copy Studio.", "ok");
    CTX.go("creative-google");
  }

  function sendToSeoContent(opts = {}) {
    const query = noEmDash(opts.query || "").trim();
    const tier = opts.tier || "tier2_comparison";
    const isComp = tier === "tier2_comparison" || tier === "tier4_competitor" || /\b(?:vs|versus|alternative)\b/i.test(query);
    const contentType = isComp ? "comparison" : "blog_post";
    const payload = {
      source: "google_keywords",
      query,
      tier,
      creative_angle: noEmDash(opts.creative_angle || ""),
      product: noEmDash(S.product || ""),
      content_type: contentType,
      topic: query,
      target_keyword: query,
      saved_at: new Date().toISOString(),
    };
    UI.store.set("aib-seo-content-handoff", JSON.stringify(payload));
    try {
      sessionStorage.setItem("aib-seo-content-prefill", JSON.stringify({ content_type: contentType }));
    } catch (e) { /* noop */ }
    K.toast(`Sent "${query}" to SEO Content Studio.`, "ok");
    CTX.go("seo-content");
  }

  function buildTakeaway(d) {
    const kws = d.keywords || [];
    const sts = d.search_terms || [];
    const bpTotal = d.blueprint ? Number(d.blueprint.total_keywords || 0) : 0;
    const totalTerms = kws.length + bpTotal;
    const negCandCount = (d.negative_candidates || []).length;
    const objCount = (d.objection_queries || []).length;
    const approvedCount = S.negatives.filter((x) => x.approved !== false).length;

    return K.takeaway({
      id: "gkw-takeaway",
      verdict: negCandCount || objCount || bpTotal ? "good" : "neutral",
      status: d.has_search_terms || d.has_keywords
        ? `${sts.length} search terms · ${kws.length} keywords`
        : (bpTotal ? `Blueprint ready (${bpTotal} terms)` : "Offline Blueprint Ready"),
      say: `4-tier search intent taxonomy & negative workbench for ${d.brand_name || "brand"}.`,
      numbers: [
        {
          id: "gkw-terms",
          label: "Keywords / Blueprint Terms",
          num: totalTerms,
          fmt: fmt.num,
          sub: `${kws.length} imported · ${bpTotal} blueprint`,
        },
        {
          id: "gkw-st",
          label: "Search Terms Analyzed",
          num: sts.length,
          fmt: fmt.num,
          sub: d.has_search_terms ? "4-tier intent classified" : "Import search_terms.csv",
        },
        {
          id: "gkw-neg",
          label: "Negative Candidates",
          num: negCandCount,
          fmt: fmt.num,
          sub: `${S.negatives.length} in workbench (${approvedCount} approved)`,
        },
        {
          id: "gkw-obj",
          label: "Objection Queries",
          num: objCount,
          fmt: fmt.num,
          sub: objCount ? "Ready for Copy & SEO" : "Detects vs, review, worth it",
        },
      ],
      tools: [
        h("a", { class: "btn line sm", href: "#google-overview" }, "<- Overview"),
        h("a", { class: "btn line sm", href: "#google-audit" }, "Feed & Bidding ->"),
      ],
    });
  }

  function toolbarNode(d) {
    const prodOpts = [];
    const seen = new Set();
    for (const it of S.catalogItems) {
      const t = noEmDash(it.title || "").trim();
      if (t && !seen.has(t.toLowerCase())) {
        seen.add(t.toLowerCase());
        prodOpts.push(t);
      }
    }
    if (S.product && !seen.has(S.product.toLowerCase())) {
      prodOpts.unshift(S.product);
    }

    const prodSel = h("select", { class: "field sm", "aria-label": "Target product" },
      h("option", { value: "" }, "Auto (Hero Product from Brand Brain)"),
      ...prodOpts.map((p) => h("option", { value: p, selected: S.product === p || null }, p)));
    prodSel.addEventListener("change", () => { S.product = prodSel.value; });

    const focusIn = h("input", {
      class: "field sm",
      type: "text",
      value: S.focus,
      placeholder: "Optional focus (e.g. gifting, travel, starter)",
    });
    focusIn.addEventListener("input", () => { S.focus = focusIn.value; });

    return h("div", { class: "gkw-bar" },
      h("div", { class: "gkw-bp-form" },
        h("label", { class: "gkw-fl" }, h("span", null, "Product (Brand Brain)"), prodSel),
        h("label", { class: "gkw-fl" }, h("span", null, "Blueprint Focus"), focusIn),
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy || null,
          onclick: runGenerateBlueprint,
        }, S.busy === "blueprint" ? "Generating..." : "Generate Brand-Brain Keyword Blueprint")),
      h("div", { class: "gkw-bar-acts" },
        h("button", { type: "button", class: "btn line sm", onclick: openImportModal }, "Import Search Terms / Keywords CSV"),
        h("a", {
          class: "btn line sm",
          href: "/api/desk/google/keywords/negatives.csv",
          download: "google_negative_keywords.csv",
        }, "Export Negatives CSV"),
        h("button", {
          type: "button",
          class: "btn line sm",
          onclick: () => sendToGoogleCopy({ tier: "tier1_transactional" }),
        }, "Send to Google Copy ->")));
  }

  function explorerCard(d) {
    const sts = d.search_terms || [];
    const kws = d.keywords || [];
    const bp = d.blueprint || null;
    const tc = d.tier_counts || {};

    const srcSeg = K.seg([
      { value: "account", label: `Imported Account Data (${sts.length + kws.length})` },
      { value: "blueprint", label: `Brand Brain Blueprint (${bp ? bp.total_keywords : 0})` },
    ], S.sourceTab, (v) => { S.sourceTab = v; draw(); }, { small: true, label: "Keyword source" });

    const searchIn = h("input", {
      class: "field sm",
      type: "search",
      value: S.search,
      placeholder: "Filter queries or keywords...",
    });
    searchIn.addEventListener("input", () => {
      S.search = searchIn.value;
      renderExplorerBody();
    });

    const getTierCount = (tid) => {
      if (S.sourceTab === "blueprint") {
        if (!bp || !bp.tiers) return 0;
        if (tid === "all") return Number(bp.total_keywords || 0);
        return (bp.tiers[tid] || []).length;
      }
      const list = S.accountView === "keywords" ? kws : sts;
      if (tid === "all") return list.length;
      return list.filter((x) => x.intent_tier === tid).length;
    };

    const pillBar = h("div", { class: "gkw-pills", role: "group", "aria-label": "4-Tier Intent Filter" },
      TIERS.map((t) => {
        const cnt = S.sourceTab === "account" && S.accountView === "search_terms" && t.id !== "all" && tc[t.id] !== undefined
          ? tc[t.id]
          : getTierCount(t.id);
        return h("button", {
          type: "button",
          class: ["gkw-pill", S.tierFilter === t.id && "on"],
          "aria-pressed": String(S.tierFilter === t.id),
          onclick: () => { S.tierFilter = t.id; draw(); },
        }, t.label, h("small", { class: "num" }, String(cnt)));
      }));

    const subAcctSeg = S.sourceTab === "account"
      ? K.seg([
        { value: "search_terms", label: `Search Terms (${sts.length})` },
        { value: "keywords", label: `Keywords (${kws.length})` },
      ], S.accountView, (v) => { S.accountView = v; draw(); }, { small: true, label: "Account table" }).el
      : null;

    const bodyBox = h("div");

    function renderExplorerBody() {
      const needle = S.search.trim().toLowerCase();
      if (S.sourceTab === "blueprint") {
        if (!bp || !bp.groups) {
          bodyBox.replaceChildren(K.emptyState(null, {
            art: "search",
            title: "No Brand-Brain Keyword Blueprint generated yet",
            hint: "Generate an offline 4-tier keyword blueprint grounded in Brand Brain catalog, avatars, and competitors.",
            action: { label: "Generate Brand-Brain Keyword Blueprint", onClick: runGenerateBlueprint },
          }));
          return;
        }
        const keys = Object.keys(bp.groups).filter((tk) => S.tierFilter === "all" || S.tierFilter === tk);
        const cards = keys.map((tk) => {
          const grp = bp.groups[tk] || {};
          const items = (grp.keywords || []).filter((it) => !needle || `${it.keyword} ${it.intent_note}`.toLowerCase().includes(needle));
          if (!items.length && needle) return null;
          return h("div", { class: "gkw-bp-card" },
            h("div", { class: "gkw-bp-head" },
              h("b", null, noEmDash(grp.label || TIER_SHORT[tk] || tk)),
              K.chip(`${items.length} terms`, tk === "tier1_transactional" ? "good" : "neutral")),
            items.length
              ? h("ul", { class: "gkw-bp-list" }, items.map((it) => h("li", { class: "gkw-bp-item" },
                h("div", { class: "gkw-bp-item-top" },
                  h("code", null, noEmDash(it.keyword)),
                  K.chip(it.match_type || "phrase", "line")),
                h("small", null, noEmDash(it.intent_note || "")))))
              : h("p", { class: "muted", style: { fontSize: "12px" } }, "No blueprint keywords in this tier."));
        }).filter(Boolean);

        const starterNegs = bp.starter_negatives || [];
        bodyBox.replaceChildren(
          h("div", { class: "gkw-note" },
            h("span", null, `${noEmDash(bp.product || d.brand_name)} · ${noEmDash(bp.structure_note || "")}`),
            h("div", { style: { display: "flex", gap: "8px", flexWrap: "wrap" } },
              starterNegs.length ? h("button", {
                type: "button",
                class: "btn line sm",
                onclick: () => {
                  let added = 0;
                  for (const sn of starterNegs) {
                    if (stageNegativeItem(sn)) added++;
                  }
                  K.toast(added ? `Added ${added} starter negative(s) to Workbench.` : "All starter negatives are already in Workbench.", added ? "ok" : "neutral");
                  draw();
                },
              }, `Stage ${starterNegs.length} Starter Negatives`) : null,
              h("button", {
                type: "button",
                class: "btn primary sm",
                onclick: () => sendToGoogleCopy({ tier: "tier1_transactional", product: bp.product }),
              }, "Send Blueprint to Google Copy ->"))),
          cards.length
            ? h("div", { class: "gkw-bp-grid" }, cards)
            : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No blueprint terms match current filter."));
        return;
      }

      // Imported Account Data
      if (S.accountView === "keywords") {
        if (!kws.length) {
          bodyBox.replaceChildren(K.emptyState(null, {
            art: "inbox",
            title: "No Keywords CSV imported yet",
            hint: "Import keywords.csv from Google Ads or switch to Brand Brain Blueprint.",
            action: { label: "Import Keywords CSV", onClick: openImportModal },
          }));
          return;
        }
        const rows = kws.filter((r) => {
          if (S.tierFilter !== "all" && r.intent_tier !== S.tierFilter) return false;
          if (needle && !`${r.keyword} ${r.campaign} ${r.ad_group} ${r.tier_reason}`.toLowerCase().includes(needle)) return false;
          return true;
        });
        bodyBox.replaceChildren(rows.length
          ? h("div", { class: "gkw-tw" },
            h("table", { class: "led gkw-tbl" },
              h("thead", null, h("tr", null,
                h("th", null, "Keyword"),
                h("th", null, "Intent Tier"),
                h("th", null, "Match"),
                h("th", null, "Campaign"),
                h("th", { class: "n" }, "QS"),
                h("th", { class: "n" }, "Clicks"),
                h("th", { class: "n" }, "Spend"),
                h("th", { class: "n" }, "Conv."),
                h("th", { class: "n" }, "ROAS"),
                h("th", null, "Actions"))),
              h("tbody", null, rows.map((r) => h("tr", null,
                h("td", null, h("b", null, noEmDash(r.keyword)), h("div", { class: "muted", style: { fontSize: "11px" } }, noEmDash(r.tier_reason))),
                h("td", null, tierChip(r.intent_tier)),
                h("td", null, K.chip(r.match_type || "phrase", "neutral")),
                h("td", null, noEmDash(r.campaign || DASH)),
                h("td", { class: "n num" }, ok(r.quality_score) ? String(r.quality_score) : DASH),
                h("td", { class: "n num" }, fmt.num(r.clicks)),
                h("td", { class: "n num" }, fmt.inr(r.spend)),
                h("td", { class: "n num" }, fmt.num(r.conversions)),
                h("td", { class: "n num" }, ok(r.roas) ? fmt.roas(r.roas, { exact: true }) : DASH),
                h("td", null, h("div", { style: { display: "flex", gap: "6px" } },
                  h("button", {
                    type: "button",
                    class: "btn line sm",
                    onclick: () => sendToGoogleCopy({ query: r.keyword, tier: r.intent_tier }),
                  }, "Copy ->"),
                  h("button", {
                    type: "button",
                    class: "btn text sm",
                    onclick: () => {
                      stageNegativeItem({ term: r.keyword, match_type: "exact", campaign_scope: r.campaign || "Non-Brand Search", reason: r.tier_reason || "Excluded keyword" });
                      draw();
                    },
                  }, "+ Neg"))))))))
          : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No keywords match current filter."));
        return;
      }

      if (!sts.length) {
        bodyBox.replaceChildren(K.emptyState(null, {
          art: "inbox",
          title: "No Search Terms imported yet",
          hint: "Import search_terms.csv from Google Ads to inspect 4-tier intent and mine waste negatives, or use the Brand Brain Blueprint tab right now.",
          action: { label: "Import Search Terms CSV", onClick: openImportModal },
        }));
        return;
      }

      const stRows = sts.filter((r) => {
        if (S.tierFilter !== "all" && r.intent_tier !== S.tierFilter) return false;
        if (needle && !`${r.search_term} ${r.campaign} ${r.ad_group} ${r.tier_reason}`.toLowerCase().includes(needle)) return false;
        return true;
      });
      bodyBox.replaceChildren(stRows.length
        ? h("div", { class: "gkw-tw" },
          h("table", { class: "led gkw-tbl" },
            h("thead", null, h("tr", null,
              h("th", null, "Search Term"),
              h("th", null, "Intent Tier"),
              h("th", null, "Match"),
              h("th", null, "Campaign"),
              h("th", { class: "n" }, "Impr."),
              h("th", { class: "n" }, "Clicks"),
              h("th", { class: "n" }, "Spend"),
              h("th", { class: "n" }, "Conv."),
              h("th", { class: "n" }, "ROAS"),
              h("th", null, "Actions"))),
            h("tbody", null, stRows.map((r) => h("tr", null,
              h("td", null, h("b", null, noEmDash(r.search_term)), h("div", { class: "muted", style: { fontSize: "11px" } }, noEmDash(r.tier_reason))),
              h("td", null, tierChip(r.intent_tier)),
              h("td", null, K.chip(r.match_type || "broad", "neutral")),
              h("td", null, noEmDash(r.campaign || DASH)),
              h("td", { class: "n num" }, fmt.num(r.impressions)),
              h("td", { class: "n num" }, fmt.num(r.clicks)),
              h("td", { class: "n num" }, fmt.inr(r.spend)),
              h("td", { class: "n num" }, fmt.num(r.conversions)),
              h("td", { class: "n num" }, ok(r.roas) ? fmt.roas(r.roas, { exact: true }) : DASH),
              h("td", null, h("div", { style: { display: "flex", gap: "6px" } },
                h("button", {
                  type: "button",
                  class: "btn line sm",
                  onclick: () => {
                    const added = stageNegativeItem({
                      term: r.search_term,
                      match_type: "exact",
                      campaign_scope: r.campaign || "Non-Brand Search",
                      reason: r.tier_reason || "Excluded search term",
                    });
                    K.toast(added ? "Added to Negative Workbench." : "Already in Negative Workbench.", added ? "ok" : "neutral");
                    draw();
                  },
                }, "+ Negative"),
                r.is_objection || r.intent_tier === "tier2_comparison"
                  ? h("button", {
                    type: "button",
                    class: "btn text sm",
                    onclick: () => sendToGoogleCopy({ query: r.search_term, tier: r.intent_tier }),
                  }, "Copy ->")
                  : null)))))))
        : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No search terms match current filter."));
    }

    renderExplorerBody();

    return K.card({
      id: "gkw-explorer",
      title: "4-Tier Intent Explorer & Keyword Blueprint",
      span: 12,
      tools: [srcSeg.el, subAcctSeg, searchIn].filter(Boolean),
      body: h("div", null,
        h("div", { class: "gkw-controls" }, pillBar),
        bodyBox),
    });
  }

  function negativeWorkbenchCard(d) {
    const cands = d.negative_candidates || [];
    const unsavedCands = cands.filter((c) => !hasNegativeInList(c.term, c.match_type));

    const termIn = h("input", { class: "field sm", type: "text", value: S.newTerm, placeholder: "e.g. free, diy, [brand name]" });
    termIn.addEventListener("input", () => { S.newTerm = termIn.value; });

    const matchSel = h("select", { class: "field sm" },
      [["exact", "Exact [...]"], ["phrase", 'Phrase "..."'], ["broad", "Broad"]].map(([v, l]) =>
        h("option", { value: v, selected: S.newMatch === v || null }, l)));
    matchSel.addEventListener("change", () => { S.newMatch = matchSel.value; });

    const scopeSel = h("select", { class: "field sm" },
      SCOPE_OPTIONS.map((sc) => h("option", { value: sc, selected: S.newScope === sc || null }, sc)));
    scopeSel.addEventListener("change", () => { S.newScope = scopeSel.value; });

    const reasonIn = h("input", { class: "field sm", type: "text", value: S.newReason, placeholder: "Reason (optional)" });
    reasonIn.addEventListener("input", () => { S.newReason = reasonIn.value; });

    const addCustom = () => {
      const raw = S.newTerm.trim();
      if (!raw) {
        K.toast("Enter a negative keyword first.", "warn");
        return;
      }
      let term = raw;
      let mt = S.newMatch;
      if (term.startsWith("[") && term.endsWith("]") && term.length > 2) {
        term = term.slice(1, -1).trim();
        mt = "exact";
      } else if (term.startsWith('"') && term.endsWith('"') && term.length > 2) {
        term = term.slice(1, -1).trim();
        mt = "phrase";
      }
      const added = stageNegativeItem({
        term,
        match_type: mt,
        campaign_scope: S.newScope,
        reason: S.newReason.trim() || "Custom negative exclusion",
        approved: true,
      });
      if (!added) {
        K.toast("That negative term & match type is already in the list.", "warn");
        return;
      }
      S.newTerm = "";
      S.newReason = "";
      draw();
    };

    const scopeOptsFor = (cur) => {
      const opts = [...SCOPE_OPTIONS];
      if (cur && !opts.includes(cur)) opts.unshift(cur);
      return opts;
    };

    const workbenchRows = S.negatives.length
      ? h("div", { style: { display: "grid", gap: "8px", maxHeight: "420px", overflow: "auto" } }, S.negatives.map((item, idx) => {
        const mtSel = h("select", { class: "field sm", "aria-label": "Match type" },
          [["exact", "Exact"], ["phrase", "Phrase"], ["broad", "Broad"]].map(([v, l]) =>
            h("option", { value: v, selected: item.match_type === v || null }, l)));
        mtSel.addEventListener("change", () => {
          item.match_type = mtSel.value;
          S.negDirty = true;
          draw();
        });

        const scSel = h("select", { class: "field sm", "aria-label": "Campaign scope" },
          scopeOptsFor(item.campaign_scope).map((sc) =>
            h("option", { value: sc, selected: item.campaign_scope === sc || null }, sc)));
        scSel.addEventListener("change", () => {
          item.campaign_scope = scSel.value;
          S.negDirty = true;
        });

        const appCb = h("input", { type: "checkbox", checked: item.approved !== false });
        appCb.addEventListener("change", () => {
          item.approved = !!appCb.checked;
          S.negDirty = true;
        });

        return h("div", { class: "gkw-neg-row" },
          h("div", { style: { display: "grid", gap: "2px", minWidth: "160px", flex: "1" } },
            h("span", { class: "gkw-neg-term" }, formatNegToken(item.term, item.match_type)),
            h("small", { class: "muted", style: { fontSize: "11px" } }, noEmDash(item.reason || ""))),
          h("div", { class: "gkw-neg-ctrl" },
            mtSel,
            scSel,
            h("label", { class: "gkw-chk" }, appCb, h("span", null, "Approve")),
            h("button", {
              type: "button",
              class: "btn text sm",
              onclick: () => {
                S.negatives.splice(idx, 1);
                S.negDirty = true;
                draw();
              },
            }, "Remove")));
      }))
      : K.emptyState(null, {
        art: "calm",
        title: "No negative keywords saved yet",
        hint: "Stage suggested candidates on the right or add custom negative terms above, then click Save Negative List.",
      });

    const candList = cands.length
      ? h("div", { class: "gkw-cand-list" }, cands.map((c) => {
        const saved = hasNegativeInList(c.term, c.match_type);
        return h("div", { class: "gkw-cand" },
          h("div", { class: "gkw-cand-info" },
            h("div", { style: { display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" } },
              h("b", null, formatNegToken(c.term, c.match_type)),
              K.chip(noEmDash(c.campaign_scope || "All"), "neutral"),
              c.wasted_spend > 0 ? K.chip(`${fmt.inr(c.wasted_spend)} wasted`, "bad") : null),
            h("small", null, noEmDash(c.reason || ""))),
          saved
            ? K.chip("In Workbench", "good")
            : h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => {
                stageNegativeItem(c);
                draw();
              },
            }, "+ Stage"));
      }))
      : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No negative candidates detected yet.");

    return K.card({
      id: "gkw-negatives",
      title: "Interactive Negative Keyword Workbench",
      span: 12,
      sub: `${S.negatives.length} item(s)`,
      tools: [
        S.negDirty ? K.chip("Unsaved changes", "attention") : null,
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: S.busy === "negatives" || null,
          onclick: runSaveNegatives,
        }, S.busy === "negatives" ? "Saving..." : "Save Negative List"),
        h("a", {
          class: "btn line sm",
          href: "/api/desk/google/keywords/negatives.csv",
          download: "google_negative_keywords.csv",
        }, "Download Google Ads Editor CSV"),
      ].filter(Boolean),
      body: h("div", { style: { display: "grid", gap: "14px" } },
        h("div", { class: "gkw-add-form" },
          h("label", { class: "gkw-fl" }, h("span", null, "Negative Term"), termIn),
          h("label", { class: "gkw-fl" }, h("span", null, "Match Type"), matchSel),
          h("label", { class: "gkw-fl" }, h("span", null, "Campaign Scope"), scopeSel),
          h("label", { class: "gkw-fl" }, h("span", null, "Reason"), reasonIn),
          h("button", { type: "button", class: "btn line sm", onclick: addCustom }, "+ Add Negative")),
        h("div", { class: "gkw-wb-split" },
          h("div", { class: "gkw-wb-sec" },
            h("div", { class: "gkw-wb-h" }, h("h3", null, `Saved & Staged Negatives (${S.negatives.length})`)),
            workbenchRows),
          h("div", { class: "gkw-wb-sec" },
            h("div", { class: "gkw-wb-h" },
              h("h3", null, `Suggested Candidates (${cands.length})`),
              unsavedCands.length
                ? h("button", {
                  type: "button",
                  class: "btn line sm",
                  onclick: () => {
                    let added = 0;
                    for (const c of unsavedCands) {
                      if (stageNegativeItem(c)) added++;
                    }
                    K.toast(`Staged ${added} negative candidate(s). Click Save Negative List to persist.`, "ok");
                    draw();
                  },
                }, `Stage All (${unsavedCands.length})`)
                : null),
            candList))),
    });
  }

  function objectionResearchCard(d) {
    const objs = d.objection_queries || [];
    const bp = d.blueprint || null;
    const bpFallbacks = !objs.length && bp && bp.tiers
      ? [
        ...((bp.tiers.tier2_comparison || []).map((x) => ({
          query: x.keyword,
          trigger: "comparison",
          spend: null,
          impressions: null,
          conversions: null,
          opportunity_score: 75,
          creative_angle: x.intent_note || "Comparison & Verified Proof",
          tier: "tier2_comparison",
          is_blueprint: true,
        }))),
        ...((bp.tiers.tier3_problem_aware || []).slice(0, 2).map((x) => ({
          query: x.keyword,
          trigger: "problem-aware",
          spend: null,
          impressions: null,
          conversions: null,
          opportunity_score: 70,
          creative_angle: x.intent_note || "Problem-Aware Objection & Guarantee",
          tier: "tier3_problem_aware",
          is_blueprint: true,
        }))),
      ]
      : [];

    const rows = objs.length ? objs : bpFallbacks;

    return K.card({
      id: "gkw-objections",
      title: "Objection & Comparison Query Research",
      span: 12,
      sub: objs.length ? `${objs.length} high-intent objection query(s)` : (rows.length ? "From Brand Brain Blueprint" : "vs, review, worth it, safe, problem"),
      body: rows.length
        ? h("div", { class: "gkw-obj-list" }, rows.map((o) => h("div", { class: "gkw-obj-row" },
          h("div", { class: "gkw-obj-main" },
            h("div", { class: "gkw-obj-top" },
              h("b", null, noEmDash(o.query)),
              K.chip(`Score ${o.opportunity_score || 70}`, "good"),
              K.chip(o.trigger || "query", "neutral"),
              o.is_blueprint ? K.chip("Blueprint", "line") : null),
            h("div", { class: "gkw-obj-meta" },
              `${noEmDash(o.creative_angle || "")}${ok(o.spend) ? ` · Spend ${fmt.inr(o.spend)} · ${fmt.num(o.impressions)} impr · ${fmt.num(o.conversions)} conv` : ""}`)),
          h("div", { class: "gkw-obj-acts" },
            h("button", {
              type: "button",
              class: "btn primary sm",
              onclick: () => sendToGoogleCopy({ query: o.query, tier: o.tier || "tier2_comparison", creative_angle: o.creative_angle }),
            }, "Send to Google Copy ->"),
            h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => sendToSeoContent({ query: o.query, tier: o.tier || "tier2_comparison", creative_angle: o.creative_angle }),
            }, "Send to SEO Content ->")))))
        : K.emptyState(null, {
          art: "search",
          title: "No objection or comparison queries mined yet",
          hint: "Import a Search Terms CSV or generate a Brand-Brain Keyword Blueprint to send comparison & objection angles into Google Copy Studio and SEO Content Studio.",
          action: { label: "Generate Keyword Blueprint", onClick: runGenerateBlueprint },
        }),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    ROOT.replaceChildren();
    ROOT.classList.add("gkw");
    ROOT.append(buildTakeaway(d), toolbarNode(d));
    K.layout(ROOT, "google-keywords", [
      explorerCard(d),
      negativeWorkbenchCard(d),
      objectionResearchCard(d),
    ]);
  }

  async function render(el, ctx) {
    ROOT = el;
    CTX = ctx;
    const my = ++S.token;
    K.pageInfo("4-tier search intent taxonomy, offline Brand Brain keyword blueprints, negative keyword workbench, and objection mining.");
    K.skeleton(el, "dashboard");
    try {
      await reloadState({ syncNegatives: !S.negDirty });
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, {
        art: "plug",
        title: "Could not load Keywords & Negatives",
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
    id: "google-keywords",
    label: "Keywords & Negatives",
    icon: ICON,
    render,
    keywords: "google keywords negative search terms intent tiers objections",
    about: "4-tier search intent taxonomy, offline Brand Brain keyword blueprint generator, interactive negative keyword workbench, and objection mining.",
  });
})();
