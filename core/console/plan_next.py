"""Plan next (PRD-buyer-desk.md 5.4): a board of what to launch next, built from the whole account's history (the last
365 days of data), split into sale and non-sale days, and the two briefs drawn from it.

    board(root, money)               {"as_of", "window", "metric", "effect_unit", "goal", "confidence_rule", "periods",
                                      "numbers", "blocks", "ms"}
    brief(root, kind, money)         {"kind", "title", "markdown", "facts", "filename", "ai": False}
    ai_brief(root, kind, money)      the same, with the prose written by AI (core/console/explain.py) when it is there;
                                     the deterministic version otherwise (ai: False and a note)

    GET  /api/desk/plan
    GET  /api/desk/plan/brief?kind=creative|client
    POST /api/desk/plan/brief {kind, ai: true}

Blocks: who (audiences, funnel stage, age and gender, gender, regions), where (placements), what (formats, video
lengths, angles, hooks, talent, shots, model or product, offers, production, gaps and fatigue) and how (CBO or ABO,
launch budget, scale step, ads per ad set, ad sets per campaign, new creatives a month). Each block has a takeaway, a
"next" list and charts. A chart is one dimension ranked by the goal's metric, per period: "all", "sale" and "non_sale"
(sales calendar days, is_promo_day; a period with under 10% of the spend is left out; Meta gives age, gender and region
by whole month only, so those charts have "all" alone). An item:
    label, key, value (the goal metric), share (of the period's spend), spend, n (purchases), camps (campaigns it ran
    in), conf (insights' confidence rule), dir (good | bad | None against the period's baseline), eff (insights' effect
    in rupees a week, an estimate)
The slices, baselines, confidence and effects are insights' own helpers, so the numbers match the Analysis screen;
the words are fixed templates.

Fatigue (ad daily rows, ads launched inside the window): ROAS and click-through rate by week since launch, as an index
on the first two weeks, pooled over the ads that ran in both. A winner is a tested ad (its first 14 days spent at least
the account's cost per purchase) whose first 14 days had 3 or more purchases at or above the account's ROAS. Its life
is the days until its 2-week rolling ROAS fell under 70% of its first 14 days (or it stopped spending). New creatives a
month: the ads that carry 80% of the last 30 days' spend x 30 / a winner's median life in days / the share of tested
ads that became winners (what it takes to keep replacing the winners), capped by what the budget can test (20% of the
last 30 days' spend a month, one cost per purchase for each new ad).

Launch budget: campaigns that started inside the window, by their first 7 days' spend a day, in bands of the account's
cost per purchase; each band's goal metric over the first 14 days. Scale step: insights' budget section (each past
budget change and whether ROAS held 3 days after).
"""

from __future__ import annotations

import json
import math
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from core.console import api, insights
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post
from core.engine import currency as _cur

LONG_DAYS = 365
N_ITEMS = 8
N_SPLIT = 6
MIN_SHARE = insights.MIN_SHARE
SPLIT_MIN = 0.10                 # a period under 10% of the spend has no chart of its own
DECAY = 0.7                      # a winner has faded when its 2-week ROAS falls under 70% of its first 14 days
WINNER_DAYS = 14
TOP_SPEND = 0.8                  # the ads that carry 80% of recent spend are the ones to keep replacing
RECENT_DAYS = 30
TEST_SHARE = 0.2                 # share of spend a test may take (core/console/experiments.py uses the same)

PERIOD_NAMES = {"all": "All days", "sale": "Sale days", "non_sale": "Other days"}
ELEMENTS = {"el_angle": ("angle", "Angle"), "el_hook_type": ("hook_type", "Hook"), "el_talent": ("talent", "Talent"),
            "el_v2_shot_type": ("shot_type", "Shot"), "el_offer_type": ("offer_type", "Offer"),
            "el_production": ("production", "Production")}
DESIGN_FORMATS = {"video": "Video", "single_image": "Static", "carousel": "Carousel"}
TESTABLE_FORMATS = {"video": "Video", "single_image": "Image", "carousel": "Carousel", "catalog_dpa": "Catalogue"}
PERSON_SHOTS = {"model_shot", "hands_or_try_on", "lifestyle_scene", "group_shot"}
PRODUCT_SHOTS = {"product_only_packshot", "flat_lay", "close_up_detail", "catalogue_grid"}
FALLBACK_TAXONOMY = {
    "angle": ["self_reward", "gift", "investment_value", "craft_quality", "design_uniqueness", "everyday_wear",
              "festive_tradition", "price_deal", "trust_proof", "newness_launch", "status_luxury"],
    "hook_type": ["product_closeup", "model_wearing", "hand_try_on", "unboxing", "text_question", "offer_first",
                  "testimonial_review", "founder_or_maker", "process_craft", "lifestyle_scene", "festival_moment",
                  "gifting_moment", "comparison", "pov_creator", "catalogue_grid"],
    "talent": ["none", "hands_only", "model", "creator_ugc", "founder_or_staff", "multiple_people"],
    "offer_type": ["none", "percent_off", "flat_off", "free_gift", "emi", "free_shipping", "sale_event_no_number", "code"],
    "production": ["studio_photo", "studio_video", "ugc_phone", "lifestyle_shoot", "motion_graphics", "catalogue_template",
                   "ai_generated"],
    "shot_type": ["model_shot", "product_only_packshot", "flat_lay", "close_up_detail", "hands_or_try_on", "lifestyle_scene",
                  "group_shot", "text_or_graphic_card", "catalogue_grid"]}
# Meta's placement sizes: the aspect ratio each placement family wants (Meta ads guide, 2026)
SPECS = [("9:16", "1080 x 1920", "Reels and stories", "Keep text and logos out of the top 14% and bottom 20% (the app's own buttons sit there)."),
         ("4:5", "1080 x 1350", "Feeds (Facebook and Instagram) and explore", "The main feed size; it also fills most of a phone screen."),
         ("1:1", "1080 x 1080", "Carousel cards, right column, search and Audience Network", "Square; also the safe fallback for any placement.")]

_s = insights


def _f(v) -> float:
    return insights._f(v)


def _r(v, nd=2):
    return insights._r(v, nd)


def _nd(c) -> int:
    return 0 if c.metric == "cpa" else 2


def _clean(v) -> str:
    return str(v if v is not None else "unknown").replace("_", " ").strip()


# ------------------------------------------------------------------ slices into chart items

def _periods(df: pd.DataFrame):
    """(name, part) for all days, sale days and other days; a period under 10% of the spend is skipped."""
    yield "all", df
    if df is None or df.empty or "sale" not in df:
        return
    tot = float(df["spend"].sum())
    for name, flag in (("sale", True), ("non_sale", False)):
        part = df[df["sale"] == flag]
        if tot > 0 and float(part["spend"].sum()) >= SPLIT_MIN * tot:
            yield name, part


def _order(items: list[dict], c) -> list[dict]:
    if c.metric == "cpa":
        return sorted(items, key=lambda x: (x["value"] is None, x["value"] if x["value"] is not None else 0))
    return sorted(items, key=lambda x: (x["value"] is None, -(x["value"] or 0)))


def _item(sl: dict, c, camps: dict) -> dict:
    k = sl["key"]
    key = "|".join(map(str, k)) if isinstance(k, tuple) else str(k)
    return {"label": sl["label"], "key": key, "value": _r(sl["value"], _nd(c)), "share": _r(sl["share"], 3),
            "spend": _r(sl["spend"], 0), "n": _r(sl["purchases"], 0), "camps": int(camps.get(k, 0)) if camps else None,
            "conf": sl["confidence"], "dir": sl["direction"],
            "eff": _r(sl["effect"], 0) if sl.get("effect") is not None else None}


def _dim(df: pd.DataFrame, key, c, label=None, days: int | None = None, n: int = N_ITEMS, keep_small: bool = False,
         split: bool = True) -> dict:
    """One dimension per period: the items (top by spend, then ranked by the goal metric), the baseline, the slices."""
    label = label or insights._label
    out, raw = {}, {}
    if df is None or df.empty:
        return {"periods": {}, "slices": {}}
    for name, part in _periods(df) if split else [("all", df)]:
        if part.empty or float(part["spend"].sum()) <= 0:
            continue
        d = days if days is not None and name == "all" else (part["date"].nunique() if "date" in part else (days or 30))
        base = insights._sums(part)
        sl = insights._slices(part, key, c, base, max(int(d), 1), label)
        if not sl:
            continue
        camps = {}
        if "campaign_id" in part:
            g = part[part["spend"] > 0].groupby(key)["campaign_id"].nunique()
            camps = {k: v for k, v in g.items()}
        big = [s for s in sl if keep_small or s["share"] >= MIN_SHARE] or sl[:3]
        items = _order([_item(s, c, camps) for s in big[:n if name == "all" else N_SPLIT]], c)
        out[name] = {"baseline": _r(insights._val(base, c.metric), _nd(c)), "items": items}
        raw[name] = sl
    return {"periods": out, "slices": raw}


def _chart(cid: str, title: str, dim: dict, c, what: str, help_: str | None = None, note: str | None = None,
           kind: str = "metric") -> dict | None:
    if not dim["periods"]:
        return None
    sl = dim["slices"].get("all") or []
    return {"id": cid, "title": title, "kind": kind, "metric": c.metric, "help": help_, "note": note,
            "takeaway": insights._takeaway([s for s in sl if s["share"] >= MIN_SHARE] or sl, c, what),
            "periods": dim["periods"]}


def _firm(sl: list[dict], direction: str) -> list[dict]:
    """Slices with a clear read (likely or strong) in one direction, biggest effect first."""
    out = [s for s in sl if s["direction"] == direction and s["confidence"] != "early" and s["share"] >= MIN_SHARE]
    return sorted(out, key=lambda s: (insights.CONF_RANK[s["confidence"]], -abs(s["effect"] or 0)))


def _mt(v, c) -> str:
    return insights._mtxt(v, c.metric)


def _inr(v) -> str:
    return insights._inr(v)


def _pct(v) -> str:
    return insights._pct(v)


def _vs(s: dict, c) -> str:
    return f"{_mt(s['value'], c)} vs {_mt(s['baseline'], c)}"


def _from(s: dict, camps: int | None = None) -> str:
    return (f"From {camps} campaign{'s' if camps != 1 else ''} / " if camps else "From ") + f"{_inr(s['spend'])} spend"


# ------------------------------------------------------------------ frames

