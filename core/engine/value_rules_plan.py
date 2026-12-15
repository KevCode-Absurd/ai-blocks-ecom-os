"""Value rules, planned three ways from the brand's own history: one account-wide rule set, rules per live campaign,
and a look back at past campaigns. Builds on core/engine/value_rules.py (the per ad set proposals and the apply flow)
and reuses its statistics, Meta's limits, rule ordering, eligibility and the Ads Manager setup sheet.

What a value rule is (Meta help 535014515741813; Marketing API "value rules"): a percent change to the bid for a sale
from people who match its criteria (age, gender, location, device, placement, OS). Up to 10 rules a set, the first
matching rule wins, up to 6 rule sets an account, one rule set per ad set. Not allowed with a ROAS goal or a bid cap.

Three goals (the owner picks; the brand's default is profit when its break-even is known):
  poas   profit per rupee of ad spend: Meta's sales value times what a rupee of sales keeps (by state when the
         brand has order outcomes by state), per rupee spent. The default: it is what the business banks.
  roas   sales value per rupee spent, as Meta reports it.
  aov    sales value per order: Meta's own meaning of a value rule ("a sale from this group is worth X% more"). Best
         for Highest volume campaigns, where Meta otherwise treats every sale the same.

How the numbers are made (code only, never a model):
  1. Segment rows from value_rules.load_rows (months in the recent window count fully, older ones count less). One
     source per dimension (the one with the most spend), so nothing is counted twice.
  2. Account rule set: every campaign pooled per segment, then the same empirical-Bayes shrinkage as the ad set
     engine. A universal rule must also hold across campaigns (spend-weighted share of campaigns where the segment
     sat on the same side of that campaign's own average, at least `agree_min`) and over time (recent months and
     older months must not point opposite ways). A segment that is strong overall but splits by campaign is shown as
     "depends on the campaign", never as a universal rule.
  3. Live campaigns: each campaign's own segment readings, pulled toward the account's value for that segment (not
     toward zero): a hierarchical estimate whose pull strength (tau) is measured from how far campaigns really differ
     from the account. Each rule is tagged as the universal one, stronger or weaker here, the opposite here, or here
     only.
  4. Past campaigns: leave-one-campaign-out. For each past campaign the account rules are rebuilt WITHOUT it, then
     tried on its own numbers: the estimated lift, and how often each rule pointed the right way. Plus the rules that
     campaign should have had in hindsight.
  5. Estimated lift (labelled an estimate everywhere): if Meta moves spend (orders for aov) toward each raised group
     in proportion to its bid change, the goal metric moves by the spend-weighted change. Low = the strongest single
     axis (people, placement, device, location), high = the axes added. Each group gets the one change Meta would give
     it: the first rule in order that covers it.

Usage:
    python -m core.engine.value_rules_plan clients/<brand> [poas|roas|aov] [days]
"""

from __future__ import annotations

import json
import math
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from core.engine import currency as _cur
from core.engine import value_rules as vr

BASES = {
    "poas": {"label": "Profit per rupee (POAS)", "short": "POAS",
             "say": "What a rupee of ad spend brings back in profit after product cost (and, by state, RTO and returns)."},
    "roas": {"label": "Revenue per rupee (ROAS)", "short": "ROAS",
             "say": "Sales value per rupee of ad spend, as Meta reports it."},
    "aov": {"label": "Revenue per order", "short": "Order value",
            "say": "Sales value per order. Meta's own meaning of a value rule: a sale from this group is worth more."},
}
PLAN_DEFAULTS = {"account_max_rules": 8, "agree_min": 0.55, "agree_min_campaigns": 3, "cell_min_purchases": 3,
                 "campaign_min_purchases": 10, "tau_floor": 0.08, "tau_cap": 0.60, "past_max": 30,
                 "past_min_purchases": 15, "live_min_share": 0.02}
_CACHE: dict = {}
_LOCK = threading.Lock()


def knobs(root: Path | None) -> dict:
    k = vr.knobs(root)
    for key, v in PLAN_DEFAULTS.items():
        k.setdefault(key, v)
    try:
        from core.engine.tuning import Tuning
        t = Tuning(root)
        for key in PLAN_DEFAULTS:
            v = t.get(f"value_rules.{key}")
            if v is not None:
                k[key] = v
    except Exception:
        pass
    return k


# ------------------------------------------------------------------ pure helpers (tested)

def stats(spend, value, purchases, basis: str, k: dict, kappa=None, kappa_all=None) -> dict:
    """Shrunk per-segment numbers for one group (one entity x dimension). kappa: per-segment share of sales the brand
    keeps (poas only, location only), against kappa_all."""
    spend = np.asarray(spend, dtype=float)
    value = np.asarray(value, dtype=float)
    purchases = np.asarray(purchases, dtype=float)
    unit = purchases if basis == "aov" else spend
    c = vr._shrink_cols(unit, value, purchases, float(k["value_cv"]), float(k["prior_sd_floor"]))
    n = len(spend)
    full = lambda v: np.full(n, v, dtype=float) if np.isscalar(v) else np.asarray(v, dtype=float)
    shrunk, post_sd = full(c["shrunk_ratio"]), full(c["post_sd"])
    ratio, lo, hi = full(c["ratio"]), full(c["lo90"]), full(c["hi90"])
    if basis == "poas" and kappa is not None and kappa_all:
        f = np.asarray(kappa, dtype=float) / float(kappa_all)
        shrunk, ratio, lo, hi = shrunk * f, ratio * f, lo * f, hi * f
    with np.errstate(divide="ignore", invalid="ignore"):
        z = np.array([(math.log(t) / s) if (t > 0 and s > 0) else 0.0 for t, s in zip(shrunk, post_sd)])
    base = float(c["base_roas"])
    return {"base": base, "ratio": ratio, "true_ratio": shrunk, "lo90": lo, "hi90": hi, "post_sd": post_sd, "z": z,
            "log_obs": full(c["log_ratio"]), "sigma": full(c["sigma"])}


def agreement(cells: pd.DataFrame, basis: str, k: dict) -> dict:
    """segment -> (share of spend in campaigns where the segment sat above its campaign's average, campaigns counted).
    cells: one row per (campaign_id, segment) with spend, value, purchases. A campaign counts when it has
    campaign_min_purchases sales in this dimension and the cell has cell_min_purchases (actual or expected)."""
    out: dict = {}
    if cells.empty:
        return out
    t = cells.groupby("campaign_id")[["spend", "value", "purchases"]].transform("sum")
    unit, unit_t = (cells.purchases, t.purchases) if basis == "aov" else (cells.spend, t.spend)
    with np.errstate(divide="ignore", invalid="ignore"):
        base = t.value / unit_t
        r = (cells.value / unit) / base
        exp_p = cells.spend * (t.purchases / t.spend)
    ok = (t.purchases >= float(k["campaign_min_purchases"])) & (
        (cells.purchases >= float(k["cell_min_purchases"])) | (exp_p >= float(k["cell_min_purchases"]))) & (base > 0)
    d = cells[ok].assign(up=(r[ok] > 1.0))
    for seg, g in d.groupby("segment"):
        s = float(g.spend.sum())
        out[seg] = (float(g.spend[g.up].sum()) / s if s > 0 else None, int(len(g)))
    return out


