"""The reference guide at /guide (PRD-buyer-desk.md 5.7): one page, rendered from core/console/guide.md.

    GET /guide          the whole guide as one HTML page (left contents, a search box, sections with stable anchors)

Every tooltip in the console can link here with "Learn more" (K.tip / K.help in ui/kit.js: a `more: "poas"` option, or
a tip text ending in [[poas]]), which opens /guide#poas in a new tab. Opened with a hash, the page scrolls to that
section and briefly highlights it. Each section heading has a copy-link button.

The Markdown is a small subset, converted here with no dependency: # to #### headings with an explicit {#anchor},
paragraphs, - and 1. lists, | tables |, **bold**, *italic*, `code` and [links](url). HTML comments are dropped.
{{confidence_rule}} is filled from CONFIDENCE_RULE in core/console/insights.py when that exists, so the guide says
what the code does. The look reuses the console's tokens (the top of ui/app.css) and its theme key (aib-theme).
"""

from __future__ import annotations

import html
import re
import threading
from pathlib import Path

from core.console.desk_routes import page

GUIDE = Path(__file__).with_name("guide.md")
APP_CSS = Path(__file__).with_name("ui") / "app.css"
FONTS = Path(__file__).resolve().parents[1] / "sim" / "static"

CONFIDENCE_FALLBACK = (
    "Each finding gets one label from a fixed rule on how much spend and how many purchases it rests on, and how big "
    "the gap is. **Strong**: plenty of spend and purchases on both sides, and a clear gap. **Likely**: enough data and "
    "a real gap, but not yet sure. **Early**: too little data or too small a gap. Early findings are hidden by default."
)

_HEAD = re.compile(r"^(#{1,4})\s+(.+?)\s*(?:\{#([a-z0-9][a-z0-9-]*)\})?\s*$")
_UL = re.compile(r"^\s*[-*]\s+(.*)$")
_OL = re.compile(r"^\s*\d+\.\s+(.*)$")
_SEP = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_IMG = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)\s*$")
_SAFE_IMG = re.compile(r"^(https?://|/static/)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_EM = re.compile(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])")
_SAFE_URL = re.compile(r"^(https?://|/|#|mailto:)")

_lock = threading.Lock()
_cache: dict = {}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


def inline(text: str) -> str:
    """One line of Markdown to HTML: escape first, then code, links, bold and italic."""
    codes: list[str] = []

    def keep(m):
        codes.append(f"<code>{m.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    s = _CODE.sub(keep, html.escape(text, quote=True))

    def link(m):
        label, url = m.group(1), m.group(2)
        if not _SAFE_URL.match(html.unescape(url)):
            return label
        ext = url.startswith("http")
        return f'<a href="{url}"' + (' target="_blank" rel="noopener"' if ext else "") + f">{label}</a>"

    s = _LINK.sub(link, s)
    s = _BOLD.sub(r"<strong>\1</strong>", s)
    s = _EM.sub(r"<em>\1</em>", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], s)


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _table(rows: list[str]) -> str:
    head, body = _cells(rows[0]), rows[1:]
    if body and _SEP.match(body[0]):
        body = body[1:]
    out = ['<div class="g-tw"><table class="g-t"><thead><tr>', *(f"<th>{inline(c)}</th>" for c in head), "</tr></thead><tbody>"]
    for r in body:
        out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in _cells(r)) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


_LINK_ICON = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/>'
              '<path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg>')