def _placements(con, c) -> pd.DataFrame:
    sql = ("SELECT CAST(date_start AS VARCHAR) date, CAST(campaign_id AS VARCHAR) campaign_id, coalesce(publisher_platform, 'unknown') pf, "
           "coalesce(platform_position, 'unknown') pos, attribution_setting, "
           + ", ".join(f"coalesce(try_cast({k} AS DOUBLE), 0) {k}" for k in insights.SUMS)
           + " FROM raw.meta_campaign_daily_by_placement WHERE CAST(date_start AS VARCHAR) BETWEEN ? AND ?")
    if not insights._cols(con, "raw", "meta_campaign_daily_by_placement"):
        return pd.DataFrame()
    df = insights._q(con, insights._one_sql(sql, "campaign_id", ["campaign_id", "date", "pf", "pos"]), [c.frm, c.to])
    if df.empty:
        return df
    df = insights._gp(df, c)
    df["sale"] = df["date"].str[:10].isin(c.promo)
    return df


def _adset_meta(con) -> pd.DataFrame:
    cols = insights._cols(con, "main", "adset_audiences")
    if not cols:
        return pd.DataFrame(columns=["adset_id", "audience_type", "funnel_stage", "budget_level"])
    return insights._q(con, "SELECT " + insights._sel(cols, {
        "adset_id": ("adset_id", "CAST(adset_id AS VARCHAR)"), "audience_type": ("audience_type", "coalesce(audience_type, 'unknown')"),
        "funnel_stage": ("funnel_stage", "coalesce(funnel_stage, 'unknown')"),
        "budget_level": ("budget_level", "budget_level")}) + " FROM main.adset_audiences")


def _elements(con) -> pd.DataFrame:
    cols = insights._cols(con, "main", "ad_elements")
    want = [k for k in ELEMENTS if k in cols]
    if "el_angle" not in cols or not want:
        return pd.DataFrame()
    return insights._q(con, "SELECT CAST(ad_id AS VARCHAR) ad_id, " + ", ".join(want)
                       + " FROM main.ad_elements WHERE el_angle IS NOT NULL")


def _taxonomy() -> dict:
    try:
        from core.engine.workspace import AGENT_DIR
        t = json.loads((AGENT_DIR / "skills" / "creative-intel" / "taxonomy.json").read_text(encoding="utf-8"))
        out = {k: v.get("values") for k, v in (t.get("fields") or {}).items() if isinstance(v, dict) and v.get("values")}
        out.update({k: v.get("values") for k, v in (t.get("v2_fields") or {}).items() if isinstance(v, dict) and v.get("values")})
        return {k: [x for x in vals if x not in ("other", "mixed")] for k, vals in out.items()}
    except Exception:
        return FALLBACK_TAXONOMY


# ------------------------------------------------------------------ fatigue and the creatives a month