def lift(shares: np.ndarray, ratios: np.ndarray, adj: np.ndarray, elasticity: float = 1.0) -> float | None:
    """The goal metric's relative change if spend moves to each segment in proportion to (1 + adj) ** elasticity."""
    w = np.asarray(shares, dtype=float)
    r = np.asarray(ratios, dtype=float)
    a = np.asarray(adj, dtype=float)
    keep = np.isfinite(w) & np.isfinite(r) & (w > 0)
    if not keep.any():
        return None
    w, r, a = w[keep], r[keep], a[keep]
    w = w / w.sum()
    w2 = w * (1.0 + a) ** float(elasticity)
    w2 = w2 / w2.sum()
    before = float((w * r).sum())
    return float((w2 * r).sum()) / before - 1.0 if before > 0 else None


def combine(lifts: dict) -> dict | None:
    vals = [v for v in lifts.values() if v is not None]
    if not vals:
        return None
    lo, hi = max(vals), sum(vals)
    return {"by_dimension": {d: round(v, 4) for d, v in lifts.items() if v is not None},
            "low": round(min(lo, hi), 4), "high": round(max(lo, hi), 4)}


AXES = {"people": ("age_gender", "age", "gender"), "placement": ("placement",), "device": ("device",),
        "location": ("region",)}


def effective_adj(rules: list[dict], dim: str, segments) -> np.ndarray:
    """The bid change Meta really gives each group: the first rule in order (on the same axis) that covers it."""
    axis = next((ds for ds in AXES.values() if dim in ds), (dim,))
    rr = [r for r in rules if r.get("dimension") in axis and r.get("criteria")]
    out = []
    for seg in segments:
        crit = vr.criteria_for(dim, seg)
        out.append(next((r["adj"] for r in rr if crit and vr.covers(r["criteria"], crit)), 0.0))
    return np.array(out, dtype=float)


def grid_lift(grids: dict, rules: list[dict], elasticity: float = 1.0) -> dict | None:
    """grids: dim -> (segments, spend shares, ratios). Per axis, the finest grid there (age x gender before age or
    gender alone) with each group's effective change, so a person is counted once per axis."""
    lifts = {}
    for axis, dims in AXES.items():
        dim = next((d for d in dims if d in grids), None)
        if dim is None or not any(r.get("dimension") in dims for r in rules):
            continue
        segs, sh, ra = grids[dim]
        lifts[axis] = lift(sh, ra, effective_adj(rules, dim, segs), elasticity)
    return combine(lifts)


def tau_for(dev: np.ndarray, sig: np.ndarray, k: dict) -> float:
    """How far campaigns really differ from the account for one dimension: spread of (campaign - account) beyond
    noise, clamped to [tau_floor, tau_cap]."""
    dev, sig = np.asarray(dev, dtype=float), np.asarray(sig, dtype=float)
    if len(dev) < 3:
        return float(k["tau_floor"])
    t2 = float(np.mean(dev ** 2) - np.mean(sig ** 2))
    return float(min(max(math.sqrt(max(t2, 0.0)), float(k["tau_floor"])), float(k["tau_cap"])))


def tag(adj: float, uni: float | None, min_effect: float) -> str:
    if uni is None:
        return "here_only"
    if adj * uni < 0:
        return "opposite"
    if abs(adj - uni) < min_effect:
        return "as_universal"
    return "stronger" if abs(adj) > abs(uni) else "weaker"


def universal_for(rules: list[dict], crit: dict | None) -> float | None:
    """The account rule Meta would apply to these people: the first rule in order whose criteria cover them."""
    if not crit:
        return None
    for r in rules:
        if r.get("criteria") and vr.covers(r["criteria"], crit):
            return r["adj"]
    return None


TAGS = {"as_universal": "Same as the account rule", "stronger": "Stronger here", "weaker": "Weaker here",
        "opposite": "Opposite here", "here_only": "This campaign only", "universal": "Account rule"}


# ------------------------------------------------------------------ loading

def window_days(v) -> int | None:
    """The look-back the owner picked: None (all history, recent months counting fully) or 7 to 730 days."""
    if v in (None, "", "all", "0", 0):
        return None
    try:
        return max(7, min(730, int(v)))
    except (TypeError, ValueError):
        return None


