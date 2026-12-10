/* 6-Stage Video Ads Pipeline (#creative-video):
   Stage 1 Script -> Stage 2 Avatar (with custom upload) -> Stage 3 Visual Style (7 presets) ->
   Stage 4 Character Sheets -> Stage 5 Storyboard (5s contiguous beats) -> Stage 6 Prompts & Render
   (Seedance 2.0, Higgsfield, Veo 3, Kling) + Send to Launch Studio.
   Styles: screens/creative_video.css (prefix cvd-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5.5" width="13.5" height="13" rx="2.5"/><path d="m16.5 10 4.5-2.7v9.4L16.5 14z"/></svg>';
  const ABOUT = {
    title: "Video Ads Pipeline",
    body: "Build 9:16 video ads in 6 steps, from script to 5-second beats and clip prompts.",
  };

  const STAGES = [
    { num: 1, key: "script", label: "1. Script" },
    { num: 2, key: "avatar", label: "2. Avatar" },
    { num: 3, key: "style", label: "3. Style" },
    { num: 4, key: "character_sheets", label: "4. Character Sheets" },
    { num: 5, key: "storyboard", label: "5. Storyboard (5s Beats)" },
    { num: 6, key: "prompts_and_render", label: "6. Prompts & Render" },
  ];

  const STYLE_SHORT = {
    ugc: "UGC",
    photorealistic: "Photorealistic",
    animation_pixar: "Animation",
    podcast: "Podcast",
    claymation: "Claymation",
    comic_book: "Comic Book",
    cgi_doc: "CGI Doc",
  };

  const MODELS = [
    { value: "seedance", label: "Seedance 2.0" },
    { value: "higgsfield", label: "Higgsfield" },
    { value: "veo3", label: "Veo 3" },
    { value: "kling", label: "Kling" },
  ];

  const PLATFORMS = [
    { value: "meta", label: "Meta Reels/Feed" },
    { value: "google", label: "Google / YouTube Demand Gen" },
    { value: "both", label: "Both" },
  ];
  const PLATFORM_BADGES = {
    meta: "Meta",
    google: "Google / YouTube",
    both: "Meta + Google",
  };
  const PLATFORM_HINTS = {
    meta: "3s Meta hook",
    google: "5s YouTube skip-proof",
    both: "3s Meta hook + 5s YouTube skip-proof",
  };
  const TACTIC_LABELS = {
    visual: "Visual",
    voiceover: "Voiceover",
    ugc: "Creator (UGC)",
    pattern_interrupt: "Pattern break",
  };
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
  };

  const S = {
    data: null,
    token: 0,
    projectId: null,
    activeStage: 1,
    activeModel: "seedance",
    showNew: false,
    newMode: "scratch",
    newPlatform: "meta",
    newTitle: "",
    newProduct: "",
    newAvatar: "",
    newDuration: 30,
    newStyle: "ugc",
    newFormat: "realistic_ugc",
    newRawScript: "",
    newIdeaText: "",
    scriptDraft: "",
    titleDraft: "",
    durDraft: 30,
    storyboardDraft: null,
    avatarNameInp: "",
    busy: "",
    beatBusy: {},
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

  /* compact "where this came from" line: brand sources used + copy check pass/fail, details in a tooltip */
  function receiptLine(r) {
    if (!r) return null;
    const srcs = (r.truth_sources || []).map((k) => SOURCE_LABELS[k] || String(k).replace(/_/g, " "));
    const passed = r.passed !== false;
    const issues = (r.violations || []).map((v) => String(v.rule || "").replace(/_/g, " ")).filter(Boolean);
    const el = h("div", { class: "cvd-rcpt" },
      h("i", { class: ["cvd-rcpt-dot", passed ? "ok" : "bad"], "aria-hidden": "true" }),
      h("span", null, `${passed ? "Copy check passed" : "Copy check flagged"} · ${srcs.length} brand source${srcs.length === 1 ? "" : "s"}`));
    K.tip(el, {
      title: "Where this came from",
      body: noEmDash(`Built from: ${srcs.join(", ") || "Brand files"}.`
        + (r.baseline_used ? ` Starting point: ${r.baseline_used}.` : "")
        + (passed ? ` Copy check score ${r.score != null ? r.score : 100} out of 100.` : ` Copy check found: ${[...new Set(issues)].join(", ") || "issues"}.`)),
    });
    return el;
  }

  function useHookLine(raw) {
    const line = noEmDash(raw || "");
    const parts = S.scriptDraft.split(/\n{2,}/);
    if (parts.length > 1 && parts[0].startsWith("[Hook]")) {
      parts[0] = `[Hook] ${line}`;
      S.scriptDraft = parts.join("\n\n");
    } else {
      S.scriptDraft = `[Hook] ${line}\n\n${S.scriptDraft}`;
    }
    S.activeStage = 1;
    draw();
  }

  async function runHookPack() {
    const proj = S.data && S.data.active_project;
    S.busy = "hook_pack";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/video/hook_pack", {
        method: "POST",
        body: { product: (proj && proj.product) || S.newProduct || undefined, avatar: S.newAvatar || undefined, count: 12 },
      });
      await reloadState(S.projectId);
      K.toast(`Made ${(res.hooks || []).length} opening hooks from your brand files.`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not make the hook pack", "err");
    }
    S.busy = "";
    draw();
  }

  function syncDraftsFromProject(proj) {
    if (!proj) return;
    const s1 = (proj.stages && proj.stages.script) || {};
    S.titleDraft = proj.title || s1.title || "";
    S.durDraft = Number(proj.duration_sec || s1.duration_sec || 30);
    S.scriptDraft = s1.spoken_script || "";
    S.storyboardDraft = JSON.parse(JSON.stringify((proj.stages && proj.stages.storyboard) || []));
  }

  async function reloadState(projectId = S.projectId) {
    const qs = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
    S.data = await CTX.api(`/api/desk/creative/video/state${qs}`, { fresh: true });
    const active = S.data.active_project || null;
    if (active) {
      S.projectId = active.id;
      S.activeStage = Math.max(1, Math.min(6, Number(S.activeStage || active.current_stage || 1)));
      syncDraftsFromProject(active);
    } else {
      S.projectId = null;
      S.showNew = true;
    }
    const prods = S.data.products || [];
    if (!S.newProduct) {
      S.newProduct = S.data.hero_product || (prods[0] && prods[0].name) || "";
    }
  }

  async function createProject() {
    S.busy = "create";
    draw();
    try {
      let ideaPayload = undefined;
      let title = noEmDash(S.newTitle.trim());
      let rawScript = noEmDash(S.newRawScript.trim());
      if (S.newMode === "from_idea") {
        const txt = S.newIdeaText.trim();
        if (txt.startsWith("{")) {
          try { ideaPayload = JSON.parse(txt); }
          catch (e) { K.toast("Invalid JSON idea payload; using text as hook.", "warn"); }
        }
        if (!ideaPayload) {
          ideaPayload = {
            title: title || "Imported Idea Video",
            one_line_hook: noEmDash(txt || "Quick look at our best-selling daily upgrade."),
            category_or_product: S.newProduct || undefined,
          };
        }
      }
      if (S.newMode === "paste" && !rawScript) {
        K.toast("Paste your script first.", "warn");
        S.busy = "";
        draw();
        return;
      }
      const res = await CTX.api("/api/desk/creative/video/create", {
        method: "POST",
        body: {
          source_mode: S.newMode,
          platform: S.newPlatform,
          title,
          product: S.newProduct,
          avatar_name: S.newAvatar,
          duration_sec: Number(S.newDuration || 30),
          style: S.newStyle,
          format_preset: S.newFormat || undefined,
          raw_script: rawScript,
          idea_payload: ideaPayload,
        },
      });
      const proj = res.project || res;
      S.projectId = proj.id;
      S.activeStage = 1;
      S.showNew = false;
      S.newTitle = "";
      S.newRawScript = "";
      S.newIdeaText = "";
      await reloadState(proj.id);
      K.toast(`Created video project '${proj.title}'.`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not create video project", "err");
    }
    S.busy = "";
    draw();
  }

  async function updateStage(stage, payload, { nextStage = null, toastMsg = "" } = {}) {
    const proj = S.data && S.data.active_project;
    if (!proj) return;
    S.busy = `stage_${stage}`;
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/video/stage", {
        method: "POST",
        body: { project_id: proj.id, stage, payload },
      });
      const updated = res.project || res;
      await reloadState(updated.id || proj.id);
      if (nextStage) S.activeStage = nextStage;
      if (toastMsg) K.toast(toastMsg, "ok");
    } catch (e) {
      K.toast(e.message || "Could not update stage", "err");
    }
    S.busy = "";
    draw();
  }

  async function handleAvatarUpload(file) {
    if (!file) return;
    S.busy = "avatar_upload";
    draw();
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(String(fr.result || ""));
        fr.onerror = () => reject(new Error("Could not read image file"));
        fr.readAsDataURL(file);
      });
      const b64 = dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : dataUrl;
      const up = await CTX.api("/api/desk/creative/video/avatar_upload", {
        method: "POST",
        body: {
          filename: file.name,
          data_base64: b64,
          display_name: noEmDash(S.avatarNameInp.trim() || file.name.replace(/\.[^.]+$/, "")),
        },
      });
      const av = up.avatar || up;
      S.avatarNameInp = "";
      const proj = S.data && S.data.active_project;
      if (proj && av && av.id) {
        await CTX.api("/api/desk/creative/video/stage", {
          method: "POST",
          body: { project_id: proj.id, stage: "avatar", payload: { avatar_id: av.id } },
        });
      }
      await reloadState(S.projectId);
      K.toast(`Uploaded avatar '${av.name || file.name}' and selected it.`, "ok");
    } catch (e) {
      K.toast(e.message || "Avatar upload failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function renderBeatClip(beatIdx) {
    const proj = S.data && S.data.active_project;
    if (!proj) return;
    S.beatBusy[beatIdx] = true;
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/video/render_clip", {
        method: "POST",
        body: { project_id: proj.id, beat_index: beatIdx, provider: S.activeModel },
      });
      await reloadState(proj.id);
      if (res.ok) {
        K.toast(`Beat ${beatIdx + 1} ${res.status === "queued" ? "queued" : "rendered"} via ${res.provider}.`, "ok");
      } else if (res.status === "missing_api_key") {
        K.toast("Not set up yet. Prompt ready to copy.", "warn", S.activeModel === "veo3"
          ? { action: { label: "Set up", onClick: () => K.setup.open("gemini", { onDone: async () => { await reloadState(proj.id); draw(); } }) } }
          : undefined);
      } else {
        K.toast(res.error || "Clip render failed", "err");
      }
    } catch (e) {
      K.toast(e.message || "Clip render failed", "err");
    }
    delete S.beatBusy[beatIdx];
    draw();
  }

  async function sendProjectToLaunch() {
    const proj = S.data && S.data.active_project;
    if (!proj) return;
    S.busy = "launch";
    draw();
    try {
      const res = await CTX.api("/api/desk/creative/video/to_launch", {
        method: "POST",
        body: { project_id: proj.id },
      });
      await reloadState(proj.id);
      K.toast(`Sent '${proj.title}' to Launch Studio.`, "ok", {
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
      K.toast(e.message || "Could not send project to Launch", "err");
    }
    S.busy = "";
    draw();
  }

  function newProjectCard(d) {
    const modeSeg = K.seg([
      { value: "scratch", label: "From Scratch" },
      { value: "paste", label: "Paste Script" },
      { value: "from_idea", label: "Import Idea" },
    ], S.newMode, (v) => { S.newMode = v; draw(); }, { small: true });

    const titleInp = h("input", { class: "field sm", type: "text", placeholder: "e.g. Morning Ritual 30s Hook Test", value: S.newTitle });
    titleInp.addEventListener("input", () => { S.newTitle = titleInp.value; });

    const prods = d.products || [];
    const prodOpts = prods.length ? prods.map((p) => p.name).filter(Boolean) : (d.hero_product ? [d.hero_product] : ["Hero Product"]);
    const prodSel = h("select", { class: "field sm" },
      prodOpts.map((nm) => h("option", { value: nm, selected: S.newProduct === nm || null }, nm)));
    prodSel.addEventListener("change", () => { S.newProduct = prodSel.value; });

    const avs = d.avatars_registry || [];
    const avSel = h("select", { class: "field sm" },
      h("option", { value: "" }, "Default Primary Avatar"),
      ...avs.map((a) => h("option", { value: a.name, selected: S.newAvatar === a.name || null }, `${a.name} (${a.source})`)));
    avSel.addEventListener("change", () => { S.newAvatar = avSel.value; });

    const durSel = h("select", { class: "field sm" },
      [15, 30, 45, 60].map((sec) => h("option", { value: String(sec), selected: Number(S.newDuration) === sec || null }, `${sec}s (${sec / 5} beats)`)));
    durSel.addEventListener("change", () => { S.newDuration = Number(durSel.value) || 30; });

    const presets = d.style_presets || [];
    const formats = d.format_presets || [];
    const stSel = h("select", { class: "field sm" },
      presets.map((p) => h("option", { value: p.id, selected: S.newStyle === p.id || null }, `${STYLE_SHORT[p.id] || p.label} - ${p.label}`)));
    stSel.addEventListener("change", () => {
      S.newStyle = stSel.value;
      const match = formats.find((f) => f.style_id === S.newStyle);
      if (match) S.newFormat = match.id;
      draw();
    });

    const fmtSel = h("select", { class: "field sm", "aria-label": "Video format" },
      formats.map((f) => h("option", { value: f.id, selected: S.newFormat === f.id || null }, f.label)));
    fmtSel.addEventListener("change", () => {
      S.newFormat = fmtSel.value;
      const f = formats.find((x) => x.id === S.newFormat);
      if (f && f.style_id) S.newStyle = f.style_id;
      draw();
    });
    const curFmt = formats.find((f) => f.id === S.newFormat);

    const platSel = h("select", { class: "field sm", "aria-label": "Target Platform" },
      PLATFORMS.map((p) => h("option", { value: p.value, selected: S.newPlatform === p.value || null }, p.label)));
    platSel.addEventListener("change", () => { S.newPlatform = platSel.value || "meta"; });

    let extraField = null;
    if (S.newMode === "paste") {
      const ta = h("textarea", { class: "cvd-ta", placeholder: "Paste spoken script lines (separated by lines or paragraphs)..." });
      ta.value = S.newRawScript;
      ta.addEventListener("input", () => { S.newRawScript = ta.value; });
      extraField = h("label", { class: "cvd-fl" }, h("span", null, "Spoken Script"), ta);
    } else if (S.newMode === "from_idea") {
      const ta = h("textarea", { class: "cvd-ta", style: { minHeight: "100px" }, placeholder: "Type a hook or angle, or paste idea JSON..." });
      ta.value = S.newIdeaText;
      ta.addEventListener("input", () => { S.newIdeaText = ta.value; });
      extraField = h("label", { class: "cvd-fl" }, h("span", null, "Idea Hook or Campaign JSON"), ta);
    }

    return K.card({
      id: "cvd-new-card",
      title: "New 6-Stage Video Project",
      span: 12,
      tools: [
        modeSeg.el,
        S.data.active_project ? h("button", { type: "button", class: "btn line sm", onclick: () => { S.showNew = false; draw(); } }, "Cancel") : null,
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: createProject },
          S.busy === "create" ? "Creating..." : "Create Project"),
      ],
      body: h("div", { class: "cvd-new" },
        h("div", { class: "cvd-form-row" },
          h("label", { class: "cvd-fl", style: { gridColumn: "span 2" } }, h("span", null, "Project Title"), titleInp),
          h("label", { class: "cvd-fl" }, h("span", null, "Target Platform"), platSel),
          h("label", { class: "cvd-fl" }, h("span", null, "Product"), prodSel),
          h("label", { class: "cvd-fl" }, h("span", null, "Avatar"), avSel),
          h("label", { class: "cvd-fl" }, h("span", null, "Duration"), durSel),
          formats.length ? h("label", { class: "cvd-fl" },
            h("span", { class: "cvd-fl-h" }, "Format", curFmt && curFmt.summary ? K.help(noEmDash(curFmt.summary)) : null),
            fmtSel) : null,
          h("label", { class: "cvd-fl" }, h("span", null, "Initial Visual Style"), stSel)),
        extraField),
    });
  }

  function hookPackCard(d) {
    const pack = d.latest_hook_pack || null;
    const hooks = (pack && pack.hooks) || [];
    const proj = d.active_project || null;
    const btn = h("button", { type: "button", class: hooks.length ? "btn line sm" : "btn primary sm", disabled: !!S.busy, onclick: runHookPack },
      S.busy === "hook_pack" ? "Making..." : (hooks.length ? "Make a new pack" : "Make hook pack"));
    const tactics = (pack && pack.tactics) || Object.keys(TACTIC_LABELS);
    const body = hooks.length
      ? h("div", { class: "cvd-hp" }, tactics.map((t) => {
        const rows = hooks.filter((x) => x.tactic === t);
        if (!rows.length) return null;
        return h("div", { class: "cvd-hp-col" },
          h("strong", { class: "cvd-hp-h" }, TACTIC_LABELS[t] || t),
          ...rows.map((hk) => h("div", { class: "cvd-hook-card" },
            h("div", { class: "cvd-hook-top" },
              h("span", { style: { fontSize: "12px", fontWeight: 600 } }, noEmDash(hk.hook_archetype || "Hook")),
              K.chip(noEmDash(hk.awareness_stage || "Aware"), "neutral")),
            h("div", { class: "cvd-hp-line" }, noEmDash(hk.spoken_line || "")),
            hk.visual_cue ? h("div", { class: "cvd-hp-sub" }, `Shot: ${noEmDash(hk.visual_cue)}`) : null,
            hk.on_screen_text ? h("div", { class: "cvd-hp-sub" }, `On screen: ${noEmDash(hk.on_screen_text)}`) : null,
            h("div", { class: "cvd-hook-top" },
              receiptLine(hk.grounding_receipt),
              h("span", { style: { display: "flex", gap: "6px" } },
                h("button", { type: "button", class: "btn text sm", onclick: () => copyText(hk.spoken_line || "", "Hook") }, "Copy"),
                proj ? h("button", { type: "button", class: "btn line sm", onclick: () => useHookLine(hk.spoken_line) }, "Use as opening") : null)))));
      }))
      : h("p", { class: "muted", style: { margin: "0", fontSize: "12.5px" } },
        "Twelve opening lines for the first 3 seconds.");
    return K.card({
      id: "cvd-hook-pack",
      title: "Hook pack",
      help: "Visual, voiceover, creator and pattern-break openings from your brand files. Test several on one body.",
      span: 12,
      sub: pack ? `${noEmDash(pack.product || "")}${pack.avatar ? ` · ${noEmDash(pack.avatar)}` : ""}` : "",
      tools: [btn],
      body,
    });
  }

  function renderStage1(proj) {
    const s1 = (proj.stages && proj.stages.script) || {};
    const titleInp = h("input", { class: "field sm", type: "text", value: S.titleDraft });
    titleInp.addEventListener("input", () => { S.titleDraft = titleInp.value; });

    const durSel = h("select", { class: "field sm" },
      [15, 30, 45, 60].map((sec) => h("option", { value: String(sec), selected: Number(S.durDraft) === sec || null }, `${sec}s (${sec / 5} beats)`)));
    durSel.addEventListener("change", () => { S.durDraft = Number(durSel.value) || 30; });

    const ta = h("textarea", { class: "cvd-ta" });
    ta.value = S.scriptDraft;
    ta.addEventListener("input", () => { S.scriptDraft = ta.value; });

    const words = (S.scriptDraft.trim().match(/\S+/g) || []).length;
    const hooks = s1.hook_variants || [];
    const outline = s1.beat_outline || {};
    const spine = Array.isArray(s1.five_beat_spine) ? s1.five_beat_spine : [];

    const leftCol = K.card({
      id: "cvd-s1-edit",
      title: "Stage 1: Editable Script & Duration",
      span: 12,
      sub: `${words} words (target ~${s1.target_words || Math.round(S.durDraft * 2.5)}w for ${S.durDraft}s)`,
      tools: [
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: !!S.busy,
          onclick: () => updateStage(1, { regenerate: true, duration_sec: S.durDraft, title: noEmDash(S.titleDraft) }, { toastMsg: "Regenerated script from Brand Brain." }),
        }, "Regenerate Script"),
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy,
          onclick: () => updateStage(1, {
            title: noEmDash(S.titleDraft),
            duration_sec: S.durDraft,
            spoken_script: noEmDash(S.scriptDraft),
          }, { nextStage: 2, toastMsg: "Saved script & re-sliced storyboard." }),
        }, "Save & Next: Avatar →"),
      ],
      body: h("div", { class: "cvd-new" },
        h("div", { class: "cvd-form-row" },
          h("label", { class: "cvd-fl", style: { gridColumn: "span 2" } }, h("span", null, "Project Title"), titleInp),
          h("label", { class: "cvd-fl" }, h("span", null, "Duration (5s Beat Slicing)"), durSel)),
        h("label", { class: "cvd-fl" }, h("span", null, "Spoken Script (zero em dashes)"), ta)),
    });

    const rightCol = K.card({
      id: "cvd-s1-hooks",
      title: "Hook Variants & Beat Summary",
      span: 12,
      sub: "Click any hook to swap your opening line",
      body: h("div", { class: "cvd-new" },
        h("div", { class: "cvd-hooks" }, hooks.map((hk) => h("div", { class: "cvd-hook-card" },
          h("div", { class: "cvd-hook-top" },
            h("strong", { style: { fontSize: "12px" } }, hk.tactic || "Hook"),
            K.chip(hk.awareness || "Aware", "neutral"),
            h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => useHookLine(hk.line),
            }, "Use Hook")),
          h("div", { style: { fontSize: "12.5px", color: "var(--text-2)" } }, noEmDash(hk.line || ""))))),
        spine.length
          ? h("div", { class: "cvd-beats-sum" },
            h("div", { class: "cvd-spine-h" },
              h("strong", null, "5-beat spine"),
              K.help("Hook, Setup, Demo, an honest Turn, and a soft call to action. Each beat checks its words fit its seconds.")),
            ...spine.map((b) => h("div", { class: ["cvd-beat-sum-row", b.fits_time === false && "long"] },
              h("b", null, noEmDash(b.label || b.beat)),
              h("span", { class: "cvd-beat-t num" }, b.time_range || ""),
              h("span", null, noEmDash(b.spoken_line || "")),
              b.fits_time === false
                ? h("small", { class: "cvd-beat-warn" }, `Too long: ${b.spoken_words} words, aim for ${b.max_words}`)
                : null)))
          : h("div", { class: "cvd-beats-sum" },
            ["Hook", "Setup", "Demo", "Turn", "CTA"].filter((k) => outline[k]).map((k) =>
              h("div", { class: "cvd-beat-sum-row" }, h("b", null, k), h("span", null, noEmDash(outline[k]))))),
        receiptLine(s1.grounding_receipt || proj.grounding_receipt)),
    });

    return h("div", { class: "cvd-s1-grid" }, leftCol, rightCol);
  }

  function renderStage2(proj, d) {
    const s2 = (proj.stages && proj.stages.avatar) || {};
    const selId = s2.selected_avatar_id;
    const list = d.avatars_registry || s2.available_avatars || [];

    const nameInp = h("input", { class: "field sm", type: "text", placeholder: "Display name (optional, e.g. 'Studio Creator Maya')", value: S.avatarNameInp });
    nameInp.addEventListener("input", () => { S.avatarNameInp = nameInp.value; });

    const fileInp = h("input", { type: "file", class: "field sm", accept: ".png,.jpg,.jpeg,.webp,.gif" });
    fileInp.addEventListener("change", () => {
      const f = fileInp.files && fileInp.files[0];
      if (f) handleAvatarUpload(f);
      fileInp.value = "";
    });

    return K.card({
      id: "cvd-s2-avatar",
      title: "Stage 2: Select or Upload Creator Avatar",
      span: 12,
      sub: "Uploaded photos are saved and used in Character Sheets",
      tools: [
        h("button", { type: "button", class: "btn primary sm", onclick: () => { S.activeStage = 3; draw(); } }, "Next: Visual Style →"),
      ],
      body: h("div", null,
        h("div", { class: "cvd-up-box" },
          h("strong", { style: { fontSize: "12.5px" } }, "Upload Custom Creator / Spokesperson Image"),
          h("div", { class: "cvd-form-row" },
            h("label", { class: "cvd-fl" }, h("span", null, "Avatar Name"), nameInp),
            h("label", { class: "cvd-fl" }, h("span", null, "Image File (PNG / JPG / WEBP / GIF)"), fileInp))),
        h("div", { class: "cvd-av-grid" }, list.map((av) => {
          const isOn = av.id === selId;
          const avatarMedia = av.image_url
            ? h("img", { class: "cvd-av-img", src: av.image_url, alt: av.name })
            : h("div", { class: "cvd-av-init" }, String(av.name || "A").charAt(0).toUpperCase());
          return h("button", {
            type: "button",
            class: ["cvd-av-card", isOn && "on"],
            disabled: !!S.busy,
            onclick: () => updateStage(2, { avatar_id: av.id }, { nextStage: 3, toastMsg: `Selected avatar '${av.name}'.` }),
          },
          h("div", { class: "cvd-av-head" },
            avatarMedia,
            h("div", { style: { minWidth: "0" } },
              h("strong", { style: { display: "block", fontSize: "13px" } }, av.name),
              h("small", { class: "muted" }, `${av.role || "Creator"} · ${av.source || "preset"}`))),
          h("div", { style: { fontSize: "11.5px", color: "var(--text-2)" } }, noEmDash(av.appearance || "")),
          isOn ? K.chip("Selected", "good") : null);
        }))),
    });
  }

  function renderStage3(proj, d) {
    const presets = d.style_presets || [];
    const curStyle = proj.style || (proj.stages && proj.stages.style && proj.stages.style.selected_style) || "ugc";

    return K.card({
      id: "cvd-s3-style",
      title: "Stage 3: Choose Visual Style Bible (7 Presets)",
      span: 12,
      sub: "Updates sheets, storyboard and prompts",
      tools: [
        h("button", { type: "button", class: "btn primary sm", onclick: () => { S.activeStage = 4; draw(); } }, "Next: Character Sheets →"),
      ],
      body: h("div", { class: "cvd-style-grid" }, presets.map((p) => {
        const isOn = p.id === curStyle;
        return h("button", {
          type: "button",
          class: ["cvd-style-card", isOn && "on"],
          disabled: !!S.busy,
          onclick: () => updateStage(3, { style: p.id }, { nextStage: 4, toastMsg: `Applied '${STYLE_SHORT[p.id] || p.label}' visual bible.` }),
        },
        h("div", { class: "cvd-sheet-top" },
          h("strong", { style: { fontSize: "13.5px" } }, `${STYLE_SHORT[p.id] || p.label}`),
          isOn ? K.chip("Active", "good") : K.chip(p.aspect_ratio || "9:16", "neutral")),
        h("div", { style: { fontSize: "12px", fontWeight: 500, color: "var(--text)" } }, p.label),
        h("div", { style: { fontSize: "12px", color: "var(--text-2)" } }, noEmDash(p.tagline || "")),
        h("div", { style: { fontSize: "11px", color: "var(--muted)" } }, `Camera: ${noEmDash(p.camera_rules || "")}`),
        (p.banned_words && p.banned_words.length)
          ? h("div", { style: { fontSize: "11px", color: "var(--faint)" } }, `Banned words: ${p.banned_words.slice(0, 4).join(", ")}`)
          : null);
      })),
    });
  }

  function renderStage4(proj) {
    const sheets = (proj.stages && proj.stages.character_sheets) || [];
    return K.card({
      id: "cvd-s4-sheets",
      title: "Stage 4: Character & Prop Consistency Sheets",
      span: 12,
      sub: "Keeps face, outfit and product the same in every beat",
      tools: [
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: !!S.busy,
          onclick: () => updateStage(4, { regenerate: true }, { toastMsg: "Regenerated character sheets." }),
        }, "Regenerate Sheets"),
        h("button", { type: "button", class: "btn primary sm", onclick: () => { S.activeStage = 5; draw(); } }, "Next: 5s Storyboard →"),
      ],
      body: h("div", { class: "cvd-sheet-grid" }, sheets.map((sh) => h("article", { class: "cvd-sheet" },
        h("div", { class: "cvd-sheet-top" },
          h("div", { style: { display: "flex", alignItems: "center", gap: "10px" } },
            sh.reference_image_url ? h("img", { class: "cvd-sheet-img", src: sh.reference_image_url, alt: sh.name }) : null,
            h("div", null,
              h("strong", { style: { display: "block", fontSize: "13.5px" } }, sh.name),
              h("small", { class: "muted" }, sh.role || "character"))),
          h("span", { class: "cvd-tok" }, sh.consistency_token || "TOKEN")),
        h("div", { style: { fontSize: "12px", color: "var(--text-2)" } }, h("b", null, "Appearance: "), noEmDash(sh.appearance || "")),
        h("div", { style: { fontSize: "12px", color: "var(--text-2)" } }, h("b", null, "Wardrobe / Finish: "), noEmDash(sh.wardrobe || "")),
        h("div", { style: { fontSize: "11.5px", color: "var(--muted)" } }, h("b", null, "Lighting: "), noEmDash(sh.lighting || "")),
        h("pre", { class: "cvd-pre" }, noEmDash(sh.image_prompt || "")),
        h("div", { style: { display: "flex", justifyContent: "flex-end" } },
          h("button", { type: "button", class: "btn line sm", onclick: () => copyText(sh.image_prompt || "", "Character sheet prompt") }, "Copy Sheet Prompt"))))),
    });
  }

  function renderStage5(proj) {
    const beats = S.storyboardDraft || (proj.stages && proj.stages.storyboard) || [];
    return K.card({
      id: "cvd-s5-story",
      title: `Stage 5: ${beats.length} beats of 5 seconds (0-${beats.length * 5}s)`,
      span: 12,
      sub: "One shot, line and sound per 5-second clip",
      tools: [
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: !!S.busy,
          onclick: () => updateStage(5, { regenerate: true, duration_sec: proj.duration_sec }, { toastMsg: "Re-sliced 5s beat storyboard." }),
        }, "Re-slice 5s Beats"),
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: !!S.busy,
          onclick: () => updateStage(5, { storyboard: beats }, { toastMsg: "Saved storyboard & recompiled prompts." }),
        }, "Save Edits"),
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy,
          onclick: () => updateStage(5, { storyboard: beats }, { nextStage: 6, toastMsg: "Storyboard locked; prompts compiled." }),
        }, "Next: Prompts & Render →"),
      ],
      body: h("div", { class: "cvd-timeline" }, beats.map((b, idx) => {
        const inp = (label, key) => {
          const el = h("input", { class: "cvd-beat-inp", type: "text", value: b[key] || "" });
          el.addEventListener("input", () => { b[key] = el.value; });
          return h("label", { class: "cvd-fl" }, h("span", null, label), el);
        };
        return h("article", { class: "cvd-beat" },
          h("div", { class: "cvd-beat-h" },
            h("span", { class: "cvd-beat-tr num" }, `Beat ${b.beat_number || (idx + 1)} · ${b.time_range}`),
            K.chip(b.conversion_role || "Beat", "neutral")),
          inp("Shot Type", "shot_type"),
          inp("Camera Movement", "camera_movement"),
          inp("Subject Action", "subject_action"),
          inp("Dialogue / VO", "dialogue_vo"),
          inp("On-Screen Overlay Text", "on_screen_text"),
          inp("SFX / Room Tone", "sfx"),
          b.rendered_clip_url && !b.job_id ? h("video", { class: "cvd-video", controls: true, src: b.rendered_clip_url }) : null);
      })),
    });
  }

  function renderStage6(proj, d) {
    const p6 = (proj.stages && proj.stages.prompts_and_render) || {};
    const activePlat = proj.platform || "meta";
    const beats = (proj.stages && proj.stages.storyboard) || [];
    const perBeat = p6.per_beat || [];
    const provs = d.providers || {};

    const modelSeg = K.seg(MODELS, S.activeModel, (v) => { S.activeModel = v; draw(); }, { small: true });
    const allPackage = S.activeModel === "seedance" && p6.full_seedance_package
      ? p6.full_seedance_package
      : perBeat.map((pb, i) => `--- Beat ${i + 1} (${pb.time_range} | ${pb.conversion_role}) ---\n${pb[S.activeModel] || pb.seedance || ""}`).join("\n\n");

    const provStatus = provs[S.activeModel]
      ? K.chip(`${MODELS.find((m) => m.value === S.activeModel)?.label} ready`, "good")
      : (S.activeModel === "veo3"
        ? K.setup.button("gemini", { label: "Set up Veo", kind: "line", onDone: async () => { await reloadState(proj.id); draw(); } })
        : h("span", { style: { display: "inline-flex", alignItems: "center", gap: "4px" } },
          K.chip("Prompts only", "attention"),
          K.help("No render service for this model yet. Copy the prompts into its own app.")));

    const p6Sub = `${noEmDash(p6.aspect_ratio || (activePlat === "google" ? "16:9 / 9:16 Shorts" : "9:16 vertical"))} · ${beats.length} x 5s beats · ${noEmDash(PLATFORM_HINTS[activePlat] || "3s Meta hook")}`;

    return K.card({
      id: "cvd-s6-render",
      title: "Stage 6: Model-Specific Video Prompts & Clip Render",
      span: 12,
      sub: p6Sub,
      tools: [
        modelSeg.el,
        provStatus,
        h("button", { type: "button", class: "btn line sm", onclick: () => copyText(allPackage, "All beat prompts") }, "Copy All"),
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: !!S.busy,
          onclick: () => updateStage(6, { regenerate: true }, { toastMsg: "Recompiled Stage 6 prompts." }),
        }, "Rebuild Prompts"),
      ],
      body: h("div", { class: "cvd-p6-list" }, perBeat.map((pb, i) => {
        const beat = beats[i] || {};
        const promptTxt = pb[S.activeModel] || pb.seedance || "";
        const busy = !!S.beatBusy[i];
        return h("article", { class: "cvd-p6-card" },
          h("div", { class: "cvd-beat-h" },
            h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
              h("span", { class: "cvd-beat-tr num" }, `Beat ${i + 1} (${pb.time_range})`),
              K.chip(pb.conversion_role || "Beat", "neutral"),
              beat.render_status && beat.render_status !== "not_rendered"
                ? K.chip(`${beat.render_status}${beat.render_provider ? ` · ${beat.render_provider}` : ""}`, beat.render_status === "error" ? "bad" : "good")
                : null),
            h("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap" } },
              h("button", { type: "button", class: "btn line sm", onclick: () => copyText(promptTxt, `Beat ${i + 1} prompt`) }, "Copy Beat"),
              h("button", {
                type: "button",
                class: "btn primary sm",
                disabled: busy || !!S.busy,
                onclick: () => renderBeatClip(i),
              }, busy ? "Rendering..." : "Render Clip"))),
          h("pre", { class: "cvd-pre" }, noEmDash(promptTxt)),
          beat.rendered_clip_url && String(beat.rendered_clip_url).startsWith("/api/")
            ? h("video", { class: "cvd-video", controls: true, src: beat.rendered_clip_url })
            : (beat.rendered_clip_url ? h("a", { href: beat.rendered_clip_url, target: "_blank", rel: "noopener", class: "btn line sm", style: { justifySelf: "start" } }, "Open Rendered Clip ↗") : null));
      })),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const projects = d.projects || [];
    const active = d.active_project || null;

    const projSel = h("select", { class: "field sm", "aria-label": "Select video project" },
      projects.length
        ? projects.map((p) => h("option", { value: p.id, selected: active && active.id === p.id || null },
          `${p.title} (${p.duration_sec}s · ${STYLE_SHORT[p.style] || p.style})`))
        : h("option", { value: "" }, "No projects yet"));
    projSel.addEventListener("change", async () => {
      if (!projSel.value) return;
      S.projectId = projSel.value;
      S.activeStage = 1;
      await reloadState(projSel.value);
      draw();
    });

    const activePlat = (active && active.platform) || "meta";
    const platChipKind = activePlat === "google" ? "good" : (activePlat === "both" ? "attention" : "neutral");
    const pacingHint = (active && active.hook_pacing_cue) || PLATFORM_HINTS[activePlat] || "3s Meta hook";

    const topBar = h("div", { class: "cvd-top" },
      h("div", { class: "cvd-top-l" },
        projSel,
        active ? K.chip(PLATFORM_BADGES[activePlat] || "Meta", platChipKind) : null,
        active ? K.chip(noEmDash(pacingHint), "line") : null,
        active ? K.chip(`${active.duration_sec}s · ${STYLE_SHORT[active.style] || active.style}`, "neutral") : null,
        active && active.format_preset ? K.chip(((d.format_presets || []).find((f) => f.id === active.format_preset) || {}).label || "Video", "line") : null,
        active && active.sent_to_launch ? K.chip("Staged in Launch", "good") : null),
      h("div", { class: "cvd-top-r" },
        h("button", { type: "button", class: "btn line sm", onclick: () => { S.showNew = !S.showNew; draw(); } },
          S.showNew ? "Close New Form" : "+ New Video Project"),
        active ? h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy,
          onclick: sendProjectToLaunch,
        }, S.busy === "launch" ? "Staging..." : "Send to Launch →") : null));

    const parts = [topBar];
    if (S.showNew || !active) parts.push(newProjectCard(d));

    if (active) {
      const doneSet = new Set(active.completed_stages || []);
      const stepper = h("nav", { class: "cvd-stepper", "aria-label": "6-Stage Video Pipeline" },
        STAGES.map((st) => h("button", {
          type: "button",
          class: ["cvd-step", doneSet.has(st.num) && "done"],
          "aria-current": S.activeStage === st.num ? "step" : null,
          onclick: () => { S.activeStage = st.num; draw(); },
        },
        h("span", { class: "cvd-step-num num" }, doneSet.has(st.num) ? "✓" : String(st.num)),
        h("span", { class: "cvd-step-lbl" }, st.label.replace(/^\d+\.\s*/, "")))));
      parts.push(stepper);

      if (S.activeStage === 1) parts.push(renderStage1(active), hookPackCard(d));
      else if (S.activeStage === 2) parts.push(renderStage2(active, d));
      else if (S.activeStage === 3) parts.push(renderStage3(active, d));
      else if (S.activeStage === 4) parts.push(renderStage4(active));
      else if (S.activeStage === 5) parts.push(renderStage5(active));
      else parts.push(renderStage6(active, d));
    } else {
      parts.push(hookPackCard(d));
    }

    ROOT.replaceChildren(h("div", { class: "cvd-wrap" }, ...parts));
  }

  async function render(el, ctx) {
    ROOT = el;
    CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try {
      await reloadState(S.projectId);
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, {
        art: "plug",
        title: "Could not load Video Ads Pipeline",
        hint: e.message,
        action: { label: "Try again", onClick: () => render(el, ctx) },
      });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    // Hand-off from the Static Ads gap check ("Open Video Ads" on a missing video format)
    try {
      const want = sessionStorage.getItem("aib-cvd-format");
      if (want) {
        sessionStorage.removeItem("aib-cvd-format");
        const f = (S.data.format_presets || []).find((x) => x.id === want);
        if (f) { S.newFormat = f.id; S.newStyle = f.style_id || S.newStyle; S.showNew = true; }
      }
    } catch (e) { /* noop */ }
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "creative-video",
    label: "Video Ads",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "video ads ugc storyboard 5s beats spine hook pack format presets podcast talking object seedance higgsfield veo kling character sheets avatar",
  });
})();
