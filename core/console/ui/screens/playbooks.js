/* Living Brand Playbooks (#playbooks): editable backend strategy playbooks (Ad Copy, Creative Formats, Placements,
   Audiences & Demographics, Budgets & Structure, Live Promos & Website) + searchable Ad Copy Repository.
   The Autonomous Launch engine reads these playbooks + TF-IDF RAG over the Ad Copy Repository every time a creative
   or Drive link is dropped. Styles: screens/playbooks.css (prefix pb-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v18H6.5A2.5 2.5 0 0 1 4 18.5z"/><path d="M4 18.5A2.5 2.5 0 0 1 6.5 16H20"/><path d="M9 7h6M9 11h6"/></svg>';
  const ABOUT = { title: "Playbooks", body: "Brand playbooks and your ad copy library. Launch reads them for structure, audiences, budgets and copy.", more: "playbooks" };

  let S = { data: null, tab: "ad_copy", editing: false, busy: "", search: "", searchRes: null };
  let ROOT = null, CTX = null;

  function renderMd(md) {
    const out = h("div", { class: "pb-md" });
    const lines = String(md || "").split(/\r?\n/);
    let ul = null, ol = null, tbl = null;
    const flush = () => { ul = null; ol = null; tbl = null; };
    const inline = (txt) => {
      const frag = document.createDocumentFragment();
      const parts = String(txt).split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g);
      for (const p of parts) {
        if (!p) continue;
        if (p.startsWith("**") && p.endsWith("**")) frag.append(h("strong", null, p.slice(2, -2)));
        else if (p.startsWith("`") && p.endsWith("`")) frag.append(h("code", { class: "pb-code" }, p.slice(1, -1)));
        else if (p.startsWith("*") && p.endsWith("*")) frag.append(h("em", null, p.slice(1, -1)));
        else frag.append(document.createTextNode(p));
      }
      return frag;
    };
    for (const raw of lines) {
      const ln = raw.trim();
      if (!ln) { flush(); continue; }
      if (ln.startsWith("|") && ln.endsWith("|")) {
        ul = null; ol = null;
        const cells = ln.slice(1, -1).split("|").map((c) => c.trim());
        if (cells.every((c) => /^:?-{2,}:?$/.test(c))) continue;
        if (!tbl) {
          tbl = h("table", { class: "t pb-tbl" }, h("thead", null, h("tr", null, cells.map((c) => h("th", null, inline(c))))), h("tbody"));
          out.append(h("div", { class: "tw" }, tbl));
        } else {
          tbl.tBodies[0].append(h("tr", null, cells.map((c) => h("td", null, inline(c)))));
        }
        continue;
      }
      tbl = null;
      if (ln.startsWith("### ")) { flush(); out.append(h("h4", { class: "pb-h4" }, inline(ln.slice(4)))); }
      else if (ln.startsWith("## ")) { flush(); out.append(h("h3", { class: "pb-h3" }, inline(ln.slice(3)))); }
      else if (ln.startsWith("# ")) { flush(); out.append(h("h2", { class: "pb-h2" }, inline(ln.slice(2)))); }
      else if (ln.startsWith("> ")) { flush(); out.append(h("blockquote", { class: "pb-q" }, inline(ln.slice(2)))); }
      else if (ln.startsWith("- ") || ln.startsWith("* ")) {
        ol = null;
        if (!ul) { ul = h("ul", { class: "pb-ul" }); out.append(ul); }
        ul.append(h("li", null, inline(ln.slice(2))));
      } else if (/^\d+\.\s+/.test(ln)) {
        ul = null;
        if (!ol) { ol = h("ol", { class: "pb-ol" }); out.append(ol); }
        ol.append(h("li", null, inline(ln.replace(/^\d+\.\s+/, ""))));
      } else {
        flush();
        out.append(h("p", null, inline(ln)));
      }
    }
    return out;
  }

  async function refreshPlaybooks(useClaude = false) {
    S.busy = useClaude ? "Refreshing playbooks & synthesizing Ad Copy via Claude…" : "Refreshing all playbooks from data, doc & website…";
    draw();
    try {
      const r = await CTX.api("/api/desk/playbooks/refresh", { method: "POST", body: { use_claude: useClaude, force: useClaude } });
      const nBooks = (r.written && r.written.length) || (S.data?.playbooks || []).length || 13;
      K.toast(r.claude_used ? `All ${nBooks} playbooks refreshed (Ad Copy synthesized via Claude).` : `Refreshed ${r.written.length} playbooks (${r.repo_total} ads indexed).`, "ok");
      S.data = await CTX.api("/api/desk/playbooks");
      S.editing = false;
    } catch (e) { K.toast(e.message, "err"); }
    S.busy = "";
    draw();
  }

  function sourcesBar(d) {
    const cfg = d.config || {};
    const docInp = h("input", { class: "field sm pb-url", type: "url", placeholder: "Paste Master Ad Copy Google Doc link…", value: cfg.ad_copy_doc_url || "" });
    const siteInp = h("input", { class: "field sm pb-url", type: "url", placeholder: "Brand website URL (for live promos)…", value: cfg.website_url || "" });
    const metricSeg = K.seg([
      { value: "roas", label: "ROAS first" },
      { value: "poas", label: "Profit margin" },
      { value: "gp_per_order", label: "Gross profit / order" },
    ], cfg.primary_metric || "roas", async (v) => {
      try {
        await CTX.api("/api/desk/playbooks/config", { method: "POST", body: { primary_metric: v } });
        cfg.primary_metric = v;
        const lbl = v === "poas" ? "Profit margin (POAS)" : v === "gp_per_order" ? "Gross profit / order" : "ROAS";
        K.toast(`Default optimization priority set to ${lbl}.`, "ok");
      } catch (e) { K.toast(e.message, "err"); }
    }, { small: true });

    const saveSources = async () => {
      S.busy = "Syncing Google Doc & website context…";
      draw();
      try {
        await CTX.api("/api/desk/playbooks/config", { method: "POST", body: { ad_copy_doc_url: docInp.value.trim(), website_url: siteInp.value.trim() } });
        S.data = await CTX.api("/api/desk/playbooks");
        K.toast("Sources synced.", "ok");
      } catch (e) { K.toast(e.message, "err"); }
      S.busy = "";
      draw();
    };

    const docStat = d.doc && d.doc.exists ? `${Math.round(d.doc.bytes / 1024)} KB · ${d.doc.chunks} sections` : "Not linked";
    const pagesTot = d.website?.pages_total || (d.website?.pages || []).length || 0;

    // Playbook & Analysis Filters (toggles for window, min/max spend, >=1 purchase, top N ad copies)
    const lbSeg = K.seg([
      { value: "all_time", label: "All-time" },
      { value: "24m", label: "24 months" },
      { value: "12m", label: "12 months" },
    ], cfg.lookback_mode || "all_time", (v) => { cfg.lookback_mode = v; }, { small: true });
    const minSpInp = h("input", { class: "field sm num pb-num", type: "number", step: "1000", min: "0", value: String(cfg.min_spend ?? 5000), title: "Minimum ad spend for visual creative tags & ad copy repo" });
    const anMinInp = h("input", { class: "field sm num pb-num", type: "number", step: "1000", min: "0", value: String(cfg.analysis_min_spend ?? 10000), title: "Minimum ad spend for Gemini top-ad analysis" });
    const maxSpInp = h("input", { class: "field sm num pb-num", type: "number", step: "5000", min: "0", placeholder: "No max", value: cfg.max_spend ? String(cfg.max_spend) : "", title: "Optional maximum spend ceiling (leave blank for no upper limit)" });
    const capSel = h("select", { class: "field sm", "aria-label": "Top ad copies cap" }, [
      [250, "Top 250 copies"], [300, "Top 300 copies"], [500, "Top 500 copies"], [1500, "All copies"],
    ].map(([v, l]) => h("option", { value: String(v), selected: +(cfg.ad_copy_limit || 300) === v || null }, l)));
    const reqPurchChk = h("input", { type: "checkbox", checked: cfg.require_purchase !== false || null });

    const applyFilters = async () => {
      const nBooks = (d.playbooks || []).length || 13;
      S.busy = `Applying filter thresholds & refreshing all ${nBooks} Playbooks…`;
      draw();
      try {
        const payload = {
          lookback_mode: cfg.lookback_mode || "all_time",
          min_spend: Math.max(0, +minSpInp.value || 0),
          analysis_min_spend: Math.max(0, +anMinInp.value || 0),
          max_spend: maxSpInp.value.trim() ? Math.max(500, +maxSpInp.value) : null,
          ad_copy_limit: +capSel.value || 300,
          require_purchase: !!reqPurchChk.checked,
          use_claude: false,
          force: false,
        };
        const r = await CTX.api("/api/desk/playbooks/refresh", { method: "POST", body: payload });
        S.data = await CTX.api("/api/desk/playbooks");
        K.toast(`Filters applied · ${r.repo_total} ads indexed across ${r.written.length} updated playbooks.`, "ok");
      } catch (e) { K.toast(e.message || "Could not apply filters", "err"); }
      S.busy = "";
      draw();
    };

    const filterRow = h("details", { class: "pb-fdet" },
      h("summary", { class: "pb-fsum" },
        h("span", null, "Playbook & Analysis Filters"),
        h("span", { class: "pb-pill" }, (cfg.lookback_mode || "all_time").replace("_", " ")),
        h("span", { class: "pb-pill num" }, `Tags ≥ ${fmt.inr(cfg.min_spend ?? 5000)}`),
        h("span", { class: "pb-pill num" }, `Analysis ≥ ${fmt.inr(cfg.analysis_min_spend ?? 10000)}`),
        cfg.max_spend ? h("span", { class: "pb-pill num" }, `Max ≤ ${fmt.inr(cfg.max_spend)}`) : null,
        h("span", { class: "pb-pill" }, cfg.require_purchase !== false ? "≥1 purchase ON" : "0-purchase included"),
        h("span", { class: "pb-pill num" }, `Top ${cfg.ad_copy_limit || 300} copies`)),
      h("div", { class: "pb-fgrid" },
        h("div", { class: "pb-f" }, h("span", null, "History window", K.help("All-time includes everything older than 24 months.")), lbSeg.el),
        h("label", { class: "pb-f" }, h("span", null, "Visual tags & repo min spend (₹)"), minSpInp),
        h("label", { class: "pb-f" }, h("span", null, "Analysis min spend (₹)"), anMinInp),
        h("label", { class: "pb-f" }, h("span", null, "Optional max spend (₹)"), maxSpInp),
        h("label", { class: "pb-f" }, h("span", null, "Ad copy limit"), capSel),
        h("label", { class: "pb-chk" }, reqPurchChk, h("span", null, "Require ≥1 purchase")),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: applyFilters }, "Apply & Refresh")));

    return h("section", { class: "card pb-src" },
      h("div", { class: "pb-src-top" },
        h("div", null,
          h("h2", null, "Playbook sources & autonomous defaults"),
          h("small", { class: "muted" },
            `${fmt.num(d.repo?.total || 0)} ads · ${fmt.num(pagesTot)} site pages · Doc: ${docStat}` + (d.stale ? " · Refresh due" : ""),
            K.help(`${fmt.num(d.repo?.recent_60d_count || 0)} ads active in the last 60 days.` + (cfg.last_refreshed_at ? ` Updated ${fmt.date(cfg.last_refreshed_at)}.` : "")))),
        h("div", { class: "pb-src-acts" },
          h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: () => refreshPlaybooks(false) }, S.busy ? "Working…" : "Refresh playbooks"),
          h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: () => refreshPlaybooks(true) }, "Rebuild Ad Copy (Claude)"),
          h("a", { href: "#launch", class: "btn line sm" }, "Go to Launch →"))),
      h("details", { class: "pb-fdet" }, h("summary", { class: "pb-fsum" }, h("span", null, "Sources & launch priority")),
      h("div", { class: "pb-src-grid" },
        h("label", { class: "pb-f" }, h("span", null, "Master Ad Copy Google Doc"), h("div", { class: "pb-frow" }, docInp,
          h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: saveSources }, "Sync"))),
        h("label", { class: "pb-f" }, h("span", null, "Website URL", K.help("Used for live promos and the full product site map.")), h("div", { class: "pb-frow" }, siteInp,
          h("button", { type: "button", class: "btn line sm", disabled: !!S.busy, onclick: saveSources }, "Sync"))),
        h("div", { class: "pb-f" }, h("span", null, "Launch priority"), metricSeg.el))),
      filterRow);
  }

  function repoView(d) {
    const qInp = h("input", { class: "field sm pb-search", type: "search", placeholder: "Search ad copies (product, hook, format)…", value: S.search || "" });
    const runSearch = async () => {
      const q = qInp.value.trim();
      S.search = q;
      if (!q) { S.searchRes = null; draw(); return; }
      try {
        const r = await CTX.api(`/api/desk/playbooks/search?q=${encodeURIComponent(q)}&limit=16`);
        S.searchRes = r.items || [];
        draw();
      } catch (e) { K.toast(e.message, "err"); }
    };
    qInp.addEventListener("keydown", (e) => { if (e.key === "Enter") runSearch(); });
    const list = S.searchRes !== null ? S.searchRes : (d.repo?.top || []);
    return h("section", { class: "card pb-body" },
      h("div", { class: "pb-bh" },
        h("div", null, h("h2", null, "Ad Copy Repository (RAG Index)"), h("small", { class: "muted" }, "Past ads and doc sections, ranked by ROAS")),
        h("div", { class: "pb-frow" }, qInp, h("button", { type: "button", class: "btn primary sm", onclick: runSearch }, "Search"),
          S.searchRes !== null ? h("button", { type: "button", class: "btn text sm", onclick: () => { S.search = ""; S.searchRes = null; draw(); } }, "Clear") : null)),
      list.length ? h("div", { class: "pb-rgrid" }, list.map((it) => h("article", { class: "pb-rc" },
        h("div", { class: "pb-rc-h" },
          h("span", { class: "pb-pill" }, it.source === "doc" ? (it.section || "Master Doc") : (it.format || "ad").replace(/_/g, " ")),
          it.roas ? h("b", { class: "num" }, `${(+it.roas).toFixed(2)}× ROAS`) : null,
          it.spend ? h("small", { class: "muted num" }, fmt.inr(it.spend)) : null,
          it.recent_60d ? h("span", { class: "pb-pill live" }, "60d active") : null),
        it.headline ? h("strong", { class: "pb-rc-hl" }, it.headline) : null,
        h("p", { class: "pb-rc-pt" }, it.primary_text))))
        : h("p", { class: "muted" }, "No matching ad copies found."));
  }

  function playbookView(book) {
    if (!book) return h("p", { class: "muted" }, "Select a playbook.");
    if (S.editing) {
      const ta = h("textarea", { class: "field pb-ed", rows: 20 });
      ta.value = book.content || "";
      return h("section", { class: "card pb-body" },
        h("div", { class: "pb-bh" },
          h("div", null, h("h2", null, `Editing: ${book.title}`), h("small", { class: "muted" }, book.subtitle)),
          h("div", { class: "pb-frow" },
            h("button", { type: "button", class: "btn text sm", onclick: () => { S.editing = false; draw(); } }, "Cancel"),
            h("button", { type: "button", class: "btn primary sm", onclick: async () => {
              try {
                await CTX.api("/api/desk/playbooks/save", { method: "POST", body: { id: book.id, content: ta.value } });
                book.content = ta.value; book.edited = true; S.editing = false;
                K.toast(`${book.title} saved. Autonomous Launch uses your edits immediately.`, "ok");
                draw();
              } catch (e) { K.toast(e.message, "err"); }
            } }, "Save playbook"))),
        ta);
    }
    return h("section", { class: "card pb-body" },
      h("div", { class: "pb-bh" },
        h("div", null,
          h("div", { class: "pb-bt" }, h("h2", null, book.title), book.edited ? h("span", { class: "pb-pill live" }, "Custom edited") : null),
          h("small", { class: "muted" }, book.subtitle)),
        h("button", { type: "button", class: "btn line sm", onclick: () => { S.editing = true; draw(); } }, "Edit playbook")),
      renderMd(book.content));
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const tabs = h("div", { class: "pb-tabs", role: "tablist" },
      ...(d.playbooks || []).map((b) => h("button", {
        type: "button", role: "tab", class: "pb-tab", "aria-selected": String(S.tab === b.id),
        onclick: () => { S.tab = b.id; S.editing = false; draw(); },
      }, b.title, b.edited ? h("i", { class: "pb-edot", title: "Edited" }) : null)),
      h("button", {
        type: "button", role: "tab", class: "pb-tab", "aria-selected": String(S.tab === "repo"),
        onclick: () => { S.tab = "repo"; S.editing = false; draw(); },
      }, `Ad Copy Repo (${d.repo?.total || 0})`));

    const active = S.tab === "repo" ? repoView(d) : playbookView((d.playbooks || []).find((b) => b.id === S.tab) || d.playbooks?.[0]);
    ROOT.replaceChildren(sourcesBar(d), tabs, active);
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try { S.data = await ctx.api("/api/desk/playbooks"); }
    catch (e) { K.emptyState(el, { art: "plug", title: "Could not load playbooks", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } }); return; }
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "playbooks", label: "Playbooks", icon: ICON, render, about: ABOUT.body,
    keywords: "playbooks ad copy rag rules placements audiences budgets formats website promos landing pages routing urls pdp" });
})();
