/* Ads: every campaign, ad set and ad, with what it is doing now and what it made. One question: what should be on?
   A tree (campaign > ad set > ad) with status, spend on the last day and over 7 days, purchases, ROAS and POAS (ROAS on
   gross profit, from the profit read-out). Search, a status filter, and Pause / Turn on on every row.
   A press opens a confirm with what will change and the 7-day numbers, then POST /api/controls makes an owner ticket.
   With dry run on (the default) the result is "dry run: would pause <name>" and nothing reaches Meta.
   Reads GET /api/ads. Writes POST /api/controls and POST /api/ads/refresh (rebuild from files on disk). */
(() => {
  "use strict";
  const { h, fmt, info, toast, hover, tip } = window.UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M3.5 9.5h17M8 14h3M8 16.5h6"/></svg>';
  const P = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const I = {
    pause: P('<path d="M9 6.5v11M15 6.5v11"/>'),
    play: P('<path d="M8 6v12l10-6z"/>'),
    chev: P('<path d="m9 6 6 6-6 6"/>'),
    refresh: P('<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/>'),
    plug: P('<path d="M9 3v5M15 3v5M6.5 8h11v3a5.5 5.5 0 0 1-11 0zM12 16.5V21"/>'),
    search: P('<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>'),
  };
  const html = (x) => h("span", { html: x, style: { display: "contents" } });
  const LEVEL = { campaign: "Campaign", adset: "Ad set", ad: "Ad" };
  const KIDS = { campaign: "adset", adset: "ad" };
  const EFF = { ACTIVE: "On", PAUSED: "Paused", CAMPAIGN_PAUSED: "Off: campaign paused", ADSET_PAUSED: "Off: ad set paused",
    ARCHIVED: "Archived", DELETED: "Deleted", WITH_ISSUES: "Has issues", IN_PROCESS: "In review", PENDING_REVIEW: "In review",
    DISAPPROVED: "Rejected by Meta", UNKNOWN: "New: status after the next sync" };
  const FILTERS = [
    { value: "live", label: "Live", title: "On now, or spent in the last 7 days" },
    { value: "on", label: "On" }, { value: "paused", label: "Paused" }, { value: "archived", label: "Archived" }, { value: "all", label: "All" }];
  const KEY = "aib-ads-filter";
  const S = { filter: window.UI.store.get(KEY) || "live", q: "", open: new Set(), poll: null, live: null };
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const n = (v) => (ok(v) ? +v : 0);

  const isOn = (r) => r.effective === "ACTIVE";
  const canPause = (r) => r.status === "ACTIVE";
  const canStart = (r) => r.status === "PAUSED";
  function passes(r) {
    const e = r.effective || "", st = r.status || "";
    if (S.filter === "live") return isOn(r) || n(r.spend) > 0;
    if (S.filter === "on") return isOn(r);
    if (S.filter === "paused") return st === "PAUSED" || /_PAUSED$/.test(e);
    if (S.filter === "archived") return st === "ARCHIVED" || e === "ARCHIVED" || e === "DELETED";
    return true;
  }
  const when = (iso) => {
    if (!iso) return "—";
    const d = new Date(iso); if (isNaN(d)) return String(iso);
    const same = d.toDateString() === new Date().toDateString();
    return same ? d.toTimeString().slice(0, 5) : `${fmt.date(d.toISOString())} ${d.toTimeString().slice(0, 5)}`;
  };

  /* ---------------------------------------------------------------- the tree */
  function index(rows) {
    const by = new Map(), kids = new Map();
    for (const r of rows) by.set(r.level + ":" + r.id, r);
    for (const r of rows) {
      if (!r.parent || r.level === "campaign") continue;
      const pl = r.level === "ad" ? "adset" : "campaign";
      const k = pl + ":" + r.parent;
      if (!kids.has(k)) kids.set(k, []);
      kids.get(k).push(r);
    }
    const order = (a, b) => n(b.spend) - n(a.spend) || n(b.y_spend) - n(a.y_spend) || (isOn(b) - isOn(a)) || String(a.name).localeCompare(String(b.name));
    for (const list of kids.values()) list.sort(order);
    const tops = rows.filter((r) => r.level === "campaign" || !by.has((r.level === "ad" ? "adset:" : "campaign:") + r.parent)).sort(order);
    return { by, kids, tops };
  }

  /** which rows to draw: the filter and search pick rows, their parents always show so the tree stays readable */
  function visible(T) {
    const q = S.q.trim().toLowerCase();
    const hit = (r) => passes(r) && (!q || String(r.name).toLowerCase().includes(q) || r.id === q);
    const show = new Set(), auto = new Set();
    const walk = (r) => {
      const k = r.level + ":" + r.id;
      let any = hit(r);
      for (const c of T.kids.get(k) || []) if (walk(c)) { any = true; if (q) auto.add(k); }
      if (any) show.add(k);
      return any;
    };
    for (const t of T.tops) walk(t);
    return { show, auto, hit };
  }

  function numCell(v, f, cls) { return h("td", { class: ["n", "num", cls] }, ok(v) && +v !== 0 ? f(v) : h("span", { class: "muted" }, "—")); }
  function roasCls(v, be) { if (!ok(v) || !n(v)) return null; return be ? (+v >= be ? "up" : "dn") : null; }

  function rowEl(r, depth, T, V, d, el, ctx) {
    const k = r.level + ":" + r.id;
    const kids = (T.kids.get(k) || []).filter((c) => V.show.has(c.level + ":" + c.id));
    const open = S.open.has(k) || V.auto.has(k);
    const dim = !V.hit(r);
    const eff = r.effective || "UNKNOWN";
    const twist = kids.length || (T.kids.get(k) || []).length
      ? h("button", { type: "button", class: ["ads-tw", open && "open"], "aria-expanded": String(open), "aria-label": (open ? "Hide " : "Show ") + (KIDS[r.level] === "ad" ? "ads" : "ad sets"),
          onclick: (e) => { e.stopPropagation(); open ? S.open.delete(k) : S.open.add(k); draw(el, d, ctx); } }, html(I.chev))
      : h("span", { class: "ads-tw none", "aria-hidden": "true" });
    const lc = r.last_control;
    const act = canPause(r) ? "pause" : canStart(r) ? "restart" : null;
    const btn = act ? h("button", { type: "button", class: ["btn", "line", "sm", "ads-act", act], onclick: (e) => { e.stopPropagation(); confirmChange(r, act, T, d, el, ctx); } },
      html(act === "pause" ? I.pause : I.play), act === "pause" ? "Pause" : "Turn on") : h("span", { class: "muted ads-na" }, "—");
    const tr = h("tr", { class: ["ads-r", "lv-" + r.level, dim && "dim"], dataset: { k } },
      h("td", { class: "ads-name" },
        h("span", { class: "ads-ind", style: { "--d": depth } }, twist,
          h("span", { class: "ads-nm" },
            h("b", { title: r.name }, r.name),
            h("small", null, LEVEL[r.level], kids.length && !open ? ` · ${kids.length} ${KIDS[r.level] === "ad" ? (kids.length === 1 ? "ad" : "ads") : (kids.length === 1 ? "ad set" : "ad sets")}` : "",
              lc ? h("span", { class: ["ads-lc", lc.status] }, ` · ${lc.result}`) : null)))),
      h("td", null, h("span", { class: ["ads-st", isOn(r) ? "on" : /PAUSED|ARCHIVED|DELETED/.test(eff) ? "off" : "warn"] }, h("i", { "aria-hidden": "true" }), EFF[eff] || eff.replace(/_/g, " ").toLowerCase())),
      numCell(r.y_spend, fmt.inr),
      numCell(r.spend, fmt.inr),
      numCell(r.purchases, (v) => fmt.num(v)),
      numCell(r.roas, (v) => fmt.roas(v, { exact: true }), roasCls(r.roas, d.breakeven_roas)),
      d.poas ? numCell(r.poas, (v) => fmt.roas(v, { exact: true }), ok(r.poas) && n(r.poas) ? (+r.poas >= 1 ? "up" : "dn") : null) : null,
      h("td", { class: "ads-btn" }, btn));
    const out = [tr];
    if (open) for (const c of kids) out.push(...rowEl(c, depth + 1, T, V, d, el, ctx));
    return out;
  }

  /* ---------------------------------------------------------------- the confirm */
  function confirmChange(r, act, T, d, el, ctx) {
    const verb = act === "pause" ? "Pause" : "Turn on";
    const k = r.level + ":" + r.id;
    const below = (T.kids.get(k) || []).length;
    const after = act === "pause" ? "PAUSED" : "ACTIVE";
    const fact = (label, v) => h("div", { class: "ads-f" }, h("span", null, label), h("b", { class: "num" }, v));
    window.UI.modal({
      title: `${verb} this ${LEVEL[r.level].toLowerCase()}?`,
      body: (b) => b.append(...[   // append() would print a null as the word "null"
        h("p", { class: "ads-m-name" }, r.name),
        h("div", { class: "ads-chg" },
          h("span", null, "Status"), h("b", { class: "num" }, r.status || "—"), html('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>'), h("b", { class: "num" }, after)),
        act === "pause" && below ? h("p", { class: "ads-m-note" }, `Its ${below} ${r.level === "campaign" ? "ad sets and their ads" : "ads"} stop delivering too.`) : null,
        act === "restart" && r.level !== "campaign" ? h("p", { class: "ads-m-note" }, "It only delivers if the campaign and ad set above it are on too.") : null,
        h("div", { class: "ads-fs" },
          fact("Spend, 7 days", fmt.inr(r.spend)), fact("Spend, last day", fmt.inr(r.y_spend)), fact("Purchases", fmt.num(r.purchases || 0)),
          fact("ROAS", fmt.roas(r.roas, { exact: true })), d.poas ? fact("POAS", fmt.roas(r.poas, { exact: true })) : null),
        h("p", { class: ["ads-m-safe", d.dry_run && "dry"] }, d.dry_run
          ? "Dry run is on: this is recorded as what would change. Nothing reaches Meta."
          : d.route === "mcp" ? "Dry run is off: Claude makes this change through your Meta connection in Claude now and checks it took (about a minute). This changes your live ads." : "Dry run is off, but the token route is not wired yet: nothing is sent.")].filter(Boolean)),
      actions: [
        { label: "Cancel", kind: "line" },
        { label: d.dry_run ? `Record ${verb.toLowerCase()}` : verb, kind: "primary", onClick: async () => {
          const t = await ctx.api("/api/controls", { method: "POST", body: { level: r.level, entity_id: r.id, action: act } });
          toast(t.result ? t.result.charAt(0).toUpperCase() + t.result.slice(1) : "Recorded.", t.status === "failed" ? "err" : "ok");
          window.UI.refreshTape && window.UI.refreshTape();
          render(el, ctx);
        } }],
    });
  }

  /* ---------------------------------------------------------------- refresh */
  function refreshBox(d, el, ctx) {
    const R = d.refresh || {};
    const running = R.state === "running";
    const go = (path, word) => async () => {
      try { await ctx.api(path, { method: "POST", body: {} }); toast(word); watch(el, ctx); render(el, ctx); }
      catch (e) { toast(e.message, "err"); }
    };
    const b = h("button", { type: "button", class: "btn line sm", disabled: running || null,
      onclick: go("/api/refresh/meta", R.pulls_meta ? "Claude is reading the new days from Meta." : "Rebuilding the data.") },
      html(I.refresh), running ? "Refreshing…" : "Refresh data");
    const rebuild = h("button", { type: "button", class: "btn text sm ads-rb", disabled: running || null,
      onclick: go("/api/ads/rebuild", "Rebuilding from the files here.") }, "Rebuild from files");
    const P = R.pull, cost = P && P.cost_usd ? " · $" + (+P.cost_usd).toFixed(2) : "";
    const line = running ? (R.message || "Working…") : R.state === "failed" ? `Last refresh: ${R.message}` :
      `Last refreshed ${when(R.last_refreshed)}` + (R.state === "done" && R.message ? ` · ${R.message}${cost}` : "");
    return h("div", { class: ["ads-ref", running && "run", R.state === "failed" && "bad"] }, b,
      h("span", { class: "ads-ref-t num", title: line }, line), info(R.note || ""), R.pulls_meta ? rebuild : null);
  }
  function watch(el, ctx) {
    clearTimeout(S.poll);
    S.poll = setTimeout(async () => {
      if (!el.isConnected) return;
      try {
        const r = await ctx.api("/api/ads/refresh");
        if (r.state === "running") return watch(el, ctx);
        toast(r.state === "failed" ? "Refresh failed: " + r.message : "Data refreshed.", r.state === "failed" ? "err" : "ok");
        render(el, ctx);
      } catch (e) { /* the next screen load shows it */ }
    }, 1500);
  }

  /* ---------------------------------------------------------------- check the Meta connection (read-only) */
  function checkBox(d, el, ctx) {
    const c = d.check;
    const line = h("span", { class: ["ads-ref-t", "num", c && (c.connected ? "ok" : "bad")] },
      c ? (c.connected ? `Connected · ${c.seconds}s` : "Not connected") + ` · ${when(c.at)}` : "Not checked yet");
    if (c) line.title = c.connected ? `Read ${c.campaign}: ${(c.live && c.live.effective_status) || "?"}` : String(c.error || "");
    const b = h("button", { type: "button", class: "btn line sm", onclick: async () => {
      b.disabled = true; b.lastChild.textContent = "Checking…";
      try {
        const r = await ctx.api("/api/controls/check", { method: "POST", body: {} });
        toast(r.connected ? `Meta connection works (${r.seconds}s).` : "Could not reach Meta: " + (r.error || "no answer"), r.connected ? "ok" : "err");
      } catch (e) { toast(e.message, "err"); }
      render(el, ctx);
    } }, html(I.plug), h("span", null, "Check Meta connection"));
    return h("div", { class: "ads-ref" }, b, line,
      info("Read-only: starts Claude on this computer and reads one campaign through your Meta connection in Claude. Changes nothing, so it works with dry run on. Takes 15 to 60 seconds."));
  }

  /* ---------------------------------------------------------------- recent owner changes */
  function recent(d) {
    const c = d.controls || [];
    if (!c.length) return null;
    const ST = { dry_run: "Dry run", waiting_for_agent: "Waiting for the agent", not_sent: "Not sent", failed: "Failed",
      running: "Working in Meta", done: "Done in Meta" };
    return h("section", { class: "card ads-recent" },
      h("div", { class: "card-h" }, h("h2", null, "Your recent changes"), info("Each press is a ticket in the decision ledger, approved by you. It also shows on the Log screen.")),
      h("ul", null, ...c.slice(0, 8).map((x) => {
        const li = h("li", null, h("span", { class: "ads-w num" }, when(x.at)), h("span", { class: ["pill", x.status === "failed" ? "neg" : x.status === "done" ? "pos" : "hold"] }, ST[x.status] || x.status),
          h("span", { class: "ads-rt" }, x.result || ""), h("span", { class: "muted num" }, x.ticket_id));
        if (x.calls && x.calls.length) hover(li, () => tip.text("The exact call", x.calls.map((c2) => `${c2.tool} ${c2.args.entity_type} ${c2.args.entity_id}${c2.args.fields ? " " + c2.args.fields : ""}`).join("\n")));
        return li;
      })));
  }

  /* ---------------------------------------------------------------- the screen */
  let cache = null;
  function render(el, ctx) {
    el.classList.add("ads");
    if (!el.childElementCount) window.UI.skeleton(el, ["row", "row", "row", "row"]);
    clearTimeout(S.live);
    return ctx.api("/api/ads").then((d) => {
      cache = d; draw(el, d, ctx);
      if (d.refresh && d.refresh.state === "running") watch(el, ctx);
      if ((d.controls || []).some((x) => x.status === "running"))   // a live change: Claude is working, look again in 4s
        S.live = setTimeout(() => { if (el.isConnected && location.hash.startsWith("#ads")) render(el, ctx); }, 4000);
    },
      (e) => window.UI.empty(el, { title: "Could not load your ads", hint: e.message, icon: "error" }));
  }

  function draw(el, d, ctx) {
    const T = index(d.rows);
    const V = visible(T);
    const a = document.activeElement, refocus = a && el.contains(a) && a.matches(".ads-q");
    const pos = refocus ? a.selectionStart : null;
    const q = h("input", { class: "field ads-q", type: "search", placeholder: "Search campaigns, ad sets and ads", value: S.q, "aria-label": "Search ads" });
    let t0 = 0;
    q.addEventListener("input", () => { S.q = q.value; clearTimeout(t0); t0 = setTimeout(() => draw(el, d, ctx), 120); });
    const segBox = h("span");
    window.UI.charts.segmented(segBox, FILTERS, S.filter, (v) => { S.filter = v; window.UI.store.set(KEY, v); draw(el, d, ctx); }, { small: true, label: "Status" });
    const tops = T.tops.filter((r) => V.show.has(r.level + ":" + r.id));
    const live = d.rows.filter((r) => isOn(r));
    const body = [];
    for (const r of tops.slice(0, 400)) body.push(...rowEl(r, 0, T, V, d, el, ctx));
    const table = tops.length ? h("div", { class: "ads-tblw" }, h("table", { class: "led ads-t" },
      h("thead", null, h("tr", null, h("th", null, "Name"), h("th", null, "Status"),
        h("th", { class: "n" }, `Spend ${fmt.date(d.to)}`), h("th", { class: "n" }, "Spend 7d"), h("th", { class: "n" }, "Purchases 7d"),
        h("th", { class: "n" }, "ROAS 7d", d.breakeven_roas ? info(`Green at or above break-even ROAS ${fmt.roas(d.breakeven_roas, { exact: true })}, red below.`) : null),
        d.poas ? h("th", { class: "n" }, "POAS 7d", info("Gross profit per rupee of ad spend: Meta revenue × the store's profit per rupee of sales on the same days. Above 1 the ads pay for themselves.")) : null,
        h("th", null, ""))),
      h("tbody", null, ...body)))
      : h("p", { class: "ads-none" }, S.q ? `Nothing matches “${S.q}”.` : "Nothing with this status.");
    el.replaceChildren(...[   // replaceChildren would print a null as the word "null"
      d.dry_run ? h("div", { class: "ads-banner", role: "status" }, h("b", null, "DRY RUN"), d.banner) : null,
      h("section", { class: "card ads-main" },
        h("div", { class: "card-h" },
          h("h2", null, "Every ad", h("span", { class: "n" }, `${d.counts.campaign} campaigns · ${d.counts.adset} ad sets · ${d.counts.ad} ads · ${live.length} on`)),
          info(`Status is the latest Meta reported at the last sync. Numbers are ${fmt.range(d.from, d.to)} from the warehouse.`),
          h("span", { class: "grow" }), checkBox(d, el, ctx), refreshBox(d, el, ctx)),
        h("div", { class: "ads-bar" }, h("span", { class: "ads-qw" }, html(I.search), q), segBox,
          h("span", { class: "grow" }),
          h("button", { type: "button", class: "btn text sm", onclick: () => { S.open.clear(); draw(el, d, ctx); } }, "Collapse all")),
        table,
        tops.length > 400 ? h("p", { class: "ads-none" }, `Showing the first 400 of ${tops.length}. Search to narrow it.`) : null),
      recent(d)].filter(Boolean));
    if (refocus) { const x = el.querySelector(".ads-q"); x.focus({ preventScroll: true }); try { x.setSelectionRange(pos, pos); } catch (e) { /* search input */ } }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "ads", label: "Ads", icon: ICON, render, keywords: "campaigns ad sets pause" });
})();
