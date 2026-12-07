"""What moves ROAS and gross profit: single regressions (one driver at a time) and multiple regressions (all drivers
together) at three levels, so the owner sees both what the raw data shows and what survives once everything else is
held level.

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/driver_regressions.py clients/<brand>

Run after retro_attribution.py (campaign margins) and creative_regression.py (ads_scored.csv). Engine:
core/engine/drivers.py (log outcome, spend-weighted, cluster-resampled 90% ranges, false-discovery bar, Shapley
share of RÃ‚Â²).

Levels and outcomes
    day          one row per day with Meta spend, store data up to the export's last day; ranges resample weeks.
                 outcomes: Meta ROAS (Meta's own claim) and store gross profit that day (store sales when margins
                 are unknown). drivers: Meta spend, yesterday's Meta spend, CPM, frequency, discount depth, sale
                 day, day of week, month, year.
    adset_month  one row per ad set per month over drivers.min_row_spend; weights = spend; ranges resample ad sets.
                 outcomes: ROAS and estimated POAS (ROAS x the campaign's margin ratio from retro_campaigns.csv).
                 drivers: spend, CPM, frequency, share of the month's spend on sale days, funnel role, product focus,
                 ad set budget (ABO), Advantage+ audience, dynamic creative, manual placements, custom audiences,
                 lookalikes, gender, optimisation goal, ads in the ad set, month, year. Ad set settings are today's
                 snapshot, so an ad set edited mid-life carries its latest settings.
    ad           one row per ad over creative.format_model_min_spend; weights = spend; ranges resample ads.
                 outcomes: ROAS and estimated POAS. drivers: spend, CPM, months live, format, role, product, sale
                 share, Advantage+ creative, copy length, discount in copy, offer in copy, year.
    ad_video     videos only, adding hook rate, hold rate and length.
Creative labels (hook, angle, proof) stay in creative_format_models.py, which models them per format.

Reading the output: "times" is the multiplier on the outcome (1.20 = 20% more) per doubling (amounts), per stated
step (rates) or vs the base level (labels). single = alone; multiple = with every other driver held level. These are
patterns in past data, not proof of cause: the experiment manager turns the strongest into tests.

Writes outputs/data-analyst/:
    drivers_single.csv      level, outcome, driver, term, times, 90% range, RÃ‚Â² alone, firm
    drivers_multiple.csv    the same from the joint model, plus share_of_explained, VIF, alone_vs_together
    drivers_summary.json    per level and outcome: rows, RÃ‚Â², shares, bases, steps; plus owner_lines
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[5]))
from core.engine.days import daily_frame, day_types
from core.engine.drivers import Driver, analyse
from core.engine.tuning import Tuning
from core.engine.workspace import Workspace

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _role(name: str) -> str:
    sys.path.insert(0, str(HERE.parents[2] / "creative-intel" / "scripts"))
    import creative_regression as cr
    return cr.role(name, "")


def _yes(s: pd.Series) -> pd.Series:
    return s.astype(str).str.lower().isin(["true", "1", "1.0", "yes", "y"])


# ---- day ---------------------------------------------------------------------------------------------------------
def day_rows(ws: Workspace) -> tuple[pd.DataFrame | None, bool]:
    g, prov = ws.lines_with_gp()
    meta = ws.meta_table("insights_account_daily.csv")
    if g is None or meta is None:
        return None, False
    d = daily_frame(g, meta, ws.csv("inputs/sales_calendar.csv"))
    d = d[d.index <= pd.to_datetime(g.order_ts).max().normalize()].copy()
    m = meta.assign(day=pd.to_datetime(meta.date).dt.normalize()).groupby("day")
    if "reach" in meta:
        d["frequency"] = (m.impressions.sum() / m.reach.sum().replace(0, np.nan)).reindex(d.index)
    d["spend_lag1"] = d.meta_spend.shift(1).where(lambda s: s > 0)
    d["cpm"] = (d.meta_spend / d.meta_impressions.replace(0, np.nan) * 1000) if "meta_impressions" in d else np.nan
    d["meta_roas"] = d.meta_purchase_value / d.meta_spend.replace(0, np.nan)
    d["discount_depth"] = (1 - d.sales / d.list_value.replace(0, np.nan)).clip(0, 0.9)
    d["weekday_name"] = [DAYS[i] for i in d.weekday]
    d["month_name"] = [MONTHS[i - 1] for i in d.month]
    d["week"] = d.index.strftime("%G-%V")
    d["store_gp"] = d.gp
    d["store_sales"] = d.sales
    d = d[d.meta_spend > 0]
    d["date_idx"] = d.index
    return d.reset_index(drop=True), prov.margin_mode != "ROAS_MER_FALLBACK"


DAY_DRIVERS = [Driver("meta_spend", "log", "Meta spend that day"), Driver("spend_lag1", "log", "Meta spend the day before"),
               Driver("cpm", "log", "CPM"), Driver("frequency", "log", "frequency"),
               Driver("discount_depth", "num", "discount depth", step=0.05, step_label="5 points"),
               Driver("is_sale", "bool", "sale day"), Driver("weekday_name", "cat", "day of week"),
               Driver("month_name", "cat", "month"), Driver("year", "cat", "year")]


# ---- ad set x month ----------------------------------------------------------------------------------------------
def campaign_sale_share(ws: Workspace) -> pd.DataFrame | None:
    cd = ws.meta_table("insights_campaign_daily.csv")
    if cd is None:
        return None
    cd["day"] = pd.to_datetime(cd.date).dt.normalize()
    days = pd.DatetimeIndex(sorted(cd.day.unique()))
    sale = day_types(ws.csv("inputs/sales_calendar.csv"), days).ne("evergreen")
    cd["sale_spend"] = cd.spend * cd.day.map(sale).fillna(False).astype(float)
    g = cd.groupby([cd.campaign_id.astype(str), "month"])[["sale_spend", "spend"]].sum()
    return (g.sale_spend / g.spend.replace(0, np.nan)).rename("sale_share").reset_index()


def adset_rows(ws: Workspace, floor: float) -> tuple[pd.DataFrame | None, bool]:
    m = ws.meta_table("insights_adset_monthly.csv")
    if m is None:
        return None, False
    m = m[m.spend >= floor].copy()
    m["campaign_id"] = m.campaign_id.astype(str)
    m["adset_id"] = m.adset_id.astype(str)
    m["roas"] = m.purchase_value / m.spend
    m["cpm"] = m.spend / m.impressions.replace(0, np.nan) * 1000
    m["frequency"] = pd.to_numeric(m.get("frequency"), errors="coerce")
    m["role"] = [_role(f"{a} {c}") for a, c in zip(m.adset_name, m.campaign_name)]
    m["month_name"] = [MONTHS[int(x[5:7]) - 1] for x in m.month]
    m["year"] = m.month.str[:4]
    ss = campaign_sale_share(ws)
    if ss is not None:
        m = m.merge(ss, on=["campaign_id", "month"], how="left")
    profit = False
    rc = ws.csv("outputs/data-analyst/retro_campaigns.csv")
    if rc is not None:
        rc = rc.assign(campaign_id=rc.campaign_id.astype(str))
        ratio = (rc.lifetime_est_gp / rc.lifetime_value.replace(0, np.nan)).rename("margin_ratio")
        m = m.merge(pd.concat([rc[["campaign_id", "focus"]], ratio], axis=1), on="campaign_id", how="left")
        m["focus"] = m.focus.fillna("unknown")
        if m.margin_ratio.notna().mean() > 0.5:
            m["poas"] = m.roas * m.margin_ratio
            profit = True
    a = ws.meta_table("adsets.csv")
    if a is not None:
        a = a.assign(adset_id=a.adset_id.astype(str))
        a["abo"] = a.budget_level.astype(str).str.contains("ABO|ad set", case=False)
        a["advantage_audience"] = _yes(a.advantage_audience)
        a["dynamic_creative"] = _yes(a.is_dynamic_creative)
        a["manual_placements"] = a.placements_mode.astype(str).str.lower().eq("manual")
        a["custom_audiences"] = pd.to_numeric(a.n_custom_audiences, errors="coerce").fillna(0) > 0
        a["lookalikes"] = a.lookalike_audiences.notna() & a.lookalike_audiences.astype(str).str.strip().ne("")
        a["gender"] = a.genders.astype(str).replace({"0": "all"})
        a["ads_in_adset"] = pd.to_numeric(a.n_ads, errors="coerce")
        keep = ["adset_id", "abo", "advantage_audience", "dynamic_creative", "manual_placements", "custom_audiences",
                "lookalikes", "gender", "optimization_goal", "ads_in_adset"]
        m = m.merge(a[keep], on="adset_id", how="left")
        for c in ("abo", "advantage_audience", "dynamic_creative", "manual_placements", "custom_audiences", "lookalikes"):
            m[c] = m[c].fillna(False).astype(bool)
        m[["gender", "optimization_goal"]] = m[["gender", "optimization_goal"]].fillna("unknown")
    return m.reset_index(drop=True), profit


ADSET_DRIVERS = [Driver("spend", "log", "ad set spend"), Driver("cpm", "log", "CPM"), Driver("frequency", "log", "frequency"),
                 Driver("sale_share", "num", "share of spend on sale days", step=0.25, step_label="25 points"),
                 Driver("role", "cat", "funnel role"), Driver("focus", "cat", "product focus"),
                 Driver("abo", "bool", "ad set budget (ABO)"), Driver("advantage_audience", "bool", "Advantage+ audience"),
                 Driver("dynamic_creative", "bool", "dynamic creative"), Driver("manual_placements", "bool", "manual placements"),
                 Driver("custom_audiences", "bool", "custom audiences"), Driver("lookalikes", "bool", "lookalikes"),
                 Driver("gender", "cat", "gender targeting"), Driver("optimization_goal", "cat", "optimisation goal"),
                 Driver("ads_in_adset", "log", "ads in the ad set"), Driver("month_name", "cat", "month"),
                 Driver("year", "cat", "year")]


# ---- ad ----------------------------------------------------------------------------------------------------------
def ad_rows(ws: Workspace, floor: float) -> tuple[pd.DataFrame | None, bool]:
    a = ws.csv("outputs/creative-intel/ads_scored.csv")
    if a is None:
        return None, False
    a = a[a.spend >= floor].copy()
    a["ad_id"] = a.ad_id.astype(str)
    w = ws.csv("outputs/creative-intel/ad_windows.csv")
    if w is not None:
        a = a.merge(w.assign(ad_id=w.ad_id.astype(str))[["ad_id", "sale_share"]], on="ad_id", how="left")
    a["poas"] = a.get("est_poas")
    a["product_category"] = a.product_category.astype(str).str.lower()
    a["format"] = a.format.map(lambda f: FORMAT_NAMES.get(f, f))
    a["year"] = a.year.astype(str)
    for c in ("copy_has_discount", "copy_offer", "advantage_plus_creative_on"):
        if c in a:
            a[c] = _yes(a[c])
    return a.reset_index(drop=True), a.poas.notna().mean() > 0.5 if "poas" in a else False


AD_DRIVERS = [Driver("spend", "log", "ad spend"), Driver("cpm", "log", "CPM"), Driver("months", "log", "months live"),
              Driver("format", "cat", "format"), Driver("role", "cat", "funnel role"),
              Driver("product_category", "cat", "product"),
              Driver("sale_share", "num", "share of spend on sale days", step=0.25, step_label="25 points"),
              Driver("advantage_plus_creative_on", "bool", "Advantage+ creative"),
              Driver("copy_words", "num", "copy length", step=25, step_label="25 words"),
              Driver("copy_has_discount", "bool", "discount in the copy"), Driver("copy_offer", "bool", "offer in the copy"),
              Driver("year", "cat", "year")]
VIDEO_DRIVERS = [Driver("spend", "log", "ad spend"), Driver("cpm", "log", "CPM"),
                 Driver("hook_rate", "num", "hook rate", step=0.05, step_label="5 points"),
                 Driver("hold_rate", "num", "hold rate", step=0.05, step_label="5 points"),
                 Driver("video_length_s", "log", "video length"), Driver("role", "cat", "funnel role"),
                 Driver("sale_share", "num", "share of spend on sale days", step=0.25, step_label="25 points"),
                 Driver("year", "cat", "year")]


# ---- plain English -----------------------------------------------------------------------------------------------
NAMES = {"meta_roas": "Meta's ROAS", "store_gp": "store gross profit", "store_sales": "store sales", "roas": "ROAS",
         "poas": "gross profit per rupee (estimated)"}
SIZE = {"ad set spend", "ad spend"}
FORMAT_NAMES = {"single_image": "image", "video": "video", "carousel": "carousel", "dynamic_creative": "dynamic",
                "catalog_dpa": "catalogue"}
LEVELS = {"day": "Day by day", "adset_month": "Across ad sets", "ad": "Across ads", "ad_video": "Across videos"}


def add_marginal(r: dict, d: pd.DataFrame, outcome: str) -> None:
    """Elasticity -> rupees: b x (outcome per day / Meta spend per day) over the last 365 days of the model rows. The
    extra outcome that one more rupee of Meta spend goes with, at today's levels."""
    if r.get("status") != "OK":
        return
    pick = {m["model"]: m for m in r["single"] + r["multiple"] if m["driver"] == "Meta spend that day"}
    if "multiple" not in pick:
        return
    recent = d[d.date_idx >= d.date_idx.max() - pd.Timedelta(days=364)] if "date_idx" in d else d
    level = recent[outcome].sum() / recent.meta_spend.sum()
    el = lambda t: float(np.log2(t))
    m = pick["multiple"]
    r["marginal_per_rupee"] = {"value": round(el(m["times"]) * level, 3), "lo90": round(el(m["times_lo90"]) * level, 3),
                               "hi90": round(el(m["times_hi90"]) * level, 3),
                               "alone": round(el(pick["single"]["times"]) * level, 3) if "single" in pick else None,
                               "elasticity": round(el(m["times"]), 3), "outcome_per_spend_rupee_365d": round(float(level), 3),
                               "window_days": int(len(recent))}


