/* Data: what is in the brand's warehouse, and how fresh is it? Read only.
   1. The pipeline strip: each source (Meta insights, Meta activity log, store orders, store daily totals, the COGS
      sheet, the gold price) with the last day loaded and how it arrives. A grey-amber dot means older than it should be.
   2. Left: every table and view, by schema, with its row count and newest day. Right: the first 200 rows of the one
      you pick, a filter (one column or all), a sort on any column, and a CSV download of the same rows.
   The browser only names a table; the server checks the name against the warehouse's own list and runs one SELECT.
   Reads GET /api/data, /api/data/table and /api/data/csv. #data/<schema.table> opens a table directly. */
(() => {
  "use strict";
  const { h, fmt, info } = window.UI;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><ellipse cx="12" cy="6" rx="7.5" ry="2.8"/><path d="M4.5 6v6c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8V6"/><path d="M4.5 12v6c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8v-6"/></svg>';
  const KEY = "aib-data-table";
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const isNum = (t) => /INT|DOUBLE|DECIMAL|FLOAT|REAL|NUMERIC/i.test(t || "");

  function render(el, ctx) {
    el.classList.add("dx");
    window.UI.skeleton(el, ["tile", "tile", "tile", "big"]);
    return ctx.api("/api/data").then((d) => draw(el, d, ctx), (e) => window.UI.empty(el, { title: "Could not read the warehouse", hint: e.message, icon: "error" }));
  }

  function dot(stale, label) {
    return h("i", { class: ["dx-dot", stale ? "stale" : "ok"], role: "img", "aria-label": stale ? `older than it should be (${label})` : "fresh" });
  }

  function draw(el, d, ctx) {
    const api = ctx.api;
    const byId = new Map(d.tables.map((t) => [t.id, t]));
    let cur = decodeURIComponent((ctx.params && ctx.params[0]) || "") || window.UI.store.get(KEY) || "main.meta_daily_insights";
    if (!byId.has(cur)) cur = (d.tables.find((t) => t.schema === "main") || d.tables[0] || {}).id;

    /* ------------------------------------------------------------ 1. the pipeline strip */
    const staleN = d.pipeline.filter((p) => p.stale).length;
    const strip = h("section", { class: "card dx-pipe", "aria-label": "Pipeline" },
      h("div", { class: "card-h" }, h("h2", null, "Pipeline"),
        info("Each source the agent reads, the last day it holds, and how it gets here. A dot turns amber when a source is older than it should be: two days for daily sources, a week for the gold price, a month for the cost sheet."),
        h("span", { class: "grow" }),
        h("span", { class: "dx-sub num" }, d.last_sync && d.last_sync.finished ? `last sync ${String(d.last_sync.finished).replace("T", " ").slice(0, 16)}${d.last_sync.mode ? ` (${d.last_sync.mode})` : ""}` : "no sync yet"),
        h("span", { class: ["dx-sub", staleN && "warn"] }, staleN ? `${staleN} behind` : "all fresh")),
      h("ol", { class: "dx-src" }, d.pipeline.map((p) => {
        const body = [h("span", { class: "dx-src-n" }, dot(p.stale, p.label), p.name),
          h("b", { class: "dx-src-d num" }, p.newest ? p.label : "nothing yet"),
          h("span", { class: "dx-src-h" }, p.how),
          p.rows ? h("span", { class: "dx-src-r num" }, `${fmt.num(p.rows)} ${p.id === "cogs" ? "SKUs" : "rows"}`) : null];
        return h("li", { class: p.stale ? "stale" : null },
          p.table && byId.has(p.table) ? h("button", { type: "button", class: "dx-src-b", title: `Open ${p.table}`, onclick: () => pick(p.table) }, body) : h("div", { class: "dx-src-b static" }, body));
      })));

    /* ------------------------------------------------------------ 2. left: tables by schema */
    const find = h("input", { type: "search", class: "field dx-find", placeholder: "Find a table", "aria-label": "Find a table" });
    const list = h("div", { class: "dx-list", role: "list" });
    function paintList() {
      const q = find.value.trim().toLowerCase();
      list.replaceChildren();
      for (const sc of d.schemas) {
        const ts = d.tables.filter((t) => t.schema === sc.schema && (!q || t.name.toLowerCase().includes(q)));
        if (!ts.length) continue;
        list.append(h("div", { class: "dx-sch" }, h("b", null, sc.schema), h("span", null, sc.note), h("span", { class: "num" }, String(ts.length))));
        for (const t of ts) {
          list.append(h("button", { type: "button", role: "listitem", class: ["dx-t", t.id === cur && "on"], "aria-current": t.id === cur ? "true" : null, onclick: () => pick(t.id) },
            h("span", { class: "dx-t-n" }, t.name, t.type === "view" ? h("small", null, "view") : null),
            h("span", { class: "dx-t-r num" }, t.rows === null ? "—" : fmt.num(t.rows)),
            h("span", { class: ["dx-t-f", "num", t.stale && "stale"] }, t.newest ? [dot(t.stale, t.label), t.label] : h("span", { class: "muted" }, "no dates"))));
        }
      }
      if (!list.children.length) list.append(h("p", { class: "dx-none" }, "No table matches."));
    }
    find.addEventListener("input", paintList);
    const left = h("section", { class: "card dx-left", "aria-label": "Tables" },
      h("div", { class: "card-h" }, h("h2", null, "Tables", h("span", { class: "n num" }, String(d.tables.length))),
        info("main holds the clean tables the agent reads; safe holds totals with no order rows; raw is each source as it was loaded; raw_staging is the loader's scratch copy. The date is the newest day in the table.")),
      find, list);

    /* ------------------------------------------------------------ 3. right: the rows */
    const right = h("section", { class: "card dx-right", "aria-label": "Rows" });
    let st = { col: "", q: "", sort: "", desc: false };
    let token = 0;
    async function load() {
      const t = byId.get(cur);
      if (!t) { window.UI.empty(right, { title: "Pick a table" }); return; }
      const my = ++token;
      right.classList.add("busy");
      let r;
      try { r = await api("/api/data/table?" + qs({ name: cur, col: st.col, q: st.q, sort: st.sort, desc: st.desc ? "1" : "" })); }
      catch (e) { if (my === token) window.UI.empty(right, { title: "Could not read this table", hint: e.message, icon: "error" }); return; }
      finally { right.classList.remove("busy"); }
      if (my !== token) return;
      paintRows(t, r);
    }
    function paintRows(t, r) {
      const colSel = h("select", { class: "field dx-col", "aria-label": "Filter which column" },
        h("option", { value: "" }, "Any column"), r.columns.map((c) => h("option", { value: c.name, selected: c.name === st.col || null }, c.name)));
      const qIn = h("input", { type: "search", class: "field dx-q", placeholder: "Filter rows", value: st.q, "aria-label": "Filter rows" });
      let qt = 0;
      qIn.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { st.q = qIn.value.trim(); load(); }, 250); });
      colSel.addEventListener("change", () => { st.col = colSel.value; if (st.q) load(); });
      const csv = h("a", { class: "btn line sm", href: "/api/data/csv?" + qs({ name: cur, col: st.col, q: st.q, sort: st.sort, desc: st.desc ? "1" : "" }), download: `${r.id}.csv` }, "Download CSV");
      const head = h("div", { class: "card-h" },
        h("h2", null, h("span", { class: "muted" }, r.schema + "."), r.name),
        h("span", { class: "dx-sub num" }, `${fmt.num(r.total)} rows${st.q ? " match" : ""}${r.total > r.shown ? ` · first ${r.shown} shown` : ""}`),
        t.newest ? h("span", { class: ["dx-sub", t.stale && "warn"] }, dot(t.stale, t.label), `${t.label}`, t.date_column ? h("span", { class: "muted" }, ` by ${t.date_column}`) : null) : null,
        h("span", { class: "grow" }), colSel, qIn, csv);
      const th = r.columns.map((c) => {
        const on = st.sort === c.name;
        const b = h("button", { type: "button", class: ["dx-th", on && "on"], title: `${c.name} · ${c.type}. Sort by it.`,
          "aria-label": `Sort by ${c.name}${on ? (st.desc ? ", now newest or largest first" : ", now oldest or smallest first") : ""}` },
          c.name, h("span", { class: "dx-arr", "aria-hidden": "true" }, on ? (st.desc ? "↓" : "↑") : ""));
        b.addEventListener("click", () => { if (st.sort === c.name) st.desc = !st.desc; else { st.sort = c.name; st.desc = /date|time|month|week|_at$/.test(c.name) || isNum(c.type); } load(); });
        return h("th", { scope: "col", class: isNum(c.type) ? "n" : null, "aria-sort": on ? (st.desc ? "descending" : "ascending") : null }, b);
      });
      const cell = (v, c) => {
        if (v === null || v === undefined) return h("td", { class: "dx-null" }, "—");
        const s = String(v);
        return h("td", { class: isNum(c.type) ? "n" : null, title: s.length > 60 ? s.slice(0, 600) : null }, s.length > 80 ? s.slice(0, 78) + "…" : s);
      };
      const body = r.rows.length ? h("tbody", null, r.rows.map((row) => h("tr", null, row.map((v, i) => cell(v, r.columns[i])))))
        : h("tbody", null, h("tr", null, h("td", { colspan: String(r.columns.length || 1), class: "dx-none" }, st.q ? "No rows match this filter." : "This table is empty.")));
      right.replaceChildren(head, h("div", { class: "dx-tw" }, h("table", { class: "led dx-tbl wide" }, h("thead", null, h("tr", null, th)), body)));
    }
    function pick(id) {
      if (!byId.has(id)) return;
      cur = id; st = { col: "", q: "", sort: "", desc: false };
      window.UI.store.set(KEY, id);
      history.replaceState(null, "", "#data/" + encodeURIComponent(id));
      paintList(); load();
      if (matchMedia("(max-width:1000px)").matches) right.scrollIntoView({ block: "start" });
    }

    paintList();
    el.replaceChildren(strip, h("div", { class: "dx-two" }, left, right));
    return load();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "data", label: "Data", icon: ICON, render, keywords: "tables warehouse" });
})();
