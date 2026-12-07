"""How much can this brand afford to test, and how long does a read take?

- Creative batches: concepts per week the test budget supports if each concept gets
  enough spend to pass the kill floor (1.5x CPA) and a winner gets 3x CPA to confirm.
- Conversion-rate A/B (landing page or offer): visitors per arm to detect a relative lift
  (two-proportion z-test, 95% confidence, 80% power), and days at current traffic.

    python agents/d2c-meta-media-buyer/skills/experiment-manager/scripts/test_plan.py clients/brand-01
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.workspace import Workspace

Z_A, Z_B = 1.96, 0.8416


def n_per_arm(p: float, rel_lift: float) -> int:
    p2 = p * (1 + rel_lift)
    pb = (p + p2) / 2
    return math.ceil(((Z_A * math.sqrt(2 * pb * (1 - pb)) + Z_B * math.sqrt(p * (1 - p) + p2 * (1 - p2))) ** 2) / (p2 - p) ** 2)


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "experiment-manager"
    out.mkdir(parents=True, exist_ok=True)
    d = ws.meta_table("insights_account_daily.csv")
    if d is None:
        return {"status": "BLOCKED", "data_request": "meta_daily"}
    d["date"] = pd.to_datetime(d.date)
    w = d[d.date > d.date.max() - pd.Timedelta(days=90)]
    days = w.date.nunique()
    spend_day, purch_wk = w.spend.sum() / days, 7 * w.purchases.sum() / days
    cpa = w.spend.sum() / max(w.purchases.sum(), 1)
    lpv_day = w.landing_page_views.sum() / days if "landing_page_views" in w else None
    cvr = w.purchases.sum() / w.landing_page_views.sum() if lpv_day else None
    plans = []
    for share in (0.15, 0.20, 0.25):
        weekly_test = spend_day * 7 * share
        plans.append({"test_budget_share": share, "weekly_test_budget": round(weekly_test),
                      "concepts_per_week_to_kill_floor": int(weekly_test // (1.5 * cpa)),
                      "concepts_per_week_to_confirm_winner": int(weekly_test // (3 * cpa))})
    ab = []
    if cvr:
        for lift in (0.1, 0.2, 0.3):
            n = n_per_arm(cvr, lift)
            ab.append({"relative_lift": lift, "visitors_per_arm": n, "days_at_current_meta_traffic": math.ceil(2 * n / lpv_day)})
    res = {"status": "OK", "window_days": int(days), "spend_per_day": round(spend_day), "purchases_per_week": round(purch_wk, 1),
           "cpa": round(cpa), "landing_page_views_per_day": round(lpv_day) if lpv_day else None, "lpv_to_purchase_cvr": cvr,
           "creative_batches": plans, "conversion_ab": ab,
           "rule": "Under 50 purchases a week: batch concepts into one test campaign, kill on leading indicators only for clear losers, "
                   "confirm winners on purchases over 2-4 weeks."}
    (out / "test_plan.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str))
