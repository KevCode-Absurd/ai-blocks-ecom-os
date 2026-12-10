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
    body: "The questions shoppers ask AI before they buy, sorted by how close each one is to a sale. Ask them on ChatGPT, Gemini and Claude at once, read the answers side by side, see how you rank against rivals and what the AIs say about you, pitch the sites they lean on, track campaigns, check that shopping agents can read your product facts, and rerun every week.",
  };
  const ENGINE_SHORT = { openai: "ChatGPT", gemini: "Gemini", claude: "Claude" };
  const ENGINE_DOT = { openai: "GPT", gemini: "Gem", claude: "Cl" };

  const S = {
    data: null, token: 0, tab: "questions", busy: "", stageFilter: "all", missingOnly: false,
    editId: "", editText: "", newText: "", newStage: "", engines: { openai: true, gemini: true, claude: true },
    qSel: "", siteOpen: "", siteKind: "all", poll: null, presenceOpen: false,
    ins: null, tone: "all", pitchEdit: {}, pitchOpen: "", cmpSel: new Set(), cmpName: "",
    geoUrl: "", geoQ: "", geoQuotes: "", geoRes: null,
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

  async function loadIns() {
    try { S.ins = await CTX.api("/api/desk/seo/aeo/insights", { fresh: true }); } catch (e) { S.ins = S.ins || null; }
  }

  async function load() {
    const [board] = await Promise.all([CTX.api("/api/desk/seo/aeo/board", { fresh: true }), loadIns()]);
    S.data = board;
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
      engines.some((e) => !e.ready) ? h("div", { class: "ab-sub ab-full" }, ...engines.filter((e) => !e.ready).map((e) => h("div", null, `${e.name}: ${e.missing}`))) : null,
      S.ins ? weeklyLine() : null);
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
          h("span", { class: "ab-move" }, s.reachable ? (((S.ins && S.ins.pitches) || []).find((p) => p.site === s.site) || {}).status ? PITCH_LABEL[((S.ins.pitches || []).find((p) => p.site === s.site)).status] : s.kind_label === "Publisher or blog" ? "Pitch" : "Act" : "Skip"));
        const pitched = ((S.ins && S.ins.pitches) || []).find((p) => p.site === s.site);
        const more = open ? h("div", { class: "ab-site-more" },
          h("p", null, noDash(s.action)),
          s.reachable ? h("div", { class: "ab-row" },
            pitched ? h("button", { type: "button", class: "btn sm", onclick: () => { S.tab = "outreach"; S.pitchOpen = s.site; draw(); } }, `Pitch: ${PITCH_LABEL[pitched.status] || pitched.status}. Open it`)
              : h("button", { type: "button", class: "btn sm primary", onclick: () => actIns("/api/desk/seo/aeo/pitch", { site: s.site }, "Pitch drafted. It is on the Outreach tab.").then((r) => { if (r) { S.tab = "outreach"; S.pitchOpen = s.site; draw(); } }) }, "Draft a pitch"),
            h("span", { class: "ab-sub" }, "A draft from your Brand Brain facts and the questions this site shapes. You send it yourself.")) : null,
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

  // ---------------------------------------------------------------- insights (PRD 24): moves, rivals, voice, outreach, campaigns, agents, changes

  const PITCH_LABEL = { drafted: "Drafted", sent: "Sent", replied: "Replied", won: "Won", dropped: "Dropped" };
  const TONE_LABEL = { praise: "Praise", concern: "Concern", neutral: "Neutral" };
  const pct = (v) => (v === null || v === undefined ? "n/a" : `${v}%`);
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); K.toast("Copied.", "ok"); } catch (e) { K.toast("Could not copy. Select the text and copy it.", "warn"); }
  }
  async function actIns(path, body, okMsg) {
    try {
      const res = await CTX.api(path, { method: "POST", body });
      await loadIns();
      if (okMsg) K.toast(typeof okMsg === "function" ? okMsg(res) : okMsg, "ok");
      draw();
      return res;
    } catch (e) { K.toast(e.message || "That did not work", "err"); return null; }
  }

  function movesStrip() {
    const mv = (S.ins && S.ins.moves) || [];
    if (!mv.length) return null;
    return h("div", { class: "ab-moves" },
      h("div", { class: "ab-moves-h" }, h("b", null, "Next moves"), h("span", { class: "ab-sub" }, "Ranked by the money at stake in the questions each one touches.")),
      h("div", { class: "ab-moves-l" }, ...mv.map((m, i) => h("button", {
        type: "button", class: "ab-move-c",
        onclick: () => { S.tab = m.go.tab; if (m.go.site) S.siteOpen = m.go.site; draw(); },
      }, h("span", { class: "ab-move-n" }, String(i + 1)), h("span", { class: "ab-move-t" }, h("b", null, noDash(m.title)), h("span", { class: "ab-sub" }, noDash(m.why)))))));
  }

  function weeklyLine() {
    const w = (S.ins && S.ins.weekly) || {};
    const days = [["mon", "Monday"], ["tue", "Tuesday"], ["wed", "Wednesday"], ["thu", "Thursday"], ["fri", "Friday"], ["sat", "Saturday"], ["sun", "Sunday"]];
    return h("div", { class: "ab-weekly ab-full" },
      h("label", { class: "ab-chk" }, h("input", { type: "checkbox", checked: !!w.on, onchange: (e) => actIns("/api/desk/seo/aeo/weekly", { on: e.target.checked, weekday: w.weekday || "mon", engines: w.engines }, e.target.checked ? "Weekly rerun is on." : "Weekly rerun is off.") }), "Ask again every week"),
      h("select", { class: "field sm", "aria-label": "Day of the weekly rerun", disabled: !w.on, onchange: (e) => actIns("/api/desk/seo/aeo/weekly", { on: true, weekday: e.target.value, engines: w.engines }, "Saved.") },
        ...days.map(([v, l]) => h("option", { value: v, selected: (w.weekday || "mon") === v }, l))),
      h("span", { class: "ab-sub" }, "Runs in the background after 6 a.m. while the app is open. What changed goes into your 9 a.m. brief. An AI that failed every answer last time is skipped."));
  }

  function rivalsTab() {
    const r = (S.ins && S.ins.rivals) || {};
    const brands = r.brands || [];
    if (!r.answers) return h("div", { class: "ab-empty-big" }, h("b", null, "No answers yet"), h("p", { class: "ab-sub" }, "After a run, you and each rival are ranked by how often the AIs name you and pick you first."));
    const max = Math.max(1, ...brands.map((b) => b.named_pct));
    const engs = ["openai", "gemini", "claude"];
    const table = h("div", { class: "ab-riv" },
      h("div", { class: "ab-riv-r hd" }, h("span", null, "#"), h("span", null, "Brand"), h("span", null, "Picked first"), h("span", null, "Named"), h("span", null, "Value share"), h("span", { title: "Position-weighted share of the answer's words in sentences naming the brand (the KDD 2024 GEO study's measure)" }, "Share of answer"), ...engs.map((e) => h("span", null, ENGINE_SHORT[e]))),
      ...brands.map((b, i) => h("div", { class: ["ab-riv-r", b.you && "me"] },
        h("span", { class: "ab-rank" }, String(i + 1)),
        h("span", { class: "ab-riv-n" }, h("b", null, b.name), b.you ? h("small", null, "You") : null),
        h("span", { class: "ab-reach" }, h("i", { style: { width: `${Math.round((100 * b.first_pct) / max)}%` } }), h("em", null, `${b.first_pct}%`)),
        h("span", { class: "ab-reach lt" }, h("i", { style: { width: `${Math.round((100 * b.named_pct) / max)}%` } }), h("em", null, `${b.named_pct}%`)),
        h("span", null, `${b.value_pct}%`),
        h("span", null, `${b.answer_share_pct ?? 0}%`),
        ...engs.map((e) => { const v = b.by_engine[e] || {}; return h("span", { class: "ab-sub", title: `${ENGINE_SHORT[e]}: named in ${v.named} of ${v.asked}, first in ${v.first}` }, v.asked ? `${Math.round((100 * v.named) / v.asked)}% / ${Math.round((100 * v.first) / v.asked)}%` : "n/a"); }))));
    const stages = S.data.stages || [];
    const stageGrid = h("div", { class: "ab-riv-st" },
      h("div", { class: "ab-riv-sr hd" }, h("span", null, "Brand"), ...stages.map((s) => h("span", { title: s.label }, SHORT_STAGE[s.id] || s.label))),
      ...brands.map((b) => h("div", { class: ["ab-riv-sr", b.you && "me"] }, h("span", null, b.name),
        ...stages.map((s) => { const v = b.by_stage[s.id] || {}; const p = v.asked ? Math.round((100 * v.named) / v.asked) : 0; return h("i", { class: `l${p >= 40 ? 3 : p >= 20 ? 2 : p > 0 ? 1 : 0}`, title: `${s.label}: named in ${v.named} of ${v.asked}` }, v.asked ? `${p}%` : ""); }))));
    const disc = (r.discovered || []).length ? K.card({ title: "Other brands the AIs keep naming", sub: "Track one to rank it here next to you.", span: 12,
      body: h("div", { class: "ab-row" }, ...r.discovered.map((x) => h("button", { type: "button", class: "ab-ic", onclick: () => actIns("/api/desk/seo/aeo/rival", { name: x.name }, `Now tracking ${x.name}.`) }, `+ ${x.name} (${x.answers})`))) }) : null;
    const extra = (S.ins.extra_rivals || []).length ? h("div", { class: "ab-row" }, h("span", { class: "ab-sub" }, "You added:"), ...S.ins.extra_rivals.map((n) => h("button", { type: "button", class: "ab-ic del", title: "Stop tracking", onclick: () => actIns("/api/desk/seo/aeo/rival", { name: n, remove: true }, `Stopped tracking ${n}.`) }, `${n} x`))) : null;
    const me = brands.find((b) => b.you) || {};
    return h("div", { class: "ab-stack" },
      h("p", { class: "ab-say sm" }, `You rank ${r.rank || "n/a"} of ${r.of} brands. Picked first in ${me.first_pct || 0}% of ${r.answers} answers, named in ${me.named_pct || 0}%.`),
      h("p", { class: "ab-sub" }, "Picked first = the first brand the answer names. Value share = the share of question value where the brand is named. Share of answer = how much of each answer's words sit in sentences naming the brand, with early sentences counting more (the measure from the KDD 2024 GEO study). Per AI: named % / first %. Questions that name you are left out."),
      table, h("small", { class: "ab-cap" }, "Named, by stage"), stageGrid, extra, disc);
  }

  function voiceTab() {
    const v = (S.ins && S.ins.voice) || {};
    const lines = (v.lines || []).filter((l) => S.tone === "all" || l.tone === S.tone);
    const seg = K.seg([{ value: "all", label: `All (${(v.lines || []).length})` }, { value: "concern", label: `Concern (${v.concern || 0})` }, { value: "praise", label: `Praise (${v.praise || 0})` }, { value: "neutral", label: `Neutral (${v.neutral || 0})` }], S.tone, (x) => { S.tone = x; draw(); });
    const wrong = (v.wrong_facts || []).length ? K.card({ title: `Wrong facts the AIs repeat (${v.wrong_facts.length})`, sub: "Fix the page the AI reads, then rerun. Details on the AEO / GEO tab.", span: 12,
      body: h("ul", { class: "ab-wf" }, ...v.wrong_facts.map((w) => h("li", null, h("b", null, noDash(w.claim || "")), w.truth ? h("span", { class: "ab-sub" }, ` Truth: ${noDash(w.truth)}`) : null, h("span", { class: "ab-sub" }, ` (${ENGINE_SHORT[w.engine] || w.engine || ""})`)))) }) : null;
    return h("div", { class: "ab-stack" },
      h("p", { class: "ab-sub" }, "Every sentence where an AI names you. Tone is a plain word check (praise words vs concern words), so read the sentence before acting on it."),
      seg.el, wrong,
      lines.length ? h("div", { class: "ab-voice" }, ...lines.map((l) => h("div", { class: ["ab-vl", l.tone] },
        h("div", { class: "ab-row" }, h("span", { class: ["ab-tone", l.tone] }, TONE_LABEL[l.tone]), h("span", { class: "ab-sub" }, `${ENGINE_SHORT[l.engine]} · ${stageOf(S.data, l.stage).label}`)),
        h("p", null, noDash(plain(l.text))), h("span", { class: "ab-sub" }, `Asked: ${l.query}`))))
        : h("div", { class: "ab-empty-big" }, h("b", null, "Nothing here yet"), h("p", { class: "ab-sub" }, "No answer has named you in this tone.")));
  }

  function pitchEditor(p) {
    const st = S.pitchEdit[p.site] || (S.pitchEdit[p.site] = { subject: p.subject, body: p.body, contact: p.contact_name, email: p.contact_email });
    return h("div", { class: "ab-pitch-ed" },
      h("div", { class: "ab-pres-grid" },
        h("label", { class: "ab-fl" }, "Contact name", h("input", { class: "field sm", value: st.contact || "", oninput: (e) => { st.contact = e.target.value; } })),
        h("label", { class: "ab-fl" }, "Contact email", h("input", { class: "field sm", value: st.email || "", oninput: (e) => { st.email = e.target.value; } }))),
      h("label", { class: "ab-fl" }, "Subject", h("input", { class: "field sm", value: st.subject || "", oninput: (e) => { st.subject = e.target.value; } })),
      h("label", { class: "ab-fl" }, "Message", h("textarea", { class: "field", rows: 9, oninput: (e) => { st.body = e.target.value; } }, st.body || "")),
      h("div", { class: "ab-row" },
        h("button", { type: "button", class: "btn sm", onclick: () => actIns("/api/desk/seo/aeo/pitch/update", { site: p.site, subject: st.subject, body: st.body, contact: st.contact, email: st.email }, "Saved.") }, "Save"),
        h("button", { type: "button", class: "btn sm", onclick: () => copyText(`${st.subject}\n\n${st.body}`) }, "Copy to send"),
        h("span", { class: "ab-sub" }, "You send it from your own email. Nothing is sent from here.")));
  }

  function outreachTab() {
    const rows = (S.ins && S.ins.pitches) || [];
    const sts = (S.ins && S.ins.pitch_statuses) || Object.keys(PITCH_LABEL);
    if (!rows.length) {
      return h("div", { class: "ab-empty-big" }, h("b", null, "No pitches yet"), h("p", { class: "ab-sub" }, "Open a site on Sites to reach and press Draft a pitch. The draft uses your Brand Brain facts and the questions that site shapes. After you send it, each rerun checks whether answers that cite the site now name you."));
    }
    const count = (s) => rows.filter((r) => r.status === s).length;
    return h("div", { class: "ab-stack" },
      h("div", { class: "ab-row" }, ...sts.map((s) => h("span", { class: "ab-chip" }, `${PITCH_LABEL[s] || s} ${count(s)}`))),
      ...rows.map((p) => {
        const open = S.pitchOpen === p.site;
        const result = p.moved === null || p.moved === undefined ? (p.now.answers ? `Named in ${p.now.named} of ${p.now.answers} answers that cite it` : "Not cited in the latest answers")
          : p.moved > 0 ? `Working: named in ${p.moved} more answer${p.moved === 1 ? "" : "s"} that cite it than when you sent it` : p.moved < 0 ? `Named in ${-p.moved} fewer answers that cite it than when you sent it` : `No change yet in answers that cite it (${p.now.named} of ${p.now.answers})`;
        return h("div", { class: ["ab-pitch", open && "on"] },
          h("div", { class: "ab-row" },
            h("button", { type: "button", class: "ab-pitch-n", "aria-expanded": open ? "true" : "false", onclick: () => { S.pitchOpen = open ? "" : p.site; draw(); } }, h("b", null, p.site), h("span", { class: "ab-sub" }, p.subject ? ` ${p.subject}` : "")),
            h("span", { class: "grow" }),
            h("span", { class: ["ab-sub", p.moved > 0 && "ab-up"] }, result),
            h("select", { class: "field sm", "aria-label": `Status for ${p.site}`, onchange: (e) => actIns("/api/desk/seo/aeo/pitch/update", { site: p.site, status: e.target.value }, `${p.site}: ${PITCH_LABEL[e.target.value]}.`) },
              ...sts.map((s) => h("option", { value: s, selected: p.status === s }, PITCH_LABEL[s] || s)))),
          open ? pitchEditor(p) : null);
      }));
  }

  function campaignsTab(d) {
    const cs = (S.ins && S.ins.campaigns) || [];
    const qs = (d.queries || []).filter((q) => q.kind !== "branded").sort((a, b) => (b.value || 0) - (a.value || 0));
    const sel = S.cmpSel;
    const form = K.card({ title: "Start a campaign", sub: "Group the questions you are working on (a new page, a round of pitches, a listing). From the start date, the board compares how often you are named on them against the questions you left alone.", span: 12,
      body: h("div", { class: "ab-stack" },
        h("div", { class: "ab-row" },
          h("input", { class: "field sm", placeholder: "Campaign name, e.g. Gift guide pages", value: S.cmpName, oninput: (e) => { S.cmpName = e.target.value; } }),
          h("button", { type: "button", class: "btn sm primary", disabled: !sel.size, onclick: () => actIns("/api/desk/seo/aeo/campaign", { name: S.cmpName, query_ids: [...sel] }, "Campaign started.").then((r) => { if (r) { S.cmpName = ""; S.cmpSel = new Set(); draw(); } }) }, `Start with ${sel.size} question${sel.size === 1 ? "" : "s"}`)),
        h("div", { class: "ab-cmp-q" }, ...qs.map((q) => h("label", { class: "ab-chk" },
          h("input", { type: "checkbox", checked: sel.has(q.id), onchange: (e) => { if (e.target.checked) sel.add(q.id); else sel.delete(q.id); draw(); } }),
          valueBadge(q), h("span", null, q.query))))) });
    const list = cs.map((c) => {
      const s = c.stats || {}; const i = s.in || {}; const o = s.out || {};
      const gap = i.after && i.after.pct !== null && i.before && i.before.pct !== null ? i.after.pct - i.before.pct : null;
      return K.card({ title: c.name, sub: `Started ${when(c.start)} · ${(c.query_ids || []).length} questions`, span: 6,
        tools: h("button", { type: "button", class: "ab-ic del", onclick: () => { if (confirm(`Delete the campaign "${c.name}"? The answers stay.`)) actIns("/api/desk/seo/aeo/campaign", { id: c.id, delete: true }, "Deleted."); } }, "Delete"),
        body: h("div", { class: "ab-cmp-st" },
          h("div", null, h("small", null, "Campaign questions"), h("b", null, `${pct(i.before && i.before.pct)} → ${pct(i.after && i.after.pct)}`), h("span", { class: "ab-sub" }, `named before → after (${(i.after || {}).answers || 0} answers since)`)),
          h("div", null, h("small", null, "Questions left alone"), h("b", null, `${pct(o.before && o.before.pct)} → ${pct(o.after && o.after.pct)}`), h("span", { class: "ab-sub" }, "the same, for comparison")),
          h("p", { class: "ab-sub ab-full" }, gap === null ? "Needs a run after the start date." : `Campaign questions moved ${gap > 0 ? "+" : ""}${gap} points. Small groups move by chance; trust a gap that holds over two or three runs.`)) });
    });
    return h("div", { class: "ab-stack" }, form, cs.length ? h("div", { class: "k-grid" }, ...list) : null);
  }

  function agentsTab() {
    const a = (S.ins && S.ins.agent_ready) || {};
    const run = h("button", { type: "button", class: "btn sm primary", disabled: S.busy === "agents", onclick: async () => {
      S.busy = "agents"; draw();
      await actIns("/api/desk/seo/aeo/agents", {}, (r) => `Checked ${(r.pages || []).length} product pages: ${r.score} of 100.`);
      S.busy = ""; draw();
    } }, S.busy === "agents" ? "Reading product pages..." : a.checked_at ? "Check again" : "Check my product pages");
    const intro = h("p", { class: "ab-sub" }, "AI shopping agents (ChatGPT shopping, Gemini, Perplexity and the agents that buy for people) read price, stock, returns and shipping from the structured data on a product page, not from the words. This reads five product pages from your sitemap, the way an agent does, without running JavaScript. Read only.");
    if (!a.checked_at) return h("div", { class: "ab-stack" }, intro, h("div", { class: "ab-row" }, run));
    const stCls = (s) => (s === "pass" ? "hit" : s === "fail" ? "miss" : "na");
    return h("div", { class: "ab-stack" },
      intro,
      h("div", { class: "ab-row" }, h("b", { class: "ab-score" }, `${a.score} / 100`), h("span", { class: "ab-sub" }, `${(a.pages || []).length} product pages read ${when(a.checked_at)}${a.platform && a.platform !== "other" ? ` · ${a.platform === "nextjs" ? "Next.js" : a.platform} store` : ""}`), h("span", { class: "grow" }), run),
      a.js_only ? h("p", { class: "ab-err ab-sub" }, `${a.js_only} of ${(a.pages || []).length} pages have no product facts in the HTML the server sends. An agent that does not run JavaScript sees a page with no price, no stock and no policy.`) : null,
      h("div", { class: "ab-agents" }, ...[...(a.fields || []), ...(a.extras || [])].map((f) => h("div", { class: "ab-ag" },
        h("span", { class: ["ab-verd", stCls(f.status)] }, f.status === "pass" ? "Yes" : f.status === "fail" ? "Missing" : "Check"),
        h("b", null, f.label), h("span", { class: "ab-sub" }, f.of !== undefined ? `${f.pages} of ${f.of} pages. ${f.need}` : f.need)))),
      ...(a.fix || []).map((fx) => K.card({ title: `Fix: ${fx.title}`, sub: noDash(fx.where), span: 12,
        tools: h("button", { type: "button", class: "btn sm", onclick: () => copyText(fx.code) }, "Copy"),
        body: h("pre", { class: "ab-code" }, fx.code) })),
      h("details", { class: "ab-branded" }, h("summary", null, "Pages read"), h("ul", { class: "ab-threads" }, ...(a.pages || []).map((p) => h("li", null, h("a", { href: p.url, target: "_blank", rel: "noopener noreferrer" }, p.url), ` (${Object.values(p.fields).filter(Boolean).length} of ${Object.keys(p.fields).length} facts)`)))));
  }

  // ---------------------------------------------------------------- make pages quotable (GEO study, KDD 2024)

  const GEO_ST = { pass: "Yes", warn: "Some", fail: "Missing" };
  function quotableTab(d) {
    const g = (S.ins && S.ins.geo) || {};
    const qs = (d.queries || []).filter((p) => p.enabled !== false && p.enabled !== "False");
    if (!S.geoQ && qs.length) S.geoQ = [...qs].sort((a, b) => (b.value || 0) - (a.value || 0))[0].id;
    const urlIn = h("input", { type: "url", class: "ab-in", placeholder: "https://yourstore.com/products/...", value: S.geoUrl, list: "ab-geo-urls", oninput: (e) => { S.geoUrl = e.target.value; } });
    const dl = h("datalist", { id: "ab-geo-urls" }, ...(g.suggested_urls || []).map((u) => h("option", { value: u })));
    const qSel = h("select", { class: "ab-in", onchange: (e) => { S.geoQ = e.target.value; } },
      ...qs.map((p) => h("option", { value: p.id, selected: p.id === S.geoQ }, `${p.query} (${p.type_label || p.type}, value ${p.value})`)));
    const busy = S.busy === "geo" || S.busy === "geow";
    const run = (kind) => async () => {
      if (!S.geoUrl) { K.toast("Paste a page address first.", "err"); return; }
      S.busy = kind; draw();
      const path = kind === "geo" ? "/api/desk/seo/aeo/geo/check" : "/api/desk/seo/aeo/geo/rewrite";
      const r = await actIns(path, { url: S.geoUrl, query_id: S.geoQ, quotes: S.geoQuotes },
        kind === "geo" ? (x) => `Scored ${x.score} of 100.` : (x) => (x.written ? "Draft written and checked against your Brand Brain." : "The writer was not reachable; the checklist still applies."));
      if (r) S.geoRes = kind === "geo" ? { check: r } : { check: { ...(S.geoRes || {}).check, ...r.check, url: r.url, query: r.query }, draft: r };
      S.busy = ""; draw();
    };
    const intro = h("div", { class: "ab-stack" },
      h("p", { class: "ab-sub" }, "A KDD 2024 study (GEO: Generative Engine Optimization) rewrote one of the five sources behind 10,000 questions and measured how much of the AI answer used it. Quotes raised it 41%, numbers 31%, easy reading 28% and naming sources 28%. Repeating the keyword lowered it 8%. Smaller sites gained the most: the fifth result gained up to 115% while the top result lost ground. The best method depends on the question: numbers for 'best' and comparison questions, sources for facts like price and returns, quotes for how-to questions."),
      h("p", { class: "ab-sub" }, h("a", { href: (g.paper || {}).url || "#", target: "_blank", rel: "noopener noreferrer" }, "Read the study")));
    const form = h("div", { class: "ab-geo-form" },
      h("label", null, h("small", null, "Page"), urlIn, dl),
      h("label", null, h("small", null, "Question it should win"), qSel),
      h("details", { class: "ab-branded" }, h("summary", null, "Paste real customer quotes (optional, one per line, with name and city)"),
        h("textarea", { class: "ab-in", rows: 4, placeholder: "\"Wore it to my sister's wedding and got asked about it all night.\" - Priya, Pune", oninput: (e) => { S.geoQuotes = e.target.value; } }, S.geoQuotes)),
      h("div", { class: "ab-row" },
        h("button", { type: "button", class: "btn sm primary", disabled: busy, onclick: run("geo") }, S.busy === "geo" ? "Reading the page..." : "Check the page"),
        h("button", { type: "button", class: "btn sm", disabled: busy, onclick: run("geow") }, S.busy === "geow" ? "Writing (a minute)..." : "Rewrite it with these methods")));
    const res = S.geoRes;
    let out = null;
    if (res && res.check && res.check.methods) {
      const c = res.check;
      out = h("div", { class: "ab-stack" },
        h("div", { class: "ab-row" }, h("b", { class: "ab-score" }, `${c.score} / 100`), h("span", { class: "ab-sub" }, `${c.url || S.geoUrl} for "${c.query || ""}"${c.question_kind ? ` · a ${c.question_kind} question` : ""}`)),
        c.note ? h("p", { class: "ab-err ab-sub" }, noDash(c.note)) : null,
        h("div", { class: "ab-agents" }, ...c.methods.map((m) => h("div", { class: ["ab-ag", m.lead && "lead"] },
          h("span", { class: ["ab-verd", m.status === "pass" ? "hit" : m.status === "fail" ? "miss" : "na"] }, GEO_ST[m.status] || m.status),
          h("b", null, `${m.label}${m.lead ? " · lead with this" : ""}`),
          h("span", { class: "ab-sub" }, `${m.lift > 0 ? "+" : ""}${m.lift}% in the study. ${noDash(m.found)}. ${noDash(m.do)}`)))));
    }
    const dr = res && res.draft;
    let draftEl = null;
    if (dr) {
      const x = dr.draft || {};
      const txt = [x.answer_first, ...(x.sections || []).map((s) => `${s.heading}\n${s.text}`), ...(x.faq || []).map((f) => `Q: ${f.q}\nA: ${f.a}`)].filter(Boolean).join("\n\n");
      draftEl = dr.written ? K.card({ title: "Draft to paste on the page", sub: "Nothing was changed on your store. Fill every [ADD: ...] gap with a real fact before you publish.", span: 12,
        tools: h("button", { type: "button", class: "btn sm", onclick: () => copyText(txt) }, "Copy"),
        body: h("div", { class: "ab-stack" },
          x.answer_first ? h("p", { class: "ab-say sm" }, noDash(x.answer_first)) : null,
          ...(x.sections || []).map((s) => h("div", null, h("b", null, noDash(s.heading)), h("p", { class: "ab-geo-p" }, noDash(s.text)))),
          (x.faq || []).length ? h("div", null, h("b", null, "FAQ"), ...(x.faq || []).map((f) => h("p", { class: "ab-geo-p" }, h("b", null, noDash(f.q)), h("br"), noDash(f.a)))) : null,
          (x.gaps || []).length ? h("div", null, h("b", null, "Facts to add"), h("ul", { class: "ab-threads" }, ...(x.gaps || []).map((t) => h("li", null, noDash(t))))) : null,
          (x.numbers_used || []).length ? h("p", { class: "ab-sub" }, "Numbers used: " + x.numbers_used.map((n) => `${n.text} (${n.from})`).join("; ")) : null,
          (dr.open_issues || []).length ? h("div", null, h("b", { class: "ab-err" }, "Check before you publish"), h("ul", { class: "ab-threads" }, ...dr.open_issues.map((t) => h("li", null, noDash(typeof t === "string" ? t : (t.issue || t.text || JSON.stringify(t))))))) : null) })
        : h("p", { class: "ab-err ab-sub" }, noDash(dr.note));
    }
    const hist = (g.pages || []).length ? K.card({ title: "Pages checked", span: 12, body: h("ul", { class: "ab-log" }, ...g.pages.map((p) => h("li", null,
      h("button", { type: "button", class: "ab-ic", onclick: () => { S.geoUrl = p.url; if (p.query_id) S.geoQ = p.query_id; S.geoRes = { check: p }; draw(); } }, `${p.score} / 100`),
      ` ${p.url} `, h("span", { class: "ab-sub" }, `for "${p.query}" · ${when(p.checked_at)}`)))) }) : null;
    return h("div", { class: "ab-stack" }, intro, form, out, draftEl, hist);
  }

  function changesTab() {
    const c = (S.ins && S.ins.changes) || {};
    const ev = (S.ins && S.ins.events) || [];
    const lst = (title, rows, cls, fmt) => rows.length ? K.card({ title: `${title} (${rows.length})`, span: 6, body: h("ul", { class: "ab-chg" }, ...rows.map((r) => h("li", { class: cls }, fmt(r)))) }) : null;
    const q = (r) => [h("b", null, r.query), h("span", { class: "ab-sub" }, ` ${ENGINE_SHORT[r.engine]} · value ${r.value}`)];
    return h("div", { class: "ab-stack" },
      h("p", { class: "ab-say sm" }, noDash(c.summary || "")),
      c.compared ? h("div", { class: "k-grid" },
        lst("Won", c.won || [], "hit", q), lst("Lost", c.lost || [], "miss", q),
        lst("A rival newly named", c.new_rivals || [], "", (r) => [...q(r), h("span", { class: "ab-sub" }, ` · ${r.names.join(", ")}`)]),
        lst("Sites newly cited", c.sites_added || [], "", (r) => [h("b", null, r.site), h("span", { class: "ab-sub" }, ` in ${r.answers} answers`)]),
        lst("Sites no longer cited", c.sites_dropped || [], "", (r) => [h("b", null, r.site), h("span", { class: "ab-sub" }, ` was in ${r.answers}`)])) : null,
      K.card({ title: "Log", sub: "Runs, pitches, campaigns and checks, newest first.", span: 12,
        body: ev.length ? h("ul", { class: "ab-log" }, ...ev.map((e) => h("li", null, h("span", { class: "ab-sub" }, when(e.at)), ` ${noDash(e.text)}`))) : h("p", { class: "ab-sub" }, "Nothing logged yet.") }));
  }

  // ---------------------------------------------------------------- draw

  function draw() {
    const d = S.data;
    if (!d || !ROOT) return;
    const tabs = K.seg([
      { value: "questions", label: `Questions (${d.neutral_count || 0})` },
      { value: "answers", label: "Answers side by side" },
      { value: "sites", label: `Sites to reach (${(d.sources || {}).site_count || 0})` },
      { value: "rivals", label: "Rivals" },
      { value: "voice", label: "What AI says" },
      { value: "outreach", label: `Outreach (${((S.ins || {}).pitches || []).length})` },
      { value: "campaigns", label: "Campaigns" },
      { value: "quotable", label: "Make pages quotable" },
      { value: "agents", label: "Shopping agents" },
      { value: "changes", label: "Changes" },
    ], S.tab, (v) => { S.tab = v; draw(); });
    let body;
    if (S.tab === "answers") body = answersTab(d);
    else if (S.tab === "sites") body = sitesTab(d);
    else if (S.tab === "rivals") body = rivalsTab();
    else if (S.tab === "voice") body = voiceTab();
    else if (S.tab === "outreach") body = outreachTab();
    else if (S.tab === "campaigns") body = campaignsTab(d);
    else if (S.tab === "agents") body = agentsTab();
    else if (S.tab === "quotable") body = quotableTab(d);
    else if (S.tab === "changes") body = changesTab();
    else body = questionsTab(d);
    ROOT.replaceChildren(h("div", { class: "ab-wrap" }, header(d), movesStrip(), runBar(d), h("div", { class: "ab-bar" }, tabs.el), body));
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
    keywords: "aeo query board economically valuable questions funnel stage intent chatgpt gemini claude side by side sources outreach sites to reach local city rivals share of voice picked first perception what ai says pitch campaigns shopping agents product schema weekly rerun changes",
  });
})();
