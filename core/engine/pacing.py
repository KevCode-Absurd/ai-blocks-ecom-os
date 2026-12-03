"""Month pacing: turn the month's spend and sales targets into a daily pace, and say early when the month will land
over or under.

    from core.engine import pacing
    pacing.pacing(brand_root)          GET /api/pacing (with the sale playbooks from core/engine/playbooks.py)
    pacing.propose(brand_root)         POST /api/pacing/propose: save the proposals as tickets (dry run, never sent)

Targets, first that has the month:
    inputs/pacing.yaml          months: {"2026-12": {spend: 1800000, revenue: 8000000, profit: 400000}}  (profit = gross
                                profit after ad spend); default: {...} for every month
    the business tracker        raw.biz_targets (planned_total_ad_spend, sales_target), when the brand keeps one
    none                        the average of the last 3 full months, labelled "no target set"

The daily pace: each day of the month gets a weight, and the target is spread by weight.
    weekday weight   that weekday's average spend (or sales) over the last pacing.history_days days of normal (non-sale)
                     days / the average of all normal days
    sale weight      on a sale day in the calendar (core/engine/days.py), the brand's own sale-day average / its normal-day
                     average over the same history; 1.5 (labelled a default) when the history has no sale days
Projected month-end = to date + the last 7 days' run rate per unit of weight x the weight still to come.
Alert when the projection is more than pacing.alert_pct off the target; the proposal is the daily spend that lands it.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import yaml

DEFAULT_SALE_WEIGHT = 1.5
DEFAULTS = {"alert_pct": 10, "history_days": 182, "playbook_horizon_days": 120}
MAX_STEP_PCT = 20   # rules.md R4


def knobs(root: Path | None) -> dict:
    from core.engine.tuning import Tuning  # noqa: PLC0415
    t = Tuning(root)
    return {k: t.get(f"pacing.{k}", v) for k, v in DEFAULTS.items()}


def _ro(root: Path):
    p = Path(root) / "warehouse.duckdb"
    if not p.exists():
        return None
    import duckdb  # noqa: PLC0415
    return duckdb.connect(str(p), read_only=True)


def _q(con, sql: str, args=None) -> pd.DataFrame | None:
    try:
        return con.execute(sql, args or []).df()
    except Exception:  # noqa: BLE001
        return None


def calendar(root: Path) -> pd.DataFrame | None:
    p = Path(root) / "inputs" / "sales_calendar.csv"
    return pd.read_csv(p) if p.exists() else None


def history(root: Path, con=None) -> pd.DataFrame:
    """One row per day: Meta spend (account), store sales and gross profit. Zeros, not gaps."""
    own = con is None
    con = con if con is not None else _ro(root)
    try:
        sp = _q(con, "SELECT date, CAST(sum(spend) AS DOUBLE) spend FROM main.meta_daily_insights WHERE level = 'account' "
                     "GROUP BY date") if con is not None else None
        st = _q(con, "SELECT date, CAST(sum(revenue) AS DOUBLE) revenue, CAST(sum(gross_profit) AS DOUBLE) gp "
                     "FROM safe.orders_daily GROUP BY date") if con is not None else None
        if st is None and con is not None:
            st = _q(con, "SELECT order_date date, CAST(sum(price) AS DOUBLE) revenue, CAST(sum(gross_profit) AS DOUBLE) gp "
                         "FROM main.orders_enriched GROUP BY order_date")
    finally:
        if own and con is not None:
            con.close()
    parts = []
    for df in (sp, st):
        if df is not None and len(df):
            df = df.assign(date=pd.to_datetime(df.date).dt.normalize()).set_index("date")
            parts.append(df)
    if not parts:
        return pd.DataFrame(columns=["spend", "revenue", "gp"])
    h = pd.concat(parts, axis=1, sort=True)
    h = h.reindex(pd.date_range(h.index.min(), h.index.max(), freq="D")).fillna(0)
    for c in ("spend", "revenue", "gp"):
        if c not in h:
            h[c] = 0.0
    return h


def targets(root: Path, month: str, con=None, hist: pd.DataFrame | None = None) -> dict:
    """The month's spend, revenue and profit targets and where they came from."""
    p = Path(root) / "inputs" / "pacing.yaml"
    if p.exists():
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        m = (d.get("months") or {}).get(month) or d.get("default")
        if isinstance(m, dict) and any(m.get(k) for k in ("spend", "revenue", "profit")):
            return {"spend": _f(m.get("spend")), "revenue": _f(m.get("revenue")), "profit": _f(m.get("profit")),
                    "source": "inputs/pacing.yaml", "set": True}
    if con is not None:
        t = _q(con, "SELECT * FROM raw.biz_targets WHERE month = ?", [month])
        if t is not None and len(t):
            r = t.iloc[0]
            sp, rv = _f(r.get("planned_total_ad_spend")), _f(r.get("sales_target"))
            if sp or rv:
                share, note = meta_share(con)
                return {"spend": round(sp * share) if sp and share else sp, "revenue": rv, "profit": None,
                        "spend_all_channels": sp, "meta_share": share,
                        "source": "your business tracker (targets sheet)" + (f"; planned ad spend for all channels x Meta's share {note}" if share else ""),
                        "set": True, "key_event": None if pd.isna(r.get("key_event")) else str(r.get("key_event"))}
    out = {"spend": None, "revenue": None, "profit": None, "source": "no target set: the average of your last 3 full months",
           "set": False}
    if hist is not None and len(hist):
        m0 = pd.Period(month, "M")
        full = hist[(hist.index.to_period("M") < m0) & (hist.index.to_period("M") >= m0 - 3)]
        if len(full):
            mm = full.groupby(full.index.to_period("M"))[["spend", "revenue"]].sum().mean()
            out.update(spend=round(float(mm.spend)), revenue=round(float(mm.revenue)))
    return out


