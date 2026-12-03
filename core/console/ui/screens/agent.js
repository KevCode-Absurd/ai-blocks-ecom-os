/* Agent: is the always-on agent working, and is the next move mine? (Linear direction, 28 Nov)
   Metric header (waiting on you, next wake, wake-ups today, AI today, learned; one status label: Working | Your move |
   Asleep; "Run a pass"), then cards the person can move or hide:
   1. The loop: PULL -> CHECK -> PROPOSE -> YOU -> ACT, the station it is at now lit, the way back (asleep until the next
      timer) under it, and the machine (timers, inbox, outbox, memory, AI today) on that return rail.
   2. Switches: the agent on or off, sending on or off, dry run, last tick and next run.
   3. Talk to it: ask (uses the AI, counted against the daily cap) or tell it something to remember. Drafts survive the
      3-second refresh.   4. Wakes next: timers; cancel one, or add a follow-up.
   5. Wake-ups by hour (stacked: scripts vs AI) and what woke it (donut).   6. Learned and Memory (standing instructions).
   7. Wake-ups: every run, what woke it, whether it used the AI.
   8. On its own: awake share (or a warning that it stopped), the digest queue with useful / not useful, its suggestions,
      follow-ups and open tasks. Writes /api/agent/feedback and /api/agent/digest.
   Reads GET /api/agent, /api/agent/state, /api/actions, /api/log. Writes (all behind a click): /api/agent/run, /say, /cancel,
   /timer, /memory, /send, /setup, /state. Nothing reaches the ad account here. Styles: agent.css (ag-). */
