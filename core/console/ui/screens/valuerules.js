/* Value rules: which people, places, devices and placements to bid more (or less) for, from this brand's own history,
   and one click to put them on a campaign or an ad set through the owner's approval.
   Tabs: Account rules, Live campaigns, New campaign, Past campaigns (GET /api/desk/value-rules/plan?basis=&days=, POST
   .../plan/new and .../plan/attach; core/engine/value_rules_plan.py), with a goal (POAS, ROAS, order value) and a
   look-back window; Per ad set is the view below.
   Metric header (ad sets that can take rules, ones with rules, the permission, break-even), then cards:
     one card per ad set with rules: the ordered rules (each with spend, purchases, ROAS against the ad set's own,
       the shrunk true ratio with its 90% range, confidence), the overlap note, the expected impact (an estimate),
       segments to watch, and the buttons: Apply to this ad set (the Ads Manager sheet, then Attach with the rule
       set's ID), Publish (when staged), Switch off (when live); once live, the before / after readout
     ad sets with no rules yet (why), ad sets that cannot take rules (why), the location economics (state table)
   Reads GET /api/desk/value-rules. Writes POST /api/desk/value-rules/apply and /refresh (owner). Styles: valuerules.css (vr-). */
(() => {
  "use strict";
  const { h, fmt } = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 18h16"/><path d="M7 18V9"/><path d="M12 18V5"/><path d="M17 18v-6"/><path d="M5 9h4M10 5h4M15 12h4"/></svg>';
  const ok = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(+v);
  const pct = (v) => (ok(v) ? `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(Math.round(v * 100))}%` : "—");
  const x2 = (v) => (ok(v) ? (+v).toFixed(2) + "×" : "—");
  const CONF = { high: ["Firm", "good"], medium: ["Likely", "neutral"], low: ["Hunch", "attention"] };
  const STATUS = { draft: ["Proposed", "neutral"], sheet_made: ["Sheet made", "neutral"], staged: ["Staged, not live", "attention"],
    applied: ["Live", "good"], rollback_staged: ["Switch-off staged", "attention"], rolled_back: ["Switched off", "neutral"],
    no_rules: ["No rules yet", "neutral"], ineligible: ["Cannot take rules", "neutral"] };
  const DIM = { age_gender: "Age and gender", age: "Age", gender: "Gender", device: "Device", placement: "Placement", region: "Location" };
  let S = { el: null };

  function render(el, ctx, { fresh = false } = {}) {
    S.el = el;
    el.classList.add("vr");
    K.skeleton(el, "dashboard");
    const my = (S.token = (S.token || 0) + 1);
    if (P.tab !== "adset") {
      return ctx.api(planUrl(), { fresh }).then((d) => { if (my === S.token) drawPlan(el, d, ctx); },
        (e) => { if (my === S.token) K.emptyState(el, { art: "chart", title: "Could not plan the value rules: " + e.message, action: { label: "Try again", onClick: () => render(el, ctx, { fresh: true }) } }); });
    }
    return ctx.api("/api/desk/value-rules", { fresh }).then((d) => { if (my === S.token) draw(el, d, ctx); },
      (e) => K.emptyState(el, { art: "chart", title: "Could not read the value rules: " + e.message, action: { label: "Try again", onClick: () => render(el, ctx, { fresh: true }) } }));
  }

  async function post(ctx, path, body) {
    return ctx.api(path, { method: "POST", body });
  }

  async function recompute(ctx) {
    try {
      const r = await post(ctx, "/api/desk/value-rules/refresh", {});
      K.toast(`Recomputed: ${(r.counts && r.counts.with_rules) || 0} ad sets with rules. Nothing was sent to Meta.`, "ok");
      render(S.el, ctx, { fresh: true });
    } catch (e) { K.toast(e.message, "err"); }
  }

  /* ------------------------------------------------------------------ the header */
  function header(d, ctx) {
    const A = d.adsets || [];
    const el = A.filter((a) => a.eligible), wr = A.filter((a) => (a.rules || []).length);
    const live = A.filter((a) => a.action && a.action.status === "applied").length;
    const mode = { read: "Read only", draft: "Draft", publish: "Publish" }[d.mode] || "—";
    return K.takeaway({
      verdict: wr.length ? "good" : "neutral",
      status: wr.length ? `${wr.length} ad set${wr.length === 1 ? "" : "s"} with rules` : "No rules yet",
      say: wr.length
        ? `Proposed from ${d.as_of ? fmt.date(d.as_of, { year: true }) : "the latest"} data. Each rule says how much more (or less) a sale from that group is worth to you, from your own numbers.`
        : "No group differs from its ad set's average by enough, with enough sales behind it, to justify a rule yet. The segments to watch are listed per ad set.",
      notes: [d.connector && d.connector.say, d.warning, ...(d.missing || [])].filter(Boolean),
      numbers: [
        { id: "vr-el", label: "Can take rules", num: el.length, fmt: fmt.num, sub: `of ${A.length} ad sets`,
          help: "Running ad sets on Highest volume or Cost per result goal that spent enough in 30 days. Meta does not allow value rules with a ROAS goal or a bid cap." },
        { id: "vr-wr", label: "With rules", num: wr.length, fmt: fmt.num, sub: live ? `${live} live` : "none live",
          help: "Ad sets where at least one group's evidence is strong enough for a rule." },
        { id: "vr-mode", label: "Permission", value: mode, sub: d.route === "mcp" ? "Meta connector" : d.route || null, help: d.mode_say || "" },
        { id: "vr-be", label: "Break-even", value: x2(d.breakeven_roas), sub: "ROAS", help: "The brand's own break-even ROAS. Profit per rupee and the impact estimate use it." },
      ],
      action: { label: "Recompute", onClick: () => recompute(ctx) },
      more: { title: "How the rules are made", body: (b) => b.append(
        h("section", { class: "dr-sec" }, h("h3", null, "Method"), h("p", null,
          "Each group's sales value per rupee is compared with its own ad set's (or campaign's) average. Groups with few sales are pulled toward the average (empirical-Bayes shrinkage), so a lucky month does not become a rule. A rule needs enough spend and sales, a change of at least " +
          pct((d.knobs || {}).min_effect) + ", and at least 'likely' confidence. Changes are kept between " + pct((d.knobs || {}).band_low) + " and " + pct((d.knobs || {}).band_high) + ".")),
        d.location_method ? h("section", { class: "dr-sec" }, h("h3", null, "Location"), h("p", null, d.location_method)) : null,
        h("section", { class: "dr-sec" }, h("h3", null, "Sources"), h("ul", null, (d.sources || []).map((s) => h("li", null, `${DIM[s.dimension] || s.dimension}: ${s.source}`)))),
        h("section", { class: "dr-sec" }, h("h3", null, "Spend check"), h("ul", null, (d.reconcile || []).map((r) =>
          h("li", null, `${DIM[r.dimension] || r.dimension} (${r.level}, ${r.window}): ${fmt.inr(r.breakdown_spend)} in the breakdown vs ${fmt.inr(r.warehouse_spend)} in the daily numbers (${ok(r.gap_pct) ? r.gap_pct + "%" : "—"})${r.worst_month ? `; widest month ${r.worst_month} ${r.worst_month_gap_pct}%` : ""}`))))) },
    });
  }

  /* ------------------------------------------------------------------ one ad set */
  function ruleRow(r) {
    const c = CONF[r.confidence] || CONF.low;
    const row = h("tr", null,
      h("td", { class: "n num" }, String(r.order || "")),
      h("td", null, h("b", null, r.label), h("small", { class: "vr-dim" }, `${DIM[r.dimension] || r.dimension} · ${r.level === "adset" ? "this ad set" : r.level === "account" ? "whole account" : "its campaign"}${r.value_kind && r.value_kind !== "ROAS" ? " · " + r.value_kind : ""}`)),
      h("td", { class: ["n", "num", "vr-adj", r.adj > 0 ? "up" : "down"] }, pct(r.adj)),
      h("td", { class: "n num" }, fmt.inr(r.spend)),
      h("td", { class: "n num" }, ok(r.purchases) ? (+r.purchases).toFixed(r.purchases % 1 ? 1 : 0) : "—"),
      h("td", { class: "n num" }, `${x2(r.roas)} vs ${x2(r.base_roas)}`),
      h("td", { class: "n num" }, `${x2(r.true_ratio)} (${x2(r.lo90)}–${x2(r.hi90)})`),
      h("td", null, K.chip(c[0], c[1])));
    const site = r.site && ok(r.site.cvr_ratio) ? ` Site conversion rate here is ${x2(r.site.cvr_ratio)} the site average (GA4, ${fmt.num(r.site.sessions)} sessions).` : "";
    K.tip(row, `${r.label}: sales value per rupee ${x2(r.ratio)} its average on its own numbers; ${x2(r.true_ratio)} after pulling toward the average${r.orders_in_state ? `, from ${r.orders_in_state} store orders` : ""}. 90% range ${x2(r.lo90)} to ${x2(r.hi90)}.${site}`);
    return row;
  }

  function rulesTable(rules) {
    return h("div", { class: "vr-tv" }, h("table", { class: "t" },
      h("thead", null, h("tr", null, ["#", "Rule", "Bid change", "Spend", "Sales", "ROAS vs average", "Worth vs average (90%)", "Confidence"]
        .map((x, i) => h("th", { scope: "col", class: i && i < 7 && i > 1 ? "n" : null }, x)))),
      h("tbody", null, rules.map(ruleRow))));
  }

  function impactBox(a) {
    const I = a.impact;
    if (!I) return null;
    const lo = I.roas_lift_low, hi = I.roas_lift_high;
    return h("div", { class: "vr-imp" },
      K.stats([
        { label: "Return per rupee (estimate)", value: lo === hi ? pct(lo) : `${pct(lo)} to ${pct(hi)}`, help: I.how },
        ok(I.profit_30d_low) ? { label: "Extra profit, 30 days (estimate)", value: I.profit_30d_low === I.profit_30d_high ? fmt.inr(I.profit_30d_low, { sign: true }) : `${fmt.inr(I.profit_30d_low, { sign: true })} to ${fmt.inr(I.profit_30d_high, { sign: true })}`, help: I.profit_how } : null,
        { label: "Spend, 30 days", value: fmt.inr(a.spend_30d), sub: `${fmt.num(a.purchases_30d || 0)} sales · ${x2(a.roas_30d)}` }]));
  }

  function readoutBox(R) {
    if (!R || R.error) return R && R.error ? h("p", { class: "vr-note" }, "Readout: " + R.error) : null;
    const call = { keep: ["Keep", "good"], roll_back: ["Suggest switching off", "bad"], too_early: ["Too early", "neutral"] }[R.call] || ["—", "neutral"];
    return h("div", { class: "vr-read" }, h("div", { class: "vr-read-h" }, h("b", null, `Since ${fmt.date(String(R.applied_at).slice(0, 10))}`), K.chip(call[0], call[1])),
      K.stats([
        { label: `${R.window_days} days before`, value: x2(R.before.roas), sub: `${fmt.inr(R.before.spend)} · ${fmt.num(R.before.purchases)} sales` },
        { label: `After (${Math.min(R.days_since, R.window_days)} days)`, value: x2(R.after.roas), sub: `${fmt.inr(R.after.spend)} · ${fmt.num(R.after.purchases)} sales` },
        { label: "Cost per sale", value: `${ok(R.before.cpa) ? fmt.inr(R.before.cpa) : "—"} → ${ok(R.after.cpa) ? fmt.inr(R.after.cpa) : "—"}` }]),
      h("p", { class: "vr-note" }, R.why + " " + R.note));
  }

  function adsetCard(a, d, ctx) {
    const st = (a.action && a.action.status) || a.status || "draft";
    const s = STATUS[st] || STATUS.draft;
    const btns = [];
    if ((a.rules || []).length && st !== "applied" && st !== "staged")
      btns.push(h("button", { type: "button", class: "btn primary sm", onclick: () => applyFlow(a, d, ctx) }, "Apply to this ad set"));
    if ((st === "staged" || st === "rollback_staged"))
      btns.push(h("button", { type: "button", class: "btn primary sm", disabled: d.mode !== "publish" ? "" : null,
        title: d.mode !== "publish" ? "Draft permission: publish it in Ads Manager" : null, onclick: () => publishFlow(a, d, ctx) }, "Publish"));
    if (st === "applied" || st === "staged")
      btns.push(h("button", { type: "button", class: "btn danger sm", onclick: () => rollbackFlow(a, d, ctx) }, "Switch off"));
    const last = a.action && a.action.last_attempt;
    const body = h("div", { class: "vr-body" },
      h("div", { class: "vr-meta" }, K.chip(s[0], s[1]), a.action && a.action.rule_set_id ? h("span", { class: "vr-rs num" }, `Rule set ${a.action.rule_set_id}`) : null,
        (a.limited || []).map((x) => h("span", { class: "vr-lim" }, x))),
      last ? h("p", { class: ["vr-note", last.status === "failed" && "err"] }, `Last try: ${last.result}`) : null,
      rulesTable(a.rules),
      a.overlap ? h("p", { class: "vr-note" }, a.overlap) : null,
      impactBox(a),
      a.readout ? readoutBox(a.readout) : null,
      (a.watch || []).length ? K.details({ title: "Watch", sub: "Look different, but the evidence is thin", body: (b) => b.append(rulesTable(a.watch.map((w, i) => ({ ...w, order: "" })))) }, `Watch (${a.watch.length})`) : null,
      h("div", { class: "vr-btns" }, btns));
    return K.card({ id: "vr-" + a.adset_id, title: a.adset_name || a.adset_id, span: 12, sub: a.campaign_name, body,
      help: `Ad set ${a.adset_id}. Levels used: ${Object.entries(a.levels_used || {}).map(([k, v]) => `${DIM[k] || k} from the ${v}`).join("; ")}.` });
  }

  /* ------------------------------------------------------------------ the flows (every one through the owner's approval) */
  function modeLine(d) {
    return h("p", { class: ["ads-m-safe", d.mode === "read" && "dry"] }, d.mode_say || "");
  }

  function applyFlow(a, d, ctx) {
    const inp = h("input", { type: "text", inputmode: "numeric", class: "field", placeholder: "Rule set ID from Ads Manager", "aria-label": "Rule set ID" });
    window.UI.modal({
      title: "Apply value rules to this ad set",
      body: async (b) => {
        b.append(h("p", { class: "ads-m-name" }, a.adset_name), h("p", { class: "vr-note" }, "Loading the setup sheet..."));
        try {
          const r = await post(ctx, "/api/desk/value-rules/apply", { adset_id: a.adset_id, step: "sheet" });
          const sh = r.sheet || {};
          b.replaceChildren(
            h("p", { class: "ads-m-name" }, a.adset_name),
            h("p", { class: "vr-note" }, d.connector ? d.connector.say : ""),
            h("ol", { class: "vr-steps" }, (sh.steps || []).map((x) => h("li", null, x))),
            h("div", { class: "vr-sheet" }, h("div", { class: "vr-sheet-h" }, h("span", null, "Rule set name"), h("b", null, sh.rule_set_name || "")),
              h("table", { class: "t" }, h("thead", null, h("tr", null, h("th", null, "#"), h("th", null, "Criteria"), h("th", null, "Change"))),
                h("tbody", null, (sh.rules || []).map((x) => h("tr", null, h("td", { class: "num" }, String(x.order)), h("td", null, x.criteria.join(" and ")), h("td", { class: "num" }, x.change)))))),
            sh.region_note ? h("p", { class: "vr-note" }, sh.region_note) : null,
            h("p", { class: "vr-links" }, sh.links && sh.links.ad_set ? h("a", { class: "lnk", href: sh.links.ad_set, target: "_blank", rel: "noopener" }, "Open this ad set in Ads Manager") : null,
              h("button", { type: "button", class: "btn text sm", onclick: () => { navigator.clipboard && navigator.clipboard.writeText(JSON.stringify(sh.api_body, null, 2)); K.toast("API body copied.", "ok"); } }, "Copy the API body")),
            h("label", { class: "ads-fl" }, h("span", null, "Rule set ID"), inp),
            h("p", { class: "vr-note" }, sh.warning || d.warning || ""),
            modeLine(d));
          setTimeout(() => inp.focus(), 50);
        } catch (e) { b.append(h("p", { class: "vr-note err" }, e.message)); }
      },
      actions: [{ label: "Close", kind: "line" },
        { label: d.mode === "read" ? "Record attach (dry run)" : "Attach (staged in Meta's draft)", kind: "primary", onClick: () => {
          const id = (inp.value || "").trim();
          if (!/^\d{5,30}$/.test(id)) { K.toast("Paste the rule set's ID (digits) from Ads Manager first.", "warn"); return false; }
          return send(ctx, { adset_id: a.adset_id, step: "attach", rule_set_id: id });
        } }],
    });
  }

  function publishFlow(a, d, ctx) {
    window.UI.modal({
      title: "Publish the staged change?",
      body: (b) => b.append(h("p", { class: "ads-m-name" }, a.adset_name),
        h("p", { class: "vr-note" }, (a.action && a.action.status === "rollback_staged") ? "This switches the value rules off on this ad set." :
          `This makes value rule set ${(a.action && a.action.rule_set_id) || ""} live on this ad set. Its on/off status does not change.`),
        h("p", { class: "vr-note" }, "Publishing makes every change staged on this ad set in Meta's draft live, including any made in Ads Manager."),
        h("p", { class: "vr-note" }, d.warning || ""), modeLine(d)),
      actions: [{ label: "Cancel", kind: "line" }, { label: "Publish", kind: "primary", onClick: () => send(ctx, { adset_id: a.adset_id, step: "publish" }) }],
    });
  }

  function rollbackFlow(a, d, ctx) {
    window.UI.modal({
      title: "Switch the value rules off?",
      body: (b) => b.append(h("p", { class: "ads-m-name" }, a.adset_name),
        h("p", { class: "vr-note" }, "The ad set goes back to the normal bid for everyone. This is staged in Meta's draft first; you publish it with one more click."),
        a.readout ? h("p", { class: "vr-note" }, a.readout.why) : null, modeLine(d)),
      actions: [{ label: "Cancel", kind: "line" }, { label: d.mode === "read" ? "Record switch-off (dry run)" : "Switch off (staged)", kind: "primary", onClick: () => send(ctx, { adset_id: a.adset_id, step: "rollback" }) }],
    });
  }

  async function send(ctx, body) {
    try {
      const t = await post(ctx, "/api/desk/value-rules/apply", body);
      const msg = t.result ? t.result.charAt(0).toUpperCase() + t.result.slice(1) : "Recorded.";
      K.toast(msg, t.status === "failed" ? "err" : "ok", { ms: 7000 });
      render(S.el, ctx, { fresh: true });
      if (t.status === "running") setTimeout(() => render(S.el, ctx, { fresh: true }), 15000);
      return true;
    } catch (e) { K.toast(e.message, "err"); return false; }
  }

  /* ------------------------------------------------------------------ the plan: account, live campaigns, new, past */
  const TAG = { as_universal: ["Same as account", "neutral"], stronger: ["Stronger here", "good"], weaker: ["Weaker here", "neutral"],
    opposite: ["Opposite here", "attention"], here_only: ["This campaign only", "attention"], universal: ["Account rule", "neutral"] };
  const VERDICT = { raise: ["Raise", "good"], lower: ["Lower", "bad"], leave: ["Leave", "neutral"], watch: ["Watch", "attention"],
    depends: ["Per campaign", "attention"], thin: ["Too thin", "neutral"], skip: ["Cannot target", "neutral"] };
  const TABS = [{ value: "account", label: "Account rules" }, { value: "live", label: "Live campaigns" }, { value: "new", label: "New campaign" },
    { value: "past", label: "Past campaigns" }, { value: "adset", label: "Per ad set" }];
  const WINDOWS = [{ value: "14", label: "14d" }, { value: "30", label: "30d" }, { value: "60", label: "60d" }, { value: "90", label: "90d" },
    { value: "180", label: "180d" }, { value: "all", label: "All" }];
  const P = { tab: "account", basis: "", days: "all", newName: "", newSource: "similar", picked: new Set(), newRes: null, busy: false };
  const money = (L) => (Math.round(L.profit_low) === Math.round(L.profit_high) ? fmt.inr(L.profit_low, { sign: true })
    : `${fmt.inr(L.profit_low, { sign: true })} to ${fmt.inr(L.profit_high, { sign: true })}`);
  const pct1 = (v) => (ok(v) && Math.abs(v) < 0.1 && v !== 0 ? `${v > 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)}%` : pct(v));
  const lift = (L) => (!L ? "n/a" : L.low === L.high ? pct1(L.low) : `${pct1(L.low)} to ${pct1(L.high)}`);
  const sh2 = (v) => (ok(v) ? `${Math.round(v * 100)}%` : "n/a");

  function planUrl() {
    const q = new URLSearchParams();
    if (P.basis) q.set("basis", P.basis);
    if (P.days && P.days !== "all") q.set("days", P.days);
    return "/api/desk/value-rules/plan" + (q.toString() ? "?" + q : "");
  }

  function controls(d, el, ctx) {
    const tabs = K.seg(TABS, P.tab, (v) => { P.tab = v; render(el, ctx); }, { label: "View" });
    const bases = Object.entries((d && d.bases) || {}).map(([k, b]) => ({ value: k, label: b.short, title: b.say }));
    const basis = bases.length && P.tab !== "adset" ? K.seg(bases, (d && d.basis) || P.basis, (v) => { P.basis = v; P.newRes = null; render(el, ctx); }, { small: true, label: "Goal" }) : null;
    const win = P.tab !== "adset" ? K.seg(WINDOWS, WINDOWS.some((w) => w.value === P.days) ? P.days : null, (v) => { P.days = v; P.newRes = null; render(el, ctx); }, { small: true, label: "Look-back window" }) : null;
    const custom = P.tab !== "adset" ? h("input", { class: "field sm num vr-days", type: "number", min: "7", max: "730", placeholder: "Days",
      "aria-label": "Custom look-back in days", value: WINDOWS.some((w) => w.value === P.days) ? "" : P.days }) : null;
    if (custom) custom.addEventListener("change", () => { const n = parseInt(custom.value, 10); if (n >= 7 && n <= 730) { P.days = String(n); P.newRes = null; render(el, ctx); } });
    return h("div", { class: "vr-bar" }, tabs.el,
      P.tab !== "adset" ? h("div", { class: "vr-bar-r" }, basis && h("span", { class: "vr-bar-l" }, "Goal"), basis && basis.el,
        h("span", { class: "vr-bar-l" }, "Look back"), win.el, custom) : null);
  }

  function planHeader(d) {
    const A = d.account || {}, W = d.window || {}, B = (d.bases || {})[d.basis] || {}, ps = (d.past || {}).summary;
    return K.takeaway({
      verdict: (A.rules || []).length ? "good" : "neutral",
      status: (A.rules || []).length ? `${A.rules.length} account rules on ${B.short || d.basis}` : "No account rule holds yet",
      say: W.say || "",
      notes: [d.basis_note, d.location_method, d.warning, ...(d.missing || [])].filter(Boolean),
      numbers: [
        { id: "vrp-n", label: "Account rules", num: (A.rules || []).length, fmt: fmt.num, sub: `of ${d.limits ? d.limits.rules_per_set : 10} Meta allows`,
          help: "Groups that differ from the account average with enough sales behind them, and point the same way across campaigns and over time." },
        { id: "vrp-l", label: "Upper bound lift", value: lift(A.lift), sub: A.lift && ok(A.lift.profit_low) ? `${money(A.lift)} profit` : "if Meta shifts spend fully",
          help: "If Meta moves spend toward each raised group in proportion to its bid change. Meta moves less than that, so read the past-campaigns test as the realistic number." },
        { id: "vrp-t", label: "Tested on past campaigns", value: ps && ok(ps.hit_rate) ? sh2(ps.hit_rate) : "n/a", sub: ps ? `pointed right in ${ps.checks} checks; median lift ${pct1(ps.median_lift)}` : "none old enough in this window",
          help: ps ? ps.how : "Widen the look-back window to test the rules on campaigns that have ended." },
        { id: "vrp-c", label: "Live campaigns", num: (d.live || []).length, fmt: fmt.num, sub: `${(d.counts || {}).live_eligible || 0} can take rules` },
      ],
      more: { title: "How the numbers are made", body: (b) => b.append(h("section", { class: "dr-sec" }, h("pre", { class: "vr-how" }, d.how || "")),
        h("section", { class: "dr-sec" }, h("h3", null, "Meta's limits"), h("p", null, (d.limits || {}).say || ""))) },
    });
  }

  function planRules(rules, { tagged = false, why = false } = {}) {
    return h("div", { class: "vr-tv" }, h("table", { class: "t" },
      h("thead", null, h("tr", null, ["#", "Rule", "Bid change", "Share of spend", "Sales", "Worth vs average (90%)", "Confidence", tagged ? "Against account" : why ? "Why" : null]
        .filter((x) => x !== null).map((x, i) => h("th", { scope: "col", class: i >= 2 && i <= 5 ? "n" : null }, x)))),
      h("tbody", null, rules.map((r) => {
        const c = CONF[r.confidence] || CONF.low, t = TAG[r.tag];
        return h("tr", null, h("td", { class: "n num" }, String(r.order || "")),
          h("td", null, h("b", null, r.label), h("small", { class: "vr-dim" }, DIM[r.dimension] || r.dimension)),
          h("td", { class: ["n", "num", "vr-adj", r.adj > 0 ? "up" : "down"] }, pct(r.adj)),
          h("td", { class: "n num" }, sh2(r.share)),
          h("td", { class: "n num" }, ok(r.purchases) ? (+r.purchases).toFixed(r.purchases % 1 ? 1 : 0) : "n/a"),
          h("td", { class: "n num" }, ok(r.true_ratio) ? `${x2(r.true_ratio)} (${x2(r.lo90)} to ${x2(r.hi90)})` : "n/a"),
          h("td", null, K.chip(c[0], c[1])),
          tagged ? h("td", null, t ? K.chip(t[0], t[1]) : null, ok(r.universal) && r.tag !== "as_universal" ? h("small", { class: "vr-dim" }, `account ${pct(r.universal)}`) : null) : null,
          why ? h("td", null, h("small", { class: "vr-why" }, r.why || "")) : null);
      }))));
  }

  function sheetBox(sh) {
    return h("div", { class: "vr-body" },
      h("ol", { class: "vr-steps" }, (sh.steps || []).map((x) => h("li", null, x))),
      h("div", { class: "vr-sheet" }, h("div", { class: "vr-sheet-h" }, h("span", null, "Rule set name"), h("b", null, sh.rule_set_name || "")),
        h("table", { class: "t" }, h("thead", null, h("tr", null, h("th", null, "#"), h("th", null, "Criteria"), h("th", null, "Change"))),
          h("tbody", null, (sh.rules || []).map((x) => h("tr", null, h("td", { class: "num" }, String(x.order)), h("td", null, x.criteria.join(" and ")), h("td", { class: "num" }, x.change)))))),
      sh.region_note ? h("p", { class: "vr-note" }, sh.region_note) : null,
      h("p", { class: "vr-links" }, sh.links && sh.links.campaign ? h("a", { class: "lnk", href: sh.links.campaign, target: "_blank", rel: "noopener" }, "Open the campaign in Ads Manager") : null,
        h("button", { type: "button", class: "btn text sm", onclick: () => { navigator.clipboard && navigator.clipboard.writeText(JSON.stringify(sh.api_body, null, 2)); K.toast("API body copied.", "ok"); } }, "Copy the API body")),
      h("p", { class: "vr-note" }, sh.warning || ""));
  }

  function sheetModal(title, sh) {
    window.UI.modal({ title, body: (b) => b.append(sheetBox(sh)), actions: [{ label: "Close", kind: "line" }] });
  }

  function attachModal(c, d, el, ctx) {
    let which = (c.rules || []).length ? "campaign" : "account";
    const inp = h("input", { type: "text", inputmode: "numeric", class: "field", placeholder: "Rule set ID from Ads Manager", "aria-label": "Rule set ID" });
    const host = h("div");
    const targets = (c.adsets || []).filter((a) => a.eligible);
    const show = () => host.replaceChildren(sheetBox(which === "account" ? (d.account || {}).sheet || {} : c.sheet || {}));
    const pick = K.seg([{ value: "campaign", label: "This campaign's rules" }, { value: "account", label: "Account rules" }], which, (v) => { which = v; show(); }, { small: true, label: "Which rule set" });
    show();
    window.UI.modal({
      title: "Put value rules on this campaign",
      body: (b) => b.append(h("p", { class: "ads-m-name" }, c.campaign_name), pick.el, host,
        h("p", { class: "vr-note" }, `It goes on ${targets.length} ad set${targets.length === 1 ? "" : "s"} that can take it: ${targets.map((a) => a.adset_name).join(", ") || "none"}. Each one goes through your approval, like Attach on one ad set.`),
        h("label", { class: "ads-fl" }, h("span", null, "Rule set ID"), inp)),
      actions: [{ label: "Close", kind: "line" }, { label: "Attach to the campaign", kind: "primary", onClick: async () => {
        const id = (inp.value || "").trim();
        if (!/^\d{5,30}$/.test(id)) { K.toast("Paste the rule set's ID (digits) from Ads Manager first.", "warn"); return false; }
        try {
          const r = await post(ctx, "/api/desk/value-rules/plan/attach", { campaign_id: c.campaign_id, rule_set_id: id, which, basis: d.basis, days: P.days === "all" ? null : P.days });
          const done = (r.adsets || []).filter((a) => a.status !== "skipped" && a.status !== "failed").length;
          K.toast(`${done} of ${(r.adsets || []).length} ad sets: ${((r.adsets || [])[0] || {}).result || "recorded"}`, r.ok ? "ok" : "warn", { ms: 8000 });
          return true;
        } catch (e) { K.toast(e.message, "err"); return false; }
      } }],
    });
  }

  function accountCards(d) {
    const A = d.account || {};
    const cards = [];
    const body = h("div", { class: "vr-body" },
      (A.rules || []).length ? planRules(A.rules, { why: true }) : h("p", { class: "vr-note" }, "No group holds across the account in this window. Try a longer look-back, or see Per campaign rows below."),
      A.overlap ? h("p", { class: "vr-note" }, A.overlap) : null,
      A.lift ? K.stats([
        { label: "Lift if Meta fully shifts (estimate)", value: lift(A.lift), help: "The upper bound. Meta shifts less than that in practice." },
        ok(A.lift.profit_low) ? { label: `Extra profit over ${A.days} days (estimate)`, value: `${money(A.lift)}` } : null,
        { label: `Spend, ${A.days} days`, value: fmt.inr(A.spend) }].filter(Boolean)) : null,
      A.sheet ? h("div", { class: "vr-btns" }, h("button", { type: "button", class: "btn primary sm", onclick: () => sheetModal("Make the account rule set in Ads Manager", A.sheet) }, "Set it up in Ads Manager")) : null);
    cards.push(K.card({ id: "vrp-acct", title: "Account rule set", span: 12, sub: `${((d.bases || {})[d.basis] || {}).label || ""} · one set for every campaign that has none of its own`, body,
      help: "Meta allows up to 6 rule sets an account and one per ad set. This is the set to put on any ad set without a campaign set of its own." }));
    Object.entries(A.segments || {}).forEach(([dim, blk]) => {
      const rows = (blk.rows || []).slice(0, 14);
      cards.push(K.card({ id: "vrp-d-" + dim, title: DIM[dim] || dim, span: 6, sub: `${rows.length} groups`,
        body: h("div", { class: "vr-tv" }, h("table", { class: "t" },
          h("thead", null, h("tr", null, ["Group", "Share", "Sales", "Worth vs avg", "Campaigns agree", "Read"].map((x, i) => h("th", { scope: "col", class: i && i < 5 ? "n" : null }, x)))),
          h("tbody", null, rows.map((r) => { const v = VERDICT[r.verdict] || VERDICT.leave; const row = h("tr", null, h("td", null, r.label),
            h("td", { class: "n num" }, sh2(r.share)), h("td", { class: "n num" }, ok(r.purchases) ? fmt.num(Math.round(r.purchases)) : "n/a"),
            h("td", { class: "n num" }, x2(r.true_ratio)), h("td", { class: "n num" }, ok(r.agree) ? `${sh2(r.adj >= 0 ? r.agree : 1 - r.agree)} of ${r.agree_n}` : "n/a"),
            h("td", null, K.chip(v[0], v[1]))); K.tip(row, r.why || ""); return row; })))) }));
    });
    return cards;
  }

  function liveCards(d, el, ctx) {
    const L = d.live || [];
    if (!L.length) return [K.card({ id: "vrp-live-0", title: "No live campaigns", span: 12, body: h("p", { class: "vr-note" }, "No campaign is running in Meta right now.") })];
    return L.map((c) => {
      const el2 = (c.adsets || []).filter((a) => a.eligible).length;
      const body = h("div", { class: "vr-body" },
        h("div", { class: "vr-meta" }, K.chip(c.eligible ? `${el2} ad set${el2 === 1 ? "" : "s"} can take rules` : "Cannot take rules", c.eligible ? "good" : "neutral"),
          h("span", { class: "vr-rs" }, `${c.bid_strategy || "bid strategy unknown"} · ${fmt.inr(c.spend)} spent · ${x2(c.roas)} ROAS`)),
        c.blocked ? h("p", { class: "vr-note err" }, c.blocked) : null,
        !c.eligible && !c.blocked ? h("p", { class: "vr-note" }, [...new Set((c.adsets || []).flatMap((a) => a.reasons || []))].join("; ")) : null,
        c.fit ? h("p", { class: "vr-note" }, c.fit) : null,
        (c.rules || []).length ? planRules(c.rules, { tagged: true }) : h("p", { class: "vr-note" }, "No group in this campaign differs from its average by enough yet."),
        c.overlap ? h("p", { class: "vr-note" }, c.overlap) : null,
        c.lift ? K.stats([{ label: "Lift if Meta fully shifts (estimate)", value: lift(c.lift) },
          ok(c.lift.profit_low) ? { label: "Extra profit over the window (estimate)", value: `${money(c.lift)}` } : null].filter(Boolean)) : null,
        h("div", { class: "vr-btns" },
          c.sheet ? h("button", { type: "button", class: "btn line sm", onclick: () => sheetModal("Make this campaign's rule set in Ads Manager", c.sheet) }, "Setup sheet") : null,
          c.eligible && ((c.rules || []).length || ((d.account || {}).rules || []).length) ? h("button", { type: "button", class: "btn primary sm", onclick: () => attachModal(c, d, el, ctx) }, "Attach to this campaign") : null));
      return K.card({ id: "vrp-c-" + c.campaign_id, title: c.campaign_name || c.campaign_id, span: 12, sub: "Its own numbers, pulled toward the account where they are thin", body,
        help: "Each group's reading in this campaign is pulled toward the account's value for the same group, as hard as campaigns in this account really differ from it. 'Against account' says whether this campaign needs something the account set does not give it." });
    });
  }

  function newCards(d, el, ctx) {
    const name = h("input", { class: "field vr-name", type: "text", placeholder: "Campaign name, e.g. TOF - Earrings video - Broad", value: P.newName, "aria-label": "New campaign name" });
    name.addEventListener("input", () => { P.newName = name.value; });
    const src = K.seg([{ value: "similar", label: "Similar past campaigns" }, { value: "account", label: "Whole account" }, { value: "picked", label: "Campaigns I pick" }],
      P.newSource, (v) => { P.newSource = v; render(el, ctx); }, { small: true, label: "Learn from" });
    const list = P.newSource === "picked" ? h("div", { class: "vr-pick" }, (d.campaigns || []).map((c) => {
      const cb = h("input", { type: "checkbox", checked: P.picked.has(c.campaign_id) || null });
      cb.addEventListener("change", () => { cb.checked ? P.picked.add(c.campaign_id) : P.picked.delete(c.campaign_id); });
      return h("label", { class: "vr-pick-i" }, cb, h("span", null, c.campaign_name), h("small", { class: "num" }, `${fmt.inr(c.spend)} · ${fmt.num(Math.round(c.purchases))} sales`));
    })) : null;
    const go = h("button", { type: "button", class: "btn primary sm", disabled: P.busy || null, onclick: async () => {
      P.busy = true; go.disabled = true;
      try {
        P.newRes = await post(ctx, "/api/desk/value-rules/plan/new", { name: P.newName, source: P.newSource, campaign_ids: [...P.picked], basis: d.basis, days: P.days === "all" ? null : P.days });
      } catch (e) { K.toast(e.message, "err"); }
      P.busy = false; render(el, ctx);
    } }, "Build the rules");
    const form = h("div", { class: "vr-body" }, h("label", { class: "ads-fl" }, h("span", null, "New campaign"), name),
      h("div", { class: "vr-meta" }, h("span", { class: "vr-bar-l" }, "Learn from"), src.el), list,
      h("p", { class: "vr-note" }, "Similar campaigns are the ones whose names share the most words with this one (stage, product, audience, format). Their numbers are pooled, then pulled toward the account where they are thin."),
      h("div", { class: "vr-btns" }, go));
    const cards = [K.card({ id: "vrp-new", title: "Rules for a new campaign", span: 12, sub: "Before it has any data of its own", body: form })];
    const R = P.newRes;
    if (R) {
      cards.push(K.card({ id: "vrp-new-r", title: R.name, span: 12, sub: R.say,
        body: h("div", { class: "vr-body" },
          (R.picked || []).length ? h("p", { class: "vr-note" }, "Learned from: " + R.picked.map((p) => p.campaign_name + (ok(p.score) && p.score > 0 ? ` (${(p.shared || []).join(", ")})` : "")).join("; ")) : null,
          (R.rules || []).length ? planRules(R.rules, { tagged: R.source !== "account" }) : h("p", { class: "vr-note" }, "No group stands out enough in these campaigns. Start without rules, or use the account set."),
          R.lift ? K.stats([{ label: "Lift if Meta fully shifts (estimate)", value: lift(R.lift) }]) : null,
          h("div", { class: "vr-btns" }, h("a", { class: "btn line sm", href: "#launch" }, "Open Launch"),
            R.sheet ? h("button", { type: "button", class: "btn primary sm", onclick: () => sheetModal("Make this rule set in Ads Manager", R.sheet) }, "Setup sheet") : null)) }));
    }
    return cards;
  }

  function pastCards(d) {
    const X = d.past || {}, ps = X.summary, rows = X.campaigns || [];
    const cards = [K.card({ id: "vrp-past-s", title: "Would the account rules have helped?", span: 12, sub: ps ? ps.how : "",
      body: ps ? K.stats([
        { label: "Campaigns tested", value: fmt.num(ps.tested), sub: `${ps.with_rules} had rules that applied` },
        { label: "Helped (estimate)", value: `${ps.helped} of ${ps.with_rules}` },
        { label: "Median lift (estimate)", value: pct1(ps.median_lift), help: "Rules built without the campaign, tried on its own numbers: the realistic size of the gain." },
        { label: "Pointed the right way", value: sh2(ps.hit_rate), sub: `${ps.checks} rule checks` }]) : h("p", { class: "vr-note" }, "No ended campaign has enough sales in this window. Widen the look-back window.") })];
    if (rows.length) cards.push(K.card({ id: "vrp-past-t", title: "Campaign by campaign", span: 12, sub: `${((d.bases || {})[d.basis] || {}).short || ""} per campaign, the account rules' lift, and what it should have bid`,
      body: h("div", { class: "vr-tv" }, h("table", { class: "t" },
        h("thead", null, h("tr", null, ["Campaign", "Spend", "Sales", "Account rules lift", "Pointed right", "What it should have bid (hindsight)", "Hindsight lift"].map((x, i) => h("th", { scope: "col", class: i && i < 5 || i === 6 ? "n" : null }, x)))),
        h("tbody", null, rows.map((r) => h("tr", null,
          h("td", null, h("b", null, r.campaign_name), /^\d{4}-\d{2}-\d{2}$/.test(r.ended || "") ? h("small", { class: "vr-dim" }, `last change ${fmt.date(r.ended, { year: true })}`) : null),
          h("td", { class: "n num" }, fmt.inr(r.spend)), h("td", { class: "n num" }, fmt.num(Math.round(r.purchases))),
          h("td", { class: "n num" }, r.account_lift ? lift(r.account_lift) : "n/a"),
          h("td", { class: "n num" }, (r.checks || []).length ? `${r.checks.filter((c) => c.right).length} of ${r.checks.length}` : "n/a"),
          h("td", null, (r.hindsight || []).length ? h("small", { class: "vr-why" }, r.hindsight.map((x) => x.name).join(", ")) : h("small", { class: "vr-dim" }, "nothing stood out")),
          h("td", { class: "n num" }, r.hindsight_lift ? lift(r.hindsight_lift) : "n/a")))))) }));
    return cards;
  }

  function drawPlan(el, d, ctx) {
    if (d.status && d.status !== "OK") {
      el.replaceChildren(controls(d, el, ctx));
      const box = h("div"); el.append(box);
      K.emptyState(box, { art: "chart", title: d.reason || "Nothing to plan from yet" });
      return;
    }
    if (!P.basis) P.basis = d.basis;
    const cards = P.tab === "live" ? liveCards(d, el, ctx) : P.tab === "new" ? newCards(d, el, ctx) : P.tab === "past" ? pastCards(d) : accountCards(d);
    el.replaceChildren(controls(d, el, ctx), planHeader(d));
    K.layout(el, "valuerules-" + P.tab, cards);
  }

  /* ------------------------------------------------------------------ the page */
  function draw(el, d, ctx) {
    if (d.status === "NOT_RUN" || d.status === "NO_DATA") {
      el.replaceChildren(controls(null, el, ctx));
      const box0 = h("div"); el.append(box0); el = box0;
      K.emptyState(el, { art: "chart", title: d.reason || "No proposals yet", action: { label: "Recompute", onClick: () => recompute(ctx) } });
      return;
    }
    const A = d.adsets || [];
    const cards = A.filter((a) => (a.rules || []).length).map((a) => adsetCard(a, d, ctx));
    const quiet = A.filter((a) => a.eligible && !(a.rules || []).length);
    const no = A.filter((a) => !a.eligible);
    const list = (rows, why) => h("ul", { class: "vr-list" }, rows.map((a) => h("li", null,
      h("b", null, a.adset_name || a.adset_id), h("span", { class: "num" }, `${fmt.inr(a.spend_30d)} · 30 days`), h("small", null, why(a)),
      (a.watch || []).length ? h("small", { class: "vr-watch" }, "Watch: " + a.watch.slice(0, 4).map((w) => `${w.label} ${x2(w.ratio)}`).join(", ")) : null)));
    if (quiet.length) cards.push(K.card({ id: "vr-quiet", title: "No rules yet", span: 6, sub: String(quiet.length), body: list(quiet, (a) => a.no_rules_why || ""),
      help: "These ad sets can take value rules, but no group's evidence is strong enough yet. 'Watch' shows groups that look different on their own numbers (sales value per rupee against the average)." }));
    if (no.length) cards.push(K.card({ id: "vr-no", title: "Cannot take rules", span: 6, sub: String(no.length), body: list(no, (a) => (a.reasons || []).join("; ")),
      help: "Meta does not allow value rules with a ROAS goal or a bid cap, on paused or archived ad sets, or on web and in-store sales ad sets." }));
    const L = d.location_economics || {};
    if ((L.states || []).length) {
      const rows = [...L.states].sort((a, b) => b.orders - a.orders).slice(0, 15);
      cards.push(K.card({ id: "vr-loc", title: "What each state's orders keep", span: 12, sub: L.source,
        help: "Per state: orders, average order, RTO and return rate among finished orders, COD share, and the share of what the customer paid that the brand kept after product cost, shipping, GST, RTO and returns.",
        body: h("div", { class: "tview" }, h("table", { class: "t" },
          h("thead", null, h("tr", null, ["State", "Orders", "Average order", "RTO", "Returns", "COD", "Repeat", "Kept per rupee"].map((x, i) => h("th", { scope: "col", class: i ? "n" : null }, x)))),
          h("tbody", null, rows.map((s) => h("tr", null, h("td", null, s.state), h("td", { class: "n num" }, fmt.num(s.orders)), h("td", { class: "n num" }, fmt.inr(s.aov)),
            h("td", { class: "n num" }, ok(s.rto_rate) ? fmt.pct(s.rto_rate) : "—"), h("td", { class: "n num" }, ok(s.return_rate) ? fmt.pct(s.return_rate) : "—"),
            h("td", { class: "n num" }, ok(s.cod_share) ? fmt.pct(s.cod_share) : "—"), h("td", { class: "n num" }, ok(s.repeat_rate) ? fmt.pct(s.repeat_rate) : "—"),
            h("td", { class: "n num" }, ok(s.kappa) ? (+s.kappa).toFixed(2) : "—")))))) }));
    }
    el.replaceChildren(controls(null, el, ctx), header(d, ctx));
    if (!cards.length) { const box = h("div"); el.append(box); K.emptyState(box, { art: "calm", title: "No ad sets to show" }); return; }
    K.layout(el, "valuerules", cards);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "valuerules", label: "Value rules", icon: ICON, render, keywords: "bid adjustment bid multiplier value rules age gender location state placement device account universal campaign new campaign past backtest poas roas look-back window",
    badge: async (ctx) => {
      try {
        const d = await ((ctx && ctx.api) || window.UI.api)("/api/desk/value-rules");
        return ((d && d.adsets) || []).filter((a) => (a.rules || []).length && (!a.action || a.action.status !== "applied")).length;
      } catch (e) { return 0; }
    },
    about: "Which groups of people, places and placements are worth bidding more or less for, from your own numbers over the window you pick: one rule set for the account, rules per live campaign, rules for a new campaign from similar ones, a test on past campaigns, and one click to put them on a campaign or ad set." });
})();
