"""Meta value rules: which people, places and devices are worth bidding more (or less) for, per ad set, from the
brand's own history. Generic for any brand; brand facts come only from the brand's folder and warehouse.

What Meta does with a value rule set (help article 535014515741813, Marketing API "value rules"):
  - criteria: age, gender, location, OS, device platform, select placements (and conversion locations, audience labels)
  - each rule raises the bid up to +1000% or lowers it up to -90% (placements: +300% / -50%); up to 10 rules a set,
    up to 2 criteria a rule in Ads Manager (4 in the API)
  - rules are ordered; a person who matches two rules gets only the FIRST one; nobody else gets an adjusted bid
  - works with Highest volume / value (LOWEST_COST_WITHOUT_CAP) and cost per result goal (COST_CAP); not with ROAS
    goal (LOWEST_COST_WITH_MIN_ROAS) or bid cap; not on web + in-store (omnichannel) sales ad sets
  - Meta's warning: more conversions from the preferred segments, but overall cost per result may rise

How the numbers are made (all here, in code, never in a model):
  1. Segment rows per ad set (or per campaign where Meta only gives the campaign): age x gender and placement from the
     ad-level breakdowns summed to the ad set; device and region from the campaign breakdowns. Monthly rows inside
     the recent window (tuning value_rules.recent_days) count fully, older months (up to history_months) count
     history_weight; a lifetime-only file counts as one bucket.
  2. Value: Meta's purchase value per rupee of spend (ROAS) against the same entity's baseline. For location, when the
     brand has order outcomes by state (the founder report's per-order contribution, else shipments joined to order
     profit), each state's ROAS is multiplied by what a rupee of its order value really keeps (after RTO, returns,
     product cost, shipping), relative to the whole account: a COD-heavy state with many RTOs can flip from good to bad.
  3. Empirical-Bayes shrinkage on the log ratio: noise per segment ~ (1 + cv^2) / purchases; the spread between
     segments that is not noise sets how far a segment may move from the baseline. A segment with a few purchases
     stays close to the baseline. 90% posterior interval -> confidence: high (excludes the baseline), medium (80%),
     low (neither).
  4. Adjustment = shrunk true ratio - 1, rounded to 5%, clamped to the tunable band (default -50%..+50%, inside Meta's
     limits). Tiny effects (|adj| < min_effect) and thin segments (spend or purchases, actual or expected, under the
     minimums) never become rules.
  5. Order: strongest evidence first, except a narrower rule always sits above a broader one that contains it (else
     Meta would never reach it). At most max_rules rules.
  6. Expected impact (an estimate, labelled so): if Meta shifts spend toward each raised segment in proportion to the
     bid change, true ROAS moves by the spend-weighted change; low = the largest single dimension, high = their sum.

Usage:
    python -m core.engine.value_rules clients/<brand>          # same as the data-analyst script
"""

from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from core.engine import currency as _cur

# ------------------------------------------------------------------ Meta's vocabulary

META_LIMITS = {"audience": (-0.90, 10.0), "placement": (-0.50, 3.0)}   # (lowest, highest) bid change Meta accepts
MAX_RULES_META = 10
ELIGIBLE_BIDS = {"LOWEST_COST_WITHOUT_CAP", "COST_CAP", None}
BID_LABELS = {"highest volume": "LOWEST_COST_WITHOUT_CAP", "highest value": "LOWEST_COST_WITHOUT_CAP",
              "lowest cost": "LOWEST_COST_WITHOUT_CAP", "cost per result goal": "COST_CAP", "cost cap": "COST_CAP",
              "bid cap": "LOWEST_COST_WITH_BID_CAP", "roas goal": "LOWEST_COST_WITH_MIN_ROAS",
              "minimum roas": "LOWEST_COST_WITH_MIN_ROAS"}
ELIGIBLE_GOALS = {"OFFSITE_CONVERSIONS", "VALUE"}
DIMENSIONS = ("age_gender", "age", "gender", "device", "placement", "region")
# Meta's placement breakdown (publisher_platform, platform_position) -> the value-rule placement it can target
PLACEMENT_RULE = {
    ("facebook", "feed"): "FB_FEED", ("facebook", "facebook_stories"): "FB_STORIES",
    ("facebook", "facebook_reels"): "FB_REELS", ("facebook", "marketplace"): "FB_MARKETPLACE",
    ("facebook", "search"): "FB_SEARCH", ("facebook", "video_feeds"): "FB_VIDEO",
    ("instagram", "feed"): "IG_FEED", ("instagram", "instagram_stories"): "IG_STORIES",
    ("instagram", "instagram_reels"): "IG_REELS", ("instagram", "instagram_explore"): "IG_EXPLORE",
    ("instagram", "instagram_explore_grid_home"): "IG_EXPLORE"}
PLACEMENT_WORDS = {"FB_FEED": "Facebook Feed", "FB_STORIES": "Facebook Stories", "FB_REELS": "Facebook Reels",
                   "FB_MARKETPLACE": "Facebook Marketplace", "FB_SEARCH": "Facebook search results",
                   "FB_VIDEO": "Facebook video feeds", "IG_FEED": "Instagram Feed", "IG_STORIES": "Instagram Stories",
                   "IG_REELS": "Instagram Reels", "IG_EXPLORE": "Instagram Explore", "AUDIENCE_NETWORK": "Audience Network"}
DEVICE_RULE = {"mobile_app": "MOBILE", "mobile_web": "MOBILE", "mobile": "MOBILE", "desktop": "DESKTOP"}
AGES = {"18-24", "25-34", "35-44", "45-54", "55-64", "65+"}
GENDER_RULE = {"female": "FEMALE", "male": "MALE"}
WARNING = ("Meta's own note: value rules bring more conversions from the segments you raise, but your overall cost per "
           "result may go up. Judge them on profit, not on cost per purchase.")

DEFAULTS = {   # the pack's tuning.yaml value_rules block is the source of truth; these only stand in if it is missing
    "recent_days": 90, "history_months": 12, "history_weight": 0.5, "min_segment_spend": 5000,
    "min_segment_purchases": 10, "min_adset_spend_30d": 5000, "min_adset_purchases": 20, "min_effect": 0.10,
    "band_low": -0.50, "band_high": 0.50, "max_rules": 6, "min_confidence": "medium", "value_cv": 0.6,
    "prior_sd_floor": 0.10, "state_prior_orders": 20, "readout_days": 14, "rollback_drop": 0.10, "elasticity": 1.0}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}


def knobs(root: Path | None) -> dict:
    out = dict(DEFAULTS)
    try:
        from core.engine.tuning import Tuning
        t = Tuning(root)
        for k in DEFAULTS:
            v = t.get(f"value_rules.{k}")
            if v is not None:
                out[k] = v
    except Exception:
        pass
    return out


def bid_api(label) -> str | None:
    if label is None or (isinstance(label, float) and math.isnan(label)) or str(label).strip() in ("", "None", "nan"):
        return None
    s = str(label).strip()
    return s if s.isupper() else BID_LABELS.get(s.lower(), s.upper().replace(" ", "_"))


def _norm(s) -> str:
    """A place name for matching Meta's region to the store's state ("Punjab region" = "Punjab", "NCT of Delhi" = "Delhi")."""
    x = re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()
    x = re.sub(r"\b(region|state|province|nct of|national capital territory of)\b", " ", x)
    return re.sub(r"\s+", " ", x).strip()


# ------------------------------------------------------------------ statistics (pure, tested)

def _each(f, a: np.ndarray) -> np.ndarray:
    return np.array([f(x) for x in a], dtype=float)


def _shrink_cols(spend: np.ndarray, value: np.ndarray, purchases: np.ndarray, cv: float = 0.6, sd_floor: float = 0.10,
                 pseudo: float = 1.0) -> dict:
    """shrink() on plain arrays: the added columns, in order. Sums skip NaN as pandas does."""
    S, V, P = float(np.nansum(spend)), float(np.nansum(value)), float(np.nansum(purchases))
    base = V / S if S > 0 else 0.0
    aov = V / P if P > 0 else 0.0
    if base <= 0 or aov <= 0:
        out = {c: (0.0 if c != "ratio" else float("nan")) for c in ("ratio", "log_ratio", "sigma", "weight", "post_mean",
                                                                     "post_sd", "z")}
        out.update(shrunk_ratio=1.0, lo90=1.0, hi90=1.0, base_roas=base)
        return out
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = (value / np.where(spend > 0, spend, np.nan)) / base
        sm = (value + pseudo * aov) / (spend + pseudo * aov / base) / base
        log_ratio = _each(math.log, np.where(np.isnan(sm) | (sm >= 1e-3), sm, 1e-3))
        sigma = _each(math.sqrt, (1 + cv * cv) / (purchases + pseudo))
        w = spend / S
        ybar = float(np.nansum(w * log_ratio))
        spread = float(np.nansum(w * (log_ratio - ybar) ** 2)) - float(np.nansum(w * sigma ** 2))
        tau2 = max(spread, sd_floor ** 2)
        weight = tau2 / (tau2 + sigma ** 2)
        post_mean = weight * log_ratio
        post_sd = _each(math.sqrt, weight) * sigma
        z = post_mean / np.where(post_sd > 0, post_sd, 1.0)
    return {"base_roas": base, "ratio": ratio, "log_ratio": log_ratio, "sigma": sigma, "weight": weight,
            "post_mean": post_mean, "post_sd": post_sd, "shrunk_ratio": _each(math.exp, post_mean),
            "lo90": _each(math.exp, post_mean - 1.645 * post_sd), "hi90": _each(math.exp, post_mean + 1.645 * post_sd),
            "z": z}


