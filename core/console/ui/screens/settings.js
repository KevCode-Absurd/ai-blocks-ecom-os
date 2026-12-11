// Settings: what may the agent do on its own, and can anything reach Meta or anyone else? Linear direction (28 Nov).
// Metric header: dry run, sending, control mode, actions that run alone, set-up steps done (and Manage people).
// Cards the person can move or hide (K.layout): the control-mode dial, the set-up steps, the permission matrix (one row
// per action, columns Never / Ask / Auto, a share bar of the three on top; Auto asks first and shows the limits; a lock
// means the action always asks), channels (screens/channels.js), Meta's creative extras, placements, tracking tags, and
// Appearance (K.appearance: this person's theme, density, numbers, words, range, motion and sidebar).
// Modules (PRD 21): which modules this brand uses, one switch each, grouped by place (GET /api/desk/modules,
// POST /api/desk/modules/brand {id, on}; owner only; Settings itself is always on). Who may open which module is on People.
// Writes: /api/settings/control_mode, /autonomy, /channel, /enhancement. Sending stays off (dry run) whatever is chosen here.
// Styles: screens/settings.css (prefix settings-).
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
    const K = window.K;
    K.skeleton(el, "dashboard");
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
      K.emptyState(el, { art: "search", title: "Could not load settings: " + e.message });
      return;
    }
    const levers = {};
    for (const l of (impact && impact.levers) || []) levers[l.id] = l;
    const dry = !act || act.dry_run !== false;
    const sending = !!(agent && agent.send);

    // ------------------------------------------------------------ 1. safety + control mode (the hero)

    function header() {
      const modes = Object.values(S.autonomy || {});
      const autoN = modes.filter((a) => a.mode === "auto").length, askN = modes.filter((a) => a.mode === "ask").length, neverN = modes.filter((a) => a.mode === "never").length;
      const m = MODES[S.control_mode] || { label: S.control_mode, line: "" };
      const st = setupItems(), done = st.filter((x) => x.done).length;
      const hasPeople = (window.SCREENS || []).some((x) => x && x.id === "people");
      return K.takeaway({
        verdict: dry ? "good" : "attention",
        status: dry ? "Nothing reaches Meta" : "Live: changes go to Meta",
        numbers: [
          { id: "st-dry", label: "Dry run", value: dry ? "On" : "Off", sub: dry ? "nothing to Meta" : "changes go to Meta",
            help: "Dry run records every approved change and sends nothing to Meta. It is switched in the pack's act settings, not here." },
          { id: "st-send", label: "Sending", value: sending ? "On" : "Off", sub: sending ? "to your channel only" : "outbox only",
            help: "Whether the agent's messages leave this computer. Switch it on the Agent screen; it only ever writes to you." },
          { id: "st-mode", label: "Control", value: m.label, sub: m.line, help: "How far the agent goes overall. Nothing reaches Meta while dry run is on." },
          { id: "st-auto", label: "Runs alone", value: `${autoN} / ${modes.length}`, sub: `${askN} ask · ${neverN} never`,
            help: "Actions set to Auto run on their own within their limits. Ask waits for your yes. Never: it does not do this." },
          { id: "st-setup", label: "Set up", value: `${done} / ${st.length}`, sub: done === st.length ? "all set" : `next: ${st.find((x) => !x.done).label.toLowerCase()}` },
        ],
        action: hasPeople ? { label: "Manage people", href: "#people" } : null,
      });
    }
    function dial() {
      const keys = (S.control_modes || Object.keys(MODES)).filter((k) => MODES[k]);
      const idx = Math.max(0, keys.indexOf(S.control_mode));
      const d = h("div", { class: "settings-dial", role: "radiogroup", "aria-label": "Control mode", style: `--n:${keys.length};--i:${idx}` },
        h("i", { class: "settings-dial-trk", "aria-hidden": "true" }, h("i", {})),
        keys.map((k, i) => h("button", { type: "button", role: "radio", "aria-checked": String(k === S.control_mode), class: "settings-step" + (i <= idx ? " on" : "") + (k === S.control_mode ? " cur" : ""),
          tabindex: k === S.control_mode ? "0" : "-1",
          onclick: () => { if (k !== S.control_mode) askMode(k); },
          onkeydown: (e) => { const dd = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0; if (dd && keys[i + dd]) { e.preventDefault(); d.querySelectorAll("button")[i + dd].focus(); } } },
          h("span", { class: "settings-dot" }, svgIcon(MODES[k].icon)),
          h("b", {}, MODES[k].label), h("span", { class: "settings-step-l" }, MODES[k].line))));
      return d;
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
          redraw("control"); redraw("todo"); redraw("head");
        } }],
      });
    }

    // ------------------------------------------------------------ set-up checklist (ticks from real state), one line

    function setupItems() {
      const chReady = S.channel.current && S.channel.available[S.channel.current] && S.channel.available[S.channel.current].ready;
      const reviewed = Object.values(S.autonomy).some((x) => x.by);
      const launchReviewed = log.some((x) => x.what === "enhancement");
      return [
        { done: S.control_mode !== "view_only", label: "Control mode", go: "control", cta: "Choose" },
        { done: reviewed, label: "What it may do alone", go: "autonomy", cta: "Review" },
        { done: !!chReady, label: chReady ? `Approvals by ${CH[S.channel.current]?.label || S.channel.current}` : "Approval channel", go: "channel", cta: "Set up" },
        { done: launchReviewed, label: "Launch defaults", go: "extras", cta: "Check" },
      ];
    }
    function checklist() {
      const items = setupItems();
      const jump = (x) => {
        const t = cards[x.go];
        if (!t) return;
        const det = t.closest("details");
        if (det) det.open = true;
        requestAnimationFrame(() => {
          t.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
          t.classList.remove("settings-flash"); void t.offsetWidth; t.classList.add("settings-flash");
        });
      };
      return h("ol", { class: "settings-steps", "aria-label": "Set-up steps" }, items.map((x, i) => h("li", { class: x.done ? "done" : "" },
        h("span", { class: "settings-sn", "aria-hidden": "true" }, x.done ? svgIcon(TICK, "settings-ti") : String(i + 1)),
        h("span", { class: "settings-st" }, x.label, h("span", { class: "sr" }, x.done ? " (done)" : " (to do)")),
        x.done ? h("span", { class: "settings-sd" }, "Done") : h("button", { class: "btn text sm", type: "button", onclick: () => jump(x) }, x.cta + " ->"))));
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
      const share = h("div", { class: "settings-share" }, h("span", { class: "settings-bar", role: "img", "aria-label": counts.map(([m, n]) => `${n} ${AMODE[m].toLowerCase()}`).join(", ") },
        counts.filter(([, n]) => n).map(([m, n]) => h("i", { class: "m-" + m, style: { flexGrow: String(n) } }))),
        counts.map(([m, n]) => h("span", { class: "settings-cnt num m-" + m }, h("i", {}), `${n} ${AMODE[m].toLowerCase()}`)));
      return h("div", null, share, h("div", { class: "settings-mx" }, head, h("div", { role: "list", "aria-label": "What the agent may do alone" }, rows)));
    }
    function setMode(k, m) {
      const label = (ACT[k] && ACT[k].label) || k;
      const apply = async (why) => {
        const before = S.autonomy[k].mode;
        S.autonomy[k].mode = m; redraw("autonomy");
        try { await api("/api/settings/autonomy", { method: "POST", body: { action: k, mode: m, why } }); }
        catch (e) { S.autonomy[k].mode = before; redraw("autonomy"); UI.toast(e.message, "err"); return false; }
        S.autonomy[k].by = S.autonomy[k].by || "owner"; S.autonomy[k].at = new Date().toISOString().slice(0, 16);
        redraw("autonomy"); redraw("todo"); redraw("head");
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

    function channels() {   // the panel itself is screens/channels.js (GET /api/channels, POST /api/channels/test)
      const cur = S.channel.current;
      const panel = window.ChannelsPanel ? window.ChannelsPanel((k) => pickChannel(k)) : h("p", { class: "settings-none" }, "The channels panel did not load. Reload the page.");
      return h("div", null, panel,
        cur === "email" ? h("div", { class: "settings-chrow" }, h("button", { class: "btn text sm", type: "button", onclick: editEmail }, "Change email address")) : null);
    }
    async function pickChannel(k, email) {
      try { await api("/api/settings/channel", { method: "POST", body: email ? { channel: k, email_to: email } : { channel: k } }); }
      catch (e) { UI.toast(e.message, "err"); return false; }
      S.channel.current = k;
      if (email) S.channel.email_to = email;
      UI.toast(`Approvals go to ${CH[k].label}. Sending stays off.`, "ok");
      redraw("channel"); redraw("todo"); redraw("head");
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
      return {
        extras: h("div", null, h("div", { class: "settings-share" }, count), grid),
        placements: h("div", { class: "settings-lcard" },
          h("div", { class: "settings-share" }, h("span", { class: "settings-cnt num" }, pl.advantage_plus_placements ? "Advantage+ on" : "Advantage+ off")),
          plats.map((p) => posRow(p, pl[p + "_positions"])),
          excluded.length ? h("div", { class: "settings-plat ex" }, h("b", {}, h("i", { "aria-hidden": "true" }), "Never"),
            h("span", { class: "settings-chips" }, excluded.map((x) => h("span", { class: "settings-lim ex" }, x.replace(":*", "").split(":").map(pos).join(": "))))) : null),
        utms: h("div", { class: "settings-lcard" }, utm ? code : K.emptyState(null, { art: "plug", title: "No tracking tags set" }), utm ? h("div", { class: "settings-chrow" }, copy) : null),
      };
    }

    // ------------------------------------------------------------ 5. modules this brand uses (mothership scoping)

    function modulesPanel() {
      const box = h("div", { class: "settings-mods" }, h("p", { class: "settings-none" }, "Reading the modules…"));
      api("/api/desk/modules").then((M) => paintModules(box, M), (e) => box.replaceChildren(h("p", { class: "settings-none" }, "Could not read the modules: " + e.message)));
      return box;
    }
    function paintModules(box, M) {
      const owner = !!M.people;                  // only an owner gets the people map, and only an owner may switch modules
      const locked = new Set(M.locked || []);
      const on = M.brand_enabled || {};
      const all = M.catalog || [];
      const count = h("span", { class: "settings-cnt num" });
      const recount = () => { count.textContent = `${all.filter((m) => on[m.id] !== false).length} of ${all.length} on`; };
      recount();
      const hubs = [];
      for (const m of all) { let g = hubs.find((x) => x.id === m.hub); if (!g) hubs.push(g = { id: m.hub, label: m.hub_label || m.hub, mods: [] }); g.mods.push(m); }
      const group = (g) => h("div", { class: "settings-modg", style: { display: "grid", gap: "6px", marginTop: "12px" } }, h("b", { class: "settings-modh", style: { font: "500 12.5px var(--sans)", color: "var(--muted)" } }, g.label),
        h("div", { class: "settings-enh" }, g.mods.map((m) => {
          const isOn = on[m.id] !== false, lock = locked.has(m.id);
          const input = h("input", { type: "checkbox", role: "switch", checked: isOn || null, disabled: (lock || !owner) || null, "aria-label": `${m.label} (${g.label})` });
          const lab = h("label", { class: "sw settings-sw" + (isOn ? " on" : ""), title: lock ? "Always on: the way back to switching modules on" : owner ? "" : "Only the owner switches modules" },
            input, h("i", { "aria-hidden": "true" }), h("span", {}, m.label));
          input.addEventListener("change", async () => {
            const v = input.checked;
            input.disabled = true; lab.classList.toggle("on", v);
            try { const r = await api("/api/desk/modules/brand", { method: "POST", body: { id: m.id, on: v } }); Object.assign(on, r.brand_enabled || {}); }
            catch (e) { input.checked = !v; lab.classList.toggle("on", !v); UI.toast(e.message, "err"); input.disabled = false; return; }
            input.disabled = false;
            recount();
            UI.toast(`${m.label} is ${v ? "on" : "off"} for this brand.${v ? "" : " Its screens and data routes are closed to everyone."}`, "ok");
          });
          return lab;
        })));
      box.replaceChildren(h("div", { class: "settings-share" }, count, owner ? null : h("span", { class: "settings-none" }, " · only the owner changes these")),
        ...hubs.map(group),
        h("div", { class: "settings-chrow" }, h("a", { class: "btn text sm", href: "#people" }, "Choose who may open which module")));
    }

    // ------------------------------------------------------------ assemble: the header, then cards whose bodies redraw in place

    let L = launch();
    const models = () => (window.ModelsPanel ? window.ModelsPanel(api) : h("p", { class: "settings-none" }, "The models panel did not load. Reload the page."));
    const notify = () => (window.NotificationsPanel ? window.NotificationsPanel(api) : h("p", { class: "settings-none" }, "The notifications panel did not load. Reload the page."));
    const guardrails = () => (window.MetaGuard ? window.MetaGuard.guardrailsPanel(api) : h("p", { class: "settings-none" }, "Meta guardrails unavailable."));
    const parts = { control: dial, todo: checklist, guardrails, autonomy, notify, channel: channels, models, modules: modulesPanel, extras: () => (L = launch()).extras, placements: () => L.placements, utms: () => L.utms };
    const bodies = {}, cards = {};
    const DEF = {
      control: { title: "Control mode", span: 8, hero: true, help: "How far the agent goes overall: it only watches, it builds drafts you switch on, or it acts after your yes. Nothing reaches Meta while dry run is on." },
      todo: { title: "Set up", span: 4, help: "Four things to check once. Ticks come from the real settings." },
      guardrails: { title: "Meta guardrails", span: 12, help: "Target CPA, 72-hour new-ad protection, and setup leak checks." },
      autonomy: { title: "What it may do alone", span: 12, help: "Never: it does not do this. Ask: it proposes and waits for your yes. Auto: it acts on its own, within the limits shown. A lock means the action always needs your yes. Money it moves: the agent's own estimate of what each action saves or adds a month." },
      notify: { title: "Notifications", span: 12, help: "What reaches you, and when: one morning brief with everything in priority order, a few alerts that cannot wait, and how often the data refreshes on its own. Saved in the brand's notifications.yaml." },
      channel: { title: "Channels", span: 12, help: "Where the agent writes to you, and where approvals go. Keys go in the brand's .env file; only whether each one is set shows here, never its value." },
      modules: { title: "Modules", span: 12, help: "The modules this brand uses. A module that is off leaves the menu and its data routes answer no for everyone. Every module is on unless you switch it off here (saved in the brand's modules.yaml). Workspace, Modules and People are always on. Who may open which module is set per person on People." },
      models: { title: "Models", span: 12, help: "Which AI model does each of the agent's jobs: Claude on your plan, Claude by API key, OpenAI, Gemini, DeepSeek or any OpenAI-compatible service. Keys go in the brand's .env; only whether each is set shows here." },
      extras: { title: "Meta's creative extras", span: 12, help: "Meta can change your ads on its own (music, crops, text). Off keeps each ad exactly as made. Applies to new launches." },
      placements: { title: "Placements", span: 6, help: "Where new ads may show. Set in the brand's launch_defaults.yaml." },
      utms: { title: "Tracking tags", span: 6, help: "Added to every ad link so store sales can be matched to ads." },
    };
    let head = header();
    function redraw(id) {
      if (id === "head") { const n = header(); head.replaceWith(n); head = n; return; }
      if (!bodies[id]) return;
      bodies[id].replaceChildren(parts[id]());
    }
    for (const id of Object.keys(parts)) {
      bodies[id] = h("div", { class: "settings-b" }, parts[id]());
      cards[id] = K.card({ id, ...DEF[id], body: bodies[id], cls: "settings-card" });
    }
    el.replaceChildren(head);
    const essentials = [cards.control, cards.todo];
    if (K.appearance) essentials.push(K.appearance());
    K.layout(el, "settings", essentials);

    // Progressive disclosure: group the remaining 9 power-user cards into 4 clean expandable sections
    const modesArr = Object.values(S.autonomy || {});
    const autoCount = modesArr.filter((a) => a.mode === "auto").length;
    const askCount = modesArr.filter((a) => a.mode === "ask").length;
    const advStack = h("div", { class: "settings-adv-stack" },
      K.disclose({
        summary: "Agent permissions & Meta guardrails",
        hint: "Choose what runs automatically vs asks for approval, plus target CPA and 72-hour protection.",
        meta: `${autoCount} auto, ${askCount} ask`,
        open: false,
        body: h("div", { class: "settings-disc-grid" }, cards.autonomy, cards.guardrails),
      }),
      K.disclose({
        summary: "Notifications, approval channels & AI models",
        hint: "Morning briefs, quiet hours, Slack/WhatsApp/Email delivery, and model routing.",
        meta: CH[S.channel.current]?.label || "Channels & models",
        open: false,
        body: h("div", { class: "settings-disc-grid" }, cards.notify, cards.channel, cards.models),
      }),
      K.disclose({
        summary: "Modules this brand uses",
        hint: "Turn individual desks and hubs on or off for this workspace.",
        meta: "Workspace switches",
        open: false,
        body: h("div", { class: "settings-disc-grid" }, cards.modules),
      }),
      K.disclose({
        summary: "Meta launch defaults",
        hint: "Creative extras, ad placements, and UTM tracking tags for newly created campaigns.",
        meta: "3 defaults",
        open: false,
        body: h("div", { class: "settings-disc-grid" }, cards.extras, cards.placements, cards.utms),
      })
    );
    el.append(advStack);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "settings", label: "Settings", icon: ICON, render, keywords: "dry run sending autonomy notifications email brief alerts quiet hours refresh channels models gpt gemini deepseek claude opus sonnet haiku api key appearance theme",
    about: "What the agent may do on its own, whether anything can reach Meta or anyone else, where it writes to you, launch defaults, and how the console looks to you." });
})();
