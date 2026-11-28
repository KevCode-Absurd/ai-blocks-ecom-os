/* Today: the desk. A row of key numbers (profit after ads first and biggest), the daily chart, the decisions waiting
   for a yes (approve here, or skip with a reason), the campaign ledger with a 30-day profit strip per row, money the
   agent can move, and what the agent did lately. Reads /api/today, /api/profit, /api/impact, /api/actions, /api/agent
   and /api/log. The only write is a decision, through the same /api/actions/decide the Actions screen uses. */
(() => {
  "use strict";
  const { h, fmt, charts, info, icons, dates, hover, tip } = window.UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/></svg>';
  const ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  const qs = (r) => `from=${encodeURIComponent(r.from)}&to=${encodeURIComponent(r.to)}`;
  const sum = (a) => a.reduce((x, y) => x + (+y || 0), 0);
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const html = (s) => h("span", { html: s, style: { display: "contents" } });
  const KIND = { sync: "PULLED", daily_run: "RAN", run: "RAN", proposal: "PROPOSED", check: "CHECKED", approval: "APPROVED", rejection: "SKIPPED",
    executed: "DONE", outcome: "MEASURED", autonomy: "SET", rule: "RULE", cost_edit: "COST" };
  const SIDE = [[/pause/i, "PAUSE"], [/restart|resume/i, "RESTART"], [/budget|scale|raise/i, "BUDGET"], [/test/i, "TEST"],
    [/creative|refresh|duplicate|draft/i, "CREATIVE"], [/bid/i, "BID"], [/placement/i, "PLACEMENT"]];
  const side = (a) => { for (const [re, w] of SIDE) if (re.test(a.action || "")) return w; return String(a.action || "ACTION").split("_")[0].toUpperCase(); };

  /** "BL - TOF - Diwali Sale - Foundation campaign - 24/10" -> {name: "Diwali Sale - Foundation campaign", stage: "TOF"} */
  function parseName(full) {
    const parts = String(full || "").split(/\s+[-–—]\s+/);
    let stage = null;
    if (parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) { stage = parts[1].toUpperCase(); parts.splice(0, 2); }
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) parts.pop();
    return { name: parts.join(" - ") || full, stage };
  }
  function saleBands(series) {
    const out = [];
    for (const d of series) {
      if (!d.sale_day) continue;
      const last = out[out.length - 1];
      if (last && dates.add(last.to, 1) === d.date) last.to = d.date; else out.push({ from: d.date, to: d.date });
    }
    return out;
  }
  const when = (iso) => {
    const d = new Date(iso); if (isNaN(d)) return "";
    if (d.toDateString() === new Date().toDateString()) return d.toTimeString().slice(0, 5);
    return fmt.date(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`);
  };

  /* ------------------------------------------------------------------ key numbers */
  function keyNumbers(t) {
    const k = t.kpis, c = t.change || {}, S = t.series || [], be = t.breakeven_roas;
    const lab = S.map((d) => d.date);
    const profitDays = S.map((d) => (ok(d.gross_profit) && ok(d.spend) ? d.gross_profit - d.spend : null));
    const cell = ({ label, why, value, sub, change, good = "up", spark, cls, hero }) => {
      const dir = !Number.isFinite(change) || change === 0 || good === "none" ? "" : (change > 0) === (good === "up") ? "up" : "down";
      return h("article", { class: ["kpi", hero && "hero", cls] },
        h("span", { class: "kpi-l" }, label, why ? info(why) : null),
        h("b", { class: "kpi-v num" }, value),
        Number.isFinite(change) ? h("span", { class: ["delta", dir, change < 0 ? "fall" : "rise"], title: "vs the same number of days before", "aria-label": `${fmt.delta(change)} vs the days before` }, fmt.delta(change)) : h("span"),
        sub ? h("small", { class: "kpi-s" }, sub) : null,
        spark ? html(spark) : null);
    };
    const pa = k.profit_after_ads;
    return h("div", { class: "td-k" },
      cell({ hero: true, label: `Profit after ads · ${S.length} days`, why: "Gross profit (Meta's sales × what the store keeps per rupee, after product, shipping, fees and returns) minus ad spend.",
        value: fmt.inrFull(pa, { sign: true }), change: c.profit_after_ads, cls: pa < 0 ? "money-neg" : "money-pos",
        sub: `${fmt.inr(k.gross_profit)} gross profit · ${fmt.inr(k.spend)} spend`,
        spark: charts.spark(profitDays, { labels: lab, fmt: (v) => fmt.inr(v, { sign: true }), color: pa < 0 ? "var(--neg)" : "var(--pos)", w: 240, h: 40 }) }),
      cell({ label: "ROAS", why: `Meta-credited sales ÷ ad spend. Break-even ${fmt.roas(be, { exact: true })} is where ads stop costing you profit.`,
        value: fmt.roas(k.roas, { exact: true }), change: c.roas, cls: ok(be) && k.roas < be ? "money-neg" : null, sub: ok(be) ? `break-even ${fmt.roas(be, { exact: true })}` : null,
        spark: charts.spark(S.map((d) => d.roas), { labels: lab, fmt: (v) => fmt.roas(v, { exact: true }) }) }),
      cell({ label: "Cost per order", why: "Ad spend ÷ purchases Meta counted.", value: fmt.inr(k.cpa), change: c.cpa, good: "down",
        sub: ok(t.previous && t.previous.cpa) ? `was ${fmt.inr(t.previous.cpa)}` : null }),
      cell({ label: "Orders", why: "Purchases Meta credits to the ads.", value: fmt.num(k.purchases), change: c.purchases, sub: t.store ? `${fmt.num(t.store.orders)} in the store` : null }),
      cell({ label: "Ad spend", value: fmt.inr(k.spend), change: c.spend, good: "none",
        spark: charts.spark(S.map((d) => d.spend), { labels: lab, fmt: (v) => fmt.inr(v) }) }),
      cell({ label: "CPM", why: "Cost per 1,000 impressions. Lower is better.", value: fmt.inr(k.cpm), change: c.cpm, good: "down", sub: ok(k.cpc) ? `₹${k.cpc} a click` : null }),
      cell({ label: "Store return", why: "Every store sale ÷ ad spend (MER). Counts all orders, not only the ones Meta claims.", value: fmt.roas(t.store && t.store.mer),
        sub: t.store ? `${fmt.inr(t.store.revenue)} store sales` : null }));
  }

  /* ------------------------------------------------------------------ daily chart */
  function chartCard(t) {
    const S = t.series || [], be = t.breakeven_roas, bands = saleBands(S);
    const sale = S.filter((d) => d.sale_day), other = S.filter((d) => !d.sale_day);
    const r = (a) => { const sp = sum(a.map((d) => d.spend)); return sp ? sum(a.map((d) => d.revenue)) / sp : null; };
    const segBox = h("div"), chart = h("div"), chips = h("div", { class: "td-chips" });
    const card = h("section", { class: ["card", "td-chart"], "aria-label": "By day" },
      h("div", { class: "card-h" }, h("h2", null, "By day"), segBox, h("span", { class: "grow" }), chips), chart);
    if (sale.length && other.length) {
      const rs = r(sale), ro = r(other);
      chips.append(h("span", { class: ["pill", ok(be) && rs < be ? "neg" : "pos"], title: "ROAS on sale days" }, "Sale days ", fmt.roas(rs)),
        h("span", { class: ["pill", ok(be) && ro < be ? "neg" : "pos"], title: "ROAS on other days" }, "Other days ", fmt.roas(ro)));
    }
    const views = {
      profit() {
        charts.columns(chart, S.map((d) => ({ x: d.date, y: ok(d.gross_profit) && ok(d.spend) ? d.gross_profit - d.spend : null })),
          { name: "profit after ads", bands, bandLabel: "Sale day", height: 300, label: "Profit after ads by day" });
      },
      sales() {
        charts.line(chart, [
          { name: "Meta says sales", points: S.map((d) => ({ x: d.date, y: d.revenue })), color: "var(--c1)", area: true },
          { name: "Ad spend", points: S.map((d) => ({ x: d.date, y: d.spend })), color: "var(--c2)" },
          ...(ok(be) ? [{ name: `Break-even sales (${fmt.roas(be)} spend)`, kind: "target", points: S.map((d) => ({ x: d.date, y: d.spend * be })) }] : []),
        ], { yFmt: (v) => fmt.inr(v), bands, bandLabel: "Sale day", height: 300, label: "Meta sales, ad spend and the sales needed to break even, by day" });
      },
      roas() {
        charts.line(chart, [{ name: "ROAS", points: S.map((d) => ({ x: d.date, y: d.roas })), color: "var(--c1)", area: true }],
          { yFmt: (v) => fmt.roas(v), marks: ok(be) ? [{ y: be, label: `Break-even ${fmt.roas(be)}` }] : [], bands, bandLabel: "Sale day", legend: true, height: 300, label: "ROAS by day against break-even" });
      },
    };
    let cur = UI.store.get("aib-today-chart") || "profit";
    if (!views[cur]) cur = "profit";
    charts.segmented(segBox, [{ value: "profit", label: "Profit" }, { value: "sales", label: "Sales vs spend" }, { value: "roas", label: "ROAS" }], cur,
      (v) => { cur = v; UI.store.set("aib-today-chart", v); views[v](); }, { small: true, label: "Chart" });
    views[cur]();
    return card;
  }

  /* ------------------------------------------------------------------ waiting for you: order tickets */
  function waitCard(act, ctx) {
    const items = act ? act.items.filter((a) => a.status === "waiting") : [];
    const dry = !act || act.dry_run !== false;
    const list = h("div", { class: "tk-list" });
    const count = h("span", { class: "n num" }, String(items.length));
    const card = h("section", { class: ["card", "td-wait"], "aria-label": "Waiting for you" },
      h("div", { class: "card-h" }, h("h2", null, "Waiting for you", count), h("span", { class: "grow" }),
        h("a", { class: "lnk", href: "#actions" }, "All actions", html(ARROW))), list);
    const left = () => list.querySelectorAll(".tk:not(.done)").length;
    async function decide(a, decision, el) {
      let why = "";
      if (decision === "rejected") {
        why = await new Promise((res) => {
          const ta = h("textarea", { class: "field tk-why", rows: 3, placeholder: "Why skip it? The agent learns from this." });
          UI.modal({ title: "Skip this one", body: (b) => { b.append(h("p", { class: "muted" }, a.title || a.entity), ta); setTimeout(() => ta.focus()); },
            actions: [{ label: "Cancel", kind: "text", onClick: () => res(null) },
              { label: "Skip it", kind: "primary", onClick: () => { if (!ta.value.trim()) { UI.toast("Add a short reason.", "warn"); return false; } res(ta.value.trim()); } }] });
        });
        if (why === null) return;
      }
      el.classList.add("busy");
      try { await ctx.api("/api/actions/decide", { method: "POST", body: { ticket_id: a.ticket_id, decision, why } }); }
      catch (e) { el.classList.remove("busy"); UI.toast(e.message, "err"); return; }
      el.classList.remove("busy"); el.classList.add("done");
      el.querySelector(".tk-foot").replaceChildren(h("span", { class: "tk-note" },
        decision === "approved" ? (dry ? "Approved. Dry run is on, so nothing went to Meta." : "Approved. The agent makes the change.") : "Skipped. Your reason is logged."));
      el.querySelector(".chip").textContent = decision === "approved" ? "Approved" : "Skipped";
      count.textContent = String(left());
      UI.toast(decision === "approved" ? "Approved" + (dry ? ". Not live: dry run." : ".") : "Skipped. Your reason is logged.", "ok");
      if (ctx.refreshBadges) ctx.refreshBadges();
      if (UI.refreshTape) UI.refreshTape();
    }
    if (!items.length) list.append(h("p", { class: "tk-calm" }, html(icons.check), "Nothing needs a yes right now."));
    items.slice(0, 4).forEach((a) => {
      const money = ok(a.gp_at_stake) ? +a.gp_at_stake : ok(a.revenue_at_stake) ? +a.revenue_at_stake : null;
      const el = h("article", { class: "tk", tabindex: "0", dataset: { id: a.ticket_id } },
        h("div", { class: "tk-top" }, h("span", { class: "tk-id" }, "#" + String(a.ticket_id || "").replace(/^T-\d{4}-/, "")),
          h("span", { class: "tk-side" }, side(a)), a.confidence === "low" ? h("span", { class: "tk-low" }, "test first") : null,
          ok(a.days_overdue) && a.days_overdue > 0 ? h("span", { class: "tk-low" }, `${a.days_overdue}d overdue`) : null,
          h("span", { class: "chip" }, "Pending")),
        h("h3", { title: a.title }, a.title || a.entity || a.action),
        a.why ? h("p", { class: "tk-p", title: a.why }, a.why) : null,
        h("div", { class: "tk-foot" },
          money !== null ? h("span", { class: ["tk-m", money >= 0 ? "pos-t" : "neg-t"] }, fmt.inr(money, { sign: true }), h("small", null, "/mo at stake")) : h("span", { class: "tk-m muted" }, a.money || ""),
          h("button", { type: "button", class: "btn primary sm", onclick: () => decide(a, "approved", el) }, "Approve"),
          h("button", { type: "button", class: "btn line sm", onclick: () => decide(a, "rejected", el) }, "Skip")));
      el.addEventListener("keydown", (e) => {
        if (e.target !== el) return;
        if (e.key === "Enter" && !el.classList.contains("done")) { e.preventDefault(); decide(a, "approved", el); }
        else if ((e.key === "s" || e.key === "S") && !el.classList.contains("done")) { e.preventDefault(); decide(a, "rejected", el); }
        else if (e.key === "j" || e.key === "ArrowDown") { e.preventDefault(); const n = el.nextElementSibling; if (n && n.classList.contains("tk")) n.focus(); }
        else if (e.key === "k" || e.key === "ArrowUp") { e.preventDefault(); const n = el.previousElementSibling; if (n && n.classList.contains("tk")) n.focus(); }
      });
      list.append(el);
    });
    if (items.length > 4) list.append(h("a", { class: "lnk more", href: "#actions" }, `+${items.length - 4} more waiting`));
    if (items.length) card.append(h("p", { class: "tk-keys" }, "Click a ticket, then ", h("kbd", null, "J"), h("kbd", null, "K"), " move ", h("kbd", null, "↵"), " approve ", h("kbd", null, "S"), " skip"));
    return card;
  }

  /* ------------------------------------------------------------------ the campaign ledger */
  function ledger(p, t) {
    const be = t.breakeven_roas;
    const days = []; for (let d = t.from; d <= t.to; d = dates.add(d, 1)) days.push(d);
    const last = days.slice(-30);
    const camps = (p && p.campaigns ? p.campaigns : []).slice().sort((a, b) => b.spend - a.spend);
    const maxP = Math.max(1, ...camps.map((c) => Math.abs(c.profit_after_ads || 0)));
    const card = h("section", { class: ["card", "td-led"], "aria-label": "Campaigns" });
    card.append(h("div", { class: "card-h" }, h("h2", null, "Campaigns", h("span", { class: "n num" }, String(camps.length))),
      info("Every campaign that spent in these days, biggest spend first. The squares are its last 30 days: green made money after ads, red lost it, grey did not spend. Click a row for its detail."),
      h("span", { class: "grow" }), h("a", { class: "lnk", href: "#profit" }, "Profit screen", html(ARROW))));
    if (!camps.length) { card.append(h("p", { class: "muted" }, "No campaign spent in these days.")); return card; }
    const tb = h("tbody");
    const open = (c) => { location.hash = "#profit/" + encodeURIComponent(c.campaign_id); };
    for (const c of camps.slice(0, 12)) {
      const n = parseName(c.campaign), byDay = new Map((c.daily || []).map((x) => [x.date, x]));
      const mx = Math.max(1, ...(c.daily || []).map((x) => Math.abs(x.profit || 0)));
      const freq = c.reach ? c.impressions / c.reach : null;
      const pf = c.profit_after_ads || 0, w = Math.abs(pf) / maxP;
      const strip = h("span", { class: "strip", role: "img", "aria-label": `Last ${last.length} days: ${last.filter((d) => byDay.get(d) && byDay.get(d).profit > 0).length} profit days` },
        last.map((d) => {
          const x = byDay.get(d);
          if (!x || !(x.spend > 0)) return h("i", { class: "off", dataset: { d } });
          return h("i", { class: x.profit >= 0 ? "p" : "l", style: { opacity: (0.32 + 0.68 * Math.min(1, Math.abs(x.profit) / mx)).toFixed(2) }, dataset: { d, pf: x.profit, sp: x.spend } });
        }));
      strip.addEventListener("pointermove", (e) => {
        const i = e.target.closest("i"); if (!i) return;
        tip.show(tip.rows(fmt.date(i.dataset.d), i.dataset.sp ? [{ value: fmt.inr(+i.dataset.pf, { sign: true }), name: "profit after ads", color: +i.dataset.pf >= 0 ? "var(--pos)" : "var(--neg)" },
          { value: fmt.inr(+i.dataset.sp), name: "spend", color: "var(--line-2)" }] : [{ value: "no spend", color: "var(--line-2)" }]), e.clientX, e.clientY);
      });
      strip.addEventListener("pointerleave", () => tip.hide());
      tb.append(h("tr", { tabindex: "0", onclick: () => open(c), onkeydown: (e) => { if (e.key === "Enter") open(c); } },
        h("td", { class: "nm" }, h("span", { class: "nm-w" }, h("span", { class: ["live-d", c.live && "on"], title: c.live ? "Spent on the last day" : "Not spending now" }),
          h("b", { title: c.campaign }, n.name), n.stage ? h("small", null, n.stage) : null)),
        h("td", { class: "n" }, fmt.inr(c.spend)),
        h("td", { class: "n" }, fmt.num(c.purchases)),
        h("td", { class: "n" }, fmt.inr(c.cpa)),
        h("td", { class: ["n", ok(be) && c.roas < be ? "neg-t" : null] }, fmt.roas(c.roas, { exact: true })),
        h("td", { class: "n pf" }, h("span", { class: "pf-w" }, h("span", { class: "pfb", "aria-hidden": "true" }, h("i", { class: pf >= 0 ? "p" : "l", style: { width: (w * 100).toFixed(1) + "%" } })),
          h("b", { class: pf >= 0 ? "pos-t" : "neg-t" }, fmt.inr(pf, { sign: true })))),
        h("td", { class: "n" }, ok(freq) ? freq.toFixed(1) : "—"),
        h("td", { class: "st" }, strip)));
    }
    const T = p.totals || {};
    card.append(h("div", { class: "tw" }, h("table", { class: "led" },
      h("thead", null, h("tr", null, h("th", null, "Campaign"), h("th", { class: "n" }, "Spend"), h("th", { class: "n" }, "Orders"), h("th", { class: "n" }, "CPA"),
        h("th", { class: "n" }, "ROAS"), h("th", { class: "n" }, "Profit after ads"), h("th", { class: "n", title: "Impressions ÷ reach" }, "Freq"), h("th", null, `Last ${last.length} days`))),
      tb,
      h("tfoot", null, h("tr", null, h("td", null, camps.length > 12 ? `Total · ${camps.length} campaigns` : "Total"), h("td", { class: "n" }, fmt.inr(T.spend)), h("td", { class: "n" }, fmt.num(T.purchases)),
        h("td", { class: "n" }, fmt.inr(T.purchases ? T.spend / T.purchases : null)), h("td", { class: "n" }, fmt.roas(T.roas, { exact: true })),
        h("td", { class: ["n", (T.profit_after_ads || 0) < 0 ? "neg-t" : "pos-t"] }, fmt.inr(T.profit_after_ads, { sign: true })),
        h("td", { class: "n" }, T.reach ? (T.impressions / T.reach).toFixed(1) : "—"), h("td"))))));
    return card;
  }

  /* ------------------------------------------------------------------ money on the table (compact) */
  function tableCard(imp) {
    const H = imp.headline || {}, total = +H.total_per_month || 0;
    const levers = (imp.levers || []).filter((l) => l.kind !== "learn" && (+l.per_month || 0) > 0).sort((a, b) => b.per_month - a.per_month).slice(0, 4);
    const top = Math.max(1, ...levers.map((l) => +l.per_month || 0));
    const card = h("section", { class: ["card", "td-tab"], "aria-label": "Money on the table" },
      h("div", { class: "card-h" }, h("h2", null, "Money on the table"),
        info("What the agent's rules would save or add each month, from the last 30 days and a 12-month replay. Nothing moves without your yes.")),
      h("div", { class: "tab-v" }, h("b", { class: ["num", total > 0 ? "pos-t" : null] }, fmt.inr(total)), h("small", null, "/mo")),
      h("div", { class: "tab-s" }, h("span", null, "Save ", h("b", { class: "num" }, fmt.inr(H.save_per_month || 0))), h("span", null, "Grow ", h("b", { class: "num" }, fmt.inr(H.grow_per_month || 0)))));
    const ul = h("ul", { class: "tab-l" });
    for (const l of levers) {
      const li = h("li", null, h("a", { href: l.go || "#actions" }, h("span", null, l.label), h("b", { class: "num" }, fmt.inr(l.per_month))),
        h("i", { style: { width: ((+l.per_month / top) * 100).toFixed(1) + "%" } }));
      if (l.detail) hover(li, () => tip.text(l.label, l.detail));
      ul.append(li);
    }
    if (!levers.length) ul.append(h("li", { class: "muted" }, "Nothing to fix right now."));
    card.append(ul);
    return card;
  }

  /* ------------------------------------------------------------------ the agent: status and recent moves */
  function agentCard(ag, log, act, p) {
    const online = !!(ag && ag.ready), dry = !act || act.dry_run !== false;
    const live = p && p.campaigns ? p.campaigns.filter((c) => c.live).length : null;
    const items = (log && log.items ? log.items : []).slice(0, 7);
    return h("section", { class: ["card", "td-agent"], "aria-label": "The agent" },
      h("div", { class: "card-h" }, h("h2", null, "Agent"), h("span", { class: "grow" }),
        h("span", { class: ["ag-st", online && "on"] }, h("i"), online ? (ag.running ? "Working" : "Online") : "Off")),
      h("dl", { class: "ag-kv" },
        h("div", null, h("dt", null, "Mode"), h("dd", null, dry ? "Dry run" : "Live")),
        h("div", null, h("dt", null, "Watching"), h("dd", { class: "num" }, live !== null ? `${live} live` : "—")),
        h("div", null, h("dt", null, "Next check"), h("dd", { class: "num" }, ag && ag.next_timer ? when(ag.next_timer) : "—")),
        h("div", null, h("dt", null, "AI today"), h("dd", { class: "num" }, ag ? `${ag.ai_today || 0} of ${ag.max_ai || 0}` : "—"))),
      h("h3", { class: "ag-h" }, "Recent moves"),
      h("ol", { class: "moves" }, items.length ? items.map((x) => h("li", null, h("time", { class: "num" }, when(x.at)),
        h("span", null, h("b", null, KIND[x.kind] || String(x.kind || "").toUpperCase()), " ", String(x.title || "").replace(/\s+/g, " ")))) :
        h("li", { class: "muted" }, "Nothing yet.")),
      h("a", { class: "lnk", href: "#log" }, "Full log", html(ARROW)));
  }

  /* ------------------------------------------------------------------ render */
  async function render(el, ctx) {
    UI.skeleton(el, ["tile", "big", "big"]);
    const r = ctx.range;
    const [t, p, imp, act, ag, log] = await Promise.all([
      ctx.api(`/api/today?${qs(r)}`),
      ctx.api(`/api/profit?${qs(r)}`).catch(() => null),
      (ctx.impact ? ctx.impact() : ctx.api("/api/impact")).catch(() => null),
      ctx.api("/api/actions").catch(() => null),
      ctx.api("/api/agent").catch(() => null),
      ctx.api("/api/log?limit=12").catch(() => null),
    ]);
    el.replaceChildren();
    if (!t || !t.series || !t.series.length) {
      UI.empty(el, { title: "No ad days in this range", hint: `Meta data runs ${fmt.range(ctx.brand.data_from, ctx.brand.data_to)}. Pick the last 30 days.`,
        action: { label: "Show last 30 days", onClick: () => { UI.store.set("aib-range", "30d"); location.reload(); } } });
      return;
    }
    const alerts = t.alerts || [];
    el.append(h("div", { class: "td" },
      keyNumbers(t),
      alerts.length ? h("div", { class: "td-alerts", role: "status" }, alerts.map((a) => h("span", { class: "td-al" }, html(icons.warn), a.text))) : null,
      chartCard(t),
      waitCard(act, ctx),
      ledger(p, t),
      h("div", { class: "td-side" }, imp && imp.headline ? tableCard(imp) : null, agentCard(ag, log, act, p))));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "today", label: "Today", icon: ICON, render, dates: true, keywords: "home overview" });
})();
