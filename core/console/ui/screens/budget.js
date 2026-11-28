/* Budget screen: where should today's budget go? Linear direction (28 Nov): the metric header (profit after ads a month
   from the plan, spend, ROAS and revenue a day with ▲▼ vs today, how far the curves miss; one status label; the step-test
   action when the curves are not trusted), then cards the person can move or hide (K.layout "budget"):
     plan      the total-budget slider and, per campaign, today's spend (grey) and the plan (arrow), the move, its profit
               effect, lock and pause
     trust     the curves' 30-day miss against a simple guess, and the step test to run when they lose
     marginal  what the next ₹ earns per campaign against break-even (ranked bars)
     share     how the daily budget splits today and in the plan (stacked)
     compare   step down or pause, per campaign that should shrink
     curves    one response curve per live campaign (small multiples) with today, the plan and the untried spend hatched
   A campaign opens its detail (curve, numbers, steps) in a side drawer.
   API: GET /api/curves, POST /api/curves/plan {budget_change, keep?, pause?}. Both only compute; nothing is sent to Meta. */
(() => {
  "use strict";
  const ID = "budget";
  const K = window.K;

  /* ---------------------------------------------------------------- helpers */
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const NF = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
  const trim = (x) => (x >= 100 ? String(Math.round(x)) : x.toFixed(1).replace(/\.0$/, ""));
  function inr(v, { sign = false, compact = true } = {}) {
    if (v == null || Number.isNaN(+v)) return "–";
    const a = Math.abs(v), s = Math.round(a) === 0 ? "" : v < 0 ? "−" : sign && v > 0 ? "+" : "";
    if (!compact || Math.round(a) < 1e5) return s + "₹" + NF.format(Math.round(a));
    if (a < 1e7) return s + "₹" + trim(a / 1e5) + "L";
    return s + "₹" + trim(a / 1e7) + "Cr";
  }
  /** chart ticks: never K; thousands rounded to 100 */
  const tick = (v) => (v >= 1e5 ? "₹" + trim(v / 1e5) + "L" : "₹" + NF.format(Math.round(v / 100) * 100));
  const roas = (x) => (x == null ? "–" : (+x).toFixed(1) + "×");
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const day = (s) => { if (!s) return "–"; const [y, m, d] = String(s).slice(0, 10).split("-").map(Number); return `${d} ${MON[m - 1]}${y ? " " + y : ""}`; };
  const winText = (w) => { const m = String(w || "").match(/(\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d)/); return m ? `${day(m[1])}–${day(m[2])}` : String(w || ""); };
  const cc = (id) => (window.UI && UI.campaignColor ? UI.campaignColor(id) : "var(--c1)");
  const pct = (v, m) => (m > 0 ? Math.max(0, Math.min(100, (100 * v) / m)) : 0).toFixed(2) + "%";
  /** an arrow glyph for direction; the number beside it stays ink */
  const arrow = (v) => (Math.abs(v) < 1 ? "" : `<i class="budget-ar ${v > 0 ? "up" : "down"}" aria-hidden="true">${v > 0 ? "▲" : "▼"}</i>`);
  /** "XX - TOF - Name - 16/10" -> {name: "Name", stage: "TOF"}. Generic: only strips a stage tag and a trailing date. */
  function parseName(fullName) {
    const parts = String(fullName || "").split(/\s+[-–—]\s+/);
    let stage = null;
    if (parts.length >= 3 && /^(TOF|MOF|BOF)$/i.test(parts[1])) { stage = parts[1].toUpperCase(); parts.splice(0, 2); }
    if (parts.length > 1 && /^\d{1,2}\/\d{1,2}(\/\d{2,4})?$/.test(parts[parts.length - 1])) parts.pop();
    return { name: parts.join(" - ") || fullName, stage };
  }
  const short = (n) => parseName(n).name;
  function info(text) {
    return `<button type="button" class="info" aria-label="${esc(text)}" data-budtip="${esc(esc(text))}">i</button>`;
  }
  const ICON = {
    up: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1.5 11 10.5H1z" fill="currentColor"/></svg>',
    down: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 10.5 11 1.5H1z" fill="currentColor"/></svg>',
    x: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    dot: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="4" fill="currentColor"/></svg>',
    bang: '<svg class="i" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1.8v5.4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="6" cy="10" r="1.3" fill="currentColor"/></svg>',
    lock: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10.5" width="14" height="9.5" rx="2"/><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3"/></svg>',
    pause: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5.5v13M15 5.5v13"/></svg>',
  };
  const VERDICT = {
    scale: { cls: "pos", word: "Scale", icon: ICON.up },
    hold: { cls: "hold", word: "Hold", icon: ICON.dot },
    step_down: { cls: "neg", word: "Step down", icon: ICON.down },
    pause: { cls: "neg", word: "Pause", icon: ICON.x },
    no_data: { cls: "hold", word: "Too early", icon: ICON.bang },
    off: { cls: "hold", word: "Off", icon: ICON.dot },
  };
  const ABOUT = "Where today's budget should go. Each campaign has a response curve: how its ROAS falls as its daily spend grows, "
    + "fitted on its own non-sale days. The plan moves money to the campaign whose next rupee earns the most, from the one whose next rupee earns the least. "
    + "Profit after ads = revenue ÷ break-even ROAS − spend. Everything here only computes; nothing is sent to Meta.";

  /* ---------------------------------------------------------------- state (kept across visits) */
  const S = { cv: null, cache: new Map(), change: 0, keep: new Set(), pause: new Set(), sweepTok: 0, plan: null, plan0: null, drawerEl: null, head: null, ctx: null };
  let api = null, root = null;

  function ensureCss() {
    if (document.querySelector(`link[data-screen-css="${ID}"]`) || document.querySelector(`link[href$="screens/${ID}.css"]`)) return;
    const l = document.createElement("link");
    l.rel = "stylesheet"; l.href = `/screens/${ID}.css`; l.dataset.screenCss = ID;
    document.head.append(l);
  }

  /* tooltips on [data-budtip] (escaped markup we wrote), drawn by the shell's tip */
  const tipShow = (html, x, y) => { const d = document.createElement("div"); d.className = "t-p"; d.innerHTML = html; UI.tip.show(d, x, y); };
  const tipHide = () => UI.tip.hide();
  function bindTips(scope) {
    scope.addEventListener("pointermove", (e) => {
      if (e.target.closest(".budget-hit")) return; // the curve crosshair draws its own
      const t = e.target.closest("[data-budtip]");
      if (t && scope.contains(t)) tipShow(t.dataset.budtip, e.clientX, e.clientY); else if (!e.target.closest(".k-chart, .chart, .k-help, .k-tn")) tipHide();
    });
    scope.addEventListener("pointerleave", tipHide);
    scope.addEventListener("focusin", (e) => { const t = e.target.closest("[data-budtip]"); if (t) { const r = t.getBoundingClientRect(); tipShow(t.dataset.budtip, r.left + r.width / 2, r.top); } });
    scope.addEventListener("focusout", (e) => { if (e.target.closest("[data-budtip]")) tipHide(); });
  }

  /* ---------------------------------------------------------------- trust */
  function trust(cv) {
    const r = cv.curve_reliability || {};
    const err = r.median_30d_total_error, naive = r.naive_median_30d_total_error;
    const low = err == null || naive == null || err >= naive || (r.direction_hit_share != null && r.direction_hit_share < 0.6);
    return { low, err: err ?? r.median_mape ?? 0.5, naive, r };
  }
  /** Profit change as a range: the curve's level off by its usual 30-day miss, both ways. */
  function gpRange(dV, dS, be, e) {
    const a = dV * (1 - e) / be - dS, b = dV * (1 + e) / be - dS;
    return [Math.min(a, b), Math.max(a, b)];
  }
  const steady = (c) => (c.verdict === "hold" || c.verdict === "scale" ? 1 : 0);
  /** the steady campaign to step-test when the curves are not trusted */
  function stepCandidate(cv) {
    return cv.campaigns.filter((c) => c.live && c.spend_now > 0 && c.verdict && c.verdict !== "no_data" && c.roas_expected_now > 0)
      .sort((a, b) => steady(b) - steady(a) || (b.fit.days || 0) - (a.fit.days || 0) || b.spend_now - a.spend_now)[0];
  }

  /* ================================================================ render */
  async function render(el, ctx) {
    ensureCss();
    S.ctx = ctx;
    api = (p, o) => ((ctx && ctx.api) || window.UI.api)(p, o);
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try {
      S.cv = await api("/api/curves");
    } catch (e) {
      K.emptyState(el, { art: "chart", title: "Budget curves could not load", action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    const cv = S.cv, T = trust(cv), be = cv.breakeven_roas;
    const live = cv.campaigns.filter((c) => c.live);
    if (UI.campaignColor && UI.campaignColor.seed) UI.campaignColor.seed([...live].sort((a, b) => (b.spend_now || 0) - (a.spend_now || 0)).map((c) => c.campaign_id));
    if (!live.length) { K.emptyState(el, { art: "calm", title: "No live campaigns", action: { label: "Open Ads", onClick: () => ctx.go("#ads") } }); return; }
    el.replaceChildren();
    el.classList.add("budget-root");
    root = el;
    S.head = K.takeaway({ numbers: [{ label: "Profit after ads, a month", value: "…" }], status: "Planning" });
    el.append(S.head);
    const div = (id, cls) => { const d = document.createElement("div"); d.id = id; if (cls) d.className = cls; return d; };
    const planBody = div("bud-planner", "budget-main"); planBody.innerHTML = `<div class="sk" style="height:260px"></div>`;
    const trustBody = div("bud-trust"); trustBody.innerHTML = action(cv, T);
    const margBody = div("bud-marg"), shareBody = div("bud-share"), cmpBody = div("bud-compare");
    const curvesBody = div("bud-curvesw");
    curvesBody.innerHTML = `<div class="budget-keys" aria-hidden="true"><span><i class="k-ln"></i>ROAS</span><span><i class="k-mr"></i>Next ₹ earns</span><span><i class="k-be"></i>Break-even ${esc(roas(be))}</span>
        <span><i class="k-loss"></i>Under break-even</span><span><i class="k-today"></i>Today</span><span><i class="k-plan"></i>Plan</span><span><i class="k-hatch"></i>Not tried yet</span></div>
      <div class="budget-grid" id="bud-curves"></div>`;
    const hasCmp = live.some((c) => (c.verdict === "step_down" || c.verdict === "pause") && c.gp_per_day_now != null);
    K.layout(el, ID, [
      K.card({ id: "plan", title: "Plan by campaign", span: 8, hero: true, sub: `${live.length} live`, body: planBody,
        help: "Grey is today's daily spend; the black arrow ends on the plan (hatched when it cuts). The dotted tick is the campaign's own record. Profit is what the move does to profit after ads in a month. Lock keeps a campaign as it is; pause frees its money for the others." }),
      K.card({ id: "trust", title: "Curve accuracy", span: 4, sub: T.low ? "low confidence" : "beats a guess", body: trustBody,
        help: `How far the curves' 30-day revenue forecast missed on held-out days, against a simple guess (last month repeated). Lower is better. ${(T.r.how || "")}` }),
      K.card({ id: "marginal", title: "Next ₹ earns", span: 6, sub: `b/e ${roas(be)}`, body: margBody,
        help: `What the next rupee of spend earns back in each campaign, from its curve. Under break-even (${roas(be)}) the next rupee loses money, so it is the first to cut; the highest is the first to get more.` }),
      K.card({ id: "share", title: "Budget split", span: 6, sub: "today vs plan", body: shareBody,
        help: "How the total daily budget splits across campaigns today and in the plan. Moving the slider redraws the plan column." }),
      hasCmp ? K.card({ id: "compare", title: "Step down or pause", span: 12, body: cmpBody,
        help: "Profit after ads a month at each choice, from the curve. Pausing earns ₹0 here; the money it frees can then go to a campaign that earns more." + (T.low ? " Low confidence: read the order, not the exact rupees." : "") }) : null,
      K.card({ id: "curves", title: "Response curves", span: 12, sub: `${live.length} campaigns · slope ${(cv.pooled_elasticity ?? 0).toFixed(2)}`, body: curvesBody,
        help: `Does ROAS hold as budget grows? Each curve is ROAS against daily spend (solid) and what the next rupee earns (dashed). Typical slope ${(cv.pooled_elasticity ?? 0).toFixed(2)}: 1 means ROAS holds as you scale, lower means it falls faster. Campaigns without enough spend changes of their own use the account's typical slope. Hover a curve for any spend.` }),
    ].filter(Boolean));
    bindTips(root);
    const st = root.querySelector("#bud-steptest-go");
    if (st) st.onclick = () => openCampaign(st.dataset.id);
    renderCurves();
    renderMarginal();
    renderCompare();
    renderPlanner();
  }

  /* the curves' miss against a simple guess; when they lose, a step test on one steady campaign */
  function action(cv, T) {
    const mx = Math.max(T.err || 0, T.naive || 0, 0.01) * 1.1;
    const r = T.r, dirN = r.n_direction_tested || 0, dirHit = Math.round((r.direction_hit_share || 0) * dirN);
    const bars = `<div class="budget-tbars" role="img" aria-label="30-day revenue miss: curves ${Math.round(T.err * 100)}%, simple guess ${Math.round((T.naive ?? 0) * 100)}%">
      <div class="budget-tb"><span>Curves miss</span><span class="budget-tbt"><i class="${T.low ? "bad" : "ok"}" style="width:${pct(T.err, mx)}"></i></span><b class="num">${Math.round(T.err * 100)}%</b></div>
      ${T.naive != null ? `<div class="budget-tb"><span>Simple guess</span><span class="budget-tbt"><i class="ink" style="width:${pct(T.naive, mx)}"></i></span><b class="num">${Math.round(T.naive * 100)}%</b></div>` : ""}
      ${dirN ? `<div class="budget-tb"><span>Direction right</span><span class="budget-tbt"><i class="ink" style="width:${pct(dirHit, dirN)}"></i></span><b class="num">${dirHit}/${dirN}</b></div>` : ""}
    </div>`;
    if (!T.low) return `<div class="budget-act ok">${bars}</div>`;
    const cand = stepCandidate(cv);
    const up = cand ? Math.round(cand.spend_now * 0.2 / 100) * 100 : 0;
    return `<div class="budget-act">${bars}
      ${cand ? `<div class="budget-step" aria-label="Step test: ${esc(short(cand.campaign))}, ${esc(inr(cand.spend_now))} to ${esc(inr(cand.spend_now + up))} a day for 14 days">
        <span class="budget-lab">Step test ${info("Curves get trustworthy only when a campaign's budget really moves while nothing else does. Raise one steady campaign 20% for 14 days with no sale and the same ads, then re-read its curve.")}</span>
        <span class="budget-stepn" title="${esc(cand.campaign)}">${esc(short(cand.campaign))}</span>
        <span class="budget-stepv num">${esc(inr(cand.spend_now))}<svg viewBox="0 0 40 14" aria-hidden="true"><path d="M1 11h14V3h24"/></svg>${esc(inr(cand.spend_now + up))}<small>/day</small></span>
        <span class="budget-steps num">14 days · ${esc(inr(up * 14))} extra</span>
      </div>
      <button class="btn line sm" type="button" id="bud-steptest-go" data-id="${esc(cand.campaign_id)}">See its curve</button>` : ""}
    </div>`;
  }

  /* ================================================================ curves */
  const W = 360, H = 200, PL = 34, PR = 12, PT = 14, PB = 26;
  function scales(c, be) {
    const pts = c.curve || [];
    const xs = pts.map((p) => p.spend), xMax = Math.max(...xs, c.spend_now || 0, c.best_level?.spend || 0, ...(c.spend_range_seen || [])) * 1.04;
    const yMax = Math.max(be * 1.12, ...pts.map((p) => p.roas || 0), c.best_level?.roas_seen || 0, c.roas_now || 0) || 1;
    const X = (v) => PL + (W - PL - PR) * v / xMax, Y = (v) => PT + (H - PT - PB) * (1 - v / yMax);
    return { X, Y, xMax, yMax };
  }
  /** ROAS on the curve at spend s (log-log interpolation between the engine's points) */
  function roasAt(c, s) {
    const p = c.curve || [];
    if (!p.length || s <= 0) return null;
    if (s <= p[0].spend) return p[0].roas;
    for (let i = 1; i < p.length; i++) {
      if (s <= p[i].spend) {
        const a = p[i - 1], b = p[i];
        if (!(a.roas > 0 && b.roas > 0)) return a.roas + (b.roas - a.roas) * (s - a.spend) / (b.spend - a.spend);
        const t = Math.log(s / a.spend) / Math.log(b.spend / a.spend);
        return Math.exp(Math.log(a.roas) + t * (Math.log(b.roas) - Math.log(a.roas)));
      }
    }
    return p[p.length - 1].roas;
  }

  function curveSvg(c, be, { big = false } = {}) {
    const { X, Y, xMax, yMax } = scales(c, be);
    const pts = c.curve || [];
    const line = (k) => pts.map((p, i) => `${i ? "L" : "M"}${X(p.spend).toFixed(1)},${Y(p[k] || 0).toFixed(1)}`).join("");
    const [lo, hi] = c.spend_range_seen || [0, 0];
    const yt = [0, yMax / 2, yMax].map((v) => Math.round(v * 10) / 10);
    const xt = [xMax * 0.25, xMax * 0.5, xMax * 0.75];
    const gid = "bg" + Math.random().toString(36).slice(2, 7);
    const bl = c.best_level;
    const today = c.spend_now > 0 && c.roas_expected_now != null;
    const lab = (x, y, t, anchor = "middle") => `<text class="budget-ml" x="${x.toFixed(1)}" y="${y.toFixed(1)}" text-anchor="${anchor}">${esc(t)}</text>`;
    const anchorOf = (x) => (x > W - 90 ? "end" : x < PL + 50 ? "start" : "middle");
    const yb = Math.min(Y(be), H - PB);
    return `<svg class="budget-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(c.campaign)}: ROAS ${roas(c.roas_expected_now)} expected at ${esc(inr(c.spend_now))} a day; break-even ${roas(be)}">
      <defs><pattern id="${gid}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" class="budget-hatch"/></pattern></defs>
      <rect class="budget-loss" x="${PL}" y="${yb.toFixed(1)}" width="${W - PL - PR}" height="${(H - PB - yb).toFixed(1)}"/>
      ${yt.map((v) => `<line class="budget-grid-l" x1="${PL}" x2="${W - PR}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}"/><text class="budget-tk" x="${PL - 6}" y="${(Y(v) + 3.5).toFixed(1)}" text-anchor="end">${v}×</text>`).join("")}
      ${xt.map((v) => `<text class="budget-tk" x="${X(v).toFixed(1)}" y="${H - 8}" text-anchor="middle">${esc(tick(v))}</text>`).join("")}
      ${hi > 0 && X(hi) < W - PR ? `<rect x="${X(hi).toFixed(1)}" y="${PT}" width="${(W - PR - X(hi)).toFixed(1)}" height="${H - PT - PB}" style="fill:url(#${gid})"/>${big ? lab(W - PR - 4, PT + 12, "Not tried yet", "end") : ""}` : ""}
      ${lo > 0 ? `<rect x="${PL}" y="${PT}" width="${Math.max(0, X(lo) - PL).toFixed(1)}" height="${H - PT - PB}" style="fill:url(#${gid})"/>` : ""}
      <line class="budget-be" x1="${PL}" x2="${W - PR}" y1="${Y(be).toFixed(1)}" y2="${Y(be).toFixed(1)}"/>
      ${lab(W - PR - 2, Y(be) - 5, "Break-even " + roas(be), "end")}
      <path d="${line("marginal_roas")}" class="budget-mr"/>
      <path d="${line("roas")}" class="budget-cl"/>
      ${bl && bl.roas_seen != null ? `<circle class="budget-then" cx="${X(bl.spend).toFixed(1)}" cy="${Y(bl.roas_seen).toFixed(1)}" r="4.5"/>
        ${big ? lab(X(bl.spend), Y(bl.roas_seen) - 10, `Best then ${roas(bl.roas_seen)}`, anchorOf(X(bl.spend))) : ""}` : ""}
      ${today ? `<circle class="budget-today" cx="${X(c.spend_now).toFixed(1)}" cy="${Y(c.roas_expected_now).toFixed(1)}" r="5.5"/>
        ${lab(X(c.spend_now), Y(c.roas_expected_now) - 11, `Today ${roas(c.roas_expected_now)}`, anchorOf(X(c.spend_now)))}` : ""}
      <g class="budget-pd" data-pd hidden><line class="budget-pdl" x1="0" x2="0" y1="0" y2="0"/><circle r="6"/></g>
      <line class="budget-hair" x1="0" x2="0" y1="${PT}" y2="${H - PB}" hidden/>
      <circle class="budget-hdot" r="4" hidden/>
      <rect class="budget-hit" x="${PL}" y="${PT}" width="${W - PL - PR}" height="${H - PT - PB}"/>
    </svg>`;
  }

  function bindCurve(svgEl, c, be) {
    const { X, Y, xMax } = scales(c, be);
    const hit = svgEl.querySelector(".budget-hit"), hair = svgEl.querySelector(".budget-hair"), dot = svgEl.querySelector(".budget-hdot");
    const pts = c.curve || [];
    const move = (e) => {
      const r = svgEl.getBoundingClientRect();
      const sx = (e.clientX - r.left) * W / r.width;
      const s = Math.max(0, (sx - PL) / (W - PL - PR) * xMax);
      let best = pts[0];
      for (const p of pts) if (Math.abs(p.spend - s) < Math.abs(best.spend - s)) best = p;
      if (!best) return;
      hair.hidden = false; hair.setAttribute("x1", X(best.spend)); hair.setAttribute("x2", X(best.spend));
      dot.hidden = false; dot.setAttribute("cx", X(best.spend)); dot.setAttribute("cy", Y(best.roas || 0));
      const [lo, hi] = c.spend_range_seen || [0, 0];
      const guess = best.spend > hi || best.spend < lo;
      const gp = best.spend * (best.roas || 0) / be - best.spend;
      UI.tip.show(UI.tip.rows(inr(best.spend) + "/day", [
        { value: roas(best.roas), name: "ROAS", color: "var(--text)" },
        { value: roas(best.marginal_roas), name: "next ₹ earns", color: "var(--muted)", rule: true },
        { value: inr(gp * 30, { sign: true }), name: "profit after ads /mo", color: gp >= 0 ? "var(--pos)" : "var(--neg)" },
        ...(guess ? [{ value: "", name: "Not tried at this spend: a guess" }] : [])]), e.clientX, e.clientY);
    };
    hit.addEventListener("pointermove", move);
    hit.addEventListener("pointerenter", move);
    hit.addEventListener("pointerleave", () => { hair.hidden = true; dot.hidden = true; tipHide(); });
  }

  function renderCurves() {
    const cv = S.cv, be = cv.breakeven_roas, T = trust(cv);
    const live = cv.campaigns.filter((c) => c.live).sort((a, b) => (b.spend_now || 0) - (a.spend_now || 0));
    const box = root.querySelector("#bud-curves");
    box.innerHTML = live.map((c) => {
      const v = VERDICT[c.verdict] || VERDICT.hold, n = parseName(c.campaign);
      const has = (c.curve || []).some((p) => p.roas > 0);
      return `<article class="budget-cv" data-id="${esc(c.campaign_id)}">
        <header>
          <span class="budget-swatch" style="background:${cc(c.campaign_id)}"></span>
          <h3 title="${esc(c.campaign)}">${esc(n.name)}</h3>${n.stage ? `<small class="budget-stage">${esc(n.stage)}</small>` : ""}
          <span class="budget-vd v-${esc(c.verdict || "hold")}" tabindex="0" data-budtip="${esc(esc((c.why || "") + (T.low ? " Low confidence: a direction to test." : "")))}"><i aria-hidden="true"></i>${v.word}</span>
        </header>
        ${has ? `<div class="budget-plot" data-id="${esc(c.campaign_id)}">${curveSvg(c, be)}</div>` : `<div class="budget-nocurve">No revenue on its usable days yet</div>`}
        <footer>
          <span class="num"><b>${esc(inr(c.spend_now))}</b>/day</span>
          <span class="num">${c.roas_now != null && c.roas_now < be ? arrow(-1) : ""}<b>${esc(roas(c.roas_now))}</b> 14d</span>
          <span class="num" data-budtip="${esc(esc("What the next rupee of spend earns back, from the curve."))}">next ₹ <b>${esc(roas(c.marginal_roas_now))}</b></span>
          <button type="button" class="budget-more" data-open="${esc(c.campaign_id)}" aria-label="Details for ${esc(c.campaign)}">Details</button>
        </footer>
      </article>`;
    }).join("");
    box.querySelectorAll(".budget-cv").forEach((card) => {
      const c = live.find((x) => x.campaign_id === card.dataset.id);
      const svg = card.querySelector("svg.budget-svg");
      if (svg) bindCurve(svg, c, be);
      card.querySelector("[data-open]").onclick = () => openCampaign(c.campaign_id);
    });
    if (S.plan) moveDots(S.plan);
  }

  /** the plan's spend as a ring on each curve; it glides when the slider moves */
  function moveDots(plan) {
    const cv = S.cv, be = cv.breakeven_roas;
    const scopes = [root, S.drawerEl].filter((x) => x && x.isConnected);
    for (const card of scopes.flatMap((sc) => [...sc.querySelectorAll(".budget-plot[data-id]")])) {
      const c = cv.campaigns.find((x) => x.campaign_id === card.dataset.id);
      const p = plan.campaigns.find((x) => x.campaign_id === card.dataset.id);
      const g = card.querySelector("[data-pd]");
      if (!g || !c) continue;
      if (!p || p.spend_after <= 0 || p.held_no_curve || Math.abs(p.delta) < 1) { g.setAttribute("hidden", ""); continue; }
      const { X, Y } = scales(c, be);
      const y = p.roas_after_expected ?? roasAt(c, p.spend_after);
      const x0 = X(c.spend_now), y0 = Y(c.roas_expected_now ?? roasAt(c, c.spend_now));
      g.removeAttribute("hidden");
      g.style.transform = `translate(${X(p.spend_after).toFixed(1)}px, ${Y(y).toFixed(1)}px)`;
      const l = g.querySelector("line");
      l.setAttribute("x2", (x0 - X(p.spend_after)).toFixed(1)); l.setAttribute("y2", (y0 - Y(y)).toFixed(1));
      g.classList.toggle("guess", !!p.extrapolated);
    }
  }

  /* ================================================================ next ₹ earns, and the budget split */
  function renderMarginal() {
    const cv = S.cv, be = cv.breakeven_roas;
    const box = root.querySelector("#bud-marg");
    if (!box) return;
    const rows = cv.campaigns.filter((c) => c.live && c.marginal_roas_now != null)
      .map((c) => ({ label: short(c.campaign), value: +c.marginal_roas_now, color: +c.marginal_roas_now < be ? "var(--neg)" : "var(--c1)", title: `ROAS now ${roas(c.roas_expected_now ?? c.roas_now)} · ${inr(c.spend_now)}/day`, id: c.campaign_id }));
    if (!rows.length) { K.emptyState(box, { art: "chart", title: "No curves yet" }); return; }
    UI.charts.bars(box, rows, { sort: true, fmt: roas, mark: { value: be, label: `Break-even ${roas(be)}` }, max: Math.max(be * 1.15, ...rows.map((r) => r.value)),
      labelCol: "Campaign", valueCol: "Next ₹ earns", label: "What the next rupee earns per campaign, against break-even", onClick: (r) => openCampaign(r.id) });
  }

  function renderShare(p) {
    const box = root && root.querySelector("#bud-share");
    if (!box || !p) return;
    const rows = [...p.campaigns].sort((a, b) => b.spend_now - a.spend_now);
    const top = rows.slice(0, 5), rest = rows.slice(5);
    const keys = top.map((c) => ({ key: c.campaign_id, name: short(c.campaign) }));
    if (rest.length) keys.push({ key: "other", name: `Other ${rest.length}` });
    const parts = (f) => { const o = {}; top.forEach((c) => { o[c.campaign_id] = Math.max(0, f(c)); }); if (rest.length) o.other = rest.reduce((a, c) => a + Math.max(0, f(c)), 0); return o; };
    K.charts.stacked(box, [{ label: "Today", parts: parts((c) => c.spend_now) }, { label: "Plan", parts: parts((c) => c.spend_after) }],
      { keys, fmt: (v) => inr(v), height: 220, labelCol: "", label: "Daily budget split across campaigns, today and in the plan" });
  }

  /* ================================================================ planner */
  const STEP = 1000;
  function bounds() {
    const tot = (S.plan0 && S.plan0.totals.spend_now) || S.cv.campaigns.filter((c) => c.live).reduce((a, c) => a + (c.spend_now || 0), 0);
    const m = Math.max(STEP, Math.floor(tot * 0.5 / STEP) * STEP);
    return { tot, m };
  }
  const keyOf = (chg) => `${chg}|${[...S.keep].sort().join(",")}|${[...S.pause].sort().join(",")}`;
  function plan(chg) {
    const k = keyOf(chg);
    if (S.cache.has(k)) return Promise.resolve(S.cache.get(k));
    const body = { budget_change: chg };
    if (S.keep.size) body.keep = [...S.keep];
    if (S.pause.size) body.pause = [...S.pause];
    const p = api("/api/curves/plan", { method: "POST", body }).then((r) => { S.cache.set(k, r); return r; });
    S.cache.set(k, p);
    p.catch(() => S.cache.delete(k));
    return p;
  }
  const cached = (chg) => { const c = S.cache.get(keyOf(chg)); return c && !(c instanceof Promise) ? c : null; };

  async function renderPlanner() {
    const box = root.querySelector("#bud-planner");
    try {
      S.plan0 = await plan(0);
    } catch (e) {
      K.emptyState(box, { art: "chart", title: "The plan could not be worked out", action: { label: "Try again", onClick: () => renderPlanner() } });
      return;
    }
    if (!root || !root.isConnected) return;
    const { m } = bounds();
    S.change = Math.max(-m, Math.min(m, S.change));
    box.innerHTML = `
      <div class="lever budget-lever">
        <label for="bud-chg">Total daily budget ${info(`Drag to add or cut money; the plan places it. A campaign goes no higher than 2× today or 1.25× its own record; spend past its record earns only ${Math.round((S.plan0.move_efficiency || 0.8) * 100)}% of the curve and is marked as a guess. Lock keeps a campaign as it is; pause frees its money.`)}</label>
        <output class="num" for="bud-chg" id="bud-chg-out"></output>
        <span class="num">${esc(inr(-m))}</span><input id="bud-chg" type="range" min="${-m}" max="${m}" step="${STEP}" value="${S.change}"><span class="num">${esc(inr(m, { sign: true }))}</span>
      </div>
      <div class="budget-chips" id="bud-effchips"></div>
      <div class="budget-rh" aria-hidden="true"><span>Campaign</span><span>Daily spend <i class="k-now"></i>today <i class="k-arrow"></i>plan</span><span>Move</span><span>Profit /mo</span><span></span></div>
      <div class="budget-rows" id="bud-rows" role="list" aria-label="Plan per campaign"></div>`;
    const inp = box.querySelector("#bud-chg");
    let t = 0;
    const paint = () => {
      const v = +inp.value;
      S.change = v;
      inp.style.setProperty("--f", ((v + m) / (2 * m) * 100).toFixed(1) + "%");
      const tot = bounds().tot;
      const txt = v === 0 ? "Same total" : inr(v, { sign: true }) + "/day" + ` (${v > 0 ? "+" : "−"}${Math.round(Math.abs(v) / tot * 100)}%)`;
      box.querySelector("#bud-chg-out").textContent = txt;
      inp.setAttribute("aria-valuetext", txt);
    };
    inp.addEventListener("input", () => {
      paint();
      const c = cached(S.change);
      if (c) drawPlan(c); else root.classList.add("budget-pending");
      clearTimeout(t); t = setTimeout(() => refresh(), 250);
    });
    inp.addEventListener("change", () => { clearTimeout(t); t = setTimeout(() => refresh(), 250); });
    paint();
    await refresh();
    sweep();
  }

  async function refresh() {
    const chg = S.change;
    try {
      const p = await plan(chg);
      if (chg === S.change && root.isConnected) { drawPlan(p); root.classList.remove("budget-pending"); }
    } catch (e) {
      UI.toast(e.message, "err");
    }
  }

  /* every slider step for the current lock/pause set, quietly in the background, so dragging is live */
  async function sweep() {
    const tok = ++S.sweepTok, { m } = bounds();
    const steps = [];
    for (let v = 0; v <= m; v += STEP) { steps.push(v); if (v) steps.push(-v); }
    for (const v of steps) {
      if (tok !== S.sweepTok || !root || !root.isConnected) return;
      if (cached(v)) continue;
      try { await plan(v); } catch (e) { return; }
    }
  }

  /** the plan as one plain sentence: shown only behind the status (i) */
  function takeaway(p) {
    const ups = p.campaigns.filter((c) => c.delta >= 1).sort((a, b) => b.delta - a.delta);
    const downs = p.campaigns.filter((c) => c.delta <= -1).sort((a, b) => a.delta - b.delta);
    const nm = (list) => `${short(list[0].campaign)}${list.length > 1 ? ` and ${list.length - 1} more` : ""}`;
    const sum = (list) => list.reduce((a, c) => a + Math.abs(c.delta), 0);
    if (!ups.length && !downs.length) return "Today's split is already the best the curves can find.";
    // opinionated: never tell the owner to move money into a campaign that loses profit on the extra spend
    const be = p.breakeven_roas, dp = (c) => (be ? (c.revenue_after - c.revenue_now) / be - c.delta : 0);
    const losingUps = ups.filter((c) => dp(c) < -1);
    if (downs.length && ups.length && losingUps.length === ups.length) {
      return `Cut ${inr(sum(downs))}/day from ${nm(downs)}. Every campaign loses money on extra spend, so bank the cut: moving it to ${nm(ups)} would lose ${inr(Math.abs(losingUps.reduce((a, c) => a + dp(c), 0)) * 30)}/mo. Lower the total budget to keep it.`;
    }
    if (ups.length && downs.length && Math.abs(p.budget_change || 0) < 1) return `Move ${inr(sum(downs))}/day from ${nm(downs)} to ${nm(ups)}.`;
    const parts = [];
    if (ups.length) parts.push(`add ${inr(sum(ups))}/day to ${nm(ups)}`);
    if (downs.length) parts.push(`cut ${inr(sum(downs))}/day from ${nm(downs)}`);
    const s = parts.join(", ");
    return s.charAt(0).toUpperCase() + s.slice(1) + ".";
  }

  /** the metric header, rebuilt from each plan */
  function header(p) {
    const T = trust(S.cv), t = p.totals, be = p.breakeven_roas;
    const dV = t.revenue_after - t.revenue_now, dS = t.spend_after - t.spend_now;
    const [lo, hi] = gpRange(dV, dS, be, T.err);
    const gp = t.gross_profit_change;
    const moved = p.campaigns.some((c) => Math.abs(c.delta) >= 1);
    const cand = T.low ? stepCandidate(S.cv) : null;
    const notes = [];
    if (T.low) notes.push(`If the curves miss by their usual ${Math.round(T.err * 100)}%: ${inr(lo * 30, { sign: true })} to ${inr(hi * 30, { sign: true })} a month. Read the direction, not the rupees.`);
    if (t.unallocated > 0) notes.push(`${inr(t.unallocated)}/day not placed: every campaign is at its cap (2× today or 1.25× its own record).`);
    if (t.unallocated < 0) notes.push(`${inr(-t.unallocated)}/day could not be cut.`);
    const rel = (a, b) => (b ? a / b - 1 : null);
    return K.takeaway({
      verdict: !moved ? "neutral" : T.low ? "attention" : gp >= 0 ? "good" : "bad",
      status: !moved ? "Split already best" : T.low ? "Low confidence" : gp >= 0 ? "Plan adds profit" : "Plan costs profit",
      say: takeaway(p),
      notes,
      numbers: [
        { id: "bd-gp", label: "Profit after ads, a month", num: gp * 30, fmt: (v) => inr(v, { sign: true }), sub: `${inr(gp, { sign: true })}/day`,
          help: `What the plan does to profit after ads (revenue ÷ break-even ROAS ${roas(be)} − spend) if it runs 30 days. Curves fitted ${day(S.cv.from)}–${day(S.cv.to)}, sale days left out.` },
        { id: "bd-sp", label: "Spend a day", num: t.spend_after, fmt: (v) => inr(v), delta: Math.abs(dS) >= 1 ? rel(t.spend_after, t.spend_now) : null, good: "none",
          deltaTitle: "vs today's spend", sub: Math.abs(dS) >= 1 ? `today ${inr(t.spend_now)}` : "same as today" },
        { id: "bd-roas", label: K.term("roas"), value: roas(t.roas_after), delta: t.roas_now ? rel(t.roas_after, t.roas_now) : null, deltaTitle: "vs today", sub: `b/e ${roas(be)}`,
          help: `Break-even ${roas(be)}: under it, ads cost more than they make.` },
        { id: "bd-rev", label: "Revenue a day", num: t.revenue_after, fmt: (v) => inr(v), delta: Math.abs(dV) >= 1 ? rel(t.revenue_after, t.revenue_now) : null, deltaTitle: "vs today", sub: "curve's expected" },
        { id: "bd-miss", label: "Curves miss", value: Math.round(T.err * 100) + "%", sub: T.naive != null ? `guess ${Math.round(T.naive * 100)}%` : "30-day revenue",
          help: "How far the curves' 30-day revenue forecast missed on held-out days. A simple guess (last month repeated) is the bar to beat." },
      ],
      action: cand ? { label: "Step test", onClick: () => openCampaign(cand.campaign_id) } : null,
    });
  }

  function drawPlan(p) {
    S.plan = p;
    const T = trust(S.cv), t = p.totals;
    const nh = header(p);
    if (S.head && S.head.isConnected) { if (S.head.dataset.real) nh.classList.remove("k-in"); S.head.replaceWith(nh); } else if (root) root.prepend(nh);
    nh.dataset.real = "1";   // later redraws (the slider) swap in place without the entrance motion
    S.head = nh;
    const chips = root.querySelector("#bud-effchips");
    if (chips) chips.innerHTML = [
      t.unallocated > 0 ? `<span class="budget-chip" tabindex="0" data-budtip="${esc(esc("Every campaign is at its cap: 2× today or 1.25× its own record."))}">${ICON.bang}${esc(inr(t.unallocated))}/day not placed</span>` : "",
      t.unallocated < 0 ? `<span class="budget-chip">${ICON.bang}${esc(inr(-t.unallocated))}/day could not be cut</span>` : "",
      T.low ? `<span class="budget-chip" tabindex="0" data-budtip="${esc(esc(`If the curves miss by their usual ${Math.round(T.err * 100)}%. Read the direction, not the rupees.`))}">${ICON.bang}Low confidence</span>` : "",
    ].join("");
    drawRows(p, T);
    moveDots(p);
    renderShare(p);
    renderCompare();
  }

  /* per campaign: today (ghost) and the plan (arrow), the move, its profit effect, lock and pause */
  function drawRows(p, T) {
    const be = p.breakeven_roas;
    const box = root.querySelector("#bud-rows");
    if (!box) return;
    const rows = [...p.campaigns].sort((a, b) => b.spend_now - a.spend_now);
    const mx = Math.max(...rows.map((c) => Math.max(c.spend_now, c.spend_after, c.historical_max_spend || 0)), 1) * 1.04;
    const sig = rows.map((c) => c.campaign_id).join("|");
    if (box.dataset.sig !== sig) {
      box.dataset.sig = sig;
      box.innerHTML = rows.map((c) => {
        const n = parseName(c.campaign);
        return `<div class="budget-row" role="listitem" data-id="${esc(c.campaign_id)}">
          <button type="button" class="budget-nm" data-open="${esc(c.campaign_id)}" title="${esc(c.campaign)}"><span class="budget-swatch" style="background:${cc(c.campaign_id)}"></span><span>${esc(n.name)}</span>${n.stage ? `<small class="budget-stage">${esc(n.stage)}</small>` : ""}</button>
          <span class="budget-trk" tabindex="0"><i class="budget-was"></i><i class="budget-mv"></i><i class="budget-rec"></i></span>
          <span class="budget-d num"></span>
          <span class="budget-p num"></span>
          <span class="budget-tgs">
            <button type="button" class="budget-tg" data-keep="${esc(c.campaign_id)}" aria-label="Lock ${esc(n.name)}">${ICON.lock}</button>
            <button type="button" class="budget-tg" data-pause="${esc(c.campaign_id)}" aria-label="Pause ${esc(n.name)}">${ICON.pause}</button>
          </span>
        </div>`;
      }).join("");
      box.querySelectorAll("[data-keep]").forEach((b) => (b.onclick = () => toggleSet(S.keep, b.dataset.keep)));
      box.querySelectorAll("[data-pause]").forEach((b) => (b.onclick = () => { S.keep.delete(b.dataset.pause); toggleSet(S.pause, b.dataset.pause); }));
      box.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => openCampaign(b.dataset.open)));
    }
    for (const c of rows) {
      const row = box.querySelector(`.budget-row[data-id="${CSS.escape(c.campaign_id)}"]`);
      if (!row) continue;
      const locked = S.keep.has(c.campaign_id), paused = S.pause.has(c.campaign_id);
      const d = c.delta, dp = (c.revenue_after - c.revenue_now) / be - d;
      const moved = Math.abs(d) >= 1;
      row.classList.toggle("is-paused", paused);
      row.classList.toggle("is-locked", locked);
      row.querySelector(".budget-was").style.width = pct(c.spend_now, mx);
      const mv = row.querySelector(".budget-mv");
      mv.className = "budget-mv " + (moved ? (d > 0 ? "up" : "down") : "none") + (c.extrapolated ? " guess" : "");
      mv.style.left = pct(Math.min(c.spend_now, c.spend_after), mx);
      mv.style.width = pct(Math.abs(d), mx);
      const rec = row.querySelector(".budget-rec");
      rec.hidden = !c.historical_max_spend;
      if (c.historical_max_spend) rec.style.left = pct(c.historical_max_spend, mx);
      row.querySelector(".budget-d").innerHTML = moved ? `<span class="budget-dd">${d > 0 ? "+" : "−"}${esc(inr(Math.abs(d)))}</span>` : `<span class="budget-mute">${paused ? "off" : locked ? "locked" : "—"}</span>`;
      const pe = row.querySelector(".budget-p");
      pe.className = "budget-p num" + (T.low ? " budget-dim" : "");
      pe.innerHTML = Math.abs(dp) < 1 ? "—" : arrow(dp) + esc(inr(dp * 30, { sign: true }));
      const trk = row.querySelector(".budget-trk");
      const after = c.spend_after > 0 ? roas(c.roas_after_expected) : "off";
      trk.setAttribute("aria-label", `${short(c.campaign)}: ${inr(c.spend_now)} to ${inr(c.spend_after)} a day, ROAS ${roas(c.roas_now_expected)} to ${after}`);
      trk.dataset.budtip = (`<b>${esc(short(c.campaign))}</b><br>${esc(inr(c.spend_now))} → <b>${esc(inr(c.spend_after))}</b>/day<br>ROAS ${esc(roas(c.roas_now_expected))} → ${esc(after)}<br>Profit after ads ${esc(inr(dp * 30, { sign: true }))}/mo` +
        (c.historical_max_spend ? `<br>Its record ${esc(inr(c.historical_max_spend))}/day` : "") + (c.extrapolated ? "<br>Past its record: a guess" : "") + (c.held_no_curve ? "<br>No curve yet, so not moved" : ""));
      const kb = row.querySelector("[data-keep]"), pb = row.querySelector("[data-pause]");
      kb.setAttribute("aria-pressed", String(locked)); kb.disabled = paused;
      kb.dataset.budtip = (locked ? "Locked: stays as it is" : "Lock at today's spend");
      pb.setAttribute("aria-pressed", String(paused));
      pb.dataset.budtip = (paused ? "Paused: its money moves to the others" : "Pause and move its money");
    }
  }

  function toggleSet(set, id) {
    if (set.has(id)) set.delete(id); else set.add(id);
    root.classList.add("budget-pending");
    refresh().then(() => sweep());
  }

  /* ================================================================ step down or pause */
  function renderCompare() {
    const cv = S.cv, T = trust(cv), be = cv.breakeven_roas;
    const box = root && root.querySelector("#bud-compare");
    if (!box) return;
    const list = cv.campaigns.filter((c) => c.live && (c.verdict === "step_down" || c.verdict === "pause") && c.gp_per_day_now != null);
    const fromPlan = (S.plan && S.plan.pause_vs_step_down) || [];
    if (!list.length) { K.emptyState(box, { art: "calm", title: "Nothing to step down" }); return; }
    const rows = list.map((c) => {
      const tgt = c.verdict === "pause" ? 0 : c.target_spend;
      const opts = [
        { k: "Now", s: c.spend_now, gp: c.gp_per_day_now },
        { k: "Step down", s: tgt || null, gp: tgt ? c.gp_per_day_at_target : null },
        { k: "Pause", s: 0, gp: 0 },
      ].filter((o) => o.gp != null);
      const pv = fromPlan.find((x) => x.campaign_id === c.campaign_id);
      if (pv && !tgt) opts.splice(1, 0, { k: "Step down", s: pv.step_down_spend, gp: pv.gp_per_day_if_stepped_down });
      return { c, opts };
    });
    const ext = Math.max(1, ...rows.flatMap((r) => r.opts.map((o) => Math.abs(o.gp))));
    box.innerHTML = `<div class="budget-cmp">
      ${rows.map(({ c, opts }) => {
        const bestK = opts.reduce((b, o) => (o.gp > b.gp ? o : b), opts[0]).k;
        return `<div class="budget-cmpc">
          <div class="budget-cmph"><span class="budget-swatch" style="background:${cc(c.campaign_id)}"></span><b title="${esc(c.campaign)}">${esc(short(c.campaign))}</b>
            <span class="budget-vd v-${bestK === "Now" ? "hold" : bestK === "Pause" ? "pause" : "step_down"}"><i aria-hidden="true"></i>${bestK === "Pause" ? "Pause wins" : bestK === "Now" ? "Keep" : "Step down wins"}</span></div>
          ${opts.map((o) => {
            const [lo, hi] = gpRange((o.gp + o.s) * be, o.s, be, T.err);
            return `<div class="budget-dv ${o.k === bestK ? "best" : ""}">
              <span>${esc(o.k)}<small class="num">${o.s ? esc(inr(o.s)) + "/day" : "₹0/day"}</small></span>
              <span class="budget-dvt" ${T.low && o.s ? `data-budtip="${esc(esc(`If the curve misses by its usual ${Math.round(T.err * 100)}%: ${inr(lo * 30, { sign: true })} to ${inr(hi * 30, { sign: true })} a month`))}" tabindex="0"` : ""}>
                <i class="${o.gp >= 0 ? "p" : "n"}" style="width:${(50 * Math.abs(o.gp) / ext).toFixed(1)}%"></i></span>
              <b class="num">${esc(inr(o.gp * 30, { sign: true }))}<small>/mo</small></b>
            </div>`;
          }).join("")}
        </div>`;
      }).join("")}
      </div>`;
  }

  /* ================================================================ campaign drawer */
  function openCampaign(id) {
    const cv = S.cv, be = cv.breakeven_roas, T = trust(cv);
    const c = cv.campaigns.find((x) => x.campaign_id === id);
    if (!c) return;
    const v = VERDICT[c.verdict] || VERDICT.hold;
    const kv = (k, val) => `<div><dt>${k}</dt><dd>${val}</dd></div>`;
    const f = c.fit || {};
    const has = (c.curve || []).some((p) => p.roas > 0);
    const gpm = (x) => `${arrow(x)}${esc(inr(x * 30, { sign: true }))}<small>/mo</small>`;
    let h = c.why ? `<p class="budget-why">${esc(c.why)}</p>` : "";
    if (has) h += `<div class="budget-plot big" data-id="${esc(c.campaign_id)}">${curveSvg(c, be, { big: true })}</div>`;
    h += `<dl class="budget-kv">
      ${kv("Spend now", `${esc(inr(c.spend_now))}<small>/day</small>`)}
      ${kv("ROAS, 14 days", esc(roas(c.roas_now)))}
      ${kv("Next ₹ earns", esc(roas(c.marginal_roas_now)))}
      ${c.gp_per_day_now != null ? kv("Profit after ads now", gpm(c.gp_per_day_now)) : ""}
      ${c.target_spend != null ? kv("Suggested", `${esc(inr(c.target_spend))}<small>/day</small>`) : ""}
      ${c.gp_per_day_at_target != null ? kv("At suggested", gpm(c.gp_per_day_at_target)) : ""}
      ${c.optimal_spend != null ? kv("Profit peaks near", `${esc(inr(c.optimal_spend))}<small>/day</small>`) : ""}
      ${c.best_level ? kv(`Best, then ${info(`Best 28 non-sale days, ${winText(c.best_level.window)}. ROAS has fallen since even at the same spend: fatigue or season, not budget. The curve expects ${roas(c.best_level.roas_expected)} there now.`)}`, `${esc(roas(c.best_level.roas_seen))} at ${esc(inr(c.best_level.spend))}`) : ""}
    </dl>
    <div class="budget-chips">
      <span class="budget-chip">${f.source === "own" ? "Own slope" : "Account's slope"} <b class="num">${esc((c.elasticity_b ?? 0).toFixed(2))}</b></span>
      <span class="budget-chip num">${f.days || 0} usable days</span>
      ${f.r2 != null ? `<span class="budget-chip num">Fit r² ${esc(f.r2.toFixed(2))}</span>` : ""}
      ${c.spend_range_seen ? `<span class="budget-chip num">Tried ${esc(inr(c.spend_range_seen[0]))}–${esc(inr(c.spend_range_seen[1]))}/day</span>` : ""}
      ${f.holdout_mape != null ? `<span class="budget-chip num">Test miss ${Math.round(f.holdout_mape * 100)}% vs simple ${Math.round((f.holdout_naive_mape ?? 0) * 100)}%</span>` : ""}
      ${f.holdout_direction_hit != null ? `<span class="budget-chip">${f.holdout_direction_hit ? "Called the direction" : "Missed the direction"}</span>` : ""}
    </div>`;
    if (c.steps && c.steps.length) h += `<div class="budget-scroll"><table class="budget-table"><thead><tr><th>Its usual spend</th><th class="n">Spend a day</th><th class="n">Curve expects</th><th class="n">Seen</th><th class="n">Days</th></tr></thead><tbody>
      ${c.steps.map((s) => `<tr><td>${s.percentile === 10 ? "Low" : s.percentile === 50 ? "Typical" : "High"}</td><td class="n">${esc(inr(s.spend))}</td><td class="n">${esc(roas(s.roas_expected))}</td><td class="n">${esc(roas(s.roas_seen))}</td><td class="n">${s.days_seen}</td></tr>`).join("")}</tbody></table></div>`;
    if (has) h += `<details class="budget-det"><summary>Curve table</summary><div class="budget-scroll"><table class="budget-table"><thead><tr><th class="n">Spend a day</th><th class="n">ROAS</th><th class="n">Next ₹ earns</th></tr></thead><tbody>
      ${c.curve.map((p) => `<tr><td class="n">${esc(inr(p.spend))}</td><td class="n">${esc(roas(p.roas))}</td><td class="n">${esc(roas(p.marginal_roas))}</td></tr>`).join("")}</tbody></table></div></details>`;
    if (T.low) h += `<p class="budget-note">${ICON.bang}Curves miss more than a simple guess on this account: use this as a direction and confirm with a step test.</p>`;
    UI.drawer({
      title: short(c.campaign), sub: c.campaign, width: "min(600px,100vw)",
      tags: [{ label: v.word, kind: v.cls }, { label: c.live ? "Live" : "Off", kind: "hold" }],
      body(el) {
        el.classList.add("budget-db");
        el.innerHTML = h;
        bindTips(el);
        S.drawerEl = el;
        const svg = el.querySelector("svg.budget-svg");
        if (svg) { bindCurve(svg, c, be); if (S.plan) moveDots(S.plan); }
      },
    });
  }

  /* ================================================================ register */
  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: ID,
    label: "Budget",
    icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 20h18"/><path d="M4 17c3-7 6-10 16-11"/><circle cx="11" cy="10.2" r="2.2"/></svg>',
    render,
    about: ABOUT,
  });
})();
