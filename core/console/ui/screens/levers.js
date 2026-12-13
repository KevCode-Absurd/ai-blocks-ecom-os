/* Levers: the action plan for one campaign (PRD-buyer-desk.md 5.3). A component, not a screen: the Overview and the
   Analysis screen mount it.

     const L = Levers.mount(el, { campaignId, levers?, data?, onApplied?, onSkipped? })
       campaignId   the campaign (required)
       data         the whole GET /api/desk/levers?id= payload, when the caller already has it (no fetch)
       levers       just the lever rows (drawn at once; the payload is still fetched for the mode and the goal)
       onApplied(r) after an apply: r = POST /api/desk/levers/apply's answer ({results, mode, dry_run, ...})
       onSkipped(r) after a skip: r = POST /api/desk/levers/skip's answer
     L.reload()   L.selected() -> [ids]   L.destroy()

   One dense row per lever: tick, verb, target, current to proposed (with an inline editor for budgets), the effect a
   week (green/red: it is money), the confidence (violet tones), one line why with a "?" whose "Learn more" opens the lever kind's section of the guide (GUIDE below).
   Footer: Skip all, Apply N selected. Apply opens a confirm sheet listing every change in plain words and the mode
   (dry run or live), applies, shows each result, then follows live tickets (GET /api/controls) until they finish.
   Keyboard: space ticks the focused row, enter applies. Numbers come from the server; this file only formats them. */
