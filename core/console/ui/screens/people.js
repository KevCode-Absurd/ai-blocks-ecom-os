// People: who can open this console, with which role, and their personal links (owner only). Built with the kit (kit.js):
// a takeaway (who has access and how safe the switches are), the people (role chips, a new link, remove), add a person,
// the two switches, the role ladder (how many changes each role may make, a bar each) and what each change needs
// (route chips per role, the meaning on hover).
// GET /api/people; POST /api/people/add {email, role} | role {email, role} | remove {email} | new_link {email} |
// settings {editor_can_pause?, require_key_on_localhost?, money_visible_to?} | money {email, see_money: true|false|null}.
// Who can see costs and profit: one setting (everyone by default) and a per-person override; the server takes the
// numbers out for everyone else. A new link is shown once, with a copy button; only its hash is kept. Non-owners see
// their own role and what it can do (from /api/me).
// Modules (PRD 21): each person may open every module (the default) or only the ones ticked; the owner always has all.
// GET /api/desk/modules (catalog, brand on/off, each person's list); POST /api/desk/modules/person {person, modules|null};
// a new person's modules go with people/add {email, role, modules}. The server refuses (403) a module's routes to anyone
// without it. Which modules the brand uses at all is Settings > Modules. Styles: screens/people.css (ppl-).
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><circle cx="17" cy="9.5" r="2.4"/><path d="M15.5 14.2c2.4-.3 4.4 1.2 5 4.3"/></svg>';
  const ROLES = ["viewer", "editor", "guide", "owner"];
  const MONEY = [["viewer", "Everyone"], ["editor", "Editors and up"], ["guide", "Agent guides and owners"], ["owner", "Owners only"]];

  async function render(el, ctx) {
    const h = UI.h, api = ctx.api || UI.api, K = window.K;
    el.classList.add("ppl");
    K.skeleton(el, "dashboard");
    let me = null, P = null, M = null, addMods = null;
    try { me = await api("/api/me"); } catch { me = null; }
    if (!me || me.role !== "owner") {
      const roles = (me && me.roles) || [];
      el.replaceChildren(K.takeaway({
        say: me && me.role ? `Signed in as ${me.label}. ${me.can || ""}` : "Not signed in. Open the console with your personal link.",
        verdict: me && me.role ? "neutral" : "attention", status: me && me.role ? "Signed in" : "Not signed in",
        numbers: [
          { id: "pp-me", label: "Your role", value: me && me.role ? me.label : "—", sub: me && me.role ? `${ROLES.indexOf(me.role) + 1} of ${ROLES.length}` : "no link", help: me && me.can },
          { id: "pp-roles", label: "Roles", value: String(roles.length || ROLES.length), sub: "owner adds people" },
          me && me.role ? { id: "pp-money", label: "Costs and profit", value: me.see_money === false ? "Hidden" : "Shown",
            sub: me.see_money === false ? "hidden by the owner" : "you can see them", help: "The owner chooses who sees product costs, margins and profit." } : null,
        ],
      }));
      K.layout(el, "people", [ladderCard(h, K, roles, null, me && me.role)]);
      return;
    }
    try { P = await api("/api/people"); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load people", hint: e.message }); return; }
    try { M = await api("/api/desk/modules"); } catch { M = null; }
    draw();

    function label(r) { const x = P.roles.find((y) => y.role === r); return x ? x.label : r; }

    function draw() {
      const roleSel = (cur, onChange) => {
        const s = h("select", { class: "field ppl-sel", "aria-label": "Role" },
          ROLES.map((r) => h("option", { value: r, selected: r === cur || null }, label(r))));
        if (onChange) s.addEventListener("change", () => onChange(s.value, s));
        return s;
      };
      const n = P.people.length;
      const byRole = Object.fromEntries(ROLES.map((r) => [r, P.people.filter((p) => p.role === r).length]));
      const rows = n ? P.people.map((p) => h("div", { class: "ppl-row", role: "listitem" },
        h("span", { class: "ppl-av", "aria-hidden": "true" }, String(p.email || "?").slice(0, 1).toUpperCase()),
        h("span", { class: "ppl-email" }, p.email, p.added ? h("small", { class: "muted" }, `added ${String(p.added).slice(0, 10)}${p.added_by ? " by " + p.added_by : ""}`) : null),
        roleSel(p.role, (v, s) => act("role", { email: p.email, role: v }, `${p.email} is now ${label(v)}.`).catch(() => { s.value = p.role; })),
        moneySel(p),
        modsBtn(p),
        h("span", { class: "ppl-acts" },
          h("button", { class: "btn line sm", type: "button", title: "Make a new link. The old one stops working.", onclick: () => act("new_link", { email: p.email }) }, "New link"),
          h("button", { class: "btn text sm", type: "button", onclick: () => remove(p) }, "Remove"))))
        : null;
      const list = h("div", { role: "list", class: "ppl-list" }, rows);
      if (!n) K.emptyState(list, { art: "calm", title: "Only you, on this computer" });

      const email = h("input", { class: "field", type: "email", placeholder: "name@brand.com", "aria-label": "Email", autocomplete: "off" });
      const role = roleSel("viewer");
      const PRESETS = [
        { id: "custom", label: "Role preset: Custom" },
        { id: "client", label: "Client Portal (Read-only, no costs)", role: "viewer", mods: ["board", "today", "manager", "ads", "creative-static"] },
        { id: "buyer", label: "Media Buyer (Meta + Google + Creative)", role: "editor", mods: ["board", "today", "weekly-moves", "manager", "brand-structure", "ads", "analysis", "launch", "plan", "playbooks", "pacing", "budget", "goals", "google-overview", "creative-static", "creative-video"] },
        { id: "creative", label: "Creative Team (Studio + Brand Brain)", role: "editor", mods: ["creative-static", "creative-video", "creative-influencers", "brandbrain", "coherence", "ads", "library", "library-mine"] },
        { id: "owner", label: "Agency Owner (Full access)", role: "owner", mods: null },
      ];
      const presetSel = h("select", { class: "field ppl-sel", "aria-label": "Quick role preset" },
        PRESETS.map((pr) => h("option", { value: pr.id }, pr.label)));
      presetSel.addEventListener("change", () => {
        const hit = PRESETS.find((pr) => pr.id === presetSel.value);
        if (!hit || hit.id === "custom") return;
        role.value = hit.role;
        addMods = hit.mods && M ? hit.mods.filter((id) => M.catalog.some((m) => m.id === id)) : null;
        if (addModsBtn) addModsBtn.textContent = modsWord(addMods);
      });
      const addModsBtn = M ? h("button", { class: "btn line sm ppl-mods", type: "button", title: "Which modules this person may open",
        onclick: () => pickModules("Modules for the new person", addMods, (v) => { addMods = v; addModsBtn.textContent = modsWord(v); }) }, modsWord(addMods)) : null;
      const add = h("button", { class: "btn primary sm", type: "button", onclick: () => {
        const e = email.value.trim();
        if (!e) { email.focus(); return; }
        const body = { email: e, role: role.value };
        if (addMods && role.value !== "owner") body.modules = addMods;
        act("add", body).then(() => { email.value = ""; addMods = null; presetSel.value = "custom"; }, () => {});
      } }, "Add and make link");
      email.addEventListener("keydown", (e) => { if (e.key === "Enter") add.click(); });

      const money = h("select", { class: "field ppl-sel", "aria-label": "Who can see costs and profit" },
        MONEY.map(([r, l]) => h("option", { value: r, selected: r === (P.money_visible_to || "viewer") || null }, l)));
      money.addEventListener("change", () => act("settings", { money_visible_to: money.value }, `Costs and profit: ${MONEY.find((m) => m[0] === money.value)[1].toLowerCase()}.`).catch(() => {}));
      const moneyBox = h("label", { class: "ppl-money" }, h("b", null, "Who can see costs and profit", K.help("Product costs, margins and profit. Everyone else still sees spend, sales and ROAS.")), money);

      const pause = h("span");
      UI.charts.toggle(pause, { on: P.editor_can_pause, label: "Editors may pause and turn on ads", onChange: (on) => act("settings", { editor_can_pause: on }, on ? "Editors may now pause and turn on ads." : "Only the owner pauses and turns on ads.") });
      const reqKey = h("span");
      UI.charts.toggle(reqKey, { on: !!P.require_key_on_localhost, label: "Even this computer needs a link", onChange: (on) => act("settings", { require_key_on_localhost: on }, on ? "This computer now needs an owner link." : "This computer is the owner again.") });

      el.replaceChildren(K.takeaway({
        say: n ? `${n} ${n === 1 ? "person" : "people"} can open this console with their own link${byRole.owner ? `, ${byRole.owner} as owner` : ""}.` : "Only you, on this computer, can open this console.",
        verdict: P.require_key_on_localhost ? "good" : "neutral", status: n ? "Shared" : "Private",
        numbers: [
          { id: "pp-n", label: "People", value: String(n), sub: n ? ROLES.filter((r) => byRole[r]).map((r) => `${byRole[r]} ${label(r).toLowerCase()}`).join(" · ") : "nobody added",
            help: "Each person opens the console with their own link, with one role: viewer, editor, guide or owner." },
          { id: "pp-own", label: "Owners", value: String(byRole.owner || 0), sub: "add people, make links" },
          { id: "pp-pause", label: "Editors pause ads", value: P.editor_can_pause ? "Yes" : "No", sub: P.editor_can_pause ? "editors may pause" : "owner only", help: "Whether editors may pause and turn on ads. Everything else that touches Meta stays owner-only." },
          { id: "pp-pc", label: "This computer", value: P.require_key_on_localhost ? "Link" : "Owner", sub: P.require_key_on_localhost ? "needs an owner link" : "opens as owner", help: "Off: anyone at this computer is the owner. On: even this computer needs a link." },
          { id: "pp-money", label: "Costs and profit", value: { viewer: "Everyone", editor: "Editor+", guide: "Guide+", owner: "Owners" }[P.money_visible_to] || "Everyone", sub: n ? `${P.people.filter((p) => p.sees_money).length} of ${n} see them` : "who can see them",
            help: "Who sees product costs, margins and profit. Owners always see them." },
        ],
        action: { label: "Add a person", onClick: () => { email.scrollIntoView({ behavior: "smooth", block: "center" }); email.focus(); } },
      }));
      const embedOrigin = location.origin.replace(/\/+$/, "");
      const portalIframe = `<iframe src="${embedOrigin}/?embed=1#brand-overview" style="width:100%;height:860px;border:1px solid #e5e7eb;border-radius:12px" allow="clipboard-write"></iframe>`;
      const portalBtn = `<a href="${embedOrigin}/#town" target="_blank" rel="noopener" style="display:inline-block;padding:10px 18px;background:#6a3df0;color:#fff;border-radius:8px;text-decoration:none;font:600 14px system-ui">Open AI Blocks D2C Town</a>`;
      const copyCode = async (txt, msg) => {
        try { await navigator.clipboard.writeText(txt); UI.toast(msg, "ok"); }
        catch { UI.toast("Select the snippet and press Ctrl+C.", "warn"); }
      };
      const embedCard = K.card({
        id: "embed",
        title: "Embed into agency or client website",
        span: 12,
        help: "Drop this portal into any agency site, Notion page, or client dashboard. Set AIB_EMBED_ORIGINS on Cloudflare to allow your website domain.",
        body: h("div", { style: { display: "grid", gap: "12px" } },
          h("div", { style: { display: "grid", gap: "6px" } },
            h("b", { style: { fontSize: "12.5px" } }, "1-line Portal Button (works on any website right away)"),
            h("code", { class: "ppl-link" }, portalBtn),
            h("div", null, h("button", { type: "button", class: "btn line sm", onclick: () => copyCode(portalBtn, "Copied portal button HTML.") }, "Copy button HTML"))),
          K.disclose({
            summary: "Iframe embed code (for agency & client portals)",
            hint: "Paste into your agency site and add your site URL to AIB_EMBED_ORIGINS.",
            open: false,
            body: h("div", { style: { display: "grid", gap: "8px" } },
              h("code", { class: "ppl-link" }, portalIframe),
              h("div", null, h("button", { type: "button", class: "btn line sm", onclick: () => copyCode(portalIframe, "Copied iframe embed snippet.") }, "Copy iframe code"))),
          })),
      });

      K.layout(el, "people", [
        K.card({ id: "people", title: "People and access", span: 8, sub: n ? `${n}` : null,
          help: "Pick a role preset or customize modules. Each person gets a private link shown once.",
          body: h("div", { class: "ppl-body" }, list, h("div", { style: { marginBottom: "8px" } }, presetSel), h("div", { class: ["ppl-add", M && "mods"] }, email, role, addModsBtn, add)) }),
        K.card({ id: "switches", title: "Switches", span: 4,
          help: "Make yourself an Owner link before you turn on the last switch.",
          body: h("div", { class: "ppl-sw" }, moneyBox, pause, reqKey) }),
        embedCard,
      ]);
      el.append(K.disclose({
        summary: "Role permissions & route matrix",
        hint: "See exactly what Viewer, Editor, Agent Guide, and Owner roles can view or change.",
        meta: `${ROLES.length} roles`,
        open: false,
        body: h("div", { style: { display: "grid", gap: "16px" } }, ladderCard(h, K, P.roles, P.matrix, "owner", byRole), matrixCard()),
      }));
    }

    /* one person's costs and profit: follow the setting, or always show or hide them for this person (owners always see) */
    function moneySel(p) {
      if (p.role === "owner") return h("span", { class: "ppl-msel muted ppl-small", title: "Owners always see costs and profit" }, "Sees costs");
      const cur = p.see_money_override === true ? "show" : p.see_money_override === false ? "hide" : "auto";
      const s = h("select", { class: "field ppl-sel ppl-msel", "aria-label": `Costs and profit for ${p.email}`, title: "Costs and profit for this person" },
        h("option", { value: "auto", selected: cur === "auto" || null }, `As set · ${p.sees_money ? "sees" : "hidden"}`),
        h("option", { value: "show", selected: cur === "show" || null }, "Sees costs"),
        h("option", { value: "hide", selected: cur === "hide" || null }, "Costs hidden"));
      s.addEventListener("change", () => {
        const v = s.value === "show" ? true : s.value === "hide" ? false : null;
        act("money", { email: p.email, see_money: v }, v === null ? `${p.email} follows the setting.` : v ? `${p.email} sees costs and profit.` : `Costs and profit hidden from ${p.email}.`)
          .catch(() => { s.value = cur; });
      });
      return s;
    }

    /* modules: every module (null) or a ticked list; the owner always has every module */
    function modsWord(v) {
      const n = M ? M.catalog.length : 0;
      return v === null || v === undefined ? "All modules" : `${v.length} of ${n} modules`;
    }
    function modsBtn(p) {
      if (!M) return null;
      if (p.role === "owner") return h("span", { class: "ppl-mods muted ppl-small", title: "An Owner always has every module" }, "Every module");
      const cur = p.modules === undefined ? (M.people || {})[p.email] : p.modules;
      return h("button", { class: "btn line sm ppl-mods", type: "button", title: `Which modules ${p.email} may open`,
        onclick: () => pickModules(`Modules for ${p.email}`, cur, (v) => saveModules(p.email, v)) }, modsWord(cur));
    }
    function pickModules(title, cur, onSave) {
      const on = M.brand_enabled || {};
      const hubs = [];
      for (const m of M.catalog) { let g = hubs.find((x) => x.id === m.hub); if (!g) hubs.push(g = { id: m.hub, label: m.hub_label || m.hub, mods: [] }); g.mods.push(m); }
      const picked = new Set(cur === null || cur === undefined ? M.catalog.map((m) => m.id) : cur);
      const locked = new Set(M.locked || []);
      const boxes = [];
      const allBox = h("input", { type: "checkbox", checked: (cur === null || cur === undefined) || null });
      const count = h("span", { class: "num muted ppl-small" });
      const recount = () => { count.textContent = allBox.checked ? `every module, now and later` : `${boxes.filter((b) => b.input.checked).length} of ${boxes.length} ticked`; };
      const sync = () => { for (const b of boxes) b.input.disabled = allBox.checked || b.locked; recount(); };
      allBox.addEventListener("change", () => { if (allBox.checked) for (const b of boxes) b.input.checked = true; sync(); });
      const groups = hubs.map((g) => {
        const gBox = h("input", { type: "checkbox", "aria-label": `All of ${g.label}` });
        const items = g.mods.map((m) => {
          const lock = locked.has(m.id);
          const input = h("input", { type: "checkbox", checked: (picked.has(m.id) || lock) || null });
          boxes.push({ id: m.id, input, locked: lock });
          input.addEventListener("change", () => { gBox.checked = g.mods.every((x) => boxes.find((b) => b.id === x.id).input.checked); recount(); });
          return h("label", { class: "ppl-mod" }, input, h("span", null, m.label),
            lock ? h("small", { class: "muted" }, "always") : on[m.id] === false ? h("small", { class: "muted" }, "off for this brand") : null);
        });
        gBox.checked = g.mods.every((m) => picked.has(m.id) || locked.has(m.id));
        gBox.addEventListener("change", () => { for (const m of g.mods) { const b = boxes.find((x) => x.id === m.id); if (!b.locked) b.input.checked = gBox.checked; } recount(); });
        return h("fieldset", { class: "ppl-modg" }, h("legend", null, h("label", { class: "ppl-mod" }, gBox, h("b", null, g.label))), items);
      });
      sync();
      UI.modal({
        title,
        body(b) {
          b.append(h("div", { class: "ppl-modpick" },
            h("p", { class: "muted ppl-small" }, "They see only the ticked modules.", K.help("The console refuses the rest. Workspace, Modules and People always stay open. Roles still decide what they may change.")),
            h("label", { class: "ppl-mod ppl-modall" }, allBox, h("b", null, "Every module"), count),
            h("div", { class: "ppl-modgs" }, groups)));
        },
        actions: [{ label: "Cancel", kind: "line" }, { label: "Save", kind: "primary", onClick: () => {
          const v = allBox.checked ? null : boxes.filter((x) => x.input.checked && !x.locked).map((x) => x.id);
          if (v && !v.length) { UI.toast("Tick at least one module, or Every module.", "warn"); return false; }
          onSave(v);
        } }],
      });
    }
    async function saveModules(email, v) {
      try {
        await api("/api/desk/modules/person", { method: "POST", body: { person: email, modules: v } });
        [P, M] = await Promise.all([api("/api/people"), api("/api/desk/modules")]);
        draw();
        UI.toast(v === null ? `${email} may open every module.` : `${email} may open ${v.length} module${v.length === 1 ? "" : "s"}.`, "ok");
      } catch (e) { UI.toast(e.message, "err"); }
    }

    async function act(what, body, ok) {
      try {
        const r = await api("/api/people/" + what, { method: "POST", body });
        P = r;
        draw();
        if (r.link) showLink(r.email, r.link); else if (ok) UI.toast(ok, "ok");
        return r;
      } catch (e) { UI.toast(e.message, "err"); draw(); throw e; }
    }

    function remove(p) {
      UI.modal({ title: `Remove ${p.email}?`, body: (b) => b.append(h("p", {}, "Their link stops working at once.")),
        actions: [{ label: "Cancel", kind: "line" }, { label: "Remove", kind: "danger", onClick: () => { act("remove", { email: p.email }, `${p.email} removed.`).catch(() => {}); } }] });
    }

    function showLink(who, link) {
      const box = h("code", { class: "ppl-link" }, link);
      const embedLink = link.includes("?") ? `${link}&embed=1` : `${link}?embed=1`;
      const iframeCode = `<iframe src="${embedLink}" style="width:100%;height:860px;border:1px solid #e5e7eb;border-radius:12px" allow="clipboard-write"></iframe>`;
      UI.modal({
        title: `Personal access link for ${who}`,
        body: (b) => b.append(
          h("p", {}, "Shown once. Send this private link to them, or embed it inside their client/team portal.", K.help("Anyone with this link gets their exact role, module limits, and money privacy.")),
          box,
          K.disclose({
            summary: "Embed this person's portal in a website (iframe)",
            open: false,
            body: h("code", { class: "ppl-link" }, iframeCode),
          })
        ),
        actions: [
          { label: "Done", kind: "line" },
          { label: "Copy iframe", kind: "line", onClick: async () => {
            try { await navigator.clipboard.writeText(iframeCode); UI.toast("Copied iframe embed snippet.", "ok"); }
            catch { UI.toast("Could not copy iframe snippet.", "warn"); }
            return false;
          } },
          { label: "Copy link", kind: "primary", onClick: async () => {
            try { await navigator.clipboard.writeText(link); UI.toast("Copied the link.", "ok"); }
            catch { const r = document.createRange(); r.selectNodeContents(box); const s = getSelection(); s.removeAllRanges(); s.addRange(r); UI.toast("Selected: press Ctrl+C to copy.", "warn"); }
            return false;
          } },
        ],
      });
    }

    function matrixCard() {
      const by = {};
      for (const m of P.matrix) (by[m.role] = by[m.role] || []).push(m);
      return K.card({ id: "matrix", title: "What each change needs", span: 12,
        help: "The lowest role that may make each change. A change not listed is owner-only. Hover one for what it does.",
        body: h("div", { class: "ppl-mx" }, ROLES.map((r) => h("div", { class: "ppl-mx-c" },
          h("div", { class: "ppl-mx-h" }, h("b", {}, label(r)), h("span", { class: "num muted" }, String((by[r] || []).length))),
          (by[r] || []).length ? h("div", { class: "ppl-mx-l" }, (by[r] || []).map((m) => K.tip(h("code", { class: "ppl-rt" }, m.route), m.what)))
            : h("span", { class: "muted ppl-small" }, "Seeing only")))) });
    }
  }

  /* the role ladder: one step per role, the bar is how many changes it may make (its own and every lower role's) */
  function ladderCard(h, K, roles, matrix, cur, byRole) {
    const R = (roles || []).slice().sort((a, b) => ROLES.indexOf(a.role) - ROLES.indexOf(b.role));
    const own = {};
    for (const m of matrix || []) own[m.role] = (own[m.role] || 0) + 1;
    let acc = 0;
    const cum = R.map((r) => (acc += own[r.role] || 0));
    const max = Math.max(1, ...cum);
    return K.card({ id: "roles", title: "Roles", span: 12,
      help: "Each role can do all the one before it can, and more. The bar counts kinds of change.",
      body: h("ol", { class: "ppl-ladder" }, R.map((r, i) => {
        const li = h("li", { class: ["ppl-step", r.role === cur && "cur"] },
          h("span", { class: "ppl-step-n num" }, String(i + 1)),
          h("div", { class: "ppl-step-b" },
            h("div", { class: "ppl-step-t" }, h("b", null, r.label), r.role === cur ? K.chip("You", "line") : null,
              byRole && byRole[r.role] ? h("span", { class: "num muted" }, `${byRole[r.role]} ${byRole[r.role] === 1 ? "person" : "people"}`) : null),
            matrix ? h("span", { class: "ppl-bar", "aria-hidden": "true" }, h("i", { style: { width: `${(100 * cum[i]) / max}%` } })) : null,
            h("small", { class: "ppl-can" }, matrix ? `${cum[i]} kinds of change` : r.can)));
        K.tip(li, { title: r.label, body: r.can });
        return li;
      })) });
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "people", label: "People", icon: ICON, render, keywords: "access roles links team",
    about: "Who can open this console, with which role, and what each role may change." });
})();