def shrink(df: pd.DataFrame, cv: float = 0.6, sd_floor: float = 0.10, pseudo: float = 1.0) -> pd.DataFrame:
    """Empirical-Bayes shrinkage of each segment's value-per-spend ratio toward its baseline, within one group.

    df: one entity x dimension, columns spend, purchases, value (weighted). Adds ratio (raw ROAS / baseline ROAS),
    log_ratio (smoothed with `pseudo` purchases at the baseline), sigma (noise sd of log ratio), weight (B, how much
    of the segment's own reading is kept), post_mean, post_sd, shrunk_ratio, lo90, hi90, z."""
    d = df.copy()
    cols = _shrink_cols(d.spend.to_numpy(dtype=float), d.value.to_numpy(dtype=float), d.purchases.to_numpy(dtype=float),
                        cv, sd_floor, pseudo)
    for c, v in cols.items():
        d[c] = v
    return d


def confidence(z: float) -> str:
    z = abs(z)
    return "high" if z >= 1.645 else "medium" if z >= 1.2816 else "low"


def limits_for(dimension: str, k: dict) -> tuple[float, float]:
    lo, hi = META_LIMITS["placement" if dimension == "placement" else "audience"]
    return max(lo, float(k["band_low"])), min(hi, float(k["band_high"]))


def adjustment(true_ratio: float, dimension: str, k: dict) -> float:
    """Shrunk true ratio - 1, rounded to the nearest 5%, clamped to the band (and Meta's limits)."""
    lo, hi = limits_for(dimension, k)
    a = max(lo, min(hi, true_ratio - 1.0))
    return round(round(a * 20) / 20, 2)


# ------------------------------------------------------------------ criteria and rule ordering (pure, tested)

def criteria_for(dimension: str, segment: str) -> dict | None:
    """{criteria_type: [values]} Meta's API takes for one segment, or None when Meta cannot target it."""
    s = str(segment)
    if dimension == "age_gender":
        g, _, a = s.partition(" ")
        if GENDER_RULE.get(g) and a in AGES:
            return {"GENDER": [GENDER_RULE[g]], "AGE": [a]}
        return None
    if dimension == "age":
        return {"AGE": [s]} if s in AGES else None
    if dimension == "gender":
        return {"GENDER": [GENDER_RULE[s]]} if s in GENDER_RULE else None
    if dimension == "device":
        return {"DEVICE_PLATFORM": [s]} if s in ("MOBILE", "DESKTOP") else None
    if dimension == "placement":
        return {"PLACEMENT": [s]} if s in PLACEMENT_WORDS else None
    if dimension == "region":
        return {"LOCATION": [s]} if s and s.lower() not in ("unknown", "nan") else None
    return None


def covers(a: dict, b: dict) -> bool:
    """True when every person matching criteria b also matches a (a is as broad or broader than b)."""
    return all(t in b and set(b[t]) <= set(v) for t, v in a.items())


def order_rules(cands: list[dict], max_rules: int, min_effect: float) -> tuple[list[dict], list[dict]]:
    """Strongest evidence first; a narrower rule is moved above any broader rule that contains it, and dropped when
    its adjustment is within min_effect of that broader rule (it would add nothing). Returns (rules, dropped)."""
    pool = sorted(cands, key=lambda r: (-abs(r["z"]), -r["spend"]))
    kept, dropped = [], []
    for r in pool:
        parents = [p for p in kept if covers(p["criteria"], r["criteria"]) and p["criteria"] != r["criteria"]]
        if parents and all(abs(p["adj"] - r["adj"]) < min_effect for p in parents):
            dropped.append({**r, "why_dropped": "same as the broader rule above it"})
            continue
        if any(p["criteria"] == r["criteria"] for p in kept):
            dropped.append({**r, "why_dropped": "duplicate"})
            continue
        kept.append(r)
    # containment: a narrower rule must come before a broader one, else Meta never reaches it
    out: list[dict] = []
    for r in kept:
        idx = next((i for i, p in enumerate(out) if covers(p["criteria"], r["criteria"])), None)
        if idx is None:
            out.append(r)
        else:
            out.insert(idx, r)
    # a narrower rule whose people would get (nearly) the same change from the first broader rule below it adds nothing
    changed = True
    while changed:
        changed = False
        for r in list(out):
            parents = [p for p in out if p is not r and p["criteria"] != r["criteria"] and covers(p["criteria"], r["criteria"])]
            if parents and abs(parents[0]["adj"] - r["adj"]) < min_effect:
                out.remove(r)
                dropped.append({**r, "why_dropped": "same as the broader rule below it"})
                changed = True
    if len(out) > max_rules:
        rank = sorted(out, key=lambda r: (-abs(r["z"]), -r["spend"]))[:max_rules]
        keep_ids = {id(r) for r in rank}
        dropped += [{**r, "why_dropped": f"only the {max_rules} strongest rules are kept"} for r in out if id(r) not in keep_ids]
        out = [r for r in out if id(r) in keep_ids]
    for i, r in enumerate(out, start=1):
        r["order"] = i
        r["shadowed_by"] = None
        for p in out[: i - 1]:
            if covers(p["criteria"], r["criteria"]):
                r["shadowed_by"] = p["order"]   # never after order_rules; kept as a check
    return out, dropped


def _can_share_people(a: dict, b: dict) -> bool:
    """True when one person could match both criteria (every criteria type they share has a value in common)."""
    return all(set(a[t]) & set(b[t]) for t in set(a) & set(b))


def overlap_note(rules: list[dict]) -> str | None:
    """Why the order matters for these rules, in words: narrower groups first, then strongest evidence first."""
    nested, partial = None, None
    for i, a in enumerate(rules):
        for b in rules[i + 1:]:
            if covers(b["criteria"], a["criteria"]) and nested is None:
                nested = (a, b)
            elif not covers(a["criteria"], b["criteria"]) and _can_share_people(a["criteria"], b["criteria"]) and partial is None:
                partial = (a, b)
    out = []
    if nested:
        a, b = nested
        out.append(f"Rule {a['order']} ({a['label']}) sits above rule {b['order']} ({b['label']}) because it is a narrower "
                   "group inside it; below it, Meta would never reach it.")
    if partial:
        a, b = partial
        out.append(f"Some people match more than one rule (for example rule {a['order']} and rule {b['order']}). Meta then "
                   "uses only the one higher in this list, so the list runs from the strongest evidence down.")
    return " ".join(out) or None


# ------------------------------------------------------------------ eligibility (pure, tested)

def eligibility(adset: dict, campaign: dict, spend30: float, purchases30: float, k: dict) -> dict:
    """{eligible, reasons, limited}. reasons say in plain words why an ad set cannot (or should not yet) take rules."""
    reasons, limited = [], []
    st = str(adset.get("effective_status") or adset.get("status") or "").upper()
    cst = str(campaign.get("effective_status") or campaign.get("status") or "").upper()
    if st in ("ARCHIVED", "DELETED") or cst in ("ARCHIVED", "DELETED"):
        reasons.append("archived or deleted")
    elif st != "ACTIVE" or (cst and cst != "ACTIVE"):
        reasons.append(f"not running ({(st or 'unknown').lower().replace('_', ' ')})")
    bid = bid_api(adset.get("bid_strategy")) or bid_api(campaign.get("bid_strategy"))
    if bid == "LOWEST_COST_WITH_MIN_ROAS":
        reasons.append("uses a ROAS goal: Meta does not allow value rules with it")
    elif bid == "LOWEST_COST_WITH_BID_CAP":
        reasons.append("uses a bid cap: Meta does not allow value rules with it")
    elif bid not in ELIGIBLE_BIDS:
        reasons.append(f"bid strategy {bid} is not one Meta allows value rules with")
    goal = str(adset.get("optimization_goal") or "").upper()
    if goal and goal not in ELIGIBLE_GOALS:
        reasons.append(f"optimises for {goal.lower().replace('_', ' ')}, not purchases or purchase value")
    po = str(adset.get("promoted_object") or "")
    if "omnichannel" in po.lower():
        reasons.append("web and in-store sales ad set: Meta does not allow value rules on it")
    sac = campaign.get("special_ad_category_country") or campaign.get("special_ad_categories")
    if sac not in (None, "", "[]") and not (isinstance(sac, float) and math.isnan(sac)):
        limited.append("special ad category: age, gender and city rules are not allowed")
    if not reasons:
        if spend30 < float(k["min_adset_spend_30d"]):
            reasons.append(f"spent {spend30:,.0f} in the last 30 days, under the {float(k['min_adset_spend_30d']):,.0f} minimum")
        elif purchases30 < float(k["min_adset_purchases"]) and spend30 > 0:
            limited.append(f"only {purchases30:.0f} purchases in 30 days: rules lean on its longer history")
    return {"eligible": not reasons, "reasons": reasons, "limited": limited, "bid_strategy": bid, "goal": goal or None}


# ------------------------------------------------------------------ the brand's economics by state

