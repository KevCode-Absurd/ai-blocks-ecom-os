/* Compact Meta Guardrails drawers, modals & inline widgets (window.MetaGuard).
   No standalone screen: integrates directly into Overall Brand, Meta Overview,
   Ads Manager, Static Ads Studio, and Settings. */
(function () {
  "use strict";
  const { h, fmt, toast, drawer, modal } = window.UI;

  const money = (v) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "-" : fmt.inr(Number(v)));
  const intVal = (v) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "0" : fmt.num(Math.round(Number(v))));
  const deltaTxt = (v) => (v === null || v === undefined ? "-" : `${v > 0 ? "+" : ""}${v}%`);

  let _sweepMemo = null;

  function blindBar(items) {
    if (!items || !items.length) return null;
    return h("details", { class: "mg-blind" },
      h("summary", null,
        h("span", { class: "mg-dot amber" }),
        `Couldn't check (${items.length})`),
      h("div", { class: "mg-list" }, ...items.map((it) =>
        h("div", { class: "mg-row" },
          h("strong", null, it.area || "Scope"),
          h("span", { class: "muted" }, it.reason || "")))));
  }

  /* The finding's evidence and fix sit behind an (i), not on the page. */
  const findingHelp = (f) => (window.K && (f.evidence || f.fix)
    ? window.K.help({ title: "Why and how to fix", body: [f.evidence, f.fix && `Fix: ${f.fix}`].filter(Boolean).join(" ") })
    : null);

  /* ------------------------------------------------ 1. Setup Leak Check (Drawer + Badge) */
  function sweepButton(ctx) {
    const dot = h("span", { class: "mg-dot slate", "aria-hidden": "true" });
    const lbl = h("span", null, "Setup check");
    const btn = h("button", {
      type: "button",
      class: "btn line sm mg-pill",
      title: "Checks links, stock, promo end dates and Meta defaults",
      onclick: () => openSweep(ctx),
    }, dot, lbl);

    const paint = (d) => {
      if (!btn.isConnected || !d || !d.counts) return;
      const reds = Number(d.counts.red_flags || 0);
      const flags = Number(d.counts.flags || 0);
      if (reds > 0) {
        dot.className = "mg-dot red";
        lbl.textContent = `Setup · ${reds} red`;
      } else if (flags > 0) {
        dot.className = "mg-dot amber";
        lbl.textContent = `Setup · ${flags} check`;
      } else {
        dot.className = "mg-dot green";
        lbl.textContent = "Setup · OK";
      }
    };

    const brandId = (ctx && ctx.brand && ctx.brand.id) || "";
    if (_sweepMemo && _sweepMemo.brandId === brandId && Date.now() - _sweepMemo.at < 120000) {
      paint(_sweepMemo.data);
    } else if (ctx && ctx.api) {
      ctx.api("/api/desk/meta-ops/sweep").then((d) => {
        _sweepMemo = { brandId, at: Date.now(), data: d };
        paint(d);
      }).catch(() => {});
    }
    return btn;
  }

  function openSweep(ctx) {
    const body = h("div", { class: "mg-stack" });
    drawer({
      title: "Setup Leak Check",
      sub: "Links, stock, promo end dates, Meta defaults",
      width: "min(620px, 100vw)",
      body: (el) => el.append(body),
    });

    function run(live) {
      body.replaceChildren(h("p", { class: "muted" }, live ? "Checking live landing pages and stock..." : "Running setup sweep..."));
      const req = live
        ? ctx.api("/api/desk/meta-ops/sweep", { method: "POST", body: { live_url_check: true, max_live_urls: 12 } })
        : ctx.api("/api/desk/meta-ops/sweep");
      req.then((d) => {
        if (!body.isConnected) return;
        const brandId = (ctx && ctx.brand && ctx.brand.id) || "";
        _sweepMemo = { brandId, at: Date.now(), data: d };
        const reds = d.red_flags || [];
        const flags = d.flags || [];
        const parts = [
          h("div", { class: "mg-bar" },
            h("strong", { class: "mg-verdict" }, d.verdict_line || "Sweep complete"),
            h("button", { type: "button", class: "btn primary sm", onclick: () => run(true) }, "Check live URLs & stock")),
          blindBar(d.could_not_check),
          h("section", { class: "mg-sec" },
            h("div", { class: "mg-sec-h" }, h("span", { class: "mg-dot red" }), `Fix today (${reds.length})`),
            reds.length
              ? h("div", { class: "mg-list" }, ...reds.map((f) => h("div", { class: "mg-item red" },
                h("div", { class: "mg-item-top" }, h("strong", null, f.issue), h("span", { class: "mo-chip" }, f.section)),
                h("div", { class: "mg-item-sub" }, f.entity_name, findingHelp(f)))))
              : h("p", { class: "muted" }, "Zero red flags found.")),
          h("section", { class: "mg-sec" },
            h("div", { class: "mg-sec-h" }, h("span", { class: "mg-dot amber" }), `Review (${flags.length})`),
            flags.length
              ? h("div", { class: "mg-list" }, ...flags.map((f) => h("div", { class: "mg-item" },
                h("div", { class: "mg-item-top" },
                  h("strong", null, f.issue),
                  f.meta_default ? h("span", { class: "mo-chip amber" }, "Meta default") : h("span", { class: "mo-chip" }, f.section)),
                h("div", { class: "mg-item-sub" }, f.entity_name, findingHelp(f)))))
              : h("p", { class: "muted" }, "Zero setup flags.")),
        ].filter(Boolean);
        body.replaceChildren(...parts);
      }).catch((e) => {
        if (body.isConnected) body.replaceChildren(h("p", { class: "muted" }, `Could not run sweep: ${e.message}`));
      });
    }
    run(false);
  }

  /* ------------------------------------------------ 2. Weekly Creative Read + 72h Shield (Drawer) */
  function openCreativeRead(ctx) {
    const body = h("div", { class: "mg-stack" });
    drawer({
      title: "Weekly Creative Read",
      sub: "Top 3 moves; new ads protected for 72h",
      width: "min(680px, 100vw)",
      body: (el) => el.append(body),
    });

    let scope = "all";
    let targetCpa = null;
    let activeTab = "carrying";

    function load(stress) {
      body.replaceChildren(h("p", { class: "muted" }, "Reading 7d / 14d creative buckets..."));
      const qs = `scope=${encodeURIComponent(scope)}${targetCpa ? `&target_cpa=${encodeURIComponent(targetCpa)}` : ""}`;
      ctx.api(`/api/desk/meta-ops/creative-read?${qs}`).then((d) => {
        if (!body.isConnected) return;
        const b = d.buckets || {};
        const scopeSel = h("select", { class: "field sm", "aria-label": "Scope", onchange: (e) => { scope = e.target.value; load(null); } },
          h("option", { value: "all", selected: scope === "all" || null }, "All active"),
          h("option", { value: "prospecting", selected: scope === "prospecting" || null }, "Prospecting"));
        const cpaIn = h("input", {
          type: "number", class: "field sm mg-cpa", "aria-label": "Target CPA",
          placeholder: d.target_cpa ? `Target CPA ${Math.round(d.target_cpa)}` : "Target CPA",
          value: targetCpa ? String(targetCpa) : "",
          onchange: () => { const v = Number(cpaIn.value); targetCpa = Number.isFinite(v) && v > 0 ? v : null; load(null); },
        });
        const stressBtn = h("button", {
          type: "button", class: "btn primary sm",
          onclick: () => {
            stressBtn.disabled = true;
            ctx.api("/api/desk/meta-ops/creative-read/stress-test", { method: "POST", body: { scope, target_cpa: targetCpa } })
              .then((st) => load(st))
              .catch((e) => { toast(e.message, "err"); stressBtn.disabled = false; });
          },
        }, "Stress-test kills");

        const listBox = h("div", { class: "mg-list" });
        const tabDefs = [
          ["carrying", `Carrying (${(b.carrying || []).length})`],
          ["fading", `Fading (${(b.fading || []).length})`],
          ["not_working", `Kill >72h (${(b.not_working || []).length})`],
          ["too_new", `72h Shield (${(b.too_new || []).length})`],
        ];
        const tabBtns = [];
        function drawBucket(id) {
          activeTab = id;
          tabBtns.forEach((bt) => bt.classList.toggle("on", bt.dataset.tab === id));
          const rows = b[id] || [];
          if (!rows.length) {
            listBox.replaceChildren(h("p", { class: "muted" }, "None in this bucket."));
            return;
          }
          listBox.replaceChildren(...rows.map((a) => {
            const chip = id === "carrying"
              ? h("span", { class: "mo-chip green" }, `${a.spend_share_pct}% spend`)
              : id === "too_new"
                ? h("span", { class: "mo-chip green" }, `72h shield · ${a.hours_live}h`)
                : id === "not_working"
                  ? h("span", { class: "mo-chip red" }, `${a.verdict_conversions ?? 0} conv`)
                  : h("span", { class: `mo-chip ${a.still_below_target ? "green" : "amber"}` }, a.still_below_target ? "Below target" : "Fading");
            const meta = id === "carrying"
              ? `7d ${money(a.spend_7d)} · ${a.conversions_7d} conv · CPA ${money(a.cpa_7d)}`
              : id === "fading"
                ? `${a.signal} · ${a.recommendation}`
                : id === "too_new"
                  ? `First spend ${a.first_spend_date || "-"} · ${money(a.spend_7d)} spent · protected`
                  : `Live ${a.hours_live}h · 14d ${money(a.spend_14d)} · ${a.reason}`;
            return h("div", { class: ["mg-item", id === "not_working" && "red"] },
              h("div", { class: "mg-item-top" }, h("strong", null, a.ad_name), chip),
              h("div", { class: "mg-item-sub" }, meta));
          }));
        }
        const tabBar = h("div", { class: "mo-tabs" }, ...tabDefs.map(([id, label]) => {
          const bt = h("button", { type: "button", class: `mo-tab${activeTab === id ? " on" : ""}`, dataset: { tab: id }, onclick: () => drawBucket(id) }, label);
          tabBtns.push(bt);
          return bt;
        }));
        drawBucket(activeTab);

        const parts = [
          h("div", { class: "mg-bar" },
            h("div", { class: "mg-bar-l" }, cpaIn, scopeSel),
            stressBtn),
          blindBar(d.could_not_check),
          stress ? h("section", { class: "mg-sec mg-stress" },
            h("div", { class: "mg-sec-h" }, h("span", { class: "mg-dot amber" }), `Stress-test: ${stress.flipped || 0} flipped · ${stress.survived || 0} survived`),
            h("div", { class: "mg-list" }, ...(stress.results || []).map((r) => h("div", { class: "mg-item" },
              h("div", { class: "mg-item-top" }, h("strong", null, r.ad_name), h("span", { class: `mo-chip ${r.flipped ? "amber" : "green"}` }, r.flipped ? `Flipped -> ${r.final_verdict}` : r.final_verdict)),
              h("div", { class: "mg-item-sub" }, `${r.hours_live}h live · ${r.recent_48h_spend_pct ?? 0}% spend in 48h`, r.reason && window.K ? window.K.help(r.reason) : null))))) : null,
          (d.top_actions || []).length ? h("section", { class: "mg-sec" },
            h("div", { class: "mg-sec-h" }, "Top moves this week"),
            h("div", { class: "mg-list" }, ...d.top_actions.map((a) => h("div", { class: "mg-item" },
              h("div", { class: "mg-item-top" }, h("strong", null, `${a.priority}. ${a.title}`), a.impact && window.K ? window.K.help(a.impact) : null))))) : null,
          tabBar,
          listBox,
        ].filter(Boolean);
        body.replaceChildren(...parts);
      }).catch((e) => {
        if (body.isConnected) body.replaceChildren(h("p", { class: "muted" }, `Could not load creative read: ${e.message}`));
      });
    }
    load(null);
  }

  /* ------------------------------------------------ 3. Drop Diagnosis (Drawer) */
  function openDiagnose(ctx) {
    const body = h("div", { class: "mg-stack" });
    drawer({
      title: "Diagnose Performance Drop",
      sub: "Revenue = Sessions x CVR x AOV + hypothesis check",
      width: "min(660px, 100vw)",
      body: (el) => el.append(body),
    });

    let days = 7;
    const PRESETS = [
      "Broken size curve or out-of-stock SKUs hurt conversion rate",
      "Meta CPCs rose from creative fatigue",
      "Budget cut or traffic drop reduced sessions",
    ];

    function run(hyps) {
      body.replaceChildren(h("p", { class: "muted" }, "Decomposing revenue movers..."));
      const req = hyps && hyps.length
        ? ctx.api("/api/desk/meta-ops/diagnose", { method: "POST", body: { mode: "hypotheses", days, hypotheses: hyps } })
        : ctx.api(`/api/desk/meta-ops/diagnose?days=${days}`);
      req.then((d) => {
        if (!body.isConnected) return;
        const cur = d.current || {};
        const dl = d.deltas || {};
        const dCls = (v) => (v == null ? "" : (v >= 0 ? "up" : "down"));
        const winSel = h("select", { class: "field sm", "aria-label": "Window", onchange: (e) => { days = Number(e.target.value); run(hyps); } },
          ...[7, 14, 28].map((n) => h("option", { value: String(n), selected: days === n || null }, `${n}d vs prior ${n}d`)));
        const hypIn = h("input", { class: "field sm", type: "text", placeholder: "Type a hypothesis to test against data...", value: (hyps && hyps[0]) || "" });

        const eqBox = (label, val, pct, isDom) => h("div", { class: ["mg-eq-box", isDom && "dom"] },
          h("span", { class: "mg-eq-l" }, label),
          h("strong", { class: "num" }, val),
          h("span", { class: `mo-eq-delta ${dCls(pct)}` }, `${deltaTxt(pct)}${isDom ? " · Top mover" : ""}`));

        const parts = [
          h("div", { class: "mg-bar" },
            h("strong", { class: "mg-verdict" }, d.primary_cause || "Decomposition ready"),
            winSel),
          blindBar(d.could_not_check),
          h("div", { class: "mg-eq" },
            eqBox("Revenue", money(cur.revenue), dl.revenue_pct, false),
            eqBox("Sessions", intVal(cur.sessions), dl.sessions_pct, d.dominant_lever === "sessions"),
            eqBox("CVR", `${cur.cvr_pct ?? 0}%`, dl.cvr_pct, d.dominant_lever === "cvr"),
            eqBox("AOV", money(cur.aov), dl.aov_pct, d.dominant_lever === "aov")),
          (d.drilldown || []).length ? h("section", { class: "mg-sec" },
            h("div", { class: "mg-sec-h" }, `Why ${String(d.dominant_lever || "").toUpperCase()} moved`),
            h("div", { class: "mg-list" }, ...d.drilldown.slice(0, 4).map((dr) => h("div", { class: "mg-item" },
              h("div", { class: "mg-item-top" }, h("strong", null, dr.metric || dr.label, dr.detail && window.K ? window.K.help(dr.detail) : null), h("span", { class: "mo-chip" }, dr.delta != null ? deltaTxt(dr.delta) : String(dr.value ?? "-"))))))) : null,
          h("section", { class: "mg-sec" },
            h("div", { class: "mg-sec-h" }, "Test a hypothesis"),
            h("div", { class: "mo-presets" }, ...PRESETS.map((txt) => h("button", {
              type: "button", class: "mo-preset",
              onclick: () => { hypIn.value = txt; run([txt]); },
            }, txt))),
            h("div", { class: "mg-bar" },
              hypIn,
              h("button", { type: "button", class: "btn primary sm", onclick: () => { const v = hypIn.value.trim(); if (v) run([v]); } }, "Test")),
            ...(d.unlisted_signals || []).map((sig) => h("div", { class: "mg-item red" }, h("div", { class: "mg-item-sub" }, `Also noticed: ${sig}`))),
            ...(d.hypothesis_results || []).map((r) => h("div", { class: "mg-item" },
              h("div", { class: "mg-item-top" },
                h("strong", null, r.hypothesis, (r.evidence_for || r.evidence_against) && window.K ? window.K.help(r.evidence_for || r.evidence_against) : null),
                h("span", { class: `mo-chip ${r.status === "survived" ? "red" : (r.status === "killed" ? "green" : "amber")}` }, r.status.toUpperCase()))))),
        ].filter(Boolean);
        body.replaceChildren(...parts);
      }).catch((e) => {
        if (body.isConnected) body.replaceChildren(h("p", { class: "muted" }, `Diagnosis failed: ${e.message}`));
      });
    }
    run([]);
  }

  /* ------------------------------------------------ 4. Campaign Draft & Launch Builder (Modal) */
  function openDraftBuilder(ctx, prefill) {
    const pre = prefill || {};
    const out = h("div", { class: "mg-stack" });
    const offerIn = h("input", { class: "field sm", type: "text", value: pre.offer || "EvergreenHero", placeholder: "Offer or concept" });
    const audIn = h("input", { class: "field sm", type: "text", value: pre.audience || "Broad", placeholder: "Broad, Lookalike, Retargeting" });
    const budIn = h("input", { class: "field sm", type: "number", value: String(pre.daily_budget || 3000), min: "100" });
    const endIn = h("input", { class: "field sm", type: "date", value: pre.end_date || "" });
    const urlIn = h("input", { class: "field sm", type: "text", value: pre.landing_url || "", placeholder: "https://yourstore.com/products/hero" });
    const labIn = h("input", { class: "field sm", type: "text", value: pre.labels || "Concept01_HookA", placeholder: "HookA, HookB" });

    let launchMode = pre.publish_live ? "live" : "paused";
    let lastPlan = null;
    let lastWarnings = [];
    let closeModal = null;
    let previewTimer = 0;

    const payload = () => {
      const labels = labIn.value.split(",").map((s) => s.trim()).filter(Boolean);
      return {
        objective: "OUTCOME_SALES",
        offer: offerIn.value.trim() || "HeroOffer",
        audience: audIn.value.trim() || "Broad",
        daily_budget: Number(budIn.value) || 3000,
        end_date: endIn.value || null,
        ads: (labels.length ? labels : ["Concept01_HookA"]).map((label) => ({ label, landing_url: urlIn.value.trim() })),
      };
    };

    const audiencePreset = (raw) => {
      const s = String(raw || "").toLowerCase();
      if (s.includes("retarget") || s.includes("bof") || s.includes("mof")) return "retargeting";
      if (s.includes("lookalike") || s.includes("lal")) return "lookalike";
      return "broad";
    };

    const openInLaunchStudio = (pl, goLive) => {
      const p = payload();
      const plan = pl || lastPlan || {};
      const endDate = endIn.value || plan.end_date || "";
      const bp = {
        title: plan.campaign_name || p.offer,
        prompt: [p.offer, p.audience, urlIn.value.trim()].filter(Boolean).join(" · "),
        publish_live: !!goLive,
        landing_url: urlIn.value.trim(),
        ad_labels: (p.ads || []).map((a) => a.label).filter(Boolean),
        campaign: {
          name: plan.campaign_name || p.offer,
          objective: plan.objective || p.objective || "OUTCOME_SALES",
          budget_level: plan.budget_level || "CBO",
          daily_budget: Number(plan.daily_budget || p.daily_budget) || 3000,
          end_date: endDate || undefined,
          schedule: endDate ? { end_date: endDate, end_time: "23:59", auto_pause_on_end: true } : undefined,
        },
        adsets: [{ preset: audiencePreset(p.audience) }],
      };
      try { sessionStorage.setItem("aib-launch-blueprint", JSON.stringify(bp)); } catch (_) {}
      if (closeModal) closeModal();
      if (location.hash === "#launch") dispatchEvent(new HashChangeEvent("hashchange"));
      else location.hash = "#launch";
    };

    const savePausedDraft = (pl) => {
      ctx.api("/api/desk/meta-ops/draft/build", { method: "POST", body: { ...payload(), confirm_build: true } }).then((built) => {
        const okAll = (built.readback_diff || []).every((r) => r.matches);
        toast(`Saved PAUSED draft ${built.draft_id}`, "ok");
        out.replaceChildren(
          h("div", { class: "mg-item" },
            h("div", { class: "mg-item-top" }, h("strong", null, `Draft ${built.draft_id} saved`), h("span", { class: "mo-chip green" }, okAll ? "PAUSED · Verified" : "Check diff")),
            h("div", { class: "mg-item-sub" }, "Saved safely as a PAUSED draft. Launch it live or attach creatives in Launch Studio.")),
          h("div", { class: "mg-acts" },
            h("button", { type: "button", class: "btn primary sm", onclick: () => openInLaunchStudio(built.plan || pl, true) }, "Launch Live in Studio"),
            h("button", { type: "button", class: "btn line sm", onclick: () => openInLaunchStudio(built.plan || pl, false) }, "Edit Draft in Studio")));
      }).catch((e) => toast(e.message, "err"));
    };

    const renderPlan = () => {
      if (!lastPlan) return;
      const pl = lastPlan;
      const isLive = launchMode === "live";
      const chip = isLive
        ? h("span", { class: "mo-chip accent" }, "Launch LIVE")
        : h("span", { class: "mo-chip green" }, "PAUSED draft");
      const actions = isLive
        ? [
          h("button", { type: "button", class: "btn primary sm", onclick: () => openInLaunchStudio(pl, true) }, "Open & Launch Live in Studio"),
          h("button", { type: "button", class: "btn line sm", onclick: () => savePausedDraft(pl) }, "Save PAUSED Draft"),
        ]
        : [
          h("button", { type: "button", class: "btn primary sm", onclick: () => savePausedDraft(pl) }, "Save PAUSED Draft"),
          h("button", { type: "button", class: "btn line sm", onclick: () => openInLaunchStudio(pl, true) }, "Launch Live in Studio"),
        ];
      out.replaceChildren(
        ...lastWarnings.map((w) => h("div", { class: "mg-item red" }, h("strong", null, w))),
        h("div", { class: "mg-item" },
          h("div", { class: "mg-item-top" }, h("strong", null, pl.campaign_name || "Draft"), chip),
          h("div", { class: "mg-item-sub" }, `${money(pl.daily_budget)}/day (${pl.budget_level || "CBO"}) · ${pl.attribution_setting || "7d_click"} · ${(pl.ads || []).length} ad(s)${pl.end_date ? ` · ends ${pl.end_date}` : ""}`)),
        h("div", { class: "mg-acts" }, ...actions));
    };

    const runPreview = () => {
      clearTimeout(previewTimer);
      out.replaceChildren(h("p", { class: "muted" }, "Checking account SOP rules..."));
      ctx.api("/api/desk/meta-ops/draft/plan", { method: "POST", body: payload() }).then((res) => {
        lastPlan = res.plan || {};
        lastWarnings = res.warnings || [];
        renderPlan();
      }).catch((e) => { out.replaceChildren(h("p", { class: "muted" }, e.message)); });
    };

    const schedulePreview = () => {
      clearTimeout(previewTimer);
      previewTimer = setTimeout(runPreview, 240);
    };
    [offerIn, audIn, budIn, urlIn, labIn].forEach((inp) => inp.addEventListener("input", schedulePreview));
    endIn.addEventListener("change", runPreview);

    const fld = (label, input) => h("label", { class: "mg-fld" }, h("span", null, label), input);
    const btnPaused = h("button", {
      type: "button", class: ["mo-tab", launchMode === "paused" && "on"],
      onclick: () => { launchMode = "paused"; btnPaused.classList.add("on"); btnLive.classList.remove("on"); renderPlan(); },
    }, "PAUSED Draft");
    const btnLive = h("button", {
      type: "button", class: ["mo-tab", launchMode === "live" && "on"],
      onclick: () => { launchMode = "live"; btnLive.classList.add("on"); btnPaused.classList.remove("on"); renderPlan(); },
    }, "Launch Live");
    const modeTabs = h("div", { class: "mo-tabs", role: "group", "aria-label": "Launch status" }, btnPaused, btnLive);
    const previewBtn = h("button", { type: "button", class: "btn line sm", onclick: runPreview }, "Preview Plan");

    closeModal = modal({
      title: "New Campaign",
      body(el) {
        el.append(h("div", { class: "mg-stack" },
          h("div", { class: "mg-grid2" },
            fld("Offer / Concept", offerIn),
            fld("Daily Budget", budIn),
            fld("Audience", audIn),
            fld("End Date (required for promos)", endIn),
            fld("Landing Page URL", urlIn),
            fld("Ad Labels (comma-separated)", labIn)),
          h("div", { class: "mg-bar" },
            h("div", { class: "mg-bar-l" }, modeTabs),
            previewBtn),
          out));
      },
      actions: [{ label: "Close", kind: "text" }],
    });
    runPreview();
  }

  /* ------------------------------------------------ 5. Inline Concept Concentration Strip (Static Ads) */
  function conceptStrip(ctx) {
    const wrap = h("section", { class: "card mg-strip" },
      h("div", { class: "mg-bar" }, h("strong", null, "Active Creative Concepts (28d)"), h("span", { class: "muted" }, "Loading...")));
    ctx.api("/api/desk/meta-ops/concepts?days=28").then((d) => {
      if (!wrap.isConnected) return;
      const list = (d.concepts || []).slice(0, 6);
      const warn = d.concentration_warning
        ? h("span", { class: "mo-chip amber" }, `Top concept = ${d.top_concept_share_pct}% spend`)
        : h("span", { class: "mo-chip green" }, `${d.true_concept_count || 0} concepts`);
      const saveBtn = h("button", {
        type: "button", class: "btn line sm",
        onclick: () => ctx.api("/api/desk/meta-ops/concepts/save", { method: "POST", body: { days: 28 } })
          .then((r) => toast(`Saved ${r.true_concept_count} concepts to Brand Brain`, "ok"))
          .catch((e) => toast(e.message, "err")),
      }, d.saved_map_exists ? "Update Concept Map" : "Save Concept Map");
      const readBtn = h("button", { type: "button", class: "btn line sm", onclick: () => openCreativeRead(ctx) }, "Weekly Creative Read");

      wrap.replaceChildren(
        h("div", { class: "mg-bar" },
          h("div", { class: "mg-bar-l" }, h("strong", null, "Live Concept Spend Share (28d)"), warn),
          h("div", { class: "mg-bar-l" }, readBtn, saveBtn)),
        list.length
          ? h("div", { class: "mg-concepts" }, ...list.map((c) => {
            const cleanLine = String(c.one_line || "").split(/\s*·\s*/).filter((s) => s && s.toLowerCase() !== "none").join(" · ") || c.concept_id || "General";
            return h("div", { class: "mg-c-row" },
              h("div", { class: "mg-c-nm" }, h("strong", null, cleanLine), h("small", { class: "muted" }, `${c.ad_count} ads · ${c.status}`)),
              h("div", { class: "mg-c-bar" }, h("i", { style: `width:${Math.min(100, c.spend_share_pct || 0)}%` })),
              h("span", { class: "num mg-c-val" }, `${c.spend_share_pct}% · ${c.roas}x`));
          }))
          : h("p", { class: "muted" }, "No spending ads grouped in the last 28 days."));
    }).catch(() => { if (wrap.isConnected) wrap.remove(); });
    return wrap;
  }

  /* ------------------------------------------------ 6. Compact Meta Guardrails Card (Settings) */
  function guardrailsPanel(api) {
    const box = h("div", { class: "mg-stack" }, h("p", { class: "muted" }, "Loading Meta guardrails..."));
    api("/api/desk/meta-ops/rules").then((d) => {
      if (!box.isConnected) return;
      const r = d.rules || {};
      const cpaIn = h("input", { class: "field sm", type: "number", value: r.target_cpa != null ? String(r.target_cpa) : "", placeholder: "Auto from break-even" });
      const graceIn = h("input", { class: "field sm", type: "number", value: String(r.new_ad_grace_hours || 72), min: "24", max: "168" });
      const broadCk = h("input", { type: "checkbox", checked: r.broad_only !== false || null });
      const promoCk = h("input", { type: "checkbox", checked: r.promo_requires_end_date !== false || null });
      const advCk = h("input", { type: "checkbox", checked: r.advantage_plus_creative_allowed === true || null });
      const saveBtn = h("button", {
        type: "button", class: "btn primary sm",
        onclick: () => {
          saveBtn.disabled = true;
          api("/api/desk/meta-ops/rules", {
            method: "POST",
            body: {
              ...r,
              target_cpa: cpaIn.value.trim() ? Number(cpaIn.value) : null,
              new_ad_grace_hours: Number(graceIn.value) || 72,
              broad_only: broadCk.checked,
              promo_requires_end_date: promoCk.checked,
              advantage_plus_creative_allowed: advCk.checked,
            },
          }).then(() => toast("Meta guardrails saved.", "ok"))
            .catch((e) => toast(e.message, "err"))
            .finally(() => { saveBtn.disabled = false; });
        },
      }, "Save guardrails");

      box.replaceChildren(
        h("div", { class: "mg-grid2" },
          h("label", { class: "mg-fld" }, h("span", null, "Target CPA (override)"), cpaIn),
          h("label", { class: "mg-fld" }, h("span", null, "New-ad protection (hours)"), graceIn)),
        h("div", { class: "mg-toggles" },
          h("label", { class: "mg-chk" }, broadCk, h("span", null, "Flag interest targeting on cold")),
          h("label", { class: "mg-chk" }, promoCk, h("span", null, "Require end date on promos")),
          h("label", { class: "mg-chk" }, advCk, h("span", null, "Allow Advantage+ creative defaults"))),
        h("div", { class: "mg-bar" },
          h("span", { class: "muted", style: { fontSize: "12px" } }, "Used by the setup check and creative read."),
          saveBtn));
    }).catch((e) => {
      if (box.isConnected) box.replaceChildren(h("p", { class: "muted" }, e.message));
    });
    return box;
  }

  window.MetaGuard = { sweepButton, openSweep, openCreativeRead, openDiagnose, openDraftBuilder, conceptStrip, guardrailsPanel };
})();
