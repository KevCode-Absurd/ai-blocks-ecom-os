/* Signals: can I trust the numbers Meta steers my money on?
   1. The health board: the score, a 100-point weight strip (each check's share, filled by what it earned), and one tile per
      check, failing first. A failing tile opens the matching fix. The money riding on tracking sits under it.
   2. Fix list: one ledger row per problem, worst first, with who fixes it. Opens a drawer with steps and a copyable ticket.
   3. Match quality per key event against the good band, browser vs server purchases, ad checks on live ads.
   4. Meta vs the store by month. 5. What Meta rewards now (failing facts first; the holding ones fold away).
   Reads GET /api/signals, /api/knowledge, /api/compliance. Nothing here writes: tickets are copied, never sent. */
(() => {
  "use strict";
  const { h, s, fmt, info, hover, tip } = window.UI;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12h3.5l2.5-6 4 12 2.5-6H21"/></svg>';
  const html = (x) => h("span", { html: x, style: { display: "contents" } });
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const P = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const G = { ok: P('<path d="m5 12.5 4.5 4.5L19 7.5"/>'), act: P('<path d="M7 7l10 10M17 7 7 17"/>'), watch: P('<circle cx="12" cy="12" r="1.6"/><path d="M3 12s3.5-6 9-6 9 6 9 6-3.5 6-9 6-9-6-9-6z"/>'), missing: P('<path d="M7 12h10"/>') };
  const STATUS = { ok: { c: "pos", w: "PASS" }, watch: { c: "hold", w: "WATCH" }, act: { c: "neg", w: "FAIL" }, missing: { c: "hold", w: "NO DATA" } };
  const ORDER = { act: 0, watch: 1, missing: 2, ok: 3 };
  const SEV = { high: { c: "neg", w: "HIGH" }, medium: { c: "hold", w: "MED" }, low: { c: "hold", w: "LOW" } };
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
  const dmy = (iso) => (iso ? fmt.date(String(iso).slice(0, 10)) : "—");
  const month = (m) => { const [y, mm] = String(m).split("-"); return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+mm - 1] + " " + y.slice(2); };
  const fixFor = (sig, part) => (sig.problems || []).find((p) => (PART_FIX[part.id] || []).some((re) => re.test(p.id)));

  function whoChip(who) {
    const w = WHO[who] || WHO.agent;
    return h("span", { class: "sg-who" }, html(w.i), w.w);
  }
  function card(title, tipText, ...kids) {
    return h("section", { class: "card" }, h("div", { class: "card-h" }, h("h2", null, title), tipText ? info(tipText) : null, h("span", { class: "grow" })), ...kids);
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

  /* ------------------------------------------------------------------ 1. the health board */
  function board(sig, comp) {
    const score = Math.round(sig.score || 0);
    const parts = (sig.parts || []).slice().sort((a, b) => (ORDER[a.status] ?? 2) - (ORDER[b.status] ?? 2) || b.max - a.max);
    const fails = parts.filter((p) => p.status === "act"), watch = parts.filter((p) => p.status === "watch");
    const tone = score >= 80 ? "pos" : score >= 60 ? "mid" : "neg";
    const word = score >= 80 ? "Healthy" : score >= 60 ? "Needs work" : "Broken";
    const m = sig.money || {};
    const take = fails.length
      ? `${fails.length} check${fails.length > 1 ? "s" : ""} fail${fails.length > 1 ? "" : "s"}: ${fails.map((p) => p.label.toLowerCase()).join(", ")}. They bend where ${fmt.inr(m.spend_30d)} a month goes.`
      : watch.length ? `Nothing fails. ${watch.length} to watch; ${fmt.inr(m.spend_30d)} a month rides on this tracking.` : `Every check passes. ${fmt.inr(m.spend_30d)} a month rides on clean tracking.`;
    const gate = { PASS: ["pos", "Scaling allowed"], WARN: ["hold", "Scale with care"], BLOCK_SCALE: ["neg", "Scaling blocked"] }[sig.status] || ["hold", sig.status || "—"];

    // a 100-point strip: each check gets its weight, filled by what it earned
    const strip = h("div", { class: "sg-strip", role: "img", "aria-label": `Score ${score} of 100. ` + parts.map((p) => `${p.label} ${Math.round(p.score * 10) / 10} of ${p.max}`).join(", ") },
      (sig.parts || []).map((p) => {
        const seg = h("span", { class: ["sg-seg", "st-" + p.status], style: { flexGrow: String(p.max) } }, h("i", { style: { width: (p.max ? (p.score / p.max) * 100 : 0).toFixed(1) + "%" } }));
        hover(seg, () => tip.rows(p.label, [{ value: `${Math.round(p.score * 10) / 10} / ${p.max}`, color: `var(--${p.status === "ok" ? "pos" : p.status === "act" ? "neg" : "neutral"})`, name: p.value || "" }]));
        return seg;
      }));

    const tiles = h("div", { class: "sg-board", role: "list" }, parts.map((p) => {
      const st = STATUS[p.status] || STATUS.missing;
      const fix = p.status !== "ok" ? fixFor(sig, p) : null;
      const t = h(fix ? "button" : "div", { class: ["sg-tile", "st-" + p.status, fix && "click"], role: fix ? null : "listitem", type: fix ? "button" : null, tabindex: fix ? null : "0",
        "aria-label": `${p.label}: ${st.w}, ${p.value || ""}, ${Math.round(p.score)} of ${p.max} points${fix ? ". Open the fix" : ""}` },
        h("span", { class: "sg-tile-h" }, h("span", { class: "sg-glyph" }, html(G[p.status] || G.missing)), h("b", { class: "sg-st" }, st.w), h("span", { class: "grow" }), fix ? h("span", { class: "sg-tile-go" }, "Fix", html(CHEV)) : h("span", { class: "sg-pts num" }, `${Math.round(p.score * 10) / 10}/${p.max}`)),
        h("span", { class: "sg-tile-l" }, p.label),
        h("span", { class: "sg-tile-v num" }, p.value || "—"),
        h("i", { class: "sg-tile-bar", "aria-hidden": "true" }, h("i", { style: { width: (p.max ? (p.score / p.max) * 100 : 0).toFixed(1) + "%" } })));
      hover(t, () => tip.rows(p.label, [{ value: `${Math.round(p.score * 10) / 10} / ${p.max} points`, color: `var(--${p.status === "ok" ? "pos" : p.status === "act" ? "neg" : "neutral"})`, name: fix ? "open the fix" : "" }]));
      if (fix) t.addEventListener("click", () => openProblem(fix));
      return t;
    }));

    const blocked = comp && comp.money ? comp.money.spend_7d_block : null;
    const cell = (label, v, cls, tipText, sub) => h("div", { class: ["sg-k", cls] }, h("span", { class: "sg-k-l" }, label, info(tipText)), h("b", { class: "num" }, v), sub ? h("small", null, sub) : null);
    return h("section", { class: "card sg-hero", "aria-label": "Tracking health" },
      h("div", { class: "sg-hero-l" },
        h("span", { class: "sg-eyebrow" }, "Tracking health", info("Pixel, server events, deduplication, match quality, server counts, test sites, Meta against the store, reconciled totals and freshness. Each check counts by its weight; the strip shows where the points went.")),
        h("div", { class: ["sg-score", tone] }, h("b", { class: "num" }, String(score)), h("span", null, "/100"), h("em", null, word)),
        h("p", { class: "sg-take" }, take),
        strip,
        h("div", { class: "sg-hero-tags" }, h("span", { class: ["pill", gate[0]] }, gate[1]),
          sig.freshness && sig.freshness.signal_pulled ? h("span", { class: "pill line num" }, "pulled " + dmy(sig.freshness.signal_pulled)) : null)),
      h("div", { class: "sg-hero-r" }, tiles,
        h("div", { class: "sg-ks" },
          cell("Spend steered", fmt.inr(m.spend_30d), "", "Ad spend in the last 30 days. Meta spends it on the buyers its tracking sees, so every problem here bends where it goes.", "last 30 days"),
          cell("Meta over-claimed", fmt.inr(m.over_claim || 0), (m.over_claim || 0) > 0 ? "neg" : "pos", "Rupees Meta credited above what the store actually sold, summed over the months it happened. Zero means Meta never claimed more than the till.", (m.over_claim || 0) > 0 ? "above the store" : "never above the store"),
          cell("On blocked ads", ok(blocked) ? fmt.inr(blocked) : "—", blocked > 0 ? "neg" : blocked === 0 ? "pos" : "", "Spend in the last 7 days on live ads the ad check blocks (banned claims, offers with no live sale, insecure links).",
            comp ? `7 days · ${comp.counts.BLOCK} of ${comp.checked} ads` : null))));
  }

  /* ------------------------------------------------------------------ 2. the fix list */
  function ticketText(p) {
    const lines = [p.title, "", p.fix.what, ...(p.detail ? ["", p.detail] : []), "", ...p.fix.how.map((x, i) => `${i + 1}. ${x}`),
      "", `Who: ${(WHO[p.fix.who] || WHO.agent).w}`, `Source: ${p.source.file || ""}${p.source.date ? " (" + p.source.date + ")" : ""}`];
    return lines.join("\n");
  }
  function openProblem(p) {
    const sev = SEV[p.severity] || SEV.low;
    window.UI.drawer({
      title: p.title, sub: `${p.source.file || ""}${p.source.date ? " · " + p.source.date : ""}`,
      tags: [{ label: sev.w === "MED" ? "Medium" : sev.w[0] + sev.w.slice(1).toLowerCase(), kind: sev.c }, { label: (WHO[p.fix.who] || WHO.agent).w + " fixes it", kind: "line" }],
      body(el) {
        if (ok(p.money) && p.money) el.append(h("div", { class: "dr-say neg num" }, fmt.inrFull(p.money) + " at stake"));
        el.append(h("div", { class: "dr-sec" }, h("h3", null, "The fix"), h("p", { class: "sg-what" }, p.fix.what)));
        if (p.detail) el.append(h("div", { class: "dr-sec" }, h("h3", null, "What we see"), h("p", { class: "sg-detail" }, p.detail)));
        el.append(h("div", { class: "dr-sec" }, h("h3", null, "Steps"), h("ol", { class: "sg-steps" }, p.fix.how.map((x) => h("li", null, x)))));
        if (p.source.connector) el.append(h("p", { class: "dr-full" }, p.source.connector));
        const b = h("button", { type: "button", class: "btn primary sm" }, html(COPY), "Copy ticket");
        b.addEventListener("click", async () => {
          try { await navigator.clipboard.writeText(ticketText(p)); window.UI.toast("Copied. Paste it to your developer."); }
          catch (e) { window.UI.toast("Could not copy here. Select the steps instead.", "warn"); }
        });
        el.append(h("div", { class: "sg-dr-foot" }, b, p.fix.ticket_ready ? h("span", { class: "pill pos" }, html(window.UI.icons.check), "Ready to hand over") : h("span", { class: "pill hold" }, "Needs your answer first")));
      },
    });
  }
  function fixList(sig) {
    const P2 = sig.problems || [];
    const counts = ["high", "medium", "low"].map((k) => [k, P2.filter((p) => p.severity === k).length]).filter(([, n]) => n);
    const c = h("section", { class: "card sg-fixc" },
      h("div", { class: "card-h" }, h("h2", null, "Fix list", h("span", { class: "n num" }, String(P2.length))),
        info("Each problem the checks found, worst first, with who fixes it. Open one for the steps and copy it as a ticket. The agent never changes tracking settings itself."),
        h("span", { class: "grow" }), counts.map(([k, n]) => h("span", { class: "sg-cnt num" }, h("i", { class: "sev-" + k }), `${n} ${SEV[k].w.toLowerCase()}`))));
    if (!P2.length) { c.append(h("div", { class: "sg-allgood" }, html(G.ok), h("b", null, "Nothing to fix"), h("span", null, "Every tracking check passes."))); return c; }
    const ol = h("ol", { class: "sg-fixes" });
    for (const p of P2) {
      const sev = SEV[p.severity] || SEV.low;
      const row = h("li", null, h("button", { type: "button", class: ["sg-fix", "sev-" + p.severity], "aria-label": `${sev.w}: ${p.title}. ${(WHO[p.fix.who] || WHO.agent).w} fixes it. Open` },
        h("b", { class: "sg-sev" }, sev.w),
        h("span", { class: "sg-fix-m" }, h("span", { class: "sg-fix-t" }, p.title), h("span", { class: "sg-fix-w" }, p.fix.what)),
        ok(p.money) && p.money ? h("b", { class: "sg-fix-mo num neg-t" }, fmt.inr(p.money)) : h("span"),
        whoChip(p.fix.who),
        h("span", { class: "sg-fix-n num" }, `${p.fix.how.length} steps`, p.fix.ticket_ready ? h("span", { class: "sg-ready", title: "Ticket ready to hand over" }, html(G.ok)) : null),
        h("span", { class: "sg-chev" }, html(CHEV))));
      row.firstChild.addEventListener("click", () => openProblem(p));
      ol.append(row);
    }
    c.append(ol);
    return c;
  }

  /* ------------------------------------------------------------------ 3a. match quality per event */
  function emqChart(sig) {
    const bands = sig.emq_bands || [];
    const wrap = h("div", { class: "sg-emq" });
    const rows = sig.events.filter((e) => ok(e.emq));
    for (const e of sig.events) {
      const v = ok(e.emq) ? +e.emq : null;
      const tone = v === null ? "hold" : v >= 8 ? "pos" : v >= 6 ? "mid" : "neg";
      const row = h("div", { class: "sg-emq-r", tabindex: "0", "aria-label": `${e.event}: ${v === null ? "no data" : v + " of 10, " + e.band}` },
        h("span", { class: "sg-emq-l" }, e.event),
        h("span", { class: "sg-emq-t" }, bands.map((b) => h("i", { class: "band b-" + b.label.toLowerCase(), style: { left: b.from * 10 + "%", width: (b.to - b.from) * 10 + "%" } })),
          v !== null ? h("i", { class: ["bar", tone], style: { width: v * 10 + "%" } }) : null),
        h("b", { class: ["num", tone === "pos" ? "pos-t" : tone === "neg" ? "neg-t" : ""] }, v === null ? "—" : v.toFixed(1)));
      hover(row, () => [h("div", { class: "t-h" }, e.event + (e.band ? " · " + e.band : "")),
        ...Object.entries(e.keys || {}).map(([k, p]) => h("div", { class: "t-r" }, h("i", { style: { background: (+p || 0) >= 50 ? "var(--pos)" : "var(--neg)" } }), h("b", null, ok(p) ? Math.round(p) + "%" : "—"), h("span", null, k.replace("_", " ")))),
        ok(e.server_coverage_pct) ? h("div", { class: "t-p" }, `Server sends ${Math.round(e.server_coverage_pct)}% of browser events`) : null]);
      wrap.append(row);
    }
    wrap.append(h("div", { class: "sg-emq-ax", "aria-hidden": "true" }, h("span"), h("span", { class: "sg-emq-ticks" },
      [0, 6, 8, 10].map((t) => h("i", { style: { left: t * 10 + "%" } }, String(t)))), h("span")));
    const c = card("Match quality", "How well Meta can tie each event to a real person, 0 to 10. Under 6 is weak; 8 and up is great. The shaded bands are weak, good and great. Hover a row for the customer keys sent.");
    const btn = tableToggle(c, wrap, () => ({ cols: [{ label: "Event" }, { label: "Score", n: true }, { label: "Band" }, { label: "Server share", n: true }, { label: "Deduplicated", n: true }],
      rows: sig.events.map((e) => [e.event, ok(e.emq) ? e.emq : "—", e.band || "—", ok(e.server_coverage_pct) ? e.server_coverage_pct + "%" : "—", ok(e.dedupe_pct) ? e.dedupe_pct + "%" : "—"]) }));
    c.querySelector(".card-h").append(btn);
    c.append(wrap);
    if (!rows.length) c.append(h("p", { class: "muted" }, "No match quality pulled yet."));
    return c;
  }

  /* ------------------------------------------------------------------ 3b. browser vs server */
  function sourceDonut(sig) {
    const S = sig.sources || {};
    const srv = +S.server || 0, brw = +S.browser || 0, tot = srv + brw;
    const c = card("Purchase events", "Purchases Meta received in the last 28 days from the browser (pixel) and from the server (Conversions API). Set up and deduplicated, there should be about one server event per browser event.");
    if (!tot) { c.append(h("p", { class: "muted" }, "No event counts pulled yet.")); return c; }
    const ratio = S.server_per_browser;
    const bad = ok(ratio) && (ratio >= 1.6 || ratio < 0.75);
    const max = Math.max(srv, brw, 1);
    const bar = (k, v, cls) => {
      const r = h("div", { class: "sg-src-r", tabindex: "0", "aria-label": `${k}: ${fmt.num(v)}` }, h("span", null, k), h("span", { class: "sg-src-t" }, h("i", { class: cls, style: { width: (v / max) * 100 + "%" } })), h("b", { class: "num" }, fmt.num(v)));
      hover(r, () => tip.rows(k, [{ value: fmt.num(v), color: "var(--text)", name: fmt.pct(v / tot) + " of events" }]));
      return r;
    };
    c.append(h("div", { class: "sg-src" },
      h("div", { class: ["sg-ratio", bad ? "bad" : "good"] }, h("b", { class: "num" }, ok(ratio) ? (+ratio).toFixed(1) + "×" : "—"), h("span", null, "server per browser"),
        h("em", null, html(bad ? G.act : G.ok), bad ? "should be about 1×" : "about 1×, as it should be")),
      bar("Server", srv, "srv"), bar("Browser", brw, "brw"),
      h("div", { class: "sg-src-goal", "aria-hidden": "true" }, h("span"), h("span", { class: "sg-src-t" }, h("i", { style: { left: (brw / max) * 100 + "%" } })), h("span", { class: "num" }, "1× line")),
      S.changed_on ? h("p", { class: "sg-src-n num" }, "Changed " + dmy(S.changed_on)) : null));
    return c;
  }

  /* ------------------------------------------------------------------ 3c. ad checks */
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
              h("span", { class: ["pill", a.verdict === "BLOCK" ? "neg" : "hold"] }, a.verdict === "BLOCK" ? "Blocked" : "Warn")),
            a.text ? h("p", { class: "sg-ad-copy" }, mark(a.text, (fs.find((f) => f.field === "primary_text" && f.match) || {}).match)) : null,
            h("ul", { class: "sg-ad-f" }, fs.map((f) => h("li", { class: f.status.toLowerCase() },
              h("span", { class: "sg-ad-why" }, f.match ? h("code", null, f.match) : null, f.reason),
              f.rewrite ? h("span", { class: "sg-ad-fix" }, html(window.UI.icons.arrow), f.rewrite) : null)))));
        }
      },
    });
  }
  function adChecks(comp) {
    const C = comp.counts || { PASS: 0, WARN: 0, BLOCK: 0 };
    const tot = (C.PASS + C.WARN + C.BLOCK) || 1;
    const c = card("Ad checks", "Every ad that spent in the last 7 days, run through Meta's advertising standards, the brand's banned claims, the sales calendar (offers only during a confirmed sale) and the landing page.");
    // one square per ad: a glanceable grid, blocked first
    const sq = h("div", { class: "sg-ads", role: "img", "aria-label": `${C.PASS} pass, ${C.WARN} warn, ${C.BLOCK} blocked` },
      [["BLOCK", "neg"], ["WARN", "hold"], ["PASS", "pos"]].flatMap(([k, cls]) => Array.from({ length: C[k] || 0 }, () => h("i", { class: cls }))));
    c.append(h("div", { class: "sg-cc" },
      h("div", { class: "sg-cc-n" }, h("b", { class: ["num", C.BLOCK ? "neg-t" : "pos-t"] }, String(C.BLOCK)), h("span", null, `blocked of ${tot}`)), sq),
      h("div", { class: "sg-cc-k" }, h("span", null, h("i", { class: "neg" }), `${C.BLOCK} blocked`), h("span", null, h("i", { class: "hold" }), `${C.WARN} warn`), h("span", null, h("i", { class: "pos" }), `${C.PASS} pass`)));
    if (comp.top_reasons && comp.top_reasons.length) {
      c.append(h("ul", { class: "sg-reasons" }, comp.top_reasons.slice(0, 3).map((r) => h("li", null, h("span", null, REASON[r.check] || r.check.replace(/^brand |^policy |^landing |^api /, "")), h("b", { class: "num" }, `${r.ads} ads`)))));
    }
    if (comp.flagged && comp.flagged.length) {
      const b = h("button", { type: "button", class: "btn primary sm" }, `See ${comp.flagged.length} flagged`, html(window.UI.icons.arrow));
      b.addEventListener("click", () => openAds(comp));
      c.append(h("div", { class: "sg-cc-foot" }, b, comp.no_copy ? h("span", { class: "muted num" }, `${comp.no_copy} without copy`) : null));
    } else c.append(h("p", { class: "sg-allgood-s" }, html(G.ok), "Every live ad passes."));
    return c;
  }

  /* ------------------------------------------------------------------ 4. Meta vs store by month */
  function gapChart(sig) {
    const M = (sig.months || []).slice(-13);
    const c = card("Meta says vs store", "Each bar is what Meta credited to ads as a share of everything the store sold that month. Under the line is normal (not every sale comes from Meta). Over the line means Meta claims more than the till took.");
    if (!M.length) { c.append(h("p", { class: "muted" }, "No monthly comparison yet.")); return c; }
    const holder = h("div", { class: "sg-gap" });
    const H = 200, L = 40, B = 26, T = 14;
    const share = M.map((m) => (m.store_sales ? m.meta_value / m.store_sales : 0));
    const top = Math.max(1.2, ...share) * 1.05;
    const Y = (v) => T + (H - T - B) * (1 - v / top);
    let lastW = 0;
    function draw() {
      const W = Math.max(300, Math.round(holder.clientWidth || 640));
      if (W === lastW) return;
      lastW = W;
      const bw = Math.min(24, ((W - L) / M.length) * 0.6);
      const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "sg-gap-svg", role: "img", "aria-label": "Meta-credited sales as a share of store sales by month" });
      for (const t of [0, 0.5, 1]) {
        svg.append(s("line", { class: t === 1 ? "sg-store-line" : "gridline", x1: L, x2: W, y1: Y(t), y2: Y(t) }),
          s("text", { class: "tick", x: L - 8, y: Y(t) + 4, "text-anchor": "end" }, Math.round(t * 100) + "%"));
      }
      svg.append(s("text", { class: "sg-store-l", x: W - 2, y: Y(1) - 7, "text-anchor": "end" }, "Store = 100%"));
      const every = Math.ceil(M.length / Math.max(2, Math.floor(W / 70)));
      M.forEach((m, i) => {
        const x = L + ((W - L) / M.length) * (i + 0.5);
        const v = share[i], over = v > 1;
        const y0 = Y(0), y1 = Y(Math.min(v, top));
        const r = Math.max(0, Math.min(3, (y0 - y1) / 2));
        const bar = s("path", { class: ["sg-gbar", over ? "over" : "under"].join(" "),
          d: `M${x - bw / 2},${y0}V${y1 + r}a${r},${r} 0 0 1 ${r},${-r}h${bw - 2 * r}a${r},${r} 0 0 1 ${r},${r}V${y0}Z`, tabindex: "0",
          "aria-label": `${month(m.month)}: Meta ${fmt.inr(m.meta_value)}, store ${fmt.inr(m.store_sales)}` });
        hover(bar, () => tip.rows(month(m.month), [{ value: fmt.inr(m.meta_value), color: over ? "var(--neg)" : "var(--c2)", name: "Meta says" },
          { value: fmt.inr(m.store_sales), color: "var(--text)", name: "store sold", rule: true },
          { value: fmt.pct(v), color: "transparent", name: `of store sales · ${m.meta_orders} of ${m.store_orders} orders` }]));
        svg.append(bar);
        if (i % every === 0 || i === M.length - 1) svg.append(s("text", { class: "tick", x, y: H - 6, "text-anchor": "middle" }, month(m.month)));
      });
      holder.replaceChildren(svg);
    }
    requestAnimationFrame(draw);
    if (window.ResizeObserver) new ResizeObserver(() => draw()).observe(holder);
    const overN = M.filter((m) => m.over_claim > 0).length;
    const avg = share.reduce((a, b) => a + b, 0) / share.length;
    c.querySelector(".card-h").append(h("span", { class: "sg-gap-avg num" }, `Meta claims ${fmt.pct(avg)} of store sales`),
      overN ? h("span", { class: "pill neg num" }, `${overN} month${overN > 1 ? "s" : ""} over`) : h("span", { class: "pill pos" }, html(window.UI.icons.check), "Never over"),
      tableToggle(c, holder, () => ({ cols: [{ label: "Month" }, { label: "Meta says", n: true }, { label: "Store", n: true }, { label: "Gap", n: true }, { label: "Orders Meta / store", n: true }],
        rows: (sig.months || []).map((m) => [month(m.month), fmt.inrFull(m.meta_value), fmt.inrFull(m.store_sales), ok(m.gap_pct) ? (m.gap_pct > 0 ? "+" : "") + m.gap_pct + "%" : "—", `${m.meta_orders} / ${m.store_orders}`]) })));
    c.append(holder);
    return c;
  }

  /* ------------------------------------------------------------------ 5. what Meta rewards now */
  function factTiles(k) {
    const F = (k.facts || []).slice().sort((a, b) => (ORDER[a.status] ?? 2) - (ORDER[b.status] ?? 2));
    const tile = (f) => {
      const st = STATUS[f.status] || STATUS.missing;
      const fresh = ok(f.freshness_days) ? (f.freshness_days <= 1 ? "today" : f.freshness_days < 60 ? f.freshness_days + "d" : Math.round(f.freshness_days / 30) + "mo") : null;
      const why = [f.why, f.source ? `Source: ${f.source}${f.date ? " (" + f.date + ")" : ""}` : null, f.card ? `Card ${f.card}` : null, f.rule ? `Rule ${f.rule}` : null].filter(Boolean).join(". ");
      return h("article", { class: ["sg-fact", "st-" + f.status], role: "listitem" },
        h("header", null, h("span", { class: "sg-glyph" }, html(G[f.status] || G.missing)), h("b", { class: "sg-st" }, st.w), h("span", { class: "grow" }),
          fresh ? h("span", { class: ["sg-fresh", "num", f.freshness_days > 365 && "old"], title: "Since the source was last checked" }, fresh) : null, info(why, { label: "Why and source" })),
        window.UI.why(h("p", { class: "sg-fact-t" }, f.fact), { id: f.rule || f.card || null, label: f.rule ? `Rule ${f.rule}` : null, what: f.brand_check, why: f.why }),
        h("p", { class: "sg-fact-b num" }, f.brand_check));
    };
    const live = F.filter((f) => f.status !== "ok"), fine = F.filter((f) => f.status === "ok");
    const grid = h("div", { class: "sg-facts", role: "list" }, live.map(tile));
    const c = h("section", { class: "card sg-factc" },
      h("div", { class: "card-h" }, h("h2", null, "What Meta rewards now"),
        info("The facts the agent works by, from Meta's own docs and the playbook cards, each checked against this brand's own numbers. The (i) on a tile says why it matters and where it comes from."),
        h("span", { class: "grow" }), ["act", "watch", "ok"].map((s2) => k.counts && k.counts[s2] ? h("span", { class: "sg-cnt num" }, h("i", { class: "st-" + s2 }), `${k.counts[s2]} ${STATUS[s2].w.toLowerCase()}`) : null),
        k.api && k.api.pinned ? h("span", { class: "pill line num", title: k.api.reason || "" }, `API ${k.api.pinned}`) : null),
      grid);
    if (fine.length) {
      const more = h("details", { class: "sg-more" }, h("summary", null, h("span", { class: "sg-glyph st-ok" }, html(G.ok)), `${fine.length} holding`), h("div", { class: "sg-facts", role: "list" }, fine.map(tile)));
      c.append(more);
    }
    return c;
  }

  /* ------------------------------------------------------------------ refresh plan and attribution */
  function openRefresh(sig) {
    window.UI.drawer({
      title: "Refresh tracking data", sub: "What the agent reads from Meta, read-only",
      body(el) {
        el.append(h("ol", { class: "sg-calls" }, (sig.refresh || []).map((r) => h("li", null,
          h("div", null, h("code", null, r.tool), h("span", { class: "pill line" }, r.every)),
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
    return h("div", { class: "sg-foot" },
      chip("Meta data to", dmy(F.meta_to)), chip("Orders to", dmy(F.orders_to)), chip("Tracking pulled", dmy(F.signal_pulled)),
      A.length ? h("span", { class: "sg-chip" }, h("span", null, "Attribution"), h("b", null, A.map((a) => `${a.label} (${a.adsets})`).join(", ")),
        info("The attribution window live ad sets count results with. The agent decides on 7-day click; 1-day view credit is shown, not trusted.")) : null,
      h("span", { class: "grow" }), b);
  }

  /* ------------------------------------------------------------------ screen */
  async function render(el, ctx) {
    const api = (ctx && ctx.api) || window.UI.api;
    el.classList.add("sg");
    window.UI.skeleton(el, ["big", "row", "row"]);
    const again = (p) => api(p).catch(() => new Promise((r) => setTimeout(r, 400)).then(() => api(p))); // one retry: a busy console server can drop a call at boot
    const [sR, kR, cR] = await Promise.allSettled([again("/api/signals"), again("/api/knowledge"), again("/api/compliance")]);
    if (sR.status !== "fulfilled") { window.UI.empty(el, { title: "Could not load signals", hint: sR.reason && sR.reason.message, icon: "error" }); return; }
    const sig = sR.value, kn = kR.status === "fulfilled" ? kR.value : null, comp = cR.status === "fulfilled" ? cR.value : null;
    el.replaceChildren(
      board(sig, comp),
      fixList(sig),
      h("div", { class: "sg-row3" }, emqChart(sig), sourceDonut(sig), comp ? adChecks(comp) : card("Ad checks", null, h("p", { class: "muted" }, "Ad checks did not load."))),
      gapChart(sig),
      kn ? factTiles(kn) : h("p", { class: "muted" }, "Meta facts did not load."),
      footRow(sig));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "signals", label: "Signals", icon: ICON, render,
    badge: async (ctx) => {
      const d = await ((ctx && ctx.api) || window.UI.api)("/api/signals");
      return (d.problems || []).filter((p) => p.severity === "high").length || null;
    },
  });
})();
