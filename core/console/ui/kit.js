/* Console kit: the shared pieces every screen opens with, the extra charts, and the person's own look and layout.
   Loads after lib.js and before the screens; exposes window.K (also UI.kit). Builds on UI (h, fmt, tip, charts, drawer);
   nothing here replaces lib.js. Styles: kit.css (prefix k-). Usage examples: core/console/DESIGN.md section 7.

   A SCREEN, IN ORDER (Linear direction, 28 Nov: one font, near-monochrome, one accent, arrows for good/bad, no prose)
     SCREENS entry `about: "..."` or K.pageInfo(text)   the screen's explanation, behind an (i) beside the page title
     el.append(K.takeaway({...}))           the METRIC HEADER: 3-5 headline metrics + one short status label (always first)
     K.layout(el, "today", [K.card(...)])   the cards, in the person's order, minus the ones they hid; "Edit layout" in the head
   Text: no sentences on the page. A card title has an (i) (K.help); column headers get K.tip; long how-tos go in K.details.

   METRIC HEADER AND NUMBERS
     K.takeaway({numbers:[{id?, label, value | num+fmt, delta?, good?, help?, sub?, spark?, labels?, sparkFmt?}], verdict?, status?, chip?,
                 say?, notes?, action?:{label, href|onClick}, more?, tools?: [Node], max = 5})
         tools: extra small buttons beside the action (Today: Refresh, Edit metrics). max: how many numbers fit (Today allows 6).
         numbers: up to 5, each a big number + label (i) + ▲▼ delta + a short sub line + an optional sparkline.
         status: ONE short label ("Below break-even"); else chip; else by verdict (good | bad | attention | neutral -> a small dot).
         say (old callers' sentence) and notes are never printed: they show only in the status label's (i) tooltip
         (10 Dec: no note marker on the page either). tone is ignored: numbers stay ink. more: a "How it's worked out" drawer.
     K.metric(n)                            one headline metric (the same cell, for custom headers).
     K.pageInfo(text | {title, body})       (i) beside the page title (replaces the screen's `about`).
     K.kpi({id?, label, help?, value, num?, fmt?, delta?, good?: "up"|"down"|"none", spark?: [n], labels?: [iso], sparkFmt?, sub?, onClick?})
         num + fmt: the value counts up from the last value shown (once per id). tone is accepted and ignored (ink numbers).
     K.kpis(tiles, {cols?})                 a row of tiles.   K.stats([{label, value, sub?, help?}]) a quiet stat row.
     K.delta(change, good = "up")           ▲ +12%: the number in ink, only the arrow glyph tinted (muted green good, muted red bad).
     K.chip(text, kind = "neutral", {icon?})  kind: good | bad | attention | neutral | line. Neutral fill; only its icon is tinted.

   EXPLAIN WITHOUT PARAGRAPHS
     K.help(text | {title, body})           a "?" button: hover or focus shows the tip, click pins it, Esc hides it.
     K.tip(el, text | {title, body} | () => content)   hover/focus explanation on any label, number or column header.
     Learn more: K.help(c, {more: "poas"}), K.tip(el, c, {more}), K.label(text, c, {more}), {title, body, more}, or a text
                                            ending in [[poas]] adds a "Learn more" link to /guide#poas (new tab).
     K.label(text, help?)                   a label with its "?".
     K.term(key, {cap?, help?})             a jargon word in the person's words: "ROAS" (expert) or "Return on ad spend" (plain),
                                            with a tooltip giving the other name and the meaning. K.word(key) is the bare string.
                                            Keys: roas, poas, mer, cpa, cpm, cpc, ctr, aov, lpv, atc, gp, pa, be, spend, store, meta.
     K.details({title, sub?, body(el)}, label = "How it works")   a text button that opens the explanation in a side drawer.

   CARDS, LAYOUT, EMPTY, LOADING, FEEDBACK
     K.card({id, title, help?, sub?, tools?: [Node], body?: Node | (el) => void, span?: 4|6|8|12, cls?})  -> section.card
     K.layout(el, screenId, cards, {edit = true}) -> {grid, set(cards)}   applies the person's order and hidden cards;
                                            adds "Edit layout" to the page head (move with drag or ↑ ↓, hide, reset).
     K.seg(options, value, onChange, opts) -> {el, set, get}   segmented control (UI.charts.segmented in its own box).
     K.emptyState(el, {art?, title, hint?, action?:{label, onClick|href}})   art: chart | inbox | plug | calm | search | box | truck
     K.skeleton(el, "dashboard" | kinds)    placeholder shapes (takeaway bar, tiles, big chart).   K.toast(msg, kind, opts) = UI.toast.
     K.countUp(el, to, fmt, {key})          animate a number (respects reduced motion and the "less motion" preference).

   CHARTS  K.charts = UI.charts (spark, line, columns, bars, funnel, gauge, ring, heat, slider, segmented, toggle) plus:
     vbars(el, [{label, value, tone?}], {fmt, height, mark?:{value,label}, onClick, label})            vertical ranked bars
     stacked(el, [{label, parts:{key: n}}], {keys:[{key, name}], fmt, height, label})                 stacked columns, ink shades
     waterfall(el, [{label, value, total?}], {fmt, height, label})       running total; green adds, red takes away, ink totals
     donut(el, [{name, value}], {center?, sub?, fmt, size})              up to 5 parts, ink shades, legend with values
     bullet(el, {value, target?, breakeven?, max?, fmt, label?, good?: "up"|"down"})   value vs target vs break-even
     calendar(el, [{date, value, note?}], {fmt, diverging?, label})      weeks as columns, Mon-Sun rows
     scatter(el, [{x, y, r?, label, tone?, id?}], {xFmt, yFmt, xLabel, yLabel, hline?:{y,label}, vline?:{x,label}, quads?, logX?, height, onClick})
     bubble(el, [{x, y, size, label, tone, id, extra}], {..scatter, sizeFmt, sizeLabel, quads:[tl,tr,bl,br]})   profit and loss by size
     hist(el, [n | {value, label}], {bins?, fmt, xLabel, unit, split?, splitLabel, marks?, mean = true, median = true})  -> stats
     heatmap(el, {rows, cols, values:[[v]], notes?}, {fmt, rowLabel, name, low, high})   one hue; losses in muted red
     box(el, [{label, values}], {fmt, mark?:{value,label}})      box plots on a shared axis (min, q1, median, q3, max, mean)
     pie(el, parts, o)                                          donut drawn solid; donut keeps its centre number
     K.chart(el, {key, catalog:[{id, name, points, fmt?}], defaults?, max = 3, ...line opts})   a line chart with "Edit chart":
                                            the person picks which lines to show (saved in prefs.charts[key])
     trend(el, [{x: iso, y}], {window = 7, yFmt, name, marks?, band = true})   daily columns + rolling average + ±1 sd band
     multiples(el, [{title, points, value?, delta?, good?}], {yFmt, shared = true, height, min})   small multiples
     UI.charts.line also takes notes:[{x, label}] (dashed day markers) besides marks (target lines) and bands (shaded ranges).
     Colours: --c1 (= --accent) is the primary series and profit; --neg (muted red) is loss; greys (--s1..--s7) for the rest,
     always with a legend; --seq1..--seq5 is the single-hue sequential ramp. Text is never in a series colour.

   PREFERENCES (per person: localStorage "aib-prefs" + GET/POST /api/prefs -> outputs/console/prefs/<person>.json)
     K.prefs.get(key) | .all() | .set(patch) | .on(fn) -> off() | .reset()
       theme system|light|dark, density comfortable|compact, numbers indian|intl, terms plain|expert, range 7d|30d|90d|12m (old), opens today|yesterday|7d|30d|90d,
       motion full|less, rail {pinned, hidden, order}, layout {screenId: {order, hidden}}
     Number style (from prefs) and currency (from the brand) live in UI.fmt.inr / inrFull / num (lib.js), so every screen follows.
     K.appearance() -> the Settings > Appearance card.   K.rail(railEl) is called by lib.js after it builds the rail.
*/
(() => {
  "use strict";
  const UI = window.UI;
  if (!UI) return;
  const { h, s, fmt, tip, hover, icons } = UI;
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const MINUS = "−";
  const html = (str) => h("span", { html: str, style: { display: "contents" } });
  const root = document.documentElement;
  const lessMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches || root.getAttribute("data-motion") === "less" || document.visibilityState === "hidden";
  /* Animation only enhances. A background tab can report "visible" yet paint no frames, so an entrance animation would
     sit on its hidden first frame. Every animated element (.k-in, cards in a grid, chart bars, empty-state drawings and
     any screen element marked .k-anim) is marked .k-still (resting, visible; kit.css) the moment it is added; the next
     painted frame (requestAnimationFrame only fires when the page paints) lets it animate. No frame, no animation. */
  const ANIM_SEL = ".k-in, .k-grid > .card, .k-chart .k-bar, .k-art, .k-anim";
  let animQ = [], animRaf = 0;
  function animFrame() {
    animRaf = 0;
    const now = performance.now(), q = animQ; animQ = [];
    for (const [e, t] of q) if (now - t < 400) e.classList.remove("k-still");   // a late first frame: stay still
  }
  function markStill(node) {
    if (!(node instanceof Element)) return;
    const t = performance.now();
    const list = node.matches(ANIM_SEL) ? [node, ...node.querySelectorAll(ANIM_SEL)] : node.querySelectorAll(ANIM_SEL);
    for (const e of list) { if (e.classList.contains("k-still")) continue; e.classList.add("k-still"); animQ.push([e, t]); }
    if (animQ.length && !animRaf) animRaf = requestAnimationFrame(animFrame);
  }
  new MutationObserver((muts) => { for (const m of muts) for (const n of m.addedNodes) markStill(n); })
    .observe(root, { childList: true, subtree: true });
  const ls = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private window */ } },
    del(k) { try { localStorage.removeItem(k); } catch (e) { /* private window */ } },
  };

  /* ================================================================== preferences */
  const DEFAULTS = { theme: "system", density: "comfortable", numbers: "indian", terms: "plain", range: "30d", opens: "yesterday", motion: "full",
    rail: { pinned: [], hidden: [], order: [] }, layout: {}, metrics: {}, charts: {} };
  const PKEY = "aib-prefs";
  let P = load();
  const subs = new Set();
  function load() {
    let saved = {};
    try { saved = JSON.parse(ls.get(PKEY) || "{}") || {}; } catch (e) { saved = {}; }
    if (!saved.theme) { const t = ls.get("aib-theme"); if (t === "light" || t === "dark") saved.theme = t; }   // the old top-bar switch
    return merge(DEFAULTS, saved);
  }
  function merge(a, b) {
    const o = { ...a, ...(b || {}) };
    o.rail = { ...DEFAULTS.rail, ...(a.rail || {}), ...((b && b.rail) || {}) };
    o.layout = b && b.layout && typeof b.layout === "object" ? b.layout : a.layout || {};   // a patch sends the whole layout map
    o.metrics = b && b.metrics && typeof b.metrics === "object" ? b.metrics : a.metrics || {};   // and the whole metrics map
    o.charts = b && b.charts && typeof b.charts === "object" ? b.charts : a.charts || {};   // and the whole charts map
    return o;
  }
  let postT = 0, pending = {};
  function post(patch) {
    Object.assign(pending, patch);
    clearTimeout(postT);
    postT = setTimeout(() => {
      const body = { prefs: pending }; pending = {};
      UI.api("/api/prefs", { method: "POST", body }).catch(() => { /* an old server or no role: the browser copy still works */ });
    }, 500);
  }
  const prefs = {
    get: (k) => P[k],
    all: () => JSON.parse(JSON.stringify(P)),
    set(patch, { save = true } = {}) {
      const before = P;
      P = merge(P, patch);
      ls.set(PKEY, JSON.stringify(P));
      if (patch.range && patch.range !== before.range) ls.set("aib-range", patch.range);
      apply(before);
      if (save) post(patch);
      for (const fn of subs) { try { fn(P, before); } catch (e) { console.warn(e); } }
    },
    on(fn) { subs.add(fn); return () => subs.delete(fn); },
    reset() {
      const before = P; P = merge(DEFAULTS, {}); ls.set(PKEY, JSON.stringify(P)); apply(before);
      UI.api("/api/prefs", { method: "POST", body: { reset: true } }).catch(() => null);
      for (const fn of subs) fn(P, before);
    },
  };

  function themeNow() { return P.theme === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : P.theme; }
  function apply(before = {}) {
    const t = themeNow();
    if (root.getAttribute("data-theme") !== t) { root.setAttribute("data-theme", t); requestAnimationFrame(() => UI.charts.redraw()); }
    if (P.theme === "system") ls.del("aib-theme"); else ls.set("aib-theme", P.theme);
    P.density === "compact" ? root.setAttribute("data-density", "compact") : root.removeAttribute("data-density");
    P.motion === "less" ? root.setAttribute("data-motion", "less") : root.removeAttribute("data-motion");
    root.setAttribute("data-terms", P.terms);
    patchFmt();
    const rail = document.getElementById("rail");
    if (rail && rail.children.length && JSON.stringify(before.rail) !== JSON.stringify(P.rail)) K.rail(rail);
    if ((before.numbers && before.numbers !== P.numbers) || (before.terms && before.terms !== P.terms)) rerender();
  }
  matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => { if (P.theme === "system") apply(P); });
  /** re-draw the open screen (number style or words changed): the same as picking its date range again */
  function rerender() { dispatchEvent(new HashChangeEvent("hashchange")); }

  /* ------------------------------------------------------------------ number style and currency */
  // The one money formatter is UI.fmt in lib.js: it takes the brand's currency from /api/brand at boot, and the
  // person's number style from here. INR follows the style picked (lakh and crore by default); every other currency
  // always reads in thousand and million.
  function patchFmt() { fmt.setMoney({ numbers: P.numbers }); }
  /** "Profit per ₹1 of ads" -> "Profit per $1 of ads" for a USD brand (fixed words written with ₹) */
  const cur = (s) => fmt.cur(s);
  /** K.money(v, {sign, full}) with the person's style and the brand's currency */
  const money = (v, { sign = false, full = false } = {}) => (full ? fmt.inrFull(v, { sign }) : fmt.inr(v, { sign }));

  /* ------------------------------------------------------------------ words: plain or expert */
  const TERMS = {
    roas: ["ROAS", "Return on ad spend", "Sales Meta credits to your ads ÷ ad spend."],
    poas: ["POAS", "Profit per ₹1 of ads", "Gross profit ÷ ad spend."],
    mer: ["MER", "Store return", "Every store sale ÷ ad spend, not only the sales Meta claims."],
    cpa: ["CPA", "Cost per order", "Ad spend ÷ orders Meta counted."],
    cpm: ["CPM", "Cost per 1,000 views", "What 1,000 ad views cost. Lower is better."],
    cpc: ["CPC", "Cost per click", "Ad spend ÷ link clicks."],
    ctr: ["CTR", "Click rate", "Link clicks ÷ times the ad was shown."],
    aov: ["AOV", "Average order", "Sales ÷ orders."],
    lpv: ["LPV", "Landing views", "People who loaded your page after a click."],
    atc: ["ATC", "Add to cart", "People who added a product to the cart."],
    gp: ["GP", "Gross profit", "Sales minus product, shipping, fees and returns."],
    pa: ["Profit after ads", "Profit after ads", "Gross profit minus ad spend."],
    be: ["Break-even ROAS", "Break-even", "The ROAS where ads stop costing you profit."],
    spend: ["Spend", "Ad spend", "What Meta charged for the ads."],
    store: ["Store sales", "Store sales", "Every order in the store, from any channel."],
    meta: ["Meta-attributed sales", "Meta says", "Sales Meta links to an ad click or view."],
  };
  /** each term's section in the reference guide (/guide#...): its tooltip ends with "Learn more" */
  const TERM_GUIDE = { roas: "roas", poas: "poas", mer: "mer", cpa: "cpa", cpm: "cpm", cpc: "cpc", ctr: "ctr", aov: "aov",
    lpv: "landing-page-views", atc: "add-to-cart", gp: "gross-profit", pa: "profit-after-ads", be: "break-even-roas",
    spend: "ad-spend", store: "store-sales", meta: "revenue-from-ads" };
  const word = (key, { cap = true } = {}) => {
    const t = TERMS[key]; if (!t) return key;
    const w = cur(P.terms === "expert" ? t[0] : t[1]);
    return cap ? w : w.charAt(0).toLowerCase() + w.slice(1);
  };
  function term(key, { cap = true, help = true } = {}) {
    const t = TERMS[key];
    const el = h("span", { class: "k-term" }, word(key, { cap }));
    if (t && help) {
      const other = cur(P.terms === "expert" ? t[1] : t[0]);
      tipOn(el, { title: other !== word(key) ? other : null, body: cur(t[2]) }, { more: TERM_GUIDE[key] });
    }
    return el;
  }

  /* ================================================================== explain without paragraphs */
  const content = (c) => (typeof c === "function" ? c() : typeof c === "string" ? tip.text(null, c) : Array.isArray(c) || c instanceof Node ? c : tip.text(c.title || null, c.body || ""));
  /* "Learn more": a tip may carry a guide anchor, as {more: "poas"} (option or field) or a text ending in [[poas]].
     It then ends with a "Learn more" link to /guide#poas (new tab). Tips without one behave exactly as before. */
  const MORE = /\s*\[\[([a-z0-9][a-z0-9-]*)\]\]/g;
  function moreOf(c, more) {
    const pick = (s) => { let a = null; const t = String(s).replace(MORE, (m, id) => { a = a || id; return ""; }).trim(); return [t, a]; };
    if (typeof c === "string") { const [t, a] = pick(c); return { c: t, more: more || a }; }
    if (c && typeof c === "object" && !Array.isArray(c) && !(c instanceof Node)) {
      const [t, a] = pick(c.body || ""); const [ti, b] = pick(c.title || "");
      return { c: { ...c, title: ti || null, body: t }, more: more || c.more || a || b };
    }
    return { c, more: more || null };
  }
  const guideLink = (id) => h("div", { style: { marginTop: "6px" } },
    h("a", { href: "/guide#" + id, target: "aib-guide", class: "k-learn", style: { color: "var(--violet)", font: "500 12px var(--sans)", textDecoration: "none" } }, "Learn more"));
  const withMore = (c, more) => (more ? [content(c), guideLink(more)] : content(c));
  const flat = (x) => [].concat(x).flat(Infinity).filter((n) => n !== null && n !== undefined && n !== false)
    .map((n) => (n instanceof Node ? n : document.createTextNode(String(n))));
  /* a hover tip with a link has to stay open while the pointer moves onto it: its own popup, placed once above the label */
  let morePop = null, moreAt = null, moreT = 0;
  function hideMore() { clearTimeout(moreT); if (morePop) morePop.hidden = true; moreAt = null; }
  function hideMoreSoon() { clearTimeout(moreT); moreT = setTimeout(hideMore, 200); }
  function showMore(el, nodes) {
    clearTimeout(moreT); tip.hide();
    if (!morePop) {
      morePop = h("div", { class: "tip help-pop k-tip-more", role: "tooltip", onpointerenter: () => clearTimeout(moreT), onpointerleave: hideMoreSoon });
      document.body.append(morePop);
      addEventListener("scroll", (e) => { if (e.target !== morePop) hideMore(); }, { passive: true, capture: true });
      document.addEventListener("pointerdown", (e) => { if (moreAt && !moreAt.contains(e.target) && !morePop.contains(e.target)) hideMore(); }, true);
      document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideMore(); });
    }
    moreAt = el;
    morePop.replaceChildren(...flat(nodes)); morePop.hidden = false;
    const a = el.getBoundingClientRect(), b = morePop.getBoundingClientRect();
    const left = clamp(a.left + (a.width - b.width) / 2, 10, innerWidth - b.width - 10);
    const above = a.top - b.height - 4;
    morePop.style.left = `${left}px`; morePop.style.top = `${clamp(above >= 10 ? above : a.bottom + 4, 10, innerHeight - b.height - 10)}px`;
  }
  function tipOn(el, c0, { more: more0 } = {}) {
    const { c, more } = moreOf(c0, more0);
    if (!el.hasAttribute("tabindex") && !/^(A|BUTTON|INPUT|SELECT|TEXTAREA)$/.test(el.tagName)) el.tabIndex = 0;
    el.classList.add("k-tipped");
    const txt = typeof c === "string" ? c : c && c.body ? [c.title, c.body].filter(Boolean).join(": ") : "";
    if (txt) el.setAttribute("aria-description", txt);
    if (!more) {
      hover(el, () => content(c));
      el.addEventListener("keydown", (e) => { if (e.key === "Escape") tip.hide(); });
      return el;
    }
    const show = () => { if (moreAt !== el) showMore(el, withMore(c, more)); else clearTimeout(moreT); };
    el.addEventListener("pointerenter", show);
    el.addEventListener("pointerleave", () => { if (moreAt === el) hideMoreSoon(); });
    el.addEventListener("focus", show);
    el.addEventListener("blur", (e) => { if (moreAt === el && !(morePop && morePop.contains(e.relatedTarget))) hideMoreSoon(); });
    el.addEventListener("keydown", (e) => { if (e.key === "Escape") hideMore(); });
    return el;
  }
  function help(c0, { label = "What this means", more: more0 } = {}) {
    const { c, more } = moreOf(c0, more0);
    const text = typeof c === "string" ? c : [c.title, c.body].filter(Boolean).join(". ");
    return UI.info(text, { label, className: "k-help", render: () => withMore(c, more) });
  }
  const label = (text, c, o) => h("span", { class: "k-label" }, text, c ? help(c, o) : null);
  function details({ title, sub, body }, text = "How it works") {
    return h("button", { type: "button", class: "k-more", onclick: () => UI.drawer({ title, sub, body }) },
      h("span", null, text), html('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>'));
  }

  /* ================================================================== chips, deltas, numbers */
  const CHIP = { good: ["pos", icons.check], bad: ["neg", icons.down], attention: ["signal", icons.warn], neutral: ["hold", null], line: ["line", null] };
  function chip(text, kind = "neutral", { icon } = {}) {
    const [cls, ico] = CHIP[kind] || CHIP.neutral;
    const i = icon === false ? null : icon || ico;
    return h("span", { class: ["pill", cls, "k-chip"] }, i ? html(i) : null, text);
  }
  function delta(change, good = "up", { title = "vs the same number of days before" } = {}) {
    if (!ok(change)) return h("span", { class: "delta" });
    const c = +change;
    const dir = c === 0 || good === "none" ? "" : (c > 0) === (good === "up") ? "up" : "down";
    return h("span", { class: ["delta", dir, c < 0 ? "fall" : "rise"], title, "aria-label": `${fmt.delta(c)} ${title}` }, fmt.delta(c) || "0%");
  }
  const last = new Map();
  function countUp(el, to, f, { key } = {}) {
    const k = key || null, from = k && last.has(k) ? last.get(k) : null;
    if (k) last.set(k, to);
    if (from === null || from === to || lessMotion() || !ok(to)) { el.textContent = f(to); return; }
    const t0 = performance.now(), dur = 520, ease = (t) => 1 - Math.pow(1 - t, 3);
    const step = (now) => { const t = clamp((now - t0) / dur, 0, 1); el.textContent = f(from + (to - from) * ease(t)); if (t < 1) requestAnimationFrame(step); };
    requestAnimationFrame(step);
    setTimeout(() => { el.textContent = f(to); }, dur + 150);   // a background tab pauses rAF: always land on the value
  }

  /* ================================================================== metric customization engine */
  const GRIP = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="6" r="1.4"/><circle cx="15" cy="6" r="1.4"/><circle cx="9" cy="12" r="1.4"/><circle cx="15" cy="12" r="1.4"/><circle cx="9" cy="18" r="1.4"/><circle cx="15" cy="18" r="1.4"/></svg>';
  const SLIDERS_ICO = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg>';
  const METRIC_ID_RE = /^[a-z0-9][a-z0-9_-]{0,40}$/;

  function normMetricKey(raw) {
    const v = String(raw || "").trim().toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^[^a-z0-9]+/, "")
      .slice(0, 41)
      .replace(/[-_]+$/, "");
    return METRIC_ID_RE.test(v) ? v : "screen";
  }
  function slugMetricId(raw, idx = 0) {
    const v = String(raw || "").trim().toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^[^a-z0-9]+/, "")
      .slice(0, 41)
      .replace(/[-_]+$/, "");
    return METRIC_ID_RE.test(v) ? v : "m" + idx;
  }
  function savedMetrics(key) {
    const k = normMetricKey(key);
    const v = (prefs.get("metrics") || {})[k];
    return Array.isArray(v) && v.length ? v.slice() : null;
  }
  function saveMetrics(key, ids) {
    const k = normMetricKey(key);
    const next = [];
    for (const x of Array.isArray(ids) ? ids : []) {
      const v = String(x || "");
      if (METRIC_ID_RE.test(v) && !next.includes(v)) next.push(v);
    }
    const map = { ...(prefs.get("metrics") || {}) };
    if (next.length) map[k] = next;
    else delete map[k];
    prefs.set({ metrics: map });
    return next;
  }

  /* ================================================================== takeaway */
  const VERDICT = { good: "On track", bad: "Below break-even", attention: "Needs you", neutral: "Steady" };
  /** plain text of a say (string | Node | array of both): the old sentence now lives only in the status (i) tooltip */
  const textOf = (x) => (x === null || x === undefined || x === false ? "" : Array.isArray(x) ? x.map(textOf).join("")
    : x instanceof Node ? x.textContent : String(x)).replace(/\s+/g, " ").trim();
  /** plain label text without embedded (i) help trigger glyphs */
  function labelTextOf(x) {
    if (x === null || x === undefined || x === false) return "";
    if (Array.isArray(x)) return x.map(labelTextOf).join(" ").replace(/\s+/g, " ").trim();
    if (x instanceof Element) {
      if (x.matches(".k-help, .info")) return "";
      let out = "";
      for (const ch of x.childNodes) {
        if (ch.nodeType === 3) out += ch.textContent;
        else if (ch.nodeType === 1 && !ch.matches(".k-help, .info")) out += labelTextOf(ch);
      }
      return out.replace(/\s+/g, " ").trim();
    }
    return textOf(x);
  }
  const cleanNote = (v) => textOf(v).replace(/\s*\[\[[^\]]+\]\]/g, "").trim();
  /** a money number the server took out for this person (UI.moneyHidden): a quiet "Hidden by the owner", not a dash */
  const MONEY_WORDS = /profit|\bcosts?\b(?! per)|margin|break-?even|\bb\/e\b|\bgp\b|poas|cogs|hedge|\bgold\b|\bsilver\b|at stake/i;
  function hid(el, label, num, value) {
    if (!(UI.moneyHidden && !ok(num) && (value === undefined || value === null || value === "—") && MONEY_WORDS.test(textOf(label)))) return false;
    el.classList.add("k-hid"); el.textContent = "Hidden by the owner"; el.title = "The owner keeps costs and profit private.";
    return true;
  }
  function metricPreview(spec) {
    if (!spec) return "";
    if (UI.moneyHidden && !ok(spec.num) && (spec.value === undefined || spec.value === null || spec.value === "—") && MONEY_WORDS.test(labelTextOf(spec.label))) {
      return "Hidden";
    }
    if (ok(spec.num) && typeof spec.fmt === "function") {
      try { return String(spec.fmt(+spec.num)); } catch (e) { /* fall through */ }
    }
    if (spec.value !== undefined && spec.value !== null) {
      const t = textOf(spec.value);
      if (t) return t;
    }
    return "";
  }
  function resolveMetricCatalog(items, { fallbackPrefix = "m" } = {}) {
    const used = new Set();
    const out = [];
    for (let idx = 0; idx < (items || []).length; idx++) {
      const item = items[idx];
      if (!item) continue;
      let spec = null;
      if (typeof item.make === "function") {
        try { spec = item.make() || null; } catch (e) { spec = null; }
      } else {
        spec = item;
      }
      const labelTxt = labelTextOf(spec && spec.label);
      const rawId = item.id || (spec && spec.id) || item.name || labelTxt;
      let cid = slugMetricId(rawId, idx);
      if (used.has(cid)) {
        const suf = "-" + idx;
        cid = slugMetricId(cid.slice(0, Math.max(1, 41 - suf.length)) + suf, idx);
        if (used.has(cid)) cid = slugMetricId(fallbackPrefix + idx + "-" + used.size, idx);
      }
      used.add(cid);
      const name = textOf(item.name) || labelTxt || cid;
      const helpBody = spec && spec.help ? (typeof spec.help === "object" ? spec.help.body : spec.help)
        : (spec && spec.label instanceof Element ? (spec.label.querySelector(".k-help, .info")?.getAttribute("aria-description") || "") : "");
      const note = item.note !== undefined ? cleanNote(item.note) : cleanNote(helpBody || (spec && spec.sub) || "");
      const available = item.available !== undefined ? Boolean(item.available) : Boolean(spec);
      const preview = item.preview !== undefined ? textOf(item.preview) : (available ? metricPreview(spec) : "");
      out.push({ id: cid, name, note, group: item.group ? String(item.group) : null, preview, available, spec: available ? spec : null });
    }
    return out;
  }

  /** Direct inline HTML5 drag-and-drop reordering for rendered metric tiles (.k-tn or .k-kpi). */
  const metricDragState = new WeakMap();
  function wireMetricDrag(container, itemSelector, idAttr, getIds, setIds) {
    if (!container) return;
    const attr = String(idAttr || "data-metric").startsWith("data-") ? String(idAttr) : "data-" + String(idAttr);
    let st = metricDragState.get(container);
    if (!st) {
      st = { itemSelector, attr, getIds, setIds, dragId: null, dropTarget: null, dropAfter: false, dropTile: null, downInteractive: false };
      metricDragState.set(container, st);

      const clearMarks = () => {
        for (const el of container.querySelectorAll(".k-mdrag, .k-mdrop-l, .k-mdrop-r")) {
          el.classList.remove("k-mdrag", "k-mdrop-l", "k-mdrop-r");
        }
        st.dropTile = null;
        st.dropTarget = null;
      };

      container.addEventListener("pointerdown", (e) => {
        const tile = e.target && e.target.closest ? e.target.closest(st.itemSelector) : null;
        if (!tile || !container.contains(tile)) { st.downInteractive = false; return; }
        const inter = e.target.closest("button, a, input, select, textarea, .k-help, .info");
        st.downInteractive = Boolean(inter && inter !== tile);
      });
      container.addEventListener("pointerup", () => { st.downInteractive = false; });

      container.addEventListener("dragstart", (e) => {
        const tile = e.target && e.target.closest ? e.target.closest(st.itemSelector) : null;
        if (!tile || !container.contains(tile) || !tile.draggable) return;
        const inter = e.target && e.target.closest ? e.target.closest("button, a, input, select, textarea, .k-help, .info") : null;
        if (st.downInteractive || (inter && inter !== tile)) {
          e.preventDefault();
          return;
        }
        const id = tile.getAttribute(st.attr);
        if (!id) return;
        st.dragId = id;
        tile.classList.add("k-mdrag");
        if (e.dataTransfer) {
          e.dataTransfer.effectAllowed = "move";
          try { e.dataTransfer.setData("text/plain", id); } catch (x) { /* old browsers */ }
        }
      });

      container.addEventListener("dragover", (e) => {
        if (!st.dragId) return;
        const tile = e.target && e.target.closest ? e.target.closest(st.itemSelector) : null;
        if (!tile || !container.contains(tile)) return;
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
        const tid = tile.getAttribute(st.attr);
        if (st.dropTile && st.dropTile !== tile) {
          st.dropTile.classList.remove("k-mdrop-l", "k-mdrop-r");
        }
        if (!tid || tid === st.dragId) {
          tile.classList.remove("k-mdrop-l", "k-mdrop-r");
          st.dropTile = null;
          st.dropTarget = null;
          return;
        }
        const r = tile.getBoundingClientRect();
        const after = e.clientX >= r.left + r.width / 2;
        tile.classList.toggle("k-mdrop-r", after);
        tile.classList.toggle("k-mdrop-l", !after);
        st.dropTile = tile;
        st.dropTarget = tid;
        st.dropAfter = after;
      });

      container.addEventListener("dragleave", (e) => {
        if (!st.dragId) return;
        if (!e.relatedTarget || !container.contains(e.relatedTarget)) {
          if (st.dropTile) st.dropTile.classList.remove("k-mdrop-l", "k-mdrop-r");
          st.dropTile = null;
          st.dropTarget = null;
        }
      });

      container.addEventListener("drop", (e) => {
        if (!st.dragId) return;
        e.preventDefault();
        const dragId = st.dragId;
        const tile = e.target && e.target.closest ? e.target.closest(st.itemSelector) : null;
        const tid = st.dropTarget || (tile && container.contains(tile) ? tile.getAttribute(st.attr) : null);
        const after = st.dropAfter;
        clearMarks();
        st.dragId = null;
        st.downInteractive = false;
        if (!tid || tid === dragId) return;
        const orig = (st.getIds && st.getIds()) || [];
        const cur = orig.slice();
        const fromIdx = cur.indexOf(dragId);
        if (fromIdx < 0 || cur.indexOf(tid) < 0) return;
        cur.splice(fromIdx, 1);
        const toIdx = cur.indexOf(tid);
        if (toIdx < 0) return;
        cur.splice(toIdx + (after ? 1 : 0), 0, dragId);
        if (cur.length === orig.length && cur.every((v, i) => v === orig[i])) return;
        if (st.setIds) st.setIds(cur);
      });

      container.addEventListener("dragend", () => {
        clearMarks();
        st.dragId = null;
        st.downInteractive = false;
      });
    } else {
      st.itemSelector = itemSelector;
      st.attr = attr;
      st.getIds = getIds;
      st.setIds = setIds;
    }

    const tiles = [...container.querySelectorAll(itemSelector)].filter((t) => t.getAttribute(attr));
    const enable = tiles.length >= 2;
    for (const tile of tiles) {
      tile.draggable = enable;
      tile.classList.toggle("k-mdraggable", enable);
      const existingGrip = tile.querySelector(":scope > .k-mgrip");
      if (enable) {
        if (!existingGrip) {
          tile.append(h("span", { class: "k-mgrip", html: GRIP, title: "Drag to reorder", "aria-hidden": "true" }));
        }
      } else if (existingGrip) {
        existingGrip.remove();
      }
    }
  }

  /** Universal drag-and-drop + add/remove metric editor drawer. */
  function openMetricEditor({ key, title = "Edit metrics", sub, catalog = [], defaults, max = 10, onChange } = {}) {
    const mKey = normMetricKey(key || "screen");
    const items = (Array.isArray(catalog) ? catalog : []).filter(Boolean).map((m, idx) => ({
      id: slugMetricId(m.id || m.name, idx),
      name: textOf(m.name) || String(m.id || "Metric"),
      note: cleanNote(m.note || ""),
      group: m.group ? String(m.group) : null,
      preview: m.preview !== undefined && m.preview !== null ? textOf(m.preview) : "",
      available: m.available !== false,
    }));
    const byId = new Map(items.map((m) => [m.id, m]));
    const cap = Math.max(1, Math.min(20, Number(max) || 10));
    const defIds = (Array.isArray(defaults) && defaults.length
      ? defaults.map((d) => String(d)).filter((id) => byId.has(id))
      : items.filter((m) => m.available).map((m) => m.id)
    ).slice(0, cap);
    if (!defIds.length && items.length) defIds.push(...items.slice(0, cap).map((m) => m.id));

    const saved = savedMetrics(mKey);
    let ids = (saved ? saved.filter((id) => byId.has(id)).slice(0, cap) : defIds.slice());
    if (!ids.length) ids = defIds.slice();
    let query = "";
    let closeDrawer = null;

    const shownHint = h("div", { class: "k-mhint" });
    const activeList = h("ol", { class: "k-melist" });
    const addHint = h("div", { class: "k-mhint" });
    const searchInput = h("input", {
      type: "search",
      class: "field sm k-msearch",
      placeholder: "Filter metrics (e.g. CPA, CTR, ROAS, AOV)…",
      "aria-label": "Filter metrics",
    });
    const searchWrap = h("div", { class: "k-msearch-w" }, searchInput);
    const addList = h("ul", { class: "k-melist" });
    const addSection = h("div", { class: "k-msec" }, addHint, searchWrap, addList);

    const commit = (next, focusSel) => {
      const clean = [];
      for (const id of next) {
        if (byId.has(id) && !clean.includes(id) && clean.length < cap) clean.push(id);
      }
      if (!clean.length) return;
      ids = clean;
      saveMetrics(mKey, ids);
      if (typeof onChange === "function") onChange(ids.slice());
      draw();
      if (focusSel) activeList.querySelector(focusSel)?.focus();
    };

    const move = (i, j) => {
      if (j < 0 || j >= ids.length || i === j) return;
      const o = ids.slice();
      [o[i], o[j]] = [o[j], o[i]];
      const movedId = o[j];
      commit(o, `li[data-mid="${movedId}"] .k-mmv button[data-d="${j < i ? -1 : 1}"]`);
    };

    // HTML5 drag-and-drop inside the active metrics list
    let dragId = null, dropTarget = null, dropAfter = false, overLi = null, downInteractive = false;
    const clearOver = () => {
      if (overLi) overLi.classList.remove("k-mover-top", "k-mover-bot");
      overLi = null;
      dropTarget = null;
    };
    activeList.addEventListener("pointerdown", (e) => {
      downInteractive = Boolean(e.target && e.target.closest && e.target.closest("button, a, input, select, textarea"));
    });
    activeList.addEventListener("pointerup", () => { downInteractive = false; });
    activeList.addEventListener("dragstart", (e) => {
      const li = e.target && e.target.closest ? e.target.closest("li.k-mrow[data-mid]") : null;
      if (!li || downInteractive || (e.target && e.target.closest && e.target.closest("button, a, input"))) {
        e.preventDefault();
        return;
      }
      dragId = li.dataset.mid;
      li.classList.add("k-mdrag");
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        try { e.dataTransfer.setData("text/plain", dragId); } catch (x) { /* old browsers */ }
      }
    });
    activeList.addEventListener("dragover", (e) => {
      if (!dragId) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
      const li = e.target && e.target.closest ? e.target.closest("li.k-mrow[data-mid]") : null;
      if (!li || !activeList.contains(li) || li.dataset.mid === dragId) {
        clearOver();
        return;
      }
      if (overLi && overLi !== li) overLi.classList.remove("k-mover-top", "k-mover-bot");
      const r = li.getBoundingClientRect();
      const after = e.clientY >= r.top + r.height / 2;
      li.classList.toggle("k-mover-bot", after);
      li.classList.toggle("k-mover-top", !after);
      overLi = li;
      dropTarget = li.dataset.mid;
      dropAfter = after;
    });
    activeList.addEventListener("dragleave", (e) => {
      if (!dragId) return;
      if (!e.relatedTarget || !activeList.contains(e.relatedTarget)) clearOver();
    });
    activeList.addEventListener("drop", (e) => {
      if (!dragId) return;
      e.preventDefault();
      const src = dragId;
      const li = e.target && e.target.closest ? e.target.closest("li.k-mrow[data-mid]") : null;
      const tgt = dropTarget || (li ? li.dataset.mid : null);
      const after = dropAfter;
      clearOver();
      for (const el of activeList.querySelectorAll(".k-mdrag")) el.classList.remove("k-mdrag");
      dragId = null;
      downInteractive = false;
      if (!tgt || tgt === src) return;
      const o = ids.slice();
      const fromIdx = o.indexOf(src);
      if (fromIdx < 0 || o.indexOf(tgt) < 0) return;
      o.splice(fromIdx, 1);
      const toIdx = o.indexOf(tgt);
      o.splice(toIdx + (after ? 1 : 0), 0, src);
      if (o.every((v, i) => v === ids[i])) return;
      commit(o);
    });
    activeList.addEventListener("dragend", () => {
      clearOver();
      for (const el of activeList.querySelectorAll(".k-mdrag")) el.classList.remove("k-mdrag");
      dragId = null;
      downInteractive = false;
    });

    function previewBadge(m) {
      if (!m.available) return h("span", { class: "k-mprev is-na" }, "No data");
      if (m.preview) return h("span", { class: "k-mprev num" }, m.preview);
      return null;
    }

    function drawAddList() {
      const off = items.filter((m) => !ids.includes(m.id));
      addHint.replaceChildren(
        h("span", null, ids.length >= cap ? "Maximum reached. Remove one to add another." : "Add metrics"),
        h("span", { class: "k-mhint-r" }, `${off.length} available`)
      );
      searchWrap.hidden = off.length < 5 && !query;
      const q = query.trim().toLowerCase();
      const filtered = q
        ? off.filter((m) => `${m.name} ${m.note} ${m.group || ""} ${m.id}`.toLowerCase().includes(q))
        : off;

      if (!off.length) {
        addList.replaceChildren(h("li", { class: "k-mempty" }, "All metrics in this block are already shown."));
        return;
      }
      if (!filtered.length) {
        addList.replaceChildren(h("li", { class: "k-mempty" }, `No metrics matching “${query.trim()}”.`));
        return;
      }
      addList.replaceChildren(...filtered.map((m) => h("li", { class: ["k-mrow", !m.available && "is-off"] },
        h("span", { class: "k-minfo" },
          h("span", { class: "k-mtitle" }, h("b", null, m.name), m.group ? h("span", { class: "k-mgrp" }, m.group) : null),
          m.note ? h("small", null, m.note) : null),
        previewBadge(m),
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: ids.length >= cap || null,
          onclick: () => commit([...ids, m.id]),
        }, "+ Add"))));
    }

    function draw() {
      shownHint.replaceChildren(
        h("span", null, `Shown, in this order · ${ids.length} of ${cap}`),
        h("span", { class: "k-mhint-r" }, "Drag ⋮⋮ to reorder")
      );
      activeList.replaceChildren(...ids.map((id, i) => {
        const m = byId.get(id);
        if (!m) return null;
        return h("li", { class: "k-mrow on", draggable: true, dataset: { mid: id } },
          h("span", { class: "k-mgrip-row", html: GRIP, title: "Drag to reorder", "aria-hidden": "true" }),
          h("span", { class: "k-minfo" },
            h("span", { class: "k-mtitle" }, h("b", null, m.name), m.group ? h("span", { class: "k-mgrp" }, m.group) : null),
            m.note ? h("small", null, m.note) : null),
          previewBadge(m),
          h("span", { class: "k-mmv" },
            h("button", { type: "button", class: "icon-btn", dataset: { d: "-1" }, "aria-label": `Move ${m.name} up`, title: "Move up", disabled: i === 0 || null, onclick: () => move(i, i - 1) }, "↑"),
            h("button", { type: "button", class: "icon-btn", dataset: { d: "1" }, "aria-label": `Move ${m.name} down`, title: "Move down", disabled: i === ids.length - 1 || null, onclick: () => move(i, i + 1) }, "↓"),
            h("button", { type: "button", class: "btn text sm", disabled: ids.length <= 1 || null, onclick: () => commit(ids.filter((y) => y !== id)) }, "Remove")));
      }).filter(Boolean));
      drawAddList();
    }

    searchInput.addEventListener("input", () => {
      query = searchInput.value;
      drawAddList();
    });

    const foot = h("div", { class: "k-mfoot" },
      h("button", { type: "button", class: "btn text sm", onclick: () => { query = ""; searchInput.value = ""; commit(defIds.slice()); } }, "Reset to default"),
      h("button", { type: "button", class: "btn line sm", onclick: () => closeDrawer && closeDrawer() }, "Done"));

    const wrap = h("div", { class: "k-medit" },
      h("div", { class: "k-msec" }, shownHint, activeList),
      addSection,
      foot);

    closeDrawer = UI.drawer({
      title,
      sub: sub || "Drag to rearrange, or add & remove metrics. Saved automatically for you.",
      width: 460,
      body: (el) => { el.append(wrap); draw(); },
    });
    return closeDrawer;
  }

  /** one headline metric: label (i), big number, ▲▼ delta, a short sub line, an optional sparkline */
  function metric(n) {
    const v = h("b", { class: "num" });
    if (hid(v, n.label, n.num, n.value)) { /* shown as hidden */ }
    else if (ok(n.num) && n.fmt) countUp(v, +n.num, n.fmt, { key: n.id ? "tk-" + n.id : null });
    else if (n.value instanceof Node) v.replaceChildren(n.value);
    else if (n.loading) v.replaceChildren(h("span", { class: "k-kpi-line", "aria-label": "Loading metric" }));
    else v.textContent = n.value ?? "—";
    const sp = n.spark && n.spark.filter(ok).length > 1
      ? html(UI.charts.spark(n.spark, { labels: n.labels, fmt: n.sparkFmt || n.fmt || fmt.num, w: 132, h: 26, color: "var(--accent)" })) : null;
    return h("div", { class: "k-tn", dataset: n.id ? { metric: n.id } : null },
      h("span", { class: "k-tl" }, n.label, n.help ? help(n.help) : null), v,
      ok(n.delta) || n.sub ? h("span", { class: "k-tm" }, ok(n.delta) ? delta(n.delta, n.good || "up", n.deltaTitle ? { title: n.deltaTitle } : undefined) : null, n.sub ? h("small", null, n.sub) : null) : null,
      sp);
  }
  /** K.takeaway: the screen's metric header. Optional plain-English `headline` strip sits above 3-6+ headline metrics +
      one short status label with an (i). Supports direct drag-and-drop reordering and Edit metrics drawer on every screen.
      Backward compatible: `say` stays inside the status (i) tooltip. */
  function takeaway({ headline, say, verdict = "neutral", chip: word0, status, numbers = [], action, more, notes = [], id, tools = [], max = 5, metricsKey, catalog, defaults, editable = true, editLabel, loading = false } = {}) {
    const hashScreen = String(location.hash || "#today").replace(/^#/, "").split(/[/?]/)[0] || "screen";
    const mKey = normMetricKey(metricsKey || id || ("tk-" + hashScreen));
    const hasCatalog = Array.isArray(catalog) && catalog.length > 0;
    const rawNums = Array.isArray(numbers) ? numbers.filter(Boolean) : [];
    const itemsCatalog = hasCatalog ? resolveMetricCatalog(catalog) : resolveMetricCatalog(rawNums);
    const byId = new Map(itemsCatalog.map((c) => [c.id, c]));
    const maxCap = Math.max(max, hasCatalog ? 10 : Math.min(10, rawNums.length || 5));

    let defaultIds;
    if (Array.isArray(defaults) && defaults.length) {
      defaultIds = defaults.map((d) => (byId.has(String(d)) ? String(d) : slugMetricId(d))).filter((cid) => byId.has(cid)).slice(0, maxCap);
    } else if (hasCatalog) {
      const avail = itemsCatalog.filter((c) => c.available).map((c) => c.id);
      defaultIds = (avail.length ? avail : itemsCatalog.map((c) => c.id)).slice(0, max);
    } else {
      defaultIds = itemsCatalog.slice(0, max).map((c) => c.id);
    }
    if (!defaultIds.length && itemsCatalog.length) defaultIds = itemsCatalog.slice(0, max).map((c) => c.id);

    const canEdit = editable !== false && itemsCatalog.length >= 2;
    const toolList = (Array.isArray(tools) ? tools : [tools]).filter(Boolean);
    const hasCustomEdit = toolList.some((t) => t instanceof Element && (t.matches(".k-medit-btn, .td-edm") || Boolean(t.querySelector(".k-medit-btn, .td-edm"))));

    const label = status || word0 || VERDICT[verdict] || VERDICT.neutral;
    const noteText = notes.slice(0, 3).map((n) => (typeof n === "string" ? n : n && n.text)).filter(Boolean);
    const why = [textOf(say), ...noteText].filter(Boolean);
    const st = h("span", { class: ["k-status", "k-" + verdict], role: "status" }, h("i", { "aria-hidden": "true" }), label,
      why.length ? help({ title: label, body: why.join(" · ") }, { label }) : null);
    const act = action ? (action.href
      ? h("a", { class: "btn line sm k-ta", href: action.href }, action.label, html(icons.arrow))
      : h("button", { type: "button", class: "btn line sm k-ta", onclick: action.onClick }, action.label, html(icons.arrow))) : null;
    let hdNode = null;
    if (headline) {
      const hd = typeof headline === "string" ? { text: headline } : headline;
      const hdText = hd && hd.text ? hd.text : "";
      const hdAct = hd && hd.action ? (hd.action.href
        ? h("a", { class: "k-hd-act", href: hd.action.href }, hd.action.label, html(icons.arrow))
        : h("button", { type: "button", class: "k-hd-act", onclick: hd.action.onClick }, hd.action.label, html(icons.arrow))) : null;
      if (hdText) {
        hdNode = h("div", { class: ["k-headline", "k-" + (hd.verdict || verdict)] },
          h("i", { class: "k-hd-dot", "aria-hidden": "true" }),
          h("p", { class: "k-hd-text" }, hdText),
          hdAct);
      }
    }

    const numsWrap = h("div", { class: "k-tnums", style: { "--n": Math.max(1, defaultIds.length) } });
    const getIds = () => {
      if (!canEdit) return defaultIds.slice();
      const sv = savedMetrics(mKey);
      const valid = sv ? sv.filter((cid) => byId.has(cid)).slice(0, maxCap) : [];
      return valid.length ? valid : defaultIds.slice();
    };

    const editBtn = canEdit && !hasCustomEdit
      ? h("button", {
        type: "button",
        class: "btn line sm k-medit-btn",
        onclick: () => openMetricEditor({
          key: mKey,
          title: editLabel || "Edit metrics",
          catalog: itemsCatalog.map((c) => ({ id: c.id, name: c.name, note: c.note, group: c.group, preview: c.preview, available: c.available })),
          defaults: defaultIds,
          max: maxCap,
          onChange: () => renderNums(),
        }),
      }, html(SLIDERS_ICO), h("span", null, editLabel || "Edit metrics"))
      : null;

    const loadLine = h("div", { class: ["k-load-line", (loading || (UI.getSyncState && UI.getSyncState().running)) && "is-on"], "aria-hidden": "true" });
    const sec = h("section", { class: ["k-take", "k-" + verdict, hdNode && "has-hd", "k-in"], "aria-label": "Headline metrics", dataset: id ? { card: id } : null },
      loadLine,
      hdNode,
      numsWrap,
      // 10 Dec (owner): no caveat lines on the page. Notes live only in the status label's (i), with say.
      h("div", { class: "k-tside" }, st,
        act || more || toolList.length || editBtn
          ? h("div", { class: "k-tact" }, act, more ? details(more, more.label || "How it's worked out") : null, ...toolList, editBtn)
          : null));

    const onSyncLine = () => {
      if (!sec.isConnected) { removeEventListener("aib:sync-state", onSyncLine); return; }
      const s = UI.getSyncState ? UI.getSyncState() : null;
      loadLine.classList.toggle("is-on", Boolean(loading || (s && s.running)));
    };
    addEventListener("aib:sync-state", onSyncLine);

    function renderNums() {
      const chosenIds = getIds();
      let rendered = chosenIds.map((cid) => {
        const c = byId.get(cid);
        if (!c || !c.available || !c.spec) return null;
        const tile = metric(c.spec);
        tile.dataset.metric = cid;
        return tile;
      }).filter(Boolean);
      if (!rendered.length && itemsCatalog.length) {
        const fb = defaultIds.length ? defaultIds : itemsCatalog.map((c) => c.id);
        rendered = fb.map((cid) => {
          const c = byId.get(cid);
          if (!c || !c.available || !c.spec) return null;
          const tile = metric(c.spec);
          tile.dataset.metric = cid;
          return tile;
        }).filter(Boolean);
      }
      numsWrap.style.setProperty("--n", String(Math.max(1, rendered.length)));
      sec.classList.toggle("k-tmany", rendered.length > 6);
      numsWrap.replaceChildren(...rendered);
      if (canEdit) {
        wireMetricDrag(numsWrap, ".k-tn", "data-metric", getIds, (next) => {
          saveMetrics(mKey, next);
          renderNums();
        });
      }
    }
    renderNums();
    return sec;
  }
  /** K.pageInfo(text | {title, body}): the (i) beside the page title explains the screen (replaces the screen's `about`) */
  function pageInfo(c) {
    const slot = document.getElementById("screen-info");
    if (slot) slot.replaceChildren(help(c, { label: "About this screen" }));
    return slot;
  }

  /* ================================================================== KPI tiles and stats */
  function kpi({ id, label: lab, help: hp, value, num, fmt: f, delta: d, good = "up", spark, labels, sparkFmt, sub, tone, onClick, hero } = {}) {
    const v = h("b", { class: "kpi-v num" });
    if (hid(v, lab, num, value)) { /* shown as hidden */ }
    else if (ok(num) && f) countUp(v, +num, f, { key: id ? "kpi-" + id : null }); else v.textContent = value ?? "—";
    const sp = spark && spark.filter(ok).length > 1
      ? html(UI.charts.spark(spark, { labels, fmt: sparkFmt || f || fmt.num, color: "var(--accent)", w: hero ? 240 : 160, h: hero ? 40 : 30 }))
      : null;
    // tone is accepted for old callers but no longer colours the number: the delta's arrow carries good or bad
    const el = h(onClick ? "button" : "article", { type: onClick ? "button" : null, class: ["kpi", "k-kpi", hero && "hero"], dataset: id ? { kpi: id } : null, onclick: onClick || null },
      h("span", { class: "kpi-l" }, lab, hp ? help(hp) : null), v,
      ok(d) ? delta(d, good) : h("span"),
      sub ? h("small", { class: "kpi-s" }, sub) : null, sp);
    return el;
  }
  const kpis = (tiles, { cols } = {}) => h("div", { class: "k-kpis", style: cols ? { "--cols": cols } : null }, tiles.filter(Boolean));
  /** K.metricStrip: customizable, drag-and-drop reorderable KPI strip for card-level metric blocks. */
  function metricStrip({ key, title = "Edit metrics", sub, catalog = [], defaults, max = 10, cols, editable = true, onChange } = {}) {
    const mKey = normMetricKey(key || "strip");
    const itemsCatalog = resolveMetricCatalog(catalog);
    const byId = new Map(itemsCatalog.map((c) => [c.id, c]));
    const cap = Math.max(1, Math.min(20, Number(max) || 10));
    let defIds = (Array.isArray(defaults) && defaults.length
      ? defaults.map((d) => String(d)).filter((cid) => byId.has(cid))
      : itemsCatalog.filter((c) => c.available).map((c) => c.id)
    ).slice(0, cap);
    if (!defIds.length && itemsCatalog.length) defIds = itemsCatalog.slice(0, cap).map((c) => c.id);

    const canEdit = editable !== false && itemsCatalog.length >= 2;
    const el = h("div", { class: "k-kpis" });
    const getIds = () => {
      if (!canEdit) return defIds.slice();
      const sv = savedMetrics(mKey);
      const valid = sv ? sv.filter((cid) => byId.has(cid)).slice(0, cap) : [];
      return valid.length ? valid : defIds.slice();
    };

    function redraw() {
      const chosenIds = getIds();
      let shown = chosenIds.map((cid) => {
        const c = byId.get(cid);
        if (!c || !c.available || !c.spec) return null;
        const tile = kpi(c.spec);
        tile.dataset.kpi = cid;
        return tile;
      }).filter(Boolean);
      if (!shown.length && itemsCatalog.length) {
        shown = defIds.map((cid) => {
          const c = byId.get(cid);
          if (!c || !c.available || !c.spec) return null;
          const tile = kpi(c.spec);
          tile.dataset.kpi = cid;
          return tile;
        }).filter(Boolean);
      }
      const maxCols = cols || 5;
      el.style.setProperty("--cols", String(Math.min(Math.max(1, shown.length), maxCols)));
      el.classList.toggle("k-kpis-wrap", shown.length > maxCols);
      el.replaceChildren(...shown);
      if (canEdit) {
        wireMetricDrag(el, ".k-kpi", "data-kpi", getIds, (next) => {
          saveMetrics(mKey, next);
          redraw();
          if (typeof onChange === "function") onChange(next);
        });
      }
    }

    const openEdit = () => openMetricEditor({
      key: mKey,
      title,
      sub,
      catalog: itemsCatalog.map((c) => ({ id: c.id, name: c.name, note: c.note, group: c.group, preview: c.preview, available: c.available })),
      defaults: defIds,
      max: cap,
      onChange: (next) => {
        redraw();
        if (typeof onChange === "function") onChange(next);
      },
    });

    const editBtn = h("button", {
      type: "button",
      class: "btn line sm k-medit-btn",
      hidden: !canEdit || null,
      onclick: openEdit,
    }, html(SLIDERS_ICO), h("span", null, "Edit metrics"));

    redraw();
    return { el, editBtn, openEdit, redraw };
  }
  const stats = (rows) => h("dl", { class: "k-stats" }, rows.filter(Boolean).map((r) => {
    const dd = h("dd", { class: ["num", r.tone === "pos" && "pos-t", r.tone === "neg" && "neg-t"] }, r.value);
    hid(dd, r.label, null, r.value);
    return h("div", null, h("dt", null, r.label, r.help ? help(r.help) : null), dd, r.sub ? h("small", null, r.sub) : null);
  }));

  function seg(options, value, onChange, opts = {}) { const box = h("div", { class: "k-seg" }); const r = UI.charts.segmented(box, options, value, onChange, opts); return { ...r, el: box }; }

  /** views(options, value, onChange, opts): a screen's own views (Runs / Overview / History) as the last level of the
   *  path in the title ("Meta Ads / Account Insights / Creatives ▾") and as links under the current tab in the sidebar,
   *  so a screen never stacks its own tab row under the navigation. Same {set, get, el} as seg(); el is an empty
   *  marker. On a screen with no path title it falls back to seg(). PRD 26. */
  function views(options, value, onChange, opts = {}) {
    const title = document.getElementById("screen-title");
    const list = (options || []).filter(Boolean);
    if (!title || !title.classList.contains("crumb-path") || list.length < 2) return seg(list, value, onChange, opts);
    let cur = value;
    for (const n of title.querySelectorAll(".crumb-views")) n.remove();
    const sel = h("select", { class: "crumb-sel", "aria-label": opts.label || "View" },
      list.map((o) => h("option", { value: String(o.value), selected: o.value === cur || null, disabled: o.disabled || null }, o.label)));
    const pick = (v) => { const o = list.find((x) => String(x.value) === String(v)); if (!o || o.disabled) return; const prev = cur; set(o.value); if (prev !== o.value || o.always) onChange && onChange(o.value, prev); };
    sel.addEventListener("change", () => pick(sel.value));
    title.append(h("span", { class: "crumb-views" }, h("span", { class: "crumb-sep", "aria-hidden": "true" }, "›"), sel));
    // the sidebar: the views under the current tab's link
    for (const n of document.querySelectorAll("#rail .rail-tree-views")) n.remove();
    const here = document.querySelector('#rail .rail-tree a[aria-current="page"]');
    let btns = [];
    if (here) {
      btns = list.map((o) => h("button", { type: "button", class: "rail-leaf view", "aria-current": o.value === cur ? "true" : null, disabled: o.disabled || null,
        onclick: () => pick(o.value) }, h("span", { class: "lbl" }, o.label)));
      here.after(h("div", { class: "rail-tree-views", role: "group", "aria-label": opts.label || "Views" }, btns));
    }
    function set(v) {
      cur = v; sel.value = String(v);
      btns.forEach((b, i) => (list[i].value === v ? b.setAttribute("aria-current", "true") : b.removeAttribute("aria-current")));
    }
    return { set, get: () => cur, el: h("span", { class: "k-views-mark", hidden: true }) };
  }

  /* ================================================================== empty states and loading */
  const ART = {
    chart: '<path d="M10 52h52"/><path d="M16 44l10-12 9 7 13-18 10 9"/><circle cx="58" cy="30" r="3"/>',
    inbox: '<path d="M10 38l8-22h36l8 22v14H10z"/><path d="M10 38h14l4 6h16l4-6h14"/>',
    plug: '<path d="M26 14v12M46 14v12M20 26h32v8a16 16 0 0 1-32 0z"/><path d="M36 50v10"/>',
    calm: '<circle cx="36" cy="36" r="22"/><path d="M27 34c2-2 4-2 6 0M39 34c2-2 4-2 6 0M28 44c5 4 11 4 16 0"/>',
    search: '<circle cx="31" cy="31" r="15"/><path d="M42 42l14 14"/><path d="M25 31h12"/>',
    box: '<path d="M12 24l24-10 24 10v26L36 60 12 50z"/><path d="M12 24l24 10 24-10M36 34v26"/>',
    truck: '<path d="M8 20h34v26H8zM42 30h12l8 9v7H42z"/><circle cx="20" cy="50" r="5"/><circle cx="52" cy="50" r="5"/>',
  };
  function emptyState(el, { art = "chart", title, hint, action } = {}) {
    const btn = action ? (action.href ? h("a", { class: "btn line sm", href: action.href }, action.label)
      : h("button", { type: "button", class: "btn line sm", onclick: action.onClick }, action.label)) : null;
    const node = h("div", { class: ["k-empty", "k-in"] },
      h("span", { class: "k-art", html: `<svg viewBox="0 0 72 72" aria-hidden="true">${ART[art] || ART.chart}</svg>` }),
      h("h3", null, title || "Nothing here yet"), hint ? h("p", null, hint) : null, btn);
    if (el) el.replaceChildren(node);
    return node;
  }
  function skeleton(el, kinds = "dashboard") {
    if (kinds !== "dashboard") return UI.skeleton(el, kinds);
    el.replaceChildren(h("div", { class: "sk-wrap k-skd", "aria-busy": "true", "aria-label": "Loading" },
      h("div", { class: "sk take" }), h("div", { class: "k-skt" }, [0, 1, 2, 3].map(() => h("div", { class: "sk tile" }))), h("div", { class: "sk big" })));
  }

  /* ================================================================== cards and the person's layout */
  const EXPAND_ICO = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 2h4v4M14 2l-5 5M6 14H2v-4M2 14l5-5"/></svg>';
  let fsCardClose = null;
  function expandCardNode(cardEl, bodyEl, title, sub) {
    if (fsCardClose) fsCardClose();
    if (UI.tip) UI.tip.hide();
    const placeholder = document.createComment("k-expanded-body");
    const parent = bodyEl.parentNode;
    if (!parent) return;
    parent.insertBefore(placeholder, bodyEl);
    const closeBtn = h("button", { type: "button", class: "btn line sm", onclick: () => close() }, "✕ Close");
    const host = h("div", { class: "k-fs-body" });
    const modal = h("div", { class: "k-fs-modal", role: "dialog", "aria-modal": "true", "aria-label": title || "Expanded view" },
      h("header", { class: "k-fs-head" },
        h("div", null, title ? h("h2", null, title) : null, sub ? h("p", { class: "muted" }, sub) : null),
        h("div", { class: "k-fs-acts" }, h("span", { class: "muted", style: { fontSize: "11.5px" } }, "Esc to close"), closeBtn)),
      host);
    const scrim = h("div", { class: "k-fs-scrim", onclick: (e) => { if (e.target === scrim) close(); } }, modal);
    host.append(bodyEl);
    document.body.append(scrim);
    const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    const onHash = () => close();
    document.addEventListener("keydown", onKey, true);
    addEventListener("hashchange", onHash);
    requestAnimationFrame(() => { if (UI.charts && UI.charts.redraw) UI.charts.redraw(); });
    function close() {
      if (!scrim.isConnected) return;
      document.removeEventListener("keydown", onKey, true);
      removeEventListener("hashchange", onHash);
      if (placeholder.parentNode) {
        placeholder.parentNode.insertBefore(bodyEl, placeholder);
        placeholder.remove();
      }
      scrim.remove();
      fsCardClose = null;
      requestAnimationFrame(() => { if (UI.charts && UI.charts.redraw) UI.charts.redraw(); });
    }
    fsCardClose = close;
  }

  function card({ id, title, help: hp, sub, tools, body, span, cls, hero, expand = true } = {}) {
    const b = h("div", { class: "k-body" });
    const expBtn = (title && expand !== false)
      ? h("button", { type: "button", class: "k-exp-btn", title: "Expand full screen", "aria-label": `Expand ${title} full screen`, onclick: () => expandCardNode(el, b, title, sub) }, html(EXPAND_ICO))
      : null;
    const el = h("section", { class: ["card", "k-card", hero && "k-hero", cls], dataset: { card: id || "", span: String(span || 12) }, "aria-label": title || null },
      title || tools ? h("div", { class: "card-h" }, title ? h("h2", null, title) : null, hp ? help(hp) : null, sub ? h("span", { class: "k-sub" }, sub) : null,
        h("span", { class: "grow" }), tools || null, expBtn) : null, b);
    if (typeof body === "function") body(b); else if (body) b.append(body);
    return el;
  }

  function headSlot() {
    const head = document.querySelector(".screen .head");
    if (!head) return null;
    let slot = head.querySelector(".k-head");
    if (!slot) { slot = h("div", { class: "k-head" }); const r = head.querySelector(".range"); r ? head.insertBefore(slot, r) : head.append(slot); }
    return slot;
  }
  addEventListener("hashchange", () => { const s0 = document.querySelector(".k-head"); if (s0) s0.replaceChildren(); });

  const EYE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/></svg>';
  const EYE_OFF = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4l16 16M10 6c.6-.1 1.3-.2 2-.2 6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-3 3.8M6.6 7.6A17 17 0 0 0 2.5 12S6 18.5 12 18.5c1.6 0 3-.4 4.2-1"/></svg>';
  const LAYOUT_ICO = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4" width="7" height="7" rx="1.5"/><rect x="13.5" y="4" width="7" height="4" rx="1.5"/><rect x="13.5" y="11" width="7" height="9" rx="1.5"/><rect x="3.5" y="14" width="7" height="6" rx="1.5"/></svg>';

  /** K.layout(el, screenId, cards) -> {grid}. The person's order and hidden cards come from prefs.layout[screenId]. */
  function layout(el, sid, cards, { edit = true } = {}) {
    const grid = h("div", { class: "k-grid", dataset: { screen: sid } });
    const byId = new Map(cards.filter(Boolean).map((c, i) => [c.dataset.card || "c" + i, c]));
    const conf = () => (P.layout && P.layout[sid]) || { order: [], hidden: [] };
    let editing = false;
    function ordered() {
      const ids = [...byId.keys()], o = conf().order || [];
      return ids.slice().sort((a, b) => { const ia = o.indexOf(a), ib = o.indexOf(b); return (ia < 0 ? 999 + ids.indexOf(a) : ia) - (ib < 0 ? 999 + ids.indexOf(b) : ib); });
    }
    function save(order, hidden) { prefs.set({ layout: { ...P.layout, [sid]: { order, hidden } } }); }
    function draw() {
      const hidden = new Set(conf().hidden || []);
      grid.classList.toggle("editing", editing);
      grid.replaceChildren();
      ordered().forEach((id, i) => {
        const c = byId.get(id);
        c.classList.toggle("k-off", hidden.has(id));
        c.querySelector(":scope > .k-edit")?.remove();
        if (hidden.has(id) && !editing) return;
        if (editing) {
          const name = c.getAttribute("aria-label") || id;
          const mv = (d) => { const o = ordered(); const j = i + d; if (j < 0 || j >= o.length) return; [o[i], o[j]] = [o[j], o[i]]; save(o, [...hidden]); draw(); grid.querySelector(`[data-card="${id}"] .k-edit button[data-d="${d}"]`)?.focus(); };
          const hide = () => { const hs = new Set(hidden); hs.has(id) ? hs.delete(id) : hs.add(id); save(ordered(), [...hs]); draw(); };
          c.prepend(h("div", { class: "k-edit" },
            h("span", { class: "k-grip", html: GRIP, title: "Drag to move" }), h("span", { class: "k-en" }, name),
            h("button", { type: "button", class: "icon-btn", "data-d": "-1", "aria-label": `Move ${name} up`, onclick: () => mv(-1), disabled: i === 0 }, "↑"),
            h("button", { type: "button", class: "icon-btn", "data-d": "1", "aria-label": `Move ${name} down`, onclick: () => mv(1), disabled: i === byId.size - 1 }, "↓"),
            h("button", { type: "button", class: "icon-btn", "aria-label": hidden.has(id) ? `Show ${name}` : `Hide ${name}`, "aria-pressed": String(hidden.has(id)), onclick: hide,
              html: hidden.has(id) ? EYE_OFF : EYE })));
          c.draggable = true;
        } else c.draggable = false;
        grid.append(c);
      });
      const n = (conf().hidden || []).filter((x) => byId.has(x)).length;
      if (btn) btn.querySelector(".k-lb").textContent = editing ? "Done" : n ? `Edit layout · ${n} hidden` : "Edit layout";
    }
    // drag to reorder (edit mode)
    let dragId = null;
    grid.addEventListener("dragstart", (e) => { const c = e.target.closest?.("[data-card]"); if (!editing || !c) return; dragId = c.dataset.card; c.classList.add("k-drag"); e.dataTransfer.effectAllowed = "move"; try { e.dataTransfer.setData("text/plain", dragId); } catch (x) { /* old browsers */ } });
    grid.addEventListener("dragend", (e) => { e.target.closest?.("[data-card]")?.classList.remove("k-drag"); dragId = null; });
    grid.addEventListener("dragover", (e) => { if (dragId) e.preventDefault(); });
    grid.addEventListener("drop", (e) => {
      if (!dragId) return; e.preventDefault();
      const over = e.target.closest?.("[data-card]"); if (!over || over.dataset.card === dragId) return;
      const o = ordered().filter((x) => x !== dragId); o.splice(o.indexOf(over.dataset.card), 0, dragId);
      save(o, conf().hidden || []); draw();
    });
    let btn = null;
    if (edit) {
      // icon-only until editing (the head stays one line); Reset shows only once the layout was changed
      btn = h("button", { type: "button", class: "btn line sm k-lay", "aria-pressed": "false", "aria-label": "Edit layout", title: "Edit layout: move or hide cards" }, html(LAYOUT_ICO), h("span", { class: "k-lb" }, "Edit layout"));
      btn.addEventListener("click", () => { editing = !editing; btn.setAttribute("aria-pressed", String(editing)); draw(); if (editing) toast("Drag cards, or use ↑ ↓. The eye hides a card.", "ok"); });
      const reset = h("button", { type: "button", class: "btn text sm k-reset", hidden: !((conf().order || []).length || (conf().hidden || []).length) || null,
        onclick: () => { save([], []); reset.hidden = true; draw(); } }, "Reset");
      const slot = headSlot();
      if (slot) slot.replaceChildren(btn, reset);
    }
    draw();
    el.append(grid);
    return { grid, redraw: draw };
  }

  /* ================================================================== the rail: 3-tier collapsible groups, favourites, hidden, order */
  const FIXED = new Set(["settings"]);   // always reachable (Appearance lives there)
  const RAIL_OPEN_KEY = "aib-rail-open";
  const RAIL_CHEV = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
  function railOpenState() {
    try { return JSON.parse(ls.get(RAIL_OPEN_KEY) || "{}") || {}; } catch (e) { return {}; }
  }
  function saveRailOpen(map) { ls.set(RAIL_OPEN_KEY, JSON.stringify(map)); }

  function rail(r) {
    const anchors = [...r.querySelectorAll("a[data-id]")];
    const moreBtn = r.querySelector("#rail-more");
    if (!anchors.length) return;
    if (!r.dataset.kGroups || anchors.some((a) => a.dataset.grp === undefined)) {   // remember lib.js's groups once (the hairlines between them)
      let g = 0;
      let i = 0;
      for (const n of [...r.children]) { if (n.tagName === "HR") g++; else if (n.dataset.id) { n.dataset.grp = String(g); n.dataset.nat = String(i++); } }
      r.dataset.kGroups = String(g + 1);
    }
    const pins = (P.rail.pinned || []).filter((id) => anchors.some((a) => a.dataset.id === id));
    const hid = new Set((P.rail.hidden || []).filter((id) => !FIXED.has(id) && !pins.includes(id)));
    const order = P.rail.order || [];
    const cur = location.hash.slice(1).split("/")[0] || "brand-overview";
    const groups = Array.from({ length: +r.dataset.kGroups }, () => []);
    for (const a of anchors) {
      a.hidden = hid.has(a.dataset.id) && a.dataset.id !== cur;
      if (!pins.includes(a.dataset.id)) groups[+a.dataset.grp || 0].push(a);
    }
    const nat = new Map(anchors.map((a) => [a.dataset.id, +a.dataset.nat || 0]));
    const rank = (id) => { const i = order.indexOf(id); return i < 0 ? 1000 + nat.get(id) : i; };
    const kids = [];
    if (pins.length) {
      kids.push(h("span", { class: "k-favh", "aria-hidden": "true" }, "Favourites"));
      for (const id of pins) kids.push(anchors.find((a) => a.dataset.id === id));
      kids.push(h("hr", { "aria-hidden": "true", class: "k-favhr" }));
    }
    let names = [];
    try { names = JSON.parse(r.dataset.groups || "[]"); } catch (e) { names = []; }
    const savedOpen = railOpenState();
    groups.forEach((g, i) => {
      g.sort((a, b) => (FIXED.has(a.dataset.id) ? 1 : 0) - (FIXED.has(b.dataset.id) ? 1 : 0) || rank(a.dataset.id) - rank(b.dataset.id));
      const visible = g.filter((a) => !a.hidden);
      if (!visible.length) { kids.push(...g); return; }
      const gname = names[i];
      if (!gname) {
        if (i > 0) kids.push(h("hr", { "aria-hidden": "true" }));
        kids.push(...g);
        return;
      }
      const hasCurrent = g.some((a) => a.dataset.id === cur);
      const DEFAULT_OPEN = new Set(["Growth Channels"]);
      const isOpen = hasCurrent || (Object.prototype.hasOwnProperty.call(savedOpen, gname) ? savedOpen[gname] === true : DEFAULT_OPEN.has(gname));
      const body = h("div", { class: "rail-sec-body" }, ...g);
      const toggle = h("button", { type: "button", class: "rail-toggle", "aria-expanded": String(isOpen) },
        h("span", { class: "rail-chev", html: RAIL_CHEV, "aria-hidden": "true" }),
        h("span", { class: "rail-gn" }, gname),
        h("span", { class: "rail-gcnt num" }, String(visible.length)),
        h("b", { class: "badge rail-gbadge", hidden: true, "aria-hidden": "true" }));
      const sec = h("div", { class: ["rail-sec", isOpen && "open"], dataset: { group: gname } }, toggle, body);
      toggle.addEventListener("click", () => {
        const next = !sec.classList.contains("open");
        sec.classList.toggle("open", next);
        toggle.setAttribute("aria-expanded", String(next));
        const st = railOpenState(); st[gname] = next; saveRailOpen(st);
      });
      kids.push(sec);
    });
    if (moreBtn) kids.push(moreBtn);
    r.replaceChildren(...kids);
  }

  /* ================================================================== Settings > Appearance */
  function appearance() {
    const body = h("div", { class: "k-app" });
    const row = (lab, hp, control) => h("div", { class: "k-arow" }, h("span", { class: "k-alab" }, lab, hp ? help(hp) : null), control);
    const segOf = (key, opts) => seg(opts, P[key], (v) => { prefs.set({ [key]: v }); toast("Saved for you on this console.", "ok", { ms: 1800 }); }, { small: true, label: key }).el;
    body.append(
      row("Theme", null, segOf("theme", [{ value: "system", label: "System" }, { value: "light", label: "Light" }, { value: "dark", label: "Dark" }])),
      row("Density", "Compact fits more on the screen.", segOf("density", [{ value: "comfortable", label: "Comfortable" }, { value: "compact", label: "Compact" }])),
      // the style choice is only for an INR brand: every other currency always reads in thousand and million
      fmt.currency() === "INR" ? row("Numbers", "Lakh and crore, or thousand and million.", segOf("numbers", [{ value: "indian", label: "₹1.2L · ₹3.4Cr" }, { value: "intl", label: "₹120K · ₹34M" }])) : "",
      row("Words", "Plain words or short expert terms.", segOf("terms", [{ value: "plain", label: "Plain words" }, { value: "expert", label: "Expert terms" }])),
      row("Opens on", "The dates the console opens on.", segOf("opens", [{ value: "today", label: "Today" }, { value: "yesterday", label: "Yesterday" }, { value: "7d", label: "7 days" }, { value: "30d", label: "30 days" }, { value: "90d", label: "90 days" }])),
      row("Motion", "Less motion turns off count-ups and slides.", segOf("motion", [{ value: "full", label: "Full" }, { value: "less", label: "Less" }])));
    const list = h("ul", { class: "k-rl", "aria-label": "Sidebar screens" });
    const drawList = () => {
      const screens = [...document.querySelectorAll("#rail a[data-id]")].map((a) => ({ id: a.dataset.id, label: a.querySelector(".lbl")?.textContent || a.dataset.id }));
      const pins = P.rail.pinned || [], hid = new Set(P.rail.hidden || []);
      list.replaceChildren(...screens.map((sc, i) => {
        const pin = pins.includes(sc.id);
        const setRail = (patch) => prefs.set({ rail: { ...P.rail, ...patch } });
        const move = (d) => { const ids = screens.map((x) => x.id); const j = i + d; if (j < 0 || j >= ids.length) return; [ids[i], ids[j]] = [ids[j], ids[i]]; setRail({ order: ids }); drawList(); };
        return h("li", { class: [pin && "pin", hid.has(sc.id) && "off"] },
          h("button", { type: "button", class: "icon-btn k-star", "aria-pressed": String(pin), "aria-label": pin ? `Unpin ${sc.label}` : `Pin ${sc.label} to favourites`,
            onclick: () => { setRail({ pinned: pin ? pins.filter((x) => x !== sc.id) : [...pins, sc.id] }); drawList(); },
            html: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 4 2.4 5 5.4.6-4 3.7 1.1 5.3L12 16l-4.9 2.6 1.1-5.3-4-3.7 5.4-.6z"/></svg>` }),
          h("span", { class: "k-rn" }, sc.label),
          h("button", { type: "button", class: "icon-btn", "aria-label": `Move ${sc.label} up`, onclick: () => move(-1) }, "↑"),
          h("button", { type: "button", class: "icon-btn", "aria-label": `Move ${sc.label} down`, onclick: () => move(1) }, "↓"),
          FIXED.has(sc.id) ? h("span", { class: "k-rfix" }) : h("button", { type: "button", class: "icon-btn", "aria-pressed": String(hid.has(sc.id)), "aria-label": hid.has(sc.id) ? `Show ${sc.label}` : `Hide ${sc.label}`,
            html: hid.has(sc.id) ? EYE_OFF : EYE, onclick: () => { const x = new Set(hid); x.has(sc.id) ? x.delete(sc.id) : x.add(sc.id); setRail({ hidden: [...x] }); drawList(); } }));
      }));
    };
    drawList();
    const layouts = Object.keys(P.layout || {}).length;
    body.append(h("div", { class: "k-arow k-arail" }, h("span", { class: "k-alab" }, "Sidebar", help("Star a screen to pin it under Favourites. The eye hides it; Ctrl K still finds it.")), list),
      h("div", { class: "k-afoot" },
        h("button", { type: "button", class: "btn line sm", disabled: !layouts, onclick: (e) => { prefs.set({ layout: {} }); e.currentTarget.disabled = true; toast("Every screen is back to its first layout.", "ok"); } }, "Reset card layouts"),
        h("button", { type: "button", class: "btn text sm", onclick: () => { prefs.reset(); toast("Back to the first look.", "ok"); location.reload(); } }, "Reset everything")));
    return card({ id: "appearance", title: "Appearance", help: "Only changes how the console looks to you. Saved on this console for your login.", body, cls: "k-appc" });
  }

  /* ================================================================== charts */
  const mounted = new Map();
  const ro = "ResizeObserver" in window ? new ResizeObserver((es) => {
    for (const e of es) { const m = mounted.get(e.target); if (!m) continue; const w = Math.round(e.contentRect.width); if (Math.abs(w - m.w) > 1) { m.w = w; m.draw(); } }
  }) : null;
  function mount(el, draw) { mounted.set(el, { draw, w: Math.round(el.clientWidth) }); draw(); ro && ro.observe(el); }
  function frame(el, { legend, table, label }) {
    el.classList.add("chart", "k-chart"); el.classList.remove("has-table"); el.replaceChildren();
    const top = h("div", { class: "chart-top" });
    top.append(legend && legend.length ? h("ul", { class: "legend", "aria-label": "Legend" }, legend.map((l) => h("li", null, h("i", { class: ["k", l.kind || "box"], style: { background: l.color } }), l.name))) : h("span", { class: "grow" }));
    const body = h("div", { class: "chart-body" });
    if (table) {
      const b = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table"); let tv = null;
      b.addEventListener("click", () => {
        const on = b.getAttribute("aria-pressed") !== "true"; b.setAttribute("aria-pressed", String(on)); el.classList.toggle("has-table", on);
        if (on) { const t = table(); tv = h("div", { class: "tview" }, h("table", { class: "t" }, h("thead", null, h("tr", null, t.cols.map((c) => h("th", { class: c.n ? "n" : null, scope: "col" }, c.label)))),
          h("tbody", null, t.rows.map((r) => h("tr", null, r.map((v, i) => h("td", { class: t.cols[i] && t.cols[i].n ? "n" : null }, v))))))); el.append(tv); }
        else if (tv) { tv.remove(); tv = null; }
      });
      top.append(b);
    }
    el.append(top, body);
    if (label) el.setAttribute("aria-label", label);
    return body;
  }
  const W0 = (b) => Math.max(240, b.clientWidth || b.parentElement?.clientWidth || 560);
  function yTicks(lo, hi) { return UI.charts.ticks(lo, hi, 4); }
  function axisY(svg, tk, Y, ml, W, mr, f) {
    const g = s("g", { class: "axis" });
    for (const v of tk) { svg.append(s("line", { class: "gridline", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v) })); g.append(s("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, f(v))); }
    svg.append(g);
  }
  const barPath = (x, y0, y1, w, r) => {   // rounded at the data end, square at the baseline
    const up = y1 <= y0, hh = Math.abs(y1 - y0); r = Math.min(r, w / 2, hh);
    if (hh < 0.5) return `M${x} ${y0}h${w}v${up ? -0.5 : 0.5}h${-w}Z`;
    return up ? `M${x} ${y0}V${y1 + r}a${r} ${r} 0 0 1 ${r} ${-r}h${w - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}V${y0}Z`
      : `M${x} ${y0}V${y1 - r}a${r} ${r} 0 0 0 ${r} ${r}h${w - 2 * r}a${r} ${r} 0 0 0 ${r} ${-r}V${y0}Z`;
  };
  const toneFill = (t) => (t === "pos" ? "var(--pos)" : t === "neg" ? "var(--neg)" : t === "muted" ? "var(--s3)" : "var(--c1)");
  const xLabel = (svg, x, y, text, anchor = "middle") => svg.append(s("text", { class: "k-xl", x, y, "text-anchor": anchor }, text));
  /** a two-line axis label when the words do not fit one line */
  function xLabel2(svg, x, y, text, max) {
    const t = String(text);
    if (t.length <= max || !t.includes(" ")) return xLabel(svg, x, y, t.length > max + 2 ? t.slice(0, max) + "…" : t);
    const cut = t.lastIndexOf(" ", Math.max(max, t.indexOf(" ")));
    const a = t.slice(0, cut > 0 ? cut : t.indexOf(" ")), b = t.slice(a.length + 1);
    svg.append(s("text", { class: "k-xl", x, y: y - 6, "text-anchor": "middle" }, s("tspan", { x, dy: 0 }, a), s("tspan", { x, dy: 12 }, b.length > max + 2 ? b.slice(0, max) + "…" : b)));
  }

  /** vertical ranked bars */
  function vbars(el, rows, o = {}) {
    const R = rows.filter((r) => ok(r.value)).map((r) => ({ ...r, value: +r.value }));
    const f = o.fmt || fmt.num;
    const body = frame(el, { label: o.label, table: () => ({ cols: [{ label: o.labelCol || "Name" }, { label: o.valueCol || "Value", n: true }], rows: R.map((r) => [r.label, f(r.value)]) }) });
    mount(body, () => {
      body.replaceChildren();
      const W = W0(body), H = o.height || 220;
      let lo = Math.min(0, ...R.map((r) => r.value)), hi = Math.max(0, ...R.map((r) => r.value), o.mark ? o.mark.value : 0);
      const tk = yTicks(lo, hi); lo = tk[0]; hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => f(v).length)) * 6.8 + 10, mr = 8, mt = 12, mb = 38;
      const step = (W - ml - mr) / Math.max(1, R.length), bw = clamp(step * 0.62, 4, 28);
      const Y = (v) => mt + (1 - (v - lo) / (hi - lo || 1)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": o.label || "Bars" });
      axisY(svg, tk, Y, ml, W, mr, f);
      R.forEach((r, i) => {
        const x = ml + i * step + (step - bw) / 2, y0 = Y(0), y1 = Y(r.value);
        const bar = s("path", { class: "k-bar", d: barPath(x, y0, y1, bw, 4), style: `fill:${toneFill(r.tone)};--i:${i}` });
        const hit = s("rect", { x: ml + i * step, y: mt, width: step, height: H - mt - mb, fill: "transparent", style: o.onClick ? "cursor:pointer" : null, tabindex: "0", role: "img", "aria-label": `${r.label}: ${f(r.value)}` });
        const show = (e) => { bar.classList.add("hot"); const b = hit.getBoundingClientRect(); tip.show(tip.rows(r.label, [{ value: f(r.value), color: toneFill(r.tone), name: r.note || "" }]), e && e.clientX ? e.clientX : b.left + b.width / 2, e && e.clientY ? e.clientY : b.top); };
        hit.addEventListener("pointermove", show); hit.addEventListener("focus", () => show());
        hit.addEventListener("pointerleave", () => { bar.classList.remove("hot"); tip.hide(); }); hit.addEventListener("blur", () => { bar.classList.remove("hot"); tip.hide(); });
        if (o.onClick) { hit.addEventListener("click", () => o.onClick(r)); hit.addEventListener("keydown", (e) => { if (e.key === "Enter") o.onClick(r); }); }
        svg.append(bar, hit);
        if (step > 34 || i % Math.ceil(34 / step) === 0) xLabel2(svg, x + bw / 2, H - 10, r.short || r.label, Math.max(3, Math.floor(step / 6.5)));
      });
      svg.append(s("line", { class: "k-base", x1: ml, x2: W - mr, y1: Y(0), y2: Y(0) }));
      if (o.mark) { svg.append(s("line", { class: "mk", x1: ml, x2: W - mr, y1: Y(o.mark.value), y2: Y(o.mark.value) })); if (o.mark.label) svg.append(s("text", { class: "mk-l", x: W - mr, y: Y(o.mark.value) - 6, "text-anchor": "end" }, o.mark.label)); }
      body.append(svg);
    });
  }

  /** stacked columns: parts in ink shades with a 2px surface gap */
  function stacked(el, rows, o = {}) {
    const keys = o.keys || [];
    const shade = (i) => o.colors?.[i] || ["var(--c1)", "var(--s5)", "var(--s3)", "var(--s6)", "var(--s4)", "var(--s2)"][i % 6];
    const f = o.fmt || fmt.num;
    const body = frame(el, { label: o.label, legend: keys.map((k, i) => ({ name: k.name || k.key, color: shade(i) })),
      table: () => ({ cols: [{ label: o.labelCol || "Day" }, ...keys.map((k) => ({ label: k.name || k.key, n: true })), { label: "Total", n: true }],
        rows: rows.map((r) => [r.label, ...keys.map((k) => f(r.parts[k.key] || 0)), f(keys.reduce((a, k) => a + (+r.parts[k.key] || 0), 0))]) }) });
    mount(body, () => {
      body.replaceChildren();
      const W = W0(body), H = o.height || 220;
      const tot = rows.map((r) => keys.reduce((a, k) => a + Math.max(0, +r.parts[k.key] || 0), 0));
      const tk = yTicks(0, Math.max(1, ...tot)), hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => f(v).length)) * 6.8 + 10, mr = 8, mt = 12, mb = 30;
      const step = (W - ml - mr) / Math.max(1, rows.length), bw = clamp(step * 0.66, 3, 26);
      const Y = (v) => mt + (1 - v / hi) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": o.label || "Stacked bars" });
      axisY(svg, tk, Y, ml, W, mr, f);
      rows.forEach((r, i) => {
        const x = ml + i * step + (step - bw) / 2; let acc = 0;
        const g = s("g", { class: "k-stk" });
        keys.forEach((k, j) => {
          const v = Math.max(0, +r.parts[k.key] || 0); if (!v) return;
          const y1 = Y(acc + v), y0 = Y(acc); acc += v;
          const top = keys.slice(j + 1).every((kk) => !(+r.parts[kk.key] > 0));
          g.append(s("path", { d: top ? barPath(x, y0, y1 + 1, bw, 3) : `M${x} ${y0}V${y1 + 1}h${bw}V${y0}Z`, style: `fill:${shade(j)}` }));
        });
        const hit = s("rect", { x: ml + i * step, y: mt, width: step, height: H - mt - mb, fill: "transparent" });
        hit.addEventListener("pointermove", (e) => { g.classList.add("hot"); tip.show(tip.rows(r.label, [...keys.map((k, j) => ({ value: f(+r.parts[k.key] || 0), color: shade(j), name: k.name || k.key })), { value: f(tot[i]), name: "total", color: "transparent" }]), e.clientX, e.clientY); });
        hit.addEventListener("pointerleave", () => { g.classList.remove("hot"); tip.hide(); });
        svg.append(g, hit);
        const every = Math.ceil(44 / step);
        if (i % every === 0) xLabel(svg, x + bw / 2, H - 10, r.short || r.label);
      });
      svg.append(s("line", { class: "k-base", x1: ml, x2: W - mr, y1: Y(0), y2: Y(0) }));
      body.append(svg);
    });
  }

  /** waterfall: a start total, steps that add (green) or take away (red), and ink totals */
  function waterfall(el, steps, o = {}) {
    const f = o.fmt || ((v) => fmt.inr(v, { sign: true }));
    const body = frame(el, { label: o.label, table: () => ({ cols: [{ label: "Step" }, { label: "Amount", n: true }], rows: steps.map((x) => [x.label, x.total ? fmt.inr(x.value) : f(x.value)]) }) });
    mount(body, () => {
      body.replaceChildren();
      const W = W0(body), H = o.height || 240;
      let run = 0; const bars = steps.map((x) => {
        if (x.total) { run = +x.value; return { ...x, a: 0, b: run }; }
        const a = run; run += +x.value; return { ...x, a, b: run };
      });
      let lo = Math.min(0, ...bars.flatMap((b) => [b.a, b.b])), hi = Math.max(0, ...bars.flatMap((b) => [b.a, b.b]));
      const tk = yTicks(lo, hi); lo = tk[0]; hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => fmt.inr(v).length)) * 6.8 + 10, mr = 8, mt = 16, mb = 40;
      const step = (W - ml - mr) / bars.length, bw = clamp(step * 0.6, 10, 56);
      const Y = (v) => mt + (1 - (v - lo) / (hi - lo || 1)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": o.label || "Waterfall" });
      axisY(svg, tk, Y, ml, W, mr, (v) => fmt.inr(v));
      bars.forEach((b, i) => {
        const x = ml + i * step + (step - bw) / 2, top = Math.min(Y(b.a), Y(b.b)), hh = Math.max(1, Math.abs(Y(b.a) - Y(b.b)));
        const fill = b.total ? (b.b < 0 ? "var(--neg)" : "var(--s5)") : b.value >= 0 ? "var(--pos)" : "var(--neg)";
        const r = s("rect", { class: "k-bar", x, y: top, width: bw, height: hh, rx: 3, style: `fill:${fill};--i:${i}` });
        if (i < bars.length - 1) svg.append(s("line", { class: "k-wfl", x1: x + bw, x2: x + step, y1: Y(b.b), y2: Y(b.b) }));
        const val = b.total ? fmt.inr(b.b) : f(b.value);
        svg.append(r, s("text", { class: "k-vl", x: x + bw / 2, y: top - 5, "text-anchor": "middle" }, val));
        xLabel2(svg, x + bw / 2, H - 12, b.label, Math.max(6, Math.floor(step / 6.5)));
        const hit = s("rect", { x: ml + i * step, y: mt, width: step, height: H - mt - mb, fill: "transparent", tabindex: "0", "aria-label": `${b.label}: ${val}` });
        const show = (e) => { r.classList.add("hot"); const bb = hit.getBoundingClientRect(); tip.show(tip.rows(b.label, [{ value: val, color: fill, name: b.note || (b.total ? "total" : b.value >= 0 ? "adds" : "takes away") }]), e?.clientX ?? bb.left + bb.width / 2, e?.clientY ?? bb.top); };
        hit.addEventListener("pointermove", show); hit.addEventListener("focus", () => show());
        hit.addEventListener("pointerleave", () => { r.classList.remove("hot"); tip.hide(); }); hit.addEventListener("blur", () => { r.classList.remove("hot"); tip.hide(); });
        svg.append(hit);
      });
      svg.append(s("line", { class: "k-base", x1: ml, x2: W - mr, y1: Y(0), y2: Y(0) }));
      body.append(svg);
    });
  }

  /** donut: up to 5 parts in ink shades; more parts fold into "Other" */
  function donut(el, parts, o = {}) {
    const f = o.fmt || fmt.num;
    let P0 = parts.filter((p) => ok(p.value) && +p.value > 0).map((p) => ({ ...p, value: +p.value })).sort((a, b) => b.value - a.value);
    if (P0.length > 5) { const rest = P0.slice(4); P0 = [...P0.slice(0, 4), { name: "Other", value: rest.reduce((a, p) => a + p.value, 0) }]; }
    const tot = P0.reduce((a, p) => a + p.value, 0) || 1;
    const shade = (i) => P0[i].color || ["var(--c1)", "var(--s5)", "var(--s3)", "var(--s6)", "var(--s2)"][i];
    const size = o.size || 148, r = o.pie ? 10.5 : 15.9;   // a pie is the same ring drawn as wide as its radius
    let off = 25;
    const svg = s("svg", { viewBox: "0 0 42 42", class: ["k-donut-s", o.pie && "pie"].filter(Boolean).join(" "), "aria-hidden": "true" }, s("circle", { class: "trk", cx: 21, cy: 21, r }));
    const segs = P0.map((p, i) => {
      const len = (p.value / tot) * 100, gap = P0.length > 1 ? (o.pie ? 0.5 : 0.8) : 0;
      const c = s("circle", { class: "k-dseg", cx: 21, cy: 21, r, pathLength: 100, "stroke-dasharray": `0 100`, "stroke-dashoffset": off, style: `stroke:${shade(i)}` });
      const target = `${Math.max(0.1, len - gap).toFixed(2)} ${(100 - len + gap).toFixed(2)}`;
      off -= len;
      svg.append(c);
      c.style.pointerEvents = "stroke";
      hover(c, () => tip.rows(p.name, [{ value: f(p.value), color: shade(i), name: fmt.pct(p.value / tot) + " of the total" }]));
      return { c, target };
    });
    const go = () => segs.forEach((x) => x.c.setAttribute("stroke-dasharray", x.target));
    lessMotion() ? go() : setTimeout(go, 30);
    const legend = h("ul", { class: "k-dleg" }, P0.map((p, i) => {
      const li = h("li", { tabindex: "0" }, h("i", { style: { background: shade(i) } }), h("span", null, p.name), h("b", { class: "num" }, f(p.value)), h("small", { class: "num" }, fmt.pct(p.value / tot)));
      hover(li, () => tip.rows(p.name, [{ value: f(p.value), color: shade(i), name: fmt.pct(p.value / tot) + " of the total" }]));
      li.addEventListener("pointerenter", () => segs[i].c.classList.add("hot")); li.addEventListener("pointerleave", () => segs[i].c.classList.remove("hot"));
      return li;
    }));
    const box = h("div", { class: "k-donut", role: "img", "aria-label": o.label || P0.map((p) => `${p.name} ${fmt.pct(p.value / tot)}`).join(", ") },
      h("div", { class: "k-dring", style: { width: size + "px", height: size + "px" } }, svg, o.pie ? null : h("div", { class: "k-dc" }, h("b", { class: "num" }, o.center ?? f(tot)), o.sub ? h("span", null, o.sub) : null)), legend);
    el.replaceChildren(box);
    return box;
  }

  /** bullet: value bar vs a target tick and a break-even tick on one track */
  function bullet(el, o = {}) {
    const f = o.fmt || fmt.num, v = +o.value || 0;
    const marks = [ok(o.target) ? +o.target : null, ok(o.breakeven) ? +o.breakeven : null].filter((x) => x !== null);
    const max = o.max || Math.max(v, ...marks, 1) * 1.15;
    const good = o.good || "up";
    const ref = ok(o.breakeven) ? +o.breakeven : ok(o.target) ? +o.target : null;
    const bad = ref !== null && (good === "up" ? v < ref : v > ref);
    const pct = (x) => clamp((x / max) * 100, 0, 100) + "%";
    const bar = h("i", { class: ["k-bv", ref !== null && (bad ? "neg" : "pos")], style: { width: "0%" } });
    const node = h("div", { class: "k-bullet", role: "img", tabindex: "0",
      "aria-label": `${o.label || "Value"} ${f(v)}` + (ok(o.target) ? `, target ${f(o.target)}` : "") + (ok(o.breakeven) ? `, break-even ${f(o.breakeven)}` : "") },
      o.label ? h("span", { class: "k-bl" }, o.label, h("b", { class: ["num", ref !== null && (bad ? "neg-t" : "pos-t")] }, f(v))) : null,
      h("span", { class: "k-bt" }, bar,
        ok(o.target) ? h("i", { class: "k-bm tgt", style: { left: pct(o.target) } }) : null,
        ok(o.breakeven) ? h("i", { class: "k-bm be", style: { left: pct(o.breakeven) } }) : null),
      o.scale !== false ? (() => {
        // tick labels only where they cannot collide with the ends or each other
        const at = (x) => (x / max) * 100, room = (x) => at(x) > 14 && at(x) < 80;
        const showBe = ok(o.breakeven) && room(+o.breakeven);
        const showT = ok(o.target) && room(+o.target) && !(showBe && Math.abs(at(+o.target) - at(+o.breakeven)) < 18);
        return h("span", { class: "k-bs" }, h("span", null, f(0)), showBe ? h("span", { style: { left: pct(o.breakeven) } }, "break-even") : null,
          showT ? h("span", { style: { left: pct(o.target) } }, "target") : null, h("span", null, f(max)));
      })() : null);
    hover(node, () => tip.rows(o.label || "Value", [{ value: f(v), color: bad ? "var(--neg)" : ref !== null ? "var(--pos)" : "var(--c1)", name: "now" },
      ...(ok(o.target) ? [{ value: f(o.target), name: "target", color: "var(--text)", rule: true }] : []),
      ...(ok(o.breakeven) ? [{ value: f(o.breakeven), name: "break-even", color: "var(--text)", rule: true }] : [])]));
    const go = () => { bar.style.width = pct(v); };
    lessMotion() ? go() : setTimeout(go, 30);
    if (el) el.replaceChildren(node);
    return node;
  }

  /** calendar heatmap: weeks as columns, Mon-Sun rows */
  function calendar(el, days, o = {}) {
    const f = o.fmt || fmt.num;
    const D = days.filter((d) => d && d.date).sort((a, b) => (a.date < b.date ? -1 : 1));
    const body = frame(el, { label: o.label, table: () => ({ cols: [{ label: "Day" }, { label: o.name || "Value", n: true }], rows: D.map((d) => [fmt.date(d.date) + " " + fmt.weekday(d.date), ok(d.value) ? f(d.value) : "—"]) }) });
    if (!D.length) { body.append(h("p", { class: "muted" }, "No days in this range.")); return; }
    const vals = D.map((d) => d.value).filter(ok).map(Number);
    const lo = Math.min(...vals), hi = Math.max(...vals), div = o.diverging !== undefined ? o.diverging : lo < 0 && hi > 0;
    const amax = Math.max(1e-9, ...vals.map(Math.abs));
    const fill = (v) => {
      if (!ok(v)) return null;
      if (div) { if (Math.abs(v) < amax * 0.04) return "color-mix(in oklab, var(--neutral) 55%, var(--panel))"; return `color-mix(in oklab, var(${v > 0 ? "--pos" : "--neg"}) ${Math.round(30 + (Math.abs(v) / amax) * 70)}%, var(--panel))`; }
      return `var(--seq${hi === lo ? 3 : 1 + Math.round(((v - lo) / (hi - lo)) * 4)})`;
    };
    const first = UI.dates.add(D[0].date, -UI.dates.dow(D[0].date));
    const byDate = new Map(D.map((d) => [d.date, d]));
    const weeks = Math.ceil(UI.dates.days(first, D[D.length - 1].date) / 7);
    const grid = h("div", { class: "k-cal", style: { "--weeks": weeks } });
    const months = h("div", { class: "k-calm", style: { "--weeks": weeks } });
    let lastM = null;
    for (let w = 0; w < weeks; w++) {
      const wd = UI.dates.add(first, w * 7), m = wd.slice(5, 7);
      months.append(h("span", null, m !== lastM ? fmt.date(wd).split(" ")[1] : ""));
      lastM = m;
      for (let d = 0; d < 7; d++) {
        const iso = UI.dates.add(first, w * 7 + d), x = byDate.get(iso);
        if (!x) { grid.append(h("i", { class: "none", style: { gridColumn: w + 1, gridRow: d + 1 } })); continue; }
        const c = h("i", { class: ["v", x.note && "note"], tabindex: "0", style: { gridColumn: w + 1, gridRow: d + 1, background: fill(x.value) || "var(--raise)" }, "aria-label": `${fmt.date(iso)}: ${ok(x.value) ? f(x.value) : "no data"}` });
        hover(c, () => tip.rows(`${fmt.weekday(iso)} ${fmt.date(iso)}`, [{ value: ok(x.value) ? f(x.value) : "—", color: fill(x.value) || "var(--raise)", name: x.note || o.name || "" }]));
        grid.append(c);
      }
    }
    const rows = h("div", { class: "k-calr", "aria-hidden": "true" }, ["Mon", "", "Wed", "", "Fri", "", "Sun"].map((t) => h("span", null, t)));
    const sw = div ? ["--neg", null, "--pos"].flatMap((k, j) => (k ? [70, 40].map((p) => (j === 0 ? p : 110 - p)).map((p) => `color-mix(in oklab, var(${k}) ${p}%, var(--panel))`) : ["color-mix(in oklab, var(--neutral) 55%, var(--panel))"])) : [1, 2, 3, 4, 5].map((l) => `var(--seq${l})`);
    body.append(h("div", { class: "k-calw", role: "img", "aria-label": o.label || "Calendar" }, h("div"), months, rows, grid),
      h("div", { class: "scale" }, h("span", null, o.low || (div ? "Loss" : "Low")), sw.map((c) => h("i", { style: { background: c } })), h("span", null, o.high || (div ? "Profit" : "High")),
        D.some((d) => d.note) ? h("span", { class: "k-caln" }, "• " + (o.noteLabel || "marked day")) : null));
  }

  /** scatter: one dot per thing; hover the nearest; optional reference line */
  function scatter(el, pts, o = {}) {
    const P1 = pts.filter((p) => ok(p.x) && ok(p.y) && (!o.logX || +p.x > 0)).map((p) => ({ ...p, x: +p.x, y: +p.y }));
    const xf = o.xFmt || fmt.num, yf = o.yFmt || fmt.num;
    const body = frame(el, { label: o.label,
      legend: o.legend || null,
      table: () => ({ cols: [{ label: "Name" }, { label: o.xLabel || "x", n: true }, { label: o.yLabel || "y", n: true }], rows: P1.map((p) => [p.label, xf(p.x), yf(p.y)]) }) });
    mount(body, () => {
      body.replaceChildren();
      if (!P1.length) { body.append(h("p", { class: "muted" }, "Nothing to plot.")); return; }
      const W = W0(body), H = o.height || 260;
      const tx = (v) => (o.logX ? Math.log10(v) : v);
      let x0 = Math.min(...P1.map((p) => tx(p.x))), x1 = Math.max(...P1.map((p) => tx(p.x)));
      if (x0 === x1) { x0 -= 1; x1 += 1; }
      const padX = (x1 - x0) * 0.06; x0 -= padX; x1 += padX;
      if (!o.logX) x0 = Math.min(0, x0);
      const ys = P1.map((p) => p.y).concat(o.hline ? [+o.hline.y] : []);
      const tk = yTicks(Math.min(0, ...ys), Math.max(...ys) * 1.05); const y0 = tk[0], y1 = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => yf(v).length)) * 6.8 + 10, mr = 14, mt = 14, mb = 34;
      const X = (v) => ml + ((tx(v) - x0) / (x1 - x0)) * (W - ml - mr), Y = (v) => mt + (1 - (v - y0) / (y1 - y0 || 1)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", tabindex: "0", "aria-label": o.label || "Scatter" });
      axisY(svg, tk, Y, ml, W, mr, yf);
      const xt = o.logX ? [1, 10, 100, 1e3, 1e4, 1e5, 1e6, 1e7].filter((v) => tx(v) >= x0 && tx(v) <= x1) : yTicks(x0, x1).filter((v) => v >= x0 && v <= x1);
      xt.forEach((v) => xLabel(svg, X(v), H - 16, xf(v)));
      if (o.xLabel) svg.append(s("text", { class: "k-axl", x: W - mr, y: H - 2, "text-anchor": "end" }, o.xLabel));
      if (o.yLabel) svg.append(s("text", { class: "k-axl", x: ml, y: 9, "text-anchor": "start" }, o.yLabel));
      if (o.hline) { svg.append(s("line", { class: "mk", x1: ml, x2: W - mr, y1: Y(+o.hline.y), y2: Y(+o.hline.y) })); if (o.hline.label) svg.append(s("text", { class: "mk-l", x: W - mr, y: Y(+o.hline.y) - 6, "text-anchor": "end" }, o.hline.label)); }
      if (o.vline && ok(o.vline.x) && (!o.logX || +o.vline.x > 0)) {
        const vx = X(+o.vline.x);
        svg.append(s("line", { class: "mk", x1: vx, x2: vx, y1: mt, y2: H - mb }));
        if (o.vline.label) svg.append(s("text", { class: "mk-l", x: vx + 5, y: mt + 10 }, o.vline.label));
        if (o.quads && o.hline) {   // quadrant names in the four corners: [top-left, top-right, bottom-left, bottom-right]
          const hy = Y(+o.hline.y), q = o.quads, top = hy - mt > 30, bot = H - mb - hy > 24;
          [[ml + 6, mt + 24, "start", top && q[0]], [W - mr - 6, mt + 24, "end", top && q[1]], [ml + 6, H - mb - 8, "start", bot && q[2]], [W - mr - 6, H - mb - 8, "end", bot && q[3]]]
            .forEach(([qx, qy, a, t]) => { if (t) svg.append(s("text", { class: "k-quad", x: qx, y: qy, "text-anchor": a }, t)); });
        }
      }
      const rmax = Math.max(1, ...P1.map((p) => +p.r || 0)), big = o.rMax || 12;
      const dots = P1.slice().sort((a, b) => (+b.r || 0) - (+a.r || 0)).map((p) => {
        const rr = p.r ? 4 + Math.sqrt(+p.r / rmax) * big : 5;
        const col = toneFill(p.tone);
        const c = s("circle", { class: ["k-dot", p.tone, o.bubble && "bub"].filter(Boolean).join(" "), cx: X(p.x), cy: Y(p.y), r: rr, style: o.bubble ? `fill:${col};stroke:${col}` : `fill:${col}` });
        svg.append(c);
        return { p, c, cx: X(p.x), cy: Y(p.y) };
      });
      const hit = s("rect", { x: 0, y: 0, width: W, height: H, fill: "transparent", style: o.onClick ? "cursor:pointer" : "cursor:crosshair" });
      svg.append(hit);
      let cur = null;
      const near = (e) => { const r = svg.getBoundingClientRect(), k = W / r.width, px = (e.clientX - r.left) * k, py = (e.clientY - r.top) * k; let b = null, bd = 900; for (const d of dots) { const dd = (d.cx - px) ** 2 + (d.cy - py) ** 2; if (dd < bd) { bd = dd; b = d; } } return b; };
      const show = (d) => {
        if (cur) cur.c.classList.remove("hot"); cur = d; if (!d) { tip.hide(); return; }
        d.c.classList.add("hot");
        const r = svg.getBoundingClientRect(), k = r.width / W;
        tip.show(tip.rows(d.p.label, [{ value: yf(d.p.y), name: o.yLabel || "", color: toneFill(d.p.tone) }, { value: xf(d.p.x), name: o.xLabel || "", color: "transparent" }, ...(d.p.extra || [])]), r.left + d.cx * k, r.top + d.cy * k - 6);
      };
      hit.addEventListener("pointermove", (e) => show(near(e)));
      hit.addEventListener("pointerleave", () => show(null));
      if (o.onClick) hit.addEventListener("click", (e) => { const d = near(e); if (d) o.onClick(d.p); });
      let ki = -1;
      svg.addEventListener("keydown", (e) => { if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return; e.preventDefault(); const sx = dots.slice().sort((a, b) => a.cx - b.cx); ki = clamp(ki + (e.key === "ArrowRight" ? 1 : -1), 0, sx.length - 1); show(sx[ki]); });
      svg.addEventListener("blur", () => show(null));
      body.append(svg);
    });
  }

  /* ------------------------------------------------------------------ data-science charts (28 Nov, Linear direction) */
  const quantile = (sorted, q) => { if (!sorted.length) return null; const p = (sorted.length - 1) * q, lo = Math.floor(p), hi = Math.ceil(p); return sorted[lo] + (sorted[hi] - sorted[lo]) * (p - lo); };
  const statsOf = (vals) => {
    const v = vals.filter(ok).map(Number).sort((a, b) => a - b), n = v.length;
    if (!n) return null;
    const mean = v.reduce((a, x) => a + x, 0) / n;
    const sd = Math.sqrt(v.reduce((a, x) => a + (x - mean) ** 2, 0) / Math.max(1, n - 1));
    return { n, min: v[0], max: v[n - 1], mean, sd, q1: quantile(v, 0.25), median: quantile(v, 0.5), q3: quantile(v, 0.75), sorted: v };
  };
  /** a vertical marker with its label at the top (mean, median, break-even) */
  function vmark(svg, x, mt, y2, label, cls = "mk", anchor = "start") {
    svg.append(s("line", { class: cls, x1: x, x2: x, y1: mt, y2 }));
    if (label) svg.append(s("text", { class: "mk-l", x: anchor === "end" ? x - 5 : x + 5, y: mt + 10, "text-anchor": anchor }, label));
  }

  /** histogram: values (numbers or {value, label}) in nice bins; mean (solid) and median (dashed) markers; optional split
      (bins below it in the loss colour, e.g. break-even ROAS) and marks [{value, label}]. Hover a bar for its range, count
      and the first few names in it. hist(el, values, {bins, fmt, xLabel, split, marks, mean = true, median = true, height, label}) */
  function hist(el, values, o = {}) {
    const items = values.map((v) => (typeof v === "object" && v !== null ? v : { value: v })).filter((v) => ok(v.value)).map((v) => ({ ...v, value: +v.value }));
    const f = o.fmt || fmt.num, st = statsOf(items.map((v) => v.value));
    let bins = [], tail = false;
    if (st) {
      // a far outlier would squash every other bar into one: the top bin becomes "≥ x" past q3 + 3 × IQR
      const iqr = st.q3 - st.q1, cap = o.clip === false || !(iqr > 0) ? st.max : Math.min(st.max, st.q3 + 3 * iqr);
      tail = cap < st.max;
      const k = o.bins || clamp(Math.ceil(Math.sqrt(st.n)) + 2, 5, 18);
      const tk = UI.charts.ticks(st.min, cap === st.min ? st.min + 1 : cap, k);
      const step = tk.length > 1 ? tk[1] - tk[0] : 1;
      for (let a = tk[0]; a < cap + step * 0.0001 || bins.length === 0; a += step) bins.push({ a: +a.toFixed(10), b: +(a + step).toFixed(10), items: [] });
      if (tail) bins[bins.length - 1].open = true;
      for (const it of items) { const i = clamp(Math.floor((it.value - bins[0].a) / step), 0, bins.length - 1); bins[i].items.push(it); }
    }
    const rangeOf = (b) => (b.open ? `${f(b.a)} and up` : `${f(b.a)} to ${f(b.b)}`);
    const legend = [{ name: o.unit ? o.unit.charAt(0).toUpperCase() + o.unit.slice(1) : "Count", color: "var(--pos)" }];
    if (ok(o.split)) legend.push({ name: o.splitLabel || "Below the line", color: "var(--neg)" });
    if (st && o.mean !== false) legend.push({ name: `Mean ${f(st.mean)}`, kind: "rule", color: "var(--text)" });
    if (st && o.median !== false) legend.push({ name: `Median ${f(st.median)}`, kind: "dash", color: "var(--text)" });
    const body = frame(el, { label: o.label, legend,
      table: () => ({ cols: [{ label: o.xLabel || "Range" }, { label: "Count", n: true }, { label: "Share", n: true }], rows: bins.map((b) => [rangeOf(b), String(b.items.length), fmt.pct(b.items.length / (st ? st.n : 1))]) }) });
    mount(body, () => {
      body.replaceChildren();
      if (!st) { body.append(h("p", { class: "muted" }, "Nothing to plot.")); return; }
      const W = W0(body), H = o.height || 220;
      const cmax = Math.max(1, ...bins.map((b) => b.items.length)), tk = yTicks(0, cmax).filter((t) => Number.isInteger(t)), top = tk[tk.length - 1];
      const ml = 34, mr = 10, mt = 18, mb = o.xLabel ? 40 : 28;
      const x0 = bins[0].a, x1 = bins[bins.length - 1].b, X = (v) => ml + ((v - x0) / (x1 - x0 || 1)) * (W - ml - mr), Y = (c) => mt + (1 - c / top) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": o.label || "Histogram" });
      axisY(svg, tk, Y, ml, W, mr, (v) => String(v));
      const bw = (W - ml - mr) / bins.length;
      bins.forEach((b, i) => {
        const x = X(b.a) + 1, w = Math.max(1, bw - 2), loss = ok(o.split) && b.b <= +o.split + 1e-9;
        const fill = loss ? "var(--neg)" : "var(--pos)";
        const bar = s("path", { class: "k-bar", d: barPath(x, Y(0), Y(b.items.length), w, 3), style: `fill:${fill};--i:${i}` });
        const hit = s("rect", { x: X(b.a), y: mt, width: bw, height: H - mt - mb, fill: "transparent", tabindex: "0", "aria-label": `${rangeOf(b)}: ${b.items.length}` });
        const names = b.items.filter((x) => x.label).sort((p, q) => q.value - p.value).slice(0, 4).map((x) => ({ value: f(x.value), name: x.label, color: "transparent" }));
        const show = (e) => { bar.classList.add("hot"); const r = hit.getBoundingClientRect(); tip.show(tip.rows(rangeOf(b), [{ value: String(b.items.length), color: fill, name: `${o.unit || "items"} · ${fmt.pct(b.items.length / st.n)}` }, ...names, ...(b.items.length > 4 && names.length ? [{ value: `+${b.items.length - 4}`, name: "more", color: "transparent" }] : [])]), e?.clientX ?? r.left + r.width / 2, e?.clientY ?? r.top); };
        hit.addEventListener("pointermove", show); hit.addEventListener("focus", () => show());
        hit.addEventListener("pointerleave", () => { bar.classList.remove("hot"); tip.hide(); }); hit.addEventListener("blur", () => { bar.classList.remove("hot"); tip.hide(); });
        svg.append(bar, hit);
      });
      const every = Math.max(1, Math.ceil(bins.length / Math.max(2, Math.floor((W - ml - mr) / 56))));
      bins.forEach((b, i) => { if (i % every === 0) xLabel(svg, X(b.a), H - (o.xLabel ? 22 : 10), f(b.a)); });
      if (!tail) xLabel(svg, X(x1), H - (o.xLabel ? 22 : 10), f(x1));
      else xLabel(svg, X(bins[bins.length - 1].a) + bw / 2, H - (o.xLabel ? 22 : 10), "+");
      if (o.xLabel) svg.append(s("text", { class: "k-axl", x: W - mr, y: H - 4, "text-anchor": "end" }, o.xLabel));
      svg.append(s("line", { class: "k-base", x1: ml, x2: W - mr, y1: Y(0), y2: Y(0) }));
      const inX = (v) => clamp(X(v), ml, W - mr);   // a mean past the open top bin sits at the right edge
      if (o.mean !== false) vmark(svg, inX(st.mean), mt - 8, H - mb, null, "k-mean");
      if (o.median !== false) vmark(svg, inX(st.median), mt - 8, H - mb, null, "k-median");
      for (const m of o.marks || []) if (ok(m.value) && m.value >= x0 && m.value <= x1) vmark(svg, X(+m.value), mt - 8, H - mb, m.label, "mk", X(+m.value) > W - 60 ? "end" : "start");
      body.append(svg);
    });
    return st;
  }

  /** heatmap: rows x cols grid; one hue low -> high (--seq1..5), or, when values go below zero, loss cells in muted red.
      heatmap(el, {rows:[label], cols:[label], values:[[v|null]], notes?:[[text]]}, {fmt, label, rowLabel, colLabel, low, high, cell}) */
  function heatmap(el, d, o = {}) {
    const f = o.fmt || fmt.num, R = d.rows || [], C = d.cols || [], V = d.values || [];
    const vals = V.flat().filter(ok).map(Number);
    const body = frame(el, { label: o.label, table: () => ({ cols: [{ label: o.rowLabel || "Row" }, ...C.map((c) => ({ label: String(c), n: true }))], rows: R.map((r, i) => [r, ...C.map((_, j) => (ok(V[i] && V[i][j]) ? f(V[i][j]) : "—"))]) }) });
    if (!vals.length) { body.append(h("p", { class: "muted" }, "Nothing to plot.")); return; }
    const pos = vals.filter((v) => v > 0), neg = vals.filter((v) => v < 0);
    const pmax = Math.max(1e-9, ...pos), nmax = Math.max(1e-9, ...neg.map(Math.abs));
    const div = neg.length > 0 && o.diverging !== false;
    const lo = Math.min(...vals), hi = Math.max(...vals);
    const fill = (v) => {
      if (!ok(v)) return null;
      v = +v;
      if (div) {
        if (v < 0) return `color-mix(in oklab, var(--neg) ${Math.round(25 + (Math.abs(v) / nmax) * 65)}%, var(--panel))`;
        if (v === 0) return "var(--raise)";
        return `var(--seq${1 + Math.min(4, Math.floor((v / pmax) * 5 - 1e-9))})`;
      }
      return `var(--seq${hi === lo ? 3 : 1 + Math.min(4, Math.floor(((v - lo) / (hi - lo)) * 5 - 1e-9))})`;
    };
    const grid = h("div", { class: "k-hm", role: "img", "aria-label": o.label || "Heatmap", style: { "--cols": C.length, "--cell": (o.cell || 0) ? o.cell + "px" : null } });
    grid.append(h("span", { class: "k-hm-c" }));
    C.forEach((c) => grid.append(h("span", { class: "k-hm-c" }, String(c))));
    R.forEach((r, i) => {
      grid.append(h("span", { class: "k-hm-r" }, r));
      C.forEach((c, j) => {
        const v = V[i] ? V[i][j] : null, note = d.notes && d.notes[i] ? d.notes[i][j] : null;
        if (!ok(v)) { grid.append(h("i", { class: "none" })); return; }
        const cell = h("i", { class: "v", tabindex: "0", style: { background: fill(v) }, "aria-label": `${r}, ${c}: ${f(v)}` });
        hover(cell, () => tip.rows(`${r} · ${c}`, [{ value: f(v), color: fill(v), name: note || o.name || "" }]));
        grid.append(cell);
      });
    });
    const sw = [1, 2, 3, 4, 5].map((l) => `var(--seq${l})`);
    const scale = h("div", { class: "scale" }, div ? h("i", { style: { background: "color-mix(in oklab, var(--neg) 70%, var(--panel))" } }) : null, div ? h("span", null, o.lowNeg || "Loss") : null,
      h("span", null, div ? f(0) : o.low || f(lo)), sw.map((c) => h("i", { style: { background: c } })), h("span", null, o.high || f(div ? pmax : hi)));
    body.append(h("div", { class: "k-hm-w" }, grid), scale);
  }

  /** box plots, one row per group on a shared x axis: whiskers min..max, box q1..q3, median line, mean dot.
      box(el, [{label, values:[n]}], {fmt, label, mark:{value, label}}) */
  function box(el, groups, o = {}) {
    const f = o.fmt || fmt.num;
    const G = groups.map((g) => ({ ...g, st: statsOf(g.values || []) })).filter((g) => g.st);
    const body = frame(el, { label: o.label, table: () => ({ cols: [{ label: "Group" }, ...["n", "Min", "Q1", "Median", "Q3", "Max", "Mean"].map((x) => ({ label: x, n: true }))],
      rows: G.map((g) => [g.label, String(g.st.n), f(g.st.min), f(g.st.q1), f(g.st.median), f(g.st.q3), f(g.st.max), f(g.st.mean)]) }) });
    mount(body, () => {
      body.replaceChildren();
      if (!G.length) { body.append(h("p", { class: "muted" }, "Nothing to plot.")); return; }
      const W = W0(body), rowH = 34, lw = Math.min(150, Math.max(70, W * 0.24)), mt = 8, mb = 24, H = mt + mb + G.length * rowH;
      const lo0 = Math.min(...G.map((g) => g.st.min), ok(o.mark?.value) ? +o.mark.value : Infinity), hi0 = Math.max(...G.map((g) => g.st.max), ok(o.mark?.value) ? +o.mark.value : -Infinity);
      const tk = UI.charts.ticks(lo0, hi0, 5), x0 = tk[0], x1 = tk[tk.length - 1], mr = 14;
      const X = (v) => lw + ((v - x0) / (x1 - x0 || 1)) * (W - lw - mr);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": o.label || "Box plots" });
      for (const t of tk) { svg.append(s("line", { class: "gridline", x1: X(t), x2: X(t), y1: mt, y2: H - mb })); xLabel(svg, X(t), H - 6, f(t)); }
      if (o.mark && ok(o.mark.value)) vmark(svg, X(+o.mark.value), mt - 4, H - mb, null, "mk");
      G.forEach((g, i) => {
        const cy = mt + i * rowH + rowH / 2, S0 = g.st, bh = 14;
        svg.append(s("text", { class: "k-xl k-bxl", x: lw - 10, y: cy + 4, "text-anchor": "end" }, String(g.label).length > 22 ? String(g.label).slice(0, 21) + "…" : g.label));
        const grp = s("g", { class: "k-box" },
          s("line", { class: "k-wh", x1: X(S0.min), x2: X(S0.max), y1: cy, y2: cy }),
          s("line", { class: "k-wh", x1: X(S0.min), x2: X(S0.min), y1: cy - 5, y2: cy + 5 }), s("line", { class: "k-wh", x1: X(S0.max), x2: X(S0.max), y1: cy - 5, y2: cy + 5 }),
          s("rect", { class: "k-bx", x: X(S0.q1), y: cy - bh / 2, width: Math.max(1, X(S0.q3) - X(S0.q1)), height: bh, rx: 3 }),
          s("line", { class: "k-md", x1: X(S0.median), x2: X(S0.median), y1: cy - bh / 2, y2: cy + bh / 2 }),
          s("circle", { class: "k-mn", cx: X(S0.mean), cy, r: 3 }));
        const hit = s("rect", { x: 0, y: cy - rowH / 2, width: W, height: rowH, fill: "transparent", tabindex: "0", "aria-label": `${g.label}: median ${f(S0.median)}` });
        const show = (e) => { grp.classList.add("hot"); const r = hit.getBoundingClientRect(); tip.show(tip.rows(g.label, [{ value: f(S0.median), name: "median", color: "var(--pos)" }, { value: `${f(S0.q1)} – ${f(S0.q3)}`, name: "middle half", color: "transparent" },
          { value: `${f(S0.min)} – ${f(S0.max)}`, name: "range", color: "transparent" }, { value: f(S0.mean), name: "mean", color: "transparent" }, { value: String(S0.n), name: "count", color: "transparent" }]), e?.clientX ?? r.left + lw, e?.clientY ?? r.top); };
        hit.addEventListener("pointermove", show); hit.addEventListener("focus", () => show());
        hit.addEventListener("pointerleave", () => { grp.classList.remove("hot"); tip.hide(); }); hit.addEventListener("blur", () => { grp.classList.remove("hot"); tip.hide(); });
        svg.append(grp, hit);
      });
      if (o.mark && o.mark.label) svg.append(s("text", { class: "mk-l", x: X(+o.mark.value) + 5, y: H - mb - 4 }, o.mark.label));
      body.append(svg);
    });
  }

  /** bubble scatter, "profit and loss by size": x and y as scatter, size = |size| (e.g. profit), colour = profit or loss,
      quadrant lines (hline, vline) with quadrant names. bubble(el, [{x, y, size, label, tone, id, extra}], {xFmt, yFmt, sizeFmt,
      xLabel, yLabel, sizeLabel, hline, vline, quads:[tl, tr, bl, br], logX, height, onClick}) */
  function bubble(el, pts, o = {}) {
    const sf = o.sizeFmt || fmt.num;
    return scatter(el, pts.map((p) => ({ ...p, r: Math.abs(+p.size || 0), extra: [...(p.extra || []), ...(ok(p.size) ? [{ value: sf(p.size), name: o.sizeLabel || "size", color: "transparent" }] : [])] })),
      { rMax: 22, bubble: true, height: 320, legend: o.legend || [{ name: "Makes money", color: "var(--pos)" }, { name: "Loses money", color: "var(--neg)" }, { name: `Size = ${o.sizeLabel || "size"}`, color: "transparent", kind: "ring" }], ...o });
  }

  /** pie: donut drawn solid (shares of a whole, up to 5 parts, legend with values and shares) */
  const pie = (el, parts, o = {}) => donut(el, parts, { ...o, pie: true });

  /** trend: daily values as quiet columns, a rolling average line (window days) and a band of ±1 standard deviation
      around it. trend(el, [{x: iso, y}], {window = 7, yFmt, name, label, height, marks:[{y, label}], band = true}) */
  function trend(el, pts, o = {}) {
    const P = pts.filter((p) => ok(p.y)).map((p) => ({ ...p, y: +p.y })).sort((a, b) => (a.x < b.x ? -1 : 1));
    const n = o.window || 7, f = o.yFmt || fmt.num, name = o.name || "Daily", avgName = `${n}-day average`;
    const R = P.map((p, i) => { const w = P.slice(Math.max(0, i - n + 1), i + 1).map((q) => q.y); const st = statsOf(w); return { ...p, avg: st.mean, sd: w.length > 2 ? st.sd : 0, full: w.length >= n }; });
    const pl = !!o.pl, barC = pl ? "var(--pos)" : "var(--violet-soft)", lineC = pl ? "var(--accent)" : "var(--violet)";   // pl: a profit/loss series stays green/red
    const legend = [{ name, color: barC }, { name: avgName, color: lineC, kind: "line" }];
    if (o.band !== false) legend.push({ name: "±1 sd", kind: "band" });
    const body = frame(el, { label: o.label, legend, table: () => ({ cols: [{ label: "Day" }, { label: name, n: true }, { label: avgName, n: true }], rows: R.map((r) => [fmt.date(r.x), f(r.y), f(r.avg)]) }) }); el.classList.toggle("pl", pl);
    mount(body, () => {
      body.replaceChildren();
      if (!R.length) { body.append(h("p", { class: "muted" }, "No days in this range.")); return; }
      const W = W0(body), H = o.height || 260;
      const all = R.flatMap((r) => [r.y, r.avg + r.sd, r.avg - r.sd]).concat((o.marks || []).map((m) => +m.y));
      const tk = yTicks(Math.min(0, ...all), Math.max(0, ...all)), lo = tk[0], hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => f(v).length)) * 6.6 + 10, mr = 12, mt = 12, mb = 26;
      const step = (W - ml - mr) / R.length, bw = clamp(step - 2, 1, 14);
      const X = (i) => ml + i * step + step / 2, Y = (v) => mt + (1 - (v - lo) / (hi - lo || 1)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", tabindex: "0", "aria-label": o.label || `${name} with ${avgName}` });
      axisY(svg, tk, Y, ml, W, mr, f);
      if (o.band !== false && R.length > 2) {
        const up = R.map((r, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(r.avg + r.sd).toFixed(1)}`).join("");
        const dn = R.slice().reverse().map((r, k) => `L${X(R.length - 1 - k).toFixed(1)} ${Y(r.avg - r.sd).toFixed(1)}`).join("");
        svg.append(s("path", { class: "k-band", d: up + dn + "Z" }));
      }
      const y0 = Y(0);
      R.forEach((r, i) => svg.append(s("path", { class: ["k-tcol", r.y < 0 && "neg"].filter(Boolean).join(" "), d: barPath(X(i) - bw / 2, y0, Y(r.y), bw, Math.min(2, bw / 2)) })));
      svg.append(s("line", { class: "k-base", x1: ml, x2: W - mr, y1: y0, y2: y0 }));
      svg.append(s("path", { class: "k-avg", d: R.map((r, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(r.avg).toFixed(1)}`).join("") }));
      for (const m of o.marks || []) { svg.append(s("line", { class: "mk", x1: ml, x2: W - mr, y1: Y(+m.y), y2: Y(+m.y) })); if (m.label) svg.append(s("text", { class: "mk-l", x: W - mr, y: Y(+m.y) - 6, "text-anchor": "end" }, m.label)); }
      const ax = s("g", { class: "axis" }), every = Math.max(1, Math.ceil(R.length / Math.max(2, Math.floor((W - ml - mr) / 80))));
      R.forEach((r, i) => { if (i % every === 0 || i === R.length - 1) { if (i !== R.length - 1 && R.length - 1 - i < every * 0.6) return; ax.append(s("text", { x: X(i), y: H - 6, "text-anchor": i === 0 ? "start" : i === R.length - 1 ? "end" : "middle" }, fmt.date(r.x))); } });
      svg.append(ax);
      const hair = s("line", { class: "hair", y1: mt, y2: H - mb, style: "display:none" }), dot = s("circle", { class: "k-avgdot", r: 4, style: "display:none" });
      const hit = s("rect", { class: "hit", x: ml, y: 0, width: W - ml - mr, height: H });
      svg.append(hair, dot, hit);
      let cur = -1;
      const at = (i, cx, cy) => {
        cur = clamp(i, 0, R.length - 1); const r = R[cur], px = X(cur);
        hair.setAttribute("x1", px); hair.setAttribute("x2", px); hair.style.display = ""; dot.setAttribute("cx", px); dot.setAttribute("cy", Y(r.avg)); dot.style.display = "";
        const b = svg.getBoundingClientRect(), k = b.width / W;
        tip.show(tip.rows(`${fmt.weekday(r.x)} ${fmt.date(r.x)}`, [{ value: f(r.y), name, color: r.y < 0 ? "var(--neg)" : barC }, { value: f(r.avg), name: avgName, color: lineC },
          ...(o.band !== false && r.sd ? [{ value: `${f(r.avg - r.sd)} – ${f(r.avg + r.sd)}`, name: "±1 sd", color: "transparent" }] : [])]), cx ?? b.left + px * k, cy ?? b.top + mt * k);
      };
      hit.addEventListener("pointermove", (e) => { const b = svg.getBoundingClientRect(); at(Math.floor(((e.clientX - b.left) * (W / b.width) - ml) / step), e.clientX, e.clientY); });
      hit.addEventListener("pointerleave", () => { hair.style.display = "none"; dot.style.display = "none"; tip.hide(); });
      svg.addEventListener("keydown", (e) => { if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); at((cur < 0 ? R.length - 1 : cur) + (e.key === "ArrowRight" ? 1 : -1)); } });
      svg.addEventListener("blur", () => { hair.style.display = "none"; dot.style.display = "none"; tip.hide(); });
      body.append(svg);
    });
    return R;
  }

  /** small multiples: one mini line per item on a shared y scale (compare shapes, not just totals).
      multiples(el, [{title, points:[{x, y}], value?, delta?, good?}], {yFmt, shared = true, height = 64, min = 180}) */
  function multiples(el, items, o = {}) {
    const f = o.yFmt || fmt.num;
    const I0 = items.map((it) => ({ ...it, pts: (it.points || []).filter((p) => ok(p.y)).map((p) => ({ ...p, y: +p.y })) })).filter((it) => it.pts.length);
    const all = I0.flatMap((it) => it.pts.map((p) => p.y));
    const g = h("div", { class: "k-sm", style: { "--min": (o.min || 180) + "px" } });
    if (!I0.length) { el.replaceChildren(h("p", { class: "muted" }, "Nothing to plot.")); return; }
    const glo = Math.min(0, ...all), ghi = Math.max(...all);
    for (const it of I0) {
      const lo = o.shared === false ? Math.min(...it.pts.map((p) => p.y)) : glo, hi = o.shared === false ? Math.max(...it.pts.map((p) => p.y)) : ghi;
      const W = 200, H = o.height || 64, X = (i) => (i / Math.max(1, it.pts.length - 1)) * W, Y = (v) => 4 + (1 - (v - lo) / (hi - lo || 1)) * (H - 8);
      const d = it.pts.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(p.y).toFixed(1)}`).join("");
      const svg = s("svg", { class: "k-smg", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": `${it.title}: last ${f(it.pts[it.pts.length - 1].y)}` },
        lo < 0 && hi > 0 ? s("line", { class: "k-smz", x1: 0, x2: W, y1: Y(0), y2: Y(0) }) : null,
        s("path", { class: "k-sma", d: `${d}L${W} ${Y(Math.max(lo, 0))}L0 ${Y(Math.max(lo, 0))}Z` }), s("path", { class: "k-sml", d }));
      svg.addEventListener("pointermove", (e) => { const r = svg.getBoundingClientRect(), i = clamp(Math.round(((e.clientX - r.left) / r.width) * (it.pts.length - 1)), 0, it.pts.length - 1), p = it.pts[i];
        tip.show(tip.rows(`${it.title} · ${typeof p.x === "string" && /^\d{4}-/.test(p.x) ? fmt.date(p.x) : p.x}`, [{ value: f(p.y), color: "var(--c1)" }]), e.clientX, r.top); });
      svg.addEventListener("pointerleave", () => tip.hide());
      g.append(h("div", { class: "k-smi" }, h("div", { class: "k-smh" }, h("span", null, it.title), h("b", { class: "num" }, it.value ?? f(it.pts[it.pts.length - 1].y)), ok(it.delta) ? delta(it.delta, it.good || "up") : null), svg));
    }
    el.replaceChildren(g);
    return g;
  }

  /** K.chart(el, {key, catalog:[{id, name, points:[{x,y}], fmt?, color?}], defaults?:[id], max = 3, ...line opts}) -> {redraw}
      A line chart the person can change (PRD 25): "Edit chart" lists every line it can draw; they tick up to `max`.
      The choice is saved per person in prefs.charts[key]. Lines with no points are left out of the list. */
  function chart(el, { key, catalog = [], defaults, max = 3, ...o } = {}) {
    const ck = normMetricKey(key || "chart");
    const items = (catalog || []).filter((c) => c && c.id && (c.points || []).some((p) => ok(p.y)));
    const byId = new Map(items.map((c) => [String(c.id), c]));
    const cap = Math.max(1, Math.min(6, +max || 3));
    let def = (Array.isArray(defaults) ? defaults.map(String) : []).filter((id) => byId.has(id)).slice(0, cap);
    if (!def.length) def = items.slice(0, 1).map((c) => String(c.id));
    const chosen = () => {
      const v = (prefs.get("charts") || {})[ck];
      const s0 = Array.isArray(v) ? v.filter((id) => byId.has(id)).slice(0, cap) : [];
      return s0.length ? s0 : def;
    };
    const plot = h("div", { class: "k-chart-plot" });
    const menu = h("div", { class: "k-chart-menu", role: "group", "aria-label": "Lines to show" });
    const edit = h("details", { class: "k-chart-edit" },
      h("summary", { class: "btn line sm" }, html(SLIDERS_ICO), h("span", null, "Edit chart")), menu);
    const wrap = h("div", { class: "k-chart" }, items.length > 1 ? h("div", { class: "k-chart-bar" }, edit) : null, plot);
    function save(ids) {
      const map = { ...(prefs.get("charts") || {}) };
      if (ids.length && ids.join() !== def.join()) map[ck] = ids; else delete map[ck];
      prefs.set({ charts: map });
      draw();
    }
    function drawMenu(ids) {
      menu.replaceChildren(
        h("div", { class: "k-chart-mh" }, `Show up to ${cap}`),
        ...items.map((c) => {
          const id = String(c.id), on = ids.includes(id);
          const box = h("input", { type: "checkbox", checked: on, disabled: !on && ids.length >= cap,
            onchange: () => save(on ? ids.filter((x) => x !== id) : [...ids, id]) });
          if (on && ids.length === 1) box.disabled = true;   // always one line
          return h("label", { class: "k-chart-opt" }, box, h("span", null, c.name));
        }),
        h("button", { type: "button", class: "btn text sm", onclick: () => save([]) }, "Reset"));
    }
    function draw() {
      const ids = chosen();
      drawMenu(ids);
      if (!ids.length) { plot.replaceChildren(h("p", { class: "muted" }, "Nothing to plot.")); return; }
      UI.charts.line(plot, ids.map((id) => { const c = byId.get(id); return { name: c.name, points: c.points, fmt: c.fmt, color: c.color, area: ids.length === 1 }; }),
        { ...o, yFmt: byId.get(ids[0]).fmt || o.yFmt });   // the left axis speaks the first line's units
    }
    edit.addEventListener("keydown", (e) => { if (e.key === "Escape") { edit.open = false; edit.querySelector("summary").focus(); } });
    document.addEventListener("pointerdown", function away(e) {
      if (!wrap.isConnected) { document.removeEventListener("pointerdown", away); return; }
      if (edit.open && !edit.contains(e.target)) edit.open = false;
    });
    el.replaceChildren(wrap);
    draw();
    return { redraw: draw };
  }

  const toast = (...a) => UI.toast(...a);
  const charts = Object.assign({}, UI.charts, { vbars, stacked, waterfall, donut, bullet, calendar, scatter, hist, heatmap, box, bubble, pie, trend, multiples });

  /* ------------------------------------------------------------------ Premium Linear-grade custom Select
     Transparently upgrades every native <select> in the console into a rounded, glassmorphic, keyboard-accessible
     popover menu while keeping the real <select> synced underneath so all existing listeners and tests work unchanged. */
  const CHEV_SVG = '<svg class="k-sel-chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
  const CHK_SVG = '<svg class="k-sel-chk" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5 9.5 17 19 7.5"/></svg>';
  let openSelMenu = null;
  function closeSelMenu(returnFocus = false) {
    if (!openSelMenu) return;
    const { menu, btn, onKey, onDown, onScroll } = openSelMenu;
    openSelMenu = null;
    btn.setAttribute("aria-expanded", "false");
    btn.classList.remove("open");
    document.removeEventListener("keydown", onKey, true);
    document.removeEventListener("pointerdown", onDown, true);
    window.removeEventListener("scroll", onScroll, true);
    window.removeEventListener("resize", onScroll);
    menu.remove();
    if (returnFocus && btn.isConnected) btn.focus({ preventScroll: true });
  }
  window.addEventListener("hashchange", () => closeSelMenu(false));

  function enhanceSelect(sel) {
    if (!sel || sel.tagName !== "SELECT" || sel.multiple || sel.size > 1) return;
    if (sel.dataset.kSel === "1" || sel.dataset.nativeSelect === "1") return;
    if (sel.closest(".k-sel-wrap")) return;
    sel.dataset.kSel = "1";

    const wrap = document.createElement("span");
    wrap.className = "k-sel-wrap";
    if (sel.classList.contains("la-sel") || sel.classList.contains("dp-sel")) wrap.classList.add("k-sel-full");
    if (sel.classList.contains("sm") || sel.classList.contains("pn-dim") || sel.classList.contains("la-drafts")) wrap.classList.add("k-sel-sm");
    if (sel.classList.contains("pn-dim")) wrap.classList.add("k-sel-dim");
    if (sel.classList.contains("crumb-sel")) wrap.classList.add("k-sel-crumb");
    if (sel.classList.contains("la-drafts")) wrap.classList.add("k-sel-drafts");

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "k-sel-btn";
    btn.setAttribute("aria-haspopup", "listbox");
    btn.setAttribute("aria-expanded", "false");
    if (sel.getAttribute("aria-label")) btn.setAttribute("aria-label", sel.getAttribute("aria-label"));
    const lbl = document.createElement("span");
    lbl.className = "k-sel-lbl";
    const ic = document.createElement("span");
    ic.className = "k-sel-ic";
    ic.innerHTML = CHEV_SVG;
    btn.append(lbl, ic);

    const sync = () => {
      const opt = sel.options[sel.selectedIndex] || sel.options[0];
      lbl.textContent = opt ? opt.textContent : "";
      btn.disabled = !!sel.disabled;
      wrap.hidden = !!sel.hidden;
    };

    sel.parentNode.insertBefore(wrap, sel);
    sel.classList.add("k-nat-sel");
    sel.tabIndex = -1;
    sel.setAttribute("aria-hidden", "true");
    wrap.append(sel, btn);
    sync();

    sel.addEventListener("change", sync);
    // Keep trigger in sync if options or disabled/hidden attributes change dynamically
    const mo = new MutationObserver(sync);
    mo.observe(sel, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled", "hidden"] });

    // Intercept programmatic sel.value = ... assignments cleanly
    const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
    if (desc && desc.set && desc.get) {
      try {
        Object.defineProperty(sel, "value", {
          configurable: true,
          get() { return desc.get.call(this); },
          set(v) { desc.set.call(this, v); sync(); },
        });
      } catch (e) { /* non-configurable in strict env */ }
    }

    const open = () => {
      if (btn.disabled) return;
      if (openSelMenu && openSelMenu.btn === btn) { closeSelMenu(true); return; }
      closeSelMenu(false);
      sync();
      const opts = Array.from(sel.options);
      if (!opts.length) return;
      const menu = document.createElement("div");
      menu.className = "k-sel-menu";
      menu.setAttribute("role", "listbox");
      if (sel.getAttribute("aria-label")) menu.setAttribute("aria-label", sel.getAttribute("aria-label"));

      let active = Math.max(0, sel.selectedIndex);
      // long lists (more than 8 options, or data-search="1") get a search box at the top: type to narrow
      let search = null;
      if ((opts.length > 8 && sel.dataset.search !== "0") || sel.dataset.search === "1") {
        search = document.createElement("input");
        search.type = "search";
        search.className = "k-sel-q";
        search.placeholder = "Search";
        search.setAttribute("aria-label", "Search the options");
        search.autocomplete = "off";
        menu.append(search);
      }
      const rows = opts.map((o, idx) => {
        const it = document.createElement("button");
        it.type = "button";
        it.className = "k-sel-opt";
        it.setAttribute("role", "option");
        it.setAttribute("aria-selected", String(idx === sel.selectedIndex));
        if (o.disabled) it.disabled = true;
        if (o.title) it.title = o.title;
        const chk = document.createElement("span");
        chk.className = "k-sel-c";
        chk.innerHTML = idx === sel.selectedIndex ? CHK_SVG : "";
        const txt = document.createElement("span");
        txt.className = "k-sel-t";
        txt.textContent = o.textContent;
        it.append(chk, txt);
        it.addEventListener("pointerenter", () => { if (!o.disabled) { active = idx; paintActive(); } });
        it.addEventListener("click", (ev) => {
          ev.stopPropagation();
          if (o.disabled) return;
          const prev = sel.selectedIndex;
          sel.selectedIndex = idx;
          sync();
          closeSelMenu(true);
          if (prev !== idx) {
            sel.dispatchEvent(new Event("input", { bubbles: true }));
            sel.dispatchEvent(new Event("change", { bubbles: true }));
          }
        });
        menu.append(it);
        return it;
      });

      const paintActive = () => {
        rows.forEach((r, i) => r.classList.toggle("hi", i === active));
        if (rows[active]) rows[active].scrollIntoView({ block: "nearest" });
      };
      const usable = (i) => rows[i] && !rows[i].hidden && !rows[i].disabled;
      const step = (d) => { for (let n = 1; n <= rows.length; n++) { const i = (active + d * n + rows.length * 2) % rows.length; if (usable(i)) { active = i; break; } } paintActive(); };
      if (search) {
        search.addEventListener("input", () => {
          const q = search.value.trim().toLowerCase();
          rows.forEach((r, i) => { r.hidden = !!q && !opts[i].textContent.toLowerCase().includes(q); });
          const first = rows.findIndex((r, i) => usable(i));
          if (first >= 0) { active = first; paintActive(); }
        });
      }

      document.body.append(menu);
      const br = btn.getBoundingClientRect();
      const mw = Math.max(br.width, 176);
      menu.style.minWidth = `${Math.min(mw, window.innerWidth - 20)}px`;
      menu.style.maxWidth = `${Math.min(Math.max(mw, 280), window.innerWidth - 20)}px`;
      const mr = menu.getBoundingClientRect();
      const spaceBelow = window.innerHeight - br.bottom - 12;
      const spaceAbove = br.top - 12;
      const flip = spaceBelow < Math.min(mr.height, 240) && spaceAbove > spaceBelow;
      const left = clamp(br.left, 10, window.innerWidth - mr.width - 10);
      const top = flip ? Math.max(10, br.top - mr.height - 6) : Math.min(window.innerHeight - mr.height - 10, br.bottom + 6);
      menu.style.left = `${left}px`;
      menu.style.top = `${top}px`;
      if (flip) menu.classList.add("flip");
      btn.setAttribute("aria-expanded", "true");
      btn.classList.add("open");
      paintActive();

      const onKey = (e) => {
        const inQ = search && e.target === search;
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeSelMenu(true); }
        else if (e.key === "ArrowDown") { e.preventDefault(); step(1); }
        else if (e.key === "ArrowUp") { e.preventDefault(); step(-1); }
        else if (inQ && (e.key === " " || e.key === "Home" || e.key === "End")) { /* typing in the search box */ }
        else if (e.key === "Home") { e.preventDefault(); active = 0; paintActive(); }
        else if (e.key === "End") { e.preventDefault(); active = rows.length - 1; paintActive(); }
        else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); usable(active) && rows[active].click(); }
        else if (e.key === "Tab") { closeSelMenu(false); }
      };
      const onDown = (e) => { if (!menu.contains(e.target) && !btn.contains(e.target)) closeSelMenu(false); };
      const onScroll = (e) => { if (!e || (e.target !== menu && !menu.contains(e.target))) closeSelMenu(false); };
      document.addEventListener("keydown", onKey, true);
      document.addEventListener("pointerdown", onDown, true);
      window.addEventListener("scroll", onScroll, true);
      window.addEventListener("resize", onScroll);
      openSelMenu = { menu, btn, onKey, onDown, onScroll };
      if (search) search.focus({ preventScroll: true });
    };

    btn.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); open(); });
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); }
    });
  }

  function enhanceAllSelects(node) {
    if (!node || !(node instanceof Element)) return;
    if (node.tagName === "SELECT") enhanceSelect(node);
    const list = node.querySelectorAll ? node.querySelectorAll("select:not([data-k-sel])") : [];
    for (const s of list) enhanceSelect(s);
  }
  if ("MutationObserver" in window) {
    const startSelObs = () => {
      if (!document.body) return;
      enhanceAllSelects(document.body);
      new MutationObserver((recs) => {
        for (const r of recs) for (const n of r.addedNodes) if (n.nodeType === 1) enhanceAllSelects(n);
      }).observe(document.body, { childList: true, subtree: true });
    };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", startSelObs);
    else startSelObs();
  }

  /* Unified 1-click quick timeframe bar shared across Overview, Founder, Profit, etc., synced 2-way with the top-right global Date Picker. */
  const QUICK_RANGE_PRESETS = [
    ["today", "Today"],
    ["yesterday", "Yesterday"],
    ["7d", "7d"],
    ["14d", "14d"],
    ["30d", "30d"],
    ["this_month", "This month"],
    ["last_month", "Last month"],
    ["max", "All time"],
  ];
  const QREF_ICO = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12a9 9 0 1 1-2.6-6.4L21 8"/><path d="M21 3v5h-5"/></svg>';
  const QCARET_ICO = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10l5 5 5-5"/></svg>';

  function quickRangeBar(ctx, { metaText = null, refreshedAt = null, showRefresh = true } = {}) {
    if (refreshedAt && UI.reportSyncTime) UI.reportSyncTime(refreshedAt);
    const r = (ctx && ctx.range) || {};
    const cur = r.preset || "30d";
    const rd = r.live && r.asked ? r.asked : r;
    const isCustom = !QUICK_RANGE_PRESETS.some(([id]) => id === cur);
    const pills = h("div", { class: "seg sm k-qseg", role: "group", "aria-label": "Quick date range" },
      QUICK_RANGE_PRESETS.map(([id, label]) => h("button", {
        type: "button",
        "aria-pressed": String(cur === id),
        onclick: () => { if (cur !== id && UI.setRange) UI.setRange(id); },
      }, label)),
      isCustom && rd.from && rd.to ? h("button", {
        type: "button",
        "aria-pressed": "true",
        class: "k-qseg-custom",
        title: "Click to change custom range",
        onclick: () => { const b = document.querySelector("#range .dp-btn"); if (b) b.click(); },
      }, rd.from === rd.to ? fmt.date(rd.from) : fmt.range(rd.from, rd.to)) : null);
    let spanText = metaText;
    if (!spanText && rd.from && rd.to) {
      spanText = rd.from === rd.to
        ? fmt.date(rd.from, { year: true })
        : `${fmt.range(rd.from, rd.to)} (${UI.dates.days(rd.from, rd.to)}d)`;
    }
    const isLive = Boolean(spanText && /^Live\b/i.test(spanText));
    const right = h("div", { class: "k-qright" });
    if (spanText) {
      right.append(h("span", { class: ["k-qmeta", "num", isLive && "is-live"] },
        isLive ? h("i", { class: "k-qdot", "aria-hidden": "true" }) : null,
        spanText));
    }

    let bar = null;
    if (showRefresh && typeof UI.refreshLive === "function") {
      const timeEl = h("span", { class: "k-qtime num" });
      const refLbl = h("span", null, "Refresh");
      const refBtn = h("button", {
        type: "button",
        class: "btn line sm k-qref",
        onclick: () => UI.refreshLive({ full: false }),
      }, h("span", { class: "k-qref-ic", html: QREF_ICO }), refLbl);

      let menu = null;
      const refWrap = h("div", { class: "k-qref-wrap" });
      const closeMenu = () => { if (menu) { menu.remove(); menu = null; moreBtn.setAttribute("aria-expanded", "false"); } };
      const moreBtn = h("button", {
        type: "button",
        class: "btn line sm k-qref-more",
        "aria-label": "Refresh options",
        "aria-haspopup": "menu",
        "aria-expanded": "false",
        onclick: (ev) => {
          ev.stopPropagation();
          if (menu) return closeMenu();
          menu = h("div", { class: "k-qref-menu", role: "menu" },
            h("button", { type: "button", role: "menuitem", onclick: () => { closeMenu(); UI.refreshLive({ full: false }); } },
              h("span", null, "Refresh live data"), h("small", null, "Today's Meta & store numbers")),
            h("button", { type: "button", role: "menuitem", onclick: () => { closeMenu(); UI.refreshLive({ full: true }); } },
              h("span", null, "Full sync"), h("small", null, "All days, Meta, store & COGS")));
          refWrap.append(menu);
          moreBtn.setAttribute("aria-expanded", "true");
          const onOut = (e) => { if (menu && !refWrap.contains(e.target)) { closeMenu(); document.removeEventListener("pointerdown", onOut, true); } };
          document.addEventListener("pointerdown", onOut, true);
        },
      }, h("span", { html: QCARET_ICO }));
      refWrap.append(refBtn, moreBtn);

      const barLine = h("div", { class: "k-load-line k-load-line--bot", "aria-hidden": "true" });
      const syncUi = () => {
        const s = UI.getSyncState ? UI.getSyncState() : null;
        if (!s) return;
        timeEl.textContent = s.label || "";
        timeEl.title = s.tip || "";
        refBtn.disabled = !!s.running;
        moreBtn.disabled = !!s.running;
        refBtn.classList.toggle("is-spinning", !!s.running);
        refLbl.textContent = s.running ? (s.stage ? `Refreshing ${s.stage}…` : "Refreshing…") : "Refresh";
        barLine.classList.toggle("is-on", !!s.running);
      };
      syncUi();
      const onSync = () => {
        if (!bar || !bar.isConnected) { removeEventListener("aib:sync-state", onSync); return; }
        syncUi();
      };
      addEventListener("aib:sync-state", onSync);
      const tick = setInterval(() => {
        if (!bar || !bar.isConnected) { clearInterval(tick); return; }
        syncUi();
      }, 30000);

      right.append(timeEl, refWrap);
      bar = h("div", { class: "k-qbar", style: { position: "relative", overflow: "hidden" } }, pills, right, barLine);
      return bar;
    }

    bar = h("div", { class: "k-qbar" }, pills, right);
    return bar;
  }

  /* ------------------------------------------------------------------ Progressive disclosure primitives
     K.disclose({ summary, hint?, meta?, open = false, body, cls?, id? }) -> <details class="k-disclose">
     K.nextStep({ kicker?, title, hint?, action?, secondary?, done = false, cls? }) -> focused 1-action card
     K.menuBtn({ label = "More", items, kind = "line", cls? }) -> compact popover menu button */
  const DISC_CHEV = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';

  function disclose({ summary, hint, meta, open = false, body, cls = "", id = null } = {}) {
    const content = h("div", { class: "k-disc-body" });
    if (typeof body === "function") body(content);
    else if (Array.isArray(body)) content.append(...body.filter(Boolean));
    else if (body) content.append(body);
    const det = h("details", { class: ["k-disclose", cls], open: open || null, id: id || null },
      h("summary", { class: "k-disc-sum" },
        h("span", { class: "k-disc-ic", html: DISC_CHEV }),
        h("span", { class: "k-disc-copy" },
          h("b", null, summary || "More options"),
          hint ? h("small", null, hint) : null),
        meta ? h("span", { class: "k-disc-meta" }, meta) : null),
      content);
    return det;
  }

  function nextStep({ kicker, title, hint, action, secondary, done = false, cls = "" } = {}) {
    let primaryEl = null;
    if (action) {
      if (action instanceof Node) primaryEl = action;
      else if (action.href) primaryEl = h("a", { class: "btn primary", href: action.href }, action.label);
      else primaryEl = h("button", { type: "button", class: "btn primary", onclick: action.onClick }, action.label);
    }
    let secEl = null;
    if (secondary) {
      if (secondary instanceof Node) secEl = secondary;
      else if (secondary.href) secEl = h("a", { class: "btn line", href: secondary.href }, secondary.label);
      else secEl = h("button", { type: "button", class: "btn line", onclick: secondary.onClick }, secondary.label);
    }
    return h("section", { class: ["k-next", done && "is-done", cls] },
      h("div", { class: "k-next-copy" },
        kicker ? h("div", { class: "k-next-kick" }, h("i", { "aria-hidden": "true" }), h("span", null, kicker)) : null,
        h("h3", null, title || ""),
        hint ? h("p", null, hint) : null),
      (primaryEl || secEl) ? h("div", { class: "k-next-acts" }, primaryEl, secEl) : null);
  }

  let openMenuPop = null;
  function closeMenuPop(refocus = false) {
    if (!openMenuPop) return;
    const { pop, btn, onDown, onKey, onScroll } = openMenuPop;
    openMenuPop = null;
    btn.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", onDown, true);
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("scroll", onScroll, true);
    window.removeEventListener("resize", onScroll);
    pop.remove();
    if (refocus && btn.isConnected) btn.focus({ preventScroll: true });
  }
  window.addEventListener("hashchange", () => closeMenuPop(false));

  function menuBtn({ label = "More", items = [], kind = "line", size = "sm", cls = "", dots = false, title } = {}) {
    const valid = (items || []).filter(Boolean);
    const btn = h("button", {
      type: "button",
      class: ["btn", dots ? "ghost" : kind, size, "k-mbtn", dots && "k-dots", cls],
      "aria-haspopup": "menu",
      "aria-expanded": "false",
      "aria-label": dots ? (title || label || "More actions") : null,
      title: dots ? (title || label || "More actions") : null,
    }, dots ? h("span", { "aria-hidden": "true" }, "⋯") : h("span", null, label), dots ? null : h("span", { class: "k-mbtn-ic", html: QCARET_ICO }));

    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (openMenuPop && openMenuPop.btn === btn) { closeMenuPop(true); return; }
      closeMenuPop(false);
      if (!valid.length) return;
      const pop = h("div", { class: "k-menu-pop", role: "menu" },
        ...valid.map((it) => {
          const row = h("button", {
            type: "button",
            role: "menuitem",
            class: ["k-menu-item", it.danger && "is-danger"],
            disabled: it.disabled || null,
          },
            h("span", { class: "k-menu-lbl" }, it.label),
            it.hint ? h("small", { class: "k-menu-hint" }, it.hint) : null);
          row.addEventListener("click", (e) => {
            e.stopPropagation();
            closeMenuPop(false);
            if (it.onClick) it.onClick(e);
          });
          return row;
        }));
      document.body.append(pop);
      const br = btn.getBoundingClientRect();
      const pr = pop.getBoundingClientRect();
      const left = clamp(br.right - pr.width, 10, Math.max(10, window.innerWidth - pr.width - 10));
      const below = br.bottom + 6;
      const top = below + pr.height <= window.innerHeight - 10 ? below : Math.max(10, br.top - pr.height - 6);
      pop.style.left = `${left}px`;
      pop.style.top = `${top}px`;
      btn.setAttribute("aria-expanded", "true");
      const onDown = (e) => { if (!pop.contains(e.target) && !btn.contains(e.target)) closeMenuPop(false); };
      const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); closeMenuPop(true); } };
      const onScroll = (e) => { if (!e || (e.target !== pop && !pop.contains(e.target))) closeMenuPop(false); };
      document.addEventListener("pointerdown", onDown, true);
      document.addEventListener("keydown", onKey, true);
      window.addEventListener("scroll", onScroll, true);
      window.addEventListener("resize", onScroll);
      openMenuPop = { pop, btn, onDown, onKey, onScroll };
    });
    return btn;
  }

  const K = { prefs, money, word, term, help, tip: tipOn, label, details, disclose, nextStep, menuBtn, rowMenu: (items, title) => menuBtn({ items, dots: true, title }), views, chip, delta, countUp, takeaway, metric, pageInfo, stats, kpi, kpis, metricStrip, openMetricEditor, seg, quickRangeBar, chart,
    emptyState, skeleton, toast, card, layout, rail, appearance, charts, TERMS, enhanceSelect };
  window.K = K;
  UI.kit = K;

  /* boot: apply the browser copy now, then the saved copy from the console (lib.js sets the brand's currency) */
  apply({});
  UI.api("/api/prefs").then((d) => {
    if (!d || !d.prefs || !Object.keys(d.prefs).length) return;
    const before = P; P = merge(P, d.prefs); ls.set(PKEY, JSON.stringify(P)); apply(before);
  }).catch(() => null);
  // the top-bar theme button: keep the person's choice in step with it
  document.addEventListener("click", (e) => {
    if (!e.target.closest || !e.target.closest("#theme")) return;
    setTimeout(() => { const t = root.getAttribute("data-theme"); if (t && t !== P.theme) prefs.set({ theme: t }); }, 0);
  });
})();
