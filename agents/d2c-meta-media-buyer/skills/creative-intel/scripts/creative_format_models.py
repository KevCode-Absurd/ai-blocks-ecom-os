"""Per-format creative models: what about an image, a video or a carousel goes with more gross profit per rupee, with
sale days held apart.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/creative_format_models.py clients/<brand>

Run after creative_regression.py (same loader, tags and profit estimate). For each format with enough ads:
    outcome    log POAS (estimated gross profit / spend) and log ROAS, one model each
    traits     ad name and copy features (every ad has them), funnel role, product; Gemini's visual labels only when
               they cover most ads of that format
    controls   share of the ad's spend on sale days (from its campaign's days), funnel role, launch year
    weights    spend, so a big ad counts more than a small one
    ranges     90% from resampling ads (stats.bootstrap_reps); "firm" survives a false-discovery bar across every
               trait in that format (stats.false_discovery_rate)
Each model is fitted twice: all ads, and everyday ads only (sale share at most a third). A trait that is firm in the
all-ads model but not among everyday ads is a sale-season effect, not a creative one.

Every ad also gets a window: sale (sale-day share >= creative.sale_window_share), evergreen (<= 0.10) or mixed.
Sale-window ads in the top quarter of their format's POAS, and above 1.0, are `sale_only_winner`: kept for the next sale, never
offered as an everyday relaunch.

Writes outputs/creative-intel/:
    format_models.json        per format: n, spend, R², traits with b, 90% range, firm flag, all ads and everyday only
    format_trait_effects.csv  the same as one table
    ad_windows.csv            ad, format, sale-day share, window, POAS, sale_only_winner
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[5]))
sys.path.insert(0, str(HERE.parent))
import creative_regression as cr

from core.engine.days import day_types
from core.engine.stats import bh, ols
from core.engine.tuning import Tuning
from core.engine.workspace import Workspace

FORMATS = {"image": ["single_image"], "video": ["video"], "carousel": ["carousel"],
           "dynamic": ["dynamic_creative"], "catalogue": ["catalog_dpa"]}
MIN_ADS = 25          # per format, to fit at all
MIN_PER_SIDE = 5      # ads with and without a trait
TAG_COVERAGE = 0.7    # Gemini labels used only when this share of the format's ads has them
EVERGREEN_MAX = 1 / 3


def sale_share(ws: Workspace, ad_ids: pd.Series) -> pd.Series:
    """Share of each ad's spend that fell on sale days: its spend per month x its campaign's sale-day share that month."""
    cd = ws.meta_table("insights_campaign_daily.csv")
    am = ws.csv("meta/insights_ad_monthly.csv")
    if cd is None or am is None:
        return pd.Series(np.nan, index=ad_ids.index)
    cd["day"] = pd.to_datetime(cd.date)
    cd["sale"] = day_types(ws.csv("inputs/sales_calendar.csv"), pd.DatetimeIndex(cd.day)).ne("evergreen").values
    cd["campaign_id"] = cd.campaign_id.astype(str)
    cm = cd.assign(sale_spend=cd.spend * cd.sale).groupby(["campaign_id", "month"])[["spend", "sale_spend"]].sum()
    cm["share"] = cm.sale_spend / cm.spend.replace(0, np.nan)
    am = am.assign(ad_id=am.ad_id.astype(str), campaign_id=am.campaign_id.astype(str))
    am["month"] = am.month.astype(str).str[:7]
    am = am.join(cm.share, on=["campaign_id", "month"])
    am["w"] = am.spend * am.share.fillna(0)
    per = am.groupby("ad_id").agg(w=("w", "sum"), s=("spend", "sum"))
    return ad_ids.map(per.w / per.s.replace(0, np.nan))


def candidate_traits(d: pd.DataFrame) -> list[tuple[str, str]]:
    """(column, value) pairs with enough ads on both sides."""
    out = []
    bools = [c for c in d.columns if c.startswith("copy_") and d[c].dropna().isin([True, False]).all() and d[c].notna().any()]
    tags = [c for c in d.columns if c.startswith("tag_") and d[c].notna().mean() >= TAG_COVERAGE
            and not pd.api.types.is_numeric_dtype(d[c].dropna().infer_objects()) and d[c].nunique() < 15]
    for c in bools:
        n = int(d[c].fillna(False).astype(bool).sum())
        if MIN_PER_SIDE <= n <= len(d) - MIN_PER_SIDE:
            out.append((c, "True"))
    for c in ["product_category", "copy_occasion", *tags]:
        if c not in d:
            continue
        for v, n in d[c].astype(str).value_counts().items():
            if v not in ("nan", "None", "mixed", "none") and MIN_PER_SIDE <= n <= len(d) - MIN_PER_SIDE:
                out.append((c, v))
    # traits that mark exactly the same ads (one copy template) are one trait, not several: keep the first, name all
    seen: dict[bytes, int] = {}
    merged: list[tuple[str, str]] = []
    for c, v in out:
        key = (d[c].astype(str) == v).values.tobytes()
        if key in seen:
            mc, mv = merged[seen[key]]
            merged[seen[key]] = (mc, mv + f" (same ads as {c}={v})") if "(same ads" not in mv else (mc, mv[:-1] + f", {c}={v})")
            continue
        seen[key] = len(merged)
        merged.append((c, v))
    return merged


def design(d: pd.DataFrame, traits: list[tuple[str, str]], control_sale: bool) -> tuple[np.ndarray, list[str]]:
    cols, names = [np.ones(len(d))], ["const"]
    for c, v in traits:
        x = (d[c].astype(str) == v.split(" (same ads")[0]).astype(float).values
        if 0 < x.sum() < len(d):
            cols.append(x)
            names.append(f"{c}={v}")
    if control_sale:
        cols.append(d.sale_share.fillna(0).values)
        names.append("control sale_share")
    for r in sorted(d.role.unique())[1:]:
        cols.append((d.role == r).astype(float).values)
        names.append(f"control role={r}")
    for y in sorted(d.year.unique())[1:]:
        cols.append((d.year == y).astype(float).values)
        names.append(f"control year={y}")
    return np.column_stack(cols), names


def fit(d: pd.DataFrame, traits, outcome: str, reps: int, fdr: float, control_sale: bool = True) -> dict:
    y = np.log(d[outcome].clip(lower=0.05).values)
    X, names = design(d, traits, control_sale)
    if X.shape[1] >= len(d) - 5:
        traits = traits[: max(len(d) // 6, 1)]
        X, names = design(d, traits, control_sale)
    m = ols(y, X, names, w=d.spend.values)
    rng = np.random.default_rng(11)
    boots = []
    for _ in range(reps):
        i = rng.integers(0, len(d), len(d))
        try:
            boots.append(ols(y[i], X[i], names, w=d.spend.values[i])["_beta"])
        except np.linalg.LinAlgError:
            continue
    B = np.array(boots)
    rows = []
    for j, nm in enumerate(names):
        if nm == "const" or nm.startswith("control"):
            continue
        col = B[:, j]
        p = 2 * min((col <= 0).mean(), (col >= 0).mean())
        rows.append({"trait": nm, "b": round(float(m["_beta"][j]), 3), "lo90": round(float(np.percentile(col, 5)), 3),
                     "hi90": round(float(np.percentile(col, 95)), 3), "p_boot": round(float(p), 4),
                     "ads_with": int((X[:, j] > 0).sum()), "times": round(float(np.exp(m["_beta"][j])), 2)})
    if rows:
        firm = bh(np.array([r["p_boot"] for r in rows]), fdr)
        for r, f in zip(rows, firm):
            r["firm"] = bool(f)
    return {"n": m["n"], "r2": m["r2"], "outcome": f"log {outcome.upper().replace('EST_', '')}", "traits": rows,
            "controls": [n for n in names if n.startswith("control")]}


def run(path: str) -> dict:
    tune = Tuning(path)
    ws = Workspace(path)
    out = ws.outputs / "creative-intel"
    out.mkdir(parents=True, exist_ok=True)
    floor = tune.get("creative.format_model_min_spend")
    win_share = tune.get("creative.sale_window_share")
    reps, fdr = tune.get("stats.bootstrap_reps"), tune.get("stats.false_discovery_rate")
    a = cr.load(ws, floor)
    a, _ = cr.add_tags(ws, a)
    a = cr.add_gp(ws, a)
    a = a[(a.spend > 0) & (a.purchase_value > 0)].copy()
    a["product_category"] = a.product_category.astype(str).str.lower()
    a["sale_share"] = sale_share(ws, a.ad_id)
    a["window"] = np.where(a.sale_share >= win_share, "sale", np.where(a.sale_share <= 0.10, "evergreen", "mixed"))
    a.loc[a.sale_share.isna(), "window"] = "unknown"
    a["poas"] = a.est_poas
    res, rows = {"margin_mode": ws.margin_mode(), "spend_floor": floor, "formats": {}}, []
    for fmt, codes in FORMATS.items():
        d = a[a.format.isin(codes)].reset_index(drop=True)
        if len(d) < MIN_ADS:
            res["formats"][fmt] = {"status": f"too few ads ({len(d)} of {MIN_ADS})", "ads": int(len(d))}
            continue
        bar = max(float(d.poas.quantile(0.75)), 1.0)   # top quarter of its format AND made more profit than it cost
        a.loc[a.format.isin(codes), "sale_only_winner"] = (a.window == "sale") & (a.poas >= bar)
        traits = candidate_traits(d)
        ev = d[d.sale_share.fillna(1) <= EVERGREEN_MAX]
        r = {"ads": int(len(d)), "spend": round(float(d.spend.sum())), "sale_window_ads": int((d.window == "sale").sum()),
             "traits_tested": len(traits)}
        for outcome in ("poas", "roas"):
            r[outcome] = fit(d, traits, outcome, reps, fdr)
            if len(ev) >= MIN_ADS:
                ev_traits = [(c, v) for c, v in traits
                             if MIN_PER_SIDE <= (ev[c].astype(str) == v.split(" (same ads")[0]).sum() <= len(ev) - MIN_PER_SIDE]
                r[f"{outcome}_everyday"] = fit(ev.reset_index(drop=True), ev_traits, outcome, reps, fdr, control_sale=False)
        res["formats"][fmt] = r
        for model in ("poas", "poas_everyday", "roas", "roas_everyday"):
            for t in (r.get(model) or {}).get("traits", []):
                rows.append({"format": fmt, "model": model, **t})
    t = pd.DataFrame(rows)
    if len(t):
        ev_firm = set(zip(t[(t.model == "poas_everyday") & t.firm].format, t[(t.model == "poas_everyday") & t.firm].trait))
        t["sale_season_only"] = [(m == "poas" and f and (fm, tr) not in ev_firm) for fm, m, tr, f in zip(t.format, t.model, t.trait, t.firm)]
    t.to_csv(out / "format_trait_effects.csv", index=False)
    a["sale_only_winner"] = a.get("sale_only_winner", False)
    a["sale_only_winner"] = a.sale_only_winner.fillna(False).astype(bool)
    keep = ["ad_id", "ad_name", "campaign_name", "format", "spend", "roas", "poas", "sale_share", "window", "sale_only_winner"]
    a[keep].sort_values("spend", ascending=False).to_csv(out / "ad_windows.csv", index=False)
    res["windows"] = a.window.value_counts().to_dict()
    res["sale_only_winners"] = int(a.sale_only_winner.sum())
    res["firm_traits"] = t[t.firm].to_dict("records") if len(t) else []
    (out / "format_models.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    r = run(sys.argv[1])
    print(json.dumps({"formats": {k: {kk: vv for kk, vv in v.items() if kk in ("ads", "spend", "status", "sale_window_ads",
                                                                              "traits_tested")}
                                  for k, v in r["formats"].items()},
                      "windows": r["windows"], "sale_only_winners": r["sale_only_winners"],
                      "firm_traits": [(x["format"], x["model"], x["trait"], x["times"]) for x in r["firm_traits"]]}, indent=1))
