/* Skills library (#library) and My skills (#library-mine): e-commerce workflows, agents, skills and prompts to install.
   Every card shows what you get: a real example picture, or a small preview drawn from the item's own outputs.
   Data: /api/desk/library (core/console/skills_library.py). Styles: screens/library.css (prefix lb-). */
(() => {
  "use strict";
  const UI = window.UI, K = window.K;
  if (!UI || !K) return;
  const { h } = UI;

  const ART = "library/";
  const TYPE = {
    workflow: { one: "Workflow", many: "Workflows", say: "A whole job, step by step", ico: '<circle cx="5" cy="6" r="2.2"/><circle cx="19" cy="12" r="2.2"/><circle cx="5" cy="18" r="2.2"/><path d="M7.2 6H13a3 3 0 0 1 3 3v0M7.2 18H13a3 3 0 0 0 3-3v0"/>' },
    agent: { one: "Agent", many: "Agents", say: "A specialist you give work to", ico: '<circle cx="12" cy="8" r="3.6"/><path d="M4.8 20c.8-4 3.7-6 7.2-6s6.4 2 7.2 6"/>' },
    skill: { one: "Skill", many: "Skills", say: "One job your AI learns to do", ico: '<path d="M12 3l2.4 5.6L20 11l-5.6 2.4L12 19l-2.4-5.6L4 11l5.6-2.4z"/>' },
    prompt: { one: "Prompt", many: "Prompts", say: "Text you copy, fill in and paste", ico: '<path d="M5 5h14v10H10l-5 4z"/><path d="M9 9h6M9 12h4"/>' },
  };
  const ORDER = { workflow: 0, agent: 1, skill: 2, prompt: 3 };
  // the picture on each shelf tile
  const TILE = {
    "image-ads": "ex:x-versus", "video-ads": "ex:x-creator", "video-editing": "ex:x-editdesk", "photo-shoots": "ex:x-homeshoot", "copy-hooks": "ex:x-hooks",
    "creative-strategy": "grid", research: "quote", "brand-brain": "ex:x-moodboard", "offers-pricing": "ex:x-bundle", "landing-pages": "ex:x-landing", cro: "funnel", store: "ex:x-phonepage",
    "meta-ads": "campaign", "google-ads": "search", "other-ads": "ex:x-live", "seo-ai": "search", "email-sms": "ex:x-inbox", "social-creators": "ex:x-gifting", marketplaces: "ex:x-catalog",
    "profit-reports": "cohort", "sourcing-stock": "ex:x-stock", "support-sales": "chat",
  };
  const S = { data: null, cat: "", type: "", q: "", shown: 48, busy: "" };
  let ROOT = null, CTX = null, MINE = false;

  const svg = (inner, cls = "lb-i") => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${inner}</svg>`;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const clip = (s, n) => { s = String(s || "").trim(); return s.length > n ? s.slice(0, n - 1).replace(/[\s,;:.]+\S*$/, "") + "…" : s; };
  const seed = (s) => { let x = 7; for (const c of String(s)) x = (x * 31 + c.charCodeAt(0)) >>> 0; return () => { x = (Math.imul(x, 1103515245) + 12345) >>> 0; return (x >>> 8) / 16777216; }; };

  /* ------------------------------------------------------------------ previews (320 x 200) */
  let uid = 0;
  const R = (x, y, w, hh, c = "l", r = 4) => `<rect class="${c}" x="${x}" y="${y}" width="${Math.max(0, w)}" height="${hh}" rx="${r}"/>`;
  const T = (x, y, t, c = "t", extra = "") => `<text class="${c}" x="${x}" y="${y}" ${extra}>${esc(t)}</text>`;
  const IMG = (n, x, y, w, hh, r = 6) => { const id = "lbc" + (uid += 1); return `<clipPath id="${id}"><rect x="${x}" y="${y}" width="${w}" height="${hh}" rx="${r}"/></clipPath><image href="${ART}${n}.webp" x="${x}" y="${y}" width="${w}" height="${hh}" preserveAspectRatio="xMidYMid slice" clip-path="url(#${id})"/>`; };
  const PICS = ["x-flatlay", "x-commute", "x-creator", "x-mug", "x-unbox", "x-macro", "x-street", "x-homeshoot", "x-demo", "x-founder"];
  const pic = (i) => PICS[i % PICS.length];
  const DRAW = {
    ad: (r) => IMG(pic(Math.floor(r() * 10)), 96, 18, 128, 164, 8),
    video: (r) => IMG(pic(Math.floor(r() * 6)), 104, 12, 112, 176, 12) + '<circle class="play" cx="160" cy="100" r="18"/><path class="playt" d="M155 91l14 9-14 9z"/>' + R(116, 160, 88, 5, "w", 2) + R(128, 170, 64, 5, "w", 2),
    gallery: (r) => { const o = Math.floor(r() * 10); return IMG(pic(o), 24, 24, 132, 152, 8) + IMG(pic(o + 1), 164, 24, 64, 72) + IMG(pic(o + 2), 236, 24, 60, 72) + IMG(pic(o + 3), 164, 104, 64, 72) + IMG(pic(o + 4), 236, 104, 60, 72); },
    posts: (r) => { const o = Math.floor(r() * 10); return [0, 1, 2, 3, 4, 5].map((i) => IMG(pic(o + i), 58 + (i % 3) * 70, 26 + Math.floor(i / 3) * 76, 64, 70, 5)).join(""); },
    timeline: (r) => IMG("x-street", 98, 14, 124, 82) + R(24, 110, 272, 1, "ln", 0) + [0, 1, 2, 3, 4].map((i) => IMG(pic(i * 2 + 1), 24 + i * 55, 118, 51, 28, 3)).join("") + [0, 1, 2].map((i) => R(24 + i * 92, 151, 60 + r() * 26, 10, "v", 3)).join("") + Array.from({ length: 54 }, (_, i) => { const a = 3 + r() * 13; return R(24 + i * 5, 178 - a / 2, 2.4, a, "m", 1); }).join("") + '<path class="vs" d="M138 104v86"/><circle class="v" cx="138" cy="105" r="3.5"/>',
    page: (r) => R(60, 12, 200, 176, "card", 8) + IMG(pic(Math.floor(r() * 8)), 72, 26, 84, 100, 5) + R(166, 28, 80, 8, "d", 2) + R(166, 42, 62, 8, "d", 2) + [0, 1, 2].map((i) => `<path class="vs" d="M167 ${66 + i * 13}l3 3 5-6"/>` + R(180, 63 + i * 13, 48 + r() * 16, 4, "m", 2)).join("") + R(166, 108, 80, 18, "v", 4) + R(72, 138, 176, 4, "l", 2) + R(72, 148, 150, 4, "l", 2) + R(72, 162, 54, 16, "soft", 3) + R(133, 162, 54, 16, "soft", 3) + R(194, 162, 54, 16, "soft", 3),
    listing: (r) => { const o = Math.floor(r() * 10); return R(42, 20, 236, 160, "card", 8) + [0, 1, 2].map((i) => IMG(pic(o + i), 54 + i * 73, 32, 66, 84, 5) + R(54 + i * 73, 124, 52, 5, "d", 2) + R(54 + i * 73, 134, 38, 4, "m", 2) + R(54 + i * 73, 148, 66, 18, i === 1 ? "v" : "soft", 3)).join(""); },
    brand: () => R(40, 24, 240, 152, "card", 8) + T(58, 84, "Aa", "big") + R(58, 104, 62, 4, "m", 2) + R(58, 114, 48, 4, "l", 2) + ["s7", "s5", "s3", "v", "s1"].map((c, i) => R(140 + i * 25, 44, 22, 44, c, 4)).join("") + R(140, 102, 122, 5, "d", 2) + R(140, 114, 106, 4, "m", 2) + R(140, 124, 116, 4, "m", 2) + R(58, 146, 46, 16, "soft", 8) + R(110, 146, 58, 16, "soft", 8) + R(174, 146, 40, 16, "soft", 8),
    grid: (r) => { let s = R(40, 20, 240, 160, "card", 8); for (let y = 0; y < 4; y += 1) for (let x = 0; x < 5; x += 1) { const v = r(); s += R(54 + x * 43, 34 + y * 34, 38, 28, v > 0.72 ? "v" : v > 0.42 ? "soft2" : "soft", 4); } return s; },
    quote: (r, g) => R(44, 30, 232, 62, "card", 8) + T(58, 54, clip(g[0], 34)) + R(58, 68, 150, 4, "m", 2) + R(58, 78, 108, 4, "l", 2) + R(60, 102, 216, 62, "card", 8) + T(74, 126, clip(g[1] || g[0], 31)) + R(74, 140, 136, 4, "m", 2) + R(74, 150, 90, 4, "l", 2),
    hook: (r, g) => R(36, 26, 248, 148, "card", 8) + [0, 1, 2].map((i) => T(52, 60 + i * 40, i + 1, "n") + (g[i] ? T(72, 60 + i * 40, clip(g[i], 31), i ? "t" : "tb") : R(72, 54 + i * 40, 150 - i * 20, 5, "m", 2)) + (i < 2 ? R(52, 74 + i * 40, 216, 1, "ln", 0) : "")).join(""),
    script: (r) => R(44, 18, 232, 164, "card", 8) + [0, 1, 2, 3, 4].map((i) => T(58, 46 + i * 30, `0:${String(i * 4).padStart(2, "0")}`, "n") + R(96, 32 + i * 30, 28, 20, i === 0 ? "v" : "soft2", 3) + R(134, 35 + i * 30, 70 + r() * 54, 5, "d", 2) + R(134, 45 + i * 30, 50 + r() * 50, 4, "m", 2)).join(""),
    offer: () => R(34, 34, 78, 132, "card", 8) + R(121, 22, 78, 156, "card sel", 8) + R(208, 34, 78, 132, "card", 8) + [[34, 34, 1], [121, 22, 2], [208, 34, 3]].map(([x, y, n]) => Array.from({ length: n }, (_, i) => R(x + 41 - n * 9 + i * 18, y + 24, 15, 34, n === 2 ? "v" : "s3", 3)).join("") + R(x + 16, y + 74, 46, 6, "d", 2) + R(x + 22, y + 86, 34, 4, "m", 2) + R(x + 12, y + 104, 54, 14, n === 2 ? "v" : "soft2", 4)).join(""),
    funnel: (r) => [240, 188 - r() * 20, 120 - r() * 20, 74 - r() * 16].map((x, i) => R(160 - x / 2, 26 + i * 39, x, 32, ["s3", "s3", "v", "s5"][i], 5)).join(""),
    campaign: (r) => R(28, 22, 264, 156, "card", 8) + [0, 1, 2, 3].map((i) => R(42, 40 + i * 34, 20, 11, i === 2 ? "s3" : "v", 6) + `<circle class="k" cx="${i === 2 ? 48 : 56.5}" cy="${45.5 + i * 34}" r="4"/>` + R(74, 40 + i * 34, 58 + r() * 34, 5, "d", 2) + R(74, 49 + i * 34, 40 + r() * 20, 4, "l", 2) + R(184, 43 + i * 34, 92, 6, "soft2", 3) + R(184, 43 + i * 34, 24 + r() * 62, 6, "s5", 3) + (i < 3 ? R(42, 62 + i * 34, 236, 1, "ln", 0) : "")).join(""),
    search: (r, g, it) => R(40, 22, 240, 26, "card", 13) + '<circle class="o" cx="56" cy="34" r="4.5"/><path class="os" d="M59.5 37.5l4 4"/>' + T(72, 39, clip(it.title, 32)) + [0, 1, 2].map((i) => R(40, 64 + i * 42, 14, 14, i ? "s3" : "v", 4) + R(62, 65 + i * 42, 110 + r() * 60, 6, "d", 2) + R(62, 77 + i * 42, 190 + r() * 26, 4, "m", 2) + R(62, 86 + i * 42, 120 + r() * 60, 4, "l", 2)).join(""),
    email: (r) => R(88, 12, 144, 200, "card", 8) + R(142, 24, 36, 6, "d", 2) + IMG(pic(Math.floor(r() * 8)), 100, 38, 120, 66, 4) + R(112, 114, 96, 7, "d", 2) + R(106, 128, 108, 4, "m", 2) + R(118, 137, 84, 4, "m", 2) + R(128, 150, 64, 16, "v", 4) + R(100, 176, 56, 40, "soft2", 3) + R(164, 176, 56, 40, "soft2", 3),
    chat: (r, g) => R(44, 28, 158, 30, "s2", 12) + T(57, 47, clip(g[0], 23)) + R(116, 68, 160, 44, "v", 12) + R(130, 81, 118, 5, "w", 2) + R(130, 92, 84, 5, "w", 2) + R(44, 122, 110, 26, "s2", 12) + R(57, 132, 74, 5, "d", 2) + R(176, 156, 100, 22, "v", 11) + R(190, 164, 66, 5, "w", 2),
    table: (r, g) => R(28, 24, 264, 152, "card", 8) + R(42, 36, 50, 5, "m", 2) + R(206, 36, 30, 5, "m", 2) + R(28, 50, 264, 1, "ln", 0) + [0, 1, 2].map((i) => (g[i] ? T(42, 76 + i * 40, clip(g[i], 25)) : R(42, 70 + i * 40, 90, 5, "m", 2)) + R(206, 68 + i * 40, 74, 7, "soft2", 3) + R(206, 68 + i * 40, 20 + r() * 50, 7, i === 0 ? "v" : "s5", 3) + (i < 2 ? R(42, 91 + i * 40, 236, 1, "ln", 0) : "")).join(""),
    check: (r, g) => R(36, 26, 248, 148, "card", 8) + [0, 1, 2].map((i) => `<circle class="${i < 2 ? "v" : "s3"}" cx="60" cy="${56 + i * 40}" r="8"/>` + (i < 2 ? `<path class="ck" d="M56.5 ${56 + i * 40}l2.6 2.8 4.6-5.4"/>` : "") + (g[i] ? T(78, 60 + i * 40, clip(g[i], 30)) : R(78, 53 + i * 40, 120, 5, "m", 2)) + (i < 2 ? R(78, 76 + i * 40, 190, 1, "ln", 0) : "")).join(""),
    calendar: (r) => { let s = R(44, 20, 232, 160, "card", 8) + R(58, 32, 60, 6, "d", 2); for (let y = 0; y < 4; y += 1) for (let x = 0; x < 7; x += 1) { const v = r(); s += R(58 + x * 30, 50 + y * 31, 26, 26, "soft2", 4) + (v > 0.62 ? R(61 + x * 30, 64 + y * 31, 20, 7, v > 0.82 ? "v" : "s5", 2) : ""); } return s; },
    bars: (r) => R(28, 70, 264, 1, "ln", 0) + R(28, 115, 264, 1, "ln", 0) + [0, 1, 2, 3, 4, 5, 6, 7].map((i) => { const v = 30 + i * 9 + r() * 38; return R(40 + i * 31, 160 - v, 20, v, i > 5 ? "v" : "s3", 3); }).join("") + R(28, 160, 264, 1, "ln2", 0),
    line: (r) => { let y = 140; const p = Array.from({ length: 9 }, (_, i) => { y = Math.max(34, Math.min(158, y - 11 + (r() - 0.5) * 26)); return [32 + i * 24, y]; }); const z = p[8]; return [60, 100, 140].map((v) => R(28, v, 264, 1, "ln", 0)).join("") + `<path class="band" d="M${z[0]} ${z[1]}L292 ${z[1] - 30}V${z[1] + 4}z"/><path class="pl" d="M${p.map((q) => q.join(" ")).join("L")}"/><path class="pl dash" d="M${z[0]} ${z[1]}L292 ${z[1] - 14}"/><circle class="v" cx="${z[0]}" cy="${z[1]}" r="4"/>`; },
    cohort: () => { let s = ""; for (let y = 0; y < 6; y += 1) for (let x = 0; x < 7 - y; x += 1) s += R(44 + x * 34, 20 + y * 27, 31, 24, "q" + Math.max(1, 5 - Math.round(x * 0.75 + (y % 2) * 0.4)), 4); return s; },
    split: (r) => { const o = Math.floor(r() * 10); return R(40, 22, 112, 156, "card", 8) + R(168, 22, 112, 156, "card sel", 8) + T(52, 42, "A", "n") + T(180, 42, "B", "n") + [40, 168].map((x, i) => IMG(pic(o + i), x + 12, 52, 88, 62, 4) + R(x + 12, 122, 70 - i * 14, 6, "d", 2) + R(x + 12, 134, 54, 4, "m", 2) + R(x + 12, 150, i ? 88 : 56, 14, i ? "v" : "s3", 4)).join(""); },
    flow: (r, g, it) => { const st = it.steps || []; return st.slice(0, 4).map((s, i) => (i < Math.min(3, st.length - 1) ? `<path class="lnk" d="M40 ${47 + i * 42}v20"/>` : "") + `<circle class="${i ? "s2" : "v"}" cx="40" cy="${36 + i * 42}" r="11"/>` + T(40, 40 + i * 42, i + 1, i ? "nc" : "ncw", 'text-anchor="middle"') + T(62, 40 + i * 42, clip(s.title, 34), i ? "t" : "tb")).join("") + (st.length > 4 ? T(300, 190, `+${st.length - 4} more`, "n", 'text-anchor="end"') : ""); },
  };
  /** the picture of an item or shelf: an example image, a portrait, or a drawn preview */
  function picture(it, kind) {
    const k = kind || it.thumb || "grid";
    if (k === "agent") return h("div", { class: "lb-pic is-face" }, h("img", { src: `${ART}agent-${it.id}.webp`, alt: "", loading: "lazy", width: 320, height: 320 }));
    if (k.startsWith("ex:")) return h("div", { class: ["lb-pic", "is-photo", k.startsWith("ex:x-") && "is-land"] }, h("img", { src: `${ART}${k.slice(3)}.webp`, alt: "", loading: "lazy" }));
    const g = it.get && it.get.length ? it.get : [it.title];
    return h("div", { class: "lb-pic is-draw", html: `<svg viewBox="0 0 320 200" aria-hidden="true">${(DRAW[k] || DRAW.grid)(seed(it.id || it.title), g, it)}</svg>` });
  }

  /** the example pictures show a real brand so you see what the work looks like; say plainly that the brand did not make them */
  const madeFor = (it) => (String(it.thumb || "").startsWith("ex:") ? h("p", { class: "lb-made" }, S.data.example) : null);

  /* ------------------------------------------------------------------ actions */
  const callOf = (it) => (it.own ? it.call : it.id);
  const isPrompt = (it) => it.type === "prompt" && !it.own;
  const zipUrl = (it) => `/api/desk/library/zip?id=${encodeURIComponent(it.id)}`;
  const fileOf = (it) => CTX.api(`/api/desk/library/file?id=${encodeURIComponent(it.id)}`, { fresh: true });
  async function copy(text, said) {
    try { await navigator.clipboard.writeText(text); K.toast(said, "ok"); }
    catch (e) { K.toast("Your browser blocked the copy. Use Download instead.", "bad"); }
  }
  async function copyFile(it) { try { await copy((await fileOf(it)).text, "Copied. Paste it into your AI chat."); } catch (e) { K.toast(e.message, "bad"); } }
  function howTo(it) {
    if (it.type === "agent") return `In Claude Code, say "Ask ${it.id} to" and describe the job.`;
    if (it.rules) return "Other skills read this one. Claude opens it when the job needs it.";
    return `In Claude, type /${callOf(it)} or describe the job.`;
  }
  async function toggle(it, after) {
    if (S.busy) return;
    S.busy = it.id; after();
    try {
      const on = it.installed !== "yes";
      const d = await CTX.api(`/api/desk/library/${on ? "install" : "remove"}`, { method: "POST", body: { id: it.id } });
      it.installed = d.installed;
      K.toast(on ? `Installed. ${howTo(it)}` : "Removed from your Claude folder.", "ok");
    } catch (e) { K.toast(e.message, "bad"); }
    S.busy = ""; after();
  }
  /** the one button an item needs: copy a prompt, install the rest, download when this person cannot install */
  function mainButton(it, big, after) {
    const box = h("span", { class: "lb-act" }), size = big ? "" : "sm";
    const stop = (fn) => (e) => { e.stopPropagation(); if (fn) fn(); };
    const draw = () => {
      const taken = it.installed === "other";
      box.replaceChildren(
        isPrompt(it) ? h("button", { type: "button", class: ["btn", big ? "primary" : "line", size], onclick: stop(() => copyFile(it)) }, "Copy")
          : it.installed === "yes" ? h("button", { type: "button", class: ["btn", "line", size, "lb-on"], "aria-label": `${it.title} is installed`, onclick: stop(() => { if (!big) open(it); }) }, h("span", { html: svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>') }), "Installed")
            : !S.data.can_install ? h("a", { class: ["btn", "line", size], href: zipUrl(it), onclick: stop() }, "Download")
              : h("button", { type: "button", class: ["btn", big ? "primary" : "line", size], disabled: S.busy === it.id || taken || it.missing || null, title: taken ? "You already have one with this name" : null, onclick: stop(() => toggle(it, after || draw)) }, S.busy === it.id ? "Installing" : taken ? "You have it" : "Install"));
    };
    draw();
    return box;
  }

  /* ------------------------------------------------------------------ cards */
  const kindTag = (it) => h("span", { class: "lb-kind" }, h("span", { html: svg(TYPE[it.type].ico) }), it.rules ? "Rules file" : TYPE[it.type].one, it.name ? h("em", null, it.name) : null, it.own ? h("i", null, "Yours") : null);
  function card(it) {
    const brings = it.type === "workflow" ? `${it.steps.length} steps` : it.type === "agent" ? `${it.skills.length} skills` : `For: ${it.who}`;
    return h("article", { class: ["lb-card", "is-" + it.type], tabindex: "0", role: "button", "aria-label": `${TYPE[it.type].one}: ${it.title}`,
      onclick: () => open(it), onkeydown: (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); open(it); } } },
      picture(it),
      h("div", { class: "lb-b" }, kindTag(it), h("h3", null, it.title), h("p", null, it.what)),
      h("div", { class: "lb-f" }, h("span", { class: "lb-gets" }, brings), mainButton(it)));
  }

  /* ------------------------------------------------------------------ one item */
  function open(it) {
    const sec = (title, ...kids) => h("section", { class: "lb-sec" }, h("h3", null, title), kids);
    const list = (title, rows, cls) => (rows && rows.length ? h("section", { class: ["lb-sec", cls] }, h("h3", null, title), h("ul", null, rows.map((x) => h("li", null, x)))) : null);
    const byId = new Map(S.data.items.map((x) => [x.id, x]));
    UI.drawer({
      title: it.name ? `${it.name}, ${it.title}` : it.title, width: "min(560px, 100vw)",
      body: (el) => {
        const btns = h("div", { class: "lb-btns" });
        // PRD 26: the one main action stays a button; Download, Copy text and Remove sit in one ⋯ menu
        const download = () => { const a = h("a", { href: zipUrl(it), download: "" }); document.body.append(a); a.click(); a.remove(); };
        const paintBtns = () => btns.replaceChildren(mainButton(it, true, () => { paintBtns(); if (!S.busy) paintCards(); }),
          K.rowMenu([
            // when this person cannot install, the main button is already Download
            isPrompt(it) || it.installed === "yes" || S.data.can_install ? { label: "Download", hint: "The zip, to upload on Claude's website", onClick: download } : null,
            isPrompt(it) ? null : { label: "Copy text", onClick: () => copyFile(it) },
            it.installed === "yes" ? { label: "Remove", hint: "From your Claude folder", danger: true, onClick: () => toggle(it, () => { paintBtns(); if (!S.busy) paintCards(); }) } : null,
          ], `More for ${it.title}`));
        paintBtns();
        const file = h("pre", { class: "lb-file", hidden: true, tabindex: "0" });
        const read = h("button", { type: "button", class: "lb-link", "aria-expanded": "false", onclick: async () => {
          if (file.hidden && !file.textContent) { try { file.textContent = (await fileOf(it)).text; } catch (e) { K.toast(e.message, "bad"); return; } }
          file.hidden = !file.hidden; read.setAttribute("aria-expanded", String(!file.hidden)); read.textContent = file.hidden ? "Read the file" : "Hide the file";
        } }, "Read the file");
        el.append(h("div", { class: "lb-item" }, [
          picture(it), madeFor(it), h("div", { class: "lb-meta" }, kindTag(it), h("span", null, S.data.cats[it.cat].label), h("span", null, `For: ${it.who}`)),
          h("p", { class: "lb-what" }, it.what), it.when ? h("p", { class: "lb-when" }, it.when) : null,
          btns,
          h("div", { class: "lb-two" }, list("You give it", it.need), list("You get", it.get, "is-get")),
          it.steps ? sec("The steps", h("ol", { class: "lb-steps" }, it.steps.map((s) => h("li", null, h("button", { type: "button", onclick: () => { const t = byId.get(s.id); if (t) open(t); } }, s.why), h("small", null, s.title))))) : null,
          it.stop ? sec("Where it waits for you", h("p", null, it.stop)) : null,
          it.skills && it.skills.length ? sec("Skills it brings", h("div", { class: "lb-chips" }, it.skills.map((s) => byId.get(s)).filter(Boolean).map((t) => h("button", { type: "button", class: "lb-chip", onclick: () => open(t) }, t.title)))) : null,
          sec("How to use it", isPrompt(it) ? h("p", null, "Copy it, fill in the blanks in [SQUARE BRACKETS] and paste it into Claude, ChatGPT or Gemini.") : h("p", null, howTo(it)),
            it.ask ? h("div", { class: "lb-ask" }, h("span", null, it.ask), h("button", { type: "button", class: "btn line sm", onclick: () => copy(it.ask, "Copied. Paste it into Claude.") }, "Copy")) : null,
            isPrompt(it) ? null : h("p", { class: "lb-when" }, "On Claude's website, press Download and upload the zip in Settings, under Skills."),
            it.tools && it.tools.length ? h("p", { class: "lb-when" }, `Needs: ${it.tools.join(", ")}.`) : null),
          read, file].filter(Boolean)));
      },
    });
  }

  /* ------------------------------------------------------------------ the library */
  const STOP = new Set(["a", "an", "the", "for", "to", "of", "in", "and", "my", "with", "from", "that", "me", "i", "need"]);
  function find() {
    const words = S.q.toLowerCase().split(/[^a-z0-9]+/).filter((w) => w && !STOP.has(w)).map((w) => (w.length > 4 && w.endsWith("s") ? w.slice(0, -1) : w));
    const score = (it) => {
      const title = it.title.toLowerCase(), cat = S.data.cats[it.cat].label.toLowerCase();
      const all = `${title} ${it.name || ""} ${it.what} ${(it.get || []).join(" ")} ${cat} ${it.who} ${TYPE[it.type].one} ${it.id}`.toLowerCase();
      let n = 0;
      for (const w of words) { if (title.includes(w)) n += 3; else if (cat.includes(w)) n += 2; else if (all.includes(w)) n += 1; else return -1; }
      return n;
    };
    return S.data.items.filter((it) => (!S.cat || it.cat === S.cat) && (!S.type || it.type === S.type)).map((it) => [it, score(it)]).filter((x) => x[1] >= 0)
      .sort((a, b) => b[1] - a[1] || ORDER[a[0].type] - ORDER[b[0].type]).map((x) => x[0]);
  }
  const countIn = (cat, type) => S.data.items.reduce((n, it) => n + ((!cat || it.cat === cat) && (!type || it.type === type) ? 1 : 0), 0);
  let OUT = null, RAIL = null, TYPES = null, SEARCH = null;
  const go = (patch) => { Object.assign(S, { shown: 48 }, patch); paint(); ROOT.scrollIntoView({ block: "start" }); };
  const clear = () => { SEARCH.value = ""; go({ q: "", cat: "", type: "" }); };

  function paintRail() {
    const row = (id, label, n) => h("button", { type: "button", class: "lb-r", "aria-current": String(S.cat === id), onclick: () => go({ cat: id }) }, h("span", null, label), h("i", null, String(n)));
    RAIL.replaceChildren(row("", "Everything", countIn("", S.type)), ...S.data.groups.flatMap((g) => [h("h4", null, g.label), ...g.cats.map((c) => row(c, S.data.cats[c].label, countIn(c, S.type)))]));
    const on = RAIL.querySelector('[aria-current="true"]');
    if (on && RAIL.scrollWidth > RAIL.clientWidth) RAIL.scrollLeft = on.offsetLeft - 60;
  }
  function paintTypes() {
    // PRD 26: five types are one pick from a list, so a dropdown (with counts), not a row of pills
    const sel = h("select", { class: "field lb-type-sel", "aria-label": "Type" },
      ["", "workflow", "agent", "skill", "prompt"].map((t) => h("option", { value: t, selected: S.type === t || null, title: t ? TYPE[t].say : null },
        `${t ? TYPE[t].many : "All types"} (${countIn(S.cat, t)})`)));
    sel.addEventListener("change", () => go({ type: sel.value }));
    TYPES.replaceChildren(sel);
  }
  const shelf = (title, sub, kids, more) => h("section", { class: "lb-shelf" }, h("header", null, h("h2", null, title), sub ? h("p", null, sub) : null, more || null), kids);
  const grid = (items) => h("div", { class: "lb-grid" }, items.map((x) => card(x)));
  const moreButton = (n, fn) => (n > S.shown ? h("div", { class: "lb-more" }, h("button", { type: "button", class: "btn line", onclick: () => { S.shown += 48; fn(); } }, "Show more")) : null);

  function paintHome() {
    const byId = new Map(S.data.items.map((x) => [x.id, x])), own = S.data.items.filter((x) => x.own);
    const pick = (ids) => ids.map((i) => byId.get(i)).filter(Boolean);
    const all = (label, patch) => h("button", { type: "button", class: "lb-link", onclick: () => go(patch) }, label);
    const tile = (c) => {
      const n = S.data.cats[c], inside = S.data.items.filter((x) => x.cat === c && x.type === "skill");
      return h("button", { type: "button", class: "lb-tile", onclick: () => go({ cat: c }) }, picture({ id: "tile-" + c, title: n.label, get: inside.slice(0, 3).map((x) => x.title) }, TILE[c]), h("span", { class: "lb-tile-b" }, h("b", null, n.label), h("small", null, n.about)), h("i", null, String(countIn(c, ""))));
    };
    OUT.replaceChildren(...[
      shelf("Start with a whole job", "A workflow runs several skills in order and stops where you need to decide.", grid(pick(S.data.start.slice(0, 6))), all("All workflows", { type: "workflow" })),
      ...S.data.groups.map((g) => shelf(g.label, "", h("div", { class: "lb-tiles" }, g.cats.map(tile)))),
      shelf("Hire an agent", "Each one knows its job and brings its own skills.", grid(pick(["tendai-ad-creative", "cody-video-editor", "ayaka-ad-design", "devon-video-ugc", "aurelio-product-photos", "annabel-landing-pages", "lindsey-meta-media-buyer", "philippa-brand", "morag-email-sms"])), all("All agents", { type: "agent" })),
      own.length ? shelf("From your own folder", "Read from this computer. These files are never uploaded.", grid(own.slice(0, 4)), h("a", { class: "lb-link", href: "#library-mine" }, "See them all")) : null].filter(Boolean));
  }
  function paintCards() {
    if (!OUT || !OUT.isConnected) return;
    if (MINE) { paintMine(); return; }
    if (!S.cat && !S.type && !S.q) { paintHome(); return; }
    const list = find(), n = S.cat ? S.data.cats[S.cat] : null;
    const head = h("header", { class: "lb-head" }, h("h2", null, n ? n.label : S.q ? `Results for "${S.q}"` : TYPE[S.type].many), h("p", null, n ? n.about : S.q ? "" : TYPE[S.type].say + "."));
    if (!list.length) {
      const box = h("div");
      K.emptyState(box, { art: "search", title: "Nothing matches that.", action: { label: "Clear", onClick: clear } });
      OUT.replaceChildren(head, box);
      return;
    }
    OUT.replaceChildren(...[head, grid(list.slice(0, S.shown)), moreButton(list.length, paintCards)].filter(Boolean));
  }
  function paint() { paintRail(); paintTypes(); paintCards(); }

  async function load(ctx) { S.data = await ctx.api("/api/desk/library", { fresh: true }); }
  async function render(el, ctx) {
    ROOT = el; CTX = ctx; MINE = false;
    if (!S.data) K.skeleton(el, ["row", "big", "row", "big"]);
    await load(ctx);
    if (ROOT !== el || MINE) return;
    let t = 0;
    SEARCH = h("input", { type: "search", class: "lb-search", placeholder: "Try podcast ad, product page or cohort", "aria-label": "Search the library", value: S.q, oninput: (e) => { clearTimeout(t); t = setTimeout(() => { S.q = e.target.value.trim(); S.shown = 48; paintCards(); }, 140); } });
    TYPES = h("div", { class: "lb-type-pick" });
    RAIL = h("nav", { class: "lb-rail", "aria-label": "Shelves" });
    OUT = h("div", { class: "lb-out" });
    el.replaceChildren(h("div", { class: "lb" }, h("div", { class: "lb-top" }, h("label", { class: "lb-sbox" }, h("span", { html: svg('<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>') }), SEARCH), TYPES), h("div", { class: "lb-main" }, RAIL, OUT), h("p", { class: "lb-made is-foot" }, S.data.example)));
    paint();
  }

  /* ------------------------------------------------------------------ My skills */
  function paintMine() {
    const D = S.data, ins = D.items.filter((x) => x.installed === "yes"), own = D.items.filter((x) => x.own);
    const path = h("input", { type: "text", class: "lb-path", placeholder: "Paste the folder's path", "aria-label": "Folder path" });
    const send = async (body, said) => {
      try { const d = await CTX.api("/api/desk/library/folder", { method: "POST", body }); await load(CTX); paintMine(); K.toast(`${said} Skills found: ${d.found}.`, "ok"); }
      catch (e) { K.toast(e.message, "bad"); }
    };
    const none = h("div");
    if (!ins.length) K.emptyState(none, { art: "list", title: "Nothing installed yet.", action: { label: "Open library", onClick: () => { location.hash = "#library"; } } });
    OUT.replaceChildren(...[
      shelf("Installed", ins.length ? "Claude on this computer can use these now." : "", ins.length ? grid(ins) : none),
      D.can_install ? shelf("Your own skill folders", "Add a folder of skills you bought or wrote. The files stay on this computer.", h("div", { class: "lb-folders" },
        D.folders.map((f) => h("div", { class: "lb-folder" }, h("span", { html: svg('<path d="M3.5 6.5h6l2 2.5h9v9.5h-17z"/>') }), h("span", { class: "lb-fp" }, f.path), f.found ? null : h("small", null, "not found"), h("button", { type: "button", class: "btn text sm", "aria-label": `Drop ${f.path}`, onclick: () => send({ path: f.path, on: false }, "Folder dropped.") }, "Drop"))),
        h("form", { class: "lb-add", onsubmit: (e) => { e.preventDefault(); if (path.value.trim()) send({ path: path.value.trim() }, "Folder added."); } }, path, h("button", { type: "submit", class: "btn primary" }, "Add folder"), D.folders.length ? h("button", { type: "button", class: "btn line", onclick: () => send({}, "Read again.") }, "Read again") : null))) : null,
      own.length ? shelf("From your folders", "", grid(own.slice(0, S.shown)), h("span", { class: "lb-n" }, String(own.length))) : null,
      moreButton(own.length, paintMine)].filter(Boolean));
  }
  async function renderMine(el, ctx) {
    ROOT = el; CTX = ctx; MINE = true; S.shown = 48;
    if (!S.data) K.skeleton(el, ["row", "big"]);
    await load(ctx);
    if (ROOT !== el || !MINE) return;
    OUT = h("div", { class: "lb-out" });
    el.replaceChildren(h("div", { class: "lb" }, OUT));
    paintMine();
  }

  const about = "Skills, prompts, agents and workflows for an online store. Install puts one in this computer's Claude folder. Nothing runs, sends or spends by itself.";
  window.SCREENS = window.SCREENS || [];
  window.SCREENS.push({ id: "library", label: "Skills library", about, render });
  window.SCREENS.push({ id: "library-mine", label: "My skills", about, render: renderMine });
})();
