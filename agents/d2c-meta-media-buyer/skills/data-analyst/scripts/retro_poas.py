"""Profit read-out by day: sale days vs everyday days, new vs repeat customers, Meta's claim vs the store.

Builds on retro_attribution.py (months and campaigns). This one works per day, so a sale window is measured on its
own days, not smeared across the month.

    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/retro_poas.py clients/<brand>

Needs real order lines (with a customer id) and Meta daily spend. Every table names its margin tier.

Day types (from inputs/sales_calendar.csv, rejected events ignored):
    sale_confirmed   a confirmed sale event covers the day
    sale_draft       only a draft sale event covers it (the owner has not confirmed it yet)
    evergreen        no sale event

Writes outputs/data-analyst/:
    poas_by_day_type.csv      year x day type: sales, gross profit, Meta spend and claim, profit after Meta
    poas_new_vs_repeat.csv    year: new and repeat customers, sales and profit, Meta cost per new customer,
                              profit a new customer brings in 365 days
    poas_meta_vs_store.csv    year: what Meta claims against what the store recorded
    poas_summary.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.days import day_types, first_orders
from core.engine.workspace import Workspace


def run(path: str) -> dict:
    ws = Workspace(path)
    out = ws.outputs / "data-analyst"
    out.mkdir(parents=True, exist_ok=True)
    g, prov = ws.lines_with_gp()
    meta = ws.meta_table("insights_account_daily.csv")
    if g is None or prov.orders != "real":
        return {"status": "BLOCKED", "reason": "needs real order lines", "data_request": "order_lines"}
    if meta is None:
        return {"status": "BLOCKED", "reason": "needs Meta daily spend", "data_request": "meta_insights_daily"}
    mode = prov.margin_mode
    profit_known = mode != "ROAS_MER_FALLBACK"
    g = g.copy()
    g["day"] = pd.to_datetime(g.order_ts).dt.normalize()
    has_customer = g.customer_id.notna().mean() > 0.9
    if has_customer:
        g["is_new"] = first_orders(g)

    # ---- one row per day --------------------------------------------------------------------
    meta["day"] = pd.to_datetime(meta.date).dt.normalize()
    md = meta.groupby("day")[["spend", "purchases", "purchase_value"]].sum()
    agg = {"sales": ("price", "sum"), "list_value": ("list_value", "sum"), "orders": ("order_id", "nunique"),
           "gp": ("gross_profit", "sum"), "gift_cost": ("gift_cost", "sum")}
    g["list_value"] = g.price + g.get("discount", 0)
    sd = g.groupby("day").agg(**agg)
    if has_customer:
        sd = sd.join(g[g.is_new].groupby("day").agg(new_customers=("customer_id", "nunique"), new_sales=("price", "sum"),
                                                     new_gp=("gross_profit", "sum")))
    days = pd.date_range(min(sd.index.min(), md.index.min()), max(sd.index.max(), md.index.max()), freq="D")
    d = pd.DataFrame(index=days).join(sd).join(md.rename(columns=lambda c: f"meta_{c}")).fillna(0)
    d["day_type"] = day_types(ws.csv("inputs/sales_calendar.csv"), days)
    d["year"] = d.index.strftime("%Y")
    meta_start = md.index.min()
    d = d[d.index >= meta_start]           # compare only days where Meta spend is known

    # ---- sale days vs everyday days ----------------------------------------------------------
    t = d.groupby(["year", "day_type"]).agg(days=("sales", "size"), sales=("sales", "sum"), list_value=("list_value", "sum"),
                                             orders=("orders", "sum"), gp=("gp", "sum"), gift_cost=("gift_cost", "sum"),
                                             meta_spend=("meta_spend", "sum"), meta_value=("meta_purchase_value", "sum"))
    t["discount_pct"] = 100 * (1 - t.sales / t.list_value)
    t["gp_margin"] = t.gp / t.sales
    t["orders_per_day"] = t.orders / t.days
    t["meta_spend_per_day"] = t.meta_spend / t.days
    t["meta_roas"] = t.meta_value / t.meta_spend
    t["gp_per_meta_rupee"] = t.gp / t.meta_spend
    t["gp_after_meta"] = t.gp - t.meta_spend
    t["gp_after_meta_per_day"] = t.gp_after_meta / t.days
    t["margin_mode"] = mode
    if not profit_known:
        t[["gp", "gift_cost", "gp_margin", "gp_per_meta_rupee", "gp_after_meta", "gp_after_meta_per_day"]] = float("nan")
    t = t.reset_index()
    t.to_csv(out / "poas_by_day_type.csv", index=False)

    # ---- new vs repeat ----------------------------------------------------------------------
    nr = pd.DataFrame()
    if has_customer:
        g["year"] = g.order_ts.dt.strftime("%Y")
        by = g.groupby("year")
        nr = pd.DataFrame({
            "new_customers": g[g.is_new].groupby("year").customer_id.nunique(),
            "repeat_orders": g[~g.is_new].groupby("year").order_id.nunique(),
            "new_sales": g[g.is_new].groupby("year").price.sum(), "repeat_sales": g[~g.is_new].groupby("year").price.sum(),
            "new_gp": g[g.is_new].groupby("year").gross_profit.sum(), "repeat_gp": g[~g.is_new].groupby("year").gross_profit.sum(),
            "sales": by.price.sum(), "gp": by.gross_profit.sum(),
        }).fillna(0)
        nr["repeat_share_of_sales"] = nr.repeat_sales / nr.sales
        nr["meta_spend"] = d.groupby("year").meta_spend.sum().reindex(nr.index).fillna(0)
        nr["new_customers_on_meta_days"] = d.groupby("year").new_customers.sum().reindex(nr.index)
        nr["meta_spend_per_new_customer"] = (nr.meta_spend / nr.new_customers_on_meta_days).where(nr.meta_spend > 0)
        nr["first_order_gp_per_new_customer"] = nr.new_gp / nr.new_customers
        # profit a customer brings in their first 365 days, for customers whose 365 days are over
        first_day = g.groupby("customer_id").day.min()
        g["since_first"] = (g.day - g.customer_id.map(first_day)).dt.days
        done = first_day[first_day <= g.day.max() - pd.Timedelta(days=365)]
        y365 = g[g.customer_id.isin(done.index) & (g.since_first < 365)].groupby("customer_id").gross_profit.sum()
        cohort = done.dt.strftime("%Y")
        nr["gp_365d_per_new_customer"] = y365.groupby(cohort.reindex(y365.index)).mean().reindex(nr.index)
        nr["cohort_365d_complete_share"] = (cohort.value_counts() / g[g.is_new].groupby("year").customer_id.nunique()).reindex(nr.index)
        nr["history_note"] = ""
        nr.loc[nr.index.min(), "history_note"] = "first year of order history: some 'new' customers bought before it"
        nr["margin_mode"] = mode
        if not profit_known:
            nr[[c for c in nr.columns if "gp" in c]] = float("nan")
        nr = nr.reset_index(names="year")
        nr.to_csv(out / "poas_new_vs_repeat.csv", index=False)

    # ---- Meta's claim vs the store ------------------------------------------------------------
    ms = d.groupby("year").agg(store_orders=("orders", "sum"), store_sales=("sales", "sum"), store_gp=("gp", "sum"),
                               meta_purchases=("meta_purchases", "sum"), meta_value=("meta_purchase_value", "sum"),
                               meta_spend=("meta_spend", "sum"))
    ms["meta_claims_share_of_orders"] = ms.meta_purchases / ms.store_orders
    ms["meta_claims_share_of_sales"] = ms.meta_value / ms.store_sales
    ms["store_gp_margin"] = ms.store_gp / ms.store_sales
    ms["breakeven_roas"] = 1 / ms.store_gp_margin
    ms["meta_roas"] = ms.meta_value / ms.meta_spend
    ms["poas_on_meta_claim"] = ms.meta_value * ms.store_gp_margin / ms.meta_spend     # floor: Meta's own claim
    ms["poas_if_meta_drove_all"] = ms.store_gp / ms.meta_spend                       # ceiling: every store sale
    tracker = ws.csv("inputs/business_tracker/monthly_tracker.csv")
    if tracker is not None and "google_spend" in tracker:
        gs = tracker.assign(year=tracker.month.astype(str).str[:4]).groupby("year").google_spend.sum(min_count=1)
        ms["google_spend"] = gs.reindex(ms.index)
        ms["gp_after_meta_and_google"] = ms.store_gp - ms.meta_spend - ms.google_spend   # blank when Google spend is unknown
    ms["margin_mode"] = mode
    if not profit_known:
        ms[[c for c in ms.columns if "gp" in c or "poas" in c or "breakeven" in c]] = float("nan")
    ms = ms.reset_index()
    ms.to_csv(out / "poas_meta_vs_store.csv", index=False)

    # ---- summary ---------------------------------------------------------------------------
    whole = d.groupby("day_type").agg(days=("sales", "size"), sales=("sales", "sum"), gp=("gp", "sum"),
                                      meta_spend=("meta_spend", "sum"), meta_value=("meta_purchase_value", "sum"),
                                      list_value=("list_value", "sum"))
    whole["gp_margin"] = whole.gp / whole.sales
    whole["discount_pct"] = 100 * (1 - whole.sales / whole.list_value)
    whole["gp_per_meta_rupee"] = whole.gp / whole.meta_spend
    whole["gp_after_meta_per_day"] = (whole.gp - whole.meta_spend) / whole.days
    if not profit_known:
        whole[["gp", "gp_margin", "gp_per_meta_rupee", "gp_after_meta_per_day"]] = float("nan")
    s = {"status": "OK", "margin_mode": mode, "window": [f"{d.index.min():%Y-%m-%d}", f"{d.index.max():%Y-%m-%d}"],
         "notes": prov.notes, "by_day_type": whole.round(3).reset_index().to_dict("records"),
         "meta_vs_store": ms.round(3).to_dict("records")}
    if len(nr):
        s["new_vs_repeat"] = nr.round(2).to_dict("records")
    (out / "poas_summary.json").write_text(json.dumps(s, indent=2, default=str), encoding="utf-8")
    return s


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str))