def owner_lines(res: dict) -> list[str]:
    lines = []
    for level, outs in res.items():
        main = next((o for o in ("store_gp", "poas", "store_sales", "roas", "meta_roas") if (outs.get(o) or {}).get("status") == "OK"), None)
        if not main:
            continue
        r, name = outs[main], NAMES[main]
        mult = pd.DataFrame(r["multiple"])
        firm = mult[mult.firm & ~mult.driver.isin(["year", "month"])]
        mg = r.get("marginal_per_rupee")
        if level == "day" and mg:
            lines.append(f"Day by day, with day of week, month, sales and discounts held level, an extra rupee of Meta spend "
                         f"goes with about {mg['value']:.2f} rupees of extra {name} that day (90% range {mg['lo90']:.2f} to "
                         f"{mg['hi90']:.2f}; alone, without holding anything level: {mg['alone']:.2f}). Under 1.00 means the "
                         "extra spend does not pay for itself at today's levels.")
        top = firm[~firm.driver.isin(SIZE)].sort_values("share_of_explained", ascending=False).drop_duplicates("driver").head(3)
        if len(top):
            parts = [f"{t.per} -> {t.times:.2f}x ({t.times_lo90:.2f}-{t.times_hi90:.2f})" for t in top.itertuples()]
            lines.append(f"{LEVELS[level]}, what moves {name} most with the rest held level: " + "; ".join(parts) + ".")
        conf = mult[mult.alone_vs_together.eq("confounded") & ~mult.driver.isin(["year", "month", *SIZE])].drop_duplicates("driver").head(3)
        if len(conf):
            lines.append(f"{LEVELS[level]}, these look strong alone but fade once the rest is held level, so they travel with "
                         "something else: " + "; ".join(f"{c.per} ({c.single_times:.2f}x alone, {c.times:.2f}x together)"
                                                       for c in conf.itertuples()) + ".")
    if any(lv in res for lv in ("adset_month", "ad")):
        lines.append("Across ad sets and ads, bigger budgets go with better returns because Meta moves money to what is "
                     "already working, so spend there is held level as a size control and is never a reason to raise a budget. "
                     "The day-by-day figure above is the one to read for diminishing returns.")
    if lines:
        lines.append("These are patterns in past data, not proof of cause. The strongest become tests in the experiment plan.")
    return lines


