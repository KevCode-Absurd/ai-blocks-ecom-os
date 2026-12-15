"""Candidate Action Tickets from rules, each run through validators.py. The model ranks and words them;
it cannot change the numbers or the validator verdicts.

    python agents/d2c-meta-media-buyer/skills/decision-planner/scripts/build_tickets.py clients/brand-01
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))
from core.engine.workspace import AGENT_DIR, Workspace

spec = importlib.util.spec_from_file_location("validators", AGENT_DIR / "validators.py")
validators = importlib.util.module_from_spec(spec)
sys.modules["validators"] = validators
spec.loader.exec_module(validators)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pause_rules
from core.engine.tuning import Tuning
from core.engine import currency as _cur  # noqa: E402

CUT_STEP = 0.20


def load(ws: Workspace, rel: str):
    p = ws.outputs / rel
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8")) if p.suffix == ".json" else pd.read_csv(p)


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "decision-planner"
    out.mkdir(parents=True, exist_ok=True)
    brain = ws.brain()
    prov = ws.provenance()
    signal = (load(ws, "signal-qa/signal.json") or {}).get("status")
    daily = ws.meta_table("insights_campaign_daily.csv")
    camp = load(ws, "data-analyst/retro_campaigns.csv")
    if daily is None or camp is None:
        return {"status": "BLOCKED", "reason": "run data-analyst first"}
    daily["campaign_id"] = daily.campaign_id.astype(str)
    daily["date"] = pd.to_datetime(daily.date)
    end = daily.date.max()
    last7 = daily[daily.date > end - pd.Timedelta(days=7)]
    spend_7d = last7.groupby("campaign_id").spend.sum() / 7
    # What is live and its set budget come from the campaign export, not from last week's spend: a campaign paused
    # yesterday still spent last week, and average spend is not the budget the owner set.
    cur_budget, active = spend_7d, None
    cpath = ws.meta / "campaigns.csv"
    if cpath.exists():
        cm = pd.read_csv(cpath, usecols=["campaign_id", "effective_status", "daily_budget"])
        cm["campaign_id"] = cm.campaign_id.astype(str)
        cm = cm[cm.effective_status.eq("ACTIVE")].set_index("campaign_id")
        active = set(cm.index)
        cur_budget = cm.daily_budget.fillna(spend_7d.reindex(cm.index)).fillna(0)
    acct_daily = float(cur_budget.sum())
    a = daily[daily.date > end - pd.Timedelta(days=90)]
    target_cpa = float(a.spend.sum() / max(a.purchases.sum(), 1))
    evidence_base = {"margin_mode": prov.margin_mode,
                     "provenance": {"meta": "real", "store_aggregates": "real",
                                    "margins": {"POAS_EXACT": "SKU costs", "POAS_ESTIMATED": "category margins (inputs/category_margins.csv)"}.get(prov.margin_mode, "none: ROAS only")}}  # no order lines
    tickets, n = [], 0
    # The brand's business goal (core/sim/goals.py, clients/<brand>/goal.yaml): what a pause's freed money does, and
    # the order tickets are shown in. Without a goal file the pack default is profit first.
    from core.sim import goals
    from core.sim.engine import load_rules
    goal = goals.load(ws.root)
    money = load_rules(ws.root)["money"]
    freed, eff = money.get("count", "move"), float(money.get("move_efficiency", 0.8))
    last30 = daily[daily.date > end - pd.Timedelta(days=30)]

    def add(t):
        nonlocal n
        n += 1
        t["ticket_id"] = f"T-{date.today().isoformat()}-{n:03d}"
        t["validator"] = validators.run_all(t, brain, signal_status=signal, brand_root=ws.root)
        tickets.append(t)

    ids = active if active is not None else set(cur_budget[cur_budget > 0].index.astype(str))
    live = camp[camp.campaign_id.astype(str).isin(ids)].copy()
    live["cur"] = live.campaign_id.astype(str).map(cur_budget)
    live["spend_7d"] = live.campaign_id.astype(str).map(spend_7d).fillna(0)
    # Baseline pause / hold / scale rules (pause_rules.py): same for every brand, knobs in tuning.yaml decisions.*.
    k = pause_rules.knobs(Tuning(ws.root), ws.root)
    be = pause_rules.breakeven_for(ws.root, brain)
    cal = validators.load_calendar(ws.root)
    verdicts = pause_rules.judge(daily, be, target_cpa, k, set(live.campaign_id.astype(str)), cal) if be else pd.DataFrame()
    verdicts.to_csv(out / "pause_rules.csv", index=False)
    info = live.set_index(live.campaign_id.astype(str))
    for v in (verdicts.itertuples() if len(verdicts) else []):
        if v.verdict not in {"pause", "scale"}:
            continue
        r = info.loc[v.campaign_id]
        ev = {**evidence_base, "spend": v.lifetime_spend, "purchases": v.lifetime_purchases, "target_cpa": target_cpa,
              "roas_window": v.roas_window, "roas_prev_window": v.roas_prev_window, "window_days": v.window_days,
              "breakeven_roas": v.breakeven_roas, "meta_roas_3m": r.last_3m_roas, "poas_3m": r.last_3m_poas,
              "est_gp_after_ads_3m": r.last_3m_gp_after_ads, "age_days": v.age_days}
        base = {"level": "campaign", "entity_id": v.campaign_id, "entity_name": v.campaign_name, "rule": "baseline_pause_rules",
                "override_allowed": True, "current_daily_budget": round(r.cur), "spend_per_day_last_7_days": round(r.spend_7d),
                "evidence": ev}
        if v.verdict == "pause":
            S, V = float(v.spend_window), float(v.roas_window or 0) * float(v.spend_window)   # per window, Meta's claim
            if freed == "move":     # the money goes to the rest of the account at its ROAS x move efficiency
                dV = S * float(v.account_roas or 0) * eff - V
                loss = dV / be
            else:                   # the money is not spent
                dV, loss = -V, S - V / be
            add({**base, "action": "pause", "proposed_daily_budget": 0, "account_daily_spend_after": acct_daily - r.cur,
                 "why": v.reason + (f" Due by {pd.Timestamp(v.fired_on) + pd.Timedelta(days=k['pause_within_days']):%d %b}; "
                                    f"{v.days_overdue} days overdue." if v.days_overdue else ""),
                 "fired_on": v.fired_on, "days_overdue": v.days_overdue,
                 "gp_at_stake_per_month": float(loss * 30 / v.window_days),
                 "revenue_at_stake_per_month": float(dV * 30 / v.window_days), "freed_budget": freed,
                 "rollback_trigger": "Relaunch as a new campaign with fresh creative; do not unpause the same one into a losing week.",
                 "confidence": "medium" if prov.margin_mode == "POAS_EXACT" else "low"})
        else:
            new = round(r.cur * (1 + k["scale_step_pct"] / 100))
            add({**base, "action": "scale", "proposed_daily_budget": new, "account_daily_spend_after": acct_daily - r.cur + new,
                 "why": v.reason + f" Raise {k['scale_step_pct']}% now and again after 48 hours while it holds.",
                 "gp_at_stake_per_month": float((v.roas_window / be - 1) * (new - r.cur) * 30 * 0.7),
                 "revenue_at_stake_per_month": float(v.roas_window * (new - r.cur) * 30 * 0.7),
                 "rollback_trigger": f"If {v.window_days}-day ROAS drops under {k['scale_headroom']}x break-even, stop raising; under break-even, step back.",
                 "confidence": "medium"})

    ads = load(ws, "creative-intel/creative_ads.csv")
    if ads is not None:
        last_month = sorted(daily.month.unique())[-1]
        dead = ads[(ads.purchases == 0) & (ads.spend >= 1.5 * target_cpa) & (ads.last_month == last_month)]
        for r in dead.sort_values("spend", ascending=False).head(5).itertuples():
            add({"action": "pause", "level": "ad", "entity_id": str(r.ad_id), "entity_name": r.ad_name,
                 "evidence": {**evidence_base, "spend": r.spend, "purchases": 0, "target_cpa": target_cpa},
                 "why": f"{_cur.sym()}{r.spend:,.0f} spent with no purchase, past the 1.5x CPA floor ({_cur.sym()}{1.5 * target_cpa:,.0f}).",
                 "gp_at_stake_per_month": float(r.spend / max(r.months_live, 1)), "rollback_trigger": "None needed; relaunch the concept as a new ad if the angle matters.",
                 "confidence": "high"})

    slices = load(ws, "data-analyst/slices_summary.json")
    if slices and isinstance(slices["slices"].get("age_gender"), dict):
        of = slices["slices"]["age_gender"]["last_12m"]["over_funded"]
        if of:
            cells = ", ".join(x["cell"] for x in of)
            add({"action": "launch_test", "level": "account", "entity_id": "age_gender", "entity_name": f"Exclude or cap {cells}",
                 "evidence": {**evidence_base, "cells": of},
                 "why": f"{cells} take {sum(x['spend_share'] for x in of):.0%} of spend but return less than their share.",
                 "test": "Duplicate the main prospecting ad set with these cells excluded; 50/50 budget for 21 days; read cost per purchase and store sales.",
                 "gp_at_stake_per_month": None, "confidence": "low"})

    cs = load(ws, "creative-intel/creative_stats.json")
    if cs and cs.get("new_ads_per_month_last_12"):
        per_m = pd.DataFrame(cs["new_ads_per_month_last_12"]).new_ads.mean()
        add({"action": "refresh_creative", "level": "account", "entity_id": "creative_pipeline", "entity_name": "Creative refresh",
             "evidence": {**evidence_base, "new_ads_per_month": per_m, "top10_share": cs["spend_in_top_10_ads_share"]},
             "why": f"~{per_m:.0f} new ads a month and the top 10 ads take {cs['spend_in_top_10_ads_share']:.0%} of spend; briefs from creative-intel.",
             "gp_at_stake_per_month": None, "confidence": "medium"})

    month = {"revenue": float(last30.purchase_value.sum()), "gross_profit": float(last30.purchase_value.sum() / be - last30.spend.sum()) if be else 0.0}
    for t in tickets:
        t["goal"] = goal["name"]
        t["goal_first"] = goal["priority"][0]
        t["goal_points"] = round(goals.ticket_points(t, goal, month), 3)
    tickets.sort(key=lambda t: -(t.get("goal_points") or 0))
    res = {"status": "OK", "signal_status": signal, "target_cpa_used": target_cpa, "account_daily_spend_now": acct_daily,
           "tickets": tickets, "blocked": sum(t["validator"]["verdict"] == "BLOCK" for t in tickets)}
    (out / "tickets.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    return res


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str)[:12000])
