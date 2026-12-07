"""Which audiences, placements, devices, regions (and audience x format) make money?

For each breakdown and window (lifetime, last 12 months, last 3 months):
spend share, purchase-value share, ROAS, cost per purchase, and the return index
(value share / spend share). Index < 0.75 with a real spend share = over-funded cell;
index > 1.25 = cell that returns more than it is given. Small cells are flagged, not ranked.

Meta's breakdowns use Meta's own attribution, so this ranks cells against each other;
it does not prove incrementality.

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/slice_analysis.py clients/brand-01
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.store_gp import monthly_gp
from core.engine.workspace import Workspace

BREAKDOWNS = {
    "age_gender": ("insights_account_monthly_by_age_gender.csv", ["age", "gender"]),
    "placement": ("insights_account_monthly_by_placement.csv", ["publisher_platform", "platform_position"]),
    "device": ("insights_account_monthly_by_device.csv", ["device_platform"]),
    "region": ("insights_account_monthly_by_region.csv", ["region"]),
}
WINDOWS = {"lifetime": None, "last_12m": 12, "last_3m": 3}
MIN_SHARE = 0.02


def table(d: pd.DataFrame, keys: list[str], gp_ratio: float | None) -> pd.DataFrame:
    g = d.groupby(keys, as_index=False)[[c for c in ("spend", "purchases", "purchase_value", "impressions", "link_clicks",
                                                      "add_to_cart", "video_3s", "thruplays") if c in d.columns]].sum()
    g["spend_share"] = g.spend / g.spend.sum()
    g["value_share"] = g.purchase_value / g.purchase_value.sum() if g.purchase_value.sum() else 0
    g["roas"] = g.purchase_value / g.spend.where(g.spend > 0)
    g["cpa"] = g.spend / g.purchases.where(g.purchases > 0)
    g["return_index"] = g.value_share / g.spend_share.where(g.spend_share > 0)
    if gp_ratio:
        g["est_poas"] = g.roas * gp_ratio
    if "video_3s" in g and "impressions" in g:
        g["hook_rate"] = g.video_3s / g.impressions.where(g.impressions > 0)
    g["small"] = g.spend_share < MIN_SHARE
    g["verdict"] = "fair"
    g.loc[~g.small & (g.return_index < 0.75), "verdict"] = "over-funded"
    g.loc[~g.small & (g.return_index > 1.25), "verdict"] = "under-funded"
    return g.sort_values("spend", ascending=False)


def fmt_of(row) -> str:
    t = " ".join(str(row.get(k, "")) for k in ("format", "object_type", "creative_type", "ad_name")).lower()
    if re.search(r"catalog|dpa|dynamic|collection|all products", t):
        return "catalog"
    if "carousel" in t:
        return "carousel"
    if re.search(r"video|reel|ugc|vid\b", t):
        return "video"
    if re.search(r"image|static|photo|single", t):
        return "static"
    return "unknown"


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "data-analyst"
    out.mkdir(parents=True, exist_ok=True)
    store = monthly_gp(ws)
    gp_ratio = float(store.gp.sum() / store.sales.sum()) if store is not None else None
    summary = {"status": "OK", "gp_ratio_used": gp_ratio, "note": "Meta-attributed values; ranks cells, not incrementality.", "slices": {}}
    for name, (fname, keys) in BREAKDOWNS.items():
        d = ws.meta_table(fname)
        if d is None or not set(keys) <= set(d.columns):
            summary["slices"][name] = "missing"
            continue
        months = sorted(d.month.unique())
        res = {}
        for w, n in WINDOWS.items():
            dd = d if n is None else d[d.month.isin(months[-n:])]
            t = table(dd, keys, gp_ratio)
            t.to_csv(out / f"slices_{name}_{w}.csv", index=False)
            label = t[keys].fillna("").astype(str).agg(" ".join, axis=1)
            cols = ["spend_share", "value_share", "roas", "cpa", "return_index"] + (["est_poas"] if gp_ratio else [])
            res[w] = {
                "cells": int(len(t)),
                "top_spend": t.head(6).assign(cell=label)[["cell"] + cols].round(3).to_dict("records"),
                "over_funded": t[t.verdict == "over-funded"].assign(cell=label)[["cell"] + cols].round(3).head(6).to_dict("records"),
                "under_funded": t[t.verdict == "under-funded"].assign(cell=label)[["cell"] + cols].round(3).head(6).to_dict("records"),
            }
        summary["slices"][name] = res

    # audience x format: needs ad-level age x gender and the creative format of each ad
    ag = ws.meta_table("insights_ad_monthly_by_age_gender.csv")
    cr = ws.meta_table("creatives.csv")
    if ag is not None and {"age", "gender", "ad_id"} <= set(ag.columns):
        ag["ad_id"] = ag.ad_id.astype(str)
        if cr is not None and "ad_id" in cr.columns:
            cr["ad_id"] = cr.ad_id.astype(str)
            cr["fmt"] = cr.apply(fmt_of, axis=1)
            ag = ag.merge(cr[["ad_id", "fmt"]].drop_duplicates("ad_id"), on="ad_id", how="left")
            ag["fmt"] = ag.fmt.fillna(ag.apply(fmt_of, axis=1))
        else:
            ag["fmt"] = ag.apply(fmt_of, axis=1)
        t = table(ag, ["gender", "age", "fmt"], gp_ratio)
        t.to_csv(out / "slices_age_gender_format.csv", index=False)
        cell_best = (t[~t.small & t.roas.notna()].sort_values("roas", ascending=False)
                     .groupby(["gender", "age"]).head(1)[["gender", "age", "fmt", "spend_share", "roas", "cpa"]].round(3))
        summary["audience_x_format"] = {"best_format_per_cell": cell_best.to_dict("records"),
                                        "by_format": t.groupby("fmt")[["spend", "purchase_value"]].sum().assign(
                                            roas=lambda x: x.purchase_value / x.spend).round(2).reset_index().to_dict("records")}
    (out / "slices_summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str)[:20000])
