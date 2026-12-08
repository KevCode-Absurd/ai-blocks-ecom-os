/* Ads: every campaign, ad set and ad, with what it is doing now and what it made. One question: what should be on?
   Built with the kit (kit.js): the takeaway (what is on, this week's spend, how much of it went to campaigns under
   break-even), key numbers, where the spend went (a bar per campaign, green at or above break-even, red below), what
   is on and off (a donut per level), then the tree (campaign > ad set > ad) with status chips, spend on the last day
   and over 7 days with a share bar, purchases, ROAS and POAS (ROAS on gross profit, from the profit read-out). Search,
   a status filter, and Pause / Turn on on every row. A press opens a confirm with what will change and the 7-day
   numbers, then POST /api/controls makes an owner ticket. With dry run on (the default) the result is
   "dry run: would pause <name>" and nothing reaches Meta. Cards can be moved or hidden with "Edit layout".
   Reads GET /api/ads and GET /api/ads/refresh. Writes POST /api/controls, POST /api/controls/check (read-only check),
   POST /api/refresh/meta, POST /api/ads/rebuild and POST /api/ads/resync. Styles: screens/ads.css (prefix ads-). */
(() => {
  "use strict";
  const { h, fmt, toast, hover, tip } = window.UI;
  const K = window.K;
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
  const SHORT = { CAMPAIGN_PAUSED: "Off", ADSET_PAUSED: "Off", UNKNOWN: "New", IN_PROCESS: "In review", PENDING_REVIEW: "In review", DISAPPROVED: "Rejected" };
  const FILTERS = [
    { value: "live", label: "Live", title: "On now, or spent in the last 7 days" },
    { value: "on", label: "On" }, { value: "paused", label: "Paused" }, { value: "archived", label: "Archived" }, { value: "all", label: "All" }];
  const KEY = "aib-ads-filter";
  const S = { filter: window.UI.store.get(KEY) || "live", q: "", open: new Set(), poll: null, live: null, level: window.UI.store.get("aib-ads-level") || "campaign", distLevel: window.UI.store.get("aib-ads-dist") || "adset" };
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const n = (v) => (ok(v) ? +v : 0);
  const sum = (a, f) => a.reduce((x, r) => x + n(f(r)), 0);
  const plural = (k, one, many) => `${fmt.num(k)} ${k === 1 ? one : many}`;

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
  /** "BL - TOF - Diwali Sale - Foundation campaign - 24/10" -> "Diwali Sale - Foundation campaign" */
  function shortName(full) {
    const parts = String(full || "").split(/\s+[-–—]\s+/);
    if (parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) parts.splice(0, 2);
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) parts.pop();
    return parts.join(" - ") || full;
  }
  /** status as a chip: an icon or a word, never colour alone */
  function statusChip(r) {
    const eff = r.effective || "UNKNOWN";
    const word = EFF[eff] || eff.replace(/_/g, " ").toLowerCase();
    const kind = isOn(r) ? "line" : eff === "DISAPPROVED" ? "bad" : /ISSUES|REVIEW|PROCESS/.test(eff) ? "attention" : "neutral";
    const c = K.chip(SHORT[eff] || word, kind, { icon: false });
    c.classList.add("ads-chip"); if (isOn(r)) c.classList.add("on");
    if (SHORT[eff]) K.tip(c, word);
    return c;
  }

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

  function numCell(v, f, cls, label) { return h("td", { class: ["n", "num", cls], dataset: { l: label } }, ok(v) && +v !== 0 ? f(v) : h("span", { class: "muted" }, "—")); }
  function roasCls(v, be) { if (!ok(v) || !n(v)) return null; return be ? (+v >= be ? "up" : "dn") : null; }

  function rowEl(r, depth, T, V, d, ctx, maxSpend) {
    const k = r.level + ":" + r.id;
    const kids = (T.kids.get(k) || []).filter((c) => V.show.has(c.level + ":" + c.id));
    const open = S.open.has(k) || V.auto.has(k);
    const dim = !V.hit(r);
    const twist = kids.length || (T.kids.get(k) || []).length
      ? h("button", { type: "button", class: ["ads-tw", open && "open"], "aria-expanded": String(open), "aria-label": (open ? "Hide " : "Show ") + (KIDS[r.level] === "ad" ? "ads" : "ad sets"),
          onclick: (e) => { e.stopPropagation(); open ? S.open.delete(k) : S.open.add(k); drawTree(d, ctx); } }, html(I.chev))
      : h("span", { class: "ads-tw none", "aria-hidden": "true" });
    const lc = r.last_control;
    const act = canPause(r) ? "pause" : canStart(r) ? "restart" : null;
    const main = act ? h("button", { type: "button", class: ["btn", "line", "sm", "ads-act", act], onclick: (e) => { e.stopPropagation(); confirmChange(r, act, T, d, ctx); } },
      html(act === "pause" ? I.pause : I.play), act === "pause" ? "Pause" : "Turn on") : h("span", { class: "muted ads-na" }, "—");
    const more = moreButton(r, T, d, ctx);
    const btn = more ? h("span", { class: "ads-acts" }, main, more) : main;
    const share = maxSpend && n(r.spend) > 0 ? n(r.spend) / maxSpend : 0;
    const spendCell = h("td", { class: "n num ads-sp", dataset: { l: "Spend 7d" } },
      n(r.spend) > 0 ? h("span", { class: "ads-spw" }, h("span", { class: "ads-spb", "aria-hidden": "true" }, h("i", { style: { width: (share * 100).toFixed(1) + "%" } })), fmt.inr(r.spend))
        : h("span", { class: "muted" }, "—"));
    const tr = h("tr", { class: ["ads-r", "lv-" + r.level, dim && "dim"], dataset: { k } },
      h("td", { class: "ads-name" },
        h("span", { class: "ads-ind", style: { "--d": depth } }, twist,
          h("span", { class: "ads-nm" },
            h("b", { title: r.name }, r.name),
            h("small", null, LEVEL[r.level], kids.length && !open ? ` · ${kids.length} ${KIDS[r.level] === "ad" ? (kids.length === 1 ? "ad" : "ads") : (kids.length === 1 ? "ad set" : "ad sets")}` : "",
              lc ? h("span", { class: ["ads-lc", lc.status] }, ` · ${lc.result}`) : null)))),
      h("td", { class: "ads-stc" }, statusChip(r)),
      numCell(r.y_spend, fmt.inr, null, `Spend ${fmt.date(d.to)}`),
      spendCell,
      h("td", { class: "ads-sk", dataset: { l: "Spend by day" } }, r.d7 ? html(window.UI.charts.spark(r.d7, { w: 72, h: 18, labels: d.days7, fmt: (v) => fmt.inr(v), label: `${r.name}: spend by day` })) : null),
      numCell(r.purchases, (v) => fmt.num(v), null, "Purchases 7d"),
      numCell(r.roas, (v) => fmt.roas(v, { exact: true }), roasCls(r.roas, d.breakeven_roas), K.word("roas") + " 7d"),
      d.poas ? numCell(r.poas, (v) => fmt.roas(v, { exact: true }), ok(r.poas) && n(r.poas) ? (+r.poas >= 1 ? "up" : "dn") : null, K.word("poas") + " 7d") : null,
      h("td", { class: "ads-btn" }, btn));
    const out = [tr];
    if (open) for (const c of kids) out.push(...rowEl(c, depth + 1, T, V, d, ctx, maxSpend));
    return out;
  }

  /* ---------------------------------------------------------------- the confirm */
  function confirmChange(r, act, T, d, ctx) {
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
          fact(K.word("roas"), fmt.roas(r.roas, { exact: true })), d.poas ? fact(K.word("poas"), fmt.roas(r.poas, { exact: true })) : null),
        h("p", { class: ["ads-m-safe", d.dry_run && "dry"] }, d.dry_run
          ? "Dry run is on: this is recorded as what would change. Nothing reaches Meta."
          : d.route === "mcp" ? "Dry run is off: Claude makes this change through your Meta connection in Claude now and checks it took (about a minute). This changes your live ads." : "Dry run is off, but the token route is not wired yet: nothing is sent.")].filter(Boolean)),
      actions: [
        { label: "Cancel", kind: "line" },
        { label: d.dry_run ? `Record ${verb.toLowerCase()}` : verb, kind: "primary", onClick: async () => {
          const t = await ctx.api("/api/controls", { method: "POST", body: { level: r.level, entity_id: r.id, action: act } });
          toast(t.result ? t.result.charAt(0).toUpperCase() + t.result.slice(1) : "Recorded.", t.status === "failed" ? "err" : "ok");
          window.UI.refreshTape && window.UI.refreshTape();
          render(S.el, ctx);
        } }],
    });
  }

  /* ---------------------------------------------------------------- more changes: budget, placements, launch a copy */
  const PLACES = [
    ["audience_network:*", "Audience Network (other apps and sites)"], ["messenger:*", "Messenger"], ["threads:*", "Threads"],
    ["facebook:right_hand_column", "Facebook right column"], ["facebook:marketplace", "Facebook Marketplace"],
    ["facebook:search", "Facebook search results"], ["facebook:instream_video", "Facebook in-stream video"],
    ["facebook:notification", "Facebook notifications"], ["instagram:explore", "Instagram Explore"],
    ["instagram:explore_home", "Instagram Explore home"], ["instagram:ig_search", "Instagram search results"]];
  const live = (d) => (d.dry_run ? "Dry run is on: this is recorded as what would change. Nothing reaches Meta."
    : "This changes your live ads: Claude makes it through your Meta connection now and reads it back (about a minute each).");
  function moreButton(r, T, d, ctx) {
    const items = [];
    if ((r.level === "campaign" || r.level === "adset") && n(r.budget) > 0 && r.status !== "ARCHIVED")
      items.push(["Change daily budget", () => budgetChange(r, d, ctx)]);
    if ((r.level === "adset" || r.level === "campaign") && r.status === "ACTIVE")
      items.push([r.level === "campaign" ? "Remove placements (all its live ad sets)" : "Remove placements", () => placementChange(r, d, ctx)]);
    if (r.level === "ad" && r.status !== "ARCHIVED" && r.status !== "DELETED") items.push(["Launch a copy", () => launchCopy(r, d, ctx)]);
    if (!items.length) return null;
    const b = h("button", { type: "button", class: "btn icon sm ads-more", "aria-label": `More changes to ${r.name}`, "aria-haspopup": "menu" }, "⋯");
    b.addEventListener("click", (e) => {
      e.stopPropagation();
      document.querySelector(".ads-menu")?.remove();
      const m = h("div", { class: "ads-menu", role: "menu" }, items.map(([label, fn]) =>
        h("button", { type: "button", role: "menuitem", onclick: (ev) => { ev.stopPropagation(); m.remove(); fn(); } }, label)));
      b.parentElement.append(m);
      m.querySelector("button")?.focus();
      const off = (ev) => { if (!m.contains(ev.target)) { m.remove(); document.removeEventListener("pointerdown", off, true); } };
      setTimeout(() => document.addEventListener("pointerdown", off, true));
      m.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { m.remove(); b.focus(); } });
    });
    return b;
  }
  async function send(body, ctx) {
    try {
      const t = await ctx.api("/api/controls", { method: "POST", body });
      const msg = t.status === "fanned_out" ? `${t.count} ad sets: ${t.tickets[0] && t.tickets[0].status === "dry_run" ? "recorded as dry runs" : "changing one after another"}.`
        : (t.result ? t.result.charAt(0).toUpperCase() + t.result.slice(1) : "Recorded.");
      toast(msg, t.status === "failed" ? "err" : "ok", { ms: 6000 });
      window.UI.refreshTape && window.UI.refreshTape();
      render(S.el, ctx);
      return true;
    } catch (e) { toast(e.message, "err", { ms: 7000 }); return false; }
  }
  function budgetChange(r, d, ctx) {
    const cur = n(r.budget);
    const inp = h("input", { class: "field num", type: "number", min: "1", step: "1", value: String(Math.round(cur)), "aria-label": "New daily budget" });
    const say = h("p", { class: "ads-m-note" });
    const upd = () => { const v = +inp.value; say.textContent = v > 0 ? `${v >= cur ? "Up" : "Down"} ${Math.abs(Math.round((v / cur - 1) * 100))}% from ${fmt.inr(cur)} a day.` : ""; };
    inp.addEventListener("input", upd); upd();
    window.UI.modal({
      title: `Daily budget for this ${LEVEL[r.level].toLowerCase()}`,
      body: (b) => b.append(h("p", { class: "ads-m-name" }, r.name),
        h("label", { class: "ads-fl" }, h("span", null, "New daily budget"), inp), say,
        h("p", { class: "ads-m-note" }, "Big jumps can restart Meta's learning; the agent's rules suggest steps of 20% or less."),
        h("p", { class: ["ads-m-safe", d.dry_run && "dry"] }, live(d))),
      actions: [{ label: "Cancel", kind: "line" },
        { label: d.dry_run ? "Record budget change" : "Change budget", kind: "primary",
          onClick: () => send({ level: r.level, entity_id: r.id, action: "budget", value: inp.value }, ctx) }],
    });
    setTimeout(() => inp.focus(), 50);
  }
  function placementChange(r, d, ctx, account = false) {
    const boxes = PLACES.map(([id, label]) => h("label", { class: "ads-pl" }, h("input", { type: "checkbox", value: id }), h("span", null, label)));
    const where = account ? "every live ad set in the account" : r.level === "campaign" ? "every live ad set in this campaign" : "this ad set";
    window.UI.modal({
      title: "Remove placements",
      body: (b) => b.append(account ? null : h("p", { class: "ads-m-name" }, r.name),
        h("p", { class: "ads-m-note" }, `Pick where the ads should stop showing, for ${where}. Every other targeting setting stays as it is; ad sets on Advantage+ placements switch to all placements minus these.`),
        h("div", { class: "ads-pls" }, boxes),
        h("p", { class: ["ads-m-safe", d.dry_run && "dry"] }, live(d))),
      actions: [{ label: "Cancel", kind: "line" },
        { label: d.dry_run ? "Record placement change" : "Remove placements", kind: "primary", onClick: () => {
          const ex = boxes.map((x) => x.querySelector("input")).filter((x) => x.checked).map((x) => x.value);
          if (!ex.length) { toast("Pick at least one placement.", "warn"); return false; }
          return send(account ? { level: "account", action: "placements", exclude: ex } : { level: r.level, entity_id: r.id, action: "placements", exclude: ex }, ctx);
        } }],
    });
  }
  function launchCopy(r, d, ctx) {
    window.UI.modal({
      title: "Launch a copy of this ad?",
      body: (b) => b.append(h("p", { class: "ads-m-name" }, r.name),
        h("p", { class: "ads-m-note" }, "Meta copies the ad into the same ad set (same creative, text and link) and switches the copy on. The original keeps running."),
        h("p", { class: ["ads-m-safe", d.dry_run && "dry"] }, live(d))),
      actions: [{ label: "Cancel", kind: "line" },
        { label: d.dry_run ? "Record launch" : "Launch copy", kind: "primary", onClick: () => send({ level: "ad", entity_id: r.id, action: "launch" }, ctx) }],
    });
  }

  /* ---------------------------------------------------------------- refresh and the connection check */
  function refreshBox(d, ctx) {
    const R = d.refresh || {};
    const running = R.state === "running";
    const go = (path, word) => async () => {
      try { await ctx.api(path, { method: "POST", body: {} }); toast(word); watch(ctx); render(S.el, ctx); }
      catch (e) { toast(e.message, "err"); }
    };
    const b = h("button", { type: "button", class: "btn line sm", disabled: running || null,
      onclick: go("/api/refresh/meta", R.pulls_meta ? "Claude is reading the new days from Meta." : "Rebuilding the data.") },
      html(I.refresh), running ? "Refreshing…" : "Refresh data");
    const rebuild = h("button", { type: "button", class: "btn text sm ads-rb", disabled: running || null,
      onclick: go("/api/ads/rebuild", "Rebuilding from the files here.") }, "Rebuild from files");
    const resync = h("button", { type: "button", class: "btn text sm ads-rb", disabled: running || null,
      onclick: go("/api/ads/resync", "Claude is reading the catalogue and any new creatives from Meta (read only).") },
      "Resync catalog & creatives");
    K.tip(resync, { title: "Resync catalog & creatives", body: "Reads the product catalogue, every creative and image or video not held yet, and the breakdowns from Meta (read only), then rebuilds. A refresh reads only today and yesterday; new ads' creatives come in on their own." });
    const P0 = R.pull, cost = P0 && P0.cost_usd ? " · $" + (+P0.cost_usd).toFixed(2) : "";
    const line = running ? (R.message || "Working…") : R.state === "failed" ? `Last refresh: ${R.message}` :
      `Last refreshed ${when(R.last_refreshed)}` + (R.state === "done" && R.message ? ` · ${R.message}${cost}` : "");
    K.tip(b, { title: running ? "Refreshing" : "Refresh data", body: [line, R.note].filter(Boolean).join(". ") });
    return h("div", { class: ["ads-ref", running && "run", R.state === "failed" && "bad"] }, b, R.pulls_meta ? rebuild : null,
      R.pulls_meta ? resync : null);
  }
  function agoMin(m) {
    m = Math.round(+m);
    return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.floor(m / 60)} h ago` : `${Math.floor(m / 1440)} d ago`;
  }
  function refreshLine(d) {
    const R = d.refresh || {};
    const running = R.state === "running";
    return running ? K.chip(R.message || "Refreshing…", "attention") : R.state === "failed" ? K.chip("Last refresh failed", "bad")
      : h("span", { class: "ads-ref-t num" }, R.minutes_since_last != null ? `Updated ${agoMin(R.minutes_since_last)}` : `Data ${when(R.last_refreshed)}`);
  }
  function watch(ctx) {
    clearTimeout(S.poll);
    S.poll = setTimeout(async () => {
      if (!S.el || !S.el.isConnected) return;
      try {
        const r = await ctx.api("/api/ads/refresh");
        if (r.state === "running") return watch(ctx);
        toast(r.state === "failed" ? "Refresh failed: " + r.message : "Data refreshed.", r.state === "failed" ? "err" : "ok");
        render(S.el, ctx);
      } catch (e) { /* the next screen load shows it */ }
    }, 1500);
  }
  function checkBox(d, ctx) {
    const c = d.check;
    const b = h("button", { type: "button", class: "btn line sm", onclick: async () => {
      b.disabled = true; b.lastChild.textContent = "Checking…";
      try {
        const r = await ctx.api("/api/controls/check", { method: "POST", body: {} });
        toast(r.connected ? `Meta connection works (${r.seconds}s).` : "Could not reach Meta: " + (r.error || "no answer"), r.connected ? "ok" : "err");
      } catch (e) { toast(e.message, "err"); }
      render(S.el, ctx);
    } }, html(I.plug), h("span", null, "Check Meta"));
    K.tip(b, { title: c ? (c.connected ? `Connected · ${c.seconds}s · ${when(c.at)}` : `Not connected · ${when(c.at)}`) : "Not checked yet",
      body: (c && !c.connected && c.error ? String(c.error) + ". " : "") + "Read-only: starts Claude on this computer and reads one campaign through your Meta connection in Claude. Changes nothing, so it works with dry run on. Takes 15 to 60 seconds." });
    const st = c ? K.chip(c.connected ? "Meta connected" : "Not connected", c.connected ? "line" : "bad") : null;
    return h("div", { class: "ads-ref" }, st, b);
  }

  /* ---------------------------------------------------------------- facts for the takeaway and charts */
  function facts(d) {
    const rows = d.rows || [], be = d.breakeven_roas;
    const camps = rows.filter((r) => r.level === "campaign");
    const spent = camps.filter((r) => n(r.spend) > 0).sort((a, b) => n(b.spend) - n(a.spend));
    const spend = sum(spent, (r) => r.spend), day = sum(camps, (r) => r.y_spend), buys = sum(spent, (r) => r.purchases);
    const rev = sum(spent, (r) => n(r.roas) * n(r.spend));
    const gp = d.poas ? sum(spent, (r) => n(r.poas) * n(r.spend)) : null;
    const under = ok(be) ? spent.filter((r) => n(r.roas) < be) : [];
    const underSpend = sum(under, (r) => r.spend);
    const on = { campaign: 0, adset: 0, ad: 0 };
    for (const r of rows) if (isOn(r)) on[r.level] = (on[r.level] || 0) + 1;
    const issues = rows.filter((r) => /ISSUES|DISAPPROVED/.test(r.effective || ""));
    return { be, camps, spent, spend, day, buys, rev, roas: spend ? rev / spend : null, poas: gp !== null && spend ? gp / spend : null,
      under, underSpend, share: spend ? underSpend / spend : null, on, issues, drag: under.slice().sort((a, b) => n(b.spend) - n(a.spend))[0] };
  }
  function findInTree(r, ctx) {
    S.q = r.name; S.filter = "all";
    drawTree(S.d, ctx);
    const card = S.el.querySelector('[data-card="tree"]');
    if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function takeaway(d, F, ctx) {
    const pct = F.share !== null ? Math.round(F.share * 100) : null;
    const days = d.days7 || [];
    const daySpend = days.map((_, i) => sum(F.camps, (r) => (r.d7 || [])[i]));
    const notes = [];
    if (d.dry_run) notes.push("Dry run: Pause and Turn on only record a ticket");
    if (F.issues.length) notes.push(`${plural(F.issues.length, "item has", "items have")} issues`);
    const noBe = !!d.money_hidden && !ok(F.be);   // the owner hides break-even from this person: no verdict against it
    const rev = ok(F.rev) ? F.rev : (ok(F.roas) && F.spend > 0 ? F.roas * F.spend : null);
    const catalog = [
      { id: "spend", name: "Spend, 7d", group: "Spend", note: "Total campaign spend over the last 7 days",
        make: () => ({ id: "ads-spend", label: `${K.word("spend")}, 7d`, num: F.spend, fmt: (v) => fmt.inr(v), sub: `${fmt.inr(F.day)} on ${fmt.date(d.to)}`, spark: daySpend, labels: days }) },
      { id: "buys", name: "Purchases, 7d", group: "Sales", note: "Meta-attributed purchases over the last 7 days",
        make: () => ({ id: "ads-buys", label: "Purchases, 7d", num: F.buys, fmt: fmt.num, sub: F.buys ? `${fmt.inr(F.spend / F.buys)} each` : null }) },
      { id: "roas", name: "ROAS, 7d", group: "Return", note: "Meta sales ÷ ad spend over the last 7 days",
        make: () => ({ id: "ads-roas", label: K.term("roas"), value: fmt.roas(F.roas, { exact: true }), sub: ok(F.be) ? `b/e ${fmt.roas(F.be, { exact: true })}` : "7 days" }) },
      { id: "poas", name: "POAS, 7d", group: "Return", note: "Gross profit per ₹1 of ad spend over 7 days",
        make: () => (d.poas ? { id: "ads-poas", label: K.term("poas"), value: fmt.roas(F.poas, { exact: true }), sub: "pays above 1×", help: "Gross profit per ₹1 of ad spend, 7 days. Above 1× the ads pay for themselves." } : null) },
      { id: "on", name: "On now", group: "Delivery", note: "Campaigns, ad sets and ads delivering now",
        make: () => ({ id: "ads-on", label: "On now", value: fmt.num(F.on.campaign), sub: `${fmt.num(F.on.adset)} ad sets · ${fmt.num(F.on.ad)} ads`, help: "Campaigns delivering now, as Meta reported at the last sync." }) },
      { id: "rev", name: "Meta revenue, 7d", group: "Sales", note: "Estimated Meta-attributed sales over 7 days",
        make: () => (rev !== null && F.spend > 0 ? { id: "ads-rev", label: "Meta revenue, 7d", num: rev, fmt: (v) => fmt.inr(v), sub: F.buys ? `${fmt.num(F.buys)} purchases` : "7 days",
          help: "Estimated sales Meta credits across campaigns over the last 7 days." } : null) },
      { id: "cpa", name: "Cost per order, 7d", group: "Efficiency", note: "7-day ad spend ÷ Meta purchases",
        make: () => (F.buys > 0 && F.spend > 0 ? { id: "ads-cpa", label: K.term("cpa"), num: F.spend / F.buys, fmt: (v) => fmt.inr(v), sub: `${fmt.num(F.buys)} purchases`,
          help: "Average ad spend per purchase over the last 7 days." } : null) },
      { id: "aov", name: "Meta AOV, 7d", group: "Sales", note: "Average order value on 7-day Meta sales",
        make: () => (F.buys > 0 && rev !== null && rev > 0 ? { id: "ads-aov", label: K.term("aov"), num: rev / F.buys, fmt: (v) => fmt.inr(v), sub: "7 days",
          help: "Estimated Meta revenue ÷ purchases over the last 7 days." } : null) },
      { id: "daily", name: "Latest day spend", group: "Spend", note: "Ad spend on the most recent day in data",
        make: () => (ok(F.day) ? { id: "ads-day", label: "Latest day spend", num: F.day, fmt: (v) => fmt.inr(v), sub: d.to ? fmt.date(d.to) : "last day",
          help: "Total campaign spend on the latest day in the warehouse." } : null) },
      { id: "under_spend", name: "Spend below b/e", group: "Risk", note: "7-day spend in campaigns under break-even ROAS",
        make: () => (ok(F.be) && !noBe ? { id: "ads-under-sp", label: "Spend below b/e", num: F.underSpend, fmt: (v) => fmt.inr(v), sub: pct !== null ? `${pct}% of spend` : null,
          help: `7-day spend in campaigns below break-even (${fmt.roas(F.be, { exact: true })}).` } : null) },
      { id: "under_count", name: "Campaigns below b/e", group: "Risk", note: "Campaigns under break-even out of all campaigns",
        make: () => (ok(F.be) && !noBe ? { id: "ads-under-ct", label: "Below break-even", value: `${F.under.length}/${F.camps.length}`, sub: F.spent.length ? `${F.spent.length} spent 7d` : "campaigns",
          help: "Campaigns whose 7-day ROAS sits below break-even out of all campaigns." } : null) },
      { id: "issues", name: "Items with issues", group: "Delivery", note: "Campaigns, ad sets or ads with issues or disapproved",
        make: () => ({ id: "ads-issues", label: "With issues", num: F.issues.length, fmt: fmt.num, sub: F.issues.length ? "needs attention" : "all clear",
          help: "Campaigns, ad sets or ads reported by Meta as disapproved or having delivery issues." }) },
    ];
    return K.takeaway({
      verdict: !F.spend || noBe ? "neutral" : pct >= 50 ? "bad" : pct > 0 ? "attention" : "good",
      status: !F.spend ? "No spend" : noBe ? "Break-even hidden by the owner" : pct > 0 ? `${pct}% of spend below break-even` : "All spend above break-even",
      say: noBe ? `${fmt.inr(F.spend)} spent in the last 7 days.` : F.spend ? `${fmt.inr(F.underSpend)} of this week's ${fmt.inr(F.spend)} went to ${plural(F.under.length, "campaign", "campaigns")} under break-even ${fmt.roas(F.be, { exact: true })}.` : "Nothing spent in the last 7 days.",
      notes,
      metricsKey: "ads",
      defaults: ["spend", "buys", "roas", "poas", "on"],
      max: 10,
      catalog,
      action: F.drag ? { label: "Biggest drag", onClick: () => findInTree(F.drag, ctx) } : null,
      more: { title: "About these numbers", body: (b) => b.append(...[
        h("section", { class: "dr-sec" }, h("h3", null, "Dates"), h("p", null, `Numbers are ${fmt.range(d.from, d.to)} from the warehouse. Status is the latest Meta reported at the last sync.`)),
        d.banner ? h("section", { class: "dr-sec" }, h("h3", null, d.dry_run ? "Dry run" : "Live changes"), h("p", null, d.banner)) : null,
        h("section", { class: "dr-sec" }, h("h3", null, "Every press is a ticket"), h("p", null, "Each Pause or Turn on is a ticket in the decision ledger, approved by you. It also shows on the Log screen.")),
        d.poas ? h("section", { class: "dr-sec" }, h("h3", null, K.word("poas")), h("p", null, "Gross profit per rupee of ad spend: Meta revenue × the store's profit per rupee of sales on the same days. Above 1 the ads pay for themselves.")) : null,
      ].filter(Boolean)) },
    });
  }

  /** how 7-day ROAS is spread across campaigns, ad sets or ads (spend-weighted view lives in the bars) */
  function distCard(d, F) {
    const box = h("div");
    const draw = () => {
      const rows = (d.rows || []).filter((r) => r.level === S.distLevel && n(r.spend) > 0);
      if (rows.length < 2) { K.emptyState(box, { art: "chart", title: "Too few with spend to show a spread" }); return; }
      K.charts.hist(box, rows.map((r) => ({ value: n(r.roas), label: shortName(r.name) })), { fmt: (v) => fmt.roas(v), xLabel: `${K.word("roas")}, 7 days`,
        unit: { campaign: "campaigns", adset: "ad sets", ad: "ads" }[S.distLevel], split: ok(F.be) ? F.be : null, splitLabel: "Below break-even",
        marks: ok(F.be) ? [{ value: F.be, label: "b/e" }] : [], height: 220, label: `${K.word("roas")} across ${S.distLevel}s` });
    };
    const seg = K.seg([{ value: "campaign", label: "Campaigns" }, { value: "adset", label: "Ad sets" }, { value: "ad", label: "Ads" }], S.distLevel,
      (v) => { S.distLevel = v; window.UI.store.set("aib-ads-dist", v); draw(); }, { small: true, label: "Level" });
    const card = K.card({ id: "dist", title: `${K.word("roas")} distribution`, span: 3, tools: [seg.el], body: box,
      help: "How many campaigns, ad sets or ads land at each 7-day return. Red bars sit below break-even. Solid line: mean; dashed: median." });
    draw();
    return card;
  }

  function spendCard(d, F, ctx) {
    const box = h("div", { class: "ads-spc" });
    const legend = ok(F.be) ? h("ul", { class: "legend ads-leg", "aria-label": "Legend" },
      h("li", null, h("i", { class: "k box", style: { background: "var(--pos)" } }), "At or above break-even"),
      h("li", null, h("i", { class: "k box", style: { background: "var(--neg)" } }), "Under break-even")) : null;
    const card = K.card({ id: "spend", title: "Where this week's spend went", span: 6, hero: true, body: (b) => b.append(...[legend, box].filter(Boolean)),
      sub: F.spent.length ? plural(F.spent.length, "campaign", "campaigns") : null,
      help: `One bar per campaign, by 7-day spend. Green earned at or above break-even ${K.word("roas")}, red below. Click one to find it in the list.` });
    if (!F.spent.length) { K.emptyState(box, { art: "chart", title: "Nothing spent in the last 7 days", hint: "Refresh the data to read new days." }); return card; }
    const rows = F.spent.slice(0, 12).map((r) => {
      const under = ok(F.be) && n(r.roas) < F.be;
      return { label: shortName(r.name), value: n(r.spend), r, color: ok(F.be) ? (under ? "var(--neg)" : "var(--pos)") : "var(--c1)",
        title: `${fmt.roas(r.roas, { exact: true })} ${K.word("roas")} · ${under ? "under" : "at or above"} break-even · ${fmt.num(r.purchases || 0)} purchases` };
    });
    window.UI.charts.bars(box, rows, { fmt: (v) => fmt.inr(v), label: "7-day spend by campaign", labelCol: "Campaign", valueCol: "Spend, 7 days", onClick: (x) => findInTree(x.r, ctx) });
    if (F.spent.length > 12) box.append(h("p", { class: "ads-more muted" }, `+${F.spent.length - 12} more with smaller spend`));
    return card;
  }

  function statusCard(d) {
    const box = h("div", { class: "ads-don" });
    const LV = { campaign: "Campaigns", adset: "Ad sets", ad: "Ads" };
    const drawDon = () => {
      const rows = (d.rows || []).filter((r) => r.level === S.level);
      const g = { On: 0, Paused: 0, "Off (parent paused)": 0, "Issues or review": 0, Archived: 0 };
      for (const r of rows) {
        const e = r.effective || "UNKNOWN";
        if (e === "ACTIVE") g.On++; else if (e === "PAUSED") g.Paused++; else if (/_PAUSED$/.test(e)) g["Off (parent paused)"]++;
        else if (e === "ARCHIVED" || e === "DELETED") g.Archived++; else g["Issues or review"]++;
      }
      const parts = Object.entries(g).filter(([, v]) => v > 0).map(([name, value]) => ({ name, value }));
      if (!parts.length) { K.emptyState(box, { art: "box", title: `No ${LV[S.level].toLowerCase()}` }); return; }
      K.charts.donut(box, parts, { center: fmt.num(g.On), sub: "on now", fmt: fmt.num, size: 132, label: `${LV[S.level]} by status` });
    };
    const seg = K.seg(Object.entries(LV).map(([value, label]) => ({ value, label })), S.level, (v) => { S.level = v; window.UI.store.set("aib-ads-level", v); drawDon(); }, { small: true, label: "Level" });
    drawDon();
    return K.card({ id: "status", title: "On and off", span: 3, tools: [seg.el], body: box,
      help: "How many are delivering now, paused by you, off because the campaign or ad set above is paused, waiting on Meta, or archived." });
  }

  /* ---------------------------------------------------------------- the tree card */
  function treeCard(d, ctx) {
    S.treeBody = h("div", { class: "ads-tb" });
    const q = h("input", { class: "field ads-q", type: "search", placeholder: "Search campaigns, ad sets and ads", value: S.q, "aria-label": "Search ads" });
    let t0 = 0;
    q.addEventListener("input", () => { S.q = q.value; clearTimeout(t0); t0 = setTimeout(() => drawTree(S.d, ctx), 120); });
    S.qEl = q;
    const segBox = h("span", { class: "k-seg" });
    S.seg = window.UI.charts.segmented(segBox, FILTERS, S.filter, (v) => { S.filter = v; window.UI.store.set(KEY, v); drawTree(S.d, ctx); }, { small: true, label: "Status" });
    const bar = h("div", { class: "ads-bar" }, h("span", { class: "ads-qw" }, html(I.search), q), segBox, h("span", { class: "grow" }),
      h("button", { type: "button", class: "btn line sm", onclick: () => placementChange(null, S.d, ctx, true) }, "Remove placements everywhere"),
      h("button", { type: "button", class: "btn text sm", onclick: () => { S.open.clear(); drawTree(S.d, ctx); } }, "Collapse all"));
    const card = K.card({ id: "tree", title: "Every ad", span: 12, cls: "ads-main",
      sub: `${fmt.num(d.counts.campaign)} campaigns · ${fmt.num(d.counts.adset)} ad sets · ${fmt.num(d.counts.ad)} ads`,
      help: `Status is the latest Meta reported at the last sync. Numbers are ${fmt.range(d.from, d.to)} from the warehouse. Pause, Turn on and the ⋯ menu (budget, placements, launch a copy) each make a ticket that runs on your click.`,
      tools: [refreshLine(d), checkBox(d, ctx), refreshBox(d, ctx)], body: (b) => b.append(bar, S.treeBody) });
    drawTree(d, ctx);
    return card;
  }
  function drawTree(d, ctx) {
    if (!S.treeBody) return;
    if (S.qEl && S.qEl.value !== S.q) S.qEl.value = S.q;
    if (S.seg && S.seg.get && S.seg.get() !== S.filter && S.seg.set) S.seg.set(S.filter);
    const T = index(d.rows), V = visible(T);
    const tops = T.tops.filter((r) => V.show.has(r.level + ":" + r.id));
    const maxSpend = Math.max(0, ...d.rows.map((r) => n(r.spend)));
    const body = [];
    for (const r of tops.slice(0, 400)) body.push(...rowEl(r, 0, T, V, d, ctx, maxSpend));
    const be = d.breakeven_roas;
    const th = (label, help, cls) => { const c = h("th", { class: cls || null }, label); if (help) K.tip(c, help); return c; };
    const table = tops.length ? h("div", { class: "ads-tblw" }, h("table", { class: "led ads-t" },
      h("thead", null, h("tr", null, th("Name"), th("Status"),
        th(`Spend ${fmt.date(d.to)}`, "Spend on the last day in the data.", "n"), th("Spend 7d", "The bar shows the share against the biggest spender.", "n"), th("By day", "Spend each of the 7 days. Hover for the day."), th("Purchases 7d", null, "n"),
        th(`${K.word("roas")} 7d`, be ? `Green at or above break-even ${fmt.roas(be, { exact: true })}, red below.` : null, "n"),
        d.poas ? th(`${K.word("poas")} 7d`, "Gross profit per rupee of ad spend. Above 1 the ads pay for themselves.", "n") : null,
        h("th", null, ""))),
      h("tbody", null, ...body)))
      : K.emptyState(null, { art: "search", title: S.q ? `Nothing matches “${S.q}”` : "Nothing with this status",
        action: { label: "Show all", onClick: () => { S.q = ""; S.filter = "all"; window.UI.store.set(KEY, "all"); drawTree(S.d, ctx); } } });
    S.treeBody.replaceChildren(...[table, tops.length > 400 ? h("p", { class: "ads-none" }, `Showing the first 400 of ${tops.length}. Search to narrow it.`) : null].filter(Boolean));
  }

  /* ---------------------------------------------------------------- recent owner changes */
  function recentCard(d) {
    const c = d.controls || [];
    if (!c.length) return null;
    const ST = { dry_run: "Dry run", waiting_for_agent: "Waiting for the agent", not_sent: "Not sent", failed: "Failed",
      running: "Working in Meta", done: "Done in Meta" };
    const list = h("ul", { class: "ads-rc" }, ...c.slice(0, 8).map((x) => {
      const li = h("li", null, h("span", { class: "ads-w num" }, when(x.at)),
        K.chip(ST[x.status] || x.status, x.status === "failed" ? "bad" : x.status === "done" ? "good" : x.status === "running" ? "attention" : "neutral"),
        h("span", { class: "ads-rt" }, x.result || ""), h("span", { class: "muted num ads-tid" }, x.ticket_id));
      if (x.calls && x.calls.length) hover(li, () => tip.text("The exact call", x.calls.map((c2) => `${c2.tool} ${c2.args.entity_type} ${c2.args.entity_id}${c2.args.fields ? " " + c2.args.fields : ""}`).join("\n")));
      return li;
    }));
    return K.card({ id: "recent", title: "Your recent changes", span: 12, body: list, sub: plural(c.length, "change", "changes"),
      help: "Each press is a ticket in the decision ledger, approved by you. It also shows on the Log screen. Hover a row for the exact call." });
  }

  /* ---------------------------------------------------------------- the screen */
  function render(el, ctx) {
    S.el = el;
    el.classList.add("ads");
    if (!el.childElementCount) K.skeleton(el, "dashboard");
    clearTimeout(S.live);
    return ctx.api("/api/ads").then((d) => {
      draw(el, d, ctx);
      if (d.refresh && d.refresh.state === "running") watch(ctx);
      if ((d.controls || []).some((x) => x.status === "running"))   // a live change: Claude is working, look again in 4s
        S.live = setTimeout(() => { if (el.isConnected && location.hash.startsWith("#ads")) render(el, ctx); }, 4000);
    },
      (e) => K.emptyState(el, { art: "plug", title: "Could not load your ads", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } }));
  }

  function draw(el, d, ctx) {
    S.d = d;
    const F = facts(d);
    const a = document.activeElement, refocus = a && el.contains(a) && a.matches(".ads-q");
    const pos = refocus ? a.selectionStart : null;
    el.replaceChildren(takeaway(d, F, ctx));
    K.layout(el, "ads", [spendCard(d, F, ctx), distCard(d, F), statusCard(d), treeCard(d, ctx), recentCard(d)]);
    if (refocus) { const x = el.querySelector(".ads-q"); x.focus({ preventScroll: true }); try { x.setSelectionRange(pos, pos); } catch (e) { /* search input */ } }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "ads", label: "Ads", icon: ICON, render, keywords: "campaigns ad sets pause",
    about: "Every campaign, ad set and ad over the last 7 days: what is on, where the spend went, how returns are spread, and Pause or Turn on for each." });
})();