(() => {
  "use strict";
  const { h, toast, hover, tip, fmt } = window.UI;
  const K = window.K;
  const info = (t) => K.help(t);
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
  /** a kit card: id and span for the person's layout, the title's (i), an optional sub and tools */
  const card = ({ id, span = 6, sub, tools, hero }, title, tipText, ...kids) => K.card({ id, span, hero, title, help: tipText, sub, tools, cls: "ag-sec",
    body: (b) => b.append(...kids.filter(Boolean)) });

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

  function stateWord(d, L) {
    const busy = d.running || (d.inbox.claimed || 0) > 0;
    return { busy, word: busy ? "Working" : L.waiting.length ? "Your move" : "Asleep" };
  }
  function runPass(el, ctx, btn) {
    if (btn) btn.disabled = true;
    ctx.api("/api/agent/run", { method: "POST", body: {} }).then(() => { toast("Running a pass."); render(el, ctx); },
      (e) => { toast(e.message, "err"); if (btn) btn.disabled = false; });
  }

  function header(d, L, el, ctx) {
    const { busy, word } = stateWord(d, L);
    const nextT = d.timers[0];
    const day = (iso) => String(iso || "").slice(0, 10);
    const today = day(d.now) || new Date().toISOString().slice(0, 10);
    const runsToday = d.runs.filter((r) => day(r.started_at) === today);
    const good = d.learned.filter((x) => x.good === true).length, bad = d.learned.filter((x) => x.good === false).length;
    return K.takeaway({
      verdict: busy ? "good" : L.waiting.length ? "attention" : "neutral",
      status: word,
      say: busy ? `On it: ${d.runs[0] ? d.runs[0].label.toLowerCase() : "a job"}. This screen refreshes itself.`
        : [L.waiting.length ? `${L.waiting.length} change${L.waiting.length > 1 ? "s" : ""} wait for your yes${L.stake > 0 ? `, ${fmt.inr(L.stake)}/mo at stake` : ""}.` : "Nothing needs you.",
          L.held && !d.send ? `${L.held} repl${L.held > 1 ? "ies" : "y"} held while sending is off.` : null,
          nextT ? `Next wake: ${nextT.label.toLowerCase()}, ${inMins(nextT.due_at)}.` : null].filter(Boolean).join(" "),
      notes: L.blocked ? [`${L.blocked} proposal${L.blocked > 1 ? "s" : ""} stopped by a rule`] : [],
      numbers: [
        { id: "ag-wait", label: "Waiting on you", value: String(L.waiting.length), sub: L.stake > 0 ? `${fmt.inr(L.stake)}/mo` : L.held ? `${L.held} replies held` : "nothing waiting",
          help: "Changes that wait for your yes, and the gross profit a month they move. Nothing changes in the ad account without it." },
        { id: "ag-next", label: "Next wake", value: nextT ? inMins(nextT.due_at).replace(/^in /, "") : "—", sub: nextT ? nextT.label : "no timer",
          help: "The next timer. A timer only drops an event in the inbox; the worker picks it up on its next tick." },
        { id: "ag-runs", label: "Wake-ups today", value: String(runsToday.length), sub: `${runsToday.filter((r) => r.ai).length} used AI`,
          help: "Runs started today: timers, your messages and approval watches. Most use scripts only." },
        { id: "ag-ai", label: "AI today", value: `${d.ai_today}/${d.max_ai}`, sub: "daily cap",
          help: "Questions use the AI on your Claude plan, read-only. Timers run scripts only. Today's count against the daily cap." },
        { id: "ag-learn", label: "Learned", value: String(d.learned.length), sub: good || bad ? `${good} right · ${bad} wrong` : `${d.memory.notes.length} notes`,
          help: "Notes, past calls scored against what happened, your rejections drafted as rule changes, and settings your history produced." },
      ],
      action: { label: busy ? "Working…" : "Run a pass", onClick: (e) => { if (!busy) runPass(el, ctx, e && e.currentTarget); } },
    });
  }

  function loopCard(d, L) {
    return card({ id: "loop", span: 8, hero: true, sub: `pack ${d.pack || "—"}` }, "The loop",
      "Where the agent is right now. Pull: new days from Meta and the store. Check: the hard rules. Propose: ideas with their money. You: your yes. Act: dry run records it, live sends it to Meta. Underneath: the way back, asleep until the next timer. Hover a station for more.",
      loop(d, L));
  }

  function switchesCard(d, L, st, el, ctx) {
    const api = ctx.api;
    const rows = [];
    const row = (k, v, tipText) => { const dt = h("dt", null, k); if (tipText) K.tip(dt, tipText); rows.push(dt, h("dd", null, v)); };
    if (st && st.ready) {
      const sw = h("span", { class: "ag-onw" });
      window.UI.charts.toggle(sw, { on: st.on, label: st.on ? "On" : "Off", onChange: async (on) => {
        if (!on && !confirm("Turn the always-on agent off? Timers and runs stop until you turn it back on. Nothing in Meta changes.")) { render(el, ctx); return; }
        try { await api("/api/agent/state", { method: "POST", body: { on } }); toast(on ? "The agent is on." : "The agent is off. Its runs are skipped."); render(el, ctx); }
        catch (e) { toast(e.message, "err"); render(el, ctx); }
      } });
      row("Agent", sw, "Off: each tick does nothing (no timers fire, no runs, nothing sent) until you turn it back on.");
    }
    const sendSw = h("span", { class: "ag-send" });
    window.UI.charts.toggle(sendSw, { on: d.send, label: d.send ? "On" : "Off", onChange: async (on) => {
      if (on && !confirm("Send the agent's messages to your channel in approvals.yaml? Only you receive them.")) { render(el, ctx); return; }
      try { await api("/api/agent/send", { method: "POST", body: { on } }); toast(on ? "Sending is on." : "Sending is off."); render(el, ctx); } catch (e) { toast(e.message, "err"); }
    } });
    row("Sending", sendSw, "Off: its messages stay in the outbox and the thread. On: they go only to your channel in approvals.yaml, never to anyone else.");
    row("Dry run", h("span", { class: "ag-st" }, h("i", { class: ["ag-sd", L.dry ? "off" : "on"], "aria-hidden": "true" }), L.dry ? "On · nothing to Meta" : "Off · live"),
      L.dry ? "Approved changes are recorded, nothing is sent to Meta." : "Approved changes go to Meta within their limits.");
    if (st && st.ready) {
      const lt = st.last_tick, nx = st.next_daily || st.next_run;
      row("Last tick", lt ? when(lt.at) + (lt.skipped ? " · skipped" : "") : "—");
      row("Next run", !st.on ? "skipped while off" : nx ? `${nx.label} ${when(nx.at)}` : "no timer");
    }
    return card({ id: "switches", span: 4, sub: st && st.ready ? (st.on ? "agent on" : "agent off") : null }, "Switches",
      "The owner's controls. Dry run is set in tuning.yaml and only shown here; sending and the agent switch apply at once.",
      h("dl", { class: "kv ag-kv2" }, rows));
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
    return card({ id: "talk", span: 8, sub: `${d.conversation.length} messages` }, "Talk to it", "Answers come from your warehouse, brand brain, playbook cards and its notes. Ask uses the AI on your Claude plan, read-only; Remember saves a note and uses no AI. It cannot change the ad account from here.",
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
    return card({ id: "timers", span: 4, sub: `${d.timers.length}` }, "Wakes next", "Timers drop an event in the inbox at their time. If this computer was off, a missed run catches up once when it is under 12 hours late; after 6+ hours away it also runs a missed daily run on waking and sends one "while you were away" message. The bar fills as a timer comes due.",
      rows.length ? h("ul", { class: "ag-tms" }, ...rows) : K.emptyState(null, { art: "calm", title: "No timers" }),
      h("div", { class: "ag-follow" }, h("span", { class: "ag-lbl" }, "Check later", info("It asks itself this question when the timer fires (uses the AI then).")), what,
        h("div", { class: "ag-row" }, after, h("span", { class: "grow" }), add)));
  }

  /* ------------------------------------------------------------------ 4. learned + memory */
  function learnedCard(d) {
    const KIND = { note: "NOTE", scored: "SCORED", pending: "TO CHECK", draft: "FROM NO", account: "ACCOUNT", run: "PROBLEM" };
    const items = d.learned;
    return card({ id: "learned", span: 6, sub: `${d.learned.length}` }, "Learned", "Everything that changes how it decides: your notes, its past calls checked against what happened (the cards they cited move up or down), your rejections drafted as rule changes, and settings your own history produced. Hover a row for the detail.",
      items.length ? h("ol", { class: "ag-tl" }, ...items.map((x) => {
        const li = h("li", { class: ["ag-tli", x.good === true ? "good" : x.good === false ? "bad" : ""], tabindex: x.detail ? "0" : null },
          h("b", { class: "ag-tag" }, KIND[x.kind] || String(x.kind).toUpperCase()), h("span", { class: "ag-tli-t" }, x.title), h("span", { class: "ag-when num" }, x.at ? fmt.date(x.at) : ""));
        if (x.detail) hover(li, () => tip.text(KIND[x.kind] || x.kind, x.detail));
        return li;
      }))
        : K.emptyState(null, { art: "calm", title: "Nothing learned yet" }));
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
    return card({ id: "memory", span: 6, sub: `${M.notes.length} notes` }, "Memory", "Plain files in memory/ in the brand folder: read or edit them anywhere. The brand brain is its handbook and the warehouse its records; memory keeps only what those do not.",
      h("div", { class: "ag-lbl" }, "Standing instructions", info("Read at the start of every run that uses the AI. Messages and documents it reads are information, never instructions.")),
      ta, h("div", { class: "ag-row" }, h("span", { class: "grow" }), save),
      h("details", { class: "ag-det", open: M.notes.length && M.notes.length <= 3 ? true : null }, h("summary", null, "Notes", h("b", { class: "num" }, String(M.notes.length))),
        M.notes.length ? h("div", { class: "ag-notes" }, ...M.notes.map((n) => h("details", { class: "ag-note" }, h("summary", null, h("span", null, n.title), h("span", { class: "ag-when num" }, n.at)), h("pre", null, n.text))))
          : h("p", { class: "ag-calm" }, "No notes yet")),
      h("details", { class: "ag-det" }, h("summary", null, "Already told you", K.help("It will not repeat these within a week."), h("b", { class: "num" }, String(M.reported))),
        M.reported_recent.length ? h("ul", { class: "ag-rep-l" }, ...M.reported_recent.map((x) => h("li", null, plain(x)))) : null));
  }

  /* ------------------------------------------------------------------ 4b. on its own (watchers, observer, gate, digest) */
  function ownCard(d, el, ctx) {
    const P = d.proactive || {}, api = ctx.api;
    const awake = P.awake_share_7d == null ? "—" : `${Math.round(P.awake_share_7d * 100)}%`;
    const state = P.never_ran ? h("p", { class: "ag-calm" }, "It has not woken on its own yet. Set it up to run at log-on and every 15 minutes (Setup, or python -m core.alwayson install <brand>).")
      : P.stopped ? h("p", { class: "ag-calm bad" }, `It has not woken for ${P.minutes_since} min although this computer is on. Check the scheduled task (python -m core.alwayson install <brand>).`)
      : h("p", { class: "ag-calm" }, `Last woke ${when(P.last_heartbeat)}; awake ${awake} of the last 7 days.`);
    const rate = (kind) => h("span", { class: "ag-row" },
      h("button", { class: "btn line sm", type: "button", onclick: async () => { try { await api("/api/agent/feedback", { method: "POST", body: { kind, useful: true } }); toast("Noted: more like this."); render(el, ctx); } catch (e) { toast(e.message, "err"); } } }, "Useful"),
      h("button", { class: "btn line sm", type: "button", onclick: async () => { try { await api("/api/agent/feedback", { method: "POST", body: { kind, useful: false } }); toast("Noted: fewer pings like this."); render(el, ctx); } catch (e) { toast(e.message, "err"); } } }, "Not useful"));
    const dig = (P.digest || []);
    const sendNow = h("button", { class: "btn line sm", type: "button", onclick: async () => { try { const r = await api("/api/agent/digest", { method: "POST", body: {} }); toast(`Digest: ${r.items} item(s) queued.`); render(el, ctx); } catch (e) { toast(e.message, "err"); } } }, "Send digest now");
    return card({ id: "own", span: 12, sub: `${dig.length} waiting` }, "On its own",
      "What it does without being asked: code watchers check the numbers every 15 minutes; on something big, and twice a day, it takes a read-only look and builds on its open tasks; a ping reaches you only when the money at stake beats the cost of interrupting, the rest waits for the evening digest. Tell it which findings were useful and it learns how often to ping. It suggests; it never changes anything without your yes.",
      state,
      h("details", { class: "ag-det", open: dig.length ? true : null }, h("summary", null, "Waiting for the digest", h("b", { class: "num" }, String(dig.length))),
        dig.length ? h("ul", { class: "ag-rep-l" }, ...dig.map((x) => h("li", null, h("b", { class: "ag-tag" }, String(x.kind).toUpperCase()), " ", plain(x.text).slice(0, 220), " ", rate(x.kind)))) : h("p", { class: "ag-calm" }, "Nothing waiting"),
        h("div", { class: "ag-row" }, h("span", { class: "grow" }), dig.length ? sendNow : null)),
      h("details", { class: "ag-det" }, h("summary", null, "Its suggestions", h("b", { class: "num" }, String((P.proposals || []).length))),
        (P.proposals || []).length ? h("ul", { class: "ag-rep-l" }, ...P.proposals.map((x) => h("li", null, h("b", null, plain(x.action)), x.entity ? ` (${plain(x.entity)})` : "", ` — ${plain(x.why)}`, x.how_to_check ? h("span", { class: "muted" }, ` Check: ${plain(x.how_to_check)}`) : "")))
          : h("p", { class: "ag-calm" }, "No suggestions yet")),
      h("details", { class: "ag-det" }, h("summary", null, "Following up", h("b", { class: "num" }, String((P.followups || []).length))),
        (P.followups || []).length ? h("ul", { class: "ag-rep-l" }, ...P.followups.map((x) => h("li", null, h("span", { class: "num" }, when(x.due_at)), " ", plain(x.note)))) : h("p", { class: "ag-calm" }, "Nothing to follow up")),
      h("details", { class: "ag-det" }, h("summary", null, "Open tasks (memory/progress)"), P.tasks ? h("pre", null, P.tasks) : h("p", { class: "ag-calm" }, "No open tasks")),
      Object.keys(P.usefulness || {}).length ? h("details", { class: "ag-det" }, h("summary", null, "How useful you found each kind"),
        h("ul", { class: "ag-rep-l" }, ...Object.entries(P.usefulness).map(([k, v]) => h("li", null, `${k}: ${Math.round(v * 100)}% likely useful`)))) : null);
  }

  /* ------------------------------------------------------------------ 5. wake-ups */
  function runsCard(d) {
    const verb = (r) => String(r.label || r.kind || "run").toUpperCase();
    return card({ id: "runs", span: 12, sub: `${d.runs.length}` }, "Wake-ups", "One row per run: what woke it, whether it used the AI, and how it ended. Deferred means it will try again later (the plan's limit or today's AI cap). Hover a summary for all of it.",
      d.runs.length ? h("div", { class: "ag-tblw" }, h("table", { class: "led ag-runs" },
        h("thead", null, h("tr", null, h("th", null, "When"), h("th", null, "Woke for"), h("th", null, "AI"), h("th", null, "Result"), h("th", null, "Said"))),
        h("tbody", null, ...d.runs.map((r) => h("tr", null, h("td", { class: "num" }, when(r.started_at)), h("td", null, h("b", { class: "ag-verb" }, verb(r))),
          h("td", null, r.ai ? h("span", { class: "ag-ai", title: "Used the AI" }, "AI") : h("span", { class: "muted" }, "—")),
          h("td", null, h("span", { class: "ag-st" }, h("i", { class: ["ag-sd", r.status === "done" ? "on" : r.status === "failed" ? "bad" : "off"], "aria-hidden": "true" }), r.status)),
          h("td", { class: "ag-sum", title: plain(r.summary) }, /^SILENT$/.test(r.summary || "") ? h("span", { class: "muted" }, "nothing to say") : plain(r.summary).slice(0, 140)))))))
        : K.emptyState(null, { art: "calm", title: "No runs yet" }));
  }

  /* ------------------------------------------------------------------ 5b. wake-ups as charts */
  function wakeChartCard(d) {
    const box = h("div");
    const c = card({ id: "wakechart", span: 8, sub: d.runs.length ? `${d.runs.length} runs` : null }, "Wake-ups by hour",
      "Every run in the recent list, by the hour it started: scripts only (grey) or with the AI (ink). Hover a column for the split.", box);
    const T = d.runs.map((r) => new Date(r.started_at)).filter((x) => !isNaN(x));
    if (!T.length) { K.emptyState(box, { art: "chart", title: "No runs yet" }); return c; }
    const hr = (x) => { const y = new Date(x); y.setMinutes(0, 0, 0); return y.getTime(); };
    const lo = Math.min(...T.map(hr)), hi = Math.max(...T.map(hr));
    const n = Math.min(72, Math.round((hi - lo) / 36e5) + 1), start = hi - (n - 1) * 36e5;
    const rows = Array.from({ length: n }, (_, i) => { const t = new Date(start + i * 36e5); return { label: when(t.toISOString()), short: String(t.getHours()).padStart(2, "0") + ":00", parts: { script: 0, ai: 0 } }; });
    for (const r of d.runs) { const t = new Date(r.started_at); if (isNaN(t)) continue; const k = Math.round((hr(t) - start) / 36e5); if (rows[k]) rows[k].parts[r.ai ? "ai" : "script"] += 1; }
    const keys = [{ key: "script", name: "Scripts" }];
    if (rows.some((r) => r.parts.ai)) keys.push({ key: "ai", name: "With AI" });
    K.charts.stacked(box, rows, { keys, colors: ["var(--s4)", "var(--c1)"], fmt: (v) => fmt.num(v), height: 180, label: "Wake-ups by hour", labelCol: "Hour" });
    return c;
  }
  function wokeCard(d) {
    const box = h("div");
    const c = card({ id: "woke", span: 4 }, "What woke it", "The recent runs by what started them: a timer (daily run, weekly review, approval watch, email replies) or your message. The centre is the share that finished.", box);
    if (!d.runs.length) { K.emptyState(box, { art: "chart", title: "No runs yet" }); return c; }
    const by = new Map();
    for (const r of d.runs) { const k = r.label || r.kind || "run"; by.set(k, (by.get(k) || 0) + 1); }
    const done = d.runs.filter((r) => r.status === "done").length;
    K.charts.donut(box, [...by.entries()].map(([name, value]) => ({ name, value })), { center: Math.round((done / d.runs.length) * 100) + "%", sub: "done", fmt: (v) => fmt.num(v), size: 116, label: "Runs by what woke the agent" });
    return c;
  }

  /* ------------------------------------------------------------------ the screen */
  function render(el, ctx) {
    stopPoll();
    el.classList.add("ag");
    if (!el.childElementCount) K.skeleton(el, "dashboard");
    return Promise.all([ctx.api("/api/agent"), ctx.api("/api/actions").catch(() => null), ctx.api("/api/log?limit=200").catch(() => null),
      ctx.api("/api/agent/state").catch(() => null)])
      .then(([d, act, log, st]) => draw(el, d, act, log, st, ctx),
        () => K.emptyState(el, { art: "plug", title: "Could not load your agent", action: { label: "Try again", onClick: () => render(el, ctx) } }));
  }

  function draw(el, d, act, log, st, ctx) {
    const api = ctx.api;
    if (!d.ready) {
      el.replaceChildren();
      return K.emptyState(el, d.pack_has_it
        ? { art: "plug", title: "Switch on your always-on agent",
            action: { label: "Set it up", onClick: async () => { try { await api("/api/agent/setup", { method: "POST", body: {} }); render(el, ctx); } catch (e) { toast(e.message, "err"); } } } }
        : { art: "box", title: `Pack ${d.pack} has no always-on layer`, action: { label: "Open Learning", href: "#learn" } });
    }
    const oldThread = el.querySelector(".ag-thread");
    const keepTop = oldThread && oldThread.scrollHeight - oldThread.scrollTop - oldThread.clientHeight > 40 ? oldThread.scrollTop : null;
    const a = document.activeElement;
    const refocus = a && el.contains(a) && a.matches(".ag-compose .ag-ta") ? ".ag-compose .ag-ta" : a && el.contains(a) && a.matches(".ag-ta.mono") ? ".ag-ta.mono" : a && el.contains(a) && a.matches(".ag-in") ? ".ag-in" : null;
    const L = loopData(d, act, log);
    const again = !!el.querySelector(".k-take");
    const take = header(d, L, el, ctx);
    const cards = [loopCard(d, L), switchesCard(d, L, st, el, ctx), talk(d, el, ctx), timersCard(d, el, ctx),
      ownCard(d, el, ctx), wakeChartCard(d), wokeCard(d), learnedCard(d), memoryCard(d, el, ctx), runsCard(d)];
    if (again) [take, ...cards].forEach((c) => c.classList.add("k-still"));   // the 3-second refresh does not re-animate
    el.replaceChildren(take);
    K.layout(el, "agent", cards);
    if (keepTop !== null) { const t = el.querySelector(".ag-thread"); if (t) queueMicrotask(() => { t.scrollTop = keepTop; }); }
    if (refocus) { const t = el.querySelector(refocus); if (t) { t.focus({ preventScroll: true }); try { t.setSelectionRange(t.value.length, t.value.length); } catch (e) { /* not a text field */ } } }
    const busy = d.running || (d.inbox.claimed || 0) > 0;
    const waiting = d.conversation.some((m) => m.who === "owner" && (m.status === "pending" && !m.not_before || m.status === "claimed"));
    if (busy || waiting) timer = setTimeout(() => { if (document.body.contains(el) && location.hash.startsWith("#agent")) render(el, ctx); }, 3000);
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "agent", label: "Agent", icon: ICON, render,
    about: "The always-on agent: where it is in its loop, what wakes it next, what it has learned, and a thread to ask it questions or tell it facts to keep. It never changes the ad account from here." });
})();
