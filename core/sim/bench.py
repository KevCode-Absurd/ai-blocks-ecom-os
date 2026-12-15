"""The regression bench: what explains ROAS, gross profit, revenue, orders or cost per sale on this brand, one click,
no model tokens. Deterministic numpy (core/engine/drivers.py): weighted least squares, cluster-resampled 90% ranges,
a false-discovery bar, R², adjusted R², R² on held-out weeks / campaigns / ads, and each driver's Shapley share of R².

    rows = bench.rows(con, "campaign_week", be)                       # one row per campaign per week (spend >= floor)
    r = bench.run(root, outcome="roas", drivers=["cpm", "ctr", "hook_rate", "frequency"], level="campaign_week")
    bench.presets()                                                    # the pre-made questions
    bench.track(root, r, ["hook_rate"], by="owner")                    # the agent watches these every day
    bench.rule_from(root, r, "hook_rate", by="owner", text="...")     # becomes an owner rule the agent follows

Reading it
  share of R²   how much of what the model explains each driver accounts for (adds to 100%).
  R² / adjusted the share of the outcome's ups and downs the drivers explain; adjusted pays for each extra driver;
                held-out is the honest one: fitted without some weeks (or campaigns, ads), scored on them.
  effect        log outcomes (ROAS, revenue, orders, cost per sale): "x times" per doubling / typical step / yes.
                gross profit (can be negative): rupees per step.
  firm          survives the false-discovery bar across every effect in the model.
  video         hook rate = 3-second plays / impressions; hold rate = ThruPlays / 3-second plays; watched 25% =
                25% plays / impressions; kept to 50% / 75% / the end = 50% / 75% / 100% plays / 25% plays. Meta gives
                3-second plays for campaigns and ad sets, not single ads, so single ads use 'watched 25%' as the hook.
  rankings      Meta's quality, engagement-rate and conversion-rate rankings exist only for recent days, so the agent
                saves them each day (meta/ad_rankings.csv); they join ad weeks once that history exists.
  identity      ROAS is CPM, click rate, conversion and order value multiplied together. A model with those parts
                explains ROAS by arithmetic (R² near 1); the shares then say which step moves ROAS most, not what
                causes it.
These are patterns in the brand's past, not proof of cause. The strongest firm drivers are candidates for a test
(experiment manager) before they become rules.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from core.engine import currency as _cur
from core.engine.drivers import Driver, analyse

LEVELS = {
    "campaign_week": {"label": "Campaign weeks", "cluster": "entity_id", "min_spend": 2000,
                      "why": "One row per campaign per week; ranges resample whole campaigns."},
    "ad_week": {"label": "Ad weeks", "cluster": "entity_id", "min_spend": 1000,
                "why": "One row per ad per week; ranges resample whole ads. Creative signals live here."},
    "account_day": {"label": "Account days", "cluster": "week", "min_spend": 500,
                    "why": "One row per day for the whole account, with store gross profit; ranges resample weeks."},
    "adset_month": {"label": "Ad set months", "cluster": "entity_id", "min_spend": 5000,
                    "why": "One row per ad set per month: the full video curve with 3-second plays (hook rate), "
                           "outbound clicks; ranges resample whole ad sets."},
    "ad_month": {"label": "Ad months", "cluster": "entity_id", "min_spend": 3000,
                 "why": "One row per ad per month: how far people watched (25%, 50%, 75%, the end) and the funnel; "
                        "no 3-second plays from Meta at this level. Ranges resample whole ads."},
}
MONTHLY = {"adset_month": ("meta_adset_monthly", "adset_id", "adset_name"), "ad_month": ("meta_ad_monthly", "ad_id", "ad_name")}
WEEKLY = ["campaign_week", "ad_week"]
VIDEO_LEVELS = ["campaign_week", "ad_week", "adset_month"]          # where 3-second plays exist
CURVE_LEVELS = ["adset_month", "ad_month"]                         # where 25/50/75/100% plays exist
VIDEO = {"hook_rate", "hold_rate", "thruplay_rate", "view25_rate", "keep50", "keep75", "finish_rate", "avg_watch_s"}
RANK_SCORE = {"ABOVE_AVERAGE": 2, "AVERAGE": 1, "BELOW_AVERAGE_35": 0, "BELOW_AVERAGE_20": -1, "BELOW_AVERAGE_10": -2}
RANKS = {"quality_rank": "quality_ranking", "engagement_rank": "engagement_rate_ranking",
         "conversion_rank": "conversion_rate_ranking"}
OUTCOMES = {
    "roas": {"label": "ROAS", "scale": "log", "why": "Meta revenue / spend."},
    "gross_profit": {"label": "Gross profit", "scale": "linear",
                     "why": "Revenue / break-even ROAS - spend, in rupees (store gross profit on account days)."},
    "gp_per_rupee": {"label": "Profit per ₹1 of ads", "scale": "linear", "why": "Gross profit / spend."},
    "revenue": {"label": "Revenue", "scale": "log", "why": "Meta revenue. Add spend as a driver to read 'for the same spend'."},
    "orders": {"label": "Orders", "scale": "log", "why": "Meta purchases."},
    "cpa": {"label": "Cost per sale", "scale": "log", "why": "Spend / purchases. Lower is better."},
    "ctr": {"label": "Click rate", "scale": "log", "why": "Link clicks / impressions: what in the ad earns the click."},
}
# id: (label, kind, group, levels or None for all, why). Groups: lever (the buyer moves it), funnel (a step between
# the ad and the sale), creative, context (calendar, age, role).
CATALOG = {
    "spend": ("Spend", "log", "lever", None, "Ad spend in the row."),
    "frequency": ("Frequency", "log", "lever", None, "Times each person saw the ads (impression-weighted daily average)."),
    "cpm": ("CPM", "log", "funnel", None, "Cost per 1,000 impressions."),
    "ctr": ("Click rate", "log", "funnel", None, "Link clicks / impressions."),
    "cpc": ("Cost per click", "log", "funnel", None, "Spend / link clicks."),
    "outbound_ctr": ("Outbound click rate", "log", "funnel", CURVE_LEVELS, "Clicks that left Meta for the site / impressions."),
    "lpv_rate": ("Click-to-page rate", "log", "funnel", None, "Landing page views / link clicks: clicks that saw the page load."),
    "atc_rate": ("Add-to-cart rate", "log", "funnel", None, "Adds to cart / landing page views (clicks if none)."),
    "checkout_rate": ("Checkout rate", "log", "funnel", None, "Checkouts started / adds to cart."),
    "purchase_rate": ("Checkout-to-sale", "log", "funnel", None, "Purchases / checkouts started."),
    "click_to_purchase": ("Click-to-sale", "log", "funnel", None, "Purchases / link clicks."),
    "aov": ("Order value", "log", "funnel", None, "Meta revenue / purchases."),
    "hook_rate": ("Hook rate", "num", "creative", VIDEO_LEVELS, "3-second video plays / impressions."),
    "hold_rate": ("Hold rate", "num", "creative", VIDEO_LEVELS, "ThruPlays / 3-second plays."),
    "thruplay_rate": ("ThruPlay rate", "num", "creative", VIDEO_LEVELS + CURVE_LEVELS,
                      "ThruPlays (15 seconds or the whole video) / impressions."),
    "view25_rate": ("Watched 25%", "num", "creative", CURVE_LEVELS,
                    "Plays that reached a quarter of the video / impressions. The hook where 3-second plays are missing."),
    "keep50": ("Kept to 50%", "num", "creative", CURVE_LEVELS, "Of those who reached 25%, the share who reached half."),
    "keep75": ("Kept to 75%", "num", "creative", CURVE_LEVELS, "Of those who reached 25%, the share who reached 75%."),
    "finish_rate": ("Watched to the end", "num", "creative", CURVE_LEVELS, "Of those who reached 25%, the share who finished."),
    "avg_watch_s": ("Average watch time", "log", "creative", CURVE_LEVELS, "Seconds watched per play."),
    "is_video": ("Video ad", "bool", "creative", CURVE_LEVELS, "The row's ads are mostly video (plays on 5%+ of impressions)."),
    "quality_rank": ("Quality ranking", "num", "creative", ["ad_week"],
                     "Meta's quality ranking (+2 above average .. -2 bottom 10%), from the daily snapshots."),
    "engagement_rank": ("Engagement ranking", "num", "creative", ["ad_week"],
                        "Meta's expected engagement-rate ranking, +2 .. -2, from the daily snapshots."),
    "conversion_rank": ("Conversion ranking", "num", "creative", ["ad_week"],
                        "Meta's expected conversion-rate ranking, +2 .. -2, from the daily snapshots."),
    "sale_share": ("Sale days share", "num", "context", WEEKLY + CURVE_LEVELS, "Share of the row's spend on sale days."),
    "is_sale": ("Sale day", "bool", "context", ["account_day"], "A promo day in the sales calendar."),
    "discount": ("Discount depth", "num", "context", ["account_day"], "Average discount on the day's orders (%)."),
    "age_weeks": ("Weeks live", "log", "context", WEEKLY + CURVE_LEVELS, "Weeks since the first spend."),
    "role": ("Funnel role", "cat", "context", WEEKLY + CURVE_LEVELS, "Prospecting, retargeting or catalogue, from the name."),
    "weekday": ("Day of week", "cat", "context", ["account_day"], "Monday to Sunday."),
    "month": ("Month", "cat", "context", None, "Calendar month (season)."),
}
# log ROAS = log AOV + log click-to-sale + log click rate - log CPM (+ a constant): parts of an accounting identity
IDENTITY = {"cpm", "cpc", "ctr", "lpv_rate", "atc_rate", "checkout_rate", "purchase_rate", "click_to_purchase", "aov"}
PRESETS = {
    "roas_levers": {"label": "What moves ROAS", "outcome": "roas", "level": "campaign_week",
                    "drivers": ["spend", "frequency", "hook_rate", "hold_rate", "sale_share", "age_weeks", "role", "month"],
                    "why": "Things the buyer and the calendar move, none of them a piece of ROAS itself."},
    "roas_funnel": {"label": "ROAS by funnel step", "outcome": "roas", "level": "campaign_week",
                    "drivers": ["cpm", "ctr", "lpv_rate", "atc_rate", "checkout_rate", "purchase_rate", "aov"],
                    "why": "Splits ROAS into its steps: which step's ups and downs move ROAS most (an identity: R² near 1)."},
    "revenue_same_spend": {"label": "Revenue for the same spend", "outcome": "revenue", "level": "campaign_week",
                           "drivers": ["spend", "frequency", "hook_rate", "ctr", "aov", "sale_share", "role"],
                           "why": "Spend held level: what else goes with more revenue from the same rupees."},
    "gross_profit": {"label": "What moves gross profit", "outcome": "gross_profit", "level": "campaign_week",
                     "drivers": ["spend", "frequency", "cpm", "ctr", "click_to_purchase", "aov", "sale_share", "role"],
                     "why": "Gross profit in rupees per campaign week."},
    "store_profit_days": {"label": "Store profit by day", "outcome": "gross_profit", "level": "account_day",
                          "drivers": ["spend", "frequency", "cpm", "is_sale", "discount", "weekday", "month"],
                          "why": "The store's own gross profit each day (every channel), against the day's Meta levers."},
    "cpa": {"label": "What moves cost per sale", "outcome": "cpa", "level": "campaign_week",
            "drivers": ["frequency", "cpm", "ctr", "hook_rate", "sale_share", "role"], "why": "Lower is better."},
    "video_funnel": {"label": "Video: hook to sale", "outcome": "roas", "level": "adset_month",
                     "drivers": ["hook_rate", "hold_rate", "keep50", "ctr", "lpv_rate", "cpm", "frequency", "role"],
                     "why": "Ad set months, video ads: does stopping the scroll and holding attention go with ROAS, "
                            "next to click rate, click-to-page and CPM?"},
    "watch_depth": {"label": "How far people watch (single ads)", "outcome": "roas", "level": "ad_month",
                    "drivers": ["view25_rate", "keep50", "finish_rate", "avg_watch_s", "ctr", "lpv_rate", "frequency", "age_weeks"],
                    "why": "Ad months: the 25%, 50% and end-of-video shares next to the click steps."},
    "what_earns_clicks": {"label": "What earns the click", "outcome": "ctr", "level": "adset_month",
                          "drivers": ["hook_rate", "hold_rate", "keep50", "frequency", "cpm", "role"],
                          "why": "Click rate explained by the video's hook and hold, frequency and CPM."},
    "creative": {"label": "Creative signals", "outcome": "roas", "level": "ad_week",
                 "drivers": ["hook_rate", "hold_rate", "ctr", "frequency", "age_weeks", "spend"],
                 "why": "Ad-level: do hook and hold rates go with ROAS once spend, age and fatigue are held level?"},
}
SUM = ["spend", "impressions", "link_clicks", "landing_page_views", "add_to_cart", "initiate_checkout", "purchases",
       "purchase_value", "video_3s_plays", "thruplays"]
CURVE = ["video_plays", "video_p25", "video_p50", "video_p75", "video_p100", "outbound_clicks", "video_avg_watch_time_s"]


def _role(name: str) -> str:
    n = str(name).lower()
    if re.search(r"\bbof\b|retarget|\brt\b|atc|visitor|engag|warm|\bmof\b|existing", n):
        return "retargeting"
    if re.search(r"catalog|catalogue|dpa|product set", n):
        return "catalogue"
    return "prospecting"


def _div(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return np.where(b > 0, a / np.where(b > 0, b, 1), np.nan)


def rows(con, level: str, be: float, months: int = 24, min_spend: float | None = None) -> pd.DataFrame:
    """The table the bench regresses: raw Meta counts summed to the level's grain, then every catalogue column."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {sorted(LEVELS)}")
    if level in MONTHLY:
        g = _monthly(con, level, months)
        if g.empty:
            return g
        return _derive(g, level, be, min_spend)
    lv = {"campaign_week": "campaign", "ad_week": "ad", "account_day": "account"}[level]
    n = lambda c: f"COALESCE(CAST({c} AS DOUBLE), 0)"
    d = con.execute(f"""SELECT date, entity_id, entity_name, campaign_id, {', '.join(f'{n(c)} AS {c}' for c in SUM)},
                               {n('frequency')} AS frequency, COALESCE(is_promo_day, false) AS is_promo_day,
                               {n('discount_pct')} AS discount_pct
                        FROM main.meta_daily_insights WHERE level = ?""", [lv]).df()
    if d.empty:
        return d
    d["date"] = pd.to_datetime(d.date)
    d = d[d.date > d.date.max() - pd.DateOffset(months=months)]
    d["freq_w"] = d.frequency * d.impressions
    d["sale_spend"] = d.spend.where(d.is_promo_day, 0.0)
    first = d[d.spend > 0].groupby("entity_id").date.min()
    if level == "account_day":
        g = d.copy()
        g["week"] = g.date.dt.strftime("%G-%V")
        try:
            st = con.execute("SELECT date, CAST(gross_profit AS DOUBLE) AS store_gp FROM safe.orders_daily").df()
            st["date"] = pd.to_datetime(st.date)
            g = g.merge(st.groupby("date", as_index=False).store_gp.sum(), on="date", how="left")
        except Exception:
            g["store_gp"] = np.nan
        g["weekday"] = g.date.dt.day_name().str[:3]
        g["is_sale"] = g.is_promo_day.astype(bool)
        g["discount"] = g.discount_pct
    else:
        d["week"] = d.date.dt.to_period("W-SUN").dt.start_time
        agg = {c: "sum" for c in SUM + ["freq_w", "sale_spend"]}
        agg.update({"entity_name": "last", "campaign_id": "last", "date": "min"})
        g = d.sort_values("date").groupby(["entity_id", "week"], as_index=False).agg(agg)
        names = d.sort_values("date").groupby("entity_id").entity_name.last()
        if level == "ad_week":
            cn = con.execute("SELECT entity_id, last(entity_name ORDER BY date) FROM main.meta_daily_insights "
                             "WHERE level = 'campaign' GROUP BY 1").fetchall()
            cmap = dict(cn)
            g["role"] = [_role(f"{a} {cmap.get(c, '')}") for a, c in zip(g.entity_id.map(names), g.campaign_id)]
        else:
            g["role"] = g.entity_id.map(names).map(_role)
        g["age_weeks"] = ((g.week - g.entity_id.map(first)).dt.days / 7 + 1).clip(lower=1)
        g["sale_share"] = _div(g.sale_spend, g.spend)
        g["frequency"] = _div(g.freq_w, g.impressions)
        g["store_gp"] = np.nan
        if level == "ad_week":
            g = _with_ranks(con, g)
    return _derive(g, level, be, min_spend)


