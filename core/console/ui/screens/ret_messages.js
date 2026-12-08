/* SMS, WhatsApp & push (#ret-messages, #ret-messages/<message id>): channel tabs, composer, a phone-shaped preview,
   live counters and checks while you type (POST /api/desk/ret/message/lint), push (Klaviyo SMS draft, WhatsApp submit
   for review, OneSignal template) through the preview-then-confirm modal, and DLT CSV / BSP JSON exports.
   Styles: screens/ret_messages.css (prefix rms-); shared helpers from ret_overview.js (window.RetDesk). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;
  const R = () => window.RetDesk;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6.5" y="2.5" width="11" height="19" rx="2.5"/><path d="M10.5 18.5h3"/></svg>';
  const ABOUT = {
    title: "SMS, WhatsApp & push",
    body: "Write SMS, WhatsApp templates and push notifications that fit the length and consent rules of the market. The counters and checks update as you type. Push saves a draft or submits a template for review; nothing is sent to customers from here.",
  };
  const FLOW_KEYS = ["welcome", "abandoned_checkout", "abandoned_cart", "browse_abandon", "post_purchase_education",
    "review_request", "replenishment", "winback", "vip", "sunset"];
  const MARKETS = [{ value: "global", label: "Global" }, { value: "US", label: "United States" }, { value: "IN", label: "India" },
    { value: "UK", label: "United Kingdom" }, { value: "EU", label: "European Union" }];
  const TABS = [{ value: "sms", label: "SMS" }, { value: "whatsapp", label: "WhatsApp" }, { value: "push", label: "Push" }];
  const PUSH = {
    sms: { platform: "klaviyo", label: "Push to Klaviyo as SMS draft", title: "Push SMS to Klaviyo as draft" },
    whatsapp: { platform: "whatsapp", label: "Submit to Meta for review", title: "Submit WhatsApp template for review" },
    push: { platform: "onesignal", label: "Save as OneSignal template (draft)", title: "Save push as a OneSignal template" },
  };
  const blankBrief = () => ({ purpose: "campaign", flow_key: "", product_ids: [], offer: "", own_offer: "", jurisdiction: "global", kind: "promotional" });

  const S = {
    token: 0, kit: null, state: null, channel: "sms", busy: "",
    brief: { sms: blankBrief(), whatsapp: blankBrief(), push: blankBrief() },
    msg: { sms: null, whatsapp: null, push: null },
    draft: { sms: null, whatsapp: null, push: null },
    dirty: { sms: false, whatsapp: false, push: false },
    lint: { sms: null, whatsapp: null, push: null },
  };
  let ROOT = null, CTX = null, PHONE = null, COUNTERS = null, CHECKS = null, SAVEBTN = null, lintTimer = 0, lintSeq = 0;

  const kindOf = (m) => (m && (m.kind || (m.sms ? "sms" : m.whatsapp ? "whatsapp" : m.push ? "push" : ""))) || "";
  const emptyDraft = (ch) => (ch === "sms" ? { text: "" }
    : ch === "whatsapp" ? { name: "", category: "MARKETING", language: "en", header: "", body: "", footer: "", buttons: [], examples: [] }
      : { title: "", body: "", url: "", image: "" });

  function setMessage(m) {
    const ch = kindOf(m);
    if (!ch || !S.msg.hasOwnProperty(ch)) return false;
    S.channel = ch;
    S.msg[ch] = m;
    S.draft[ch] = JSON.parse(JSON.stringify(m[ch] || emptyDraft(ch)));
    S.dirty[ch] = false;
    S.lint[ch] = m.lint || null;
    if (m.jurisdiction) S.brief[ch].jurisdiction = m.jurisdiction;
    try { history.replaceState(null, "", `#ret-messages/${encodeURIComponent(m.id)}`); } catch (e) { /* ignore */ }
    return true;
  }

  async function openMessage(id) {
    try {
      const m = await CTX.api(`/api/desk/ret/item?id=${encodeURIComponent(id)}`, { fresh: true });
      if (!setMessage(m)) { K.toast("That id is not an SMS, WhatsApp or push message.", "warn"); return; }
    } catch (e) { K.toast(e.message || "Could not open that message.", "err"); }
    draw();
  }

  async function generate() {
    const ch = S.channel, b = S.brief[ch];
    if (b.purpose === "flow" && !b.flow_key) { K.toast("Pick the flow this message is for.", "warn"); return; }
    S.busy = "gen"; draw();
    try {
      const body = { channel: ch, purpose: b.purpose, product_ids: b.product_ids, offer: R().noDash((b.own_offer || b.offer || "").trim()), jurisdiction: b.jurisdiction };
      if (b.purpose === "flow") body.flow_key = b.flow_key;
      for (const k of Object.keys(body)) if (body[k] === "" || (Array.isArray(body[k]) && !body[k].length)) delete body[k];
      const m = await CTX.api("/api/desk/ret/message/generate", { method: "POST", body });
      setMessage(m && m.message ? m.message : m);
      S.state = await CTX.api("/api/desk/ret/state", { fresh: true }).catch(() => S.state);
      const got = S.msg[ch] || {};
      K.toast(got.copy_source === "ai" ? `Written by AI (${(got.written_by || {}).model || "model"}) and checked against the Brand Brain. Check the counters and the checks.`
        : "AI was not reachable, so this is a fact-only template draft. Check the counters and the checks.", got.copy_source === "ai" ? "ok" : "warn");
    } catch (e) { K.toast(e.message || "Could not write the message.", "err"); }
    S.busy = ""; draw();
  }

  async function save() {
    const ch = S.channel, m = S.msg[ch];
    if (!m) return;
    S.busy = "save"; draw();
    try {
      const r = await CTX.api("/api/desk/ret/message/revise", { method: "POST", body: { message_id: m.id, [ch]: S.draft[ch], jurisdiction: S.brief[ch].jurisdiction } });
      setMessage(r && r.message ? r.message : r);
      K.toast("Saved.", "ok");
    } catch (e) { K.toast(e.message || "Could not save.", "err"); }
    S.busy = ""; draw();
  }

  /* ---------------------------------------------------------------- live lint */
  function lintBody(ch) {
    const d = S.draft[ch] || emptyDraft(ch);
    if (ch === "sms") return { channel: "sms", text: d.text || "", jurisdiction: S.brief.sms.jurisdiction, kind: S.brief.sms.kind };
    if (ch === "whatsapp") return { channel: "whatsapp", template: d };
    return { channel: "push", push: d };
  }
  function scheduleLint() {
    clearTimeout(lintTimer);
    const ch = S.channel, seq = ++lintSeq;
    lintTimer = setTimeout(async () => {
      try {
        const r = await CTX.api("/api/desk/ret/message/lint", { method: "POST", body: lintBody(ch) });
        if (seq !== lintSeq) return;
        S.lint[ch] = r || null;
        paintLint();
      } catch (e) { if (seq === lintSeq && COUNTERS) COUNTERS.replaceChildren(h("small", { class: "ret-muted" }, e.message || "Checks are not available.")); }
    }, 300);
  }
  function localStats(ch) {
    const d = S.draft[ch] || {};
    if (ch === "sms") return { characters: [...(d.text || "")].length };
    if (ch === "whatsapp") return { characters: [...(d.body || "")].length, variables: ((d.body || "").match(/\{\{\d+\}\}/g) || []).length };
    return { title_chars: [...(d.title || "")].length, body_chars: [...(d.body || "")].length };
  }
  function paintLint() {
    const ch = S.channel, lint = S.lint[ch];
    if (COUNTERS) COUNTERS.replaceChildren(R().stats((lint && lint.stats) || localStats(ch)) || h("span"));
    if (CHECKS) CHECKS.replaceChildren(R().checks(lint, { empty: "Start typing to see the checks." }));
  }

  /* ---------------------------------------------------------------- phone preview */
  const fill = (text, examples) => String(text || "").replace(/\{\{(\d+)\}\}/g, (m0, n) => {
    const ex = Array.isArray(examples) ? examples[Number(n) - 1] : null;
    return typeof ex === "string" && ex ? ex : m0;
  });
  function paintPhone() {
    if (!PHONE) return;
    const ch = S.channel, d = S.draft[ch] || emptyDraft(ch), brand = R().noDash((S.kit && S.kit.name) || "Brand");
    let screen;
    if (ch === "sms") {
      screen = [h("div", { class: "rms-ph-top" }, h("strong", null, brand), h("small", null, "Text message")),
        h("div", { class: "rms-thread" }, d.text ? h("div", { class: "rms-bub" }, R().noDash(d.text)) : h("small", { class: "ret-muted" }, "Your SMS shows here."))];
    } else if (ch === "whatsapp") {
      const head = typeof d.header === "object" && d.header ? (d.header.text || "") : d.header;
      const ex = Array.isArray(d.examples) ? d.examples : [];
      screen = [h("div", { class: "rms-ph-top" }, h("strong", null, brand), h("small", null, "WhatsApp")),
        h("div", { class: "rms-thread" }, d.body || head ? h("div", { class: "rms-bub rms-wa" },
          head ? h("strong", null, R().noDash(head)) : null,
          h("span", null, R().noDash(fill(d.body, ex))),
          d.footer ? h("small", { class: "ret-muted" }, R().noDash(d.footer)) : null,
          R().arr(d.buttons).length ? h("div", { class: "rms-btns" }, R().arr(d.buttons).map((b) => h("span", null, R().noDash(typeof b === "string" ? b : b.text || "")))) : null)
          : h("small", { class: "ret-muted" }, "Your template shows here."))];
    } else {
      const img = /^https:\/\//.test(String(d.image || "")) ? d.image : "";
      screen = [h("div", { class: "rms-lock" }, h("span", { class: "rms-time num" }, "9:41")),
        h("div", { class: "rms-note" },
          h("div", { class: "rms-note-h" }, h("strong", null, brand), h("small", null, "now")),
          h("strong", null, R().noDash(d.title || "Title")),
          h("span", null, R().noDash(d.body || "Your push message shows here.")),
          img ? h("img", { src: img, alt: "", loading: "lazy" }) : null)];
    }
    PHONE.replaceChildren(h("div", { class: ["rms-phone", ch === "push" && "is-lock"] }, h("div", { class: "rms-notch", "aria-hidden": "true" }), ...screen));
  }

  /* ---------------------------------------------------------------- cards */
  function composerCard() {
    const RD = R(), ch = S.channel, b = S.brief[ch], kit = S.kit || {};
    const purpose = K.seg([{ value: "campaign", label: "Campaign" }, { value: "flow", label: "Flow step" }], b.purpose, (v) => { b.purpose = v; draw(); }, { small: true });
    const offers = RD.arr(kit.offers);
    const own = h("input", { class: "field sm", type: "text", placeholder: "Your own offer", value: b.own_offer });
    own.addEventListener("input", () => { b.own_offer = own.value; });
    return K.card({ id: "rms-compose", title: "Composer",
      help: "What the message is for. Products, offers and the brand name come from the Brand Brain; an offer is only used if it is saved there or you type it.",
      tools: [h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy || null, onclick: generate }, S.busy === "gen" ? "Writing..." : "Generate")],
      body: h("div", { class: "rms-form" },
        purpose.el,
        b.purpose === "flow" ? h("label", { class: "ret-fl" }, h("span", null, "Flow"), RD.select(FLOW_KEYS, b.flow_key, (v) => { b.flow_key = v; }, { auto: "Pick a flow" })) : null,
        h("div", { class: "ret-fl" }, h("span", null, "Products"), RD.productPicker(kit, b.product_ids, (ids) => { b.product_ids = ids; }).el),
        h("div", { class: "rms-row" },
          h("label", { class: "ret-fl" }, h("span", null, "Offer"), RD.select(offers.map((o) => (typeof o === "string" ? { value: o, label: o }
            : { value: String(o.id || o.code || o.text || o.label || ""), label: RD.noDash(o.label || o.text || o.code || o.id) })), b.offer, (v) => { b.offer = v; }, { auto: "No offer" })),
          h("label", { class: "ret-fl" }, h("span", null, "Or your own"), own),
          ch !== "push" ? h("label", { class: "ret-fl" }, K.label("Market", "Sets the consent, quiet hours and opt-out rules. India also needs a DLT header and {#var#} template."),
            RD.select(MARKETS, b.jurisdiction, (v) => { b.jurisdiction = v || "global"; scheduleLint(); }, { auto: null })) : null,
          ch === "sms" ? h("label", { class: "ret-fl" }, K.label("Type", "Promotional messages have stricter rules on timing and opt-out than order updates."),
            RD.select([{ value: "promotional", label: "Promotional" }, { value: "transactional", label: "Order update" }], b.kind, (v) => { b.kind = v || "promotional"; scheduleLint(); }, { auto: null })) : null)) });
  }

  function onEdit() { S.dirty[S.channel] = true; if (SAVEBTN && !S.busy) SAVEBTN.disabled = false; paintPhone(); scheduleLint(); }
  function textField(obj, key, label, { area = false, rows = 3, help, max } = {}) {
    const el = area ? h("textarea", { class: "ret-ta", rows: String(rows) }) : h("input", { class: "field sm", type: "text", maxlength: max ? String(max * 2) : null });
    el.value = obj[key] || "";
    el.addEventListener("input", () => { obj[key] = el.value; onEdit(); });
    return h("label", { class: "ret-fl" }, help ? K.label(label, help) : h("span", null, label), el);
  }
  function linesField(obj, key, label, help, toItem, fromItem) {
    const el = h("textarea", { class: "ret-ta", rows: "3" });
    el.value = R().arr(obj[key]).map(fromItem).join("\n");
    el.addEventListener("input", () => { obj[key] = el.value.split("\n").map((x) => x.trim()).filter(Boolean).map(toItem); onEdit(); });
    return h("label", { class: "ret-fl" }, K.label(label, help), el);
  }

  function editorCard() {
    const ch = S.channel, m = S.msg[ch];
    if (!S.draft[ch]) S.draft[ch] = emptyDraft(ch);
    const d = S.draft[ch];
    let fields;
    if (ch === "sms") {
      fields = [textField(d, "text", "Message", { area: true, rows: 5, help: "One segment is 160 plain characters, or 70 if it has emoji or non-Latin letters. Longer messages cost more segments." })];
    } else if (ch === "whatsapp") {
      if (d.header && typeof d.header === "object") d.header = d.header.text || "";
      fields = [
        h("div", { class: "rms-row" },
          textField(d, "name", "Template name", { help: "Lowercase letters, numbers and underscores only, for example welcome_offer_1." }),
          h("label", { class: "ret-fl" }, h("span", null, "Category"), R().select(["MARKETING", "UTILITY", "AUTHENTICATION"].map((v) => ({ value: v, label: R().humanize(v.toLowerCase()) })), d.category,
            (v) => { d.category = v; onEdit(); }, { auto: null })),
          textField(d, "language", "Language")),
        textField(d, "header", "Header", { help: "Up to 60 characters." }),
        textField(d, "body", "Body", { area: true, rows: 5, help: "Up to 1024 characters. Variables are {{1}}, {{2}} in order, never at the very start or end." }),
        textField(d, "footer", "Footer", { help: "Up to 60 characters." }),
        Array.isArray(d.examples) || !d.examples
          ? linesField(d, "examples", "Examples", "One example value per variable, one per line, in order. Meta needs these to review the template.", (x) => x, (x) => (typeof x === "string" ? x : JSON.stringify(x)))
          : null,
        linesField(d, "buttons", "Buttons", "One per line. Text only for a quick reply, or Text | https://link for a link button.",
          (x) => { const [text, url] = x.split("|").map((s) => s.trim()); return url ? { type: "URL", text, url } : { type: "QUICK_REPLY", text }; },
          (b) => (typeof b === "string" ? b : [b.text, b.url].filter(Boolean).join(" | "))),
      ];
    } else {
      fields = [
        textField(d, "title", "Title", { help: "Up to 50 characters." }),
        textField(d, "body", "Body", { area: true, rows: 3, help: "Up to 150 characters." }),
        textField(d, "url", "Link", { help: "Where a tap opens. Must start with https://" }),
        textField(d, "image", "Image link", { help: "Optional. A product photo from the Brand Brain works best." }),
      ];
    }
    const id = m ? encodeURIComponent(m.id) : "";
    const pushInfo = PUSH[ch];
    const exportLink = !m ? null : ch === "sms"
      ? h("a", { class: "btn line sm", href: `/api/desk/ret/message/export?id=${id}&format=dlt_csv`, download: "" }, "Export DLT CSV")
      : ch === "whatsapp" ? h("a", { class: "btn line sm", href: `/api/desk/ret/message/export?id=${id}&format=bsp_json`, download: "" }, "Export BSP JSON")
        : h("a", { class: "btn line sm", href: `/api/desk/ret/message/export?id=${id}&format=json`, download: "" }, "Export JSON");
    return K.card({ id: "rms-edit", title: m ? "Edit" : "Draft", sub: m ? (S.dirty[ch] ? "Unsaved changes" : `Saved ${R().when(m.updated_at || m.created_at)}`) : "Not saved",
      help: "Change any line. The preview, counters and checks update as you type. Save keeps your edits; push and export always use the saved version.",
      body: h("div", { class: "rms-form" }, ...fields,
        h("div", { class: "rms-acts" },
          SAVEBTN = m ? h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || !S.dirty[ch] || null, onclick: save }, S.busy === "save" ? "Saving..." : "Save") : null,
          exportLink,
          h("span", { class: "rms-grow" }),
          m ? h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy || null,
            onclick: () => {
              if (S.dirty[ch]) { K.toast("Save your edits first. Push uses the saved version.", "warn"); return; }
              R().push(CTX, { platform: pushInfo.platform, objectType: "message", objectId: m.id, title: pushInfo.title });
            } }, pushInfo.label) : null)) });
  }

  function previewCard() {
    PHONE = h("div", { class: "rms-phwrap" });
    COUNTERS = h("div", { class: "rms-counters" });
    CHECKS = h("div", { class: "rms-checks" });
    paintPhone();
    paintLint();
    return K.card({ id: "rms-preview", title: "Preview and checks",
      help: "Roughly how it looks on a phone. Counters show characters, segments, encoding and variables. Fix items come before check items.",
      body: h("div", { class: "rms-prev" }, PHONE, h("div", { class: "rms-side" }, COUNTERS, CHECKS,
        S.msg[S.channel] ? h("details", { class: "rms-srcs" }, h("summary", null, "Sources used"), R().sources(S.msg[S.channel])) : null)) });
  }

  function savedCard() {
    const ch = S.channel;
    const list = R().arr((S.state || {}).messages).filter((x) => kindOf(x) === ch)
      .sort((a, b) => String(b.updated_at || b.created_at || "").localeCompare(String(a.updated_at || a.created_at || "")));
    const cur = S.msg[ch];
    return K.card({ id: "rms-saved", title: `Saved ${ch === "sms" ? "SMS" : ch === "whatsapp" ? "WhatsApp templates" : "push messages"}`, sub: list.length ? String(list.length) : "",
      body: list.length ? h("ul", { class: "ret-saved" }, list.slice(0, 60).map((x) => h("li", null,
        h("button", { type: "button", class: [cur && cur.id === x.id && "on"], onclick: () => openMessage(x.id) },
          h("strong", null, R().noDash(x.name || (x.whatsapp && x.whatsapp.name) || (x.push && x.push.title) || (x.sms && x.sms.text) || x.purpose || x.id)),
          h("small", { class: "ret-muted" }, x.flow_key ? R().humanize(x.flow_key) : R().when(x.updated_at || x.created_at))))))
        : h("p", { class: "ret-muted" }, "None yet. Use the composer and Generate.") });
  }

  function header() {
    const ch = S.channel, lint = S.lint[ch];
    const msgs = R().arr((S.state || {}).messages);
    const count = (k) => msgs.filter((x) => kindOf(x) === k).length;
    const errs = lint ? R().arr(lint.errors).length : null, warns = lint ? R().arr(lint.warnings).length : null;
    return K.takeaway({
      verdict: errs ? "bad" : warns ? "attention" : lint ? "good" : "neutral",
      status: !lint ? "Nothing checked yet" : errs ? `${errs} to fix` : warns ? `${warns} to check` : "Checks passed",
      numbers: [
        { id: "rms-sms", label: "SMS", value: String(count("sms")), sub: "saved" },
        { id: "rms-wa", label: "WhatsApp", value: String(count("whatsapp")), sub: "templates" },
        { id: "rms-push", label: "Push", value: String(count("push")), sub: "saved" },
      ],
    });
  }

  function draw() {
    if (!ROOT || !S.state) return;
    const tabs = K.seg(TABS, S.channel, (v) => { S.channel = v; draw(); if (S.draft[v]) scheduleLint(); });
    ROOT.replaceChildren(header(),
      h("div", { class: "rms-tabs" }, tabs.el),
      h("div", { class: "rms-grid" },
        h("div", { class: "rms-col" }, composerCard(), editorCard()),
        h("div", { class: "rms-col" }, previewCard(), savedCard())));
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    if (!R()) { K.emptyState(el, { art: "plug", title: "This screen could not start", hint: "ret_overview.js did not load. Reload the page." }); return; }
    try {
      const [kit, st] = await Promise.all([
        ctx.api("/api/desk/ret/brand_kit", { fresh: true }).catch(() => ({})),
        ctx.api("/api/desk/ret/state", { fresh: true }),
      ]);
      S.kit = kit || {};
      S.state = st || {};
      const want = ctx.params && ctx.params[0] ? decodeURIComponent(ctx.params[0]) : "";
      if (want) {
        const m = await ctx.api(`/api/desk/ret/item?id=${encodeURIComponent(want)}`, { fresh: true }).catch(() => null);
        if (!m || !setMessage(m)) K.toast("That message was not found.", "warn");
      }
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load SMS, WhatsApp & push", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "ret-messages",
    label: "SMS, WhatsApp & push",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "sms whatsapp push notification onesignal template dlt bsp segments gsm unicode",
  });
})();
