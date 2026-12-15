/* Recursive Experimentation Hub & Self-Reflection Log (#experiment-log).
   Styles: screens/experiment_log.css (prefix elg-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3h6M10 3v6.5L4.6 18.2A1.8 1.8 0 0 0 6.1 21h11.8a1.8 1.8 0 0 0 1.5-2.8L14 9.5V3"/><path d="M7.5 15h9"/><circle cx="17.5" cy="6.5" r="2.5"/></svg>';
  const ABOUT = {
    title: "Experiment Log",
    body: "One-change tests across every desk, ranked by what won before. Verdicts go back to Brand Brain.",
  };

  const SOURCE_LABELS = {
    ads_manager: "Ads Manager",
    cro_tracker: "CRO Tracker",
    meta_ledger: "Meta Ledger",
    experiment_log: "Experiment Log",
    brand_grounding: "Brand Grounding",
  };

  const STATUS_KIND = {
    won: "good",
    lost: "bad",
    running: "attention",
    draft: "neutral",
    inconclusive: "line",
    paused: "neutral",
  };

  const S = {
    data: null,
    token: 0,
    tab: "next",
    statusFilter: "all",
    deskFilter: "all",
    axisFilter: "all",
    search: "",
    busy: "",
  };
  let ROOT = null, CTX = null;

  const clean = (s) => String(s == null ? "" : s).replace(/\u2014/g, " - ");

  function probTone(score) {
    const n = Number(score || 0);
    if (n >= 68) return "is-high";
    if (n >= 48) return "is-mid";
    return "is-low";
  }

  function statusLabel(st) {
    const s = String(st || "draft").toLowerCase();
    return s.charAt(0).toUpperCase() + s.slice(1);
  }

  function deskLabel(id) {
    const hit = ((S.data && S.data.desk_meta) || []).find((x) => x.id === id);
    return hit ? hit.label : clean(id || "meta");
  }

  function axisLabel(id) {
    const hit = ((S.data && S.data.axis_meta) || []).find((x) => x.id === id);
    return hit ? hit.label : clean(String(id || "hook").replace(/_/g, " "));
  }

  async function reloadState() {
    S.data = await CTX.api("/api/desk/experiment-log", { fresh: true });
  }

  async function startMutationTest(m) {
    S.busy = `start_${m.suggestion_id}`;
    draw();
    try {
      const res = await CTX.api("/api/desk/experiment-log/create", {
        method: "POST",
        body: {
          title: clean(m.title),
          hypothesis: clean(m.hypothesis),
          desk: m.desk,
          mutation_axis: m.mutation_axis,
          status: "running",
          parent_experiment_id: m.parent_experiment_id || undefined,
          baseline_ref: clean(m.baseline_ref || ""),
          baseline_source: m.baseline_source || "",
          grounded_cards: m.grounded_cards || [],
          grounded_sources: m.grounded_sources || [],
        },
      });
      await reloadState();
      const nav = (res.experiment && res.experiment.navigate_hash) || m.navigate_hash;
      K.toast(`Started 1-variable test: ${clean(m.title)}`, "ok", nav ? {
        action: { label: "Open in Desk ->", onClick: () => CTX.go(nav) },
      } : undefined);
    } catch (e) {
      K.toast(e.message || "Could not start experiment", "err");
    }
    S.busy = "";
    draw();
  }
  const TABS = [{ value: "next", label: "Next tests" }, { value: "winners", label: "Winners" }, { value: "log", label: "Log" }];
  const TAB_OF = { "elg-mutations-card": "next", "elg-winners-card": "winners", "elg-log-card": "log" };

  async function setRunningStatus(exp) {
    S.busy = `run_${exp.id}`;
    draw();
    try {
      await CTX.api("/api/desk/experiment-log/verdict", {
        method: "POST",
        body: { exp_id: exp.id, status: "running" },
      });
      await reloadState();
      K.toast(`Marked '${clean(exp.title)}' running.`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not update status", "err");
    }
    S.busy = "";
    draw();
  }

  function openCreateModal(prefill = {}) {
    const d = S.data || {};
    const desks = d.desk_meta || [];
    const axes = d.axis_meta || [];
    const wonParents = (d.experiments || []).filter((e) => e.status === "won");
    const knownCards = d.top_rag_cards || [];

    const titleIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "e.g. Static Hero: Test Offer Framing on Mug Winner",
      value: clean(prefill.title || ""),
    });
    const hypIn = h("textarea", {
      class: "elg-ta",
      placeholder: "Keep baseline constant and isolate 1 variable to beat...",
    }, clean(prefill.hypothesis || ""));
    const deskSel = h("select", { class: "field sm" },
      desks.map((x) => h("option", { value: x.id, selected: (prefill.desk || "creative_static") === x.id || null }, x.label)));
    const axisSel = h("select", { class: "field sm" },
      axes.map((x) => h("option", { value: x.id, selected: (prefill.mutation_axis || "headline") === x.id || null }, x.label)));
    const stSel = h("select", { class: "field sm" },
      ["draft", "running"].map((st) => h("option", { value: st, selected: (prefill.status || "running") === st || null }, statusLabel(st))));
    const baseIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "Proven winning ad, page, or baseline ref...",
      value: clean(prefill.baseline_ref || ""),
    });
    const metricIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "e.g. ROAS, CVR, Thumbstop %",
      value: clean(prefill.metric_name || "ROAS"),
    });
    const parentSel = h("select", { class: "field sm" },
      h("option", { value: "" }, "-- Cold start (new v1 root) --"),
      ...wonParents.map((p) => h("option", {
        value: p.id,
        selected: prefill.parent_experiment_id === p.id || null,
      }, `v${p.version} ${clean(p.title)}`)));
    const cardsIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: "Comma-separated Playbook Card IDs (e.g. CR-HOOK-0001)",
      value: clean((prefill.grounded_cards || []).join(", ")),
    });

    parentSel.addEventListener("change", () => {
      const hit = wonParents.find((p) => p.id === parentSel.value);
      if (hit) {
        if (!baseIn.value.trim()) baseIn.value = clean(hit.baseline_ref || hit.title);
        deskSel.value = hit.desk;
      }
    });

    UI.modal({
      title: "Log 1-Variable Experiment",
      body(el) {
        el.append(
          h("div", { class: "elg-modal-form" },
            h("label", { class: "elg-fl" }, h("span", null, "Experiment Title *"), titleIn),
            h("label", { class: "elg-fl" }, h("span", null, "Single-Variable Hypothesis *"), hypIn),
            h("div", { class: "elg-modal-grid" },
              h("label", { class: "elg-fl" }, h("span", null, "Owning Desk"), deskSel),
              h("label", { class: "elg-fl" }, h("span", null, "1-Variable Mutation Axis"), axisSel),
              h("label", { class: "elg-fl" }, h("span", null, "Initial Status"), stSel),
              h("label", { class: "elg-fl" }, h("span", null, "Primary Metric"), metricIn)),
            h("label", { class: "elg-fl" }, h("span", null, "Parent Winning Experiment (optional v+1 lineage)"), parentSel),
            h("label", { class: "elg-fl" }, h("span", null, "Constant Baseline Reference"), baseIn),
            h("label", { class: "elg-fl" }, h("span", null, "Cited Playbook RAG Card IDs"), cardsIn),
            knownCards.length ? h("div", { class: "elg-card-picks" },
              h("small", { class: "muted" }, "Quick-add card:"),
              ...knownCards.slice(0, 6).map((c) => h("button", {
                type: "button",
                class: "btn line sm",
                onclick: () => {
                  const cur = cardsIn.value.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
                  if (!cur.includes(c.id)) cur.push(c.id);
                  cardsIn.value = cur.join(", ");
                },
              }, `+ ${c.id}`))) : null)
        );
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Save Experiment",
          kind: "primary",
          async onClick() {
            const title = clean(titleIn.value.trim());
            const hypothesis = clean(hypIn.value.trim());
            if (!title || !hypothesis) {
              K.toast("Provide both title and hypothesis.", "warn");
              return false;
            }
            const cards = cardsIn.value.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
            await CTX.api("/api/desk/experiment-log/create", {
              method: "POST",
              body: {
                title,
                hypothesis,
                desk: deskSel.value,
                mutation_axis: axisSel.value,
                status: stSel.value,
                metric_name: clean(metricIn.value.trim()) || "ROAS",
                parent_experiment_id: parentSel.value || undefined,
                baseline_ref: clean(baseIn.value.trim()),
                baseline_source: prefill.baseline_source || (parentSel.value ? "experiment_log" : ""),
                grounded_cards: cards,
              },
            });
            await reloadState();
            K.toast("Experiment logged.", "ok");
            draw();
            return true;
          },
        },
      ],
    });
  }

  function openVerdictModal(exp) {
    let verdict = exp.status === "lost" ? "lost" : "won";
    const obsIn = h("input", {
      class: "field sm",
      type: "text",
      placeholder: `e.g. 4.2x ${clean(exp.metric_name || "ROAS")}`,
      value: exp.observed_value != null ? clean(exp.observed_value) : "",
    });
    const liftIn = h("input", {
      class: "field sm",
      type: "number",
      step: "0.1",
      placeholder: "e.g. 18.5 or -9.0",
      value: exp.lift_pct != null ? String(exp.lift_pct) : "",
    });
    const sampleIn = h("input", {
      class: "field sm",
      type: "number",
      min: "0",
      step: "1",
      placeholder: "e.g. 420 clicks or 48 orders",
      value: exp.sample_size != null ? String(exp.sample_size) : "",
    });
    const learnTa = h("textarea", {
      class: "elg-ta",
      placeholder: "Concise verified takeaway for Brand Brain & next iteration...",
    }, clean(exp.learnings || ""));

    UI.modal({
      title: `Record Verdict (v${exp.version})`,
      body(el) {
        const seg = K.seg([
          { value: "won", label: "Won" },
          { value: "lost", label: "Lost" },
          { value: "inconclusive", label: "Inconclusive" },
        ], verdict, (v) => { verdict = v; }, { small: true, label: "Verdict" });

        el.append(
          h("div", { class: "elg-modal-form" },
            h("div", { class: "elg-verdict-head" },
              h("strong", null, clean(exp.title)),
              h("div", { class: "elg-chips" },
                K.chip(deskLabel(exp.desk), "line"),
                K.chip(axisLabel(exp.mutation_axis), "neutral"),
                ...(exp.grounded_cards || []).map((cid) => K.chip(cid, "line")))),
            h("div", { class: "elg-fl" }, h("span", null, "Outcome"), seg.el),
            h("div", { class: "elg-modal-grid" },
              h("label", { class: "elg-fl" }, h("span", null, `Observed ${clean(exp.metric_name || "Metric")}`), obsIn),
              h("label", { class: "elg-fl" }, h("span", null, "Lift %"), liftIn),
              h("label", { class: "elg-fl" }, h("span", null, "Sample Size"), sampleIn)),
            h("label", { class: "elg-fl" }, h("span", null, "Learnings & Self-Reflection Note"), learnTa),
            h("small", { class: "muted" }, "Won or lost goes to Brand Brain.", K.help("It is logged in Brand Brain's change log and scores the playbook cards this test cited.")))
        );
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Save Verdict",
          kind: "primary",
          async onClick() {
            const body = {
              exp_id: exp.id,
              status: verdict,
              observed_value: obsIn.value.trim() ? clean(obsIn.value.trim()) : null,
              lift_pct: liftIn.value.trim() ? Number(liftIn.value.trim()) : null,
              sample_size: sampleIn.value.trim() ? Number(sampleIn.value.trim()) : null,
              learnings: clean(learnTa.value.trim()),
            };
            const res = await CTX.api("/api/desk/experiment-log/verdict", { method: "POST", body });
            await reloadState();
            const nFollow = (res.next_mutations || []).length;
            const syncedBits = [];
            if (res.card_outcomes_updated) syncedBits.push(`${res.card_outcomes_updated} RAG card(s) scored`);
            if (res.recent_change_logged) syncedBits.push("logged to Brand Brain");
            if (nFollow) syncedBits.push(`${nFollow} follow-up mutation(s) queued`);
            K.toast(
              `Verdict saved (${statusLabel(verdict)})${syncedBits.length ? ": " + syncedBits.join(", ") : ""}.`,
              verdict === "won" ? "ok" : "warn"
            );
            draw();
            return true;
          },
        },
      ],
    });
  }

  function openIterateModal(exp) {
    const axes = ((S.data && S.data.axis_meta) || []).filter((a) => a.id !== exp.mutation_axis);
    const axisSel = h("select", { class: "field sm" },
      axes.map((a) => h("option", { value: a.id }, a.label)));

    UI.modal({
      title: `Iterate Winner (v${exp.version} -> v${Number(exp.version || 1) + 1})`,
      body(el) {
        el.append(
          h("div", { class: "elg-modal-form" },
            h("div", { class: "elg-base-box" },
              h("small", null, "Locked Winning Baseline"),
              h("p", null, clean(exp.baseline_ref || exp.title))),
            h("label", { class: "elg-fl" },
              h("span", null, "Select 1 Variable to Mutate Next"),
              axisSel),
            h("small", { class: "muted" }, "Makes a next-version draft from this winner.", K.help("The new draft keeps this winner as its baseline and gets a +15 probability boost.")))
        );
      },
      actions: [
        { label: "Cancel", kind: "text" },
        {
          label: "Create v+1 Child Test",
          kind: "primary",
          async onClick() {
            const res = await CTX.api("/api/desk/experiment-log/iterate", {
              method: "POST",
              body: { parent_id: exp.id, mutation_axis: axisSel.value },
            });
            await reloadState();
            const nav = res.navigate_hash || (res.experiment && res.experiment.navigate_hash);
            K.toast(
              `Made v${res.experiment?.version || Number(exp.version) + 1}: ${axisLabel(axisSel.value)}.`,
              "ok",
              nav ? { action: { label: "Open in Desk ->", onClick: () => CTX.go(nav) } } : undefined
            );
            draw();
            return true;
          },
        },
      ],
    });
  }

  function headerTakeaway(d) {
    const sum = d.summary || {};
    const total = Number(sum.total || 0);
    const running = Number(sum.running || 0);
    const won = Number(sum.won || 0);
    const decided = Number(sum.decided_count || 0);
    const winRate = decided > 0 ? `${sum.win_rate_pct}%` : "-";
    const verdict = decided > 0 ? (sum.win_rate_pct >= 50 ? "good" : "attention") : "neutral";

    return K.takeaway({
      verdict,
      status: running ? `${running} active running` : (total ? `${total} logged` : "Ready to log"),
      say: `${sum.proven_winners_count || 0} proven baseline(s) discovered across brand data.`,
      numbers: [
        { id: "elg-total", label: "Total Tests", num: total, fmt: fmt.num, sub: `${sum.draft || 0} draft` },
        { id: "elg-running", label: "Active Running", num: running, fmt: fmt.num, sub: "In-flight tests" },
        { id: "elg-winrate", label: "Win Rate", value: winRate, sub: decided ? `${won}/${decided} decided` : "No verdicts yet" },
        { id: "elg-winners", label: "Proven Winners", num: Number(sum.won_count || 0), fmt: fmt.num, sub: `${sum.proven_winners_count || 0} total baselines` },
        { id: "elg-depth", label: "Max Lineage Depth", value: `v${sum.max_lineage_depth || 0}`, sub: `${(d.lineage_trees || []).length} chain(s)` },
      ],
      tools: [
        h("button", {
          type: "button",
          class: "btn primary sm",
          onclick: () => openCreateModal(),
        }, "+ Log Experiment"),
      ],
    });
  }

  function provenWinnersCard(d) {
    const winners = d.proven_winners || [];
    const body = winners.length
      ? h("div", { class: "elg-win-grid" }, winners.slice(0, 9).map((w) => h("article", { class: "elg-win-card" },
        h("div", { class: "elg-card-top" },
          K.chip(SOURCE_LABELS[w.source] || clean(w.source), w.source === "experiment_log" ? "good" : "line"),
          K.chip(w.desk_label || deskLabel(w.desk), "neutral"),
          w.version > 1 ? K.chip(`v${w.version}`, "line") : null),
        h("strong", { class: "elg-card-title" }, clean(w.title), w.evidence ? K.help({ title: "Evidence", body: clean(w.evidence) }) : null),
        h("div", { class: "elg-card-acts" },
          w.experiment_id
            ? h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => {
                const exp = (d.experiments || []).find((e) => e.id === w.experiment_id);
                if (exp) openIterateModal(exp);
              },
            }, "Iterate (+1 Var)")
            : h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => openCreateModal({
                title: `${w.desk_label || deskLabel(w.desk)}: Mutate '${clean(w.title).slice(0, 42)}'`,
                desk: w.desk,
                mutation_axis: w.mutation_axis,
                baseline_ref: w.baseline_ref || w.title,
                baseline_source: w.source,
                grounded_cards: w.grounded_cards || [],
              }),
            }, "Test +1 Var"),
          w.navigate_hash
            ? K.rowMenu([{ label: "Open in its desk", onClick: () => { location.hash = w.navigate_hash; } }], "More for this winner")
            : null))))
      : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No proven winners yet.", K.help("Add winning ads or page wins, or record a won test."));

    return K.card({
      id: "elg-winners-card",
      title: `Proven winners (${winners.length})`,
      span: 12,
      help: "Real winners read from Ads Manager, page tests, the Meta ledger and won tests. No made-up numbers.",
      body,
    });
  }

  function nextMutationsCard(d) {
    const items = d.ranked_next_mutations || [];
    const body = items.length
      ? h("div", { class: "elg-mut-grid" }, items.map((m) => {
        const probChip = h("span", { class: ["elg-prob", "num", probTone(m.probability_score)] }, `${m.probability_score}% Prob`);
        K.tip(probChip, clean(m.probability_reason || "Deterministic brand + RAG score"));

        const cardChips = (m.grounded_cards || []).map((cid) => {
          const detail = (m.grounded_card_details || []).find((x) => x.id === cid);
          const ch = K.chip(cid, "line");
          if (detail) K.tip(ch, `${clean(detail.title)}: ${clean(detail.claim)}`);
          return ch;
        });

        const busy = S.busy === `start_${m.suggestion_id}`;
        return h("article", { class: "elg-mut-card" },
          h("div", { class: "elg-card-top" },
            probChip,
            K.chip(m.desk_label || deskLabel(m.desk), "neutral"),
            K.chip(`+1 Var: ${m.mutation_axis_label || axisLabel(m.mutation_axis)}`, "attention")),
          h("strong", { class: "elg-card-title" }, clean(m.title), m.hypothesis ? K.help({ title: "Hypothesis", body: clean(m.hypothesis) }) : null),
          h("div", { class: "elg-mut-diff" },
            h("span", { class: "elg-mut-k" }, "The one change", K.help({ title: "Baseline to change", body: clean(m.single_variable_change || `${m.baseline_ref} -> ${m.mutation_axis_label}`) })),
            h("p", null, clean(m.mutation_axis_label || axisLabel(m.mutation_axis)))),
          cardChips.length ? h("div", { class: "elg-chips" }, cardChips) : null,
          h("div", { class: "elg-card-acts" },
            h("button", {
              type: "button",
              class: "btn primary sm",
              disabled: !!S.busy,
              onclick: () => startMutationTest(m),
            }, busy ? "Starting..." : "Start Test"),
            // one primary action (Start Test); customising first and opening the desk share one ⋯ menu. PRD 26.
            K.rowMenu([
              { label: "Customize, then log", onClick: () => openCreateModal({
                title: m.title,
                hypothesis: m.hypothesis,
                desk: m.desk,
                mutation_axis: m.mutation_axis,
                baseline_ref: m.baseline_ref,
                baseline_source: m.baseline_source,
                parent_experiment_id: m.parent_experiment_id,
                grounded_cards: m.grounded_cards || [],
                status: "draft",
              }) },
              { label: "Open in its desk", onClick: () => { location.hash = m.navigate_hash || "#today"; } },
            ], "More for this test")));
      }))
      : h("p", { class: "muted", style: { fontSize: "12.5px" } }, "No next tests yet.");

    return K.card({
      id: "elg-mutations-card",
      title: `Next tests (${items.length})`,
      span: 12,
      help: "One-change tests, ranked by proven winners, brand history and playbook card records.",
      body,
    });
  }

  function lineageAndSignalsSection(d) {
    const trees = d.lineage_trees || [];
    const axes = d.axis_win_rates || [];
    const cards = d.top_rag_cards || [];
    if (!trees.length && !axes.length && !cards.length) return null;

    const treeBlock = trees.length ? h("div", { class: "elg-subsec" },
      h("h3", { class: "elg-subh" }, `Recursive Lineage Chains (${trees.length})`),
      h("div", { class: "elg-trees" }, trees.slice(0, 6).map((tr) => h("div", { class: "elg-tree-row" },
        h("div", { class: "elg-tree-meta" },
          h("strong", null, clean(tr.baseline_ref || tr.title)),
          h("span", { class: "muted" }, `${tr.desk_label || deskLabel(tr.desk)} · Depth v${tr.depth} · ${tr.won_count} won`)),
        h("div", { class: "elg-chain" }, (tr.chain || []).map((node, idx) => [
          idx > 0 ? h("span", { class: "elg-arrow", "aria-hidden": "true" }, "->") : null,
          h("button", {
            type: "button",
            class: ["elg-node", `is-${node.status}`],
            title: clean(`${node.title} (${statusLabel(node.status)})`),
            onclick: () => {
              const full = (d.experiments || []).find((e) => e.id === node.id);
              if (!full) return;
              if (full.status === "won") openIterateModal(full);
              else openVerdictModal(full);
            },
          },
            h("b", { class: "num" }, `v${node.version}`),
            h("span", null, node.mutation_axis_label || axisLabel(node.mutation_axis)),
            node.lift_pct != null ? h("small", { class: "num" }, `${Number(node.lift_pct) >= 0 ? "+" : ""}${node.lift_pct}%`) : h("small", null, statusLabel(node.status))),
        ]).flat()))))) : null;

    const intelBlock = (axes.length || cards.length) ? h("div", { class: "elg-intel-grid" },
      axes.length ? h("div", { class: "elg-subsec" },
        h("h3", { class: "elg-subh" }, "Mutation Axis Win Rates"),
        h("div", { class: "elg-axis-list" }, axes.slice(0, 8).map((a) => h("div", { class: "elg-axis-row" },
          h("span", null, clean(a.label)),
          h("span", { class: "num muted" }, `${a.won}W / ${a.lost}L (${a.total})`),
          h("strong", { class: "num" }, a.win_rate_pct != null ? `${a.win_rate_pct}%` : "-"))))) : null,
      cards.length ? h("div", { class: "elg-subsec" },
        h("h3", { class: "elg-subh" }, "Playbook RAG Card Track Record"),
        h("div", { class: "elg-axis-list" }, cards.slice(0, 8).map((c) => h("div", { class: "elg-axis-row" },
          h("span", null, clean(c.id), c.title && c.title !== c.id ? ` · ${clean(c.title).slice(0, 32)}` : ""),
          h("span", { class: "num muted" }, `${c.right}R / ${c.wrong}W (${c.cited} cited)`),
          h("strong", { class: "num" }, c.win_rate_pct != null ? `${c.win_rate_pct}%` : "-"))))) : null) : null;

    return K.details({ title: "Chains and win rates", body: (b) => b.append(h("div", { class: "elg-lineage-wrap" }, treeBlock, intelBlock)) }, "Chains and win rates");
  }

  function experimentsLogCard(d) {
    const all = d.experiments || [];
    const desks = d.desk_meta || [];
    const axes = d.axis_meta || [];

    const statusSeg = K.seg([
      { value: "all", label: `All (${all.length})` },
      { value: "running", label: "Running" },
      { value: "draft", label: "Draft" },
      { value: "won", label: "Won" },
      { value: "lost", label: "Lost" },
      { value: "inconclusive", label: "Inconclusive" },
    ], S.statusFilter, (v) => { S.statusFilter = v; draw(); }, { small: true, label: "Filter by status" });

    const deskSel = h("select", { class: "field sm", "aria-label": "Filter by desk" },
      h("option", { value: "all", selected: S.deskFilter === "all" || null }, "All Desks"),
      ...desks.map((x) => h("option", { value: x.id, selected: S.deskFilter === x.id || null }, x.label)));
    deskSel.addEventListener("change", () => { S.deskFilter = deskSel.value; draw(); });

    const axisSel = h("select", { class: "field sm", "aria-label": "Filter by mutation axis" },
      h("option", { value: "all", selected: S.axisFilter === "all" || null }, "All Axes"),
      ...axes.map((x) => h("option", { value: x.id, selected: S.axisFilter === x.id || null }, x.label)));
    axisSel.addEventListener("change", () => { S.axisFilter = axisSel.value; draw(); });

    const searchIn = h("input", {
      class: "field sm elg-search",
      type: "search",
      placeholder: "Search title, hypothesis, baseline...",
      value: S.search,
    });
    searchIn.addEventListener("input", () => { S.search = searchIn.value; draw(); });

    const toolbar = h("div", { class: "elg-toolbar" },
      statusSeg.el,
      deskSel,
      axisSel,
      searchIn);   // "+ Log Experiment" is the header's action, so it is not repeated here

    const q = S.search.trim().toLowerCase();
    const filtered = all.filter((e) => {
      if (S.statusFilter !== "all" && e.status !== S.statusFilter) return false;
      if (S.deskFilter !== "all" && e.desk !== S.deskFilter) return false;
      if (S.axisFilter !== "all" && e.mutation_axis !== S.axisFilter) return false;
      if (q) {
        const hay = `${e.title} ${e.hypothesis} ${e.baseline_ref} ${e.learnings} ${(e.grounded_cards || []).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const listEl = filtered.length
      ? h("div", { class: "elg-exp-list" }, filtered.map((e) => {
        const probChip = h("span", { class: ["elg-prob", "num", probTone(e.probability_score)] }, `${e.probability_score}% Prob`);
        if (e.probability_reason) K.tip(probChip, clean(e.probability_reason));

        const metricBits = [];
        if (e.observed_value != null && e.observed_value !== "") metricBits.push(`${clean(e.metric_name || "Observed")}: ${clean(e.observed_value)}`);
        if (e.lift_pct != null) metricBits.push(`Lift: ${Number(e.lift_pct) >= 0 ? "+" : ""}${e.lift_pct}%`);
        if (e.sample_size != null) metricBits.push(`Sample: ${fmt.num(e.sample_size)}`);

        return h("article", { class: ["elg-exp-row", `is-${e.status}`] },
          h("div", { class: "elg-exp-head" },
            h("div", { class: "elg-exp-badges" },
              h("span", { class: "elg-ver num" }, `v${e.version || 1}`),
              K.chip(statusLabel(e.status), STATUS_KIND[e.status] || "neutral"),
              K.chip(e.desk_label || deskLabel(e.desk), "line"),
              K.chip(e.mutation_axis_label || axisLabel(e.mutation_axis), "neutral"),
              probChip),
            h("div", { class: "elg-card-acts" }, ...rowActs(e))),
          h("div", { class: "elg-exp-body" },
            h("strong", { class: "elg-exp-title" }, clean(e.title), e.hypothesis ? K.help({ title: "Hypothesis", body: clean(e.hypothesis) }) : null),
            e.baseline_ref ? h("div", { class: "elg-meta-line" },
              h("b", null, "Baseline: "), clean(e.baseline_ref),
              e.parent_experiment_id ? h("span", { class: "muted" }, ` · Child of ${clean(e.parent_experiment_id)}`) : null) : null,
            metricBits.length ? h("div", { class: "elg-meta-line num" }, metricBits.join(" · ")) : null,
            e.learnings ? h("div", { class: "elg-learning" }, h("b", null, "Learning"), K.help({ title: "Learning", body: clean(e.learnings) })) : null,
            (e.grounded_cards || []).length ? h("div", { class: "elg-chips" },
              (e.grounded_cards || []).map((cid) => K.chip(cid, "line"))) : null));
      }))
      : K.emptyState(null, {
        art: "box",
        title: all.length ? "No tests match these filters" : "No tests logged yet",
        hint: all.length ? "Clear a filter or try another word." : "Start a next test, or log one.",
      });

    return K.card({
      id: "elg-log-card",
      title: `All tests (${filtered.length})`,
      span: 12,
      help: "Every test, its verdict, and the v1 to v2 to v3 chains of winners.",
      tools: [lineageAndSignalsSection(d)].filter(Boolean),
      body: h("div", { class: "elg-log-body" },
        toolbar,
        listEl),
    });
  }

  /* one primary action for the row's state; the rest share one ⋯ menu. PRD 26. */
  function rowActs(e) {
    const open = e.status === "draft" || e.status === "running" || e.status === "paused";
    let primary = null;
    if (e.status === "draft") primary = h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy, onclick: () => setRunningStatus(e) }, "Mark Running");
    else if (open) primary = h("button", { type: "button", class: "btn primary sm", onclick: () => openVerdictModal(e) }, "Record Verdict");
    else if (e.status === "won") primary = h("button", { type: "button", class: "btn primary sm", onclick: () => openIterateModal(e) }, "Iterate Winner (+1 Var)");
    const items = [
      e.status === "draft" ? { label: "Record Verdict", onClick: () => openVerdictModal(e) } : null,
      e.status === "inconclusive" || e.status === "lost" ? { label: "Edit Verdict", onClick: () => openVerdictModal(e) } : null,
      e.navigate_hash ? { label: "Open in its desk", onClick: () => { location.hash = e.navigate_hash; } } : null,
    ].filter(Boolean);
    return [primary, items.length ? K.rowMenu(items, "More for this test") : null].filter(Boolean);
  }

  function draw() {
    if (!ROOT || !S.data) return;
    const d = S.data;
    const wrap = h("div", { class: "elg-wrap" }, headerTakeaway(d));
    // one main thing at a time: next tests lead; winners and the full log sit behind tabs
    const show = (v) => { S.tab = v; wrap.querySelectorAll("[data-card]").forEach((c) => { c.hidden = (TAB_OF[c.dataset.card] || "next") !== v; }); };
    // the three parts are the screen's views: the last level of the path in the title and links in the sidebar. PRD 26.
    const seg = K.views(TABS, S.tab, show, { label: "Experiment Log views" });
    wrap.append(seg.el);
    K.layout(wrap, "experiment-log", [
      nextMutationsCard(d),
      provenWinnersCard(d),
      experimentsLogCard(d),
    ]);
    show(S.tab);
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
        title: "Could not load Experiment Log",
        hint: e.message,
        action: { label: "Try again", onClick: () => render(el, ctx) },
      });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "experiment-log",
    label: "Experiment Log",
    icon: ICON,
    render,
    dates: false,
    about: ABOUT.body,
    keywords: "experiment log recursive lineage v1 v2 v3 probability mutation winner baseline rag card",
  });
})();
