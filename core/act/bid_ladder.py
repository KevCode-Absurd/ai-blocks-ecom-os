"""Bid-strategy ladder: highest volume -> cost cap near break-even -> cap steps while volume holds; bid cap only for
sale bursts. Every rung is a ticket with a rollback trigger and goes through validators and the autonomy route.

    rung 1  a proven campaign on highest volume (>= min purchases in 28 days, ROAS >= break-even): move to a cost cap
            at the break-even cost per purchase (average order value / break-even ROAS). Asks the owner: it switches
            the strategy.
    rung 2  on a cost cap and delivering (>= 90% of budget over 7 days) with ROAS >= break-even x headroom: raise the
            cap one step (default 10%) to buy more volume.
            under-delivering (< 50% of budget for 3 days) while still above break-even: the cap is too tight, raise it
            one step. ROAS under break-even: lower it one step.
    sale    a bid cap only for a confirmed sale window, set back to the cost cap when the sale ends.
Rollback trigger on every rung: 3 days under 50% delivery, or 7-day ROAS under break-even -> back to the previous rung.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from core.engine.currency import whole

DEFAULTS = {"min_purchases_28d": 30, "headroom": 1.15, "cap_step_pct": 10, "deliver_ok": 0.9, "deliver_low": 0.5,
            "sale_bid_cap_discount": 0.9}


def _bid(label) -> str:
    s = str(label or "").strip().lower()
    return {"highest volume": "LOWEST_COST_WITHOUT_CAP", "lowest_cost_without_cap": "LOWEST_COST_WITHOUT_CAP",
            "cost per result goal": "COST_CAP", "cost_cap": "COST_CAP", "bid cap": "LOWEST_COST_WITH_BID_CAP",
            "lowest_cost_with_bid_cap": "LOWEST_COST_WITH_BID_CAP"}.get(s, s.upper() or "LOWEST_COST_WITHOUT_CAP")


def live_campaigns(con) -> pd.DataFrame:
    return con.execute("""
        SELECT c.campaign_id, c.campaign_name, try_cast(c.daily_budget AS DOUBLE) daily_budget, c.bid_strategy,
               (SELECT max(try_cast(a.bid_amount AS DOUBLE)) FROM raw.meta_adsets a
                 WHERE a.campaign_id = c.campaign_id AND a.effective_status = 'ACTIVE') bid_amount,
               (SELECT list(a.adset_id) FROM raw.meta_adsets a
                 WHERE a.campaign_id = c.campaign_id AND a.effective_status = 'ACTIVE') adset_ids
        FROM raw.meta_campaigns c WHERE c.effective_status = 'ACTIVE'""").df()


def daily(con, until: date, days: int = 28) -> pd.DataFrame:
    return con.execute("SELECT date, entity_id campaign_id, spend, purchases, purchase_value, is_promo_day "
                       "FROM main.meta_daily_insights WHERE level = 'campaign' AND date > ? AND date <= ?",
                       [str(until - timedelta(days=days)), str(until)]).df()


def _sale_window(calendar: pd.DataFrame | None, today: date):
    if calendar is None or calendar.empty:
        return None
    c = calendar.copy()
    if "status" in c:
        c = c[c.status.astype(str).str.lower().eq("confirmed")]
    c["s"], c["e"] = pd.to_datetime(c.start_date).dt.date, pd.to_datetime(c.end_date).dt.date
    c = c[(c.s <= today + timedelta(days=2)) & (c.e >= today)]
    return None if c.empty else c.iloc[0]


def tickets(con, breakeven_roas: float, today: date, margin_mode: str, calendar: pd.DataFrame | None = None,
            k: dict | None = None, cur: str = "INR") -> list[dict]:
    k = {**DEFAULTS, **(k or {})}
    until = today - timedelta(days=1)
    d = daily(con, until)
    sale = _sale_window(calendar, today)
    out = []
    for c in live_campaigns(con).itertuples():
        x = d[d.campaign_id.astype(str) == str(c.campaign_id)]
        if x.empty or not c.daily_budget:
            continue
        s28, n28, v28 = x.spend.sum(), x.purchases.sum(), x.purchase_value.sum()
        last7 = x[pd.to_datetime(x.date).dt.date > until - timedelta(days=7)]
        last3 = x[pd.to_datetime(x.date).dt.date > until - timedelta(days=3)]
        roas28 = v28 / s28 if s28 else 0
        roas7 = last7.purchase_value.sum() / last7.spend.sum() if last7.spend.sum() else 0
        deliv7 = last7.spend.sum() / (c.daily_budget * 7)
        deliv3 = last3.spend.sum() / (c.daily_budget * 3)
        aov = v28 / n28 if n28 else None
        be_cpa = aov / breakeven_roas if aov else None
        strat = _bid(c.bid_strategy)
        adsets = [str(a) for a in (c.adset_ids if isinstance(c.adset_ids, (list, tuple)) else [])]
        ev = {"margin_mode": margin_mode, "provenance": {"meta": "real"}, "spend": round(s28), "purchases": float(n28),
              "roas_28d": round(roas28, 2), "roas_window": round(roas7, 2), "window_days": 7,
              "breakeven_roas": breakeven_roas, "delivery_7d": round(deliv7, 2), "delivery_3d": round(deliv3, 2),
              "aov": round(aov or 0), "breakeven_cpa": round(be_cpa or 0)}
        base = {"level": "campaign", "entity_id": str(c.campaign_id), "entity_name": c.campaign_name, "action": "bid_strategy",
                "rule": "bid_ladder", "override_allowed": True, "adset_ids": adsets, "evidence": ev, "confidence": "medium",
                "rollback_trigger": "3 days under 50% delivery or 7-day ROAS under break-even: back to the previous strategy"}
        if sale is not None and strat in ("COST_CAP", "LOWEST_COST_WITHOUT_CAP") and be_cpa and roas28 >= breakeven_roas:
            cap = round(be_cpa * k["sale_bid_cap_discount"])
            out.append({**base, "proposed_bid_strategy": "LOWEST_COST_WITH_BID_CAP", "proposed_bid_amount": cap,
                        "switches_strategy": True, "ends_on": str(sale.e),
                        "bid_change_text": f"Bid cap {whole(cap, cur)} for {sale.event_name}",
                        "why": f"Confirmed sale {sale.event_name} ({sale.s} to {sale.e}): a bid cap at 90% of the "
                               f"break-even cost per purchase ({whole(be_cpa, cur)}) buys the cheap sale traffic and stops overpaying. "
                               "Set back to the previous strategy when the sale ends.",
                        "undo_text": "Undo puts the previous strategy back; it is also set back automatically when the sale ends."})
            continue
        if strat == "LOWEST_COST_WITHOUT_CAP":
            if n28 >= k["min_purchases_28d"] and roas28 >= breakeven_roas and be_cpa:
                out.append({**base, "proposed_bid_strategy": "COST_CAP", "proposed_bid_amount": round(be_cpa),
                            "switches_strategy": True, "bid_change_text": f"Move to a cost cap of {whole(be_cpa, cur)}",
                            "why": f"Proven: {n28:.0f} purchases and ROAS {roas28:.2f} over 28 days (break-even "
                                   f"{breakeven_roas:.2f}). A cost cap at the break-even cost per purchase keeps Meta from "
                                   "buying unprofitable sales as the budget grows."})
        elif strat == "COST_CAP" and c.bid_amount:
            cap = float(c.bid_amount)
            step = k["cap_step_pct"]
            if roas7 < breakeven_roas:
                new, why = cap * (1 - step / 100), f"7-day ROAS {roas7:.2f} is under break-even: tighten the cap"
                pct = -step
            elif deliv3 < k["deliver_low"]:
                new, why = cap * (1 + step / 100), f"spending {deliv3:.0%} of budget for 3 days while above break-even: the cap is too tight"
                pct = step
            elif deliv7 >= k["deliver_ok"] and roas7 >= breakeven_roas * k["headroom"]:
                new, why = cap * (1 + step / 100), f"delivering {deliv7:.0%} of budget at ROAS {roas7:.2f}: room to buy more"
                pct = step
            else:
                continue
            out.append({**base, "proposed_bid_strategy": "COST_CAP", "proposed_bid_amount": round(new),
                        "cap_step_pct": pct, "switches_strategy": False,
                        "bid_change_text": f"Move the cost cap from {whole(cap, cur)} to {whole(new, cur)}", "why": why + "."})
    return out
