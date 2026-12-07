"""Explain with AI, and the creative tagging gate (PRD-buyer-desk.md 4, 5.2 and 6; ticket T4).

Explain with AI. The numbers come from core/console/insights.py; Claude only puts them into plain sentences. One call
on the owner's Claude plan (claude -p through core/models.py's plan path: no tools, no MCP servers, API keys removed
from the call's environment), model claude-sonnet-5-5, with a compact facts payload (insights.facts, about 2 to 4k
tokens). The reply is then checked: every number in it must be one the facts hold (rounding allowed: ₹1.2L matches
120000 within 5%, 2.4× matches 2.39). A sentence with any other number is dropped; when that leaves too little, the call
is made once more with a stricter prompt that names the numbers it made up, and checked again. Answers are cached in
<root>/outputs/desk/explain_cache.json per scope, kind, section, window, goal and the facts themselves (so a new data
day, a new goal or new numbers ask again). Every call is metered on the trace (core/trace.py) and waits behind the
day's model budget (trace.budget_gate).

    POST /api/desk/explain {scope, kind: section|brief|account, section_id?, from?, to?, fresh?}      (editor)
         -> {text, sentences, model, cached, tokens_in, tokens_out, as_of, checked, dropped, retried, seconds, error?}

Creative tagging. Creative findings by angle, hook and shot need each ad's media labelled by Gemini (the creative-intel
skill's gemini_tag.py for the v1 fields and visual_tag.py for the v2 visual fields, which core/memory/derived.py loads
into main.ad_elements). The gate says how much recent spend is untagged and why, and tags the ads that can be tagged:
those that spent in the last 90 days of data, have no labels yet, and whose image or video is saved on this computer
(creative_library/media/assets). Catalogue ads show products from the feed and are not tagged; an ad whose media was
never saved needs it saved first (the creative library's read-only media calls). Nothing is downloaded here.

    GET  /api/desk/creative_tags/status       {key_present, model, tagged_ads, spending_ads, tagged_spending_ads,
                                               untagged_spending_ads, untagged_spend_share, taggable_ads, catalogue_ads,
                                               no_media_ads, est_cost_usd, needs, needs_line, window_days, running}
    POST /api/desk/creative_tags/run {limit<=40}  (owner) starts tagging in the background -> the progress below
    GET  /api/desk/creative_tags/progress     {state: idle|running|done|error, ads, ads_done, assets, assets_done, failed,
                                               started, finished, message, rebuilt}  (never cached)

The key's name is looked up the way core/knowledge/embed.py api_key() does (GEMINI_API_KEY in the environment, else the
nearest .env above the brand folder or above the code). Only yes or no leaves this module; the value never does.

Screen helpers (the Analysis screen, ui/screens/analysis.js):
    GET  /api/desk/analysis/scopes?q=         every campaign that spent in the last 365 days, newest first (the
                                              "All campaigns" search): {items: [{id, name, spend, last}], as_of}
    GET  /api/desk/analysis/examples?scope&from&to[&early=1]
                                              up to 3 ad thumbnails saved on this computer for each creative finding:
                                              {items: {finding_id: [{id, name, thumb, spend}]}}
    GET  /api/desk/creative/thumb?id=<ad id>  a saved image of that ad from the creative library (bytes)
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from core.console import api, insights
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post

MODEL = "claude-sonnet-5-5"
TIMEOUT = 90               # seconds for the whole explain call, a retry included
PROMPT_VERSION = 3         # part of the cache key: a new prompt asks again
CACHE_MAX = 300
KINDS = ("section", "brief", "account")
REL_TOL = 0.05             # ₹1.2L == 120000 ± 5%
ABS_TOL_RATIO = 0.06       # 2.4× == 2.39, 2.5× == 2.53
ABS_TOL_PCT = 1.0          # 32% == 32.4%

SYSTEM = (
    "You write crisp notes for a Meta ads media buyer. Plain English, grade 8 level. "
    "Write 2 to 4 short sentences in one paragraph: what works, what leaks money, and the next action. "
    "Use ONLY numbers in FACTS, formatted like FACTS (₹7.6k, ₹2.96L, ×, %). Never invent or compute new numbers. "
    "Call early confidence an early read; effect_week_inr is an estimate/week. "
    "Name placements, audiences and ads naturally. No headings, lists, markdown, greetings or filler.")


def _system(root: Path) -> str:
    """SYSTEM in the brand's currency: an INR brand gets it exactly as written; a USD brand is shown $7.6K and $2.9M."""
    from core.engine.currency import brand_currency, symbol
    cur = brand_currency(root)
    if cur == "INR":
        return SYSTEM
    s = symbol(cur)
    return SYSTEM.replace("(₹7.6k, ₹2.96L, ×, %)", f"({s}7.6K, {s}2.9M, ×, %; money is in {cur})")


STRICT = (
    " Your last answer used numbers that are not in FACTS: {bad}. Do not use them. Copy numbers from FACTS exactly, and "
    "where you are unsure, say it in words with no number.")

_cache_lock = threading.Lock()
_key_locks: dict[str, threading.Lock] = {}


# ------------------------------------------------------------------ the facts for one explain

def _money(ctx) -> bool:
    return not (ctx or {}).get("nomoney")