(() => {
  "use strict";
  const UI = window.UI;
  if (!UI) return;
  const { h, fmt } = UI;
  const K = () => window.K || {};
  const MINUS = "−";

  const LEVEL = { campaign: "campaign", adset: "ad set", ad: "ad", account: "account", catalog: "catalogue" };
  const UNIT = { "gross profit": "GP", revenue: "revenue", "ad spend": "spend" };
  const CONF = { strong: "Strong", likely: "Likely", early: "Early" };
  const CONF_TIP = {
    strong: "Many purchases and a clear gap.",
    likely: "Enough purchases, a real gap.",
    early: "Not much data yet. Off by default.",
  };
  const MODE = {
    read: { chip: "Dry run", line: "Dry run: nothing changes in Meta, it is only planned.", tip: "Nothing changes in Meta. Each change is written down as a plan.", more: "dry-run" },
    draft: { chip: "Draft", line: "Draft: changes are staged in Meta, not published.", tip: "Budget and placement changes are staged in Meta, not published. Pauses need Publish.", more: "dry-run" },
    publish: { chip: "Live", line: "Live: changes go to Meta now and get checked.", tip: "These changes go to Meta now, one after another, and are checked after.", more: "your-click" },
  };
  const GUIDE = {
    budget: { more: "lever-budget" }, pause: { more: "lever-pause" }, restart: { more: "lever-restart" },
    exclude_placement: { more: "lever-exclude-placement" }, shift_budget: { more: "lever-shift-budget" }, test: { more: "lever-test" },
    catalog_hide: { more: "lever-catalog-hide" }, catalog_show: { more: "lever-catalog-show" },
  };
  const isCat = (lv) => lv.kind === "catalog_hide" || lv.kind === "catalog_show";
  const anchor = (kind) => (GUIDE[kind] || { more: "levers" }).more;
  const money = (v) => fmt.inrFull(v);

  function buildLaunchBlueprint(lv, camp) {
    const target = String(lv.target_name || "New Test").trim();
    const why = String(lv.why || "").trim();
    const val = lv.value;
    const adset = { name: target };
    if (val && typeof val === "object") {
      if (val.age && /^\d+-\d+$/.test(String(val.age))) {
        const [mn, mx] = String(val.age).split("-").map(Number);
        if (mn) adset.age_min = mn;
        if (mx) adset.age_max = mx;
      } else if (val.age && /^65\+/.test(String(val.age))) {
        adset.age_min = 65; adset.age_max = 65;
      }
      if (val.gender) {
        const g = String(val.gender).toLowerCase();
        if (g === "female" || g === "women") adset.gender = "female";
        else if (g === "male" || g === "men") adset.gender = "male";
      }
    }
    return {
      title: `Test: ${target}`,
      prompt: [why || `Test ${target}`, camp ? `Based on ${camp}` : ""].filter(Boolean).join(". "),
      campaign: { name: `Test - ${target}`.slice(0, 80) },
      adsets: [adset],
    };
  }

  function openInLaunchStudio(lv, camp) {
    try {
      sessionStorage.setItem("aib-launch-blueprint", JSON.stringify(buildLaunchBlueprint(lv, camp)));
    } catch (e) { /* storage unavailable */ }
    location.hash = "#launch";
  }

  function verb(lv) {
    if (lv.verb) return lv.verb;
    if (lv.kind === "budget") return +lv.proposed > +lv.current ? "Raise budget" : "Cut budget";
    return { pause: "Pause " + LEVEL[lv.level], restart: "Restart " + LEVEL[lv.level], exclude_placement: "Exclude placement",
      shift_budget: "Move budget", test: "Test idea" }[lv.kind] || lv.kind;
  }

  /* The plain sentence the confirm sheet shows for one change, with the buyer's edited value. */
  function sentence(lv, value, camp) {
    const n = lv.target_name;
    switch (lv.kind) {
      case "budget": return `${+value > +lv.current ? "Raise" : "Cut"} ${n}'s daily budget from ${money(lv.current)} to ${money(value)}` + (lv.protects ? `, as it is ${lv.protects}` : "");
      case "pause": return `Pause the ${LEVEL[lv.level]} ${n}` + (lv.protects ? `, as it is ${lv.protects}` : "");
      case "restart": return `Turn the ${LEVEL[lv.level]} ${n} back on`;
      case "exclude_placement": return `Stop showing ${camp || "this campaign"} on ${n} (every live ad set)`;
      case "shift_budget": return `Move ${money(value)} a day from ${lv.from_name} to ${n}`;
      case "test": return `Save "${n}" as a test idea`;
      case "catalog_hide": return `Hide ${n} in the catalogue until you show them again`;
      case "catalog_show": return `Show ${n} again in the catalogue`;
      default: return `${verb(lv)}: ${n}`;
    }
  }

  const isNum = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  /* The effect for the goal (+ is better), and for a change that holds a floor, the profit after ads it saves or costs. */
  function effectEl(v, unit, profit) {
    const u = UNIT[unit] || "";
    const tone = (x) => (+x > 0 ? "pos" : +x < 0 ? "neg" : "");
    const main = isNum(v)
      ? h("span", { class: ["lv-eff-n", tone(v)] }, fmt.inr(+v, { sign: true }), h("span", { class: "lv-unit" }, (u ? " " + u : "") + "/wk"))
      : h("span", { class: "lv-eff-n none" }, "—");
    const sub = isNum(profit) && u !== "GP"
      ? h("span", { class: ["lv-eff-sub", tone(profit)] }, fmt.inr(+profit, { sign: true }), h("span", { class: "lv-unit" }, " profit/wk"))
      : null;
    return h("span", { class: "lv-eff" }, main, sub);
  }

  /* A catalogue lever's number is the spend at stake (money on products nobody can buy), not an effect estimate. */
  function spendEl(lv) {
    return isNum(lv.spend_week_inr)
      ? h("span", { class: "lv-eff" }, h("span", { class: "lv-eff-n" }, fmt.inr(+lv.spend_week_inr), h("span", { class: "lv-unit" }, " spend/wk")))
      : h("span", { class: "lv-eff" }, h("span", { class: "lv-eff-n none" }, "—"));
  }

  /* "Do this every night by itself": the autonomy dial's catalog_visibility (owner only; off by default). */
  function autoEl(lv) {
    if (!lv.auto) return null;
    const box = h("input", { type: "checkbox", checked: !!lv.auto.on, "aria-label": lv.auto.label });
    box.addEventListener("change", async () => {
      box.disabled = true;
      try {
        await UI.api("/api/desk/catalog-stock/auto", { method: "POST", body: { on: box.checked } });
        UI.toast(box.checked ? "On: sold-out products hide and return each night." : "Off: nothing changes without your click.", "ok");
      } catch (e) { box.checked = !box.checked; UI.toast(e.message, "err"); }
      box.disabled = false;
    });
    const lab = h("label", { class: "lv-auto", "data-role": "owner" }, box, " ", lv.auto.label);
    K().tip && K().tip(lab, { body: "Off by default. When on, each night hides sold-out products, shows them when back, and logs a ticket.", more: "catalog-auto" });
    return lab;
  }

  function confEl(c) {
    const el = h("span", { class: ["lv-conf", c] }, CONF[c] || c);
    K().tip && K().tip(el, { body: CONF_TIP[c] || "", more: "confidence" });
    return el;
  }

  /* current -> proposed, with the editor for budgets */
  function changeEl(lv, state, camp) {
    const ed = lv.editable || { type: "none" };
    const box = h("span", { class: "lv-change" });
    if (lv.kind === "test") {
      const go = h("button", {
        type: "button",
        class: "btn line sm lv-launch",
        title: "Open Launch Studio pre-filled with this test so you can review and publish",
        onclick: (e) => { e.stopPropagation(); openInLaunchStudio(lv, camp); },
      }, "Launch test");
      box.append(go);
      return box;
    }
    if (lv.kind === "budget" || lv.kind === "shift_budget") {
      if (lv.kind === "budget") box.append(h("span", { class: "lv-cur" }, money(lv.current)), h("span", { class: "lv-arrow", "aria-hidden": "true" }, "→"));
      if (ed.type === "money") {
        const inp = h("input", { class: "lv-money", type: "number", inputmode: "numeric", min: ed.min, max: ed.max, step: ed.step || 100,
          value: state.value, "aria-label": `New amount for ${lv.target_name}, from ${money(ed.min)} to ${money(ed.max)}` });
        const clampIt = () => {
          let v = Math.round(+inp.value);
          if (!Number.isFinite(v)) v = +lv.proposed;
          v = Math.max(+ed.min, Math.min(+ed.max, v));
          inp.value = v; state.value = v;
        };
        inp.addEventListener("input", () => { if (Number.isFinite(+inp.value) && inp.value !== "") state.value = +inp.value; });
        inp.addEventListener("change", clampIt);
        inp.addEventListener("blur", clampIt);
        box.append(h("span", { class: "lv-field" }, h("span", { class: "lv-rs", "aria-hidden": "true" }, fmt.sym().trim()), inp),
          h("span", { class: "lv-per" }, lv.kind === "shift_budget" ? "/day moved" : "/day"));
      } else if (ed.type === "percent") {
        const out = h("output", { class: "lv-pct" }, state.value + "%");
        const nudge = (d) => { state.value = Math.max(+ed.min, Math.min(+ed.max, +state.value + d * (+ed.step || 1))); out.textContent = state.value + "%"; };
        box.append(h("span", { class: "lv-stepper" },
          h("button", { type: "button", class: "btn sm line", "aria-label": "Less", onclick: () => nudge(-1) }, MINUS), out,
          h("button", { type: "button", class: "btn sm line", "aria-label": "More", onclick: () => nudge(1) }, "+")));
      } else {
        box.append(h("span", { class: "lv-new" }, money(lv.proposed)), h("span", { class: "lv-per" }, "/day"));
      }
      return box;
    }
    const words = { pause: ["On", "Paused"], restart: ["Paused", "On"], exclude_placement: ["On", "Off"], test: [null, "Draft test"],
      catalog_hide: ["Shown", "Hidden"], catalog_show: ["Hidden", "Shown"] }[lv.kind];
    if (words) {
      if (words[0]) box.append(h("span", { class: "lv-cur" }, words[0]), h("span", { class: "lv-arrow", "aria-hidden": "true" }, "→"));
      box.append(h("span", { class: "lv-new" }, words[1]));
    }
    return box;
  }

  function popover(anchorEl, { title, placeholder, ok = "Skip", onOk }) {
    document.querySelectorAll(".lv-pop").forEach((p) => p.remove());
    const ta = h("textarea", { rows: 2, maxlength: 500, placeholder, "aria-label": title });
    const pop = h("div", { class: "lv-pop", role: "dialog", "aria-label": title },
      h("p", { class: "lv-pop-h" }, title),
      ta,
      h("div", { class: "lv-pop-f" },
        h("button", { type: "button", class: "btn sm text", onclick: () => close() }, "Cancel"),
        h("button", { type: "button", class: "btn sm primary", onclick: async (e) => { e.target.disabled = true; try { await onOk(ta.value.trim()); close(); } catch (err) { UI.toast(err.message, "err"); e.target.disabled = false; } } }, ok)));
    const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    function close() { pop.remove(); document.removeEventListener("keydown", key, true); document.removeEventListener("pointerdown", away, true); anchorEl.focus && anchorEl.focus(); }
    const away = (e) => { if (!pop.contains(e.target) && e.target !== anchorEl) close(); };
    document.body.append(pop);
    const r = anchorEl.getBoundingClientRect();
    const w = Math.min(300, innerWidth - 32);
    pop.style.width = w + "px";
    pop.style.left = Math.max(16, Math.min(innerWidth - w - 16, r.right - w)) + "px";
    const below = r.bottom + 6 + 150 < innerHeight;
    pop.style.top = (below ? r.bottom + 6 : Math.max(8, r.top - 6 - pop.offsetHeight)) + "px";
    document.addEventListener("keydown", key, true);
    setTimeout(() => document.addEventListener("pointerdown", away, true), 0);
    ta.focus();
    return close;
  }

  function mount(el, opts = {}) {
    const { campaignId } = opts;
    if (!el || !campaignId) throw new Error("Levers.mount(el, {campaignId}) needs an element and a campaign id");
    let data = opts.data || null;
    let alive = true;
    const state = new Map();   // lever id -> {on, value}
    const root = h("div", { class: "lv", tabindex: "-1" });
    el.replaceChildren(root);

    function setData(d) {
      data = d;
      for (const lv of d.levers || []) {
        if (!state.has(lv.id)) state.set(lv.id, { on: !!lv.default_on && !lv.blocked, value: lv.proposed });
      }
      draw();
    }

    async function load() {
      if (!opts.data && !data) {
        if (Array.isArray(opts.levers) && opts.levers.length) setData({ levers: opts.levers, campaign: { id: campaignId }, goal: {}, mode: null, partial: true });
        else skeleton();
      }
      try {
        const d = await UI.api(`/api/desk/levers?id=${encodeURIComponent(campaignId)}`);
        if (alive) setData(d);
      } catch (e) {
        if (!alive) return;
        if (data && !data.partial) return;
        root.replaceChildren(h("div", { class: "lv-err", role: "alert" }, "Levers did not load: " + e.message, " ",
          h("button", { type: "button", class: "btn sm line", onclick: () => { data = null; load(); } }, "Try again")));
      }
    }

    function skeleton() {
      root.replaceChildren(h("div", { class: "lv-list", "aria-busy": "true" },
        [0, 1, 2, 3, 4].map(() => h("div", { class: "lv-row lv-skel" }, h("span"), h("span"), h("span"), h("span")))));
    }

    const levers = () => (data && data.levers) || [];
    const chosen = () => levers().filter((lv) => state.get(lv.id)?.on && !lv.blocked);

    function covered() {   // ticked campaign pause: the rest of its levers are moot
      const p = levers().find((lv) => lv.kind === "pause" && lv.level === "campaign" && state.get(lv.id)?.on);
      return new Set(p ? p.covers || [] : []);
    }

    function draw() {
      const ls = levers();
      if (!ls.length) {
        root.replaceChildren(h("div", { class: "lv-empty" }, h("span", null, "No levers for this campaign right now."),
          data && data.muted ? h("span", { class: "lv-muted" }, ` ${data.muted} skipped in the last 14 days.`) : null));
        return;
      }
      const cov = covered();
      const unit = data.goal && data.goal.unit;
      const camp = data.campaign && data.campaign.name;
      const list = h("div", { class: "lv-list", role: "list", "aria-label": "Levers" });
      for (const lv of ls) {
        const st = state.get(lv.id);
        const box = h("input", { type: "checkbox", class: "lv-check", checked: st.on, disabled: !!lv.blocked,
          "aria-label": `${verb(lv)}: ${lv.target_name}` });
        box.addEventListener("change", () => { st.on = box.checked; onToggle(lv); });
        const tipBtn = K().help ? K().help({ body: lv.blocked || lv.why, more: anchor(lv.kind) }) : null;
        const skipBtn = h("button", { type: "button", class: "btn sm text lv-skip", "aria-label": `Skip ${verb(lv)}: ${lv.target_name}` }, "Skip");
        skipBtn.addEventListener("click", () => popover(skipBtn, { title: "Why skip it? (optional)", placeholder: "For example: a sale starts on Friday",
          onOk: (reason) => doSkip([{ id: lv.id, reason }]) }));
        const row = h("div", { class: ["lv-row", st.on && "on", lv.blocked && "blocked", cov.has(lv.id) && "covered"], role: "listitem",
          tabindex: "0", dataset: { id: lv.id, kind: lv.kind } },
          h("span", { class: "lv-c" }, box),
          h("span", { class: "lv-what" }, h("span", { class: "lv-verb" }, verb(lv)), h("span", { class: "lv-target", title: lv.target_name }, lv.target_name)),
          changeEl(lv, st, camp),
          isCat(lv) ? spendEl(lv) : effectEl(lv.effect_week_inr, unit, lv.profit_week_inr),
          h("span", { class: "lv-cf" }, confEl(lv.confidence)),
          h("span", { class: "lv-why" }, h("span", { class: "lv-why-t", title: lv.blocked || lv.why },
            cov.has(lv.id) ? "Not needed if the campaign is paused" : (lv.blocked || lv.why)), tipBtn, autoEl(lv)),
          skipBtn);
        row.addEventListener("keydown", (e) => {
          if (e.target !== row) return;
          if (e.key === " " || e.key === "Spacebar") { e.preventDefault(); if (!lv.blocked) { st.on = !st.on; onToggle(lv, row); } }
        });
        list.append(row);
      }
      const n = chosen().length;
      const m = data.mode && MODE[data.mode.mode];
      const modeChip = m ? h("span", { class: ["lv-mode", data.mode.mode] }, m.chip) : null;
      if (modeChip && K().tip) K().tip(modeChip, { body: m.tip || m.line, more: m.more });
      const apply = h("button", { type: "button", class: "btn primary lv-apply", disabled: !n }, n ? `Apply ${n} selected` : "Apply");
      apply.addEventListener("click", () => confirm());
      const skipAll = h("button", { type: "button", class: "btn text lv-skipall" }, "Skip all");
      skipAll.addEventListener("click", () => popover(skipAll, { title: `Skip all ${ls.length}? Why (optional)`, ok: "Skip all",
        placeholder: "For example: we change this campaign next week", onOk: (reason) => doSkip(ls.map((lv) => ({ id: lv.id, reason }))) }));
      const foot = h("div", { class: "lv-foot" },
        h("span", { class: "lv-count" }, `${n} of ${ls.length} selected`, modeChip ? " " : null, modeChip,
          data.muted ? h("span", { class: "lv-muted" }, ` · ${data.muted} skipped lately`) : null),
        h("span", { class: "lv-actions" }, skipAll, apply));
      const focusId = document.activeElement && root.contains(document.activeElement) ? document.activeElement.closest?.(".lv-row")?.dataset.id : null;
      root.replaceChildren(list, foot);
      if (focusId) root.querySelector(`.lv-row[data-id="${CSS.escape(focusId)}"]`)?.focus();
    }

    function onToggle(lv) {
      if (lv.kind === "pause" && lv.level === "campaign" && state.get(lv.id).on) {
        for (const id of lv.covers || []) { const s = state.get(id); if (s) s.on = false; }
      }
      draw();
    }

    root.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.isComposing) return;
      const t = e.target;
      if (t.tagName === "TEXTAREA" || t.tagName === "BUTTON" || t.tagName === "A" || (t.tagName === "INPUT" && t.type === "checkbox")) return;
      if (t.tagName === "INPUT") t.dispatchEvent(new Event("change"));
      if (chosen().length) { e.preventDefault(); confirm(); }
    });

    async function doSkip(items) {
      const r = await UI.api("/api/desk/levers/skip", { method: "POST", body: { campaign_id: campaignId, levers: items } });
      const ok = (r.skipped || []).filter((x) => x.ok).length;
      UI.toast(ok === 1 ? "Skipped. Not proposed again for 14 days." : `${ok} skipped. Not proposed again for 14 days.`, "ok");
      opts.onSkipped && opts.onSkipped(r);
      data = null;
      await load();
      return r;
    }

    async function confirm() {
      const picks = chosen();
      if (!picks.length) return;
      if (!data.mode) { try { setData(await UI.api(`/api/desk/levers?id=${encodeURIComponent(campaignId)}`)); } catch (e) { /* the sheet says mode unknown */ } }
      const m = (data.mode && MODE[data.mode.mode]) || { chip: "Mode unknown", line: "The permission level did not load.", more: "dry-run" };
      const camp = data.campaign && data.campaign.name;
      const rows = new Map();
      UI.modal({
        title: picks.length === 1 ? "Apply 1 change" : `Apply ${picks.length} changes`,
        body: (b) => {
          b.classList.add("lv-sheet");
          const modeLine = h("p", { class: ["lv-sheet-mode", data.mode && data.mode.mode] }, h("span", { class: ["lv-mode", data.mode && data.mode.mode] }, m.chip), " ", m.line.replace(/^[^:]+: (.)/, (_, c) => c.toUpperCase()));
          if (K().help) modeLine.append(" ", K().help({ body: m.tip || m.line, more: m.more }));
          const ol = h("ol", { class: "lv-sheet-list" });
          for (const lv of picks) {
            const st = state.get(lv.id);
            const li = h("li", null, h("span", { class: "lv-s-t" }, sentence(lv, st.value, camp)),
              h("span", { class: "lv-s-eff" }, isCat(lv) ? spendEl(lv) : effectEl(lv.effect_week_inr, data.goal && data.goal.unit, lv.profit_week_inr)),
              h("span", { class: "lv-s-res", "aria-live": "polite" }));
            rows.set(lv.id, li);
            ol.append(li);
          }
          b.append(modeLine, ol);
        },
        actions: [
          { label: "Cancel", kind: "line" },
          { label: picks.length === 1 ? "Apply 1 change" : `Apply ${picks.length} changes`, kind: "primary",
            onClick: async ({ close, el: content }) => {
              const foot = content.parentElement.querySelector("footer");
              foot.querySelectorAll("button").forEach((x) => { x.disabled = true; });
              let r;
              try {
                r = await UI.api("/api/desk/levers/apply", { method: "POST", body: {
                  campaign_id: campaignId,
                  levers: picks.map((lv) => ({ id: lv.id, kind: lv.kind, target_id: lv.target_id, level: lv.level, proposed: state.get(lv.id).value })),
                  skipped: [] } });
              } catch (e) {
                foot.querySelectorAll("button").forEach((x) => { x.disabled = false; });
                throw e;
              }
              showResults(r, rows, picks, camp, close);
              foot.replaceChildren(h("button", { type: "button", class: "btn primary", onclick: () => close() }, "Done"));
              foot.querySelector("button").focus();
              follow(r, rows);
              opts.onApplied && opts.onApplied(r);
              data = null;
              load();
              return false;
            } },
        ],
      });
    }

    function resLine(li, ok, status, message) {
      const res = li.querySelector(".lv-s-res");
      const icon = ok === null ? "dot" : ok ? "check" : "cross";
      res.className = ["lv-s-res", ok === null ? "wait" : ok ? "ok" : "bad"].join(" ");
      res.replaceChildren(h("span", { class: "lv-s-i", html: UI.icons[icon] }), h("span", null, message || status || ""));
    }

    function showResults(r, rows, picks, camp, close) {
      const byId = new Map((picks || []).map((lv) => [lv.id, lv]));
      for (const x of r.results || []) {
        const li = rows.get(x.id);
        if (!li) continue;
        const wait = x.ok && x.status === "running";
        resLine(li, wait ? null : x.ok, x.status, x.message || (x.ok ? "Done" : "Not made"));
        const lv = byId.get(x.id);
        if (x.ok && lv && lv.kind === "test") {
          const res = li.querySelector(".lv-s-res");
          if (res) {
            res.append(h("button", {
              type: "button",
              class: "btn line sm lv-launch",
              onclick: () => { close && close(); openInLaunchStudio(lv, camp); },
            }, "Open in Launch Studio"));
          }
        }
      }
    }

    /* Live tickets run in the background: follow them on GET /api/controls until each is done or failed. */
    function follow(r, rows) {
      const want = new Map();
      for (const x of r.results || []) if (x.ok && x.status === "running") for (const t of x.ticket_ids || []) want.set(t, x.id);
      if (!want.size) return;
      const until = Date.now() + 5 * 60 * 1000;
      const tick = async () => {
        if (!want.size || Date.now() > until) return;
        try {
          const list = await UI.api("/api/controls");
          const by = new Map((list || []).map((t) => [t.ticket_id, t]));
          const per = new Map();
          for (const [tid, lid] of want) {
            const t = by.get(tid);
            if (!t || t.status === "running") continue;
            want.delete(tid);
            per.set(lid, t);
          }
          for (const [lid, t] of per) {
            const still = [...want.values()].includes(lid);
            const li = rows.get(lid);
            if (li && !still) resLine(li, t.status === "done", t.status, t.result);
          }
        } catch (e) { /* keep trying until the time is up */ }
        if (want.size) setTimeout(tick, 2500);
      };
      setTimeout(tick, 2000);
    }

    load();
    return {
      el: root,
      reload() { data = null; return load(); },
      selected() { return chosen().map((lv) => lv.id); },
      destroy() { alive = false; root.remove(); },
    };
  }

  window.Levers = { mount, sentence, verb };
})();
