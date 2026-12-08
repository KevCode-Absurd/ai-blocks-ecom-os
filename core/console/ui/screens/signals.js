/* Signals: can I trust the numbers Meta steers my money on?
   Linear direction (28 Nov): the metric header (tracking score, checks failing, fixes open, server per browser, purchase
   match quality; one status label = the scaling gate; "Top fix"), then cards the person can move or hide (K.layout "signals"):
     checks   one row per check, failing first: status dot + word, value, points earned of its weight; a failing row opens its fix
     money    what rides on the tracking: spend steered, Meta over-claimed, spend on blocked ads
     fixes    one ledger row per problem, worst first, with who fixes it; a drawer with steps and a copyable ticket
     emq      match quality per key event against the weak / good / great bands
     events   browser vs server purchases and the 1x line
     ads      ad checks on live ads (one square per ad), the flagged ads in a drawer
     gap      Meta-credited sales as a share of store sales by month (bars, the 100% line)
     heat     Meta's share of store sales and orders, month by month (heat strip)
     hosts    where purchase events came from (the live site vs test sites)
     facts    what Meta rewards now (failing first; the holding ones fold away), dense rows with (i)
   Reads GET /api/signals, /api/knowledge, /api/compliance. Nothing here writes: tickets are copied, never sent. */