def _reduce(a: dict) -> dict:
    """insights.facts() for an analysis already made (used when the screen asks for its own window)."""
    out = {"scope": a["scope"], "scope_name": a["scope_name"], "window": a["window"], "as_of": a["as_of"],
           "goal": {"first": a["goal"]["first"], "mode_line": a["goal"]["mode_line"],
                    "floors": {k: v for k, v in a["goal"]["floors"].items() if v is not None}},
           "metric": a["metric"], "effect_unit": a["effect_unit"], "totals": a["totals"], "sections": []}
    for s in a["sections"]:
        out["sections"].append({
            "id": s["id"], "window": {"from": s["window"]["from"], "to": s["window"]["to"]}, "takeaway": s["takeaway"],
            "needs": s.get("needs"),
            "findings": [{k: f[k] for k in ("text", "value", "baseline", "share_spend", "purchases", "confidence", "direction",
                                             "effect_week_inr")} | ({"lever": f"{f['lever']['kind']} {f['lever']['name']}"} if f.get("lever") else {})
                         for f in s["findings"]],
            "top": [{"label": i["label"], "value": i["value"], "share": i["share_spend"]} for i in (s["chart"].get("items") or [])[:4]],
            "sale_split": {k: v["takeaway"] for k, v in s["sale_split"].items()} if s.get("sale_split") else None})
    return out


def build_facts(root: Path, scope: str, kind: str, section_id: str | None = None, frm=None, to=None, money: bool = True) -> dict:
    """The compact numbers Claude may phrase for one explain."""
    if kind not in KINDS:
        raise ValueError("kind must be section, brief or account")
    scope = str(scope or "account").strip()
    if kind == "account":
        scope = "account"
    if kind == "brief" and scope == "account":
        kind = "account"
    f = insights.facts(root, scope, money=money) if not (frm or to) else _reduce(insights.analyse(root, scope, frm, to, money=money))
    if kind == "section":
        sec = next((s for s in f["sections"] if s["id"] == section_id), None)
        if sec is None:
            raise ValueError(f"no section {section_id!r} in this analysis")
        f = {k: v for k, v in f.items() if k != "sections"} | {"section": sec}
    elif kind == "brief":
        b = insights.brief(root, scope, money=money)
        f = f | {"brief_lines": b["lines"],
                 "top_levers": [{k: lv.get(k) for k in ("kind", "name", "value", "effect_week_inr", "confidence")} for lv in b["top_levers"]]}
    return f


# ------------------------------------------------------------------ number check

NUM = re.compile(r"(?<![\w.])(?P<cur>₹|rs\.?\s?|inr\s?|[a-z]{0,2}\$|€|£|¥|(?:usd|eur|gbp|aed|aud|cad|sgd)\s?)?"
                 r"(?P<n>\d{1,3}(?:,\d{2,3})+|\d+)(?:\.(?P<d>\d+))?\s?"
                 r"(?P<u>lakhs?|crores?|cr\b|l\b|k\b|m\b|bn\b|b\b|%|x\b|×)?", re.I)
MULT = {"l": 1e5, "lakh": 1e5, "lakhs": 1e5, "k": 1e3, "cr": 1e7, "crore": 1e7, "crores": 1e7, "m": 1e6, "bn": 1e9,
        "b": 1e9}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LONG_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]
ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def numbers_in(text: str) -> list[dict]:
    """Every number in a text: {raw, value, unit} with lakh, crore and k applied (unit: money, ratio, pct or plain)."""
    out = []
    for m in NUM.finditer(str(text or "")):
        v = float(m.group("n").replace(",", "") + ("." + m.group("d") if m.group("d") else ""))
        u = (m.group("u") or "").lower()
        if u in MULT:
            v *= MULT[u]
        unit = "pct" if u == "%" else "ratio" if u in ("x", "×") else "money" if (m.group("cur") or u in MULT) else "plain"
        out.append({"raw": m.group(0).strip(), "value": v, "unit": unit})
    return out


def _walk(x, nums: set, texts: list, dates: set) -> None:
    if isinstance(x, bool) or x is None:
        return
    if isinstance(x, (int, float)):
        if x == x:
            nums.add(float(x))
            if -1.5 <= x <= 1.5:
                nums.add(round(float(x) * 100, 4))       # shares and gaps are fractions; the text says %
        return
    if isinstance(x, str):
        texts.append(x)
        for m in ISO.finditer(x):
            dates.add(m.group(0))
        return
    if isinstance(x, dict):
        for v in x.values():
            _walk(v, nums, texts, dates)
    elif isinstance(x, (list, tuple)):
        for v in x:
            _walk(v, nums, texts, dates)


def allowed_numbers(facts: dict) -> tuple[set, set]:
    """(numbers the facts hold, ISO dates the facts hold). Numbers inside the facts' own text count too, and so does each
    window's length in days."""
    nums, texts, dates = set(), [], set()
    _walk(facts, nums, texts, dates)
    for t in texts:
        for n in numbers_in(ISO.sub(" ", t)):
            nums.add(n["value"])
    for d in dates:
        nums.update({float(d[:4]), float(int(d[5:7])), float(int(d[8:10]))})
    for w in _windows(facts):
        try:
            nums.add(float((date.fromisoformat(w["to"]) - date.fromisoformat(w["from"])).days + 1))
        except (KeyError, TypeError, ValueError):
            pass
    return nums, dates


def _windows(x):
    if isinstance(x, dict):
        if "from" in x and "to" in x and isinstance(x.get("from"), str):
            yield x
        for v in x.values():
            yield from _windows(v)
    elif isinstance(x, list):
        for v in x:
            yield from _windows(v)


