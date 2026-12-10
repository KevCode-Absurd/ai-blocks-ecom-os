/* AEO query board (#seo-aeo-board, PRD 23): the questions worth money, by stage of intent; what ChatGPT, Gemini and
   Claude answer, side by side; and the sites those answers lean on, ranked by the value of the questions they control.
   API: /api/desk/seo/aeo/*. Styles: screens/aeo_board.css (prefix ab-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16M4 12h10M4 19h6"/><circle cx="18" cy="16" r="3"/><path d="M20.2 18.2 22 20"/></svg>';
  const ABOUT = {
    title: "AEO Query Board",
    body: "The questions shoppers ask AI before they buy, sorted by how close each one is to a sale. Edit them, ask them on ChatGPT, Gemini and Claude at once, read the answers side by side, and see which sites the AIs lean on, so you know who to reach first.",
  };
  const ENGINE_SHORT = { openai: "ChatGPT", gemini: "Gemini", claude: "Claude" };
  const ENGINE_DOT = { openai: "GPT", gemini: "Gem", claude: "Cl" };

  const S = {
    data: null, token: 0, tab: "questions", busy: "", stageFilter: "all", missingOnly: false,
    editId: "", editText: "", newText: "", newStage: "", engines: { openai: true, gemini: true, claude: true },
    qSel: "", siteOpen: "", siteKind: "all", poll: null, presenceOpen: false,
  };
  let ROOT = null, CTX = null;

  const SHORT_STAGE = { problem: "Prob", explore: "Expl", compare: "Comp", choose: "Pick", buy: "Buy" };
  const noDash = (s) => String(s || "").replace(/—/g, " - ");
  // Answers arrive as markdown: keep the words, drop link targets, bold marks and heading hashes.
  const plain = (s) => String(s || "")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\((?:[^()]|\([^)]*\))*\)/g, "$1")
    .replace(/\(\s*https?:\/\/[^)\s]+\s*\)/g, "")
    .replace(/\*\*|__/g, "").replace(/(^|[\s(])[_*]([^_*\n]+)[_*](?=[\s).,;:]|$)/gm, "$1$2").replace(/^#{1,6}\s+/gm, "").replace(/`/g, "")
    .replace(/\n{3,}/g, "\n\n").trim();
  // Provider errors often carry a JSON body: show its message, not the braces.
  const errText = (s) => {
    const t = String(s || ""); const m = t.match(/"message"\s*:\s*"((?:[^"\\]|\\.)*)/);
    const head = (t.match(/^[^{]*/) || [""])[0].trim().replace(/:$/, "");
    return noDash(m ? `${head ? head + ": " : ""}${m[1].replace(/\\n/g, " ")}` : t).slice(0, 260);
  };
  const stageOf = (d, id) => (d.stages || []).find((s) => s.id === id) || { label: id, funnel: "" };
  const when = (iso) => { if (!iso) return ""; const t = new Date(iso); return isNaN(t) ? "" : t.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); };

  async function load() {
    S.data = await CTX.api("/api/desk/seo/aeo/board", { fresh: true });
    const j = S.data.job || {};
    // An AI that failed every call last run (no credit, bad key) starts unticked, so one click does not repeat it.
    if (!S.autoOffDone && j.state && j.state !== "running") {
      S.autoOffDone = true;
      for (const [e, v] of Object.entries(j.by_engine || {})) if (v.total && v.errors >= v.total) S.engines[e] = false;
    }
    if (j.state === "running") startPolling(); else stopPolling();
  }

  async function act(path, body, okMsg) {
    try {
      const res = await CTX.api(path, { method: "POST", body });
      if (res && res.queries) S.data = { ...S.data, ...res };
      else await load();
      if (okMsg) K.toast(typeof okMsg === "function" ? okMsg(res) : okMsg, "ok");
      draw();
      return res;
    } catch (e) {
      K.toast(e.message || "That did not work", "err");
      return null;
    }
  }

  function startPolling() {
    if (S.poll) return;
    S.poll = setInterval(async () => {
      if (!ROOT || !ROOT.isConnected) { stopPolling(); return; }
      try {
        const r = await CTX.api("/api/desk/seo/aeo/job", { fresh: true });
        const j = r.job || {};
        S.data.job = j;
        if (j.state !== "running") {
          stopPolling();
          await load();
          S.tab = "answers";
          K.toast(j.state === "done" ? `Run finished. ${j.message || ""}` : (j.message || "The run stopped."), j.state === "done" ? "ok" : "warn");
        }
        draw();
      } catch (e) { /* keep polling; the server may be busy */ }
    }, 3000);
  }
  function stopPolling() { if (S.poll) { clearInterval(S.poll); S.poll = null; } }

  // ---------------------------------------------------------------- header

  function presenceLine(d) {
    const p = d.presence || {};
    const where = p.mode === "omnichannel"
      ? `Online and in store: ${(p.cities || []).join(", ")}${(p.areas || []).length ? ` (${p.areas.join(", ")})` : ""}`
      : `Online only${p.country ? `, selling in ${p.country}` : ""}`;
    return h("div", { class: "ab-pres" },
      h("span", { class: "ab-pres-k" }, "Where you sell"),
      h("b", null, where),
      h("span", { class: "ab-sub" }, p.auto ? "read from your Brand Brain" : "set by you"),
      h("button", { type: "button", class: "btn text sm", onclick: () => { S.presenceOpen = !S.presenceOpen; draw(); } }, S.presenceOpen ? "Close" : "Change"));
  }

  function presenceEditor(d) {
    const p = d.presence || {};
    let mode = p.mode || "online";
    const cities = h("input", { class: "field sm", type: "text", value: (p.cities || []).join(", "), placeholder: "Cities with a store, comma separated" });
    const areas = h("input", { class: "field sm", type: "text", value: (p.areas || []).join(", "), placeholder: "Street or area, optional" });
    const country = h("input", { class: "field sm", type: "text", value: p.country || "", placeholder: "Country you sell in" });
    const seg = K.seg([{ value: "online", label: "Online only" }, { value: "omnichannel", label: "Online + stores" }], mode, (v) => { mode = v; box.dataset.mode = v; });
    const box = h("div", { class: "ab-pres-ed", dataset: { mode } },
      h("p", { class: "ab-sub" }, "Online-only brands get delivery, payment and 'best online store' questions. Brands with a shop also get city questions like 'best jeweller in <city>', which are the closest to a sale."),
      seg.el,
      h("div", { class: "ab-pres-grid" },
        h("label", { class: "ab-fl" }, "Store cities", cities),
        h("label", { class: "ab-fl" }, "Street or area", areas),
        h("label", { class: "ab-fl" }, "Country", country)),
      (p.evidence || []).length ? h("div", { class: "ab-ev" }, h("small", null, "What we read"), ...(p.evidence || []).map((e) => h("div", null, noDash(e)))) : null,
      h("div", { class: "ab-row" },
        h("button", { type: "button", class: "btn primary sm", onclick: async () => {
          const r = await act("/api/desk/seo/aeo/presence", { mode, cities: cities.value, areas: areas.value, country: country.value }, "Saved. Rebuild the list to use it.");
          if (r) { S.presenceOpen = false; draw(); }
        } }, "Save"),
        h("button", { type: "button", class: "btn text sm", onclick: () => act("/api/desk/seo/aeo/presence", { reset: true }, "Back to what the Brand Brain says.") }, "Use the Brand Brain")));
    return box;
  }

  function header(d) {
    const pe = d.per_engine || {};
    const engs = Object.keys(pe);
    const named = engs.map((e) => `${ENGINE_SHORT[e]} ${pe[e].named_pct}%`).join(" · ");
    const value = engs.length ? Math.round(engs.reduce((a, e) => a + pe[e].value_share, 0) / engs.length) : null;
    let say;
    if (!d.neutral_count) say = "Build the question list to start.";
    else if (!engs.length) say = `${d.neutral_count} questions ready across five stages. Ask them on the AIs to see who gets named.`;
    else say = `Named in ${named} of answers. Weighted by how close each question is to a sale, you hold ${value}% of the value.`;
    return h("div", { class: "ab-head" },
      h("div", { class: "ab-head-l" },
        h("div", { class: "ab-say" }, say),
        presenceLine(d),
        S.presenceOpen ? presenceEditor(d) : null),
      h("div", { class: "ab-stats" },
        ...(d.stages || []).map((s) => {
          const b = (d.by_stage || {})[s.id] || {};
          return h("div", { class: "ab-stat", title: s.hint },
            h("small", null, `${s.funnel} · ${s.label}`),
            h("b", null, String(b.questions || 0)),
            h("span", { class: "ab-sub" }, b.answers ? `named in ${b.named}/${b.answers}` : "not asked yet"));
        })));
  }

  // ---------------------------------------------------------------- run bar

  function runBar(d) {
    const j = d.job || {};
    const engines = d.engines || [];
    if (j.state === "running") {
      const pct = j.total ? Math.round((100 * j.done) / j.total) : 0;
      return h("div", { class: "ab-run" },
        h("div", { class: "ab-run-l" },
          h("b", null, `Asking ${j.total / Math.max(1, (j.engines || []).length)} questions on ${(j.engines || []).map((e) => ENGINE_SHORT[e]).join(", ")}`),
          h("span", { class: "ab-sub" }, `${j.done} of ${j.total} answers back. Claude answers take a minute or two each; you can leave this screen.`)),
        h("div", { class: "ab-prog" }, h("i", { style: { width: `${pct}%` } })),
        h("div", { class: "ab-run-eng" }, ...Object.entries(j.by_engine || {}).map(([e, v]) =>
          h("span", { class: "ab-chip", title: v.first_error || "" }, `${ENGINE_SHORT[e]} ${v.done}/${v.total}${v.errors ? `, ${v.errors} failed` : ""}`))),
        ...Object.entries(j.by_engine || {}).filter(([, v]) => v.first_error).map(([e, v]) => h("div", { class: "ab-sub ab-err ab-full" }, `${ENGINE_SHORT[e]}: ${errText(v.first_error)}`)));
    }
    const on = engines.filter((e) => S.engines[e.id] && e.ready);
    const nq = (d.queries || []).filter((q) => q.enabled !== false).length;
    return h("div", { class: "ab-run" },
      h("div", { class: "ab-run-l" },
        h("b", null, "Ask the AIs"),
        h("span", { class: "ab-sub" }, d.last_run_at ? `Last run ${when(d.last_run_at)}.` : "Not run yet."),
        j.state && j.state !== "running" && (j.skipped || []).length ? h("span", { class: "ab-sub" }, `Skipped last time: ${(j.skipped || []).map((e) => ENGINE_SHORT[e]).join(", ")}.`) : null,
        ...Object.entries(j.by_engine || {}).filter(([, v]) => v.errors && j.state !== "running").map(([e, v]) =>
          h("span", { class: "ab-sub ab-err" }, `${ENGINE_SHORT[e]}: ${v.errors} of ${v.total} failed last run. ${errText(v.first_error || "")} It starts unticked until that is fixed.`))),
      h("div", { class: "ab-engs" }, ...engines.map((e) => h("label", { class: ["ab-eng", !e.ready && "off"], title: e.ready ? `Runs on ${e.how}` : e.missing },
        h("input", { type: "checkbox", checked: S.engines[e.id] && e.ready, disabled: !e.ready, onchange: (ev) => { S.engines[e.id] = ev.target.checked; draw(); } }),
        h("span", null, e.name),
        h("small", null, e.ready ? e.how : "needs set-up")))),
      h("button", {
        type: "button", class: "btn primary", disabled: !on.length || !nq || S.busy === "run",
        onclick: async () => {
          S.busy = "run"; draw();
          try {
            const r = await CTX.api("/api/desk/seo/aeo/run", { method: "POST", body: { engines: on.map((e) => e.id) } });
            S.data.job = r.job; startPolling();
            K.toast(`Started: ${nq} questions on ${on.map((e) => e.name).join(", ")}.`, "ok");
          } catch (e) { K.toast(e.message || "Could not start", "err"); }
          S.busy = ""; draw();
        },
      }, `Ask ${nq} questions on ${on.length} AI${on.length === 1 ? "" : "s"}`),
      engines.some((e) => !e.ready) ? h("div", { class: "ab-sub ab-full" }, ...engines.filter((e) => !e.ready).map((e) => h("div", null, `${e.name}: ${e.missing}`))) : null);
  }

  // ---------------------------------------------------------------- questions tab

  function valueBadge(q) {
    const v = q.value || 0;
    return h("span", { class: ["ab-val", v >= 85 ? "hi" : v >= 55 ? "mid" : "lo"], title: `Value ${v} of 100: ${(q.value_why || []).join("; ")}` }, String(v));
  }

  function qCard(d, q) {
    if (S.editId === q.id) {
      const inp = h("input", { class: "field sm", type: "text", value: S.editText, oninput: (e) => { S.editText = e.target.value; } });
      setTimeout(() => inp.focus(), 0);
      const save = () => act("/api/desk/seo/aeo/query", { action: "edit", id: q.id, query: S.editText }, "Saved.").then((r) => { if (r) { S.editId = ""; draw(); } });
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter") save(); if (e.key === "Escape") { S.editId = ""; draw(); } });
      return h("div", { class: "ab-q edit" }, inp,
        h("div", { class: "ab-row" },
          h("button", { type: "button", class: "btn primary sm", onclick: save }, "Save"),
          h("button", { type: "button", class: "btn text sm", onclick: () => { S.editId = ""; draw(); } }, "Cancel")));
    }
    const stageSel = h("select", { class: "field sm ab-stsel", "aria-label": "Move to stage", onchange: (e) => act("/api/desk/seo/aeo/query", { action: "stage", id: q.id, stage: e.target.value }, "Moved.") },
      ...(d.stages || []).map((s) => h("option", { value: s.id, selected: s.id === q.stage }, s.label)));
    return h("div", { class: ["ab-q", q.enabled === false && "off", q.kind === "branded" && "br"] },
      h("div", { class: "ab-q-top" },
        valueBadge(q),
        h("span", { class: "ab-q-t" }, q.query)),
      h("div", { class: "ab-q-tags" },
        q.local ? h("span", { class: "ab-tag loc" }, "local") : null,
        q.kind === "branded" ? h("span", { class: "ab-tag" }, "names you: facts check only") : null,
        q.custom ? h("span", { class: "ab-tag" }, "yours") : null,
        h("span", { class: "grow" }),
        stageSel,
        h("button", { type: "button", class: "ab-ic", title: q.enabled === false ? "Turn on" : "Turn off", onclick: () => act("/api/desk/seo/aeo/query", { action: "toggle", id: q.id }) }, q.enabled === false ? "Off" : "On"),
        h("button", { type: "button", class: "ab-ic", title: "Edit", onclick: () => { S.editId = q.id; S.editText = q.query; draw(); } }, "Edit"),
        h("button", { type: "button", class: "ab-ic del", title: "Delete", onclick: () => act("/api/desk/seo/aeo/query", { action: "delete", id: q.id }, "Deleted.") }, "×")));
  }

  function questionsTab(d) {
    const qs = d.queries || [];
    const countSeg = K.seg((d.plan_counts || [10, 30, 50]).map((n) => ({ value: String(n), label: String(n) })), String(d.plan_count || 30), (v) => { S.planCount = Number(v); });
    const add = h("input", { class: "field sm", type: "text", placeholder: "Add your own question, the way a shopper would type it", value: S.newText, oninput: (e) => { S.newText = e.target.value; } });
    const addSt = h("select", { class: "field sm", "aria-label": "Stage for the new question", onchange: (e) => { S.newStage = e.target.value; } },
      h("option", { value: "" }, "Stage: guess for me"), ...(d.stages || []).map((s) => h("option", { value: s.id, selected: S.newStage === s.id }, s.label)));
    const doAdd = () => act("/api/desk/seo/aeo/query", { action: "add", query: S.newText, stage: S.newStage }, "Added.").then((r) => { if (r) { S.newText = ""; draw(); } });
    add.addEventListener("keydown", (e) => { if (e.key === "Enter") doAdd(); });
    const tools = h("div", { class: "ab-tools" },
      h("div", { class: "ab-row" },
        h("span", { class: "ab-sub" }, "How many questions"), countSeg.el,
        h("button", {
          type: "button", class: "btn sm", disabled: S.busy === "plan",
          onclick: async () => {
            const n = S.planCount || d.plan_count || 30;
            S.busy = "plan"; draw();
            await act("/api/desk/seo/aeo/plan", { count: n }, (r) => `Built ${r.neutral_count} questions. Your own questions were kept.`);
            S.busy = ""; draw();
          },
        }, qs.length ? "Rebuild the list" : "Build the list")),
      h("div", { class: "ab-row ab-add" }, add, addSt, h("button", { type: "button", class: "btn sm", onclick: doAdd }, "Add")));
    const branded = qs.filter((q) => q.kind === "branded");
    const cols = (d.stages || []).map((s) => {
      const items = qs.filter((q) => q.stage === s.id && q.kind !== "branded").sort((a, b) => (b.value || 0) - (a.value || 0));
      return h("div", { class: "ab-col" },
        h("div", { class: "ab-col-h" },
          h("small", null, `${s.funnel} of funnel`),
          h("b", null, s.label),
          h("span", { class: "ab-sub" }, s.hint),
          h("span", { class: "ab-col-n" }, `${items.filter((q) => q.kind !== "branded").length}`)),
        h("div", { class: "ab-col-b" }, ...(items.length ? items.map((q) => qCard(d, q)) : [h("div", { class: "ab-sub ab-empty" }, "No questions here.")])));
    });
    const brandRow = branded.length ? h("details", { class: "ab-branded" },
      h("summary", null, `Questions that name you (${branded.length}): checked for wrong facts, left out of every rate`),
      h("div", { class: "ab-branded-b" }, ...branded.map((q) => qCard(d, q)))) : null;
    return h("div", { class: "ab-stack" }, tools, h("div", { class: "ab-board" }, ...cols), brandRow,
      h("p", { class: "ab-sub" }, "Value is 1 to 100: the stage sets the base (ready to buy 80, has a problem 16), and a store city, a price, a rival's name, a best-selling product or a high-ticket occasion move it up. It ranks closeness to a sale, not search volume. Hover a number to see why."));
  }

  // ---------------------------------------------------------------- answers tab

  function verdict(cell) {
    if (!cell) return { text: "Not asked", cls: "na" };
    if (cell.status !== "measured") return { text: cell.status === "error" ? "Failed" : "Not run", cls: "na" };
    if (cell.named) return { text: cell.rank ? `Named #${cell.rank}` : "Named", cls: "hit" };
    return { text: "Not named", cls: "miss" };
  }

  function marked(text, names) {
    const list = (names || []).filter(Boolean).map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    if (!list.length) return [text];
    const rx = new RegExp(`(${list.join("|")})`, "gi");
    return String(text).split(rx).map((part, i) => (i % 2 ? h("mark", null, part) : part));
  }

  function answersTab(d) {
    const rows = (d.grid || []).filter((r) => r.kind !== "branded")
      .filter((r) => S.stageFilter === "all" || r.stage === S.stageFilter)
      .filter((r) => !S.missingOnly || Object.values(r.cells).some((c) => c.status === "measured" && !c.named))
      .sort((a, b) => (b.value || 0) - (a.value || 0));
    if (!(d.grid || []).some((r) => Object.keys(r.cells || {}).length)) {
      return h("div", { class: "ab-empty-big" }, h("b", null, "No answers yet"), h("p", { class: "ab-sub" }, "Ask the questions on the AIs above. Answers show here side by side."));
    }
    if (!rows.find((r) => r.id === S.qSel)) S.qSel = rows.length ? rows[0].id : "";
    const sel = rows.find((r) => r.id === S.qSel);
    const filt = h("div", { class: "ab-row" },
      K.seg([{ value: "all", label: "All stages" }, ...(d.stages || []).map((s) => ({ value: s.id, label: s.label }))], S.stageFilter, (v) => { S.stageFilter = v; draw(); }).el,
      h("label", { class: "ab-chk" }, h("input", { type: "checkbox", checked: S.missingOnly, onchange: (e) => { S.missingOnly = e.target.checked; draw(); } }), "Only where an AI left you out"));
    const list = h("div", { class: "ab-qlist", role: "listbox", "aria-label": "Questions" }, ...rows.map((r) => h("button", {
      type: "button", class: ["ab-qi", r.id === S.qSel && "on"], role: "option", "aria-selected": r.id === S.qSel ? "true" : "false",
      onclick: () => { S.qSel = r.id; draw(); },
    },
      h("span", { class: "ab-qi-t" }, r.query),
      h("span", { class: "ab-qi-m" },
        h("span", { class: "ab-sub" }, stageOf(d, r.stage).label), h("span", { class: "grow" }),
        ...["openai", "gemini", "claude"].map((e) => { const v = verdict(r.cells[e]); return h("i", { class: ["ab-dot", v.cls], title: `${ENGINE_SHORT[e]}: ${v.text}` }); })))));
    const detail = sel ? h("div", { class: "ab-cmp" },
      h("div", { class: "ab-cmp-h" }, h("b", null, sel.query), h("span", { class: "ab-sub" }, `${stageOf(d, sel.stage).label} · value ${sel.value}`)),
      h("div", { class: "ab-cols3" }, ...["openai", "gemini", "claude"].map((e) => {
        const c = sel.cells[e];
        const v = verdict(c);
        return h("div", { class: "ab-ans" },
          h("div", { class: "ab-ans-h" }, h("b", null, ENGINE_SHORT[e]), h("span", { class: ["ab-verd", v.cls] }, v.text)),
          !c || c.status !== "measured" ? h("p", { class: "ab-sub" }, c && c.error ? errText(c.error) : "This AI was not asked this question.") : h("div", { class: "ab-ans-b" },
            (c.named_in_order || []).length ? h("div", { class: "ab-names" }, h("small", null, "Named, in order"),
              h("ol", null, ...c.named_in_order.map((n) => h("li", { class: n.toLowerCase() === String(d.brand || "").toLowerCase() ? "me" : "" }, n)))) : null,
            h("div", { class: "ab-text" }, ...marked(plain(noDash(c.answer)), [d.brand, ...(c.rivals || [])])),
            (c.sources || []).length ? h("div", { class: "ab-srcs" }, h("small", null, `Pages it used (${c.sources.length})`),
              ...c.sources.map((s) => h("a", { href: s.url, target: "_blank", rel: "noopener noreferrer", title: s.title || s.url }, s.site || s.url))) : h("div", { class: "ab-sub" }, "No pages cited."),
            h("div", { class: "ab-sub" }, `Asked ${when(c.at)}`)));
      }))) : null;
    return h("div", { class: "ab-stack" }, filt, h("div", { class: "ab-split" }, list, detail));
  }

  // ---------------------------------------------------------------- sites tab

  function sitesTab(d) {
    const src = d.sources || {};
    const all = src.sites || [];
    if (!all.length) {
      return h("div", { class: "ab-empty-big" }, h("b", null, "No sources yet"), h("p", { class: "ab-sub" }, "After a run, every page the AIs cited is grouped by site here, ranked by the value of the questions it controls where you are missing."));
    }
    const kinds = ["all", ...Object.keys(src.by_kind || {})];
    const top = src.shown_top || all.length;
    const sites = S.siteKind === "all" ? all.slice(0, top) : all.filter((s) => s.kind === S.siteKind);
    const kindName = (k) => (src.kind_labels || {})[k] || (all.find((s) => s.kind === k) || {}).kind_label || k;
    const kindSeg = K.seg(kinds.map((k) => ({ value: k, label: k === "all" ? `Top ${top} of ${src.site_count || all.length}` : `${kindName(k)} (${src.by_kind[k]})` })), S.siteKind, (v) => { S.siteKind = v; draw(); });
    const total = S.siteKind === "all" ? (src.site_count || all.length) : (src.by_kind || {})[S.siteKind] || sites.length;
    const more = sites.length < total ? h("p", { class: "ab-sub" }, `Showing the top ${sites.length} of ${total} by reach.`) : null;
    const stIds = (d.stages || []).map((s) => s.id);
    const maxScore = Math.max(1, ...sites.map((s) => s.score));
    const table = h("div", { class: "ab-sites" },
      h("div", { class: "ab-site hd" }, h("span", null, "#"), h("span", null, "Site"), h("span", null, "Reach"), h("span", null, "Questions (you missing)"),
        h("span", { class: "ab-heat-h" }, ...(d.stages || []).map((s) => h("i", { title: s.label }, SHORT_STAGE[s.id] || s.label.split(" ")[0]))), h("span", null, "AIs"), h("span", null, "Move")),
      ...sites.map((s, i) => {
        const open = S.siteOpen === s.site;
        const row = h("button", { type: "button", class: ["ab-site", !s.reachable && "dim", open && "on"], "aria-expanded": open ? "true" : "false", onclick: () => { S.siteOpen = open ? "" : s.site; draw(); } },
          h("span", { class: "ab-rank" }, String(i + 1)),
          h("span", { class: "ab-site-n" }, h("b", null, s.site), h("small", null, s.kind_label)),
          h("span", { class: "ab-reach" }, h("i", { style: { width: `${Math.round((100 * s.score) / maxScore)}%` } }), h("em", null, String(s.score))),
          h("span", null, `${s.query_count} (${s.missing_count})`),
          h("span", { class: "ab-heat" }, ...stIds.map((st) => { const n = (s.stages || {})[st] || 0; return h("i", { class: `l${Math.min(3, n)}`, title: `${stageOf(d, st).label}: ${n}` }, n ? String(n) : ""); })),
          h("span", { class: "ab-eng-dots" }, ...["openai", "gemini", "claude"].map((e) => h("i", { class: (s.engines || []).includes(e) ? "on" : "", title: ENGINE_SHORT[e] }, ENGINE_DOT[e]))),
          h("span", { class: "ab-move" }, s.reachable ? s.kind_label === "Publisher or blog" ? "Pitch" : "Act" : "Skip"));
        const more = open ? h("div", { class: "ab-site-more" },
          h("p", null, noDash(s.action)),
          s.rivals.length ? h("p", { class: "ab-sub" }, `Named in answers that use this site: ${s.rivals.join(", ")}`) : null,
          h("div", { class: "ab-two" },
            h("div", null, h("small", null, "Questions where it is cited"),
              h("ul", null, ...s.queries.map((q) => h("li", null, h("span", { class: ["ab-verd", q.you_named ? "hit" : "miss"] }, q.you_named ? "You named" : "You missing"), ` ${q.query} `, h("span", { class: "ab-sub" }, `(value ${q.value}, ${q.engines.map((e) => ENGINE_SHORT[e]).join(", ")})`))))),
            h("div", null, h("small", null, "Pages cited"),
              h("ul", null, ...(s.urls.length ? s.urls.map((u) => h("li", null, h("a", { href: u.url, target: "_blank", rel: "noopener noreferrer" }, u.title || u.url))) : [h("li", { class: "ab-sub" }, "Gemini hides the exact page behind a Google link.")]))))) : null;
        return h("div", { class: "ab-site-wrap" }, row, more);
      }));
    const threads = (src.threads || []).length ? K.card({ title: "Threads the AIs already read", sub: "Answer here with a useful, disclosed reply. No link needed.", span: 12,
      body: h("ul", { class: "ab-threads" }, ...src.threads.map((t) => h("li", null, h("a", { href: t.url, target: "_blank", rel: "noopener noreferrer" }, t.title || t.url)))) }) : null;
    return h("div", { class: "ab-stack" },
      h("p", { class: "ab-sub" }, `${src.site_count} sites cited across all answers. Reach = the value of each question the site shows up in, counted more when two or three AIs use it, and much less where you are already named. Rivals' sites, your own site and encyclopedias sink to the bottom.`),
      kindSeg.el, table, more, threads);
  }

  // ---------------------------------------------------------------- draw

  function draw() {
    const d = S.data;
    if (!d || !ROOT) return;
    const tabs = K.seg([
      { value: "questions", label: `Questions (${d.neutral_count || 0})` },
      { value: "answers", label: "Answers side by side" },
      { value: "sites", label: `Sites to reach (${(d.sources || {}).site_count || 0})` },
    ], S.tab, (v) => { S.tab = v; draw(); });
    let body;
    if (S.tab === "answers") body = answersTab(d);
    else if (S.tab === "sites") body = sitesTab(d);
    else body = questionsTab(d);
    ROOT.replaceChildren(h("div", { class: "ab-wrap" }, header(d), runBar(d), h("div", { class: "ab-bar" }, tabs.el), body));
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try { await load(); } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load the AEO board", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "seo-aeo-board", label: "AEO Query Board", icon: ICON, render, about: ABOUT.body,
    keywords: "aeo query board economically valuable questions funnel stage intent chatgpt gemini claude side by side sources outreach sites to reach local city",
  });
})();
