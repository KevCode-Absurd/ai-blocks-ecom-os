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
    out = [
        '@font-face { font-family:"Space Grotesk"; src:url("/static/space-grotesk.woff2") format("woff2"); font-weight:300 700; font-display:swap; }',
        '@font-face { font-family:"Plus Jakarta Sans"; src:url("/town/fonts/plus-jakarta-sans.woff2") format("woff2"); font-weight:200 800; font-display:swap; }',
    ]
    try:
        f = next(iter(sorted(FONTS.glob("[Ii]nter*.woff2"))), None)
        if f:
            out.append(f'@font-face {{ font-family:"Inter"; src:url("/static/{f.name}") format("woff2"); font-weight:100 900; font-display:swap; }}')
    except OSError:
        pass
    return "\n".join(out) + "\n"


CSS = """
:root {
  --bg:#f6f7fb; --panel:#ffffff; --panel-2:#f1f3f9; --raise:#e8ecf6;
  --line:rgba(24,35,58,.10); --line-2:rgba(24,35,58,.18);
  --text:#121826; --text-2:#374155; --muted:#5c687e; --faint:#8591a6;
  --violet:#6a3df0; --violet-soft:rgba(106,61,240,.10); --focus:#6a3df0;
  --up:#158f52; --down:#d63c30;
  --sans:"Plus Jakarta Sans","Inter","Segoe UI",system-ui,sans-serif;
  --disp:"Space Grotesk","Plus Jakarta Sans","Inter",system-ui,sans-serif;
  --mono:"Space Grotesk",ui-monospace,SFMono-Regular,Consolas,monospace;
  --r-xs:5px; --r-sm:7px; --r-md:10px; --r-lg:14px;
  --sh-card:0 1px 2px rgba(15,23,42,.04), 0 4px 14px -6px rgba(15,23,42,.06);
  --sh-float:0 10px 28px -8px rgba(15,23,42,.22);
  --ease:cubic-bezier(.22,1,.36,1);
}
:root[data-theme="dark"] {
  color-scheme:dark;
  --bg:#0b1222; --panel:#111a30; --panel-2:#16213b; --raise:#1d2b4c;
  --line:rgba(195,207,245,.10); --line-2:rgba(195,207,245,.20);
  --text:#eef2ff; --text-2:#c8d2ec; --muted:#9aa8c7; --faint:#6e7d9f;
  --violet:#8d6bff; --violet-soft:rgba(141,107,255,.15); --focus:#8d6bff;
  --up:#4fd08b; --down:#ff7468;
  --sh-card:0 1px 2px rgba(0,0,0,.28), 0 6px 18px -8px rgba(0,0,0,.45);
  --sh-float:0 12px 32px -6px rgba(0,0,0,.65);
}
*, *::before, *::after { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; scroll-padding-top:24px; scroll-behavior:smooth; }
body { margin:0; background:var(--bg); color:var(--text); font:400 14.5px/1.65 var(--sans);
  -webkit-font-smoothing:antialiased; transition:background .25s ease, color .25s ease; }
a { color:inherit; }
:focus-visible { outline:2px solid var(--focus); outline-offset:2px; border-radius:6px; }

/* Slim custom scrollbars */
* { scrollbar-width:thin; scrollbar-color:var(--line-2) transparent; }
::-webkit-scrollbar { width:7px; height:7px; }
::-webkit-scrollbar-track { background:transparent; }
::-webkit-scrollbar-thumb { background:var(--line-2); border-radius:999px; }
::-webkit-scrollbar-thumb:hover { background:var(--faint); }

/* Top reading progress hairline */
.g-prog { position:fixed; top:0; left:0; right:0; height:2px; z-index:40; pointer-events:none; background:transparent; }
.g-prog > i { display:block; height:100%; width:0; background:linear-gradient(90deg, var(--violet), #5ea2ff); transition:width 80ms linear; }

/* Shell layout */
.g-wrap { display:grid; grid-template-columns:284px minmax(0,1fr); max-width:1280px; margin:0 auto; min-height:100vh; }

/* Sidebar */
.g-side { position:sticky; top:0; align-self:start; height:100vh; display:flex; flex-direction:column; gap:12px;
  padding:18px 16px 16px; border-right:1px solid var(--line);
  background:color-mix(in srgb, var(--panel) 72%, var(--bg)); backdrop-filter:blur(10px); }
.g-brand-row { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:2px 2px 4px; }
.g-brand { display:inline-flex; align-items:center; gap:9px; text-decoration:none; min-width:0; }
.g-logo { width:26px; height:26px; border-radius:8px; display:grid; place-items:center; flex:none;
  background:linear-gradient(135deg, var(--violet), #5532d0); color:#fff; font:700 12px/1 var(--disp);
  box-shadow:0 2px 8px color-mix(in srgb, var(--violet) 38%, transparent); }
.g-brand-t { display:flex; flex-direction:column; min-width:0; }
.g-brand-t b { font:700 13.5px/1.15 var(--disp); color:var(--text); letter-spacing:-.01em; }
.g-brand-t span { font:500 11px/1.2 var(--sans); color:var(--muted); }
.g-theme-btn { width:30px; height:30px; border-radius:8px; border:1px solid var(--line-2); background:var(--panel);
  color:var(--text-2); display:grid; place-items:center; cursor:pointer; flex:none;
  transition:border-color .15s, background .15s, color .15s; }
.g-theme-btn:hover { background:var(--raise); color:var(--text); border-color:color-mix(in srgb, var(--violet) 45%, var(--line-2)); }
.g-theme-btn svg { width:15px; height:15px; fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round; }

.g-nav-btns { display:grid; grid-template-columns:1fr 1fr; gap:7px; }
.g-back { display:inline-flex; align-items:center; justify-content:center; gap:6px; height:32px; padding:0 10px;
  border-radius:var(--r-sm); border:1px solid var(--line-2); background:var(--panel); color:var(--text-2);
  font:500 12px/1 var(--sans); text-decoration:none; white-space:nowrap;
  transition:background .15s, border-color .15s, color .15s; }
.g-back:hover { background:var(--raise); color:var(--text); border-color:color-mix(in srgb, var(--violet) 40%, var(--line-2)); }
.g-back svg { width:13px; height:13px; fill:none; stroke:currentColor; stroke-width:1.9; stroke-linecap:round; stroke-linejoin:round; flex:none; }

.g-search-wrap { position:relative; display:flex; align-items:center; }
.g-search-ic { position:absolute; left:10px; width:14px; height:14px; color:var(--faint); pointer-events:none;
  fill:none; stroke:currentColor; stroke-width:1.9; stroke-linecap:round; }
.g-search { width:100%; height:35px; padding:0 34px 0 31px; border:1px solid var(--line-2); border-radius:var(--r-md);
  background:var(--panel); color:var(--text); font:400 13px var(--sans); transition:border-color .15s, box-shadow .15s; }
.g-search:focus { outline:none; border-color:var(--violet); box-shadow:0 0 0 3px var(--violet-soft); }
.g-search::placeholder { color:var(--faint); }
.g-search-kbd { position:absolute; right:8px; padding:2px 6px; border-radius:5px; border:1px solid var(--line);
  background:var(--panel-2); color:var(--faint); font:600 10.5px/1.1 var(--mono); pointer-events:none; }
.g-search-meta { display:none; font:500 11.5px/1.2 var(--sans); color:var(--muted); padding:0 2px; }
.g-search-meta.on { display:block; }

.g-toc { overflow-y:auto; min-height:0; margin:0 -6px; padding:2px 6px 28px; }
.g-toc summary { cursor:pointer; color:var(--faint); font:600 10.5px/1.2 var(--sans); letter-spacing:.07em;
  text-transform:uppercase; padding:4px 8px 8px; list-style:none; }
.g-toc summary::-webkit-details-marker { display:none; }
.g-toc ul { list-style:none; margin:0; padding:0; }
.g-toc > details > ul > li { margin-top:10px; }
.g-toc > details > ul > li:first-child { margin-top:2px; }
.g-toc a { display:block; padding:5px 10px; border-radius:var(--r-sm); text-decoration:none; color:var(--text-2);
  font:400 13px/1.35 var(--sans); transition:background .12s, color .12s; }
.g-toc > details > ul > li > a { color:var(--text); font:600 12.5px/1.35 var(--disp); letter-spacing:-.005em; }
.g-toc li li a { padding:4px 10px 4px 18px; color:var(--muted); font-size:12.5px; position:relative; }
.g-toc a:hover { background:var(--raise); color:var(--text); }
.g-toc a.on { background:var(--violet-soft); color:var(--violet); font-weight:600; box-shadow:inset 0 0 0 1px color-mix(in srgb, var(--violet) 26%, transparent); }

/* Main column */
.g-main { min-width:0; padding:32px clamp(20px,4.5vw,56px) 120px; max-width:900px; }

/* Hero banner */
.g-hero { padding:24px 26px; border:1px solid var(--line); border-radius:var(--r-lg);
  background:linear-gradient(145deg, color-mix(in srgb, var(--violet) 8%, var(--panel)) 0%, var(--panel) 65%);
  box-shadow:var(--sh-card); margin-bottom:22px; }
.g-kicker { display:inline-flex; align-items:center; gap:6px; padding:3px 9px; border-radius:999px;
  background:var(--violet-soft); color:var(--violet); font:600 10.5px/1.2 var(--disp);
  letter-spacing:.08em; text-transform:uppercase; margin-bottom:10px; }
.g-main h1 { margin:0 0 8px; font:700 28px/1.18 var(--disp); letter-spacing:-.025em; color:var(--text); }
.g-intro p { margin:0 0 8px; color:var(--text-2); font-size:14.5px; max-width:66ch; }
.g-intro p:last-child { margin-bottom:0; }

/* Interactive calculator */
.g-calc { margin:0 0 28px; padding:20px 22px; border:1px solid var(--line); border-radius:var(--r-lg);
  background:var(--panel); box-shadow:var(--sh-card); }
.g-calc-head { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; margin-bottom:12px; }
.g-calc h3 { margin:0; font:700 15px/1.3 var(--disp); color:var(--text); letter-spacing:-.01em; }
.g-calc-tag { font:500 11px/1 var(--sans); color:var(--muted); padding:4px 8px; border-radius:999px; background:var(--panel-2); border:1px solid var(--line); }
.g-calc-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(145px,1fr)); gap:10px; }
.g-calc label { display:flex; flex-direction:column; gap:5px; font:500 12px/1.2 var(--sans); color:var(--muted); }
.g-calc input { height:36px; padding:0 10px; border:1px solid var(--line-2); border-radius:var(--r-sm);
  background:var(--panel-2); color:var(--text); font:600 13.5px var(--disp); font-variant-numeric:tabular-nums;
  transition:border-color .15s, box-shadow .15s; }
.g-calc input:focus { outline:none; border-color:var(--violet); box-shadow:0 0 0 3px var(--violet-soft); background:var(--panel); }
.g-calc-res { display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:10px; margin-top:14px; padding-top:14px; border-top:1px solid var(--line); }
.g-calc-stat { display:flex; flex-direction:column; gap:3px; padding:10px 12px; border-radius:var(--r-md);
  background:var(--panel-2); border:1px solid var(--line); }
.g-calc-stat span { font:500 11px/1.2 var(--sans); color:var(--muted); }
.g-calc-stat b { font:700 17px/1.15 var(--disp); color:var(--text); font-variant-numeric:tabular-nums; }
.g-calc-stat b.pos { color:var(--up); }
.g-calc-stat b.neg { color:var(--down); }

.g-none { display:none; margin:24px 0; padding:24px; text-align:center; border:1px dashed var(--line-2);
  border-radius:var(--r-lg); color:var(--muted); background:var(--panel); }

/* Chapter & topic cards */
.g-sec { scroll-margin-top:24px; transition:background-color 900ms var(--ease), box-shadow 900ms var(--ease), border-color 300ms var(--ease); }
.g-l2 { margin-top:44px; padding-top:26px; border-top:1px solid var(--line); }
.g-l2:first-of-type { margin-top:8px; padding-top:8px; border-top:0; }
.g-l3 { margin-top:16px; padding:20px 22px; border:1px solid var(--line); border-radius:var(--r-lg);
  background:var(--panel); box-shadow:var(--sh-card); }
.g-l3:hover { border-color:var(--line-2); }
.g-l4 { margin-top:14px; padding:14px 16px; border:1px solid var(--line); border-radius:var(--r-md); background:var(--panel-2); }

.g-h { display:flex; align-items:center; gap:8px; margin:0 0 8px; letter-spacing:-.015em; }
h2.g-h { font:700 22px/1.25 var(--disp); color:var(--text); margin-bottom:10px; }
h3.g-h { font:700 16px/1.3 var(--disp); color:var(--text); }
h4.g-h { font:600 14px/1.35 var(--disp); color:var(--text); }

.g-link { display:inline-grid; place-items:center; width:24px; height:24px; border-radius:6px; color:var(--faint);
  opacity:0; transition:opacity .15s, background .15s, color .15s; flex:none; }
.g-link svg { width:14px; height:14px; fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; }
.g-h:hover .g-link, .g-link:focus-visible { opacity:1; }
.g-link:hover { color:var(--violet); background:var(--violet-soft); }
@media (hover:none) { .g-link { opacity:.6; } }

.g-sec p { margin:0 0 10px; color:var(--text-2); }
.g-sec p:last-child { margin-bottom:0; }
.g-sec > p:first-of-type { color:var(--text); font-size:14.5px; }
.g-l2 > p:first-of-type { color:var(--muted); font-size:15px; margin-bottom:16px; }
.g-sec strong { color:var(--text); font-weight:600; }

/* Structured callouts for "How we work it out." / "How to use it." / "Why it matters." */
.g-callout { padding:12px 15px; border-radius:var(--r-md); background:color-mix(in srgb, var(--violet) 4%, var(--panel-2));
  border:1px solid color-mix(in srgb, var(--violet) 22%, var(--line)); margin:10px 0 !important; font-size:13.5px; line-height:1.6; }
.g-callout.use { border-color:color-mix(in srgb, var(--up) 26%, var(--line)); background:color-mix(in srgb, var(--up) 5%, var(--panel-2)); }
.g-callout.warn { border-color:color-mix(in srgb, #d9941e 32%, var(--line)); background:color-mix(in srgb, #d9941e 6%, var(--panel-2)); }
.g-callout > strong:first-child { display:inline-flex; align-items:center; gap:7px; margin-right:6px; font:600 12.5px/1.2 var(--disp);
  letter-spacing:.01em; color:var(--text); }
.g-callout > strong:first-child::before { content:""; width:6px; height:6px; border-radius:50%; background:var(--violet); flex:none; }
.g-callout.use > strong:first-child::before { background:var(--up); }
.g-callout.warn > strong:first-child::before { background:#d9941e; }

.g-sec ul, .g-sec ol { margin:6px 0 10px; padding-left:20px; color:var(--text-2); }
.g-sec li { margin:4px 0; }
.g-sec a, .g-intro a { color:var(--violet); text-decoration:none; font-weight:500; }
.g-sec a:hover { text-decoration:underline; }
.g-sec a.g-link { color:var(--faint); }
code { padding:2px 6px; border-radius:5px; background:var(--panel-2); border:1px solid var(--line);
  font:500 12.5px var(--mono); color:var(--text); }

.g-tw { overflow-x:auto; margin:12px 0; border:1px solid var(--line); border-radius:var(--r-md); background:var(--panel); }
.g-t { width:100%; border-collapse:collapse; font:400 13px/1.45 var(--sans); }
.g-t th { text-align:left; font:600 11.5px var(--disp); text-transform:uppercase; letter-spacing:.04em;
  color:var(--muted); padding:9px 14px; background:var(--panel-2); border-bottom:1px solid var(--line); }
.g-t td { padding:9px 14px; border-bottom:1px solid var(--line); color:var(--text-2); }
.g-t tbody tr:last-child td { border-bottom:0; }
.g-t tbody tr:hover td { background:color-mix(in srgb, var(--raise) 45%, transparent); }

.g-sec.g-flash { border-color:var(--violet); background:color-mix(in srgb, var(--violet) 10%, var(--panel));
  box-shadow:0 0 0 3px var(--violet-soft); transition:none; }
.g-hide { display:none !important; }
mark { background:var(--violet-soft); color:var(--violet); border-radius:3px; padding:0 2px; }

.g-toast { position:fixed; left:50%; bottom:24px; transform:translateX(-50%); padding:9px 14px; border-radius:var(--r-md);
  background:var(--panel); border:1px solid var(--line-2); color:var(--text); font:500 13px var(--sans);
  box-shadow:var(--sh-float); z-index:60; }

.g-fig { margin:14px 0 18px; border:1px solid var(--line); border-radius:var(--r-lg); overflow:hidden;
  background:var(--panel-2); box-shadow:var(--sh-card); }
.g-img { width:100%; height:auto; display:block; cursor:zoom-in; }
.g-fig figcaption { padding:8px 14px; font-size:12px; color:var(--muted); border-top:1px solid var(--line); }

.g-zoom { position:fixed; inset:0; background:rgba(7,11,22,.84); backdrop-filter:blur(6px);
  display:flex; align-items:center; justify-content:center; padding:24px; z-index:999; cursor:zoom-out; }
.g-zoom img { max-width:96vw; max-height:92vh; border-radius:10px; box-shadow:0 20px 56px rgba(0,0,0,.6); }

.g-top-btn { position:fixed; right:24px; bottom:24px; height:36px; padding:0 13px; border-radius:999px;
  border:1px solid var(--line-2); background:var(--panel); color:var(--text-2); font:600 12px var(--disp);
  box-shadow:var(--sh-float); cursor:pointer; display:inline-flex; align-items:center; gap:5px;
  opacity:0; pointer-events:none; transform:translateY(8px); transition:opacity .18s, transform .18s, border-color .15s; z-index:50; }
.g-top-btn.on { opacity:1; pointer-events:auto; transform:translateY(0); }
.g-top-btn:hover { color:var(--text); border-color:var(--violet); }

@media (max-width:860px) {
  .g-wrap { display:block; }
  .g-side { position:static; height:auto; border-right:0; border-bottom:1px solid var(--line); padding:14px 16px; }
  .g-toc { max-height:45vh; }
  .g-main { padding:20px 16px 96px; }
  .g-l3 { padding:16px; }
}
@media (prefers-reduced-motion: reduce) { html { scroll-behavior:auto; } .g-sec { transition:none; } }
"""