def _monthly(con, level: str, months: int) -> pd.DataFrame:
    """Ad set or ad months straight from Meta's monthly insights (the only place with the 25/50/75/100% curve)."""
    t, eid, ename = MONTHLY[level]
    have = {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'raw' "
                                      "AND table_name = ?", [t]).fetchall()}
    if not have:
        return pd.DataFrame()
    n = lambda c: f"COALESCE(TRY_CAST({c} AS DOUBLE), 0)" if c in have else "0.0"
    nn = lambda c: f"TRY_CAST({c} AS DOUBLE)" if c in have else "NULL"
    s = lambda c: f"CAST({c} AS VARCHAR)" if c in have else "''"
    d = con.execute(f"""SELECT month, CAST({eid} AS VARCHAR) AS entity_id, {s(ename)} AS entity_name, {s('campaign_id')} AS campaign_id,
                               {s('campaign_name')} AS campaign_name, {', '.join(f'{n(c)} AS {c}' for c in SUM + CURVE)},
                               {nn('frequency')} AS frequency
                        FROM raw.{t} WHERE {eid} IS NOT NULL""").df()
    d = d[d.spend > 0].copy()
    if d.empty:
        return d
    d["date"] = pd.to_datetime(d.month.astype(str).str[:7] + "-01")
    first = d.groupby("entity_id").date.min()
    d = d[d.date > d.date.max() - pd.DateOffset(months=months)].copy()
    d["week"] = d.date.dt.strftime("%Y-%m")
    d["age_weeks"] = ((d.date - d.entity_id.map(first)).dt.days / 7 + 1).clip(lower=1)
    d["role"] = [_role(f"{a} {c}") for a, c in zip(d.entity_name, d.campaign_name)]
    # spend on sale days, from the daily table at the same level
    lv = "adset" if level == "adset_month" else "ad"
    try:
        sd = con.execute("""SELECT entity_id, strftime(CAST(date AS DATE), '%Y-%m') AS ym,
                                  sum(CASE WHEN COALESCE(is_promo_day, false) THEN CAST(spend AS DOUBLE) ELSE 0 END) AS ss,
                                  sum(CAST(spend AS DOUBLE)) AS sp
                           FROM main.meta_daily_insights WHERE level = ? GROUP BY 1, 2""", [lv]).df()
        sd["sale_share"] = _div(sd.ss, sd.sp)
        d = d.merge(sd[["entity_id", "ym", "sale_share"]], left_on=["entity_id", "week"], right_on=["entity_id", "ym"],
                    how="left").drop(columns="ym")
    except Exception:
        d["sale_share"] = np.nan
    d["store_gp"] = np.nan
    return d


