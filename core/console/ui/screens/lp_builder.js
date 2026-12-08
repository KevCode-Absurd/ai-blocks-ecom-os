/* URL Cloner & 5-Template D2C Funnel Builder (#lp-builder).
   Styles: screens/lp_builder.css (prefix lpb-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M3.5 9.5h17M9.5 9.5v10"/></svg>';
  const ABOUT = {
    title: "Landing Page & Funnel Builder",
    body: "AI writes each page and picks its sections and layout, then every line is checked against your Brand Brain facts. Pick a page kind (PDP, Story Advertorial, 5 Reasons Why, Product Finder Quiz, Offer LP) or copy the section order of a page you like. Live desktop and mobile preview, Shopify OS 2.0 export.",
  };

  const TEMPLATES = [
    { value: "pdp", label: "High-Converting PDP" },
    { value: "advertorial", label: "Advertorial Story Funnel" },
    { value: "five_reasons", label: "5 Reasons Why Listicle" },
    { value: "quiz", label: "Interactive Product Quiz" },
    { value: "offer_lp", label: "Campaign / Offer LP" },
  ];

  const S = {
    data: null,
    token: 0,
    mode: "generate",
    templateType: "pdp",
    designVariant: "B",
    product: "",
    avatar: "",
    title: "",
    goal: "",
    cloneUrl: "",
    cloneMode: "standard",
    useAi: true,
    activePageId: "",
    selectedSecId: "",
    secDraft: null,
    reviseNote: "",
    changeNote: "",
    changeSection: "",
    viewport: "desktop",
    previewNonce: 1,
    busy: "",
    cohSummary: null,
  };
  let ROOT = null, CTX = null, COH_PILL = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  function syncDraft(page) {
    if (!page) {
      S.activePageId = "";
      S.selectedSecId = "";
      S.secDraft = null;
      return;
    }
    S.activePageId = page.id;
    const secs = page.sections || [];
    const cur = secs.find((x) => x.id === S.selectedSecId) || secs[0] || null;
    S.selectedSecId = cur ? cur.id : "";
    S.secDraft = cur ? JSON.parse(JSON.stringify(cur)) : null;
  }

  async function reloadState() {
    S.data = await CTX.api("/api/desk/lp/builder/state", { fresh: true });
    const prods = S.data.products || [];
    if (!S.product) S.product = S.data.hero_product || (prods[0] && prods[0].name) || "";
    const pages = S.data.pages || [];
    if (pages.length) {
      const hit = pages.find((p) => p.id === S.activePageId) || pages[0];
      syncDraft(hit);
    } else {
      syncDraft(null);
    }
  }

  async function runGenerate() {
    S.busy = "gen";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/builder/generate", {
        method: "POST",
        body: {
          template_type: S.templateType,
          product: S.product,
          title: noEmDash(S.title.trim()),
          goal: noEmDash(S.goal.trim()),
          target_avatar: S.avatar,
          design_variant: S.designVariant,
          use_ai: !!S.useAi,
        },
      });
      if (res.page) S.activePageId = res.page.id;
      S.previewNonce += 1;
      await reloadState();
      const src = res.page?.copy_source === "ai" ? "written by AI, checked against Brand Brain" : "template draft, AI writing was not reachable";
      K.toast(`Built ${res.page?.template_type || "funnel"} page (${(res.page?.sections || []).length} sections, ${src}).`, res.page?.copy_source === "ai" ? "ok" : "warn");
    } catch (e) {
      K.toast(e.message || "Failed to generate page", "err");
    }
    S.busy = "";
    draw();
  }

  async function runClone() {
    if (!S.cloneUrl.trim()) {
      K.toast("Enter a reference URL to clone structure.", "warn");
      return;
    }
    S.busy = "clone";
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/builder/clone", {
        method: "POST",
        body: {
          source_url: S.cloneUrl.trim(),
          template_hint: S.templateType,
          use_ai: !!S.useAi,
          mode: S.cloneMode,
        },
      });
      if (res.page) S.activePageId = res.page.id;
      S.previewNonce += 1;
      await reloadState();
      K.toast(S.cloneMode === "faithful_mirror"
        ? `Built ${res.page?.title || "page"} in the same layout, colors and fonts as that page, with your own words.`
        : `Cloned structure into on-brand ${res.page?.title || "page"} (zero competitor text copied).`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not clone URL structure", "err");
    }
    S.busy = "";
    draw();
  }

  async function mutateSection(action, payload) {
    if (!S.activePageId) return;
    S.busy = action;
    draw();
    try {
      const res = await CTX.api("/api/desk/lp/builder/section", {
        method: "POST",
        body: { page_id: S.activePageId, action, payload },
      });
      S.previewNonce += 1;
      await reloadState();
      if (res.page) syncDraft(res.page);
      if (res.rewritten === false) K.toast(noEmDash((res.notes || [])[0] || "AI writing was not reachable, so nothing was rewritten."), "warn");
      else if (res.rewritten === true && res.page && res.page.copy_source === "ai_design") {
        S.changeNote = "";
        K.toast(noEmDash((res.notes || [])[0] || "Changed by AI and checked against Brand Brain."), "ok");
      } else if (res.rewritten === true) K.toast("Rewritten by AI and checked against Brand Brain.", "ok");
      else K.toast("Updated page section and refreshed preview.", "ok");
    } catch (e) {
      K.toast(e.message || "Section update failed", "err");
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
    const pages = d.pages || [];
    const emTot = pages.reduce((a, p) => a + Number(p.em_dash_count || 0), 0);
    COH_PILL = h("a", { class: "btn line sm coh-pill", href: "#coherence", hidden: true },
      h("i", { class: "coh-pill-dot", "aria-hidden": "true" }),
      h("span", null, "Coherence"));
    if (S.cohSummary) applyCoherencePill(COH_PILL, S.cohSummary);
    return K.takeaway({
      verdict: pages.length ? "good" : "neutral",
      status: `${pages.length} funnel page(s) · 0 em dashes`,
      say: `Grounded on ${d.brand_name || "Brand Brain"} catalog (${(d.products || []).length} SKUs) and ${d.assets_count || 0} local assets.`,
      numbers: [
        { id: "lpb-tot", label: "Pages Built", num: pages.length, fmt: fmt.num, sub: "5 templates + URL cloner" },
        { id: "lpb-skus", label: "Catalog SKUs", num: (d.products || []).length, fmt: fmt.num, sub: "Quiz & PDP grounded" },
        { id: "lpb-assets", label: "Brand Assets", num: Number(d.assets_count || 0), fmt: fmt.num, sub: "Bundled into HTML/Zip" },
        { id: "lpb-em", label: "Em Dashes", num: emTot, fmt: fmt.num, sub: "Enforced zero" },
      ],
      tools: [COH_PILL],
    });
  }

  function composerCard(d) {
    const modeSeg = K.seg([
      { value: "generate", label: "5 D2C Templates" },
      { value: "clone", label: "URL Structure Cloner" },
    ], S.mode, (v) => { S.mode = v; draw(); }, { small: true });

    const tmplSel = h("select", { class: "field sm" },
      TEMPLATES.map((t) => h("option", { value: t.value, selected: S.templateType === t.value || null }, t.label)));
    tmplSel.addEventListener("change", () => { S.templateType = tmplSel.value; draw(); });

    const prodSel = h("select", { class: "field sm" },
      ...(d.products || []).map((p) => h("option", { value: p.name, selected: S.product === p.name || null }, `${p.name}${p.price ? ` (${p.price})` : ""}`)),
      !(d.products || []).length ? h("option", { value: d.hero_product || "" }, d.hero_product || "Hero Product") : null);
    prodSel.addEventListener("change", () => { S.product = prodSel.value; });

    const avSel = h("select", { class: "field sm" },
      h("option", { value: "" }, "Primary Persona (Auto)"),
      ...(d.avatars || []).map((a) => h("option", { value: a.name, selected: S.avatar === a.name || null }, a.name)));
    avSel.addEventListener("change", () => { S.avatar = avSel.value; });

    const varSel = h("select", { class: "field sm" },
      [{ v: "B", l: "Design B: Modern DTC" }, { v: "A", l: "Design A: Editorial" }]
        .map((x) => h("option", { value: x.v, selected: S.designVariant === x.v || null }, x.l)));
    varSel.addEventListener("change", () => { S.designVariant = varSel.value; });

    const titleIn = h("input", { class: "field sm", type: "text", placeholder: "Optional page title...", value: S.title });
    titleIn.addEventListener("input", () => { S.title = titleIn.value; });

    const goalIn = h("input", { class: "field sm", type: "text", placeholder: "Campaign angle / offer goal...", value: S.goal });
    goalIn.addEventListener("input", () => { S.goal = goalIn.value; });

    const cloneIn = h("input", { class: "field sm", type: "url", placeholder: "https://competitor-or-inspiration.com/products/...", value: S.cloneUrl });
    cloneIn.addEventListener("input", () => { S.cloneUrl = cloneIn.value; });

    const mirrorChk = h("input", { type: "checkbox", checked: S.cloneMode === "faithful_mirror" || null });
    mirrorChk.addEventListener("change", () => { S.cloneMode = mirrorChk.checked ? "faithful_mirror" : "standard"; draw(); });
    const mirrorOpt = h("label", { class: "lpb-chk" },
      mirrorChk,
      K.label("Faithful mirror", "Keep that page's section order, colors, fonts and button shape as closely as we can. All words still come from your brand files. No text is copied from the page."));

    const aiChk = h("input", { type: "checkbox", checked: !!S.useAi });
    aiChk.addEventListener("change", () => { S.useAi = !!aiChk.checked; });

    const body = S.mode === "clone"
      ? h("div", { class: "lpb-form" },
        h("div", { class: "lpb-row" },
          h("label", { class: "lpb-fl", style: { gridColumn: "span 2" } }, h("span", null, "Reference URL (Extracts DOM hierarchy only, rebuilds strictly on-brand)"), cloneIn),
          S.cloneMode === "faithful_mirror" ? null : h("label", { class: "lpb-fl" }, h("span", null, "Template Hint"), tmplSel)),
        mirrorOpt)
      : h("div", { class: "lpb-form" },
        h("div", { class: "lpb-row" },
          h("label", { class: "lpb-fl" }, h("span", null, "Funnel Template"), tmplSel),
          h("label", { class: "lpb-fl" }, h("span", null, "Featured Product"), prodSel),
          h("label", { class: "lpb-fl" }, h("span", null, "Target Avatar"), avSel),
          S.templateType === "five_reasons" ? h("label", { class: "lpb-fl" }, h("span", null, "5-Reasons Design"), varSel) : null,
          h("label", { class: "lpb-fl" }, h("span", null, "Custom Title (Optional)"), titleIn),
          h("label", { class: "lpb-fl" }, h("span", null, "Angle / Goal"), goalIn)));

    return K.card({
      id: "lpb-composer",
      title: "Build On-Brand Funnel Page or Clone Structure",
      span: 12,
      tools: [
        modeSeg.el,
        h("label", { style: { display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "12px", color: "var(--muted)", cursor: "pointer" } }, aiChk, h("span", null, "Write with AI")),
        S.mode === "clone"
          ? h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runClone }, S.busy === "clone" ? "Cloning..." : "Clone Structure")
          : h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runGenerate }, S.busy === "gen" ? "Building..." : "Build Funnel Page"),
      ],
      body,
    });
  }

  function copySourceChip(page) {
    const src = page.copy_source || "template";
    if (src === "ai_design") return K.chip("Designed by AI, checked against Brand Brain", "good");
    if (src === "ai") return K.chip("Written by AI, checked against Brand Brain", "good");
    if (src === "mixed") return K.chip("Partly written by AI, checked against Brand Brain", "attention");
    return K.chip("Template draft", "attention");
  }

  function workbench(d) {
    const pages = d.pages || [];
    if (!pages.length) {
      return K.emptyState(null, {
        art: "box",
        title: "No landing pages built yet",
        hint: "Choose one of the 5 D2C funnel templates above (such as 5 Reasons Why or Interactive Product Quiz) or clone a reference URL structure.",
        action: { label: "Build Interactive Quiz Funnel", onClick: () => { S.templateType = "quiz"; runGenerate(); } },
      });
    }

    const active = pages.find((p) => p.id === S.activePageId) || pages[0];
    const secs = active.sections || [];
    const designed = active.copy_source === "ai_design" && !!active.design;
    const pageSel = h("select", { class: "field sm", style: { minWidth: "240px" } },
      pages.map((p) => h("option", { value: p.id, selected: p.id === active.id || null },
        `[${p.template_type}] ${noEmDash(p.title).slice(0, 44)}`)));
    pageSel.addEventListener("change", () => {
      const next = pages.find((p) => p.id === pageSel.value);
      if (next) { syncDraft(next); S.previewNonce += 1; draw(); }
    });

    const vpSeg = K.seg([
      { value: "desktop", label: "Desktop" },
      { value: "mobile", label: "Mobile (390px)" },
    ], S.viewport, (v) => { S.viewport = v; draw(); }, { small: true });

    const wbHead = h("div", { class: "lpb-wb-head" },
      h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
        pageSel,
        K.chip(active.template_type, "line"),
        K.chip(active.clone_mode === "faithful_mirror" ? "Faithful mirror" : (active.source_mode === "cloned_url" ? "Cloned Structure" : "Funnel Template"), "neutral"),
        copySourceChip(active)),
      h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
        vpSeg.el,
        h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, title: "Write the whole page again with AI, checked against Brand Brain", onclick: () => mutateSection("regenerate", {}) }, S.busy === "regenerate" ? (designed ? "Designing..." : "Rewriting...") : (designed ? "Design page again" : "Rewrite page with AI")),
        h("a", { class: "btn line sm", href: `/api/desk/lp/export?id=${encodeURIComponent(active.id)}&format=html`, download: `${active.slug || "page"}.html` }, "Download HTML"),
        h("a", { class: "btn primary sm", href: `/api/desk/lp/export?id=${encodeURIComponent(active.id)}&format=shopify`, download: `ecomos-${active.slug || "page"}-shopify-os2.zip` }, "Shopify OS 2.0 (.zip)")));

    const secList = h("div", { class: "lpb-secs" }, secs.map((sec, idx) => {
      const isCur = sec.id === S.selectedSecId;
      const isOn = sec.enabled !== false;
      return h("div", {
        class: ["lpb-sec-row", isCur && "active", !isOn && "off"],
        onclick: () => { S.selectedSecId = sec.id; S.secDraft = JSON.parse(JSON.stringify(sec)); draw(); },
      },
        h("div", { style: { minWidth: "0" } },
          h("strong", { style: { fontSize: "12.5px", display: "block" } }, noEmDash(sec.title || sec.type)),
          h("small", { class: "muted" }, noEmDash(sec.heading || sec.type).slice(0, 44))),
        h("div", { class: "lpb-sec-acts", onclick: (e) => e.stopPropagation() },
          h("button", { type: "button", class: "btn text sm", disabled: idx === 0 || !!S.busy, title: "Move up", onclick: () => mutateSection("reorder", { section_id: sec.id, direction: "up" }) }, "↑"),
          h("button", { type: "button", class: "btn text sm", disabled: idx === secs.length - 1 || !!S.busy, title: "Move down", onclick: () => mutateSection("reorder", { section_id: sec.id, direction: "down" }) }, "↓"),
          h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: () => mutateSection("toggle", { section_id: sec.id }) }, isOn ? "Hide" : "Show")));
    }));

    let editorNode = null;
    if (S.secDraft) {
      const dSec = S.secDraft;
      const mkIn = (lbl, key) => {
        const inp = h("input", { class: "field sm", type: "text", value: dSec[key] || "" });
        inp.addEventListener("input", () => { dSec[key] = inp.value; });
        return h("label", { class: "lpb-fl" }, h("span", null, lbl), inp);
      };
      const bodyTa = "body" in dSec ? (() => {
        const ta = h("textarea", { class: "lpb-ta" });
        ta.value = dSec.body || "";
        ta.addEventListener("input", () => { dSec.body = ta.value; });
        return h("label", { class: "lpb-fl" }, h("span", null, "Section Copy"), ta);
      })() : null;
      const subTa = "subheading" in dSec ? (() => {
        const ta = h("textarea", { class: "lpb-ta", style: { minHeight: "62px" } });
        ta.value = dSec.subheading || "";
        ta.addEventListener("input", () => { dSec.subheading = ta.value; });
        return h("label", { class: "lpb-fl" }, h("span", null, "Subheadline"), ta);
      })() : null;
      const revIn = h("input", { class: "field sm", type: "text", placeholder: "Revision note (e.g. shorter punchy hook)...", value: S.reviseNote });
      revIn.addEventListener("input", () => { S.reviseNote = revIn.value; });

      editorNode = h("div", { class: "lpb-ed" },
        h("strong", { style: { fontSize: "12.5px" } }, `Edit Section: ${noEmDash(dSec.title || dSec.id)}`),
        "heading" in dSec ? mkIn("Heading", "heading") : null,
        subTa,
        bodyTa,
        "cta_label" in dSec ? h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" } },
          mkIn("CTA Label", "cta_label"),
          "cta_url" in dSec ? mkIn("CTA URL", "cta_url") : null) : null,
        h("div", { style: { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" } },
          h("button", {
            type: "button",
            class: "btn primary sm",
            disabled: !!S.busy,
            onclick: () => mutateSection("edit", {
              section_id: dSec.id,
              heading: noEmDash(dSec.heading),
              subheading: noEmDash(dSec.subheading),
              body: noEmDash(dSec.body),
              cta_label: noEmDash(dSec.cta_label),
              cta_url: dSec.cta_url,
            }),
          }, S.busy === "edit" ? "Saving..." : "Save Section")),
        h("div", { style: { display: "grid", gridTemplateColumns: "1fr auto", gap: "6px", marginTop: "4px" } },
          revIn,
          h("button", {
            type: "button",
            class: "btn line sm",
            disabled: !!S.busy,
            onclick: () => mutateSection("revise", { section_id: dSec.id, instruction: noEmDash(S.reviseNote || "Make it sharper and more specific") }),
          }, "Rewrite with AI")));
    }

    const leftPane = designed ? designPane(active) : h("section", { class: "lpb-pane" },
      h("h3", { style: { fontSize: "13.5px" } }, `Sections (${secs.length})`),
      secList,
      editorNode);

    const previewUrl = `/api/desk/lp/preview?id=${encodeURIComponent(active.id)}&v=${S.previewNonce}`;
    const iframe = h("iframe", {
      class: ["lpb-iframe", S.viewport === "mobile" && "mobile"],
      src: previewUrl,
      title: active.title || "Landing Page Preview",
    });

    const rightPane = h("section", { class: "lpb-pane" },
      h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" } },
        h("h3", { style: { fontSize: "13.5px" } }, "Live Isolated Preview"),
        h("a", { class: "btn text sm", href: previewUrl, target: "_blank", rel: "noopener" }, "Open Tab ↗")),
      h("div", { class: "lpb-frame-wrap" }, iframe));

    const notes = designed ? [] : (active.copy_notes || []).slice(-4);
    const notesNode = notes.length
      ? h("div", { class: "muted", style: { fontSize: "12px", display: "grid", gap: "2px" } },
        ...notes.map((n) => h("span", null, noEmDash(n))))
      : null;

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } },
      wbHead,
      notesNode,
      h("div", { class: "lpb-wb-grid" }, leftPane, rightPane));
  }

  // A page the AI designed itself: no fixed sections to edit. The owner describes a change and AI redesigns it.
  function designPane(active) {
    const d = active.design || {};
    const list = (items, tone) => h("ul", { style: { margin: "0", paddingLeft: "18px", display: "grid", gap: "2px", fontSize: "12px" }, class: tone || "muted" },
      ...items.map((n) => h("li", null, noEmDash(n))));
    const notes = (d.notes || active.copy_notes || []).slice(0, 6);
    const warnings = d.design_warnings || [];
    const removed = d.removed || [];
    const parts = (d.sections || []).filter(Boolean);
    if (S.changeSection && !parts.includes(S.changeSection)) S.changeSection = "";

    const secSel = h("select", { class: "field sm" },
      h("option", { value: "", selected: !S.changeSection || null }, "Whole page"),
      ...parts.map((name) => h("option", { value: name, selected: name === S.changeSection || null }, `Only the ${name} part`)));
    secSel.addEventListener("change", () => { S.changeSection = secSel.value; });
    const ta = h("textarea", { class: "lpb-ta", style: { minHeight: "78px" }, placeholder: "For example: make the photo bigger, move the price under the heading, use a darker background." });
    ta.value = S.changeNote || "";
    ta.addEventListener("input", () => { S.changeNote = ta.value; });
    const send = () => {
      const text = noEmDash(S.changeNote).trim();
      if (!text) { K.toast("Describe the change you want first.", "warn"); return; }
      const payload = { instruction: text };
      if (S.changeSection) payload.section_id = S.changeSection;
      mutateSection("revise", payload);
    };

    return h("section", { class: "lpb-pane", style: { display: "grid", gap: "10px", alignContent: "start" } },
      h("h3", { style: { fontSize: "13.5px" } }, "Designed by AI"),
      h("p", { class: "muted", style: { fontSize: "12px", margin: "0" } },
        "AI chose the layout, colours and words. Brand Brain checked the facts, prices and claims and your brand's own design rules."),
      d.design_notes ? h("div", { style: { fontSize: "12px" } }, h("strong", null, "Designer's idea: "), noEmDash(d.design_notes)) : null,
      warnings.length ? h("div", { style: { display: "grid", gap: "4px" } },
        h("strong", { style: { fontSize: "12.5px" } }, "Check these against your brand"),
        list(warnings, "")) : null,
      notes.length ? h("div", { style: { display: "grid", gap: "4px" } },
        h("strong", { style: { fontSize: "12.5px" } }, "What the check did"),
        list(notes)) : null,
      removed.length ? h("small", { class: "muted" }, `${removed.length} unsafe item${removed.length === 1 ? " was" : "s were"} taken out (scripts, outside links or images not from your store).`) : null,
      h("label", { class: "lpb-fl" }, h("span", null, "Describe a change"), ta),
      h("div", { style: { display: "grid", gridTemplateColumns: "1fr auto", gap: "6px" } },
        secSel,
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: send },
          S.busy === "revise" ? "Changing..." : "Change with AI")));
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    ROOT.replaceChildren(h("div", { class: "lpb-wrap" },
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
        title: "Could not load Landing Page Builder",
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
    id: "lp-builder",
    label: "Landing Pages",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "landing page pdp advertorial five reasons quiz funnel clone shopify liquid zip",
  });
})();
