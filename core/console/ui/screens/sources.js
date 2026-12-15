/* Sources: where every number comes from, how it gets here, and how to add a source. Linear direction (28 Nov).
   1. Metric header: sources working, checks passing, apps linked, newest day; one status label (no sentences).
   2. The flow map: one lane per source, left to right (source, how it comes, lands in, warehouse, checks, screens);
      each node carries a status dot (works, missing or broken, not used). Choose a node for the full detail.
   3. Charts: status donut, rows per source (ranked bars), checks per source (stacked pass / fail).
   4. The sources table (status dot + word, failing first), Claude connectors (claude mcp list, cached; Check again runs it
      in the background), admin (.env slots set or not, recipients masked, schedule, people), and Add a source (Save
      merges into connections.yaml with a .bak).
   Reads GET /api/sources and /api/sources/connectors. Writes POST /api/sources/add and /api/sources/connectors/refresh. */
(() => {
  "use strict";
  const { h, fmt, info } = window.UI;
  const K = window.K;
  const CHIP = { ok: "good", bad: "bad", off: "neutral" };
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="6" r="2"/><circle cx="5" cy="18" r="2"/><rect x="15" y="9" width="6" height="6" rx="1.5"/><path d="M7 6h3a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H7M12 12h3"/></svg>';
  const STEPS = [["source", "Source"], ["route", "How it comes"], ["landing", "Lands in"], ["warehouse", "Warehouse"], ["checks", "Checks"], ["screens", "Screens"]];
  const tone = (s) => (s === "ok" ? "ok" : s === "unused" ? "off" : "bad");
  const base = (p) => String(p || "").split("/").filter(Boolean).pop() || p;
  const pad = (n) => String(n).padStart(2, "0");
  const when = (iso) => {   // a time with a zone (+00:00, Z) is shown in this computer's time; a plain one as written
    if (!iso) return "";
    const s = String(iso);
    if (/(Z|[+-]\d\d:\d\d)$/.test(s)) {
      const t = new Date(s);
      if (!isNaN(t)) return `${fmt.date(`${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}`)} ${pad(t.getHours())}:${pad(t.getMinutes())}`;
    }
    return `${fmt.date(s.slice(0, 10))} ${s.slice(11, 16)}`;
  };
  let timer = 0;
  let flowScope = "used";   // the flow map shows the sources in use; "All" adds the ones this brand does not use

  function render(el, ctx) {
    el.classList.add("src");
    clearTimeout(timer);
    K.skeleton(el, "dashboard");
    return ctx.api("/api/sources").then((d) => draw(el, d, ctx), (e) => { el.replaceChildren(); K.emptyState(el, { art: "plug", title: "Could not read the sources", action: { label: "Try again", onClick: () => render(el, ctx) } }); console.warn(e); });
  }

  const dot = (t, label) => h("i", { class: ["src-dot", t], role: "img", "aria-label": label });

  /* ------------------------------------------------------------ Meta: connector or API, the owner's pick */
  function metaRouteSec(e) {
    const api = e.route === "api_key";
    const opt = (on, title, what) => h("li", { class: on ? "on" : null }, dot(on ? "ok" : "off", on ? "in use" : "available"),
      h("span", null, h("b", null, title), " ", what));
    return h("section", { class: "dr-sec" }, h("h3", null, "How Meta comes in"),
      h("ul", { class: "src-ul" },
        opt(!api, "Meta connector in Claude.", "No token to manage. Each pull runs a short Claude session on your plan."),
        opt(api, "Meta API, read-only token.", "No AI model in the pull: free to run and faster. Needs an ads_read token.")),
      h("a", { class: "btn sm", href: "#sources/add/meta" }, api ? "Switch to the Claude connector" : "Switch to the Meta API"));
  }

  /* ------------------------------------------------------------ the detail drawer */
  function detail(e) {
    const t = tone(e.status);
    window.UI.drawer({
      title: e.name, sub: e.route_label + (e.route_detail ? ` · ${e.route_detail}` : ""),
      tags: [{ label: e.status_label, kind: t === "ok" ? "pos" : t === "bad" ? "neg" : "hold" }],
      body(b) {
        const row = (k, v) => (v === null || v === undefined || v === "" ? null : h("div", { class: "src-kv" }, h("span", null, k), h("b", null, v)));
        b.append(...[
          h("p", { class: "src-why" }, e.why),
          h("section", { class: "dr-sec" }, h("h3", null, "Now"),
            row("Status", e.status_label), row("Last good day", e.newest ? fmt.date(e.newest) : "nothing yet"),
            row("Rows", e.rows === null || e.rows === undefined ? null : fmt.num(e.rows)),
            row("Behind after", e.stale_after_days ? `${e.stale_after_days} days` : null),
            e.link ? h("div", { class: "src-kv" }, h("span", null, "Open"), h("a", { href: e.link.url, target: "_blank", rel: "noopener noreferrer" }, e.link.label + " ↗")) : null),
          e.landing.length ? h("section", { class: "dr-sec" }, h("h3", null, "Lands in"),
            h("ul", { class: "src-ul" }, e.landing.map((f) => h("li", null, dot(f.exists ? "ok" : "bad", f.exists ? "there" : "not there yet"), h("code", null, f.path), f.exists ? null : h("span", { class: "muted" }, "not there yet"))))) : null,
          e.tables.length ? h("section", { class: "dr-sec" }, h("h3", null, "Warehouse"),
            h("ul", { class: "src-ul" }, e.tables.map((tb) => h("li", null, h("a", { href: "#data/" + encodeURIComponent(tb) }, h("code", null, tb)))))) : null,
          e.checks.length ? h("section", { class: "dr-sec" }, h("h3", null, "Checks on each sync"),
            h("ul", { class: "src-ul" }, e.checks.map((c) => h("li", null, dot(c.ok ? "ok" : "bad", c.ok ? "passes" : "fails"), h("span", null, c.name), c.detail ? h("span", { class: "muted" }, c.detail) : null)))) : null,
          e.env.length ? h("section", { class: "dr-sec" }, h("h3", null, "Keys in .env", info("Only whether each one is set. The values never leave this computer.")),
            h("ul", { class: "src-ul" }, e.env.map((k) => h("li", null, h("code", null, k.name), h("span", { class: ["src-set", k.set && "on"] }, k.set ? "set" : "not set"))))) : null,
          e.connector ? h("section", { class: "dr-sec" }, h("h3", null, "Linked in Claude"), h("p", { class: "src-p" }, e.connector, " (claude.ai, Settings > Connectors)")) : null,
          e.notes.length ? h("section", { class: "dr-sec" }, h("h3", null, "Good to know"), h("ul", { class: "src-notes" }, e.notes.map((n) => h("li", null, n)))) : null,
          e.id === "meta_ads" ? metaRouteSec(e) : null,
          h("section", { class: "dr-sec" }, h("h3", null, "Used on"), h("div", { class: "src-scr" }, e.screens.map((s) => h("a", { class: "pill line", href: "#" + s.id }, s.label))))].filter(Boolean));
      },
    });
  }

  /* ------------------------------------------------------------ 1. the flow map */
  function nodeText(e, step) {
    if (step === "source") return [e.name, e.status_label];
    if (step === "route") return [e.route_label, e.used ? (e.connector || (e.env.some((k) => k.set) ? "key set" : e.route === "file" ? "a file you keep" : e.route === "browser" ? "signed in" : "")) : ""];
    if (step === "landing") return e.landing.length ? [base(e.landing[0].path), e.landing.length > 1 ? `+${e.landing.length - 1} more` : e.landing[0].path.split("/").slice(0, -1).join("/")] : ["No file", ""];
    if (step === "warehouse") return e.tables.length ? [e.tables[0], e.rows === null || e.rows === undefined ? "" : `${fmt.num(e.rows)} rows`] : ["Not loaded", e.used && e.landing.length ? "read from the file" : ""];
    if (step === "checks") { const n = e.checks.length, ok = e.checks.filter((c) => c.ok).length; return n ? [`${ok} of ${n} pass`, n - ok ? `${n - ok} failing` : "all pass"] : ["No checks", ""]; }
    return [e.screens.slice(0, 3).map((s) => s.label).join(", "), e.screens.length > 3 ? `+${e.screens.length - 3} more` : ""];
  }

  function flow(d) {
    const lanes = d.sources.slice().sort((a, b) => (a.used === b.used ? 0 : a.used ? -1 : 1));
    const grid = h("div", { class: "src-flow", role: "table", "aria-label": "How each source flows into the screens" },
      h("div", { class: "src-fh", role: "row" }, STEPS.map(([, l]) => h("span", { role: "columnheader" }, l))),
      lanes.map((e) => h("div", { class: ["src-lane", !e.used && "off"], role: "row" }, STEPS.map(([step, l], i) => {
        const st = (e.flow.find((f) => f.step === step) || {}).status || "unused";
        const [a, b] = nodeText(e, step);
        return h("button", { type: "button", role: "cell", class: ["src-node", tone(st)], title: `${e.name}: ${l}`,
          "aria-label": `${e.name}, ${l}: ${a}${b ? ", " + b : ""}. ${st === "ok" ? "Working" : st === "bad" ? "Missing or broken" : "Not used"}`,
          onclick: () => detail(e) }, h("em", { class: "src-step", "aria-hidden": "true" }, l), h("b", null, a), b ? h("small", null, b) : null, i < STEPS.length - 1 ? h("i", { class: "src-link", "aria-hidden": "true" }) : null);
      }))));
    const nUsed = d.sources.filter((e) => e.used).length;
    const scope = K.seg([{ value: "used", label: `In use ${nUsed}` }, { value: "all", label: `All ${d.sources.length}` }], flowScope,
      (v) => { flowScope = v; card.classList.toggle("src-all", v === "all"); }, { small: true, label: "Which sources" });
    const card = K.card({ id: "flow", title: "How your data flows", span: 12, hero: true, cls: "src-map" + (flowScope === "all" || !nUsed ? " src-all" : ""),
      help: "Each row is one source, read left to right: where it comes from, how it gets here, the file it lands in, the warehouse table, the checks each sync runs, and the screens that show it. Green works, red is missing or broken, grey is not used. Choose any box for the detail.",
      sub: d.last_sync && d.last_sync.finished ? `last sync ${when(d.last_sync.finished)}` : "no sync yet",
      tools: [h("span", { class: "src-key" }, dot("ok", ""), "Works", dot("bad", ""), "Broken", dot("off", ""), "Not used"), nUsed < d.sources.length ? scope.el : null],
      body: h("div", { class: "src-fw" }, grid) });
    return card;
  }

  /* ------------------------------------------------------------ the takeaway and the status donut */
  function facts(d) {
    const used = d.sources.filter((e) => e.used), ok = used.filter((e) => e.status === "ok");
    const bad = used.filter((e) => e.status !== "ok");
    const checks = used.flatMap((e) => e.checks || []), pass = checks.filter((c) => c.ok).length;
    const con = (d.connectors && d.connectors.connectors) || [];
    const usedCon = con.filter((x) => x.used), conOk = usedCon.filter((x) => x.status === "connected").length;
    const newest = used.map((e) => e.newest).filter(Boolean).sort().pop();
    return { used, ok, bad, checks, pass, usedCon, conOk, newest, missing: (d.connectors && d.connectors.used_missing) || [] };
  }
  function takeaway(d, toAdd) {
    const F = facts(d);
    return K.takeaway({
      verdict: !F.used.length ? "neutral" : F.bad.length ? "bad" : "good",
      status: !F.used.length ? "Not set up" : F.bad.length ? `${F.bad.length} need${F.bad.length > 1 ? "" : "s"} you` : "All working",
      notes: [...F.bad.map((e) => `${e.name}: ${String(e.status_label).toLowerCase()}`), ...(F.missing.length ? [`Not in Claude: ${F.missing.join(", ")}`] : [])],
      numbers: [
        { id: "src-ok", label: "Working", value: `${F.ok.length}/${F.used.length}`, sub: `${d.sources.length - F.used.length} not used`,
          help: "Sources the brand uses whose every step works, out of all the sources it uses." },
        { id: "src-checks", label: "Checks pass", value: F.checks.length ? `${F.pass}/${F.checks.length}` : "—", sub: "on each sync",
          help: "The checks each sync runs on what it loads: days add up to the account, files match the warehouse, no duplicate rows." },
        { id: "src-apps", label: "Apps linked", value: F.usedCon.length ? `${F.conOk}/${F.usedCon.length}` : "—", sub: d.connectors && d.connectors.checked_at ? `checked ${when(d.connectors.checked_at).slice(0, 6)}` : "in Claude",
          help: "The apps in your Claude (claude.ai, Settings > Connectors) that a source uses, and how many are connected." },
        { id: "src-rows", label: "Rows loaded", num: F.used.reduce((x, e) => x + (+e.rows || 0), 0), fmt: (v) => fmt.num(v), sub: "sources in use" },
        { id: "src-newest", label: "Newest day", value: F.newest ? fmt.date(F.newest) : "—", sub: d.last_sync && d.last_sync.finished ? `sync ${when(d.last_sync.finished).slice(-5)}` : "no sync yet" },
      ],
      action: { label: "Add a source", onClick: toAdd },
    });
  }
  function statusCard(d) {
    const F = facts(d), box = h("div", { class: "src-donut" });
    const card = K.card({ id: "status", title: "Status", span: 4, body: box, help: "Every source the agent can read: working, broken or missing, and not used by this brand." });
    K.charts.donut(box, [
      { name: "Working", value: F.ok.length, color: "var(--c1)" },
      { name: "Needs you", value: F.bad.length, color: "var(--neg)" },
      { name: "Not used", value: d.sources.length - F.used.length, color: "var(--s4)" },
    ], { center: `${F.ok.length}/${F.used.length}`, sub: "in use work", size: 120, label: `${F.ok.length} of ${F.used.length} sources in use work` });
    return card;
  }

  function rowsCard(d) {
    const box = h("div");
    const R = d.sources.filter((e) => e.used && +e.rows > 0).sort((x, y) => y.rows - x.rows);
    const card = K.card({ id: "rows", title: "Rows per source", span: 4, body: box,
      help: "Rows each source in use holds in the warehouse (or in its file). Choose one for the detail." });
    if (!R.length) { K.emptyState(box, { art: "chart", title: "Nothing loaded yet" }); return card; }
    window.UI.charts.bars(box, R.map((e) => ({ label: e.name, value: +e.rows, e })), { fmt: (v) => fmt.num(v), label: "Rows per source", labelCol: "Source", valueCol: "Rows", onClick: (r) => detail(r.e) });
    return card;
  }
  function checksCard(d) {
    const box = h("div");
    const R = d.sources.filter((e) => e.used && e.checks && e.checks.length);
    const card = K.card({ id: "checks", title: "Checks per source", span: 4, body: box,
      help: "The checks each sync runs on what a source loads: how many pass and how many fail." });
    if (!R.length) { K.emptyState(box, { art: "calm", title: "No checks yet" }); return card; }
    K.charts.stacked(box, R.map((e) => ({ label: e.name, parts: { pass: e.checks.filter((c) => c.ok).length, fail: e.checks.filter((c) => !c.ok).length } })),
      { keys: [{ key: "pass", name: "Pass" }, { key: "fail", name: "Fail" }], fmt: (v) => fmt.num(v), height: 180, label: "Checks per source" });
    return card;
  }

  /* ------------------------------------------------------------ 2. the table */
  function table(d) {
    const rank = (e) => (!e.used ? 2 : e.status === "ok" ? 1 : 0);   // what needs you first, then working, then not used
    const rows = d.sources.slice().sort((a, b) => rank(a) - rank(b)).map((e) => {
      const t = tone(e.status);
      const how = h("td", { class: "src-how" }, h("b", null, e.route_label));
      if (e.route_detail) K.tip(how.firstChild, e.route_detail);
      const tr = h("tr", { class: !e.used ? "off" : null, tabindex: "0", "aria-label": `${e.name}, ${e.status_label}. Open the detail.` },
        h("td", null, h("span", { class: "src-st" }, dot(t, ""), e.status_label)),
        h("td", { class: "src-name" }, h("span", null, e.name), K.help(e.why, { label: `Why ${e.name.toLowerCase()} matters` })),
        how,
        h("td", { class: "num" }, e.newest ? fmt.date(e.newest) : h("span", { class: "muted" }, e.used ? "nothing yet" : "—")),
        h("td", { class: "n" }, e.rows === null || e.rows === undefined ? "—" : fmt.num(e.rows)),
        h("td", null, e.link ? h("a", { href: e.link.url, target: "_blank", rel: "noopener noreferrer", class: "src-out", onclick: (ev) => ev.stopPropagation() }, e.link.label, " ↗") : h("span", { class: "muted" }, "—")));
      tr.addEventListener("click", () => detail(e));
      tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); detail(e); } });
      return tr;
    });
    return K.card({ id: "list", title: `Sources · ${d.sources.filter((e) => e.used).length} in use`, span: 8, cls: "src-tbl",
      help: "Every source the agent reads, or could read; what needs you comes first. Last good day is the newest day it holds. Choose a row for the files, tables, checks and keys behind it.",
      body: h("div", { class: "src-tw" }, h("table", { class: "led" },
        h("thead", null, h("tr", null, ["Status", "Source", "How it comes", "Last good day", "Rows", "Link"].map((c, i) => h("th", { scope: "col", class: i === 4 ? "n" : null }, c)))),
        h("tbody", null, rows))) });
  }

  /** an existing section becomes a kit card: an id for the saved layout and a width */
  function asCard(sec, id, span) { sec.classList.add("k-card"); sec.dataset.card = id; sec.dataset.span = String(span); return sec; }

  /* ------------------------------------------------------------ 3a. Claude connectors */
  function connectorsPanel(c, ctx, reload) {
    const box = h("section", { class: "card src-con", "aria-label": "Apps linked to Claude" });
    function paint(c) {
      const btn = h("button", { type: "button", class: "btn line sm", disabled: c.checking || !c.cli || null }, c.checking ? "Checking…" : "Check again");
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try { paint(await ctx.api("/api/sources/connectors/refresh", { method: "POST", body: {} })); poll(); }
        catch (e) { window.UI.toast(e.message, "err"); btn.disabled = false; }
      });
      const word = { connected: "Connected", needs_auth: "Needs sign-in", failed: "Failed", unknown: "Unknown" };
      const list = c.connectors.length ? h("ul", { class: "src-cl" }, c.connectors.map((x) => {
        const t = x.status === "connected" ? "ok" : x.status === "needs_auth" || x.status === "failed" ? "bad" : "off";
        return h("li", { class: [!x.used && !x.could_use && "dim"] },
          dot(t, word[x.status] || x.status),
          h("span", { class: "src-cn" }, x.name, x.claude_ai ? null : h("small", null, x.kind === "local" ? "on this computer" : "other server")),
          x.used ? h("span", { class: "src-tag" }, "Used for " + x.for.toLowerCase()) : x.could_use ? h("span", { class: "src-tag line" }, "Could use for " + x.for.toLowerCase()) : null,
          h("span", { class: "src-cs" }, word[x.status] || x.status),
          x.host ? h("span", { class: "src-host num" }, x.host) : null);
      })) : null;
      box.replaceChildren(...[
        h("div", { class: "card-h" }, h("h2", null, "Apps linked to Claude"),
          K.help("The apps linked to your Claude (claude.ai, Settings > Connectors) that the nightly Claude run can use. Checked with claude mcp list, which takes up to a minute. Only names and status are shown, never a server's address or key."),
          h("span", { class: "grow" }),
          c.checked_at ? h("span", { class: "src-sub num" }, `checked ${when(c.checked_at)}`) : null, btn),
        c.message ? h("p", { class: ["src-msg", c.error && "bad"] }, c.message) : null,
        (c.used_missing || []).length ? h("p", { class: "src-msg bad" }, "Not in your Claude yet: " + c.used_missing.join(", ") + ". Add it in claude.ai, Settings > Connectors.") : null,
        list].filter(Boolean));
    }
    let was = c.checking;
    function poll() {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        if (!box.isConnected) return;
        let n;
        try { n = await ctx.api("/api/sources/connectors"); } catch (e) { return; }
        if (!box.isConnected) return;
        paint(n);
        if (n.checking) { was = true; poll(); }
        else if (was) { was = false; reload(); }
      }, 3000);
    }
    paint(c);
    if (c.checking) poll();
    return box;
  }

  /* ------------------------------------------------------------ 3b. admin */
  function adminPanel(a) {
    const set = a.env.filter((k) => k.set).length;
    const groups = [...new Set(a.env.map((k) => k.group))];
    const s = a.schedule || {};
    const sec = (title, tipText, ...kids) => h("div", { class: "src-as" }, h("h3", null, title, tipText ? info(tipText) : null), ...kids);
    return h("section", { class: "card src-adm", "aria-label": "Admin" },
      h("div", { class: "card-h" }, h("h2", null, "Admin"), K.help("Keys, who gets messages, when things run, and who has access. Read only here.")),
      sec(`Keys in .env: ${set} of ${a.env.length} set`, `Only whether each slot in ${a.env_file} holds a value. The values never leave this computer.`,
        groups.map((g) => h("div", { class: "src-eg" }, h("span", { class: "src-egl" }, g),
          h("ul", { class: "src-env" }, a.env.filter((k) => k.group === g).map((k) => h("li", { class: k.set ? "on" : null }, dot(k.set ? "ok" : "off", k.set ? "set" : "not set"), h("code", null, k.name))))))),
      sec("Who gets messages", "Addresses are partly hidden.",
        a.recipients.length ? h("ul", { class: "src-ul" }, a.recipients.map((r) => h("li", null, h("b", null, r.channel), h("span", { class: "num" }, r.to), h("span", { class: "muted" }, r.role))))
          : h("p", { class: "src-p muted" }, "No one yet. Add an address under Add a source, Messages.")),
      sec("Schedule", "The daily run time comes from connections.yaml. The timers are the always-on agent's. The nightly Claude task is a scheduled task in your Claude app that names this brand's folder.",
        h("ul", { class: "src-ul" },
          h("li", null, h("b", null, "Daily run"), h("span", { class: "num" }, s.daily_run || "not set"), s.lookback_days ? h("span", { class: "muted" }, `looks back ${s.lookback_days} days`) : null),
          (s.nightly || []).map((n) => h("li", null, h("b", null, "Nightly Claude task"), h("span", null, n.name), n.what ? h("span", { class: "muted src-wrap" }, n.what) : null)),
          (s.nightly || []).length ? null : h("li", null, h("b", null, "Nightly Claude task"), h("span", { class: "muted" }, "none found")),
          s.wake ? h("li", null, h("b", null, "Wake-up"), h("span", null, s.wake), s.last_tick ? h("span", { class: "muted num" }, `last ${when(s.last_tick)}`) : null) : null,
          (s.timers || []).map((t) => h("li", null, h("b", null, t.what), h("span", { class: "num" }, [t.repeat, t.at].filter(Boolean).join(" at ")), t.next ? h("span", { class: "muted num" }, `next ${when(t.next)}`) : null)))),
      sec("People", "Who can see and approve for this brand. People and access come next.",
        a.people.length ? h("ul", { class: "src-ul" }, a.people.map((p) => h("li", null, h("b", null, p.name || "—"), p.role ? h("span", null, p.role) : null, p.email ? h("span", { class: "num muted" }, p.email) : null)))
          : h("p", { class: "src-p muted" }, "Only you for now. People and access come next.")));
  }

  /* ------------------------------------------------------------ 4. add a source (flexible, in-app keys + CSV/logo upload) */
  function addPanel(d, ctx, reload, preKind) {
    const kinds = d.add.kinds;
    const kSel = h("select", { class: "field", "aria-label": "What to add" }, kinds.map((k) => h("option", { value: k.id, selected: k.id === preKind || null }, k.label)));
    const rSel = h("select", { class: "field", "aria-label": "How it comes" });
    const fieldsBox = h("div", { class: "src-ff" });
    const envBox = h("div", { class: "src-env-box", hidden: true });
    const check = h("div", { class: "src-check", "aria-live": "polite" });
    const save = h("button", { type: "button", class: "btn primary sm", disabled: true }, "Save source");
    let inputs = {}, secretInputs = {}, token = 0, qt = 0;
    const kind = () => kinds.find((k) => k.id === kSel.value);
    const route = () => kind().routes.find((r) => r.id === rSel.value);
    const body = (saveIt) => {
      const secrets = Object.fromEntries(Object.entries(secretInputs).map(([k, el]) => [k, el.value.trim()]).filter(([, v]) => v));
      return {
        kind: kSel.value, route: rSel.value, save: saveIt,
        fields: Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value.trim()]).filter(([, v]) => v)),
        ...(saveIt && Object.keys(secrets).length ? { secrets } : {}),
      };
    };

    function routes() {
      rSel.replaceChildren(...kind().routes.map((r) => h("option", { value: r.id }, r.label)));
      fieldsFor();
    }
    function fieldsFor() {
      inputs = {};
      secretInputs = {};
      envBox.hidden = true;
      envBox.replaceChildren();
      const fs = route().fields;
      fieldsBox.replaceChildren(...(fs.length ? fs.map((f) => {
        const id = `src-f-${f.name}`;
        let el;
        if (Array.isArray(f.choices) && f.choices.length) {
          el = h("select", { id, class: "field" },
            f.choices.map((c) => {
              const [val, lbl] = Array.isArray(c) ? c : [c, c];
              return h("option", { value: val, selected: val === f.placeholder || null }, lbl);
            }));
          el.addEventListener("change", () => preview());
        } else {
          el = h("input", { id, class: "field", type: "text", placeholder: f.placeholder || "", autocomplete: "off", spellcheck: "false" });
          el.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(preview, 280); });
        }
        inputs[f.name] = el;
        return h("label", { class: "src-fl", for: id }, h("span", null, f.label, f.required ? null : h("small", null, " optional")), el, f.hint ? h("small", { class: "muted" }, f.hint) : null);
      }) : [h("p", { class: "src-p muted" }, "No extra settings needed for this route.")]));
      preview();
    }
    function paintEnvInputs(envList) {
      const want = (envList || []).map((k) => k.name);
      const curKeys = Object.keys(secretInputs);
      if (want.length === curKeys.length && want.every((n, i) => curKeys[i] === n)) return;
      secretInputs = {};
      if (!want.length) { envBox.hidden = true; envBox.replaceChildren(); return; }
      envBox.hidden = false;
      envBox.replaceChildren(
        h("div", { class: "src-env-h" }, "Credentials (saved straight to this brand's local .env)"),
        ...envList.map((k) => {
          const isEmail = /EMAIL$/i.test(k.name);
          const inp = h("input", {
            class: "field sm",
            type: isEmail ? "email" : "password",
            autocomplete: isEmail ? "off" : "new-password",
            placeholder: k.set ? "Already set: leave blank to keep" : `Paste ${k.name}`,
          });
          secretInputs[k.name] = inp;
          return h("label", { class: "src-fl" },
            h("span", null, h("code", null, k.name), " ", h("small", { class: k.set ? "ok" : "muted" }, k.set ? "✓ set" : "optional now")),
            inp);
        })
      );
    }
    async function preview() {
      const my = ++token;
      let r;
      try { r = await ctx.api("/api/sources/add", { method: "POST", body: body(false) }); }
      catch (e) { if (my === token) { check.replaceChildren(h("p", { class: "src-msg bad" }, e.message)); save.disabled = true; } return; }
      if (my !== token) return;
      paintEnvInputs(r.env || []);
      paintCheck(r);
    }
    function paintCheck(r) {
      const li = (ok, ...kids) => h("li", null, dot(ok ? "ok" : "off", ok ? "done" : "to do"), ...kids);
      check.replaceChildren(
        h("h3", null, "What this unlocks & needs"),
        h("ol", { class: "src-steps" },
          r.connector ? li(false, h("span", null, "Turn on ", h("b", null, r.connector), " in claude.ai, Settings > Connectors.")) : null,
          r.env.length ? li(r.env.every((k) => k.set), h("span", null, "Credentials in ", h("code", null, d.admin.env_file), ": ",
            r.env.map((k, i) => [i ? ", " : "", h("code", null, k.name), k.set ? " (✓ set)" : " (paste on the left)"]))) : null,
          r.files.map((f) => li(f.exists, h("span", null, "File ", h("code", null, f.path), f.exists ? " (ready)" : " (upload below or auto-synced)"))),
          r.steps.map((s) => h("li", { class: "plain" }, s))),
        r.missing.length ? h("p", { class: "src-msg" }, "Still needed: " + r.missing.map((m) => (route().fields.find((f) => f.name === m) || { label: m }).label.toLowerCase()).join(", ") + ".")
          : h("p", { class: "src-msg" }, `Save updates ${r.file} (with automatic .bak) and any credentials entered on the left.`));
      save.disabled = !r.complete;
    }
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        const r = await ctx.api("/api/sources/add", { method: "POST", body: body(true) });
        if (r.saved) {
          const extra = r.saved_keys && r.saved_keys.length ? ` + saved ${r.saved_keys.join(", ")} to .env.` : "";
          window.UI.toast(`Saved ${r.label}.${extra}`, "ok", { ms: 6000 });
          reload();
        } else { paintCheck(r); window.UI.toast("Not saved yet: fill in what is still needed.", "warn"); }
      } catch (e) { window.UI.toast(e.message, "err"); save.disabled = false; }
    });
    kSel.addEventListener("change", routes);
    rSel.addEventListener("change", fieldsFor);
    routes();
    return h("section", { class: "card src-add", id: "src-add", "aria-label": "Connect any source" },
      h("div", { class: "card-h" }, h("h2", null, "Connect any source"),
        K.help("Every source is optional. Connect what your brand uses (Meta, Shopify, WooCommerce, Custom API, Metabase, Google Sheet COGS, Shiprocket, Delhivery, Stock, or CSV). Keys go straight to this brand's private local .env.")),
      h("div", { class: "src-addg" },
        h("div", { class: "src-form" },
          h("label", { class: "src-fl" }, h("span", null, "Source type"), kSel),
          h("label", { class: "src-fl" }, h("span", null, "Platform / method"), rSel),
          fieldsBox,
          envBox,
          h("div", { class: "src-act" }, save)),
        check));
  }

  function uploadPanel(ctx, reload) {
    const tgtSel = h("select", { class: "field", "aria-label": "Upload type" },
      h("option", { value: "cogs_csv" }, "Product costs / COGS (.csv)"),
      h("option", { value: "shipments_csv" }, "Shipping & RTO export: Shiprocket, Delhivery, or any courier (.csv)"),
      h("option", { value: "orders_csv" }, "Store orders export (.csv)"),
      h("option", { value: "stock_csv" }, "Inventory / Stock levels (.csv)"),
      h("option", { value: "channel_spend_csv" }, "Other ad channel spend: Google / TikTok / Influencers (.csv)"),
      h("option", { value: "custom_csv" }, "Any other custom dataset: Razorpay / Amazon / Retail / KPIs (.csv)"),
      h("option", { value: "brand_logo" }, "Brand logo (.svg, .png, .webp)"));
    const fileIn = h("input", { class: "field", type: "file", accept: ".csv,.svg,.png,.webp,.jpg,.jpeg" });
    const btn = h("button", { type: "button", class: "btn line sm" }, "Upload file");
    const statusEl = h("p", { class: "src-p muted", style: { marginTop: "6px" } }, "Customer details in shipment exports are removed.");
    btn.addEventListener("click", async () => {
      const f = fileIn.files && fileIn.files[0];
      if (!f) { window.UI.toast("Choose a file to upload first.", "warn"); return; }
      btn.disabled = true; btn.textContent = "Uploading…";
      try {
        const target = tgtSel.value;
        const payload = { target, filename: f.name };
        if (target === "brand_logo") {
          payload.content_b64 = await new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => res(String(fr.result || "")); fr.onerror = rej; fr.readAsDataURL(f); });
        } else {
          payload.content_text = await f.text();
        }
        const r = await ctx.api("/api/sources/upload", { method: "POST", body: payload });
        const infoTxt = r.rows != null ? `${fmt.num(r.rows)} rows saved to ${r.path}` : `Saved to ${r.path}`;
        window.UI.toast(infoTxt + (r.note ? ". " + r.note : ""), "ok", { ms: 6000 });
        statusEl.textContent = "✓ " + infoTxt + ". Click Refresh in the top bar (or Full Sync) to load it into the warehouse.";
        fileIn.value = "";
        if (target === "brand_logo") location.reload();
        else reload();
      } catch (e) {
        window.UI.toast(e.message || "Upload failed", "err");
      } finally {
        btn.disabled = false; btn.textContent = "Upload file";
      }
    });
    return h("section", { class: "card src-up", id: "src-upload", "aria-label": "Quick file upload" },
      h("div", { class: "card-h" }, h("h2", null, "Quick upload (CSV or brand logo)"),
        K.help("COGS sheets, Shiprocket or Delhivery shipment reports, store exports, or your brand logo.")),
      h("div", { class: "src-up-grid" },
        h("label", { class: "src-fl" }, h("span", null, "What are you uploading?"), tgtSel),
        h("label", { class: "src-fl" }, h("span", null, "Choose file"), fileIn),
        btn),
      statusEl);
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    const pre = (ctx.params || [])[0] === "add" ? (ctx.params || [])[1] : null;   // #sources/add/<kind>, e.g. from Shipping
    const add = asCard(addPanel(d, ctx, reload, d.add.kinds.some((k) => k.id === pre) ? pre : null), "add", 12);
    const up = asCard(uploadPanel(ctx, reload), "upload", 12);
    // first time (no source in use): adding a source is the whole page. After that the sources and the flow lead, and
    // adding and uploading fold under them, as do the charts, the Claude apps and the admin detail.
    const first = !d.sources.some((e) => e.used);
    const addBody = h("div");
    const addBox = first ? null : K.disclose({ summary: "Add a source or upload a file", open: !!pre, body: addBody });
    const moreBody = h("div");
    let moreDrawn = false;
    const more = K.disclose({ summary: "Charts, Claude apps and admin", meta: `${d.admin.env.filter((k) => k.set).length} of ${d.admin.env.length} keys set`, body: moreBody });
    more.addEventListener("toggle", () => {
      if (!more.open || moreDrawn) return;
      moreDrawn = true;
      K.layout(moreBody, "sources-more", [statusCard(d), rowsCard(d), checksCard(d),
        asCard(connectorsPanel(d.connectors, ctx, reload), "apps", 4), asCard(adminPanel(d.admin), "admin", 12)]);
    });
    const toAdd = () => {
      if (addBox) addBox.open = true;
      add.scrollIntoView({ block: "start", behavior: "smooth" }); add.querySelector("select")?.focus({ preventScroll: true });
    };
    el.replaceChildren(takeaway(d, toAdd));
    if (first) K.layout(el, "sources-first", [add, up, flow(d), table(d)]);
    else {
      K.layout(el, "sources", [table(d), flow(d)]);
      K.layout(addBody, "sources-add", [add, up]);
      el.append(addBox);
    }
    el.append(more);
    if (pre) requestAnimationFrame(() => add.scrollIntoView({ block: "start" }));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "sources", label: "Sources", icon: ICON, render, keywords: "connections feeds store shopify woocommerce shiprocket cogs metabase",
    about: "Connect any source your brand uses (Meta, Shopify, WooCommerce, Custom API, COGS Sheet, Shiprocket, or any CSV), upload files directly, and inspect pipeline health." });
})();
