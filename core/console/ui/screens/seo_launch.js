/* SEO launch and watch (#seo-launch, PRD 23): the new-domain checks that matter to a store, the set-up steps only the
   owner can do, a weekly read of Search Console (brand vs non-brand, questions, page 2 and 3), the commercial pages to
   build, and the community threads the AIs already read. Each failed check carries a ready-to-paste fix for the
   store's platform (Copy fix + where to paste); nothing is changed on the store. Search Console and GA4 connect
   directly (Connect Google card, read only); the CSV import still works. API: /api/desk/seo/launch/*.
   Styles: screens/seo_launch.css (prefix sl-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 19c4-1 6-3 7-7l5-5a2 2 0 0 0-3-3l-5 5c-4 1-6 3-7 7z"/><path d="M9 15l-3-3"/></svg>';
  const ABOUT = {
    title: "SEO Launch & Watch",
    body: "The checks that decide whether Google, Bing and the AI search engines can find and trust your store, the set-up steps only you can do, a weekly read of Search Console, the pages to build next and the threads worth answering.",
  };
  const ST = { pass: "Pass", warn: "Fix soon", fail: "Fix now" };
  const S = { data: null, token: 0, tab: "checks", busy: "", gsc: "", period: "", open: {}, gscProp: null, ga4Prop: null };
  let ROOT = null, CTX = null;

  const noDash = (s) => String(s || "").replace(/—/g, " - ");
  const when = (iso) => { if (!iso) return ""; const t = new Date(iso); return isNaN(t) ? "" : t.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); };

  async function load() { S.data = await CTX.api("/api/desk/seo/launch/state", { fresh: true }); }
  async function act(path, body, okMsg) {
    let ok = false;
    try {
      S.data = await CTX.api(path, { method: "POST", body });
      if (okMsg) K.toast(okMsg, "ok");
      ok = true;
    } catch (e) { K.toast(e.message || "That did not work", "err"); }
    draw();
    return ok;
  }

  async function copy(text, label) {
    try { await navigator.clipboard.writeText(text); K.toast(`${label} copied.`, "ok"); }
    catch (e) { K.toast("Copy failed; select it by hand.", "warn"); }
  }
  const codeLine = (label, text) => h("div", { class: "sl-code" }, h("small", null, label), h("code", null, text),
    h("button", { type: "button", class: "btn text sm", onclick: () => copy(text, label) }, "Copy"));

  function header(d) {
    const c = d.check_counts || {};
    const say = !d.ran_at ? "Run the launch checks to read your live store. They only read; nothing is changed."
      : (c.fail ? `${c.fail} thing${c.fail === 1 ? "" : "s"} to fix now and ${c.warn || 0} to fix soon.` : c.warn ? `No blockers. ${c.warn} thing${c.warn === 1 ? "" : "s"} to fix soon.` : "Every launch check passes.");
    return h("div", { class: "sl-head" },
      h("div", { class: "sl-head-l" }, h("div", { class: "sl-say" }, say),
        h("span", { class: "sl-sub" }, `${d.store_url || "No store address"}${d.ran_at ? ` · checked ${when(d.ran_at)}` : ""} · set-up steps done ${d.manual_done}/${(d.manual || []).length}`)),
      h("div", { class: "sl-nums" },
        h("div", { class: "sl-num fail" }, h("b", null, String(c.fail || 0)), h("small", null, "Fix now")),
        h("div", { class: "sl-num warn" }, h("b", null, String(c.warn || 0)), h("small", null, "Fix soon")),
        h("div", { class: "sl-num pass" }, h("b", null, String(c.pass || 0)), h("small", null, "Pass"))),
      h("button", { type: "button", class: "btn primary", disabled: S.busy === "run", onclick: async () => {
        S.busy = "run"; draw();
        await act("/api/desk/seo/launch/run", {}, "Checked the live store.");
        S.busy = ""; draw();
      } }, S.busy === "run" ? "Reading the store..." : d.ran_at ? "Check again" : "Run the launch checks"));
  }

  // A ready-to-paste fix for one failed check: where it goes, the code, and a plain note. Nothing is sent to the store.
  function fixPack(fp) {
    if (!fp) return null;
    return h("div", { class: "sl-pack" },
      h("div", { class: "sl-pack-h" },
        h("small", { class: "sl-pack-l" }, `Fix for ${fp.platform_label || "your site"}`),
        fp.code ? h("button", { type: "button", class: "btn sm", onclick: () => copy(fp.code, "Fix") }, "Copy fix") : null),
      fp.find ? h("div", { class: "sl-sub" }, `Search your theme or code for: ${fp.find}`) : null,
      (fp.where || []).length ? h("div", null,
        h("small", { class: "sl-pack-l" }, fp.code ? "Where to paste" : "What to do"),
        h("ol", { class: "sl-where" }, ...fp.where.map((w) => h("li", null, noDash(w))))) : null,
      fp.code ? h("pre", { class: "sl-pre" }, fp.code) : null,
      fp.note ? h("div", { class: "sl-sub" }, noDash(fp.note)) : null,
      h("div", { class: "sl-sub sl-untouched" }, noDash(fp.untouched || "Nothing was changed on your store.")));
  }

  function checksTab(d) {
    const checks = d.checks || [];
    if (!checks.length) return h("div", { class: "sl-empty" }, h("b", null, "Not checked yet"), h("p", { class: "sl-sub" }, "About 15 seconds. It reads the home page, a product, a collection, robots.txt and the sitemaps."));
    const order = { fail: 0, warn: 1, pass: 2 };
    return h("div", { class: "sl-list" }, ...checks.slice().sort((a, b) => order[a.status] - order[b.status]).map((c) => {
      const open = !!S.open[c.id];
      return h("div", { class: ["sl-check", c.status] },
        h("button", { type: "button", class: "sl-check-h", "aria-expanded": open ? "true" : "false", onclick: () => { S.open[c.id] = !open; draw(); } },
          h("span", { class: ["sl-pill", c.status] }, ST[c.status] || c.status),
          h("span", { class: "sl-check-t" }, h("b", null, c.title), h("span", { class: "sl-sub" }, noDash(c.detail))),
          h("small", { class: "sl-grp" }, c.group)),
        c.fix ? h("div", { class: "sl-fix" }, h("small", null, "Fix"), h("span", null, noDash(c.fix))) : null,
        c.status !== "pass" ? fixPack(c.fix_pack) : null,
        open && (c.evidence || []).length ? h("ul", { class: "sl-ev" }, ...c.evidence.map((e) => h("li", null, e))) : null);
    }), (d.sitemap || {}).children && (d.sitemap.children || []).length ? h("p", { class: "sl-sub" }, `Sitemap: ${d.sitemap.root}, ${d.sitemap.urls} URLs in ${d.sitemap.children.length} child sitemaps.`) : null,
    h("p", { class: "sl-sub" }, "AI bot rules, llms.txt, product schema and price-in-HTML checks are on the Technical Audit tab."));
  }

  function setupTab(d) {
    const w = d.watch || {};
    const groups = {};
    (d.manual || []).forEach((m) => { (groups[m.group] = groups[m.group] || []).push(m); });
    return h("div", { class: "sl-stack" },
      ...Object.entries(groups).map(([g, items]) => K.card({ title: g, span: 12, body: h("div", { class: "sl-steps" }, ...items.map((m) => h("label", { class: ["sl-step", m.done && "done"] },
        h("input", { type: "checkbox", checked: m.done, onchange: (e) => act("/api/desk/seo/launch/manual", { id: m.id, done: e.target.checked }) }),
        h("span", null, h("b", null, m.title), h("span", { class: "sl-sub" }, m.how), m.done ? h("span", { class: "sl-sub" }, `Done ${when(m.done_at)}`) : null)))) })),
      K.card({ title: "Paste these", sub: "Built from your brand's names", span: 12, body: h("div", { class: "sl-codes" },
        codeLine("Brand regex (Search Console > Query > Custom regex)", w.brand_regex || ""),
        codeLine("Question regex (Search Console)", w.question_regex || ""),
        codeLine("AI assistants regex (GA4 channel, Source matches)", w.ai_regex || "")) }));
  }

  function qTable(rows, cols) {
    if (!rows.length) return h("p", { class: "sl-sub" }, "None in this export.");
    return h("div", { class: "sl-tw" }, h("table", { class: "t" },
      h("thead", null, h("tr", null, ...cols.map((c) => h("th", null, c[0])))),
      h("tbody", null, ...rows.map((r) => h("tr", null, ...cols.map((c) => h("td", null, String(r[c[1]] ?? ""))))))));
  }

  const money = (n) => Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: 0 });

  function googleCard(d) {
    const g = d.google || {};
    if (S.gscProp === null) S.gscProp = g.gsc_property || "";
    if (S.ga4Prop === null) S.ga4Prop = g.ga4_property || "";
    const lp = g.last_pull || {};
    const errs = Object.entries(lp.errors || {});
    const gscIn = h("input", { class: "field sm", type: "text", placeholder: "sc-domain:yourstore.com or https://www.yourstore.com/", value: S.gscProp, oninput: (e) => { S.gscProp = e.target.value; } });
    const ga4In = h("input", { class: "field sm", type: "text", placeholder: "A number, e.g. 123456789", value: S.ga4Prop, oninput: (e) => { S.ga4Prop = e.target.value; } });
    const setup = h("details", { class: "sl-setup" }, h("summary", null, "How to set it up"),
      h("ol", { class: "sl-rules" }, ...(g.steps || []).map((x) => h("li", null, noDash(x)))),
      h("p", { class: "sl-sub" }, `Names to use in the brand's .env: ${(g.env_names || []).join(", ")}. The values stay in that file and never show here.`));
    setup.open = !g.ready;
    const save = async () => {
      S.busy = "gsave"; draw();
      const ok = await act("/api/desk/seo/launch/google_settings", { gsc_property: S.gscProp.trim(), ga4_property: S.ga4Prop.trim() }, "Saved.");
      if (ok) { S.gscProp = null; S.ga4Prop = null; }
      S.busy = ""; draw();
    };
    const pull = async () => {
      S.busy = "gpull"; draw();
      await act("/api/desk/seo/launch/google_pull", {}, "Pulled from Google.");
      S.busy = ""; draw();
    };
    return K.card({ title: "Connect Google", sub: "Search Console and GA4, read only. No more CSV pasting.", span: 12, body: h("div", { class: "sl-stack" },
      h("div", { class: ["sl-gstat", g.ready ? "on" : "off"] }, h("b", null, g.ready ? "Connected" : "Not connected"), h("span", null, noDash(g.say))),
      (g.missing || []).length ? h("ul", { class: "sl-rules" }, ...g.missing.map((m) => h("li", null, noDash(m)))) : null,
      h("div", { class: "sl-gform" },
        h("label", { class: "sl-fl" }, h("small", null, "Search Console property"), gscIn),
        h("label", { class: "sl-fl" }, h("small", null, "GA4 property id (Admin > Property details)"), ga4In)),
      h("div", { class: "sl-row" },
        h("button", { type: "button", class: "btn sm", disabled: !!S.busy, onclick: save }, S.busy === "gsave" ? "Saving..." : "Save"),
        h("button", { type: "button", class: "btn primary sm", disabled: !g.can_pull || !!S.busy, title: g.can_pull ? null : "Connect Google and save a property first", onclick: pull },
          S.busy === "gpull" ? "Pulling..." : "Pull now"),
        h("span", { class: "sl-sub" }, lp.at ? `Last pulled ${when(lp.at)} (${lp.period})` : "Not pulled yet")),
      errs.length ? h("ul", { class: "sl-errs" }, ...errs.map(([k, v]) => h("li", null, `${k === "gsc" ? "Search Console" : "GA4"}: ${noDash(v)}`))) : null,
      setup) });
  }

  function ga4Card(d) {
    const ga = d.ga4 || {};
    if (!ga.has_data) return null;
    const sm = ga.summary || {};
    return K.card({ title: "Visits from AI assistants (GA4)", sub: `${ga.period || ""} · sessions whose source matches the AI assistants regex`, span: 12, body: h("div", { class: "sl-stack" },
      h("div", { class: "sl-split" },
        h("div", { class: "sl-box" }, h("small", null, "AI sessions"), h("b", null, money(sm.ai_sessions)), h("span", { class: "sl-sub" }, `${sm.ai_share || 0}% of ${money(sm.sessions)} sessions`)),
        h("div", { class: "sl-box" }, h("small", null, "Conversions from AI"), h("b", null, money(sm.ai_conversions)), h("span", { class: "sl-sub" }, "Key events in GA4")),
        h("div", { class: "sl-box" }, h("small", null, "Revenue from AI"), h("b", null, money(sm.ai_revenue)), h("span", { class: "sl-sub" }, "In your GA4 currency"))),
      (sm.by_source || []).length
        ? qTable(sm.by_source, [["Source", "source"], ["Sessions", "sessions"], ["Conversions", "conversions"], ["Revenue", "revenue"]])
        : h("p", { class: "sl-sub" }, "No visits from AI assistants in these dates yet."),
      (sm.top_pages || []).length ? h("div", null, h("small", { class: "sl-pack-l" }, "Pages AI visitors land on"),
        qTable(sm.top_pages, [["Landing page", "landing_page"], ["Sessions", "sessions"]])) : null) });
  }

  function watchTab(d) {
    const w = d.watch || {};
    const ta = h("textarea", { class: "sl-ta", placeholder: "Search Console > Performance > Search results > Export > Download CSV. Open Queries.csv and paste it here.", oninput: (e) => { S.gsc = e.target.value; } });
    ta.value = S.gsc;
    const per = h("input", { class: "field sm", type: "text", placeholder: "Period, e.g. last 28 days to 10 Dec", value: S.period, oninput: (e) => { S.period = e.target.value; } });
    const imp = K.card({ title: w.has_data ? "Or import a newer CSV export" : "Or import a Search Console CSV", span: 12, body: h("div", { class: "sl-stack" }, ta,
      h("div", { class: "sl-row" }, per, h("button", { type: "button", class: "btn primary sm", onclick: () => act("/api/desk/seo/launch/gsc", { csv: S.gsc, period: S.period }, "Imported.").then(() => { S.gsc = ""; }) }, "Import"))) });
    if (!w.has_data) return h("div", { class: "sl-stack" }, googleCard(d), ga4Card(d), imp, h("p", { class: "sl-sub" }, "Once pulled or imported: brand vs non-brand, the questions Google already tests you for, and the queries on page 2 and 3 that one better page could lift."));
    const b = w.brand || {}, n = w.non_brand || {};
    const share = (b.impressions + n.impressions) ? Math.round((100 * n.impressions) / (b.impressions + n.impressions)) : 0;
    return h("div", { class: "sl-stack" },
      googleCard(d),
      h("p", { class: "sl-sub" }, `${w.source === "google" ? "From Search Console directly" : "From a CSV import"}${w.period ? `, ${w.period}` : ""}${w.imported_at ? `, updated ${when(w.imported_at)}` : ""}. ${w.queries} queries.`),
      h("div", { class: "sl-split" },
        h("div", { class: "sl-box" }, h("small", null, "Brand"), h("b", null, `${b.clicks} clicks`), h("span", { class: "sl-sub" }, `${b.impressions} impressions, ${b.queries} queries`)),
        h("div", { class: "sl-box" }, h("small", null, "Non-brand"), h("b", null, `${n.clicks} clicks`), h("span", { class: "sl-sub" }, `${n.impressions} impressions, ${n.queries} queries`)),
        h("div", { class: "sl-box" }, h("small", null, "Non-brand share of impressions"), h("b", null, `${share}%`), h("span", { class: "sl-sub" }, `${w.top10_non_brand} non-brand queries in the top 10`))),
      K.card({ title: "Page 2 and 3: improve these pages first", sub: "Positions 11 to 30, most impressions first. Google is already testing you here.", span: 12,
        body: qTable(w.striking || [], [["Query", "query"], ["Impressions", "impressions"], ["Clicks", "clicks"], ["Position", "position"]]) }),
      K.card({ title: "Questions Google already shows you for", sub: "Each one is an H2 on the right page, or a page of its own.", span: 12,
        body: qTable(w.questions || [], [["Question", "query"], ["Impressions", "impressions"], ["Clicks", "clicks"], ["Position", "position"]]) }),
      ga4Card(d),
      imp);
  }

  function pagesTab(d) {
    const pages = d.pages || [];
    return h("div", { class: "sl-stack" },
      h("p", { class: "sl-sub" }, "Order: brand site first, then these commercial pages, then the guides that support them. Each page says what it is, who it is for and what it costs in the first screen, has one call to action, and links to the others. Write them in Content Studio."),
      h("div", { class: "sl-pages" }, ...pages.map((p) => h("div", { class: "sl-page" },
        h("div", { class: "sl-row" }, h("span", { class: "sl-kind" }, p.kind.replace("_", " ")), h("b", null, p.title)),
        h("div", { class: "sl-sub" }, `Wins: "${p.target}" · ${p.url_hint}`),
        h("div", null, noDash(p.why)),
        h("div", { class: "sl-sub" }, `Markup: ${p.schema}`),
        (p.supporting || []).length ? h("div", { class: "sl-sup" }, h("small", null, "Supporting questions"), h("ul", null, ...p.supporting.map((q) => h("li", null, q)))) : null,
        h("div", { class: "sl-row" }, h("a", { class: "btn sm", href: `#seo-content?type=${encodeURIComponent(p.content_type)}&keyword=${encodeURIComponent(p.target)}` }, "Write it in Content Studio"))))));
  }

  function communityTab(d) {
    const c = d.community || {};
    return h("div", { class: "sl-stack" },
      K.card({ title: "Threads the AIs already read", sub: "From the AEO Query Board's last run", span: 12, body: (c.threads || []).length
        ? h("ul", { class: "sl-links" }, ...c.threads.map((t) => h("li", null, h("a", { href: t.url, target: "_blank", rel: "noopener noreferrer" }, t.title || t.url))))
        : h("p", { class: "sl-sub" }, c.has_run
          ? "No forum threads in the last run's answers. The AIs leaned on publishers, listings and marketplaces instead (see Sites to reach on the AEO Query Board)."
          : "Run the AEO Query Board first. Forum and video pages the AIs cite will show here.") }),
      (c.forums || []).length ? K.card({ title: "Forums and video sites in AI answers", span: 12, body: h("ul", { class: "sl-links" }, ...c.forums.map((f) => h("li", null, h("b", null, f.site), ` · ${f.query_count} question${f.query_count === 1 ? "" : "s"}, missing you in ${f.missing_count}`))) }) : null,
      K.card({ title: "Rules that keep posts up", span: 12, body: h("ol", { class: "sl-rules" }, ...(c.rules || []).map((r) => h("li", null, r))) }),
      K.card({ title: "What to watch", span: 12, body: h("ul", { class: "sl-rules" }, ...(d.metrics || []).map((m) => h("li", null, m))) }));
  }

  function draw() {
    const d = S.data;
    if (!d || !ROOT) return;
    const tabs = K.seg([
      { value: "checks", label: "Launch checks" },
      { value: "setup", label: `Set-up steps (${d.manual_done}/${(d.manual || []).length})` },
      { value: "watch", label: "Search Console" },
      { value: "pages", label: `Pages to build (${(d.pages || []).length})` },
      { value: "community", label: "Community" },
    ], S.tab, (v) => { S.tab = v; draw(); });
    const body = S.tab === "setup" ? setupTab(d) : S.tab === "watch" ? watchTab(d) : S.tab === "pages" ? pagesTab(d) : S.tab === "community" ? communityTab(d) : checksTab(d);
    ROOT.replaceChildren(h("div", { class: "sl-wrap" }, header(d), h("div", null, tabs.el), body));
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try { await load(); } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load SEO launch", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "seo-launch", label: "SEO Launch & Watch", icon: ICON, render, about: ABOUT.body,
    keywords: "seo launch canonical redirect sitemap lastmod schema organization sameAs favicon fix pack copy fix search console connect google ga4 ai sessions brand regex questions striking distance bing indexnow ai assistants reddit community pages",
  });
})();