def render(md: str) -> dict:
    """guide.md -> {title, intro, body (sections), toc, anchors}. Raises ValueError on a repeated anchor."""
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    toc: list[dict] = []           # [{id, text, children:[{id, text}]}]
    anchors: list[str] = []
    title, intro = "Reference guide", []
    stack: list[int] = []          # open section levels
    para: list[str] = []
    lst: tuple[str, list[str]] | None = None
    table: list[str] = []
    seen_h1 = False
    in_body = False

    def emit(s: str):
        (out if in_body else intro).append(s)

    def flush():
        nonlocal para, lst, table
        if para:
            emit(f"<p>{inline(' '.join(para))}</p>")
            para = []
        if lst:
            tag, items = lst
            emit(f"<{tag}>" + "".join(f"<li>{inline(i)}</li>" for i in items) + f"</{tag}>")
            lst = None
        if table:
            emit(_table(table))
            table = []

    for raw in lines:
        line = raw.rstrip()
        m = _HEAD.match(line)
        if m:
            flush()
            level, text = len(m.group(1)), m.group(2).strip()
            aid = m.group(3) or slug(text)
            if aid in anchors:
                raise ValueError(f"guide.md: the anchor #{aid} is used twice")
            anchors.append(aid)
            if level == 1 and not seen_h1:
                seen_h1, title = True, text
                intro.append(f'<span id="{aid}" class="g-anchor"></span>')
                continue
            in_body = True
            while stack and stack[-1] >= level:
                stack.pop()
                out.append("</section>")
            stack.append(level)
            out.append(f'<section class="g-sec g-l{level}" id="{aid}">'
                       f'<h{level} class="g-h">{inline(text)}'
                       f'<a class="g-link" href="#{aid}" aria-label="Copy a link to {html.escape(text)}" title="Copy link">{_LINK_ICON}</a>'
                       f"</h{level}>")
            plain = html.unescape(re.sub(r"<[^>]+>", "", inline(text)))
            if level == 2:
                toc.append({"id": aid, "text": plain, "children": []})
            elif level == 3 and toc:
                toc[-1]["children"].append({"id": aid, "text": plain})
            continue
        if not line.strip():
            flush()
            continue
        mi = _IMG.match(line.strip())
        if mi:
            flush()
            alt, src = html.escape(mi.group(1), quote=True), html.escape(mi.group(2), quote=True)
            if _SAFE_IMG.match(mi.group(2)):
                emit(f'<figure class="g-fig"><img class="g-img" src="{src}" alt="{alt}" loading="lazy"><figcaption>{alt}</figcaption></figure>')
            continue
        if line.lstrip().startswith("|"):
            if para or lst:
                flush()
            table.append(line)
            continue
        if table:
            flush()
        mu, mo = _UL.match(line), _OL.match(line)
        if mu or mo:
            tag = "ul" if mu else "ol"
            if para or (lst and lst[0] != tag):
                flush()
            if not lst:
                lst = (tag, [])
            lst[1].append((mu or mo).group(1))
            continue
        if lst and raw[:1] in (" ", "\t"):      # a wrapped list item
            lst[1][-1] += " " + line.strip()
            continue
        if lst:
            flush()
        para.append(line.strip())
    flush()
    out.extend("</section>" for _ in stack)
    return {"title": title, "intro": "".join(intro), "body": "".join(out), "toc": toc, "anchors": anchors}


def confidence_rule() -> str:
    """The confidence rule as the insights engine states it (CONFIDENCE_RULE), else the PRD's wording."""
    try:
        from core.console import insights
        rule = getattr(insights, "CONFIDENCE_RULE", None)
    except Exception:
        rule = None
    if not rule:
        return CONFIDENCE_FALLBACK
    if isinstance(rule, str):
        return re.sub(r"(Strong|Likely|Early):", r"****:", " ".join(rule.split()))
    if isinstance(rule, dict):
        parts = []
        for k, v in rule.items():
            if isinstance(v, dict):
                v = ", ".join(f"{a} {b}" for a, b in v.items())
            elif isinstance(v, (list, tuple)):
                v = "; ".join(map(str, v))
            parts.append(f"**{str(k).capitalize()}**: {' '.join(str(v).split())}.".replace("..", "."))
        return " ".join(parts)
    if isinstance(rule, (list, tuple)):
        return " ".join(" ".join(str(x).split()) for x in rule)
    return " ".join(str(rule).split())


def source() -> str:
    return GUIDE.read_text(encoding="utf-8").replace("{{confidence_rule}}", confidence_rule())


def anchors() -> list[str]:
    return render(source())["anchors"]


def _tokens() -> str:
    """The console's colour and type tokens: ui/app.css up to its base rules (so the guide needs no extra request)."""
    try:
        css = APP_CSS.read_text(encoding="utf-8")
    except OSError:
        return ""
    i = css.find("------ base */")
    if i < 0:
        return ""
    return css[: css.rfind("/*", 0, i)]


def _font_face() -> str:
    try:
        f = next(iter(sorted(FONTS.glob("[Ii]nter*.woff2"))), None)
    except OSError:
        f = None
    if not f:
        return ""
    return f'@font-face {{ font-family:"Inter"; src:url("/static/{f.name}") format("woff2"); font-weight:100 900; font-display:swap; }}\n'