JS = r"""
(function () {
  "use strict";
  var $ = function (s, el) { return (el || document).querySelector(s); };
  var $$ = function (s, el) { return Array.prototype.slice.call((el || document).querySelectorAll(s)); };
  var main = $(".g-main"), q = $("#g-q"), none = $(".g-none"), toc = $(".g-toc"), meta = $("#g-q-meta");
  var secs = $$(".g-sec", main);
  var text = new Map(secs.map(function (s) {
    var own = Array.prototype.filter.call(s.children, function (c) { return !c.classList.contains("g-sec"); });
    return [s, own.map(function (c) { return c.textContent; }).join(" ").toLowerCase()];
  }));
  // Auto-enhance structured paragraphs ("How we work it out.", "How to use it.", etc.) into scannable callouts
  $$(".g-sec > p", main).forEach(function (p) {
    var b = p.firstElementChild;
    if (!b || b.tagName !== "STRONG" || p.firstChild !== b) return;
    var lbl = (b.textContent || "").trim().toLowerCase();
    if (/^how to use|^what to do|^next step/.test(lbl)) p.classList.add("g-callout", "use");
    else if (/^watch out|^warning|^note:|^limits?/.test(lbl)) p.classList.add("g-callout", "warn");
    else if (/^how we work it out|^how it works|^why it matters|^where it comes from|^formula|^rule/.test(lbl)) p.classList.add("g-callout");
  });
  // Theme: follow console's saved choice + allow direct toggling in the Guide window
  var tBtn = $("#g-theme");
  function syncThemeShots(dark) {
    $$("img.g-img").forEach(function (im) {
      var base = im.getAttribute("data-shot-base");
      if (!base) {
        var cur = im.getAttribute("src") || "";
        if (cur.indexOf("/static/guide-shots/") === 0 && /\.webp$/.test(cur)) {
          base = cur.replace(/-dark\.webp$/, ".webp");
          im.setAttribute("data-shot-base", base);
        }
      }
      if (base) im.src = dark ? base.replace(/\.webp$/, "-dark.webp") : base;
    });
  }
  function syncThemeIcon() {
    var dark = document.documentElement.getAttribute("data-theme") === "dark";
    syncThemeShots(dark);
    if (!tBtn) return;
    tBtn.title = dark ? "Switch to light theme" : "Switch to dark theme";
    tBtn.setAttribute("aria-label", tBtn.title);
    tBtn.innerHTML = dark
      ? '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'
      : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>';
  }
  syncThemeIcon();
  if (tBtn) {
    tBtn.addEventListener("click", function () {
      var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("aib-theme", next); } catch (e) {}
      syncThemeIcon();
    });
  }
  addEventListener("storage", function (e) {
    if (e.key !== "aib-theme") return;
    var t = e.newValue;
    if (t !== "light" && t !== "dark") t = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", t);
    syncThemeIcon();
  });
  // Reading progress hairline + back-to-top button
  var progBar = $("#g-prog-bar"), topBtn = $("#g-top");
  function onScroll() {
    var h = document.documentElement.scrollHeight - innerHeight;
    if (progBar) progBar.style.width = (h > 0 ? Math.min(100, Math.max(0, (scrollY / h) * 100)) : 0) + "%";
    if (topBtn) topBtn.classList.toggle("on", scrollY > 420);
  }
  addEventListener("scroll", onScroll, { passive: true });
  onScroll();
  if (topBtn) topBtn.addEventListener("click", function () { scrollTo({ top: 0, behavior: "smooth" }); });
  // Search: show the sections whose own words hold every typed word, and the groups around them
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
    var hero = $(".g-hero"); if (hero) hero.classList.toggle("g-hide", !!words.length);
    var calc = $(".g-calc"); if (calc) calc.classList.toggle("g-hide", !!words.length);
    if (meta) {
      meta.textContent = words.length ? (shown + " section" + (shown === 1 ? "" : "s") + " found") : "";
      meta.classList.toggle("on", !!words.length);
    }
  }
  q.addEventListener("input", function () { filter(); main.getBoundingClientRect().top < 0 && scrollTo(0, 0); });
  q.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { q.value = ""; filter(); }
    if (e.key === "Enter") { var first = secs.filter(function (s) { return !s.classList.contains("g-hide") && s.classList.contains("g-l3"); })[0] || secs.filter(function (s) { return !s.classList.contains("g-hide"); })[0]; if (first) go(first.id, true); }
  });
  addEventListener("keydown", function (e) {
    if ((e.key === "/" || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k")) && document.activeElement !== q && !/^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName)) { e.preventDefault(); q.focus(); q.select(); }
  });
  // Open at an anchor: scroll to it and light it up for a moment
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
  // Copy link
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
  // Contents: mark the section in view
  function mark(id) {
    $$(".g-toc a.on").forEach(function (a) { a.classList.remove("on"); });
    var a = id && toc.querySelector('a[href="#' + id + '"]');
    if (!a) return;
    a.classList.add("on");
    if (!a.offsetParent) return;
    var r = a.getBoundingClientRect(), t = toc.getBoundingClientRect();
    if (r.top < t.top || r.bottom > t.bottom) toc.scrollTop += r.top - t.top - t.height / 2;
  }
  if ("IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (en) { if (en.isIntersecting) mark(en.target.parentElement.id); });
    }, { rootMargin: "0px 0px -75% 0px" });
    $$(".g-sec > .g-h", main).forEach(function (hd) { io.observe(hd); });
  }
  // Click-to-zoom screenshots + live ROAS/POAS calculator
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
    [
      ["Break-even ROAS", be.toFixed(2) + "×", ""],
      ["ROAS", roas.toFixed(2) + "×", roas >= be ? "pos" : "neg"],
      ["POAS", poas.toFixed(2) + "×", poas >= 1 ? "pos" : "neg"],
      ["Profit after ads", (pa >= 0 ? "+" : "−") + Math.abs(Math.round(pa)).toLocaleString(), pa >= 0 ? "pos" : "neg"],
    ].forEach(function (item) {
      var box = document.createElement("div");
      box.className = "g-calc-stat";
      var spn = document.createElement("span"); spn.textContent = item[0];
      var b = document.createElement("b"); b.textContent = item[1];
      if (item[2]) b.className = item[2];
      box.appendChild(spn); box.appendChild(b); cOut.appendChild(box);
    });
  }
  [cAov, cCost, cSp, cOrd].forEach(function (inp) { if (inp) inp.addEventListener("input", runCalc); });
  runCalc();
  if (matchMedia("(max-width:860px)").matches) { var d = $("details", toc); if (d) d.open = false; }
  if (location.hash) {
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
<div class="g-prog" aria-hidden="true"><i id="g-prog-bar"></i></div>
<div class="g-wrap">
  <aside class="g-side" aria-label="Guide contents">
    <div class="g-brand-row">
      <a class="g-brand" href="/">
        <span class="g-logo" aria-hidden="true">AB</span>
        <span class="g-brand-t"><b>D2C Town</b><span>Reference Guide</span></span>
      </a>
      <button type="button" id="g-theme" class="g-theme-btn" aria-label="Toggle theme"></button>
    </div>
    <div class="g-nav-btns">
      <a class="g-back" href="/"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12H5M11 6l-6 6 6 6"/></svg>Console</a>
      <a class="g-back" href="/#guide"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>Guide Hub</a>
    </div>
    <div class="g-search-wrap">
      <svg class="g-search-ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
      <input id="g-q" class="g-search" type="search" placeholder="Search guide…" aria-label="Search the guide" autocomplete="off">
      <span class="g-search-kbd" aria-hidden="true">/</span>
    </div>
    <div id="g-q-meta" class="g-search-meta" aria-live="polite"></div>
    <nav class="g-toc">{_toc(g["toc"])}</nav>
  </aside>
  <main class="g-main">
    <header class="g-hero">
      <span class="g-kicker">Reference Guide</span>
      <h1>{inline(g["title"])}</h1>
      <div class="g-intro">{g["intro"]}</div>
    </header>
    <section class="g-calc" aria-label="Interactive ROAS and POAS calculator">
      <div class="g-calc-head">
        <h3>ROAS, POAS &amp; Break-Even Calculator</h3>
        <span class="g-calc-tag">Live math</span>
      </div>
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
<button type="button" id="g-top" class="g-top-btn" aria-label="Back to top">↑ Top</button>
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