def _matches(n: dict, allowed: set) -> bool:
    v = n["value"]
    for a in allowed:
        tol = max(REL_TOL * abs(a), 1e-9)
        if n["unit"] == "ratio" or (n["unit"] == "plain" and abs(a) < 20 and not float(a).is_integer()):
            tol = max(tol, ABS_TOL_RATIO)
        elif n["unit"] == "pct":
            tol = max(tol, ABS_TOL_PCT)
        if abs(v - a) <= tol:
            return True
    return False


def _strip_dates(s: str, dates: set) -> str:
    for d in dates:
        y, m, dd = int(d[:4]), int(d[5:7]), int(d[8:10])
        for form in (d, f"{dd} {MONTHS[m - 1]} {y}", f"{dd} {LONG_MONTHS[m - 1]} {y}", f"{dd} {MONTHS[m - 1]}",
                     f"{dd} {LONG_MONTHS[m - 1]}", f"{MONTHS[m - 1]} {dd}", f"{LONG_MONTHS[m - 1]} {dd}"):
            s = re.sub(r"(?<!\d)" + re.escape(form) + r"(?!\d)", " ", s)
    return s


def sentences(text: str) -> list[str]:
    t = re.sub(r"[*_#`]+", "", str(text or ""))
    t = re.sub(r"(?m)^\s*(?:[-•]|\d+[.)])\s+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z₹\"'(])", t)
    return [p.strip() for p in parts if p.strip()]


def verify(text: str, facts: dict) -> dict:
    """Keep the sentences whose every number the facts hold. {kept, dropped: [{sentence, bad}], checked}"""
    allowed, dates = allowed_numbers(facts)
    kept, dropped, checked = [], [], 0
    for s in sentences(text):
        found = numbers_in(_strip_dates(s, dates))
        checked += len(found)
        bad = [n["raw"] for n in found if not _matches(n, allowed)]
        (dropped.append({"sentence": s, "bad": bad}) if bad else kept.append(s))
    return {"kept": kept[:6], "dropped": dropped, "checked": checked}


# ------------------------------------------------------------------ the call and its cache

def _cache_path(root: Path) -> Path:
    return Path(root) / "outputs" / "desk" / "explain_cache.json"


def _read_cache(root: Path) -> dict:
    try:
        d = json.loads(_cache_path(root).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_cache(root: Path, key: str, rec: dict) -> None:
    with _cache_lock:
        d = _read_cache(root)
        d[key] = rec
        if len(d) > CACHE_MAX:
            for k in sorted(d, key=lambda k: str(d[k].get("at") or ""))[: len(d) - CACHE_MAX]:
                d.pop(k, None)
        p = _cache_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=0), encoding="utf-8")
        tmp.replace(p)


