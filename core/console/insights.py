"""The desk's insights engine (PRD-buyer-desk.md 5.1, 5.2): which campaigns are live, and what works inside a campaign
or the whole account, as deterministic findings ranked by the buyer's goal. Numbers come from here; words around them
are fixed templates (AI may rephrase them later from facts(), never add a number).

    campaign_sets(root)                         {"live", "not_delivering", "non_sales", "as_of", "status_source", "status_as_of"}
    analyse(root, scope, frm, to, goal)         {"scope", "scope_name", "window", "goal", "as_of", "metric", "totals", "sections"}
    brief(root, campaign_id)                    {"campaign", "lines", "top_levers", "as_of"}
    facts(root, scope)                          the compact numbers an LLM may phrase (core/console/explain.py)

    GET /api/desk/campaigns                     campaign_sets
    GET /api/desk/analysis?scope=account|<campaign id>&from&to[&early=1]
    GET /api/desk/brief?id=<campaign id>

Live campaigns. A campaign is live when Meta has it ACTIVE, with at least one ACTIVE ad set and ad, and it spent in the
last 7 days of data (counted back from the newest day in meta_daily_insights, not the wall clock). Status comes from
<root>/outputs/console/live_status.json (a fresh read of what is switched on, core/connect/meta_mcp.py) when that file
is newer than the structure tables (raw.meta_campaigns|adsets|ads, a snapshot from the last full pull). Without it the
structure tables are used, with two corrections for their age: a campaign they do not know that spent in the last 2
data days counts as live (new since the snapshot; status "unknown"), and one they call ACTIVE that has not spent in
the last 3 data days is "not delivering". Live campaigns whose objective is not a sales objective go to non_sales.

Windows. The default window is the last 30 days of data. Sections that need more history say so in their own window:
audiences, structure, budget, creatives and copy look back up to 365 days; age and gender, regions and devices use
the whole months Meta reports that overlap the window.

The goal metric (goal_prefs.get(root)["first"]):
    gp_after_ads   POAS: gross profit per rupee of ad spend (Meta revenue x the store's gross margin by day, as on the
                   Profit screen: api._gp_ratio / api._with_gp). ROAS when the store has no gross profit yet.
    revenue        ROAS, with effects counted in revenue
    roas           ROAS
    new_customers  cost per purchase (Meta does not report new customers per slice; purchases are the nearest)

Effects. effect_week_inr is an estimate, not a forecast, in rupees a week of the goal's unit (gross profit for POAS,
revenue for ROAS, ad spend saved for cost per purchase). For a slice worse than its baseline it is half of what its
weekly spend would earn at the baseline instead (half, because moved money rarely keeps the baseline's efficiency).
For a slice better than its baseline it is what one budget step (the max_budget_step_pct floor) of its weekly spend
would add at its own edge over the baseline. Findings are ranked by the size of this effect.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from core.console import api, goal_prefs, manager
from core.console.desk_routes import get as route_get
from core.engine import currency as _cur

SALES_OBJECTIVES = {"OUTCOME_SALES", "CONVERSIONS", "PRODUCT_CATALOG_SALES"}
LIVE_DAYS = 7          # live: spent in the last 7 data days (fresh status)
STALE_LIVE_DAYS = 3    # structure tables only: ACTIVE but no spend in 3 data days -> not delivering
NEW_DAYS = 2           # structure tables only: unknown to them but spent in the last 2 data days -> live (new)
WINDOW_DAYS = 30
LONG_DAYS = 365
MAX_FINDINGS = 3
MIN_SHARE = 0.02       # a slice under 2% of the section's spend never becomes a finding (it stays in the table)
CONSERVATIVE = 0.5     # share of a bad slice's gap counted as recoverable
HELD_TOLERANCE = 0.10  # a budget step "held" when net ROAS fell less than this (budget_summary.json knobs)

CONFIDENCE_RULE = (
    "Strong: at least 30 purchases in the slice, at least 3 times the account's cost per purchase in spend, and a gap "
    "of 20% or more from the baseline. Likely: at least 10 purchases and a gap of 15% or more. Anything else is early. "
    "For a slice that buys worse than its baseline, the purchase count is the larger of its purchases and the purchases "
    "its spend would have bought at the baseline's cost per purchase, so a big spender with no sales is not hidden. "
    "Budget steps count clean budget changes instead of purchases: strong with 8 or more and a held share at least 20 "
    "points from even, likely with 4 or more and 15 points. Early findings are hidden unless asked for; they stay in "
    "the detail table.")

SUMS = ("spend", "impressions", "link_clicks", "purchases", "purchase_value")
CONF_RANK = {"strong": 0, "likely": 1, "early": 2}
PLATFORM = {"facebook": "Facebook", "instagram": "Instagram", "audience_network": "Audience Network",
            "messenger": "Messenger", "threads": "Threads", "whatsapp": "WhatsApp"}
DEVICE = {"desktop": "Computers", "mobile_web": "Mobile web", "mobile_app": "Mobile app", "android_smartphone": "Android phones",
          "iphone": "iPhones", "ipad": "iPads", "android_tablet": "Android tablets", "other": "Other devices",
          "unknown": "Unknown device"}
GENDER = {"female": "Women", "male": "Men", "unknown": "Unknown gender"}
FORMAT = {"single_image": "Image", "video": "Video", "carousel": "Carousel", "catalog_dpa": "Catalogue",
          "dynamic_creative": "Dynamic creative", "unknown": "Unknown format"}
ELEMENTS = {"el_angle": "Angle", "el_hook_type": "Hook", "el_talent": "Talent", "el_v2_shot_type": "Shot",
            "el_offer_type": "Offer", "el_production": "Production", "el_length_bucket": "Length"}
BANDS = ["cut", "+0-10%", "+10-20%", "+20-30%", "+30-50%", "+50-100%", "over +100%"]
BAND_TOP = {"+0-10%": 10, "+10-20%": 20, "+20-30%": 30, "+30-50%": 50, "+50-100%": 100, "over +100%": 1000}

_cache: OrderedDict = OrderedDict()
_lock = threading.Lock()
CACHE_MAX = 64


# ------------------------------------------------------------------ small helpers

def _f(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if f != f else f


def _r(v, nd=2):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return round(f, nd) if nd else int(round(f))


def _q(con, sql: str, args=()) -> pd.DataFrame:
    return manager._q(con, sql, args)


def _day(d, n: int = 0) -> str:
    return str(date.fromisoformat(str(d)[:10]) + timedelta(days=n))


def _ndays(frm: str, to: str) -> int:
    return (date.fromisoformat(to) - date.fromisoformat(frm)).days + 1


def _cols(con, schema: str, table: str) -> set:
    try:
        return {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=? AND table_name=?",
                                          [schema, table]).fetchall()}
    except Exception:
        return set()


def _sel(cols: set, want: dict) -> str:
    """SELECT list for the columns a table has (NULL for the ones it lacks): {alias: column or SQL using it}."""
    out = []
    for alias, (col, expr) in want.items():
        out.append(f"{expr if col in cols else 'NULL'} AS {alias}")
    return ", ".join(out)


def _x(v) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s or "0"


def _inr(v) -> str:
    v = _f(v)
    if not _cur.is_inr():   # another currency: its own symbol and units ($1.2M); INR below exactly as always
        return _cur.money(v)
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 100000:
        return f"{sign}₹{a / 100000:.2f}".rstrip("0").rstrip(".") + "L"
    if a >= 1000:
        return f"{sign}₹{a / 1000:.1f}k".replace(".0k", "k")
    return f"{sign}₹{a:,.0f}"


def _pct(share: float) -> str:
    p = share * 100
    return "under 1%" if 0 < p < 1 else f"{p:.0f}%"


def _mtxt(v, metric: str) -> str:
    if metric == "cpa":
        return "no purchases" if v is None else f"{_inr(v)} a purchase"
    if v is None:
        return "no sales"
    return f"POAS {_x(v)}" if metric == "poas" else f"{_x(v)}× ROAS"


def _label(s: str) -> str:
    s = str(s if s is not None else "unknown").replace("_", " ").strip()
    return (s[:1].upper() + s[1:]) if s else "Unknown"


def _last_date(con) -> str | None:
    d = con.execute("SELECT max(date) FROM main.meta_daily_insights").fetchone()[0]
    return str(d)[:10] if d is not None else None


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _static.clear()


_static: dict = {}
STATIC_MAX = 32


def _once(root: Path, name: str, fn):
    """Tables that do not depend on the scope (creatives, copy features, elements, audiences): read once per warehouse."""
    root = Path(root)
    key = (str(root), name, _mtime(root / "warehouse.duckdb"), _mtime(root / "warehouse.duckdb.wal"))
    with _lock:
        if key in _static:
            return _static[key]
    val = fn()
    with _lock:   # one copy per name, nothing from an older warehouse, and a few dozen at most
        for k in [k for k in _static if k[:2] == key[:2] or (k[0] == key[0] and k[2:] != key[2:])]:
            _static.pop(k, None)
        _static[key] = val
        while len(_static) > STATIC_MAX:
            _static.pop(next(iter(_static)))
    return val


def _cache_key(root: Path, *parts) -> tuple:
    root = Path(root)
    return (str(root), *parts, _mtime(root / "warehouse.duckdb"), _mtime(root / "warehouse.duckdb.wal"),
            _mtime(root / "outputs" / "console" / "live_status.json"), _mtime(root / "outputs" / "live" / "today.json"),
            _mtime(goal_prefs.path(root)), _mtime(root / "goal.yaml"), _mtime(root / "tuning.yaml"))


def _cached(key, fn):
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    val = fn()
    with _lock:
        _cache[key] = val
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)
    return val


# ------------------------------------------------------------------ status: what is switched on

def _structure_as_of(con, cols: set) -> str | None:
    """The day the structure snapshot was pulled: the end of its spend_<since>_to_<until> column (core/connect/meta_pull
    spend_col), else the newest updated_time in it."""
    ends = []
    for c in cols:
        m = re.match(r"spend_\d{4}_\d\d_\d\d_to_(\d{4})_(\d\d)_(\d\d)$", c)
        if m:
            ends.append(f"{m.group(1)}-{m.group(2)}-{m.group(3)}")
    if ends:
        return max(ends)
    if "updated_time" in cols:
        try:
            v = con.execute("SELECT max(updated_time) FROM raw.meta_campaigns").fetchone()[0]
            return str(v)[:10] if v is not None else None
        except Exception:
            return None
    return None


def _norm_level(v) -> str | None:
    s = str(v or "").upper()
    return "CBO" if s.startswith("CBO") else "ABO" if s.startswith("ABO") else None


def _structure(con) -> dict:
    cc, ac, dc = _cols(con, "raw", "meta_campaigns"), _cols(con, "raw", "meta_adsets"), _cols(con, "raw", "meta_ads")
    out = {"cols": cc}
    if cc:
        out["campaigns"] = _q(con, "SELECT " + _sel(cc, {
            "id": ("campaign_id", "CAST(campaign_id AS VARCHAR)"), "name": ("campaign_name", "campaign_name"),
            "objective": ("objective", "objective"), "eff": ("effective_status", "upper(effective_status)"),
            "budget_level": ("budget_level", "budget_level"), "daily_budget": ("daily_budget", "try_cast(daily_budget AS DOUBLE)")})
            + " FROM raw.meta_campaigns")
    if ac:
        out["adsets"] = _q(con, "SELECT " + _sel(ac, {
            "id": ("adset_id", "CAST(adset_id AS VARCHAR)"), "name": ("adset_name", "adset_name"),
            "campaign_id": ("campaign_id", "CAST(campaign_id AS VARCHAR)"), "eff": ("effective_status", "upper(effective_status)"),
            "budget_level": ("budget_level", "budget_level"), "daily_budget": ("daily_budget", "try_cast(daily_budget AS DOUBLE)")})
            + " FROM raw.meta_adsets")
    if dc:
        out["ads"] = _q(con, "SELECT " + _sel(dc, {
            "id": ("ad_id", "CAST(ad_id AS VARCHAR)"), "name": ("ad_name", "ad_name"),
            "adset_id": ("adset_id", "CAST(adset_id AS VARCHAR)"), "campaign_id": ("campaign_id", "CAST(campaign_id AS VARCHAR)"),
            "eff": ("effective_status", "upper(effective_status)")}) + " FROM raw.meta_ads")
    for k in ("campaigns", "adsets", "ads"):
        out.setdefault(k, pd.DataFrame(columns=["id", "name", "eff"]))
    out["as_of"] = _structure_as_of(con, cc)
    return out


def _live_file(root: Path) -> dict | None:
    p = Path(root) / "outputs" / "console" / "live_status.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("as_of") else None


def _status(root: Path, con) -> dict:
    """What is ACTIVE now at each level: {source, as_of, camps: {id: row}, adsets: {id: row}, ads: {id: row},
    structure}. Rows: name, objective, budget_level, daily_budget, campaign_id, adset_id, spend_7d."""
    st = _structure(con)
    lf = _live_file(root)
    s_asof = st["as_of"]
    use_live = lf is not None and (s_asof is None or str(lf["as_of"])[:10] >= s_asof)
    camps_all = {r["id"]: r for r in st["campaigns"].to_dict("records")} if not st["campaigns"].empty else {}
    sets_all = {r["id"]: r for r in st["adsets"].to_dict("records")} if not st["adsets"].empty else {}
    if use_live:
        live_effs = {"ACTIVE", "IN_PROCESS", "WITH_ISSUES"}
        camps = {}
        for c in lf.get("campaigns") or []:
            cid = str(c.get("id"))
            if str(c.get("effective_status") or "ACTIVE").upper() not in live_effs:
                continue
            old = camps_all.get(cid) or {}
            camps[cid] = {"id": cid, "name": c.get("name") or old.get("name"), "objective": c.get("objective") or old.get("objective"),
                          "budget_level": old.get("budget_level"), "daily_budget": c.get("daily_budget") or None,
                          "spend_7d": c.get("spend_7d"), "status": "ACTIVE"}
        adsets = {str(a.get("id")): {"id": str(a.get("id")), "name": a.get("name"), "campaign_id": str(a.get("campaign_id")),
                                     "daily_budget": a.get("daily_budget") or None,
                                     "budget_level": (sets_all.get(str(a.get("id"))) or {}).get("budget_level")}
                  for a in lf.get("adsets") or [] if str(a.get("effective_status") or "ACTIVE").upper() in live_effs}
        ads = {str(a.get("id")): {"id": str(a.get("id")), "name": a.get("name"), "campaign_id": str(a.get("campaign_id")),
                                  "adset_id": str(a.get("adset_id"))}
               for a in lf.get("ads") or [] if str(a.get("effective_status") or "ACTIVE").upper() in live_effs}
        return {"source": "meta_live", "as_of": lf["as_of"], "camps": camps, "adsets": adsets, "ads": ads,
                "has_adsets": bool(lf.get("adsets")), "has_ads": bool(lf.get("ads")), "structure": st}
    act = lambda df: df[df["eff"].astype(str) == "ACTIVE"].to_dict("records") if not df.empty else []
    camps = {r["id"]: {**r, "status": "ACTIVE", "spend_7d": None} for r in act(st["campaigns"])}
    adsets = {r["id"]: r for r in act(st["adsets"])}
    ads = {r["id"]: r for r in act(st["ads"])}
    return {"source": "structure_table", "as_of": s_asof, "camps": camps, "adsets": adsets, "ads": ads,
            "has_adsets": not st["adsets"].empty, "has_ads": not st["ads"].empty, "structure": st}


def _spend_by_campaign(con, last: str) -> pd.DataFrame:
    return _q(con, """
        SELECT id, any_value(name) AS name,
               sum(CASE WHEN date > ? THEN spend END) s7, sum(CASE WHEN date > ? THEN spend END) s3,
               sum(CASE WHEN date > ? THEN spend END) s2, max(CASE WHEN spend > 0 THEN date END) last_spend
        FROM (SELECT CAST(entity_id AS VARCHAR) id, date, any_value(entity_name) AS name, max(CAST(spend AS DOUBLE)) AS spend
              FROM main.meta_daily_insights WHERE level='campaign' GROUP BY 1, 2) GROUP BY 1""",
              [_day(last, -LIVE_DAYS), _day(last, -STALE_LIVE_DAYS), _day(last, -NEW_DAYS)])


def _new_children(con, last: str) -> pd.DataFrame:
    """Ad sets and ads that spent in the last NEW_DAYS data days, per campaign (for campaigns the snapshot lacks)."""
    return _q(con, """SELECT CAST(campaign_id AS VARCHAR) campaign_id, CAST(adset_id AS VARCHAR) adset_id, CAST(entity_id AS VARCHAR) ad_id,
                             any_value(entity_name) AS name
                      FROM main.meta_daily_insights WHERE level='ad' AND date > ? AND spend > 0 GROUP BY 1, 2, 3""",
              [_day(last, -NEW_DAYS)])


def _budget_level(c: dict, kids: list[dict]) -> str | None:
    lv = _norm_level(c.get("budget_level"))
    if lv:
        return lv
    for k in kids:
        lv = _norm_level(k.get("budget_level"))
        if lv:
            return lv
    if _f(c.get("daily_budget")) > 0:
        return "CBO"
    if any(_f(k.get("daily_budget")) > 0 for k in kids):
        return "ABO"
    return None


def _sets(root: Path, con) -> dict:
    from core.console import live_today
    last = _last_date(con)
    status = _status(root, con)
    out = {"live": [], "not_delivering": [], "non_sales": [], "as_of": last, "status_source": status["source"],
           "status_as_of": status["as_of"], "_status": status}
    if last is None:
        return out
    sp = _spend_by_campaign(con, last)
    spend = {r["id"]: r for r in sp.to_dict("records")} if not sp.empty else {}
    today_camps = live_today.fresh_campaigns(root)
    known_camps = set(status["structure"]["campaigns"]["id"]) if not status["structure"]["campaigns"].empty else set()
    fresh = status["source"] == "meta_live"
    days = LIVE_DAYS if fresh else STALE_LIVE_DAYS
    kids_as: dict = {}
    for a in status["adsets"].values():
        kids_as.setdefault(str(a.get("campaign_id")), []).append(a)
    kids_ad: dict = {}
    for a in status["ads"].values():
        kids_ad.setdefault(str(a.get("campaign_id")), []).append(a)

    def item(cid, c, s, n_as, n_ad, new=False, launched_today=False):
        kids = kids_as.get(cid, [])
        bud = _f(c.get("daily_budget")) or sum(_f(k.get("daily_budget")) for k in kids) or None
        ls = s.get("last_spend") if s else None
        t_row = today_camps.get(cid) or {}
        t_sp = _f(t_row.get("spend"))
        t_rev = _f(t_row.get("revenue") or t_row.get("purchase_value"))
        t_pur = _f(t_row.get("purchases"))
        return {"id": cid, "name": c.get("name") or (s or {}).get("name") or t_row.get("name") or cid,
                "objective": c.get("objective") or t_row.get("objective"),
                "budget_level": _budget_level(c, kids), "daily_budget": _r(bud, 0), "live_adsets": n_as, "live_ads": n_ad,
                "last_spend_date": str(ls)[:10] if ls is not None and ls == ls else None,
                "spend_7d": _r(_f((s or {}).get("s7")) or _f(c.get("spend_7d")) or t_sp, 0),
                "today_spend": _r(t_sp, 0) if t_sp > 0 else None,
                "today_revenue": _r(t_rev, 0) if t_sp > 0 else None,
                "today_purchases": _r(t_pur, 0) if t_sp > 0 else None,
                "today_roas": _r(t_rev / t_sp, 2) if t_sp > 0 else None,
                "launched_today": bool(launched_today),
                "status": "unknown" if new else "ACTIVE", "new_since_structure": new or launched_today}

    for cid, c in status["camps"].items():
        s = spend.get(cid) or {}
        t_sp = _f((today_camps.get(cid) or {}).get("spend"))
        n_as = len(kids_as.get(cid, [])) if status["has_adsets"] else None
        n_ad = len(kids_ad.get(cid, [])) if status["has_ads"] else None
        has_children = (n_as is None or n_as > 0) and (n_ad is None or n_ad > 0)
        is_brand_new = fresh and (cid not in known_camps) and (s.get("last_spend") is None or s.get("last_spend") != s.get("last_spend"))
        recent = _f(s.get("s7" if fresh else "s3")) > 0 or (fresh and _f(c.get("spend_7d")) > 0) or (fresh and t_sp > 0)
        it = item(cid, c, s, n_as, n_ad, launched_today=is_brand_new)
        if (recent or is_brand_new) and has_children:
            obj = str(c.get("objective") or "").upper()
            (out["live"] if (not obj or obj in SALES_OBJECTIVES) else out["non_sales"]).append(it)
        else:
            it["reason"] = ("no ad set switched on" if n_as == 0
                            else "no ad switched on" if n_ad == 0
                            else f"no spend in the last {days} days of data")
            out["not_delivering"].append(it)
    if not fresh:   # the snapshot is old: a campaign it does not know that is spending now is new, and live
        known = known_camps
        kids = _new_children(con, last)
        for cid, s in spend.items():
            if cid in known or cid in status["camps"] or _f(s.get("s2")) <= 0:
                continue
            k = kids[kids.campaign_id == cid] if not kids.empty else kids
            out["live"].append(item(cid, {"name": s.get("name")}, s, int(k.adset_id.nunique()) if not k.empty else None,
                                    int(k.ad_id.nunique()) if not k.empty else None, new=True))
    for k in ("live", "not_delivering", "non_sales"):
        out[k].sort(key=lambda r: (-(r.get("spend_7d") or 0), -(r.get("today_spend") or 0), str(r.get("last_spend_date") or ""), r["name"]), reverse=False)
    out["not_delivering"].sort(key=lambda r: str(r.get("last_spend_date") or ""), reverse=True)
    return out


def campaign_sets(root: Path, con=None) -> dict:
    """Live sales campaigns, campaigns on but not delivering, and live campaigns that do not aim at sales."""
    root = Path(root)
    own = con is None
    if own:
        return _cached(_cache_key(root, "sets"), lambda: _public_sets(root))
    d = _sets(root, con)
    d.pop("_status", None)
    return d


def _public_sets(root: Path) -> dict:
    con = api._ro(root)
    try:
        d = _sets(root, con)
    finally:
        con.close()
    d.pop("_status", None)
    return d


# ------------------------------------------------------------------ the analysis context

class _Ctx:
    pass


def _goal_metric(first: str, money: bool, has_gp: bool) -> tuple[str, str]:
    if first == "new_customers":
        return "cpa", "ad spend"
    if first == "gp_after_ads" and money and has_gp:
        return "poas", "gross profit"
    return "roas", "revenue"


def _context(root: Path, con, scope: str, frm, to, goal, money: bool) -> _Ctx:
    c = _Ctx()
    c.root, c.money = Path(root), money
    c.last = _last_date(con)
    if c.last is None:
        raise ValueError("no Meta days in the warehouse yet")
    c.to = str(to)[:10] if to else c.last
    c.frm = str(frm)[:10] if frm else _day(c.to, -(WINDOW_DAYS - 1))
    if c.frm > c.to:
        raise ValueError("from must be on or before to")
    # When the caller picks an explicit date window (e.g. Last 30 days / Last 7 days / Last 90 days),
    # every section (audiences, structure, creatives, copy) dynamically reflects that exact range.
    c.long_frm = c.frm if frm else min(c.frm, _day(c.to, -(LONG_DAYS - 1)))
    c.days = _ndays(c.frm, c.to)
    c.scope = scope
    c.cid = None if scope == "account" else scope
    g = goal_prefs.get(root)
    if isinstance(goal, str) and goal in goal_prefs.IDS:
        g = {**g, "first": goal, "order": [goal] + [x for x in g["order"] if x != goal]}
        g["mode_line"] = goal_prefs.mode_line(goal, g["floors"])
    c.goal = g
    c.first = g["first"]
    c.step = _f(g["floors"].get("max_budget_step_pct") or 20) / 100
    c.min_roas = g["floors"].get("min_roas")
    c.ratio, c.win = api._gp_ratio(con, c.long_frm, c.to)
    c.win_short = api._gp_ratio(con, c.frm, c.to)[1] if c.win is not None else None
    c.metric, c.unit = _goal_metric(c.first, money, c.win is not None)
    a = con.execute("SELECT CAST(sum(spend) AS DOUBLE), CAST(sum(purchases) AS DOUBLE) FROM main.meta_daily_insights "
                    "WHERE level='account' AND date BETWEEN ? AND ?", [_day(c.to, -89), c.to]).fetchone()
    c.acct_cpa = _f(a[0]) / _f(a[1]) if _f(a[1]) else None
    c.basis = "for the account" if c.cid is None else "for this campaign"
    promo = _q(con, "SELECT DISTINCT CAST(date AS VARCHAR) d FROM main.meta_daily_insights WHERE is_promo_day AND date BETWEEN ? AND ?",
               [c.long_frm, c.to])
    c.promo = set(promo.d) if not promo.empty else set()
    return c


def _one_sql(inner: str, key: str, grain: list[str], datecol: str = "date") -> str:
    """One attribution setting per row of the grain (key, day and breakdown), so nothing counts twice. Where a row has
    more than one, keep the setting the key used most recently, then most often (manager._one_setting's order). Days
    reported under an older setting stay in: dropping them would drop real spend."""
    g = ", ".join(f"d.{x}" for x in grain)
    return (f"WITH d AS ({inner}), p AS (SELECT {key} AS k, attribution_setting AS s, max({datecol}) AS last_day, "
            f"count(DISTINCT {datecol}) AS n_days FROM d GROUP BY 1, 2), "
            f"r AS (SELECT d.*, row_number() OVER (PARTITION BY {g} ORDER BY p.last_day DESC, p.n_days DESC, p.s) AS rn "
            f"FROM d JOIN p ON d.{key} IS NOT DISTINCT FROM p.k AND d.attribution_setting IS NOT DISTINCT FROM p.s) "
            f"SELECT * EXCLUDE (rn) FROM r WHERE rn = 1")


def _ad_frame(con, c: _Ctx) -> pd.DataFrame:
    sql = ("SELECT CAST(date AS VARCHAR) date, CAST(entity_id AS VARCHAR) ad_id, entity_name ad_name, CAST(campaign_id AS VARCHAR) campaign_id, "
           "CAST(adset_id AS VARCHAR) adset_id, attribution_setting, " + ", ".join(f"CAST({k} AS DOUBLE) {k}" for k in SUMS)
           + ", is_promo_day FROM main.meta_daily_insights WHERE level='ad' AND date BETWEEN ? AND ?")
    args = [c.long_frm, c.to]
    if c.cid:
        sql += " AND CAST(campaign_id AS VARCHAR) = ?"
        args.append(c.cid)
    df = _q(con, _one_sql(sql, "ad_id", ["ad_id", "date"]), args)
    if df.empty:
        return df
    for k in SUMS:
        df[k] = pd.to_numeric(df[k], errors="coerce").fillna(0.0)
    df = _gp(df, c)
    df["sale"] = df["is_promo_day"].fillna(False).astype(bool)
    return df


def _gp(df: pd.DataFrame, c: _Ctx, flat: float | None = None) -> pd.DataFrame:
    """Gross profit on Meta revenue: by day where the frame has days, else the window's ratio."""
    if not c.money or c.win is None:
        df["gross_profit"] = float("nan")
        return df
    if flat is not None or "date" not in df:
        df["gross_profit"] = df["purchase_value"] * (flat if flat is not None else c.win)
        return df
    return api._with_gp(df, c.ratio, c.win)


# ------------------------------------------------------------------ slices, findings, sections

def _sums(df: pd.DataFrame) -> dict:
    s = {k: float(df[k].sum()) if k in df else 0.0 for k in SUMS}
    gp = df["gross_profit"].sum(min_count=1) if "gross_profit" in df else None
    s["gross_profit"] = None if gp is None or gp != gp else float(gp)
    return s


def _val(s: dict, metric: str):
    sp = s.get("spend") or 0
    if metric == "cpa":
        return sp / s["purchases"] if s.get("purchases") else None
    if not sp:
        return None
    if metric == "poas":
        return s["gross_profit"] / sp if s.get("gross_profit") is not None else None
    return (s.get("purchase_value") or 0) / sp


def _judge(s: dict, base: dict, c: _Ctx, days: int) -> dict:
    m = c.metric
    v, b = _val(s, m), _val(base, m)
    gap = None
    if m == "cpa":
        if b:
            gap = -1.0 if v is None else (b - v) / b
    elif b:
        gap = ((v or 0) - b) / b
    direction = None if gap is None or abs(gap) < 0.005 else ("good" if gap > 0 else "bad")
    base_cpa = (base["spend"] / base["purchases"]) if base.get("purchases") else None
    p = s.get("purchases") or 0
    p_eff = p if direction != "bad" or not base_cpa else max(p, s["spend"] / base_cpa)
    floor = 3 * c.acct_cpa if c.acct_cpa else float("inf")
    if gap is not None and p_eff >= 30 and s["spend"] >= floor and abs(gap) >= 0.20:
        conf = "strong"
    elif gap is not None and p_eff >= 10 and abs(gap) >= 0.15:
        conf = "likely"
    else:
        conf = "early"
    eff = None
    weekly = s["spend"] / max(days, 1) * 7
    if gap is not None and weekly >= 1:
        if m == "cpa":
            eff = weekly * (1 - (b / v if v else 0)) * CONSERVATIVE if direction == "bad" else weekly * c.step * (b / v - 1)
        else:
            vv = v or 0
            eff = weekly * (b - vv) * CONSERVATIVE if direction == "bad" else weekly * c.step * (vv - b)
    return {"value": v, "baseline": b, "gap": gap, "direction": direction, "confidence": conf, "effect": eff}


def _slices(df: pd.DataFrame, key, c: _Ctx, base: dict, days: int, label=_label) -> list[dict]:
    if df is None or df.empty:
        return []
    cols = [k for k in (*SUMS, "gross_profit") if k in df]
    g = df.groupby(key, dropna=False)[cols].sum(min_count=1)
    tot = base["spend"] or 0
    out = []
    for k, r in g.iterrows():
        s = {x: _f(r.get(x)) for x in SUMS}
        gp = r.get("gross_profit") if "gross_profit" in r else None
        s["gross_profit"] = None if gp is None or gp != gp else float(gp)
        if s["spend"] <= 0:
            continue
        out.append({"key": k if isinstance(k, tuple) else str(k), "label": label(k), **s,
                    "share": s["spend"] / tot if tot else 0.0, **_judge(s, base, c, days)})
    out.sort(key=lambda x: -x["spend"])
    return out


def _text(sl: dict, c: _Ctx, basis: str | None = None) -> str:
    return (f"{sl['label']}: {_mtxt(sl['value'], c.metric)} on {_pct(sl['share'])} of spend, vs "
            f"{_mtxt(sl['baseline'], c.metric)} {basis or c.basis}.")


def _finding(section: str, sl: dict, c: _Ctx, text: str | None = None, lever=None) -> dict:
    return {"id": f"{section}:{sl['key'] if not isinstance(sl['key'], tuple) else '|'.join(map(str, sl['key']))}",
            "text": text or _text(sl, c), "metric": c.metric, "value": _r(sl["value"], 0 if c.metric == "cpa" else 2),
            "baseline": _r(sl["baseline"], 0 if c.metric == "cpa" else 2), "spend": _r(sl["spend"], 0),
            "purchases": _r(sl["purchases"], 0), "share_spend": _r(sl["share"], 3), "confidence": sl["confidence"],
            "direction": sl["direction"], "effect_week_inr": _r(sl["effect"], 0) if sl.get("effect") is not None else None,
            "lever": lever}


def _good(v, c: _Ctx):
    if v is None:
        return False if c.metric != "cpa" else None
    if c.metric == "poas":
        return v >= 1.0
    if c.metric == "roas":
        return v >= c.min_roas if c.min_roas else None
    return None


def _chart(slices: list[dict], c: _Ctx, base: dict, kind: str = "bars", n: int = 8) -> dict:
    return {"kind": kind, "metric": c.metric,
            "items": [{"label": s["label"], "value": _r(s["value"], 0 if c.metric == "cpa" else 2), "share_spend": _r(s["share"], 3),
                       "good": _good(s["value"], c)} for s in slices[:n]],
            "baseline": _r(_val(base, c.metric), 0 if c.metric == "cpa" else 2)}


def _table(slices: list[dict], c: _Ctx, first_col: str, extra: list[tuple] | None = None, n: int = 60) -> dict:
    cols = [first_col, "Spend", "Share of spend", "Purchases", "Cost per purchase", "ROAS"]
    if c.money and c.win is not None:
        cols.append("POAS")
    cols += [e[0] for e in (extra or [])] + ["Confidence"]
    rows = []
    for s in slices[:n]:
        r = [s["label"], _r(s["spend"], 0), _r(s["share"] * 100, 1), _r(s["purchases"], 0),
             _r(s["spend"] / s["purchases"], 0) if s["purchases"] else None,
             _r(s["purchase_value"] / s["spend"], 2) if s["spend"] else None]
        if c.money and c.win is not None:
            r.append(_r(s["gross_profit"] / s["spend"], 2) if s["spend"] and s.get("gross_profit") is not None else None)
        r += [e[1](s) for e in (extra or [])]
        r.append(s["confidence"])
        rows.append(r)
    return {"columns": cols, "rows": rows}


def _rank(cands: list[dict], include_early: bool) -> list[dict]:
    cands = [f for f in cands if f["direction"] and (include_early or f["confidence"] != "early")]
    cands.sort(key=lambda f: (-abs(f["effect_week_inr"] or 0), CONF_RANK[f["confidence"]], -(f["spend"] or 0)))
    return cands[:MAX_FINDINGS]


def _takeaway(slices: list[dict], c: _Ctx, what: str) -> str:
    big = [s for s in slices if s["share"] >= 0.05 and s["direction"]]
    if not slices:
        return f"No {what} data in this window."
    if not big:
        s = slices[0]
        return f"{s['label']}: {_pct(s['share'])} of spend at {_mtxt(s['value'], c.metric)}."
    best = max(big, key=lambda s: s["gap"])
    worst = min(big, key=lambda s: s["gap"])
    if best is worst or best["gap"] <= 0 or worst["gap"] >= 0:
        s = best if best["gap"] > 0 else worst
        return (f"{s['label']}: {_mtxt(s['value'], c.metric)} on {_pct(s['share'])} of spend, vs "
                f"{_mtxt(s['baseline'], c.metric)} overall.")
    return (f"{best['label']}: {_mtxt(best['value'], c.metric)} on {_pct(best['share'])} of spend; "
            f"{worst['label']}: {_mtxt(worst['value'], c.metric)} on {_pct(worst['share'])}.")


def _split(df: pd.DataFrame, key, c: _Ctx, what: str, label=_label) -> dict | None:
    """The same slices on sale days and on other days (sales calendar: is_promo_day)."""
    if df is None or df.empty or "sale" not in df:
        return None
    tot = df["spend"].sum()
    out = {}
    for name, flag in (("sale", True), ("non_sale", False)):
        part = df[df["sale"] == flag]
        if tot <= 0 or part["spend"].sum() < 0.10 * tot:
            return None
        days = part["date"].nunique() if "date" in part else 1
        base = _sums(part)
        sl = _slices(part, key, c, base, days, label)
        if not sl:
            return None
        out[name] = {"takeaway": _takeaway(sl, c, what), "items": _chart(sl, c, base, n=6)["items"],
                     "baseline": _r(_val(base, c.metric), 0 if c.metric == "cpa" else 2)}
    return out


def _test_lever(s: dict, c: _Ctx, what: str) -> dict | None:
    """A winning pattern the account can try more of (a draft test, never a live change)."""
    if s["direction"] != "good" or s["confidence"] == "early":
        return None
    return {"kind": "test", "level": "campaign" if c.cid else "account", "id": c.cid, "name": s["label"],
            "value": s["key"] if not isinstance(s["key"], tuple) else list(s["key"]),
            "why": f"{what}: {_mtxt(s['value'], c.metric)} vs {_mtxt(s['baseline'], c.metric)} {c.basis}"}


def _window(frm: str, to: str) -> dict:
    return {"from": frm, "to": to, "days": _ndays(frm, to)}


def _span(df: pd.DataFrame, c: _Ctx, short: bool = False) -> tuple[str, str]:
    if short or df is None or df.empty or "date" not in df:
        return c.frm, c.to
    return max(str(df["date"].min())[:10], c.long_frm), c.to


def _section(sid: str, title: str, window: dict, takeaway: str, chart: dict, findings: list[dict], table: dict,
             needs=None, sale_split=None, **extra) -> dict:
    return {"id": sid, "title": title, "window": window, "takeaway": takeaway, "chart": chart, "findings": findings,
            "table": table, "needs": needs, "sale_split": sale_split, **extra}


def _empty(sid: str, title: str, window: dict, what: str, c: _Ctx, needs=None, **extra) -> dict:
    return _section(sid, title, window, f"No {what} data in this window.", {"kind": "bars", "metric": c.metric, "items": [],
                    "baseline": None}, [], {"columns": [], "rows": []}, needs=needs or "more_data", **extra)


# ------------------------------------------------------------------ sections

def _placement_label(k) -> str:
    pf, pos = (list(k) + ["", ""])[:2] if isinstance(k, tuple) else (str(k), "")
    pf, pos = str(pf or "unknown"), str(pos or "")
    name = PLATFORM.get(pf, _label(pf))
    for pre in (pf + "_", "an_", "instagram_", "facebook_"):
        if pos.startswith(pre):
            pos = pos[len(pre):]
            break
    pos = pos.replace("_", " ").strip()
    return f"{name} {pos}" if pos and pos not in (pf, "unknown", "null") else name


def _sec_placements(con, c: _Ctx, include_early: bool) -> dict:
    title, w = "Placements", _window(c.frm, c.to)
    sql = ("SELECT CAST(date_start AS VARCHAR) date, CAST(campaign_id AS VARCHAR) campaign_id, coalesce(publisher_platform, 'unknown') pf, "
           "coalesce(platform_position, 'unknown') pos, attribution_setting, "
           + ", ".join(f"coalesce(try_cast({k} AS DOUBLE), 0) {k}" for k in SUMS)
           + " FROM raw.meta_campaign_daily_by_placement WHERE CAST(date_start AS VARCHAR) BETWEEN ? AND ?")
    args = [c.frm, c.to]
    if c.cid:
        sql += " AND CAST(campaign_id AS VARCHAR) = ?"
        args.append(c.cid)
    df = _q(con, _one_sql(sql, "campaign_id", ["campaign_id", "date", "pf", "pos"]), args)
    if df.empty or df["spend"].sum() <= 0:
        return _empty("placements", title, w, "placement", c)
    df = _gp(df, c)
    df["sale"] = df["date"].str[:10].isin(c.promo)
    base = _sums(df)
    sl = _slices(df, ["pf", "pos"], c, base, c.days, _placement_label)
    cands = []
    for s in sl:
        if s["share"] < MIN_SHARE or not s["direction"]:
            continue
        lever = None
        if s["direction"] == "bad" and s["confidence"] != "early":
            lever = {"kind": "exclude_placement", "level": "campaign" if c.cid else "account", "id": c.cid, "name": s["label"],
                     "value": f"{s['key'][0]}:{s['key'][1]}", "why": f"{_mtxt(s['value'], c.metric)} vs {_mtxt(s['baseline'], c.metric)} {c.basis}"}
        cands.append(_finding("placements", s, c, lever=lever))
    return _section("placements", title, w, _takeaway(sl, c, "placement"), _chart(sl, c, base), _rank(cands, include_early),
                    _table(sl, c, "Placement"), sale_split=_split(df, ["pf", "pos"], c, "placement", _placement_label))


def _months(frm: str, to: str) -> list[str]:
    return [str(p) for p in pd.period_range(pd.Period(frm[:7], "M"), pd.Period(to[:7], "M"), freq="M")]


def _monthly(con, c: _Ctx, table: str, keycols: list[str]) -> tuple[pd.DataFrame, dict]:
    months = _months(c.frm, c.to)
    cols = _cols(con, "raw", table)
    if not cols:
        return pd.DataFrame(), _window(c.frm, c.to)
    sums = ", ".join(f"coalesce(try_cast({k} AS DOUBLE), 0) {k}" if k in cols else f"0.0 {k}" for k in SUMS)
    sql = ("SELECT CAST(month AS VARCHAR) AS month, CAST(date_start AS VARCHAR) ds, CAST(date_stop AS VARCHAR) de, CAST(campaign_id AS VARCHAR) campaign_id, "
           + ", ".join(f"coalesce(CAST({k} AS VARCHAR), 'unknown') {k}" for k in keycols)
           + f", attribution_setting, {sums} FROM raw.{table} WHERE CAST(month AS VARCHAR) IN ({', '.join('?' for _ in months)})")
    args = list(months)
    if c.cid:
        sql += " AND CAST(campaign_id AS VARCHAR) = ?"
        args.append(c.cid)
    df = _q(con, _one_sql(sql, "campaign_id", ["campaign_id", "month", *keycols], "month"), args)
    if df.empty:
        return df, _window(c.frm, c.to)
    w = _window(min(str(x)[:10] for x in df["ds"]), max(str(x)[:10] for x in df["de"]))
    flat = api._gp_ratio(con, w["from"], w["to"])[1] if c.money and c.win is not None else None
    df = _gp(df, c, flat=flat if flat is not None else c.win)
    return df, w


def _sec_age_gender(con, c: _Ctx, include_early: bool) -> dict:
    title = "Age and gender"
    df, w = _monthly(con, c, "meta_campaign_monthly_by_age_gender", ["age", "gender"])
    if df.empty or df["spend"].sum() <= 0:
        return _empty("age_gender", title, w, "age and gender", c)
    days = w["days"]
    base = _sums(df)
    lab = lambda k: f"{GENDER.get(str(k[1]), _label(k[1]))} {k[0]}"
    sl = _slices(df, ["age", "gender"], c, base, days, lab)
    cands = []
    for s in sl:
        if s["share"] < MIN_SHARE or not s["direction"]:
            continue
        lever = None
        if s["direction"] == "good" and s["confidence"] != "early":
            lever = {"kind": "test", "level": "campaign" if c.cid else "account", "id": c.cid, "name": s["label"],
                     "value": {"age": s["key"][0], "gender": s["key"][1]},
                     "why": f"Test an ad set aimed at {s['label'].lower()}: {_mtxt(s['value'], c.metric)} here"}
        cands.append(_finding("age_gender", s, c, lever=lever))
    by_g = _slices(df, "gender", c, base, days, lambda k: GENDER.get(str(k), _label(k)))
    return _section("age_gender", title, w, _takeaway(sl, c, "age and gender"), _chart(sl, c, base), _rank(cands, include_early),
                    _table(sl, c, "Age and gender"), genders=_chart(by_g, c, base, kind="split")["items"],
                    note="Meta gives age and gender by whole month.")


def _sec_region_device(con, c: _Ctx, include_early: bool) -> dict:
    title = "Regions and devices"
    rg, w = _monthly(con, c, "meta_campaign_monthly_by_region", ["region"])
    dv, w2 = _monthly(con, c, "meta_campaign_monthly_by_device", ["device_platform"])
    if (rg.empty or rg["spend"].sum() <= 0) and (dv.empty or dv["spend"].sum() <= 0):
        return _empty("region_device", title, w, "region or device", c)
    days = w["days"] if not rg.empty else w2["days"]
    region_sales = not rg.empty and rg["purchases"].sum() > 0
    sl_r = _slices(rg, "region", c, _sums(rg), days) if not rg.empty else []
    dbase = _sums(dv) if not dv.empty else None
    sl_d = _slices(dv, "device_platform", c, dbase, days, lambda k: DEVICE.get(str(k), _label(k))) if dbase else []
    cands = []
    for s in (sl_r if region_sales else []) + sl_d:
        if s["share"] < MIN_SHARE or not s["direction"]:
            continue
        cands.append(_finding("region_device", s, c))
    note = None
    if not region_sales and sl_r:
        top = sl_r[:3]
        note = ("Meta gives no purchases by region here. Most spend goes to "
                + ", ".join(f"{s['label']} ({_pct(s['share'])})" for s in top) + ".")
    if region_sales:
        chart, take = _chart(sl_r, c, _sums(rg)), _takeaway(sl_r, c, "region")
    else:
        chart, take = _chart(sl_d, c, dbase, kind="split") if dbase else _chart([], c, _sums(rg)), _takeaway(sl_d, c, "device")
    rows_r = _table(sl_r, c, "Region", n=20)
    rows_d = _table(sl_d, c, "Device")
    table = {"columns": ["Kind"] + rows_d["columns"], "rows": [["Device"] + r for r in rows_d["rows"]] + [["Region"] + r for r in rows_r["rows"]]}
    return _section("region_device", title, w, take, chart, _rank(cands, include_early), table, note=note,
                    regions=[{"label": s["label"], "share_spend": _r(s["share"], 3)} for s in sl_r[:8]])


def _adset_meta(con, c: _Ctx) -> pd.DataFrame:
    cols = _cols(con, "main", "adset_audiences")
    if not cols:
        return pd.DataFrame(columns=["adset_id", "adset_name", "audience_type", "funnel_stage", "budget_level"])
    return _q(con, "SELECT " + _sel(cols, {
        "adset_id": ("adset_id", "CAST(adset_id AS VARCHAR)"), "adset_name": ("adset_name", "adset_name"),
        "audience_type": ("audience_type", "coalesce(audience_type, 'unknown')"), "funnel_stage": ("funnel_stage", "coalesce(funnel_stage, 'unknown')"),
        "budget_level": ("budget_level", "budget_level")}) + " FROM main.adset_audiences")


def _short(df: pd.DataFrame, c: _Ctx) -> pd.DataFrame:
    return df[df["date"].str[:10] >= c.frm] if not df.empty else df


def _sec_audiences(con, c: _Ctx, ads: pd.DataFrame, st: dict, include_early: bool) -> dict:
    title = "Audiences"
    frm, to = _span(ads, c)
    w = _window(frm, to)
    if ads.empty:
        return _empty("audiences", title, w, "audience", c)
    meta = _once(c.root, "adset_meta", lambda: _adset_meta(con, c))
    df = ads.merge(meta, on="adset_id", how="left")
    df["audience_type"] = df["audience_type"].fillna("unknown")
    df["funnel_stage"] = df["funnel_stage"].fillna("unknown")
    days = w["days"]
    base = _sums(df)
    sl = _slices(df, "audience_type", c, base, days)
    st_sl = _slices(df, "funnel_stage", c, base, days, lambda k: f"Funnel stage {k}")
    cands = [_finding("audiences", s, c, lever=_test_lever(s, c, f"Try more {s['label'].lower()} ad sets"))
             for s in sl if s["share"] >= MIN_SHARE and s["direction"]]
    cands += [_finding("audiences", s, c) for s in st_sl if s["share"] >= MIN_SHARE and s["direction"]]
    # live ad sets, on the last 30 days: the ones to pause or feed
    short = _short(df, c)
    if not short.empty:
        sbase = _sums(short)
        names = {r["adset_id"]: r["adset_name"] for r in meta.to_dict("records")}
        names.update({k: v.get("name") for k, v in st["adsets"].items() if v.get("name")})
        live = set(st["adsets"])
        sh = short[short["adset_id"].isin(live)]
        for s in _slices(sh, "adset_id", c, sbase, c.days, lambda k: names.get(str(k)) or f"Ad set {k}"):
            if s["share"] < MIN_SHARE or not s["direction"]:
                continue
            a = st["adsets"].get(s["key"]) or {}
            lever = None
            if s["direction"] == "bad":
                lever = {"kind": "pause", "level": "adset", "id": s["key"], "name": s["label"], "value": None,
                         "why": f"{_mtxt(s['value'], c.metric)} in the last {c.days} days vs {_mtxt(s['baseline'], c.metric)} {c.basis}"}
            elif _f(a.get("daily_budget")) > 0 and (c.min_roas is None or (s["purchase_value"] / s["spend"]) >= c.min_roas):
                lever = {"kind": "budget", "level": "adset", "id": s["key"], "name": s["label"],
                         "value": _r(_f(a["daily_budget"]) * (1 + c.step), 0),
                         "why": f"{_mtxt(s['value'], c.metric)} in the last {c.days} days; raise {c.step * 100:g}%"}
            text = (f"Ad set {s['label']}: {_mtxt(s['value'], c.metric)} on {_pct(s['share'])} of spend in the last "
                    f"{c.days} days, vs {_mtxt(s['baseline'], c.metric)} {c.basis}.")
            cands.append(_finding("audiences", {**s, "key": f"adset:{s['key']}"}, c, text=text, lever=lever))
    n_sets = df.groupby("audience_type")["adset_id"].nunique().to_dict()
    tbl = _table(sl + st_sl, c, "Audience", extra=[("Ad sets", lambda s: int(n_sets.get(s["key"], 0)) if not str(s["label"]).startswith("Funnel") else None)])
    return _section("audiences", title, w, _takeaway(sl, c, "audience"), _chart(sl, c, base), _rank(cands, include_early), tbl,
                    sale_split=_split(df, "audience_type", c, "audience"))


def _sec_structure(con, c: _Ctx, st: dict, include_early: bool) -> dict:
    """Always across the account (one campaign alone has nothing to compare its own structure with)."""
    title = "Structure"
    per = _once(c.root, f"structure:{c.long_frm}:{c.to}", lambda: _q(
        con, "SELECT CAST(campaign_id AS VARCHAR) campaign_id, CAST(adset_id AS VARCHAR) adset_id, "
             "count(DISTINCT CASE WHEN spend > 0 THEN entity_id END) n_ads, min(CAST(date AS VARCHAR)) AS first_day, "
             + ", ".join(f"CAST(sum({k}) AS DOUBLE) {k}" for k in SUMS)
             + " FROM main.meta_daily_insights WHERE level='ad' AND date BETWEEN ? AND ? GROUP BY 1, 2", [c.long_frm, c.to]))
    if per.empty or per["spend"].sum() <= 0:
        return _empty("structure", title, _window(c.long_frm, c.to), "structure", c)
    per = per[per["spend"] > 0].copy()
    frm = max(str(per["first_day"].min())[:10], c.long_frm)
    w = _window(frm, c.to)
    days = w["days"]
    per = _gp(per, c, flat=c.win)
    camps = st["structure"]["campaigns"]
    sets = st["structure"]["adsets"]
    lv = {r["id"]: _norm_level(r.get("budget_level")) or ("CBO" if _f(r.get("daily_budget")) > 0 else None)
          for r in camps.to_dict("records")} if not camps.empty else {}
    if not sets.empty:
        for r in sets.to_dict("records"):
            if not lv.get(str(r.get("campaign_id"))):
                lv[str(r.get("campaign_id"))] = _norm_level(r.get("budget_level")) or ("ABO" if _f(r.get("daily_budget")) > 0 else None)
    for cid, v in st["camps"].items():
        if not lv.get(cid):
            lv[cid] = _budget_level(v, [a for a in st["adsets"].values() if str(a.get("campaign_id")) == cid])
    n_sets = per.groupby("campaign_id")["adset_id"].nunique()
    per["budget"] = per["campaign_id"].map(lambda x: lv.get(x) or "Unknown")
    per["sets_bucket"] = per["campaign_id"].map(lambda x: _bucket(int(n_sets.get(x, 0)), [(1, "1 ad set"), (3, "2-3 ad sets")], "4+ ad sets"))
    per["ads_bucket"] = per["n_ads"].map(lambda n: _bucket(int(n), [(2, "1-2 ads per ad set"), (5, "3-5 ads per ad set")], "6+ ads per ad set"))
    base = _sums(per)
    sl_b = _slices(per, "budget", c, base, days, lambda k: {"CBO": "CBO campaigns", "ABO": "ABO campaigns"}.get(str(k), "Budget level unknown"))
    sl_s = _slices(per, "sets_bucket", c, base, days, lambda k: f"Campaigns with {k}")
    sl_a = _slices(per, "ads_bucket", c, base, days)
    this, own = None, set()
    if c.cid:
        mine = per[per["campaign_id"] == c.cid]
        if not mine.empty:
            this = {"budget_level": lv.get(c.cid), "adsets": int(mine["adset_id"].nunique()),
                    "ads_per_adset": _r(mine["n_ads"].mean(), 1)}
            own = {lv.get(c.cid) or "Unknown", *mine["sets_bucket"], *mine["ads_bucket"]}
    cands = []
    for s in sl_b + sl_s + sl_a:
        if s["share"] < MIN_SHARE or not s["direction"]:
            continue
        lever = None
        if s["direction"] == "good" and s["confidence"] != "early":
            if c.cid and this and s["key"] not in own:
                lever = {"kind": "test", "level": "campaign", "id": c.cid, "name": s["label"], "value": s["key"],
                         "why": f"{s['label']} earn {_mtxt(s['value'], c.metric)} across the account"}
            elif not c.cid:
                lever = {"kind": "test", "level": "account", "id": None, "name": s["label"], "value": s["key"],
                         "why": f"{s['label']} earn {_mtxt(s['value'], c.metric)} across the account"}
        cands.append(_finding("structure", s, c, text=_text(s, c, "for the account"), lever=lever))
    take = _takeaway(sl_b, c, "structure") if len(sl_b) > 1 else (
        (f"All spend went to {sl_b[0]['label'].replace(' campaigns', '')} campaigns, so there is no CBO and ABO comparison. "
         if sl_b else "") + _takeaway(sl_s if len(sl_s) > 1 else sl_a, c, "structure"))
    if this:
        take = (f"This campaign is {this['budget_level'] or 'unknown budget level'} with {this['adsets']} ad set"
                f"{'s' if this['adsets'] != 1 else ''}. " + take)
    chart_slices = sl_b + sl_s + sl_a
    tbl = _table(chart_slices, c, "Structure")
    sub_groups = [
        {"label": "Budget type (CBO vs ABO)", "items": _chart(sl_b, c, base, kind="compare")["items"]},
        {"label": "Ad sets per campaign", "items": _chart(sl_s, c, base, kind="compare")["items"]},
        {"label": "Ads per ad set", "items": _chart(sl_a, c, base, kind="compare")["items"]},
    ]
    return _section("structure", title, w, take, _chart(chart_slices, c, base, kind="compare"), _rank(cands, include_early), tbl,
                    this_campaign=this, basis="account", sub_groups=[g for g in sub_groups if g["items"]])


def _bucket(n: int, edges: list[tuple], last: str) -> str:
    for top, name in edges:
        if n <= top:
            return name
    return last


def _band(step: float) -> str:
    if step < 0:
        return "cut"
    for name, top in BAND_TOP.items():
        if step <= top:
            return name
    return "over +100%"


def _budget_steps(root: Path, con, c: _Ctx, ads: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """Each past budget change and whether ROAS held after it. The pack's own read (decision-planner budget_steps.csv:
    net of the rest of the account, 3 days after) when it is there; else a plain before/after from budget_events."""
    p = Path(root) / "outputs" / "decision-planner" / "budget_steps.csv"
    if p.exists():
        try:
            d = pd.read_csv(p, dtype={"entity_id": str})
            d = d[(d["level"] == "campaign") & (d["date"].astype(str) >= c.long_frm) & (d["date"].astype(str) <= c.to)]
            if c.cid:
                d = d[d["entity_id"].astype(str) == c.cid]
            d = d.assign(net=pd.to_numeric(d["net_roas_change_3d"], errors="coerce"),
                         clean=d["clean"].astype(str).str.lower().eq("true"))
            return d[["date", "entity_id", "entity_name", "step_pct", "band", "net", "clean", "old_budget", "new_budget"]], "budget_steps"
        except Exception:
            pass
    ev = _q(con, "SELECT CAST(date AS VARCHAR) date, CAST(entity_id AS VARCHAR) entity_id, entity_name, old_budget, new_budget, step_pct "
                 "FROM main.budget_events WHERE level='campaign' AND date BETWEEN ? AND ?", [c.long_frm, c.to])
    if ev.empty or ads.empty:
        return pd.DataFrame(), "budget_events"
    if c.cid:
        ev = ev[ev["entity_id"] == c.cid]
    daily = ads.groupby(["campaign_id", "date"])[["spend", "purchase_value", "purchases"]].sum().reset_index()
    rows = []
    for e in ev.to_dict("records"):
        d = daily[daily["campaign_id"] == e["entity_id"]]
        b = d[(d["date"] >= _day(e["date"], -3)) & (d["date"] < e["date"])]
        a = d[(d["date"] > e["date"]) & (d["date"] <= _day(e["date"], 3))]
        rb = _f(b.purchase_value.sum()) / _f(b.spend.sum()) if _f(b.spend.sum()) else None
        ra = _f(a.purchase_value.sum()) / _f(a.spend.sum()) if _f(a.spend.sum()) else None
        net = (ra / rb - 1) if rb and ra is not None else None
        rows.append({**e, "band": _band(_f(e["step_pct"])), "net": net, "clean": bool(rb) and _f(b.purchases.sum()) >= 3 and len(a) >= 2})
    return pd.DataFrame(rows), "budget_events"


def _sec_budget(root: Path, con, c: _Ctx, ads: pd.DataFrame, st: dict, sets: dict, include_early: bool) -> dict:
    title = "Budget and pacing"
    d, src = _budget_steps(root, con, c, ads)
    if d.empty:
        return _empty("budget", title, _window(c.long_frm, c.to), "budget change", c, source=src)
    w = _window(max(str(d["date"].min())[:10], c.long_frm), c.to)
    items, cands, rows = [], [], []
    for band in BANDS:
        b = d[d["band"] == band]
        if b.empty:
            continue
        cl = b[b["clean"] & b["net"].notna()]
        n_clean = len(cl)
        held = int((cl["net"] >= -HELD_TOLERANCE).sum())
        share = held / n_clean if n_clean else None
        med = _r(cl["net"].median(), 3) if n_clean else None
        name = "Cuts" if band == "cut" else f"Raises of {band}"
        items.append({"label": name, "value": _r(share, 2), "share_spend": None,
                      "good": None if share is None else share >= 0.5})
        rows.append([name, len(b), n_clean, held, _r(share * 100, 0) if share is not None else None, _r(med * 100, 1) if med is not None else None])
        if n_clean < 3 or band == "cut":
            continue
        gap = share - 0.5
        conf = "strong" if n_clean >= 8 and abs(gap) >= 0.20 else "likely" if n_clean >= 4 and abs(gap) >= 0.15 else "early"
        direction = "good" if share >= 0.5 else "bad"
        lever = None
        top = BAND_TOP.get(band, 0)
        if (c.cid and direction == "good" and top <= c.step * 100 + 1e-9):
            live = next((x for x in sets["live"] if x["id"] == c.cid), None)
            if live and live.get("daily_budget"):
                lever = {"kind": "budget", "level": "campaign" if live.get("budget_level") != "ABO" else "adset", "id": c.cid,
                         "name": live["name"], "value": _r(live["daily_budget"] * (1 + c.step), 0),
                         "why": f"{name} held ROAS {held} of {n_clean} times here"}
        cands.append({"id": f"budget:{band}", "text": f"{name} held ROAS {held} of {n_clean} times (3 days after, clean changes only).",
                      "metric": "held_share", "value": _r(share, 2), "baseline": 0.5, "spend": None, "purchases": None,
                      "share_spend": None, "confidence": conf, "direction": direction, "effect_week_inr": None, "lever": lever})
    up = d[(d["band"] != "cut") & d["clean"] & d["net"].notna()]
    small = up[up["band"].map(lambda b: BAND_TOP.get(b, 0) <= 20)]
    big = up[up["band"].map(lambda b: BAND_TOP.get(b, 0) > 20)]
    if len(small) or len(big):
        parts = []
        if len(big):
            parts.append(f"raises above 20% held ROAS {int((big['net'] >= -HELD_TOLERANCE).sum())} of {len(big)} times")
        if len(small):
            parts.append(f"raises up to 20% held {int((small['net'] >= -HELD_TOLERANCE).sum())} of {len(small)}")
        take = _label("; ".join(parts)) + "."
    else:
        take = f"{len(d)} budget changes, none clean enough to read yet."
    learned = None
    sp = Path(root) / "outputs" / "decision-planner" / "budget_summary.json"
    if sp.exists():
        try:
            L = (json.loads(sp.read_text(encoding="utf-8")).get("learned") or {})
            learned = {"step_pct": L.get("step_pct"), "firm": bool(L.get("firm")), "source": L.get("source")}
        except (OSError, ValueError):
            learned = None
    cands.sort(key=lambda f: (CONF_RANK[f["confidence"]], -abs((f["value"] or 0.5) - 0.5)))
    vis = [f for f in cands if include_early or f["confidence"] != "early"][:MAX_FINDINGS]
    return _section("budget", title, w, take, {"kind": "bars", "metric": "held_share", "items": items, "baseline": 0.5}, vis,
                    {"columns": ["Change", "Changes", "Clean", "Held", "Held %", "Median net ROAS change %"], "rows": rows},
                    needs=None if len(up) else "more_data", source=src, learned_step=learned)


def _length_bucket(v) -> str | None:
    if v is None or v != v or not str(v).strip():
        return None
    try:
        s = float(str(v).split(",")[0])
    except ValueError:
        return None
    return "Under 10s" if s < 10 else "10-20s" if s <= 20 else "20-40s" if s <= 40 else "Over 40s"


def _creative_meta(con) -> pd.DataFrame:
    cols = _cols(con, "main", "meta_creatives")
    if not cols:
        return pd.DataFrame(columns=["ad_id", "format", "video_lengths_s", "primary_text", "headline"])
    return _q(con, "SELECT " + _sel(cols, {"ad_id": ("ad_id", "CAST(ad_id AS VARCHAR)"), "format": ("format", "coalesce(format, 'unknown')"),
                                          "video_lengths_s": ("video_lengths_s", "video_lengths_s"), "primary_text": ("primary_text", "primary_text"),
                                          "headline": ("headline", "headline")}) + " FROM main.meta_creatives")


def _env_has(start: Path, name: str) -> bool:
    for d in [start.resolve(), *start.resolve().parents]:
        env = d / ".env"
        if env.is_file():
            try:
                for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith(name + "=") and line.split("=", 1)[1].strip().strip('"').strip("'"):
                        return True
            except OSError:
                pass
    return False


def gemini_key_present(root: Path | None = None) -> bool:
    """Whether a Gemini key is set, by core/knowledge/embed.py api_key()'s rule (GEMINI_API_KEY in the environment, or
    the nearest .env above the brand folder or above the code), without importing it (it loads an HTTP client). Only
    the yes or no leaves this function; the value is never kept."""
    import os
    if (os.environ.get("GEMINI_API_KEY") or "").strip():
        return True
    starts = ([Path(root)] if root else []) + [Path(__file__).resolve().parent.parent / "knowledge"]
    return any(_env_has(s, "GEMINI_API_KEY") for s in starts)


def _sec_creatives(con, c: _Ctx, ads: pd.DataFrame, cm: pd.DataFrame, st: dict, include_early: bool) -> dict:
    title = "Creatives"
    frm, to = _span(ads, c)
    w = _window(frm, to)
    key = _once(c.root, "gemini_key", lambda: gemini_key_present(c.root))
    if ads.empty:
        return _empty("creatives", title, w, "creative", c, gemini_key=key, tagged_share=None)
    df = ads.merge(cm[["ad_id", "format", "video_lengths_s"]], on="ad_id", how="left")
    df["format"] = df["format"].fillna("unknown")
    df["length"] = [(_length_bucket(v) if f == "video" else None) for v, f in zip(df["video_lengths_s"], df["format"])]
    ecols = _cols(con, "main", "ad_elements")
    el = pd.DataFrame()
    if "el_angle" in ecols:
        want = [k for k in ELEMENTS if k in ecols]
        el = _once(c.root, "elements", lambda: _q(con, "SELECT CAST(ad_id AS VARCHAR) ad_id, " + ", ".join(want)
                                                  + " FROM main.ad_elements WHERE el_angle IS NOT NULL"))
    tagged = set(el["ad_id"]) if not el.empty else set()
    tot = df["spend"].sum()
    share = float(df.loc[df["ad_id"].isin(tagged), "spend"].sum() / tot) if tot else 0.0
    days = w["days"]
    base = _sums(df)
    sl_f = _slices(df, "format", c, base, days, lambda k: FORMAT.get(str(k), _label(k)))
    vid = df[df["length"].notna()]
    sl_l = _slices(vid, "length", c, base, days, lambda k: f"Videos {str(k).lower()}") if not vid.empty else []
    sl_e = []
    needs = None
    if share >= 0.5 and not el.empty:
        de = df.merge(el, on="ad_id", how="inner")
        for col, name in ELEMENTS.items():
            if col in de:
                part = de.assign(**{col: de[col].fillna("none").astype(str)})
                sl_e += [{**s, "key": f"{col}={s['key']}"} for s in
                         _slices(part, col, c, base, days, lambda k, n=name: f"{n}: {str(k).replace('_', ' ')}")]
    else:
        needs = "gemini"
    cands = [_finding("creatives", s, c, lever=_test_lever(s, c, f"Make more ads like this ({s['label'].lower()})"))
             for s in sl_f + sl_l + sl_e if s["share"] >= MIN_SHARE and s["direction"]]
    # single ads: pause a live loser (last 30 days), restart a paused winner (whole window, spent in the last 60 days)
    names = df.groupby("ad_id")["ad_name"].last().to_dict()
    short = _short(df, c)
    live = set(st["ads"])
    if not short.empty:
        sbase = _sums(short)
        for s in _slices(short[short["ad_id"].isin(live)], "ad_id", c, sbase, c.days, lambda k: names.get(k) or f"Ad {k}"):
            if s["share"] >= MIN_SHARE and s["direction"] == "bad":
                lever = {"kind": "pause", "level": "ad", "id": s["key"], "name": s["label"], "value": None,
                         "why": f"{_mtxt(s['value'], c.metric)} in the last {c.days} days on {_inr(s['spend'])}"}
                cands.append(_finding("creatives", {**s, "key": f"ad:{s['key']}"}, c, lever=lever,
                                      text=f"Ad \"{s['label']}\": {_mtxt(s['value'], c.metric)} on {_pct(s['share'])} of spend in the last {c.days} days, vs {_mtxt(s['baseline'], c.metric)} {c.basis}."))
    ads_struct = st["structure"]["ads"]
    paused = set(ads_struct[ads_struct["eff"].astype(str).isin(["PAUSED", "ADSET_PAUSED"])]["id"]) - live if not ads_struct.empty else set()
    recent = df[df["date"].str[:10] >= _day(c.to, -59)]
    rec_ids = set(recent.loc[recent["spend"] > 0, "ad_id"]) & paused
    if rec_ids:
        for s in _slices(df[df["ad_id"].isin(rec_ids)], "ad_id", c, base, days, lambda k: names.get(k) or f"Ad {k}"):
            if s["direction"] == "good" and s["confidence"] != "early":
                lever = {"kind": "restart", "level": "ad", "id": s["key"], "name": s["label"], "value": None,
                         "why": f"{_mtxt(s['value'], c.metric)} on {_inr(s['spend'])} before it was paused"}
                cands.append(_finding("creatives", {**s, "key": f"ad:{s['key']}"}, c, lever=lever,
                                      text=f"Paused ad \"{s['label']}\": {_mtxt(s['value'], c.metric)} on {_inr(s['spend'])}, vs {_mtxt(s['baseline'], c.metric)} {c.basis}."))
    take = _takeaway(sl_e if sl_e else sl_f, c, "creative")
    needs_note = None
    if needs == "gemini":
        needs_note = ("Add a Gemini key to tag angles, hooks and shots." if not key
                      else f"Tag the ads to read angles, hooks and shots: {_pct(share)} of spend is tagged.")
    return _section("creatives", title, w, take, _chart(sl_f, c, base), _rank(cands, include_early),
                    _table(sl_f + sl_l + sl_e, c, "Creative"), needs=needs, gemini_key=key, tagged_share=_r(share, 3),
                    needs_note=needs_note, sale_split=_split(df, "format", c, "format", lambda k: FORMAT.get(str(k), _label(k))))


PRICE = re.compile(r"(?:₹|\brs\.?\s?\d|\binr\s?\d|\d\s?/-)", re.I)
OFFER = re.compile(r"(?:\d+\s?%|\b(?:off|discount|sale|flat|free|offer|deal|code|coupon|bogo|cashback)\b)", re.I)
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⭐❤]")
INDIC = re.compile("[ऀ-෿]")


def _copy_features(cm: pd.DataFrame) -> pd.DataFrame:
    """Per ad: copy length, and whether the primary text or headline shows a price, an offer, an emoji, an Indian script."""
    t = cm["primary_text"].fillna("").astype(str)
    both = t + " " + cm["headline"].fillna("").astype(str)
    n = t.str.len()
    yes = lambda rx, a, b: both.str.contains(rx).map({True: a, False: b})
    return pd.DataFrame({
        "ad_id": cm["ad_id"],
        "length": pd.cut(n, [-1, 0, 79, 200, 10 ** 9], labels=["No primary text", "Short copy (under 80 characters)",
                                                             "Medium copy (80 to 200 characters)", "Long copy (over 200 characters)"]).astype(str),
        "price": yes(PRICE, "Price in the copy", "No price in the copy"),
        "offer": yes(OFFER, "Offer in the copy", "No offer in the copy"),
        "emoji": yes(EMOJI, "Emoji in the copy", "No emoji"),
        "script": yes(INDIC, "Indian script in the copy", "English letters only")})


def _sec_copy(c: _Ctx, ads: pd.DataFrame, cm: pd.DataFrame, include_early: bool) -> dict:
    title = "Copy"
    frm, to = _span(ads, c)
    w = _window(frm, to)
    if ads.empty or cm.empty:
        return _empty("copy", title, w, "ad copy", c)
    feats = _once(c.root, "copy_features", lambda: _copy_features(cm))
    df = ads.merge(feats, on="ad_id", how="inner")
    if df.empty:
        return _empty("copy", title, w, "ad copy", c)
    days = w["days"]
    base = _sums(df)
    sl, yes = [], []
    for f in ("length", "price", "offer", "emoji", "script"):
        s = _slices(df, f, c, base, days, lambda k: str(k))
        sl += s
        yes += [x for x in s if not str(x["label"]).startswith(("No ", "English", "Medium"))]
    cands = []
    for s in sl:
        if s["share"] < MIN_SHARE or not s["direction"]:
            continue
        lever = None
        if s["direction"] == "good" and s["confidence"] != "early" and not str(s["label"]).startswith("No "):
            lever = {"kind": "test", "level": "campaign" if c.cid else "account", "id": c.cid, "name": s["label"],
                     "value": s["label"], "why": f"{s['label']}: {_mtxt(s['value'], c.metric)} vs {_mtxt(s['baseline'], c.metric)}"}
        cands.append(_finding("copy", s, c, lever=lever))
    chart = _chart(sorted(yes, key=lambda x: -x["spend"]), c, base, kind="compare")
    return _section("copy", title, w, _takeaway(yes or sl, c, "copy"), chart, _rank(cands, include_early),
                    _table(sl, c, "Copy"), sale_split=_split(df, "offer", c, "copy", lambda k: str(k)))


# ------------------------------------------------------------------ analyse, brief, facts

def _scope_ok(scope) -> str:
    s = str(scope or "account").strip()
    if s != "account" and not s.isdigit():
        raise ValueError("scope must be account or a numeric campaign id")
    return s


def _date_ok(d):
    if d in (None, ""):
        return None
    try:
        return date.fromisoformat(str(d)[:10]).isoformat()
    except ValueError:
        raise ValueError("dates must be YYYY-MM-DD") from None


def analyse(root: Path, scope: str = "account", frm: str | None = None, to: str | None = None, goal=None,
            include_early: bool = False, money: bool = True) -> dict:
    """Every section's takeaway, chart, top findings and detail table for the account or one campaign."""
    root = Path(root)
    scope, frm, to = _scope_ok(scope), _date_ok(frm), _date_ok(to)
    first = goal if isinstance(goal, str) else None
    key = _cache_key(root, "analyse", scope, frm, to, first, bool(include_early), bool(money))
    return _cached(key, lambda: _analyse(root, scope, frm, to, first, include_early, money))


def _analyse(root: Path, scope: str, frm, to, goal, include_early: bool, money: bool) -> dict:
    t0 = time.perf_counter()
    con = api._ro(root)
    try:
        c = _context(root, con, scope, frm, to, goal, money)
        sets = _sets(root, con)
        st = sets.pop("_status")
        ads = _ad_frame(con, c)
        # ads new since the structure snapshot that spent in the last 2 data days are live too
        if st["source"] == "structure_table" and not ads.empty:
            known = set(st["structure"]["ads"]["id"]) if not st["structure"]["ads"].empty else set()
            new = ads[(ads["date"].str[:10] > _day(c.last, -NEW_DAYS)) & (ads["spend"] > 0) & ~ads["ad_id"].isin(known)]
            for r in new[["ad_id", "adset_id", "campaign_id"]].drop_duplicates().to_dict("records"):
                st["ads"].setdefault(r["ad_id"], {"id": r["ad_id"], **r})
            ksets = set(st["structure"]["adsets"]["id"]) if not st["structure"]["adsets"].empty else set()
            for r in new[["adset_id", "campaign_id"]].drop_duplicates().to_dict("records"):
                if r["adset_id"] not in ksets:
                    st["adsets"].setdefault(r["adset_id"], {"id": r["adset_id"], "campaign_id": r["campaign_id"]})
        cm = _once(root, "creative_meta", lambda: _creative_meta(con))
        name = "Whole account"
        if c.cid:
            n = next((x["name"] for k in ("live", "not_delivering", "non_sales") for x in sets[k] if x["id"] == c.cid), None)
            if n is None:
                row = con.execute("SELECT any_value(entity_name) FROM main.meta_daily_insights WHERE level='campaign' AND "
                                  "CAST(entity_id AS VARCHAR)=?", [c.cid]).fetchone()
                n = row[0] if row else None
            if n is None:
                raise ValueError(f"no campaign {c.cid} in the warehouse")
            name = n
        timings = {}

        def run(fn, *a):
            t = time.perf_counter()
            try:
                return fn(*a)
            finally:
                timings[fn.__name__[5:]] = round((time.perf_counter() - t) * 1000)
        secs = [run(_sec_placements, con, c, include_early), run(_sec_age_gender, con, c, include_early),
                run(_sec_region_device, con, c, include_early), run(_sec_audiences, con, c, ads, st, include_early),
                run(_sec_structure, con, c, st, include_early), run(_sec_budget, root, con, c, ads, st, sets, include_early),
                run(_sec_creatives, con, c, ads, cm, st, include_early), run(_sec_copy, c, ads, cm, include_early)]
    finally:
        con.close()
    short = _short(ads, c) if not ads.empty else ads
    tot = _sums(short) if not short.empty else {k: 0.0 for k in SUMS} | {"gross_profit": None}
    totals = {"spend": _r(tot["spend"], 0), "purchases": _r(tot["purchases"], 0), "revenue": _r(tot["purchase_value"], 0),
              "roas": _r(_val(tot, "roas"), 2), "cpa": _r(_val(tot, "cpa"), 0)}
    if money and c.win is not None:
        totals["gross_profit"] = _r(tot["gross_profit"], 0)
        totals["poas"] = _r(_val(tot, "poas"), 2)
    order = {"placements": 0, "age_gender": 1, "region_device": 2, "audiences": 3, "structure": 4, "budget": 5, "creatives": 6, "copy": 7}
    weight = lambda s: 0 if (c.cid and s["id"] == "structure") else sum(abs(f.get("effect_week_inr") or 0) for f in s["findings"])
    secs.sort(key=lambda s: (-weight(s), order[s["id"]]))
    summary = _build_account_summary(secs, c.metric)
    return {"scope": scope, "scope_name": name, "window": {"from": c.frm, "to": c.to}, "goal": c.goal, "as_of": c.last,
            "metric": c.metric, "effect_unit": c.unit, "totals": totals, "confidence_rule": CONFIDENCE_RULE,
            "status_source": st["source"], "status_as_of": st["as_of"], "sections": secs, "summary": summary,
            "ms": round((time.perf_counter() - t0) * 1000), "ms_by_section": timings}


_DIM_LABELS = {
    "placements": "Placements",
    "age_gender": "Age & Gender",
    "audiences": "Audiences",
    "structure": "Structure (CBO / ABO)",
    "creatives": "Creatives",
    "copy": "Ad Copy",
    "region_device": "Devices & Regions",
    "budget": "Budget & Pacing",
}


def _build_account_summary(secs: list[dict], metric: str) -> list[dict]:
    """One concise row per breakdown dimension: what's working, what's hurting, takeaway, and direct launch lever."""
    rows = []
    conf_rank = {"strong": 3, "likely": 2, "early": 1}
    for s in secs:
        ch = s.get("chart") or {}
        sec_metric = ch.get("metric") or metric
        items = [it for it in (ch.get("items") or []) if it.get("value") is not None]
        eligible = [it for it in items if (it.get("share_spend") or 0) >= MIN_SHARE] or items
        best = worst = None
        if eligible:
            low_is_better = sec_metric == "cpa"
            ordered = sorted(eligible, key=lambda it: float(it["value"]), reverse=not low_is_better)
            best_it = ordered[0]
            best = {"label": best_it["label"], "value": best_it["value"], "metric": sec_metric,
                    "share_spend": best_it.get("share_spend")}
            if len(ordered) > 1 and ordered[-1]["label"] != best_it["label"]:
                worst_it = ordered[-1]
                worst = {"label": worst_it["label"], "value": worst_it["value"], "metric": sec_metric,
                         "share_spend": worst_it.get("share_spend")}
        finds = s.get("findings") or []
        top_conf = max((f.get("confidence") for f in finds), key=lambda x: conf_rank.get(x, 0), default=None)
        eff = sum(abs(f.get("effect_week_inr") or 0) for f in finds)
        launch_lv = next((f["lever"] for f in finds if (f.get("lever") or {}).get("kind") == "test"), None)
        rows.append({
            "id": s["id"],
            "dimension": _DIM_LABELS.get(s["id"], s["title"]),
            "best": best,
            "worst": worst,
            "baseline": ch.get("baseline"),
            "metric": sec_metric,
            "takeaway": s.get("takeaway") or "",
            "confidence": top_conf,
            "effect_week_inr": round(eff) if eff else 0,
            "launch_lever": launch_lv,
            "needs": s.get("needs"),
        })
    return rows


def _rec_lever(rec: dict, cid: str, name: str) -> dict | None:
    if not rec:
        return None
    if rec.get("action") == "pause":
        return {"kind": "pause", "level": "campaign", "id": cid, "name": name, "value": None,
                "why": "The agent's pause rule fired: " + (f"ROAS {_x(rec['roas_window'])}× vs the {_x(rec['pause_bar'])}× bar"
                                                          if rec.get("roas_window") is not None and rec.get("pause_bar") else "it loses money after costs")}
    if rec.get("action") == "budget" and rec.get("value"):
        return {"kind": "budget", "level": "campaign", "id": cid, "name": name, "value": rec["value"],
                "why": f"The agent's scale rule: {rec.get('label')}"}
    return None


def brief(root: Path, campaign_id: str, money: bool = True) -> dict:
    """3 to 5 plain lines for one campaign (what works, what doesn't, what to do) and its top levers."""
    root = Path(root)
    cid = _scope_ok(campaign_id)
    if cid == "account":
        raise ValueError("give a campaign id")
    return _cached(_cache_key(root, "brief", cid, bool(money)), lambda: _brief(root, cid, money))


def _brief(root: Path, cid: str, money: bool) -> dict:
    a = analyse(root, cid, money=money)
    sets = campaign_sets(root)
    camp, group = None, None
    for k in ("live", "not_delivering", "non_sales"):
        for x in sets[k]:
            if x["id"] == cid:
                camp, group = x, k
    camp = dict(camp or {"id": cid, "name": a["scope_name"]})
    camp["group"] = group
    t, m = a["totals"], a["metric"]
    lines = []
    if t.get("spend"):
        val = t.get("poas") if m == "poas" else t.get("cpa") if m == "cpa" else t.get("roas")
        lines.append(f"Last {_ndays(a['window']['from'], a['window']['to'])} days: {_inr(t['spend'])} spent, "
                     f"{t['purchases'] or 0} purchases, {_mtxt(val, m)}"
                     + (f" ({_x(t['roas'])}× ROAS)." if m == "poas" and t.get("roas") is not None else "."))
    else:
        lines.append(f"No spend in the last {_ndays(a['window']['from'], a['window']['to'])} days of data.")
    own = lambda an: [f for s in an["sections"] if s["id"] != "structure" for f in s["findings"]]
    allf = own(a)
    early = False
    if not allf:
        allf, early = own(analyse(root, cid, include_early=True, money=money)), True
    pre = "Early read: " if early else ""
    good = sorted([f for f in allf if f["direction"] == "good"], key=lambda f: (CONF_RANK[f["confidence"]], -abs(f["effect_week_inr"] or 0)))
    bad = sorted([f for f in allf if f["direction"] == "bad"], key=lambda f: (CONF_RANK[f["confidence"]], -abs(f["effect_week_inr"] or 0)))
    if good:
        lines.append(pre + "Works: " + good[0]["text"])
    if bad:
        lines.append(pre + "Doesn't: " + bad[0]["text"])
    levers = []
    try:
        rec = manager.recommendations(root).get(("campaign", cid))
    except Exception:
        rec = None
    rl = _rec_lever(rec, cid, camp.get("name") or cid)
    if rl:
        levers.append({**rl, "effect_week_inr": None, "confidence": None, "source": "rule"})
    elif rec and rec.get("label"):
        lines.append(f"The agent's rule says: {rec['label'].lower()}.")
    seen = {(x["kind"], x["level"], x["id"]) for x in levers}
    for f in sorted([f for f in allf if f.get("lever")], key=lambda f: (-abs(f["effect_week_inr"] or 0), CONF_RANK[f["confidence"]])):
        lv = f["lever"]
        k = (lv["kind"], lv["level"], lv["id"], str(lv.get("name")))
        same = ("money", lv["kind"], f["spend"], f["effect_week_inr"])   # an ad set with one ad: the same money twice
        if k in seen or same in seen or (lv["kind"] in ("pause", "budget") and k[:3] in seen):
            continue
        seen.update({k, k[:3], same})
        levers.append({**lv, "effect_week_inr": f["effect_week_inr"], "confidence": f["confidence"], "source": f["id"]})
        if len(levers) >= 3:
            break
    if levers:
        lv = levers[0]
        verb = {"pause": "Pause", "restart": "Restart", "budget": "Set the budget to", "exclude_placement": "Exclude",
                "shift_budget": "Move budget to", "test": "Test"}[lv["kind"]]
        target = f"{_inr(lv['value'])} a day on {lv['name']}" if lv["kind"] == "budget" else lv["name"]
        eff = f" (about {_inr(lv['effect_week_inr'])} a week, an estimate)" if lv.get("effect_week_inr") else ""
        lines.append(f"Next: {verb} {target}{eff}.")
    elif camp.get("group") == "not_delivering":
        lines.append("Next: it is on but not spending. Check delivery, or pause it.")
    else:
        lines.append("Next: hold, and let it gather more purchases before changing it.")
    return {"campaign": camp, "lines": lines[:5], "top_levers": levers[:3], "as_of": a["as_of"], "metric": m,
            "window": a["window"], "early": early}


def facts(root: Path, scope: str = "account", money: bool = True) -> dict:
    """The numbers an LLM may phrase (no raw rows): totals, each section's takeaway and findings. Under ~3k tokens."""
    a = analyse(root, scope, money=money)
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
    if len(json.dumps(out, ensure_ascii=False)) > 11000:   # about 3k tokens: drop the chart tops first, then findings past 2
        for s in out["sections"]:
            s.pop("top", None)
        for s in out["sections"]:
            s["findings"] = s["findings"][:2]
    return out


# ------------------------------------------------------------------ routes

def _money(ctx) -> bool:
    return not (ctx or {}).get("nomoney")


@route_get("desk/campaigns")
def _route_campaigns(root, q, ctx):
    return campaign_sets(root)


@route_get("desk/analysis")
def _route_analysis(root, q, ctx):
    q = q or {}
    return analyse(root, q.get("scope") or "account", q.get("from"), q.get("to"),
                   include_early=str(q.get("early") or "") in ("1", "true", "yes"), money=_money(ctx))


@route_get("desk/brief")
def _route_brief(root, q, ctx):
    return brief(root, (q or {}).get("id") or "", money=_money(ctx))
