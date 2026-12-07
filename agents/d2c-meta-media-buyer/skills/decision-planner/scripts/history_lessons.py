"""Long-term memory from the account's own past: what was decided, what happened next, what it cost.

1. Scale events: budget raises from the activity log, or (if the log is thin) 7-day spend jumps of
   40%+ in campaign data. Compare 14 days before vs after: spend, ROAS, CPA.
2. Slow kills: campaigns that stayed below POAS 1 for 3+ months. Counterfactual: gross profit
   saved if each had been cut after its 2nd losing month.
3. Sale windows: spend per day and ROAS during each sale vs the 14 days before and after.
Lessons are numbers, not opinions; decision-planner turns them into rules and tickets.

    python agents/d2c-meta-media-buyer/skills/decision-planner/scripts/history_lessons.py clients/brand-01
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.workspace import Workspace

JUMP = 0.40
WIN = 14


def window(d: pd.DataFrame, start, end) -> dict:
    w = d[(d.date >= start) & (d.date < end)]
    sp, val, pur = w.spend.sum(), w.purchase_value.sum(), w.purchases.sum()
    days = max((end - start).days, 1)
    return {"spend_per_day": sp / days, "roas": val / sp if sp else None, "cpa": sp / pur if pur else None, "purchases": pur}


def scale_events(ws: Workspace, daily: pd.DataFrame) -> list[dict]:
    events = []
    log = ws.meta_table("activity_log.csv")
    if log is not None and len(log):
        text = log.fillna("").astype(str).agg(" ".join, axis=1).str.lower()
        b = log[text.str.contains("budget")].copy()
        tcol = next((c for c in b.columns if re.search(r"time|date", c)), None)
        idcol = next((c for c in b.columns if re.search(r"object_id|campaign_id|adset_id|entity_id", c)), None)
        if tcol and len(b):
            b["date"] = pd.to_datetime(b[tcol], errors="coerce", utc=True).dt.tz_localize(None).dt.normalize()
            for r in b.dropna(subset=["date"]).itertuples():
                events.append({"date": r.date, "source": "activity_log", "entity": getattr(r, idcol) if idcol else None,
                               "detail": " ".join(str(getattr(r, c)) for c in b.columns if re.search(r"extra|old|new|value|name|event", c))[:200]})
    if len(events) < 5:  # fall back to spend steps per campaign
        for cid, g in daily.groupby("campaign_id"):
            s = g.set_index("date").spend.asfreq("D", fill_value=0)
            r7 = s.rolling(7).mean()
            prev = r7.shift(7)
            jumps = r7[(prev > 1500) & (r7 / prev - 1 > JUMP)]
            last = None
            for dt_ in jumps.index:
                if last is None or (dt_ - last).days > 21:
                    events.append({"date": dt_ - pd.Timedelta(days=6), "source": "spend_step", "entity": cid,
                                   "detail": f"7-day spend {prev[dt_]:,.0f} -> {r7[dt_]:,.0f}/day"})
                    last = dt_
    out = []
    for e in events:
        g = daily if e["entity"] is None else daily[daily.campaign_id == str(e["entity"])]
        if g.empty:
            g = daily
        before = window(g, e["date"] - pd.Timedelta(days=WIN), e["date"])
        after = window(g, e["date"], e["date"] + pd.Timedelta(days=WIN))
        if not before["roas"] or not after["roas"]:
            continue
        name = g.campaign_name.dropna().iloc[-1] if "campaign_name" in g and g.campaign_name.notna().any() else ""
        out.append({**e, "date": str(e["date"].date()), "campaign": name, "before": before, "after": after,
                    "roas_change": after["roas"] / before["roas"] - 1,
                    "spend_change": after["spend_per_day"] / before["spend_per_day"] - 1 if before["spend_per_day"] else None})
    return out


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "decision-planner"
    out.mkdir(parents=True, exist_ok=True)
    daily = ws.meta_table("insights_campaign_daily.csv")
    if daily is None:
        return {"status": "BLOCKED", "data_request": "meta_daily"}
    daily["campaign_id"] = daily.campaign_id.astype(str)
    daily["date"] = pd.to_datetime(daily.date)
    lessons = []

    se = scale_events(ws, daily)
    if se:
        df = pd.DataFrame(se)
        big = df[df.spend_change > 0.3]
        held = big[big.roas_change > -0.1]
        lessons.append({"lesson": "scaling", "events": int(len(big)),
                        "held_roas_share": float(len(held) / len(big)) if len(big) else None,
                        "median_roas_change_after_scale": float(big.roas_change.median()) if len(big) else None,
                        "median_spend_change": float(big.spend_change.median()) if len(big) else None,
                        "examples": big.sort_values("spend_change", ascending=False).head(8)[["date", "campaign", "detail", "spend_change", "roas_change"]].round(3).to_dict("records")})
        df.to_csv(out / "scale_events.csv", index=False)

    rc = ws.outputs / "data-analyst" / "retro_campaigns.csv"
    rm = ws.outputs / "data-analyst" / "retro_monthly.csv"
    if rc.exists() and rm.exists():
        camp = pd.read_csv(rc)
        ratio = pd.read_csv(rm).set_index("month").gp_ratio_used
        cm = daily.groupby(["campaign_id", "month"], as_index=False)[["spend", "purchase_value"]].sum()
        saved_rows = []
        for r in camp.itertuples():
            g = cm[cm.campaign_id == str(r.campaign_id)].sort_values("month")
            if g.empty:
                continue
            if r.margin_basis.endswith("margin") and r.lifetime_value:
                cratio = r.lifetime_est_gp / r.lifetime_value
                g = g.assign(gp=g.purchase_value * cratio)
            else:
                g = g.assign(gp=g.purchase_value * g.month.map(ratio).fillna(ratio.mean()))
            g = g.assign(after=g.gp - g.spend, losing=lambda x: x.gp < x.spend)
            run_len, cut_at = 0, None
            for i, row in enumerate(g.itertuples()):
                run_len = run_len + 1 if row.losing else 0
                if run_len == 2 and cut_at is None:
                    cut_at = i + 1
            if cut_at is not None and (g.losing.sum() >= 3):
                tail = g.iloc[cut_at:]
                saved = -tail.loc[tail.after < 0, "after"].sum()
                if saved > 0:
                    saved_rows.append({"campaign": r.campaign_name, "focus": r.focus, "losing_months": int(g.losing.sum()),
                                       "months_after_cut_point": int(len(tail)), "spend_after_cut_point": float(tail.spend.sum()),
                                       "gp_saved_if_cut": float(saved)})
        sv = pd.DataFrame(saved_rows).sort_values("gp_saved_if_cut", ascending=False) if saved_rows else pd.DataFrame()
        sv.to_csv(out / "slow_kills.csv", index=False)
        lessons.append({"lesson": "slow kills", "campaigns": int(len(sv)), "gp_saved_if_cut_after_2_losing_months": float(sv.gp_saved_if_cut.sum()) if len(sv) else 0,
                        "examples": sv.head(8).round(0).to_dict("records")})

    cal = ws.csv("inputs/business_tracker/sales_calendar.csv")
    acct = ws.meta_table("insights_account_daily.csv")
    if cal is not None and acct is not None:
        acct["date"] = pd.to_datetime(acct.date)
        rows = []
        for e in cal.itertuples():
            s, en = pd.Timestamp(e.start), pd.Timestamp(e.end) + pd.Timedelta(days=1)
            if s < acct.date.min() or en > acct.date.max() + pd.Timedelta(days=1):
                continue
            rows.append({"event": f"{e.event} {e.year}", "type": e.type, "during": window(acct, s, en),
                         "before": window(acct, s - pd.Timedelta(days=WIN), s), "after": window(acct, en, en + pd.Timedelta(days=WIN))})
        for r in rows:
            r["spend_lift"] = r["during"]["spend_per_day"] / r["before"]["spend_per_day"] - 1 if r["before"]["spend_per_day"] else None
            r["roas_lift"] = (r["during"]["roas"] / r["before"]["roas"] - 1) if r["during"]["roas"] and r["before"]["roas"] else None
            r["post_sale_roas_vs_before"] = (r["after"]["roas"] / r["before"]["roas"] - 1) if r["after"]["roas"] and r["before"]["roas"] else None
        lessons.append({"lesson": "sale windows", "events": rows})
    res = {"status": "OK", "lessons": lessons}
    (out / "lessons.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str)[:12000])