def _fatigue(ads: pd.DataFrame, c) -> dict | None:
    cols = ["spend", "impressions", "link_clicks", "purchases", "purchase_value"]
    if ads.empty or not all(k in ads for k in cols):
        return None
    d = ads.loc[ads["spend"] > 0, ["ad_id", "date", *cols]].copy()
    if d.empty:
        return None
    d["date"] = d["date"].str[:10]
    first = d.groupby("ad_id")["date"].min()
    launched = first[first > c.long_frm]
    d = d[d["ad_id"].isin(launched.index)]
    if d.empty:
        return None
    d["age"] = (pd.to_datetime(d["date"]) - pd.to_datetime(d["ad_id"].map(launched))).dt.days
    d["wk"] = d["age"] // 7
    w = d.groupby(["ad_id", "wk"])[cols].sum().reset_index()
    tot = insights._sums(ads)
    acct_roas = tot["purchase_value"] / tot["spend"] if tot["spend"] else None
    # the curve: weeks 0-1 pooled as the base
    f14 = d[d["age"] < WINNER_DAYS].groupby("ad_id")[cols].sum()
    curve = []
    for k in range(0, 13):
        wk = w[w["wk"] == k].set_index("ad_id")
        ids = f14.index.intersection(wk.index)
        if len(ids) < 5:
            break
        b, a = f14.loc[ids], wk.loc[ids]
        ctr_b = b["link_clicks"].sum() / b["impressions"].sum() if b["impressions"].sum() else None
        ctr_a = a["link_clicks"].sum() / a["impressions"].sum() if a["impressions"].sum() else None
        roas_b = b["purchase_value"].sum() / b["spend"].sum() if b["spend"].sum() else None
        roas_a = a["purchase_value"].sum() / a["spend"].sum() if a["spend"].sum() else None
        curve.append({"week": k, "ads": int(len(ids)), "ctr": _r(ctr_a / ctr_b, 2) if ctr_a is not None and ctr_b else None,
                      "roas": _r(roas_a / roas_b, 2) if roas_a is not None and roas_b else None})
    cpa = c.acct_cpa or 0
    tested = f14[f14["spend"] >= cpa] if cpa else f14[f14["purchases"] > 0]
    roas14 = tested["purchase_value"] / tested["spend"].where(tested["spend"] > 0)
    win_ids = list(tested.index[(tested["purchases"] >= 3) & (roas14 >= (acct_roas or 0))])
    last_day = c.to
    lives, running = [], 0
    for ad in win_ids:
        r = w[w["ad_id"] == ad].sort_values("wk").set_index("wk")
        start = f14.loc[ad]
        bar = DECAY * (start["purchase_value"] / start["spend"])
        life = None
        top = int(r.index.max())
        for k in range(2, top + 1):
            sp = r["spend"].reindex([k - 1, k]).fillna(0).sum()
            pv = r["purchase_value"].reindex([k - 1, k]).fillna(0).sum()
            if sp > 0 and pv / sp < bar:
                life = k * 7
                break
        if life is None:
            ages = d.loc[d["ad_id"] == ad, "age"]
            life = int(ages.max()) + 1
            if str(d.loc[d["ad_id"] == ad, "date"].max()) >= insights._day(last_day, -6):
                running += 1
        lives.append(life)
    recent = ads[(ads["date"].str[:10] >= insights._day(c.to, -(RECENT_DAYS - 1))) & (ads["spend"] > 0)]
    live_core = None
    if not recent.empty:
        by = recent.groupby("ad_id")["spend"].sum().sort_values(ascending=False)
        live_core = int((by.cumsum() / by.sum() < TOP_SPEND).sum() + 1)
    life_days = int(pd.Series(lives).median()) if lives else None
    hit = len(win_ids) / len(tested) if len(tested) else None
    need = None
    if life_days and hit and live_core:
        need = int(math.ceil(live_core * 30 / max(life_days, 7) / max(hit, 0.05)))
    spend_day = float(recent["spend"].sum()) / RECENT_DAYS if not recent.empty else 0.0
    afford = int(TEST_SHARE * spend_day * 30 // cpa) if cpa else None
    per_month = min(x for x in (need, afford) if x) if (need or afford) else None
    return {"curve": curve, "launched": int(len(launched)), "tested": int(len(tested)), "winners": len(win_ids),
            "hit_rate": _r(hit, 3), "life_days": life_days, "still_running": running, "live_core": live_core,
            "replace_need": need, "affordable": afford, "per_month": per_month, "decay": DECAY}


def _fatigue_note(fz: dict | None) -> str | None:
    if not fz or not fz.get("life_days"):
        return None
    run = f", {fz['still_running']} still running" if fz.get("still_running") else ""
    return (f"Winners last about {fz['life_days']} days before ROAS drops by a third ({fz['winners']} winners of "
            f"{fz['tested']} tested ads{run}).")


# ------------------------------------------------------------------ how: launch budget, structure

def _launches(ads: pd.DataFrame, c) -> tuple[dict, list[dict]]:
    """Campaigns that started inside the window, by their first week's spend a day (bands of the account's cost per
    purchase), and the goal metric over their first 14 days."""
    if ads.empty:
        return {"periods": {}, "slices": {}}, []
    g = ads.groupby(["campaign_id", "date"])[[*insights.SUMS, "gross_profit"]].sum(min_count=1).reset_index()
    g["date"] = g["date"].str[:10]
    first = g[g["spend"] > 0].groupby("campaign_id")["date"].min()
    first = first[first > c.long_frm]
    if first.empty:
        return {"periods": {}, "slices": {}}, []
    g = g[g["campaign_id"].isin(first.index)].copy()
    g["age"] = (pd.to_datetime(g["date"]) - pd.to_datetime(g["campaign_id"].map(first))).dt.days
    wk = g[g["age"] < 7].groupby("campaign_id")["spend"].sum() / 7
    cpa = c.acct_cpa or float(wk.median() or 1)
    edges = [0.5 * cpa, cpa, 2 * cpa]
    names = [f"Under {_inr(edges[0])} a day", f"{_inr(edges[0])} to {_inr(edges[1])} a day",
             f"{_inr(edges[1])} to {_inr(edges[2])} a day", f"Over {_inr(edges[2])} a day"]

    def band(v):
        for e, nm in zip(edges, names):
            if v < e:
                return nm
        return names[-1]
    g["band"] = g["campaign_id"].map(lambda x: band(_f(wk.get(x))))
    early = g[(g["age"] < WINNER_DAYS) & (g["date"] <= c.to)]
    dim = _dim(early.assign(sale=False), "band", c, label=str, days=WINNER_DAYS, split=False, keep_small=True)
    order = {nm: i for i, nm in enumerate(names)}
    for p in dim["periods"].values():
        p["items"].sort(key=lambda x: order.get(x["label"], 9))
        for it in p["items"]:
            it["eff"] = None
    rows = [{"campaign_id": k, "start": v, "first_week_per_day": _r(wk.get(k), 0)} for k, v in first.items()]
    return dim, rows


def _structure(ads: pd.DataFrame, meta: pd.DataFrame, c) -> dict:
    if ads.empty:
        return {}
    live = ads[ads["spend"] > 0]
    n_ads = live.groupby("adset_id")["ad_id"].nunique()
    n_sets = live.groupby("campaign_id")["adset_id"].nunique()
    lv = {}
    if not meta.empty and "budget_level" in meta:
        lv = {str(k): insights._norm_level(v) for k, v in zip(meta["adset_id"], meta["budget_level"])}
    df = ads.assign(
        budget=ads["adset_id"].map(lambda x: lv.get(str(x)) or "Unknown"),
        ads_bucket=ads["adset_id"].map(lambda x: insights._bucket(int(n_ads.get(x, 0)), [(2, "1-2 ads per ad set"), (5, "3-5 ads per ad set")], "6+ ads per ad set")),
        sets_bucket=ads["campaign_id"].map(lambda x: insights._bucket(int(n_sets.get(x, 0)), [(1, "1 ad set"), (3, "2-3 ad sets")], "4+ ad sets")))
    return {"budget": _dim(df, "budget", c, label=lambda k: {"CBO": "CBO campaigns", "ABO": "ABO campaigns"}.get(str(k), "Budget level unknown")),
            "ads": _dim(df, "ads_bucket", c, label=str, keep_small=True),
            "sets": _dim(df, "sets_bucket", c, label=lambda k: f"Campaigns with {k}", keep_small=True)}


# ------------------------------------------------------------------ the board

def board(root: Path, money: bool = True) -> dict:
    root = Path(root)
    return insights._cached(insights._cache_key(root, "plan_board", bool(money)), lambda: _board(root, money))


def _context(root: Path, con, money: bool):
    last = insights._last_date(con)
    if last is None:
        raise ValueError("no Meta days in the warehouse yet")
    return insights._context(root, con, "account", insights._day(last, -(LONG_DAYS - 1)), last, None, money)


def _board(root: Path, money: bool) -> dict:
    t0 = time.perf_counter()
    con = api._ro(root)
    try:
        c = _context(root, con, money)
        ads = insights._ad_frame(con, c)
        meta = _adset_meta(con)
        cm = insights._once(root, "creative_meta", lambda: insights._creative_meta(con))
        el = _elements(con)
        pl = _placements(con, c)
        ag, ag_w = insights._monthly(con, c, "meta_campaign_monthly_by_age_gender", ["age", "gender"])
        rg, rg_w = insights._monthly(con, c, "meta_campaign_monthly_by_region", ["region"])
        # the budget and copy sections are insights' own (what analyse() runs for the same window)
        bsec = insights._sec_budget(root, con, c, ads, {}, {"live": []}, False)
        csec = insights._sec_copy(c, ads, cm, False)
    finally:
        con.close()
    tot = insights._sums(ads) if not ads.empty else {k: 0.0 for k in insights.SUMS} | {"gross_profit": None}
    first = max(c.frm, str(ads["date"].min())[:10]) if not ads.empty else c.frm   # the history may be shorter than a year
    days = insights._ndays(first, c.to)
    periods = {"all": {"days": days, "spend": _r(tot["spend"], 0)}}
    if not ads.empty:
        for name, part in list(_periods(ads))[1:]:
            periods[name] = {"days": int(part["date"].nunique()), "spend": _r(part["spend"].sum(), 0)}
    fz = _fatigue(ads, c)
    blocks = [_who(ads, meta, ag, ag_w, rg, rg_w, c), _where(pl, c), _what(ads, cm, el, c, fz),
              _how(ads, meta, bsec, c, fz)]
    numbers = {"spend": _r(tot["spend"], 0), "purchases": _r(tot["purchases"], 0), "revenue": _r(tot["purchase_value"], 0),
               "roas": _r(insights._val(tot, "roas"), 2), "cpa": _r(insights._val(tot, "cpa"), 0),
               "value": _r(insights._val(tot, c.metric), _nd(c)),
               "per_month": fz.get("per_month") if fz else None, "life_days": fz.get("life_days") if fz else None,
               "campaigns": int(ads.loc[ads["spend"] > 0, "campaign_id"].nunique()) if not ads.empty else 0}
    if c.money and c.win is not None:
        numbers["poas"] = _r(insights._val(tot, "poas"), 2)
    bps = _blueprints(blocks, numbers, c)
    pqueue = _production_queue(blocks, numbers)
    return {"as_of": c.last, "window": {"from": first, "to": c.to, "days": days}, "metric": c.metric,
            "effect_unit": c.unit, "goal": {"first": c.first, "mode_line": c.goal.get("mode_line")},
            "baseline": _r(insights._val(tot, c.metric), _nd(c)), "confidence_rule": insights.CONFIDENCE_RULE,
            "periods": periods, "period_names": PERIOD_NAMES, "numbers": numbers, "blocks": blocks,
            "blueprints": bps, "production_queue": pqueue,
            "copy": {"takeaway": csec.get("takeaway"), "findings": [{"text": f["text"], "dir": f["direction"], "conf": f["confidence"]}
                                                                  for f in csec.get("findings") or []]},
            "ms": round((time.perf_counter() - t0) * 1000)}


def _blueprints(blocks: list[dict], numbers: dict, c) -> list[dict]:
    """3 concrete, ready-to-launch campaign blueprints derived from Who / Where / What / How."""
    by_id = {b["id"]: b for b in blocks}
    who, where, what, how = by_id.get("who") or {}, by_id.get("where") or {}, by_id.get("what") or {}, by_id.get("how") or {}
    top_auds = _items(who, "audiences")
    top_ages = _items(who, "age_gender")
    top_fmts = _items(what, "formats")
    top_hooks = _items(what, "hook_type")
    top_angles = _items(what, "angle")
    best_aud = next((x for x in top_auds if x.get("dir") == "good"), top_auds[0] if top_auds else None)
    best_age = next((x for x in top_ages if x.get("dir") == "good"), top_ages[0] if top_ages else None)
    best_fmt = next((x for x in top_fmts if x.get("dir") == "good"), top_fmts[0] if top_fmts else None)
    best_hook = next((x for x in top_hooks if x.get("dir") == "good"), top_hooks[0] if top_hooks else None)
    best_angle = next((x for x in top_angles if x.get("dir") == "good"), top_angles[0] if top_angles else None)
    keep_pl = [x["label"] for x in (where.get("include") or [])[:4]] or ["Instagram feed", "Instagram reels", "Facebook feed"]
    drop_pl = [x["label"] for x in (where.get("exclude") or [])[:3]]
    cpa = float(numbers.get("cpa") or 5000)
    base_budget = max(2000, min(15000, int(round(cpa * 0.6 / 500) * 500)))
    test_budget = max(1500, min(6000, int(round(base_budget * 0.6 / 500) * 500)))

    # Blueprint 1: Scale #1 proven winner
    fmt_lbl = (best_fmt or {}).get("label", "Video / Static")
    hook_lbl = _human("hook_type", (best_hook or {}).get("label", "Product close-up"))
    angle_lbl = _human("angle", (best_angle or {}).get("label", "Craft quality"))
    age_lbl = (best_age or {}).get("label", "Women 25-65")
    eff_scale = (best_aud or {}).get("eff") or (best_fmt or {}).get("eff")
    bp1 = {
        "id": "bp-scale-winner",
        "tag": "Scale winner",
        "title": f"Scale {fmt_lbl} · {hook_lbl}",
        "why": f"Doubles down on your highest-converting segment ({age_lbl}) on winning placements while locking out losers.",
        "audience": f"Broad · {age_lbl} (exclude past buyers)",
        "placements": ", ".join(keep_pl[:3]) + (f" (exclude {', '.join(drop_pl[:2])})" if drop_pl else ""),
        "creative_spec": f"3-4 ads · {fmt_lbl} · 9:16 Reels + 4:5 Feed · Angle: {angle_lbl}",
        "daily_budget": base_budget,
        "weekly_upside": eff_scale,
        "launch_payload": {
            "title": f"Scale {fmt_lbl} ({hook_lbl})",
            "prompt": f"Scale {fmt_lbl} with {hook_lbl} hook and {angle_lbl} angle targeting {age_lbl} at {_cur.sym()}{base_budget}/day",
            "campaign": {"name": f"Scale {fmt_lbl} {hook_lbl}"[:42], "stage": "TOF", "budget_level": "CBO", "daily_budget": base_budget},
            "adsets": [{"name": f"Broad - {age_lbl}", "preset": "broad", "gender": "women" if "women" in age_lbl.lower() else "all", "age_min": 25, "age_max": 65}],
        },
    }

    # Blueprint 2: High-ROAS Retargeting Refresh
    ret_row = next((x for x in top_auds if "retarget" in str(x.get("label", "")).lower()), None)
    ret_roas = f" ({_val_txt(ret_row['value'], c.metric)})" if ret_row and ret_row.get("value") is not None else ""
    bp2 = {
        "id": "bp-retarget-refresh",
        "tag": "Capture warm demand",
        "title": f"BOF Retargeting Refresh{ret_roas}",
        "why": "Converts website visitors, ATCs & IG engagers with fresh proof/offer creatives before ad fatigue sets in.",
        "audience": "Retargeting (180d visitors + ATC + 365d engagers, exclude buyers)",
        "placements": ", ".join(keep_pl[:3]),
        "creative_spec": "3 ads · Social proof + Offer / Trust · 4:5 Feed & 9:16 Stories",
        "daily_budget": test_budget,
        "weekly_upside": (ret_row or {}).get("eff"),
        "launch_payload": {
            "title": "BOF Retargeting Refresh",
            "prompt": f"BOF retargeting refresh for warm visitors and engagers with trust proof and offer at {_cur.sym()}{test_budget}/day",
            "campaign": {"name": "BOF Retargeting Refresh", "stage": "BOF", "budget_level": "CBO", "daily_budget": test_budget},
            "adsets": [{"name": "Retargeting - Warm Visitors & Engagers", "preset": "retargeting", "gender": "women", "age_min": 25, "age_max": 65}],
        },
    }

    # Blueprint 3: Untapped Gap / Format Test
    gaps = what.get("gaps") or []
    first_gap_cat, first_gap_val = "angle", "gifting / unboxing"
    if isinstance(gaps, dict):
        for gk in ("hook_type", "angle", "formats", "talent"):
            vals = gaps.get(gk) or []
            if vals:
                first_gap_cat, first_gap_val = gk, str(vals[0])
                break
    elif isinstance(gaps, list):
        for g in gaps:
            if isinstance(g, dict):
                vals = g.get("never_tried") or g.get("items") or []
                if vals:
                    first_gap_cat = str(g.get("title") or g.get("id") or "angle").lower()
                    v0 = vals[0]
                    first_gap_val = str(v0.get("label") if isinstance(v0, dict) else v0)
                    break
    bp3 = {
        "id": "bp-gap-test",
        "tag": "New growth pocket",
        "title": f"Test untested {first_gap_cat.replace('_', ' ')}: {first_gap_val}",
        "why": "Your account has 0 spend on this proven D2C creative angle — low-cost controlled test on your best placements.",
        "audience": f"Broad · {age_lbl} (clean test cell)",
        "placements": ", ".join(keep_pl[:2]) + " (manual, Meta enhancements OFF)",
        "creative_spec": f"3 new variants · {first_gap_val} · 9:16 + 4:5 cuts",
        "daily_budget": test_budget,
        "weekly_upside": None,
        "launch_payload": {
            "title": f"Test {first_gap_val}",
            "prompt": f"Controlled test campaign for {first_gap_val} creative angle at {_cur.sym()}{test_budget}/day",
            "campaign": {"name": f"Test {first_gap_val}"[:42], "stage": "TOF", "budget_level": "CBO", "daily_budget": test_budget},
            "adsets": [{"name": f"Broad Test - {first_gap_val}"[:48], "preset": "broad", "gender": "women", "age_min": 25, "age_max": 65}],
        },
    }
    # PRD 21: only a blueprint built from the account's own numbers may go to the Agent Board
    miss1 = [k for k, v in (("format", best_fmt), ("age group", best_age), ("cost per purchase", numbers.get("cpa")))
             if not v]
    bp1.update(grounded=not miss1, missing=miss1)
    bp2.update(grounded=bool(ret_row and numbers.get("cpa")),
               missing=[] if ret_row and numbers.get("cpa") else ["a retargeting audience with results"])
    found_gap = (first_gap_cat, first_gap_val) != ("angle", "gifting / unboxing")
    miss3 = [k for k, v in (("an untried creative idea", found_gap), ("age group", best_age),
                            ("cost per purchase", numbers.get("cpa"))) if not v]
    bp3.update(grounded=not miss3, missing=miss3)
    return [bp1, bp2, bp3]


def _production_queue(blocks: list[dict], numbers: dict) -> list[dict]:
    """Concrete monthly creative deliverables based on fatigue velocity & top-performing creative elements."""
    by_id = {b["id"]: b for b in blocks}
    what = by_id.get("what") or {}
    per_mo = max(6, int(numbers.get("per_month") or 8))
    top_hooks = [_human("hook_type", x["label"]) for x in _items(what, "hook_type")[:3]] or ["Model wearing", "Text question", "Close-up detail"]
    top_angles = [_human("angle", x["label"]) for x in _items(what, "angle")[:3]] or ["Self reward", "Festive tradition", "Craft quality"]
    top_shots = [_human("v2_shot_type", x["label"]) for x in _items(what, "v2_shot_type")[:3]] or ["Model shot", "Close-up detail", "Hands try-on"]
    alloc = _alloc(per_mo, {"reels": 0.45, "feed_vid": 0.25, "static": 0.30})
    return [
        {"deliverable": "Vertical Reels / Stories Video", "aspect": "9:16 (1080×1920)", "qty": max(2, alloc["reels"]),
         "hook": top_hooks[0], "angle": top_angles[0], "shot": top_shots[0], "placement": "IG/FB Reels & Stories"},
        {"deliverable": "Feed Portrait Video / Motion", "aspect": "4:5 (1080×1350)", "qty": max(2, alloc["feed_vid"]),
         "hook": top_hooks[1] if len(top_hooks) > 1 else top_hooks[0], "angle": top_angles[1] if len(top_angles) > 1 else top_angles[0],
         "shot": top_shots[1] if len(top_shots) > 1 else top_shots[0], "placement": "IG/FB Feed & Explore"},
        {"deliverable": "High-Contrast Static / Carousel", "aspect": "4:5 & 1:1", "qty": max(2, alloc["static"]),
         "hook": top_hooks[2] if len(top_hooks) > 2 else "Offer / price anchor", "angle": top_angles[2] if len(top_angles) > 2 else top_angles[0],
         "shot": top_shots[2] if len(top_shots) > 2 else "Close-up detail", "placement": "Feeds, Explore & BOF"},
    ]


def _block(bid: str, title: str, charts: list, takeaway: str, nxt: list[str], **extra) -> dict:
    return {"id": bid, "title": title, "takeaway": takeaway, "next": [x for x in nxt if x][:4],
            "charts": [x for x in charts if x], **extra}


def _lead(cands: list[tuple[dict, str]], c, fallback: str) -> str:
    """The block's takeaway: its biggest clear read."""
    best = sorted([x for x in cands if x[0]["direction"] and x[0]["confidence"] != "early" and x[0]["share"] >= MIN_SHARE],
                  key=lambda x: (-abs(x[0]["effect"] or 0), insights.CONF_RANK[x[0]["confidence"]]))
    if not best:
        return fallback
    s, _ = best[0]
    return insights._text(s, c, "for the account")


def _who(ads, meta, ag, ag_w, rg, rg_w, c) -> dict:
    df = ads.merge(meta[["adset_id", "audience_type", "funnel_stage"]], on="adset_id", how="left") if not ads.empty else ads
    if not df.empty:
        df["audience_type"] = df["audience_type"].fillna("unknown")
        df["funnel_stage"] = df["funnel_stage"].fillna("unknown")
    aud = _dim(df, "audience_type", c)
    fun = _dim(df, "funnel_stage", c, label=lambda k: f"Funnel stage {k}")
    lab = lambda k: f"{insights.GENDER.get(str(k[1]), insights._label(k[1]))} {k[0]}"
    age = _dim(ag, ["age", "gender"], c, label=lab, days=ag_w["days"], split=False) if not ag.empty else {"periods": {}, "slices": {}}
    gen = _dim(ag, "gender", c, label=lambda k: insights.GENDER.get(str(k), insights._label(k)), days=ag_w["days"], split=False) if not ag.empty else {"periods": {}, "slices": {}}
    charts = [_chart("audiences", "Audience type", aud, c, "audience", "Broad, interest, lookalike, retargeting and past buyers, by ad set. [[audiences]]"),
              _chart("funnel", "Funnel stage", fun, c, "funnel stage", "Top (TOF), middle (MOF) and bottom (BOF) of the funnel. [[funnel-stage]]"),
              _chart("age_gender", "Age and gender", age, c, "age and gender", "Meta gives age and gender by whole month. [[age-gender]]",
                     note="Whole months only"),
              _chart("gender", "Gender", gen, c, "gender", "Meta gives gender by whole month. [[age-gender]]", note="Whole months only")]
    reg = None
    if not rg.empty and rg["spend"].sum() > 0:
        if rg["purchases"].sum() > 0:
            reg = _chart("regions", "Regions", _dim(rg, "region", c, days=rg_w["days"], split=False), c, "region",
                         "Spend and sales by region, by whole month. [[regions-devices]]")
        else:
            base = insights._sums(rg)
            sl = insights._slices(rg, "region", c, base, rg_w["days"])
            cc = rg[rg["spend"] > 0].groupby("region")["campaign_id"].nunique().to_dict()
            items = [{"label": s["label"], "key": str(s["key"]), "value": _r(s["share"], 3), "share": _r(s["share"], 3),
                      "spend": _r(s["spend"], 0), "n": None, "camps": int(cc.get(s["key"], 0)), "conf": None, "dir": None, "eff": None}
                     for s in sl[:N_ITEMS]]
            reg = {"id": "regions", "title": "Regions (spend only)", "kind": "share", "metric": "share",
                   "help": "Meta gives no purchases by region for this account, so this shows where the spend goes. [[regions-devices]]",
                   "note": "No purchases by region", "takeaway": "Most spend goes to " + ", ".join(f"{s['label']} ({_pct(s['share'])})" for s in sl[:3]) + ".",
                   "periods": {"all": {"baseline": None, "items": items}}}
    charts.append(reg)
    cands = [(s, "audience") for s in aud["slices"].get("all", [])] + [(s, "age") for s in age["slices"].get("all", [])]
    nxt = []
    good_a = _firm(aud["slices"].get("all", []), "good")
    bad_a = _firm(aud["slices"].get("all", []), "bad")
    good_g = _firm(age["slices"].get("all", []), "good")
    bad_g = _firm(age["slices"].get("all", []), "bad")
    if good_a:
        s = good_a[0]
        nxt.append(f"Give more budget to {s['label'].lower()} ad sets ({_vs(s, c)}).")
    if bad_a:
        s = bad_a[0]
        nxt.append(f"Cut back {s['label'].lower()} ad sets ({_vs(s, c)}).")
    if good_g:
        s = good_g[0]
        nxt.append(f"Aim new ads at {s['label'].lower()} ({_mt(s['value'], c)} on {_pct(s['share'])} of spend).")
    if bad_g:
        bads = [s["label"].lower() for s in bad_g[:2]]
        nxt.append(f"Leave out {' and '.join(bads)} in new ad sets.")
    return _block("who", "Who", charts, _lead(cands, c, "Not enough audience data to rank yet."), nxt)


def _where(pl, c) -> dict:
    dim = _dim(pl, ["pf", "pos"], c, label=insights._placement_label) if not pl.empty else {"periods": {}, "slices": {}}
    sl = dim["slices"].get("all", [])
    good, bad = _firm(sl, "good"), _firm(sl, "bad")
    nxt = []
    if good:
        nxt.append("Keep: " + ", ".join(f"{s['label']} ({_mt(s['value'], c)})" for s in good[:3]) + ".")
    if bad:
        nxt.append("Exclude in new campaigns: " + ", ".join(f"{s['label']} ({_mt(s['value'], c)})" for s in bad[:3]) + ".")
    if not good and not bad and sl:
        nxt.append("No placement has a clear read yet: keep Advantage+ placements on.")
    inc = [{"label": s["label"], "value": _r(s["value"], _nd(c)), "spend": _r(s["spend"], 0), "conf": s["confidence"]} for s in good[:4]]
    exc = [{"label": s["label"], "value": _r(s["value"], _nd(c)), "spend": _r(s["spend"], 0), "conf": s["confidence"],
            "eff": _r(s["effect"], 0) if s.get("effect") is not None else None, "key": f"{s['key'][0]}:{s['key'][1]}"} for s in bad[:4]]
    return _block("where", "Where", [_chart("placements", "Placements", dim, c, "placement",
                                            "Where the ads showed, by day. [[placements]]")],
                  _lead([(s, "placement") for s in sl], c, "Not enough placement data to rank yet."), nxt, include=inc, exclude=exc)


def _model_product(v) -> str:
    v = str(v)
    if v in PERSON_SHOTS:
        return "Model or person"
    if v in PRODUCT_SHOTS:
        return "Product only"
    if v == "text_or_graphic_card":
        return "Text or graphic card"
    return "Mixed"


NOUN = {"el_angle": "angle", "el_hook_type": "hook", "el_talent": "talent", "el_v2_shot_type": "shot", "el_offer_type": "offer",
        "el_production": "production", "mp": "shot"}
NONE_PHRASE = {"el_talent": "no person on screen", "el_offer_type": "no offer"}


def _phrase(col: str, s: dict) -> str:
    """'text question hook', 'price deal angle', 'product only shot', 'videos under 10s'."""
    v = str(s["key"])
    if col == "format":
        return s["label"].lower()
    if v == "none" and col in NONE_PHRASE:
        return NONE_PHRASE[col]
    return f"{_clean(v).lower()} {NOUN.get(col, '')}".strip()


def _what(ads, cm, el, c, fz) -> dict:
    if ads.empty:
        return _block("what", "What", [], "No creative data yet.", [], gaps=[], fatigue=None, tagged_share=None)
    df = ads.merge(cm[["ad_id", "format", "video_lengths_s"]], on="ad_id", how="left")
    df["format"] = df["format"].fillna("unknown")
    df["length"] = [(insights._length_bucket(v) if f == "video" else None) for v, f in zip(df["video_lengths_s"], df["format"])]
    fmt = _dim(df, "format", c, label=lambda k: insights.FORMAT.get(str(k), insights._label(k)))
    vid = df[df["length"].notna()]
    ln = _dim(vid, "length", c, label=lambda k: f"Videos {str(k).lower()}") if not vid.empty else {"periods": {}, "slices": {}}
    charts = [_chart("formats", "Formats", fmt, c, "format", "Video, image, carousel and catalogue ads. [[creatives]]"),
              _chart("lengths", "Video length", ln, c, "video length", "Video ads by running time. [[creatives]]")]
    tagged = set(el["ad_id"]) if not el.empty else set()
    tot = df["spend"].sum()
    tshare = float(df.loc[df["ad_id"].isin(tagged), "spend"].sum() / tot) if tot else 0.0
    dims = {}
    if not el.empty:
        de = df.merge(el, on="ad_id", how="inner")
        for col, (_, name) in ELEMENTS.items():
            if col not in de:
                continue
            part = de.assign(**{col: de[col].fillna("none").astype(str)})
            part = part[part[col] != "none"] if col in ("el_angle", "el_hook_type", "el_v2_shot_type", "el_production") else part
            dims[col] = _dim(part, col, c, label=lambda k, n=name: f"{n}: {_clean(k)}")
            charts.append(_chart(col[3:], name if name != "Shot" else "Shot type", dims[col], c, name.lower(),
                                 f"{name} of the tagged ads ({_pct(tshare)} of spend is tagged). [[creative-elements]]",
                                 note=f"{_pct(tshare)} of spend tagged" if tshare < 0.5 else None))
        if "el_v2_shot_type" in de:
            mp = de.assign(mp=de["el_v2_shot_type"].map(_model_product))
            mp = mp[de["el_v2_shot_type"].notna()]
            dims["mp"] = _dim(mp, "mp", c, label=str)
            charts.append(_chart("model_product", "Model or product shot", dims["mp"], c, "shot",
                                 "A person wearing or using it, against the product alone. [[creative-elements]]"))
    # gaps: values never or barely tried
    gaps = []
    tax = _taxonomy()
    if not el.empty:
        de = df.merge(el, on="ad_id", how="inner")
        tspend = float(de["spend"].sum()) or 1.0
        for col, (field, name) in ELEMENTS.items():
            if col not in de:
                continue
            by = de.groupby(de[col].fillna("none").astype(str))["spend"].sum()
            for v in tax.get(field, []):
                sp = float(by.get(v, 0.0))
                if v == "none" or sp >= MIN_SHARE * tspend:
                    continue
                gaps.append({"element": name, "field": field, "value": v, "label": f"{name}: {_clean(v)}",
                             "spend": _r(sp, 0), "share": _r(sp / tspend, 4), "never": sp <= 0})
    fby = df.groupby("format")["spend"].sum()
    for k, name in TESTABLE_FORMATS.items():
        sp = float(fby.get(k, 0.0))
        if sp < MIN_SHARE * float(tot or 1):
            gaps.append({"element": "Format", "field": "format", "value": k, "label": f"Format: {name.lower()}",
                         "spend": _r(sp, 0), "share": _r(sp / float(tot or 1), 4), "never": sp <= 0})
    gaps.sort(key=lambda g: (not g["never"], g["element"] != "Format", g["spend"] or 0))
    # next
    nxt = []
    allf = fmt["slices"].get("all", []) + ln["slices"].get("all", [])
    good = _firm(allf, "good")
    if good:
        nxt.append(f"Make more {good[0]['label'].lower()} ({_vs(good[0], c)}).")
    eg = sorted([(col, s) for col, d in dims.items() for s in _firm(d["slices"].get("all", []), "good")],
                key=lambda x: -abs(x[1]["effect"] or 0))
    if eg:
        nxt.append("Lead with " + " and ".join(f"{_phrase(col, s)} ({_mt(s['value'], c)})" for col, s in eg[:2]) + ".")
    eb = sorted([(col, s) for col, d in dims.items() for s in _firm(d["slices"].get("all", []), "bad")]
                + [("format", s) for s in _firm(allf, "bad")], key=lambda x: -abs(x[1]["effect"] or 0))
    if eb:
        nxt.append("Avoid " + " and ".join(f"{_phrase(col, s)} ({_mt(s['value'], c)})" for col, s in eb[:2]) + ".")
    if gaps:
        nxt.append("Test what was never tried: " + ", ".join(g["label"].lower() for g in gaps[:2]) + ".")
    if fz and fz.get("per_month"):
        nxt.append(f"Plan about {fz['per_month']} new creatives a month (winners last about {fz['life_days']} days).")
    cands = [(s, "x") for s in allf] + [(s, "x") for d in dims.values() for s in d["slices"].get("all", [])]
    return _block("what", "What", charts, _lead(cands, c, "Not enough creative data to rank yet."), nxt,
                  gaps=gaps[:12], fatigue=fz, fatigue_note=_fatigue_note(fz), tagged_share=_r(tshare, 3))


def _how(ads, meta, bsec, c, fz) -> dict:
    st = _structure(ads, meta, c)
    launch, _rows = _launches(ads, c)
    charts = []
    nxt = []
    facts = []
    if st:
        sb = st["budget"]["slices"].get("all", [])
        big = [s for s in sb if s["share"] >= 0.05 and s["key"] in ("CBO", "ABO")]
        compared = len(big) > 1
        charts.append(_chart("budget_level", "CBO or ABO", st["budget"], c, "structure",
                             "Campaign budget (CBO) against ad set budgets (ABO). [[cbo-abo]]",
                             note=None if compared else "Never compared"))
        if compared:
            best = max(big, key=lambda s: (s["value"] or 0) * (-1 if c.metric == "cpa" else 1))
            nxt.append(f"Use {best['label'].replace(' campaigns', '')} for new campaigns ({_mt(best['value'], c)}).")
            facts.append({"label": "CBO or ABO", "value": best["label"].replace(" campaigns", ""), "sub": _mt(best["value"], c)})
        elif sb:
            only = sb[0]["label"].replace(" campaigns", "")
            nxt.append(f"All spend went to {only}: test the other way once before the next big launch.")
            facts.append({"label": "CBO or ABO", "value": only, "sub": "never compared"})
        charts.append(_chart("ads_per_adset", "Ads per ad set", st["ads"], c, "structure", "How many ads spent in each ad set. [[structure]]"))
        charts.append(_chart("adsets_per_campaign", "Ad sets per campaign", st["sets"], c, "structure",
                             "How many ad sets spent in each campaign. [[structure]]"))
        ga = _firm(st["ads"]["slices"].get("all", []), "good")
        if ga:
            nxt.append(f"Run {ga[0]['label'].replace(' per ad set', '')} in each ad set ({_mt(ga[0]['value'], c)}).")
            facts.append({"label": "Ads per ad set", "value": ga[0]["label"].replace(" per ad set", ""), "sub": _mt(ga[0]["value"], c)})
    if launch["periods"]:
        ch = _chart("launch_budget", "Launch budget", launch, c, "launch budget",
                    "New campaigns by their first week's spend a day, and how they did in their first 14 days. [[budget-pacing]]")
        ch["takeaway"] = None
        charts.append(ch)
        items = launch["periods"]["all"]["items"]
        ok = [i for i in items if (i["camps"] or 0) >= 3 and i["value"] is not None]
        if ok:
            best = (min if c.metric == "cpa" else max)(ok, key=lambda i: i["value"])
            nxt.append(f"Launch at {best['label'].lower()} ({_mt(best['value'], c)} in the first 14 days, {best['camps']} campaigns).")
            facts.append({"label": "Launch budget", "value": best["label"].replace(" a day", ""), "sub": f"{best['camps']} launches"})
    step_pct = _f(c.goal["floors"].get("max_budget_step_pct") or 20)
    if bsec and bsec.get("chart", {}).get("items"):
        rows = {r[0]: r for r in (bsec.get("table") or {}).get("rows") or []}
        items = []
        for it in bsec["chart"]["items"]:
            r = rows.get(it["label"]) or [None, None, None, None]
            items.append({"label": it["label"], "key": it["label"], "value": it["value"], "share": None, "spend": None,
                          "n": r[2], "camps": None, "conf": None, "dir": None if it.get("good") is None else ("good" if it["good"] else "bad"),
                          "eff": None, "changes": r[1]})
        charts.append({"id": "scale_step", "title": "Budget steps that held ROAS", "kind": "held", "metric": "held_share",
                       "help": "Share of clean budget changes after which ROAS held within 10%, 3 days later. [[budget-step]]",
                       "note": None, "takeaway": bsec.get("takeaway"),
                       "periods": {"all": {"baseline": 0.5, "items": items}}})
        learned = bsec.get("learned_step") or {}
        if learned.get("firm") and learned.get("step_pct"):
            step_pct = _f(learned["step_pct"])
        band = insights._band(step_pct)
        here = next((i for i in items if i["label"] == f"Raises of {band}" and i["n"] and i["value"] is not None), None)
        nxt.append(f"Raise budgets by up to {step_pct:g}% at a time"
                   + (f" (here {here['label'].lower()} held ROAS {round(here['value'] * here['n'])} of {here['n']} times)." if here else "."))
    facts.append({"label": "Scale step", "value": f"{step_pct:g}%", "sub": "a step"})
    if fz and fz.get("per_month"):
        facts.append({"label": "New creatives a month", "value": str(fz["per_month"]), "sub": f"winners last {fz['life_days']} days"})
        nxt.append(f"Plan {fz['per_month']} new creatives a month to replace fading winners.")
    cands = []
    for d in st.values() if st else []:
        cands += [(s, "x") for s in d["slices"].get("all", [])]
    return _block("how", "How", charts, _lead(cands, c, "Not enough structure history to rank yet."), nxt, facts=facts,
                  step_pct=step_pct)


# ------------------------------------------------------------------ briefs

def _items(b: dict, chart_id: str, period: str = "all") -> list[dict]:
    for ch in b.get("charts") or []:
        if ch["id"] == chart_id:
            return (ch["periods"].get(period) or {}).get("items") or []
    return []


def _blk(bd: dict, bid: str) -> dict:
    return next((b for b in bd["blocks"] if b["id"] == bid), {})


def _winners(items: list[dict], c, firm: bool = True) -> list[dict]:
    ok = [i for i in items if i["dir"] == "good" and (not firm or i["conf"] != "early")]
    return ok or ([i for i in items if i["dir"] == "good"] if firm else [])


def _losers(items: list[dict]) -> list[dict]:
    return sorted([i for i in items if i["dir"] == "bad" and i["conf"] != "early"], key=lambda i: -abs(i["eff"] or 0))


def _val_txt(v, metric) -> str:
    return insights._mtxt(v, metric)


def _d(iso) -> str:
    """2027-02-05 -> 5 Feb 2027"""
    try:
        x = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return str(iso)
    return f"{x.day} {x.strftime('%b')} {x.year}"


def _human(cid: str, label: str) -> str:
    """A chart label in plain words for a brief: 'Talent: none' -> 'no person on screen'."""
    v = label.split(": ", 1)[-1]
    if v == "none":
        return {"talent": "no person on screen (the product alone)", "offer_type": "no offer"}.get(cid, v)
    return v


def _alloc(n: int, weights: dict) -> dict:
    """Largest remainder: n slots over the weights."""
    tot = sum(weights.values())
    if n <= 0 or tot <= 0:
        return {k: 0 for k in weights}
    raw = {k: n * w / tot for k, w in weights.items()}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: -(raw[k] - out[k]))[: n - sum(out.values())]:
        out[k] += 1
    return out


