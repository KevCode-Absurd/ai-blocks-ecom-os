/* Channels mix: every store and ad channel together, for blended numbers (Linear direction, 28 Nov).
   Metric header: blended MER (store sales ÷ all ad spend), ad spend, store sales, blended CAC and Meta's claim ratio, each
   with a 90-day sparkline and a ▲▼ of the last 7 days against the last 30. Then cards the person can move or hide:
   1. MER: daily MER with a 7-day rolling average and a ±1 sd band (or the 7-day MER line, or sales vs spend).
   2. Spend share: a donut of the last 30 days' ad spend by connected channel; the channels not connected, with Set up.
   3. Spend by week: stacked columns, Meta and the other channels.
   4. Meta says vs the store: Meta's claimed sales against the store's real sales (7-day totals), or one dot a day.
   5. Claim ratio: Meta's claim ÷ store sales on 7-day totals; the 7- and 30-day numbers as a dense table.
   6. Sources: each source's state as a dot and a word, steps and key slots (set or not set, never values) in a fold.
   Reads GET /api/mix only. Writes nothing. Styles: screens/mix.css (mx-). */
(() => {
  "use strict";
  const { h, fmt } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 4v8l6 4"/><path d="M12 12 5.5 16.5"/></svg>';
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const ratio = (v) => (ok(v) ? (+v).toFixed(2) + "×" : "—");
  const ch = (a, b) => (ok(a) && ok(b) && +b ? a / b - 1 : null);
  const dot = (t, word) => h("span", { class: "mx-st" }, h("i", { class: ["mx-dot", t], "aria-hidden": "true" }), word);

  function render(el, ctx) {
    el.classList.add("mx");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/mix").then((d) => draw(el, d, ctx),
      () => K.emptyState(el, { art: "chart", title: "Could not read the channel mix", action: { label: "Try again", onClick: () => render(el, ctx) } }));
  }

  /* 7-day rolling sums of a daily field, so one big sale day does not swing the line */
  function roll(daily, key) {
    return daily.map((r, i) => {
      if (i < 6) return { x: r.date, y: null };
      let s = 0; for (let k = i - 6; k <= i; k++) s += +daily[k][key] || 0;
      return { x: r.date, y: s };
    }).filter((p) => p.y !== null);
  }

  /* ------------------------------------------------------------------ metric header */
  function header(d, tools) {
    const w30 = d.windows["30"], w7 = d.windows["7"], D = d.daily || [], lab = D.map((r) => r.date), f = d.flag || {};
    const utm = w30.overclaim_basis === "utm";
    const metaSpend30 = ok(w30.total_spend) && ok(w30.meta_share) ? +w30.total_spend * +w30.meta_share : (d.only_meta && ok(w30.total_spend) ? +w30.total_spend : null);
    const activeChannels = (d.spend_mix || []).filter((r) => r.connected && ok(r.spend_30)).length;
    const sources = d.sources || [];
    const catalog = [
      { id: "mer", name: "Blended MER", group: "Return", note: "All store sales ÷ all ad spend (30d)",
        make: () => ({ id: "mx-mer", label: K.term("mer"), value: fmt.roas(w30.mer, { exact: true }), delta: ch(w7.mer, w30.mer), deltaTitle: "last 7 days vs the last 30",
          sub: `7d ${fmt.roas(w7.mer, { exact: true })}`, spark: D.map((r) => r.mer_7d), labels: lab, sparkFmt: (v) => fmt.roas(v, { exact: true }),
          help: `All store sales ÷ all ad spend, last 30 days${d.only_meta ? " (only Meta connected)" : ""}. It cannot double count a sale.` }) },
      { id: "spend", name: "Total ad spend", group: "Spend", note: "All connected ad channels over 30 days",
        make: () => ({ id: "mx-spend", label: K.term("spend"), num: w30.total_spend, fmt: (v) => fmt.inr(v), good: "none", delta: ch(w7.total_spend / 7, w30.total_spend / 30), deltaTitle: "daily average, last 7 days vs the last 30",
          sub: d.only_meta ? "30d · Meta" : `30d · Meta ${fmt.pct(w30.meta_share)}`, spark: D.map((r) => r.total_spend), labels: lab }) },
      { id: "store", name: "Store sales", group: "Store", note: "Total store revenue over 30 days",
        make: () => ({ id: "mx-store", label: "Store sales", num: w30.store_revenue, fmt: (v) => fmt.inr(v), delta: ch(w7.store_revenue / 7, w30.store_revenue / 30), deltaTitle: "daily average, last 7 days vs the last 30",
          sub: `${fmt.num(w30.store_orders)} orders`, spark: D.map((r) => r.store_revenue), labels: lab }) },
      { id: "cac", name: "Blended CAC", group: "Efficiency", note: "All ad spend ÷ new customers (30d)",
        make: () => ({ id: "mx-cac", label: "Blended CAC", value: ok(w30.blended_cac) ? fmt.inr(w30.blended_cac) : "—",
          sub: ok(w30.blended_cac) ? `${fmt.num(w30.new_customers)} new${w30.cac_partial ? " · partial" : ""}` : "few buyer ids",
          help: `All ad spend ÷ first-time buyers. ${Math.round((w30.customer_coverage || 0) * 100)}% of orders carry a buyer id${w30.cac_partial ? ", so this reads high" : ""}.` }) },
      { id: "claim", name: "Meta claim ratio", group: "Attribution", note: "Meta claimed sales vs store or tagged sales",
        make: () => ({ id: "mx-claim", label: "Meta claims", value: ratio(w30.overclaim_ratio), delta: ch(w7.overclaim_ratio, w30.overclaim_ratio), good: "none", deltaTitle: "last 7 days vs the last 30",
          sub: utm ? "of tagged sales" : "of store sales", spark: D.map((r) => r.overclaim_7d), labels: lab, sparkFmt: ratio,
          help: utm ? "Meta's claimed sales ÷ the sales of orders the store tags as Meta (UTM or click id)." : "Meta's claimed sales ÷ everything the store sold. Above 1× would mean Meta claims more than the whole store sold." }) },
      { id: "meta_share", name: "Meta spend share", group: "Spend", note: "Meta's share of total 30-day ad spend",
        make: () => (ok(w30.meta_share) ? { id: "mx-mshare", label: "Meta spend share", value: fmt.pct(w30.meta_share),
          sub: d.only_meta ? "only Meta connected" : `${fmt.num(activeChannels)} active channels`,
          help: "Share of all connected ad spend going to Meta over the last 30 days." } : null) },
      { id: "unclaimed_share", name: "Unclaimed sales share", group: "Attribution", note: "Store revenue not claimed by any ad channel",
        make: () => (ok(w30.unclaimed_revenue) && ok(w30.store_revenue) && +w30.store_revenue > 0 ? { id: "mx-uncl", label: "Unclaimed share", value: fmt.pct(+w30.unclaimed_revenue / +w30.store_revenue),
          sub: `${fmt.inr(w30.unclaimed_revenue)} · 30d`,
          help: "Share of 30-day store sales not claimed by any ad channel: organic, direct, repeat buyers, word of mouth." } : null) },
      { id: "organic_share", name: "Organic / email share", group: "Attribution", note: "Store sales attributed to organic or email (30d)",
        make: () => (ok(w30.organic_revenue) && ok(w30.store_revenue) && +w30.store_revenue > 0 ? { id: "mx-org", label: "Organic / email", value: fmt.pct(+w30.organic_revenue / +w30.store_revenue),
          sub: `${fmt.inr(w30.organic_revenue)} · 30d`,
          help: "Share of 30-day store sales from organic or email traffic." } : null) },
      { id: "meta_rev", name: "Meta claimed sales", group: "Attribution", note: "Sales Meta claims over the last 30 days",
        make: () => (ok(w30.meta_claimed_value) ? { id: "mx-mrev", label: "Meta claimed", num: w30.meta_claimed_value, fmt: (v) => fmt.inr(v),
          delta: ch(w7.meta_claimed_value / 7, w30.meta_claimed_value / 30), deltaTitle: "daily average, last 7 days vs the last 30",
          sub: ok(w30.meta_claimed_purchases) ? `${fmt.num(w30.meta_claimed_purchases)} purchases` : "30d",
          help: "Total revenue Meta attributes to ads over the last 30 days." } : null) },
      { id: "meta_roas", name: "Meta ROAS, 30d", group: "Return", note: "Meta claimed sales ÷ Meta ad spend (30d)",
        make: () => (ok(w30.meta_claimed_value) && metaSpend30 !== null && metaSpend30 > 0 ? { id: "mx-mroas", label: K.term("roas"), value: fmt.roas(+w30.meta_claimed_value / metaSpend30, { exact: true }),
          sub: `vs ${fmt.roas(w30.mer, { exact: true })} MER`,
          help: "Meta's claimed sales ÷ Meta ad spend over the last 30 days, compared with blended MER." } : null) },
      { id: "store_aov", name: "Store AOV, 30d", group: "Store", note: "Average order value across all store orders",
        make: () => (ok(w30.store_revenue) && ok(w30.store_orders) && +w30.store_orders > 0 ? { id: "mx-aov", label: K.term("aov"), num: +w30.store_revenue / +w30.store_orders, fmt: (v) => fmt.inr(v),
          sub: `${fmt.num(w30.store_orders)} orders`,
          help: "30-day store sales ÷ all store orders." } : null) },
      { id: "store_cpo", name: "Blended CPO, 30d", group: "Efficiency", note: "All ad spend ÷ all store orders (new + repeat)",
        make: () => (ok(w30.total_spend) && ok(w30.store_orders) && +w30.store_orders > 0 ? { id: "mx-cpo", label: "Blended CPO", num: +w30.total_spend / +w30.store_orders, fmt: (v) => fmt.inr(v),
          sub: "spend ÷ all orders",
          help: "Total 30-day ad spend ÷ every store order (new and repeat buyers)." } : null) },
      { id: "mer_7d", name: "Blended MER, 7d", group: "Return", note: "Short-term store sales ÷ ad spend over 7 days",
        make: () => (ok(w7.mer) ? { id: "mx-mer7", label: "MER, 7d", value: fmt.roas(w7.mer, { exact: true }), delta: ch(w7.mer, w30.mer), deltaTitle: "last 7 days vs the last 30",
          sub: `30d ${fmt.roas(w30.mer, { exact: true })}`,
          help: "All store sales ÷ all ad spend over the last 7 days." } : null) },
      { id: "sources", name: "Connected sources", group: "Setup", note: "Store and ad feeds currently connected",
        make: () => (sources.length ? { id: "mx-srcs", label: "Sources", value: `${sources.filter((s) => s.connected).length}/${sources.length}`,
          sub: d.only_meta ? "Meta + store only" : "connected",
          help: "Connected data feeds contributing to the blended channel mix." } : null) },
    ];
    return K.takeaway({
      verdict: f.moved ? "attention" : "neutral",
      status: d.only_meta ? "Only Meta connected" : f.moved ? `Claim moved ${f.change_pct > 0 ? "+" : "−"}${Math.abs(f.change_pct)}%` : "Claim steady",
      say: [d.only_meta ? d.note : null, f.text].filter(Boolean).join(" "),
      metricsKey: "mix",
      defaults: ["mer", "spend", "store", "cac", "claim"],
      max: 10,
      catalog,
      tools,
      more: { title: "How the blend is worked out", body: (b) => b.append(...Object.entries(d.basis || {}).map(([k, v]) =>
        h("section", { class: "dr-sec" }, h("h3", null, k === "store_revenue" ? "Store sales" : k === "meta" ? "Meta's numbers" : k === "new_customer" ? "New buyer" : k), h("p", null, v))),
        h("section", { class: "dr-sec" }, h("h3", null, "Data"), h("p", null, `To ${fmt.date(d.as_of, { year: true })}. ${d.note || ""}`))) },
    });
  }

  /* ------------------------------------------------------------------ 1. MER */
  function merCard(d) {
    const D = d.daily || [], box = h("div", { class: "mx-big" });
    const daily = D.map((r) => ({ x: r.date, y: ok(r.total_spend) && +r.total_spend > 0 ? r.store_revenue / r.total_spend : null }));
    const views = {
      trend() { K.charts.trend(box, daily, { window: 7, yFmt: (v) => fmt.roas(v), name: "Daily MER", height: 280, label: "MER by day with a 7-day average and a ±1 sd band" }); },
      line() { window.UI.charts.line(box, [{ name: "MER on 7-day totals", points: D.filter((r) => ok(r.mer_7d)).map((r) => ({ x: r.date, y: r.mer_7d })), color: "var(--c1)", area: true }],
        { yFmt: (v) => fmt.roas(v), height: 280, label: "MER on 7-day totals, by day", legend: true }); },
      sales() { window.UI.charts.line(box, [{ name: "Store sales, 7d", points: roll(D, "store_revenue"), color: "var(--c1)", area: true }, { name: "Ad spend, 7d", points: roll(D, "total_spend"), color: "var(--s5)" }],
        { yFmt: (v) => fmt.inr(v), height: 280, label: "Store sales and ad spend on 7-day totals" }); },
    };
    let cur = window.UI.store.get("aib-mix-mer") || "line";
    if (!views[cur]) cur = "line";
    const seg = K.seg([{ value: "trend", label: "Daily" }, { value: "line", label: "7-day" }, { value: "sales", label: "Sales vs spend" }], cur,
      (v) => { cur = v; window.UI.store.set("aib-mix-mer", v); views[v](); }, { small: true, label: "MER view" });
    const card = K.card({ id: "mer", title: d.only_meta ? "MER · Meta only" : "Blended MER", sub: `${D.length}d`, span: 8, hero: true, tools: [seg.el], body: box,
      help: "All store sales ÷ all ad spend. Daily shows each day with a 7-day average; the other views use 7-day totals." });
    views[cur]();
    return card;
  }

  /* ------------------------------------------------------------------ 2. spend share */
  function shareCard(d, reload) {
    const on = d.spend_mix.filter((r) => r.connected && ok(r.spend_30)), off = d.spend_mix.filter((r) => !r.connected);
    const total = on.reduce((a, r) => a + +r.spend_30, 0);
    const ring = h("div");
    K.charts.donut(ring, on.map((r) => ({ name: r.label, value: r.spend_30 })), { center: fmt.inr(total), sub: "30 days", fmt: (v) => fmt.inr(v), size: 132, label: "Ad spend by channel, last 30 days" });
    const list = off.length ? h("ul", { class: "mx-off", "aria-label": "Channels not connected" }, off.map((r) => h("li", null, dot("off", r.label),
      r.channel === "google_ads" ? K.setup.button("google_ads", { kind: "text", onDone: reload })
        : h("a", { href: "#mix", class: "lnk", onclick: (e) => { e.preventDefault(); openSources(d, reload); } }, "Add by CSV")))) : null;
    return K.card({ id: "share", title: "Spend share", span: 4, sub: `${on.length}/${d.spend_mix.length} connected`, body: h("div", { class: "mx-share" }, ring, list),
      help: "Where the ad money went in the last 30 days, by channel." });
  }

  /* ------------------------------------------------------------------ 3. spend by week */
  function weeksCard(d) {
    const D = d.daily || [], box = h("div");
    const weeks = [];
    for (let i = D.length % 7; i < D.length; i += 7) {
      const w = D.slice(i, i + 7);
      weeks.push({ label: window.UI.fmt.date(w[0].date), parts: { meta: w.reduce((a, r) => a + (+r.meta_spend || 0), 0), other: w.reduce((a, r) => a + (+r.other_spend || 0), 0) } });
    }
    const keys = [{ key: "meta", name: "Meta" }];
    if (weeks.some((w) => w.parts.other > 0)) keys.push({ key: "other", name: "Other channels" });
    K.charts.stacked(box, weeks, { keys, fmt: (v) => fmt.inr(v), height: 190, label: "Ad spend by week and channel", labelCol: "Week of" });
    return K.card({ id: "weeks", title: "Spend by week", span: 12, sub: `${weeks.length} weeks`, body: box,
      help: "Ad spend per week (7 days ending on the newest day), split by channel. Hover a column for the split." });
  }

  /* ------------------------------------------------------------------ 4. Meta says vs the store */
  function claimCard(d) {
    const w30 = d.windows["30"], D = d.daily || [], f = d.flag || {}, box = h("div", { class: "mx-mid" });
    const views = {
      line() {
        const series = [{ name: "Store sold", points: roll(D, "store_revenue"), color: "var(--c1)", area: true }, { name: "Meta says", points: roll(D, "meta_claimed_value"), color: "var(--s5)" }];
        if (w30.utm_meta_orders) series.push({ name: "Store tags as Meta", points: roll(D, "utm_meta_revenue"), color: "var(--s3)" });
        window.UI.charts.line(box, series, { yFmt: (v) => fmt.inr(v), height: 260, label: "Meta's claimed sales and the store's real sales, 7-day totals", dualAxis: false });
      },
      dots() {
        K.charts.scatter(box, D.filter((r) => ok(r.store_revenue) && ok(r.meta_claimed_value)).map((r) => ({ x: r.store_revenue, y: r.meta_claimed_value, label: `${window.UI.fmt.weekday(r.date)} ${window.UI.fmt.date(r.date)}`,
          extra: [{ value: ratio(r.store_revenue ? r.meta_claimed_value / r.store_revenue : null), name: "claim ÷ store", color: "transparent" }] })),
        { xFmt: (v) => fmt.inr(v), yFmt: (v) => fmt.inr(v), xLabel: "Store sold", yLabel: "Meta says", height: 260, label: "One dot a day: store sales against Meta's claimed sales" });
      },
    };
    let cur = window.UI.store.get("aib-mix-claim") || "line";
    if (!views[cur]) cur = "line";
    const seg = K.seg([{ value: "line", label: "7-day" }, { value: "dots", label: "By day" }], cur, (v) => { cur = v; window.UI.store.set("aib-mix-claim", v); views[v](); }, { small: true, label: "Claim view" });
    const card = K.card({ id: "claim", title: "Meta says vs the store", span: 8, sub: f.moved ? `moved ${f.change_pct > 0 ? "+" : "−"}${Math.abs(f.change_pct)}%` : "steady", tools: [seg.el], body: box,
      help: "Meta counts sales after an ad view or click. The store counts each real order once. The gap came from elsewhere." });
    views[cur]();
    return card;
  }

  /* ------------------------------------------------------------------ 5. claim ratio and the numbers */
  function ratioCard(d) {
    const w30 = d.windows["30"], w7 = d.windows["7"], D = d.daily || [], utm = w30.overclaim_basis === "utm";
    const chart = h("div");
    window.UI.charts.line(chart, [{ name: "Claim ÷ store, 7d", points: D.filter((r) => ok(r.overclaim_7d)).map((r) => ({ x: r.date, y: r.overclaim_7d })), color: "var(--c1)" }],
      { yFmt: ratio, height: 130, label: "Meta's claim ratio on 7-day totals", legend: true });
    const th = (t, tipText, n) => { const c = h("th", { scope: "col", class: n ? "n" : null }, t); if (tipText) K.tip(c, tipText); return c; };
    const row = (k, a, b, why) => { const td = h("td", null, k); if (why) K.tip(td, why); return h("tr", null, td, h("td", { class: "n" }, a), h("td", { class: "n" }, b)); };
    const table = h("div", { class: "tw mx-tw" }, h("table", { class: "led mx-t" },
      h("thead", null, h("tr", null, th(""), th("7 days", null, true), th("30 days", null, true))),
      h("tbody", null,
        row("Meta says it sold", fmt.inr(w7.meta_claimed_value), fmt.inr(w30.meta_claimed_value)),
        row("Store sold", fmt.inr(w7.store_revenue), fmt.inr(w30.store_revenue)),
        w30.utm_meta_orders ? row("Store tags as Meta", fmt.inr(w7.utm_meta_revenue), fmt.inr(w30.utm_meta_revenue), "Orders whose last visit carried a Meta UTM or a Meta click id.") : null,
        row("Meta purchases", fmt.num(w7.meta_claimed_purchases), fmt.num(w30.meta_claimed_purchases)),
        row("Store orders", fmt.num(w7.store_orders), fmt.num(w30.store_orders)),
        row(utm ? "Over-claim (÷ tagged)" : "Claim ÷ all sales", ratio(w7.overclaim_ratio), ratio(w30.overclaim_ratio),
          utm ? "Meta's claim ÷ sales the store tags as Meta. A little above 1× is normal." : "With no UTMs on the orders, Meta's claim is set against everything the store sold."),
        row("Claimed by no channel", fmt.inr(w7.unclaimed_revenue), fmt.inr(w30.unclaimed_revenue), "Store sales minus what every channel claims: organic, direct, repeat buyers, word of mouth."),
        ok(w30.organic_revenue) ? row("Organic or email", fmt.inr(w7.organic_revenue), fmt.inr(w30.organic_revenue)) : null)));
    const mt = d.meta_totals_check || {};
    const attr = dot(mt.status === "green" ? "ok" : mt.status === "gap" ? "bad" : "off", mt.status === "green" ? "Meta totals match" : mt.status === "gap" ? "Meta totals gap" : "Not checked");
    K.tip(attr, `${mt.note || ""} Attribution: ${d.meta_attribution && d.meta_attribution !== "default" ? d.meta_attribution : "the account's default (7-day click, 1-day view)"}.`);
    return K.card({ id: "ratio", title: "Claim ratio", span: 4, tools: [attr], body: h("div", null, chart, table),
      help: "Meta's claimed sales ÷ store sales, on 7-day totals. The dot checks our Meta data still matches Meta." });
  }

  /* ------------------------------------------------------------------ 6. sources */
  /* a source row: a dot, one word, the route and rows, an (i) with the server's note, and one Set up button
     (PRD 25: no steps, key names or file paths on the screen) */
  const FLOW = { google_ads: "google_ads", store: "shopify", meta: "meta" };
  function sourceRow(s, reload) {
    const t = s.connected ? "ok" : s.configured ? "bad" : "off";
    const word = s.connected ? "Connected" : s.configured ? "Set up, no rows yet" : s.kind === "derived" ? "Worked out" : "Not connected";
    const meta = [s.route && s.route !== "not set" ? s.route : null, s.rows ? `${fmt.num(s.rows)} rows` : null, s.newest ? `to ${fmt.date(s.newest)}` : null].filter(Boolean).join(" · ");
    const csvSteps = !FLOW[s.id] && s.kind !== "derived" && !s.connected && (s.steps || []).length ? "To add: " + s.steps.map((x) => x.text).join(" ") : null;
    const why = [s.note, s.error, ...(s.problems || []), csvSteps].filter(Boolean).join(" ");
    const flow = FLOW[s.id];
    const wantsSetup = flow && s.kind !== "derived" && (!s.connected || (s.id === "store" && !s.in_use_api));
    const act = wantsSetup ? K.setup.button(flow, { label: s.connected ? "Add order details" : "Set up", kind: s.connected ? "" : "primary", onDone: reload }) : null;
    const sw = h("span", { class: "mx-sw" }, word, (s.problems || []).length ? ` · ${s.problems.length} to fix` : "", s.error ? " · error" : "", why ? K.help(why) : null);
    return h("div", { class: ["mx-src", t], id: `mx-src-${s.id}` },
      h("div", { class: "mx-row" }, dot(t, s.label), sw, h("span", { class: "mx-sm num" }, meta), act || h("span")));
  }
  /* secondary: the source list opens in a side drawer, so the page leads with the blend (PRD 25) */
  function openSources(d, reload) {
    const n = d.sources.filter((s) => s.connected).length;
    window.UI.drawer({ title: "Sources", sub: `${n}/${d.sources.length} connected`, body: (b) => b.append(h("div", { class: "mx-srcs" }, d.sources.map((s) => sourceRow(s, reload)))) });
  }
  function setupCard(d, reload) {
    const n = d.sources.filter((s) => s.connected).length;
    return K.card({ id: "sources", title: "Sources", span: 12, sub: `${n}/${d.sources.length} connected`, body: h("div", { class: "mx-srcs" }, d.sources.map((s) => sourceRow(s, reload))),
      help: "Each feed the blended numbers read, and whether it is connected." });
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    if (!d.ready) {
      el.replaceChildren();
      K.emptyState(el, { art: "plug", title: "No blended numbers yet" });
      if (d.sources) K.layout(el, "mix", [setupCard(d, reload)]);
      return;
    }
    const n = (d.sources || []).filter((s) => s.connected).length;
    const src = d.sources ? h("button", { type: "button", class: "btn line sm", onclick: () => openSources(d, reload) }, `Sources ${n}/${d.sources.length}`) : null;
    el.replaceChildren(header(d, src ? [src] : undefined));
    K.layout(el, "mix", [merCard(d), shareCard(d, reload), claimCard(d), ratioCard(d), weeksCard(d)]);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "mix", label: "Channels mix", icon: ICON, render, keywords: "mer blended cac google ads tiktok channels over-claim attribution utm",
    about: "All channels together: store sales per rupee of ad spend, where spend went, and how much Meta claims." });
})();
