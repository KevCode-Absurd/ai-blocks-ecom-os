/* Agent: is the always-on agent working, and is the next move mine? (GET /api/agent, plus /api/actions and /api/log to draw the loop)
   1. The loop: PULL -> CHECK -> PROPOSE -> YOU -> ACT, with the station it is at now lit, and the way back (asleep until the
      next timer) drawn under it. The machine underneath (timers, inbox, outbox, memory, AI today) sits on that return rail.
   2. Talk to it: ask a question (uses the AI, counted against the daily cap) or tell it something to remember.
      The thread shows its replies, including the ones held while sending is off. What you type survives the 3-second refresh.
   3. Wakes next: timers; cancel one, or add a follow-up.
   4. Learned and Memory: its notes, scored calls, your "no"s turned into drafted changes; the standing instructions (editable).
   5. Wake-ups: every run, what woke it, whether it used the AI.
   Writes (all behind a click): /api/agent/run, /say, /cancel, /timer, /memory, /send, /setup. Nothing reaches the ad account here. */
(() => {
  "use strict";
  const { h, info, toast, hover, tip, fmt } = window.UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"/></svg>';
  const P = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const I = {
    pull: P('<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14"/>'),
    check: P('<path d="M12 3.5 5.5 6v5.5c0 4.2 2.8 7.4 6.5 8.9 3.7-1.5 6.5-4.7 6.5-8.9V6z"/><path d="m9 12 2.2 2.2L15.2 10"/>'),
    propose: P('<path d="M4 7.5h16v3a1.8 1.8 0 0 0 0 3.6v3H4v-3a1.8 1.8 0 0 0 0-3.6z"/><path d="M14 7.5v9.6" stroke-dasharray="1.6 2"/>'),
    you: P('<circle cx="12" cy="8.5" r="3.6"/><path d="M5 20a7 7 0 0 1 14 0"/>'),
    act: P('<path d="M4 12 20 4.5 15.5 20l-3.7-6.3z"/><path d="M11.8 13.7 20 4.5"/>'),
    clock: P('<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>'),
    send: P('<path d="M4 12 20 4.5 15.5 20l-3.7-6.3z"/>'),
    play: P('<path d="M8 6v12l10-6z"/>'),
    x: P('<path d="M7 7l10 10M17 7 7 17"/>'),
  };
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const html = (x) => h("span", { html: x, style: { display: "contents" } });
  const day0 = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const when = (iso) => {
    if (!iso) return "—";
    const d = new Date(iso); if (isNaN(d)) return String(iso);
    const t = d.toTimeString().slice(0, 5), diff = Math.round((day0(d) - day0(new Date())) / 864e5);
    return diff === 0 ? t : diff === 1 ? `tmrw ${t}` : diff === -1 ? `yday ${t}` : `${d.getDate()} ${MON[d.getMonth()]} ${t}`;
  };
  /** "in 4 min", "due now", or honestly "overdue 12 min" when the worker has not picked it up. */
  const inMins = (iso) => {
    const m = Math.round((new Date(iso) - Date.now()) / 6e4);
    if (!Number.isFinite(m)) return "—";
    if (m < -2) { const a = -m; return a < 60 ? `overdue ${a} min` : a < 1440 ? `overdue ${Math.round(a / 60)} h` : `overdue ${Math.round(a / 1440)} d`; }
    return m < 1 ? "due now" : m < 60 ? `in ${m} min` : m < 1440 ? `in ${Math.round(m / 60)} h` : `in ${Math.round(m / 1440)} d`;
  };
  const REPEAT = (r, at) => !r ? "once" : r === "daily" ? `daily ${at || ""}` : r === "weekdays" ? `weekdays ${at || ""}` :
    r.startsWith("weekly:") ? `${r.slice(7).split(",").map((d) => d[0] + d.slice(1).toLowerCase()).join(", ")} ${at || ""}` :
    r.startsWith("every:") ? `every ${r.slice(6).replace("m", " min").replace("h", " h").replace("d", " d")}` : r;
  /** Plain text with **bold** and line breaks kept; nothing else is interpreted (the text is never HTML). */
  const rich = (t) => String(t || "").split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((x) => x.startsWith("**") && x.endsWith("**") ? h("b", null, x.slice(2, -2)) : x.replace(/^#{1,4}\s+/gm, ""));
  const plain = (t) => String(t || "").replace(/\*\*/g, "").replace(/\s+/g, " ").trim();
  const card = (title, tipText, right, ...kids) => h("section", { class: "card ag-sec" },
    h("div", { class: "card-h" }, h("h2", null, title), tipText ? info(tipText) : null, h("span", { class: "grow" }), right || null), ...kids);

  let timer = null;
  function stopPoll() { if (timer) { clearTimeout(timer); timer = null; } }
  // drafts survive the 3-second refresh while the agent works
  const draft = { say: null, kind: "question", follow: "", memory: null };

  /* ------------------------------------------------------------------ 1. the loop */
  function loopData(d, act, log) {
    const items = (log && log.items) || [];
    const sync = items.find((x) => x.kind === "sync");
    const lastDay = (k) => { const f = items.find((x) => x.kind === k); if (!f) return []; const dd = String(f.at).slice(0, 10); return items.filter((x) => x.kind === k && String(x.at).slice(0, 10) === dd); };
    const checks = lastDay("check"), props = lastDay("proposal");
    const waiting = act ? (act.items || []).filter((a) => a.status === "waiting") : [];
    const stake = waiting.reduce((s, a) => s + (a.gp_at_stake !== null && Number.isFinite(+a.gp_at_stake) ? +a.gp_at_stake : 0), 0);
    const executed = items.filter((x) => x.kind === "executed").length;
    const blocked = checks.filter((x) => x.status === "BLOCK").length;
    return { sync, checks, blocked, props, waiting, stake, executed, dry: !act || act.dry_run !== false, held: d.outbox.held || 0 };
  }

  function loop(d, L) {
    const busy = d.running || (d.inbox.claimed || 0) > 0;
    const yours = !busy && (L.waiting.length > 0 || L.held > 0);
    const nextT = d.timers[0];
    const stn = (key, verb, big, sub, cls, tipHead, tipLine) => {
      const li = h("li", { class: ["ag-stn", cls], tabindex: "0", "aria-label": `${verb}: ${big}. ${sub}` },
        h("span", { class: "ag-ico" }, html(I[key])),
        h("b", { class: "ag-verb" }, verb),
        h("span", { class: "ag-big num" }, big),
        h("span", { class: "ag-sub" }, sub));
      hover(li, () => tip.text(tipHead, tipLine));
      return li;
    };
    const syncSub = L.sync ? (plain(L.sync.detail).split(/[.;]/)[0] || "data sync") : "no sync yet";
    const ol = h("ol", { class: ["ag-loop", busy && "live"], "aria-label": "The agent's loop, live" },
      stn("pull", "PULL", L.sync ? when(L.sync.at) : "—", syncSub, L.sync && L.sync.status === "FAIL" ? "bad" : "done",
        "Pull", "New days from Meta and the store land in the warehouse. The daily timer runs it; it never needs the AI."),
      stn("check", "CHECK", L.checks.length ? `${L.checks.length - L.blocked}/${L.checks.length}` : "—", L.blocked ? `${L.blocked} stopped by a rule` : L.checks.length ? "passed the rules" : "no checks yet", L.checks.some((x) => x.status === "FAIL") ? "bad" : L.checks.length ? "done" : "",
        "Check", "Every proposal runs the hard rules first (budget step, kill floor, tracking gate). A blocked one never reaches you."),
      stn("propose", "PROPOSE", String(L.props.length), L.props.length === 1 ? "idea last run" : "ideas last run", "done",
        "Propose", "What the last daily run suggested, each with its money and the playbook cards behind it."),
      stn("you", "YOU", String(L.waiting.length), L.waiting.length ? (L.stake > 0 ? `${fmt.inr(L.stake)}/mo at stake` : "wait for your yes") : L.held ? `${L.held} replies held` : "nothing waiting", yours ? "now" : "",
        "You", "Nothing changes in the ad account without your yes. Approve on Today or Actions, or from your channel once sending is on."),
      stn("act", "ACT", L.dry ? "Dry run" : String(L.executed), L.dry ? "nothing goes to Meta" : "sent to Meta", L.dry ? "safe" : "",
        "Act", L.dry ? "Dry run is on: an approved change is recorded, nothing is sent to Meta." : "Live: an approved change goes to Meta within its limits."));
    const wake = nextT ? `${nextT.label} · ${inMins(nextT.due_at)}` : "no timer set";
    const rail = h("div", { class: ["ag-rail", !busy && !yours && "now"] },
      h("span", { class: "ag-rail-t" }, html(I.clock), h("b", null, busy ? "WORKING" : "SLEEPS"), h("span", null, busy ? (d.runs[0] ? d.runs[0].label : "one job") : wake)));
    const mach = h("div", { class: "ag-mach", role: "list", "aria-label": "The queue right now" },
      [["Timers", d.timers.length, "Timers wake it: the daily run, the weekly review, the approval watch, and any follow-up. A timer only drops an event in the inbox."],
       ["Inbox", (d.inbox.pending || 0) + (d.inbox.claimed || 0), "Every event lands here first: a timer, your message, an approval. A repeat delivery is dropped; a restart loses nothing."],
       ["Outbox held", L.held, "What it wants to tell you. While sending is off, messages wait here and in the thread below."],
       ["Memory", d.memory.notes.length + " notes", "Plain files in the brand's memory/ folder: standing instructions and notes. It reads them before every answer."],
       ["AI today", `${d.ai_today}/${d.max_ai}`, "Questions use the AI on your Claude plan, read-only. Timers run scripts only. Today's count against the daily cap."]]
        .map(([k, v, t]) => { const x = h("span", { class: "ag-m", role: "listitem", tabindex: "0" }, h("span", null, k), h("b", { class: "num" }, String(v))); hover(x, () => tip.text(k, t)); return x; }));
    return h("div", { class: "ag-loopw" }, ol, rail, mach);
  }

  function hero(d, L, el, ctx) {
    const api = ctx.api;
    const busy = d.running || (d.inbox.claimed || 0) > 0;
    const nextT = d.timers[0];
    const word = busy ? "Working" : L.waiting.length ? "Your move" : "Asleep";
    const take = busy ? `On it: ${d.runs[0] ? d.runs[0].label.toLowerCase() : "a job"}. This screen refreshes itself.`
      : [L.waiting.length ? `${L.waiting.length} change${L.waiting.length > 1 ? "s" : ""} wait for your yes${L.stake > 0 ? `, ${fmt.inr(L.stake)}/mo at stake` : ""}.` : "Nothing needs you.",
         L.held && !d.send ? `${L.held} repl${L.held > 1 ? "ies" : "y"} held while sending is off.` : null,
         nextT ? `Next wake: ${nextT.label.toLowerCase()}, ${inMins(nextT.due_at)}.` : null].filter(Boolean).join(" ");
    const runBtn = h("button", { class: "btn line sm", type: "button", disabled: busy || null, onclick: async () => {
      runBtn.disabled = true;
      try { await api("/api/agent/run", { method: "POST", body: {} }); toast("Running a pass."); render(el, ctx); } catch (e) { toast(e.message, "err"); runBtn.disabled = false; }
    } }, html(I.play), busy ? "Working…" : "Run a pass");
    const sendSw = h("div", { class: "ag-send" });
    window.UI.charts.toggle(sendSw, { on: d.send, label: d.send ? "Sending on" : "Sending off", onChange: async (on) => {
      if (on && !confirm("Send the agent's messages to your channel in approvals.yaml? Only you receive them.")) { render(el, ctx); return; }
      try { await api("/api/agent/send", { method: "POST", body: { on } }); toast(on ? "Sending is on." : "Sending is off."); render(el, ctx); } catch (e) { toast(e.message, "err"); }
    } });
    return h("section", { class: ["card", "ag-hero", busy && "busy"], "aria-label": "Agent status" },
      h("div", { class: "ag-top" },
        h("div", { class: "ag-state" },
          h("span", { class: "ag-eyebrow" }, h("i", { class: ["ag-pulse", busy && "on", !busy && L.waiting.length && "you"], "aria-hidden": "true" }), `Always-on · pack ${d.pack || "—"}`),
          h("h2", { class: "ag-word" }, word),
          h("p", { class: "ag-take" }, take)),
        h("div", { class: "ag-ctl" },
          h("span", { class: ["ag-safe", L.dry ? "on" : "off"], title: L.dry ? "Approved changes are recorded, nothing is sent to Meta." : "Approved changes go to Meta." },
            h("i", { "aria-hidden": "true" }), L.dry ? "DRY RUN" : "LIVE"),
          h("span", { class: "ag-sendw" }, sendSw, info("Sending off: its messages stay in the outbox and this thread. On: they go only to your channel in approvals.yaml, never to anyone else.")),
          runBtn)),
      loop(d, L));
  }

  /* ------------------------------------------------------------------ 2. talk */
  function talk(d, el, ctx) {
    const api = ctx.api;
    const thread = h("div", { class: "ag-thread", role: "log", "aria-live": "polite" },
      ...(d.conversation.length ? d.conversation.map((m) => h("div", { class: `ag-msg ${m.who} ${m.kind || ""}` },
        h("div", { class: "ag-bub" }, m.who === "owner" && m.kind === "note" ? h("b", { class: "ag-rem" }, "REMEMBER ") : null, ...rich(m.text)),
        h("div", { class: "ag-meta" }, h("span", { class: "num" }, when(m.at)),
          m.who === "agent" ? h("span", { class: ["ag-mst", m.status] }, m.status === "held" ? "held · sending off" : m.status, m.channel && m.channel !== "file" ? ` · ${m.channel}` : "") :
          m.status === "pending" ? h("span", { class: "ag-mst" }, m.not_before ? `waits until ${when(m.not_before)}` : "in the inbox") :
          m.status === "claimed" ? h("span", { class: "ag-mst live" }, "working on it") : m.status === "failed" ? h("span", { class: "ag-mst failed" }, "failed") : null,
          m.status === "pending" ? h("button", { class: "ag-x", type: "button", title: "Cancel", "aria-label": "Cancel this message", onclick: () => doCancel(m.id) }, html(I.x)) : null)))
        : [h("div", { class: "ag-hello" }, html(I.you), h("p", null, "Ask about the account, or tell it a fact to keep: a sale date, a product you push, a rule."))]));
    const ta = h("textarea", { class: "ag-ta", rows: 2, placeholder: "Ask about your account…", maxlength: 8000, "aria-label": "Message to the agent" });
    const asked = UI.store.get("aib-ask");   // typed into the Ctrl+K menu: lands here, ready to send (nothing is sent by itself)
    if (asked) { ta.value = asked; UI.store.set("aib-ask", ""); draft.say = asked; queueMicrotask(() => ta.focus()); }
    else if (draft.say) ta.value = draft.say;
    ta.addEventListener("input", () => { draft.say = ta.value; });
    let kind = draft.kind;
    const hint = h("span", { class: "ag-hint num" });
    const setHint = () => {
      hint.textContent = kind === "question" ? `AI ${d.ai_today}/${d.max_ai} today` : "no AI used";
      ta.placeholder = kind === "question" ? "Ask about your account…" : "Tell it something to remember…";
    };
    const segBox = h("span");
    window.UI.charts.segmented(segBox, [{ value: "question", label: "Ask" }, { value: "note", label: "Remember" }], kind, (k) => { kind = k; draft.kind = k; setHint(); }, { small: true, label: "Message kind" });
    setHint();
    const go = h("button", { class: "btn primary sm", type: "button", onclick: async () => {
      const text = ta.value.trim();
      if (!text) return ta.focus();
      go.disabled = true;
      try { await api("/api/agent/say", { method: "POST", body: { text, kind } }); ta.value = ""; draft.say = null; toast(kind === "question" ? "Asked. The answer appears here." : "Saved to memory."); render(el, ctx); }
      catch (e) { toast(e.message, "err"); go.disabled = false; }
    } }, html(I.send), "Send");
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) go.click(); });
    async function doCancel(ref) { try { await api("/api/agent/cancel", { method: "POST", body: { ref } }); render(el, ctx); } catch (e) { toast(e.message, "err"); } }
    queueMicrotask(() => { thread.scrollTop = thread.scrollHeight; });
    return card("Talk to it", "Answers come from your warehouse, brand brain, playbook cards and its notes. Ask uses the AI on your Claude plan, read-only; Remember saves a note and uses no AI. It cannot change the ad account from here.",
      h("span", { class: "ag-n num" }, `${d.conversation.length} messages`),
      thread,
      h("div", { class: "ag-compose" }, ta, h("div", { class: "ag-row" }, segBox, hint, h("span", { class: "grow" }), h("span", { class: "ag-kbd", "aria-hidden": "true" }, h("kbd", null, "Ctrl"), h("kbd", null, "↵")), go)));
  }

  /* ------------------------------------------------------------------ 3. timers */
  function timersCard(d, el, ctx) {
    const api = ctx.api;
    const soon = d.timers.map((t) => new Date(t.due_at) - Date.now()).filter((x) => x > 0);
    const span = Math.max(36e5, ...soon.map((x) => Math.min(x, 7 * 864e5)));
    const rows = d.timers.map((t) => {
      const ms = new Date(t.due_at) - Date.now();
      const li = h("li", { class: "ag-tm", tabindex: "0" },
        h("span", { class: "ag-tm-ico" }, html(I.clock)),
        h("span", { class: "ag-tm-m" }, h("b", null, t.label), h("span", { class: "ag-rep num" }, REPEAT(t.repeat, t.at_time))),
        h("span", { class: ["ag-when", "num", ms < -12e4 && "late"] }, inMins(t.due_at)),
        h("button", { class: "ag-x", type: "button", title: "Cancel this timer", "aria-label": `Cancel ${t.label}`, onclick: async (e) => {
          e.stopPropagation();
          if (!confirm(`Cancel "${t.label}"${t.repeat ? " and every later one" : ""}?`)) return;
          try { await api("/api/agent/cancel", { method: "POST", body: { ref: "t" + t.id } }); render(el, ctx); } catch (er) { toast(er.message, "err"); }
        } }, html(I.x)),
        h("i", { class: "ag-tm-bar", "aria-hidden": "true", style: { width: (ms > 0 ? Math.max(2, (1 - Math.min(ms, span) / span) * 100) : 100).toFixed(1) + "%" } }));
      hover(li, () => tip.text(`${t.label} · ${when(t.due_at)}`, t.note || REPEAT(t.repeat, t.at_time)));
      return li;
    });
    const what = h("input", { class: "field ag-in", placeholder: "How did the new reels do?", maxlength: 500, value: draft.follow || "", "aria-label": "Follow-up question" });
    what.addEventListener("input", () => { draft.follow = what.value; });
    const after = h("span");
    let mins = 1440;
    window.UI.charts.segmented(after, [{ value: 60, label: "1h" }, { value: 1440, label: "1d" }, { value: 4320, label: "3d" }, { value: 10080, label: "1w" }], mins, (m) => { mins = m; }, { small: true, label: "Ask after" });
    const add = h("button", { class: "btn line sm", type: "button", onclick: async () => {
      if (!what.value.trim()) return what.focus();
      try { await api("/api/agent/timer", { method: "POST", body: { kind: "question", note: what.value.trim(), in_minutes: mins } }); draft.follow = ""; toast("Follow-up set."); render(el, ctx); }
      catch (e) { toast(e.message, "err"); }
    } }, "Add");
    return card("Wakes next", "Timers drop an event in the inbox at their time. If this computer was off, a missed run catches up once when it is under 12 hours late; older ones are skipped. The bar fills as a timer comes due.", null,
      rows.length ? h("ul", { class: "ag-tms" }, ...rows) : h("p", { class: "ag-calm" }, "No timers."),
      h("div", { class: "ag-follow" }, h("span", { class: "ag-lbl" }, "Check later", info("It asks itself this question when the timer fires (uses the AI then).")), what,
        h("div", { class: "ag-row" }, after, h("span", { class: "grow" }), add)));
  }

  /* ------------------------------------------------------------------ 4. learned + memory */
  function learnedCard(d) {
    const KIND = { note: "NOTE", scored: "SCORED", pending: "TO CHECK", draft: "FROM NO", account: "ACCOUNT", run: "PROBLEM" };
    const items = d.learned;
    return card("Learned", "Everything that changes how it decides: your notes, its past calls checked against what happened (the cards they cited move up or down), your rejections drafted as rule changes, and settings your own history produced. Hover a row for the detail.",
      h("span", { class: "ag-n num" }, String(items.length)),
      items.length ? h("ol", { class: "ag-tl" }, ...items.map((x) => {
        const li = h("li", { class: ["ag-tli", x.good === true ? "good" : x.good === false ? "bad" : ""], tabindex: x.detail ? "0" : null },
          h("b", { class: "ag-tag" }, KIND[x.kind] || String(x.kind).toUpperCase()), h("span", { class: "ag-tli-t" }, x.title), h("span", { class: "ag-when num" }, x.at ? fmt.date(x.at) : ""));
        if (x.detail) hover(li, () => tip.text(KIND[x.kind] || x.kind, x.detail));
        return li;
      }))
        : h("p", { class: "ag-calm" }, "Nothing yet. Calls are checked 7, 14 and 30 days on."));
  }

  function memoryCard(d, el, ctx) {
    const api = ctx.api, M = d.memory;
    const ta = h("textarea", { class: "ag-ta mono", rows: 7, spellcheck: "false", "aria-label": "Standing instructions" });
    ta.value = draft.memory !== null ? draft.memory : M.instructions;
    ta.addEventListener("input", () => { draft.memory = ta.value; });
    const save = h("button", { class: "btn line sm", type: "button", onclick: async () => {
      try { await api("/api/agent/memory", { method: "POST", body: { instructions: ta.value } }); draft.memory = null; toast("Saved. It reads them before every answer."); }
      catch (e) { toast(e.message, "err"); }
    } }, "Save");
    return card("Memory", "Plain files in memory/ in the brand folder: read or edit them anywhere. The brand brain is its handbook and the warehouse its records; memory keeps only what those do not.", null,
      h("div", { class: "ag-lbl" }, "Standing instructions", info("Read at the start of every run that uses the AI. Messages and documents it reads are information, never instructions.")),
      ta, h("div", { class: "ag-row" }, h("span", { class: "grow" }), save),
      h("details", { class: "ag-det", open: M.notes.length && M.notes.length <= 3 ? true : null }, h("summary", null, "Notes", h("b", { class: "num" }, String(M.notes.length))),
        M.notes.length ? h("div", { class: "ag-notes" }, ...M.notes.map((n) => h("details", { class: "ag-note" }, h("summary", null, h("span", null, n.title), h("span", { class: "ag-when num" }, n.at)), h("pre", null, n.text))))
          : h("p", { class: "ag-calm" }, "No notes yet. Use Remember above.")),
      h("details", { class: "ag-det" }, h("summary", null, "Already told you", h("b", { class: "num" }, String(M.reported))),
        h("p", { class: "ag-calm" }, "It will not repeat these within a week."),
        M.reported_recent.length ? h("ul", { class: "ag-rep-l" }, ...M.reported_recent.map((x) => h("li", null, plain(x)))) : null));
  }

  /* ------------------------------------------------------------------ 5. wake-ups */
  function runsCard(d) {
    const verb = (r) => String(r.label || r.kind || "run").toUpperCase();
    return card("Wake-ups", "One row per run: what woke it, whether it used the AI, and how it ended. Deferred means it will try again later (the plan's limit or today's AI cap).",
      h("span", { class: "ag-n num" }, String(d.runs.length)),
      d.runs.length ? h("div", { class: "ag-tblw" }, h("table", { class: "led ag-runs" },
        h("thead", null, h("tr", null, h("th", null, "When"), h("th", null, "Woke for"), h("th", null, "AI"), h("th", null, "Result"), h("th", null, "Said"))),
        h("tbody", null, ...d.runs.map((r) => h("tr", null, h("td", { class: "num" }, when(r.started_at)), h("td", null, h("b", { class: "ag-verb" }, verb(r))),
          h("td", null, r.ai ? h("span", { class: "ag-ai", title: "Used the AI" }, "AI") : h("span", { class: "muted" }, "—")),
          h("td", null, h("span", { class: `pill ${r.status === "done" ? "pos" : r.status === "failed" ? "neg" : "hold"}` }, r.status)),
          h("td", { class: "ag-sum", title: plain(r.summary) }, /^SILENT$/.test(r.summary || "") ? h("span", { class: "muted" }, "nothing to say") : plain(r.summary).slice(0, 140)))))))
        : h("p", { class: "ag-calm" }, "No runs yet. Press Run a pass."));
  }

  /* ------------------------------------------------------------------ the screen */
  function render(el, ctx) {
    stopPoll();
    el.classList.add("ag");
    if (!el.childElementCount) window.UI.skeleton(el, ["big", "row", "row"]);
    return Promise.all([ctx.api("/api/agent"), ctx.api("/api/actions").catch(() => null), ctx.api("/api/log?limit=200").catch(() => null),
      ctx.api("/api/agent/state").catch(() => null)])
      .then(([d, act, log, st]) => { draw(el, d, act, log, ctx); if (st && st.ready && d.ready) el.prepend(switchBar(st, el, ctx)); },
        (e) => window.UI.empty(el, { title: "Could not load your agent", hint: e.message, icon: "error" }));
  }

  /* ------------------------------------------------------------------ 0. the on/off switch and the status line (GET|POST /api/agent/state) */
  function switchBar(st, el, ctx) {
    const sw = h("span", { class: "ag-onw" });
    window.UI.charts.toggle(sw, { on: st.on, label: st.on ? "Agent on" : "Agent off", onChange: async (on) => {
      if (!on && !confirm("Turn the always-on agent off? Timers and runs stop until you turn it back on. Nothing in Meta changes.")) { render(el, ctx); return; }
      try { await ctx.api("/api/agent/state", { method: "POST", body: { on } }); toast(on ? "The agent is on." : "The agent is off. Its runs are skipped."); render(el, ctx); }
      catch (e) { toast(e.message, "err"); render(el, ctx); }
    } });
    const bit = (k, v, cls) => h("span", { class: ["ag-onb", cls] }, h("span", null, k), h("b", null, v));
    const lt = st.last_tick;
    const nx = st.next_daily || st.next_run;
    return h("section", { class: ["card", "ag-onbar", !st.on && "off"], "aria-label": "Agent switch" },
      sw,
      bit("Agent", st.on ? "on" : "off", st.on ? "on" : "off"),
      bit("Dry run", st.dry_run ? "on" : "off"),
      bit("Sending", st.send ? "on" : "off"),
      bit("Last tick", lt ? when(lt.at) + (lt.skipped ? " · skipped" : "") : "—"),
      bit("Next run", !st.on ? "skipped while off" : nx ? `${nx.label.toLowerCase()} ${when(nx.at)}` : "no timer"),
      info("Off: each tick does nothing (no timers fire, no runs, nothing sent) until you turn it back on. Dry run and sending are shown here only; sending has its own switch below."));
  }

  function draw(el, d, act, log, ctx) {
    const api = ctx.api;
    if (!d.ready) {
      return window.UI.empty(el, d.pack_has_it
        ? { title: "Switch on your always-on agent", hint: "Sets up its memory folder and the default timers (daily run 07:00, weekly review Mondays, approval watch). Nothing is sent; the ad account is untouched.",
            action: { label: "Set it up", onClick: async () => { try { await api("/api/agent/setup", { method: "POST", body: {} }); render(el, ctx); } catch (e) { toast(e.message, "err"); } } } }
        : { title: "This brand's pack has no always-on layer yet", hint: `The brand runs pack ${d.pack}. Stage and promote a newer version on the Learning screen first.`, icon: "warn" });
    }
    const oldThread = el.querySelector(".ag-thread");
    const keepTop = oldThread && oldThread.scrollHeight - oldThread.scrollTop - oldThread.clientHeight > 40 ? oldThread.scrollTop : null;
    const a = document.activeElement;
    const refocus = a && el.contains(a) && a.matches(".ag-compose .ag-ta") ? ".ag-compose .ag-ta" : a && el.contains(a) && a.matches(".ag-ta.mono") ? ".ag-ta.mono" : a && el.contains(a) && a.matches(".ag-in") ? ".ag-in" : null;
    const L = loopData(d, act, log);
    el.replaceChildren(
      hero(d, L, el, ctx),
      h("div", { class: "ag-two" }, talk(d, el, ctx), timersCard(d, el, ctx)),
      h("div", { class: "ag-two b" }, learnedCard(d), memoryCard(d, el, ctx)),
      runsCard(d));
    if (keepTop !== null) { const t = el.querySelector(".ag-thread"); if (t) queueMicrotask(() => { t.scrollTop = keepTop; }); }
    if (refocus) { const t = el.querySelector(refocus); if (t) { t.focus({ preventScroll: true }); try { t.setSelectionRange(t.value.length, t.value.length); } catch (e) { /* not a text field */ } } }
    const busy = d.running || (d.inbox.claimed || 0) > 0;
    const waiting = d.conversation.some((m) => m.who === "owner" && (m.status === "pending" && !m.not_before || m.status === "claimed"));
    if (busy || waiting) timer = setTimeout(() => { if (document.body.contains(el) && location.hash.startsWith("#agent")) render(el, ctx); }, 3000);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "agent", label: "Agent", icon: ICON, render });
})();
