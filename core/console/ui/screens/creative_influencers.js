/* Influencers & Creator Marketing (#creative-influencers):
   3 tabs: Discover Creators -> Analyse one link -> Deals & Contracts (pipeline status, CPM/CPA, HTML/MD contracts).
   Real data only: creators come from real pages read through the scraper layer (Firecrawl, Apify or a scraper MCP),
   each with its source link and read time. With no scraper connected the screen says so; nothing is made up.
   Styles: screens/creative_influencers.css (prefix cin-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19c.6-3.2 2.9-4.8 5.5-4.8s4.9 1.6 5.5 4.8"/><circle cx="17.5" cy="9.5" r="2.3"/><path d="M16.5 14.5c2 .3 3.6 1.7 4 4.5"/></svg>';
  const ABOUT = {
    title: "Influencers & Creator Desk",
    body: "Find real creators from public pages, analyse a link, write a script, track deals and make contracts. Nothing is made up.",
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
    lastRun: null,
    scr: { provider: "", pages: 20, prefix: "" },
    showConnect: false,
  };
  let ROOT = null, CTX = null;
  const safeUrl = (u) => (/^https?:\/\//i.test(String(u || "")) ? String(u) : "");
  const has = (v) => v !== null && v !== undefined && v !== "";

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

  const afterSetup = async () => { await reloadState(); draw(); };

  async function reloadState() {
    S.data = await CTX.api("/api/desk/creative/influencers/state", { fresh: true });
    const sc = S.data.scraper || {};
    if (!S.scr.provider) {
      S.scr.provider = sc.provider || "firecrawl";
      S.scr.pages = ((sc.settings || {}).max_pages_per_run) || 20;
      S.scr.prefix = ((sc.settings || {}).mcp_tool_prefix) || "mcp__firecrawl";
    }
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
      S.lastRun = res;
      await reloadState();
      const cr = res.credits_used != null ? ` · ${res.credits_used} credits used` : "";
      K.toast(`${res.message || "Done."}${cr}`, res.creators && res.creators.length ? "ok" : "warn");
    } catch (e) {
      K.toast(e.message || "Discovery failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function runAnalyze() {
    if (!S.anHandle.trim()) {
      K.toast("Paste a creator's profile or post link first.", "warn");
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
      K.toast(`${an.page_note || "Analysed."} Matched ${an.matched_product || "a product"}.`, res.creator ? "ok" : "warn");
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

  async function saveScraper() {
    S.busy = "scraper";
    draw();
    try {
      await CTX.api("/api/desk/scrapers/save", {
        method: "POST",
        body: { provider: S.scr.provider, max_pages_per_run: Number(S.scr.pages || 20), mcp_tool_prefix: S.scr.provider === "mcp" ? S.scr.prefix : undefined },
      });
      await reloadState();
      const sc = S.data.scraper || {};
      K.toast(sc.ready ? `${sc.label} is connected.` : "Saved. Not set up yet.", sc.ready ? "ok" : "warn");
      S.showConnect = !sc.ready;
    } catch (e) {
      K.toast(e.message || "Could not save the scraper", "err");
    }
    S.busy = "";
    draw();
  }

  function headerTakeaway(d) {
    const creators = d.creators || [];
    const analyses = d.analyses || [];
    const deals = d.deals || [];
    const contracts = d.contracts || [];
    const contracted = deals.filter((x) => ["contracted", "filmed", "live"].includes(x.status)).length;
    const sc = d.scraper || {};
    const srcLbl = sc.ready ? `${sc.label} connected` : "No scraper set up";
    const run = (d.runs || [])[0];

    return K.takeaway({
      verdict: sc.ready ? (deals.length ? "good" : "neutral") : "attention",
      status: `${contracted} contracted/live · ${srcLbl}`,
      say: sc.ready
        ? `Read with ${sc.label}.${run ? ` Last run: ${run.found} found, ${run.pages} of ${run.cap} pages${run.credits_used != null ? `, ${run.credits_used} credits` : ""}.` : ""}`
        : "No scraper set up yet.",
      numbers: [
        { id: "cin-cr", label: "Found", num: creators.length, fmt: fmt.num, sub: "Read from real pages" },
        { id: "cin-an", label: "Analysed", num: analyses.length, fmt: fmt.num, sub: "Product matched + script" },
        { id: "cin-dl", label: "Deals", num: deals.length, fmt: fmt.num, sub: `${contracted} contracted/live` },
        { id: "cin-ct", label: "Contracts", num: contracts.length, fmt: fmt.num, sub: "HTML & MD ready" },
      ],
      tools: [
        sc.ready
          ? h("button", { type: "button", class: "btn line sm", onclick: () => { S.showConnect = !S.showConnect; S.tab = "discover"; draw(); } }, "Scraper settings")
          : K.setup.button("firecrawl", { label: "Set up scraper", onDone: afterSetup }),
      ],
    });
  }

  // PRD 26: counts with sensible bounds are sliders that show the value. Followers run on fixed steps, since
  // 1,000 and 1,000,000 are both normal choices.
  const download = (href, name) => { const a = h("a", { href, download: name, hidden: true }); document.body.append(a); a.click(); a.remove(); };
  const FOLLOWER_STEPS = [0, 1000, 2000, 5000, 10000, 25000, 50000, 100000, 250000, 500000, 1000000, 2500000, 5000000];
  const kShort = (n) => (n >= 1e6 ? `${+(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${+(n / 1e3).toFixed(1)}K` : String(n));
  function knob(label, { min, max, value, show = String, onInput }) {
    const out = h("b", { class: "num" }, show(value));
    const inp = h("input", { type: "range", min: String(min), max: String(max), step: "1", value: String(value), "aria-label": label });
    inp.addEventListener("input", () => { out.textContent = show(+inp.value); onInput(+inp.value); });
    return h("span", { class: "cin-knob" }, inp, out);
  }
  function followerKnob(label, value, onPick) {
    let i = FOLLOWER_STEPS.findIndex((v) => v >= value);
    if (i < 0) i = FOLLOWER_STEPS.length - 1;
    return knob(label, { min: 0, max: FOLLOWER_STEPS.length - 1, value: i, show: (k) => kShort(FOLLOWER_STEPS[k]), onInput: (k) => onPick(FOLLOWER_STEPS[k]) });
  }

  function connectCard(d) {
    const sc = d.scraper || {};
    const provs = sc.providers || [];
    const provSel = h("select", { class: "field sm", "aria-label": "Scraper" },
      provs.map((p) => h("option", { value: p.id, selected: S.scr.provider === p.id || null }, `${p.label}${p.available ? "" : " (not set up)"}`)));
    provSel.addEventListener("change", () => { S.scr.provider = provSel.value; draw(); });
    const pagesIn = knob("Most pages per run", { min: 1, max: 100, value: Math.min(100, Math.max(1, Number(S.scr.pages) || 20)), onInput: (v) => { S.scr.pages = v; } });
    const prefixIn = h("input", { class: "field sm", type: "text", value: S.scr.prefix, placeholder: "mcp__firecrawl" });
    prefixIn.addEventListener("input", () => { S.scr.prefix = prefixIn.value.trim(); });
    const cur = provs.find((p) => p.id === S.scr.provider) || {};
    return K.card({
      id: "cin-connect",
      title: "Connect a scraper",
      span: 12,
      sub: sc.ready ? `Now: ${sc.label}` : "Not set up yet",
      tools: [h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: saveScraper }, S.busy === "scraper" ? "Saving..." : "Save")],
      body: h("div", { class: "cin-form" },
        h("div", { class: "cin-form-row" },
          h("label", { class: "cin-fl", style: { gridColumn: "span 2" } }, h("span", null, "Scraper", cur.note ? K.help(noEmDash(cur.note)) : null), provSel),
          h("label", { class: "cin-fl" }, h("span", null, "Most pages per run"), pagesIn),
          S.scr.provider === "mcp" ? h("label", { class: "cin-fl" }, h("span", null, "MCP tool prefix"), prefixIn) : null),
        cur.available === false ? h("div", { class: "cin-note" },
          cur.id === "firecrawl" ? K.setup.button("firecrawl", { onDone: afterSetup })
            : cur.id === "mcp" ? h("span", null, "Claude app not found on this computer")
              : h("span", null, `${cur.label || "This scraper"} is not set up yet`, K.help("It has no setup steps here yet. Pick Firecrawl to set one up now."))) : null,
        (sc.last_runs || []).length ? h("div", { class: "cin-runs" },
          h("strong", null, "Recent runs"),
          ...(sc.last_runs || []).slice(0, 5).map((r) => h("div", { class: "cin-run" },
            `${String(r.at || "").slice(0, 16).replace("T", " ")} · ${r.provider} · ${r.purpose} · ${r.pages}/${r.cap} pages · `,
            r.credits_used != null ? `${r.credits_used} credits` : "credits not reported",
            r.credits_left != null ? ` · ${fmt.num(r.credits_left)} left` : "",
            (r.errors || []).length ? ` · ${noEmDash(r.errors[0])}` : ""))) : null),
    });
  }

  function creatorCard(cr, d) {
    const fol = has(cr.followers) ? fmt.num(cr.followers) : "Not on page";
    const eng = has(cr.engagement_rate) ? `${cr.engagement_rate}%` : "Not on page";
    const src = safeUrl(cr.source_url);
    return h("article", { class: "cin-card" },
      h("div", { class: "cin-ch" },
        h("div", null,
          h("div", { class: "cin-handle" }, cr.handle || "(no handle)"),
          h("div", { class: "cin-sub" }, `${noEmDash(cr.name || "")}${cr.name ? " · " : ""}${cr.platform || ""}`)),
        h("span", { class: "cin-score num" }, cr.fit_score == null ? "Fit: not enough to judge" : `${cr.fit_score}/100 Fit`)),
      h("div", { class: "cin-kpis" },
        h("div", { class: "cin-kpi" }, h("small", null, cr.platform === "youtube" ? "Subscribers" : "Followers"), h("b", { class: "num" }, fol)),
        h("div", { class: "cin-kpi" }, h("small", null, "Engagement"), h("b", { class: "num" }, eng)),
        h("div", { class: "cin-kpi", title: cr.estimated_fee_basis || "" }, h("small", null, "Fee (rough)"), h("b", null, cr.estimated_fee_range || "-"))),
      cr.bio ? h("div", { class: "cin-bio" }, noEmDash(cr.bio)) : null,
      cr.fit_rationale ? h("div", { class: "cin-why" }, "Why they fit", K.help(noEmDash(cr.fit_rationale))) : null,
      h("div", { class: "cin-src" },
        src ? h("a", { href: src, target: "_blank", rel: "noopener" }, "Source page") : null,
        ` · read ${String(cr.fetched_at || "").slice(0, 16).replace("T", " ")} with ${cr.provider || cr.source || "scraper"}`,
        (cr.parsed_from || []).length ? ` · from ${(cr.parsed_from || []).join(", ")}` : "",
        cr.page_read_error ? " · profile page not read" : "",
        cr.page_read_error ? K.help(noEmDash(cr.page_read_error)) : null),
      h("div", { class: "cin-foot" },
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy || !cr.handle,
          onclick: () => saveDeal(Object.assign({
            handle: cr.handle,
            creator_name: cr.name || cr.handle,
            platform: cr.platform,
            product: d.hero_product || ((d.products && d.products[0] && d.products[0].name) || ""),
            status: "shortlisted",
            notes: `Found on ${cr.source_url} (${String(cr.fetched_at || "").slice(0, 10)}).`,
          }, has(cr.estimated_fee_mid) ? { fee: cr.estimated_fee_mid } : {}), `Shortlisted ${cr.handle} into Deals.`),
        }, "Shortlist"),
        h("button", {
          type: "button",
          class: "btn line sm",
          onclick: () => {
            S.anHandle = cr.source_url || cr.handle;
            S.anPlatform = cr.platform || "instagram";
            S.tab = "analyze";
            draw();
          },
        }, "Analyse & script ->")));
  }

  function discoverTab(d) {
    const sc = d.scraper || {};
    const nicheInp = h("input", { class: "field sm", type: "text", placeholder: "Niche / category (e.g. fine jewellery, skincare)...", value: S.niche });
    nicheInp.addEventListener("input", () => { S.niche = nicheInp.value; });

    const platSel = h("select", { class: "field sm" },
      ["instagram", "youtube", "tiktok"].map((p) => h("option", { value: p, selected: S.platform === p || null }, p.charAt(0).toUpperCase() + p.slice(1))));
    platSel.addEventListener("change", () => { S.platform = platSel.value; });

    const minInp = followerKnob("Min followers", S.minFollowers, (v) => { S.minFollowers = v; });
    const maxInp = followerKnob("Max followers", S.maxFollowers, (v) => { S.maxFollowers = v || 250000; });
    const limInp = knob("How many", { min: 1, max: 30, value: Math.min(30, Math.max(1, Number(S.limit) || 10)), onInput: (v) => { S.limit = v; } });

    const cap = ((sc.settings || {}).max_pages_per_run) || 20;
    const filterCard = K.card({
      id: "cin-disc-filter",
      title: "Find creators",
      span: 12,
      sub: sc.ready ? `Searches with ${sc.label}, up to ${cap} pages a run` : "Set up a scraper first",
      tools: [
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy || !sc.ready, onclick: runDiscover },
          S.busy === "discover" ? "Searching..." : "Find creators"),
      ],
      body: h("div", { class: "cin-form-row" },
        h("label", { class: "cin-fl", style: { gridColumn: "span 2" } }, h("span", null, "Niche / Keywords"), nicheInp),
        h("label", { class: "cin-fl" }, h("span", null, "Platform"), platSel),
        h("label", { class: "cin-fl" }, h("span", null, "Min Followers"), minInp),
        h("label", { class: "cin-fl" }, h("span", null, "Max Followers"), maxInp),
        h("label", { class: "cin-fl" }, h("span", null, "How many"), limInp)),
    });

    const lr = S.lastRun;
    const runTip = lr ? [
      noEmDash(lr.message || ""),
      lr.credits_used != null ? `${lr.credits_used} credits used (${lr.credits_basis || ""}).` : "",
      lr.credits_left != null ? `${fmt.num(lr.credits_left)} credits left.` : "",
      lr.board_cards ? `${lr.board_cards} outreach idea${lr.board_cards === 1 ? "" : "s"} sent to the Agent Board.` : ""].filter(Boolean).join(" ") : "";
    const runNote = lr ? h("div", { class: ["cin-runnote", lr.creators && lr.creators.length ? "is-ok" : "is-warn"] },
      `Last run: ${(lr.creators || []).length} found`,
      lr.pages_used != null ? ` · ${lr.pages_used} of ${lr.cap || cap} pages` : "",
      runTip ? K.help(runTip) : null) : null;

    const creators = d.creators || [];
    const cards = creators.length
      ? h("div", { class: "cin-grid" }, creators.map((cr) => creatorCard(cr, d)))
      : K.emptyState(null, sc.ready ? {
        art: "search",
        title: "No creators found yet",
        hint: "Type a niche, or leave blank, then press Find creators.",
        action: { label: "Find creators", onClick: runDiscover },
      } : {
        art: "plug",
        title: "No scraper set up",
        hint: "Set one up, or analyse one creator link.",
        action: { label: "Set up", onClick: () => K.setup.open("firecrawl", { onDone: afterSetup }) },
      });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } },
      (S.showConnect || !sc.ready) ? connectCard(d) : null, filterCard, runNote, cards);
  }

  function analyzeTab(d) {
    const hInp = h("input", { class: "field sm", type: "text", placeholder: "Paste an Instagram or YouTube profile or post link", value: S.anHandle });
    hInp.addEventListener("input", () => { S.anHandle = hInp.value; });

    const platSel = h("select", { class: "field sm" },
      ["instagram", "youtube", "tiktok"].map((p) => h("option", { value: p, selected: S.anPlatform === p || null }, p.charAt(0).toUpperCase() + p.slice(1))));
    platSel.addEventListener("change", () => { S.anPlatform = platSel.value; });

    const prods = d.products || [];
    const prodSel = h("select", { class: "field sm" },
      h("option", { value: "" }, "Auto-match best catalog SKU"),
      ...prods.map((p) => h("option", { value: p.name, selected: S.anProduct === p.name || null }, `${p.name}${p.price ? ` (${p.price})` : ""}`)));
    prodSel.addEventListener("change", () => { S.anProduct = prodSel.value; });

    const notesTa = h("textarea", { class: "cin-ta", placeholder: "Optional: how they come across (e.g. 'dry wit')..." });
    notesTa.value = S.anNotes;
    notesTa.addEventListener("input", () => { S.anNotes = notesTa.value; });

    const formCard = K.card({
      id: "cin-an-form",
      title: "Analyse one link",
      sub: (d.scraper || {}).ready ? `Reads 1 page with ${(d.scraper || {}).label}, then writes a script` : "No scraper: only your notes are used",
      span: 12,
      tools: [
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runAnalyze },
          S.busy === "analyze" ? "Reading..." : "Analyse link"),
      ],
      body: h("div", { class: "cin-form" },
        h("div", { class: "cin-form-row" },
          h("label", { class: "cin-fl", style: { gridColumn: "span 2" } }, h("span", null, "Profile or post link (or @handle)"), hInp),
          h("label", { class: "cin-fl" }, h("span", null, "Platform"), platSel),
          h("label", { class: "cin-fl" }, h("span", null, "Product Override"), prodSel)),
        h("label", { class: "cin-fl" }, h("span", null, "Your notes (optional)"), notesTa)),
    });

    const analyses = d.analyses || [];
    const latest = analyses[0] || null;
    if (!latest) {
      return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, formCard,
        K.emptyState(null, { art: "inbox", title: "No link analysed yet", hint: "Paste a creator's profile or post link above." }));
    }

    const sp = latest.style_profile || {};
    const hooks = latest.hooks || [];
    const saveFromAnalysis = () => {
      if (!latest.handle) { K.toast("No creator yet. Find or paste one first.", "warn"); return; }
      saveDeal({
        handle: latest.handle,
        creator_name: latest.handle.replace(/^@/, ""),
        platform: latest.platform || "instagram",
        product: latest.matched_product,
        status: "shortlisted",
        deliverables: (latest.deliverables_checklist || []).slice(0, 2).join(" + ") || "1x 30s Reel + 30d whitelisting",
        notes: latest.match_rationale || "",
      }, `Saved deal for ${latest.handle} (${latest.matched_product}).`).then(() => { S.tab = "deals"; draw(); });
    };

    const diagCard = K.card({
      id: "cin-an-diag",
      title: `${latest.handle || "Creator brief (no creator picked yet)"} - Style & product match`,
      span: 12,
      help: latest.page_note ? noEmDash(/no scraper is connected/i.test(latest.page_note) ? "Page not read: no scraper set up." : latest.page_note) : undefined,
      sub: `${latest.platform || ""} · ${latest.source || ""}`,
      tools: [
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: saveFromAnalysis }, "Save Deal →"),
      ],
      body: h("div", { class: "cin-diag" },
        h("dl", { class: "cin-kv" },
          h("div", { class: "cin-kv-item" }, h("dt", null, "Hook Speed"), h("dd", null, noEmDash(sp.hook_speed || ""))),
          h("div", { class: "cin-kv-item" }, h("dt", null, "Humor & Warmth"), h("dd", null, noEmDash(sp.humor_warmth || ""))),
          h("div", { class: "cin-kv-item" }, h("dt", null, "Production Feel"), h("dd", null, noEmDash(sp.production_feel || ""))),
          h("div", { class: "cin-kv-item" }, h("dt", null, `Matched Product (${latest.match_score || 0}/100)`), h("dd", null, latest.matched_product || ""))),
        Object.keys(latest.creator_fields || {}).length ? h("div", { class: "cin-src" }, "Found on the page: ",
          Object.entries(latest.creator_fields).filter(([k]) => k !== "recent_posts").map(([k, v]) => `${k.replace(/_/g, " ")} ${typeof v === "number" ? fmt.num(v) : noEmDash(String(v)).slice(0, 80)}`).join(" · ")) : null,
        sp.basis ? h("div", { class: "cin-src" }, "Style source", K.help(noEmDash(sp.basis))) : null,
        latest.match_rationale ? h("div", { style: { fontSize: "12.5px", color: "var(--text-2)" } }, "Why this product", K.help(noEmDash(latest.match_rationale))) : null,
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
            h("button", { type: "button", class: "cin-copyline", title: "Click to copy the hook", onclick: () => copyText(hk, `Hook ${i + 1}`) }, `${i + 1}. ${noEmDash(hk)}`)))) : null,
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
          // PRD 26: one visible contract action (Generate, then Preview); regenerate and downloads sit in ⋯
          h("div", { class: "cin-foot" },
            ctr
              ? h("button", { type: "button", class: "btn primary sm", onclick: () => openContractPreview(ctr) }, "Preview Contract")
              : h("button", {
                type: "button",
                class: "btn primary sm",
                disabled: !!S.busy,
                onclick: () => generateAndMaybePreview(dl.id, { preview: true }),
              }, S.busy === `contract_${dl.id}` ? "Generating..." : "Generate Contract"),
            ctr ? K.rowMenu([
              { label: S.busy === `contract_${dl.id}` ? "Generating..." : "Regenerate & preview", disabled: !!S.busy, onClick: () => generateAndMaybePreview(dl.id, { preview: true }) },
              { label: "Download HTML", onClick: () => download(`/api/desk/creative/influencers/contract?deal_id=${encodeURIComponent(dl.id)}&format=html`, ctr.filename_html || "creator-agreement.html") },
              { label: "Download MD", onClick: () => download(`/api/desk/creative/influencers/contract?deal_id=${encodeURIComponent(dl.id)}&format=md`, ctr.filename_md || "creator-agreement.md") },
            ], "Contract actions") : null));
      }))
      : K.emptyState(null, { art: "inbox", title: "No creator deals yet", hint: "Shortlist a creator from Find creators or add a deal above." });

    return h("div", { style: { display: "grid", gap: "var(--sp-3)" } }, newDealCard, listNode);
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const tabsSeg = K.views([
      { value: "discover", label: `Find creators (${(d.creators || []).length})` },
      { value: "analyze", label: `Analyse one link (${(d.analyses || []).length})` },
      { value: "deals", label: `Deals & Contracts (${(d.deals || []).length})` },
    ], S.tab, (v) => { S.tab = v; draw(); }, { label: "Influencers views" });

    let body = null;
    if (S.tab === "discover") body = discoverTab(d);
    else if (S.tab === "analyze") body = analyzeTab(d);
    else body = dealsTab(d);

    ROOT.replaceChildren(h("div", { class: "cin-wrap" },
      headerTakeaway(d),
      tabsSeg.el,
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
    keywords: "influencer creator discover analyse link scraper firecrawl apify script deal contract whitelisting usage rights",
  });
})();
