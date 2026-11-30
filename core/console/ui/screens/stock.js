/* Stock: which ads pay to sell products that are sold out, running low or slow, and where the money should go.
   Linear direction (28 Nov): the metric header (spend on sold-out products, sold out, running low, slow, proposals;
   one status label; "Pull stock now" for store routes), then cards the person can move or hide (K.layout "stock"):
     lead      each ad set's last days of spend split by the stock status of what it sells (red = sold out)
     mix       the same spend as one donut by stock status
     cover     days of cover across products (histogram, low and slow lines)
     margin    margin against days of cover per product (bubble = stock value)
     proposals pause, cut, move budget, push slow stock (dry run, never sent); "Save as tickets"
     products  days of cover, status, margin and band (dense table, header tooltips)
     ads       ads selling sold-out or low products, and how their products were found
     sets      product sets by margin band for catalogue ads (bars), as a CSV download
     catalog   "Sold out but still advertised" (core/engine/catalog_stock.py, first card on both views): sold-out
               catalogue products Meta still shows and ads to sold-out pages, ₹ at stake, Hide / Show again, the
               nightly switch; with no stock source, the three ways to connect it (upload, shared link, store)
   No stock source: one line, one button (Sources), three steps and a faint preview of what the screen will show.
   Reads GET /api/stock. Writes POST /api/stock/propose and /api/stock/pull (editor). Styles: screens/stock.css (sk-). */
