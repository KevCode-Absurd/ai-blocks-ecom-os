/* Technical SEO, AI-Crawler & llms.txt Audit (#seo-audit).
   Styles: screens/seo_audit.css (prefix sa-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 12.5 11 14.5 15 10.5"/><path d="M12 3.5 5 6.5v5.5c0 4.5 3 7.7 7 9 4-1.3 7-4.5 7-9V6.5l-7-3z"/></svg>';
  const ABOUT = {
    title: "Technical SEO & AI-Crawler Audit",
    body: "Check that AI search bots can reach your products, collections, blogs and pages (robots.txt and your CDN), that prices and text show without JavaScript, plus noindex tags, sitemap dates, canonicals, meta tags, H1s, Product/Offer/FAQPage JSON-LD and stale pages, with copyable fixes.",
  };

  const S = {
    data: null,
    token: 0,
    baseUrl: "",
    maxPages: 15,
    sevFilter: "all",
    busy: "",
  };
  let ROOT = null, CTX = null;

  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");

  async function copyText(text, label = "Snippet") {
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

  /* PRD-21 T12: opening the screen reads the last saved audit (the console's read cache may answer). It never crawls:
     a crawl runs only on Run Audit, and only then is the state read fresh. */
  async function reloadState(fresh = false) {
    S.data = await CTX.api("/api/desk/seo/audit/state", fresh ? { fresh: true } : undefined);
    if (!S.baseUrl) {
      S.baseUrl = (S.data.latest && S.data.latest.base_url) || S.data.store_url || "";
    }
  }

  async function runAudit() {
    if (!S.baseUrl.trim()) {
      K.toast("Enter a storefront URL first.", "warn");
      return;
    }
    S.busy = "run";
    draw();
    try {
      const res = await CTX.api("/api/desk/seo/audit/run", {
        method: "POST",
        body: { base_url: S.baseUrl.trim(), max_pages: Number(S.maxPages || 15) },
      });
      await reloadState(true);
      const aud = res.audit || {};
      K.toast(`Audit finished: Health ${aud.health_score || 0}/100 across ${aud.pages_crawled || 0} page(s).`, "ok");
    } catch (e) {
      K.toast(e.message || "Audit failed", "err");
    }
    S.busy = "";
    draw();
  }

  function openLlmsModal(d) {
    const txt = noEmDash(d.llms_txt || "");
    UI.modal({
      title: `Generated /llms.txt (${d.brand_name || "Brand"})`,
      body(el) {
        el.append(
          h("p", { class: "muted", style: { fontSize: "12.5px", marginBottom: "10px" } },
            "Generated directly from Brand Brain guidelines, catalog pricing, policies, and recent updates. Upload or serve at your store root /llms.txt."),
          h("pre", { class: "sa-pre", style: { maxHeight: "52vh" } }, txt)
        );
      },
      actions: [
        { label: "Copy llms.txt", kind: "primary", onClick: () => { copyText(txt, "llms.txt"); return false; } },
        {
          label: "Download llms.txt",
          kind: "line",
          onClick: () => { window.open("/api/desk/seo/audit/llms_txt?download=1", "_blank"); return false; },
        },
        { label: "Close", kind: "text" },
      ],
    });
  }

  function headerTakeaway(d) {
    const aud = d.latest || null;
    const prov = d.providers || {};
    return K.takeaway({
      verdict: aud ? (aud.health_score >= 80 ? "good" : (aud.health_score >= 55 ? "attention" : "bad")) : "neutral",
      status: aud ? `Crawled ${aud.pages_crawled} pages${prov.firecrawl ? " · Firecrawl ready" : ""}` : "Ready to audit",
      say: aud ? `Last audit ${aud.created_at} for ${aud.base_url}` : "Run technical crawl to score AI-crawler and schema health.",
      numbers: [
        { id: "sa-health", label: "Overall Health", value: aud ? `${aud.health_score}/100` : "-", sub: "Technical + Schema" },
        { id: "sa-ai", label: "AI Readiness", value: aud ? `${aud.ai_readiness_score}/100` : "-", sub: "Bots + CDN + readable text + prices + JSON-LD" },
        { id: "sa-sch", label: "Schema Coverage", value: aud ? `${aud.schema_coverage_pct}%` : "-", sub: "Valid JSON-LD pages" },
        { id: "sa-pgs", label: "Pages Crawled", num: Number(aud ? aud.pages_crawled : 0), fmt: fmt.num, sub: aud ? `${aud.pages_ok} HTTP 200` : "Up to 30 URLs" },
        { id: "sa-iss", label: "Priority Issues", num: Number(aud ? aud.priority_issues_count : 0), fmt: fmt.num, sub: aud ? `${(aud.issues || []).length} total flags` : "-" },
      ],
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const aud = d.latest || null;

    const urlIn = h("input", { class: "field sm", type: "url", placeholder: "https://yourbrand.com", value: S.baseUrl });
    urlIn.addEventListener("input", () => { S.baseUrl = urlIn.value; });
    const maxIn = h("input", { class: "field sm num", type: "number", min: "1", max: "30", value: String(S.maxPages) });
    maxIn.addEventListener("input", () => { S.maxPages = Number(maxIn.value) || 15; });

    const controlCard = K.card({
      id: "sa-ctrl",
      title: "Crawl Storefront & Generate /llms.txt",
      span: 12,
      body: h("div", { class: "sa-bar" },
        h("label", { class: "sa-fl" }, h("span", null, "Storefront Base URL"), urlIn),
        h("label", { class: "sa-fl" }, h("span", null, "Max Pages"), maxIn),
        h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: runAudit },
          S.busy === "run" ? "Auditing..." : "Run Audit"),
        h("button", { type: "button", class: "btn line sm", onclick: () => openLlmsModal(d) }, "Preview / Copy llms.txt"),
        h("a", { class: "btn line sm", href: "/api/desk/seo/audit/llms_txt?download=1", download: "llms.txt" }, "Download llms.txt")),
    });

    if (!aud) {
      ROOT.replaceChildren(h("div", { class: "sa-wrap" },
        headerTakeaway(d),
        controlCard,
        K.emptyState(null, {
          art: "search",
          title: "No technical SEO audit run yet",
          hint: "Enter your storefront URL above and click Run Audit, or preview your Brand Brain /llms.txt right away.",
          action: { label: "Run Audit", onClick: runAudit },
        })));
      return;
    }

    const bots = (aud.robots && aud.robots.bots) || [];
    const llmsChk = aud.llms_txt_check || {};
    const smChk = aud.sitemap || {};
    const cdn = aud.cdn || null;
    const KIND_LABEL = { search: "Answers and search", grounding: "Gemini grounding", training: "Model training" };
    const botChip = (b) => (b.owner_choice
      ? K.chip(`${b.status} (your choice)`, "neutral")
      : K.chip(b.status, b.status === "allowed" ? "good" : (b.status === "blocked" ? "bad" : "attention")));

    const matrixCard = K.card({
      id: "sa-bots",
      title: "Can AI bots read your store?",
      span: 12,
      sub: `robots.txt HTTP ${aud.robots?.status_code || 0}, checked on ${(aud.robots?.paths || ["/"]).join(" ")} · sitemap ${smChk.url_count || 0} URLs · Blocking training bots is your choice and is not counted as a problem.`,
      body: h("div", { class: "sa-tw" },
        h("table", { class: "t" },
          h("thead", null, h("tr", null, h("th", null, "Bot or check"), h("th", null, "What it does"), h("th", null, "Status"), h("th", null, "Rule or result"))),
          h("tbody", null,
            ...bots.map((b) => h("tr", null,
              h("td", { style: { fontWeight: "600" } }, b.bot),
              h("td", null, KIND_LABEL[b.kind] || b.kind || "-"),
              h("td", null, botChip(b)),
              h("td", null, noEmDash(b.status === "partial" ? `Blocked on ${(b.blocked_paths || []).join(", ")} (${b.rule})` : b.rule)))),
            cdn ? h("tr", null,
              h("td", { style: { fontWeight: "600" } }, "CDN / firewall"),
              h("td", null, "Same page for bots as for browsers?"),
              h("td", null, K.chip((cdn.blocked || []).length ? `${cdn.blocked.length} turned away` : "ok", (cdn.blocked || []).length ? "bad" : "good")),
              h("td", null, (cdn.blocked || []).length ? `${cdn.blocked.join(", ")} got a block or challenge. ${noEmDash(cdn.caveat || "")}` : `Browser got HTTP ${cdn.browser_status}; crawlers matched it.`)) : null,
            h("tr", null,
              h("td", { style: { fontWeight: "600" } }, "sitemap.xml"),
              h("td", null, "Lists your pages and when they changed"),
              h("td", null, K.chip(smChk.present ? "present" : "missing", smChk.present ? "good" : "attention")),
              h("td", null, `${smChk.url_count || 0} URLs; ${smChk.urls_with_lastmod || 0} with a last-updated date${smChk.newest_lastmod ? `, newest ${smChk.newest_lastmod}` : ""}${smChk.all_same_date ? " (all the same date)" : ""}`)),
            h("tr", null,
              h("td", { style: { fontWeight: "600" } }, "/llms.txt"),
              h("td", null, "Short index for AI tools (low priority)"),
              h("td", null, K.chip(llmsChk.status || "missing", llmsChk.present ? "good" : "neutral")),
              h("td", null, llmsChk.present ? `${llmsChk.line_count} lines (${llmsChk.bytes} bytes)` : "Missing. Cheap to add, but it rarely changes answers on its own."))))),
    });

    const sevSel = h("select", { class: "field sm" },
      ["all", "critical", "high", "medium", "low"].map((s) => h("option", { value: s, selected: S.sevFilter === s || null }, s.toUpperCase())));
    sevSel.addEventListener("change", () => { S.sevFilter = sevSel.value; draw(); });

    const issues = (aud.issues || []).filter((iss) => S.sevFilter === "all" || iss.severity === S.sevFilter);
    const issuesCard = K.card({
      id: "sa-issues",
      title: `Prioritized Issues & Code Fixes (${issues.length})`,
      span: 12,
      tools: [sevSel],
      body: issues.length
        ? h("div", { class: "sa-issues" }, issues.map((iss) => h("details", { class: "sa-iss", open: iss.severity === "critical" || null },
          h("summary", { class: "sa-iss-h" },
            h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
              K.chip(iss.severity, iss.severity === "critical" ? "bad" : (iss.severity === "high" ? "attention" : "neutral")),
              K.chip(iss.category, "line"),
              h("strong", { style: { fontSize: "13px" } }, noEmDash(iss.title))),
            h("span", { class: "muted", style: { fontSize: "11.5px" } }, `${(iss.affected_urls || []).length} URL(s)`)),
          h("div", { style: { fontSize: "12.5px", color: "var(--text-2)" } }, noEmDash(iss.explanation)),
          iss.captured_excerpt ? h("div", { style: { fontSize: "11.5px", color: "var(--muted)" } }, h("b", null, "Captured: "), noEmDash(iss.captured_excerpt)) : null,
          h("div", { class: "sa-diff" },
            h("div", { class: "sa-code-box" },
              h("header", null, h("span", null, "Before (Current)"), h("button", { type: "button", class: "btn text sm", onclick: () => copyText(iss.remediation_before, "Before snippet") }, "Copy")),
              h("pre", { class: "sa-pre" }, noEmDash(iss.remediation_before))),
            h("div", { class: "sa-code-box" },
              h("header", null, h("span", null, "After (Recommended Fix)"), h("button", { type: "button", class: "btn line sm", onclick: () => copyText(iss.remediation_after, "Fix snippet") }, "Copy Fix")),
              h("pre", { class: "sa-pre" }, noEmDash(iss.remediation_after)))),
          h("div", { style: { fontSize: "11.5px", color: "var(--muted)" } }, h("b", null, "Acceptance: "), noEmDash(iss.acceptance_criteria)))))
        : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No issues in this severity filter."),
    });

    const pages = aud.pages || [];
    const pagesCard = K.card({
      id: "sa-pages",
      title: `Crawled Pages (${pages.length})`,
      span: 12,
      body: h("div", { class: "sa-tw" },
        h("table", { class: "t wide" },
          h("thead", null, h("tr", null,
            h("th", null, "URL"),
            h("th", { class: "n" }, "HTTP"),
            h("th", null, "Title & Meta"),
            h("th", { class: "n" }, "H1"),
            h("th", null, "Canonical"),
            h("th", { class: "n" }, "Words"),
            h("th", null, "JSON-LD"),
            h("th", null, "Content Health"))),
          h("tbody", null, pages.map((p) => h("tr", null,
            h("td", null, h("a", { href: p.url, target: "_blank", rel: "noopener" }, p.url)),
            h("td", { class: "n num" }, String(p.status_code)),
            h("td", null, h("div", null, noEmDash(p.title || "(missing title)")), h("small", { class: "muted" }, `Title ${p.title_len}c · Meta ${p.meta_len}c`)),
            h("td", { class: "n num" }, String(p.h1_count)),
            h("td", null, K.chip(p.canonical_matches ? "Match" : "Mismatch", p.canonical_matches ? "good" : "bad")),
            h("td", { class: "n num" }, fmt.num(p.word_count)),
            h("td", null, (p.json_ld_types || []).length ? (p.json_ld_types || []).join(", ") : h("span", { class: "muted" }, "None")),
            h("td", null, p.needs_refresh
              ? h("div", { style: { display: "grid", gap: "5px" } },
                K.chip("Needs Refresh", "attention"),
                h("small", { class: "muted" }, noEmDash((p.refresh_reasons || []).join("; "))),
                h("button", {
                  type: "button",
                  class: "btn line sm",
                  onclick: () => {
                    try { sessionStorage.setItem("aib-seo-refresh-target", JSON.stringify({ url: p.url, title: p.title || "" })); } catch (e) { /* noop */ }
                    CTX.go("#seo-content");
                  },
                }, "Refresh in Content Studio →"))
              : K.chip("OK", "good"))))))),
    });

    const wrap = h("div", { class: "sa-wrap" }, headerTakeaway(d), controlCard);
    K.layout(wrap, "seo-audit", [matrixCard, issuesCard, pagesCard]);
    ROOT.replaceChildren(wrap);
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
        title: "Could not load SEO Audit",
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
    id: "seo-audit",
    label: "SEO Audit",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "technical seo audit robots cdn noindex price sitemap lastmod llms.txt oai-searchbot gptbot claudebot perplexitybot canonical schema json-ld",
  });
})();
