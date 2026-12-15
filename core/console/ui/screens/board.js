/* Agent Board (PRD 21, section 1): one Kanban board per brand. Every agent posts its proposals here as cards;
   cards move Proposed -> Approved -> Executing -> Done, or to Rejected (collapsed until opened).
   - Drag a card to a column (pointer), or focus it and use the keys: A approve, R reject (asks why), ← → move one column,
     ↑ ↓ move between cards, Enter opens it.
   - The drawer shows why, the facts, the money, the safety checks, what the agent was taught, the history and the
     comments; a budget change can be edited before approving; a rejection needs one line of why (the agent learns it).
   - The level switch: manual (only people move cards), assist (the orchestrator approves what your autonomy settings
     allow), auto (everything that passes the safety checks and your limits; launches always wait).
   - Links from the Town: #board?agent=<id>[,<id>…][&card=<card id>] filters to those agents (any of them) and opens
     that card's drawer; #board/<card id or ticket id> opens a card too.
   - "Ask agents for ideas" (POST desk/board/propose) and Refresh (POST desk/board/tick). Opening the screen only reads
     GET desk/board: no pull, no orchestrator run.
   Styles: board.css (bd-). Black and white; green and red only for money. */
(() => {
  "use strict";
  const { h, fmt, toast, modal, drawer } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="9.5" y="4" width="5" height="11" rx="1.5"/><rect x="16" y="4" width="5" height="7" rx="1.5"/></svg>';
  const COLS = [
    { id: "proposed", label: "Proposed", hint: "Waiting for a yes or no." },
    { id: "approved", label: "Approved", hint: "Said yes; the orchestrator routes it to its executor." },
    { id: "executing", label: "Executing", hint: "With its executor or handed to a desk. Not done yet." },
    { id: "done", label: "Done", hint: "Finished, with the result on the card." },
    { id: "rejected", label: "Rejected", hint: "Said no, with a reason the agent learns from." },
  ];
  const ORDER = COLS.map((c) => c.id);
  const LEVEL_LABEL = { manual: "Manual", assist: "Assist", auto: "Auto" };
  const STORE_REJ = "aib-board-rejected-open";
  const STORE_F = "aib-board-filters";
  const S = { data: null, el: null, ctx: null, filters: { agent: "", module: "" }, busy: new Set(), drag: null, focus: null };

  const api = (path, opts) => ((S.ctx && S.ctx.api) || window.UI.api)(path, opts);
  const isMeta = (c) => c.kind === "meta_action" && !!c.ticket_id;
  const kindLabel = (c) => (S.data && S.data.kinds && S.data.kinds[c.kind]) || String(c.kind || "card").replace(/_/g, " ");
  const agentName = (id) => ((S.data && S.data.agents) || []).find((a) => a.id === id)?.name || String(id || "").replace(/_/g, " ");
  const when = (iso) => {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(+d)) return String(iso);
    const today = new Date().toDateString() === d.toDateString();
    const hm = String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
    return today ? hm : d.toLocaleDateString(undefined, { day: "numeric", month: "short" }) + " " + hm;
  };
  const money = (c) => {
    const v = c.money_at_stake;
    if (v === null || v === undefined || !Number.isFinite(+v)) return null;
    const unit = (c.payload && c.payload.money_unit) || "";
    return { v: +v, text: fmt.money(Math.abs(+v)), unit };
  };

  // ---------------------------------------------------------------- the card's explanation (card.explain, optional)
  // {headline, summary, why, evidence[], steps[], pros[], cons[], confidence {score 0-10|null, label, why},
  //  outcomes {revenue, profit, time_saved}, if_nothing, undo, touches, written_by "ai"|"rules"}. Empty parts are skipped.
  const txt = (v) => (v === null || v === undefined ? "" : String(typeof v === "object" ? (v.text || v.label || "") : v).trim());
  const lines = (v) => (Array.isArray(v) ? v : v ? [v] : []).map(txt).filter(Boolean);
  const explainOf = (c) => (c && c.explain && typeof c.explain === "object" && !Array.isArray(c.explain) ? c.explain : null);
  const confOf = (c) => {
    const e = explainOf(c);
    const cf = (e && e.confidence && typeof e.confidence === "object") ? e.confidence : {};
    const raw = cf.score;
    const n = raw === null || raw === undefined || raw === "" ? NaN : +raw;
    return { score: Number.isFinite(n) ? Math.max(0, Math.min(10, n)) : null, label: txt(cf.label), why: txt(cf.why) };
  };
  const scoreText = (n) => (Number.isInteger(n) ? String(n) : n.toFixed(1)) + "/10";
  /** "+₹6,500 a week" -> "pos", "−₹18,000" -> "neg", anything else -> "" (green and red only for money) */
  const signOf = (s) => (/^\s*\+/.test(s) ? "pos" : /^\s*[−-]/.test(s) ? "neg" : "");

  function loadFilters() {
    try { Object.assign(S.filters, JSON.parse(localStorage.getItem(STORE_F) || "{}")); } catch (e) { /* first visit */ }
  }
  function saveFilters() { try { localStorage.setItem(STORE_F, JSON.stringify(S.filters)); } catch (e) { /* private mode */ } }
  const rejOpen = () => { try { return localStorage.getItem(STORE_REJ) === "1"; } catch (e) { return false; } };
  const setRejOpen = (v) => { try { localStorage.setItem(STORE_REJ, v ? "1" : "0"); } catch (e) { /* private mode */ } };

  // ---------------------------------------------------------------- moves

  /** which columns a person may move this card to (the server checks again) */
  function allowed(c) {
    if (isMeta(c)) return c.stage === "proposed" ? ["approved", "rejected"] : [];
    return { proposed: ["approved", "rejected"], approved: ["proposed", "rejected"], executing: ["done", "approved", "proposed"],
      done: [], rejected: ["proposed"] }[c.stage] || [];
  }

  /** primary desk link for a card (Launch Studio first for launch blueprints) */
  function primaryLink(c) {
    const ls = Array.isArray(c && c.links) ? c.links.filter((l) => l && l.href) : [];
    if (c && c.kind === "launch_blueprint") {
      return ls.find((l) => l.href === "#launch") || { label: "Launch Studio", href: "#launch" };
    }
    return ls.find((l) => l.href && l.href !== "#board") || null;
  }

  /** open a card's linked desk, seeding Launch Studio with the blueprint when applicable */
  function openDeskLink(c, link) {
    if (!link || !link.href) return;
    if (link.href === "#launch" && c) {
      const p = c.payload || {};
      const bp = {
        title: c.title || "Launch blueprint",
        prompt: [c.title, c.why, p.audience ? `Audience: ${p.audience}` : "", p.placements ? `Placements: ${p.placements}` : "", p.creative_spec ? `Creative: ${p.creative_spec}` : ""].filter(Boolean).join(" · "),
        campaign: {
          name: p.campaign_name || c.title || "New campaign",
          stage: p.funnel_stage || p.stage || (/bof|retarget/i.test(c.title || "") ? "BOF" : /mof|warm/i.test(c.title || "") ? "MOF" : "TOF"),
          ...(p.daily_budget ? { daily_budget: +p.daily_budget } : {}),
        },
        adsets: p.adsets || (p.audience ? [{ name: p.audience, ...(p.daily_budget ? { daily_budget: +p.daily_budget } : {}) }] : []),
      };
      try { sessionStorage.setItem("aib-launch-blueprint", JSON.stringify(bp)); } catch (e) { /* private */ }
    }
    location.hash = link.href;
  }

  async function move(c, to, { note = "", edit = null } = {}) {
    if (c.stage === to) return;
    if (!allowed(c).includes(to)) {
      toast(isMeta(c) && c.stage !== "proposed" ? "A decided Meta card cannot move back."
        : `A card in ${c.stage} cannot go to ${to}.`, "warn");
      return;
    }
    if (to === "rejected" && !note) { askReject(c); return; }
    if (to === "approved" && c.payload && c.payload.blocked) { toast("Blocked by a safety rule: it cannot be approved.", "warn"); return; }
    S.busy.add(c.id); draw();
    try {
      const body = { card_id: c.id, to, note };
      if (edit) body.edit = edit;
      const r = await api("/api/desk/board/move", { method: "POST", body });
      const nc = r.card;
      replace(nc);
      const res = nc.result && nc.result.text;
      toast(to === "rejected" ? "Rejected. The agent will learn from your reason."
        : to === "approved" ? (res ? res.split(". ")[0] + "." : "Approved.") : `Moved to ${to}.`, nc.error ? "warn" : "ok");
      S.ctx && S.ctx.refreshBadges && S.ctx.refreshBadges();
    } catch (e) {
      toast(e.message, "err");
    } finally {
      S.busy.delete(c.id); S.focus = c.id; draw();
    }
  }

  function replace(card) {
    const i = S.data.cards.findIndex((x) => x.id === card.id);
    if (i >= 0) S.data.cards[i] = card; else S.data.cards.push(card);
    S.data.counts = Object.fromEntries(ORDER.map((s) => [s, S.data.cards.filter((x) => x.stage === s).length]));
  }

  function askReject(c, after) {
    let ta;
    modal({
      title: "Reject: say why",
      body: (box) => {
        box.append(h("p", { class: "bd-muted" }, "One line. The agent learns from it.", K.help("It becomes a rule for every future proposal, or a note about this one case.")),
          h("p", { class: "bd-q" }, c.title));
        ta = h("textarea", { class: "bd-ta", rows: 3, maxlength: 1500, placeholder: "e.g. We never pause a campaign in its first 3 days.", "aria-label": "Why you reject it" });
        box.append(ta);
      },
      actions: [
        { label: "Cancel", kind: "text" },
        { label: "Reject", kind: "danger", onClick: async () => {
          const note = ta.value.trim();
          if (!note) { toast("Say why first (one line).", "warn"); ta.focus(); return false; }
          await move(c, "rejected", { note });
          after && after();
        } },
      ],
    });
  }

  // ---------------------------------------------------------------- the board

  /** #board?agent=a,b&card=C-…  ->  {agents: ["a","b"] | null, card: "C-…" | null} */
  function hashQuery() {
    const hs = location.hash || "";
    const i = hs.indexOf("?");
    if (i < 0) return { agents: null, card: null };
    const q = new URLSearchParams(hs.slice(i + 1));
    const agents = (q.get("agent") || "").split(",").map((x) => x.trim()).filter(Boolean);
    return { agents: agents.length ? agents : null, card: q.get("card") || null };
  }

  function visible(c) {
    if (S.filters.agent && !S.filters.agent.split(",").includes(c.agent)) return false;
    if (S.filters.module && c.module !== S.filters.module) return false;
    return true;
  }

  /** the card face's confidence: "7/10" with a hairline meter (label and why on hover), else the old word */
  function confFace(c) {
    const cf = confOf(c);
    const tip = [cf.label, cf.why].filter(Boolean).join(": ");
    if (cf.score !== null) {
      return h("span", { class: "bd-score", title: tip ? "Confidence · " + tip : "Confidence", "aria-label": `Confidence ${scoreText(cf.score)}` + (cf.label ? `, ${cf.label}` : "") },
        h("i", { class: "bd-score-m", "aria-hidden": "true", style: { "--v": String(cf.score / 10) } }), scoreText(cf.score));
    }
    const word = cf.label || (c.confidence ? String(c.confidence) : "");
    return word ? h("span", { class: "bd-conf", title: cf.why ? "Confidence · " + cf.why : "Confidence" }, word.toLowerCase()) : null;
  }

  // a long server sentence on a tile: a short line, the whole of it on hover (no button inside a clickable card)
  const clip = (t, n = 60) => { const s = String(t || "").replace(/\s+/g, " ").trim(); return s.length <= n ? s : s.slice(0, n).replace(/\s+\S*$/, "") + "…"; };
  const tipped = (node, text) => { if (text && K && K.tip) K.tip(node, String(text)); return node; };

  function cardEl(c) {
    const m = money(c);
    const p = c.payload || {};
    const busy = S.busy.has(c.id);
    const can = allowed(c);
    const viewLink = primaryLink(c);
    const canCancel = (c.stage === "approved" || c.stage === "executing") && can.includes("proposed");
    const quickActs = (viewLink || canCancel)
      ? h("div", { class: "bd-c-acts" },
          viewLink ? h("button", {
            type: "button",
            class: "btn xs line",
            title: `Open in ${viewLink.label}`,
            onpointerdown: (e) => e.stopPropagation(),
            onclick: (e) => { e.stopPropagation(); openDeskLink(c, viewLink); },
          }, "View") : null,
          canCancel ? h("button", {
            type: "button",
            class: "btn xs line",
            title: "Move back to Proposed",
            onpointerdown: (e) => e.stopPropagation(),
            onclick: (e) => { e.stopPropagation(); move(c, "proposed", { note: "cancelled back to proposed" }); },
          }, "Cancel") : null)
      : null;
    const el = h("article", {
      class: ["bd-card", busy && "busy", p.blocked && "blocked", c.error && "err"], tabindex: "0", role: "button",
      "aria-roledescription": "card", "data-id": c.id,
      "aria-label": `${kindLabel(c)} from ${agentName(c.agent)}: ${c.title}. ${c.stage}.` + (can.length ? " A approve, R reject, arrows move." : ""),
    },
    h("div", { class: "bd-c-top" },
      h("span", { class: "bd-kind" }, kindLabel(c)),
      c.version > 1 ? h("span", { class: "bd-ver", title: "Revised by the agent" }, "v" + c.version) : null,
      p.blocked ? h("span", { class: "bd-flag" }, "Blocked") : null,
      h("span", { class: "bd-when" }, when(c.updated_at))),
    h("b", { class: "bd-title" }, c.title),
    h("div", { class: "bd-c-foot" },
      h("span", { class: "bd-agent" }, agentName(c.agent)),
      m ? h("span", { class: ["bd-money", m.v >= 0 ? "pos" : "neg"], title: m.unit ? `${m.text} ${m.unit}` : m.text },
        (m.v >= 0 ? "" : "−") + m.text + (m.unit ? " / " + m.unit.replace(/^a /, "") : "")) : null,
      confFace(c),
      (c.comments || []).length ? h("span", { class: "bd-com", title: "Comments" }, "💬 " + c.comments.length) : null),
    c.stage === "proposed" && c.auto_wait && S.data.level !== "manual" ? tipped(h("p", { class: "bd-wait" }, "Waits for you"), c.auto_wait) : null,
    c.stage !== "proposed" && c.result && c.result.text ? tipped(h("p", { class: ["bd-res", c.error && "err"] }, clip(c.result.text)), c.result.text) : null,
    c.stage === "rejected" && c.rejection && c.rejection.reason ? tipped(h("p", { class: "bd-res" }, "Why: " + clip(c.rejection.reason, 50)), c.rejection.reason) : null,
    quickActs);
    el.addEventListener("click", (e) => { if (S.drag && S.drag.moved) return; openCard(c.id); e.preventDefault(); });
    el.addEventListener("keydown", (e) => onKey(e, c));
    el.addEventListener("pointerdown", (e) => startDrag(e, c, el));
    return el;
  }

  function onKey(e, c) {
    if (e.target.closest("input, textarea, select")) return;
    const k = e.key;
    if (k === "Enter" || k === " ") { e.preventDefault(); openCard(c.id); return; }
    if (k === "a" || k === "A") { e.preventDefault(); move(c, "approved"); return; }
    if (k === "r" || k === "R") { e.preventDefault(); askReject(c); return; }
    if (k === "ArrowLeft" || k === "ArrowRight") {
      e.preventDefault();
      const i = ORDER.indexOf(c.stage);
      const dir = k === "ArrowRight" ? 1 : -1;
      const ok = allowed(c);
      for (let j = i + dir; j >= 0 && j < ORDER.length; j += dir) {
        if (ok.includes(ORDER[j])) { move(c, ORDER[j]); return; }
      }
      toast("No column that way for this card.", "warn");
      return;
    }
    if (k === "ArrowDown" || k === "ArrowUp") {
      e.preventDefault();
      const list = [...S.el.querySelectorAll(`.bd-col[data-stage="${c.stage}"] .bd-card`)];
      const i = list.findIndex((x) => x.dataset.id === c.id);
      const nx = list[i + (k === "ArrowDown" ? 1 : -1)];
      nx && nx.focus();
    }
  }

  // pointer drag: a ghost follows the pointer; the column under it lights up when the move is allowed
  function startDrag(e, c, el) {
    if (e.button !== 0 || S.busy.has(c.id) || !allowed(c).length) return;
    const r = el.getBoundingClientRect();
    S.drag = { c, el, x0: e.clientX, y0: e.clientY, dx: e.clientX - r.left, dy: e.clientY - r.top, w: r.width, moved: false, ghost: null, over: null };
    const mv = (ev) => {
      const d = S.drag; if (!d) return;
      if (!d.moved && Math.hypot(ev.clientX - d.x0, ev.clientY - d.y0) < 6) return;
      if (!d.moved) {
        d.moved = true;
        d.ghost = el.cloneNode(true); d.ghost.classList.add("bd-ghost"); d.ghost.style.width = d.w + "px";
        document.body.append(d.ghost); el.classList.add("dragging");
        S.el.querySelectorAll(".bd-col").forEach((col) => col.classList.toggle("can", allowed(c).includes(col.dataset.stage)));
      }
      d.ghost.style.transform = `translate(${ev.clientX - d.dx}px, ${ev.clientY - d.dy}px)`;
      const under = document.elementFromPoint(ev.clientX, ev.clientY);
      const col = under && under.closest && under.closest(".bd-col");
      if (d.over && d.over !== col) d.over.classList.remove("over");
      d.over = col && col.classList.contains("can") ? col : null;
      d.over && d.over.classList.add("over");
    };
    const up = () => {
      removeEventListener("pointermove", mv); removeEventListener("pointerup", up); removeEventListener("pointercancel", up);
      const d = S.drag;
      if (!d) return;
      d.ghost && d.ghost.remove(); el.classList.remove("dragging");
      S.el.querySelectorAll(".bd-col").forEach((col) => col.classList.remove("can", "over"));
      const to = d.over && d.over.dataset.stage;
      setTimeout(() => { S.drag = null; }, 0);
      if (d.moved && to && to !== c.stage) move(c, to);
    };
    addEventListener("pointermove", mv); addEventListener("pointerup", up); addEventListener("pointercancel", up);
  }

  function column(col, cards) {
    const isRej = col.id === "rejected";
    const open = !isRej || rejOpen();
    const n = cards.length;
    const head = h("header", { class: "bd-col-h" },
      h("b", null, col.label), h("span", { class: "bd-n" }, String(n)),
      isRej ? h("button", { type: "button", class: "btn text sm bd-tog", "aria-expanded": String(open),
        onclick: () => { setRejOpen(!open); draw(); } }, open ? "Hide" : "Show") : null);
    head.title = col.hint;
    const list = h("div", { class: "bd-list", role: "list", "aria-label": col.label });
    if (open) {
      if (!n) list.append(h("p", { class: "bd-none" }, col.id === "proposed" ? "Nothing waiting." : "—"));
      cards.forEach((c) => list.append(h("div", { role: "listitem" }, cardEl(c))));
    }
    return h("section", { class: ["bd-col", !open && "closed"], "data-stage": col.id }, head, open ? list : null);
  }

  function toolbar() {
    const d = S.data;
    const lv = K.seg(d.levels.map((x) => ({ value: x.id, label: LEVEL_LABEL[x.id] || x.id })), d.level, async (v) => {
      if (v === S.data.level) return;
      try {
        const r = await api("/api/desk/board/level", { method: "POST", body: { level: v } });
        toast(`${LEVEL_LABEL[v]}: ${r.says}`, "ok", { ms: 6000 });
        await load(true);
      } catch (e) { toast(e.message, "err"); draw(); }
    }, { small: true, label: "Automation level" });
    const says = (d.levels.find((x) => x.id === d.level) || {}).says || "";
    const sel = (label, key, opts) => h("label", { class: "bd-sel" }, h("span", null, label),
      h("select", { onchange: (e) => { S.filters[key] = e.target.value; saveFilters(); draw(); } },
        h("option", { value: "" }, "All"),
        S.filters[key] && !opts.some((o) => o.id === S.filters[key])
          ? h("option", { value: S.filters[key], selected: true }, S.filters[key].split(",").map((x) => key === "agent" ? agentName(x) : x).join(" + "))
          : null,
        opts.map((o) => h("option", { value: o.id, selected: S.filters[key] === o.id }, `${o.name || o.id} (${o.cards})`))));
    const propose = h("button", { type: "button", class: "btn primary sm" }, "Ask agents for ideas");
    propose.addEventListener("click", () => run(propose, "/api/desk/board/propose", (r) =>
      `${r.posted || 0} new card${r.posted === 1 ? "" : "s"}` + ((r.tick && r.tick.level && r.tick.level.approved || []).length ? `, ${r.tick.level.approved.length} approved by the orchestrator` : "") + "."));
    // PRD 26: one primary (Ask agents for ideas); the orchestrator check is a distinct job, so it stays, in the ⋯ menu
    // (run() only sets .disabled and .textContent on its first argument, so a plain object stands in for a button)
    const tick = K.rowMenu([{ label: "Run the orchestrator check", hint: "Approves waiting cards this level allows", onClick: () => run({}, "/api/desk/board/tick", (r) => {
      const a = (r.tick && r.tick.level && r.tick.level.approved) || [];
      return a.length ? `${a.length} approved by the orchestrator.` : "Up to date.";
    }) }], "More board actions");
    const mode = d.mode ? h("span", { class: "bd-mode", title: "Ads Manager mode" },
      d.mode.dry_run ? "Dry run" : d.mode.mode === "draft" ? "Draft mode" : "Live") : null;
    const last = d.last_tick && d.last_tick.at ? h("span", { class: "bd-muted" }, "Checked " + when(d.last_tick.at)) : null;
    return h("div", { class: "bd-bar" },
      h("div", { class: "bd-lv" }, h("span", { class: "bd-lbl" }, "Level"), lv.el, h("span", { class: "bd-says" }, says)),
      h("div", { class: "bd-tools" },
        d.agents.length > 1 || S.filters.agent ? sel("Agent", "agent", d.agents) : null,
        d.modules.length > 1 ? sel("Module", "module", d.modules.map((m) => ({ ...m, name: m.id.replace(/_/g, " ") }))) : null,
        mode, last, tick, propose));
  }

  async function run(btn, path, msg) {
    btn.disabled = true;
    const label = btn.textContent;
    btn.textContent = "Working…";
    try {
      const r = await api(path, { method: "POST", body: {} });
      const errs = Object.entries((r.sources || {})).filter(([, v]) => v && v.ok === false).map(([k]) => k.replace(/_/g, " "));
      toast(msg(r) + (errs.length ? ` Could not ask: ${errs.join(", ")}.` : ""), errs.length ? "warn" : "ok", { ms: 6000 });
      await load(true);
    } catch (e) { toast(e.message, "err"); }
    finally { btn.disabled = false; btn.textContent = label; }
  }

  function nextStepBanner(cards) {
    if (!K || !K.nextStep) return null;
    const waiting = cards.filter((c) => c.stage === "proposed")
      .sort((a, b) => Math.abs((money(b)?.v) || 0) - Math.abs((money(a)?.v) || 0));
    if (waiting.length) {
      const top = waiting[0];
      const m = money(top);
      return K.nextStep({
        kicker: `${waiting.length} waiting for your yes`,
        title: top.title,
        hint: m ? `Top move (${m.text}). Review and decide.` : "Top pending proposal.",
        action: { label: "Review", onClick: () => openCard(top.id) },
      });
    }
    return K.nextStep({
      kicker: "All clear",
      title: "No proposals waiting right now",
      hint: "Ask your agents to scan live data and post fresh ideas for your approval.",
      action: {
        label: "Ask agents for ideas",
        onClick: async () => {
          try {
            const r = await api("/api/desk/board/propose", { method: "POST", body: {} });
            toast(`${r.posted || 0} new cards.`, "ok");
            await load(true);
          } catch (e) { toast(e.message, "err"); }
        },
      },
    });
  }

  function draw() {
    if (!S.el || !S.data) return;
    const d = S.data;
    const cards = d.cards.filter(visible);
    const cols = COLS.map((col) => column(col, cards.filter((c) => c.stage === col.id)));
    const keep = document.activeElement && document.activeElement.closest && document.activeElement.closest(".bd-card");
    const focusId = S.focus || (keep && keep.dataset.id);
    S.el.replaceChildren(h("div", { class: "bd" }, nextStepBanner(cards), toolbar(),
      h("div", { class: ["bd-cols", !rejOpen() && "rej-closed"] }, cols),
      h("p", { class: "bd-keys bd-muted" }, "A approve · R reject · ← → move · Enter open")));
    if (focusId) {
      const f = S.el.querySelector(`.bd-card[data-id="${CSS.escape(focusId)}"]`);
      f && f.focus({ preventScroll: true });
      S.focus = null;
    }
  }

  // ---------------------------------------------------------------- the drawer

  function sect(title, ...kids) { return h("section", { class: "bd-sec" }, h("h3", null, title), ...kids); }

  /** card.explain as a decision memo: summary first, then why, numbers, steps, pros and cons, confidence, outcome,
      doing nothing, undo and what it touches. Only the sections that have something in them; null when none do. */
  function memo(c, e) {
    const out = [];
    const head = txt(e.headline);
    const sum = txt(e.summary);
    if ((head && head !== c.title) || sum) {
      out.push(h("section", { class: "bd-sec bd-lead" },
        head && head !== c.title ? h("p", { class: "bd-head" }, head) : null,
        sum ? h("p", { class: "bd-sum" }, sum) : null));
    }
    const why = txt(e.why) || txt(c.why);
    if (why) out.push(sect("Why", h("p", null, why)));
    const ev = lines(e.evidence);
    if (ev.length) out.push(sect("The numbers behind it", h("ul", { class: "bd-ev" }, ev.map((x) => h("li", null, x)))));
    const steps = lines(e.steps);
    if (steps.length) out.push(sect(c.stage === "proposed" ? "What happens if you approve" : "What happens next",
      h("ol", { class: "bd-steps" }, steps.map((x) => h("li", null, x)))));
    const pros = lines(e.pros);
    const cons = lines(e.cons);
    if (pros.length || cons.length) {
      const side = (title, xs, cls) => h("div", { class: ["bd-pc-col", cls] }, h("h3", null, title),
        h("ul", { class: "bd-pc-ul" }, xs.map((x) => h("li", null, x))));
      out.push(h("section", { class: "bd-sec bd-pc" }, pros.length ? side("Pros", pros, "pro") : null, cons.length ? side("Cons", cons, "con") : null));
    }
    const cf = confOf(c);
    if (cf.score !== null || cf.label || cf.why) {
      const seg = cf.score !== null ? h("div", { class: "bd-meter", role: "img", "aria-label": `Confidence ${scoreText(cf.score)}` },
        Array.from({ length: 10 }, (_, i) => h("i", { class: i < Math.round(cf.score) ? "on" : null }))) : null;
      out.push(sect("Confidence",
        h("div", { class: "bd-conf-row" }, seg,
          cf.score !== null ? h("b", { class: "bd-conf-n" }, scoreText(cf.score)) : null,
          cf.label ? h("span", { class: "bd-conf-l" }, cf.label) : null),
        cf.why ? h("p", { class: "bd-soft" }, cf.why) : null));
    }
    const oc = (e.outcomes && typeof e.outcomes === "object") ? e.outcomes : {};
    const rows = [["Revenue", txt(oc.revenue), true], ["Profit", txt(oc.profit), true], ["Time saved", txt(oc.time_saved), false]].filter((r) => r[1]);
    if (rows.length) {
      out.push(sect("Expected outcome", h("dl", { class: "bd-out" }, rows.flatMap(([k, v, isMoney]) =>
        [h("dt", null, k), h("dd", { class: isMoney ? signOf(v) : null }, v)]))));
    }
    const nothing = txt(e.if_nothing);
    if (nothing) out.push(sect("If you do nothing", h("p", null, nothing)));
    const undo = txt(e.undo);
    if (undo) out.push(sect("Undo", h("p", null, undo)));
    const touches = txt(e.touches);
    if (touches) out.push(sect("What it touches", h("p", null, touches)));
    return out.length ? h("div", { class: "bd-memo" }, out) : null;
  }

  function openCard(id) {
    const c = S.data.cards.find((x) => x.id === id);
    if (!c) return;
    const p = c.payload || {};
    const m = money(c);
    const e = explainOf(c);
    const cfm = confOf(c);
    const memoConf = !!e && (cfm.score !== null || !!cfm.label || !!cfm.why);
    const by = e && e.written_by === "ai" ? " · written by AI" : e && e.written_by === "rules" ? " · written from the rules" : "";
    drawer({
      title: c.title,
      sub: `${kindLabel(c)} · ${agentName(c.agent)} · ${c.stage}` + (c.ticket_id ? ` · ${c.ticket_id}` : "") + by,
      tags: [p.blocked ? { label: "Blocked", kind: "bad" } : null, c.version > 1 ? { label: "v" + c.version } : null].filter(Boolean),
      width: e ? "min(640px, 100vw)" : undefined,
      body: (box) => {
        const mm = e ? memo(c, e) : null;
        if (mm) box.append(mm);
        else if (c.why) box.append(sect("Why", h("p", null, c.why)));
        const facts = Array.isArray(p.facts) ? p.facts : [];
        const rows = [];
        if (p.entity) rows.push(["Applies to", p.entity]);
        if (p.action) rows.push(["Action", String(p.action).replace(/_/g, " ")]);
        if (p.budget_now) rows.push(["Daily budget now", fmt.money(p.budget_now)]);
        if (p.budget_after) rows.push(["Daily budget after", fmt.money(p.budget_after)]);
        if (p.roas_window) rows.push(["ROAS (window)", (+p.roas_window).toFixed(2) + "×"]);
        if (p.breakeven_roas) rows.push(["Break-even ROAS", (+p.breakeven_roas).toFixed(2) + "×"]);
        if (p.audience) rows.push(["Audience", p.audience]);
        if (p.placements) rows.push(["Placements", p.placements]);
        if (p.creative_spec) rows.push(["Creative", p.creative_spec]);
        if (p.daily_budget) rows.push(["Daily budget", fmt.money(p.daily_budget)]);
        if (p.retailer_ids) rows.push(["Products", String(p.retailer_ids.length)]);
        if (p.undo && !(e && txt(e.undo))) rows.push(["Undo", p.undo]);
        if (rows.length || facts.length) {
          box.append(sect("Facts",
            rows.length ? h("dl", { class: "bd-dl" }, rows.flatMap(([k, v]) => [h("dt", null, k), h("dd", null, String(v))])) : null,
            facts.length ? h("ul", { class: "bd-ul" }, facts.map((f) => h("li", null, typeof f === "string" ? f : (f.text || f.label || JSON.stringify(f))))) : null));
        }
        if (Array.isArray(p.products) && p.products.length) {
          box.append(sect("Products", h("ul", { class: "bd-ul" }, p.products.map((x) => h("li", null, `${x.name || x.retailer_id}` + (x.spend_7d ? ` · ${fmt.money(x.spend_7d)} spent in 7 days` : ""))))));
        }
        if (m) {
          box.append(sect("Money", h("p", { class: ["bd-big", m.v >= 0 ? "pos" : "neg"] }, (m.v >= 0 ? "" : "−") + m.text,
            m.unit ? h("small", null, " " + m.unit) : null),
          c.confidence && !memoConf ? h("p", { class: "bd-muted" }, "Confidence: " + String(c.confidence).toLowerCase()) : null,
          p.simulator ? h("p", { class: "bd-muted" }, p.simulator) : null));
        }
        const checks = Array.isArray(p.checks) ? p.checks : [];
        if (checks.length) {
          box.append(sect("Safety checks", h("ul", { class: "bd-checks" }, checks.map((x) => {
            const st = String(x.status || "").toUpperCase();
            return h("li", { class: st === "FAIL" || st === "BLOCK" ? "fail" : st === "PASS" ? "pass" : "" },
              h("span", { class: "bd-dot", "aria-hidden": "true" }), h("span", null, String(x.rule || "").replace(/_/g, " ")), h("small", null, st.toLowerCase() || "—"));
          }))));
        }
        if (c.memory) {
          const mm = c.memory;
          box.append(sect("What the agent was taught",
            (mm.rules || []).length ? h("ul", { class: "bd-ul" }, mm.rules.map((r) => h("li", null, r))) : null,
            mm.case ? h("p", { class: "bd-muted" }, "Earlier on this: " + mm.case) : null,
            h("p", { class: "bd-muted" }, mm.file)));
        }
        if (c.result && c.result.text) box.append(sect(c.error ? "Not done" : "Result", h("p", { class: c.error ? "bd-errt" : null }, c.result.text)));
        if (c.rejection && c.rejection.reason) {
          const rj = c.rejection;
          box.append(sect("Rejected", h("p", null, rj.reason),
            rj.status === "done" ? h("p", { class: "bd-muted" }, `Kept as ${rj.scope === "general" ? "a rule for every proposal" : "a note on " + (rj.entity || "this case")}: ${rj.rule} (${rj.via === "keywords" ? "sorted by keywords" : "sorted by Claude Haiku"})`)
              : rj.status === "pending" ? h("p", { class: "bd-muted" }, "Being sorted into the agent's memory…") : null));
        }
        const cardLinks = (c.links || []).slice();
        if (c.kind === "launch_blueprint" && !cardLinks.some((l) => l && l.href === "#launch")) {
          cardLinks.unshift({ label: "Launch Studio", href: "#launch" });
        }
        if (cardLinks.length) {
          box.append(sect("View", h("div", { class: "bd-links" }, cardLinks.map((l) =>
            h("button", {
              type: "button",
              class: "btn line sm",
              onclick: () => { document.querySelector(".drawer .dr-x")?.click(); openDeskLink(c, l); },
            }, l.href === "#launch" ? "View in Launch Studio" : l.label)))));
        }
        box.append(actionsBlock(c));
        box.append(commentsBlock(c));
        box.append(sect("History", h("ol", { class: "bd-hist" }, (c.history || []).slice().reverse().map((x) =>
          h("li", null, h("time", null, when(x.at)), h("span", null,
            x.type === "moved" ? `${x.by}: ${x.from} → ${x.to}` + (x.note ? ` · ${x.note}` : "")
              : x.type === "posted" ? `${x.by} posted it` : `${x.type}${x.by ? " · " + x.by : ""}${x.note ? ": " + x.note : ""}`))))));
      },
    });
  }

  function actionsBlock(c) {
    const p = c.payload || {};
    const can = allowed(c);
    const box = h("div", { class: "bd-acts" });
    if (!can.length) {
      box.append(h("p", { class: "bd-muted" }, c.stage === "done" ? "Done. Nothing more to decide." :
        isMeta(c) ? "Decided. The agent makes the change." : "Nothing to decide here."));
      return sect("Decide", box);
    }
    let budget = null;
    if (c.stage === "proposed" && p.editable_budget && p.budget_after) {
      budget = h("input", { type: "number", min: "1", step: "1", value: String(Math.round(p.budget_after)), class: "bd-in", "aria-label": "Daily budget to approve" });
      box.append(h("label", { class: "bd-edit" }, h("span", null, `New daily budget (${fmt.sym().trim()})`), budget,
        h("small", { class: "bd-muted" }, `Proposed ${fmt.money(p.budget_after)}; now ${fmt.money(p.budget_now)}`, K.help("The safety rules check your number again."))));
    }
    const btns = h("div", { class: "bd-btns" });
    const close = () => document.querySelector(".drawer .dr-x")?.click();
    if (can.includes("approved")) {
      const b = h("button", { type: "button", class: "btn primary sm", disabled: !!p.blocked }, c.stage === "executing" ? "Back to approved" : "Approve");
      b.addEventListener("click", async () => {
        let edit = null;
        if (budget) {
          const v = +budget.value;
          if (!(v > 0)) { toast("Type a budget above zero.", "warn"); return; }
          if (Math.round(v) !== Math.round(p.budget_after)) edit = { proposed_daily_budget: v };
        }
        close(); await move(c, "approved", { edit });
      });
      btns.append(b);
    }
    if (can.includes("done")) btns.append(h("button", { type: "button", class: "btn primary sm", onclick: async () => { close(); await move(c, "done", { note: "marked done" }); } }, "Mark done"));
    if (can.includes("proposed")) btns.append(h("button", { type: "button", class: "btn line sm", onclick: async () => { close(); await move(c, "proposed", { note: "back to proposed" }); } }, c.stage === "rejected" ? "Back to proposed" : "Cancel to proposed"));
    if (can.includes("rejected")) {
      const ta = h("textarea", { class: "bd-ta", rows: 2, maxlength: 1500, placeholder: "Why not? One line: the agent learns from it.", "aria-label": "Reason for rejecting" });
      const rb = h("button", { type: "button", class: "btn danger sm" }, "Reject");
      rb.addEventListener("click", async () => {
        const note = ta.value.trim();
        if (!note) { toast("Say why first (one line).", "warn"); ta.focus(); return; }
        close(); await move(c, "rejected", { note });
      });
      box.append(btns, h("div", { class: "bd-rej" }, ta, rb));
    } else box.append(btns);
    return sect("Decide", box);
  }

  function commentsBlock(c) {
    const list = h("ul", { class: "bd-coms" }, (c.comments || []).map((x) => h("li", null, h("b", null, x.by), h("time", null, when(x.at)), h("p", null, x.text))));
    const ta = h("textarea", { class: "bd-ta", rows: 2, maxlength: 2000, placeholder: "A note for the agent. It reads it before it proposes again.", "aria-label": "Comment" });
    const b = h("button", { type: "button", class: "btn line sm" }, "Comment");
    b.addEventListener("click", async () => {
      const text = ta.value.trim();
      if (!text) { ta.focus(); return; }
      b.disabled = true;
      try {
        const r = await api("/api/desk/board/comment", { method: "POST", body: { card_id: c.id, text } });
        replace(r.card);
        list.append(h("li", null, h("b", null, "you"), h("time", null, when(new Date().toISOString())), h("p", null, text)));
        ta.value = "";
        draw();
      } catch (e) { toast(e.message, "err"); }
      finally { b.disabled = false; }
    });
    return sect("Comments", list, h("div", { class: "bd-rej" }, ta, b));
  }

  // ---------------------------------------------------------------- load

  async function load(fresh) {
    const d = await api("/api/desk/board", { fresh: !!fresh });
    S.data = { ...d, cards: (d.cards || []).slice() };
    draw();
  }

  async function render(el, ctx) {
    S.el = el; S.ctx = ctx;
    loadFilters();
    const hq = hashQuery();
    if (hq.agents) S.filters.agent = hq.agents.join(",");     // the Town's link wins over the saved filter (not saved)
    K.skeleton ? K.skeleton(el, 4, "row") : window.UI.skeleton(el, 4, "row");
    try {
      const d = await api("/api/desk/board", { fresh: true });
      S.data = { ...d, cards: (d.cards || []).slice() };
    } catch (e) {
      K.emptyState(el, { art: "inbox", title: "Could not load the board", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (!S.data.exists && !S.data.cards.length) {
      K.emptyState(el, { art: "inbox", title: "No cards yet",
        hint: "Ask the agents for ideas to fill it.",
        action: { label: "Ask agents for ideas", onClick: async () => {
          try {
            const r = await api("/api/desk/board/propose", { method: "POST", body: {} });
            toast(`${r.posted || 0} new cards.`, "ok");
          } catch (e) { toast(e.message, "err"); }
          render(el, ctx);
        } } });
      return;
    }
    draw();
    const seg = ctx && ctx.params && ctx.params[0] && decodeURIComponent(ctx.params[0]).split("?")[0];
    const want = hq.card || seg;
    if (want) {
      const c = S.data.cards.find((x) => x.id === want || x.ticket_id === want);
      c && openCard(c.id);
    }
  }

  async function badge(ctx) {
    const d = await ((ctx && ctx.api) || window.UI.api)("/api/desk/board");
    return (d.counts && d.counts.proposed) || 0;
  }

  // the Town may change the filter while the board is open (#board?agent=… to #board?agent=…)
  addEventListener("hashchange", () => {
    if (!S.el || !S.el.isConnected || !/^#(board|actions)(\?|\/|$)/.test(location.hash) || !S.data) return;
    const hq = hashQuery();
    S.filters.agent = hq.agents ? hq.agents.join(",") : S.filters.agent;
    draw();
    if (hq.card) { const c = S.data.cards.find((x) => x.id === hq.card || x.ticket_id === hq.card); c && openCard(c.id); }
  });

  window.AIB_BOARD = { render, badge, hashQuery };
  window.SCREENS = window.SCREENS || [];
  if (!window.SCREENS.some((s) => s.id === "board")) {
    window.SCREENS.push({
      id: "board", label: "Board", icon: ICON, render, badge,
      keywords: "board kanban cards proposals approve reject queue actions waiting agents",
      about: "Every agent proposal is a card. Drag it to Approved or Rejected, or open it for the evidence. Rejecting needs a reason.",
    });
  }
})();
