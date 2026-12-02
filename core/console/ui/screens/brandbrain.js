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
    grounding: null,
    scripts: [],
    corpusTab: "scripts",
    lintText: "",
    lintProduct: "",
    lintResult: null,
    ragSummary: null,
    ragQuery: "",
    ragDomain: "",
    ragResults: null,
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

  async function loadGroundingAndRag({ refreshRag = false } = {}) {
    const [gRes, sRes, sumRes] = await Promise.allSettled([
      CTX.api("/api/desk/brand-brain/grounding", { fresh: true }),
      CTX.api("/api/desk/brand-brain/reference-scripts", { fresh: true }),
      CTX.api("/api/desk/knowledge/summary", { fresh: true }),
    ]);
    if (gRes.status === "fulfilled" && gRes.value) S.grounding = gRes.value;
    if (sRes.status === "fulfilled" && sRes.value) S.scripts = sRes.value.items || [];
    if (sumRes.status === "fulfilled" && sumRes.value) S.ragSummary = sumRes.value;

    if ((refreshRag || S.ragResults === null) && S.ragSummary && S.ragSummary.ok) {
      const defQ = S.ragQuery.trim() || S.grounding?.products?.hero_product || S.grounding?.brand_name || "creative hook";
      await runRagSearch(defQ, { silent: true });
    } else if (S.ragResults === null && S.ragSummary && !S.ragSummary.ok) {
      S.ragResults = { ok: false, available: false, cards: [] };
    }
  }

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
    await loadGroundingAndRag();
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

  async function runLintCopy({ clean = false } = {}) {
    const text = String(S.lintText || "").trim();
    if (!text) {
      K.toast("Paste some copy to check first.", "warn");
      return;
    }
    S.busy = clean ? "clean" : "lint";
    draw();
    try {
      const r = await CTX.api("/api/desk/brand-brain/lint-copy", {
        method: "POST",
        body: {
          text: S.lintText,
          clean,
          product_name: S.lintProduct || undefined,
          use_grounding: true,
        },
      });
      S.lintResult = r;
      if (clean && r.cleaned_text) {
        K.toast(`Cleaned copy (score ${r.score}/100).`, r.passed ? "ok" : "warn");
      }
    } catch (e) {
      K.toast(e.message, "err");
    }
    S.busy = "";
    draw();
  }

  async function runRagSearch(overrideQ, { silent = false } = {}) {
    const rawQ = String(overrideQ !== undefined ? overrideQ : S.ragQuery).trim();
    const query = rawQ || S.grounding?.products?.hero_product || S.grounding?.brand_name || "creative hook";
    if (!silent) {
      S.busy = "rag";
      draw();
    }
    try {
      const params = new URLSearchParams();
      params.set("q", query);
      if (S.ragDomain) {
        params.set("desk", S.ragDomain);
        params.set("domain", S.ragDomain);
      }
      params.set("limit", "8");
      S.ragResults = await CTX.api(`/api/desk/knowledge/search?${params.toString()}`, { fresh: true });
    } catch (e) {
      S.ragResults = { ok: false, available: false, cards: [], error: e.message };
      if (!silent) K.toast(e.message, "err");
    }
    if (!silent) {
      S.busy = "";
      draw();
    }
  }

  function openScriptModal(existing = null) {
    const g = S.grounding || {};
    const hero = g.products?.hero_product || S.data?.metadata?.hero_product || "";
    const titleInp = h("input", { class: "field", type: "text", placeholder: "e.g. Founder Studio Story Reel", value: existing?.title || "" });
    const kindSel = h("select", { class: "field" }, [
      ["video_script", "Video Script"],
      ["ad_copy", "Historical Ad Copy"],
      ["influencer_script", "Influencer Script"],
      ["shoot_notes", "Shoot Notes / Transcript"],
      ["url_sample", "URL Sample"],
    ].map(([v, l]) => h("option", { value: v, selected: (existing?.kind || "video_script") === v || null }, l)));
    const prodInp = h("input", { class: "field", type: "text", placeholder: hero || "Product name", value: existing?.product || hero || "" });
    const platInp = h("input", { class: "field", type: "text", placeholder: "meta / instagram / tiktok / youtube", value: existing?.platform || "meta" });
    const hookInp = h("input", { class: "field", type: "text", placeholder: "Opening 3s hook or first line", value: existing?.hook || "" });
    const ctaInp = h("input", { class: "field", type: "text", placeholder: "e.g. Shop Now", value: existing?.cta || "" });
    const urlInp = h("input", { class: "field", type: "url", placeholder: "https://... (Drive, Doc, or live ad URL)", value: existing?.source_url || "" });
    const perfInp = h("input", { class: "field", type: "text", placeholder: "e.g. 4.2x ROAS, 38% thumbstop", value: existing?.performance_note || "" });
    const bodyTa = h("textarea", { class: "field", rows: "5", placeholder: "Paste full video script, shoot transcript, or historical winning copy..." });
    bodyTa.value = existing?.script_text || "";

    UI.modal({
      title: existing ? "Edit Past Script / Copy Sample" : "Add Past Script / Shoot Transcript",
      body(el) {
        el.append(
          h("div", { class: "bb-form" },
            h("div", { class: "bb-form-row" },
              h("label", { class: "bb-fl" }, h("span", null, "Title"), titleInp),
              h("label", { class: "bb-fl" }, h("span", null, "Kind"), kindSel)),
            h("div", { class: "bb-form-row" },
              h("label", { class: "bb-fl" }, h("span", null, "Product"), prodInp),
              h("label", { class: "bb-fl" }, h("span", null, "Platform"), platInp)),
            h("div", { class: "bb-form-row" },
              h("label", { class: "bb-fl" }, h("span", null, "Opening Hook"), hookInp),
              h("label", { class: "bb-fl" }, h("span", null, "CTA"), ctaInp)),
            h("div", { class: "bb-form-row" },
              h("label", { class: "bb-fl" }, h("span", null, "Source URL"), urlInp),
              h("label", { class: "bb-fl" }, h("span", null, "Performance Note"), perfInp)),
            h("label", { class: "bb-fl" }, h("span", null, "Script / Transcript / Copy Text"), bodyTa))
        );
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: existing ? "Update Sample" : "Save to Corpus",
          kind: "primary",
          async onClick() {
            const payload = {
              id: existing?.id || undefined,
              title: noEmDash(titleInp.value.trim()),
              kind: kindSel.value,
              product: noEmDash(prodInp.value.trim()),
              platform: noEmDash(platInp.value.trim()),
              hook: noEmDash(hookInp.value.trim()),
              cta: noEmDash(ctaInp.value.trim()),
              source_url: urlInp.value.trim(),
              performance_note: noEmDash(perfInp.value.trim()),
              script_text: noEmDash(bodyTa.value.trim()),
            };
            if (!payload.title && !payload.script_text && !payload.hook && !payload.source_url) {
              K.toast("Enter a title, script text, hook, or source URL.", "warn");
              return false;
            }
            S.busy = "script";
            draw();
            try {
              const r = await CTX.api("/api/desk/brand-brain/reference-scripts", {
                method: "POST",
                body: payload,
              });
              S.scripts = r.items || S.scripts;
              await loadGroundingAndRag();
              K.toast(`Saved "${r.item?.title || payload.title}" to grounding corpus.`, "ok");
            } catch (e) {
              K.toast(e.message, "err");
              S.busy = "";
              draw();
              return false;
            }
            S.busy = "";
            draw();
            return true;
          },
        },
      ],
    });
  }

  function groundingCorpusCard(d) {
    const g = S.grounding || {};
    const cov = g.coverage || {};
    const scripts = S.scripts.length ? S.scripts : (g.reference_scripts || []);
    const hooks = g.winning_hooks || [];
    const headlines = g.winning_headlines || [];
    const ctas = g.real_cta_verbs || [];
    const quotes = g.customer_quotes || [];
    const vf = g.voice_fingerprint || {};
    const expW = g.experiment_winners || [];
    const expL = g.experiment_losers || [];

    const subSeg = K.seg([
      { value: "scripts", label: `Past Scripts (${scripts.length})` },
      { value: "hooks", label: `Winning Copy (${hooks.length + headlines.length})` },
      { value: "voice", label: "Voice & Experiments" },
    ], S.corpusTab, (v) => { S.corpusTab = v; draw(); }, { small: true });

    const covStrip = h("div", { class: "bb-cov-grid" }, [
      ["Readiness", `${cov.grounding_readiness_pct || 0}%`],
      ["Brand Files", `${cov.brand_brain_files || 0} / 9`],
      ["Ad Samples", fmt.num(cov.ad_copy_samples || 0)],
      ["Creative Tags", fmt.num(cov.creative_tags || 0)],
      ["Past Scripts", fmt.num(scripts.length)],
      ["Storefront", fmt.num(cov.site_snapshot || 0)],
      ["Meta Winners", fmt.num(cov.meta_winners || 0)],
      ["Exp Winners", fmt.num(cov.experiment_winners || 0)],
    ].map(([lbl, val]) => h("div", { class: "bb-cov-cell" }, h("span", null, lbl), h("b", { class: "num" }, val))));

    let inner = null;
    if (S.corpusTab === "scripts") {
      inner = scripts.length
        ? h("div", { class: "tw" }, h("table", { class: "bb-tbl" },
          h("thead", null, h("tr", null,
            h("th", null, "Title"), h("th", null, "Kind"), h("th", null, "Product / Platform"),
            h("th", null, "Hook / Sample"), h("th", null, "Performance / Link"), h("th", null, ""))),
          h("tbody", null, scripts.map((sc) => h("tr", null,
            h("td", null, h("strong", null, sc.title || "-")),
            h("td", null, K.chip(sc.kind || "video_script", "neutral")),
            h("td", null, [sc.product, sc.platform].filter(Boolean).join(" / ") || "-"),
            h("td", null, sc.hook || (sc.script_text ? sc.script_text.slice(0, 120) : "-")),
            h("td", null, h("div", { style: { display: "grid", gap: "3px" } },
              sc.performance_note ? h("span", null, sc.performance_note) : null,
              sc.source_url && /^https?:\/\//i.test(sc.source_url)
                ? h("a", { href: sc.source_url, target: "_blank", rel: "noopener", class: "lnk" }, "Source link")
                : (sc.source_url ? h("small", { class: "muted" }, sc.source_url) : null),
              !sc.performance_note && !sc.source_url ? "-" : null)),
            h("td", null, h("button", { type: "button", class: "btn line sm", onclick: () => openScriptModal(sc) }, "Edit")))))))
        : K.emptyState(null, {
          art: "inbox",
          title: "No past scripts or shoot transcripts yet",
          hint: "Add past video scripts, creator shoots, or winning ad links so Creative Studio grounds every draft in real brand material.",
          action: { label: "+ Add Past Script", onClick: () => openScriptModal() },
        });
    } else if (S.corpusTab === "hooks") {
      inner = h("div", { class: "bb-split-2" },
        h("div", { class: "bb-subpanel" },
          h("h4", null, `Winning Hooks (${hooks.length})`),
          hooks.length ? h("ul", { class: "bb-list" }, hooks.slice(0, 8).map((hk) => h("li", null, hk)))
            : h("small", { class: "muted" }, "No historical hooks indexed yet."),
          ctas.length ? h("div", { class: "bb-tags", style: { marginTop: "6px" } },
            ctas.slice(0, 10).map((c) => h("span", { class: "bb-tag" }, c))) : null),
        h("div", { class: "bb-subpanel" },
          h("h4", null, `Headlines & Buyer Quotes (${headlines.length + quotes.length})`),
          headlines.length ? h("ul", { class: "bb-list" }, headlines.slice(0, 6).map((hl) => h("li", null, hl)))
            : h("small", { class: "muted" }, "No historical headlines indexed yet."),
          quotes.length ? h("ul", { class: "bb-quotes", style: { marginTop: "6px" } },
            quotes.slice(0, 4).map((q) => h("li", null, `${q.avatar ? q.avatar + ": " : ""}${q.text}`))) : null));
    } else {
      inner = h("div", { class: "bb-split-2" },
        h("div", { class: "bb-subpanel" },
          h("h4", null, "Voice Fingerprint"),
          h("dl", { class: "bb-kv" },
            h("div", { class: "bb-kv-item" }, h("dt", null, "Personality"), h("dd", null, vf.personality || "Not set")),
            h("div", { class: "bb-kv-item" }, h("dt", null, "Avg Sentence Words"), h("dd", { class: "num" }, String(vf.avg_sentence_words || 12)))),
          (vf.banned_claims && vf.banned_claims.length) ? h("div", { class: "bb-tags" },
            vf.banned_claims.slice(0, 8).map((c) => K.chip(`Ban: ${c}`, "bad"))) : null,
          (vf.tone_markers && vf.tone_markers.length) ? h("div", { class: "bb-tags" },
            vf.tone_markers.slice(0, 8).map((t) => h("span", { class: "bb-tag" }, t))) : null),
        h("div", { class: "bb-subpanel" },
          h("h4", null, `Proven Experiments (${expW.length} won, ${expL.length} lost)`),
          (expW.length || expL.length)
            ? h("ul", { class: "bb-list" }, [
              ...expW.slice(0, 4).map((w) => h("li", null, `[WIN] ${w.title}${w.takeaway ? " - " + w.takeaway : ""}`)),
              ...expL.slice(0, 4).map((l) => h("li", null, `[AVOID] ${l.title}${l.takeaway ? " - " + l.takeaway : ""}`)),
            ])
            : h("small", { class: "muted" }, "No recursive experiment outcomes recorded yet.")));
    }

    return K.card({
      id: "bb-grounding-corpus",
      title: "Grounding Corpus & Past Scripts",
      span: 12,
      sub: `${cov.grounding_readiness_pct || 0}% readiness · ${scripts.length} past scripts · ${cov.ad_copy_samples || 0} ad samples`,
      tools: [h("div", { class: "bb-acts" },
        subSeg.el,
        h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: async () => {
          S.busy = "refresh_g"; draw();
          await loadGroundingAndRag({ refreshRag: false });
          S.busy = ""; draw();
        } }, S.busy === "refresh_g" ? "Refreshing..." : "Refresh"),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: () => openScriptModal() }, "+ Add Past Script"))],
      body: h("div", { class: "bb-corpus-wrap" }, covStrip, inner),
    });
  }

  function copyQualityCard(d) {
    const catalog = S.grounding?.products?.catalog || d.metadata?.products?.catalog || [];
    const prodSel = h("select", { class: "field sm", "aria-label": "Grounding product" }, [
      h("option", { value: "", selected: !S.lintProduct || null }, "Brand default"),
      ...catalog.slice(0, 20).map((p) => h("option", { value: p.name, selected: S.lintProduct === p.name || null }, p.name)),
    ]);
    prodSel.addEventListener("change", () => { S.lintProduct = prodSel.value; });

    const ta = h("textarea", {
      class: "field bb-lint-ta",
      placeholder: "Paste ad copy, hook, VSL script, or landing headline to test against ai-copy-blacklist.md and Brand Brain guardrails...",
    });
    ta.value = S.lintText;
    ta.addEventListener("input", () => { S.lintText = ta.value; });

    const res = S.lintResult;
    let resultNode = null;
    if (res) {
      const scoreChip = K.chip(`Score ${res.score}/100`, res.passed ? "good" : "bad");
      const statusChip = K.chip(res.passed ? "PASSED" : `${(res.violations || []).length} ISSUE(S)`, res.passed ? "good" : "bad");
      const hits = res.grounding_hits || [];
      const viols = res.violations || [];
      resultNode = h("div", { class: "bb-lint-wrap" },
        h("div", { class: "bb-lint-bar" },
          h("div", { class: "bb-acts" }, scoreChip, statusChip),
          h("small", { class: "muted" }, res.suggestion || "")),
        res.cleaned_text ? h("div", { class: "bb-clean-box" },
          h("div", { class: "bb-acts", style: { justifyContent: "space-between" } },
            h("strong", { style: { fontSize: "12px" } }, "Cleaned Copy"),
            h("button", { type: "button", class: "btn line sm", onclick: () => {
              S.lintText = res.cleaned_text;
              draw();
            } }, "Apply Cleaned Copy")),
          h("pre", null, res.cleaned_text)) : null,
        hits.length ? h("div", { class: "bb-tags" },
          h("span", { style: { font: "600 11.5px var(--sans)", color: "var(--muted)" } }, "Grounded:"),
          ...hits.slice(0, 6).map((gh) => h("span", { class: "bb-tag" }, gh))) : null,
        viols.length ? h("div", { class: "bb-viol-list" }, viols.map((v) => h("div", { class: "bb-viol-row" },
          h("div", { class: "bb-viol-top" },
            K.chip(v.rule, v.severity === "error" ? "bad" : "attention"),
            h("span", { class: "bb-viol-match" }, v.match || "")),
          h("div", { class: "bb-viol-hint" }, v.fix_hint || "")))) : null);
    }

    return K.card({
      id: "bb-copy-qa",
      title: "Copy Quality & Blacklist Check",
      span: 6,
      sub: "AI slop blacklist + Brand Brain guardrails",
      tools: [h("div", { class: "bb-acts" },
        prodSel,
        h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: () => runLintCopy({ clean: false }) },
          S.busy === "lint" ? "Checking..." : "Check Copy"),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: () => runLintCopy({ clean: true }) },
          S.busy === "clean" ? "Cleaning..." : "Clean Slop"))],
      body: h("div", { class: "bb-lint-wrap" }, ta, resultNode),
    });
  }

  function ragKnowledgeCard() {
    const sum = S.ragSummary || {};
    const rawDomains = sum.domains || sum.by_domain || {};
    const domainEntries = Object.entries(rawDomains).map(([k, v]) => {
      const cnt = typeof v === "number" ? v : (v?.total ?? v?.cards ?? v?.count ?? 0);
      return [k, Number(cnt || 0)];
    });
    const totalCards = Number(sum.total_cards ?? sum.total ?? domainEntries.reduce((a, b) => a + b[1], 0));
    const fitCards = sum.fit_brand != null ? Number(sum.fit_brand) : null;
    const subText = sum.ok
      ? (fitCards != null
        ? `${fmt.num(fitCards)} / ${fmt.num(totalCards)} brand-fit cards`
        : `${fmt.num(totalCards)} cards indexed (brand filtered)`)
      : "Graceful offline mode";

    const domSel = h("select", { class: "field sm", "aria-label": "Knowledge domain" }, [
      h("option", { value: "", selected: !S.ragDomain || null }, "All domains"),
      ...domainEntries.map(([dom, cnt]) => h("option", { value: dom, selected: S.ragDomain === dom || null }, `${dom} (${cnt})`)),
    ]);
    domSel.addEventListener("change", () => { S.ragDomain = domSel.value; });

    const qInp = h("input", {
      class: "field sm",
      type: "search",
      placeholder: "Search verified playbook cards (e.g. creative hook, PDP offer, ROAS)...",
      value: S.ragQuery,
    });
    qInp.addEventListener("input", () => { S.ragQuery = qInp.value; });
    qInp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); runRagSearch(); }
    });

    const cards = S.ragResults?.cards || [];
    const domRow = domainEntries.length
      ? h("div", { class: "bb-rag-domains" }, domainEntries.map(([dom, cnt]) =>
        h("button", {
          type: "button",
          class: "bb-tag",
          style: { cursor: "pointer", borderColor: S.ragDomain === dom ? "var(--violet)" : undefined },
          onclick: () => { S.ragDomain = S.ragDomain === dom ? "" : dom; runRagSearch(); },
        }, `${dom}: ${fmt.num(cnt)}`)))
      : h("small", { class: "muted" }, sum.ok ? "No domain counts reported." : "Knowledge RAG library unavailable or unindexed.");

    let listNode = null;
    if (S.ragResults && !S.ragResults.ok) {
      listNode = h("div", { class: "bb-inferred-box" },
        "Knowledge RAG retriever (core.knowledge.desk_rag) is not available yet in this runtime.");
    } else if (cards.length) {
      listNode = h("div", { class: "bb-rag-cards" }, cards.map((c) => {
        const src = typeof c.source === "object" ? (c.source?.title || c.source?.url || "") : (c.source || "");
        return h("article", { class: "bb-rag-card" },
          h("div", { class: "bb-rag-card-h" },
            h("b", null, c.title || c.id || "Playbook Card"),
            h("div", { class: "bb-acts" },
              c.domain ? K.chip(c.domain, "neutral") : null,
              c.topic ? K.chip(c.topic, "neutral") : null,
              c.match ? K.chip(c.match, c.match === "strong" ? "good" : "neutral") : null)),
          c.claim ? h("p", null, c.claim) : (c.summary ? h("p", null, c.summary) : null),
          (src || c.reason) ? h("small", null, [c.reason, src].filter(Boolean).join(" · ")) : null);
      }));
    } else {
      listNode = h("small", { class: "muted" }, "Run a query above to retrieve brand-filtered playbook cards.");
    }

    return K.card({
      id: "bb-rag-cards",
      title: "Verified Knowledge Cards (RAG)",
      span: 6,
      sub: subText,
      tools: [h("div", { class: "bb-acts" }, domSel)],
      body: h("div", { class: "bb-rag-wrap" },
        domRow,
        h("div", { class: "bb-rag-search" },
          qInp,
          h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: () => runRagSearch() },
            S.busy === "rag" ? "Searching..." : "Search Cards")),
        listNode),
    });
  }

  function groundingTab(d) {
    return h("div", { class: "bb-grid" },
      h("div", { class: "bb-span-12" }, groundingCorpusCard(d)),
      h("div", { class: "bb-span-6" }, copyQualityCard(d)),
      h("div", { class: "bb-span-6" }, ragKnowledgeCard()));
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
      h("div", { class: "bb-span-12" }, groundingCorpusCard(d)),
      h("div", { class: "bb-span-6" }, copyQualityCard(d)),
      h("div", { class: "bb-span-6" }, ragKnowledgeCard()),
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
      { value: "grounding", label: "Grounding & Copy QA" },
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
    else if (S.tab === "grounding") body = groundingTab(d);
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
    keywords: "brand brain guidelines avatars diagnosis products assets living log em dash grounding scripts copy lint blacklist rag knowledge",
  });
})();
