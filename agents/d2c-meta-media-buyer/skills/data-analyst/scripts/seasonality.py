"""When to spend: monthly demand and Meta efficiency by month of year, day-of-week patterns, and how long after spend
the orders come. Everyday (non-sale) days only, so sale windows never pass for seasons.

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/seasonality.py clients/<brand>

How the monthly index works (ratio to the year's own average, then averaged over years):
    for each year with all 12 months, each month's everyday orders per day / that year's everyday orders per day,
    then the mean over those years. 1.15 = a month that sells 15% more per day than an average month, before sales.
Meta's monthly efficiency uses the same method on gross profit per rupee of Meta spend (needs full Meta years).
Guidance per month, from the two indexes:
    scale    demand index >= 1.10 and Meta profit index >= 1.00: buyers are there and Meta converts them cheaply
    defend   demand index <= 0.90 or Meta profit index <= 0.85: hold spend down, protect efficiency
    hold     otherwise
Day of week: the same ratio inside each week (orders, gross profit, Meta spend and ROAS). Lag: correlation between a
day's Meta spend above its 28-day average and store orders 0..7 days later, everyday days only.

Writes outputs/data-analyst/:
    seasonality_monthly.csv    month of year: demand index (orders, sales, gross profit), Meta profit and ROAS index,
                               CPM index, sale days per year, guidance
    seasonality_weekday.csv    day of week: the same indexes
    seasonality_lag.csv        lag in days -> correlation
    seasonality_summary.json   plus plain-English lines for the owner
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.days import daily_frame
from core.engine.workspace import Workspace

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SCALE_DEMAND, DEFEND_DEMAND, DEFEND_META = 1.10, 0.90, 0.85


def ratio_index(d: pd.DataFrame, period: str, value: str, per: str = "days", group: str = "year") -> pd.Series:
    """Mean over groups (years or weeks) of: (value per `per` in each period) / (value per `per` in that group)."""
    t = d.groupby([group, period]).agg(v=(value, "sum"), n=(per, "sum") if per != "days" else (value, "size"))
    t["rate"] = t.v / t.n.replace(0, np.nan)
    whole = d.groupby(group).agg(v=(value, "sum"), n=(per, "sum") if per != "days" else (value, "size"))
    base = (whole.v / whole.n.replace(0, np.nan)).rename("base")
    t = t.join(base, on=group)
    t["idx"] = t.rate / t.base
    return t.groupby(period).idx.mean()


def full_years(d: pd.DataFrame, col: str | None = None) -> list[str]:
    """Years where every month has data (and, for Meta, spend in every month)."""
    x = d if col is None else d[d[col] > 0]
    m = x.groupby("year").month.nunique()
    return m[m == 12].index.tolist()


def lag_table(d: pd.DataFrame, max_lag: int = 7) -> pd.DataFrame:
    s = d.meta_spend - d.meta_spend.rolling(28, min_periods=14).mean()
    o = d.orders - d.orders.rolling(28, min_periods=14).mean()
    rows = []
    for k in range(max_lag + 1):
        later = o.shift(-k)
        keep = (~d.is_sale) & (~d.is_sale.shift(-k).fillna(True).astype(bool)) & s.notna() & later.notna()
        rows.append({"lag_days": k, "corr": round(float(np.corrcoef(s[keep], later[keep])[0, 1]), 3) if keep.sum() > 30 else None,
                     "days_used": int(keep.sum())})
    return pd.DataFrame(rows)


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "data-analyst"
    out.mkdir(parents=True, exist_ok=True)
    g, prov = ws.lines_with_gp()
    if g is None:
        return {"status": "BLOCKED", "reason": "needs order lines", "data_request": "order_lines"}
    meta = ws.meta_table("insights_account_daily.csv")
    d = daily_frame(g, meta, ws.csv("inputs/sales_calendar.csv"))
    d = d[d.index <= pd.to_datetime(g.order_ts).max().normalize()]          # no store days after the export
    has_meta = "meta_spend" in d
    profit_known = prov.margin_mode != "ROAS_MER_FALLBACK"
    ev = d[~d.is_sale].copy()
    years = full_years(d)
    lines: list[str] = []

    # ---- month of year ------------------------------------------------------------------------
    e = ev[ev.year.isin(years)]
    mo = pd.DataFrame({"month": range(1, 13)}).set_index("month")
    mo["demand_orders_idx"] = ratio_index(e, "month", "orders")
    mo["demand_sales_idx"] = ratio_index(e, "month", "sales")
    if profit_known:
        mo["demand_gp_idx"] = ratio_index(e, "month", "gp")
    mo["sale_days_per_year"] = d[d.year.isin(years)].groupby("month").is_sale.sum() / max(len(years), 1)
    meta_years = full_years(d, "meta_spend") if has_meta else []
    if meta_years:
        em = ev[ev.year.isin(meta_years)]
        mo["meta_roas_idx"] = ratio_index(em, "month", "meta_purchase_value", per="meta_spend")
        if profit_known:
            mo["meta_gp_per_rupee_idx"] = ratio_index(em, "month", "gp", per="meta_spend")
        if "meta_impressions" in em:
            mo["cpm_idx"] = ratio_index(em, "month", "meta_spend", per="meta_impressions")
        mo["meta_spend_share"] = em.groupby("month").meta_spend.sum() / em.meta_spend.sum()
    meta_col = "meta_gp_per_rupee_idx" if "meta_gp_per_rupee_idx" in mo else ("meta_roas_idx" if "meta_roas_idx" in mo else None)

    def guide(r):
        m = r.get(meta_col) if meta_col else None
        if r.demand_orders_idx >= SCALE_DEMAND and (m is None or m >= 1.0):
            return "scale"
        if r.demand_orders_idx <= DEFEND_DEMAND or (m is not None and m <= DEFEND_META):
            return "defend"
        return "hold"
    mo["guidance"] = mo.apply(guide, axis=1)
    mo.insert(0, "month_name", MONTHS)
    mo["years_used"] = ",".join(years)
    mo["meta_years_used"] = ",".join(meta_years)
    mo = mo.reset_index()
    mo.to_csv(out / "seasonality_monthly.csv", index=False)
    if years:
        top = mo.sort_values("demand_orders_idx", ascending=False)
        lines.append(f"Busiest everyday months (orders per day, {', '.join(years)}): " + ", ".join(
            f"{r.month_name} {r.demand_orders_idx:.2f}" for r in top.head(3).itertuples()) + "; quietest: " + ", ".join(
            f"{r.month_name} {r.demand_orders_idx:.2f}" for r in top.tail(3).itertuples()) + " (1.00 = an average month).")
        sc = mo[mo.guidance == "scale"].month_name.tolist()
        de = mo[mo.guidance == "defend"].month_name.tolist()
        lines.append(f"Scale in: {', '.join(sc) or 'no month clears both bars'}. Defend efficiency in: {', '.join(de) or 'none'}.")
    else:
        lines.append("Not enough history for a monthly index yet: it needs at least one year with all 12 months.")
    if "cpm_idx" in mo:
        lines.append("Cost per 1,000 views (CPM) moves with the campaign mix as much as the season: cheap video-view campaigns "
                     "pull it down. Read cpm_idx next to the spend share, not alone.")
    if not meta_years and has_meta:
        lines.append("Meta's month-by-month efficiency needs a full calendar year of Meta data; until then guidance uses demand only.")

    # ---- day of week ---------------------------------------------------------------------------
    ev["week"] = ev.index.to_period("W").astype(str)
    full_weeks = ev.groupby("week").weekday.nunique()
    ew = ev[ev.week.isin(full_weeks[full_weeks == 7].index)]
    wd = pd.DataFrame({"weekday": range(7)}).set_index("weekday")
    wd["orders_idx"] = ratio_index(ew, "weekday", "orders", group="week")
    if profit_known:
        wd["gp_idx"] = ratio_index(ew, "weekday", "gp", group="week")
    if has_meta and ew.meta_spend.sum() > 0:
        ewm = ew[ew.meta_spend > 0]
        wd["meta_spend_idx"] = ratio_index(ewm, "weekday", "meta_spend", group="week")
        wd["meta_roas_idx"] = ratio_index(ewm, "weekday", "meta_purchase_value", per="meta_spend", group="week")
    wd.insert(0, "day", DAYS)
    wd = wd.reset_index()
    wd.to_csv(out / "seasonality_weekday.csv", index=False)
    if len(ew):
        b, w = wd.loc[wd.orders_idx.idxmax()], wd.loc[wd.orders_idx.idxmin()]
        txt = f"Best day for orders: {b.day} ({b.orders_idx:.2f}); slowest: {w.day} ({w.orders_idx:.2f})."
        if "meta_roas_idx" in wd:
            rb = wd.loc[wd.meta_roas_idx.idxmax()]
            txt += f" Meta's ROAS is highest on {rb.day} ({rb.meta_roas_idx:.2f}) while spend there is {rb.meta_spend_idx:.2f} of an average day."
        lines.append(txt)

    # ---- spend -> orders lag --------------------------------------------------------------------
    lag = None
    if has_meta and (d.meta_spend > 0).sum() > 60:
        lag = lag_table(d[d.meta_spend.cumsum() > 0])
        lag.to_csv(out / "seasonality_lag.csv", index=False)
        best = lag.dropna().sort_values("corr", ascending=False).iloc[0] if lag["corr"].notna().any() else None
        if best is not None:
            lines.append(f"Extra Meta spend shows up in store orders most on day {int(best.lag_days)} after it (correlation "
                         f"{best['corr']:.2f}). Judge a budget change after {max(int(best.lag_days), 1) + 2} days, not the same day.")

    s = {"status": "OK", "margin_mode": prov.margin_mode, "years_used": years, "meta_years_used": meta_years,
         "evergreen_days": int((~d.is_sale).sum()), "sale_days": int(d.is_sale.sum()),
         "monthly": mo.round(3).to_dict("records"), "weekday": wd.round(3).to_dict("records"),
         "lag": lag.to_dict("records") if lag is not None else None, "owner_lines": lines}
    (out / "seasonality_summary.json").write_text(json.dumps(s, indent=2, default=str), encoding="utf-8")
    return s


if __name__ == "__main__":
    r = run(sys.argv[1])
    print(json.dumps({k: r[k] for k in r if k not in ("monthly", "weekday", "lag")}, indent=2, default=str))
