/* Input costs: what the brand's product cost follows (gold, silver, cotton, milk, crude-linked packaging...) and how much
   of gross profit it moves. Linear direction (28 Nov), on the kit (kit.js):
   1. Metric header: each input's price now (30-day ▲▼, a year's sparkline), what input prices did to profit after ads in
      30 days, break-even ROAS now (▲▼ vs 30 days ago), gross profit per 1% rise; the media buyer's signal as the status.
   2. Price trend (line + 28-point rolling average; 60 days or a year; one input at a time).
   3. Sensitivity: a month of gross profit per −10..+10% price move (diverging bars), hedged when a hedge exists.
   4. Daily profit swing vs the 28-day average (columns, 7-day average, ±1 sd band) and the 30-day split (waterfall).
   5. Break-even then / now / set vs ROAS (vertical bars); campaigns near the line in a drawer.
   6. Exposure: need for the next 30 / 60 / 90 days, hedged vs open (stacked).
   7. Trends table (30 / 90 / 365 days with ▲▼), hedged vs unhedged (when a hedge exists), record a hedge, ways to hedge.
   Explanations sit behind (i) and hovers. Reads GET /api/inputs. Writes POST /api/inputs/hedge. Prefix ic-. */
(() => {
  "use strict";
  const UI = window.UI;
  const { h, fmt } = UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 18 9 12l4 3 7-9"/><path d="M15 6h5v5"/><path d="M4 21h16"/></svg>';
  const MINUS = "−";
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const money = (v) => fmt.inr(v, { sign: true });
  const qty = (v, u) => (ok(v) ? `${(+v).toLocaleString("en-IN", { maximumFractionDigits: +v < 10 ? 2 : 1 })} ${u}` : "—");
  const price = (v) => (ok(v) ? fmt.inrFull(v) : "—");
  const SIGNAL = { scale: ["Room to scale", "good"], hold: ["Hold", "neutral"], tighten: ["Tighten", "bad"], steady: ["No change", "neutral"], none: ["Not enough data", "neutral"] };
  const st = { mat: null, range: "60", sens: null, exp: null };   // the person's picks, kept while they move between screens

  /** a number with its "why" on hover or focus */
  function n(text, why) {
    const el = h("span", { class: ["ic-n", "num"], tabindex: why ? "0" : null }, text);
    if (why) K.tip(el, why);
    return el;
  }
  function rolling(pts, w) {
    return pts.map((p, i) => { const win = pts.slice(Math.max(0, i - w + 1), i + 1); return { x: p.x, y: win.reduce((a, q) => a + q.y, 0) / win.length }; });
  }
  const matSeg = (d, key, onChange) => (d.materials.length > 1 ? K.seg(d.materials.map((m) => ({ value: m.key, label: m.name })), key, onChange, { small: true, label: "Input" }).el : null);

  function render(el, ctx) {
    el.classList.add("ic");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/inputs").then((d) => draw(el, d, ctx),
      (e) => { el.replaceChildren(); K.emptyState(el, { art: "chart", title: "Could not read input costs", action: { label: "Try again", onClick: () => render(el, ctx) } }); console.warn(e); });
  }

  /* ------------------------------------------------------------ 1. the metric header */
  function header(d, toForm) {
    const s = d.signal || {}, last = d.swing.days.slice(-30);
    const part = last.reduce((a, r) => a + (+r.input_price || 0), 0);
    const per1 = d.trends.reduce((a, t) => a + (+t.gp_per_1pct || 0), 0);
    const [label, verdict] = SIGNAL[s.state] || [s.state || "—", "neutral"];
    const mats = d.trends.slice(0, 2).map((t) => {
      const c = t.changes["30"];
      return { id: `ic-${t.key}`, label: `${t.name} / ${t.unit}`, value: fmt.inr(t.price_now), delta: c ? c.pct : null, good: "down",
        sub: c ? `${money(c.gp_effect_month)} GP/mo` : t.price_day ? fmt.date(t.price_day) : null,
        spark: t.spark.map((p) => p.y), labels: t.spark.map((p) => p.x), sparkFmt: price,
        help: `${t.why.price_now} ${c ? "Under it: what the 30-day move does to a month of gross profit." : ""}` };
    });
    return K.takeaway({
      verdict, status: label,
      say: s.text || "",
      notes: d.notes || [],
      numbers: [
        ...mats,
        { id: "ic-part", label: "From input prices", value: money(part), sub: `${last.length} days, profit after ads`,
          spark: last.map((r) => r.input_price), labels: last.map((r) => r.date), sparkFmt: money,
          help: "The part of the change in profit after ads (against each day's 28-day average) that came from input prices, added up over 30 days." },
        { id: "ic-be", label: K.word("be"), value: fmt.roas(s.breakeven_now, { exact: true }),
          delta: ok(s.breakeven_now) && ok(s.breakeven_then) && s.breakeven_then ? s.breakeven_now / s.breakeven_then - 1 : null, good: "down",
          sub: ok(s.breakeven_base) ? `ROAS · set ${fmt.roas(s.breakeven_base, { exact: true })}` : "ROAS", help: (s.why || {}).breakeven_now },
        { id: "ic-per1", label: "Per 1% rise", value: money(per1), sub: "GP per month", help: "What a 1% rise in every input price does to a month of gross profit at the last 30 days' volume, selling prices unchanged." },
      ].slice(0, 5),
      action: { label: "Record a hedge", onClick: toForm },
      more: { title: "How input costs are worked out", body: (b) => b.append(
        h("section", { class: "dr-sec" }, h("h3", null, "The daily swing"), h("p", null, d.swing.method)),
        h("section", { class: "dr-sec" }, h("h3", null, "The media buyer's signal"), h("p", null, s.text || "—"), h("p", { class: "muted" }, (s.why || {}).rule || "")),
        d.disclaimer ? h("section", { class: "dr-sec" }, h("h3", null, "Hedging"), h("p", null, d.disclaimer)) : null) },
    });
  }

  /* ------------------------------------------------------------ 2. price trend */
  function priceCard(d) {
    const box = h("div");
    const card = K.card({ id: "price", title: "Price trend", span: 8, hero: true, body: box, sub: " ",
      help: "The input's price per unit and its rolling average (7 days on the 60-day view, 4 points on the year view). A rise costs gross profit; a fall adds to it." });
    const draw = () => {
      const t = d.trends.find((x) => x.key === st.mat) || d.trends[0];
      if (!t) { K.emptyState(box, { art: "chart", title: "No prices yet" }); return; }
      const pts = st.range === "365" ? t.spark.map((p) => ({ x: p.x, y: +p.y })).filter((p) => ok(p.y))
        : d.swing.days.map((r) => ({ x: r.date, y: r.prices ? r.prices[t.key] : null })).filter((p) => ok(p.y)).map((p) => ({ x: p.x, y: +p.y }));
      const w = st.range === "365" ? 4 : 7, avg = rolling(pts, w);
      const c = t.changes[st.range === "365" ? "365" : "90"] || t.changes["30"];
      const sub = card.querySelector(".k-sub"); if (sub) sub.textContent = c ? `${fmt.delta(c.pct)} vs ${price(c.then)} ${st.range === "365" ? "a year" : "90d"} ago` : "";
      UI.charts.line(box, [
        { name: `${t.name} per ${t.unit}`, color: "var(--c1)", points: pts },
        { name: `${w}-point average`, color: "var(--s4)", points: avg }],
      { yFmt: (v) => fmt.inr(v), height: 280, yMin: Math.min(...pts.map((p) => p.y)) * 0.98, label: `${t.name} price per ${t.unit}`, legend: true, dualAxis: false });
    };
    st.mat = st.mat || (d.trends[0] || {}).key;
    const tools = [matSeg(d, st.mat, (v) => { st.mat = v; draw(); }),
      K.seg([{ value: "60", label: "60d" }, { value: "365", label: "1y" }], st.range, (v) => { st.range = v; draw(); }, { small: true, label: "Range" }).el].filter(Boolean);
    card.querySelector(".card-h").append(...tools);
    draw();
    return card;
  }

  /* ------------------------------------------------------------ 3. sensitivity */
  const MOVES = ["-10", "-5", "-1", "+1", "+5", "+10"];
  function sensCard(d) {
    const box = h("div");
    const card = K.card({ id: "sens", title: "Gross profit per price move", span: 4, body: box, sub: "next 30 days",
      help: "What a move in the input price from today does to the next 30 days of gross profit, at the last 28 days' volume and today's selling prices. With a hedge, the covered quantity does not move." });
    st.sens = st.sens || (d.exposure[0] || {}).key;
    const draw = () => {
      const e = d.exposure.find((x) => x.key === st.sens) || d.exposure[0];
      if (!e) { K.emptyState(box, { art: "chart", title: "No exposure yet" }); return; }
      const w = e.windows[0], hedged = w.covered > 0;
      UI.charts.bars(box, MOVES.map((m) => ({ label: `${m.replace("-", MINUS)}%`, value: w.moves[m][hedged ? "hedged" : "unhedged"], title: hedged ? "with hedges" : "" })),
        { diverging: true, fmt: money, label: `Gross profit if the ${e.name} price moves, next 30 days`, labelCol: "Price move", valueCol: "Gross profit" });
    };
    const seg = matSeg(d, st.sens, (v) => { st.sens = v; draw(); });
    if (seg) card.querySelector(".card-h").append(seg);
    draw();
    return card;
  }

  /* ------------------------------------------------------------ 4. the daily swing and its split */
  function swingCard(d) {
    const box = h("div");
    const card = K.card({ id: "swing", title: "Daily profit swing", span: 8, body: box, sub: "vs 28-day average",
      help: "Each day's profit after ads (store gross profit minus Meta spend) against the average of the 28 days before it, with a 7-day average and its ±1 sd band. The Table has the day's parts." });
    K.charts.trend(box, d.swing.days.map((r) => ({ x: r.date, y: r.change })), { window: 7, yFmt: money, name: "Change vs 28-day avg", pl: true, height: 260, label: "Daily change in profit after ads" });
    return card;
  }
  function splitCard(d) {
    const box = h("div"), last = d.swing.days.slice(-30), tot = { change: 0, sales: 0, ad_spend: 0, input_price: 0 };
    for (const r of last) for (const k in tot) tot[k] += +r[k] || 0;
    const card = K.card({ id: "split", title: "Where the swing came from", span: 4, body: box, sub: `${last.length} days`,
      help: `${d.swing.method} Input prices only count inputs your booked costs follow (${d.swing.booked_inputs.join(", ") || "none"}).` });
    K.charts.waterfall(box, [
      { label: "Sales, mix", value: tot.sales }, { label: "Ad spend", value: tot.ad_spend }, { label: "Input prices", value: tot.input_price },
      { label: "Change", value: tot.change, total: true }], { fmt: money, height: 240, label: "The 30-day change in profit after ads, by part" });
    return card;
  }

  /* ------------------------------------------------------------ 5. break-even vs ROAS */
  function beCard(d) {
    const s = d.signal || {}, W = s.why || {}, box = h("div");
    const camps = (s.campaigns_between || []).length + (s.state === "hold" || s.state === "scale" ? (s.campaigns_above || []).length : 0);
    const card = K.card({ id: "be", title: `${K.word("be")} vs ${K.word("roas")}`, span: 6, body: box, sub: "proposal only",
      help: `${W.rule || ""} Bars: break-even ROAS at last month's and today's input prices, your set figure, and ROAS over the last 7 days and the 4 weeks before. Line: today's break-even.` });
    if (s.state === "none") { K.emptyState(box, { art: "chart", title: "Not enough data yet" }); return card; }
    K.charts.vbars(box, [
      { label: "b/e 30d ago", value: s.breakeven_then, tone: "muted" }, { label: "b/e now", value: s.breakeven_now }, ok(s.breakeven_base) ? { label: "Set b/e", value: s.breakeven_base, tone: "muted" } : null,
      s.hedged ? { label: "b/e hedged", value: s.hedged.breakeven_roas, tone: "muted" } : null,
      { label: "ROAS 7d", value: s.roas_7d, tone: ok(s.breakeven_now) && s.roas_7d < s.breakeven_now ? "neg" : "pos" }, { label: "ROAS prior 4w", value: s.roas_prior_28d, tone: "muted" }].filter(Boolean),
    { fmt: (v) => fmt.roas(v, { exact: true }), height: 220, mark: ok(s.breakeven_now) ? { value: s.breakeven_now, label: "b/e now" } : null, label: "Break-even ROAS and ROAS" });
    if (camps) {
      const list = (title, xs) => (xs && xs.length ? h("section", { class: "dr-sec" }, h("h3", null, title),
        h("ul", { class: "ic-camps" }, xs.map((c) => h("li", null, h("span", null, c.campaign), n(fmt.roas(c.roas, { exact: true }), `ROAS over the last 7 days on ${fmt.inr(c.spend_7d)} of spend.`))))) : null);
      card.querySelector(".card-h").append(K.details({ title: "Campaigns near the line", body: (b) => b.append(...[
        list("Between the old and new break-even", s.campaigns_between),
        list("Above the new break-even", s.state === "hold" || s.state === "scale" ? s.campaigns_above : null)].filter(Boolean)) }, `${camps} campaigns`));
    }
    return card;
  }

  /* ------------------------------------------------------------ 6. exposure */
  function exposureCard(d) {
    const box = h("div");
    const card = K.card({ id: "exposure", title: "Exposure", span: 6, body: box, sub: " ",
      help: "How much of the input the next 30, 60 and 90 days of sales need at the last 28 days' rate, split into what a recorded hedge covers and what is still open to the market price." });
    st.exp = st.exp || (d.exposure[0] || {}).key;
    const draw = () => {
      const e = d.exposure.find((x) => x.key === st.exp) || d.exposure[0];
      if (!e) { K.emptyState(box, { art: "chart", title: "No exposure yet" }); return; }
      const sub = card.querySelector(".k-sub");
      if (sub) sub.textContent = `${qty(e.per_day, e.qty_unit)}/day · 30d worth ${fmt.inr(e.windows[0].value)}`;
      K.charts.stacked(box, e.windows.map((w) => ({ label: `${w.days} days`, parts: { covered: w.covered, open: w.open } })),
        { keys: [{ key: "covered", name: "Hedged" }, { key: "open", name: "Open" }], fmt: (v) => qty(v, e.qty_unit), height: 200, labelCol: "Window", label: `${e.name} needed, hedged and open` });
    };
    const seg = matSeg(d, st.exp, (v) => { st.exp = v; draw(); });
    if (seg) card.querySelector(".card-h").append(seg);
    draw();
    return card;
  }

  /* ------------------------------------------------------------ 7. trends table */
  function trendsCard(d) {
    const ch = (t, k) => {
      const c = t.changes[k];
      if (!c) return h("td", { class: "n muted" }, "—");
      const cell = h("td", { class: "n" }, K.delta(c.pct, "down", { title: `vs ${k} days ago` }), h("small", null, money(c.gp_effect_month) + "/mo"));
      K.tip(cell, `${k} days ago: ${price(c.then)}. Now: ${price(t.price_now)}. ${t.why.gp_effect.replace(/N days/g, `${k} days`)}`);
      return cell;
    };
    const head = [["Input"], ["Price now", "Today's price per unit."], ["30 days", "Price change; under it, what that move does to a month of gross profit."], ["90 days"], ["1 year"],
      ["Share of COGS", "This input's cost as a share of all product cost in the last 30 days."], ["Used, 30d"], ["Per 1% rise", "A month of gross profit per 1% price rise."], ["Last year"]];
    const thead = h("tr", null, head.map(([c, why], i) => { const th = h("th", { scope: "col", class: i && i < 8 ? "n" : null }, c); if (why) K.tip(th, why); return th; }));
    const rows = d.trends.map((t) => h("tr", null,
      h("td", { class: "nm" }, h("b", null, t.name), h("small", null, `per ${t.unit}`, t.booked ? "" : " · not booked")),
      h("td", { class: "n" }, n(price(t.price_now), t.why.price_now), h("small", null, t.price_day ? fmt.date(t.price_day) : "")),
      ch(t, "30"), ch(t, "90"), ch(t, "365"),
      h("td", { class: "n" }, n(fmt.pct(t.share_of_cogs), t.why.share)),
      h("td", { class: "n" }, n(qty(t.qty_month, t.qty_unit), `Sold (not returned) in the last 30 days, worth ${fmt.inr(t.cost_month)} at each day's price.`)),
      h("td", { class: "n" }, n(money(t.gp_per_1pct), t.why.per_1pct)),
      h("td", null, t.spark.length > 1 ? h("span", { class: "ic-sp", html: UI.charts.spark(t.spark.map((p) => p.y), { w: 120, h: 28, labels: t.spark.map((p) => p.x), fmt: price, label: `${t.name} over a year` }) }) : null)));
    return K.card({ id: "trends", title: "Inputs", span: 12, sub: `${d.trends.length} tracked`,
      help: "Each input's price now and its change over 30, 90 and 365 days (▲ is a rise, which costs gross profit). Hover a change for the before and after prices.",
      body: h("div", { class: "ic-tw" }, h("table", { class: "led" }, h("thead", null, thead), h("tbody", null, rows))) });
  }

  /* ------------------------------------------------------------ 8. hedges */
  function hedgedCard(d) {
    const hv = d.hedged_vs_unhedged;
    if (!hv || !hv.has_hedge) return null;
    const box = h("div");
    const card = K.card({ id: "hedged", title: "Gross profit, hedged vs unhedged", span: 12, body: box, help: hv.why,
      sub: `60d: ${fmt.inr(hv.total_hedged)} vs ${fmt.inr(hv.total_unhedged)}` });
    UI.charts.line(box, [
      { name: "Unhedged (market cost)", color: "var(--s4)", points: hv.days.map((r) => ({ x: r.date, y: r.unhedged })) },
      { name: "Hedged", color: "var(--c1)", points: hv.days.map((r) => ({ x: r.date, y: r.hedged })) }],
    { yFmt: (v) => fmt.inr(v), height: 220, label: "Daily gross profit, hedged and unhedged", legend: true, dualAxis: false });
    box.append(h("ul", { class: "ic-hlist" }, hv.hedges.map((x) => h("li", null, h("b", null, x.name), h("span", null, `${qty(x.quantity, x.qty_unit)} at ${price(x.locked_rate)}`),
      h("span", { class: "num muted" }, `${fmt.date(x.start, { year: true })} to ${fmt.date(x.end, { year: true })}`), h("span", { class: "ic-st" }, x.status),
      n(money(x.gp_effect), `Gross profit from this hedge on the days in the data: covered quantity used ${qty(x.used, x.qty_unit)}, market price minus the locked rate.`)))));
    return card;
  }

  function hedgeForm(d, ctx, reload) {
    const mats = d.materials;
    const id = (k) => `ic-f-${k}`;
    const field = (k, label, el, hint) => h("label", { class: "ic-fl", for: id(k) }, h("span", null, label), el, hint ? h("small", { class: "muted" }, hint) : null);
    const inp = h("select", { id: id("input"), class: "field" }, mats.map((m) => h("option", { value: m.key }, m.name)));
    const kinds = { buy_ahead: "Bought ahead (stock)", supplier_contract: "Fixed-price supplier contract", metal_loan: "Gold loan or metal lease", futures: "Futures", options: "Options", other: "Other" };
    const kind = h("select", { id: id("kind"), class: "field" }, d.hedge_kinds.map((k) => h("option", { value: k }, kinds[k] || k)));
    const q = h("input", { id: id("q"), class: "field", type: "number", min: "0", step: "any", inputmode: "decimal" });
    const rate = h("input", { id: id("rate"), class: "field", type: "number", min: "0", step: "any", inputmode: "decimal" });
    const today = d.as_of;
    const start = h("input", { id: id("start"), class: "field", type: "date", value: today });
    const end = h("input", { id: id("end"), class: "field", type: "date", value: UI.dates.add(today, 90) });
    const note = h("input", { id: id("note"), class: "field", type: "text", maxlength: "300", placeholder: "Supplier, contract number, broker..." });
    const qLab = h("span"), rLab = h("span");
    const unit = () => {
      const m = mats.find((x) => x.key === inp.value) || mats[0];
      const t = d.trends.find((x) => x.key === m.key);
      qLab.textContent = `Quantity (${m.qty_unit})`;
      rLab.textContent = `Locked rate (₹ per ${m.unit})`;
      rate.placeholder = t && ok(t.price_now) ? `today ${Math.round(t.price_now)}` : "";
    };
    inp.addEventListener("change", unit);
    const save = h("button", { type: "button", class: "btn primary sm" }, "Record hedge");
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        const r = await ctx.api("/api/inputs/hedge", { method: "POST", body: { input: inp.value, kind: kind.value, quantity: q.value, locked_rate: rate.value,
          start: start.value, end: end.value, note: note.value.trim() } });
        UI.toast(`Hedge recorded in ${r.file}.${r.backup ? " The old file is kept as " + r.backup.split("/").pop() + "." : ""}`, "ok", { ms: 6000 });
        reload();
      } catch (e) { UI.toast(e.message, "err"); save.disabled = false; }
    });
    unit();
    return K.card({ id: "hedge", title: "Record a hedge", span: 6, cls: "ic-hf",
      help: "Write down a hedge you already have (a contract, stock bought ahead, a metal loan, futures). Nothing is bought or traded here. It is saved to inputs/hedges.yaml in the brand folder; the old file is kept as a .bak.",
      body: h("div", { class: "ic-form" },
        field("input", "Input", inp), field("kind", "Kind", kind),
        h("label", { class: "ic-fl", for: id("q") }, qLab, q), h("label", { class: "ic-fl", for: id("rate") }, rLab, rate),
        field("start", "From", start), field("end", "To", end),
        field("note", "Note", note, "optional"),
        h("div", { class: "ic-act" }, save)) });
  }

  function optionsCard(d, span = 6) {
    const rows = d.options.map((o) => {
      const row = h("li", { class: "ic-o", tabindex: "0" }, h("b", null, o.name), h("span", { class: "ic-oc" }, o.cost));
      K.tip(row, { title: o.name, body: h("dl", { class: "ic-dl" }, h("dt", null, "How"), h("dd", null, o.how), h("dt", null, "Covers"), h("dd", null, o.cover),
        h("dt", null, "Does not protect"), h("dd", null, o.not_protected), h("dt", null, "Risks"), h("dd", null, o.risks)) });
      return row;
    });
    const card = K.card({ id: "options", title: "Ways to hedge", span, sub: `${d.options.length} options`,
      help: `Common ways a brand fixes part of its input cost; hover one for how it works, what it covers, what it does not protect and the risks. ${d.disclaimer || ""}`,
      body: h("ul", { class: "ic-opl" }, rows) });
    card.querySelector(".card-h").append(K.details({ title: "Ways to hedge, explained", body: (b) => b.append(
      d.disclaimer ? h("p", { class: "muted" }, d.disclaimer) : null,
      ...d.options.map((o) => h("section", { class: "dr-sec" }, h("h3", null, o.name), h("p", null, o.how),
        h("dl", { class: "ic-dl" }, h("dt", null, "Cost"), h("dd", null, o.cost), h("dt", null, "Covers"), h("dd", null, o.cover),
          h("dt", null, "Does not protect"), h("dd", null, o.not_protected), h("dt", null, "Risks"), h("dd", null, o.risks))))) }, "Explained"));
    return card;
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    el.replaceChildren();
    if (!d.configured) {
      const box = h("div");
      K.emptyState(box, { art: "chart", title: "Set up your input materials", action: { label: "Open Sources", href: "#sources/add" } });
      K.tip(box.firstElementChild || box, d.setup || "");
      K.layout(el, "inputs", [K.card({ id: "setup", title: "Input costs", span: 6, help: d.setup, body: box }), optionsCard(d, 6)]);
      return;
    }
    let form = null;
    const toForm = () => { if (form) { form.scrollIntoView({ block: "start", behavior: "smooth" }); form.querySelector("select")?.focus({ preventScroll: true }); } };
    el.append(header(d, toForm));
    form = hedgeForm(d, ctx, reload);
    K.layout(el, "inputs", [priceCard(d), sensCard(d), swingCard(d), splitCard(d), beCard(d), exposureCard(d), trendsCard(d), hedgedCard(d), form, optionsCard(d)].filter(Boolean));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "inputs", label: "Input costs", icon: ICON, render, keywords: "gold silver metal prices hedge break-even",
    about: "What your product cost follows (gold, silver, cotton...), how its price moves, and how much of gross profit and break-even ROAS that move shifts. Hedges are only recorded here, never traded." });
})();