def order_outcomes(root: Path) -> tuple[pd.DataFrame | None, str]:
    """One row per real order with its state, date, what the customer paid (gross) and what the brand kept
    (contribution: after product cost, shipping, GST, RTO and returns). The founder report first (it has each order's
    contribution, open orders at their expected value), else shipments joined to order profit at the brand's own RTO
    and return costs. Returns (orders or None, source in words)."""
    root = Path(root)
    fr = root / "outputs" / "founder" / "report.json"
    if fr.exists():
        try:
            rep = json.loads(fr.read_text(encoding="utf-8"))
            o = pd.DataFrame([x for x in rep.get("orders") or [] if not x.get("excluded")])
            if len(o) and {"state", "contribution", "gross"} <= set(o.columns):
                o["gross"] = pd.to_numeric(o.gross, errors="coerce")
                o["contribution"] = pd.to_numeric(o.contribution, errors="coerce").fillna(0.0)
                o = o[(o.gross > 0) & o.state.notna() & o.state.astype(str).str.strip().ne("")].copy()
                out_ = o.get("outcome", pd.Series("", index=o.index)).astype(str)
                o["is_rto"], o["is_return"] = out_.str.contains("rto"), out_.str.contains("return")
                o["is_cod"] = o.get("mode", pd.Series("", index=o.index)).astype(str).str.lower().eq("cod")
                o["finished"] = ~out_.isin(["open", ""])
                o["date"] = pd.to_datetime(o.get("date"), errors="coerce")
                o["order_id"] = o.get("order", pd.Series(range(len(o)), index=o.index)).astype(str)
                if len(o):
                    return o, "founder report: each order's contribution after product cost, shipping, GST and RTO"
        except (OSError, ValueError):
            pass
    db = root / "warehouse.duckdb"
    if not db.exists():
        return None, "no warehouse"
    from core.memory import warehouse
    con = warehouse.connect(db, read_only=True)
    try:
        if not warehouse.has_table(con, "main.shipments"):
            return None, "no shipping data"
        sh = con.execute("SELECT order_id, state, status, payment_mode FROM main.shipments WHERE state IS NOT NULL").df()
        if sh.empty:
            return None, "no order states: the shipments carry no state"
        o = con.execute("""SELECT order_id, any_value(customer_key) customer_key, min(order_date) date,
                                  CAST(sum(price) AS DOUBLE) gross, CAST(sum(gross_profit) AS DOUBLE) gp
                           FROM main.orders_enriched GROUP BY 1""").df()
    finally:
        con.close()
    from core.engine import shipping
    k = shipping._costs(root)
    sh["order_id"], o["order_id"] = sh.order_id.astype(str), o.order_id.astype(str)
    d = sh.merge(o, on="order_id", how="inner")
    d = d[d.gross > 0].copy()
    if d.empty:
        return None, "no shipped orders matched to order profit"
    d["is_rto"], d["is_return"] = d.status.eq("rto"), d.status.eq("returned")
    d["is_cod"] = d.payment_mode.astype(str).str.lower().eq("cod")
    d["finished"] = ~d.status.eq("in_transit")
    d["contribution"] = d.gp.fillna(0)
    d.loc[d.is_rto, "contribution"] = -float(k["rto_cost"])
    d.loc[d.is_return, "contribution"] = -float(k["reverse"])
    d["date"] = pd.to_datetime(d.date, errors="coerce")
    return d, "shipments joined to each order's gross profit (RTO and returns at the brand's own costs)"


def state_economics(root: Path, orders: pd.DataFrame | None = None, source: str | None = None) -> tuple[pd.DataFrame | None, str]:
    """Per state: orders, AOV, RTO and return rate, COD share, repeat share, and kappa (contribution kept per rupee
    the customer paid). Returns (table or None, source in words)."""
    if orders is None:
        orders, source = order_outcomes(root)
    if orders is None or orders.empty:
        return None, source or "no orders by state"
    return _state_table(orders, "customer_key"), source


def _state_table(o: pd.DataFrame, cust: str | None) -> pd.DataFrame:
    o = o.copy()
    o["state_key"] = o.state.map(_norm)
    rep = None
    if cust and cust in o.columns and o[cust].notna().any():
        n = o.groupby(cust).order_id.transform("count") if "order_id" in o.columns else None
        o["repeat"] = (n > 1) if n is not None else False
        rep = "repeat"
    g = o.groupby("state_key")
    t = pd.DataFrame({"state": g.state.agg(lambda s: s.mode().iat[0] if len(s.mode()) else s.iat[0]),
                      "orders": g.size(), "gross": g.gross.sum(), "contribution": g.contribution.sum(),
                      "finished": g.finished.sum(), "rto": g.is_rto.sum(), "returns": g.is_return.sum(),
                      "cod": g.is_cod.sum()})
    t["aov"] = t.gross / t.orders
    t["rto_rate"] = t.rto / t.finished.where(t.finished > 0)
    t["return_rate"] = t.returns / t.finished.where(t.finished > 0)
    t["cod_share"] = t.cod / t.orders
    t["repeat_rate"] = g[rep].mean() if rep else None
    t["kappa"] = t.contribution / t.gross
    tot_k = float(t.contribution.sum() / t.gross.sum()) if t.gross.sum() else None
    t.attrs["kappa_all"] = tot_k
    return t.reset_index()


def kappa_shrunk(t: pd.DataFrame, prior_orders: float) -> dict:
    """state_key -> kappa pulled toward the account's kappa by prior_orders pseudo orders."""
    ka = t.attrs.get("kappa_all")
    if not ka:
        return {}
    return {r.state_key: (r.orders * r.kappa + prior_orders * ka) / (r.orders + prior_orders) for r in t.itertuples()}


# ------------------------------------------------------------------ loading the segment rows

def _w_month(month: str, as_of: date, k: dict) -> float:
    try:
        start = datetime.strptime(str(month)[:7] + "-01", "%Y-%m-%d").date()
    except ValueError:
        return 0.0
    if start > as_of:
        return 0.0
    if start >= as_of - timedelta(days=int(k["recent_days"])) - timedelta(days=27):
        return 1.0
    if start >= as_of - timedelta(days=int(k["history_months"]) * 31):
        return float(k["history_weight"])
    return 0.0