CSS = """
*, *::before, *::after { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; scroll-padding-top:16px; }
body { margin:0; background:var(--bg); color:var(--text); font:400 14px/1.6 var(--sans); font-feature-settings:var(--feat);
  -webkit-font-smoothing:antialiased; }
a { color:inherit; }
:focus-visible { outline:2px solid var(--focus); outline-offset:2px; border-radius:4px; }
.g-wrap { display:grid; grid-template-columns:260px minmax(0,1fr); max-width:1180px; margin:0 auto; min-height:100vh; }
.g-side { position:sticky; top:0; align-self:start; height:100vh; display:flex; flex-direction:column; gap:12px; padding:20px 16px;
  border-right:1px solid var(--line); background:var(--bg); }
.g-back { display:inline-flex; align-items:center; gap:6px; color:var(--muted); font:500 12px var(--sans); text-decoration:none; }
.g-back:hover { color:var(--text); }
.g-search { width:100%; height:32px; padding:0 10px; border:1px solid var(--line-2); border-radius:var(--r-md); background:var(--panel);
  color:var(--text); font:400 13px var(--sans); }
.g-search::placeholder { color:var(--faint); }
.g-toc { overflow:auto; min-height:0; margin:0 -6px; padding:0 6px 24px; }
.g-toc summary { cursor:pointer; color:var(--muted); font:500 12px var(--sans); padding:2px 0 6px; list-style:none; }
.g-toc summary::-webkit-details-marker { display:none; }
.g-toc ul { list-style:none; margin:0; padding:0; }
.g-toc > details > ul > li { margin-top:10px; }
.g-toc a { display:block; padding:3px 8px; border-radius:var(--r-sm); text-decoration:none; color:var(--text-2); font:400 13px/1.35 var(--sans); }
.g-toc > details > ul > li > a { color:var(--text); font-weight:500; }
.g-toc li li a { padding-left:16px; color:var(--muted); font-size:12.5px; }
.g-toc a:hover { background:var(--raise); color:var(--text); }
.g-toc a.on { background:var(--raise); color:var(--text); box-shadow:inset 2px 0 0 var(--violet); }
.g-main { min-width:0; padding:32px clamp(16px,4vw,56px) 120px; max-width:820px; }
.g-main h1 { margin:0 0 6px; font:600 24px/1.2 var(--sans); letter-spacing:-0.01em; }
.g-intro p { margin:0 0 8px; color:var(--text-2); }
.g-none { display:none; margin:24px 0; color:var(--muted); }
.g-sec { scroll-margin-top:16px; border-radius:var(--r-lg); transition:background-color 900ms var(--ease), box-shadow 900ms var(--ease); }
.g-l2 { margin-top:40px; padding-top:20px; border-top:1px solid var(--line); }
.g-l3, .g-l4 { margin-top:22px; padding:2px 12px 4px; margin-left:-12px; margin-right:-12px; }
.g-h { display:flex; align-items:center; gap:6px; margin:0 0 6px; letter-spacing:-0.01em; }
h2.g-h { font:600 18px/1.3 var(--sans); }
h3.g-h { font:600 15px/1.35 var(--sans); }
h4.g-h { font:600 14px/1.35 var(--sans); }
.g-link { display:inline-grid; place-items:center; width:22px; height:22px; border-radius:var(--r-sm); color:var(--faint); opacity:0; }
.g-link svg { width:14px; height:14px; fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; }
.g-h:hover .g-link, .g-link:focus-visible { opacity:1; }
.g-link:hover { color:var(--text); background:var(--raise); }
@media (hover:none) { .g-link { opacity:.6; } }
.g-sec p { margin:0 0 8px; color:var(--text-2); }
.g-sec p:first-of-type { color:var(--text); }
.g-sec strong { color:var(--text); font-weight:600; }
.g-sec ul, .g-sec ol { margin:0 0 8px; padding-left:20px; color:var(--text-2); }
.g-sec li { margin:2px 0; }
.g-sec a, .g-intro a { color:var(--violet); text-decoration:none; }
.g-sec a:hover { text-decoration:underline; }
.g-sec a.g-link { color:var(--faint); }
code { padding:1px 5px; border-radius:var(--r-xs); background:var(--raise); font:500 12.5px var(--sans); color:var(--text); }
.g-tw { overflow-x:auto; margin:0 0 10px; }
.g-t { border-collapse:collapse; font:400 13px var(--sans); }
.g-t th { text-align:left; font:500 12px var(--sans); color:var(--muted); padding:6px 12px 6px 0; border-bottom:1px solid var(--line); }
.g-t td { padding:6px 12px 6px 0; border-bottom:1px solid var(--line); color:var(--text-2); }
.g-sec.g-flash { background:color-mix(in oklab, var(--violet) 14%, transparent); box-shadow:0 0 0 4px color-mix(in oklab, var(--violet) 14%, transparent); transition:none; }
.g-hide { display:none !important; }
mark { background:color-mix(in oklab, var(--violet) 22%, transparent); color:inherit; border-radius:2px; }
.g-toast { position:fixed; left:50%; bottom:24px; transform:translateX(-50%); padding:8px 12px; border-radius:var(--r-lg); background:var(--panel);
  color:var(--text); font:500 13px var(--sans); box-shadow:var(--sh-float); }
.g-fig { margin:12px 0 16px; border:1px solid var(--line); border-radius:var(--r-lg); overflow:hidden; background:var(--panel); }
.g-img { width:100%; height:auto; display:block; cursor:zoom-in; }
.g-fig figcaption { padding:6px 10px; font-size:12px; color:var(--muted); border-top:1px solid var(--line); }
.g-calc { margin:16px 0 22px; padding:14px; border:1px solid var(--line); border-radius:var(--r-lg); background:var(--panel); }
.g-calc h3 { margin:0 0 6px; font:600 14px var(--sans); }
.g-calc-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(130px,1fr)); gap:8px; margin-top:8px; }
.g-calc label { display:flex; flex-direction:column; gap:3px; font-size:12px; color:var(--muted); }
.g-calc input { height:30px; padding:0 8px; border:1px solid var(--line-2); border-radius:var(--r-sm); background:var(--bg); color:var(--text); font:500 13px var(--sans); }
.g-calc-res { display:flex; flex-wrap:wrap; gap:12px; margin-top:10px; padding-top:8px; border-top:1px solid var(--line); font-size:13px; }
.g-calc-res b { color:var(--text); }
.g-zoom { position:fixed; inset:0; background:rgba(0,0,0,.78); display:flex; align-items:center; justify-content:center; padding:24px; z-index:999; cursor:zoom-out; }
.g-zoom img { max-width:96vw; max-height:92vh; border-radius:8px; box-shadow:0 16px 48px rgba(0,0,0,.5); }
@media (max-width:820px) {
  .g-wrap { display:block; }
  .g-side { position:static; height:auto; border-right:0; border-bottom:1px solid var(--line); padding:14px 16px; }
  .g-toc { max-height:50vh; }
  .g-main { padding:20px 16px 96px; }
}
@media (prefers-reduced-motion: reduce) { .g-sec { transition:none; } }
"""

