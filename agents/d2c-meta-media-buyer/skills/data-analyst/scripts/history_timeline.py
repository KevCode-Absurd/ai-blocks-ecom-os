"""Account history as one monthly timeline: spend, structure, creative volume, costs, results.

Answers "what changed, and what happened after": live campaigns and ads per month, new ads
launched, spend concentration, CPM / CTR / CPA / ROAS trends, sale months, plus month-on-month
breaks (spend up >30%, ROAS down >25%...).

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/history_timeline.py clients/brand-01
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.workspace import Workspace


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "data-analyst"
    out.mkdir(parents=True, exist_ok=True)
    camp = ws.meta_table("insights_campaign_monthly.csv")
    if camp is None:
        camp = ws.meta_table("insights_campaign_daily.csv")
    acct, src = ws.meta_account_monthly()
    if acct is None or camp is None:
        return {"status": "BLOCKED", "data_request": "meta_insights_monthly"}
    camp["campaign_id"] = camp.campaign_id.astype(str)
    live = camp[camp.spend > 0].groupby("month").campaign_id.nunique().rename("live_campaigns")
    top_share = camp.groupby(["month", "campaign_id"]).spend.sum().groupby("month").apply(lambda s: s.nlargest(1).sum() / s.sum()).rename("top_campaign_share")
    t = acct.set_index("month").join([live, top_share])
    ads = ws.meta_table("insights_ad_monthly.csv")
    if ads is None:
        ads = ws.meta_table("insights_ad_monthly_by_age_gender.csv")
    if ads is not None:
        ads["ad_id"] = ads.ad_id.astype(str)
        a = ads[ads.spend > 0]
        t = t.join(a.groupby("month").ad_id.nunique().rename("live_ads"))
        first = a.groupby("ad_id").month.min().value_counts().rename("new_ads")
        t = t.join(first)
    full = ws.meta_table("insights_account_daily.csv")
    if full is not None and "impressions" in full:
        k = full.groupby("month")[["impressions", "link_clicks"]].sum()
        t = t.join(k)
        t["cpm"] = 1000 * t.spend / t.impressions
        t["ctr"] = t.link_clicks / t.impressions
    t["roas"] = t.purchase_value / t.spend
    t["cpa"] = t.spend / t.purchases
    cal = ws.csv("inputs/business_tracker/sales_calendar.csv")
    if cal is not None:
        ev = {}
        for r in cal.itertuples():
            for m in pd.period_range(r.start[:7], r.end[:7], freq="M").astype(str):
                ev.setdefault(m, []).append(r.event)
        t["events"] = [", ".join(ev.get(m, [])) for m in t.index]
    t = t.sort_index()
    t["spend_mom"] = t.spend.pct_change()
    t["roas_mom"] = t.roas.pct_change()
    t.reset_index().to_csv(out / "timeline.csv", index=False)
    breaks = []
    for m, r in t.iterrows():
        if pd.notna(r.spend_mom) and r.spend_mom > 0.3:
            breaks.append({"month": m, "what": f"spend +{r.spend_mom:.0%}", "roas": round(r.roas, 2), "roas_change": round(r.roas_mom, 3) if pd.notna(r.roas_mom) else None})
        if pd.notna(r.roas_mom) and r.roas_mom < -0.25:
            breaks.append({"month": m, "what": f"ROAS {r.roas_mom:.0%}", "spend_change": round(r.spend_mom, 3) if pd.notna(r.spend_mom) else None})
    cols = [c for c in ("spend", "roas", "cpa", "cpm", "ctr", "live_campaigns", "live_ads", "new_ads", "top_campaign_share", "events") if c in t]
    s = {"status": "OK", "source": src, "months": [t.index.min(), t.index.max()], "breaks": breaks,
         "first_6_months": t.head(6)[cols].round(3).reset_index().to_dict("records"),
         "last_6_months": t.tail(6)[cols].round(3).reset_index().to_dict("records"),
         "yearly": t.assign(year=t.index.str[:4]).groupby("year").agg(spend=("spend", "sum"), value=("purchase_value", "sum"), purchases=("purchases", "sum"))
             .assign(roas=lambda x: x.value / x.spend, cpa=lambda x: x.spend / x.purchases).round(2).reset_index().to_dict("records")}
    if "cpm" in t:
        s["cpm_first_vs_last_6m"] = [round(t.cpm.head(6).mean(), 1), round(t.cpm.tail(6).mean(), 1)]
    (out / "timeline_summary.json").write_text(json.dumps(s, indent=2, default=str), encoding="utf-8")
    return s


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str)[:12000])