def _with_ranks(con, g: pd.DataFrame) -> pd.DataFrame:
    """Meta's three rankings on ad weeks, from the daily snapshots (each covers the 7 days before it)."""
    for k in RANKS:
        g[k] = np.nan
    try:
        r = con.execute("SELECT * FROM raw.meta_ad_rankings").df()
    except Exception:
        return g
    if r.empty:
        return g
    r["week"] = (pd.to_datetime(r.snapshot_date) - pd.Timedelta(days=3)).dt.to_period("W-SUN").dt.start_time
    for k, col in RANKS.items():
        r[k] = r[col].map(RANK_SCORE)
    m = r.groupby(["ad_id", "week"], as_index=False)[list(RANKS)].mean().rename(columns={"ad_id": "entity_id"})
    g = g.drop(columns=list(RANKS)).merge(m.astype({"entity_id": str}), on=["entity_id", "week"], how="left") \
        if len(m) else g
    return g


def _derive(g: pd.DataFrame, level: str, be: float, min_spend: float | None) -> pd.DataFrame:
    """Every catalogue column from the summed counts."""
    for c in CURVE:
        if c not in g:
            g[c] = np.nan
    g = g[g.spend >= (min_spend if min_spend is not None else LEVELS[level]["min_spend"])].copy()
    g["cpm"] = 1000 * _div(g.spend, g.impressions)
    g["ctr"] = _div(g.link_clicks, g.impressions)
    g["cpc"] = _div(g.spend, g.link_clicks)
    g["lpv_rate"] = _div(g.landing_page_views, g.link_clicks)
    g["atc_rate"] = np.where(g.landing_page_views > 0, _div(g.add_to_cart, g.landing_page_views), _div(g.add_to_cart, g.link_clicks))
    g["checkout_rate"] = _div(g.initiate_checkout, g.add_to_cart)
    g["purchase_rate"] = _div(g.purchases, g.initiate_checkout)
    g["click_to_purchase"] = _div(g.purchases, g.link_clicks)
    g["aov"] = _div(g.purchase_value, g.purchases)
    g["hook_rate"] = _div(g.video_3s_plays, g.impressions)
    g["hold_rate"] = _div(g.thruplays, g.video_3s_plays)
    g.loc[g.video_3s_plays <= 0, ["hook_rate", "hold_rate"]] = np.nan
    vid = (g.video_plays.fillna(0) > 0.05 * g.impressions) | (g.video_3s_plays > 0.05 * g.impressions)
    g["thruplay_rate"] = _div(g.thruplays, g.impressions)
    g.loc[~vid, "thruplay_rate"] = np.nan
    g["view25_rate"] = _div(g.video_p25, g.impressions)
    g["keep50"] = _div(g.video_p50, g.video_p25)
    g["keep75"] = _div(g.video_p75, g.video_p25)
    g["finish_rate"] = _div(g.video_p100, g.video_p25)
    g["avg_watch_s"] = g.video_avg_watch_time_s.where(g.video_avg_watch_time_s > 0)
    few = ~vid | (g.video_p25.fillna(0) < 100)              # under 100 quarter-plays the ratios are noise
    g.loc[few, ["view25_rate", "keep50", "keep75", "finish_rate", "avg_watch_s"]] = np.nan
    g["is_video"] = vid if level in CURVE_LEVELS else np.nan
    g["outbound_ctr"] = _div(g.outbound_clicks, g.impressions)
    g.loc[g.outbound_ctr <= 0, "outbound_ctr"] = np.nan
    for k in RANKS:
        if k not in g:
            g[k] = np.nan
    g["month"] = pd.to_datetime(g.date).dt.strftime("%b")
    g["roas"] = _div(g.purchase_value, g.spend)
    g["revenue"] = g.purchase_value
    g["orders"] = g.purchases
    g["cpa"] = _div(g.spend, g.purchases)
    g["gross_profit"] = g.store_gp.where(g.store_gp.notna(), g.purchase_value / be - g.spend) if level == "account_day" \
        else g.purchase_value / be - g.spend
    g["gp_per_rupee"] = _div(g.gross_profit, g.spend)
    for c in ("ctr", "lpv_rate", "atc_rate", "checkout_rate", "purchase_rate", "click_to_purchase"):
        g.loc[g[c] <= 0, c] = np.nan            # a zero rate has no log; that row sits out of models that use it
    g["week"] = g["week"].astype(str)
    return g.reset_index(drop=True)