def meta_share(con) -> tuple[float | None, str]:
    """Meta's share of all ad spend over the tracker's latest 3 months that split it, when the tracker has the split."""
    t = _q(con, "SELECT month, try_cast(ads_spend AS DOUBLE) a, try_cast(facebook_spend AS DOUBLE) f FROM raw.biz_monthly_tracker "
                "WHERE try_cast(ads_spend AS DOUBLE) > 0 AND try_cast(facebook_spend AS DOUBLE) > 0 ORDER BY month DESC LIMIT 3")
    if t is None or t.empty:
        return None, ""
    share = float(t.f.sum() / t.a.sum())
    return (round(share, 4), f"({share:.0%} over {t.month.min()} to {t.month.max()})") if 0 < share <= 1 else (None, "")


def _f(x) -> float | None:
    try:
        v = float(x)
        return None if pd.isna(v) or v <= 0 else v
    except (TypeError, ValueError):
        return None


def weights(hist: pd.DataFrame, cal: pd.DataFrame | None, days: pd.DatetimeIndex, col: str, history_days: int,
            until: pd.Timestamp) -> tuple[pd.Series, dict]:
    """A weight per day of `days` for metric `col`, and how it was made."""
    from core.engine.days import day_types  # noqa: PLC0415
    h = hist[(hist.index > until - pd.Timedelta(days=history_days)) & (hist.index <= until)]
    typ = day_types(cal, h.index) if len(h) else pd.Series(dtype=str)
    normal = h[typ.eq("evergreen")] if len(h) else h
    sale = h[typ.ne("evergreen")] if len(h) else h
    base = float(normal[col].mean()) if len(normal) else 0.0
    wd = {i: 1.0 for i in range(7)}
    if base > 0 and len(normal) >= 14:
        by = normal.groupby(normal.index.day_of_week)[col].mean() / base
        wd = {i: round(float(by.get(i, 1.0)), 3) for i in range(7)}
    sale_w, sale_from = DEFAULT_SALE_WEIGHT, "default"
    if base > 0 and len(sale) >= 3:
        sale_w, sale_from = round(float(sale[col].mean()) / base, 3), "your sale days"
    mt = day_types(cal, days)
    w = pd.Series([wd[d.day_of_week] * (sale_w if t != "evergreen" else 1.0) for d, t in zip(days, mt)], index=days)
    return w, {"weekday": wd, "sale_weight": sale_w, "sale_weight_from": sale_from, "normal_days": int(len(normal)),
               "sale_days": int(len(sale)), "base_per_day": round(base), "sale_days_this_month": int(mt.ne("evergreen").sum())}


