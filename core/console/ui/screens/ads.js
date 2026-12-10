/* Ad Analytics (PRD 21 T5; screen id "ads", "#ad-library" still opens it): what each creative did, not the campaign tree
   (that lives in Ads Manager). Two views here, and Breakdowns beside them in the place's tabs (screen "analysis"):
     #ads           Creatives: one tile per creative that spent in the dates. Thumbnail, format, creative type, spend,
                    ROAS against break-even, profit, hook rate (3-second plays / impressions), hold rate (ThruPlays /
                    3-second plays), CTR, CPM, frequency and a fatigue flag. Sort, filter and search. Hover: the words,
                    the headline, the transcript and the ads that use it. Click: a drawer with the daily trend, this
                    creative's age x gender and placement split, the ads, a preview link, the brand's Meta Ad Library and
                    "Make a brief from this" (a card for the creative strategist on the Agent Board).
     #ads/combine   Combine: any two of age, gender, placement, region, audience type, format, creative type, hook,
                    offer, product as a heat grid of spend, ROAS, profit or orders. Thin cells are dimmed; pairs Meta's
                    data can't answer are greyed with the reason on hover.
   Opening the screen never pulls from Meta: it reads the warehouse only. "Refresh data" (a click) runs the same pull as
   before. Reads GET /api/desk/ad_analytics/creatives|creative|combine. Writes POST /api/desk/ad_analytics/brief (editor),
   POST /api/refresh/meta (on click) and reads GET /api/ads/refresh only while that refresh runs.
   Colour only for money: green at or above break-even (or profit above 0), red below. Styles: screens/ads.css (prefix aa-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt, toast } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="m3.5 15.5 4.5-4.5 4 4 3-3 5 5"/><circle cx="15.5" cy="9" r="1.5"/></svg>';
  const P = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const I = {
    refresh: P('<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/>'),
    search: P('<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>'),
    play: P('<path d="M9 7v10l8-5z"/>'),
    out: P('<path d="M14 4.5h5.5V10M19.5 4.5 11 13M18 14v4.5a1 1 0 0 1-1 1H5.5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1H10"/>'),
    img: P('<rect x="4" y="5" width="16" height="14" rx="2"/><path d="m4 15 4.5-4.5 4 4 2.5-2.5L20 17"/>'),
  };
  const svg = (x) => h("span", { class: "aa-i", html: x, "aria-hidden": "true" });
  const ABOUT = "Every creative that spent in these dates, with its hook, hold and return, and any two traits side by side. Reads the data already here: nothing is pulled from Meta until you press Refresh.";
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const SORTS = [
    { value: "spend", label: "Spend" }, { value: "roas", label: "ROAS" }, { value: "profit", label: "Profit" },
    { value: "hook_rate", label: "Hook rate" }, { value: "hold_rate", label: "Hold rate" }, { value: "ctr", label: "CTR" },
    { value: "cpm", label: "CPM", low: true }, { value: "frequency", label: "Frequency", low: true }];
  const SHOW = [{ value: "all", label: "All" }, { value: "above", label: "At or above break-even" }, { value: "below", label: "Below" },
    { value: "fatigue", label: "Tired" }];
  const METRICS = [{ value: "spend", label: "Spend" }, { value: "roas", label: "ROAS" }, { value: "profit", label: "Profit" }, { value: "orders", label: "Orders" }];
  const store = UI.store || { get: () => null, set: () => {} };
  const S = {
    el: null, ctx: null, token: 0, cache: new Map(), poll: 0,
    sort: store.get("aib-aa-sort") || "spend", show: "all", q: "", format: "", tag: "",
    x: store.get("aib-aa-x") || "format", y: store.get("aib-aa-y") || "audience", metric: store.get("aib-aa-metric") || "spend",
  };
  addEventListener("aib:live-synced", () => S.cache.clear());

  /* ---------------------------------------------------------------- data (warehouse reads only) */
  /** The page's dates; "Today" (a live day with no closed rows yet) reads the last 7 days with data instead. */
  function dates() {
    const r = (S.ctx && S.ctx.range) || {};
    const d = r.live && r.asked ? r.asked : r;
    if (r.live && !r.asked) return {};
    if (d.from && d.to && d.from === d.to && d.to >= new Date(Date.now() - new Date().getTimezoneOffset() * 6e4).toISOString().slice(0, 10)) return {};
    return d.from && d.to ? { from: d.from, to: d.to } : {};
  }
  function get(path, params) {
    const url = `/api/desk/ad_analytics/${path}?${qs({ ...dates(), ...params })}`;
    if (!S.cache.has(url)) S.cache.set(url, S.ctx.api(url).catch((e) => { S.cache.delete(url); throw e; }));
    return S.cache.get(url);
  }
  const be = (d) => (d && ok(d.breakeven_roas) ? +d.breakeven_roas : null);
  /** "pos" | "neg" | "" for a ROAS against break-even, or a profit against 0 */
  const roasTone = (v, b) => (ok(v) && ok(b) ? (+v >= b ? "pos" : "neg") : "");
  const profitTone = (v) => (ok(v) ? (+v >= 0 ? "pos" : "neg") : "");
  const pct = (v) => (ok(v) ? fmt.pct(v) : "—");

  /* ---------------------------------------------------------------- the screen */
  function view(ctx) {
    const p = (ctx.params && ctx.params[0]) || "";
    return p === "combine" ? "combine" : p === "breakdowns" ? "breakdowns" : "creatives";
  }
  async function render(el, ctx) {
    S.el = el; S.ctx = ctx;
    const v = view(ctx);
    if (v === "breakdowns") { location.hash = "#analysis"; return; }
    K.pageInfo({ title: "Ad Analytics", body: ABOUT, more: "ad-analytics" });
    const my = ++S.token;
    const body = h("div", { class: "aa-body" });
    el.replaceChildren(h("div", { class: "aa" }, topBar(v), body));
    K.skeleton(body, "dashboard");
    try {
      if (v === "combine") await drawCombine(body, my);
      else await drawCreatives(body, my);
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(body, { art: "chart", title: e.message || "Ad Analytics did not load.",
        action: { label: "Try again", onClick: () => { S.cache.clear(); render(el, ctx); } } });
    }
  }

  function topBar(v) {
    const tabs = K.seg([{ value: "creatives", label: "Creatives" }, { value: "combine", label: "Combine" },
      { value: "breakdowns", label: "Breakdowns", title: "Placements, people, audiences and creative elements, section by section" }], v, (nv) => {
      const want = nv === "breakdowns" ? "#analysis" : nv === "combine" ? "#ads/combine" : "#ads";
      if (nv === "breakdowns") { location.hash = want; return; }
      history.replaceState(null, "", want);
      S.ctx = { ...S.ctx, params: nv === "combine" ? ["combine"] : [] };
      render(S.el, S.ctx);
    }, { label: "Ad Analytics views" });
    return h("div", { class: "aa-top" }, tabs.el, h("span", { class: "grow" }), refreshButton());
  }

  /* ---------------------------------------------------------------- Refresh: only on a click */
  function refreshButton() {
    const b = h("button", { type: "button", class: "btn line sm", disabled: S.poll ? true : null, onclick: async () => {
      b.disabled = true; b.lastChild.textContent = "Refreshing…";
      try {
        const r = await S.ctx.api("/api/refresh/meta", { method: "POST", body: {} });
        toast((r && r.message) || "Reading the new days from Meta.");
        watch();
      } catch (e) { toast(e.message, "err"); b.disabled = false; b.lastChild.textContent = "Refresh data"; }
    } }, svg(I.refresh), h("span", null, S.poll ? "Refreshing…" : "Refresh data"));
    K.tip(b, { title: "Refresh data", body: "Reads yesterday and today from Meta (read only), plus the words and pictures of creatives not held yet, then rebuilds. Opening this screen never pulls." });
    return b;
  }
  function watch() {
    clearTimeout(S.poll);
    S.poll = setTimeout(async () => {
      try {
        const r = await S.ctx.api("/api/ads/refresh");
        if (r && r.state === "running") return watch();
        S.poll = 0;
        toast(r && r.state === "failed" ? "Refresh failed: " + r.message : "Data refreshed.", r && r.state === "failed" ? "err" : "ok");
        S.cache.clear();
        if (S.el && S.el.isConnected) render(S.el, S.ctx);
      } catch (e) { S.poll = 0; }
    }, 1500);
  }

  /* ================================================================ Creatives */
  async function drawCreatives(body, my) {
    const d = await get("creatives", {});
    if (my !== S.token) return;
    const T = d.totals || {}, B = be(d);
    const list = d.creatives || [];
    if (!list.length) {
      K.emptyState(body, { art: "box", title: "No creative spent in these dates.", hint: "Pick a wider date range, or Refresh to read the latest days." });
      return;
    }
    const nums = [
      { id: "aa-spend", label: "Spend", value: fmt.inr(T.spend), help: "Meta spend of these creatives in the dates." },
      { id: "aa-roas", label: "ROAS", value: fmt.roas(T.roas), sub: B ? `Break-even ${fmt.roas(B, { exact: true })}` : null,
        help: "Meta's purchase value / spend. Break-even is the ROAS at which ads pay for themselves." },
      ok(T.profit) ? { id: "aa-profit", label: "Profit after ads", value: fmt.inr(T.profit, { sign: true }), help: "Meta sales / break-even ROAS − spend." } : null,
      { id: "aa-count", label: "Creatives", value: fmt.num(T.creatives), sub: ok(T.above_be) ? `${fmt.num(T.above_be)} at or above break-even` : null },
      { id: "aa-tired", label: "Tired", value: fmt.num(T.fatigued || 0), help: "Live 3 weeks or more, and the click rate fell 30% or more from its first two weeks (or frequency is 4+ and falling)." },
    ].filter(Boolean);
    const below = ok(T.roas) && B && +T.roas < B;
    const take = K.takeaway({ id: "aa-take", numbers: nums, status: B ? (below ? "Below break-even" : "At or above break-even") : null,
      verdict: B ? (below ? "bad" : "good") : "neutral", editable: false,
      notes: ok(T.tagged_share) && T.tagged_share < 0.5 ? [`Only ${fmt.pct(T.tagged_share)} of spend has Gemini labels: hook style and creative type lean on the ad's words.`] : [] });

    const grid = h("div", { class: "aa-grid", role: "list" });
    const count = h("span", { class: "aa-count num" });
    const draw = () => {
      const rows = filtered(list, B);
      count.textContent = rows.length === list.length ? `${list.length} creatives` : `${rows.length} of ${list.length}`;
      grid.replaceChildren(...(rows.length ? rows.map((t) => tile(t, d)) : [h("p", { class: "aa-muted" }, "Nothing matches these filters.")]));
    };
    const bar = toolbar(list, draw);
    const links = h("div", { class: "aa-links" },
      d.links && d.links.ad_library ? extLink(d.links.ad_library, "Meta Ad Library") : null,
      d.links && d.links.ads_manager ? extLink(d.links.ads_manager, "Ads Manager") : null);
    const card = K.card({ id: "aa-creatives", title: "Creatives", help: "One tile per creative that spent in the dates; the same creative in several ads counts once. Hover for its words, click for the detail.",
      sub: `${fmt.date(d.from)} – ${fmt.date(d.to)}`, tools: [count, links], body: (b) => b.append(bar, grid), cls: "aa-card" });
    body.replaceChildren(take, card);
    draw();
  }

  function filtered(list, B) {
    const q = S.q.trim().toLowerCase();
    const rows = list.filter((t) => {
      if (S.format && t.format !== S.format) return false;
      if (S.tag && !(t.tags || []).includes(S.tag)) return false;
      if (S.show === "above" && !(ok(t.roas) && B && t.roas >= B)) return false;
      if (S.show === "below" && !(ok(t.roas) && B && t.roas < B)) return false;
      if (S.show === "fatigue" && !(t.fatigue && t.fatigue.flag)) return false;
      if (q) {
        const hay = [t.name, t.text, t.headline, t.transcript, ...(t.tags || []), ...(t.ads || []).map((a) => `${a.name} ${a.campaign}`)].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    const s = SORTS.find((o) => o.value === S.sort) || SORTS[0];
    const key = (t) => (ok(t[s.value]) ? +t[s.value] : null);
    return rows.sort((a, b) => {
      const x = key(a), y = key(b);
      if (x === null && y === null) return (b.spend || 0) - (a.spend || 0);
      if (x === null) return 1;
      if (y === null) return -1;
      return s.low ? x - y : y - x;
    });
  }

  function toolbar(list, draw) {
    const input = h("input", { type: "search", class: "aa-q", placeholder: "Search words, names, campaigns", "aria-label": "Search creatives", value: S.q,
      oninput: (e) => { S.q = e.target.value; draw(); } });
    const q = h("label", { class: "aa-qw" }, svg(I.search), input);
    const formats = [...new Set(list.map((t) => t.format).filter(Boolean))].sort();
    const tags = [...new Set(list.flatMap((t) => t.tags || []))].sort();
    const pick = (label, cur, opts, set) => h("select", { class: "aa-sel", "aria-label": label, onchange: (e) => { set(e.target.value); draw(); } },
      h("option", { value: "" }, label), opts.map((o) => h("option", { value: o, selected: o === cur || null }, o)));
    const sort = h("select", { class: "aa-sel", "aria-label": "Sort by", onchange: (e) => { S.sort = e.target.value; store.set("aib-aa-sort", S.sort); draw(); } },
      SORTS.map((o) => h("option", { value: o.value, selected: o.value === S.sort || null }, "Sort: " + o.label + (o.low ? " (low first)" : ""))));
    const show = K.seg(SHOW, S.show, (v) => { S.show = v; draw(); }, { small: true, label: "Show" });
    return h("div", { class: "aa-bar" }, q,
      pick("All formats", S.format, formats, (v) => { S.format = v; }),
      tags.length ? pick("All creative types", S.tag, tags, (v) => { S.tag = v; }) : null,
      show.el, h("span", { class: "grow" }), sort);
  }

  function thumb(t, big) {
    const src = t.thumb || t.thumb_remote;
    const box = h("div", { class: ["aa-th", big && "big"] });
    const fallback = () => box.replaceChildren(h("span", { class: "aa-th-none" }, svg(I.img), h("span", null, t.format || "No picture")));
    if (src) {
      const img = h("img", { src, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
      img.addEventListener("error", fallback, { once: true });
      box.append(img);
    } else fallback();
    if (t.video) box.append(h("span", { class: "aa-play" }, svg(I.play)));
    return box;
  }

  function stat(label, value, tone, tipText) {
    const el = h("div", { class: "aa-m" }, h("span", { class: "aa-ml" }, label), h("b", { class: ["num", tone && "aa-" + tone] }, value));
    if (tipText) K.tip(el, tipText);
    return el;
  }

  function tile(t, d) {
    const B = be(d);
    const tired = t.fatigue && t.fatigue.flag;
    const head = h("div", { class: "aa-tile-h" },
      h("span", { class: "aa-fmt" }, t.format || "—"),
      tired ? K.chip("Tired", "attention") : null);
    const tags = (t.tags || []).slice(0, 3);
    const el = h("button", { type: "button", class: ["aa-tile", tired && "tired"], role: "listitem", "aria-label": `${t.name}: ${fmt.inr(t.spend)} spend, ROAS ${fmt.roas(t.roas)}`,
      onclick: () => openDrawer(t, d) },
      h("div", { class: "aa-tile-pic" }, thumb(t), head),
      h("div", { class: "aa-tile-b" },
        h("div", { class: "aa-name", title: t.name }, t.name || "Creative " + t.key),
        tags.length ? h("div", { class: "aa-tags" }, tags.map((x) => h("span", { class: "aa-tag" }, x)),
          (t.tags || []).length > 3 ? h("span", { class: "aa-tag more" }, "+" + ((t.tags || []).length - 3)) : null) : null,
        h("div", { class: "aa-ms" },
          stat("Spend", fmt.inr(t.spend)),
          stat("ROAS", fmt.roas(t.roas), roasTone(t.roas, B)),
          ok(t.profit) ? stat("Profit", fmt.inr(t.profit, { sign: true }), profitTone(t.profit)) : stat("Orders", fmt.num(t.orders)),
          stat("Hook", pct(t.hook_rate), "", t.video_basis === "lifetime" ? "3-second plays / impressions, over the ad's whole life (no daily plays in these dates)." : "3-second plays / impressions."),
          stat("Hold", pct(t.hold_rate), "", t.video_basis === "lifetime" ? "ThruPlays / 3-second plays, over the ad's whole life." : "ThruPlays (15 s or the whole video) / 3-second plays."),
          stat("CTR", pct(t.ctr)),
          stat("CPM", ok(t.cpm) ? fmt.inr(t.cpm) : "—"),
          stat("Freq.", ok(t.frequency) ? (+t.frequency).toFixed(1) : "—")),
        t.d && t.d.length > 1 ? h("div", { class: "aa-spark", html: UI.charts.spark(t.d, { w: 200, h: 22, color: "var(--muted)", fmt: fmt.inr, label: "Spend a day" }) }) : null));
    UI.hover(el, () => hoverCard(t));
    return el;
  }

  function clip(s, n) { s = String(s || "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; }
  function hoverCard(t) {
    const ads = t.ads || [];
    return [
      h("div", { class: "t-h" }, t.headline || t.name || "Creative"),
      t.text ? h("div", { class: "t-p aa-tp" }, clip(t.text, 240)) : null,
      t.transcript ? h("div", { class: "t-p aa-tp" }, h("i", null, "Said: "), clip(t.transcript, 200)) : null,
      ads.length ? h("div", { class: "t-p aa-tp" }, `In ${t.n_ads} ${t.n_ads === 1 ? "ad" : "ads"} across ${t.n_campaigns} ${t.n_campaigns === 1 ? "campaign" : "campaigns"}`) : null,
      ...ads.slice(0, 4).map((a) => h("div", { class: "t-r" }, h("i", null), h("b", null, fmt.inr(a.spend)), h("span", null, clip(`${a.name} · ${a.campaign || ""}`, 60)))),
      t.fatigue && t.fatigue.flag && t.fatigue.why ? h("div", { class: "t-p aa-tp" }, t.fatigue.why) : null,
    ];
  }

  function extLink(href, label) {
    return h("a", { class: "btn text sm aa-ext", href, target: "_blank", rel: "noopener noreferrer" }, h("span", null, label), svg(I.out));
  }

  /* ---------------------------------------------------------------- the drawer */
  function openDrawer(t, d) {
    const B = be(d);
    const tags = [{ label: t.format || "Creative", kind: "hold" }, ...(t.fatigue && t.fatigue.flag ? [{ label: "Tired", kind: "warn" }] : [])];
    UI.drawer({ title: t.name || "Creative", sub: `${fmt.date(d.from)} – ${fmt.date(d.to)} · ${t.n_ads} ${t.n_ads === 1 ? "ad" : "ads"}`, tags, width: "min(720px, 100vw)",
      body: async (el) => {
        el.classList.add("aa-dr");
        const top = h("div", { class: "aa-dr-top" }, thumb(t, true), h("div", { class: "aa-dr-ms" },
          stat("Spend", fmt.inrFull(t.spend)), stat("ROAS", fmt.roas(t.roas, { exact: true }), roasTone(t.roas, B)),
          ok(t.profit) ? stat("Profit", fmt.inr(t.profit, { sign: true }), profitTone(t.profit)) : null,
          stat("Orders", fmt.num(t.orders)), stat("Hook rate", pct(t.hook_rate)), stat("Hold rate", pct(t.hold_rate)),
          stat("CTR", pct(t.ctr)), stat("CPM", ok(t.cpm) ? fmt.inr(t.cpm) : "—"), stat("Frequency", ok(t.frequency) ? (+t.frequency).toFixed(2) : "—")));
        const rest = h("div", { class: "aa-dr-rest" });
        el.replaceChildren(top, rest);
        UI.skeleton(rest, 4);
        let x;
        try { x = await get("creative", { key: t.key }); }
        catch (e) { rest.replaceChildren(h("p", { class: "aa-muted" }, e.message || "The detail did not load.")); return; }
        drawDetail(rest, t, x, B);
      } });
  }

  function section(title, help, ...kids) {
    const head = h("h3", { class: "aa-h3" }, title);
    if (help) head.append(K.help(help));
    return h("section", { class: "aa-sec" }, head, ...kids);
  }

  function splitBars(rows, B) {
    if (!rows || !rows.length) return h("p", { class: "aa-muted" }, "No rows for this creative yet.");
    const max = Math.max(1, ...rows.map((r) => +r.spend || 0));
    return h("div", { class: "aa-bars" }, rows.slice(0, 10).map((r) => h("div", { class: "aa-br" },
      h("span", { class: "aa-bl", title: r.label }, r.label),
      h("span", { class: "aa-bt" }, h("i", { style: { width: Math.max(2, (100 * (+r.spend || 0)) / max) + "%" } })),
      h("b", { class: "num" }, fmt.inr(r.spend)),
      h("span", { class: ["num", "aa-" + roasTone(r.roas, B)] }, (+r.orders || 0) > 0 || ok(r.roas) ? fmt.roas(r.roas) : "—"))));
  }

  function drawDetail(el, t, x, B) {
    const kids = [];
    // the trend: spend, and ROAS against break-even
    const trend = x.trend || [];
    if (trend.length > 1) {
      const a = h("div", { class: "aa-chart" }), b = h("div", { class: "aa-chart" });
      UI.charts.line(a, [{ name: "Spend", points: trend.map((p) => ({ x: p.date, y: p.spend })) }], { height: 150, yFmt: fmt.inr, label: "Spend a day" });
      const rp = trend.filter((p) => ok(p.roas));
      if (rp.length > 1) {
        const series = [{ name: "ROAS", points: rp.map((p) => ({ x: p.date, y: p.roas })) }];
        if (B) series.push({ name: "Break-even", kind: "target", points: rp.map((p) => ({ x: p.date, y: B })) });
        UI.charts.line(b, series, { height: 150, yFmt: (v) => fmt.roas(v), label: "ROAS a day" });
      }
      kids.push(section("Daily trend", `From ${fmt.date(x.trend_from)}: at least four weeks, so a change shows against what came before.`, a, rp.length > 1 ? b : null));
    }
    // who and where
    const ag = section("Age and gender", `Meta gives this per ad ${x.age_gender_basis && x.age_gender_basis.startsWith("month") ? "by whole month (" + x.age_gender_basis.replace("month ", "") + ")" : "over the ad's whole life"}.`,
      splitBars(x.age_gender, B));
    const cover = ok(x.placement_cover) && x.placement_cover < 0.9
      ? h("p", { class: "aa-note" }, `Meta's placement split was last pulled before this creative's latest days: it holds ${fmt.pct(x.placement_cover)} of its spend. Resync brings it up to date.`) : null;
    const pl = section("Placement", "Where it showed, over each ad's whole life (Meta's placement split for ads).", cover, splitBars(x.placement, B));
    kids.push(h("div", { class: "aa-two" }, ag, pl));
    // the words
    const words = [
      x.headline ? h("p", { class: "aa-hl" }, x.headline) : null,
      x.text ? h("p", { class: "aa-txt" }, x.text) : null,
      x.transcript ? h("p", { class: "aa-txt" }, h("span", { class: "aa-ml" }, "Transcript "), x.transcript) : null,
      x.summary ? h("p", { class: "aa-muted" }, x.summary) : null,
    ].filter(Boolean);
    const traits = h("div", { class: "aa-tags" }, [...(x.tags || []), x.hook && x.hook !== "Not tagged" ? "Hook: " + x.hook : null,
      x.offer && x.offer !== "No offer" ? "Offer: " + x.offer : null, x.product ? "Product: " + x.product : null].filter(Boolean).map((s) => h("span", { class: "aa-tag" }, s)));
    kids.push(section("Script and words", null, traits, ...(words.length ? words : [h("p", { class: "aa-muted" }, "No words held for this creative.")])));
    // the ads that use it
    const ads = x.ads || [];
    kids.push(section("Used in", null, h("table", { class: "t aa-ads" },
      h("thead", null, h("tr", null, h("th", null, "Ad"), h("th", null, "Campaign"), h("th", { class: "n" }, "Spend"), h("th", { class: "n" }, "ROAS"), h("th", null, ""))),
      h("tbody", null, ads.map((a) => h("tr", null,
        h("td", { "data-label": "Ad" }, a.name, a.status && a.status !== "ACTIVE" ? h("span", { class: "aa-muted" }, " · " + a.status.toLowerCase()) : null),
        h("td", { "data-label": "Campaign", title: a.campaign }, clip(a.campaign, 46)),
        h("td", { class: "n num", "data-label": "Spend" }, fmt.inr(a.spend)),
        h("td", { class: ["n", "num", "aa-" + roasTone(a.roas, B)], "data-label": "ROAS" }, fmt.roas(a.roas)),
        h("td", null, a.links && a.links.ads_manager ? extLink(a.links.ads_manager, "Open") : null)))))));
    // links and the brief
    const L = x.links || {};
    const brief = h("button", { type: "button", class: "btn primary sm", onclick: () => makeBrief(t) }, "Make a brief from this");
    K.tip(brief, "Posts a card for the creative strategist on the Agent Board with this creative's numbers, words and splits. Nothing is made or spent.");
    kids.push(h("div", { class: "aa-acts" }, brief, h("span", { class: "grow" }),
      L.preview ? extLink(L.preview, "Preview") : L.post ? extLink(L.post, "See the post") : null,
      L.ads_manager ? extLink(L.ads_manager, "Ads Manager") : null,
      L.ad_library ? extLink(L.ad_library, "Meta Ad Library") : null));
    el.replaceChildren(...kids);
  }

  function makeBrief(t) {
    const note = h("textarea", { class: "aa-note-in", rows: 3, placeholder: "Anything the strategist should know (optional)", "aria-label": "Note for the brief" });
    UI.modal({ title: "Make a brief from this", body: (el) => el.append(h("p", { class: "aa-muted" }, `A creative brief card for "${t.name}" goes to the creative strategist on the Agent Board.`), note),
      actions: [{ label: "Cancel" }, { label: "Post the brief", kind: "primary", onClick: async ({ close }) => {
        try {
          const r = await S.ctx.api("/api/desk/ad_analytics/brief", { method: "POST", body: { key: t.key, ...dates(), note: note.value } });
          if (r && r.ok === false) { toast(r.error || "The brief was not posted.", "err"); return false; }
          toast("Brief posted to the Agent Board.", "ok", { action: { label: "Open board", onClick: () => { location.hash = "#board"; } } });
          close();
        } catch (e) { toast(e.message, "err"); }
        return false;
      } }] });
  }

  /* ================================================================ Combine */
  const pairKey = (a, b) => [a, b].sort().join("|");
  async function drawCombine(body, my) {
    const base = await get("creatives", {});            // shares the cache with Creatives; carries dims and break-even
    if (my !== S.token) return;
    const dims = (base.dims && base.dims.list) || [];
    const cant = (base.dims && base.dims.cant) || {};
    const ids = dims.map((d) => d.id);
    if (!ids.includes(S.x)) S.x = ids[0];
    if (!ids.includes(S.y) || S.y === S.x || cant[pairKey(S.x, S.y)]) S.y = ids.find((i) => i !== S.x && !cant[pairKey(S.x, i)]);

    const pickRow = (label, which) => h("div", { class: "aa-dims", role: "group", "aria-label": label },
      h("span", { class: "aa-ml" }, label),
      dims.map((d) => {
        const other = which === "x" ? S.y : S.x;
        const why = d.id === other ? "Already picked on the other side." : cant[pairKey(d.id, other)] || null;
        const on = (which === "x" ? S.x : S.y) === d.id;
        const b = h("button", { type: "button", class: ["aa-dim", on && "on", why && "off"], "aria-pressed": String(on), "aria-disabled": why ? "true" : null,
          onclick: () => { if (why || on) return; S[which] = d.id; store.set("aib-aa-" + which, d.id); render(S.el, S.ctx); } }, d.label);
        K.tip(b, why ? { title: `${d.label}: can't pair`, body: why } : { title: d.label, body: d.help });
        return b;
      }));
    const pickers = h("div", { class: "aa-pick" }, pickRow("Columns", "x"), pickRow("Rows", "y"));
    const holder = h("div", { class: "aa-heat-wrap" });
    const card = K.card({ id: "aa-combine", title: "Combine", help: "Pick any two traits. Each cell is the spend, ROAS, profit or orders where both meet. Cells with little spend or few orders are dimmed: too thin to act on.",
      sub: `${fmt.date(base.from)} – ${fmt.date(base.to)}`, body: (b) => b.append(pickers, holder), cls: "aa-card" });
    body.replaceChildren(card);
    UI.skeleton(holder, 5);
    const r = await get("combine", { x: S.x, y: S.y });
    if (my !== S.token) return;
    drawHeat(holder, r, dims);
  }

  function drawHeat(el, r, dims) {
    const lab = (id) => (dims.find((d) => d.id === id) || {}).label || id;
    if (!r.ok) { K.emptyState(el, { art: "chart", title: r.why || "These two can't be combined." }); return; }
    if (!r.cells || !r.cells.length) { K.emptyState(el, { art: "chart", title: "No rows for these two in the dates.", hint: (r.notes || []).join(" ") }); return; }
    const B = ok(r.breakeven_roas) ? +r.breakeven_roas : null;
    const moneyHidden = !ok(r.total && r.total.profit) && !B;
    const allowed = METRICS.filter((m) => !(r.no_sales && m.value !== "spend") && !(moneyHidden && m.value === "profit"));
    if (!allowed.some((m) => m.value === S.metric)) S.metric = "spend";
    const grid = h("div", { class: "aa-heat-scroll" });
    const seg = K.seg(allowed, S.metric, (v) => { S.metric = v; store.set("aib-aa-metric", v); paint(); }, { small: true, label: "Show" });
    const legend = h("div", { class: "aa-leg" });
    const head = h("div", { class: "aa-heat-h" }, seg.el, h("span", { class: "grow" }), legend);
    const notes = [r.basis ? `Basis: ${r.basis}.` : null, ...(r.notes || [])].filter(Boolean);
    el.replaceChildren(head, grid, notes.length ? h("ul", { class: "aa-notes" }, notes.map((n) => h("li", null, n))) : null);

    const at = new Map(r.cells.map((c) => [c.x + ":" + c.y, c]));
    const maxSpend = Math.max(1, ...r.cells.map((c) => +c.spend || 0));
    const totalSpend = (r.total && +r.total.spend) || r.cells.reduce((a, c) => a + (+c.spend || 0), 0);
    const maxOrders = Math.max(1, ...r.cells.map((c) => +c.orders || 0));
    const maxProfit = Math.max(1, ...r.cells.map((c) => Math.abs(+c.profit || 0)));
    function look(c) {
      const m = S.metric;
      if (m === "spend") return { text: fmt.inr(c.spend), bg: `color-mix(in srgb, var(--text) ${Math.round(4 + 30 * (+c.spend || 0) / maxSpend)}%, transparent)` };
      if (m === "orders") return { text: ok(c.orders) ? fmt.num(c.orders) : "—", bg: `color-mix(in srgb, var(--text) ${Math.round(4 + 30 * (+c.orders || 0) / maxOrders)}%, transparent)` };
      if (m === "roas") {
        if (!ok(c.roas)) return { text: "—", bg: "transparent" };
        const tone = B ? (c.roas >= B ? "--pos" : "--neg") : null;
        const k = B ? Math.min(1, Math.abs(c.roas - B) / B) : 0;
        return { text: fmt.roas(c.roas), bg: tone ? `color-mix(in srgb, var(${tone}) ${Math.round(8 + 32 * k)}%, transparent)` : "transparent" };
      }
      if (!ok(c.profit)) return { text: "—", bg: "transparent" };
      return { text: fmt.inr(c.profit, { sign: true }), bg: `color-mix(in srgb, var(${c.profit >= 0 ? "--pos" : "--neg"}) ${Math.round(8 + 32 * Math.abs(c.profit) / maxProfit)}%, transparent)` };
    }
    function tipFor(c) {
      return UI.tip.rows(`${r.cols[c.x]} · ${r.rows[c.y]}`, [
        { value: fmt.inrFull(c.spend), name: "spend" },
        ok(c.orders) ? { value: fmt.num(c.orders), name: "orders" } : null,
        ok(c.roas) ? { value: fmt.roas(c.roas, { exact: true }), name: B ? `ROAS (break-even ${fmt.roas(B, { exact: true })})` : "ROAS" } : null,
        ok(c.profit) ? { value: fmt.inr(c.profit, { sign: true }), name: "profit after ads" } : null,
        c.thin ? { value: "Thin", name: "too little spend or too few orders to act on" } : null,
      ].filter(Boolean));
    }
    function totalText(t) {
      if (!t) return "—";
      if (S.metric === "roas") return fmt.roas(t.roas);
      if (S.metric === "spend") return fmt.inr(t.spend);
      return "";
    }
    function paint() {
      legend.replaceChildren(...(S.metric === "roas" && B ? [h("span", { class: "aa-key pos" }), h("span", null, `≥ ${fmt.roas(B, { exact: true })}`), h("span", { class: "aa-key neg" }), h("span", null, "below")]
        : S.metric === "profit" ? [h("span", { class: "aa-key pos" }), h("span", null, "profit"), h("span", { class: "aa-key neg" }), h("span", null, "loss")]
          : [h("span", { class: "aa-key ink" }), h("span", null, "darker = more")]));
      const table = h("table", { class: "aa-heat wide" },
        h("thead", null, h("tr", null, h("th", { class: "aa-corner" }, `${lab(r.y)} \\ ${lab(r.x)}`),
          r.cols.map((c, i) => h("th", { scope: "col", title: c }, h("span", null, c), h("small", { class: "num" }, totalText(r.col_totals && r.col_totals[i])))))),
        h("tbody", null, r.rows.map((row, yi) => h("tr", null,
          h("th", { scope: "row", title: row }, h("span", null, row), h("small", { class: "num" }, totalText(r.row_totals && r.row_totals[yi]))),
          r.cols.map((col, xi) => {
            const c = at.get(xi + ":" + yi);
            if (!c) return h("td", { class: "aa-c empty" }, "");
            const L = look(c);
            // spend is never "thin" for want of orders: only a sliver of the spend dims it; return metrics dim on c.thin
            const dim = S.metric === "spend" ? (+c.spend || 0) < 0.02 * totalSpend : c.thin;
            const td = h("td", { class: ["aa-c", "num", dim && "thin"], style: { background: L.bg }, tabindex: "0" }, L.text);
            UI.hover(td, () => tipFor(c));
            return td;
          })))));
      grid.replaceChildren(table);
    }
    paint();
  }

  window.SCREENS.push({ id: "ads", label: "Ad Analytics", icon: ICON, render, dates: true, about: ABOUT,
    keywords: "ad analytics creatives gallery thumbnails hook hold rate fatigue combine heat grid ad library brief" });
})();
