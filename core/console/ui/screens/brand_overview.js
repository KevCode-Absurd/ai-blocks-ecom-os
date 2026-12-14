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

  /* PRD-21 T12: opening Overall Brand reads only its numbers. The Brand Brain and coherence pulse (a cross-desk read)
     loads when the owner clicks Check; nothing here pulls from Meta or runs the agents. */
  const CUR = { tk: null, d: null, redraw: null };
  function checkBtn(ctx, label) {
    return h("button", { type: "button", class: "btn text sm", title: "Read Brand Brain and coherence now (files on this computer only)",
      onclick: (ev) => { ev.stopPropagation(); ev.currentTarget.disabled = true; if (CUR.tk && CUR.tk.isConnected) fillPulse(ctx, CUR.d, CUR.tk, null); } }, label);
  }

  function buildTakeaway(d, ctx) {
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
          value: pulse.pending ? checkBtn(ctx, "Check coherence") : (coh.audited && coh.score != null ? `${coh.score}%` : "Not audited"),
          sub: pulse.pending ? "Not read on open" : (coh.audited ? (coh.open_mismatches ? `${coh.open_mismatches} open` : "Aligned") : "Run audit"),
        }),
      },
      {
        id: "brand_brain",
        name: "Brand Brain",
        note: "Canonical Brand Brain health & grounding",
        group: "OS Pulse",
        make: () => ({
          label: K.label("Brand Brain", "Grounding score across the 9 canonical Brand Brain documents."),
          value: pulse.pending ? checkBtn(ctx, "Check Brand Brain") : (bb.score != null ? `${bb.score}/100` : DASH),
          sub: pulse.pending ? "Not read on open" : `${bb.files_ok || 0}/${bb.files_total || 9} files`,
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
        action: { label: "Diagnose Drop", onClick: () => window.MetaGuard && window.MetaGuard.openDiagnose(ctx) },
      },
      loading: false,   // the pulse is read on demand (checkBtn), so the numbers never wait on it
      verdict,
      status,
      say: sayParts.join(" · ") || "Store sales, ad spend and profit in one view.",
      metricsKey: "brand-overview",
      catalog: resolvedCatalog,
      defaults: [
        "store_revenue",
        "total_ad_spend",
        "blended_mer",
        "profit_after_all_ads",
      ],
      max: 8,
      editLabel: "Edit metrics",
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
            K.setup.button("google_ads", { onDone: () => CUR.redraw && CUR.redraw() }))
          : (ch.id === "ga4" && !d.ga4?.connected
            ? h("span", { class: "bov-ch-acts" }, K.setup.button("google", { onDone: () => CUR.redraw && CUR.redraw() }))
            : null);

        return h("tr", null,
          h("td", { class: "bov-ch-cell" }, ch.label),
          h("td", null, channelStatusChip(ch.status)),
          h("td", { class: "n num" }, spendCell),
          h("td", { class: "n num" }, revCell),
          h("td", { class: "n num" }, roasCell),
          h("td", { class: "n num" }, ordCell),
          h("td", { class: "bov-note-cell" }, h("div", { class: "bov-note-inner" }, ch.note ? K.help(ch.note) : null, acts)));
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
      help: "Store, Meta, Google Ads and GA4 side by side. Channels not connected stay blank.",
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
      const pts = (k) => S.map((r) => ({ x: r.date, y: r[k] }));
      const catalog = [
        { id: "store_revenue", name: "Store Revenue", color: "var(--c1)", points: pts("store_revenue"), fmt: (v) => fmt.inr(v) },
        { id: "total_spend", name: "Total Ad Spend", color: "var(--s5)", points: pts("total_spend"), fmt: (v) => fmt.inr(v) },
        { id: "meta_spend", name: "Meta Spend", color: "var(--s3)", points: pts("meta_spend"), fmt: (v) => fmt.inr(v) },
        { id: "meta_revenue", name: "Meta Revenue", color: "var(--c2)", points: pts("meta_revenue"), fmt: (v) => fmt.inr(v) },
      ];
      if (d.google_connected && S.some((r) => ok(r.google_spend) && +r.google_spend > 0)) {
        catalog.push({ id: "google_spend", name: "Google Spend", color: "var(--pos)", points: pts("google_spend"), fmt: (v) => fmt.inr(v) });
      }
      catalog.push(
        { id: "store_orders", name: "Store Orders", points: pts("store_orders"), fmt: (v) => fmt.num(v) },
        { id: "blended_mer", name: "Blended MER", points: pts("blended_mer"), fmt: (v) => fmt.roas(v, { exact: true }) },
        { id: "ga4_sessions", name: "GA4 Sessions", points: pts("ga4_sessions"), fmt: (v) => fmt.num(v) }
      );
      K.chart(box, {
        key: "brand-trend",
        catalog,
        defaults: ["store_revenue", "total_spend", "meta_spend"],
        max: 3,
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
      help: "Daily store sales against all ad spend, or daily blended MER against break-even.",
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
      h("a", { class: "btn line sm", href: "#profit" }, "Profit & P&L"),
      h("a", { class: "btn line sm", href: "#costs" }, "Unit economics"),
      h("button", { type: "button", class: "btn line sm", onclick: () => window.MetaGuard && window.MetaGuard.openDiagnose(ctx) }, "Diagnose drop"));

    const scope = fd.range && fd.range.start && fd.range.end
      ? (fd.range.start === fd.range.end ? fmt.date(fd.range.start, { year: true }) : fmt.range(fd.range.start, fd.range.end))
      : null;

    return K.card({
      id: "bov-founder",
      title: "Business Ledger Pulse",
      sub: scope,
      span: 12,
      help: "Store accounts after GST, COGS, shipping, RTO, payment fees, ads and fixed costs.",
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
          : (gState === "ga4_only" ? `${fmt.num(d.ga4?.search_bridge?.sessions || 0)} GA4 search sessions` : "Not set up yet"),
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
        title: "Ads Manager",
        href: "#manager",
        pill: K.chip("Live", "good"),
        metric: "Campaigns & Ads",
        sub: "Live toggles, setup leak guard & PAUSED draft builder",
        cta: "Open Ads Manager ->",
      },
      {
        title: "Profit & Unit Economics",
        href: "#profit",
        pill: K.chip("Live", "good"),
        metric: "Campaign P&L",
        sub: "Break-even ROAS, profit waterfall & SKU costs",
        cta: "Open Profit ->",
      },
      {
        title: "Brand Brain",
        href: "#brandbrain",
        pill: pulse.pending ? K.chip("Loading", "neutral") : K.chip("Synced", "good"),
        metric: `Brain ${!pulse.pending && bb.score != null ? bb.score + "/100" : DASH}`,
        sub: `${bb.files_ok || 0}/${bb.files_total || 9} files grounded`,
        cta: "Open Brand Brain ->",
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
      help: "One tap into each desk: Meta, Google, creative, ads manager, profit and Brand Brain.",
      body: grid,
    });
  }

  function buildMorningCoffee(ctx, d, boardData, structData) {
    const funnels = (structData && structData.funnels) || [];
    // Active campaigns only (never show paused/ended campaigns like past sales even on longer ranges)
    const camps = funnels.flatMap((f) => f.campaigns || []).filter((c) => c.is_active !== false);
    const be = d.breakeven_roas || (structData && structData.breakeven_roas) || null;
    const winners = be ? camps.filter((c) => c.roas >= be && c.spend > 0).sort((a, b) => b.profit - a.profit) : [];
    const leaks = be ? camps.filter((c) => c.roas < be && c.spend > 0).sort((a, b) => a.profit - b.profit) : [];
    const topWins = winners.slice(0, 2);
    const topLeaks = leaks.slice(0, 3);
    const totalLeakDrag = topLeaks.reduce((sum, c) => sum + Math.min(0, +c.profit || 0), 0);
    // Proposals live only on the Board (PRD-21 section 7): the top waiting cards, each opening the Board.
    const moves = ((boardData && boardData.cards) || []).filter((c) => c.stage === "proposed")
      .sort((a, b) => (+b.money_at_stake || 0) - (+a.money_at_stake || 0)).slice(0, 3);

    async function pauseCampaignDirect(lk, btn) {
      UI.modal({
        title: `Pause ${lk.name}?`,
        body: (box) => {
          box.append(h("p", { style: { margin: 0, color: "var(--muted)" } },
            `Pauses this campaign directly in Meta via MCP (${fmt.roas(lk.roas)} ROAS · ${fmt.inr(lk.spend)} spend).`));
        },
        actions: [
          { label: "Cancel", kind: "text" },
          {
            label: "Pause now",
            kind: "danger",
            onClick: async () => {
              btn.disabled = true;
              btn.textContent = "Pausing…";
              try {
                const res = await ctx.api("/api/controls", {
                  method: "POST",
                  body: { level: "campaign", entity_id: String(lk.id), action: "pause", why: "Paused from Top Money Leaks" },
                });
                if (res && res.status === "running" && res.ticket_id) {
                  UI.toast(`Pausing ${lk.name} in Meta…`, "ok");
                  // Poll briefly for Meta MCP verification receipt
                  for (let i = 0; i < 12; i++) {
                    await new Promise((r) => setTimeout(r, 1500));
                    const list = await ctx.api("/api/controls", { fresh: true }).catch(() => null);
                    const hit = (list && list.items || list || []).find && (list.items || list).find((x) => x.ticket_id === res.ticket_id);
                    if (hit && hit.status === "done") {
                      btn.textContent = "Paused";
                      UI.toast(hit.result || `Paused ${lk.name} in Meta.`, "ok");
                      return;
                    }
                    if (hit && hit.status === "failed") {
                      btn.disabled = false;
                      btn.textContent = "Pause";
                      UI.toast(hit.result || `Could not pause ${lk.name}.`, "err");
                      return;
                    }
                  }
                  btn.textContent = "Paused";
                } else if (res && res.dry_run) {
                  btn.textContent = "Dry run";
                  UI.toast(res.result || `Dry run: would pause ${lk.name}.`, "warn");
                } else {
                  btn.textContent = "Paused";
                  UI.toast((res && res.result) || `Paused ${lk.name}.`, "ok");
                }
              } catch (e) {
                btn.disabled = false;
                btn.textContent = "Pause";
                UI.toast(e.message || `Could not pause ${lk.name}.`, "err");
              }
            },
          },
        ],
      });
    }

    const buildAuditBrief = () => {
      const brandName = (ctx && ctx.brand && ctx.brand.name) || "Brand";
      const lines = [`*Leak & Scale Audit: ${brandName}*`, ""];
      if (topLeaks.length) {
        lines.push(`*Top Money Leaks (${fmt.inr(Math.abs(totalLeakDrag))} est. drag):*`);
        topLeaks.forEach((c, i) => lines.push(`${i + 1}. ${c.name} - ${fmt.roas(c.roas)} ROAS on ${fmt.inr(c.spend)} spend (est. ${fmt.inr(c.profit, { sign: true })})`));
      } else {
        lines.push("*Money Leaks:* None. All active campaigns beat break-even.");
      }
      lines.push("");
      if (topWins.length) {
        lines.push("*Top Winners to Scale:*");
        topWins.forEach((c, i) => lines.push(`${i + 1}. ${c.name} - ${fmt.roas(c.roas)} ROAS on ${fmt.inr(c.spend)} spend (est. ${fmt.inr(c.profit, { sign: true })})`));
      }
      if (moves.length) {
        lines.push("", `*Waiting for Approval (${moves.length}):*`);
        moves.forEach((m, i) => lines.push(`${i + 1}. ${m.title}`));
      }
      return lines.join("\n");
    };

    const copyAuditBtn = h("button", {
      type: "button",
      class: "btn line xs",
      onclick: async () => {
        const text = buildAuditBrief();
        try {
          await navigator.clipboard.writeText(text);
          UI.toast("Copied audit brief.", "ok");
        } catch {
          UI.toast("Could not copy automatically.", "warn");
        }
      },
    }, "Copy Brief");

    const auditBanner = h("div", { class: "bov-audit-bar" },
      h("div", { class: "bov-audit-summary" },
        h("strong", null, "Active Campaigns"),
        h("span", { class: "muted num" },
          topLeaks.length
            ? `${topLeaks.length} leak${topLeaks.length === 1 ? "" : "s"} (${fmt.inr(Math.abs(totalLeakDrag))} drag) · ${topWins.length} winner${topWins.length === 1 ? "" : "s"}`
            : (topWins.length ? `${topWins.length} winner${topWins.length === 1 ? "" : "s"} above ${be ? fmt.roas(be) : "-"} b/e · zero leaks` : (be ? `No active Meta spend above ${fmt.roas(be)} b/e` : "Add COGS to set break-even")))),
      h("div", { class: "bov-audit-acts" }, copyAuditBtn));

    return h("section", { class: "bov-audit-wrap", "aria-label": "Active Campaigns Audit" },
      auditBanner,
      h("div", { class: "bov-coffee" },
        // 1. Top Winners to Scale
        h("div", { class: "bov-coffee-card" },
          h("div", { class: "bov-coffee-hd" },
            h("span", null, h("i", { class: "bov-coffee-dot ok" }), "Winners to Scale"),
            topWins[0] ? h("span", { class: "num up" }, `${fmt.roas(topWins[0].roas)} ROAS`) : null),
          topWins.length
            ? h("div", { class: "bov-coffee-moves" }, topWins.map((w) => h("div", { class: "bov-coffee-move" },
                h("div", { class: "bov-audit-item" },
                  h("b", { title: w.name }, w.name),
                  h("small", { class: "num muted" }, `${fmt.roas(w.roas)} ROAS · ${fmt.inr(w.spend)} spend · ${fmt.inr(w.profit, { sign: true })}`)),
                h("a", { class: "btn xs line", href: "#simulator" }, "Scale"))))
            : h("div", { class: "bov-coffee-sub" }, "No active winners above break-even yet."),
          h("div", { class: "bov-coffee-acts" },
            h("a", { class: "btn xs line", href: "#simulator" }, "Simulate Scale"),
            h("a", { class: "btn xs line", href: "#brand-structure", title: "Spend and profit split by funnel stage (TOF, MOF, BOF)" }, "Funnel Spend"))),
        // 2. Top Money Leaks
        h("div", { class: "bov-coffee-card" },
          h("div", { class: "bov-coffee-hd" },
            h("span", null, h("i", { class: "bov-coffee-dot bad" }), "Top Money Leaks"),
            topLeaks.length ? h("span", { class: "num neg" }, `${fmt.inr(totalLeakDrag, { sign: true })}`) : h("span", { class: "up" }, "No leaks")),
          topLeaks.length
            ? h("div", { class: "bov-coffee-moves" }, topLeaks.map((lk) => h("div", { class: "bov-coffee-move" },
                h("div", { class: "bov-audit-item" },
                  h("b", { title: lk.name }, lk.name),
                  h("small", { class: "num muted" }, `${fmt.roas(lk.roas)} ROAS · ${fmt.inr(lk.spend)} spend · ${fmt.inr(lk.profit, { sign: true })}`)),
                h("button", {
                  type: "button",
                  class: "btn xs line",
                  title: "Pause this campaign directly in Meta via MCP",
                  onclick: (ev) => pauseCampaignDirect(lk, ev.currentTarget),
                }, "Pause"))))
            : h("div", { class: "bov-coffee-sub" }, be ? `All active campaigns beat ${fmt.roas(be)} b/e.` : "Add COGS to calculate break-even."),
          h("div", { class: "bov-coffee-acts" },
            h("a", { class: "btn xs line", href: "#profit" }, "View Profit"),
            h("a", { class: "btn xs line", href: "#board" }, "Open Board"))),
        // 3. Top 3 Moves Today
        h("div", { class: "bov-coffee-card" },
          h("div", { class: "bov-coffee-hd" },
            h("span", null, h("i", { class: "bov-coffee-dot acc" }), "Waiting for your yes"),
            h("span", null, boardData && boardData.counts ? `${boardData.counts.proposed || 0} on Board` : "Board")),
          moves.length
            ? h("div", { class: "bov-coffee-moves" }, moves.map((m) => h("div", { class: "bov-coffee-move" },
                h("span", { title: m.title }, m.title),
                h("a", { class: "btn xs line", href: `#board/${encodeURIComponent(m.id)}` }, "Open"))))
            : h("div", { class: "bov-coffee-sub" }, boardData ? "Nothing waiting." : "Open the Board."),
          h("div", { class: "bov-coffee-acts" },
            h("a", { class: "btn xs line", href: "#board" }, "Open Board")))));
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
      body: "Store sales, ad spend and profit across every channel, in one view.",
      more: "mer",
    });

    // Smart Date Fallback or 1-Click Setup Spotlight when no data is in view
    const revNow = d?.overall?.store_revenue || 0;
    const spendNow = d?.overall?.total_ad_spend || 0;
    const lastData = ctx.brand && ctx.brand.data_to;
    if (!d.has_data) {
      el.append(K.nextStep({
        kicker: "Quick start",
        title: "Connect Meta Ads and Shopify to see live profit",
        hint: "Sign in once with 1-click MCP (zero API keys, zero AI cost). Everything fills in automatically.",
        action: { label: "Connect in 1 click ->", href: "#connections" },
        secondary: { label: "Add a brand", href: "#onboarding" },
      }));
    } else if (revNow === 0 && spendNow === 0 && lastData && lastData !== "None") {
      el.append(h("div", { class: "bov-stale-banner" },
        h("span", null, `No data in this range. Data runs to ${fmt.date(lastData, { year: true })}.`),
        h("div", { style: { display: "flex", gap: "8px" } },
          h("button", {
            type: "button", class: "btn xs primary",
            onclick: () => {
              if (UI && typeof UI.setRange === "function") UI.setRange("30d");
              else location.hash = "#brand-overview";
            },
          }, "Jump to 30d Window"),
          h("a", { class: "btn xs line", href: "#control-center/sync" }, "Sync Live Now ->"))));
    }

    CUR.redraw = () => render(el, ctx);
    const tk = buildTakeaway(d, ctx);
    CUR.tk = tk; CUR.d = d;
    el.append(tk);

    // Executive "Morning Coffee" 60-Second Mode slot (hydrated asynchronously for <50ms paint)
    const coffeeSlot = h("div");
    el.append(coffeeSlot);
    Promise.all([
      ctx.api("/api/desk/board").catch(() => null),   // read only: no pull, no agent run (the old agents overview could run the loop)
      ctx.api("/api/desk/os/structure?days=30&active_only=1").catch(() => null),
    ]).then(([bd, st]) => {
      if (!coffeeSlot.isConnected) return;
      coffeeSlot.replaceWith(buildMorningCoffee(ctx, d, bd, st));
    });

    const cards = [
      chartCard(d),
      channelsCard(d),
    ].filter(Boolean);

    K.layout(el, "brand-overview", cards);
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
    const nextTk = buildTakeaway(full, ctx);
    tk.replaceWith(nextTk);
    if (CUR.tk === tk) { CUR.tk = nextTk; CUR.d = full; }
    if (desks && desks.isConnected) desks.replaceChildren(...desksCard(full).childNodes);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "brand-overview",
    label: "Overall Brand",
    icon: ICON,
    render,
    dates: true,
    keywords: "brand executive summary blended mer poas store revenue meta google ga4 founder",
    about: "Store sales, ad spend and profit across every channel, in one view.",
  });
})();