def cache_key(scope, kind, section_id, frm, to, money, facts: dict) -> str:
    raw = json.dumps({"v": PROMPT_VERSION, "scope": scope, "kind": kind, "section": section_id, "from": frm, "to": to,
                      "money": bool(money), "goal": (facts.get("goal") or {}).get("first"), "as_of": facts.get("as_of"),
                      "facts": facts}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _compact(x):
    """Strip nulls/empty collections and round floats to 2 decimals to cut prompt tokens without losing accuracy."""
    if isinstance(x, float):
        return round(x, 2)
    if isinstance(x, dict):
        return {k: _compact(v) for k, v in x.items() if v is not None and v != "" and v != [] and v != {}}
    if isinstance(x, list):
        return [_compact(v) for v in x if v is not None]
    return x


def _prompt(facts: dict, kind: str) -> str:
    what = {"section": "this section", "brief": "this campaign", "account": "the account"}[kind]
    goal = (facts.get("goal") or {}).get("mode_line") or ""
    trimmed = facts
    if kind == "account" and isinstance(facts.get("sections"), list):
        # Keep the top 2 highest-impact findings and top 3 chart slices per section to cut input tokens ~40%.
        trimmed = {**facts, "sections": [
            {**s, "findings": (s.get("findings") or [])[:2], "top": (s.get("top") or [])[:3]}
            for s in facts["sections"]]}
    payload = _compact(trimmed)
    return (f"Explain {what}. Goal: {goal}. Metric: {facts.get('metric')}; effect unit: {facts.get('effect_unit')}.\n"
            f"FACTS:\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str))


def _call(root: Path, system: str, prompt: str, timeout: int, runner=None) -> dict:
    from core import models, trace
    import subprocess
    with trace.meter("model", "claude -p: explain", root=root, standalone_kind="button:explain", model=MODEL,
                     via="desk/explain") as m:
        box = {}

        def capture(*a, **k):            # keep claude's own usage block: cache reads count as input too
            p = (runner or subprocess.run)(*a, **k)
            box["out"] = getattr(p, "stdout", "")
            return p
        try:
            r = models._claude_plan(Path(root), MODEL, system, prompt, timeout, capture)
            try:
                tin, tout = trace.usage_tokens((json.loads(box.get("out") or "{}") or {}).get("usage"))
                if tin is not None:
                    r["tokens_in"], r["tokens_out"] = int(tin), int(tout) if tout is not None else r.get("tokens_out")
            except (ValueError, TypeError, AttributeError):
                pass
        except subprocess.TimeoutExpired:
            r = {"ok": False, "text": "", "error": f"Claude took longer than {timeout} s", "tokens_in": None, "tokens_out": None, "usd": None}
        except (OSError, ValueError, RuntimeError) as e:
            r = {"ok": False, "text": "", "error": f"{type(e).__name__}: {str(e)[:200]}", "tokens_in": None, "tokens_out": None, "usd": None}
        m.set(usd=r.get("usd"), ok=r.get("ok"), error=r.get("error"), tokens_in=r.get("tokens_in"), tokens_out=r.get("tokens_out"))
    return r


def _add(a, b):
    return None if a is None and b is None else (a or 0) + (b or 0)


def explain(root: Path, scope: str = "account", kind: str = "account", section_id: str | None = None, frm=None, to=None,
            money: bool = True, fresh: bool = False, runner=None) -> dict:
    root = Path(root)
    frm, to = insights._date_ok(frm), insights._date_ok(to)
    scope = insights._scope_ok(scope)
    if kind == "brief" and scope == "account":
        kind = "account"
    if kind == "account":
        scope = "account"
    facts = build_facts(root, scope, kind, section_id, frm, to, money)
    key = cache_key(scope, kind, section_id, frm, to, money, facts)
    with _cache_lock:
        lk = _key_locks.setdefault(key, threading.Lock())
    with lk:                                   # two clicks on the same card make one call
        if not fresh:
            hit = _read_cache(root).get(key)
            if hit and hit.get("text"):
                return {**hit, "cached": True}
        from core import trace
        gate = trace.budget_gate(root, "Explain with AI")
        if gate:
            raise ValueError(gate["error"])
        t0 = time.time()
        prompt = _prompt(facts, kind)
        system = _system(root)
        r = _call(root, system, prompt, TIMEOUT, runner)
        tin, tout = r.get("tokens_in"), r.get("tokens_out")
        if not r.get("ok"):
            return {"text": "", "sentences": [], "model": MODEL, "cached": False, "tokens_in": tin, "tokens_out": tout,
                    "as_of": facts.get("as_of"), "checked": 0, "dropped": 0, "retried": False,
                    "seconds": round(time.time() - t0, 1), "error": r.get("error") or "Claude did not answer"}
        v = verify(r["text"], facts)
        retried = False
        left = TIMEOUT - (time.time() - t0)
        if v["dropped"] and (len(v["kept"]) < 3 or len(v["dropped"]) > len(v["kept"])) and left > 25:
            bad = sorted({b for d in v["dropped"] for b in d["bad"]})[:12]
            r2 = _call(root, system + STRICT.format(bad=", ".join(bad)), prompt, int(left), runner)
            tin, tout = _add(tin, r2.get("tokens_in")), _add(tout, r2.get("tokens_out"))
            if r2.get("ok"):
                v2 = verify(r2["text"], facts)
                retried = True
                if len(v2["kept"]) >= len(v["kept"]):
                    v = v2
        rec = {"text": " ".join(v["kept"]), "sentences": v["kept"], "model": MODEL, "tokens_in": tin, "tokens_out": tout,
               "as_of": facts.get("as_of"), "checked": v["checked"], "dropped": len(v["dropped"]),
               "dropped_numbers": sorted({b for d in v["dropped"] for b in d["bad"]})[:12], "retried": retried,
               "seconds": round(time.time() - t0, 1), "at": datetime.now().isoformat(timespec="seconds"),
               "scope": scope, "kind": kind, "section_id": section_id}
        if not rec["text"]:
            rec["error"] = "Every sentence used a number that is not in the data, so none is shown. Try again."
            return {**rec, "cached": False}
        _write_cache(root, key, rec)
        return {**rec, "cached": False}


@route_post("desk/explain", role="editor")
def _route_explain(root, body, ctx):
    b = body or {}
    kind = str(b.get("kind") or ("section" if b.get("section_id") else "account"))
    return explain(root, b.get("scope") or "account", kind, b.get("section_id"), b.get("from"), b.get("to"),
                   money=_money(ctx), fresh=bool(b.get("fresh")))


# ------------------------------------------------------------------ creative tagging: status

TAG_DAYS = 90
MAX_RUN = 40
PRICE_IN, PRICE_OUT = 0.30, 2.50          # US$ per million tokens, Gemini Flash (an estimate; tuning can override)
DEFAULT_TOKENS = {"image": (2200, 400), "video": (15000, 500)}
SKILL = Path(__file__).resolve().parents[2] / "agents" / "d2c-meta-media-buyer" / "skills" / "creative-intel" / "scripts"
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
VID_EXT = (".mp4", ".mov", ".webm", ".m4v")

JOB = {"state": "idle", "ads": 0, "ads_done": 0, "assets": 0, "assets_done": 0, "failed": [], "started": None,
       "finished": None, "message": None, "rebuilt": None}
_job_lock = threading.Lock()


def gemini_key(root: Path) -> str | None:
    """The key itself, for the tagger only (never returned by a route, never logged)."""
    try:
        from core.knowledge import embed
    except Exception:
        return None
    return embed.api_key(Path(root)) or embed.api_key()


def _assets_dir(root: Path) -> Path:
    return Path(root) / "creative_library" / "media" / "assets"


def _asset_files(root: Path) -> dict[str, Path]:
    d = _assets_dir(root)
    if not d.is_dir():
        return {}
    return {p.stem: p for p in d.iterdir() if p.suffix.lower() in IMG_EXT + VID_EXT and not p.name.endswith(".avif.png")}


def _manifest(root: Path) -> dict[str, dict]:
    """ad -> its saved files: the creative library's manifest, plus media/ad_media.csv for ads the nightly pull has
    mapped since (core/connect/meta_structure.py; same local_files column)."""
    import pandas as pd
    out: dict[str, dict] = {}
    for name in ("media/ad_media.csv", "manifest.csv"):          # the manifest wins where both hold an ad
        p = Path(root) / "creative_library" / name
        if not p.is_file():
            continue
        try:
            m = pd.read_csv(p, dtype=str)
        except (OSError, ValueError):
            continue
        out.update({str(r["ad_id"]): r for r in m.to_dict("records") if r.get("ad_id")})
    return out


def _stems(v) -> list[str]:
    return [Path(x).stem for x in str(v).split("|") if x and x != "nan"] if isinstance(v, str) else []


def _media_for(ad: dict, man: dict, files: dict) -> list[str]:
    """The asset stems behind one ad that are saved on this computer (as core/memory/derived.py maps them)."""
    r = man.get(str(ad["ad_id"])) or {}
    stems = [s for s in _stems(r.get("local_files")) + _stems(r.get("poster_files")) if not s.startswith("dpa_preview_")]
    stems += [x for x in re.split(r"[;,|\s]+", str(ad.get("video_ids") or "")) if x and x != "None"]
    if ad.get("asset_id"):
        stems.append(str(ad["asset_id"]))
    out = []
    for s in stems:
        if s in files and s not in out and not s.endswith("_picture"):
            out.append(s)
    return out


def _recent_ads(root: Path) -> list[dict]:
    """Ads that spent in the last TAG_DAYS data days, with their format, labels and media ids."""
    con = api._ro(root)
    try:
        last = insights._last_date(con)
        if not last:
            return []
        frm = str(date.fromisoformat(last) - timedelta(days=TAG_DAYS - 1))
        ecols = insights._cols(con, "main", "ad_elements")
        ccols = insights._cols(con, "main", "meta_creatives")
        el = ("e.el_angle" if "el_angle" in ecols else "NULL") + " AS el_angle, " + ("e.asset_id" if "asset_id" in ecols else "NULL") + " AS asset_id"
        cr = (("c.format" if "format" in ccols else "NULL") + " AS format, "
              + ("c.video_ids" if "video_ids" in ccols else "NULL") + " AS video_ids")
        join_e = "LEFT JOIN main.ad_elements e ON CAST(e.ad_id AS VARCHAR) = s.ad_id" if ecols else ""
        join_c = "LEFT JOIN main.meta_creatives c ON CAST(c.ad_id AS VARCHAR) = s.ad_id" if ccols else ""
        if not ecols:
            el = "NULL AS el_angle, NULL AS asset_id"
        if not ccols:
            cr = "NULL AS format, NULL AS video_ids"
        sql = (f"WITH s AS (SELECT CAST(entity_id AS VARCHAR) ad_id, any_value(entity_name) AS name, sum(spend) AS spend "
               f"FROM main.meta_daily_insights WHERE level = 'ad' AND date >= ? GROUP BY 1 HAVING sum(spend) > 0) "
               f"SELECT s.ad_id, s.name, s.spend, {el}, {cr} FROM s {join_e} {join_c} ORDER BY s.spend DESC")
        rows = con.execute(sql, [frm]).df().drop_duplicates("ad_id").to_dict("records")
    finally:
        con.close()
    return [{k: (None if isinstance(v, float) and v != v else v) for k, v in r.items()} for r in rows]


def _usage_tokens(root: Path, files: dict) -> dict:
    """Average Gemini tokens per image and per video from the tagger's own usage log."""
    acc = {"image": [0, 0, 0], "video": [0, 0, 0]}
    p = Path(root) / "creative_library" / "tags" / "usage.jsonl"
    try:
        for line in p.read_text(encoding="utf-8").splitlines()[-500:]:
            j = json.loads(line)
            f = files.get(str(j.get("asset")))
            kind = "video" if f is not None and f.suffix.lower() in VID_EXT else "image"
            if isinstance(j.get("in"), (int, float)) and isinstance(j.get("out"), (int, float)):
                acc[kind][0] += j["in"]
                acc[kind][1] += j["out"]
                acc[kind][2] += 1
    except (OSError, ValueError):
        pass
    return {k: ((a / n, b / n) if n else DEFAULT_TOKENS[k]) for k, (a, b, n) in acc.items()}


def _plan(root: Path) -> dict:
    root = Path(root)
    ads = _recent_ads(root)
    files, man = _asset_files(root), _manifest(root)
    tot = sum(a["spend"] or 0 for a in ads)
    tagged = [a for a in ads if a.get("el_angle")]
    untagged = [a for a in ads if not a.get("el_angle")]
    taggable, cat, nomedia = [], [], []
    for a in untagged:
        if str(a.get("format") or "") == "catalog_dpa":
            cat.append(a)
            continue
        m = _media_for(a, man, files)
        (taggable.append({**a, "assets": m}) if m else nomedia.append(a))
    return {"ads": ads, "tot": tot, "tagged": tagged, "untagged": untagged, "taggable": taggable, "catalogue": cat,
            "no_media": nomedia, "files": files}


def _model(root: Path) -> str:
    try:
        return str(api.tuning(root).get("creative.gemini_model") or "gemini-flash-latest")
    except Exception:
        return "gemini-flash-latest"


def status(root: Path, *, has_key: bool | None = None) -> dict:
    root = Path(root)
    key = bool(has_key) if has_key is not None else insights.gemini_key_present(root)
    pl = _plan(root)
    con = api._ro(root)
    try:
        all_tagged = (con.execute("SELECT count(*) FROM main.ad_elements WHERE el_angle IS NOT NULL").fetchone()[0]
                      if "el_angle" in insights._cols(con, "main", "ad_elements") else 0)
    finally:
        con.close()
    toks = _usage_tokens(root, pl["files"])
    est = 0.0
    tags1, tags2 = root / "creative_library" / "tags", root / "creative_library" / "tags_v2"
    for a in pl["taggable"][:MAX_RUN]:
        for s in a["assets"]:
            if (tags1 / f"{s}.json").exists() and (tags2 / f"{s}.json").exists():
                continue                                               # labelled once already: never asked again
            kind = "video" if pl["files"][s].suffix.lower() in VID_EXT else "image"
            tin, tout = toks[kind]
            est += 2 * (tin * PRICE_IN + tout * PRICE_OUT) / 1e6       # two calls an asset: v1 fields and visual fields
    share = (sum(a["spend"] or 0 for a in pl["untagged"]) / pl["tot"]) if pl["tot"] else 0.0
    if not key:
        needs, line = "key", "Tagging needs a Gemini key: add GEMINI_API_KEY to the brand's .env."
    elif not SKILL.joinpath("gemini_tag.py").is_file():
        needs, line = "tagger", "Tagging needs the creative-intel skill's tagger, which is not in this pack."
    elif pl["taggable"]:
        needs, line = None, f"{len(pl['taggable'])} ads can be tagged now."
    elif pl["no_media"]:
        needs, line = "media", (f"Tagging needs the ads' images or videos saved on this computer: {len(pl['no_media'])} "
                                "recent ads have none yet.")
    else:
        needs, line = "nothing", "Every recent ad that can be tagged is tagged."
    with _job_lock:
        running = JOB["state"] == "running"
    return {"key_present": bool(key), "model": _model(root), "window_days": TAG_DAYS, "tagged_ads": int(all_tagged),
            "spending_ads": len(pl["ads"]), "tagged_spending_ads": len(pl["tagged"]),
            "untagged_spending_ads": len(pl["untagged"]), "untagged_spend_share": round(share, 3),
            "taggable_ads": len(pl["taggable"]), "catalogue_ads": len(pl["catalogue"]), "no_media_ads": len(pl["no_media"]),
            "est_cost_usd": round(est, 2), "est_for_ads": min(len(pl["taggable"]), MAX_RUN), "needs": needs,
            "needs_line": line, "running": running}


# ------------------------------------------------------------------ creative tagging: the run

def _load(name: str, path: Path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    keep = list(sys.path)            # visual_tag.py puts its own folders first on sys.path: undo that for the server
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.path[:] = keep
    return mod


def _taggers():
    """(gemini_tag, visual_tag) from the creative-intel skill. visual_tag imports gemini_tag by that name."""
    g = _load("gemini_tag", SKILL / "gemini_tag.py")
    v = _load("visual_tag", SKILL / "visual_tag.py")
    return g, v


def _rebuild_elements(root: Path, tries: int = 12) -> dict:
    """main.ad_elements again from the label files (core/memory/derived.py), waiting for readers to let go."""
    from core.memory import derived, warehouse
    last = None
    for i in range(tries):
        try:
            con = warehouse.connect(Path(root) / "warehouse.duckdb")
        except Exception as e:
            last = e
            time.sleep(0.5 + i * 0.5)
            continue
        try:
            el = derived.ad_elements(con, Path(root).resolve())
            if el.empty:
                return {"ok": False, "error": "no creatives to label"}
            n = derived._replace(con, "ad_elements", el)
            return {"ok": True, "rows": int(n or len(el)), "labelled": int(el["asset_id"].notna().sum())}
        finally:
            con.close()
    return {"ok": False, "error": f"the warehouse stayed busy: {type(last).__name__}"}


def _set(**kw):
    with _job_lock:
        JOB.update(kw)


def _work(root: Path, todo: list[dict], key: str, model: str, label_v1=None, label_v2=None, rebuild=None) -> None:
    from core import trace
    try:
        if label_v1 is None or label_v2 is None:
            G, V = _taggers()
            g = G.Gemini(key, model)
            schema1, brand = G.schema(G.categories(root)), G.brand_context(root)
            eng = V.GeminiEngine(key, model)
            label_v1 = label_v1 or (lambda p: G.tag_one(g, p, schema1, brand))
            label_v2 = label_v2 or eng.label
        files = _asset_files(root)
        tags1, tags2 = root / "creative_library" / "tags", root / "creative_library" / "tags_v2"
        tags1.mkdir(parents=True, exist_ok=True)
        tags2.mkdir(parents=True, exist_ok=True)
        with trace.run(root, "button:creative_tags", {"ads": len(todo), "model": model}) as t:
            for ad in todo:
                for s in ad["assets"]:
                    p = files.get(s)
                    if p is None:
                        continue
                    t0 = time.time()
                    try:
                        if not (tags1 / f"{s}.json").exists():
                            with trace.meter("model", "gemini: creative labels", root=root, model=model, via="desk/creative_tags") as m:
                                tags, usage = label_v1(p)
                                tags["_model"] = model
                                m.set(ok=True, tokens_in=(usage or {}).get("promptTokenCount"),
                                      tokens_out=(usage or {}).get("candidatesTokenCount"))
                            (tags1 / f"{s}.json").write_text(json.dumps(tags, indent=1, ensure_ascii=False), encoding="utf-8")
                            with (tags1 / "usage.jsonl").open("a", encoding="utf-8") as fh:
                                fh.write(json.dumps({"asset": s, "model": model, "in": (usage or {}).get("promptTokenCount"),
                                                     "out": (usage or {}).get("candidatesTokenCount"), "secs": round(time.time() - t0)}) + "\n")
                        if not (tags2 / f"{s}.json").exists():
                            with trace.meter("model", "gemini: visual labels", root=root, model=model, via="desk/creative_tags") as m:
                                vt = label_v2(p)
                                m.set(ok=True)
                            vt.update({"_asset": s, "_engine": "gemini", "_model": model})
                            (tags2 / f"{s}.json").write_text(json.dumps(vt, indent=1, ensure_ascii=False), encoding="utf-8")
                    except Exception as e:
                        with _job_lock:
                            JOB["failed"].append({"ad": ad["ad_id"], "asset": s, "error": f"{type(e).__name__}: {str(e)[:160]}"})
                    with _job_lock:
                        JOB["assets_done"] += 1
                with _job_lock:
                    JOB["ads_done"] += 1
            _set(message="Updating the creative labels…")
            rb = (rebuild or _rebuild_elements)(root)
            t.step("rebuild ad_elements", rb, ok=bool(rb.get("ok")))
            insights.clear_cache()
            with _job_lock:
                nf = len(JOB["failed"])
            t.outcome("done" if rb.get("ok") and not nf else "partial", f"{len(todo)} ads, {nf} failed")
        _set(state="done" if rb.get("ok") else "error", rebuilt=rb, finished=datetime.now().isoformat(timespec="seconds"),
             message=(f"Tagged {len(todo) - len({f['ad'] for f in JOB['failed']})} of {len(todo)} ads." if rb.get("ok")
                      else "Labels saved, but the creative table could not be updated: " + str(rb.get("error"))))
    except Exception as e:
        _set(state="error", finished=datetime.now().isoformat(timespec="seconds"), message=f"{type(e).__name__}: {str(e)[:200]}")


def run(root: Path, limit: int = 20, by: str = "owner", background: bool = True, **hooks) -> dict:
    root = Path(root)
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit must be a number from 1 to 40") from None
    if not 1 <= limit <= MAX_RUN:
        raise ValueError("limit must be a number from 1 to 40")
    with _job_lock:
        if JOB["state"] == "running":
            return dict(JOB, failed=list(JOB["failed"]))
    key = hooks.pop("key", None) or gemini_key(root)
    if not key:
        raise ValueError("Tagging needs a Gemini key: add GEMINI_API_KEY to the brand's .env.")
    if not hooks and not SKILL.joinpath("gemini_tag.py").is_file():
        raise ValueError("Tagging needs the creative-intel skill's tagger, which is not in this pack.")
    pl = _plan(root)
    todo = pl["taggable"][:limit]
    if not todo:
        raise ValueError(status(root, has_key=bool(key))["needs_line"])
    with _job_lock:
        JOB.update(state="running", ads=len(todo), ads_done=0, assets=sum(len(a["assets"]) for a in todo), assets_done=0,
                   failed=[], started=datetime.now().isoformat(timespec="seconds"), finished=None, rebuilt=None, by=by,
                   message=f"Tagging {len(todo)} ads…")
    args = (root, todo, key, _model(root), hooks.get("label_v1"), hooks.get("label_v2"), hooks.get("rebuild"))
    if background:
        threading.Thread(target=_work, args=args, daemon=True, name="creative-tags").start()
    else:
        _work(*args)
    return progress()


def progress() -> dict:
    with _job_lock:
        out = {k: v for k, v in JOB.items() if k != "by"}
        out["failed"] = list(JOB["failed"])[:20]
    return out


@route_get("desk/creative_tags/status")
def _route_status(root, q, ctx):
    return status(root)


@route_post("desk/creative_tags/run", role="owner", write=True)
def _route_run(root, body, ctx):
    return run(root, (body or {}).get("limit", 20), by=(ctx or {}).get("by") or "owner")


@route_get("desk/creative_tags/progress")
def _route_progress(root, q, ctx):
    return progress()


_route_progress.nocache = True
_route_status.nocache = True


# ------------------------------------------------------------------ the Analysis screen's helpers

@route_get("desk/analysis/scopes")
def _route_scopes(root, q, ctx):
    qq = str((q or {}).get("q") or "").strip().lower()
    con = api._ro(root)
    try:
        last = insights._last_date(con)
        if not last:
            return {"items": [], "as_of": None}
        frm = str(date.fromisoformat(last) - timedelta(days=364))
        rows = con.execute("SELECT CAST(entity_id AS VARCHAR) id, arg_max(entity_name, date) AS name, sum(spend) AS spend, "
                           "max(CASE WHEN spend > 0 THEN date END) AS last FROM main.meta_daily_insights WHERE level = 'campaign' "
                           "AND date >= ? GROUP BY 1 HAVING sum(spend) > 0 ORDER BY last DESC, spend DESC", [frm]).fetchall()
    finally:
        con.close()
    items = [{"id": r[0], "name": r[1] or r[0], "spend": round(r[2] or 0), "last": str(r[3])[:10] if r[3] else None}
             for r in rows if not qq or qq in str(r[1] or "").lower() or qq in r[0]]
    return {"items": items[:300], "as_of": last}


THUMB_DIR = ("outputs", "report", "img")      # launch.py serves these at desk/launch/thumb


def _thumb_file(root: Path, ad: str, row: dict | None = None, man: dict | None = None, files: dict | None = None) -> tuple[str, Path] | None:
    """('launch'|'library', file) for a saved image of one ad: a report image first, then a poster, a catalogue preview
    or the image itself from the creative library."""
    for ext in IMG_EXT:
        p = Path(root, *THUMB_DIR, ad + ext)
        if p.is_file():
            return "launch", p
    man = _manifest(root) if man is None else man
    files = _asset_files(root) if files is None else files
    lib = Path(root) / "creative_library"
    r = man.get(ad) or {}
    for col in ("poster_files", "dpa_preview_files", "local_files"):
        for x in str(r.get(col) or "").split("|"):
            if x and x != "nan" and Path(x).suffix.lower() in IMG_EXT and (lib / x).is_file():
                return "library", lib / x
    ids = re.split(r"[;,|\s]+", str((row or {}).get("video_ids") or "")) + [str((row or {}).get("asset_id") or "")]
    for i in ids:
        if not i or i == "None":
            continue
        for stem in (i + "_picture", i):
            p = files.get(stem)
            if p is not None and p.suffix.lower() in IMG_EXT:
                return "library", p
    return None


def _thumb_url(kind: str, ad: str) -> str:
    return f"/api/desk/launch/thumb?id={ad}" if kind == "launch" else f"/api/desk/creative/thumb?id={ad}"


@route_get("desk/creative/thumb")
def _route_thumb(root, q, ctx):
    ad = str((q or {}).get("id") or "")
    if not ad.isdigit():
        raise ValueError("bad id")
    row = None
    con = api._ro(root)
    try:
        ecols = insights._cols(con, "main", "ad_elements")
        ccols = insights._cols(con, "main", "meta_creatives")
        row = {"video_ids": (con.execute("SELECT any_value(video_ids) FROM main.meta_creatives WHERE CAST(ad_id AS VARCHAR) = ?", [ad]).fetchone()[0]
                             if "video_ids" in ccols else None),
               "asset_id": (con.execute("SELECT any_value(asset_id) FROM main.ad_elements WHERE CAST(ad_id AS VARCHAR) = ?", [ad]).fetchone()[0]
                            if "asset_id" in ecols else None)}
    finally:
        con.close()
    hit = _thumb_file(Path(root), ad, row)
    if hit is None:
        raise ValueError("no saved image")
    p = hit[1]
    typ = {".png": "image/png", ".webp": "image/webp"}.get(p.suffix.lower(), "image/jpeg")
    return (p.read_bytes(), typ, p.name)


def _slice_of(key: str):
    """A creatives finding's key -> (column, value) to pick its ads: ad, el_*, format or length."""
    if key.startswith("ad:"):
        return "ad", key[3:]
    if key.startswith("el_") and "=" in key:
        col, val = key.split("=", 1)
        return col, val
    if key in insights.FORMAT:
        return "format", key
    return "length", key


@route_get("desk/analysis/examples")
def _route_examples(root, q, ctx):
    q = q or {}
    a = insights.analyse(root, q.get("scope") or "account", q.get("from"), q.get("to"),
                         include_early=str(q.get("early") or "") in ("1", "true", "yes"), money=_money(ctx))
    sec = next((s for s in a["sections"] if s["id"] == "creatives"), None)
    if not sec or not sec["findings"]:
        return {"items": {}}
    cid = None if a["scope"] == "account" else a["scope"]
    con = api._ro(root)
    try:
        ecols = insights._cols(con, "main", "ad_elements")
        ccols = insights._cols(con, "main", "meta_creatives")
        want = [c for c in insights.ELEMENTS if c in ecols] + (["asset_id"] if "asset_id" in ecols else [])
        sel = ", ".join(f"e.{c}" for c in want) or "NULL AS el_angle"
        sql = ("WITH s AS (SELECT CAST(entity_id AS VARCHAR) ad_id, any_value(entity_name) AS name, sum(spend) AS spend "
               "FROM main.meta_daily_insights WHERE level = 'ad' AND date BETWEEN ? AND ? "
               + ("AND CAST(campaign_id AS VARCHAR) = ? " if cid else "") + "GROUP BY 1 HAVING sum(spend) > 0) "
               f"SELECT s.*, {sel}, " + ("c.format, c.video_lengths_s, c.video_ids" if ccols else "NULL format, NULL video_lengths_s, NULL video_ids")
               + " FROM s " + ("LEFT JOIN main.ad_elements e ON CAST(e.ad_id AS VARCHAR) = s.ad_id " if ecols else "")
               + ("LEFT JOIN main.meta_creatives c ON CAST(c.ad_id AS VARCHAR) = s.ad_id " if ccols else "") + "ORDER BY s.spend DESC")
        args = [sec["window"]["from"], sec["window"]["to"]] + ([cid] if cid else [])
        df = con.execute(sql, args).df().drop_duplicates("ad_id")
    finally:
        con.close()
    if df.empty:
        return {"items": {}}
    df["format"] = df["format"].fillna("unknown")
    df["length"] = [(insights._length_bucket(v) if f == "video" else None)
                    for v, f in zip(df["video_lengths_s"], df["format"])]
    man, files = _manifest(Path(root)), _asset_files(Path(root))
    rows = {r["ad_id"]: r for r in df.to_dict("records")}
    out = {}
    for f in sec["findings"]:
        col, val = _slice_of(f["id"].split(":", 1)[1])
        if col == "ad":
            ids = [val] if val in rows else []
        elif col == "length":
            ids = [i for i, r in rows.items() if r.get("length") == val]
        elif col == "format":
            ids = [i for i, r in rows.items() if r.get("format") == val]
        else:
            ids = [i for i, r in rows.items() if col in r and r.get("el_angle") is not None
                   and str(r.get(col) if r.get(col) is not None else "none") == val]
        got = []
        for i in ids:
            t = _thumb_file(Path(root), i, rows[i], man, files)
            if t:
                got.append({"id": i, "name": rows[i]["name"], "thumb": _thumb_url(t[0], i), "spend": round(rows[i]["spend"] or 0)})
            if len(got) >= 3:
                break
        if got:
            out[f["id"]] = got
    return {"items": out}