def load_rows(root: Path, con, as_of: date, k: dict) -> tuple[pd.DataFrame, list[dict], list[str]]:
    """All segment rows (level, entity_id, campaign_id, dimension, segment, month, w, spend, impressions, purchases,
    value) plus the sources used and what is missing."""
    from core.memory import warehouse
    has = lambda t: warehouse.has_table(con, t)
    num = "CAST(coalesce(try_cast({c} AS DOUBLE), 0) AS DOUBLE)"
    cols = f"{num.format(c='spend')} spend, {num.format(c='impressions')} impressions, " \
           f"{num.format(c='purchases')} purchases, {num.format(c='purchase_value')} AS \"value\""
    frames, sources, missing = [], [], []

    def add(df, level, dim, window, src):
        if df is None or df.empty:
            return
        df = df.copy()
        df["level"], df["dimension"], df["window"] = level, dim, window
        frames.append(df)
        sources.append({"dimension": dim, "level": level, "window": window, "source": src, "rows": int(len(df)),
                        "spend": round(float(df.spend.sum()), 2)})

    # age x gender: ad x month summed to the ad set (else ad lifetime, else campaign x month)
    if has("raw.meta_ad_monthly_by_age_gender"):
        ag = con.execute(f"""SELECT CAST(adset_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id,
                   CAST("month" AS VARCHAR) AS "month", lower(CAST(gender AS VARCHAR)) || ' ' || CAST(age AS VARCHAR) segment, {cols}
                   FROM raw.meta_ad_monthly_by_age_gender""").df()
        add(ag, "adset", "age_gender", "monthly", "raw.meta_ad_monthly_by_age_gender (ad x month, summed to the ad set)")
    elif has("raw.meta_ad_lifetime_by_age_gender"):
        ag = con.execute(f"""SELECT CAST(adset_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id,
                   NULL AS "month", lower(CAST(gender AS VARCHAR)) || ' ' || CAST(age AS VARCHAR) segment, {cols}
                   FROM raw.meta_ad_lifetime_by_age_gender""").df()
        add(ag, "adset", "age_gender", "lifetime", "raw.meta_ad_lifetime_by_age_gender (ad lifetime, summed to the ad set)")
    elif has("raw.meta_campaign_monthly_by_age_gender"):
        ag = con.execute(f"""SELECT CAST(campaign_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id,
                   CAST("month" AS VARCHAR) AS "month", lower(CAST(gender AS VARCHAR)) || ' ' || CAST(age AS VARCHAR) segment, {cols}
                   FROM raw.meta_campaign_monthly_by_age_gender""").df()
        add(ag, "campaign", "age_gender", "monthly", "raw.meta_campaign_monthly_by_age_gender")
    else:
        missing.append("age and gender: no breakdown pulled yet")
    if frames and frames[-1]["dimension"].iat[0] == "age_gender":
        base = frames[-1]
        a = base.copy()
        a["segment"] = a.segment.str.split(" ", n=1).str[1]
        add(a.drop(columns=["level", "dimension", "window"]), base.level.iat[0], "age", base.window.iat[0], "age x gender rows, by age")
        gdf = base.copy()
        gdf["segment"] = gdf.segment.str.split(" ", n=1).str[0]
        add(gdf.drop(columns=["level", "dimension", "window"]), base.level.iat[0], "gender", base.window.iat[0], "age x gender rows, by gender")

    # device: campaign x month
    if has("raw.meta_campaign_monthly_by_device"):
        dv = con.execute(f"""SELECT CAST(campaign_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id,
                   CAST("month" AS VARCHAR) AS "month", lower(CAST(device_platform AS VARCHAR)) segment, {cols}
                   FROM raw.meta_campaign_monthly_by_device""").df()
        dv["segment"] = dv.segment.map(lambda s: DEVICE_RULE.get(s, s.upper()))
        add(dv, "campaign", "device", "monthly", "raw.meta_campaign_monthly_by_device (campaign x month)")
    else:
        missing.append("device: no breakdown pulled yet")
    missing.append("operating system (Android or iOS): Meta's breakdowns here have no OS split, so no OS rules")

    # region: campaign x month
    if has("raw.meta_campaign_monthly_by_region"):
        rg = con.execute(f"""SELECT CAST(campaign_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id,
                   CAST("month" AS VARCHAR) AS "month", CAST(region AS VARCHAR) segment, {cols}
                   FROM raw.meta_campaign_monthly_by_region""").df()
        add(rg, "campaign", "region", "monthly", "raw.meta_campaign_monthly_by_region (campaign x month)")
    else:
        missing.append("location: no region breakdown pulled yet")

    # placement: ad x month file (the connector pull keeps it), else ad lifetime, else campaign x day
    pm = Path(root) / "meta" / "breakdowns" / "ad_monthly_by_placement.csv"
    pl = None
    if pm.exists():
        x = pd.read_csv(pm, dtype={"adset_id": str, "campaign_id": str})
        x = x.rename(columns={"purchase_value": "value"})
        for c in ("spend", "impressions", "purchases", "value"):
            x[c] = pd.to_numeric(x.get(c), errors="coerce").fillna(0.0)
        x["entity_id"], x["month"] = x.adset_id.astype(str), x.month.astype(str)
        x["segment"] = [PLACEMENT_RULE.get((a, b), "AUDIENCE_NETWORK" if a == "audience_network" else f"{a}:{b}")
                        for a, b in zip(x.publisher_platform, x.platform_position)]
        pl = x[["entity_id", "campaign_id", "month", "segment", "spend", "impressions", "purchases", "value"]]
        add(pl, "adset", "placement", "monthly", "meta/breakdowns/ad_monthly_by_placement.csv (ad x month, summed to the ad set)")
    elif has("raw.meta_ad_lifetime_by_placement"):
        x = con.execute(f"""SELECT CAST(adset_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id, NULL AS "month",
                   CAST(publisher_platform AS VARCHAR) pp, CAST(platform_position AS VARCHAR) pos, {cols}
                   FROM raw.meta_ad_lifetime_by_placement""").df()
        x["segment"] = [PLACEMENT_RULE.get((a, b), "AUDIENCE_NETWORK" if a == "audience_network" else f"{a}:{b}")
                        for a, b in zip(x.pp, x.pos)]
        add(x.drop(columns=["pp", "pos"]), "adset", "placement", "lifetime",
            "raw.meta_ad_lifetime_by_placement (ad lifetime, summed to the ad set)")
    # campaign x day too: the fallback for an ad set newer than the ad-level pull (one ad set per campaign is common)
    if has("raw.meta_campaign_daily_by_placement"):
        x = con.execute(f"""SELECT CAST(campaign_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id,
                   CAST("month" AS VARCHAR) AS "month", CAST(publisher_platform AS VARCHAR) pp, CAST(platform_position AS VARCHAR) pos, {cols}
                   FROM raw.meta_campaign_daily_by_placement WHERE campaign_id IS NOT NULL""").df()
        x["segment"] = [PLACEMENT_RULE.get((a, b), "AUDIENCE_NETWORK" if a == "audience_network" else f"{a}:{b}")
                        for a, b in zip(x.pp, x.pos)]
        add(x.drop(columns=["pp", "pos"]), "campaign", "placement", "monthly", "raw.meta_campaign_daily_by_placement (campaign x day)")
    elif pl is None and not has("raw.meta_ad_lifetime_by_placement"):
        missing.append("placement: no breakdown pulled yet")

    if not frames:
        return pd.DataFrame(), sources, missing
    rows = pd.concat(frames, ignore_index=True)
    memo: dict = {}

    def wm(m) -> float:
        key = None if (m is None or (isinstance(m, float) and math.isnan(m))) else str(m)
        if key not in memo:
            memo[key] = 1.0 if key in (None, "None", "nan") else _w_month(key, as_of, k)
        return memo[key]
    rows["w"] = [wm(m) for m in rows.month]
    rows = rows[(rows.w > 0) & (rows.spend > 0) & rows.entity_id.notna()]
    return rows, sources, missing


def aggregate(rows: pd.DataFrame) -> pd.DataFrame:
    """Weighted totals per (level, entity, dimension, segment); raw totals too, for reconciling."""
    r = rows.copy()
    for c in ("spend", "impressions", "purchases", "value"):
        r[c + "_raw"] = r[c]
        r[c] = r[c] * r.w
    g = r.groupby(["level", "entity_id", "campaign_id", "dimension", "window", "segment"], dropna=False)
    return g[["spend", "impressions", "purchases", "value", "spend_raw", "purchases_raw", "value_raw"]].sum().reset_index()


# ------------------------------------------------------------------ the run

def _structure(root: Path, con) -> tuple[pd.DataFrame, pd.DataFrame]:
    from core.memory import warehouse
    sets = con.execute("SELECT * FROM raw.meta_adsets").df() if warehouse.has_table(con, "raw.meta_adsets") else pd.DataFrame()
    camps = con.execute("SELECT * FROM raw.meta_campaigns").df() if warehouse.has_table(con, "raw.meta_campaigns") else pd.DataFrame()
    for df, idc in ((sets, "adset_id"), (camps, "campaign_id")):
        if len(df):
            df[idc] = df[idc].astype(str)
    if len(sets):
        sets["campaign_id"] = sets.campaign_id.astype(str)
    # the newest statuses the console read from Meta (outputs/console/live_status.json), when there are any
    p = Path(root) / "outputs" / "console" / "live_status.json"
    try:
        ls = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        ls = {}
    for df, bucket, idc in ((sets, "adsets", "adset_id"), (camps, "campaigns", "campaign_id")):
        if not len(df):
            continue
        hits = {str(x.get("id")): x for x in ls.get(bucket) or []}
        for i, r in df.iterrows():
            h = hits.get(str(r[idc]))
            if h:
                df.at[i, "status"] = h.get("status") or r.get("status")
                df.at[i, "effective_status"] = h.get("effective_status") or r.get("effective_status")
    return sets, camps


def _readable(dim: str, seg: str) -> str:
    if dim == "age_gender":
        g, _, a = seg.partition(" ")
        return f"{'Women' if g == 'female' else 'Men' if g == 'male' else g.title()} {a}"
    if dim == "gender":
        return {"female": "Women", "male": "Men"}.get(seg, seg.title())
    if dim == "age":
        return f"Age {seg}"
    if dim == "device":
        return {"MOBILE": "Mobile", "DESKTOP": "Desktop"}.get(seg, seg.title())
    if dim == "placement":
        return PLACEMENT_WORDS.get(seg, seg.replace("_", " ").replace(":", " "))
    return seg


def rule_name(r: dict) -> str:
    sign = "+" if r["adj"] > 0 else "−"
    return f"{r['label']} {sign}{abs(round(r['adj'] * 100))}%"


def site_signal(root: Path) -> dict:
    """Optional: the site's own conversion rate by state, device and OS (outputs/ga4/segment_conversion.csv, written by
    the GA4 lander when the brand has GA4). {dimension: {segment: {sessions, purchases, cvr, cvr_ratio}}}. It is shown
    beside a rule as a second opinion; it never sets an adjustment (sessions are not ad spend). {} when absent."""
    p = Path(root) / "outputs" / "ga4" / "segment_conversion.csv"
    if not p.exists():
        return {}
    try:
        d = pd.read_csv(p)
    except (OSError, ValueError):
        return {}
    cols = {c.lower(): c for c in d.columns}
    if {"dimension", "segment", "sessions", "purchases"} <= set(cols):
        return _site_signal_long(d.rename(columns={v: k for k, v in cols.items()}))
    pick = lambda *names: next((cols[n] for n in names if n in cols), None)
    ses, pur = pick("sessions"), pick("purchases", "transactions", "ecommerce_purchases")
    if not ses or not pur:
        return {}
    d[ses], d[pur] = pd.to_numeric(d[ses], errors="coerce").fillna(0), pd.to_numeric(d[pur], errors="coerce").fillna(0)
    tot_s, tot_p = float(d[ses].sum()), float(d[pur].sum())
    if tot_s <= 0 or tot_p <= 0:
        return {}
    base = tot_p / tot_s
    out: dict = {}
    for dim, names in (("region", ("region", "state")), ("device", ("device", "device_category", "devicecategory")),
                       ("os", ("os", "operating_system", "operatingsystem"))):
        c = pick(*names)
        if not c:
            continue
        key = d[c].astype(str)
        if dim == "device":
            key = key.str.lower().map(lambda s: "DESKTOP" if s == "desktop" else "MOBILE" if s in ("mobile", "tablet") else s.upper())
        g = d.groupby(key)[[ses, pur]].sum()
        out[dim] = {str(i): {"sessions": int(r[ses]), "purchases": float(r[pur]), "cvr": round(r[pur] / r[ses], 5) if r[ses] else None,
                             "cvr_ratio": round(r[pur] / r[ses] / base, 3) if r[ses] else None} for i, r in g.iterrows()}
    return out


