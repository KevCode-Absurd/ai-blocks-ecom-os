/* Sources: where every number comes from, how it gets here, and how to add a source.
   1. The flow map: one lane per source, read left to right: source, how it comes, where it lands, the warehouse, the
      checks, the screens that use it. A node is green when that step works, red when it is missing or broken, grey
      when the brand does not use it. Choose a node for the full detail.
   2. The sources table: status, last good day, rows, a link to the source itself, and a "why it matters" tip.
   3. Claude connectors (`claude mcp list`, cached; Refresh runs it again in the background) and the admin block
      (.env slots as set or not set, who gets messages, masked, the schedule, people).
   4. Add a source: pick what and how; the checklist says what to give; Save merges it into connections.yaml (with a .bak).
   Reads GET /api/sources and /api/sources/connectors. Writes POST /api/sources/add and /api/sources/connectors/refresh. */
(() => {
  "use strict";
  const { h, fmt, info } = window.UI;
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

  function render(el, ctx) {
    el.classList.add("src");
    clearTimeout(timer);
    window.UI.skeleton(el, ["big", "row", "row", "row", "row"]);
    return ctx.api("/api/sources").then((d) => draw(el, d, ctx), (e) => window.UI.empty(el, { title: "Could not read the sources", hint: e.message, icon: "error" }));
  }

  const dot = (t, label) => h("i", { class: ["src-dot", t], role: "img", "aria-label": label });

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
    const used = d.sources.filter((e) => e.used), ok = used.filter((e) => e.status === "ok").length;
    const bad = used.filter((e) => e.status !== "ok");
    const say = !used.length ? "No sources set up yet." : bad.length ? `${ok} of ${used.length} sources working. ${bad.map((e) => `${e.name}: ${e.status_label.toLowerCase()}`).join("; ")}.`
      : `All ${used.length} sources working. The newest day is ${fmt.date(used.map((e) => e.newest).filter(Boolean).sort().pop() || d.today)}.`;
    return h("section", { class: "card src-map", "aria-label": "Flow map" },
      h("div", { class: "card-h" }, h("h2", null, "How your data flows"),
        info("Each row is one source, read left to right: where it comes from, how it gets here, the file it lands in, the warehouse table, the checks each sync runs, and the screens that show it. Green works, red is missing or broken, grey is not used. Choose any box for the detail."),
        h("span", { class: "grow" }),
        h("span", { class: "src-sub num" }, d.last_sync && d.last_sync.finished ? `last sync ${when(d.last_sync.finished)}` : "no sync yet")),
      h("p", { class: ["src-say", bad.length && "bad"] }, say),
      h("div", { class: "src-fw" }, grid),
      h("p", { class: "src-key" }, dot("ok", ""), "Works", dot("bad", ""), "Missing or broken", dot("off", ""), "Not used"));
  }

  /* ------------------------------------------------------------ 2. the table */
  function table(d) {
    const rows = d.sources.map((e) => {
      const t = tone(e.status);
      const tr = h("tr", { class: !e.used ? "off" : null, tabindex: "0", "aria-label": `${e.name}, ${e.status_label}. Open the detail.` },
        h("td", null, h("span", { class: "src-st" }, dot(t, e.status_label), e.status_label)),
        h("td", { class: "src-name" }, h("span", null, e.name), info(e.why, { label: `Why ${e.name.toLowerCase()} matters` })),
        h("td", { class: "src-how" }, h("b", null, e.route_label), h("small", null, e.route_detail)),
        h("td", { class: "num" }, e.newest ? fmt.date(e.newest) : h("span", { class: "muted" }, e.used ? "nothing yet" : "—")),
        h("td", { class: "n" }, e.rows === null || e.rows === undefined ? "—" : fmt.num(e.rows)),
        h("td", null, e.link ? h("a", { href: e.link.url, target: "_blank", rel: "noopener noreferrer", class: "src-out", onclick: (ev) => ev.stopPropagation() }, e.link.label, " ↗") : h("span", { class: "muted" }, "—")));
      tr.addEventListener("click", () => detail(e));
      tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); detail(e); } });
      return tr;
    });
    return h("section", { class: "card src-tbl", "aria-label": "Sources" },
      h("div", { class: "card-h" }, h("h2", null, "Sources", h("span", { class: "n num" }, String(d.sources.filter((e) => e.used).length))),
        info("Every source the agent reads, or could read. Last good day is the newest day it holds. Choose a row for the files, tables, checks and keys behind it.")),
      h("div", { class: "src-tw" }, h("table", { class: "led" },
        h("thead", null, h("tr", null, ["Status", "Source", "How it comes", "Last good day", "Rows", "Link"].map((c, i) => h("th", { scope: "col", class: i === 4 ? "n" : null }, c)))),
        h("tbody", null, rows))));
  }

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
          info("The apps linked to your Claude (claude.ai, Settings > Connectors) that the nightly Claude run can use. Checked with claude mcp list, which takes up to a minute. Only names and status are shown, never a server's address or key."),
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
      h("div", { class: "card-h" }, h("h2", null, "Admin"), info("Keys, who gets messages, when things run, and who has access. Read only here.")),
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

  /* ------------------------------------------------------------ 4. add a source */
  function addPanel(d, ctx, reload) {
    const kinds = d.add.kinds;
    const kSel = h("select", { class: "field", "aria-label": "What to add" }, kinds.map((k) => h("option", { value: k.id }, k.label)));
    const rSel = h("select", { class: "field", "aria-label": "How it comes" });
    const fieldsBox = h("div", { class: "src-ff" });
    const check = h("div", { class: "src-check", "aria-live": "polite" });
    const save = h("button", { type: "button", class: "btn primary sm", disabled: true }, "Save");
    let inputs = {}, token = 0, qt = 0;
    const kind = () => kinds.find((k) => k.id === kSel.value);
    const route = () => kind().routes.find((r) => r.id === rSel.value);
    const body = (saveIt) => ({ kind: kSel.value, route: rSel.value, save: saveIt,
      fields: Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value.trim()]).filter(([, v]) => v)) });

    function routes() {
      rSel.replaceChildren(...kind().routes.map((r) => h("option", { value: r.id }, r.label)));
      fieldsFor();
    }
    function fieldsFor() {
      inputs = {};
      const fs = route().fields;
      fieldsBox.replaceChildren(...(fs.length ? fs.map((f) => {
        const id = `src-f-${f.name}`;
        const el = h("input", { id, class: "field", type: "text", placeholder: f.placeholder || "", autocomplete: "off", spellcheck: "false" });
        el.addEventListener("input", () => { clearTimeout(qt); qt = setTimeout(preview, 300); });
        inputs[f.name] = el;
        return h("label", { class: "src-fl", for: id }, h("span", null, f.label, f.required ? null : h("small", null, " optional")), el, f.hint ? h("small", { class: "muted" }, f.hint) : null);
      }) : [h("p", { class: "src-p muted" }, "Nothing to type for this one.")]));
      preview();
    }
    async function preview() {
      const my = ++token;
      let r;
      try { r = await ctx.api("/api/sources/add", { method: "POST", body: body(false) }); }
      catch (e) { if (my === token) { check.replaceChildren(h("p", { class: "src-msg bad" }, e.message)); save.disabled = true; } return; }
      if (my !== token) return;
      paintCheck(r);
    }
    function paintCheck(r) {
      const li = (ok, ...kids) => h("li", null, dot(ok ? "ok" : "off", ok ? "done" : "to do"), ...kids);
      check.replaceChildren(
        h("h3", null, "What you give"),
        h("ol", { class: "src-steps" },
          r.connector ? li(false, h("span", null, "Turn on ", h("b", null, r.connector), " in claude.ai, Settings > Connectors.")) : null,
          r.env.length ? li(r.env.every((k) => k.set), h("span", null, "In ", h("code", null, d.admin.env_file), ": ",
            r.env.map((k, i) => [i ? ", " : "", h("code", null, k.name + "="), k.set ? " (set)" : ""]))) : null,
          r.files.map((f) => li(f.exists, h("span", null, "File ", h("code", null, f.path), f.exists ? " (there)" : " (not there yet)"))),
          r.steps.map((s) => h("li", { class: "plain" }, s))),
        r.missing.length ? h("p", { class: "src-msg" }, "Still needed: " + r.missing.map((m) => (route().fields.find((f) => f.name === m) || { label: m }).label.toLowerCase()).join(", ") + ".")
          : h("p", { class: "src-msg" }, `Save writes this to ${r.file} and keeps a copy of the old file first.`));
      save.disabled = !r.complete;
    }
    save.addEventListener("click", async () => {
      save.disabled = true;
      try {
        const r = await ctx.api("/api/sources/add", { method: "POST", body: body(true) });
        if (r.saved) { window.UI.toast(`Saved ${r.label} to connections.yaml.${r.backup ? " The old file is kept as " + r.backup.split("/").pop() + "." : ""}`, "ok", { ms: 6000 }); reload(); }
        else { paintCheck(r); window.UI.toast("Not saved yet: fill in what is still needed.", "warn"); }
      } catch (e) { window.UI.toast(e.message, "err"); save.disabled = false; }
    });
    kSel.addEventListener("change", routes);
    rSel.addEventListener("change", fieldsFor);
    routes();
    return h("section", { class: "card src-add", "aria-label": "Add a source" },
      h("div", { class: "card-h" }, h("h2", null, "Add a source"),
        info("Pick what to add and how it comes. The list shows what you need to give. Keys always go in the brand's .env file, never here. Save merges it into connections.yaml.")),
      h("div", { class: "src-addg" },
        h("div", { class: "src-form" },
          h("label", { class: "src-fl" }, h("span", null, "What"), kSel),
          h("label", { class: "src-fl" }, h("span", null, "How it comes"), rSel),
          fieldsBox,
          h("div", { class: "src-act" }, save)),
        check));
  }

  function draw(el, d, ctx) {
    const reload = () => render(el, ctx);
    el.replaceChildren(flow(d), table(d),
      h("div", { class: "src-two" }, connectorsPanel(d.connectors, ctx, reload), adminPanel(d.admin)),
      addPanel(d, ctx, reload));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "sources", label: "Sources", icon: ICON, render, keywords: "connections feeds store shopify metabase" });
})();
