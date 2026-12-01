"""Replay every past budget, pause and launch decision against what happened next.

    python agents/d2c-meta-media-buyer/skills/decision-planner/scripts/decision_replay.py clients/brand-01

Needs meta/activity_log.csv (Meta keeps ~2 years) and meta/insights_campaign_daily.csv.
Writes outputs/decision-planner/
  replay_events.csv     one row per decision (campaign-day): what changed, 7 days before vs after,
                        the rest of the account over the same days, verdict.
  replay_summary.json   scorecard per action type and per quarter, the costliest calls, and the
                        price of slow pauses.

How each call is judged (deterministic, same bars the agent is held to):
  scale up   held = campaign ROAS after >= 85% of before, after removing the account-wide change;
             paid = marginal ROAS of the added money (extra value / extra spend) >= break-even ROAS.
  cut        right = the money removed was earning below break-even (lost value / saved spend < break-even).
  pause      right = 14-day ROAS before the pause was below break-even; "paused a winner" if above.
             late  = days between the kill rule firing (rules.md R5: spend >= 1.5x target CPA in the
             window and 7-day ROAS below half of break-even) and the pause, and the gross profit lost then.
  launch     first 14 days ROAS and estimated POAS, and whether the campaign ever paid back.
Gross profit is claimed value x the month's gross-profit ratio (category margins in inputs/category_margins.csv) minus spend.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.founder import pack_breakeven  # noqa: E402
from core.engine.tuning import Tuning  # noqa: E402
from core.engine.workspace import Workspace  # noqa: E402

PAUSED = {"Paused", "Inactive", "Campaign Paused", "Adset Paused", "Deleted", "Archived"}


def money(v) -> float | None:
    m = re.search(r"([\d,]+(?:\.\d+)?)", str(v))
    return float(m.group(1).replace(",", "")) if m else None


def load(ws: Workspace):
    log = ws.csv("meta/activity_log.csv")
    daily = ws.csv("meta/insights_campaign_daily.csv")
    if log is None or daily is None:
        raise SystemExit("needs meta/activity_log.csv and meta/insights_campaign_daily.csv")
    log["ts"] = pd.to_datetime(log.datetime_ist)
    log["day"] = log.ts.dt.normalize()
    daily["day"] = pd.to_datetime(daily.date_start)
    daily["campaign_id"] = daily.campaign_id.astype(str)
    log["campaign_id"] = log.campaign_id.astype(str).str.extract(r"(\d{6,})", expand=False)
    camp = log.event_type.str.startswith("Campaign")
    log.loc[camp, "campaign_id"] = log.loc[camp, "object_id"].astype(str).str.extract(r"(\d{6,})", expand=False)
    rm = ws.csv("outputs/data-analyst/retro_monthly.csv")
    gp = dict(zip(rm.month, rm.gp_ratio_used)) if rm is not None else {}
    fallback = float(np.nanmean(list(gp.values()))) if gp else 0.18
    daily["gp_ratio"] = daily.month.map(gp).fillna(fallback)
    daily["gp"] = daily.purchase_value * daily.gp_ratio - daily.spend
    return log, daily, fallback


def window(d: pd.DataFrame, start, end) -> dict:
    w = d[(d.day >= start) & (d.day <= end)]
    s, v, p, g = w.spend.sum(), w.purchase_value.sum(), w.purchases.sum(), w.gp.sum()
    return {"spend": s, "value": v, "purchases": p, "gp": g, "roas": v / s if s > 0 else np.nan}


def run(path: str) -> dict:
    ws = Workspace(path)
    t = Tuning(ws.root)
    W = int(t.get("decisions.replay_window_days"))
    MINCHG = t.get("decisions.replay_min_budget_change_pct") / 100
    HELD = t.get("decisions.replay_held_share")
    KILL_M, KILL_S = t.get("decisions.kill_floor_cpa_multiple"), t.get("decisions.kill_roas_share_of_breakeven")
    out = ws.outputs / "decision-planner"
    out.mkdir(parents=True, exist_ok=True)
    log, daily, gp_ratio = load(ws)
    # founder mode: the founder engine's measured current break-even; otherwise the store's gross-profit ratio
    be_roas = pack_breakeven(ws.root) or 1 / gp_ratio
    brain = ws.brain()
    aov = daily.purchase_value.sum() / max(daily.purchases.sum(), 1)
    target_cpa = brain.get("targets", {}).get("target_cpa") or aov / brain.get("targets", {}).get("target_roas", 3.0)
    by_c = {c: g.sort_values("day") for c, g in daily.groupby("campaign_id")}
    acct = daily.groupby("day")[["spend", "purchase_value", "purchases", "gp"]].sum().reset_index()
    human = log[log.actor_id.astype(str) != "0"]
    D = pd.Timedelta(days=1)
    rows = []

    # Budget changes: net change per campaign per day.
    b = human[human.event_type.isin(["Campaign budget updated", "Ad set budget updated"])].copy()
    b["old"], b["new"] = b.old_value.map(money), b.new_value.map(money)
    b = b.dropna(subset=["old", "new"]).sort_values("ts")
    for (cid, day), g in b.groupby(["campaign_id", "day"]):
        old, new = g.old.iloc[0], g.new.iloc[-1]
        if old <= 0 or abs(new / old - 1) < MINCHG or cid not in by_c:
            continue
        rows.append({"campaign_id": cid, "day": day, "action": "scale_up" if new > old else "cut",
                     "change_pct": round(100 * (new / old - 1)), "old_budget": old, "new_budget": new,
                     "actor": g.actor_name.iloc[-1], "n_edits_that_day": len(g)})
    # Pauses (human).
    # A real pause keeps the campaign off for 24 hours. Meta logs an edit to a live campaign as off-then-on within
    # seconds, so a pause followed by a re-activation inside 24 hours is an edit, not a decision to stop.
    st = log[log.event_type == "Campaign status updated"].sort_values("ts")
    react = st[st.old_value.isin(PAUSED) & (st.new_value == "Active")][["campaign_id", "ts"]]
    p = human[(human.event_type == "Campaign status updated") & (human.old_value == "Active") & human.new_value.isin(PAUSED)]
    on_again = {cid: g.ts.sort_values().tolist() for cid, g in react.groupby("campaign_id")}

    def held_off(cid, ts) -> bool:
        return not any(ts <= t <= ts + D for t in on_again.get(cid, []))
    p = p[[held_off(r.campaign_id, r.ts) for r in p.itertuples()]]
    for r in p.drop_duplicates(["campaign_id", "day"]).itertuples():
        if r.campaign_id in by_c:
            rows.append({"campaign_id": r.campaign_id, "day": r.day, "action": "pause", "actor": r.actor_name})
    # Launches.
    c = log[log.event_type == "Campaign created"]
    for r in c.itertuples():
        if r.campaign_id in by_c:
            rows.append({"campaign_id": r.campaign_id, "day": r.day, "action": "launch", "actor": r.actor_name,
                         "new_budget": money(r.new_value)})

    ev = []
    for r in rows:
        d, day, cid = by_c[r["campaign_id"]], r["day"], r["campaign_id"]
        name = d.campaign_name.iloc[-1]
        pre, post = window(d, day - W * D, day - D), window(d, day + D, day + W * D)
        apre, apost = window(acct, day - W * D, day - D), window(acct, day + D, day + W * D)
        e = {**r, "campaign_name": name, "pre_spend": pre["spend"], "pre_roas": pre["roas"], "post_spend": post["spend"],
             "post_roas": post["roas"], "acct_roas_change": apost["roas"] / apre["roas"] - 1 if apre["roas"] else np.nan}
        if r["action"] in ("scale_up", "cut"):
            ds, dv = post["spend"] - pre["spend"], post["value"] - pre["value"]
            e["marginal_roas"] = dv / ds if abs(ds) > 1000 else np.nan
            adj = (post["roas"] / pre["roas"]) / (1 + e["acct_roas_change"]) if pre["roas"] and pre["roas"] > 0 else np.nan
            e["roas_ratio_adj"] = adj
            e["gp_change_7d"] = post["gp"] - pre["gp"]
            if r["action"] == "scale_up":
                e["held"] = bool(adj >= HELD) if adj == adj else None
                e["paid"] = bool(e["marginal_roas"] >= be_roas) if e["marginal_roas"] == e["marginal_roas"] else None
                e["verdict"] = "paid" if e["paid"] else ("held_but_unprofitable" if e["held"] else "broke")
            else:
                e["verdict"] = "right_cut" if (e["marginal_roas"] == e["marginal_roas"] and e["marginal_roas"] < be_roas) else "cut_a_payer"
        elif r["action"] == "pause":
            pre14 = window(d, day - 14 * D, day - D)
            e["pre14_roas"], e["pre14_spend"], e["pre14_gp"] = pre14["roas"], pre14["spend"], pre14["gp"]
            if pre14["spend"] < 1000:
                e["verdict"] = "idle_already"
            else:
                e["verdict"] = "paused_a_winner" if pre14["roas"] >= be_roas else "right_pause"
                # Late? find the kill-rule day: rolling 7-day spend >= 1.5x target CPA and 7-day ROAS < half break-even.
                h = d[d.day < day].set_index("day")[["spend", "purchase_value", "gp"]].rolling("7D").sum()
                fire = h[(h.spend >= KILL_M * target_cpa) & (h.purchase_value / h.spend < be_roas * KILL_S)]
                # use the start of the final losing run before the pause
                if len(fire):
                    good = h[(h.purchase_value / h.spend.replace(0, np.nan) >= be_roas * KILL_S)]
                    last_good = good.index.max() if len(good) else None
                    run_ = fire[fire.index > last_good] if last_good is not None else fire
                    if len(run_):
                        first = run_.index.min()
                        e["kill_rule_fired"] = first.date().isoformat()
                        e["days_late"] = (day - first).days
                        e["gp_lost_while_late"] = float(d[(d.day > first) & (d.day < day)].gp.sum())
        else:  # launch
            f14 = window(d, day, day + 13 * D)
            life = window(d, d.day.min(), d.day.max())
            e.update({"first14_spend": f14["spend"], "first14_roas": f14["roas"], "first14_gp": f14["gp"],
                      "lifetime_spend": life["spend"], "lifetime_roas": life["roas"], "lifetime_gp": life["gp"],
                      "verdict": "paid_back" if life["gp"] > 0 else ("too_small" if life["spend"] < target_cpa else "never_paid")})
        ev.append(e)
    E = pd.DataFrame(ev)
    E["quarter"] = pd.to_datetime(E.day).dt.to_period("Q").astype(str)
    E["day"] = pd.to_datetime(E.day).dt.date.astype(str)
    E.sort_values("day").to_csv(out / "replay_events.csv", index=False)

    def card(df: pd.DataFrame) -> dict:
        v = df.verdict.value_counts().to_dict()
        o = {"n": int(len(df)), "verdicts": {k: int(x) for k, x in v.items()}}
        if "gp_change_7d" in df and df.gp_change_7d.notna().any():
            o["gp_change_7d_total"] = round(float(df.gp_change_7d.sum()))
        if "marginal_roas" in df and df.marginal_roas.notna().any():
            o["median_marginal_roas"] = round(float(df.marginal_roas.median()), 2)
        if "days_late" in df and df.days_late.notna().any():
            o["median_days_late"] = float(df.days_late.median())
            o["gp_lost_while_late_total"] = round(float(df.gp_lost_while_late.sum()))
        if "first14_roas" in df and df.first14_roas.notna().any():
            o["median_first14_roas"] = round(float(df.first14_roas.median()), 2)
        return o

    scorecard = {a: card(E[E.action == a]) for a in ("scale_up", "cut", "pause", "launch") if (E.action == a).any()}
    by_q = {q: {a: card(g[g.action == a])["verdicts"] for a in g.action.unique()} for q, g in E.groupby("quarter")}
    cols = ["day", "action", "campaign_name", "change_pct", "pre_roas", "post_roas", "marginal_roas", "gp_change_7d", "verdict"]
    su = E[E.action == "scale_up"].dropna(subset=["gp_change_7d"])
    late = E[E.action == "pause"].dropna(subset=["gp_lost_while_late"]) if "gp_lost_while_late" in E else E.iloc[0:0]
    summary = {
        "status": "OK", "breakeven_roas": round(be_roas, 2), "target_cpa_used": round(target_cpa),
        "log_window": [str(log.day.min().date()), str(log.day.max().date())], "decisions": int(len(E)),
        "by_actor": E.actor.value_counts().to_dict(), "scorecard": scorecard, "by_quarter": by_q,
        "worst_scale_ups": su.nsmallest(5, "gp_change_7d")[cols].round(2).astype(str).to_dict("records"),
        "best_scale_ups": su.nlargest(5, "gp_change_7d")[cols].round(2).astype(str).to_dict("records"),
        "latest_pauses": late.nlargest(8, "days_late")[["day", "campaign_name", "kill_rule_fired", "days_late", "gp_lost_while_late"]]
        .round(0).astype(str).to_dict("records") if len(late) else [],
        "paused_winners": E[E.verdict == "paused_a_winner"][["day", "campaign_name", "pre14_roas", "pre14_spend"]]
        .round(2).astype(str).to_dict("records") if "pre14_roas" in E else [],
        "note": "Gross profit uses each month's gross-profit ratio on Meta-claimed value (category margins in inputs/category_margins.csv). 7-day windows; "
                "the account-wide change over the same days is removed from the scale-up ROAS test.",
    }
    (out / "replay_summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


if __name__ == "__main__":
    r = run(sys.argv[1])
    print(json.dumps({k: r[k] for k in ("decisions", "by_actor", "scorecard", "breakeven_roas", "target_cpa_used")}, indent=2, default=str))