JS = r"""
(function () {
  "use strict";
  var $ = function (s, el) { return (el || document).querySelector(s); };
  var $$ = function (s, el) { return Array.prototype.slice.call((el || document).querySelectorAll(s)); };
  var main = $(".g-main"), q = $("#g-q"), none = $(".g-none"), toc = $(".g-toc");
  var secs = $$(".g-sec", main);
  var text = new Map(secs.map(function (s) {
    var own = Array.prototype.filter.call(s.children, function (c) { return !c.classList.contains("g-sec"); });
    return [s, own.map(function (c) { return c.textContent; }).join(" ").toLowerCase()];
  }));
  // theme: the console's saved choice, and follow it when the console tab changes it
  addEventListener("storage", function (e) {
    if (e.key !== "aib-theme") return;
    var t = e.newValue;
    if (t !== "light" && t !== "dark") t = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", t);
  });
  // search: show the sections whose own words hold every typed word, and the groups around them
  function filter() {
    var words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    var shown = 0;
    secs.slice().reverse().forEach(function (s) {
      var hit = !words.length || words.every(function (w) { return text.get(s).indexOf(w) >= 0; });
      var kid = $$(":scope > .g-sec", s).some(function (k) { return !k.classList.contains("g-hide"); });
      var on = hit || kid;
      s.classList.toggle("g-hide", !on);
      if (hit && words.length) shown++;
      var a = toc.querySelector('a[href="#' + s.id + '"]');
      if (a) a.parentElement.classList.toggle("g-hide", !on);
    });
    none.style.display = words.length && !shown ? "block" : "none";
    $(".g-intro").classList.toggle("g-hide", !!words.length);
  }
  q.addEventListener("input", function () { filter(); main.getBoundingClientRect().top < 0 && scrollTo(0, 0); });
  q.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { q.value = ""; filter(); }
    if (e.key === "Enter") { var first = secs.filter(function (s) { return !s.classList.contains("g-hide") && s.classList.contains("g-l3"); })[0] || secs.filter(function (s) { return !s.classList.contains("g-hide"); })[0]; if (first) go(first.id, true); }
  });
  addEventListener("keydown", function (e) {
    if (e.key === "/" && document.activeElement !== q && !/^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName)) { e.preventDefault(); q.focus(); }
  });
  // open at an anchor: scroll to it and light it up for a moment
  var flashT = 0;
  function go(id, push) {
    var el = id && document.getElementById(id);
    if (!el) return;
    if (el.classList.contains("g-hide")) { q.value = ""; filter(); }
    if (push && location.hash !== "#" + id) history.pushState(null, "", "#" + id);
    var sec = el.classList.contains("g-sec") ? el : null;
    el.scrollIntoView({ block: "start" });
    $$(".g-flash").forEach(function (x) { x.classList.remove("g-flash"); });
    if (sec) { void sec.offsetWidth; sec.classList.add("g-flash"); clearTimeout(flashT); flashT = setTimeout(function () { sec.classList.remove("g-flash"); }, 1400); }
    mark(id);
  }
  function hash() { try { return decodeURIComponent(location.hash.slice(1)); } catch (e) { return location.hash.slice(1); } }
  addEventListener("hashchange", function () { go(hash()); });
  // copy link
  var toastT = 0;
  function toast(msg) {
    var t = $(".g-toast") || document.body.appendChild(Object.assign(document.createElement("div"), { className: "g-toast" }));
    t.setAttribute("role", "status"); t.textContent = msg; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(function () { t.hidden = true; }, 1800);
  }
  main.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest(".g-link");
    if (!a) return;
    e.preventDefault();
    var id = a.getAttribute("href").slice(1), url = location.origin + location.pathname + "#" + id;
    history.replaceState(null, "", "#" + id);
    go(id);
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(function () { toast("Link copied"); }, function () { toast("Copy the link from the address bar"); });
    else toast("Copy the link from the address bar");
  });
  // contents: mark the section in view
  function mark(id) {
    $$(".g-toc a.on").forEach(function (a) { a.classList.remove("on"); });
    var a = id && toc.querySelector('a[href="#' + id + '"]');
    if (!a) return;
    a.classList.add("on");
    if (!a.offsetParent) return;   // contents closed (narrow screens): never move the page, only the contents list
    var r = a.getBoundingClientRect(), t = toc.getBoundingClientRect();
    if (r.top < t.top || r.bottom > t.bottom) toc.scrollTop += r.top - t.top - t.height / 2;
  }
  if ("IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (en) { if (en.isIntersecting) mark(en.target.parentElement.id); });
    }, { rootMargin: "0px 0px -75% 0px" });
    $$(".g-sec > .g-h", main).forEach(function (hd) { io.observe(hd); });
  }
  // click-to-zoom screenshots + live ROAS/POAS calculator
  main.addEventListener("click", function (e) {
    var img = e.target && e.target.classList && e.target.classList.contains("g-img") ? e.target : null;
    if (!img) return;
    var ov = document.createElement("div");
    ov.className = "g-zoom";
    var big = document.createElement("img");
    big.src = img.src; big.alt = img.alt || "";
    ov.appendChild(big);
    ov.addEventListener("click", function () { ov.remove(); });
    document.body.appendChild(ov);
  });
  var cAov = $("#gc-aov"), cCost = $("#gc-cost"), cSp = $("#gc-spend"), cOrd = $("#gc-ord"), cOut = $("#gc-out");
  function runCalc() {
    if (!cOut) return;
    var aov = Math.max(1, Number(cAov.value) || 0), cost = Math.min(99, Math.max(1, Number(cCost.value) || 0));
    var sp = Math.max(1, Number(cSp.value) || 0), ord = Math.max(0, Number(cOrd.value) || 0);
    var m = (100 - cost) / 100, rev = aov * ord, gp = rev * m, roas = rev / sp, poas = gp / sp, be = 1 / m, pa = gp - sp;
    cOut.textContent = "";
    [["Break-even ROAS", be.toFixed(2) + "x"], ["ROAS", roas.toFixed(2) + "x"], ["POAS", poas.toFixed(2) + "x"], ["Profit after ads", Math.round(pa).toLocaleString()]].forEach(function (pair) {
      var spn = document.createElement("span");
      spn.appendChild(document.createTextNode(pair[0] + ": "));
      var b = document.createElement("b"); b.textContent = pair[1]; spn.appendChild(b); cOut.appendChild(spn);
    });
  }
  [cAov, cCost, cSp, cOrd].forEach(function (inp) { if (inp) inp.addEventListener("input", runCalc); });
  runCalc();
  // narrow screens: contents start closed
  if (matchMedia("(max-width:820px)").matches) { var d = $("details", toc); if (d) d.open = false; }
  if (location.hash) {   // a reload keeps the anchor, not the old scroll position
    try { history.scrollRestoration = "manual"; } catch (e) {}
    requestAnimationFrame(function () { go(hash()); });
  }
})();
"""


