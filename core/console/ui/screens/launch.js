/* Launch (PRD-buyer-desk.md 5.6): a fast campaign builder in four steps, Campaign, Ad sets, Ads, Review. Every field
   starts from the brand's launch defaults and its own history (GET /api/desk/launch/defaults); a "From your data" tag
   carries where each value came from, and Reset puts it back. Drafts autosave (POST /api/desk/launch/draft). Ads pick
   past creatives (GET /api/desk/launch/creatives) or a new upload (POST /api/desk/launch/upload, kept on this computer).
   The preview is drawn here, not by Meta. Review lists every check and "Create in Meta as a draft"
   (POST /api/desk/launch/create, owner): with dry run on, the plan is written and nothing is sent. Live, Claude builds
   it in Meta at once (uploads, campaign, ad sets, creatives, ads) as an Ads Manager draft, or paused when the account
   has no draft mode; the Review card polls GET /api/desk/launch/status every 3 s for the step it is on. Nothing is
   published: a person does that in Ads Manager.
   Keys: Alt+Left / Alt+Right step back and on, Ctrl+Enter next step, Ctrl+S save now. */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 19c1.5-4 4-7 9-9l4-4 1 1-4 4c-2 5-5 7.5-9 9z"/><path d="M14 10l-4-4M7 14l-2-2M10 17l2 2"/></svg>';
  const ABOUT = { title: "Launch", body: "Build a new campaign from your own best settings, check it, and stage it in Meta as a draft (or paused). Nothing spends until someone publishes it in Ads Manager.", more: "launch" };
  const STEPS = [["campaign", "Campaign"], ["adsets", "Ad sets"], ["ads", "Ads"], ["review", "Review"]];
  const OBJ = { OUTCOME_SALES: "Sales", OUTCOME_TRAFFIC: "Traffic", OUTCOME_ENGAGEMENT: "Engagement", OUTCOME_AWARENESS: "Awareness", OUTCOME_LEADS: "Leads" };
  const CTA = { SHOP_NOW: "Shop now", BUY_NOW: "Buy now", ORDER_NOW: "Order now", LEARN_MORE: "Learn more", SEE_MORE: "See more", SIGN_UP: "Sign up", GET_OFFER: "Get offer", CONTACT_US: "Contact us" };
  const PLAT = { facebook: "Facebook", instagram: "Instagram" };
  const POS = { feed: "Feed", story: "Stories", facebook_reels: "Reels", reels: "Reels", marketplace: "Marketplace", video_feeds: "Video feeds",
    profile_feed: "Profile", stream: "Feed", explore: "Explore", explore_home: "Explore home", right_hand_column: "Right column", search: "Search",
    instream_video: "In-stream video", facebook_reels_overlay: "Reels overlay", notification: "Notifications", profile_reels: "Profile reels", ig_search: "Search" };
  const GOAL = { OFFSITE_CONVERSIONS: "Purchases", VALUE: "Purchase value" };
  const LS = "aib-launch-draft";
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const ls = { get: () => { try { return localStorage.getItem(LS); } catch (e) { return null; } }, set: (v) => { try { v ? localStorage.setItem(LS, v) : localStorage.removeItem(LS); } catch (e) { /* private */ } } };
  const ddmm = () => { const d = new Date(); return `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}`; };
  const posLabel = (p) => { const [a, b] = String(p).split(":"); return `${PLAT[a] || a} ${(POS[b] || b || "").toLowerCase()}`; };

  let D = null, S = null, ROOT = null, CTX = null;

  /* ------------------------------------------------------------------ draft */
  function freshAdset() {
    const a = clone(D.adset);
    return a;
  }
  function freshDraft() {
    return { id: null, campaign: { ...clone(D.campaign), date: ddmm() }, adsets: [freshAdset()], ads: [],
      setup: { optimization_goal: D.setup.optimization_goal } };
  }
  function fullName() {
    const c = S.draft.campaign, n = D.naming;
    return [n.prefix, c.stage, (c.name || "").trim() || "New campaign", n.dated ? c.date || ddmm() : ""].filter(Boolean).join(" - ");
  }
  const cbo = () => String(S.draft.campaign.budget_level).toUpperCase() === "CBO";
  function dailyTotal() {
    const d = S.draft;
    return cbo() ? +d.campaign.daily_budget || 0 : d.adsets.reduce((t, a) => t + (+a.daily_budget || 0), 0);
  }
  function perWeek() {
    const cpa = D.data.account && D.data.account.cpa;
    if (!cpa) return null;
    const n = Math.max(1, S.draft.adsets.length);
    return dailyTotal() * 7 / cpa / n;
  }

  /* ------------------------------------------------------------------ autosave */
  let saveT = 0;
  function changed({ redraw = false } = {}) {
    S.dirty = true;
    for (const f of S.live) f();
    head();
    if (redraw) draw();
    clearTimeout(saveT);
    saveT = setTimeout(save, 700);
  }
  async function save() {
    clearTimeout(saveT);
    if (!S.dirty) return;
    S.dirty = false;
    setSaved("Saving");
    try {
      const r = await CTX.api("/api/desk/launch/draft", { method: "POST", body: { draft: S.draft } });
      S.draft.id = r.id; ls.set(r.id);
      S.checks = { errors: r.errors, warnings: r.warnings };
      setSaved("Saved " + fmt.time(r.updated));
      paintSteps();
      head();
    } catch (e) { setSaved("Not saved"); K.toast(e.message, "err"); }
  }
  function setSaved(t) { S.savedText = t; const n = ROOT && ROOT.querySelector(".la-saved"); if (n) n.textContent = t; }

  /* ------------------------------------------------------------------ small controls */
  /** where a suggestion came from: our own line, plus the analysis' takeaway when the insights engine has one */
  function W(k, ins) {
    const w = D.why[k], i = D.insight && D.insight[ins || k];
    return i ? { title: w || i.text, body: i.text.replace(/^From your data: /, "Analysis: ") + (i.confidence ? ` (${i.confidence})` : "") } : w;
  }
  function tagOnly(why, more) {
    const t = h("span", { class: "la-sug", tabindex: "0" }, h("i", { "aria-hidden": "true" }), "From your data");
    K.tip(t, why, { more });
    return t;
  }
  function sugTag(why, isDefault, reset, more) {
    const tag = h("span", { class: "la-sug", tabindex: "0" }, h("i", { "aria-hidden": "true" }), "From your data");
    K.tip(tag, why, { more });
    const btn = h("button", { type: "button", class: "btn text sm la-reset", onclick: () => { reset(); changed({ redraw: true }); } }, "Reset");
    const box = h("span", { class: "la-sugbox" }, tag, btn);
    const paint = () => { const d = isDefault(); tag.hidden = !d; btn.hidden = d; };
    paint(); S.live.push(paint);
    return why ? box : null;
  }
  function field(label, control, { help, more, why, isDefault, reset, sub, cls } = {}) {
    return h("div", { class: ["la-f", cls] },
      h("div", { class: "la-fl" }, h("label", null, label), help ? K.help(help, { more }) : null, h("span", { class: "grow" }),
        why && isDefault ? sugTag(why, isDefault, reset, more) : why ? tagOnly(why, more) : null),
      control, sub ? h("small", { class: "la-fs" }, sub) : null);
  }
  function num(get, set, { min = 0, step = 100, prefix } = {}) {
    const i = h("input", { class: "field num la-num", type: "number", inputmode: "numeric", min, step, value: get() ?? "" });
    i.addEventListener("input", () => { set(i.value === "" ? null : +i.value); changed(); });
    S.live.push(() => { if (document.activeElement !== i && String(get() ?? "") !== i.value) i.value = get() ?? ""; });
    return prefix ? h("span", { class: "la-pre" }, h("span", { class: "la-cur" }, prefix), i) : i;
  }
  function text(get, set, { placeholder, max, area, soft } = {}) {
    const i = h(area ? "textarea" : "input", { class: ["field", "la-text", area && "la-area"], placeholder: placeholder || null, maxlength: max || null, rows: area ? 4 : null });
    i.value = get() || "";
    const count = soft ? h("small", { class: "la-count num" }) : null;
    const paint = () => {
      if (!count) return;
      const n = i.value.length;
      count.textContent = `${n} / ${soft}`;
      count.classList.toggle("over", n > soft);
      count.title = n > soft ? `People see about ${soft} characters before "See more". Meta allows ${max}.` : "";
    };
    i.addEventListener("input", () => { set(i.value); paint(); changed(); });
    paint();
    return count ? h("div", { class: "la-tc" }, i, count) : i;
  }
  function select(opts, get, set) {
    const s = h("select", { class: "field la-sel" }, opts.map(([v, l]) => h("option", { value: v, selected: v === get() || null }, l)));
    s.addEventListener("change", () => { set(s.value); changed({ redraw: true }); });
    return s;
  }
  function seg(opts, get, set, redraw = true) {
    return K.seg(opts.map(([value, label]) => ({ value, label })), get(), (v) => { set(v); changed({ redraw }); }, { small: true }).el;
  }
  function checklist(items, get, set, { empty = "None found" } = {}) {
    if (!items || !items.length) return h("p", { class: "la-none" }, empty);
    return h("div", { class: "la-checks" }, items.map((x) => {
      const c = h("input", { type: "checkbox", checked: get().includes(x.id) || null });
      c.addEventListener("change", () => { const cur = new Set(get()); c.checked ? cur.add(x.id) : cur.delete(x.id); set([...cur]); changed(); });
      return h("label", { class: "la-check" }, c, h("span", { class: "la-cn", title: x.name }, x.name),
        x.size ? h("small", { class: "num" }, fmt.num(x.size)) : null);
    }));
  }

  /* ------------------------------------------------------------------ header and steps */
  function head() {
    const slot = ROOT && ROOT.querySelector(".la-head");
    if (!slot) return;
    const ck = S.checks || { errors: [], warnings: [] };
    const pw = perWeek(), cpa = D.data.account && D.data.account.cpa;
    const nAds = S.draft.ads.length * S.draft.adsets.length;
    const drafts = h("select", { class: "field la-drafts", "aria-label": "Open a draft" },
      h("option", { value: "" }, "Drafts"),
      (S.drafts || []).map((x) => h("option", { value: x.id }, `${x.name || "Untitled"}${x.status && x.status !== "draft" ? " (" + x.status.replace(/_/g, " ") + ")" : ""}`)));
    drafts.addEventListener("change", () => drafts.value && openDraft(drafts.value));
    const status = D.mode === "read" ? "Dry run" : D.mode === "draft" ? "Meta draft" : "Live account";
    slot.replaceChildren(K.takeaway({
      verdict: ck.errors.length ? "attention" : "neutral",
      status,
      say: D.mode === "read" ? "Dry run is on: Create writes the plan and sends nothing." : "Create stages the campaign in Ads Manager as a draft (or paused). Nothing spends until someone publishes it there.",
      notes: ck.errors.length ? [`${ck.errors.length} to fix before you create`] : [],
      numbers: [
        { id: "la-b", label: "Daily budget", value: fmt.inr(dailyTotal()), sub: cbo() ? "campaign" : "all ad sets", help: { body: "What the new campaign may spend a day.", more: "launch-budget" } },
        { id: "la-s", label: "Ad sets", value: String(S.draft.adsets.length), sub: `${S.draft.ads.length} creatives` },
        { id: "la-a", label: "Ads", value: String(nAds), sub: "each creative in each ad set" },
        { id: "la-w", label: "Purchases a week", value: pw == null ? "—" : fmt.num(pw), sub: cpa ? `per ad set at ${fmt.inr(cpa)}` : "no CPA yet",
          help: { body: `Budget over your last 30 days' cost per purchase. Meta's learning phase wants about ${D.options.learning_events_week} a week per ad set.`, more: "learning-phase" } },
      ],
      tools: [drafts, h("button", { type: "button", class: "btn text sm", onclick: newDraft }, "New"), h("span", { class: "la-saved muted" }, S.savedText || "")],
    }));
  }
  function stepState(i) {
    const ck = S.checks || { errors: [] };
    const where = ["campaign", "adset", "ad", ""][i];
    if (!where) return "";
    return ck.errors.some((e) => String(e.where).startsWith(where)) ? "err" : "";
  }
  function paintSteps() {
    const bar = ROOT && ROOT.querySelector(".la-steps");
    if (!bar) return;
    bar.querySelectorAll("button").forEach((b, i) => {
      b.setAttribute("aria-selected", String(i === S.step));
      b.tabIndex = i === S.step ? 0 : -1;
      b.dataset.state = stepState(i);
    });
  }
  function steps() {
    const bar = h("div", { class: "la-steps", role: "tablist", "aria-label": "Launch steps" },
      STEPS.map(([id, label], i) => h("button", { type: "button", role: "tab", class: "la-step", onclick: () => go(i) },
        h("span", { class: "la-sn num" }, String(i + 1)), label, h("i", { class: "la-sd", "aria-hidden": "true" }))));
    bar.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); go(S.step + (e.key === "ArrowRight" ? 1 : -1), true); }
    });
    return bar;
  }
  function go(i, focus) {
    S.step = Math.max(0, Math.min(STEPS.length - 1, i));
    draw();
    paintSteps();
    if (focus) ROOT.querySelectorAll(".la-step")[S.step].focus();
    const m = document.getElementById("main"); if (m) m.scrollTop = 0;
  }
  function nav() {
    const back = S.step > 0 ? h("button", { type: "button", class: "btn line", onclick: () => go(S.step - 1) }, "Back") : h("span");
    const next = S.step < STEPS.length - 1 ? h("button", { type: "button", class: "btn primary", onclick: () => go(S.step + 1) }, `Next: ${STEPS[S.step + 1][1].toLowerCase()}`) : null;
    return h("div", { class: "la-nav" }, back, h("span", { class: "grow" }), h("small", { class: "la-keys muted" }, "Alt+→ next · Ctrl+S save"), next);
  }

  /* ------------------------------------------------------------------ step 1: campaign */
  function stepCampaign(box) {
    const c = S.draft.campaign, dc = D.campaign;
    const nameOut = h("output", { class: "la-name" }, fullName());
    S.live.push(() => { nameOut.textContent = fullName(); });
    const pwOut = h("small", { class: "la-fs" });
    const paintPw = () => { const p = perWeek(); pwOut.textContent = p == null ? "" : `About ${fmt.num(p)} purchases a week per ad set`; };
    paintPw(); S.live.push(paintPw);
    const form = h("div", { class: "la-form" },
      field("Objective", select(D.options.objectives.map((o) => [o, OBJ[o] || o]), () => c.objective, (v) => { c.objective = v; }),
        { help: "What Meta optimises the campaign for. Sales counts toward your goal.", more: "launch-objective" }),
      field("Budget", seg([["CBO", "Campaign (CBO)"], ["ABO", "Ad set (ABO)"]], () => c.budget_level, (v) => {
        c.budget_level = v;
        if (v === "ABO") S.draft.adsets.forEach((a) => { if (!a.daily_budget) a.daily_budget = Math.round((+c.daily_budget || D.campaign.daily_budget) / S.draft.adsets.length / 100) * 100; });
      }), { help: "CBO lets Meta move one budget between ad sets. ABO fixes a budget per ad set.", more: "launch-structure",
        why: W("structure"), isDefault: () => c.budget_level === dc.budget_level, reset: () => { c.budget_level = dc.budget_level; } }),
      cbo() ? field("Daily budget", num(() => c.daily_budget, (v) => { c.daily_budget = v; }, { min: D.options.min_daily_budget, prefix: "₹" }),
        { help: "What the campaign may spend a day.", more: "launch-budget", why: W("budget"),
          isDefault: () => +c.daily_budget === +dc.daily_budget, reset: () => { c.daily_budget = dc.daily_budget; } })
        : field("Daily budget", h("p", { class: "la-none" }, "Set on each ad set"), {}),
      field("Funnel stage", seg(D.naming.stages.map((s) => [s, s]), () => c.stage, (v) => { c.stage = v; }, false),
        { help: "TOF finds new people, MOF and BOF bring back people who saw or visited.", more: "launch-naming" }),
      field("Name", text(() => c.name, (v) => { c.name = v; }, { placeholder: "What is new, e.g. Gold rings video", max: 80 }), {}),
      field("Date", text(() => c.date, (v) => { c.date = v; }, { placeholder: "dd/mm", max: 5 }), { cls: "la-short" }),
      field("Campaign name", nameOut, { help: `Built from your naming: ${D.naming.template}`, more: "launch-naming", cls: "la-wide" }));
    if (cbo()) form.children[2].append(pwOut);
    const setup = S.draft.setup;
    const sideRows = h("dl", { class: "la-kv" },
      kv("Optimise for", seg([["OFFSITE_CONVERSIONS", "Purchases"], ["VALUE", "Value"]], () => setup.optimization_goal, (v) => { setup.optimization_goal = v; }, false),
        { why: D.why.optimisation, more: "launch-optimisation", isDefault: () => setup.optimization_goal === D.setup.optimization_goal, reset: () => { setup.optimization_goal = D.setup.optimization_goal; } }),
      kv("Attribution", (D.setup.attribution_spec || []).map((x) => `${x.window_days}-day ${({ CLICK_THROUGH: "click", VIEW_THROUGH: "view", ENGAGED_VIDEO_VIEW: "engaged view" })[x.event_type]}`).join(", "),
        { why: D.why.attribution, more: "launch-attribution" }),
      kv("Conversion event", (D.setup.event || "PURCHASE").toLowerCase().replace(/_/g, " ")),
      kv("Pixel", D.setup.pixel_id || "Not found"),
      kv("Country", (D.setup.countries || []).join(", ")),
      kv("Facebook Page", D.setup.page_id || "Not found"),
      kv("Advantage+ audience", D.setup.advantage_audience ? "On" : "Off", { help: "From your launch defaults. Off means your ages and audiences are hard limits.", more: "launch-defaults" }),
      kv("Creative extras", "Off", { help: "Meta's automatic touch-ups stay off on new creatives (your launch defaults).", more: "launch-defaults" }));
    K.layout(box, "launch-campaign", [
      K.card({ id: "la-camp", title: "Campaign", span: 8, body: form }),
      K.card({ id: "la-setup", title: "Setup", span: 4, help: { body: "Taken from your recent sales ad sets and launch defaults.", more: "launch-defaults" }, body: sideRows }),
    ], { edit: false });
  }
  function kv(label, value, { why, more, help, isDefault, reset } = {}) {
    return h("div", { class: "la-kvr" }, h("dt", null, label, help ? K.help(help, { more }) : null),
      h("dd", null, value instanceof Node ? value : h("span", { class: "num" }, value),
        why ? (isDefault ? sugTag(why, isDefault, reset, more) : tagOnly(why, more)) : null));
  }

  /* ------------------------------------------------------------------ step 2: ad sets */
  const autoName = (a) => `${D.options.presets[a.preset] || "Broad"} - ${({ all: "All", women: "Women", men: "Men" })[a.gender] || "All"} ${a.age_min}-${a.age_max}`;   // as launch.py names it
  function stepAdsets(box) {
    const sets = S.draft.adsets;
    const span = sets.length === 1 ? 8 : sets.length === 2 ? 6 : 4;
    const cards = sets.map((a, i) => adsetCard(a, i, span));
    if (sets.length === 1) cards.push(dataCard(4));
    else cards.push(dataCard(12));
    K.layout(box, "launch-adsets", cards, { edit: false });
    if (sets.length < D.options.max_adsets) {
      box.append(h("div", { class: "la-add" }, h("button", { type: "button", class: "btn line", onclick: () => { sets.push(freshAdset()); changed({ redraw: true }); } }, "Add ad set")));
    }
  }
  function adsetCard(a, i, span) {
    const d = D.adset;
    const lists = D.audiences || {};
    const tools = [
      S.draft.adsets.length < D.options.max_adsets ? h("button", { type: "button", class: "btn text sm", onclick: () => { S.draft.adsets.splice(i + 1, 0, clone(a)); changed({ redraw: true }); } }, "Copy") : null,
      S.draft.adsets.length > 1 ? h("button", { type: "button", class: "btn text sm", onclick: () => { S.draft.adsets.splice(i, 1); changed({ redraw: true }); } }, "Remove") : null,
    ].filter(Boolean);
    const auto = () => autoName(a);
    const nameIn = text(() => a.name, (v) => { a.name = v; }, { placeholder: auto(), max: 120 });
    S.live.push(() => { nameIn.placeholder = auto(); });
    const body = h("div", { class: "la-form one" },
      field("Name", nameIn, {}),
      field("Audience", seg(Object.entries(D.options.presets), () => a.preset, (v) => {
        a.preset = v;
        a.include = v === "lookalike" ? (lists.lookalike || []).slice(0, 3).map((x) => x.id) : v === "retargeting" ? (lists.retargeting || []).slice(0, 2).map((x) => x.id) : [];
      }), { help: "Broad lets Meta find buyers. Lookalike starts from people like your buyers. Retargeting reaches people who visited or engaged.", more: "launch-audience",
        why: W("audience"), isDefault: () => a.preset === d.preset, reset: () => { a.preset = d.preset; a.include = clone(d.include); } }),
      a.preset !== "broad" ? field(a.preset === "lookalike" ? "Lookalikes to use" : "People to reach",
        checklist(lists[a.preset] || [], () => a.include || [], (v) => { a.include = v; }), { help: "Your audiences in Meta, the ones in use first.", more: "launch-audience" }) : null,
      h("div", { class: "la-row" },
        field("Ages", h("span", { class: "la-ages" }, num(() => a.age_min, (v) => { a.age_min = v; }, { min: 18, step: 1 }), h("span", { class: "muted" }, "to"),
          num(() => a.age_max, (v) => { a.age_max = v; }, { min: 18, step: 1 })),
          { help: "Who may see the ads. With Advantage+ audience off these are hard limits.", more: "launch-age-gender",
            why: W("age_gender"), isDefault: () => +a.age_min === +d.age_min && +a.age_max === +d.age_max, reset: () => { a.age_min = d.age_min; a.age_max = d.age_max; } }),
        field("Gender", seg([["all", "All"], ["women", "Women"], ["men", "Men"]], () => a.gender, (v) => { a.gender = v; }, false),
          { why: W("age_gender"), more: "launch-age-gender", isDefault: () => a.gender === d.gender, reset: () => { a.gender = d.gender; } })),
      field("Placements", seg([["advantage", "Advantage+"], ["manual", "Manual"]], () => a.placements, (v) => {
        a.placements = v; if (v === "manual" && !(a.positions || []).length) a.positions = clone(D.positions.preset);
      }), { help: "Advantage+ lets Meta pick where ads show. Manual keeps only the places you tick.", more: "launch-placements",
        why: W("placements"), isDefault: () => a.placements === d.placements, reset: () => { a.placements = d.placements; a.positions = clone(d.positions); } }),
      a.placements === "manual" ? positions(a) : null,
      field("Leave out", checklist(lists.buyers || [], () => a.exclusions || [], (v) => { a.exclusions = v; }, { empty: "No past-buyer audience found" }),
        { help: "People in these audiences will not see the ads. New-customer ad sets should leave out past buyers.", more: "launch-exclusions",
          why: D.why.exclusions, isDefault: () => JSON.stringify([...(a.exclusions || [])].sort()) === JSON.stringify([...(d.exclusions || [])].sort()),
          reset: () => { a.exclusions = clone(d.exclusions); } }),
      !cbo() ? field("Daily budget", num(() => a.daily_budget, (v) => { a.daily_budget = v; }, { min: D.options.min_daily_budget, prefix: "₹" }),
        { help: "What this ad set may spend a day.", more: "launch-budget" }) : null);
    return K.card({ id: `la-as-${i}`, title: `Ad set ${i + 1}`, span, tools, body });
  }
  function positions(a) {
    const cur = new Set(a.positions || []);
    const preset = new Set(D.positions.preset);
    const groups = ["facebook", "instagram"].map((p) => h("div", { class: "la-pg" }, h("span", { class: "la-pgl" }, PLAT[p]),
      h("div", { class: "la-chips" }, D.positions.all.filter((x) => x.startsWith(p + ":") && (preset.has(x) || cur.has(x) || !D.positions.excluded.includes(x)))
        .filter((x) => preset.has(x) || cur.has(x))
        .map((x) => {
          const b = h("button", { type: "button", class: "la-chip", "aria-pressed": String(cur.has(x)) }, POS[x.split(":")[1]] || x.split(":")[1]);
          b.addEventListener("click", () => { cur.has(x) ? cur.delete(x) : cur.add(x); a.positions = [...cur]; b.setAttribute("aria-pressed", String(cur.has(x))); changed(); });
          return b;
        }))));
    const off = D.positions.excluded.map(posLabel);
    const tipEl = h("small", { class: "la-fs", tabindex: "0" }, `${off.length} left out by your launch defaults`);
    K.tip(tipEl, off.join(", ") || "None", { more: "launch-placements" });
    return h("div", { class: "la-pos" }, groups, tipEl);
  }
  function dataCard(span) {
    const body = h("div", { class: ["la-data", span === 12 && "wide"] });
    const ages = (D.data.ages || []).filter((x) => x.spend);
    const acct = (D.data.account || {}).roas;
    const ageBox = h("div", { class: "la-chart" });
    const audBox = h("div", { class: "la-chart" });
    body.append(h("div", null, h("h3", { class: "la-h3" }, "ROAS by age", K.help({ body: `Last 12 months, all campaigns. The line is your account's ROAS (${fmt.roas(acct)}) over the last 30 days.`, more: "launch-age-gender" })), ageBox),
      h("div", null, h("h3", { class: "la-h3" }, "ROAS by audience", K.help({ body: "Last 12 months, ad sets by audience type.", more: "launch-audience" })), audBox));
    requestAnimationFrame(() => {
      UI.charts.bars(ageBox, ages.map((x) => ({ label: x.age, value: x.roas, title: `${fmt.inr(x.spend)} spent` })), { fmt: (v) => fmt.roas(v), mark: acct ? { value: acct } : null, label: "ROAS by age", labelCol: "Age", valueCol: "ROAS" });
      const aud = Object.entries(D.data.audience || {}).map(([k, v]) => ({ label: k[0].toUpperCase() + k.slice(1), value: v.roas, title: `${fmt.inr(v.spend)} spent` }));
      UI.charts.bars(audBox, aud, { fmt: (v) => fmt.roas(v), sort: true, label: "ROAS by audience", labelCol: "Audience", valueCol: "ROAS" });
    });
    return K.card({ id: "la-data", title: "What your data says", span, body });
  }

  /* ------------------------------------------------------------------ step 3: ads */
  function stepAds(box) {
    const ads = S.draft.ads;
    if (S.sel >= ads.length) S.sel = ads.length - 1;
    const list = h("div", { class: "la-ads" });
    ads.forEach((ad, k) => list.append(adRow(ad, k)));
    if (!ads.length) list.append(h("div", { class: "la-empty" }, h("span", { class: "muted" }, "No ads yet")));
    const full = ads.length >= D.options.max_ads;
    const tools = [h("button", { type: "button", class: "btn line sm", disabled: full || null, onclick: picker }, "Pick past creatives"),
      h("button", { type: "button", class: "btn line sm", disabled: full || null, onclick: () => { ads.push(newAd()); S.sel = ads.length - 1; changed({ redraw: true }); } }, "New creative")];
    const edit = h("div", { class: "la-edit" });
    if (ads[S.sel]) editor(edit, ads[S.sel], S.sel);
    const prev = h("div", { class: "la-prev" });
    preview(prev);
    K.layout(box, "launch-ads", [
      K.card({ id: "la-adlist", title: "Ads", span: 8, sub: `${ads.length} of ${D.options.max_ads}`, tools, help: { body: "Each creative runs in every ad set.", more: "launch-ads" }, body: h("div", null, list, edit) }),
      K.card({ id: "la-preview", title: "Preview", span: 4, help: { body: "Drawn here to check fit and text. Meta's own preview can differ.", more: "launch-preview" }, body: prev }),
    ], { edit: false });
  }
  function newAd() {
    return { source: "new", upload: null, kind: null, name: "", primary_text: "", headline: "", description: "", cta: D.ad.cta, link_url: D.ad.link_url };
  }
  function thumbOf(ad) {
    if (ad.source === "existing") return ad.thumb;
    if (!ad.upload) return null;
    return S.urls[ad.upload] || `/api/desk/launch/upload?name=${encodeURIComponent(ad.upload)}`;
  }
  function media(ad, cls) {
    const src = thumbOf(ad);
    if (!src) return h("span", { class: ["la-ph", cls] }, "No image");
    if (ad.source === "new" && ad.kind === "video") return h("video", { class: cls, src, muted: true, loop: true, playsinline: true, autoplay: true });
    const img = h("img", { class: cls, src, alt: "", loading: "lazy", referrerpolicy: "no-referrer" });
    img.addEventListener("error", () => img.replaceWith(h("span", { class: ["la-ph", cls] }, "Image not available")));
    return img;
  }
  function adRow(ad, k) {
    const sel = k === S.sel;
    const row = h("div", { class: ["la-ad", sel && "on"], role: "button", tabindex: "0", "aria-pressed": String(sel) },
      media(ad, "la-th"),
      h("div", { class: "la-adm" }, h("b", null, ad.name || ad.label || (ad.source === "new" ? "New creative" : "Creative")),
        h("small", { class: "muted" }, ad.source === "existing"
          ? [ad.format || "", ad.roas != null ? ` · ${fmt.roas(ad.roas)} ROAS` : "", ad.spend ? ` on ${fmt.inr(ad.spend)}` : ""].join("")
          : ad.upload ? `New ${ad.kind || "file"}` : "Needs an image or video")),
      h("button", { type: "button", class: "btn text sm", "aria-label": "Remove this ad", onclick: (e) => { e.stopPropagation(); S.draft.ads.splice(k, 1); changed({ redraw: true }); } }, "Remove"));
    const pick = () => { S.sel = k; draw(); };
    row.addEventListener("click", pick);
    row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
    return row;
  }
  function editor(box, ad, k) {
    const L = D.options.limits;
    if (ad.source === "existing") {
      box.append(h("div", { class: "la-form one" },
        field("Ad name", text(() => ad.name, (v) => { ad.name = v; }, { placeholder: ad.label || "", max: 120 }), {}),
        h("dl", { class: "la-kv" }, kv("Primary text", ad.text || "None"), kv("Headline", ad.headline || "None"), kv("Button", CTA[ad.cta] || ad.cta || "None"),
          kv("Link", ad.link || "None"), kv("Past results", ad.spend ? `${fmt.roas(ad.roas)} ROAS on ${fmt.inr(ad.spend)}, ${fmt.num(ad.purchases)} purchases` : "No spend yet")),
        h("small", { class: "la-fs" }, "A past creative keeps its own text, link and settings.")));
      return;
    }
    const file = h("input", { type: "file", accept: "image/jpeg,image/png,video/mp4,video/quicktime", class: "la-file", id: `la-file-${k}` });
    const drop = h("label", { class: ["la-drop", ad.upload && "has"], for: `la-file-${k}` },
      ad.upload ? media(ad, "la-dropm") : null,
      h("span", null, ad.upload ? "Replace file" : "Add an image or video"), h("small", { class: "muted" }, "JPG, PNG, MP4 or MOV, up to 30 MB"));
    const up = async (f) => {
      if (!f) return;
      if (f.size > 30 * 1024 * 1024) { K.toast("That file is over 30 MB.", "err"); return; }
      drop.classList.add("busy");
      try {
        const data = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });
        const r = await CTX.api("/api/desk/launch/upload", { method: "POST", body: { name: f.name, type: f.type, data } });
        S.urls[r.upload] = URL.createObjectURL(f);
        ad.upload = r.upload; ad.kind = r.kind;
        if (!ad.name) ad.name = f.name.replace(/\.[^.]+$/, "").slice(0, 80);
        changed({ redraw: true });
      } catch (e) { K.toast(e.message || "Upload failed", "err"); drop.classList.remove("busy"); }
    };
    file.addEventListener("change", () => up(file.files[0]));
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); up(e.dataTransfer.files[0]); });
    box.append(h("div", { class: "la-form one" },
      h("div", null, file, drop),
      field("Ad name", text(() => ad.name, (v) => { ad.name = v; }, { placeholder: `Ad ${k + 1}`, max: 120 }), {}),
      field("Primary text", text(() => ad.primary_text, (v) => { ad.primary_text = v; }, { area: true, soft: L.primary_text[0], max: L.primary_text[1] }),
        { help: `People see about ${L.primary_text[0]} characters before "See more". Meta allows ${L.primary_text[1]}.`, more: "launch-text-limits",
          why: D.insight && D.insight.copy ? D.insight.copy.text : null }),
      h("div", { class: "la-row" },
        field("Headline", text(() => ad.headline, (v) => { ad.headline = v; }, { soft: L.headline[0], max: L.headline[1] }), { help: `About ${L.headline[0]} characters show in feeds.`, more: "launch-text-limits" }),
        field("Description", text(() => ad.description, (v) => { ad.description = v; }, { soft: L.description[0], max: L.description[1] }), { help: "Shows in few places; often hidden.", more: "launch-text-limits" })),
      h("div", { class: "la-row" },
        field("Button", select(D.options.ctas.map((c) => [c, CTA[c] || c]), () => ad.cta, (v) => { ad.cta = v; }), {}),
        field("Website link", text(() => ad.link_url, (v) => { ad.link_url = v; }, { placeholder: "https://", max: 500 }), {}))));
  }

  /* placement preview: drawn here from the image and the text; clearly not Meta's */
  function preview(box) {
    const ad = S.draft.ads[S.sel];
    if (!ad) { box.append(h("div", { class: "la-empty" }, h("span", { class: "muted" }, "Add an ad to see it"))); return; }
    const frame = h("div", { class: "la-frame" });
    const sw = K.seg([{ value: "feed", label: "Feed" }, { value: "story", label: "Stories and reels" }, { value: "right", label: "Right column" }], S.pv || "feed",
      (v) => { S.pv = v; paint(); }, { small: true });
    const brand = (CTX.brand && (CTX.brand.name || CTX.brand.brand)) || "Your brand";
    const txt = () => (ad.source === "existing" ? ad.text : ad.primary_text) || "";
    const hline = () => ad.headline || "";
    const cta = () => CTA[ad.cta] || "Shop now";
    const domain = () => { try { return new URL((ad.source === "existing" ? ad.link : ad.link_url) || "").hostname.replace(/^www\./, "").toUpperCase(); } catch (e) { return ""; } };
    const L = D.options.limits.primary_text[0];
    function paint() {
      const v = S.pv || "feed";
      const t = txt();
      const short = t.length > L ? t.slice(0, L).trimEnd() + "… " : t;
      let f;
      if (v === "feed") {
        f = h("div", { class: "pv-feed" },
          h("div", { class: "pv-top" }, h("i", { class: "pv-av" }), h("div", null, h("b", null, brand), h("small", null, "Sponsored"))),
          h("p", { class: "pv-text" }, short, t.length > L ? h("span", { class: "pv-more" }, "See more") : null),
          media(ad, "pv-media sq"),
          h("div", { class: "pv-bar" }, h("div", null, h("small", null, domain()), h("b", null, hline())), h("span", { class: "pv-cta" }, cta())));
      } else if (v === "story") {
        f = h("div", { class: "pv-story" }, media(ad, "pv-media tall"),
          h("div", { class: "pv-stop" }, h("i", { class: "pv-av" }), h("b", null, brand), h("small", null, "Sponsored")),
          h("div", { class: "pv-sbot" }, h("p", null, t.slice(0, 72) + (t.length > 72 ? "…" : "")), h("span", { class: "pv-cta pill" }, cta())));
      } else {
        f = h("div", { class: "pv-right" }, media(ad, "pv-media wide"), h("div", null, h("b", null, hline() || brand), h("small", null, domain())));
      }
      frame.replaceChildren(h("span", { class: "pv-label" }, "Preview, not Meta's"), f);
    }
    paint(); S.live.push(() => { if (S.draft.ads[S.sel] === ad) paint(); });
    box.append(sw.el, frame);
  }

  async function picker() {
    const st = { format: "", sort: "spend", q: "", limit: 24 };
    const grid = h("div", { class: "la-grid" });
    const more = h("button", { type: "button", class: "btn line sm" }, "Show more");
    const count = h("small", { class: "muted num" });
    let fmts = null, segBox = h("div");
    const search = h("input", { class: "field", type: "search", placeholder: "Search name or text", "aria-label": "Search creatives" });
    let qt = 0;
    search.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { st.q = search.value; st.limit = 24; load(); }, 250); });
    more.addEventListener("click", () => { st.limit += 24; load(); });
    const chosen = () => new Set(S.draft.ads.filter((a) => a.source === "existing").map((a) => a.creative_id));
    async function load() {
      grid.setAttribute("aria-busy", "true");
      let r;
      try { r = await CTX.api(`/api/desk/launch/creatives?format=${encodeURIComponent(st.format)}&sort=${st.sort}&q=${encodeURIComponent(st.q)}&limit=${st.limit}`); }
      catch (e) { grid.replaceChildren(h("p", { class: "muted" }, e.message)); return; }
      if (!fmts) {
        fmts = Object.entries(r.formats).sort((a, b) => b[1] - a[1]).slice(0, 5);
        segBox.replaceChildren(K.seg([{ value: "", label: "All" }, ...fmts.map(([f]) => ({ value: f, label: f.replace(/_/g, " ") }))], "", (v) => { st.format = v; st.limit = 24; load(); }, { small: true }).el);
      }
      const have = chosen();
      grid.replaceChildren(...r.creatives.map((c) => tile(c, have.has(c.creative_id))));
      if (!r.creatives.length) grid.append(h("p", { class: "muted" }, "No creatives match"));
      count.textContent = `${r.creatives.length} of ${fmt.num(r.total)}`;
      more.hidden = r.creatives.length >= r.total;
      grid.removeAttribute("aria-busy");
    }
    function tile(c, on) {
      const b = h("button", { type: "button", class: ["la-tile", on && "on"], "aria-pressed": String(on) },
        h("span", { class: "la-tm" }, media({ source: "existing", thumb: c.thumb }, "la-ti"), c.live ? h("span", { class: "la-live" }, "Live") : null),
        h("b", { title: c.name }, c.name || "Creative"),
        h("span", { class: "la-tmeta" }, h("span", null, (c.format || "").replace(/_/g, " ")), h("span", { class: "num" }, c.roas != null ? `${fmt.roas(c.roas)} on ${fmt.inr(c.spend)}` : "No spend")));
      b.addEventListener("click", () => {
        const ads = S.draft.ads;
        const i = ads.findIndex((a) => a.source === "existing" && a.creative_id === c.creative_id);
        if (i >= 0) ads.splice(i, 1);
        else if (ads.length >= D.options.max_ads) { K.toast(`Up to ${D.options.max_ads} ads.`, "warn"); return; }
        else ads.push({ source: "existing", creative_id: c.creative_id, ad_id: c.ad_id, label: c.name, name: "", format: c.format, thumb: c.thumb, text: c.text,
          headline: c.headline, cta: c.cta, link: c.link, roas: c.roas, spend: c.spend, purchases: c.purchases });
        const now = i < 0;
        b.classList.toggle("on", now); b.setAttribute("aria-pressed", String(now));
        S.sel = S.draft.ads.length - 1;
        changed();
      });
      return b;
    }
    UI.drawer({ title: "Pick past creatives", sub: "Past ROAS and spend, all time", width: "min(760px, 100vw)", body(el) {
      const sortSeg = K.seg([{ value: "spend", label: "Spend" }, { value: "roas", label: "ROAS" }, { value: "recent", label: "Newest" }], "spend", (v) => { st.sort = v; st.limit = 24; load(); }, { small: true });
      el.append(h("div", { class: "la-pick" }, search, segBox, h("div", { class: "la-pickr" }, sortSeg.el, h("span", { class: "grow" }), count)), grid,
        h("div", { class: "la-pickf" }, more, h("span", { class: "grow" }), h("button", { type: "button", class: "btn primary sm", onclick: () => { document.querySelector(".dr-x") && document.querySelector(".dr-x").click(); } }, "Done")));
      load();
      setTimeout(() => search.focus(), 50);
    } });
    const obs = new MutationObserver(() => { if (!document.querySelector(".drawer")) { obs.disconnect(); if (S.step === 2) draw(); } });
    obs.observe(document.body, { childList: true });
  }

  /* ------------------------------------------------------------------ step 4: review */
  async function stepReview(box) {
    const d = S.draft, c = d.campaign;
    const summary = h("div", { class: "la-review" });
    const checksBox = h("div", { class: "la-cks" }, h("p", { class: "muted" }, "Checking"));
    const callsBox = h("div");
    const pres = D.options.presets;
    const audName = (id) => { for (const k of ["lookalike", "retargeting", "buyers"]) { const x = (D.audiences[k] || []).find((y) => y.id === id); if (x) return x.name; } return id; };
    summary.append(
      h("h3", { class: "la-h3" }, "Campaign"),
      h("dl", { class: "la-kv" }, kv("Name", fullName()), kv("Objective", OBJ[c.objective] || c.objective), kv("Budget", cbo() ? `${fmt.inr(c.daily_budget)} a day, campaign (CBO)` : "Per ad set (ABO)"),
        kv("Optimise for", GOAL[d.setup.optimization_goal] || d.setup.optimization_goal), kv("Bidding", "Highest volume"), kv("Starts", "Paused")),
      h("h3", { class: "la-h3" }, `Ad sets (${d.adsets.length})`),
      h("table", { class: "t la-t" }, h("thead", null, h("tr", null, ["Ad set", "Audience", "Ages", "Gender", "Placements", "Leave out", !cbo() ? "Budget" : null].filter(Boolean).map((x) => h("th", null, x)))),
        h("tbody", null, d.adsets.map((a, i) => h("tr", null,
          h("td", { "data-label": "Ad set" }, a.name || autoName(a)),
          h("td", { "data-label": "Audience" }, pres[a.preset] + ((a.include || []).length ? ` (${a.include.length})` : ""), (a.include || []).length ? K.help(a.include.map(audName).join(", ")) : null),
          h("td", { class: "num", "data-label": "Ages" }, `${a.age_min}-${a.age_max}`),
          h("td", { "data-label": "Gender" }, ({ all: "All", women: "Women", men: "Men" })[a.gender]),
          h("td", { "data-label": "Placements" }, a.placements === "manual" ? `Manual (${(a.positions || []).length})` : "Advantage+", a.placements === "manual" ? K.help((a.positions || []).map(posLabel).join(", ")) : null),
          h("td", { class: "num", "data-label": "Leave out" }, String((a.exclusions || []).length), (a.exclusions || []).length ? K.help(a.exclusions.map(audName).join(", ")) : null),
          !cbo() ? h("td", { class: "num", "data-label": "Budget" }, fmt.inr(a.daily_budget)) : null)))),
      h("h3", { class: "la-h3" }, `Ads (${d.ads.length} creatives, ${d.ads.length * d.adsets.length} ads)`),
      d.ads.length ? h("div", { class: "la-rads" }, d.ads.map((ad) => h("div", { class: "la-rad" }, media(ad, "la-th"), h("span", null, ad.name || ad.label || "New creative"),
        h("small", { class: "muted" }, ad.source === "existing" ? "Past creative" : "New")))) : h("p", { class: "la-none" }, "No ads yet"),
      h("h3", { class: "la-h3" }, "Meta calls", K.help({ body: "The exact calls the plan holds, in order. Each one stages its object in the Ads Manager draft, or makes it paused. None publishes.", more: "launch-create-paused" })), callsBox);
    const btn = h("button", { type: "button", class: "btn primary la-go", disabled: true }, "Create in Meta as a draft");
    const result = h("div", { class: "la-result" });
    btn.addEventListener("click", () => confirmCreate(btn, result));
    K.layout(box, "launch-review", [
      K.card({ id: "la-sum", title: "Everything", span: 8, body: summary }),
      K.card({ id: "la-ck", title: "Checks", span: 4, help: { body: "Red dots stop the create. The rest are worth a look.", more: "launch-checks" },
        body: h("div", null, checksBox, btn, h("small", { class: "la-fs" }, D.mode === "read" ? "Dry run: the plan is saved, nothing is sent." : "Staged as a draft in Ads Manager. Nothing spends until someone publishes it there."), result) }),
    ], { edit: false });
    if (S.dirty) await save();
    let r;
    try { r = await CTX.api("/api/desk/launch/check", { method: "POST", body: { draft: S.draft } }); }
    catch (e) { checksBox.replaceChildren(h("p", { class: "muted" }, e.message)); return; }
    S.checks = { errors: r.errors, warnings: r.warnings };
    paintSteps(); head();
    const line = (x, kind) => h("li", { class: ["la-ckl", kind] }, h("i", { "aria-hidden": "true" }), h("span", null, x.text),
      h("button", { type: "button", class: "btn text sm", onclick: () => go({ campaign: 0, adset: 1, adsets: 1, ad: 2, ads: 2 }[String(x.where).split(":")[0]] || 0) }, "Fix"));
    checksBox.replaceChildren(
      r.errors.length || r.warnings.length ? h("ul", { class: "la-ckls" }, r.errors.map((x) => line(x, "err")), r.warnings.map((x) => line(x, "warn")))
        : h("p", { class: "la-ok" }, h("i", { "aria-hidden": "true" }), "Ready to create"));
    btn.disabled = !r.ok || null;
    if (r.calls) {
      const by = {};
      r.calls.forEach((x) => { by[x.tool] = (by[x.tool] || 0) + 1; });
      callsBox.replaceChildren(h("dl", { class: "la-kv" }, Object.entries(by).map(([t, n]) => kv(t.replace("ads_create_", "Create ").replace("_", " "), `${n} × draft`))),
        (r.pending || []).length ? h("small", { class: "la-fs" }, `${r.pending.length} new file${r.pending.length > 1 ? "s" : ""} to upload to Meta first`) : null);
    } else callsBox.replaceChildren(h("p", { class: "la-none" }, "Fix the red checks to see the calls"));
  }
  function confirmCreate(btn, result) {
    const d = S.draft;
    UI.modal({
      title: "Create in Meta as a draft",
      body(b) {
        const news = d.ads.filter((a) => a.source !== "existing").length;
        b.append(h("dl", { class: "la-kv" }, kv("Campaign", fullName()), kv("Ad sets", String(d.adsets.length)), kv("Ads", String(d.ads.length * d.adsets.length)),
          kv("New files", String(news)), kv("Daily budget", fmt.inr(dailyTotal())), kv("Status", "Draft in Ads Manager (or paused)"),
          kv("Mode", D.mode === "read" ? "Dry run, nothing sent" : D.mode === "draft" ? "Meta draft" : "Live account")),
          h("p", { class: "la-fs" }, D.mode === "read" ? "Dry run: the plan is written, nothing goes to Meta."
            : "Claude builds it in Meta now. Nothing spends until someone publishes it in Ads Manager."));
      },
      actions: [{ label: "Cancel" }, { label: D.mode === "read" ? "Write the plan" : "Create draft", kind: "primary", onClick: () => { create(btn, result); } }],
    });
  }
  async function create(btn, result) {
    btn.disabled = true;
    try {
      const r = await CTX.api("/api/desk/launch/create", { method: "POST", body: { draft: S.draft } });
      if (r.status === "running") { follow(r, result); loadDrafts(); return; }
      result.replaceChildren(h("div", { class: "la-done" }, h("b", null, r.status === "dry_run" ? "Plan written" : r.status === "waiting_for_agent" ? "Queued for the agent" : "Not made"),
        h("small", null, r.result), h("small", { class: "muted num" }, `${r.ticket_id} · ${r.plan_file}`)));
      K.toast(r.status === "dry_run" ? "Dry run: plan written, nothing sent." : r.result, r.status === "failed" ? "err" : "ok");
      loadDrafts();
    } catch (e) { K.toast(e.message, "err"); btn.disabled = false; }
  }
  /** live create: a dot + one line, polled every 3 s until Meta has it (or it stopped) */
  function follow(r, result) {
    const dot = h("i", { "aria-hidden": "true" }), line = h("b", null, "Creating in Meta"), sub = h("small", null, ""), foot = h("small", { class: "muted num" }, r.ticket_id);
    const box = h("div", { class: "la-done la-run", "data-state": "running", role: "status", "aria-live": "polite" }, h("div", { class: "la-runl" }, dot, line), sub, foot);
    result.replaceChildren(box);
    const paint = (st) => {
      box.dataset.state = st.status;
      if (st.status === "running") {
        line.textContent = st.step ? `Creating in Meta: step ${st.step} of ${st.of}, ${st.label}` : "Creating in Meta: starting";
        sub.textContent = "Nothing spends until someone publishes it in Ads Manager.";
        return false;
      }
      if (st.status === "created") {
        line.textContent = st.staged_as_draft ? "Staged in Ads Manager as a draft" : "Created paused";
        sub.textContent = st.staged_as_draft ? "Review and publish it there. Nothing spends until then." : "Switch it on in Ads Manager when ready.";
        foot.replaceChildren(`Campaign ${st.campaign_id} · ${r.ticket_id} · `,
          h("a", { href: st.ads_manager, target: "_blank", rel: "noopener noreferrer" }, "Open Ads Manager"));
        K.toast(st.staged_as_draft ? "Staged in Ads Manager as a draft." : "Created paused in Meta.", "ok");
      } else {
        line.textContent = "Not made";
        sub.textContent = st.result || st.error || "It stopped.";
        K.toast("The create stopped. See the Review card.", "err");
      }
      loadDrafts();
      return true;
    };
    let fails = 0;
    const tick = async () => {
      if (!result.isConnected) return;                       // left the screen: the run carries on in Meta
      try {
        const st = await CTX.api(`/api/desk/launch/status?id=${encodeURIComponent(r.ticket_id)}`);
        fails = 0;
        if (paint(st)) return;
      } catch (e) { if (++fails >= 5) { line.textContent = "Lost track of the create"; sub.textContent = e.message; return; } }
      setTimeout(tick, 3000);
    };
    paint({ status: "running", step: 0 });
    setTimeout(tick, 1500);
  }

  /* ------------------------------------------------------------------ screen */
  function draw() {
    const box = ROOT.querySelector(".la-body");
    if (!box) return;
    S.live = [];
    box.replaceChildren();
    [stepCampaign, stepAdsets, stepAds, stepReview][S.step](box);
    box.append(nav());
    head();
  }
  async function loadDrafts() {
    try { S.drafts = (await CTX.api("/api/desk/launch/drafts")).drafts; head(); } catch (e) { /* the list is a convenience */ }
  }
  async function openDraft(id) {
    await save();
    try {
      const r = await CTX.api(`/api/desk/launch/drafts?id=${encodeURIComponent(id)}`);
      S.draft = { ...freshDraft(), ...r.draft };
      S.draft.setup = { optimization_goal: D.setup.optimization_goal, ...(r.draft.setup || {}) };
      ls.set(id); S.sel = 0; S.checks = null; setSaved("Opened");
      go(0);
    } catch (e) { K.toast(e.message, "err"); }
  }
  async function newDraft() {
    await save();
    S.draft = freshDraft(); S.sel = 0; S.checks = null; ls.set(null); setSaved("");
    go(0);
  }
  function keys(e) {
    if (!ROOT || !ROOT.isConnected) { removeEventListener("keydown", keys); return; }
    if (document.querySelector(".drawer, .modal")) return;
    if (e.altKey && (e.key === "ArrowRight" || e.key === "ArrowLeft")) { e.preventDefault(); go(S.step + (e.key === "ArrowRight" ? 1 : -1)); }
    else if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); go(S.step + 1); }
    else if ((e.ctrlKey || e.metaKey) && (e.key === "s" || e.key === "S")) { e.preventDefault(); S.dirty = true; save(); }
  }

  async function render(el, ctx) {
    CTX = ctx; ROOT = el;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try { D = await ctx.api("/api/desk/launch/defaults"); }
    catch (e) { K.emptyState(el, { art: "plug", title: "Could not read the launch defaults", action: { label: "Try again", onClick: () => render(el, ctx) } }); return; }
    S = { step: 0, sel: 0, live: [], urls: {}, drafts: [], checks: null, dirty: false, savedText: "" };
    S.draft = freshDraft();
    const id = ls.get();
    el.replaceChildren(h("div", { class: "la-head" }), steps(), h("div", { class: "la-body" }));
    if (id) {
      try {
        const r = await ctx.api(`/api/desk/launch/drafts?id=${encodeURIComponent(id)}`);
        if (!r.draft.status || r.draft.status === "draft") {
          S.draft = { ...S.draft, ...r.draft, setup: { optimization_goal: D.setup.optimization_goal, ...(r.draft.setup || {}) } };
          S.savedText = "Saved " + fmt.time(r.draft.updated);
        } else ls.set(null);
      } catch (e) { ls.set(null); }
    }
    draw(); paintSteps();
    loadDrafts();
    removeEventListener("keydown", keys);
    addEventListener("keydown", keys);
  }

  window.SCREENS.push({ id: "launch", label: "Launch", icon: ICON, render, about: ABOUT.body, keywords: "new campaign create launch builder ad set creative paused draft" });
})();
