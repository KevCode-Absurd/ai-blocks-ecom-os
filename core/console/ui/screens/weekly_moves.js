/* This week's moves (#weekly-moves, PRD 24): budget moves by profit for a yes on the Board, the date each ad will
   tire, five briefs from the winning elements, Meta's purchases against real store orders, and a holdout plan.
   API: /api/desk/moves/*. Styles: screens/weekly_moves.css (prefix wm-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 18l5-6 4 3 7-9"/><path d="M15 6h5v5"/></svg>';
  const ABOUT = {
    title: "This week's moves",
    body: "Five Meta jobs done for you each week: where to move budget by profit (you say yes on the Board), when each ad will tire, five new briefs built on what has worked in your account, whether Meta's purchase count matches your real orders, and a holdout test you can start on Monday.",
  };
  const S = { data: null, token: 0, busy: "", days: 7 };
  let ROOT = null, CTX = null;
  const noDash = (s) => String(s || "").replace(/\u2014/g, " - ");
  const day = (iso) => { if (!iso) return ""; const t = new Date(`${String(iso).slice(0, 10)}T00:00:00`); return isNaN(t) ? iso : t.toLocaleDateString(undefined, { day: "numeric", month: "short" }); };
  const err = (part) => h("p", { class: "wm-sub wm-err" }, `Could not read this part: ${noDash(part.error)}`);

  async function load() { S.data = await CTX.api(`/api/desk/moves/state?days=${S.days}`, { fresh: true }); }
  async function act(key, path, body, okMsg) {
    S.busy = key; draw();
    try {
      const r = await CTX.api(path, { method: "POST", body });
      await load();
      K.toast(typeof okMsg === "function" ? okMsg(r) : okMsg, "ok");
    } catch (e) { K.toast(e.message || "That did not work", "err"); }
    S.busy = ""; draw();
  }

  const ACTION = { shift_out: "Move out", shift_in: "Move in", reduce: "Cut", scale: "Add" };

  function budgetCard(b) {
    if (b.error) return K.card({ title: "Budget moves by profit", span: 12, body: err(b) });
    const camps = b.campaigns || [];
    const moves = b.moves || [];
    const table = h("div", { class: "wm-tbl" },
      h("div", { class: "wm-tr hd" }, h("span", null, "Campaign"), h("span", null, `Spend, ${b.days || S.days} days`), h("span", null, "Profit per rupee"), h("span", null, "Profit after ads"), h("span", null, "Read")),
      ...camps.map((c) => h("div", { class: ["wm-tr", c.verdict] },
        h("span", { class: "wm-name", title: c.campaign }, c.campaign),
        h("span", null, K.money(c.spend)),
        h("span", { class: c.poas >= 1 ? "wm-up" : "wm-down" }, c.poas.toFixed(2)),
        h("span", { class: (c.profit_after_ads || 0) >= 0 ? "wm-up" : "wm-down" }, K.money(c.profit_after_ads || 0, { sign: true })),
        h("span", { class: ["wm-pill", c.verdict] }, { winner: "Winning", loser: "Losing", hold: "Hold", small: "Too small" }[c.verdict] || c.verdict))));
    const list = moves.length ? h("div", { class: "wm-moves" }, ...moves.map((m) => h("div", { class: "wm-move" },
      h("span", { class: ["wm-pill", m.action === "scale" || m.action === "shift_in" ? "winner" : "loser"] }, ACTION[m.action]),
      h("div", { class: "wm-move-b" },
        h("b", null, m.campaign),
        h("span", null, `${K.money(m.budget_now)} → ${K.money(m.budget_after)} a day${m.has_budget ? "" : " (about: this campaign's budget sits on its ad sets)"}`),
        h("span", { class: "wm-sub" }, noDash(m.why))),
      m.weekly_profit_effect ? h("span", { class: "wm-gain" }, `${K.money(m.weekly_profit_effect)} a week`) : h("span")))) : h("p", { class: "wm-sub" }, `No move from the last ${b.days || S.days} days: no live campaign is clearly winning or losing on profit.`);
    const win = K.seg([7, 14, 30, 60, 90].map((n) => ({ value: n, label: `${n}d`, title: `Judge on the last ${n} days` })), S.days, async (v) => {
      S.days = v; S.busy = "window"; draw();
      try { await load(); } catch (e) { K.toast(e.message || "Could not reload", "err"); }
      S.busy = ""; draw();
    }, { small: true, label: "Look-back window" });
    const posted = ((S.data.posted || {}).budget) || null;
    return K.card({
      title: "Budget moves by profit", sub: `${day(b.from)} to ${day(b.to)}. Profit per rupee = gross profit after product cost / ad spend; 1.00 is break-even.`, span: 12,
      tools: h("div", { class: "wm-tools" }, win.el, moves.length ? h("button", { type: "button", class: "btn sm primary", disabled: S.busy === "budget",
        onclick: () => act("budget", "/api/desk/moves/budget/propose", { days: S.days }, (r) => `${r.posted} moves are on the Board for your yes.`) }, S.busy === "budget" ? "Posting..." : "Send to the Board for a yes") : null),
      body: h("div", { class: "wm-stack" }, list, table,
        h("p", { class: "wm-sub" }, `${noDash(b.rule)} A yes on the Board makes the change through the same checks as Ads Manager here (step limit, dry run while dry run is on).${posted ? ` Last sent ${day(posted.day)}.` : " Cards also go to the Board each morning on their own."}`)),
    });
  }

  function fatigueCard(f) {
    if (f.error) return K.card({ title: "When each ad will tire", span: 12, body: err(f) });
    const ads = f.ads || [];
    const lbl = { now: "Tired now", soon: "Within 2 weeks", later: "Later", fresh: "No sign yet" };
    return K.card({
      title: "When each ad will tire", sub: f.as_of ? `Live ads, data to ${day(f.as_of)}. ${f.tired_now} tired now, ${f.soon} soon.` : "No ad-level data yet.", span: 12,
      body: ads.length ? h("div", { class: "wm-stack" },
        h("div", { class: "wm-tbl" },
          h("div", { class: "wm-tr fat hd" }, h("span", null, "Ad"), h("span", null, "Refresh by"), h("span", null, "Click rate now / best"), h("span", null, "Frequency"), h("span", null, "Spend, 7 days"), h("span")),
          ...ads.map((a) => h("div", { class: ["wm-tr", "fat", a.status] },
            h("span", { class: "wm-name", title: a.ad_name }, a.ad_name),
            h("span", null, h("span", { class: ["wm-pill", a.status === "now" ? "loser" : a.status === "soon" ? "hold" : "winner"] }, a.status === "now" ? lbl.now : a.refresh_on ? day(a.refresh_on) : lbl.fresh)),
            h("span", null, `${a.ctr_now}% / ${a.ctr_best}%`),
            h("span", { class: a.high_frequency ? "wm-down" : "" }, a.frequency ? String(a.frequency) : "n/a"),
            h("span", null, K.money(a.spend_7d)),
            a.status === "now" || a.status === "soon" ? h("button", { type: "button", class: "btn sm", disabled: S.busy === `f${a.ad_id}`,
              onclick: () => act(`f${a.ad_id}`, "/api/desk/moves/fatigue/brief", { ad_id: a.ad_id }, "A replacement brief is on the Board.") }, "Brief a replacement") : h("span")))),
        h("p", { class: "wm-sub" }, noDash(f.rule))) : h("p", { class: "wm-sub" }, "No live ad has enough days and impressions to read a trend yet."),
    });
  }

  function briefsCard(d) {
    const b = d.briefs || {};
    const wins = d.winning_elements || [];
    const write = h("button", { type: "button", class: "btn sm primary", disabled: !wins.length || S.busy === "briefs",
      onclick: () => act("briefs", "/api/desk/moves/briefs/write", {}, (r) => (r.written ? "Five briefs written and checked against your Brand Brain." : "The combinations are ready; the writer was not reachable.")) },
      S.busy === "briefs" ? "Writing (a minute)..." : b.week ? "Write again" : "Write this week's briefs");
    const briefs = b.briefs || [];
    const body = h("div", { class: "wm-stack" },
      wins.length ? h("div", { class: "wm-wins" }, h("small", null, "Your firm winners (index against the account average)"),
        h("div", { class: "wm-row" }, ...wins.slice(0, 10).map((w) => h("span", { class: "wm-chip", title: w.line }, `${w.element}: ${w.value} · ${w.index.toFixed(2)}x`))))
        : h("p", { class: "wm-sub" }, "No firm winning elements yet. They come from the weekly creative labels (Ad Analytics > Breakdowns)."),
      briefs.length ? h("div", { class: "wm-briefs" }, ...briefs.map((x, i) => {
        const c = (b.combos || [])[i] || {};
        const sent = (b.sent || []).includes(i);
        return h("div", { class: "wm-brief" },
          h("b", null, noDash(x.name)),
          h("p", { class: "wm-hook" }, `"${noDash(x.hook_line)}"`),
          h("p", null, noDash(x.concept)),
          h("span", { class: "wm-sub" }, `${noDash(x.format)} · built on ${c.lead || ""}${c.with ? ` + ${c.with}` : ""}`),
          h("button", { type: "button", class: "btn sm", disabled: sent || S.busy === `b${i}`,
            onclick: () => act(`b${i}`, "/api/desk/moves/briefs/send", { week: b.week, index: i }, "Brief sent to the Board.") }, sent ? "On the Board" : "Send to the Board"));
      })) : (b.combos || []).length ? h("div", { class: "wm-stack" }, h("p", { class: "wm-sub wm-err" }, noDash(b.note)),
        h("ol", { class: "wm-list" }, ...b.combos.map((c) => h("li", null, `${c.lead}${c.with ? ` + ${c.with}` : ""}`)))) : null,
      (b.open_issues || []).length ? h("p", { class: "wm-sub" }, `${b.open_issues.length} lines were flagged by the Brand Brain check; read them before you brief.`) : null);
    return K.card({ title: "Five briefs from what has worked", sub: b.week ? `Week ${b.week.split("-W")[1]}. The AI writes, your Brand Brain checks the facts and the voice.` : "Written every Monday on their own, or now.", span: 12, tools: write, body });
  }

  function purchasesCard(p) {
    if (p.error) return K.card({ title: "Meta's purchases against real orders", span: 6, body: err(p) });
    const days = (p.days || []).slice(-14);
    const max = Math.max(1, ...days.map((x) => Math.max(x.meta, x.store)));
    return K.card({
      title: "Meta's purchases against real orders", sub: p.share_7d !== null && p.share_7d !== undefined ? `Meta claimed ${p.share_7d}% of store orders in the last 7 days${p.share_before !== null ? `, ${p.share_before}% before` : ""}.` : "", span: 6,
      body: h("div", { class: "wm-stack" },
        (p.flags || []).length ? h("div", { class: "wm-flags" }, ...p.flags.map((f) => h("p", { class: "wm-flag" }, noDash(f.text)))) : h("p", { class: "wm-ok" }, "No mismatch in the last 14 days."),
        h("div", { class: "wm-bars", role: "img", "aria-label": "Meta purchases and store orders per day" }, ...days.map((x) => h("div", { class: ["wm-bar", x.status], title: `${day(x.date)}: Meta ${x.meta}, store ${x.store}` },
          h("i", { class: "st", style: { height: `${Math.round((100 * x.store) / max)}%` } }), h("i", { class: "mt", style: { height: `${Math.round((100 * x.meta) / max)}%` } }), h("small", null, day(x.date).split(" ")[0])))),
        h("div", { class: "wm-row wm-sub" }, h("span", { class: "wm-key st" }), "Store orders", h("span", { class: "wm-key mt" }), "Meta purchases"),
        h("p", { class: "wm-sub" }, noDash(p.note))),
    });
  }

  function holdoutCard(o) {
    if (o.error) return K.card({ title: "Holdout test plan", span: 6, body: err(o) });
    const blocked = (o.blocked || []).length ? h("details", { class: "wm-det" }, h("summary", null, "Other tests and what they need"),
      h("ul", { class: "wm-list" }, ...o.blocked.map((b) => h("li", null, h("b", null, b.label), ` ${noDash(b.needs)}`)))) : null;
    if (!o.ready) return K.card({ title: "Holdout test plan", span: 6, body: h("div", { class: "wm-stack" }, h("p", { class: "wm-sub" }, noDash(o.note)), blocked) });
    const op = o.option || {};
    return K.card({
      title: "Holdout test plan", sub: `${o.label}. ${o.tests_run ? `${o.tests_run} tests on record.` : "You have not run one yet."}`, span: 6,
      tools: h("button", { type: "button", class: "btn sm primary", disabled: S.busy === "hold",
        onclick: () => { if (confirm(`Save this plan (${day(o.start)} to ${day(o.end)}) to Incrementality & Lift? Nothing changes in Meta; you set the test up there yourself.`)) act("hold", "/api/desk/moves/holdout/save", {}, "Plan saved on Incrementality & Lift."); } }, "Save the plan"),
      body: h("div", { class: "wm-stack" },
        h("div", { class: "wm-dates" },
          h("div", null, h("small", null, "Start"), h("b", null, day(o.start))),
          h("div", null, h("small", null, "End"), h("b", null, day(o.end))),
          h("div", null, h("small", null, "Read it on"), h("b", null, day(o.read_on)))),
        h("p", { class: "wm-sub" }, noDash(o.what)),
        h("p", null, [op.share ? `${Math.round(op.share * 100)}% of regions held out` : op.holdout ? `${Math.round(op.holdout * 100)}% of people held out` : "", op.days ? `${op.days} days` : "", op.spend_saved ? `about ${K.money(op.spend_saved)} not spent` : ""].filter(Boolean).join(" · ")),
        (o.test_regions || []).length ? h("p", { class: "wm-sub" }, `Test regions: ${o.test_regions.join(", ")}`) : null,
        o.note ? h("p", { class: "wm-sub wm-err" }, noDash(o.note)) : null,
        h("ol", { class: "wm-list" }, ...(o.steps || []).map((s) => h("li", null, s))),
        blocked),
    });
  }

  function draw() {
    const d = S.data;
    if (!d || !ROOT) return;
    ROOT.replaceChildren(h("div", { class: "k-grid wm-wrap" },
      budgetCard(d.budget || {}), fatigueCard(d.fatigue || {}), briefsCard(d), purchasesCard(d.purchases || {}), holdoutCard(d.holdout || {})));
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try { await load(); } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load this week's moves", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "weekly-moves", label: "This week's moves", icon: ICON, render, about: ABOUT.body,
    keywords: "weekly moves budget profit poas reallocate fatigue refresh date tired creative briefs winning hooks elements purchase check duplicate events holdout lift test plan",
  });
})();
