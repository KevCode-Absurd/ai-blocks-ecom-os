/* Account history (#history): everything the ad accounts have done so far, for whoever takes the account on.
   Reads GET /api/desk/history (the last build's report.json); "Rebuild" posts /api/desk/history/build.
   The full report is a print-ready page (GET /api/desk/history/html) and a PDF (GET /api/desk/history/pdf).
   Built by core/engine/account_history.py from the brand's own warehouse: nothing here calls Meta or Google.
   Styles: screens/history.css (prefix hx-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5"/><path d="M9 13h7M9 17h5"/><path d="M9 9h2"/></svg>';
  const ABOUT = {
    title: "Account history",
    body: "What the ad accounts have done so far, and what could be better. A PDF for a new buyer or agency.",
  };
  const ok = (v) => v !== null && v !== undefined && Number.isFinite(+v);
  const money = (v) => (ok(v) ? fmt.inr(v) : "n/a");
  const moneyFull = (v) => (ok(v) ? fmt.inrFull(v) : "n/a");
  const x = (v) => (ok(v) ? (+v).toFixed(2) + "x" : "n/a");
  const pct = (v) => (ok(v) ? Math.round(v * 100) + "%" : "n/a");
  const pl = (v) => (ok(v) ? h("span", { class: v >= 0 ? "hx-pos" : "hx-neg" }, fmt.inrFull(v, { sign: true })) : h("span", { class: "muted" }, "n/a"));
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const mlabel = (m) => { const [y, mo] = String(m || "").split("-"); return mo ? `${MON[+mo - 1]} ${String(y).slice(2)}` : String(m || ""); };

  let ROOT = null, CTX = null, S = { data: null, busy: false };

  async function load(fresh = true) { S.data = await CTX.api("/api/desk/history", { fresh }); }

  async function rebuild() {
    if (S.busy) return;
    S.busy = true; draw();
    K.toast("Building the account history report…", "ok");
    try {
      const r = await CTX.api("/api/desk/history/build", { method: "POST", body: { ai: false } });
      if (!r.ok) throw new Error(r.error || "The report could not be built.");
      S.data = r.status || await CTX.api("/api/desk/history", { fresh: true });
      K.toast(r.pdf ? "Report built, PDF ready." : "Report built. Open the page and use Save as PDF.", "ok");
    } catch (e) { K.toast(e.message, "err"); }
    S.busy = false; draw();
  }

  function openPage() {
    const url = `${location.origin}/api/desk/history/html`;
    if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.open_window === "function") window.pywebview.api.open_window(url);
    else window.open(url, "_blank", "noopener");
  }

  async function downloadPdf() {
    const d = S.data || {};
    if (!d.has_pdf) {
      K.toast("No PDF yet. Use Save as PDF on the page.", "warn");
      openPage();
      return;
    }
    try {
      const app = window.pywebview && window.pywebview.api;
      if (app && typeof app.save_history_pdf === "function") {   // desktop app: the native Save dialog
        const res = await app.save_history_pdf();
        if (res && res.cancelled) return;
        if (!res || res.error) throw new Error((res && res.error) || "Could not save the PDF.");
        const act = res.path && typeof app.open_file === "function" ? { action: { label: "Open", onClick: () => app.open_file(res.path) } } : undefined;
        K.toast(`Saved ${res.filename || "the PDF"}`, "ok", act);
        return;
      }
      const resp = await fetch("/api/desk/history/pdf");
      if (!resp.ok) {
        let msg = `${resp.status} ${resp.statusText}`;
        try { const j = await resp.json(); if (j && j.error) msg = j.error; } catch (e) { /* not JSON */ }
        throw new Error(msg);
      }
      const blob = await resp.blob();
      const m = /filename="([^"]+)"/.exec(resp.headers.get("Content-Disposition") || "");
      const fname = (m && m[1]) || "account-history.pdf";
      const url = URL.createObjectURL(blob);
      const a = h("a", { href: url, download: fname, style: { display: "none" } });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      K.toast(`Downloaded ${fname}`, "ok");
    } catch (e) { K.toast(e.message || "Could not download the PDF.", "err"); }
  }

  function header(d) {
    const t = d.totals || {}, c = d.costs || {};
    const nums = [
      { id: "spend", label: "Spent on Meta", value: money(t.spend), sub: `${fmt.num(t.months || 0)} months` },
      { id: "roas", label: "ROAS", value: x(t.roas), sub: `${fmt.num(t.purchases || 0)} purchases` },
      c.known ? { id: "profit", label: "Profit after ads", value: moneyFull(t.profit), sub: `break-even ${x(c.breakeven_roas)}` } : null,
      { id: "ads", label: "Ads tried", value: fmt.num(t.ads || 0), sub: `${fmt.num(t.campaigns || 0)} campaigns` },
      { id: "findings", label: "Things to fix", value: fmt.num((d.findings || []).filter((f) => f.kind !== "data").length) },
    ].filter(Boolean);
    const built = d.built_at ? `Built ${fmt.date(d.built_at, { year: true })}` : "Built";
    return K.takeaway({
      id: "history", numbers: nums, editable: false,
      status: d.has_pdf ? `${built}, PDF ready` : `${built}, page only`,
      verdict: c.known ? (ok(t.profit) && t.profit < 0 ? "bad" : "good") : "neutral",
      action: { label: "Download PDF", onClick: downloadPdf },
      // Download PDF is the one action; Rebuild and Open page are secondary, in one ⋯ menu
      tools: [K.rowMenu([
        { label: S.busy ? "Building…" : "Rebuild", hint: "From the data already synced", disabled: S.busy || false, onClick: rebuild },
        { label: "Open page", hint: "The page the PDF is printed from", onClick: openPage },
      ], "More report actions")],
    });
  }

  function dayOneCard(d) {
    return K.card({ id: "day1", title: "Five things to know on day one", span: 12,
      help: "The report's front page, from the brand's own data.",
      body: h("ol", { class: "hx-list" }, (d.day_one || []).map((p, i) => h("li", null,
        h("span", { class: "hx-k" }, String(i + 1)),
        h("div", { class: "hx-ft" }, h("b", null, p.title), p.text ? K.help(p.text) : null)))) });
  }

  function findingsCard(d) {
    const fs = d.findings || [];
    return K.card({ id: "findings", title: "What could have been done better", span: 12,
      help: "Ranked by money: real losses first, then estimates.",
      body: fs.length ? h("ol", { class: "hx-list" }, fs.map((f, i) => h("li", null,
        h("span", { class: "hx-k" }, String(i + 1)),
        h("div", null, h("div", { class: "hx-ft" }, h("b", null, f.title), f.text ? K.help(f.text) : null, K.chip(f.area || "", "line"))),
        ok(f.at_stake) ? h("div", { class: "hx-st" }, pl(-Math.abs(f.at_stake)), h("small", null, "at stake")) : h("span"))))
        : h("p", { class: "muted" }, "Nothing stands out.") });
  }

  function monthsCard(d) {
    const ms = d.months || [];
    const known = (d.costs || {}).known;
    return K.card({ id: "months", title: known ? "Profit after ads by month" : "Spend by month", span: 8,
      help: known ? "Meta sales times that month's gross profit rate, minus ad spend." : "Ad spend each month.",
      body: (el) => {
        const box = h("div"); el.append(box);
        if (known) K.charts.vbars(box, ms.map((m) => ({ label: mlabel(m.month), value: m.profit, tone: ok(m.profit) && m.profit < 0 ? "neg" : "pos" })),
          { fmt: money, height: 200, label: "Profit after ads by month", labelCol: "Month", valueCol: "Profit after ads" });
        else K.charts.vbars(box, ms.map((m) => ({ label: mlabel(m.month), value: m.spend })),
          { fmt: money, height: 200, label: "Spend by month", labelCol: "Month", valueCol: "Spend" });
      } });
  }

  function stagesCard(d) {
    const rows = ((d.stages || {}).rows || []).filter((r) => ok(r.spend) && r.spend > 0);
    return K.card({ id: "stages", title: "Spend by funnel stage", span: 4,
      help: "Top: new people. Middle: warm. Bottom: visitors, carts and past buyers.",
      body: (el) => {
        const box = h("div"); el.append(box);
        if (!rows.length) { box.append(h("p", { class: "muted" }, "No stage data.")); return; }
        K.charts.donut(box, rows.map((r) => ({ name: r.label || r.stage, value: r.spend })), { center: pct(rows[0].share), sub: rows[0].stage, fmt: money, size: 132, label: "Spend by funnel stage" });
      } });
  }

  function groupCard(id, title, col, rows, key, help) {
    const known = (S.data.costs || {}).known;
    return K.card({ id, title, span: 6, help,
      body: rows && rows.length ? h("div", { class: "tw" }, h("table", { class: "t hx-t" },
        h("thead", null, h("tr", null, h("th", null, col), h("th", { class: "n" }, "Spend"), h("th", { class: "n" }, "Share"),
          h("th", { class: "n" }, "ROAS"), known ? h("th", { class: "n" }, "Profit") : null)),
        h("tbody", null, rows.map((r) => h("tr", null, h("td", null, r[key]), h("td", { class: "n" }, money(r.spend)), h("td", { class: "n" }, pct(r.share)),
          h("td", { class: "n" }, x(r.roas)), known ? h("td", { class: "n" }, pl(r.profit)) : null)))))
        : h("p", { class: "muted" }, "No data.") });
  }

  function previewCard() {
    return K.card({ id: "preview", title: "The full report", span: 12,
      help: "The page the PDF is printed from. Open page is in the ⋯ menu at the top.",
      body: h("iframe", { class: "hx-frame", src: `/api/desk/history/html?t=${encodeURIComponent((S.data || {}).built_at || "")}`, title: "Account history report", loading: "lazy" }) });
  }

  function draw() {
    if (!ROOT) return;
    const d = S.data || {};
    if (d.hidden) { K.emptyState(ROOT, { art: "calm", title: "Hidden for your role", hint: d.why }); return; }
    if (!d.built) {
      K.emptyState(ROOT, { art: "chart", title: S.busy ? "Building the report…" : "No account history report yet",
        hint: d.error || "Build it from the data already synced.",
        action: S.busy ? null : { label: "Build report", onClick: rebuild } });
      return;
    }
    if (!d.has_meta) {
      ROOT.replaceChildren(header(d));
      ROOT.append(h("div", null));
      const empty = K.emptyState(ROOT.lastChild, { art: "plug", title: "No Meta history yet", hint: "Connect Meta and sync, then rebuild.",
        action: { label: "Rebuild", onClick: rebuild } });
      if (K.setup) empty.append(K.setup.button("meta", { onDone: rebuild }));
      return;
    }
    ROOT.replaceChildren(header(d));
    // PRD 25: one main thing (day one); the detail tables and the full report one click away in a side panel
    const more = K.card({ id: "more", title: "More", span: 12, help: "Each opens in a side panel.",
      body: h("div", { style: { display: "flex", flexWrap: "wrap", gap: "8px 20px" } }, [
        ["Formats", () => groupCard("formats", "Formats", "Format", d.formats, "format", "Image, video, carousel and catalog ads, from each ad's creative or name.")],
        ["Audiences", () => groupCard("audiences", "Audiences", "Audience", d.audiences, "audience", "Who each ad set was shown to: broad, interest, lookalike, custom or past buyers.")],
        ["The full report", () => previewCard()],
      ].map(([label, make]) => K.details({ title: label, body: (b) => b.append(make()) }, label))) });
    K.layout(ROOT, "history", [dayOneCard(d), findingsCard(d), monthsCard(d), stagesCard(d), more]);
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try { await load(true); }
    catch (e) { K.emptyState(el, { art: "plug", title: "Could not load the account history", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } }); return; }
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "history", label: "Account history", icon: ICON, render, about: ABOUT.body,
    keywords: "account history handover handoff report pdf onboarding new buyer agency what worked funnel formats audiences top ads" });
})();
