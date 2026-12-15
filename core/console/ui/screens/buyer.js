/* Ads Manager decision workspace. Reads reports and prepares local previews. */
(() => {
  "use strict";
  const { h, api, fmt, drawer, store } = window.UI;
  const VIEWS = [
    ["review", "Review"], ["diagnose", "Diagnose"], ["plan", "Budget"],
    ["creative", "Creative"], ["commerce", "Products"], ["followup", "Follow-up"],
  ];
  const ACTIONS = { pause: "Pause", restart: "Turn on", budget: "Budget change", placements: "Placements", launch: "Launch" };
  const good = (value) => value != null && Number.isFinite(+value);
  const money = (value) => good(value) ? fmt.inr(value) : "—";
  const ratio = (value) => good(value) ? fmt.roas(value, { exact: true }) : "—";
  const count = (value) => good(value) ? fmt.num(value) : "—";
  const percent = (value) => good(value) ? fmt.pct(value) : "—";
  const dateRange = (a, b) => !a || !b ? "—" : a === b ? fmt.date(a, { year: true }) : fmt.range(a, b);
  const date = (value) => value ? fmt.date(value, { year: true }) : "—";
  const link = (label, href) => h("a", { class: "btn line sm", href }, label);
  const note = (text) => h("p", { class: "bd-note" }, text);
  // the (i): kit.js loads before the screens, so window.K is there by the time the desk opens
  const tip = (text) => (text && window.K ? window.K.help(text) : null);
  // a short label with the longer explanation behind an (i)
  const noteTip = (label, text) => h("p", { class: "bd-note" }, label, text ? " " : null, tip(text));
  const button = (label, onclick) => h("button", { class: "btn line sm", type: "button", onclick }, label);
  const text = (value) => value == null || value === "" ? "—" : value;

  function attribution(setting) {
    if (!setting || setting === "default") return setting ? "Meta default" : "Unknown";
    const labels = { click: "click", view: "view", ev: "engaged view" };
    const terms = [...setting.matchAll(/(\d+)d_(click|view|ev)(?=_|$)/g)];
    return terms.length ? terms.map(([, days, type]) => days + "-day " + labels[type]).join(" · ") : setting;
  }

  function stats(items) {
    return h("dl", { class: "bd-stats" }, items.map(([label, value]) =>
      h("div", null, h("dt", null, label), h("dd", { class: "num" }, value))));
  }

  function section(title, ...children) {
    return h("section", { class: "bd-section" }, h("h3", null, title), ...children);
  }

  function table(title, heads, rows) {
    return h("div", { class: "bd-scroll", role: "region", tabindex: 0, "aria-label": title },
      h("table", { class: "bd-table" }, h("thead", null, h("tr", null, heads.map((label) => h("th", { scope: "col" }, label)))),
        h("tbody", null, rows.map((row) => h("tr", null,
          row.map((value, i) => h(i === 0 ? "th" : "td", i === 0 ? { scope: "row" } : null, text(value))))))));
  }

  function provenance(d) {
    const c = d.coverage;
    const flags = [];
    if (d.meta_age_days > d.settle_days) flags.push(`The latest warehouse Meta data is ${d.meta_age_days} days old.`);
    if (c.days < c.expected) flags.push(`Meta has ${c.days} of ${c.expected} days in this setting.`);
    if (d.store.days < c.expected) flags.push(`Store has ${d.store.days} of ${c.expected} requested days.`);
    if (d.settling) flags.push(`The last ${d.settle_days} days may still gain purchases.`);
    if (c.settings.length > 1) flags.push(c.setting ? ["Mixed reporting settings: review with care. ", tip("This view uses one setting. Recommendations need extra review across mixed settings.")] : "No single reporting setting covers this range.");
    if (c.sale_days) flags.push(`${c.sale_days} sale ${c.sale_days === 1 ? "day" : "days"} in this range.`);
    const basis = attribution(c.setting);
    return section("Data coverage",
      stats([["Meta through", date(d.meta_to)], ["Store through", date(d.store_to)], ["Attribution", basis]]),
      c.setting === "default" ? note("Attribution window not named in the export.") : null,
      flags.length ? h("ul", { class: "bd-flags" }, flags.map((f) => h("li", null, f))) : null,
      link("View connectors", "#control-center/env"));
  }

  function review(d, options, close) {
    const summary = ["Ranked by recent spend", d.shown < d.total ? d.shown + " of " + d.total + " shown" : null,
      d.grouped ? d.grouped + " overlapping recommendations grouped" : null].filter(Boolean).join(" · ");
    return section("Review today",
      d.items.length ? note(summary)
        : note("There are no current recommendations to review."),
      d.items.length ? h("ul", { class: "bd-list" }, d.items.map((r) => h("li", null,
        h("div", null, h("b", null, r.name || r.id),
          note(`${r.level === "adset" ? "Ad set" : r.level[0].toUpperCase() + r.level.slice(1)} · ${r.rec.label} · ${money(r.rec.spend_window)} recent spend`),
          r.rec.evidence_attribution && r.rec.evidence_attribution !== "default" ? note(attribution(r.rec.evidence_attribution)) : null,
          r.rec.days_overdue > 0 ? note(`Review overdue by ${r.rec.days_overdue} ${r.rec.days_overdue === 1 ? "day" : "days"}.`) : null,
          r.incomplete_evidence ? note("Check date coverage and attribution before acting.") :
            r.sample === "limited" ? note(good(r.purchases) ? `Limited sample · ${count(r.purchases)} Meta purchases` : "Purchase sample unavailable.") : null),
        button("Review", () => { close(); options.onReview(r, { ...d, rec_basis: d.basis }); })))) : null);
  }

  const PERFORMANCE = [
    ["Spend", "spend", money], ["CPM", "cpm", money], ["Link CTR", "ctr", (v) => good(v) ? percent(v / 100) : "—"],
    ["Purchases", "purchases", count], ["Cost per purchase", "cpa", money], ["Order value", "aov", money], ["Meta ROAS", "roas", ratio],
    ["Est. profit after ads", "profit_after_ads", money], ["Est. break-even CPA", "profit_break_even_cpa", money],
  ];

  const VS_NAME = { previous: "the previous period", year: "the same period last year", custom: "the days you picked" };
  /** the "A vs B" dates: a button that opens the header's date picker with "Compare to" (UI.rangePicker) */
  function comparePick(d, options) {
    // windows in different years (last year) both name their year: 8 Dec 2026 to 14 Dec 2026 vs 8 Dec 2025 to 14 Dec 2025
    const yrs = (a, b) => String(a).slice(0, 4) + String(b).slice(0, 4);
    const withYear = yrs(d.from, d.to) !== yrs(d.previous_from, d.previous_to);
    const side = (a, b) => (withYear && a && b ? (a === b ? date(a) : `${date(a)} to ${date(b)}`) : dateRange(a, b));
    const when = `${side(d.from, d.to)} vs ${side(d.previous_from, d.previous_to)}`;
    const vs = VS_NAME[d.vs] ? d.vs : "previous";
    const btn = h("button", { type: "button", class: "bd-range-btn num", title: `Compared with ${VS_NAME[vs]}. Click to change.`,
      "aria-label": `Dates: ${when}. Compared with ${VS_NAME[vs]}. Change dates` }, when);
    const wrap = h("p", { class: "bd-note bd-range" }, btn);
    if (window.UI.rangePicker && options.repick) {
      window.UI.rangePicker({ btn, host: wrap, compare: true, align: "left", label: "Dates to compare",
        get: () => ({ ...options.pick, from: d.from, to: d.to, vs, cmpFrom: d.previous_from, cmpTo: d.previous_to }),
        onApply: (p) => options.repick(p) });
    }
    return wrap;
  }

  function diagnose(d, options = {}) {
    // no Meta rows in the compared days (often last year, before the account ran): say so, never a column of zeros
    const empty = !!d.previous_empty;
    const both = d.same_attribution && !empty;
    const cols = (row) => (empty ? row.slice(0, 2) : row);
    return [
      section("What changed", comparePick(d, options),
        empty ? note("No data for that period.") : !d.same_attribution ? note("The prior window has no comparable attribution setting.") : null,
        both && !d.complete_comparison ? note("Some dates are missing. Compare totals with care.") : null,
        both && d.coverage.sale_days !== d.previous_coverage.sale_days ? note("The two windows have a different number of sale days.") : null,
        table("Performance comparison", cols(["Metric", "Selected", "Previous", "Change"]), PERFORMANCE
          .filter(([, key]) => good(d.current[key]) || good(d.previous[key]))
          .map(([label, key, format]) => cols([label, format(d.current[key]), format(d.previous[key]),
            good(d.current[key]) && good(d.previous[key]) && d.previous[key] > 0 ? fmt.delta(d.current[key] / d.previous[key] - 1) || "0%" : "—"]))),
        good(d.current.profit_after_ads) ? noteTip("How profit is estimated", "From Meta-attributed sales and the store's margin for the same dates.") : null),
      section("Funnel diagnosis",
        d.focus && !d.settling ? noteTip(`${d.focus.label} fell ${percent(-d.focus.change)}.`, d.focus.next_step) :
          note(d.settling ? "Purchases may still settle: check again later." : "No clear drop with enough comparable volume."),
        table("Funnel ratios", empty ? ["Stage", "Selected", "Volume"] : ["Stage", "Selected", "Previous", "Volume"], d.funnel.map((f) =>
          empty ? [f.label, f.current <= 1 ? percent(f.current) : "—", count(f.volume)]
            : [f.label, f.current <= 1 ? percent(f.current) : "—", f.previous <= 1 ? percent(f.previous) : "—", count(f.volume)])),
        noteTip("About these ratios", "Meta event ratios use attributed counts. Volume is the first event in each step.")),
      section("Events in these windows", ...timeline(d.events)),
    ];
  }

  function timeline(events) {
    return [
      events.sales.length ? table("Sale calendar", ["Sale", "Dates"], events.sales.map((s) => [s.name, dateRange(s.start, s.end)])) : note("No confirmed sale on the calendar in these windows."),
      events.activity.length ? table("Meta change history", ["Changed", "Item", "Date"], events.activity.map((e) =>
        [e.type.replaceAll("_", " "), e.name, date(e.day)])) : note("No delivery edits in the available Meta activity log."),
      link("Open audit log", "#control-center/audit"),
    ];
  }

  function eligibleTransfer(source, target, amount) {
    if (!source || !target || source.id === target.id || !Number.isFinite(amount) || amount <= 0) return false;
    return amount <= Math.min(source.budget, target.budget) * 0.20;
  }

  function plan(d) {
    const p = d.pacing;
    const monthly = section("Account pacing", stats([["Month to date", money(p.to_date)], ["Projected spend", money(p.projected)], ["Spend target", money(p.target)]]),
      link("Open Ads Manager", "#manager"));
    if (d.items.length < 2) return [monthly, section("Preview a budget transfer", note("Needs two campaigns with their own daily budgets."))];
    const pick = (label, i) => h("select", { class: "field", "aria-label": label }, d.items.map((r, index) =>
      h("option", { value: r.id, selected: i === index }, r.name || r.id)));
    const from = pick("Take budget from", 0), to = pick("Move budget to", 1);
    const amount = h("input", { type: "number", min: "0.01", step: "0.01", class: "field", "aria-label": "Daily budget to move", placeholder: "0" });
    const preview = h("div", { class: "bd-result", "aria-live": "polite" });
    const update = () => {
      const a = d.items.find((r) => r.id === from.value), b = d.items.find((r) => r.id === to.value), n = Number(amount.value);
      if (!eligibleTransfer(a, b, n)) {
        preview.replaceChildren(note(amount.value ? "Pick two campaigns; move up to 20% of a budget." : "Enter a daily amount to model."));
        return;
      }
      const estimates = d.eligible_estimate && !d.settling && [a, b].every((r) =>
        r.purchases >= d.minimum_purchases && good(r.profit_per_ad_rupee) && r.profit_per_ad_rupee >= 0);
      const assumption = estimates ? [
        stats([["Est. daily contribution change", `${money(n * (0.7 * b.profit_per_ad_rupee - a.profit_per_ad_rupee))} to ${money(n * (b.profit_per_ad_rupee - a.profit_per_ad_rupee))}`]]),
        noteTip("A scenario, not a forecast", "Assumes the receiving campaign delivers 70 to 100% of its contribution per rupee, and the source keeps its rate."),
      ] : [noteTip("Contribution range unavailable", "It needs complete data, cost inputs and enough purchases in both campaigns.")];
      preview.replaceChildren(stats([["Source daily budget", money(a.budget - n)], ["Destination daily budget", money(b.budget + n)],
        ["Combined daily budget", money(a.budget + b.budget)]]), ...assumption,
        noteTip("Review after seven full days", good(b.profit_break_even_cpa) && b.profit_break_even_cpa > 0 ?
          `Consider reversing if the receiving campaign's CPA stays above its break-even of ${money(b.profit_break_even_cpa)}.` :
          "Check it against the CPA and contribution targets you use for this account."));
    };
    [from, to, amount].forEach((control) => control.addEventListener("input", update));
    update();
    return [monthly, section("Preview a budget transfer", note("Planning only: Meta budgets do not change."),
      h("div", { class: "bd-form" }, h("label", null, "From", from), h("label", null, "To", to), h("label", null, "Move per day", amount)), preview)];
  }

  function creative(d, options) {
    const key = `aib-creative-brief-${options.brandId}`;
    let saved = {};
    let tags = {};
    try { saved = JSON.parse(store.get(key)) || {}; } catch (e) { /* older or invalid draft */ }
    try { tags = JSON.parse(store.get(key + "-tags")) || {}; } catch (e) { /* older or invalid tags */ }
    const fields = [["variable", "Change one variable"], ["hypothesis", "Hypothesis"], ["metric", "Success metric"], ["decision", "Stop or review rule"]];
    const choices = h("select", { class: "field", "aria-label": "Reference ad" }, h("option", { value: "" }, "Choose an ad"),
      d.ads.map((r) => h("option", { value: r.id, selected: saved.ad === r.id }, r.name || r.id)));
    const tagFields = [["concept", "Concept"], ["hook", "Hook"], ["offer", "Offer"]];
    const tagInputs = Object.fromEntries(tagFields.map(([id, label]) => [id,
      h("input", { type: "text", class: "field", maxlength: 72, "aria-label": label })]));
    const loadTags = () => { for (const [id] of tagFields) tagInputs[id].value = tags[choices.value]?.[id] || ""; };
    choices.addEventListener("change", loadTags);
    loadTags();
    const adTable = h("div");
    const showAds = () => adTable.replaceChildren(table("Recent ads", ["Ad", "Creative labels", "Spend", "Purchases", "CTR change", "Signal"],
      d.ads.map((r) => [r.name, tagFields.map(([id]) => tags[r.id]?.[id]).filter(Boolean).join(" · "), money(r.spend), count(r.purchases),
        good(r.ctr_change) ? fmt.delta(r.ctr_change) || "0%" : "—", r.delivery_softened ? "CTR down, CPM up" : "—"])));
    if (d.ads.length) showAds();
    const inputs = Object.fromEntries(fields.map(([id, label]) => [id, h("input", { type: "text", class: "field",
      maxlength: 180, "aria-label": label, value: saved[id] || "" })]));
    const status = h("p", { class: "bd-note", role: "status" });
    const saveTags = () => {
      if (!choices.value) { status.textContent = "Choose an ad to label."; return; }
      tags[choices.value] = Object.fromEntries(tagFields.map(([id]) => [id, tagInputs[id].value.trim()]));
      const value = JSON.stringify(tags);
      store.set(key + "-tags", value);
      if (store.get(key + "-tags") === value) { status.textContent = "Creative labels saved in this browser."; showAds(); }
      else status.textContent = "The browser could not save the labels.";
    };
    const save = () => {
      if (!inputs.hypothesis.value.trim() || !inputs.variable.value.trim() || !inputs.metric.value.trim() || !inputs.decision.value.trim()) {
        status.textContent = "Add the variable, hypothesis, success metric, and review rule.";
        return;
      }
      const draft = JSON.stringify({ ad: choices.value, ...Object.fromEntries(fields.map(([id]) => [id, inputs[id].value.trim()])) });
      store.set(key, draft);
      status.textContent = store.get(key) === draft ? "Brief saved in this browser." : "The browser could not save the brief.";
    };
    return [
      section("Creative performance",
        d.formats.length ? table("Creative formats", ["Format", "Ads", "Spend", "Purchases", "Meta ROAS"],
          d.formats.map((r) => [r.format, count(r.ads), money(r.spend), count(r.purchases), ratio(r.roas)])) : note("No creative performance in this window."),
        d.ads.length ? adTable : null,
        noteTip("Not only fatigue", "CTR and CPM can change with auction conditions as well as creative fatigue.")),
      section("Draft a creative test", note("Change one thing: concept, hook, format or offer."),
        h("div", { class: "bd-form" }, h("label", null, "Reference ad", choices), fields.map(([id, label]) => h("label", null, label, inputs[id]))),
        button("Save brief", save), status,
        h("details", null, h("summary", null, "Label the reference ad"),
          h("div", { class: "bd-form" }, tagFields.map(([id, label]) => h("label", null, label, tagInputs[id]))),
          button("Save labels", saveTags)),
        link("Open Meta’s A/B testing guide", "https://www.facebook.com/business/measurement/ab-testing")),
    ];
  }

  function commerce(d) {
    const inv = d.inventory, customers = d.customers;
    return [
      section("Stock and offers",
        inv.configured ? stats([["Low stock", count(inv.counts?.low)], ["Sold out", count(inv.counts?.sold_out)], ["Stock updated", date(inv.stock_updated)]])
          : noteTip("No stock data yet", "Set up the store to see delivery risk from low or sold-out stock."),
        inv.ads?.length ? table("Mapped stock risk by ad", ["Matched ad", "Match source", "Low stock share", "Sold-out share"],
          inv.ads.map((r) => [r.ad_name, r.how, percent(r.share_low), percent(r.share_sold_out)])) : null,
        d.sales.length ? table("Sale calendar", ["Sale", "Dates"], d.sales.map((s) => [s.name, dateRange(s.start, s.end)])) : note("No confirmed sale in the selected window."),
        inv.configured
          ? button("Run Setup & Stock Check", () => window.MetaGuard && window.MetaGuard.openSweep({ api }))
          : window.K && window.K.setup ? window.K.setup.button("shopify") : link("Set up stock data", "#control-center/sync")),
      section("Store product economics",
        d.products.length ? table("Store product groups", ["Product group", "Store revenue", "Orders", "Returned orders", "Contribution"],
          d.products.map((r) => [r.name, money(r.revenue), count(r.orders), count(r.returned_orders), money(r.gross_profit)])) : note("No product-level order data in this window."),
        noteTip("Store totals, all channels", "Product groups can share an order.")),
      section("Customer quality",
        customers.orders ? stats([["Orders with a customer ID", `${count(customers.identified)} of ${count(customers.orders)}`],
          ["First observed buyers", count(customers.first_seen)],
          ["Meta click-tagged new CAC", money(customers.new_buyer_cac)]]) : note("No customer-level order data in this window."),
        customers.identified ? note(`First observed using store history from ${date(customers.history_from)}.`) : null,
        good(customers.new_buyer_cac) ? noteTip("How new-customer CAC works", "Account spend over first observed buyers with a paid Meta campaign tag.")
          : noteTip("New-customer CAC unavailable", "It needs reliable customer IDs and paid Meta campaign tags.")),
    ];
  }

  function followup(d) {
    return section("Follow up on changes",
      noteTip("Seven full days before and after", "The change day is excluded. Observed changes can have several causes."),
      d.items.length ? h("ul", { class: "bd-list bd-followup" }, d.items.map((r) => h("li", null, h("div", null,
        h("b", null, r.name), note(`${ACTIONS[r.action] || r.action} · ${date(r.applied)} · Review ${date(r.review_on)}`),
        r.expected ? noteTip("Expected", r.expected) : null,
        !r.readback ? note("Meta read-back is unavailable for this change.") : null,
        r.state === "ready" ? table("Before and after", ["Metric", dateRange(r.before_from, r.before_to), dateRange(r.after_from, r.after_to)],
          [["Spend", money(r.before.spend), money(r.after.spend)], ["Purchases", count(r.before.purchases), count(r.after.purchases)],
            ["Meta ROAS", ratio(r.before.roas), ratio(r.after.roas)]]) : note(r.state === "waiting" ? "Waiting for the full review window." : "Reporting coverage or attribution differs between windows."),
        r.other_changes ? note("Other recorded Meta edits overlap the review.") : null,
        good(r.profit_rollback_roas) ? note(`Review a reversal if settled ROAS stays below ${ratio(r.profit_rollback_roas)}.`) : null)))) :
        note("No completed Publish-mode changes with a timestamp yet."),
      button("Open Weekly Creative Read", () => window.MetaGuard && window.MetaGuard.openCreativeRead({ api })));
  }

  function open(options) {
    let disposed = false, serial = 0;
    // Diagnose's own dates and what they are compared with (the dates line opens the picker); starts on the page's range
    const pick = { preset: "custom", from: options.from, to: options.to, vs: "previous", cmpFrom: null, cmpTo: null };
    const body = h("div", { class: "bd-body", "aria-live": "polite" });
    // six sections are one pick from a list (a dropdown), not a row of buttons (PRD 26). A drawer, so not K.views.
    const nav = h("nav", { class: "bd-nav", "aria-label": "Buying desk sections" });
    const navSeg = window.UI.charts.segmented(nav, VIEWS.map(([value, label]) => ({ value, label })), options.view || "review", (v) => load(v), { label: "Buying desk section" });
    const hide = drawer({ title: "Buying desk", sub: options.entity?.name || "Ad account",
      width: "min(730px, 100vw)", body: (target) => target.append(nav, body) });
    const close = () => { disposed = true; hide(); };
    async function load(view) {
      const token = ++serial;
      navSeg.set(view);
      body.replaceChildren(note("Loading report…"));
      const params = new URLSearchParams({ view, from: options.from, to: options.to });
      if (view === "diagnose") {
        params.set("from", pick.from); params.set("to", pick.to); params.set("vs", pick.vs);
        if (pick.vs === "custom" && pick.cmpFrom && pick.cmpTo) { params.set("cmp_from", pick.cmpFrom); params.set("cmp_to", pick.cmpTo); }
      }
      if (view === "diagnose" && options.entity) {
        params.set("level", options.entity.level);
        params.set("id", options.entity.id);
      }
      try {
        const d = await api("/api/manager/workbench?" + params);
        if (disposed || token !== serial || !body.isConnected) return;
        const views = { review, diagnose, plan, creative, commerce, followup };
        const opts = { ...options, pick, repick: (p) => { Object.assign(pick, p); load("diagnose"); } };
        body.replaceChildren(...[].concat(views[view](d, opts, close)), provenance(d));
      } catch (e) {
        if (disposed || token !== serial || !body.isConnected) return;
        body.replaceChildren(section("This report is unavailable", note(e.message), button("Try again", () => load(view))));
      }
    }
    load(options.view || "review");
  }

  window.BuyerDesk = { open };
})();
