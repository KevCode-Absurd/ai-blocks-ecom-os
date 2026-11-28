// People: who can open this console, with which role, and their personal links (owner only). Built with the kit (kit.js):
// a takeaway (who has access and how safe the switches are), the people (role chips, a new link, remove), add a person,
// the two switches, the role ladder (how many changes each role may make, a bar each) and what each change needs
// (route chips per role, the meaning on hover).
// GET /api/people; POST /api/people/add {email, role} | role {email, role} | remove {email} | new_link {email} |
// settings {editor_can_pause?, require_key_on_localhost?}. A new link is shown once, with a copy button; only its
// hash is kept. Non-owners see their own role and what it can do (from /api/me). Styles: screens/people.css (ppl-).
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><circle cx="17" cy="9.5" r="2.4"/><path d="M15.5 14.2c2.4-.3 4.4 1.2 5 4.3"/></svg>';
  const ROLES = ["viewer", "editor", "guide", "owner"];

  async function render(el, ctx) {
    const h = UI.h, api = ctx.api || UI.api, K = window.K;
    el.classList.add("ppl");
    K.skeleton(el, "dashboard");
    let me = null, P = null;
    try { me = await api("/api/me"); } catch (e) { me = null; }
    if (!me || me.role !== "owner") {
      const roles = (me && me.roles) || [];
      el.replaceChildren(K.takeaway({
        say: me && me.role ? `Signed in as ${me.label}. ${me.can || ""}` : "Not signed in. Open the console with your personal link.",
        verdict: me && me.role ? "neutral" : "attention", status: me && me.role ? "Signed in" : "Not signed in",
        numbers: [
          { id: "pp-me", label: "Your role", value: me && me.role ? me.label : "—", sub: me && me.role ? `${ROLES.indexOf(me.role) + 1} of ${ROLES.length}` : "no link", help: me && me.can },
          { id: "pp-roles", label: "Roles", value: String(roles.length || ROLES.length), sub: "owner adds people" },
        ],
      }));
      K.layout(el, "people", [ladderCard(h, K, roles, null, me && me.role)]);
      return;
    }
    try { P = await api("/api/people"); } catch (e) { K.emptyState(el, { art: "inbox", title: "Could not load people", hint: e.message }); return; }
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
        h("span", { class: "ppl-acts" },
          h("button", { class: "btn line sm", type: "button", title: "Make a new link. The old one stops working.", onclick: () => act("new_link", { email: p.email }) }, "New link"),
          h("button", { class: "btn text sm", type: "button", onclick: () => remove(p) }, "Remove"))))
        : null;
      const list = h("div", { role: "list", class: "ppl-list" }, rows);
      if (!n) K.emptyState(list, { art: "calm", title: "Only you, on this computer" });

      const email = h("input", { class: "field", type: "email", placeholder: "name@brand.com", "aria-label": "Email", autocomplete: "off" });
      const role = roleSel("viewer");
      const add = h("button", { class: "btn primary sm", type: "button", onclick: () => {
        const e = email.value.trim();
        if (!e) { email.focus(); return; }
        act("add", { email: e, role: role.value }).then(() => { email.value = ""; }, () => {});
      } }, "Add and make link");
      email.addEventListener("keydown", (e) => { if (e.key === "Enter") add.click(); });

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
        ],
        action: { label: "Add a person", onClick: () => { email.scrollIntoView({ behavior: "smooth", block: "center" }); email.focus(); } },
      }));
      K.layout(el, "people", [
        K.card({ id: "people", title: "People and access", span: 8, sub: n ? `${n}` : null,
          help: "Each person opens the console with their own link. The key in the link is shown once; only its hash is kept in " + P.file + ". Every change they make is logged with their email.",
          body: h("div", { class: "ppl-body" }, list, h("div", { class: "ppl-add" }, email, role, add)) }),
        K.card({ id: "switches", title: "Switches", span: 4,
          help: "Turn on the second switch only after you have an Owner link for yourself; the console refuses otherwise.",
          body: h("div", { class: "ppl-sw" }, pause, reqKey) }),
        ladderCard(h, K, P.roles, P.matrix, "owner", byRole),
        matrixCard(),
      ]);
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
      UI.modal({
        title: `Link for ${who}`,
        body: (b) => b.append(h("p", {}, "Shown once. Copy it now and send it to them privately; anyone with it gets their role."), box),
        actions: [{ label: "Done", kind: "line" }, { label: "Copy link", kind: "primary", onClick: async () => {
          try { await navigator.clipboard.writeText(link); UI.toast("Copied the link.", "ok"); }
          catch (e) { const r = document.createRange(); r.selectNodeContents(box); const s = getSelection(); s.removeAllRanges(); s.addRange(r); UI.toast("Selected: press Ctrl+C to copy.", "warn"); }
          return false;
        } }],
      });
    }

    function matrixCard() {
      const by = {};
      for (const m of P.matrix) (by[m.role] = by[m.role] || []).push(m);
      return K.card({ id: "matrix", title: "What each change needs", span: 12,
        help: "The lowest role that may make each change. A higher role can do everything below it. Every screen can be seen by every role; a change not listed is owner-only. Hover a change for what it does.",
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
      help: "Each role can do everything the one before it can, and more. The bar is how many kinds of change it may make. Hover a role for what it can do.",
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
    about: "Who can open this console, with which role, and what each role may change. Each person gets their own link." });
})();