def outcomes() -> dict:
    """OUTCOMES with their words in the active brand's money ("Profit per $1 of ads")."""
    return {k: {**v, "label": _cur.words(v["label"]), "why": _cur.words(v["why"])} for k, v in OUTCOMES.items()}


def catalog(level: str | None = None) -> list[dict]:
    return [{"id": k, "label": _cur.words(v[0]), "kind": v[1], "group": v[2], "levels": v[3] or list(LEVELS), "why": _cur.words(v[4]),
             "identity": k in IDENTITY} for k, v in CATALOG.items() if level is None or v[3] is None or level in v[3]]


def presets() -> list[dict]:
    return [{"id": k, **v, **({"why": _cur.words(v["why"])} if "why" in v else {})} for k, v in PRESETS.items()]


def _drivers(ids: list[str], level: str) -> list[Driver]:
    out = []
    for k in ids:
        if k not in CATALOG:
            raise ValueError(f"unknown driver {k}; see bench.catalog()")
        lab, kind, _, lvls, _ = CATALOG[k]
        if lvls and level not in lvls:
            continue
        pts = {"hook_rate": 0.05, "hold_rate": 0.05, "thruplay_rate": 0.01, "view25_rate": 0.02, "keep50": 0.05,
               "keep75": 0.05, "finish_rate": 0.05, "sale_share": 0.25, "discount": 5.0}
        step = pts.get(k) or ({"quality_rank": 1.0, "engagement_rank": 1.0, "conversion_rank": 1.0}.get(k))
        step_label = {**{x: f"{v * 100:g} points" for x, v in pts.items()}, "discount": "5 points",
                      "quality_rank": "one ranking band", "engagement_rank": "one ranking band",
                      "conversion_rank": "one ranking band"}.get(k, "")
        out.append(Driver(k, kind, lab, step=step, step_label=step_label))
    return out


