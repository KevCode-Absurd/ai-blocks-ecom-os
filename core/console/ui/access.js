/* People and access, the client side (core/console/access.py is the real gate; this only explains it).

   1. GET /api/me once: "Signed in as k***@brand.com · Editor" in the top bar (a small element appended there).
   2. Buttons the role cannot use are disabled, with a tooltip naming the role needed: any element with
      data-role="editor|guide|owner", plus the known controls in LOCKS below (they change as screens redraw).
   3. A POST the role cannot make answers at once with the same 403 the server would send, so every screen's own
      error toast says which role is needed. The server still checks every request.
   Does not touch lib.js: it wraps window.fetch and watches the page. */
(() => {
  "use strict";
  const RANK = { viewer: 0, editor: 1, guide: 2, owner: 3 };
  const LABEL = { viewer: "Viewer", editor: "Editor", guide: "Agent guide", owner: "Owner" };
  // known controls -> the role they need (selectors from screens/*.js; a screen can also set data-role itself)
  const LOCKS = [
    [".settings-dial button", "owner"], [".settings-mx-r button", "owner"], [".settings-lcard input[type=checkbox]", "owner"],
    [".ag-onw input", "owner"], [".ag-send input", "owner"], [".ads-act", "pause"],
    ["[data-do=approve]", "editor"], [".tk-foot .btn", "editor"],
  ];
  let me = null;

  const need = (route, body) => {
    if (!me) return "viewer";
    if (route === "sim/run" && body && body.write === false) return "viewer";
    if (route === "sources/add" && !(body && body.save)) return "viewer";
    return (me.routes && me.routes[route]) || "owner";
  };
  const can = (role) => !!me && me.role in RANK && RANK[me.role] >= RANK[role];
  const pauseRole = () => (me && me.editor_can_pause ? "editor" : "owner");

  /* ---- 3. the fetch guard */
  const realFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    try {
      const url = typeof input === "string" ? input : input.url;
      const method = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
      const m = /^(?:https?:\/\/[^/]+)?\/api\/([^?#]+)/.exec(url || "");
      if (me && method === "POST" && m) {
        let body = null;
        try { body = init && typeof init.body === "string" ? JSON.parse(init.body) : null; } catch (e) { body = null; }
        const r = need(m[1], body);
        if (!can(r)) {
          const msg = me.role ? `This needs the ${LABEL[r]} role; you are signed in as ${LABEL[me.role]}.`
            : "Open the console with your personal link (ask the owner for one).";
          return Promise.resolve(new Response(JSON.stringify({ error: msg, needs: r }), { status: 403, headers: { "Content-Type": "application/json" } }));
        }
      }
    } catch (e) { /* never block a request because of the guard itself */ }
    return realFetch(input, init);
  };

  /* ---- 2. lock what the role cannot use */
  function lock(el, role) {
    if (el.dataset.roleLocked === "1" || can(role)) return;
    el.dataset.roleLocked = "1";
    el.disabled = true;
    el.setAttribute("aria-disabled", "true");
    el.title = `Needs the ${LABEL[role]} role`;
    const lab = el.closest("label");
    if (lab) { lab.title = el.title; lab.classList.add("role-locked"); }
    el.classList.add("role-locked");
  }
  function sweep(root) {
    if (!me || me.role === "owner") return;
    const scope = root && root.querySelectorAll ? root : document;
    scope.querySelectorAll("[data-role]").forEach((el) => { if (RANK[el.dataset.role] !== undefined) lock(el, el.dataset.role); });
    for (const [sel, r] of LOCKS) scope.querySelectorAll(sel).forEach((el) => lock(el, r === "pause" ? pauseRole() : r));
  }
  let queued = false;
  const watch = new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; sweep(document); });
  });

  /* ---- 1. who is signed in */
  function badge() {
    const top = document.querySelector("header.top");
    if (!top || document.getElementById("who")) return;
    const el = document.createElement("span");
    el.id = "who";
    el.className = "who-pill" + (me && me.role ? "" : " none");
    const who = !me ? "" : !me.role ? "Not signed in" : me.via === "this computer" ? "This computer" : `Signed in as ${me.email}`;
    el.textContent = me && me.role ? `${who} · ${me.label}` : who;
    el.title = me ? me.can : "";
    const theme = document.getElementById("theme");   // beside the theme button, wherever the shell puts it
    if (theme && theme.parentNode) theme.parentNode.insertBefore(el, theme); else top.append(el);
    const css = document.createElement("style");
    css.textContent = ".who-pill{font:500 12px var(--sans);color:var(--text-2);white-space:nowrap;padding:0 10px;height:28px;display:inline-flex;align-items:center;border-radius:var(--r-md);box-shadow:var(--sh-inset)}"
      + ".who-pill.none{color:var(--neg)}.role-locked{cursor:not-allowed!important}@media (max-width:767px){.who-pill{display:none}}";
    document.head.append(css);
    if (me && !me.role && window.UI && window.UI.toast) window.UI.toast("Open the console with your personal link. Ask the owner for one.", "warn");
  }

  let ready = null;   // the first /api/me read; lib.js boot reuses it instead of asking again
  window.ACCESS = { get me() { return me; }, get ready() { return ready; }, can, need, LABEL, RANK, refresh: load };
  async function load() {
    try {
      const r = await realFetch("/api/me", { headers: { Accept: "application/json" } });
      me = r.ok ? await r.json() : null;
    } catch (e) { me = null; }
    const old = document.getElementById("who");
    if (old) old.remove();
    badge();
    sweep(document);
    return me;
  }
  function start() {
    ready = load();
    watch.observe(document.body, { childList: true, subtree: true });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
