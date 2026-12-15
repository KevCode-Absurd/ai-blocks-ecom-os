// Onboarding (agency CRM, PRD-11): new clients giving access. Each client gets one page (a link, no password) listing Meta,
// orders, costs, Google Ads, GA4, Klaviyo and courier, each with short steps. Keys they paste go straight to
// clients/<brand>/.env and are never shown again; the CRM keeps only which key names arrived. Once Meta, orders and costs
// are in, Create client makes the brand (folder, brands.yaml, connections.yaml) and shows its access checklist.
// GET /api/desk/crm/onboarding | onboarding/one?id; POST onboarding/link | onboarding/status | onboarding/create_client |
// onboarding/cancel. #crm-onboarding/<id> opens one client. Agency installs only. Styles: screens/crm.css.
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="8" cy="12" r="3.5"/><path d="M11.5 12h9M17.5 12v3M20.5 12v2"/></svg>';
  const STATUS = [{ id: "not_started", label: "Not started" }, { id: "sent", label: "Requested" }, { id: "received", label: "Received" },
    { id: "verified", label: "Verified" }, { id: "not_needed", label: "Not needed" }];

  async function render(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    el.classList.add("crm");
    if (!C.isAgency(ctx)) { C.notAgency(el); return; }
    K.skeleton(el, "dashboard");
    try { await C.meta(); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load onboarding", hint: e.message }); return; }
    if (ctx.params && ctx.params[0]) return one(el, ctx, decodeURIComponent(ctx.params[0]));
    return list(el, ctx);
  }

  async function list(el, ctx) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    let D;
    try { D = await C.get("onboarding"); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load onboarding", hint: e.message }); return; }
    const rows = D.onboarding;
    const open = rows.filter((o) => o.status === "open" || o.status === "ready");
    el.replaceChildren(K.takeaway({
      status: open.some((o) => o.ready) ? "Ready to create" : open.length ? "Waiting on clients" : "Nothing open",
      numbers: [
        { id: "ob-open", label: "Giving access", value: String(open.length) },
        { id: "ob-ready", label: "Ready to create", value: String(open.filter((o) => o.ready).length), sub: "Meta, orders and costs in" },
        { id: "ob-made", label: "Clients created", value: String(rows.filter((o) => o.status === "created").length) },
      ],
    }));
    const box = h("div", { class: "crm-tablewrap" });
    if (rows.length) {
      box.append(h("table", { class: "t crm-t" },
        h("thead", null, h("tr", null, ["Client", "Progress", "Still needed", "Status", "Updated"].map((x) => h("th", null, x)))),
        h("tbody", null, rows.map((o) => h("tr", null,
          h("td", null, h("a", { class: "crm-lead-a", href: "#crm-onboarding/" + encodeURIComponent(o.id) }, o.brand_name || o.brand_id), h("small", { class: "muted crm-block" }, o.contact_name || o.brand_id)),
          h("td", null, C.progress(o.done, o.total)),
          h("td", { class: "crm-wrap" }, o.minimum_missing.length ? o.minimum_missing.join(", ") : h("span", { class: "muted" }, "Nothing required")),
          h("td", null, K.chip(o.status === "created" ? "Client created" : o.ready ? "Ready" : o.status === "canceled" ? "Canceled" : "Open", o.status === "created" ? "good" : o.ready ? "attention" : "line")),
          h("td", null, C.when(o.updated_at)))))));
    } else K.emptyState(box, { art: "inbox", title: "No client is giving access yet", hint: "Starts when a contract is signed, or from a lead." });
    const items = h("ol", { class: "crm-plain" }, D.items.map((i) => h("li", null, h("b", null, i.title), i.required ? " (needed)" : " (optional)", i.why ? [" ", K.help(i.why)] : null)));
    K.layout(el, "crm-onboarding", [
      K.card({ id: "list", title: "Clients", span: 12, body: box }),
      K.card({ id: "items", title: "What the access page asks for", span: 12, help: "Set your Meta Business ID and agency email in CRM settings so the steps show them.",
        body: K.disclose({ summary: `${D.items.length} items`, hint: `${D.items.filter((i) => i.required).length} needed`, body: items }) }),
    ]);
  }

  async function one(el, ctx, id) {
    const h = UI.h, K = window.K, C = window.CRMUI;
    let o;
    try { o = await C.get("onboarding/one", { id }); } catch (e) {
      K.emptyState(el, { art: "search", title: "Not found", hint: e.message, action: { label: "All clients", href: "#crm-onboarding" } });
      return;
    }
    const reload = () => one(el, ctx, id);
    const spec = Object.fromEntries((C.META.items || []).map((i) => [i.id, i]));
    const created = o.status === "created";

    // one primary action: Create client once ready, Get link before that. The rest sit in the ⋯ menu.
    const tools = [];
    if (!created && o.status !== "canceled") {
      const getLink = async () => {
        try { const r = await C.post("onboarding/link", { id, base: location.origin }); C.linkModal({ title: "Access page", ...r }); }
        catch (e) { UI.toast(e.message, "err"); }
      };
      tools.push(o.ready
        ? h("button", { class: "btn primary sm", type: "button", title: "Make the brand from what the client gave", onclick: (e) => createClient(e.currentTarget) }, "Create client")
        : h("button", { class: "btn line sm", type: "button", onclick: getLink }, "Get link"));
      tools.push(K.rowMenu([
        o.ready ? { label: "Get link", onClick: getLink } : { label: "Create client", hint: "Needs Meta, orders and costs first", disabled: true },
        { label: "New link", hint: "The old link stops working", onClick: async () => {
          try { const r = await C.post("onboarding/link", { id, base: location.origin, new: true }); C.linkModal({ title: "New access link", ...r, note: "The old link has stopped working." }); }
          catch (e) { UI.toast(e.message, "err"); }
        } },
        { label: "Cancel onboarding", danger: true, onClick: () => UI.modal({ title: "Cancel onboarding?",
          body: (b) => b.append(h("p", null, "The link stops working. ", K.help("Keys already given stay saved until you delete them."))),
          actions: [{ label: "Keep it", kind: "text" }, { label: "Cancel onboarding", kind: "danger", onClick: async () => {
            const r = await C.post("onboarding/cancel", { id }); UI.toast(r.note || "Canceled.", "warn", { ms: 8000 }); reload();
          } }] }) },
      ], "More onboarding actions"));
    }

    async function createClient(btn) {
      btn.disabled = true; btn.textContent = "Creating…";
      try {
        await C.post("onboarding/create_client", { id });
        UI.toast("Client created. Switch brands to open it.", "ok", { ms: 8000 });
        reload();
      } catch (e) { UI.toast(e.message, "err"); btn.disabled = false; btn.textContent = "Create client"; }
    }

    el.replaceChildren(
      h("div", { class: "crm-lead-head" }, h("a", { class: "btn text sm", href: "#crm-onboarding" }, "‹ Onboarding"), h("h2", { class: "crm-lead-t" }, o.brand_name || o.brand_id),
        h("span", { class: "muted crm-small" }, o.brand_id), h("a", { class: "btn text sm", href: C.leadHref(o.lead_id) }, "Open lead")),
      K.takeaway({
        status: created ? "Client created" : o.ready ? "Ready to create" : o.status === "canceled" ? "Canceled" : "Waiting on client",
        verdict: created ? "good" : o.ready ? "attention" : "neutral",
        numbers: [
          { id: "o-prog", label: "Items in", value: `${o.done}/${o.total}`, sub: "received, verified or not needed" },
          { id: "o-min", label: "Still needed", value: String(o.minimum_missing.length), sub: o.minimum_missing.join(", ") || "Meta, orders and costs are in" },
          { id: "o-link", label: "Link ends", value: o.expires_at ? C.day(o.expires_at) : "-", sub: o.has_link ? "" : "no link yet" },
        ],
        tools,
      }));

    const rows = h("ol", { class: "crm-onb" }, o.list.map((it) => {
      const sp = spec[it.id] || {};
      const s = C.sel(STATUS.filter((x) => !(x.id === "not_needed" && it.required)), it.status, { "aria-label": `${it.title} status`, disabled: created || null });
      s.addEventListener("change", async () => {
        try { await C.post("onboarding/status", { id, item: it.id, status: s.value }); UI.toast(`${it.title}: ${STATUS.find((x) => x.id === s.value).label}.`); reload(); }
        catch (e) { UI.toast(e.message, "err"); s.value = it.status; }
      });
      const way = it.way && sp.ways ? (sp.ways.find((w) => w.id === it.way) || {}).label : null;
      const got = [
        way ? `Way: ${way}` : null,
        ...Object.entries(it.details || {}).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`),
        it.keys.length ? `Keys saved: ${it.keys.length}` : null,
        it.files.length ? `Files: ${it.files.join(", ")}` : null,
      ].filter(Boolean);
      return h("li", { class: ["crm-onb-i", "s-" + it.status] },
        h("span", { class: "crm-onb-dot", "aria-hidden": "true" }),
        h("div", { class: "crm-onb-b" },
          h("b", null, it.title, it.required ? h("small", { class: "muted" }, " needed") : h("small", { class: "muted" }, " optional"), sp.why ? [" ", K.help(sp.why)] : null),
          got.length ? h("ul", { class: "crm-plain crm-small" }, got.map((g) => h("li", null, g))) : null,
          it.at ? h("small", { class: "muted" }, `Last change ${C.when(it.at)}`) : null),
        s);
    }));

    const cards = [
      K.card({ id: "items", title: "Access", span: 12, help: "The client fills in the page. Mark each item Requested, Verified or Not needed. Keys never show here.", body: rows }),
    ];
    if (created && o.checklist) cards.unshift(K.card({ id: "check", title: "Setup checklist", sub: `${o.checklist.done}/${o.checklist.total}`, span: 12, body: window.ACCESS_CHECK ? window.ACCESS_CHECK.list(o.checklist) : h("span") }));
    K.layout(el, "crm-onb-one", cards, { edit: false });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "crm-onboarding", label: "Onboarding", icon: ICON, render, keywords: "crm onboarding access permissions new client agency",
    when: (s) => !!(s.brand && s.brand.install === "agency"),
    about: "New clients give access through one page. Create the client once Meta, orders and costs are in." });
})();
