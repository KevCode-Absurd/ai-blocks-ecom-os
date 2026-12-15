/* Google Ads Overview (#google-overview): Search, PMax, Standard Shopping, Demand Gen & GA4 Search Bridge.
   Styles: screens/google_overview.css (prefix gad-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt, dates } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18.1 6.9A8 8 0 1 0 20 12h-7.5"/></svg>';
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

  function statusChip(status) {
    if (status === "connected") return K.chip("Connected", "good");
    if (status === "ga4_only") return K.chip("GA4 only", "attention");
    return K.chip("Not connected", "neutral");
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
    // PRD 26: day counts with fixed bounds are sliders that show the value (.value reads the same as the old boxes)
    const dayKnob = (min, max, val, label) => {
      const out = h("b", { class: "num" }, `${val} days`);
      const inp = h("input", { type: "range", min: String(min), max: String(max), step: "1", value: String(val), "aria-label": label });
      inp.addEventListener("input", () => { out.textContent = `${inp.value} days`; });
      inp.knob = h("span", { class: "gad-knob" }, inp, out);
      return inp;
    };
    const histIn = dayKnob(1, 1095, conn.history_days || 365, "History days");
    const lookIn = dayKnob(1, 90, conn.lookback_days || 30, "Look-back days");

    const slots = conn.env_slots || [
      { name: "GOOGLE_ADS_DEVELOPER_TOKEN", set: false, required: true },
      { name: "GOOGLE_ADS_CLIENT_ID", set: false, required: true },
      { name: "GOOGLE_ADS_CLIENT_SECRET", set: false, required: true },
      { name: "GOOGLE_ADS_REFRESH_TOKEN", set: false, required: true },
      { name: "GOOGLE_ADS_LOGIN_CUSTOMER_ID", set: false, required: false },
    ];
    const SLOT_LABEL = {
      GOOGLE_ADS_DEVELOPER_TOKEN: "Developer token",
      GOOGLE_ADS_CLIENT_ID: "Client ID",
      GOOGLE_ADS_CLIENT_SECRET: "Client secret",
      GOOGLE_ADS_REFRESH_TOKEN: "Refresh token",
      GOOGLE_ADS_LOGIN_CUSTOMER_ID: "Manager account ID",
    };
    const slotLabel = (n) => SLOT_LABEL[n] || String(n).replace(/^GOOGLE_ADS_/, "").replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
    const secInputs = {};
    const secRows = slots.map((sl) => {
      const inp = h("input", {
        class: "field sm",
        type: sl.name.endsWith("ID") ? "text" : "password",
        autocomplete: "new-password",
        placeholder: sl.set ? "Saved. Leave blank to keep" : "Paste here",
      });
      secInputs[sl.name] = inp;
      return h("label", { class: "gad-fl" },
        h("span", null, slotLabel(sl.name), " ", h("small", { class: "muted" }, sl.set ? "(saved)" : (sl.required ? "(needed)" : "(optional)"))),
        inp);
    });

    UI.modal({
      title: "Google Ads settings",
      body(el) {
        el.append(h("div", { class: "gad-form" },
          h("div", { class: "gad-form-grid" },
            h("label", { class: "gad-fl" }, h("span", null, "Customer ID"), cidIn),
            h("label", { class: "gad-fl" }, h("span", null, K.label("How data comes in", "Read-only API, or CSV files you export from Google Ads.")), routeSel),
            h("label", { class: "gad-fl" }, h("span", null, "History"), histIn.knob),
            h("label", { class: "gad-fl" }, h("span", null, "Look-back"), lookIn.knob)),
          h("div", { class: "gad-form-grid" }, ...secRows)));
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Save",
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
    const pasteTa = h("textarea", { class: "gad-ta", placeholder: "Or paste the rows here" });

    const updateHint = () => {
      const info = files[kindSel.value];
      if (info && info.exists) {
        statusHint.textContent = `Loaded: ${fmt.num(info.rows)} rows`;
      } else {
        statusHint.textContent = "Not imported yet";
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
          h("label", { class: "gad-fl" }, h("span", null, K.label("Report type", "Header lines, total rows, currency signs and commas are cleaned for you. Campaigns also feed channel spend.")), kindSel, statusHint),
          h("label", { class: "gad-fl" }, h("span", null, "Choose file"), fileIn),
          h("label", { class: "gad-fl" }, h("span", null, "Or paste"), pasteTa)));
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
              K.toast(`Imported ${fmt.num(res.rows || 0)} rows.`, "ok", { ms: 5000 });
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
        ? `Google Ads, ${d.from} to ${d.to}, ${S.revMode === "overall" ? "whole store" : "Google attributed"}.`
        : "Google Ads not connected. No numbers are made up.",
      max: 6,
      numbers,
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

    const stepEl = (st) => {
      const lbl = h("b", null, noEmDash(st.label));
      if (st.detail) K.tip(lbl, noEmDash(st.detail));
      return h("div", { class: "gad-step" }, lbl);
    };

    return K.card({
      id: "gad-onboarding",
      title: "Connect Google Ads",
      help: "Spend, ROAS, clicks and conversions stay blank until real data arrives. The tools below work now.",
      span: 12,
      sub: d.status === "ga4_only" ? "GA4 is on" : "Tools work without data",
      body: h("div", { class: "gad-onboard" },
        h("div", { class: "gad-onboard-head" },
          h("div", { class: "gad-onboard-copy" },
            h("h3", null, "Connect Google Ads or import a CSV")),
          h("div", { class: "gad-onboard-acts" },
            K.setup.button("google_ads", { onDone: reload }),
            h("button", { type: "button", class: "btn line sm", onclick: () => openImportCsvModal(d, reload, "campaigns") }, "Import CSV"))),
        steps.length ? h("div", { class: "gad-steps" }, steps.map(stepEl)) : null,
        h("div", { class: "gad-launchers" },
          launch("Keyword plan", "Four intent tiers from your brand files.", "Open ->", "google-keywords"),
          launch("Headline and title check", "Length limits, angles and Shopping titles.", "Open ->", "google-audit"),
          launch("Search ad copy", "15 headlines, 4 descriptions, sitelinks.", "Open ->", "creative-google"))),
    });
  }

  function ga4BridgeCard(d, reload) {
    const gb = d.ga4_bridge || {};
    if (!gb.connected) {
      const gate = h("div");
      K.setup.gate(gate, "google", { title: "GA4 not set up yet", onDone: reload });
      return K.card({
        id: "gad-ga4",
        title: "GA4 Google Search & Funnel Bridge",
        help: "Google Search visits, funnel steps and landing page sales from GA4. Read only.",
        span: 12,
        tools: [K.chip("GA4 Telemetry", "neutral")],
        body: gate,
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
    const pts = (k) => S_rows.map((r) => ({ x: r.date, y: r[k] }));
    K.chart(box, {
      key: "google-trend",
      catalog: [
        { id: "value", name: "Conv. value", points: pts("conversion_value"), fmt: (v) => fmt.inr(v) },
        { id: "spend", name: "Spend", points: pts("spend"), fmt: (v) => fmt.inr(v) },
        { id: "roas", name: "ROAS", points: pts("roas"), fmt: (v) => fmt.roas(v) },
        { id: "clicks", name: "Clicks", points: pts("clicks"), fmt: (v) => fmt.num(v) },
        { id: "conversions", name: "Conversions", points: pts("conversions"), fmt: (v) => fmt.num(v) },
        { id: "sessions", name: "GA4 search sessions", points: pts("ga4_search_sessions"), fmt: (v) => fmt.num(v) },
      ],
      defaults: ["value", "spend"],
      yFmt: (v) => fmt.inr(v),
      height: 230,
      label: "Google a day",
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
        help: "Splits brand searches from new-customer searches. Warns when PMax bids on your own brand name.",
        body: K.emptyState(null, {
          art: "chart",
          title: "Needs campaign data",
          hint: "Connect Google Ads or import a Campaigns CSV.",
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
          h("span", null, bnb.cannibalization_risk ? "PMax may bid on your brand" : "Brand and non-brand kept apart", " ", bnb.warning ? K.help(noEmDash(bnb.warning)) : null),
          h("button", { type: "button", class: "btn line sm", onclick: () => window.MetaGuard && window.MetaGuard.openDiagnose({ api: window.UI.api }) }, "Diagnose Drop"))),
    });
  }

  function retailStackCard(d) {
    const stack = (d.has_google_ads && d.retail_stack && d.retail_stack.length) ? d.retail_stack : null;
    if (!stack) {
      return K.card({
        id: "gad-stack",
        title: "4-Layer Retail Stack",
        span: 6,
        sub: "Preview",
        help: "Spend and ROAS fill in for each layer once campaign data arrives.",
        body: h("div", { style: { display: "grid", gap: "10px" } },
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
          title: d.has_google_ads ? "No campaigns in these dates" : "No campaigns yet",
          hint: d.has_google_ads
            ? "Pick wider dates or import a newer CSV."
            : "Import a Campaigns CSV or connect Google Ads.",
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
    K.pageInfo("Google Ads results across Shopping, PMax, Demand Gen and Search, with GA4 search visits.");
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
              K.toast(`Synced: ${res.campaigns_rows || 0} campaigns, ${res.search_terms_rows || 0} search terms.`, "ok");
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
      // PRD 26: Settings and Import CSV share one menu. Before Google Ads is connected, the Connect card below
      // carries Import CSV, so the bar keeps only Connect.
      h("div", { class: "gad-bar-r" },
        d.has_google_ads || d.status === "connected"
          ? K.rowMenu([
            { label: "Settings", hint: "Account, route and history", onClick: () => openConnectModal(d, reload) },
            { label: "Import CSV", hint: "Google Ads campaign export", onClick: () => openImportCsvModal(d, reload, "campaigns") },
          ], "Google Ads options")
          : K.setup.button("google_ads", { kind: "line", onDone: reload }),
        syncBtn));

    el.replaceChildren();
    el.classList.add("gad");
    el.append(topBar, buildTakeaway(d, ctx));

    const cards = [
      onboardingCard(d, ctx, reload),
      ga4BridgeCard(d, reload),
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
    about: "Google Ads results across Shopping, PMax, Demand Gen and Search, with GA4 search visits.",
  });
})();