def month_weight(month, start: date, end: date) -> float:
    """The share of a month's numbers that fall inside [start, end]: overlap days over the month's days up to `end`
    (Meta's monthly rows are spread evenly over their days; the screen says so)."""
    try:
        m0 = datetime.strptime(str(month)[:7] + "-01", "%Y-%m-%d").date()
    except ValueError:
        return 1.0
    m1 = (m0.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    seen_end = min(m1, end)
    if seen_end < m0:
        return 0.0
    lo, hi = max(m0, start), seen_end
    if hi < lo:
        return 0.0
    return ((hi - lo).days + 1) / ((seen_end - m0).days + 1)


DAILY_PEOPLE = (
    ("age_gender", "raw.meta_campaign_daily_by_age_gender", "lower(CAST(gender AS VARCHAR)) || ' ' || CAST(age AS VARCHAR)"),
    ("device", "raw.meta_campaign_daily_by_device", "lower(CAST(device_platform AS VARCHAR))"),
)


def _daily_people(con, rows: pd.DataFrame, start: date, as_of: date) -> pd.DataFrame:
    """Age, gender and device by campaign by DAY replace the prorated months when the daily file covers the whole
    look-back (Meta keeps the last ~92 days of it; core/connect/meta_breakdowns.py)"""
    from core.memory import warehouse
    num = "CAST(coalesce(try_cast({c} AS DOUBLE), 0) AS DOUBLE)"
    for dim, table, seg in DAILY_PEOPLE:
        if not warehouse.has_table(con, table):
            continue
        lo = con.execute(f"SELECT min(try_cast(date_start AS DATE)) FROM {table}").fetchone()[0]
        if lo is None or pd.Timestamp(lo).date() > start:
            continue
        x = con.execute(f"""SELECT CAST(campaign_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id, {seg} segment,
                {num.format(c='spend')} spend, {num.format(c='impressions')} impressions,
                {num.format(c='purchases')} purchases, {num.format(c='purchase_value')} AS "value"
                FROM {table} WHERE campaign_id IS NOT NULL AND try_cast(date_start AS DATE) BETWEEN ? AND ?""",
                        [str(start), str(as_of)]).df()
        x = x[x.spend > 0]
        if x.empty:
            continue
        base = x.assign(level="campaign", window="daily", month=None, w=1.0)
        if dim == "device":
            base["segment"] = base.segment.map(lambda s: vr.DEVICE_RULE.get(s, str(s).upper()))
            parts, drop = [base.assign(dimension="device")], {"device"}
        else:
            parts = [base.assign(dimension="age_gender"),
                     base.assign(dimension="age", segment=base.segment.str.split(" ", n=1).str[1]),
                     base.assign(dimension="gender", segment=base.segment.str.split(" ", n=1).str[0])]
            drop = {"age_gender", "age", "gender"}
        rows = pd.concat([rows[~rows.dimension.isin(drop)], *parts], ignore_index=True)
    return rows


def _load(root: Path, k: dict, window: int | None = None) -> dict:
    from core.memory import warehouse
    db = root / "warehouse.duckdb"
    if not db.exists():
        return {"status": "NO_DATA", "reason": "No warehouse yet: run the first sync."}
    con = warehouse.connect(db, read_only=True)
    try:
        last = con.execute("SELECT max(date) FROM main.meta_daily_insights WHERE level='account'").fetchone()[0]
        if last is None:
            return {"status": "NO_DATA", "reason": "No Meta days in the warehouse yet."}
        as_of = last if isinstance(last, date) else pd.Timestamp(last).date()
        kl = dict(k)
        if window:
            kl["history_months"] = max(int(k["history_months"]), math.ceil(window / 30) + 1)
        rows, sources, missing = vr.load_rows(root, con, as_of, kl)
        exact = {}
        if window and len(rows):
            start = as_of - timedelta(days=window - 1)
            memo: dict = {}
            ws = []
            for m in rows.month:
                key = None if (m is None or (isinstance(m, float) and math.isnan(m))) else str(m)
                if key not in memo:
                    memo[key] = 1.0 if key in (None, "None", "nan") else month_weight(key, start, as_of)
                ws.append(memo[key])
            rows = rows.assign(w=ws)
            rows = rows[rows.w > 0]
            # placement per campaign per day: exact for any window
            if warehouse.has_table(con, "raw.meta_campaign_daily_by_placement"):
                num = "CAST(coalesce(try_cast({c} AS DOUBLE), 0) AS DOUBLE)"
                x = con.execute(f"""SELECT CAST(campaign_id AS VARCHAR) entity_id, CAST(campaign_id AS VARCHAR) campaign_id,
                        CAST(publisher_platform AS VARCHAR) pp, CAST(platform_position AS VARCHAR) pos,
                        {num.format(c='spend')} spend, {num.format(c='impressions')} impressions,
                        {num.format(c='purchases')} purchases, {num.format(c='purchase_value')} AS "value"
                        FROM raw.meta_campaign_daily_by_placement
                        WHERE campaign_id IS NOT NULL AND try_cast(date_start AS DATE) BETWEEN ? AND ?""",
                                    [str(start), str(as_of)]).df()
                if len(x):
                    x["segment"] = [vr.PLACEMENT_RULE.get((a, b), "AUDIENCE_NETWORK" if a == "audience_network" else f"{a}:{b}")
                                    for a, b in zip(x.pp, x.pos)]
                    x = x.drop(columns=["pp", "pos"]).assign(level="campaign", dimension="placement", window="daily",
                                                              month=None, w=1.0)
                    rows = pd.concat([rows[rows.dimension != "placement"], x[x.spend > 0]], ignore_index=True)
            rows = _daily_people(con, rows, start, as_of)
            for dim in rows.dimension.unique():
                exact[dim] = bool((rows[rows.dimension == dim].window == "daily").all())
        sets, camps = vr._structure(root, con)
        recent = window or 30
        q = f"""SELECT CAST(entity_id AS VARCHAR) id, CAST(sum(spend) AS DOUBLE) spend, CAST(sum(purchases) AS DOUBLE) purchases,
                      CAST(sum(purchase_value) AS DOUBLE) AS "value"
               FROM main.meta_daily_insights WHERE level=? AND date > CAST(? AS DATE) - INTERVAL {int(recent)} DAY GROUP BY 1"""
        c30 = con.execute(q, ["campaign", str(as_of)]).df()
        a30 = con.execute(q, ["adset", str(as_of)]).df()
        acct30 = con.execute(f"""SELECT CAST(sum(spend) AS DOUBLE), CAST(sum(purchases) AS DOUBLE), CAST(sum(purchase_value) AS DOUBLE)
                                FROM main.meta_daily_insights WHERE level='account' AND date > CAST(? AS DATE) - INTERVAL {int(recent)} DAY""",
                             [str(as_of)]).fetchone()
    finally:
        con.close()
    return {"status": "OK", "as_of": as_of, "rows": rows, "sources": sources, "missing": list(missing), "sets": sets,
            "camps": camps, "c30": c30, "a30": a30, "acct30": acct30, "recent_days": recent, "exact": exact}


def _pick_sources(rows: pd.DataFrame) -> pd.DataFrame:
    """One (level, window) per dimension: the one with the most spend."""
    if rows.empty:
        return rows
    tot = rows.groupby(["dimension", "level", "window"]).spend.sum().reset_index()
    best = tot.sort_values("spend", ascending=False).drop_duplicates("dimension")
    keep = set(map(tuple, best[["dimension", "level", "window"]].to_numpy()))
    return rows[[(d, l, w) in keep for d, l, w in zip(rows.dimension, rows.level, rows.window)]]


def _weighted(rows: pd.DataFrame) -> pd.DataFrame:
    r = rows.copy()
    for c in ("spend", "purchases", "value"):
        r[c] = r[c].astype(float) * r.w
    return r


def _region_store(root: Path, rows: pd.DataFrame, as_of: date, k: dict, basis: str, orders) -> pd.DataFrame | None:
    """Location at account level from the store's orders by state (Meta gives no purchases by region): contribution
    for poas, what the customer paid for roas and aov."""
    if orders is None or orders.empty:
        return None
    o = orders.copy()
    if basis != "poas":
        o["contribution"] = o.gross
    loc = vr.store_location(rows, o, as_of, k)
    return loc


# ------------------------------------------------------------------ the account rule set

def _cands(dim: str, segs: list, s: dict, spend, purchases, k: dict, extra: dict | None = None) -> list[dict]:
    out = []
    tot_p, tot_s = float(np.nansum(purchases)), float(np.nansum(spend))
    for i, seg in enumerate(segs):
        crit = vr.criteria_for(dim, seg)
        exp_p = spend[i] * tot_p / tot_s if tot_s else 0.0
        enough = spend[i] >= float(k["min_segment_spend"]) and (purchases[i] >= float(k["min_segment_purchases"]) or
                                                                   exp_p >= float(k["min_segment_purchases"]))
        tr = float(s["true_ratio"][i])
        row = {"dimension": dim, "segment": seg, "label": vr._readable(dim, seg), "criteria": crit,
               "targetable": crit is not None, "spend": round(float(spend[i]), 2),
               "share": round(float(spend[i]) / tot_s, 4) if tot_s else None, "purchases": round(float(purchases[i]), 1),
               "ratio": vr._r(s["ratio"][i], 3), "true_ratio": vr._r(tr, 3), "lo90": vr._r(s["lo90"][i], 3),
               "hi90": vr._r(s["hi90"][i], 3), "z": round(float(s["z"][i]), 3), "confidence": vr.confidence(float(s["z"][i])),
               "adj": vr.adjustment(tr, dim, k), "enough": bool(enough)}
        if extra:
            row.update({kk: (v[i] if isinstance(v, (list, np.ndarray)) else v) for kk, v in extra.items()})
        out.append(row)
    return out


def account_plan(W: pd.DataFrame, region: pd.DataFrame | None, basis: str, k: dict, kap: dict, kap_all,
                 econ_method: str | None, with_checks: bool = True, split_time: bool = True) -> dict:
    """W: weighted segment rows (one source per dimension). Returns {segments: {dim: [...]}, rules, dropped, lift}."""
    segs_out, cands = {}, []
    min_eff, min_conf = float(k["min_effect"]), vr.CONF_RANK.get(str(k["min_confidence"]), 1)
    for dim in vr.DIMENSIONS:
        if dim == "region" and econ_method == "store":
            g = region
        else:
            g = W[W.dimension == dim]
            if len(g):
                g = g.groupby("segment", as_index=False)[["spend", "value", "purchases"]].sum()
        if g is None or len(g) == 0 or float(g.spend.sum()) <= 0:
            continue
        g = g.sort_values("spend", ascending=False).reset_index(drop=True)
        kappa = None
        if dim == "region" and basis == "poas" and econ_method == "meta" and kap and kap_all:
            kappa = np.array([kap.get(vr._norm(x), kap_all) for x in g.segment])
        s = stats(g.spend, g.value, g.purchases, basis, k, kappa, kap_all)
        extra = {}
        if with_checks and not (dim == "region" and econ_method == "store"):
            cells = W[W.dimension == dim].groupby(["campaign_id", "segment"], as_index=False)[["spend", "value", "purchases"]].sum()
            ag = agreement(cells, basis, k)
            extra["agree"] = [ag.get(x, (None, 0))[0] for x in g.segment]
            extra["agree_n"] = [ag.get(x, (None, 0))[1] for x in g.segment]
            # over time: recent months (full weight) against older ones (all-history view only)
            rec = (W[(W.dimension == dim) & (W.w >= 1.0)] if split_time else W.iloc[0:0]).groupby("segment")[["spend", "value", "purchases"]].sum()
            old = (W[(W.dimension == dim) & (W.w < 1.0)] if split_time else W.iloc[0:0]).groupby("segment")[["spend", "value", "purchases"]].sum()
            tr_r, tr_o = {}, {}
            for src, dst in ((rec, tr_r), (old, tr_o)):
                if len(src) and src.spend.sum() > 0:
                    ss = stats(src.spend, src.value, src.purchases, basis, k)
                    dst.update(dict(zip(src.index, ss["true_ratio"])))
            extra["recent"] = [vr._r(tr_r.get(x), 3) for x in g.segment]
            extra["older"] = [vr._r(tr_o.get(x), 3) for x in g.segment]
        rows = _cands(dim, list(g.segment), s, g.spend.to_numpy(float), g.purchases.to_numpy(float), k, extra)
        for r in rows:
            r["verdict"], r["why"] = _verdict(r, k, min_eff, min_conf, dim == "region" and econ_method == "store")
            if r["verdict"] in ("raise", "lower"):
                cands.append(r)
        segs_out[dim] = {"base": s["base"], "rows": rows}
    rules, dropped = vr.order_rules([dict(c) for c in cands], min(int(k["account_max_rules"]), vr.MAX_RULES_META), min_eff)
    for r in rules:
        r["name"] = vr.rule_name(r)
    grids = {dim: ([r["segment"] for r in blk["rows"]], [r["share"] or 0 for r in blk["rows"]],
                   [r["true_ratio"] or 1 for r in blk["rows"]]) for dim, blk in segs_out.items()}
    return {"segments": segs_out, "rules": rules, "dropped": dropped, "lift": grid_lift(grids, rules, float(k["elasticity"])),
            "overlap": vr.overlap_note(rules)}


def _verdict(r: dict, k: dict, min_eff: float, min_conf: int, store_region: bool) -> tuple[str, str]:
    if not r["targetable"]:
        return "skip", "Meta cannot target this group in a value rule."
    if not r["enough"]:
        return "thin", "Too little spend or too few sales to judge."
    if abs(r["adj"]) < min_eff:
        return "leave", "Close to the account average."
    if vr.CONF_RANK[r["confidence"]] < min_conf:
        return "watch", "Looks different, but the evidence is thin."
    ag, n = r.get("agree"), r.get("agree_n") or 0
    if ag is not None and n >= int(k["agree_min_campaigns"]):
        same = ag if r["adj"] > 0 else 1.0 - ag
        if same < float(k["agree_min"]):
            return "depends", f"Strong overall, but only {round(same * 100)}% of campaign spend points the same way: set it per campaign."
    rec, old = r.get("recent"), r.get("older")
    if rec is not None and old is not None and (rec - 1) * (old - 1) < 0 and min(abs(rec - 1), abs(old - 1)) >= min_eff / 2:
        return "depends", "Recent months and older months point opposite ways."
    why = "Holds across the account" + (" (from store orders by state)" if store_region else "")
    if ag is not None and n >= int(k["agree_min_campaigns"]):
        same = ag if r["adj"] > 0 else 1.0 - ag
        why += f": {round(same * 100)}% of spend in {n} campaigns points the same way"
    return ("raise" if r["adj"] > 0 else "lower"), why + "."


# ------------------------------------------------------------------ campaign rules (live and new campaigns)

def _campaign_post(cells: pd.DataFrame, acct: dict, basis: str, k: dict, taus: dict) -> dict:
    """dim -> DataFrame of the segments in `cells` (one or several campaigns pooled) with the hierarchical estimate:
    their own reading pulled toward the account's value for the same segment, as hard as campaigns really differ."""
    out = {}
    for dim, g in cells.groupby("dimension"):
        g = g.groupby("segment", as_index=False)[["spend", "value", "purchases"]].sum()
        if g.spend.sum() <= 0 or dim not in acct:
            continue
        s = stats(g.spend, g.value, g.purchases, basis, k)
        mu = np.array([math.log(max(acct[dim].get(x, 1.0) or 1.0, 1e-3)) for x in g.segment])
        tau = taus.get(dim, float(k["tau_floor"]))
        x, sg = s["log_obs"], s["sigma"]
        own = np.isfinite(x) & np.isfinite(sg) & (sg > 0)   # no sales at all here: the account's value stands
        sg_ = np.where(own, sg, 1.0)
        prec = 1 / tau ** 2 + np.where(own, 1 / sg_ ** 2, 0.0)
        post = (mu / tau ** 2 + np.where(own, np.nan_to_num(x) / sg_ ** 2, 0.0)) / prec
        psd = np.sqrt(1 / prec)
        g["true_ratio"] = np.exp(post)
        g["lo90"], g["hi90"] = np.exp(post - 1.645 * psd), np.exp(post + 1.645 * psd)
        g["z"] = post / psd
        g["ratio"] = s["ratio"]
        g["share"] = g.spend / g.spend.sum()
        out[dim] = g
    return out


def taus_for(W: pd.DataFrame, acct_ratio: dict, basis: str, k: dict) -> dict:
    taus = {}
    for dim, g in W.groupby("dimension"):
        if dim not in acct_ratio:
            continue
        devs, sigs = [], []
        for _cid, cg in g.groupby("campaign_id"):
            cg = cg.groupby("segment", as_index=False)[["spend", "value", "purchases"]].sum()
            if cg.purchases.sum() < float(k["campaign_min_purchases"]):
                continue
            s = stats(cg.spend, cg.value, cg.purchases, basis, k)
            for seg, lo, sg, p in zip(cg.segment, s["log_obs"], s["sigma"], cg.purchases):
                if p >= 5 and seg in acct_ratio[dim]:
                    devs.append(lo - math.log(max(acct_ratio[dim][seg] or 1.0, 1e-3)))
                    sigs.append(sg)
        taus[dim] = tau_for(np.array(devs), np.array(sigs), k)
    return taus


def rules_for(cells: pd.DataFrame, P: dict) -> dict:
    """Rules for one campaign (or a pool of campaigns): {rules, dropped, segments, lift, overlap}."""
    k, basis, acc = P["k"], P["basis"], P["account"]
    min_eff, min_conf = float(k["min_effect"]), vr.CONF_RANK.get(str(k["min_confidence"]), 1)
    post = _campaign_post(cells, P["acct_ratio"], basis, k, P["taus"])
    cands, segs = [], {}
    for dim, g in post.items():
        rows = []
        for r in g.to_dict("records"):
            crit = vr.criteria_for(dim, r["segment"])
            adj = vr.adjustment(float(r["true_ratio"]), dim, k)
            z = float(r["z"])
            row = {"dimension": dim, "segment": r["segment"], "label": vr._readable(dim, r["segment"]), "criteria": crit,
                   "spend": round(float(r["spend"]), 2), "share": round(float(r["share"]), 4),
                   "purchases": round(float(r["purchases"]), 1), "ratio": vr._r(r["ratio"], 3),
                   "true_ratio": vr._r(r["true_ratio"], 3), "lo90": vr._r(r["lo90"], 3), "hi90": vr._r(r["hi90"], 3),
                   "z": round(z, 3), "confidence": vr.confidence(z), "adj": adj, "universal": universal_for(acc["rules"], crit)}
            row["tag"] = tag(adj, row["universal"], min_eff)
            rows.append(row)
            if (crit and abs(adj) >= min_eff and vr.CONF_RANK[row["confidence"]] >= min_conf
                    and row["share"] >= float(k["live_min_share"])):
                cands.append(dict(row))
        segs[dim] = sorted(rows, key=lambda x: -x["spend"])[:12]
    # location from store orders sits at account level only: the account rule carries over as it is
    if P["econ_method"] == "store":
        for r in acc["rules"]:
            if r["dimension"] == "region":
                cands.append({**{kk: r[kk] for kk in ("dimension", "segment", "label", "criteria", "adj", "z", "spend",
                                                       "confidence")}, "universal": r["adj"], "tag": "universal"})
    rules, dropped = vr.order_rules(cands, min(int(k["max_rules"]) + 2, vr.MAX_RULES_META), min_eff)
    for r in rules:
        r["name"] = vr.rule_name(r)
    grids = {dim: (list(g.segment), g.share.to_numpy(), g.true_ratio.to_numpy()) for dim, g in post.items()}
    return {"rules": rules, "dropped": dropped[:6], "segments": segs, "lift": grid_lift(grids, rules, float(k["elasticity"])),
            "overlap": vr.overlap_note(rules)}


def _campaign_sheet(rules: list, name: str, cid: str | None, acct_id: str | None) -> dict:
    sh = vr.sheet({"adset_id": cid or "new", "adset_name": name, "rules": rules}, acct_id)
    sh["links"]["ad_set"] = None
    if acct_id and cid:
        sh["links"]["campaign"] = f"https://adsmanager.facebook.com/adsmanager/manage/adsets?act={acct_id}&selected_campaign_ids={cid}"
    sh["steps"][-1] = ("Back here, paste the rule set's ID and press Attach: it goes on every ad set of the campaign that "
                       "can take it (one rule set per ad set), through your approval.")
    return sh


def live_campaigns(P: dict) -> list[dict]:
    D, W, k, basis, be = P["D"], P["W"], P["k"], P["basis"], P["be"]
    camps, sets, c30, a30 = D["camps"], D["sets"], D["c30"], D["a30"]
    if camps is None or camps.empty:
        return []
    s30 = {str(r.id): r for r in c30.itertuples()}
    ad30 = {str(r.id): r for r in a30.itertuples()}
    live = camps[camps.effective_status.astype(str).str.upper().eq("ACTIVE")]
    out = []
    for c in live.to_dict("records"):
        cid = str(c["campaign_id"])
        r30 = s30.get(cid)
        sp30 = float(r30.spend or 0) if r30 is not None else 0.0
        v30 = float(r30.value or 0) if r30 is not None else 0.0
        pu30 = float(r30.purchases or 0) if r30 is not None else 0.0
        cs = sets[sets.campaign_id == cid] if len(sets) else pd.DataFrame()
        adsets = []
        for a in cs.to_dict("records"):
            ar = ad30.get(str(a["adset_id"]))
            el = vr.eligibility(a, c, float(ar.spend or 0) if ar is not None else 0.0,
                                float(ar.purchases or 0) if ar is not None else 0.0, k)
            if str(a.get("effective_status") or "").upper() == "ACTIVE" or (ar is not None and (ar.spend or 0) > 0):
                adsets.append({"adset_id": str(a["adset_id"]), "adset_name": a.get("adset_name"), "eligible": el["eligible"],
                               "reasons": el["reasons"], "spend": round(float(ar.spend or 0), 2) if ar is not None else 0.0})
        item = {"campaign_id": cid, "campaign_name": c.get("campaign_name"), "status": c.get("effective_status"),
                "bid_strategy": c.get("bid_strategy"), "goal": c.get("adset_optimization_goals"),
                "spend": round(sp30, 2), "purchases": pu30, "roas": round(v30 / sp30, 2) if sp30 else None,
                "adsets": adsets, "eligible": any(a["eligible"] for a in adsets), "fit": _fit(c, basis)}
        bid = vr.bid_api(c.get("bid_strategy"))
        if bid == "LOWEST_COST_WITH_MIN_ROAS":
            item["blocked"] = ("This campaign uses a ROAS goal: Meta does not allow value rules with it. The rules below "
                               "show what the data says, for when it moves to Highest volume or value.")
        elif bid == "LOWEST_COST_WITH_BID_CAP":
            item["blocked"] = "This campaign uses a bid cap: Meta does not allow value rules with it."
        item.update(rules_for(W[W.campaign_id.astype(str) == cid], P))
        if item["lift"] and be and sp30 and basis in ("poas", "roas"):
            item["lift"]["profit_low"] = round(v30 / be * item["lift"]["low"], 0)
            item["lift"]["profit_high"] = round(v30 / be * item["lift"]["high"], 0)
        if item["rules"]:
            item["sheet"] = _campaign_sheet(item["rules"], c.get("campaign_name") or cid, cid, P["acct_id"])
        out.append(item)
    out.sort(key=lambda x: (not x["eligible"], -x["spend"]))
    return out


def _fit(c: dict, basis: str) -> str | None:
    goals = str(c.get("adset_optimization_goals") or "").upper()
    if "VALUE" in goals and basis == "aov":
        return (f"This campaign bids for the highest value, so Meta already sees each order's value. Profit per {_cur.unit_word()} "
                "(POAS) carries what Meta cannot see: margin, RTO and returns.")
    if "OFFSITE_CONVERSIONS" in goals and basis == "roas":
        return ("This campaign bids for the most sales, so Meta treats every sale the same. Revenue per order or POAS "
                "tells it which sales are worth more.")
    return None


# ------------------------------------------------------------------ a new campaign

_STOP = {"the", "and", "for", "with", "new", "ads", "ad", "campaign", "copy", "of", "to", "a", "in", "on", "only"}


def name_tokens(name: str) -> set:
    import re
    return {t for t in re.split(r"[^a-z0-9]+", str(name or "").lower()) if len(t) > 1 and not t.isdigit() and t not in _STOP}


def similar(P: dict, name: str, n: int = 5) -> list[dict]:
    """Past and live campaigns most like a new one, by the words in their names (funnel stage, product, audience,
    format), among those with enough sales in this window to learn from."""
    W, D, k = P["W"], P["D"], P["k"]
    camps = D["camps"]
    names = {str(r["campaign_id"]): r.get("campaign_name") for r in camps.to_dict("records")} if len(camps) else {}
    tot = W[W.dimension == P["main_dim"]].groupby(W.campaign_id.astype(str))[["spend", "purchases", "value"]].sum()
    tot = tot[tot.purchases >= float(k["campaign_min_purchases"])]
    want = name_tokens(name)
    rows = []
    for cid, t in tot.iterrows():
        have = name_tokens(names.get(cid))
        score = len(want & have) / len(want | have) if (want and have) else 0.0
        rows.append({"campaign_id": cid, "campaign_name": names.get(cid) or cid, "score": round(score, 3),
                     "shared": sorted(want & have), "spend": round(float(t.spend), 2), "purchases": round(float(t.purchases), 1)})
    rows.sort(key=lambda x: (-x["score"], -x["spend"]))
    return rows[:n] if (rows and rows[0]["score"] > 0) else sorted(rows, key=lambda x: -x["spend"])[:n]


def new_campaign(P: dict, name: str = "", source: str = "similar", campaign_ids: list | None = None, n: int = 5) -> dict:
    """Rules for a campaign that has no data yet: from similar campaigns, the whole account, or campaigns the owner
    picks. Their pooled readings are pulled toward the account, like a live campaign's."""
    W = P["W"]
    out = {"name": name or "New campaign", "source": source}
    if source == "account":
        rules = [dict(r) for r in P["account"]["rules"]]
        out.update(rules=rules, picked=[], lift=P["account"]["lift"], overlap=P["account"]["overlap"],
                   say="The account rule set, as it is: the safest start for a campaign unlike any before it.")
    else:
        if source == "picked":
            ids = [str(x) for x in (campaign_ids or []) if str(x).strip()]
            if not ids:
                raise ValueError("Pick at least one campaign to learn from.")
            names = {str(r["campaign_id"]): r.get("campaign_name") for r in P["D"]["camps"].to_dict("records")}
            picked = [{"campaign_id": i, "campaign_name": names.get(i) or i} for i in ids]
        else:
            picked = similar(P, name, n)
            if not picked:
                raise ValueError("No campaign in this window has enough sales to learn from. Widen the window.")
        ids = {p["campaign_id"] for p in picked}
        cells = W[W.campaign_id.astype(str).isin(ids)]
        if cells.empty:
            raise ValueError("Those campaigns have no breakdown rows in this window. Widen the window or pick others.")
        r = rules_for(cells, P)
        out.update(picked=picked, **{kk: r[kk] for kk in ("rules", "dropped", "segments", "lift", "overlap")},
                   say=("Learned from " + ("the campaigns you picked" if source == "picked" else
                                           "the campaigns whose names share the most words with this one") +
                        ", pulled toward the account's numbers where they are thin."))
    if out.get("rules"):
        out["sheet"] = _campaign_sheet(out["rules"], out["name"], None, P["acct_id"])
        out["sheet"]["steps"][-1] = ("When the campaign is made, paste the rule set's ID on the Launch screen (Value "
                                     "rules: attach by ID), or attach it here on the Live campaigns tab once it runs.")
    return out


# ------------------------------------------------------------------ past campaigns

def past_campaigns(D: dict, W: pd.DataFrame, basis: str, k: dict, live_ids: set, split_time: bool = True) -> dict:
    """Leave-one-campaign-out: the account rule set rebuilt without each past campaign (the same checks as the real
    one: enough sales, across campaigns, over time), then tried on its own numbers."""
    camps = D["camps"]
    names = {str(r["campaign_id"]): r.get("campaign_name") for r in camps.to_dict("records")} if len(camps) else {}
    ends = {}
    if len(camps):
        for r in camps.to_dict("records"):
            when = next((v for v in (r.get("stop_time"), r.get("updated_time")) if v is not None and pd.notna(v) and str(v).strip()), None)
            day = str(when)[:10] if when is not None else ""
            ends[str(r["campaign_id"])] = day if len(day) == 10 and day[4] == "-" else None
    W = W[W.dimension != "region"]   # location from store orders has no per-campaign split
    if W.empty:
        return {"campaigns": [], "summary": None}
    W = W.assign(campaign_id=W.campaign_id.astype(str))
    first = W[W.dimension == W.groupby("dimension").spend.sum().idxmax()]
    tot = first.groupby("campaign_id")[["spend", "purchases", "value"]].sum()
    pool = tot[(~tot.index.isin(live_ids)) & (tot.purchases >= float(k["past_min_purchases"]))]
    pool = pool.sort_values("spend", ascending=False).head(int(k["past_max"]))
    cell = W.groupby(["dimension", "campaign_id", "segment"], as_index=False)[["spend", "value", "purchases"]].sum()
    min_eff, min_conf = float(k["min_effect"]), vr.CONF_RANK.get(str(k["min_confidence"]), 1)
    res, hits, tries = [], 0, 0
    for cid, ct in pool.iterrows():
        mine = cell[cell.campaign_id == cid]
        rules = account_plan(W[W.campaign_id != cid], None, basis, k, {}, None, None, split_time=split_time)["rules"]
        hind, checks, grids = [], [], {}
        for dim, g in mine.groupby("dimension"):
            g = g[g.spend > 0].reset_index(drop=True)
            if g.empty:
                continue
            s = stats(g.spend, g.value, g.purchases, basis, k)
            share = (g.spend / g.spend.sum()).to_numpy()
            grids[dim] = (list(g.segment), share, s["true_ratio"])
            own = [r for r in _cands(dim, list(g.segment), s, g.spend.to_numpy(float), g.purchases.to_numpy(float),
                                     {**k, "min_segment_spend": float(k["min_segment_spend"]) / 2})
                   if r["targetable"] and r["enough"] and abs(r["adj"]) >= min_eff and vr.CONF_RANK[r["confidence"]] >= min_conf]
            hind += own
        # each group on the finest grid of each axis, judged on the one rule Meta would give it
        for dims in AXES.values():
            dim = next((d for d in dims if d in grids), None)
            if dim is None:
                continue
            g = mine[mine.dimension == dim].groupby("segment", as_index=False)[["spend", "value", "purchases"]].sum()
            g = g[g.spend > 0].reset_index(drop=True)
            raw = stats(g.spend, g.value, g.purchases, basis, k)["ratio"]
            for seg, a, rr, pu in zip(g.segment, effective_adj(rules, dim, g.segment), raw, g.purchases):
                if a != 0 and pu >= float(k["cell_min_purchases"]) and np.isfinite(rr):
                    tries += 1
                    good = (rr > 1) == (a > 0)
                    hits += int(good)
                    checks.append({"label": vr._readable(dim, seg), "adj": a, "ratio": vr._r(rr, 3), "right": bool(good)})
        lifts_c = grid_lift(grids, rules, float(k["elasticity"]))
        hrules, _ = vr.order_rules(hind, min(int(k["max_rules"]), vr.MAX_RULES_META), min_eff)
        for r in hrules:
            r["name"] = vr.rule_name(r)
        hlift = grid_lift(grids, hrules, float(k["elasticity"]))
        base = float(ct.value) / float(ct.purchases if basis == "aov" else ct.spend) if (ct.purchases if basis == "aov" else ct.spend) else None
        res.append({"campaign_id": cid, "campaign_name": names.get(cid) or cid, "ended": ends.get(cid),
                    "spend": round(float(ct.spend), 2), "purchases": round(float(ct.purchases), 1),
                    "metric": vr._r(base / D["be"] if (basis == "poas" and base and D.get("be")) else base, 3),
                    "account_rules": [vr.rule_name(r) for r in rules], "account_lift": lifts_c,
                    "checks": checks[:10], "hindsight": [{kk: r[kk] for kk in ("name", "label", "adj", "confidence", "spend", "purchases",
                                                                              "true_ratio", "dimension")} for r in hrules],
                    "hindsight_lift": hlift})
    lows = [r["account_lift"]["low"] for r in res if r["account_lift"]]
    summ = None
    if res:
        summ = {"tested": len(res), "with_rules": len(lows), "helped": sum(1 for x in lows if x > 0),
                "median_lift": round(float(np.median(lows)), 4) if lows else None,
                "hit_rate": round(hits / tries, 3) if tries else None, "checks": tries,
                "how": ("Each past campaign is left out, the account rules are rebuilt from every other campaign, then "
                        "tried on the left-out campaign's own numbers. 'Pointed right' counts a rule as right when that "
                        "group really did better (or worse) than the campaign's average there.")}
    return {"campaigns": res, "summary": summ}


# ------------------------------------------------------------------ the whole plan

def prepare(root: str | Path, basis: str | None = None, window=None, today: date | None = None) -> dict:
    """Everything the account, live, past and new-campaign views share. status != OK: nothing to plan yet."""
    root = Path(root).resolve()
    k = knobs(root)
    be = vr._breakeven(root)
    basis = basis if basis in BASES else ("poas" if be else "roas")
    window = window_days(window)
    P = {"root": root, "k": k, "be": be, "basis": basis, "window": window, "status": "OK"}
    D = _load(root, k, window)
    if D["status"] != "OK":
        return {**P, "status": D["status"], "reason": D["reason"]}
    D["be"] = be
    as_of = today or D["as_of"]
    rows = D["rows"]
    P.update(D=D, as_of=as_of)
    if rows.empty:
        return {**P, "status": "DEGRADED", "reason": "No breakdowns in this window yet (age and gender, placement, "
                "device or region). Pull them first, or widen the window."}
    picked = _pick_sources(rows)
    orders, osrc = vr.order_outcomes(root)
    if window and orders is not None and len(orders):
        start = pd.Timestamp(as_of - timedelta(days=window - 1))
        orders = orders[(orders.date >= start) & (orders.date <= pd.Timestamp(as_of))]
    econ, esrc = vr.state_economics(root, orders, osrc) if orders is not None and len(orders) else (None, osrc)
    kap = vr.kappa_shrunk(econ, float(k["state_prior_orders"])) if econ is not None else {}
    kap_all = econ.attrs.get("kappa_all") if econ is not None else None
    reg = picked[picked.dimension == "region"]
    econ_method, region = None, None
    if len(reg) and reg.purchases.sum() > 0:
        econ_method = "meta"
    elif len(reg) and orders is not None and len(orders):
        kr = {**k, "recent_days": (window or int(k["recent_days"])) + 31} if window else k
        region = _region_store(root, picked, as_of, kr, basis, orders)
        econ_method = "store" if region is not None and len(region) else None
    W = _weighted(picked)
    if econ_method == "store":
        W = W[W.dimension != "region"]
    P.update(W=W, region=region, econ_method=econ_method, esrc=esrc, kap=kap, kap_all=kap_all,
             main_dim=W.groupby("dimension").spend.sum().idxmax() if len(W) else None, acct_id=vr._account(root))
    acc = account_plan(W, region, basis, k, kap, kap_all, econ_method, split_time=not window)
    P["account"] = acc
    P["acct_ratio"] = {dim: {r["segment"]: r["true_ratio"] for r in blk["rows"]} for dim, blk in acc["segments"].items()}
    P["taus"] = taus_for(W, P["acct_ratio"], basis, k)
    return P


def plan(root: str | Path, basis: str | None = None, window=None, today: date | None = None, P: dict | None = None) -> dict:
    P = P or prepare(root, basis, window, today)
    k, be, basis = P["k"], P["be"], P["basis"]
    out = {"brand": Path(P["root"]).name, "generated": datetime.now().isoformat(timespec="seconds"), "basis": basis,
           "bases": {b: {kk: _cur.words(v[kk]) for kk in ("label", "short", "say")} for b, v in BASES.items()},
           "breakeven_roas": be, "warning": vr.WARNING, "limits": {
               "rules_per_set": vr.MAX_RULES_META, "sets_per_account": 6, "sets_per_adset": 1, "criteria_per_rule": 2,
               "audience": [-0.9, 10.0], "placement": [-0.5, 3.0], "band": [k["band_low"], k["band_high"]],
               "say": ("Up to 10 rules a set, the first matching rule wins; up to 6 rule sets an account and one per "
                       "ad set; up to 2 criteria a rule in Ads Manager. Not with a ROAS goal or a bid cap.")}}
    if basis == "poas" and not be:
        out["basis_note"] = "No break-even ROAS for this brand yet, so profit uses one margin for every group except location."
    if P["status"] != "OK":
        return {**out, "status": P["status"], "reason": P.get("reason")}
    D, w = P["D"], P["window"]
    as_of = P["as_of"]
    start = as_of - timedelta(days=(w or 0) - 1) if w else None
    inexact = sorted(d for d, ex in (D.get("exact") or {}).items() if not ex)
    out["window"] = {"days": w, "from": str(start) if start else None, "to": str(as_of), "recent_days": D["recent_days"],
                     "inexact": inexact,
                     "say": (f"The last {w} days, {start:%d %b} to {as_of:%d %b %Y}." if w else
                             f"All history up to {as_of:%d %b %Y}: the last {int(k['recent_days'])} days count fully, older "
                             f"months (up to {int(k['history_months'])}) count {float(k['history_weight']):.0%}.")
                            + (" Placement is exact to the day. " + ", ".join(
                                {"age_gender": "age and gender", "age": "age", "gender": "gender", "device": "device",
                                 "region": "location"}.get(x, x) for x in inexact if x not in ("age", "gender"))
                               + " come from Meta's monthly rows, counted by their share of days in the window."
                               if (w and inexact) else "")}
    out.update(status="OK", as_of=str(as_of), sources=D["sources"], missing=D["missing"])
    if P["econ_method"] is None and P["D"]["rows"].dimension.eq("region").any():
        out["missing"].append("location: Meta gives spend by state but no sales by state, and there are no store "
                              "orders by state in this window")
    out["location_method"] = {"meta": "Meta's sales by region" + (", times what each state's orders keep" if basis == "poas" else ""),
                              "store": ("Meta reports spend by state but no sales by state, so location uses the store's "
                                        f"orders by state ({P['esrc']}) per {_cur.unit_word()} Meta spent there. Store orders include "
                                        "every channel, so location rules are account-wide only."),
                              None: None}[P["econ_method"]]
    acc = P["account"]
    a30 = D["acct30"] or (0, 0, 0)
    sp30, v30 = float(a30[0] or 0), float(a30[2] or 0)
    if acc["lift"] and be and sp30 and basis in ("poas", "roas"):
        acc["lift"]["profit_low"] = round(v30 / be * acc["lift"]["low"], 0)
        acc["lift"]["profit_high"] = round(v30 / be * acc["lift"]["high"], 0)
    acc["spend"], acc["value"], acc["days"] = round(sp30, 2), round(v30, 2), D["recent_days"]
    if acc["rules"]:
        sh = vr.sheet({"adset_id": "account", "adset_name": f"Account {BASES[basis]['short']}", "rules": acc["rules"]}, P["acct_id"])
        sh["links"]["ad_set"] = None
        sh["steps"][-1] = ("Back here, paste the rule set's ID on a campaign (Live campaigns tab) to attach it to that "
                           "campaign's ad sets, or attach it per ad set. One rule set per ad set.")
        acc["sheet"] = sh
    out["account"] = acc
    out["live"] = live_campaigns(P)
    out["past"] = past_campaigns(D, P["W"], basis, k, {x["campaign_id"] for x in out["live"]}, split_time=not P["window"])
    out["campaigns"] = _campaign_list(P)
    out["counts"] = {"universal_rules": len(acc["rules"]), "live": len(out["live"]),
                     "live_eligible": sum(x["eligible"] for x in out["live"]),
                     "live_with_rules": sum(bool(x["rules"]) for x in out["live"]),
                     "past_tested": len(out["past"]["campaigns"])}
    out["how"] = __doc__.split("How the numbers are made (code only, never a model):")[1].split("Usage:")[0].strip()
    return out


def _campaign_list(P: dict) -> list[dict]:
    """Campaigns with sales in this window, for the new-campaign picker."""
    W, D = P["W"], P["D"]
    if not len(W) or not P.get("main_dim"):
        return []
    names = {str(r["campaign_id"]): r.get("campaign_name") for r in D["camps"].to_dict("records")} if len(D["camps"]) else {}
    t = W[W.dimension == P["main_dim"]].groupby(W.campaign_id.astype(str))[["spend", "purchases"]].sum()
    t = t[t.purchases >= 1].sort_values("spend", ascending=False).head(60)
    return [{"campaign_id": cid, "campaign_name": names.get(cid) or cid, "spend": round(float(r.spend), 2),
             "purchases": round(float(r.purchases), 1)} for cid, r in t.iterrows()]


def _sig(root: Path) -> tuple:
    out = []
    for p in (root / "warehouse.duckdb", root / "outputs" / "founder" / "report.json", root / "tuning.yaml",
              root / "outputs" / "console" / "live_status.json"):
        try:
            st = p.stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((0, 0))
    return tuple(out)


def _prepared(root: Path, basis: str | None, window) -> dict:
    basis = _basis(root, basis)
    key = ("P", str(root), basis, window_days(window))
    sig = _sig(root)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    P = prepare(root, basis, window)
    with _LOCK:
        _CACHE[key] = (sig, P)
        while len(_CACHE) > 16:
            _CACHE.pop(next(iter(_CACHE)))
    return P


_REFRESHING: set = set()


def _basis(root: Path, basis: str | None) -> str:
    """The goal a request really means, so 'no goal given' and the default goal share one cache entry."""
    return basis if basis in BASES else ("poas" if vr._breakeven(root) else "roas")


def _compute(root: Path, basis: str, window, key: tuple, sig: tuple) -> dict:
    res = clean(json.loads(json.dumps(plan(root, P=_prepared(root, basis, window)), default=_json)))
    with _LOCK:
        _CACHE[key] = (sig, res)
        _REFRESHING.discard(key)
        while len(_CACHE) > 16:
            _CACHE.pop(next(iter(_CACHE)))
    return res


def cached(root: str | Path, basis: str | None = None, window=None, wait: bool = False) -> dict:
    """plan(), kept in memory. When the warehouse, the founder report or the tuning file changes, the last answer is
    served at once and a fresh one is worked out in the background (rules built on months of data barely move in a
    few minutes, and a 4-second wait on every sync is worse). wait=True always returns a fresh answer."""
    root = Path(root).resolve()
    basis = _basis(root, basis)
    key = ("plan", str(root), basis, window_days(window))
    sig = _sig(root)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
        stale = hit and not wait
        if stale and key not in _REFRESHING:
            _REFRESHING.add(key)
            threading.Thread(target=_safe_compute, args=(root, basis, window, key, sig), daemon=True).start()
    if stale:
        return hit[1]
    return _compute(root, basis, window, key, sig)


def _safe_compute(*a) -> None:
    try:
        _compute(*a)
    except Exception:
        # A failed background refresh keeps the last answer; the next visit retries.
        with _LOCK:
            _REFRESHING.discard(a[3])


def new_campaign_cached(root: str | Path, basis: str | None = None, window=None, **kw) -> dict:
    root = Path(root).resolve()
    P = _prepared(root, basis, window)
    if P["status"] != "OK":
        raise ValueError(P.get("reason") or "No data to plan from yet.")
    return clean(json.loads(json.dumps(new_campaign(P, **kw), default=_json)))


def clean(o):
    """JSON the browser can parse: NaN and infinity become null (Python writes them, JSON.parse refuses them)."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    return o


def _json(v):
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        f = float(v)
        return None if math.isnan(f) else f
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (date, datetime, pd.Timestamp)):
        return str(v)
    if isinstance(v, np.ndarray):
        return v.tolist()
    return str(v)


if __name__ == "__main__":
    import sys
    import time
    sys.stdout.reconfigure(encoding="utf-8")
    t = time.time()
    r = cached(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None, sys.argv[3] if len(sys.argv) > 3 else None)
    print(json.dumps({"seconds": round(time.time() - t, 2), "status": r.get("status"), "basis": r.get("basis"),
                      "counts": r.get("counts"), "account_rules": [x["name"] for x in (r.get("account") or {}).get("rules", [])],
                      "lift": (r.get("account") or {}).get("lift"), "past": (r.get("past") or {}).get("summary")}, indent=1))
