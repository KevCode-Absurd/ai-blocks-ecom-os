/* On-Brand Content, Comparison & Interactive Free-Tool Studio (#seo-content).
   "Send to store as a draft" makes an UNPUBLISHED Shopify page or blog post after the owner confirms
   (POST /api/desk/seo/content/publish); it never publishes live. Styles: screens/seo_content.css (prefix sc-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5L14 3.5z"/><path d="M14 3.5V8.5h5M8.5 13h7M8.5 16.5h5"/></svg>';
  const ABOUT = {
    title: "SEO & AEO Content Studio",
    body: "Write on-brand articles, comparisons, buying guides, free tools, collection FAQs and page refreshes from your brand facts.",
  };

  const FORMATS = [
    { value: "blog_post", label: "AEO Blog Post" },
    { value: "comparison", label: "Brand vs Competitor" },
    { value: "alternatives", label: "Best Alternatives" },
    { value: "buying_guide", label: "Buying / Styling Guide" },
    { value: "free_tool", label: "Free Interactive Tool" },
    { value: "programmatic_batch", label: "Programmatic Batch" },
    { value: "collection_copy_faq", label: "Collection + FAQ" },
    { value: "page_refresh", label: "Page Refresh" },
  ];

  const S = {
    data: null,
    token: 0,
    contentType: "blog_post",
    topic: "",
    keyword: "",
    product: "",
    competitor: "",
    targetUrl: "",
    useAi: true,
    activeAssetId: "",
    editDraft: null,
    editCodeMode: "markdown",
    previewTab: "preview",
    busy: "",
    sendKind: {},
  };
  let ROOT = null, CTX = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  async function copyText(text, label = "Code") {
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

  function syncDraftFromAsset(asset) {
    if (!asset) {
      S.editDraft = null;
      return;
    }
    S.activeAssetId = asset.id;
    S.editDraft = {
      id: asset.id,
      title: asset.title || "",
      meta_title: asset.meta_title || "",
      meta_description: asset.meta_description || "",
      target_keyword: asset.target_keyword || "",
      status: asset.status || "draft",
      markdown: asset.markdown || "",
      html: asset.html || "",
    };
    S.editCodeMode = asset.content_type === "free_tool" ? "html" : "markdown";
  }

  async function reloadState() {
    S.data = await CTX.api("/api/desk/seo/content/state", { fresh: true });
    const prods = S.data.products || [];
    if (!S.product) S.product = S.data.hero_product || (prods[0] && prods[0].name) || "";
    const comps = S.data.competitors || [];
    if (!S.competitor && comps[0]) S.competitor = comps[0].name || "";

    // Check cross-screen handoff from SEO Audit or AEO Competitor Map
    try {
      const refRaw = sessionStorage.getItem("aib-seo-refresh-target");
      if (refRaw) {
        sessionStorage.removeItem("aib-seo-refresh-target");
        const ref = JSON.parse(refRaw);
        S.contentType = "page_refresh";
        S.targetUrl = ref.url || "";
        if (ref.title) S.topic = `Refresh: ${ref.title}`;
      }
      const prefRaw = sessionStorage.getItem("aib-seo-content-prefill");
      if (prefRaw) {
        sessionStorage.removeItem("aib-seo-content-prefill");
        const pf = JSON.parse(prefRaw);
        if (pf.content_type) S.contentType = pf.content_type;
        if (pf.competitor) S.competitor = pf.competitor;
        if (pf.topic) S.topic = pf.topic;
        if (pf.target_url) S.targetUrl = pf.target_url;
      }
    } catch (e) { /* noop */ }

    const assets = S.data.assets || [];
    if (assets.length) {
      const cur = assets.find((a) => a.id === S.activeAssetId) || assets[0];
      syncDraftFromAsset(cur);
    } else {
      syncDraftFromAsset(null);
    }
  }

  async function runGenerate() {
    S.busy = "gen";
    draw();
    try {
      const res = await CTX.api("/api/desk/seo/content/generate", {
        method: "POST",
        body: {
          content_type: S.contentType,
          topic: noEmDash(S.topic.trim()),
          target_keyword: noEmDash(S.keyword.trim()),
          product: S.product,
          competitor: S.competitor,
          target_url: S.targetUrl.trim(),
          use_ai: !!S.useAi,
        },
      });
      await reloadState();
      if (res.asset) syncDraftFromAsset(res.asset);
      K.toast(`Done. Score ${res.asset?.quality_scorecard?.overall_score || 0}/100.`, "ok");
    } catch (e) {
      K.toast(e.message || "Content generation failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function runSave() {
    if (!S.editDraft) return;
    S.busy = "save";
    draw();
    try {
      const patch = {
        title: noEmDash(S.editDraft.title),
        meta_title: noEmDash(S.editDraft.meta_title),
        meta_description: noEmDash(S.editDraft.meta_description),
        target_keyword: noEmDash(S.editDraft.target_keyword),
        status: S.editDraft.status,
      };
      if (S.editCodeMode === "html") patch.html = noEmDash(S.editDraft.html);
      else patch.markdown = noEmDash(S.editDraft.markdown);

      const res = await CTX.api("/api/desk/seo/content/save", {
        method: "POST",
        body: { asset_id: S.editDraft.id, patch },
      });
      await reloadState();
      if (res.asset) syncDraftFromAsset(res.asset);
      K.toast("Saved. Score updated.", "ok");
    } catch (e) {
      K.toast(e.message || "Could not save edits", "err");
    }
    S.busy = "";
    draw();
  }

  // Blog-style formats go to a blog as a post; the rest become a page. The owner can switch before sending.
  const PAGE_TYPES = ["collection_copy_faq", "free_tool", "page_refresh"];
  const SEND_BAR = { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" };
  const defaultKind = (a) => (PAGE_TYPES.includes(a.content_type) ? "page" : "article");

  async function sendDraft(active, kind) {
    const what = kind === "page" ? "page" : "blog post";
    const ok = window.confirm(`Send "${noEmDash(active.title)}" to Shopify as a hidden ${what}?\n\n`
      + "Nothing goes live. Save your edits first.");
    if (!ok) return;
    S.busy = "send";
    draw();
    try {
      const res = await CTX.api("/api/desk/seo/content/publish", { method: "POST", body: { asset_id: active.id, kind, confirm: true } });
      await reloadState();
      if (res.asset) syncDraftFromAsset(res.asset);
      K.toast(res.already ? "This draft is already in your store." : "Draft made in your store. It is not published.", "ok");
    } catch (e) {
      K.toast(e.message || "Could not send the draft", "err");
    }
    S.busy = "";
    draw();
  }

  function storeDraftBar(d, active) {
    const sp = d.store_publish || {};
    const dr = active.shopify_draft;
    if (dr && dr.id) {
      return h("div", { class: "sc-send", style: SEND_BAR },
        h("a", { class: "btn line sm", href: dr.admin_url, target: "_blank", rel: "noopener noreferrer" }, "Draft in your store"),
        h("small", { class: "muted" }, `Unpublished ${dr.kind === "page" ? "page" : "blog post"}${dr.blog ? ` in ${dr.blog}` : ""}`),
        K.help("Publish it in Shopify when you are happy with it."));
    }
    if (!sp.ready) {
      const reason = noEmDash(sp.reason || "");
      if (sp.platform && sp.platform !== "shopify") {
        return h("div", { class: "sc-send", style: SEND_BAR },
          h("small", { class: "muted" }, "Your store is not on Shopify. Download instead."), reason ? K.help(reason) : null);
      }
      const redraw = async () => { try { await reloadState(); } catch (e) { /* keep the last state */ } draw(); };
      return h("div", { class: "sc-send", style: SEND_BAR },
        h("small", { class: "muted" }, "Send drafts to Shopify"),
        K.setup.button("shopify", { onDone: redraw }), reason ? K.help(reason) : null);
    }
    const kind = S.sendKind[active.id] || defaultKind(active);
    const kindSel = h("select", { class: "field sm", "aria-label": "Send as", disabled: !sp.ready },
      h("option", { value: "article", selected: kind === "article" || null }, "Blog post"),
      h("option", { value: "page", selected: kind === "page" || null }, "Page"));
    kindSel.addEventListener("change", () => { S.sendKind[active.id] = kindSel.value; });
    return h("div", { class: "sc-send", style: SEND_BAR },
      kindSel,
      h("button", { type: "button", class: "btn primary sm", disabled: !sp.ready || !!S.busy, title: sp.ready ? null : (sp.reason || null),
        onclick: () => sendDraft(active, S.sendKind[active.id] || defaultKind(active)) },
        S.busy === "send" ? "Sending..." : "Send to store as a draft"),
      h("small", { class: "muted" }, "Makes a hidden draft. Nothing goes live."));
  }

  function headerTakeaway(d) {
    const assets = d.assets || [];
    const avg = assets.length
      ? Math.round(assets.reduce((a, x) => a + Number(x.quality_scorecard?.overall_score || 0), 0) / assets.length)
      : 0;
    const sch = assets.filter((x) => x.quality_scorecard?.schema_valid).length;
    const emTot = assets.reduce((a, x) => a + Number(x.quality_scorecard?.em_dash_count || 0), 0);

    return K.takeaway({
      verdict: assets.length ? "good" : "neutral",
      status: `${assets.length} asset(s)`,
      say: "",
      numbers: [
        { id: "sc-tot", label: "Assets made", num: assets.length, fmt: fmt.num, help: "8 formats to pick from." },
        { id: "sc-avg", label: "Avg quality score", value: assets.length ? `${avg}/100` : "-", help: "AI search, Google search and brand voice." },
        { id: "sc-sch", label: "Schema ready", num: sch, fmt: fmt.num, help: "Article, FAQPage or Tool markup that checks out." },
        { id: "sc-em", label: "Em dashes found", num: emTot, fmt: fmt.num, help: "Should stay at 0." },
      ],
    });
  }

  function composerCard(d) {
    const fmtSel = h("select", { class: "field sm" },
      FORMATS.map((f) => h("option", { value: f.value, selected: S.contentType === f.value || null }, f.label)));
    fmtSel.addEventListener("change", () => { S.contentType = fmtSel.value; draw(); });

    const prodSel = h("select", { class: "field sm" },
      ...(d.products || []).map((p) => h("option", { value: p.name, selected: S.product === p.name || null }, `${p.name}${p.price ? ` (${p.price})` : ""}`)),
      !(d.products || []).length ? h("option", { value: d.hero_product || "" }, d.hero_product || "Hero Product") : null);
    prodSel.addEventListener("change", () => { S.product = prodSel.value; });

    const comps = d.competitors || [];
    const compSel = h("select", { class: "field sm" },
      comps.length ? comps.map((c) => h("option", { value: c.name, selected: S.competitor === c.name || null }, c.name))
        : h("option", { value: "" }, "Generic Market Alternatives"));
    compSel.addEventListener("change", () => { S.competitor = compSel.value; });

    const topicIn = h("input", { class: "field sm", type: "text", placeholder: "Title / angle (optional)...", value: S.topic });
    topicIn.addEventListener("input", () => { S.topic = topicIn.value; });

    const kwIn = h("input", { class: "field sm", type: "text", placeholder: "Target keyword...", value: S.keyword });
    kwIn.addEventListener("input", () => { S.keyword = kwIn.value; });

    const urlIn = h("input", { class: "field sm", type: "text", placeholder: "Stale URL (for Page Refresh)...", value: S.targetUrl });
    urlIn.addEventListener("input", () => { S.targetUrl = urlIn.value; });

    const aiSw = h("span", { style: { display: "inline-flex", alignItems: "center", fontSize: "12px", color: "var(--muted)" } });
    UI.charts.toggle(aiSw, { on: !!S.useAi, label: "Write with AI", onChange: (on) => { S.useAi = !!on; } });

    // pages the audit flagged as stale: one pick list instead of a row of URL buttons
    const rcList = d.refresh_candidates || [];
    const rcSel = S.contentType === "page_refresh" && rcList.length ? h("select", { class: "field sm", "aria-label": "Pages the audit flagged" },
      h("option", { value: "" }, "Pick a page the audit flagged"),
      rcList.slice(0, 4).map((rc) => h("option", { value: rc.url, selected: rc.url === S.targetUrl || null }, rc.url))) : null;
    if (rcSel) rcSel.addEventListener("change", () => {
      const rc = rcList.find((x) => x.url === rcSel.value); if (!rc) return;
      S.targetUrl = rc.url; S.topic = `Refresh: ${rc.title}`; draw();
    });

    return K.card({
      id: "sc-composer",
      title: "Write a page or tool",
      help: "Pick a format and product, then Generate. Write with AI off uses the fact-only template.",
      span: 12,
      tools: [
        aiSw,
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runGenerate },
          S.busy === "gen" ? "Generating..." : "Generate Asset"),
      ],
      body: h("div", { class: "sc-form" },
        h("div", { class: "sc-form-row" },
          h("label", { class: "sc-fl" }, h("span", null, "Format"), fmtSel),
          h("label", { class: "sc-fl" }, h("span", null, "Product"), prodSel),
          h("label", { class: "sc-fl" }, h("span", null, "Competitor"), compSel),
          h("label", { class: "sc-fl" }, h("span", null, "Target Keyword"), kwIn),
          h("label", { class: "sc-fl", style: { gridColumn: "span 2" } }, h("span", null, "Topic / Title Focus"), topicIn),
          S.contentType === "page_refresh" ? h("label", { class: "sc-fl", style: { gridColumn: "span 2" } }, h("span", null, "Target URL"), urlIn) : null,
          rcSel ? h("label", { class: "sc-fl", style: { gridColumn: "span 2" } }, h("span", null, "From the audit"), rcSel) : null)),
    });
  }

  function workbench(d) {
    const assets = d.assets || [];
    if (!assets.length || !S.editDraft) {
      return K.emptyState(null, {
        art: "box",
        title: "Nothing written yet",
        hint: "Pick a format above and click Generate Asset.",
        action: { label: "Make a free tool", onClick: () => { S.contentType = "free_tool"; runGenerate(); } },
      });
    }

    const active = assets.find((a) => a.id === S.activeAssetId) || assets[0];
    const draft = S.editDraft;
    const sc = active.quality_scorecard || {};

    const assetSel = h("select", { class: "field sm", style: { minWidth: "240px" } },
      assets.map((a) => h("option", { value: a.id, selected: a.id === active.id || null },
        `[${a.content_type}] ${noEmDash(a.title).slice(0, 48)}`)));
    assetSel.addEventListener("change", () => {
      const next = assets.find((a) => a.id === assetSel.value);
      if (next) { syncDraftFromAsset(next); draw(); }
    });

    const wbHead = h("div", { class: "sc-wb-head" },
      h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
        assetSel,
        K.chip(`${sc.overall_score || 0}/100 Score`, (sc.overall_score || 0) >= 80 ? "good" : "attention"),
        K.chip(draft.status || "draft", draft.status === "ready" ? "good" : "neutral")),
      h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
        K.menuBtn({ label: "Download", items: [
          ["html", "HTML", `${active.slug || "asset"}.html`],
          ["md", "Markdown", `${active.slug || "asset"}.md`],
          ["shopify_json", "Shopify JSON", `${active.slug || "asset"}-shopify.json`],
        ].map(([f, label, name]) => ({ label, onClick: () => {
          const a = h("a", { href: `/api/desk/seo/content/export?asset_id=${encodeURIComponent(active.id)}&format=${f}`, download: name, style: { display: "none" } });
          document.body.append(a); a.click(); a.remove();
        } })) })));

    // Left Editor Pane
    const mkIn = (lbl, key) => {
      const inp = h("input", { class: "field sm", type: "text", value: draft[key] || "" });
      inp.addEventListener("input", () => { draft[key] = inp.value; });
      return h("label", { class: "sc-fl" }, h("span", null, lbl), inp);
    };
    const stSel = h("select", { class: "field sm" },
      ["draft", "reviewed", "ready"].map((st) => h("option", { value: st, selected: draft.status === st || null }, st)));
    stSel.addEventListener("change", () => { draft.status = stSel.value; });

    const codeToggle = K.seg([
      { value: "markdown", label: "Markdown" },
      { value: "html", label: "HTML / Tool Code" },
    ], S.editCodeMode, (v) => { S.editCodeMode = v; draw(); }, { small: true });

    const codeTa = h("textarea", { class: "sc-ta" });
    codeTa.value = S.editCodeMode === "html" ? (draft.html || "") : (draft.markdown || "");
    codeTa.addEventListener("input", () => {
      if (S.editCodeMode === "html") draft.html = codeTa.value;
      else draft.markdown = codeTa.value;
    });

    const leftPane = h("section", { class: "sc-pane" },
      h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" } },
        h("h3", { style: { fontSize: "13.5px" } }, "Editor & Metadata"),
        codeToggle.el),
      h("div", { style: { display: "grid", gridTemplateColumns: "1fr 130px", gap: "8px" } },
        mkIn("Title", "title"),
        h("label", { class: "sc-fl" }, h("span", null, "Status"), stSel)),
      h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" } },
        mkIn("Target Keyword", "target_keyword"),
        mkIn("Meta Title", "meta_title")),
      mkIn("Meta Description", "meta_description"),
      codeTa,
      h("div", { style: { display: "flex", gap: "8px", justifyContent: "space-between", alignItems: "center" } },
        h("button", { type: "button", class: "btn text sm", onclick: () => copyText(S.editCodeMode === "html" ? draft.html : draft.markdown, "Content") }, "Copy code"),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runSave },
          S.busy === "save" ? "Saving..." : "Save Edits")));

    // Right Preview & Inspector Pane
    const prevTabs = [
      { value: "preview", label: "Live Preview" },
      { value: "jsonld", label: "JSON-LD" },
      { value: "scorecard", label: `Scorecard (${sc.overall_score || 0})` },
    ];
    if ((active.variants || []).length) {
      prevTabs.splice(2, 0, { value: "variants", label: `Variants (${active.variants.length})` });
    }
    const prevSeg = K.seg(prevTabs, S.previewTab, (v) => { S.previewTab = v; draw(); }, { small: true });

    let rightBody = null;
    if (S.previewTab === "preview") {
      const iframe = h("iframe", {
        class: "sc-iframe",
        sandbox: "allow-scripts",
        title: active.title || "Preview",
      });
      iframe.srcdoc = noEmDash(S.editCodeMode === "html" ? (draft.html || "") : (active.html || ""));
      rightBody = iframe;
    } else if (S.previewTab === "jsonld") {
      const ldStr = JSON.stringify(active.json_ld || {}, null, 2);
      rightBody = h("div", { style: { display: "grid", gap: "8px" } },
        h("div", { style: { display: "flex", justifyContent: "flex-end" } },
          h("button", { type: "button", class: "btn line sm", onclick: () => copyText(ldStr, "JSON-LD") }, "Copy JSON-LD")),
        h("pre", { class: "sc-pre" }, noEmDash(ldStr)));
    } else if (S.previewTab === "variants") {
      const vars = active.variants || [];
      rightBody = h("div", { class: "sc-tw" },
        h("table", { class: "t" },
          h("thead", null, h("tr", null, h("th", null, "Variant Title"), h("th", null, "Keyword"), h("th", null, "SKU"), h("th", null, "Use Case"))),
          h("tbody", null, vars.map((v) => h("tr", null,
            h("td", null, noEmDash(v.title)),
            h("td", null, noEmDash(v.target_keyword)),
            h("td", null, noEmDash(v.product)),
            h("td", null, noEmDash(v.use_case)))))));
    } else {
      const checks = sc.checks || [];
      const links = active.internal_links || [];
      rightBody = h("div", { style: { display: "grid", gap: "12px" } },
        h("div", { class: "sc-checks" }, checks.map((c) => h("div", { class: "sc-chk-row" },
          h("div", null, h("strong", null, c.label), c.detail ? K.help(noEmDash(c.detail)) : null),
          K.chip(c.passed ? "Pass" : "Needs Fix", c.passed ? "good" : "bad")))),
        links.length ? h("div", null,
          h("strong", { style: { fontSize: "12px", display: "block", marginBottom: "6px" } }, `Internal Brand Links (${links.length})`),
          h("ul", { style: { margin: "0", paddingLeft: "18px", fontSize: "12px", display: "grid", gap: "4px" } },
            links.map((lk) => h("li", null, h("a", { href: lk.url, target: "_blank", rel: "noopener" }, lk.anchor), ` (${lk.type})`)))) : null);
    }

    const rightPane = h("section", { class: "sc-pane" },
      h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" } },
        h("h3", { style: { fontSize: "13.5px" } }, "Preview & Schema"),
        prevSeg.el),
      rightBody);

    // Who wrote it: the owner's AI model, or the fact-only template when no model answered.
    const notes = (active.copy_notes || []).map(noEmDash);
    const sourceLine = active.copy_source
      ? h("div", { class: "muted", style: { fontSize: "12px" } },
        h("span", null, active.copy_source === "ai" ? "Written by AI, checked against your facts" : "Fact-only template, read it closely"),
        K.help([active.copy_source === "ai" ? `Model: ${noEmDash(active.copy_model || "your copywriting model")}.` : "Not written by AI.",
          ...notes.slice(0, 6)].join(" ")))
      : null;

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } },
      wbHead,
      storeDraftBar(d, active),
      sourceLine,
      h("div", { class: "sc-wb-grid" }, leftPane, rightPane));
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    ROOT.replaceChildren(h("div", { class: "sc-wrap" },
      headerTakeaway(d),
      composerCard(d),
      workbench(d)));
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
        title: "Could not load Content Studio",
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
    id: "seo-content",
    label: "Content Studio",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "seo content blog comparison alternatives buying guide free tool calculator programmatic shopify draft send to store",
  });
})();
