"""The owner's full analysis report: every analysis the agent ran on this brand, in the brand's own design.

    python agents/d2c-meta-media-buyer/skills/record-keeper/scripts/build_owner_report.py clients/brand-01

Reads   outputs/dashboard/desk_data.json (every table the job built), outputs/agent/brief.md and agent_tickets.json
        (the agent's weekly plan), outputs/account-auditor/live_state.json, outputs/*/ summaries, brand_theme.json
        (made from brand_brain/07_design.md by brand_theme.py), creative_library/manifest.csv (ad images).
Writes  outputs/report/index.html (one page, opens offline) and outputs/report/img/ (the ad images it shows).

Each section answers one owner question and says, in plain words: why we ran this analysis, how it works, what
this account's numbers show, what to do about it, and how sure we are. Every finding is computed here from the
tables, so the same report builds for any brand; nothing is typed in by hand. A section whose data is missing says
what data would turn it on instead of disappearing.
"""

from __future__ import annotations

import csv
import html
import json
import math
import re
import shutil
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import brand_theme

E = html.escape
CUR = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£", "AED": "AED "}
# Card libraries are named by what they are, never by where a paid source came from.
LIBRARY_NAMES = {"bluesense": "Public practitioner videos", "practitioner": "Practitioner library", "founder": "Founder rules",
                 "youtube_extra": "Public practitioner videos", "expert": "Your own rules (expert layer)"}


# ------------------------------------------------------------------ formatting

class Fmt:
    def __init__(self, currency: str = "INR"):
        self.cur = currency
        self.sym = CUR.get(currency, currency + " ")

    def money(self, x, short: bool = True) -> str:
        if x is None or (isinstance(x, float) and math.isnan(x)):
            return "–"
        x = float(x)
        neg = x < 0
        a = abs(x)
        if self.cur == "INR" and short and a >= 1e7:
            s = f"{a / 1e7:.2f} Cr"
        elif self.cur == "INR" and short and a >= 1e5:
            s = f"{a / 1e5:.1f}L" if a < 1e6 else f"{a / 1e5:.1f}L"
        elif self.cur == "INR":
            s = indian(round(a))
        elif short and a >= 1e6:
            s = f"{a / 1e6:.2f}M"
        else:
            s = f"{round(a):,}"
        return ("-" if neg else "") + self.sym + s


def indian(n: int) -> str:
    s = str(int(n))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def num(x, d: int = 2) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "–"
    return f"{float(x):,.{d}f}"


def pct(x, d: int = 0) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "–"
    return f"{float(x) * 100:.{d}f}%"


def trait_label(trait: str, value) -> str:
    """'tag_hook_type', 'text_question' -> 'Hook type: text question'; copy flags -> 'Copy mentions EMI: yes'."""
    t = str(trait).replace("tag_", "").replace("_", " ").strip()
    if t == "copy long":
        t = "Long copy"
    elif t.startswith("copy ") and t not in ("copy occasion",):
        t = "Copy mentions " + (t[5:].upper() if t[5:] in ("emi", "cod") else t[5:])
    v = str(value)
    v = {"True": "yes", "False": "no", "none": "none", "nan": "unknown"}.get(v, v.replace("_", " "))
    return f"{t[:1].upper()}{t[1:]}: {v}"


# Labels that describe where or when an ad ran, not what it looks like: shown for context, never briefed as creative.
NOT_CREATIVE = ("role",)
TIMING = ("occasion", "copy_occasion")


def count(x) -> str:
    return "–" if x is None else f"{int(round(float(x))):,}"


def ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


# ------------------------------------------------------------------ tiny markdown (the brief)

def md(text: str) -> str:
    def inline(s: str) -> str:
        s = E(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<em>\1</em>", s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        return s

    out, lines, i = [], text.splitlines(), 0
    stack: list[tuple[int, str]] = []

    def close_lists(to: int = -1):
        while stack and stack[-1][0] > to:
            out.append(f"</li></{stack.pop()[1]}>")

    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            close_lists()
            head = [c.strip() for c in line.strip().strip("|").split("|")]
            i += 2
            body = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                body.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append('<div class="tw"><table><thead><tr>' + "".join(f"<th>{inline(h)}</th>" for h in head) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body) + "</tbody></table></div>")
            continue
        m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", line)
        if m:
            ind, kind = len(m.group(1)), ("ol" if m.group(2)[0].isdigit() else "ul")
            if stack and ind > stack[-1][0]:
                out.append(f"<{kind}><li>")
                stack.append((ind, kind))
            else:
                close_lists(ind)
                if stack and stack[-1][0] == ind:
                    out.append("</li><li>")
                else:
                    out.append(f"<{kind}><li>")
                    stack.append((ind, kind))
            out.append(inline(m.group(3)))
            i += 1
            continue
        close_lists()
        if not line.strip():
            i += 1
            continue
        h = re.match(r"^(#{1,4})\s+(.*)$", line)
        if h:
            lvl = min(len(h.group(1)) + 1, 5)
            out.append(f"<h{lvl}>{inline(h.group(2))}</h{lvl}>")
        elif line.strip() == "---":
            out.append("<hr>")
        else:
            para = [line]
            while i + 1 < len(lines) and lines[i + 1].strip() and not re.match(r"^(\s*([-*]|\d+\.)\s|#|\||---)", lines[i + 1]):
                i += 1
                para.append(lines[i])
            out.append("<p>" + inline(" ".join(p.strip() for p in para)) + "</p>")
        i += 1
    close_lists()
    return "\n".join(out)


# ------------------------------------------------------------------ charts (inline SVG, brand colours via CSS)

