/* Step-by-step setup (PRD 25). One instruction per screen, Back and Next, a last screen that checks it works.
   Loads after kit.js; adds to window.K. Styles: wizard.css (prefix wz-).

     K.wizard({title, steps, finish, finishLabel = "Verify", review = true, onDone})
         steps: [{title, text?, link?: {label, url}, field?: {key, label, secret?, kind?: "text"|"json", placeholder?,
                  optional?, saved?}, body?(el, values)}]
         finish(values) -> {ok, detail}   runs on the last screen; a field left empty keeps what is saved.
     K.setup.open(id, {onDone})   the connection's steps from /api/desk/setup/flow (core/console/setup_flows.py),
                                  saved and checked with /api/desk/setup/save.
     K.setup.button(id, {label = "Set up", kind = "primary"})   one "+ Set up" button that opens it.
     K.setup.gate(el, id, {title?, onDone})   fills el with a small "not set up" line and the button (for screens
                                              that need a connection before they can show anything).
   Values go only to this console's own server; nothing typed is kept in the browser. */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;
  const PLUS = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';
  const OUT = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>';
  const TICK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 12.5l4 4 8-9"/></svg>';
  const CROSS = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7 7 17"/></svg>';
  const EYE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  const ico = (svg, cls) => h("span", { class: cls || "wz-i", html: svg });

  function wizard({ title, steps = [], finish, finishLabel = "Verify", review = true, onDone } = {}) {
    const values = {};
    const all = review ? [...steps, { review: true, title: "Check" }] : steps;
    let i = 0, result = null, busy = false;
    const before = document.activeElement;
    const bar = h("div", { class: "wz-bar" }, h("i"));
    const count = h("span", { class: "wz-count num" });
    const body = h("div", { class: "wz-body" });
    const back = h("button", { type: "button", class: "btn line" }, "Back");
    const next = h("button", { type: "button", class: "btn primary" }, "Next");
    const x = h("button", { type: "button", class: "wz-x", "aria-label": "Close" }, ico(CROSS));
    const box = h("div", { class: "modal wz", role: "dialog", "aria-modal": "true", "aria-label": title || "Set up" },
      h("header", { class: "wz-head" }, h("h2", null, title || "Set up"), count, x), bar, body,
      h("footer", { class: "wz-foot" }, back, next));
    const scrim = h("div", { class: "scrim", onclick: (e) => { if (e.target === scrim) close(); } }, box);

    function close() {
      if (!scrim.isConnected) return;
      scrim.remove(); document.removeEventListener("keydown", key, true); removeEventListener("hashchange", close);
      if (result && result.ok && onDone) onDone(result);
      before && before.focus && before.focus();
    }
    function key(e) {
      if (e.key === "Escape") { e.stopPropagation(); close(); return; }
      if (e.key === "Tab") {   // keep focus inside the dialog
        const f = [...box.querySelectorAll("button, [href], input, textarea")].filter((n) => !n.disabled && n.offsetParent);
        if (f.length && e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
        else if (f.length && !e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
      }
      if (e.key === "Enter" && !e.shiftKey && e.target.tagName !== "TEXTAREA" && e.target.tagName !== "BUTTON" && e.target.tagName !== "A") {
        e.preventDefault(); if (!next.disabled) next.click();
      }
    }
    const step = () => all[i];
    const need = (s) => s.field && !s.field.optional && !s.field.saved && !String(values[s.field.key] || "").trim();

    function fieldEl(f) {
      const id = "wz-" + f.key;
      const input = f.kind === "json"
        ? h("textarea", { id, class: "field wz-json num", rows: 5, spellcheck: "false", placeholder: f.placeholder || "" })
        : h("input", { id, class: "field", type: f.secret ? "password" : "text", autocomplete: "off", spellcheck: "false",
          placeholder: f.saved ? "Saved. Leave empty to keep." : (f.placeholder || "") });
      input.value = values[f.key] || "";
      input.addEventListener("input", () => { values[f.key] = input.value; paintFoot(); });
      const row = h("div", { class: "wz-in" }, input);
      if (f.secret && f.kind !== "json") {
        const eye = h("button", { type: "button", class: "wz-eye", "aria-label": "Show" }, ico(EYE));
        eye.onclick = () => { input.type = input.type === "password" ? "text" : "password"; input.focus(); };
        row.append(eye);
      }
      setTimeout(() => input.focus(), 30);
      return h("label", { class: "wz-field", for: id }, h("span", null, f.label, f.optional ? h("em", null, " optional") : null), row);
    }

    function reviewEl() {
      const rows = steps.filter((s) => s.field).map((s) => {
        const f = s.field, typed = String(values[f.key] || "").trim();
        const ok = typed || f.saved;
        return h("li", { class: ok ? "is-ok" : (f.optional ? "is-skip" : "is-miss") }, ico(ok ? TICK : CROSS),
          h("span", null, f.label), h("b", null, typed ? (f.secret ? "Added" : typed.slice(0, 40)) : f.saved ? "Saved" : f.optional ? "Skipped" : "Missing"));
      });
      const out = h("div", { class: "wz-result", "aria-live": "polite" });
      if (result) out.append(...[ico(result.ok ? TICK : CROSS, "wz-ri " + (result.ok ? "ok" : "bad")), h("span", null, result.ok ? "Connected" : "Not yet"),
        result.detail ? h("small", null, result.detail) : null].filter(Boolean));
      return h("div", null, rows.length ? h("ul", { class: "wz-list" }, ...rows) : null, out);
    }

    function paint() {
      const s = step();
      count.textContent = s.review ? "" : `${i + 1} of ${steps.length}`;
      bar.firstChild.style.width = `${Math.round(((i + (s.review ? 1 : 0)) / Math.max(1, steps.length)) * 100)}%`;
      body.replaceChildren(...[h("h3", { class: "wz-t" }, s.title || ""), s.text ? h("p", { class: "wz-p" }, s.text) : null].filter(Boolean));
      if (s.link) body.append(h("a", { class: "btn line wz-link", href: s.link.url, target: "_blank", rel: "noopener noreferrer" }, s.link.label, ico(OUT)));
      if (s.field) body.append(fieldEl(s.field));
      if (s.body) { const host = h("div", { class: "wz-custom" }); body.append(host); s.body(host, values, paintFoot); }
      if (s.review) body.append(reviewEl());
      paintFoot();
      if (!s.field && !box.contains(document.activeElement)) setTimeout(() => (next.disabled ? x : next).focus(), 0);
    }
    function paintFoot() {
      const s = step();
      back.disabled = i === 0 || busy;
      back.style.visibility = i === 0 ? "hidden" : "visible";
      if (s.review || (!review && i === all.length - 1)) {
        next.textContent = result && result.ok ? "Done" : busy ? "Checking..." : finishLabel;
        next.disabled = busy || (!result?.ok && steps.some(need));
      } else {
        next.textContent = "Next";
        next.disabled = !!(s.valid ? !s.valid(values) : need(s));
      }
    }
    back.onclick = () => { if (i > 0) { i--; result = null; paint(); next.focus(); } };
    next.onclick = async () => {
      const s = step();
      const last = s.review || (!review && i === all.length - 1);
      if (!last) { i++; paint(); if (!step().field) next.focus(); return; }
      if (result && result.ok) { close(); return; }
      busy = true; paintFoot();
      try { result = finish ? await finish({ ...values }) : { ok: true }; }
      catch (e) { result = { ok: false, detail: e.message || String(e) }; }
      busy = false;
      if (result && result.ok) for (const k of Object.keys(values)) values[k] = "";   // nothing typed stays in the page
      paint();
    };
    x.onclick = close;
    document.body.append(scrim);
    document.addEventListener("keydown", key, true);
    addEventListener("hashchange", close);
    paint();
    return close;
  }

  async function open(id, { onDone } = {}) {
    let d;
    try { d = await UI.api(`/api/desk/setup/flow?id=${encodeURIComponent(id)}`, { fresh: true }); }
    catch (e) { UI.toast(e.message, "err"); return; }
    if (!d || !d.steps) { UI.toast("Could not open setup.", "err"); return; }
    const steps = d.steps.map((s) => s.field ? { ...s, field: { ...s.field, saved: !!(d.filled || {})[s.field.key] } } : s);
    return wizard({
      title: `Set up ${d.name}`, steps, onDone: (r) => { K.setup._bump(); onDone && onDone(r); },
      finish: async (values) => {
        const clean = {};
        for (const [k, v] of Object.entries(values)) if (String(v || "").trim()) clean[k] = v;
        return UI.api("/api/desk/setup/save", { method: "POST", body: { id, values: clean } });
      },
    });
  }

  function button(id, { label = "Set up", kind = "primary", onDone, cls = "" } = {}) {
    const b = h("button", { type: "button", class: `btn ${kind} sm wz-btn ${cls}`.trim() }, ico(PLUS), h("span", null, label));
    b.onclick = () => open(id, { onDone });
    return b;
  }

  function gate(el, id, { title, onDone } = {}) {
    el.replaceChildren(h("div", { class: "wz-gate" }, h("span", null, title || "Not set up yet"), button(id, { onDone })));
    return el;
  }

  const subs = new Set();
  K.wizard = wizard;
  K.setup = { open, button, gate, on: (fn) => { subs.add(fn); return () => subs.delete(fn); }, _bump: () => subs.forEach((f) => { try { f(); } catch (e) { /* a closed screen */ } }) };
})();
