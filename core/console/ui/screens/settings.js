// Settings: what may the agent do on its own, and can anything reach Meta or anyone else?
// 1. Safety: dry run (from /api/actions), sending (from /api/agent) and the control mode, as three locks you cannot miss,
//    with the control-mode dial beside them. A one-line set-up checklist sits under it (ticks from the real state).
// 2. The permission matrix: one row per action, columns Never / Ask / Auto; the lit cell is today's rule. Click another
//    cell to change it (Auto asks first and shows the limits). Actions that must always ask show a lock in the Auto column.
// 3. Approvals channel, 4. launch defaults (Meta's creative extras, placements, tracking tags).
// Writes: /api/settings/control_mode, /autonomy, /channel, /enhancement. Sending stays off (dry run) whatever is chosen here.
(function () {
  const SVGNS = "http://www.w3.org/2000/svg";
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/></svg>';

  const MODES = {
    view_only: { label: "View only", line: "Watches and reports", icon: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>' },
    drafts_paused: { label: "Drafts, paused", line: "Builds drafts you switch on", icon: '<path d="M9.5 7v10M14.5 7v10"/>' },
    approve: { label: "Owner approves", line: "Acts after your yes", icon: '<path d="M6 12.5l4 4 8-9"/>' },
  };
  const ACT = {
    pause: { label: "Pause losers", icon: '<path d="M9 6.5v11M15 6.5v11"/>', impact: ["below_bar", "no_purchase"] },
    restart: { label: "Restart paused", icon: '<path d="M8 6.5v11l9-5.5z"/>' },
    budget: { label: "Change budgets", icon: '<path d="M4 17l5-5 4 4 7-7"/><path d="M15 9h5v5"/>', impact: ["budget"] },
    duplicate_draft: { label: "Copy as draft", icon: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 4H6a2 2 0 0 0-2 2v10"/>' },
    bid_strategy: { label: "Bid caps", icon: '<path d="M5 19V9M12 19V5M19 19v-7"/>' },
    launch: { label: "Launch new ads", icon: '<path d="M12 19V5M6 11l6-6 6 6"/>' },
    placements: { label: "Placements", icon: '<rect x="3.5" y="4.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="4.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="14.5" width="7" height="5" rx="1.5"/><rect x="13.5" y="14.5" width="7" height="5" rx="1.5"/>', impact: ["placements"] },
    enhancements: { label: "Creative extras", icon: '<path d="M12 3.5l2.2 5.3 5.3 2.2-5.3 2.2L12 18.5l-2.2-5.3L4.5 11l5.3-2.2z"/>' },
  };
  const AMODE = { never: "Never", ask: "Ask", auto: "Auto" };
  const AWHY = { never: "It never does this.", ask: "It proposes and waits for your yes.", auto: "It acts on its own, within the limits shown." };
  const CH = {
    email: { label: "Email", icon: '<rect x="3.5" y="5.5" width="17" height="13" rx="2"/><path d="M4 7l8 6 8-6"/>' },
    slack: { label: "Slack", icon: '<path d="M9 3.5v17M15 3.5v17M3.5 9h17M3.5 15h17"/>' },
    whatsapp: { label: "WhatsApp", icon: '<path d="M4 20l1.3-4A8 8 0 1 1 8 18.7z"/>' },
    teams: { label: "Teams", icon: '<rect x="3.5" y="6.5" width="11" height="11" rx="2"/><path d="M7 9.5h5M9.5 9.5v5.5"/><circle cx="18" cy="8" r="2.2"/><path d="M16 12h4v4a2 2 0 0 1-4 0"/>' },
  };
  const LOCK = '<rect x="5.5" y="10.5" width="13" height="9" rx="2"/><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>';
  const SHIELD = '<path d="M12 3.5 5.5 6v5.5c0 4.2 2.8 7.4 6.5 8.9 3.7-1.5 6.5-4.7 6.5-8.9V6z"/><path d="m9 12 2.2 2.2L15.2 10"/>';
  const SEND = '<path d="M4 12 20 4.5 15.5 20l-3.7-6.3z"/><path d="M11.8 13.7 20 4.5"/>';
  const TICK = '<path d="M6 12.5l4 4 8-9"/>';
  const ENH_LABEL = { enhance_cta: "Better button text", "3d_animation": "3D animation", add_text_overlay: "Text overlay", text_optimizations: "Text tweaks",
    image_touchups: "Image touch-ups", image_uncrop: "Image uncrop", image_brightness_and_contrast: "Brightness and contrast", video_auto_crop: "Video auto-crop",
    adapt_to_placement: "Fit to placement", reveal_details_over_time: "Reveal details", description_automation: "Auto description", site_extensions: "Site links",
    product_extensions: "Product cards", inline_comment: "Show a comment", text_translation: "Translate text", image_templates: "Image templates",
    image_animation: "Image animation", music: "Music" };

  function svgIcon(paths, cls) {
    const s = document.createElementNS(SVGNS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", cls || "settings-i"); s.setAttribute("aria-hidden", "true");
    s.innerHTML = paths;
    return s;
  }
  function info(text) {
    if (UI.info) return UI.info(text);
    return UI.h("button", { class: "info", type: "button", title: text, "aria-label": text }, "i");
  }
  const human = (s) => ENH_LABEL[s] || String(s).replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
  const pos = (s) => String(s).replace(/^facebook_/, "").replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());

  function limitChips(lim) {
    const out = [];
    for (const [k, v] of Object.entries(lim || {})) {
      if (k === "max_per_day") out.push(v === 0 ? "Always asks" : `≤ ${v} a day`);
      else if (k === "max_step_pct") out.push(`≤ ${v}% a step`);
      else if (k === "max_cap_step_pct") out.push(`≤ ${v}% cap step`);
      else if (k === "only_if_agent_paused_within_days") out.push(`its own pauses, ${v} d`);
      else if (k === "only_rule") out.push("baseline rules only");
      else if (k === "only_turn_off" && v) out.push("turn off only");
      else if (v !== false && v != null) out.push(`${k.replace(/_/g, " ")}: ${v}`);
    }
    return out;
  }

  async function render(el, ctx) {
    const h = UI.h, fmt = ctx.fmt || UI.fmt, api = ctx.api || UI.api;
    el.classList.add("settings");
    UI.skeleton(el, ["big", "row", "row", "row"]);
    let S, impact = null, log = [], act = null, agent = null;
    try {
      const [s, im, c, a, ag] = await Promise.all([
        api("/api/settings"),
        (ctx.impact ? ctx.impact() : api("/api/impact")).catch(() => null),
        api("/api/costs?q=" + encodeURIComponent("\u0000")).catch(() => null),   // matches no product: only the edit log is needed
        api("/api/actions").catch(() => null),   // read only: dry_run
        api("/api/agent").catch(() => null),     // read only: whether the agent's messages are sent
      ]);
      S = s; impact = im; log = (c && c.log) || []; act = a; agent = ag;
    } catch (e) {
      UI.empty(el, { title: "Could not load settings", hint: e.message, icon: "error" });
      return;
    }
    const levers = {};
    for (const l of (impact && impact.levers) || []) levers[l.id] = l;
    const dry = !act || act.dry_run !== false;
    const sending = !!(agent && agent.send);

    const sec = {};
    const section = (id, title, extra, ...kids) => (sec[id] = h("section", { class: "settings-sec", id: "settings-" + id },
      h("header", { class: "settings-sh" }, h("h2", {}, title), extra), ...kids));

    // ------------------------------------------------------------ 1. safety + control mode (the hero)

    function safety() {
      const keys = (S.control_modes || Object.keys(MODES)).filter((k) => MODES[k]);
      const idx = Math.max(0, keys.indexOf(S.control_mode));
      const lock = (cls, icon, label, state, sub, tip) => h("div", { class: "settings-lock " + cls },
        h("span", { class: "settings-lock-i" }, svgIcon(icon)),
        h("span", { class: "settings-lock-l" }, label, info(tip)),
        h("b", { class: "settings-lock-v" }, state),
        h("span", { class: "settings-lock-s" }, sub));
      const modes = Object.values(S.autonomy || {});
      const autoN = modes.filter((a) => a.mode === "auto").length, askN = modes.filter((a) => a.mode === "ask").length, neverN = modes.filter((a) => a.mode === "never").length;
      const take = dry
        ? `Nothing reaches Meta: dry run is on. ${autoN ? `${autoN} of ${modes.length} actions may run alone, within limits` : `All ${modes.length} actions wait for your yes`}${neverN ? `; ${neverN} never run` : ""}.`
        : `Live: approved changes go to Meta. ${autoN} of ${modes.length} actions run alone within limits; ${askN} ask you first.`;
      const dial = h("div", { class: "settings-dial", role: "radiogroup", "aria-label": "Control mode", style: `--n:${keys.length};--i:${idx}` },
        h("i", { class: "settings-dial-trk", "aria-hidden": "true" }, h("i", {})),
        keys.map((k, i) => h("button", { type: "button", role: "radio", "aria-checked": String(k === S.control_mode), class: "settings-step" + (i <= idx ? " on" : "") + (k === S.control_mode ? " cur" : ""),
          tabindex: k === S.control_mode ? "0" : "-1",
          onclick: () => { if (k !== S.control_mode) askMode(k); },
          onkeydown: (e) => { const d = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0; if (d && keys[i + d]) { e.preventDefault(); dial.querySelectorAll("button")[i + d].focus(); } } },
          h("span", { class: "settings-dot" }, svgIcon(MODES[k].icon)),
          h("b", {}, MODES[k].label), h("span", { class: "settings-step-l" }, MODES[k].line))));
      return (sec.control = h("section", { class: "card settings-hero", id: "settings-control", "aria-label": "Safety and control" },
        h("div", { class: "settings-hero-l" },
          h("div", { class: "settings-locks" },
            lock(dry ? "safe" : "live", SHIELD, "Dry run", dry ? "ON" : "OFF", dry ? "nothing goes to Meta" : "changes go to Meta",
              "Dry run records every approved change and sends nothing to Meta. It is switched in the pack's act settings, not here."),
            lock(sending ? "open" : "safe", SEND, "Sending", sending ? "ON" : "OFF", sending ? "to your channel only" : "messages stay in the outbox",
              "Whether the agent's messages leave this computer. Switch it on the Agent screen; it only ever writes to you."),
            lock("mode", MODES[S.control_mode] ? MODES[S.control_mode].icon : TICK, "Control", (MODES[S.control_mode] || { label: S.control_mode }).label.toUpperCase(), (MODES[S.control_mode] || { line: "" }).line,
              "How far the agent goes overall. Nothing reaches Meta while dry run is on.")),
          h("p", { class: "settings-take" }, take)),
        h("div", { class: "settings-hero-r" }, h("span", { class: "settings-eyebrow" }, "Control mode"), dial)));
    }
    function askMode(k) {
      let why;
      UI.modal({
        title: `Switch to ${MODES[k].label.toLowerCase()}?`,
        body(b) {
          why = h("input", { class: "field settings-why", type: "text", maxlength: "200", placeholder: "Why? (optional)", "aria-label": "Reason" });
          b.append(h("div", { class: "settings-modal-mode" }, h("span", { class: "settings-dot cur" }, svgIcon(MODES[k].icon)), h("span", {}, MODES[k].line)), why);
        },
        actions: [{ label: "Cancel", kind: "line" }, { label: "Switch", kind: "primary", onClick: async () => {
          try { await api("/api/settings/control_mode", { method: "POST", body: { mode: k, why: why.value.trim() } }); }
          catch (e) { UI.toast(e.message, "err"); return false; }
          S.control_mode = k;
          UI.toast(`Switched to ${MODES[k].label.toLowerCase()}.`, "ok");
          redraw("control"); redraw("todo");
        } }],
      });
    }

    // ------------------------------------------------------------ set-up checklist (ticks from real state), one line

    function checklist() {
      const chReady = S.channel.current && S.channel.available[S.channel.current] && S.channel.available[S.channel.current].ready;
      const reviewed = Object.values(S.autonomy).some((x) => x.by);
      const launchReviewed = log.some((x) => x.what === "enhancement");
      const items = [
        { done: S.control_mode !== "view_only", label: "Control mode", go: "control", cta: "Choose" },
        { done: reviewed, label: "What it may do alone", go: "autonomy", cta: "Review" },
        { done: !!chReady, label: chReady ? `Approvals by ${CH[S.channel.current]?.label || S.channel.current}` : "Approval channel", go: "channel", cta: "Set up" },
        { done: launchReviewed, label: "Launch defaults", go: "launch", cta: "Check" },
      ];
      const n = items.filter((x) => x.done).length;
      const jump = (x) => { const t = sec[x.go]; if (t) { t.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" }); t.classList.remove("settings-flash"); void t.offsetWidth; t.classList.add("settings-flash"); } };
      return h("section", { class: "settings-todo", "aria-label": "Set-up checklist" },
        h("span", { class: "settings-todo-n" }, h("b", { class: "num" }, `${n}/${items.length}`), n === items.length ? " all set" : " set up"),
        h("span", { class: "settings-todo-bar", "aria-hidden": "true" }, items.map((x) => h("i", { class: x.done ? "done" : "" }))),
        h("ol", { class: "settings-todo-l" }, items.map((x) => h("li", { class: x.done ? "done" : "" },
          x.done ? h("span", { class: "settings-tick", "aria-hidden": "true" }, svgIcon(TICK, "settings-ti")) : null,
          x.done ? h("span", { class: "settings-todo-t" }, x.label, h("span", { class: "sr" }, " (done)"))
            : h("button", { class: "settings-todo-go", type: "button", onclick: () => jump(x) }, x.label, h("span", { class: "sr" }, " (to do)"), h("b", {}, x.cta + " →"))))));
    }

    // ------------------------------------------------------------ 2. the permission matrix

    function leverFor(action) {
      const ids = (ACT[action] && ACT[action].impact) || [action];
      const ls = ids.map((i) => levers[i]).filter(Boolean);
      if (!ls.length) return null;
      const v = ls.reduce((s, l) => s + (l.per_month || 0), 0);
      return { v, kind: ls[0].kind, detail: ls.map((l) => `${l.label}: ${l.detail || ""} (${l.source || "agent"})`).join(" "), low: ls.some((l) => l.confidence === "low") };
    }
    function autonomy() {
      const order = Object.keys(ACT).filter((k) => S.autonomy[k]).concat(Object.keys(S.autonomy).filter((k) => !ACT[k]));
      const cols = ["never", "ask", "auto"].filter((m) => (S.autonomy_modes || ["ask", "auto", "never"]).includes(m));
      const head = h("div", { class: "settings-mx-h", "aria-hidden": "true" }, h("span", {}, "Action"),
        cols.map((m) => h("span", { class: "settings-mx-c m-" + m }, AMODE[m])), h("span", { class: "settings-mx-m" }, "Money it moves"));
      const rows = order.map((k) => {
        const a = S.autonomy[k];
        const locked = (S.always_ask || []).includes(k);
        const lv = leverFor(k);
        const label = (ACT[k] && ACT[k].label) || k;
        const cells = cols.map((m) => {
          const cur = a.mode === m, dis = m === "auto" && locked;
          return h("span", { class: "settings-mx-cell m-" + m + (cur ? " cur" : "") + (dis ? " lock" : "") },
            h("button", { type: "button", "aria-pressed": String(cur), disabled: dis || null, "aria-label": `${label}: ${AMODE[m]}${dis ? " (always asks)" : ""}`,
              title: dis ? "Always asks: this needs your yes every time" : `${AMODE[m]}: ${AWHY[m]}`,
              onclick: () => { if (!cur) setMode(k, m); } },
              dis ? svgIcon(LOCK, "settings-lk") : h("i", { "aria-hidden": "true" }), h("span", { class: "settings-mx-w" }, AMODE[m])));
        });
        return h("div", { class: "settings-mx-r m-" + a.mode + (locked ? " locked" : ""), role: "listitem" },
          h("span", { class: "settings-mx-n" },
            h("span", { class: "settings-aico" }, svgIcon((ACT[k] && ACT[k].icon) || '<circle cx="12" cy="12" r="3.5"/>')),
            h("span", { class: "settings-mx-nt" }, h("b", {}, label),
              h("span", { class: "settings-chips" }, limitChips(a.limits).filter((t) => t !== "Always asks").map((t) => h("span", { class: "settings-lim" }, t)),
                a.by ? h("span", { class: "settings-by num" }, `${a.by}, ${fmt.date(a.at)}`) : null))),
          cells,
          h("span", { class: "settings-mx-m" }, lv ? h("span", { class: "settings-imp num " + (lv.v > 0 ? "pos" : ""), title: lv.detail }, lv.v > 0 ? `${lv.kind === "grow" ? "grow" : "save"} ${fmt.inr(lv.v)}/mo` : "—") : h("span", { class: "settings-imp" }, "—"),
            lv ? info(lv.detail) : null));
      });
      const counts = cols.map((m) => [m, order.filter((k) => S.autonomy[k].mode === m).length]);
      return section("autonomy", "What it may do alone",
        h("span", { class: "settings-sh-x" }, info("Never: it does not do this. Ask: it proposes and waits for your yes. Auto: it acts on its own, within the limits shown. A lock means the action always needs your yes."),
          h("span", { class: "grow" }), counts.map(([m, n]) => h("span", { class: "settings-cnt num m-" + m }, h("i", {}), `${n} ${AMODE[m].toLowerCase()}`))),
        h("div", { class: "card settings-mx" }, head, h("div", { role: "list", "aria-label": "What the agent may do alone" }, rows)));
    }
    function setMode(k, m) {
      const label = (ACT[k] && ACT[k].label) || k;
      const apply = async (why) => {
        const before = S.autonomy[k].mode;
        S.autonomy[k].mode = m; redraw("autonomy");
        try { await api("/api/settings/autonomy", { method: "POST", body: { action: k, mode: m, why } }); }
        catch (e) { S.autonomy[k].mode = before; redraw("autonomy"); UI.toast(e.message, "err"); return false; }
        S.autonomy[k].by = S.autonomy[k].by || "owner"; S.autonomy[k].at = new Date().toISOString().slice(0, 16);
        redraw("autonomy"); redraw("todo"); redraw("control");
        UI.toast(`${label}: ${AMODE[m] || m}.`, "ok");
        return true;
      };
      if (m !== "auto") return apply("");
      let why;
      UI.modal({
        title: `Let the agent ${label.toLowerCase()} on its own?`,
        body(b) {
          why = h("input", { class: "field settings-why", type: "text", maxlength: "200", placeholder: "Why? (optional)", "aria-label": "Reason" });
          b.append(h("div", { class: "settings-chips" }, limitChips(S.autonomy[k].limits).map((t) => h("span", { class: "settings-lim" }, t))),
            h("p", { class: "settings-mnote" }, dry ? "Within these limits. Dry run still keeps Meta untouched." : "Within these limits. Dry run is off: this reaches Meta."), why);
        },
        actions: [{ label: "Cancel", kind: "line" }, { label: "Turn on auto", kind: "primary", onClick: async () => (await apply(why.value.trim())) === false ? false : undefined }],
      });
    }

    // ------------------------------------------------------------ 3. approval channel

    function channels() {
      const cur = S.channel.current;
      const tiles = Object.keys(CH).map((k) => {
        const av = (S.channel.available || {})[k] || { keys: {}, ready: false };
        const keys = Object.entries(av.keys || {});
        const have = keys.filter(([, ok]) => ok).length;
        const missing = keys.filter(([, ok]) => !ok).map(([n]) => n);
        const sel = k === cur;
        return h("button", { type: "button", class: "settings-ch" + (sel ? " sel" : "") + (av.ready ? " ready" : ""), "aria-pressed": String(sel),
          onclick: () => { if (!sel) pickChannel(k); } },
          h("span", { class: "settings-ch-h" }, h("span", { class: "settings-ch-ico" }, svgIcon(CH[k].icon)), h("b", {}, CH[k].label),
            sel ? h("span", { class: "settings-ch-sel" }, "IN USE") : null),
          h("span", { class: "settings-keybar", role: "img", "aria-label": `${have} of ${keys.length} keys set` }, keys.map(([, ok]) => h("i", { class: ok ? "ok" : "" }))),
          av.ready ? h("span", { class: "settings-ready ok" }, svgIcon(TICK, "settings-ti"), "Ready") : h("span", { class: "settings-ready" }, `${missing.length} of ${keys.length} keys missing`),
          missing.length ? h("span", { class: "settings-keys" }, missing.map((n) => h("code", {}, n))) : null,
          k === "email" && S.channel.email_to ? h("span", { class: "settings-to num", title: S.channel.email_to }, S.channel.email_to) : null);
      });
      return section("channel", "Approvals go to", h("span", { class: "settings-sh-x" }, info("Missing keys go in the brand's .env file. Only key names show here, never values. Sending stays off until you switch it on."),
        h("span", { class: "grow" }), h("span", { class: "settings-cnt num" }, h("i", { class: sending ? "on" : "" }), sending ? "sending on" : "sending off")),
        h("div", { class: "settings-chs" }, tiles),
        cur === "email" ? h("div", { class: "settings-chrow" }, h("button", { class: "btn text sm", type: "button", onclick: editEmail }, "Change email address")) : null);
    }
    async function pickChannel(k, email) {
      try { await api("/api/settings/channel", { method: "POST", body: email ? { channel: k, email_to: email } : { channel: k } }); }
      catch (e) { UI.toast(e.message, "err"); return false; }
      S.channel.current = k;
      if (email) S.channel.email_to = email;
      UI.toast(`Approvals go to ${CH[k].label}. Sending stays off.`, "ok");
      redraw("channel"); redraw("todo");
      return true;
    }
    function editEmail() {
      let inp, err;
      UI.modal({
        title: "Send approvals to",
        body(b) {
          inp = h("input", { class: "field settings-why", type: "email", value: S.channel.email_to || "", "aria-label": "Email address", autocomplete: "email" });
          err = h("p", { class: "settings-err", role: "alert" });
          b.append(inp, err);
        },
        actions: [{ label: "Cancel", kind: "line" }, { label: "Save", kind: "primary", onClick: async () => {
          const v = inp.value.trim();
          if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v)) { err.textContent = "Enter an email address."; inp.focus(); return false; }
          return (await pickChannel("email", v)) === false ? false : undefined;
        } }],
      });
    }

    // ------------------------------------------------------------ 4. launch defaults

    function launch() {
      const ld = S.launch_defaults || {};
      const on = new Set(ld.enhancements_on || []);
      const names = [...new Set([...(ld.enhancements_off || []), ...(ld.enhancements_on || [])])].sort((a, b) => human(a).localeCompare(human(b)));
      const count = h("span", { class: "settings-cnt num" }, `${on.size} of ${names.length} on`);
      const grid = h("div", { class: "settings-enh" }, names.map((n) => {
        const input = h("input", { type: "checkbox", role: "switch", checked: on.has(n) || null, "aria-label": human(n) });
        const lab = h("label", { class: "sw settings-sw" + (on.has(n) ? " on" : "") }, input, h("i", { "aria-hidden": "true" }), h("span", {}, human(n)));
        input.addEventListener("change", async () => {
          const v = input.checked;
          input.disabled = true; lab.classList.toggle("on", v);
          try { await api("/api/settings/enhancement", { method: "POST", body: { name: n, on: v } }); }
          catch (e) { input.checked = !v; lab.classList.toggle("on", !v); UI.toast(e.message, "err"); input.disabled = false; return; }
          input.disabled = false;
          v ? on.add(n) : on.delete(n);
          S.launch_defaults.enhancements_on = [...on];
          count.textContent = `${on.size} of ${names.length} on`;
          log.push({ what: "enhancement" });
          redraw("todo");
          UI.toast(`${human(n)} ${v ? "on" : "off"} for new launches.`, "ok");
        });
        return lab;
      }));
      const pl = ld.placements || {};
      const plats = pl.publisher_platforms || [];
      const posRow = (plat, list) => h("div", { class: "settings-plat" },
        h("b", {}, h("i", { "aria-hidden": "true" }), pos(plat)),
        h("span", { class: "settings-chips" }, (list || []).map((p) => h("span", { class: "settings-lim" }, pos(p)))));
      const excluded = pl.excluded || [];
      const utm = ld.utms || "";
      const code = h("code", { class: "settings-utm" }, utm.split("&").map((p, i) => {
        const [k, ...v] = p.split("=");
        return h("span", {}, i ? h("i", { class: "amp" }, "&") : null, h("span", { class: "k" }, k), "=", h("span", { class: "v" }, v.join("=")));
      }));
      const copy = h("button", { class: "btn line sm", type: "button", onclick: async () => {
        try { await navigator.clipboard.writeText(utm); UI.toast("Copied the UTM string.", "ok"); }
        catch (e) { const r = document.createRange(); r.selectNodeContents(code); const s = getSelection(); s.removeAllRanges(); s.addRange(r); UI.toast("Selected: press Ctrl+C to copy.", "warn"); }
      } }, "Copy");
      return section("launch", "Launch defaults", null,
        h("div", { class: "card settings-lcard" },
          h("header", { class: "settings-lh" }, h("h3", {}, "Meta's creative extras"), info("Meta can change your ads on its own (music, crops, text). Off keeps each ad exactly as made."), h("span", { class: "grow" }), count),
          grid),
        h("div", { class: "settings-two" },
          h("div", { class: "card settings-lcard" },
            h("header", { class: "settings-lh" }, h("h3", {}, "Placements"), info("Where new ads may show. Set in the brand's launch_defaults.yaml."), h("span", { class: "grow" }),
              h("span", { class: "settings-cnt num" }, pl.advantage_plus_placements ? "Advantage+ on" : "Advantage+ off")),
            plats.map((p) => posRow(p, pl[p + "_positions"])),
            excluded.length ? h("div", { class: "settings-plat ex" }, h("b", {}, h("i", { "aria-hidden": "true" }), "Never"),
              h("span", { class: "settings-chips" }, excluded.map((x) => h("span", { class: "settings-lim ex" }, x.replace(":*", "").split(":").map(pos).join(": "))))) : null),
          h("div", { class: "card settings-lcard" },
            h("header", { class: "settings-lh" }, h("h3", {}, "Tracking tags"), info("Added to every ad link so store sales can be matched to ads.")),
            utm ? code : h("span", { class: "settings-none" }, "None set"), utm ? h("div", { class: "settings-chrow" }, copy) : null)));
    }

    // ------------------------------------------------------------ assemble

    const parts = { control: safety, todo: checklist, autonomy, channel: channels, launch };
    const slots = {};
    function redraw(id) {
      const n = parts[id]();
      slots[id].replaceWith(n); slots[id] = n;
    }
    for (const id of Object.keys(parts)) slots[id] = parts[id]();
    el.replaceChildren(...Object.values(slots));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "settings", label: "Settings", icon: ICON, render });
})();