(() => {
  "use strict";
  const { h, fmt, hover, tip } = window.UI;
  const K = window.K;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12h3.5l2.5-6 4 12 2.5-6H21"/></svg>';
  const html = (x) => h("span", { html: x, style: { display: "contents" } });
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const P = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const G = { ok: P('<path d="m5 12.5 4.5 4.5L19 7.5"/>'), act: P('<path d="M7 7l10 10M17 7 7 17"/>') };
  const STATUS = { ok: { c: "pos", w: "Pass" }, watch: { c: "hold", w: "Watch" }, act: { c: "neg", w: "Fail" }, missing: { c: "hold", w: "No data" } };
  const ORDER = { act: 0, watch: 1, missing: 2, ok: 3 };
  const SEV = { high: { c: "neg", w: "High" }, medium: { c: "hold", w: "Medium" }, low: { c: "hold", w: "Low" } };
  const WHO = {
    developer: { w: "Developer", i: P('<path d="m8 7-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14"/>') },
    owner: { w: "You", i: P('<circle cx="12" cy="8.5" r="3.8"/><path d="M4.5 20a7.5 7.5 0 0 1 15 0"/>') },
    agent: { w: "Agent", i: P('<rect x="5" y="8" width="14" height="11" rx="3.5"/><path d="M12 4.5V8M9.5 13h.01M14.5 13h.01M9.5 16.2h5"/>') },
  };
  /* which fix belongs to which check (pack check ids, the same for every brand) */
  const PART_FIX = { server_sanity: [/^server_/], test_sites: [/^test_site/], emq: [/^emq_/], meta_vs_store: [/^share_/, /over_claim/], dedupe: [/dedupe/], pixel: [/pixel/], server: [/^server_missing|capi/], freshness: [/fresh|stale/], reconcile: [/reconcile/] };
  const COPY = P('<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 4H6a2 2 0 0 0-2 2v10"/>');
  const REFRESH = P('<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/>');
  const SHIELD = P('<path d="M12 3 5 6v5.5c0 4.4 3 7.9 7 9.5 4-1.6 7-5.1 7-9.5V6z"/><path d="m9 12 2.2 2.2L15.5 10"/>');
  const CHEV = P('<path d="m9 6 6 6-6 6"/>');
  const REASON = { "brand banned claim": "Banned claim", "landing https": "Link not https", "brand offer is live": "Offer with no live sale",
    "brand offer depth": "Offer deeper than the sale", "brand offer wording": "Say “up to”", "landing domain": "Link off the store domain",
    "landing url": "No landing page", "brand free-gift is live": "Gift with no live sale", "brand free-gift condition": "Gift with no condition",
    "landing offer match": "Page lacks the offer" };
  const ABOUT = "Can you trust the numbers Meta spends your money on? Pixel, server events, deduplication, match quality, test sites, "
    + "Meta against the store, reconciled totals and freshness, each scored by its weight out of 100. Fixes are tickets you copy; the agent never changes tracking itself.";
  const dmy = (iso) => (iso ? fmt.date(String(iso).slice(0, 10)) : "—");
  const month = (m) => { const [y, mm] = String(m).split("-"); return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+mm - 1] + " " + y.slice(2); };
  const fixFor = (sig, part) => (sig.problems || []).find((p) => (PART_FIX[part.id] || []).some((re) => re.test(p.id)));
  const pts = (v) => String(Math.round(v * 10) / 10);
  /** status dot + word (the only colour is the 7px dot) */
  const stDot = (status, word) => h("span", { class: ["sg-sd", "st-" + status] }, h("i", { "aria-hidden": "true" }), word);

  function whoChip(who) {
    const w = WHO[who] || WHO.agent;
    return h("span", { class: "sg-who" }, html(w.i), w.w);
  }
  function tableToggle(host, chartEl, mk) {
    const btn = h("button", { type: "button", class: "tbl-btn", "aria-pressed": "false" }, "Table");
    let tv = null;
    btn.addEventListener("click", () => {
      const on = btn.getAttribute("aria-pressed") !== "true";
      btn.setAttribute("aria-pressed", String(on));
      chartEl.hidden = on;
      if (on) { const { cols, rows } = mk(); tv = h("div", { class: "tview" }, h("table", { class: "t" },
        h("thead", null, h("tr", null, cols.map((c) => h("th", { class: c.n ? "n" : null }, c.label)))),
        h("tbody", null, rows.map((r) => h("tr", null, r.map((v, i) => h("td", { class: cols[i].n ? "n" : null }, v))))))); host.append(tv); }
      else if (tv) { tv.remove(); tv = null; }
    });
    return btn;
  }

  /* ------------------------------------------------------------------ metric header */
  function header(sig, comp) {
    const score = Math.round(sig.score || 0);
    const parts = sig.parts || [], fails = parts.filter((p) => p.status === "act");
    const P2 = sig.problems || [], high = P2.filter((p) => p.severity === "high");
    const gate = { PASS: ["good", "Scaling allowed"], WARN: ["attention", "Scale with care"], BLOCK_SCALE: ["bad", "Scaling blocked"] }[sig.status] || ["neutral", sig.status || "—"];
    const pur = (sig.events || []).find((e) => e.event === "Purchase") || {};
    const S = sig.sources || {}, m = sig.money || {};
    const word = score >= 80 ? "Healthy" : score >= 60 ? "Needs work" : "Broken";
    const top = P2[0];
    return K.takeaway({
      verdict: gate[0], status: gate[1],
      say: fails.length ? `${fails.length} check${fails.length > 1 ? "s" : ""} fail: ${fails.map((p) => p.label.toLowerCase()).join(", ")}. They bend where ${fmt.inr(m.spend_30d)} a month goes.`
        : `Every check passes. ${fmt.inr(m.spend_30d)} a month rides on this tracking.`,
      numbers: [
        { id: "sg-score", label: "Tracking score", num: score, fmt: (v) => String(Math.round(v)), sub: `/100 · ${word}`,
          help: "Each check counts by its weight; together they add up to 100. The Checks card shows where the points went." },
        { id: "sg-fail", label: "Checks failing", value: `${fails.length}/${parts.length}`, sub: `${parts.filter((p) => p.status === "watch").length} to watch` },
        { id: "sg-fix", label: "Fixes open", value: String(P2.length), sub: high.length ? `${high.length} high` : "none high" },
        { id: "sg-spb", label: "Server per browser", value: ok(S.server_per_browser) ? (+S.server_per_browser).toFixed(1) + "×" : "—", sub: "should be ~1×",
          help: "Purchases Meta gets from your server (Conversions API) for each one from the browser pixel. Set up and deduplicated, it is about 1×. 2× means Meta sees every purchase twice." },
        { id: "sg-emq", label: "Purchase match", value: ok(pur.emq) ? (+pur.emq).toFixed(1) : "—", sub: pur.band ? `/10 · ${pur.band}` : "/10",
          help: "How well Meta can tie a purchase to a real person, 0 to 10. Under 6 is weak; 8 and up is great." },
      ],
      notes: comp && comp.counts && comp.counts.BLOCK ? [`${comp.counts.BLOCK} live ads blocked by the ad check`] : [],
      action: top ? { label: "Top fix", onClick: () => openProblem(top) } : null,
    });
  }

  /* ------------------------------------------------------------------ checks: one row per check, failing first */
  function checksCard(sig) {
    const score = Math.round(sig.score || 0);
    const parts = (sig.parts || []).slice().sort((a, b) => (ORDER[a.status] ?? 2) - (ORDER[b.status] ?? 2) || b.max - a.max);
    // a 100-point strip: each check gets its weight, filled by what it earned
    const strip = h("div", { class: "sg-strip", role: "img", "aria-label": `Score ${score} of 100. ` + parts.map((p) => `${p.label} ${pts(p.score)} of ${p.max}`).join(", ") },
      (sig.parts || []).map((p) => {
        const seg = h("span", { class: ["sg-seg", "st-" + p.status], style: { flexGrow: String(p.max) } }, h("i", { style: { width: (p.max ? (p.score / p.max) * 100 : 0).toFixed(1) + "%" } }));
        hover(seg, () => tip.rows(p.label, [{ value: `${pts(p.score)} / ${p.max}`, color: `var(--${p.status === "ok" ? "pos" : p.status === "act" ? "neg" : "neutral"})`, name: p.value || "" }]));
        return seg;
      }));
    const list = h("div", { class: "sg-checks", role: "list" }, parts.map((p) => {
      const st = STATUS[p.status] || STATUS.missing;
      const fix = p.status !== "ok" ? fixFor(sig, p) : null;
      const row = h(fix ? "button" : "div", { class: ["sg-ck", "st-" + p.status, fix && "click"], type: fix ? "button" : null, role: fix ? null : "listitem", tabindex: fix ? null : "0",
        "aria-label": `${p.label}: ${st.w}, ${p.value || ""}, ${Math.round(p.score)} of ${p.max} points${fix ? ". Open the fix" : ""}` },
        stDot(p.status, st.w),
        h("span", { class: "sg-ck-l" }, p.label),
        h("span", { class: "sg-ck-v" }, p.value || "—"),
        h("span", { class: "sg-ck-b", "aria-hidden": "true" }, h("i", { style: { width: (p.max ? (p.score / p.max) * 100 : 0).toFixed(1) + "%" } })),
        h("span", { class: "sg-ck-p num" }, `${pts(p.score)}/${p.max}`),
        fix ? h("span", { class: "sg-ck-go" }, "Fix", html(CHEV)) : h("span", { class: "sg-ck-go" }));
      hover(row, () => tip.rows(p.label, [{ value: `${pts(p.score)} / ${p.max} points`, color: `var(--${p.status === "ok" ? "pos" : p.status === "act" ? "neg" : "neutral"})`, name: fix ? "open the fix" : p.value || "" }]));
      if (fix) row.addEventListener("click", () => openProblem(fix));
      return row;
    }));
    const n = (k) => parts.filter((p) => p.status === k).length;
    return K.card({ id: "checks", title: "Checks", span: 8, hero: true, sub: `${score}/100 · ${n("act")} fail · ${n("watch")} watch · ${n("ok")} pass`,
      help: "Pixel, server events, deduplication, match quality, server counts, test sites, Meta against the store, reconciled totals and freshness. Each check counts by its weight; the strip shows where the 100 points went. A failing check opens its fix.",
      body: (b) => b.append(strip, list) });
  }

  function moneyCard(sig, comp) {
    const m = sig.money || {}, blocked = comp && comp.money ? comp.money.spend_7d_block : null;
    const box = h("div");
    const card = K.card({ id: "money", title: "What rides on it", span: 4, body: box,
      help: "Meta spends on the buyers its tracking sees, so every tracking problem bends where this money goes." });
    box.append(K.stats([
      { label: "Spend steered", value: fmt.inr(m.spend_30d), sub: "last 30 days", help: "Ad spend in the last 30 days." },
      { label: "Meta over-claimed", value: fmt.inr(m.over_claim || 0), sub: (m.over_claim || 0) > 0 ? "above the store" : "never above the store",
        help: "Rupees Meta credited above what the store actually sold, summed over the months it happened." },
      { label: "On blocked ads", value: ok(blocked) ? fmt.inr(blocked) : "—", sub: comp ? `7 days · ${comp.counts.BLOCK} of ${comp.checked} ads` : null,
        help: "Spend in the last 7 days on live ads the ad check blocks (banned claims, offers with no live sale, insecure links)." },
      { label: "Test-site events", value: sig.test_sites && ok(sig.test_sites.share) ? fmt.pct(sig.test_sites.share) : "—", sub: sig.test_sites ? `${fmt.num(sig.test_sites.events)} of ${fmt.num(sig.test_sites.total)}` : null,
        help: "Purchase events that came from staging or local sites, not the live store." },
    ]));
    const S = sig.sources || {};
    if (+S.server || +S.browser) {
      const v = h("div", { class: "sg-mini" });
      K.charts.donut(v, [{ name: "Server", value: +S.server || 0, color: "var(--c1)" }, { name: "Browser", value: +S.browser || 0, color: "var(--s4)" }],
        { center: ok(S.server_per_browser) ? (+S.server_per_browser).toFixed(1) + "×" : "—", sub: "ratio", fmt: (x) => fmt.num(x), size: 104, label: "Purchase events by source, 28 days" });
      box.append(v);
    }
    return card;
  }

  /* ------------------------------------------------------------------ the fix list */
  function ticketText(p) {
    const lines = [p.title, "", p.fix.what, ...(p.detail ? ["", p.detail] : []), "", ...p.fix.how.map((x, i) => `${i + 1}. ${x}`),
      "", `Who: ${(WHO[p.fix.who] || WHO.agent).w}`, `Source: ${p.source.file || ""}${p.source.date ? " (" + p.source.date + ")" : ""}`];
    return lines.join("\n");
  }
  function openProblem(p) {
    const sev = SEV[p.severity] || SEV.low;
    window.UI.drawer({
      title: p.title, sub: `${p.source.file || ""}${p.source.date ? " · " + p.source.date : ""}`,
      tags: [{ label: sev.w, kind: sev.c }, { label: (WHO[p.fix.who] || WHO.agent).w + " fixes it", kind: "line" }],
      body(el) {
        if (ok(p.money) && p.money) el.append(h("div", { class: "dr-say num" }, fmt.inrFull(p.money) + " at stake"));
        el.append(h("div", { class: "dr-sec" }, h("h3", null, "The fix"), h("p", { class: "sg-what" }, p.fix.what)));
        if (p.detail) el.append(h("div", { class: "dr-sec" }, h("h3", null, "What we see"), h("p", { class: "sg-detail" }, p.detail)));
        el.append(h("div", { class: "dr-sec" }, h("h3", null, "Steps"), h("ol", { class: "sg-steps" }, p.fix.how.map((x) => h("li", null, x)))));
        if (p.source.connector) el.append(h("p", { class: "dr-full" }, p.source.connector));
        const b = h("button", { type: "button", class: "btn primary sm" }, html(COPY), "Copy ticket");
        b.addEventListener("click", async () => {
          try { await navigator.clipboard.writeText(ticketText(p)); window.UI.toast("Copied. Paste it to your developer."); }
          catch (e) { window.UI.toast("Could not copy here. Select the steps instead.", "warn"); }
        });
        el.append(h("div", { class: "sg-dr-foot" }, b, p.fix.ticket_ready ? K.chip("Ready to hand over", "good") : K.chip("Needs your answer first", "neutral")));
      },
    });
  }
  function fixCard(sig) {
    const P2 = sig.problems || [];
    const counts = ["high", "medium", "low"].map((k) => [k, P2.filter((p) => p.severity === k).length]).filter(([, n]) => n);
    const body = h("div");
    if (!P2.length) K.emptyState(body, { art: "calm", title: "Nothing to fix" });
    else body.append(h("ol", { class: "sg-fixes" }, P2.map((p) => {
      const sev = SEV[p.severity] || SEV.low;
      const b = h("button", { type: "button", class: ["sg-fix", "sev-" + p.severity], "aria-label": `${sev.w}: ${p.title}. ${(WHO[p.fix.who] || WHO.agent).w} fixes it. Open` },
        h("span", { class: ["sg-sd", "sev-" + p.severity] }, h("i", { "aria-hidden": "true" }), sev.w),
        h("span", { class: "sg-fix-t" }, p.title),
        ok(p.money) && p.money ? h("b", { class: "sg-fix-mo num" }, fmt.inr(p.money)) : h("span"),
        whoChip(p.fix.who),
        h("span", { class: "sg-fix-n num" }, `${p.fix.how.length} steps`, p.fix.ticket_ready ? h("span", { class: "sg-ready", title: "Ticket ready to hand over" }, html(G.ok)) : null),
        h("span", { class: "sg-chev" }, html(CHEV)));
      K.tip(b.querySelector(".sg-fix-t"), p.fix.what);
      b.addEventListener("click", () => openProblem(p));
      return h("li", null, b);
    })));
    return K.card({ id: "fixes", title: "Fix list", span: 12, sub: counts.map(([k, n]) => `${n} ${SEV[k].w.toLowerCase()}`).join(" · ") || null, body,
      help: "Each problem the checks found, worst first, with who fixes it. Hover a title for the fix in one line; open it for the steps and copy it as a ticket. The agent never changes tracking settings itself." });
  }

  /* ------------------------------------------------------------------ match quality per event */
  function emqCard(sig) {
    const bands = sig.emq_bands || [];
    const wrap = h("div", { class: "sg-emq" });
    const rows = (sig.events || []).filter((e) => ok(e.emq));
    for (const e of sig.events || []) {
      const v = ok(e.emq) ? +e.emq : null;
      const tone = v === null ? "hold" : v >= 8 ? "pos" : v >= 6 ? "mid" : "neg";
      const row = h("div", { class: "sg-emq-r", tabindex: "0", "aria-label": `${e.event}: ${v === null ? "no data" : v + " of 10, " + e.band}` },
        h("span", { class: "sg-emq-l" }, e.event),
        h("span", { class: "sg-emq-t" }, bands.map((b) => h("i", { class: "band b-" + b.label.toLowerCase(), style: { left: b.from * 10 + "%", width: (b.to - b.from) * 10 + "%" } })),
          v !== null ? h("i", { class: ["bar", tone], style: { width: v * 10 + "%" } }) : null),
        h("b", { class: "num" }, v === null ? "—" : v.toFixed(1)));
      hover(row, () => [h("div", { class: "t-h" }, e.event + (e.band ? " · " + e.band : "")),
        ...Object.entries(e.keys || {}).map(([k, p]) => h("div", { class: "t-r" }, h("i", { style: { background: (+p || 0) >= 50 ? "var(--pos)" : "var(--neg)" } }), h("b", null, ok(p) ? Math.round(p) + "%" : "—"), h("span", null, k.replace("_", " ")))),
        ok(e.server_coverage_pct) ? h("div", { class: "t-p" }, `Server sends ${Math.round(e.server_coverage_pct)}% of browser events`) : null]);
      wrap.append(row);
    }
    wrap.append(h("div", { class: "sg-emq-ax", "aria-hidden": "true" }, h("span"), h("span", { class: "sg-emq-ticks" },
      [0, 6, 8, 10].map((t) => h("i", { style: { left: t * 10 + "%" } }, String(t)))), h("span")));
    const card = K.card({ id: "emq", title: "Match quality", span: 4, sub: "0 to 10",
      help: "How well Meta can tie each event to a real person, 0 to 10. Under 6 is weak; 8 and up is great. The shaded bands are weak, good and great. Hover a row for the customer keys sent." });
    const body = card.querySelector(".k-body");
    const btn = tableToggle(body, wrap, () => ({ cols: [{ label: "Event" }, { label: "Score", n: true }, { label: "Band" }, { label: "Server share", n: true }, { label: "Deduplicated", n: true }],
      rows: (sig.events || []).map((e) => [e.event, ok(e.emq) ? e.emq : "—", e.band || "—", ok(e.server_coverage_pct) ? e.server_coverage_pct + "%" : "—", ok(e.dedupe_pct) ? e.dedupe_pct + "%" : "—"]) }));
    card.querySelector(".card-h").append(btn);
    if (!rows.length) K.emptyState(body, { art: "plug", title: "No match quality pulled yet" });
    else body.append(wrap);
    return card;
  }

  /* ------------------------------------------------------------------ browser vs server */
  function eventsCard(sig) {
    const S = sig.sources || {};
    const srv = +S.server || 0, brw = +S.browser || 0, tot = srv + brw;
    const card = K.card({ id: "events", title: "Purchase events", span: 4, sub: S.from ? `${dmy(S.from)} – ${dmy(S.to)}` : null,
      help: "Purchases Meta received from the browser (pixel) and from the server (Conversions API). Set up and deduplicated, there should be about one server event per browser event. The dashed line is 1×." });
    const body = card.querySelector(".k-body");
    if (!tot) { K.emptyState(body, { art: "plug", title: "No event counts pulled yet" }); return card; }
    const ratio = S.server_per_browser;
    const bad = ok(ratio) && (ratio >= 1.6 || ratio < 0.75);
    const max = Math.max(srv, brw, 1);
    const bar = (k, v, cls) => {
      const r = h("div", { class: "sg-src-r", tabindex: "0", "aria-label": `${k}: ${fmt.num(v)}` }, h("span", null, k), h("span", { class: "sg-src-t" }, h("i", { class: cls, style: { width: (v / max) * 100 + "%" } })), h("b", { class: "num" }, fmt.num(v)));
      hover(r, () => tip.rows(k, [{ value: fmt.num(v), color: "var(--text)", name: fmt.pct(v / tot) + " of events" }]));
      return r;
    };
    body.append(h("div", { class: "sg-src" },
      h("div", { class: "sg-ratio" }, h("b", { class: "num" }, ok(ratio) ? (+ratio).toFixed(1) + "×" : "—"),
        h("span", { class: "sg-ratio-s" }, h("i", { class: bad ? "dn" : "up", "aria-hidden": "true" }, bad ? "▼" : "▲"), bad ? "should be about 1×" : "about 1×")),
      bar("Server", srv, "srv"), bar("Browser", brw, "brw"),
      h("div", { class: "sg-src-goal", "aria-hidden": "true" }, h("span"), h("span", { class: "sg-src-t" }, h("i", { style: { left: (brw / max) * 100 + "%" } })), h("span", { class: "num" }, "1×")),
      S.changed_on ? h("p", { class: "sg-src-n num" }, "Changed " + dmy(S.changed_on)) : null));
    return card;
  }

  /* ------------------------------------------------------------------ ad checks */
  function mark(text, m) {
    if (!m) return text;
    const i = text.toLowerCase().indexOf(String(m).toLowerCase());
    return i < 0 ? text : [text.slice(0, i), h("mark", null, text.slice(i, i + m.length)), text.slice(i + m.length)];
  }
  function openAds(comp) {
    window.UI.drawer({
      title: `${comp.flagged.length} ads to fix`, sub: `Checked ${comp.checked} live ads · ${dmy(comp.checked_for)}`,
      tags: [{ label: `${comp.counts.BLOCK} blocked`, kind: "neg" }, { label: `${comp.counts.WARN} warned`, kind: "hold" }],
      width: "min(560px, 100vw)",
      body(el) {
        for (const a of comp.flagged) {
          const seen = new Set();
          const fs = a.findings.filter((f) => { const k = f.check + "|" + f.reason; if (seen.has(k)) return false; seen.add(k); return true; });
          el.append(h("article", { class: ["sg-ad", a.verdict.toLowerCase()] },
            h("header", null, a.thumbnail ? h("img", { src: a.thumbnail, alt: "", loading: "lazy", referrerpolicy: "no-referrer", onerror: (e) => e.target.replaceWith(h("span", { class: "sg-ad-ph", html: SHIELD })) }) : h("span", { class: "sg-ad-ph", html: SHIELD }),
              h("div", { class: "sg-ad-t" }, h("b", null, a.ad_name), h("span", { class: "num" }, `${a.format || ""} · ${fmt.inr(a.spend_7d)} in 7 days`)),
              stDot(a.verdict === "BLOCK" ? "act" : "watch", a.verdict === "BLOCK" ? "Blocked" : "Warn")),
            a.text ? h("p", { class: "sg-ad-copy" }, mark(a.text, (fs.find((f) => f.field === "primary_text" && f.match) || {}).match)) : null,
            h("ul", { class: "sg-ad-f" }, fs.map((f) => h("li", { class: f.status.toLowerCase() },
              h("span", { class: "sg-ad-why" }, f.match ? h("code", null, f.match) : null, f.reason),
              f.rewrite ? h("span", { class: "sg-ad-fix" }, html(window.UI.icons.arrow), f.rewrite) : null)))));
        }
      },
    });
  }
  function adsCard(comp) {
    const card = K.card({ id: "ads", title: "Ad checks", span: 4,
      help: "Every ad that spent in the last 7 days, run through Meta's advertising standards, the brand's banned claims, the sales calendar (offers only during a confirmed sale) and the landing page. One square per ad." });
    const body = card.querySelector(".k-body");
    if (!comp) { K.emptyState(body, { art: "search", title: "Ad checks did not load" }); return card; }
    const C = comp.counts || { PASS: 0, WARN: 0, BLOCK: 0 };
    const tot = (C.PASS + C.WARN + C.BLOCK) || 1;
    card.querySelector(".card-h h2").after(h("span", { class: "k-sub" }, `${C.BLOCK} of ${tot} blocked`));
    const sq = h("div", { class: "sg-ads", role: "img", "aria-label": `${C.PASS} pass, ${C.WARN} warn, ${C.BLOCK} blocked` },
      [["BLOCK", "neg"], ["WARN", "hold"], ["PASS", "pos"]].flatMap(([k, cls]) => Array.from({ length: C[k] || 0 }, () => h("i", { class: cls }))));
    body.append(sq,
      h("div", { class: "sg-cc-k" }, h("span", null, h("i", { class: "neg" }), `${C.BLOCK} blocked`), h("span", null, h("i", { class: "hold" }), `${C.WARN} warn`), h("span", null, h("i", { class: "pos" }), `${C.PASS} pass`)));
    if (comp.top_reasons && comp.top_reasons.length) {
      const rs = comp.top_reasons.slice(0, 4).map((r) => ({ label: REASON[r.check] || r.check.replace(/^brand |^policy |^landing |^api /, ""), value: r.ads }));
      const bx = h("div", { class: "sg-rs" });
      K.charts.bars(bx, rs, { fmt: (v) => `${fmt.num(v)} ads`, labelCol: "Reason", valueCol: "Ads", label: "Top reasons ads are flagged" });
      body.append(bx);
    }
    if (comp.flagged && comp.flagged.length) {
      const b = h("button", { type: "button", class: "btn line sm" }, `See ${comp.flagged.length} flagged`, html(window.UI.icons.arrow));
      b.addEventListener("click", () => openAds(comp));
      body.append(h("div", { class: "sg-cc-foot" }, b, comp.no_copy ? h("span", { class: "k-sub num" }, `${comp.no_copy} without copy`) : null));
    }
    return card;
  }

  /* ------------------------------------------------------------------ Meta vs store by month */
  function gapCard(sig) {
    const M = (sig.months || []).slice(-13);
    const box = h("div");
    const share = M.map((m) => (m.store_sales ? m.meta_value / m.store_sales : 0));
    const overN = M.filter((m) => m.over_claim > 0).length;
    const avg = share.length ? share.reduce((a, b) => a + b, 0) / share.length : null;
    const card = K.card({ id: "gap", title: "Meta says vs store", span: 8, body: box,
      sub: M.length ? `avg ${fmt.pct(avg).replace(/\.\d+%/, "%")} · ${overN ? `${overN} month${overN > 1 ? "s" : ""} over` : "never over"}` : null,
      help: "Each bar is what Meta credited to ads as a share of everything the store sold that month. Under the 100% line is normal (not every sale comes from Meta). A red bar means Meta claimed more than the till took." });
    if (!M.length) { K.emptyState(box, { art: "chart", title: "No monthly comparison yet" }); return card; }
    K.charts.vbars(box, M.map((m, i) => ({ label: month(m.month), value: share[i], tone: share[i] > 1 ? "neg" : null,
      note: `Meta ${fmt.inr(m.meta_value)} · store ${fmt.inr(m.store_sales)} · ${m.meta_orders} of ${m.store_orders} orders` })),
    { fmt: (v) => Math.round(v * 100) + "%", mark: { value: 1, label: "Store = 100%" }, height: 220, labelCol: "Month", valueCol: "Meta ÷ store", label: "Meta-credited sales as a share of store sales by month" });
    return card;
  }

  function heatCard(sig) {
    const M = sig.months || [];
    const box = h("div");
    const card = K.card({ id: "heat", title: "Meta's share by month", span: 12, body: box, sub: M.length ? `${M.length} months` : null,
      help: "How much of the store Meta claims, month by month: its share of sales (rupees) and of orders. Darker claims more. A sudden jump with no change in ads usually means a tracking change, not better ads." });
    if (!M.length) { K.emptyState(box, { art: "chart", title: "No monthly comparison yet" }); return card; }
    const sales = M.map((m) => (m.store_sales ? m.meta_value / m.store_sales : null));
    const orders = M.map((m) => (ok(m.order_share_pct) ? m.order_share_pct / 100 : m.store_orders ? m.meta_orders / m.store_orders : null));
    K.charts.heatmap(box, { rows: ["Share of sales", "Share of orders"], cols: M.map((m) => month(m.month)), values: [sales, orders],
      notes: [M.map((m) => `Meta ${fmt.inr(m.meta_value)} of ${fmt.inr(m.store_sales)}`), M.map((m) => `${m.meta_orders} of ${m.store_orders} orders`)] },
    { fmt: (v) => Math.round(v * 100) + "%", rowLabel: "Meta ÷ store", name: "Meta's share", diverging: false, label: "Meta's share of store sales and orders by month" });
    return card;
  }

  function hostsCard(sig) {
    const T = sig.test_sites || {}, box = h("div");
    const card = K.card({ id: "hosts", title: "Where purchases fire", span: 4, body: box, sub: T.days ? `${T.days} days` : null,
      help: "Purchase events by the site that sent them. Anything other than the live store (staging, localhost) is a test purchase Meta counts as real and learns from." });
    const hosts = Object.entries(T.hosts || {});
    if (!ok(T.total) || !T.total) { K.emptyState(box, { art: "plug", title: "No event hosts pulled yet" }); return card; }
    K.charts.donut(box, [{ name: "Live store", value: T.total - (T.events || 0), color: "var(--c2)" }, ...hosts.map(([k, v]) => ({ name: k, value: v, color: "var(--neg)" }))],
      { center: fmt.pct(T.share || 0).replace(/(\.\d)\d*%/, "$1%"), sub: "test sites", fmt: (v) => fmt.num(v), size: 108, label: "Purchase events by sending site" });
    return card;
  }

  /* ------------------------------------------------------------------ what Meta rewards now */
  function factsCard(k) {
    const card = K.card({ id: "facts", title: "What Meta rewards now", span: 12,
      help: "The facts the agent works by, from Meta's own docs and the playbook cards, each checked against this brand's own numbers. The (i) on a row says why it matters and where it comes from.",
      sub: k && k.counts ? ["act", "watch", "ok"].filter((s2) => k.counts[s2]).map((s2) => `${k.counts[s2]} ${STATUS[s2].w.toLowerCase()}`).join(" · ") : null,
      tools: k && k.api && k.api.pinned ? [K.chip(`API ${k.api.pinned}`, "line")] : null });
    const body = card.querySelector(".k-body");
    if (!k) { K.emptyState(body, { art: "search", title: "Meta facts did not load" }); return card; }
    const F = (k.facts || []).slice().sort((a, b) => (ORDER[a.status] ?? 2) - (ORDER[b.status] ?? 2));
    const row = (f) => {
      const st = STATUS[f.status] || STATUS.missing;
      const fresh = ok(f.freshness_days) ? (f.freshness_days <= 1 ? "today" : f.freshness_days < 60 ? f.freshness_days + "d" : Math.round(f.freshness_days / 30) + "mo") : "";
      const why = [f.why, f.source ? `Source: ${f.source}${f.date ? " (" + f.date + ")" : ""}` : null, f.card ? `Card ${f.card}` : null, f.rule ? `Rule ${f.rule}` : null].filter(Boolean).join(". ");
      return h("div", { class: ["sg-fact", "st-" + f.status], role: "listitem" },
        stDot(f.status, st.w),
        window.UI.why(h("span", { class: "sg-fact-t" }, f.fact), { id: f.rule || f.card || null, label: f.rule ? `Rule ${f.rule}` : null, what: f.brand_check, why: f.why }),
        h("span", { class: "sg-fact-b" }, f.brand_check || ""),
        h("span", { class: ["sg-fresh", "num", f.freshness_days > 365 && "old"], title: fresh ? "Since the source was last checked" : null }, fresh),
        K.help({ title: f.fact, body: why }));
    };
    const live = F.filter((f) => f.status !== "ok"), fine = F.filter((f) => f.status === "ok");
    body.append(h("div", { class: "sg-facts", role: "list" }, live.map(row)));
    if (fine.length) body.append(h("details", { class: "sg-more" }, h("summary", null, `${fine.length} holding`), h("div", { class: "sg-facts", role: "list" }, fine.map(row))));
    return card;
  }

  /* ------------------------------------------------------------------ refresh plan and attribution */
  function openRefresh(sig) {
    window.UI.drawer({
      title: "Refresh tracking data", sub: "What the agent reads from Meta, read-only",
      body(el) {
        el.append(h("ol", { class: "sg-calls" }, (sig.refresh || []).map((r) => h("li", null,
          h("div", null, h("code", null, r.tool), K.chip(r.every, "line")),
          h("p", null, r.why), h("p", { class: "dr-full" }, Object.entries(r.args || {}).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join("  "))))));
      },
    });
  }
  function footRow(sig) {
    const A = sig.attribution || [];
    const F = sig.freshness || {};
    const chip = (label, v) => h("span", { class: "sg-chip" }, h("span", null, label), h("b", { class: "num" }, v));
    const b = h("button", { type: "button", class: "btn line sm" }, html(REFRESH), "Refresh plan");
    b.addEventListener("click", () => openRefresh(sig));
    let att = null;
    if (A.length) { att = h("span", { class: "sg-chip" }, h("span", null, "Attribution"), h("b", null, A.map((a) => `${a.label} (${a.adsets})`).join(", ")));
      K.tip(att, "The attribution window live ad sets count results with. The agent decides on 7-day click; 1-day view credit is shown, not trusted."); }
    return h("div", { class: "sg-foot" },
      chip("Meta data to", dmy(F.meta_to)), chip("Orders to", dmy(F.orders_to)), chip("Tracking pulled", dmy(F.signal_pulled)), att,
      h("span", { class: "grow" }), b);
  }

  /* ------------------------------------------------------------------ screen */
  async function render(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    el.classList.add("sg");
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    const again = (p) => api(p).catch(() => new Promise((r) => setTimeout(r, 400)).then(() => api(p))); // one retry: a busy console server can drop a call at boot
    const [sR, kR, cR] = await Promise.allSettled([again("/api/signals"), again("/api/knowledge"), again("/api/compliance")]);
    if (sR.status !== "fulfilled") { K.emptyState(el, { art: "plug", title: "Could not load signals", action: { label: "Try again", onClick: () => render(el, ctx) } }); return; }
    const sig = sR.value, kn = kR.status === "fulfilled" ? kR.value : null, comp = cR.status === "fulfilled" ? cR.value : null;
    el.replaceChildren(header(sig, comp));
    K.layout(el, "signals", [checksCard(sig), moneyCard(sig, comp), fixCard(sig), emqCard(sig), eventsCard(sig), adsCard(comp),
      gapCard(sig), hostsCard(sig), heatCard(sig), factsCard(kn)]);
    el.append(footRow(sig));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "signals", label: "Signals", icon: ICON, render, about: ABOUT,
    badge: async (ctx) => {
      const d = await ((ctx && ctx.api) || window.UI.api)("/api/signals");
      return (d.problems || []).filter((p) => p.severity === "high").length || null;
    },
  });
})();