(() => {
  "use strict";
  const { h, fmt } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 8l9-5 9 5v8l-9 5-9-5z"/><path d="M3 8l9 5 9-5"/><path d="M12 13v8"/></svg>';
  const S = (tag, attrs, ...kids) => h("svg:" + tag, attrs, ...kids);
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const KEYS = ["sold_out", "low", "healthy", "slow", "untracked"];
  // red only for sold out; the rest are greys with a legend
  const FILL = { sold_out: "var(--neg)", low: "var(--c1)", healthy: "var(--c2)", slow: "var(--c4)", untracked: "var(--line-2)" };
  const ACT = { pause: "Pause ad", reduce: "Cut budget", reallocate_in: "Move budget in", slow_stock_push: "Push slow stock" };
  const ABOUT = "Which ads pay to sell products that are sold out, running low or slow, and where that money should go instead. "
    + "Days of cover = stock on hand (plus incoming that lands in time) ÷ units sold a day. Everything here is a proposal: dry run is on and nothing is sent to Meta.";
  const pct0 = (v) => fmt.pct(v).replace(/\.\d+%/, "%");
  const dot = (st) => h("i", { class: ["sk-st", "sk-" + st], "aria-hidden": "true" });

  function render(el, ctx) {
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    return ctx.api("/api/stock").then((d) => draw(el, d, ctx),
      () => K.emptyState(el, { art: "box", title: "Could not read stock", action: { label: "Try again", onClick: () => render(el, ctx) } }));
  }

  /* ------------------------------------------------------------ no source: one line, one button, a faint preview */
  function emptyView(d, ctx) {
    const e = d.empty || {};
    const how = [e.say, ...(e.how || [])].filter(Boolean).join(" ");
    if (how) K.pageInfo({ title: "Stock", body: `${ABOUT} To start: ${how}` });
    const ghost = h("div", { class: "sk-ghost", "aria-hidden": "true" },
      [0.94, 0.72, 0.56, 0.4, 0.26].map((w, i) => h("div", { class: "sk-gr" }, h("i", { class: "sk-gl", style: { width: 40 + ((i * 37) % 50) + "%" } }),
        h("span", { class: "sk-gb", style: { width: (w * 100).toFixed(0) + "%" } },
          h("b", { class: "so", style: { flex: [0.5, 2.4, 0.3, 1, 0][i] } }), h("b", { class: "lo", style: { flex: 1 } }), h("b", { class: "he", style: { flex: 4 } }), h("b", { class: "sl", style: { flex: 1.2 } })))));
    const box = h("div", { class: "sk-emptyw" });
    K.emptyState(box, { art: "box", title: e.title || "No stock source connected",
      hint: e.say || "Connect stock to stop ad spend on sold-out products.",
      action: { label: "Connect stock", onClick: () => ctx.go(e.link || "#sources") } });
    const steps = h("ol", { class: "sk-steps" },
      h("li", null, h("b", null, "1"), h("span", null, "Add stock.csv or a store")),
      h("li", null, h("b", null, "2"), h("span", null, "Cover per product")),
      h("li", null, h("b", null, "3"), h("span", null, "Sold-out spend flagged")));
    if (e.how && e.how.length) K.tip(steps, e.how.join(" "));
    return K.card({ id: "empty", title: "Spend by stock status", span: 12, hero: true, cls: "sk-emptyc",
      help: "Once stock is connected, each ad set's spend is split by the stock status of what it sells. Red is money spent selling products that are sold out.",
      body: (b) => b.append(h("div", { class: "sk-emptyg" }, ghost, box), steps) });
  }

  /* ------------------------------------------------------------ metric header */
  function header(d, pull) {
    const by = d.spend_by_status || {}, c = d.counts || {}, sp = +d.spend || 0, k = d.knobs || {};
    const sold = +by.sold_out || 0, share = sp ? sold / sp : 0;
    const tracked = +d.skus_tracked || 0;
    const int = (v) => fmt.num(Math.round(v));
    return K.takeaway({
      verdict: !sp ? "neutral" : share >= 0.1 ? "bad" : share > 0 || (c.low || 0) > 0 ? "attention" : "good",
      status: !sp ? "No ad spend" : sold ? `${pct0(share)} of spend on sold out` : "No spend on sold out",
      say: d.takeaway,
      numbers: [
        { id: "sk-sold", label: "Spend on sold out", num: sold, fmt: (v) => fmt.inr(v), sub: `of ${fmt.inr(sp)} · ${k.spend_days}d`,
          help: `Ad spend in the last ${k.spend_days} days that went to selling products with nothing on hand.` },
        { id: "sk-so", label: "Sold out", num: c.sold_out || 0, fmt: int, sub: `of ${fmt.num(tracked)} SKUs` },
        { id: "sk-low", label: "Running low", num: c.low || 0, fmt: int, sub: `< ${k.low_cover_days} days cover`,
          help: `Fewer than ${k.low_cover_days} days of stock at the current sell rate.` },
        { id: "sk-slow", label: "Slow", num: c.slow || 0, fmt: int, sub: `> ${k.slow_cover_days} days cover`,
          help: `More than ${k.slow_cover_days} days of stock, or stock and no sales at all: candidates to push at break-even.` },
        { id: "sk-prop", label: "Proposals", value: fmt.num((d.proposals || []).length), sub: "dry run" },
      ],
      action: pull ? { label: "Pull stock now", onClick: pull } : null,
      more: { title: "How stock is read", body: (b) => b.append(h("section", { class: "dr-sec" }, h("h3", null, "Method"), h("p", null, d.method)),
        h("section", { class: "dr-sec" }, h("h3", null, "Source"), h("p", null, `${d.route === "csv" ? "CSV file" : d.route} · ${d.file || ""} · updated ${String(d.stock_updated || "").replace("T", " ")}. Sales and spend to ${fmt.date(d.data_to || d.as_of, { year: true })}.`))) },
    });
  }

  /* ------------------------------------------------------------ the lead chart: spend by stock status per ad set */
  function leadCard(d) {
    const sets = (d.adsets || []).slice(0, 12);
    const box = h("div", { class: "sk-chart", role: "img", "aria-label": "Ad set spend split by the stock status of what it sells" });
    const tableBtn = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
    let tv = null;
    tableBtn.addEventListener("click", () => {
      const on = tableBtn.getAttribute("aria-pressed") !== "true";
      tableBtn.setAttribute("aria-pressed", String(on));
      box.hidden = on;
      if (on) {
        tv = h("div", { class: "tview" }, h("table", { class: "t" },
          h("thead", null, h("tr", null, ["Ad set", "Spend", ...KEYS.map((k) => d.labels[k])].map((c, i) => h("th", { scope: "col", class: i ? "n" : null }, c)))),
          h("tbody", null, sets.map((r) => h("tr", null, h("td", null, r.adset_name || r.adset_id), h("td", { class: "n" }, fmt.inr(r.spend)),
            KEYS.map((k) => h("td", { class: "n" }, fmt.pct(r["share_" + k] || 0))))))));
        box.after(tv);
      } else if (tv) { tv.remove(); tv = null; }
    });
    let lastW = 0;
    function paint() {
      const W = Math.max(280, Math.round(box.clientWidth) || 800);
      if (W === lastW && box.firstChild) return;
      lastW = W;
      box.replaceChildren();
      if (!sets.length) { K.emptyState(box, { art: "chart", title: "No ad spend in the window" }); return; }
      const rowH = 28, mt = 4, H = mt + sets.length * rowH;
      const ml = Math.min(240, Math.max(96, W * 0.3)), mr = 64;
      const max = Math.max(...sets.map((r) => +r.spend || 0)) || 1;
      const X = (v) => ml + (v / max) * (W - ml - mr);
      const svg = S("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H });
      const tip = window.UI.tip;
      const chars = Math.max(10, Math.floor((ml - 14) / 6.4));
      sets.forEach((r, i) => {
        const y = mt + i * rowH + 4, bh = 14;
        const name = String(r.adset_name || r.adset_id);
        svg.append(S("text", { x: ml - 10, y: y + bh - 3, "text-anchor": "end", class: "sk-lab" }, name.length > chars ? name.slice(0, chars - 1) + "…" : name));
        let x0 = ml;
        const g = S("g", { class: "sk-row", tabindex: "0", role: "img", "aria-label": `${name}: ${fmt.inr(r.spend)}, ${fmt.pct(r.share_sold_out || 0)} on sold-out products` });
        const show = (e) => { const b = g.getBoundingClientRect(); tip.show(tip.rows(name, KEYS.map((kk) => ({
          value: fmt.inr((+r.spend || 0) * (r["share_" + kk] || 0)), color: FILL[kk], name: `${d.labels[kk]} · ${fmt.pct(r["share_" + kk] || 0)}` }))), e && e.clientX ? e.clientX : b.left + b.width / 2, e && e.clientY ? e.clientY : b.top); };
        g.append(S("rect", { x: 0, y: y - 7, width: W, height: rowH, fill: "transparent" }));
        KEYS.forEach((k) => {
          const w = X((+r.spend || 0) * (r["share_" + k] || 0)) - ml;
          if (w <= 0.3) return;
          g.append(S("rect", { x: x0, y, width: Math.max(0.5, w - 1), height: bh, rx: 2, fill: FILL[k], class: "sk-seg" }));
          x0 += w;
        });
        g.addEventListener("pointermove", show); g.addEventListener("focus", () => show());
        g.addEventListener("pointerleave", () => tip.hide()); g.addEventListener("blur", () => tip.hide());
        svg.append(g, S("text", { x: x0 + 8, y: y + bh - 3, class: "sk-val" }, fmt.inr(r.spend)));
      });
      box.append(svg);
    }
    requestAnimationFrame(paint);
    setTimeout(paint, 80);   // a background tab paints no frames
    if ("ResizeObserver" in window) new ResizeObserver(() => paint()).observe(box);
    return K.card({ id: "lead", title: "Spend by stock status", span: 8, hero: true, sub: `${d.knobs.spend_days} days · top ${sets.length} ad sets`, tools: [tableBtn],
      help: "Each bar is an ad set's spend, split by the stock status of the products its ads sell. Red is spend on products that are sold out. An ad's products come from your map (inputs/ad_products.csv), its own orders, its name, or your sales mix for catalogue ads.",
      body: (b) => b.append(h("ul", { class: "legend" }, KEYS.map((k) => h("li", null, h("i", { class: "k box", style: { background: FILL[k] } }), d.labels[k]))), box) });
  }

  function mixCard(d) {
    const by = d.spend_by_status || {}, sp = +d.spend || 0, box = h("div");
    const card = K.card({ id: "mix", title: "Where the spend went", span: 4, body: box,
      help: `The last ${d.knobs.spend_days} days of ad spend, by the stock status of what the ads sell.` });
    if (!sp) { K.emptyState(box, { art: "chart", title: "No ad spend" }); return card; }
    K.charts.donut(box, KEYS.map((k) => ({ name: d.labels[k], value: +by[k] || 0, color: FILL[k] })),
      { center: pct0((+by.sold_out || 0) / sp), sub: "sold out", fmt: (v) => fmt.inr(v), size: 116, label: "Ad spend by stock status" });
    return card;
  }

  function coverCard(d) {
    const k = d.knobs, box = h("div");
    const rows = (d.products || []).filter((r) => r.tracked && ok(r.cover_days) && +r.cover_days > 0);
    const card = K.card({ id: "cover", title: "Days of cover", span: 6, body: box, sub: `${rows.length} products`,
      help: `How many days each product's stock lasts at its current sell rate. Red bars run out within ${k.low_cover_days} days; past ${k.slow_cover_days} days it is slow stock. Sold-out products and products with no sales are left out.` });
    if (rows.length < 3) { K.emptyState(box, { art: "chart", title: "Not enough products with sales" }); return card; }
    K.charts.hist(box, rows.map((r) => ({ value: +r.cover_days, label: r.product_name || r.sku })), { fmt: (v) => fmt.num(Math.round(v)), xLabel: "Days of cover", unit: "products",
      split: k.low_cover_days, splitLabel: `Under ${k.low_cover_days} days`, marks: [{ value: k.low_cover_days, label: "low" }, { value: k.slow_cover_days, label: "slow" }],
      label: "Days of cover across products", height: 220 });
    return card;
  }

  function marginCard(d) {
    const box = h("div");
    const rows = (d.products || []).filter((r) => r.tracked && ok(r.margin) && ok(r.cover_days) && +r.cover_days > 0);
    const card = K.card({ id: "margin", title: "Margin by cover", span: 6, body: box,
      help: "Each dot is a product: right has more days of stock, higher earns more on each sale, bigger holds more stock value. High margin with long cover is the stock to push; a red dot runs out soon and needs no extra ad money." });
    if (rows.length < 3) { K.emptyState(box, { art: "chart", title: "Not enough products with a margin" }); return card; }
    K.charts.scatter(box, rows.map((r) => ({ x: +r.cover_days, y: +r.margin, r: Math.max(1, +r.stock_value || 1), label: r.product_name || r.sku,
      tone: r.status === "low" ? "neg" : "pos" })),
    { bubble: true, rMax: 14, logX: true, height: 240, xFmt: (v) => fmt.num(Math.round(v)), yFmt: pct0,
      xLabel: "Days of cover, log scale", yLabel: "Margin", vline: { x: d.knobs.slow_cover_days, label: "slow" },
      legend: [{ name: "Healthy or slow", color: "var(--pos)" }, { name: "Running low", color: "var(--neg)" }, { name: "Size = stock value", color: "transparent", kind: "ring" }],
      label: "Margin against days of cover per product" });
    return card;
  }

  /* ------------------------------------------------------------ proposals */
  function proposalsCard(d, ctx) {
    const save = h("button", { type: "button", class: "btn line sm", "data-role": "editor" }, "Save as tickets");
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        const r = await ctx.api("/api/stock/propose", { method: "POST", body: {} });
        window.UI.toast(`${r.saved} proposals saved to ${r.file}. Dry run: nothing goes to Meta.`, "ok");
      } catch (e) { window.UI.toast(e.message, "err"); }
      save.disabled = false;
    });
    const items = d.proposals || [];
    const body = h("div");
    const cut = (t) => t.action === "pause" || t.action === "reduce";
    if (!items.length) K.emptyState(body, { art: "calm", title: "Nothing to change" });
    else body.append(h("div", { class: "sk-tw" }, h("table", { class: "led sk-pt" },
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Change"), h("th", { scope: "col" }, "Ad or ad set"), h("th", { scope: "col", class: "n" }, "Step"),
        h("th", { scope: "col", class: "n" }, "Daily budget"), h("th", { scope: "col", class: "sk-why", "aria-label": "Why" }))),
      h("tbody", null, items.map((t) => h("tr", null,
        h("td", { "data-label": "Change" }, h("span", { class: "sk-act" }, h("i", { class: cut(t) ? "dn" : "up", "aria-hidden": "true" }, cut(t) ? "▼" : "▲"), ACT[t.action] || t.action)),
        h("td", { "data-label": "Ad or ad set" }, h("b", null, t.entity_name || t.entity_id)),
        h("td", { class: "n", "data-label": "Step" }, ok(t.cut_pct) ? (t.cut_pct > 0 ? "+" : "−") + Math.abs(t.cut_pct) + "%" : "—"),
        h("td", { class: "n", "data-label": "Daily budget" }, ok(t.proposed_daily_budget) ? `${fmt.inr(t.current_daily_budget)} → ${fmt.inr(t.proposed_daily_budget)}` : "—"),
        h("td", { class: "sk-why", "data-label": "Why" }, K.help({ title: ACT[t.action] || t.action, body: [t.why, t.rollback_trigger ? `Back out: ${t.rollback_trigger}` : ""].filter(Boolean).join(" ") }))))))));
    return K.card({ id: "proposals", title: "Proposals", span: 12, sub: items.length ? `${items.length} · dry run` : "dry run", tools: items.length ? [save] : null, body,
      help: "What the agent would change, from stock and margin. Each is a proposal only: dry run is on, and nothing is sent to Meta. Saving writes them to outputs/stock/tickets.json. The (i) on a row says why." });
  }

  /* ------------------------------------------------------------ products */
  function productsCard(d) {
    const rows = (d.products || []).filter((r) => r.tracked).slice(0, 80);
    const th = (c, n, tipText) => { const e = h("th", { scope: "col", class: n ? "n" : null }, c); if (tipText) K.tip(e, tipText); return e; };
    return K.card({ id: "products", title: "Products", span: 12, help: d.method,
      sub: `${d.skus_tracked} SKUs · stock file ${d.stock_updated ? d.stock_updated.replace("T", " ") : ""}`,
      body: (b) => b.append(h("div", { class: "sk-tw" }, h("table", { class: "led" },
        h("thead", null, h("tr", null, th("Product"), th("On hand", true), th("Incoming", true, "Stock on order, and when it lands. It counts toward cover only if it lands within the lead time."),
          th("Sells a day", true, `Units sold a day over the last ${d.knobs.sell_rate_days} days, not counting cancelled or returned.`),
          th("Days of cover", true, "(On hand + incoming that lands in time) ÷ sells a day."), th("Status"),
          th("Margin", true, "(Average selling price − unit cost) ÷ price. 'type' means the product type's margin was used."), th("Band", false, "Your own margin thirds: high, mid, low."))),
        h("tbody", null, rows.map((r, i) => h("tr", { class: i >= 20 ? "sk-more" : null },
          h("td", { "data-label": "Product" }, h("b", null, r.product_name || r.sku), h("small", null, `${r.sku}${r.product_type ? " · " + r.product_type : ""}`)),
          h("td", { class: "n", "data-label": "On hand" }, fmt.num(r.on_hand)),
          h("td", { class: "n", "data-label": "Incoming" }, r.incoming ? `${fmt.num(r.incoming)}${r.incoming_date ? " · " + fmt.date(r.incoming_date) : ""}` : "—"),
          h("td", { class: "n", "data-label": "Sells a day" }, ok(r.rate_per_day) ? (+r.rate_per_day).toFixed(2) : "—"),
          h("td", { class: "n", "data-label": "Days of cover" }, ok(r.cover_days) ? fmt.num(r.cover_days) : "—"),
          h("td", { "data-label": "Status" }, h("span", { class: "sk-stw" }, dot(r.status), d.labels[r.status] || r.status), r.back_on ? h("small", null, "back " + fmt.date(r.back_on)) : null),
          h("td", { class: "n", "data-label": "Margin" }, ok(r.margin) ? fmt.pct(r.margin) : "—", r.margin_from === "type" ? h("small", null, "type") : null),
          h("td", { "data-label": "Band" }, r.band || "—")))))),
        rows.length > 20 ? h("button", { type: "button", class: "btn text sm sk-all", onclick: (e) => {
          const on = b.classList.toggle("sk-open"); e.currentTarget.textContent = on ? "Show fewer" : `Show all ${rows.length}`; } }, `Show all ${rows.length}`) : null) });
  }

  function adsCard(d) {
    const rows = (d.ads || []).filter((r) => (r.share_sold_out || 0) + (r.share_low || 0) > 0).slice(0, 40);
    if (!rows.length) return null;
    return K.card({ id: "ads", title: "Ads on sold-out or low products", span: 8, sub: `${rows.length} ads`,
      help: "How each ad's products were found: your map, the orders that came from it, its name, or your sales mix.",
      body: h("div", { class: "sk-tw" }, h("table", { class: "led" },
        h("thead", null, h("tr", null, ["Ad", "Spend", "Sold out", "Low", "How we know"].map((c, i) => h("th", { scope: "col", class: i && i < 4 ? "n" : null }, c)))),
        h("tbody", null, rows.map((r) => h("tr", null,
          h("td", { "data-label": "Ad" }, h("b", null, r.ad_name), h("small", null, r.adset_name || "")),
          h("td", { class: "n", "data-label": "Spend" }, fmt.inr(r.spend)),
          h("td", { class: "n", "data-label": "Sold out" }, r.share_sold_out > 0 ? h("span", { class: "sk-dn", "aria-hidden": "true" }, "▼ ") : null, fmt.pct(r.share_sold_out || 0)),
          h("td", { class: "n", "data-label": "Low" }, fmt.pct(r.share_low || 0)),
          h("td", { "data-label": "How we know" }, r.how)))))) });
  }

  function setsCard(d, span) {
    const s = d.sets || [];
    const body = h("div");
    if (!s.length) K.emptyState(body, { art: "box", title: "No in-stock products with a margin yet" });
    else K.charts.bars(body, s.map((x) => ({ label: x.name, value: x.count, title: ok(x.margin_from) ? `margin ${fmt.pct(x.margin_from)} to ${fmt.pct(x.margin_to)}` : x.note || "" })),
      { fmt: (v) => fmt.num(v), labelCol: "Product set", valueCol: "Products", label: "Products per suggested set" });
    return K.card({ id: "sets", title: "Product sets", span, sub: "catalogue ads",
      help: "In-stock products split into your own margin thirds, plus the slow stock. Make each a product set in Commerce Manager (filter: retailer ID is any of the list) and point catalogue ads at the high-margin set first.",
      tools: s.length ? [h("a", { class: "btn line sm", href: "/api/stock/sets.csv", download: "" }, "Download CSV")] : null, body });
  }

  /* ------------------------------------------------------------ sold out but still advertised (catalog_stock.py)
     GET /api/desk/catalog-stock; Hide / Show again POST /api/desk/catalog-stock/apply (owner); the nightly switch
     POST .../auto; with no stock source the three ways to connect it: .../upload, .../link, .../store. */
  function catalogCard(ctx, redraw) {
    const box = h("div", { class: "sk-cat" });
    const sub = h("span");
    const card = K.card({ id: "catalog", title: "Sold out but still advertised", span: 12, sub, body: box,
      help: { body: "Catalogue ads that still show sold-out products, and ads whose link goes to a sold-out page, with the last 7 days' spend on them. Hide takes the products out of the catalogue, so no catalogue ad shows them; Show again puts back only products the agent hid. The source column says what decided each verdict: your stock, the product page, or Meta's catalogue.", more: "sold-out-advertised" } });
    box.append(h("div", { class: "sk-cat-load", "aria-busy": "true" }, "Checking…"));
    ctx.api("/api/desk/catalog-stock").then((d) => fillCatalog(box, sub, d, ctx, redraw),
      (e) => { box.replaceChildren(); K.emptyState(box, { art: "box", title: "Could not read the catalogue check: " + e.message }); });
    return card;
  }

  function srcEl(r) {
    const e = h("span", { class: "sk-stw" }, dot(r.source === "store" ? "healthy" : "slow"), r.source_label || "not known");
    K.tip(e, r.source === "store" ? "Decided by your own stock: nothing on hand." : r.source === "page"
      ? "Decided by the product page itself" + (r.how ? ` (${r.how})` : "") + ". Connecting your stock makes it exact." : "Decided by Meta's own catalogue (what the feed says).");
    return e;
  }

  async function postApply(ctx, action, ids, n) {
    const r = await ctx.api("/api/desk/catalog-stock/apply", { method: "POST", body: { action, retailer_ids: ids } });
    window.UI.toast(r.result || (action === "hide" ? `Hid ${n}` : `Showed ${n} again`), r.status === "failed" || r.status === "not_sent" ? "err" : "ok");
    return r;
  }

  function confirmApply(ctx, d, action, rows, redraw) {
    const n = rows.length, word = action === "hide" ? "Hide" : "Show again";
    const live = d.mode && !d.mode.dry_run;
    window.UI.modal({
      title: `${word} ${n} product${n === 1 ? "" : "s"}`,
      body: (b) => {
        b.append(h("p", null, live ? "Live: this changes your Meta catalogue now, then reads it back to check."
          : "Dry run: nothing changes in Meta. The plan is written down."));
        b.append(h("ul", { class: "sk-cat-ul" }, rows.slice(0, 12).map((r) => h("li", null, r.name, h("small", null, ` ${r.retailer_id}`))),
          n > 12 ? h("li", null, `and ${n - 12} more`) : null));
      },
      actions: [{ label: "Cancel", kind: "line" },
        { label: `${word} ${n}`, kind: "primary", onClick: async ({ close }) => {
          try { await postApply(ctx, action, rows.map((r) => r.retailer_id), n); close(); redraw(); } catch (e) { window.UI.toast(e.message, "err"); }
          return false;
        } }],
    });
  }

  function productTable(rows, restore) {
    return h("div", { class: "sk-tw" }, h("table", { class: "led" },
      h("thead", null, h("tr", null, ["Product", "Sold out per", restore ? "Hidden" : "Spend 7d", ""].map((c, i) => h("th", { scope: "col", class: i === 2 ? "n" : null }, c)))),
      h("tbody", null, rows.slice(0, 60).map((r) => h("tr", null,
        h("td", { "data-label": "Product" }, h("b", null, r.name || r.retailer_id), h("small", null, r.retailer_id)),
        h("td", { "data-label": "Sold out per" }, srcEl(r)),
        h("td", { class: "n", "data-label": restore ? "Hidden" : "Spend 7d" }, restore ? fmt.date(String(r.hidden_at || "").slice(0, 10)) : fmt.inr(r.spend_7d)),
        h("td", { "data-label": "" }, r.url ? h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer", class: "btn text sm" }, "Page") : null))))));
  }

  function connectBox(d, ctx, redraw) {
    const c = d.connect || {};
    const wrap = h("div", { class: "sk-conn" });
    // 1 upload: CSV or Excel, any column names
    const file = h("input", { type: "file", accept: ".csv,.xlsx,.xls,text/csv", "aria-label": "Stock file", hidden: true });
    const fname = h("small", { class: "sk-fname" }, "No file chosen");
    const pick = h("button", { type: "button", class: "btn line sm" }, "Choose file");
    pick.addEventListener("click", () => file.click());
    file.addEventListener("change", () => {
      const f = file.files && file.files[0];
      if (!f) return;
      fname.textContent = f.name;
      const rd = new FileReader();
      rd.onload = async () => {
        try {
          const r = await ctx.api("/api/desk/catalog-stock/upload", { method: "POST", body: { name: f.name, data: String(rd.result).split(",").pop() } });
          window.UI.toast(`Saved ${fmt.num(r.skus)} SKUs (${fmt.num(r.sold_out)} sold out) as ${r.file}.`, "ok"); redraw();
        } catch (e) { window.UI.toast(e.message, "err"); }
      };
      rd.readAsDataURL(f);
    });
    const up = h("div", { class: "sk-conn-o", "data-role": "owner" }, h("b", null, "Upload a stock file"), h("small", null, "CSV or Excel"),
      h("span", { class: "sk-conn-r" }, pick, fname), file);
    K.tip(up, `Any column names: it needs ${c.upload ? c.upload.needs : "a SKU and a stock column"}. Saved as inputs/stock.csv.`);
    // 2 link: a shared file that refreshes itself
    const url = h("input", { type: "url", placeholder: "https://docs.google.com/spreadsheets/d/…", "aria-label": "Link to the stock file", class: "sk-url" });
    const go = h("button", { type: "button", class: "btn line sm" }, "Link");
    go.addEventListener("click", async () => {
      go.disabled = true;
      try {
        const r = await ctx.api("/api/desk/catalog-stock/link", { method: "POST", body: { url: url.value.trim() } });
        window.UI.toast(`Linked: ${fmt.num(r.skus)} SKUs. Read again every night.`, "ok"); redraw();
      } catch (e) { window.UI.toast(e.message, "err"); go.disabled = false; }
    });
    const ln = h("div", { class: "sk-conn-o", "data-role": "owner" }, h("b", null, "Link a shared file"), h("small", null, "refreshes itself"), h("span", { class: "sk-conn-r" }, url, go));
    K.tip(ln, (c.link && c.link.hint) || "A Google Sheet or any https CSV.");
    // 3 store: Shopify or WooCommerce, keys only in .env
    const routes = c.store || [];
    const sel = h("select", { "aria-label": "Store" }, routes.map((r) => h("option", { value: r.route }, r.label)));
    const dom = h("input", { type: "text", placeholder: "yourshop.myshopify.com", "aria-label": "Shop address", class: "sk-url" });
    const keys = h("small", { class: "sk-keys" });
    const showKeys = () => {
      const r = routes.find((x) => x.route === sel.value);
      keys.textContent = r ? `Keys go in ${r.env_file} only: ${r.keys.map((k) => k.name + (k.set ? " (set)" : "")).join(", ")}` : "";
    };
    sel.addEventListener("change", showKeys);
    showKeys();
    const st = h("button", { type: "button", class: "btn line sm" }, "Connect");
    st.addEventListener("click", async () => {
      st.disabled = true;
      try {
        const r = await ctx.api("/api/desk/catalog-stock/store", { method: "POST", body: { route: sel.value, domain: dom.value.trim() } });
        const miss = (r.env || []).filter((k) => !k.set).map((k) => k.name);
        window.UI.toast(miss.length ? `Saved. Now put ${miss.join(", ")} in ${r.env_file}, then Pull stock now.` : "Connected. Pull stock now on this screen.", "ok"); redraw();
      } catch (e) { window.UI.toast(e.message, "err"); st.disabled = false; }
    });
    const so = h("div", { class: "sk-conn-o", "data-role": "owner" }, h("b", null, "Connect the store"), h("small", null, "read only"), h("span", { class: "sk-conn-r" }, sel, dom, st), keys);
    wrap.append(up, ln, so);
    return wrap;
  }

  /** true once the nightly pull has read which products the catalogue ads showed (a delivery window exists) */
  function catalogRead(d) {
    return !!(d.window && d.window.from);
  }

  function catalogHeadline(d, hide, back, ads, ctx, redraw) {
    const pl = (n, w) => `${fmt.num(n)} ${w}${n === 1 ? "" : "s"}`;
    let text = "", verdict = "neutral", act = null;
    if (hide.length) {
      verdict = "bad";
      text = `${fmt.inr(d.spend_week || 0)} a week goes to ${pl(hide.length, "sold-out product")} that Meta still shows.`;
      act = { label: `Hide ${hide.length}`, onClick: () => confirmApply(ctx, d, "hide", hide, redraw) };
    } else if (ads.length) {
      verdict = "bad";
      text = `${fmt.inr(d.ads_spend_week || 0)} a week goes to ${pl(ads.length, "ad")} whose page is sold out.`;
    } else if (back.length) {
      verdict = "attention";
      text = `${pl(back.length, "product")} the agent hid ${back.length === 1 ? "is" : "are"} back in stock.`;
      act = { label: `Show again ${back.length}`, onClick: () => confirmApply(ctx, d, "show", back, redraw) };
    } else if (d.has_catalogue && !catalogRead(d)) {
      text = "Your catalogue ads have not been read yet. The next Meta data pull reads them.";
    } else if (d.has_catalogue) {
      verdict = "good";
      text = "Nothing sold out is being advertised.";
    }
    if (!text) return null;
    const btn = act ? h("button", { type: "button", class: "k-hd-act", "data-role": "owner", onclick: act.onClick }, act.label) : null;
    return h("div", { class: ["k-headline", "k-" + verdict, "sk-cat-hd"] },
      h("i", { class: "k-hd-dot", "aria-hidden": "true" }), h("p", { class: "k-hd-text" }, text), btn);
  }

  function fillCatalog(box, sub, d, ctx, redraw) {
    box.replaceChildren();
    const hide = d.hide || [], back = d.restore || [], ads = d.ads || [];
    sub.textContent = d.count ? `${d.count} · ${fmt.inr(d.spend_week)}/week` : (d.mode && d.mode.dry_run ? "dry run" : "");
    // the one-sentence verdict first, like every screen's headline strip (K.takeaway's k-headline)
    const lead = catalogHeadline(d, hide, back, ads, ctx, redraw);
    if (lead) box.append(lead);
    box.append(K.stats([
      { label: "Sold out, still shown", value: fmt.num(d.count || 0), help: "Catalogue products that are sold out (your stock or the product page) while Meta still shows them as in stock." },
      { label: "Spend a week", value: fmt.inr(d.spend_week || 0), sub: `${fmt.inr(d.spend_day || 0)}/day`, help: `Last ${(d.window && d.window.days) || 7} days of catalogue spend on those products.` },
      { label: "Ads to sold-out pages", value: fmt.num(d.ads_count || 0), sub: d.ads_count ? `${fmt.inr(d.ads_spend_week || 0)}/week` : null },
      { label: "Back in stock", value: fmt.num(back.length), help: "Products the agent hid that are in stock again." },
    ]));
    const tools = h("div", { class: "sk-cat-tools" });
    if (hide.length) {
      const b = h("button", { type: "button", class: "btn line sm", "data-role": "owner" }, `Hide ${hide.length}`);
      b.addEventListener("click", () => confirmApply(ctx, d, "hide", hide, redraw));
      tools.append(b);
    }
    if (back.length) {
      const b = h("button", { type: "button", class: "btn line sm", "data-role": "owner" }, `Show again ${back.length}`);
      b.addEventListener("click", () => confirmApply(ctx, d, "show", back, redraw));
      tools.append(b);
    }
    if (d.has_catalogue || ads.length) {
      const ck = h("button", { type: "button", class: "btn text sm", "data-role": "owner" }, "Check pages now");
      K.tip(ck, "Read the product pages of the products and ads that spent this week now (the nightly run does it anyway).");
      ck.addEventListener("click", async () => {
        ck.disabled = true;
        try { const r = await ctx.api("/api/desk/catalog-stock/check", { method: "POST", body: {} }); window.UI.toast(`Read ${fmt.num(r.read || 0)} pages.`, "ok"); redraw(); }
        catch (e) { window.UI.toast(e.message, "err"); ck.disabled = false; }
      });
      tools.append(ck);
    }
    if (d.has_catalogue && d.auto) {
      const cb = h("input", { type: "checkbox", checked: !!d.auto.on, "aria-label": d.auto.label });
      cb.addEventListener("change", async () => {
        cb.disabled = true;
        try {
          await ctx.api("/api/desk/catalog-stock/auto", { method: "POST", body: { on: cb.checked } });
          window.UI.toast(cb.checked ? "On: every night it hides sold-out products and shows them again when back." : "Off: nothing changes without your click.", "ok");
        } catch (e) { cb.checked = !cb.checked; window.UI.toast(e.message, "err"); }
        cb.disabled = false;
      });
      const lab = h("label", { class: "sk-auto", "data-role": "owner" }, cb, " ", d.auto.label);
      K.tip(lab, { body: "Off by default. When on, the nightly run hides sold-out products and shows the ones it hid again when back in stock, and logs a ticket each time.", more: "catalog-auto" });
      tools.append(lab);
    }
    if (tools.childElementCount) box.append(tools);
    if (hide.length) box.append(productTable(hide, false));
    if (back.length) box.append(h("h4", { class: "sk-cat-h" }, "Back in stock"), productTable(back, true));
    if (ads.length) {
      box.append(h("h4", { class: "sk-cat-h" }, "Ads to sold-out pages"), h("div", { class: "sk-tw" }, h("table", { class: "led" },
        h("thead", null, h("tr", null, ["Ad", "Sold out per", "Spend 7d", ""].map((c, i) => h("th", { scope: "col", class: i === 2 ? "n" : null }, c)))),
        h("tbody", null, ads.slice(0, 30).map((a) => {
          const p = h("button", { type: "button", class: "btn line sm", "data-role": "owner" }, "Pause ad");
          p.addEventListener("click", async () => {
            p.disabled = true;
            try {
              const t = await ctx.api("/api/controls", { method: "POST", body: { level: "ad", entity_id: a.ad_id, action: "pause", why: "Its page is sold out" } });
              window.UI.toast(t.result || "Done", t.status === "failed" ? "err" : "ok");
            } catch (e) { window.UI.toast(e.message, "err"); p.disabled = false; }
          });
          return h("tr", null, h("td", { "data-label": "Ad" }, h("b", null, a.ad_name || a.ad_id), a.url ? h("small", null, a.url.replace(/^https:\/\//, "").slice(0, 60)) : null),
            h("td", { "data-label": "Sold out per" }, srcEl(a)), h("td", { class: "n", "data-label": "Spend 7d" }, fmt.inr(a.spend_7d)), h("td", null, p));
        })))));
    }
    if (!hide.length && !back.length && !ads.length) {
      const e = h("div");
      const read = catalogRead(d) || (d.checked && (d.checked.page || d.checked.store));
      K.emptyState(e, { art: "calm", title: !d.has_catalogue ? "No catalogue ads seen yet"
        : read ? "Nothing sold out is being advertised" : "Catalogue not read yet" });
      box.append(e);
    }
    if (d.connect) {
      const note = h("p", { class: "sk-cat-note" }, "Verdicts come from product pages and Meta's catalogue. Connect your stock to make them exact:");
      K.tip(note, { body: d.note || "", more: "stock-connect" });
      box.append(note, connectBox(d, ctx, redraw));
    }
  }

  function draw(el, d, ctx) {
    el.replaceChildren();
    el.classList.add("sk-scr");
    const redraw = () => render(el, ctx);
    if (!d.configured) { K.layout(el, "stock-empty", [catalogCard(ctx, redraw), emptyView(d, ctx)], { edit: false }); return; }
    let pull = null;
    if (d.route !== "csv") pull = async (e) => {
      const b = e && e.currentTarget; if (b) b.disabled = true;
      try { const r = await ctx.api("/api/stock/pull", { method: "POST", body: {} }); window.UI.toast(`Read ${r.skus || 0} SKUs into ${r.file || "inputs/stock.csv"}.`, "ok"); render(el, ctx); }
      catch (err) { window.UI.toast(err.message, "err"); if (b) b.disabled = false; }
    };
    el.append(header(d, pull));
    const ads = adsCard(d);
    K.layout(el, "stock", [catalogCard(ctx, redraw), leadCard(d), mixCard(d), coverCard(d), marginCard(d), proposalsCard(d, ctx), productsCard(d), ads, setsCard(d, ads ? 4 : 12)].filter(Boolean));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "stock", label: "Stock", icon: ICON, render, about: ABOUT, keywords: "inventory sold out stock cover overstock margin product set catalogue" });
})();
