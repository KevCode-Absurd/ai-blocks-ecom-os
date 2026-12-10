/* Profit to Meta: send each paid order's real profit to Meta as AIB_GrossProfit, off until the owner turns it on.
   Linear direction (28 Nov), on the kit (kit.js):
   1. Metric header: value that would be sent (7 days, sparkline), share of revenue, orders priced, checks passed, route;
      one status label (On / Ready / n of 4 checks). The guide opens from the header.
   2. The 4-step gate track (keys, dry run, Purchase untouched, test event) with its buttons: Run the dry run (editor),
      Send a test event (owner); and the switch card (Off by default; owner only; on only when every check passes).
   3. The payload waterfall for one recent order (price -> tax -> product cost -> shipping -> fees -> losses -> value
      sent), the exact event in a drawer; value sent vs revenue per day (line); orders by cost tier (donut).
   4. Losses counted (link to Costs), the route (this computer or the Cloudflare worker) with its setup steps,
      the sent log / errors / switch history once there are any, and how to use the events in Meta.
   Explanations sit behind (i) and hovers. Reads GET /api/capi and /api/capi/guide.
   Writes POST /api/capi/switch | route | dry_run | test_send. Prefix cap-. */
(() => {
  "use strict";
  const UI = window.UI;
  const { h, fmt } = UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 17l5-5 4 4 7-8"/><path d="M15 8h5v5"/><circle cx="5" cy="20" r="1"/></svg>';
  const TIER = { POAS_EXACT: ["Exact cost", "good"], POAS_ESTIMATED: ["Estimated cost", "neutral"], ROAS_MER_FALLBACK: ["No cost: not sent", "bad"] };
  const GATE = { keys: "Keys added", dry_run: "Dry run", purchase: "Purchase untouched", test_event: "Test event" };
  const GATE_HELP = { keys: "The Meta dataset and its token. Set up adds them; values are never shown here.",
    dry_run: "Prices the last 7 days of orders without sending anything.", purchase: "Your store's own Purchase event is never changed.",
    test_event: "One test event that Meta confirms it received." };
  const when = (s) => (s ? `${fmt.date(String(s).slice(0, 10))} ${String(s).slice(11, 16)}` : "");
  const st = { sample: 0 };

  function money(cur, full) {
    if (!cur || cur === "INR") return (v, o) => (full ? fmt.inrFull(v, o) : fmt.inr(v, o));
    let f;
    try { f = new Intl.NumberFormat(undefined, { style: "currency", currency: cur, maximumFractionDigits: 0 }); } catch (e) { f = null; }
    return (v, o) => { const n = +v || 0, s = o && o.sign && n > 0 ? "+" : ""; return s + (f ? f.format(n) : `${cur} ${Math.round(n)}`); };
  }

  function render(el, ctx) {
    el.classList.add("cap");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/capi").then((d) => draw(el, d, ctx),
      (e) => { el.replaceChildren(); K.emptyState(el, { art: "plug", title: "Could not read Profit to Meta", action: { label: "Try again", onClick: () => render(el, ctx) } }); console.warn(e); });
  }
  const post = (ctx, path, body) => ctx.api("/api/capi/" + path, { method: "POST", body: body || {} });

  /* ------------------------------------------------------------ 1. the metric header */
  function header(d) {
    const T = d.totals, M = money(d.currency), G = d.gates.items, pass = G.filter((g) => g.ok).length, tiers = d.tiers || {};
    const days = d.days || [], dr = d.gate_dry_run;
    const priced = T ? T.orders - (tiers.ROAS_MER_FALLBACK || 0) : null;
    const notes = [...(dr && dr.problems ? dr.problems : []), ...(d.send && d.route === "batch" && d.agent_on === false ? ["The always-on agent is off: nothing is sent"] : [])];
    return K.takeaway({
      verdict: d.send ? "good" : d.gates.ready ? "attention" : "neutral",
      status: d.send ? "On" : d.gates.ready ? "Ready to turn on" : `Off · ${pass} of ${G.length} checks`,
      say: d.send ? `On since ${when((d.state || {}).turned_on_at) || "—"}${(d.state || {}).turned_on_by ? `, by ${d.state.turned_on_by}` : ""}.` : "Off. Nothing is sent to Meta.",
      notes,
      numbers: [
        T ? { id: "cap-val", label: "Value, 7 days", num: T.value, fmt: (v) => M(v), sub: `${fmt.num(T.orders)} orders`,
          spark: days.map((x) => x.value), labels: days.map((x) => x.day), sparkFmt: (v) => M(v),
          help: "The profit value that would be sent for the last 7 days of paid orders." }
          : { id: "cap-val", label: "Value, 7 days", value: "—", sub: "no orders" },
        { id: "cap-share", label: "Of revenue", value: T && T.share != null ? fmt.pct(T.share) : "—", sub: T ? `on ${M(T.revenue)}` : null,
          help: "Value sent as a share of revenue. Revenue is what the Purchase event already sends." },
        { id: "cap-priced", label: "Orders priced", value: T ? `${fmt.num(priced)}/${fmt.num(T.orders)}` : "—", sub: `${tiers.POAS_EXACT || 0} exact cost`,
          help: `Orders with a product cost: exact ${tiers.POAS_EXACT || 0}, estimated ${tiers.POAS_ESTIMATED || 0}, none ${tiers.ROAS_MER_FALLBACK || 0} (not sent).` },
        { id: "cap-checks", label: "Safety checks", value: `${pass}/${G.length}`, sub: d.gates.ready ? "all pass" : `${G.length - pass} to do`,
          help: "All four must pass before the switch can go on. Redo a dry run or test older than 7 days." },
        { id: "cap-route", label: "Route", value: d.route === "batch" ? "Local" : "Worker", sub: d.route === "batch" ? "this computer" : "Cloudflare",
          help: "Which side sends the events. Change it under Route." },
      ],
      action: { label: "Read the guide", onClick: openGuide }, tools: [useCard()],
      more: { title: "How the value is worked out", body: (b) => b.append(
        h("section", { class: "dr-sec" }, h("h3", null, "Why profit"), h("p", null, "Profit, not revenue, points Meta at orders that make money.")),
        h("section", { class: "dr-sec" }, h("h3", null, "The value"), h("ul", null, h("li", null, "Price paid, minus tax, product, shipping, fees and losses."),
          h("li", null, "An order at a loss sends 0."))),
        h("section", { class: "dr-sec" }, h("h3", null, "Separate events ", K.help(`Sent per paid order: ${(d.events || []).join(" and ")}.`)),
          h("p", null, "Your store's Purchase event is never touched."))) },
    });
  }

  /* ------------------------------------------------------------ 2a. the gate track */
  function gatesCard(d, ctx, reload) {
    const G = d.gates.items, pass = G.filter((g) => g.ok).length;
    const dryBtn = h("button", { type: "button", class: "btn line sm", "data-role": "editor" }, "Run the dry run");
    dryBtn.addEventListener("click", async () => {
      dryBtn.disabled = true;
      try {
        const r = await post(ctx, "dry_run");
        UI.toast(r.passed ? `Dry run passed on ${r.orders} orders.` : "Dry run found problems: " + r.problems.join("; "), r.passed ? "ok" : "warn");
        reload();
      } catch (e) { UI.toast(e.message, "err"); dryBtn.disabled = false; }
    });
    const code = h("input", { class: "field sm", type: "text", placeholder: "TEST12345", "aria-label": "Test event code", maxlength: "40", "data-role": "owner" });
    const testBtn = h("button", { type: "button", class: "btn primary sm", "data-role": "owner" }, "Send a test event");
    if (!d.keys.dataset || !d.keys.token) { testBtn.disabled = true; testBtn.title = "Set up the keys first"; }
    testBtn.addEventListener("click", async () => {
      testBtn.disabled = true;
      try {
        const r = await post(ctx, "test_send", { code: code.value.trim() });
        UI.toast(r.ok ? "Meta got the test event: see Events Manager, Test events." : "Meta refused it: " + r.error, r.ok ? "ok" : "err");
        reload();
      } catch (e) { UI.toast(e.message, "err"); testBtn.disabled = false; }
    });
    K.tip(code, `The code from Events Manager, Test events.${d.keys.test_code ? " Leave empty to use the saved one." : ""}`);
    const dr = d.gate_dry_run;
    const extra = {
      keys: (g) => K.setup.button("capi", g.ok ? { label: "Edit", kind: "line", onDone: reload } : { onDone: reload }),
      dry_run: () => h("div", { class: "cap-ga" }, dryBtn, dr ? h("small", { class: "num" }, `${fmt.date(String(dr.at).slice(0, 10))} · ${dr.orders} orders`) : null),
      test_event: () => h("div", { class: "cap-ga" }, code, testBtn),
    };
    const firstTodo = G.findIndex((g) => !g.ok);
    const steps = G.map((g, i) => {
      // the keys check's own detail names the missing env keys: never on screen, so it gets the plain line instead
      const tip = g.id === "keys" ? GATE_HELP.keys : [GATE_HELP[g.id], g.detail].filter(Boolean).join(" ");
      const li = h("li", { class: ["cap-g", g.ok ? "ok" : "no", i === firstTodo && "next"] },
        h("span", { class: "cap-gn", "aria-hidden": "true" }, g.ok ? "✓" : String(i + 1)),
        h("span", { class: "cap-gt" }, h("b", null, GATE[g.id] || g.label, " ", K.help({ title: GATE[g.id] || g.label, body: tip })), h("small", null, g.ok ? "Done" : "To do")),
        extra[g.id] ? extra[g.id](g) : null);
      return li;
    });
    return K.card({ id: "gates", title: "Safety checks", span: 8, hero: true, sub: `${pass}/${G.length} pass`,
      help: "All four must pass, in order, before the switch can go on. Redo a dry run or test older than 7 days.",
      body: (b) => {
        b.append(h("ol", { class: "cap-track", style: { "--n": G.length } }, steps));
        if (dr) {
          const row = h("div", { class: "cap-dr", tabindex: "0" }, h("span", { class: "cap-drl" }, "Last dry run"),
            ...Object.entries(dr.tiers || {}).filter(([, n]) => n).map(([k, n]) => K.chip(`${(TIER[k] || [k])[0]} ${n}`, (TIER[k] || [])[1] || "neutral")),
            K.chip(`${dr.negative_profit_orders || 0} at a loss`, "neutral"),
            K.chip(`${dr.no_customer_data || 0} no customer data`, dr.no_customer_data ? "attention" : "neutral"));
          K.tip(row, { title: dr.passed ? "Dry run passed" : "Dry run problems", body: (dr.problems || []).join(" · ") || "No problems. An order at a loss is sent as 0." });
          b.append(row);
        }
      } });
  }

  /* ------------------------------------------------------------ 2b. the switch */
  function switchCard(d, ctx, reload) {
    const ready = d.gates.ready, S = d.state || {};
    const sw = h("span", { class: "cap-sw", "data-role": "owner" });
    const t = UI.charts.toggle(sw, { on: d.send, label: d.send ? "On" : "Off", onChange: (on) => flip(on) });
    t.input.setAttribute("aria-label", "Profit to Meta: " + (d.send ? "on" : "off"));
    t.input.dataset.role = "owner";
    if (!d.send && !ready) { t.input.disabled = true; sw.title = "Finish the safety checks first"; }
    async function flip(on) {
      if (on) {
        t.set(false);
        UI.modal({
          title: "Turn on Profit to Meta?",
          body(b) {
            b.append(h("p", null, "Every paid order's profit goes to Meta as its own event. ",
              K.help("A first order also sends a new-customer event. Your store's own Purchase event stays exactly as it is.")),
            h("p", null, d.route === "batch" ? "This computer sends them every few minutes." : "The Cloudflare worker sends them. ",
              d.route === "batch" ? null : K.help("Turn the worker's dry run off and deploy it. The guide has the steps.")),
            h("p", { class: "muted" }, "Logged with your name. Turn it off any time."));
          },
          actions: [{ label: "Cancel" }, { label: "Turn on", kind: "primary", onClick: async () => {
            try { await post(ctx, "switch", { on: true }); UI.toast("Profit to Meta is on.", "ok"); reload(); }
            catch (e) { UI.toast(e.message, "err"); }
          } }],
        });
        return;
      }
      try { await post(ctx, "switch", { on: false }); UI.toast("Profit to Meta is off. Nothing more is sent.", "ok"); reload(); }
      catch (e) { UI.toast(e.message, "err"); t.set(true); }
    }
    const row = (k, v) => h("div", { class: "cap-kv" }, h("span", null, k), h("b", null, v));
    return K.card({ id: "switch", title: "Switch", span: 4, sub: d.send ? "sending" : "nothing sent",
      help: "Off by default. Only the owner can turn it on, after every safety check passes. Logged with your name.",
      body: (b) => b.append(
        h("div", { class: ["cap-big", d.send ? "on" : "off"] }, sw),
        h("div", { class: "cap-kvs" },
          row("State", d.send ? "On" : ready ? "Off · ready" : "Off · checks to do"),
          row("Route", d.route === "batch" ? "This computer" : "Cloudflare worker"),
          d.send ? row("Since", when(S.turned_on_at) || "—") : null,
          d.send && S.turned_on_by ? row("By", S.turned_on_by) : null,
          d.send && d.route === "batch" ? row("Always-on agent", d.agent_on === false ? "Off: nothing sent" : "On") : null)) });
  }

  /* ------------------------------------------------------------ 3a. the payload waterfall */
  const SHORT = [[/^price/i, "Price"], [/^tax/i, "Tax"], [/^product/i, "Product"], [/^ship/i, "Shipping"], [/fee/i, "Fees"],
    [/cod/i, "Failed COD"], [/^return/i, "Returns"], [/chargeback/i, "Chargebacks"], [/refund/i, "Refunds"]];
  const short = (l) => (SHORT.find(([re]) => re.test(l)) || [null, l])[1];
  function payloadCard(d) {
    const S = d.samples || [], M = money(d.currency), box = h("div");
    const card = K.card({ id: "payload", title: "What one order sends", span: 8, body: box, sub: " ",
      help: "One recent paid order: price paid, minus tax, product, shipping, fees and losses. The last bar is sent. Customer data goes hashed.",
      tools: S.length > 1 ? [K.seg(S.map((s, i) => ({ value: String(i), label: M(s.parts[0] ? s.parts[0].v : 0) })), String(Math.min(st.sample, S.length - 1)),
        (v) => { st.sample = +v; draw(); }, { small: true, label: "Order" }).el] : null });
    if (!S.length) { K.emptyState(box, { art: "box", title: "No paid orders in the last 7 days", action: { label: "Open Costs", href: "#costs" } }); return card; }
    const foot = h("div", { class: "cap-pf" });
    function draw() {
      const s = S[Math.min(st.sample, S.length - 1)], tier = TIER[s.tier] || [s.tier, "neutral"];
      const steps = s.parts.map((p, i) => (i === 0 ? { label: short(p.label), value: p.v, total: true, note: p.label }
        : Math.abs(p.v) >= 0.5 ? { label: short(p.label), value: p.v, note: p.label } : null)).filter(Boolean);
      if (s.value == null) steps.push({ label: "Not sent", value: 0, total: true, note: String(s.skipped || "not sent").replace(/_/g, " ") });
      else if (s.gross_profit < 0) steps.push({ label: "Profit", value: s.gross_profit, total: true, note: "gross profit" }, { label: "Value sent", value: 0, total: true, note: "a loss sends 0" });
      else steps.push({ label: "Value sent", value: s.value, total: true, note: s.events.join(" + ") });
      const sub = card.querySelector(".k-sub");
      if (sub) sub.textContent = `${fmt.date(s.at)} · ${s.payment === "cod" ? "COD" : "Prepaid"}`;
      K.charts.waterfall(box, steps, { fmt: (v) => M(v, { sign: true }), height: 260, label: "From the price paid to the value sent, one order" });
      foot.replaceChildren(K.chip(tier[0], tier[1]), h("span", { class: "cap-pv num" }, s.value == null ? "not sent" : `${M(s.value)} sent`),
        h("span", { class: "grow" }),
        s.payload ? K.details({ title: "The event, as sent", sub: s.order_id, body: (b) => b.append(h("pre", { class: "cap-raw" }, JSON.stringify(s.payload, null, 1))) }, "The event") : null);
      box.append(foot);
    }
    draw();
    return card;
  }

  /* ------------------------------------------------------------ 3b. value vs revenue per day */
  function trendCard(d) {
    const rows = d.days || [], M = money(d.currency), box = h("div");
    const card = K.card({ id: "days", title: "Value vs revenue", span: 4, body: box, sub: d.totals && d.totals.share != null ? `${fmt.pct(d.totals.share)} of revenue` : null,
      help: "Grey: revenue, what Purchase already sends. Solid: the profit value that would be sent. Last 7 days." });
    if (!rows.length) { K.emptyState(box, { art: "chart", title: "No orders in the last 7 days" }); return card; }
    UI.charts.line(box, [
      { name: "Revenue", color: "var(--s4)", points: rows.map((r) => ({ x: r.day, y: r.revenue })) },
      { name: "Value sent", color: "var(--c1)", area: true, points: rows.map((r) => ({ x: r.day, y: Math.max(0, r.value) })) }],
    { yFmt: (v) => M(v), height: 230, label: "Revenue and profit value sent per day", legend: true, dualAxis: false });
    return card;
  }

  /* ------------------------------------------------------------ 3c. cost tiers */
  function tierCard(d) {
    const t = d.tiers || {}, box = h("div", { class: "cap-donut" });
    const n = (t.POAS_EXACT || 0) + (t.POAS_ESTIMATED || 0) + (t.ROAS_MER_FALLBACK || 0);
    const card = K.card({ id: "tiers", title: "Orders by cost", span: 4, body: box,
      help: "Exact: real product costs. Estimated: category margins. No cost: nothing is sent. Last 7 days." });
    if (!n) { K.emptyState(box, { art: "chart", title: "No orders yet" }); return card; }
    K.charts.donut(box, [{ name: "Exact cost", value: t.POAS_EXACT || 0, color: "var(--c1)" }, { name: "Estimated", value: t.POAS_ESTIMATED || 0, color: "var(--s4)" },
      { name: "No cost", value: t.ROAS_MER_FALLBACK || 0, color: "var(--neg)" }], { center: fmt.pct((t.POAS_EXACT || 0) / n).replace(/\.\d+%/, "%"), sub: "exact", size: 116, label: "Orders by cost tier" });
    return card;
  }

  /* ------------------------------------------------------------ 4a. losses counted */
  function lossesCard(d) {
    const on = d.losses || [], off = d.losses_off || [];
    const li = (name, yes) => h("li", null, h("i", { class: ["cap-dot", yes ? "ok" : "off"], role: "img", "aria-label": yes ? "counted" : "not counted" }), h("span", null, name), h("small", null, yes ? "counted" : "off"));
    return K.card({ id: "losses", title: "Losses counted", span: 4, sub: `${on.length} of ${on.length + off.length}`,
      help: "Losses after the sale that come off each order's value. Change them in Costs.",
      tools: [h("a", { class: "btn line sm", href: "#costs" }, "Costs")],
      body: h("ul", { class: "cap-ll" }, on.map((x) => li(x.label, true)), off.map((x) => li(x, false))) });
  }

  /* ------------------------------------------------------------ 4b. route and setup */
  const STEPS = {
    batch: [
      ["Nothing to install", "This computer sends about every 5 minutes.", null],
      ["Add the keys", "Set up adds the Meta dataset and its token.", "keys"],
      ["Dry run and test event", "Run both under Safety checks.", "gates"],
      ["Turn the switch on", "Orders from that day on are sent. Older ones never are.", null],
      ["Keep orders fresh", "Events go out after the nightly sync. Meta takes events up to 7 days old.", null],
    ],
    worker: [
      ["Build the cost file", "Build it now and again each week. The guide has the steps.", "config"],
      ["Cloudflare storage", "Make a free Cloudflare account and the worker's storage.", null],
      ["Upload the cost file", "Put the cost file in the worker's storage.", null],
      ["Secrets and deploy", "Add the worker's secrets, then deploy it.", null],
      ["Store webhook", "Send each paid order from your store to the worker.", null],
      ["Test, then turn on", "Send a test event, then turn the switch on here.", null],
    ],
  };
  const ROUTE_WHY = { batch: "Works for any store. No browser data, so matching uses hashed email, phone or customer id.",
    worker: "Best match quality: the webhook carries browser data. Free on Cloudflare for most stores." };
  function routeCard(d, ctx, reload) {
    const pick = h("div", { "data-role": "owner" }), box = h("div");
    const done = { keys: d.keys.dataset && d.keys.token, gates: d.gates.ready, config: d.worker_config };
    const paint = (r) => {
      box.replaceChildren(h("ol", { class: "cap-steps" }, STEPS[r].map(([t, x, k]) => {
        const li = h("li", { tabindex: "0" }, k ? h("i", { class: ["cap-dot", done[k] ? "ok" : "no"], role: "img", "aria-label": done[k] ? "done" : "not done yet" }) : h("i", { class: "cap-dot off", "aria-hidden": "true" }), h("span", null, t),
          k === "keys" && !done.keys ? K.setup.button("capi", { onDone: reload }) : null);
        K.tip(li, { title: t, body: x });
        return li;
      })), h("div", { class: "cap-rf" }, h("span", { class: "muted" }, r === "batch" ? "This computer " : "Cloudflare worker ", K.help(ROUTE_WHY[r])),
        h("button", { type: "button", class: "btn text sm", onclick: openGuide }, "Guide")));
    };
    UI.charts.segmented(pick, [{ value: "batch", label: "This computer" }, { value: "worker", label: "Worker" }], d.route, async (v) => {
      paint(v);
      if (v === d.route) return;
      try { await post(ctx, "route", { route: v }); UI.toast(v === "batch" ? "This computer will send the events." : "The worker will send the events; this computer will not.", "ok"); reload(); }
      catch (e) { UI.toast(e.message, "err"); }
    }, { small: true, label: "Route" });
    paint(d.route);
    return K.card({ id: "route", title: "Route", span: 4, tools: [pick], body: box,
      help: "How events reach Meta. Pick one, never both. Hover a step for what to do." });
  }

  /* ------------------------------------------------------------ 4c. logs */
  function logsCard(d) {
    const M = money(d.currency);
    const sent = d.sent || [], errs = d.errors || [], sw = d.switch_log || [];
    if (!sent.length && !errs.length && !sw.length && !d.send) return null;
    const lr = (d.state || {}).last_run;
    const box = h("div");
    const card = K.card({ id: "logs", title: "Sent log", span: 12, body: box,
      sub: lr ? `last run ${when(lr.at)} · ${lr.sent || 0} sent · ${lr.already_sent || 0} already sent` : `${sent.length} sent`,
      help: "Every event Meta accepted, newest first. Test events never count as sent." });
    if (lr && lr.error) K.tip(card.querySelector(".k-sub"), lr.error);
    box.append(sent.length ? h("div", { class: "cap-tw" }, h("table", { class: "led" }, h("thead", null, h("tr", null, ["When", "Event", "Order", "Value", "Cost", ""].map((c, i) => h("th", { scope: "col", class: i === 3 ? "n" : null }, c)))),
      h("tbody", null, sent.slice(0, 30).map((x) => h("tr", null, h("td", { class: "num" }, when(x.at)), h("td", null, x.event_name),
        h("td", { class: "num" }, x.order_id), h("td", { class: "n" }, M(x.value)), h("td", null, (TIER[x.margin_tier] || [x.margin_tier])[0]),
        h("td", null, x.test ? K.chip("Test", "neutral") : "")))))) : K.emptyState(null, { art: "inbox", title: "Nothing sent yet" }));
    if (errs.length) box.append(h("h3", { class: "cap-h3" }, `Errors · ${errs.length}`), h("ul", { class: "cap-errs" }, errs.map((x) => h("li", null,
      h("span", { class: "num muted" }, when(x.at)), h("span", { class: "cap-st" }, h("i", { class: "cap-dot no" }), x.status ? `HTTP ${x.status}` : "Not sent"), h("span", null, x.error ? K.help(x.error) : null)))));
    if (sw.length) box.append(h("h3", { class: "cap-h3" }, "Switch history"), h("ul", { class: "cap-errs" }, sw.map((x) => h("li", null,
      h("span", { class: "num muted" }, when(x.at)), h("b", null, x.on === undefined ? `Route: ${x.route}` : x.on ? "Turned on" : "Turned off"), h("span", null, x.by || "")))));
    return card;
  }

  /* ------------------------------------------------------------ 4d. using it in Meta */
  function useCard() {
    const steps = [
      ["Check it arrives", "In Events Manager, the profit event shows beside Purchase. Match quality of 6 or more is good."],
      ["Report on it first", "Make a custom conversion on the profit event and add it as an Ads Manager column. Compare for two weeks."],
      ["Then test it", "Run a test campaign on that conversion, highest value, with its own budget of about 50 conversions a week."],
      ["When to switch", "Only when the test beats Purchase on profit after ads for 2 to 3 weeks. Move budget in steps."],
      ["What switching costs", "Learning restarts: about a week of shaky results. Never switch a scaling campaign or during a sale."],
    ];
    // a secondary how-to (PRD 25: one main thing per screen): behind a button in the header, opened in a drawer
    return K.details({ title: "Using the events in Meta", sub: "5 steps, all yours. Each change waits for your yes.",
      body: (b) => b.append(h("ol", { class: "cap-md" }, steps.map(([t, x]) => h("li", null, h("b", null, t), " ", K.help(x))))) }, "Using it in Meta");
  }

  /* ------------------------------------------------------------ the guide, in a drawer */
  function inline(s) {
    return UI.esc(s).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
  }
  function markdown(md) {
    const out = h("div", { class: "cap-md" });
    const lines = String(md).split(/\r?\n/);
    let list = null, code = null, table = null;
    const flush = () => { list = null; table = null; };
    for (const ln of lines) {
      if (ln.startsWith("```")) {
        if (code) { code = null; continue; }
        flush(); code = h("pre", null); out.append(code); continue;
      }
      if (code) { code.append(ln + "\n"); continue; }
      const m = ln.match(/^(#{1,3})\s+(.*)/);
      if (m) { flush(); out.append(h("h" + (m[1].length + 1), { html: inline(m[2]) })); continue; }
      if (/^\s*\|/.test(ln)) {
        if (/^\s*\|[\s:|-]+\|\s*$/.test(ln)) continue;
        const cells = ln.trim().replace(/^\||\|$/g, "").split("|");
        if (!table) { table = h("table", { class: "led wide" }); out.append(table); list = null; }
        table.append(h("tr", null, cells.map((c) => h("td", { html: inline(c.trim()) }))));
        continue;
      }
      const li = ln.match(/^\s*(?:[-*]|\d+\.)\s+(.*)/);
      if (li) {
        if (!list) { list = h(/^\s*\d/.test(ln) ? "ol" : "ul"); out.append(list); table = null; }
        list.append(h("li", { html: inline(li[1]) }));
        continue;
      }
      if (!ln.trim()) { flush(); continue; }
      flush();
      out.append(h("p", { html: inline(ln) }));
    }
    return out;
  }
  async function openGuide() {
    let g;
    try { g = await UI.api("/api/capi/guide"); } catch (e) { UI.toast(e.message, "err"); return; }
    UI.drawer({ title: "Profit to Meta: the guide", sub: g.path, width: "min(720px, 100vw)", body(b) { b.append(markdown(g.markdown)); } });
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    el.replaceChildren(header(d));
    K.layout(el, "capi", [gatesCard(d, ctx, reload), switchCard(d, ctx, reload), payloadCard(d), trendCard(d), tierCard(d), lossesCard(d),
      routeCard(d, ctx, reload), logsCard(d)].filter(Boolean));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "capi", label: "Profit to Meta", icon: ICON, render,
    keywords: "conversions api capi profit event gross profit poas value optimisation dataset worker test events",
    about: "Send each paid order's real profit to Meta, so it finds orders that make money. Off until you turn it on." });
})();
