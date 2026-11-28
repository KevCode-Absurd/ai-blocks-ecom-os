/* Profit: which campaigns make money after ads, and is the account above break-even? Leads with the desk: profit
   after ads (huge, with a day line and a one-line read-out), the account ROAS gauge against break-even, and spend.
   Then saved views and the campaign rows (spend bar, ROAS dot against the break-even mark, profit-after-ads
   diverging bar, and a column per day of profit or loss). A row opens its detail in a side drawer
   (#profit/<campaign_id> opens one directly). Below: Meta vs store by day and the period's funnel.
   Reads /api/profit only. Styles: the Profit section of app.css plus screens/profit.css (prefix pfx-). */
(() => {
  "use strict";
  const { h, s: svgEl, fmt, charts, info, icons, hover, tip, campaignColor, dates } = window.UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><ellipse cx="9" cy="17.5" rx="5.5" ry="2.2"/><path d="M3.5 17.5v-3c0 1.2 2.5 2.2 5.5 2.2s5.5-1 5.5-2.2v3"/><path d="M3.5 14.5v-3c0 1.2 2.5 2.2 5.5 2.2s5.5-1 5.5-2.2v3"/><ellipse cx="9" cy="11.5" rx="5.5" ry="2.2"/><path d="M15.5 8.5 20 4M16.5 4H20v3.5"/></svg>';
  const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  const SORT = '<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M5 8 1 2h8z"/></svg>';
  const html = (s) => h("span", { html: s, style: { display: "contents" } });
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const TIER = { POAS_EXACT: ["Exact costs", "pos", "Profit uses the real cost of every product sold."],
    POAS_ESTIMATED: ["Estimated costs", "warn", "Profit uses category margins, not exact product costs. Add SKU costs for exact profit."],
    ROAS_MER_FALLBACK: ["No costs yet", "neg", "No product costs yet, so profit is a rough guess. Add SKU costs in Costs."] };
  const STAGE = { TOF: "New buyers", MOF: "Warm buyers", BOF: "Retarget" };

  // keep the owner's choices while they move between screens
  const st = { view: "all", sort: "spend", dir: -1, days: "all" };

  /** "BL - TOF - Diwali Sale - Foundation campaign - 24/10" -> {name: "Diwali Sale - Foundation campaign", stage: "TOF", made: "24/10"} */
  function parseName(full) {
    const parts = String(full || "").split(/\s+[-–—�]\s+/);
    let stage = null, made = null;
    if (parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) { stage = parts[1].toUpperCase(); parts.splice(0, 2); }
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) made = parts.pop();
    return { name: parts.join(" - ") || full, stage, made };
  }

  /* ------------------------------------------------------------------ the desk: profit after ads, ROAS meter, spend */
  /** every campaign's day profit and spend added up, one point per day of the range */
  function accountDays(d) {
    const by = new Map();
    for (const c of d.campaigns || []) for (const x of c.daily || []) {
      const o = by.get(x.date) || { date: x.date, spend: 0, profit: 0 };
      o.spend += +x.spend || 0; o.profit += +x.profit || 0; by.set(x.date, o);
    }
    return [...by.values()].sort((a, b) => (a.date < b.date ? -1 : 1));
  }
  function lead(d, pick) {
    const T = d.totals || {}, be = d.breakeven_roas, C = d.campaigns || [];
    const losers = C.filter((c) => c.profit_after_ads < 0), winners = C.filter((c) => c.profit_after_ads > 0);
    const lost = losers.reduce((a, c) => a + c.profit_after_ads, 0);
    const noSaleC = C.filter((c) => !(c.purchases > 0)), noSale = noSaleC.reduce((a, c) => a + (c.spend || 0), 0);
    const tier = TIER[d.margin_tier] || [String(d.margin_tier || "Unknown costs").toLowerCase().replace(/_/g, " "), "hold", "How profit is costed for this brand."];
    const pa = +T.profit_after_ads || 0, under = ok(be) && ok(T.roas) && T.roas < be;
    const days = accountDays(d), lab = days.map((x) => x.date);
    const gap = ok(be) && ok(T.roas) && be ? T.roas / be - 1 : null;
    const drag = losers.slice().sort((a, b) => a.profit_after_ads - b.profit_after_ads)[0];
    const star = winners.slice().sort((a, b) => b.profit_after_ads - a.profit_after_ads)[0];

    // one line in plain words, computed from the numbers
    const pct = (g) => `${Math.round(Math.abs(g) * 100)}% ${g >= 0 ? "above" : "under"}`;
    const say = !C.length ? h("p", { class: "pfx-say" }, "No campaign spent in these days.")
      : pa < 0 ? h("p", { class: "pfx-say" }, "Losing ", h("b", { class: "neg-t" }, fmt.inr(-pa)), " after ads. ",
        gap !== null ? ["ROAS is ", h("b", null, pct(gap)), " break-even; "] : "", h("b", null, `${losers.length} of ${C.length}`), " campaigns lose money.")
      : h("p", { class: "pfx-say" }, "Making ", h("b", { class: "pos-t" }, fmt.inr(pa)), " after ads. ",
        gap !== null ? ["ROAS is ", h("b", null, pct(gap)), " break-even; "] : "", h("b", null, `${winners.length} of ${C.length}`), " campaigns make money.");

    const jump = (c, word, cls) => {
      const n = parseName(c.campaign);
      return h("button", { type: "button", class: "pfx-jump", onclick: () => pick(c), "aria-label": `${word}: ${n.name}, ${fmt.inr(c.profit_after_ads, { sign: true })}. Open details.` },
        h("span", { class: "pfx-jw" }, word), h("span", { class: "pfx-jn", title: c.campaign }, n.name), h("b", { class: ["num", cls] }, fmt.inr(c.profit_after_ads, { sign: true })), html(ARROW));
    };

    const gaugeBox = h("div", { class: "pfx-g" });
    const need = gap !== null && gap < 0 ? 1 / (1 + gap) - 1 : null;
    const stat = (label, why, value, cls, sub, spark) => h("div", { class: "pfx-st" },
      h("span", { class: "pfx-l" }, label, why ? info(why) : null), h("b", { class: ["num", cls] }, value), sub ? h("small", null, sub) : null, spark ? html(spark) : null);
    const hero = h("section", { class: ["card", "pfx-hero"], "aria-label": "Money in this period" },
      h("div", { class: "pfx-main" },
        h("span", { class: "pfx-l" }, `Profit after ads · ${days.length || "these"} days`, info(d.how || "Gross profit minus ad spend.")),
        h("b", { class: ["pfx-big", "num", pa < 0 ? "neg-t" : "pos-t"] }, fmt.inr(pa, { sign: true })),
        say,
        days.length > 1 ? html(charts.spark(days.map((x) => x.profit), { labels: lab, fmt: (v) => fmt.inr(v, { sign: true }), color: pa < 0 ? "var(--neg)" : "var(--pos)", w: 400, h: 56,
          label: `Profit after ads by day, last ${fmt.inr(days[days.length - 1].profit, { sign: true })}` })) : null,
        h("div", { class: "pfx-jumps" }, drag ? jump(drag, "Biggest drag", "neg-t") : null, star ? jump(star, "Best", "pos-t") : null,
          h("span", { class: ["pill", tier[1]], title: tier[2] }, tier[1] === "pos" ? html(icons.check) : html(icons.warn), tier[0]))),
      h("div", { class: "pfx-gw" },
        h("span", { class: "pfx-l" }, "ROAS vs break-even", info(`Meta-credited sales ÷ ad spend. Break-even ${fmt.roas(be, { exact: true })}: below the mark, ads cost you profit.`)),
        gaugeBox,
        need !== null ? h("p", { class: "pfx-need" }, "Needs ", h("b", { class: "num" }, `+${Math.round(need * 100)}%`), " sales per ₹ of spend to break even")
          : gap !== null ? h("p", { class: "pfx-need" }, h("b", { class: "num pos-t" }, `${Math.round(gap * 100)}%`), " headroom above break-even") : null),
      h("div", { class: "pfx-side" },
        stat("Spend", null, fmt.inr(T.spend), null, `${fmt.num(T.purchases)} orders · ${fmt.inr(T.purchases ? T.spend / T.purchases : null)} each`,
          days.length > 1 ? charts.spark(days.map((x) => x.spend), { labels: lab, fmt: (v) => fmt.inr(v), w: 200, h: 30, label: "Spend by day" }) : null),
        stat("Lost by losers", `${losers.length} campaign${losers.length === 1 ? "" : "s"} spent more than they made back in gross profit.`, fmt.inr(lost, { sign: true }), lost < 0 ? "neg-t" : null,
          `${losers.length} of ${C.length} campaigns`),
        stat("Spend, no sale", "Spend on campaigns with zero purchases in these days.", fmt.inr(noSale), null, noSaleC.length ? `${noSaleC.length} campaign${noSaleC.length === 1 ? "" : "s"}` : "None")));
    if (ok(T.roas)) charts.gauge(gaugeBox, { value: T.roas, mark: be, key: "pf-account", label: "Account ROAS", word: ok(be) ? (under ? "Under break-even" : "Above break-even") : "" });
    return hero;
  }

  /* ------------------------------------------------------------------ saved views */
  const VIEWS = [
    { id: "all", label: "All campaigns", test: () => true },
    { id: "losing", label: "Losing money", test: (c) => c.profit_after_ads < 0 },
    { id: "best", label: "Best ROAS", test: (c, be) => ok(c.roas) && c.purchases > 0, top: 5 },
    { id: "live", label: "Live now", test: (c) => c.live },
    { id: "sale", label: "Sale days", test: () => true, days: "sale" },
  ];
  const VIEW_ICON = {
    all: '<svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h16"/></svg>',
    losing: '<svg viewBox="0 0 24 24"><path d="m4 7 6 6 4-4 6 6M20 10v5h-5"/></svg>',
    best: '<svg viewBox="0 0 24 24"><path d="m12 4 2.4 5 5.4.6-4 3.7 1.1 5.3L12 16l-4.9 2.6 1.1-5.3-4-3.7 5.4-.6z"/></svg>',
    live: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M6.3 6.3a8 8 0 0 0 0 11.4M17.7 6.3a8 8 0 0 1 0 11.4"/></svg>',
    sale: '<svg viewBox="0 0 24 24"><path d="M3.5 12.5 11 5h8v8l-7.5 7.5z"/><circle cx="15.5" cy="8.5" r="1.3"/></svg>',
  };

  /* ------------------------------------------------------------------ a campaign's days: one column each, up for profit, down for loss */
  function lastDays(d, n = 30) {
    const out = [];
    if (!d.from || !d.to) return out;
    for (let x = d.from; x <= d.to; x = dates.add(x, 1)) out.push(x);
    return out.slice(-n);
  }
  function dayCols(c, days, mx) {
    const by = new Map((c.daily || []).map((x) => [x.date, x]));
    const step = 5, W = Math.max(step, days.length * step), H = 30, mid = H / 2;
    const up = days.filter((x) => by.get(x) && by.get(x).spend > 0 && by.get(x).profit >= 0).length;
    const live = days.filter((x) => by.get(x) && by.get(x).spend > 0).length;
    const svg = svgEl("svg", { class: "pfx-dc", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img",
      "aria-label": live ? `${up} of ${live} spending days made money` : "No spend in these days" });
    svg.append(svgEl("line", { class: "pfx-dc-z", x1: 0, x2: W, y1: mid, y2: mid }));
    days.forEach((iso, i) => {
      const x = by.get(iso);
      if (!x || !(x.spend > 0)) { svg.append(svgEl("rect", { class: "off", x: i * step + 1, y: mid - 0.5, width: step - 2, height: 1 })); return; }
      const hh = Math.max(1.2, Math.sqrt(Math.min(1, Math.abs(x.profit) / mx)) * (mid - 1)); // square root: small days stay visible
      svg.append(svgEl("rect", { class: x.profit >= 0 ? "p" : "l", x: i * step + 0.75, y: x.profit >= 0 ? mid - hh : mid, width: step - 1.5, height: hh, rx: 0.8 }));
    });
    svg.addEventListener("pointermove", (e) => {
      const r = svg.getBoundingClientRect(), i = Math.max(0, Math.min(days.length - 1, Math.floor(((e.clientX - r.left) / r.width) * days.length)));
      const x = by.get(days[i]);
      tip.show(tip.rows(fmt.date(days[i]), x && x.spend > 0
        ? [{ value: fmt.inr(x.profit, { sign: true }), name: "profit after ads", color: x.profit >= 0 ? "var(--pos)" : "var(--neg)" }, { value: fmt.inr(x.spend), name: "spend", color: "var(--line-2)" }]
        : [{ value: "no spend", color: "var(--line-2)" }]), r.left + ((i + 0.5) / days.length) * r.width, r.top);
    });
    svg.addEventListener("pointerleave", () => tip.hide());
    return svg;
  }

  /* ------------------------------------------------------------------ campaign rows */
  function rows(listEl, d, onPick, onSort) {
    const be = d.breakeven_roas;
    const view = VIEWS.find((v) => v.id === st.view) || VIEWS[0];
    let C = (d.campaigns || []).filter((c) => view.test(c, be));
    const key = { spend: (c) => c.spend || 0, profit: (c) => c.profit_after_ads || 0, roas: (c) => c.roas || 0 }[st.sort];
    C.sort((a, b) => (key(a) - key(b)) * st.dir);
    if (view.id === "best") C = C.sort((a, b) => b.roas - a.roas).slice(0, view.top);
    const all = d.campaigns || [];
    const maxSpend = Math.max(1, ...all.map((c) => c.spend || 0));
    const maxPf = Math.max(1, ...all.map((c) => Math.abs(c.profit_after_ads || 0)));
    const roasMax = Math.max(ok(be) ? be * 1.5 : 1, ...all.map((c) => c.roas || 0)) * 1.05;
    const days = lastDays(d), dset = new Set(days);
    const dayMax = Math.max(1, ...all.flatMap((c) => (c.daily || []).filter((x) => dset.has(x.date)).map((x) => Math.abs(+x.profit || 0))));
    const head = h("div", { class: "cmp-h", role: "row" },
      h("span", null, "Campaign"),
      ...[["spend", "Spend"], ["roas", "ROAS vs break-even"], ["profit", "Profit after ads"]].map(([k, l]) =>
        h("button", { type: "button", "aria-sort": st.sort === k ? (st.dir < 0 ? "descending" : "ascending") : "none",
          onclick: () => { if (st.sort === k) st.dir *= -1; else { st.sort = k; st.dir = -1; } if (onSort) onSort(); rows(listEl, d, onPick, onSort); } }, l, html(SORT))),
      h("span", { class: "pfx-dh" }, `Last ${days.length} days`, info("One column a day: up and green made money after ads, down and red lost it, a flat tick did not spend. Taller is more (same scale on every row).")),
      h("span"));
    const list = h("div", { class: "cmp-list", role: "list" });
    for (const c of C) {
      const n = parseName(c.campaign), color = campaignColor(c.campaign_id);
      const loss = ok(be) && c.roas < be, pf = c.profit_after_ads || 0;
      const row = h("button", { type: "button", class: "cmp-r", role: "listitem",
        "aria-label": `${n.name}: spend ${fmt.inr(c.spend)}, ROAS ${fmt.roas(c.roas)}, profit after ads ${fmt.inr(pf, { sign: true })}. Open details.` },
        h("span", { class: "cmp-n" }, h("i", { class: "dot", style: { background: color } }), h("b", { title: c.campaign }, n.name),
          h("small", null, n.stage ? h("span", { class: "stage" }, STAGE[n.stage] || n.stage) : null, c.live ? h("span", { class: "live" }, "Live") : h("span", { class: "live off" }, "Ended"))),
        h("span", { class: "cmp-sp" }, h("span", null, fmt.inr(c.spend)), h("i", { style: { width: Math.max(1, (c.spend / maxSpend) * 100) + "%", background: color } })),
        h("span", { class: "cmp-ro" }, h("span", { class: loss ? "neg-t" : "pos-t" }, fmt.roas(c.roas)),
          h("span", { class: "sc" }, ok(be) ? h("i", { class: "bem", style: { left: (be / roasMax) * 100 + "%" } }) : null,
            h("i", { class: "d", style: { left: Math.min(100, ((c.roas || 0) / roasMax) * 100) + "%", background: loss ? "var(--neg)" : "var(--pos)" } }))),
        h("span", { class: "cmp-pf" }, h("span", { class: "t" }, h("i", { class: pf >= 0 ? "pos" : "neg", style: { width: (Math.abs(pf) / maxPf) * 50 + "%" } })),
          h("b", { class: pf < 0 ? "neg-t" : "pos-t" }, fmt.inr(pf, { sign: true }))),
        h("span", { class: "pfx-days" }, days.length ? dayCols(c, days, dayMax) : null),
        html(icons.arrow.replace("<svg ", '<svg class="chev" ')));
      row.addEventListener("click", () => onPick(c));
      hover(row.querySelector(".cmp-ro"), () => tip.rows(n.name, [{ value: fmt.roas(c.roas, { exact: true }), name: "ROAS", color: loss ? "var(--neg)" : "var(--pos)" },
        { value: fmt.roas(be, { exact: true }), name: "break-even", color: "var(--text)", rule: true }]));
      list.append(row);
    }
    if (!C.length) {
      const e = h("div");
      UI.empty(e, { title: view.id === "losing" ? "No campaign is losing money" : "No campaigns here", hint: "Try another view or a longer date range.", icon: "empty" });
      list.append(e);
    }
    listEl.replaceChildren(head, list);
  }

  /* ------------------------------------------------------------------ campaign drawer */
  function openCampaign(c, d) {
    const n = parseName(c.campaign), be = d.breakeven_roas, T = d.totals;
    const pf = c.profit_after_ads || 0, loss = ok(be) && c.roas < be;
    const tags = [
      n.stage ? { label: STAGE[n.stage] || n.stage, kind: "signal" } : null,
      { label: c.live ? "Live" : "Ended", kind: c.live ? "pos" : "hold" },
      { label: pf >= 0 ? "Making money" : "Losing money", kind: pf >= 0 ? "pos" : "neg" },
      n.made ? { label: `Made ${n.made}`, kind: "hold" } : null,
    ].filter(Boolean);
    UI.drawer({ title: n.name, sub: `${fmt.date(c.first_day)}–${fmt.date(c.last_day)}`, tags, body(b) {
      const g = h("div");
      b.append(h("section", { class: "dr-sec dr-g" }, g,
        h("dl", { class: "kv" },
          h("dt", null, "Profit after ads"), h("dd", { class: pf < 0 ? "neg-t" : "pos-t" }, fmt.inr(pf, { sign: true })),
          h("dt", null, "Spend"), h("dd", null, fmt.inrFull(c.spend)),
          h("dt", null, "Meta says sales"), h("dd", null, fmt.inrFull(c.revenue)),
          h("dt", null, "Gross profit"), h("dd", null, fmt.inrFull(c.gross_profit)),
          h("dt", null, "Purchases"), h("dd", null, fmt.num(c.purchases)))));
      charts.gauge(g, { value: c.roas, mark: be, key: "cmp-" + c.campaign_id, label: "ROAS" });
      // insight: what would change the verdict
      const need = ok(be) && c.roas ? be / c.roas - 1 : null;
      if (ok(need)) {
        b.append(h("p", { class: ["dr-say", need > 0 ? "neg" : "pos"] },
          need > 0 ? `Needs ${Math.round(need * 100)}% more sales per ₹ to break even.` : `${Math.round(-need / (1 + need) * 100)}% above break-even.`));
      }
      if ((c.daily || []).length > 1) {
        const dc = h("div");
        b.append(h("section", { class: "dr-sec" }, h("h3", null, "Profit after ads by day"), dc));
        charts.columns(dc, c.daily.map((x) => ({ x: x.date, y: x.profit })), { name: "profit after ads", height: 160, label: `${n.name}: profit after ads by day` });
      }
      const t = (label, v, why) => h("div", { class: "tile" }, h("span", null, label, why ? info(why) : null), h("b", null, v));
      b.append(h("section", { class: "dr-sec" }, h("h3", null, "Cost of each step"),
        h("div", { class: "tiles" },
          t("CPM", fmt.inr(c.cpm), "Cost per 1,000 times your ad was shown."),
          t("Click rate", fmt.pct(c.ctr), "Link clicks ÷ times shown (CTR)."),
          t("Cost per click", fmt.inr(c.cpc)),
          t("Per landing view", fmt.inr(c.cost_per_lpv), "Cost for each person who loaded your page."),
          t("Per add to cart", fmt.inr(c.cost_per_atc)),
          t("Cart to sale", fmt.pct(c.atc_to_purchase), "Share of add-to-carts that became purchases."),
          t("Cost per sale", fmt.inr(c.cpa), "Spend ÷ purchases (CPA)."),
          t("Profit per ₹1", ok(c.profit_roas) ? "₹" + (+c.profit_roas).toFixed(2) : "—", "Gross profit for each rupee of spend (profit ROAS)."))));
      // funnel, flagging the step that converts worst against the account
      const steps = [
        { step: "Impressions", value: c.impressions },
        { step: "Link clicks", value: ok(c.ctr) && c.impressions ? Math.round(c.ctr * c.impressions) : null },
        { step: "Landing views", value: c.lpv },
        { step: "Add to cart", value: c.add_to_cart },
        { step: "Purchase", value: c.purchases },
      ];
      const acc = { Impressions: T.impressions, "Link clicks": T.link_clicks, "Landing views": T.landing_page_views, "Add to cart": T.add_to_cart, Purchase: T.purchases };
      let flag = null, worst = 0.85;
      steps.forEach((s, i) => {
        if (!i || !ok(s.value) || !steps[i - 1].value) return;
        const mine = s.value / steps[i - 1].value, theirs = acc[steps[i - 1].step] ? acc[s.step] / acc[steps[i - 1].step] : null;
        if (theirs && mine / theirs < worst) { worst = mine / theirs; flag = i; }
      });
      const fb = h("div");
      b.append(h("section", { class: "dr-sec" }, h("h3", null, "Funnel", info("Each step as a share of the step before. The flagged step converts worst compared with the whole account.")), fb));
      charts.funnel(fb, steps.filter((s) => ok(s.value)), { flag, label: `${n.name} funnel` });
      b.append(h("p", { class: "dr-full" }, c.campaign));
    } });
  }

  /* ------------------------------------------------------------------ render */
  async function render(el, ctx) {
    UI.skeleton(el, ["tile", "big", "big"]);
    const q = `from=${encodeURIComponent(ctx.range.from)}&to=${encodeURIComponent(ctx.range.to)}&days=${st.days}`;
    const d = await ctx.api(`/api/profit?${q}`);
    UI.campaignColor.seed((d.campaigns || []).map((c) => c.campaign_id)); // spend order: biggest campaigns get the first colours
    el.replaceChildren();
    el.classList.add("pfx");
    const pick = (c) => openCampaign(c, d);
    if (!d.campaigns || !d.campaigns.length) {
      el.append(lead(d, pick));
      const e = h("section", { class: "card" });
      UI.empty(e, { title: "No campaign spent in these days", hint: "Pick a longer range or all days.", action: st.days !== "all" ? { label: "Show all days", onClick: () => { st.days = "all"; st.view = "all"; render(el, ctx); } } : null });
      el.append(e);
      return;
    }
    el.append(lead(d, pick));

    // filter row: day type + sort, above everything it scopes
    const daysBox = h("div"), sortBox = h("div");
    el.append(h("div", { class: "pf-filters" }, daysBox, h("span", { class: "grow" }), h("span", { class: "pf-fl" }, "Sort"), sortBox));
    charts.segmented(daysBox, [{ value: "all", label: "All days" }, { value: "sale", label: "Sale" }, { value: "nonsale", label: "Non-sale" }], st.days, (v) => {
      st.days = v; if (st.view === "sale" && v !== "sale") st.view = "all"; render(el, ctx);
    }, { label: "Day type" });
    const sortSeg = charts.segmented(sortBox, [{ value: "spend", label: "Spend" }, { value: "profit", label: "Profit" }, { value: "roas", label: "ROAS" }], st.sort, (v) => {
      st.sort = v; st.dir = -1; rows(listEl, d, pick, sync);
    }, { small: true, label: "Sort by" });

    // saved views + campaign rows
    const listEl = h("div", { class: "cmp" });
    const sync = () => sortSeg.set(st.sort);
    const counts = Object.fromEntries(VIEWS.map((v) => [v.id, v.id === "best" ? Math.min(v.top, d.campaigns.filter((c) => v.test(c)).length) : v.days ? null : d.campaigns.filter((c) => v.test(c, d.breakeven_roas)).length]));
    const nav = h("nav", { class: "views", "aria-label": "Saved views" }, VIEWS.map((v) =>
      h("button", { type: "button", "aria-pressed": String(st.view === v.id), dataset: { v: v.id }, onclick: () => {
        st.view = v.id;
        if (v.days) { st.days = v.days; render(el, ctx); return; }
        for (const b of nav.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.v === v.id));
        rows(listEl, d, pick, sync);
      } }, h("span", { class: "vi", html: VIEW_ICON[v.id], "aria-hidden": "true" }), h("span", { class: "vl" }, v.label), counts[v.id] !== null ? h("b", { class: "num" }, counts[v.id]) : null)));
    el.append(h("section", { class: ["card", "pf-list"] }, nav, listEl));
    rows(listEl, d, pick, sync);

    // Meta vs store by day + the period's funnel
    const mvs = h("div"), fun = h("div");
    const ms = d.meta_vs_store || [];
    const metaT = ms.reduce((a, x) => a + (x.meta_revenue || 0), 0), storeT = ms.reduce((a, x) => a + (x.store_revenue || 0), 0);
    el.append(h("div", { class: "pf-row" },
      h("section", { class: "card" }, h("div", { class: "card-h" }, h("h2", null, "Meta says vs store says"),
        info("Store = every order in the till. Meta = sales it links to an ad. A wide gap means Meta sees only part of what ads drive, or other channels sell too."),
        h("span", { class: "grow" }), storeT ? h("span", { class: "pill signal", title: "Share of store sales that Meta claims" }, `Meta claims ${fmt.pct(metaT / storeT).replace(/\.\d+%/, "%")}`) : null), mvs),
      h("section", { class: "card" }, h("div", { class: "card-h" }, h("h2", null, "Funnel"), info("Every campaign together. Each number between bars is the share that moved on to the next step.")), fun)));
    charts.line(mvs, [
      { name: "Store sales", color: "var(--c1)", area: true, points: ms.map((x) => ({ x: x.date, y: x.store_revenue })) },
      { name: "Meta says", color: "var(--c2)", points: ms.map((x) => ({ x: x.date, y: x.meta_revenue })) },
    ], { yFmt: (v) => fmt.inr(v), height: 240, label: "Store sales and Meta-credited sales by day" });
    charts.funnel(fun, (d.funnel || []).filter((s) => ok(s.value)), { label: "Funnel for all campaigns" });
    // #profit/<campaign_id> (from Today's table or the Ctrl+K menu) opens that campaign's drawer
    const want = ctx.params && ctx.params[0] ? decodeURIComponent(ctx.params[0]) : null;
    const hit = want && d.campaigns.find((c) => String(c.campaign_id) === want);
    if (hit) { history.replaceState(null, "", "#profit"); openCampaign(hit, d); }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "profit", label: "Profit", icon: ICON, render, dates: true, keywords: "campaigns roas" });
})();
