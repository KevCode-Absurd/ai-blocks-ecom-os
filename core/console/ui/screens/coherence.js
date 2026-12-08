/* Cross-Domain Coherence & Closed-Loop Intelligence Bus (#coherence).
   Styles: screens/coherence.css (prefix coh-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 17H7A5 5 0 0 1 7 7h2"/><path d="M15 7h2a5 5 0 1 1 0 10h-2"/><path d="M8 12h8"/></svg>';
  const ABOUT = {
    title: "Cross-Domain Coherence & Closed-Loop Bus",
    body: "Audits Ad Copy <-> Ad Set Targeting <-> Destination Landing Page alignment across 5 conversion dimensions, highlights demographic/price/scent breaks, and records closed-loop learnings back into Brand Brain.",
  };

  const DIM_META = [
    { id: "audience_persona", label: "Audience & Persona", weight: "25%" },
    { id: "message_scent", label: "Message Scent", weight: "25%" },
    { id: "offer_price_parity", label: "Offer & Price Parity", weight: "20%" },
    { id: "brand_voice_continuity", label: "Brand Voice", weight: "15%" },
    { id: "proof_objection_coverage", label: "Proof & Objections", weight: "15%" },
  ];

  const FIX_LABEL = {
    "lp-builder": "Fix on LP Builder ->",
    "creative-static": "Fix Creative ->",
    "creative-video": "Fix Video ->",
    "manager": "Ads Manager ->",
  };

  const S = {
    data: null,
    builderPages: [],
    token: 0,
    mmFilter: "open",
    sevFilter: "all",
    busy: "",
    pairAdCopy: "",
    pairTargeting: "",
    pairLpUrl: "",
    pairLpTitle: "",
    pairLpText: "",
    pairPageId: "",
    pairUseGemini: false,
    pairResult: null,
    evType: "cross_desk_sync",
    evSource: "coherence",
    evTarget: "brand_brain",
    evSummary: "",
  };
  let ROOT = null, CTX = null;

  const clean = (s) => String(s || "").replace(/\u2014/g, " - ");

  function scoreTone(sc) {
    const n = Number(sc || 0);
    if (n >= 80) return "is-good";
    if (n >= 60) return "is-warn";
    return "is-bad";
  }

  function sevChipKind(sev) {
    if (sev === "critical") return "bad";
    if (sev === "high") return "attention";
    return "neutral";
  }

  async function reloadState() {
    const [st, bp] = await Promise.all([
      CTX.api("/api/desk/coherence/state", { fresh: true }),
      CTX.api("/api/desk/lp/builder/state").catch(() => null),
    ]);
    S.data = st;
    S.builderPages = (bp && Array.isArray(bp.pages)) ? bp.pages : [];
  }

  async function runAudit(useGemini) {
    S.busy = useGemini ? "gemini" : "run";
    draw();
    try {
      const res = await CTX.api("/api/desk/coherence/run", {
        method: "POST",
        body: { max_pairs: 8, use_gemini: !!useGemini, fetch_live: true },
      });
      await reloadState();
      if (CTX.refreshBadges) CTX.refreshBadges();
      const st = res.state || S.data || {};
      K.toast(`Coherence audit complete: ${st.overall_score || 0}% across ${st.pairs_audited || 0} pairs (${st.open_mismatches || 0} open).`, "ok");
    } catch (e) {
      K.toast(e.message || "Coherence audit failed", "err");
    }
    S.busy = "";
    draw();
  }

  function openResolveModal(mm) {
    const noteIn = h("textarea", {
      class: "coh-ta",
      placeholder: "Optional note on what was fixed (logged to Brand Brain & event bus)...",
    }, clean(mm.suggested_fix || ""));
    UI.modal({
      title: "Resolve Coherence Mismatch",
      body(el) {
        el.append(
          h("div", { style: { display: "grid", gap: "10px" } },
            h("p", { style: { margin: "0", fontSize: "13px", fontWeight: "600" } }, clean(mm.title)),
            h("p", { class: "muted", style: { margin: "0", fontSize: "12px" } }, `Ad: ${clean(mm.ad_name)} | Target: ${clean(mm.fix_target)}`),
            h("label", { class: "coh-fl" }, h("span", null, "Resolution Learning / Note"), noteIn))
        );
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Mark Resolved & Sync Brain",
          kind: "primary",
          async onClick() {
            const note = clean(noteIn.value.trim());
            try {
              await CTX.api("/api/desk/coherence/resolve", {
                method: "POST",
                body: { mismatch_id: mm.id, note },
              });
              await reloadState();
              if (CTX.refreshBadges) CTX.refreshBadges();
              K.toast("Mismatch resolved and learning logged to Brand Brain.", "ok");
              draw();
              return true;
            } catch (e) {
              K.toast(e.message || "Could not resolve mismatch", "err");
              return false;
            }
          },
        },
      ],
    });
  }

  async function runPairCheck() {
    if (!S.pairAdCopy.trim() && !S.pairTargeting.trim()) {
      K.toast("Enter Ad Copy or Targeting to score.", "warn");
      return;
    }
    S.busy = "pair";
    draw();
    try {
      const res = await CTX.api("/api/desk/coherence/pair", {
        method: "POST",
        body: {
          ad_copy: clean(S.pairAdCopy),
          targeting: clean(S.pairTargeting),
          lp_url: S.pairLpUrl.trim(),
          lp_title: clean(S.pairLpTitle),
          lp_text: clean(S.pairLpText),
          page_id: S.pairPageId,
          use_gemini: !!S.pairUseGemini,
          fetch_live: true,
        },
      });
      S.pairResult = res.pair || null;
      K.toast(`Scored pair: ${S.pairResult?.overall_score ?? 0}% overall.`, "ok");
    } catch (e) {
      K.toast(e.message || "Pair scoring failed", "err");
    }
    S.busy = "";
    draw();
  }

  async function logCustomEvent() {
    if (!S.evSummary.trim()) {
      K.toast("Enter an event summary first.", "warn");
      return;
    }
    S.busy = "event";
    draw();
    try {
      await CTX.api("/api/desk/coherence/event", {
        method: "POST",
        body: {
          event_type: S.evType,
          source_desk: S.evSource,
          target_desk: S.evTarget,
          summary: clean(S.evSummary.trim()),
        },
      });
      S.evSummary = "";
      await reloadState();
      K.toast("Recorded cross-desk event to loop bus.", "ok");
    } catch (e) {
      K.toast(e.message || "Could not log event", "err");
    }
    S.busy = "";
    draw();
  }

  function headerTakeaway(d) {
    const score = Number(d.overall_score || 0);
    const open = Number(d.open_mismatches || 0);
    const crit = Number(d.critical_flags || 0);
    const verdict = crit > 0 || score < 60 ? "bad" : (open > 0 || score < 80 ? "attention" : "good");
    return K.takeaway({
      verdict,
      status: open ? `${open} open mismatch${open === 1 ? "" : "es"}${crit ? ` (${crit} critical)` : ""}` : "All audited pairs aligned",
      say: `${d.pairs_audited || 0} Ad <-> Targeting <-> LP pair(s) audited across 5 conversion dimensions.`,
      numbers: [
        { id: "coh-score", label: "Coherence Score", value: `${score}%`, sub: `${score}/100 weighted` },
        { id: "coh-pairs", label: "Pairs Audited", num: Number(d.pairs_audited || 0), fmt: fmt.num, sub: "Active & top ads" },
        { id: "coh-open", label: "Open Mismatches", num: open, fmt: fmt.num, sub: "Ranked by severity" },
        { id: "coh-crit", label: "Critical Flags", num: crit, fmt: fmt.num, sub: "Immediate leaks" },
        { id: "coh-res", label: "Resolved", num: Number(d.resolved_count || 0), fmt: fmt.num, sub: "Synced to Brain" },
      ],
      tools: [
        h("button", {
          type: "button",
          class: "btn line sm",
          disabled: !!S.busy,
          onclick: () => runAudit(false),
        }, S.busy === "run" ? "Auditing..." : "Run Audit"),
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy,
          onclick: () => runAudit(true),
        }, S.busy === "gemini" ? "Deep Auditing..." : "Deep Gemini Audit"),
      ],
    });
  }

  function dimensionsCard(d) {
    const scores = d.dimension_scores || {};
    return K.card({
      id: "coh-dims",
      title: "5-Dimension Funnel Coherence Breakdown",
      span: 12,
      help: "Weighted score across Audience/Persona (25%), Message Scent (25%), Offer & Price Parity (20%), Brand Voice (15%), and Proof/Objections (15%).",
      body: h("div", { class: "coh-dims" }, DIM_META.map((dim) => {
        const val = Number(scores[dim.id] ?? 0);
        return h("div", { class: "coh-dim-card" },
          h("div", { class: "coh-dim-head" },
            h("b", null, dim.label),
            h("span", { class: "coh-dim-score num" }, `${val}%`)),
          h("div", { class: "coh-bar-track" },
            h("div", { class: ["coh-bar-fill", scoreTone(val)], style: { width: `${Math.max(4, Math.min(100, val))}%` } })),
          h("span", { class: "coh-dim-sub" }, `Weight ${dim.weight}`));
      })),
    });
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
        return h("div", { class: "coh-dim-card" },
          h("div", { class: "coh-dim-head" },
            h("b", null, clean(s.label)),
            h("span", { class: "coh-dim-score num" }, `${val}`)),
          h("div", { class: "coh-bar-track" },
            h("div", { class: ["coh-bar-fill", scoreTone(val)], style: { width: `${Math.max(4, Math.min(100, val))}%` } })),
          h("span", { class: "coh-dim-sub" }, clean(s.next_step)),
          s.fix_hash ? h("a", { class: "coh-dim-sub", href: String(s.fix_hash) }, "Open ->") : null);
      })),
    });
  }

  function mismatchesCard(d) {
    const all = d.mismatches || [];
    const openCnt = all.filter((m) => m.status !== "resolved").length;
    const resCnt = all.filter((m) => m.status === "resolved").length;

    const statusSeg = K.seg([
      { value: "open", label: `Open (${openCnt})` },
      { value: "resolved", label: `Resolved (${resCnt})` },
      { value: "all", label: `All (${all.length})` },
    ], S.mmFilter, (v) => { S.mmFilter = v; draw(); }, { small: true });

    const sevSel = h("select", { class: "field sm" },
      [
        { v: "all", l: "All Severities" },
        { v: "critical", l: "Critical Only" },
        { v: "high", l: "High Only" },
        { v: "medium", l: "Medium Only" },
      ].map((o) => h("option", { value: o.v, selected: S.sevFilter === o.v || null }, o.l)));
    sevSel.addEventListener("change", () => { S.sevFilter = sevSel.value; draw(); });

    const filtered = all.filter((m) => {
      if (S.mmFilter === "open" && m.status === "resolved") return false;
      if (S.mmFilter === "resolved" && m.status !== "resolved") return false;
      if (S.sevFilter !== "all" && m.severity !== S.sevFilter) return false;
      return true;
    });

    const listEl = filtered.length
      ? h("div", { class: "coh-mm-list" }, filtered.map((m) => {
        const isRes = m.status === "resolved";
        const dimLbl = (DIM_META.find((x) => x.id === m.dimension) || {}).label || m.dimension;
        const fixLbl = FIX_LABEL[m.fix_target] || "Inspect Fix ->";
        const fixHash = m.fix_hash || `#${m.fix_target || "lp-builder"}`;
        return h("article", { class: ["coh-mm-card", isRes && "is-resolved"] },
          h("div", { class: "coh-mm-top" },
            h("div", { class: "coh-mm-title" },
              h("strong", { style: { fontSize: "13.5px" } }, clean(m.title)),
              h("div", { class: "coh-mm-meta" },
                K.chip(String(m.severity || "medium").toUpperCase(), sevChipKind(m.severity)),
                K.chip(dimLbl, "line"),
                isRes ? K.chip("Resolved", "good") : null,
                h("span", null, clean(m.ad_name || "Ad")),
                m.campaign_name ? h("span", null, `· ${clean(m.campaign_name)}`) : null)),
            h("div", { class: "coh-mm-acts" },
              h("a", { class: "btn line sm", href: fixHash }, fixLbl),
              !isRes
                ? h("button", {
                  type: "button",
                  class: "btn primary sm",
                  onclick: () => openResolveModal(m),
                }, "Resolve")
                : null)),
          h("div", { class: "coh-mm-cols" },
            h("div", { class: "coh-mm-box" },
              h("small", null, "Ad Creative Says"),
              h("p", null, clean(m.ad_says))),
            h("div", { class: "coh-mm-box" },
              h("small", null, "Targeting"),
              h("p", null, clean(m.targeting_says))),
            h("div", { class: "coh-mm-box" },
              h("small", null, "Landing Page Says"),
              h("p", null, clean(m.lp_says)))),
          h("div", { class: "coh-mm-fix" },
            h("strong", null, isRes ? "Resolution: " : "Suggested Fix: "),
            clean(isRes && m.resolution_note ? m.resolution_note : m.suggested_fix)));
      }))
      : K.emptyState(null, {
        art: "calm",
        title: S.mmFilter === "open" ? "Zero open mismatches" : "No mismatches match this filter",
        hint: "Run an audit or test a live Ad <-> LP pair below to inspect alignment.",
      });

    return K.card({
      id: "coh-mismatches",
      title: `Ranked Mismatches Queue (${filtered.length})`,
      span: 12,
      tools: [statusSeg.el, sevSel],
      body: listEl,
    });
  }

  function pairCheckerCard() {
    const adTa = h("textarea", {
      class: "coh-ta",
      placeholder: `Paste ad primary text & headline (e.g. Women 45-55, ${fmt.currency() === "INR" ? "Rs 2,500" : fmt.inrFull(2500)} only, Free shipping)...`,
    });
    adTa.value = S.pairAdCopy;
    adTa.addEventListener("input", () => { S.pairAdCopy = adTa.value; });

    const tgtIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "e.g. Women 45-55 | Interests: Gifting, Fine Jewelry",
      value: S.pairTargeting,
    });
    tgtIn.addEventListener("input", () => { S.pairTargeting = tgtIn.value; });

    const urlIn = h("input", {
      class: "field sm",
      type: "url",
      placeholder: "https://yourstore.com/products/...",
      value: S.pairLpUrl,
    });
    urlIn.addEventListener("input", () => { S.pairLpUrl = urlIn.value; });

    const titleIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "Optional LP H1 / Title...",
      value: S.pairLpTitle,
    });
    titleIn.addEventListener("input", () => { S.pairLpTitle = titleIn.value; });

    const pageSel = h("select", { class: "field sm" },
      h("option", { value: "" }, "-- Optional: Use LP Builder Page --"),
      ...(S.builderPages || []).map((p) => h("option", { value: p.id, selected: S.pairPageId === p.id || null }, `[${p.template_type}] ${clean(p.title)}`)));
    pageSel.addEventListener("change", () => {
      S.pairPageId = pageSel.value;
      const hit = (S.builderPages || []).find((p) => p.id === pageSel.value);
      if (hit && !S.pairLpTitle) S.pairLpTitle = clean(hit.title || "");
    });

    const lpTa = h("textarea", {
      class: "coh-ta",
      placeholder: "Paste Landing Page hero + body copy (leave blank if scoring by LP URL or Builder Page)...",
    });
    lpTa.value = S.pairLpText;
    lpTa.addEventListener("input", () => { S.pairLpText = lpTa.value; });

    const gemChk = h("input", { type: "checkbox", checked: !!S.pairUseGemini });
    gemChk.addEventListener("change", () => { S.pairUseGemini = !!gemChk.checked; });

    let resultNode = null;
    if (S.pairResult) {
      const pr = S.pairResult;
      const sc = pr.dimension_scores || {};
      const mms = pr.mismatches || [];
      resultNode = h("div", { class: "coh-result" },
        h("div", { style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "10px", flexWrap: "wrap" } },
          h("strong", { style: { fontSize: "14px" } }, `Live Coherence Score: ${pr.overall_score}%`),
          h("div", { class: "coh-mini-dims" }, DIM_META.map((dm) =>
            h("span", { class: "coh-mini-dim num" }, `${dm.label}: ${sc[dm.id] ?? 0}%`)))),
        (pr.gemini_notes || []).length
          ? h("div", { style: { fontSize: "12px", color: "var(--text-2)" } },
            h("strong", null, "Gemini Notes: "),
            clean((pr.gemini_notes || []).join(" | ")))
          : null,
        mms.length
          ? h("div", { style: { display: "grid", gap: "6px" } }, mms.map((m) => h("div", { class: "coh-mm-fix" },
            K.chip(String(m.severity || "medium").toUpperCase(), sevChipKind(m.severity)),
            " ",
            h("strong", null, clean(m.title)),
            ": ",
            clean(m.suggested_fix))))
          : K.chip("No mismatches detected for this pair", "good"));
    }

    return K.card({
      id: "coh-checker",
      title: "On-Demand Ad <-> LP Pair Checker",
      span: 12,
      tools: [
        h("label", { style: { display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "12px", color: "var(--muted)", cursor: "pointer" } }, gemChk, h("span", null, "Gemini Check")),
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: !!S.busy,
          onclick: runPairCheck,
        }, S.busy === "pair" ? "Scoring..." : "Score Live"),
      ],
      body: h("div", { class: "coh-form" },
        h("div", { class: "coh-form-grid" },
          h("label", { class: "coh-fl" }, h("span", null, "Ad Copy & Hook"), adTa),
          h("label", { class: "coh-fl" }, h("span", null, "Landing Page Copy (Optional)"), lpTa)),
        h("div", { class: "coh-form-grid" },
          h("label", { class: "coh-fl" }, h("span", null, "Ad Set Targeting"), tgtIn),
          h("label", { class: "coh-fl" }, h("span", null, "Destination LP URL"), urlIn),
          h("label", { class: "coh-fl" }, h("span", null, "LP Headline / Title"), titleIn),
          h("label", { class: "coh-fl" }, h("span", null, "Builder LP Page"), pageSel)),
        resultNode),
    });
  }

  function pairsCard(d) {
    const pairs = d.pairs || [];
    if (!pairs.length) {
      return K.card({
        id: "coh-pairs-card",
        title: "Audited Ad-to-LP Pairs (0)",
        span: 12,
        body: h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No active ad pairs audited yet. Click Run Audit above."),
      });
    }
    const showMoney = !UI.moneyHidden;
    return K.card({
      id: "coh-pairs-card",
      title: `Audited Ad-to-LP Pairs (${pairs.length})`,
      span: 12,
      body: h("div", { class: "coh-tw" },
        h("table", { class: "t" },
          h("thead", null, h("tr", null,
            h("th", null, "Ad / Campaign"),
            h("th", null, "Destination LP"),
            h("th", { class: "n" }, "Score"),
            h("th", null, "5 Dimensions"),
            h("th", { class: "n" }, "Open Flags"),
            showMoney ? h("th", { class: "n" }, "Spend") : null,
            h("th", null, "Inspect"))),
          h("tbody", null, pairs.map((p) => {
            const sc = p.dimension_scores || {};
            const ov = Number(p.overall_score || 0);
            const chipK = ov >= 80 ? "good" : (ov >= 60 ? "attention" : "bad");
            return h("tr", null,
              h("td", null,
                h("strong", null, clean(p.ad_name || "Ad")),
                h("div", { class: "muted", style: { fontSize: "11.5px" } }, clean(p.campaign_name || ""))),
              h("td", null,
                p.lp_url
                  ? h("a", { href: p.lp_url, target: "_blank", rel: "noopener", style: { fontSize: "12px" } }, clean(p.lp_title || p.lp_url).slice(0, 56))
                  : h("span", { class: "muted" }, clean(p.lp_title || "Storefront")),
                h("div", { class: "muted", style: { fontSize: "11px" } }, clean(p.targeting || "").slice(0, 64))),
              h("td", { class: "n num" }, K.chip(`${ov}%`, chipK)),
              h("td", null, h("div", { class: "coh-mini-dims" }, DIM_META.map((dm) =>
                h("span", { class: "coh-mini-dim num" }, `${dm.label.split(" ")[0]} ${sc[dm.id] ?? 0}%`)))),
              h("td", { class: "n num" }, String(p.open_mismatches ?? (p.mismatches || []).length)),
              showMoney ? h("td", { class: "n num" }, p.spend != null ? fmt.inr(p.spend) : "-") : null,
              h("td", null, h("button", {
                type: "button",
                class: "btn line sm",
                onclick: () => {
                  S.pairAdCopy = clean(p.ad_copy || "");
                  S.pairTargeting = clean(p.targeting || "");
                  S.pairLpUrl = p.lp_url || "";
                  S.pairLpTitle = clean(p.lp_title || "");
                  S.pairLpText = clean(p.lp_snippet || "");
                  S.pairResult = p;
                  draw();
                  document.getElementById("coh-checker")?.scrollIntoView({ behavior: "smooth", block: "start" });
                },
              }, "Load")));
          })))),
    });
  }

  function feedCard(d) {
    const events = d.loop_events || [];
    const typeSel = h("select", { class: "field sm" },
      ["cross_desk_sync", "creative_to_launch", "cro_winner_to_brain", "seo_question_to_creative", "meta_winner_to_brain", "coherence_resolved"]
        .map((t) => h("option", { value: t, selected: S.evType === t || null }, t)));
    typeSel.addEventListener("change", () => { S.evType = typeSel.value; });

    const srcIn = h("input", { class: "field sm", type: "text", placeholder: "source desk", value: S.evSource });
    srcIn.addEventListener("input", () => { S.evSource = srcIn.value; });

    const tgtIn = h("input", { class: "field sm", type: "text", placeholder: "target desk", value: S.evTarget });
    tgtIn.addEventListener("input", () => { S.evTarget = tgtIn.value; });

    const sumIn = h("input", { class: "field sm", type: "text", placeholder: "Log a cross-desk learning or handoff note...", value: S.evSummary });
    sumIn.addEventListener("input", () => { S.evSummary = sumIn.value; });

    const form = h("div", { class: "coh-ev-form" },
      h("label", { class: "coh-fl" }, h("span", null, "Event Type"), typeSel),
      h("label", { class: "coh-fl" }, h("span", null, "Source Desk"), srcIn),
      h("label", { class: "coh-fl" }, h("span", null, "Target Desk"), tgtIn),
      h("label", { class: "coh-fl" }, h("span", null, "Summary"), sumIn),
      h("button", {
        type: "button",
        class: "btn line sm",
        disabled: !!S.busy,
        onclick: logCustomEvent,
      }, S.busy === "event" ? "Saving..." : "Record Event"));

    const list = events.length
      ? h("div", { class: "coh-feed" }, events.map((ev) => h("div", { class: "coh-ev-row" },
        h("div", { class: "coh-ev-main" },
          h("div", { class: "coh-ev-top" },
            K.chip(clean(ev.event_type || "sync"), ev.event_type === "coherence_resolved" || ev.event_type === "cro_winner_to_brain" ? "good" : "line"),
            h("span", { class: "coh-ev-route" }, `${clean(ev.source_desk || "desk")} -> ${clean(ev.target_desk || "brand_brain")}`)),
          h("div", { style: { fontSize: "12.5px", color: "var(--text)" } }, clean(ev.summary))),
        h("span", { class: "coh-ev-time num" }, clean(String(ev.at || "").slice(0, 16).replace("T", " "))))))
      : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No cross-desk loop events recorded yet.");

    return K.card({
      id: "coh-feed",
      title: `Closed-Loop Activity Bus (${events.length})`,
      span: 12,
      help: "Unified feed of Coherence resolutions, Brand Brain updates, Creative handoffs, CRO winners, and SEO/AEO runs.",
      body: h("div", null, form, list),
    });
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const wrap = h("div", { class: "coh-wrap" }, headerTakeaway(d));
    K.layout(wrap, "coherence", [
      dimensionsCard(d),
      signalsCard(d),
      mismatchesCard(d),
      pairCheckerCard(),
      pairsCard(d),
      feedCard(d),
    ]);
    ROOT.replaceChildren(wrap);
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
        title: "Could not load Coherence Scorecard",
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
    keywords: "coherence scent audit mismatch persona parity price offer brand brain loop",
  });
})();