def _toc(toc: list[dict]) -> str:
    out = ['<details open><summary>Contents</summary><ul>']
    for g in toc:
        out.append(f'<li><a href="#{g["id"]}">{html.escape(g["text"])}</a>')
        if g["children"]:
            out.append("<ul>" + "".join(f'<li><a href="#{c["id"]}">{html.escape(c["text"])}</a></li>' for c in g["children"]) + "</ul>")
        out.append("</li>")
    out.append("</ul></details>")
    return "".join(out)


def html_page() -> str:
    """The whole page. Cached until guide.md changes (the confidence rule is read again then too)."""
    ins = GUIDE.with_name("insights.py")
    key = tuple(f.stat().st_mtime_ns if f.exists() else 0 for f in (GUIDE, APP_CSS, ins))
    with _lock:
        if _cache.get("key") == key:
            return _cache["html"]
    g = render(source())
    tokens = _tokens()
    head_css = _font_face() + (tokens if tokens else "")
    link = "" if tokens else '<link rel="stylesheet" href="/app.css">'
    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{html.escape(g["title"])} · Console</title>
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
<script>
  (function () {{
    var t = null;
    try {{ t = localStorage.getItem("aib-theme"); }} catch (e) {{}}
    if (t !== "light" && t !== "dark") t = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", t);
  }})();
