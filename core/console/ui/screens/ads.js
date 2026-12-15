/* Ad Analytics (PRD 21 T5; screen id "ads", "#ad-library" still opens it): what each creative did, not the campaign tree
   (that lives in Ads Manager). Two views here, and Breakdowns beside them in the place's tabs (screen "analysis"):
     #ads           Creatives: one tile per creative that spent in the dates. Thumbnail, format, creative type, spend,
                    ROAS against break-even, profit, hook rate (3-second plays / impressions), hold rate (ThruPlays /
                    3-second plays), CTR, CPM, frequency and a fatigue flag. Sort, filter and search. Hover: the words,
                    the headline, the transcript and the ads that use it. Click: a drawer with the daily trend, this
                    creative's age x gender and placement split, the ads, a preview link, the brand's Meta Ad Library and
                    "Make a brief from this" (a card for the creative strategist on the Agent Board).
     #ads/explore   Explore (#ads/combine still opens it): stacked filters, rows x columns, an optional third trait as
                    layers (Winners, 3D, Slices), click-to-drill and chip roll-up, and Best combinations of 1-5 traits
                    ranked on a cautious POAS with a confidence label. Traits: age, gender, placement, region, audience,
                    funnel stage, budget type (CBO/ABO/Advantage+), objective, format, video length, creative type, hook,
                    angle, who is in it, offer, product. Pairs Meta can't answer are greyed with the reason on hover.
   Opening the screen never pulls from Meta: it reads the warehouse only. "Refresh data" (a click) runs the same pull as
   before. Reads GET /api/desk/ad_analytics/creatives|creative|explore|values|best. Writes POST /api/desk/ad_analytics/brief (editor),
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
  const ABOUT = "Every creative that spent in these dates, and an explorer that stacks any traits (budget type, audience, age, gender, format, hook, angle, length) to find what wins where. Nothing is pulled from Meta until you press Refresh.";
  // an empty state whose reason (a server sentence) sits behind an (i) on the title
  function emptyWhy(el, opts, why) {
    const n = K.emptyState(el, opts);
    const t = why && n.querySelector("h3");
    if (t) t.append(" ", K.help(why));
    return n;
  }
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const SORTS = [
    { value: "spend", label: "Spend" }, { value: "roas", label: "ROAS" }, { value: "profit", label: "Profit" },
    { value: "hook_rate", label: "Hook rate" }, { value: "hold_rate", label: "Hold rate" }, { value: "ctr", label: "CTR" },
    { value: "cpm", label: "CPM", low: true }, { value: "frequency", label: "Frequency", low: true }];
  const SHOW = [{ value: "all", label: "All" }, { value: "above", label: "At or above break-even" }, { value: "below", label: "Below" },
    { value: "fatigue", label: "Tired" }];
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
    return p === "combine" || p === "explore" ? "combine" : p === "breakdowns" ? "breakdowns" : "creatives";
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
      emptyWhy(body, { art: "chart", title: "Ad Analytics did not load.",
        action: { label: "Try again", onClick: () => { S.cache.clear(); render(el, ctx); } } }, e.message);
    }
  }

  function topBar(v) {
    // the screen's views are the last level of the path in the title (and links in the sidebar), not a row of pills.
    // pushState, so the browser's back button returns to the view you came from. Breakdowns is the Account Insights
    // tab next door, and the data refreshes from the tape at the top, so neither needs a button here.
    const views = K.views([{ value: "creatives", label: "Gallery" }, { value: "combine", label: "Explore" }], v, (nv) => {
      history.pushState(null, "", nv === "combine" ? "#ads/explore" : "#ads");
      S.ctx = { ...S.ctx, params: nv === "combine" ? ["explore"] : [] };
      render(S.el, S.ctx);
    }, { label: "Ad Analytics views" });
    return views.el;
  }

  /* ================================================================ Creatives */
  async function drawCreatives(body, my) {
    const d = await get("creatives", {});
    if (my !== S.token) return;
    const T = d.totals || {}, B = be(d);
    const list = d.creatives || [];
    if (!list.length) {
      K.emptyState(body, { art: "box", title: "No creative spent in these dates.", hint: "Pick wider dates, or Refresh for the latest days." });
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
      notes: ok(T.tagged_share) && T.tagged_share < 0.5 ? [`Only ${fmt.pct(T.tagged_share)} of spend has AI labels: hook and type lean on the ad's words.`] : [] });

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
    const card = K.card({ id: "aa-creatives", title: "Creatives", help: "One tile per creative; the same creative in several ads counts once. Hover for its words, click for detail.",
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
      ? h("p", { class: "aa-note" }, `Covers ${fmt.pct(x.placement_cover)} of its spend`, " ",
        K.help("Meta's placement split was pulled before this creative's latest days. Refresh brings it up to date.")) : null;
    const pl = section("Placement", "Where it showed, over each ad's whole life.", cover, splitBars(x.placement, B));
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
    K.tip(brief, "Posts a card for the creative strategist on the Agent Board. Nothing is made or spent.");
    kids.push(h("div", { class: "aa-acts" }, brief, h("span", { class: "grow" }),
      L.preview ? extLink(L.preview, "Preview") : L.post ? extLink(L.post, "See the post") : null,
      L.ads_manager ? extLink(L.ads_manager, "Ads Manager") : null,
      L.ad_library ? extLink(L.ad_library, "Meta Ad Library") : null));
    el.replaceChildren(...kids);
  }

  function makeBrief(t) {
    const note = h("textarea", { class: "aa-note-in", rows: 3, placeholder: "Anything the strategist should know (optional)", "aria-label": "Note for the brief" });
    UI.modal({ title: "Make a brief from this", body: (el) => el.append(h("p", { class: "aa-muted" }, "Goes to the creative strategist on the Agent Board."), note),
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
  /* ================================================================ Explore (#ads/combine, #ads/explore)
     Stack traits as filters ("Inside: CBO · Broad · Female · 45-54"), pick rows, columns and an optional third trait
     (layers). Views: Grid (one heat grid), Winners (the layer value that did best in each cell), 3D (the layers stacked
     in space) and Slices (one small grid per layer). Click a cell to drill into it; remove a filter chip to roll back
     up. Below: Best combinations of 1-5 traits, ranked on a cautious POAS/ROAS with a confidence label, and where money
     leaks. Reads GET /api/desk/ad_analytics/explore|values|best. Traits Meta can't cross are greyed with the reason. */
  const DIM_ORDER = ["format", "hook", "angle", "length", "talent", "audience", "budget", "funnel", "objective", "offer", "tag", "product",
    "age", "gender", "placement", "region"];
  const XMETRICS = [{ value: "spend", label: "Spend" }, { value: "roas", label: "ROAS" }, { value: "poas", label: "POAS" },
    { value: "cpa", label: "CPA" }, { value: "profit", label: "Profit" }, { value: "orders", label: "Orders" }];
  const VIEWS = [{ value: "grid", label: "Grid" }, { value: "winners", label: "Winners" }, { value: "3d", label: "3D" }, { value: "slices", label: "Slices" }];
  const loadJSON = (k, d) => { try { return JSON.parse(store.get(k) || "") || d; } catch (e) { return d; } };
  Object.assign(S, {
    filters: loadJSON("aib-aa-f", {}), z: store.get("aib-aa-z") || "", view: store.get("aib-aa-view") || "grid", adding: null,
    bdims: (store.get("aib-aa-bd") || "budget,audience,gender,age,format").split(",").filter(Boolean),
    bsort: store.get("aib-aa-bs") || "poas", bmin: +(store.get("aib-aa-bm") || 5), tilt: 56, turn: -24, spread: 170,
  });
  if (!VIEWS.some((v) => v.value === S.view)) S.view = "grid";
  const saveF = () => store.set("aib-aa-f", JSON.stringify(S.filters));
  const fjson = () => (Object.keys(S.filters).length ? JSON.stringify(S.filters) : "");

  async function drawCombine(body, my) {
    const base = await get("creatives", {});            // shares the cache with Creatives; carries dims and break-even
    if (my !== S.token) return;
    const dims = (base.dims && base.dims.list) || [];
    const cant = (base.dims && base.dims.cant) || {};
    const ids = dims.map((d) => d.id);
    const lab = (id) => (dims.find((d) => d.id === id) || {}).label || id;
    for (const k of Object.keys(S.filters)) if (!ids.includes(k)) delete S.filters[k];
    const clash = (id, others) => {
      for (const o of others) {
        if (!o || o === id) continue;
        const w = cant[pairKey(id, o)];
        if (w) return w;
      }
      return null;
    };
    const fk = () => Object.keys(S.filters);
    const axesBut = (w) => ["x", "y", "z"].filter((k) => k !== w).map((k) => S[k]).filter(Boolean);
    const axisWhy = (w, id) => {
      if (axesBut(w).includes(id)) return "Already picked for another side.";
      return clash(id, [...axesBut(w), ...fk()]);
    };
    const order = [...DIM_ORDER.filter((i) => ids.includes(i)), ...ids.filter((i) => !DIM_ORDER.includes(i))];
    const fix = (w) => {
      const v = S[w];
      if (w === "z" && !v) return;
      if (!v || !ids.includes(v) || axisWhy(w, v)) S[w] = w === "z" ? "" : (order.find((i) => !axisWhy(w, i)) || "");
    };
    fix("x"); fix("y"); fix("z");
    if (!S.z && S.view !== "grid") S.view = "grid";

    // ---- filters: chips, add a filter (pick a trait, then its values)
    const fbar = h("div", { class: "ax-fbar", role: "group", "aria-label": "Filters" }, h("span", { class: "aa-ml" }, "Inside"));
    if (!fk().length) fbar.append(h("span", { class: "ax-all" }, "All ads"));
    for (const k of fk()) {
      const vals = S.filters[k];
      const x = h("button", { type: "button", class: "ax-chip-x", "aria-label": `Remove ${lab(k)} filter`,
        onclick: () => { delete S.filters[k]; saveF(); render(S.el, S.ctx); } }, "×");
      const edit = h("button", { type: "button", class: "ax-chip-t", title: "Change the values", onclick: () => { S.adding = k; render(S.el, S.ctx); } },
        h("b", null, lab(k) + ":"), " " + (vals.length > 2 ? `${vals.slice(0, 2).join(", ")} +${vals.length - 2}` : vals.join(", ")));
      fbar.append(h("span", { class: ["ax-chip", S.adding === k && "on"] }, edit, x));
    }
    // "+ Add filter" is a dropdown of traits (searchable when long); traits Meta can't cross with the rest are disabled
    const addSel = h("select", { class: "aa-sel sm ax-addsel", "aria-label": "Add a filter", onchange: (e) => { if (e.target.value) { S.adding = e.target.value; render(S.el, S.ctx); } } },
      h("option", { value: "", selected: true }, "+ Add filter"),
      order.filter((i) => !fk().includes(i)).map((i) => {
        const why = clash(i, [S.x, S.y, S.z, ...fk()].filter((o) => o !== i));
        return h("option", { value: i, disabled: why ? true : null, title: why || (dims.find((d) => d.id === i) || {}).help || "" }, lab(i) + (why ? " (Meta can't split)" : ""));
      }));
    fbar.append(addSel);
    if (fk().length) fbar.append(h("button", { type: "button", class: "btn ghost sm", onclick: () => { S.filters = {}; S.adding = null; saveF(); render(S.el, S.ctx); } }, "Clear all"));
    const addPanel = h("div", { class: "ax-add" });
    if (S.adding && S.adding !== "pick") {
      const dim = S.adding;
      const q = h("input", { type: "search", class: "ax-q", placeholder: `Search ${lab(dim).toLowerCase()}`, "aria-label": `Search ${lab(dim)}` });
      const list = h("div", { class: "ax-vals" });
      const close = h("button", { type: "button", class: "btn ghost sm", onclick: () => { S.adding = null; render(S.el, S.ctx); } }, "Cancel");
      addPanel.append(h("div", { class: "ax-add-h" }, h("b", null, lab(dim)), q, h("span", { class: "grow" }), close), list);
      UI.skeleton(list, 2);
      get("values", { dim, filters: fjson() }).then((r) => {
        if (my !== S.token) return;
        if (!r.ok) { list.replaceChildren(h("p", { class: "ax-hint" }, r.why || "Not available.")); return; }
        const picked = new Set(S.filters[dim] || []);
        const boxes = r.values.map((v) => {
          const cb = h("input", { type: "checkbox", checked: picked.has(v.value) || null, onchange: (e) => { e.target.checked ? picked.add(v.value) : picked.delete(v.value); } });
          return h("label", { class: "ax-val", "data-v": v.value.toLowerCase() }, cb, h("span", null, v.value), h("small", { class: "num" }, `${fmt.inr(v.spend)} · ${fmt.pct(v.share)}`));
        });
        q.addEventListener("input", () => { const t = q.value.trim().toLowerCase(); boxes.forEach((b) => { b.hidden = !!t && !b.dataset.v.includes(t); }); });
        const apply = h("button", { type: "button", class: "btn sm", onclick: () => {
          if (picked.size) S.filters[dim] = [...picked]; else delete S.filters[dim];
          S.adding = null; saveF(); render(S.el, S.ctx);
        } }, "Apply");
        list.replaceChildren(...(boxes.length ? boxes : [h("p", { class: "ax-hint" }, "No spend on this trait inside the filters.")]), h("div", { class: "ax-apply" }, apply));
        q.focus({ preventScroll: true });
      }).catch((e) => list.replaceChildren(h("p", { class: "ax-hint" }, e.message)));
    }

    // ---- rows, columns, layers: one line of pickers; traits Meta can't cross with the rest are disabled with the reason
    const pick = (label, w) => {
      const sel = h("select", { class: "aa-sel", "aria-label": label, onchange: (e) => {
        S[w] = e.target.value; store.set("aib-aa-" + w, S[w]);
        if (w === "z") S.view = S[w] ? (S.view === "grid" ? "winners" : S.view) : "grid";
        render(S.el, S.ctx);
      } },
      w === "z" ? h("option", { value: "", selected: !S.z || null }, "None") : null,
      order.map((id) => {
        const why = axisWhy(w, id);
        return h("option", { value: id, selected: S[w] === id || null, disabled: why ? true : null, title: why || "" }, lab(id) + (why && !axesBut(w).includes(id) ? " (Meta can't split)" : ""));
      }));
      return h("label", { class: "ax-pick" }, h("span", { class: "aa-ml" }, label), sel);
    };
    const swap = h("button", { type: "button", class: "btn ghost sm", title: "Swap rows and columns", onclick: () => {
      [S.x, S.y] = [S.y, S.x]; store.set("aib-aa-x", S.x); store.set("aib-aa-y", S.y); render(S.el, S.ctx);
    } }, "⇄ Swap");
    const pickers = h("div", { class: "ax-picks" }, pick("Columns", "x"), pick("Rows", "y"), swap, pick("Layers (3rd trait)", "z"));
    const holder = h("div", { class: "aa-heat-wrap" });
    const card = K.card({ id: "aa-combine", title: "Explore",
      help: "Stack filters, pick rows and columns, and add a third trait as layers. Click a cell to drill in; remove a filter to roll back up. Dimmed cells are too thin to act on.",
      sub: `${fmt.date(base.from)} – ${fmt.date(base.to)}`, body: (b) => b.append(fbar, addPanel, pickers, holder), cls: "aa-card" });
    const bestHolder = h("div", { class: "ax-best-wrap" });
    const bestCard = K.card({ id: "aa-best", title: "Best combinations",
      help: "Every mix of the traits you pick, inside the filters above, ranked on a cautious POAS: each one borrows ten orders' worth of the average, so a lucky ad with two orders can't top the list.",
      body: (b) => b.append(bestHolder), cls: "aa-card" });
    body.replaceChildren(card, bestCard);
    UI.skeleton(holder, 5);
    drawBest(bestHolder, my, { dims, ids, order, lab, clash, fk });
    const r = await get("explore", { x: S.x, y: S.y, z: S.z || "", filters: fjson() });
    if (my !== S.token) return;
    drawExplore(holder, r, { lab, order, clash, fk });
  }

  /* ---- colours: money only. ROAS against break-even, POAS against 1, CPA against the filtered average, profit against 0 */
  function painter(r, cells) {
    const B = ok(r.breakeven_roas) ? +r.breakeven_roas : null;
    const avgCpa = r.total && ok(r.total.cpa) ? +r.total.cpa : null;
    const mx = (k) => Math.max(1, ...cells.map((c) => Math.abs(+c[k] || 0)));
    const max = { spend: mx("spend"), orders: mx("orders"), profit: mx("profit") };
    const mix = (tone, k) => `color-mix(in srgb, var(${tone}) ${Math.round(8 + 34 * Math.min(1, k))}%, transparent)`;
    return (c, m = S.metric) => {
      if (!c) return { text: "", bg: "transparent" };
      if (m === "spend") return { text: fmt.inr(c.spend), bg: `color-mix(in srgb, var(--text) ${Math.round(4 + 30 * (+c.spend || 0) / max.spend)}%, transparent)` };
      if (m === "orders") return { text: ok(c.orders) ? fmt.num(c.orders) : "—", bg: `color-mix(in srgb, var(--text) ${Math.round(4 + 30 * (+c.orders || 0) / max.orders)}%, transparent)` };
      if (m === "roas") {
        if (!ok(c.roas)) return { text: "—", bg: "transparent" };
        return { text: fmt.roas(c.roas), bg: B ? mix(c.roas >= B ? "--pos" : "--neg", Math.abs(c.roas - B) / B) : "transparent" };
      }
      if (m === "poas") {
        if (!ok(c.poas)) return { text: "—", bg: "transparent" };
        return { text: (+c.poas).toFixed(2), bg: mix(c.poas >= 1 ? "--pos" : "--neg", Math.abs(c.poas - 1)) };
      }
      if (m === "cpa") {
        if (!ok(c.cpa)) return { text: "—", bg: "transparent" };
        return { text: fmt.inr(c.cpa), bg: avgCpa ? mix(c.cpa <= avgCpa ? "--pos" : "--neg", Math.abs(c.cpa - avgCpa) / avgCpa) : "transparent" };
      }
      if (!ok(c.profit)) return { text: "—", bg: "transparent" };
      return { text: fmt.inr(c.profit, { sign: true }), bg: mix(c.profit >= 0 ? "--pos" : "--neg", Math.abs(c.profit) / max.profit) };
    };
  }
  function cellTip(r, title, c) {
    const B = ok(r.breakeven_roas) ? +r.breakeven_roas : null;
    return UI.tip.rows(title, [
      { value: fmt.inrFull(c.spend), name: "spend" },
      ok(c.orders) ? { value: fmt.num(c.orders), name: `orders · ${c.conf || ""}` } : null,
      ok(c.roas) ? { value: fmt.roas(c.roas, { exact: true }), name: B ? `ROAS (break-even ${fmt.roas(B, { exact: true })})` : "ROAS" } : null,
      ok(c.roas_low) ? { value: fmt.roas(c.roas_low, { exact: true }), name: "ROAS, cautious low end" } : null,
      ok(c.poas) ? { value: (+c.poas).toFixed(2), name: "POAS (1.00 = break-even)" } : null,
      ok(c.cpa) ? { value: fmt.inr(c.cpa), name: "CPA" } : null,
      ok(c.profit) ? { value: fmt.inr(c.profit, { sign: true }), name: "profit after ads" } : null,
      c.best ? { value: c.best.value, name: `best ${S.z ? "" : ""}layer here${c.best.runner_up ? `, then ${c.best.runner_up}` : ""}` } : null,
      c.thin ? { value: "Thin", name: "too little spend or too few orders to act on" } : null,
    ].filter(Boolean));
  }

  function drawExplore(el, r, ctx) {
    const { lab } = ctx;
    if (!r.ok) { K.emptyState(el, { art: "chart", title: r.why || "This view can't be shown.", hint: "Remove a filter or pick other traits." }); return; }
    if (!r.cells || !r.cells.length) { emptyWhy(el, { art: "chart", title: "No rows inside these filters." }, (r.notes || []).join(" ")); return; }
    const moneyHidden = !ok(r.breakeven_roas);
    const allowed = XMETRICS.filter((m) => !(r.no_sales && m.value !== "spend") && !(moneyHidden && (m.value === "profit" || m.value === "poas")));
    if (!allowed.some((m) => m.value === S.metric)) S.metric = allowed.some((m) => m.value === "roas") ? "roas" : "spend";
    const vsel = h("select", { class: "aa-sel sm", "aria-label": "View", onchange: (e) => { S.view = e.target.value; store.set("aib-aa-view", S.view); paint(); } },
      VIEWS.map((v) => h("option", { value: v.value, selected: S.view === v.value || null, disabled: v.value !== "grid" && !r.z ? true : null,
        title: v.value !== "grid" && !r.z ? "Pick a Layers trait first" : "" }, v.label + (v.value !== "grid" && !r.z ? " (needs layers)" : ""))));
    const msel = h("select", { class: "aa-sel sm", "aria-label": "Show", onchange: (e) => { S.metric = e.target.value; store.set("aib-aa-metric", S.metric); paint(); } },
      allowed.map((m) => h("option", { value: m.value, selected: S.metric === m.value || null }, m.label)));
    const vseg = { el: h("label", { class: "ax-pick" }, h("span", { class: "aa-ml" }, "View"), vsel) };
    const mseg = { el: h("label", { class: "ax-pick" }, h("span", { class: "aa-ml" }, "Colour by"), msel) };
    const sum = h("p", { class: "ax-sum" });
    const t = r.total || {};
    sum.append(h("b", null, fmt.inr(t.spend)), ` spend${ok(r.share_of_all) && r.share_of_all < 1 ? ` (${fmt.pct(r.share_of_all)} of all)` : ""}`,
      ok(t.orders) ? ` · ${fmt.num(t.orders)} orders` : "", ok(t.roas) ? ` · ROAS ${fmt.roas(t.roas, { exact: true })}` : "",
      ok(t.poas) ? ` · POAS ${(+t.poas).toFixed(2)}` : "", ok(t.cpa) ? ` · CPA ${fmt.inr(t.cpa)}` : "");
    const legend = h("div", { class: "aa-leg" });
    const head = h("div", { class: "aa-heat-h" }, vseg.el, mseg.el, h("span", { class: "grow" }), legend);
    const stage = h("div", { class: "ax-stage" });
    const notes = (r.notes || []).filter(Boolean);
    el.replaceChildren(sum, head, stage, notes.length ? h("ul", { class: "aa-notes" }, notes.map((n) => h("li", null, n))) : null);
    const all = [...r.cells, ...(r.layers || []).flatMap((l) => l.cells)];
    const look = painter(r, all);

    function drill(c) {
      const col = r.cols[c.x], row = r.rows[c.y];
      if (col === "Other" || row === "Other") { toast("“Other” sums the smaller values. Pick a named cell to drill in."); return; }
      S.filters[r.x] = [col]; S.filters[r.y] = [row];
      const used = [r.x, r.y, ...Object.keys(S.filters)];
      const nextAxis = (taken) => ctx.order.find((i) => !used.includes(i) && !taken.includes(i) && !ctx.clash(i, [...used, ...taken]));
      const nx = nextAxis([S.z].filter(Boolean)), ny = nx && nextAxis([nx, S.z].filter(Boolean));
      if (nx && ny) { S.x = nx; S.y = ny; } else toast("No more traits left to split by inside these filters.");
      if (S.z && Object.keys(S.filters).includes(S.z)) S.z = "";
      saveF(); store.set("aib-aa-x", S.x); store.set("aib-aa-y", S.y);
      toast(`Inside ${lab(r.x)}: ${col} and ${lab(r.y)}: ${row}. Remove a filter to go back up.`);
      render(S.el, S.ctx);
    }
    const totalText = (tt) => (!tt ? "—" : S.metric === "spend" ? fmt.inr(tt.spend) : S.metric === "roas" ? fmt.roas(tt.roas)
      : S.metric === "poas" ? (ok(tt.poas) ? (+tt.poas).toFixed(2) : "—") : S.metric === "cpa" ? fmt.inr(tt.cpa) : "");

    function table(cells, { winners = false, mini = false } = {}) {
      const at = new Map(cells.map((c) => [c.x + ":" + c.y, c]));
      const totalSpend = cells.reduce((a, c) => a + (+c.spend || 0), 0) || 1;
      return h("table", { class: ["aa-heat", "wide", mini && "ax-mini"] },
        h("thead", null, h("tr", null, h("th", { class: "aa-corner" }, mini ? "" : `${lab(r.y)} \\ ${lab(r.x)}`),
          r.cols.map((c, i) => h("th", { scope: "col", title: c }, h("span", null, c), mini ? null : h("small", { class: "num" }, totalText(r.col_totals && r.col_totals[i])))))),
        h("tbody", null, r.rows.map((row, yi) => h("tr", null,
          h("th", { scope: "row", title: row }, h("span", null, row), mini ? null : h("small", { class: "num" }, totalText(r.row_totals && r.row_totals[yi]))),
          r.cols.map((col, xi) => {
            const c = at.get(xi + ":" + yi);
            if (!c) return h("td", { class: "aa-c blank" }, "");
            const dim = S.metric === "spend" ? (+c.spend || 0) < 0.02 * totalSpend : c.thin;
            let td;
            if (winners) {
              const w = c.best;
              const L = w ? look({ ...c, roas: w.roas, poas: w.poas }, S.metric === "poas" && ok(w.poas) ? "poas" : "roas") : { bg: "transparent" };
              td = h("td", { class: ["aa-c", "ax-win", dim && "thin"], style: { background: L.bg }, tabindex: "0" },
                w ? [h("b", null, w.value), h("small", { class: "num" }, `${ok(w.poas) ? "POAS " + (+w.poas).toFixed(2) : fmt.roas(w.roas)} · ${w.conf || ""}`)] : "—");
            } else {
              const L = look(c);
              td = h("td", { class: ["aa-c", "num", dim && "thin"], style: { background: L.bg }, tabindex: "0" }, L.text);
            }
            UI.hover(td, () => cellTip(r, `${col} · ${row}`, c));
            if (!mini) {
              td.classList.add("ax-click");
              td.addEventListener("click", () => drill(c));
              td.addEventListener("keydown", (e) => { if (e.key === "Enter") drill(c); });
            }
            return td;
          })))));
    }

    function cube() {
      const L = r.layers || [];
      const nx = r.cols.length, ny = r.rows.length, T = nx > 8 ? 48 : 66, gap = 5;
      const W = nx * (T + gap), H = ny * (T + gap);
      const wrap = h("div", { class: "ax-3d" });
      const stage3 = h("div", { class: "ax-3d-stage", style: { width: W + "px", height: H + "px",
        transform: `rotateX(${S.tilt}deg) rotateZ(${S.turn}deg)` } });
      L.forEach((layer, i) => {
        const at = new Map(layer.cells.map((c) => [c.x + ":" + c.y, c]));
        const plane = h("div", { class: "ax-plane", style: { width: W + "px", height: H + "px", transform: `translateZ(${i * S.spread}px)`,
          gridTemplateColumns: `repeat(${nx}, ${T}px)`, gap: gap + "px" } });
        for (let y = 0; y < ny; y++) {
          for (let x = 0; x < nx; x++) {
            const c = at.get(x + ":" + y);
            const look1 = c ? look(c) : { bg: "transparent", text: "" };
            const tile = h("div", { class: ["ax-tile", !c && "none", c && c.thin && "thin"], style: { background: c ? look1.bg : "transparent" } }, c ? look1.text : "");
            if (c) UI.hover(tile, () => cellTip(r, `${layer.value} · ${r.cols[x]} · ${r.rows[y]}`, c));
            plane.append(tile);
          }
        }
        plane.append(h("div", { class: "ax-plane-l" }, h("b", null, layer.value), h("small", null, `${fmt.inr(layer.spend)}${ok(layer.roas) ? " · " + fmt.roas(layer.roas) : ""}`)));
        stage3.append(plane);
      });
      const axes = h("div", { class: "ax-3d-axes" }, h("span", null, `Across: ${lab(r.x)} (${r.cols.join(", ")})`), h("span", null, `Down: ${lab(r.y)} (${r.rows.join(", ")})`),
        h("span", null, `Layers, bottom to top: ${lab(r.z)}`));
      const knob = (label, key, min, max) => h("label", { class: "ax-knob" }, h("span", null, label),
        h("input", { type: "range", min, max, value: S[key], oninput: (e) => { S[key] = +e.target.value; stage3.style.transform = `rotateX(${S.tilt}deg) rotateZ(${S.turn}deg)`;
          if (key === "spread") [...stage3.children].forEach((p, i) => { p.style.transform = `translateZ(${i * S.spread}px)`; }); } }));
      wrap.append(h("div", { class: "ax-3d-view", style: { height: Math.max(420, H * 0.75 + L.length * S.spread * 0.85 + 140) + "px" } }, stage3));
      return h("div", null, h("div", { class: "ax-knobs" }, knob("Tilt", "tilt", 0, 80), knob("Turn", "turn", -90, 90), knob("Spread", "spread", 40, 240)), wrap, axes);
    }

    function paint() {
      legend.replaceChildren(...(S.metric === "roas" && ok(r.breakeven_roas) ? [h("span", { class: "aa-key pos" }), h("span", null, `≥ ${fmt.roas(r.breakeven_roas, { exact: true })}`), h("span", { class: "aa-key neg" }), h("span", null, "below")]
        : S.metric === "poas" ? [h("span", { class: "aa-key pos" }), h("span", null, "≥ 1.00"), h("span", { class: "aa-key neg" }), h("span", null, "below")]
          : S.metric === "cpa" ? [h("span", { class: "aa-key pos" }), h("span", null, "below average"), h("span", { class: "aa-key neg" }), h("span", null, "above")]
            : S.metric === "profit" ? [h("span", { class: "aa-key pos" }), h("span", null, "profit"), h("span", { class: "aa-key neg" }), h("span", null, "loss")]
              : [h("span", { class: "aa-key ink" }), h("span", null, "darker = more")]));
      const v = r.z ? S.view : "grid";
      if (v === "winners") {
        stage.replaceChildren(h("p", { class: "ax-hint" }, `Each cell names the ${lab(r.z).toLowerCase()} that did best there, on the cautious ROAS. Hover for the runner-up.`),
          h("div", { class: "aa-heat-scroll" }, table(r.cells, { winners: true })));
      } else if (v === "3d") {
        stage.replaceChildren(cube());
      } else if (v === "slices") {
        stage.replaceChildren(h("div", { class: "ax-slices" }, (r.layers || []).map((l) => h("div", { class: "ax-slice" },
          h("h4", null, l.value, h("small", null, ` ${fmt.inr(l.spend)}${ok(l.roas) ? " · " + fmt.roas(l.roas) : ""}${ok(l.poas) ? " · POAS " + (+l.poas).toFixed(2) : ""}`)),
          h("div", { class: "aa-heat-scroll" }, table(l.cells, { mini: true }))))));
      } else {
        stage.replaceChildren(h("div", { class: "aa-heat-scroll" }, table(r.cells)));
      }
    }
    paint();
  }

  /* ---- Best combinations and where money leaks */
  async function drawBest(el, my, ctx) {
    const { order, lab, clash, fk } = ctx;
    S.bdims = S.bdims.filter((d) => order.includes(d) && !clash(d, fk()));
    // a pivot bar: one dropdown per trait in the mix, and one more to add a trait (up to five)
    const redraw = () => { store.set("aib-aa-bd", S.bdims.join(",")); drawBest(el, my, ctx); };
    const traitSel = (cur, i) => h("select", { class: "aa-sel sm", "aria-label": cur ? `Trait ${i + 1}` : "Add a trait", onchange: (e) => {
        const v = e.target.value;
        if (cur) S.bdims = v === "__x" ? S.bdims.filter((d) => d !== cur) : S.bdims.map((d) => (d === cur ? v : d));
        else if (v) S.bdims = [...S.bdims, v];
        redraw();
      } },
      cur ? null : h("option", { value: "", selected: true }, "+ Add a trait"),
      order.filter((id) => id === cur || !S.bdims.includes(id)).map((id) => {
        const why = id !== cur && clash(id, [...S.bdims.filter((d) => d !== cur), ...fk()]);
        return h("option", { value: id, selected: id === cur || null, disabled: why ? true : null, title: why || "" }, lab(id) + (why ? " (Meta can't split)" : ""));
      }),
      cur && S.bdims.length > 1 ? h("option", { value: "__x" }, "Remove") : null);
    const toggles = h("div", { class: "ax-picks ax-pivot", role: "group", "aria-label": "Traits to combine" }, h("span", { class: "aa-ml" }, "Combine"),
      S.bdims.map((d, i) => [i ? h("span", { class: "ax-plus" }, "×") : null, traitSel(d, i)]).flat(),
      S.bdims.length < 5 ? traitSel("", S.bdims.length) : h("span", { class: "ax-hint" }, "Up to five; filter on the rest above."));
    const sortSel = h("select", { class: "aa-sel sm", "aria-label": "Rank by", onchange: (e) => { S.bsort = e.target.value; store.set("aib-aa-bs", S.bsort); drawBest(el, my, ctx); } },
      [["poas", "POAS"], ["roas", "ROAS"], ["profit", "Profit"], ["cpa", "Lowest CPA"], ["spend", "Spend"]].map(([v, l]) => h("option", { value: v, selected: S.bsort === v || null }, l)));
    const STEPS = [1, 3, 5, 10, 20, 30, 50];
    const minLbl = h("b", { class: "num" }, `${S.bmin}+ orders`);
    const slider = h("input", { type: "range", min: 0, max: STEPS.length - 1, step: 1, value: Math.max(0, STEPS.indexOf(S.bmin)), "aria-label": "Minimum orders",
      oninput: (e) => { minLbl.textContent = `${STEPS[+e.target.value]}+ orders`; },
      onchange: (e) => { S.bmin = STEPS[+e.target.value]; store.set("aib-aa-bm", String(S.bmin)); drawBest(el, my, ctx); } });
    const sseg = { el: h("label", { class: "ax-pick" }, h("span", { class: "aa-ml" }, "Rank by"), sortSel) };
    const mseg = { el: h("label", { class: "ax-pick ax-knob" }, h("span", { class: "aa-ml" }, "At least"), slider, minLbl) };
    const out = h("div", { class: "ax-best" });
    el.replaceChildren(toggles, h("div", { class: "aa-heat-h" }, sseg.el, mseg.el), out);
    if (!S.bdims.length) { out.replaceChildren(h("p", { class: "ax-hint" }, "Pick one or more traits to combine.")); return; }
    UI.skeleton(out, 4);
    let r;
    try {
      r = await get("best", { dims: S.bdims.join(","), filters: fjson(), sort: S.bsort, min_orders: S.bmin });
    } catch (e) { out.replaceChildren(h("p", { class: "ax-hint" }, e.message)); return; }
    if (my !== S.token) return;
    if (!r.ok) { K.emptyState(out, { art: "chart", title: r.why || "These can't be ranked." }); return; }
    const B = ok(r.breakeven_roas) ? +r.breakeven_roas : null;
    const explore = (row) => {
      S.filters = { ...S.filters };
      for (const [k, v] of Object.entries(row.values)) S.filters[k] = [v];
      saveF();
      const used = Object.keys(S.filters);
      const nx = order.find((i) => !used.includes(i) && !clash(i, used));
      const ny = nx && order.find((i) => !used.includes(i) && i !== nx && !clash(i, [...used, nx]));
      if (nx && ny) { S.x = nx; S.y = ny; S.z = ""; S.view = "grid"; }
      render(S.el, S.ctx);
      scrollTo({ top: 0, behavior: "smooth" });
    };
    const rowsOf = (list, leak) => h("table", { class: "ax-tbl" },
      h("thead", null, h("tr", null, ["", "Combination", "Spend", "Orders", "ROAS", "POAS", "CPA", "Profit", leak ? "" : "Confidence", ""].map((x) => h("th", null, x)))),
      h("tbody", null, list.map((x, i) => h("tr", { class: "ax-brow", tabindex: "0", title: "Open this mix in the grid above",
        onclick: () => explore(x), onkeydown: (e) => { if (e.key === "Enter") explore(x); } },
        h("td", { class: "num ax-rank" }, String(i + 1)),
        h("td", null, h("div", { class: "ax-pills" }, Object.entries(x.values).map(([k, v]) => h("span", { class: "ax-pill", title: lab(k) }, v)))),
        h("td", { class: "num" }, fmt.inr(x.spend), h("small", null, ok(x.share) ? (x.share < 0.001 ? " <0.1%" : ` ${(x.share * 100).toFixed(1)}%`) : "")),
        h("td", { class: "num" }, ok(x.orders) ? fmt.num(x.orders) : "—"),
        h("td", { class: ["num", B && ok(x.roas) && (x.roas >= B ? "pos" : "neg")] }, fmt.roas(x.roas, { exact: true })),
        h("td", { class: ["num", ok(x.poas) && (x.poas >= 1 ? "pos" : "neg")] }, ok(x.poas) ? (+x.poas).toFixed(2) : "—"),
        h("td", { class: "num" }, ok(x.cpa) ? fmt.inr(x.cpa) : "—"),
        h("td", { class: ["num", ok(x.profit) && (x.profit >= 0 ? "pos" : "neg")] }, ok(x.profit) ? fmt.inr(x.profit, { sign: true }) : "—"),
        leak ? h("td") : h("td", null, h("span", { class: ["ax-conf", (x.conf || "").toLowerCase()] }, x.conf || "—")),
        h("td", { class: "ax-go", "aria-hidden": "true" }, "›")))));
    const parts = [h("p", { class: "ax-sum" }, `${fmt.num(r.kept)} of ${fmt.num(r.count)} combinations have ${S.bmin}+ orders. Top ${Math.min(r.rows.length, 25)}:`)];
    parts.push(r.rows.length ? h("div", { class: "aa-heat-scroll" }, rowsOf(r.rows, false)) : h("p", { class: "ax-hint" }, "Nothing passes the minimum. Lower it, or combine fewer traits."));
    if (r.leaks && r.leaks.length) parts.push(h("h4", { class: "ax-h4" }, "Where money leaks"), h("p", { class: "ax-hint" }, "Combinations with at least 1% of the spend that lose money after ads, biggest loss first."),
      h("div", { class: "aa-heat-scroll" }, rowsOf(r.leaks, true)));
    if (r.notes && r.notes.length) parts.push(h("ul", { class: "aa-notes" }, r.notes.map((n) => h("li", null, n))));
    out.replaceChildren(...parts);
  }

  window.SCREENS.push({ id: "ads", label: "Ad Analytics", icon: ICON, render, dates: true, about: ABOUT,
    keywords: "ad analytics creatives gallery thumbnails hook hold rate fatigue combine explore heat grid heatmap 3d drill down best combinations cbo abo angle ad library brief" });
})();
