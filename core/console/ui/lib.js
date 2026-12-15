/* Owner console: shared helpers, hand-drawn SVG charts and the app shell. No frameworks, no build step.

   window.UI = { api, fmt, h, s, toast, modal, drawer, info, why, skeleton, empty, charts, colors, campaignColor, icons, dates, tip, hover }
   UI.why(el, {id, label, what, why}) puts a rule's own "what it checks / why it matters" on any rule or check element.
   window.SCREENS = [{ id, label, icon, render(el, ctx), badge?(ctx), about?, when?(state) }]  (each screens/*.js pushes one;
   when(state) false keeps a screen out of the nav and its route, e.g. Founder only for a brand with founder_mode)
   about: one or two plain sentences on what the screen answers; the page header shows it behind an (i) by the title.
   The header also shows a breadcrumb (brand › nav group); the nav groups are GROUPS below (labels in the sidebar).
   ctx = { api, fmt, range: {from, to, days, preset}, brand, go(hash), refreshBadges(), params, impact() }

   Least text: anything explanatory goes behind UI.info(text) -> an accessible (i) button; hover or focus shows the
   text as a tooltip, Escape hides it. Use it beside a label: h("span", null, "Gross profit", UI.info("Meta revenue x ...")).
   UI.drawer({title, sub, tags:[{label, kind}], body(el)}) opens a right-side panel (record detail); returns close().
   UI.modal({title, body(el), actions:[{label, kind, onClick({close, el}) -> false keeps it open}]}) returns close().
   UI.toast(msg, "ok"|"warn"|"err", {action:{label, onClick}}).
   Nav order: lib.js ORDER, in five groups: Today, Ads, Actions, Agent | Profit, Goals, Budget, Simulator, Signals, Lift, Lessons |
   Data, Sources, Input costs, Shipping, Costs | Memory, Learning, Rules, Log, Traces | Settings, People, Setup at the foot. A screen that reads the date range
   sets dates: true (Today, Profit, Costs); every other screen hides the range bar. keywords: "..." widens its Ctrl+K match.
   Wide tables (table.led, table.t, table.costs-table) get data-label on each cell, so under 860px they stack as cards
   (opt out with class "wide", as the warehouse browser and heat tables do). The top bar's
   "₹X/mo on the table" pill comes from GET /api/impact (hidden while that endpoint is missing); ctx.impact() reads it.

   Chart rules (DESIGN.md section 4): one axis (a second, right axis only when two series sit on very different scales), 2px lines, bars <= 24px with 4px rounded data ends, recessive grid,
   hover on everything, a Table view in each chart's corner, text in ink (never in the series colour).
   Colours are CSS variables, so a theme switch repaints marks by itself; charts also redraw on theme and resize. */