def pace(hist: pd.DataFrame, cal: pd.DataFrame | None, month: str, until: pd.Timestamp, col: str, target: float | None,
         history_days: int, alert_pct: float) -> dict:
    """The month's daily pace for one metric: rows per day, to date, projection and the alert."""
    m = pd.Period(month, "M")
    days = pd.date_range(m.start_time, m.end_time.normalize(), freq="D")
    w, how = weights(hist, cal, days, col, history_days, until)
    actual = hist[col].reindex(days).fillna(0).where(days <= until)
    done = days <= until
    to_date = float(actual[done].fillna(0).sum())
    w_left = float(w[~done].sum())
    last7 = hist[(hist.index > until - pd.Timedelta(days=7)) & (hist.index <= until)]
    w7 = weights(hist, cal, last7.index, col, history_days, until)[0] if len(last7) else pd.Series(dtype=float)
    rate = float(last7[col].sum()) / float(w7.sum()) if len(last7) and float(w7.sum()) > 0 else 0.0
    projected = to_date + rate * w_left
    rows, cum_t, cum_a, cum_p = [], 0.0, 0.0, to_date
    tw = float(w.sum()) or 1.0
    for d in days:
        cum_t += (target or 0) * w[d] / tw
        if d <= until:
            cum_a += float(actual[d])
        else:
            cum_p += rate * w[d]
        rows.append({"date": str(d.date()), "weight": round(float(w[d]), 3), "pace": round(cum_t) if target else None,
                     "pace_day": round((target or 0) * w[d] / tw) if target else None,
                     "actual": round(float(actual[d])) if d <= until and pd.notna(actual[d]) else None,
                     "cum_actual": round(cum_a) if d <= until else None,
                     "cum_projected": round(cum_p) if d >= until else None})
    pace_to_date = (target or 0) * float(w[done].sum()) / tw if target else None
    gap = projected - target if target else None
    pct = gap / target if target else None
    state = "none" if not target else "over" if pct > alert_pct / 100 else "under" if pct < -alert_pct / 100 else "on_pace"
    need_day = None
    if target and w_left > 0:
        nxt = days[~done][0]
        need_day = max(0.0, (target - to_date) / w_left * float(w[nxt]))
    return {"metric": col, "target": round(target) if target else None, "to_date": round(to_date),
            "pace_to_date": round(pace_to_date) if pace_to_date is not None else None, "projected": round(projected),
            "gap": round(gap) if gap is not None else None, "gap_pct": round(pct, 4) if pct is not None else None,
            "state": state, "days_done": int(done.sum()), "days_left": int((~done).sum()),
            "run_rate_day": round(rate * float(w[~done].mean())) if (~done).any() else None,
            "need_day": round(need_day) if need_day is not None else None, "weights": how, "days": rows}


def proposals(sp: dict, rv: dict, month: str, today: date, sym: str = "₹") -> list[dict]:
    """A spend pace proposal when the month will land over or under (dry run, never sent). sym: the brand's currency symbol."""
    out = []
    if sp["state"] in ("over", "under") and sp["days_left"] and sp["run_rate_day"]:
        now, need = sp["run_rate_day"], sp["need_day"] or 0
        pct = (need - now) / now if now else 0
        capped = max(-MAX_STEP_PCT, min(MAX_STEP_PCT, round(100 * pct)))
        word = "over" if sp["state"] == "over" else "under"
        out.append({"ticket_id": f"T-{today}-P01", "level": "account", "entity_id": "month_pace", "entity_name": f"Spend pace, {month}",
                    "action": "pace_budget", "rule": "pacing", "proposal_only": True, "dry_run": True, "override_allowed": True,
                    "confidence": "medium", "cut_pct": capped,
                    "why": f"At the last 7 days' rate the month ends at {sym}{sp['projected']:,.0f} against a {sym}{sp['target']:,.0f} "
                           f"target ({sp['gap_pct']:+.0%}, {word}). Landing it needs about {sym}{need:,.0f} a day for the next "
                           f"{sp['days_left']} days instead of {sym}{now:,.0f}: change the daily budgets by {capped:+d}%"
                           + (" (one 20% step; the rest needs another step later)" if abs(round(100 * pct)) > MAX_STEP_PCT else "")
                           + "." + (f" Sales are {rv['state'].replace('_', ' ')} ({rv['gap_pct']:+.0%})." if rv.get("gap_pct") is not None else ""),
                    "evidence": {"to_date": sp["to_date"], "target": sp["target"], "projected": sp["projected"],
                                 "days_left": sp["days_left"], "run_rate_day": now, "need_day": round(need)},
                    "rollback_trigger": "Month target changed, or 7-day ROAS under break-even after a raise.",
                    "undo_text": "Set the daily budgets back."})
    return out


