"""What is running in the account right now: live campaigns with the budgets the owner set, their live ads, and
what each spent recently. Read this before naming a budget or calling an ad live.

    python agents/d2c-meta-media-buyer/skills/account-auditor/scripts/live_state.py clients/brand-01

"Live" means Meta's effective_status is ACTIVE in the latest export (campaigns.csv, adsets.csv, ads.csv), not that it
spent last week. Budgets are the daily budgets set on the campaign (CBO) or ad set (ABO), not average spend.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.workspace import Workspace


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "account-auditor"
    out.mkdir(parents=True, exist_ok=True)
    camps, sets, ads = (ws.meta / f for f in ("campaigns.csv", "adsets.csv", "ads.csv"))
    if not camps.exists():
        return {"status": "BLOCKED", "reason": "meta/campaigns.csv missing"}
    c = pd.read_csv(camps)
    spend_col = next((k for k in c.columns if re.match(r"spend_\d{4}_", k)), None)
    m = re.search(r"(\d{4}_\d{2}_\d{2})$", spend_col or "")
    export_to = m.group(1).replace("_", "-") if m else None
    live = c[c.effective_status.eq("ACTIVE")].copy()
    s = pd.read_csv(sets) if sets.exists() else pd.DataFrame()
    a = pd.read_csv(ads) if ads.exists() else pd.DataFrame()
    daily = ws.meta_table("insights_campaign_daily.csv")
    last7 = {}
    if daily is not None and len(daily):
        daily["date"] = pd.to_datetime(daily.date)
        d7 = daily[daily.date > daily.date.max() - pd.Timedelta(days=7)]
        last7 = (d7.groupby(d7.campaign_id.astype(str)).spend.sum() / 7).round().to_dict()
    rows = []
    for r in live.itertuples():
        cid = str(r.campaign_id)
        cs = s[(s.campaign_id.astype(str) == cid) & s.effective_status.eq("ACTIVE")] if len(s) else s
        ca = a[(a.campaign_id.astype(str) == cid) & a.effective_status.eq("ACTIVE")] if len(a) else a
        budget = r.daily_budget if pd.notna(r.daily_budget) else (cs.daily_budget.sum() if len(cs) and "daily_budget" in cs else None)
        rows.append({
            "campaign": r.campaign_name, "campaign_id": cid, "started": str(r.start_time)[:10],
            "budget_level": r.budget_level, "daily_budget": None if budget is None or pd.isna(budget) else round(float(budget)),
            "bid_strategy": r.bid_strategy, "spend_per_day_last_7_days": last7.get(cid),
            "spend_to_date": round(float(getattr(r, spend_col))) if spend_col and pd.notna(getattr(r, spend_col)) else None,
            "spent_last_7_days": bool(last7.get(cid)),
            "live_ad_sets": int(len(cs)), "live_ads": sorted(ca.ad_name.astype(str).tolist()) if len(ca) else [],
        })
    rows.sort(key=lambda x: -(x["daily_budget"] or 0))
    paused_recent = []
    if len(a) and "updated_time" in a:
        a["upd"] = pd.to_datetime(a.updated_time, errors="coerce", utc=True)
        recent = a[a.effective_status.ne("ACTIVE") & (a.upd >= a.upd.max() - pd.Timedelta(days=30))]
        paused_recent = [{"ad": x.ad_name, "campaign": x.campaign_name, "status": x.effective_status,
                          "changed": str(x.upd)[:10]} for x in recent.sort_values("upd", ascending=False).itertuples()]
    total = sum(x["daily_budget"] or 0 for x in rows)
    result = {"status": "OK", "export_covers_to": export_to,
              "note": "Live = effective_status ACTIVE in the latest export. Daily budget = what is set, not average spend.",
              "live_campaigns": len(rows), "total_daily_budget": total, "campaigns": rows,
              "ads_paused_or_changed_last_30_days": paused_recent}
    (out / "live_state.json").write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), ensure_ascii=False, default=str))
