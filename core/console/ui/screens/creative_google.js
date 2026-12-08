/* Google Ad Copy Studio (#creative-google):
   Generates strictly limit-validated RSA Search, PMax Asset Group, Brand Defense & Competitor packs
   grounded in Brand Brain, active keywords, and past headline audits.
   Styles: screens/creative_google.css (prefix cgc-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/><path d="M8.5 11h5M11 8.5v5"/></svg>';
  const ABOUT = {
    title: "Google Ad Copy Studio",
    body: "Generate Brand-Brain-grounded RSA Search, Performance Max, Brand Defense, and Competitor Comparison copy packs with strict character-limit enforcement, live Google SERP previews, and Google Ads Editor CSV export.",
  };

  const PACK_TYPES = [
    { value: "rsa_search", label: "RSA Search" },
    { value: "pmax_asset_group", label: "PMax Asset Group" },
    { value: "brand_defense", label: "Brand Defense" },
    { value: "competitor_comparison", label: "Competitor Comparison" },
  ];

  const INTENT_TIERS = [
    { value: "tier1_transactional", label: "Tier 1 Transactional" },
    { value: "tier2_comparison", label: "Tier 2 Comparison" },
    { value: "tier3_problem_aware", label: "Tier 3 Problem-Aware" },
    { value: "tier4_competitor", label: "Tier 4 Competitor" },
    { value: "brand_defense", label: "Brand Defense" },
  ];

  const HANDOFF_KEY = "aib-google-copy-handoff";

  const S = {
    data: null,
    token: 0,
    campaignType: "rsa_search",
    intentTier: "tier1_transactional",
    product: "",
    keywordsText: "",
    pastHeadlinesText: "",
    angle: "",
    useAi: true,
    activePackId: "",
    serpDevice: "desktop",
    serpH1: 0,
    serpH2: 2,
    serpH3: 4,
    serpD1: 0,
    handoffBanner: null,
    handoffAppliedSig: "",
    busy: "",
  };
  let ROOT = null, CTX = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  async function copyText(text, label = "Copy") {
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

  function applyGoogleDeskHandoff() {
    let raw = null;
    try { raw = UI.store.get(HANDOFF_KEY); } catch (e) { raw = null; }
    if (!raw) return;
    let payload = null;
    try { payload = JSON.parse(raw); } catch (e) { payload = null; }
    if (!payload || typeof payload !== "object") return;

    const sig = String(payload.saved_at || raw);
    if (sig === S.handoffAppliedSig) return;
    S.handoffAppliedSig = sig;

    if (payload.product) S.product = noEmDash(payload.product);
    else if (payload.blueprint && payload.blueprint.product) S.product = noEmDash(payload.blueprint.product);

    const tierRaw = String(payload.tier || "").trim();
    if (INTENT_TIERS.some((t) => t.value === tierRaw)) {
      S.intentTier = tierRaw;
    }

    if (tierRaw === "brand_defense") {
      S.campaignType = "brand_defense";
    } else if (tierRaw === "tier4_competitor" || /\b(?:vs|versus|alternative)\b/i.test(String(payload.query || ""))) {
      S.campaignType = "competitor_comparison";
    } else if (payload.source === "google_audit") {
      S.campaignType = "rsa_search";
    }

    const kws = [];
    const seenKw = new Set();
    const pushKw = (val) => {
      const clean = noEmDash(val).trim();
      if (clean && !seenKw.has(clean.toLowerCase())) {
        seenKw.add(clean.toLowerCase());
        kws.push(clean);
      }
    };
    if (payload.query) pushKw(payload.query);
    for (const k of payload.top_keywords || []) pushKw(k);
    for (const k of payload.bidding_keywords || []) pushKw(k);
    if (payload.blueprint && payload.blueprint.tiers && payload.blueprint.tiers[S.intentTier]) {
      for (const it of payload.blueprint.tiers[S.intentTier]) pushKw(it && it.keyword ? it.keyword : it);
    }
    if (kws.length) S.keywordsText = kws.join(", ");

    if (Array.isArray(payload.existing_headlines) && payload.existing_headlines.length) {
      S.pastHeadlinesText = payload.existing_headlines.map((x) => noEmDash(x)).join("\n");
    }

    if (payload.creative_angle) {
      S.angle = noEmDash(payload.creative_angle);
    } else if (Array.isArray(payload.missing_angles) && payload.missing_angles.length) {
      S.angle = `Fill missing RSA angles: ${payload.missing_angles.join(", ")}`;
    } else if (payload.query) {
      S.angle = `Address search intent for ${noEmDash(payload.query)}`;
    }

    const bits = [];
    if (payload.source === "google_audit") {
      if (payload.score != null) bits.push(`RSA audit score ${payload.score}/100`);
      if (payload.missing_angles && payload.missing_angles.length) bits.push(`missing angles: ${payload.missing_angles.join(", ")}`);
      if (payload.over_limit_headlines) bits.push(`${payload.over_limit_headlines} over-limit headline(s)`);
    } else {
      if (payload.query) bits.push(`query "${noEmDash(payload.query)}"`);
      if (payload.tier) bits.push(payload.tier.replace(/_/g, " "));
      if (kws.length) bits.push(`${kws.length} keyword(s)`);
    }

    S.handoffBanner = {
      source: payload.source === "google_audit" ? "Google Feed & Headline Audit" : "Google Keywords Desk",
      summary: bits.length ? bits.join(" · ") : "Imported keywords and past headline context",
    };
  }

  function dismissHandoffBanner() {
    S.handoffBanner = null;
    try { UI.store.set(HANDOFF_KEY, ""); } catch (e) { /* noop */ }
    draw();
  }

  function syncPackDefaults(d) {
    const prods = d.products || [];
    if (!S.product) {
      S.product = d.hero_product || (prods[0] && prods[0].name) || "";
    }
    if (!S.keywordsText && Array.isArray(d.active_keywords) && d.active_keywords.length) {
      S.keywordsText = d.active_keywords.slice(0, 8).join(", ");
    }
    if (!S.pastHeadlinesText && Array.isArray(d.imported_past_headlines) && d.imported_past_headlines.length) {
      S.pastHeadlinesText = d.imported_past_headlines.join("\n");
    }
    const packs = d.packs || [];
    if (!S.activePackId || !packs.some((p) => p.id === S.activePackId)) {
      S.activePackId = (d.latest_pack && d.latest_pack.id) || (packs[0] && packs[0].id) || "";
    }
  }

  async function reloadState() {
    applyGoogleDeskHandoff();
    S.data = await CTX.api("/api/desk/creative/google/state", { fresh: true });
    syncPackDefaults(S.data);
  }

  async function runGenerate() {
    S.busy = "generate";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/google/generate", {
        method: "POST",
        body: {
          product: S.product || undefined,
          campaign_type: S.campaignType,
          intent_tier: S.intentTier,
          keywords: noEmDash(S.keywordsText.trim()),
          past_headlines: noEmDash(S.pastHeadlinesText.trim()),
          angle: noEmDash(S.angle.trim()),
          use_ai: !!S.useAi,
        },
      });
      await reloadState();
      const pack = res.pack || res;
      if (pack && pack.id) {
        S.activePackId = pack.id;
        S.serpH1 = 0;
        S.serpH2 = 2;
        S.serpH3 = 4;
        S.serpD1 = 0;
      }
      K.toast(`Generated Google Copy Pack (${(pack.headlines || []).length} headlines, ${(pack.descriptions || []).length} descriptions).`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not generate Google Copy Pack", "err");
    }
    S.busy = "";
    draw();
  }

  function meterNode(len, limit) {
    const n = Number(len || 0);
    const lim = Number(limit || 30);
    const cls = n > lim ? "over" : (n >= lim - 1 ? "warn" : "ok");
    return h("span", { class: ["cgc-meter", "num", cls] }, `${n}/${lim}`);
  }

  function activePack(d) {
    const packs = (d && d.packs) || [];
    return packs.find((p) => p.id === S.activePackId) || (d && d.latest_pack) || packs[0] || null;
  }

  function headerTakeaway(d, pack) {
    const vel = d.asset_velocity || {};
    const val = (pack && pack.validation) || {};
    const hls = (pack && pack.headlines) || [];
    const descs = (pack && pack.descriptions) || [];

    return K.takeaway({
      id: "cgc-takeaway",
      verdict: pack ? (val.all_within_limits !== false ? "good" : "attention") : "neutral",
      status: pack
        ? `${pack.campaign_type.replace(/_/g, " ")} · 0 em dashes`
        : "Ready to generate RSA & PMax copy",
      say: !pack
        ? `Google Ads copy for ${d.brand_name || "brand"}, written by AI and checked against the Brand Brain facts.`
        : pack.copy_source === "template"
          ? `Written from the fact-only template, not by AI. ${(pack.copy_notes || [])[0] || ""}`.trim()
          : pack.copy_source === "ai"
            ? `Written by AI (${pack.copy_model || "your copywriting model"}), checked against the Brand Brain facts.${(pack.copy_notes || []).length ? " " + pack.copy_notes.slice(0, 2).join(" ") : ""}`
            : `Google Ads copy for ${d.brand_name || "brand"}.`,
      numbers: [
        {
          id: "cgc-hl-cnt",
          label: "RSA Headlines",
          value: pack ? `${hls.length}/15` : "-",
          sub: pack ? `All <= 30 chars · ${descs.length} desc.` : "15 <= 30 char slots",
        },
        {
          id: "cgc-kw-cov",
          label: "Keyword Coverage",
          value: pack ? `${pack.keyword_coverage_pct ?? 100}%` : "-",
          sub: `${(d.active_keywords || []).length} active keyword(s)`,
        },
        {
          id: "cgc-limits",
          label: "Limit & Em-Dash Gate",
          value: pack ? (val.all_within_limits !== false && !val.em_dashes ? "100% Pass" : "Check") : "-",
          sub: pack ? `${val.em_dashes || 0} em dashes` : "Strict <= 30/90/25/35",
        },
        {
          id: "cgc-vel",
          label: "PMax Asset Velocity",
          value: `${vel.static_google_count || 0}/${vel.static_target || 15} img`,
          sub: `${vel.video_google_count || 0}/${vel.video_target || 5} video · ${vel.copy_packs_count || 0} pack(s)`,
        },
      ],
      tools: [
        h("a", { class: "btn line sm", href: "#google-keywords" }, "Keywords Desk"),
        h("a", { class: "btn line sm", href: "#google-audit" }, "RSA Audit"),
      ],
    });
  }

  function handoffBannerNode() {
    if (!S.handoffBanner) return null;
    return h("div", { class: "cgc-handoff", role: "status" },
      h("div", { class: "cgc-handoff-l" },
        h("div", { class: "cgc-handoff-t" },
          K.chip("Prefilled from Google Desk", "good"),
          h("span", null, S.handoffBanner.source)),
        h("div", { class: "cgc-handoff-s" }, noEmDash(S.handoffBanner.summary))),
      h("button", { type: "button", class: "btn line sm", onclick: dismissHandoffBanner }, "Dismiss"));
  }

  function generatorCard(d) {
    const typeSeg = K.seg(PACK_TYPES, S.campaignType, (v) => { S.campaignType = v; draw(); }, { small: true });

    const prods = d.products || [];
    const prodOpts = prods.length
      ? prods.map((p) => p.name).filter(Boolean)
      : (d.hero_product ? [d.hero_product] : ["Hero Product"]);
    if (S.product && !prodOpts.includes(S.product)) prodOpts.unshift(S.product);
    const prodSel = h("select", { class: "field sm", "aria-label": "Product" },
      prodOpts.map((nm) => h("option", { value: nm, selected: S.product === nm || null }, nm)));
    prodSel.addEventListener("change", () => { S.product = prodSel.value; });

    const tierSel = h("select", { class: "field sm", "aria-label": "Intent Tier" },
      INTENT_TIERS.map((t) => h("option", { value: t.value, selected: S.intentTier === t.value || null }, t.label)));
    tierSel.addEventListener("change", () => { S.intentTier = tierSel.value; });

    const kwIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "Comma-separated keywords (e.g. buy steel tumbler, leakproof mug)...",
      value: S.keywordsText,
    });
    kwIn.addEventListener("input", () => { S.keywordsText = kwIn.value; });

    const angleIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "Optional angle / offer override...",
      value: S.angle,
    });
    angleIn.addEventListener("input", () => { S.angle = angleIn.value; });

    const pastTa = h("textarea", {
      class: "cgc-ta",
      placeholder: "Optional: paste past RSA headlines (one per line) to audit over-limit lines, generic fluff, and missing angles...",
    });
    pastTa.value = S.pastHeadlinesText;
    pastTa.addEventListener("input", () => { S.pastHeadlinesText = pastTa.value; });

    const aiChk = h("input", { type: "checkbox", checked: !!S.useAi });
    aiChk.addEventListener("change", () => { S.useAi = !!aiChk.checked; });

    const importedPast = d.imported_past_headlines || [];
    const loadPastBtn = importedPast.length
      ? h("button", {
        type: "button",
        class: "btn line sm",
        onclick: () => {
          S.pastHeadlinesText = importedPast.join("\n");
          K.toast(`Loaded ${importedPast.length} headline(s) from ads_assets.csv.`, "ok");
          draw();
        },
      }, `Load Imported RSA (${importedPast.length})`)
      : null;

    const genBtn = h("button", {
      type: "button",
      class: "btn primary sm",
      disabled: !!S.busy,
      onclick: runGenerate,
    }, S.busy === "generate" ? "Generating..." : "Generate Google Copy Pack");

    return K.card({
      id: "cgc-gen",
      title: "Generate Google Ads Copy Pack",
      span: 12,
      sub: `Enforces <=30c headlines, <=90c descriptions, <=15c paths, <=25c/35c sitelinks & 70c Shopping titles`,
      tools: [
        typeSeg.el,
        h("label", { style: { display: "inline-flex", alignItems: "center", gap: "6px", fontSize: "12px", color: "var(--muted)", cursor: "pointer" } }, aiChk, h("span", null, "Write with AI")),
        genBtn,
      ],
      body: h("div", { class: "cgc-form" },
        h("div", { class: "cgc-form-row" },
          h("label", { class: "cgc-fl" }, h("span", null, "Product (Brand Brain)"), prodSel),
          h("label", { class: "cgc-fl" }, h("span", null, "Intent Tier"), tierSel),
          h("label", { class: "cgc-fl", style: { gridColumn: "span 2" } }, h("span", null, "Target Keywords"), kwIn),
          h("label", { class: "cgc-fl", style: { gridColumn: "span 2" } }, h("span", null, "Angle / Offer Override"), angleIn)),
        h("div", { style: { display: "grid", gap: "6px" } },
          h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" } },
            h("span", { style: { font: "500 11.5px var(--sans)", color: "var(--muted)" } }, "Past Headlines (optional, triggers automatic RSA gap & diff audit)"),
            loadPastBtn),
          pastTa)),
    });
  }

  function packHistoryBar(d, pack) {
    const packs = d.packs || [];
    const packSel = h("select", { class: "field sm", "aria-label": "Pack history" },
      packs.length
        ? packs.map((p) => h("option", { value: p.id, selected: pack && pack.id === p.id || null },
          `${p.campaign_type} · ${p.product || "Product"} · ${p.intent_tier} (${String(p.created_at || "").slice(0, 16)})`))
        : h("option", { value: "" }, "No packs generated yet"));
    packSel.addEventListener("change", () => {
      S.activePackId = packSel.value;
      S.serpH1 = 0;
      S.serpH2 = 2;
      S.serpH3 = 4;
      S.serpD1 = 0;
      draw();
    });

    const expUrl = pack ? `/api/desk/creative/google/export.csv?pack_id=${encodeURIComponent(pack.id)}` : "/api/desk/creative/google/export.csv";

    return h("div", { class: "cgc-bar" },
      h("div", { class: "cgc-bar-l" },
        h("strong", { style: { fontSize: "12.5px" } }, "Pack History"),
        packSel,
        pack ? K.chip(pack.business_name || d.business_name || "Brand", "neutral") : null),
      h("div", { class: "cgc-bar-r" },
        pack ? h("a", {
          class: "btn primary sm",
          href: expUrl,
          download: "google_ads_copy.csv",
        }, "Export Google Ads Editor CSV") : null));
  }

  function serpPreviewCard(d, pack) {
    const hls = pack.headlines || [];
    const descs = pack.descriptions || [];
    const sls = pack.sitelinks || [];
    const cos = pack.callouts || [];
    const dp = pack.display_paths || {};

    const h1 = hls[S.serpH1 % Math.max(1, hls.length)] || { text: pack.product || d.brand_name };
    const h2 = hls[S.serpH2 % Math.max(1, hls.length)] || { text: "Direct Storefront" };
    const h3 = hls[S.serpH3 % Math.max(1, hls.length)] || { text: "Order Direct" };
    const desc = descs[S.serpD1 % Math.max(1, descs.length)] || { text: "" };

    const devSeg = K.seg([
      { value: "desktop", label: "Desktop" },
      { value: "mobile", label: "Mobile" },
    ], S.serpDevice, (v) => { S.serpDevice = v; draw(); }, { small: true });

    const shuffleBtn = h("button", {
      type: "button",
      class: "btn line sm",
      onclick: () => {
        const n = Math.max(1, hls.length);
        S.serpH1 = (S.serpH1 + 1) % n;
        S.serpH2 = (S.serpH2 + 2) % n;
        S.serpH3 = (S.serpH3 + 3) % n;
        S.serpD1 = (S.serpD1 + 1) % Math.max(1, descs.length);
        draw();
      },
    }, "Rotate RSA Combo");

    const mkHlSel = (lbl, idxVal, onPick) => {
      const sel = h("select", { class: "field sm", "aria-label": lbl },
        hls.map((hl, i) => h("option", { value: String(i), selected: idxVal === i || null }, `H${i + 1}: ${noEmDash(hl.text)}`)));
      sel.addEventListener("change", () => { onPick(Number(sel.value) || 0); draw(); });
      return h("label", { class: "cgc-fl" }, h("span", null, lbl), sel);
    };

    const descSel = h("select", { class: "field sm", "aria-label": "Preview Description" },
      descs.map((ds, i) => h("option", { value: String(i), selected: S.serpD1 === i || null }, `D${i + 1}: ${noEmDash(ds.text).slice(0, 48)}...`)));
    descSel.addEventListener("change", () => { S.serpD1 = Number(descSel.value) || 0; draw(); });

    const domain = noEmDash(pack.domain || d.domain || "brand.example");
    const displayUrl = `${domain}/${dp.path1 || "shop"}/${dp.path2 || "direct"}`;
    const favChar = String(pack.business_name || d.brand_name || "B").trim().charAt(0).toUpperCase();

    return K.card({
      id: "cgc-serp",
      title: "Live Google Search SERP Ad Preview",
      span: 12,
      sub: "Interactive desktop & mobile ad preview with rotatable RSA headline slots",
      tools: [devSeg.el, shuffleBtn],
      body: h("div", { class: "cgc-serp-grid" },
        h("div", { class: ["cgc-serp-box", S.serpDevice === "mobile" && "is-mobile"] },
          h("div", { class: "cgc-serp-spon" }, "Sponsored"),
          h("div", { class: "cgc-serp-site" },
            h("span", { class: "cgc-serp-fav" }, favChar),
            h("div", null,
              h("div", { style: { fontWeight: 500, color: "var(--text)" } }, noEmDash(pack.business_name || d.brand_name || "Brand")),
              h("div", { class: "cgc-serp-url" }, `Ad · https://${displayUrl}`))),
          h("div", { class: "cgc-serp-hl" }, `${noEmDash(h1.text)} | ${noEmDash(h2.text)} | ${noEmDash(h3.text)}`),
          h("div", { class: "cgc-serp-desc" }, noEmDash(desc.text)),
          cos.length ? h("div", { class: "cgc-serp-callouts" },
            cos.map((c) => h("span", { class: "cgc-serp-co" }, noEmDash(c)))) : null,
          sls.length ? h("div", { class: "cgc-serp-sls" },
            sls.map((sl) => h("div", { class: "cgc-serp-sl" },
              h("b", null, noEmDash(sl.title)),
              h("small", null, noEmDash(sl.desc1))))) : null),
        h("div", { class: "cgc-serp-ctrls" },
          h("strong", { style: { fontSize: "12.5px" } }, "Customize Preview Combination"),
          mkHlSel("Position 1 (H1)", S.serpH1, (v) => { S.serpH1 = v; }),
          mkHlSel("Position 2 (H2)", S.serpH2, (v) => { S.serpH2 = v; }),
          mkHlSel("Position 3 (H3)", S.serpH3, (v) => { S.serpH3 = v; }),
          h("label", { class: "cgc-fl" }, h("span", null, "Description"), descSel),
          h("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap", paddingTop: "4px" } },
            K.chip(`Path 1: /${dp.path1 || ""}`, "neutral"),
            K.chip(`Path 2: /${dp.path2 || ""}`, "neutral")))),
    });
  }

  function velocityAndDiffStrip(d, pack) {
    const vel = d.asset_velocity || {};
    const stCnt = Number(vel.static_google_count || 0);
    const stTarget = Number(vel.static_target || 15);
    const stPct = Math.min(100, Math.round((stCnt / Math.max(1, stTarget)) * 100));

    const vdCnt = Number(vel.video_google_count || 0);
    const vdTarget = Number(vel.video_target || 5);
    const vdPct = Math.min(100, Math.round((vdCnt / Math.max(1, vdTarget)) * 100));

    const insights = (pack && pack.past_headline_insights) || {};
    const rationale = (pack && pack.upgrade_rationale) || insights.upgrade_rationale || [];

    return h("div", { class: "cgc-vel-grid" },
      h("section", { class: "cgc-vel-card" },
        h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" } },
          h("strong", { style: { fontSize: "13px" } }, "Cross-Platform PMax Creative Velocity"),
          h("div", { style: { display: "flex", gap: "6px" } },
            h("a", { class: "btn line sm", href: "#creative-static" }, "+ Static"),
            h("a", { class: "btn line sm", href: "#creative-video" }, "+ Video"))),
        h("div", { class: "cgc-vel-bars" },
          h("div", { class: "cgc-vel-row" },
            h("div", { class: "cgc-vel-top" },
              h("span", null, "Google / Cross-Platform Static Images (Target 15+)"),
              h("b", { class: "num" }, `${stCnt} / ${stTarget} (${vel.static_meta_count || 0} Meta)`)),
            h("div", { class: "cgc-bar-track" },
              h("div", { class: ["cgc-bar-fill", stCnt >= stTarget && "is-ok"], style: { width: `${stPct}%` } }))),
          h("div", { class: "cgc-vel-row" },
            h("div", { class: "cgc-vel-top" },
              h("span", null, "Google / YouTube Demand Gen Videos (Target 5+)"),
              h("b", { class: "num" }, `${vdCnt} / ${vdTarget} (${vel.video_meta_count || 0} Meta)`)),
            h("div", { class: "cgc-bar-track" },
              h("div", { class: ["cgc-bar-fill", vdCnt >= vdTarget && "is-ok"], style: { width: `${vdPct}%` } }))))),
      h("section", { class: "cgc-vel-card" },
        h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" } },
          h("strong", { style: { fontSize: "13px" } }, "Past-Headline Audit & Upgrade Diff"),
          insights.analyzed
            ? K.chip(`Audited ${insights.past_count || 0} past HL${insights.score != null ? ` (${insights.score}/100)` : ""}`, "good")
            : K.chip("Fresh Brand Brain Pack", "neutral")),
        rationale.length
          ? h("ul", { class: "cgc-diff-list" }, rationale.map((r) => h("li", null, noEmDash(r))))
          : h("p", { class: "muted", style: { fontSize: "12px" } }, "Paste past headlines above to audit length violations, weak lines, and angle gaps.")));
  }

  function headlinesAndDescriptionsCards(pack) {
    const hls = pack.headlines || [];
    const descs = pack.descriptions || [];

    const hlCard = K.card({
      id: "cgc-headlines",
      title: `15 RSA Headlines (<= 30 Chars)`,
      span: 6,
      sub: "Every headline is condensed cleanly at word boundaries with zero em dashes",
      tools: [
        h("button", {
          type: "button",
          class: "btn line sm",
          onclick: () => copyText(hls.map((x) => x.text).join("\n"), "All 15 headlines"),
        }, "Copy All 15"),
      ],
      body: h("div", { class: "cgc-tw" },
        h("table", { class: "led cgc-tbl" },
          h("thead", null, h("tr", null,
            h("th", null, "#"),
            h("th", null, "Headline"),
            h("th", { class: "n" }, "Chars"),
            h("th", null, "Angle"),
            h("th", null, "Pin"),
            h("th", null, "Copy"))),
          h("tbody", null, hls.map((hl, idx) => h("tr", null,
            h("td", { class: "num" }, String(idx + 1)),
            h("td", null, h("b", null, noEmDash(hl.text))),
            h("td", { class: "n" }, meterNode(hl.chars ?? String(hl.text || "").length, hl.limit || 30)),
            h("td", null, K.chip(noEmDash(hl.angle || "Angle"), "neutral")),
            h("td", null, K.chip(noEmDash(hl.pin || "Unpinned"), hl.pin && hl.pin !== "Unpinned" ? "good" : "line")),
            h("td", null, h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => copyText(hl.text, `Headline ${idx + 1}`),
            }, "Copy"))))))),
    });

    const descCard = K.card({
      id: "cgc-descriptions",
      title: `Descriptions (${descs.length} slots, <= 90 Chars)`,
      span: 6,
      sub: pack.campaign_type === "pmax_asset_group" ? "5 PMax descriptions" : "4 RSA search descriptions",
      tools: [
        h("button", {
          type: "button",
          class: "btn line sm",
          onclick: () => copyText(descs.map((x) => x.text).join("\n"), "All descriptions"),
        }, "Copy All"),
      ],
      body: h("div", { class: "cgc-tw" },
        h("table", { class: "led cgc-tbl" },
          h("thead", null, h("tr", null,
            h("th", null, "#"),
            h("th", null, "Description"),
            h("th", { class: "n" }, "Chars"),
            h("th", null, "Angle"),
            h("th", null, "Pin"),
            h("th", null, "Copy"))),
          h("tbody", null, descs.map((ds, idx) => h("tr", null,
            h("td", { class: "num" }, String(idx + 1)),
            h("td", null, noEmDash(ds.text)),
            h("td", { class: "n" }, meterNode(ds.chars ?? String(ds.text || "").length, ds.limit || 90)),
            h("td", null, K.chip(noEmDash(ds.angle || "Benefit"), "neutral")),
            h("td", null, K.chip(noEmDash(ds.pin || "Unpinned"), ds.pin && ds.pin !== "Unpinned" ? "good" : "line")),
            h("td", null, h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => copyText(ds.text, `Description ${idx + 1}`),
            }, "Copy"))))))),
    });

    return [hlCard, descCard];
  }

  function pmaxLongHeadlinesCard(pack) {
    const lhs = pack.long_headlines || [];
    return K.card({
      id: "cgc-long-hl",
      title: `PMax Long Headlines (5 slots, <= 90 Chars)`,
      span: 12,
      sub: `Business Name: ${noEmDash(pack.business_name || "")} (${String(pack.business_name || "").length}/25) · CTA: ${noEmDash(pack.cta_label || "Shop Now")}`,
      tools: [
        h("button", {
          type: "button",
          class: "btn line sm",
          onclick: () => copyText(lhs.map((x) => x.text).join("\n"), "Long headlines"),
        }, "Copy All 5"),
      ],
      body: h("div", { class: "cgc-tw" },
        h("table", { class: "led cgc-tbl" },
          h("thead", null, h("tr", null,
            h("th", null, "#"),
            h("th", null, "Long Headline"),
            h("th", { class: "n" }, "Chars"),
            h("th", null, "Angle"),
            h("th", null, "Copy"))),
          h("tbody", null, lhs.map((lh, idx) => h("tr", null,
            h("td", { class: "num" }, String(idx + 1)),
            h("td", null, h("b", null, noEmDash(lh.text))),
            h("td", { class: "n" }, meterNode(lh.chars ?? String(lh.text || "").length, lh.limit || 90)),
            h("td", null, K.chip(noEmDash(lh.angle || "Benefit"), "neutral")),
            h("td", null, h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => copyText(lh.text, `Long headline ${idx + 1}`),
            }, "Copy"))))))),
    });
  }

  function sitelinksAndCalloutsCard(pack) {
    const sls = pack.sitelinks || [];
    const cos = pack.callouts || [];

    return K.card({
      id: "cgc-extensions",
      title: "Sitelinks (4) & Callouts (4)",
      span: 12,
      sub: "Sitelink title <=25, desc1/desc2 <=35 · Callouts <=25",
      body: h("div", null,
        h("div", { class: "cgc-sl-grid" }, sls.map((sl, idx) => h("article", { class: "cgc-sl-card" },
          h("div", { class: "cgc-sl-head" },
            h("b", { style: { fontSize: "13px" } }, noEmDash(sl.title)),
            meterNode(String(sl.title || "").length, 25)),
          h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "6px", fontSize: "12px", color: "var(--text-2)" } },
            h("span", null, noEmDash(sl.desc1)),
            meterNode(String(sl.desc1 || "").length, 35)),
          h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "6px", fontSize: "12px", color: "var(--muted)" } },
            h("span", null, noEmDash(sl.desc2)),
            meterNode(String(sl.desc2 || "").length, 35)),
          h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "6px", paddingTop: "4px", borderTop: "1px solid var(--line)" } },
            h("code", { style: { fontSize: "11px", color: "var(--faint)" } }, noEmDash(sl.url_hint || "/")),
            h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => copyText(`${sl.title}\n${sl.desc1}\n${sl.desc2}`, `Sitelink ${idx + 1}`),
            }, "Copy"))))),
        h("div", { class: "cgc-co-grid" },
          h("span", { style: { font: "600 11.5px var(--sans)", color: "var(--muted)", textTransform: "uppercase" } }, "Callouts"),
          cos.map((co, idx) => h("div", { class: "cgc-co-item" },
            h("span", null, noEmDash(co)),
            meterNode(String(co || "").length, 25),
            h("button", {
              type: "button",
              class: "btn text sm",
              onclick: () => copyText(co, `Callout ${idx + 1}`),
            }, "Copy"))))),
    });
  }

  function shoppingTitlesCard(pack) {
    const titles = pack.shopping_titles || [];
    return K.card({
      id: "cgc-shopping",
      title: "Merchant Feed Shopping Titles (3 Variants, 70-Char Matching Zone)",
      span: 12,
      sub: "Key commercial attributes front-loaded inside first 70 chars (Product Type -> Material -> Colour -> Size -> Feature -> Brand)",
      body: h("div", { class: "cgc-shop-list" }, titles.map((t, idx) => {
        const clean = noEmDash(t || "");
        const z70 = clean.slice(0, 70);
        const rest = clean.slice(70);
        return h("div", { class: "cgc-shop-row" },
          h("div", { style: { flex: "1", minWidth: "240px" } },
            h("div", { style: { fontSize: "11px", fontWeight: 600, color: "var(--faint)", marginBottom: "4px" } }, `Variant ${idx + 1}`),
            h("div", { style: { fontSize: "13px", lineHeight: "1.45" } },
              h("span", { class: "cgc-zone70" }, z70),
              rest ? h("span", { class: "cgc-zone-mark" }, "70c") : null,
              rest ? h("span", { class: "cgc-zone-rest" }, rest) : null)),
          h("div", { style: { display: "flex", alignItems: "center", gap: "8px" } },
            meterNode(clean.length, 150),
            h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => copyText(clean, `Shopping title ${idx + 1}`),
            }, "Copy")));
      })),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const pack = activePack(d);

    const parts = [
      handoffBannerNode(),
      headerTakeaway(d, pack),
      generatorCard(d),
      packHistoryBar(d, pack),
    ].filter(Boolean);

    if (!pack) {
      parts.push(K.emptyState(null, {
        art: "search",
        title: "No Google Ad Copy Packs generated yet",
        hint: "Choose a pack type above and click Generate Google Copy Pack to build 15 <=30c headlines, descriptions, sitelinks, callouts, and 70c Shopping titles.",
        action: { label: "Generate Google Copy Pack", onClick: runGenerate },
      }));
      ROOT.replaceChildren(h("div", { class: "cgc-wrap" }, ...parts));
      return;
    }

    parts.push(
      serpPreviewCard(d, pack),
      velocityAndDiffStrip(d, pack),
      h("div", { class: "cgc-pair-grid" }, ...headlinesAndDescriptionsCards(pack)),
      pmaxLongHeadlinesCard(pack),
      sitelinksAndCalloutsCard(pack),
      shoppingTitlesCard(pack)
    );

    ROOT.replaceChildren(h("div", { class: "cgc-wrap" }, ...parts));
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
        title: "Could not load Google Ad Copy Studio",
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
    id: "creative-google",
    label: "Google Ad Copy",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "google ads rsa pmax headlines descriptions sitelinks callouts shopping copy",
  });
})();
