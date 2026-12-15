/* Static Ads Studio (#creative-static): 5 workflows (Static Sprint, Recreate Winner, Tweak a Winner, PDP 12-Slot,
   Photoshoot), the 8 look-and-feel levers, 5 headline angles, the creative gap check (buyers, stages, hooks, formats,
   Hook x Hold, diversity score), a source receipt on every item, inline image rendering, prompt copying and the
   Launch Studio handoff.
   Styles: screens/creative_static.css (prefix cst-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><circle cx="9" cy="10" r="1.7"/><path d="m4.5 17 4.8-4.4a1.2 1.2 0 0 1 1.6.1l2.8 2.8 2.2-2a1.2 1.2 0 0 1 1.6.1l3 3"/></svg>';
  const ABOUT = {
    title: "Static Ads Studio",
    body: "Make still ads from your brand files. Each ad shows its sources. The gap check shows what you have not tried.",
  };

  const WORKFLOWS = [
    { value: "static_sprint", label: "Static Sprint" },
    { value: "recreate_winner", label: "Recreate Winner" },
    { value: "iterate_winner", label: "Tweak a Winner" },
    { value: "pdp_factory", label: "PDP 12-Slot" },
    { value: "photoshoot", label: "Photoshoot" },
  ];
  const AXES = [
    { value: "hook", label: "Opening line" },
    { value: "visual_lever", label: "Look and feel" },
    { value: "avatar", label: "Buyer" },
    { value: "angle", label: "Angle" },
    { value: "offer", label: "Offer" },
  ];
  const LEVER_LABELS = {
    mood: "Mood",
    lighting: "Lighting",
    composition: "Layout",
    angle: "Camera angle",
    palette: "Colors",
    photography_style: "Photo style",
    visual_density: "How busy",
    typography_style: "Type style",
  };
  const LEVER_KEYS = Object.keys(LEVER_LABELS);
  const SOURCE_LABELS = {
    brand_brain: "Brand files",
    ad_copy_repo: "Past ad copy",
    customer_quotes: "Customer quotes",
    reference_scripts: "Your scripts",
    creative_analysis: "Creative analysis",
    storefront_snapshot: "Store pages",
    experiment_winners: "Test winners",
    visual_identity: "Brand colors",
    desk_rag: "Playbook cards",
    historical_video_signals: "Past video results",
    warehouse: "Meta data",
    library: "Ad library",
    library_copy: "Ad library copy",
    winning_ads: "Winning ads list",
    drafts: "Desk drafts",
  };
  const STATUS_LABEL = { covered: "Running", drafted: "Drafted only", gap: "Missing" };
  const DIM_ORDER = ["personas", "desires", "awareness", "hook_types", "formats"];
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
    axis: "hook",
    levers: {},
    leversOpen: false,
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

  function pickedLevers() {
    const out = {};
    for (const k of LEVER_KEYS) if (S.levers[k]) out[k] = S.levers[k];
    return Object.keys(out).length ? out : undefined;
  }

  function sourceNames(r) {
    return ((r && r.truth_sources) || []).map((k) => SOURCE_LABELS[k] || String(k).replace(/_/g, " "));
  }

  /* compact "where this came from" line: brand sources used + copy check pass/fail, details in a tooltip */
  function receiptLine(r) {
    if (!r) return null;
    const srcs = sourceNames(r);
    const passed = r.passed !== false;
    const issues = (r.violations || []).map((v) => String(v.rule || "").replace(/_/g, " ")).filter(Boolean);
    const el = h("div", { class: "cst-rcpt" },
      h("i", { class: ["cst-rcpt-dot", passed ? "ok" : "bad"], "aria-hidden": "true" }),
      h("span", null, `${passed ? "Copy check passed" : "Copy check flagged"} · ${srcs.length} brand source${srcs.length === 1 ? "" : "s"}`));
    K.tip(el, {
      title: "Where this came from",
      body: noEmDash(`Built from: ${srcs.join(", ") || "Brand files"}.`
        + (r.baseline_used ? ` Starting point: ${r.baseline_used}.` : "")
        + (passed ? ` Copy check score ${r.score != null ? r.score : 100} out of 100.` : ` Copy check found: ${[...new Set(issues)].join(", ") || "issues"}.`)),
    });
    return el;
  }

  async function runGenerate(override = {}) {
    S.busy = "generate";
    draw();
    try {
      const mode = override.mode || S.mode;
      const countVal = mode === "pdp_factory" && S.count === 10 ? 12 : Number(S.count || 10);
      const usesWinner = mode === "recreate_winner" || mode === "iterate_winner";
      const res = await CTX.api("/api/desk/creative/static/generate", {
        method: "POST",
        body: {
          mode,
          platform: S.platform,
          count: countVal,
          product: S.product || undefined,
          avatar: (override.avatar || S.avatar) || undefined,
          reference_id: usesWinner ? (S.referenceId || undefined) : undefined,
          angle: noEmDash(String(override.angle != null ? override.angle : S.angle).trim()),
          mutation_axis: mode === "iterate_winner" ? S.axis : undefined,
          design_levers: pickedLevers(),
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

  async function runHeadlines() {
    S.busy = "headlines";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/headlines", {
        method: "POST",
        body: { product: S.product || undefined, avatar: S.avatar || undefined, angle: noEmDash(S.angle.trim()) },
      });
      await reloadState();
      K.toast(`Wrote ${(res.headlines || []).length} headlines from your brand files.`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not write headlines", "err");
    }
    S.busy = "";
    draw();
  }

  async function runAudit() {
    S.busy = "audit";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/strategic_audit", {
        method: "POST",
        body: { product: S.product || undefined },
      });
      await reloadState();
      const n = (res.gaps || []).filter((g) => g.status === "gap").length;
      K.toast(n ? `Gap check done: ${n} missing ${n === 1 ? "spot" : "spots"} in your mix.` : "Gap check done: no missing spots.", "ok");
    } catch (e) {
      K.toast(e.message || "Could not run the gap check", "err");
    }
    S.busy = "";
    draw();
  }

  function useBrief(b) {
    const p = (b && b.generate_params) || {};
    if (p.target === "video") {
      try { sessionStorage.setItem("aib-cvd-format", p.format_preset || "realistic_ugc"); } catch (e) { /* noop */ }
      if (window.MetaGuard) window.MetaGuard.openCreativeRead(CTX);
      return;
    }
    S.mode = p.mode || "static_sprint";
    if (p.avatar) S.avatar = p.avatar;
    S.angle = p.angle || "";
    runGenerate({ mode: S.mode, avatar: p.avatar, angle: S.angle });
  }

  function openPromptFallbackModal(item, res) {
    UI.modal({
      title: `Prompts Ready - ${item.layout_type || "Static Ad"}`,
      body(el) {
        el.append(
          h("div", { class: "muted", style: { marginBottom: "10px", fontSize: "12.5px", display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" } },
            "No image tool set up. Copy a prompt instead.",
            K.setup.button("openai", { label: "Set up OpenAI" }),
            K.setup.button("gemini", { label: "Set up Gemini", kind: "line" })),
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
      K.toast(`Sent ${picked.length} ad(s) to Launch Studio.`, "ok", {
        action: {
          label: "Open Launch →",
          onClick: () => {
            try {
              if (res.draft_id) localStorage.setItem("aib-launch-draft", res.draft_id);
              if (res.draft) sessionStorage.setItem("aib-studio-proposal", JSON.stringify({ draft: res.draft }));
            } catch (err) { /* noop */ }
            if (window.MetaGuard) window.MetaGuard.openDraftBuilder(CTX, { offer: S.product || "StaticBatch" });
            else CTX.go("#manager");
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
    const hasImg = !!(prov.gemini_imagen || prov.openai_gpt_image);
    const provLbl = hasImg ? "Image tool ready" : "Prompts only";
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
        hasImg ? null : K.setup.button("openai", { label: "Set up images", kind: "line", onDone: async () => { await reloadState(); draw(); } }),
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
    const usesWinner = S.mode === "recreate_winner" || S.mode === "iterate_winner";
    const winSel = usesWinner ? h("select", { class: "field sm", "aria-label": "Winning Ad Reference" },
      h("option", { value: "" }, S.mode === "iterate_winner" ? "Your top winner" : (winners.length ? "Rotate All Brand Brain Winners" : "Historical Winner DNA")),
      ...winners.map((w) => h("option", { value: w.title || "", selected: S.referenceId === (w.title || "") || null },
        `${w.title || "Winner"}${w.format ? ` (${w.format})` : ""}`))) : null;
    if (winSel) winSel.addEventListener("change", () => { S.referenceId = winSel.value; });

    const axisSel = S.mode === "iterate_winner" ? h("select", { class: "field sm", "aria-label": "What to change" },
      AXES.map((a) => h("option", { value: a.value, selected: S.axis === a.value || null }, a.label))) : null;
    if (axisSel) axisSel.addEventListener("change", () => { S.axis = axisSel.value || "hook"; });
    const axisLabel = axisSel ? h("label", { class: "cst-fl" },
      h("span", { class: "cst-fl-h" }, "Change only",
        K.help("Each ad keeps the winner and changes only this, so you see what worked.")),
      axisSel) : null;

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
      onclick: () => runGenerate(),
    }, S.busy === "generate" ? "Generating..." : (S.mode === "pdp_factory" ? "Generate PDP Set" : `Generate ${S.count} Concepts`));

    const leverOpts = d.design_lever_options || {};
    const lockedCount = LEVER_KEYS.filter((k) => S.levers[k]).length;
    const leverGrid = h("div", { class: "cst-lever-grid" }, LEVER_KEYS.map((k) => {
      const sel = h("select", { class: "field sm", "aria-label": LEVER_LABELS[k] },
        h("option", { value: "" }, "Auto"),
        ...(leverOpts[k] || []).map((o) => h("option", { value: o, selected: S.levers[k] === o || null }, o)));
      sel.addEventListener("change", () => {
        if (sel.value) S.levers[k] = sel.value; else delete S.levers[k];
        draw();
      });
      return h("label", { class: "cst-fl" }, h("span", null, LEVER_LABELS[k]), sel);
    }));
    const leversBox = h("details", { class: "cst-levers", open: S.leversOpen || null },
      h("summary", null,
        h("span", null, `Look and feel (8 levers${lockedCount ? `, ${lockedCount} set` : ""})`),
        K.help("Pick a value to keep it on every ad. Auto tries a mix, led by your past ads.")),
      leverGrid,
      lockedCount ? h("button", { type: "button", class: "btn text sm", onclick: () => { S.levers = {}; draw(); } }, "Reset to Auto") : null);
    leversBox.addEventListener("toggle", () => { S.leversOpen = leversBox.open; });

    const moreOpts = K.disclose ? K.disclose({
      summary: "More options (platform, count, avatar, angle & brand look)",
      hint: "Optional. Defaults are tuned from your Brand Brain and winning ads.",
      open: Boolean(S.angle || lockedCount || winSel || axisLabel),
      body: h("div", { class: "cst-form" },
        h("div", { class: "cst-form-row" },
          h("label", { class: "cst-fl" }, h("span", null, "Target Platform"), platSel),
          h("label", { class: "cst-fl" }, h("span", null, "Count"), countSel),
          h("label", { class: "cst-fl" }, h("span", null, "Avatar"), avSel),
          winSel ? h("label", { class: "cst-fl" }, h("span", null, "Reference Winner"), winSel) : null,
          axisLabel,
          h("label", { class: "cst-fl", style: { gridColumn: "span 2" } }, h("span", null, "Angle / Offer Focus"), angleInp)),
        leversBox,
        palBar),
    }) : h("div", { class: "cst-form" },
      h("div", { class: "cst-form-row" },
        h("label", { class: "cst-fl" }, h("span", null, "Target Platform"), platSel),
        h("label", { class: "cst-fl" }, h("span", null, "Count"), countSel),
        h("label", { class: "cst-fl" }, h("span", null, "Avatar"), avSel),
        winSel ? h("label", { class: "cst-fl" }, h("span", null, "Reference Winner"), winSel) : null,
        axisLabel,
        h("label", { class: "cst-fl", style: { gridColumn: "span 2" } }, h("span", null, "Angle / Offer Focus"), angleInp)),
      leversBox,
      palBar);

    return K.card({
      id: "cst-gen",
      title: "Generate Static Ad Batch",
      span: 12,
      sub: "Pick a product and workflow, then press Generate. Uses your Brand Brain automatically.",
      tools: [modeSeg.el, genBtn],
      body: h("div", { class: "cst-form" },
        h("div", { class: "cst-form-row" },
          h("label", { class: "cst-fl" }, h("span", null, "Product (Recommended)"), prodSel)),
        moreOpts),
    });
  }

  function headlinesCard(d) {
    const pack = d.latest_headline_angles || null;
    const rows = (pack && (pack.headlines || pack.angles)) || [];
    const btn = h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runHeadlines },
      S.busy === "headlines" ? "Writing..." : (rows.length ? "Write again" : "Write 5 headlines"));
    const body = rows.length
      ? h("div", { class: "cst-hl-list" }, rows.map((r) => h("div", { class: "cst-hl" },
        h("div", { class: "cst-hl-top" },
          h("span", { class: "cst-stage" }, r.angle_type || "Angle"),
          r.role ? K.help(noEmDash(r.role)) : null,
          h("span", { class: "grow" }),
          h("button", { type: "button", class: "btn text sm", onclick: () => copyText(`${r.headline}\n${r.subhead || ""}`, "Headline") }, "Copy"),
          h("button", {
            type: "button",
            class: "btn line sm",
            onclick: () => { S.angle = noEmDash(r.headline || ""); K.toast("Set as the angle for your next batch.", "ok"); draw(); },
          }, "Use as angle")),
        h("div", { class: "cst-hl-h" }, noEmDash(r.headline || "")),
        r.subhead ? h("div", { class: "cst-copy-body" }, noEmDash(r.subhead)) : null,
        h("div", { class: "cst-meta" },
          r.cta ? h("span", { class: "cst-cta-pill" }, noEmDash(r.cta)) : null,
          r.why_it_works ? h("span", { class: "cst-why" }, "Why it works", K.help(noEmDash(r.why_it_works))) : null),
        receiptLine(r.grounding_receipt))))
      : h("p", { class: "muted cst-empty-note" }, "Five headlines for the product and buyer above.");
    return K.card({
      id: "cst-headlines",
      title: "5 headline angles",
      help: "Problem, proof, main doubt, who it is for, plain benefit. Written from your brand files.",
      span: 12,
      sub: pack ? `${noEmDash(pack.product || "")}${pack.avatar ? ` · ${noEmDash(pack.avatar)}` : ""}` : "",
      tools: [btn],
      body,
    });
  }

  function hookHoldGrid(hh) {
    if (!hh || hh.status !== "ok") {
      return h("div", { class: "cst-hh-empty muted" },
        hh && hh.videos ? `Hook and hold: ${hh.videos} videos so far` : "Hook and hold: no video results yet",
        hh && hh.needs ? K.help(noEmDash(hh.needs)) : null);
    }
    const quads = hh.quadrants || [];
    const byId = Object.fromEntries(quads.map((q) => [q.id, q]));
    const cell = (q) => {
      if (!q) return h("div", { class: "cst-hh-cell" });
      const node = h("div", { class: ["cst-hh-cell", `is-${q.id}`] },
        h("strong", null, noEmDash(q.label)),
        h("span", { class: "num" }, `${fmt.num(q.count)} video${q.count === 1 ? "" : "s"} · ${fmt.inr(q.spend || 0)}`));
      const ex = (q.examples || []).map((e) => `${e.name}: hook ${e.hook_rate_pct}%, hold ${e.hold_rate_pct}%`);
      const tipBody = [q.advice, ex.length ? `Biggest spenders: ${ex.join(". ")}` : ""].filter(Boolean).join(" ");
      if (tipBody) K.tip(node, { title: noEmDash(q.label), body: noEmDash(tipBody) });
      return node;
    };
    return h("div", { class: "cst-hh" },
      h("div", { class: "cst-hh-head" },
        h("strong", null, "Hook and hold, your past videos"),
        K.help(noEmDash(hh.help || "")),
        h("span", { class: "muted" }, `Lines: hook ${hh.hook_line_pct}%, hold ${hh.hold_line_pct}%`)),
      h("div", { class: "cst-hh-grid" },
        h("span", { class: "cst-hh-ax y" }, "Strong opening"),
        cell(byId.fix_middle), cell(byId.keep),
        h("span", { class: "cst-hh-ax y" }, "Weak opening"),
        cell(byId.drop), cell(byId.fix_opening),
        h("span", null),
        h("span", { class: "cst-hh-ax" }, "Loses them"),
        h("span", { class: "cst-hh-ax" }, "Keeps them")));
  }

  function auditCard(d) {
    const a = d.latest_strategic_audit || null;
    const runBtn = h("button", { type: "button", class: a ? "btn line sm" : "btn primary sm", disabled: !!S.busy, onclick: runAudit },
      S.busy === "audit" ? "Checking..." : (a ? "Run again" : "Run the gap check"));
    if (!a) {
      return K.card({
        id: "cst-audit",
        title: "Creative gap check",
        help: "Reads your past ads and drafts, then shows which buyers, stages, hooks and formats are missing.",
        span: 12,
        tools: [runBtn],
        body: h("p", { class: "muted cst-empty-note" }, "No gap check yet. It takes a few seconds."),
      });
    }
    const div = a.diversity || {};
    const statRow = K.stats([
      { label: "Diversity score", value: div.score != null ? `${div.score} / 100` : "Not yet", sub: noEmDash(div.band || ""), help: noEmDash(div.help || "") },
      { label: "Mix covered", value: a.coverage_pct != null ? `${a.coverage_pct}%` : "Not yet", sub: "of buyers, stages, hooks, formats", help: "Share of the spots below that at least one past ad covers, averaged." },
      { label: "Ads read", value: fmt.num(a.ads_read || 0), sub: `${fmt.num(a.ads_with_copy || 0)} with copy` },
      { label: "Drafts read", value: fmt.num(a.drafts_read || 0), sub: "made on this desk" },
    ]);

    const dims = a.dimensions || {};
    const dimRows = DIM_ORDER.map((k) => dims[k]).filter(Boolean).map((dm) => h("div", { class: "cst-dim" },
      h("div", { class: "cst-dim-h" },
        h("strong", null, noEmDash(dm.label)),
        dm.help ? K.help(noEmDash(dm.help)) : null,
        h("span", { class: "muted num" }, dm.total ? `${dm.covered} of ${dm.total} running` : "Not in your brand files yet")),
      h("div", { class: "cst-dim-vals" }, (dm.values || []).map((v) => {
        const chipEl = h("span", { class: ["cst-gap-chip", `is-${v.status}`] },
          noEmDash(v.value), h("b", { class: "num" }, String(v.in_market || 0)));
        K.tip(chipEl, `${STATUS_LABEL[v.status] || v.status}: ${v.in_market || 0} ad${v.in_market === 1 ? "" : "s"} ran, ${v.drafts || 0} draft${v.drafts === 1 ? "" : "s"} here.`);
        return chipEl;
      })),
      dm.not_clear ? h("small", { class: "muted" }, `${dm.not_clear} ad${dm.not_clear === 1 ? "" : "s"} unclear`) : null));

    const dupes = (div.near_duplicates || []);
    const dupeBox = dupes.length ? h("div", { class: "cst-dupes" },
      h("strong", null, "Ads that read almost the same", K.help("Meta may treat these as one ad. Change the opening, buyer or look.")),
      ...dupes.map((g) => h("div", { class: "cst-dupe" }, h("b", { class: "num" }, `${g.size} ads`), h("span", null, noEmDash((g.examples || []).join(" / ")))))) : null;

    const briefs = a.next_briefs || [];
    const briefBox = briefs.length ? h("div", { class: "cst-briefs" },
      h("strong", null, "What to make next"),
      ...briefs.map((b) => h("div", { class: "cst-brief" },
        h("div", { class: "cst-brief-top" },
          h("span", { class: "cst-layout" }, noEmDash(b.dimension_label || "")),
          h("strong", null, noEmDash(b.target || "")),
          b.status === "drafted" ? h("span", { class: "cst-sent" }, "Drafted, not run") : null,
          h("span", { class: "grow" }),
          h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: () => useBrief(b) },
            (b.generate_params && b.generate_params.target === "video") ? "Review in Creative Read" : "Make these")),
        h("div", { class: "cst-copy-body" }, noEmDash(b.brief || "")),
        b.example ? h("div", { class: "cst-brief-ex" }, noEmDash(b.example)) : null,
        receiptLine(b.grounding_receipt)))) : null;

    const missing = (a.missing || []);
    const missBox = missing.length ? h("ul", { class: "cst-miss" }, missing.map((m) => h("li", null, noEmDash(m)))) : null;
    const when = a.created_at ? String(a.created_at).replace("T", " ").slice(0, 16) : "";

    return K.card({
      id: "cst-audit",
      title: "Creative gap check",
      help: "Reads your past ads and drafts, then shows which buyers, stages, hooks and formats are missing.",
      span: 12,
      sub: when ? `Checked ${when}` : "",
      tools: [runBtn],
      body: h("div", { class: "cst-audit" }, statRow, ...dimRows, hookHoldGrid(a.hook_hold), dupeBox, briefBox, missBox),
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

    const lv = item.design_levers || {};
    const leverRows = LEVER_KEYS.filter((k) => lv[k]).map((k) => h("div", { class: "cst-lv-row" }, h("b", null, LEVER_LABELS[k]), h("span", null, noEmDash(lv[k]))));
    const promptDetails = h("details", { class: "cst-prompts" },
      h("summary", null, "Prompts (Nano Banana & GPT Image)"),
      h("div", { class: "cst-prompt-box" },
        h("p", { class: "muted", style: { fontSize: "12px", margin: "0 0 6px" } },
          item.design_source === "ai" ? "Designed by AI, checked against your design guide" : "From the fixed layout template",
          (item.design_source === "ai" ? (item.design_model || item.design_concept) : (item.design_notes || [])[0])
            ? K.help(noEmDash(item.design_source === "ai"
              ? [item.design_model ? `Model: ${item.design_model}.` : "", item.design_concept ? `Idea: ${item.design_concept}` : ""].filter(Boolean).join(" ")
              : (item.design_notes || [])[0]))
            : null),
        leverRows.length ? h("div", { class: "cst-lv" }, ...leverRows) : null,
        h("pre", { class: "cst-prompt-pre" }, noEmDash(item.prompt_nano_banana || "")),
        h("pre", { class: "cst-prompt-pre" }, noEmDash(item.prompt_gpt_image || ""))));
    const axisLbl = (AXES.find((a) => a.value === item.mutation_axis) || {}).label;
    const changedNote = item.mode === "iterate_winner" && axisLbl
      ? h("div", { class: "cst-spec-note" }, `Changed only: ${axisLbl}${item.baseline_ad ? ` · Winner: ${noEmDash(item.baseline_ad)}` : ""}`)
      : null;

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
        showGoogleNote ? h("div", { class: "cst-spec-note" }, `PMax / Demand Gen Specs: ${noEmDash(platSpecs.join(" · "))}`) : null,
        changedNote,
        receiptLine(item.grounding_receipt)),
      promptDetails,
      // PRD 26: one visible action per tile (Render until there is an image, then Send to Launch); the rest in ⋯
      h("div", { class: "cst-foot" },
        item.rendered_image_url
          ? h("button", {
            type: "button",
            class: "btn line sm",
            disabled: !!S.busy,
            onclick: () => sendToLaunch([item.id]),
          }, "Send to Launch →")
          : h("button", {
            type: "button",
            class: "btn primary sm",
            disabled: !!busy || !!S.busy,
            onclick: () => renderItemImage(item),
          }, busy === "rendering" ? "Rendering..." : "Render Image"),
        h("span", { class: "grow" }),
        K.rowMenu([
          item.rendered_image_url
            ? { label: busy === "rendering" ? "Rendering..." : "Re-render", disabled: !!busy || !!S.busy, onClick: () => renderItemImage(item) }
            : { label: "Send to Launch", disabled: !!S.busy, onClick: () => sendToLaunch([item.id]) },
          { label: "Copy Prompt", onClick: () => copyText(item.prompt_nano_banana || item.prompt_gpt_image || "", "Prompt") },
        ], "Concept actions")));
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
        `${(WORKFLOWS.find((w) => w.value === b.mode) || {}).label || b.mode} · ${b.count}x · ${b.product || "Brand"}`)));
    batchSel.addEventListener("change", () => { S.batchFilter = batchSel.value; draw(); });

    const searchInp = h("input", { class: "field sm", type: "search", placeholder: "Filter concepts...", value: S.search });
    searchInp.addEventListener("input", () => { S.search = searchInp.value; draw(); });

    // PRD 26: one select-all checkbox replaces "Select Visible" and "Clear" (unticking clears the selection)
    const visSel = filtered.filter((it) => S.selected.has(it.id)).length;
    const allBox = h("input", { type: "checkbox", disabled: !filtered.length || null, "aria-label": "Select all shown" });
    allBox.checked = !!filtered.length && visSel === filtered.length;
    allBox.indeterminate = (visSel > 0 && visSel < filtered.length) || (!visSel && S.selected.size > 0);
    allBox.addEventListener("change", () => {
      if (allBox.checked) filtered.forEach((it) => S.selected.add(it.id));
      else S.selected.clear();
      draw();
    });
    const selAll = h("label", { class: "cst-selall" }, allBox, h("span", null, S.selected.size ? `${S.selected.size} selected` : "Select all"));

    const filterBar = h("div", { class: "cst-filter" },
      h("div", { class: "cst-filter-l" },
        batchSel,
        searchInp,
        h("span", { class: "muted num", style: { fontSize: "12px" } }, `${filtered.length} shown`)),
      h("div", { class: "cst-filter-r" }, selAll));

    const gallery = filtered.length
      ? h("div", { class: "cst-grid" }, filtered.map(renderCard))
      : K.emptyState(null, {
        art: "box",
        title: items.length ? "No matching static concepts" : "No static ad concepts yet",
        hint: items.length ? "Try clearing your batch or text filter." : "Pick a workflow, then press Generate.",
        action: !items.length ? { label: "Generate 10 Concepts", onClick: () => runGenerate() } : null,
      });

    const studioTab = S.studioTab || "generate";
    // PRD 26: the views are the last level of the path in the title, not a hand-built tab row
    const tabBar = K.views([
      { value: "generate", label: "Generate & Headlines" },
      { value: "audit", label: "Creative Gap Audit" },
      { value: "gallery", label: `Gallery (${items.length})` },
    ], studioTab, (v) => { S.studioTab = v; draw(); }, { label: "Static Ads views" }).el;

    const bodyNodes = studioTab === "audit"
      ? [window.MetaGuard ? window.MetaGuard.conceptStrip(CTX) : null, auditCard(d)].filter(Boolean)
      : studioTab === "gallery"
        ? [filterBar, gallery]
        : [generatorCard(d), headlinesCard(d)];

    ROOT.replaceChildren(h("div", { class: "cst-wrap" },
      headerTakeaway(d),
      tabBar,
      ...bodyNodes));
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
    // Accept prefill handoffs from Simulator / Vector Map / Proposals
    try {
      const rawPre = sessionStorage.getItem("aib-creative-prefill");
      if (rawPre) {
        sessionStorage.removeItem("aib-creative-prefill");
        const pre = JSON.parse(rawPre);
        if (pre.mode && WORKFLOWS.some((w) => w.value === pre.mode)) S.mode = pre.mode;
        if (pre.angle) S.angle = String(pre.angle);
        if (pre.product) S.product = String(pre.product);
        if (pre.avatar) S.avatar = String(pre.avatar);
        if (pre.count) S.count = Number(pre.count) || S.count;
        K.toast(`Filled in: ${pre.title || pre.angle || pre.mode}. Press Generate.`, "ok");
      }
    } catch (e) { /* ignore */ }
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "creative-static",
    label: "Static Ads",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "creative static ads sprint recreate winner iterate tweak levers headlines angles gap check audit hook hold diversity andromeda pdp photoshoot prompts imagen gpt image",
  });
})();