def run(root: Path, outcome: str, drivers: list[str], level: str = "campaign_week", months: int = 24,
        con=None, be: float | None = None, reps: int = 300) -> dict:
    """One regression, all numbers from Python. Weighted by spend (account days: equal), clustered by the level."""
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {sorted(OUTCOMES)}")
    if not drivers:
        raise ValueError("pick at least one driver")
    if outcome in drivers:
        raise ValueError("the outcome cannot also be a driver")
    root = Path(root)
    from core.memory.warehouse import connect
    if be is None:
        from core.sim.run import breakeven
        be = breakeven(root)
    own = con is None
    con = con or connect(root / "warehouse.duckdb", read_only=True)
    try:
        d = rows(con, level, be, months)
    finally:
        if own:
            con.close()
    dv = _drivers(drivers, level)
    vids = [x.col for x in dv if x.col in VIDEO]
    subset = None
    if vids and len(d):
        # Video measures exist only where there is a video: the question becomes "among video ads".
        keep = d[vids].notna().all(axis=1)
        sp = float(d.spend.sum()) or 1.0
        subset = {"label": "video ads only", "rows": int(keep.sum()), "of_rows": int(len(d)),
                  "spend_share": round(float(d.spend[keep].sum()) / sp, 3),
                  "why": "Hook, hold and watch-depth exist only for video ads, so this model is read among video ads."}
        d = d[keep].copy()
    if not dv:
        raise ValueError(f"none of these drivers exist at the {LEVELS[level]['label'].lower()} level")
    sc = OUTCOMES[outcome]["scale"]
    weight = None if level == "account_day" else "spend"
    res = analyse(d, outcome, dv, weight=weight, cluster=LEVELS[level]["cluster"], reps=reps, scale=sc)
    res.update({"outcome_id": outcome, "outcome_label": _cur.words(OUTCOMES[outcome]["label"]), "level": level,
                "level_label": LEVELS[level]["label"], "months": months, "asked": drivers,
                "period": {"from": str(pd.to_datetime(d.date).min().date()) if len(d) else None,
                           "to": str(pd.to_datetime(d.date).max().date()) if len(d) else None},
                "breakeven_roas": be, "subset": subset, "ran_at": datetime.now().isoformat(timespec="seconds")})
    if res.get("status") != "OK":
        return res
    used = [k for k in drivers if CATALOG[k][0] in res["drivers"]]
    res["dropped"] = []
    for k in drivers:
        if k in used:
            continue
        lv = CATALOG[k][3]
        cov = float(d[k].notna().mean()) if k in d else 0.0
        res["dropped"].append({"driver": k, "label": CATALOG[k][0], "why": (
            f"not measured at the {LEVELS[level]['label'].lower()} level" if lv and level not in lv else
            "Meta keeps rankings only for recent days; the agent saves them daily, so this fills in over the coming weeks"
            if k in RANKS and cov < 0.8 else
            "no data for it here" if cov == 0 else
            f"only {cov:.0%} of rows have it (needs 80%)" if cov < 0.8 else
            "it does not vary enough, or it repeats another driver")})
    ident = outcome in ("roas", "revenue", "cpa", "gp_per_rupee", "gross_profit") and len(set(used) & IDENTITY) >= 3 \
        and (res["r2"] or 0) >= 0.9
    res["identity"] = {"flag": bool(ident), "parts": sorted(set(used) & IDENTITY),
                       "note": ("These drivers multiply up to ROAS, so R² is near 1 by arithmetic. Read the shares as "
                                "which step moves the outcome most, not as cause.") if ident else None}
    res["focus"] = focus(res)
    res["headline"] = headline(res)
    return res


