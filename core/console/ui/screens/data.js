/* Data: what is in the brand's warehouse, and how fresh is it? Read only. Linear direction (28 Nov), on the kit.
   1. Metric header: sources fresh, newest day, tables, rows, last sync; one status label.
   2. Freshness: a 14-day heat strip per source; age vs limit bars (choose one to open its table).
   3. Largest tables (ranked bars), table age heatmap (schema x age bucket), tables by schema (donut).
   4. The table browser: every table and view by schema; the first 200 rows of the one picked, a filter, a sort and a CSV.
   The browser only names a table; the server checks the name against the warehouse's own list and runs one SELECT.
   Reads GET /api/data, /api/data/table and /api/data/csv. #data/<schema.table> opens a table directly. Prefix dx-. */
(() => {
  "use strict";
  const { h, fmt, dates } = window.UI;
  const UI = window.UI;
  const K = window.K;
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><ellipse cx="12" cy="6" rx="7.5" ry="2.8"/><path d="M4.5 6v6c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8V6"/><path d="M4.5 12v6c0 1.5 3.4 2.8 7.5 2.8s7.5-1.3 7.5-2.8v-6"/></svg>';
  const KEY = "aib-data-table";
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const isNum = (t) => /INT|DOUBLE|DECIMAL|FLOAT|REAL|NUMERIC/i.test(t || "");
  const SCHEMA_WORD = { main: "Clean tables the agent reads", safe: "Totals with no order rows", raw: "Each source as it was loaded", raw_staging: "The loader's scratch copy" };
  const age = (n) => (n === null || n === undefined ? "—" : n === 0 ? "today" : n === 1 ? "1 day old" : `${n} days old`);

  function render(el, ctx) {
    el.classList.add("dx");
    K.skeleton(el, "dashboard");
    return ctx.api("/api/data").then((d) => draw(el, d, ctx), (e) => { el.replaceChildren(); K.emptyState(el, { art: "plug", title: "Could not read the warehouse", action: { label: "Open Sources", href: "#sources" } }); console.warn(e); });
  }

  /* ------------------------------------------------------------ the metric header */
  function takeaway(d) {
    const P = d.pipeline || [], stale = P.filter((p) => p.stale), have = P.filter((p) => p.newest);
    const newest = have.map((p) => p.newest).sort().pop();
    const sync = d.last_sync && d.last_sync.finished ? String(d.last_sync.finished).replace("T", " ") : null;
    const rows = d.tables.reduce((a, t) => a + (+t.rows || 0), 0);
    const dated = d.tables.filter((t) => t.newest);
    return K.takeaway({
      verdict: !have.length ? "neutral" : stale.length ? "attention" : "good",
      status: !have.length ? "Nothing loaded" : stale.length ? `${stale.length} of ${P.length} behind` : `Fresh to ${fmt.date(newest)}`,
      notes: stale.map((p) => `${p.name}: ${age(p.days_old)}`),
      numbers: [
        { id: "dx-fresh", label: "Sources fresh", value: `${P.length - stale.length}/${P.length}`, sub: stale.length ? `${stale.length} behind` : "none behind",
          help: "A source is behind when its newest day is older than its limit: two days for daily sources, about a week for the gold price, a month for the cost sheet." },
        { id: "dx-newest", label: "Newest day", value: newest ? fmt.date(newest) : "—", sub: newest ? age(dates.days(newest, d.today) - 1) : "nothing yet" },
        { id: "dx-tables", label: "Tables", num: d.tables.length, fmt: (v) => fmt.num(v), sub: `${d.schemas.length} schemas · ${dated.length} dated` },
        { id: "dx-rows", label: "Rows", num: rows, fmt: (v) => fmt.num(v), sub: "all tables", help: "Rows in every table and view added up. Views repeat rows from the tables they read." },
        { id: "dx-sync", label: "Last sync", value: sync ? fmt.date(sync.slice(0, 10)) : "—", sub: sync ? `${sync.slice(11, 16)}${d.last_sync.mode ? ` · ${d.last_sync.mode}` : ""}` : "no sync yet" },
      ],
      action: stale.length ? { label: "Open Sources", href: "#sources" } : null,
      more: { title: "How the warehouse is laid out", body: (b) => b.append(
        h("section", { class: "dr-sec" }, h("h3", null, "Schemas"), h("ul", { class: "dx-ul" }, d.schemas.map((s) => h("li", null, h("b", null, s.schema), " ", s.note || SCHEMA_WORD[s.schema] || "")))),
        h("section", { class: "dr-sec" }, h("h3", null, "Fresh or behind"), h("p", null, "Each source has an age after which it counts as behind: two days for the daily sources, about a week for the gold price, a month for the cost sheet.")),
        h("section", { class: "dr-sec" }, h("h3", null, "Read only"), h("p", null, "This screen never changes the warehouse. The browser names a table; the server checks the name and runs one SELECT."))) },
    });
  }

  /* ------------------------------------------------------------ freshness: a 14-day strip per source */
  const DAYS = 14;
  function freshCard(d) {
    const P = d.pipeline || [], box = h("div", { class: "dx-strip" });
    const stale = P.filter((p) => p.stale).length;
    const cols = Array.from({ length: DAYS }, (_, i) => dates.add(d.today, i - DAYS + 1));
    // a loaded day's value = DAYS - days before the source's newest day, so the newest day is the darkest cell
    const values = P.map((p) => cols.map((c) => (p.newest && c <= p.newest ? DAYS - (dates.days(c, p.newest) - 1) : null)));
    const notes = P.map((p) => cols.map(() => `newest ${p.newest ? fmt.date(p.newest) : "—"} · behind after ${+p.stale_after_days || 2}d`));
    const card = K.card({ id: "fresh", title: "Freshness, last 14 days", span: 8, hero: true, cls: "dx-fresh", body: box,
      sub: stale ? `${stale}/${P.length} behind` : `${P.length}/${P.length} fresh`,
      help: "One row per source, one column per day. A filled cell is a day that is loaded; empty cells on the right are days not loaded yet. Darker cells are nearer the source's newest day." });
    K.charts.heatmap(box, { rows: P.map((p) => p.name), cols: cols.map((c) => String(+c.slice(8))), values, notes },
      { fmt: (v) => (v === DAYS ? "newest day" : `${DAYS - v}d before newest`), rowLabel: "Source", low: "older", high: "newest", label: "Days loaded per source, last 14 days" });
    return card;
  }

  function ageCard(d, pick, byId) {
    const box = h("div");
    const P = (d.pipeline || []).filter((p) => p.newest);
    const card = K.card({ id: "age", title: "Age vs limit", span: 4, body: box,
      help: "How old each source's newest day is, as a share of the age at which it counts as behind. 100% is the limit. Choose a bar to open its table." });
    UI.charts.bars(box, P.map((p) => ({ label: p.name, value: Math.round(((+p.days_old || 0) / (+p.stale_after_days || 2)) * 100), id: p.table,
      color: p.stale ? "var(--neg)" : "var(--c1)", title: `${age(p.days_old)} · limit ${+p.stale_after_days || 2}d` })),
    { fmt: (v) => v + "%", mark: { value: 100, label: "limit" }, max: 100, label: "Source age as a share of its limit", labelCol: "Source", valueCol: "Age / limit",
      onClick: (r) => (r.id && byId.has(r.id) ? pick(r.id) : null) });
    return card;
  }

  function sizeCard(d, pick) {
    const box = h("div");
    const top = d.tables.filter((t) => +t.rows > 0).sort((a, b) => b.rows - a.rows).slice(0, 10);
    const card = K.card({ id: "size", title: "Largest tables", span: 6, body: box, sub: "rows, top 10",
      help: "The ten tables and views with the most rows; main is the accent, the rest grey. Choose one to open its rows." });
    UI.charts.bars(box, top.map((t) => ({ label: t.id, value: t.rows, id: t.id, color: t.schema === "main" ? "var(--c1)" : "var(--s4)", title: t.schema })),
      { fmt: (v) => fmt.num(v), label: "Rows per table", labelCol: "Table", valueCol: "Rows", onClick: (r) => pick(r.id) });
    return card;
  }

  const BUCKETS = [["≤1d", 0, 1], ["2d", 2, 2], ["3-7d", 3, 7], ["8-30d", 8, 30], [">30d", 31, 1e9]];
  function ageHeatCard(d) {
    const box = h("div");
    const card = K.card({ id: "ageheat", title: "Table age", span: 3, body: box,
      help: "How many dated tables in each schema have their newest row this many days back. Darker is more tables." });
    const S = d.schemas.map((s) => s.schema);
    K.charts.heatmap(box, { rows: S, cols: BUCKETS.map((b) => b[0]),
      values: S.map((sc) => BUCKETS.map(([, lo, hi]) => d.tables.filter((t) => t.schema === sc && t.newest && +t.days_old >= lo && +t.days_old <= hi).length || null)) },
    { fmt: (v) => `${v} table${v > 1 ? "s" : ""}`, rowLabel: "Schema", label: "Dated tables by schema and age" });
    return card;
  }

  function schemaCard(d) {
    const box = h("div", { class: "dx-donut" });
    const card = K.card({ id: "schemas", title: "Tables by schema", span: 3, body: box,
      help: "main holds the clean tables the agent reads; safe holds totals with no order rows; raw is each source as it was loaded; raw_staging is the loader's scratch copy." });
    K.charts.donut(box, d.schemas.map((s) => ({ name: s.schema, value: s.tables })), { center: fmt.num(d.tables.length), sub: "tables", fmt: (v) => fmt.num(v), size: 120 });
    return card;
  }

  /* ------------------------------------------------------------ the table browser */
  function draw(el, d, ctx) {
    const api = ctx.api;
    const byId = new Map(d.tables.map((t) => [t.id, t]));
    let cur = decodeURIComponent((ctx.params && ctx.params[0]) || "") || window.UI.store.get(KEY) || "main.meta_daily_insights";
    if (!byId.has(cur)) cur = (d.tables.find((t) => t.schema === "main") || d.tables[0] || {}).id;

    const find = h("input", { type: "search", class: "field dx-find", placeholder: "Find a table", "aria-label": "Find a table" });
    const list = h("div", { class: "dx-list", role: "list" });
    const dot = (t) => (t.stale ? h("i", { class: "dx-dot stale", role: "img", "aria-label": "behind" }) : null);
    function paintList() {
      const q = find.value.trim().toLowerCase();
      list.replaceChildren();
      for (const sc of d.schemas) {
        const ts = d.tables.filter((t) => t.schema === sc.schema && (!q || t.name.toLowerCase().includes(q)));
        if (!ts.length) continue;
        const head = h("div", { class: "dx-sch" }, h("b", null, sc.schema), h("span", { class: "num" }, String(ts.length)));
        K.tip(head.querySelector("b"), sc.note || SCHEMA_WORD[sc.schema] || sc.schema);
        list.append(head);
        for (const t of ts) {
          list.append(h("button", { type: "button", role: "listitem", class: ["dx-t", t.id === cur && "on"], "aria-current": t.id === cur ? "true" : null, onclick: () => pick(t.id) },
            h("span", { class: "dx-t-n" }, t.name, t.type === "view" ? h("small", null, "view") : null),
            h("span", { class: "dx-t-r num" }, t.rows === null ? "—" : fmt.num(t.rows)),
            h("span", { class: ["dx-t-f", "num", t.stale && "stale"] }, t.newest ? [dot(t), t.label] : h("span", { class: "muted" }, "no dates"))));
        }
      }
      if (!list.children.length) list.append(h("p", { class: "dx-none" }, "No table matches."));
    }
    find.addEventListener("input", paintList);
    const left = K.card({ id: "tables", title: `Tables · ${d.tables.length}`, span: 4, cls: "dx-left",
      help: "Every table and view, by schema, with its row count and newest day. Hover a schema name for what it holds.",
      body: (b) => b.append(find, list) });

    const right = K.card({ id: "rows", title: "Rows", span: 8, cls: "dx-right" });
    const rbody = right.querySelector(".k-body");
    let st = { col: "", q: "", sort: "", desc: false };
    let token = 0;
    async function load() {
      const t = byId.get(cur);
      if (!t) { K.emptyState(rbody, { art: "search", title: "Pick a table" }); return; }
      const my = ++token;
      right.classList.add("busy");
      let r;
      try { r = await api("/api/data/table?" + qs({ name: cur, col: st.col, q: st.q, sort: st.sort, desc: st.desc ? "1" : "" })); }
      catch (e) { if (my === token) K.emptyState(rbody, { art: "search", title: "Could not read this table", hint: e.message }); return; }
      finally { right.classList.remove("busy"); }
      if (my !== token) return;
      paintRows(t, r);
    }
    function paintRows(t, r) {
      right.querySelector(".card-h h2").replaceChildren(h("span", { class: "muted" }, r.schema + "."), r.name);
      const colSel = h("select", { class: "field dx-col", "aria-label": "Filter which column" },
        h("option", { value: "" }, "Any column"), r.columns.map((c) => h("option", { value: c.name, selected: c.name === st.col || null }, c.name)));
      const qIn = h("input", { type: "search", class: "field dx-q", placeholder: "Filter rows", value: st.q, "aria-label": "Filter rows" });
      let qt = 0;
      qIn.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(() => { st.q = qIn.value.trim(); load(); }, 250); });
      colSel.addEventListener("change", () => { st.col = colSel.value; if (st.q) load(); });
      const csv = h("a", { class: "btn line sm", href: "/api/data/csv?" + qs({ name: cur, col: st.col, q: st.q, sort: st.sort, desc: st.desc ? "1" : "" }), download: `${r.id}.csv` }, "Download CSV");
      const bar = h("div", { class: "dx-bar" },
        h("span", { class: "dx-sub num" }, `${fmt.num(r.total)} rows${st.q ? " match" : ""}${r.total > r.shown ? ` · first ${r.shown}` : ""}`),
        t.newest ? h("span", { class: ["dx-st", t.stale && "stale"] }, h("i"), t.stale ? `Behind · ${t.label}` : t.label) : null,
        h("span", { class: "grow" }), colSel, qIn, csv);
      if (t.date_column && bar.children[1]) K.tip(bar.children[1], `Newest day by ${t.date_column}.`);
      const th = r.columns.map((c) => {
        const on = st.sort === c.name;
        const b = h("button", { type: "button", class: ["dx-th", on && "on"],
          "aria-label": `Sort by ${c.name}${on ? (st.desc ? ", now newest or largest first" : ", now oldest or smallest first") : ""}` },
          c.name, h("span", { class: "dx-arr", "aria-hidden": "true" }, on ? (st.desc ? "↓" : "↑") : ""));
        K.tip(b, { title: c.name, body: `${c.type}. Choose to sort by it.` });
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
      rbody.replaceChildren(bar, h("div", { class: "dx-tw" }, h("table", { class: "led dx-tbl wide" }, h("thead", null, h("tr", null, th)), body)));
    }
    function pick(id) {
      if (!byId.has(id)) return;
      cur = id; st = { col: "", q: "", sort: "", desc: false };
      window.UI.store.set(KEY, id);
      history.replaceState(null, "", "#data/" + encodeURIComponent(id));
      paintList(); load();
      if (matchMedia("(max-width:1100px)").matches) right.scrollIntoView({ block: "start" });
    }

    paintList();
    el.replaceChildren(takeaway(d));
    K.layout(el, "data", [freshCard(d), ageCard(d, pick, byId), sizeCard(d, pick), ageHeatCard(d), schemaCard(d), left, right]);
    return load();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "data", label: "Data", icon: ICON, render, keywords: "tables warehouse",
    about: "What is in the warehouse and how fresh it is: each source's newest day, table sizes and ages, and the rows of any table. Read only." });
})();
