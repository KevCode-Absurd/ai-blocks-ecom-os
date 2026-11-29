/* Ads Manager: every campaign, ad set and ad in one fast table, laid out like Meta's Ads Manager but simpler. Tabs for
   the three levels; a campaign row drops down into its ad sets, an ad set into its ads. Columns: spend, impressions,
   CPM, link clicks, CTR, cost per click, landing page views, cost per view, adds to cart, purchases, cost per purchase,
   revenue, ROAS and ROAS on gross profit (POAS). A breakdown (age, gender, placement, platform, format, device, region)
   adds rows under each line and under the account total. Each row carries the agent's recommended action (its own
   pause and scale rules): hover it for what it means and why, Accept does it, Reject asks why and the reason goes to
   the agent's memory. Tick rows to change several at once. The switch at the top right sets what a click may do in
   Meta: Read only (nothing is sent), Draft (staged, never published) or Publish.
   Reads GET /api/manager, /api/manager/breakdown, /api/actions. Writes POST /api/controls (the owner's change, the
   same ticket as the Ads screen), /api/manager/reject, /api/manager/mode, /api/actions/decide.
   Styles: screens/manager.css (prefix am-). */
(() => {
  "use strict";
  const { h, fmt, toast } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M3.5 9h17M9 9v10.5"/></svg>';
  const CHEV = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
  const html = (x) => h("span", { html: x, style: { display: "contents" } });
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
    { k: "spend", label: "Amount spent", f: money, tip: "What Meta charged in the dates." },
    { k: "impressions", label: "Impressions", f: num },
    { k: "cpm", label: "CPM", f: money, tip: "Cost per 1,000 impressions." },
    { k: "link_clicks", label: "Link clicks", f: num },
    { k: "ctr", label: "CTR (link)", f: pct, tip: "Link clicks out of impressions." },
    { k: "cpc", label: "CPC (link)", f: money, tip: "Cost per link click." },
    { k: "landing_page_views", label: "Landing views", f: num, tip: "Landing page views: the page loaded after the click." },
    { k: "cost_lpv", label: "Cost / view", f: money, tip: "Cost per landing page view." },
    { k: "add_to_cart", label: "Adds to cart", f: num },
    { k: "purchases", label: "Purchases", f: num, tip: "Purchases Meta credits to the ads (its attribution setting)." },
    { k: "cpa", label: "Cost / purchase", f: money },
    { k: "purchase_value", label: "Revenue", f: money, tip: "Purchase value Meta credits to the ads." },
    { k: "roas", label: "ROAS", f: x2, tip: "Revenue Meta credits, divided by spend." },
    { k: "poas", label: "POAS", f: x2, tip: "Gross profit (after product costs) divided by spend. Over 1× the ads pay for themselves.", poas: true },
  ];
  const S = { level: "campaign", show: "delivery", q: "", by: "", sort: "spend", desc: true, sel: new Map(), open: new Set(),
    data: {}, kids: {}, bd: null, el: null, ctx: null, prio: null, limit: 300 };
  const key = (r) => r.level + ":" + r.id;

  /* ---------------------------------------------------------------- data */
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  async function load(level, parent) {
    const r = S.ctx.range;
    const ck = [level, parent || "", r.from, r.to, S.show].join("|");
    if (S.data[ck]) return S.data[ck];
    const d = await S.ctx.api(`/api/manager?${qs({ from: r.from, to: r.to, level, parent, show: S.show })}`);
    S.data[ck] = d;
    return d;
  }
  async function loadBreakdown(level, ids) {
    if (!S.by) return null;
    const r = S.ctx.range;
    return S.ctx.api(`/api/manager/breakdown?${qs({ from: r.from, to: r.to, level, by: S.by, ids: ids.join(",") })}`);
  }
  const forget = () => { S.data = {}; S.kids = {}; S.bd = null; };

  /* ---------------------------------------------------------------- render */
  async function render(el, ctx) {
    S.el = el; S.ctx = ctx;
    if (!el.dataset.amBuilt) { K.skeleton && K.skeleton(el, "dashboard"); }
    let d;
    try {
      [d, S.prio] = await Promise.all([load(S.level), ctx.api("/api/actions").catch(() => null)]);
    } catch (e) {
      el.replaceChildren(); K.emptyState(el, { art: "chart", title: "Ads could not load", hint: e.message, action: { label: "Try again", onClick: () => { forget(); render(el, ctx); } } });
      return;
    }
    el.dataset.amBuilt = "1";
    el.classList.add("am");
    el.replaceChildren(head(d), priorities(d), bulkBar(d), tableBox(d));
    draw(d);
  }

  function head(d) {
    const tabs = h("div", { class: "am-tabs", role: "tablist", "aria-label": "Level" }, LEVELS.map(([lv, label]) =>
      h("button", { type: "button", role: "tab", class: "am-tab", "aria-selected": String(S.level === lv),
        onclick: () => { if (S.level === lv) return; S.level = lv; S.open.clear(); S.sel.clear(); render(S.el, S.ctx); } }, label)));
    const q = h("input", { class: "field sm am-q", type: "search", placeholder: "Search by name or id", value: S.q, "aria-label": "Search ads" });
    let t0 = 0;
    q.addEventListener("input", () => { clearTimeout(t0); t0 = setTimeout(() => { S.q = q.value.trim().toLowerCase(); draw(d); }, 80); });
    const show = h("select", { class: "field sm", "aria-label": "Which rows" },
      h("option", { value: "delivery", selected: S.show === "delivery" || null }, "Had delivery or on"),
      h("option", { value: "all", selected: S.show === "all" || null }, "All, including off"));
    show.addEventListener("change", () => { S.show = show.value; forget(); render(S.el, S.ctx); });
    const by = h("select", { class: "field sm", "aria-label": "Breakdown" },
      h("option", { value: "" }, "Breakdown: none"),
      Object.entries(d.breakdowns || {}).map(([k, l]) => h("option", { value: k, selected: S.by === k || null }, "By " + l.toLowerCase())));
    by.addEventListener("change", () => { S.by = by.value; S.bd = null; draw(d); });
    return h("div", { class: "am-head" }, tabs, h("div", { class: "am-tools" }, q, show, by, modeSwitch(d)));
  }

  function modeSwitch(d) {
    const box = h("span", { class: "am-mode" });
    const seg = K.seg ? null : null;
    const opts = [["read", "Read only", "Nothing reaches Meta: every click is recorded as what would change."],
      ["draft", "Draft", "Changes are staged in Meta's draft (new ads stay paused) and never published. Pause and Turn on need Publish."],
      ["publish", "Publish", "Changes go live in Meta, each one only on your click, and are read back."]];
    const g = h("div", { class: "am-seg", role: "radiogroup", "aria-label": "What a click may do in Meta" }, opts.map(([m, label, why]) => {
      const b = h("button", { type: "button", role: "radio", "aria-checked": String(d.mode === m), class: ["am-segb", d.mode === m && "on", m === "publish" && "pub"],
        onclick: async () => {
          if (d.mode === m) return;
          if (m === "publish" && !window.confirm("Publish: clicks change your live Meta ads (each one only when you click). Switch?")) return;
          try { await S.ctx.api("/api/manager/mode", { method: "POST", body: { mode: m } }); toast(`${label}: ${why}`, "ok", { ms: 5000 }); forget(); render(S.el, S.ctx); }
          catch (e) { toast(e.message, "err"); }
        } }, label);
      K.tip(b, { title: label, body: why });
      return b;
    }));
    box.append(g);
    void seg;
    return box;
  }

  function priorities(d) {
    const items = ((S.prio && S.prio.items) || []).filter((x) => x.status === "waiting");
    if (!items.length) return h("span", { hidden: true });
    return h("section", { class: "am-prio", "aria-label": "The agent's priorities" },
      h("div", { class: "am-prio-h" }, h("b", null, "Agent's priorities"), h("span", { class: "am-n" }, String(items.length))),
      items.map((x) => {
        const label = h("span", { class: "am-prio-t" }, x.title || x.action);
        K.tip(label, { title: x.title, body: [x.why, x.undo ? "Undo: " + x.undo : null, x.confidence ? `Confidence: ${x.confidence}` : null].filter(Boolean).join("\n\n") });
        return h("div", { class: "am-prio-r" }, label,
          h("span", { class: "am-acts" },
            h("button", { type: "button", class: "btn primary sm", onclick: () => decideProposal(x, "approved") }, "Accept"),
            h("button", { type: "button", class: "btn line sm", onclick: () => rejectBox({ title: x.title, onSave: (kind, note) => decideProposal(x, "rejected", reasonText(kind, note)) }) }, "Reject")));
      }));
  }
  async function decideProposal(x, decision, why = "") {
    try {
      const r = await S.ctx.api("/api/actions/decide", { method: "POST", body: { ticket_id: x.ticket_id, decision, why } });
      toast(decision === "approved" ? (r.message || "Accepted.") : "Rejected. Your reason is saved for the agent.", "ok", { ms: 5000 });
      render(S.el, S.ctx);
    } catch (e) { toast(e.message, "err"); }
  }
  const reasonText = (kind, note) => (REASONS.find(([k]) => k === kind) || [, "Something else"])[1] + (note ? `: ${note}` : "");

  function bulkBar(d) {
    S.bar = h("div", { class: "am-bulk", hidden: true, role: "region", "aria-label": "Change the ticked rows" });
    return S.bar;
  }
  function drawBulk(d) {
    const rows = [...S.sel.values()];
    S.bar.hidden = !rows.length;
    if (!rows.length) return;
    const can = (f) => rows.filter(f);
    const pausable = can((r) => r.status === "ACTIVE"), startable = can((r) => r.status === "PAUSED");
    const recs = can((r) => r.rec && r.rec.action), sets = can((r) => r.level === "adset" && r.status === "ACTIVE");
    const b = (label, list, fn) => (list.length ? h("button", { type: "button", class: "btn line sm", onclick: fn }, `${label} (${list.length})`) : null);
    S.bar.replaceChildren(...[
      h("b", null, `${rows.length} ticked`),
      b("Pause", pausable, () => applyMany(pausable.map((r) => ({ r, action: "pause" })), "pause")),
      b("Turn on", startable, () => applyMany(startable.map((r) => ({ r, action: "restart" })), "turn on")),
      b("Accept recommendations", recs, () => applyMany(recs.map((r) => ({ r, action: r.rec.action, value: r.rec.value })), "accept the recommendation for")),
      b("Remove placements", sets, () => placementsFor(sets)),
      h("button", { type: "button", class: "btn text sm", onclick: () => { S.sel.clear(); draw(d); } }, "Clear")].filter(Boolean));
  }

  function tableBox() {
    S.tbl = h("div", { class: "am-tw" });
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
  const match = (r) => !S.q || String(r.name).toLowerCase().includes(S.q) || String(r.id) === S.q;

  async function draw(d) {
    const cols = COLS.filter((c) => !c.poas || d.poas);
    const th = (c) => {
      const b = h("button", { type: "button", class: ["am-sort", S.sort === c.k && "on"], onclick: () => { S.desc = S.sort === c.k ? !S.desc : true; S.sort = c.k; draw(d); } },
        c.label, S.sort === c.k ? (S.desc ? " ↓" : " ↑") : "");
      if (c.tip) K.tip(b, c.tip);
      return h("th", { class: "n", scope: "col" }, b);
    };
    const rows = sorted((d.rows || []).filter(match));
    const all = h("input", { type: "checkbox", "aria-label": "Tick every row", checked: rows.length && rows.every((r) => S.sel.has(key(r))) || null,
      onchange: (e) => { rows.forEach((r) => (e.target.checked ? S.sel.set(key(r), r) : S.sel.delete(key(r)))); draw(d); } });
    const thead = h("thead", null, h("tr", null, h("th", { class: "am-ck" }, all), h("th", { class: "am-sw", scope: "col" }, "On"),
      h("th", { class: "am-nm", scope: "col" }, h("button", { type: "button", class: ["am-sort", S.sort === "name" && "on"], onclick: () => { S.desc = S.sort === "name" ? !S.desc : false; S.sort = "name"; draw(d); } }, ONE[S.level][0].toUpperCase() + ONE[S.level].slice(1))),
      h("th", { class: "am-rc", scope: "col" }, "Recommended"), cols.map(th)));
    const body = h("tbody");
    // the account total, with its breakdown
    body.append(h("tr", { class: "am-tot" }, h("td"), h("td"), h("td", { class: "am-nm" }, h("b", null, `Total: ${fmt.num(rows.length)} ${ONE[S.level]}${rows.length === 1 ? "" : "s"}`),
      h("small", null, ` ${fmt.range(d.from, d.to)}`)), h("td"), cols.map((c) => h("td", { class: "n num" }, c.f(d.totals[c.k])))));
    const shown = rows.slice(0, S.limit);
    let bd = null;
    if (S.by) {
      try { bd = await bdFor(d.level, shown.map((r) => r.id)); } catch (e) { toast(e.message, "err"); }
      if (bd && bd.groups.account) for (const g of bd.groups.account) body.append(subRow(g, cols, 0, "account"));
    }
    for (const r of shown) for (const tr of rowEls(r, cols, 0, bd)) body.append(tr);
    S.tbl.replaceChildren(h("table", { class: "am-t" }, thead, body));
    if (S.by && bd) {
      const later = [];
      for (const k of S.open) if (S.kids[k]) later.push(k);
      void later;
    }
    S.foot.replaceChildren(...[
      rows.length > S.limit ? h("button", { type: "button", class: "btn text sm", onclick: () => { S.limit += 300; draw(d); } }, `Show ${Math.min(300, rows.length - S.limit)} more of ${fmt.num(rows.length)}`) : null,
      h("span", null, `${fmt.num((d.rows || []).length)} ${ONE[S.level]}s · read in ${d.ms} ms` + (bd && bd.note ? ` · ${bd.note}` : "")
        + (d.rec_basis ? ` · recommendations from the agent's rules on the ${d.rec_basis.window_days} days to ${fmt.date(d.rec_basis.to)} (break-even ROAS ${(+d.rec_basis.breakeven_roas).toFixed(2)})` : ""))].filter(Boolean));
    drawBulk(d);
  }
  async function bdFor(level, ids) {
    const ck = [level, S.by, S.ctx.range.from, S.ctx.range.to, ids.join(",")].join("|");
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
    const tw = kidLv && r.children ? h("button", { type: "button", class: ["am-tw", open && "open"], "aria-expanded": String(open),
      "aria-label": (open ? "Hide " : "Show ") + (kidLv === "ad" ? "ads" : "ad sets"), onclick: () => toggleOpen(r) }, html(CHEV))
      : h("span", { class: "am-tw none", "aria-hidden": "true" });
    const ck = h("input", { type: "checkbox", "aria-label": "Tick " + r.name, checked: S.sel.has(k) || null,
      onchange: (e) => { e.target.checked ? S.sel.set(k, r) : S.sel.delete(k); drawBulk(S.cur()); } });
    const on = String(r.status || "").toUpperCase() === "ACTIVE";
    const sw = r.status && ["ACTIVE", "PAUSED"].includes(String(r.status).toUpperCase())
      ? h("button", { type: "button", role: "switch", class: ["am-switch", on && "on"], "aria-checked": String(on), "aria-label": (on ? "Pause " : "Turn on ") + r.name,
          onclick: () => confirmOne(r, on ? "pause" : "restart") }, h("i"))
      : h("span", { class: "am-dim" }, r.effective === "UNKNOWN" ? "new" : "—");
    const eff = r.effective && r.effective !== r.status ? h("small", { class: "am-eff" }, String(r.effective).toLowerCase().replace(/_/g, " ")) : null;
    const name = h("td", { class: "am-nm" }, ...guides(depth, rails, last), h("span", { class: "am-ind", style: { "--d": depth } }, tw,
      h("span", { class: "am-nmw" }, h("b", { title: r.name }, r.name),
        h("small", null, ...[depth ? h("span", { class: "am-lv" }, LVNAME[r.level]) : null,
          (r.level === "campaign" || r.level === "adset") && r.budget ? `${money(r.budget)} a day` : null,
          kidLv && r.children ? `${r.children_live || 0} of ${r.children} on` : null, eff].filter(Boolean).flatMap((x, n) => (n ? [" · ", x] : [x]))))));
    const tr = h("tr", { class: ["am-r", "lv-" + r.level, depth && "kid", depth && "d" + depth, open && S.kids[k] && "open", last && "last"], dataset: { k } },
      h("td", { class: "am-ck" }, ck), h("td", { class: "am-sw" }, sw), name, h("td", { class: "am-rc" }, recCell(r)),
      cols.map((c) => h("td", { class: ["n", "num", c.k === "roas" && roasCls(r.roas), c.k === "poas" && (ok(r.poas) ? (+r.poas >= 1 ? "up" : "dn") : null)] }, c.f(r[c.k]))));
    const out = [tr];
    if (bd && bd.groups[r.id]) for (const g of bd.groups[r.id]) out.push(subRow(g, cols, depth + 1, r.id));
    if (open && S.kids[k]) { const ks = sorted(S.kids[k].rows || []), sub = depth ? [...rails, !last] : [];
      ks.forEach((c, i) => out.push(...rowEls(c, cols, depth + 1, S.kids[k].bd, sub, i === ks.length - 1))); }
    return out;
  }
  function roasCls(v) {
    const be = S.cur() && S.cur().breakeven_roas;
    return ok(v) && be ? (+v >= be ? "up" : "dn") : null;
  }
  function subRow(g, cols, depth) {
    return h("tr", { class: "am-sub" }, h("td"), h("td"), h("td", { class: "am-nm" }, h("span", { class: "am-ind", style: { "--d": depth } }, h("span", { class: "am-tw none" }), h("span", { class: "am-bk" }, g.key))),
      h("td"), cols.map((c) => h("td", { class: "n num" }, c.f(g[c.k]))));
  }
  async function toggleOpen(r) {
    const k = key(r);
    if (S.open.has(k)) { S.open.delete(k); return draw(S.cur()); }
    S.open.add(k);
    if (!S.kids[k]) {
      try {
        const kd = await load(CHILD[r.level], r.id);
        S.kids[k] = { rows: kd.rows, bd: S.by ? await loadBreakdown(CHILD[r.level], kd.rows.map((x) => x.id)).catch(() => null) : null };
      } catch (e) { S.open.delete(k); toast(e.message, "err"); }
    }
    draw(S.cur());
  }
  S.cur = () => S.data[[S.level, "", S.ctx.range.from, S.ctx.range.to, S.show].join("|")];

  /* ---------------------------------------------------------------- recommendations */
  function recCell(r) {
    const rec = r.rec;
    if (!rec) return h("span", { class: "am-dim" }, "—");
    const chip = h("span", { class: ["am-rec", rec.tone], tabindex: "0" }, rec.label);
    K.tip(chip, { title: rec.label, body: [rec.means, rec.why ? "Why: " + rec.why : null,
      rec.action === "budget" && rec.value ? `New daily budget: ${money(rec.value)}.` : null,
      rec.days_overdue ? `Due ${rec.days_overdue} day${rec.days_overdue === 1 ? "" : "s"} ago.` : null].filter(Boolean).join("\n\n") });
    return h("span", { class: "am-recw" }, chip,
      rec.action ? h("button", { type: "button", class: "btn icon sm am-yes", "aria-label": `Accept: ${rec.label} ${r.name}`, title: "Accept", onclick: () => acceptRec(r) }, "✓") : null,
      h("button", { type: "button", class: "btn icon sm am-no", "aria-label": `Reject: ${rec.label} ${r.name}`, title: "Reject and say why", onclick: () => rejectRec(r) }, "✕"));
  }
  function acceptRec(r) {
    const rec = r.rec;
    confirmMany([{ r, action: rec.action, value: rec.value }], `${rec.label}: ${r.name}`, rec.means);
  }
  function rejectRec(r) {
    rejectBox({ title: `${r.rec.label}: ${r.name}`, onSave: async (kind, note) => {
      await S.ctx.api("/api/manager/reject", { method: "POST", body: { level: r.level, id: r.id, name: r.name, verdict: r.rec.verdict, label: r.rec.label, kind, note } });
      toast("Saved for the agent. This recommendation stays hidden for 14 days.", "ok", { ms: 5000 });
      delete r.rec;
      draw(S.cur());
    } });
  }
  function rejectBox({ title, onSave }) {
    const radios = REASONS.map(([k, label], i) => h("label", { class: "am-rr" }, h("input", { type: "radio", name: "am-why", value: k, checked: i === 0 || null }), h("span", null, label)));
    const note = h("textarea", { class: "field", rows: "3", placeholder: "In your words, e.g. Men 25-34 buy gifts in December, keep them for now", "aria-label": "In your words" });
    window.UI.modal({
      title: "Why not?",
      body: (b) => b.append(h("p", { class: "am-m-name" }, title),
        h("p", { class: "am-m-note" }, "The agent keeps your reason in its memory and reads it before suggesting something like this again."),
        h("div", { class: "am-rrs", role: "radiogroup", "aria-label": "Main reason" }, radios), note),
      actions: [{ label: "Cancel", kind: "line" }, { label: "Save reason", kind: "primary", onClick: async () => {
        const kind = (radios.map((x) => x.querySelector("input")).find((x) => x.checked) || {}).value || "other";
        try { await onSave(kind, note.value.trim()); return true; } catch (e) { toast(e.message, "err"); return false; }
      } }],
    });
  }

  /* ---------------------------------------------------------------- changes */
  const VERB = { pause: "Pause", restart: "Turn on", budget: "Change budget", placements: "Remove placements", launch: "Launch a copy" };
  function modeLine() {
    const m = (S.cur() || {}).mode;
    return m === "read" ? "Read only: this is recorded as what would change. Nothing reaches Meta."
      : m === "draft" ? "Draft: Claude stages it in Meta's draft through your Meta connection. Nothing is published."
        : "Publish: Claude makes this change in your live Meta ads through your Meta connection and reads it back (about a minute each, one at a time).";
  }
  function confirmOne(r, action) { confirmMany([{ r, action }], `${VERB[action]}: ${r.name}`); }
  function confirmMany(items, title, extra) {
    window.UI.modal({
      title: items.length === 1 ? title : `${title} (${items.length})`,
      body: (b) => b.append(...[extra ? h("p", { class: "am-m-note" }, extra) : null,
        items.length > 1 ? h("ul", { class: "am-list" }, items.slice(0, 12).map((x) => h("li", null, `${VERB[x.action]}${x.value ? " to " + money(x.value) + " a day" : ""}: ${x.r.name}`)), items.length > 12 ? h("li", null, `and ${items.length - 12} more`) : null) : null,
        h("p", { class: ["am-m-safe", (S.cur() || {}).mode === "publish" && "live"] }, modeLine())].filter(Boolean)),
      actions: [{ label: "Cancel", kind: "line" }, { label: items.length === 1 ? (VERB[items[0].action] || "Apply") : `Apply ${items.length}`, kind: "primary", onClick: () => send(items) }],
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
    const boxes = PLACES.map(([id, label]) => h("label", { class: "am-rr" }, h("input", { type: "checkbox", value: id }), h("span", null, label)));
    window.UI.modal({
      title: `Remove placements from ${sets.length} ad set${sets.length === 1 ? "" : "s"}`,
      body: (b) => b.append(h("p", { class: "am-m-note" }, "Every other targeting setting stays as it is. Ad sets on Advantage+ placements switch to all placements minus these."),
        h("div", { class: "am-rrs two" }, boxes), h("p", { class: "am-m-safe" }, modeLine())),
      actions: [{ label: "Cancel", kind: "line" }, { label: "Remove placements", kind: "primary", onClick: () => {
        const ex = boxes.map((x) => x.querySelector("input")).filter((x) => x.checked).map((x) => x.value);
        if (!ex.length) { toast("Pick at least one placement.", "warn"); return false; }
        return send(sets.map((r) => ({ r, action: "placements", exclude: ex })));
      } }],
    });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "manager", label: "Ads Manager", icon: ICON, render, dates: true, keywords: "ads manager campaigns ad sets breakdown age gender placement format recommendations",
    about: "Every campaign, ad set and ad with Meta's columns for the dates you pick, breakdowns, and the agent's recommended action per row: accept it, or reject it and say why." });
})();
