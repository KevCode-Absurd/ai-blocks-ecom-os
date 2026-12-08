// Clients and pipeline (the agency CRM, core/crm, PRD-11): the pieces the CRM screens share. Loads before crm_today.js,
// crm_pipeline.js, crm_calls.js, crm_call.js, crm_reps.js, crm_learning.js, crm_contracts.js and crm_onboarding.js. Exposes window.CRMUI.
// Reads: GET /api/desk/crm/*, always fresh (public pages and webhooks change the CRM too). Writes: POST /api/desk/crm/*.
// Nothing here sends a message: a link comes back with a draft to copy. Styles: screens/crm.css (crm-).
(function () {
  const BASE = "/api/desk/crm/";
  let META = null;

  const UIx = () => window.UI;
  const h = (...a) => UIx().h(...a);

  function qs(q) {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(q || {})) if (v !== undefined && v !== null && v !== "") p.set(k, v);
    const s = p.toString();
    return s ? "?" + s : "";
  }
  const get = (path, q) => UIx().api(BASE + path + qs(q), { fresh: true });
  const post = (path, body) => UIx().api(BASE + path, { method: "POST", body: body || {} });

  async function meta(force) {
    if (!META || force) META = await get("meta");
    return META;
  }
  const isAgency = (ctx) => !!(ctx && ctx.brand && ctx.brand.install === "agency");

  /** Money in the agency's currency (CRM settings), not the brand's. A code prefix when the brand shows another
      currency, so the page's currency rewrite never changes it. */
  function money(v, { short = false } = {}) {
    if (v === null || v === undefined || v === "" || !Number.isFinite(+v)) return "-";
    const code = (META && META.settings && META.settings.currency) || "INR";
    const n = +v;
    let num;
    if (short && code === "INR" && Math.abs(n) >= 1e5) num = Math.abs(n) >= 1e7 ? (n / 1e7).toFixed(1).replace(/\.0$/, "") + "Cr" : (n / 1e5).toFixed(1).replace(/\.0$/, "") + "L";
    else if (short && Math.abs(n) >= 1e3 && code !== "INR") num = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n);
    else num = new Intl.NumberFormat(code === "INR" ? "en-IN" : "en", { maximumFractionDigits: 0 }).format(n);
    const brandCode = UIx().fmt.currency ? UIx().fmt.currency() : "INR";
    if (code === "INR" && brandCode === "INR") return "₹" + num;
    const sym = { USD: "$", EUR: "€", GBP: "£", AUD: "A$", CAD: "C$", SGD: "S$" }[code];
    return sym && code === brandCode ? sym + num : code + " " + num;
  }

  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function day(iso) {
    if (!iso) return "-";
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso));
    return m ? `${+m[3]} ${MON[+m[2] - 1]}` : String(iso);
  }
  function when(iso) {
    if (!iso) return "-";
    const t = /T(\d{2}:\d{2})/.exec(String(iso));
    return day(iso) + (t ? ", " + t[1] : "");
  }
  const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };

  const label = (list, id) => { const x = (list || []).find((s) => s.id === id); return x ? x.label : (id || "-"); };
  const stageLabel = (id) => label(META && META.stages, id);
  function stageChip(id) {
    const s = h("span", { class: ["crm-stage", "st-" + (id || "new")] }, h("i", { "aria-hidden": "true" }), stageLabel(id));
    return s;
  }
  const leadHref = (id) => "#crm-pipeline/lead/" + encodeURIComponent(id);
  const leadLink = (id, name) => h("a", { class: "crm-lead-a", href: leadHref(id) }, name || "Lead");

  async function copy(text, what = "Copied") {
    try { await navigator.clipboard.writeText(text); UIx().toast(what + "."); }
    catch (e) {
      const t = h("textarea", { style: { position: "fixed", opacity: 0 } }, text);
      document.body.append(t); t.select();
      try { document.execCommand("copy"); UIx().toast(what + "."); } catch (e2) { UIx().toast("Select the text and copy it.", "warn"); }
      t.remove();
    }
  }

  /** The link and the draft message, shown once. Nothing is sent. */
  function linkModal({ title, link, message, expires_at, local_only, note }) {
    UIx().modal({
      title: title || "Link ready",
      body: (el) => {
        el.classList.add("crm-linkm");
        const inp = h("input", { class: "field crm-mono", readonly: true, value: link, "aria-label": "Link", onclick: (e) => e.target.select() });
        const msg = h("textarea", { class: "field crm-msg", rows: 8, "aria-label": "Draft message" }, message || "");
        el.append(
          h("div", { class: "crm-row" }, inp, h("button", { class: "btn line sm", type: "button", onclick: () => copy(inp.value, "Link copied") }, "Copy link")),
          h("small", { class: "muted" }, `Works until ${when(expires_at)}. Making a new link stops this one.`),
          local_only ? h("p", { class: "crm-warn", role: "note" }, h("b", null, "This link only works on this computer. "),
            "Set a public web address in CRM settings (for example your Cloudflare tunnel) so the client can open it.") : null,
          note ? h("p", { class: "crm-note" }, note) : null,
          h("label", { class: "crm-lab" }, "Draft message (not sent: copy it into your email or chat)"),
          msg,
          h("div", { class: "crm-row end" }, h("button", { class: "btn line sm", type: "button", onclick: () => copy(msg.value, "Message copied") }, "Copy message")));
      },
      actions: [{ label: "Done", kind: "primary" }],
    });
  }

  function field(lab, input, hint) {
    return h("label", { class: "crm-f" }, h("span", null, lab), input, hint ? h("small", { class: "muted" }, hint) : null);
  }
  const sel = (opts, cur, attrs) => h("select", { class: "field", ...(attrs || {}) },
    opts.map((o) => h("option", { value: o.id, selected: o.id === cur || null }, o.label)));

  /** Add or edit a lead. Resolves with the saved lead, or null. */
  function leadForm(lead) {
    const M = META || {};
    const L = lead || {};
    return new Promise((resolve) => {
      let done = false;
      const team = (M.settings && M.settings.team) || [];
      const f = {
        brand_name: h("input", { class: "field", value: L.brand_name || "", required: true, autocomplete: "off" }),
        contact_name: h("input", { class: "field", value: L.contact_name || "", autocomplete: "off" }),
        email: h("input", { class: "field", type: "email", value: L.email || "", autocomplete: "off" }),
        phone: h("input", { class: "field", value: L.phone || "", autocomplete: "off" }),
        website: h("input", { class: "field", value: L.website || "", placeholder: "brand.com", autocomplete: "off" }),
        owner: h("input", { class: "field", value: L.owner || "", list: "crm-team", autocomplete: "off" }),
        source: sel([{ id: "", label: "Pick one" }, ...(M.sources || [])], L.source || ""),
        category: h("input", { class: "field", value: L.category || "", placeholder: "Skincare, jewellery, food", autocomplete: "off" }),
        service: sel([{ id: "", label: "Pick one" }, ...(M.services || [])], L.service || ""),
        stage: sel(M.stages || [], L.stage || "new"),
        deal_value: h("input", { class: "field", type: "number", min: 0, step: 1000, value: L.deal_value ?? "" }),
        next_action: h("input", { class: "field", value: L.next_action || "", placeholder: "Send the audit", autocomplete: "off" }),
        next_action_date: h("input", { class: "field", type: "date", value: L.next_action_date || "" }),
        hot: h("input", { type: "checkbox", checked: !!L.hot || null }),
        notes: h("textarea", { class: "field", rows: 3 }, L.notes || ""),
        lost_reason: h("input", { class: "field", value: L.lost_reason || "", autocomplete: "off" }),
      };
      UIx().modal({
        title: L.id ? "Edit lead" : "Add a lead",
        body: (el) => {
          el.classList.add("crm-form");
          el.append(
            h("datalist", { id: "crm-team" }, team.map((t) => h("option", { value: t }))),
            h("div", { class: "crm-grid2" },
              field("Brand", f.brand_name), field("Contact", f.contact_name),
              field("Email", f.email, "Same email or web domain merges into one lead"), field("Phone", f.phone),
              field("Website", f.website), field("Owner", f.owner),
              field("Source", f.source), field("Category", f.category),
              field("Service", f.service), field("Stage", f.stage),
              field("Monthly value", f.deal_value), field("Next step date", f.next_action_date)),
            field("Next step", f.next_action),
            h("label", { class: "crm-check" }, f.hot, " Hot lead"),
            field("Notes", f.notes),
            L.id ? field("Lost reason", f.lost_reason, "Only when the stage is Lost") : null);
          setTimeout(() => f.brand_name.focus(), 30);
        },
        actions: [
          { label: "Cancel", kind: "text", onClick: () => { done = true; resolve(null); } },
          { label: L.id ? "Save" : "Add lead", kind: "primary", onClick: async () => {
            const v = {};
            for (const [k, inp] of Object.entries(f)) v[k] = inp.type === "checkbox" ? inp.checked : inp.value.trim();
            if (!v.brand_name) { f.brand_name.focus(); UIx().toast("Type the brand name.", "warn"); return false; }
            v.deal_value = v.deal_value === "" ? null : +v.deal_value;
            if (!L.id) delete v.lost_reason;
            const r = L.id ? await post("lead/update", { id: L.id, patch: v }) : await post("lead/add", { lead: v });
            UIx().toast(L.id ? "Saved." : r.merged ? "Matched an existing lead by email or domain: added the new details to it." : "Lead added.");
            done = true; resolve(r.lead);
          } }],
      });
      // closing with Esc or the scrim resolves null
      const stop = setInterval(() => { if (!document.querySelector(".modal") && !done) { clearInterval(stop); resolve(null); } else if (done) clearInterval(stop); }, 400);
    });
  }

  const IMPORTS = [
    { id: "csv", label: "Leads CSV", hint: "Any sheet with columns like brand, name, email, phone, website, source, value, next step, date.", file: ".csv,.tsv,.txt" },
    { id: "calendly_csv", label: "Calendly CSV", hint: "Calendly > Scheduled events > Export. Bookings become calls; no-shows are marked.", file: ".csv" },
    { id: "calendly_json", label: "Calendly webhook body", hint: "Paste one invitee.created or invitee.canceled body (or a list). For live bookings, see Settings > webhooks.", file: ".json" },
    { id: "ics", label: "Google Calendar file", hint: "Google Calendar > Settings > Import and export > Export, or any .ics file. Read only. Calls with guests outside your domain become leads.", file: ".ics" },
    { id: "ics_url", label: "Google Calendar feed", hint: "The calendar's secret address in iCal format (read only). Left empty, the GCAL_ICS_URL in agency/.env is used.", url: true },
    { id: "meta_csv", label: "Meta lead form CSV", hint: "Meta Business Suite > Instant forms > Download leads. UTF-16 files are fine.", file: ".csv,.tsv,.txt" },
    { id: "meta_json", label: "Meta lead webhook body", hint: "Paste a leadgen webhook body or one lead's field data. Read only.", file: ".json" },
  ];

  /** The import drawer: pick a kind, drop or paste. onDone(result) after each import. */
  function importDrawer(onDone) {
    UIx().drawer({
      title: "Bring in leads", sub: "Read only. Same email, then same web domain, merges into one lead.",
      body: (el) => {
        el.classList.add("crm-imp");
        let kind = IMPORTS[0];
        const hint = h("p", { class: "muted crm-small" });
        const area = h("textarea", { class: "field crm-paste", rows: 10, placeholder: "Paste here, or choose a file", "aria-label": "Paste" });
        const url = h("input", { class: "field", type: "url", placeholder: "https://calendar.google.com/calendar/ical/.../basic.ics", autocomplete: "off", "aria-label": "Feed address" });
        const match = h("input", { class: "field", placeholder: "Only events whose title has this word (optional)", autocomplete: "off", "aria-label": "Title filter" });
        const file = h("input", { type: "file", class: "crm-file", "aria-label": "File" });
        const out = h("div", { class: "crm-imp-out", "aria-live": "polite" });
        const kindSel = sel(IMPORTS, kind.id, { "aria-label": "What are you bringing in" });
        function sync() {
          kind = IMPORTS.find((k) => k.id === kindSel.value) || IMPORTS[0];
          hint.textContent = kind.hint;
          url.hidden = !kind.url; area.hidden = !!kind.url; file.hidden = !!kind.url;
          match.hidden = !(kind.id === "ics" || kind.id === "ics_url");
          if (kind.file) file.accept = kind.file;
        }
        kindSel.addEventListener("change", sync);
        file.addEventListener("change", async () => {
          const fl = file.files && file.files[0];
          if (!fl) return;
          if (fl.size > 20e6) { UIx().toast("That file is over 20 MB.", "warn"); return; }
          const buf = await fl.arrayBuffer();
          const b = new Uint8Array(buf);
          const enc = b[0] === 0xff && b[1] === 0xfe ? "utf-16le" : b[0] === 0xfe && b[1] === 0xff ? "utf-16be" : "utf-8";
          area.value = new TextDecoder(enc).decode(buf);
        });
        const go = h("button", { class: "btn primary sm", type: "button", onclick: async () => {
          go.disabled = true;
          try {
            const r = await post("import", { kind: kind.id, text: area.value, url: url.value.trim(), match: match.value.trim() });
            out.replaceChildren(resultView(r));
            onDone && onDone(r);
          } catch (e) { UIx().toast(e.message, "err"); }
          finally { go.disabled = false; }
        } }, "Bring in");
        sync();
        el.append(field("What are you bringing in", kindSel), hint, file, area, url, match, h("div", { class: "crm-row end" }, go), out);
      },
    });
  }

  function resultView(r) {
    if (!r) return h("span");
    if (Array.isArray(r.results)) {
      const n = r.results.length;
      return h("p", { class: "crm-small" }, `${n} ${n === 1 ? "booking" : "bookings"} read. ` + r.results.map((x) => x.action || x.status || "done").join(", "));
    }
    const bits = [];
    for (const [k, lab] of [["events", "events read"], ["added", "new"], ["leads", "leads"], ["merged", "merged"], ["calls", "calls"], ["skipped", "skipped"], ["waiting", "waiting for a token"]]) {
      if (r[k] !== undefined && r[k] !== null) bits.push(`${Array.isArray(r[k]) ? r[k].length : r[k]} ${lab}`);
    }
    const errs = (r.errors || []).slice(0, 5);
    return h("div", null, h("p", { class: "crm-small" }, bits.join(" · ") || "Done."),
      errs.length ? h("ul", { class: "crm-errs" }, errs.map((e) => h("li", null, typeof e === "string" ? e : (e.row ? `Row ${e.row}: ` : "") + (e.error || e.reason || JSON.stringify(e))))) : null);
  }

  /** CRM settings (owner): agency details, the public address for links, the team, money and link days. */
  function settingsDrawer(onDone) {
    const M = META || {};
    const S = M.settings || {};
    UIx().drawer({
      title: "CRM settings", sub: "Owner only. Used on proposals, contracts and the access page.",
      body: (el) => {
        el.classList.add("crm-form");
        const f = {
          agency_name: h("input", { class: "field", value: S.agency_name || "", autocomplete: "off" }),
          agency_email: h("input", { class: "field", type: "email", value: S.agency_email || "", autocomplete: "off" }),
          meta_business_id: h("input", { class: "field", value: S.meta_business_id || "", inputmode: "numeric", autocomplete: "off" }),
          public_url: h("input", { class: "field", type: "url", value: S.public_url || "", placeholder: "https://crm.youragency.com", autocomplete: "off" }),
          currency: h("input", { class: "field", value: S.currency || "INR", maxlength: 3, autocomplete: "off" }),
          high_value_at: h("input", { class: "field", type: "number", min: 0, value: S.high_value_at ?? "" }),
          team: h("input", { class: "field", value: (S.team || []).join(", "), placeholder: "Asha, Ravi", autocomplete: "off" }),
          sign_days: h("input", { class: "field", type: "number", min: 1, max: 90, value: S.sign_days ?? 14 }),
          onboard_days: h("input", { class: "field", type: "number", min: 1, max: 90, value: S.onboard_days ?? 30 }),
          reps: h("textarea", { class: "field", rows: 4, placeholder: "Asha Rao, asha@youragency.com, manager\nRavi Sen, ravi@youragency.com", "aria-label": "Sales reps" },
            (S.reps || []).map((r) => [r.name, r.email, r.manager ? "manager" : ""].filter(Boolean).join(", ")).join("\n")),
          competitors: h("input", { class: "field", value: (S.competitors || []).join(", "), placeholder: "Other agencies prospects mention", autocomplete: "off" }),
        };
        const keys = (M.agency_keys || {});
        const save = h("button", { class: "btn primary sm", type: "button", onclick: async () => {
          save.disabled = true;
          try {
            const patch = {};
            for (const [k, inp] of Object.entries(f)) patch[k] = inp.value.trim();
            patch.team = patch.team ? patch.team.split(",").map((x) => x.trim()).filter(Boolean) : [];
            patch.reps = patch.reps.split("\n").map((line) => line.split(",").map((x) => x.trim())).filter((p) => p[0])
              .map((p) => ({ name: p[0], email: p.find((x) => x.includes("@")) || "", manager: p.some((x) => x.toLowerCase() === "manager") }));
            patch.competitors = patch.competitors ? patch.competitors.split(",").map((x) => x.trim()).filter(Boolean) : [];
            for (const k of ["high_value_at", "sign_days", "onboard_days"]) patch[k] = patch[k] === "" ? null : +patch[k];
            patch.currency = patch.currency.toUpperCase();
            await post("settings", { patch });
            await meta(true);
            UIx().toast("Settings saved.");
            onDone && onDone();
          } catch (e) { UIx().toast(e.message, "err"); }
          finally { save.disabled = false; }
        } }, "Save settings");
        el.append(
          h("div", { class: "crm-grid2" },
            field("Agency name", f.agency_name), field("Agency email", f.agency_email, "Shown to clients on the access page"),
            field("Meta Business ID", f.meta_business_id, "Clients add this as a partner"), field("Currency", f.currency, "Three letters, like INR or USD"),
            field("High value from", f.high_value_at, "Monthly value for the High value filter"), field("Team", f.team, "Names, comma between"),
            field("Signing link days", f.sign_days), field("Access link days", f.onboard_days)),
          field("Public web address", f.public_url, "Where clients open signing and access pages, for example a Cloudflare tunnel to this console. Must start with https://. Without it, links only work on this computer."),
          field("Sales reps", f.reps, "One a line: name, email, and manager for those who see every call. A rep signed in with that email sees only their own calls."),
          field("Other agencies to listen for", f.competitors, "Names, comma between. Calls that mention them are marked."),
          h("div", { class: "crm-row end" }, save),
          h("h3", { class: "crm-h3" }, "Keys in agency/.env"),
          h("p", { class: "muted crm-small" }, "Set or not. The console never shows a key. Add them to agency/.env yourself, then reload."),
          h("ul", { class: "crm-keys" }, Object.entries(keys).map(([k, on]) => h("li", null, h("code", null, k), on ? K().chip("Set", "good") : K().chip("Not set", "line")))),
          h("h3", { class: "crm-h3" }, "Live bookings and leads (optional)"),
          h("p", { class: "muted crm-small" },
            "Calendly webhook: point it at <public address>/p/hook/calendly and put its signing key in CALENDLY_WEBHOOK_SIGNING_KEY. ",
            "Meta lead forms: point the app's leadgen webhook at <public address>/p/hook/meta, with META_WEBHOOK_VERIFY_TOKEN and META_APP_SECRET. ",
            "Add META_LEADS_ACCESS_TOKEN (leads_retrieval, read only) so each lead's answers are fetched. Without these, use the CSV imports."));
      },
    });
  }

  const K = () => window.K;

  function notAgency(el, msg) {
    K().emptyState(el, { art: "plug", title: "Clients and pipeline is for agency installs",
      hint: msg || "This install runs one brand. Your access checklist is on the Checklist screen.",
      action: { label: "Open the checklist", href: "#access" } });
  }

  /** "2 of 7" bar for onboarding items */
  function progress(done, total) {
    const pct = total ? Math.round((100 * done) / total) : 0;
    return h("span", { class: "crm-prog", title: `${done} of ${total}` }, h("span", { class: "crm-prog-t", "aria-hidden": "true" }, h("i", { style: { width: pct + "%" } })), h("b", { class: "num" }, `${done}/${total}`));
  }

  window.CRMUI = { get, post, meta, isAgency, money, day, when, todayIso, label, stageLabel, stageChip, leadHref, leadLink, copy,
    linkModal, leadForm, importDrawer, settingsDrawer, notAgency, progress, field, sel, resultView,
    get META() { return META; } };
})();