def svg_lines(labels: list[str], series: list[tuple[str, list, str]], fmt, height: int = 260, ref: float | None = None,
              ref_label: str = "") -> str:
    W, H, L, R, T, B = 760, height, 64, 16, 16, 34
    vals = [v for _, s, _ in series for v in s if ok(v)] + ([ref] if ref is not None else [])
    if not vals or not labels:
        return ""
    hi = max(vals) * 1.08 or 1
    lo = min(0, min(vals))
    xw = (W - L - R) / max(len(labels) - 1, 1)
    y = lambda v: T + (H - T - B) * (1 - (v - lo) / (hi - lo))
    parts = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img">']
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        parts.append(f'<line x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                     f'<text x="{L - 6}" y="{y(v) + 4:.1f}" class="ax" text-anchor="end">{E(fmt(v))}</text>')
    step = max(1, len(labels) // 9)
    for i, lab in enumerate(labels):
        if i % step == 0 or i == len(labels) - 1:
            parts.append(f'<text x="{L + i * xw:.1f}" y="{H - 10}" class="ax" text-anchor="middle">{E(lab)}</text>')
    if ref is not None:
        parts.append(f'<line x1="{L}" x2="{W - R}" y1="{y(ref):.1f}" y2="{y(ref):.1f}" class="ref"/>'
                     f'<text x="{W - R}" y="{y(ref) - 5:.1f}" class="ax refl" text-anchor="end">{E(ref_label)}</text>')
    for name, s, cls in series:
        pts, path = [], []
        for i, v in enumerate(s):
            if ok(v):
                pts.append(f"{L + i * xw:.1f},{y(v):.1f}")
            elif pts:
                path.append(pts)
                pts = []
        if pts:
            path.append(pts)
        for p in path:
            parts.append(f'<polyline points="{" ".join(p)}" class="ln {cls}"/>')
    parts.append("</svg>")
    legend = "".join(f'<span class="lg"><i class="sw {cls}"></i>{E(name)}</span>' for name, _, cls in series)
    return f'<figure>{"".join(parts)}<figcaption>{legend}</figcaption></figure>'


def svg_hbars(rows: list[tuple[str, float, str]], fmt, ref: float | None = None, ref_label: str = "",
              good_high: bool = True) -> str:
    rows = [r for r in rows if ok(r[1])]
    if not rows:
        return ""
    W, rh, L, R = 760, 26, 230, 120
    H = rh * len(rows) + 30
    vmax = max([abs(v) for _, v, _ in rows] + ([abs(ref)] if ref else [])) * 1.05 or 1
    vmin = min(0, min(v for _, v, _ in rows))
    x = lambda v: L + (W - L - R) * (v - vmin) / (vmax - vmin)
    parts = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img">']
    for i, (lab, v, note) in enumerate(rows):
        yy = 8 + i * rh
        cls = "bar"
        if ref is not None:
            cls = "bar win" if (v >= ref) == good_high else "bar lose"
        x0, x1 = sorted((x(0), x(v)))
        parts.append(f'<text x="{L - 8}" y="{yy + 15}" class="lab" text-anchor="end">{E(lab[:38])}</text>'
                     f'<rect x="{x0:.1f}" y="{yy + 3}" width="{max(x1 - x0, 1):.1f}" height="{rh - 8}" class="{cls}" rx="2"/>'
                     f'<text x="{x1 + 6:.1f}" y="{yy + 15}" class="val">{E(fmt(v))}{(" · " + E(note)) if note else ""}</text>')
    if ref is not None:
        parts.append(f'<line x1="{x(ref):.1f}" x2="{x(ref):.1f}" y1="4" y2="{H - 22}" class="ref"/>'
                     f'<text x="{x(ref):.1f}" y="{H - 8}" class="ax refl" text-anchor="middle">{E(ref_label)}</text>')
    parts.append("</svg>")
    return f"<figure>{''.join(parts)}</figure>"


def svg_ci(rows: list[tuple[str, float, float, float, bool]], ref: float = 1.0, label: str = "times the like-for-like average") -> str:
    """Forest plot: each estimate with its 90% range. Filled dot = survives the false-discovery check."""
    rows = [r for r in rows if ok(r[1]) and ok(r[2]) and ok(r[3])]
    if not rows:
        return ""
    W, rh, L, R = 760, 24, 260, 70
    H = rh * len(rows) + 34
    lo = min([r[2] for r in rows] + [ref]) * 0.95
    hi = max([r[3] for r in rows] + [ref]) * 1.05
    x = lambda v: L + (W - L - R) * (v - lo) / (hi - lo)
    parts = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img">',
             f'<line x1="{x(ref):.1f}" x2="{x(ref):.1f}" y1="2" y2="{H - 26}" class="ref"/>',
             f'<text x="{x(ref):.1f}" y="{H - 10}" class="ax refl" text-anchor="middle">{ref:g} = {E(label)}</text>']
    for i, (lab, est, l_, h_, firm) in enumerate(rows):
        yy = 12 + i * rh
        cls = "win" if l_ > ref else ("lose" if h_ < ref else "flat")
        parts.append(f'<text x="{L - 8}" y="{yy + 4}" class="lab" text-anchor="end">{E(lab[:42])}</text>'
                     f'<line x1="{x(l_):.1f}" x2="{x(h_):.1f}" y1="{yy}" y2="{yy}" class="ci {cls}"/>'
                     f'<circle cx="{x(est):.1f}" cy="{yy}" r="5" class="dot {cls}{" firm" if firm else ""}"/>'
                     f'<text x="{W - R + 6}" y="{yy + 4}" class="val">{est:.2f}</text>')
    parts.append("</svg>")
    return (f"<figure>{''.join(parts)}<figcaption>Dot = best estimate; line = 90% range (where the true value very "
            f"probably sits). A filled dot passed the false-discovery check, so it is unlikely to be luck.</figcaption></figure>")


def table(rows: list[dict], cols: list[tuple[str, str, object]], cls: str = "") -> str:
    """cols: (key, header, formatter or None)."""
    if not rows:
        return ""
    head = "".join(f"<th>{E(h)}</th>" for _, h, _ in cols)
    body = []
    for r in rows:
        cells = []
        for k, _, f in cols:
            v = r.get(k) if isinstance(r, dict) else None
            s = f(v) if f else ("–" if v is None else str(v))
            cells.append(f"<td>{s if f and getattr(f, 'raw', False) else E(s)}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f'<div class="tw"><table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def chip(text: str, kind: str) -> str:
    return f'<span class="chip {kind}">{E(text)}</span>'


chip_fmt = lambda kind_of: (lambda v: chip(str(v), kind_of(v)))


def raw(f):
    f.raw = True
    return f


# ------------------------------------------------------------------ data loading

def jload(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class Data:
    def __init__(self, root: Path):
        self.root = root
        o = root / "outputs"
        desk = jload(o / "dashboard" / "desk_data.json", {}) or {}
        self.T = desk.get("tables", {})
        self.meta = {m.get("label"): m.get("value") for m in desk.get("meta", [])}
        self.live = jload(o / "account-auditor" / "live_state.json", {}) or {}
        self.retro = jload(o / "data-analyst" / "retro_summary.json", {}) or {}
        self.ltv = jload(o / "data-analyst" / "ltv_summary.json", {}) or {}
        self.signal = jload(o / "signal-qa" / "signal.json", {}) or {}
        self.creg = jload(o / "creative-intel" / "creative_regression.json", {}) or {}
        self.deep = jload(o / "creative-intel" / "deep" / "deep_summary.json", {}) or {}
        self.replay = jload(o / "decision-planner" / "replay_summary.json", {}) or {}
        self.scen = jload(o / "decision-planner" / "scenarios_summary.json", {}) or {}
        self.timeline = jload(o / "data-analyst" / "timeline_summary.json", {}) or {}
        brief = o / "agent" / "brief.md"
        self.brief = brief.read_text(encoding="utf-8") if brief.exists() else ""
        tk = jload(o / "agent" / "agent_tickets.json", []) or []
        tk = tk.get("tickets", []) if isinstance(tk, dict) else tk
        # The file keeps every run's tickets; the report shows the latest run's only.
        runs = sorted({str(t.get("ticket_id", ""))[:12] for t in tk if t.get("ticket_id")})
        self.tickets = [t for t in tk if runs and str(t.get("ticket_id", "")).startswith(runs[-1])]
        ws = root / "workspace.yaml"
        try:
            import yaml
            self.ws = (yaml.safe_load(ws.read_text(encoding="utf-8")) or {}) if ws.exists() else {}
        except Exception:
            self.ws = {}
        self.fmt = Fmt(self.ws.get("currency", "INR"))

    def t(self, name: str) -> list[dict]:
        return self.T.get(name) or []


# ------------------------------------------------------------------ sections

class Report:
    def __init__(self, d: Data, theme: dict):
        self.d, self.theme, self.f = d, theme, d.fmt
        self.sections: list[tuple[str, str, str]] = []
        self.notes: list[str] = []
        self.images: dict[str, Path] = {}

    def add(self, sid: str, title: str, question: str, why: str, how: str, found: str, todo: list[str] | None = None,
            sure: str = "", missing: str = ""):
        if not found and missing:
            body = f'<p class="missing">{E(missing)}</p>'
        else:
            body = found
        parts = [f'<section id="{sid}"><p class="eyebrow">{E(question)}</p><h2>{E(title)}</h2>',
                 '<div class="method"><div><h4>Why we ran this</h4><p>' + why + '</p></div><div><h4>How it works</h4><p>'
                 + how + "</p></div></div>", f'<div class="found"><h4>What your numbers show</h4>{body}</div>']
        if todo:
            parts.append('<div class="todo"><h4>What to do</h4><ul>' + "".join(f"<li>{t}</li>" for t in todo) + "</ul></div>")
        if sure:
            parts.append(f'<p class="sure"><strong>How sure we are.</strong> {sure}</p>')
        parts.append("</section>")
        self.sections.append((sid, title, "".join(parts)))

    def safe(self, fn):
        try:
            fn()
        except Exception as e:
            self.notes.append(f"{fn.__name__}: {type(e).__name__}: {e}")

    # -------------------------------------------------- cover numbers
    def headline(self) -> str:
        m = self.d.t("monthly")
        s = (self.d.t("summary") or [{}])[0]
        spend = sum(r.get("meta_spend") or 0 for r in m)
        val = sum(r.get("meta_value") or 0 for r in m)
        tiles = [("Meta ad spend", self.f.money(spend), f"{m[0]['month']} to {m[-1]['month']}" if m else ""),
                 ("Sales Meta claims", self.f.money(val), f"ROAS {val / spend:.2f}" if spend else ""),
                 ("Break-even ROAS", num(self.d.retro.get("breakeven_roas")), "on your margins"),
                 ("Customers in your orders", count(s.get("customers")), f"{count(s.get('orders'))} website orders"),
                 ("Customers who came back", pct(s.get("repeat_customer_share")), f"{pct(s.get('orders_from_repeat_customers'))} of orders"),
                 ("Live now", f"{self.d.live.get('live_campaigns', '–')} campaigns", f"{self.f.money(self.d.live.get('total_daily_budget'), short=False)}/day set")]
        return '<div class="tiles">' + "".join(f'<div class="tile"><span>{E(a)}</span><b>{E(b)}</b><small>{E(c)}</small></div>'
                                               for a, b, c in tiles) + "</div>"

    # -------------------------------------------------- 1 plan
    def s_plan(self):
        tk = self.d.tickets
        rows = [{"id": t.get("ticket_id"), "what": t.get("entity_name") or t.get("action"), "action": t.get("action"),
                 "gp": t.get("gp_at_stake_per_month"), "conf": t.get("confidence"),
                 "verdict": (t.get("validator") or {}).get("verdict") if isinstance(t.get("validator"), dict) else t.get("verdict")}
                for t in tk]
        found = ""
        if self.d.brief:
            found += '<details open class="brief"><summary>The agent\'s weekly plan, in full</summary>' + md(self.d.brief) + "</details>"
        if rows:
            found += "<h3>Every proposal in this plan</h3>" + table(rows, [
                ("id", "Ticket", None), ("what", "What it does", None), ("gp", "Gross profit at stake / month", lambda v: self.f.money(v)),
                ("conf", "Confidence", None),
                ("verdict", "Safety checks", raw(lambda v: chip("passes" if v == "PASS" else ("blocked" if v == "BLOCK" else str(v or "–")),
                                                                  "win" if v == "PASS" else "lose")))])
        self.add("plan", "This week's plan", "What should I do this week?",
                 "Everything below is evidence. This is what the agent proposes to do with it, ranked by rupees at stake.",
                 "The agent read every analysis in this report, checked the numbers against your raw data, matched expert "
                 "rules to your account, and wrote proposals. Each proposal went through the same safety checks a careful "
                 "media buyer would apply (tracking must be healthy before budgets rise, budgets rise in small steps, no "
                 "decision on simulated data). Nothing is changed in your account until you approve it.",
                 found, sure="Each proposal carries its own confidence and the reason it could be wrong.",
                 missing="No weekly plan yet: run the weekly job (python -m core.pack run <brand>).")

    # -------------------------------------------------- 2 data and trust
    def s_data(self):
        ds = self.d.t("data_status")
        kind = lambda v: {"present": "win", "fallback": "warn", "default": "warn", "missing": "lose"}.get(v, "flat")
        found = table(ds, [("label", "Data", None), ("status", "Status", raw(chip_fmt(kind))), ("effect", "What it means", None),
                           ("unlocks", "Adding it unlocks", None)])
        sig = self.d.t("signal")
        if sig:
            found += "<h3>Tracking check</h3>" + table(sig, [("level", "Level", raw(chip_fmt(lambda v: "lose" if v == "FAIL" else ("warn" if v == "WARN" else "win")))),
                                                          ("finding", "Finding", None)])
        margins = self.d.meta.get("Margins")
        if margins:
            found += f'<p class="note"><strong>Margins used:</strong> {E(margins)}. Your SKU cost sheet will replace these: put it in <code>inputs/sku_cogs.csv</code> and rerun; every profit number in this report updates.</p>'
        missing = [r for r in ds if r.get("status") != "present"]
        todo = [f"<strong>{E(r['label'])}</strong>: {E(r.get('unlocks') or r.get('effect') or '')}" for r in missing]
        self.add("data", "What data we used, and how far to trust it", "Can I trust these numbers?",
                 "Every number in an ads report is only as good as the data under it. Meta grades its own homework, store "
                 "systems disagree with each other, and margins are often guesses. So before any analysis we check what came "
                 "in, what is missing, and whether Meta's tracking matches real orders.",
                 "We compare Meta's spend with your own tracker, Meta's purchase events with your store's real orders in the "
                 "same dates, and Meta's share of your orders month by month. Each data source gets a status: present, a "
                 "fallback (we used an estimate), or missing. Missing data never stops the analysis; it lowers the confidence "
                 "of the parts that need it, and the report says which.",
                 found, todo, sure="High for Meta's spend and your order counts (they reconcile). Lower for profit numbers "
                 "until the SKU cost sheet arrives.")

    # -------------------------------------------------- 3 money over time
    def s_money(self):
        m = self.d.t("monthly")
        if not m:
            return
        labels = [r["month"][2:] for r in m]
        be = self.d.retro.get("breakeven_roas")
        chart = svg_lines(labels, [("Meta ad spend", [r.get("meta_spend") for r in m], "s1"),
                                   ("Sales Meta claims", [r.get("meta_value") for r in m], "s2"),
                                   ("All store sales", [r.get("total_sales") for r in m], "s3")], self.f.money)
        roas = svg_lines(labels, [("ROAS on Meta's claim", [r.get("meta_roas") for r in m], "s2")], lambda v: f"{v:.1f}",
                         height=200, ref=be, ref_label=f"break-even {be:.2f}" if be else "")
        by_year = defaultdict(lambda: [0.0, 0.0, 0.0])
        for r in m:
            y = by_year[r["month"][:4]]
            y[0] += r.get("meta_spend") or 0
            y[1] += r.get("meta_value") or 0
            y[2] += r.get("meta_purchases") or 0
        yrows = [{"year": k, "spend": v[0], "value": v[1], "roas": v[1] / v[0] if v[0] else None, "cpa": v[0] / v[2] if v[2] else None,
                  "aov": v[1] / v[2] if v[2] else None} for k, v in sorted(by_year.items())]
        share = [r.get("meta_share_of_orders_pct") for r in m if ok(r.get("meta_share_of_orders_pct"))]
        traps = [r["month"] for r in m if r.get("roas_trap")]
        rt = self.d.retro
        found = chart + roas + table(yrows, [("year", "Year", None), ("spend", "Meta spend", self.f.money), ("value", "Sales Meta claims", self.f.money),
                                             ("roas", "ROAS", lambda v: num(v)), ("cpa", "Cost per Meta purchase", lambda v: self.f.money(v, short=False)),
                                             ("aov", "Value per Meta purchase", lambda v: self.f.money(v, short=False))])
        facts = []
        if be:
            facts.append(f"On your margins, ads pay for themselves at a ROAS of <strong>{be:.2f}</strong>: every rupee of ads must "
                         f"bring back {self.f.sym}{be:.2f} of sales.")
        if ok(rt.get("poas_meta_claim")):
            facts.append(f"Gross profit per rupee of ads (POAS): <strong>{rt['poas_meta_claim']:.2f}</strong> on Meta's claim (a floor) and "
                         f"<strong>{num(rt.get('poas_blended_all_ads'))}</strong> if ads drove every website sale (a ceiling).")
        if len(yrows) > 1 and yrows[0]["cpa"] and yrows[-1]["cpa"]:
            facts.append(f"Cost per Meta purchase went from {self.f.money(yrows[0]['cpa'], False)} in {yrows[0]['year']} to "
                         f"{self.f.money(yrows[-1]['cpa'], False)} in {yrows[-1]['year']}, while ROAS moved from {num(yrows[0]['roas'])} to "
                         f"{num(yrows[-1]['roas'])}: buyers now spend more per order.")
        if share:
            facts.append(f"Meta claims between {min(share):.0f}% and {max(share):.0f}% of your website orders in a month. The rest it either "
                         f"did not cause or cannot see.")
        facts.append(f"Months where Meta's ROAS looked fine but ads lost money: <strong>{len(traps)}</strong>{(' (' + ', '.join(traps) + ')') if traps else ''}.")
        found = "<ul class='facts'>" + "".join(f"<li>{x}</li>" for x in facts) + "</ul>" + found
        self.add("money", "Did the ads make money?", "Over the whole history, did Meta pay for itself?",
                 "ROAS alone hides whether you made money: a jewellery brand with 50% margins needs about twice the ROAS of "
                 "one with 100% margins. So we turn Meta's sales into gross profit using your margins, and compare it with "
                 "what the ads cost.",
                 "Each month, Meta's claimed sales are multiplied by the gross-profit share of what you sold that month "
                 "(from your store's category sales and your margins), less per-order costs. Dividing by ad spend gives POAS. "
                 "Meta's claim is a floor (it misses sales it cannot see) and the store total is a ceiling (not every sale "
                 "came from ads); the truth sits between them. Months before your store data starts use the average ratio.",
                 found, ["Judge every campaign on gross profit per rupee, never on ROAS alone."],
                 sure="Spend and Meta's claimed sales are exact. Profit uses category margins until the SKU sheet arrives.")

    # -------------------------------------------------- 4 customers
    def s_customers(self):
        g = self.d.t("gateways")
        s = (self.d.t("summary") or [{}])[0]
        if not g:
            self.add("customers", "Which customers are worth buying?", "Which first purchase makes the most valuable customer?",
                     "", "", "", missing="Needs your order lines (inputs/order_lines.csv) with customer id, date and product.")
            return
        cpa = s.get("meta_cost_per_purchase_12m") or (g[0].get("meta_cpa_12m"))
        gs = sorted([r for r in g if not r.get("thin")], key=lambda r: -(r.get("gp_ltv_365d") or 0))
        thin = [r["gateway"] for r in g if r.get("thin")]
        chart = svg_hbars([(r["gateway"], r.get("gp_ltv_365d"), f"{count(r['customers'])} customers") for r in gs],
                          lambda v: self.f.money(v, False), ref=cpa, ref_label=f"Meta cost per purchase {self.f.money(cpa, False)}")
        tab = table(gs, [("gateway", "First product", None), ("customers", "Customers", count),
                         ("day0_gp_per_customer", "Gross profit, first order", lambda v: self.f.money(v, False)),
                         ("gp_ltv_365d", "Gross profit in 365 days", lambda v: self.f.money(v, False)),
                         ("repeat_rate_365d", "Came back within a year", pct), ("median_days_to_2nd", "Median days to 2nd order", lambda v: count(v)),
                         ("pays_back_365d", "Pays back a Meta purchase?", raw(lambda v: chip("yes" if v else "no", "win" if v else "lose")))])
        nxt = sorted([r for r in self.d.t("next_purchase") if r.get("ranked")], key=lambda r: -(r.get("expected_incremental_gp") or 0))
        ntab = table(nxt, [("from", "Bought first", None), ("to", "Then bought", None), ("p_next_given_from", "Share who did", pct),
                           ("lift", "vs average", lambda v: f"{v:.2f}×" if ok(v) else "–"), ("median_days", "Median days later", count),
                           ("expected_incremental_gp", "Expected extra gross profit", lambda v: self.f.money(v, False))])
        paths = sorted(self.d.t("paths"), key=lambda r: -(r.get("customers") or 0))
        ptab = table(paths, [("x", "1st", None), ("y", "2nd", None), ("z", "3rd", None), ("customers", "Customers", count),
                             ("avg_path_gp", "Gross profit over the 3 orders", lambda v: self.f.money(v, False))])
        pay = [r["gateway"] for r in gs if r.get("pays_back_365d")]
        nopay = [r["gateway"] for r in gs if not r.get("pays_back_365d")]
        facts = [f"<strong>{count(s.get('customers'))}</strong> customers placed <strong>{count(s.get('orders'))}</strong> website orders; "
                 f"{pct(s.get('repeat_customer_share'))} came back, and they placed {pct(s.get('orders_from_repeat_customers'))} of all orders.",
                 f"Gross profit per order: {self.f.money(s.get('gp_per_order'), False)}. Meta's cost per purchase over the last 12 months: {self.f.money(cpa, False)}."]
        if pay:
            facts.append(f"First products whose buyers repay a Meta purchase within a year: <strong>{E(', '.join(pay))}</strong>.")
        if nopay:
            facts.append(f"First products whose buyers do not: {E(', '.join(nopay))}.")
        if gs:
            facts.append(f"The most valuable first purchase is <strong>{E(gs[0]['gateway'])}</strong>: {self.f.money(gs[0]['gp_ltv_365d'], False)} of gross "
                         f"profit per customer within a year. That is the most you could pay Meta to win one such customer and still break even in a year.")
        if thin:
            facts.append(f"Too few customers to judge: {E(', '.join(thin))}.")
        todo = []
        if pay:
            todo.append(f"Lead new-customer ads with {E(', '.join(pay[:3]))}: their buyers are worth the most over a year.")
        if nopay:
            todo.append(f"Use {E(', '.join(nopay[:3]))} for gifting and repeat buyers, not as the hook to win new customers.")
        if nxt:
            r = nxt[0]
            todo.append(f"After a {E(r['from'])} purchase, show {E(r['to'])} within about {count(r.get('median_days'))} days "
                        f"(email, WhatsApp or retargeting): {pct(r.get('p_next_given_from'))} of repeat buyers did this on their own.")
        found = ("<ul class='facts'>" + "".join(f"<li>{x}</li>" for x in facts) + "</ul>" + chart + tab
                 + "<h3>What they buy next</h3>" + ntab + "<h3>The most common three-order paths</h3>" + ptab)
        self.add("customers", "Which customers are worth buying?", "Which first purchase makes the most valuable customer?",
                 "Meta optimises for the first order. But a customer whose first piece is a chain may come back three times; one "
                 "who buys a bracelet may never return. If you know which first products bring the best customers, you can pay "
                 "more to acquire them, and lead your ads with those products.",
                 "We follow every customer in your order lines from their first order. For each first product we add up the "
                 "gross profit they brought in 30, 90, 180 and 365 days, counting a customer only once we have watched them for "
                 "the full period, so new customers do not drag the numbers down. We then count what people buy next after each "
                 "product, how soon, and compare it with how often that product is bought anyway (the lift).",
                 found, todo, sure="Real orders, so the counts are firm. Profit uses category margins. Meta's cost per purchase "
                 "includes some repeat buyers, so it is not a pure new-customer cost.")

    # -------------------------------------------------- 5 audiences and placements
    def s_audiences(self):
        a = [r for r in self.d.t("audiences") if r.get("window") == "last_12m" and not r.get("small")]
        p = [r for r in self.d.t("placements")]
        eff = self.d.t("audience_effects")
        found, facts, todo = "", [], []
        if a:
            a = sorted(a, key=lambda r: -(r.get("return_index") or 0))
            found += "<h3>Age and gender, last 12 months</h3>" + svg_hbars(
                [(r["cell"], r.get("return_index"), f"ROAS {num(r.get('roas'))} · {pct(r.get('spend_share'))} of spend") for r in a],
                lambda v: f"{v:.2f}", ref=1.0, ref_label="1 = earns its share")
            under = [r for r in a if (r.get("return_index") or 0) >= 1.25]
            over = [r for r in a if (r.get("return_index") or 0) < 0.75 and (r.get("spend_share") or 0) >= 0.03]
            if under:
                facts.append("Earn more than their share of spend: " + ", ".join(f"<strong>{E(r['cell'])}</strong> ({num(r['return_index'])}×)" for r in under) + ".")
            if over:
                facts.append("Take more spend than they earn back: " + ", ".join(f"{E(r['cell'])} ({pct(r['spend_share'])} of spend, {num(r['return_index'])}×)" for r in over) + ".")
                todo.append("Test moving spend away from " + E(", ".join(r["cell"] for r in over[:3])) + " with a split test, not a straight exclusion.")
        if p:
            p = sorted(p, key=lambda r: -(r.get("return_index") or 0))
            found += "<h3>Placements</h3>" + svg_hbars([(r["placement"], r.get("return_index"), f"ROAS {num(r.get('roas'))} · {pct(r.get('spend_share'))} of spend") for r in p],
                                                       lambda v: f"{v:.2f}", ref=1.0, ref_label="1 = earns its share")
            bad = [r for r in p if (r.get("return_index") or 0) < 0.75 and (r.get("spend_share") or 0) >= 0.05]
            if bad:
                facts.append("Over-funded placements: " + ", ".join(f"{E(r['placement'])} ({pct(r['spend_share'])} of spend at ROAS {num(r['roas'])})" for r in bad) + ".")
        if eff:
            main = [r for r in eff if r.get("scope") == "all ad sets"]
            found += "<h3>Audience types and ad set settings, like for like</h3>" + svg_ci(
                [(trait_label(r["setting"], r["value"]), r.get("index"), r.get("ci90_lo"), r.get("ci90_hi"), bool(r.get("discovery_fdr10")))
                 for r in sorted(main, key=lambda r: -(r.get("index") or 0))])
            firm = [r for r in main if r.get("discovery_fdr10")]
            if firm:
                facts.append("Settings with a firm effect, like for like: " + "; ".join(f"{E(trait_label(r['setting'], r['value']))} ({num(r['index'])}×)" for r in firm) + ".")
            else:
                facts.append("No audience type or setting has a firm effect once seasons are removed: none beats the others reliably.")
        ay = self.d.t("audience_by_year")
        if ay:
            years = sorted({r["year"] for r in ay})
            piv = defaultdict(dict)
            for r in ay:
                piv[r["audience_type"]][r["year"]] = r
            rows = [{"type": k, **{str(y): v.get(y) for y in years}} for k, v in piv.items()]
            found += "<h3>Does the pattern hold year to year? (gross profit per rupee)</h3>" + table(
                rows, [("type", "Audience type", None)] + [(str(y), str(y), (lambda v: "–" if not v else f"{num(v.get('gp_per_rupee'))} · {pct(v.get('spend_share_of_year'))} of spend")) for y in years])
        found = ("<ul class='facts'>" + "".join(f"<li>{x}</li>" for x in facts) + "</ul>" if facts else "") + found
        self.add("audiences", "Who and where to show ads", "Which people and placements earn their spend?",
                 "Meta spreads budget across ages, genders and placements on its own. Some groups take a large share of spend "
                 "and give little back. Finding them is one of the cheapest wins in an account.",
                 "For each group we divide its share of sales by its share of spend (the return index). 1.0 means it earns "
                 "exactly its share; 1.5 means 50% more; 0.5 means half. For audience types and settings we go further and "
                 "compare each ad set with the account in the same months, so sale seasons do not flatter one type. The 90% "
                 "range comes from re-running the comparison on resampled ad sets.",
                 found, todo, sure="These use Meta's own attribution, so they rank groups against each other well but do not "
                 "prove extra sales. That is why changes go through split tests.")

    # -------------------------------------------------- 6 creative
    def s_creative(self):
        prof = self.d.t("creative_profiles")
        dims = defaultdict(set)
        for r in prof:
            dims[r["dimension"]].add(r["value"])
        tested = self.d.t("creative_traits_tested")
        found, facts, todo = "", [], []
        if dims:
            found += ('<p class="note"><strong>How ads were classified.</strong> Every ad image and video was labelled against a fixed list: '
                      + "; ".join(f"<em>{E(k)}</em> ({len(v)} kinds)" for k, v in sorted(dims.items()))
                      + ". The labelling model only sees the ad, never its results, so the labels cannot be bent toward the winners.</p>")
        fm = self.d.t("creative_formats")
        if fm:
            found += "<h3>Formats</h3>" + table(sorted(fm, key=lambda r: -(r.get("poas") or 0)), [
                ("format", "Format", None), ("ads", "Ads", count), ("spend", "Spend", self.f.money), ("roas", "ROAS", lambda v: num(v)),
                ("poas", "Gross profit per rupee", lambda v: num(v)), ("gp", "Gross profit", self.f.money)])
        if tested:
            rows = sorted([r for r in tested if (r.get("spend_share") or 0) >= 0.005], key=lambda r: -(r.get("roas_ratio") or 0))
            found += "<h3>What each creative choice is worth (every label tested against the rest)</h3>" + svg_ci(
                [(trait_label(r["trait"], r["value"]), r.get("roas_ratio"), r.get("ci90_lo"), r.get("ci90_hi"),
                  bool(r.get("discovery_fdr10"))) for r in rows], label="same as the rest of your ads")
            core = lambda r: str(r["trait"]).replace("tag_", "") not in NOT_CREATIVE
            briefable = lambda r: core(r) and str(r["trait"]).replace("tag_", "") not in TIMING
            win = [r for r in rows if r.get("discovery_fdr10") and r.get("direction") == "better" and core(r)]
            lose = [r for r in rows if r.get("discovery_fdr10") and r.get("direction") == "worse" and core(r)]
            if win:
                facts.append("Firm winners: " + "; ".join(f"<strong>{E(trait_label(r['trait'], r['value']))}</strong> ({num(r['roas_ratio'])}× the rest)" for r in win) + ".")
                todo.append("Brief more ads with: " + E("; ".join(trait_label(r["trait"], r["value"]) for r in win if briefable(r))) + ".")
            if lose:
                facts.append("Firm losers: " + "; ".join(f"{E(trait_label(r['trait'], r['value']))} ({num(r['roas_ratio'])}×)" for r in lose) + ".")
                todo.append("Stop briefing: " + E("; ".join(trait_label(r["trait"], r["value"]) for r in lose if briefable(r))) + ".")
            roles = [r for r in rows if not core(r) and r.get("discovery_fdr10")]
            if roles:
                facts.append("For context (where the ad ran, not what it looked like): " + "; ".join(
                    f"{E(trait_label(r['trait'], r['value']))} {num(r['roas_ratio'])}×" for r in roles) + ". The comparisons above already allow for this.")
        fd = {r["part"]: r["share"] for r in self.d.t("funnel_decomp")}
        if fd:
            big = max(fd, key=lambda k: fd[k])
            names = {"cpm": "the price of reaching people (CPM)", "click_rate": "how often people click", "conversion_rate": "how often clickers buy"}
            facts.append(f"Why some ads cost more per sale than others: mostly <strong>{names.get(big, big)}</strong>. "
                         + "; ".join(f"{names.get(k, k)} {v * 100:+.0f}%" for k, v in fd.items())
                         + ". A negative share means it works the other way: ads that reach people cheaply sell to them less.")
        at = self.d.t("attention_model")
        if at:
            found += "<h3>Does stopping the scroll lead to sales?</h3>" + table(at, [
                ("outcome", "What we predicted", lambda v: str(v).replace("log_", "").replace("_", " ")), ("hook_b", "Effect of a better hook", lambda v: num(v, 3)),
                ("hook_p", "Chance it is luck", lambda v: pct(v)), ("hold_b", "Effect of better hold", lambda v: num(v, 3)), ("hold_p", "Chance it is luck", lambda v: pct(v)),
                ("n", "Video ads", count), ("r2", "How much it explains", pct)])
        hq = self.d.t("hook_quintiles")
        if hq:
            found += table(hq, [("hook_quintile", "Hook rate fifth", None), ("ads", "Ads", count), ("roas", "ROAS", lambda v: num(v)),
                                ("est_poas", "Gross profit per rupee", lambda v: num(v)), ("cpa", "Cost per purchase", lambda v: self.f.money(v, False))])
        fat = self.d.t("creative_fatigue")
        if fat:
            found += "<h3>How fast ads wear out</h3>" + svg_lines([str(r["months_since_launch"]) for r in fat], [
                ("Click rate vs month 1", [r.get("ctr_index") for r in fat], "s1"), ("ROAS vs month 1", [r.get("roas_index") for r in fat], "s2")],
                lambda v: f"{v:.2f}", height=200, ref=1.0, ref_label="month 1")
            later = [r for r in fat if r["months_since_launch"] >= 1 and (r.get("roas_index") or 1) < 0.8]
            if later:
                facts.append(f"Ads fall below 80% of their first-month ROAS by month {later[0]['months_since_launch']}: plan replacements before then.")
        lc = self.d.t("length_curve")
        if lc:
            found += "<h3>Video length</h3>" + svg_hbars([(r["length_band"], r.get("index"), f"{count(r['ads'])} ads") for r in lc], lambda v: f"{v:.2f}", ref=1.0, ref_label="like-for-like average")
            note = (self.d.t("length_note") or [{}])[0].get("reading")
            if note:
                facts.append(E(note))
        tpl = self.d.t("script_template")
        tm = self.d.t("script_timings")
        if tpl or tm:
            found += "<h3>The script your best videos share</h3>" + table(tpl, [("beat", "Beat", None), ("used_by_top_third", "Used by the best third", pct),
                                                                         ("typical_start_s", "Starts at (s)", lambda v: num(v, 1)), ("typical_end_s", "Ends by (s)", lambda v: num(v, 1))]) \
                + table(tm, [("measure", "Measure", None), ("top_third", "Best third", lambda v: num(v, 1)), ("bottom_third", "Worst third", lambda v: num(v, 1))])
        ce = self.d.t("copy_effects")
        if ce:
            found += "<h3>Ad copy: tested inside the same ads</h3>" + table(ce, [("test", "Where", None), ("feature", "Copy choice", None),
                                                                              ("effect_pct", "Effect", lambda v: f"{v:+.0f}%" if ok(v) else "–"),
                                                                              ("p", "Chance it is luck", pct), ("firm", "Firm?", raw(lambda v: chip("yes" if v else "no", "win" if v else "flat")))])
        seg = [r for r in self.d.t("segment_traits") + self.d.t("placement_traits") if r.get("firm")]
        if seg:
            found += "<h3>What works for whom (firm results only)</h3>" + table(sorted(seg, key=lambda r: -(r.get("index_in_segment") or 0)), [
                ("segment", "Audience or placement", None), ("dimension", "Creative choice", None), ("value", "Kind", lambda v: str(v).replace("_", " ")),
                ("index_in_segment", "vs other ads there", lambda v: f"{v:.2f}×" if ok(v) else "–"), ("ads", "Ads", count), ("spend", "Spend", self.f.money)])
        found += self.gallery()
        found = ("<ul class='facts'>" + "".join(f"<li>{x}</li>" for x in facts) + "</ul>" if facts else "") + found
        self.add("creative", "What makes an ad sell", "What should my next ads look like?",
                 "Creative is the biggest lever left in Meta advertising: Meta now finds the audience, and the ad decides who it "
                 "finds. But looking at your top ads misleads: a winner may simply have run in Diwali or to warm retargeting "
                 "audiences. We need to separate what the ad is from when and where it ran.",
                 "First, classification: every ad is labelled (angle, hook type, format, who is shown, offer, length). Then "
                 "regression: we compare each label with the rest of your ads in the same month and the same role (new "
                 "customers, retargeting, catalogue), weighting by spend, so a sale month or a warm audience cannot make an "
                 "ordinary ad look great. The 90% range comes from resampling ads, and a false-discovery check across every "
                 "comparison stops lucky one-offs being called winners. Where Meta tested several copies inside one ad, we "
                 "compare them directly, which is the cleanest test of copy there is.",
                 found, todo, sure="Firm results passed the false-discovery check. Everything else is a direction worth testing, "
                 "not a rule.")

    def gallery(self) -> str:
        ads = self.d.t("creative_ads")
        man = self.d.root / "creative_library" / "manifest.csv"
        if not ads or not man.exists():
            return ""
        files = {}
        with man.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                for col in ("local_files", "poster_files", "dpa_preview_files"):
                    for f in (r.get(col) or "").split("|"):
                        if f and f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) and (self.d.root / "creative_library" / f).exists():
                            files.setdefault(str(r["ad_id"]), f)
                            break
        ranked = sorted(ads, key=lambda r: -(r.get("gp_after_ads") or 0))
        # Show the ads that together made half of all profit after ads, and those that made half of all losses.
        pos = [r for r in ranked if (r.get("gp_after_ads") or 0) > 0]
        neg = sorted([r for r in ranked if (r.get("gp_after_ads") or 0) < 0], key=lambda r: r["gp_after_ads"])
        pick = lambda rows: [r for i, r in enumerate(rows) if sum(abs(x["gp_after_ads"]) for x in rows[:i]) < 0.5 * sum(abs(x["gp_after_ads"]) for x in rows)]

        def cards(rows):
            out = []
            for r in rows:
                f = files.get(str(r["ad_id"]))
                img = ""
                if f:
                    name = f"{r['ad_id']}{Path(f).suffix.lower()}"
                    self.images[name] = self.d.root / "creative_library" / f
                    img = f'<img loading="lazy" src="img/{E(name)}" alt="{E(r["ad_name"])}">'
                out.append(f'<div class="ad">{img or "<div class=noimg>no image stored</div>"}<b>{E(r["ad_name"])}</b>'
                           f'<small>{E(str(r.get("format") or ""))} · {E(str(r.get("product") or ""))} · {r.get("first_month", "")} to {r.get("last_month", "")}</small>'
                           f'<small>Spend {self.f.money(r.get("spend"))} · ROAS {num(r.get("roas"))} · after ads {self.f.money(r.get("gp_after_ads"))}</small></div>')
            return '<div class="ads">' + "".join(out) + "</div>"
        return ("<h3>The ads that made half your profit after ads</h3>" + cards(pick(pos))
                + ("<h3>The ads behind half of the losses</h3>" + cards(pick(neg)) if neg else ""))

    # -------------------------------------------------- 7 decisions
    def s_decisions(self):
        sc = self.d.t("decision_scorecard")
        if not sc:
            return
        names = {"scale_up": "Budget raises", "cut": "Budget cuts", "pause": "Pauses", "launch": "Launches"}
        rows = []
        for r in sc:
            right = {"scale_up": r.get("v_paid"), "cut": r.get("v_right_cut"), "pause": r.get("v_right_pause"), "launch": r.get("v_paid_back")}.get(r["action"])
            wrong = {"scale_up": ("broke ROAS", r.get("v_broke")), "cut": ("cut a campaign that was paying", r.get("v_cut_a_payer")),
                     "pause": ("paused a winner", r.get("v_paused_a_winner")), "launch": ("never paid back", r.get("v_never_paid"))}.get(r["action"], ("", None))
            rows.append({"action": names.get(r["action"], r["action"]), "n": r.get("n"), "right": right, "wrong": wrong[1], "wrong_label": wrong[0],
                         "mroas": r.get("median_marginal_roas"), "first14": r.get("median_first14_roas"),
                         "gp": r.get("gp_change_7d_total"), "late": r.get("median_days_late"), "lost_late": abs(r["gp_lost_while_late_total"]) if ok(r.get("gp_lost_while_late_total")) else None})
        found = table(rows, [("action", "Decision", None), ("n", "How many", count), ("right", "Worked out", count),
                             ("gp", "Gross profit change in the 7 days after", self.f.money), ("late", "Median days late", count),
                             ("lost_late", "Profit lost while late", self.f.money)])
        bq = self.d.t("decision_by_quarter")
        if bq:
            qs = sorted({r["quarter"] for r in bq})
            raise_ = {r["quarter"]: r for r in bq if r["action"] == "scale_up"}
            found += "<h3>Budget raises by quarter: how many paid</h3>" + svg_hbars(
                [(q, (raise_[q].get("paid") or 0) / max(1, sum(raise_[q].get(k) or 0 for k in ("paid", "broke", "held_but_unprofitable"))),
                  f"{raise_[q].get('paid', 0)} of {sum(raise_[q].get(k) or 0 for k in ('paid', 'broke', 'held_but_unprofitable'))}") for q in qs if q in raise_],
                pct, ref=0.5, ref_label="half")
        sk = self.d.t("slow_kills")
        tot = (self.d.t("slow_kills_total") or [{}])[0]
        if sk:
            found += f"<h3>Campaigns kept running after two losing months</h3><p>{count(tot.get('campaigns'))} campaigns; cutting each after its second losing month would have kept about <strong>{self.f.money(tot.get('gp_saved_if_cut_after_2_losing_months'))}</strong> of gross profit.</p>" + table(
                sorted(sk, key=lambda r: -(r.get("gp_saved_if_cut") or 0)), [("campaign", "Campaign", None), ("losing_months", "Losing months", count),
                                                                             ("spend_after_cut_point", "Spent after the cut point", self.f.money), ("gp_saved_if_cut", "Profit kept if cut", self.f.money)])
        sw = self.d.t("sale_windows")
        if sw:
            found += "<h3>Sales and festivals: did they lift results?</h3>" + table(sorted(sw, key=lambda r: -(r.get("roas_lift") or 0)), [
                ("event", "Event", None), ("roas_14d_before", "ROAS 14 days before", lambda v: num(v)), ("roas", "ROAS during", lambda v: num(v)),
                ("roas_14d_after", "ROAS 14 days after", lambda v: num(v)), ("roas_lift", "Lift", lambda v: f"{v * 100:+.0f}%" if ok(v) else "–"),
                ("spend_per_day", "Spend per day", lambda v: self.f.money(v, False)), ("purchases", "Purchases", count)])
        facts = []
        for r in rows:
            if r["n"] and r["right"] is not None:
                extra = f"; {count(r['wrong'])} {E(r['wrong_label'])}" if r.get("wrong") is not None else ""
                if ok(r.get("mroas")) and r["action"] == "Budget raises":
                    extra += f"; the extra money returned a median ROAS of {num(r['mroas'])}"
                if ok(r.get("first14")):
                    extra += f"; median ROAS in the first 14 days {num(r['first14'])}"
                gp = f" Gross profit changed by {self.f.money(r['gp'])} in the week after." if ok(r.get("gp")) else ""
                if ok(r.get("lost_late")):
                    gp += f" Pausing a median {count(r['late'])} days after the loss rule fired cost {self.f.money(r['lost_late'])}."
                facts.append(f"{E(r['action'])}: {count(r['right'])} of {count(r['n'])} worked out{extra}.{gp}")
        lifts = [r for r in sw if (r.get("roas_lift") or 0) > 0.2]
        if lifts:
            facts.append("Events that really lifted results: " + ", ".join(E(r["event"]) for r in sorted(lifts, key=lambda r: -r["roas_lift"])) + ".")
        found = "<ul class='facts'>" + "".join(f"<li>{x}</li>" for x in facts) + "</ul>" + found
        self.add("decisions", "What your past decisions taught", "When I raised, cut or paused before, what happened?",
                 "Your account's own history is the best teacher it has: two years of budget changes, pauses and launches, each "
                 "followed by what actually happened. It shows which habits make money and which quietly cost it.",
                 "We replay every change in Meta's activity log. For each one we compare the campaign's 7 days before and after, "
                 "and remove whatever the whole account did on those days, so a sale week does not get credit. A raise counts as "
                 "paid if the extra money earned at least break-even ROAS. A pause counts as late by the days between our loss "
                 "rule firing and the pause, and we add up the profit lost in between.",
                 found, ["Turn the habits that lost money into written rules (the agent proposes them in the weekly plan; you confirm them)."],
                 sure="Firm on what happened; each verdict uses Meta's claimed sales and your category margins.")

    # -------------------------------------------------- 8 spend
    def s_spend(self):
        fits = self.d.t("response_fits")
        note = (self.d.t("response_note") or [{}])[0]
        if not fits and not note:
            return
        found = table(fits, [("fit", "Model", lambda v: str(v).replace("_", " ")), ("elasticity", "Elasticity", lambda v: num(v)),
                             ("lo", "Low", lambda v: num(v)), ("hi", "High", lambda v: num(v)), ("n", "Weeks", count), ("r2", "How much it explains", pct)])
        if note.get("why_not_trusted"):
            found += f'<p class="note"><strong>Why we do not trust the curve yet.</strong> {E(note["why_not_trusted"])}</p>'
        sens = sorted(self.d.t("sensitivity"), key=lambda r: -(r.get("swing") or 0))
        if sens:
            found += "<h3>Which assumption moves profit most (last 12 months, profit after ads)</h3>" + svg_hbars(
                [(r["driver"], r.get("swing"), f"{self.f.money(r.get('low_case'))} to {self.f.money(r.get('high_case'))}") for r in sens], self.f.money)
        band = self.d.t("response_band")
        if band:
            found += "<h3>Spend more or less? It depends on two unknowns</h3>" + table(band, [
                ("elasticity", "If extra spend works this hard", lambda v: num(v, 1)), ("incrementality", "and this share of Meta's claim is real", pct),
                ("marginal_roas", "the next rupee returns", lambda v: num(v)), ("gp_per_extra_rupee", "gross profit per extra rupee", lambda v: num(v)),
                ("verdict", "so", None)])
        re_ = self.d.t("reallocation")
        if re_:
            found += "<h3>Moving spend between groups (planning scenario, not a forecast)</h3>" + table(re_, [
                ("dimension", "Split", lambda v: str(v).replace("_", " ")), ("from", "From", None), ("to", "To", None), ("share_moved", "Share moved", pct),
                ("gross_profit_change", "Gross profit change over 12 months", self.f.money)])
        top = sens[0] if sens else None
        facts = []
        if note.get("verdict"):
            facts.append(f"Verdict: <strong>{E(note['verdict'])}</strong>.")
        if top:
            n = str(top.get("note") or "")
            facts.append(f"The biggest unknown is <strong>{E(top['driver'])}</strong>: it swings a year's profit after ads by {self.f.money(top['swing'])}. "
                         f"{E(n[:1].upper() + n[1:])}{'.' if n and not n.endswith('.') else ''}")
        found = "<ul class='facts'>" + "".join(f"<li>{x}</li>" for x in facts) + "</ul>" + found
        self.add("spend", "How much to spend", "Would more budget make more money?",
                 "The most expensive mistake in ads is spending more when the next rupee earns less than it costs. Average ROAS "
                 "cannot tell you that; you need the shape of the curve: what each extra rupee brings back.",
                 "We fit weekly spend against weekly sales on a log scale, with controls for sale weeks and years (a regression). "
                 "The slope, called elasticity, says how much sales rise when spend rises 1%. Below 1 means each extra rupee "
                 "earns less than the last. We then run every plan through a range of assumptions, because the answer depends "
                 "most on one thing no report can see: how many of Meta's claimed sales would have happened anyway.",
                 found, ["Run a conversion-lift test (Meta holds out a random group that sees no ads) once tracking is fixed: it "
                         "measures the unknown directly and turns this range into one number."],
                 sure="Low on the exact optimum, by design. The direction is only as good as the lift-test assumption.")

    # -------------------------------------------------- 9 testing
    def s_testing(self):
        tb = (self.d.t("test_basics") or [{}])[0]
        tp = (self.d.t("test_plan") or [{}])[0]
        if not tb and not tp:
            return
        facts = [f"You get about <strong>{num(tb.get('purchases_per_week'), 1)}</strong> Meta purchases a week at {self.f.money(tb.get('cpa'), False)} each, on {self.f.money(tb.get('spend_per_day'), False)} a day."]
        if tp:
            facts.append(f"With {pct(tp.get('test_budget_share'))} of spend for tests ({self.f.money(tp.get('weekly_test_budget'), False)} a week) you can "
                         f"rule out {count(tp.get('concepts_per_week_to_kill_floor'))} losing ideas and confirm {count(tp.get('concepts_per_week_to_confirm_winner'))} winner a week.")
        self.add("testing", "How fast you can learn", "How many new ads can I test, and how long until I know?",
                 "A test that cannot reach a clear answer wastes money twice: the spend, and the wrong lesson. The number of "
                 "purchases you get decides how many ideas you can test at once.",
                 "From your cost per purchase and weekly volume we work out the spend each concept needs to be judged (enough "
                 "purchases, or enough spend with none to call it a loser), and how many fit in a test budget.",
                 "<ul class='facts'>" + "".join(f"<li>{x}</li>" for x in facts) + "</ul>",
                 ["Judge losers fast, on spend with no sales; confirm winners slowly, over 2 to 4 weeks of purchases."])

    # -------------------------------------------------- 10 audit and live state
    def s_audit(self):
        au = self.d.t("audit")
        lv = self.d.live.get("campaigns") or []
        sev = lambda v: {"high": "lose", "medium": "warn", "low": "flat"}.get(v, "flat")
        found = table(sorted(au, key=lambda r: -(r.get("rupees_per_month") or 0)), [
            ("area", "Area", None), ("check", "Check", None), ("finding", "Finding", None), ("severity", "Severity", raw(chip_fmt(sev))),
            ("rupees_per_month", "Rupees a month", self.f.money)])
        if lv:
            found += f"<h3>What is live right now (export to {E(str(self.d.live.get('export_covers_to', '')))})</h3>" + table(lv, [
                ("campaign", "Campaign", None), ("daily_budget", "Daily budget set", lambda v: self.f.money(v, False)),
                ("spend_per_day_last_7_days", "Spending per day (last 7 days)", lambda v: self.f.money(v, False)),
                ("bid_strategy", "Bidding", None), ("live_ads", "Live ads", lambda v: ", ".join(v) if isinstance(v, list) else str(v or "–"))])
        self.add("audit", "Account health check", "Is anything in the account set up wrong?",
                 "Some losses are not judgement calls but set-up faults: money on campaigns that lose, budgets that never spend, "
                 "settings that fight each other. They are quick to fix once found.",
                 "A fixed set of checks runs on the latest export, each sized in rupees a month so the list is ranked by what it costs you.",
                 found, sure="Firm: these read the account's own settings and results.")

    # -------------------------------------------------- 11 the agent itself
    def s_agent(self):
        cbs = self.d.t("cards_by_skill")
        filt = (self.d.t("cards_filter") or [{}])[0]
        lib = defaultdict(int)
        for r in cbs:
            src = str(r.get("source", ""))
            key = next((k for k in LIBRARY_NAMES if k in src.lower().replace(" ", "").replace("-", "")), None)
            lib[LIBRARY_NAMES.get(key, "Practitioner library")] += r.get("cards") or 0
        found = ""
        if filt:
            found += f"<p>The library holds {count(filt.get('library'))} rules; {count(filt.get('fit_brand'))} fit a brand of your size, price and market. The rest were filtered out before the agent saw them.</p>"
        if lib:
            found += table([{"lib": k, "n": v} for k, v in lib.items()], [("lib", "Library", None), ("n", "Rules matched to your account's steps", count)])
        tu = self.d.t("tuning")
        if tu:
            found += "<h3>The numbers the agent uses, and who set them</h3>" + table(tu, [("knob", "Setting", None), ("value", "Value", None),
                                                                                       ("set_by", "Set by", None), ("why", "Why", None)])
        steps = self.d.t("build_steps")
        if steps:
            found += "<h3>The steps it ran</h3>" + table(steps, [("order", "#", None), ("skill", "Step", None), ("scripts", "Analyses", None),
                                                                ("status", "Status", None), ("cards_given", "Rules given", count)])
        self.add("agent", "How the agent works on your account", "What does the agent know, and what decides its numbers?",
                 "You should be able to see why the agent says what it says: which rules it used, which numbers it applied, and "
                 "which of them came from you.",
                 "The agent runs seven steps (tracking check, analysis, creative, account audit, decisions, tests, records). "
                 "Each step gets the analyses above plus the expert rules that match it, filtered to brands like yours. Your "
                 "own rules, from the owner interview and your corrections, rank above every library rule.",
                 found, ["Answer the owner interview: every answer becomes a rule, a number or a lesson the agent uses from the next run."])

    # -------------------------------------------------- glossary
    def glossary(self) -> str:
        g = [("ROAS", "Sales per rupee of ads. ROAS 3 = ₹3 of sales for every ₹1 of ads."),
             ("Break-even ROAS", "The ROAS at which ads pay for themselves on your margins and per-order costs."),
             ("POAS", "Gross profit per rupee of ads. Above 1 means the ads made money before fixed costs."),
             ("Meta's claim", "Sales Meta says its ads caused, using each ad set's attribution setting. It misses some sales and claims some it did not cause."),
             ("Return index", "A group's share of sales divided by its share of spend. 1 = earns its share."),
             ("Like-for-like index", "An ad's sales against what the average ad earned in the same month and the same role. 1.2 = 20% better."),
             ("Regression", "A way to measure one thing's effect while holding others fixed, such as an ad's hook while holding its month and audience fixed."),
             ("Classification", "Sorting every ad into labelled kinds (angle, hook, format) so results can be compared by kind."),
             ("90% range", "Where the true value very probably sits, from re-running the analysis on resampled data."),
             ("False-discovery check", "With hundreds of comparisons, some look good by luck. This check keeps only results unlikely to be luck."),
             ("Elasticity", "How much sales rise when spend rises 1%. Below 1 = each extra rupee earns less."),
             ("Lift test", "Meta holds out a random group from your ads and compares: the only direct measure of sales the ads caused.")]
        return '<section id="glossary"><h2>Words used in this report</h2><dl>' + "".join(f"<dt>{E(a)}</dt><dd>{E(b)}</dd>" for a, b in g) + "</dl></section>"

    # -------------------------------------------------- page
    def build(self) -> str:
        for fn in (self.s_plan, self.s_data, self.s_money, self.s_customers, self.s_audiences, self.s_creative, self.s_decisions,
                   self.s_spend, self.s_testing, self.s_audit, self.s_agent):
            self.safe(fn)
        th = self.theme
        fonts = "|".join(f.replace(" ", "+") + ":wght@400;700" for f in {th["heading_font"], th["body_font"]})
        m = self.d.t("monthly")
        period = f"{m[0]['month']} to {m[-1]['month']}" if m else ""
        nav = "".join(f'<a href="#{sid}">{E(t)}</a>' for sid, t, _ in self.sections)
        notes = ("<section id='notes'><h2>Build notes</h2><ul>" + "".join(f"<li>{E(n)}</li>" for n in self.notes) + "</ul></section>") if self.notes else ""
        return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(th['name'])} · Meta analysis</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family={fonts}&display=swap" rel="stylesheet">
<style>
:root{{--accent:{th['accent']};--accent-text:{th['accent_text']};--ink:{th['ink']};--deep:{th['deep']};--paper:{th['paper']};--page:{th['page']};
--muted:{th['muted']};--line:{th['line']};--hf:'{th['heading_font']}',Georgia,serif;--bf:'{th['body_font']}',system-ui,sans-serif}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--page);color:var(--ink);font:16px/1.6 var(--bf)}}
header.cover{{background:var(--paper);border-bottom:4px solid var(--accent);padding:48px 24px 32px}}
.wrap{{max-width:1040px;margin:0 auto;padding:0 24px}}header .wrap{{padding:0}}
.brand{{font:400 44px/1.1 var(--hf);margin:0;color:var(--ink)}}.brand::before{{content:"✿";color:var(--accent);display:block;font-size:30px;margin-bottom:6px}}
.sub{{font:700 12px/1.4 var(--bf);letter-spacing:.18em;text-transform:uppercase;color:var(--deep);margin:14px 0 6px}}
.lede{{max-width:720px;margin:6px 0 0}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:28px 0 0}}
.tile{{background:var(--page);border:1px solid var(--line);border-top:3px solid var(--accent);border-radius:6px;padding:12px 14px}}
.tile span{{display:block;font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em}}.tile b{{display:block;font:400 26px/1.25 var(--hf)}}.tile small{{color:var(--muted)}}
nav{{position:sticky;top:0;z-index:5;background:var(--page);border-bottom:1px solid var(--line);overflow-x:auto;white-space:nowrap}}
nav .wrap{{display:flex;gap:4px;padding:8px 24px}}nav a{{color:var(--ink);text-decoration:none;font-size:13px;padding:6px 10px;border-radius:999px}}nav a:hover{{background:var(--paper)}}
section{{padding:44px 0 20px;border-bottom:1px solid var(--line)}}
h2{{font:400 32px/1.2 var(--hf);margin:4px 0 18px}}h3{{font:400 21px/1.3 var(--hf);margin:30px 0 8px}}h4{{font:700 12px/1.4 var(--bf);letter-spacing:.14em;text-transform:uppercase;color:var(--deep);margin:0 0 6px}}
.eyebrow{{font:700 12px/1.4 var(--bf);letter-spacing:.14em;text-transform:uppercase;color:var(--accent-text);margin:0}}
.method{{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:0 0 18px}}.method>div{{background:var(--paper);border-radius:6px;padding:14px 16px}}.method p{{margin:0}}
.found{{margin:0 0 16px}}.todo{{border-left:4px solid var(--accent);background:var(--page);padding:6px 16px 4px;margin:18px 0}}
.todo ul,.facts{{margin:6px 0 12px;padding-left:20px}}.facts li{{margin:4px 0}}
.sure{{font-size:14px;color:var(--muted)}}.note{{background:var(--paper);border-radius:6px;padding:10px 14px;font-size:15px}}.missing{{color:var(--muted);font-style:italic}}
.tw{{overflow-x:auto;margin:10px 0 16px}}table{{border-collapse:collapse;width:100%;font-size:14px}}th{{text-align:left;font-weight:700;border-bottom:2px solid var(--ink);padding:8px 10px;white-space:nowrap}}
td{{border-bottom:1px solid var(--line);padding:7px 10px;vertical-align:top}}tbody tr:hover{{background:var(--paper)}}
.chip{{display:inline-block;font-size:12px;font-weight:700;padding:2px 9px;border-radius:999px;background:var(--line);white-space:nowrap}}
.chip.win{{background:var(--accent);color:var(--ink)}}.chip.lose{{background:var(--deep);color:#fff}}.chip.warn{{background:var(--paper);color:var(--deep);border:1px solid var(--deep)}}
figure{{margin:14px 0}}.chart{{width:100%;height:auto}}figcaption{{font-size:13px;color:var(--muted)}}
.chart .grid{{stroke:var(--line);stroke-width:1}}.chart .ax{{font:11px var(--bf);fill:var(--muted)}}.chart .lab{{font:12px var(--bf);fill:var(--ink)}}.chart .val{{font:12px var(--bf);fill:var(--ink);paint-order:stroke;stroke:var(--page);stroke-width:3px}}
.chart .ref{{stroke:var(--deep);stroke-dasharray:4 3;stroke-width:1.5}}.chart .refl{{fill:var(--deep)}}
.ln{{fill:none;stroke-width:2.2}}.ln.s1{{stroke:var(--ink)}}.ln.s2{{stroke:var(--accent)}}.ln.s3{{stroke:var(--deep)}}
.sw{{display:inline-block;width:14px;height:3px;margin:0 6px 3px 0;vertical-align:middle}}.sw.s1{{background:var(--ink)}}.sw.s2{{background:var(--accent)}}.sw.s3{{background:var(--deep)}}.lg{{margin-right:16px}}
.bar{{fill:var(--muted)}}.bar.win{{fill:var(--accent)}}.bar.lose{{fill:var(--deep)}}
.ci{{stroke-width:3}}.ci.win{{stroke:var(--accent)}}.ci.lose{{stroke:var(--deep)}}.ci.flat{{stroke:var(--line)}}
.dot{{fill:var(--page);stroke-width:2}}.dot.win{{stroke:var(--accent-text)}}.dot.lose{{stroke:var(--deep)}}.dot.flat{{stroke:var(--muted)}}.dot.firm.win{{fill:var(--accent)}}.dot.firm.lose{{fill:var(--deep)}}
.ads{{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:14px}}.ad{{background:var(--paper);border-radius:6px;padding:8px;font-size:13px}}
.ad img{{width:100%;aspect-ratio:1;object-fit:cover;border-radius:4px;background:var(--line)}}.ad b{{display:block;margin:6px 0 2px;font-size:13px}}.ad small{{display:block;color:var(--muted)}}
.noimg{{aspect-ratio:1;display:grid;place-items:center;background:var(--line);border-radius:4px;color:var(--muted)}}
details.brief{{background:var(--paper);border-radius:6px;padding:4px 20px 12px}}details.brief summary{{cursor:pointer;font:400 20px/2.4 var(--hf)}}
details.brief h2{{font-size:26px}}dl{{display:grid;grid-template-columns:200px 1fr;gap:6px 18px}}dt{{font-weight:700}}dd{{margin:0}}
code{{font-size:13px;background:var(--paper);padding:1px 5px;border-radius:3px}}footer{{padding:30px 0 60px;font-size:13px;color:var(--muted)}}
@media(max-width:720px){{.method{{grid-template-columns:1fr}}.brand{{font-size:34px}}h2{{font-size:26px}}dl{{grid-template-columns:1fr}}.wrap{{padding:0 16px}}}}
@media print{{nav{{display:none}}section{{break-inside:avoid-page}}details.brief{{display:block}}}}
</style></head><body>
<header class="cover"><div class="wrap"><h1 class="brand">{E(th['name'])}</h1>
<p class="sub">Meta advertising · the full analysis · {E(period)}</p>
<p class="lede">Every analysis your media-buying agent ran on your account, your store orders and your ads, in plain words: why we ran it, what it found, and what to do. Built {date.today().strftime('%d %b %Y')} from your data; nothing in your ad account was changed.</p>
{self.headline()}</div></header>
<nav><div class="wrap">{nav}<a href="#glossary">Words</a></div></nav>
<main class="wrap">{"".join(h for _, _, h in self.sections)}{self.glossary()}{notes}</main>
<footer class="wrap">Built by your media-buying agent from {E(str(self.d.meta.get('Margin tier', '')))} margins and the data listed under "What data we used". Colours and type from your brand file ({E(th['source'])}).</footer>
</body></html>"""


def run(root: str | Path) -> Path:
    root = Path(root)
    theme = brand_theme.build(root)
    rep = Report(Data(root), theme)
    page = rep.build()
    out = root / "outputs" / "report"
    img = out / "img"
    img.mkdir(parents=True, exist_ok=True)
    for name, src in rep.images.items():
        dst = img / name
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)
    (out / "index.html").write_text(page, encoding="utf-8")
    # One file to open or send anywhere: the same page with its images built in.
    import base64
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

    def inline(m):
        f = img / m.group(1)
        if not f.exists():
            return m.group(0)
        return f'src="data:{mime.get(f.suffix.lower(), "image/jpeg")};base64,{base64.b64encode(f.read_bytes()).decode()}"'
    (out / "report_standalone.html").write_text(re.sub(r'src="img/([^"]+)"', inline, page), encoding="utf-8")
    (out / "build_notes.json").write_text(json.dumps({"sections": [s for s, _, _ in rep.sections], "notes": rep.notes,
                                                      "images": len(rep.images)}, indent=1), encoding="utf-8")
    return out / "index.html"


if __name__ == "__main__":
    p = run(sys.argv[1])
    print(p, json.loads((p.parent / "build_notes.json").read_text(encoding="utf-8")))
