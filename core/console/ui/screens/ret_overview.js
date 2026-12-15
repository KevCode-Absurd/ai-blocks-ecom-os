/* Retention overview (#ret-overview): connections, stage, the core flows, audit, email share and the campaign calendar.
   Also defines window.RetDesk, the helpers the other Email & SMS screens share (push preview then confirm, checks,
   sources, status dots). Styles: screens/ret_overview.css (prefix ret-, shared pieces) and rov- (this screen).
   Routes: /api/desk/ret/... (core/console/retention_desk_routes.py). Nothing here sends a message to customers. */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h, fmt } = UI;

  /* ================================================================== shared helpers (window.RetDesk) */
  const arr = (x) => (Array.isArray(x) ? x : x && typeof x === "object" ? Object.values(x) : []);
  const txt = (x) => {
    if (x === null || x === undefined) return "";
    if (typeof x === "string" || typeof x === "number") return String(x);
    return String(x.message || x.text || x.label || x.title || x.name || x.fix || x.key || "");
  };
  const noDash = (s) => String(s || "").replace(/\u2014/g, ", ").replace(/\u2013/g, "-");
  const humanize = (k) => noDash(String(k || "").replace(/[_-]+/g, " ").replace(/^\w/, (c) => c.toUpperCase()));
  const pct = (v) => (v === null || v === undefined || v === "" || !Number.isFinite(+v) ? "n/a"
    : `${Math.round((+v <= 1 ? +v * 100 : +v) * 10) / 10}%`);
  const when = (iso) => {
    if (!iso) return "never";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  };
  const PLATFORM_NAME = { klaviyo: "Klaviyo", whatsapp: "WhatsApp Business", onesignal: "OneSignal" };
  const FLOW_STATUS = {
    live: ["Live", "ok"], live_on_platform: ["Live", "ok"], draft: ["Draft here", "draft"], draft_here: ["Draft here", "draft"],
    missing: ["Missing", "miss"], not_yet: ["Later", "later"],
  };

  /** a 7px dot + a word (DESIGN.md 7.1: status is a dot and a word, never a coloured fill) */
  function dot(word, tone = "") {
    return h("span", { class: ["ret-dot", tone && `is-${tone}`] }, h("i", { "aria-hidden": "true" }), h("span", null, word));
  }
  function flowStatus(raw) {
    const k = String(raw || "missing").toLowerCase().replace(/\s+/g, "_");
    const [word, tone] = FLOW_STATUS[k] || [humanize(k), ""];
    return dot(word, tone);
  }

  /** {ok, errors, warnings, stats} -> a list, errors first. Strings or {message|text|label, fix?} items. */
  function checks(lint, { empty = "Run Generate to see checks." } = {}) {
    if (!lint || typeof lint !== "object") return h("p", { class: "ret-muted" }, empty);
    const errs = arr(lint.errors), warns = arr(lint.warnings);
    const row = (x, tone, word) => h("li", { class: ["ret-check", `is-${tone}`] },
      dot(word, tone === "err" ? "miss" : tone === "warn" ? "draft" : "ok"),
      h("span", { class: "ret-check-t" }, noDash(txt(x))),
      x && typeof x === "object" && x.fix ? K.help(noDash(x.fix)) : null);
    if (!errs.length && !warns.length) {
      return h("ul", { class: "ret-checks" }, h("li", { class: "ret-check is-ok" }, dot("Passed", "ok"), h("span", { class: "ret-check-t" }, "Every check passed.")));
    }
    return h("ul", { class: "ret-checks" },
      errs.map((x) => row(x, "err", "Fix")),
      warns.map((x) => row(x, "warn", "Check")));
  }

  /** a quiet stats row from lint.stats; known keys get plain names */
  const STAT_NAMES = {
    chars: "Characters", characters: "Characters", length: "Characters", segments: "Segments", encoding: "Encoding",
    variables: "Variables", vars: "Variables", links: "Links", words: "Words", size_kb: "Size (KB)", html_kb: "Size (KB)",
    images: "Images", subject_chars: "Subject", preview_chars: "Preview text", body_chars: "Body", title_chars: "Title",
    per_segment: "Per segment",
  };
  function stats(st) {
    if (!st || typeof st !== "object") return null;
    const rows = Object.entries(st).filter(([, v]) => v !== null && v !== undefined && typeof v !== "object")
      .slice(0, 8).map(([k, v]) => ({ label: STAT_NAMES[k] || humanize(k), value: typeof v === "boolean" ? (v ? "Yes" : "No") : String(v) }));
    for (const [k, v] of Object.entries(st)) {
      if (Array.isArray(v) && v.every((x) => typeof x !== "object")) rows.push({ label: STAT_NAMES[k] || humanize(k), value: v.length ? v.join(", ") : "none" });
    }
    return rows.length ? K.stats(rows) : null;
  }

  /** "sources used" receipts: grounding.sources (+ product ids, proof) and cited cards */
  function sources(obj) {
    const g = (obj && obj.grounding) || {};
    const src = arr(g.sources), cards = arr(obj && obj.cards), prods = arr(g.product_ids), proof = arr(g.proof);
    if (!src.length && !cards.length && !prods.length && !proof.length) return h("p", { class: "ret-muted" }, "No sources yet.");
    const li = (x) => {
      const label = noDash(typeof x === "string" ? x : (x.label || x.title || x.path || x.file || x.source || x.url || ""));
      const url = x && typeof x === "object" && /^https:\/\//.test(String(x.url || "")) ? x.url : null;
      return h("li", null, url ? h("a", { href: url, target: "_blank", rel: "noopener" }, label) : label);
    };
    return h("div", { class: "ret-src" },
      src.length ? h("div", null, h("h4", null, "Brand files"), h("ul", null, src.map(li))) : null,
      prods.length ? h("div", null, h("h4", null, "Products"), h("ul", null, prods.map(li))) : null,
      proof.length ? h("div", null, h("h4", null, "Proof"), h("ul", null, proof.map(li))) : null,
      cards.length ? h("div", null, h("h4", null, "Playbook cards"), h("p", { class: "ret-cards" }, cards.map((c) => K.chip(txt(c), "line")))) : null);
  }

  /** hide anything that looks like a key, even if a payload ever carried one */
  const SECRET = /authorization|api[_-]?key|token|secret|password/i;
  function scrub(v, depth = 0) {
    if (depth > 12) return "...";
    if (Array.isArray(v)) return v.map((x) => scrub(x, depth + 1));
    if (v && typeof v === "object") {
      const o = {};
      for (const [k, x] of Object.entries(v)) o[k] = SECRET.test(k) ? "(hidden)" : scrub(x, depth + 1);
      return o;
    }
    return v;
  }
  function payloadSummary(p) {
    if (!p || typeof p !== "object") return humanize(String(p || ""));
    const bits = [];
    const method = p.method || p.verb, path = p.path || p.endpoint || p.url;
    if (method || path) bits.push([method, path].filter(Boolean).join(" "));
    const body = p.body || p.json || p.data || p.payload || {};
    const attrs = (body.data && body.data.attributes) || body.attributes || body;
    for (const k of ["name", "subject", "title", "category", "language", "status", "channel"]) {
      if (attrs && typeof attrs[k] === "string" && attrs[k]) bits.push(`${humanize(k)}: ${attrs[k]}`);
    }
    if (p.summary) bits.push(txt(p.summary));
    return noDash(bits.join(" · ") || "Payload");
  }

  const DRAFT_WORDS = {
    klaviyo: { btn: "Create draft in Klaviyo", what: "Creates a draft in Klaviyo. You decide there when, or if, to send it." },
    whatsapp: { btn: "Submit for review", what: "Sends the template to Meta for review. Meta approves or rejects it." },
    onesignal: { btn: "Save as OneSignal template", what: "Saves a template in OneSignal. No notification is sent." },
  };

  /** Push flow: POST push/preview, show the exact payload summary, warnings and any blocked reason, then (and only
      then) a confirm button that POSTs push with confirm: true. Nothing is sent or scheduled to customers. */
  async function push(ctx, { platform, objectType, objectId, title, onDone } = {}) {
    if (!objectId) { K.toast("Save or generate it first.", "warn"); return; }
    let pv;
    try {
      pv = await ctx.api("/api/desk/ret/push/preview", { method: "POST", body: { platform, object_type: objectType, object_id: objectId } });
    } catch (e) {
      K.toast(e.message || "Could not build the preview.", "err");
      return;
    }
    pv = pv || {};
    const words = DRAFT_WORDS[platform] || DRAFT_WORDS.klaviyo;
    const missing = arr(pv.missing_keys || pv.missing);
    const warns = arr(pv.warnings);
    const blocked = pv.blocked ? txt(pv.blocked) : (missing.length ? "Not set up yet" : "");
    const setupId = platform === "klaviyo" || platform === "whatsapp" ? platform : "";
    const payloads = arr(pv.payloads || pv.requests || (pv.payload ? [pv.payload] : []));
    UI.modal({
      title: title || `${PLATFORM_NAME[platform] || "Platform"}: check before you push`,
      body(b) {
        b.classList.add("ret-modal");
        b.append(
          h("p", { class: "ret-safe" }, h("strong", null, "Nothing is sent to customers."), " ", K.help(words.what)),
          blocked ? h("div", { class: "ret-blocked" }, dot("Blocked", "miss"),
            missing.length ? h("span", null, "Not set up yet") : h("span", null, "Cannot push yet ", K.help(noDash(blocked))),
            missing.length && setupId ? K.setup.button(setupId) : null) : null,
          h("h4", null, `What will be sent to ${PLATFORM_NAME[platform] || platform} (${payloads.length})`),
          payloads.length ? h("ol", { class: "ret-payloads" }, payloads.map((p) => h("li", null,
            h("span", null, payloadSummary(p)),
            h("details", null, h("summary", null, "Exact payload"),
              h("pre", { class: "ret-pre" }, JSON.stringify(scrub(p), null, 2).slice(0, 8000))))))
            : h("p", { class: "ret-muted" }, "No payload."),
          warns.length ? h("div", null, h("h4", null, "Warnings"), h("ul", { class: "ret-checks" }, warns.map((w) =>
            h("li", { class: "ret-check is-warn" }, dot("Check", "draft"), h("span", { class: "ret-check-t" }, noDash(txt(w))))))) : null);
      },
      actions: blocked ? [{ label: "Close", kind: "line" }] : [
        { label: "Cancel", kind: "line" },
        {
          label: words.btn, kind: "primary",
          async onClick() {
            try {
              const r = await ctx.api("/api/desk/ret/push", { method: "POST", body: { platform, object_type: objectType, object_id: objectId, confirm: true } });
              const link = r && (r.link || r.url || (arr(r.links)[0] && (arr(r.links)[0].url || arr(r.links)[0])));
              K.toast(platform === "whatsapp" ? "Submitted for review. Nothing was sent to customers." : "Draft created. Nothing was sent to customers.", "ok",
                link && /^https:\/\//.test(String(link)) ? { action: { label: "Open", onClick: () => window.open(String(link), "_blank", "noopener") } } : {});
              if (onDone) onDone(r);
            } catch (e) {
              K.toast(e.message || "Push failed.", "err");
              return false;
            }
            return true;
          },
        },
      ],
    });
  }

  /** product picker from the brand kit: checkbox chips with price; returns {el, get()} */
  function productPicker(kit, selected, onChange) {
    const prods = arr(kit && kit.products);
    const sel = new Set(arr(selected).map(String));
    if (!prods.length) return { el: h("p", { class: "ret-muted" }, "No products in the Brand Brain yet."), get: () => [] };
    const el = h("div", { class: "ret-prods" }, prods.slice(0, 40).map((p) => {
      const id = String(p.id || p.handle || p.title || "");
      const box = h("input", { type: "checkbox", checked: sel.has(id) || null });
      box.addEventListener("change", () => { if (box.checked) sel.add(id); else sel.delete(id); if (onChange) onChange([...sel]); });
      return h("label", { class: "ret-prod" }, box,
        p.image && /^(https:|\/)/.test(String(p.image)) ? h("img", { src: p.image, alt: "", loading: "lazy", width: "28", height: "28" }) : null,
        h("span", null, noDash(p.title || id), p.price ? h("small", { class: "ret-muted" }, ` ${p.price}`) : null));
    }));
    return { el, get: () => [...sel] };
  }

  /** a select from [{value, label}] or strings; first option "" = let the engine choose */
  function select(options, value, onChange, { auto = "Auto (best fit)", cls = "field sm" } = {}) {
    const opts = arr(options).map((o) => (typeof o === "string" ? { value: o, label: humanize(o) }
      : { value: String(o.key || o.value || o.id || ""), label: noDash(o.name || o.label || o.title || humanize(o.key || o.value || "")) }));
    const el = h("select", { class: cls },
      auto !== null ? h("option", { value: "" }, auto) : null,
      opts.map((o) => h("option", { value: o.value, selected: String(value || "") === o.value || null }, o.label)));
    el.addEventListener("change", () => onChange(el.value));
    return el;
  }

  window.RetDesk = { arr, txt, noDash, humanize, pct, when, dot, flowStatus, checks, stats, sources, push, productPicker, select, scrub, PLATFORM_NAME };

  /* ================================================================== the Retention screen */
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="5.5" width="17" height="13" rx="2.5"/><path d="m4 7 8 6 8-6"/></svg>';
  const ABOUT = {
    title: "Retention",
    body: "Email, SMS, WhatsApp and push at a glance: connections, live flows, audit fixes and the next 4 weeks. Nothing here sends to customers.",
  };
  const S = { token: 0, state: null, plan: null, busy: "" };
  let ROOT = null, CTX = null;

  function connections(st) {
    const raw = st.connections || st.platforms || {};
    const byKey = {};
    for (const [k, v] of Object.entries(Array.isArray(raw) ? Object.fromEntries(raw.map((x) => [x.platform || x.key, x])) : raw)) byKey[String(k).toLowerCase()] = v || {};
    return ["klaviyo", "whatsapp", "onesignal"].map((k) => ({ key: k, ...(byKey[k] || {}) }));
  }

  function connCard(c) {
    const has = !!(c.has_key || c.connected || c.ok);
    const last = c.last_pulled || c.pulled_at || (c.snapshot && c.snapshot.pulled_at) || null;
    const help = {
      klaviyo: "Reads flows, campaigns, lists and results. Read only. Not set up? Import a CSV from Klaviyo instead.",
      whatsapp: "Used only to send templates to Meta for review.",
      onesignal: "Used only to save push templates. No notification is sent.",
    }[c.key];
    const setupId = c.key === "klaviyo" || c.key === "whatsapp" ? c.key : "";
    const summary = c.summary || (c.snapshot && c.snapshot.summary) || null;
    const counts = summary && typeof summary === "object"
      ? Object.entries(summary).filter(([, v]) => typeof v === "number").slice(0, 3).map(([k, v]) => `${v} ${humanize(k).toLowerCase()}`).join(" · ")
      : "";
    return h("div", { class: "rov-conn" },
      h("div", { class: "rov-conn-h" }, h("strong", null, PLATFORM_NAME[c.key]), K.help(help)),
      dot(has ? "Key set" : "No key", has ? "ok" : "miss"),
      h("small", { class: "ret-muted" }, c.key === "klaviyo" ? `Last pulled ${when(last)}` : (has ? "Ready for drafts" : "Not set up yet")),
      counts ? h("small", { class: "ret-muted" }, counts) : null,
      !has && setupId ? h("div", { class: "rov-conn-a" }, K.setup.button(setupId, { onDone: () => load().then(draw).catch(() => {}) })) : null,
      c.key === "klaviyo" ? h("div", { class: "rov-conn-a" },
        has ? h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || null, title: "Read-only pull", onclick: () => runPull("klaviyo") },
          S.busy === "pull" ? "Pulling..." : "Pull") : null,
        K.rowMenu([
          { label: "Import CSV", hint: "A flows, campaigns or lists export from Klaviyo", disabled: !!S.busy, onClick: openImport },
        ], "More Klaviyo actions")) : null);
  }

  async function runPull(platform) {
    S.busy = "pull"; draw();
    try {
      await CTX.api("/api/desk/ret/pull", { method: "POST", body: { platform } });
      K.toast("Pulled from Klaviyo (read-only).", "ok");
      await load();
    } catch (e) { K.toast(e.message || "Pull failed.", "err"); }
    S.busy = ""; draw();
  }

  function openImport() {
    let kind = "flows", textEl, fileEl;
    UI.modal({
      title: "Import a Klaviyo CSV",
      body(b) {
        b.classList.add("ret-modal");
        const kindSel = select(["flows", "campaigns", "lists", "segments", "metrics"], kind, (v) => { kind = v || "flows"; }, { auto: null, cls: "field" });
        textEl = h("textarea", { class: "ret-ta", rows: "6", placeholder: "Paste the CSV here, or pick the file below" });
        fileEl = h("input", { type: "file", accept: ".csv,text/csv", class: "field" });
        fileEl.addEventListener("change", async () => { const f = fileEl.files && fileEl.files[0]; if (f) textEl.value = await f.text(); });
        b.append(h("p", { class: "ret-muted" }, "Export the report as CSV in Klaviyo."),
          h("label", { class: "ret-fl" }, h("span", null, "What it is"), kindSel),
          h("label", { class: "ret-fl" }, h("span", null, "CSV file"), fileEl),
          h("label", { class: "ret-fl" }, h("span", null, "Or paste"), textEl));
      },
      actions: [
        { label: "Cancel", kind: "line" },
        {
          label: "Import", kind: "primary",
          async onClick() {
            const csv = (textEl.value || "").trim();
            if (!csv) { K.toast("Paste the CSV or pick the file first.", "warn"); return false; }
            try {
              await CTX.api("/api/desk/ret/import", { method: "POST", body: { platform: "klaviyo", kind, csv_text: csv } });
              K.toast("Imported.", "ok");
              await load(); draw();
            } catch (e) { K.toast(e.message || "Import failed.", "err"); return false; }
            return true;
          },
        },
      ],
    });
  }

  async function runAudit() {
    S.busy = "audit"; draw();
    try {
      await CTX.api("/api/desk/ret/audit", { method: "POST", body: {} });
      K.toast("Audit done.", "ok");
      await load();
    } catch (e) { K.toast(e.message || "Audit failed.", "err"); }
    S.busy = ""; draw();
  }

  async function runCalendar() {
    S.busy = "cal"; draw();
    try {
      await CTX.api("/api/desk/ret/calendar", { method: "POST", body: { weeks: 4 } });
      K.toast("Planned the next 4 weeks.", "ok");
      await load();
    } catch (e) { K.toast(e.message || "Could not plan the calendar.", "err"); }
    S.busy = ""; draw();
  }

  function stageInfo(st) {
    const raw = st.stage || (S.plan && S.plan.stage) || null;
    const name = typeof raw === "string" ? raw : (raw && (raw.stage || raw.name)) || "";
    const basis = raw && typeof raw === "object" ? (raw.basis || raw.reason || (raw.monthly_orders != null ? `${raw.monthly_orders} orders a month` : "")) : (st.stage_basis || "");
    return { name, basis: txt(basis) };
  }

  function flowList(st) {
    const plan = S.plan || {};
    const list = arr(plan.flows || plan.recommended || st.flow_coverage || st.flows_plan || st.coverage);
    return list.map((f, i) => ({
      key: f.key || f.flow_key || "",
      name: f.name || humanize(f.key || f.flow_key),
      order: f.build_order || i + 1,
      status: f.status || "missing",
      fit: f.in_stage === false || f.recommended === false ? "later" : "",
      min: f.min_stage || "",
    })).sort((a, b) => a.order - b.order);
  }

  function flowsCard(st) {
    const flows = flowList(st);
    // the whole tile opens the flow's setup (it was one "Inspect" / "Configure" button per tile, all to the same place)
    const open = () => CTX.go("#control-center/env");
    const body = flows.length ? h("div", { class: "rov-flows" }, flows.map((f) => h("div", {
      class: ["rov-flow", "is-link", f.fit === "later" && "is-later"], role: "link", tabindex: "0",
      title: String(f.status).startsWith("live") ? "Inspect" : "Configure",
      onclick: open, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } },
    },
      h("div", { class: "rov-flow-h" }, h("span", { class: "rov-n num" }, String(f.order)), h("strong", null, noDash(f.name)), h("span", { class: "rov-chev", "aria-hidden": "true" }, "›")),
      h("div", { class: "rov-flow-s" }, flowStatus(f.status), f.min ? h("small", { class: "ret-muted" }, `${humanize(f.min)}+`) : null))))
      : K.emptyState(null, { art: "inbox", title: "No flow plan yet", action: { label: "Configure Connectors", onClick: () => CTX.go("#control-center/env") } });
    const live = flows.filter((f) => String(f.status).startsWith("live")).length;
    return K.card({ id: "rov-flows", title: "Core flows", span: 8, sub: flows.length ? `${live}/${flows.length} live` : "",
      help: "The automated messages every store needs, in build order. Live runs on the platform now. Draft here is built but not pushed.",
      body });
  }

  function stageCard(st) {
    const s = stageInfo(st);
    return K.card({ id: "rov-stage", title: "Stage", span: 4,
      help: "Set by the brand's monthly orders or revenue. It decides which flows to build first.",
      body: s.name ? h("div", { class: "rov-stage" }, h("b", { class: "rov-big" }, humanize(s.name)), s.basis ? (s.basis.split(/\s+/).length <= 8 ? h("small", { class: "ret-muted" }, noDash(s.basis)) : h("small", { class: "ret-muted" }, "How it is set ", K.help(noDash(s.basis)))) : null)
        : h("p", { class: "ret-muted" }, "Not known yet: add store orders on Data.") });
  }

  function auditCard(st) {
    const a = st.audit || st.last_audit || null;
    const score = a && Number.isFinite(+a.score) ? Math.round(+a.score) : null;
    const fixes = arr(a && (a.fixes || a.ranked_fixes)).slice(0, 8);
    const btn = a ? h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || null, onclick: runAudit }, S.busy === "audit" ? "Running..." : "Run again") : null;
    const body = !a ? K.emptyState(null, { art: "search", title: "No audit yet", action: { label: "Run audit", onClick: runAudit } })
      : h("div", { class: "rov-audit" },
        h("div", { class: "rov-score" }, h("b", { class: "rov-big num" }, score === null ? "n/a" : String(score)), h("small", { class: "ret-muted" }, `out of 100 · ${when(a.ran_at || a.created_at || a.at)}`)),
        fixes.length ? h("ol", { class: "rov-fixes" }, fixes.map((f) => h("li", null,
          h("strong", null, noDash(txt(f.label || f.title || f)), f.fix ? K.help(noDash(f.fix)) : null),
          h("span", { class: "rov-fix-meta" },
            f.area ? K.chip(humanize(f.area), "line") : null,
            arr(f.cards).slice(0, 2).map((c) => K.chip(txt(c), "line"))))))
          : h("p", { class: "ret-muted" }, "Nothing to fix. Every check passed."));
    return K.card({ id: "rov-audit", title: "Audit", span: 6, tools: btn ? [btn] : [],
      help: "Checks lists, flows, store link, sending domain, unsubscribe, spam rate and caps. Fixes are ranked by how much they matter.",
      body });
  }

  function shareCard(st) {
    const sh = st.email_share || st.email_revenue_share || null;
    const val = sh && (sh.value ?? sh.share);
    const bench = sh && (sh.benchmark ?? sh.target);
    const known = val !== null && val !== undefined && Number.isFinite(+val);
    const toPct = (v) => (+v <= 1 ? +v * 100 : +v);
    const box = h("div", { class: "rov-share" });
    if (known) {
      K.charts.bullet(box, { value: toPct(val), target: Number.isFinite(+bench) ? toPct(bench) : null, fmt: (v) => `${Math.round(v * 10) / 10}%`, label: "Email and SMS share of revenue" });
    }
    return K.card({ id: "rov-share", title: "Share of revenue", span: 6,
      help: `Email and SMS revenue as a share of store revenue${bench != null ? `, with this stage's benchmark${sh.card ? ` (card ${sh.card})` : ""}` : ""}. The platform's own number, so a ceiling.`,
      sub: known ? `${pct(val)}${bench != null ? ` vs ${pct(bench)}` : ""}` : "",
      body: known ? box : h("p", { class: "ret-muted" }, "Pull from Klaviyo or import a CSV.") });
  }

  function calendarCard(st) {
    const cal = st.calendar || null;
    const items = arr(cal && (cal.items || cal.campaigns || cal.sends));
    const btn = items.length ? h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || null, onclick: runCalendar }, S.busy === "cal" ? "Planning..." : "Plan again") : null;
    let body;
    if (!items.length) {
      body = K.emptyState(null, { art: "inbox", title: "No campaigns planned", action: { label: "Plan 4 weeks", onClick: runCalendar } });
    } else {
      const caps = arr(cal.caps || cal.frequency_caps).map((c) => (typeof c === "string" ? c : `${humanize(c.segment || c.key)}: ${c.max || c.cap} a week`));
      const list = h("div", { class: "rov-cal-list" });
      const row = (it) => h("div", { class: "rov-cal-row" },
          h("span", { class: "num rov-cal-d" }, it.date ? new Date(it.date).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) : (it.week ? `Week ${it.week}` : "")),
          h("span", { class: "rov-cal-n" }, h("strong", null, noDash(it.name || it.title || it.theme || "Campaign")),
            it.occasion ? h("small", { class: "ret-muted" }, ` ${noDash(it.occasion)}`) : null),
          h("span", { class: "rov-cal-m" },
            it.channel ? K.chip(humanize(it.channel), "line") : null,
            it.segment ? h("small", { class: "ret-muted" }, noDash(humanize(it.segment))) : null));
      // the first 8, then one "Show more" for the rest (up to 40, as before)
      const all = items.slice(0, 40);
      list.append(...all.slice(0, 8).map(row));
      const more = all.length > 8 ? h("button", { type: "button", class: "btn text sm", onclick: () => { list.append(...all.slice(8).map(row)); more.remove(); } }, `Show ${all.length - 8} more`) : null;
      body = h("div", { class: "rov-cal" }, list, more,
        caps.length ? h("p", { class: "ret-muted rov-caps" }, `Caps: ${caps.join(" · ")}`) : null);
    }
    return K.card({ id: "rov-cal", title: "Campaign calendar", span: 12, tools: btn ? [btn] : [],
      help: "Dated campaigns for the next weeks, with a cap per segment. A plan only: nothing is scheduled or sent.",
      body });
  }

  function header(st) {
    const flows = flowList(st);
    const live = flows.filter((f) => String(f.status).startsWith("live")).length;
    const drafts = flows.filter((f) => String(f.status).startsWith("draft")).length;
    const a = st.audit || st.last_audit || null;
    const sh = st.email_share || st.email_revenue_share || null;
    const s = stageInfo(st);
    const conns = connections(st);
    const connected = conns.filter((c) => c.has_key || c.connected).length;
    return K.takeaway({
      verdict: !flows.length ? "neutral" : live >= Math.min(3, flows.length) ? "good" : "attention",
      status: s.name ? `Stage: ${humanize(s.name)}` : "Stage not known",
      numbers: [
        { id: "rov-live", label: "Flows live", value: flows.length ? `${live}/${flows.length}` : "0", sub: drafts ? `${drafts} drafts here` : "on the platform" },
        { id: "rov-audit", label: "Audit score", value: a && Number.isFinite(+a.score) ? String(Math.round(+a.score)) : "n/a", sub: a ? "out of 100" : "not run" },
        { id: "rov-share", label: "Email share", value: sh && (sh.value ?? sh.share) != null ? pct(sh.value ?? sh.share) : "n/a", sub: sh && sh.benchmark != null ? `vs ${pct(sh.benchmark)}` : "of revenue" },
        { id: "rov-conn", label: "Connected", value: `${connected}/3`, sub: "platforms" },
      ],
    });
  }

  function draw() {
    if (!ROOT || !S.state) return;
    const st = S.state;
    ROOT.replaceChildren(header(st));
    K.layout(ROOT, "ret-overview", [
      K.card({ id: "rov-conns", title: "Connections", span: 12,
        help: "Platforms this brand reads from or saves drafts to. Key values are never shown.",
        body: h("div", { class: "rov-conns" }, connections(st).map(connCard)) }),
      flowsCard(st),
      stageCard(st),
      auditCard(st),
      shareCard(st),
      calendarCard(st),
    ]);
  }

  async function load() {
    const [st, plan] = await Promise.all([
      CTX.api("/api/desk/ret/state", { fresh: true }),
      CTX.api("/api/desk/ret/flows/plan", { fresh: true }).catch(() => null),
    ]);
    S.state = st || {};
    S.plan = plan;
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    try {
      await load();
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load Retention", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "ret-overview",
    label: "Retention",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "retention email sms whatsapp push klaviyo onesignal flows audit calendar repeat orders",
  });
})();
