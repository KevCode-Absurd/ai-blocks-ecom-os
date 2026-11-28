/* Input costs: what the brand's product cost follows (gold, silver, cotton, milk, crude-linked packaging...) and how
   much of gross profit it moves.
   1. The lead chart: each day's change in profit after ads against its 28-day average (green up, red down), with the
      part that came from input prices as an ink line. One rupee axis.
   2. Trends: each input's price now and over 30, 90 and 365 days, and what that move does to a month of gross profit.
   3. The swing split: sales, ad spend and input price, day by day.
   4. The media buyer's signal: break-even ROAS before and after the price move; a proposal, never a change.
   5. Exposure: the next 30, 60 and 90 days of need, and what a 1, 5 or 10% move does (hedged and not).
   6. Hedge options explained, a form to record a hedge, and gross profit hedged vs unhedged when one exists.
   Every number carries a "why" tooltip. Reads GET /api/inputs. Writes POST /api/inputs/hedge. */
(() => {
  "use strict";
  const { h, fmt, info } = window.UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 18 9 12l4 3 7-9"/><path d="M15 6h5v5"/><path d="M4 21h16"/></svg>';
  const MINUS = "−";
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const S = (tag, attrs, ...kids) => h("svg:" + tag, attrs, ...kids);
  const money = (v) => fmt.inr(v, { sign: true });
  const tone = (v) => (!ok(v) || Math.round(+v) === 0 ? "" : +v > 0 ? "pos-t" : "neg-t");
  const qty = (v, u) => (ok(v) ? `${(+v).toLocaleString("en-IN", { maximumFractionDigits: +v < 10 ? 2 : 1 })} ${u}` : "—");
  const price = (v) => (ok(v) ? fmt.inrFull(v) : "—");

  /** A number with its "why": hover or focus shows the explanation. */
  function n(text, why, cls) {
    const el = h("span", { class: ["ic-n", "num", cls], tabindex: "0" }, text);
    if (why) window.UI.hover(el, () => window.UI.tip.text(null, why));
    return el;
  }

  function render(el, ctx) {
    el.classList.add("ic");
    window.UI.skeleton(el, ["big", "row", "row", "row"]);
    return ctx.api("/api/inputs").then((d) => draw(el, d, ctx),
      (e) => window.UI.empty(el, { title: "Could not read input costs", hint: e.message, icon: "error" }));
  }

  /* ------------------------------------------------------------ 1. the lead chart */
  function lead(d) {
    const days = d.swing.days;
    const box = h("div", { class: "ic-chart", role: "img", "aria-label": "Daily change in profit after ads, and the part from input prices" });
    const tableBtn = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
    const names = Object.fromEntries(d.materials.map((m) => [m.key, m]));
    let tv = null;
    tableBtn.addEventListener("click", () => {
      const on = tableBtn.getAttribute("aria-pressed") !== "true";
      tableBtn.setAttribute("aria-pressed", String(on));
      box.hidden = on;
      if (on) {
        tv = h("div", { class: "tview" }, h("table", { class: "t" },
          h("thead", null, h("tr", null, ["Day", "Change", "Sales", "Ad spend", "Input price", ...d.materials.map((m) => `${m.name} per ${m.unit}`)]
            .map((c, i) => h("th", { scope: "col", class: i ? "n" : null }, c)))),
          h("tbody", null, days.slice().reverse().map((r) => h("tr", null, h("td", null, fmt.date(r.date)),
            [r.change, r.sales, r.ad_spend, r.input_price].map((v) => h("td", { class: "n" }, money(v))),
            d.materials.map((m) => h("td", { class: "n" }, price(r.prices[m.key]))))))));
        box.after(tv);
      } else if (tv) { tv.remove(); tv = null; }
    });
    function paint() {
      box.replaceChildren();
      if (!days.length) { box.append(h("p", { class: "muted" }, "Not enough days yet.")); return; }
      const W = Math.max(300, box.clientWidth || 800), H = 260;
      const vals = days.flatMap((r) => [r.change, r.input_price]).filter(ok).map(Number);
      const tk = window.UI.charts.ticks(Math.min(0, ...vals), Math.max(0, ...vals), 4);
      const lo = tk[0], hi = tk[tk.length - 1];
      const ml = Math.max(...tk.map((v) => money(v).length)) * 6.9 + 10, mr = 10, mt = 12, mb = 26;
      const step = (W - ml - mr) / days.length, bw = Math.max(1, Math.min(18, step - 3));
      const X = (i) => ml + i * step + step / 2, Y = (v) => mt + (1 - (v - lo) / (hi - lo)) * (H - mt - mb);
      const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H });
      const ax = S("g", { class: "axis" });
      for (const v of tk) {
        svg.append(S("line", { class: "gridline", x1: ml, x2: W - mr, y1: Y(v), y2: Y(v) }));
        ax.append(S("text", { x: ml - 8, y: Y(v) + 4, "text-anchor": "end" }, money(v)));
      }
      const every = Math.max(1, Math.ceil(days.length / Math.max(2, Math.floor((W - ml - mr) / 80))));
      days.forEach((r, i) => {
        if ((i % every && i !== days.length - 1) || (i !== days.length - 1 && days.length - 1 - i < every * 0.6)) return;
        ax.append(S("text", { x: X(i), y: H - 6, "text-anchor": i === 0 ? "start" : i === days.length - 1 ? "end" : "middle" }, fmt.date(r.date)));
      });
      svg.append(ax);
      const y0 = Y(0);
      days.forEach((r, i) => {
        if (!ok(r.change)) return;
        const up = r.change >= 0, y1 = Y(r.change), hg = Math.max(1, Math.abs(y1 - y0));
        svg.append(S("rect", { class: ["ic-bar", up ? "up" : "dn"].join(" "), x: X(i) - bw / 2, y: up ? y0 - hg : y0, width: bw, height: hg, rx: Math.min(3, bw / 2) }));
      });
      const pts = days.map((r, i) => (ok(r.input_price) ? [X(i), Y(r.input_price)] : null)).filter(Boolean);
      if (pts.length > 1) svg.append(S("path", { class: "ic-ln", d: pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join("") }));
      svg.append(S("line", { x1: ml, x2: W - mr, y1: y0, y2: y0, class: "ic-zero" }));
      const hair = S("line", { class: "hair", y1: mt, y2: H - mb, style: "display:none" });
      const hit = S("rect", { class: "hit", x: ml, y: 0, width: W - ml - mr, height: H, fill: "transparent" });
      svg.append(hair, hit);
      const tip = window.UI.tip;
      hit.addEventListener("pointermove", (e) => {
        const rc = svg.getBoundingClientRect(), px = (e.clientX - rc.left) * (W / rc.width);
        const i = Math.max(0, Math.min(days.length - 1, Math.floor((px - ml) / step))), r = days[i];
        hair.setAttribute("x1", X(i)); hair.setAttribute("x2", X(i)); hair.style.display = "";
        tip.show(tip.rows(`${fmt.weekday(r.date)} ${fmt.date(r.date)} · ${r.orders} orders`, [
          { value: money(r.change), color: `var(${r.change >= 0 ? "--pos" : "--neg"})`, name: "profit after ads vs 28-day average" },
          { value: money(r.sales), color: "transparent", name: "sales and mix" },
          { value: money(r.ad_spend), color: "transparent", name: "ad spend" },
          { value: money(r.input_price), color: "var(--text)", name: "input prices", rule: true },
          ...d.materials.map((m) => ({ value: price(r.prices[m.key]), color: "transparent", name: `${m.name} per ${m.unit}` }))]), e.clientX, e.clientY);
      });
      hit.addEventListener("pointerleave", () => { hair.style.display = "none"; tip.hide(); });
      box.append(svg);
    }
    const chips = d.trends.map((t) => {
      const c = t.changes["30"];
      return h("span", { class: "ic-chip" }, h("b", null, t.name), n(price(t.price_now), t.why.price_now),
        c ? n(fmt.delta(c.pct), `30 days: ${price(c.then)} then, ${price(t.price_now)} now. ` + t.why.change, c.pct > 0 ? "neg-t" : c.pct < 0 ? "pos-t" : "") : null);
    });
    const card = h("section", { class: "card ic-lead", "aria-label": "Profit swing and input prices" },
      h("div", { class: "card-h" }, h("h2", null, "Daily profit swing and the part from input prices"),
        info("Bars: each day's profit after ads (store gross profit minus Meta spend) against the average of the 28 days before it, green above, red below. "
          + "The ink line is the part of that change that came from input prices moving. Hover a day for the sales and ad spend parts and the price that day."),
        h("span", { class: "grow" }), ...chips, tableBtn),
      h("ul", { class: "legend" },
        h("li", null, h("i", { class: "k box", style: { background: "var(--pos)" } }), "Up vs 28-day average"),
        h("li", null, h("i", { class: "k box", style: { background: "var(--neg)" } }), "Down"),
        h("li", null, h("i", { class: "k", style: { background: "var(--text)" } }), "Part from input prices")),
      box);
    requestAnimationFrame(paint);
    if ("ResizeObserver" in window) { let w = 0; new ResizeObserver((en) => { const nw = Math.round(en[0].contentRect.width); if (Math.abs(nw - w) > 2) { w = nw; paint(); } }).observe(box); }
    return card;
  }

  /* ------------------------------------------------------------ 2. trends */
  function trendsCard(d) {
    const rows = d.trends.map((t) => {
      const ch = (k) => {
        const c = t.changes[k];
        if (!c) return h("td", { class: "n muted" }, "—");
        return h("td", { class: "n" }, n(fmt.delta(c.pct), `${k} days ago: ${price(c.then)}. Now: ${price(t.price_now)}. ` + t.why.change, c.pct > 0 ? "neg-t" : c.pct < 0 ? "pos-t" : ""),
          h("small", null, n(money(c.gp_effect_month) + "/mo", t.why.gp_effect.replace(/N days/g, `${k} days`) + (ok(c.gp_effect_pct) ? ` That is ${fmt.pct(c.gp_effect_pct, { sign: true })} of the month's gross profit.` : ""), tone(c.gp_effect_month))));
      };
      const sp = t.spark.length > 1 ? h("span", { class: "ic-sp", html: window.UI.charts.spark(t.spark.map((p) => p.y), { w: 120, h: 30, labels: t.spark.map((p) => p.x), fmt: price, label: `${t.name} over a year` }) }) : null;
      return h("tr", null,
        h("td", { class: "nm" }, h("b", null, t.name), h("small", null, `per ${t.unit}`, t.booked ? "" : " · not in booked costs")),
        h("td", { class: "n" }, n(price(t.price_now), t.why.price_now), h("small", null, t.price_day ? fmt.date(t.price_day) : "")),
        ch("30"), ch("90"), ch("365"),
        h("td", { class: "n" }, n(fmt.pct(t.share_of_cogs), t.why.share)),
        h("td", { class: "n" }, n(qty(t.qty_month, t.qty_unit), `Sold (not returned) in the last 30 days, worth ${fmt.inr(t.cost_month)} at the prices of each day.`)),
        h("td", { class: "n" }, n(money(t.gp_per_1pct), t.why.per_1pct, tone(t.gp_per_1pct))),
        h("td", null, sp));
    });
    return h("section", { class: "card ic-tr", "aria-label": "Input price trends" },
      h("div", { class: "card-h" }, h("h2", null, "Trends"),
        info("Each input's price now and its change over 30, 90 and 365 days. Under each change: what that move does to a month of gross profit at the last 30 days' volume, if selling prices stay the same.")),
      h("div", { class: "ic-tw" }, h("table", { class: "led" },
        h("thead", null, h("tr", null, ["Input", "Price now", "30 days", "90 days", "1 year", "Share of COGS", "Used in 30 days", "Per 1% rise", "Last year"]
          .map((c, i) => h("th", { scope: "col", class: i && i < 8 ? "n" : null }, c)))),
        h("tbody", null, rows))));
  }

  /* ------------------------------------------------------------ 3. swing split */
  function swingCard(d) {
    const sw = d.swing, last = sw.days.slice(-30), tot = { change: 0, sales: 0, ad_spend: 0, input_price: 0 };
    for (const r of last) for (const k in tot) tot[k] += +r[k] || 0;
    const absum = Math.abs(tot.sales) + Math.abs(tot.ad_spend) + Math.abs(tot.input_price) || 1;
    const part = (label, v, why) => h("div", { class: "ic-part" },
      h("span", null, label),
      n(money(v), why, tone(v)),
      h("i", { class: "ic-pbar" }, h("i", { class: v >= 0 ? "up" : "dn", style: { width: `${Math.round((100 * Math.abs(v)) / absum)}%` } })));
    const rows = sw.days.slice(-14).reverse().map((r) => h("tr", null,
      h("td", null, `${fmt.weekday(r.date)} ${fmt.date(r.date)}`),
      h("td", { class: "n" }, n(fmt.inr(r.profit_after_ads), `Store gross profit ${fmt.inr(r.gross_profit)} minus Meta spend ${fmt.inr(r.spend)}.`)),
      h("td", { class: "n" }, n(money(r.change), `Against ${fmt.inr(r.base_profit_after_ads)}, the average of the 28 days before.`, tone(r.change))),
      h("td", { class: "n" }, n(money(r.sales), "More or fewer orders, product mix, discounts and returns: the change in gross profit that the price move does not explain.", tone(r.sales))),
      h("td", { class: "n" }, n(money(r.ad_spend), `Spend ${fmt.inr(r.spend)} against the 28-day average. Spending more counts against profit.`, tone(r.ad_spend))),
      h("td", { class: "n" }, n(money(r.input_price), "The day's input quantity times the gap between the day's price and the 28-day average price, with the sign flipped.", tone(r.input_price)))));
    return h("section", { class: "card ic-sw", "aria-label": "Where the swing came from" },
      h("div", { class: "card-h" }, h("h2", null, "Where the swing came from"), info(sw.method),
        h("span", { class: "grow" }), h("span", { class: "ic-sub" }, "last 30 days")),
      h("div", { class: "ic-parts" },
        part("Change in profit after ads", tot.change, "The 30 days' changes against each day's 28-day average, added up. The three parts below add up to it."),
        part("Sales and mix", tot.sales, "Orders, product mix, discounts and returns."),
        part("Ad spend", tot.ad_spend, "Meta spend above its 28-day average counts against profit; below it adds."),
        part("Input prices", tot.input_price, `Only inputs your booked costs follow (${sw.booked_inputs.join(", ") || "none"}).`)),
      sw.replacement_only.length ? h("p", { class: "ic-note" }, `${sw.replacement_only.join(", ")}: your booked costs do not follow this price, so its effect is a replacement cost and is not in the split.`) : null,
      h("div", { class: "ic-tw" }, h("table", { class: "led" },
        h("thead", null, h("tr", null, ["Day", "Profit after ads", "vs 28-day avg", "Sales", "Ad spend", "Input price"].map((c, i) => h("th", { scope: "col", class: i ? "n" : null }, c)))),
        h("tbody", null, rows))));
  }

  /* ------------------------------------------------------------ 4. the media buyer's signal */
  /** "gold and silver" from the inputs the booked costs follow (all inputs if none are booked). */
  function inputWords(d) {
    const booked = d.materials.filter((m) => (d.trends.find((t) => t.key === m.key) || {}).booked);
    const names = (booked.length ? booked : d.materials).map((m) => String(m.name).toLowerCase());
    return names.length > 1 ? names.slice(0, -1).join(", ") + " and " + names[names.length - 1] : names[0] || "input";
  }
  /** The plain break-even line: last month's price, today's price, and the owner's own set figure. */
  function breakevenLine(d) {
    const s = d.signal;
    if (!ok(s.breakeven_then) || !ok(s.breakeven_now)) return "";
    const w = inputWords(d), r = (v) => fmt.roas(v, { exact: true });
    return `Break-even ROAS at last month's ${w} price${w.includes(" and ") ? "s" : ""} ${r(s.breakeven_then)}, at today's ${r(s.breakeven_now)}` +
      (ok(s.breakeven_base) ? ` (your set figure ${r(s.breakeven_base)})` : "") + ".";
  }
  function signalCard(d) {
    const s = d.signal, W = s.why || {};
    // The server says "Break-even ROAS moved down from 6.85× to 4.85×"; say it plainly, next to the owner's own figure.
    const line = breakevenLine(d);
    const text = line ? String(s.text || "").replace(/Break-even ROAS moved (?:up|down) from [\d.]+\S? to [\d.]+\S?/, line.replace(/\.$/, "")) : s.text;
    const label = { scale: "Room to scale", hold: "Hold", tighten: "Tighten", steady: "No change", none: "Not enough data" }[s.state] || s.state;
    const kind = s.state === "scale" ? "pos" : s.state === "tighten" ? "neg" : "hold";
    const list = (title, xs, why) => (xs && xs.length ? h("div", { class: "ic-camps" }, h("h3", null, title, info(why)),
      h("ul", null, xs.map((c) => h("li", null, h("span", null, c.campaign), n(fmt.roas(c.roas, { exact: true }), `ROAS over the last 7 days on ${fmt.inr(c.spend_7d)} of spend.`))))) : null);
    return h("section", { class: "card ic-sig", "aria-label": "Signal for the media buyer" },
      h("div", { class: "card-h" }, h("h2", null, "For the media buyer"), info(W.rule || ""),
        h("span", { class: ["pill", kind] }, label), h("span", { class: "pill line" }, "Proposal only"), h("span", { class: "grow" })),
      h("p", { class: "ic-say" }, text),
      s.state === "none" ? null : h("div", { class: "ic-kv" },
        h("div", null, h("span", null, "Break-even at last month's prices"), n(fmt.roas(s.breakeven_then, { exact: true }), W.breakeven_then)),
        h("div", null, h("span", null, "Break-even at today's prices"), n(fmt.roas(s.breakeven_now, { exact: true }), W.breakeven_now,
          ok(s.breakeven_now) && ok(s.breakeven_then) ? (s.breakeven_now < s.breakeven_then ? "pos-t" : s.breakeven_now > s.breakeven_then ? "neg-t" : "") : "")),
        ok(s.breakeven_base) ? h("div", null, h("span", null, "Your set break-even"), n(fmt.roas(s.breakeven_base, { exact: true }), `The figure in your brand files (${s.breakeven_source || "your break-even ROAS"}). The two above start from it and move it by the input prices.`)) : null,
        s.hedged ? h("div", null, h("span", null, "Break-even on the hedged cost"), n(fmt.roas(s.hedged.breakeven_roas, { exact: true }), `${fmt.pct(s.hedged.covered_pct)} of the next 30 days of ${s.hedged.input.toLowerCase()} is locked at the hedge rate.`)) : null,
        h("div", null, h("span", null, "ROAS, last 7 days"), n(fmt.roas(s.roas_7d, { exact: true }), W.roas)),
        h("div", null, h("span", null, "ROAS, 4 weeks before"), n(fmt.roas(s.roas_prior_28d, { exact: true }), W.roas))),
      list("Between the old and new break-even", s.campaigns_between, "Campaigns whose 7-day ROAS sits between the two break-even lines: the price move flips them between profit and loss after ads."),
      list("Above the new break-even", s.state === "hold" || s.state === "scale" ? s.campaigns_above : null, "Campaigns whose 7-day ROAS is above today's break-even: where extra budget would still make money."));
  }

  /* ------------------------------------------------------------ 5. exposure */
  function exposureCard(d) {
    const cards = d.exposure.map((e) => {
      const moves = ["-10", "-5", "-1", "+1", "+5", "+10"];
      const w30 = e.windows[0];
      return h("div", { class: "ic-exp" },
        h("h3", null, e.name, h("span", { class: "ic-sub" }, "uses ", n(qty(e.per_day, e.qty_unit) + "/day", e.why.need))),
        h("table", { class: "led ic-et" },
          h("thead", null, h("tr", null, ["Next", "Need", "Hedged", "Open", "Worth today"].map((c, i) => h("th", { scope: "col", class: i ? "n" : null }, c)))),
          h("tbody", null, e.windows.map((w) => h("tr", null, h("td", null, `${w.days} days`),
            h("td", { class: "n" }, n(qty(w.need, e.qty_unit), e.why.need)),
            h("td", { class: "n" }, n(qty(w.covered, e.qty_unit), e.why.covered)),
            h("td", { class: "n" }, n(qty(w.open, e.qty_unit), "Need minus hedged: the quantity that still buys at the market price.")),
            h("td", { class: "n" }, n(fmt.inr(w.value), `Need x today's price ${price(e.price_now)} per ${e.unit}.`)))))),
        h("div", { class: "ic-moves", role: "table", "aria-label": `Gross profit if the ${e.name} price moves, next 30 days` },
          h("div", { class: "ic-mh", role: "row" }, h("span", { role: "columnheader" }, "Price move, 30 days"), moves.map((m) => h("span", { role: "columnheader", class: "num" }, m.replace("-", MINUS) + "%"))),
          h("div", { role: "row" }, h("span", { role: "rowheader" }, "Gross profit"), moves.map((m) => n(money(w30.moves[m].unhedged), e.why.moves, tone(w30.moves[m].unhedged)))),
          w30.covered > 0 ? h("div", { role: "row" }, h("span", { role: "rowheader" }, "With hedges"), moves.map((m) => n(money(w30.moves[m].hedged), e.why.moves, tone(w30.moves[m].hedged)))) : null));
    });
    return h("section", { class: "card ic-ex", "aria-label": "Exposure" },
      h("div", { class: "card-h" }, h("h2", null, "Exposure"),
        info("How much of each input the next 30, 60 and 90 days of sales need at the last 28 days' rate, how much a recorded hedge covers, and what a price move does to gross profit.")),
      h("div", { class: "ic-exg" }, cards));
  }

  /* ------------------------------------------------------------ 6. hedges: options, record, hedged vs unhedged */
  function optionsCard(d) {
    return h("section", { class: "card ic-op", "aria-label": "Ways to hedge" },
      h("div", { class: "card-h" }, h("h2", null, "Ways to hedge, explained"),
        info("Four common ways a brand fixes part of its input cost. Each says what it costs, what it covers, what it does not protect and the risks.")),
      h("p", { class: "ic-disc" }, d.disclaimer),
      h("div", { class: "ic-opg" }, d.options.map((o) => h("article", { class: "ic-o" },
        h("h3", null, o.name), h("p", { class: "ic-how" }, o.how),
        h("dl", null, h("dt", null, "Cost"), h("dd", null, o.cost), h("dt", null, "Covers"), h("dd", null, o.cover),
          h("dt", null, "Does not protect"), h("dd", null, o.not_protected), h("dt", null, "Risks"), h("dd", { class: "ic-risk" }, o.risks))))));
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
    const end = h("input", { id: id("end"), class: "field", type: "date", value: window.UI.dates.add(today, 90) });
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
        window.UI.toast(`Hedge recorded in ${r.file}.${r.backup ? " The old file is kept as " + r.backup.split("/").pop() + "." : ""}`, "ok", { ms: 6000 });
        reload();
      } catch (e) { window.UI.toast(e.message, "err"); save.disabled = false; }
    });
    unit();
    return h("section", { class: "card ic-hf", "aria-label": "Record a hedge" },
      h("div", { class: "card-h" }, h("h2", null, "Record a hedge"),
        info("Write down a hedge you already have (a contract, stock bought ahead, a metal loan, futures). Nothing is bought or traded here. It is saved to inputs/hedges.yaml in the brand folder; the old file is kept as a .bak.")),
      h("div", { class: "ic-form" },
        field("input", "Input", inp), field("kind", "Kind", kind),
        h("label", { class: "ic-fl", for: id("q") }, qLab, q), h("label", { class: "ic-fl", for: id("rate") }, rLab, rate),
        field("start", "From", start), field("end", "To", end),
        field("note", "Note", note, "optional"),
        h("div", { class: "ic-act" }, save)));
  }

  function hedgedCard(d) {
    const hv = d.hedged_vs_unhedged;
    if (!hv || !hv.has_hedge) return null;
    const el = h("div", { class: "ic-hl" });
    const card = h("section", { class: "card ic-hv", "aria-label": "Gross profit hedged vs unhedged" },
      h("div", { class: "card-h" }, h("h2", null, "Gross profit, hedged vs unhedged"), info(hv.why), h("span", { class: "grow" }),
        h("span", { class: "ic-sub" }, "60 days: ", n(fmt.inr(hv.total_unhedged), "Gross profit as booked, at market cost."), " vs ", n(fmt.inr(hv.total_hedged), hv.why))),
      el,
      h("ul", { class: "ic-hlist" }, hv.hedges.map((x) => h("li", null, h("b", null, x.name), h("span", null, `${qty(x.quantity, x.qty_unit)} at ${price(x.locked_rate)}`),
        h("span", { class: "num muted" }, `${fmt.date(x.start, { year: true })} to ${fmt.date(x.end, { year: true })}`), h("span", { class: "pill hold" }, x.status),
        n(money(x.gp_effect), `Gross profit from this hedge on the days in the data: covered quantity used ${qty(x.used, x.qty_unit)}, market price minus the locked rate.`, tone(x.gp_effect))))));
    requestAnimationFrame(() => window.UI.charts.line(el, [
      { name: "Unhedged (market cost)", color: "var(--c2)", points: hv.days.map((r) => ({ x: r.date, y: r.unhedged })) },
      { name: "Hedged (locked rate on the covered quantity)", color: "var(--c1)", points: hv.days.map((r) => ({ x: r.date, y: r.hedged })) }],
    { yFmt: (v) => fmt.inr(v), height: 220, label: "Daily gross profit, hedged and unhedged", legend: true }));
    return card;
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    if (!d.configured) {
      el.replaceChildren(h("section", { class: "card" }, h("div", { class: "card-h" }, h("h2", null, "Set up your input materials")),
        h("p", { class: "ic-say" }, d.setup)), optionsCard(d));
      return;
    }
    const last = d.swing.days.slice(-30), part = last.reduce((a, r) => a + (+r.input_price || 0), 0);
    const be = breakevenLine(d);
    el.replaceChildren(...[
      h("p", { class: "ic-take" }, last.length
        ? `Over the last ${last.length} days, input prices ${part >= 0 ? "added" : "took"} ${fmt.inr(Math.abs(part))} ${part >= 0 ? "to" : "from"} profit after ads. `
        : "", be, h("span", { class: "ic-asof num" }, ` Data to ${fmt.date(d.as_of, { year: true })}.`)),
      lead(d), trendsCard(d), h("div", { class: "ic-two" }, swingCard(d), signalCard(d)), exposureCard(d), hedgedCard(d),
      hedgeForm(d, ctx, reload), optionsCard(d),
      (d.notes || []).length ? h("div", { class: "ic-notes" }, d.notes.map((x) => h("p", { class: "ic-note" }, x))) : null].filter(Boolean));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "inputs", label: "Input costs", icon: ICON, render, keywords: "gold silver metal prices hedge break-even" });
})();
