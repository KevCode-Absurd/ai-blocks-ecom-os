"""One row per calendar day: store orders and gross profit, Meta spend and claims, and the day's type from the sales
calendar. Shared by retro_poas.py (Phase 2) and seasonality.py (Phase 3) so both tag days the same way.

Day types (inputs/sales_calendar.csv, rejected events ignored):
    sale_confirmed   a confirmed sale event covers the day
    sale_draft       only a draft sale event covers it (the owner has not confirmed it yet)
    evergreen        no sale event
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def day_types(calendar: pd.DataFrame | None, days: pd.DatetimeIndex) -> pd.Series:
    out = pd.Series("evergreen", index=days)
    if calendar is None or calendar.empty:
        return out
    cal = calendar.copy()
    if "status" in cal:
        cal = cal[cal.status.astype(str).str.lower() != "rejected"]
    is_sale = cal.get("is_sale", cal.get("event_type", pd.Series("", index=cal.index)).eq("sale"))
    cal = cal[is_sale.astype(str).str.lower().isin(["true", "1", "yes"])]
    # draft first, confirmed second, so a day inside both counts as confirmed (filled on a plain array, one
    # Series at the end: setting a Series slice per event was most of the pacing screen's time)
    vals = out.to_numpy(dtype=object, copy=True)
    for want in ("draft", "confirmed"):
        sub = cal[cal.get("status", "confirmed").astype(str).str.lower().eq(want)]
        for start, end in zip(sub["start_date"], sub["end_date"]):
            inside = (days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))
            vals[np.asarray(inside, dtype=bool)] = f"sale_{want}"
    return pd.Series(vals, index=days, dtype=out.dtype)


def first_orders(lines: pd.DataFrame) -> pd.Series:
    """True on every line of a customer's first order."""
    first = lines.sort_values("order_ts").groupby("customer_id").order_id.first()
    return lines.order_id.eq(lines.customer_id.map(first))


def daily_frame(lines: pd.DataFrame, meta: pd.DataFrame | None, calendar: pd.DataFrame | None) -> pd.DataFrame:
    """Store and Meta side by side per day. `lines` carry gross_profit (workspace.lines_with_gp); `meta` is
    insights_account_daily normalised (date, spend, purchases, purchase_value, optional impressions). Days with no
    orders or no spend are zeros, not gaps."""
    g = lines.copy()
    g["day"] = pd.to_datetime(g.order_ts).dt.normalize()
    if getattr(g.day.dt, "tz", None) is not None:
        g["day"] = g.day.dt.tz_localize(None)
    g["list_value"] = g.price + g.get("discount", 0)
    sd = g.groupby("day").agg(sales=("price", "sum"), list_value=("list_value", "sum"), orders=("order_id", "nunique"),
                              gp=("gross_profit", "sum"), gift_cost=("gift_cost", "sum") if "gift_cost" in g else ("price", "size"))
    if "gift_cost" not in g:
        sd["gift_cost"] = 0.0
    if "customer_id" in g and g.customer_id.notna().mean() > 0.9:
        new = g[first_orders(g)]
        sd = sd.join(new.groupby("day").agg(new_customers=("customer_id", "nunique"), new_sales=("price", "sum"),
                                            new_gp=("gross_profit", "sum")))
    start, end = sd.index.min(), sd.index.max()
    md = None
    if meta is not None and len(meta):
        m = meta.assign(day=pd.to_datetime(meta.date).dt.normalize())
        cols = [c for c in ("spend", "purchases", "purchase_value", "impressions", "link_clicks") if c in m]
        md = m.groupby("day")[cols].sum().rename(columns=lambda c: f"meta_{c}")
        start, end = min(start, md.index.min()), max(end, md.index.max())
    days = pd.date_range(start, end, freq="D")
    d = pd.DataFrame(index=days).join(sd)
    if md is not None:
        d = d.join(md)
    d = d.fillna(0)
    d["day_type"] = day_types(calendar, days)
    d["is_sale"] = d.day_type.ne("evergreen")
    d["year"] = d.index.strftime("%Y")
    d["month"] = d.index.month
    d["weekday"] = d.index.day_of_week
    return d