def run(path: str) -> dict:
    tune = Tuning(path)
    ws = Workspace(path)
    out = ws.outputs / "data-analyst"
    out.mkdir(parents=True, exist_ok=True)
    reps, fdr = tune.get("stats.bootstrap_reps"), tune.get("stats.false_discovery_rate")
    share = tune.get("drivers.min_level_share")
    res: dict[str, dict] = {}

    d, profit = day_rows(ws)
    if d is not None:
        outs = ["meta_roas", "store_gp" if profit else "store_sales"]
        res["day"] = {o: analyse(d, o, DAY_DRIVERS, None, "week", reps, fdr, min_level_share=share) for o in outs}
        for o in outs[1:]:
            add_marginal(res["day"][o], d, o)
    m, profit = adset_rows(ws, tune.get("drivers.min_row_spend"))
    if m is not None:
        res["adset_month"] = {o: analyse(m, o, ADSET_DRIVERS, "spend", "adset_id", reps, fdr, min_level_share=share)
                              for o in (["roas", "poas"] if profit else ["roas"])}
    a, profit = ad_rows(ws, tune.get("creative.format_model_min_spend"))
    if a is not None:
        outs = ["roas", "poas"] if profit else ["roas"]
        res["ad"] = {o: analyse(a, o, AD_DRIVERS, "spend", "ad_id", reps, fdr, min_level_share=share) for o in outs}
        v = a[a.get("is_video", False).astype(bool)] if "is_video" in a else a.iloc[0:0]
        res["ad_video"] = {o: analyse(v, o, VIDEO_DRIVERS, "spend", "ad_id", reps, fdr, min_level_share=share) for o in outs}

    singles, multiples, summary = [], [], {"margin_mode": ws.margin_mode(), "levels": {}}
    for level, outs in res.items():
        summary["levels"][level] = {}
        for o, r in outs.items():
            keep = {k: v for k, v in r.items() if k not in ("single", "multiple")}
            summary["levels"][level][o] = keep
            for row in r.get("single", []):
                singles.append({"level": level, "outcome": o, **row})
            for row in r.get("multiple", []):
                multiples.append({"level": level, "outcome": o, **row})
    pd.DataFrame(singles).to_csv(out / "drivers_single.csv", index=False)
    pd.DataFrame(multiples).to_csv(out / "drivers_multiple.csv", index=False)
    summary["owner_lines"] = owner_lines(res)
    summary["status"] = "OK" if singles else "BLOCKED"
    (out / "drivers_summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return {**summary, "_res": res}


if __name__ == "__main__":
    r = run(sys.argv[1])
    print(json.dumps({lv: {o: {"rows": x.get("rows"), "r2": x.get("r2"), "status": x.get("status")} for o, x in outs.items()}
                      for lv, outs in r["levels"].items()}, indent=1))
    print("\n".join(r["owner_lines"]))
