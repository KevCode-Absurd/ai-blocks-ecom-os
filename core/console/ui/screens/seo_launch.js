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
    body: "Can Google and AI search find and trust your store? Checks, set-up steps, Search Console, pages to build and threads to answer.",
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
    const say = !d.ran_at ? "Not checked yet. The checks only read your store."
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
      fp.find ? h("div", { class: "sl-sub" }, `Search your code for: ${fp.find}`) : null,
      (fp.where || []).length ? K.details({ title: fp.code ? "Where to paste" : "What to do",
        body: (el) => el.append(h("ol", { class: "sl-where" }, ...fp.where.map((w) => h("li", null, noDash(w))))) },
        fp.code ? "Where to paste" : "What to do") : null,
      fp.code ? h("pre", { class: "sl-pre" }, fp.code) : null,
      h("div", { class: "sl-sub sl-untouched" }, "Nothing was changed on your store.",
        fp.note || fp.untouched ? K.help(noDash([fp.note, fp.untouched].filter(Boolean).join(" "))) : null));
  }

  function checksTab(d) {
    const checks = d.checks || [];
    if (!checks.length) return h("div", { class: "sl-empty" }, h("b", null, "Not checked yet"), h("p", { class: "sl-sub" }, "Takes about 15 seconds.",
      K.help("Reads the home page, a product, a collection, robots.txt and the sitemaps.")));
    const order = { fail: 0, warn: 1, pass: 2 };
    return h("div", { class: "sl-list" }, ...checks.slice().sort((a, b) => order[a.status] - order[b.status]).map((c) => {
      const open = !!S.open[c.id];
      return h("div", { class: ["sl-check", c.status] },
        h("button", { type: "button", class: "sl-check-h", "aria-expanded": open ? "true" : "false", onclick: () => { S.open[c.id] = !open; draw(); } },
          h("span", { class: ["sl-pill", c.status] }, ST[c.status] || c.status),
          h("span", { class: "sl-check-t" }, c.detail ? K.tip(h("b", null, c.title), noDash(c.detail)) : h("b", null, c.title)),
          h("small", { class: "sl-grp" }, c.group)),
        c.fix ? h("div", { class: "sl-fix" }, h("small", null, "How to fix"), K.help(noDash(c.fix))) : null,
        c.status !== "pass" ? fixPack(c.fix_pack) : null,
        open && (c.evidence || []).length ? h("ul", { class: "sl-ev" }, ...c.evidence.map((e) => h("li", null, e))) : null);
    }), (d.sitemap || {}).children && (d.sitemap.children || []).length ? h("p", { class: "sl-sub" }, `Sitemap: ${d.sitemap.urls} URLs in ${d.sitemap.children.length} parts`, K.help(`Sitemap: ${d.sitemap.root}`)) : null,
    h("p", { class: "sl-sub" }, "More checks are on the Technical Audit tab.", K.help("AI bot rules, llms.txt, product schema and price-in-HTML.")));
  }

  function setupTab(d) {
    const w = d.watch || {};
    const groups = {};
    (d.manual || []).forEach((m) => { (groups[m.group] = groups[m.group] || []).push(m); });
    return h("div", { class: "sl-stack" },
      ...Object.entries(groups).map(([g, items]) => K.card({ title: g, span: 12, body: h("div", { class: "sl-steps" }, ...items.map((m) => h("label", { class: ["sl-step", m.done && "done"] },
        h("input", { type: "checkbox", checked: m.done, onchange: (e) => act("/api/desk/seo/launch/manual", { id: m.id, done: e.target.checked }) }),
        h("span", null, h("b", null, m.title, m.how ? K.help(noDash(m.how)) : null), m.done ? h("span", { class: "sl-sub" }, `Done ${when(m.done_at)}`) : null)))) })),
      K.card({ title: "Paste these", help: "Built from your brand's names. Copy each into the place named.", span: 12, body: h("div", { class: "sl-codes" },
        codeLine("Brand regex (Search Console)", w.brand_regex || ""),
        codeLine("Question regex (Search Console)", w.question_regex || ""),
        codeLine("AI assistants regex (GA4 source)", w.ai_regex || "")) }));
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
    const lp = g.last_pull || {};
    const errs = Object.entries(lp.errors || {});
    const reload = async () => { try { await load(); } catch (e) { /* keep the last state */ } draw(); };
    const help = "Search Console and GA4, read only. Replaces the CSV import.";
    if (!g.ready) return K.card({ title: "Google", help, span: 12, body: K.setup.gate(h("div"), "google", { title: "Google not connected", onDone: reload }) });
    const pull = async () => {
      S.busy = "gpull"; draw();
      await act("/api/desk/seo/launch/google_pull", {}, "Pulled from Google.");
      S.busy = ""; draw();
    };
    const props = [g.gsc_property, g.ga4_property && `GA4 ${g.ga4_property}`].filter(Boolean).join(" · ");
    return K.card({ title: "Google", help, span: 12, body: h("div", { class: "sl-stack" },
      h("div", { class: "sl-gstat on" }, h("b", null, "Connected"), props ? h("span", null, props) : null, g.say ? K.help(noDash(g.say)) : null),
      h("div", { class: "sl-row" },
        g.can_pull
          ? h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: pull }, S.busy === "gpull" ? "Pulling..." : "Pull now")
          : h("span", { class: "sl-sub" }, "Add your site to pull."),
        K.setup.button("google", { label: g.can_pull ? "Edit" : "Set up", kind: g.can_pull ? "" : "primary", onDone: reload }),
        h("span", { class: "sl-sub" }, lp.at ? `Last pulled ${when(lp.at)} (${lp.period})` : "Not pulled yet")),
      errs.length ? h("ul", { class: "sl-errs" }, ...errs.map(([k, v]) => h("li", null, `${k === "gsc" ? "Search Console" : "GA4"}: did not pull`, K.help(noDash(v))))) : null) });
  }

  function ga4Card(d) {
    const ga = d.ga4 || {};
    if (!ga.has_data) return null;
    const sm = ga.summary || {};
    return K.card({ title: "Visits from AI assistants (GA4)", help: "Sessions whose source matches the AI assistants regex.", sub: ga.period || "", span: 12, body: h("div", { class: "sl-stack" },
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
    const ta = h("textarea", { class: "sl-ta", placeholder: "Paste Queries.csv from a Search Console export", oninput: (e) => { S.gsc = e.target.value; } });
    ta.value = S.gsc;
    const per = h("input", { class: "field sm", type: "text", placeholder: "Period, e.g. last 28 days", value: S.period, oninput: (e) => { S.period = e.target.value; } });
    const imp = K.details({ title: "Import a Search Console CSV", body: (el) => el.append(h("div", { class: "sl-stack" },
      h("p", { class: "sl-sub" }, "Performance, Search results, Export, Download CSV."), ta,
      h("div", { class: "sl-row" }, per, h("button", { type: "button", class: "btn primary sm", onclick: () => act("/api/desk/seo/launch/gsc", { csv: S.gsc, period: S.period }, "Imported.").then(() => { S.gsc = ""; }) }, "Import")))) },
      w.has_data ? "Import a newer CSV" : "Or import a CSV");
    if (!w.has_data) return h("div", { class: "sl-stack" }, googleCard(d), ga4Card(d), imp);
    const b = w.brand || {}, n = w.non_brand || {};
    const share = (b.impressions + n.impressions) ? Math.round((100 * n.impressions) / (b.impressions + n.impressions)) : 0;
    return h("div", { class: "sl-stack" },
      googleCard(d),
      h("p", { class: "sl-sub" }, `${w.source === "google" ? "From Search Console" : "From a CSV"}${w.period ? `, ${w.period}` : ""}. ${w.queries} queries.`,
        w.imported_at ? K.help(`Updated ${when(w.imported_at)}`) : null),
      h("div", { class: "sl-split" },
        h("div", { class: "sl-box" }, h("small", null, "Brand"), h("b", null, `${b.clicks} clicks`), h("span", { class: "sl-sub" }, `${b.impressions} impressions, ${b.queries} queries`)),
        h("div", { class: "sl-box" }, h("small", null, "Non-brand"), h("b", null, `${n.clicks} clicks`), h("span", { class: "sl-sub" }, `${n.impressions} impressions, ${n.queries} queries`)),
        h("div", { class: "sl-box" }, h("small", null, "Non-brand share of impressions"), h("b", null, `${share}%`), h("span", { class: "sl-sub" }, `${w.top10_non_brand} non-brand queries in the top 10`))),
      K.card({ title: "Page 2 and 3: improve these first", help: "Positions 11 to 30, most impressions first. Google is already testing you here.", span: 12,
        body: qTable(w.striking || [], [["Query", "query"], ["Impressions", "impressions"], ["Clicks", "clicks"], ["Position", "position"]]) }),
      K.card({ title: "Questions Google shows you for", help: "Answer each as an H2 on the right page, or a page of its own.", span: 12,
        body: qTable(w.questions || [], [["Question", "query"], ["Impressions", "impressions"], ["Clicks", "clicks"], ["Position", "position"]]) }),
      ga4Card(d),
      imp);
  }

  function pagesTab(d) {
    const pages = d.pages || [];
    return h("div", { class: "sl-stack" },
      h("p", { class: "sl-sub" }, "Build these in order, top first.",
        K.help("Brand site first, then these pages, then the guides. Each says what, who for and price up top, with one call to action.")),
      h("div", { class: "sl-pages" }, ...pages.map((p) => h("div", { class: "sl-page" },
        h("div", { class: "sl-row" }, h("span", { class: "sl-kind" }, p.kind.replace("_", " ")), h("b", null, p.title), p.why ? K.help(noDash(p.why)) : null),
        h("div", { class: "sl-sub" }, `Wins: "${p.target}" · ${p.url_hint}`),
        h("div", { class: "sl-sub" }, `Markup: ${p.schema}`),
        (p.supporting || []).length ? h("div", { class: "sl-sup" }, h("small", null, "Supporting questions"), h("ul", null, ...p.supporting.map((q) => h("li", null, q)))) : null,
        h("div", { class: "sl-row" }, h("a", { class: "btn sm", href: `#seo-content?type=${encodeURIComponent(p.content_type)}&keyword=${encodeURIComponent(p.target)}` }, "Write it in Content Studio"))))));
  }

  function communityTab(d) {
    const c = d.community || {};
    return h("div", { class: "sl-stack" },
      K.card({ title: "Threads the AIs already read", help: "From the AEO Query Board's last run.", span: 12, body: (c.threads || []).length
        ? h("ul", { class: "sl-links" }, ...c.threads.map((t) => h("li", null, h("a", { href: t.url, target: "_blank", rel: "noopener noreferrer" }, t.title || t.url))))
        : h("p", { class: "sl-sub" }, c.has_run
          ? ["No forum threads in the last run.", K.help("The AIs leaned on publishers, listings and marketplaces. See Sites to reach on the AEO Query Board.")]
          : ["Run the AEO Query Board first.", K.help("Forum and video pages the AIs cite will show here.")]) }),
      (c.forums || []).length ? K.card({ title: "Forums and video sites in AI answers", span: 12, body: h("ul", { class: "sl-links" }, ...c.forums.map((f) => h("li", null, h("b", null, f.site), ` · ${f.query_count} question${f.query_count === 1 ? "" : "s"}, missing you in ${f.missing_count}`))) }) : null,
      h("div", { class: "sl-row" },
        (c.rules || []).length ? K.details({ title: "Rules that keep posts up", body: (el) => el.append(h("ol", { class: "sl-rules" }, ...c.rules.map((r) => h("li", null, r)))) }, "Rules that keep posts up") : null,
        (d.metrics || []).length ? K.details({ title: "What to watch", body: (el) => el.append(h("ul", { class: "sl-rules" }, ...d.metrics.map((m) => h("li", null, m)))) }, "What to watch") : null));
  }

  function draw() {
    const d = S.data;
    if (!d || !ROOT) return;
    const tabs = K.views([
      { value: "checks", label: "Launch checks" },
      { value: "setup", label: `Set-up steps (${d.manual_done}/${(d.manual || []).length})` },
      { value: "watch", label: "Search Console" },
      { value: "pages", label: `Pages to build (${(d.pages || []).length})` },
      { value: "community", label: "Community" },
    ], S.tab, (v) => { S.tab = v; draw(); }, { label: "SEO launch views" });
    const body = S.tab === "setup" ? setupTab(d) : S.tab === "watch" ? watchTab(d) : S.tab === "pages" ? pagesTab(d) : S.tab === "community" ? communityTab(d) : checksTab(d);
    ROOT.replaceChildren(h("div", { class: "sl-wrap" }, header(d), tabs.el, body));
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