def _site_signal_long(d: pd.DataFrame) -> dict:
    """The GA4 lander's long file (one row per scope x window x dimension x segment, core/connect/ga4_ingest.py): the
    brand's own paid-Meta visitors when present (else all traffic), over the whole window. cvr_ratio is the shrunk rate
    against that scope's base, so a state with a handful of sessions does not look like a winner."""
    scopes = set(d["scope"].astype(str)) if "scope" in d else set()
    if scopes:
        d = d[d["scope"].astype(str) == ("meta_paid" if "meta_paid" in scopes else sorted(scopes)[0])]
    if "window" in d and (d["window"].astype(str) == "all").any():
        d = d[d["window"].astype(str) == "all"]
    num = lambda v: float(pd.to_numeric(v, errors="coerce")) if pd.notna(pd.to_numeric(v, errors="coerce")) else None
    out: dict = {}
    for dim in ("region", "device", "os"):
        g = d[d["dimension"].astype(str) == dim]
        if g.empty:
            continue
        rows = {}
        for _, r in g.iterrows():
            seg = str(r["segment"])
            if dim == "device":
                seg = "DESKTOP" if seg.lower() == "desktop" else "MOBILE" if seg.lower() in ("mobile", "tablet") else seg.upper()
            ses, pur = num(r["sessions"]) or 0.0, num(r["purchases"]) or 0.0
            base, shrunk = num(r.get("base_cvr")), num(r.get("cvr_shrunk"))
            rows[seg] = {"sessions": int(ses), "purchases": pur, "cvr": round(pur / ses, 5) if ses else None,
                         "cvr_ratio": round(shrunk / base, 3) if base and shrunk is not None else None,
                         "enough": str(r.get("enough")).lower() == "true"}
        out[dim] = rows
    return out


def store_location(rows: pd.DataFrame, orders: pd.DataFrame | None, as_of: date, k: dict) -> pd.DataFrame | None:
    """Account-level location rows when Meta gives no purchases by region: Meta's spend by region (all campaigns,
    weighted by month like every other row) against the store's orders by state in the same months (their count and
    the contribution they kept)."""
    if orders is None or orders.empty:
        return None
    r = rows[rows.dimension == "region"].copy()
    if r.empty:
        return None
    r["key"] = r.segment.map(_norm)
    r["sw"] = r.spend * r.w
    sp = r.groupby("key").agg(segment=("segment", lambda x: x.mode().iat[0] if len(x.mode()) else x.iat[0]),
                              spend=("sw", "sum"), spend_raw=("spend", "sum"), impressions=("impressions", "sum"))
    o = orders.copy()
    o["key"] = o.state.map(_norm)
    o["w"] = [1.0 if pd.isna(d) else _w_month(pd.Timestamp(d).strftime("%Y-%m"), as_of, k) for d in o.date]
    o = o[o.w > 0]
    o["cw"], o["nw"] = o.contribution * o.w, o.w
    og = o.groupby("key").agg(value=("cw", "sum"), purchases=("nw", "sum"), value_raw=("contribution", "sum"),
                              purchases_raw=("order_id", "count"))
    t = sp.join(og, how="left").fillna({"value": 0.0, "purchases": 0.0, "value_raw": 0.0, "purchases_raw": 0})
    t = t[t.spend > 0].reset_index(drop=True)
    if t.empty or t.purchases.sum() <= 0:
        return None
    t["level"], t["entity_id"], t["campaign_id"], t["dimension"], t["window"] = "account", "account", None, "region", "monthly"
    return t[["level", "entity_id", "campaign_id", "dimension", "window", "segment", "spend", "impressions", "purchases",
              "value", "spend_raw", "purchases_raw", "value_raw"]]


def _column(parts: list, sizes: list):
    """Join per-group values into one column. A column with None in it stays object, as pd.concat of the per-group
    frames kept it; one with no None takes its natural numeric type."""
    if all(p is None for p in parts):
        return None
    if any(p is None for p in parts):
        return np.concatenate([np.full(n, None, dtype=object) if p is None else np.asarray(p, dtype=object)
                               for p, n in zip(parts, sizes)])
    return np.concatenate(parts)


def _segment_stats(agg: pd.DataFrame, k: dict, method, kap: dict, kap_all, econ, be) -> pd.DataFrame:
    """Shrunk stats for every (level, entity, dimension) group of agg, rows in groupby order. Works on plain arrays per
    group (about 1,000 groups for a large account) and builds the frame once."""
    cv_, sdf = float(k["value_cv"]), float(k["prior_sd_floor"])
    min_sp, min_pu = float(k["min_segment_spend"]), float(k["min_segment_purchases"])
    by_state = econ.set_index("state_key").orders if (kap and kap_all and econ is not None) else None
    idx, sizes, cols = [], [], {}
    for (_lvl, _eid, dim), g in agg.groupby(["level", "entity_id", "dimension"]):
        n = len(g)
        spend, value = g["spend"].to_numpy(dtype=float), g["value"].to_numpy(dtype=float)
        purchases = g["purchases"].to_numpy(dtype=float)
        c = dict(_shrink_cols(spend, value, purchases, cv_, sdf))
        shrunk = np.full(n, c["shrunk_ratio"]) if np.isscalar(c["shrunk_ratio"]) else c["shrunk_ratio"]
        post_sd = np.full(n, c["post_sd"]) if np.isscalar(c["post_sd"]) else c["post_sd"]
        if dim == "region" and method == "store":
            c["kappa"] = None
            c["orders_in_state"] = g["purchases_raw"].round().astype(int).to_numpy()
            c["true_ratio"] = shrunk
        elif dim == "region" and kap and kap_all:
            segs = g["segment"].tolist()
            c["kappa"] = np.array([kap.get(_norm(x), kap_all) for x in segs], dtype=float)
            c["orders_in_state"] = np.array([int(by_state.get(_norm(x), 0)) for x in segs], dtype=np.int64)
            c["true_ratio"] = shrunk * c["kappa"] / kap_all
        else:
            c["kappa"] = kap_all
            c["orders_in_state"] = None
            c["true_ratio"] = shrunk
        tz = np.array([(math.log(t) / ps) if (t > 0 and ps > 0) else 0.0 for t, ps in zip(c["true_ratio"], post_sd)],
                      dtype=float)
        c["true_z"] = tz
        c["confidence"] = np.array([confidence(z) for z in tz], dtype=object)
        with np.errstate(divide="ignore", invalid="ignore"):
            vs, ps_ = float(np.nansum(value)), float(np.nansum(purchases))
            ok_ = ps_ > 0 and vs > 0
            c["expected_purchases"] = spend * c["base_roas"] / (vs / ps_) if ok_ else purchases * 0
            c["enough"] = (spend >= min_sp) & ((purchases >= min_pu) | (c["expected_purchases"] >= min_pu))
            c["adj"] = np.array([adjustment(t, dim, k) for t in c["true_ratio"]], dtype=float)
            roas = value / np.where(spend > 0, spend, np.nan)
            c["roas"] = roas
            if dim == "region" and method == "store":
                c["true_value"], c["true_roas"], c["profit_per_rupee"] = value, roas, roas - 1
            else:
                kr = (c["kappa"] / kap_all) if (kap_all and dim == "region") else 1.0
                c["true_value"] = value * kr
                c["true_roas"] = roas * (c["true_ratio"] / np.where(shrunk > 0, shrunk, np.nan))
                c["profit_per_rupee"] = (c["true_roas"] / be - 1) if be else None
        for kk, v in c.items():
            cols.setdefault(kk, []).append(None if v is None else (np.full(n, v) if np.isscalar(v) else v))
        idx.append(g.index.to_numpy())
        sizes.append(n)
    st = agg.loc[np.concatenate(idx)].reset_index(drop=True)
    for kk, parts in cols.items():
        col = _column(parts, sizes)
        st[kk] = None if col is None else col
    return st