def _top_copy(root: Path, c, money: bool, n: int = 3) -> list[dict]:
    """The headlines and opening lines of the ads that sold best (spend of 3 purchases or more at the account's cost)."""
    con = api._ro(root)
    try:
        cm = insights._once(root, "creative_meta", lambda: insights._creative_meta(con))
        ads = insights._q(con, "SELECT CAST(entity_id AS VARCHAR) ad_id, CAST(sum(spend) AS DOUBLE) spend, CAST(sum(purchases) AS DOUBLE) purchases, "
                                "CAST(sum(purchase_value) AS DOUBLE) purchase_value FROM main.meta_daily_insights WHERE level='ad' AND date BETWEEN ? AND ? GROUP BY 1",
                          [c.frm, c.to])
    finally:
        con.close()
    if ads.empty or cm.empty:
        return []
    floor = 3 * (c.acct_cpa or 0)
    ads = ads[(ads["spend"] >= floor) & (ads["purchases"] >= 5)].copy()
    if ads.empty:
        return []
    ads["roas"] = ads["purchase_value"] / ads["spend"]
    ads = ads.sort_values("roas", ascending=False).merge(cm[["ad_id", "headline", "primary_text"]], on="ad_id", how="left")
    out, seen = [], set()
    for r in ads.to_dict("records"):
        hl = re.sub(r"\s+", " ", str(r.get("headline") or "")).strip()
        pt = re.sub(r"\s+", " ", str(r.get("primary_text") or "")).strip()
        first = re.split(r"(?<=[.!?])\s|\n", pt)[0][:110] if pt else ""
        k = (hl.lower(), first.lower()[:40])
        if (not hl and not first) or k in seen or hl.lower() in ("nan", "none"):
            continue
        seen.add(k)
        out.append({"headline": hl if hl.lower() not in ("nan", "none") else "", "opening": first, "roas": _r(r["roas"], 2),
                    "purchases": _r(r["purchases"], 0)})
        if len(out) >= n:
            break
    return out


