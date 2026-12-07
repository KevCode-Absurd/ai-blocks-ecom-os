/* Overall Brand executive hub (#brand-overview): blended performance across Store Truth,
   Meta Ads, Google Ads, GA4, Founder P&L, Brand Brain, and Cross-Domain Coherence.
   Styles: screens/brand_overview.css (prefix bov-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI || !K) return;
  const { h, fmt, dates } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="3.5" width="7.5" height="7.5" rx="1.5"/><rect x="13" y="3.5" width="7.5" height="7.5" rx="1.5"/><rect x="3.5" y="13" width="7.5" height="7.5" rx="1.5"/><rect x="13" y="13" width="7.5" height="7.5" rx="1.5"/></svg>';
  const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  const CHART_KEY = "aib-bov-chart-view";
  const DASH = "–";
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const html = (s) => h("span", { html: s, style: { display: "contents" } });
  const reqDates = (r) => (r && r.live && r.asked ? { from: r.asked.from, to: r.asked.to } : { from: r.from, to: r.to });
  const qs = (r) => (r && r.from && r.to ? `from=${encodeURIComponent(r.from)}&to=${encodeURIComponent(r.to)}` : "");

  function rangeBar(ctx, d) {
    const rd = reqDates(ctx.range || {});
    const metaText = rd.from && rd.to
      ? (rd.from === rd.to
        ? (d && d.today_only ? `Live · ${fmt.date(rd.from, { year: true })}` : fmt.date(rd.from, { year: true }))
        : `${fmt.range(rd.from, rd.to)} (${dates.days(rd.from, rd.to)}d)`)
      : null;
    const refreshedAt = (d && d.today_live_as_of) || null;
    return K.quickRangeBar(ctx, { metaText, refreshedAt });
  }

  function buildTakeaway(d) {
    const o = d.overall || {};
    const st = d.store || {};
    const sc = st.change || {};
    const S = d.series || [];
    const lab = S.map((r) => r.date);
    const pulse = d.os_pulse || {};
    const bb = pulse.brand_brain || {};
    const coh = pulse.coherence || {};
    const hidden = !!(d.money_hidden || UI.moneyHidden);

    const syncSt = UI.getSyncState ? UI.getSyncState() : null;
    const isBootLoading = Boolean(!d.has_data && syncSt && syncSt.running);
    const catalog = [
      {
        id: "store_revenue",
        name: "Store Revenue",
        note: "Canonical store sales across all channels",
        group: "Core",
        make: () => ({
          label: K.label("Store Revenue", "Total store sales in the selected window across paid and organic channels. [[store-sales]]"),
          num: ok(o.store_revenue) ? o.store_revenue : null,
          value: ok(o.store_revenue) ? undefined : (isBootLoading ? undefined : DASH),
          loading: !ok(o.store_revenue) && isBootLoading,
          fmt: (v) => fmt.inr(v),
          delta: sc.revenue,
          sub: ok(o.store_orders) ? `${fmt.num(o.store_orders)} orders` : (isBootLoading ? "Pulling store truth" : "Store truth"),
          spark: S.map((r) => r.store_revenue),
        }),
      },
      {
        id: "total_ad_spend",
        name: "Total Ad Spend",
        note: "Meta + Google + other paid channels",
        group: "Spend",
        make: () => ({
          label: K.label("Total Ad Spend", "Combined spend across Meta, Google Ads, and imported paid channels. [[ad-spend]]"),
          num: ok(o.total_ad_spend) ? o.total_ad_spend : null,
          value: ok(o.total_ad_spend) ? undefined : (isBootLoading ? undefined : DASH),
          loading: !ok(o.total_ad_spend) && isBootLoading,
          fmt: (v) => fmt.inr(v),
          good: "none",
          sub: ok(o.meta_spend_share) ? `Meta ${fmt.pct(o.meta_spend_share)}` : (isBootLoading ? "Pulling ad spend" : (d.google_connected ? "Meta + Google" : "Meta only")),
          spark: S.map((r) => r.total_spend),
        }),
      },
      {
        id: "blended_mer",
        name: "Blended MER",
        note: "Store revenue divided by total ad spend",
        group: "Return",
        make: () => ({
          label: K.term("mer"),
          value: ok(o.blended_mer) ? fmt.roas(o.blended_mer, { exact: true }) : DASH,
          delta: sc.mer,
          sub: ok(d.breakeven_roas) && !hidden ? `b/e ${fmt.roas(d.breakeven_roas, { exact: true })}` : "store / all ads",
          spark: S.map((r) => r.blended_mer),
          sparkFmt: (v) => fmt.roas(v, { exact: true }),
        }),
      },
      {
        id: "store_gross_profit",
        name: "Store Gross Profit",
        note: "Store sales minus COGS, shipping and fees",
        group: "Profit",
        make: () => !hidden && ok(o.store_gross_profit) && {
          label: K.label("Store Gross Profit", "Store revenue minus product costs, shipping, fees, and losses before ad spend. [[gross-profit]]"),
          num: o.store_gross_profit,
          fmt: (v) => fmt.inr(v),
          delta: sc.gross_profit,
          sub: "before ad spend",
        },
      },
      {
        id: "profit_after_all_ads",
        name: "Profit After All Ads",
        note: "Store gross profit minus total ad spend",
        group: "Profit",
        make: () => !hidden && ok(o.profit_after_all_ads) && {
          label: K.label("Profit After All Ads", "Store gross profit minus total paid ad spend across all connected channels. [[profit-after-ads]]"),
          num: o.profit_after_all_ads,
          fmt: (v) => fmt.inr(v, { sign: true }),
          sub: ok(o.blended_poas) ? `Blended POAS ${fmt.roas(o.blended_poas, { exact: true })}` : "GP minus all ads",
        },
      },
      {
        id: "store_orders",
        name: "Store Orders",
        note: "Total orders placed in the store",
        group: "Core",
        make: () => ({
          label: K.label("Store Orders", "All non-cancelled store orders across all channels. [[orders]]"),
          num: ok(o.store_orders) ? o.store_orders : null,
          value: ok(o.store_orders) ? undefined : DASH,
          fmt: fmt.num,
          delta: sc.orders,
          sub: ok(o.store_aov) ? `AOV ${fmt.inr(o.store_aov)}` : null,
          spark: S.map((r) => r.store_orders),
        }),
      },
      {
        id: "coherence_score",
        name: "Coherence Score",
        note: "Ad <-> Targeting <-> Landing Page alignment",
        group: "OS Pulse",
        make: () => ({
          label: K.label("Coherence Score", "5-dimension alignment across Ad Copy, Targeting, and Landing Pages."),
          value: pulse.pending ? h("span", { class: "k-kpi-line", "aria-label": "Loading coherence score" }) : (coh.audited && coh.score != null ? `${coh.score}%` : "Not audited"),
          sub: pulse.pending ? "Checking alignment" : (coh.audited ? (coh.open_mismatches ? `${coh.open_mismatches} open` : "Aligned") : "Run audit"),
        }),
      },
      {
        id: "brand_brain",
        name: "Brand Brain",
        note: "Canonical Brand Brain health & grounding",
        group: "OS Pulse",
        make: () => ({
          label: K.label("Brand Brain", "Grounding score across the 9 canonical Brand Brain documents."),
          value: pulse.pending ? h("span", { class: "k-kpi-line", "aria-label": "Loading Brand Brain score" }) : (bb.score != null ? `${bb.score}/100` : DASH),
          sub: pulse.pending ? "Checking docs" : `${bb.files_ok || 0}/${bb.files_total || 9} files`,
        }),
      },
      {
        id: "meta_roas",
        name: "Meta ROAS",
        note: "Meta-attributed revenue divided by Meta spend",
        group: "Channels",
        make: () => ok(o.meta_roas) && {
          label: K.term("roas"),
          value: fmt.roas(o.meta_roas, { exact: true }),
          sub: ok(o.meta_spend) ? `Spend ${fmt.inr(o.meta_spend)}` : null,
        },
      },
      {
        id: "google_roas",
        name: "Google ROAS",
        note: "Google-attributed conversion value divided by Google spend",
        group: "Channels",
        make: () => d.google_connected && ok(o.google_roas) && {
          label: "Google ROAS",
          value: fmt.roas(o.google_roas, { exact: true }),
          sub: ok(o.google_spend) ? `Spend ${fmt.inr(o.google_spend)}` : null,
        },
      },
      {
        id: "unclaimed_revenue",
        name: "Unclaimed Store Sales",
        note: "Store revenue not claimed by Meta or Google Ads",
        group: "Core",
        make: () => ok(o.unclaimed_revenue) && {
          label: "Unclaimed Sales",
          num: o.unclaimed_revenue,
          fmt: (v) => fmt.inr(v),
          sub: ok(o.store_revenue) && +o.store_revenue > 0 ? `${fmt.pct(+o.unclaimed_revenue / +o.store_revenue)} of store` : null,
        },
      },
      {
        id: "ga4_sessions",
        name: "GA4 Sessions",
        note: "Web analytics sessions in selected dates",
        group: "Web",
        make: () => d.ga4 && d.ga4.connected && ok(d.ga4.sessions) && {
          label: "GA4 Sessions",
          num: d.ga4.sessions,
          fmt: fmt.num,
          sub: ok(d.ga4.purchases) ? `${fmt.num(d.ga4.purchases)} GA4 purchases` : null,
        },
      },
    ];

    const resolvedCatalog = catalog.map((m) => {
      const spec = m.make();
      return {
        id: m.id,
        name: m.name,
        note: m.note,
        group: m.group,
        available: Boolean(spec),
        make: () => (spec ? { id: "bov-" + m.id, labels: lab, ...spec } : null),
      };
    });

    let verdict = "neutral";
    let status = "Ready";
    if (hidden) {
      status = "Profit hidden by the owner";
    } else if (!d.has_data) {
      status = "Waiting for data sync";
    } else if (ok(o.profit_after_all_ads)) {
      verdict = +o.profit_after_all_ads >= 0 ? "good" : "bad";
      status = +o.profit_after_all_ads >= 0 ? "Profitable after all ads" : "Net loss after all ads";
    } else if (ok(o.blended_mer) && ok(d.breakeven_roas)) {
      verdict = +o.blended_mer >= +d.breakeven_roas ? "good" : "attention";
      status = +o.blended_mer >= +d.breakeven_roas ? "Above break-even MER" : "Below break-even MER";
    }

    const sayParts = [];
    if (ok(o.store_revenue)) sayParts.push(`Store sold ${fmt.inr(o.store_revenue)}`);
    if (ok(o.total_ad_spend)) sayParts.push(`on ${fmt.inr(o.total_ad_spend)} total ad spend`);
    if (d.google_state === "not_connected") sayParts.push("Google Ads not connected yet");
    else if (d.google_state === "ga4_only") sayParts.push("GA4 Search active (Google Ads not linked)");

    return K.takeaway({
      headline: {
        text: "Executive Brand Summary",
        verdict,
        action: { label: "Meta Overview ->", href: "#today" },
      },
      loading: Boolean(pulse.pending),
      verdict,
      status,
      say: sayParts.join(" · ") || "Overall Brand executive view across store, paid media, GA4, and OS desks.",
      metricsKey: "brand-overview",
      catalog: resolvedCatalog,
      defaults: [
        "store_revenue",
        "total_ad_spend",
        "blended_mer",
        "store_gross_profit",
        "profit_after_all_ads",
        "store_orders",
        "coherence_score",
        "brand_brain",
      ],
      max: 10,
      editLabel: "Edit metrics",
      tools: [
        h("a", { class: "btn line sm", href: "#google-overview" }, d.google_connected ? "Google Ads" : "Connect Google ->"),
      ],
    });
  }

  function channelStatusChip(status) {
    if (status === "connected") return K.chip("Connected", "good");
    if (status === "ga4_only") return K.chip("GA4 only", "attention");
    return K.chip("Not connected", "neutral");
  }

  function channelsCard(d) {
    const rows = d.channels || [];
    const gState = d.google_state || "not_connected";
    const gChip = gState === "connected"
      ? K.chip("Google Ads connected", "good")
      : gState === "ga4_only"
        ? K.chip("GA4 Search only", "attention")
        : K.chip("Google Ads not connected", "neutral");

    const tbl = h("table", { class: "led bov-tbl" },
      h("thead", null, h("tr", null,
        h("th", { scope: "col" }, "Channel"),
        h("th", { scope: "col" }, "Status"),
        h("th", { scope: "col", class: "n" }, "Spend"),
        h("th", { scope: "col", class: "n" }, "Attributed Rev"),
        h("th", { scope: "col", class: "n" }, "ROAS / MER"),
        h("th", { scope: "col", class: "n" }, "Orders / Conv."),
        h("th", { scope: "col" }, "Note & Setup"))),
      h("tbody", null, rows.map((ch) => {
        const isGoogleOff = ch.id === "google_ads" && ch.status !== "connected";
        const isOff = ch.status === "not_connected";
        const dash = h("span", { class: "bov-muted-dash" }, DASH);
        const spendCell = isGoogleOff || isOff || !ok(ch.spend) ? dash.cloneNode(true) : fmt.inr(ch.spend);
        const revCell = isGoogleOff || isOff || !ok(ch.attributed_revenue) ? dash.cloneNode(true) : fmt.inr(ch.attributed_revenue);
        const roasCell = isGoogleOff || isOff || !ok(ch.roas) ? dash.cloneNode(true) : fmt.roas(ch.roas, { exact: true });
        const ordCell = isGoogleOff || isOff || !ok(ch.orders_or_conversions) ? dash.cloneNode(true) : fmt.num(ch.orders_or_conversions);

        const acts = isGoogleOff
          ? h("span", { class: "bov-ch-acts" },
            h("a", { class: "btn line sm", href: "#google-overview" }, "Connect"),
            h("a", { class: "btn line sm", href: "#sources" }, "Upload CSV"))
          : (ch.id === "ga4" && !d.ga4?.connected
            ? h("span", { class: "bov-ch-acts" }, h("a", { class: "btn line sm", href: "#sources" }, "Set up GA4"))
            : null);

        return h("tr", null,
          h("td", { class: "bov-ch-cell" }, ch.label),
          h("td", null, channelStatusChip(ch.status)),
          h("td", { class: "n num" }, spendCell),
          h("td", { class: "n num" }, revCell),
          h("td", { class: "n num" }, roasCell),
          h("td", { class: "n num" }, ordCell),
          h("td", { class: "bov-note-cell" }, h("div", { class: "bov-note-inner" }, h("span", null, ch.note || ""), acts)));
      })));

    const ga4 = d.ga4 || {};
    const sb = ga4.search_bridge || {};
    const o = d.overall || {};
    const strip = ga4.connected
      ? h("div", { class: "bov-ga4-bar" },
        h("div", { class: "bov-ga4-cell" },
          h("span", null, "GA4 Sessions"),
          h("b", { class: "num" }, ok(ga4.sessions) ? fmt.num(ga4.sessions) : DASH),
          h("small", null, ga4.date_min && ga4.date_max ? `${fmt.date(ga4.date_min)} to ${fmt.date(ga4.date_max)}` : "Window")),
        h("div", { class: "bov-ga4-cell" },
          h("span", null, "GA4 Search Bridge"),
          h("b", { class: "num" }, ok(sb.sessions) ? fmt.num(sb.sessions) : DASH),
          h("small", null, ok(sb.purchases) ? `${fmt.num(sb.purchases)} search purchases` : "Organic & search")),
        h("div", { class: "bov-ga4-cell" },
          h("span", null, "GA4 Purchases"),
          h("b", { class: "num" }, ok(ga4.purchases) ? fmt.num(ga4.purchases) : DASH),
          h("small", null, ok(ga4.revenue) ? fmt.inr(ga4.revenue) : "Web checkout")),
        h("div", { class: "bov-ga4-cell" },
          h("span", null, "Unclaimed Store Sales"),
          h("b", { class: "num" }, ok(o.unclaimed_revenue) ? fmt.inr(o.unclaimed_revenue) : DASH),
          h("small", null, "Organic, direct & repeat")))
      : null;

    return K.card({
      id: "bov-channels",
      title: "Channel Comparison Matrix",
      span: 12,
      help: "Side-by-side truth across Store orders, Meta Ads, Google Ads, GA4 web analytics, and other paid channels. Unconnected channels stay blank instead of guessing.",
      tools: [gChip, h("a", { class: "btn line sm", href: "#mix" }, "Channels mix ->")],
      body: h("div", null, h("div", { class: "bov-tw" }, tbl), strip),
    });
  }

  function chartCard(d) {
    const S = d.series || [];
    const box = h("div", { class: "bov-chart-box" });
    let mode = UI.store.get(CHART_KEY) || "sales";
    if (mode !== "sales" && mode !== "mer") mode = "sales";

    function drawChart() {
      box.replaceChildren();
      if (!S.length) {
        K.emptyState(box, { art: "chart", title: "No daily series in this range", hint: "Pick a date range with store or ad activity." });
        return;
      }
      if (mode === "mer") {
        const merPts = S.map((r) => ({ x: r.date, y: ok(r.blended_mer) ? +r.blended_mer : null }));
        if (!merPts.some((p) => ok(p.y))) {
          K.emptyState(box, { art: "chart", title: "No Blended MER points in range", hint: "Requires both store sales and ad spend." });
          return;
        }
        K.charts.trend(box, merPts, {
          window: 7,
          yFmt: (v) => fmt.roas(v, { exact: true }),
          name: "Blended MER",
          height: 260,
          label: "Daily Blended MER",
          marks: ok(d.breakeven_roas) && !d.money_hidden ? [{ y: +d.breakeven_roas, label: `Break-even ${fmt.roas(d.breakeven_roas, { exact: true })}` }] : undefined,
        });
        return;
      }
      const lines = [
        { name: "Store Revenue", color: "var(--c1)", area: true, points: S.map((r) => ({ x: r.date, y: r.store_revenue })) },
        { name: "Total Ad Spend", color: "var(--s5)", points: S.map((r) => ({ x: r.date, y: r.total_spend })) },
        { name: "Meta Spend", color: "var(--s3)", points: S.map((r) => ({ x: r.date, y: r.meta_spend })) },
      ];
      if (d.google_connected && S.some((r) => ok(r.google_spend) && +r.google_spend > 0)) {
        lines.push({ name: "Google Spend", color: "var(--pos)", points: S.map((r) => ({ x: r.date, y: r.google_spend })) });
      }
      UI.charts.line(box, lines, {
        yFmt: (v) => fmt.inr(v),
        height: 260,
        label: "Store sales vs ad spend by day",
      });
    }

    const seg = K.seg(
      [{ value: "sales", label: "Store vs Total Spend" }, { value: "mer", label: "Blended MER" }],
      mode,
      (v) => { mode = v; UI.store.set(CHART_KEY, v); drawChart(); },
      { small: true, label: "Chart view" }
    );
    drawChart();
    return K.card({
      id: "bov-chart",
      title: "Blended Store Sales vs Ad Spend",
      sub: `${S.length}d`,
      span: 12,
      hero: true,
      help: "Daily store revenue compared against combined paid ad spend, or daily Blended MER against break-even.",
      tools: [seg.el],
      body: box,
    });
  }

  function founderPulseCard(d, ctx) {
    const fd = d.founder;
    if (!(ctx.brand && ctx.brand.founder_mode && !UI.moneyHidden && !d.money_hidden && fd && fd.enabled && fd.headline)) {
      return null;
    }
    const H = fd.headline || {};
    const rto = H.rto_rate || {};
    const ni = +H.net_income || 0;
    const cam = +H.contribution_after_marketing || 0;

    const tiles = [
      {
        label: "Net Income",
        value: fmt.inr(ni, { sign: true }),
        tone: ni >= 0 ? "pos" : "neg",
        sub: `${fmt.num(H.orders_real || 0)} real orders`,
      },
      {
        label: "Profit After Ads",
        value: fmt.inr(cam, { sign: true }),
        tone: cam >= 0 ? "pos" : "neg",
        sub: "before fixed opex",
      },
      {
        label: "COD / Prepaid RTO",
        value: `${fmt.pct(rto.cod)} / ${fmt.pct(rto.prepaid)}`,
        tone: null,
        sub: ok(H.orders_open) && +H.orders_open > 0 ? `${fmt.num(H.orders_open)} open on road` : "finished orders",
      },
      {
        label: "Cash est.",
        value: ok(H.cash) ? fmt.inr(H.cash) : DASH,
        tone: null,
        sub: ok(H.cod_receivable) ? `COD rec. ${fmt.inr(H.cod_receivable)}` : "closing cash est.",
      },
    ];

    const grid = h("div", { class: "bov-fp-grid" }, tiles.map((x) => h("div", { class: "bov-fp-cell" },
      h("span", { class: "bov-fp-l" }, x.label),
      h("b", { class: ["bov-fp-v", "num", x.tone && ("is-" + x.tone)] }, x.value),
      h("small", { class: "bov-fp-s num" }, x.sub))));

    const links = h("div", { class: "bov-fp-links" },
      h("a", { class: "btn line sm", href: "#founder/pl" }, "P&L"),
      h("a", { class: "btn line sm", href: "#founder/unit" }, "Unit economics"),
      h("a", { class: "btn line sm", href: "#founder/orders" }, "Orders"));

    const scope = fd.range && fd.range.start && fd.range.end
      ? (fd.range.start === fd.range.end ? fmt.date(fd.range.start, { year: true }) : fmt.range(fd.range.start, fd.range.end))
      : null;

    return K.card({
      id: "bov-founder",
      title: "Business Ledger Pulse",
      sub: scope,
      span: 12,
      help: "Full store accounting after GST, COGS, shipping, RTO losses, payment fees, ads, and fixed opex.",
      tools: [links],
      body: grid,
    });
  }

  function desksCard(d) {
    const pulse = d.os_pulse || {};
    const bb = pulse.brand_brain || {};
    const coh = pulse.coherence || {};
    const rawDesks = pulse.desks || [];
    const byId = Object.fromEntries(rawDesks.map((x) => [x.id, x]));
    const meta = d.meta || {};
    const g = d.google || {};
    const gState = d.google_state || "not_connected";

    const cards = [
      {
        title: "Meta Ads",
        href: "#today",
        pill: meta.spend != null ? K.chip("Connected", "good") : K.chip("No data", "neutral"),
        metric: ok(meta.roas) ? `${fmt.roas(meta.roas, { exact: true })} ROAS` : (ok(meta.spend) ? fmt.inr(meta.spend) : "Meta Overview"),
        sub: ok(meta.spend) ? `Spend ${fmt.inr(meta.spend)} · ${fmt.num(meta.purchases || 0)} purchases` : "Live campaigns, Ads Manager & levers",
        cta: "Open Meta Ads ->",
      },
      {
        title: "Google Ads",
        href: "#google-overview",
        pill: gState === "connected" ? K.chip("Connected", "good") : (gState === "ga4_only" ? K.chip("GA4 Search", "attention") : K.chip("Not connected", "neutral")),
        metric: gState === "connected" ? (ok(g.roas) ? `${fmt.roas(g.roas, { exact: true })} ROAS` : (ok(g.spend) ? fmt.inr(g.spend) : "Connected")) : "Not connected",
        sub: gState === "connected"
          ? (ok(g.spend) ? `Spend ${fmt.inr(g.spend)} · ${fmt.num(g.clicks || 0)} clicks` : "Search, PMax & Shopping configured")
          : (gState === "ga4_only" ? `${fmt.num(d.ga4?.search_bridge?.sessions || 0)} GA4 search sessions` : "Connect API or upload Google Ads CSV"),
        cta: gState === "connected" ? "Open Google Ads ->" : "Set up Google Ads ->",
      },
      {
        title: "Creative Desk",
        href: "#creative-static",
        pill: K.chip(byId.creative?.ready ? "Active" : "Ready", byId.creative?.ready ? "good" : "neutral"),
        metric: byId.creative?.metric || "0 assets",
        sub: byId.creative?.detail || "Static Studio, Video, Google Copy & Influencers",
        cta: "Open Creative Desk ->",
      },
      {
        title: "SEO / AEO / GEO",
        href: "#seo-geo",
        pill: K.chip(byId.seo?.ready ? "Active" : "Ready", byId.seo?.ready ? "good" : "neutral"),
        metric: byId.seo?.metric || "Ready",
        sub: byId.seo?.detail || "AI Answer Visibility, Site Audit & Content",
        cta: "Open SEO / AEO ->",
      },
      {
        title: "Landing & CRO",
        href: "#lp-builder",
        pill: K.chip(byId.landing?.ready ? "Active" : "Ready", byId.landing?.ready ? "good" : "neutral"),
        metric: byId.landing?.metric || "0 LPs",
        sub: byId.landing?.detail || "Funnel Builder, CRO Audits & Core Web Vitals",
        cta: "Open Landing & CRO ->",
      },
      {
        title: "Brand Brain & Coherence",
        href: "#brandbrain",
        pill: pulse.pending ? K.chip("Loading", "neutral") : K.chip(coh.audited && coh.open_mismatches > 0 ? `${coh.open_mismatches} open` : "Synced", coh.audited && coh.critical_flags > 0 ? "bad" : (coh.open_mismatches > 0 ? "attention" : "good")),
        metric: `Brain ${!pulse.pending && bb.score != null ? bb.score + "/100" : DASH} · Coh ${coh.audited && coh.score != null ? coh.score + "%" : DASH}`,
        sub: `${bb.files_ok || 0}/${bb.files_total || 9} files · ${coh.open_mismatches || 0} open mismatches`,
        cta: "Open Brand Brain ->",
        secondary: { label: "Coherence ->", href: "#coherence" },
      },
    ];

    const grid = h("div", { class: "bov-desks" }, cards.map((c) => h("div", {
      class: "bov-desk",
      role: "link",
      tabindex: "0",
      onclick: (ev) => {
        if (ev.target && ev.target.closest && ev.target.closest("a")) return;
        location.hash = c.href;
      },
      onkeydown: (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          location.hash = c.href;
        }
      },
    },
      h("div", { class: "bov-desk-top" }, h("b", null, c.title), c.pill),
      h("div", { class: "bov-desk-met num" }, c.metric),
      h("div", { class: "bov-desk-sub" }, c.sub),
      h("div", { class: "bov-desk-foot" },
        h("a", { href: c.href, style: { textDecoration: "none" } }, c.cta),
        c.secondary ? h("a", { class: "bov-desk-sec", href: c.secondary.href }, c.secondary.label) : null))));

    return K.card({
      id: "bov-desks",
      title: "Your desks",
      sub: "6 connected desks",
      span: 12,
      help: "One tap into each part of AI Blocks D2C OS: Meta ads, Google ads, creative, SEO, landing pages and the Brand Brain.",
      body: grid,
    });
  }

  function buildMorningCoffee(ctx, d, agentData, structData) {
    const funnels = (structData && structData.funnels) || [];
    const camps = funnels.flatMap((f) => f.campaigns || []);
    const be = (structData && structData.breakeven_roas) || d.breakeven_roas || 2.2;
    const winners = camps.filter((c) => c.roas >= be && c.spend > 0).sort((a, b) => b.profit - a.profit);
    const leaks = camps.filter((c) => c.roas < be && c.spend > 0).sort((a, b) => a.profit - b.profit);
    const topWin = winners[0] || camps[0] || null;
    const topLeak = leaks[0] || null;
    const moves = ((agentData && agentData.loop && agentData.loop.today_actions) || []).slice(0, 3);

    async function quickApprove(act, btn) {
      if (btn) { btn.disabled = true; btn.textContent = "Approved"; }
      try {
        await ctx.api("/api/desk/agents/feedback", { method: "POST", body: { action_id: act.id, decision: "approved" } });
        UI.toast(`Approved: ${act.title}`, "ok");
      } catch (e) {
        UI.toast(e.message, "err");
        if (btn) { btn.disabled = false; btn.textContent = "Approve"; }
      }
    }

    return h("section", { class: "bov-coffee", "aria-label": "Morning Coffee 60-Second Executive Brief" },
      // 1. What Worked
      h("div", { class: "bov-coffee-card" },
        h("div", { class: "bov-coffee-hd" },
          h("span", null, h("i", { class: "bov-coffee-dot ok" }), "What Worked"),
          topWin ? h("span", { class: "num up" }, `${fmt.roas(topWin.roas)} ROAS`) : null),
        h("div", { class: "bov-coffee-title", title: topWin ? topWin.name : "" }, topWin ? topWin.name : "Sync Meta Ads to see top winners"),
        h("div", { class: "bov-coffee-sub num" },
          topWin
            ? `Spend ${fmt.inr(topWin.spend)} · Est. profit ${fmt.inr(topWin.profit, { sign: true })} (${Math.round((topWin.spend_share || 0) * 100)}% share)`
            : "Once synced, your highest-profit campaign & creative format appear here."),
        h("div", { class: "bov-coffee-acts" },
          h("a", { class: "btn xs line", href: "#simulator" }, "Simulate Scale →"),
          h("a", { class: "btn xs line", href: "#brand-structure" }, "Structure Tree"))),
      // 2. What Leaked Money
      h("div", { class: "bov-coffee-card" },
        h("div", { class: "bov-coffee-hd" },
          h("span", null, h("i", { class: "bov-coffee-dot bad" }), "What Leaked Money"),
          topLeak ? h("span", { class: "num neg" }, `${fmt.roas(topLeak.roas)} ROAS`) : h("span", { class: "up" }, "No leaks")),
        h("div", { class: "bov-coffee-title", title: topLeak ? topLeak.name : "" }, topLeak ? topLeak.name : "All active campaigns above break-even"),
        h("div", { class: "bov-coffee-sub num" },
          topLeak
            ? `Spent ${fmt.inr(topLeak.spend)} below ${fmt.roas(be)} b/e · Est. drag ${fmt.inr(topLeak.profit, { sign: true })}`
            : `Every tracked campaign is beating your ${fmt.roas(be)} break-even floor.`),
        h("div", { class: "bov-coffee-acts" },
          topLeak
            ? h("button", {
                type: "button", class: "btn xs line",
                onclick: async (ev) => {
                  ev.currentTarget.disabled = true;
                  await ctx.api("/api/desk/os/structure/action", { method: "POST", body: { level: "campaign", entity_id: topLeak.id, entity_name: topLeak.name, action: "pause" } });
                  UI.toast(`Queued pause for ${topLeak.name}.`, "ok");
                },
              }, "Queue Pause")
            : null,
          h("a", { class: "btn xs line", href: "#actions" }, "Review Queue →"))),
      // 3. Top 3 Moves Today
      h("div", { class: "bov-coffee-card" },
        h("div", { class: "bov-coffee-hd" },
          h("span", null, h("i", { class: "bov-coffee-dot acc" }), "Top Moves Today"),
          h("span", null, "Orchestrator + Sim")),
        moves.length
          ? h("div", { class: "bov-coffee-moves" }, moves.map((m) => h("div", { class: "bov-coffee-move" },
              h("span", { title: m.title }, m.title),
              m.status === "pending"
                ? h("button", { type: "button", class: "btn xs primary", onclick: (e) => quickApprove(m, e.currentTarget) }, "Approve")
                : h("span", { class: "up", style: { fontSize: "11px" } }, m.status))))
          : h("div", { class: "bov-coffee-sub" }, "No pending proposals  -  run an Orchestrator cycle in Agent Command."),
        h("div", { class: "bov-coffee-acts" },
          h("a", { class: "btn xs line", href: "#agent-os" }, "Open Agent Command →"))));
  }

  async function render(el, ctx) {
    K.skeleton(el, "dashboard");
    const r = reqDates(ctx.range || {});
    const q = qs(r);
    let d = null;
    try {
      d = await ctx.api(`/api/desk/brand/overview?${q ? q + "&" : ""}pulse=later`);   // the pulse comes after: fillPulse
    } catch (e) {
      el.replaceChildren();
      K.emptyState(el, {
        art: "plug",
        title: "Could not load Overall Brand summary",
        hint: e.message,
        action: { label: "Try again", onClick: () => render(el, ctx) },
      });
      return;
    }

    el.replaceChildren();
    el.classList.add("bov");
    K.pageInfo({
      body: "Executive brand view across store revenue, Meta Ads, Google Ads, GA4 analytics, Founder P&L, Brand Brain, and Cross-Domain Coherence.",
      more: "mer",
    });

    el.append(rangeBar(ctx, d));

    // Smart Date Fallback Banner when warehouse lags selected dates (Stage 7)
    const revNow = d?.overall?.store_revenue || 0;
    const spendNow = d?.overall?.total_ad_spend || 0;
    const lastData = ctx.brand && ctx.brand.data_to;
    if (revNow === 0 && spendNow === 0 && lastData && lastData !== "None") {
      el.append(h("div", { class: "bov-stale-banner" },
        h("span", null, `No synced rows yet in this date range  -  latest warehouse truth is through ${fmt.date(lastData, { year: true })}.`),
        h("div", { style: { display: "flex", gap: "8px" } },
          h("button", {
            type: "button", class: "btn xs primary",
            onclick: () => {
              const btn = document.querySelector('#range button[data-preset="30d"]') || document.querySelector('#range button[data-preset="max"]');
              if (btn) btn.click();
              else location.hash = "#brand-structure";
            },
          }, "Jump to 30d Window"),
          h("a", { class: "btn xs line", href: "#control-center/sync" }, "Sync Live Now →"))));
    }

    // Executive "Morning Coffee" 60-Second Mode slot (hydrated asynchronously for <50ms paint)
    const coffeeSlot = h("div");
    el.append(coffeeSlot);
    Promise.all([
      ctx.api("/api/desk/agents/overview").catch(() => null),
      ctx.api("/api/desk/os/structure?days=30").catch(() => null),
    ]).then(([ag, st]) => {
      if (!coffeeSlot.isConnected) return;
      coffeeSlot.replaceWith(buildMorningCoffee(ctx, d, ag, st));
    });

    const tk = buildTakeaway(d);
    el.append(tk);
    const desks = desksCard(d);

    const cards = [
      channelsCard(d),
      chartCard(d),
      founderPulseCard(d, ctx),
      desks,
    ].filter(Boolean);

    K.layout(el, "brand-overview", cards);
    if (d.os_pulse && d.os_pulse.pending) fillPulse(ctx, d, tk, desks);
  }

  // Brand Brain, coherence and desk readiness: about 0.7 s of a cold overview, so the screen draws its numbers first
  // and fills these in from their own read (GET /api/desk/brand/overview/pulse).
  async function fillPulse(ctx, d, tk, desks) {
    let p = null;
    try {
      p = await ctx.api("/api/desk/brand/overview/pulse");
    } catch (e) {
      p = null;
    }
    if (!tk.isConnected) return;   // the person moved on or changed dates: a newer draw owns the page
    const ads = ((d.os_pulse && d.os_pulse.desks) || []).filter((x) => x.id === "meta" || x.id === "google");
    const full = {   // a copy: d may be the client cache's own answer
      ...d,
      os_pulse: p && Array.isArray(p.desks)
        ? { ...p, desks: [p.desks[0], ...ads, ...p.desks.slice(1)] }
        : { ...(d.os_pulse || {}), pending: false },
    };
    tk.replaceWith(buildTakeaway(full));
    desks.replaceChildren(...desksCard(full).childNodes);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "brand-overview",
    label: "Overall Brand",
    icon: ICON,
    render,
    dates: true,
    keywords: "brand executive summary blended mer poas store revenue meta google ga4 founder",
    about: "Executive overview across store truth, Meta Ads, Google Ads, GA4, Founder P&L, and all 6 OS desks.",
  });
})();