(() => {
  "use strict";
  /* Script files that failed to arrive or to run, so a broken screen can say which one (see show()). */
  const LOAD_ERRORS = [];
  addEventListener("error", (ev) => {
    const t = ev.target;
    if (t && t.tagName === "SCRIPT") LOAD_ERRORS.push(`${(t.src || "").split("/").pop()} did not download`);
    else if (ev.filename && /\.js(\?|$)/.test(ev.filename)) LOAD_ERRORS.push(`${ev.filename.split("/").pop()}: ${ev.message}`);
  }, true);

  const NS = "http://www.w3.org/2000/svg";
  const MINUS = "−";
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private window */ } },
  };
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* ------------------------------------------------------------------ formatting (money in the brand's currency)
     One formatter for every screen. The currency comes from GET /api/brand (fmt.setMoney at boot); kit.js passes the
     person's number style. INR reads in lakh and crore (₹45,200, ₹1.2L, ₹3.4Cr, ₹1,23,456) unless the person picked
     thousand and million in Settings; every other currency always reads in thousand, million and billion ($45,200,
     $120K, $1.2M, $3.4B, $123,456). Amounts are never converted. core/engine/currency.py formats the same way. */
  const CUR = { INR: "₹", USD: "$", EUR: "€", GBP: "£", AUD: "A$", CAD: "C$", SGD: "S$", AED: "AED ", JPY: "¥" };
  const UNIT = { INR: "rupee", USD: "dollar", CAD: "dollar", AUD: "dollar", SGD: "dollar", EUR: "euro", GBP: "pound", AED: "dirham", JPY: "yen" };
  const MONEY = { code: "INR", sym: "₹", numbers: "indian" };
  const IN = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
  const US = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
  const intlStyle = () => MONEY.code !== "INR" || MONEY.numbers === "intl";
  const grp = (n) => (intlStyle() ? US : IN).format(n);
  const trim = (x) => (x >= 100 ? String(Math.round(x)) : x.toFixed(1).replace(/\.0$/, ""));
  const sgn = (v, sign) => (v < 0 ? MINUS : sign && v > 0 ? "+" : "");
  /** an amount without sign or symbol: in full under 1L (100,000), then L / Cr, or K / M / B */
  function compactAmt(a) {
    if (Math.round(a) < 1e5) return grp(Math.round(a));
    if (!intlStyle()) return a < 1e7 ? trim(a / 1e5) + "L" : trim(a / 1e7) + "Cr";
    if (a < 1e6) return trim(a / 1e3) + "K";
    if (a < 1e9) return trim(a / 1e6) + "M";
    return trim(a / 1e9) + "B";
  }
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const parts = (iso) => { const [y, m, d] = String(iso).slice(0, 10).split("-").map(Number); return { y, m, d }; };

  const fmt = {
    /** Money, compact: ₹45,200 below 1L, then ₹1.2L, ₹48L, ₹3.4Cr ($45,200, $120K, $1.2M for USD). {sign:true} adds + to gains. Real minus sign. */
    inr(v, { sign = false } = {}) {
      if (!ok(v)) return "—";
      v = +v; const a = Math.abs(v), s = sgn(Math.round(a) === 0 ? 0 : v, sign);
      return s + MONEY.sym + compactAmt(a);
    },
    /** Money in full: ₹1,23,456 with lakh grouping, $123,456 otherwise (tables and edit fields). */
    inrFull(v, { sign = false } = {}) {
      if (!ok(v)) return "—";
      v = +v; return sgn(Math.round(v) === 0 ? 0 : v, sign) + MONEY.sym + grp(Math.round(Math.abs(v)));
    },
    /** The same two under currency-neutral names (new code should use these). */
    money(v, o) { return fmt.inr(v, o); },
    moneyFull(v, o) { return fmt.inrFull(v, o); },
    /** The brand's currency symbol ("₹", "$", "AED ") and code ("INR", "USD"). */
    sym() { return MONEY.sym; },
    currency() { return MONEY.code; },
    /** The currency's one-unit word for help text: "rupee", "dollar", "euro", "pound" (else the code). */
    unit() { return UNIT[MONEY.code] || MONEY.code; },
    /** Text written in ₹ -> the brand's currency; unchanged for an INR brand. "next ₹ earns" -> "next $ earns",
        "₹1.2L" -> "$120K", "₹3Cr" -> "$30M", "₹1,23,456" -> "$123,456", "rupee" -> "dollar". Amounts are not converted. */
    cur(text) {
      if (typeof text !== "string" || MONEY.code === "INR" || !/₹|rupee/i.test(text)) return text;
      const w = UNIT[MONEY.code] || MONEY.code;
      return text
        .replace(/₹\s?(\d[\d,]*(?:\.\d+)?)\s?(L|lakhs?|Cr|crores?)\b/g, (m, n, u) => fmt.inr(parseFloat(n.replace(/,/g, "")) * (/^c/i.test(u) ? 1e7 : 1e5)))
        .replace(/₹\s?(\d[\d,]*)(\.\d+)?/g, (m, i, d) => MONEY.sym + US.format(+i.replace(/,/g, "")) + (d || ""))
        .replace(/₹\s?/g, (m) => MONEY.sym.trim() + (m.length > 1 || MONEY.sym.endsWith(" ") ? " " : ""))
        .replace(/\b([Rr])upee(s?)\b/g, (m, r, s) => (r === "R" ? w.charAt(0).toUpperCase() + w.slice(1) : w) + s);
    },
    /** True when money and counts read in thousand and million (every non-INR brand, or an INR brand set to it). */
    intl() { return intlStyle(); },
    /** setMoney({currency, numbers}): currency from the brand, numbers "indian" | "intl" from the person's prefs. */
    setMoney({ currency, numbers } = {}) {
      if (currency !== undefined) {
        const c = String(currency || "INR").trim().toUpperCase();
        MONEY.code = /^[A-Z]{3}$/.test(c) ? c : "INR";
        MONEY.sym = CUR[MONEY.code] || MONEY.code + " ";
        if (MONEY.code !== "INR") watchCurrency();
      }
      if (numbers !== undefined) MONEY.numbers = numbers === "intl" ? "intl" : "indian";
    },
    /** 5.8×  ({exact:true} gives 5.82×, for tooltips) */
    roas(v, { exact = false } = {}) { return ok(v) ? (+v).toFixed(exact ? 2 : 1).replace(MINUS, "-").replace("-", MINUS) + "×" : "—"; },
    /** 0.123 -> 12.3%, 0.0029 -> 0.29% */
    pct(v, { sign = false } = {}) {
      if (!ok(v)) return "—";
      const p = +v * 100, a = Math.abs(p);
      const t = a < 1 ? a.toFixed(2) : a.toFixed(1).replace(/\.0$/, "");
      return sgn(+t === 0 ? 0 : p, sign) + t + "%";
    },
    /** Counts: 91,600 below 1L, then 12.3L, 3.4Cr (an INR brand); 91,600, then 123K, 1.2M (every other currency) */
    num(v) {
      if (!ok(v)) return "—";
      v = +v; return sgn(v) + compactAmt(Math.abs(v));
    },
    /** Signed change chip text: 0.374 -> +37%, -0.044 -> −4.4% */
    delta(v) {
      if (!ok(v)) return "";
      const p = +v * 100, a = Math.abs(p);
      const t = a < 10 ? a.toFixed(1).replace(/\.0$/, "") : String(Math.round(a));
      return (t === "0" ? "" : p > 0 ? "+" : MINUS) + t + "%";
    },
    /** "26 Nov" ({year:true} adds the year) */
    date(iso, { year = false } = {}) {
      if (!iso) return "—";
      const { y, m, d } = parts(iso);
      return `${d} ${MONTHS[m - 1]}` + (year ? ` ${y}` : "");
    },
    /** "1–26 Nov", "27 Oct–25 Nov", "20 Oct 2025–25 Nov 2026" */
    range(a, b) {
      const x = parts(a), y = parts(b);
      if (x.y !== y.y) return `${fmt.date(a, { year: true })}–${fmt.date(b, { year: true })}`;
      if (x.m === y.m) return `${x.d}–${y.d} ${MONTHS[y.m - 1]}`;
      return `${fmt.date(a)}–${fmt.date(b)}`;
    },
    /** "10:42" */
    time(iso) { const d = new Date(iso); return isNaN(d) ? "—" : d.toTimeString().slice(0, 5); },
    weekday(iso) { const { y, m, d } = parts(iso); return ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][new Date(Date.UTC(y, m - 1, d)).getUTCDay()]; },
  };

  /* A safety net for a brand whose currency is not INR: any fixed word that still says ₹ or "rupee" (older screen code,
     text the server wrote) is rewritten by fmt.cur as it reaches the page, in text and in tooltip-like attributes.
     Typed fields are left alone. It never starts for an INR brand, so those pages are exactly as before. */
  const CUR_ATTRS = ["title", "aria-label", "placeholder", "data-tip", "data-budtip", "data-simtip", "data-label"];
  const CUR_SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "INPUT", "SELECT", "OPTION"]);
  const CUR_RE = /₹|rupee/i;
  let curWatch = null;
  function curFixEl(el) {
    for (const a of CUR_ATTRS) {
      const v = el.getAttribute(a);
      if (v && CUR_RE.test(v)) { const t = fmt.cur(v); if (t !== v) el.setAttribute(a, t); }
    }
  }
  function curFix(node) {
    if (node.nodeType === 3) {
      const p = node.parentNode;
      if (p && !CUR_SKIP.has(p.nodeName) && !p.isContentEditable && CUR_RE.test(node.data)) { const t = fmt.cur(node.data); if (t !== node.data) node.data = t; }
      return;
    }
    if (node.nodeType !== 1 || CUR_SKIP.has(node.nodeName) || node.isContentEditable) return;
    curFixEl(node);
    const walk = document.createTreeWalker(node, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
      if (n.nodeType === 1) { if (!CUR_SKIP.has(n.nodeName)) curFixEl(n); }
      else curFix(n);
    }
  }
  function watchCurrency() {
    if (curWatch || typeof MutationObserver === "undefined" || !document.body) return;
    curWatch = new MutationObserver((recs) => {
      if (MONEY.code === "INR") return;
      for (const r of recs) {
        if (r.type === "childList") r.addedNodes.forEach(curFix);
        else if (r.type === "characterData") curFix(r.target);
        else if (r.type === "attributes" && r.target.nodeType === 1) curFixEl(r.target);
      }
    });
    curWatch.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: CUR_ATTRS });
    curFix(document.body);
  }

  const dates = {
    ms(iso) { const { y, m, d } = parts(iso); return Date.UTC(y, m - 1, d); },
    iso(ms) { return new Date(ms).toISOString().slice(0, 10); },
    add(iso, n) { return dates.iso(dates.ms(iso) + n * 864e5); },
    days(a, b) { return Math.round((dates.ms(b) - dates.ms(a)) / 864e5) + 1; },
    dow(iso) { return (new Date(dates.ms(iso)).getUTCDay() + 6) % 7; }, // Mon = 0
    /** the days an "A vs B" label compares with: vs previous | year | custom (compareDays, below) */
    compare(from, to, vs = "previous", cmpFrom = null, cmpTo = null) { return compareDays(from, to, vs, cmpFrom, cmpTo); },
  };

  /* ------------------------------------------------------------------ DOM */
  function append(el, kids) {
    for (const c of kids.flat(Infinity)) {
      if (c === null || c === undefined || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }
  /** h("div", {class, style:{}, onclick, dataset, html, text, ...attrs}, ...children). Strings become text nodes. "svg:rect" makes SVG. */
  function h(tag, attrs, ...kids) {
    const svg = tag.startsWith("svg:");
    const el = svg ? document.createElementNS(NS, tag.slice(4)) : document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === "class") el.setAttribute("class", Array.isArray(v) ? v.filter(Boolean).join(" ") : v);
        else if (k === "style" && typeof v === "object") {
          for (const [p, x] of Object.entries(v)) if (x !== null && x !== undefined) p.startsWith("--") ? el.style.setProperty(p, x) : (el.style[p] = x);
        } else if (k === "html") el.innerHTML = v;
        else if (k === "text") el.textContent = v;
        else if (k === "dataset") Object.assign(el.dataset, v);
        else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
        else if (v === true) el.setAttribute(k, "");
        else el.setAttribute(k, v);
      }
    }
    return append(el, kids);
  }
  const s = (tag, attrs, ...kids) => h("svg:" + tag, attrs, ...kids);
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  const icons = {
    warn: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5 2.5 20h19z"/><path d="M12 10v4.5M12 17.2v.1"/></svg>',
    check: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>',
    cross: '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>',
    arrow: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    chev: '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
    up: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1.5 11 10H1z"/></svg>',
    down: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 10.5 1 2h10z"/></svg>',
    dot: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="4.5"/></svg>',
    empty: '<svg viewBox="0 0 48 48" aria-hidden="true"><rect x="8" y="10" width="32" height="28" rx="5"/><path d="M8 20h32M16 28h8M16 32h14"/></svg>',
    error: '<svg viewBox="0 0 48 48" aria-hidden="true"><circle cx="24" cy="24" r="16"/><path d="M24 15v11M24 31.5v.5"/></svg>',
  };

  /* ------------------------------------------------------------------ API (deduped in-flight + instant read cache) */
  const WAREHOUSE_RETRY_MS = [350, 850, 1800, 3000];
  const INFLIGHT = new Map();
  const READ_CACHE = new Map();
  const READ_CACHE_MS = 22000;
  const READ_SWR_MS = 120000;
  const NO_CLIENT_CACHE = /^\/api\/(me|today\/live|agent(\/|$)|log|traces|brands|ads\/refresh|sources\/connectors|desk\/creative_tags\/progress|desk\/copilot|desk\/sync\/|desk\/control\/audit)/;
  const PREFETCHED = new Set();

  async function api(path, { method = "GET", body, fresh = false } = {}) {
    const url = path.startsWith("/") ? path : "/api/" + path;
    const isGet = method === "GET" && body === undefined;
    if (!isGet) {
      const readOnlyPost = (url === "/api/sources/add" && body && !body.save) || url === "/api/desk/founder/cogs/price"
        || url === "/api/desk/ret/message/lint" || url === "/api/desk/ret/push/preview"
        || url === "/api/desk/sim2/blended" || url === "/api/desk/sim2/live/forecast"
        || url === "/api/desk/meta-ops/sweep" || url === "/api/desk/meta-ops/creative-read/stress-test"
        || url === "/api/desk/meta-ops/diagnose" || url === "/api/desk/meta-ops/draft/plan"
        || url === "/api/desk/meta-ops/adapt";
      if (!readOnlyPost) {
        READ_CACHE.clear();
        PREFETCHED.clear();
      }
    } else if (!fresh && !NO_CLIENT_CACHE.test(url)) {
      const hit = READ_CACHE.get(url);
      if (hit) {
        const age = Date.now() - hit.at;
        if (age < READ_CACHE_MS) return hit.data;
        if (age < READ_SWR_MS) {
          // Stage 25 Stale-While-Revalidate: return instantly (<5ms) and refresh silently in background
          if (!INFLIGHT.has(url)) api(path, { fresh: true }).catch(() => {});
          return hit.data;
        }
      }
    }
    if (isGet && !fresh && INFLIGHT.has(url)) return INFLIGHT.get(url);

    const options = { method, headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined };
    const req = (async () => {
      for (let attempt = 0; ; attempt++) {
        let r;
        try { r = await fetch(url, options); }
        catch (e) { throw new Error("The console server is not answering. Is it still running?"); }
        // Brand-isolation guard: if the server switched brands (e.g. another tab or restart), never mix another brand's data into this tab.
        const srvBrand = r.headers && r.headers.get && r.headers.get("X-Brand-Id");
        const isBrandSwitch = /^\/api\/brands\/(switch|create)(\?|$)/.test(url);
        if (!isBrandSwitch && srvBrand && state.brand && state.brand.id && srvBrand !== state.brand.id) {
          READ_CACHE.clear();
          PREFETCHED.clear();
          if (!window.__aibBrandReloading) {
            window.__aibBrandReloading = true;
            location.reload();
          }
          throw Object.assign(new Error("Workspace switched to another brand; reloading…"), { code: "brand_switched" });
        }
        const txt = await r.text();
        let data = null;
        try { data = txt ? JSON.parse(txt) : null; } catch (e) { data = null; }
        if (r.ok) {
          if (isGet && !NO_CLIENT_CACHE.test(url)) {
            READ_CACHE.set(url, { data, at: Date.now() });
            if (READ_CACHE.size > 120) READ_CACHE.delete(READ_CACHE.keys().next().value);
          }
          return data;
        }
        const code = data?.code;
        if (isGet && r.status === 503 && code === "warehouse_busy" && attempt < WAREHOUSE_RETRY_MS.length) {
          await new Promise((resolve) => setTimeout(resolve, WAREHOUSE_RETRY_MS[attempt]));
          continue;
        }
        throw Object.assign(new Error(data?.error || data?.message || `${r.status} ${r.statusText}`), { code });
      }
    })();
    if (isGet && !fresh) {
      INFLIGHT.set(url, req);
      req.finally(() => { if (INFLIGHT.get(url) === req) INFLIGHT.delete(url); });
    }
    return req;
  }

  /* ------------------------------------------------------------------ tooltip (one for the page; text only, never innerHTML of data) */
  const tip = {
    el: null,
    get node() { return this.el || (this.el = document.getElementById("tip") || document.body.appendChild(h("div", { class: "tip", role: "tooltip", hidden: true }))); },
    /** content: Node | string | array of Nodes. x,y are viewport coords of the point to sit above. */
    show(content, x, y) {
      const t = this.node;
      t.replaceChildren(); append(t, [content]);
      t.style.left = "0px"; t.style.top = "0px";
      t.hidden = false;
      const r = t.getBoundingClientRect(), pad = 12;
      let left = x - r.width / 2, top = y - r.height - 14;
      if (top < pad) top = y + 18;
      left = clamp(left, pad, Math.max(pad, innerWidth - r.width - pad));
      top = clamp(top, pad, Math.max(pad, innerHeight - r.height - pad));
      t.style.left = left + "px"; t.style.top = top + "px";
    },
    at(el, content) { const r = el.getBoundingClientRect(); this.show(content, r.left + r.width / 2, r.top); },
    hide() { if (this.el) this.el.hidden = true; },
    /** head + rows [{color, value, name, rule}] -> nodes. Values lead, names follow; line keys, not boxes. */
    rows(head, rows) {
      return [head ? h("div", { class: "t-h" }, head) : null,
        ...rows.map((r) => h("div", { class: "t-r" },
          h("i", { style: { background: r.color || "transparent", height: r.rule ? "1.5px" : null } }),
          h("b", null, r.value), h("span", null, r.name || "")))];
    },
    text(head, line) { return [head ? h("div", { class: "t-h" }, head) : null, line ? h("div", { class: "t-p" }, line) : null]; },
  };
  addEventListener("scroll", () => tip.hide(), { passive: true, capture: true });

  /** Hover and focus tooltip on any element. fn() returns the content. */
  function hover(el, fn) {
    el.addEventListener("pointerenter", (e) => tip.show(fn(), e.clientX, e.clientY));
    el.addEventListener("pointermove", (e) => tip.show(fn(), e.clientX, e.clientY));
    el.addEventListener("pointerleave", () => tip.hide());
    el.addEventListener("focus", () => tip.at(el, fn()));
    el.addEventListener("blur", () => tip.hide());
    return el;
  }

  /* ------------------------------------------------------------------ toast, modal, skeleton, empty */
  function toast(msg, kind = "ok", { action, ms = 4000 } = {}) {
    const box = document.getElementById("toasts") || document.body.appendChild(h("div", { class: "toasts", "aria-live": "polite" }));
    const ico = { ok: icons.check, warn: icons.warn, err: icons.cross }[kind] || icons.check;
    const t = h("div", { class: ["toast", kind], role: kind === "err" ? "alert" : "status" }, h("span", { html: ico.replace('class="i" ', "") }), h("span", null, msg));
    if (action) t.append(h("button", { type: "button", onclick: () => { action.onClick && action.onClick(); close(); } }, action.label));
    box.append(t);
    let gone = false;
    function close() { if (gone) return; gone = true; t.classList.add("out"); setTimeout(() => t.remove(), 240); }
    setTimeout(close, ms);
    return close;
  }

  /** modal({title, body(el), actions:[{label, kind: primary|line|text|danger, onClick({close, el}) -> false keeps it open}]}) -> close() */
  function modal({ title, body, actions = [], initialFocus } = {}) {
    const before = document.activeElement;
    const content = h("div", { class: "m-body" });
    const foot = h("footer");
    const box = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title || "Dialog" }, title ? h("h2", null, title) : null, content, foot);
    const scrim = h("div", { class: "scrim", onclick: (e) => { if (e.target === scrim) close(); } }, box);
    function close() {
      if (!scrim.isConnected) return;
      scrim.remove(); document.removeEventListener("keydown", key, true); removeEventListener("hashchange", close);
      if (before && before.focus) before.focus();
    }
    function key(e) {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
      if (e.key === "Tab") { // keep focus inside
        const f = [...box.querySelectorAll("button, [href], input, textarea, select, [tabindex]:not([tabindex='-1'])")].filter((x) => !x.disabled);
        if (!f.length) return;
        if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
        else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
      }
    }
    for (const a of actions) {
      const b = h("button", { type: "button", class: ["btn", a.kind || "line"] }, a.label);
      b.addEventListener("click", async () => {
        b.disabled = true;
        try { const r = a.onClick ? await a.onClick({ close, el: content }) : undefined; if (r !== false) close(); }
        catch (e) { toast(e.message, "err"); }
        finally { b.disabled = false; }
      });
      foot.append(b);
    }
    document.body.append(scrim);
    document.addEventListener("keydown", key, true);
    addEventListener("hashchange", close);   // moving to another screen closes it (a sheet must not float over the next screen)
    if (body) typeof body === "function" ? body(content) : append(content, [body]);
    (initialFocus && foot.querySelector(initialFocus) || box.querySelector("input, textarea") ||
      foot.querySelector(".btn.primary") || foot.querySelector("button") || box).focus?.();
    return close;
  }

  let helpPopup, helpAnchor, helpTimer, helpPinned = false;
  function closeHelp() {
    clearTimeout(helpTimer);
    if (helpPopup) helpPopup.hidden = true;
    helpAnchor = null;
    helpPinned = false;
  }
  function leaveHelp() {
    clearTimeout(helpTimer);
    if (!helpPinned && !helpAnchor?.matches(":focus-visible")) helpTimer = setTimeout(closeHelp, 180);
  }
  document.addEventListener("pointerdown", (e) => {
    if (helpAnchor && !helpAnchor.contains(e.target) && !helpPopup.contains(e.target)) closeHelp();
  }, true);
  addEventListener("scroll", (e) => { if (e.target !== helpPopup) closeHelp(); }, { passive: true, capture: true });
  addEventListener("hashchange", closeHelp);
  addEventListener("resize", closeHelp);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeHelp(); });

  /** Explanations stay open on hover or keyboard focus. A click or tap pins them. */
  function info(text, { label = "More about this", className = "info", trigger = "i", render = () => tip.text(null, text) } = {}) {
    const b = h("button", { type: "button", class: className, "aria-label": label, "aria-description": text }, trigger);
    const show = () => {
      clearTimeout(helpTimer);
      if (helpAnchor === b) return;
      if (!helpPopup) {
        helpPopup = h("div", { class: "tip help-pop", "aria-hidden": "true",
          onpointerenter: () => clearTimeout(helpTimer), onpointerleave: leaveHelp });
        document.body.append(helpPopup);
      }
      helpAnchor = b;
      helpPinned = false;
      helpPopup.replaceChildren();
      append(helpPopup, [render()]);
      helpPopup.hidden = false;
      const anchor = b.getBoundingClientRect(), box = helpPopup.getBoundingClientRect();
      const left = clamp(anchor.left + (anchor.width - box.width) / 2, 10, innerWidth - box.width - 10);
      const above = anchor.top - box.height - 4;
      const top = clamp(above >= 10 ? above : anchor.bottom + 4, 10, innerHeight - box.height - 10);
      helpPopup.style.left = `${left}px`;
      helpPopup.style.top = `${top}px`;
    };
    b.addEventListener("pointerenter", (e) => { if (e.pointerType !== "touch") show(); });
    b.addEventListener("pointerleave", () => { if (helpAnchor === b) leaveHelp(); });
    b.addEventListener("focus", show);
    b.addEventListener("blur", () => { if (helpAnchor === b) closeHelp(); });
    b.addEventListener("click", (e) => {
      e.stopPropagation();
      if (helpAnchor === b && helpPinned) closeHelp();
      else { show(); helpPinned = true; }
    });
    b.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && helpAnchor === b) { e.stopPropagation(); closeHelp(); }
    });
    return b;
  }

  /** UI.why(el, w) -> el. A "why" tooltip on a rule or check: w = {id, label, what, why} from the rule's own text (the
      API's why_rule / rubric items), or a plain string. Hover or focus shows what it checks and why it matters. */
  function why(el, w) {
    if (!el || !w) return el;
    const o = typeof w === "string" ? { why: w } : w;
    el.classList.add("has-why");
    if (!el.hasAttribute("tabindex") && !/^(A|BUTTON|INPUT|SELECT|TEXTAREA|SUMMARY)$/.test(el.tagName)) el.tabIndex = 0;
    el.setAttribute("aria-description", [o.what && "Checks: " + o.what, o.why && "Why: " + o.why].filter(Boolean).join(" "));
    return hover(el, () => [o.id || o.label ? h("div", { class: "t-h" }, [o.id, o.label && o.label !== o.id ? o.label.replace(/^R[\d-]+\s*/, "") : null].filter(Boolean).join(" · ")) : null,
      o.what ? h("div", { class: "t-p" }, h("b", null, "Checks: "), o.what) : null,
      o.why && o.why !== o.what ? h("div", { class: "t-p" }, h("b", null, "Why: "), o.why) : null]);
  }

  /** UI.drawer({title, sub, tags:[{label, kind}], body(el), width}) -> close(). A record opens beside the list, not on a new page. */
  let drawerClose = null;
  function drawer({ title, sub, tags, body, width } = {}) {
    if (drawerClose) drawerClose(true);
    const before = document.activeElement;
    const content = h("div", { class: "dr-body" });
    const x = h("button", { type: "button", class: "icon-btn dr-x", "aria-label": "Close" }, h("span", { html: icons.cross.replace('class="i" ', ""), style: { display: "contents" } }));
    const panel = h("aside", { class: "drawer", role: "dialog", "aria-modal": "true", "aria-label": title || "Details", tabindex: "-1", style: width ? { width } : null },
      h("header", { class: "dr-h" }, h("div", { class: "dr-t" }, h("h2", null, title || ""), sub ? h("p", null, sub) : null,
        tags && tags.length ? h("div", { class: "dr-tags" }, tags.map((g) => h("span", { class: ["pill", g.kind || "hold"] }, g.label))) : null), x),
      content);
    const scrim = h("div", { class: "dr-scrim" });
    function close(instant) {
      if (!panel.isConnected) return;
      document.removeEventListener("keydown", key, true);
      drawerClose = null; tip.hide();
      if (instant === true || reduced()) { panel.remove(); scrim.remove(); }
      else { panel.classList.add("out"); scrim.classList.add("out"); setTimeout(() => { panel.remove(); scrim.remove(); }, 220); }
      if (instant !== true && before && before.focus) before.focus();
    }
    function key(e) { if (e.key === "Escape") { e.stopPropagation(); close(); } }
    x.addEventListener("click", () => close());
    scrim.addEventListener("click", () => close());
    document.body.append(scrim, panel);
    document.addEventListener("keydown", key, true);
    if (body) typeof body === "function" ? body(content) : append(content, [body]);
    panel.focus({ preventScroll: true });
    drawerClose = close;
    return close;
  }
  addEventListener("hashchange", () => drawerClose && drawerClose(true));

  /** Placeholder shapes, shown only after 150ms (CSS delay). kinds: "row" | "tile" | "big" or an array of them. */
  function skeleton(el, n = 3, kind = "row") {
    const kinds = Array.isArray(n) ? n : Array.from({ length: n }, () => kind);
    const tiles = kinds.every((k) => k === "tile");
    el.replaceChildren(h("div", { class: "sk-wrap", style: tiles ? { gridTemplateColumns: "repeat(auto-fill,minmax(180px,1fr))" } : null, "aria-busy": "true", "aria-label": "Loading" },
      kinds.map((k, i) => h("div", { class: ["sk", k], style: k === "row" ? { width: 100 - (i % 3) * 14 + "%" } : null }))));
  }

  /** Empty state: line drawing, title, one line of why, one button. */
  function empty(el, { title, hint, action, icon = "empty" } = {}) {
    el.replaceChildren(h("div", { class: "empty" }, h("span", { html: icons[icon] || icon }), h("h3", null, title || "Nothing here yet"),
      hint ? h("p", null, hint) : null,
      action ? h("button", { type: "button", class: "btn line sm", onclick: action.onClick }, action.label) : null));
  }

  /* ------------------------------------------------------------------ colours */
  const colors = {
    get profit() { return css("--pos"); }, get loss() { return css("--neg"); }, get warn() { return css("--warn"); }, get accent() { return css("--accent"); },
    get neutral() { return css("--neutral"); }, get ink() { return css("--text"); },
    get series() { return [1, 2, 3, 4, 5, 6].map((i) => css("--c" + i)); },
    /** CSS references (repaint on theme switch without a redraw) */
    vars: { profit: "var(--pos)", loss: "var(--neg)", warn: "var(--warn)", neutral: "var(--neutral)", ink: "var(--text)", accent: "var(--accent)",
      series: [1, 2, 3, 4, 5, 6].map((i) => `var(--c${i})`) },
  };

  /** A campaign keeps its colour on every screen: slots 1-6 in first-seen order (seed with spend order), 7th+ is Other.
      Returns a CSS reference such as "var(--c2)": use it in style (fill/background), not in an SVG presentation attribute. */
  const CC_KEY = "aib-campaign-colors";
  let ccMap = null, ccTimer = 0;
  function ccLoad() { if (!ccMap) { try { ccMap = JSON.parse(store.get(CC_KEY) || "{}") || {}; } catch (e) { ccMap = {}; } } return ccMap; }
  function ccSave() { clearTimeout(ccTimer); ccTimer = setTimeout(() => store.set(CC_KEY, JSON.stringify(ccMap)), 400); }
  function campaignSlot(id) {
    const m = ccLoad(), key = String(id), now = Date.now();
    if (m[key]) { m[key].seen = now; ccSave(); return m[key].slot; }
    const fresh = (e) => now - (e.seen || 0) < 45 * 864e5;
    const used = new Set(Object.values(m).filter(fresh).map((e) => e.slot));
    for (let i = 1; i <= 6; i++) {
      if (!used.has(i)) {
        for (const [k, e] of Object.entries(m)) if (e.slot === i) delete m[k]; // recycle a slot not seen in 45 days
        m[key] = { slot: i, seen: now }; ccSave(); return i;
      }
    }
    return 0;
  }
  function campaignColor(id) { const n = campaignSlot(id); return n ? `var(--c${n})` : "var(--neutral)"; }
  campaignColor.seed = (ids) => { for (const id of ids) campaignSlot(id); };
  campaignColor.isOther = (id) => campaignSlot(id) === 0;

  /* ------------------------------------------------------------------ chart plumbing */
  const mounted = new Map(); // el -> {draw, w}
  const ro = "ResizeObserver" in window ? new ResizeObserver((entries) => {
    for (const en of entries) {
      const m = mounted.get(en.target);
      if (!m) continue;
      const w = Math.round(en.contentRect.width);
      if (Math.abs(w - m.w) > 1) { m.w = w; m.draw(); }
    }
  }) : null;
  function mount(el, draw) {
    if (mounted.has(el)) ro && ro.unobserve(el);
    mounted.set(el, { draw, w: Math.round(el.clientWidth) });
    draw();
    ro && ro.observe(el);
  }
  function redrawAll() {
    for (const [el, m] of mounted) { if (!el.isConnected) { mounted.delete(el); ro && ro.unobserve(el); } else m.draw(); }
  }
  matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", redrawAll);

  function nice(x) { const e = Math.pow(10, Math.floor(Math.log10(x))), f = x / e; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * e; }
  function ticks(lo, hi, n = 4) {
    if (!(hi > lo)) { hi = lo + (Math.abs(lo) || 1); }
    const st = nice((hi - lo) / n), a = Math.floor(lo / st + 1e-9) * st, b = Math.ceil(hi / st - 1e-9) * st, out = [];
    for (let v = a; v <= b + st / 2; v += st) out.push(+v.toFixed(10));
    return out;
  }
  const isDate = (x) => typeof x === "string" && /^\d{4}-\d{2}-\d{2}/.test(x);
  const xNum = (x) => (isDate(x) ? dates.ms(x) : +x);

  /** The chart's top row: legend on the left, Table toggle on the right. Returns {body, top}. */
  function frame(el, { legend, table, label }) {
    el.classList.add("chart");
    el.classList.remove("has-table");
    el.replaceChildren();
    const top = h("div", { class: "chart-top" });
    if (legend && legend.length) {
      top.append(h("ul", { class: "legend", "aria-label": "Legend" }, legend.map((l) =>
        h("li", null, h("i", { class: ["k", l.kind], style: { background: l.kind === "rule" ? null : l.color, color: l.color } }), l.name))));
    } else top.append(h("span", { class: "grow" }));
    const body = h("div", { class: "chart-body" });
    if (table !== false && table) {
      const btn = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
      let tv = null;
      btn.addEventListener("click", () => {
        const on = btn.getAttribute("aria-pressed") !== "true";
        btn.setAttribute("aria-pressed", String(on));
        el.classList.toggle("has-table", on);
        if (on) { tv = tableView(table()); el.append(tv); } else if (tv) { tv.remove(); tv = null; }
      });
      top.append(btn);
    }
    el.append(top, body);
    if (label) el.setAttribute("aria-label", label);
    return { body, top };
  }
  /** {cols:[{label, n}], rows:[[...]]} -> scrollable table */
  function tableView({ cols, rows }) {
    return h("div", { class: "tview" }, h("table", { class: "t" },
      h("thead", null, h("tr", null, cols.map((c) => h("th", { class: c.n ? "n" : null, scope: "col" }, c.label)))),
      h("tbody", null, rows.map((r) => h("tr", null, r.map((v, i) => h("td", { class: cols[i] && cols[i].n ? "n" : null }, v)))))));
  }

  /* ------------------------------------------------------------------ sparkline (string) */
  /** spark(values, {w, h, color, labels, fmt, label, zero}) -> SVG string. Ink by default: the chip says good or bad.
      Hover anywhere on it shows a crosshair and that day's value (delegated listener below). */
  function spark(values, { w = 120, h: H = 32, color = "var(--accent)", labels, fmt: f = fmt.num, label, zero } = {}) {
    const v = (values || []).map((x) => (ok(x) ? +x : null));
    const pts = v.map((y, i) => [i, y]).filter((p) => p[1] !== null);
    if (pts.length < 2) return `<svg class="spark" viewBox="0 0 ${w} ${H}" role="img" aria-label="${esc(label || "Not enough days to draw a trend")}"></svg>`;
    let lo = Math.min(...pts.map((p) => p[1])), hi = Math.max(...pts.map((p) => p[1]));
    const crosses = zero !== false && lo < 0 && hi > 0;
    if (hi === lo) { hi += 1; lo -= 1; }
    const pad = 4, X = (i) => (i / (v.length - 1)) * w, Y = (y) => pad + (1 - (y - lo) / (hi - lo)) * (H - pad * 2);
    const d = pts.map((p, i) => (i ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1)).join("");
    const base = crosses ? Y(0) : H;
    const area = d + `L${X(pts[pts.length - 1][0]).toFixed(1)} ${base.toFixed(1)}L${X(pts[0][0]).toFixed(1)} ${base.toFixed(1)}Z`;
    const [lx, ly] = [X(pts[pts.length - 1][0]), Y(pts[pts.length - 1][1])];
    const texts = v.map((y) => (y === null ? "—" : f(y)));
    const aria = label || `Trend over ${v.length} days, last ${texts[texts.length - 1]}`;
    return `<svg class="spark" viewBox="0 0 ${w} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(aria)}"` +
      ` data-t="${esc(JSON.stringify(texts))}"${labels ? ` data-l="${esc(JSON.stringify(labels))}"` : ""}>` +
      (crosses ? `<line class="zero" x1="0" x2="${w}" y1="${base.toFixed(1)}" y2="${base.toFixed(1)}"/>` : "") +
      `<path class="area" d="${area}" style="fill:${esc(color)}"/><path class="ln" d="${d}" style="stroke:${esc(color)}"/>` +
      `<line class="hair" x1="0" x2="0" y1="0" y2="${H}" style="display:none"/>` +
      `<path d="M${lx.toFixed(1)} ${ly.toFixed(1)}h0" style="stroke:var(--panel);stroke-width:11;stroke-linecap:round" vector-effect="non-scaling-stroke"/>` +
      `<path class="end" d="M${lx.toFixed(1)} ${ly.toFixed(1)}h0" style="stroke:${esc(color)};stroke-width:7;stroke-linecap:round" vector-effect="non-scaling-stroke"/></svg>`;
  }
  document.addEventListener("pointermove", (e) => {
    const sv = e.target.closest && e.target.closest("svg.spark[data-t]");
    if (!sv) { if (spark.cur) { spark.cur.querySelector(".hair").style.display = "none"; spark.cur = null; tip.hide(); } return; }
    const t = JSON.parse(sv.dataset.t), l = sv.dataset.l ? JSON.parse(sv.dataset.l) : null;
    const r = sv.getBoundingClientRect(), i = clamp(Math.round(((e.clientX - r.left) / r.width) * (t.length - 1)), 0, t.length - 1);
    const vb = sv.viewBox.baseVal, x = (i / (t.length - 1)) * vb.width, hair = sv.querySelector(".hair");
    hair.setAttribute("x1", x); hair.setAttribute("x2", x); hair.style.display = "";
    spark.cur = sv;
    tip.show(tip.rows(l ? (isDate(l[i]) ? fmt.date(l[i]) : l[i]) : null, [{ value: t[i], color: "var(--text)" }]), r.left + (i / (t.length - 1)) * r.width, r.top);
  }, { passive: true });

  /* ------------------------------------------------------------------ line chart */
  /** line(el, [{name, color?, points:[{x,y}], area?, kind?: "target"}], {yFmt, xFmt, marks:[{y,label}], bands:[{from,to}], notes:[{x,label}], height, label, yMin})
      x may be an ISO date or a number. Crosshair snaps to the nearest x and lists every series.
      Two y-axes: a series can say axis: "right" (and its own fmt). Without that, when the series sit on very different
      scales (largest peak 4x+ the smallest, e.g. revenue and ad spend, or ₹ and ROAS) the smaller ones move to a right
      axis on their own scale, so both shapes stay readable. opts.y2Fmt formats the right axis; opts.dualAxis=false turns it off. */
  function line(el, series, opts = {}) {
    const S = series.map((sr, i) => ({ ...sr, color: sr.kind === "target" ? "var(--text)" : sr.color || colors.vars.series[i % 6],
      pts: (sr.points || []).filter((p) => ok(p.y)).map((p) => ({ x: p.x, t: xNum(p.x), y: +p.y })).sort((a, b) => a.t - b.t) }));
    const yFmt = opts.yFmt || fmt.num;
    // which series go on the right axis
    const peak = (sr) => Math.max(0, ...sr.pts.map((p) => Math.abs(p.y)));
    const real = S.filter((sr) => sr.kind !== "target" && sr.pts.length);
    if (opts.dualAxis !== false && real.length > 1 && !S.some((sr) => sr.axis)) {
      const top = Math.max(...real.map(peak));
      const ownFmt = real.some((sr) => sr.fmt && sr.fmt !== real[0].fmt);
      if (top > 0) for (const sr of real) {
        const pk = peak(sr);
        if (pk > 0 && top / pk >= 4) sr.axis = "right";
        else if (ownFmt && sr.fmt && sr.fmt !== (real.find((q) => peak(q) === top) || {}).fmt) sr.axis = "right";
      }
      if (real.every((sr) => sr.axis === "right")) real.forEach((sr) => delete sr.axis);
    }
    const dual = opts.dualAxis !== false && S.some((sr) => sr.axis === "right") && S.some((sr) => sr.axis !== "right");
    if (!dual) S.forEach((sr) => delete sr.axis);
    const rightS = S.filter((sr) => sr.axis === "right");
    const y2Fmt = opts.y2Fmt || (rightS[0] && rightS[0].fmt) || yFmt;
    const sFmt = (sr) => sr.fmt || (sr.axis === "right" ? y2Fmt : yFmt);
    const anyDate = S.some((sr) => sr.pts.some((p) => isDate(p.x)));
    const xFmt = opts.xFmt || (anyDate ? (x) => fmt.date(x) : (x) => String(x));
    const xs = [...new Map(S.flatMap((sr) => sr.pts.map((p) => [p.t, p.x]))).entries()].sort((a, b) => a[0] - b[0]);
    const legend = S.length > 1 || opts.legend ? S.map((sr) => ({ name: dual ? `${sr.name} (${sr.axis === "right" ? "right" : "left"} axis)` : sr.name, color: sr.color, kind: sr.kind === "target" ? "rule" : "" })) : null;
    if (legend && opts.bands && opts.bands.length && opts.bandLabel) legend.push({ name: opts.bandLabel, kind: "band" });
    const table = opts.table === false ? false : () => ({
      cols: [{ label: anyDate ? "Day" : "x" }, ...S.map((sr) => ({ label: sr.name, n: true }))],
      rows: xs.map(([t, x]) => [xFmt(x), ...S.map((sr) => { const p = sr.pts.find((q) => q.t === t); return p ? sFmt(sr)(p.y) : "—"; })]),
    });
    const { body } = frame(el, { legend, table, label: opts.label });
    const height = opts.height || 240;

    function draw() {
      body.replaceChildren();
      if (!xs.length) { body.append(h("p", { class: "muted", style: { font: "var(--t-small)" } }, "No days in this range.")); return; }
      const W = Math.max(260, body.clientWidth || el.clientWidth || 600), H = height;
      const all = S.filter((sr) => sr.axis !== "right").flatMap((sr) => sr.pts.map((p) => p.y)).concat((opts.marks || []).filter((m) => m.axis !== "right").map((m) => +m.y));
      let lo = Math.min(...all), hi = Math.max(...all);
      if (opts.yMin !== undefined) lo = Math.min(lo, opts.yMin); else lo = Math.min(lo, 0);
      const tk = ticks(lo, hi, 4); lo = tk[0]; hi = tk[tk.length - 1];
      // right axis: its own range, drawn with the same number of gridlines so the two scales line up
      let tk2 = null, lo2 = 0, hi2 = 1;
      if (dual) {
        const all2 = rightS.flatMap((sr) => sr.pts.map((p) => p.y)).concat((opts.marks || []).filter((m) => m.axis === "right").map((m) => +m.y));
        lo2 = Math.min(0, ...all2); hi2 = Math.max(...all2);
        if (!(hi2 > lo2)) hi2 = lo2 + 1;
        const n = tk.length - 1, st = nice((hi2 - lo2) / n);
        lo2 = Math.floor(lo2 / st + 1e-9) * st;
        tk2 = Array.from({ length: n + 1 }, (_, i) => +(lo2 + i * st).toFixed(10));
        hi2 = tk2[tk2.length - 1];
      }
      const ml = Math.max(...tk.map((v) => yFmt(v).length)) * 6.9 + 10, mt = 12, mb = 26;
      const mr = dual ? Math.max(...tk2.map((v) => y2Fmt(v).length)) * 6.9 + 12 : 14;
      const t0 = xs[0][0], t1 = xs[xs.length - 1][0], span = t1 - t0 || 1;
      const step = xs.length > 1 ? (W - ml - mr) / (xs.length - 1) : 0;
      const X = (t) => ml + (xs.length > 1 ? ((t - t0) / span) * (W - ml - mr) : (W - ml - mr) / 2);
      const Y1 = (y) => mt + (1 - (y - lo) / (hi - lo)) * (H - mt - mb);
      const Y2 = (y) => mt + (1 - (y - lo2) / (hi2 - lo2)) * (H - mt - mb);
      const Y = Y1, YS = (sr) => (sr.axis === "right" ? Y2 : Y1);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", tabindex: "0",
        "aria-label": opts.label || S.map((sr) => sr.name).join(" and ") + " by day" });
      // sale-day bands
      for (const b of opts.bands || []) {
        const a = X(xNum(b.from)) - step / 2, z = X(xNum(b.to)) + step / 2;
        svg.append(s("rect", { class: "band", x: clamp(a, ml, W - mr), y: mt, width: Math.max(2, clamp(z, ml, W - mr) - clamp(a, ml, W - mr)), height: H - mt - mb }));
      }
      // grid + y ticks
      const ax = s("g", { class: "axis" });
      for (const v of tk) {
        svg.append(s("line", { class: "gridline", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v), style: v === 0 && lo < 0 ? "stroke:var(--line-2)" : null }));
        ax.append(s("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, yFmt(v)));
      }
      if (dual) tk2.forEach((v) => ax.append(s("text", { x: W - mr + 8, y: Y2(v) + 4, "text-anchor": "start" }, y2Fmt(v))));
      // x ticks: about one per 90px, always the last day
      const every = Math.max(1, Math.ceil(xs.length / Math.max(2, Math.floor((W - ml - mr) / 90))));
      xs.forEach(([t, x], i) => {
        if (i % every && i !== xs.length - 1) return;
        if (i !== xs.length - 1 && xs.length - 1 - i < every * 0.6) return;
        ax.append(s("text", { x: X(t), y: H - 6, "text-anchor": i === 0 ? "start" : i === xs.length - 1 ? "end" : "middle" }, xFmt(x)));
      });
      svg.append(ax);
      // series
      for (const sr of S) {
        if (!sr.pts.length) continue;
        const Yr = YS(sr);
        const d = sr.pts.map((p, i) => (i ? "L" : "M") + X(p.t).toFixed(1) + " " + Yr(p.y).toFixed(1)).join("");
        if (sr.area) { // soft gradient wash under the line, fading to the baseline
          const b = sr.axis === "right" ? Y2(Math.max(lo2, Math.min(0, hi2))) : Y(Math.max(lo, Math.min(0, hi))), gid = "g" + Math.random().toString(36).slice(2, 9);
          svg.append(s("defs", null, s("linearGradient", { id: gid, x1: 0, x2: 0, y1: 0, y2: 1 },
            s("stop", { offset: "0%", style: `stop-color:${sr.color};stop-opacity:.24` }), s("stop", { offset: "100%", style: `stop-color:${sr.color};stop-opacity:0` }))));
          svg.append(s("path", { d: d + `L${X(sr.pts[sr.pts.length - 1].t).toFixed(1)} ${b}L${X(sr.pts[0].t).toFixed(1)} ${b}Z`, fill: `url(#${gid})` }));
        }
        svg.append(s("path", { class: "ln", d, style: `stroke:${sr.color};stroke-width:${sr.kind === "target" ? 1.25 : 2}${sr.axis === "right" ? ";stroke-dasharray:5 3" : ""}` }));
        const e = sr.pts[sr.pts.length - 1];
        if (sr.kind !== "target") svg.append(s("circle", { class: "end", cx: X(e.t), cy: Yr(e.y), r: 4, style: `fill:${sr.color}` }));
      }
      // marks (break-even): ink 1px line with its label
      for (const m of opts.marks || []) {
        const Ym = m.axis === "right" && dual ? Y2 : Y;
        svg.append(s("line", { class: "mk", x1: ml, x2: W - mr, y1: Ym(+m.y), y2: Ym(+m.y) }));
        if (m.label) svg.append(s("text", { class: "mk-l", x: W - mr, y: Ym(+m.y) - 6, "text-anchor": "end" }, m.label));
      }
      // notes: [{x, label}] a dashed day line with a short label at the top (a launch, a price change)
      for (const n of opts.notes || []) {
        const px = X(xNum(n.x));
        if (!(px >= ml && px <= W - mr)) continue;
        svg.append(s("line", { class: "note", x1: px, x2: px, y1: mt, y2: H - mb }));
        if (n.label) svg.append(s("text", { class: "note-l", x: px + 4, y: mt + 10 }, n.label));
      }
      // hover layer
      const hair = s("line", { class: "hair", y1: mt, y2: H - mb, style: "display:none" });
      const dots = S.map((sr) => s("circle", { r: 4.5, style: `fill:${sr.color};stroke:var(--panel);stroke-width:2;display:none` }));
      const hit = s("rect", { class: "hit", x: ml - step / 2, y: 0, width: W - ml - mr + step, height: H });
      svg.append(hair, ...dots, hit);
      let cur = -1;
      const at = (i, cx, cy) => {
        cur = clamp(i, 0, xs.length - 1);
        const [t, x] = xs[cur], px = X(t);
        hair.setAttribute("x1", px); hair.setAttribute("x2", px); hair.style.display = "";
        const rows = [];
        S.forEach((sr, k) => {
          const p = sr.pts.find((q) => q.t === t);
          if (p && sr.kind !== "target") { dots[k].setAttribute("cx", px); dots[k].setAttribute("cy", YS(sr)(p.y)); dots[k].style.display = ""; } else dots[k].style.display = "none";
          rows.push({ color: sr.color, value: p ? sFmt(sr)(p.y) : "—", name: sr.name, rule: sr.kind === "target" });
        });
        const band = (opts.bands || []).some((b) => t >= xNum(b.from) && t <= xNum(b.to));
        const r = svg.getBoundingClientRect(), sc = r.width / W;
        tip.show(tip.rows(xFmt(x) + (band && opts.bandLabel ? ` · ${opts.bandLabel}` : ""), rows), cx !== undefined ? cx : r.left + px * sc, cy !== undefined ? cy : r.top + mt * sc);
      };
      const leave = () => { hair.style.display = "none"; dots.forEach((d) => (d.style.display = "none")); tip.hide(); };
      hit.addEventListener("pointermove", (e) => {
        const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * (W / r.width);
        let best = 0, bd = Infinity;
        xs.forEach(([t], i) => { const dd = Math.abs(X(t) - px); if (dd < bd) { bd = dd; best = i; } });
        at(best, r.left + X(xs[best][0]) * (r.width / W), e.clientY);
      });
      hit.addEventListener("pointerleave", leave);
      svg.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); at((cur < 0 ? xs.length - 1 : cur) + (e.key === "ArrowRight" ? 1 : -1)); }
        if (e.key === "Home") at(0); if (e.key === "End") at(xs.length - 1);
      });
      svg.addEventListener("focus", () => at(cur < 0 ? xs.length - 1 : cur));
      svg.addEventListener("blur", leave);
      body.append(svg);
    }
    mount(body, draw);
    return { redraw: draw };
  }

  /* ------------------------------------------------------------------ daily columns (diverging around zero) */
  /** columns(el, [{x, y, band?}], {fmt, xFmt, height, label, bands, bandLabel, name}) - teal above zero, rose below. */
  function columns(el, pts, opts = {}) {
    const P = pts.filter((p) => ok(p.y)).map((p) => ({ ...p, y: +p.y }));
    const f = opts.fmt || ((v) => fmt.inr(v, { sign: true }));
    const xFmt = opts.xFmt || ((x) => (isDate(x) ? fmt.date(x) : String(x)));
    const legend = [{ name: "Profit", color: "var(--pos)", kind: "box" }, { name: "Loss", color: "var(--neg)", kind: "box" }];
    if (opts.bands && opts.bands.length && opts.bandLabel) legend.push({ name: opts.bandLabel, kind: "band" });
    const { body } = frame(el, { legend, label: opts.label,
      table: () => ({ cols: [{ label: "Day" }, { label: opts.name || "Value", n: true }], rows: P.map((p) => [xFmt(p.x), f(p.y)]) }) });
    const height = opts.height || 240;
    function draw() {
      body.replaceChildren();
      if (!P.length) { body.append(h("p", { class: "muted" }, "No days in this range.")); return; }
      const W = Math.max(260, body.clientWidth || 600), H = height;
      let lo = Math.min(0, ...P.map((p) => p.y)), hi = Math.max(0, ...P.map((p) => p.y));
      const tk = ticks(lo, hi, 4); lo = tk[0]; hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => f(v).length)) * 6.9 + 10, mr = 8, mt = 12, mb = 26;
      const step = (W - ml - mr) / P.length, bw = clamp(step - 2, 1, 24);
      const X = (i) => ml + i * step + step / 2, Y = (y) => mt + (1 - (y - lo) / (hi - lo)) * (H - mt - mb);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": opts.label || "Daily values" });
      const bandSet = new Set();
      for (const b of opts.bands || []) for (let d = xNum(b.from); d <= xNum(b.to); d += 864e5) bandSet.add(d);
      P.forEach((p, i) => { if (isDate(p.x) && bandSet.has(xNum(p.x))) svg.append(s("rect", { class: "band", x: ml + i * step, y: mt, width: step, height: H - mt - mb })); });
      const ax = s("g", { class: "axis" });
      for (const v of tk) {
        svg.append(s("line", { class: "gridline", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v) }));
        ax.append(s("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, f(v)));
      }
      const every = Math.max(1, Math.ceil(P.length / Math.max(2, Math.floor((W - ml - mr) / 90))));
      P.forEach((p, i) => {
        if (i % every && i !== P.length - 1) return;
        if (i !== P.length - 1 && P.length - 1 - i < every * 0.6) return;
        ax.append(s("text", { x: X(i), y: H - 6, "text-anchor": i === 0 ? "start" : i === P.length - 1 ? "end" : "middle" }, xFmt(p.x)));
      });
      svg.append(ax);
      const y0 = Y(0), r = Math.min(4, bw / 2);
      P.forEach((p, i) => {
        const up = p.y >= 0, y1 = Y(p.y), hgt = Math.max(1, Math.abs(y1 - y0)), x = X(i) - bw / 2;
        // rounded at the data end, square at zero
        const d = up
          ? `M${x} ${y0}V${y0 - hgt + r}a${r} ${r} 0 0 1 ${r} ${-r}h${bw - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}V${y0}Z`
          : `M${x} ${y0}V${y0 + hgt - r}a${r} ${r} 0 0 0 ${r} ${r}h${bw - 2 * r}a${r} ${r} 0 0 0 ${r} ${-r}V${y0}Z`;
        const bar = s("path", { d: hgt < r * 2 ? `M${x} ${Math.min(y0, y1)}h${bw}v${hgt}h${-bw}Z` : d, style: `fill:var(${up ? "--pos" : "--neg"})` });
        const hit = s("rect", { x: ml + i * step, y: mt, width: step, height: H - mt - mb, fill: "transparent", style: "cursor:pointer" });
        const show = (e) => { bar.style.opacity = ".75"; tip.show(tip.rows(xFmt(p.x) + (bandSet.has(xNum(p.x)) && opts.bandLabel ? ` · ${opts.bandLabel}` : ""), [{ value: f(p.y), color: `var(${up ? "--pos" : "--neg"})`, name: opts.name || "" }]), e.clientX, e.clientY); };
        hit.addEventListener("pointermove", show);
        hit.addEventListener("pointerleave", () => { bar.style.opacity = ""; tip.hide(); });
        svg.append(bar, hit);
      });
      svg.append(s("line", { x1: ml, x2: W - mr, y1: y0, y2: y0, style: "stroke:var(--text);stroke-width:1", "shape-rendering": "crispEdges" }));
      body.append(svg);
    }
    mount(body, draw);
  }

  /* ------------------------------------------------------------------ horizontal bars */
  /** bars(el, [{label, value, color?, title?, id?}], {fmt, diverging, mark:{value,label}|number, onClick(row), label, sort})
      One series = one colour (slot 1). Diverging: zero in the middle, profit right in teal, loss left in rose. */
  function bars(el, rows, opts = {}) {
    const f = opts.fmt || (opts.diverging ? (v) => fmt.inr(v, { sign: true }) : fmt.num);
    const mark = typeof opts.mark === "number" ? { value: opts.mark } : opts.mark;
    const R = rows.filter((r) => ok(r.value)).map((r) => ({ ...r, value: +r.value }));
    if (opts.sort) R.sort((a, b) => b.value - a.value);
    const { body } = frame(el, { label: opts.label, table: () => ({ cols: [{ label: opts.labelCol || "Name" }, { label: opts.valueCol || "Value", n: true }], rows: R.map((r) => [r.label, f(r.value)]) }) });
    const max = opts.max || Math.max(1e-9, ...R.map((r) => Math.abs(r.value)), mark ? Math.abs(mark.value) : 0);
    const list = h("div", { class: ["bars", opts.diverging && "div"], role: "list", "aria-label": opts.label || null });
    if (mark && mark.label) list.append(h("div", { class: "mark-l" }, mark.label));
    for (const r of R) {
      const w = Math.abs(r.value) / max;
      const kind = opts.diverging ? (r.value >= 0 ? "pos" : "neg") : "";
      const bar = h("i", { class: ["bb", kind], style: { width: (opts.diverging ? w * 50 : w * 100) + "%", background: opts.diverging ? null : r.color || "var(--c1)" } });
      const track = h("span", { class: "bt" }, bar, mark && !opts.diverging ? h("i", { class: "bm", style: { left: (Math.abs(mark.value) / max) * 100 + "%" } }) : null);
      const row = h("div", { class: ["br", opts.onClick && "click"], role: opts.onClick ? "button" : "listitem", tabindex: "0",
        "aria-label": `${r.label}: ${f(r.value)}` }, h("span", { class: "bl", title: r.label }, r.label), track, h("b", { class: "bv num" }, f(r.value)));
      hover(row, () => tip.rows(r.label, [{ value: f(r.value), color: opts.diverging ? `var(--${kind})` : r.color || "var(--c1)", name: r.title || "" }]));
      if (opts.onClick) {
        row.addEventListener("click", () => opts.onClick(r));
        row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); opts.onClick(r); } });
      }
      list.append(row);
    }
    if (!R.length) list.append(h("p", { class: "muted" }, "Nothing to show."));
    body.append(list);
  }

  /* ------------------------------------------------------------------ funnel */
  /** funnel(el, [{step, value}], {flag: index of the step to warn on, label}) - widths on a square-root scale so the last step stays visible. */
  function funnel(el, steps, opts = {}) {
    const S = steps.filter((x) => ok(x.value));
    const { body } = frame(el, { label: opts.label, table: () => ({ cols: [{ label: "Step" }, { label: "Count", n: true }, { label: "From the step before", n: true }],
      rows: S.map((x, i) => [x.step, fmt.num(x.value), i ? fmt.pct(S[i - 1].value ? x.value / S[i - 1].value : null) : "—"]) }) });
    const max = Math.max(1, ...S.map((x) => +x.value));
    const shades = S.map((_, i) => `var(--s${Math.round(3 + (S.length > 1 ? (i / (S.length - 1)) * 4 : 0))})`);
    const ol = h("ol", { class: "funnel", "aria-label": opts.label || "Funnel" });
    S.forEach((x, i) => {
      if (i) {
        const rate = S[i - 1].value ? x.value / S[i - 1].value : null;
        const em = h("em", { class: opts.flag === i ? "warn" : null }, (opts.flag === i ? "! " : "") + fmt.pct(rate));
        hover(em, () => tip.text(`${S[i - 1].step} to ${x.step.toLowerCase()}`, `${fmt.pct(rate)} moved on`));
        ol.append(h("li", { class: "st" }, em));
      }
      const li = h("li", { class: "f", tabindex: "0", "aria-label": `${x.step}: ${fmt.num(x.value)}` },
        h("span", null, x.step), h("span", { class: "fb" }, h("i", { style: { "--w": Math.sqrt(x.value / max).toFixed(4), background: shades[i] } })), h("b", null, fmt.num(x.value)));
      hover(li, () => tip.rows(x.step, [{ value: fmt.num(x.value), color: shades[i], name: i ? `${fmt.pct(x.value / S[0].value)} of ${S[0].step.toLowerCase()}` : "" }]));
      ol.append(li);
    });
    body.append(ol);
  }

  /* ------------------------------------------------------------------ gauge: ROAS vs break-even */
  const gaugeLast = new Map();
  /** gauge(el, {value, mark, max = 2 × mark, label, word, fmt, key}) - 240° arc, break-even at the top. Sweeps once on first load. */
  function gauge(el, opts) {
    const f = opts.fmt || ((v) => fmt.roas(v));
    const mark = ok(opts.mark) ? +opts.mark : null, value = ok(opts.value) ? +opts.value : 0;
    const max = opts.max || (mark ? mark * 2 : Math.max(1, value * 1.5));
    const loss = mark !== null && value < mark;
    const word = opts.word || (mark === null ? "" : loss ? "Losing money" : "Profitable");
    const cx = 120, cy = 124, R = 92, A = 120; // degrees each side of 12 o'clock
    const ang = (v) => -A + clamp(v / max, 0, 1) * 2 * A;
    const pt = (deg, r = R) => { const t = (deg * Math.PI) / 180; return [cx + r * Math.sin(t), cy - r * Math.cos(t)]; };
    const arc = (d0, d1, r = R) => { const [x0, y0] = pt(d0, r), [x1, y1] = pt(d1, r); return `M${x0.toFixed(2)} ${y0.toFixed(2)}A${r} ${r} 0 ${d1 - d0 > 180 ? 1 : 0} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`; };
    const be = mark !== null ? ang(mark) : null;
    const fig = h("figure", { class: ["gauge", loss && "loss"], role: "img", tabindex: "0",
      "aria-label": `ROAS ${f(value)}` + (mark !== null ? `, break-even ${f(mark)}, ${word.toLowerCase()}` : "") });
    const svg = s("svg", { viewBox: "0 0 240 196", "aria-hidden": "true" });
    if (be !== null) {
      svg.append(s("path", { class: "trk neg", d: arc(-A, be) }), s("path", { class: "trk pos", d: arc(be, A) }));
    } else svg.append(s("path", { class: "trk", d: arc(-A, A), style: "stroke:var(--raise)" }));
    const val = s("path", { class: "val", d: arc(-A, -A + 0.01) });
    const knob = s("circle", { class: "knob", r: 6.5, style: `stroke:var(${loss ? "--neg" : "--pos"})` });
    svg.append(val);
    if (be !== null) {
      const [a1, b1] = pt(be, R - 15), [a2, b2] = pt(be, R + 15), [lx, ly] = pt(be, R + 24);
      svg.append(s("line", { class: "be", x1: a1, y1: b1, x2: a2, y2: b2 }),
        s("text", { class: "be-l", x: lx, y: ly + 3 }, opts.markLabel || `Break-even ${f(mark)}`));
    }
    const [sx, sy] = pt(-A, R), [ex, ey] = pt(A, R);
    svg.append(s("text", { class: "tk", x: sx, y: sy + 22, "text-anchor": "middle" }, f(0)), s("text", { class: "tk", x: ex, y: ey + 22, "text-anchor": "middle" }, f(max)));
    svg.append(knob);
    const num = h("b", { class: "num-hero" }, f(value));
    const cap = h("figcaption", null, num, word ? h("span", { html: (loss ? icons.down : icons.up) }, word) : null);
    fig.append(svg, cap);
    el.replaceChildren(fig);
    const set = (v) => {
      const d = ang(v);
      val.setAttribute("d", d - -A < 0.5 ? arc(-A, -A + 0.01) : arc(-A, d));
      const [kx, ky] = pt(d); knob.setAttribute("cx", kx); knob.setAttribute("cy", ky);
    };
    const key = opts.key || opts.label || "gauge";
    const from = gaugeLast.has(key) ? gaugeLast.get(key) : 0;
    gaugeLast.set(key, value);
    if (reduced() || from === value) { set(value); }
    else {
      const t0 = performance.now(), dur = 600, ease = (t) => 1 - Math.pow(1 - t, 3);
      const step = (now) => {
        const t = clamp((now - t0) / dur, 0, 1), v = from + (value - from) * ease(t);
        set(v); num.textContent = f(v);
        if (t < 1) requestAnimationFrame(step); else num.textContent = f(value);
      };
      set(from); requestAnimationFrame(step);
      setTimeout(() => { set(value); num.textContent = f(value); }, dur + 200); // background tabs pause rAF: never stay mid-sweep
    }
    hover(fig, () => tip.rows(opts.label || "Return on ad spend", [{ value: fmt.roas(value, { exact: true }), color: `var(${loss ? "--neg" : "--pos"})`, name: "now" },
      ...(mark !== null ? [{ value: fmt.roas(mark, { exact: true }), color: "var(--text)", name: "break-even", rule: true }] : [])]));
    return fig;
  }

  /* ------------------------------------------------------------------ ring */
  /** ring(el, {value, total, label, color, fmt, size, center}) - one part of a whole on a raise track. */
  function ring(el, opts) {
    const total = +opts.total || 0, value = +opts.value || 0, share = total ? clamp(value / total, 0, 1) : 0;
    const f = opts.fmt || fmt.num;
    const color = opts.color || "var(--c1)";
    const box = h("div", { class: "ring", role: "img", tabindex: "0", style: { width: (opts.size || 128) + "px", height: (opts.size || 128) + "px" },
      "aria-label": `${opts.label || "Share"}: ${fmt.pct(share)} (${f(value)} of ${f(total)})` });
    const seg = s("circle", { class: "seg", r: 15.9, cx: 21, cy: 21, pathLength: 100, "stroke-dasharray": "0 100", style: `stroke:${color}` });
    box.append(s("svg", { viewBox: "0 0 42 42", "aria-hidden": "true" }, s("circle", { class: "trk", r: 15.9, cx: 21, cy: 21 }), seg),
      h("div", { class: "rc" }, h("b", null, opts.center || fmt.pct(share).replace(/\.\d+%/, "%")), opts.label ? h("span", null, opts.label) : null));
    el.replaceChildren(box);
    const go = () => seg.setAttribute("stroke-dasharray", `${(share * 100).toFixed(2)} ${(100 - share * 100).toFixed(2)}`);
    reduced() ? go() : setTimeout(go, 30); // a timer, not rAF: still lands on the final value in a background tab
    hover(box, () => tip.rows(opts.label || "Share", [{ value: f(value), color, name: `of ${f(total)}` }]));
    return box;
  }

  /* ------------------------------------------------------------------ heat strip */
  /** heat(el, [{label, cells:[{v, title, sale?}]}], {fmt, diverging, label, low, high})
      Sequential blue for magnitude; profit-or-loss values use the diverging pair (rose, gray zero, teal). */
  function heat(el, grid, opts = {}) {
    const f = opts.fmt || fmt.num;
    const vals = grid.flatMap((r) => r.cells.map((c) => c && c.v)).filter(ok).map(Number);
    const lo = Math.min(...vals), hi = Math.max(...vals);
    const div = opts.diverging !== undefined ? opts.diverging : lo < 0 && hi > 0;
    const amax = Math.max(1e-9, ...vals.map(Math.abs));
    const fill = (v) => {
      if (div) {
        if (Math.abs(v) < amax * 0.04) return "color-mix(in oklab, var(--neutral) 55%, var(--panel))";
        const p = Math.round(30 + (Math.abs(v) / amax) * 70);
        return `color-mix(in oklab, var(${v > 0 ? "--pos" : "--neg"}) ${p}%, var(--panel))`;
      }
      const l = hi === lo ? 3 : 1 + Math.round(((v - lo) / (hi - lo)) * 4);
      return `var(--seq${l})`;   // single-hue sequential ramp (app.css --seq1..5)
    };
    const cols = Math.max(0, ...grid.map((r) => r.cells.length));
    const { body } = frame(el, { label: opts.label, table: () => ({ cols: [{ label: "Day" }, { label: "Value", n: true }],
      rows: grid.flatMap((r) => r.cells.filter((c) => c && ok(c.v)).map((c) => [c.title || r.label, f(c.v)])) }) });
    const cell = opts.cell || (cols <= 8 ? 26 : cols <= 16 ? 20 : 14);
    const wrap = h("div", { class: "heat-wrap", role: "img", "aria-label": opts.label || "Heat strip", style: { "--cell": cell + "px", "--hg": (cell >= 20 ? 3 : 2) + "px" } });
    const labels = h("div", { class: "heat-rows", "aria-hidden": "true" }, grid.map((r) => h("span", null, r.label)));
    const g = h("div", { class: "heat", style: { gridTemplateRows: `repeat(${grid.length},${cell}px)` } });
    for (let c = 0; c < cols; c++) {
      for (const r of grid) {
        const cell = r.cells[c];
        if (!cell || !ok(cell.v)) { g.append(h("i", { class: cell ? "none" : null, style: cell ? null : { visibility: "hidden" } })); continue; }
        const i = h("i", { class: ["v", cell.sale && "sale"], style: { background: fill(+cell.v) } });
        hover(i, () => tip.rows(cell.title || r.label, [{ value: f(+cell.v), color: fill(+cell.v), name: cell.sale ? "sale day" : "" }]));
        g.append(i);
      }
    }
    wrap.append(labels, g);
    const sw = div
      ? ["--neg", null, "--pos"].flatMap((k, j) => (k ? [70, 40].map((p) => (j === 0 ? p : 110 - p)).map((p) => `color-mix(in oklab, var(${k}) ${p}%, var(--panel))`) : ["color-mix(in oklab, var(--neutral) 55%, var(--panel))"]))
      : [1, 2, 3, 4, 5].map((l) => `var(--seq${l})`);
    body.append(wrap, h("div", { class: "scale" }, h("span", null, opts.low || (div ? "Loss" : "Low")), sw.map((c) => h("i", { style: { background: c } })),
      h("span", null, opts.high || (div ? "Profit" : "High")), grid.some((r) => r.cells.some((c) => c && c.sale)) ? h("span", { style: { marginLeft: "10px" } }, "• sale day") : null));
  }

  /* ------------------------------------------------------------------ controls */
  /** slider(el, {min,max,step,value,label,left,right,fmt,hint(v),onInput(v),onChange(v)}) - live value; onChange debounced 250ms. */
  function slider(el, o) {
    const id = "lv" + Math.random().toString(36).slice(2, 8);
    const f = o.fmt || ((v) => String(v));
    const input = h("input", { id, type: "range", min: o.min, max: o.max, step: o.step || 1, value: o.value });
    const out = h("output", { for: id, class: "num" });
    const hint = o.hint ? h("p", { class: "hint" }) : null;
    const box = h("div", { class: "lever" }, h("label", { for: id }, o.label || ""), out, h("span", null, o.left ?? f(o.min)), input, h("span", null, o.right ?? f(o.max)), hint);
    let t = 0;
    const paint = () => {
      const v = +input.value;
      input.style.setProperty("--f", ((v - o.min) / (o.max - o.min || 1)) * 100 + "%");
      out.textContent = f(v);
      input.setAttribute("aria-valuetext", f(v));
      if (hint) hint.textContent = typeof o.hint === "function" ? o.hint(v) || "" : o.hint;
      return v;
    };
    input.addEventListener("input", () => {
      const v = paint();
      o.onInput && o.onInput(v);
      clearTimeout(t); if (o.onChange) t = setTimeout(() => o.onChange(+input.value), 250);
    });
    paint();
    el.replaceChildren(box);
    return { get: () => +input.value, set(v) { input.value = v; paint(); }, input, el: box };
  }

  /** segmented(el, [{value,label}], value, onChange) - sliding indicator, aria-pressed. Returns {set, get}. */
  function segmented(el, options, value, onChange, { small = false, label, keepSeg = false } = {}) {
    // PRD 26: five or more choices read better as one dropdown than a long row of pills
    if (options.length > 4 && !keepSeg) {
      let cur = value;
      const sel = h("select", { class: ["seg-sel", small && "sm"], "aria-label": label || "Choose" },
        options.map((o) => h("option", { value: String(o.value), selected: o.value === cur || null, disabled: o.disabled || null, title: o.title || null }, o.label)));
      sel.addEventListener("change", () => {
        const o = options.find((x) => String(x.value) === sel.value); if (!o) return;
        const prev = cur; cur = o.value; if (prev !== cur || o.always) onChange && onChange(cur, prev);
      });
      const set = (v) => { cur = v; sel.value = String(v); };
      el.replaceChildren(sel);
      return { set, get: () => cur, el: sel };
    }
    const ind = h("i", { class: "ind", "aria-hidden": "true" });
    const seg = h("div", { class: ["seg", "noanim", small && "sm"], role: "group", "aria-label": label || null }, ind);
    let cur = value;
    const btns = options.map((o) => {
      const b = h("button", { type: "button", "aria-pressed": String(o.value === cur), title: o.title || null }, o.label);
      b.addEventListener("click", () => { const prev = cur; set(o.value); if (prev !== o.value || o.always) onChange && onChange(o.value, prev); });
      seg.append(b);
      return b;
    });
    function place() {
      const i = options.findIndex((o) => o.value === cur), b = btns[i];
      if (!b || !b.offsetWidth) { ind.style.width = "0"; return; }
      ind.style.width = b.offsetWidth + "px"; ind.style.transform = `translateX(${b.offsetLeft}px)`;
    }
    function set(v) { cur = v; btns.forEach((b, i) => b.setAttribute("aria-pressed", String(options[i].value === v))); place(); }
    el.replaceChildren(seg);
    requestAnimationFrame(() => { place(); requestAnimationFrame(() => seg.classList.remove("noanim")); });
    ro && new ResizeObserver(place).observe(seg);
    document.fonts && document.fonts.ready.then(place);
    return { set, get: () => cur, el: seg };
  }

  /** toggle(el, {on, label, onChange(on)}) */
  function toggle(el, { on, label, onChange } = {}) {
    const input = h("input", { type: "checkbox", role: "switch" });
    input.checked = !!on;
    input.addEventListener("change", () => onChange && onChange(input.checked));
    const box = h("label", { class: "sw" }, input, h("i", { "aria-hidden": "true" }), label || "");
    el.replaceChildren(box);
    return { get: () => input.checked, set(v) { input.checked = !!v; }, input };
  }

  /* ------------------------------------------------------------------ Unified Voice Recorder (MediaRecorder + /api/desk/launch/transcribe + SpeechRecognition fallback) */
  const voice = {
    create(opts = {}) {
      let rec = null, stream = null, chunks = [], tick = 0, sec = 0, sr = null, shadowText = "";
      let recording = false, transcribing = false;
      const maxSec = opts.maxSec || 75;
      const callApi = opts.api || api;
      const emitState = () => { if (opts.onState) opts.onState({ recording, transcribing, sec }); };

      function stopShadow() {
        if (sr) { try { sr.stop(); } catch (e) { /* noop */ } sr = null; }
      }

      async function toggle() {
        if (recording) {
          stopShadow();
          if (rec && rec.state === "recording") { try { rec.stop(); } catch (e) { /* noop */ } }
          return;
        }
        if (transcribing) return;

        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
        const canRec = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && typeof MediaRecorder !== "undefined");

        if (!canRec) {
          if (!SR) {
            if (opts.onError) opts.onError(new Error("Microphone is unavailable in this browser."));
            return;
          }
          sr = new SR();
          sr.lang = opts.lang || "en-IN";
          sr.interimResults = false;
          sr.continuous = true;
          shadowText = "";
          recording = true; sec = 0; emitState();
          tick = setInterval(() => { sec += 1; emitState(); if (sec >= maxSec) stopShadow(); }, 1000);
          sr.onresult = (e) => {
            const spoken = Array.from(e.results).map((r) => r[0] && r[0].transcript).filter(Boolean).join(" ").trim();
            if (spoken) shadowText = spoken;
          };
          sr.onerror = (e) => {
            clearInterval(tick); recording = false; sr = null; emitState();
            if (opts.onError) opts.onError(new Error(e && e.error === "not-allowed" ? "Allow microphone permission to speak." : "Voice input stopped. Check mic permission."));
          };
          sr.onend = () => {
            clearInterval(tick); recording = false; sr = null; emitState();
            if (shadowText && opts.onResult) opts.onResult(shadowText, "browser");
          };
          sr.start();
          return;
        }

        try {
          stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } catch (e) {
          const msg = e && (e.name === "NotAllowedError" || e.name === "PermissionDeniedError")
            ? "Allow microphone access in your browser/app settings to use voice input."
            : (e && e.name === "NotFoundError" ? "No microphone detected on this device." : "Could not access microphone.");
          if (opts.onError) opts.onError(new Error(msg));
          return;
        }

        const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"].find(
          (m) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)
        ) || "";
        chunks = [];
        shadowText = "";
        try {
          rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
        } catch (e) {
          rec = new MediaRecorder(stream);
        }
        rec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) chunks.push(ev.data); };
        rec.onstop = async () => {
          clearInterval(tick);
          stopShadow();
          if (stream) { stream.getTracks().forEach((tr) => tr.stop()); stream = null; }
          recording = false;
          const blobType = (rec && rec.mimeType) || mime || "audio/webm";
          const blob = new Blob(chunks, { type: blobType });
          rec = null; chunks = [];
          if (blob.size < 160) {
            if (shadowText && opts.onResult) opts.onResult(shadowText, "browser");
            emitState();
            return;
          }
          transcribing = true;
          emitState();
          try {
            const b64 = await new Promise((resolve, reject) => {
              const fr = new FileReader();
              fr.onload = () => resolve(String(fr.result || ""));
              fr.onerror = () => reject(new Error("Could not read recording"));
              fr.readAsDataURL(blob);
            });
            const res = await callApi("/api/desk/launch/transcribe", {
              method: "POST",
              body: { audio_base64: b64, mime_type: blobType },
            });
            if (res && res.text && opts.onResult) {
              opts.onResult(String(res.text).trim(), res.provider || "server");
            } else if (shadowText && opts.onResult) {
              opts.onResult(shadowText, "browser");
            } else if (opts.onError) {
              opts.onError(new Error("No speech detected. Try speaking closer to the mic."));
            }
          } catch (err) {
            if (shadowText && opts.onResult) {
              opts.onResult(shadowText, "browser");
            } else if (opts.onError) {
              opts.onError(err);
            }
          }
          transcribing = false;
          emitState();
        };

        // Run silent browser SpeechRecognition in parallel as an instant zero-cost safety net
        if (SR) {
          try {
            sr = new SR();
            sr.lang = opts.lang || "en-IN";
            sr.interimResults = false;
            sr.continuous = true;
            sr.onresult = (e) => {
              const spoken = Array.from(e.results).map((r) => r[0] && r[0].transcript).filter(Boolean).join(" ").trim();
              if (spoken) shadowText = spoken;
            };
            sr.onerror = () => { /* ignore shadow errors; MediaRecorder backend handles it */ };
            sr.start();
          } catch (e) { sr = null; }
        }

        recording = true;
        sec = 0;
        rec.start(250);
        tick = setInterval(() => {
          sec += 1;
          emitState();
          if (sec >= maxSec && rec && rec.state === "recording") rec.stop();
        }, 1000);
        emitState();
      }

      return {
        toggle,
        stop: () => { if (recording) toggle(); },
        get state() { return { recording, transcribing, sec }; },
      };
    },
  };

  const charts = { spark, line, columns, bars, funnel, gauge, ring, heat, slider, segmented, toggle, redraw: redrawAll, ticks };

  window.UI = { api, fmt, h, s, toast, modal, drawer, info, why, skeleton, empty, charts, colors, campaignColor, icons, dates, tip, hover, esc, store, voice,
    scrollTop: () => scrollTop(), refreshTape: () => { buildTape(); buildStatus(); },
    syncLiveMeta: (opts) => startLiveTodaySync(opts),
    refreshLive: ({ full = false, scope = null, force = false } = {}) => {
      if (full) return startGlobalSync();
      return manualPull({ scope: scope || pageScope(state.screen), force });   // once per 15 min unless forced (T12)
    },
    reconcileYesterday: (opts) => startReconcileSync(opts),
    pageScope: (screenId) => pageScope(screenId || state.screen),
    getSyncState: () => getSyncStateSnapshot(),
    reportSyncTime: (iso) => reportSyncTime(iso),
    openAddBrand: () => openAddBrand(),
    getRange: () => (state.range ? { ...(linkedProfitRange() || state.range) } : null),
    setRange: (preset, custom = null) => applyRange(preset, custom),
    /** the header's date picker for any button: rangePicker({btn, host, get, onApply, compare, align}) */
    rangePicker: (opts) => rangePicker(opts),
    exportExcel: (scope = "all", opts = {}) => downloadExcel(scope, opts),
    /** true when the owner keeps costs and profit from this person (GET /api/me see_money: false); the server scrubs them */
    get moneyHidden() { return state.money === false; } };
  window.SCREENS = window.SCREENS || [];

  /* ================================================================== the shell */
  /* Simpler 3-tier nav (docs/SPEC.md):
     1. Daily desk (always visible): Overview, Ads Manager, Actions, Analysis, Plan next, Launch, Playbooks, Copilot
     2. Weekly review (collapsible): Profit, Budget, Pacing, Channels mix, Stock, Experiments, Signals, Lift, Simulator, Lessons, Ads, Agent, Approvals, Goals
     3. Setup & data (collapsible): Data, Sources, Input costs, Shipping, Costs, Profit to Meta, Memory, Learning, Rules, Log, Traces, People, Setup, Settings */
  /* The places (PRD-21 section 7): one way to do each job. The tabs inside each place live in hubs.js (HUBS); old
     #hashes redirect there (AIB_HUBS.canonical). */
  const ORDER = [
    // 1. Command (ungrouped top: the brand, the Board where every proposal waits, Atlas)
    "brand-overview", "board", "bottleneck", "chat",
    // 2. Growth Channels (Meta, Google, Launch Studio, Creative, SEO, Landing Pages, Retention, Mix)
    "today", "google-overview", "launch", "creative-static", "seo-geo", "lp-builder", "ret-overview", "mix",
    // 3. Intelligence (Profit & Costs, Brand Brain, Simulator, Forecast, Experiments)
    "profit", "brandbrain", "simulator", "oracle", "experiment-log",
    // 4. Agency (Brand Portfolio & CRM)
    "agency-matrix",
    // 5. Workspace (Guide, Settings: workspace, brand setup, people, modules, connections, sources, data)
    "library", "guide", "settings",
  ];
  // A look's own first screens go first (the Town look sets window.AIB_NAV_FIRST = ["town"]; core/console/ui_town/)
  ORDER.unshift(...(window.AIB_NAV_FIRST || []));
  const GROUP_ORDER = [null, "Growth Channels", "Intelligence", "Agency", "Workspace"];
  const GROUP_OF = {
    // 2. Growth Channels
    today: "Growth Channels", "google-overview": "Growth Channels", launch: "Growth Channels", "creative-static": "Growth Channels",
    "seo-geo": "Growth Channels", "lp-builder": "Growth Channels", "ret-overview": "Growth Channels", mix: "Growth Channels",
    // 3. Intelligence
    profit: "Intelligence", brandbrain: "Intelligence", simulator: "Intelligence", oracle: "Intelligence", "experiment-log": "Intelligence",
    // 4. Agency
    "agency-matrix": "Agency",
    // 5. Workspace
    library: "Workspace", guide: "Workspace", settings: "Workspace",
  };
  /** the nav's group labels (Linear-style); the first group is the Overall Brand hub */
  const GROUPS = GROUP_ORDER;
  const MOBILE_PRIMARY = new Set([...(window.AIB_NAV_FIRST || []), "brand-overview", "today", "board", "chat"]);   // the town look adds "town"
  const SHORT_LABELS = {
    "brand-overview": "Overall", today: "Meta", brandbrain: "Brain", coherence: "Coherence", "experiment-log": "Tests",
    founder: "Founder", "founder-stock": "Stock", manager: "Ads", board: "Board", bottleneck: "Bottleneck", analysis: "Analysis", "agency-matrix": "Agency",
    "google-overview": "Google", "google-keywords": "Keywords", "google-audit": "G-Audit",
    launch: "Launch", "creative-static": "Creative", "seo-geo": "SEO", "lp-builder": "Pages",
    "ret-overview": "Retention", "ret-email": "Email", "ret-flows": "Flows", "ret-messages": "SMS",
    guide: "Guide", library: "Skills",
  };
  function groupOf(id) {
    const hub = window.AIB_HUBS && window.AIB_HUBS.resolve(id);
    const key = hub ? hub.hub.id : id;
    return Object.prototype.hasOwnProperty.call(GROUP_OF, key) ? GROUP_OF[key] : null;
  }
  const state = { brand: null, range: null, screen: null, token: 0, impact: undefined, money: true };
  /** screens that are mostly costs and profit: left out of the nav when the owner hides money from this person */
  const MONEY_SCREENS = new Set(["profit", "goals", "costs", "inputs", "capi", "founder", "founder-stock", "history", "oracle"]);
  const moneyOff = (id) => state.money === false && MONEY_SCREENS.has(id);
  /** a hub tab is off when its own screen's when(state) says so (founder-only screens) */
  const tabOff = (id) => {
    const sc = (window.SCREENS || []).find((x) => x && x.id === id && !x._hubPlaceholder);
    if (sc && typeof sc.when === "function") return !shown(sc);
    const w = window.AIB_HUBS && window.AIB_HUBS.whenFor && window.AIB_HUBS.whenFor(id);   // not loaded yet: the same rule
    return !!(w && !shown({ when: w }));
  };

  /** a screen may set when(state) -> false to stay out of the nav for this brand (Founder: state.brand.founder_mode) */
  const shown = (x) => { if (typeof x.when !== "function") return true; try { return !!x.when(state); } catch (e) { return false; } };
  function sorted({ all = false } = {}) {
    const seen = new Set();
    const isChild = (id) => !!(window.AIB_HUBS && window.AIB_HUBS.isChildOnly(id));
    const H = window.AIB_HUBS;   // module switches: a place goes when all its tabs are off; a lone screen when it is off
    const blocked = (id) => !!(H && H.isBlocked && (H.labelOf(id) ? H.hubBlocked(id) : H.isBlocked(id)));
    return window.SCREENS.filter((x) => x && x.id && !isChild(x.id) && !blocked(x.id) && !seen.has(x.id) && seen.add(x.id) && shown(x) && (all || !moneyOff(x.id)))
      .sort((a, b) => (ORDER.indexOf(a.id) < 0 ? 8.5 : ORDER.indexOf(a.id)) - (ORDER.indexOf(b.id) < 0 ? 8.5 : ORDER.indexOf(b.id)));
  }

  /** The date presets, as in Ads Manager. "Last N days" ends yesterday. Today is read live from Meta: the warehouse
      holds whole days only, up to the brand's data_to. */
  const RANGES = [
    ["today", "Today"], ["yesterday", "Yesterday"], ["today_yesterday", "Today and yesterday"],
    ["7d", "Last 7 days"], ["14d", "Last 14 days"], ["28d", "Last 28 days"], ["30d", "Last 30 days"], ["90d", "Last 90 days"],
    ["this_week", "This week"], ["last_week", "Last week"], ["this_month", "This month"], ["last_month", "Last month"],
    ["12m", "Last 12 months"], ["max", "Maximum"]];
  const RANGE_LABEL = Object.fromEntries([...RANGES, ["custom", "Custom"]]);
  /** today in this browser's time zone, yyyy-mm-dd */
  const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
  /** the days a preset asks for, before they are clipped to the data: {from, to} */
  function presetDays(preset, custom) {
    const t = todayIso(), y = dates.add(t, -1), b = state.brand || {};
    const n = { "7d": 7, "14d": 14, "28d": 28, "30d": 30, "90d": 90, "12m": 365 }[preset];
    if (n) return { from: dates.add(t, -n), to: y };
    const mon = dates.add(t, -dates.dow(t)), first = t.slice(0, 8) + "01";
    switch (preset) {
      case "today": return { from: t, to: t };
      case "yesterday": return { from: y, to: y };
      case "today_yesterday": return { from: y, to: t };
      case "this_week": return { from: mon, to: t };
      case "last_week": return { from: dates.add(mon, -7), to: dates.add(mon, -1) };
      case "this_month": return { from: first, to: t };
      case "last_month": { const e = dates.add(first, -1); return { from: e.slice(0, 8) + "01", to: e }; }
      case "max": return { from: (b.data_from && b.data_from !== "None") ? b.data_from : dates.add(t, -365), to: t };
      case "custom": if (custom && custom.from && custom.to) return { from: custom.from, to: custom.to }; break;
    }
    return null;
  }
  /** {preset, label, from, to, days, asked:{from,to}, live, clipped}. from/to are the whole days the warehouse holds
      (what every screen reads); asked is what was picked; live = the pick includes today (read live on Today);
      clipped = the data stops before the pick does. A pick wholly after the data falls back to the last day there is. */
  function computeRange(preset, custom) {
    const b = state.brand || {};
    const last = (b.data_to && b.data_to !== "None") ? b.data_to : dates.iso(Date.now() - 864e5);
    const first = (b.data_from && b.data_from !== "None") ? b.data_from : "2000-01-01";
    let asked = presetDays(preset, custom);
    if (!asked) { preset = "30d"; asked = presetDays(preset); }
    // Never silently snap Yesterday or an explicit date backwards to an older day in the warehouse:
    // always query the exact dates the user selected, and flag missing_data honestly if warehouse lags.
    const from = asked.from < first && preset === "max" ? first : asked.from;
    const to = asked.to;
    return { preset, label: RANGE_LABEL[preset] || "Custom", from, to, days: dates.days(from, to), asked,
      live: asked.to >= todayIso(), clipped: asked.to > last, missing_data: asked.to > last && asked.to < todayIso() };
  }

  // Report links carry their own dates. Returning to the previous screen restores its date choice.
  function linkedProfitRange() {
    if (state.screen !== "profit") return null;
    const [, , from, to] = location.hash.split("/");
    const valid = (day) => /^\d{4}-\d{2}-\d{2}$/.test(day) && Number.isFinite(Date.parse(day)) && dates.iso(Date.parse(day)) === day;
    return valid(from) && valid(to) && from <= to ? computeRange("custom", { from, to }) : null;
  }

  function ctx() {
    return { api, fmt, range: { ...(linkedProfitRange() || state.range) }, brand: state.brand, params: (location.hash.slice(1).split("/").slice(1)), impact: loadImpact,
      go(hash) { location.hash = hash.startsWith("#") ? hash : "#" + hash; }, refreshBadges };
  }

  function progress(on) {
    const p = document.getElementById("progress");
    if (!p) return;
    if (on) { p.className = "progress"; void p.offsetWidth; p.className = "progress run"; }
    else { p.className = "progress done"; }
  }

  function openMobileMenu() {
    const cur = state.screen;
    const items = sorted();
    const grouped = GROUP_ORDER.map((gname) => ({
      title: gname || "Overall Brand",
      items: items.filter((sc) => groupOf(sc.id) === gname),
    })).filter((g) => g.items.length);
    const close = drawer({
      title: "All screens",
      sub: state.brand ? state.brand.name : "AI Blocks D2C Town",
      body(el) {
        el.classList.add("rail-sheet");
        for (const g of grouped) {
          el.append(
            h("section", { class: "rail-sh-sec" },
              h("h3", null, g.title),
              h("div", { class: "rail-sh-grid" }, g.items.map((sc) => {
                const a = h("a", { href: "#" + sc.id, class: ["rail-sh-item", sc.id === cur && "on"], "aria-current": sc.id === cur ? "page" : null,
                  onclick: () => close() },
                  h("span", { class: "ico", html: sc.icon || "", "aria-hidden": "true", style: { display: "contents" } }),
                  h("span", { class: "lbl" }, sc.label));
                const badgeEl = document.querySelector(`#rail a[data-id="${sc.id}"] .badge`);
                if (badgeEl && !badgeEl.hidden && badgeEl.textContent) a.append(h("b", { class: "badge" }, badgeEl.textContent));
                return a;
              }))));
        }
      },
    });
  }

  function syncRailGroupBadges() {
    for (const sec of document.querySelectorAll("#rail .rail-sec")) {
      const gb = sec.querySelector(".rail-gbadge");
      if (!gb) continue;
      let sum = 0;
      for (const b of sec.querySelectorAll(".rail-sec-body a .badge")) {
        if (!b.hidden) sum += parseInt(b.textContent, 10) || 1;
      }
      gb.hidden = !sum;
      gb.textContent = sum > 99 ? "99+" : String(sum);
    }
    const moreBtn = document.getElementById("rail-more");
    if (moreBtn) {
      const mb = moreBtn.querySelector(".badge");
      let sum = 0;
      for (const a of document.querySelectorAll("#rail a[data-id]")) {
        if (MOBILE_PRIMARY.has(a.dataset.id)) continue;
        const b = a.querySelector(".badge");
        if (b && !b.hidden) sum += parseInt(b.textContent, 10) || 1;
      }
      if (mb) { mb.hidden = !sum; mb.textContent = sum > 99 ? "99+" : String(sum); }
    }
  }

  function buildRail() {
    const rail = document.getElementById("rail");
    rail.replaceChildren();
    const items = sorted();
    const activeGroups = [];
    for (const gname of GROUP_ORDER) {
      const list = items.filter((sc) => groupOf(sc.id) === gname);
      if (list.length) activeGroups.push({ name: gname, items: list });
    }
    rail.dataset.groups = JSON.stringify(activeGroups.map((g) => g.name));
    rail.dataset.kGroups = String(activeGroups.length);
    let nat = 0;
    activeGroups.forEach((grp, gi) => {
      if (gi > 0) rail.append(h("hr", { "aria-hidden": "true" }));
      for (const sc of grp.items) {
        const mob = MOBILE_PRIMARY.has(sc.id);
        const navLabel = (window.AIB_HUBS && window.AIB_HUBS.labelOf(sc.id)) || sc.label;
        rail.append(h("a", {
          href: "#" + sc.id,
          class: [sc.id === "settings" && "end", mob && "mob-main"],
          dataset: { id: sc.id, grp: String(gi), nat: String(nat++), short: SHORT_LABELS[sc.id] || navLabel },
          title: navLabel,
        },
          h("span", { class: "ico", html: sc.icon || "", "aria-hidden": "true", style: { display: "contents" } }),
          h("span", { class: "lbl" }, navLabel),
          h("span", { class: "lbl-mob", "aria-hidden": "true" }, SHORT_LABELS[sc.id] || navLabel),
          h("b", { class: "badge", hidden: true, "aria-hidden": "true" })));
      }
    });
    const more = h("button", { type: "button", id: "rail-more", class: "rail-more-btn", "aria-label": "More screens", onclick: openMobileMenu },
      h("span", { class: "ico", "aria-hidden": "true", html: '<svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/></svg>' }),
      h("span", { class: "lbl-mob" }, "More"),
      h("b", { class: "badge", hidden: true, "aria-hidden": "true" }));
    rail.append(more);
    if (window.K && window.K.rail) window.K.rail(rail);   // kit.js: collapsible groups, favourites, hidden and reordered items
    // Hover-prefetch: warm server + client cache on pointer hover so screen switches feel instantaneous
    const prefetchFor = (id) => {
      const r = state.range || {};
      const rq = r.live && r.asked ? r.asked : r;
      const qs = rq.from && rq.to ? `from=${encodeURIComponent(rq.from)}&to=${encodeURIComponent(rq.to)}` : "";
      const whQs = r.from && r.to ? `from=${encodeURIComponent(r.from)}&to=${encodeURIComponent(r.to)}` : "";
      const urls = {
        // Hover warms only light reads. Never the Simulator's vector map (~860 KB, opens on click), the agents
        // overview (its GET can run the agent loop) or the agency matrix (reads every brand's warehouse).
        "brand-overview": [`/api/desk/brand/overview?${qs ? qs + "&" : ""}pulse=later`],
        "control-center": ["/api/desk/control/health", "/api/desk/control/flow"],
        today: qs ? [`/api/today?${qs}`, `/api/desk/overview?${qs}`] : ["/api/desk/overview"],
        "google-overview": qs ? [`/api/desk/google/overview?${qs}`] : ["/api/desk/google/overview"],
        manager: qs ? [`/api/manager?${qs}&level=campaign&show=delivery`] : [],
        board: ["/api/desk/board"],
        profit: whQs ? [`/api/profit?${whQs}&days=all`] : [],
        costs: ["/api/costs"],
        mix: ["/api/mix"],
        settings: ["/api/settings", "/api/models"],
      }[id] || [];
      for (const u of urls) {
        if (PREFETCHED.has(u)) continue;
        PREFETCHED.add(u);
        api(u).catch(() => PREFETCHED.delete(u));
      }
    };
    let pfTimer = 0;
    rail.addEventListener("pointerover", (e) => {
      const a = e.target.closest?.("a[data-id]");
      if (!a || a.dataset.id === state.screen) return;
      clearTimeout(pfTimer);
      pfTimer = setTimeout(() => {
        if (window.AIB_HUBS) window.AIB_HUBS.prefetch(a.dataset.id);
        prefetchFor(a.dataset.id);
      }, 50);
    });
    rail.addEventListener("pointerout", () => clearTimeout(pfTimer));
  }

  /** GET /api/impact, shared by the top-bar pill and Today. null when the endpoint is missing or fails. Cached 30s. */
  let impactAt = 0, impactP = null;
  function loadImpact({ fresh = false } = {}) {
    if (impactP && Date.now() - impactAt < (fresh ? 5000 : 30000)) return impactP;   // one simulator run at a time at boot
    impactAt = Date.now();
    impactP = api("/api/impact").catch(() => null).then((d) => { state.impact = d; pill(d); return d; });
    return impactP;
  }
  function pill(d) {
    const a = document.getElementById("on-table");
    if (!a) return;
    const n = d && d.headline ? d.headline.total_per_month : NaN;
    if (!ok(n)) { a.hidden = true; return; }
    a.hidden = false;
    a.classList.toggle("zero", !(+n > 0));
    a.replaceChildren(h("i", { "aria-hidden": "true" }), h("b", { class: "num" }, fmt.inr(n)), h("span", null, "/mo on the table"));
    a.setAttribute("aria-label", `${fmt.inr(n)} a month on the table: review actions`);
    a.title = "Money the agent can move this month";
  }

  async function refreshBadges() {
    // Defer /api/impact slightly so it never contends with the active screen's DuckDB reads on boot.
    setTimeout(() => { if (!document.hidden) loadImpact({ fresh: false }); }, 900);
    const c = ctx();
    await Promise.all(sorted().filter((sc) => typeof sc.badge === "function").map(async (sc) => {
      const a = document.querySelector(`#rail a[data-id="${sc.id}"]`);
      if (!a) return;
      const b = a.querySelector(".badge");
      let n = 0;
      try { n = +(await sc.badge(c)) || 0; } catch (e) { n = 0; }
      b.hidden = !n; b.textContent = n > 99 ? "99+" : String(n);
      a.setAttribute("aria-label", n ? `${sc.label}, ${n} waiting` : sc.label);
    }));
    syncRailGroupBadges();
  }

  function routeId() {
    const raw = location.hash.slice(1).split("/")[0];
    const H = window.AIB_HUBS;
    const id = raw && H && H.canonical ? H.canonical(raw) : raw;   // old #hashes (#actions -> #board) still open
    if (id && H && H.resolve(id)) {
      if (!(H.isBlocked && H.isBlocked(id))) return id;
      const next = H.firstOpen && H.firstOpen(id, tabOff);   // a module that is off: the next open tab of its place
      if (next) return next;
    }
    const list = sorted();
    if (moneyOff(id) && sorted({ all: true }).some((x) => x.id === id)) return id;   // a link to a hidden screen says so
    return list.some((x) => x.id === id) ? id : (list[0] && list[0].id);
  }

  async function show({ keep = false } = {}) {
    const id = routeId();
    const hubHit = window.AIB_HUBS && window.AIB_HUBS.resolve(id);
    const navId = hubHit ? hubHit.hub.id : id;
    const sc = sorted({ all: true }).find((x) => x.id === navId) || sorted({ all: true }).find((x) => x.id === id);
    const main = document.getElementById("view") || document.getElementById("main");
    if (!sc && !hubHit) { empty(main, { title: "No screens loaded", hint: "The screen files did not load. Reload the page.", icon: "error" }); return; }
    const hashParts = location.hash.slice(1).split("/");
    if (hashParts[0] !== id) history.replaceState(null, "", "#" + [id, ...(hashParts[0] && window.AIB_HUBS && window.AIB_HUBS.canonical && window.AIB_HUBS.canonical(hashParts[0]) === id ? hashParts.slice(1) : [])].join("/"));
    const my = ++state.token, changed = state.screen !== id;
    state.screen = id;
    const brandHero = id === "brand-overview";
    const today = id === "today";
    const dispLabel = hubHit ? hubHit.hub.label : sc.label;
    const title = document.getElementById("screen-title");
    title.classList.remove("crumb-path");
    title.textContent = brandHero ? state.brand.name : dispLabel;   // a place's screen turns this into its path (hubs.js)
    if (!hubHit && window.AIB_HUBS && window.AIB_HUBS.clearTree) window.AIB_HUBS.clearTree();
    title.closest(".head").classList.toggle("head--today", brandHero || today);
    document.getElementById("head-brand-avatar").hidden = !brandHero;
    document.getElementById("today-ads-link").hidden = !today;
    // Other screens keep the brand and section as breadcrumbs beside their title.
    const crumbs = document.getElementById("crumbs"), grp = groupOf(navId);
    if (crumbs) {
      crumbs.hidden = brandHero;
      // the brand links home; the group is a label (it is a heading in the sidebar, not a page)
      const grpFirst = grp ? sorted().find((x) => groupOf(x.id) === grp) : null;   // the group opens its first place
      crumbs.replaceChildren(...[state.brand && state.brand.name ? h("span", null, h("a", { href: "#brand-overview", class: "crumb-link" }, state.brand.name)) : null,
        grp ? h("span", null, grpFirst ? h("a", { href: "#" + grpFirst.id, class: "crumb-link" }, grp) : grp) : null].filter(Boolean));
    }
    const sinfo = document.getElementById("screen-info");
    const aboutVal = (sc && sc.about) || (hubHit && hubHit.hub.about) || null;
    if (sinfo) sinfo.replaceChildren(...(aboutVal ? [info(fmt.cur(aboutVal), { label: "About this screen" })] : []));
    const usesDates = hubHit ? window.AIB_HUBS.usesDates(hubHit) : !!(sc && sc.dates);   // only screens that read ctx.range show the range bar
    if (usesDates && state.rangeText) state.rangeText();
    for (const rid of ["range", "range-text"]) { const r = document.getElementById(rid); if (r) r.hidden = !usesDates; }
    const docLabel = hubHit && hubHit.leafTab.id !== hubHit.hub.id ? `${hubHit.leafTab.label} · ${hubHit.hub.label}` : dispLabel;
    const appN = window.AIB_APP_NAME || "D2C Town";   // unified AI Blocks D2C Town branding everywhere
    document.title = state.brand ? `${docLabel} · ${state.brand.name} · ${appN}` : `${docLabel} · AI Blocks ${appN}`;
    for (const a of document.querySelectorAll("#rail a")) {
      const cur = a.dataset.id === navId;
      cur ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
      if (cur) {
        const sec = a.closest(".rail-sec");
        if (sec && !sec.classList.contains("open")) {
          sec.classList.add("open");
          const btn = sec.querySelector(".rail-toggle");
          if (btn) btn.setAttribute("aria-expanded", "true");
        }
      }
    }
    const moreBtn = document.getElementById("rail-more");
    if (moreBtn) moreBtn.classList.toggle("on", !MOBILE_PRIMARY.has(navId));
    tip.hide();
    progress(true);
    const page = h("div", { class: "page", "data-screen": id });
    const old = main.querySelector(":scope > .page:not(.next)");
    const soft = keep && !changed && old;
    if (soft) { old.classList.add("stale"); page.classList.add("next"); main.append(page); }
    else { main.replaceChildren(page); if (changed) scrollTop(); }
    try {
      if (moneyOff(id) && !hubHit) empty(page, { title: "Hidden by the owner", hint: "Costs and profit are private on this console.", icon: "empty" });
      else {
        if (hubHit) {
          await window.AIB_HUBS.renderHub(page, ctx(), hubHit, { moneyOff, off: tabOff });
        } else {
          await sc.render(page, ctx());
        }
        // PRD-21 T12: opening a screen never starts a pull. Numbers refresh on the nightly job, the always-on
        // schedule, or the Refresh button (at most once per 15 min unless forced).
      }
    }
    catch (e) {
      if (my === state.token) {
        console.warn(e);
        // A core file (kit.js) that did not arrive whole leaves window.K empty and every screen fails. Reload the page
        // once to fetch it again; if it is still missing, name the file and the browser's error instead.
        const coreMissing = !window.K;
        const lastReload = Number(sess.get("aib-core-reload") || 0);
        if (coreMissing && Date.now() - lastReload > 60000) { sess.set("aib-core-reload", String(Date.now())); location.reload(); return; }
        const why = coreMissing ? `A console file did not load (${LOAD_ERRORS.join("; ") || "kit.js"}). Reload the page to fetch it again.` : e.message;
        empty(page, { title: e.code === "warehouse_busy" ? "Reports are temporarily busy" : "This screen could not load",
          hint: why, icon: "error", action: { label: coreMissing ? "Reload page" : "Try again", onClick: () => coreMissing ? location.reload() : show() } });
      }
    }
    if (my !== state.token) { page.remove(); return; }
    if (soft) { for (const p of main.querySelectorAll(":scope > .page")) if (p !== page) p.remove(); page.classList.remove("next"); }
    progress(false);
  }

  const sess = {
    get(k) { try { return sessionStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { sessionStorage.setItem(k, v); } catch (e) { /* private window */ } },
  };
  const DP_CAL = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/></svg>';
  const DP_CARET = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10l5 5 5-5"/></svg>';
  const DP_CHEV = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d < 0 ? "M15 6l-6 6 6 6" : "M9 6l6 6-6 6"}"/></svg>`;
  const EXP_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M12 18v-6"/><path d="m9.5 15.5 2.5 2.5 2.5-2.5"/></svg>';

  let exportBusy = false;
  async function downloadExcel(scope = "all", { founderPeriod = "all" } = {}) {
    if (exportBusy) { toast("An Excel workbook is already being prepared…", "warn"); return; }
    exportBusy = true;
    const btn = document.getElementById("export-excel-btn");
    const lbl = btn && btn.querySelector(".exp-lbl");
    const prevText = lbl ? lbl.textContent : "Export Excel";
    if (btn) { btn.classList.add("is-busy"); btn.disabled = true; }
    if (lbl) lbl.textContent = "Exporting…";
    try {
      const r = linkedProfitRange() || state.range;
      const from = (r && ((r.live && r.asked && r.asked.from) || r.from || (r.asked && r.asked.from))) || "";
      const to = (r && ((r.live && r.asked && r.asked.to) || r.to || (r.asked && r.asked.to))) || "";
      toast("Building formatted Excel workbook…", "ok");
      // Desktop app (PyWebView): use native Windows Save dialog + 1-click "Open in Excel" toast
      if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.save_excel === "function") {
        const res = await window.pywebview.api.save_excel(scope || "all", from, to, founderPeriod || "all");
        if (res && res.cancelled) {
          toast("Export cancelled.", "warn");
          return;
        }
        if (!res || res.error) {
          throw new Error((res && res.error) || "Could not save Excel workbook.");
        }
        const act = res.path && typeof window.pywebview.api.open_file === "function"
          ? { action: { label: "Open in Excel", onClick: () => window.pywebview.api.open_file(res.path) } }
          : undefined;
        toast(`Saved ${res.filename || "Excel workbook"}`, "ok", act);
        return;
      }
      const qs = new URLSearchParams({ scope: scope || "all" });
      if (from) qs.set("from", from);
      if (to) qs.set("to", to);
      if (founderPeriod) qs.set("founder_period", founderPeriod);
      const resp = await fetch(`/api/export/excel?${qs.toString()}`);
      const srvBrand = resp.headers && resp.headers.get && resp.headers.get("X-Brand-Id");
      if (srvBrand && state.brand && state.brand.id && srvBrand !== state.brand.id) {
        location.reload();
        return;
      }
      if (!resp.ok) {
        let msg = `${resp.status} ${resp.statusText}`;
        try { const j = await resp.json(); if (j && j.error) msg = j.error; } catch (e) { /* noop */ }
        throw new Error(msg);
      }
      const blob = await resp.blob();
      const cd = resp.headers.get("Content-Disposition") || "";
      const m = /filename="([^"]+)"/.exec(cd);
      const fname = (m && m[1]) || `${(state.brand && state.brand.id) || "report"}-${scope || "all"}.xlsx`;
      const url = URL.createObjectURL(blob);
      const a = h("a", { href: url, download: fname, style: { display: "none" } });
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      toast(`Downloaded ${fname}`, "ok");
    } catch (e) {
      toast(e.message || "Could not build Excel export.", "err");
    } finally {
      exportBusy = false;
      if (btn) { btn.classList.remove("is-busy"); btn.disabled = false; }
      if (lbl) lbl.textContent = prevText;
    }
  }

  function buildExport() {
    const wrap = document.getElementById("export-wrap");
    if (!wrap) return;
    let menu = null;
    let allTimeFounder = true;
    const btn = h("button", {
      type: "button",
      id: "export-excel-btn",
      class: "btn line sm exp-btn",
      "aria-haspopup": "menu",
      "aria-expanded": "false",
      title: "Download formatted multi-sheet Excel workbook (.xlsx)",
    },
      h("span", { class: "exp-ic", html: EXP_ICON }),
      h("span", { class: "exp-lbl" }, "Export Excel"),
      h("span", { class: "dp-ic", html: DP_CARET }));
    wrap.replaceChildren(btn);

    const close = (refocus = false) => {
      if (!menu) return;
      menu.remove();
      menu = null;
      btn.setAttribute("aria-expanded", "false");
      document.removeEventListener("pointerdown", onOut, true);
      document.removeEventListener("keydown", onKey, true);
      if (refocus) btn.focus();
    };
    const onOut = (e) => { if (menu && !menu.contains(e.target) && !btn.contains(e.target)) close(false); };
    const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(true); } };

    btn.addEventListener("click", () => {
      if (menu) return close(true);
      const b = state.brand || {};
      const isFounder = !!b.founder_mode && state.money !== false;
      const r = linkedProfitRange() || state.range;
      const from = (r && ((r.live && r.asked && r.asked.from) || r.from)) || "";
      const to = (r && ((r.live && r.asked && r.asked.to) || r.to)) || "";
      const rangeLbl = from && to ? (from === to ? fmt.date(from, { year: true }) : fmt.range(from, to)) : "Latest range";

      const run = (scope) => {
        close(false);
        downloadExcel(scope, { founderPeriod: allTimeFounder ? "all" : "range" });
      };

      const item = (scope, title, sub, primary = false) => h("button", {
        type: "button",
        role: "menuitem",
        class: ["exp-item", primary && "is-primary"],
        onclick: () => run(scope),
      },
        h("div", { class: "exp-it-top" },
          h("span", { class: "exp-it-t" }, title),
          h("span", { class: "exp-ext" }, ".xlsx")),
        h("span", { class: "exp-it-s" }, sub));

      const packs = [
        item("all", "All Data (Complete Workbook)",
          isFounder ? "P&L, Balance Sheet, Cash Flow, ROAS/POAS & Analysis" : "ROAS/POAS, Campaigns, Funnel, Analysis & COGS",
          true),
        h("div", { class: "exp-sep" }),
        h("div", { class: "exp-sec-h" }, "Focused Packs"),
        item("executive", "Performance, ROAS & POAS", "KPIs, Campaigns, Ad Sets, Funnel & Mix"),
      ];
      if (state.money !== false) {
        packs.push(item("financials",
          isFounder ? "Financial Statements" : "Profitability & Margins",
          isFounder ? "P&L, Balance Sheet, Cash Flow, GST & Orders" : "Profit, ROAS/POAS & SKU Margins"));
      }
      packs.push(
        item("analysis", "Deep Analysis & Levers", "Breakdowns, Value Rules, Actions, Pacing & Lift"),
        item("operations", "COGS & Operations", "Unit Costs, Shipping/RTO, Inputs & Stock"));

      let optRow = null;
      if (isFounder) {
        const chk = h("input", { type: "checkbox", checked: allTimeFounder || null });
        chk.addEventListener("change", () => { allTimeFounder = !!chk.checked; });
        optRow = h("label", { class: "exp-opt" }, chk, h("span", null, "All-time history for P&L, Balance Sheet & Cash Flow"));
      }

      menu = h("div", { class: "exp-menu", role: "menu", "aria-label": "Export to Excel" },
        ...packs,
        optRow ? h("div", { class: "exp-sep" }) : null,
        optRow,
        h("div", { class: "exp-foot" },
          h("span", null, `${b.name || "Brand"} · ${rangeLbl}`),
          h("span", { class: "exp-badge" }, "Formatted")));
      wrap.append(menu);
      btn.setAttribute("aria-expanded", "true");
      document.addEventListener("pointerdown", onOut, true);
      document.addEventListener("keydown", onKey, true);
    });
  }
  const addMonth = (ym, k) => { const [y, m] = ym.split("-").map(Number); const d = new Date(Date.UTC(y, m - 1 + k, 1)); return d.toISOString().slice(0, 7); };

  function applyRange(preset, custom = null) {
    const c = preset === "custom" && custom && custom.from && custom.to ? { from: custom.from, to: custom.to } : null;
    if (linkedProfitRange()) history.replaceState(null, "", "#profit");
    state.range = computeRange(preset, c);
    sess.set("aib-range-pick", state.range.preset);
    if (c) sess.set("aib-range-custom", JSON.stringify(c));
    if (state.range.preset !== "custom") {
      try {
        const rec = JSON.parse(store.get("aib-range-recent") || "[]").filter((p) => RANGE_LABEL[p] && p !== "custom");
        store.set("aib-range-recent", JSON.stringify([state.range.preset, ...rec.filter((x) => x !== state.range.preset)].slice(0, 3)));
      } catch (e) { /* noop */ }
    }
    state.rangeText && state.rangeText();
    try { dispatchEvent(new CustomEvent("aib:range-changed", { detail: state.range })); } catch (e) { /* noop */ }
    show({ keep: true });   // picking dates (even Today) only re-reads the warehouse; Refresh pulls (PRD-21 T12)
  }

  /* compare-dates:start (core/test/test_compare_range.py runs this block in node and checks it against core/engine/compare_range.py) */
  /** The days an "A vs B" label compares with: the same maths as core/engine/compare_range.py. previous: the same
      number of days just before; year: the same calendar dates one year back (29 Feb becomes 28 Feb); custom: the two
      days picked. Dates are yyyy-mm-dd. Returns {from, to}, or null while a custom range is not complete. */
  function compareDays(from, to, vs, cmpFrom, cmpTo) {
    if (!from || !to) return null;
    if (vs === "custom") return cmpFrom && cmpTo && cmpFrom <= cmpTo ? { from: cmpFrom, to: cmpTo } : null;
    if (vs === "year") {
      const leap = (y) => (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
      const back = (iso) => { const y = +iso.slice(0, 4) - 1, md = iso.slice(5, 10); return `${String(y).padStart(4, "0")}-${md === "02-29" && !leap(y) ? "02-28" : md}`; };
      return { from: back(from), to: back(to) };
    }
    const ms = (iso) => Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10));
    const day = (t) => new Date(t).toISOString().slice(0, 10);
    const n = Math.round((ms(to) - ms(from)) / 864e5) + 1;
    return { from: day(ms(from) - n * 864e5), to: day(ms(from) - 864e5) };
  }
  /* compare-dates:end */
  const COMPARE_TO = [["previous", "Previous period"], ["year", "Same period last year"], ["custom", "Custom"]];

  /** The date picker panel, laid out like Ads Manager's: recently used and all presets on the left, a two-month
      calendar on the right (click a start day, then an end day), a preset menu with two date fields, and Cancel / Update.
      rangePicker({btn, host, get, onApply, compare, align}) opens it under btn, inside host (position:relative).
      get() -> {preset, from, to, vs?, cmpFrom?, cmpTo?} is read each time it opens; onApply gets the same shape back.
      compare: true adds "Compare to" (Previous period, Same period last year, Custom) with the compared days, which
      always show, so picking another choice never moves the panel. align "left" opens it from the left edge. */
  function rangePicker({ btn, host, get, onApply, compare = false, align = "right", label = "Date range" }) {
    const long = (iso) => fmt.date(iso, { year: true });
    const span = (a, b) => (a === b ? long(a) : fmt.range(a, b));
    const words = (a, b) => (a === b ? long(a) : `${long(a)} to ${long(b)}`);   // "6 Dec 2026 to 12 Dec 2026": no dash (owner's copy rule)
    let pop = null, pick = null, left = null;   // pick: {preset, from, to, anchor, vs, cmpFrom, cmpTo}; left: the first month shown (yyyy-mm)
    const recent = () => { try { return JSON.parse(store.get("aib-range-recent") || "[]").filter((p) => RANGE_LABEL[p] && p !== "custom").slice(0, 3); } catch (e) { return []; } };
    const close = (refocus) => {
      if (!pop) return;
      pop.remove(); pop = null; btn.setAttribute("aria-expanded", "false");
      document.removeEventListener("pointerdown", outside, true);
      if (refocus) btn.focus();
    };
    const outside = (e) => { if (pop && !pop.contains(e.target) && !btn.contains(e.target)) close(); };
    const matchPreset = (from, to) => (RANGES.find(([p]) => { const d = presetDays(p); return d && d.from === from && d.to === to; }) || ["custom"])[0];
    const setPreset = (p) => { const d = presetDays(p, { from: pick.from, to: pick.to }); if (!d) return; Object.assign(pick, { preset: p, from: d.from, to: d.to, anchor: null }); left = addMonth(d.to.slice(0, 7), -1); draw(); };
    const clickDay = (iso) => {
      if (!pick.anchor) Object.assign(pick, { preset: "custom", from: iso, to: iso, anchor: iso });
      else { const [a, b] = pick.anchor <= iso ? [pick.anchor, iso] : [iso, pick.anchor]; Object.assign(pick, { preset: matchPreset(a, b), from: a, to: b, anchor: null }); }
      draw();
    };
    const cmpOf = () => (compare ? compareDays(pick.from, pick.to, pick.vs, pick.cmpFrom, pick.cmpTo) : null);
    const apply = () => {
      if (!pick.from || !pick.to || pick.from > pick.to) { toast("Pick a start day on or before the end day.", "warn"); return; }
      const c = cmpOf();
      if (compare && !c) { toast("Pick the days to compare with: a start day on or before the end day.", "warn"); return; }
      const out = { preset: pick.preset, from: pick.from, to: pick.to };
      if (compare) Object.assign(out, { vs: pick.vs, cmpFrom: c.from, cmpTo: c.to });
      close(true);
      onApply(out);
    };

    function month(ym, c) {
      const [y, m] = ym.split("-").map(Number), t = todayIso();
      const n = new Date(Date.UTC(y, m, 0)).getUTCDate(), lead = new Date(Date.UTC(y, m - 1, 1)).getUTCDay();
      const cells = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((w) => h("span", { class: "dp-w", "aria-hidden": "true" }, w));
      for (let i = 0; i < lead; i++) cells.push(h("span", { class: "dp-d pad", "aria-hidden": "true" }));
      for (let d = 1; d <= n; d++) {
        const iso = `${ym}-${String(d).padStart(2, "0")}`, edge = iso === pick.from || iso === pick.to;
        const inCmp = c && iso >= c.from && iso <= c.to;
        cells.push(h("button", { type: "button", class: ["dp-d", "num", iso >= pick.from && iso <= pick.to && "in", edge && "edge", iso === t && "now", inCmp && "cmp"],
          "data-dp-focus": iso, disabled: iso > t || null, "aria-pressed": String(edge),
          "aria-label": long(iso) + (iso === t ? ", today" : "") + (inCmp ? ", compared" : ""), onclick: () => clickDay(iso) }, String(d)));
      }
      return h("div", { class: "dp-m" }, h("div", { class: "dp-grid", role: "group", "aria-label": `${MONTHS[m - 1]} ${y}` }, cells));
    }
    function list(title, items) {
      return h("div", { class: "dp-sec", role: "radiogroup", "aria-label": title },
        title ? h("p", { class: "dp-sh" }, title) : null,
        ...items.map((p) => h("button", { type: "button", role: "radio", class: "dp-opt", "aria-checked": String(pick.preset === p),
          "data-dp-focus": (title || "presets") + "-" + p, onclick: () => setPreset(p) },
          h("i", { "aria-hidden": "true" }), RANGE_LABEL[p])));
    }
    /** "Compare to": one pick of three, and the compared days (typing a day there makes it Custom) */
    function compareRow(c, t) {
      const box = h("div", { class: "dp-cmp-seg" });
      segmented(box, COMPARE_TO.map(([value, lbl]) => ({ value, label: lbl })), pick.vs, (v) => {
        if (v === "custom" && !(pick.cmpFrom && pick.cmpTo)) { const p = compareDays(pick.from, pick.to, "previous") || {}; pick.cmpFrom = p.from; pick.cmpTo = p.to; }
        pick.vs = v; draw();
      }, { small: true, label: "Compare to" });
      const field = (k) => {
        const f = h("input", { type: "date", class: "field sm num", value: (c && c[k === "cmpFrom" ? "from" : "to"]) || "", max: t,
          "data-dp-focus": k, "aria-label": k === "cmpFrom" ? "Compare start day" : "Compare end day" });
        f.addEventListener("change", () => {
          if (!f.value) return;
          const now = cmpOf() || {};
          Object.assign(pick, { cmpFrom: now.from, cmpTo: now.to, vs: "custom" });
          pick[k] = f.value;
          draw();
        });
        return f;
      };
      return h("div", { class: "dp-cmp", role: "group", "aria-label": "Compare to" },
        h("span", { class: "dp-cmp-l" }, "Compare to"), box,
        h("div", { class: "dp-form dp-cmp-form" }, field("cmpFrom"), h("span", { class: "dp-dash", "aria-hidden": "true" }, "to"), field("cmpTo")));
    }
    function draw() {
      if (!pop) return;
      const t = todayIso(), rec = recent(), right = addMonth(left, 1), b = state.brand || {}, c = cmpOf();
      const focusKey = pop.contains(document.activeElement) ? document.activeElement.dataset.dpFocus : null;
      const head = (ym) => { const [y, m] = ym.split("-").map(Number); return h("b", { class: "dp-mt" }, `${MONTHS[m - 1]} ${y}`); };
      const nav = (k, dis, mobile = false) => h("button", {
        type: "button", class: ["btn icon sm dp-nav", mobile && "dp-mobile-back"], "aria-label": k < 0 ? "Earlier month" : "Later month",
        "data-dp-focus": mobile ? "mobile-back" : k < 0 ? "earlier" : "later", disabled: dis || null,
        html: DP_CHEV(k), onclick: () => { left = addMonth(left, k); draw(); },
      });
      const sel = h("select", { class: "field sm dp-sel", "aria-label": "Preset", "data-dp-focus": "preset" },
        [...RANGES, ["custom", "Custom"]].map(([p, l]) => h("option", { value: p, selected: pick.preset === p || null }, l)));
      sel.addEventListener("change", () => (sel.value === "custom" ? (pick.preset = "custom", draw()) : setPreset(sel.value)));
      const field = (k) => {
        const f = h("input", { type: "date", class: "field sm num", value: pick[k], max: t, "data-dp-focus": k, "aria-label": k === "from" ? "Start day" : "End day" });
        f.addEventListener("change", () => { if (!f.value) return; pick[k] = f.value; pick.anchor = null; pick.preset = matchPreset(pick.from, pick.to); left = addMonth(pick.to.slice(0, 7), -1); draw(); });
        return f;
      };
      const tz = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone; } catch (e) { return ""; } })();
      const dataTo = b.data_to && b.data_to !== "None" ? b.data_to : null;
      const late = dataTo && pick.to > dataTo ? `Daily reports through ${long(dataTo)}.` : "";
      const say = pick.anchor ? "Now pick the last day."
        : compare ? [c ? `${words(pick.from, pick.to)} vs ${words(c.from, c.to)}.` : `Selected: ${words(pick.from, pick.to)}. Now pick the days to compare with.`, late].filter(Boolean).join(" ")
        : late || `Selected: ${span(pick.from, pick.to)}.`;
      pop.replaceChildren(
        h("div", { class: "dp-side" }, rec.length ? list("Recently used", rec) : null, list(rec.length ? "All" : null, RANGES.map(([p]) => p))),
        h("div", { class: "dp-main" },
          h("div", { class: "dp-cal" },
            h("div", { class: "dp-month dp-month-previous" }, h("div", { class: "dp-mh" }, nav(-1, false), head(left), h("span")), month(left, c)),
            h("div", { class: "dp-month dp-month-current" }, h("div", { class: "dp-mh" }, nav(-1, false, true), head(right), nav(1, right >= t.slice(0, 7))), month(right, c))),
          h("div", { class: "dp-form" }, sel, field("from"), h("span", { class: "dp-dash", "aria-hidden": "true" }, "to"), field("to")),
          compare ? compareRow(c, t) : null,
          h("p", { class: "dp-say", "aria-live": "polite" }, say),
          h("div", { class: "dp-foot" },
            h("small", null, tz ? `Dates are shown in ${tz}` : ""),
            h("button", { type: "button", class: "btn line sm", onclick: () => close(true) }, "Cancel"),
            h("button", { type: "button", class: "btn primary sm", onclick: apply }, "Update"))));
      const previous = focusKey && pop.querySelector(`[data-dp-focus="${CSS.escape(focusKey)}"]:not(:disabled)`);
      const selected = pop.querySelector('.dp-opt[aria-checked="true"]');
      (previous?.getClientRects().length ? previous : selected || sel).focus({ preventScroll: !!previous });
    }
    function open() {
      const r = get() || {};
      pick = { preset: r.preset || "custom", from: r.from, to: r.to, anchor: null,
        vs: COMPARE_TO.some(([v]) => v === r.vs) ? r.vs : "previous", cmpFrom: r.cmpFrom || null, cmpTo: r.cmpTo || null };
      left = addMonth(pick.to.slice(0, 7), -1);
      pop = h("div", { class: ["dp", compare && "dp-compare", align === "left" && "dp-left"], role: "dialog", "aria-label": label });
      pop.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); close(true); } });
      host.append(pop); btn.setAttribute("aria-expanded", "true");
      draw();
      document.addEventListener("pointerdown", outside, true);
    }
    btn.setAttribute("aria-haspopup", "dialog");
    btn.setAttribute("aria-expanded", "false");
    btn.addEventListener("click", () => (pop ? close(true) : open()));
    host.addEventListener("focusout", (e) => {
      if (pop && e.relatedTarget && !host.contains(e.relatedTarget)) close();
    });
    addEventListener("hashchange", () => close(false));
    return { open, close, get isOpen() { return !!pop; } };
  }

  /** The date picker in the page header: a button naming the range ("Yesterday: 6 Dec 2026") that opens rangePicker.
      Update applies it to every screen that reads dates. Defaults to Yesterday (instant from DuckDB); clicking Today
      pulls fresh live metrics on demand. */
  function buildRange() {
    const el = document.getElementById("range");
    let custom = null;
    try { custom = JSON.parse(sess.get("aib-range-custom") || "null"); } catch (e) { custom = null; }
    let opens = (window.K && window.K.prefs && window.K.prefs.get("opens")) || "yesterday";
    const lagDays = state.brand && state.brand.data_to ? Math.max(0, dates.days(state.brand.data_to, todayIso()) - 1) : 0;
    if ((opens === "today" || opens === "yesterday") && ((state.brand && state.brand.demo) || lagDays > 1)) opens = "7d";
    state.range = computeRange(sess.get("aib-range-pick") || opens, custom);
    const long = (iso) => fmt.date(iso, { year: true });
    const span = (a, b) => (a === b ? long(a) : fmt.range(a, b));
    const btn = h("button", { type: "button", class: "btn line sm dp-btn", "aria-haspopup": "dialog", "aria-expanded": "false" },
      h("span", { class: "dp-ic", html: DP_CAL }), h("span", { class: "dp-name num" }), h("span", { class: "dp-ic", html: DP_CARET }));
    el.replaceChildren(btn);
    const text = () => {
      const r = linkedProfitRange() || state.range, a = r.asked;
      const requested = span(a.from, a.to);
      const liveScreen = state.screen === "brand-overview" || state.screen === "today" || state.screen === "manager" || state.screen === "founder" || state.screen === "google-overview";
      const isTodayPick = r.preset === "today" || (a.from === todayIso() && a.to === todayIso());
      const liveActive = liveScreen && r.live;
      // Never snap the button backwards to yesterday when the user picked Today or a range ending today.
      const showRequested = r.live || !r.clipped;
      const period = showRequested ? requested : span(r.from, r.to);
      btn.querySelector(".dp-name").textContent = (r.preset === "custom" || !showRequested) ? period : `${r.label}: ${period}`;
      btn.setAttribute("aria-label", `Date range: ${period}`);
      btn.title = r.clipped && !liveActive
        ? `Requested ${requested}. Warehouse daily reports are complete through ${long(r.to)}.`
        : liveActive ? `Live Meta numbers for ${requested}.` : "";
      let note = "";
      if (liveActive) {
        note = isTodayPick ? "Live today" : "Includes live today";
      } else if (r.clipped) {
        const after = a.from > r.to;   // nothing of the pick is in warehouse daily tables yet
        note = after ? `Warehouse through ${fmt.date(r.to)}` : `Through ${fmt.date(r.to)}`;
      }
      document.getElementById("range-text").textContent = note;
    };
    state.rangeText = text;
    text();
    rangePicker({
      btn, host: el,
      get: () => { const r = linkedProfitRange() || state.range; return { preset: r.preset, from: r.asked.from, to: r.asked.to }; },
      onApply: (p) => applyRange(p.preset, p.preset === "custom" ? { from: p.from, to: p.to } : null),
    });
  }

  function theme() {
    const btn = document.getElementById("theme");
    if (!btn) return;
    const current = () => document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    const label = () => {
      const text = current() === "dark" ? "Switch to light theme" : "Switch to dark theme";
      btn.setAttribute("aria-label", text);
      btn.title = text;
    };
    label();
    btn.addEventListener("click", () => {
      const next = current() === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      store.set("aib-theme", next);
      label();
      requestAnimationFrame(redrawAll);
    });
  }


  /** Scroll the page area to the top (the page scrolls inside .screen on desktop, the window on a phone). */
  function scrollTop() { const m = document.getElementById("main"); if (m) m.scrollTop = 0; scrollTo({ top: 0 }); }

  /* ------------------------------------------------------------------ narrow screens: wide tables stack as cards */
  /** Copies each column's header onto its cells (data-label), so the CSS under 860px can show a row as a card of
      label / value pairs instead of a table that scrolls sideways. Opt out with class "wide" on the table. */
  const STACK = "table.led:not(.wide), table.t:not(.wide), table.costs-table:not(.wide)";
  function labelTables(root) {
    for (const t of root.querySelectorAll(STACK)) {
      const hr = t.tHead && t.tHead.rows[t.tHead.rows.length - 1];
      if (!hr) continue;
      const names = [];
      for (const c of hr.cells) for (let i = 0; i < (c.colSpan || 1); i++) names.push((c.textContent || "").trim());
      t.classList.add("stk");
      for (const body of t.tBodies) for (const tr of body.rows) {
        if (tr.dataset.lb === "1" && tr.cells.length === +tr.dataset.lbn) continue;
        let i = 0;
        for (const c of tr.cells) { if ((c.colSpan || 1) === 1 && names[i]) c.dataset.label = names[i]; else c.removeAttribute("data-label"); i += c.colSpan || 1; }
        tr.dataset.lb = "1"; tr.dataset.lbn = tr.cells.length;
      }
    }
  }
  let lbQueued = false;
  function watchTables() {
    const v = document.getElementById("view");
    if (!v || !("MutationObserver" in window)) return;
    new MutationObserver(() => { if (lbQueued) return; lbQueued = true; setTimeout(() => { lbQueued = false; labelTables(v); }, 30); })   // a timer: rAF pauses in a background tab
      .observe(v, { childList: true, subtree: true });
  }

  /* ------------------------------------------------------------------ the stock-ticker activity bar, global sync refresh, status bar */
  const shortTime = (iso) => {
    const d = new Date(iso); if (isNaN(d)) return "";
    const today = new Date(); const same = d.toDateString() === today.toDateString();
    return same ? d.toTimeString().slice(0, 5) : `${d.getDate()} ${MONTHS[d.getMonth()]}`;
  };
  const relativeAgo = (iso) => {
    if (!iso) return "";
    const ms = Date.parse(iso);
    if (!Number.isFinite(ms)) return shortTime(iso);
    const diff = Math.max(0, Math.round((Date.now() - ms) / 1000));
    if (diff < 60) return "just now";
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
    return shortTime(iso);
  };
  let syncPollTimer = 0;
  let syncRunning = false;
  let syncQuiet = false;
  const syncMeta = { lastRefreshedIso: null, fullSyncIso: null, stage: "", stale: false, metaLatest: null, storeLatest: null };
  function emitSyncState() {
    try { dispatchEvent(new CustomEvent("aib:sync-state", { detail: getSyncStateSnapshot() })); } catch (e) { /* noop */ }
  }
  function reportSyncTime(iso) {
    if (!iso) return;
    const ms = Date.parse(iso);
    if (!Number.isFinite(ms)) return;
    const cur = syncMeta.lastRefreshedIso ? Date.parse(syncMeta.lastRefreshedIso) : 0;
    if (!cur || ms > cur) {
      syncMeta.lastRefreshedIso = iso;
      emitSyncState();
    }
  }
  function getSyncStateSnapshot() {
    const iso = syncMeta.lastRefreshedIso || syncMeta.fullSyncIso || null;
    const rel = iso ? relativeAgo(iso) : (state.brand && state.brand.data_to ? fmt.date(state.brand.data_to) : "");
    const exact = iso ? shortTime(iso) : "";
    return {
      running: syncRunning,
      stale: syncMeta.stale,
      stage: syncMeta.stage,
      lastRefreshedIso: iso,
      relativeText: rel,
      exactText: exact,
      label: syncRunning
        ? (syncMeta.stage ? `Refreshing ${syncMeta.stage}…` : "Refreshing…")
        : (rel ? `Last refreshed ${rel}` : "Not refreshed yet"),
      tip: [
        iso ? `Last refreshed: ${shortTime(iso)} (${rel})` : null,
        syncMeta.metaLatest ? `Meta daily through: ${fmt.date(syncMeta.metaLatest)}` : null,
        syncMeta.storeLatest ? `Store daily through: ${fmt.date(syncMeta.storeLatest)}` : null,
      ].filter(Boolean).join("\n"),
    };
  }
  const SCOPE_LABELS = {
    overview: "homepage KPIs",
    meta: "Meta Ads",
    stock: "store & stock",
    google: "Google & web",
    full: "all sources",
  };
  function pageScope(screenId) {
    const sid = String(screenId || state.screen || "brand-overview");
    if (sid === "brand-overview") return "overview";
    if (sid === "today" || sid === "manager" || sid === "profit" || sid === "pacing" || sid === "mix") return "meta";
    if (sid === "founder" || sid === "stock" || sid === "inventory") return "stock";
    if (sid === "google-overview") return "google";
    return "overview";
  }
  /* The Refresh button's rule (PRD-21 T12): a pull costs AI or API time, so a plain click pulls at most once per
     15 minutes (the server also skips when its snapshot is younger than that). Shift-click, the right-click menu and
     Full Sync force a pull. */
  const MANUAL_PULL_GAP_MS = 15 * 60e3;
  const MANUAL_PULL_KEY = "aib-manual-pull-at";
  let lastClickShift = false;
  addEventListener("pointerdown", (e) => { lastClickShift = !!e.shiftKey; }, true);
  addEventListener("keydown", (e) => { lastClickShift = !!e.shiftKey; }, true);
  function manualPull({ scope = null, force = false } = {}) {
    if (syncRunning) return;
    const forced = force || lastClickShift;
    const last = Number(sess.get(MANUAL_PULL_KEY) || 0);
    const ago = Date.now() - last;
    if (!forced && last && ago < MANUAL_PULL_GAP_MS) {
      const mins = Math.max(1, Math.round(ago / 60e3)), wait = Math.max(1, Math.ceil((MANUAL_PULL_GAP_MS - ago) / 60e3));
      toast(`Pulled ${mins} min ago. Shift-click to pull now.`, "warn");
      return;
    }
    sess.set(MANUAL_PULL_KEY, String(Date.now()));
    if (syncMeta.stale) return startReconcileSync();
    return startLiveTodaySync({ quiet: false, force: forced, maxAgeSec: forced ? 0 : MANUAL_PULL_GAP_MS / 1000, scope: scope || pageScope(state.screen) });
  }
  async function startLiveTodaySync({ quiet = false, force = true, maxAgeSec = 300, scope = null } = {}) {
    if (syncRunning) return;
    const effScope = scope || pageScope(state.screen);
    syncRunning = true;
    syncMeta.stage = SCOPE_LABELS[effScope] || "live";
    syncMeta.scope = effScope;
    syncQuiet = !!quiet;
    emitSyncState();
    repaintTape();   // only the running state changed: no new reads
    try {
      const res = await api("/api/desk/sync/live", { method: "POST", body: { force, max_age_sec: maxAgeSec, scope: effScope } });
      if (res && res.skipped) {
        syncRunning = false;
        syncMeta.stage = "";
        syncMeta.scope = "";
        syncQuiet = false;
        if (!quiet) toast(res.reason || res.message || "Already up to date: the last pull is recent.", "ok");
        emitSyncState();
        buildTape();
        return;
      }
      if (!quiet) toast(`Refreshing ${SCOPE_LABELS[effScope] || "live data"}…`, "ok");
      pollLiveTodaySync();
    } catch (e) {
      syncRunning = false;
      syncMeta.stage = "";
      syncMeta.scope = "";
      syncQuiet = false;
      if (!quiet) toast(e.message || "Could not refresh live data", "err");
      emitSyncState();
      buildTape();
    }
  }
  async function pollLiveTodaySync() {
    clearTimeout(syncPollTimer);
    try {
      const lv = await api("/api/today/live");
      const running = lv && lv.state === "running";
      syncRunning = running;
      if (running) {
        syncPollTimer = setTimeout(pollLiveTodaySync, 2000);
      } else {
        const wasQuiet = syncQuiet;
        syncQuiet = false;
        syncMeta.stage = "";
        if (lv && lv.snapshot && lv.snapshot.as_of) {
          syncMeta.lastRefreshedIso = lv.snapshot.as_of;
          syncMeta.todayAsOf = lv.snapshot.as_of;   // this refresh repaints below; the tape need not repaint again
        }
        else if (!lv || lv.state !== "failed") syncMeta.lastRefreshedIso = new Date().toISOString();
        READ_CACHE.clear();
        PREFETCHED.clear();
        await buildTape();
        buildStatus();
        emitSyncState();
        try { dispatchEvent(new CustomEvent("aib:live-synced")); } catch (e) { /* noop */ }
        if (lv && lv.state === "failed") {
          if (!wasQuiet) toast(lv.message || "Live Meta sync stopped.", "err");
        } else {
          const stNote = lv && lv.snapshot && !lv.snapshot.store && lv.snapshot.store_note && !/overnight/i.test(lv.snapshot.store_note)
            ? lv.snapshot.store_note : null;
          if (!wasQuiet) toast(stNote ? `Meta refreshed · ${stNote}` : "Refreshed live Meta & store data.", stNote ? "warn" : "ok");
        }
        show({ keep: true });
      }
    } catch (e) {
      syncRunning = false;
      syncMeta.stage = "";
      syncQuiet = false;
      emitSyncState();
      buildTape();
    }
  }
  /** On boot and on returning to the window: if a pull is already running (nightly job, schedule, another
      window), show it and repaint when it ends. It never starts a pull (PRD-21 T12): stale data says so on the tape
      and the Refresh button pulls. */
  async function autoSyncOnOpen() {
    if (syncRunning) return;
    try {
      const sy = await sharedSyncStatus();
      if (!sy) return;
      if ((sy.live_refresh && sy.live_refresh.state === "running") || sy.state === "running") {
        syncRunning = true;
        syncQuiet = true;
        buildTape();
        pollLiveTodaySync();
      }
    } catch (e) { /* keep boot quiet */ }
  }
  async function startReconcileSync({ quiet = false } = {}) {
    if (syncRunning) return;
    syncRunning = true;
    syncMeta.stage = "yesterday & live";
    emitSyncState();
    repaintTape();   // only the running state changed: no new reads
    try {
      await api("/api/desk/sync/reconcile", { method: "POST", body: { force: true, include_today: true } });
      if (!quiet) toast("Reconciling yesterday's numbers from Meta & store…", "ok");
      pollGlobalSync();
    } catch (e) {
      syncRunning = false;
      syncMeta.stage = "";
      if (!quiet) toast(e.message || "Could not reconcile yesterday's data", "err");
      emitSyncState();
      buildTape();
    }
  }
  async function startGlobalSync() {
    if (syncRunning) return;
    syncRunning = true;
    syncMeta.stage = "all sources";
    emitSyncState();
    repaintTape();   // only the running state changed: no new reads
    try {
      await api("/api/desk/sync/all", { method: "POST", body: { include_today: true } });
      toast("Full sync started…", "ok");
      pollGlobalSync();
    } catch (e) {
      syncRunning = false;
      syncMeta.stage = "";
      toast(e.message || "Could not start sync", "err");
      emitSyncState();
      buildTape();
    }
  }
  async function pollGlobalSync() {
    clearTimeout(syncPollTimer);
    try {
      const st = await api("/api/desk/sync/status");
      const running = st && st.state === "running";
      syncRunning = running;
      renderTapeFromData(null, st);
      if (running) {
        syncPollTimer = setTimeout(pollGlobalSync, 3000);
      } else {
        syncMeta.stage = "";
        READ_CACHE.clear();
        PREFETCHED.clear();
        await buildTape();
        buildStatus();
        emitSyncState();
        if (st && st.state === "done") {
          toast(st.message || "All sources synced.", "ok");
          state.brand = await api("/api/brand", { fresh: true }).catch(() => state.brand);
          if (state.brand) fmt.setMoney({ currency: state.brand.currency });
          if (state.range) {
            const cust = state.range.preset === "custom" ? state.range.asked : null;
            state.range = computeRange(state.range.preset, cust);
            state.rangeText && state.rangeText();
          }
          show();
        } else if (st && st.state === "failed") {
          toast(st.message || "Sync finished with a warning.", "err");
        }
      }
    } catch (e) {
      syncRunning = false;
      syncMeta.stage = "";
      emitSyncState();
      buildTape();
    }
  }

  /* The tape streams what is happening now: lines the Town's agents say ("aib:tape" events), a running sync, then the
     latest audit entries. One item shows at a time and the next slides in every few seconds; a new event shows at once.
     Hovering holds the current item. */
  const LIVE_FEED = [];
  let _tapeBase = [], _feedIdx = 0, _feedTimer = null;
  addEventListener("aib:tape", (e) => {
    const d = (e && e.detail) || {};
    if (!d.title || LIVE_FEED.some((x) => x.title === d.title && x.at === d.at)) return;
    LIVE_FEED.unshift({ at: d.at || new Date().toISOString(), title: d.title, href: d.href, live: true });
    LIVE_FEED.sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
    LIVE_FEED.length = Math.min(LIVE_FEED.length, 24);
    _feedIdx = 0;
    paintTapeFeed();
  });
  function paintTapeFeed() {
    const box = document.getElementById("tape-marquee");
    clearTimeout(_feedTimer);
    if (!box) return;
    const all = [..._tapeBase.filter((x) => x.live), ...LIVE_FEED, ..._tapeBase.filter((x) => !x.live)].slice(0, 30);
    if (!all.length) all.push({ at: null, title: "Ready · all sources connected", live: false });
    if (_feedIdx >= all.length) _feedIdx = 0;
    const it = all[_feedIdx];
    const seg = h("a", { href: it.href || "#control-center/audit", class: ["tape-item", "tape-in", it.live && "is-live"], title: it.title },
      it.at ? h("time", { class: "num" }, shortTime(it.at)) : null,
      h("span", null, it.title));
    let rail = box.querySelector(".tape-rail");
    if (!rail) { rail = h("div", { class: "tape-rail" }); box.append(rail); }
    rail.replaceChildren(seg);
    if (all.length > 1) {
      _feedTimer = setTimeout(() => {
        const cur = document.getElementById("tape-marquee");
        if (!(cur && cur.matches(":hover"))) _feedIdx = (_feedIdx + 1) % all.length;
        paintTapeFeed();
      }, 4500);
    }
  }

  let _lastTapeItems = [], _lastSyncInfo = null;
  /** redraw the tape from the last reads (a sync just started): the spinner shows without asking the server again */
  function repaintTape() { renderTapeFromData(null, _lastSyncInfo && { ..._lastSyncInfo, stage: null, message: null }); }
  function renderTapeFromData(items, syncInfo) {
    const track = document.getElementById("tape-track");
    if (!track) return;
    if (items) _lastTapeItems = items;
    if (syncInfo) _lastSyncInfo = syncInfo;
    const list = _lastTapeItems;
    const isRunning = syncRunning || (syncInfo && syncInfo.state === "running");
    const src = (syncInfo && syncInfo.sources) || {};
    const stale = !!(syncInfo && syncInfo.stale);
    if (syncInfo) {
      const prevMeta = syncMeta.metaLatest;
      const prevStore = syncMeta.storeLatest;
      const prevFull = syncMeta.fullSyncIso;
      syncMeta.stale = stale;
      syncMeta.stage = isRunning ? (syncInfo.stage || syncMeta.stage || "") : "";
      if (src.meta && src.meta.latest) syncMeta.metaLatest = src.meta.latest;
      if (src.store && src.store.latest) syncMeta.storeLatest = src.store.latest;
      if (syncInfo.last_sync_at) syncMeta.fullSyncIso = syncInfo.last_sync_at;
      const dataAdvanced = !isRunning && (
        (prevMeta && syncMeta.metaLatest && prevMeta !== syncMeta.metaLatest) ||
        (prevStore && syncMeta.storeLatest && prevStore !== syncMeta.storeLatest) ||
        (prevFull && syncMeta.fullSyncIso && prevFull !== syncMeta.fullSyncIso)
      );
      if (dataAdvanced) {
        READ_CACHE.clear();
        PREFETCHED.clear();
        setTimeout(() => show({ keep: true }), 0);
      }
      const latestLive = [src.meta && src.meta.today_live_at, src.meta && src.meta.live_status_at, syncInfo.last_sync_at]
        .filter(Boolean)
        .sort((a, b) => (Date.parse(b) || 0) - (Date.parse(a) || 0))[0];
      if (latestLive) reportSyncTime(latestLive);
      else emitSyncState();
    }

    const tickerItems = [];
    if (isRunning && syncInfo && syncInfo.message) {
      tickerItems.push({ at: new Date().toISOString(), title: syncInfo.message, live: true });
    }
    for (const it of list.slice(0, 10)) {
      tickerItems.push({ at: it.at, title: it.title, live: false });
    }
    if (!tickerItems.length) {
      tickerItems.push({ at: null, title: "Ready · all sources connected", live: false });
    }

    _tapeBase = tickerItems.filter((x) => x.title !== "Ready · all sources connected");
    const marquee = h("div", { class: "tape-marquee", id: "tape-marquee", "aria-label": "Latest activity", "aria-live": "off" });

    const metaD = src.meta && src.meta.latest ? fmt.date(src.meta.latest) : "—";
    const storeD = src.store && src.store.latest ? fmt.date(src.store.latest) : "—";
    const cogsN = src.cogs && src.cogs.skus ? `${fmt.num(src.cogs.skus)} SKUs` : "—";
    // today's numbers: when they are from, and a plain warning once they are older than the refresh timer allows
    const intra = (syncInfo && syncInfo.intraday) || null;
    const todayAt = intra && intra.today_as_of;
    const todayOld = !!(intra && todayAt && intra.stale && !isRunning);
    if (todayAt && !isRunning) {
      // the server's timer took a newer snapshot since the last look: re-read the screen so it shows the new numbers
      if (syncMeta.todayAsOf && syncMeta.todayAsOf !== todayAt) {
        READ_CACHE.clear();
        PREFETCHED.clear();
        try { dispatchEvent(new CustomEvent("aib:live-synced")); } catch (e) { /* noop */ }
        setTimeout(() => show({ keep: true }), 0);
      }
      syncMeta.todayAsOf = todayAt;
    }
    const ageText = (m) => (m == null ? "" : m >= 60 ? `${Math.floor(m / 60)} h old` : `${m} min old`);
    const agoT = (m) => (m == null ? "" : m < 1 ? "updated just now" : m < 60 ? `updated ${Math.round(m)} min ago`
      : m < 1440 ? `updated ${Math.floor(m / 60)} h ago` : `updated ${Math.floor(m / 1440)} d ago`);
    const sinceLast = syncInfo && syncInfo.minutes_since_last;
    const liveT = todayAt
      ? `Today · ${sinceLast != null ? agoT(sinceLast) : `as of ${shortTime(todayAt)}`}${todayOld ? ` · ${ageText(intra.age_min)}` : ""}`
      : src.meta && (src.meta.live_status_at || src.meta.today_live_at)
        ? `Synced ${shortTime(src.meta.live_status_at || src.meta.today_live_at)}`
        : `Meta ${metaD} · Store ${storeD}`;
    const freshText = isRunning
      ? (syncInfo && syncInfo.stage ? `Syncing ${syncInfo.stage}…` : "Syncing KPIs…")
      : liveT;
    const intraTip = !intra ? null
      : intra.on
        ? `Today's numbers refresh on their own every ${intra.every_min} minutes while the app is open${intra.next_at ? `. Next at about ${shortTime(intra.next_at)}` : ""}.`
        : "Today's numbers refresh only when you click Refresh.";
    const freshTip = [
      todayAt ? `Today's numbers as of ${shortTime(todayAt)}${todayOld ? `, ${ageText(intra.age_min)}. Click Refresh to update them now.` : "."}` : null,
      intraTip,
      `Meta Ads: complete through ${metaD}${src.meta && src.meta.live_status_at ? ` · Live status ${shortTime(src.meta.live_status_at)}` : ""}${src.meta && src.meta.today_live_at ? ` · Today ${shortTime(src.meta.today_live_at)}` : ""}`,
      `Store / Metabase: complete through ${storeD}`,
      `COGS Sheet: ${cogsN}`,
      syncInfo && syncInfo.last_sync_at ? `Last full sync: ${shortTime(syncInfo.last_sync_at)}` : null,
      "Right-click Refresh for a full sync.",
    ].filter(Boolean).join("\n");

    const refWrap = h("div", { class: "tape-ref-wrap" });
    let refMenu = null;
    const closeRefMenu = () => { if (refMenu) { refMenu.remove(); refMenu = null; } };
    const refBtn = h("button", {
      type: "button",
      class: ["tape-ref", isRunning && "spinning"],
      disabled: isRunning,
      title: isRunning ? "Updating live numbers from Meta MCP & Metabase…" : "Refresh today's numbers. Right-click for a full sync.",
      "aria-label": "Refresh today's live numbers",
      onclick: () => { closeRefMenu(); stale ? startGlobalSync() : manualPull(); },
      oncontextmenu: (ev) => {
        ev.preventDefault();
        if (isRunning) return;
        if (refMenu) { closeRefMenu(); return; }
        refMenu = h("div", { class: "tape-ref-menu", role: "menu" },
          h("button", { type: "button", onclick: () => { closeRefMenu(); manualPull({ force: true }); } },
            h("span", null, "Refresh today live (~10s)"), h("small", null, "Pulls today's Meta MCP + Metabase store numbers")),
          h("button", { type: "button", onclick: () => { closeRefMenu(); startGlobalSync(); } },
            h("span", null, "Full sync all days (~45s)"), h("small", null, "Pulls complete yesterday + 28d Meta, Metabase & COGS")));
        refWrap.append(refMenu);
        const onOut = (e) => { if (refMenu && !refWrap.contains(e.target)) { closeRefMenu(); document.removeEventListener("pointerdown", onOut); } };
        setTimeout(() => document.addEventListener("pointerdown", onOut), 0);
      },
    }, h("span", { class: "tape-ref-ic", html: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12a9 9 0 1 1-2.6-6.4L21 8"/><path d="M21 3v5h-5"/></svg>' }),
      h("span", { class: "tape-ref-lbl" }, isRunning ? "Updating" : "Refresh"));
    refWrap.append(refBtn);

    track.replaceChildren(
      h("span", { class: ["tape-dot", isRunning ? "live" : stale ? "warn" : "ok"], title: isRunning ? "Live refresh running" : stale ? "Data behind by >1 day" : "All sources up to date" }),
      marquee,
      h("span", { class: ["tape-fresh", (stale || todayOld) && "stale"], title: freshTip }, freshText),
      refWrap,
      h("a", { href: "#control-center/audit", class: "tape-log" }, "Audit", h("span", { html: icons.arrow }))
    );
    paintTapeFeed();
  }

  let _sharedLogP = null, _sharedLogAt = 0;
  function sharedLog() {
    if (_sharedLogP && Date.now() - _sharedLogAt < 4000) return _sharedLogP;
    _sharedLogAt = Date.now();
    _sharedLogP = api("/api/log?limit=60").catch(() => null);
    return _sharedLogP;
  }
  let _sharedSyncP = null, _sharedSyncAt = 0;
  function sharedSyncStatus() {
    if (_sharedSyncP && Date.now() - _sharedSyncAt < 4000) return _sharedSyncP;
    _sharedSyncAt = Date.now();
    _sharedSyncP = api("/api/desk/sync/status").catch(() => null);
    return _sharedSyncP;
  }

  async function buildTape() {
    const track = document.getElementById("tape-track");
    if (!track) return;
    let items = [], syncInfo = null;
    try {
      const [log, sy] = await Promise.all([sharedLog(), sharedSyncStatus()]);
      const kinds = new Set(["sync", "daily_run", "proposal", "approval", "rejection", "meta_change", "executed", "outcome"]);
      items = ((log && log.items) || []).filter((x) => !x.kind || kinds.has(x.kind)).slice(0, 10);
      syncInfo = sy;
      if (sy && sy.state === "running" && !syncRunning) {
        syncRunning = true;
        clearTimeout(syncPollTimer);
        syncPollTimer = setTimeout(pollGlobalSync, 3000);
      }
    } catch (e) { /* the rest of the console works without activity */ }
    renderTapeFromData(items, syncInfo);
  }

  function paintHealthPill(hdata) {
    const hp = document.getElementById("health-pill");
    if (!hp || !hdata) return;
    const ov = hdata.overall || "ok";
    hp.classList.remove("ok", "warn", "broken");
    hp.classList.add(ov);
    const sp = hp.querySelector("span");
    if (sp) {
      sp.textContent = hdata.broken_count > 0
        ? `${hdata.broken_count} broken`
        : (hdata.warn_count > 0 ? `${hdata.warn_count} check` : "Healthy");
    }
    hp.title = hdata.summary || "System health & Control Plane";
  }
  window.AIB_HEALTH_REFRESH = paintHealthPill;

  let agentInfo = null;
  async function buildStatus() {
    const st = document.getElementById("status"), pillEl = document.getElementById("agent-pill");
    let ag = null, act = null, log = null, hlth = null;
    try { [ag, act, log, hlth] = await Promise.all([api("/api/agent").catch(() => null), api("/api/actions").catch(() => null), sharedLog(), api("/api/desk/control/health").catch(() => null)]); }
    catch (e) { /* status stays quiet */ }
    if (hlth) paintHealthPill(hlth);
    agentInfo = ag;
    const online = !!(ag && ag.ready);
    const dry = act ? act.dry_run !== false : true;
    const pull = log && (log.items || []).find((x) => x.kind === "sync");
    const dayAgo = Date.now() - 864e5;   // only today's problems; old runs stay on the Log screen
    const errs = log ? (log.items || []).filter((x) => (x.status === "FAIL" || (+x.errors || 0) > 0) && (!x.at || Date.parse(x.at) >= dayAgo)).length : 0;
    if (pillEl) {
      pillEl.classList.toggle("on", online);
      pillEl.querySelector("span").textContent = `Agent ${online ? (ag.running ? "working" : "online") : "off"}${act && act.mode === "draft" ? " · drafts only" : dry ? " · dry run" : ""}`;
      pillEl.title = dry ? "Dry run: approved changes are recorded, nothing is sent to Meta." : "Live: approved changes go to Meta.";
    }
    if (!st) return;
    const b = state.brand || {};
    st.replaceChildren(...[   // replaceChildren would print a null as the word "null": drop the parts a new brand lacks
      h("span", { class: online ? "on" : null }, h("i", { class: "st-dot" }), online ? (ag.running ? "Agent working" : "Agent online") : "Agent off"),
      pull ? h("a", { href: "#control-center/audit" }, "last pull " + shortTime(pull.at)) : null,
      h("span", null, act && act.mode === "draft" ? "drafts only" : dry ? "dry run" : "live"),
      b.meta_api ? h("span", null, "Meta API " + b.meta_api) : null,
      b.data_to ? h("span", null, "data to " + fmt.date(b.data_to)) : null,
      h("span", null, errs ? `${errs} errors` : "0 errors"),
      ag && ag.pack ? h("span", null, "pack " + ag.pack) : null,
      h("span", { class: "grow" }),
      h("span", null, h("kbd", null, "Ctrl"), " ", h("kbd", null, "J"), " Atlas AI"),
      h("span", null, h("kbd", null, "Ctrl"), " ", h("kbd", null, "K"), " jump"),
      h("span", null, h("kbd", null, "/"), " search")].filter(Boolean));
  }
  function clock() {
    const el = document.getElementById("clock");
    if (!el) return;
    const d = new Date();
    el.textContent = `${["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()} · ${d.toTimeString().slice(0, 5)}`;
  }

  /* ------------------------------------------------------------------ Ctrl+K: jump to a screen, campaign or waiting action */
  let palCampaigns = null, palActions = null;
  async function palData() {
    const r = state.range || {};
    const [p, a] = await Promise.all([
      palCampaigns ? null : api(`/api/profit?from=${r.from || ""}&to=${r.to || ""}`).catch(() => null),
      api("/api/actions").catch(() => null)]);
    if (p) palCampaigns = p.campaigns || [];
    palActions = a ? (a.items || []).filter((x) => x.status === "waiting") : [];
  }
  function palette() {
    if (document.querySelector(".pal-scrim")) return;
    const prev = document.activeElement;
    const input = h("input", { type: "text", placeholder: "Type a screen, a campaign or an action", "aria-label": "Search", autocomplete: "off", role: "combobox", "aria-expanded": "true", "aria-controls": "pal-list" });
    const list = h("ul", { id: "pal-list", role: "listbox" });
    const box = h("div", { class: "pal", role: "dialog", "aria-label": "Jump to" }, input, list,
      h("div", { class: "foot" }, h("span", null, h("kbd", null, "↑"), h("kbd", null, "↓"), " move"), h("span", null, h("kbd", null, "↵"), " open"), h("span", null, h("kbd", null, "Esc"), " close")));
    const scrim = h("div", { class: "pal-scrim" }, box);
    let sel = 0, items = [];
    const close = () => { scrim.remove(); if (prev && prev.focus) prev.focus(); };
    const all = () => [
      ...sorted().map((sc) => {
        const lbl = (window.AIB_HUBS && window.AIB_HUBS.labelOf(sc.id)) || sc.label;
        return { g: groupOf(sc.id) || "Daily", t: lbl, k: (sc.keywords || "") + " " + (groupOf(sc.id) || "daily"), run: () => (location.hash = "#" + sc.id) };
      }),
      ...(window.AIB_HUBS ? window.AIB_HUBS.paletteItems({ moneyOff, off: tabOff }) : []),
      ...(palActions || []).map((a) => ({ g: "Waiting", t: a.title || a.entity || a.action, run: () => (location.hash = "#board") })),
      ...(palCampaigns || []).map((c) => ({ g: "Campaign", t: c.campaign, v: fmt.inr(c.profit_after_ads, { sign: true }), vc: c.profit_after_ads < 0 ? "neg-t" : "pos-t",
        run: () => (location.hash = "#profit/" + encodeURIComponent(c.campaign_id)) })),
      { g: "Export", t: "Export all data to Excel (.xlsx)", k: "excel xlsx download report roas poas balance sheet pl", run: () => downloadExcel("all") },
      ...(state.brand && state.brand.founder_mode && state.money !== false
        ? [{ g: "Export", t: "Export Financial Statements & Balance Sheet (.xlsx)", k: "excel pnl balance sheet cash flow gst", run: () => downloadExcel("financials") }]
        : []),
      { g: "View", t: "Switch light or dark", run: () => document.getElementById("theme").click() },
      ...(window.ConsoleTour ? [{ g: "Help", t: "Take the console tour", k: "tour guide walkthrough help", run: () => window.ConsoleTour.start(0) }] : []),
    ];
    const draw = () => {
      const q = input.value.trim().toLowerCase();
      items = all().filter((x) => !q || (x.g + " " + x.t + " " + (x.k || "")).toLowerCase().includes(q));
      if (q && !items.length) items = [{ g: "Ask", t: `Ask Atlas AI: “${input.value.trim()}”`, run: () => { store.set("aib-ask", input.value.trim()); location.hash = "#chat"; } }];
      sel = Math.min(sel, Math.max(0, items.length - 1));
      list.replaceChildren(...items.slice(0, 60).map((x, i) => h("li", { role: "option", "aria-selected": String(i === sel), onclick: () => { close(); x.run(); },
        onpointermove: () => { if (sel !== i) { sel = i; draw(); } } },
        h("span", { class: "g" }, x.g), h("span", { class: "t" }, x.t), x.v ? h("span", { class: ["v", x.vc] }, x.v) : null)));
      const cur = list.children[sel]; if (cur) cur.scrollIntoView({ block: "nearest" });
    };
    input.addEventListener("input", () => { sel = 0; draw(); });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") { sel = Math.min(sel + 1, items.length - 1); draw(); e.preventDefault(); }
      else if (e.key === "ArrowUp") { sel = Math.max(sel - 1, 0); draw(); e.preventDefault(); }
      else if (e.key === "Enter" && items[sel]) { const x = items[sel]; close(); x.run(); }
      else if (e.key === "Escape") close();
    });
    scrim.addEventListener("pointerdown", (e) => { if (e.target === scrim) close(); });
    document.body.append(scrim); draw(); input.focus();
    palData().then(() => { if (scrim.isConnected) draw(); });
  }
  function buildCopilotTrigger() {
    const foot = document.getElementById("hdr-right");
    if (!foot || document.getElementById("copilot-dock-btn")) return;
    const btn = h("button", {
      type: "button",
      id: "copilot-dock-btn",
      class: "cp-trigger",
      title: "Open Atlas AI (Ctrl+J)",
      "aria-label": "Open Atlas AI (Ctrl+J)",
      onclick: () => (window.CopilotDock && typeof window.CopilotDock.toggle === "function" ? window.CopilotDock.toggle() : (location.hash = "#chat")),
    },
      h("span", { class: "cp-tr-ic", "aria-hidden": "true", html: '<svg viewBox="0 0 24 24"><path d="M12 3l1.7 4.6L18.3 9.3l-4.6 1.7L12 15.6l-1.7-4.6-4.6-1.7 4.6-1.7z"/><path d="M19 15l.9 2.2 2.1.8-2.1.8L19 21l-.9-2.2-2.1-.8 2.1-.8z"/></svg>' }),
      h("span", { class: "cp-tr-lbl" }, "Ask Atlas AI"),
      h("span", { class: "cp-tr-badge", id: "copilot-armed-badge", hidden: true }),
      h("span", { class: "cp-tr-k", "aria-hidden": "true" }, h("kbd", null, "Ctrl"), h("kbd", null, "J")));
    foot.prepend(btn);
  }
  function keys() {
    const btn = document.getElementById("cmd");
    if (btn) btn.addEventListener("click", palette);
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); const open = document.querySelector(".pal-scrim"); open ? open.remove() : palette(); return; }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") {
        e.preventDefault();
        if (window.CopilotDock && typeof window.CopilotDock.toggle === "function") window.CopilotDock.toggle();
        else location.hash = "#chat";
        return;
      }
      if (e.key === "/" && !/input|textarea|select/i.test(e.target.tagName) && !e.target.isContentEditable) { e.preventDefault(); palette(); }
    });
  }

  /* "+ Add a new brand" (brand menu, Brand setup, Agency) opens the Brand Setup Wizard: the one add-brand flow
     (PRD-21 T13, screens/os_hubs.js #onboarding). It asks for the real costs and never starts the agents by itself. */
  function openAddBrand() {
    location.hash = "#onboarding";
  }

  /* Brand dropdown in the top-left corner: ALWAYS clickable (even with 1 brand) so you can switch brands or add a new brand right inside the app. */
  async function brandSwitcher(prefetched) {
    let br = prefetched;
    if (!br) {
      try { br = await api("/api/brands"); } catch { return; }
    }
    if (!br) return;
    const mark = document.querySelector(".top .mark");
    const nm = document.getElementById("brand-name");
    if (!mark || !nm) return;
    const btn = h("button", { class: "bsw", type: "button", "aria-haspopup": "menu", "aria-expanded": "false", "aria-label": "Switch or add brand", title: "Switch brand or add a new brand" },
      h("span", { class: "mk-av", id: "brand-av", "aria-hidden": "true" }, (nm.textContent || "C").trim().charAt(0).toUpperCase()),
      h("span", { class: "brand-name", id: "brand-name" }, nm.textContent),
      h("span", { html: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg>', style: { display: "contents" } }));
    mark.replaceWith(h("div", { class: "mark" }, btn));
    if (state.brand) loadBrandAvatar(document.getElementById("brand-av"), state.brand);
    let menu = null;
    const close = () => { if (menu) { menu.remove(); menu = null; btn.setAttribute("aria-expanded", "false"); } };
    const go = async (b) => {
      close();
      if (b.id === br.current) return;
      try {
        await api("/api/brands/switch", { method: "POST", body: { brand: b.id } });
        READ_CACHE.clear();
        PREFETCHED.clear();
        try { sessionStorage.clear(); } catch (_) {}
        for (const k of ["aib-launch-draft", "crm-ac-brand", "crm-calls-f", "crm-stage", "crm-quick"]) {
          try { localStorage.removeItem(k); } catch (_) {}
        }
        location.hash = "#brand-overview";
        location.reload();
      }
      catch (e) { toast(e.message, "err"); }
    };
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (menu) return close();
      const r = btn.getBoundingClientRect();
      const brandList = Array.isArray(br.brands) && br.brands.length
        ? br.brands
        : [{ id: br.current || "brand", label: (state.brand && state.brand.name) || nm.textContent, ready: true, setup: "" }];
      const items = brandList.map((b) => {
        const cur = b.id === br.current;
        const roleTag = b.founder_mode ? "Founder" : "Media buyer";
        const it = h("button", { type: "button", role: "menuitem", "aria-current": String(cur) },
          h("span", { class: "bsw-b" },
            h("span", { class: "bsw-dot" }, String(b.label || b.id).trim().charAt(0).toUpperCase()),
            h("span", { class: "bsw-nm" }, b.label || b.id),
            h("span", { class: ["bsw-role", b.founder_mode && "is-founder"] }, roleTag)),
          h("small", null, cur ? "✓ active" : (b.ready ? "ready" : b.setup)));
        it.addEventListener("click", () => go(b));
        return it;
      });
      const add = h("button", { type: "button", role: "menuitem", class: "bsw-add" },
        h("span", null, "+ Add a new brand"), h("small", null, "wizard"));
      add.addEventListener("click", () => { close(); openAddBrand(); });
      const srcLink = h("button", { type: "button", role: "menuitem" },
        h("span", null, "Connect & manage sources"), h("small", null, "→"));
      srcLink.addEventListener("click", () => { close(); location.hash = "#control-center/sync"; });
      menu = h("div", { class: "bsw-menu", role: "menu", style: { left: `${Math.max(8, r.left)}px`, top: `${r.bottom + 8}px` } },
        h("div", { class: "h" }, br.agency || "Brands"), ...items, h("hr"), add, srcLink);
      document.body.append(menu);
      btn.setAttribute("aria-expanded", "true");
      const first = menu.querySelector("button");
      if (first) first.focus();
    });
    document.addEventListener("click", (ev) => { if (menu && !menu.contains(ev.target)) close(); });
    document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") close(); });
  }

  function loadBrandAvatar(avatar, brand) {
    if (!avatar || !brand || !brand.name) return;
    const initial = brand.name.trim().charAt(0).toUpperCase();
    avatar.classList.remove("is-logo", "is-transparent");
    avatar.textContent = initial;
    if (!brand.logo_url) return;
    const logo = h("img", { alt: "", referrerpolicy: "no-referrer",
      onload: () => {
        avatar.classList.add("is-logo");
        avatar.classList.toggle("is-transparent", !!brand.logo_transparent);
        avatar.replaceChildren(logo);
      },
      onerror: () => {
        avatar.classList.remove("is-logo", "is-transparent");
        avatar.textContent = initial;
      } });
    logo.src = brand.logo_url;
  }

  async function boot() {
    const hideBoot = () => { const b = document.getElementById("aib-boot"); if (b) { b.classList.add("done"); setTimeout(() => b.remove(), 320); } };
    theme(); keys(); buildCopilotTrigger(); clock(); setInterval(clock, 30000); watchTables();
    // Fire brand, access, and brand-list reads in parallel to eliminate the sequential boot waterfall.
    const brandReq = api("/api/brand");
    const meReq = ((window.ACCESS && window.ACCESS.ready) || api("/api/me")).catch(() => null);
    const brandsReq = api("/api/brands").catch(() => null);
    // PRD-21 section 6: which modules this brand uses and this person may open. Missing or failing = show everything.
    const modulesReq = api("/api/desk/modules").catch(() => null);
    try { state.brand = await brandReq; fmt.setMoney({ currency: state.brand && state.brand.currency }); }
    catch (e) {
      hideBoot();
      state.brand = null;
      buildRail(); buildRange(); buildExport();
      empty(document.getElementById("main"), { title: e.code === "warehouse_busy" ? "Reports are temporarily busy" : "Can't reach the brand's data",
        hint: e.message, icon: "error", action: { label: "Try again", onClick: () => location.reload() } });
      return;
    }
    const nm = document.getElementById("brand-name");
    if (nm && state.brand && state.brand.name) nm.textContent = state.brand.name;
    if (state.brand && state.brand.demo && !document.getElementById("aib-demo-note")) {   // workspace.yaml demo: true (core/demo)
      const note = document.createElement("div");
      note.id = "aib-demo-note"; note.setAttribute("role", "note");
      note.textContent = "Demo brand. Sample numbers shown so you can explore safely.";
      note.style.cssText = "padding:8px 14px;font-size:12px;border-radius:var(--r-md,8px);margin-bottom:var(--sp-3,12px);background:color-mix(in srgb,var(--violet) 12%,var(--panel));color:var(--text-2);border:1px solid color-mix(in srgb,var(--violet) 32%,var(--line))";
      const main = document.getElementById("main");
      const view = document.getElementById("view");
      if (main && view && view.parentNode === main) main.insertBefore(note, view);
      else if (main) main.prepend(note);
    }
    loadBrandAvatar(document.getElementById("brand-av"), state.brand);
    loadBrandAvatar(document.getElementById("head-brand-avatar"), state.brand);
    brandsReq.then((br) => { if (br) brandSwitcher(br); });
    const me = await meReq;
    state.money = !(me && me.see_money === false);   // the server enforces it either way
    const mods = await modulesReq;
    if (window.AIB_HUBS && window.AIB_HUBS.setModules) window.AIB_HUBS.setModules(mods);   // the server answers 403 either way
    if (state.brand && state.brand.no_data) {
      // a brand with no data yet opens on its own setup (Brand setup > Brand details), not the add-another-brand wizard
      if (!location.hash || location.hash === "#today" || location.hash === "#brand-overview") location.hash = "#setup";
    }
    buildRail(); buildRange(); buildExport();
    addEventListener("hashchange", () => show());
    // The first screen's own reads go first; the ticker and the status line ask right after it has drawn (or after
    // 3 s, a fallback only), so their reads do not share the server's time with the screen's (core/desktop/PRD.md
    // speed budget). At 1.5 s the fallback fired before a cold start's first screen had drawn and slowed it.
    let chromeDone = false;
    const chrome = () => { if (!chromeDone) { chromeDone = true; buildTape(); buildStatus(); } };
    const chromeTimer = setTimeout(chrome, 3000);
    await show();
    hideBoot();
    clearTimeout(chromeTimer); chrome();
    autoSyncOnOpen();
    refreshBadges();
    setInterval(() => { if (!document.hidden) { buildTape(); buildStatus(); } }, 120000);
    setInterval(() => { if (!document.hidden) refreshBadges(); }, 300000);
    // Returning to an open desktop/browser window after >60s: check midnight rollover + staleness immediately.
    let _lastActiveDay = new Date().toISOString().slice(0, 10);
    let _hiddenAt = 0;
    const _onReturn = () => {
      const nowDay = new Date().toISOString().slice(0, 10);
      if (nowDay !== _lastActiveDay) {
        _lastActiveDay = nowDay;
        READ_CACHE.clear();
        PREFETCHED.clear();
        if (state.range && state.range.preset !== "custom") {
          state.range = computeRange(state.range.preset, null);
          if (state.rangeText) state.rangeText();
        }
        show({ keep: true });
      }
      if (!_hiddenAt || Date.now() - _hiddenAt > 60000) {
        buildTape();
        autoSyncOnOpen();
      }
      _hiddenAt = 0;
    };
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) _hiddenAt = Date.now();
      else _onReturn();
    });
    window.addEventListener("aib:window-focus", _onReturn);
    // Keep /guide ("Learn more") to a single reusable window/tab even on repeated clicks.
    document.addEventListener("click", (e) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
      if (!a || a.hasAttribute("download")) return;
      let u;
      try { u = new URL(a.getAttribute("href"), location.href); } catch { return; }
      if (u.origin !== location.origin || u.pathname.replace(/\/+$/, "") !== "/guide") return;
      if (!a.target || a.target === "_self") return;
      if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.open_window === "function") {
        e.preventDefault();
        window.pywebview.api.open_window(u.href);
        return;
      }
      const w = window.open(u.href, "aib-guide");
      if (w) {
        e.preventDefault();
        try { w.focus(); } catch {}
      }
    });
  }
  // lib.js is the first deferred script: while it runs, readyState is already "interactive" but the screen files after
  // it have not run yet. DOMContentLoaded fires only after every deferred script, so wait for it unless the page is done.
  if (document.readyState === "complete") setTimeout(boot); else document.addEventListener("DOMContentLoaded", boot);
})();