def analyse(root: str | Path, today: date | None = None, k: dict | None = None, be: float | None = None,
            econ: pd.DataFrame | None = None, econ_source: str | None = None) -> dict:
    """Everything: segment stats, per ad set eligibility and proposals, sources and reconciliation. No writes."""
    root = Path(root).resolve()
    k = k or knobs(root)
    out = {"brand": root.name, "generated": datetime.now().isoformat(timespec="seconds"), "knobs": k,
           "warning": WARNING, "status": "OK", "adsets": [], "stats": [], "sources": [], "missing": []}
    db = root / "warehouse.duckdb"
    if not db.exists():
        return {**out, "status": "NO_DATA", "reason": "No warehouse yet: run the first sync."}
    from core.memory import warehouse
    con = warehouse.connect(db, read_only=True)
    try:
        last = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        if last is None:
            return {**out, "status": "NO_DATA", "reason": "No Meta days in the warehouse yet."}
        as_of = today or (last if isinstance(last, date) else pd.Timestamp(last).date())
        out["as_of"] = str(as_of)
        rows, out["sources"], out["missing"] = load_rows(root, con, as_of, k)
        sets, camps = _structure(root, con)
        d30 = con.execute("""SELECT CAST(entity_id AS VARCHAR) adset_id, CAST(sum(spend) AS DOUBLE) spend,
                                    CAST(sum(purchases) AS DOUBLE) purchases, CAST(sum(purchase_value) AS DOUBLE) AS "value"
                             FROM main.meta_daily_insights WHERE level='adset' AND date > CAST(? AS DATE) - INTERVAL 30 DAY
                             GROUP BY 1""", [str(as_of)]).df()
        recon = _reconcile(con, rows) if len(rows) else []
    finally:
        con.close()
    out["reconcile"] = recon
    if rows.empty:
        return {**out, "status": "DEGRADED", "reason": "No breakdown files yet (age and gender, placement, device or "
                "region). Pull them first: python -m core.pack pull, or the connector's nightly plan."}
    if be is None:
        be = _breakeven(root)
    out["breakeven_roas"] = be
    orders, osrc = (order_outcomes(root) if econ is None else (None, econ_source))
    if econ is None:
        econ, econ_source = state_economics(root, orders, osrc)
    kap = kappa_shrunk(econ, float(k["state_prior_orders"])) if econ is not None else {}
    kap_all = econ.attrs.get("kappa_all") if econ is not None else None
    out["location_economics"] = {"source": econ_source, "kappa_all": kap_all,
                                 "states": [] if econ is None else [
                                     {kk: (None if isinstance(v, float) and math.isnan(v) else (round(v, 4) if isinstance(v, float) else v))
                                      for kk, v in r.items()} for r in econ.to_dict("records")]}

    agg = aggregate(rows)
    reg = agg[agg.dimension == "region"]
    method = None
    if len(reg) and reg.purchases.sum() > 0:
        method = "meta"   # Meta's region rows carry purchases: its ROAS, corrected by what each state's orders keep
        if econ is None:
            out["missing"].append(f"order outcomes by state ({econ_source}): location rules use Meta's numbers only")
    elif len(reg):
        agg = agg[agg.dimension != "region"]
        loc = store_location(rows, orders, as_of, k) if orders is not None else None
        if loc is not None and len(loc):
            agg = pd.concat([agg, loc], ignore_index=True)
            method = "store"
            out["sources"].append({"dimension": "region", "level": "account", "window": "monthly",
                                   "source": f"Meta spend by region (all campaigns) against store orders by state ({econ_source})",
                                   "rows": int(len(loc)), "spend": round(float(loc.spend_raw.sum()), 2)})
        else:
            out["missing"].append("location: Meta gives no purchases by region, and there are no orders by state "
                                  f"({econ_source}), so no location rules")
    out["location_method"] = {"meta": "Meta's purchases by region, times what each state's orders keep",
                              "store": ("Meta gives no purchases by region, so each state's value is the contribution its "
                                        f"store orders kept, per {_cur.unit_word()} Meta spent there, against the account's average. "
                                        "Store orders include every channel, so a state that sells well without ads "
                                        "looks better than ads alone made it; the rules are the same for every ad set."),
                              None: None}[method]
    st = _segment_stats(agg, k, method, kap, kap_all, econ, be)

    # ------------------------------------------------------------ ad sets
    if sets.empty:
        out["status"] = "DEGRADED"
        out["reason"] = "No ad set structure file (meta/adsets.csv) yet, so eligibility cannot be read."
        out["stats"] = _stats_records(st)
        return out
    camp_by = {r["campaign_id"]: r for r in camps.to_dict("records")} if len(camps) else {}
    s30 = {r.adset_id: r for r in d30.itertuples()}
    seen_adsets = set(agg[agg.level == "adset"].entity_id)
    keep = sets[(sets.effective_status.astype(str).str.upper().eq("ACTIVE")) | sets.adset_id.isin(set(d30[d30.spend > 0].adset_id))]
    min_conf = CONF_RANK.get(str(k["min_confidence"]), 1)
    sig = site_signal(root)
    if sig:
        out["site_signal"] = {"source": "outputs/ga4/segment_conversion.csv", "by": sig,
                              "note": "The site's own conversion rate per state, device and OS against its average. Shown "
                                      "beside a rule as a second opinion; it never sets the adjustment."}
    for a in keep.to_dict("records"):
        aid, cid = str(a["adset_id"]), str(a.get("campaign_id"))
        c = camp_by.get(cid, {})
        r30 = s30.get(aid)
        sp30 = float(r30.spend) if r30 is not None and r30.spend == r30.spend else 0.0
        pu30 = float(r30.purchases) if r30 is not None and r30.purchases == r30.purchases else 0.0
        v30 = float(r30.value) if r30 is not None and r30.value == r30.value else 0.0
        el = eligibility(a, c, sp30, pu30, k)
        n_sets = int((sets.campaign_id == cid).sum())
        item = {"adset_id": aid, "adset_name": a.get("adset_name"), "campaign_id": cid, "campaign_name": c.get("campaign_name") or a.get("campaign_name"),
                "status": a.get("effective_status"), "spend_30d": round(sp30, 2), "purchases_30d": pu30,
                "roas_30d": round(v30 / sp30, 2) if sp30 else None, **el, "rules": [], "dropped": [], "watch": [],
                "levels_used": {}}
        if el["eligible"]:
            cands, watch, lv_raw = [], [], {}
            for dim in DIMENSIONS:
                if el["limited"] and dim in ("age_gender", "age", "gender") and any("special ad" in x for x in el["limited"]):
                    continue
                lvl, seg = None, None
                for lv, eid in (("adset", aid), ("campaign", cid), ("account", "account")):
                    x = st[(st.level == lv) & (st.entity_id == eid) & (st.dimension == dim)]
                    if len(x):
                        lvl, seg = lv, x
                        break
                if seg is None:
                    continue
                lv_raw[dim] = lvl
                item["levels_used"][dim] = {"adset": "ad set", "account": "account (same for every ad set)"}.get(
                    lvl, "campaign" if n_sets == 1 else "campaign (shared by its ad sets)")
                for r in seg.to_dict("records"):
                    crit = criteria_for(dim, r["segment"])
                    if crit is None:
                        continue
                    cand = {"dimension": dim, "segment": r["segment"], "label": _readable(dim, r["segment"]), "criteria": crit,
                            "adj": r["adj"], "z": r["true_z"], "confidence": r["confidence"], "level": lvl,
                            "spend": round(r["spend"], 2), "purchases": round(r["purchases"], 1), "roas": _r(r["roas"]),
                            "base_roas": _r(r["base_roas"]), "true_roas": _r(r["true_roas"]), "ratio": _r(r["ratio"], 3),
                            "shrunk_ratio": _r(r["shrunk_ratio"], 3), "true_ratio": _r(r["true_ratio"], 3),
                            "lo90": _r(r["lo90"], 3), "hi90": _r(r["hi90"], 3), "orders_in_state": r.get("orders_in_state"),
                            "window": r.get("window"), "value_kind": f"store profit per {_cur.unit_word()}" if (dim == "region" and lvl == "account") else "ROAS",
                            "site": (sig.get(dim) or {}).get(str(r["segment"])) or (sig.get(dim) or {}).get(next(
                                (kk for kk in (sig.get(dim) or {}) if _norm(kk) == _norm(r["segment"])), ""))}
                    if not r["enough"]:
                        continue
                    if abs(r["adj"]) >= float(k["min_effect"]) and CONF_RANK[r["confidence"]] >= min_conf:
                        cands.append(cand)
                    elif r["ratio"] == r["ratio"] and abs(r["ratio"] - 1) >= 2 * float(k["min_effect"]):
                        watch.append(cand)   # looks different on its own numbers, but the evidence is thin
            rules, dropped = order_rules(cands, min(int(k["max_rules"]), MAX_RULES_META), float(k["min_effect"]))
            for r in rules:
                r["name"] = rule_name(r)
            item.update(rules=rules, dropped=dropped, watch=sorted(watch, key=lambda x: -abs(x["z"]))[:8],
                        overlap=overlap_note(rules), impact=impact(rules, st, aid, cid, lv_raw, sp30, be, k))
            if not rules and not lv_raw:
                item["no_rules_why"] = ("No breakdown rows for this ad set or its campaign yet (it is newer than the "
                                        "last breakdown pull). Proposals come after the next pull.")
            elif not rules:
                item["no_rules_why"] = ("No segment differs from this ad set's average by enough, with enough purchases "
                                        "behind it, to justify a rule yet." if not watch else
                                        "Some segments look different, but the evidence is not strong enough yet; they are "
                                        "listed under 'watch'.")
        out["adsets"].append(item)
    out["adsets"].sort(key=lambda x: (not x["eligible"], -len(x["rules"]), -x["spend_30d"]))
    out["stats"] = _stats_records(st[st.entity_id.isin({x["adset_id"] for x in out["adsets"]} | {x["campaign_id"] for x in out["adsets"]} | {"account"})])
    out["counts"] = {"adsets": len(out["adsets"]), "eligible": sum(x["eligible"] for x in out["adsets"]),
                     "with_rules": sum(bool(x["rules"]) for x in out["adsets"])}
    return out


def _r(v, nd=2):
    try:
        return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), nd)
    except (TypeError, ValueError):
        return None


def _stats_records(st: pd.DataFrame) -> list[dict]:
    keep = ["level", "entity_id", "campaign_id", "dimension", "window", "segment", "spend", "impressions", "purchases", "value",
            "spend_raw", "purchases_raw", "value_raw", "roas", "base_roas", "ratio", "shrunk_ratio", "true_ratio", "true_value",
            "true_roas", "profit_per_rupee", "lo90", "hi90", "true_z", "confidence", "adj", "enough", "kappa", "orders_in_state", "weight"]
    d = st[[c for c in keep if c in st.columns]].copy()
    return [{kk: _r(v, 4) if isinstance(v, float) else (bool(v) if isinstance(v, (bool,)) else v) for kk, v in r.items()}
            for r in d.to_dict("records")]