def _next_sale(root: Path, as_of: str) -> dict | None:
    """The next sale on the sales calendar after the last data day; else the same event a year earlier, moved on a
    year, within the next 120 days. With how that event did last time (Meta spend a day and ROAS)."""
    con = api._ro(root)
    try:
        if not insights._cols(con, "main", "sales_calendar"):
            return None
        cal = insights._q(con, "SELECT event_name, CAST(start_date AS VARCHAR) s, CAST(end_date AS VARCHAR) e, coalesce(is_sale, false) is_sale, "
                               "event_type, discount_pct, status FROM main.sales_calendar WHERE coalesce(status, '') <> 'rejected' ORDER BY start_date")
        if cal.empty:
            return None
        ahead = cal[cal["s"] > as_of]
        pick, guessed, last = None, False, None
        if not ahead.empty:
            pick = ahead.iloc[0].to_dict()
        else:
            yr = cal.copy()
            yr["next_s"] = yr["s"].map(lambda d: insights._day(d, 365))
            yr = yr[(yr["next_s"] > as_of) & (yr["next_s"] <= insights._day(as_of, 120))].sort_values("next_s")
            if not yr.empty:
                pick, guessed, last = yr.iloc[0].to_dict(), True, yr.iloc[0].to_dict()
        if pick is None:
            return None
        name = re.sub(r"\s*\b(19|20)\d{2}\b", "", str(pick["event_name"])).strip()
        if last is None:
            prev = cal[(cal["s"] < pick["s"]) & cal["event_name"].map(lambda x: re.sub(r"\s*\b(19|20)\d{2}\b", "", str(x)).strip() == name)]
            last = prev.iloc[-1].to_dict() if not prev.empty else None
        lt = None
        if last is not None:
            r = con.execute("SELECT CAST(sum(spend) AS DOUBLE), CAST(sum(purchase_value) AS DOUBLE), CAST(sum(purchases) AS DOUBLE), "
                            "count(DISTINCT date) FROM main.meta_daily_insights WHERE level='account' AND date BETWEEN ? AND ?",
                            [last["s"], last["e"]]).fetchone()
            if r and _f(r[0]) > 0:
                lt = {"from": last["s"], "to": last["e"], "spend_per_day": _r(_f(r[0]) / max(int(r[3] or 1), 1), 0),
                      "roas": _r(_f(r[1]) / _f(r[0]), 2), "purchases": _r(r[2], 0), "discount_pct": _r(last.get("discount_pct"), 1)}
        start = pick["next_s"] if guessed else pick["s"]
        end = insights._day(pick["e"], 365) if guessed else pick["e"]
        return {"name": name, "start": start, "end": end, "guessed": guessed, "is_sale": bool(pick.get("is_sale")),
                "type": pick.get("event_type"), "last_time": lt}
    finally:
        con.close()


