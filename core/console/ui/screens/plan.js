/* Plan next (PRD-buyer-desk.md 5.4): what to launch next, from the whole account's history (the last 365 days), on
   all days, sale days or other days. Four blocks, each a ranked bar chart per dimension, the takeaway and "next":
   Who (audiences, funnel, age and gender, gender, regions), Where (placements), What (formats, lengths, angles,
   hooks, talent, shots, offers, production), How (CBO or ABO, ads per ad set, ad sets per campaign, launch budget,
   budget steps). Then what was never tried and how fast winners fade. The two briefs open from the header: the
   creative brief for the design team and the client brief, each with Copy, Download (.md) and Write with AI.
   Reads GET /api/desk/plan, /api/desk/plan/brief?kind=creative|client. Writes POST /api/desk/plan/brief {kind, ai} (editor).
   Styles: screens/plan.css (prefix pn-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4 3 6.5v13.5L9 17.5l6 2.5 6-2.5V4L15 6.5z"/><path d="M9 4v13.5M15 6.5V20"/></svg>';
  const SPARK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/></svg>';
  const ABOUT = "What to launch next, from the account's last 365 days: who to aim at, where to show, what to make and how to set it up. Sale days and other days can be read apart.";
  const HELP = {
    who: "Who buys: audience types, funnel stage, age, gender and regions, ranked by your goal metric. [[audiences]]",
    where: "Where the ads showed, and which placements to keep or leave out. [[placements]]",
    what: "What to make: formats, lengths, angles, hooks, talent, shots and offers that sold. [[creative-elements]]",
    how: "How to set it up: budget type, ads per ad set, launch budget and budget steps. [[structure]]",
  };
  const SHORT = { audiences: "Audience", funnel: "Funnel", age_gender: "Age", gender: "Gender", regions: "Region", placements: "Placement",
    formats: "Format", lengths: "Length", angle: "Angle", hook_type: "Hook", talent: "Talent", v2_shot_type: "Shot", model_product: "Model or product",
    offer_type: "Offer", production: "Production", budget_level: "CBO or ABO", ads_per_adset: "Ads per ad set", adsets_per_campaign: "Ad sets",
    launch_budget: "Launch budget", scale_step: "Budget step" };
  const CONF = { strong: "Strong", likely: "Likely", early: "Early" };
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const S = { el: null, ctx: null, period: "all", token: 0, redraw: [] };

  const x2 = (v) => (ok(v) ? (+v).toFixed(2) + "×" : "—");
  function mfmt(metric) {
    if (metric === "cpa") return (v) => (ok(v) ? fmt.inr(v) : "—");
    if (metric === "held_share" || metric === "share") return (v) => (ok(v) ? fmt.pct(v) : "—");
    return x2;
  }
  const metricWord = (m) => ({ roas: "ROAS", poas: "POAS", cpa: "Cost per purchase", held_share: "Held ROAS", share: "Share of spend" }[m] || m);
  const better = (m, v, b) => ok(v) && ok(b) && (m === "cpa" ? +v < +b : +v > +b);

  /* ---------------------------------------------------------------- render */
  async function render(el, ctx) {
    S.el = el; S.ctx = ctx;
    const my = ++S.token;
    K.pageInfo({ title: "Plan next", body: ABOUT, more: "plan-next" });
    K.skeleton(el, "dashboard");
    let d;
    try { d = await ctx.api("/api/desk/plan"); } catch (e) {
      if (my !== S.token) return;
      el.replaceChildren();
      K.emptyState(el, { art: "chart", title: e.message || "The plan did not load.", action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    if (!d.periods[S.period]) S.period = "all";
    S.redraw = [];
    el.replaceChildren(header(d), periodBar(d));
    const blocks = Object.fromEntries((d.blocks || []).map((b) => [b.id, b]));
    const cards = [];
    if ((d.blueprints || []).length) cards.push(blueprintsCard(d));
    cards.push(...["who", "where", "what", "how"].filter((k) => blocks[k]).map((k) => blockCard(blocks[k], d)));
    if ((d.production_queue || []).length) cards.push(productionQueueCard(d));
    if (blocks.what) cards.push(gapsCard(blocks.what), fatigueCard(blocks.what, d));
    K.layout(el, "plan", cards);
  }

  function blueprintsCard(d) {
    const bps = d.blueprints || [];
    const loadBp = (bp) => {
      try { sessionStorage.setItem("aib-launch-blueprint", JSON.stringify(bp.launch_payload || {})); } catch (e) { /* private */ }
      location.hash = "#launch";
    };
    const grid = h("div", { class: "pn-bp-grid" }, bps.map((bp) => h("article", { class: "pn-bp" },
      h("div", { class: "pn-bp-h" },
        h("span", { class: "pn-bp-tag" }, bp.tag || "Blueprint"),
        bp.weekly_upside ? h("span", { class: "pn-bp-up num" }, `+${fmt.inr(Math.abs(bp.weekly_upside))}/wk`) : null),
      h("h3", { class: "pn-bp-t" }, bp.title),
      h("p", { class: "pn-bp-why" }, bp.why),
      h("dl", { class: "pn-bp-meta" },
        h("div", null, h("dt", null, "Audience"), h("dd", null, bp.audience)),
        h("div", null, h("dt", null, "Placements"), h("dd", null, bp.placements)),
        h("div", null, h("dt", null, "Creatives"), h("dd", null, bp.creative_spec)),
        h("div", null, h("dt", null, "Budget"), h("dd", { class: "num" }, `${fmt.inr(bp.daily_budget)}/day CBO`))),
      h("button", { type: "button", class: "btn primary sm pn-bp-go", onclick: () => loadBp(bp) }, "Load in Launch →"))));
    return K.card({ id: "pn-blueprints", title: "Ready-to-launch blueprints", sub: "Data-backed campaigns you can pre-fill into Launch Studio in one click", span: 12, body: grid });
  }

  function productionQueueCard(d) {
    const rows = d.production_queue || [];
    const tbl = h("div", { class: "pn-tw" }, h("table", { class: "t pn-tbl" },
      h("thead", null, h("tr", null, ["Deliverable", "Aspect ratio", "Qty / mo", "Winning hook", "Angle", "Shot", "Placements"].map((x) => h("th", null, x)))),
      h("tbody", null, rows.map((r) => h("tr", null,
        h("td", null, h("strong", null, r.deliverable)),
        h("td", { class: "num" }, r.aspect),
        h("td", { class: "num" }, `${r.qty} ads`),
        h("td", null, r.hook),
        h("td", null, r.angle),
        h("td", null, r.shot),
        h("td", { class: "muted" }, r.placement))))));
    return K.card({ id: "pn-queue", title: "Creative production queue", sub: "Exact formats, ratios, hooks & quantities to shoot/edit next", span: 12, body: tbl });
  }

  function header(d) {
    const n = d.numbers || {};
    const m = d.metric;
    const val = { id: "goal", label: metricWord(m), value: mfmt(m)(n.value), sub: m === "roas" ? "account" : `${x2(n.roas)} ROAS` };
    const btn = (kind, label) => {
      const b = h("button", { type: "button", class: "btn line sm pn-brief-btn" }, label);
      b.addEventListener("click", () => openBrief(kind, label));
      K.tip(b, kind === "creative" ? "What the design team should make next, with sizes per placement. [[creative-brief]]"
        : "What we see, what we'll do and what we need from the brand. [[client-brief]]");
      return b;
    };
    const fz = n.per_month ? { id: "per_month", label: "New creatives a month", value: fmt.num(n.per_month), sub: ok(n.life_days) ? `winners last ${n.life_days} days` : "",
      help: "Enough new ads to keep replacing winners as they fade, capped by what the budget can test." } : null;
    const hdText = [
      `${d.window.days}d playbook`,
      `${fmt.inr(n.spend)} spend`,
      n.per_month ? `${fmt.num(n.per_month)} new creatives/mo` : null,
    ].filter(Boolean).join(" · ");
    return K.takeaway({
      headline: { text: hdText, action: { label: "Draft in Launch", href: "#launch" } },
      verdict: "neutral", status: `Last ${d.window.days} days`, say: d.goal && d.goal.mode_line,
      numbers: [
        { id: "spend", label: K.term("spend"), value: fmt.inr(n.spend), sub: `${fmt.num(n.campaigns)} campaigns` },
        { id: "purchases", label: "Purchases", value: fmt.num(n.purchases), sub: ok(n.cpa) ? `${fmt.inr(n.cpa)} each` : "" },
        val, fz].filter(Boolean),
      tools: [btn("creative", "Creative brief"), btn("client", "Client brief")],
    });
  }

  function periodBar(d) {
    const opts = ["all", "sale", "non_sale"].filter((p) => d.periods[p]).map((p) => {
      const x = d.periods[p];
      return { value: p, label: (d.period_names && d.period_names[p]) || p, title: `${x.days} days, ${fmt.inr(x.spend)} spend` };
    });
    const bar = h("div", { class: "pn-bar" });
    if (opts.length > 1) {
      const seg = K.seg(opts, S.period, (v) => { S.period = v; S.redraw.forEach((f) => f()); }, { small: true, label: "Which days" });
      K.tip(seg.el, "Read the board on sale days or on other days, from the sales calendar. [[sale-vs-non-sale]]");
      bar.append(seg.el);
    }
    const conf = h("span", { class: "pn-key" }, "Strong, likely or early read");
    K.tip(conf, "How much data backs each bar: the same rule as the Analysis screen. [[confidence]]");
    bar.append(h("span", { class: "grow" }), conf);
    return bar;
  }

  /* ---------------------------------------------------------------- a block: dimension tabs, the chart, next */
  function blockCard(b, d) {
    const charts = b.charts || [];
    let cur = charts[0] ? charts[0].id : null;
    const take = h("p", { class: "pn-take" }, b.takeaway);
    const box = h("div", { class: "pn-chart" });
    const sub = h("p", { class: "pn-sub" });
    const extra = h("div", { class: "pn-extra" });
    const draw = () => {
      const ch = charts.find((c) => c.id === cur);
      if (!ch) { box.replaceChildren(h("p", { class: "pn-muted" }, "Not enough data yet.")); return; }
      ranked(box, ch, S.period, d);
      const p = ch.periods[S.period] ? S.period : "all";
      const fell = p !== S.period;
      sub.replaceChildren(...[ch.takeaway && p === "all" ? h("span", null, ch.takeaway) : null,
        fell ? h("span", { class: "pn-note" }, ch.note || "All days shown") : ch.note ? h("span", { class: "pn-note" }, ch.note) : null].filter(Boolean));
    };
    S.redraw.push(draw);
    const tools = [];
    if (charts.length > 1) {
      const sel = h("select", { class: "pn-dim", "aria-label": `${b.title}: which chart` },
        charts.map((c) => h("option", { value: c.id }, SHORT[c.id] || c.title)));
      sel.addEventListener("change", () => { cur = sel.value; draw(); });
      tools.push(sel);
    }
    const next = h("ol", { class: "pn-next", "aria-label": "What to do next" }, (b.next || []).map((t) => h("li", null, t)));
    if (b.id === "where") whereExtra(extra, b, d);
    if (b.id === "how") howExtra(extra, b);
    const card = K.card({ id: "pn-" + b.id, title: b.title, help: HELP[b.id], span: 6, tools, cls: "pn-card",
      body: (el) => el.append(take, extra, box, sub, (b.next || []).length ? h("h3", { class: "pn-h3" }, "Next") : null, next) });
    draw();
    return card;
  }

  function whereExtra(box, b, d) {
    const f = mfmt(d.metric);
    const chips = (list, word) => list.length ? h("div", { class: "pn-chips" }, h("span", { class: "pn-chl" }, word),
      list.map((x) => h("span", { class: "pn-chip" }, x.label, h("small", null, " " + f(x.value))))) : null;
    box.append(...[chips(b.include || [], "Keep"), chips(b.exclude || [], "Leave out")].filter(Boolean));
  }

  function howExtra(box, b) {
    if (!(b.facts || []).length) return;
    box.append(K.stats(b.facts.map((x) => ({ label: x.label, value: x.value, sub: x.sub }))));
  }

  /** Ranked bars: the goal metric per slice, the baseline as a line, thicker = more of the spend; the meta line says
      the read's confidence, how many campaigns and how much spend it rests on, and the money at stake a week. */
  function ranked(el, ch, period, d) {
    const p = ch.periods[period] || ch.periods.all || {};
    const metric = ch.metric;
    const f = mfmt(metric);
    const R = (p.items || []).filter((r) => ok(r.value));
    const base = p.baseline;
    el.replaceChildren();
    if (!R.length) { el.append(h("p", { class: "pn-muted" }, "Nothing to chart for these days.")); return; }
    const max = Math.max(1e-9, ...R.map((r) => +r.value), ok(base) ? +base : 0) * 1.04;
    const maxShare = Math.max(1e-9, ...R.map((r) => +r.share || 0));
    const list = h("div", { class: "pn-bars", role: "list", "aria-label": `${ch.title}: ${metricWord(metric)}` });
    for (const r of R) {
      const share = ok(r.share) && metric !== "share" ? +r.share : null;
      const thick = share === null ? 10 : Math.round(5 + 13 * Math.sqrt(share / maxShare));
      const hi = metric === "share" ? false : better(metric, r.value, base);
      const meta = [r.conf ? CONF[r.conf] : null,
        ok(r.camps) && r.camps ? `${fmt.num(r.camps)} campaign${r.camps === 1 ? "" : "s"}` : null,
        ok(r.spend) ? fmt.inr(r.spend) : null,
        metric === "held_share" && ok(r.n) ? `${r.n} clean of ${r.changes || r.n}` : null].filter(Boolean).join(" · ");
      const bar = h("i", { class: ["pn-b", hi && "hi"], style: { width: Math.max(0.5, (+r.value / max) * 100) + "%", height: thick + "px" } });
      const track = h("span", { class: "pn-t" }, bar, ok(base) ? h("i", { class: "pn-base", style: { left: (+base / max) * 100 + "%" }, "aria-hidden": "true" }) : null);
      const row = h("div", { class: ["pn-r", r.conf === "early" && "early"], role: "listitem", tabindex: "0",
        "aria-label": `${r.label}: ${f(r.value)}. ${meta}` },
        h("span", { class: "pn-l" }, h("span", { class: "pn-ln", title: r.label }, r.label), meta ? h("small", null, meta) : null),
        track, h("span", { class: "pn-v num" }, h("b", null, f(r.value)), share !== null ? h("small", null, fmt.pct(share)) : null));
      UI.hover(row, () => UI.tip.rows(r.label, [
        { value: f(r.value), color: hi ? "var(--violet)" : "var(--s4)", name: metricWord(metric) },
        share !== null ? { value: fmt.pct(share), name: "of spend" } : null,
        ok(r.n) && metric !== "held_share" && metric !== "share" ? { value: fmt.num(r.n), name: "purchases" } : null,
        ok(r.camps) ? { value: `From ${fmt.num(r.camps)} campaigns / ${fmt.inr(r.spend)} spend`, name: "" } : null,
        r.conf ? { value: CONF[r.conf], name: "read" } : null,
        ok(r.eff) && r.eff ? { value: `≈ ${fmt.inr(Math.abs(r.eff))} a week`, name: "at stake (an estimate)" } : null,
        ok(base) ? { value: f(base), name: metric === "held_share" ? "even" : "account", rule: true, color: "var(--text-2)" } : null].filter(Boolean)));
      list.append(row);
    }
    const legend = h("div", { class: "pn-legend" },
      ok(base) ? h("span", null, h("i", { class: "pn-lk base", "aria-hidden": "true" }), metric === "held_share" ? "Even (50%)" : `Account ${f(base)}`) : null,
      share_legend(R, metric),
      metric !== "share" ? h("span", null, h("i", { class: "pn-lk hi", "aria-hidden": "true" }), metric === "cpa" ? "Cheaper than the account" : metric === "held_share" ? "Held more often than not" : "Above the account") : null);
    el.append(list, legend);
  }
  const share_legend = (R, metric) => (metric !== "share" && metric !== "held_share" && R.some((r) => ok(r.share))
    ? h("span", null, h("i", { class: "pn-lk thick", "aria-hidden": "true" }), "Thicker: more of the spend") : null);

  /* ---------------------------------------------------------------- never tried, fatigue */
  function gapsCard(what) {
    const gaps = what.gaps || [];
    const go = h("button", { type: "button", class: "btn text sm" }, "Suggested tests");
    go.addEventListener("click", () => S.ctx.go("#experiments"));
    return K.card({ id: "pn-gaps", title: "Never tried", span: 6, help: "Angles, hooks, offers, shots and formats this account has spent little or nothing on. [[suggested-tests]]",
      sub: ok(what.tagged_share) && what.tagged_share < 0.5 ? `${fmt.pct(what.tagged_share)} of spend tagged` : null, tools: [go],
      body: (b) => {
        if (!gaps.length) { b.append(h("p", { class: "pn-muted" }, "Every tagged value has had some spend.")); return; }
        const groups = {};
        gaps.forEach((g) => { (groups[g.element] = groups[g.element] || []).push(g); });
        b.append(h("div", { class: "pn-gaps" }, Object.entries(groups).map(([el, list]) => h("div", { class: "pn-gap" },
          h("span", { class: "pn-chl" }, el),
          h("div", { class: "pn-chips" }, list.map((g) => {
            const c = h("span", { class: ["pn-chip", g.never && "never"] }, g.label.split(": ").slice(1).join(": ") || g.label,
              h("small", null, g.never ? " never" : " " + fmt.inr(g.spend)));
            K.tip(c, g.never ? "No spend at all in the last 365 days." : `Only ${fmt.inr(g.spend)} (${fmt.pct(g.share)} of tagged spend).`);
            return c;
          }))))));
      } });
  }

  function fatigueCard(what, d) {
    const fz = what.fatigue;
    return K.card({ id: "pn-fatigue", title: "How fast winners fade", span: 6,
      help: "ROAS and click-through rate by week since launch, against each ad's first two weeks (1 = as good as launch). [[creatives]]",
      body: (b) => {
        if (!fz || !(fz.curve || []).length) { b.append(h("p", { class: "pn-muted" }, "Not enough new ads in the window to read it yet.")); return; }
        b.append(K.stats([
          { label: "Winner life", value: ok(fz.life_days) ? `${fz.life_days} days` : "—", sub: fz.still_running ? `${fz.still_running} still running` : "median" },
          { label: "Winners", value: `${fmt.num(fz.winners)} of ${fmt.num(fz.tested)}`, sub: "tested ads" },
          { label: "New a month", value: ok(fz.per_month) ? fmt.num(fz.per_month) : "—",
            sub: ok(fz.replace_need) && ok(fz.affordable) && fz.replace_need > fz.affordable ? `budget tests ${fz.affordable}` : "to replace winners" },
        ]));
        const box = h("div", { class: "pn-line" });
        b.append(box);
        const pts = (k) => fz.curve.filter((c) => ok(c[k])).map((c) => ({ x: c.week, y: c[k] }));
        UI.charts.line(box, [{ name: "ROAS", points: pts("roas"), color: "var(--violet)" }, { name: "Click-through rate", points: pts("ctr"), color: "var(--s4)" }],
          { yFmt: (v) => (+v).toFixed(2) + "×", xFmt: (x) => `Week ${x}`, marks: [{ y: 1, label: "Launch" }, { y: fz.decay || 0.7, label: "Faded" }],
            height: 200, label: "ROAS and click-through rate by week since launch", legend: true });
      } });
  }

  /* ---------------------------------------------------------------- the briefs */
  function openBrief(kind, title) {
    let cur = null;
    UI.drawer({ title, sub: "Built from the account's data", width: "min(780px, 100vw)", body: (el) => {
      const bar = h("div", { class: "pn-btools" });
      const note = h("p", { class: "pn-bnote", hidden: true });
      const doc = h("article", { class: "pn-md" });
      el.append(bar, note, doc);
      K.skeleton(doc, 6);
      const copy = h("button", { type: "button", class: "btn line sm" }, "Copy");
      const dl = h("button", { type: "button", class: "btn line sm" }, "Download (.md)");
      const ai = h("button", { type: "button", class: "btn line sm pn-ai", "data-role": "editor" }, h("span", { html: SPARK, style: { display: "contents" } }), "Write with AI");
      K.tip(ai, "Claude turns these facts into plain prose on your plan. It may not add a number. [[explain-ai]]");
      bar.append(copy, dl, ai);
      const show = (r) => {
        cur = r;
        doc.replaceChildren(md(r.markdown || ""));
        note.hidden = !r.note && !r.ai;
        note.textContent = r.note || (r.ai ? "Written with AI from the same facts. Numbers it could not back were left out." : "");
      };
      copy.addEventListener("click", async () => {
        if (!cur) return;
        try { await navigator.clipboard.writeText(cur.markdown); K.toast("Copied", "ok"); }
        catch (e) { const t = h("textarea", { style: { position: "fixed", opacity: "0" } }, cur.markdown); document.body.append(t); t.select();
          try { document.execCommand("copy"); K.toast("Copied", "ok"); } catch (e2) { K.toast("Copy did not work: select the text instead", "warn"); } t.remove(); }
      });
      dl.addEventListener("click", () => {
        if (!cur) return;
        const a = h("a", { href: URL.createObjectURL(new Blob([cur.markdown], { type: "text/markdown;charset=utf-8" })), download: cur.filename || `${kind}-brief.md` });
        document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
      });
      ai.addEventListener("click", async () => {
        ai.disabled = true;
        const was = ai.lastChild.textContent;
        ai.lastChild.textContent = "Writing…";
        try { show(await S.ctx.api("/api/desk/plan/brief", { method: "POST", body: { kind, ai: true } })); }
        catch (e) { K.toast(e.message || "AI writing did not work", "err"); }
        finally { ai.disabled = false; ai.lastChild.textContent = was; }
      });
      S.ctx.api(`/api/desk/plan/brief?kind=${kind}`).then(show).catch((e) => {
        doc.replaceChildren(h("p", { class: "pn-muted" }, e.message || "The brief did not load."));
      });
    } });
  }

  /** A small Markdown reader for the briefs: headings, paragraphs, lists (two levels) and tables. Text only. */
  function md(text) {
    const out = h("div", { class: "pn-mdb" });
    const lines = String(text).split("\n");
    let list = null, sub = null, table = null, para = [];
    const flush = () => {
      if (para.length) { out.append(h("p", null, para.join(" "))); para = []; }
      if (table) { out.append(h("div", { class: "pn-tw" }, table)); table = null; }
      list = null; sub = null;
    };
    for (const raw of lines) {
      const line = raw.replace(/\s+$/, "");
      if (!line.trim()) { flush(); continue; }
      if (/^\|/.test(line)) {
        if (/^\|\s*-/.test(line) || /^\|(-+\|)+$/.test(line.replace(/\s/g, ""))) continue;
        const cells = line.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        if (!table) {
          flush();
          table = h("table", { class: "t pn-tbl" }, h("thead", null, h("tr", null, cells.map((c) => h("th", { scope: "col" }, c)))), h("tbody"));
          table._cols = cells;
        } else table.tBodies[0].append(h("tr", null, cells.map((c, i) => h("td", { "data-label": table._cols[i] || "" }, c))));
        continue;
      }
      if (table) { out.append(h("div", { class: "pn-tw" }, table)); table = null; }
      let m;
      if ((m = line.match(/^(#{1,3})\s+(.*)$/))) { flush(); out.append(h(m[1].length === 1 ? "h3" : "h4", { class: "pn-mh" }, m[2])); continue; }
      if ((m = line.match(/^ {2,}- (.*)$/)) && list) {
        if (!sub) { sub = h("ul"); list.lastChild && list.lastChild.append(sub); }
        sub.append(h("li", null, m[1])); continue;
      }
      if ((m = line.match(/^- (.*)$/))) {
        if (para.length) { out.append(h("p", null, para.join(" "))); para = []; }
        if (!list) { list = h("ul"); out.append(list); }
        sub = null; list.append(h("li", null, m[1])); continue;
      }
      list = null; sub = null; para.push(line.trim());
    }
    flush();
    return out;
  }

  window.SCREENS.push({ id: "plan", label: "Plan next", icon: ICON, render, about: ABOUT, keywords: "plan next launch creative brief client brief who where what how fatigue" });
})();
