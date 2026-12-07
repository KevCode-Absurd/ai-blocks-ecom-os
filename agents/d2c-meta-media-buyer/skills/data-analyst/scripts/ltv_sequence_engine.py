"""Gateway products and X -> Y -> Z sequences, all in gross profit.

Answers three owner questions:
1. Which FIRST product brings the most gross profit per customer over 30/90/180/365 days?
   (So Meta can pay a higher CPA to acquire buyers of that product.)
2. If a customer buys X, what do they buy next (Y), how soon, and how much profit does Y add?
3. What are the common three-step paths X -> Y -> Z?

Cohorts are right-censored: a customer only counts toward the 180-day LTV if we have
watched them for 180 days. Output is stamped with provenance; on simulated orders every
number is a demo of the report, not a finding.

Usage:
    python agents/d2c-meta-media-buyer/skills/data-analyst/scripts/ltv_sequence_engine.py clients/brand-01
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from core.engine.workspace import Workspace

WINDOWS = (30, 90, 180, 365)
MIN_CUSTOMERS = 30   # gateway rows below this are reported but flagged thin
MIN_PAIRS = 8        # transition pairs below this are not ranked


def build_orders(lines: pd.DataFrame) -> pd.DataFrame:
    """One row per order: its lead product type (highest-priced line), totals, and customer order index."""
    lead = lines.sort_values("price", ascending=False).drop_duplicates("order_id")
    agg = lines.groupby("order_id").agg(gp=("gross_profit", "sum"), sales=("net_sales", "sum"))
    o = lead[["order_id", "customer_id", "order_ts", "sku", "product_name", "product_type", "product_group"]].merge(agg, on="order_id")
    o = o.sort_values(["customer_id", "order_ts"])
    o["idx"] = o.groupby("customer_id").cumcount() + 1
    return o


def gateway_matrix(o: pd.DataFrame, by: str, as_of: pd.Timestamp) -> pd.DataFrame:
    first = o[o.idx == 1][["customer_id", "order_ts", by]].rename(columns={"order_ts": "first_ts", by: "gateway"})
    j = o.merge(first, on="customer_id")
    j["days"] = (j.order_ts - j.first_ts).dt.days
    out = []
    for g, d in j.groupby("gateway"):
        firsts = d[d.idx == 1]
        row = {"gateway": g, "customers": len(firsts), "day0_gp_per_customer": firsts.gp.mean(),
               "day0_aov": firsts.sales.mean()}
        for w in WINDOWS:
            eligible = firsts[firsts.first_ts <= as_of - pd.Timedelta(days=w)].customer_id
            dd = d[d.customer_id.isin(eligible) & (d.days <= w)]
            n = len(eligible)
            row[f"gp_ltv_{w}d"] = dd.groupby("customer_id").gp.sum().reindex(eligible, fill_value=0).mean() if n else None
            # repeat profit only, on the same eligible cohort (older cohorts can have a different first-order value)
            row[f"repeat_gp_{w}d"] = (row[f"gp_ltv_{w}d"] - firsts[firsts.customer_id.isin(eligible)].gp.mean()) if n else None
            row[f"repeat_rate_{w}d"] = (dd[dd.idx > 1].customer_id.nunique() / n) if n else None
            row[f"eligible_{w}d"] = n
        second = d[d.idx == 2]
        row["median_days_to_2nd"] = second.days.median() if len(second) else None
        row["max_cpa_365d_payback"] = row["gp_ltv_365d"]  # POAS 1.0 on 365-day gross profit
        row["thin"] = row["customers"] < MIN_CUSTOMERS
        out.append(row)
    return pd.DataFrame(out).sort_values("customers", ascending=False)


def transitions(o: pd.DataFrame, key: str) -> pd.DataFrame:
    o = o.sort_values(["customer_id", "idx"]).copy()
    o["next_" + key] = o.groupby("customer_id")[key].shift(-1)
    o["next_ts"] = o.groupby("customer_id").order_ts.shift(-1)
    o["next_gp"] = o.groupby("customer_id").gp.shift(-1)
    pairs = o.dropna(subset=["next_" + key])
    base = pairs["next_" + key].value_counts(normalize=True)  # how often Y appears as ANY repeat purchase
    rows = []
    for (x, y), d in pairs.groupby([key, "next_" + key]):
        n_x = (pairs[key] == x).sum()
        p = len(d) / n_x
        rows.append({"from": x, "to": y, "pairs": len(d), "from_repeaters": int(n_x), "p_next_given_from": p,
                     "lift": p / base[y], "median_days": (d.next_ts - d.order_ts).dt.days.median(),
                     "avg_next_order_gp": d.next_gp.mean(), "expected_incremental_gp": p * d.next_gp.mean()})
    # named columns so a store with no repeat buyers yet gets an empty table, not a crash
    t = pd.DataFrame(rows, columns=["from", "to", "pairs", "from_repeaters", "p_next_given_from", "lift", "median_days",
                                    "avg_next_order_gp", "expected_incremental_gp"])
    t["ranked"] = t.pairs >= MIN_PAIRS
    return t.sort_values(["ranked", "expected_incremental_gp"], ascending=[False, False])


def paths3(o: pd.DataFrame, key: str, top: int = 15) -> pd.DataFrame:
    o = o.sort_values(["customer_id", "idx"])
    seq = o.groupby("customer_id")[key].apply(list)
    gp = o.groupby("customer_id").gp.apply(list)
    counts: dict[tuple, list] = {}
    for cid, s in seq.items():
        g = gp[cid]
        for i in range(len(s) - 2):
            counts.setdefault((s[i], s[i + 1], s[i + 2]), []).append(sum(g[i:i + 3]))
    rows = [{"x": a, "y": b, "z": c, "customers": len(v), "avg_path_gp": sum(v) / len(v)} for (a, b, c), v in counts.items()]
    return pd.DataFrame(rows).sort_values("customers", ascending=False).head(top) if rows else pd.DataFrame()


def run(ws_path: str) -> dict:
    ws = Workspace(ws_path)
    lines, prov = ws.lines_with_gp()
    if lines is None:
        return {"status": "BLOCKED", "reason": "no order lines", "data_request": "order_lines", "provenance": prov.stamp()}
    out_dir = ws.outputs / "data-analyst"
    out_dir.mkdir(parents=True, exist_ok=True)
    if not lines.customer_id.notna().any():
        # Repeat buying needs to know who bought; without customer ids every order looks like a stranger.
        res = {"status": "BLOCKED", "reason": "order lines have no customer id, so repeat buying cannot be traced",
               "data_request": "order_lines", "provenance": prov.stamp()}
        (out_dir / "ltv_summary.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
        return res
    o = build_orders(lines)
    as_of = o.order_ts.max()
    gw_type = gateway_matrix(o, "product_type", as_of)
    # Compare each gateway's 365-day profit with what Meta charges per purchase now (last 12 months, Meta's claim).
    # Meta's purchases include repeat buyers, so the true cost per NEW buyer is higher than this: a floor.
    rm = ws.csv("outputs/data-analyst/retro_monthly.csv")
    meta_cpa = None
    if rm is not None and {"meta_spend", "meta_purchases"} <= set(rm.columns):
        last = rm.sort_values("month").tail(12)
        meta_cpa = float(last.meta_spend.sum() / max(last.meta_purchases.sum(), 1))
        gw_type["meta_cpa_12m"] = round(meta_cpa)
        gw_type["pays_back_365d"] = gw_type.max_cpa_365d_payback >= meta_cpa
    gw_sku = gateway_matrix(o, "sku", as_of)
    gw_sku = gw_sku[gw_sku.customers >= 15]
    tr = transitions(o, "product_type")
    p3 = paths3(o, "product_type")
    for name, df in [("gateway_by_type", gw_type), ("gateway_by_sku", gw_sku), ("transitions_by_type", tr), ("paths_xyz", p3)]:
        df.to_csv(out_dir / f"ltv_{name}.csv", index=False)
    cust = o.groupby("customer_id").idx.max()
    summary = {
        "status": "SIMULATED" if prov.orders == "simulated" else "OK",
        "provenance": prov.stamp(),
        "as_of": str(as_of.date()),
        "customers": int(len(cust)), "orders": int(len(o)),
        "repeat_customer_share": float((cust > 1).mean()),
        "orders_from_repeat_customers": float((o.idx > 1).mean()),
        "gp_per_order": float(o.gp.mean()),
        "meta_cost_per_purchase_12m": meta_cpa,
        "gateways_that_pay_back_meta_cpa_365d": (gw_type[(~gw_type.thin) & gw_type.pays_back_365d].gateway.tolist()
                                                 if meta_cpa is not None else None),
        "top_gateways_by_365d_gp": gw_type[~gw_type.thin].sort_values("gp_ltv_365d", ascending=False)
            .head(5)[["gateway", "customers", "day0_gp_per_customer", "gp_ltv_365d", "repeat_gp_365d", "repeat_rate_365d", "max_cpa_365d_payback"]]
            .round(2).to_dict("records"),
        "top_next_products": tr[tr.ranked].head(8)[["from", "to", "pairs", "p_next_given_from", "lift", "median_days", "expected_incremental_gp"]]
            .round(3).to_dict("records"),
        "top_paths_xyz": p3.head(5).round(0).to_dict("records") if len(p3) else [],
        "files": sorted(p.name for p in out_dir.glob("ltv_*.csv")),
    }
    (out_dir / "ltv_summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1]), indent=2, default=str))
