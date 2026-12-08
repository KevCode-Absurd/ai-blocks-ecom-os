/* Influencers & Creator Marketing (#creative-influencers):
   3 tabs: Discover Creators -> Analyze & Script -> Deals & Contracts (pipeline status, CPM/CPA, HTML/MD contracts).
   Styles: screens/creative_influencers.css (prefix cin-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19c.6-3.2 2.9-4.8 5.5-4.8s4.9 1.6 5.5 4.8"/><circle cx="17.5" cy="9.5" r="2.3"/><path d="M16.5 14.5c2 .3 3.6 1.7 4 4.5"/></svg>';
  const ABOUT = {
    title: "Influencers & Creator Desk",
    body: "Discover ICP-matched creators, diagnose creator review style and auto-match catalog SKUs with tailored scripts, track deal economics (CPM, CPA, ROAS), and generate usage-rights contracts.",
  };

  const STATUS_LABEL = {
    discovered: "Discovered",
    shortlisted: "Shortlisted",
    outreach_sent: "Outreach Drafted",
    contracted: "Contracted",
    filmed: "Filmed",
    live: "Live",
  };

  const S = {
    data: null,
    token: 0,
    tab: "discover",
    niche: "",
    platform: "instagram",
    minFollowers: 5000,
    maxFollowers: 250000,
    limit: 10,
    anHandle: "",
    anPlatform: "instagram",
    anProduct: "",
    anNotes: "",
    dealForm: {
      handle: "",
      creator_name: "",
      platform: "instagram",
      product: "",
      status: "shortlisted",
      fee: 10000,
      product_cost: 1200,
      expected_views: 25000,
      projected_revenue: 35000,
      usage_rights_days: 90,
      whitelisting: true,
      deliverables: "1x 30s Reel + 1x cutdown + 30d whitelisting",
    },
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
    S.data = await CTX.api("/api/desk/creative/influencers/state", { fresh: true });
    if (!S.dealForm.product) {
      const prods = S.data.products || [];
      S.dealForm.product = S.data.hero_product || (prods[0] && prods[0].name) || "";
    }
  }

  async function runDiscover() {
    S.busy = "discover";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/influencers/discover", {
        method: "POST",
        body: {
          niche: noEmDash(S.niche.trim()),
          platform: S.platform,
          min_followers: Number(S.minFollowers || 5000),
          max_followers: Number(S.maxFollowers || 250000),
          limit: Number(S.limit || 10),
        },
      });
      await reloadState();
      K.toast(`Discovered ${(res.creators || []).length} creators (${res.source || "brand_brain"}).`, "ok");
    } catch (e) {
      K.toast(e.message || "Discovery failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function runAnalyze() {
    if (!S.anHandle.trim()) {
      K.toast("Enter a creator handle or profile URL first.", "warn");
      return;
    }
    S.busy = "analyze";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/influencers/analyze", {
        method: "POST",
        body: {
          handle_or_url: S.anHandle.trim(),
          platform: S.anPlatform,
          sample_notes: noEmDash(S.anNotes.trim()),
          product_override: S.anProduct,
        },
      });
      await reloadState();
      const an = res.analysis || {};
      K.toast(`Analyzed ${an.handle || S.anHandle}: matched ${an.matched_product || "SKU"}.`, "ok");
    } catch (e) {
      K.toast(e.message || "Analysis failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function saveDeal(payload, msg = "Deal saved.") {
    S.busy = "deal";
    draw();
    try {
      await CTX.api("/api/desk/creative/influencers/deal", {
        method: "POST",
        body: { deal: payload },
      });
      await reloadState();
      K.toast(msg, "ok");
    } catch (e) {
      K.toast(e.message || "Could not save deal", "err");
    }
    S.busy = "";
    draw();
  }

  async function generateAndMaybePreview(dealId, { preview = false } = {}) {
    S.busy = `contract_${dealId}`;
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/influencers/contract", {
        method: "POST",
        body: { deal_id: dealId },
      });
      await reloadState();
      K.toast("Usage-rights agreement generated.", "ok");
      if (preview) openContractPreview(res);
    } catch (e) {
      K.toast(e.message || "Contract generation failed", "err");
    }
    S.busy = "";
    draw();
  }

  function renderContractMdDom(md) {
    const box = h("div", { class: "cin-contract-doc" });
    let ul = null;
    for (const raw of String(md || "").split(/\r?\n/)) {
      const ln = raw.trim();
      if (!ln) { ul = null; continue; }
      if (ln === "---") { ul = null; box.append(h("hr", { style: { border: "0", borderTop: "1px solid var(--line)", margin: "4px 0" } })); continue; }
      if (ln.startsWith("# ")) { ul = null; box.append(h("h1", null, noEmDash(ln.slice(2)))); continue; }
      if (ln.startsWith("## ")) { ul = null; box.append(h("h2", null, noEmDash(ln.slice(3)))); continue; }
      if (ln.startsWith("- ")) {
        if (!ul) { ul = h("ul"); box.append(ul); }
        ul.append(h("li", null, noEmDash(ln.slice(2).replace(/\*\*/g, ""))));
        continue;
      }
      ul = null;
      box.append(h("p", null, noEmDash(ln)));
    }
    return box;
  }

  function openContractPreview(contractRes) {
    const dealId = contractRes.deal_id;
    const md = contractRes.contract_md || "";
    UI.modal({
      title: `Creator Agreement - ${contractRes.handle || dealId}`,
      body(el) {
        el.append(renderContractMdDom(md));
      },
      actions: [
        { label: "Copy Markdown", kind: "line", onClick: () => { copyText(md, "Contract Markdown"); return false; } },
        {
          label: "Download HTML",
          kind: "primary",
          onClick: () => {
            window.open(`/api/desk/creative/influencers/contract?deal_id=${encodeURIComponent(dealId)}&format=html`, "_blank");
            return false;
          },
        },
        {
          label: "Download MD",
          kind: "line",
          onClick: () => {
            window.open(`/api/desk/creative/influencers/contract?deal_id=${encodeURIComponent(dealId)}&format=md`, "_blank");
            return false;
          },
        },
        { label: "Close", kind: "text" },
      ],
    });
  }

  function headerTakeaway(d) {
    const creators = d.creators || [];
    const analyses = d.analyses || [];
    const deals = d.deals || [];
    const contracts = d.contracts || [];
    const contracted = deals.filter((x) => ["contracted", "filmed", "live"].includes(x.status)).length;
    const prov = d.providers || {};
    const srcLbl = prov.apify ? "Apify live" : prov.firecrawl ? "Firecrawl live" : "Brand Brain ICP discovery";

    return K.takeaway({
      verdict: deals.length ? "good" : "neutral",
      status: `${contracted} contracted/live · ${srcLbl}`,
      say: `Creator workflow synced with ${d.brand_name || "Brand Brain"} catalog & guardrails.`,
      numbers: [
        { id: "cin-cr", label: "Discovered", num: creators.length, fmt: fmt.num, sub: "Ranked by ICP fit" },
        { id: "cin-an", label: "Analyzed", num: analyses.length, fmt: fmt.num, sub: "SKU matched + scripted" },
        { id: "cin-dl", label: "Deals", num: deals.length, fmt: fmt.num, sub: `${contracted} contracted/live` },
        { id: "cin-ct", label: "Contracts", num: contracts.length, fmt: fmt.num, sub: "HTML & MD ready" },
      ],
    });
  }

  function discoverTab(d) {
    const nicheInp = h("input", { class: "field sm", type: "text", placeholder: "Niche / category (e.g. ceramic coffee rituals, skincare)...", value: S.niche });
    nicheInp.addEventListener("input", () => { S.niche = nicheInp.value; });

    const platSel = h("select", { class: "field sm" },
      ["instagram", "youtube", "tiktok"].map((p) => h("option", { value: p, selected: S.platform === p || null }, p.charAt(0).toUpperCase() + p.slice(1))));
    platSel.addEventListener("change", () => { S.platform = platSel.value; });

    const minInp = h("input", { class: "field sm num", type: "number", min: "500", step: "500", value: String(S.minFollowers) });
    minInp.addEventListener("input", () => { S.minFollowers = Number(minInp.value) || 5000; });

    const maxInp = h("input", { class: "field sm num", type: "number", min: "1000", step: "5000", value: String(S.maxFollowers) });
    maxInp.addEventListener("input", () => { S.maxFollowers = Number(maxInp.value) || 250000; });

    const filterCard = K.card({
      id: "cin-disc-filter",
      title: "Discover ICP-Matched Creators",
      span: 12,
      sub: `Searches via Apify / Firecrawl when configured or Brand Brain ICP templates for ${d.hero_product || d.brand_name}`,
      tools: [
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runDiscover },
          S.busy === "discover" ? "Discovering..." : "Discover Creators"),
      ],
      body: h("div", { class: "cin-form-row" },
        h("label", { class: "cin-fl", style: { gridColumn: "span 2" } }, h("span", null, "Niche / Keywords"), nicheInp),
        h("label", { class: "cin-fl" }, h("span", null, "Platform"), platSel),
        h("label", { class: "cin-fl" }, h("span", null, "Min Followers"), minInp),
        h("label", { class: "cin-fl" }, h("span", null, "Max Followers"), maxInp)),
    });

    const creators = d.creators || [];
    const cards = creators.length
      ? h("div", { class: "cin-grid" }, creators.map((cr) => h("article", { class: "cin-card" },
        h("div", { class: "cin-ch" },
          h("div", null,
            h("div", { class: "cin-handle" }, cr.handle),
            h("div", { class: "cin-sub" }, `${cr.name || ""} · ${cr.platform || "instagram"}`)),
          h("span", { class: "cin-score num" }, `${cr.fit_score || 0}/100 Fit`)),
        h("div", { class: "cin-kpis" },
          h("div", { class: "cin-kpi" }, h("small", null, "Followers"), h("b", { class: "num" }, fmt.num(cr.followers))),
          h("div", { class: "cin-kpi" }, h("small", null, "Engagement"), h("b", { class: "num" }, `${cr.engagement_rate || 0}%`)),
          h("div", { class: "cin-kpi" }, h("small", null, "Est. Fee"), h("b", null, cr.estimated_fee_range || "-"))),
        h("div", { style: { fontSize: "12px", color: "var(--text-2)" } }, noEmDash(cr.audience_overlap_rationale || "")),
        h("div", { style: { fontSize: "11.5px", color: "var(--muted)" } }, h("b", null, "Pitch: "), noEmDash(cr.suggested_pitch_angle || "")),
        h("div", { class: "cin-foot" },
          h("button", {
            type: "button",
            class: "btn primary sm",
            disabled: !!S.busy,
            onclick: () => saveDeal({
              handle: cr.handle,
              creator_name: cr.name,
              platform: cr.platform,
              product: d.hero_product || ((d.products && d.products[0] && d.products[0].name) || ""),
              status: "shortlisted",
              fee: cr.estimated_fee_mid || 5000,
              expected_views: Math.max(5000, Math.round((cr.followers || 15000) * 0.35)),
              notes: cr.suggested_pitch_angle || "",
            }, `Shortlisted ${cr.handle} into Deals.`),
          }, "Shortlist"),
          h("button", {
            type: "button",
            class: "btn line sm",
            onclick: () => {
              S.anHandle = cr.handle;
              S.anPlatform = cr.platform || "instagram";
              S.anNotes = `${cr.bio || ""} ${cr.niche || ""}`.trim();
              S.tab = "analyze";
              draw();
            },
          }, "Analyze & Script →")))))
      : K.emptyState(null, {
        art: "search",
        title: "No discovered creators yet",
        hint: "Enter a niche or leave blank to use your Brand Brain category, then click Discover Creators.",
        action: { label: "Discover Creators", onClick: runDiscover },
      });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, filterCard, cards);
  }

  function analyzeTab(d) {
    const hInp = h("input", { class: "field sm", type: "text", placeholder: "@creator_handle or https://instagram.com/...", value: S.anHandle });
    hInp.addEventListener("input", () => { S.anHandle = hInp.value; });

    const platSel = h("select", { class: "field sm" },
      ["instagram", "youtube", "tiktok"].map((p) => h("option", { value: p, selected: S.anPlatform === p || null }, p.charAt(0).toUpperCase() + p.slice(1))));
    platSel.addEventListener("change", () => { S.anPlatform = platSel.value; });

    const prods = d.products || [];
    const prodSel = h("select", { class: "field sm" },
      h("option", { value: "" }, "Auto-match best catalog SKU"),
      ...prods.map((p) => h("option", { value: p.name, selected: S.anProduct === p.name || null }, `${p.name}${p.price ? ` (${p.price})` : ""}`)));
    prodSel.addEventListener("change", () => { S.anProduct = prodSel.value; });

    const notesTa = h("textarea", { class: "cin-ta", placeholder: "Paste sample video caption, bio, tone notes (e.g. 'fast honest unboxing, morning kitchen vibe, dry wit')..." });
    notesTa.value = S.anNotes;
    notesTa.addEventListener("input", () => { S.anNotes = notesTa.value; });

    const formCard = K.card({
      id: "cin-an-form",
      title: "Analyze Creator Style & Match Catalog SKU",
      span: 12,
      tools: [
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runAnalyze },
          S.busy === "analyze" ? "Analyzing..." : "Analyze & Script"),
      ],
      body: h("div", { class: "cin-form" },
        h("div", { class: "cin-form-row" },
          h("label", { class: "cin-fl", style: { gridColumn: "span 2" } }, h("span", null, "Creator Handle or Profile URL"), hInp),
          h("label", { class: "cin-fl" }, h("span", null, "Platform"), platSel),
          h("label", { class: "cin-fl" }, h("span", null, "Product Override"), prodSel)),
        h("label", { class: "cin-fl" }, h("span", null, "Sample Notes / Review Style"), notesTa)),
    });

    const analyses = d.analyses || [];
    const latest = analyses[0] || null;
    if (!latest) {
      return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, formCard,
        K.emptyState(null, { art: "inbox", title: "No creator analysis yet", hint: "Analyze any handle above to diagnose style, match the best product, and generate a custom script + hooks." }));
    }

    const sp = latest.style_profile || {};
    const hooks = latest.hooks || [];
    const saveFromAnalysis = () => {
      saveDeal({
        handle: latest.handle,
        creator_name: latest.handle.replace(/^@/, ""),
        platform: latest.platform || "instagram",
        product: latest.matched_product,
        status: "shortlisted",
        fee: 10000,
        expected_views: 25000,
        deliverables: (latest.deliverables_checklist || []).slice(0, 2).join(" + ") || "1x 30s Reel + 30d whitelisting",
        notes: latest.match_rationale || "",
      }, `Saved deal for ${latest.handle} (${latest.matched_product}).`).then(() => { S.tab = "deals"; draw(); });
    };

    const diagCard = K.card({
      id: "cin-an-diag",
      title: `${latest.handle} - Style & SKU Match`,
      span: 12,
      sub: `${latest.platform} · ${latest.source}`,
      tools: [
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: saveFromAnalysis }, "Save Deal →"),
      ],
      body: h("div", { class: "cin-diag" },
        h("dl", { class: "cin-kv" },
          h("div", { class: "cin-kv-item" }, h("dt", null, "Hook Speed"), h("dd", null, noEmDash(sp.hook_speed || ""))),
          h("div", { class: "cin-kv-item" }, h("dt", null, "Humor & Warmth"), h("dd", null, noEmDash(sp.humor_warmth || ""))),
          h("div", { class: "cin-kv-item" }, h("dt", null, "Production Feel"), h("dd", null, noEmDash(sp.production_feel || ""))),
          h("div", { class: "cin-kv-item" }, h("dt", null, `Matched Product (${latest.match_score || 0}/100)`), h("dd", null, latest.matched_product || ""))),
        h("p", { style: { fontSize: "12.5px", color: "var(--text-2)" } }, noEmDash(latest.match_rationale || "")),
        (latest.talking_points && latest.talking_points.length) ? h("div", null,
          h("strong", { style: { fontSize: "12px", display: "block", marginBottom: "4px" } }, "Talking Points"),
          h("ul", { style: { margin: "0", paddingLeft: "18px", fontSize: "12px", color: "var(--text-2)", display: "grid", gap: "4px" } },
            latest.talking_points.map((tp) => h("li", null, noEmDash(tp))))) : null),
    });

    const scriptCard = K.card({
      id: "cin-an-script",
      title: "Generated Custom Script & Hooks",
      span: 12,
      tools: [
        h("button", { type: "button", class: "btn line sm", onclick: () => copyText(latest.custom_script || "", "Creator script") }, "Copy Script"),
      ],
      body: h("div", { class: "cin-diag" },
        hooks.length ? h("div", { class: "cin-hook-list" },
          h("strong", { style: { fontSize: "12px" } }, "Opening Hook Variants"),
          ...hooks.map((hk, i) => h("div", { class: "cin-hook" },
            h("span", null, `${i + 1}. ${noEmDash(hk)}`),
            h("button", { type: "button", class: "btn line sm", onclick: () => copyText(hk, `Hook ${i + 1}`) }, "Copy")))) : null,
        h("strong", { style: { fontSize: "12px" } }, "Full Creator Script"),
        h("pre", { class: "cin-pre" }, noEmDash(latest.custom_script || ""))),
    });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } },
      formCard,
      h("div", { class: "cin-an-grid" }, diagCard, scriptCard));
  }

  function dealsTab(d) {
    const df = S.dealForm;
    const statuses = d.deal_statuses || ["discovered", "shortlisted", "outreach_sent", "contracted", "filmed", "live"];
    const contractsByDeal = Object.fromEntries((d.contracts || []).map((c) => [c.deal_id, c]));

    const mkIn = (label, key, type = "text") => {
      const inp = h("input", { class: ["field sm", type === "number" && "num"], type, value: df[key] == null ? "" : String(df[key]) });
      inp.addEventListener("input", () => { df[key] = type === "number" ? (inp.value === "" ? 0 : Number(inp.value)) : inp.value; });
      return h("label", { class: "cin-fl" }, h("span", null, label), inp);
    };
    const stSel = h("select", { class: "field sm" },
      statuses.map((s) => h("option", { value: s, selected: df.status === s || null }, STATUS_LABEL[s] || s)));
    stSel.addEventListener("change", () => { df.status = stSel.value; });

    const newDealCard = K.card({
      id: "cin-deal-add",
      title: "Add Creator Deal",
      span: 12,
      tools: [
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy,
          onclick: () => {
            if (!String(df.handle || "").trim()) { K.toast("Enter a creator handle.", "warn"); return; }
            saveDeal({ ...df }, "Deal added to pipeline.");
          },
        }, S.busy === "deal" ? "Saving..." : "Save Deal"),
      ],
      body: h("div", { class: "cin-form" },
        h("div", { class: "cin-form-row" },
          mkIn("Handle (@creator)", "handle"),
          mkIn("Product", "product"),
          h("label", { class: "cin-fl" }, h("span", null, "Pipeline Status"), stSel),
          mkIn("Creator Fee", "fee", "number"),
          mkIn("Product Cost", "product_cost", "number"),
          mkIn("Expected Views", "expected_views", "number"),
          mkIn("Projected Revenue", "projected_revenue", "number"),
          mkIn("Usage Rights (days)", "usage_rights_days", "number"))),
    });

    const deals = d.deals || [];
    const listNode = deals.length
      ? h("div", { class: "cin-deals" }, deals.map((dl) => {
        const ctr = contractsByDeal[dl.id] || null;
        const statusSel = h("select", { class: "field sm", "aria-label": `Status for ${dl.handle}` },
          statuses.map((s) => h("option", { value: s, selected: dl.status === s || null }, STATUS_LABEL[s] || s)));
        statusSel.addEventListener("change", () => {
          saveDeal({ id: dl.id, handle: dl.handle, status: statusSel.value }, `Updated ${dl.handle} status to ${STATUS_LABEL[statusSel.value] || statusSel.value}.`);
        });

        const estCpa = dl.projected_cpa != null ? fmt.inr(dl.projected_cpa) : (dl.total_cost ? fmt.inr(dl.total_cost / Math.max(1, (dl.expected_views || 15000) * 0.002)) : "0");

        return h("article", { class: "cin-deal" },
          h("div", { class: "cin-deal-top" },
            h("div", null,
              h("div", { class: "cin-handle" }, `${dl.handle} · ${dl.creator_name || ""}`),
              h("div", { class: "cin-sub" }, `${dl.product || d.hero_product || "Catalog"} · ${dl.platform || "instagram"} · ${dl.usage_rights_days || 90}d usage · ${dl.whitelisting ? "Whitelisting ON" : "Organic only"}`)),
            h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
              statusSel)),
          h("div", { class: "cin-deal-metrics" },
            h("div", { class: "cin-kpi" }, h("small", null, "Creator Fee"), h("b", { class: "num" }, fmt.inrFull(dl.fee))),
            h("div", { class: "cin-kpi" }, h("small", null, "Total Cost"), h("b", { class: "num" }, fmt.inrFull(dl.total_cost))),
            h("div", { class: "cin-kpi" }, h("small", null, "Expected Views"), h("b", { class: "num" }, fmt.num(dl.expected_views))),
            h("div", { class: "cin-kpi" }, h("small", null, "Projected CPM"), h("b", { class: "num" }, fmt.inrFull(dl.effective_cpm))),
            h("div", { class: "cin-kpi" }, h("small", null, "Projected CPA"), h("b", { class: "num" }, estCpa)),
            h("div", { class: "cin-kpi" }, h("small", null, "Projected ROAS"), h("b", { class: "num" }, dl.projected_roas != null ? `${dl.projected_roas}×` : "-"))),
          dl.deliverables ? h("div", { style: { fontSize: "12px", color: "var(--muted)" } }, h("b", null, "Deliverables: "), noEmDash(dl.deliverables)) : null,
          h("div", { class: "cin-foot" },
            h("button", {
              type: "button",
              class: ctr ? "btn line sm" : "btn primary sm",
              disabled: !!S.busy,
              onclick: () => generateAndMaybePreview(dl.id, { preview: true }),
            }, S.busy === `contract_${dl.id}` ? "Generating..." : (ctr ? "Regenerate & Preview Contract" : "Generate Contract")),
            ctr ? h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => openContractPreview(ctr),
            }, "Preview Contract") : null,
            ctr ? h("a", {
              class: "btn line sm",
              href: `/api/desk/creative/influencers/contract?deal_id=${encodeURIComponent(dl.id)}&format=html`,
              download: ctr.filename_html || "creator-agreement.html",
            }, "Download HTML") : null,
            ctr ? h("a", {
              class: "btn line sm",
              href: `/api/desk/creative/influencers/contract?deal_id=${encodeURIComponent(dl.id)}&format=md`,
              download: ctr.filename_md || "creator-agreement.md",
            }, "Download MD") : null));
      }))
      : K.emptyState(null, { art: "inbox", title: "No creator deals yet", hint: "Shortlist a creator from Discover or add a deal above." });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, newDealCard, listNode);
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const tabsSeg = K.seg([
      { value: "discover", label: `Discover Creators (${(d.creators || []).length})` },
      { value: "analyze", label: `Analyze & Script (${(d.analyses || []).length})` },
      { value: "deals", label: `Deals & Contracts (${(d.deals || []).length})` },
    ], S.tab, (v) => { S.tab = v; draw(); });

    let body = null;
    if (S.tab === "discover") body = discoverTab(d);
    else if (S.tab === "analyze") body = analyzeTab(d);
    else body = dealsTab(d);

    ROOT.replaceChildren(h("div", { class: "cin-wrap" },
      headerTakeaway(d),
      h("div", { class: "cin-bar" }, tabsSeg.el),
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
        title: "Could not load Influencers Desk",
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
    id: "creative-influencers",
    label: "Influencers",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "influencer creator discover analyze script deal contract whitelisting usage rights",
  });
})();