def impact(rules: list[dict], st: pd.DataFrame, aid: str, cid: str, levels: dict, spend30: float, be: float | None,
           k: dict) -> dict | None:
    """Rough estimate: Meta moves spend toward each raised segment in proportion to (1 + adj) ** elasticity."""
    if not rules:
        return None
    lifts = {}
    for dim in {r["dimension"] for r in rules}:
        lvl = levels.get(dim, "campaign")
        seg = st[(st.level == lvl) & (st.entity_id == {"adset": aid, "campaign": cid}.get(lvl, "account")) & (st.dimension == dim)]
        if seg.empty or seg.spend.sum() <= 0:
            continue
        adj = {r["segment"]: r["adj"] for r in rules if r["dimension"] == dim}
        w = seg.spend / seg.spend.sum()
        w2 = w * seg.segment.map(lambda s: (1 + adj.get(s, 0.0)) ** float(k["elasticity"]))
        w2 = w2 / w2.sum()
        before = float((w * seg.true_ratio).sum())
        after = float((w2 * seg.true_ratio).sum())
        if before > 0:
            lifts[dim] = after / before - 1
    if not lifts:
        return None
    lo, hi = max(lifts.values()), sum(lifts.values())
    lo, hi = min(lo, hi), max(lo, hi)
    out = {"by_dimension": {d: round(v, 4) for d, v in lifts.items()}, "roas_lift_low": round(lo, 4), "roas_lift_high": round(hi, 4),
           "label": "estimate", "how": ("If Meta moves this ad set's spend toward each segment in proportion to its bid "
                                       f"change, the true return per {_cur.unit_word()} moves by this much. Low: the biggest single "
                                       "kind of rule; high: all kinds added up. People who match two rules make the "
                                       "real number smaller.")}
    if be and spend30:
        base = rules[0]["base_roas"] or 0
        if base:
            out["profit_30d_low"] = round(spend30 * base / be * lo, 0)
            out["profit_30d_high"] = round(spend30 * base / be * hi, 0)
            out["profit_how"] = (f"At the last 30 days' spend ({spend30:,.0f}) and break-even ROAS {be:.2f}: extra "
                                 "contribution after ad spend for the same spend, before any change in cost per result.")
    return out


def _breakeven(root: Path) -> float | None:
    try:
        from core.act.refresh import _breakeven as be
        from core.engine.workspace import Workspace
        v = be(root, Workspace(str(root)).brain())
        return float(v) if v else None
    except BaseException:
        return None


def _reconcile(con, rows: pd.DataFrame) -> list[dict]:
    """Each breakdown's raw spend per month against the warehouse's own monthly or daily totals (same level)."""
    out = []
    raw = rows[rows.dimension.isin(["age_gender", "device", "region", "placement"])]
    for (dim, lvl, win), g in raw.groupby(["dimension", "level", "window"]):
        if win != "monthly":
            tot = float(g.spend.sum())
            ids = sorted(set(g.entity_id))
            ref = _q1(con, f"SELECT CAST(sum(spend) AS DOUBLE) FROM main.meta_daily_insights WHERE level='{lvl}' AND "
                           f"CAST(entity_id AS VARCHAR) IN ({','.join('?' for _ in ids)})", ids) if ids else None
            out.append({"dimension": dim, "level": lvl, "window": win, "breakdown_spend": round(tot, 2),
                        "warehouse_spend": _r(ref), "gap_pct": _r((tot / ref - 1) * 100, 2) if ref else None,
                        "note": "lifetime file vs every day the warehouse holds for the same entities"})
            continue
        by_m = g.groupby("month").spend.sum()
        ids = sorted(set(g.entity_id))
        months = sorted(by_m.index)
        ref = con.execute(f"""SELECT strftime(date, '%Y-%m') m, CAST(sum(spend) AS DOUBLE) s FROM main.meta_daily_insights
                              WHERE level='{lvl}' AND CAST(entity_id AS VARCHAR) IN ({','.join('?' for _ in ids)}) GROUP BY 1""",
                          ids).df().set_index("m").s if ids else pd.Series(dtype=float)
        tot_b = float(by_m.sum())
        tot_r = float(sum(ref.get(m, 0.0) for m in months))
        worst = max(((abs(by_m[m] / ref.get(m) - 1), m) for m in months if ref.get(m)), default=(None, None))
        out.append({"dimension": dim, "level": lvl, "window": win, "months": len(months), "breakdown_spend": round(tot_b, 2),
                    "warehouse_spend": round(tot_r, 2), "gap_pct": _r((tot_b / tot_r - 1) * 100, 2) if tot_r else None,
                    "worst_month": worst[1], "worst_month_gap_pct": _r(worst[0] * 100, 2) if worst[0] is not None else None})
    return out


def _q1(con, sql, args):
    try:
        r = con.execute(sql, args).fetchone()
        return r[0] if r else None
    except Exception:
        return None


# ------------------------------------------------------------------ the Ads Manager sheet and the API spec

def sheet(item: dict, account_id: str | None) -> dict:
    """What the owner types into Ads Manager, rule by rule, plus the Marketing API body for the same rule set."""
    acct = str(account_id or "").removeprefix("act_")
    lines, api_rules = [], []
    for r in item.get("rules") or []:
        crit_words = []
        api_c = []
        for t, vals in r["criteria"].items():
            word = {"AGE": "Age", "GENDER": "Gender", "DEVICE_PLATFORM": "Device platform", "PLACEMENT": "Placement",
                    "LOCATION": "Location (region)", "OS_TYPE": "Operating system"}[t]
            shown = [PLACEMENT_WORDS.get(v, v.title() if t in ("GENDER", "DEVICE_PLATFORM") else v) for v in vals]
            crit_words.append(f"{word}: {', '.join(shown)}")
            api_c.append({"criteria_type": t, "operator": "CONTAINS", "criteria_values": vals,
                          "criteria_value_types": ["LOCATION_REGION" if t == "LOCATION" else "NONE" for _ in vals]})
        lines.append({"order": r["order"], "name": r["name"], "criteria": crit_words,
                      "change": f"{'Increase' if r['adj'] > 0 else 'Decrease'} by {abs(round(r['adj'] * 100))}%"})
        api_rules.append({"name": r["name"], "adjust_sign": "INCREASE" if r["adj"] > 0 else "DECREASE",
                          "adjust_value": abs(int(round(r["adj"] * 100))), "criterias": api_c})
    name = f"AIB {item.get('adset_name') or item['adset_id']} {date.today():%d %b}"[:100]
    region_note = ("Location rules name the state; in Ads Manager pick it by name. The API needs Meta's region key "
                   "instead of the name.") if any("LOCATION" in r["criteria"] for r in item.get("rules") or []) else None
    return {"rule_set_name": name, "rules": lines,
            "steps": ["Open Ads Manager > Advertising settings > Value rules (or the ad set's Value rules section).",
                      "Create a rule set with the name above.",
                      "Add each rule below in this order (Change rule order if needed): its criteria, Increase or "
                      "Decrease, and the percent.",
                      "Save the rule set, then copy its ID (the number Meta shows for the rule set).",
                      "Back here, paste the ID and press Attach: the console stages it on this ad set in Meta's draft, "
                      "and you publish it with one more click."],
            "links": {"ad_set": f"https://adsmanager.facebook.com/adsmanager/manage/adsets/edit?act={acct}&selected_adset_ids={item['adset_id']}" if acct else None,
                      "advertising_settings": f"https://adsmanager.facebook.com/adsmanager/manage/campaigns?act={acct}" if acct else None},
            "api_body": {"endpoint": f"POST /act_{acct}/value_rule_set" if acct else "POST /act_<id>/value_rule_set",
                         "name": name, "rules": api_rules},
            "region_note": region_note, "warning": WARNING}


# ------------------------------------------------------------------ measurement after apply

def readout(root: Path, adset_id: str, applied_at: str, days: int | None = None, be: float | None = None) -> dict:
    """N days before vs after the rules went live: the ad set's spend, ROAS, purchases and its age-gender mix, plus a
    keep / roll back / too early call. Daily totals from main.meta_daily_insights; the mix from the age x gender
    breakdown (whole months, so it lags)."""
    root = Path(root)
    k = knobs(root)
    days = int(days or k["readout_days"])
    t0 = pd.Timestamp(str(applied_at)[:10])
    from core.memory import warehouse
    con = warehouse.connect(root / "warehouse.duckdb", read_only=True)
    try:
        d = con.execute("""SELECT date, CAST(spend AS DOUBLE) spend, CAST(purchases AS DOUBLE) purchases,
                                  CAST(purchase_value AS DOUBLE) AS "value" FROM main.meta_daily_insights
                           WHERE level='adset' AND CAST(entity_id AS VARCHAR) = ?""", [str(adset_id)]).df()
        last = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        mix = None
        if warehouse.has_table(con, "raw.meta_ad_monthly_by_age_gender"):
            mix = con.execute("""SELECT CAST("month" AS VARCHAR) AS "month", lower(CAST(gender AS VARCHAR)) || ' ' || CAST(age AS VARCHAR) seg,
                                        CAST(sum(try_cast(spend AS DOUBLE)) AS DOUBLE) spend FROM raw.meta_ad_monthly_by_age_gender
                                 WHERE CAST(adset_id AS VARCHAR) = ? GROUP BY 1, 2""", [str(adset_id)]).df()
    finally:
        con.close()
    d["date"] = pd.to_datetime(d.date)
    last = pd.Timestamp(last) if last is not None else d.date.max()
    after_days = int(max(0, (last - t0).days + 1))
    n = min(days, after_days)
    pre = d[(d.date < t0) & (d.date >= t0 - pd.Timedelta(days=days))]
    post = d[(d.date >= t0) & (d.date < t0 + pd.Timedelta(days=n))] if n else d.iloc[0:0]

    def tot(x):
        s, p, v = float(x.spend.sum()), float(x.purchases.sum()), float(x.value.sum())
        return {"days": int(x.date.nunique()), "spend": round(s, 2), "purchases": p, "value": round(v, 2),
                "roas": round(v / s, 3) if s else None, "cpa": round(s / p, 2) if p else None,
                "profit_per_rupee": round(v / s / be - 1, 3) if (s and be) else None}
    b, a = tot(pre), tot(post)
    call, why = "too_early", f"Only {after_days} day(s) since the rules went live; the read needs {days}."
    if n >= days and a["purchases"] >= float(k["min_segment_purchases"]) and b["roas"] and a["roas"] is not None:
        drop = 1 - a["roas"] / b["roas"]
        if drop > float(k["rollback_drop"]) and (be is None or a["roas"] < max(be, b["roas"])):
            call, why = "roll_back", (f"Return per {_cur.unit_word()} fell {drop:.0%} ({b['roas']:.2f} to {a['roas']:.2f}) in the {days} days "
                                      "after the rules went live. Suggest switching them off.")
        else:
            call, why = "keep", f"Return per {_cur.unit_word()} {b['roas']:.2f} before, {a['roas']:.2f} after: keep the rules."
    elif n >= days:
        why = f"{a['purchases']:.0f} purchases since the rules went live: too few to judge yet."
    mix_out = None
    if mix is not None and len(mix):
        m0 = t0.strftime("%Y-%m")
        def share(x):
            s = x.groupby("seg").spend.sum()
            return (s / s.sum()).round(4).to_dict() if s.sum() else {}
        mix_out = {"before_months": sorted(set(mix[mix.month < m0].month))[-2:], "after_months": sorted(set(mix[mix.month >= m0].month)),
                   "before": share(mix[(mix.month < m0) & mix.month.isin(sorted(set(mix[mix.month < m0].month))[-2:])]),
                   "after": share(mix[mix.month >= m0]),
                   "note": "Meta gives age and gender by whole month, so the mix is month against month."}
    return {"adset_id": str(adset_id), "applied_at": str(applied_at), "window_days": days, "days_since": after_days,
            "before": b, "after": a, "call": call, "why": why, "mix": mix_out, "breakeven_roas": be,
            "note": "Meta's connector has no value-rules breakdown, so the read compares the ad set before and after, "
                    "and its age-gender mix by month."}


