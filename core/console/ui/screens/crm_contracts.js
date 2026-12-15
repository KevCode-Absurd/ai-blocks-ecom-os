// Contracts (agency CRM, PRD-11): proposals and agreements from markdown templates with fields. A draft can change; making
// the signing link freezes it and records its hash. The client opens one page (no password), types their name and ticks
// agree: a simple electronic signature with the time, a hashed IP and the document hash, kept as a signed HTML record.
// Nothing is sent from here: the link comes with a draft message to copy. #crm-contracts/<id> opens one document.
// GET /api/desk/crm/docs | doc?id | doc/record?id; POST doc/create | doc/update | doc/link | doc/void | template/save.
// Agency installs only. Styles: screens/crm.css.
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3.5h7l4 4v13H7z"/><path d="M14 3.5v4h4M9.5 12h6M9.5 15.5h4"/><path d="m4 19.5 2.5-1 .5 1.5"/></svg>';
  const FIELD_LABEL = { situation: "Where they are now", scope: "What you will do", fee: "Monthly fee", fee_note: "Fee note",
    start_date: "Start date", term_months: "Months", notice_days: "Notice days", payment_days: "Days to pay", other_terms: "Other terms",
    agency_name: "Agency name", brand_name: "Brand", contact_name: "Contact", today: "Date" };
  const LONG = new Set(["situation", "scope", "other_terms", "fee_note"]);

  async function render(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    el.classList.add("crm");
    if (!C.isAgency(ctx)) { C.notAgency(el); return; }
    K.skeleton(el, "dashboard");
    try { await C.meta(); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load documents", hint: e.message }); return; }
    if (ctx.params && ctx.params[0]) return one(el, ctx, decodeURIComponent(ctx.params[0]));
    return list(el, ctx);
  }

  const note = (h, text) => h("p", { class: "crm-note", role: "note" }, text);

  async function list(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    let D, leads;
    try { [D, leads] = await Promise.all([C.get("docs"), C.get("leads")]); }
    catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load documents", hint: e.message }); return; }
    const docs = D.documents;
    const by = (s) => docs.filter((d) => d.status === s && !d.expired).length;
    const signed = docs.filter((d) => d.status === "signed");
    const valueSigned = signed.filter((d) => d.kind === "contract").length;

    async function newDoc() {
      if (!leads.leads.length) { UI.toast("Add a lead first.", "warn"); return; }
      UI.modal({ title: "New document",
        body: (b) => {
          b.classList.add("crm-form");
          const lead = C.sel(leads.leads.map((l) => ({ id: l.id, label: l.brand_name })), leads.leads[0].id, { "aria-label": "Lead" });
          const tpl = C.sel(D.templates.map((t) => ({ id: t.id, label: `${t.title} (${t.kind})` })), D.templates[0].id, { "aria-label": "Template" });
          b.append(C.field("For", lead), C.field("Template", tpl));
          b._get = () => { const t = D.templates.find((x) => x.id === tpl.value); return { lead_id: lead.value, kind: t.kind, template: t.id }; };
        },
        actions: [{ label: "Cancel", kind: "text" }, { label: "Make draft", kind: "primary", onClick: async ({ el: b }) => {
          const d = await C.post("doc/create", b._get()); location.hash = "#crm-contracts/" + encodeURIComponent(d.id);
        } }] });
    }

    el.replaceChildren(K.takeaway({
      status: by("viewed") ? `${by("viewed")} opened, not signed` : "Up to date",
      numbers: [
        { id: "dc-draft", label: "Drafts", value: String(by("draft")) },
        { id: "dc-sent", label: "Sent", value: String(by("sent") + by("viewed")), sub: `${by("viewed")} opened` },
        { id: "dc-signed", label: "Signed", value: String(signed.length), sub: `${valueSigned} agreements` },
        { id: "dc-exp", label: "Links expired", value: String(docs.filter((d) => d.expired).length), sub: "make a new link" },
      ],
      tools: [h("button", { class: "btn primary sm", type: "button", onclick: newDoc }, "New document")],
    }));

    const tbl = h("div", { class: "crm-tablewrap" });
    if (docs.length) {
      tbl.append(h("table", { class: "t crm-t" },
        h("thead", null, h("tr", null, ["Document", "Lead", "Status", "Made", "Sent", "Signed", "Link ends"].map((x) => h("th", null, x)))),
        h("tbody", null, docs.map((d) => h("tr", null,
          h("td", null, h("a", { class: "crm-lead-a", href: "#crm-contracts/" + encodeURIComponent(d.id) }, d.title || d.kind), h("small", { class: "muted crm-block" }, d.kind)),
          h("td", null, C.leadLink(d.lead_id, d.brand_name)),
          h("td", null, statusChip(d)),
          h("td", null, C.day(d.created_at)), h("td", null, C.day(d.sent_at)),
          h("td", null, d.signed_at ? `${C.day(d.signed_at)} · ${d.signer_name || ""}` : "-"),
          h("td", { class: d.expired ? "late" : null }, d.status === "sent" || d.status === "viewed" ? C.day(d.expires_at) : "-"))))));
    } else K.emptyState(tbl, { art: "inbox", title: "No proposals or contracts yet", hint: "Make one from a lead, or here.", action: { label: "New document", onClick: newDoc } });

    // templates are set up once: folded away behind a details row
    const tplBox = K.disclose({ summary: `${D.templates.length} ${D.templates.length === 1 ? "template" : "templates"}`,
      hint: `${D.templates.filter((t) => !t.builtin).length} of your own`,
      body: h("div", { class: "crm-form" },
        h("ul", { class: "crm-plain" }, D.templates.map((t) => h("li", null, h("b", null, t.title), h("small", { class: "muted" }, ` ${t.kind} · ${t.builtin ? "built in" : "yours"} · fields: ${t.fields.join(", ")}`)))),
        h("button", { class: "btn line sm", type: "button", onclick: () => editTemplate(D.templates) }, "Add your own template")) });

    K.layout(el, "crm-contracts", [
      K.card({ id: "docs", title: "Documents", span: 12, body: tbl,
        help: { title: "About signing", body: `${D.esign_note || ""} Signing keeps the typed name, the time, a hashed IP and the document's hash.`.trim() } }),
      K.card({ id: "tpl", title: "Templates", span: 12, help: "Markdown with {{fields}}. Built-in fields: agency_name, brand_name, contact_name, today. Owner only to add.", body: tplBox }),
    ]);
  }

  function statusChip(d) {
    const K = window.K;
    if (d.status === "signed") return K.chip("Signed", "good");
    if (d.expired) return K.chip("Link expired", "attention");
    return K.chip({ draft: "Draft", sent: "Sent", viewed: "Opened", void: "Voided" }[d.status] || d.status, "line");
  }

  function editTemplate(templates) {
    const h = UI.h, C = window.CRMUI;
    UI.modal({ title: "Add a template",
      body: (b) => {
        b.classList.add("crm-form");
        const from = C.sel(templates.map((t) => ({ id: t.id, label: "Start from " + t.title })), templates[0].id, { "aria-label": "Start from" });
        const name = h("input", { class: "field", placeholder: "retainer", "aria-label": "Name", autocomplete: "off" });
        const kind = C.sel([{ id: "proposal", label: "Proposal" }, { id: "contract", label: "Contract" }], "proposal", { "aria-label": "Kind" });
        const body = h("textarea", { class: "field crm-mono", rows: 16, "aria-label": "Template" }, templates[0].body);
        from.addEventListener("change", () => { const t = templates.find((x) => x.id === from.value); body.value = t.body; kind.value = t.kind; });
        b.append(h("div", { class: "crm-grid2" }, C.field("Name", name), C.field("Kind", kind)), C.field("Start from", from),
          C.field("Markdown", body, "Use {{field_name}} for blanks.", "Each blank shows as a field on every draft."));
        b._get = () => ({ name: name.value.trim(), kind: kind.value, body: body.value });
      },
      actions: [{ label: "Cancel", kind: "text" }, { label: "Save template", kind: "primary", onClick: async ({ el: b }) => {
        const v = b._get();
        if (!v.name) { UI.toast("Give it a name.", "warn"); return false; }
        await C.post("template/save", v); UI.toast("Template saved."); dispatchEvent(new HashChangeEvent("hashchange"));
      } }] });
  }

  async function one(el, ctx, id) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    let d;
    try { d = await C.get("doc", { id }); } catch (e) {
      K.emptyState(el, { art: "search", title: "Document not found", hint: e.message, action: { label: "All documents", href: "#crm-contracts" } });
      return;
    }
    const reload = () => one(el, ctx, id);
    const nowLocal = (() => { const t = new Date(); t.setMinutes(t.getMinutes() - t.getTimezoneOffset()); return t.toISOString().slice(0, 19); })();
    d.expired = (d.status === "sent" || d.status === "viewed") && !!d.expires_at && d.expires_at < nowLocal;
    const draft = d.status === "draft";
    const fields = d.fields || {};
    const keys = [...new Set([...Object.keys(fields), ...(d.missing || []), "situation", "scope", "fee", "start_date", "term_months", ...(d.kind === "contract" ? ["notice_days", "payment_days", "other_terms"] : [])])]
      .filter((k) => !["agency_name", "brand_name", "contact_name", "today"].includes(k));
    const inputs = {};
    const form = h("div", { class: "crm-form" }, keys.map((k) => {
      const v = fields[k] ?? "";
      inputs[k] = LONG.has(k) ? h("textarea", { class: "field", rows: k === "scope" ? 6 : 3, disabled: !draft || null }, v)
        : h("input", { class: "field", value: v, disabled: !draft || null, type: k === "start_date" ? "date" : "text", autocomplete: "off" });
      return C.field(FIELD_LABEL[k] || k.replace(/_/g, " "), inputs[k], k === "scope" ? "Markdown lists work: start lines with a dash" : null);
    }));
    const saveFields = async () => {
      const f = {};
      for (const [k, inp] of Object.entries(inputs)) f[k] = inp.value;
      return C.post("doc/update", { id, fields: f });
    };

    const tools = [];
    if (draft) {
      tools.push(h("button", { class: "btn line sm", type: "button", onclick: async () => { try { await saveFields(); UI.toast("Draft saved."); reload(); } catch (e) { UI.toast(e.message, "err"); } } }, "Save draft"));
      tools.push(h("button", { class: "btn primary sm", type: "button", onclick: async (e) => {
        const btn = e.currentTarget;
        btn.disabled = true;
        try {
          const saved = await saveFields();
          if (saved.missing && saved.missing.length) { UI.toast("Fill in: " + saved.missing.map((k) => FIELD_LABEL[k] || k).join(", "), "warn"); btn.disabled = false; return; }
          const r = await C.post("doc/link", { id, base: location.origin });
          C.linkModal({ title: "Signing link ready", ...r, note: "Frozen now. Void it to make changes." });
          reload();
        } catch (err) { UI.toast(err.message, "err"); btn.disabled = false; }
      } }, "Make signing link"));
    }
    if (d.status === "signed") tools.push(h("a", { class: "btn primary sm", href: "/api/desk/crm/doc/record?id=" + encodeURIComponent(id) }, "Download signed copy"));
    // New link and Void are secondary: one ⋯ menu
    const more = [];
    if (d.status === "sent" || d.status === "viewed") {
      more.push({ label: "New link", hint: "The old link stops working", onClick: async () => {
        try { const r = await C.post("doc/link", { id, base: location.origin }); C.linkModal({ title: "New signing link", ...r, note: "The old link has stopped working." }); reload(); }
        catch (e) { UI.toast(e.message, "err"); }
      } });
    }
    if (d.status !== "signed" && d.status !== "void") {
      more.push({ label: "Void", danger: true, onClick: () => UI.modal({ title: "Void this document?",
        body: (b) => b.append(h("p", null, "Its link stops. It stays listed as voided.")),
        actions: [{ label: "Cancel", kind: "text" }, { label: "Void", kind: "danger", onClick: async () => { await C.post("doc/void", { id }); UI.toast("Voided."); reload(); } }] }) });
    }
    if (more.length) tools.push(K.rowMenu(more, "More document actions"));

    el.replaceChildren(
      h("div", { class: "crm-lead-head" }, h("a", { class: "btn text sm", href: "#crm-contracts" }, "‹ Documents"), h("h2", { class: "crm-lead-t" }, d.title), statusChip(d),
        h("a", { class: "btn text sm", href: C.leadHref(d.lead_id) }, "Open lead")),
      K.takeaway({
        status: d.status === "signed" ? "Signed" : d.expired ? "Link expired" : draft ? "Draft" : "Waiting for signature",
        verdict: d.status === "signed" ? "good" : d.expired ? "attention" : "neutral",
        numbers: [
          { id: "d-kind", label: "Kind", value: d.kind === "contract" ? "Agreement" : "Proposal" },
          { id: "d-sent", label: "Sent", value: C.day(d.sent_at), sub: d.viewed_at ? "opened " + C.when(d.viewed_at) : d.sent_at ? "not opened yet" : "" },
          { id: "d-exp", label: "Link ends", value: d.expires_at ? C.day(d.expires_at) : "-" },
          { id: "d-sig", label: "Signed", value: d.signed_at ? C.day(d.signed_at) : "-", sub: d.signer_name || "" },
        ],
        tools,
      }));

    const proof = d.status === "signed" ? K.stats([
      { label: "Signed by", value: d.signer_name, sub: d.signer_email || "" },
      { label: "When", value: C.when(d.signed_at) },
      { label: "Document hash", value: (d.doc_hash || "").slice(0, 16) + "…", help: "SHA-256 of the frozen document. Any change to the text would change it." },
      { label: "Record hash", value: (d.record_hash || "").slice(0, 16) + "…", help: "SHA-256 of the signed copy." },
    ]) : null;

    K.layout(el, "crm-doc", [
      draft ? K.card({ id: "fields", title: "Fields", span: 4, help: "Fill these in. The preview updates when you save.", body: form }) : null,
      K.card({ id: "preview", title: draft ? "Preview" : "Document", span: draft ? 8 : 12, body: h("div", { class: "crm-doc", html: d.html || "" }),
        help: (C.META && C.META.esign_note) ? { title: "About signing", body: C.META.esign_note } : undefined }),
      proof ? K.card({ id: "proof", title: "Signature record", span: 12, body: proof }) : null,
    ].filter(Boolean), { edit: false });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "crm-contracts", label: "Contracts", icon: ICON, render, keywords: "crm proposals contracts agreements sign e-signature templates agency",
    when: (s) => !!(s.brand && s.brand.install === "agency"),
    about: "Proposals and agreements with a signing link the client opens without a password. Nothing is sent for you." });
})();