</script>
{link}
<style>
{head_css}
{CSS}
</style>
</head>
<body>
<div class="g-wrap">
  <aside class="g-side" aria-label="Guide contents">
    <a class="g-back" href="/">Back to the console</a>
    <a class="g-back" href="/#guide">Open Interactive Guide Hub</a>
    <input id="g-q" class="g-search" type="search" placeholder="Search the guide" aria-label="Search the guide" autocomplete="off">
    <nav class="g-toc">{_toc(g["toc"])}</nav>
  </aside>
  <main class="g-main">
    <h1>{inline(g["title"])}</h1>
    <div class="g-intro">{g["intro"]}</div>
    <section class="g-calc" aria-label="Interactive ROAS and POAS calculator">
      <h3>Interactive ROAS, POAS &amp; Break-Even Calculator</h3>
      <div class="g-calc-grid">
        <label>Avg Order Value<input id="gc-aov" type="number" value="1800" min="1"></label>
        <label>Product + Ship + Fees %<input id="gc-cost" type="number" value="45" min="1" max="99"></label>
        <label>Ad Spend<input id="gc-spend" type="number" value="10000" min="1"></label>
        <label>Orders<input id="gc-ord" type="number" value="18" min="0"></label>
      </div>
      <div class="g-calc-res" id="gc-out"></div>
    </section>
    <p class="g-none">Nothing in the guide matches. Try a shorter word.</p>
    {g["body"]}
  </main>
</div>
<script>{JS}</script>
</body>
</html>
"""
    with _lock:
        _cache.update(key=key, html=doc)
    return doc


@page("/guide")
def guide_page(root: Path) -> str:
    return html_page()
