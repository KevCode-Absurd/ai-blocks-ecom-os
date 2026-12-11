/* D2C SEO Research & Competitor Spy (#seo-research, tailored from every-app/open-seo):
   Commercial Collection & PDP keyword research (DataForSEO BYOK with hard USD monthly cap + $0 Store/GSC/Ads seed
   mining), Competitor Collection Spy, Money-Keyword Rank Tracker, and Paid vs. Organic Cannibalization Audit.
   API: /api/desk/seo/research/*. Styles: screens/seo_research.css (prefix sr-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M3.8 12h16.4M12 3.5a12 12 0 0 1 0 17M12 3.5a12 12 0 0 0 0 17"/></svg>';
  const S = { data: null, tab: "keywords", busy: "", seedText: "", compDomain: "", trackText: "", settingsOpen: false };
  let ROOT = null;
  let CTX = null;

  const INTENT_LABEL = {
    collection: "Collection",
    pdp_transactional: "Product (PDP)",
    comparison: "Comparison",
    informational: "Guide",
  };
  const KIND_LABEL = {
    collection: "Collection",
    product: "Product",
    blog: "Blog",
    home: "Home",
    page: "Page",
  };

  function badge(text, tone = "neutral") {
    return h("span", { class: ["sr-pill", tone] }, text);
  }

  function rankPill(r) {
    if (r === null || r === undefined) return badge("Not ranked", "muted");
    const n = Number(r);
    if (n <= 3) return badge(`#${n}`, "good");
    if (n <= 10) return badge(`#${n}`, "info");
    if (n <= 20) return badge(`#${n} (P2)`, "warn");
    return badge(`#${n}`, "muted");
  }

  async function load() {
    S.data = await CTX.api("/api/desk/seo/research/state", { fresh: true });
  }

  async function act(path, body, busyKey) {
    S.busy = busyKey || "work";
    draw();
    try {
      const res = await CTX.api(path, { method: "POST", body });
      S.data = res;
      if (res && res.run_note) K.toast(res.run_note, "ok");
    } catch (e) {
      K.toast((e && e.message) || "Request failed", "err");
    }
    S.busy = "";
    draw();
  }

  function topTakeaway(d) {
    const sum = d.summary || {};
    const dfs = d.dataforseo || {};
    const capLabel = `$${Number(dfs.used_usd || 0).toFixed(2)} / $${Number(dfs.monthly_cap_usd || 10).toFixed(0)}`;
    const say = dfs.configured
      ? `DataForSEO BYOK connected (${capLabel} used this month). Research buyer keywords, spy on competitor collections, and cut wasted paid clicks.`
      : "Zero-cost mode ready: mine keywords from your store, Search Console, and Google Ads at $0, or add a DataForSEO key for live search volumes and competitor spy.";
    return K.takeaway({
      verdict: sum.cannibalization_count > 0 ? "attention" : (sum.saved_keywords > 0 ? "good" : "neutral"),
      status: dfs.configured ? "DataForSEO Ready" : "Zero-Cost Mode",
      say,
      numbers: [
        { id: "sr-kw", label: "D2C Keywords", value: String(sum.saved_keywords || 0), sub: "scored by buyer intent" },
        { id: "sr-gap", label: "Competitor Gaps", value: String(sum.competitor_gaps || 0), sub: "collections & PDPs" },
        { id: "sr-trk", label: "Money Ranks", value: String(sum.tracked_count || 0), sub: `${sum.top3 || 0} top-3 · ${sum.page1 || 0} page-1` },
        { id: "sr-sav", label: "Paid Overlap", value: String(sum.cannibalization_count || 0), sub: sum.est_monthly_savings ? `${fmt.inr(sum.est_monthly_savings)} est. saveable` : "run overlap check" },
        { id: "sr-cap", label: "API Spend Cap", value: capLabel, sub: dfs.configured ? `${dfs.calls || 0} calls this month` : "BYOK optional" },
      ],
      action: {
        label: S.busy === "seeds" ? "Mining store..." : "Mine Store & Ads Seeds ($0)",
        onClick: () => act("/api/desk/seo/research/keywords", { mode: "free", seeds: [] }, "seeds"),
      },
    });
  }

  function subTabs(d) {
    const sum = d.summary || {};
    const items = [
      ["keywords", `Keywords (${sum.saved_keywords || 0})`],
      ["competitors", `Competitor Spy (${sum.competitor_gaps || 0})`],
      ["tracker", `Rank Tracker (${sum.tracked_count || 0})`],
      ["overlap", `Paid vs. Organic (${sum.cannibalization_count || 0})`],
    ];
    return h("div", { class: "sr-tabs", role: "tablist", "aria-label": "SEO Research views" },
      ...items.map(([id, label]) =>
        h("button", {
          type: "button",
          role: "tab",
          class: ["sr-tab", S.tab === id && "on"],
          "aria-selected": S.tab === id ? "true" : "false",
          onclick: () => { S.tab = id; draw(); },
        }, label)
      )
    );
  }

  function keywordsPanel(d) {
    const dfs = d.dataforseo || {};
    const input = h("input", {
      type: "text",
      class: "field sr-grow",
      value: S.seedText,
      placeholder: "Seed terms (comma-separated), e.g. gold mangalsutra, 22k daily wear earrings",
      "aria-label": "Seed keywords",
      oninput: (e) => { S.seedText = e.target.value; },
      onkeydown: (e) => { if (e.key === "Enter") runBtn.click(); },
    });
    const runBtn = h("button", {
      type: "button",
      class: "btn primary sm",
      disabled: !!S.busy,
      onclick: () => act("/api/desk/seo/research/keywords", { seeds: S.seedText, limit: 40 }, "kw"),
    }, S.busy === "kw" ? "Searching..." : (dfs.configured ? "Research Keywords (~$0.05)" : "Score Seed Keywords ($0)"));

    const trackedSet = new Set((d.tracked || []).map((t) => String(t.keyword || "").toLowerCase()));
    const rows = d.keywords || [];
    const table = rows.length
      ? h("div", { class: "sr-table-wrap" },
          h("table", { class: "sr-tbl" },
            h("thead", null, h("tr", null,
              h("th", null, "Keyword"),
              h("th", null, "Intent & Page"),
              h("th", { class: "n" }, "Volume"),
              h("th", { class: "n" }, "CPC"),
              h("th", { class: "n" }, "KD"),
              h("th", { class: "n" }, "Score"),
              h("th", null, "Rank"),
              h("th", null, "Action"),
            )),
            h("tbody", null, ...rows.slice(0, 60).map((r) => {
              const isTracked = trackedSet.has(String(r.keyword || "").toLowerCase());
              return h("tr", null,
                h("td", null, h("b", null, r.keyword), h("div", { class: "sr-sub" }, r.source === "dataforseo" ? "DataForSEO" : r.source)),
                h("td", null, badge(INTENT_LABEL[r.intent] || r.intent, r.intent === "pdp_transactional" ? "good" : "info"),
                  h("div", { class: "sr-sub" }, r.page_type || "")),
                h("td", { class: "n" }, r.volume ? fmt.num(r.volume) : "-"),
                h("td", { class: "n" }, r.cpc ? `$${Number(r.cpc).toFixed(2)}` : "-"),
                h("td", { class: "n" }, r.kd !== null && r.kd !== undefined ? String(r.kd) : "-"),
                h("td", { class: "n" }, badge(String(r.opportunity || 0), r.opportunity >= 65 ? "good" : (r.opportunity >= 45 ? "info" : "muted"))),
                h("td", null, rankPill(r.organic_rank)),
                h("td", null, isTracked
                  ? badge("Tracking", "good")
                  : h("button", {
                      type: "button",
                      class: "btn line sm",
                      disabled: !!S.busy,
                      onclick: () => act("/api/desk/seo/research/track", { action: "add", keywords: [r.keyword] }, "trk"),
                    }, "+ Track")),
              );
            }))
          )
        )
      : h("div", { class: "sr-empty" },
          h("b", null, "No commercial keywords saved yet"),
          h("p", { class: "sr-sub" }, "Click 'Mine Store & Ads Seeds ($0)' above to pull real terms from your store and Search Console, or enter seed category terms."));

    return K.card({
      id: "sr-kw-card",
      title: "D2C Collection & Product Keyword Research",
      span: 12,
      body: h("div", { class: "sr-stack" },
        h("div", { class: "sr-bar" }, input, runBtn),
        table
      ),
    });
  }

  function competitorsPanel(d) {
    const dfs = d.dataforseo || {};
    const input = h("input", {
      type: "text",
      class: "field sr-grow",
      value: S.compDomain,
      placeholder: "Competitor domain, e.g. competitorstore.com",
      "aria-label": "Competitor domain",
      oninput: (e) => { S.compDomain = e.target.value; },
      onkeydown: (e) => { if (e.key === "Enter") scanBtn.click(); },
    });
    const scanBtn = h("button", {
      type: "button",
      class: "btn primary sm",
      disabled: !!S.busy,
      onclick: () => act("/api/desk/seo/research/competitor", { domain: S.compDomain, limit: 50 }, "comp"),
    }, S.busy === "comp" ? "Scanning..." : "Spy Competitor (~$0.06)");

    const sums = Object.values(d.competitor_summary || {});
    const chips = sums.length
      ? h("div", { class: "sr-chips" }, ...sums.map((cs) =>
          h("div", { class: "sr-chip" },
            h("b", null, cs.domain),
            h("span", null, `${cs.gap_count || 0} top-10 gaps · ${fmt.num(Math.round(cs.est_traffic || 0))} est. visits`),
            h("span", { class: "sr-sub" }, `${(cs.kinds || {}).collection || 0} collections · ${(cs.kinds || {}).product || 0} products`)
          )
        ))
      : null;

    const trackedSet = new Set((d.tracked || []).map((t) => String(t.keyword || "").toLowerCase()));
    const rows = d.competitor_gaps || [];
    const table = rows.length
      ? h("div", { class: "sr-table-wrap" },
          h("table", { class: "sr-tbl" },
            h("thead", null, h("tr", null,
              h("th", null, "Competitor Term"),
              h("th", null, "Page Type"),
              h("th", null, "Their Rank"),
              h("th", null, "Your Rank"),
              h("th", { class: "n" }, "Volume"),
              h("th", { class: "n" }, "Est. Traffic"),
              h("th", null, "Action"),
            )),
            h("tbody", null, ...rows.slice(0, 60).map((r) => {
              const isTracked = trackedSet.has(String(r.keyword || "").toLowerCase());
              return h("tr", null,
                h("td", null,
                  h("div", null, h("b", null, r.keyword), r.is_gap ? badge("Gap", "warn") : null),
                  h("div", { class: "sr-sub sr-url" }, r.url || r.competitor)),
                h("td", null, badge(KIND_LABEL[r.url_kind] || r.url_kind, r.url_kind === "collection" ? "good" : "info")),
                h("td", null, rankPill(r.comp_rank)),
                h("td", null, rankPill(r.our_rank)),
                h("td", { class: "n" }, r.volume ? fmt.num(r.volume) : "-"),
                h("td", { class: "n" }, r.etv ? fmt.num(Math.round(r.etv)) : "-"),
                h("td", null, isTracked
                  ? badge("Tracking", "good")
                  : h("button", {
                      type: "button",
                      class: "btn line sm",
                      disabled: !!S.busy,
                      onclick: () => act("/api/desk/seo/research/track", { action: "add", keywords: [r.keyword] }, "trk"),
                    }, "+ Track")),
              );
            }))
          )
        )
      : h("div", { class: "sr-empty" },
          h("b", null, dfs.configured ? "Enter any D2C competitor domain above" : "Connect DataForSEO BYOK to run live Competitor Spy"),
          h("p", { class: "sr-sub" }, "Reveals which /collections/ and /products/ pages bring your competitors free organic buyers so you can build matching high-converting pages."));

    return K.card({
      id: "sr-comp-card",
      title: "Competitor Collection & Organic Traffic Spy",
      span: 12,
      body: h("div", { class: "sr-stack" },
        h("div", { class: "sr-bar" }, input, scanBtn),
        chips,
        table
      ),
    });
  }

  function trackerPanel(d) {
    const dfs = d.dataforseo || {};
    const input = h("input", {
      type: "text",
      class: "field sr-grow",
      value: S.trackText,
      placeholder: "Add money keywords (comma-separated), e.g. diamond studs online, gold mangalsutra",
      "aria-label": "Track money keywords",
      oninput: (e) => { S.trackText = e.target.value; },
      onkeydown: (e) => { if (e.key === "Enter") addBtn.click(); },
    });
    const addBtn = h("button", {
      type: "button",
      class: "btn line sm",
      disabled: !!S.busy,
      onclick: async () => {
        if (!S.trackText.trim()) return;
        await act("/api/desk/seo/research/track", { action: "add", keywords: S.trackText }, "trk");
        S.trackText = "";
        draw();
      },
    }, "+ Add Keywords");
    const refreshBtn = h("button", {
      type: "button",
      class: "btn primary sm",
      disabled: !!S.busy || !(d.tracked || []).length,
      onclick: () => act("/api/desk/seo/research/track", { action: "refresh" }, "ref"),
    }, S.busy === "ref" ? "Checking ranks..." : (dfs.configured ? "Refresh Live Google Ranks" : "Refresh from GSC ($0)"));

    const rows = d.tracked || [];
    const table = rows.length
      ? h("div", { class: "sr-table-wrap" },
          h("table", { class: "sr-tbl" },
            h("thead", null, h("tr", null,
              h("th", null, "Money Keyword"),
              h("th", null, "Recommended Page"),
              h("th", null, "Current Rank"),
              h("th", null, "Change"),
              h("th", null, "Ranking URL"),
              h("th", null, "Remove"),
            )),
            h("tbody", null, ...rows.map((r) => {
              const delta = r.delta;
              const deltaEl = delta === null || delta === undefined || delta === 0
                ? h("span", { class: "sr-sub" }, "-")
                : badge(delta > 0 ? `+${delta} up` : `${delta} down`, delta > 0 ? "good" : "warn");
              return h("tr", null,
                h("td", null, h("b", null, r.keyword), h("div", { class: "sr-sub" }, r.source || "")),
                h("td", null, r.page_type || "-"),
                h("td", null, rankPill(r.rank)),
                h("td", null, deltaEl),
                h("td", { class: "sr-url" }, r.ranking_url || "-"),
                h("td", null, h("button", {
                  type: "button",
                  class: "btn text sm",
                  disabled: !!S.busy,
                  onclick: () => act("/api/desk/seo/research/track", { action: "remove", keywords: [r.keyword] }, "rm"),
                }, "Remove")),
              );
            }))
          )
        )
      : h("div", { class: "sr-empty" },
          h("b", null, "Track your Top 25-50 money keywords"),
          h("p", { class: "sr-sub" }, "Focus only on collection and hero SKU terms that directly lower blended CAC."));

    return K.card({
      id: "sr-track-card",
      title: "Money-Keyword Rank Tracker",
      span: 12,
      body: h("div", { class: "sr-stack" },
        h("div", { class: "sr-bar" }, input, addBtn, refreshBtn),
        table
      ),
    });
  }

  function overlapPanel(d) {
    const ov = d.overlap || {};
    const cann = ov.cannibalization || [];
    const miss = ov.missing_organic || [];
    const runBtn = h("button", {
      type: "button",
      class: "btn primary sm",
      disabled: !!S.busy,
      onclick: () => act("/api/desk/seo/research/overlap", {}, "ov"),
    }, S.busy === "ov" ? "Cross-checking..." : "Run Paid vs. Organic Check ($0)");

    const cannTbl = cann.length
      ? h("div", { class: "sr-table-wrap" },
          h("table", { class: "sr-tbl" },
            h("thead", null, h("tr", null,
              h("th", null, "Keyword (Already Organic #1-#3)"),
              h("th", null, "Organic Rank"),
              h("th", { class: "n" }, "Paid Spend"),
              h("th", { class: "n" }, "Est. Saveable"),
              h("th", null, "Recommended Move"),
            )),
            h("tbody", null, ...cann.map((r) => h("tr", null,
              h("td", null, h("b", null, r.keyword)),
              h("td", null, rankPill(r.organic_rank)),
              h("td", { class: "n" }, fmt.inr(r.paid_spend)),
              h("td", { class: "n" }, badge(fmt.inr(r.est_savings), "good")),
              h("td", { class: "sr-sub" }, r.recommendation),
            )))
          )
        )
      : h("p", { class: "sr-sub" }, "No paid-on-top-3 organic cannibalization found yet. Click Run Paid vs. Organic Check ($0) once Google Ads search terms and Search Console are synced.");

    const missTbl = miss.length
      ? h("div", { class: "sr-table-wrap" },
          h("table", { class: "sr-tbl" },
            h("thead", null, h("tr", null,
              h("th", null, "Proven Paid Buyer Term (No Organic Rank)"),
              h("th", null, "Page To Build"),
              h("th", { class: "n" }, "Paid Spend"),
              h("th", { class: "n" }, "Paid Orders"),
            )),
            h("tbody", null, ...miss.slice(0, 25).map((r) => h("tr", null,
              h("td", null, h("b", null, r.keyword)),
              h("td", null, badge(r.page_type || "Collection page", "info")),
              h("td", { class: "n" }, fmt.inr(r.paid_spend)),
              h("td", { class: "n" }, String(r.paid_conversions || 0)),
            )))
          )
        )
      : null;

    return K.card({
      id: "sr-overlap-card",
      title: "Paid vs. Organic Cannibalization & CAC-Saver Audit",
      span: 12,
      body: h("div", { class: "sr-stack" },
        h("div", { class: "sr-bar" },
          h("span", { class: "sr-sub sr-grow" }, `Cross-checks Google Ads search spend (${ov.paid_terms_checked || 0} terms) against Search Console & tracked organic ranks (${ov.organic_terms_checked || 0} terms) at $0 cost.`),
          runBtn
        ),
        h("h4", { class: "sr-h4" }, "1. Paying for Clicks You Already Win Organically"),
        cannTbl,
        missTbl ? h("h4", { class: "sr-h4" }, "2. Proven Paid Terms Missing an Organic Collection/Product Page") : null,
        missTbl
      ),
    });
  }

  function settingsDisclose(d) {
    const st = d.settings || {};
    const dfs = d.dataforseo || {};
    const capIn = h("input", { type: "number", step: "1", min: "1", max: "500", class: "field", value: String(st.monthly_cap_usd || 10), "aria-label": "Monthly spend cap USD" });
    const domIn = h("input", { type: "text", class: "field", value: st.domain || "", placeholder: "yourstore.com", "aria-label": "Store domain" });
    const locSel = h("select", { class: "field", "aria-label": "Target market" },
      ...(st.locations || []).map((loc) => h("option", { value: String(loc.code), selected: loc.code === st.location_code || null }, loc.label)));
    const saveBtn = h("button", {
      type: "button",
      class: "btn primary sm",
      disabled: !!S.busy,
      onclick: () => act("/api/desk/seo/research/settings", {
        monthly_cap_usd: Number(capIn.value || 10),
        domain: domIn.value.trim(),
        location_code: Number(locSel.value || 2356),
      }, "set"),
    }, "Save SEO settings");

    return K.disclose({
      summary: "DataForSEO BYOK, Market & Hard Monthly Spend Cap",
      hint: dfs.configured ? `Connected via ${dfs.source}. Hard cap $${Number(st.monthly_cap_usd || 10).toFixed(2)}/mo.` : "Optional: add DATAFORSEO_API_KEY in Settings -> Control Plane (or connect OpenSEO MCP in Connections).",
      meta: dfs.configured ? "Connected" : "Optional BYOK",
      open: S.settingsOpen,
      body: h("div", { class: "sr-set-grid" },
        h("label", null, h("small", null, "Store Domain"), domIn),
        h("label", null, h("small", null, "Target Market"), locSel),
        h("label", null, h("small", null, "Hard Monthly Cap (USD)"), capIn),
        h("div", { class: "sr-set-act" }, saveBtn, h("a", { class: "btn line sm", href: "#connections" }, "Open Connections / MCP"))
      ),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const active = S.tab === "competitors" ? competitorsPanel(d)
      : S.tab === "tracker" ? trackerPanel(d)
      : S.tab === "overlap" ? overlapPanel(d)
      : keywordsPanel(d);
    ROOT.replaceChildren(topTakeaway(d), subTabs(d), active, settingsDisclose(d));
  }

  async function render(el, ctx) {
    ROOT = el;
    CTX = ctx;
    el.classList.add("sr-wrap");
    K.skeleton(el, "dashboard");
    try {
      await load();
      draw();
    } catch (e) {
      K.emptyState(el, { art: "inbox", title: "Could not load SEO Research", hint: (e && e.message) || "Try again." });
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "seo-research",
    label: "Keywords & Competitors",
    icon: ICON,
    render,
    keywords: "seo keywords competitors dataforseo open-seo rank tracker cannibalization collections pdp",
    about: "D2C commercial keyword research, competitor collection spy, money-keyword rank tracking, and paid vs organic overlap with a hard DataForSEO spend cap.",
  });
})();
