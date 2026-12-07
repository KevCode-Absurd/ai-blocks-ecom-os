"""Creative DNA in numbers: which ads and creative traits made gross profit, and how fast they wore out.

Per ad: spend, purchases, value, ROAS, estimated GP (product named in the ad/campaign ->
category margin, else store mix), POAS, hook rate (3s plays / impressions), hold rate
(thruplays / 3s plays), CTR, CPM, months live, creative half-life.
Traits come from ad name + copy (format, angle, offer, product). Winners vs losers compare
spend-weighted trait shares between the top and bottom POAS quartiles of ads with real spend.

    python agents/d2c-meta-media-buyer/skills/creative-intel/scripts/creative_stats.py clients/brand-01
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.store_gp import monthly_gp
from core.engine.products import focus_from_name, matchers
from core.engine.workspace import Workspace

TRAITS = {
    "festive": r"diwali|dhanteras|akshaya|navratri|karwa|valentine|mother'?s day|wedding|festive|raksha|onam|christmas|new year",
    "sale_offer": r"\bsale\b|% ?off|discount|eoss|bfcm|black friday|deal|offer|flat \d",
    "gift": r"\bgift",
    "gemstone_story": r"navaratna|navratna|birthstone|gemstone|ruby|emerald|turquoise|sapphire|nine.?gem|zodiac",
    "pearl": r"pearl",
    "lab_grown": r"lgd|lab.?grown",
    "founder": r"founder",
    "ugc_creator": r"ugc|creator|influencer|testimonial|review",
    "new_launch": r"new (?:launch|arrival|collection)|launch",
    "price_or_emi": r"₹|rs\.?\s?\d|price|emi|starting at|under \d",
    "catalog_dpa": r"catalog|catalogue|dpa|all products|dynamic",
    "retargeting": r"\bbof\b|retarget|atc|add to cart|visitors|viewed|remarket",
    "prospecting": r"\btof\b|broad|advantage|asc|prospect|lookalike|lal|interest",
}


def fmt_of(text: str) -> str:
    t = text.lower()
    if re.search(r"catalog|catalogue|dpa|dynamic|all products|collection ad", t):
        return "catalog"
    if "carousel" in t:
        return "carousel"
    if re.search(r"video|reel|ugc|\bvid\b|founder", t):
        return "video"
    if re.search(r"image|static|photo|single|banner|poster", t):
        return "static"
    return "unknown"


def load_ads(ws: Workspace) -> tuple[pd.DataFrame | None, str]:
    d = ws.meta_table("insights_ad_monthly.csv")
    src = "meta/insights_ad_monthly.csv"
    if d is None:
        d = ws.meta_table("insights_ad_monthly_by_age_gender.csv")
        src = "meta/insights_ad_monthly_by_age_gender.csv (summed over age x gender; last 18 months only)"
    if d is None:
        return None, "missing"
    d["ad_id"] = d.ad_id.astype(str)
    if "campaign_id" in d:
        d["campaign_id"] = d.campaign_id.astype(str)
    num = [c for c in ("spend", "purchases", "purchase_value", "impressions", "link_clicks", "add_to_cart", "video_3s", "thruplays") if c in d]
    keys = [c for c in ("ad_id", "month") if c in d]
    names = d.sort_values("month").groupby("ad_id")[[c for c in ("ad_name", "campaign_id", "adset_id", "campaign_name") if c in d]].last()
    return d.groupby(keys, as_index=False)[num].sum().merge(names, on="ad_id", how="left"), src


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "creative-intel"
    out.mkdir(parents=True, exist_ok=True)
    monthly, src = load_ads(ws)
    if monthly is None:
        return {"status": "BLOCKED", "data_request": "meta_insights_monthly"}
    store = monthly_gp(ws)
    c, mt = ws.costs(), ws.margins()
    mix_ratio = float(store.gp.sum() / store.sales.sum()) if store is not None else None
    overhead = float(store.overhead_ratio.mean()) if store is not None else 0.0

    camp = ws.meta_table("insights_campaign_daily.csv")
    if camp is not None and "campaign_name" not in monthly:
        camp["campaign_id"] = camp.campaign_id.astype(str)
        monthly = monthly.merge(camp.groupby("campaign_id").campaign_name.last(), on="campaign_id", how="left")
    cr = ws.meta_table("creatives.csv")
    text_cols = []
    if cr is not None and "ad_id" in cr:
        cr["ad_id"] = cr.ad_id.astype(str)
        text_cols = [col for col in cr.columns if re.search(r"body|primary|title|headline|description|format|object_type|type|cta", col)]
        cr["creative_text"] = cr[text_cols].fillna("").astype(str).agg(" | ".join, axis=1) if text_cols else ""
        monthly = monthly.merge(cr[["ad_id", "creative_text"]].drop_duplicates("ad_id"), on="ad_id", how="left")

    ads = monthly.groupby("ad_id").agg(
        ad_name=("ad_name", "last"), campaign_name=("campaign_name", "last") if "campaign_name" in monthly else ("ad_name", "last"),
        first_month=("month", "min"), last_month=("month", "max"), months_live=("month", "nunique"),
        **{k: (k, "sum") for k in ("spend", "purchases", "purchase_value", "impressions", "link_clicks", "add_to_cart", "video_3s", "thruplays") if k in monthly},
    ).reset_index()
    if "creative_text" in monthly:
        ads = ads.merge(monthly.groupby("ad_id").creative_text.last(), on="ad_id", how="left")
    else:
        ads["creative_text"] = ""
    blob = (ads.ad_name.fillna("") + " | " + ads.campaign_name.fillna("") + " | " + ads.creative_text.fillna("")).str.lower()
    ads["format"] = blob.map(fmt_of)
    for k, rx in TRAITS.items():
        ads[k] = blob.str.contains(rx, regex=True)

    ms = matchers(ws.root)  # the brand's own product types and synonyms (inputs/product_aliases.yaml)

    def ratio(text):
        hit = focus_from_name(text, ms)
        if hit:
            return (mt.margin(hit[0], hit[1]) / (1 + c.tax_pct) - overhead) if mt else None, hit[1]
        return mix_ratio, "mixed"
    rp = blob.map(ratio)
    ads["gp_ratio"] = rp.map(lambda x: x[0])
    ads["product"] = rp.map(lambda x: x[1])
    ads["roas"] = ads.purchase_value / ads.spend.where(ads.spend > 0)
    ads["est_gp"] = ads.purchase_value * ads.gp_ratio
    ads["poas"] = ads.est_gp / ads.spend.where(ads.spend > 0)
    ads["gp_after_ads"] = ads.est_gp - ads.spend
    ads["cpa"] = ads.spend / ads.purchases.where(ads.purchases > 0)
    if "video_3s" in ads:
        ads["hook_rate"] = ads.video_3s / ads.impressions.where(ads.impressions > 0)
        ads["hold_rate"] = ads.thruplays / ads.video_3s.where(ads.video_3s > 0)
    ads["ctr"] = ads.link_clicks / ads.impressions.where(ads.impressions > 0)
    ads["cpm"] = 1000 * ads.spend / ads.impressions.where(ads.impressions > 0)

    # creative half-life: months from launch until monthly CTR is 30% below the first month
    m = monthly.assign(ctr=monthly.link_clicks / monthly.impressions.where(monthly.impressions > 1000)).dropna(subset=["ctr"]).sort_values(["ad_id", "month"])
    hl = {}
    for aid, g in m.groupby("ad_id"):
        if len(g) >= 3:
            first = g.ctr.iloc[0]
            drop = g[g.ctr <= 0.7 * first]
            hl[aid] = (list(g.month).index(drop.month.iloc[0])) if len(drop) else None
    ads["ctr_half_life_months"] = ads.ad_id.map(hl)
    ads.sort_values("spend", ascending=False).to_csv(out / "creative_ads.csv", index=False)

    acct_cpa = ads.spend.sum() / max(ads.purchases.sum(), 1)
    real = ads[ads.spend >= max(1.5 * acct_cpa, 15000)].copy()
    q_hi, q_lo = real.poas.quantile(0.75), real.poas.quantile(0.25)
    win, lose = real[real.poas >= q_hi], real[real.poas <= q_lo]

    def trait_share(df):
        return {k: round(float(df.loc[df[k], "spend"].sum() / df.spend.sum()), 3) if df.spend.sum() else None for k in TRAITS}
    by_fmt = real.groupby("format").agg(ads=("ad_id", "count"), spend=("spend", "sum"), value=("purchase_value", "sum"), gp=("est_gp", "sum"),
                                        hook=("hook_rate", "median") if "hook_rate" in real else ("ctr", "median"),
                                        hold=("hold_rate", "median") if "hold_rate" in real else ("ctr", "median"))
    by_fmt["roas"], by_fmt["poas"] = by_fmt.value / by_fmt.spend, by_fmt.gp / by_fmt.spend
    trait_perf = []
    for k in TRAITS:
        a, b = real[real[k]], real[~real[k]]
        if len(a) >= 3 and a.spend.sum() > 0 and b.spend.sum() > 0:
            trait_perf.append({"trait": k, "ads": int(len(a)), "spend_share": round(float(a.spend.sum() / real.spend.sum()), 3),
                               "poas_with": round(float(a.est_gp.sum() / a.spend.sum()), 3), "poas_without": round(float(b.est_gp.sum() / b.spend.sum()), 3),
                               "roas_with": round(float(a.purchase_value.sum() / a.spend.sum()), 2)})
    launches = ads.groupby("first_month").ad_id.count().rename("new_ads").reset_index()
    cols = ["ad_name", "format", "product", "spend", "purchases", "roas", "poas", "gp_after_ads", "ctr"] + (["hook_rate", "hold_rate"] if "hook_rate" in ads else [])
    s = {
        "status": "OK", "source": src, "creative_text_columns": text_cols, "ads_total": int(len(ads)), "ads_with_real_spend": int(len(real)),
        "real_spend_threshold": round(max(1.5 * acct_cpa, 15000)), "spend_in_top_10_ads_share": round(float(ads.nlargest(10, "spend").spend.sum() / ads.spend.sum()), 3),
        "by_format": by_fmt.round(3).reset_index().to_dict("records"),
        "trait_performance": sorted(trait_perf, key=lambda r: -(r["poas_with"] - r["poas_without"])),
        "winner_trait_share": trait_share(win), "loser_trait_share": trait_share(lose),
        "top_ads_by_gp_after_ads": ads.nlargest(10, "gp_after_ads")[cols].round(3).to_dict("records"),
        "worst_ads_by_gp_after_ads": ads.nsmallest(10, "gp_after_ads")[cols].round(3).to_dict("records"),
        "median_ctr_half_life_months": ads.ctr_half_life_months.median(),
        "new_ads_per_month_last_12": launches.tail(12).to_dict("records"),
    }
    (out / "creative_stats.json").write_text(json.dumps(s, indent=2, default=str), encoding="utf-8")
    return s


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str)[:15000])
