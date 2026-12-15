/* Analysis (PRD-buyer-desk.md 5.2): what works inside one campaign, or the whole account, section by section, in order
   of money at stake. Each section is a card: one chart (the goal metric per slice; the line is the baseline; a thicker
   bar is more of the spend), the takeaway, the top findings with confidence and effect a week, "Detail" (the full table),
   "Sale vs non-sale" when the sales calendar splits it, and "Explain with AI" (Claude on the owner's plan, from the
   same facts; only numbers the facts hold survive). Creatives without Gemini labels show what Meta's own fields can,
   plus "Tag creatives". The campaign's levers sit at the end, full width (window.Levers, ui/screens/levers.js).
   Scope: #analysis/<campaign id> or #analysis?scope=<campaign id> ("account" for the whole account).
   Reads GET /api/desk/campaigns, /api/desk/analysis, /api/desk/analysis/examples, /api/desk/analysis/scopes,
   /api/desk/creative_tags/status|progress. Writes POST /api/desk/explain (editor), /api/desk/creative_tags/run (owner).
   Styles: screens/analysis.css (prefix an-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></svg>';
  const SPARK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M19 15l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/></svg>';
  const ABOUT = "What works in a campaign or the whole account, biggest money first.";
  const GUIDE = { placements: "placements", age_gender: "age-gender", region_device: "regions-devices", audiences: "audiences",
    structure: "structure", budget: "budget-pacing", creatives: "creatives", copy: "copy" };
  const HELP = {
    placements: "Where the ads showed, such as feed, reels and stories.",
    age_gender: "Who saw the ads, by age and gender, by whole month.",
    region_device: "Which devices people used, and where the spend went.",
    audiences: "Broad, interest, lookalike, retargeting and past-buyer ad sets.",
    structure: "Budget level, and how many ad sets and ads.",
    budget: "What happened after each budget change.",
    creatives: "Ad formats, video lengths and, once tagged, angles, hooks and shots.",
    copy: "The ad text: length, price, offer, emoji and script.",
  };
  const MIN_DAYS = 7;
  const CONF = { strong: "Strong", likely: "Likely", early: "Early" };
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const S = { scope: "account", early: false, campaigns: null, token: 0, data: new Map(), el: null, ctx: null, poll: 0 };

  /* ---------------------------------------------------------------- numbers */
  const x2 = (v) => (ok(v) ? (+v).toFixed(2) + "×" : "—");
  function mfmt(metric) {
    if (metric === "cpa") return (v) => (ok(v) ? fmt.inr(v) : "—");
    if (metric === "held_share") return (v) => (ok(v) ? fmt.pct(v) : "—");
    return x2;
  }
  const better = (metric, v, b) => ok(v) && ok(b) && (metric === "cpa" ? +v < +b : +v > +b);
  const metricWord = (m) => ({ roas: "ROAS", poas: "POAS", cpa: "cost per purchase", held_share: "held share" }[m] || m);
  function cell(col, v) {
    if (!ok(v)) return v === null || v === undefined || v === "" ? "—" : CONF[v] || String(v);
    if (/^(Spend|Cost per purchase)$/.test(col)) return fmt.inrFull(v);
    if (/Share of spend|Held %|change %/.test(col)) return (+v).toFixed(1).replace(/\.0$/, "") + "%";
    if (/^(ROAS|POAS)$/.test(col)) return x2(v);
    return fmt.num(v);
  }
  const numCol = (col) => !/^(Placement|Age and gender|Kind|Device|Region|Audience|Structure|Change|Creative|Copy|Confidence|Funnel stage)$/.test(col);

  /* ---------------------------------------------------------------- scope from the link */
  /** #analysis/<id> (lib.js hands it over as ctx.params[0]); #analysis?scope=<id> is read too. */
  function readScope(ctx) {
    const hash = location.hash.slice(1);
    const q = hash.includes("?") ? new URLSearchParams(hash.split("?")[1]) : null;
    const a = (q && q.get("scope")) || (ctx.params && ctx.params[0]) || "account";
    const id = decodeURIComponent(String(a)).split("?")[0];
    return /^\d+$/.test(id) ? id : "account";
  }
  function writeScope(id) {
    const want = id === "account" ? "#analysis" : "#analysis/" + id;
    if (location.hash !== want) history.replaceState(null, "", want);
  }

  /* ---------------------------------------------------------------- data */
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "" && v !== false).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  /** Follow the picked date range dynamically (except live single-day Today where daily breakdowns haven't landed yet). */
  function win() {
    const r = S.ctx.range || {};
    const rd = r.live && r.asked ? { from: r.asked.from, to: r.asked.to } : { from: r.from, to: r.to };
    const isTodayLive = !!(r.preset === "today" || (r.live && rd.from === rd.to));
    return rd.from && rd.to && !isTodayLive ? { from: rd.from, to: rd.to } : {};
  }
  function launchFromLever(lv, scopeName) {
    if (!lv) return;
    const target = String(lv.name || "New Test").trim();
    const adset = { name: target };
    const val = lv.value;
    if (val && typeof val === "object") {
      if (val.age && /^\d+-\d+$/.test(String(val.age))) {
        const [mn, mx] = String(val.age).split("-").map(Number);
        if (mn) adset.age_min = mn;
        if (mx) adset.age_max = mx;
      } else if (val.age && /^65\+/.test(String(val.age))) {
        adset.age_min = 65; adset.age_max = 65;
      }
      if (val.gender) {
        const g = String(val.gender).toLowerCase();
        if (g === "female" || g === "women") adset.gender = "female";
        else if (g === "male" || g === "men") adset.gender = "male";
      }
    }
    try {
      sessionStorage.setItem("aib-launch-blueprint", JSON.stringify({
        title: `Test: ${target}`,
        prompt: [lv.why || `Test ${target}`, scopeName && scopeName !== "Whole account" ? `From ${scopeName}` : ""].filter(Boolean).join(". "),
        campaign: { name: `Test - ${target}`.slice(0, 80) },
        adsets: [adset],
      }));
    } catch (e) { /* storage unavailable */ }
    location.hash = "#launch";
  }
  addEventListener("aib:live-synced", () => { S.data.clear(); S.campaigns = null; });
  function analysisUrl(scope, early) {
    const r = win();
    return `/api/desk/analysis?${qs({ scope, from: r.from, to: r.to, early: early ? 1 : "" })}`;
  }
  function load(scope, early) {
    const url = analysisUrl(scope, early);
    if (!S.data.has(url)) S.data.set(url, S.ctx.api(url).catch((e) => { S.data.delete(url); throw e; }));
    return S.data.get(url);
  }
  const examplesUrl = (scope, early) => analysisUrl(scope, early).replace("/api/desk/analysis?", "/api/desk/analysis/examples?");

  /* ---------------------------------------------------------------- render */
  async function render(el, ctx, scope) {
    S.el = el; S.ctx = ctx; S.scope = scope || readScope(ctx);
    clearInterval(S.poll);
    const my = ++S.token;
    K.pageInfo({ title: "Analysis", body: ABOUT, more: "analysis" });
    const top = h("div", { class: "an-top" });
    const body = h("div", { class: "an-body" });
    el.replaceChildren(top, body);
    K.skeleton(body, "dashboard");
    const campaigns = S.campaigns ? Promise.resolve(S.campaigns) : ctx.api("/api/desk/campaigns").then((c) => (S.campaigns = c)).catch(() => null);
    const analysis = load(S.scope, S.early);
    campaigns.then((c) => { if (my === S.token) drawScope(top, c, null); });
    let a;
    try { a = await analysis; } catch (e) {
      if (my !== S.token) return;
      K.emptyState(body, { art: "chart", title: e.message || "The analysis did not load.", action: { label: "Try again", onClick: () => { S.data.clear(); render(el, ctx, S.scope); } } });
      return;
    }
    if (my !== S.token) return;
    drawScope(top, await campaigns, a);
    drawAnalysis(body, a, my);
  }

  function drawScope(top, sets, a) {
    const live = (sets && sets.live) || [];
    const cur = S.scope;
    const opts = [{ id: "account", name: "Account" }, ...live.map((c) => ({ id: c.id, name: c.name }))];
    if (cur !== "account" && !opts.some((o) => o.id === cur)) opts.push({ id: cur, name: (a && a.scope_name) || "Campaign " + cur });
    // what to analyse is one pick from a list: a dropdown (searchable past 8), not a row of pills (PRD 26).
    // Its last option opens the full list, ended campaigns too.
    const sel = h("select", { class: "field sm", "aria-label": "What to analyse" },
      opts.map((o) => h("option", { value: o.id, selected: o.id === cur || null, title: o.name }, o.id !== "account" && live.some((c) => c.id === o.id) ? `${o.name} (live)` : o.name)),
      h("option", { value: "__all" }, "All campaigns…"));
    sel.addEventListener("change", () => {
      if (sel.value === "__all") { sel.value = cur; pickCampaign(); return; }
      go(sel.value);
    });
    const row = h("div", { class: "an-scopes" }, sel);
    const sw = h("div", { class: "an-early" });
    UI.charts.toggle(sw, { on: S.early, label: "Early findings", onChange: (v) => { S.early = v; render(S.el, S.ctx, S.scope); } });
    K.tip(sw, "Show findings that rest on little data too. [[confidence]]");
    top.replaceChildren(row, sw);
  }

  function go(id) {
    if (id === S.scope) return;
    writeScope(id);
    render(S.el, S.ctx, id);
  }

  function pickCampaign() {
    let items = [], q = "";
    const input = h("input", { type: "search", class: "an-search", placeholder: "Search campaigns", "aria-label": "Search campaigns" });
    const list = h("ul", { class: "an-list", role: "listbox", "aria-label": "Campaigns" }, h("li", { class: "an-muted" }, "Loading…"));
    let close = null;
    const draw = () => {
      const f = items.filter((c) => !q || c.name.toLowerCase().includes(q) || c.id.includes(q)).slice(0, 80);
      list.replaceChildren(...(f.length ? f.map((c) => h("li", null, h("button", { type: "button", class: "an-pick", onclick: () => { close && close(); go(c.id); } },
        h("span", { class: "an-pn" }, c.name), h("span", { class: "an-pm num" }, fmt.inr(c.spend), c.last ? " · last spend " + fmt.date(c.last) : "")))) : [h("li", { class: "an-muted" }, "No campaign matches.")]));
    };
    input.addEventListener("input", () => { q = input.value.trim().toLowerCase(); draw(); });
    close = UI.modal({ title: "All campaigns", body: (b) => b.append(input, list), actions: [{ label: "Close", kind: "line" }] });
    S.ctx.api("/api/desk/analysis/scopes").then((d) => { items = (d && d.items) || []; draw(); })
      .catch((e) => list.replaceChildren(h("li", { class: "an-muted" }, e.message)));
  }

  function drawAnalysis(body, a, my) {
    const t = a.totals || {}, m = a.metric;
    const metricNum = m === "poas" ? { id: "poas", label: K.term("poas"), value: x2(t.poas) }
      : m === "cpa" ? { id: "cpa", label: K.term("cpa"), value: fmt.inr(t.cpa) } : { id: "roas", label: K.term("roas"), value: x2(t.roas) };
    const isTodayLive = !!(S.ctx.range && (S.ctx.range.preset === "today" || (S.ctx.range.live && S.ctx.range.from === S.ctx.range.to)));
    const nums = [
      { id: "spend", label: K.term("spend"), value: fmt.inr(t.spend), sub: a.window ? fmt.range(a.window.from, a.window.to) : null,
        help: isTodayLive ? "Breakdowns need completed days, so this shows the last 30 days." : null },
      { id: "revenue", label: K.term("meta"), value: fmt.inr(t.revenue) },
      metricNum,
      m !== "roas" ? { id: "roas", label: K.term("roas"), value: x2(t.roas) } : (ok(t.poas) ? { id: "poas", label: K.term("poas"), value: x2(t.poas) } : null),
      { id: "purchases", label: "Purchases", value: fmt.num(t.purchases) },
    ].filter(Boolean);
    const goalLabel = (a.goal && a.goal.labels && a.goal.labels[a.goal.first]) || "";
    const aiBtn = h("button", { type: "button", class: "btn line sm an-ai-btn" }, h("span", { html: SPARK, style: { display: "contents" } }), "Explain with AI");
    const summary = h("div", { class: "an-summary", hidden: true });
    aiBtn.addEventListener("click", () => explain(aiBtn, summary, { scope: a.scope, kind: a.scope === "account" ? "account" : "brief" }));
    K.tip(aiBtn, "Claude puts these numbers into plain sentences. It may not add a number. [[explain-ai]]");
    const hdText = a.scope === "account" ? "Account insights" : (a.scope_name || "Campaign breakdown");
    const headTools = [aiBtn];
    if (isTodayLive) {
      const hintChip = h("span", { class: "pill hold", style: { cursor: "pointer" }, title: "Breakdowns use completed days. Click to switch range to Last 30 days.", onclick: () => window.UI.setRange && window.UI.setRange("30d") },
        "Showing 30d · Switch to 30d");
      headTools.unshift(hintChip);
    }
    const head = K.takeaway({ headline: hdText, verdict: "neutral", status: goalLabel ? goalLabel + " first" : a.scope_name, say: [a.scope_name, a.goal && a.goal.mode_line].filter(Boolean).join(" · "),
      numbers: nums, tools: headTools });
    const summaryCard = buildSummaryTable(a);
    const main = h("div", { class: "an-main" });
    const side = h("section", { class: "an-side", "aria-label": "Levers" });   // the levers' rows need the full width
    body.replaceChildren(...[head, summary, summaryCard, main].filter(Boolean));
    const cards = (a.sections || []).map((s) => section(s, a));
    main.append(...cards);
    if (a.scope !== "account") { main.append(side); drawLevers(side, a); }
    const cre = (a.sections || []).find((s) => s.id === "creatives");
    if (cre && cre.findings && cre.findings.length) {
      S.ctx.api(examplesUrl(a.scope, S.early)).then((d) => { if (my === S.token) thumbs(d && d.items); }).catch(() => { /* thumbnails are extra */ });
    }
  }

  function buildSummaryTable(a) {
    const rows = (a.summary || []).filter((r) => r.best || r.takeaway);
    if (!rows.length) return null;
    const fmtVal = (item) => {
      if (!item || !ok(item.value)) return "—";
      const f = mfmt(item.metric || a.metric);
      return `${f(item.value)}${ok(item.share_spend) ? ` · ${fmt.pct(item.share_spend)}` : ""}`;
    };
    const jump = (id) => {
      const target = S.el && S.el.querySelector(`.an-card[data-section="${CSS.escape(id)}"]`);
      if (target) { target.scrollIntoView({ behavior: "smooth", block: "start" }); target.classList.add("an-pulse"); setTimeout(() => target.classList.remove("an-pulse"), 1100); }
    };
    const tbl = h("div", { class: "an-sum-tw" }, h("table", { class: "t an-sum-tbl" },
      h("thead", null, h("tr", null,
        h("th", null, "Dimension"),
        h("th", null, "What's working"),
        h("th", null, "What's lagging"),
        h("th", null, "Key insight"),
        h("th", { class: "n" }, "Action"))),
      h("tbody", null, rows.map((r) => {
        const bestCell = r.best
          ? h("div", { class: "an-sum-pill good" }, h("b", null, r.best.label), h("span", { class: "num" }, fmtVal(r.best)))
          : h("span", { class: "an-muted" }, "—");
        const worstCell = r.worst
          ? h("div", { class: "an-sum-pill bad" }, h("b", null, r.worst.label), h("span", { class: "num" }, fmtVal(r.worst)))
          : h("span", { class: "an-muted" }, "—");
        const actBtn = r.launch_lever
          ? h("button", { type: "button", class: "btn line sm an-sum-go", onclick: () => launchFromLever(r.launch_lever, a.scope_name) }, "Launch test")
          : h("button", { type: "button", class: "btn text sm", onclick: () => jump(r.id) }, "View chart");
        return h("tr", null,
          h("td", null, h("button", { type: "button", class: "an-dim-btn", onclick: () => jump(r.id) }, r.dimension)),
          h("td", null, bestCell),
          h("td", null, worstCell),
          h("td", { class: "an-sum-take" }, r.takeaway || "—"),
          h("td", { class: "n" }, actBtn));
      }))));
    return K.card({
      id: "an-summary-table",
      title: a.scope === "account" ? "What's working across the account" : "What's working in this campaign",
      sub: a.window ? fmt.range(a.window.from, a.window.to) : null,
      help: "Dynamic summary of winners and leaks across placements, demographics, audiences, CBO/ABO structure, and creatives for the selected date range.",
      cls: "an-sum-card",
      body: tbl,
    });
  }

  /* ---------------------------------------------------------------- one section */
  function section(s, a) {
    const metric = (s.chart && s.chart.metric) || a.metric;
    let view = "all";
    const chartBox = h("div", { class: "an-chart" });
    const take = h("p", { class: "an-take" }, s.takeaway);
    const extra = h("div", { class: "an-extra" });
    const finds = h("ul", { class: "an-finds", "aria-label": "Top findings" });
    const ai = h("div", { class: "an-aibox", hidden: true });
    const detail = h("div", { class: "an-detail", hidden: true });
    const draw = () => {
      const sp = view !== "all" && s.sale_split ? s.sale_split[view] : null;
      if (!sp && s.sub_groups && s.sub_groups.length) {
        groupedBars(chartBox, s.sub_groups, s.chart && s.chart.baseline, metric, a, s);
      } else {
        bars(chartBox, sp ? sp.items : (s.chart && s.chart.items) || [], sp ? sp.baseline : s.chart && s.chart.baseline, metric, a, s);
      }
      take.textContent = sp ? sp.takeaway : s.takeaway;
    };
    const tools = [];
    if (s.sale_split) {
      const seg = K.seg([{ value: "all", label: "All days" }, { value: "sale", label: "Sale" }, { value: "non_sale", label: "Non-sale" }], "all",
        (v) => { view = v; draw(); }, { small: true, label: "Sale vs non-sale" });
      K.tip(seg.el, "The same chart on sale days and on other days, from the sales calendar. [[sale-vs-non-sale]]");
      tools.push(seg.el);
    }
    const det = h("button", { type: "button", class: "btn text sm", "aria-pressed": "false", "aria-expanded": "false" }, "Detail");
    det.addEventListener("click", () => {
      const on = detail.hidden;
      detail.hidden = !on; det.setAttribute("aria-pressed", String(on)); det.setAttribute("aria-expanded", String(on));
      if (on && !detail.firstChild) detail.append(table(s.table));
    });
    const aiBtn = h("button", { type: "button", class: "btn line sm an-ai-btn" }, h("span", { html: SPARK, style: { display: "contents" } }), "Explain with AI");
    aiBtn.addEventListener("click", () => explain(aiBtn, ai, { scope: a.scope, kind: "section", section_id: s.id }));
    if (s.table && s.table.rows && s.table.rows.length) tools.push(det);
    if (s.needs !== "more_data") tools.push(aiBtn);
    const win = s.window ? fmt.range(s.window.from, s.window.to) : null;
    const card = K.card({ id: "an-" + s.id, title: s.title, help: `${HELP[s.id] || ""} [[${GUIDE[s.id] || "analysis"}]]`, sub: win, tools, cls: "an-card",
      body: (b) => b.append(chartBox, take, extra, finds, ai, detail) });
    card.dataset.section = s.id;
    draw();
    extras(extra, s, metric);
    findings(finds, s, a);
    if (s.needs === "gemini") extra.append(tagLine(s));
    return card;
  }

  function extras(box, s, metric) {
    const f = mfmt(metric);
    if (s.genders && s.genders.length) {
      const gs = s.genders.filter((g) => g.share_spend >= 0.02);
      if (gs.length) {
        const bar = h("div", { class: "an-gsplit-bar" }, gs.map((g, idx) =>
          h("i", { class: ["an-gs", "g" + (idx % 3)], style: { width: Math.max(4, g.share_spend * 100).toFixed(1) + "%" }, title: `${g.label}: ${fmt.pct(g.share_spend)} of spend · ${f(g.value)}` })));
        const leg = h("div", { class: "an-chips" }, gs.map((g, idx) =>
          h("span", { class: "an-chip" }, h("i", { class: ["an-gdot", "g" + (idx % 3)] }), h("b", null, g.label), " ", f(g.value), h("small", null, " · " + fmt.pct(g.share_spend) + " spend"))));
        box.append(h("div", { class: "an-gsplit" }, bar, leg));
      }
    }
    if (s.regions && s.regions.length) {
      box.append(h("div", { class: "an-chips" }, h("span", { class: "an-chl" }, "Spend by region"),
        s.regions.slice(0, 8).map((r) => h("span", { class: "an-chip" }, r.label, h("small", null, " " + fmt.pct(r.share_spend))))));
    }
    if (s.this_campaign) {
      const c = s.this_campaign;
      box.append(h("p", { class: "an-note" }, `This campaign: ${c.budget_level || "budget level unknown"}, ${c.adsets} ad set${c.adsets === 1 ? "" : "s"}` +
        (ok(c.ads_per_adset) ? `, ${Math.round(c.ads_per_adset)} ads each` : ""), K.help("The chart compares across the whole account.")));
    }
    if (s.learned_step && ok(s.learned_step.step_pct)) {
      box.append(h("p", { class: "an-note" }, `Budget step: ${s.learned_step.step_pct}%` + (s.learned_step.firm ? ", learned" : ", default"),
        K.help(s.learned_step.firm ? "Learned from this account's own budget changes." : "The default until there are more clean budget changes.")));
    }
    if (s.note && !s.regions) box.append(h("p", { class: "an-note" }, "Note", K.help(s.note)));
  }

  /* ---------------------------------------------------------------- grouped structure bars (CBO/ABO, ad sets, ads) */
  function groupedBars(el, groups, baseline, metric, a, s) {
    el.replaceChildren();
    const wrap = h("div", { class: "an-groups" });
    for (const g of groups) {
      const subBox = h("div", { class: "an-grp" }, h("div", { class: "an-grp-h" }, g.label));
      const inner = h("div");
      bars(inner, g.items, baseline, metric, a, s, { hideLegend: true });
      subBox.append(inner);
      wrap.append(subBox);
    }
    const f = mfmt(metric);
    const legend = h("div", { class: "an-legend" },
      ok(baseline) ? h("span", null, h("i", { class: "an-lk base", "aria-hidden": "true" }), `Account average ${f(baseline)}`) : null,
      h("span", null, h("i", { class: "an-lk thick", "aria-hidden": "true" }), "Thicker bar: more of the spend"),
      h("span", null, h("i", { class: "an-lk hi", "aria-hidden": "true" }), metric === "cpa" ? "Cheaper than average" : "Above average"));
    el.append(wrap, legend);
  }

  /* ---------------------------------------------------------------- the chart: one axis, baseline line, thickness = spend */
  function bars(el, items, baseline, metric, a, s, opts = {}) {
    const f = mfmt(metric);
    const R = (items || []).filter((r) => ok(r.value));
    el.replaceChildren();
    if (!R.length) { el.append(h("p", { class: "an-muted an-nochart" }, s.needs === "more_data" ? "Not enough data to chart yet." : "Nothing to chart in this window.")); return; }
    const max = Math.max(1e-9, ...R.map((r) => +r.value), ok(baseline) ? +baseline : 0) * 1.04;
    const maxShare = Math.max(1e-9, ...R.map((r) => +r.share_spend || 0));
    const basis = a.scope === "account" || s.basis === "account" ? "account" : "campaign";
    const list = h("div", { class: "an-bars", role: "list", "aria-label": `${s.title}: ${metricWord(metric)} by slice` });
    for (const r of R) {
      const share = ok(r.share_spend) ? +r.share_spend : null;
      const thick = share === null ? 8 : Math.round(4 + 16 * Math.sqrt(share / maxShare));
      const hi = better(metric, r.value, baseline);
      const bar = h("i", { class: ["an-b", hi && "hi"], style: { width: Math.max(0.5, (+r.value / max) * 100) + "%", height: thick + "px" } });
      const track = h("span", { class: "an-t" }, bar,
        ok(baseline) ? h("i", { class: "an-base", style: { left: (+baseline / max) * 100 + "%" }, "aria-hidden": "true" }) : null);
      const row = h("div", { class: "an-r", role: "listitem", tabindex: "0", "aria-label": `${r.label}: ${f(r.value)}` + (share !== null ? `, ${fmt.pct(share)} of spend` : "") },
        h("span", { class: "an-l", title: r.label }, r.label), track,
        h("span", { class: "an-v num" }, h("b", null, f(r.value)), share !== null ? h("small", null, fmt.pct(share)) : null));
      UI.hover(row, () => UI.tip.rows(r.label, [
        { value: f(r.value), color: hi ? "var(--violet)" : "var(--s4)", name: metricWord(metric) },
        share !== null ? { value: fmt.pct(share), name: "of spend" } : null,
        ok(baseline) ? { value: f(baseline), name: metric === "held_share" ? "even" : `${basis} average`, rule: true, color: "var(--text-2)" } : null].filter(Boolean)));
      list.append(row);
    }
    const legend = opts.hideLegend ? null : h("div", { class: "an-legend" },
      ok(baseline) ? h("span", null, h("i", { class: "an-lk base", "aria-hidden": "true" }), metric === "held_share" ? "Even (50%)" : `${basis === "account" ? "Account" : "Campaign"} average ${f(baseline)}`) : null,
      R.some((r) => ok(r.share_spend)) ? h("span", null, h("i", { class: "an-lk thick", "aria-hidden": "true" }), "Thicker bar: more of the spend") : null,
      h("span", null, h("i", { class: "an-lk hi", "aria-hidden": "true" }), metric === "cpa" ? "Cheaper than average" : "Above average"));
    el.append(...[list, legend].filter(Boolean));
  }

  /* ---------------------------------------------------------------- findings */
  function findings(ul, s, a) {
    const F = s.findings || [];
    ul.replaceChildren();
    if (!F.length) {
      ul.append(h("li", { class: "an-none" }, s.needs === "more_data" ? "Not enough data for a finding yet."
        : S.early ? "No clear finding in this window." : ["No clear finding yet.", K.help("Turn on Early findings to see weaker reads.")]));
      return;
    }
    for (const f of F) {
      const conf = K.chip(CONF[f.confidence] || f.confidence, "neutral", { icon: false });
      K.tip(conf, `${CONF[f.confidence] || ""}: ${confLine(f)} [[confidence]]`);
      const eff = ok(f.effect_week_inr) && f.effect_week_inr ? h("span", { class: "an-eff num" }, "≈ " + fmt.inr(Math.abs(f.effect_week_inr)) + " a week") : null;
      if (eff) K.tip(eff, `An estimate of the ${a.effect_unit || "money"} a week this is worth, not a forecast. [[effect-per-week]]`);
      const launchBtn = f.lever && f.lever.kind === "test"
        ? h("button", { type: "button", class: "btn line sm an-launch-btn", onclick: () => launchFromLever(f.lever, a.scope_name) }, "Launch test")
        : null;
      ul.append(h("li", { class: ["an-f", f.direction], dataset: { id: f.id } },
        h("span", { class: "an-g", "aria-label": f.direction === "good" ? "Working" : "Not working" }, f.direction === "good" ? "▲" : "▼"),
        h("div", { class: "an-ft" }, h("p", null, f.text), h("div", { class: "an-fm" }, conf, eff,
          ok(f.spend) ? h("span", { class: "an-muted num" }, fmt.inr(f.spend) + " spent") : null,
          ok(f.purchases) ? h("span", { class: "an-muted num" }, fmt.num(f.purchases) + " purchases") : null,
          launchBtn),
        h("div", { class: "an-thumbs", hidden: true }))));
    }
  }
  const confLine = (f) => (f.confidence === "strong" ? "plenty of purchases and a clear gap."
    : f.confidence === "likely" ? "enough purchases and a real gap." : "little data so far; treat it as a hint.");

  function thumbs(items) {
    if (!items || !S.el) return;
    for (const [id, list] of Object.entries(items)) {
      const li = S.el.querySelector(`.an-f[data-id="${CSS.escape(id)}"] .an-thumbs`);
      if (!li || !list.length) continue;
      li.replaceChildren(...list.map((t) => h("img", { src: t.thumb, alt: t.name || "Ad", title: `${t.name} · ${fmt.inr(t.spend)}`, loading: "lazy", width: "44", height: "44", decoding: "async",
        onerror: (e) => e.target.remove() })));
      li.hidden = false;
    }
  }

  /* ---------------------------------------------------------------- the detail table */
  function table(t) {
    const cols = (t && t.columns) || [];
    return h("div", { class: "an-tw" }, h("table", { class: "t an-tbl" },
      h("thead", null, h("tr", null, cols.map((c) => h("th", { scope: "col", class: numCol(c) ? "n" : null }, c)))),
      h("tbody", null, ((t && t.rows) || []).map((r) => h("tr", null, r.map((v, i) => h("td", { class: numCol(cols[i]) ? "n num" : null, "data-label": cols[i] }, cell(cols[i], v))))))));
  }

  /* ---------------------------------------------------------------- Explain with AI: a spinner on this card only */
  async function explain(btn, box, body) {
    const r = win();
    btn.disabled = true;
    box.hidden = false;
    box.replaceChildren(h("p", { class: "an-wait" }, h("i", { class: "an-spin", "aria-hidden": "true" }), "Writing it up…"));
    try {
      const d = await S.ctx.api("/api/desk/explain", { method: "POST", body: { ...body, from: r.from, to: r.to } });
      if (!d || !d.text) throw new Error((d && d.error) || "Claude did not answer.");
      const meta = [d.cached ? "Saved answer" : null, "Claude Sonnet", d.dropped ? `${d.dropped} sentence${d.dropped === 1 ? "" : "s"} removed` : "Every number checked"].filter(Boolean).join(" · ");
      const close = h("button", { type: "button", class: "btn text sm", onclick: () => { box.hidden = true; } }, "Hide");
      box.replaceChildren(h("p", { class: "an-aitext" }, d.text), h("div", { class: "an-aimeta" }, h("span", null, meta), h("span", { class: "grow" }), close));
      K.tip(box.querySelector(".an-aimeta span"), "Written from this screen's numbers. A sentence with a number not in the data is removed. [[explain-ai]]");
    } catch (e) {
      box.replaceChildren(h("p", { class: "an-muted" }, e.message || "Claude did not answer."),
        h("button", { type: "button", class: "btn text sm", onclick: () => explain(btn, box, body) }, "Try again"));
    } finally {
      btn.disabled = false;
    }
  }

  /* ---------------------------------------------------------------- creative tagging */
  function tagLine(s) {
    if (s.gemini_key === false) {
      const line = h("div", { class: "an-tag" }, h("span", null, "Tag creatives to see angles and hooks"),
        K.setup.button("gemini", { onDone: () => { S.data.clear(); render(S.el, S.ctx, S.scope); } }));
      K.tip(line.firstChild, "AI labels each ad's image or video with its angle, hook and shots.");
      return line;
    }
    const btn = h("button", { type: "button", class: "btn line sm" }, "Tag creatives");
    const line = h("div", { class: "an-tag" }, h("span", null, "Tag creatives to see angles and hooks"), btn);
    K.tip(line.firstChild, "AI labels each ad's image or video with its angle, hook and shots. [[gemini-key]]");
    btn.addEventListener("click", () => tagDialog(btn, line));
    return line;
  }

  const NEEDS = { tagger: "The tagger is not in this pack", media: "Ad images or videos not saved yet", nothing: "Every recent ad is tagged" };
  async function tagDialog(btn, line) {
    btn.disabled = true;
    let st;
    try { st = await S.ctx.api("/api/desk/creative_tags/status"); } catch (e) { UI.toast(e.message, "err"); btn.disabled = false; return; }
    btn.disabled = false;
    if (st.running) { watch(line); return; }
    const can = st.key_present && st.taggable_ads > 0;
    const n = Math.min(st.taggable_ads, 40);
    UI.modal({
      title: "Tag creatives",
      body: (b) => b.append(
        K.stats([
          { label: "Recent ads untagged", value: fmt.num(st.untagged_spending_ads), sub: fmt.pct(st.untagged_spend_share) + " of spend" },
          { label: "Can tag now", value: fmt.num(st.taggable_ads) },
          { label: "Catalogue ads", value: fmt.num(st.catalogue_ads), help: "Catalogue ads show products from the feed, so there is no single image to tag." },
          { label: "Media not saved", value: fmt.num(st.no_media_ads), help: "These ads' images or videos are not on this computer yet." },
        ]),
        can ? h("p", { class: "an-note" }, `Tags the top ${n} by spend. About $${(+st.est_cost_usd).toFixed(2)} of AI use.`, K.help(`Model: ${st.model}.`))
          : st.needs === "key" ? h("p", { class: "an-note" }, "Needs an AI key. ", K.setup.button("gemini", { onDone: () => { S.data.clear(); render(S.el, S.ctx, S.scope); } }))
          : h("p", { class: "an-note" }, NEEDS[st.needs] || "Nothing to tag now", st.needs_line ? K.help(st.needs_line) : null)),
      actions: [{ label: "Close", kind: "line" },
        can ? { label: `Tag ${n} ads`, kind: "primary", onClick: async ({ close }) => {
          try { await S.ctx.api("/api/desk/creative_tags/run", { method: "POST", body: { limit: n } }); close(); watch(line); }
          catch (e) { UI.toast(e.message, "err"); }
          return false;
        } } : null].filter(Boolean),
    });
  }

  function watch(line) {
    const msg = h("span", { class: "an-wait" }, h("i", { class: "an-spin", "aria-hidden": "true" }), "Tagging…");
    line.replaceChildren(msg);
    clearInterval(S.poll);
    const my = S.token;
    S.poll = setInterval(async () => {
      if (my !== S.token || !line.isConnected) { clearInterval(S.poll); return; }
      let p;
      try { p = await S.ctx.api("/api/desk/creative_tags/progress"); } catch (e) { return; }
      if (p.state === "running") { msg.lastChild.textContent = `Tagging ${p.ads_done} of ${p.ads} ads…`; return; }
      clearInterval(S.poll);
      UI.toast(p.message || "Tagging finished.", p.state === "done" ? "ok" : "warn");
      if (p.state === "done") { S.data.clear(); render(S.el, S.ctx, S.scope); }
      else line.replaceChildren(h("span", { class: "an-muted" }, p.message || "Tagging stopped."));
    }, 2000);
  }

  /* ---------------------------------------------------------------- levers (ui/screens/levers.js, T5) */
  function drawLevers(side, a) {
    const box = h("div", { class: "an-levers" });
    side.append(K.card({ id: "an-levers", title: "Levers", help: "The changes this analysis suggests for this campaign. Nothing changes in Meta until you apply. [[levers]]", body: box }));
    if (window.Levers && typeof window.Levers.mount === "function") {
      try { window.Levers.mount(box, { campaignId: a.scope, onApplied: () => { S.data.clear(); render(S.el, S.ctx, S.scope); } }); return; }
      catch (e) { console.error(e); }
    }
    K.emptyState(box, { art: "box", title: "Levers are not available yet." });
  }

  window.SCREENS.push({ id: "analysis", label: "Analysis", icon: ICON, render, dates: true, about: ABOUT,
    keywords: "analysis analyse placements age gender audiences structure budget creatives copy findings explain" });
})();