def pacing(root: Path, today: date | None = None) -> dict:
    from core.engine import playbooks  # noqa: PLC0415
    root = Path(root)
    k = knobs(root)
    con = _ro(root)
    try:
        hist = history(root, con)
        if hist.empty:
            raise ValueError("No spend or sales days yet. Run the first sync.")
        until = hist.index[hist.spend.gt(0)].max() if hist.spend.gt(0).any() else hist.index.max()
        if today is not None:
            until = min(until, pd.Timestamp(today) - pd.Timedelta(days=1))
        today = (until + pd.Timedelta(days=1)).date()
        month = str(until.to_period("M"))
        tg = targets(root, month, con, hist)
    finally:
        if con is not None:
            con.close()
    cal = calendar(root)
    sp = pace(hist, cal, month, until, "spend", tg["spend"], int(k["history_days"]), float(k["alert_pct"]))
    rv = pace(hist, cal, month, until, "revenue", tg["revenue"], int(k["history_days"]), float(k["alert_pct"]))
    profit = None
    if len(hist):
        hh = hist.assign(profit=hist.gp - hist.spend)
        profit = pace(hh, cal, month, until, "profit", tg.get("profit"), int(k["history_days"]), float(k["alert_pct"]))
        profit.pop("days", None)
    from core.engine.currency import brand_currency, symbol  # noqa: PLC0415
    sym = symbol(brand_currency(root))
    tk = proposals(sp, rv, month, today, sym)
    pb = playbooks.playbooks(root, today, hist, cal, int(k["playbook_horizon_days"]))
    tk += pb.pop("tickets")
    alert = None
    if sp["state"] in ("over", "under"):
        alert = {"kind": sp["state"], "text": f"Spend will land {abs(sp['gap_pct']):.0%} {sp['state']} the month's target "
                                              f"({sym}{sp['projected']:,.0f} vs {sym}{sp['target']:,.0f}).", "ticket_id": "P01" if tk else None}
    elif sp["state"] == "on_pace":
        alert = {"kind": "on_pace", "text": f"Spend is on pace: {sym}{sp['projected']:,.0f} projected vs {sym}{sp['target']:,.0f}."}
    take = (f"{sym}{sp['to_date']:,.0f} spent in {sp['days_done']} days of {pd.Period(month, 'M').strftime('%B %Y')}"
            + (f" against {sym}{sp['pace_to_date']:,.0f} on pace" if sp.get("pace_to_date") is not None else "")
            + (f"; projected {sym}{sp['projected']:,.0f} of {sym}{sp['target']:,.0f}." if sp["target"] else "."))
    return {"month": month, "as_of": str(until.date()), "today": str(today), "targets": tg, "knobs": k, "takeaway": take,
            "spend": sp, "revenue": rv, "profit": profit, "alert": alert, "proposals": tk, "dry_run": True, **pb,
            "method": "Each day's share of the month comes from your own weekday pattern and, on sale days in your calendar, "
                      f"from your sale days against normal days (last {k['history_days']} days). Projection: spend so far "
                      "plus the last 7 days' rate over the days left."}


def propose(root: Path, today: date | None = None) -> dict:
    d = pacing(root, today)
    out = Path(root) / "outputs" / "pacing"
    out.mkdir(parents=True, exist_ok=True)
    p = out / "tickets.json"
    p.write_text(json.dumps(d["proposals"], indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    return {"saved": len(d["proposals"]), "file": f"outputs/pacing/{p.name}", "dry_run": True}
