/* Static Ads Studio (#creative-static): 4 workflows (Static Sprint, Recreate Winner, PDP 12-Slot, Photoshoot),
   awareness stage & layout cards, inline image rendering, prompt copying, and Launch Studio handoff.
   Styles: screens/creative_static.css (prefix cst-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><circle cx="9" cy="10" r="1.7"/><path d="m4.5 17 4.8-4.4a1.2 1.2 0 0 1 1.6.1l2.8 2.8 2.2-2a1.2 1.2 0 0 1 1.6.1l3 3"/></svg>';
  const ABOUT = {
    title: "Static Ads Studio",
    body: "Generate Brand-Brain-grounded static ad batches, winner recreations, PDP 12-slot galleries, and campaign photoshoots. Render with Gemini/OpenAI or copy prompts directly, then stage into Launch.",
  };

  const WORKFLOWS = [
    { value: "static_sprint", label: "Static Sprint" },
    { value: "recreate_winner", label: "Recreate Winner" },
    { value: "pdp_factory", label: "PDP 12-Slot" },
    { value: "photoshoot", label: "Photoshoot" },
  ];
  const COUNTS = [5, 10, 20, 50];
  const PLATFORMS = [
    { value: "meta", label: "Meta" },
    { value: "google", label: "Google PMax / YouTube" },
    { value: "both", label: "Both" },
  ];
  const PLATFORM_LABELS = {
    meta: "Meta",
    google: "Google",
    both: "Meta + Google",
  };

  const S = {
    data: null,
    token: 0,
    mode: "static_sprint",
    platform: "meta",
    count: 10,
    product: "",
    avatar: "",
    referenceId: "",
    angle: "",
    batchFilter: "all",
    search: "",
    selected: new Set(),
    busy: "",
    cardBusy: {},
  };
  let ROOT = null, CTX = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  async function copyText(text, label = "Prompt") {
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
    S.data = await CTX.api("/api/desk/creative/static/state", { fresh: true });
    const prods = S.data.products || [];
    if (!S.product) {
      S.product = S.data.hero_product || (prods[0] && prods[0].name) || "";
    }
  }

  async function runGenerate() {
    S.busy = "generate";
    draw();
    try {
      const countVal = S.mode === "pdp_factory" && S.count === 10 ? 12 : Number(S.count || 10);
      const res = await CTX.api("/api/desk/creative/static/generate", {
        method: "POST",
        body: {
          mode: S.mode,
          platform: S.platform,
          count: countVal,
          product: S.product || undefined,
          avatar: S.avatar || undefined,
          reference_id: S.mode === "recreate_winner" ? (S.referenceId || undefined) : undefined,
          angle: noEmDash(S.angle.trim()),
        },
      });
      await reloadState();
      if (res.batch && res.batch.id) {
        S.batchFilter = res.batch.id;
        S.selected.clear();
        for (const it of res.items || []) S.selected.add(it.id);
      }
      K.toast(`Generated ${(res.items || []).length} static ad concept(s).`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not generate static batch", "err");
    }
    S.busy = "";
    draw();
  }

  function openPromptFallbackModal(item, res) {
    UI.modal({
      title: `Prompts Ready - ${item.layout_type || "Static Ad"}`,
      body(el) {
        el.append(
          h("p", { class: "muted", style: { marginBottom: "10px", fontSize: "12.5px" } },
            res.reason || "No image provider API key configured. Copy either prompt below into Gemini Imagen / GPT Image."),
          h("div", { class: "cst-prompt-box" },
            h("strong", { style: { fontSize: "12px" } }, "Nano Banana / Gemini Imagen Prompt"),
            h("pre", { class: "cst-prompt-pre" }, noEmDash(item.prompt_nano_banana)),
            h("strong", { style: { fontSize: "12px" } }, "GPT Image 1 Prompt"),
            h("pre", { class: "cst-prompt-pre" }, noEmDash(item.prompt_gpt_image)))
        );
      },
      actions: [
        { label: "Copy Nano Banana", kind: "primary", onClick: () => { copyText(item.prompt_nano_banana, "Nano Banana prompt"); return false; } },
        { label: "Copy GPT Image", kind: "line", onClick: () => { copyText(item.prompt_gpt_image, "GPT Image prompt"); return false; } },
        { label: "Close", kind: "text" },
      ],
    });
  }

  async function renderItemImage(item) {
    S.cardBusy[item.id] = "rendering";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/static/render", {
        method: "POST",
        body: { item_id: item.id, provider: "auto" },
      });
      await reloadState();
      if (res.ok) {
        K.toast(`Rendered image via ${res.provider || "AI"}.`, "ok");
      } else if (res.status === "prompt_only") {
        K.toast("Offline mode: prompts ready to copy.", "warn");
        openPromptFallbackModal(item, res);
      } else {
        K.toast(res.error || "Render failed", "err");
      }
    } catch (e) {
      K.toast(e.message || "Render failed", "err");
    }
    delete S.cardBusy[item.id];
    draw();
  }

  async function sendToLaunch(ids) {
    const picked = Array.isArray(ids) ? ids.filter(Boolean) : [ids].filter(Boolean);
    if (!picked.length) {
      K.toast("Select at least one static card first.", "warn");
      return;
    }
    S.busy = "launch";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/static/to_launch", {
        method: "POST",
        body: { item_ids: picked },
      });
      await reloadState();
      K.toast(`Staged ${picked.length} static ad(s) to Launch Studio (draft ${res.draft_id}).`, "ok", {
        action: {
          label: "Open Launch →",
          onClick: () => {
            try {
              if (res.draft_id) localStorage.setItem("aib-launch-draft", res.draft_id);
              if (res.draft) sessionStorage.setItem("aib-studio-proposal", JSON.stringify({ draft: res.draft }));
            } catch (err) { /* noop */ }
            CTX.go("#launch");
          },
        },
      });
    } catch (e) {
      K.toast(e.message || "Could not send to Launch", "err");
    }
    S.busy = "";
    draw();
  }

  function openImageModal(item) {
    UI.modal({
      title: `${item.layout_type || "Static Ad"} - ${item.headline || ""}`,
      body(el) {
        el.append(
          h("img", { class: "cst-modal-img", src: item.rendered_image_url, alt: item.headline || "Static ad" }),
          h("div", { class: "cst-meta" },
            h("span", null, `${item.awareness_stage} · ${item.aspect_ratio} · Provider: ${item.render_provider || "AI"}`))
        );
      },
      actions: [{ label: "Close", kind: "primary" }],
    });
  }

  function headerTakeaway(d) {
    const items = d.items || [];
    const renderedCount = items.filter((x) => x.render_status === "rendered").length;
    const launchCount = items.filter((x) => x.sent_to_launch).length;
    const prov = d.providers || {};
    const provLbl = (prov.gemini_imagen || prov.openai_gpt_image) ? "Render API ready" : "Prompt-ready (no image key)";
    const selCount = [...S.selected].filter((id) => items.some((x) => x.id === id)).length;

    return K.takeaway({
      verdict: items.length ? "good" : "neutral",
      status: `${(d.batches || []).length} batches · ${provLbl}`,
      say: `Brand Brain ${String(d.brain_hash || "").slice(0, 8)} grounded across ${d.brand_name || "brand"}.`,
      numbers: [
        { id: "cst-total", label: "Concepts", num: items.length, fmt: fmt.num, sub: `${(d.batches || []).length} batch(es)` },
        { id: "cst-rendered", label: "Rendered PNGs", num: renderedCount, fmt: fmt.num, sub: provLbl },
        { id: "cst-launch", label: "Sent to Launch", num: launchCount, fmt: fmt.num, sub: "Draft bundles staged" },
        { id: "cst-assets", label: "Product Refs", num: Number((d.assets && d.assets.image_count) || 0), fmt: fmt.num, sub: d.hero_product || "Catalog" },
      ],
      tools: [
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy || selCount === 0,
          onclick: () => sendToLaunch([...S.selected]),
        }, S.busy === "launch" ? "Staging..." : `Send Selected to Launch (${selCount})`),
      ],
    });
  }

  function generatorCard(d) {
    const modeSeg = K.seg(WORKFLOWS, S.mode, (v) => { S.mode = v; draw(); }, { small: true });

    const platSel = h("select", { class: "field sm", "aria-label": "Target Platform" },
      PLATFORMS.map((p) => h("option", { value: p.value, selected: S.platform === p.value || null }, p.label)));
    platSel.addEventListener("change", () => { S.platform = platSel.value || "meta"; draw(); });

    const countSel = h("select", { class: "field sm", "aria-label": "Batch count" },
      COUNTS.map((n) => h("option", { value: String(n), selected: Number(S.count) === n || null },
        `${n} concepts${n === 50 ? " (Sprint Max)" : ""}`)));
    countSel.addEventListener("change", () => { S.count = Number(countSel.value) || 10; });

    const prods = d.products || [];
    const prodOpts = prods.length
      ? prods.map((p) => p.name).filter(Boolean)
      : (d.hero_product ? [d.hero_product] : ["Hero Product"]);
    const prodSel = h("select", { class: "field sm", "aria-label": "Product" },
      prodOpts.map((nm) => h("option", { value: nm, selected: S.product === nm || null }, nm)));
    prodSel.addEventListener("change", () => { S.product = prodSel.value; });

    const avs = d.avatars || [];
    const avSel = h("select", { class: "field sm", "aria-label": "Customer Avatar" },
      h("option", { value: "" }, "Default Primary Avatar"),
      ...avs.map((a) => h("option", { value: a.name, selected: S.avatar === a.name || null }, a.name)));
    avSel.addEventListener("change", () => { S.avatar = avSel.value; });

    const winners = d.winning_ads || [];
    const winSel = S.mode === "recreate_winner" ? h("select", { class: "field sm", "aria-label": "Winning Ad Reference" },
      h("option", { value: "" }, winners.length ? "Rotate All Brand Brain Winners" : "Historical Winner DNA"),
      ...winners.map((w) => h("option", { value: w.title || "", selected: S.referenceId === (w.title || "") || null },
        `${w.title || "Winner"}${w.format ? ` (${w.format})` : ""}`))) : null;
    if (winSel) winSel.addEventListener("change", () => { S.referenceId = winSel.value; });

    const angleInp = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "Optional angle / hook focus (e.g. 'morning ritual heat retention')...",
      value: S.angle,
    });
    angleInp.addEventListener("input", () => { S.angle = angleInp.value; });

    const palette = d.palette || d.colors || [];
    const palBar = palette.length ? h("div", { class: "cst-pal" },
      h("span", { style: { font: "600 11px var(--sans)", color: "var(--faint)", textTransform: "uppercase" } }, "Brand Palette"),
      ...palette.slice(0, 6).map((c) => h("span", { class: "cst-swatch" },
        h("i", { style: { background: c.hex || "#888" } }),
        h("span", null, `${c.name || c.hex} (${c.hex})`)))) : null;

    const genBtn = h("button", {
      type: "button",
      class: "btn primary sm",
      disabled: !!S.busy,
      onclick: runGenerate,
    }, S.busy === "generate" ? "Generating..." : (S.mode === "pdp_factory" ? "Generate PDP Set" : `Generate ${S.count} Concepts`));

    return K.card({
      id: "cst-gen",
      title: "Generate Static Ad Batch",
      span: 12,
      sub: `Grounds every prompt on ${d.brand_name || "Brand Brain"} palette, avatars & assets`,
      tools: [modeSeg.el, genBtn],
      body: h("div", { class: "cst-form" },
        h("div", { class: "cst-form-row" },
          h("label", { class: "cst-fl" }, h("span", null, "Target Platform"), platSel),
          h("label", { class: "cst-fl" }, h("span", null, "Count"), countSel),
          h("label", { class: "cst-fl" }, h("span", null, "Product"), prodSel),
          h("label", { class: "cst-fl" }, h("span", null, "Avatar"), avSel),
          winSel ? h("label", { class: "cst-fl" }, h("span", null, "Reference Winner"), winSel) : null,
          h("label", { class: "cst-fl", style: { gridColumn: "span 2" } }, h("span", null, "Angle / Offer Focus"), angleInp)),
        palBar),
    });
  }

  function renderCard(item) {
    const busy = S.cardBusy[item.id];
    const isSel = S.selected.has(item.id);
    const chk = h("input", { type: "checkbox", class: "cst-chk", checked: isSel || null, "aria-label": `Select slot ${item.slot_number}` });
    chk.addEventListener("change", () => {
      if (chk.checked) S.selected.add(item.id);
      else S.selected.delete(item.id);
      draw();
    });

    const refAsset = item.reference_asset || null;
    const previewNode = item.rendered_image_url
      ? h("div", { class: "cst-prev" },
        h("img", { class: "cst-img", src: item.rendered_image_url, alt: item.headline || "Static ad", loading: "lazy", onclick: () => openImageModal(item) }))
      : h("div", { class: "cst-prev" },
        h("div", { class: "cst-wire" },
          h("div", { class: "cst-wire-top" },
            h("span", { class: "cst-layout" }, `${item.aspect_ratio || "4:5"} · ${item.layout_type || "Static"}`),
            refAsset && refAsset.url ? h("img", { class: "cst-ref-thumb", src: refAsset.url, alt: refAsset.name || "Product", loading: "lazy" }) : null),
          h("div", { class: "cst-wire-hl" }, noEmDash(item.headline || "")),
          h("div", { class: "cst-wire-sub" }, noEmDash(item.subhead || "")),
          h("div", { class: "cst-wire-foot" },
            h("span", { class: "cst-cta-pill" }, noEmDash(item.cta || "Shop Now")),
            h("span", { class: "muted", style: { fontSize: "11px" } }, item.product || ""))));

    const promptDetails = h("details", { class: "cst-prompts" },
      h("summary", null, "Prompts (Nano Banana & GPT Image)"),
      h("div", { class: "cst-prompt-box" },
        h("pre", { class: "cst-prompt-pre" }, noEmDash(item.prompt_nano_banana || "")),
        h("pre", { class: "cst-prompt-pre" }, noEmDash(item.prompt_gpt_image || ""))));

    const plat = item.platform || "meta";
    const platLbl = PLATFORM_LABELS[plat] || "Meta";
    const platSpecs = Array.isArray(item.platform_specs) ? item.platform_specs : [];
    const showGoogleNote = (plat === "google" || plat === "both") && platSpecs.length;

    return h("article", { class: ["cst-card", isSel && "selected"] },
      h("div", { class: "cst-ch" },
        h("div", { class: "cst-ch-l" },
          chk,
          h("span", { class: "cst-slot num" }, `#${item.slot_number || 1}`),
          h("span", { class: ["cst-plat", `is-${plat}`] }, platLbl),
          h("span", { class: "cst-stage" }, item.awareness_stage || "Problem Aware"),
          h("span", { class: "cst-layout" }, item.layout_type || "Static")),
        item.sent_to_launch ? h("span", { class: "cst-sent" }, "In Launch") : null),
      previewNode,
      h("div", { class: "cst-copy" },
        h("div", { class: "cst-copy-hl" }, noEmDash(item.headline || "")),
        h("div", { class: "cst-copy-body" }, noEmDash(item.body_copy || "")),
        h("div", { class: "cst-meta" },
          h("span", null, item.scroll_stop_lever || ""),
          item.avatar ? h("span", null, `· ${item.avatar}`) : null),
        showGoogleNote ? h("div", { class: "cst-spec-note" }, `PMax / Demand Gen Specs: ${noEmDash(platSpecs.join(" · "))}`) : null),
      promptDetails,
      h("div", { class: "cst-foot" },
        h("button", {
          type: "button",
          class: item.rendered_image_url ? "btn line sm" : "btn primary sm",
          disabled: !!busy || !!S.busy,
          onclick: () => renderItemImage(item),
        }, busy === "rendering" ? "Rendering..." : (item.rendered_image_url ? "Re-render" : "Render Image")),
        h("button", {
          type: "button",
          class: "btn line sm",
          onclick: () => copyText(item.prompt_nano_banana || item.prompt_gpt_image || "", "Prompt"),
        }, "Copy Prompt"),
        h("span", { class: "grow" }),
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: !!S.busy,
          onclick: () => sendToLaunch([item.id]),
        }, "Send to Launch →")));
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const items = d.items || [];
    const batches = d.batches || [];

    const q = S.search.trim().toLowerCase();
    const filtered = items.filter((it) => {
      if (S.batchFilter !== "all" && it.batch_id !== S.batchFilter) return false;
      if (q) {
        const hay = `${it.headline} ${it.subhead} ${it.layout_type} ${it.awareness_stage} ${it.product} ${it.angle}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const batchSel = h("select", { class: "field sm", "aria-label": "Filter by batch" },
      h("option", { value: "all", selected: S.batchFilter === "all" || null }, `All batches (${items.length})`),
      ...batches.map((b) => h("option", { value: b.id, selected: S.batchFilter === b.id || null },
        `${b.mode} · ${b.count}x · ${b.product || "Brand"}`)));
    batchSel.addEventListener("change", () => { S.batchFilter = batchSel.value; draw(); });

    const searchInp = h("input", { class: "field sm", type: "search", placeholder: "Filter concepts...", value: S.search });
    searchInp.addEventListener("input", () => { S.search = searchInp.value; draw(); });

    const filterBar = h("div", { class: "cst-filter" },
      h("div", { class: "cst-filter-l" },
        batchSel,
        searchInp,
        h("span", { class: "muted num", style: { fontSize: "12px" } }, `${filtered.length} shown`)),
      h("div", { class: "cst-filter-r" },
        h("button", {
          type: "button",
          class: "btn text sm",
          disabled: !filtered.length,
          onclick: () => { filtered.forEach((it) => S.selected.add(it.id)); draw(); },
        }, "Select Visible"),
        S.selected.size ? h("button", {
          type: "button",
          class: "btn text sm",
          onclick: () => { S.selected.clear(); draw(); },
        }, "Clear") : null));

    const gallery = filtered.length
      ? h("div", { class: "cst-grid" }, filtered.map(renderCard))
      : K.emptyState(null, {
        art: "box",
        title: items.length ? "No matching static concepts" : "No static ad concepts yet",
        hint: items.length ? "Try clearing your batch or text filter." : "Pick a workflow above and click Generate to build your first Brand-Brain-grounded batch.",
        action: !items.length ? { label: "Generate 10 Concepts", onClick: runGenerate } : null,
      });

    ROOT.replaceChildren(h("div", { class: "cst-wrap" },
      headerTakeaway(d),
      generatorCard(d),
      filterBar,
      gallery));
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
        title: "Could not load Static Ads Studio",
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
    id: "creative-static",
    label: "Static Ads",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "creative static ads sprint recreate winner pdp photoshoot prompts imagen gpt image",
  });
})();
