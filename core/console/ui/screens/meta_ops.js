/* 5-Job Meta Ads Operations Hub (#meta-ops)
   Integrates:
     1. Daily Setup Sweep (technical error audit, Couldn't check surfaced first)
     2. Weekly Creative Read (72h shield, 4 buckets max 5 each, max 3 actions, 1-click Stress-Test)
     3. Concept Sorter (Persona · Angle · Offer, honest visual/copy/unsure evidence, spend share)
     4. Diagnose a Drop (Revenue = Sessions x CVR x AOV + Strategist Hypothesis Killer)
     5. Draft Campaign Builder (Learn live SOP -> Plan Table -> PAUSED Draft Gate -> Readback Diff)
     6. House Rules (Part A Evidence Discipline + Part B Per-Brand Rules) */

(function () {
  const { h, fmt, toast } = window.UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2 3 7l9 5 9-5-9-5Z"/><path d="m3 12 9 5 9-5"/><path d="m3 17 9 5 9-5"/></svg>';

  const TABS = [
    { id: "sweep", label: "Setup Sweep", num: "1" },
    { id: "creative-read", label: "Creative Read", num: "2" },
    { id: "concepts", label: "Concept Sorter", num: "3" },
    { id: "diagnose", label: "Diagnose Drop", num: "4" },
    { id: "draft", label: "Draft Builder", num: "5" },
    { id: "rules", label: "House Rules", num: "0" },
  ];

  const HYPOTHESIS_PRESETS = [
    "Broken size curve or out-of-stock hero SKUs hurt conversion rate",
    "Meta CPCs rose due to creative fatigue across top concepts",
    "YoY seasonality or promo calendar rollover drove the drop",
    "Budget cut or market allocation shift reduced paid traffic",
    "Checkout or landing page CVR fell after a recent site change",
  ];

  function moneyVal(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "-";
    return fmt.inr(Number(v));
  }

  function intVal(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "0";
    return fmt.num ? fmt.num(Math.round(Number(v))) : Math.round(Number(v)).toLocaleString();
  }

  function receiptBar(r) {
    if (!r) return h("div");
    return h("div", { class: "mo-receipt" },
      h("span", { class: "mo-ro-pill" }, h("i"), r.read_only === false ? "Draft Saved (PAUSED)" : "Read-Only"),
      h("span", null, "Account: ", h("strong", null, r.account_name || "Workspace")),
      h("span", null, "Currency: ", h("strong", null, `${r.currency || "INR"} · ${r.timezone || "UTC"}`)),
      h("span", null, "Attribution: ", h("strong", null, r.attribution_setting || "7d_click")),
      h("span", null, "Window: ", h("strong", null, r.date_range || "Latest")),
      h("span", null, "Rows: ", h("strong", null, `${r.rows_read ?? 0}/${r.rows_total ?? 0}`)));
  }

  function blindSpotsCard(items) {
    if (!items || !items.length) return null;
    return h("section", { class: "mo-blind" },
      h("div", { class: "mo-card-h" },
        h("span", { class: "mo-card-t" }, h("span", { class: "mo-dot amber" }), `Couldn't check (${items.length}) · read first`),
        h("span", { class: "mo-card-sub" }, "Unchecked items are never reported as fine.")),
      h("div", { class: "mo-blind-list" }, ...items.map((it) =>
        h("div", { class: "mo-blind-row" },
          h("div", null, h("strong", null, it.area || "Scope"), " · ", h("span", { class: "muted" }, it.entity_id || "")),
          h("div", null, it.reason || "")))));
  }

  /* -------------------------------------------------------------- Tab 1: Setup Sweep */
  function renderSweep(box, ctx, liveCheck = false) {
    box.replaceChildren(h("div", { class: "mo-card" }, h("span", { class: "muted" }, liveCheck ? "Running live landing-page & stock sweep..." : "Running technical setup sweep...")));
    const req = liveCheck
      ? ctx.api("/api/desk/meta-ops/sweep", { method: "POST", body: { live_url_check: true, max_live_urls: 12 } })
      : ctx.api("/api/desk/meta-ops/sweep");

    req.then((d) => {
      if (!box.isConnected) return;
      const c = d.counts || {};
      const cov = d.coverage || {};
      const parts = [
        h("section", { class: "mo-hero" },
          h("div", { class: "mo-hero-copy" },
            h("span", { class: "mo-hero-kicker" }, "Job 1 · Technical Setup Audit (Not a Performance Review)"),
            h("h2", { class: "mo-hero-title" }, d.verdict_line || "Setup sweep complete"),
            h("p", { class: "mo-hero-sub" }, `Checked ${cov.campaigns || 0} active campaigns, ${cov.adsets || 0} ad sets, ${cov.ads || 0} ads, and ${cov.landing_pages || 0} landing pages against your House Rules.`)),
          h("div", { class: "mo-hero-acts" },
            h("button", { class: "btn primary", type: "button", onclick: () => renderSweep(box, ctx, true) }, "Run Live URL & Stock Check"),
            h("button", { class: "btn", type: "button", onclick: () => renderSweep(box, ctx, false) }, "Quick Warehouse Sweep"))),
        receiptBar(d.receipt),
        h("div", { class: "mo-kpis" },
          h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Red Flags (Fix Today)"), h("span", { class: "mo-kpi-v" }, String(c.red_flags || 0)), h("span", { class: "mo-kpi-s" }, "OOS, 404s, missing promo end dates")),
          h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Flags (Review)"), h("span", { class: "mo-kpi-v" }, String(c.flags || 0)), h("span", { class: "mo-kpi-s" }, "Exclusions, size curves, Advantage+")),
          h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Minor Cleanup"), h("span", { class: "mo-kpi-v" }, String(c.minor || 0)), h("span", { class: "mo-kpi-s" }, "Placeholders, static UTMs, 0-impr")),
          h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Couldn't Check"), h("span", { class: "mo-kpi-v" }, String(c.could_not_check || 0)), h("span", { class: "mo-kpi-s" }, "Verify manually in Ads Manager"))),
      ];

      const blind = blindSpotsCard(d.could_not_check);
      if (blind) parts.push(blind);

      function findingsSection(title, dotCls, items, sevCls, emptyMsg) {
        return h("section", { class: "mo-card" },
          h("div", { class: "mo-card-h" },
            h("span", { class: "mo-card-t" }, h("span", { class: `mo-dot ${dotCls}` }), `${title} (${items.length})`)),
          items.length
            ? h("div", { class: "mo-findings" }, ...items.map((f) =>
              h("div", { class: `mo-find ${sevCls}` },
                h("div", { class: "mo-find-top" },
                  h("span", { class: "mo-find-title" }, f.issue),
                  h("div", { class: "mo-hero-acts" },
                    f.meta_default ? h("span", { class: "mo-chip amber" }, "Meta recommends") : null,
                    h("span", { class: "mo-chip" }, `${f.section} · ${f.entity_type}`))),
                h("div", { class: "mo-find-meta" }, h("strong", null, f.entity_name), f.entity_id ? ` (ID: ${f.entity_id})` : "", " · ", f.evidence),
                h("div", { class: "mo-find-fix" }, "Fix: ", f.fix))))
            : h("p", { class: "muted" }, emptyMsg));
      }

      parts.push(findingsSection("Red Flags · Fix Today", "red", d.red_flags || [], "sev-red", "Zero red flags detected in checked entities."));
      parts.push(findingsSection("Flags · Review This Week", "amber", d.flags || [], "", "Zero setup flags detected."));
      if ((d.minor || []).length) {
        parts.push(h("details", { class: "mo-details" },
          h("summary", null, `Minor Cleanup (${d.minor.length})`),
          h("div", { class: "mo-findings" }, ...d.minor.map((f) =>
            h("div", { class: "mo-find" },
              h("div", { class: "mo-find-top" }, h("span", { class: "mo-find-title" }, f.issue), h("span", { class: "mo-chip" }, f.section)),
              h("div", { class: "mo-find-meta" }, `${f.entity_name} · ${f.evidence}`),
              h("div", { class: "mo-find-fix" }, `Fix: ${f.fix}`))))));
      }
      box.replaceChildren(...parts);
    }).catch((err) => {
      if (!box.isConnected) return;
      box.replaceChildren(h("div", { class: "mo-card" }, h("p", { class: "muted" }, `Setup sweep failed: ${err.message}`)));
    });
  }

  /* -------------------------------------------------------------- Tab 2: Weekly Creative Read */
  function renderCreativeRead(box, ctx, scope = "all", stressData = null, targetCpa = null) {
    box.replaceChildren(h("div", { class: "mo-card" }, h("span", { class: "muted" }, "Calculating 7d / 14d / prior-28d creative buckets with 72-hour protection...")));
    const qs = `scope=${encodeURIComponent(scope)}${targetCpa ? `&target_cpa=${encodeURIComponent(targetCpa)}` : ""}`;
    ctx.api(`/api/desk/meta-ops/creative-read?${qs}`).then((d) => {
      if (!box.isConnected) return;
      const b = d.buckets || {};
      const tot = d.totals || {};
      const scopeSel = h("select", {
        "aria-label": "Creative scope",
        style: "padding:7px 10px;border:1px solid var(--line-2);border-radius:var(--r-md);background:var(--panel-2);",
        onchange: (e) => renderCreativeRead(box, ctx, e.target.value, null, targetCpa),
      },
      h("option", { value: "all" }, "All active ads"),
      h("option", { value: "prospecting" }, "Prospecting only"));
      scopeSel.value = scope;

      const cpaIn = h("input", {
        type: "number",
        class: "mo-cpa-in",
        "aria-label": "Override Target CPA",
        placeholder: d.target_cpa ? `Target CPA (${Math.round(d.target_cpa)})` : "Target CPA",
        value: targetCpa ? String(targetCpa) : "",
        onchange: () => {
          const v = Number(cpaIn.value);
          renderCreativeRead(box, ctx, scope, null, Number.isFinite(v) && v > 0 ? v : null);
        },
      });

      const parts = [
        h("section", { class: "mo-hero" },
          h("div", { class: "mo-hero-copy" },
            h("span", { class: "mo-hero-kicker" }, `Job 2 · Weekly Creative Read · ${d.grace_hours || 72}h New-Ad Shield Active`),
            h("h2", { class: "mo-hero-title" }, `Target CPA: ${moneyVal(d.target_cpa)} · ${(d.top_actions || []).length} Priority Action(s) This Week`),
            h("p", { class: "mo-hero-sub" }, `Target source: ${d.target_cpa_source}. Ads live under ${d.grace_hours || 72} hours are locked out of "Not Working" to stop premature kills.`)),
          h("div", { class: "mo-hero-acts" },
            h("button", {
              class: "btn primary",
              type: "button",
              onclick: () => {
                toast("Stress-testing verdicts for attribution lag...");
                ctx.api("/api/desk/meta-ops/creative-read/stress-test", { method: "POST", body: { scope, target_cpa: targetCpa } })
                  .then((st) => renderCreativeRead(box, ctx, scope, st, targetCpa))
                  .catch((e) => toast(e.message, "err"));
              },
            }, "Stress-Test Verdicts"),
            cpaIn,
            scopeSel)),
        receiptBar(d.receipt),
      ];

      const blind = blindSpotsCard(d.could_not_check);
      if (blind) parts.push(blind);

      if (stressData) {
        parts.push(h("section", { class: "mo-card" },
          h("div", { class: "mo-card-h" },
            h("span", { class: "mo-card-t" }, h("span", { class: "mo-dot amber" }), "Stress-Test Results"),
            h("span", { class: "mo-chip amber" }, `${stressData.flipped || 0} flipped · ${stressData.survived || 0} survived`)),
          h("p", { class: "mo-card-sub" }, stressData.summary || ""),
          (stressData.results || []).length
            ? h("div", { class: "mo-tbl-wrap" },
              h("table", { class: "mo-tbl" },
                h("thead", null, h("tr", null,
                  h("th", null, "Ad"), h("th", null, "Launch / Age"), h("th", { class: "n" }, "Conv."),
                  h("th", { class: "n" }, "Last 48h Spend"), h("th", null, "Verdict"), h("th", null, "Stress-Test Reason"))),
                h("tbody", null, ...stressData.results.map((r) => h("tr", null,
                  h("td", null, h("strong", null, r.ad_name)),
                  h("td", null, `${r.launch_date || "-"} (${r.hours_live}h)`),
                  h("td", { class: "n" }, String(r.conversions ?? 0)),
                  h("td", { class: "n" }, `${r.recent_48h_spend_pct ?? 0}%`),
                  h("td", null, h("span", { class: `mo-chip ${r.flipped ? "amber" : "green"}` }, r.flipped ? `${r.original_verdict} -> ${r.final_verdict}` : `${r.final_verdict} (survived)`)),
                  h("td", null, r.reason))))))
            : h("p", { class: "muted" }, "No 'Not working' or 'Fading' ads to stress-test.")));
      }

      if ((d.top_actions || []).length) {
        parts.push(h("section", { class: "mo-actions-3" }, ...d.top_actions.map((a) =>
          h("div", { class: "mo-act-card" },
            h("span", { class: "mo-act-num" }, `ACTION #${a.priority} THIS WEEK`),
            h("div", { class: "mo-act-title" }, a.title),
            h("div", { class: "mo-act-impact" }, a.impact)))));
      }

      parts.push(h("div", { class: "mo-kpis" },
        h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Carrying"), h("span", { class: "mo-kpi-v" }, String(tot.carrying || 0)), h("span", { class: "mo-kpi-s" }, "Below target CPA at scale")),
        h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Fading"), h("span", { class: "mo-kpi-v" }, String(tot.fading || 0)), h("span", { class: "mo-kpi-s" }, "Share falling or CPA creeping")),
        h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Not Working (>72h)"), h("span", { class: "mo-kpi-v" }, String(tot.not_working || 0)), h("span", { class: "mo-kpi-s" }, "Spent >= 2x target CPA")),
        h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "72h Protected"), h("span", { class: "mo-kpi-v" }, String(tot.too_new || 0)), h("span", { class: "mo-kpi-s" }, "Too new to judge"))));

      function bucketCard(title, dot, list, renderRow, emptyText) {
        return h("section", { class: "mo-card" },
          h("div", { class: "mo-card-h" },
            h("span", { class: "mo-card-t" }, h("span", { class: `mo-dot ${dot}` }), `${title} (${list.length} shown)`)),
          list.length ? h("div", { class: "mo-findings" }, ...list.map(renderRow)) : h("p", { class: "muted" }, emptyText));
      }

      parts.push(h("div", { class: "mo-grid-2" },
        bucketCard("1. Carrying the Account", "green", b.carrying || [], (a) =>
          h("div", { class: "mo-find" },
            h("div", { class: "mo-find-top" }, h("span", { class: "mo-find-title" }, a.ad_name), h("span", { class: "mo-chip green" }, `${a.spend_share_pct}% spend`)),
            h("div", { class: "mo-find-meta" }, `7d Spend ${moneyVal(a.spend_7d)} · ${a.conversions_7d} conv · CPA ${moneyVal(a.cpa_7d)}`)),
        "No ads met the carrying threshold in this window."),
        bucketCard("2. Fading Winners", "amber", b.fading || [], (a) =>
          h("div", { class: "mo-find" },
            h("div", { class: "mo-find-top" },
              h("span", { class: "mo-find-title" }, a.ad_name),
              h("span", { class: `mo-chip ${a.still_below_target ? "green" : "amber"}` }, a.still_below_target ? "Still below target" : "Above target")),
            h("div", { class: "mo-find-meta" }, a.signal),
            h("div", { class: "mo-find-fix" }, a.recommendation)),
        "No fading winners detected."),
        bucketCard("3. Not Working (>= 72h & >= 2x CPA)", "red", b.not_working || [], (a) =>
          h("div", { class: "mo-find sev-red" },
            h("div", { class: "mo-find-top" },
              h("span", { class: "mo-find-title" }, a.ad_name),
              h("span", { class: "mo-chip red" }, `${String(a.verdict || "kill").replace("_", " ")} · ${a.verdict_conversions} conv`)),
            h("div", { class: "mo-find-meta" }, `Live ${a.hours_live}h · 14d Spend ${moneyVal(a.spend_14d)} · ${a.reason}`)),
        "Zero ads qualified as Not Working after 72h protection."),
        h("section", { class: "mo-card" },
          h("div", { class: "mo-card-h" },
            h("span", { class: "mo-card-t" }, h("span", { class: "mo-dot slate" }), `4. Protected New Tests (${(b.too_new || []).length}) & Gaps (${(b.gaps || []).length})`)),
          h("div", { class: "mo-findings" },
            ...(b.too_new || []).map((a) => h("div", { class: "mo-find" },
              h("div", { class: "mo-find-top" },
                h("span", { class: "mo-find-title" }, a.ad_name),
                h("span", { class: "mo-chip green" }, `72h Shield · ${a.hours_live}h live`)),
              h("div", { class: "mo-find-meta" }, `First spend ${a.first_spend_date || "-"} · 7d Spend ${moneyVal(a.spend_7d)} · Locked out of Not Working`))),
            ...(b.gaps || []).map((g) => h("div", { class: "mo-find" },
              h("div", { class: "mo-find-title" }, g.gap),
              h("div", { class: "mo-find-meta" }, `${g.evidence} (${g.basis})`))),
            ...(!(b.too_new || []).length && !(b.gaps || []).length ? [h("p", { class: "muted" }, "No protected new tests or creative gaps flagged.")] : [])))));

      if ((d.table || []).length) {
        parts.push(h("details", { class: "mo-details" },
          h("summary", null, `Full Ad Evidence Table (${d.table.length} ads) · Video metric: ${d.video_metric_label}`),
          h("div", { class: "mo-tbl-wrap" },
            h("table", { class: "mo-tbl" },
              h("thead", null, h("tr", null,
                h("th", null, "Ad"), h("th", null, "Bucket"), h("th", null, "First Spend"),
                h("th", { class: "n" }, "7d Spend"), h("th", { class: "n" }, "Share"),
                h("th", { class: "n" }, "Conv."), h("th", { class: "n" }, "7d CPA"),
                h("th", { class: "n" }, "Thumb-Stop"), h("th", { class: "n" }, "CTR"))),
              h("tbody", null, ...d.table.map((r) => h("tr", null,
                h("td", null, h("strong", null, r.ad_name)),
                h("td", null, h("span", { class: "mo-chip" }, r.bucket)),
                h("td", null, r.first_spend_date || "-"),
                h("td", { class: "n" }, moneyVal(r.spend_7d)),
                h("td", { class: "n" }, `${r.spend_share_pct}%`),
                h("td", { class: "n" }, String(r.conversions_7d)),
                h("td", { class: "n" }, moneyVal(r.cpa_7d)),
                h("td", { class: "n" }, r.thumb_stop_pct !== null ? `${r.thumb_stop_pct}%` : "Not available"),
                h("td", { class: "n" }, r.outbound_ctr_pct !== null ? `${r.outbound_ctr_pct}%` : "Not available"))))))));
      }
      box.replaceChildren(...parts);
    }).catch((err) => {
      if (!box.isConnected) return;
      box.replaceChildren(h("div", { class: "mo-card" }, h("p", { class: "muted" }, `Creative read failed: ${err.message}`)));
    });
  }

  /* -------------------------------------------------------------- Tab 3: Concept Sorter */
  function renderConcepts(box, ctx, days = 28) {
    box.replaceChildren(h("div", { class: "mo-card" }, h("span", { class: "muted" }, "Grouping ads into Persona · Angle · Offer concepts...")));
    ctx.api(`/api/desk/meta-ops/concepts?days=${days}`).then((d) => {
      if (!box.isConnected) return;
      const daySel = h("select", {
        "aria-label": "Concept window",
        style: "padding:7px 10px;border:1px solid var(--line-2);border-radius:var(--r-md);background:var(--panel-2);",
        onchange: (e) => renderConcepts(box, ctx, Number(e.target.value)),
      }, ...[28, 90, 180, 365].map((n) => h("option", { value: String(n) }, `Last ${n} days`)));
      daySel.value = String(days);

      function openAdaptationModal() {
        const adaptOut = h("div", { class: "mo-findings" });
        const prodInp = h("input", { type: "text", placeholder: "Your product / offer (e.g. Daily wear solitaire studs)" });
        const custInp = h("input", { type: "text", placeholder: "Target buyer (e.g. Working women 25-40)" });
        const refInp = h("input", { type: "text", placeholder: "1-3 outside-category ad library brands (comma-separated)" });
        window.UI.modal({
          title: "Cross-Category Adaptation Brief",
          body(el) {
            el.append(
              h("div", { class: "mo-form" },
                h("p", { class: "mo-card-sub" }, "Adaptation only: AI translates external formats into your category. Net-new breakout formats still come from your creative strategist."),
                h("div", { class: "mo-fields" },
                  h("div", { class: "mo-field" }, h("label", null, "Product & Offer"), prodInp),
                  h("div", { class: "mo-field" }, h("label", null, "Target Customer"), custInp)),
                h("div", { class: "mo-field" }, h("label", null, "Outside-Category Reference Brands"), refInp),
                h("div", null,
                  h("button", {
                    class: "btn primary",
                    type: "button",
                    onclick: () => {
                      ctx.api("/api/desk/meta-ops/adapt", {
                        method: "POST",
                        body: {
                          product: prodInp.value,
                          customer: custInp.value,
                          references: refInp.value.split(",").map((s) => s.trim()).filter(Boolean),
                        },
                      }).then((res) => {
                        adaptOut.replaceChildren(
                          receiptBar(res.receipt),
                          ...(res.slots || []).map((s) => h("div", { class: "mo-find" },
                            h("div", { class: "mo-find-top" }, h("span", { class: "mo-find-title" }, `${s.slot}. ${s.one_line_concept}`), h("span", { class: "mo-chip" }, `From: ${s.source_reference}`)),
                            h("div", { class: "mo-find-meta" }, s.execution_cue))));
                      }).catch((e) => toast(e.message, "err"));
                    },
                  }, "Generate 5 Adaptation Slots")),
                adaptOut));
          },
        });
      }

      const parts = [
        h("section", { class: "mo-hero" },
          h("div", { class: "mo-hero-copy" },
            h("span", { class: "mo-hero-kicker" }, "Job 3 · Concept Sorter (Ideas Running, Not Just Ad Count)"),
            h("h2", { class: "mo-hero-title" }, `${d.true_concept_count || 0} True Concepts across ${d.total_ads_sorted || 0} Spending Ads`),
            h("p", { class: "mo-hero-sub" }, d.concentration_warning
              ? `Concentration alert: ${d.top_concept_share_pct}% of last-${days}d spend sits in your #1 concept.`
              : "A concept is Persona + Angle + Offer in one line. Hooks, creators, and edits are variants.")),
          h("div", { class: "mo-hero-acts" },
            h("button", {
              class: "btn primary",
              type: "button",
              onclick: () => {
                ctx.api("/api/desk/meta-ops/concepts/save", { method: "POST", body: { days } })
                  .then((r) => { toast(`Saved concept map (${r.true_concept_count} concepts) to Brand Context`, "ok"); renderConcepts(box, ctx, days); })
                  .catch((e) => toast(e.message, "err"));
              },
            }, d.saved_map_exists ? "Update Saved Concept Map" : "Save Concept Map"),
            h("button", { class: "btn", type: "button", onclick: openAdaptationModal }, "Adaptation Brief"),
            daySel)),
        receiptBar(d.receipt),
        h("div", { class: "mo-kpis" },
          h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "True Concepts"), h("span", { class: "mo-kpi-v" }, String(d.true_concept_count || 0)), h("span", { class: "mo-kpi-s" }, d.saved_map_exists ? "Saved to Brand Context" : "Not saved to context yet")),
          h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Top Concept Share"), h("span", { class: "mo-kpi-v" }, `${d.top_concept_share_pct || 0}%`), h("span", { class: "mo-kpi-s" }, d.concentration_warning ? "High dependency risk" : "Balanced spread")),
          h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Unsure Ads"), h("span", { class: "mo-kpi-v" }, String((d.unsure_ads || []).length)), h("span", { class: "mo-kpi-s" }, "Watch creative before tagging")),
          h("div", { class: "mo-kpi" }, h("span", { class: "mo-kpi-l" }, "Missing Angles"), h("span", { class: "mo-kpi-v" }, String((d.missing_angles || []).length)), h("span", { class: "mo-kpi-s" }, (d.missing_angles || []).slice(0, 2).join(", ") || "All covered"))),
      ];

      const blind = blindSpotsCard(d.could_not_check);
      if (blind) parts.push(blind);

      parts.push(h("section", { class: "mo-card" },
        h("div", { class: "mo-card-h" },
          h("span", { class: "mo-card-t" }, "Concept Spend Share & Momentum"),
          h("span", { class: "mo-card-sub" }, "Evidence badge honestly marks Visual Tags vs Copy & Name Only vs Unsure.")),
        (d.concepts || []).length
          ? h("div", { class: "mo-tbl-wrap" },
            h("table", { class: "mo-tbl" },
              h("thead", null, h("tr", null,
                h("th", null, "Concept (Persona · Angle · Offer)"),
                h("th", { class: "n" }, "Ads"),
                h("th", null, "Spend Share"),
                h("th", null, "Monthly Trend"),
                h("th", { class: "n" }, "ROAS"),
                h("th", null, "Status"),
                h("th", null, "Evidence"))),
              h("tbody", null, ...d.concepts.map((c) => {
                const stCls = c.status === "rising" ? "green" : (c.status === "fatigued" || c.status === "declining" ? "amber" : "");
                const evLabel = c.evidence_mode === "visual_tags" ? "Visual Tags" : (c.evidence_mode === "unsure" ? "Unsure (Watch)" : "Copy & Name Only");
                const ser = Array.isArray(c.series) ? c.series : [];
                const maxShare = Math.max(10, ...ser.map((pt) => Number(pt.share_pct) || 0));
                const spark = ser.length
                  ? h("div", { class: "mo-spark", title: ser.map((pt) => `${pt.period}: ${pt.share_pct}%`).join(" · ") },
                    ...ser.map((pt) => h("i", { style: `height:${Math.max(15, Math.round(((Number(pt.share_pct) || 0) / maxShare) * 100))}%` })))
                  : h("span", { class: "muted" }, "-");
                return h("tr", null,
                  h("td", null,
                    h("strong", null, `${c.concept_id} · ${c.one_line}`),
                    h("div", { class: "mo-find-meta" }, `Peak: ${c.peak_period || "-"} · Fresh ads (14d): ${c.fresh_creative_14d}`)),
                  h("td", { class: "n" }, String(c.ad_count)),
                  h("td", { class: "mo-bar-cell" },
                    h("strong", null, `${c.spend_share_pct}%`),
                    h("span", { class: "muted" }, ` (${moneyVal(c.spend)})`),
                    h("div", { class: "mo-bar-bg" }, h("div", { class: "mo-bar-fill", style: `width:${Math.min(100, c.spend_share_pct)}%` }))),
                  h("td", null, spark),
                  h("td", { class: "n" }, `${c.roas}x`),
                  h("td", null, h("span", { class: `mo-chip ${stCls}` }, c.status)),
                  h("td", null, h("span", { class: `mo-chip ${c.evidence_mode === "unsure" ? "amber" : ""}` }, evLabel)));
              }))))
          : h("p", { class: "muted" }, "No spending ads found in this window.")));

      if ((d.unsure_ads || []).length) {
        parts.push(h("details", { class: "mo-details" },
          h("summary", null, `Unsure Ads Requiring Creative Watch (${d.unsure_ads.length})`),
          h("div", { class: "mo-findings" }, ...d.unsure_ads.map((u) => h("div", { class: "mo-find" },
            h("div", { class: "mo-find-top" }, h("span", { class: "mo-find-title" }, u.ad_name), h("span", { class: "mo-chip amber" }, moneyVal(u.spend))),
            h("div", { class: "mo-find-meta" }, u.reason || "No clear concept signal in copy or tags; watch creative manually."))))));
      }

      box.replaceChildren(...parts);
    }).catch((err) => {
      if (!box.isConnected) return;
      box.replaceChildren(h("div", { class: "mo-card" }, h("p", { class: "muted" }, `Concept sort failed: ${err.message}`)));
    });
  }

  /* -------------------------------------------------------------- Tab 4: Diagnose Drop */
  function renderDiagnose(box, ctx, opts = { mode: "guided", days: 7, hypotheses: [] }) {
    box.replaceChildren(h("div", { class: "mo-card" }, h("span", { class: "muted" }, "Decomposing Revenue = Sessions x CVR x AOV...")));
    const req = opts.mode === "hypotheses" && (opts.hypotheses || []).length
      ? ctx.api("/api/desk/meta-ops/diagnose", { method: "POST", body: opts })
      : ctx.api(`/api/desk/meta-ops/diagnose?days=${opts.days || 7}`);

    req.then((d) => {
      if (!box.isConnected) return;
      const cur = d.current || {};
      const dl = d.deltas || {};
      const fmtDelta = (v) => (v === null || v === undefined ? "-" : `${v > 0 ? "+" : ""}${v}%`);
      const dCls = (v) => (v === null || v === undefined ? "" : (v >= 0 ? "up" : "down"));

      const hypTextarea = h("textarea", { placeholder: "Enter up to 5 hypotheses (one per line, in priority order)..." });
      hypTextarea.value = (opts.hypotheses || []).join("\n");

      const winSel = h("select", {
        "aria-label": "Diagnosis window",
        style: "padding:7px 10px;border:1px solid var(--line-2);border-radius:var(--r-md);background:var(--panel-2);",
        onchange: (e) => renderDiagnose(box, ctx, { ...opts, days: Number(e.target.value) }),
      }, ...[7, 14, 28].map((n) => h("option", { value: String(n) }, `${n}d vs prior ${n}d`)));
      winSel.value = String(opts.days || 7);

      const parts = [
        h("section", { class: "mo-hero" },
          h("div", { class: "mo-hero-copy" },
            h("span", { class: "mo-hero-kicker" }, "Job 4 · Hypothesis-Driven Drop Diagnosis (You Think, OS Pulls & Kills Hypotheses)"),
            h("h2", { class: "mo-hero-title" }, d.primary_cause || "Revenue decomposition ready"),
            h("p", { class: "mo-hero-sub" }, `Current ${d.windows?.current || ""} vs Prior ${d.windows?.prior || ""}${d.windows?.yoy ? ` · YoY ${fmtDelta(dl.yoy_revenue_pct)}` : ""}. Sessions source: ${d.sessions_label}.`)),
          h("div", { class: "mo-hero-acts" }, winSel)),
        receiptBar(d.receipt),
      ];

      const blind = blindSpotsCard(d.could_not_check);
      if (blind) parts.push(blind);

      parts.push(
        h("section", { class: "mo-eq" },
          h("div", { class: "mo-eq-box" },
            h("span", { class: "mo-kpi-l" }, "Revenue"),
            h("span", { class: "mo-kpi-v" }, moneyVal(cur.revenue)),
            h("span", { class: `mo-eq-delta ${dCls(dl.revenue_pct)}` }, `${fmtDelta(dl.revenue_pct)} vs prior`)),
          h("span", { class: "mo-eq-op" }, "="),
          h("div", { class: `mo-eq-box ${d.dominant_lever === "sessions" ? "dom" : ""}` },
            h("span", { class: "mo-kpi-l" }, "Sessions"),
            h("span", { class: "mo-kpi-v" }, intVal(cur.sessions || 0)),
            h("span", { class: `mo-eq-delta ${dCls(dl.sessions_pct)}` }, `${fmtDelta(dl.sessions_pct)}${d.dominant_lever === "sessions" ? " · Dominant" : ""}`)),
          h("span", { class: "mo-eq-op" }, "×"),
          h("div", { class: `mo-eq-box ${d.dominant_lever === "cvr" ? "dom" : ""}` },
            h("span", { class: "mo-kpi-l" }, "Conversion Rate"),
            h("span", { class: "mo-kpi-v" }, `${cur.cvr_pct ?? 0}%`),
            h("span", { class: `mo-eq-delta ${dCls(dl.cvr_pct)}` }, `${fmtDelta(dl.cvr_pct)}${d.dominant_lever === "cvr" ? " · Dominant" : ""}`)),
          h("span", { class: "mo-eq-op" }, "×"),
          h("div", { class: `mo-eq-box ${d.dominant_lever === "aov" ? "dom" : ""}` },
            h("span", { class: "mo-kpi-l" }, "Average Order Value"),
            h("span", { class: "mo-kpi-v" }, moneyVal(cur.aov)),
            h("span", { class: `mo-eq-delta ${dCls(dl.aov_pct)}` }, `${fmtDelta(dl.aov_pct)}${d.dominant_lever === "aov" ? " · Dominant" : ""}`))),
      );

      if ((d.drilldown || []).length) {
        parts.push(h("section", { class: "mo-card" },
          h("div", { class: "mo-card-h" },
            h("span", { class: "mo-card-t" }, `1-Level Drilldown (${String(d.dominant_lever || "").toUpperCase()})`),
            h("span", { class: "mo-card-sub" }, "First diagnostic layer under the dominant mathematical mover.")),
          h("div", { class: "mo-findings" }, ...d.drilldown.map((dr) => h("div", { class: "mo-find" },
            h("div", { class: "mo-find-top" }, h("span", { class: "mo-find-title" }, dr.metric || dr.label || "Signal"), h("span", { class: "mo-chip" }, dr.delta != null ? fmtDelta(dr.delta) : String(dr.value ?? "-"))),
            dr.detail ? h("div", { class: "mo-find-meta" }, dr.detail) : null)))));
      }

      parts.push(
        h("section", { class: "mo-card" },
          h("div", { class: "mo-card-h" },
            h("span", { class: "mo-card-t" }, "Path 2 · Strategist Hypothesis Killer"),
            h("span", { class: "mo-card-sub" }, "Click presets or type up to 5 hypotheses in priority order. The OS pulls data to try to kill each one.")),
          h("div", { class: "mo-presets" }, ...HYPOTHESIS_PRESETS.map((txt) =>
            h("button", {
              class: "mo-preset",
              type: "button",
              onclick: () => {
                const lines = hypTextarea.value.split("\n").map((s) => s.trim()).filter(Boolean);
                if (!lines.includes(txt) && lines.length < 5) {
                  lines.push(txt);
                  hypTextarea.value = lines.join("\n");
                }
              },
            }, `+ ${txt.slice(0, 48)}${txt.length > 48 ? "..." : ""}`))),
          h("div", { class: "mo-field" }, hypTextarea),
          h("div", { class: "mo-hero-acts" },
            h("button", {
              class: "btn primary",
              type: "button",
              onclick: () => {
                const hyps = hypTextarea.value.split("\n").map((s) => s.trim()).filter(Boolean);
                if (!hyps.length) { toast("Add at least 1 hypothesis first", "warn"); return; }
                renderDiagnose(box, ctx, { mode: "hypotheses", days: opts.days || 7, hypotheses: hyps });
              },
            }, "Test & Kill Hypotheses")),
          (d.unlisted_signals || []).length
            ? h("div", { class: "mo-findings" }, ...d.unlisted_signals.map((sig) => h("div", { class: "mo-find sev-red" },
              h("div", { class: "mo-find-top" }, h("span", { class: "mo-find-title" }, "Unlisted Signal Found in Data"), h("span", { class: "mo-chip amber" }, "Check this too")),
              h("div", { class: "mo-find-meta" }, sig))))
            : null,
          (d.hypothesis_results || []).length
            ? h("div", { class: "mo-tbl-wrap" },
              h("table", { class: "mo-tbl" },
                h("thead", null, h("tr", null,
                  h("th", null, "#"), h("th", null, "Hypothesis"), h("th", null, "Verdict"),
                  h("th", null, "Evidence For"), h("th", null, "Counter-Evidence / Gap"))),
                h("tbody", null, ...d.hypothesis_results.map((item) => h("tr", null,
                  h("td", null, String(item.rank)),
                  h("td", null, h("strong", null, item.hypothesis), h("div", { class: "mo-find-meta" }, item.data_pulled)),
                  h("td", null, h("span", { class: `mo-chip ${item.status === "survived" ? "red" : (item.status === "killed" ? "green" : "amber")}` }, `${item.status.toUpperCase()} · ${item.confidence}`)),
                  h("td", null, item.evidence_for),
                  h("td", null, item.evidence_against))))))
            : null),

        h("div", { class: "mo-grid-2" },
          h("section", { class: "mo-card" },
            h("div", { class: "mo-card-h" }, h("span", { class: "mo-card-t" }, "Competing Explanations (Media + Non-Media)")),
            h("div", { class: "mo-findings" }, ...(d.competing_explanations || []).map((c) =>
              h("div", { class: "mo-find" },
                h("div", { class: "mo-find-top" },
                  h("span", { class: "mo-find-title" }, c.explanation),
                  h("span", { class: `mo-chip ${c.status === "survived" ? "red" : (c.status === "killed" ? "green" : "amber")}` }, `${c.status.toUpperCase()} · ${c.confidence}`)),
                h("div", { class: "mo-find-meta" }, `For: ${c.evidence_for}`),
                h("div", { class: "mo-find-meta" }, `Check: ${c.evidence_against}`))))),
          h("section", { class: "mo-card" },
            h("div", { class: "mo-card-h" }, h("span", { class: "mo-card-t" }, "Questions Only You Can Answer")),
            h("div", { class: "mo-findings" }, ...(d.questions_for_operator || []).map((q, i) =>
              h("div", { class: "mo-find" }, h("div", { class: "mo-find-title" }, `${i + 1}. ${q}`)))))),
      );
      box.replaceChildren(...parts);
    }).catch((err) => {
      if (!box.isConnected) return;
      box.replaceChildren(h("div", { class: "mo-card" }, h("p", { class: "muted" }, `Diagnosis failed: ${err.message}`)));
    });
  }

  /* -------------------------------------------------------------- Tab 5: Draft Builder */
  function renderDraft(box, ctx) {
    box.replaceChildren(h("div", { class: "mo-card" }, h("span", { class: "muted" }, "Loading account SOP build rules...")));
    Promise.all([
      ctx.api("/api/desk/meta-ops/draft/rules"),
      ctx.api("/api/desk/meta-ops/rules").catch(() => null),
    ]).then(([d, hrData]) => {
      if (!box.isConnected) return;
      const sop = d.rules || {};
      const hr = (hrData && hrData.rules) || {};
      const defaultMkt = (hr.markets_destinations && hr.markets_destinations[0] && hr.markets_destinations[0].market) || "IN";
      const planHolder = h("div", { class: "mo-wrap" });
      const draftsHolder = h("div");

      function renderDraftsList(list) {
        if (!list || !list.length) { draftsHolder.replaceChildren(); return; }
        draftsHolder.replaceChildren(
          h("section", { class: "mo-card" },
            h("div", { class: "mo-card-h" }, h("span", { class: "mo-card-t" }, `Recent PAUSED Drafts (${list.length})`)),
            h("div", { class: "mo-tbl-wrap" },
              h("table", { class: "mo-tbl" },
                h("thead", null, h("tr", null, h("th", null, "Draft ID"), h("th", null, "Campaign Name"), h("th", { class: "n" }, "Ads"), h("th", { class: "n" }, "Budget"), h("th", null, "Status"))),
                h("tbody", null, ...list.map((sd) => h("tr", null,
                  h("td", null, h("strong", null, sd.draft_id)),
                  h("td", null, sd.campaign_name),
                  h("td", { class: "n" }, String(sd.ad_count || 1)),
                  h("td", { class: "n" }, moneyVal(sd.daily_budget)),
                  h("td", null, h("span", { class: "mo-chip green" }, sd.status || "PAUSED")))))))));
      }
      renderDraftsList(d.saved_drafts || []);

      const marketInp = h("input", { type: "text", value: defaultMkt });
      const objSel = h("select", null,
        h("option", { value: "OUTCOME_SALES" }, "Sales (OUTCOME_SALES)"),
        h("option", { value: "OUTCOME_TRAFFIC" }, "Traffic (OUTCOME_TRAFFIC)"),
        h("option", { value: "OUTCOME_LEADS" }, "Leads (OUTCOME_LEADS)"));
      const offerInp = h("input", { type: "text", value: "HeroCollection", placeholder: "Product or offer name" });
      const audInp = h("input", { type: "text", value: "Broad", placeholder: "Broad, Lookalike, or Retargeting" });
      const budgetInp = h("input", { type: "number", value: "3000", min: "100" });
      const endInp = h("input", { type: "date" });
      const urlInp = h("input", { type: "text", placeholder: "https://yourstore.com/products/hero" });
      const labelsInp = h("input", { type: "text", value: "Concept01_HookA", placeholder: "Comma-separated ad labels (e.g. HookA, HookB, HookC)" });
      const headInp = h("input", { type: "text", placeholder: "Clear benefit headline" });
      const copyInp = h("textarea", { placeholder: "Primary ad copy matching the landing page..." });

      function getFormPayload() {
        const labels = labelsInp.value.split(",").map((s) => s.trim()).filter(Boolean);
        return {
          market: marketInp.value.trim() || defaultMkt,
          objective: objSel.value,
          offer: offerInp.value.trim() || "HeroOffer",
          audience: audInp.value.trim() || "Broad",
          daily_budget: Number(budgetInp.value) || 3000,
          end_date: endInp.value || null,
          ads: (labels.length ? labels : ["Concept01_HookA"]).map((label) => ({
            label,
            landing_url: urlInp.value.trim(),
            headline: headInp.value.trim(),
            primary_text: copyInp.value.trim(),
          })),
        };
      }

      function showPlan(planRes) {
        const pl = planRes.plan || {};
        planHolder.replaceChildren(
          h("section", { class: "mo-card" },
            h("div", { class: "mo-card-h" },
              h("span", { class: "mo-card-t" }, h("span", { class: "mo-dot amber" }), "Pre-Build Plan Table (Nothing Built Yet)"),
              h("span", { class: "mo-chip green" }, "Always PAUSED Draft")),
            ...(planRes.warnings || []).map((w) => h("div", { class: "mo-find sev-red" }, h("div", { class: "mo-find-title" }, w))),
            h("div", { class: "mo-tbl-wrap" },
              h("table", { class: "mo-tbl" },
                h("tbody", null, ...[
                  ["Campaign Name", pl.campaign_name],
                  ["Status", "PAUSED (draft only, never publishes live)"],
                  ["Budget & Level", `${moneyVal(pl.daily_budget)}/day (${pl.budget_level})`],
                  ["Attribution", pl.attribution_setting],
                  ["Ad Set & Exclusions", `${pl.adset_name} · ${pl.exclusions}`],
                  ["Placements", pl.placements],
                  ["End Date", pl.end_date || "None (required if promo)"],
                ].map(([k, v]) => h("tr", null, h("td", null, h("strong", null, k)), h("td", null, String(v || "-"))))))),
            (pl.ads || []).length
              ? h("div", { class: "mo-tbl-wrap" },
                h("table", { class: "mo-tbl" },
                  h("thead", null, h("tr", null, h("th", null, "Planned Ad Name"), h("th", null, "Landing URL"), h("th", null, "Headline"), h("th", null, "UTMs & Status"))),
                  h("tbody", null, ...pl.ads.map((a) => h("tr", null,
                    h("td", null, h("strong", null, a.ad_name)),
                    h("td", null, a.landing_url || "-"),
                    h("td", null, a.headline || "-"),
                    h("td", null, h("span", { class: "mo-chip green" }, a.status || "PAUSED"), h("div", { class: "mo-find-meta" }, a.url_tags || "")))))))
              : null,
            h("div", { class: "mo-findings" }, ...(pl.meta_defaults_flagged || []).map((md) =>
              h("div", { class: "mo-find" },
                h("div", { class: "mo-find-top" }, h("span", { class: "mo-find-title" }, md.setting), h("span", { class: "mo-chip amber" }, md.meta_default)),
                h("div", { class: "mo-find-fix" }, md.required_action)))),
            h("div", { class: "mo-hero-acts" },
              h("button", {
                class: "btn primary",
                type: "button",
                onclick: () => {
                  ctx.api("/api/desk/meta-ops/draft/build", { method: "POST", body: { ...getFormPayload(), confirm_build: true } })
                    .then((built) => {
                      toast(`Saved PAUSED draft ${built.draft_id}`, "ok");
                      if (built.saved_drafts) renderDraftsList(built.saved_drafts);
                      planHolder.replaceChildren(
                        h("section", { class: "mo-card" },
                          h("div", { class: "mo-card-h" },
                            h("span", { class: "mo-card-t" }, h("span", { class: "mo-dot green" }), `Draft Saved & Verified: ${built.draft_id}`),
                            h("span", { class: "mo-chip green" }, "PAUSED · Not Published Live")),
                          h("p", { class: "mo-card-sub" }, `Saved at ${built.draft_path}. Readback diff confirms every planned field matches disk.`),
                          h("div", { class: "mo-tbl-wrap" },
                            h("table", { class: "mo-tbl" },
                              h("thead", null, h("tr", null, h("th", null, "Field"), h("th", null, "Planned"), h("th", null, "Read Back"), h("th", null, "Match"))),
                              h("tbody", null, ...(built.readback_diff || []).map((r) => h("tr", null,
                                h("td", null, h("strong", null, r.field)),
                                h("td", null, String(r.planned ?? "-")),
                                h("td", null, String(r.actual ?? "-")),
                                h("td", null, h("span", { class: `mo-chip ${r.matches ? "green" : "red"}` }, r.matches ? "Match" : "DIFF"))))))),
                          h("div", { class: "mo-card-t" }, "Manual Pre-Publish QA Checklist (Complete in Ads Manager)"),
                          h("div", { class: "mo-findings" }, ...(built.manual_qa_checklist || []).map((q) =>
                            h("label", { class: "mo-check" }, h("input", { type: "checkbox" }), h("span", null, q))))));
                    })
                    .catch((e) => toast(e.message, "err"));
                },
              }, "Confirm & Build PAUSED Draft"))));
      }

      box.replaceChildren(
        h("section", { class: "mo-hero" },
          h("div", { class: "mo-hero-copy" },
            h("span", { class: "mo-hero-kicker" }, "Job 5 · SOP-Locked Draft Campaign Builder (Never Publishes Live)"),
            h("h2", { class: "mo-hero-title" }, `SOP: ${sop.naming_pattern || "Market_Objective_Audience_Concept_Date"}`),
            h("p", { class: "mo-hero-sub" }, `${sop.budget_level || "CBO"} · ${sop.attribution_setting || "7d_click"} · ${sop.creative_enhancements || "Advantage+ OFF"}.`)),
          h("div", { class: "mo-hero-acts" },
            h("button", {
              class: "btn",
              type: "button",
              onclick: () => {
                ctx.api("/api/desk/meta-ops/draft/learn", { method: "POST", body: {} })
                  .then(() => { toast("Learned SOP rules from live campaigns", "ok"); renderDraft(box, ctx); })
                  .catch((e) => toast(e.message, "err"));
              },
            }, "Learn SOP from Live Campaigns"))),
        receiptBar(d.receipt),
        h("section", { class: "mo-card" },
          h("div", { class: "mo-card-h" }, h("span", { class: "mo-card-t" }, "Step 1 · Define Draft Campaign")),
          h("div", { class: "mo-form" },
            h("div", { class: "mo-fields" },
              h("div", { class: "mo-field" }, h("label", null, "Market"), marketInp),
              h("div", { class: "mo-field" }, h("label", null, "Objective"), objSel),
              h("div", { class: "mo-field" }, h("label", null, "Product / Offer"), offerInp),
              h("div", { class: "mo-field" }, h("label", null, "Audience"), audInp),
              h("div", { class: "mo-field" }, h("label", null, "Daily Budget"), budgetInp),
              h("div", { class: "mo-field" }, h("label", null, "Promo End Date (mandatory for promos)"), endInp),
              h("div", { class: "mo-field" }, h("label", null, "Landing Page URL"), urlInp),
              h("div", { class: "mo-field" }, h("label", null, "Ad Creative Labels (comma-separated)"), labelsInp)),
            h("div", { class: "mo-fields" },
              h("div", { class: "mo-field" }, h("label", null, "Ad Headline"), headInp),
              h("div", { class: "mo-field" }, h("label", null, "Primary Copy"), copyInp)),
            h("div", { class: "mo-hero-acts" },
              h("button", {
                class: "btn primary",
                type: "button",
                onclick: () => {
                  ctx.api("/api/desk/meta-ops/draft/plan", { method: "POST", body: getFormPayload() })
                    .then(showPlan)
                    .catch((e) => toast(e.message, "err"));
                },
              }, "Generate Plan Table")))),
        planHolder,
        draftsHolder);
    }).catch((err) => {
      if (!box.isConnected) return;
      box.replaceChildren(h("div", { class: "mo-card" }, h("p", { class: "muted" }, `Draft builder load failed: ${err.message}`)));
    });
  }

  /* -------------------------------------------------------------- Tab 6: House Rules */
  function renderRules(box, ctx) {
    box.replaceChildren(h("div", { class: "mo-card" }, h("span", { class: "muted" }, "Loading House Rules...")));
    ctx.api("/api/desk/meta-ops/rules").then((d) => {
      if (!box.isConnected) return;
      const r = d.rules || {};
      const marketsStr = (r.markets_destinations || []).map((m) => `${m.market}:${m.domain}`).join(", ");
      const mkInp = h("input", { type: "text", value: marketsStr, placeholder: "IN:brand.in, US:us.brand.com" });
      const attrInp = h("input", { type: "text", value: r.attribution_setting || "7d_click" });
      const cpaInp = h("input", { type: "number", value: r.target_cpa != null ? String(r.target_cpa) : "", placeholder: "e.g. 1200" });
      const nameInp = h("input", { type: "text", value: r.naming_convention || "" });
      const graceInp = h("input", { type: "number", value: String(r.new_ad_grace_hours || 72), min: "24", max: "336" });
      const multInp = h("input", { type: "number", step: "0.5", value: String(r.not_working_cpa_multiple || 2.0), min: "1", max: "10" });
      const kwInp = h("input", { type: "text", value: (r.promo_keywords || []).join(", ") });

      const broadChk = h("input", { type: "checkbox" }); broadChk.checked = r.broad_only !== false;
      const exclChk = h("input", { type: "checkbox" }); exclChk.checked = r.require_cold_exclusions !== false;
      const advChk = h("input", { type: "checkbox" }); advChk.checked = r.creative_enhancements_off !== false;
      const promoChk = h("input", { type: "checkbox" }); promoChk.checked = r.promo_requires_end_date !== false;

      box.replaceChildren(
        h("section", { class: "mo-hero" },
          h("div", { class: "mo-hero-copy" },
            h("span", { class: "mo-hero-kicker" }, "Step 0 · Per-Brand House Rules (Enforced Automatically Across Jobs 1-5)"),
            h("h2", { class: "mo-hero-title" }, "Set your account rules once; every sweep and read obeys them"),
            h("p", { class: "mo-hero-sub" }, "Eliminates generic advice and false positives by checking only against your real targets, markets, and SOP.")),
          h("div", { class: "mo-hero-acts" },
            h("button", {
              class: "btn primary",
              type: "button",
              onclick: () => {
                const mds = mkInp.value.split(",").map((s) => s.trim()).filter(Boolean).map((pair) => {
                  const [mk, ...rest] = pair.split(":");
                  return { market: (mk || "").trim().toUpperCase(), domain: rest.join(":").trim() };
                }).filter((x) => x.market && x.domain);
                ctx.api("/api/desk/meta-ops/rules", {
                  method: "POST",
                  body: {
                    markets_destinations: mds,
                    attribution_setting: attrInp.value.trim(),
                    target_cpa: cpaInp.value ? Number(cpaInp.value) : null,
                    naming_convention: nameInp.value.trim(),
                    new_ad_grace_hours: Number(graceInp.value) || 72,
                    not_working_cpa_multiple: Number(multInp.value) || 2.0,
                    promo_keywords: kwInp.value,
                    broad_only: broadChk.checked,
                    require_cold_exclusions: exclChk.checked,
                    creative_enhancements_off: advChk.checked,
                    promo_requires_end_date: promoChk.checked,
                  },
                }).then(() => toast("House Rules saved for this brand", "ok")).catch((e) => toast(e.message, "err"));
              },
            }, "Save House Rules"))),
        receiptBar(d.receipt),
        h("div", { class: "mo-grid-2" },
          h("section", { class: "mo-card" },
            h("div", { class: "mo-card-t" }, "Part B · Your Account Rules"),
            h("div", { class: "mo-form" },
              h("div", { class: "mo-field" }, h("label", null, "Markets & Store Domains (MARKET:domain)"), mkInp),
              h("div", { class: "mo-fields" },
                h("div", { class: "mo-field" }, h("label", null, "Target CPA"), cpaInp),
                h("div", { class: "mo-field" }, h("label", null, "Attribution Setting"), attrInp),
                h("div", { class: "mo-field" }, h("label", null, "New-Ad Protection Shield (hours)"), graceInp),
                h("div", { class: "mo-field" }, h("label", null, "Not-Working Spend Floor (x Target CPA)"), multInp)),
              h("div", { class: "mo-field" }, h("label", null, "Naming Convention"), nameInp),
              h("div", { class: "mo-field" }, h("label", null, "Promo Keywords (trigger end-date check)"), kwInp),
              h("label", { class: "mo-check" }, broadChk, h("span", null, "Broad-only targeting", h("small", null, "Flag detailed interest targeting in cold ad sets."))),
              h("label", { class: "mo-check" }, exclChk, h("span", null, "Require cold buyer exclusions", h("small", null, "Flag cold ad sets missing 180d purchaser / customer exclusions."))),
              h("label", { class: "mo-check" }, advChk, h("span", null, "Advantage+ creative enhancements OFF", h("small", null, "Flag active ads where Advantage+ enhancements are switched on."))),
              h("label", { class: "mo-check" }, promoChk, h("span", null, "Mandatory end dates on promos", h("small", null, "RED FLAG any promo campaign or ad set without a stop date."))))),
          h("section", { class: "mo-card" },
            h("div", { class: "mo-card-t" }, "Part A · Always-On Operating Guardrails"),
            h("div", { class: "mo-findings" }, ...(d.part_a || []).map((rule, i) =>
              h("div", { class: "mo-find" }, h("div", { class: "mo-find-title" }, `${i + 1}. ${rule}`)))),
            h("div", { class: "mo-find" },
              h("div", { class: "mo-find-title" }, "Core Rule: Fastest Analyst, Not Your Strategist"),
              h("div", { class: "mo-find-meta" }, "The OS handles retrieval, technical checking, concept sorting, and PAUSED drafts. You keep the concept, the hook, the diagnosis, and the publish decision.")))));
    }).catch((err) => {
      if (!box.isConnected) return;
      box.replaceChildren(h("div", { class: "mo-card" }, h("p", { class: "muted" }, `Could not load House Rules: ${err.message}`)));
    });
  }

  /* -------------------------------------------------------------- Screen Registration */
  function renderTab(tabId, bodyEl, ctx) {
    if (tabId === "creative-read") return renderCreativeRead(bodyEl, ctx);
    if (tabId === "concepts") return renderConcepts(bodyEl, ctx);
    if (tabId === "diagnose") return renderDiagnose(bodyEl, ctx);
    if (tabId === "draft") return renderDraft(bodyEl, ctx);
    if (tabId === "rules") return renderRules(bodyEl, ctx);
    return renderSweep(bodyEl, ctx, false);
  }

  function render(page, ctx) {
    const sub = (location.hash.slice(1).split("/")[1] || "").toLowerCase();
    let active = TABS.some((t) => t.id === sub) ? sub : "sweep";

    const tabBar = h("nav", { class: "mo-tabs", "aria-label": "Meta Ops jobs" });
    const bodyEl = h("div", { class: "mo-wrap" });

    function drawTabs() {
      tabBar.replaceChildren(...TABS.map((t) =>
        h("button", {
          type: "button",
          class: `mo-tab${t.id === active ? " on" : ""}`,
          onclick: () => {
            active = t.id;
            history.replaceState(null, "", `#meta-ops/${t.id}`);
            drawTabs();
            renderTab(active, bodyEl, ctx);
          },
        }, h("span", { class: "mo-n" }, t.num), t.label)));
    }

    drawTabs();
    renderTab(active, bodyEl, ctx);
    page.replaceChildren(h("div", { class: "mo-wrap" }, tabBar, bodyEl));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "meta-ops",
    label: "Meta Ops",
    icon: ICON,
    render,
    dates: false,
    keywords: "setup sweep creative read 72h concept sorter diagnose drop revenue sessions cvr aov draft builder house rules",
    about: "5-Job Meta Ads Operations Hub: Setup Sweep, Weekly Creative Read (72h shield + stress test), Concept Sorter, Drop Diagnosis, SOP Draft Builder, and House Rules.",
  });
})();
