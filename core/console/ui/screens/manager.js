/* Ads Manager: every campaign, ad set and ad in one fast table, laid out like Meta's Ads Manager but simpler. Tabs for
   the three levels; a campaign row drops down into its ad sets, an ad set into its ads. Columns: spend, impressions,
   CPM, link clicks, CTR, cost per click, landing page views, cost per view, adds to cart, purchases, cost per purchase,
   revenue, ROAS and ROAS on gross profit (POAS). A breakdown (age, gender, placement, platform, format, device, region)
   adds rows under each line and under the account total. Each row carries the agent's recommended action (its own
   pause and scale rules). Review the recommendation to see the evidence and decide what to do. Select rows for
   bulk changes. The mode control sets what a confirmed change may do in
   Meta: Read only (nothing is sent), Draft (staged, never published) or Publish.
   Reads GET /api/manager, /api/manager/breakdown, /api/actions. Writes POST /api/controls (the owner's change, the
   same ticket as the Ads screen), /api/manager/reject, /api/manager/mode.
   Styles: screens/manager.css (prefix am-). */
(() => {
  "use strict";
  const { h, fmt, dates, toast } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18m-11 0v11m4-4h3m-3-3h3"/></svg>';
  const GLYPHS = {
    search: '<circle cx="10.8" cy="10.8" r="5.8"/><path d="m15 15 4 4"/>',
    campaign: '<path d="M8 8 18 4v16l-10-4H5a2 2 0 0 1-2-2v-4a2 2 0 0 1 2-2h3Zm0 0v8m0 0 2 5"/>',
    adset: '<rect x="7" y="7" width="13" height="13" rx="2"/><path d="M4 16V6a2 2 0 0 1 2-2h10"/>',
    ad: '<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M8 10h8m-8 4h5"/>',
    chevron: '<path d="m9 6 6 6-6 6"/>',
    arrow: '<path d="M4 12h15m-5-5 5 5-5 5"/>',
    up: '<path d="M12 19V5m-5 5 5-5 5 5"/>',
    down: '<path d="M12 5v14m-5-5 5 5 5-5"/>',
    pause: '<path d="M9 6v12m6-12v12"/>',
    trend: '<path d="m4 17 6-6 4 4 6-8m-5 0h5v5"/>',
    clock: '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l2.5 2"/>',
  };
  const glyph = (name) => h("span", { class: "am-glyph", "aria-hidden": "true",
    html: '<svg viewBox="0 0 24 24">' + GLYPHS[name] + "</svg>" });
  const LEVELS = [["campaign", "Campaigns"], ["adset", "Ad sets"], ["ad", "Ads"]];
  const ONE = { campaign: "campaign", adset: "ad set", ad: "ad" };
  const CHILD = { campaign: "adset", adset: "ad" };
  const REASONS = [["numbers", "The numbers look wrong"], ["timing", "Bad timing (a sale, launch or stock issue is coming)"],
    ["strategy", "I don't agree with the approach"], ["done", "We already did this, or are doing it"], ["other", "Something else"]];
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const money = (v) => (ok(v) ? fmt.inr(v) : "—");
  const num = (v) => (ok(v) ? fmt.num(v) : "—");
  const x2 = (v) => (ok(v) ? (+v).toFixed(2) + "×" : "—");
  const pct = (v) => (ok(v) ? (+v).toFixed(2) + "%" : "—");
  const COLS = [
    { k: "spend", label: "Spend", f: money, tip: "Ad spend charged by Meta. [[ad-spend]]" },
    { k: "purchases", label: "Purchases", f: num, tip: "Orders attributed by Meta. [[orders]]" },
    { k: "cpa", label: "Cost / purchase", f: money, tip: "Ad spend ÷ purchases. [[cpa]]" },
    { k: "purchase_value", label: "Meta revenue", f: money, tip: "Sales value attributed by Meta. [[revenue-from-ads]]" },
    { k: "roas", label: "ROAS", f: x2, tip: "Meta revenue ÷ spend. [[roas]]" },
    { k: "poas", label: "POAS", f: x2, tip: "Gross profit ÷ spend. [[poas]]", poas: true },
    { k: "impressions", label: "Impressions", f: num },
    { k: "cpm", label: "CPM", f: money, tip: "Cost per 1,000 views. [[cpm]]" },
    { k: "link_clicks", label: "Link clicks", f: num },
    { k: "ctr", label: "CTR (link)", f: pct, tip: "Link clicks ÷ impressions. [[ctr]]" },
    { k: "cpc", label: "CPC (link)", f: money, tip: "Ad spend ÷ link clicks. [[cpc]]" },
    { k: "landing_page_views", label: "Landing views", f: num, tip: "People who loaded your page after clicking. [[landing-page-views]]" },
    { k: "cost_lpv", label: "Cost / view", f: money },
    { k: "add_to_cart", label: "Adds to cart", f: num, tip: "People who added a product to cart. [[add-to-cart]]" },
  ];
  const COL_PRESETS = {
    core: new Set(["spend", "purchases", "cpa", "purchase_value", "roas", "poas"]),
    funnel: new Set(["spend", "impressions", "cpm", "link_clicks", "ctr", "cpc", "landing_page_views", "add_to_cart"]),
    all: null,
  };
  const S = { level: "campaign", show: "delivery", q: "", by: "", cols: "core", sort: "spend", desc: true, sel: new Map(), open: new Set(),
    data: {}, kids: {}, bd: null, el: null, ctx: null, prio: null, limit: 300, renderId: 0, drawId: 0 };
  const key = (r) => r.level + ":" + r.id;
  const apiShow = () => (S.show === "all" ? "all" : "delivery");
  const reqDates = (r) => (r && r.live && r.asked ? { from: r.asked.from, to: r.asked.to } : { from: r.from, to: r.to });

  /* ---------------------------------------------------------------- data */
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  async function load(level, parent) {
    const rd = reqDates(S.ctx.range);
    const sw = apiShow();
    const ck = [level, parent || "", rd.from, rd.to, sw].join("|");
    if (S.data[ck]) return S.data[ck];
    const d = await S.ctx.api(`/api/manager?${qs({ from: rd.from, to: rd.to, level, parent, show: sw })}`);
    S.data[ck] = d;
    return d;
  }
  async function loadBreakdown(level, ids) {
    if (!S.by) return null;
    const rd = reqDates(S.ctx.range);
    return S.ctx.api(`/api/manager/breakdown?${qs({ from: rd.from, to: rd.to, level, by: S.by, ids: ids.join(",") })}`);
  }
  const forget = () => { S.data = {}; S.kids = {}; S.bd = null; };
  addEventListener("aib:live-synced", forget);

  /* ---------------------------------------------------------------- render */
  async function render(el, ctx) {
    S.el = el; S.ctx = ctx;
    const renderId = ++S.renderId;
    if (!el.dataset.amBuilt) { K.skeleton && K.skeleton(el, "dashboard"); }
    let d, prioritiesData;
    try {
      [d, prioritiesData] = await Promise.all([load(S.level), ctx.api("/api/actions").catch(() => null)]);
    } catch (e) {
      if (renderId !== S.renderId || !el.isConnected) return;
      el.replaceChildren(); K.emptyState(el, { art: "chart", title: e.code === "warehouse_busy" ? "Reports are temporarily busy" : "Ads could not load",
        hint: e.message, action: { label: "Try again", onClick: () => { forget(); render(el, ctx); } } });
      return;
    }
    if (renderId !== S.renderId || !el.isConnected) return;
    S.prio = prioritiesData;
    el.dataset.amBuilt = "1";
    el.classList.add("am");
    const activeLevel = el.querySelector(".am-tab:focus")?.dataset.level;
    el.replaceChildren(summaryStrip(d), head(d), priorities(), bulkBar(), tableBox());
    if (activeLevel) el.querySelector(`.am-tab[data-level="${activeLevel}"]`)?.focus({ preventScroll: true });
    draw(d);
    if (ctx.params?.[0] === "buying") {
      history.replaceState(null, "", "#manager");
      openBuyingDesk(d);
    }
  }

  function summaryStrip(d) {
    const allRows = d.rows || [];
    const spentRows = allRows.filter((r) => (+r.spend || 0) > 0);
    const activeRows = allRows.filter((r) => String(r.effective || r.status || "").toUpperCase() === "ACTIVE");
    const hiddenZero = S.show === "spent" ? allRows.length - spentRows.length : 0;
    const t = d.totals || {}, be = d.breakeven_roas;
    const period = d.from === d.to ? `on ${fmt.date(d.from)}` : `from ${fmt.range(d.from, d.to)}`;
    const unit = ONE[d.level] + (spentRows.length === 1 ? "" : "s");
    const roas = ok(t.roas) ? x2(t.roas) : null;
    const below = ok(t.roas) && ok(be) && +t.roas < +be;
    const tone = !spentRows.length ? "neutral" : below ? "bad" : ok(be) ? "good" : "neutral";
    const liveNote = d.includes_today
      ? (d.today_live_as_of ? ` · live ${String(d.today_live_as_of).slice(11, 16)}` : " · live today")
      : "";
    const text = spentRows.length
      ? `${spentRows.length} ${unit} spent ${money(t.spend)} (${period}${liveNote})${roas ? ` · ${roas} ROAS${ok(be) ? ` vs ${x2(be)} b/e` : ""}` : ""}`
      : activeRows.length
        ? `${activeRows.length} active ${ONE[d.level]}${activeRows.length === 1 ? "" : "s"} (${period}${liveNote}) · ₹0 spent so far`
        : `No ${ONE[d.level]}s spent (${period}${liveNote})`;
    return h("div", { class: ["am-verdict", "k-" + tone] },
      h("i", { class: "k-hd-dot", "aria-hidden": "true" }),
      h("p", { class: "am-v-text num" }, text),
      d.includes_today && window.UI.syncLiveMeta
        ? h("button", { type: "button", class: "btn text sm am-v-btn", onclick: () => { forget(); window.UI.syncLiveMeta({ quiet: false, force: true }); } },
            d.today_live_campaigns ? "↻ Sync live Meta" : "↻ Pull live today")
        : null,
      hiddenZero > 0 ? h("button", { type: "button", class: "btn text sm am-v-btn", onclick: () => { S.show = "delivery"; render(S.el, S.ctx); } },
        `+${hiddenZero} at ₹0`) : null);
  }

  function head(d) {
    const tabs = h("div", { class: "am-tabs", role: "group", "aria-label": "Ad hierarchy" }, LEVELS.map(([lv, label]) =>
      h("button", { type: "button", class: "am-tab", dataset: { level: lv }, "aria-pressed": String(S.level === lv),
        onclick: () => { if (S.level === lv) return; S.level = lv; S.open.clear(); S.sel.clear(); render(S.el, S.ctx); } }, glyph(lv), label)));
    const q = h("input", { class: "field sm am-q", type: "search", placeholder: "Search " + LEVELS.find(([lv]) => lv === S.level)[1].toLowerCase(),
      value: S.q, "aria-label": "Search by name or ID" });
    let t0 = 0;
    q.addEventListener("input", () => {
      clearTimeout(t0);
      S.sel.clear();
      drawBulk(d);
      t0 = setTimeout(() => {
        if (!q.isConnected) return;
        S.q = q.value.trim().toLowerCase();
        draw(d);
      }, 80);
    });
    const show = h("select", { class: "field sm", "aria-label": "Delivery filter" },
      h("option", { value: "spent", selected: S.show === "spent" || null }, "Spent in range"),
      h("option", { value: "delivery", selected: S.show === "delivery" || null }, "Active or delivered"),
      h("option", { value: "all", selected: S.show === "all" || null }, "All statuses"));
    show.addEventListener("change", () => { S.show = show.value; S.sel.clear(); drawBulk(d); render(S.el, S.ctx); });
    const by = h("select", { class: "field sm", "aria-label": "Breakdown" },
      h("option", { value: "" }, "No breakdown"),
      Object.entries(d.breakdowns || {}).map(([k, l]) => h("option", { value: k, selected: S.by === k || null }, l)));
    by.addEventListener("change", () => { S.by = by.value; S.bd = null; draw(d); });
    const colSel = h("select", { class: "field sm", "aria-label": "Columns preset" },
      h("option", { value: "core", selected: S.cols === "core" || null }, "Columns: Core Profit"),
      h("option", { value: "funnel", selected: S.cols === "funnel" || null }, "Columns: Funnel & Traffic"),
      h("option", { value: "all", selected: S.cols === "all" || null }, "Columns: All 14 Metrics"));
    colSel.addEventListener("change", () => { S.cols = colSel.value; draw(d); });
    const sweepBtn = window.MetaGuard ? window.MetaGuard.sweepButton(S.ctx) : null;
    const createBtn = h("button", { type: "button", class: "btn primary sm am-create", onclick: () => window.MetaGuard && window.MetaGuard.openDraftBuilder(S.ctx) }, "+ New Campaign");
    const extraCount = [S.show !== "delivery", S.cols !== "core", Boolean(S.by), d.mode === "publish"].filter(Boolean).length;
    const advControls = h("div", { class: "am-toolbar", style: { marginTop: "6px" } },
      show,
      colSel,
      by,
      h("div", { class: "am-tbr" },
        sweepBtn,
        h("button", { class: "btn line sm am-desk-open", type: "button", onclick: () => openBuyingDesk(d) }, "Buying desk", glyph("arrow")),
        modeSwitch(d)));
    const moreBar = K.disclose ? K.disclose({
      summary: `Filters, columns & Meta mode (${MODES[d.mode] || d.mode}${extraCount ? ` · ${extraCount} active` : ""})`,
      open: Boolean(S.by || d.mode === "publish"),
      body: advControls,
    }) : advControls;
    return h("div", { class: "am-head" },
      h("div", { class: "am-toolbar" },
        tabs,
        h("label", { class: "am-search" }, glyph("search"), q),
        h("div", { class: "am-tbr" }, createBtn)),
      moreBar);
  }

  function openBuyingDesk(d, entity) {
    window.BuyerDesk.open({ from: d.from, to: d.to, entity, view: entity ? "diagnose" : "review", brandId: S.ctx.brand.id, onReview: reviewRec });
  }

  const MODES = { read: "Read only", draft: "Draft", publish: "Publish" };
  function modeSwitch(d) {
    const select = h("select", { class: "field sm", "aria-label": "Meta mode" },
      Object.entries(MODES).map(([m, label]) => h("option", { value: m, selected: d.mode === m || null }, label)));
    select.addEventListener("change", async () => {
      const m = select.value;
      select.value = d.mode;
      if (m === "publish" && !window.confirm("Confirmed changes will go live in Meta. Switch to Publish?")) return;
      select.disabled = true;
      try {
        await S.ctx.api("/api/manager/mode", { method: "POST", body: { mode: m } });
        toast("Meta mode set to " + MODES[m] + ".");
        if (select.isConnected) { forget(); render(S.el, S.ctx); }
      } catch (e) { toast(e.message, "err"); }
      finally { select.disabled = false; }
    });
    return h("div", { class: ["am-mode", d.mode === "publish" && "publishing"] },
      h("span", { "aria-hidden": "true" }, "Meta mode"), select,
      K.help("Read only records a preview. Draft uses Meta drafts where available. Publish applies confirmed changes in Meta.", { label: "What each Meta mode does" }));
  }

  function priorities() {
    const items = ((S.prio && S.prio.items) || []).filter((x) => x.status === "waiting");
    if (!items.length) return h("span", { hidden: true });
    // the table is the one main thing; the agent's waiting proposals open in a side drawer
    return h("div", { class: "am-prio-more", "aria-label": "The agent's priorities" },
      K.details({ title: "Awaiting approval", sub: `${items.length} waiting`, body: (b) => b.append(h("section", { class: "am-prio" },
        items.map((x) => h("a", { class: "am-prio-r", href: "#actions/" + encodeURIComponent(x.ticket_id) },
          h("span", null, x.title || x.action), h("span", { class: "am-prio-review" }, "Review", glyph("arrow")))))) },
      `Awaiting approval (${items.length})`));
  }

  function bulkBar() {
    S.bar = h("div", { class: "am-bulk", hidden: true, role: "region", "aria-label": "Actions for selected rows" });
    return S.bar;
  }
  function drawBulk(d) {
    const rows = [...S.sel.values()];
    const all = S.tbl?.querySelector("thead input[type=checkbox]");
    if (all) {
      const keys = [...S.tbl.querySelectorAll(".am-r:not(.kid)")].map((r) => r.dataset.k);
      const count = keys.filter((k) => S.sel.has(k)).length;
      all.checked = !!keys.length && count === keys.length;
      all.indeterminate = count > 0 && count < keys.length;
    }
    S.bar.hidden = !rows.length;
    if (!rows.length) return;
    const can = (f) => rows.filter(f);
    const pausable = can((r) => r.status === "ACTIVE"), startable = can((r) => r.status === "PAUSED");
    const recs = can((r) => r.rec && r.rec.action), sets = can((r) => r.level === "adset" && r.status === "ACTIVE");
    const b = (label, list, fn) => (list.length ? h("button", { type: "button", class: "btn line sm", onclick: fn }, `${label} (${list.length})`) : null);
    S.bar.replaceChildren(...[
      h("b", null, `${rows.length} selected`),
      b("Pause", pausable, () => applyMany(pausable.map((r) => ({ r, action: "pause" })), "pause")),
      b("Turn on", startable, () => applyMany(startable.map((r) => ({ r, action: "restart" })), "turn on")),
      b("Review recommendations", recs, () => confirmMany(recs.map((r) => ({ r, action: r.rec.action, value: r.rec.value })), "Review recommendations")),
      b("Remove placements", sets, () => placementsFor(sets)),
      h("button", { type: "button", class: "btn text sm", onclick: () => { S.sel.clear(); draw(d); } }, "Clear")].filter(Boolean));
  }

  function tableBox() {
    S.tbl = h("div", { class: "am-tw", tabindex: 0, role: "region", "aria-label": "Ads performance table" });
    S.foot = h("p", { class: "am-foot" });
    return h("section", { class: "card am-card" }, S.tbl, S.foot);
  }

  function sorted(rows) {
    const k = S.sort, dir = S.desc ? -1 : 1;
    return rows.slice().sort((a, b) => {
      const x = k === "name" ? String(a.name) : +a[k], y = k === "name" ? String(b.name) : +b[k];
      if (k === "name") return dir * x.localeCompare(y);
      const xa = ok(a[k]) ? x : -Infinity, yb = ok(b[k]) ? y : -Infinity;
      return dir * (xa - yb);
    });
  }
  const match = (r) => {
    if (S.show === "spent" && !(+r.spend > 0)) return false;
    return !S.q || String(r.name).toLowerCase().includes(S.q) || String(r.id) === S.q;
  };

  async function draw(d) {
    const drawId = ++S.drawId, renderId = S.renderId;
    const allowed = COL_PRESETS[S.cols] || null;
    const cols = COLS.filter((c) => (!c.poas || d.poas) && (!allowed || allowed.has(c.k)));
    const th = (c, cls) => {
      const active = S.sort === c.k;
      const b = h("button", { type: "button", class: ["am-sort", active && "on"], dataset: { sort: c.k },
        onclick: () => { S.desc = active ? !S.desc : c.k !== "name"; S.sort = c.k; draw(d); } },
        c.label, active ? glyph(S.desc ? "down" : "up") : null);
      if (c.tip) { K.tip(b, c.tip); b.setAttribute("aria-description", c.tip); }
      return h("th", { class: cls || "n", scope: "col", "aria-sort": active ? (S.desc ? "descending" : "ascending") : null }, b);
    };
    const rows = sorted((d.rows || []).filter(match));
    const shown = rows.slice(0, S.limit);
    const all = h("input", { type: "checkbox", "aria-label": "Select all displayed rows", disabled: !shown.length,
      onchange: (e) => {
        shown.forEach((r) => (e.target.checked ? S.sel.set(key(r), r) : S.sel.delete(key(r))));
        for (const row of S.tbl.querySelectorAll(".am-r:not(.kid)")) row.querySelector("input").checked = e.target.checked;
        drawBulk(d);
      } });
    const nameLabel = ONE[d.level][0].toUpperCase() + ONE[d.level].slice(1);
    const thead = h("thead", null, h("tr", null, h("th", { class: "am-ck", scope: "col", "aria-label": "Select" }, all),
      h("th", { class: "am-sw", scope: "col" }, "On"), th({ k: "name", label: nameLabel }, "am-nm"),
      h("th", { class: "am-rc", scope: "col" }, "Recommendation", d.rec_basis ? K.help(
        "Based on recent data through " + fmt.date(d.rec_basis.to) + ".", { label: "Recommendation dates" }) : null),
      cols.map((c) => th(c))));
    const body = h("tbody");
    const period = d.from === d.to ? fmt.date(d.from) : fmt.range(d.from, d.to);
    body.append(h("tr", { class: "am-tot" }, h("td", { class: "am-ck" }), h("td", { class: "am-sw" }), h("td", { class: "am-nm" }, h("b", null, "Account total"),
      h("small", null, " · " + period)), h("td"), cols.map((c) => h("td", { class: "n num" }, c.f(d.totals[c.k])))));
    let bd = null;
    if (S.by) {
      try { bd = await bdFor(d.level, shown.map((r) => r.id)); }
      catch (e) { if (drawId === S.drawId && renderId === S.renderId) toast(e.message, "err"); }
      if (drawId !== S.drawId || renderId !== S.renderId || !S.tbl.isConnected) return;
      if (bd && bd.groups.account) for (const g of bd.groups.account) body.append(subRow(g, cols, 0, "account"));
    }
    for (const r of shown) for (const tr of rowEls(r, cols, 0, bd)) body.append(tr);
    if (!shown.length) {
      const zeroCount = S.show === "spent" && !S.q ? (d.rows || []).length : 0;
      body.append(h("tr", { class: "am-empty" },
        h("td", { colspan: 4 },
          S.q ? "No matches. Try a different name or ID."
            : zeroCount ? `Nothing spent in this range (${zeroCount} at ₹0). `
              : "No rows for this date range and delivery filter.",
          zeroCount ? h("button", { type: "button", class: "btn line sm", style: { marginLeft: "8px" }, onclick: () => { S.show = "delivery"; render(S.el, S.ctx); } }, "Show ₹0 rows") : null),
        h("td", { colspan: cols.length })));
    }
    const visibleKeys = new Set([...body.querySelectorAll(".am-r")].map((r) => r.dataset.k));
    for (const k of S.sel.keys()) if (!visibleKeys.has(k)) S.sel.delete(k);
    const activeSort = S.tbl.contains(document.activeElement) && document.activeElement.dataset.sort;
    const activeDisclosure = S.tbl.contains(document.activeElement) && document.activeElement.closest("button.am-expand")?.closest("tr")?.dataset.k;
    S.tbl.replaceChildren(h("table", { class: "am-t" }, thead, body));
    if (activeSort) S.tbl.querySelector(`[data-sort="${activeSort}"]`)?.focus({ preventScroll: true });
    if (activeDisclosure) [...body.querySelectorAll(".am-r")].find((tr) => tr.dataset.k === activeDisclosure)?.querySelector(".am-expand")?.focus({ preventScroll: true });
    S.foot.replaceChildren(...[
      h("span", { role: "status" }, fmt.num(rows.length) + (S.q ? " matching " : " ") + ONE[S.level] + (rows.length === 1 ? "" : "s")),
      rows.length > S.limit ? h("button", { type: "button", class: "btn text sm", onclick: () => { S.limit += 300; draw(d); } },
        "Show " + Math.min(300, rows.length - S.limit) + " more") : null,
      d.mixed_attribution ? h("span", null, "One attribution setting per item") : null,
      bd?.note ? h("span", null, bd.note) : null].filter(Boolean));
    drawBulk(d);
  }
  async function bdFor(level, ids) {
    const rd = reqDates(S.ctx.range);
    const ck = [level, S.by, rd.from, rd.to, ids.join(",")].join("|");
    if (S.bd && S.bd.ck === ck) return S.bd.v;
    const [mine, acct] = await Promise.all([loadBreakdown(level, ids), loadBreakdown("account", [])]);
    const v = { ...mine, groups: { ...(mine.groups || {}), account: (acct.groups || {}).account || [] }, note: mine.note || acct.note };
    S.bd = { ck, v };
    return v;
  }

  const LVNAME = { campaign: "Campaign", adset: "Ad set", ad: "Ad" }, IND = 22;
  /* Tree guides: rails[j] is true when the ancestor at depth j+1 has more siblings below, so its line runs on through this row. */
  const guides = (depth, rails, last) => depth ? [...rails.map((on, j) => on ? h("i", { class: "am-g", style: { left: `${10 + j * IND + 10}px` } }) : null),
    h("i", { class: ["am-g", "own", last && "last"], style: { left: `${10 + (depth - 1) * IND + 10}px` } })] : [];
  function rowEls(r, cols, depth, bd, rails = [], last = false) {
    const k = key(r), open = S.open.has(k), kidLv = CHILD[r.level];
    const tw = kidLv && r.children ? h("button", { type: "button", class: ["am-expand", open && "open"], "aria-expanded": String(open),
      "aria-label": `${open ? "Hide" : "Show"} ${kidLv === "ad" ? "ads" : "ad sets"} for ${r.name}`, onclick: () => toggleOpen(r) }, glyph("chevron"))
      : h("span", { class: "am-expand none", "aria-hidden": "true" });
    const ck = h("input", { type: "checkbox", "aria-label": "Select " + r.name, checked: S.sel.has(k) || null,
      onchange: (e) => { e.target.checked ? S.sel.set(k, r) : S.sel.delete(k); drawBulk(S.cur()); } });
    const on = String(r.status || "").toUpperCase() === "ACTIVE";
    const effUp = String(r.effective || "").toUpperCase();
    const stUp = String(r.status || "").toUpperCase();
    const sw = stUp && ["ACTIVE", "PAUSED"].includes(stUp)
      ? h("button", { type: "button", role: "switch", class: ["am-switch", on && "on"], "aria-checked": String(on), "aria-label": (on ? "Pause " : "Turn on ") + r.name,
          onclick: () => confirmOne(r, on ? "pause" : "restart") }, h("i"))
      : h("span", { class: "am-dim am-new", title: effUp === "UNKNOWN" ? "New, not yet delivering" : "Status not yet synced" }, effUp === "UNKNOWN" ? "New" : "Off");
    const PLAIN_STATUS = {
      UNKNOWN: "New, not yet delivering",
      PAUSED: "Off",
      CAMPAIGN_PAUSED: "Campaign off",
      ADSET_PAUSED: "Ad set off",
      ARCHIVED: "Archived",
      DELETED: "Removed",
      IN_PROCESS: "Reviewing in Meta",
      WITH_ISSUES: "Delivery issue",
      PENDING_REVIEW: "In review",
      DISAPPROVED: "Rejected by Meta",
      ACTIVE: (+r.spend > 0 ? null : "On · ₹0 spent"),
    };
    const effText = effUp && effUp !== stUp
      ? (PLAIN_STATUS[effUp] !== undefined ? PLAIN_STATUS[effUp] : effUp.toLowerCase().replace(/_/g, " "))
      : (stUp === "PAUSED" ? "Off"
        : r.launched_today ? (+r.spend > 0 ? "Launched today · live" : "Launched today · ₹0 so far")
        : stUp === "ACTIVE" && !(+r.spend > 0) ? "On · ₹0 spent" : null);
    const eff = effText ? h("small", { class: "am-eff" }, effText) : null;
    const name = h("td", { class: "am-nm" }, ...guides(depth, rails, last), h("span", { class: "am-ind", style: { "--d": depth } }, tw,
      h("span", { class: "am-nmw" }, h("b", null,
        h("button", { class: "am-inspect", type: "button", title: r.name, "aria-label": "Diagnose " + r.name, onclick: () => openBuyingDesk(S.cur(), r) }, r.name)),
        h("small", null, ...[depth ? h("span", { class: "am-lv" }, LVNAME[r.level]) : null,
          (r.level === "campaign" || r.level === "adset") && r.budget ? `${money(r.budget)}/day` : null,
          kidLv && r.children ? `${r.children_live || 0}/${r.children} live` : null, eff].filter(Boolean).flatMap((x, n) => (n ? [" · ", x] : [x]))))));
    const tr = h("tr", { class: ["am-r", "lv-" + r.level, depth && "kid", depth && "d" + depth, open && S.kids[k] && "open", last && "last"], dataset: { k } },
      h("td", { class: "am-ck" }, ck), h("td", { class: "am-sw" }, sw), name, h("td", { class: "am-rc" }, recCell(r)),
      cols.map((c) => h("td", { class: "n num" }, c.k === "roas" ? roasMark(r.roas) : null, c.f(r[c.k]))));
    const out = [tr];
    if (bd && bd.groups[r.id]) for (const g of bd.groups[r.id]) out.push(subRow(g, cols, depth + 1, r.id));
    if (open && S.kids[k]) { const ks = sorted(S.kids[k].rows || []), sub = depth ? [...rails, !last] : [];
      ks.forEach((c, i) => out.push(...rowEls(c, cols, depth + 1, S.kids[k].bd, sub, i === ks.length - 1))); }
    return out;
  }
  function roasMark(v) {
    const be = S.cur()?.breakeven_roas;
    if (!ok(v) || !be) return null;
    const above = +v >= be;
    const label = (above ? "At or above" : "Below") + ` break-even (${x2(be)})`;
    return h("span", { class: "am-roas-mark", role: "img", "aria-label": label, title: label }, glyph(above ? "up" : "down"));
  }
  function subRow(g, cols, depth) {
    return h("tr", { class: "am-sub" }, h("td", { class: "am-ck" }), h("td", { class: "am-sw" }), h("td", { class: "am-nm" }, h("span", { class: "am-ind", style: { "--d": depth } }, h("span", { class: "am-expand none" }), h("span", { class: "am-bk" }, g.key))),
      h("td"), cols.map((c) => h("td", { class: "n num" }, c.f(g[c.k]))));
  }
  async function toggleOpen(r) {
    const k = key(r), renderId = S.renderId;
    if (S.open.has(k)) { S.open.delete(k); return draw(S.cur()); }
    S.open.add(k);
    if (!S.kids[k]) {
      try {
        const kd = await load(CHILD[r.level], r.id);
        if (renderId !== S.renderId || !S.el.isConnected) return;
        const bd = S.by ? await loadBreakdown(CHILD[r.level], kd.rows.map((x) => x.id)).catch(() => null) : null;
        if (renderId !== S.renderId || !S.el.isConnected) return;
        S.kids[k] = { rows: kd.rows, bd };
      } catch (e) {
        if (renderId !== S.renderId || !S.el.isConnected) return;
        S.open.delete(k); toast(e.message, "err");
      }
    }
    draw(S.cur());
  }
  S.cur = () => { const rd = reqDates(S.ctx.range); return S.data[[S.level, "", rd.from, rd.to, apiShow()].join("|")]; };

  /* ---------------------------------------------------------------- recommendations */
  function recCell(r) {
    const rec = r.rec;
    if (!rec) return h("span", { class: "am-dim" }, "—");
    const symbol = { pause: "pause", scale: "trend", hold_for_sale: "clock", launch_window: "clock" }[rec.verdict] || "arrow";
    return h("button", { type: "button", class: ["am-rec", rec.action && "actionable"], "aria-haspopup": "dialog",
      "aria-label": `Review recommendation: ${rec.label} for ${r.name}`, onclick: () => reviewRec(r) },
      glyph(symbol), rec.label, glyph("chevron"));
  }

  function recommendationEvidence(rec, report) {
    const basis = report?.rec_basis;
    const days = basis?.window_days;
    const end = rec.evidence_to || basis?.to;
    const start = end && Number.isInteger(days) && days > 0 ? dates.add(end, 1 - days) : null;
    const rangeText = start && start !== end ? fmt.range(start, end) : end && fmt.date(end);
    const differentDates = start && (start !== report.from || end !== report.to);
    const metrics = [
      ["Spend", rec.spend_window, money],
      ["Meta ROAS", rec.roas_window, x2],
      ["Prior window ROAS", rec.roas_prev_window, x2],
      ["Account break-even ROAS", basis?.breakeven_roas, x2],
    ].filter(([, value]) => ok(value));
    if (!rangeText && !metrics.length) return null;
    return h("section", { class: "am-evidence", "aria-label": "Recommendation evidence" },
      h("div", { class: "am-evidence-head" }, h("b", null, "Recent performance"), rangeText ? h("span", null, rangeText) : null),
      metrics.length ? h("dl", { class: "am-evidence-metrics" },
        metrics.map(([label, value, format]) => h("div", null, h("dt", null, label), h("dd", { class: "num" }, format(value))))) : null,
      differentDates ? h("p", { class: "am-evidence-dates" }, "Table date range: " + (report.from === report.to ? fmt.date(report.to) : fmt.range(report.from, report.to))) : null);
  }

  function reviewRec(r, report = S.cur()) {
    const rec = r.rec;
    const mode = report?.mode;
    const fin = rec.action ? confirmAction(mode, [{ r, action: rec.action, value: rec.value }]) : null;
    const budget = rec.action === "budget" && ok(r.budget) && ok(rec.value);
    window.UI.modal({
      title: rec.label,
      initialFocus: ".btn.line",
      body: (b) => b.append(...[
        h("p", { class: "am-m-name" }, r.name),
        budget ? h("div", { class: "am-budget num" }, h("span", null, "Daily budget"), h("b", null, money(r.budget)), glyph("arrow"), h("b", null, money(rec.value))) : null,
        recommendationEvidence(rec, report),
        rec.why || rec.means ? h("p", { class: "am-m-note" }, "Why this", K.help(rec.why || rec.means, { label: "Why this was suggested" })) : null,
        rec.verdict === "scale" && !rec.action ? h("p", { class: "am-m-note" }, "Change the budget on the parent campaign or ad set.") : null,
        rec.action ? modeNotice(mode, [rec]) : null,
      ].filter(Boolean)),
      actions: [
        { label: "Dismiss recommendation", kind: "text", onClick: ({ close }) => { close(); rejectRec(r); } },
        { label: fin ? "Cancel" : "Done", kind: "line" },
        ...(fin ? [fin] : []),
      ],
    });
  }
  function rejectRec(r) {
    rejectBox({ title: `${r.rec.label}: ${r.name}`, onSave: async (kind, note) => {
      await S.ctx.api("/api/manager/reject", { method: "POST", body: { level: r.level, id: r.id, name: r.name, verdict: r.rec.verdict, label: r.rec.label, kind, note } });
      toast("Saved for the agent. This recommendation stays hidden for 14 days.", "ok", { ms: 5000 });
      delete r.rec;
      forget();
      render(S.el, S.ctx);
    } });
  }
  function rejectBox({ title, onSave }) {
    const radios = REASONS.map(([k, label], i) => h("label", { class: "am-rr" }, h("input", { type: "radio", name: "am-why", value: k, checked: i === 0 || null }), h("span", null, label)));
    const note = h("textarea", { class: "field", rows: "3", placeholder: "Add context (optional)", "aria-label": "Additional context (optional)" });
    window.UI.modal({
      title: "Dismiss recommendation",
      body: (b) => b.append(h("p", { class: "am-m-name" }, title),
        h("p", { class: "am-m-note" }, "Your reason helps the agent improve future recommendations."),
        h("div", { class: "am-rrs", role: "radiogroup", "aria-label": "Main reason" }, radios), note),
      actions: [{ label: "Cancel", kind: "line" }, { label: "Save and dismiss", kind: "primary", onClick: async () => {
        const kind = (radios.map((x) => x.querySelector("input")).find((x) => x.checked) || {}).value || "other";
        try { await onSave(kind, note.value.trim()); return true; } catch (e) { toast(e.message, "err"); return false; }
      } }],
    });
  }

  /* ---------------------------------------------------------------- changes */
  const VERB = { pause: "Pause", restart: "Turn on", budget: "Change budget", placements: "Remove placements", launch: "Launch a copy" };
  const needsPublish = (mode, items) => mode === "draft" && items.some(({ action }) => action === "pause" || action === "restart");
  function modeNotice(mode, items) {
    const text = needsPublish(mode, items) ? "Changing delivery requires Publish."
      : { read: "Records a preview.", draft: "Meta may apply this immediately when drafts are unavailable.", publish: "Applies to live Meta ads." }[mode];
    return h("p", { class: ["am-m-safe", mode === "publish" && "publishing"] },
      h("b", null, MODES[mode]), h("span", null, text));
  }
  function confirmLabel(mode, items) {
    if (mode === "read") return "Record preview";
    if (mode === "draft") return "Send to Meta";
    return items.length === 1 ? (VERB[items[0].action] || "Apply change") : `Apply ${items.length} changes`;
  }
  function confirmAction(mode, items) {
    if (!MODES[mode] || needsPublish(mode, items)) return null;
    return { label: confirmLabel(mode, items), kind: "primary", onClick: () => send(items) };
  }
  function confirmOne(r, action) { confirmMany([{ r, action }], `${VERB[action]}: ${r.name}`); }
  function confirmMany(items, title, extra) {
    const mode = S.cur()?.mode;
    const confirm = confirmAction(mode, items);
    window.UI.modal({
      title: items.length === 1 ? title : `${title} (${items.length})`,
      initialFocus: ".btn.line",
      body: (b) => b.append(...[extra ? h("p", { class: "am-m-note" }, extra) : null,
        items.length > 1 ? h("ul", { class: "am-list" }, items.slice(0, 12).map((x) => h("li", null, `${VERB[x.action]}${x.value ? " to " + money(x.value) + " a day" : ""}: ${x.r.name}`)), items.length > 12 ? h("li", null, `and ${items.length - 12} more`) : null) : null,
        modeNotice(mode, items)].filter(Boolean)),
      actions: [{ label: confirm ? "Cancel" : "Done", kind: "line" }, ...(confirm ? [confirm] : [])],
    });
  }
  function applyMany(items, word) { confirmMany(items, word.charAt(0).toUpperCase() + word.slice(1)); }
  async function send(items) {
    let done = 0, bad = 0, last = "";
    for (const x of items) {
      try {
        const body = { level: x.r.level, entity_id: x.r.id, action: x.action, ...(x.value ? { value: x.value } : {}), ...(x.exclude ? { exclude: x.exclude } : {}) };
        const t = await S.ctx.api("/api/controls", { method: "POST", body });
        if (t.status === "failed") { bad++; last = t.result; } else { done++; last = t.result || last; }
      } catch (e) { bad++; last = e.message; }
    }
    toast(items.length === 1 ? (last ? last.charAt(0).toUpperCase() + last.slice(1) : "Done.") : `${done} sent${bad ? `, ${bad} not: ${last}` : ""}. Live changes run one at a time; see Log.`, bad ? "err" : "ok", { ms: 7000 });
    window.UI.refreshTape && window.UI.refreshTape();
    S.sel.clear(); forget();
    setTimeout(() => render(S.el, S.ctx), 400);
    return !bad || items.length > 1;
  }
  const PLACES = [["audience_network:*", "Audience Network"], ["messenger:*", "Messenger"], ["threads:*", "Threads"],
    ["facebook:right_hand_column", "Facebook right column"], ["facebook:marketplace", "Facebook Marketplace"], ["facebook:search", "Facebook search"],
    ["facebook:instream_video", "Facebook in-stream video"], ["instagram:explore", "Instagram Explore"], ["instagram:ig_search", "Instagram search"]];
  function placementsFor(sets) {
    const mode = S.cur()?.mode;
    const items = sets.map((r) => ({ r, action: "placements" }));
    const boxes = PLACES.map(([id, label]) => h("label", { class: "am-rr" }, h("input", { type: "checkbox", value: id }), h("span", null, label)));
    window.UI.modal({
      title: `Remove placements from ${sets.length} ad set${sets.length === 1 ? "" : "s"}`,
      body: (b) => b.append(h("p", { class: "am-m-note" }, "Other targeting stays the same.",
        K.help("Ad sets on Advantage+ placements switch to all placements minus these.")),
        h("div", { class: "am-rrs two" }, boxes), modeNotice(mode, items)),
      actions: [{ label: "Cancel", kind: "line" }, { label: confirmLabel(mode, items), kind: "primary", onClick: () => {
        const ex = boxes.map((x) => x.querySelector("input")).filter((x) => x.checked).map((x) => x.value);
        if (!ex.length) { toast("Pick at least one placement.", "warn"); return false; }
        return send(items.map((item) => ({ ...item, exclude: ex })));
      } }],
    });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "manager", label: "Ads Manager", icon: ICON, render, dates: true, keywords: "ads manager campaigns ad sets breakdown age gender placement format recommendations",
    about: "Compare performance by campaign, ad set or ad. Open a recommendation to see why it was suggested." });
})();
