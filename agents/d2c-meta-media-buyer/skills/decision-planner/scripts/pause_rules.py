"""Baseline pause, hold and scale rules for every live campaign, judged on profit (ROAS against the brand's
break-even ROAS), never on the brand's ROAS target alone. Same rules for every brand; only the knobs move
(decisions.* in tuning.yaml), so an owner can tune them but every account gets the same rigour.

  1. Launch window. A new campaign is not judged on profit until it has run max(launch_grace_days,
     2 x purchase_cycle_days) days, because purchases for a long buying cycle arrive late.
  2. No purchase. At any age, pause when it has spent no_purchase_cpa_multiple x target CPA (3x by default, never
     under the R5 floor of 1.5x) with no purchase at all.
  3. Pause. After the launch window, pause when ROAS over the last pause_window_days days is under the PAUSE BAR:
     the lower of break-even ROAS (x pause_share_of_breakeven) and pause_share_of_account x the account's own ROAS
     over the last account_window_days. An account under break-even is judged against itself (pausing on break-even
     there would pause almost everything, and the money would earn no more elsewhere); an account above break-even
     never pauses a campaign that clears break-even. Chosen 26 Nov 2026 on the walk-forward simulator (core/sim).
  4. Sale hold. Do not pause while a confirmed sale is on or starts within sale_hold_days: sale days lift
     results and the campaign may be needed for them.
  5. Pause on time. Once the rule fires the pause is due within pause_within_days; later is flagged overdue.
  6. Scale. Raise by scale_step_pct (never above rules.md R4) when both the last window and the one before it
     are at or above scale_headroom x break-even.

Every verdict is a soft rule: the owner may override it on a ticket with a reason, which is logged and comes back
as an interview question when the same override repeats. Hard rules in rules.md cannot be overridden.

    python agents/d2c-meta-media-buyer/skills/decision-planner/scripts/pause_rules.py clients/brand-01
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

def _sym() -> str:
    """The brand's currency symbol (core/engine/currency.active); "₹" when the repo is not on the path."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
        from core.engine import currency
        return currency.sym()
    except ImportError:
        return "₹"


DEFAULTS = {"purchase_cycle_days": 7, "launch_grace_days": 14, "pause_window_days": 14, "pause_within_days": 2,
            "sale_hold_days": 3, "scale_step_pct": 20, "scale_headroom": 1.15, "kill_floor_cpa_multiple": 1.5,
            "no_purchase_cpa_multiple": 3.0, "pause_share_of_breakeven": 1.0, "pause_share_of_account": 0.75,
            "account_window_days": 7}


R4_CAP_PCT = 20   # rules.md R4 [hard]: never more than +20% in 48 hours; only the owner can change this


