/* The console tour: a first-run walkthrough, like the first level of a game. It opens each screen in turn, lights up one
   part of it and explains it in a short tip. The steps live in tour_steps.js (window.TOUR_STEPS); this file only runs them.

   How it behaves
     - Starts by itself the first time someone opens the console (not on the setup or onboarding screens), and again
       whenever the address has ?tour=1. After it is finished or skipped it stays quiet; the Tour button at the bottom
       left replays it.
     - Finds each step's spot by its visible heading, not by CSS class names, so restyling a screen does not break it.
       If the heading is not there, the tip shows in the middle and the tour carries on.
     - While it is open, clicks on the page are blocked, so nothing can be approved or changed by accident.
     - Keys: right arrow next, left arrow back, Esc closes.
   Nothing here calls the API or changes data. The only thing it saves is "aib-tour-done" in this browser.
   Also callable: window.ConsoleTour.start(), window.ConsoleTour.stop(). */
(function () {
  var KEY = "aib-tour-done";
  var idx = 0;
  var isOpen = false;
  var token = 0;
  var frame = 0;
  var target = null;
  var root = null;
  var spot = null;
  var card = null;
  var launcher = null;
  var lastFocus = null;

  function steps() { return Array.isArray(window.TOUR_STEPS) ? window.TOUR_STEPS : []; }
  function reduced() { return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); }
  function seen() { try { return localStorage.getItem(KEY) === "1"; } catch (e) { return false; } }
  function markSeen() { try { localStorage.setItem(KEY, "1"); } catch (e) { /* private window: the tour may show again */ } }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function currentScreen() {
    var p = document.querySelector("#view .page");
    return p ? p.getAttribute("data-screen") : null;
  }

  function wait(test, ms) {
    return new Promise(function (resolve) {
      var t0 = Date.now();
      (function poll() {
        var v = test();
        if (v || Date.now() - t0 > ms) { resolve(v || null); return; }
        setTimeout(poll, 120);
      })();
    });
  }

  /* the card or section around a visible label: climb until the box is big enough to be worth lighting up */
  function around(e) {
    var c = e;
    for (var k = 0; k < 8 && c && c !== document.body; k++) {
      var r = c.getBoundingClientRect();
      if (r.height >= 80 && r.width >= 240) return c;
      c = c.parentElement;
    }
    return e;
  }

  /* "Where * of sales goes" matches "Where $100 of sales goes" and "Where ₹100 of sales goes": * stands for any text */
  function matcher(label) {
    var parts = String(label).split("*").map(function (p) { return p.replace(/[.+?^${}()|[\]\\]/g, "\\$&"); });
    var re = new RegExp("^" + parts.join(".*") + "$");
    return function (s) { return re.test(s); };
  }

  /* find can be one label or a list to try in order (a screen can hide a column when a brand has no data for it) */
  function findLabel(find) {
    var labels = Array.isArray(find) ? find : [find];
    var scope = document.getElementById("view") || document.body;
    for (var k = 0; k < labels.length; k++) {
      var test = matcher(labels[k]);
      var walker = document.createTreeWalker(scope, NodeFilter.SHOW_TEXT);
      var n;
      while ((n = walker.nextNode())) {
        if (!test(n.textContent.trim())) continue;
        var e = n.parentElement;
        if (e && e.getClientRects().length) return around(e);
      }
    }
    return null;
  }

  function build() {
    root = el("div", "tour-root");
    root.setAttribute("aria-hidden", "false");
    spot = el("div", "tour-spot");
    spot.hidden = true;
    card = el("div", "tour-card");
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-modal", "true");
    card.setAttribute("aria-labelledby", "tour-title");
    card.setAttribute("aria-describedby", "tour-text");
    root.appendChild(spot);
    root.appendChild(card);
    document.body.appendChild(root);
  }

  function render() {
    var list = steps();
    var s = list[idx];
    var last = idx === list.length - 1;
    card.replaceChildren();

    var close = el("button", "tour-x", "×");
    close.type = "button";
    close.setAttribute("aria-label", "Close the tour");
    close.addEventListener("click", function () { stop(true); });

    var title = el("h2", "tour-title", s.title || "");
    title.id = "tour-title";
    var text = el("p", "tour-text", s.text || "");
    text.id = "tour-text";

    var bar = el("div", "tour-bar");
    var fill = el("span");
    fill.style.width = Math.round(((idx + 1) / list.length) * 100) + "%";
    bar.appendChild(fill);

    var foot = el("div", "tour-foot");
    var count = el("span", "tour-count", "Step " + (idx + 1) + " of " + list.length);
    var btns = el("div", "tour-btns");
    if (idx > 0) {
      var back = el("button", "tour-btn", "Back");
      back.type = "button";
      back.addEventListener("click", function () { go(idx - 1); });
      btns.appendChild(back);
    } else {
      var skip = el("button", "tour-btn", "Skip tour");
      skip.type = "button";
      skip.addEventListener("click", function () { stop(true); });
      btns.appendChild(skip);
    }
    var next = el("button", "tour-btn tour-btn--go", last ? "Finish" : "Next");
    next.type = "button";
    next.addEventListener("click", function () { if (last) stop(true); else go(idx + 1); });
    btns.appendChild(next);
    foot.appendChild(count);
    foot.appendChild(btns);

    card.appendChild(close);
    card.appendChild(title);
    card.appendChild(text);
    card.appendChild(bar);
    card.appendChild(foot);
    next.focus({ preventScroll: true });
  }

  function place() {
    frame = 0;
    if (!isOpen) return;
    var vw = window.innerWidth;
    var vh = window.innerHeight;
    var narrow = vw < 640;
    root.classList.toggle("is-dock", narrow);

    if (!target || !target.isConnected) {
      spot.hidden = true;
      root.classList.add("is-center");
      card.style.left = "";
      card.style.top = "";
      return;
    }
    root.classList.remove("is-center");
    var pad = 8;
    var r = target.getBoundingClientRect();
    var x = Math.max(4, r.left - pad);
    var y = Math.max(4, r.top - pad);
    var w = Math.min(vw - x - 4, r.width + pad * 2);
    var h = Math.min(vh - y - 4, r.height + pad * 2);
    spot.hidden = false;
    spot.style.left = x + "px";
    spot.style.top = y + "px";
    spot.style.width = w + "px";
    spot.style.height = h + "px";

    if (narrow) { card.style.left = ""; card.style.top = ""; return; }
    var cw = card.offsetWidth;
    var ch = card.offsetHeight;
    var gap = 14;
    var cy;
    var cx = Math.min(vw - cw - 12, Math.max(12, x));
    if (y + h + gap + ch <= vh - 8) cy = y + h + gap;            // below the box
    else if (y - gap - ch >= 8) cy = y - gap - ch;                // above it
    else { cy = vh - ch - 16; cx = vw - cw - 16; }                // a box taller than the screen: bottom right corner
    card.style.left = cx + "px";
    card.style.top = cy + "px";
  }

  function schedule() { if (!frame) frame = requestAnimationFrame(place); }

  function go(n) {
    var list = steps();
    if (!list.length) return;
    idx = Math.max(0, Math.min(n, list.length - 1));
    var s = list[idx];
    var mine = ++token;
    target = null;
    render();
    place();

    var ready = Promise.resolve();
    if (s.screen && currentScreen() !== s.screen) {
      location.hash = "#" + s.screen;
      ready = wait(function () { return currentScreen() === s.screen; }, 6000);
    }
    ready
      .then(function () { return s.find ? wait(function () { return findLabel(s.find); }, 2500) : null; })
      .then(function (found) {
        if (mine !== token || !isOpen) return;
        target = found;
        if (found) found.scrollIntoView({ block: "center", behavior: reduced() ? "auto" : "smooth" });
        setTimeout(function () { if (mine === token) place(); }, found && !reduced() ? 380 : 0);
      });
  }

  function onKey(e) {
    if (!isOpen) return;
    var list = steps();
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); stop(true); }
    else if (e.key === "ArrowRight") { e.preventDefault(); e.stopPropagation(); if (idx < list.length - 1) go(idx + 1); else stop(true); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); e.stopPropagation(); if (idx > 0) go(idx - 1); }
    else if (e.key === "Tab") {                                    // keep focus inside the tip
      var f = card.querySelectorAll("button");
      if (!f.length) return;
      var first = f[0];
      var lastBtn = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); lastBtn.focus(); }
      else if (!e.shiftKey && document.activeElement === lastBtn) { e.preventDefault(); first.focus(); }
    }
  }

  function start(at) {
    if (isOpen || !steps().length) return;
    isOpen = true;
    lastFocus = document.activeElement;
    build();
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("resize", schedule);
    window.addEventListener("scroll", schedule, true);
    go(typeof at === "number" ? at : 0);
  }

  function stop(done) {
    if (!isOpen) return;
    isOpen = false;
    token++;
    if (done) { markSeen(); hideLauncher(); }
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", schedule);
    window.removeEventListener("scroll", schedule, true);
    if (root) root.remove();
    root = spot = card = target = null;
    var back = launcher || lastFocus;
    if (back && back.focus) back.focus({ preventScroll: true });
  }

  function addLauncher() {
    if (launcher) return;
    launcher = el("button", "tour-launch");
    launcher.type = "button";
    launcher.setAttribute("aria-label", "Take the console tour");
    launcher.appendChild(el("span", "tour-launch-dot"));
    launcher.appendChild(el("span", null, "Tour"));
    // the small x hides the button for good (the tour stays one search away: Ctrl K, "tour")
    var x = el("span", "tour-launch-x", "\u2715");
    x.setAttribute("role", "button");
    x.setAttribute("aria-label", "Hide the tour button");
    x.title = "Hide the tour button";
    launcher.appendChild(x);
    launcher.addEventListener("click", function (e) {
      if (e.target === x) { e.stopPropagation(); markSeen(); hideLauncher(); return; }
      start(0);
    });
    document.body.appendChild(launcher);
  }
  function hideLauncher() { if (launcher) { launcher.remove(); launcher = null; } }

  function init() {
    var forced = /[?&]tour=1\b/.test(location.search);
    if (!forced && seen()) return;   // taken or hidden once: no button any more
    addLauncher();
    wait(currentScreen, 8000).then(function (scr) {
      if (!scr) return;
      if (!forced && (scr === "onboarding" || scr === "setup")) return;   // let a new brand finish setup first
      if (!forced && scr === "town") return;   // D2C Town opens on its town: the morning round is the intro (Tour button still works)
      start(0);
    });
  }

  window.ConsoleTour = { start: start, stop: function () { stop(false); } };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
