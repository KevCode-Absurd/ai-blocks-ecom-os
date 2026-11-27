"""Which audiences, funnel stages and ad set settings earned more, after removing seasonality.

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/audience_analysis.py clients/brand-01

Needs meta/adsets.csv (targeting summary) and meta/insights_adset_monthly.csv. Uses the month's gross-profit
ratio from outputs/data-analyst/retro_monthly.csv when present.
Writes outputs/data-analyst/
  adset_audiences.csv     one row per ad set: audience type, funnel stage and settings, as classified here
  audience_effects.csv    every setting x value: spend, ROAS, month-adjusted index with 90% range, gross profit
  audience_by_year.csv    audience type x year, to see whether a pattern still holds
  audience_summary.json   readings and caveats

Audience type (first match wins):
  past_buyers   custom audience of buyers or a customer list, not excluded
  retargeting   website visitors, add to cart, view content, checkout, engagers, video viewers, savers
  lookalike     any lookalike audience
  interest      detailed targeting (interests, behaviours)
  broad         none of the above (age, gender and location only)
  catalogue     ad set promotes a product set (dynamic product ads); kept separate because Meta retargets inside it
Funnel stage: retention (past buyers), BOF (cart, checkout, view content, visitors), MOF (engagers, video,
saves only), TOF (lookalike, interest, broad), catalogue.
With Advantage+ audience on, Meta treats interests and lookalikes as suggestions and may go wider, so those types
are labelled "suggested"; the index still compares what the ad sets earned.

Index: value earned / value expected if each rupee had earned that month's account-wide ROAS. 1.25 = 25% better
than the same months' average. Warm audiences always look better on Meta's claim because many of those people
would have bought anyway; read BOF and retention indexes as an upper bound, not the profit of the spend.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.stats import bh, month_adjusted_index  # noqa: E402
from core.engine.tuning import Tuning  # noqa: E402
from core.engine.workspace import Workspace  # noqa: E402

BUYERS = re.compile(r"purchase|buyer|customer|client list|klaviyo|purchased", re.I)
BOF = re.compile(r"add to cart|atc|initiate|checkout|view content|website visitor|all website|\bwv\b|visitors", re.I)
MOF = re.compile(r"engag|video|view(er)?s? 3|thruplay|saves?|instagram|facebook|follow", re.I)


def split_names(v) -> list[str]:
    if not isinstance(v, str) or not v.strip():
        return []
    return [re.sub(r"\s*\[.*?\]\s*$", "", x).strip() for x in v.split(";") if x.strip()]


def classify(r: dict) -> dict:
    raw = r.get("custom_audiences") if isinstance(r.get("custom_audiences"), str) else ""
    cas = [n for n, x in zip(split_names(raw), [x for x in raw.split(";") if x.strip()])
           if "LOOKALIKE" not in x.upper() and not n.lower().startswith("lookalike")]
    lals = split_names(r.get("lookalike_audiences"))
    dt = r.get("detailed_targeting")
    has_dt = isinstance(dt, str) and dt.strip() != ""
    adv = str(r.get("advantage_audience")) in ("1", "1.0", "True")
    buyers = [c for c in cas if BUYERS.search(c)]
    warm = [c for c in cas if not BUYERS.search(c)]
    if buyers and not warm:
        t, stage = "past_buyers", "retention"
    elif warm or buyers:
        t = "retargeting"
        bof, mof = any(BOF.search(c) for c in warm), any(MOF.search(c) for c in warm)
        stage = "BOF" if bof else ("MOF" if mof else "BOF")
        if bof and mof:
            stage = "MOF+BOF"
    elif lals:
        t, stage = "lookalike", "TOF"
    elif has_dt:
        t, stage = "interest", "TOF"
    else:
        t, stage = "broad", "TOF"
    if adv and t in ("lookalike", "interest"):
        t = f"{t} (suggested)"
    g = str(r.get("genders") or "").lower()
    gender = "women only" if g == "female" else ("men only" if g == "male" else "all genders")
    lal_pct = None
    for name in lals:
        m = re.search(r"(\d+)%(?:\s*to\s*(\d+)%)?", name)
        if m:
            hi = int(m.group(2) or m.group(1))
            lal_pct = max(lal_pct or 0, hi)
    return {"audience_type": t, "funnel_stage": stage, "gender_target": gender,
            "advantage_audience": "on" if adv else "off",
            "lookalike_width": None if lal_pct is None else ("1-2%" if lal_pct <= 2 else ("up to 5%" if lal_pct <= 5 else "up to 10%")),
            "lal_stacked": len(lals) > 1 if lals else None,
            "n_custom_audiences": len(cas), "n_lookalikes": len(lals), "has_interests": has_dt}


def run(path: str) -> dict:
    ws = Workspace(path)
    a = ws.csv("meta/adsets.csv")
    m = ws.csv("meta/insights_adset_monthly.csv")
    if a is None or m is None:
        raise SystemExit("needs meta/adsets.csv and meta/insights_adset_monthly.csv")
    a["adset_id"] = a.adset_id.astype(str)
    m["adset_id"] = m.adset_id.astype(str)
    cls = pd.DataFrame([classify(r) for r in a.to_dict("records")])
    a = pd.concat([a.drop(columns=[c for c in cls.columns if c in a.columns]).reset_index(drop=True), cls], axis=1)
    a["placements"] = a.placements_mode.fillna("unknown").str.replace("_", " ")
    a["dynamic_creative"] = a.is_dynamic_creative.astype(str).str.lower().map({"true": "on", "false": "off"}).fillna("off")
    a["optimisation"] = a.optimization_goal.fillna("unknown").replace({"OFFSITE_CONVERSIONS": "purchases (conversions)", "VALUE": "purchase value"})
    a["age_floor"] = pd.to_numeric(a.age_min, errors="coerce").map(lambda x: "18+" if x <= 18 else ("20-24+" if x < 25 else "25+"))
    a["budget"] = a.budget_level.fillna("unknown")
    a["bid"] = a.bid_strategy.fillna("lowest cost (default)").str.replace("_", " ").str.lower()
    camps = ws.csv("meta/campaigns.csv")
    cat_camps = set(camps.loc[camps.product_catalog_id.notna(), "campaign_id"].astype(str)) if camps is not None and "product_catalog_id" in camps else set()
    has_set = a.product_set_id.notna() if "product_set_id" in a else False
    a["catalogue_ads"] = np.where(a.campaign_id.astype(str).isin(cat_camps) | has_set, "catalogue (DPA)", "own creative")

    rm = ws.csv("outputs/data-analyst/retro_monthly.csv")
    gpr = dict(zip(rm.month, rm.gp_ratio_used)) if rm is not None else {}
    fallback = float(np.nanmean(list(gpr.values()))) if gpr else 0.18
    for c in ("spend", "purchase_value", "purchases", "impressions", "link_clicks"):
        m[c] = pd.to_numeric(m[c], errors="coerce").fillna(0)
    m["gp"] = m.purchase_value * m.month.map(gpr).fillna(fallback) - m.spend
    dims = ["audience_type", "funnel_stage", "catalogue_ads", "gender_target", "advantage_audience", "lookalike_width", "lal_stacked",
            "placements", "dynamic_creative", "optimisation", "age_floor", "budget", "bid"]
    d = m.merge(a[["adset_id"] + dims], on="adset_id", how="left")
    d = d[d.spend > 0]
    out = ws.root / "outputs/data-analyst"
    out.mkdir(parents=True, exist_ok=True)

    spend_by = d.groupby("adset_id").agg(spend=("spend", "sum"), value=("purchase_value", "sum"), purchases=("purchases", "sum"),
                                         gp=("gp", "sum"), first_month=("month", "min"), last_month=("month", "max")).reset_index()
    keep = ["adset_id", "adset_name", "campaign_name", "audience_type", "funnel_stage", "gender_target", "advantage_audience",
            "lookalike_width", "n_custom_audiences", "n_lookalikes", "has_interests", "placements", "dynamic_creative", "optimisation",
            "age_floor", "custom_audiences", "lookalike_audiences", "detailed_targeting"]
    a[keep].merge(spend_by, on="adset_id", how="inner").sort_values("spend", ascending=False).to_csv(out / "adset_audiences.csv", index=False)

    rows = []
    scopes = [("all ad sets", d, dims), ("prospecting only", d[d.funnel_stage == "TOF"], [x for x in dims if x != "funnel_stage"])]
    for scope, base, sdims in scopes:
        total = base.spend.sum()
        for dim in sdims:
            dd = base[base[dim].notna()].copy()
            dd[dim] = dd[dim].astype(str)
            idx = month_adjusted_index(dd, dim, "adset_id", min_units=3)
            if idx.empty:
                continue
            agg = dd.groupby(dim).agg(purchases=("purchases", "sum"), gp=("gp", "sum"), imp=("impressions", "sum"),
                                      clicks=("link_clicks", "sum")).reset_index()
            idx = idx.merge(agg, on=dim)
            for r in idx.to_dict("records"):
                rows.append({"scope": scope, "setting": dim, "value": r[dim], "ad_sets": r["units"], "spend": round(r["spend"]),
                             "spend_share": round(r["spend"] / total, 3), "roas": round(r["roas"], 2),
                             "same_months_roas": round(r["expected_roas"], 2), "index": round(r["index"], 2),
                             "ci90_lo": round(r["ci_lo"], 2), "ci90_hi": round(r["ci_hi"], 2), "p": round(r["p"], 3),
                             "cpa": round(r["spend"] / max(r["purchases"], 1)), "ctr_pct": round(100 * r["clicks"] / max(r["imp"], 1), 2),
                             "cpm": round(1000 * r["spend"] / max(r["imp"], 1)), "gp_after_ads": round(r["gp"]),
                             "gp_per_rupee": round(r["gp"] / r["spend"], 3)})
    eff = pd.DataFrame(rows)
    eff["discovery_fdr10"] = bh(eff.p.values, Tuning(ws.root).get("stats.false_discovery_rate"))
    eff = eff.sort_values(["scope", "setting", "index"], ascending=[True, True, False])
    eff.to_csv(out / "audience_effects.csv", index=False)

    d["year"] = d.month.str[:4]
    by = d.groupby(["audience_type", "year"]).agg(spend=("spend", "sum"), value=("purchase_value", "sum"), purchases=("purchases", "sum"),
                                                  gp=("gp", "sum"), ad_sets=("adset_id", "nunique")).reset_index()
    yr_tot = d.groupby("year").spend.sum()
    by["spend_share_of_year"] = (by.spend / by.year.map(yr_tot)).round(3)
    by["roas"] = (by.value / by.spend).round(2)
    by["cpa"] = (by.spend / by.purchases.clip(lower=1)).round()
    by["gp_per_rupee"] = (by.gp / by.spend).round(3)
    by.to_csv(out / "audience_by_year.csv", index=False)

    def line(dim, scope="all ad sets"):
        t = eff[(eff.setting == dim) & (eff.scope == scope)].sort_values("index", ascending=False)
        return [f"{r.value}: index {r['index']:.2f} ({r.ci90_lo:.2f}-{r.ci90_hi:.2f}), ROAS {r.roas:.2f}, {100 * r.spend_share:.0f}% of spend"
                + (" [firm]" if r.discovery_fdr10 else "") for _, r in t.iterrows()]

    summary = {
        "status": "OK", "ad_sets_with_spend": int(d.adset_id.nunique()), "months": [d.month.min(), d.month.max()],
        "gp_ratio_source": "retro_monthly" if gpr else f"fallback {fallback}",
        "audience_type": line("audience_type"), "funnel_stage": line("funnel_stage"), "gender_target": line("gender_target"),
        "advantage_audience": line("advantage_audience"), "placements": line("placements"), "lookalike_width": line("lookalike_width"),
        "optimisation": line("optimisation"), "dynamic_creative": line("dynamic_creative"), "catalogue_ads": line("catalogue_ads"),
        "prospecting_only": {k: line(k, "prospecting only") for k in ("audience_type", "gender_target", "advantage_audience",
                                                                      "lookalike_width", "catalogue_ads", "dynamic_creative", "placements")},
        "caveats": [
            "Index compares each group with the account's ROAS in the same months, so sale seasons cancel out; it does not remove other differences (budgets, creatives, who ran them).",
            "Retargeting, past buyers and catalogue look better on Meta's claim because many of those people would buy anyway. Treat their index as an upper bound and test with a holdout before moving money there.",
            "With Advantage+ audience on, interests and lookalikes are suggestions; Meta may have delivered more widely.",
            "[firm] = survives the false-discovery check across every setting tested here.",
        ],
    }
    (out / "audience_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, ensure_ascii=False))