def learned_step(root) -> float | None:
    """The scale step this account's own budget history supports (budget_response.py), when it is firm."""
    import json
    try:
        L = json.loads((Path(root) / "outputs/decision-planner/budget_summary.json").read_text(encoding="utf-8"))["learned"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return float(L["step_pct"]) if L.get("source") == "account" and L.get("firm") else None


def knobs(tuning=None, root=None) -> dict:
    k = dict(DEFAULTS)
    if tuning is not None:
        for key in k:
            k[key] = tuning.get(f"decisions.{key}", k[key])
    ls = learned_step(root) if root is not None else None
    if ls:                                                     # learned from the account, never above R4
        k["scale_step_pct"], k["scale_step_source"] = min(ls, R4_CAP_PCT), "account"
    k["scale_step_pct"] = min(k["scale_step_pct"], R4_CAP_PCT)
    k["launch_days"] = min(45, max(k["launch_grace_days"], 2 * k["purchase_cycle_days"]))
    k["no_purchase_cpa_multiple"] = max(k["no_purchase_cpa_multiple"], k["kill_floor_cpa_multiple"])  # R5 [hard]
    return k


def account_roas(daily: pd.DataFrame, window: int) -> pd.Series:
    """The account's own ROAS over the last `window` days, each day (all campaigns, live or not)."""
    a = daily.groupby(pd.to_datetime(daily.date))[["spend", "purchase_value"]].sum()
    a = a.reindex(pd.date_range(a.index.min(), a.index.max()), fill_value=0)
    s, v = a.spend.rolling(window, min_periods=1).sum(), a.purchase_value.rolling(window, min_periods=1).sum()
    return v / s.where(s > 0)


def pause_bar(k: dict, breakeven_roas: float, acct_roas) -> pd.Series | float:
    """The lower of break-even (x its share) and a share of the account's own ROAS."""
    be = k["pause_share_of_breakeven"] * breakeven_roas
    if isinstance(acct_roas, pd.Series):
        return (k["pause_share_of_account"] * acct_roas).clip(upper=be).fillna(be)
    return be if acct_roas is None or pd.isna(acct_roas) else min(be, k["pause_share_of_account"] * acct_roas)


def sale_state(calendar: pd.DataFrame | None, day: pd.Timestamp, hold_days: int) -> str | None:
    """Name of a confirmed sale that is on `day` or starts within hold_days of it."""
    if calendar is None or calendar.empty:
        return None
    c = calendar
    if "status" in c.columns:
        c = c[c.status.astype(str).str.lower().eq("confirmed")]
    for r in c.itertuples():
        s, e = pd.Timestamp(r.start_date), pd.Timestamp(getattr(r, "end_date", r.start_date))
        if s - pd.Timedelta(days=hold_days) <= day <= e:
            return f"{r.event_name} ({s.date()} to {e.date()})"
    return None


def judge(daily: pd.DataFrame, breakeven_roas: float, target_cpa: float, k: dict, live_ids=None,
          calendar: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per live campaign: verdict (launch_window | pause | hold_for_sale | keep | scale), the numbers behind it,
    the day the pause rule first fired in the current run of losing days, and how many days the pause is overdue."""
    d = daily.copy()
    d["campaign_id"] = d.campaign_id.astype(str)
    d["date"] = pd.to_datetime(d.date)
    end = d.date.max()
    w = int(k["pause_window_days"])
    acct = account_roas(d, int(k["account_window_days"]))
    bars = pause_bar(k, breakeven_roas, acct)
    rows = []
    for cid, g in d.groupby("campaign_id"):
        if live_ids is not None and cid not in live_ids:
            continue
        name = str(g.sort_values("date").campaign_name.iloc[-1]) if "campaign_name" in g else cid
        g = g.groupby("date")[["spend", "purchase_value", "purchases"]].sum()
        g = g.reindex(pd.date_range(g.index.min(), end), fill_value=0)
        first = g.index[g.spend.gt(0)].min() if g.spend.gt(0).any() else None
        if first is None or g.spend.tail(w).sum() <= 0:
            continue
        age = (end - first).days + 1
        roll_s = g.spend.rolling(w, min_periods=1).sum()
        roll_v = g.purchase_value.rolling(w, min_periods=1).sum()
        roll = (roll_v / roll_s.where(roll_s > 0))
        last, prev = roll.iloc[-1], roll.iloc[-1 - w] if len(roll) > w else float("nan")
        spend_w, value_w, buys_life = float(roll_s.iloc[-1]), float(roll_v.iloc[-1]), float(g.purchases.sum())
        bar_now = float(bars.get(end, k["pause_share_of_breakeven"] * breakeven_roas))
        acct_now = acct.get(end)
        row = {"campaign_id": cid, "campaign_name": name,
               "first_spend": first.date().isoformat(), "age_days": age, "window_days": w,
               "spend_window": round(spend_w), "roas_window": round(last, 2) if pd.notna(last) else None,
               "roas_prev_window": round(prev, 2) if pd.notna(prev) else None, "breakeven_roas": breakeven_roas,
               "pause_bar": round(bar_now, 2), "account_roas": round(float(acct_now), 2) if pd.notna(acct_now) else None,
               "lifetime_spend": round(float(g.spend.sum())), "lifetime_purchases": buys_life,
               "fired_on": None, "days_overdue": 0, "sale": None}
        dead = buys_life == 0 and g.spend.sum() >= k["no_purchase_cpa_multiple"] * target_cpa
        if dead:
            row["verdict"] = "pause"
            row["reason"] = f"{_sym()}{g.spend.sum():,.0f} spent with no purchase, past {k['no_purchase_cpa_multiple']}x target CPA."
        elif age < k["launch_days"]:
            row["verdict"] = "launch_window"
            row["reason"] = f"Day {age} of a {k['launch_days']}-day launch window; judged on profit from day {k['launch_days']}."
        elif pd.notna(last) and last < bar_now:
            judged = roll[g.index >= first + pd.Timedelta(days=k["launch_days"] - 1)]
            below = judged.lt(bars.reindex(judged.index).fillna(bar_now))
            streak_start = judged.index[-1]
            for day in reversed(judged.index):
                if not below[day]:
                    break
                streak_start = day
            row["fired_on"] = streak_start.date().isoformat()
            row["days_overdue"] = max(0, (end - streak_start).days - int(k["pause_within_days"]))
            sale = sale_state(calendar, end, int(k["sale_hold_days"]))
            row["sale"] = sale
            row["verdict"] = "hold_for_sale" if sale else "pause"
            which = ("break-even" if bar_now >= k["pause_share_of_breakeven"] * breakeven_roas - 1e-9 else
                     f"{k['pause_share_of_account']}x the account's {k['account_window_days']}-day ROAS {acct_now:.2f}")
            row["reason"] = (f"{w}-day ROAS {last:.2f} is under the pause bar {bar_now:.2f} ({which}; break-even is "
                             f"{breakeven_roas:.2f})"
                             + (f"; held because {sale} is on or close." if sale else f" (below since {row['fired_on']})."))
        elif pd.notna(last) and pd.notna(prev) and min(last, prev) >= k["scale_headroom"] * breakeven_roas:
            row["verdict"] = "scale"
            row["reason"] = (f"{w}-day ROAS {last:.2f} and the {w} days before {prev:.2f} both clear "
                             f"{k['scale_headroom']}x break-even ({k['scale_headroom'] * breakeven_roas:.2f}).")
        else:
            row["verdict"] = "keep"
            row["reason"] = (f"{w}-day ROAS {last:.2f} is at or above the pause bar {bar_now:.2f} (break-even "
                             f"{breakeven_roas:.2f})." if pd.notna(last) else "Not enough days.")
        rows.append(row)
    return pd.DataFrame(rows)


def founder_breakeven(ws_root: Path) -> float | None:
    """A founder-mode brand's current break-even ROAS, measured by the founder engine (core.engine.founder)."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
    try:
        from core.engine.founder import pack_breakeven
    except ImportError:
        return None
    return pack_breakeven(Path(ws_root))


def warehouse_breakeven(ws_root: Path, window_days: int = 90) -> float | None:
    """Rolling 90d (or 60d/all-time) break-even ROAS from real order revenue, COGS and contribution in warehouse.duckdb."""
    db = Path(ws_root) / "warehouse.duckdb"
    if not db.is_file():
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
    try:
        from core.memory.warehouse import open_db
        con = open_db(str(db), read_only=True)
    except Exception:
        return None
    try:
        for days, min_orders in ((int(window_days), 10), (60, 10), (None, 5)):
            where = (
                f"WHERE order_date >= (SELECT max(order_date) - INTERVAL {days} DAY FROM main.orders_enriched)"
                if days is not None else ""
            )
            row = con.execute(
                f"""
                SELECT count(DISTINCT order_id) AS n_orders,
                       COALESCE(sum(net_revenue), 0) AS rev,
                       COALESCE(sum(unit_cogs * COALESCE(quantity, 1)), 0) AS cogs,
                       COALESCE(sum(gross_profit), 0) AS gp
                FROM main.orders_enriched
                {where}
                """
            ).fetchone()
            if not row:
                continue
            n_orders, rev, cogs, gp = int(row[0] or 0), float(row[1] or 0), float(row[2] or 0), float(row[3] or 0)
            if n_orders < min_orders or rev <= 0 or cogs <= 0:
                continue
            contribution = gp if gp > 0 else (rev - cogs)
            if contribution <= 0:
                continue
            be = round(rev / contribution, 2)
            if 1.05 <= be <= 50.0:
                return be
        return None
    except Exception:
        return None
    finally:
        con.close()


def breakeven_for(ws_root: Path, brain: dict) -> float | None:
    be = founder_breakeven(ws_root)   # founder mode: the measured current break-even wins over the pack's estimate
    if be:
        return be
    wbe = warehouse_breakeven(ws_root, window_days=90)   # real 90d/60d COGS & contribution margin from warehouse
    if wbe:
        return wbe
    for rel in ("outputs/decision-planner/replay_summary.json", "outputs/data-analyst/retro_summary.json"):
        p = ws_root / rel
        if p.exists():
            be = json.loads(p.read_text(encoding="utf-8")).get("breakeven_roas")
            if be:
                return float(be)
    return (brain.get("economics") or {}).get("target_roas")


def main(path: str) -> dict:
    root = Path(path)
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
    from core.engine.tuning import Tuning
    from core.engine.workspace import Workspace
    ws = Workspace(path)
    daily = ws.meta_table("insights_campaign_daily.csv")
    if daily is None:
        return {"status": "BLOCKED", "reason": "no campaign daily insights"}
    brain = ws.brain()
    be = breakeven_for(root, brain)
    k = knobs(Tuning(root), root)
    a = daily[pd.to_datetime(daily.date) > pd.to_datetime(daily.date).max() - pd.Timedelta(days=90)]
    cpa = float(a.spend.sum() / max(a.purchases.sum(), 1))
    live = None
    cpath = ws.meta / "campaigns.csv"
    if cpath.exists():
        cm = pd.read_csv(cpath, usecols=["campaign_id", "effective_status"])
        live = set(cm[cm.effective_status.eq("ACTIVE")].campaign_id.astype(str))
    cal = pd.read_csv(root / "inputs/sales_calendar.csv") if (root / "inputs/sales_calendar.csv").exists() else None
    v = judge(daily, be, cpa, k, live, cal)
    out = ws.outputs / "decision-planner"
    out.mkdir(parents=True, exist_ok=True)
    v.to_csv(out / "pause_rules.csv", index=False)
    res = {"status": "OK", "breakeven_roas": be, "knobs": k, "target_cpa": round(cpa),
           "counts": v.verdict.value_counts().to_dict() if len(v) else {}}
    (out / "pause_rules.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(main(sys.argv[1]), indent=2))