def focus(res: dict) -> list[dict]:
    """The drivers worth acting on: firm in the multiple model, largest share of R² first, with the direction."""
    out = []
    good_up = res["outcome_id"] != "cpa"
    for r in sorted(res["multiple"], key=lambda r: -(r.get("share_of_explained") or 0)):
        if not r.get("firm"):
            continue
        eff = r.get("times", r.get("change"))
        up = (eff > 1) if res["scale"] == "log" else (eff > 0)
        helps = up == good_up
        col = r.get("col") or next((k for k, v in CATALOG.items() if v[0] == r["driver"]), r["driver"])
        out.append({"driver": col, "label": r["driver"], "term": r["term"], "per": r["per"], "effect": eff,
                    "effect_kind": "times" if res["scale"] == "log" else "rupees", "share": r.get("share_of_explained"),
                    "helps": helps, "reading": r.get("alone_vs_together"), "vif": r.get("vif"),
                    "lever": CATALOG.get(col, ("", "", "context"))[2] == "lever",
                    "say": _say(r, res, helps)})
    return out[:8]


def _say(r: dict, res: dict, helps: bool) -> str:
    o = res["outcome_label"]
    if res["scale"] == "log":
        x = r["times"]
        size = f"{abs(x - 1):.0%} {'more' if x > 1 else 'less'} {o.lower()}"
    else:
        size = f"{_cur.sym()}{abs(r['change']):,.0f} {'more' if r['change'] > 0 else 'less'} {o.lower()}"
    return f"{r['per'][0].upper() + r['per'][1:]}: {size} ({'good' if helps else 'bad'} for the goal)."


def headline(res: dict) -> str:
    sh = res.get("share_of_explained") or {}
    top = sorted(sh.items(), key=lambda kv: -kv[1])[:2]
    ho = res.get("r2_holdout")
    unseen = {"campaign_week": "campaigns", "ad_week": "ads", "account_day": "weeks", "adset_month": "ad sets",
              "ad_month": "ads"}.get(res.get("level"), "rows")
    tail = (f" On {unseen} it had not seen, it explains {ho:.0%}." if ho is not None and ho > 0 else
            " On data it had not seen it explains nothing: treat these as hints." if ho is not None else "")
    lead = " and ".join(f"{k} ({v:.0%})" for k, v in top)
    among = f" (among video ads: {res['subset']['spend_share']:.0%} of spend)" if res.get("subset") else ""
    return f"These drivers explain {res['r2']:.0%} of {res['outcome_label']}'s ups and downs{among}; most of it is {lead}.{tail}"


# ---------------------------------------------------------------- tracked by the agent, and rules from findings

def _kdir(root: Path) -> Path:
    d = Path(root) / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    return d


def tracked(root: Path) -> list[dict]:
    p = _kdir(root) / "tracked_drivers.yaml"
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("tracked", []) if p.exists() else []


def track(root: Path, res: dict, drivers: list[str], by: str, on: bool = True) -> dict:
    """The owner picks drivers from a result for the agent to watch: their value each day against the last 12 weeks,
    in the daily report, with the direction the regression found. Stored in knowledge/tracked_drivers.yaml."""
    cur = [t for t in tracked(root) if not (t["driver"] in drivers and t["outcome"] == res["outcome_id"])]
    if on:
        mult = {r.get("col"): r for r in res.get("multiple", [])}
        good_up = res["outcome_id"] != "cpa"          # cost per sale: lower is better
        for k in drivers:
            m = mult.get(k)
            if m is None:
                raise ValueError(f"{k} is not in this result")
            eff = m.get("times", m.get("change"))
            raises = eff > (1 if res["scale"] == "log" else 0)          # the driver going up raises the outcome
            cur.append({"driver": k, "label": CATALOG[k][0], "outcome": res["outcome_id"], "level": res["level"],
                        "helps_when": "up" if raises == good_up else "down",
                        "effect": eff, "per": m.get("per"),
                        "share_of_r2": m.get("share_of_explained"), "firm": bool(m.get("firm")),
                        "r2": res["r2"], "r2_holdout": res.get("r2_holdout"), "period": res["period"],
                        "set_by": by, "set_at": datetime.now().isoformat(timespec="seconds")})
    p = _kdir(root) / "tracked_drivers.yaml"
    p.write_text("# Drivers the agent watches every day (core/sim/bench.py). Set from the console's regression bench.\n"
                 + yaml.safe_dump({"tracked": cur}, sort_keys=False, allow_unicode=True), encoding="utf-8")
    _ledger(root, by, {"kind": "drivers_tracked" if on else "drivers_untracked", "drivers": drivers, "outcome": res["outcome_id"]})
    _brief(root)
    return {"tracked": cur, "file": str(p)}


