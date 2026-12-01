/* Central Living Brand Brain (#brandbrain): Overview & Diagnosis, 9 Canonical Files Editor,
   Avatars & Grounding Inspector, Product Assets Gallery, and Living Change Log.
   Styles: screens/brandbrain.css (prefix bb-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9.5 4A3.5 3.5 0 0 0 6 7.5v.3A3.2 3.2 0 0 0 4 10.8a3.2 3.2 0 0 0 2 3V15a3.5 3.5 0 0 0 3.5 3.5h2V4h-2z"/><path d="M14.5 4A3.5 3.5 0 0 1 18 7.5v.3a3.2 3.2 0 0 1 2 3 3.2 3.2 0 0 1-2 3V15a3.5 3.5 0 0 1-3.5 3.5h-2V4h2z"/><path d="M9.5 9.5h-1M9.5 13.5H8M14.5 9.5h1M14.5 13.5H16"/></svg>';
  const ABOUT = {
    title: "Brand Brain",
    body: "Canonical 9-file Living Brand Brain: brand guidelines, catalog positioning, grounded avatars, diagnosis, change log, winning ads, and product asset gallery.",
  };

  const S = {
    data: null,
    tab: "overview",
    selectedFile: "brain.md",
    fileData: null,
    editorText: "",
    dirty: false,
    previewMode: false,
    assetQuery: "",
    assetLimit: 24,
    learnKind: "recent_change",
    busy: "",
  };
  let ROOT = null, CTX = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  function renderMd(md) {
    const out = h("div", { class: "bb-md" });
    const lines = String(md || "").split(/\r?\n/);
    let ul = null, ol = null, tbl = null;
    const flush = () => { ul = null; ol = null; tbl = null; };
    const inline = (txt) => {
      const frag = document.createDocumentFragment();
      const parts = String(txt).split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g);
      for (const p of parts) {
        if (!p) continue;
        if (p.startsWith("**") && p.endsWith("**")) frag.append(h("strong", null, p.slice(2, -2)));
        else if (p.startsWith("`") && p.endsWith("`")) frag.append(h("code", null, p.slice(1, -1)));
        else if (p.startsWith("*") && p.endsWith("*")) frag.append(h("em", null, p.slice(1, -1)));
        else frag.append(document.createTextNode(p));
      }
      return frag;
    };
    for (const raw of lines) {
      const ln = raw.trim();
      if (!ln || ln === "---") { flush(); continue; }
      if (ln.startsWith("|") && ln.endsWith("|")) {
        ul = null; ol = null;
        const cells = ln.slice(1, -1).split("|").map((c) => c.trim());
        if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
        if (!tbl) {
          tbl = h("table", { class: "bb-tbl" }, h("thead", null, h("tr", null, cells.map((c) => h("th", null, inline(c))))), h("tbody"));
          out.append(h("div", { class: "tw" }, tbl));
        } else {
          tbl.tBodies[0].append(h("tr", null, cells.map((c) => h("td", null, inline(c)))));
        }
        continue;
      }
      tbl = null;
      if (ln.startsWith("### ")) { flush(); out.append(h("h4", null, inline(ln.slice(4)))); }
      else if (ln.startsWith("## ")) { flush(); out.append(h("h3", null, inline(ln.slice(3)))); }
      else if (ln.startsWith("# ")) { flush(); out.append(h("h2", null, inline(ln.slice(2)))); }
      else if (ln.startsWith("> ")) { flush(); out.append(h("blockquote", null, inline(ln.slice(2)))); }
      else if (ln.startsWith("- ") || ln.startsWith("* ")) {
        ol = null;
        if (!ul) { ul = h("ul", { class: "bb-list" }); out.append(ul); }
        ul.append(h("li", null, inline(ln.slice(2))));
      } else if (/^\d+\.\s+/.test(ln)) {
        ul = null;
        if (!ol) { ol = h("ol", { class: "bb-list" }); out.append(ol); }
        ol.append(h("li", null, inline(ln.replace(/^\d+\.\s+/, ""))));
      } else {
        flush();
        out.append(h("p", null, inline(ln)));
      }
    }
    return out;
  }

  async function reloadState({ keepFile = true } = {}) {
    S.data = await CTX.api("/api/desk/brandbrain/state", { fresh: true });
    if (keepFile && S.selectedFile) {
      await loadFile(S.selectedFile, { force: true });
    }
  }

  async function loadFile(name, { force = false } = {}) {
    if (!force && S.fileData && S.fileData.name === name && !S.dirty) return;
    S.selectedFile = name;
    try {
      const f = await CTX.api(`/api/desk/brandbrain/file?name=${encodeURIComponent(name)}`, { fresh: true });
      S.fileData = f;
      S.editorText = f.content || "";
      S.dirty = false;
    } catch (e) {
      K.toast(e.message, "err");
    }
  }

  async function runReview() {
    S.busy = "review"; draw();
    try {
      const r = await CTX.api("/api/desk/brandbrain/review", { method: "POST", body: {} });
      await reloadState({ keepFile: S.tab === "files" });
      K.toast(r.grounding_review?.summary || "Grounding review finished.", "ok");
    } catch (e) { K.toast(e.message, "err"); }
    S.busy = ""; draw();
  }

  async function runSyncMeta() {
    S.busy = "sync_meta"; draw();
    try {
      const r = await CTX.api("/api/desk/brandbrain/sync_meta", { method: "POST", body: {} });
      await reloadState({ keepFile: S.tab === "files" });
      if (r.ok) {
        const s = r.sync || {};
        K.toast(`Synced ${(s.winners || []).length} winners and ${(s.losers || []).length} bleeders from Meta.`, "ok");
      } else {
        K.toast(r.sync?.reason || "No Meta performance data found.", "warn");
      }
    } catch (e) { K.toast(e.message, "err"); }
    S.busy = ""; draw();
  }

  function openScrapeModal() {
    const meta = S.data?.metadata || {};
    const urlInp = h("input", { class: "field", type: "url", placeholder: "https://yourbrand.com", value: meta.store_url || "" });
    const imgChk = h("input", { type: "checkbox", checked: true });
    UI.modal({
      title: "Scrape Website & Product Catalog",
      body(el) {
        el.append(
          h("div", { class: "bb-form" },
            h("label", { class: "bb-fl" }, h("span", null, "Storefront URL"), urlInp),
            h("label", { style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12.5px", cursor: "pointer" } },
              imgChk, h("span", null, "Download product gallery images into brand_brain/assets/")))
        );
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Start Scrape",
          kind: "primary",
          async onClick() {
            const url = urlInp.value.trim();
            if (!url) { K.toast("Enter a website URL first.", "warn"); return false; }
            S.busy = "scrape"; draw();
            try {
              const r = await CTX.api("/api/desk/brandbrain/scrape", {
                method: "POST",
                body: { url, download_images: !!imgChk.checked },
              });
              await reloadState({ keepFile: S.tab === "files" });
              const sc = r.scrape || {};
              if (sc.ok) K.toast(`Imported ${sc.products_found || 0} products and ${sc.images_downloaded || 0} images.`, "ok");
              else K.toast("Website blocked automated access or returned no data.", "warn");
            } catch (e) {
              K.toast(e.message, "err");
            }
            S.busy = ""; draw();
            return true;
          },
        },
      ],
    });
  }

  async function runBootstrap() {
    S.busy = "bootstrap"; draw();
    try {
      const r = await CTX.api("/api/desk/brandbrain/bootstrap", { method: "POST", body: {} });
      S.data = r.state || await CTX.api("/api/desk/brandbrain/state", { fresh: true });
      await loadFile(S.selectedFile, { force: true });
      K.toast("Bootstrapped canonical 9-file Brand Brain.", "ok");
    } catch (e) { K.toast(e.message, "err"); }
    S.busy = ""; draw();
  }

  function headerBar(d) {
    const rev = d.grounding_review || {};
    const meta = d.metadata || {};
    const assets = d.assets || {};
    const score = Number(rev.score || 0);
    const verdict = score >= 85 ? "good" : score >= 55 ? "attention" : "bad";
    const hashShort = d.brain_hash ? String(d.brain_hash).slice(0, 12) : "n/a";
    const legacyCount = (d.files || []).filter((f) => f.kind === "legacy").length;
    const missingCount = (rev.missing_files || []).length;

    const tools = [
      h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runReview },
        S.busy === "review" ? "Reviewing..." : "Run Grounding Review"),
      h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runSyncMeta },
        S.busy === "sync_meta" ? "Syncing..." : "Sync Meta Winners"),
      h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: openScrapeModal },
        S.busy === "scrape" ? "Scraping..." : "Scrape Website"),
    ];
    if (missingCount > 0 && legacyCount > 0) {
      tools.unshift(h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runBootstrap },
        S.busy === "bootstrap" ? "Migrating..." : "Bootstrap Legacy"));
    }

    return K.takeaway({
      verdict,
      status: `${rev.files_present || 0}/9 files · ${rev.em_dash_count || 0} em dashes`,
      say: rev.summary || "",
      numbers: [
        { id: "bb-score", label: "Health Score", value: `${score} / 100`, sub: rev.grade || "incomplete",
          help: "Phase 6 grounding audit score across file completeness, zero em dashes, quote grounding, diagnosis, and consistency." },
        { id: "bb-hash", label: "Brain Hash", value: hashShort, sub: "SHA-256 packet",
          help: `Full SHA-256: ${d.brain_hash || "none"}` },
        { id: "bb-avatars", label: "Grounded Avatars", value: `${meta.grounded_avatars || 0} / ${meta.total_avatars || 0}`,
          sub: rev.avatars_inferred ? `${rev.avatars_inferred} inferred` : "quote verified" },
        { id: "bb-skus", label: "Catalog SKUs", num: Number(meta.catalog_count || 0), fmt: fmt.num,
          sub: meta.hero_product ? String(meta.hero_product).slice(0, 28) : "no hero set" },
        { id: "bb-imgs", label: "Asset Images", num: Number(assets.image_count || 0), fmt: fmt.num,
          sub: `${assets.product_count || 0} product folders` },
      ],
      tools,
    });
  }

  function overviewTab(d) {
    const diag = d.diagnosis || {};
    const meta = d.metadata || {};
    const voice = meta.voice || {};
    const colors = meta.colors || [];
    const guardrails = meta.guardrails || [];
    const phrases = meta.key_phrases || [];
    const decisions = diag.key_decisions || [];
    const works = diag.what_works || [];
    const avoid = diag.what_to_avoid || [];
    const questions = diag.open_questions || [];

    const diagCard = K.card({
      id: "bb-diag",
      title: "Brand Diagnosis",
      span: 12,
      sub: diag.last_updated ? `Updated ${diag.last_updated}` : null,
      body: h("div", null,
        h("p", { class: "bb-diag-quote" }, diag.has_diagnosis ? diag.diagnosis : "Brand Diagnosis not yet populated. Click Run Grounding Review to synthesize."),
        h("dl", { class: "bb-kv" },
          h("div", { class: "bb-kv-item" }, h("dt", null, "Market awareness"), h("dd", null, diag.market_awareness || "Not specified")),
          h("div", { class: "bb-kv-item" }, h("dt", null, "Highest-intensity persona"), h("dd", null, diag.highest_intensity_persona || "Not specified")),
          h("div", { class: "bb-kv-item" }, h("dt", null, "Biggest opportunity"), h("dd", null, diag.biggest_opportunity || "Not specified")),
          h("div", { class: "bb-kv-item" }, h("dt", null, "Hero product"), h("dd", null, meta.hero_product || "Not specified")))),
    });

    const identityCard = K.card({
      id: "bb-identity",
      title: "Colors, Voice & Guardrails",
      span: 12,
      sub: meta.store_url || null,
      body: h("div", { style: { display: "grid", gap: "14px" } },
        colors.length ? h("div", { class: "bb-swatches" }, colors.map((c) => h("div", { class: "bb-swatch" },
          h("span", { class: "bb-swatch-chip", style: { background: c.hex || "#888" } }),
          h("div", { class: "bb-swatch-meta" }, h("b", null, c.name || c.hex), h("small", null, `${c.hex || ""} ${c.role ? "· " + c.role : ""}`))))) : null,
        h("dl", { class: "bb-kv" },
          h("div", { class: "bb-kv-item" }, h("dt", null, "Voice personality"), h("dd", null, voice.personality || "Not set")),
          h("div", { class: "bb-kv-item" }, h("dt", null, "Writes like"), h("dd", null, voice.writes_like || "Not set"))),
        guardrails.length ? h("div", null,
          h("div", { style: { font: "600 12px var(--sans)", color: "var(--muted)", marginBottom: "6px" } }, "Brand Guardrails"),
          h("ul", { class: "bb-list" }, guardrails.slice(0, 8).map((g) => h("li", null, g)))) : null,
        phrases.length ? h("div", null,
          h("div", { style: { font: "600 12px var(--sans)", color: "var(--muted)", marginBottom: "6px" } }, "Key Phrases"),
          h("div", { class: "bb-tags" }, phrases.slice(0, 10).map((p) => h("span", { class: "bb-tag" }, p)))) : null),
    });

    const decCard = K.card({
      id: "bb-decisions",
      title: "Key Decisions",
      span: 6,
      sub: `${decisions.length} logged`,
      body: decisions.length
        ? h("div", { class: "tw" }, h("table", { class: "bb-tbl" },
          h("thead", null, h("tr", null, h("th", null, "Date"), h("th", null, "Decision"), h("th", null, "Why"))),
          h("tbody", null, decisions.slice(0, 12).map((r) => h("tr", null,
            h("td", { class: "num", style: { whiteSpace: "nowrap" } }, r.date || "-"),
            h("td", null, r.decision),
            h("td", null, r.why || "-"))))))
        : K.emptyState(null, { art: "inbox", title: "No decisions logged yet" }),
    });

    const worksCard = K.card({
      id: "bb-works",
      title: "What We Know Works",
      span: 6,
      sub: `${works.length} signals`,
      body: works.length
        ? h("ul", { class: "bb-list" }, works.slice(0, 12).map((w) => h("li", null, w)))
        : K.emptyState(null, { art: "chart", title: "No proven learnings yet" }),
    });

    const avoidCard = K.card({
      id: "bb-avoid",
      title: "What to Avoid",
      span: 6,
      sub: `${avoid.length} guardrails`,
      body: avoid.length
        ? h("ul", { class: "bb-list" }, avoid.slice(0, 12).map((w) => h("li", null, w)))
        : K.emptyState(null, { art: "calm", title: "No anti-patterns logged" }),
    });

    const qCard = K.card({
      id: "bb-openq",
      title: "Open Questions",
      span: 6,
      sub: `${questions.length} open`,
      body: questions.length
        ? h("ul", { class: "bb-list" }, questions.slice(0, 12).map((q) => h("li", null, q)))
        : K.emptyState(null, { art: "calm", title: "No open questions" }),
    });

    return h("div", { class: "bb-grid" },
      h("div", { class: "bb-span-12" }, diagCard),
      h("div", { class: "bb-span-12" }, identityCard),
      h("div", { class: "bb-span-6" }, decCard),
      h("div", { class: "bb-span-6" }, worksCard),
      h("div", { class: "bb-span-6" }, avoidCard),
      h("div", { class: "bb-span-6" }, qCard));
  }

  function filesTab(d) {
    const files = d.files || [];
    const canon = files.filter((f) => f.kind === "canonical");
    const legacy = files.filter((f) => f.kind === "legacy");

    const selectFile = async (fname) => {
      await loadFile(fname, { force: true });
      draw();
    };

    const pill = (f) => {
      const dotCls = !f.exists || f.status === "missing" ? "miss" : f.em_dash_count > 0 ? "warn" : "ok";
      return h("button", {
        type: "button",
        class: "bb-file-pill",
        "aria-selected": String(S.selectedFile === f.name),
        onclick: () => selectFile(f.name),
      },
      h("span", { style: { display: "inline-flex", alignItems: "center", gap: "8px", minWidth: 0 } },
        h("i", { class: ["bb-dot", dotCls] }),
        h("span", { class: "bb-file-name", title: f.name }, f.name)),
      h("span", { class: "bb-file-meta num" }, f.exists ? `${f.line_count}L` : "missing"));
    };

    const rail = h("aside", { class: "bb-file-rail", "aria-label": "Brand Brain files" },
      h("div", { class: "bb-file-grp" }, "9 Canonical Files"),
      ...canon.map(pill),
      ...(legacy.length ? [h("div", { class: "bb-file-grp" }, `Legacy (${legacy.length})`), ...legacy.map(pill)] : []));

    const fd = S.fileData || { name: S.selectedFile, exists: false, content: "", em_dashes: [] };
    const isLegacy = legacy.some((f) => f.name === S.selectedFile);
    const liveEmCount = (S.editorText.match(/\u2014/g) || []).length;
    const emChip = liveEmCount === 0
      ? K.chip("0 em dashes", "good")
      : K.chip(`${liveEmCount} em dashes`, "bad");

    const ta = h("textarea", { class: "bb-textarea", spellcheck: "true", readonly: isLegacy || null });
    ta.value = S.editorText;
    ta.addEventListener("input", () => {
      S.editorText = ta.value;
      S.dirty = true;
      const chipWrap = ROOT && ROOT.querySelector(".bb-em-slot");
      if (chipWrap) {
        const cnt = (S.editorText.match(/\u2014/g) || []).length;
        chipWrap.replaceChildren(cnt === 0 ? K.chip("0 em dashes", "good") : K.chip(`${cnt} em dashes`, "bad"));
      }
    });

    const saveFile = async () => {
      if (isLegacy) return;
      S.busy = "save"; draw();
      try {
        const r = await CTX.api("/api/desk/brandbrain/file", {
          method: "POST",
          body: { name: S.selectedFile, content: S.editorText, strip_em_dash: true, log_change: true },
        });
        S.fileData = r.file;
        S.editorText = r.file?.content || "";
        S.dirty = false;
        await reloadState({ keepFile: false });
        K.toast(`Saved ${S.selectedFile} (0 em dashes).`, "ok");
      } catch (e) { K.toast(e.message, "err"); }
      S.busy = ""; draw();
    };

    const editorCard = h("section", { class: "card" },
      h("div", { class: "bb-ed-head" },
        h("div", null,
          h("div", { class: "bb-ed-title" },
            h("h2", null, S.selectedFile),
            h("span", { class: "bb-em-slot" }, emChip),
            isLegacy ? K.chip("Legacy read-only", "neutral") : null),
          h("div", { class: "bb-ed-sub num" },
            fd.exists ? `${fmt.num(fd.size)} bytes · ${fd.line_count} lines · Updated ${fd.updated_at || "-"}` : "File not created yet")),
        h("div", { class: "bb-ed-tools" },
          liveEmCount > 0 && !isLegacy ? h("button", { type: "button", class: "btn line sm", onclick: () => {
            S.editorText = noEmDash(S.editorText); S.dirty = true; draw();
          } }, "Strip Em Dashes") : null,
          h("button", { type: "button", class: "btn line sm", onclick: () => { S.previewMode = !S.previewMode; draw(); } },
            S.previewMode ? "Edit Markdown" : "Preview"),
          !isLegacy ? h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: saveFile },
            S.busy === "save" ? "Saving..." : "Save File") : null)),
      liveEmCount > 0 ? h("div", { class: "bb-em-warn" },
        `Detected ${liveEmCount} em dash character(s). Saving automatically replaces em dashes with commas or hyphens.`) : null,
      S.previewMode ? renderMd(S.editorText || "_Empty file_") : ta);

    return h("div", { class: "bb-files-layout" }, rail, editorCard);
  }

  function avatarsTab(d) {
    const rev = d.grounding_review || {};
    const checks = rev.checks || [];
    const avatars = d.avatars || [];

    const checksCard = K.card({
      id: "bb-checks",
      title: "Grounding Check Findings",
      span: 12,
      sub: `Score ${rev.score || 0}/100 (${rev.grade || "incomplete"})`,
      tools: [h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: runReview }, "Re-run Check")],
      body: h("div", { class: "bb-checks" }, checks.map((c) => {
        const chipKind = c.status === "pass" ? "good" : c.status === "warn" ? "attention" : "bad";
        return h("div", { class: "bb-chk-row" },
          K.chip(c.status.toUpperCase(), chipKind),
          h("div", { class: "bb-chk-body" }, h("b", null, c.label), h("small", null, c.detail)),
          h("span", { class: "bb-chk-pts num" }, `${c.earned} / ${c.weight}`));
      })),
    });

    const avCards = avatars.length
      ? h("div", { class: "bb-avatars" }, avatars.map((a) => {
        const gChip = a.grounded
          ? K.chip(`Grounded (${a.quote_count || (a.quotes || []).length} quotes)`, "good")
          : a.inferred
            ? K.chip("Inferred", "attention")
            : K.chip("Ungrounded", "bad");
        const intKind = a.emotional_intensity === "high" ? "attention" : "neutral";
        return h("article", { class: "bb-av-card" },
          h("div", { class: "bb-av-top" },
            h("div", null, h("h3", null, a.name), a.role ? h("div", { class: "bb-av-role" }, a.role) : null),
            h("div", { class: "bb-av-badges" },
              a.share_pct != null ? K.chip(`${a.share_pct}% share`, "neutral") : null,
              a.emotional_intensity ? K.chip(`${a.emotional_intensity} intensity`, intKind) : null,
              gChip)),
          (a.quotes && a.quotes.length)
            ? h("ul", { class: "bb-quotes" }, a.quotes.map((q) => h("li", null, q)))
            : h("div", { class: "bb-inferred-box" },
              "Inferred from site copy and pre-launch research. Not yet grounded in verified customer reviews."),
          (a.pain_points && a.pain_points.length) ? h("div", null,
            h("div", { style: { font: "600 11.5px var(--sans)", color: "var(--muted)", marginBottom: "4px" } }, "Pain Points"),
            h("ul", { class: "bb-list" }, a.pain_points.map((p) => h("li", null, p)))) : null,
          (a.objections && a.objections.length) ? h("div", { class: "tw" },
            h("table", { class: "bb-tbl" },
              h("thead", null, h("tr", null, h("th", null, "Objection"), h("th", null, "Overcomes it"))),
              h("tbody", null, a.objections.map((o) => h("tr", null, h("td", null, o.objection), h("td", null, o.rebuttal)))))) : null,
          (a.hooks && a.hooks.length) ? h("div", null,
            h("div", { style: { font: "600 11.5px var(--sans)", color: "var(--muted)", marginBottom: "5px" } }, "Hooks That Work"),
            h("div", { class: "bb-tags" }, a.hooks.slice(0, 8).map((hk) => h("span", { class: "bb-tag" }, hk)))) : null);
      }))
      : K.emptyState(null, { art: "inbox", title: "No avatars parsed from customer-avatars.md" });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, checksCard, avCards);
  }

  function assetsTab(d) {
    const assets = d.assets || {};
    const allProds = assets.products || [];
    const q = S.assetQuery.trim().toLowerCase();
    const filtered = q
      ? allProds.filter((p) => p.name.toLowerCase().includes(q) || (p.images || []).some((im) => im.name.toLowerCase().includes(q)))
      : allProds;
    const shown = filtered.slice(0, S.assetLimit);

    const searchInp = h("input", {
      class: "field sm",
      type: "search",
      placeholder: "Filter product folders or image filenames...",
      value: S.assetQuery,
    });
    searchInp.addEventListener("input", () => {
      S.assetQuery = searchInp.value;
      S.assetLimit = 24;
      draw();
      const el = ROOT && ROOT.querySelector('.bb-assets-bar input[type="search"]');
      if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
    });

    const openImage = (prodName, img) => {
      const src = `/api/desk/brandbrain/asset?path=${encodeURIComponent(img.path)}`;
      UI.modal({
        title: prodName,
        body(el) {
          el.append(
            h("img", { class: "bb-modal-img", src, alt: img.name }),
            h("div", { class: "bb-ed-sub num" }, `${img.path} (${fmt.num(img.size)} bytes)`)
          );
        },
        actions: [{ label: "Close", kind: "primary" }],
      });
    };

    const body = shown.length
      ? h("div", { class: "bb-asset-groups" },
        ...shown.map((p) => h("div", { class: "bb-asset-grp" },
          h("div", { class: "bb-asset-gh" },
            h("b", null, p.name),
            h("small", { class: "muted num" }, `${p.count} image${p.count === 1 ? "" : "s"}`)),
          h("div", { class: "bb-asset-grid" }, p.images.map((im) => h("button", {
            type: "button",
            class: "bb-thumb",
            onclick: () => openImage(p.name, im),
          },
          h("img", { loading: "lazy", src: `/api/desk/brandbrain/asset?path=${encodeURIComponent(im.path)}`, alt: im.name }),
          h("span", { title: im.name }, im.name)))))),
        filtered.length > shown.length ? h("div", { style: { display: "flex", justifyContent: "center", paddingTop: "6px" } },
          h("button", { type: "button", class: "btn line sm", onclick: () => { S.assetLimit += 36; draw(); } },
            `Show more (${filtered.length - shown.length} remaining)`)) : null)
      : K.emptyState(null, {
        art: "box",
        title: allProds.length ? "No matching product assets" : "No product assets yet",
        hint: allProds.length ? "Try a different filter term." : "Use Scrape Website to pull product photos into brand_brain/assets/.",
        action: !allProds.length ? { label: "Scrape Website", onClick: openScrapeModal } : null,
      });

    return h("section", { class: "card" },
      h("div", { class: "bb-assets-bar" },
        searchInp,
        h("span", { class: "muted num", style: { fontSize: "12px" } },
          `${fmt.num(filtered.length)} folders · ${fmt.num(assets.image_count || 0)} images`),
        h("button", { type: "button", class: "btn line sm", onclick: openScrapeModal }, "Pull Store Images")),
      body);
  }

  function logTab(d) {
    const meta = d.metadata || {};
    const changes = meta.recent_changes || [];
    const winAds = (meta.winning_ads && meta.winning_ads.ads) || [];
    const winSummary = (meta.winning_ads && meta.winning_ads.summary) || [];

    const kindSeg = K.seg([
      { value: "recent_change", label: "Recent Change" },
      { value: "learning", label: "Learning / Brain" },
      { value: "winning_ad", label: "Winning Ad" },
    ], S.learnKind, (v) => { S.learnKind = v; draw(); }, { small: true });

    let formFields = null;
    let submitFn = null;

    if (S.learnKind === "recent_change") {
      const typeSel = h("select", { class: "field" },
        ["Update", "Launch", "Promo", "Offer", "Product", "Pivot", "Meta Sync"].map((t) => h("option", { value: t }, t)));
      const descInp = h("textarea", { class: "field", placeholder: "Describe what changed (no em dashes)..." });
      formFields = h("div", { class: "bb-form" },
        h("label", { class: "bb-fl" }, h("span", null, "Change type"), typeSel),
        h("label", { class: "bb-fl" }, h("span", null, "Description"), descInp));
      submitFn = async () => {
        if (!descInp.value.trim()) { K.toast("Enter a description.", "warn"); return; }
        await CTX.api("/api/desk/brandbrain/learn", {
          method: "POST",
          body: { kind: "recent_change", type: typeSel.value, description: descInp.value.trim() },
        });
      };
    } else if (S.learnKind === "learning") {
      const secSel = h("select", { class: "field" },
        ["Key Decisions", "What We Know Works", "What to Avoid", "Open Questions", "Ideas to Explore", "Product Notes"].map((s) => h("option", { value: s }, s)));
      const entryInp = h("textarea", { class: "field", placeholder: "Learning, rule, decision, or question..." });
      const whyInp = h("input", { class: "field", type: "text", placeholder: "Evidence or why (optional)" });
      formFields = h("div", { class: "bb-form" },
        h("div", { class: "bb-form-row" },
          h("label", { class: "bb-fl" }, h("span", null, "Brain section"), secSel),
          h("label", { class: "bb-fl" }, h("span", null, "Why / Evidence"), whyInp)),
        h("label", { class: "bb-fl" }, h("span", null, "Entry"), entryInp));
      submitFn = async () => {
        if (!entryInp.value.trim()) { K.toast("Enter a learning or decision.", "warn"); return; }
        await CTX.api("/api/desk/brandbrain/learn", {
          method: "POST",
          body: { kind: "learning", section: secSel.value, entry: entryInp.value.trim(), why: whyInp.value.trim() },
        });
      };
    } else {
      const nameInp = h("input", { class: "field", type: "text", placeholder: "Ad name" });
      const fmtInp = h("input", { class: "field", type: "text", placeholder: "Video / Static / Carousel" });
      const hookInp = h("input", { class: "field", type: "text", placeholder: "Exact hook or headline" });
      const roasInp = h("input", { class: "field", type: "text", placeholder: "e.g. 6.4x ROAS, 20 purchases" });
      const whyInp = h("textarea", { class: "field", placeholder: "Why it worked and takeaway..." });
      formFields = h("div", { class: "bb-form" },
        h("div", { class: "bb-form-row" },
          h("label", { class: "bb-fl" }, h("span", null, "Ad name"), nameInp),
          h("label", { class: "bb-fl" }, h("span", null, "Format"), fmtInp),
          h("label", { class: "bb-fl" }, h("span", null, "Performance"), roasInp)),
        h("label", { class: "bb-fl" }, h("span", null, "Hook / Headline"), hookInp),
        h("label", { class: "bb-fl" }, h("span", null, "Why it worked / Takeaway"), whyInp));
      submitFn = async () => {
        if (!nameInp.value.trim()) { K.toast("Enter an ad name.", "warn"); return; }
        await CTX.api("/api/desk/brandbrain/learn", {
          method: "POST",
          body: {
            kind: "winning_ad",
            name: nameInp.value.trim(),
            format: fmtInp.value.trim() || "Not specified",
            hook: hookInp.value.trim() || "Not captured",
            roas: roasInp.value.trim(),
            why_worked: whyInp.value.trim(),
            takeaway: whyInp.value.trim(),
          },
        });
      };
    }

    const doSubmit = async () => {
      S.busy = "learn"; draw();
      try {
        await submitFn();
        await reloadState({ keepFile: S.tab === "files" });
        K.toast("Added to Living Brand Brain.", "ok");
      } catch (e) { K.toast(e.message, "err"); }
      S.busy = ""; draw();
    };

    const formCard = K.card({
      id: "bb-log-add",
      title: "Add Living Entry",
      span: 12,
      tools: [kindSeg.el, h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: doSubmit },
        S.busy === "learn" ? "Saving..." : "Add Entry")],
      body: formFields,
    });

    const changeCard = K.card({
      id: "bb-changes-tbl",
      title: "Chronological Change Log",
      span: 12,
      sub: `${changes.length} entries (newest first)`,
      body: changes.length
        ? h("div", { class: "tw" }, h("table", { class: "bb-tbl" },
          h("thead", null, h("tr", null, h("th", null, "Date"), h("th", null, "Type"), h("th", null, "Description"))),
          h("tbody", null, changes.map((c) => h("tr", null,
            h("td", { class: "num", style: { whiteSpace: "nowrap" } }, c.date || "-"),
            h("td", null, K.chip(c.type || "Update", "neutral")),
            h("td", null, c.description))))))
        : K.emptyState(null, { art: "inbox", title: "No recent changes recorded" }),
    });

    const adsCard = (winAds.length || winSummary.length) ? K.card({
      id: "bb-win-ads",
      title: "Winning Ads Log",
      span: 12,
      sub: `${winAds.length || winSummary.length} documented`,
      body: winAds.length
        ? h("div", { class: "tw" }, h("table", { class: "bb-tbl" },
          h("thead", null, h("tr", null, h("th", null, "Ad"), h("th", null, "Format"), h("th", null, "Hook / Performance"), h("th", null, "Takeaway"))),
          h("tbody", null, winAds.map((w) => h("tr", null,
            h("td", null, h("strong", null, w.title)),
            h("td", null, w.format || "-"),
            h("td", null, [w.hook, w.performance].filter(Boolean).join(" · ") || "-"),
            h("td", null, w.takeaway || w.why_worked || "-"))))))
        : h("div", { class: "tw" }, h("table", { class: "bb-tbl" },
          h("thead", null, h("tr", null, Object.keys(winSummary[0] || {}).map((k) => h("th", null, k)))),
          h("tbody", null, winSummary.map((r) => h("tr", null, Object.values(r).map((v) => h("td", null, v))))))),
    }) : null;

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, formCard, changeCard, adsCard);
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const tabsSeg = K.seg([
      { value: "overview", label: "Overview" },
      { value: "files", label: "9 Canonical Files" },
      { value: "avatars", label: "Avatars & Grounding" },
      { value: "assets", label: `Product Assets (${d.assets?.image_count || 0})` },
      { value: "log", label: "Living Log" },
    ], S.tab, async (v) => {
      S.tab = v;
      if (v === "files" && !S.fileData) await loadFile(S.selectedFile, { force: true });
      draw();
    });

    let body = null;
    if (S.tab === "overview") body = overviewTab(d);
    else if (S.tab === "files") body = filesTab(d);
    else if (S.tab === "avatars") body = avatarsTab(d);
    else if (S.tab === "assets") body = assetsTab(d);
    else body = logTab(d);

    ROOT.replaceChildren(h("div", { class: "bb-wrap" },
      headerBar(d),
      h("div", { class: "bb-bar" }, tabsSeg.el),
      body));
  }

  async function render(el, ctx) {
    ROOT = el;
    CTX = ctx;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try {
      await reloadState({ keepFile: false });
      await loadFile(S.selectedFile, { force: true });
    } catch (e) {
      K.emptyState(el, {
        art: "plug",
        title: "Could not load Brand Brain",
        hint: e.message,
        action: { label: "Try again", onClick: () => render(el, ctx) },
      });
      return;
    }
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "brandbrain",
    label: "Brand Brain",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "brand brain guidelines avatars diagnosis products assets living log em dash",
  });
})();
