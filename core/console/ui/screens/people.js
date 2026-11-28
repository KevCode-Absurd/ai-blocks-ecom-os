// People: who can open this console, with which role, and their personal links (owner only).
// GET /api/people; POST /api/people/add {email, role} | role {email, role} | remove {email} | new_link {email} |
// settings {editor_can_pause?, require_key_on_localhost?}. A new link is shown once, with a copy button; only its
// hash is kept. Non-owners see their own role and what it can do (from /api/me).
(function () {
  const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><circle cx="17" cy="9.5" r="2.4"/><path d="M15.5 14.2c2.4-.3 4.4 1.2 5 4.3"/></svg>';
  const ROLES = ["viewer", "editor", "guide", "owner"];

  async function render(el, ctx) {
    const h = UI.h, api = ctx.api || UI.api;
    el.classList.add("ppl");
    UI.skeleton(el, ["row", "row", "row"]);
    let me = null, P = null;
    try { me = await api("/api/me"); } catch (e) { me = null; }
    if (!me || me.role !== "owner") {
      const roles = (me && me.roles) || [];
      el.replaceChildren(
        h("section", { class: "card ppl-me" },
          h("h2", {}, me && me.role ? `You are signed in as ${me.label}` : "Not signed in"),
          h("p", { class: "muted" }, me && me.role ? me.can : "Open the console with your personal link. Ask the owner for one."),
          h("p", { class: "muted" }, "Only the owner adds people and makes links.")),
        rolesCard(h, roles, me && me.role));
      return;
    }
    try { P = await api("/api/people"); } catch (e) { UI.empty(el, { title: "Could not load people", hint: e.message, icon: "error" }); return; }
    draw();

    function draw() {
      const roleSel = (cur, onChange) => {
        const s = h("select", { class: "field ppl-sel", "aria-label": "Role" },
          ROLES.map((r) => h("option", { value: r, selected: r === cur || null }, P.roles.find((x) => x.role === r).label)));
        if (onChange) s.addEventListener("change", () => onChange(s.value, s));
        return s;
      };
      const rows = P.people.length ? P.people.map((p) => h("div", { class: "ppl-row", role: "listitem" },
        h("span", { class: "ppl-email" }, p.email),
        roleSel(p.role, (v, s) => act("role", { email: p.email, role: v }, `${p.email} is now ${label(v)}.`).catch(() => { s.value = p.role; })),
        h("span", { class: "ppl-meta muted" }, p.added ? `added ${String(p.added).slice(0, 10)}${p.added_by ? " by " + p.added_by : ""}` : ""),
        h("span", { class: "ppl-acts" },
          h("button", { class: "btn line sm", type: "button", title: "Make a new link. The old one stops working.", onclick: () => act("new_link", { email: p.email }) }, "New link"),
          h("button", { class: "btn text sm", type: "button", onclick: () => remove(p) }, "Remove"))))
        : [h("p", { class: "muted ppl-none" }, "Nobody yet. Until you add someone, this computer is the owner and nobody else can open the console.")];

      const email = h("input", { class: "field", type: "email", placeholder: "name@brand.com", "aria-label": "Email", autocomplete: "off" });
      const role = roleSel("viewer");
      const add = h("button", { class: "btn primary sm", type: "button", onclick: () => {
        const e = email.value.trim();
        if (!e) { email.focus(); return; }
        act("add", { email: e, role: role.value }).then(() => { email.value = ""; }, () => {});
      } }, "Add and make link");
      const pause = UI.h("span");
      UI.charts.toggle(pause, { on: P.editor_can_pause, label: "Editors may Pause / Turn on ads", onChange: (on) => act("settings", { editor_can_pause: on }, on ? "Editors may now pause and turn on ads." : "Only the owner pauses and turns on ads.") });
      const reqKey = UI.h("span");
      UI.charts.toggle(reqKey, { on: !!P.require_key_on_localhost, label: "Even this computer needs a link", onChange: (on) => act("settings", { require_key_on_localhost: on }, on ? "This computer now needs an owner link." : "This computer is the owner again.") });

      el.replaceChildren(
        h("section", { class: "card ppl-card", "aria-label": "People" },
          h("header", { class: "ppl-h" }, h("h2", {}, "People and access"), UI.info ? UI.info("Each person opens the console with their own link. The key in the link is shown once; only its hash is kept in " + P.file + ". Every change they make is logged with their email.") : null),
          h("div", { role: "list", class: "ppl-list" }, rows),
          h("div", { class: "ppl-add" }, email, role, add)),
        h("section", { class: "card ppl-card" },
          h("header", { class: "ppl-h" }, h("h2", {}, "Switches")),
          h("div", { class: "ppl-sw" }, pause, reqKey),
          h("p", { class: "muted ppl-small" }, "Turn on the second switch only after you have an Owner link for yourself; the console refuses otherwise.")),
        rolesCard(h, P.roles, "owner"),
        matrixCard(h));
    }

    function label(r) { const x = P.roles.find((y) => y.role === r); return x ? x.label : r; }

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
        body: (b) => b.append(h("p", {}, "This is shown once. Copy it now and send it to them privately; anyone with it gets their role."), box),
        actions: [{ label: "Done", kind: "line" }, { label: "Copy link", kind: "primary", onClick: async () => {
          try { await navigator.clipboard.writeText(link); UI.toast("Copied the link.", "ok"); }
          catch (e) { const r = document.createRange(); r.selectNodeContents(box); const s = getSelection(); s.removeAllRanges(); s.addRange(r); UI.toast("Selected: press Ctrl+C to copy.", "warn"); }
          return false;
        } }],
      });
    }

    function matrixCard(h) {
      const by = {};
      for (const m of P.matrix) (by[m.role] = by[m.role] || []).push(m);
      return h("section", { class: "card ppl-card" },
        h("header", { class: "ppl-h" }, h("h2", {}, "What each change needs")),
        h("div", { class: "ppl-mx" }, ROLES.map((r) => h("div", { class: "ppl-mx-c" },
          h("b", {}, label(r)),
          h("ul", {}, (by[r] || []).map((m) => h("li", { title: m.what }, h("code", {}, m.route), h("span", { class: "muted" }, m.what))))))),
        h("p", { class: "muted ppl-small" }, "Every screen can be seen by every role. A change not listed here is owner-only."));
    }
  }

  function rolesCard(h, roles, cur) {
    return h("section", { class: "card ppl-card" },
      h("header", { class: "ppl-h" }, h("h2", {}, "Roles")),
      h("div", { class: "ppl-roles" }, (roles || []).map((r) => h("div", { class: "ppl-role" + (r.role === cur ? " cur" : "") }, h("b", {}, r.label), h("span", { class: "muted" }, r.can)))));
  }

  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "people", label: "People", icon: ICON, render });
})();
