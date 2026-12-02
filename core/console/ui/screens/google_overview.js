/* Google Ads Overview (#google-overview): Search, PMax, Standard Shopping, Demand Gen & GA4 Search Bridge.
   Styles: screens/google_overview.css (prefix gad-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt, dates } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5 5"/><path d="M8.5 11.5 10 9.5l1.5 1.5 2-2.5"/></svg>';
  const REV_MODE_KEY = "aib-google-rev-mode";
  const DASH = fmt.num(null);
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const noEmDash = (s) => String(s || "").replace(/\u2014/g, " - ");
  const reqDates = (r) => (r && r.live && r.asked ? { from: r.asked.from, to: r.asked.to } : { from: r.from, to: r.to });
  const fmtPctRaw = (v, d = 2) => (ok(v) ? (+v).toFixed(d).replace(/\.0+$/, "") + "%" : DASH);

  const CSV_KINDS = [
    { value: "campaigns", label: "Campaigns Report (campaigns.csv)" },
    { value: "search_terms", label: "Search Terms Report (search_terms.csv)" },
    { value: "keywords", label: "Keywords Report (keywords.csv)" },
    { value: "ads_assets", label: "Ads / RSA Assets Report (ads_assets.csv)" },
    { value: "feed", label: "Merchant Center Feed (feed.csv)" },
  ];

  const TYPE_LABELS = {
    standard_shopping: "Standard Shopping",
    pmax: "Performance Max",
    demand_gen: "Demand Gen",
    search_brand: "Brand Search",
    search_nonbrand: "Non-Brand Search",
  };

  const STACK_PREVIEW = [
    { bucket: "standard_shopping", label: "Standard Shopping", role: "Precision SKU bid & margin-tier control" },
    { bucket: "pmax", label: "Performance Max", role: "Multi-surface discovery with strict brand exclusions" },
    { bucket: "demand_gen", label: "Demand Gen", role: "Feed-powered YouTube, Discover & Shorts mid-funnel" },
    { bucket: "search_brand", label: "Brand Search", role: "High-intent brand defense kept isolated from PMax" },
    { bucket: "search_nonbrand", label: "Non-Brand Search", role: "4-tier incremental search acquisition" },
  ];

  const S = {
    revMode: UI.store.get(REV_MODE_KEY) === "overall" ? "overall" : "platform",
    typeFilter: "all",
    campQuery: "",
    busySync: false,
    token: 0,
  };

  function getRevMode() {
    const saved = UI.store.get(REV_MODE_KEY);
    return saved === "overall" ? "overall" : "platform";
  }

  function setRevMode(mode) {
    const clean = mode === "overall" ? "overall" : "platform";
    S.revMode = clean;
    UI.store.set(REV_MODE_KEY, clean);
    return clean;
  }

  async function copyText(text, label = "Command") {
    const val = noEmDash(text);
    try {
      await navigator.clipboard.writeText(val);
      K.toast(`${label} copied.`, "ok");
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

  function statusChip(status) {
    if (status === "connected") return K.chip("Connected", "good");
    if (status === "ga4_only") return K.chip("GA4 Connected · Google Ads Pending", "attention");
    return K.chip("Not connected", "neutral");
  }

  function rangeBar(ctx, d) {
    const rd = reqDates(ctx.range || {});
    const metaText = rd.from && rd.to
      ? (rd.from === rd.to
        ? fmt.date(rd.from, { year: true })
        : `${fmt.range(rd.from, rd.to)} (${dates.days(rd.from, rd.to)}d)`)
      : null;
    return K.quickRangeBar(ctx, { metaText, showRefresh: false });
  }

  function openConnectModal(d, onDone) {
    const conn = d.connection || {};
    const cidIn = h("input", {
      class: "field sm",
      type: "text",
      value: conn.customer_id || "",
      placeholder: "e.g. 123-456-7890",
      autocomplete: "off",
    });
    const routeSel = h("select", { class: "field sm" },
      h("option", { value: "api", selected: (conn.route || "api") === "api" || null }, "Read-only Google Ads API (GAQL)"),
      h("option", { value: "csv", selected: conn.route === "csv" || null }, "Google Ads CSV Exports"));
    const histIn = h("input", { class: "field sm num", type: "number", min: "1", max: "1095", value: String(conn.history_days || 365) });
    const lookIn = h("input", { class: "field sm num", type: "number", min: "1", max: "90", value: String(conn.lookback_days || 30) });

    const slots = conn.env_slots || [
      { name: "GOOGLE_ADS_DEVELOPER_TOKEN", set: false, required: true },
      { name: "GOOGLE_ADS_CLIENT_ID", set: false, required: true },
      { name: "GOOGLE_ADS_CLIENT_SECRET", set: false, required: true },
      { name: "GOOGLE_ADS_REFRESH_TOKEN", set: false, required: true },
      { name: "GOOGLE_ADS_LOGIN_CUSTOMER_ID", set: false, required: false },
    ];
    const secInputs = {};
    const secRows = slots.map((sl) => {
      const inp = h("input", {
        class: "field sm",
        type: sl.name.endsWith("ID") ? "text" : "password",
        autocomplete: "new-password",
        placeholder: sl.set ? "Already set in .env (leave blank to keep)" : `Paste ${sl.name}`,
      });
      secInputs[sl.name] = inp;
      return h("label", { class: "gad-fl" },
        h("span", null, sl.name, " ", h("small", { class: "muted" }, sl.set ? "(set)" : (sl.required ? "(required for API)" : "(optional MCC)"))),
        inp);
    });

    UI.modal({
      title: "Connect Google Ads",
      body(el) {
        el.append(h("div", { class: "gad-form" },
          h("div", { class: "gad-note-box" },
            "Read-only GAQL connector. Customer ID and sync windows save to connections.yaml; OAuth secrets write strictly to this brand's local .env file."),
          h("div", { class: "gad-form-grid" },
            h("label", { class: "gad-fl" }, h("span", null, "Google Ads Customer ID"), cidIn),
            h("label", { class: "gad-fl" }, h("span", null, "Ingestion Route"), routeSel),
            h("label", { class: "gad-fl" }, h("span", null, "History Days"), histIn),
            h("label", { class: "gad-fl" }, h("span", null, "Lookback Days"), lookIn)),
          h("div", { class: "gad-form-grid" }, ...secRows)));
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Save Connection",
          kind: "primary",
          async onClick() {
            const secrets = {};
            for (const [k, inp] of Object.entries(secInputs)) {
              const v = inp.value.trim();
              if (v) secrets[k] = v;
            }
            const body = {
              route: routeSel.value,
              customer_id: cidIn.value.trim(),
              history_days: Number(histIn.value || 365),
              lookback_days: Number(lookIn.value || 30),
            };
            if (Object.keys(secrets).length) body.secrets = secrets;
            try {
              const res = await UI.api("/api/desk/google/connect", { method: "POST", body });
              K.toast(noEmDash(res.notice || "Saved Google Ads connection."), "ok", { ms: 5000 });
              if (onDone) await onDone();
              return true;
            } catch (e) {
              K.toast(e.message || "Could not save Google Ads connection.", "err");
              return false;
            }
          },
        },
      ],
    });
  }

  function openImportCsvModal(d, onDone, defaultKind = "campaigns") {
    const files = (d.connection && d.connection.files) || {};
    const kindSel = h("select", { class: "field sm" },
      CSV_KINDS.map((k) => h("option", { value: k.value, selected: k.value === defaultKind || null }, k.label)));
    const statusHint = h("small", { class: "muted" });
    const fileIn = h("input", { class: "field", type: "file", accept: ".csv,.tsv,.txt" });
    const pasteTa = h("textarea", { class: "gad-ta", placeholder: "Or paste CSV / TSV rows copied from Google Ads UI or Merchant Center..." });

    const updateHint = () => {
      const info = files[kindSel.value];
      if (info && info.exists) {
        statusHint.textContent = `Currently loaded: ${fmt.num(info.rows)} rows in ${info.path}`;
      } else {
        statusHint.textContent = `Target file: inputs/google_ads/${kindSel.value}.csv (not imported yet)`;
      }
    };
    kindSel.addEventListener("change", updateHint);
    updateHint();

    fileIn.addEventListener("change", async () => {
      const f = fileIn.files && fileIn.files[0];
      if (!f) return;
      try {
        pasteTa.value = await f.text();
      } catch (e) {
        K.toast("Could not read selected file.", "err");
      }
    });

    UI.modal({
      title: "Import Google Ads CSV",
      body(el) {
        el.append(h("div", { class: "gad-form" },
          h("div", { class: "gad-note-box" },
            "Google Ads UI banner headers, summary Total rows, currency symbols, and commas are normalized automatically. Campaigns CSV also mirrors into channel spend and warehouse tables."),
          h("label", { class: "gad-fl" }, h("span", null, "Report Type"), kindSel, statusHint),
          h("label", { class: "gad-fl" }, h("span", null, "Choose CSV File"), fileIn),
          h("label", { class: "gad-fl" }, h("span", null, "CSV Content (Paste Fallback)"), pasteTa)));
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Import CSV",
          kind: "primary",
          async onClick() {
            let csvText = pasteTa.value;
            if (!csvText.trim() && fileIn.files && fileIn.files[0]) {
              csvText = await fileIn.files[0].text();
            }
            if (!csvText.trim()) {
              K.toast("Select a CSV file or paste CSV content first.", "warn");
              return false;
            }
            try {
              const res = await UI.api("/api/desk/google/import_csv", {
                method: "POST",
                body: { kind: kindSel.value, csv_text: csvText },
              });
              K.toast(`Imported ${fmt.num(res.rows || 0)} ${kindSel.value} rows into ${res.path}.`, "ok", { ms: 5000 });
              if (onDone) await onDone();
              return true;
            } catch (e) {
              K.toast(e.message || "CSV import failed.", "err");
              return false;
            }
          },
        },
      ],
    });
  }

  function openGa4GuideDrawer(d) {
    const slug = d.brand || "<brand>";
    const ga4 = d.ga4_bridge || {};
    const cmdJs = `python -m core.connect.ga4_ingest clients/${slug} --browser-js`;
    const cmdLand = `python -m core.connect.ga4_ingest clients/${slug}`;
    const cmdLoad = `python -m core.connect.ga4_ingest clients/${slug} --load`;

    UI.drawer({
      title: "GA4 Search Bridge Guide",
      sub: ga4.connected ? `Connected (${ga4.date_min || ""} to ${ga4.date_max || ""})` : "Not connected yet",
      tags: [{ label: ga4.connected ? "GA4 Telemetry Active" : "Pending Setup", kind: ga4.connected ? "pos" : "hold" }],
      width: 560,
      body(el) {
        el.append(h("div", { style: { display: "grid", gap: "14px" } },
          h("div", { class: "gad-note-box" },
            ga4.connected
              ? `GA4 has ${fmt.num(ga4.site_baseline?.sessions)} sitewide sessions and ${fmt.num(ga4.google_search?.sessions)} Google Search sessions (${fmt.num(ga4.google_search?.purchases)} purchases). Re-run anytime to refresh.`
              : "Pull read-only aggregate GA4 traffic and Google Search landing page conversion metrics from a signed-in Google Analytics 4 tab. PII and click IDs are stripped automatically."),
          h("div", { class: "gad-code-box" },
            h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" } },
              h("strong", { style: { fontSize: "12.5px" } }, "1. Generate Browser Pull Script"),
              h("button", { type: "button", class: "btn line sm", onclick: () => copyText(cmdJs, "Command") }, "Copy")),
            h("pre", null, cmdJs)),
          h("div", { class: "gad-note-box" },
            "2. Open analytics.google.com on the brand's GA4 property (#/a<account>p<property>/...), run the generated browser JS in DevTools, wait for window.__aibGa4.done === true, and save window.__aibGa4.text into ",
            h("code", null, `clients/${slug}/inputs/source/ga4_pull.txt`),
            "."),
          h("div", { class: "gad-code-box" },
            h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px" } },
              h("strong", { style: { fontSize: "12.5px" } }, "3. Land CSVs & Load DuckDB Warehouse"),
              h("button", { type: "button", class: "btn line sm", onclick: () => copyText(`${cmdLand}\n${cmdLoad}`, "Commands") }, "Copy")),
            h("pre", null, `${cmdLand}\n${cmdLoad}`))));
      },
    });
  }

  function buildTakeaway(d, ctx) {
    const k = d.kpis || {};
    const store = d.store_context || {};
    const hasGoogle = !!d.has_google_ads;
    const overall = S.revMode === "overall";
    const hidden = !!(d.money_hidden || UI.moneyHidden);

    let numbers;
    if (overall) {
      numbers = [
        {
          id: "gad-ov-rev",
          label: K.label("Store revenue", "Total store sales across all channels in this window."),
          num: ok(store.store_revenue) ? store.store_revenue : null,
          value: ok(store.store_revenue) ? undefined : DASH,
          fmt: (v) => fmt.inr(v),
          sub: hasGoogle && ok(k.conversion_value)
            ? `${fmt.inr(k.conversion_value)} Google attributed`
            : "Google Ads not connected",
        },
        {
          id: "gad-ov-ord",
          label: K.label("Store orders", "All store orders placed across paid, organic, and direct channels."),
          num: ok(store.store_orders) ? store.store_orders : null,
          value: ok(store.store_orders) ? undefined : DASH,
          fmt: fmt.num,
          sub: ok(store.store_aov) ? `AOV ${fmt.inr(store.store_aov)} · all channels` : "All store channels",
        },
        {
          id: "gad-ov-spend",
          label: "Google spend",
          num: hasGoogle && ok(k.spend) ? k.spend : null,
          value: hasGoogle && ok(k.spend) ? undefined : DASH,
          fmt: (v) => fmt.inr(v),
          good: "none",
          sub: hasGoogle
            ? (ok(store.store_mer) ? `Blended MER ${fmt.roas(store.store_mer, { exact: true })}` : "Google Ads spend")
            : "Connect Google Ads",
        },
        {
          id: "gad-ov-roas",
          label: "Google ROAS",
          value: hasGoogle && ok(k.roas) ? fmt.roas(k.roas, { exact: true }) : DASH,
          sub: hasGoogle ? "Google conv value / spend" : "Connect Google Ads",
        },
        {
          id: "gad-ov-droas",
          label: K.label("Store / Google", "Overall store revenue divided by Google Ads spend (contextual only)."),
          value: hasGoogle && ok(k.display_roas) ? fmt.roas(k.display_roas, { exact: true }) : DASH,
          sub: hasGoogle ? "Store rev / Google spend" : "Connect Google Ads",
        },
        {
          id: "gad-ov-conv",
          label: "Conversions",
          num: hasGoogle && ok(k.conversions) ? k.conversions : null,
          value: hasGoogle && ok(k.conversions) ? undefined : DASH,
          fmt: fmt.num,
          sub: hasGoogle
            ? (ok(k.clicks) ? `${fmt.num(k.clicks)} Google clicks` : "Google attributed")
            : "Connect Google Ads",
        },
      ];
    } else {
      const cpcStr = hasGoogle && ok(k.cpc) ? fmt.inr(k.cpc) : DASH;
      const ctrStr = hasGoogle && ok(k.ctr) ? fmtPctRaw(k.ctr, 2) : DASH;
      numbers = [
        {
          id: "gad-spend",
          label: "Google spend",
          num: hasGoogle && ok(k.spend) ? k.spend : null,
          value: hasGoogle && ok(k.spend) ? undefined : DASH,
          fmt: (v) => fmt.inr(v),
          good: "none",
          sub: hasGoogle ? (ok(k.cpa) ? `CPA ${fmt.inr(k.cpa)}` : "Google paid spend") : "Connect Google Ads",
        },
        {
          id: "gad-rev",
          label: "Google revenue",
          num: hasGoogle && ok(k.conversion_value) ? k.conversion_value : null,
          value: hasGoogle && ok(k.conversion_value) ? undefined : DASH,
          fmt: (v) => fmt.inr(v),
          sub: hasGoogle
            ? (ok(store.store_revenue) ? `${fmt.inr(store.store_revenue)} overall store` : "Conversion value")
            : "Connect Google Ads",
        },
        {
          id: "gad-roas",
          label: "Google ROAS",
          value: hasGoogle && ok(k.roas) ? fmt.roas(k.roas, { exact: true }) : DASH,
          sub: hasGoogle
            ? (!hidden && ok(store.breakeven_roas) ? `b/e ${fmt.roas(store.breakeven_roas, { exact: true })}` : "conv value / spend")
            : "Connect Google Ads",
        },
        {
          id: "gad-poas",
          label: K.label("Margin POAS", "Estimated Google conversion gross profit divided by Google Ads spend."),
          num: null,
          value: hidden ? undefined : (hasGoogle && ok(k.poas) ? fmt.roas(k.poas, { exact: true }) : DASH),
          sub: hidden
            ? undefined
            : (hasGoogle
              ? (ok(k.margin_adjusted_profit) ? `${fmt.inr(k.margin_adjusted_profit, { sign: true })} net` : "Gross profit / spend")
              : "Connect Google Ads"),
        },
        {
          id: "gad-conv",
          label: "Conversions",
          num: hasGoogle && ok(k.conversions) ? k.conversions : null,
          value: hasGoogle && ok(k.conversions) ? undefined : DASH,
          fmt: fmt.num,
          sub: hasGoogle ? (ok(k.cpa) ? `CPA ${fmt.inr(k.cpa)}` : "Google conversions") : "Connect Google Ads",
        },
        {
          id: "gad-cpc-ctr",
          label: "CPC / CTR",
          value: hasGoogle && (ok(k.cpc) || ok(k.ctr)) ? `${cpcStr} / ${ctrStr}` : DASH,
          sub: hasGoogle ? (ok(k.clicks) ? `${fmt.num(k.clicks)} clicks` : "Avg CPC / CTR") : "Connect Google Ads",
        },
      ];
    }

    let verdict = "neutral";
    let status = "Not connected";
    if (d.status === "connected") {
      status = overall ? "Overall store context" : "Google Ads connected";
      if (!hidden && ok(k.poas)) {
        verdict = +k.poas >= 1 ? "good" : "attention";
        status = +k.poas >= 1 ? "Profitable on POAS" : "Below 1.0x POAS";
      } else if (ok(k.roas)) {
        verdict = "good";
      }
    } else if (d.status === "ga4_only") {
      verdict = "attention";
      status = "GA4 active · Google Ads pending";
    }

    return K.takeaway({
      id: "gad-takeaway",
      metricsKey: `google-overview-${S.revMode}`,
      verdict,
      status,
      say: hasGoogle
        ? `Google Ads ${d.from} to ${d.to} (${S.revMode === "overall" ? "Overall store comparison" : "Google attributed"}).`
        : "Google Ads is not connected yet. Zero spend/ROAS numbers are fabricated.",
      max: 6,
      numbers,
      tools: [
        h("a", { class: "btn line sm", href: "#google-keywords" }, "Keywords ->"),
        h("a", { class: "btn line sm", href: "#google-audit" }, "Feed & Bidding ->"),
      ],
    });
  }

  function onboardingCard(d, ctx, reload) {
    if (d.has_google_ads) return null;
    const guide = d.empty_state_guide || {};
    const steps = guide.steps || [];

    const launch = (title, desc, cta, hash) => h("button", {
      type: "button",
      class: "gad-launch",
      onclick: () => ctx.go(hash),
    },
      h("b", null, title),
      h("span", null, desc),
      h("em", null, cta));

    return K.card({
      id: "gad-onboarding",
      title: "Connect Google Ads or Upload CSV",
      span: 12,
      sub: d.status === "ga4_only" ? "GA4 Search active" : "Pre-launch & offline ready",
      body: h("div", { class: "gad-onboard" },
        h("div", { class: "gad-onboard-head" },
          h("div", { class: "gad-onboard-copy" },
            h("h3", null, noEmDash(guide.title || "Connect Google Ads or import reports to unlock live KPIs")),
            h("p", null, "All Google Ads spend, ROAS, clicks, and conversions remain blank until real data arrives. Meanwhile, you can run Brand-Brain-grounded keyword blueprints, headline audits, Merchant Center title optimization, and RSA copy drafting right now.")),
          h("div", { class: "gad-onboard-acts" },
            h("button", { type: "button", class: "btn primary sm", onclick: () => openConnectModal(d, reload) }, "Connect Google Ads"),
            h("button", { type: "button", class: "btn line sm", onclick: () => openImportCsvModal(d, reload, "campaigns") }, "Import CSV"),
            h("button", { type: "button", class: "btn line sm", onclick: () => openGa4GuideDrawer(d) }, "Pull GA4 Guide"))),
        steps.length ? h("div", { class: "gad-steps" }, steps.map((st) => h("div", { class: "gad-step" },
          h("b", null, noEmDash(st.label)),
          h("small", null, noEmDash(st.detail))))) : null,
        h("div", { class: "gad-launchers" },
          launch("Generate 4-Tier Keyword Blueprint", "Build transactional, comparison, problem-aware, competitor & brand defense lists from Brand Brain.", "Open #google-keywords ->", "google-keywords"),
          launch("Audit Past Headlines & Feed Titles", "Check RSA 30/90 char limits, angle coverage & front-load 70-char Shopping titles.", "Open #google-audit ->", "google-audit"),
          launch("Draft Google RSA Copy", "Generate 15 headlines, 4 descriptions, sitelinks & callouts grounded in Brand Brain.", "Open #creative-google ->", "creative-google"))),
    });
  }

  function ga4BridgeCard(d) {
    const gb = d.ga4_bridge || {};
    if (!gb.connected) {
      return K.card({
        id: "gad-ga4",
        title: "GA4 Google Search & Funnel Bridge",
        span: 12,
        tools: [K.chip("GA4 Telemetry", "neutral")],
        body: K.emptyState(null, {
          art: "plug",
          title: "GA4 not connected yet",
          hint: "Pull read-only GA4 telemetry from a signed-in Google Analytics 4 tab to see real Google Search sessions, funnel events, and landing page conversion rates.",
          action: { label: "Connect GA4 Guide", onClick: () => openGa4GuideDrawer(d) },
        }),
      });
    }

    const gs = gb.google_search || {};
    const cpc = gb.google_cpc || {};
    const org = gb.google_organic || {};
    const site = gb.site_baseline || {};
    const lps = gb.top_landing_pages || [];

    const stat = (lbl, val, sub) => h("div", { class: "gad-stat" },
      h("span", null, lbl),
      h("b", { class: "num" }, val),
      sub ? h("small", { class: "num" }, sub) : null);

    const lpTable = lps.length
      ? h("div", { class: "gad-tw", style: { marginTop: "12px" } },
        h("table", { class: "led gad-tbl" },
          h("thead", null, h("tr", null,
            h("th", null, "Top Search / Landing Page"),
            h("th", null, "Source / Medium"),
            h("th", { class: "n" }, "Sessions"),
            h("th", { class: "n" }, "Engaged"),
            h("th", { class: "n" }, "Eng. Rate"),
            h("th", { class: "n" }, "Purchases"),
            h("th", { class: "n" }, "GA4 Rev"),
            h("th", { class: "n" }, "CVR"))),
          h("tbody", null, lps.map((lp) => h("tr", null,
            h("td", null, h("b", null, noEmDash(lp.landing_page || "/"))),
            h("td", null, noEmDash(lp.source_medium || lp.channel || DASH)),
            h("td", { class: "n num" }, fmt.num(lp.sessions)),
            h("td", { class: "n num" }, fmt.num(lp.engaged_sessions)),
            h("td", { class: "n num" }, fmtPctRaw(lp.engagement_rate, 1)),
            h("td", { class: "n num" }, fmt.num(lp.purchases)),
            h("td", { class: "n num" }, fmt.inr(lp.revenue)),
            h("td", { class: "n num" }, fmtPctRaw(lp.cvr, 2)))))))
      : h("p", { class: "muted", style: { marginTop: "10px", fontSize: "12px" } }, "No GA4 landing_pages rows landed yet.");

    return K.card({
      id: "gad-ga4",
      title: "GA4 Google Search & Funnel Bridge",
      span: 12,
      sub: gb.date_min && gb.date_max ? `${fmt.date(gb.date_min)} to ${fmt.date(gb.date_max)}` : "Real GA4 window",
      tools: [
        K.chip("GA4 Telemetry", "good"),
        h("button", { type: "button", class: "btn line sm", onclick: () => openGa4GuideDrawer(d) }, "GA4 Pull Guide"),
      ],
      body: h("div", null,
        h("div", { class: "gad-ga4-grid" },
          stat("Google Search Sessions", fmt.num(gs.sessions), `${fmtPctRaw(gs.engagement_rate, 1)} engaged`),
          stat("Add to Carts", fmt.num(gs.add_to_carts), "Google Search funnel"),
          stat("Checkouts", fmt.num(gs.checkouts), "Google Search funnel"),
          stat("Search Purchases", fmt.num(gs.purchases), `CVR ${fmtPctRaw(gs.cvr, 2)}`),
          stat("GA4 Search Revenue", fmt.inr(gs.revenue), "GA4 ecommerce"),
          stat("Sitewide GA4 Sessions", fmt.num(site.sessions), `${fmt.num(site.purchases)} purchases · ${fmt.inr(site.revenue)}`)),
        h("div", { class: "gad-ga4-sub" },
          stat("Google CPC (Paid Search)", fmt.num(cpc.sessions), `${fmt.num(cpc.purchases)} orders · CVR ${fmtPctRaw(cpc.cvr, 2)} · ${fmt.inr(cpc.revenue)}`),
          stat("Google Organic Search", fmt.num(org.sessions), `${fmt.num(org.purchases)} orders · CVR ${fmtPctRaw(org.cvr, 2)} · ${fmt.inr(org.revenue)}`),
          stat("Sitewide Funnel Baseline", `${fmt.num(site.add_to_cart)} ATC / ${fmt.num(site.begin_checkout)} Checkout`, `Engagement ${fmtPctRaw(site.engagement_rate, 1)} · Site CVR ${fmtPctRaw(site.cvr, 2)}`)),
        lpTable),
    });
  }

  function seriesCard(d) {
    const S_rows = d.series || [];
    if (!d.has_google_ads || !S_rows.length) return null;
    const box = h("div", { class: "gad-chart-box" });
    UI.charts.line(box, [
      { name: "Google Conv. Value", color: "var(--c1)", area: true, points: S_rows.map((r) => ({ x: r.date, y: r.conversion_value })) },
      { name: "Google Spend", color: "var(--s5)", points: S_rows.map((r) => ({ x: r.date, y: r.spend })) },
    ], {
      yFmt: (v) => fmt.inr(v),
      height: 230,
      label: "Daily Google Spend vs Conversion Value",
    });
    return K.card({
      id: "gad-trend",
      title: "Daily Google Spend vs Attributed Value",
      sub: `${S_rows.length}d`,
      span: 12,
      body: box,
    });
  }

  function brandVsNonbrandCard(d, ctx) {
    const bnb = d.brand_vs_nonbrand;
    if (!d.has_google_ads || !bnb) {
      return K.card({
        id: "gad-split",
        title: "Brand vs Non-Brand Split",
        span: 6,
        sub: "Preview",
        help: "Separates Brand Defense from incremental Non-Brand acquisition and warns when Performance Max lacks Brand Exclusion negatives.",
        body: K.emptyState(null, {
          art: "chart",
          title: "Brand vs Non-Brand split unlocks with campaign data",
          hint: "Once Campaigns CSV or API data is synced, see exact spend & conversion share and PMax brand cannibalization alerts.",
          action: { label: "Prepare Brand Exclusions", onClick: () => ctx.go("google-keywords") },
        }),
      });
    }

    const br = bnb.brand || {};
    const nb = bnb.non_brand || {};
    const bPct = Math.max(0, Math.min(100, Number(br.spend_share_pct || 0)));
    const nbPct = Math.max(0, Math.min(100, Number(nb.spend_share_pct || (100 - bPct))));

    const sideBox = (title, obj, tag) => h("div", { class: "gad-split-box" },
      h("header", null, h("b", null, title), K.chip(`${obj.campaigns_count || 0} campaigns`, tag)),
      h("div", { class: "gad-split-kv" },
        h("div", null, h("span", null, "Spend"), h("b", { class: "num" }, fmt.inr(obj.spend)), h("small", { class: "muted num" }, `${fmtPctRaw(obj.spend_share_pct, 1)} share`)),
        h("div", null, h("span", null, "Conversions"), h("b", { class: "num" }, fmt.num(obj.conversions)), h("small", { class: "muted num" }, `${fmtPctRaw(obj.conversion_share_pct, 1)} share`)),
        h("div", null, h("span", null, "ROAS"), h("b", { class: "num" }, ok(obj.roas) ? fmt.roas(obj.roas, { exact: true }) : DASH), h("small", { class: "muted num" }, fmt.inr(obj.conversion_value)))));

    return K.card({
      id: "gad-split",
      title: "Brand vs Non-Brand Split",
      span: 6,
      tools: [
        bnb.cannibalization_risk
          ? K.chip("Cannibalization Risk", "attention")
          : K.chip("Cleanly Separated", "good"),
      ],
      body: h("div", null,
        h("div", { class: "gad-split-bar", role: "img", "aria-label": `Brand ${bPct}% vs Non-Brand ${nbPct}% spend` },
          bPct > 0 ? h("i", { class: "gad-split-brand", style: { width: `${bPct}%` }, title: `Brand Search: ${bPct}%` }) : null,
          nbPct > 0 ? h("i", { class: "gad-split-nb", style: { width: `${nbPct}%` }, title: `Non-Brand: ${nbPct}%` }) : null),
        h("div", { class: "gad-split-cols" },
          sideBox("Brand Defense", br, "neutral"),
          sideBox("Non-Brand Acquisition", nb, "good")),
        h("div", { class: "gad-warn-note" },
          h("span", null, noEmDash(bnb.warning || "")),
          h("a", { class: "btn line sm", href: "#google-keywords" }, "Manage Brand Negatives ->"))),
    });
  }

  function retailStackCard(d) {
    const stack = (d.has_google_ads && d.retail_stack && d.retail_stack.length) ? d.retail_stack : null;
    if (!stack) {
      return K.card({
        id: "gad-stack",
        title: "4-Layer Retail Stack",
        span: 6,
        sub: "Architecture preview",
        body: h("div", { style: { display: "grid", gap: "10px" } },
          h("p", { class: "muted", style: { fontSize: "12px" } }, "Connect Google Ads or import Campaigns CSV to populate spend and ROAS across the 5 retail layers:"),
          h("div", { class: "gad-stack" }, STACK_PREVIEW.map((layer) => h("div", { class: "gad-layer is-empty" },
            h("div", null,
              h("div", { class: "gad-layer-h" }, h("b", null, layer.label)),
              h("div", { class: "gad-layer-role" }, layer.role)),
            h("div", { class: "gad-layer-m" },
              h("div", null, h("span", null, "Spend"), h("b", { class: "num" }, DASH)),
              h("div", null, h("span", null, "ROAS"), h("b", { class: "num" }, DASH))))))),
      });
    }

    return K.card({
      id: "gad-stack",
      title: "4-Layer Retail Stack",
      span: 6,
      sub: "5 campaign buckets",
      body: h("div", { class: "gad-stack" }, stack.map((layer) => {
        const active = (layer.campaigns_count || 0) > 0 || (layer.spend || 0) > 0;
        return h("div", { class: ["gad-layer", !active && "is-empty"] },
          h("div", null,
            h("div", { class: "gad-layer-h" },
              h("b", null, noEmDash(layer.label)),
              K.chip(String(layer.campaigns_count || 0), active ? "good" : "neutral")),
            h("div", { class: "gad-layer-role" }, noEmDash(layer.role))),
          h("div", { class: "gad-layer-m" },
            h("div", null, h("span", null, "Spend"), h("b", { class: "num" }, active ? fmt.inr(layer.spend) : DASH)),
            h("div", null, h("span", null, "Share"), h("b", { class: "num" }, active ? fmtPctRaw(layer.spend_share_pct, 1) : DASH)),
            h("div", null, h("span", null, "Conv."), h("b", { class: "num" }, active ? fmt.num(layer.conversions) : DASH)),
            h("div", null, h("span", null, "ROAS"), h("b", { class: "num" }, active && ok(layer.roas) ? fmt.roas(layer.roas, { exact: true }) : DASH))));
      })),
    });
  }

  function campaignsCard(d, reload) {
    const all = d.campaigns || [];
    if (!d.has_google_ads || !all.length) {
      return K.card({
        id: "gad-campaigns",
        title: "Campaign Performance",
        span: 12,
        body: K.emptyState(null, {
          art: "inbox",
          title: d.has_google_ads ? "No campaign rows in this date window" : "No Google Ads campaigns imported yet",
          hint: d.has_google_ads
            ? "Pick a wider date range or import an updated Campaigns CSV."
            : "Import your Google Ads Campaigns CSV or connect the read-only API to inspect campaign ROAS, CPC, CTR, and share.",
          action: { label: "Import Campaigns CSV", onClick: () => openImportCsvModal(d, reload, "campaigns") },
        }),
      });
    }

    const box = h("div");
    const typeSel = h("select", { class: "field sm" },
      h("option", { value: "all", selected: S.typeFilter === "all" || null }, "All Types"),
      ...Object.entries(TYPE_LABELS).map(([k, lbl]) => h("option", { value: k, selected: S.typeFilter === k || null }, lbl)));
    const qIn = h("input", { class: "field sm", type: "search", value: S.campQuery, placeholder: "Filter campaigns..." });

    function drawTable() {
      const q = S.campQuery.trim().toLowerCase();
      const rows = all.filter((c) => {
        if (S.typeFilter !== "all" && c.campaign_type !== S.typeFilter) return false;
        if (q && !`${c.campaign} ${c.campaign_type} ${c.scope}`.toLowerCase().includes(q)) return false;
        return true;
      });
      if (!rows.length) {
        box.replaceChildren(h("p", { class: "muted", style: { padding: "10px 0", fontSize: "12.5px" } }, "No campaigns match current filter."));
        return;
      }
      box.replaceChildren(h("div", { class: "gad-tw" },
        h("table", { class: "led gad-tbl" },
          h("thead", null, h("tr", null,
            h("th", null, "Campaign"),
            h("th", null, "Type"),
            h("th", null, "Scope"),
            h("th", { class: "n" }, "Spend"),
            h("th", { class: "n" }, "Spend %"),
            h("th", { class: "n" }, "Impr."),
            h("th", { class: "n" }, "Clicks"),
            h("th", { class: "n" }, "CTR"),
            h("th", { class: "n" }, "CPC"),
            h("th", { class: "n" }, "Conv."),
            h("th", { class: "n" }, "Conv. Value"),
            h("th", { class: "n" }, "ROAS"),
            h("th", { class: "n" }, "CPA"))),
          h("tbody", null, rows.map((c) => h("tr", null,
            h("td", null, h("b", null, noEmDash(c.campaign || c.campaign_id))),
            h("td", null, K.chip(TYPE_LABELS[c.campaign_type] || c.campaign_type || "Search", "neutral")),
            h("td", null, K.chip(c.scope === "brand" ? "Brand" : "Non-Brand", c.scope === "brand" ? "neutral" : "good")),
            h("td", { class: "n num" }, fmt.inr(c.spend)),
            h("td", { class: "n num" }, fmtPctRaw(c.spend_share_pct, 1)),
            h("td", { class: "n num" }, ok(c.impressions) ? fmt.num(c.impressions) : DASH),
            h("td", { class: "n num" }, fmt.num(c.clicks)),
            h("td", { class: "n num" }, ok(c.ctr) ? fmtPctRaw(c.ctr, 2) : DASH),
            h("td", { class: "n num" }, ok(c.cpc) ? fmt.inr(c.cpc) : DASH),
            h("td", { class: "n num" }, fmt.num(c.conversions)),
            h("td", { class: "n num" }, fmt.inr(c.conversion_value)),
            h("td", { class: "n num" }, ok(c.roas) ? fmt.roas(c.roas, { exact: true }) : DASH),
            h("td", { class: "n num" }, ok(c.cpa) ? fmt.inr(c.cpa) : DASH)))))));
    }

    typeSel.addEventListener("change", () => { S.typeFilter = typeSel.value; drawTable(); });
    qIn.addEventListener("input", () => { S.campQuery = qIn.value; drawTable(); });
    drawTable();

    return K.card({
      id: "gad-campaigns",
      title: "Campaign Performance",
      sub: `${all.length} campaign(s)`,
      span: 12,
      tools: [qIn, typeSel],
      body: box,
    });
  }

  async function render(el, ctx) {
    const my = ++S.token;
    S.revMode = getRevMode();
    K.pageInfo("Google Ads performance across Shopping, PMax, Demand Gen, and Search, bridged with GA4 Search telemetry.");
    K.skeleton(el, "dashboard");

    const rd = reqDates(ctx.range || {});
    const fetchOverview = async () => {
      const qs = new URLSearchParams();
      if (rd.from) qs.set("from", rd.from);
      if (rd.to) qs.set("to", rd.to);
      qs.set("revenue_mode", S.revMode);
      return ctx.api(`/api/desk/google/overview?${qs.toString()}`, { fresh: true });
    };

    let d;
    try {
      d = await fetchOverview();
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, {
        art: "plug",
        title: "Could not load Google Ads Overview",
        hint: e.message,
        action: { label: "Try again", onClick: () => render(el, ctx) },
      });
      return;
    }
    if (my !== S.token || !el.isConnected) return;

    const reload = () => render(el, ctx);

    const revSeg = K.seg([
      { value: "platform", label: "Google attributed" },
      { value: "overall", label: "Overall store" },
    ], S.revMode, (v) => {
      setRevMode(v);
      reload();
    }, { small: true, label: "Revenue scope" });

    const syncBtn = d.connection && d.connection.api_configured
      ? h("button", {
        type: "button",
        class: "btn primary sm",
        disabled: S.busySync || null,
        onclick: async () => {
          S.busySync = true;
          syncBtn.disabled = true;
          syncBtn.textContent = "Syncing...";
          try {
            const res = await ctx.api("/api/desk/google/sync", { method: "POST", body: {} });
            if (res.ok) {
              K.toast(`Synced Google Ads (${res.campaigns_rows || 0} campaign rows, ${res.search_terms_rows || 0} search terms).`, "ok");
              await reload();
            } else {
              K.toast(noEmDash(res.reason || "Google Ads API sync skipped."), "warn");
            }
          } catch (e) {
            K.toast(e.message || "Google Ads sync failed.", "err");
          } finally {
            S.busySync = false;
            if (syncBtn.isConnected) {
              syncBtn.disabled = false;
              syncBtn.textContent = "Sync Now";
            }
          }
        },
      }, S.busySync ? "Syncing..." : "Sync Now")
      : null;

    const topBar = h("div", { class: "gad-bar" },
      h("div", { class: "gad-bar-l" },
        statusChip(d.status),
        d.connection && d.connection.customer_id ? h("span", { class: "gad-cid num" }, `ID ${d.connection.customer_id}`) : null,
        revSeg.el),
      h("div", { class: "gad-bar-r" },
        h("button", { type: "button", class: "btn line sm", onclick: () => openConnectModal(d, reload) }, "Connect Google Ads"),
        h("button", { type: "button", class: "btn line sm", onclick: () => openImportCsvModal(d, reload, "campaigns") }, "Import CSV"),
        syncBtn,
        h("button", { type: "button", class: "btn line sm", onclick: () => openGa4GuideDrawer(d) }, "Pull GA4 Guide")));

    el.replaceChildren();
    el.classList.add("gad");
    el.append(rangeBar(ctx, d), topBar, buildTakeaway(d, ctx));

    const cards = [
      onboardingCard(d, ctx, reload),
      ga4BridgeCard(d),
      seriesCard(d),
      brandVsNonbrandCard(d, ctx),
      retailStackCard(d),
      campaignsCard(d, reload),
    ].filter(Boolean);

    K.layout(el, "google-overview", cards);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "google-overview",
    label: "Google Overview",
    icon: ICON,
    render,
    dates: true,
    keywords: "google ads pmax shopping search ga4 overview roas",
    about: "Google Ads performance across Standard Shopping, Performance Max, Demand Gen, and Search, paired with GA4 Search bridge telemetry.",
  });
})();
