/* Coherence (#coherence): do the ads and their own landing pages agree?
   A model reads each ad and its landing page and must quote both. One baseline over every ad that has spent, then
   only new ads (the sync calls it) and the Check now button. Opening this screen never runs a check.
   Styles: screens/coherence.css (prefix coh-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 17H7A5 5 0 0 1 7 7h2"/><path d="M15 7h2a5 5 0 1 1 0 10h-2"/><path d="M8 12h8"/></svg>';
  const ABOUT = {
    title: "Coherence",
    body: "Checks that each ad and the page it links to agree on price, offer, product and claims. A model quotes the ad and the page for every flag. It runs once over every ad that has spent, then only for new ads, or when you press Check now.",
  };

  const KIND_LABEL = { price: "Price", offer: "Offer", product: "Product", claim: "Claim", availability: "Availability", audience: "Audience", other: "Other" };
  const SEV_KIND = { high: "bad", medium: "attention", low: "neutral" };
  const BASE_LABEL = { not_started: "Not started", running: "Running", partial: "Part done", done: "Done" };

  const S = { data: null, token: 0, filter: "open", busy: "", poll: 0 };
  let ROOT = null, CTX = null;

  const clean = (s) => String(s || "").replace(/—/g, " - ");
  const when = (s) => clean(String(s || "").slice(0, 16).replace("T", " "));
  const num = (n) => (n == null ? "-" : fmt.num(n));
  const safeUrl = (u) => (/^https?:\/\//i.test(String(u || "")) ? String(u) : "");

  async function reloadState() {
    S.data = await CTX.api("/api/desk/coherence/state", { fresh: true });
  }

  function schedulePoll() {
    clearTimeout(S.poll);
    const job = (S.data && S.data.job) || null;
    if (!job || !job.running) return;
    S.poll = setTimeout(async () => {
      if (!ROOT || !ROOT.isConnected) return;
      try { await reloadState(); draw(); } catch (e) { /* keep the last view */ }
    }, 4000);
  }

  async function checkNow() {
    S.busy = "check";
    draw();
    try {
      const res = await CTX.api("/api/desk/coherence/check", { method: "POST", body: { scope: "auto" } });
      K.toast(res.started ? "Check started. This screen updates as it goes." : (res.message || "A check is already running."), "ok");
      await reloadState();
      if (CTX.refreshBadges) CTX.refreshBadges();
    } catch (e) {
      K.toast(e.message || "Could not start the check", "err");
    }
    S.busy = "";
    draw();
  }

  async function saveEngine(engine) {
    try {
      await CTX.api("/api/desk/coherence/settings", { method: "POST", body: { engine } });
      await reloadState();
      draw();
      K.toast("Saved which model checks your ads.", "ok");
    } catch (e) {
      K.toast(e.message || "Could not save", "err");
    }
  }

  function flagModal(f, mode) {
    const isDismiss = mode === "dismiss";
    const ta = h("textarea", { class: "coh-ta", placeholder: isDismiss ? "Why is this not a real problem? (required)" : "What did you change? (optional)" });
    UI.modal({
      title: isDismiss ? "Dismiss this flag" : "Mark as fixed",
      body(el) {
        el.append(h("div", { class: "coh-modal" },
          h("p", { class: "coh-modal-t" }, clean(f.title)),
          h("p", { class: "muted coh-modal-s" }, `${clean(f.ad_name || "Ad")} · ${clean(f.lp_url || "")}`),
          ta));
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: isDismiss ? "Dismiss" : "Mark fixed",
          kind: "primary",
          async onClick() {
            const text = clean(ta.value.trim());
            if (isDismiss && text.length < 3) { K.toast("Say why you are dismissing it.", "warn"); return false; }
            try {
              await CTX.api(`/api/desk/coherence/${isDismiss ? "dismiss" : "resolve"}`, {
                method: "POST",
                body: isDismiss ? { flag_id: f.id, reason: text } : { flag_id: f.id, note: text },
              });
              await reloadState();
              if (CTX.refreshBadges) CTX.refreshBadges();
              draw();
              K.toast(isDismiss ? "Dismissed. The reason is kept." : "Marked fixed.", "ok");
              return true;
            } catch (e) {
              K.toast(e.message || "Could not save", "err");
              return false;
            }
          },
        },
      ],
    });
  }

  function headerTakeaway(d) {
    const r = d.rollup || {};
    const base = d.baseline || {};
    const job = d.job || {};
    const open = Number(r.open_flags || 0);
    const high = Number(r.high_flags || 0);
    const started = base.status && base.status !== "not_started";
    const verdict = !started ? "neutral" : (high ? "bad" : (open ? "attention" : "good"));
    const status = job.running ? "Checking now"
      : (!started ? "Baseline not run yet" : (open ? `${open} open flag${open === 1 ? "" : "s"}${high ? ` (${high} high)` : ""}` : "No open flags"));
    return K.takeaway({
      verdict,
      status,
      say: started
        ? `${num(r.units_checked)} ads checked against their own landing page. Baseline: ${BASE_LABEL[base.status] || base.status}.`
        : "Press Check now to run the one-time baseline over every ad that has spent. After that only new ads are checked.",
      numbers: [
        { id: "coh-checked", label: "Ads checked", num: Number(r.units_checked || 0), fmt: fmt.num, sub: `${num(r.units_skipped)} skipped` },
        { id: "coh-aligned", label: "Page agrees", value: r.aligned_pct == null ? "-" : `${r.aligned_pct}%`, sub: "of checked ads" },
        { id: "coh-open", label: "Open flags", num: open, fmt: fmt.num, sub: `${high} high` },
        { id: "coh-done", label: "Fixed / dismissed", value: `${num(r.resolved_count)} / ${num(r.dismissed_count)}`, sub: "kept as history" },
      ],
      tools: [
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy || !!job.running,
          onclick: checkNow,
        }, job.running ? "Checking..." : (S.busy === "check" ? "Starting..." : "Check now")),
      ],
    });
  }

  function statusCard(d) {
    const base = d.baseline || {};
    const lc = d.last_check || null;
    const eng = d.engine || {};
    const job = d.job || null;
    const engSel = h("select", { class: "field sm", "aria-label": "Model that checks" },
      [["auto", "Auto (Claude on your plan, else Gemini)"], ["claude", "Claude on your plan"], ["gemini", "Gemini (API key)"]]
        .map(([v, l]) => h("option", { value: v, selected: ((eng.settings || {}).engine || "auto") === v || null }, l)));
    engSel.addEventListener("change", () => saveEngine(engSel.value));

    const rows = [
      ["Baseline", `${BASE_LABEL[base.status] || base.status || "Not started"}${base.finished_at ? ` · finished ${when(base.finished_at)}` : (base.started_at ? ` · started ${when(base.started_at)}` : "")}`],
      ["Ads that spent", `${num(base.total)} · ${num(base.pending_ads)} not checked yet`],
      ["Still to check", `${num(base.pending_model_checks)} model checks (ads with the same copy and page are checked once) · ${num(base.pending_pages)} landing pages`],
      ["Model", eng.ready ? `${clean(eng.engine)} · ${clean(eng.model)}` : clean(eng.why_not_ready || "No model available")],
    ];
    if (lc) {
      rows.push(["Last check", `${when(lc.at)} · ${clean(lc.scope)} · ${num(lc.checked)} checked, ${num(lc.reused)} reused, ${num(lc.skipped)} skipped, ${num(lc.errors)} errors · ${num(lc.flags)} new flags · ${num(lc.model_calls)} model calls${lc.scraper_pages ? ` · ${lc.scraper_pages} pages by scraper${lc.scraper_credits != null ? ` (${lc.scraper_credits} credits)` : ""}` : ""}${lc.seconds != null ? ` · ${lc.seconds}s` : ""}`]);
      if (lc.error) rows.push(["Last error", clean(lc.error)]);
      (lc.errors_sample || []).slice(0, 3).forEach((e, i) => rows.push([i ? "" : "Errors", clean(e)]));
    }
    if (job && job.running) rows.push(["Running", `since ${when(job.started_at)} (${clean(job.scope)})`]);

    return K.card({
      id: "coh-status",
      title: "Baseline and checks",
      span: 12,
      help: "The baseline runs once. After it, the sync checks each new ad or creative, and Check now checks anything not checked yet. Opening this screen never checks.",
      tools: [engSel],
      body: h("dl", { class: "coh-kv" }, rows.map(([k, v]) => h("div", { class: "coh-kv-row" }, h("dt", null, k), h("dd", null, v)))),
    });
  }

  function flagCard(f) {
    const st = f.status || "open";
    const thumb = safeUrl(f.thumbnail_url)
      ? h("img", { class: "coh-thumb", src: safeUrl(f.thumbnail_url), alt: "", loading: "lazy", referrerpolicy: "no-referrer", onerror: (e) => { e.target.replaceWith(h("div", { class: "coh-thumb is-empty" }, "No image")); } })
      : h("div", { class: "coh-thumb is-empty" }, "No image");
    return h("article", { class: ["coh-flag", st !== "open" && "is-closed"] },
      thumb,
      h("div", { class: "coh-flag-main" },
        h("div", { class: "coh-flag-top" },
          h("div", { class: "coh-flag-title" },
            h("strong", null, clean(f.explanation || f.title)),
            h("div", { class: "coh-flag-meta" },
              K.chip(String(f.severity || "medium").toUpperCase(), SEV_KIND[f.severity] || "neutral"),
              K.chip(KIND_LABEL[f.kind] || f.kind || "Other", "line"),
              st === "resolved" ? K.chip("Fixed", "good") : null,
              st === "dismissed" ? K.chip("Dismissed", "neutral") : null,
              h("span", null, clean(f.ad_name || "Ad")),
              f.campaign_name ? h("span", null, `· ${clean(f.campaign_name)}`) : null,
              (f.ad_ids || []).length > 1 ? h("span", null, `· ${f.ad_ids.length} ads use this copy`) : null)),
          h("div", { class: "coh-flag-acts" },
            safeUrl(f.lp_url) ? h("a", { class: "btn line sm", href: safeUrl(f.lp_url), target: "_blank", rel: "noopener" }, "Open page") : null,
            st === "open" ? h("button", { type: "button", class: "btn line sm", onclick: () => flagModal(f, "dismiss") }, "Dismiss") : null,
            st === "open" ? h("button", { type: "button", class: "btn primary sm", onclick: () => flagModal(f, "resolve") }, "Mark fixed") : null)),
        h("div", { class: "coh-quotes" },
          h("blockquote", { class: "coh-q" }, h("small", null, "The ad says"), h("p", null, `"${clean(f.ad_quote)}"`)),
          h("blockquote", { class: "coh-q" }, h("small", null, `The page says${f.page_type ? ` (${clean(f.page_type)} page)` : ""}`), h("p", null, `"${clean(f.page_quote)}"`))),
        f.suggested_fix && st === "open" ? h("div", { class: "coh-fix" }, h("b", null, "Fix: "), clean(f.suggested_fix)) : null,
        st === "resolved" && f.resolution_note ? h("div", { class: "coh-fix" }, h("b", null, "Fixed: "), clean(f.resolution_note)) : null,
        st === "dismissed" ? h("div", { class: "coh-fix" }, h("b", null, "Dismissed because: "), clean(f.dismiss_reason)) : null,
        h("div", { class: "coh-flag-foot muted" }, `Checked by ${clean(f.engine || "model")} ${clean(f.model || "")} · ${when(f.created_at)}${f.board_card_id ? " · on the Agent Board" : ""}`)));
  }

  function flagsCard(d) {
    const all = d.flags || [];
    const count = (s) => all.filter((f) => (f.status || "open") === s).length;
    const seg = K.seg([
      { value: "open", label: `Open (${count("open")})` },
      { value: "resolved", label: `Fixed (${count("resolved")})` },
      { value: "dismissed", label: `Dismissed (${count("dismissed")})` },
      { value: "all", label: `All (${all.length})` },
    ], S.filter, (v) => { S.filter = v; draw(); }, { small: true });
    const list = all.filter((f) => S.filter === "all" || (f.status || "open") === S.filter);
    const started = (d.baseline || {}).status && d.baseline.status !== "not_started";
    return K.card({
      id: "coh-flags",
      title: "Flags",
      span: 12,
      tools: [seg.el],
      body: list.length
        ? h("div", { class: "coh-flag-list" }, list.map(flagCard))
        : K.emptyState(null, {
          art: "calm",
          title: S.filter === "open" ? (started ? "No open flags" : "Nothing checked yet") : "Nothing here",
          hint: started ? "Every flag quotes the ad and the page. Real mismatches also go to the Agent Board." : "Press Check now to run the baseline.",
        }),
    });
  }

  function notJudgedCard(d) {
    const rows = d.not_judged || [];
    if (!rows.length) return null;
    const label = { skipped: "Skipped", error: "Not checked", cannot_tell: "Could not tell" };
    return K.card({
      id: "coh-notjudged",
      title: `Ads not judged (${rows.length})`,
      span: 12,
      help: "Ads with no copy are skipped. A page that could not be read is tried again on the next check.",
      body: h("div", { class: "coh-tw" }, h("table", { class: "t" },
        h("thead", null, h("tr", null, h("th", null, "Ad"), h("th", null, "Result"), h("th", null, "Why"))),
        h("tbody", null, rows.slice(0, 30).map((u) => h("tr", null,
          h("td", null, h("strong", null, clean(u.ad_name || u.key)), h("div", { class: "muted coh-small" }, clean(u.campaign_name || ""))),
          h("td", null, K.chip(label[u.result] || u.result, u.result === "error" ? "attention" : "line")),
          h("td", { class: "coh-small" }, clean(u.note || ""))))))),
    });
  }

  function legacyCard(d) {
    const leg = d.legacy;
    if (!leg || !(leg.flags || []).length) return null;
    const open = leg.flags.filter((f) => f.status !== "resolved").length;
    const det = h("details", { class: "coh-legacy" },
      h("summary", null, leg.superseded
        ? `${leg.flags.length} flags from the old word-match check, superseded by the new baseline on ${when(leg.superseded_at)}.`
        : `${leg.flags.length} flags from the old word-match check (${open} open). The new baseline supersedes them when it runs.`),
      h("ul", null, leg.flags.map((f) => h("li", null,
        `${clean(f.title)} · ${clean(f.ad_name || "")} `,
        K.chip(f.status === "superseded" ? "Superseded" : (f.status === "resolved" ? "Resolved" : "Open (old)"), "line")))));
    return K.card({ id: "coh-legacy", title: "Earlier checks", span: 12, body: det });
  }

  function signalsCard(d) {
    const rows = ((d.summary || {}).signals) || [];
    if (!rows.length) return null;
    return K.card({
      id: "coh-signals",
      title: "Brand proof, store copies and tests",
      span: 12,
      help: "How ready each desk is to write from your own brand facts, how fresh your store copy is, and whether your tests keep moving.",
      body: h("div", { class: "coh-dims" }, rows.map((s) => {
        const val = Number(s.score ?? 0);
        const tone = val >= 80 ? "is-good" : (val >= 60 ? "is-warn" : "is-bad");
        return h("div", { class: "coh-dim-card" },
          h("div", { class: "coh-dim-head" }, h("b", null, clean(s.label)), h("span", { class: "coh-dim-score num" }, `${val}`)),
          h("div", { class: "coh-bar-track" }, h("div", { class: ["coh-bar-fill", tone], style: { width: `${Math.max(4, Math.min(100, val))}%` } })),
          h("span", { class: "coh-dim-sub" }, clean(s.next_step)),
          s.fix_hash ? h("a", { class: "coh-dim-sub", href: String(s.fix_hash) }, "Open ->") : null);
      })),
    });
  }

  function feedCard(d) {
    const events = d.loop_events || [];
    if (!events.length) return null;
    return K.card({
      id: "coh-feed",
      title: `Activity (${events.length})`,
      span: 12,
      help: "Fixes, dismissals and handoffs across the desks.",
      body: h("div", { class: "coh-feed" }, events.map((ev) => h("div", { class: "coh-ev-row" },
        h("div", { class: "coh-ev-main" },
          h("div", { class: "coh-ev-top" },
            K.chip(clean(ev.event_type || "sync"), ev.event_type === "coherence_resolved" ? "good" : "line"),
            h("span", { class: "coh-ev-route" }, `${clean(ev.source_desk || "desk")} -> ${clean(ev.target_desk || "brand_brain")}`)),
          h("div", { class: "coh-small" }, clean(ev.summary))),
        h("span", { class: "coh-ev-time num" }, when(ev.at))))),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const wrap = h("div", { class: "coh-wrap" }, headerTakeaway(d));
    K.layout(wrap, "coherence", [statusCard(d), flagsCard(d), notJudgedCard(d), legacyCard(d), signalsCard(d), feedCard(d)].filter(Boolean));
    ROOT.replaceChildren(wrap);
    schedulePoll();
  }

  async function render(el, ctx) {
    ROOT = el;
    CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try {
      await reloadState();
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, {
        art: "plug",
        title: "Could not load Coherence",
        hint: e.message,
        action: { label: "Try again", onClick: () => render(el, ctx) },
      });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  async function badge(ctx) {
    try {
      const s = await ctx.api("/api/desk/coherence/summary");
      const c = s && s.coherence;
      if (!c) return 0;
      return Number(c.critical_flags || c.open_mismatches || 0);
    } catch (e) {
      return 0;
    }
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "coherence",
    label: "Coherence",
    icon: ICON,
    render,
    badge,
    about: ABOUT.body,
    keywords: "coherence ad landing page mismatch price offer claim baseline check",
  });
})();
