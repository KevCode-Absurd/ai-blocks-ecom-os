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
  const MEDIA_ACCEPT = "image/*,video/*,.jpg,.jpeg,.jfif,.png,.webp,.gif,.avif,.heic,.heif,.bmp,.tif,.tiff,.mp4,.m4v,.mov,.webm,.mkv,.avi,.mpeg,.mpg,.3gp,.3g2,.wmv,.flv,.ogv,.ts";
  const VIDEO_RE = /\.(mp4|m4v|mov|webm|mkv|avi|mpeg|mpg|3gp|3g2|wmv|flv|ogv|ts)$/i;
  const MAX_UPLOAD_BYTES = 120 * 1024 * 1024;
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
    const file = h("input", { type: "file", accept: MEDIA_ACCEPT, class: "la-file", id: `la-file-${k}` });
    const drop = h("label", { class: ["la-drop", ad.upload && "has"], for: `la-file-${k}` },
      ad.upload ? media(ad, "la-dropm") : null,
      h("span", null, ad.upload ? "Replace file" : "Add an image or video"), h("small", { class: "muted" }, "JPG, PNG, WEBP, GIF, MP4, MOV, WEBM, MKV, AVI & more, up to 120 MB"));
    const up = async (f) => {
      if (!f) return;
      if (f.size > MAX_UPLOAD_BYTES) { K.toast("That file is over 120 MB.", "err"); return; }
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

  /* ------------------------------------------------------------------ Speak-to-Launch Studio (Drive + Multi-drop + Gemini Scan + Copy Bank) */
  const STUDIO_KEY = "aib-launch-blueprint";
  function renderStudio(host) {
    const st = S.studio;
    const card = h("section", { class: ["la-studio", st.collapsed && "collapsed"], "aria-label": "Speak a campaign into existence" });
    const headRow = h("div", { class: "la-st-head" },
      h("div", { class: "la-st-title" },
        h("span", { class: "la-st-badge" }, "Studio"),
        h("strong", null, "Speak or drop creatives to build your campaign"),
        h("span", { class: "la-enh-lock", title: "All 22 Meta Advantage+ Creative enhancements and auto-translations are opted out on every ad." }, "Meta enhancements OFF")),
      h("button", { type: "button", class: "btn text sm", onclick: () => { st.collapsed = !st.collapsed; renderStudio(host); } }, st.collapsed ? "Open studio" : "Collapse"));
    card.append(headRow);
    if (st.collapsed) { host.replaceChildren(card); return; }

    // 1. Voice + Natural prompt bar
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    let rec = null;
    const promptInp = h("input", { class: "field la-st-prompt", type: "text",
      placeholder: "Speak or type what to launch — e.g. 'Launch festive diamond ring videos for women 25-54 at ₹6,000/day, exclude weak placements'",
      value: st.prompt || "" });
    promptInp.addEventListener("input", () => { st.prompt = promptInp.value; });
    const micBtn = h("button", { type: "button", class: ["btn", "line", "sm", "la-mic", st.listening && "on"],
      title: SpeechRec ? "Speak your campaign brief" : "Voice input works in Chrome/Edge desktop",
      onclick: () => {
        if (!SpeechRec) { K.toast("Voice dictation requires Edge/Chrome speech support — type your brief instead.", "err"); return; }
        if (st.listening && rec) { rec.stop(); return; }
        rec = new SpeechRec();
        rec.lang = "en-IN";
        rec.interimResults = false;
        st.listening = true; micBtn.classList.add("on"); micBtn.textContent = "Listening…";
        rec.onresult = (ev) => {
          const spoken = ev.results?.[0]?.[0]?.transcript || "";
          if (spoken) {
            st.prompt = (st.prompt ? st.prompt + " " : "") + spoken;
            promptInp.value = st.prompt;
          }
        };
        rec.onerror = () => { K.toast("Could not capture audio — check mic permission.", "err"); };
        rec.onend = () => { st.listening = false; micBtn.classList.remove("on"); micBtn.textContent = "Speak"; };
        rec.start();
      } }, st.listening ? "Listening…" : "Speak");

    // 2. Multi-creative dropzone + Google Drive link importer
    const fileInput = h("input", { type: "file", multiple: true, accept: MEDIA_ACCEPT, hidden: true });
    const readDataUrl = (f) => new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(String(fr.result || ""));
      fr.onerror = () => reject(new Error("Could not read file"));
      fr.readAsDataURL(f);
    });
    async function uploadMany(fileList) {
      const arr = Array.from(fileList || []);
      if (!arr.length) return;
      st.busy = `Uploading ${arr.length} file${arr.length > 1 ? "s" : ""}…`;
      renderStudio(host);
      const added = [];
      for (const f of arr) {
        if (f.size > MAX_UPLOAD_BYTES) { K.toast(`${f.name}: over 120 MB limit`, "err"); continue; }
        try {
          const data = await readDataUrl(f);
          const j = await CTX.api("/api/desk/launch/upload", { method: "POST", body: { name: f.name, type: f.type || "", data } });
          added.push(j.upload || j.file);
        } catch (e) { K.toast(`${f.name}: ${e.message}`, "err"); }
      }
      st.busy = "";
      if (added.length) {
        await scanFiles(added, host);
      } else {
        renderStudio(host);
      }
    }
    fileInput.addEventListener("change", () => { uploadMany(fileInput.files); fileInput.value = ""; });

    const drop = h("div", { class: "la-st-drop",
      ondragover: (e) => { e.preventDefault(); drop.classList.add("over"); },
      ondragleave: () => drop.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); drop.classList.remove("over"); uploadMany(e.dataTransfer?.files); },
      onclick: () => fileInput.click() },
      h("strong", null, "Drop images or videos here"),
      h("span", { class: "muted" }, "MP4, MOV, WEBM, MKV, AVI, JPG, PNG, WEBP, GIF — single or multiple catalog images together"),
      fileInput);

    const driveInp = h("input", { class: "field sm la-st-drive", type: "url",
      placeholder: "Paste Google Drive folder, file, or Google Doc link…", value: st.driveUrl || "" });
    driveInp.addEventListener("input", () => { st.driveUrl = driveInp.value; });
    const driveBtn = h("button", { type: "button", class: "btn line sm", disabled: !!st.busy, onclick: async () => {
      const url = (st.driveUrl || "").trim();
      if (!url) { K.toast("Paste a Google Drive folder, file, or Google Doc link first.", "err"); driveInp.focus(); return; }
      st.busy = "Importing from Google Drive…";
      renderStudio(host);
      try {
        const res = await CTX.api("/api/desk/launch/drive_import", { method: "POST", body: { url } });
        if (res.copy_text) {
          st.copyBank = (st.copyBank ? st.copyBank + "\n\n" : "") + res.copy_text;
          st.showCopy = true;
          K.toast("Imported ad copy from Google Doc into Copy Bank.", "ok");
        }
        if (res.files && res.files.length) {
          K.toast(`Imported ${res.files.length} creative${res.files.length > 1 ? "s" : ""} from Google Drive.`, "ok");
          await scanFiles(res.files.map((x) => x.upload), host);
          return;
        }
      } catch (e) { K.toast(e.message, "err"); }
      st.busy = "";
      renderStudio(host);
    } }, "Import Drive");

    // 3. Copy Bank toggle + box
    const copyToggle = h("button", { type: "button", class: "btn text sm", onclick: () => { st.showCopy = !st.showCopy; renderStudio(host); } },
      st.showCopy ? "Hide Copy Bank" : `Copy Bank${st.copyBank ? " (loaded)" : " (paste Google Doc / past copy)"}`);
    const copyBox = st.showCopy ? h("textarea", { class: "field la-st-copy", rows: 3,
      placeholder: "Paste ad copy doc / hooks / offers here — Launch Studio analyzes this alongside your past top-ROAS ads to write matched variants." }) : null;
    if (copyBox) {
      copyBox.value = st.copyBank || "";
      copyBox.addEventListener("input", () => { st.copyBank = copyBox.value; });
    }

    // 4. Visual Creative Picker Grid (after drop or Drive import)
    let picker = null;
    if (st.scans.length) {
      picker = h("div", { class: "la-st-grid" }, st.scans.map((sc) => {
        const picked = st.selected.has(sc.upload);
        const cardEl = h("label", { class: ["la-sc", picked && "on"] },
          h("input", { type: "checkbox", checked: picked, onchange: (e) => {
            if (e.target.checked) st.selected.add(sc.upload); else st.selected.delete(sc.upload);
            cardEl.classList.toggle("on", e.target.checked);
          } }),
          sc.kind === "video"
            ? h("video", { class: "la-sc-th", src: sc.url, muted: true, preload: "metadata" })
            : h("img", { class: "la-sc-th", src: sc.url, alt: sc.product || sc.upload }),
          h("div", { class: "la-sc-info" },
            h("div", { class: "la-sc-top" },
              h("span", { class: "la-tag" }, sc.aspect || "1:1"),
              h("span", { class: "la-tag mut" }, sc.aspect === "9:16" ? "Reels & Stories" : "Feeds"),
              sc.ai ? h("span", { class: "la-tag ai" }, "Gemini") : null),
            h("strong", null, sc.product || sc.upload),
            h("small", { class: "muted" }, [sc.angle, sc.hook, sc.recommended_audience].filter(Boolean).map((x) => String(x).replace(/_/g, " ")).join(" · "))));
        return cardEl;
      }));
    }

    // 5. Build Campaign CTA + Copy Variants preview
    const buildBtn = h("button", { type: "button", class: "btn primary sm", disabled: !!st.busy, onclick: () => buildFromStudio(host) },
      st.busy || (st.scans.length ? `Build campaign from ${st.selected.size} creative${st.selected.size === 1 ? "" : "s"}` : "Generate campaign from brief"));

    const routeNote = st.routing && st.routing.guidance ? h("p", { class: "la-st-note" }, st.routing.guidance) : null;

    let varEl = null;
    if (st.variants && st.variants.length) {
      varEl = h("div", { class: "la-st-vars" },
        h("div", { class: "la-st-vh" },
          h("strong", null, "Generated copy variants (loaded into your ads)"),
          h("button", { type: "button", class: "btn primary sm", onclick: () => { st.collapsed = true; renderStudio(host); go(3); } }, "Review & Publish →")),
        h("div", { class: "la-st-vgrid" }, st.variants.map((v) => h("label", { class: ["la-vc", v.selected && "on"] },
          h("div", { class: "la-vc-h" },
            h("input", { type: "checkbox", checked: !!v.selected, onchange: (e) => {
              v.selected = e.target.checked;
              syncVariantsToDraft();
              renderStudio(host);
            } }),
            h("strong", null, v.label || "Variant"),
            h("small", { class: "muted" }, v.based_on || "")),
          h("p", { class: "la-vc-p" }, v.primary_text),
          h("small", { class: "muted" }, `${v.headline || ""}${v.description ? " · " + v.description : ""}`)))));
    }

    card.append(...[
      h("div", { class: "la-st-row" }, promptInp, micBtn, buildBtn),
      h("div", { class: "la-st-io" }, drop,
        h("div", { class: "la-st-side" },
          h("div", { class: "la-st-drow" }, driveInp, driveBtn),
          h("div", { class: "la-st-tools" }, copyToggle,
            st.scans.length ? h("button", { type: "button", class: "btn text sm", onclick: () => { st.scans = []; st.selected.clear(); st.routing = null; renderStudio(host); } }, "Clear creatives") : null),
          copyBox)),
      routeNote,
      picker,
      varEl,
    ].filter(Boolean));
    host.replaceChildren(card);
  }

  async function scanFiles(uploads, host) {
    const st = S.studio;
    st.busy = `Scanning ${uploads.length} creative${uploads.length > 1 ? "s" : ""} with Gemini Vision…`;
    renderStudio(host);
    try {
      const res = await CTX.api("/api/desk/launch/scan", { method: "POST", body: { uploads } });
      const byName = new Map(st.scans.map((x) => [x.upload, x]));
      for (const sc of res.scans || []) {
        byName.set(sc.upload, sc);
        st.selected.add(sc.upload);
      }
      st.scans = [...byName.values()];
      st.routing = res.routing || null;
      K.toast(`Scanned ${res.scans.length} creative${res.scans.length > 1 ? "s" : ""}. Pick the ones you want and click Build.`, "ok");
    } catch (e) { K.toast(e.message, "err"); }
    st.busy = "";
    renderStudio(host);
  }

  function syncVariantsToDraft() {
    const vars = (S.studio.variants || []).filter((v) => v.selected);
    const use = vars.length ? vars : (S.studio.variants || []).slice(0, 1);
    if (!use.length) return;
    const pTexts = use.map((v) => v.primary_text).filter(Boolean).slice(0, 5);
    const hTexts = use.map((v) => v.headline).filter(Boolean).slice(0, 5);
    const dTexts = use.map((v) => v.description).filter(Boolean).slice(0, 5);
    for (const ad of S.draft.ads || []) {
      if (ad.source === "existing") continue;
      ad.primary_texts = pTexts;
      ad.headlines = hTexts;
      ad.descriptions = dTexts;
      ad.primary_text = pTexts[0] || ad.primary_text;
      ad.headline = hTexts[0] || ad.headline;
      ad.description = dTexts[0] || ad.description;
    }
    changed();
  }

  async function buildFromStudio(host) {
    const st = S.studio;
    const picked = st.scans.filter((sc) => st.selected.has(sc.upload));
    if (!picked.length && !(st.prompt || "").trim()) {
      K.toast("Drop/import a creative or describe the campaign you want to launch first.", "err");
      return;
    }
    st.busy = "Generating campaign structure, audiences, placements & copy variants…";
    renderStudio(host);
    try {
      const res = await CTX.api("/api/desk/launch/ideate", {
        method: "POST",
        body: { prompt: st.prompt, scans: picked, copy_bank: st.copyBank },
      });
      st.variants = res.copy_variants || [];
      st.enhancementsOff = res.enhancements_off || [];
      const gen = res.draft || {};
      S.draft = {
        ...freshDraft(),
        ...gen,
        id: S.draft.id,
        campaign: { ...clone(D.campaign), ...(gen.campaign || {}) },
        adsets: (gen.adsets && gen.adsets.length) ? gen.adsets : [freshAdset()],
        ads: (gen.ads && gen.ads.length) ? gen.ads : S.draft.ads,
        setup: { optimization_goal: D.setup.optimization_goal, ...(gen.setup || {}) },
      };
      S.sel = 0;
      S.dirty = true;
      await save();
      draw();
      paintSteps();
      K.toast(`Campaign ready: ${res.full_name || fullName()}. Review levers or jump straight to Publish.`, "ok");
    } catch (e) { K.toast(e.message, "err"); }
    st.busy = "";
    renderStudio(host);
  }

  /* ------------------------------------------------------------------ step 4: review */
  async function stepReview(box) {
    const d = S.draft, c = d.campaign;
    const summary = h("div", { class: "la-review" });
    const checksBox = h("div", { class: "la-cks" }, h("p", { class: "muted" }, "Checking"));
    const callsBox = h("div");
    const pres = D.options.presets;
    const audName = (id) => { for (const k of ["lookalike", "retargeting", "buyers"]) { const x = (D.audiences[k] || []).find((y) => y.id === id); if (x) return x.name; } return id; };
    const adCount = d.adsets.reduce((tot, _, ai) => tot + d.ads.filter((ad) => !Array.isArray(ad.adset_indexes) || !ad.adset_indexes.length || ad.adset_indexes.includes(ai)).length, 0);
    const canPublish = D.mode === "publish";
    if (S.publishLive === undefined) S.publishLive = false;

    summary.append(
      h("h3", { class: "la-h3" }, "Campaign"),
      h("dl", { class: "la-kv" }, kv("Name", fullName()), kv("Objective", OBJ[c.objective] || c.objective), kv("Budget", cbo() ? `${fmt.inr(c.daily_budget)} a day, campaign (CBO)` : "Per ad set (ABO)"),
        kv("Optimise for", GOAL[d.setup.optimization_goal] || d.setup.optimization_goal), kv("Bidding", "Highest volume"),
        kv("Meta enhancements", "All OFF (no auto-translation, touch-ups, music, or AI text)"),
        kv("Starts", S.publishLive && canPublish ? "Publish LIVE in Meta" : "Meta Draft / Paused")),
      h("h3", { class: "la-h3" }, `Ad sets (${d.adsets.length})`),
      h("table", { class: "t la-t" }, h("thead", null, h("tr", null, ["Ad set", "Audience", "Ages", "Gender", "Placements", "Leave out", !cbo() ? "Budget" : null].filter(Boolean).map((x) => h("th", null, x)))),
        h("tbody", null, d.adsets.map((a) => h("tr", null,
          h("td", { "data-label": "Ad set" }, a.name || autoName(a)),
          h("td", { "data-label": "Audience" }, pres[a.preset] + ((a.include || []).length ? ` (${a.include.length})` : ""), (a.include || []).length ? K.help(a.include.map(audName).join(", ")) : null),
          h("td", { class: "num", "data-label": "Ages" }, `${a.age_min}-${a.age_max}`),
          h("td", { "data-label": "Gender" }, ({ all: "All", women: "Women", men: "Men" })[a.gender]),
          h("td", { "data-label": "Placements" }, a.placements === "manual" ? `Manual (${(a.positions || []).length})` : "Advantage+", a.placements === "manual" ? K.help((a.positions || []).map(posLabel).join(", ")) : null),
          h("td", { class: "num", "data-label": "Leave out" }, String((a.exclusions || []).length), (a.exclusions || []).length ? K.help(a.exclusions.map(audName).join(", ")) : null),
          !cbo() ? h("td", { class: "num", "data-label": "Budget" }, fmt.inr(a.daily_budget)) : null)))),
      h("h3", { class: "la-h3" }, `Ads (${d.ads.length} creatives, ${adCount} ads)`),
      d.ads.length ? h("div", { class: "la-rads" }, d.ads.map((ad) => h("div", { class: "la-rad" }, media(ad, "la-th"),
        h("span", null, ad.name || ad.label || "New creative"),
        h("small", { class: "muted" }, [ad.aspect, ad.primary_texts && ad.primary_texts.length > 1 ? `${ad.primary_texts.length} copy variants` : null, ad.source === "existing" ? "Past" : "New"].filter(Boolean).join(" · "))))) : h("p", { class: "la-none" }, "No ads yet"),
      h("h3", { class: "la-h3" }, "Meta calls (via Claude subscription)", K.help({ body: "Executed through your Claude subscription + Meta MCP connector. Every creative opts out of all Meta enhancements.", more: "launch-create-paused" })), callsBox);

    const btn = h("button", { type: "button", class: "btn primary la-go", disabled: true },
      S.publishLive && canPublish ? "Create & Publish live in Meta" : "Create in Meta as a draft");
    const modeNote = h("small", { class: "la-fs" }, "");
    const updateModeUI = () => {
      btn.textContent = D.mode === "read" ? "Write plan (dry run)" : (S.publishLive && canPublish ? "Create & Publish live in Meta" : "Create in Meta as a draft");
      modeNote.textContent = D.mode === "read"
        ? "Dry run: the plan is saved, nothing is sent."
        : S.publishLive && canPublish
          ? "Claude creates the campaign, ad sets & ads, then activates it live in Meta."
          : "Staged as a draft/paused in Ads Manager via Claude. Nothing spends until published.";
    };
    updateModeUI();

    const modeSeg = canPublish ? h("div", { class: "la-pub-mode" },
      h("span", { class: "la-pub-lbl" }, "Launch action"),
      K.seg([{ value: "draft", label: "Save as Draft" }, { value: "live", label: "Publish live" }], S.publishLive ? "live" : "draft", (v) => {
        S.publishLive = (v === "live");
        updateModeUI();
      }, { small: true }).el) : null;

    // Autonomy guardrail control
    const autoBox = h("div", { class: "la-auto" });
    CTX.api("/api/desk/launch/autonomy").then((au) => {
      if (!autoBox.isConnected) return;
      const sel = h("select", { class: "field sm", "aria-label": "Autonomy level" },
        h("option", { value: "draft_only", selected: au.level === "draft_only" || null }, "Draft only (safest)"),
        h("option", { value: "human_review", selected: au.level === "human_review" || null }, "Human review → Publish"),
        h("option", { value: "autonomous_guardrailed", selected: au.level === "autonomous_guardrailed" || null }, `Autonomous (cap ${fmt.inr(au.max_daily_budget)}/d)`));
      sel.addEventListener("change", async () => {
        try {
          await CTX.api("/api/desk/launch/autonomy", { method: "POST", body: { level: sel.value } });
          K.toast("Launch autonomy updated.", "ok");
        } catch (e) { K.toast(e.message, "err"); }
      });
      autoBox.replaceChildren(h("span", { class: "la-pub-lbl" }, "Autonomy guardrail"), sel);
    }).catch(() => {});

    const result = h("div", { class: "la-result" });
    btn.addEventListener("click", () => confirmCreate(btn, result));
    K.layout(box, "launch-review", [
      K.card({ id: "la-sum", title: "Everything", span: 8, body: summary }),
      K.card({ id: "la-ck", title: "Checks & Execute", span: 4, help: { body: "Red dots stop the create. The rest are worth a look.", more: "launch-checks" },
        body: h("div", null, checksBox, modeSeg, btn, modeNote, autoBox, result) }),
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
        : h("p", { class: "la-ok" }, h("i", { "aria-hidden": "true" }), "Ready to launch · Meta enhancements OFF"));
    btn.disabled = !r.ok || null;
    if (r.calls) {
      const by = {};
      r.calls.forEach((x) => { by[x.tool] = (by[x.tool] || 0) + 1; });
      callsBox.replaceChildren(h("dl", { class: "la-kv" }, Object.entries(by).map(([t, n]) => kv(t.replace("ads_create_", "Create ").replace("_", " "), `${n} × ${S.publishLive && canPublish ? "create + publish" : "draft"}`))),
        (r.pending || []).length ? h("small", { class: "la-fs" }, `${r.pending.length} new file${r.pending.length > 1 ? "s" : ""} to upload to Meta first`) : null);
    } else callsBox.replaceChildren(h("p", { class: "la-none" }, "Fix the red checks to see the calls"));
  }
  function confirmCreate(btn, result) {
    const d = S.draft;
    const goLive = !!(S.publishLive && D.mode === "publish");
    UI.modal({
      title: goLive ? "Create & Publish live in Meta" : "Create in Meta as a draft",
      body(b) {
        const news = d.ads.filter((a) => a.source !== "existing").length;
        b.append(h("dl", { class: "la-kv" }, kv("Campaign", fullName()), kv("Ad sets", String(d.adsets.length)), kv("Ads", String(d.ads.length * d.adsets.length)),
          kv("New files", String(news)), kv("Daily budget", fmt.inr(dailyTotal())),
          kv("Enhancements", "All Meta enhancements & auto-translations OFF"),
          kv("Status after", goLive ? "ACTIVE (live spending)" : "Draft in Ads Manager (or paused)"),
          kv("Runner", "Claude subscription + Meta MCP")),
          h("p", { class: "la-fs" }, D.mode === "read" ? "Dry run: the plan is written, nothing goes to Meta."
            : goLive ? "Claude will upload your creatives, build the campaign, and switch it ACTIVE in Meta immediately."
              : "Claude builds it in Meta now. Nothing spends until someone publishes it."));
      },
      actions: [{ label: "Cancel" }, { label: D.mode === "read" ? "Write the plan" : goLive ? "Publish live now" : "Create draft", kind: "primary", onClick: () => { create(btn, result, goLive); } }],
    });
  }
  async function create(btn, result, publishLive = false) {
    btn.disabled = true;
    try {
      const r = await CTX.api("/api/desk/launch/create", { method: "POST", body: { draft: S.draft, publish_live: publishLive } });
      if (r.status === "running") { follow(r, result); loadDrafts(); return; }
      result.replaceChildren(h("div", { class: "la-done" }, h("b", null, r.status === "dry_run" ? "Plan written" : r.status === "waiting_for_agent" ? "Queued for the agent" : "Not made"),
        h("small", null, r.result), h("small", { class: "muted num" }, `${r.ticket_id} · ${r.plan_file}`)));
      K.toast(r.status === "dry_run" ? "Dry run: plan written, nothing sent." : r.result, r.status === "failed" ? "err" : "ok");
      loadDrafts();
    } catch (e) { K.toast(e.message, "err"); btn.disabled = false; }
  }
  /** live create: a dot + one line, polled every 3 s until Meta has it (or it stopped) */
  function follow(r, result) {
    const dot = h("i", { "aria-hidden": "true" }), line = h("b", null, "Creating in Meta via Claude"), sub = h("small", null, ""), foot = h("small", { class: "muted num" }, r.ticket_id);
    const pubNow = h("button", { type: "button", class: "btn line sm" }, "Publish live now");
    const box = h("div", { class: "la-done la-run", "data-state": "running", role: "status", "aria-live": "polite" }, h("div", { class: "la-runl" }, dot, line), sub, foot);
    result.replaceChildren(box);
    const paint = (st) => {
      box.dataset.state = st.status;
      if (st.status === "running") {
        if (pubNow.parentNode) pubNow.remove();
        line.textContent = st.step ? `Claude → Meta: step ${st.step} of ${st.of}, ${st.label}` : "Claude → Meta: starting";
        sub.textContent = st.publish_live ? "Creating objects and activating live in Meta." : "Staging as draft/paused. Nothing spends until published.";
        return false;
      }
      if (st.status === "created") {
        if (st.published_live) {
          line.textContent = "Published live in Meta";
          sub.textContent = `Campaign ${st.campaign_id} is now ACTIVE.`;
          if (pubNow.parentNode) pubNow.remove();
        } else {
          line.textContent = st.staged_as_draft ? "Staged in Ads Manager as a draft" : "Created paused in Meta";
          sub.textContent = st.publish_error ? `Created paused (${st.publish_error})` : "Review in Ads Manager or click Publish live below.";
          if (D.mode === "publish" && st.campaign_id) {
            if (!pubNow.parentNode) box.appendChild(pubNow);
            pubNow.onclick = async () => {
              if (!window.confirm(`Publish campaign ${st.campaign_id} LIVE in Meta now?`)) return;
              pubNow.disabled = true; pubNow.textContent = "Publishing via Claude…";
              try {
                const pr = await CTX.api("/api/desk/launch/publish", { method: "POST", body: { campaign_id: st.campaign_id, ticket_id: r.ticket_id } });
                if (pr.ok) {
                  line.textContent = "Published live in Meta";
                  sub.textContent = pr.result;
                  if (pubNow.parentNode) pubNow.remove();
                  K.toast("Campaign published live in Meta!", "ok");
                } else {
                  K.toast(pr.error || "Publish failed", "err");
                  pubNow.disabled = false; pubNow.textContent = "Publish live now";
                }
              } catch (e) { K.toast(e.message, "err"); pubNow.disabled = false; pubNow.textContent = "Publish live now"; }
            };
          }
        }
        foot.replaceChildren(`Campaign ${st.campaign_id} · ${r.ticket_id} · `,
          h("a", { href: st.ads_manager, target: "_blank", rel: "noopener noreferrer" }, "Open Ads Manager"));
        K.toast(st.published_live ? "Campaign published live in Meta!" : (st.staged_as_draft ? "Staged in Ads Manager as a draft." : "Created paused in Meta."), "ok");
      } else {
        if (pubNow.parentNode) pubNow.remove();
        line.textContent = "Not made";
        sub.textContent = st.result || st.error || "It stopped.";
        K.toast("The create stopped. See the status card below.", "err");
      }
      loadDrafts();
      return true;
    };
    let fails = 0;
    const tick = async () => {
      if (!result.isConnected) return;
      try {
        const st = await CTX.api(`/api/desk/launch/status?id=${encodeURIComponent(r.ticket_id)}`);
        fails = 0;
        if (paint(st)) return;
      } catch (e) { if (++fails >= 5) { line.textContent = "Lost track of the create"; sub.textContent = e.message; return; } }
      setTimeout(tick, 3000);
    };
    paint({ status: "running", step: 0, publish_live: !!r.publish_live });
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

  /* ------------------------------------------------------------------ Autonomous Zero-Friction Launch (v4) */
  function renderAutoView(autoHost, manualWrap) {
    const isManual = S.viewMode === "manual";
    manualWrap.hidden = !isManual;
    autoHost.hidden = isManual;

    const topBar = h("div", { class: "la-topbar" },
      h("div", { class: "la-tb-left" },
        h("span", { class: "la-st-badge" }, "Autonomous"),
        h("span", { class: "muted sm" }, "Powered by your 12 Playbooks · Gemini Vision & Voice · Claude + Meta MCP")),
      h("div", { class: "la-tb-right" },
        h("a", { href: "#plan", class: "btn line sm" }, "Creative Studio →"),
        h("a", { href: "#playbooks", class: "btn line sm" }, "Edit 12 Playbooks →"),
        h("button", { type: "button", class: "btn text sm", onclick: () => {
          S.viewMode = isManual ? "auto" : "manual";
          renderAutoView(autoHost, manualWrap);
          if (S.viewMode === "manual") { draw(); paintSteps(); head(); }
        } }, isManual ? "← Back to Simple Launch" : "Manual 4-step editor")));

    const barSlot = ROOT.querySelector(".la-top-slot");
    if (barSlot) barSlot.replaceChildren(topBar);
    if (isManual) return;

    const A = S.auto;
    const nodes = [];

    if (A.proposal) {
      nodes.push(renderProposalTree(autoHost, manualWrap));
    } else {
      nodes.push(renderDropHero(autoHost, manualWrap));
    }
    nodes.push(renderHistoryCard());
    autoHost.replaceChildren(...nodes.filter(Boolean));
  }

  let _autoRec = null, _autoStream = null, _autoChunks = [], _autoTick = 0;

  async function toggleAutoVoice(autoHost, manualWrap) {
    const A = S.auto;
    // Stop active recording -> transcribe via Gemini Flash Audio
    if (A.recording && _autoRec) {
      try { _autoRec.stop(); } catch (e) { /* ignore */ }
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      // Fallback to browser SpeechRecognition when MediaRecorder is unavailable
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) { K.toast("Microphone capture is unavailable here — type your brief in the note box.", "err"); return; }
      const rec = new SR();
      rec.lang = "en-IN";
      rec.interimResults = false;
      A.recording = true;
      A.recSec = 0;
      renderAutoView(autoHost, manualWrap);
      rec.onresult = (e) => {
        const t = Array.from(e.results).map((r) => r[0].transcript).join(" ").trim();
        if (t) { A.note = (A.note ? A.note.trim() + " " : "") + t; K.toast("Voice brief added.", "ok"); }
      };
      rec.onerror = () => K.toast("Voice input stopped. Check mic permissions or type your note.", "err");
      rec.onend = () => { A.recording = false; renderAutoView(autoHost, manualWrap); };
      rec.start();
      return;
    }

    try {
      _autoStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      K.toast("Allow microphone access to speak your campaign brief.", "err");
      return;
    }
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"].find((m) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) || "";
    _autoChunks = [];
    _autoRec = mime ? new MediaRecorder(_autoStream, { mimeType: mime }) : new MediaRecorder(_autoStream);
    _autoRec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) _autoChunks.push(ev.data); };
    _autoRec.onstop = async () => {
      clearInterval(_autoTick);
      if (_autoStream) { _autoStream.getTracks().forEach((tr) => tr.stop()); _autoStream = null; }
      A.recording = false;
      const blob = new Blob(_autoChunks, { type: (_autoRec && _autoRec.mimeType) || "audio/webm" });
      _autoRec = null;
      _autoChunks = [];
      if (blob.size < 200) { renderAutoView(autoHost, manualWrap); return; }
      A.transcribing = true;
      renderAutoView(autoHost, manualWrap);
      try {
        const b64 = await new Promise((resolve, reject) => {
          const fr = new FileReader();
          fr.onload = () => resolve(String(fr.result || ""));
          fr.onerror = () => reject(new Error("Could not read recording"));
          fr.readAsDataURL(blob);
        });
        const res = await CTX.api("/api/desk/launch/transcribe", {
          method: "POST",
          body: { audio_base64: b64, mime_type: blob.type || "audio/webm" },
        });
        if (res && res.text) {
          A.note = (A.note ? A.note.trim() + " " : "") + res.text.trim();
          K.toast("Voice brief transcribed and added.", "ok");
        }
      } catch (err) {
        K.toast(err.message || "Could not transcribe voice note.", "err");
      }
      A.transcribing = false;
      renderAutoView(autoHost, manualWrap);
    };

    A.recording = true;
    A.recSec = 0;
    _autoRec.start();
    _autoTick = setInterval(() => {
      A.recSec = (A.recSec || 0) + 1;
      const btn = ROOT && ROOT.querySelector(".la-mic-btn");
      if (btn) btn.querySelector("span").textContent = `Listening 0:${String(A.recSec).padStart(2, "0")} · Stop`;
      if (A.recSec >= 75 && _autoRec && _autoRec.state === "recording") _autoRec.stop();
    }, 1000);
    renderAutoView(autoHost, manualWrap);
  }

  function moveItem(arr, from, to) {
    if (!Array.isArray(arr) || from === to || from < 0 || to < 0 || from >= arr.length || to >= arr.length) return false;
    const [item] = arr.splice(from, 1);
    arr.splice(to, 0, item);
    return true;
  }

  async function runOrganize(autoHost, manualWrap, opts = {}) {
    const A = S.auto;
    if (!A.uploads.length) { A.orgMeta = null; return; }
    A.organizing = true;
    renderAutoView(autoHost, manualWrap);
    try {
      const names = {};
      for (const u of A.uploads) names[u.file] = u.name;
      const r = await CTX.api("/api/desk/launch/organize", {
        method: "POST",
        body: {
          uploads: A.uploads.map((u) => u.file),
          names,
          note: (A.note || "").trim(),
          force_format: opts.forceFormat || (A.userFormatLocked ? A.adFormat : ""),
        },
      });
      const byFile = new Map(A.uploads.map((u) => [u.file, u]));
      const next = [];
      for (const it of (r.items || [])) {
        const prev = byFile.get(it.upload);
        if (!prev) continue;
        byFile.delete(it.upload);
        next.push({
          ...prev,
          aspect: it.aspect || prev.aspect || "",
          placementFamily: it.placement_family || (it.aspect === "9:16" ? "stories_reels" : "feeds"),
          targetPlacementsLabel: it.target_placements_label || (it.aspect === "9:16" ? "Stories & Reels (9:16)" : "Feeds & Explore"),
          role: it.role || prev.role || "",
          headline: prev.userEditedHeadline ? prev.headline : (it.headline || prev.headline || ""),
          subheadline: prev.userEditedSubheadline ? prev.subheadline : (it.subheadline || prev.subheadline || ""),
          destUrl: (prev.userEditedUrl && prev.destUrl) ? prev.destUrl : (it.link_url || prev.destUrl || ""),
          urlPageTitle: it.url_page_title || prev.urlPageTitle || "",
          urlSource: it.url_source || prev.urlSource || "",
        });
      }
      for (const rem of byFile.values()) next.push(rem);
      A.uploads = next;
      if (!A.userFormatLocked || opts.forceFormat) {
        A.adFormat = opts.forceFormat || r.recommended_format || "individual";
      }
      // Hard UI guard: never leave mixed 9:16 + Feed stuck in single 'carousel'
      if (r.has_mixed_aspects && A.adFormat === "carousel") {
        A.adFormat = r.can_split ? "split" : "individual";
      }
      A.orgMeta = {
        recommended_format: r.recommended_format,
        confidence: r.confidence,
        format_reason: r.format_reason,
        has_mixed_aspects: !!r.has_mixed_aspects,
        can_split: !!r.can_split,
        can_single_carousel: r.can_single_carousel !== false,
        placement_groups: r.placement_groups || [],
        has_defined_order: !!r.has_defined_order,
        order_reason: r.order_reason,
        ai: !!r.ai,
      };
    } catch (e) {
      K.toast(`Could not auto-order creatives: ${e.message}`, "warn");
    }
    A.organizing = false;
    renderAutoView(autoHost, manualWrap);
  }

  async function loadDriveIntoTray(autoHost, manualWrap) {
    const A = S.auto;
    const url = (A.driveUrl || "").trim();
    if (!url) { K.toast("Paste a Google Drive folder, file, or Google Doc link first.", "err"); return; }
    A.busy = "Loading creatives from Google Drive…";
    renderAutoView(autoHost, manualWrap);
    try {
      const r = await CTX.api("/api/desk/launch/drive_import", { method: "POST", body: { url } });
      const files = r.files || [];
      let added = 0;
      for (const f of files) {
        if (!f.upload || A.uploads.some((x) => x.file === f.upload)) continue;
        A.uploads.push({
          file: f.upload,
          name: f.original_name || f.upload,
          url: `/api/desk/launch/upload?name=${encodeURIComponent(f.upload)}`,
          video: f.kind === "video" || VIDEO_RE.test(f.upload),
          aspect: f.aspect || "",
          role: "",
          headline: "",
          subheadline: "",
          destUrl: "",
        });
        added += 1;
      }
      if (r.copy_text && !(A.sampleCopy || "").trim()) {
        A.sampleCopy = r.copy_text;
      }
      if (added) {
        A.driveUrl = "";
        K.toast(`Loaded ${added} creative${added > 1 ? "s" : ""} from Drive${r.copy_text ? " + ad copy doc" : ""}.`, "ok");
      } else if (r.copy_text) {
        A.driveUrl = "";
        K.toast("Imported ad copy from Google Doc into Sample Copy.", "ok");
      } else {
        K.toast("No new media files found in that Drive link.", "warn");
      }
      A.busy = "";
      renderAutoView(autoHost, manualWrap);
      if (A.uploads.length >= 2) {
        await runOrganize(autoHost, manualWrap);
      }
    } catch (e) {
      A.busy = "";
      K.toast(e.message || "Drive import failed", "err");
      renderAutoView(autoHost, manualWrap);
    }
  }

  function renderDropHero(autoHost, manualWrap) {
    const A = S.auto;
    const fileInp = h("input", { type: "file", multiple: true, accept: MEDIA_ACCEPT, hidden: true });
    const readFileData = (f) => new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(String(fr.result || ""));
      fr.onerror = () => reject(new Error("Could not read file"));
      fr.readAsDataURL(f);
    });
    async function handleFiles(fileList) {
      const arr = Array.from(fileList || []);
      if (!arr.length) return;
      A.busy = `Uploading ${arr.length} file${arr.length > 1 ? "s" : ""}…`;
      renderAutoView(autoHost, manualWrap);
      let added = 0;
      for (const f of arr) {
        if (f.size > MAX_UPLOAD_BYTES) { K.toast(`${f.name}: over 120 MB limit`, "err"); continue; }
        try {
          const data = await readFileData(f);
          const j = await CTX.api("/api/desk/launch/upload", { method: "POST", body: { name: f.name, type: f.type || "", data } });
          const upName = j.upload || j.file;
          A.uploads.push({
            file: upName, name: f.name,
            url: `/api/desk/launch/upload?name=${encodeURIComponent(upName)}`,
            video: j.kind === "video" || VIDEO_RE.test(upName),
            aspect: "", role: "", headline: "", subheadline: "", destUrl: "",
          });
          added += 1;
        } catch (e) { K.toast(`${f.name}: ${e.message}`, "err"); }
      }
      A.busy = "";
      renderAutoView(autoHost, manualWrap);
      if (added && A.uploads.length >= 2) {
        await runOrganize(autoHost, manualWrap);
      }
    }
    fileInp.addEventListener("change", () => { handleFiles(fileInp.files); fileInp.value = ""; });

    const drop = h("div", { class: "la-hero-drop",
      ondragover: (e) => { e.preventDefault(); drop.classList.add("over"); },
      ondragleave: () => drop.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); drop.classList.remove("over"); handleFiles(e.dataTransfer?.files); },
      onclick: () => !A.busy && fileInp.click() },
      h("span", { class: "la-hero-ic", html: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V4m0 0-4 4m4-4 4 4"/><path d="M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg>' }),
      h("strong", null, "Drop creatives here or click to upload"),
      h("span", { class: "muted" }, "MP4, MOV, WEBM, MKV, AVI, JPG, PNG, WEBP, GIF & more — drop one or multiple catalog/carousel creatives together"),
      fileInp);

    const driveInp = h("input", { class: "field la-hero-drive", type: "url",
      placeholder: "Or paste a Google Drive folder, file, or Google Doc link…", value: A.driveUrl || "" });
    driveInp.addEventListener("input", () => { A.driveUrl = driveInp.value; });
    driveInp.addEventListener("keydown", (e) => { if (e.key === "Enter" && (A.driveUrl || "").trim()) { e.preventDefault(); loadDriveIntoTray(autoHost, manualWrap); } });
    const driveLoadBtn = h("button", {
      type: "button", class: "btn line sm la-drv-btn",
      disabled: !!A.busy || !!A.organizing,
      onclick: () => loadDriveIntoTray(autoHost, manualWrap),
    }, "Load Drive files");
    const driveRow = h("div", { class: "la-drv-row" }, driveInp, driveLoadBtn);

    const noteInp = h("input", { class: "field sm la-hero-note", type: "text",
      placeholder: "Speak or type extra context (e.g. 'BFCM carousel, start with 5% budget, use ABO, exclude 18-24, push gross profit/order')…", value: A.note || "" });
    noteInp.addEventListener("input", () => { A.note = noteInp.value; });

    const micIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v4M9 21h6"/></svg>';
    const micBtn = h("button", {
      type: "button",
      class: ["btn", A.recording ? "la-mic-btn rec" : "line sm la-mic-btn"],
      disabled: !!A.busy || !!A.transcribing,
      title: A.recording ? "Stop recording & transcribe" : "Speak additional campaign context (BFCM, 5% budget, ABO/CBO, ages, carousel, existing campaign…)",
      onclick: () => toggleAutoVoice(autoHost, manualWrap),
    },
      h("i", { class: "la-mic-ic", html: micIcon }),
      h("span", null, A.transcribing ? "Transcribing…" : A.recording ? `Listening 0:${String(A.recSec || 0).padStart(2, "0")} · Stop` : "Speak"));

    const quickTags = [
      ["BFCM ad", "This is a BFCM ad"],
      ["Carousel ad", "make this a carousel"],
      ["5% daily budget", "start with a budget of 5%"],
      ["Exclude 18–24", "exclude 18-24"],
      ["Use ABO", "use ABO"],
      ["High GP / order", "maximize gross profit per order"],
      ["Add to existing", "add to existing campaign"],
    ];
    const quickBar = h("div", { class: "la-quick-ctx" },
      h("small", { class: "muted" }, "Quick context:"),
      ...quickTags.map(([lbl, phrase]) => h("button", {
        type: "button", class: "la-qchip",
        onclick: () => {
          const cur = (A.note || "").trim();
          if (!cur.toLowerCase().includes(phrase.toLowerCase())) {
            A.note = cur ? `${cur}, ${phrase}` : phrase;
            noteInp.value = A.note;
          }
          if (phrase.includes("carousel") && A.uploads.length >= 2) {
            A.adFormat = "carousel"; A.userFormatLocked = true;
            renderAutoView(autoHost, manualWrap);
          }
        },
      }, `+ ${lbl}`)));

    const selN = (cur, label, onSet) => {
      const s = h("select", { class: "field sm", "aria-label": label }, [1, 2, 3, 4, 5].map((n) => h("option", { value: String(n), selected: n === cur || null }, `${n} ${label}`)));
      s.addEventListener("change", () => onSet(+s.value));
      return s;
    };
    const optSeg = K.seg([
      { value: "roas", label: "ROAS first" },
      { value: "poas", label: "Profit margin" },
      { value: "gp_per_order", label: "Gross profit / order" },
    ], A.optimizeFor, (v) => { A.optimizeFor = v; }, { small: true });

    const meta = A.orgMeta;
    const nStories = A.uploads.filter((u) => u.aspect === "9:16" || u.placementFamily === "stories_reels").length;
    const nFeeds = A.uploads.length - nStories;
    const hasMixed = !!(meta?.has_mixed_aspects || (nStories > 0 && nFeeds > 0));
    const canSplit = !!(meta?.can_split || (hasMixed && nFeeds >= 2));
    const isSplit = A.adFormat === "split" && canSplit;
    const isCarousel = !hasMixed && A.adFormat === "carousel" && A.uploads.length >= 2;
    let orgBar = null;
    if (A.uploads.length >= 2) {
      let fmtControl = null;
      if (hasMixed) {
        if (canSplit) {
          fmtControl = K.seg([
            { value: "split", label: `Split: ${nStories} Stories + ${Math.min(nFeeds, 10)}-card Feed Carousel` },
            { value: "individual", label: `Individual Ads (${A.uploads.length} placement-routed)` },
          ], isSplit ? "split" : "individual", (v) => {
            A.adFormat = v;
            A.userFormatLocked = true;
            renderAutoView(autoHost, manualWrap);
          }, { small: true }).el;
        } else {
          fmtControl = h("span", { class: "la-tag ai" }, `Placement-routed Individual Ads (${nStories} Story 9:16 + ${nFeeds} Feed)`);
        }
      } else {
        fmtControl = K.seg([
          { value: "carousel", label: `Carousel (${Math.min(A.uploads.length, 10)} cards)` },
          { value: "individual", label: `Individual Ads (${A.uploads.length})` },
        ], isCarousel ? "carousel" : "individual", (v) => {
          A.adFormat = v;
          A.userFormatLocked = true;
          renderAutoView(autoHost, manualWrap);
        }, { small: true }).el;
      }
      const reorgBtn = h("button", {
        type: "button", class: "btn line sm",
        disabled: !!A.organizing || !!A.busy,
        onclick: () => runOrganize(autoHost, manualWrap, { forceFormat: isSplit ? "split" : isCarousel ? "carousel" : "individual" }),
      }, A.organizing ? "Checking order…" : "Re-auto-order");
      const badgeTxt = A.organizing
        ? "Analyzing aspect ratios, placements & sequence…"
        : hasMixed
          ? "Placement-matched · 9:16 → Stories/Reels, Feed → Feeds"
          : meta?.has_defined_order
            ? "Sequence detected · Drag to reorder"
            : meta?.ai
              ? "AI auto-ordered · Drag to reorder"
              : "Drag cards to set order";
      orgBar = h("div", { class: "la-org-bar" },
        h("div", { class: "la-org-top" },
          fmtControl,
          h("span", { class: "la-tag ai" }, badgeTxt),
          reorgBtn),
        meta ? h("small", { class: "muted la-org-why" }, [meta.format_reason, meta.order_reason].filter(Boolean).join(" ")) : null);
    }

    const chips = A.uploads.length ? h("div", { class: ["la-up-list", (isCarousel || isSplit) && "carousel"] }, A.uploads.map((u, idx) => {
      const isCardRow = isCarousel || (isSplit && u.aspect !== "9:16" && u.placementFamily !== "stories_reels");
      const hlInp = isCardRow ? h("input", {
        class: "field sm la-card-hl", type: "text", maxLength: 60,
        placeholder: `Card headline (1 per card, ≤ 40 chars)…`,
        value: u.headline || "",
      }) : null;
      if (hlInp) hlInp.addEventListener("input", () => { u.headline = hlInp.value; u.userEditedHeadline = true; });

      const subInp = isCardRow ? h("input", {
        class: "field sm la-card-sub", type: "text", maxLength: 45,
        placeholder: "Sub-headline (≤ 30 chars)…",
        value: u.subheadline || "",
      }) : null;
      if (subInp) subInp.addEventListener("input", () => { u.subheadline = subInp.value; u.userEditedSubheadline = true; });

      const uInp = h("input", {
        class: "field sm la-up-url", type: "url",
        placeholder: u.urlPageTitle ? `Auto: ${u.urlPageTitle} (+ UTMs) — or paste URL…` : "Landing URL (leave blank to auto-match site page + UTMs)…",
        value: u.destUrl || "",
      });
      uInp.addEventListener("input", () => { u.destUrl = uInp.value; u.userEditedUrl = true; });

      const routeLbl = u.targetPlacementsLabel || (u.aspect === "9:16" ? "Stories & Reels (9:16)" : u.aspect ? "Feeds & Explore" : "");
      const row = h("div", {
        class: ["la-up-row", "la-drag-row", isCardRow && "la-car-card"],
        draggable: A.uploads.length >= 2,
      },
        A.uploads.length >= 2 ? h("div", { class: "la-drag-ctl" },
          h("span", { class: "la-drag-grip", title: "Drag to reorder" }, "⋮⋮"),
          h("span", { class: "la-ord-num" }, `#${idx + 1}`),
          h("div", { class: "la-ord-btns" },
            h("button", { type: "button", class: "la-mv-btn", disabled: idx === 0, title: "Move up", onclick: (e) => { e.stopPropagation(); if (moveItem(A.uploads, idx, idx - 1)) renderAutoView(autoHost, manualWrap); } }, "↑"),
            h("button", { type: "button", class: "la-mv-btn", disabled: idx === A.uploads.length - 1, title: "Move down", onclick: (e) => { e.stopPropagation(); if (moveItem(A.uploads, idx, idx + 1)) renderAutoView(autoHost, manualWrap); } }, "↓"))) : null,
        u.video ? h("video", { class: "la-up-th", src: u.url, muted: true }) : h("img", { class: "la-up-th", src: u.url, alt: u.name }),
        h("div", { class: "la-up-body" },
          h("div", { class: "la-up-head" },
            h("span", { class: "la-up-nm", title: u.name }, u.name),
            u.role ? h("span", { class: "la-tag ai" }, u.role) : null,
            u.aspect ? h("span", { class: "la-tag" }, u.aspect) : null,
            routeLbl ? h("span", { class: "la-tag" }, `→ ${routeLbl}`) : null,
            isSplit && isCardRow ? h("span", { class: "la-tag ai" }, "Feed Carousel card") : null,
            isCarousel && idx >= 10 ? h("span", { class: "la-tag" }, "Extra ad (past 10-card limit)") : null),
          isCardRow ? h("div", { class: "la-card-copy" }, hlInp, subInp) : null,
          uInp),
        h("button", { type: "button", class: "la-up-rm", "aria-label": "Remove", onclick: (e) => {
          e.stopPropagation();
          A.uploads.splice(idx, 1);
          if (A.uploads.length < 2) { A.adFormat = "auto"; A.orgMeta = null; A.userFormatLocked = false; }
          renderAutoView(autoHost, manualWrap);
        } }, "×"));

      if (A.uploads.length >= 2) {
        row.addEventListener("mousedown", (e) => {
          row.draggable = !e.target.closest("input,select,textarea,button");
        });
        row.addEventListener("mouseup", () => { row.draggable = true; });
        row.addEventListener("dragstart", (e) => {
          A.dragIdx = idx;
          row.classList.add("dragging");
          e.dataTransfer.effectAllowed = "move";
          try { e.dataTransfer.setData("text/plain", String(idx)); } catch (err) { /* ignore */ }
        });
        row.addEventListener("dragend", () => { A.dragIdx = null; row.classList.remove("dragging"); });
        row.addEventListener("dragover", (e) => { e.preventDefault(); if (A.dragIdx !== null && A.dragIdx !== idx) row.classList.add("over"); });
        row.addEventListener("dragleave", () => row.classList.remove("over"));
        row.addEventListener("drop", (e) => {
          e.preventDefault();
          row.classList.remove("over");
          const from = A.dragIdx;
          A.dragIdx = null;
          if (from !== null && from !== idx && moveItem(A.uploads, from, idx)) {
            renderAutoView(autoHost, manualWrap);
          }
        });
      }
      return row;
    })) : null;

    const destUrlInp = h("input", {
      class: "field sm la-dest-url", type: "url",
      placeholder: "Optional landing page URL (leave blank to auto-match each creative to the right site page + UTMs)…",
      value: A.destinationUrl || "",
    });
    destUrlInp.addEventListener("input", () => { A.destinationUrl = destUrlInp.value; });

    const goBtn = h("button", { type: "button", class: "btn primary la-hero-go", disabled: !!A.busy || !!A.recording || !!A.transcribing || !!A.organizing, onclick: () => runAutonomous(autoHost, manualWrap) },
      A.busy ? A.busy : isSplit ? `Build split campaign (${nStories} Stories + ${Math.min(nFeeds, 10)}-card Carousel)` : isCarousel ? `Build ${Math.min(A.uploads.length, 10)}-card Carousel campaign` : "Create campaign");

    const prog = (A.busy || A.organizing) ? h("div", { class: "la-auto-prog" },
      h("i", { class: "la-prog-dot" }),
      h("span", null, A.busy || "Running quick creative intelligence check (Carousel vs Individual + sequence order + card headlines)…")) : null;

    // Collapsible Sample Ad Copy + Emoji Style dropdown (optional — stays neatly tucked away when unused)
    const sampleTa = h("textarea", {
      class: "field la-sample-ta", rows: 3,
      placeholder: "Paste a sample ad copy from your client or writer… The agent will polish it, generate variations, and add emojis automatically.",
    });
    sampleTa.value = A.sampleCopy || "";
    sampleTa.addEventListener("input", () => { A.sampleCopy = sampleTa.value; });

    const emojiSel = h("select", { class: "field sm", "aria-label": "Emoji style" }, [
      ["tasteful", "Add tasteful emojis ✨"],
      ["rich", "Expressive emojis ✨💛🛍️"],
      ["none", "No emojis"],
    ].map(([v, l]) => h("option", { value: v, selected: (A.emojiStyle || "tasteful") === v || null }, l)));
    emojiSel.addEventListener("change", () => { A.emojiStyle = emojiSel.value; });

    const modeSel = h("select", { class: "field sm", "aria-label": "Sample copy variation style" }, [
      ["preserve", "Keep sample core + variations"],
      ["reimagine", "Reimagine using Ad Copy Playbook"],
    ].map(([v, l]) => h("option", { value: v, selected: (A.sampleMode || "preserve") === v || null }, l)));
    modeSel.addEventListener("change", () => { A.sampleMode = modeSel.value; });

    const sampleDrop = h("details", { class: "la-sample-det", open: !!(A.sampleCopy || "").trim() || null },
      h("summary", { class: "la-sample-sum" },
        h("span", null, "Paste sample ad copy (optional — create variations & add emojis)"),
        (A.sampleCopy || "").trim() ? h("span", { class: "la-tag ai" }, "Sample added") : null),
      h("div", { class: "la-sample-body" },
        sampleTa,
        h("div", { class: "la-sample-opts" }, emojiSel, modeSel)));

    return h("section", { class: "card la-hero" },
      h("div", { class: "la-hero-head" },
        h("div", null,
          h("h2", null, "Launch your next campaign"),
          h("p", { class: "muted" }, "Drop creatives or load a Google Drive folder. The agent automatically detects Carousel vs Individual Ads, arranges any sequence order (drag-and-drop to tweak), writes per-card headlines & sub-headlines, and applies all 12 Playbooks.")),
        h("span", { class: "la-enh-lock" }, "Meta enhancements OFF")),
      drop,
      orgBar,
      chips,
      h("div", { class: "la-hero-or" }, h("span", null, "or import from Drive")),
      driveRow,
      h("div", { class: "la-hero-opts" },
        selN(A.nPrimary, "primary copies", (v) => { A.nPrimary = v; }),
        isCarousel
          ? h("span", { class: "la-tag ai" }, "1 headline + sub-headline per carousel card")
          : selN(A.nHeadlines, "headlines", (v) => { A.nHeadlines = v; }),
        optSeg.el),
      h("div", { class: "la-voice-row" }, noteInp, micBtn),
      quickBar,
      !A.uploads.length ? destUrlInp : null,
      sampleDrop,
      prog,
      h("div", { class: "la-hero-foot" },
        h("small", { class: "muted" }, "Uses all 12 Playbooks (Value vs Conversions, Existing vs New Campaign, Visual Archetypes, ABO/CBO, Demographics, Placements, Enhancements) + Master Ad Copy Doc."),
        goBtn));
  }

  async function runAutonomous(autoHost, manualWrap) {
    const A = S.auto;
    if (!A.uploads.length && !(A.driveUrl || "").trim()) {
      K.toast("Drop at least one creative or paste a Google Drive link first.", "err");
      return;
    }
    A.busy = A.driveUrl ? "Importing from Drive, detecting Carousel/order, scanning visual archetypes & applying all 12 Playbooks…" : "Scanning visual archetypes with Gemini Vision & applying all 12 Playbooks…";
    renderAutoView(autoHost, manualWrap);
    try {
      const creativeUrls = {};
      const names = {};
      const cardSpecs = [];
      for (const u of A.uploads) {
        names[u.file] = u.name;
        if ((u.destUrl || "").trim()) creativeUrls[u.file] = u.destUrl.trim();
        cardSpecs.push({
          upload: u.file,
          original_name: u.name || "",
          role: u.role || "",
          headline: (u.headline || "").trim(),
          subheadline: (u.subheadline || "").trim(),
          link_url: (u.destUrl || "").trim(),
        });
      }
      const res = await CTX.api("/api/desk/launch/autonomous", {
        method: "POST",
        body: {
          uploads: A.uploads.map((u) => u.file),
          names: Object.keys(names).length ? names : undefined,
          drive_url: (A.driveUrl || "").trim() || undefined,
          ad_format: A.uploads.length >= 2 && ["carousel", "individual", "split"].includes(A.adFormat) ? A.adFormat : "auto",
          card_specs: cardSpecs.length ? cardSpecs : undefined,
          n_primary: A.nPrimary,
          n_headlines: A.nHeadlines,
          optimize_for: A.optimizeFor,
          note: (A.note || "").trim(),
          destination_url: (A.destinationUrl || "").trim() || undefined,
          creative_urls: Object.keys(creativeUrls).length ? creativeUrls : undefined,
          sample_copy: (A.sampleCopy || "").trim() || undefined,
          emoji_style: A.emojiStyle || "tasteful",
          sample_mode: A.sampleMode || "preserve",
        },
      });
      A.proposal = res;
      A.editCamp = false;
      A.editAdset = new Set();
      A.publishLive = false;
      S.draft = {
        ...freshDraft(),
        ...(res.draft || {}),
        campaign: { ...clone(D.campaign), ...((res.draft || {}).campaign || {}) },
        adsets: ((res.draft || {}).adsets || []).length ? res.draft.adsets : [freshAdset()],
        ads: (res.draft || {}).ads || [],
        setup: { optimization_goal: D.setup.optimization_goal, ...((res.draft || {}).setup || {}) },
      };
      S.dirty = true;
      await save();
      K.toast(`Campaign ready: ${res.full_name}. Review and publish in one click.`, "ok");
    } catch (e) {
      K.toast(e.message || "Could not build campaign", "err");
    }
    A.busy = "";
    renderAutoView(autoHost, manualWrap);
  }

  function renderProposalTree(autoHost, manualWrap) {
    const A = S.auto, P = A.proposal, d = S.draft, c = d.campaign;
    const pres = D.options.presets;
    const canPublish = D.mode === "publish";
    const resultBox = h("div", { class: "la-result" });

    // Normalize optional nested structures on draft.campaign so every inline control binds cleanly
    if (!c.schedule || typeof c.schedule !== "object") {
      const scCtx = P.sale_context || {};
      c.schedule = {
        start_date: scCtx.suggested_start_date || new Date().toISOString().slice(0, 10),
        start_time: "00:00",
        end_date: scCtx.suggested_end_date || "",
        end_time: scCtx.suggested_end_time || "23:59",
        auto_pause_on_end: !!scCtx.suggested_end_date,
      };
    }
    if (!c.value_rules || typeof c.value_rules !== "object") {
      const known = (P.value_rules_context?.known_rule_sets || [])[0];
      c.value_rules = { enabled: false, mode: "off", rule_set_id: known ? known.rule_set_id : "", note: "" };
    }
    if (!Array.isArray(P.headline_items)) {
      P.headline_items = (P.headlines || []).map((t) => ({ text: String(t || ""), selected: true }));
    }
    if (!Array.isArray(P.descriptions)) {
      P.descriptions = ["Free insured delivery", "Easy returns & exchange"];
    }

    const REELS_STORIES_SET = ["instagram:reels", "instagram:story", "facebook:facebook_reels", "facebook:story"];
    const FEEDS_SET = ["instagram:stream", "facebook:feed", "instagram:explore", "instagram:explore_home", "instagram:profile_feed", "facebook:profile_feed", "facebook:marketplace", "facebook:video_feeds"];
    const allPosList = (D.positions && Array.isArray(D.positions.all) && D.positions.all.length)
      ? D.positions.all
      : Array.from(new Set([...REELS_STORIES_SET, ...FEEDS_SET]));

    const syncCopyToAds = () => {
      const pList = (P.primary_texts || []).filter((x) => x.selected !== false && (x.text || "").trim()).map((x) => x.text.trim()).slice(0, 5);
      const hList = (P.headline_items || []).filter((x) => x.selected !== false && (x.text || "").trim()).map((x) => x.text.trim()).slice(0, 5);
      P.headlines = hList;
      const dList = (P.descriptions || []).map((x) => String(x || "").trim()).filter(Boolean).slice(0, 5);
      for (const ad of d.ads || []) {
        ad.primary_texts = pList.length ? pList : [ad.primary_text || ""];
        ad.primary_text = ad.primary_texts[0];
        if (ad.format === "carousel" && Array.isArray(ad.cards) && ad.cards.length) {
          ad.headlines = ad.cards.map((cd) => String(cd.headline || "").trim());
          ad.descriptions = ad.cards.map((cd) => String(cd.description || "").trim());
          ad.headline = ad.headlines[0] || "";
          ad.description = ad.descriptions[0] || "";
        } else {
          ad.headlines = hList.length ? hList : [ad.headline || ""];
          ad.headline = ad.headlines[0];
          if (dList.length) {
            ad.descriptions = dList;
            ad.description = dList[0];
          }
        }
      }
      S.dirty = true;
    };

    const alignStageAudiences = (nextStage) => {
      const buyers = (D.audiences?.buyers || []).slice(0, 2).map((x) => x.id);
      const retarget = (D.audiences?.retargeting || []).slice(0, 2).map((x) => x.id);
      let adjusted = 0;
      for (const a of d.adsets || []) {
        if (nextStage === "TOF" && a.preset === "retargeting") {
          a.preset = "broad";
          a.include = [];
          a.exclusions = buyers;
          if (/^Retargeting\b/i.test(a.name || "")) a.name = a.name.replace(/^Retargeting/i, "Broad");
          adjusted += 1;
        } else if (nextStage === "BOF" && a.preset === "broad" && retarget.length) {
          a.preset = "retargeting";
          a.include = retarget;
          if (/^Broad\b/i.test(a.name || "")) a.name = a.name.replace(/^Broad/i, "Retargeting");
          adjusted += 1;
        }
      }
      if (adjusted) {
        K.toast(`Aligned ${adjusted} ad set${adjusted > 1 ? "s" : ""} to match ${nextStage} funnel stage.`, "ok");
      }
    };

    const addDaysIso = (baseIso, days) => {
      const dt = baseIso ? new Date(`${baseIso}T00:00:00`) : new Date();
      if (Number.isNaN(dt.getTime())) return "";
      dt.setDate(dt.getDate() + days);
      return dt.toISOString().slice(0, 10);
    };

    // 1. Campaign Header Card (100% inline-editable: Name, Stage, Budget, CBO/ABO, Optimize For, Archetype, Schedule, Value Rules)
    let campEditor = null;
    if (A.editCamp) {
      const nmInp = h("input", { class: "field sm", value: c.name || "", placeholder: "Short campaign name…" });
      const nmPrev = h("small", { class: "muted la-name-prev" }, `Full Meta name: ${fullName()}`);
      nmInp.addEventListener("input", () => { c.name = nmInp.value; nmPrev.textContent = `Full Meta name: ${fullName()}`; S.dirty = true; });
      const budInp = h("input", { class: "field sm num", type: "number", step: "500", min: "100", value: String(c.daily_budget || 5000), disabled: !cbo() || null });
      budInp.addEventListener("input", () => { c.daily_budget = +budInp.value || 5000; S.dirty = true; });
      const stgSel = h("select", { class: "field sm" }, ["TOF", "MOF", "BOF"].map((x) => h("option", { value: x, selected: c.stage === x || null }, x)));
      stgSel.addEventListener("change", () => {
        c.stage = stgSel.value;
        alignStageAudiences(c.stage);
        nmPrev.textContent = `Full Meta name: ${fullName()}`;
        S.dirty = true;
        save();
        renderAutoView(autoHost, manualWrap);
      });
      const blSel = h("select", { class: "field sm" }, ["CBO", "ABO"].map((x) => h("option", { value: x, selected: c.budget_level === x || null }, x)));
      blSel.addEventListener("change", () => {
        c.budget_level = blSel.value;
        if (c.budget_level === "ABO") {
          const per = Math.max(500, Math.round((+c.daily_budget || 5000) / Math.max(1, d.adsets.length) / 100) * 100);
          for (const a of d.adsets) if (!a.daily_budget) a.daily_budget = per;
        }
        S.dirty = true;
        save();
        renderAutoView(autoHost, manualWrap);
      });
      const optSel = h("select", { class: "field sm" }, [
        ["roas", "ROAS first"],
        ["poas", "Profit margin (POAS)"],
        ["gp_per_order", "Gross profit / order"],
      ].map(([v, l]) => h("option", { value: v, selected: (c.optimize_for || A.optimizeFor || "roas") === v || null }, l)));
      optSel.addEventListener("change", () => { c.optimize_for = optSel.value; A.optimizeFor = optSel.value; S.dirty = true; });
      const archInp = h("input", { class: "field sm", value: c.visual_archetype || P.rationale?.visual_archetype || "", placeholder: "e.g. Model Face Portrait · Studio" });
      archInp.addEventListener("input", () => { c.visual_archetype = archInp.value; S.dirty = true; });

      campEditor = h("div", { class: "la-iedit la-iedit-grid" },
        h("label", { class: "la-ie-wide" }, h("span", null, "Campaign name"), nmInp, nmPrev),
        h("label", null, h("span", null, "Funnel stage"), stgSel),
        h("label", null, h("span", null, "Budget structure"), blSel),
        h("label", null, h("span", null, cbo() ? "Daily budget (₹)" : "Daily budget (set per ad set in ABO)"), budInp),
        h("label", null, h("span", null, "Optimize for"), optSel),
        h("label", { class: "la-ie-wide" }, h("span", null, "Visual archetype / angle"), archInp),
        h("div", { class: "la-ie-foot" },
          h("button", { type: "button", class: "btn primary sm", onclick: () => { A.editCamp = false; save(); renderAutoView(autoHost, manualWrap); } }, "Done editing")));
    }

    const curOpt = c.optimize_for || A.optimizeFor || "roas";
    const optLbl = curOpt === "poas" ? "Profit margin (POAS)" : curOpt === "gp_per_order" ? "Gross profit / order" : "ROAS first";
    const saleCtx = P.sale_context || {};
    const saleBanner = saleCtx.is_sale ? h("div", { class: "la-sale-banner" },
      h("span", { class: "la-tag ai" }, `Active sale detected: ${saleCtx.event_name || "Sale"}`),
      saleCtx.source_label ? h("small", { class: "muted" }, `Pulled from ${saleCtx.source_label}`) : null,
      (saleCtx.matched_signals || []).slice(0, 3).map((sig) => h("span", { class: "la-tag" }, sig))) : null;

    const dirTags = (P.directives_applied || []).length ? h("div", { class: "la-dir-tags" },
      h("small", { class: "muted" }, "Context applied:"),
      ...(P.directives_applied || []).map((t) => h("span", { class: "la-tag ai" }, t))) : null;

    // Playbook #11: Existing Running Campaign vs New Campaign selector
    const prec = P.placement_recommendation || {};
    const runList = prec.running_campaigns || [];
    let placeBar = null;
    if (prec.reason) {
      const modeSel = K.seg([
        { value: "new_campaign", label: "Launch as New Campaign" },
        ...(runList.length ? [{ value: "existing_campaign", label: "Add to Existing Campaign" }] : []),
      ], c.launch_mode || prec.mode || "new_campaign", (v) => {
        c.launch_mode = v;
        if (v === "existing_campaign" && runList.length && !c.target_campaign_id) {
          c.target_campaign_id = runList[0].campaign_id;
          c.target_campaign_name = runList[0].name;
        }
        S.dirty = true;
        save();
        renderAutoView(autoHost, manualWrap);
      }, { small: true });
      const targetSel = (c.launch_mode === "existing_campaign" && runList.length)
        ? h("select", { class: "field sm la-ex-sel", "aria-label": "Target running campaign", onchange: (e) => {
          const hit = runList.find((x) => x.campaign_id === e.target.value);
          if (hit) { c.target_campaign_id = hit.campaign_id; c.target_campaign_name = hit.name; S.dirty = true; save(); }
        } }, runList.map((rc) => h("option", { value: rc.campaign_id, selected: rc.campaign_id === c.target_campaign_id || null },
          `${rc.name} (${fmt.inr(rc.daily_spend)}/day · ${rc.roas_7d}× ROAS)`)))
        : null;
      placeBar = h("div", { class: "la-place-rec" },
        h("div", { class: "la-pr-top" },
          h("span", { class: prec.sale_enforced_new ? "la-tag ai" : "la-tag" }, prec.sale_enforced_new ? "Playbook #11 · Sale → New Campaign" : "Playbook #11 · Existing vs New"),
          modeSel.el,
          targetSel),
        h("small", { class: "muted" }, prec.reason));
    }

    // Playbook #12: Meta Conversion Goal (Maximise value vs Maximise number of conversions)
    const orec = P.optimization_recommendation || {};
    const curGoal = (d.setup && d.setup.optimization_goal) || orec.goal || "VALUE";
    const goalSeg = K.seg([
      { value: "VALUE", label: "Maximise value of conversions" },
      { value: "OFFSITE_CONVERSIONS", label: "Maximise number of conversions" },
    ], curGoal, (v) => {
      d.setup = { ...(d.setup || {}), optimization_goal: v };
      S.dirty = true;
      save();
      renderAutoView(autoHost, manualWrap);
    }, { small: true });
    const optBar = h("div", { class: "la-place-rec" },
      h("div", { class: "la-pr-top" },
        h("span", { class: "la-tag ai" }, "Playbook #12 · Conversion Goal"),
        goalSeg.el),
      h("small", { class: "muted" }, orec.reason || "Matched to your brand's historical VALUE vs Max Conversions performance."));

    // Campaign Schedule Bar (Start Date, End Date & Auto-Pause)
    const sched = c.schedule;
    const sdInp = h("input", { class: "field sm la-date-in", type: "date", value: sched.start_date || "" });
    sdInp.addEventListener("change", () => { sched.start_date = sdInp.value; S.dirty = true; save(); renderAutoView(autoHost, manualWrap); });
    const edInp = h("input", { class: "field sm la-date-in", type: "date", value: sched.end_date || "" });
    edInp.addEventListener("change", () => {
      sched.end_date = edInp.value;
      if (sched.end_date) sched.auto_pause_on_end = true;
      else sched.auto_pause_on_end = false;
      S.dirty = true; save(); renderAutoView(autoHost, manualWrap);
    });
    const etInp = h("input", { class: "field sm la-time-in", type: "time", value: sched.end_time || "23:59", disabled: !sched.end_date || null });
    etInp.addEventListener("change", () => { sched.end_time = etInp.value || "23:59"; S.dirty = true; save(); renderAutoView(autoHost, manualWrap); });
    const autoOffChk = h("input", { type: "checkbox", checked: !!sched.auto_pause_on_end, disabled: !sched.end_date || null });
    autoOffChk.addEventListener("change", () => { sched.auto_pause_on_end = autoOffChk.checked; S.dirty = true; save(); renderAutoView(autoHost, manualWrap); });
    const schedBar = h("div", { class: "la-place-rec" },
      h("div", { class: "la-pr-top" },
        h("span", { class: saleCtx.is_sale ? "la-tag ai" : "la-tag" }, "Schedule · Start & Auto-Off"),
        h("label", { class: "la-inline-f" }, h("span", null, "Start"), sdInp),
        h("label", { class: "la-inline-f" }, h("span", null, "End date"), edInp),
        sched.end_date ? h("label", { class: "la-inline-f" }, h("span", null, "At"), etInp) : null,
        sched.end_date ? h("label", { class: "la-cp-chk la-sm-chk" }, autoOffChk, h("span", null, "Auto-pause at end")) : null,
        h("div", { class: "la-qchips-inline" },
          h("button", { type: "button", class: "la-qchip", onclick: () => { sched.end_date = addDaysIso(sched.start_date, 3); sched.auto_pause_on_end = true; S.dirty = true; save(); renderAutoView(autoHost, manualWrap); } }, "+3d"),
          h("button", { type: "button", class: "la-qchip", onclick: () => { sched.end_date = addDaysIso(sched.start_date, 7); sched.auto_pause_on_end = true; S.dirty = true; save(); renderAutoView(autoHost, manualWrap); } }, "+7d"),
          sched.end_date ? h("button", { type: "button", class: "la-qchip", onclick: () => { sched.end_date = ""; sched.auto_pause_on_end = false; S.dirty = true; save(); renderAutoView(autoHost, manualWrap); } }, "Clear end") : null)),
      h("small", { class: "muted" },
        sched.end_date && sched.auto_pause_on_end
          ? `When created live, an automatic pause job will be scheduled for ${sched.end_date} at ${sched.end_time || "23:59"}.`
          : (saleCtx.suggested_end_reason || "Optional: set an end date to turn off time-bound sale campaigns automatically.")));

    // Value Rules Bar (brand-local proposals + Meta Rule Set ID attach/reminder)
    const vrCtx = P.value_rules_context || {};
    const vr = c.value_rules;
    const knownVR = vrCtx.known_rule_sets || [];
    const vrSeg = K.seg([
      { value: "off", label: "Off" },
      { value: "attach_id", label: "Apply Rule Set ID" },
      { value: "remind_after_launch", label: "Apply after launch" },
    ], vr.mode || "off", (v) => {
      vr.mode = v;
      vr.enabled = v !== "off";
      S.dirty = true;
      save();
      renderAutoView(autoHost, manualWrap);
    }, { small: true });
    const vrSel = (vr.mode === "attach_id" && knownVR.length)
      ? h("select", { class: "field sm la-vr-sel", "aria-label": "Saved Value Rule Set", onchange: (e) => { if (e.target.value) { vr.rule_set_id = e.target.value; S.dirty = true; save(); renderAutoView(autoHost, manualWrap); } } },
        h("option", { value: "" }, "Pick saved Rule Set…"),
        ...knownVR.map((k) => h("option", { value: k.rule_set_id, selected: k.rule_set_id === vr.rule_set_id || null }, `Rule Set #${k.rule_set_id} (${k.status})`)))
      : null;
    const vrInp = vr.mode === "attach_id"
      ? h("input", { class: "field sm num la-vr-id", type: "text", inputmode: "numeric", placeholder: "Ads Manager Value Rule Set ID…", value: vr.rule_set_id || "" })
      : null;
    if (vrInp) vrInp.addEventListener("input", () => { vr.rule_set_id = vrInp.value.replace(/[^0-9]/g, ""); vrInp.value = vr.rule_set_id; S.dirty = true; });
    const vrBar = h("div", { class: "la-place-rec" },
      h("div", { class: "la-pr-top" },
        h("span", { class: vrCtx.recommended ? "la-tag ai" : "la-tag" }, "Value Rules"),
        vrSeg.el,
        vrSel,
        vrInp,
        h("a", { href: "#value-rules", class: "btn line sm" }, "Open Value Rules ↗")),
      (vrCtx.top_rules || []).length ? h("div", { class: "la-dir-tags" },
        h("small", { class: "muted" }, "Brand proposals:"),
        ...vrCtx.top_rules.map((r) => h("span", { class: "la-tag" }, r))) : null,
      h("small", { class: "muted" }, vrCtx.summary || "Optional: attach a Meta Value Rule Set ID to bid up high-margin segments."));

    // Live Reactive KPI Summary Strip (always reflects current inline edits!)
    const liveAudSummary = Array.from(new Set(d.adsets.map((a) => `${pres[a.preset] || a.preset} · ${({ all: "All", women: "Women", men: "Men" })[a.gender] || a.gender} ${a.age_min}–${a.age_max}`))).join(" / ");
    const livePlaceSummary = d.adsets.map((a) => {
      const grpLbl = a.aspect_group === "mixed" ? "Stories, Reels & Feeds" : a.aspect_group === "9:16" ? "Stories/Reels" : "Feeds";
      return `${grpLbl} (${(a.positions || []).length})`;
    }).join(" + ");

    // Optional 1-click Ad Set Structure toggle (Consolidated Single Ad Set [default] vs Split into 2 Placement Ad Sets)
    const hasMixedAds = d.ads.some((x) => x.aspect === "9:16") && d.ads.some((x) => x.aspect !== "9:16");
    let structBar = null;
    if (hasMixedAds) {
      const curStruct = d.adsets.length > 1 ? "split" : "single";
      const losingSet = new Set((D.data?.placements_losing || []).filter((x) => x.proposal === "exclude").map((x) => x.placement));
      const cleanP = (arr) => { const k = arr.filter((p) => !losingSet.has(p)); return k.length ? k : arr; };
      const structSeg = K.seg([
        { value: "single", label: "Single Ad Set (Consolidated Learning)" },
        { value: "split", label: "Split into 2 Placement Ad Sets" },
      ], curStruct, (v) => {
        if (v === curStruct) return;
        const base = clone(d.adsets[0] || freshAdset());
        if (v === "single") {
          const allP = cleanP(Array.from(new Set([...FEEDS_SET, ...REELS_STORIES_SET])));
          d.adsets = [{
            ...base,
            name: `${pres[base.preset] || "Broad"} - Stories, Reels & Feeds (${d.ads.length} ads)`,
            placements: "manual",
            positions: allP,
            aspect_group: "mixed",
            daily_budget: !cbo() ? Math.max(500, dailyTotal() || 5000) : base.daily_budget,
            playbook_why: `Consolidated into 1 ${c.stage || "TOF"} ${pres[base.preset] || "Broad"} ad set (${allP.length} safe Story, Reels & Feed placements) so Meta's learning stays unified across all creatives.`,
          }];
          for (const ad of d.ads) ad.adset_indexes = [0];
        } else {
          const sPos = cleanP(REELS_STORIES_SET);
          const fPos = cleanP(FEEDS_SET);
          const half = !cbo() ? Math.max(500, Math.round((dailyTotal() || 5000) / 2 / 100) * 100) : null;
          d.adsets = [
            {
              ...clone(base),
              name: `${pres[base.preset] || "Broad"} - Stories & Reels 9:16`,
              placements: "manual", positions: sPos, aspect_group: "9:16",
              daily_budget: half || base.daily_budget,
              playbook_why: `Dedicated Stories & Reels (9:16) ad set (${sPos.length} placements).`,
            },
            {
              ...clone(base),
              name: `${pres[base.preset] || "Broad"} - Feeds & Explore`,
              placements: "manual", positions: fPos, aspect_group: "feed",
              daily_budget: half || base.daily_budget,
              playbook_why: `Dedicated Feeds & Explore (1:1 / 4:5) ad set (${fPos.length} placements).`,
            },
          ];
          for (const ad of d.ads) ad.adset_indexes = [ad.aspect === "9:16" ? 0 : 1];
        }
        A.editAdset.clear();
        S.dirty = true;
        save();
        renderAutoView(autoHost, manualWrap);
      }, { small: true });
      structBar = h("div", { class: "la-place-rec" },
        h("div", { class: "la-pr-top" },
          h("span", { class: "la-tag ai" }, "Ad Set Structure"),
          structSeg.el),
        h("small", { class: "muted" }, curStruct === "single"
          ? "Recommended: keeps 9:16 Story & Feed creatives together inside 1 Broad ad set so budget & learning are never fragmented. Edit placements directly inside the ad set."
          : "Split into 2 separate placement ad sets (Stories & Reels 9:16 vs Feeds & Explore). Switch back to Single Ad Set anytime."));
    }
    const liveSchedSummary = sched.end_date
      ? `${sched.start_date || "Today"} → ${sched.end_date}${sched.auto_pause_on_end ? " (Auto-off)" : ""}`
      : `Starts ${sched.start_date || "Today"} · Always on`;
    const liveVrSummary = vr.mode === "attach_id"
      ? (vr.rule_set_id ? `Rule Set #${vr.rule_set_id}` : "Enter Rule Set ID")
      : vr.mode === "remind_after_launch" ? "Apply after launch" : "Off";
    const liveArchSummary = (c.visual_archetype || P.rationale?.visual_archetype || `${d.ads.length} creative(s)`);
    const stageConflict = (c.stage === "TOF" && d.adsets.some((a) => a.preset === "retargeting"));

    const kpiTile = (label, val, { num = false, warn = false } = {}) => h("div", {
      class: ["la-kpi-tile", warn && "warn"],
      title: "Click to edit campaign levers",
      onclick: () => { A.editCamp = true; renderAutoView(autoHost, manualWrap); },
    }, h("small", { class: "muted" }, label), h("strong", { class: num ? "num" : null }, val));

    const campCard = h("section", { class: "card la-prop-camp" },
      h("div", { class: "la-pc-top" },
        h("div", { class: "la-pc-id" },
          h("span", { class: "la-st-badge" }, c.stage || "TOF"),
          h("h2", null, c.launch_mode === "existing_campaign" && c.target_campaign_name ? `Add to: ${c.target_campaign_name}` : fullName()),
          h("span", { class: "la-enh-lock" }, "Meta enhancements OFF"),
          stageConflict ? h("span", { class: "la-tag warn" }, "TOF + Retargeting mismatch") : null),
        h("div", { class: "la-pc-acts" },
          h("button", { type: "button", class: "btn line sm", onclick: () => { A.editCamp = !A.editCamp; renderAutoView(autoHost, manualWrap); } }, A.editCamp ? "Close edit" : "Edit campaign"),
          h("button", { type: "button", class: "btn text sm", onclick: () => { A.proposal = null; A.uploads = []; A.driveUrl = ""; A.adFormat = "auto"; A.orgMeta = null; A.userFormatLocked = false; renderAutoView(autoHost, manualWrap); } }, "Start over"))),
      P.rationale?.summary ? h("p", { class: "la-pc-sum" }, P.rationale.summary) : null,
      saleBanner,
      dirTags,
      placeBar,
      structBar,
      optBar,
      schedBar,
      vrBar,
      h("div", { class: "la-pc-kpis" },
        kpiTile("Budget & Structure", `${fmt.inr(dailyTotal())}/day · ${c.budget_level || "CBO"}`, { num: true }),
        kpiTile("Funnel & Demographics", `${c.stage || "TOF"} · ${liveAudSummary}`, { warn: stageConflict }),
        kpiTile("Placements", livePlaceSummary || `${d.adsets.length} ad set(s)`),
        kpiTile("Schedule", liveSchedSummary),
        kpiTile("Value Rules", liveVrSummary),
        kpiTile("Visual Archetype", liveArchSummary),
        kpiTile("Optimize for", optLbl),
        P.baseline_roas ? kpiTile("30d baseline ROAS", `${P.baseline_roas}×`, { num: true }) : null),
      campEditor);

    // 2. Collapsible Ad Set Tree (100% inline-editable: Name, Audience + Custom Audiences, Gender, Age, ABO Budget, Placements checkboxes, Exclusions)
    const adsetNodes = d.adsets.map((a, ai) => {
      const editing = A.editAdset.has(ai);
      const boundAds = d.ads.filter((ad) => !Array.isArray(ad.adset_indexes) || !ad.adset_indexes.length || ad.adset_indexes.includes(ai));
      const asConflict = (c.stage === "TOF" && a.preset === "retargeting");
      let edBox = null;
      if (editing) {
        const asName = h("input", { class: "field sm", value: a.name || autoName(a), placeholder: "Ad set name…" });
        asName.addEventListener("input", () => { a.name = asName.value; S.dirty = true; });
        const preSel = h("select", { class: "field sm" }, Object.entries(pres).map(([k, v]) => h("option", { value: k, selected: a.preset === k || null }, v)));
        preSel.addEventListener("change", () => {
          a.preset = preSel.value;
          if (a.preset === "broad") a.include = [];
          else if (a.preset === "lookalike") a.include = (D.audiences?.lookalike || []).slice(0, 2).map((x) => x.id);
          else if (a.preset === "retargeting") a.include = (D.audiences?.retargeting || []).slice(0, 2).map((x) => x.id);
          S.dirty = true; save(); renderAutoView(autoHost, manualWrap);
        });
        const genSel = h("select", { class: "field sm" }, [["women", "Women"], ["all", "All genders"], ["men", "Men"]].map(([k, v]) => h("option", { value: k, selected: a.gender === k || null }, v)));
        genSel.addEventListener("change", () => { a.gender = genSel.value; S.dirty = true; });
        const aMin = h("input", { class: "field sm num", type: "number", min: "18", max: "65", value: String(a.age_min || 25) });
        aMin.addEventListener("input", () => { a.age_min = +aMin.value || 18; S.dirty = true; });
        const aMax = h("input", { class: "field sm num", type: "number", min: "18", max: "65", value: String(a.age_max || 65) });
        aMax.addEventListener("input", () => { a.age_max = +aMax.value || 65; S.dirty = true; });
        const aboInp = !cbo() ? h("input", { class: "field sm num", type: "number", step: "500", min: "100", value: String(a.daily_budget || 2500) }) : null;
        if (aboInp) aboInp.addEventListener("input", () => { a.daily_budget = +aboInp.value || 1000; S.dirty = true; });

        // Custom audiences multi-select when Lookalike / Retargeting
        const audPool = a.preset === "retargeting" ? (D.audiences?.retargeting || []) : a.preset === "lookalike" ? (D.audiences?.lookalike || []) : [];
        const audIncBox = audPool.length ? h("div", { class: "la-ie-section" },
          h("span", { class: "la-ie-sec-lbl" }, `${pres[a.preset] || a.preset} audiences included`),
          h("div", { class: "la-chk-grid" }, audPool.map((au) => {
            const checked = (a.include || []).includes(au.id);
            return h("label", { class: "la-pill-chk" },
              h("input", { type: "checkbox", checked, onchange: (e) => {
                const set = new Set(a.include || []);
                if (e.target.checked) set.add(au.id); else set.delete(au.id);
                a.include = Array.from(set);
                S.dirty = true;
              } }),
              h("span", null, au.name));
          }))) : null;

        // Interactive Placements Checkboxes + Quick Presets
        const curPos = new Set(a.positions || []);
        const applyPosPreset = (list) => {
          const valid = list.filter((p) => allPosList.includes(p));
          a.placements = "manual";
          a.positions = valid.length ? valid : list;
          S.dirty = true; save(); renderAutoView(autoHost, manualWrap);
        };
        const posBox = h("div", { class: "la-ie-section" },
          h("div", { class: "la-ie-sec-top" },
            h("span", { class: "la-ie-sec-lbl" }, "Placements (manual — click to toggle)"),
            h("div", { class: "la-qchips-inline" },
              h("button", { type: "button", class: "la-qchip", onclick: () => applyPosPreset(REELS_STORIES_SET) }, "Stories & Reels (9:16)"),
              h("button", { type: "button", class: "la-qchip", onclick: () => applyPosPreset(FEEDS_SET) }, "Feeds & Explore"),
              h("button", { type: "button", class: "la-qchip", onclick: () => applyPosPreset(D.positions?.preset || allPosList) }, "Brand Safe Default"))),
          h("div", { class: "la-chk-grid" }, allPosList.map((p) => h("label", { class: "la-pill-chk" },
            h("input", { type: "checkbox", checked: curPos.has(p), onchange: (e) => {
              const set = new Set(a.positions || []);
              if (e.target.checked) set.add(p); else set.delete(p);
              a.placements = "manual";
              a.positions = Array.from(set);
              S.dirty = true;
            } }),
            h("span", null, posLabel(p))))));

        // Past-buyer exclusions checkboxes
        const buyers = D.audiences?.buyers || [];
        const excBox = buyers.length ? h("div", { class: "la-ie-section" },
          h("span", { class: "la-ie-sec-lbl" }, "Past-buyer exclusions"),
          h("div", { class: "la-chk-grid" }, buyers.map((b) => h("label", { class: "la-pill-chk" },
            h("input", { type: "checkbox", checked: (a.exclusions || []).includes(b.id), onchange: (e) => {
              const set = new Set(a.exclusions || []);
              if (e.target.checked) set.add(b.id); else set.delete(b.id);
              a.exclusions = Array.from(set);
              S.dirty = true;
            } }),
            h("span", null, b.name))))) : null;

        edBox = h("div", { class: "la-iedit la-iedit-stack" },
          h("div", { class: "la-iedit-row" },
            h("label", { class: "la-ie-wide" }, h("span", null, "Ad set name"), asName),
            h("label", null, h("span", null, "Audience"), preSel),
            h("label", null, h("span", null, "Gender"), genSel),
            h("label", null, h("span", null, "Min age"), aMin),
            h("label", null, h("span", null, "Max age"), aMax),
            aboInp ? h("label", null, h("span", null, "ABO daily budget (₹)"), aboInp) : null),
          audIncBox,
          posBox,
          excBox,
          h("div", { class: "la-ie-foot" },
            h("button", { type: "button", class: "btn primary sm", onclick: () => { A.editAdset.delete(ai); save(); renderAutoView(autoHost, manualWrap); } }, "Done editing")));
      }

      // Allow combining ONLY the compatible non-9:16 Feed ads into a Carousel (leaving 9:16 Stories as individual ads in the same ad set!)
      const feedCandidates = boundAds.filter((x) => x.source === "upload" && x.format !== "carousel" && x.aspect !== "9:16");
      const canCombineCarousel = feedCandidates.length >= 2;
      const combineBtn = canCombineCarousel ? h("button", {
        type: "button", class: "btn line sm",
        onclick: (e) => {
          e.preventDefault(); e.stopPropagation();
          const slice = feedCandidates.slice(0, 10);
          const cards = slice.map((x, ci) => ({
            position: ci + 1, upload: x.upload, kind: x.kind, aspect: x.aspect, url: x.url,
            role: ci === 0 ? "Hook / Cover" : `Card ${ci + 1}`,
            headline: (x.headline || (P.headlines || [])[ci] || x.scan?.product || `Card ${ci + 1}`).slice(0, 40),
            description: (x.description || (P.descriptions || [])[0] || "Shop now").slice(0, 30),
            link_url: x.link_url, base_url: x.base_url, url_page_title: x.url_page_title,
            url_source: x.url_source, url_reason: x.url_reason, scan: x.scan,
          }));
          const first = slice[0];
          const carAd = {
            source: "upload", format: "carousel", upload: cards[0].upload,
            name: `${c.name || "Ad"} - Feed Carousel (${cards.length} cards)`.slice(0, 80),
            aspect: cards[0].aspect, kind: cards[0].kind, url: cards[0].url, scan: cards[0].scan,
            primary_text: first.primary_text, primary_texts: first.primary_texts,
            headline: cards[0].headline, description: cards[0].description,
            headlines: cards.map((cd) => cd.headline), descriptions: cards.map((cd) => cd.description),
            cta: first.cta || "SHOP_NOW", link_url: cards[0].link_url, base_url: cards[0].base_url,
            url_page_title: cards[0].url_page_title, url_source: cards[0].url_source, url_reason: cards[0].url_reason,
            cards, multi_share_optimized: false, adset_indexes: [ai],
          };
          const toDrop = new Set(slice);
          const firstIdx = d.ads.findIndex((x) => toDrop.has(x));
          d.ads = d.ads.filter((x) => !toDrop.has(x));
          d.ads.splice(Math.max(0, firstIdx), 0, carAd);
          S.dirty = true; save();
          renderAutoView(autoHost, manualWrap);
        },
      }, `Combine Feed ads into Carousel (${Math.min(feedCandidates.length, 10)})`) : null;

      const det = h("details", { class: "card la-as-det", open: true },
        h("summary", { class: "la-as-sum" },
          h("div", { class: "la-as-title" },
            h("span", { class: "la-as-n" }, `Ad set ${ai + 1}`),
            h("strong", null, a.name || autoName(a)),
            h("span", { class: asConflict ? "la-tag warn" : "la-tag" }, `${pres[a.preset] || a.preset} · ${({ all: "All", women: "Women", men: "Men" })[a.gender] || a.gender} ${a.age_min}–${a.age_max}`),
            h("span", { class: "la-tag" }, `${(a.positions || []).length} placements`),
            !cbo() && a.daily_budget ? h("span", { class: "la-tag ai" }, `${fmt.inr(a.daily_budget)}/day ABO`) : null),
          h("div", { class: "la-pc-acts" },
            combineBtn,
            h("button", { type: "button", class: "btn line sm", onclick: (e) => {
              e.preventDefault(); e.stopPropagation();
              if (editing) A.editAdset.delete(ai); else A.editAdset.add(ai);
              renderAutoView(autoHost, manualWrap);
            } }, editing ? "Close edit" : "Edit"))),
        h("div", { class: "la-as-body" },
          a.playbook_why ? h("p", { class: "la-st-note" }, a.playbook_why) : null,
          h("div", { class: "la-as-meta" },
            h("span", null, h("b", null, "Placements: "), (a.positions || []).map(posLabel).join(", ") || "None selected"),
            h("span", null, h("b", null, "Excluded: "), `${(a.exclusions || []).length} past-buyer audience(s) + all losing placements`)),
          edBox,
          h("div", { class: "la-as-ads" }, boundAds.map((ad) => {
            const sitePages = P.site_pages || [];
            const utmTpl = P.utm_template || "utm_source=Meta&utm_medium=Ads&utm_campaign={{campaign.name}}&utm_content={{ad.name}}";
            const ctaSel = h("select", { class: "field sm la-cta-sel", "aria-label": "Call to action button" },
              (D.options.ctas || Object.keys(CTA)).map((k) => h("option", { value: k, selected: (ad.cta || "SHOP_NOW") === k || null }, CTA[k] || k)));
            ctaSel.addEventListener("change", () => { ad.cta = ctaSel.value; S.dirty = true; save(); });

            if (ad.format === "carousel" && Array.isArray(ad.cards) && ad.cards.length >= 2) {
              const syncCards = () => {
                ad.cards.forEach((cd, i) => { cd.position = i + 1; });
                ad.upload = ad.cards[0].upload;
                ad.url = ad.cards[0].url;
                ad.link_url = ad.cards[0].link_url;
                ad.headlines = ad.cards.map((cd) => cd.headline || "");
                ad.descriptions = ad.cards.map((cd) => cd.description || "");
                ad.headline = ad.cards[0].headline || "";
                ad.description = ad.cards[0].description || "";
                S.dirty = true;
              };
              const carNameInp = h("input", { class: "field sm la-ad-nm", value: ad.name || `Carousel (${ad.cards.length} cards)`, "aria-label": "Carousel ad name" });
              carNameInp.addEventListener("input", () => { ad.name = carNameInp.value; S.dirty = true; });
              const splitBtn = h("button", {
                type: "button", class: "btn line sm",
                onclick: () => {
                  const idxInDraft = d.ads.indexOf(ad);
                  if (idxInDraft < 0) return;
                  const splitAds = ad.cards.map((cd, ci) => ({
                    source: "upload", format: "individual", upload: cd.upload,
                    name: `${c.name || "Ad"} - Card #${ci + 1}`, aspect: cd.aspect, kind: cd.kind, url: cd.url, scan: cd.scan,
                    primary_text: ad.primary_text, primary_texts: ad.primary_texts,
                    headline: cd.headline, headlines: (P.headlines && P.headlines.length) ? P.headlines : [cd.headline],
                    description: cd.description, descriptions: (P.descriptions && P.descriptions.length) ? P.descriptions : [cd.description],
                    cta: ad.cta, link_url: cd.link_url, base_url: cd.base_url, url_page_title: cd.url_page_title,
                    url_source: cd.url_source, url_reason: cd.url_reason, adset_indexes: ad.adset_indexes,
                  }));
                  d.ads.splice(idxInDraft, 1, ...splitAds);
                  S.dirty = true; save();
                  renderAutoView(autoHost, manualWrap);
                },
              }, "Split into Individual Ads");

              return h("div", { class: "la-car-deck" },
                h("div", { class: "la-car-head" },
                  h("div", { class: "la-sc-top" },
                    carNameInp,
                    ctaSel,
                    h("span", { class: "la-tag ai" }, "Feed Carousel · 1 headline + sub-headline per card"),
                    h("span", { class: "la-tag" }, "Card order locked · Drag to reorder")),
                  splitBtn),
                P.carousel_meta?.order_reason ? h("small", { class: "muted" }, P.carousel_meta.order_reason) : null,
                h("div", { class: "la-car-cards" }, ad.cards.map((cd, ci) => {
                  const hlI = h("input", { class: "field sm la-card-hl", type: "text", maxLength: 60, value: cd.headline || "", placeholder: `Card ${ci + 1} headline (≤ 40 chars)…` });
                  hlI.addEventListener("input", () => { cd.headline = hlI.value; syncCards(); });
                  const subI = h("input", { class: "field sm la-card-sub", type: "text", maxLength: 45, value: cd.description || "", placeholder: "Sub-headline (≤ 30 chars)…" });
                  subI.addEventListener("input", () => { cd.description = subI.value; syncCards(); });
                  const uI = h("input", { class: "field sm la-ad-url", type: "url", value: cd.link_url || "", placeholder: "Card destination URL + UTMs…" });
                  uI.addEventListener("input", () => { cd.link_url = uI.value.trim(); cd.url_source = "user_override"; syncCards(); });
                  const pgSel = sitePages.length ? h("select", { class: "field sm la-pg-sel", "aria-label": "Pick card site page" },
                    h("option", { value: "" }, "Switch site page…"),
                    ...sitePages.map((pg) => h("option", { value: pg.url, selected: pg.url === cd.base_url || null }, pg.title))) : null;
                  if (pgSel) {
                    pgSel.addEventListener("change", () => {
                      if (!pgSel.value) return;
                      const sep = pgSel.value.includes("?") ? "&" : "?";
                      cd.base_url = pgSel.value;
                      cd.link_url = `${pgSel.value}${sep}${utmTpl}`;
                      cd.url_page_title = pgSel.options[pgSel.selectedIndex]?.text || "";
                      cd.url_source = "user_override";
                      uI.value = cd.link_url;
                      syncCards(); save();
                    });
                  }
                  const srcLbl = cd.url_source === "user_override" ? "Custom URL" : cd.url_page_title ? `Auto: ${cd.url_page_title}` : "Homepage";
                  const cRow = h("div", { class: "la-as-ad la-drag-row la-car-card", draggable: true },
                    h("div", { class: "la-drag-ctl" },
                      h("span", { class: "la-drag-grip", title: "Drag to reorder card" }, "⋮⋮"),
                      h("span", { class: "la-ord-num" }, `#${ci + 1}`),
                      h("div", { class: "la-ord-btns" },
                        h("button", { type: "button", class: "la-mv-btn", disabled: ci === 0, title: "Move up", onclick: () => { if (moveItem(ad.cards, ci, ci - 1)) { syncCards(); save(); renderAutoView(autoHost, manualWrap); } } }, "↑"),
                        h("button", { type: "button", class: "la-mv-btn", disabled: ci === ad.cards.length - 1, title: "Move down", onclick: () => { if (moveItem(ad.cards, ci, ci + 1)) { syncCards(); save(); renderAutoView(autoHost, manualWrap); } } }, "↓"))),
                    cd.kind === "video"
                      ? h("video", { class: "la-sc-th", src: cd.url, muted: true, preload: "metadata" })
                      : h("img", { class: "la-sc-th", src: cd.url, alt: cd.headline || `Card ${ci + 1}` }),
                    h("div", { class: "la-as-adi" },
                      h("div", { class: "la-sc-top" },
                        h("strong", null, `Card ${ci + 1}`),
                        cd.role ? h("span", { class: "la-tag ai" }, cd.role) : null,
                        cd.aspect ? h("span", { class: "la-tag" }, cd.aspect) : null,
                        cd.scan?.visual_archetype ? h("span", { class: "la-tag" }, String(cd.scan.visual_archetype).replace(/_/g, " ")) : null),
                      h("div", { class: "la-card-copy" }, hlI, subI),
                      h("div", { class: "la-ad-urlrow" },
                        h("span", { class: "la-tag ai", title: cd.url_reason || "" }, `${srcLbl} + UTMs`),
                        uI, pgSel,
                        h("a", { class: "btn line sm la-url-open", href: cd.base_url || cd.link_url || "#", target: "_blank", rel: "noopener noreferrer", title: "Preview landing page" }, "↗"))));
                  cRow.addEventListener("mousedown", (e) => { cRow.draggable = !e.target.closest("input,select,textarea,button,a"); });
                  cRow.addEventListener("mouseup", () => { cRow.draggable = true; });
                  cRow.addEventListener("dragstart", (e) => {
                    A.propDrag = { ad, ci };
                    cRow.classList.add("dragging");
                    e.dataTransfer.effectAllowed = "move";
                  });
                  cRow.addEventListener("dragend", () => { A.propDrag = null; cRow.classList.remove("dragging"); });
                  cRow.addEventListener("dragover", (e) => { e.preventDefault(); if (A.propDrag && A.propDrag.ad === ad && A.propDrag.ci !== ci) cRow.classList.add("over"); });
                  cRow.addEventListener("dragleave", () => cRow.classList.remove("over"));
                  cRow.addEventListener("drop", (e) => {
                    e.preventDefault(); cRow.classList.remove("over");
                    if (A.propDrag && A.propDrag.ad === ad && moveItem(ad.cards, A.propDrag.ci, ci)) {
                      A.propDrag = null; syncCards(); save(); renderAutoView(autoHost, manualWrap);
                    }
                  });
                  return cRow;
                })));
            }

            const adNmInp = h("input", { class: "field sm la-ad-nm", value: ad.name || "", "aria-label": "Ad name" });
            adNmInp.addEventListener("input", () => { ad.name = adNmInp.value; S.dirty = true; });
            const moveAsSel = d.adsets.length > 1
              ? h("select", { class: "field sm la-as-move", "aria-label": "Assigned ad set", onchange: (e) => {
                ad.adset_indexes = [+e.target.value];
                S.dirty = true; save(); renderAutoView(autoHost, manualWrap);
              } }, d.adsets.map((asOpt, idxOpt) => h("option", { value: String(idxOpt), selected: idxOpt === ai || null }, `Ad set ${idxOpt + 1}: ${(asOpt.name || autoName(asOpt)).slice(0, 28)}`)))
              : null;
            const urlInp = h("input", { class: "field sm la-ad-url", type: "url", value: ad.link_url || "", placeholder: "Destination URL + UTMs…" });
            urlInp.addEventListener("input", () => { ad.link_url = urlInp.value.trim(); ad.url_source = "user_override"; S.dirty = true; });
            const pagePick = sitePages.length ? h("select", { class: "field sm la-pg-sel", "aria-label": "Pick brand site page" },
              h("option", { value: "" }, "Switch site page…"),
              ...sitePages.map((pg) => h("option", { value: pg.url, selected: pg.url === ad.base_url || null }, pg.title))) : null;
            if (pagePick) {
              pagePick.addEventListener("change", () => {
                if (!pagePick.value) return;
                const sep = pagePick.value.includes("?") ? "&" : "?";
                ad.base_url = pagePick.value;
                ad.link_url = `${pagePick.value}${sep}${utmTpl}`;
                ad.url_page_title = pagePick.options[pagePick.selectedIndex]?.text || "";
                ad.url_source = "user_override";
                urlInp.value = ad.link_url;
                S.dirty = true;
                save();
              });
            }
            const openLnk = h("a", { class: "btn line sm la-url-open", href: ad.base_url || ad.link_url || "#", target: "_blank", rel: "noopener noreferrer", title: "Preview landing page" }, "↗");
            const srcBadge = ad.url_source === "user_override" ? "Custom URL" : ad.url_page_title ? `Auto: ${ad.url_page_title}` : "Homepage";
            return h("div", { class: "la-as-ad" },
              ad.kind === "video"
                ? h("video", { class: "la-sc-th", src: ad.url, muted: true, preload: "metadata" })
                : h("img", { class: "la-sc-th", src: ad.url, alt: ad.name }),
              h("div", { class: "la-as-adi" },
                h("div", { class: "la-sc-top" },
                  adNmInp,
                  ctaSel,
                  moveAsSel,
                  ad.aspect ? h("span", { class: "la-tag" }, ad.aspect) : null,
                  ad.placement_role ? h("span", { class: "la-tag ai" }, ad.placement_role) : null,
                  ad.scan?.visual_archetype ? h("span", { class: "la-tag ai" }, String(ad.scan.visual_archetype).replace(/_/g, " ")) : null,
                  ad.scan?.has_human_face ? h("span", { class: "la-tag" }, "face visible") : null),
                ad.scan?.visual_summary ? h("small", { class: "muted" }, ad.scan.visual_summary) : null,
                h("div", { class: "la-ad-urlrow" },
                  h("span", { class: "la-tag ai", title: ad.url_reason || "" }, `${srcBadge} + UTMs`),
                  urlInp,
                  pagePick,
                  openLnk)));
          }))));
      return det;
    });

    // 3. Primary Copy Card (inline-editable + add variant + sample-copy regenerator + RAG disclosures)
    const pSampleTa = h("textarea", { class: "field la-sample-ta", rows: 2, placeholder: "Paste a sample ad copy here to regenerate variations & add emojis…" });
    pSampleTa.value = A.sampleCopy || "";
    pSampleTa.addEventListener("input", () => { A.sampleCopy = pSampleTa.value; });
    const pEmojiSel = h("select", { class: "field sm", "aria-label": "Emoji style" }, [
      ["tasteful", "Tasteful emojis ✨"],
      ["rich", "Expressive emojis ✨💛🛍️"],
      ["none", "No emojis"],
    ].map(([v, l]) => h("option", { value: v, selected: (A.emojiStyle || "tasteful") === v || null }, l)));
    pEmojiSel.addEventListener("change", () => { A.emojiStyle = pEmojiSel.value; });
    const regenBtn = h("button", { type: "button", class: "btn primary sm", onclick: async () => {
      const s = (A.sampleCopy || "").trim();
      if (!s) { K.toast("Paste a sample copy first.", "err"); return; }
      regenBtn.disabled = true; regenBtn.textContent = "Generating variations…";
      try {
        const r = await CTX.api("/api/desk/launch/copy_variants", {
          method: "POST",
          body: { sample_copy: s, n_primary: A.nPrimary, n_headlines: A.nHeadlines, emoji_style: A.emojiStyle || "tasteful", sample_mode: A.sampleMode || "preserve", note: A.note || "" },
        });
        P.primary_texts = r.primary_texts || P.primary_texts;
        if ((r.headlines || []).length) {
          P.headlines = r.headlines;
          P.headline_items = r.headlines.map((t) => ({ text: String(t || ""), selected: true }));
        }
        syncCopyToAds();
        await save();
        K.toast(`Generated ${P.primary_texts.length} variations with ${A.emojiStyle || "tasteful"} emojis.`, "ok");
        renderAutoView(autoHost, manualWrap);
      } catch (e) { K.toast(e.message || "Could not generate variations", "err"); regenBtn.disabled = false; regenBtn.textContent = "Generate variations"; }
    } }, "Generate variations");

    const sampleInline = h("details", { class: "la-sample-det" },
      h("summary", { class: "la-sample-sum" }, h("span", null, "Paste sample copy to regenerate variations & add emojis")),
      h("div", { class: "la-sample-body" }, pSampleTa, h("div", { class: "la-sample-opts" }, pEmojiSel, regenBtn)));

    const activePrimaryCnt = (P.primary_texts || []).filter((x) => x.selected !== false && (x.text || "").trim()).length;
    const addPrimaryBtn = (P.primary_texts || []).length < 5 ? h("button", {
      type: "button", class: "btn line sm",
      onclick: (e) => {
        e.preventDefault(); e.stopPropagation();
        P.primary_texts.push({ id: `p${P.primary_texts.length + 1}`, label: `Custom Copy ${P.primary_texts.length + 1}`, text: "", angle: "custom", inspired_by: "Added by buyer", selected: true });
        renderAutoView(autoHost, manualWrap);
      },
    }, "+ Add primary text") : null;

    const copyCard = h("details", { class: "card la-as-det", open: true },
      h("summary", { class: "la-as-sum" },
        h("div", { class: "la-as-title" },
          h("span", { class: "la-as-n" }, "Primary Copy"),
          h("strong", null, `${activePrimaryCnt} active primary text${activePrimaryCnt === 1 ? "" : "s"}`),
          h("span", { class: "la-tag ai" }, (A.sampleCopy || "").trim() ? "From Sample Copy + Playbooks" : "From Ad Copy Playbook + RAG")),
        h("div", { class: "la-pc-acts" }, addPrimaryBtn)),
      h("div", { class: "la-as-body" },
        sampleInline,
        h("div", { class: "la-cp-list" }, (P.primary_texts || []).map((pt, pi) => {
          const ta = h("textarea", { class: "field la-cp-ta", rows: 3, placeholder: "Write primary ad text…" });
          ta.value = pt.text || "";
          ta.addEventListener("input", () => { pt.text = ta.value; syncCopyToAds(); });
          return h("div", { class: ["la-cp-item", pt.selected !== false && "on"] },
            h("div", { class: "la-cp-ih" },
              h("label", { class: "la-cp-chk" },
                h("input", { type: "checkbox", checked: pt.selected !== false, onchange: (e) => { pt.selected = e.target.checked; syncCopyToAds(); renderAutoView(autoHost, manualWrap); } }),
                h("strong", null, pt.label || `Primary text ${pi + 1}`)),
              h("div", { class: "la-pc-acts" },
                h("small", { class: "muted" }, pt.inspired_by || ""),
                (P.primary_texts || []).length > 1 ? h("button", { type: "button", class: "la-up-rm", title: "Remove copy", onclick: () => { P.primary_texts.splice(pi, 1); syncCopyToAds(); renderAutoView(autoHost, manualWrap); } }, "×") : null)),
            ta);
        })),
        (P.rag_matches || []).length ? h("details", { class: "la-rag-det" },
          h("summary", null, `See ${(P.rag_matches || []).length} archetype-matched winners & doc examples used (RAG)`),
          h("ul", { class: "la-rag-ul" }, P.rag_matches.map((m) => h("li", null,
            h("b", null, m.source === "doc" ? "Master Doc" : `${m.roas || "—"}× ROAS`),
            (m.archetype_match || []).length ? h("span", { class: "la-tag ai" }, m.archetype_match.join(" · ")) : null,
            " — ", m.excerpt)))) : null,
        (P.avoid_patterns || []).length ? h("details", { class: "la-rag-det" },
          h("summary", null, `Avoided ${(P.avoid_patterns || []).length} past low-ROAS flop patterns`),
          h("ul", { class: "la-rag-ul" }, P.avoid_patterns.map((m) => h("li", null,
            h("b", null, `${m.roas ?? 0}× ROAS (${fmt.inr(m.spend || 0)})`), " — ", m.ad_name || m.headline || m.excerpt)))) : null));

    // 4. Dedicated Separate Headlines & Descriptions Card
    const hasOnlyCarousel = (d.ads || []).length > 0 && (d.ads || []).every((x) => x.format === "carousel");
    const hasCarousel = (d.ads || []).some((x) => x.format === "carousel");
    const activeHlCnt = (P.headline_items || []).filter((x) => x.selected !== false && (x.text || "").trim()).length;
    const addHlBtn = !hasOnlyCarousel && (P.headline_items || []).length < 5 ? h("button", {
      type: "button", class: "btn line sm",
      onclick: (e) => {
        e.preventDefault(); e.stopPropagation();
        P.headline_items.push({ text: "", selected: true });
        renderAutoView(autoHost, manualWrap);
      },
    }, "+ Add headline") : null;

    const headlinesCard = h("details", { class: "card la-as-det", open: true },
      h("summary", { class: "la-as-sum" },
        h("div", { class: "la-as-title" },
          h("span", { class: "la-as-n" }, "Headlines"),
          h("strong", null, hasOnlyCarousel ? "Configured 1 per card inside Carousel deck above" : `${activeHlCnt} active headline${activeHlCnt === 1 ? "" : "s"} & ${(P.descriptions || []).filter((x) => String(x || "").trim()).length} descriptions`),
          hasCarousel && !hasOnlyCarousel ? h("span", { class: "la-tag ai" }, "Applies to Individual Ads (Carousel cards edited inline above)") : h("span", { class: "la-tag" }, "≤ 40 chars recommended")),
        h("div", { class: "la-pc-acts" }, addHlBtn)),
      h("div", { class: "la-as-body" },
        hasOnlyCarousel
          ? h("small", { class: "muted" }, "Every Carousel card has its own dedicated Headline & Sub-headline input inside the Carousel deck above.")
          : [
            h("div", { class: "la-hl-list" }, (P.headline_items || []).map((hiObj, hi) => {
              const cntBadge = h("span", { class: ["la-char-cnt", (hiObj.text || "").length > 40 && "over"] }, `${(hiObj.text || "").length}/40`);
              const inp = h("input", { class: "field sm la-hl-inp", type: "text", maxLength: 80, value: hiObj.text || "", placeholder: `Headline ${hi + 1} (≤ 40 chars)…` });
              inp.addEventListener("input", () => {
                hiObj.text = inp.value;
                cntBadge.textContent = `${inp.value.length}/40`;
                cntBadge.classList.toggle("over", inp.value.length > 40);
                syncCopyToAds();
              });
              return h("div", { class: ["la-hl-item", hiObj.selected !== false && "on"] },
                h("input", { type: "checkbox", checked: hiObj.selected !== false, onchange: (e) => { hiObj.selected = e.target.checked; syncCopyToAds(); renderAutoView(autoHost, manualWrap); } }),
                h("span", { class: "la-ord-num" }, `H${hi + 1}`),
                inp,
                cntBadge,
                (P.headline_items || []).length > 1 ? h("button", { type: "button", class: "la-up-rm", title: "Remove headline", onclick: () => { P.headline_items.splice(hi, 1); syncCopyToAds(); renderAutoView(autoHost, manualWrap); } }, "×") : null);
            })),
            h("div", { class: "la-hl-row" },
              h("div", { class: "la-ie-sec-top" },
                h("span", { class: "la-pub-lbl" }, "Link Descriptions (≤ 30 chars)"),
                (P.descriptions || []).length < 5 ? h("button", { type: "button", class: "la-qchip", onclick: () => { P.descriptions.push(""); renderAutoView(autoHost, manualWrap); } }, "+ Add description") : null),
              h("div", { class: "la-hl-grid" }, (P.descriptions || []).map((desc, di) => {
                const dInp = h("input", { class: "field sm", type: "text", maxLength: 60, value: desc || "", placeholder: `Description ${di + 1} (≤ 30 chars)…` });
                dInp.addEventListener("input", () => { P.descriptions[di] = dInp.value; syncCopyToAds(); });
                return dInp;
              }))),
          ]));

    // 5. 1-Click Publish Action Bar (with live launch summary)
    const actBtn = h("button", { type: "button", class: "btn primary la-pub-cta" },
      D.mode === "read" ? "Write plan (dry run)" : A.publishLive && canPublish ? "Publish live to Meta" : "Create in Meta as Draft");
    const modeSeg = canPublish ? K.seg([
      { value: "draft", label: "Save as Meta Draft" },
      { value: "live", label: "Publish live to Meta" },
    ], A.publishLive ? "live" : "draft", (v) => {
      A.publishLive = (v === "live");
      S.publishLive = A.publishLive;
      actBtn.textContent = A.publishLive ? "Publish live to Meta" : "Create in Meta as Draft";
    }, { small: true }).el : null;

    actBtn.addEventListener("click", async () => {
      syncCopyToAds();
      await save();
      S.publishLive = A.publishLive;
      confirmCreate(actBtn, resultBox);
    });

    const pubSummary = [
      `${fmt.inr(dailyTotal())}/day ${c.budget_level || "CBO"}`,
      `${d.adsets.length} ad set${d.adsets.length === 1 ? "" : "s"} · ${d.ads.length} ad${d.ads.length === 1 ? "" : "s"}`,
      sched.end_date && sched.auto_pause_on_end ? `Auto-pause ${sched.end_date} ${sched.end_time || "23:59"}` : null,
      vr.mode === "attach_id" && vr.rule_set_id ? `Value Rule Set #${vr.rule_set_id}` : null,
      "All Meta creative enhancements OFF",
    ].filter(Boolean).join(" · ");

    const pubBar = h("section", { class: "card la-pub-bar" },
      h("div", { class: "la-pb-info" },
        h("strong", null, "Ready to launch via your Claude subscription + Meta MCP"),
        h("small", { class: "muted" }, pubSummary)),
      h("div", { class: "la-pb-acts" }, modeSeg, actBtn),
      resultBox);

    return h("div", { class: "la-prop-wrap" }, campCard, ...adsetNodes, copyCard, headlinesCard, pubBar);
  }

  function renderHistoryCard() {
    const H = S.history;
    if (!H || !(H.items || []).length) {
      return h("section", { class: "card la-hist" },
        h("div", { class: "la-hist-h" },
          h("h2", null, "Previous launches vs baseline"),
          H && H.baseline_roas ? h("span", { class: "la-tag" }, `30d account baseline: ${H.baseline_roas}× ROAS`) : null),
        h("p", { class: "muted sm" }, "No campaigns launched from here yet. Every campaign you create is tracked here against your baseline ROAS so playbooks keep improving."));
    }
    return h("section", { class: "card la-hist" },
      h("div", { class: "la-hist-h" },
        h("h2", null, "Previous launches vs baseline"),
        H.baseline_roas ? h("span", { class: "la-tag" }, `30d baseline: ${H.baseline_roas}× ROAS`) : null),
      h("div", { class: "tw" }, h("table", { class: "t la-t" },
        h("thead", null, h("tr", null, ["Campaign", "Date", "Status", "Spend", "ROAS", "vs Baseline"].map((x) => h("th", null, x)))),
        h("tbody", null, H.items.slice(0, 10).map((it) => h("tr", null,
          h("td", null, h("strong", null, it.campaign_name)),
          h("td", { class: "num muted" }, it.at ? fmt.date(it.at) : "—"),
          h("td", null, h("span", { class: "la-tag" }, String(it.status || "draft").replace(/_/g, " "))),
          h("td", { class: "num" }, it.spend != null ? fmt.inr(it.spend) : "—"),
          h("td", { class: "num" }, it.roas != null ? `${it.roas}×` : "—"),
          h("td", { class: "num" }, it.delta_vs_baseline != null
            ? h("span", { class: ["delta", it.beat_baseline ? "up rise" : "down fall"] }, `${it.delta_vs_baseline >= 0 ? "+" : ""}${it.delta_vs_baseline}×`)
            : h("span", { class: "muted" }, "Waiting for delivery"))))))));
  }

  async function render(el, ctx) {
    CTX = ctx; ROOT = el;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try { D = await ctx.api("/api/desk/launch/defaults"); }
    catch (e) { K.emptyState(el, { art: "plug", title: "Could not read the launch defaults", action: { label: "Try again", onClick: () => render(el, ctx) } }); return; }
    S = { step: 0, sel: 0, live: [], urls: {}, drafts: [], checks: null, dirty: false, savedText: "", publishLive: false,
      viewMode: "auto", history: null,
      auto: { uploads: [], driveUrl: "", destinationUrl: "", note: "", sampleCopy: "", emojiStyle: "tasteful", sampleMode: "preserve", adFormat: "auto", userFormatLocked: false, orgMeta: null, organizing: false, dragIdx: null, propDrag: null, nPrimary: 5, nHeadlines: 5, optimizeFor: "roas", busy: "", recording: false, transcribing: false, recSec: 0, proposal: null, editCamp: false, editAdset: new Set(), publishLive: false },
      studio: { collapsed: true, prompt: "", driveUrl: "", copyBank: "", showCopy: false, scans: [], selected: new Set(), variants: [], routing: null, busy: "", listening: false } };
    S.draft = freshDraft();
    const topSlot = h("div", { class: "la-top-slot" });
    const autoHost = h("div", { class: "la-auto-host" });
    const studioHost = h("div", { class: "la-studio-host" });
    const manualWrap = h("div", { class: "la-manual-wrap", hidden: true }, h("div", { class: "la-head" }), studioHost, steps(), h("div", { class: "la-body" }));
    el.replaceChildren(topSlot, autoHost, manualWrap);

    // Check for closed-loop Creative Studio proposal handoff (finished creative dropped onto a test campaign card)
    let stProp = null;
    try { const rawSp = sessionStorage.getItem("aib-studio-proposal"); if (rawSp) { stProp = JSON.parse(rawSp); sessionStorage.removeItem("aib-studio-proposal"); } } catch (e) { stProp = null; }
    if (stProp && stProp.draft) {
      S.auto.proposal = stProp;
      S.auto.optimizeFor = (stProp.draft.autonomous && stProp.draft.autonomous.optimize_for) || "roas";
      S.draft = {
        ...freshDraft(),
        ...(stProp.draft || {}),
        campaign: { ...clone(D.campaign), ...((stProp.draft || {}).campaign || {}) },
        adsets: ((stProp.draft || {}).adsets || []).length ? stProp.draft.adsets : [freshAdset()],
        ads: (stProp.draft || {}).ads || [],
        setup: { optimization_goal: D.setup.optimization_goal, ...((stProp.draft || {}).setup || {}) },
      };
      S.dirty = true;
      save();
    }

    // Check for 1-click blueprint handoff from Plan next
    let bp = null;
    try { const rawBp = sessionStorage.getItem(STUDIO_KEY); if (rawBp) { bp = JSON.parse(rawBp); sessionStorage.removeItem(STUDIO_KEY); } } catch (e) { bp = null; }
    if (bp && bp.campaign) {
      S.draft = {
        ...freshDraft(),
        campaign: { ...clone(D.campaign), ...bp.campaign, date: ddmm() },
        adsets: (bp.adsets && bp.adsets.length) ? bp.adsets.map((a) => ({ ...freshAdset(), ...a })) : [freshAdset()],
        ads: [],
        setup: { optimization_goal: D.setup.optimization_goal },
      };
      S.auto.note = bp.prompt || bp.title || "";
      S.studio.prompt = bp.prompt || bp.title || "";
      S.dirty = true;
      K.toast(`Loaded blueprint: ${bp.title || bp.campaign.name}. Drop creatives or paste a Drive link to launch.`, "ok");
    }

    renderAutoView(autoHost, manualWrap);
    renderStudio(studioHost);
    ctx.api("/api/desk/launch/history").then((hist) => {
      if (!el.isConnected) return;
      S.history = hist;
      if (S.viewMode === "auto") renderAutoView(autoHost, manualWrap);
    }).catch(() => {});
    loadDrafts();
    removeEventListener("keydown", keys);
    addEventListener("keydown", keys);
  }

  window.SCREENS.push({ id: "launch", label: "Launch", icon: ICON, render, about: ABOUT.body, keywords: "new campaign create launch builder ad set creative paused draft" });
})();