# ------------------------------------------------------------------ the warehouse tables and the files

DDL = {
    "segment_stats": """CREATE TABLE IF NOT EXISTS value_rules.segment_stats (
        run_id VARCHAR, brand VARCHAR, as_of DATE, level VARCHAR, entity_id VARCHAR, campaign_id VARCHAR,
        dimension VARCHAR, segment VARCHAR, "window" VARCHAR, spend DOUBLE, impressions DOUBLE, purchases DOUBLE,
        meta_value DOUBLE, true_value DOUBLE, spend_raw DOUBLE, purchases_raw DOUBLE, meta_value_raw DOUBLE,
        roas DOUBLE, base_roas DOUBLE, ratio DOUBLE, shrunk_ratio DOUBLE, true_ratio DOUBLE, true_roas DOUBLE,
        lo90 DOUBLE, hi90 DOUBLE, z DOUBLE, confidence VARCHAR, adj_pct DOUBLE, enough BOOLEAN, kappa DOUBLE,
        orders_in_state INTEGER, computed_at TIMESTAMP)""",
    "proposals": """CREATE TABLE IF NOT EXISTS value_rules.proposals (
        run_id VARCHAR, brand VARCHAR, as_of DATE, campaign_id VARCHAR, adset_id VARCHAR, adset_name VARCHAR,
        eligible BOOLEAN, reasons VARCHAR, n_rules INTEGER, rules JSON, evidence JSON, expected_lift_low DOUBLE,
        expected_lift_high DOUBLE, expected_profit_30d_low DOUBLE, expected_profit_30d_high DOUBLE, status VARCHAR,
        rule_set_id VARCHAR, ticket_id VARCHAR, applied_at TIMESTAMP, readout JSON, computed_at TIMESTAMP)""",
    "actions": """CREATE TABLE IF NOT EXISTS value_rules.actions (
        acted_at TIMESTAMP, brand VARCHAR, adset_id VARCHAR, step VARCHAR, ticket_id VARCHAR, status VARCHAR,
        rule_set_id VARCHAR, mode VARCHAR, result VARCHAR, payload JSON)""",
}


def ensure_tables(con) -> None:
    con.execute("CREATE SCHEMA IF NOT EXISTS value_rules")
    for ddl in DDL.values():
        con.execute(ddl)


def latest_actions(con, brand: str) -> dict:
    """adset_id -> its newest action row (status: sheet, staged, applied, rolled_back, failed, ...)."""
    try:
        df = con.execute("""SELECT * FROM value_rules.actions WHERE brand = ? ORDER BY acted_at""", [brand]).df()
    except Exception:
        return {}
    out = {}
    for r in df.to_dict("records"):
        out[str(r["adset_id"])] = r
    return out


def write(root: Path, res: dict) -> dict:
    """outputs/value_rules/{proposals.json, segment_stats.csv, sheets/} and the warehouse tables (when the warehouse
    can be opened for writing; otherwise the files alone, and the reason)."""
    root = Path(root)
    out_dir = root / "outputs" / "value_rules"
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("VR-%Y%m%d-%H%M%S")
    res["run_id"] = run_id
    stats = pd.DataFrame(res.get("stats") or [])
    if len(stats):
        stats.to_csv(out_dir / "segment_stats.csv", index=False)
    wrote = {"files": [str((out_dir / "proposals.json").relative_to(root))]}
    acct = _account(root)
    from core.memory import warehouse
    try:
        con = warehouse.connect(root / "warehouse.duckdb")
    except Exception as e:
        wrote["warehouse"] = f"not written: {str(e).splitlines()[0][:160]}"
        con = None
    acts = {}
    if con is not None:
        try:
            ensure_tables(con)
            acts = latest_actions(con, root.name)
            con.execute("DELETE FROM value_rules.segment_stats WHERE brand = ?", [root.name])
            con.execute("DELETE FROM value_rules.proposals WHERE brand = ?", [root.name])
            now = datetime.now()
            if len(stats):
                s = stats.rename(columns={"value": "meta_value", "value_raw": "meta_value_raw", "true_z": "z", "adj": "adj_pct"})
                s["adj_pct"] = s.adj_pct * 100
                s["run_id"], s["brand"], s["as_of"], s["computed_at"] = run_id, root.name, res.get("as_of"), now
                cols = ["run_id", "brand", "as_of", "level", "entity_id", "campaign_id", "dimension", "segment", "window", "spend",
                        "impressions", "purchases", "meta_value", "true_value", "spend_raw", "purchases_raw", "meta_value_raw",
                        "roas", "base_roas", "ratio", "shrunk_ratio", "true_ratio", "true_roas", "lo90", "hi90", "z",
                        "confidence", "adj_pct", "enough", "kappa", "orders_in_state", "computed_at"]
                for c in cols:
                    if c not in s.columns:
                        s[c] = None
                s = s[cols]
                con.register("vr_stats", s)
                con.execute("INSERT INTO value_rules.segment_stats SELECT * FROM vr_stats")
                con.unregister("vr_stats")
            for a in res.get("adsets") or []:
                act = acts.get(a["adset_id"]) or {}
                imp = a.get("impact") or {}
                con.execute("INSERT INTO value_rules.proposals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
                    run_id, root.name, res.get("as_of"), a["campaign_id"], a["adset_id"], a.get("adset_name"), a["eligible"],
                    "; ".join(a["reasons"] + a.get("limited", [])), len(a["rules"]), json.dumps(a["rules"], default=str),
                    json.dumps({"watch": a.get("watch"), "levels_used": a.get("levels_used"), "dropped": a.get("dropped")}, default=str),
                    imp.get("roas_lift_low"), imp.get("roas_lift_high"), imp.get("profit_30d_low"), imp.get("profit_30d_high"),
                    act.get("status") or ("draft" if a["rules"] else ("ineligible" if not a["eligible"] else "no_rules")),
                    act.get("rule_set_id"), act.get("ticket_id"), act.get("acted_at") if act.get("status") == "applied" else None,
                    None, now])
            wrote["warehouse"] = "value_rules.segment_stats, value_rules.proposals"
        except Exception as e:
            wrote["warehouse"] = f"not written: {type(e).__name__}: {str(e)[:160]}"
        finally:
            con.close()
    for a in res.get("adsets") or []:
        act = acts.get(a["adset_id"]) or {}
        a["status"] = act.get("status") or ("draft" if a["rules"] else ("ineligible" if not a["eligible"] else "no_rules"))
        if a["rules"]:
            a["sheet"] = sheet(a, acct)
    res["account_id"] = acct
    res["written"] = wrote
    slim = {kk: v for kk, v in res.items() if kk != "stats"}
    (out_dir / "proposals.json").write_text(json.dumps(slim, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    return wrote


def _account(root: Path) -> str | None:
    try:
        from core.connect import connections
        a = (connections.load(root).get("meta") or {}).get("account_id")
        return str(a).removeprefix("act_") if a else None
    except Exception:
        return None


def run(root: str | Path, today: date | None = None) -> dict:
    root = Path(root).resolve()
    res = analyse(root, today)
    if res.get("status") == "NO_DATA":
        out_dir = root / "outputs" / "value_rules"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "proposals.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
        return res
    res["written"] = write(root, res)
    return res


def summary(res: dict) -> dict:
    """The short form a job step or the daily run prints."""
    top = []
    for a in res.get("adsets") or []:
        for r in a.get("rules") or []:
            top.append(f"{a.get('adset_name')} ({a['adset_id']}): #{r['order']} {r['name']} [{r['confidence']}]")
    return {"status": res.get("status"), "reason": res.get("reason"), "as_of": res.get("as_of"), "counts": res.get("counts"),
            "rules": top[:12], "missing": res.get("missing"), "written": res.get("written")}


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(summary(run(sys.argv[1])), indent=1, default=str))