def watch(root: Path, con=None) -> list[dict]:
    """Each tracked driver for the whole account: the last 7 days against the 12 weeks before, and whether that is
    good for its outcome. Read by the daily run and the console."""
    out = []
    items = tracked(root)
    if not items:
        return out
    from core.memory.warehouse import connect
    from core.sim.run import breakeven
    own = con is None
    con = con or connect(Path(root) / "warehouse.duckdb", read_only=True)
    try:
        d = rows(con, "account_day", breakeven(Path(root)), months=4, min_spend=0)
    finally:
        if own:
            con.close()
    if d.empty:
        return out
    d["date"] = pd.to_datetime(d.date)
    end = d.date.max()
    now, before = d[d.date > end - pd.Timedelta(days=7)], d[(d.date <= end - pd.Timedelta(days=7)) & (d.date > end - pd.Timedelta(days=91))]

    def val(x: pd.DataFrame, k: str):
        s = x.sum(numeric_only=True)
        f = {"spend": s.spend / max(len(x), 1), "cpm": 1000 * s.spend / s.impressions if s.impressions else None,
             "ctr": s.link_clicks / s.impressions if s.impressions else None,
             "cpc": s.spend / s.link_clicks if s.link_clicks else None,
             "lpv_rate": s.landing_page_views / s.link_clicks if s.link_clicks else None,
             "atc_rate": (s.add_to_cart / s.landing_page_views) if s.landing_page_views else None,
             "checkout_rate": s.initiate_checkout / s.add_to_cart if s.add_to_cart else None,
             "purchase_rate": s.purchases / s.initiate_checkout if s.initiate_checkout else None,
             "click_to_purchase": s.purchases / s.link_clicks if s.link_clicks else None,
             "aov": s.purchase_value / s.purchases if s.purchases else None,
             "hook_rate": s.video_3s_plays / s.impressions if s.impressions and s.video_3s_plays else None,
             "hold_rate": s.thruplays / s.video_3s_plays if s.video_3s_plays else None,
             "frequency": float(np.average(x.frequency, weights=x.impressions)) if x.impressions.sum() else None}
        return f.get(k)
    for t in items:
        a, b = val(now, t["driver"]), val(before, t["driver"])
        ch = (a / b - 1) if a is not None and b else None
        good = None if ch is None else ((ch > 0) == (t.get("helps_when", "up") == "up"))
        out.append({**{k: t[k] for k in ("driver", "label", "outcome")}, "last_7": a, "prev_12_weeks": b,
                    "change": None if ch is None else round(ch, 4), "good": good,
                    "say": None if ch is None else f"{t['label']} {'up' if ch > 0 else 'down'} {abs(ch):.0%} on the 12 weeks "
                    f"before ({'good' if good else 'bad'} for {_cur.words(OUTCOMES[t['outcome']]['label']).lower()})."})
    return out


def rule_from(root: Path, res: dict, driver: str, by: str, text: str | None = None) -> dict:
    """Turn a finding into an owner rule: an expert input of type rule (core/expert), confirmed by the owner who wrote
    it, compiled into an authority-1 card the agent ranks above practitioner cards. The regression is its evidence."""
    from core import expert
    f = next((x for x in res.get("focus", []) if x["driver"] == driver), None)
    m = next((r for r in res.get("multiple", []) if r.get("col") == driver), None)
    if m is None:
        raise ValueError(f"{driver} is not in this result")
    ev = (f"Regression bench {res['period']['from']} to {res['period']['to']} ({res['level_label'].lower()}, "
          f"{res['rows']} rows): {m['per']} -> {res['outcome_label']} "
          + (f"x{m['times']}" if 'times' in m else f"{_cur.sym()}{m['change']:+,.0f}")
          + f"; share of R² {m.get('share_of_explained', 0):.0%}; model R² {res['r2']:.2f}, adjusted {res.get('r2_adj')}, "
          f"held-out {res.get('r2_holdout')}; {'firm' if m.get('firm') else 'not firm'}.")
    claim = (text or (f["say"] if f else f"Watch {m['driver']} for {res['outcome_label']}.")).strip()
    structured = {"title": claim[:90], "claim": claim, "body": ev, "skill": "decision-planner",
                  "also_skills": ["creative-intel"] if CATALOG.get(driver, ("", "", ""))[2] == "creative" else [],
                  "topic": "drivers", "hard": False}
    # Structured here, without a model: the owner's words are the claim and the regression is the evidence.
    e = expert.add(Path(root), "rule", claim + " Evidence: " + ev, by=by, structured=structured, source="regression bench",
                   auto=False)
    expert.set_status(Path(root), e["id"], "confirmed", why="written by the owner from the regression bench", by=by)
    comp = expert.compile_all(Path(root))
    _ledger(root, by, {"kind": "rule_from_regression", "driver": driver, "outcome": res["outcome_id"], "text": claim,
                       "expert_id": e.get("id")})
    return {"expert_id": e["id"], "claim": claim, "evidence": ev, "compiled": bool(comp),
            "where": "knowledge/expert_cards.jsonl (an authority-1 card the agent ranks above practitioner cards)"}


def _ledger(root: Path, by: str, payload: dict) -> None:
    from core.memory.episodic_ledger import append_event
    from core.memory.warehouse import connect
    con = connect(Path(root) / "warehouse.duckdb")
    try:
        append_event(con, ticket_id="BENCH", event_type="note", actor=by, payload=payload)
    finally:
        con.close()