def _batch_size(per_month) -> int:
    if not per_month:
        return 8
    return int(min(12, max(4, round(per_month / 2))))


def _creative_plan(bd: dict, root: Path, money: bool) -> dict:
    """The next batch, built from the board: how many of each format, and for each creative its angle, hook, talent,
    shot, offer and length; the copy that won, the sizes per placement, what to avoid."""
    c_metric = bd["metric"]
    what, where, how = _blk(bd, "what"), _blk(bd, "where"), _blk(bd, "how")
    fz = what.get("fatigue") or {}
    n = _batch_size(fz.get("per_month"))
    fitems = {i["key"]: i for i in _items(what, "formats")}
    base = bd.get("baseline") or 0
    weights = {}
    for k in DESIGN_FORMATS:
        it = fitems.get(k)
        if not it or (it["share"] or 0) < MIN_SHARE:
            continue
        rel = ((base / it["value"]) if c_metric == "cpa" and it["value"] else ((it["value"] or 0) / base if base else 1))
        if it["dir"] == "bad" and it["conf"] != "early":
            rel *= 0.5
        weights[k] = max(0.05, math.sqrt(it["share"] or 0) * max(rel, 0.25))   # square root: a mix, not all one format
    gaps = [g for g in what.get("gaps") or [] if g["field"] != "format" or g["value"] in DESIGN_FORMATS]
    test_slot = 1 if gaps and n >= 5 else 0
    counts = _alloc(n - test_slot, weights or {"video": 0.5, "single_image": 0.3, "carousel": 0.2})
    if weights.get("video") and counts.get("video", 0) == 0 and n - test_slot >= 3:
        top = max(counts, key=counts.get)
        counts[top] -= 1
        counts["video"] = 1
    lens = [i for i in _items(what, "lengths") if i["dir"] == "good"] or _items(what, "lengths")
    length = lens[0]["label"].replace("Videos ", "") if lens else "10-20s"

    def ranked(cid):
        items = _items(what, cid)
        w = _winners(items, None)
        rest = [i for i in items if i not in w and i["dir"] != "bad"]
        return [i["label"].split(": ", 1)[-1] for i in (w + rest)] or []
    angles, hooks, talent, shots = ranked("angle"), ranked("hook_type"), ranked("talent"), ranked("v2_shot_type")
    offers_all = ranked("offer_type")
    sale = _next_sale(root, bd["as_of"])
    soon = bool(sale and sale.get("is_sale") and sale["start"] <= insights._day(bd["as_of"], 30))
    per = "sale" if soon else "non_sale"
    po = [i for i in _items(what, "offer_type", per) if i["dir"] == "good"]
    offer = po[0]["label"].split(": ", 1)[-1] if po else (offers_all[0] if soon and offers_all else "none")
    pick = lambda lst, i, d="": lst[i % len(lst)] if lst else d
    rows = []
    i = 0
    for fk in ("video", "single_image", "carousel"):
        for _ in range(counts.get(fk, 0)):
            rows.append({"n": len(rows) + 1, "format": DESIGN_FORMATS[fk], "length": length if fk == "video" else None,
                         "angle": pick(angles, i, "your strongest proof"),
                         "hook": pick(hooks, i + i // max(len(angles), 1), "the product up close"),
                         "talent": pick(talent, i, "model"), "shot": pick(shots, i, "model shot"), "offer": offer, "test": False})
            i += 1
    if test_slot:
        g = gaps[0]
        row = {"n": len(rows) + 1, "format": "Video" if g["field"] != "format" else DESIGN_FORMATS.get(g["value"], "Video"),
               "length": length, "angle": pick(angles, 0, ""), "hook": pick(hooks, 0, ""), "talent": pick(talent, 0, ""),
               "shot": pick(shots, 0, ""), "offer": offer, "test": True, "test_label": g["label"]}
        key = {"angle": "angle", "hook_type": "hook", "talent": "talent", "shot_type": "shot", "offer_type": "offer"}.get(g["field"])
        if key:
            row[key] = _clean(g["value"])
        rows.append(row)
    # placements: which sizes are needed, from the placements kept
    pls = _items(where, "placements")
    excl = {e["label"] for e in where.get("exclude") or []}
    fam = {"9:16": 0.0, "4:5": 0.0, "1:1": 0.0}
    for p in pls:
        if p["label"] in excl:
            continue
        lab = p["label"].lower()
        k = "9:16" if ("reels" in lab or "stories" in lab or "status" in lab) else "1:1" if any(
            x in lab for x in ("right hand", "search", "audience network", "marketplace")) else "4:5"
        fam[k] += p["share"] or 0
    need = {k: v for k, v in fam.items() if v >= MIN_SHARE} or {"4:5": 1.0, "9:16": 1.0}
    if "1:1" not in need and counts.get("carousel"):
        need["1:1"] = 0.0
    per_size = {k: 0 for k in fam}
    for r in rows:
        sizes = (["1:1"] if r["format"] == "Carousel" else [k for k in ("9:16", "4:5", "1:1") if k in need and k != "1:1"]
                 or ["4:5"])
        r["sizes"] = sizes
        for s in sizes:
            per_size[s] += 1
    avoid = []
    for cid in ("formats", "lengths", "angle", "hook_type", "talent", "v2_shot_type", "offer_type", "production"):
        avoid += _losers(_items(what, cid))
    avoid = sorted(avoid, key=lambda i: -abs(i["eff"] or 0))[:5]
    copy = _copy_dir(root, bd, money)
    return {"n": n, "counts": {DESIGN_FORMATS[k]: v for k, v in counts.items() if v}, "test_slot": test_slot, "rows": rows,
            "length": length, "sizes": {k: per_size[k] for k in per_size if per_size[k]}, "size_share": {k: _r(v, 3) for k, v in fam.items()},
            "avoid": avoid, "copy": copy, "sale": sale, "sale_soon": soon, "per_month": fz.get("per_month"),
            "life_days": fz.get("life_days"), "gaps": gaps[:4]}


def _copy_dir(root: Path, bd: dict, money: bool) -> dict:
    won, lost = [], []
    for f in (bd.get("copy") or {}).get("findings") or []:
        (won if f["dir"] == "good" else lost).append({"text": f["text"], "conf": f["conf"]})
    c = type("C", (), {"acct_cpa": bd["numbers"].get("cpa"), "frm": bd["window"]["from"], "to": bd["window"]["to"]})
    return {"won": won[:3], "lost": lost[:2], "examples": _top_copy(root, c, money)}


def _md_table(cols: list[str], rows: list[list]) -> str:
    def cell(v):
        return str(v if v not in (None, "") else "-").replace("|", "/")
    return "\n".join(["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)] + ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows])


def _creative_md(bd: dict, p: dict) -> str:
    m = bd["metric"]
    w = bd["window"]
    counts = ", ".join(f"{v} {k.lower()}" for k, v in p["counts"].items())
    if p["test_slot"]:
        counts += f", 1 test ({p['rows'][-1]['test_label'].lower()})"
    L = [f"# Creative brief: the next {p['n']} creatives", "",
         f"From {w['days']} days of data ({_d(w['from'])} to {_d(w['to'])}): {_inr(bd['numbers']['spend'])} spend, "
         f"{bd['numbers']['purchases']} purchases, {_val_txt(bd['numbers']['value'], m)} across the account.", ""]
    if p.get("per_month"):
        L += [f"Why {p['n']}: the account needs about {p['per_month']} new creatives a month (winners last about "
              f"{p['life_days']} days), so this is about two weeks of new work.", ""]
    L += ["## The batch", "", f"{p['n']} creatives: {counts}.", ""]
    rows = [[r["n"], r["format"] + (f" {r['length']}" if r.get("length") else "") + (" (test)" if r["test"] else ""),
             r["angle"], r["hook"], f"{r['talent']} / {r['shot']}", r["offer"], ", ".join(r["sizes"])] for r in p["rows"]]
    L += [_md_table(["#", "Format", "Angle", "Hook (first 3 s)", "Talent / shot", "Offer", "Sizes"], rows), ""]
    L += ["## What to show", ""]
    what = _blk(bd, "what")
    for cid, name in (("hook_type", "Hooks that won"), ("angle", "Angles that won"), ("v2_shot_type", "Shots that won"),
                      ("talent", "Talent that won"), ("offer_type", "Offers that won")):
        win = _winners(_items(what, cid), None)[:3]
        if win:
            L.append(f"- {name}: " + "; ".join(f"{_human(cid, i['label'])} ({_val_txt(i['value'], m)}, {_inr(i['spend'])} spend)" for i in win) + ".")
    if p.get("sale"):
        s = p["sale"]
        lt = s.get("last_time")
        L.append(f"- Next on the calendar: {s['name']} from {_d(s['start'])}" + (" (date from last year)" if s["guessed"] else "")
                 + (f"; last time {_inr(lt['spend_per_day'])} a day at {_val_txt(lt['roas'], 'roas')}." if lt else ".")
                 + (" Make sale versions of the best two." if p["sale_soon"] else ""))
    L += ["", "## Copy", ""]
    for x in p["copy"]["won"]:
        L.append(f"- Worked: {x['text']}" + (" (early read)" if x["conf"] == "early" else ""))
    for x in p["copy"]["lost"]:
        L.append(f"- Weaker: {x['text']}" + (" (early read)" if x["conf"] == "early" else ""))
    if p["copy"]["examples"]:
        L.append("- Headlines and opening lines from the best sellers:")
        for e in p["copy"]["examples"]:
            L.append(f"  - \"{e['headline'] or e['opening']}\"" + (f" / \"{e['opening']}\"" if e["headline"] and e["opening"] else "")
                     + f" ({_val_txt(e['roas'], 'roas')}, {e['purchases']} purchases)")
    L += ["", "## Sizes per placement", ""]
    L += [_md_table(["Size", "Pixels", "For", "Files in this batch", "Note"],
                    [[k, px, use, p["sizes"].get(k, 0), note] for k, px, use, note in SPECS]), ""]
    if p["avoid"]:
        L += ["## Avoid (it lost money)", ""]
        for a in p["avoid"]:
            L.append(f"- {a['label']}: {_val_txt(a['value'], m)} on {_inr(a['spend'])} spend.")
        L.append("")
    L += ["Numbers are from the ad account; a test slot checks something the account has not tried."]
    return "\n".join(L)


def _creative_facts(bd: dict, p: dict) -> dict:
    return {"window": bd["window"], "metric": bd["metric"], "totals": {k: bd["numbers"].get(k) for k in ("spend", "purchases", "value", "roas")},
            "batch": {"n": p["n"], "counts": p["counts"], "test_slot": p["test_slot"], "rows": p["rows"], "sizes": p["sizes"]},
            "per_month": p["per_month"], "life_days": p["life_days"],
            "avoid": [{"label": a["label"], "value": a["value"], "spend": a["spend"]} for a in p["avoid"]],
            "copy": p["copy"], "next_sale": p["sale"]}


def _lever_log(root: Path, days: int = 30) -> list[dict]:
    p = Path(root) / "outputs" / "desk" / "lever_log.jsonl"
    out = []
    if not p.exists():
        return out
    cut = (date.today() - timedelta(days=days)).isoformat()
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if str(x.get("at") or "")[:10] >= cut:
            out.append(x)
    return out


def _lever_line(x: dict) -> str:
    """One applied lever (levers.py's lever_log line) in plain words."""
    lv = x.get("lever") if isinstance(x.get("lever"), dict) else {}
    kind = lv.get("kind") or x.get("kind")
    name = lv.get("name") or x.get("target_name") or x.get("name") or "the account"
    verb = {"pause": "Pause", "restart": "Turn on", "budget": "Set the budget of", "exclude_placement": "Exclude",
            "shift_budget": "Move budget to", "test": "Test"}.get(kind, "Change")
    tail = f" to {_inr(x['proposed'])} a day" if kind == "budget" and isinstance(x.get("proposed"), (int, float)) else ""
    dry = " (dry run: not sent to Meta yet)" if x.get("status") == "dry_run" or x.get("mode") == "read" else ""
    chk = f"; we check the result on {_d(x['check_after'])}" if x.get("check_after") else ""
    return f"{verb} {name}{tail}{dry}{chk}."


def _client_md(root: Path, bd: dict, p: dict, money: bool) -> tuple[str, dict]:
    m = bd["metric"]
    w = bd["window"]
    who, where, what, how = (_blk(bd, k) for k in ("who", "where", "what", "how"))
    see = [f"Last {w['days']} days: {_inr(bd['numbers']['spend'])} on Meta ads, {bd['numbers']['purchases']} purchases, "
           f"{_val_txt(bd['numbers']['value'], m)}" + (f" ({_val_txt(bd['numbers']['roas'], 'roas')})." if m != "roas" else ".")]
    for b in (who, where, what):
        if b.get("takeaway") and not b["takeaway"].startswith("Not enough"):
            see.append(b["takeaway"])
    if what.get("fatigue_note"):
        see.append(what["fatigue_note"])
    sb = next((ch for ch in how.get("charts") or [] if ch["id"] == "scale_step"), None)
    if sb and sb.get("takeaway"):
        see.append(sb["takeaway"])
    see = see[:5]
    do = []
    for x in [x for x in _lever_log(root) if (x.get("kind") or "") != "test" and x.get("decision") in (None, "apply")][-4:]:
        do.append(_lever_line(x))
    if not do:
        for b in (who, where, how):
            do += b.get("next", [])[:1]
    tests = []
    try:
        from core.console import experiments
        tests = experiments.suggest(root, money=money)[:3]
    except Exception:
        tests = []
    for t in tests:
        sz = t.get("size") or {}
        on = " (first read on adds to cart)" if sz.get("read_on") == "adds_to_cart" else ""
        do.append(f"Test: {t['title']}" + (f" ({_inr(sz.get('daily_total_inr'))} a day for {sz.get('read_days')} days{on})." if sz.get("read_days") else "."))
    need = [f"{p['n']} new creatives in the next two weeks: " + ", ".join(f"{v} {k.lower()}" for k, v in p["counts"].items())
            + (", and 1 test" if p["test_slot"] else "") + ". The creative brief has the details."]
    shots = [(cid, i) for cid in ("v2_shot_type", "talent") for i in _winners(_items(what, cid), None)[:1]]
    if shots:
        need.append("Fresh photos and footage of what sells: " + " and ".join(_human(cid, i["label"]) for cid, i in shots) + ".")
    s = p.get("sale")
    if s:
        lt = s.get("last_time")
        need.append(f"For {s['name']} (from {_d(s['start'])}" + (", going by last year's date" if s["guessed"] else "") + "): confirm the offer"
                    + (f" (last time {lt['discount_pct']:g}% off)" if lt and lt.get("discount_pct") else "")
                    + f" and stock of the best sellers by {_d(insights._day(s['start'], -14))}"
                    + (f". Last time Meta ran at {_inr(lt['spend_per_day'])} a day for {_val_txt(lt['roas'], 'roas')}." if lt else "."))
    if tests:
        tot = sum(_f((t.get("size") or {}).get("daily_total_inr")) for t in tests[:1])
        if tot:
            need.append(f"Approve a test budget of about {_inr(tot)} a day (part of today's spend, not on top).")
    rec = _recent_spend(root, bd["as_of"])
    if rec:
        need.append(f"Budget: Meta has spent about {_inr(rec)} a day over the last 30 days; we raise in steps of up to "
                    f"{how.get('step_pct', 20):g}% when the numbers hold.")
    pend = _pending(root)
    if pend:
        need.append(f"Approvals: {pend} change{'s' if pend != 1 else ''} wait for your yes on the Actions screen.")
    L = ["# Client brief", "", f"Meta ads, {_d(w['from'])} to {_d(w['to'])}.", "", "## What we see", ""] + [f"- {x}" for x in see]
    L += ["", "## What we'll do", ""] + [f"- {x}" for x in do[:6]]
    L += ["", "## What we need from you", ""] + [f"- {x}" for x in need]
    facts = {"window": w, "metric": m, "see": see, "do": do[:6], "need": need,
             "totals": {k: bd["numbers"].get(k) for k in ("spend", "purchases", "value", "roas")}, "next_sale": s,
             "tests": [{"title": t["title"], "size": t.get("size")} for t in tests]}
    return "\n".join(L), facts


def _recent_spend(root: Path, as_of: str) -> float | None:
    con = api._ro(root)
    try:
        r = con.execute("SELECT CAST(sum(spend) AS DOUBLE) FROM main.meta_daily_insights WHERE level='account' AND date BETWEEN ? AND ?",
                        [insights._day(as_of, -29), as_of]).fetchone()
    finally:
        con.close()
    return _r(_f(r[0]) / 30, 0) if r and r[0] else None


def _pending(root: Path) -> int:
    p = Path(root) / "outputs" / "act" / "tickets.json"
    try:
        t = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    items = t.get("tickets") if isinstance(t, dict) else t
    return sum(1 for x in items or [] if isinstance(x, dict) and str(x.get("status") or "").lower() in ("pending", "proposed", "awaiting"))


KINDS = ("creative", "client")


def brief(root: Path, kind: str = "creative", money: bool = True) -> dict:
    root = Path(root)
    if kind not in KINDS:
        raise ValueError("kind must be creative or client")
    return insights._cached(insights._cache_key(root, "plan_brief", kind, bool(money), _mtime_log(root)),
                            lambda: _brief(root, kind, money))


def _mtime_log(root: Path) -> float:
    return insights._mtime(Path(root) / "outputs" / "desk" / "lever_log.jsonl")


def _brief(root: Path, kind: str, money: bool) -> dict:
    bd = board(root, money)
    p = _creative_plan(bd, root, money)
    if kind == "creative":
        md, facts = _creative_md(bd, p), _creative_facts(bd, p)
        title = "Creative brief"
    else:
        md, facts = _client_md(root, bd, p, money)
        title = "Client brief"
    return {"kind": kind, "title": title, "markdown": md, "facts": facts, "as_of": bd["as_of"],
            "filename": f"{kind}-brief-{bd['as_of']}.md", "ai": False}


AI_SYSTEM = (
    "You write briefs for a D2C brand's team about its Meta ads. Plain words, grade 8 reading level, short sentences. Use "
    "ONLY numbers that appear in FACTS, written the way FACTS writes them (₹ amounts, ×, %). Never work out a new number: "
    "no sums, differences, ratios, averages or forecasts. An early read is called an early read. No markdown, no lists, "
    "no greeting, no sign-off.")
AI_ASK = {
    "creative": ("Write one paragraph of 3 to 5 sentences for the design team: what to make in this batch and why, from "
                 "what sold and what lost money. Start the paragraph with SUMMARY:"),
    "client": ("Write three short paragraphs for the brand owner, each of 2 to 4 sentences. Start them with SEE: (what we "
               "see in the numbers), DO: (what we will do next) and NEED: (what we need from the owner). Keep every ask in "
               "NEED."),
}


def _ai_parts(text: str, tags: list[str]) -> dict:
    out, cur = {}, None
    for tok in re.split(r"(\b(?:" + "|".join(tags) + r"):)", str(text or "")):
        t = tok.strip()
        if t[:-1] in tags and t.endswith(":"):
            cur = t[:-1]
            out[cur] = ""
        elif cur:
            out[cur] += tok
    return {k: v.strip() for k, v in out.items()}


def ai_brief(root: Path, kind: str = "creative", money: bool = True, fresh: bool = False, runner=None) -> dict:
    """The brief with prose written by Claude on the owner's plan (core/console/explain.py's runner, no tools), checked
    sentence by sentence: a sentence with a number the facts do not hold is dropped. The tables and lists built from
    the data stay as they are. Without explain.py, or when the call fails, the version built from the data comes back
    with ai: False and a note."""
    root = Path(root)
    out = dict(brief(root, kind, money))
    try:
        from core.console import explain
        call, verify = explain._call, explain.verify
    except (ImportError, AttributeError):
        return {**out, "ai": False, "note": "AI writing is not set up on this console; this is the version built from the data."}
    facts = out["facts"]
    key = "plan:" + explain.cache_key("account", f"plan_{kind}", None, None, None, money, {"facts": facts, "md": out["markdown"]})
    if not fresh:
        hit = explain._read_cache(root).get(key)
        if hit and hit.get("markdown"):
            return {**out, "markdown": hit["markdown"], "ai": True, "cached": True, "draft": out["markdown"]}
    try:
        from core import trace
        gate = trace.budget_gate(root, "Write the brief with AI")
    except Exception:
        gate = None
    if gate:
        return {**out, "ai": False, "note": gate.get("error") or "The model budget for today is used up."}
    prompt = (AI_ASK[kind] + "\n\nFACTS (JSON):\n" + json.dumps(facts, ensure_ascii=False, separators=(",", ":"), default=str)
              + "\n\nTHE DRAFT BUILT FROM THE DATA (for context; keep its numbers):\n" + out["markdown"][:6000])
    r = call(root, _cur.words(AI_SYSTEM, _cur.of_root(root)), prompt, getattr(explain, "TIMEOUT", 90), runner)
    if not r.get("ok"):
        return {**out, "ai": False, "note": f"AI writing failed ({r.get('error') or 'no answer'}); this is the version built from the data."}
    allowed = {"facts": facts, "draft_numbers": out["markdown"]}
    tags = ["SUMMARY"] if kind == "creative" else ["SEE", "DO", "NEED"]
    parts = _ai_parts(r.get("text") or "", tags)
    kept = {k: " ".join(verify(v, allowed)["kept"]) for k, v in parts.items()}
    if not any(kept.values()):
        return {**out, "ai": False, "note": "Every AI sentence used a number that is not in the data, so the version built from the data is shown."}
    md = out["markdown"]
    if kind == "creative":
        lines = md.split("\n")
        md = "\n".join(lines[:2] + ["## In short", "", kept["SUMMARY"], ""] + lines[2:]) if kept.get("SUMMARY") else md
    else:
        sec = {"SEE": "## What we see", "DO": "## What we'll do", "NEED": "## What we need from you"}
        for tag, head in sec.items():
            if not kept.get(tag):
                continue
            a = md.index(head)
            b = md.find("\n## ", a + len(head))
            body = md[a + len(head): b if b >= 0 else len(md)]
            bullets = "\n".join(x for x in body.strip().split("\n") if x.startswith("- "))
            new = f"{head}\n\n{kept[tag]}\n" + (f"\n{bullets}\n" if tag == "NEED" and bullets else "") + ("\n" if b >= 0 else "")
            md = md[:a] + new + (md[b + 1:] if b >= 0 else "")
    try:
        explain._write_cache(root, key, {"markdown": md, "at": datetime.now().isoformat(timespec="seconds"), "kind": f"plan_{kind}"})
    except Exception:
        pass
    return {**out, "markdown": md, "ai": True, "cached": False, "draft": out["markdown"]}


# ------------------------------------------------------------------ routes

def _money(ctx) -> bool:
    return not (ctx or {}).get("nomoney")


@route_get("desk/plan")
def _route_plan(root, q, ctx):
    out = board(root, money=_money(ctx))
    try:     # each blueprint's card on the Agent Board (a copy: the cached board is not changed)
        from core.orchestrator import board as agent_board
        bps = []
        for bp in out.get("blueprints") or []:
            c = agent_board.find_card(root, dedupe_key=_bp_key(bp))
            bps.append({**bp, "board": {"card_id": c["id"], "stage": c["stage"]} if c else None})
        out = {**out, "blueprints": bps}
    except Exception:
        pass
    return out


def _bp_key(bp: dict) -> str:
    return f"plan:{bp.get('id')}:{bp.get('title')}"


def post_blueprint(root: Path, bp: dict, by: str = "plan_next") -> dict:
    """One blueprint as a card on the Agent Board (kind launch_blueprint: approving it hands it to Launch Studio, it
    never launches anything; launches always wait for a person)."""
    if not bp.get("grounded"):
        raise ValueError("this blueprint is missing account numbers (" + ", ".join(bp.get("missing") or ["unknown"])
                         + "), so it is not posted to the board")
    from core.orchestrator import board as agent_board
    up = bp.get("weekly_upside")
    why = str(bp.get("why") or "")
    detail = " · ".join(str(x) for x in (bp.get("audience"), bp.get("placements"), bp.get("creative_spec")) if x)
    return agent_board.post_card(
        root, agent="plan_next", kind="launch_blueprint", title=str(bp.get("title") or bp.get("id")),
        why=(why + (" " + detail if detail else "")).strip(), module="plan",
        payload={"blueprint_id": bp.get("id"), "tag": bp.get("tag"), "audience": bp.get("audience"),
                 "placements": bp.get("placements"), "creative_spec": bp.get("creative_spec"),
                 "daily_budget": bp.get("daily_budget"), "launch_payload": bp.get("launch_payload"),
                 "money_unit": "a week", "posted_by": by},
        money_at_stake=float(up) if isinstance(up, (int, float)) and up > 0 else None, confidence="medium",
        dedupe_key=_bp_key(bp), links=[{"label": "Plan Next", "href": "#plan"}, {"label": "Launch Studio", "href": "#launch"}])


def post_grounded(root: Path) -> dict:
    """The board's "ask agents for ideas": every grounded blueprint becomes a card (de-duplicated)."""
    try:
        bps = board(root, money=True).get("blueprints") or []
    except ValueError as e:      # no Meta days yet
        return {"posted": 0, "why": str(e)}
    n, skipped = 0, []
    for bp in bps:
        if not bp.get("grounded"):
            skipped.append(bp.get("id"))
            continue
        n += 0 if post_blueprint(root, bp).get("deduped") else 1
    return {"posted": n, "skipped_ungrounded": skipped}


@route_post("desk/plan/post", role="editor", write=True)
def _route_post(root, body, ctx):
    bid = str((body or {}).get("blueprint_id") or "").strip()
    bp = next((b for b in board(root, money=True).get("blueprints") or [] if b.get("id") == bid), None)
    if bp is None:
        raise ValueError(f"unknown blueprint {bid}")
    card = post_blueprint(root, bp, by=str((ctx or {}).get("by") or "owner"))
    return {"ok": True, "card_id": card["id"], "stage": card["stage"], "deduped": bool(card.get("deduped"))}


@route_get("desk/plan/brief")
def _route_brief(root, q, ctx):
    return brief(root, str((q or {}).get("kind") or "creative"), money=_money(ctx))


@route_post("desk/plan/brief", role="editor")
def _route_brief_ai(root, body, ctx):
    kind = str((body or {}).get("kind") or "creative")
    if (body or {}).get("ai"):
        return ai_brief(root, kind, money=_money(ctx), fresh=bool((body or {}).get("fresh")))
    return brief(root, kind, money=_money(ctx))
