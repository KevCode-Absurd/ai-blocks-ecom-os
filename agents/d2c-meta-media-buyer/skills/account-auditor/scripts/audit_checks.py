"""Account audit checks with rupee impact. Reads data-analyst and creative-intel outputs when present.

    python agents/d2c-meta-media-buyer/skills/account-auditor/scripts/audit_checks.py clients/brand-01
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine import currency
from core.engine.workspace import Workspace

LEARN_CONV_PER_WEEK = 50


def run(path: str) -> dict:
    ws = Workspace(path)
    S = currency.symbol(currency.brand_currency(ws.root))   # the brand's symbol: "₹" for INR, as always
    out = ws.outputs / "account-auditor"
    out.mkdir(parents=True, exist_ok=True)
    brain = ws.brain()
    checks = []
    acct, _ = ws.meta_account_monthly()
    camp = ws.meta_table("insights_campaign_daily.csv")
    if acct is None or camp is None:
        return {"status": "BLOCKED", "data_request": "meta_insights_monthly"}
    camp["campaign_id"] = camp.campaign_id.astype(str)
    last3 = sorted(acct.month.unique())[-4:-1] or sorted(acct.month.unique())[-3:]  # last 3 full months
    a3 = acct[acct.month.isin(last3)]
    spend_m, purch_m = a3.spend.mean(), a3.purchases.mean()
    cpa = spend_m / purch_m if purch_m else None
    weekly_budget = spend_m * 12 / 52
    supported = max(1, math.floor(weekly_budget / (cpa * LEARN_CONV_PER_WEEK))) if cpa else None

    # 1. fragmentation (ad sets live in last 3 months, if structure exists; else campaigns)
    adsets = ws.meta_table("insights_adset_monthly.csv")
    if adsets is not None:
        live_units = adsets[adsets.month.isin(last3) & (adsets.spend > 0)].groupby("month").adset_id.nunique().mean()
        unit = "ad sets"
    else:
        live_units = camp[camp.month.isin(last3) & (camp.spend > 0)].groupby("month").campaign_id.nunique().mean()
        unit = "campaigns (ad-set data not pulled yet)"
    checks.append({"area": "structure", "check": "fragmentation vs learning phase",
                   "finding": f"{live_units:.0f} live {unit} a month vs {supported} the budget can feed with {LEARN_CONV_PER_WEEK} purchases/week each "
                              f"({S}{weekly_budget:,.0f}/week at {S}{cpa:,.0f} CPA)",
                   "severity": "high" if live_units > 3 * supported else "medium" if live_units > supported else "ok",
                   "numbers": {"live_units": live_units, "supported": supported, "weekly_purchases": purch_m * 12 / 52, "cpa": cpa}})

    # 2. concentration and creative volume
    cs = ws.outputs / "creative-intel" / "creative_stats.json"
    if cs.exists():
        c = json.loads(cs.read_text(encoding="utf-8"))
        launches = pd.DataFrame(c.get("new_ads_per_month_last_12", []))
        per_month = launches.new_ads.mean() if len(launches) else None
        checks.append({"area": "creative", "check": "creative volume and concentration",
                       "finding": f"{c['ads_with_real_spend']} of {c['ads_total']} ads ever got ≥{S}{c['real_spend_threshold']:,} spend; "
                                  f"top 10 ads took {c['spend_in_top_10_ads_share']:.0%} of spend; ~{per_month or 0:.0f} new ads a month (last 12)",
                       "severity": "medium", "numbers": {"new_ads_per_month": per_month, "top10_share": c["spend_in_top_10_ads_share"]}})
        if c.get("median_ctr_half_life_months") is not None:
            checks.append({"area": "creative", "check": "fatigue", "finding": f"median ad loses 30% of its CTR after {c['median_ctr_half_life_months']} month(s)",
                           "severity": "info"})

    # 3. wasted spend: campaigns below POAS 1 for a long time, ROAS traps
    rc = ws.outputs / "data-analyst" / "retro_campaigns.csv"
    if rc.exists():
        r = pd.read_csv(rc)
        traps = r[r.last_12m_roas_trap.astype(bool)]
        losers = r[(r.last_12m_spend > 0) & (r.last_12m_poas < 1)]
        checks.append({"area": "budget", "check": "ROAS traps (last 12 months)",
                       "finding": f"{len(traps)} campaigns looked fine on ROAS (≥ target {brain.get('economics', {}).get('target_roas')}) but lost money on gross profit; "
                                  f"{S}{traps.last_12m_spend.sum():,.0f} spend, est. gross profit after ads {S}{traps.last_12m_gp_after_ads.sum():,.0f}",
                       "severity": "high" if len(traps) else "ok", "rupees_per_month": float(-traps.last_12m_gp_after_ads.sum() / 12),
                       "campaigns": traps.sort_values("last_12m_spend", ascending=False).campaign_name.head(8).tolist()})
        checks.append({"area": "budget", "check": "spend below POAS 1 (last 12 months)",
                       "finding": f"{S}{losers.last_12m_spend.sum():,.0f} of {S}{r.last_12m_spend.sum():,.0f} ({losers.last_12m_spend.sum() / max(r.last_12m_spend.sum(), 1):.0%}) "
                                  f"went to campaigns that returned less gross profit than they cost (on Meta's claim)",
                       "severity": "high", "rupees_per_month": float(-losers.last_12m_gp_after_ads.sum() / 12)})

    # 4. zero-purchase ads past the kill floor
    ca = ws.outputs / "creative-intel" / "creative_ads.csv"
    if ca.exists() and cpa:
        ads = pd.read_csv(ca)
        dead = ads[(ads.purchases == 0) & (ads.spend >= 1.5 * cpa)]
        checks.append({"area": "budget", "check": "ads past 1.5x CPA with zero purchases",
                       "finding": f"{len(dead)} ads spent {S}{dead.spend.sum():,.0f} with no purchase after passing 1.5x CPA ({S}{1.5 * cpa:,.0f})",
                       "severity": "medium" if len(dead) else "ok", "rupees": float(dead.spend.sum())})

    # 5. objective fit
    if "objective" in camp:
        o = camp[camp.month.isin(last3)].groupby("objective").spend.sum()
        non_sales = o.drop(labels=[x for x in o.index if "SALES" in str(x).upper() or "CONVERSION" in str(x).upper()], errors="ignore")
        checks.append({"area": "structure", "check": "objective fit", "finding": f"{non_sales.sum() / o.sum():.0%} of last-3-month spend on non-sales objectives "
                       f"({', '.join(map(str, non_sales.index)) or 'none'})", "severity": "medium" if non_sales.sum() / o.sum() > 0.15 else "ok"})

    # 6. slices
    sl = ws.outputs / "data-analyst" / "slices_summary.json"
    if sl.exists():
        s = json.loads(sl.read_text(encoding="utf-8"))
        for name in ("age_gender", "placement"):
            w = s["slices"].get(name, {})
            if isinstance(w, dict) and "last_12m" in w:
                of = w["last_12m"]["over_funded"]
                if of:
                    checks.append({"area": "audience" if name == "age_gender" else "placement", "check": f"over-funded {name} cells (last 12 months)",
                                   "finding": "; ".join(f"{x['cell']}: {x['spend_share']:.0%} of spend, ROAS {x['roas']}" for x in of[:4]), "severity": "medium"})
    sev = {"high": 0, "medium": 1, "info": 2, "ok": 3}
    checks.sort(key=lambda c: (sev.get(c["severity"], 9), -c.get("rupees_per_month", 0)))
    res = {"status": "OK", "window": last3, "monthly_spend": spend_m, "monthly_purchases": purch_m, "cpa": cpa, "checks": checks}
    (out / "audit.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str)[:12000])
