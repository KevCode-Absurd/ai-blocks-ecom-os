/* Media Buyer Copilot (#chat) + Global Slide-Over Copilot Dock (Ctrl+J / window.CopilotDock).
   Connected to Claude, Meta MCP, warehouse, live today numbers, 13 Playbooks, and the Scheduled Actions daemon.
   Reads:  GET  /api/desk/copilot/state, /api/desk/copilot/schedules
   Writes: POST /api/desk/copilot/send, /thread, /execute, /schedule/action, /api/desk/launch/transcribe
   Styles: screens/chat.css (prefix cp-). */
(() => {
  "use strict";
  const UI = window.UI;
  const K = window.K;
  if (!UI) return;
  const { h, fmt } = UI;

  const toast = (msg, kind) => (K && K.toast ? K.toast(msg, kind) : UI.toast(msg, kind));
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  const SPARK_CHAT_ICON =
    '<svg viewBox="0 0 24 24" aria-hidden="true">' +
    '<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>' +
    '<path d="M12 7.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>' +
    "</svg>";

  const SPARK_ICON =
    '<svg viewBox="0 0 24 24" aria-hidden="true">' +
    '<path d="M12 3l1.7 4.6L18.3 9.3l-4.6 1.7L12 15.6l-1.7-4.6-4.6-1.7 4.6-1.7z"/>' +
    '<path d="M19 15l.9 2.2 2.1.8-2.1.8L19 21l-.9-2.2-2.1-.8 2.1-.8z"/>' +
    "</svg>";

  const MIC_ICON =
    '<svg viewBox="0 0 24 24" aria-hidden="true">' +
    '<rect x="9" y="3" width="6" height="11" rx="3"/>' +
    '<path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6"/>' +
    "</svg>";

  const SEND_ICON =
    '<svg viewBox="0 0 24 24" aria-hidden="true">' +
    '<path d="M12 19V5M6 11l6-6 6 6"/>' +
    "</svg>";

  const MENU_ICON =
    '<svg viewBox="0 0 24 24" aria-hidden="true">' +
    '<path d="M4 7h16M4 12h16M4 17h12"/>' +
    "</svg>";

  const ABOUT =
    "Ask anything about your ad account, audit live performance, or schedule Meta actions like pausing campaigns at midnight. Press Ctrl+J on any screen to open Atlas AI as a slide-over dock.";

  const DEFAULT_STARTERS = [
    "Turn off all BFCM campaigns at midnight tonight",
    "What should I pause, scale, or fix next?",
    "Audit today's live spend, ROAS & store revenue",
    "Build a new launch draft for our highest-ROAS category",
    "Show my top winners vs worst bleeders this week",
    "Review my active schedules & recent agent actions",
  ];

  const SCREEN_LABELS = {
    "brand-overview": "Overall Brand",
    brandbrain: "Brand Brain",
    coherence: "Coherence",
    "experiment-log": "Experiment Log",
    founder: "Founder",
    mix: "Channels mix",
    chat: "Atlas AI",
    today: "Meta Overview",
    manager: "Ads Manager",
    actions: "Actions",
    analysis: "Analysis",
    plan: "Plan next",
    launch: "Launch",
    playbooks: "Playbooks",
    "google-overview": "Google Overview",
    "google-keywords": "Keywords & Negatives",
    "google-audit": "Feed & Bidding",
    "creative-static": "Static Studio",
    "creative-video": "Video Studio",
    "creative-influencers": "Influencers",
    "creative-google": "Google Ad Copy",
    "seo-geo": "AEO / GEO",
    "seo-audit": "SEO Audit",
    "seo-content": "SEO Content",
    "lp-builder": "LP Builder",
    "lp-cro": "CRO Studio",
    "lp-speed": "Speed Lab",
    profit: "Profit",
    budget: "Budget",
    pacing: "Pacing",
    stock: "Stock",
    experiments: "Experiments",
    signals: "Signals",
    lift: "Lift",
    simulator: "Simulator",
    lessons: "Lessons",
    valuerules: "Value Rules",
    ads: "Ads",
    agent: "Agent",
    approvals: "Approvals",
    goals: "Goals",
    data: "Data",
    sources: "Sources",
    inputs: "Input costs",
    shipping: "Shipping",
    costs: "Costs",
    capi: "Profit to Meta",
    memory: "Memory",
    learn: "Learning",
    rules: "Rules",
    log: "Log",
    traces: "Traces",
    people: "People",
    setup: "Setup",
    settings: "Settings",
    insights: "Insights",
  };

  const SCREEN_HASH_PATTERN = Object.keys(SCREEN_LABELS)
    .sort((a, b) => b.length - a.length)
    .map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
    .join("|");

  const SCREEN_INLINE_RE = new RegExp(
    "(\\[[^\\]]+\\]\\((?:https?:\\/\\/[^\\s)]+|#[a-z0-9/_-]+)\\)|\\*\\*[^*\\n]+\\*\\*|`[^`\\n]+`|\\*[^*\\n]+\\*|https?:\\/\\/[^\\s<>()]+[^\\s<>().,;:!?'\\\"]|(?:^|\\s)(#(?:" +
      SCREEN_HASH_PATTERN +
      "))\\b)",
    "gi"
  );

  const QUICK_CONTEXT_PILLS = [
    {
      id: "brand-overview",
      hash: "#brand-overview",
      label: "Overall Brand",
      prompt: "Summarize our Overall Brand Hub (#brand-overview): store revenue, total ad spend, blended MER/POAS, and Google vs Meta readiness.",
    },
    {
      id: "google-overview",
      hash: "#google-overview",
      label: "Google Overview",
      prompt: "Check our Google Ads connection status, GA4 Search bridge, and next steps in #google-overview.",
    },
    {
      id: "google-keywords",
      hash: "#google-overview",
      label: "Keywords & Negatives",
      prompt: "Review our Google search terms, 4-tier keyword blueprint, and negative keywords in #google-keywords.",
    },
    {
      id: "google-audit",
      hash: "#google-overview",
      label: "Feed & Bidding",
      prompt: "Audit our Merchant feed titles, RSA headlines, 5-gate readiness, and margin-backed tROAS guardrails in #google-audit.",
    },
    {
      id: "creative-google",
      hash: "#creative-static",
      label: "Google Ad Copy",
      prompt: "Review our Google Ad Copy packs and RSA/PMax creative velocity in #creative-google.",
    },
    {
      id: "today",
      hash: "#today",
      label: "Meta Overview",
      prompt: "Audit today's live Meta spend, ROAS, and top active vs bleeding campaigns in #today.",
    },
    {
      id: "coherence",
      hash: "#today",
      label: "Meta Setup Check",
      prompt: "Run a technical setup sweep for broken links, stock issues, and missing promo end dates.",
    },
    {
      id: "experiment-log",
      hash: "#creative-static",
      label: "Creative Concepts",
      prompt: "Show our weekly creative read with 72h protection and concept spend share.",
    },
  ];

  /* Playbook cards the reply cited (msg.cards from POST /api/desk/copilot/send). Read-only chips: the id and
     title, with the card's main point on hover. */
  function buildCitedCards(msg) {
    const cards = Array.isArray(msg && msg.cards) ? msg.cards.filter((c) => c && c.id) : [];
    if (!cards.length) return null;
    return h("div", {
      class: "cp-cards-used",
      role: "group",
      "aria-label": "Playbook cards used in this answer",
      style: { display: "flex", flexWrap: "wrap", alignItems: "center", gap: "6px", marginTop: "8px" },
    },
      h("span", { class: "muted", style: { fontSize: "12px" } }, cards.length === 1 ? "Playbook card used:" : "Playbook cards used:"),
      ...cards.map((c) => h("span", {
        class: "pill line cp-card-chip",
        title: [c.title, c.claim].filter(Boolean).join(": ") || c.id,
        dataset: { card: c.id },
      },
        h("b", { class: "num", style: { fontWeight: "600" } }, c.id),
        c.title && c.title !== c.id ? h("span", { style: { marginLeft: "6px" } }, String(c.title).length > 48 ? `${String(c.title).slice(0, 47)}...` : c.title) : null)));
  }

  function screenLabel(rawId) {
    const clean = String(rawId || "").trim().replace(/^#/, "").split("/")[0].toLowerCase();
    if (!clean) return "Today";
    return SCREEN_LABELS[clean] || clean;
  }

  /* ------------------------------------------------------------------ Shared state */
  const S = {
    loaded: false,
    loading: false,
    sending: false,
    sendingAt: 0,
    threads: [],
    activeThread: null,
    schedules: [],
    daemon: null,
    mode: "read",
    dryRun: true,
    model: null,
    starterPrompts: DEFAULT_STARTERS,
    draftText: "",
    actionState: {}, // key -> { runAt, immediate, busy, dismissed, error }
    batchBusy: {},   // msgId -> bool
    schedBusy: {},   // jobId -> bool
    historyOpen: false,
    mobileSideOpen: false,
    dockOpen: false,
    dockSchedOpen: false,
    voice: { recording: false, transcribing: false, recSec: 0 },
  };

  // Active DOM mounts (full page #chat + slide-over dock)
  const M = {
    pageEl: null,
    pageShell: null,
    pageSide: null,
    pageMobBar: null,
    pageStream: null,
    pageComp: null,
    pageTextarea: null,
    dockScrim: null,
    dockEl: null,
    dockHead: null,
    dockSubbar: null,
    dockSched: null,
    dockStream: null,
    dockComp: null,
    dockTextarea: null,
    prevFocus: null,
    fab: null,
  };

  let _pollTimer = 0;
  let _thinkTimer = 0;
  let _rec = null;
  let _recStream = null;
  let _recChunks = [];
  let _recTick = 0;

  /* ------------------------------------------------------------------ Formatters & helpers */
  function shortModelLabel(id) {
    const s = String(id || "").trim();
    if (!s) return "Claude";
    const clean = s.replace(/^models\//i, "").replace(/-latest$/i, "");
    const toks = clean.split("-").filter(Boolean);
    const out = [];
    for (let i = 0; i < toks.length; i++) {
      const cur = toks[i];
      const nxt = toks[i + 1];
      if (/^\d+$/.test(cur) && /^\d+$/.test(nxt) && cur.length <= 2 && nxt.length <= 2) {
        out.push(`${cur}.${nxt}`);
        i++;
      } else if (/^gpt$/i.test(cur)) {
        out.push("GPT");
      } else {
        out.push(cur.replace(/^[a-z]/, (c) => c.toUpperCase()));
      }
    }
    return out.join(" ");
  }

  function connLabel(conn) {
    if (!conn) return "";
    if (conn === "plan") return "your plan";
    if (conn === "api") return "API key";
    return String(conn);
  }

  function formatModelMeta(m, seconds) {
    const parts = [];
    const name = shortModelLabel(m && (m.model || m));
    if (name) parts.push(name);
    const conn = m && m.connection ? connLabel(m.connection) : "";
    if (conn) parts.push(conn);
    if (seconds != null && Number.isFinite(+seconds) && +seconds > 0) {
      parts.push(`${(+seconds).toFixed(1)}s`);
    }
    return parts.join(" · ");
  }

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function toDatetimeLocal(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (isNaN(d)) {
      const m = String(iso).match(/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})/);
      return m ? m[1] : "";
    }
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  function toIsoLocal(dtLocal) {
    if (!dtLocal) return null;
    const s = String(dtLocal).trim();
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(s)) return s + ":00";
    return s;
  }

  function defaultMidnightLocal() {
    const d = new Date();
    d.setDate(d.getDate() + 1);
    d.setHours(0, 0, 0, 0);
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T00:00`;
  }

  function dayZero(d) {
    return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  }

  function formatLocalSchedule(iso) {
    if (!iso) return "Now";
    const d = new Date(iso);
    if (isNaN(d)) return String(iso);
    const hhmm = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
    const diffDays = Math.round((dayZero(d) - dayZero(new Date())) / 864e5);
    if (diffDays === 0) return `Today ${hhmm}`;
    if (diffDays === 1) return hhmm === "00:00" ? "Tonight 00:00" : `Tmrw ${hhmm}`;
    if (diffDays === -1) return `Yday ${hhmm}`;
    return `${d.getDate()} ${MON[d.getMonth()]} ${hhmm}`;
  }

  function formatCountdown(iso) {
    if (!iso) return "";
    const ms = new Date(iso).getTime() - Date.now();
    if (!Number.isFinite(ms)) return "";
    const mins = Math.round(ms / 6e4);
    if (mins < -2) {
      const a = -mins;
      if (a < 60) return `overdue ${a} min`;
      if (a < 1440) return `overdue ${Math.floor(a / 60)}h ${a % 60 ? (a % 60) + "m" : ""}`.trim();
      return `overdue ${Math.round(a / 1440)}d`;
    }
    if (mins <= 0) return "due now";
    if (mins < 60) return `in ${mins} min`;
    if (mins < 1440) {
      const hrs = Math.floor(mins / 60);
      const rem = mins % 60;
      return rem ? `in ${hrs}h ${rem}m` : `in ${hrs}h`;
    }
    const days = Math.floor(mins / 1440);
    const hrs = Math.round((mins % 1440) / 60);
    return hrs ? `in ${days}d ${hrs}h` : `in ${days}d`;
  }

  function formatRelativeShort(iso) {
    if (!iso) return "";
    const ms = Date.now() - new Date(iso).getTime();
    if (!Number.isFinite(ms) || ms < 0) return "just now";
    const mins = Math.floor(ms / 6e4);
    if (mins < 1) return "just now";
    if (mins < 60) return `${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h ago`;
    const d = new Date(iso);
    return `${d.getDate()} ${MON[d.getMonth()]}`;
  }

  function currentScreenId() {
    return (location.hash.slice(1).split("/")[0] || "today").toLowerCase();
  }

  function currentRangeSummary() {
    if (UI.getRange) {
      const r = UI.getRange();
      if (r) return { preset: r.preset, from: r.from, to: r.to, label: r.label };
    }
    return null;
  }

  function armedSchedules() {
    return (S.schedules || []).filter((j) => j && (j.status === "scheduled" || j.status === "running"));
  }

  function historySchedules() {
    return (S.schedules || []).filter((j) => j && j.status !== "scheduled" && j.status !== "running");
  }

  function isLiveMode() {
    return S.mode !== "read" && S.dryRun === false;
  }

  async function copyText(txt) {
    const str = String(txt || "");
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(str);
        toast("Copied to clipboard", "ok");
        return;
      }
    } catch (e) { /* fallback */ }
    const ta = h("textarea", { style: { position: "fixed", opacity: "0", top: "0", left: "0" } }, str);
    document.body.append(ta);
    ta.select();
    try { document.execCommand("copy"); toast("Copied to clipboard", "ok"); }
    catch (e) { toast("Copy failed — select text manually", "warn"); }
    ta.remove();
  }

  /* ------------------------------------------------------------------ Crisp Markdown Renderer */
  function renderMarkdown(text) {
    const out = h("div", { class: "cp-md" });
    const lines = String(text || "").split(/\r?\n/);
    let list = null;
    let olist = null;
    let sub = null;
    let table = null;
    let para = [];
    let inFence = false;
    let fenceLang = "";
    let fenceLines = [];

    const makeLink = (label, href, title) => {
      const s = String(href || "").trim();
      if (/^https?:\/\//i.test(s)) {
        return h("a", { href: s, target: "_blank", rel: "noopener noreferrer", class: "cp-link", title: title || null }, label);
      }
      if (/^#[a-z0-9/_-]+$/i.test(s)) {
        return h("a", { href: s, class: "cp-link", title: title || null }, label);
      }
      return document.createTextNode(label);
    };

    const inline = (txt) => {
      const frag = document.createDocumentFragment();
      const re = new RegExp(SCREEN_INLINE_RE.source, "gi");
      const str = String(txt || "");
      let last = 0;
      let m;
      while ((m = re.exec(str)) !== null) {
        let tok = m[0];
        let start = m.index;
        // Preserve leading whitespace for bare #screen matches
        if (m[2] && /^\s/.test(tok)) {
          start += 1;
          tok = tok.slice(1);
        }
        if (start > last) frag.append(document.createTextNode(str.slice(last, start)));
        if (tok.startsWith("[")) {
          const lm = tok.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
          if (lm) frag.append(makeLink(lm[1], lm[2]));
          else frag.append(document.createTextNode(tok));
        } else if (tok.startsWith("**") && tok.endsWith("**")) {
          frag.append(h("strong", null, tok.slice(2, -2)));
        } else if (tok.startsWith("`") && tok.endsWith("`")) {
          frag.append(h("code", { class: "cp-icode" }, tok.slice(1, -1)));
        } else if (tok.startsWith("*") && tok.endsWith("*")) {
          frag.append(h("em", null, tok.slice(1, -1)));
        } else if (/^https?:\/\//i.test(tok)) {
          const clean = tok.replace(/^https?:\/\/(www\.)?/i, "").replace(/\/$/, "");
          frag.append(makeLink(clean.length > 54 ? clean.slice(0, 51) + "…" : clean, tok));
        } else if (/^#[a-z0-9/_-]+$/i.test(tok)) {
          const lbl = screenLabel(tok);
          frag.append(makeLink(tok, tok, lbl && lbl !== tok.slice(1) ? `Open ${lbl}` : null));
        } else {
          frag.append(document.createTextNode(tok));
        }
        last = start + tok.length;
      }
      if (last < str.length) frag.append(document.createTextNode(str.slice(last)));
      return frag;
    };

    const flush = () => {
      if (para.length) {
        out.append(h("p", null, inline(para.join(" "))));
        para = [];
      }
      if (table) {
        out.append(h("div", { class: "cp-tw" }, table));
        table = null;
      }
      list = null;
      olist = null;
      sub = null;
    };

    const flushFence = () => {
      const codeText = fenceLines.join("\n");
      const wrap = h("div", { class: "cp-pre-wrap" },
        h("div", { class: "cp-pre-head" },
          h("span", null, fenceLang || "code"),
          h("button", { type: "button", class: "cp-copy-btn", onclick: () => copyText(codeText) }, "Copy")),
        h("pre", { class: "cp-pre" }, h("code", null, codeText)));
      out.append(wrap);
      inFence = false;
      fenceLang = "";
      fenceLines = [];
    };

    for (const raw of lines) {
      if (inFence) {
        if (/^\s*```/.test(raw)) { flushFence(); continue; }
        fenceLines.push(raw);
        continue;
      }
      const line = raw.replace(/\s+$/, "");
      const fenceMatch = line.match(/^\s*```([a-z0-9_+-]*)\s*$/i);
      if (fenceMatch) {
        flush();
        inFence = true;
        fenceLang = fenceMatch[1] || "";
        fenceLines = [];
        continue;
      }
      if (!line.trim()) { flush(); continue; }
      if (/^([-*_])\1{2,}$/.test(line.trim())) { flush(); out.append(h("hr")); continue; }
      if (/^\|/.test(line.trim())) {
        const trimmed = line.trim();
        if (/^\|\s*:?-/.test(trimmed) || /^\|(:?-+:?\|)+$/.test(trimmed.replace(/\s/g, ""))) continue;
        const cells = trimmed.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        if (!table) {
          flush();
          table = h("table", { class: "cp-tbl" },
            h("thead", null, h("tr", null, cells.map((c) => h("th", { scope: "col" }, inline(c))))),
            h("tbody"));
        } else {
          table.tBodies[0].append(h("tr", null, cells.map((c) => h("td", null, inline(c)))));
        }
        continue;
      }
      if (table) { out.append(h("div", { class: "cp-tw" }, table)); table = null; }
      let m;
      if ((m = line.match(/^(#{1,4})\s+(.*)$/))) {
        flush();
        const lvl = m[1].length;
        const tag = lvl === 1 ? "h2" : lvl === 2 ? "h3" : lvl === 3 ? "h4" : "h5";
        out.append(h(tag, null, inline(m[2])));
        continue;
      }
      if ((m = line.match(/^>\s?(.*)$/))) {
        flush();
        out.append(h("blockquote", null, inline(m[1])));
        continue;
      }
      if ((m = line.match(/^ {2,}[-*]\s+(.*)$/)) && list) {
        if (!sub) { sub = h("ul"); list.lastChild && list.lastChild.append(sub); }
        sub.append(h("li", null, inline(m[1])));
        continue;
      }
      if ((m = line.match(/^[-*]\s+(.*)$/))) {
        if (para.length) { out.append(h("p", null, inline(para.join(" ")))); para = []; }
        olist = null;
        if (!list) { list = h("ul"); out.append(list); }
        sub = null;
        list.append(h("li", null, inline(m[1])));
        continue;
      }
      if ((m = line.match(/^\d+\.\s+(.*)$/))) {
        if (para.length) { out.append(h("p", null, inline(para.join(" ")))); para = []; }
        list = null;
        sub = null;
        if (!olist) { olist = h("ol"); out.append(olist); }
        olist.append(h("li", null, inline(m[1])));
        continue;
      }
      list = null;
      olist = null;
      sub = null;
      para.push(line.trim());
    }
    if (inFence) flushFence();
    flush();
    return out;
  }

  /* ------------------------------------------------------------------ Backend API calls */
  function applyStatePayload(data) {
    if (!data || typeof data !== "object") return;
    if (Array.isArray(data.threads)) S.threads = data.threads;
    if ("active_thread" in data) S.activeThread = data.active_thread;
    if (Array.isArray(data.schedules)) S.schedules = data.schedules;
    if (data.daemon !== undefined) S.daemon = data.daemon;
    if (data.mode) S.mode = data.mode;
    if (data.dry_run !== undefined) S.dryRun = !!data.dry_run;
    if (data.model) S.model = data.model;
    if ("live_status_as_of" in data) S.liveStatusAsOf = data.live_status_as_of;
    if ("today_live_as_of" in data) S.todayLiveAsOf = data.today_live_as_of;
    if (Array.isArray(data.starter_prompts) && data.starter_prompts.length) {
      S.starterPrompts = data.starter_prompts;
    }
    S.loaded = true;
    syncGlobalBadges();
  }

  async function loadCopilotState({ silent = false } = {}) {
    if (S.loading) return;
    S.loading = true;
    try {
      const data = await UI.api("/api/desk/copilot/state", { fresh: true });
      applyStatePayload(data);
    } catch (e) {
      if (!silent) toast(e.message || "Could not load Atlas AI state", "err");
      throw e;
    } finally {
      S.loading = false;
    }
  }

  async function refreshSchedulesOnly() {
    if (document.hidden || S.sending) return;
    try {
      const data = await UI.api("/api/desk/copilot/schedules", { fresh: true });
      if (!data) return;
      if (Array.isArray(data.schedules)) S.schedules = data.schedules;
      if (data.daemon !== undefined) S.daemon = data.daemon;
      if (data.mode) S.mode = data.mode;
      if (data.dry_run !== undefined) S.dryRun = !!data.dry_run;
      syncGlobalBadges();
      renderSchedulesInAllViews();
    } catch (e) { /* keep quiet during background tick */ }
  }

  function syncGlobalBadges() {
    const n = armedSchedules().length;
    const trBadge = document.getElementById("copilot-armed-badge");
    if (trBadge) {
      trBadge.hidden = !n;
      trBadge.textContent = n > 99 ? "99+" : String(n);
    }
    const railBadge = document.querySelector('#rail a[data-id="chat"] .badge');
    if (railBadge) {
      railBadge.hidden = !n;
      railBadge.textContent = n > 99 ? "99+" : String(n);
    }
    if (M.fab) {
      const fb = M.fab.querySelector(".cp-tr-badge");
      if (fb) { fb.hidden = !n; fb.textContent = n > 99 ? "99+" : String(n); }
    }
  }

  async function threadOp(action, extra = {}) {
    try {
      const res = await UI.api("/api/desk/copilot/thread", {
        method: "POST",
        body: { action, ...extra },
      });
      if (res) {
        if (Array.isArray(res.threads)) S.threads = res.threads;
        if ("active_thread" in res) S.activeThread = res.active_thread;
        S.mobileSideOpen = false;
        syncAllViews({ scrollStream: true });
        focusComposer();
      }
    } catch (e) {
      toast(e.message || "Could not update conversation", "err");
    }
  }

  async function sendMessage(rawText, screenOverride) {
    const text = String(rawText !== undefined ? rawText : S.draftText || "").trim();
    if (!text || S.sending) return;

    S.sending = true;
    S.sendingAt = Date.now();
    S.draftText = "";
    setTextareaValues("");

    // Ensure activeThread exists for optimistic render
    if (!S.activeThread) {
      S.activeThread = { id: null, title: text.slice(0, 48), messages: [] };
    }
    const tempId = "MSG-PENDING-" + Date.now();
    S.activeThread.messages = [
      ...(S.activeThread.messages || []),
      { id: tempId, role: "user", text, at: new Date().toISOString() },
    ];
    syncAllViews({ scrollStream: true, keepComposer: true });
    updateSendButtons();
    startThinkingTicker();

    try {
      const body = {
        thread_id: S.activeThread && S.activeThread.id ? S.activeThread.id : undefined,
        message: text,
        screen: screenOverride || currentScreenId(),
        range: currentRangeSummary(),
      };
      const res = await UI.api("/api/desk/copilot/send", { method: "POST", body });
      if (res && res.thread) {
        S.activeThread = res.thread;
        // Update or prepend thread summary in S.threads
        const summary = {
          id: res.thread.id,
          title: res.thread.title || text.slice(0, 52),
          updated_at: (res.assistant_message && res.assistant_message.at) || new Date().toISOString(),
          message_count: (res.thread.messages || []).length,
        };
        const rest = (S.threads || []).filter((t) => t.id !== summary.id);
        S.threads = [summary, ...rest];
      } else if (res && res.assistant_message) {
        S.activeThread.messages = [
          ...(S.activeThread.messages || []).filter((m) => m.id !== tempId),
          res.user_message || { id: tempId, role: "user", text, at: new Date().toISOString() },
          res.assistant_message,
        ];
      }
      if (res && res.error) {
        toast(res.error, "warn");
      }
      // Refresh schedules silently in case assistant mentioned/inspected them
      refreshSchedulesOnly();
    } catch (e) {
      // Remove pending user message only if nothing returned; keep error note so user sees why
      S.activeThread.messages = [
        ...(S.activeThread.messages || []),
        {
          id: "MSG-ERR-" + Date.now(),
          role: "assistant",
          text: `**Could not reach Atlas AI:** ${e.message || "Request failed."}`,
          at: new Date().toISOString(),
          actions: [],
        },
      ];
      toast(e.message || "Atlas AI request failed", "err");
    } finally {
      S.sending = false;
      stopThinkingTicker();
      syncAllViews({ scrollStream: true, keepComposer: true });
      updateSendButtons();
      focusComposer();
    }
  }

  function actionKey(msgId, act, idx) {
    return `${msgId || "m"}:${act.action_id || idx}`;
  }

  function getActionOverride(msgId, act, idx) {
    const key = actionKey(msgId, act, idx);
    if (!S.actionState[key]) {
      const hasRunAt = !!act.run_at;
      S.actionState[key] = {
        runAt: hasRunAt ? toDatetimeLocal(act.run_at) : defaultMidnightLocal(),
        immediate: !hasRunAt,
        busy: false,
        dismissed: act.state === "dismissed",
      };
    }
    return S.actionState[key];
  }

  function isSchedulableAction(type) {
    return type === "pause" || type === "restart" || type === "budget" || type === "reminder";
  }

  async function executeAction(msg, act, idx, { silentToast = false } = {}) {
    const ov = getActionOverride(msg.id, act, idx);
    if (ov.busy) return false;

    // Direct navigation without round-trip if no server state needed, or still call execute endpoint for tracking
    ov.busy = true;
    syncAllViews({ keepComposer: true });

    const useSchedule = isSchedulableAction(act.action_type) && !ov.immediate && !!ov.runAt;
    const payload = {
      action_type: act.action_type,
      level: act.level || undefined,
      entity_id: act.entity_id || undefined,
      entity_name: act.entity_name || undefined,
      value: act.value != null ? act.value : undefined,
      run_at: useSchedule ? toIsoLocal(ov.runAt) : null,
      why: act.why || undefined,
      title: act.title || undefined,
      note: act.note || undefined,
      optimize_for: act.optimize_for || undefined,
      destination_url: act.destination_url || undefined,
      schedule_id: act.schedule_id || undefined,
      screen: act.screen || undefined,
      thread_id: S.activeThread && S.activeThread.id ? S.activeThread.id : undefined,
      action_id: act.action_id || undefined,
    };

    try {
      const res = await UI.api("/api/desk/copilot/execute", { method: "POST", body: payload });
      if (!res || res.ok === false) {
        throw new Error((res && res.error) || "Action could not be completed");
      }
      if (res.mode === "open_launch") {
        act.state = "executed";
        act.result = "Opened in Launch";
        const seed = res.draft_seed || {
          title: act.title || act.entity_name || "Atlas AI Launch Draft",
          prompt: act.note || act.why || act.title || "",
          optimize_for: act.optimize_for || "roas",
          destination_url: act.destination_url || "",
          campaign: {
            name: act.entity_name || act.title || "Atlas AI Launch",
            stage: "TOF",
            daily_budget: act.value || undefined,
          },
          adsets: [],
        };
        try {
          sessionStorage.setItem("aib-copilot-launch", JSON.stringify(seed));
          // Also populate Launch's standard blueprint handoff key so #launch loads it automatically
          const bp = seed.campaign ? seed : {
            title: seed.title || act.title || "Atlas AI Draft",
            prompt: seed.prompt || seed.note || act.note || act.why || "",
            campaign: { name: seed.name || seed.title || act.title || "Atlas AI Launch" },
            adsets: seed.adsets || [],
          };
          sessionStorage.setItem("aib-launch-blueprint", JSON.stringify(bp));
        } catch (e) { /* private mode */ }
        if (S.dockOpen) closeDock();
        if (window.MetaGuard) window.MetaGuard.openDraftBuilder({ api: window.UI.api }, { offer: (bp && bp.title) || "AtlasDraft" });
        else location.hash = "#manager";
        if (!silentToast) toast("Opened launch draft in Launch Builder", "ok");
      } else if (res.mode === "navigate") {
        act.state = "executed";
        const target = String(res.screen || act.screen || "today").replace(/^#/, "");
        if (target === "chat" && S.dockOpen) closeDock();
        location.hash = "#" + target;
      } else if (res.mode === "scheduled") {
        act.state = "scheduled";
        act.job_id = (res.job && res.job.id) || act.job_id || null;
        act.run_at = (res.job && res.job.run_at) || payload.run_at || act.run_at;
        if (res.job) {
          S.schedules = [res.job, ...(S.schedules || []).filter((j) => j.id !== res.job.id)];
        } else {
          refreshSchedulesOnly();
        }
        syncGlobalBadges();
        if (!silentToast) {
          toast(`Scheduled for ${formatLocalSchedule(act.run_at)}${act.job_id ? ` (${act.job_id})` : ""}`, "ok");
        }
      } else if (res.mode === "cancelled") {
        act.state = "cancelled";
        refreshSchedulesOnly();
        if (!silentToast) toast("Scheduled action cancelled", "ok");
      } else {
        act.state = "executed";
        act.ticket_id = (res.ticket && res.ticket.id) || res.ticket_id || act.ticket_id || null;
        act.result = (res.ticket && res.ticket.result) || res.result || null;
        refreshSchedulesOnly();
        if (!silentToast) {
          toast(isLiveMode() ? "Executed via Claude Meta MCP" : "Recorded in dry-run mode", "ok");
        }
      }
      return true;
    } catch (e) {
      toast(e.message || "Could not execute action", "err");
      return false;
    } finally {
      ov.busy = false;
      syncAllViews({ keepComposer: true });
    }
  }

  async function executeAllInMessage(msg) {
    if (!msg || !Array.isArray(msg.actions) || S.batchBusy[msg.id]) return;
    const pending = msg.actions
      .map((a, idx) => ({ a, idx, ov: getActionOverride(msg.id, a, idx) }))
      .filter(({ a, ov }) => (!a.state || a.state === "proposed") && !ov.dismissed && a.action_type !== "navigate");
    if (!pending.length) return;
    S.batchBusy[msg.id] = true;
    syncAllViews({ keepComposer: true });
    let okCount = 0;
    for (const item of pending) {
      const ok = await executeAction(msg, item.a, item.idx, { silentToast: true });
      if (ok) okCount++;
    }
    S.batchBusy[msg.id] = false;
    await refreshSchedulesOnly();
    syncAllViews({ keepComposer: true });
    toast(`Confirmed ${okCount} of ${pending.length} action${pending.length === 1 ? "" : "s"}`, okCount === pending.length ? "ok" : "warn");
  }

  async function runScheduleOp(job, op) {
    if (!job || !job.id || S.schedBusy[job.id]) return;
    S.schedBusy[job.id] = true;
    renderSchedulesInAllViews();
    try {
      const res = await UI.api("/api/desk/copilot/schedule/action", {
        method: "POST",
        body: { id: job.id, op },
      });
      if (res && Array.isArray(res.schedules)) {
        S.schedules = res.schedules;
      } else {
        await refreshSchedulesOnly();
      }
      syncGlobalBadges();
      const label = op === "run_now" ? "Triggered now" : op === "cancel" ? "Cancelled" : "Removed";
      toast(`${label}: ${job.entity_name || job.title || job.id}`, "ok");
    } catch (e) {
      toast(e.message || "Could not update schedule", "err");
    } finally {
      S.schedBusy[job.id] = false;
      renderSchedulesInAllViews();
    }
  }

  /* ------------------------------------------------------------------ Voice Input (MediaRecorder + Gemini Transcribe) */
  async function toggleVoice() {
    if (S.voice.recording && _rec) {
      try { _rec.stop(); } catch (e) { /* ignore */ }
      return;
    }
    if (S.voice.transcribing) return;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) {
        toast("Microphone capture is unavailable in this browser — type your message instead.", "err");
        return;
      }
      const sr = new SR();
      sr.lang = "en-IN";
      sr.interimResults = false;
      S.voice.recording = true;
      S.voice.recSec = 0;
      updateMicButtons();
      sr.onresult = (ev) => {
        const spoken = Array.from(ev.results).map((r) => r[0].transcript).join(" ").trim();
        if (spoken) appendVoiceText(spoken);
      };
      sr.onerror = () => toast("Voice input stopped. Check mic permission.", "err");
      sr.onend = () => { S.voice.recording = false; updateMicButtons(); };
      sr.start();
      return;
    }

    try {
      _recStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      toast("Allow microphone access to speak to Atlas AI.", "err");
      return;
    }

    const mime =
      ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"].find(
        (m) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)
      ) || "";
    _recChunks = [];
    _rec = mime ? new MediaRecorder(_recStream, { mimeType: mime }) : new MediaRecorder(_recStream);
    _rec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) _recChunks.push(ev.data); };
    _rec.onstop = async () => {
      clearInterval(_recTick);
      if (_recStream) { _recStream.getTracks().forEach((tr) => tr.stop()); _recStream = null; }
      S.voice.recording = false;
      const blob = new Blob(_recChunks, { type: (_rec && _rec.mimeType) || "audio/webm" });
      _rec = null;
      _recChunks = [];
      if (blob.size < 200) { updateMicButtons(); return; }
      S.voice.transcribing = true;
      updateMicButtons();
      try {
        const b64 = await new Promise((resolve, reject) => {
          const fr = new FileReader();
          fr.onload = () => resolve(String(fr.result || ""));
          fr.onerror = () => reject(new Error("Could not read audio recording"));
          fr.readAsDataURL(blob);
        });
        const res = await UI.api("/api/desk/launch/transcribe", {
          method: "POST",
          body: { audio_base64: b64, mime_type: blob.type || "audio/webm" },
        });
        if (res && res.text) {
          appendVoiceText(res.text.trim());
          toast("Voice note transcribed", "ok");
        } else {
          toast("No speech detected — try speaking again.", "warn");
        }
      } catch (err) {
        toast(err.message || "Could not transcribe audio", "err");
      }
      S.voice.transcribing = false;
      updateMicButtons();
    };

    S.voice.recording = true;
    S.voice.recSec = 0;
    _rec.start();
    _recTick = setInterval(() => {
      S.voice.recSec += 1;
      updateMicButtons();
      if (S.voice.recSec >= 75 && _rec && _rec.state === "recording") _rec.stop();
    }, 1000);
    updateMicButtons();
  }

  function appendVoiceText(spoken) {
    S.draftText = (S.draftText ? S.draftText.trim() + " " : "") + spoken;
    setTextareaValues(S.draftText);
    updateSendButtons();
    focusComposer();
  }

  function updateMicButtons() {
    for (const btn of document.querySelectorAll(".cp-mic-btn")) {
      btn.classList.toggle("rec", S.voice.recording);
      btn.disabled = S.voice.transcribing;
      if (S.voice.recording) {
        btn.replaceChildren(
          h("i", { class: "cp-mic-dot", "aria-hidden": "true" }),
          h("span", { class: "num" }, `0:${pad2(S.voice.recSec)} · Stop`)
        );
        btn.title = "Stop recording and transcribe";
      } else if (S.voice.transcribing) {
        btn.replaceChildren(h("span", null, "Transcribing…"));
        btn.title = "Transcribing audio…";
      } else {
        btn.replaceChildren(h("span", { html: MIC_ICON, style: { display: "contents" } }));
        btn.title = "Speak your prompt or schedule command";
      }
    }
  }

  /* ------------------------------------------------------------------ UI Component Builders */
  function actionMeta(act) {
    const t = String(act.action_type || act.action || "").toLowerCase();
    const lvl = act.level ? " " + String(act.level).replace(/_/g, " ").toUpperCase() : "";
    switch (t) {
      case "pause": return { label: `PAUSE${lvl || " CAMPAIGN"}`, tone: "warn" };
      case "restart": return { label: `TURN ON${lvl || " CAMPAIGN"}`, tone: "pos" };
      case "budget": return { label: "SET BUDGET", tone: "violet" };
      case "launch_draft": return { label: "LAUNCH DRAFT", tone: "violet" };
      case "reminder": return { label: "REMINDER", tone: "" };
      case "cancel_schedule": return { label: "CANCEL SCHEDULE", tone: "neg" };
      case "navigate": return { label: "OPEN SCREEN", tone: "" };
      default: return { label: (t || "ACTION").toUpperCase(), tone: "" };
    }
  }

  function buildSchedulesListNodes({ compact = false } = {}) {
    const active = armedSchedules();
    const hist = historySchedules();
    const nodes = [];

    if (!active.length) {
      nodes.push(
        h("p", { class: "cp-sched-empty" },
          "No armed actions yet. Ask Atlas AI to schedule a pause, restart, budget change, or reminder (e.g. “pause BFCM campaigns at midnight”).")
      );
    } else {
      for (const job of active) {
        const meta = actionMeta({ action_type: job.action, level: "" });
        const busy = !!S.schedBusy[job.id];
        const isRunning = job.status === "running";
        nodes.push(
          h("div", { class: ["cp-job", isRunning && "running"] },
            h("div", { class: "cp-job-top" },
              h("span", { class: ["cp-act-tag", meta.tone] }, meta.label),
              h("span", { class: "cp-job-cd num", dataset: { cpCountdown: job.run_at || "" } },
                isRunning ? "Running…" : formatCountdown(job.run_at))),
            h("div", { class: "cp-job-name", title: job.entity_name || job.title }, job.entity_name || job.title || job.id),
            h("div", { class: "cp-job-time num" },
              `${formatLocalSchedule(job.run_at)}${job.value != null ? ` · ${fmt.inr(job.value)}/day` : ""}${job.mode === "dry_run" ? " · dry run" : ""}`),
            !isRunning
              ? h("div", { class: "cp-job-acts" },
                  h("button", {
                    type: "button",
                    class: "cp-job-btn run",
                    disabled: busy,
                    onclick: () => runScheduleOp(job, "run_now"),
                  }, busy ? "Working…" : "Run now"),
                  h("button", {
                    type: "button",
                    class: "cp-job-btn cancel",
                    disabled: busy,
                    onclick: () => runScheduleOp(job, "cancel"),
                  }, "Cancel"))
              : h("div", { class: "cp-job-time" }, "Executing via Claude Meta MCP…"))
        );
      }
    }

    if (hist.length) {
      const det = h("details", { class: "cp-hist-det", open: S.historyOpen || null });
      det.addEventListener("toggle", () => { S.historyOpen = det.open; });
      det.append(
        h("summary", { class: "cp-hist-sum" }, `Recent history (${hist.length})`),
        h("div", { class: "cp-hist-list" }, hist.slice(0, compact ? 5 : 12).map((job) =>
          h("div", { class: "cp-hist-item" },
            h("div", { class: "cp-hist-row" },
              h("span", { class: ["cp-hist-st", job.status] }, job.status || "done"),
              h("span", { class: "cp-hist-t", title: job.entity_name || job.title }, job.entity_name || job.title || job.id),
              h("button", {
                type: "button",
                class: "cp-hist-del",
                title: "Remove from history",
                "aria-label": "Remove from history",
                onclick: () => runScheduleOp(job, "delete"),
              }, "×")),
            (job.ticket_id || job.result || job.error || job.executed_at)
              ? h("div", { class: "cp-hist-res" },
                  [job.ticket_id, job.executed_at ? formatLocalSchedule(job.executed_at) : null, job.error || job.result]
                    .filter(Boolean).join(" · "))
              : null)))
      );
      nodes.push(det);
    }

    return nodes;
  }

  function buildScheduledPanel() {
    const active = armedSchedules();
    const daemonOn = !S.daemon || S.daemon.running !== false;
    const interval = (S.daemon && S.daemon.interval_sec) || 15;
    const live = isLiveMode();

    return h("section", { class: "cp-sched", "aria-label": "Scheduled Actions" },
      h("div", { class: "cp-sched-head" },
        h("div", { class: "cp-sched-top" },
          h("span", { class: "cp-sched-title" },
            h("i", { class: ["cp-pulse-dot", !daemonOn && "off"], "aria-hidden": "true" }),
            "Scheduled Actions"),
          h("span", { class: ["cp-armed-pill", !active.length && "zero"] }, `${active.length} armed`)),
        h("div", { class: "cp-sched-sub" },
          h("span", null, daemonOn ? `Daemon live · ${interval}s` : "Daemon paused"),
          h("span", { class: ["cp-mode-pill", live ? "live" : "dry"] }, live ? "Live · Meta MCP" : "Dry run"))),
      h("div", { class: "cp-sched-body" }, ...buildSchedulesListNodes()));
  }

  function buildLeftRail() {
    const activeId = S.activeThread && S.activeThread.id;
    const modelText = formatModelMeta(S.model || { model: "claude-opus-5-5", connection: "plan" });

    return [
      h("div", { class: "cp-side-top" },
        h("button", {
          type: "button",
          class: "btn primary cp-new-btn",
          onclick: () => threadOp("new"),
        }, "+ New chat"),
        h("a", {
          href: "#settings",
          class: "cp-model-badge",
          title: "Switch AI model or connection in Settings",
        },
          h("i", { class: "cp-model-dot", "aria-hidden": "true" }),
          h("span", { class: "cp-model-lbl" }, modelText),
          h("span", { class: "cp-model-chg" }, "Switch")),
        h("button", {
          type: "button",
          class: "cp-model-badge",
          style: { width: "100%", textAlign: "left", cursor: "pointer" },
          title: "Sync live Meta campaigns & today's spend so Atlas AI sees newly launched or toggled campaigns",
          onclick: async () => {
            if (window.UI && window.UI.syncLiveMeta) {
              await window.UI.syncLiveMeta({ quiet: false, force: true });
            }
          },
        },
          h("i", { class: "cp-model-dot", style: { background: "var(--pos, #10b981)" }, "aria-hidden": "true" }),
          h("span", { class: "cp-model-lbl" },
            S.liveStatusAsOf ? `Meta live · ${formatRelativeShort(S.liveStatusAsOf)}` : "Meta live status"),
          h("span", { class: "cp-model-chg" }, "↻ Sync"))),
      h("div", { class: "cp-sec-h" },
        h("span", null, "Conversations"),
        h("span", { class: "num" }, String((S.threads || []).length))),
      h("div", { class: "cp-threads", role: "list" },
        (S.threads || []).length
          ? S.threads.map((th) => {
              const isOn = th.id === activeId;
              const delBtn = h("button", {
                type: "button",
                class: "cp-thread-del",
                title: "Delete conversation",
                "aria-label": `Delete ${th.title || "conversation"}`,
                onclick: (e) => {
                  e.stopPropagation();
                  threadOp("delete", { thread_id: th.id });
                },
              }, "×");
              return h("div", {
                class: ["cp-thread", isOn && "on"],
                role: "listitem",
                tabindex: "0",
                onclick: () => { if (!isOn) threadOp("select", { thread_id: th.id }); else { S.mobileSideOpen = false; syncMobileSide(); } },
                onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (!isOn) threadOp("select", { thread_id: th.id }); } },
              },
                h("div", { class: "cp-thread-main" },
                  h("span", { class: "cp-thread-t", title: th.title || "New chat" }, th.title || "New chat"),
                  h("span", { class: "cp-thread-meta" },
                    [th.message_count ? `${th.message_count} msg${th.message_count === 1 ? "" : "s"}` : "Empty",
                      th.updated_at ? formatRelativeShort(th.updated_at) : null].filter(Boolean).join(" · "))),
                delBtn);
            })
          : h("p", { class: "cp-thread-empty" }, "Your recent conversations will appear here.")),
      buildScheduledPanel(),
    ];
  }

  function buildActionCard(msg, act, idx) {
    const ov = getActionOverride(msg.id, act, idx);
    const meta = actionMeta(act);
    const state = ov.dismissed ? "dismissed" : (act.state || "proposed");
    const isDone = state === "scheduled" || state === "executed" || state === "cancelled";
    const isDismissed = state === "dismissed";
    const schedulable = isSchedulableAction(act.action_type);
    const isMetaMut = act.action_type === "pause" || act.action_type === "restart" || act.action_type === "budget";
    const live = isLiveMode();

    const metrics = [];
    if (act.entity_name) metrics.push(h("strong", null, act.entity_name));
    if (act.entity_id) metrics.push(h("span", { class: "cp-eid" }, `ID: ${act.entity_id}`));
    if (act.spend_7d != null && Number.isFinite(+act.spend_7d)) {
      metrics.push(h("span", { class: "cp-metric-chip num" }, `7d Spend ${fmt.inr(act.spend_7d)}`));
    }
    if (act.roas_7d != null && Number.isFinite(+act.roas_7d)) {
      metrics.push(h("span", { class: "cp-metric-chip num" }, `ROAS ${fmt.roas(act.roas_7d)}`));
    }
    if (act.current_status) {
      metrics.push(h("span", { class: "cp-metric-chip" }, String(act.current_status).toUpperCase()));
    }
    if (act.action_type === "budget" && act.value != null && Number.isFinite(+act.value)) {
      metrics.push(h("span", { class: "cp-metric-chip num" }, `Target ${fmt.inr(act.value)}/day`));
    }

    // Inline editable time control for proposed schedulable actions
    let timeBar = null;
    if (!isDone && !isDismissed && schedulable) {
      const hintEl = h("span", { class: "cp-time-hint num" },
        ov.immediate ? "Runs immediately on confirm" : `${formatLocalSchedule(toIsoLocal(ov.runAt))} · ${formatCountdown(toIsoLocal(ov.runAt))}`);

      const dtInput = h("input", {
        type: "datetime-local",
        class: "field sm cp-dt num",
        value: ov.runAt || defaultMidnightLocal(),
        hidden: ov.immediate,
        "aria-label": "Scheduled execution time",
      });
      dtInput.addEventListener("input", () => {
        ov.runAt = dtInput.value;
        hintEl.textContent = ov.runAt
          ? `${formatLocalSchedule(toIsoLocal(ov.runAt))} · ${formatCountdown(toIsoLocal(ov.runAt))}`
          : "Pick a date & time";
      });

      const schedOpt = h("button", {
        type: "button",
        class: ["cp-time-opt", !ov.immediate && "on"],
        onclick: () => {
          ov.immediate = false;
          if (!ov.runAt) ov.runAt = defaultMidnightLocal();
          syncAllViews({ keepComposer: true });
        },
      }, "Scheduled");

      const nowOpt = h("button", {
        type: "button",
        class: ["cp-time-opt", ov.immediate && "on"],
        onclick: () => {
          ov.immediate = true;
          syncAllViews({ keepComposer: true });
        },
      }, "Run now");

      timeBar = h("div", { class: "cp-acard-time" },
        h("div", { class: "cp-time-toggle", role: "group", "aria-label": "Execution timing" }, schedOpt, nowOpt),
        dtInput,
        hintEl);
    }

    // Safety label
    let safetyCls = "neutral";
    let safetyText = "Safe local action";
    if (isMetaMut) {
      safetyCls = live ? "live" : "dry";
      safetyText = live ? "Live → Claude Meta MCP" : "Dry run preview";
    } else if (act.action_type === "launch_draft") {
      safetyText = "Opens in Launch Builder";
    } else if (act.action_type === "navigate") {
      const navTarget = String(act.screen || "today").replace(/^#/, "");
      safetyText = `Opens ${screenLabel(navTarget)} (#${navTarget})`;
    } else if (act.action_type === "reminder") {
      safetyText = "Local reminder · zero Meta changes";
    } else if (act.action_type === "cancel_schedule") {
      safetyText = "Disarms scheduled job";
    }

    // Primary button label
    let primaryLbl = "Confirm";
    if (act.action_type === "launch_draft") primaryLbl = "Open in Launch →";
    else if (act.action_type === "navigate") primaryLbl = `Open ${screenLabel(act.screen || "today")} →`;
    else if (act.action_type === "cancel_schedule") primaryLbl = "Confirm Cancel";
    else if (schedulable) primaryLbl = (!ov.immediate && ov.runAt) ? "Confirm & Schedule" : "Confirm & Execute Now";

    let footerNode;
    if (isDone) {
      let badgeTxt = "✓ Confirmed";
      let subTxt = "";
      if (state === "scheduled") {
        badgeTxt = `✓ Scheduled for ${formatLocalSchedule(act.run_at || toIsoLocal(ov.runAt))}`;
        subTxt = act.job_id ? `(${act.job_id})` : "";
      } else if (state === "cancelled") {
        badgeTxt = "✓ Schedule cancelled";
      } else {
        badgeTxt = act.action_type === "launch_draft"
          ? "✓ Opened in Launch Builder"
          : act.action_type === "navigate"
            ? "✓ Navigated"
            : isMetaMut
              ? (live ? "✓ Sent via Claude Meta MCP" : "✓ Recorded (dry run)")
              : "✓ Completed";
        subTxt = [act.ticket_id ? `(${act.ticket_id})` : null, act.result].filter(Boolean).join(" · ");
      }
      footerNode = h("div", { class: "cp-confirmed" },
        h("span", null, badgeTxt),
        subTxt ? h("span", { class: "cp-confirmed-sub" }, subTxt) : null);
    } else if (isDismissed) {
      footerNode = h("div", { class: "cp-acard-foot" },
        h("span", { class: "muted", style: { fontSize: "12px" } }, "Dismissed"),
        h("button", {
          type: "button",
          class: "btn text sm",
          onclick: () => { ov.dismissed = false; act.state = "proposed"; syncAllViews({ keepComposer: true }); },
        }, "Restore"));
    } else {
      footerNode = h("div", { class: "cp-acard-foot" },
        h("span", { class: ["cp-safety", safetyCls] }, h("i", { "aria-hidden": "true" }), safetyText),
        h("div", { class: "cp-acard-btns" },
          h("button", {
            type: "button",
            class: "btn text sm",
            disabled: ov.busy,
            onclick: () => { ov.dismissed = true; syncAllViews({ keepComposer: true }); },
          }, "Dismiss"),
          h("button", {
            type: "button",
            class: "btn primary sm",
            disabled: ov.busy,
            onclick: () => executeAction(msg, act, idx),
          }, ov.busy ? "Working…" : primaryLbl)));
    }

    return h("div", { class: ["cp-acard", isDone && "done", isDismissed && "dismissed"] },
      h("div", { class: "cp-acard-top" },
        h("span", { class: ["cp-act-tag", meta.tone] }, meta.label),
        h("span", { class: "cp-acard-title" }, act.title || act.entity_name || meta.label)),
      metrics.length ? h("div", { class: "cp-acard-entity" }, ...metrics) : null,
      act.why ? h("p", { class: "cp-acard-why" }, act.why) : null,
      timeBar,
      footerNode);
  }

  function buildMessageActions(msg) {
    const acts = Array.isArray(msg.actions) ? msg.actions : [];
    if (!acts.length) return null;

    const pending = acts
      .map((a, idx) => ({ a, idx, ov: getActionOverride(msg.id, a, idx) }))
      .filter(({ a, ov }) => (!a.state || a.state === "proposed") && !ov.dismissed && a.action_type !== "navigate");

    let batchBar = null;
    if (pending.length >= 2) {
      const anyScheduled = pending.some(({ a, ov }) => isSchedulableAction(a.action_type) && !ov.immediate && ov.runAt);
      const busy = !!S.batchBusy[msg.id];
      batchBar = h("div", { class: "cp-batch-bar" },
        h("span", { class: "cp-batch-info" }, `${pending.length} actions ready to confirm`),
        h("button", {
          type: "button",
          class: "btn primary sm",
          disabled: busy,
          onclick: () => executeAllInMessage(msg),
        }, busy ? "Confirming all…" : `${anyScheduled ? "Confirm & Schedule All" : "Confirm & Execute All"} (${pending.length})`));
    }

    return h("div", { class: "cp-actions-wrap" },
      batchBar,
      ...acts.map((act, idx) => buildActionCard(msg, act, idx)));
  }

  function buildEmptyWelcome({ compact = false } = {}) {
    const prompts = (S.starterPrompts && S.starterPrompts.length ? S.starterPrompts : DEFAULT_STARTERS).slice(0, compact ? 4 : 6);
    const pills = QUICK_CONTEXT_PILLS.slice(0, compact ? 5 : QUICK_CONTEXT_PILLS.length);
    return h("div", { class: "cp-empty" },
      h("div", { class: "cp-empty-ic", html: SPARK_ICON }),
      h("h2", null, "Ask Atlas AI"),
      h("p", null,
        "Connected to Claude, Meta MCP, Google Ads Desk, your warehouse, live today numbers, and all 13 Playbooks. Ask questions, plan next moves, or schedule actions like turning off BFCM campaigns at midnight."),
      h("div", {
        class: "cp-ctx-pills",
        role: "group",
        "aria-label": "Quick desk context pills",
        style: { display: "flex", flexWrap: "wrap", justifyContent: "center", gap: "6px", marginTop: "2px" },
      }, pills.map((pill) =>
        h("button", {
          type: "button",
          class: "pill line cp-ctx-pill",
          dataset: { screen: pill.id, hash: pill.hash },
          title: `Ask about ${pill.label} (${pill.hash})`,
          disabled: S.sending,
          style: { cursor: "pointer" },
          onclick: () => sendMessage(pill.prompt, pill.id),
        }, pill.label))),
      h("div", { class: "cp-starters" }, prompts.map((p) => {
        const text = typeof p === "string" ? p : (p.prompt || p.text || p.label || "");
        const label = typeof p === "string" ? p : (p.label || p.prompt || p.text || "");
        return h("button", {
          type: "button",
          class: "cp-starter",
          disabled: S.sending,
          onclick: () => sendMessage(text),
        },
          h("span", null, label),
          h("span", { class: "cp-starter-arr", "aria-hidden": "true" }, "→"));
      })));
  }

  function buildStreamContent({ compact = false } = {}) {
    const msgs = (S.activeThread && Array.isArray(S.activeThread.messages)) ? S.activeThread.messages : [];
    if (!msgs.length && !S.sending) {
      return buildEmptyWelcome({ compact });
    }

    const nodes = [];
    for (const msg of msgs) {
      if (msg.role === "user") {
        nodes.push(
          h("article", { class: "cp-msg user" },
            h("div", { class: "cp-bubble" }, msg.text || ""))
        );
      } else {
        const meta = formatModelMeta(
          { model: msg.model || (S.model && S.model.model), connection: msg.connection || (S.model && S.model.connection) },
          msg.seconds
        );
        const actionsEl = buildMessageActions(msg);
        nodes.push(
          h("article", { class: "cp-msg assistant" },
            h("div", { class: "cp-asst-head" },
              h("span", { class: "cp-asst-av", html: SPARK_ICON }),
              h("span", { class: "cp-asst-name" }, "Atlas AI"),
              msg.at ? h("span", { class: "cp-asst-time num" }, fmt.time(msg.at)) : null),
            h("div", { class: "cp-asst-body" },
              msg.text ? renderMarkdown(msg.text) : null,
              buildCitedCards(msg),
              actionsEl),
            h("div", { class: "cp-msg-foot" },
              meta ? h("span", null, meta) : null,
              msg.text
                ? h("button", { type: "button", class: "cp-copy-btn", onclick: () => copyText(msg.text) }, "Copy")
                : null))
        );
      }
    }

    if (S.sending) {
      const elapsed = Math.max(0, Math.round((Date.now() - S.sendingAt) / 1000));
      nodes.push(
        h("div", { class: "cp-msg assistant" },
          h("div", { class: "cp-asst-head" },
            h("span", { class: "cp-asst-av", html: SPARK_ICON }),
            h("span", { class: "cp-asst-name" }, "Atlas AI")),
          h("div", { class: "cp-thinking", role: "status", "aria-live": "polite" },
            h("span", { class: "cp-dots", "aria-hidden": "true" }, h("i"), h("i"), h("i")),
            h("span", { class: "cp-think-txt" },
              `Claude is checking your data, playbooks & live campaigns…${elapsed > 1 ? ` (${elapsed}s)` : ""}`)))
      );
    }

    return h("div", { class: "cp-stream-in" }, ...nodes);
  }

  function autoGrow(ta) {
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = Math.min(160, Math.max(24, ta.scrollHeight)) + "px";
  }

  function setTextareaValues(val) {
    for (const ta of [M.pageTextarea, M.dockTextarea]) {
      if (ta && ta.isConnected) {
        ta.value = val;
        autoGrow(ta);
      }
    }
  }

  function updateSendButtons() {
    const canSend = !S.sending && Boolean((S.draftText || "").trim());
    for (const btn of document.querySelectorAll(".cp-send-btn")) {
      btn.disabled = !canSend;
    }
  }

  function focusComposer() {
    const target = S.dockOpen && M.dockTextarea && M.dockTextarea.isConnected
      ? M.dockTextarea
      : (M.pageTextarea && M.pageTextarea.isConnected ? M.pageTextarea : null);
    if (target) setTimeout(() => target.focus(), 20);
  }

  function buildComposer({ isDock = false } = {}) {
    const ta = h("textarea", {
      class: "cp-input",
      rows: 1,
      placeholder: isDock
        ? `Ask about #${currentScreenId()} or schedule an action…`
        : "Ask anything about your account, or schedule an action (e.g. 'turn off BFCM campaigns at midnight')…",
      "aria-label": "Message Atlas AI",
    });
    ta.value = S.draftText || "";

    ta.addEventListener("input", () => {
      S.draftText = ta.value;
      autoGrow(ta);
      // Mirror draft into the other textarea if mounted
      const other = isDock ? M.pageTextarea : M.dockTextarea;
      if (other && other.isConnected && other.value !== ta.value) {
        other.value = ta.value;
        autoGrow(other);
      }
      updateSendButtons();
    });

    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        sendMessage(ta.value);
      }
    });

    if (isDock) M.dockTextarea = ta;
    else M.pageTextarea = ta;

    const micBtn = h("button", {
      type: "button",
      class: ["cp-mic-btn", S.voice.recording && "rec"],
      title: "Speak your prompt or schedule command",
      "aria-label": "Voice input",
      onclick: toggleVoice,
    }, h("span", { html: MIC_ICON, style: { display: "contents" } }));

    const sendBtn = h("button", {
      type: "button",
      class: "cp-send-btn",
      disabled: S.sending || !(S.draftText || "").trim(),
      "aria-label": "Send message",
      onclick: () => sendMessage(ta.value),
    }, h("span", { html: SEND_ICON, style: { display: "contents" } }), "Send");

    const wrap = h("div", { class: "cp-comp-wrap" },
      h("div", { class: "cp-comp" }, ta, micBtn, sendBtn),
      h("div", { class: "cp-comp-hint" },
        h("span", null, isDock ? "Enter to send · Esc to close" : "Enter to send · Shift+Enter for new line"),
        h("span", null, isDock ? `Context: ${screenLabel(currentScreenId())} (#${currentScreenId()})` : "Ctrl+J opens Atlas AI on any screen")));

    requestAnimationFrame(() => {
      autoGrow(ta);
      updateMicButtons();
    });
    return wrap;
  }

  /* ------------------------------------------------------------------ Live Tickers & Polling */
  function startThinkingTicker() {
    clearInterval(_thinkTimer);
    _thinkTimer = setInterval(() => {
      if (!S.sending) { stopThinkingTicker(); return; }
      const elapsed = Math.max(1, Math.round((Date.now() - S.sendingAt) / 1000));
      for (const el of document.querySelectorAll(".cp-think-txt")) {
        el.textContent = `Claude is checking your data, playbooks & live campaigns… (${elapsed}s)`;
      }
    }, 1000);
  }

  function stopThinkingTicker() {
    clearInterval(_thinkTimer);
    _thinkTimer = 0;
  }

  function updateCountdownsInDom() {
    for (const el of document.querySelectorAll("[data-cp-countdown]")) {
      const iso = el.dataset.cpCountdown;
      if (iso) el.textContent = formatCountdown(iso);
    }
  }

  function ensurePolling() {
    const active = (M.pageEl && M.pageEl.isConnected) || S.dockOpen;
    if (active && !_pollTimer) {
      _pollTimer = setInterval(() => {
        const stillActive = (M.pageEl && M.pageEl.isConnected) || S.dockOpen;
        if (!stillActive) {
          clearInterval(_pollTimer);
          _pollTimer = 0;
          return;
        }
        updateCountdownsInDom();
        refreshSchedulesOnly();
      }, 15000);
    } else if (!active && _pollTimer) {
      clearInterval(_pollTimer);
      _pollTimer = 0;
    }
  }

  /* ------------------------------------------------------------------ Syncing Full Page & Dock */
  function syncMobileSide() {
    if (!M.pageShell) return;
    M.pageShell.classList.toggle("side-open", !!S.mobileSideOpen);
    const oldScrim = M.pageShell.querySelector(".cp-side-scrim");
    if (S.mobileSideOpen && !oldScrim) {
      const scrim = h("div", {
        class: "cp-side-scrim",
        onclick: () => { S.mobileSideOpen = false; syncMobileSide(); },
      });
      M.pageShell.append(scrim);
    } else if (!S.mobileSideOpen && oldScrim) {
      oldScrim.remove();
    }
  }

  function renderMobileBar() {
    if (!M.pageMobBar || !M.pageMobBar.isConnected) return;
    const armed = armedSchedules().length;
    M.pageMobBar.replaceChildren(
      h("button", {
        type: "button",
        class: "btn line sm",
        onclick: () => { S.mobileSideOpen = !S.mobileSideOpen; syncMobileSide(); },
      }, h("span", { html: MENU_ICON, style: { display: "contents" } }), "Chats & Schedules"),
      armed ? h("span", { class: "cp-armed-pill" }, `${armed} armed`) : null,
      h("span", { class: "grow" }),
      h("button", { type: "button", class: "btn primary sm", onclick: () => threadOp("new") }, "+ New")
    );
  }

  function renderSchedulesInAllViews() {
    if (M.pageSide && M.pageSide.isConnected) {
      const oldSched = M.pageSide.querySelector(".cp-sched");
      if (oldSched) oldSched.replaceWith(buildScheduledPanel());
      else M.pageSide.append(buildScheduledPanel());
    }
    renderMobileBar();
    renderDockHeaderAndSched();
  }

  function renderDockHeaderAndSched() {
    if (!S.dockOpen || !M.dockEl || !M.dockEl.isConnected) return;
    const armed = armedSchedules().length;
    const scr = currentScreenId();

    if (M.dockHead) {
      M.dockHead.replaceChildren(
        h("div", { class: "cp-dock-title" },
          h("span", { class: "cp-asst-av", html: SPARK_ICON }),
          h("strong", null, "Atlas AI"),
          h("span", { class: "cp-ctx-chip", title: `Attaching context from #${scr} (${screenLabel(scr)})` }, `Viewing ${screenLabel(scr)}`)),
        h("div", { class: "cp-dock-acts" },
          h("button", {
            type: "button",
            class: ["cp-armed-pill", !armed && "zero"],
            style: { cursor: "pointer" },
            title: "View armed scheduled actions",
            onclick: () => { S.dockSchedOpen = !S.dockSchedOpen; renderDockHeaderAndSched(); },
          }, `${armed} armed`),
          h("button", {
            type: "button",
            class: "btn text sm",
            title: "Start a new chat",
            onclick: () => threadOp("new"),
          }, "+ New"),
          h("button", {
            type: "button",
            class: "btn line sm",
            title: "Expand to full screen (#chat)",
            onclick: () => { closeDock(); location.hash = "#chat"; },
          }, "Expand ↗"),
          h("button", {
            type: "button",
            class: "icon-btn",
            title: "Close Atlas AI (Esc)",
            "aria-label": "Close Atlas AI",
            onclick: closeDock,
          }, h("span", { html: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>', style: { display: "contents" } })))
      );
    }

    if (M.dockSubbar) {
      const threads = S.threads || [];
      if (threads.length > 1) {
        M.dockSubbar.hidden = false;
        const activeId = (S.activeThread && S.activeThread.id) || "";
        const sel = h("select", { class: "field sm cp-dock-thsel", "aria-label": "Switch conversation" },
          ...threads.map((th) => h("option", { value: th.id, selected: th.id === activeId || null }, th.title || "New chat")));
        sel.addEventListener("change", () => { if (sel.value && sel.value !== activeId) threadOp("select", { thread_id: sel.value }); });
        const modelText = formatModelMeta(S.model || { model: "claude-opus-5-5", connection: "plan" });
        M.dockSubbar.replaceChildren(sel, h("span", { class: "muted", style: { fontSize: "11px", whiteSpace: "nowrap" } }, modelText));
      } else {
        M.dockSubbar.hidden = true;
      }
    }

    if (M.dockSched) {
      M.dockSched.hidden = !S.dockSchedOpen;
      if (S.dockSchedOpen) {
        const daemonOn = !S.daemon || S.daemon.running !== false;
        const live = isLiveMode();
        M.dockSched.replaceChildren(
          h("div", { class: "cp-sched-top" },
            h("span", { class: "cp-sched-title" },
              h("i", { class: ["cp-pulse-dot", !daemonOn && "off"] }),
              "Scheduled Actions"),
            h("span", { class: ["cp-mode-pill", live ? "live" : "dry"] }, live ? "Live · Meta MCP" : "Dry run")),
          ...buildSchedulesListNodes({ compact: true })
        );
      }
    }
  }

  function syncAllViews({ scrollStream = false, keepComposer = false } = {}) {
    // 1. Full-page #chat screen
    if (M.pageEl && M.pageEl.isConnected) {
      if (M.pageSide) M.pageSide.replaceChildren(...buildLeftRail());
      renderMobileBar();
      syncMobileSide();
      if (M.pageStream) {
        M.pageStream.replaceChildren(buildStreamContent({ compact: false }));
        if (scrollStream) M.pageStream.scrollTop = M.pageStream.scrollHeight;
      }
      if (!keepComposer && M.pageComp) {
        M.pageComp.replaceChildren(buildComposer({ isDock: false }));
      }
    }

    // 2. Slide-over Dock
    if (S.dockOpen && M.dockEl && M.dockEl.isConnected) {
      renderDockHeaderAndSched();
      if (M.dockStream) {
        M.dockStream.replaceChildren(buildStreamContent({ compact: true }));
        if (scrollStream) M.dockStream.scrollTop = M.dockStream.scrollHeight;
      }
      if (!keepComposer && M.dockComp) {
        M.dockComp.replaceChildren(buildComposer({ isDock: true }));
      }
    }
    syncGlobalBadges();
  }

  /* ------------------------------------------------------------------ Global Slide-Over Copilot Dock */
  function onDockKeydown(e) {
    if (e.key === "Escape" && S.dockOpen) {
      e.preventDefault();
      closeDock();
    }
  }

  async function openDock() {
    if (currentScreenId() === "chat") {
      focusComposer();
      return;
    }
    if (S.dockOpen && M.dockScrim && M.dockScrim.isConnected) {
      focusComposer();
      return;
    }

    M.prevFocus = document.activeElement;
    S.dockOpen = true;
    updateFabVisibility();

    M.dockHead = h("header", { class: "cp-dock-head" });
    M.dockSubbar = h("div", { class: "cp-dock-subbar", hidden: true });
    M.dockSched = h("div", { class: "cp-dock-sched-drawer", hidden: true });
    M.dockStream = h("div", { class: "cp-stream" });
    M.dockComp = h("div", { class: "cp-comp-host" });
    M.dockEl = h("aside", {
      class: "cp-dock",
      role: "dialog",
      "aria-label": "Atlas AI",
      "aria-modal": "false",
    }, M.dockHead, M.dockSubbar, M.dockSched, M.dockStream, M.dockComp);

    M.dockScrim = h("div", { class: "cp-dock-scrim" }, M.dockEl);
    M.dockScrim.addEventListener("pointerdown", (e) => {
      if (e.target === M.dockScrim) closeDock();
    });

    document.body.append(M.dockScrim);
    document.addEventListener("keydown", onDockKeydown);

    if (!S.loaded) {
      renderDockHeaderAndSched();
      M.dockComp.replaceChildren(buildComposer({ isDock: true }));
      M.dockStream.replaceChildren(
        h("div", { class: "cp-empty" },
          h("div", { class: "cp-empty-ic", html: SPARK_ICON }),
          h("p", { class: "muted" }, "Loading Atlas AI & active schedules…"))
      );
      try {
        await loadCopilotState({ silent: false });
      } catch (e) { /* handled */ }
    } else {
      refreshSchedulesOnly();
    }

    if (S.dockOpen) {
      syncAllViews({ scrollStream: true, keepComposer: M.dockComp.childNodes.length > 0 });
      ensurePolling();
      focusComposer();
    }
  }

  function closeDock() {
    if (!S.dockOpen) return;
    S.dockOpen = false;
    document.removeEventListener("keydown", onDockKeydown);
    if (M.dockScrim) { M.dockScrim.remove(); M.dockScrim = null; }
    M.dockEl = null;
    M.dockHead = null;
    M.dockSubbar = null;
    M.dockSched = null;
    M.dockStream = null;
    M.dockComp = null;
    M.dockTextarea = null;
    ensurePolling();
    updateFabVisibility();
    if (M.prevFocus && M.prevFocus.isConnected && typeof M.prevFocus.focus === "function") {
      try { M.prevFocus.focus(); } catch (e) { /* ignore */ }
    }
  }

  function toggleDock() {
    if (S.dockOpen) closeDock();
    else openDock();
  }

  async function askDock(promptText) {
    const q = String(promptText || "").trim();
    if (currentScreenId() !== "chat") {
      await openDock();
    }
    if (q) {
      await sendMessage(q);
    }
  }

  /* ------------------------------------------------------------------ Mobile FAB & Hash Sync */
  function updateFabVisibility() {
    if (!M.fab) return;
    const hide = S.dockOpen || currentScreenId() === "chat";
    M.fab.hidden = hide;
  }

  function mountMobileFab() {
    if (M.fab || document.getElementById("cp-mobile-fab")) return;
    M.fab = h("button", {
      type: "button",
      id: "cp-mobile-fab",
      class: "cp-fab",
      "aria-label": "Open Atlas AI",
      onclick: toggleDock,
    },
      h("span", { html: SPARK_ICON, style: { display: "contents" } }),
      h("span", null, "Atlas AI"),
      h("span", { class: "cp-tr-badge", hidden: true }));
    document.body.append(M.fab);
    updateFabVisibility();
  }

  addEventListener("hashchange", () => {
    if (currentScreenId() === "chat" && S.dockOpen) {
      closeDock();
    } else if (S.dockOpen) {
      renderDockHeaderAndSched();
      // Update composer placeholder/context label to reflect new screen
      if (M.dockTextarea && M.dockTextarea.isConnected) {
        M.dockTextarea.placeholder = `Ask about ${screenLabel(currentScreenId())} (#${currentScreenId()}) or schedule an action…`;
      }
      const hint = M.dockComp && M.dockComp.querySelector(".cp-comp-hint span:last-child");
      if (hint) hint.textContent = `Context: ${screenLabel(currentScreenId())} (#${currentScreenId()})`;
    }
    updateFabVisibility();
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountMobileFab);
  } else {
    mountMobileFab();
  }

  /* ------------------------------------------------------------------ Full-Page #chat Screen Render */
  async function render(el) {
    M.pageEl = el;
    if (S.dockOpen) closeDock();
    if (K && K.pageInfo) K.pageInfo({ title: "Atlas AI", body: ABOUT });

    M.pageSide = h("aside", { class: "cp-side", "aria-label": "Conversations and Scheduled Actions" });
    M.pageMobBar = h("div", { class: "cp-mob-bar" });
    M.pageStream = h("div", { class: "cp-stream" });
    M.pageComp = h("div", { class: "cp-comp-host" });
    const main = h("section", { class: "cp-main", "aria-label": "Atlas AI conversation" },
      M.pageMobBar, M.pageStream, M.pageComp);
    M.pageShell = h("div", { class: "cp-shell" }, M.pageSide, main);

    el.replaceChildren(M.pageShell);
    M.pageComp.replaceChildren(buildComposer({ isDock: false }));

    if (!S.loaded) {
      M.pageStream.replaceChildren(
        h("div", { class: "cp-empty" },
          h("div", { class: "cp-empty-ic", html: SPARK_ICON }),
          h("p", { class: "muted" }, "Connecting to Atlas AI & Scheduled Actions…"))
      );
      try {
        await loadCopilotState({ silent: false });
      } catch (e) {
        if (!el.isConnected) return;
        M.pageStream.replaceChildren(
          h("div", { class: "cp-empty" },
            h("div", { class: "cp-empty-ic", html: SPARK_ICON }),
            h("h2", null, "Could not connect to Atlas AI"),
            h("p", null, e.message || "Check that the console server is running."),
            h("button", { type: "button", class: "btn primary sm", onclick: () => render(el) }, "Try again"))
        );
        return;
      }
    } else {
      refreshSchedulesOnly();
    }

    if (!el.isConnected) return;
    syncAllViews({ scrollStream: true, keepComposer: true });
    ensurePolling();
    focusComposer();
  }

  async function badge() {
    try {
      const data = await UI.api("/api/desk/copilot/schedules");
      if (data && Array.isArray(data.schedules)) {
        S.schedules = data.schedules;
        if (data.daemon !== undefined) S.daemon = data.daemon;
        if (data.mode) S.mode = data.mode;
        if (data.dry_run !== undefined) S.dryRun = !!data.dry_run;
        const n = armedSchedules().length;
        syncGlobalBadges();
        return n;
      }
    } catch (e) { /* ignore */ }
    return 0;
  }

  /* ------------------------------------------------------------------ Exports & Screen Registration */
  window.CopilotDock = {
    open: openDock,
    close: closeDock,
    toggle: toggleDock,
    ask: askDock,
  };

  const SCREEN_DEF = {
    id: "chat",
    label: "Atlas AI",
    icon: SPARK_CHAT_ICON,
    about: ABOUT,
    keywords: "atlas ai chat copilot claude schedule midnight pause launch ask",
    render,
    badge,
  };

  if (typeof UI.register === "function") {
    UI.register(SCREEN_DEF);
  } else {
    addEventListener("aib:live-synced", () => {
    loadCopilotState({ silent: true }).then(() => syncAllViews({ keepComposer: true })).catch(() => {});
  });

  window.SCREENS = window.SCREENS || [];
    window.SCREENS.push(SCREEN_DEF);
  }
})();
