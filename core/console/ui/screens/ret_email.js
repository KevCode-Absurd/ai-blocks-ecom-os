/* Email studio (#ret-email, #ret-email/<email id>): brief, live preview (desktop, mobile, dark), module editor,
   subject and preview text, checks, sources used, export and push to Klaviyo as a draft.
   Styles: screens/ret_email.css (prefix rem-); shared helpers from ret_overview.js (window.RetDesk). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;
  const R = () => window.RetDesk;

  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="3.5" width="16" height="17" rx="2.5"/><path d="M8 8h8M8 12h8M8 16h5"/></svg>';
  const ABOUT = {
    title: "Email studio",
    body: "Build an on-brand email from the Brand Brain: pick the goal, products and offer, then check it on desktop, mobile and dark mode. Edit any block, fix what the checks flag, then export the HTML or push it to Klaviyo as a draft. Nothing is sent to customers from here.",
  };
  const FLOW_KEYS = ["welcome", "abandoned_checkout", "abandoned_cart", "browse_abandon", "post_purchase_education",
    "review_request", "replenishment", "winback", "vip", "sunset"];
  const MODULE_TYPES = ["header", "hero", "text", "product_feature", "product_grid", "proof", "offer", "steps", "faq",
    "founder_note", "cta", "divider", "footer"];

  const S = {
    token: 0, kit: null, state: null, email: null, mode: "desktop", nonce: 1, busy: "",
    brief: { purpose: "campaign", build: "design", flow_key: "", step: "", goal: "", brief: "", framework: "", recipe: "", art_direction: "", product_ids: [], offer: "", own_offer: "", occasion: "" },
    sel: 0, draft: null, addType: "text", subject: "", preview: "", change: "",
  };
  let ROOT = null, CTX = null, FRAME = null;

  const opts = (k) => {
    const st = S.state || {}, kit = S.kit || {};
    return R().arr(kit[k] || st[k] || (st.options && st.options[k]) || (kit.options && kit.options[k]));
  };

  function setEmail(em) {
    S.email = em && em.kind !== "flow" ? em : null;
    S.subject = (S.email && S.email.subject) || "";
    S.preview = (S.email && S.email.preview_text) || "";
    const mods = (S.email && S.email.modules) || [];
    S.sel = Math.min(S.sel, Math.max(0, mods.length - 1));
    S.draft = mods[S.sel] ? JSON.parse(JSON.stringify(mods[S.sel])) : null;
    S.nonce += 1;
    if (S.email && S.email.id) {
      try { history.replaceState(null, "", `#ret-email/${encodeURIComponent(S.email.id)}`); } catch (e) { /* ignore */ }
    }
  }

  async function loadBase() {
    const [kit, st] = await Promise.all([
      CTX.api("/api/desk/ret/brand_kit", { fresh: true }).catch(() => ({})),
      CTX.api("/api/desk/ret/state", { fresh: true }),
    ]);
    S.kit = kit || {};
    S.state = st || {};
  }

  async function openEmail(id) {
    try {
      const em = await CTX.api(`/api/desk/ret/item?id=${encodeURIComponent(id)}`, { fresh: true });
      if (!em || (em.kind && em.kind !== "email")) { K.toast("That id is not an email.", "warn"); return; }
      S.sel = 0;
      setEmail(em);
    } catch (e) { K.toast(e.message || "Could not open that email.", "err"); }
    draw();
  }

  async function generate() {
    const b = S.brief;
    if (b.purpose === "flow" && !b.flow_key) { K.toast("Pick the flow this email is for.", "warn"); return; }
    S.busy = "gen"; draw();
    try {
      const body = {
        purpose: b.purpose, build: b.build, goal: R().noDash(b.goal.trim()), brief: R().noDash((b.brief || "").trim()), framework: b.framework, recipe: b.recipe, art_direction: b.art_direction,
        product_ids: b.product_ids, offer: R().noDash((b.own_offer || b.offer || "").trim()), occasion: R().noDash(b.occasion.trim()),
      };
      if (b.purpose === "flow") { body.flow_key = b.flow_key; if (b.step !== "") body.step = Number(b.step) || 0; }
      for (const k of Object.keys(body)) if (body[k] === "" || (Array.isArray(body[k]) && !body[k].length)) delete body[k];
      const em = await CTX.api("/api/desk/ret/email/generate", { method: "POST", body });
      S.sel = 0;
      setEmail(em && em.email ? em.email : em);
      S.state = await CTX.api("/api/desk/ret/state", { fresh: true }).catch(() => S.state);
      const em2 = S.email || {};
      const by = em2.design_source === "ai" ? "Designed and written by AI, checked against the Brand Brain."
        : em2.copy_source === "ai" ? "Written by AI in blocks and checked against the Brand Brain." : "AI was not reachable, so this is a fact-only template draft.";
      K.toast(`${by} Check the preview and the checks.`, (S.email || {}).copy_source === "ai" ? "ok" : "warn");
    } catch (e) { K.toast(e.message || "Could not build the email.", "err"); }
    S.busy = ""; draw();
  }

  async function revise(payload, msg) {
    if (!S.email) return;
    S.busy = "rev"; draw();
    try {
      const em = await CTX.api("/api/desk/ret/email/revise", { method: "POST", body: { email_id: S.email.id, ...payload } });
      setEmail(em && em.email ? em.email : em);
      if (msg) K.toast(msg, "ok");
    } catch (e) { K.toast(e.message || "Could not save that change.", "err"); }
    S.busy = ""; draw();
  }

  /* ---------------------------------------------------------------- brief */
  function briefCard() {
    const RD = R(), b = S.brief, kit = S.kit || {};
    const purpose = K.seg([{ value: "campaign", label: "Campaign" }, { value: "flow", label: "Flow email" }], b.purpose,
      (v) => { b.purpose = v; draw(); }, { small: true });
    const input = (key, ph) => {
      const el = h("input", { class: "field sm", type: "text", placeholder: ph, value: b[key] || "" });
      el.addEventListener("input", () => { b[key] = el.value; });
      return el;
    };
    const offers = RD.arr(kit.offers);
    const offerSel = RD.select(offers.map((o) => (typeof o === "string" ? { value: o, label: o }
      : { value: String(o.id || o.code || o.text || o.label || ""), label: RD.noDash(o.label || o.text || o.code || o.id) })), b.offer,
    (v) => { b.offer = v; }, { auto: "No offer" });
    const picker = RD.productPicker(kit, b.product_ids, (ids) => { b.product_ids = ids; });
    const build = K.seg([{ value: "design", label: "AI designs it" }, { value: "blocks", label: "Blocks" }], b.build,
      (v) => { b.build = v; draw(); }, { small: true });
    const body = h("div", { class: "rem-form" },
      purpose.el,
      h("div", { class: "ret-fl" }, K.label("Layout", "AI designs it: the AI lays out the whole email in the brand's style, using the Brand Brain design guide and your live site, and you change it by describing what you want. Blocks: a stack of blocks you edit one by one."), build.el),
      b.purpose === "flow" ? h("div", { class: "rem-row" },
        h("label", { class: "ret-fl" }, h("span", null, "Flow"), RD.select(FLOW_KEYS, b.flow_key, (v) => { b.flow_key = v; }, { auto: "Pick a flow" })),
        h("label", { class: "ret-fl" }, h("span", null, "Step"), (() => {
          const el = h("input", { class: "field sm", type: "number", min: "1", max: "12", placeholder: "1", value: b.step });
          el.addEventListener("input", () => { b.step = el.value; });
          return el;
        })())) : null,
      h("label", { class: "ret-fl" }, K.label("Goal", "What should the reader do? For example: first order with the welcome offer, or come back for a refill."), input("goal", "Get a first order")),
      h("label", { class: "ret-fl" }, K.label("Brief", "Anything the writer should know: the idea, the mood, what to lead with. The AI writes the words and picks the layout; the Brand Brain only checks the facts."),
        (() => { const el = h("textarea", { class: "field sm", rows: "3", placeholder: "A cosy winter note that leads with the gift box" }, b.brief || ""); el.addEventListener("input", () => { b.brief = el.value; }); return el; })()),
      h("div", { class: "rem-row" },
        h("label", { class: "ret-fl" }, K.label("Copy framework", "Optional hint for the writer, such as problem then fix, or a short story. Leave on Auto to let the AI choose."),
          RD.select(opts("frameworks"), b.framework, (v) => { b.framework = v; })),
        h("label", { class: "ret-fl" }, K.label("Block recipe", "Optional hint. Leave on Auto and the AI picks the layout."),
          RD.select(opts("recipes"), b.recipe, (v) => { b.recipe = v; })),
        h("label", { class: "ret-fl" }, K.label("Art direction", "How colors and type are used. Leave on Auto to let the AI choose; the logo, colors and fonts are the brand's own."),
          RD.select(opts("art_directions"), b.art_direction, (v) => { b.art_direction = v; }))),
      h("div", { class: "ret-fl" }, K.label("Products", "Picked from the Brand Brain. Photos, prices and links come from there."), picker.el),
      h("div", { class: "rem-row" },
        h("label", { class: "ret-fl" }, K.label("Offer", "Only offers saved in the Brand Brain, or one you type. The email never makes one up."), offerSel),
        h("label", { class: "ret-fl" }, h("span", null, "Or your own offer"), input("own_offer", "10% off the first order")),
        h("label", { class: "ret-fl" }, h("span", null, "Occasion"), input("occasion", "Diwali, a launch, a restock"))));
    return K.card({ id: "rem-brief", title: "Brief", span: 5,
      help: "Tell the writer what the email is for. AI writes it and picks the layout, then every line is checked against the Brand Brain: a claim the facts do not back up is rewritten once, then taken out. Writing takes about a minute.",
      tools: [h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy || null, onclick: generate }, S.busy === "gen" ? (b.build === "design" ? "Designing..." : "Writing...") : "Generate")],
      body });
  }

  /* ---------------------------------------------------------------- preview */
  function previewCard() {
    const em = S.email;
    const seg = K.seg([{ value: "desktop", label: "Desktop" }, { value: "mobile", label: "Mobile" }, { value: "dark", label: "Dark" }], S.mode,
      (v) => { S.mode = v; draw(); }, { small: true });
    if (!em) {
      return K.card({ id: "rem-preview", title: "Preview", span: 7, tools: [seg.el],
        body: K.emptyState(null, { art: "inbox", title: "Fill in the brief, then Generate", action: { label: "Generate", onClick: generate } }) });
    }
    const src = `/api/desk/ret/email/preview?id=${encodeURIComponent(em.id)}&mode=${S.mode}&v=${S.nonce}`;
    if (!FRAME) FRAME = h("iframe", { class: "rem-frame", title: "Email preview", sandbox: "allow-same-origin allow-popups allow-popups-to-escape-sandbox" });
    if (FRAME.getAttribute("src") !== src) FRAME.setAttribute("src", src);
    FRAME.classList.toggle("is-mobile", S.mode === "mobile");
    const id = encodeURIComponent(em.id);
    return K.card({ id: "rem-preview", title: "Preview", span: 7, tools: [seg.el],
      help: "The exact HTML that would go to Klaviyo. Mobile shows it at phone width. Dark shows how dark-mode inboxes recolor it.",
      body: h("div", { class: "rem-prev" },
        h("div", { class: "rem-frame-wrap" }, FRAME),
        h("div", { class: "rem-acts" },
          h("a", { class: "btn line sm", href: `/api/desk/ret/email/export?id=${id}&format=html`, download: "" }, "Export HTML"),
          h("a", { class: "btn text sm", href: `/api/desk/ret/email/export?id=${id}&format=json`, download: "" }, "JSON"),
          h("span", { class: "rem-grow" }),
          h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy || null,
            onclick: () => R().push(CTX, { platform: "klaviyo", objectType: "email", objectId: em.id, title: "Push to Klaviyo as draft" }) },
          "Push to Klaviyo as draft"))) });
  }

  /* ---------------------------------------------------------------- subject and preview text */
  function countWord(kind, n) {
    if (kind === "subject") {
      if (!n) return ["Missing", "miss"];
      if (n > 90) return ["Too long", "miss"];
      if (n > 50) return ["Long", "draft"];
      return ["Good", "ok"];
    }
    if (!n) return ["Missing", "miss"];
    if (n < 40) return ["Short", "draft"];
    if (n > 110) return ["Long", "draft"];
    return ["Good", "ok"];
  }
  function counted(kind, label, help, key, max) {
    const slot = h("span", { class: "rem-count" });
    const paint = () => {
      const n = [...(S[key] || "")].length;
      const [w, tone] = countWord(kind, n);
      slot.replaceChildren(h("span", { class: "num" }, `${n}/${max}`), R().dot(w, tone));
    };
    const el = h("input", { class: "field", type: "text", value: S[key] || "", maxlength: "200" });
    el.addEventListener("input", () => { S[key] = el.value; paint(); });
    paint();
    return h("label", { class: "ret-fl" }, h("span", { class: "rem-lbl" }, K.label(label, help), slot), el);
  }
  function subjectCard() {
    const em = S.email;
    if (!em) return null;
    const changed = S.subject !== (em.subject || "") || S.preview !== (em.preview_text || "");
    return K.card({ id: "rem-subject", title: "Subject and preview text", span: 12,
      tools: [h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || null,
        onclick: () => (changed ? revise({ subject: R().noDash(S.subject), preview_text: R().noDash(S.preview) }, "Saved.") : K.toast("No changes to save.", "ok")) }, "Save")],
      body: h("div", { class: "rem-row2" },
        counted("subject", "Subject", "Keep it under 50 characters so phones show all of it. Over 90 gets cut everywhere.", "subject", 50),
        counted("preview", "Preview text", "The grey line after the subject in the inbox. Aim for 40 to 110 characters.", "preview", 110)) });
  }

  /* ---------------------------------------------------------------- module editor */
  const modSummary = (m) => R().noDash(String(m.heading || m.title || m.headline || m.text || m.body || m.label || m.cta_label || "").slice(0, 60));
  function fieldEditor(m) {
    const rows = [];
    for (const [k, v] of Object.entries(m)) {
      if (k === "type" || k === "id") continue;
      if (typeof v === "string" || typeof v === "number" || v === null) {
        const long = String(v ?? "").length > 70 || /body|text|copy|note|answer/.test(k);
        const el = long ? h("textarea", { class: "ret-ta", rows: "3" }) : h("input", { class: "field sm", type: typeof v === "number" ? "number" : "text" });
        el.value = v ?? "";
        el.addEventListener("input", () => { S.draft[k] = typeof v === "number" ? Number(el.value) : el.value; });
        rows.push(h("label", { class: "ret-fl" }, h("span", null, R().humanize(k)), el));
      } else if (Array.isArray(v) && v.every((x) => typeof x === "string")) {
        const el = h("textarea", { class: "ret-ta", rows: "3" });
        el.value = v.join("\n");
        el.addEventListener("input", () => { S.draft[k] = el.value.split("\n").map((x) => x.trim()).filter(Boolean); });
        rows.push(h("label", { class: "ret-fl" }, h("span", null, `${R().humanize(k)} (one per line)`), el));
      } else if (typeof v === "boolean") {
        const el = h("input", { type: "checkbox", checked: v || null });
        el.addEventListener("change", () => { S.draft[k] = el.checked; });
        rows.push(h("label", { class: "rem-chk" }, el, h("span", null, R().humanize(k))));
      } else {
        const el = h("textarea", { class: "ret-ta rem-json", rows: "4" });
        el.value = JSON.stringify(v, null, 2);
        el.addEventListener("input", () => { try { S.draft[k] = JSON.parse(el.value); el.classList.remove("bad"); } catch (e) { el.classList.add("bad"); } });
        rows.push(h("label", { class: "ret-fl" }, h("span", null, R().humanize(k)), el));
      }
    }
    return rows.length ? rows : [h("p", { class: "ret-muted" }, "This block has nothing to edit.")];
  }
  function designCard() {
    const em = S.email;
    const w = em.written_by || {};
    const warn = R().arr(w.design_warnings);
    const box = h("textarea", { class: "field sm", rows: "3", placeholder: "Make the photo bigger and put the button above the reviews" }, S.change || "");
    box.addEventListener("input", () => { S.change = box.value; });
    const ask = async () => {
      const t = R().noDash((S.change || "").trim());
      if (!t) { K.toast("Describe the change first.", "warn"); return; }
      await revise({ instruction: t }, "Changed. The new version was checked against the Brand Brain.");
      if (!S.busy) S.change = "";
      draw();
    };
    const flat = () => {
      if (!window.confirm("Switch to the block editor? The AI rewrites this email as editable blocks, and this design is replaced.")) return;
      revise({ to_blocks: true }, "Switched to blocks.");
    };
    return K.card({ id: "rem-design", title: "Design", span: 12, sub: "Designed by AI, checked against Brand Brain",
      help: "The AI designed this email as one piece from the brand's design guide, its colours, fonts and logo, and the live site. To change it, describe what you want. The new version is checked again. The unsubscribe footer is fixed and always added.",
      body: h("div", { class: "rem-ed" },
        warn.length ? h("div", null, h("strong", null, "Design points to look at"),
          h("ul", { class: "ret-notes" }, warn.map((x) => h("li", null, R().noDash(x))))) : null,
        h("label", { class: "ret-fl" }, h("span", null, "Describe a change"), box),
        h("div", null,
          h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy || null, onclick: ask }, S.busy === "rev" ? "Changing..." : "Change it"),
          " ",
          h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || null, onclick: flat }, "Switch to block editor"))) });
  }
  function modulesCard() {
    const em = S.email;
    if (!em) return null;
    if (em.design_source === "ai") return designCard();
    const mods = em.modules || [];
    const list = h("ol", { class: "rem-mods" }, mods.map((m, i) => h("li", { class: ["rem-mod", i === S.sel && "on"] },
      h("button", { type: "button", class: "rem-mod-b", onclick: () => { S.sel = i; S.draft = JSON.parse(JSON.stringify(m)); draw(); } },
        h("span", { class: "rem-mod-t" }, R().humanize(m.type)), h("small", { class: "ret-muted" }, modSummary(m))),
      h("span", { class: "rem-mod-a" },
        h("button", { type: "button", class: "btn text sm", title: "Move up", "aria-label": "Move up", disabled: i === 0 || !!S.busy || null,
          onclick: () => { S.sel = i - 1; revise({ move: { index: i, direction: "up", to: i - 1 } }); } }, "\u2191"),
        h("button", { type: "button", class: "btn text sm", title: "Move down", "aria-label": "Move down", disabled: i === mods.length - 1 || !!S.busy || null,
          onclick: () => { S.sel = i + 1; revise({ move: { index: i, direction: "down", to: i + 1 } }); } }, "\u2193"),
        h("button", { type: "button", class: "btn text sm", title: "Remove", "aria-label": "Remove", disabled: !!S.busy || null,
          onclick: () => { S.sel = Math.max(0, i - 1); revise({ remove: { index: i } }, "Block removed."); } }, "\u00d7")))));
    const addSel = R().select(MODULE_TYPES, S.addType, (v) => { S.addType = v; }, { auto: null });
    const add = h("div", { class: "rem-add" }, addSel,
      h("button", { type: "button", class: "btn line sm", disabled: !!S.busy || null,
        onclick: () => { const at = Math.min(mods.length, S.sel + 1); S.sel = at; revise({ add: { type: S.addType, index: at } }, "Block added."); } }, "Add block"));
    const d = S.draft;
    const editor = d ? h("div", { class: "rem-ed" },
      h("strong", null, `Edit: ${R().humanize(d.type)}`),
      ...fieldEditor(d),
      h("div", null, h("button", { type: "button", class: "btn primary sm", disabled: !!S.busy || null,
        onclick: () => {
          const fields = {};
          for (const [k, v] of Object.entries(S.draft)) if (k !== "type" && k !== "id") fields[k] = typeof v === "string" ? R().noDash(v) : v;
          revise({ module_index: S.sel, fields }, "Block saved.");
        } }, S.busy === "rev" ? "Saving..." : "Save block"))) : null;
    return K.card({ id: "rem-modules", title: "Blocks", span: 12, sub: `${mods.length} blocks`,
      help: "The email is a stack of blocks: header, hero, text, products, proof, offer, button and footer. Pick one to edit its words, move it, remove it, or add a new one.",
      body: h("div", { class: "rem-modwrap" }, h("div", { class: "rem-modlist" }, list, add), editor) });
  }

  /* ---------------------------------------------------------------- checks, sources, saved */
  function checksCard() {
    const em = S.email, lint = em && em.lint;
    const st = lint && R().stats(lint.stats);
    return K.card({ id: "rem-checks", title: "Checks", span: 12,
      sub: lint ? `${R().arr(lint.errors).length} to fix · ${R().arr(lint.warnings).length} to check` : "",
      help: "Subject length, preview text, size under 102 KB (Gmail cuts longer emails), alt text on images, one main button, safe links, spam words, no em dashes, and every offer and review traced to a source. Fix items come first.",
      body: h("div", { class: "rem-checks" }, writtenBy(em), st, R().checks(lint, { empty: "Generate an email to see its checks." }),
        em && R().arr(em.notes).length ? h("ul", { class: "ret-notes" }, R().arr(em.notes).map((n) => h("li", null, R().noDash(n)))) : null) });
  }
  function writtenBy(em) {
    if (!em) return null;
    const w = em.written_by || {};
    if (em.copy_source !== "ai") return h("p", { class: "ret-muted" }, h("strong", null, "Template draft. "), "AI writing was not reachable, so this is built from Brand Brain facts only.");
    const fixed = w.issues_fixed ? ` ${w.issues_fixed} line${w.issues_fixed === 1 ? "" : "s"} fixed after the Brand Brain check.` : "";
    const cut = w.lines_removed ? ` ${w.lines_removed} taken out.` : "";
    return h("p", null, h("strong", null, `${em.design_source === "ai" ? "Designed and written" : "Written"} by AI (${w.model || "model"}). `),
      `Checked against the Brand Brain${R().arr(w.checked_by).includes("brand_check") ? " by rules and a second model" : " by rules"}.${fixed}${cut}`,
      w.idea ? h("span", { class: "ret-muted" }, ` Idea: ${R().noDash(w.idea)}`) : null);
  }
  function sourcesCard() {
    return K.card({ id: "rem-sources", title: "Sources used", span: 12,
      help: "Where each fact in the email came from: Brand Brain files, products, reviews and the playbook cards behind the choices.",
      body: S.email ? R().sources(S.email) : h("p", { class: "ret-muted" }, "Generate an email to see its sources.") });
  }
  function savedCard() {
    const list = R().arr((S.state || {}).emails).slice().sort((a, b) => String(b.updated_at || b.created_at || "").localeCompare(String(a.updated_at || a.created_at || "")));
    return K.card({ id: "rem-saved", title: "Saved emails", span: 12, sub: list.length ? String(list.length) : "",
      body: list.length ? h("ul", { class: "ret-saved" }, list.slice(0, 60).map((x) => h("li", null,
        h("button", { type: "button", class: [S.email && S.email.id === x.id && "on"], onclick: () => openEmail(x.id) },
          h("strong", null, R().noDash(x.name || x.subject || x.id)),
          h("small", { class: "ret-muted" }, x.flow_key ? R().humanize(x.flow_key) : R().when(x.updated_at || x.created_at))))))
        : h("p", { class: "ret-muted" }, "None yet. Fill in the brief and Generate.") });
  }

  function header() {
    const em = S.email, lint = em && em.lint;
    const n = R().arr((S.state || {}).emails).length;
    const errs = lint ? R().arr(lint.errors).length : null;
    const warns = lint ? R().arr(lint.warnings).length : null;
    const kb = lint && lint.stats && (lint.stats.size_kb ?? lint.stats.html_kb);
    return K.takeaway({
      verdict: !em ? "neutral" : errs ? "bad" : warns ? "attention" : "good",
      status: !em ? "No email open" : errs ? `${errs} to fix` : warns ? `${warns} to check` : "Ready for a draft",
      numbers: [
        { id: "rem-n", label: "Saved emails", value: String(n), sub: "on this desk" },
        { id: "rem-by", label: "Made by", value: !em ? "n/a" : em.design_source === "ai" ? "AI design" : em.copy_source === "ai" ? "AI, blocks" : "Template", sub: !em ? "" : em.copy_source === "ai" ? "checked against Brand Brain" : "AI not reachable" },
        { id: "rem-subj", label: "Subject", value: em ? `${[...(em.subject || "")].length}` : "n/a", sub: "characters" },
        { id: "rem-kb", label: "Size", value: kb != null ? `${kb} KB` : "n/a", sub: "under 102 KB" },
        { id: "rem-err", label: "Checks", value: errs === null ? "n/a" : `${errs}/${warns}`, sub: "fix / check" },
      ],
    });
  }

  function draw() {
    if (!ROOT || !S.state) return;
    ROOT.replaceChildren(header(),
      h("div", { class: "rem-grid" },
        h("div", { class: "rem-col" }, briefCard(), checksCard(), sourcesCard(), savedCard()),
        h("div", { class: "rem-col" }, previewCard(), subjectCard(), modulesCard())));
  }

  async function render(el, ctx) {
    ROOT = el; CTX = ctx; FRAME = null;
    const my = ++S.token;
    K.pageInfo(ABOUT);
    K.skeleton(el, "dashboard");
    if (!R()) { K.emptyState(el, { art: "plug", title: "Email studio could not start", hint: "ret_overview.js did not load. Reload the page." }); return; }
    try {
      await loadBase();
      const want = (ctx.params && ctx.params[0]) ? decodeURIComponent(ctx.params[0]) : "";
      if (want && (!S.email || S.email.id !== want)) {
        const em = await ctx.api(`/api/desk/ret/item?id=${encodeURIComponent(want)}`, { fresh: true }).catch(() => null);
        if (em && (!em.kind || em.kind === "email")) { S.sel = 0; setEmail(em); }
        else K.toast("That email was not found.", "warn");
      }
    } catch (e) {
      if (my !== S.token) return;
      K.emptyState(el, { art: "plug", title: "Could not load Email studio", hint: e.message, action: { label: "Try again", onClick: () => render(el, ctx) } });
      return;
    }
    if (my !== S.token || !el.isConnected) return;
    draw();
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({
    id: "ret-email",
    label: "Email studio",
    icon: ICON,
    render,
    about: ABOUT.body,
    keywords: "email studio klaviyo template newsletter campaign subject preview text dark mode",
  });
})();