def _brief(root: Path) -> None:
    """knowledge/drivers.md: what the agent watches and why, in words, for its context."""
    items = tracked(root)
    L = ["# Drivers the owner asked the agent to watch", "",
         "From the regression bench (deterministic, the brand's own past). Patterns, not proof: test before acting on one.", ""]
    for t in items:
        L.append(f"- {t['label']} for {_cur.words(OUTCOMES[t['outcome']]['label'])}: better when it goes {t['helps_when']}; "
                 f"{t.get('per') or ''} -> {t.get('effect')}; share of R² {t.get('share_of_r2')}; "
                 f"{'firm' if t.get('firm') else 'not firm'}; model R² {t.get('r2')}, held-out {t.get('r2_holdout')} "
                 f"({t['period']['from']} to {t['period']['to']}).")
    (_kdir(root) / "drivers.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def save(root: Path, res: dict) -> Path:
    d = Path(root) / "outputs" / "bench"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"bench_{res['outcome_id']}_{res['level']}_{date.today()}.json"
    p.write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (d / "latest.json").write_text(json.dumps(res, ensure_ascii=False, default=str), encoding="utf-8")
    return p


# ---------------------------------------------------------------- Meta's ad rankings: today's read

RANK_LABEL = {"ABOVE_AVERAGE": "Above average", "AVERAGE": "Average", "BELOW_AVERAGE_35": "Bottom 35%",
              "BELOW_AVERAGE_20": "Bottom 20%", "BELOW_AVERAGE_10": "Bottom 10%", "UNKNOWN": "Not ranked"}
RANK_MEANS = {"quality_ranking": ("Quality", "what people say about the ad and the page after the click (hides, "
                                  "reports, bounce): fix the creative or the page"),
              "engagement_rate_ranking": ("Engagement", "whether people stop, react and click: fix the hook"),
              "conversion_rate_ranking": ("Conversion", "whether clicks turn into the optimised event against ads "
                                          "with the same goal: fix the offer, price or landing page")}


def rankings(root: Path, con=None) -> dict:
    """The newest snapshot of Meta's three rankings, next to each ad's own results over the same 7 days.
    Meta ranks only ads with enough impressions (about 500+), so 'Not ranked' is common."""
    from core.memory.warehouse import connect
    from core.sim.run import breakeven
    root = Path(root)
    own = con is None
    con = con or connect(root / "warehouse.duckdb", read_only=True)
    try:
        try:
            snap = con.execute("SELECT * FROM raw.meta_ad_rankings").df()
        except Exception:
            return {"status": "NO_SNAPSHOT", "say": "No rankings saved yet: the next sync saves the first one."}
        if snap.empty:
            return {"status": "NO_SNAPSHOT", "say": "No rankings saved yet: the next sync saves the first one."}
        last = snap.snapshot_date.max()
        s = snap[snap.snapshot_date == last].copy()
        since = s.since.iloc[0]
        m = con.execute("""SELECT CAST(entity_id AS VARCHAR) AS ad_id, sum(CAST(spend AS DOUBLE)) spend7,
                                  sum(CAST(impressions AS DOUBLE)) imp, sum(CAST(link_clicks AS DOUBLE)) clicks,
                                  sum(CAST(landing_page_views AS DOUBLE)) lpv, sum(CAST(purchases AS DOUBLE)) orders,
                                  sum(CAST(purchase_value AS DOUBLE)) revenue
                           FROM main.meta_daily_insights WHERE level = 'ad' AND CAST(date AS DATE) BETWEEN ? AND ?
                           GROUP BY 1""", [since, last]).df()
        hist = int(snap.snapshot_date.nunique())
    finally:
        if own:
            con.close()
    be = breakeven(root)
    s["ad_id"] = s.ad_id.astype(str)
    s = s.merge(m, on="ad_id", how="left")
    for c in ("spend7", "imp", "clicks", "lpv", "orders", "revenue"):
        s[c] = pd.to_numeric(s[c], errors="coerce").fillna(0.0)          # no sales on Meta = 0, not unknown
    s["spend"] = pd.to_numeric(s.spend, errors="coerce").fillna(0)
    tot = float(s.spend.sum()) or 1.0
    out = {"status": "OK", "snapshot": last, "since": since, "snapshots_held": hist, "breakeven_roas": be,
           "ads": int(len(s)), "spend": round(tot, 2), "by": {}, "flags": []}
    for col, (lab, means) in RANK_MEANS.items():
        bands = []
        for band in RANK_LABEL:
            x = s[s[col] == band]
            if x.empty:
                continue
            sp, rv, im, cl, lp, od = (float(x[c].sum()) for c in ("spend7", "revenue", "imp", "clicks", "lpv", "orders"))
            sp_snap = float(x.spend.sum())
            bands.append({"band": band, "label": RANK_LABEL[band], "ads": int(len(x)), "spend_share": round(sp_snap / tot, 3),
                          "roas": round(rv / sp, 2) if sp else None, "ctr": round(cl / im, 4) if im else None,
                          "click_to_page": round(lp / cl, 3) if cl else None,
                          "click_to_sale": round(od / cl, 5) if cl else None,
                          "orders": int(od), "zero_sale_ads": int((x.orders == 0).sum())})
        out["by"][col] = {"label": lab, "means": means, "bands": bands,
                          "ranked_spend_share": round(float(s.spend[s[col] != "UNKNOWN"].sum()) / tot, 3)}
    for _, r in s.iterrows():
        low = [RANK_MEANS[c][0] for c in RANK_MEANS if str(r[c]).startswith("BELOW_AVERAGE")]
        if not low:
            continue
        roas = (r.revenue / r.spend7) if r.spend7 else None
        cps = (r.spend7 / r.orders) if r.orders else None
        out["flags"].append({"ad_id": r.ad_id, "ad": r.ad_name, "spend_7d": round(float(r.spend), 2),
                             "roas_7d": None if roas is None or pd.isna(roas) else round(float(roas), 2),
                             "orders_7d": int(r.orders), "cost_per_sale_7d": None if cps is None else round(float(cps), 0),
                             "low": low, "bands": {RANK_MEANS[c][0]: RANK_LABEL.get(r[c], r[c]) for c in RANK_MEANS},
                             "fix": "; ".join(RANK_MEANS[c][1].split(": ")[1] for c in RANK_MEANS
                                              if str(r[c]).startswith("BELOW_AVERAGE"))})
    out["flags"].sort(key=lambda f: -f["spend_7d"])
    low_sp = sum(f["spend_7d"] for f in out["flags"])
    out["say"] = (f"{len(out['flags'])} ads ranked below average on at least one ranking: {_cur.sym()}{low_sp:,.0f} "
                  f"({low_sp / tot:.0%}) of the last 7 days' spend. Rankings are saved daily from {snap.snapshot_date.min()}; "
                  f"once about 8 weeks are held they join the regression bench as drivers.")
    return out
