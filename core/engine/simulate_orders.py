"""Build SIMULATED order lines from store aggregates when the real export is missing.

Why: the LTV, gateway-product and X->Y->Z reports need one row per item with a customer
id. Until the owner shares that export, this fills the gap so the whole pipeline runs and
the owner can see what the report will look like. Every row carries is_simulated = true,
and the data contract forbids any Action Ticket from using these rows.

What is real and what is assumed:
- REAL (matched exactly per month): order count, sales total, category mix by items,
  COD share, return rate; top-SKU names and their share of their category.
- ASSUMED (see SimParams and the ASSUMPTIONS.md written next to the output): share of
  orders from returning customers, how fast customers come back, which category a
  returning customer buys next, price spread inside a category, long-tail SKU pool.

Usage:
    python -m core.engine.simulate_orders clients/brand-01 [--seed 7]
"""

from __future__ import annotations

import argparse
import calendar
import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

TYPE_WORDS = [  # (regex on product name, product_type) - first match wins
    (r"bangle", "Bangle"), (r"bracelet", "Bracelets"), (r"nose ?pin", "Nosepins"), (r"jhumki", "Jhumki"),
    (r"earring|stud|hoop|dangler|threader", "Earrings"), (r"pendant", "Pendants"), (r"chain", "Chain"),
    (r"necklace|haasli|choker", "Necklaces"), (r"ring", "Rings"),
]


@dataclass
class SimParams:
    seed: int = 7
    returning_order_share: float = 0.16      # used only when the brand tracker has no new-vs-repeat split
    early_cod_share_pct: float = 25.0         # COD share for tracker-only months before the store DB export (2024 sale data showed 21-30%)
    ramp_months: int = 6                      # repeat share ramps up over the first months of data
    return_gap_tau_days: float = 180.0        # recency weight for which past customer comes back
    price_sigma: float = 0.45                 # log-normal spread of price inside a category
    long_tail_pool: int = 60                  # synthetic SKUs per category outside the top list
    top_return_boost: float = 3.0             # top-returned SKUs come back more often
    same_type_affinity: float = 1.5
    pair_affinity: dict = field(default_factory=lambda: {
        # (previous type, next type): multiplier on the base mix. Jewellery cross-sell guesses.
        ("Earrings", "Pendants"): 1.8, ("Earrings", "Necklaces"): 1.6, ("Earrings", "Rings"): 1.4,
        ("Pendants", "Earrings"): 1.8, ("Pendants", "Chain"): 1.7, ("Chain", "Pendants"): 1.9,
        ("Bracelets", "Rings"): 1.6, ("Bracelets", "Earrings"): 1.3, ("Rings", "Bracelets"): 1.5,
        ("Rings", "Earrings"): 1.4, ("Necklaces", "Earrings"): 2.0, ("Nosepins", "Earrings"): 1.6,
    })


def _type_of(name: str) -> str | None:
    n = name.lower()
    for rx, t in TYPE_WORDS:
        if re.search(rx, n):
            return t
    return None


def simulate(ws: Path, p: SimParams) -> pd.DataFrame:
    rng = np.random.default_rng(p.seed)
    st = pd.read_csv(ws / "inputs/store_monthly.csv")
    cat = pd.read_csv(ws / "inputs/sales_by_category_monthly.csv")
    top_path, ret_path = ws / "metabase/top_gold_skus_all.csv", ws / "metabase/top_gold_returns_all.csv"
    top = pd.read_csv(top_path) if top_path.exists() else pd.DataFrame(columns=["sku", "name", "sales_rs", "items"])
    top_returns = set(pd.read_csv(ret_path).sku) if ret_path.exists() else set()
    top["product_type"] = top.name.map(_type_of)
    top["product_group"] = "Gold"
    top = top.dropna(subset=["product_type"])
    top["avg_price"] = top.sales_rs / top["items"]

    cat_items_total = cat.groupby(["product_group", "product_type"])["items"].sum()
    top_share = {}  # (product_group, type) -> (share of category items held by top SKUs, sku table)
    for (m, t), g in top.groupby(["product_group", "product_type"]):
        tot = cat_items_total.get((m, t), 0)
        if tot > 0:
            top_share[(m, t)] = (min(0.9, g["items"].sum() / tot), g.reset_index(drop=True))

    base_mix = cat.groupby("product_type")["items"].sum()
    base_mix = base_mix / base_mix.sum()

    # Month plan. Store DB months are matched exactly. If the brand's own tracker exists it adds
    # (a) the real new-vs-repeat split per month and (b) earlier months, so repeat buyers have a history.
    plan = st.assign(source="store_db", repeat_share=np.nan)
    tr_path = ws / "inputs/business_tracker/monthly_tracker.csv"
    if tr_path.exists():
        tr = pd.read_csv(tr_path)
        rs = tr.set_index("month").repeat_share.dropna()
        plan["repeat_share"] = plan.month.map(rs)
        early = tr[(tr.month < plan.month.min()) & tr.orders.notna() & tr.total_sales.notna()]
        early = pd.DataFrame({
            "month": early.month, "sales": early.total_sales, "orders": early.orders, "items": early.orders,
            "return_items": early.orders * float((st.return_items.sum() / st["items"].sum())),
            "refunds": 0.0, "cod_share_pct": p.early_cod_share_pct, "source": "tracker", "repeat_share": early.repeat_share,
        })
        plan = pd.concat([early, plan], ignore_index=True)
    fallback_rs = plan.repeat_share.dropna().tail(6).mean() if plan.repeat_share.notna().any() else p.returning_order_share
    plan["repeat_share"] = plan.repeat_share.fillna(fallback_rs)
    first_year = cat[cat.month < sorted(cat.month.unique())[min(12, cat.month.nunique() - 1)]]
    avg_mix = first_year.groupby(["product_group", "product_type"], as_index=False)[["sales", "items"]].sum()

    rows, customers = [], {}  # customer_id -> (last_ts, last_type)
    oid = 100000
    for mi, s in enumerate(plan.sort_values("month").itertuples(index=False)):
        month = s.month
        c = cat[(cat.month == month) & (cat["items"] > 0)].copy()
        if c.empty:  # months before the category data: use the first year's mix, priced to this month's AOV
            c = avg_mix.copy()
            c["sales"] = c.sales * (s.sales / s.orders) / (avg_mix.sales.sum() / avg_mix["items"].sum())
        c["w"] = c["items"] / c["items"].sum()
        c["avg_price"] = c.sales / c["items"]
        y, mo = map(int, month.split("-"))
        last_day = calendar.monthrange(y, mo)[1]
        n_orders = int(s.orders)
        extra_line_p = max(0.0, s.items / n_orders - 1)
        ret_p = s.return_items / max(s.items, 1)
        repeat_share = float(s.repeat_share) if customers else 0.0
        s = pd.Series(s._asdict())
        month_lines = []
        for _ in range(n_orders):
            oid += 1
            ts = pd.Timestamp(y, mo, int(rng.integers(1, last_day + 1)), int(rng.integers(9, 23)), int(rng.integers(0, 60)))
            cust, prev_type = None, None
            if customers and rng.random() < repeat_share:
                ids = list(customers)
                gaps = np.array([(ts - customers[i][0]).days for i in ids], dtype=float)
                ok = gaps > 7
                if ok.any():
                    w = np.where(ok, np.exp(-np.clip(gaps, 0, None) / p.return_gap_tau_days), 0)
                    cust = ids[int(rng.choice(len(ids), p=w / w.sum()))]
                    prev_type = customers[cust][1]
            if cust is None:
                cust = f"SIMC-{len(customers) + 1:06d}"
            is_cod = rng.random() < s.cod_share_pct / 100
            pay = "cod" if is_cod else str(rng.choice(["razorpay", "emi", "gold_credit"], p=[0.84, 0.1, 0.06]))
            n_lines = 1 + int(rng.random() < extra_line_p)
            for li in range(n_lines):
                w = c.w.values.copy()
                if prev_type is not None and li == 0:
                    mult = np.array([
                        p.same_type_affinity if t == prev_type else p.pair_affinity.get((prev_type, t), 1.0)
                        for t in c.product_type
                    ])
                    w = w * mult
                    w = w / w.sum()
                r = c.iloc[int(rng.choice(len(c), p=w))]
                key = (r.product_group, r.product_type)
                sku, name, price = None, None, None
                if key in top_share and rng.random() < top_share[key][0]:
                    g = top_share[key][1]
                    k = int(rng.choice(len(g), p=(g["items"] / g["items"].sum()).values))
                    sku, name, price = g.sku[k], g.name[k], float(g.avg_price[k])
                if sku is None:
                    code = re.sub(r"[^A-Z]", "", r.product_type.upper())[:4] or "OTH"
                    ranks = np.arange(1, p.long_tail_pool + 1)
                    k = int(rng.choice(p.long_tail_pool, p=(1 / ranks) / (1 / ranks).sum()))
                    sku = f"SIM-{r.product_group[:2].upper()}-{code}-{k + 1:03d}"
                    name = f"{r.product_group} {r.product_type} (simulated #{k + 1})"
                    price = float(r.avg_price * math.exp(rng.normal(-p.price_sigma**2 / 2, p.price_sigma)))
                boost = p.top_return_boost if sku in top_returns else 1.0
                returned = bool(rng.random() < min(0.9, ret_p * boost))
                month_lines.append({
                    "order_id": str(oid), "line_id": f"{oid}-{li + 1}", "customer_id": cust, "order_ts": ts,
                    "sku": sku, "product_name": name, "product_group": r.product_group, "product_type": r.product_type,
                    "quantity": 1, "price": price, "discount": 0.0, "payment_mode": pay, "status": "delivered",
                    "returned": returned, "refund": 0.0, "utm_source": "", "utm_medium": "", "utm_campaign": "",
                    "utm_content": "", "is_simulated": True, "month_source": s.source,
                })
            customers[cust] = (ts, month_lines[-1]["product_type"])
        # scale prices so the month's sales match the real total exactly
        ml = pd.DataFrame(month_lines)
        ml["price"] = ml.price * (float(s.sales) / ml.price.sum())
        ml.loc[ml.returned, "refund"] = ml.loc[ml.returned, "price"]
        rows.append(ml)
    out = pd.concat(rows, ignore_index=True)
    out["price"] = out.price.round(2)
    out["refund"] = out.refund.round(2)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args(argv)
    ws = Path(a.workspace)
    p = SimParams(seed=a.seed)
    df = simulate(ws, p)
    outdir = ws / "inputs/simulated"
    outdir.mkdir(parents=True, exist_ok=True)
    df.to_csv(outdir / "order_lines.csv", index=False)
    params = asdict(p)
    params["pair_affinity"] = {f"{k[0]}->{k[1]}": v for k, v in p.pair_affinity.items()}
    (outdir / "ASSUMPTIONS.md").write_text(
        "# SIMULATED order lines (not real customer data)\n\n"
        "Built by core/engine/simulate_orders.py because the real order export with customer ids is missing.\n"
        "Matched to real store data each month: order count, sales total, category mix, COD share, return rate, top-SKU shares.\n"
        "Assumed (change these and re-run):\n\n```json\n" + json.dumps(params, indent=2) + "\n```\n\n"
        "No Action Ticket may use these rows. Replace with inputs/order_lines.csv from the store.\n",
        encoding="utf-8",
    )
    cust = df.groupby("customer_id").order_id.nunique()
    print(f"{len(df)} lines, {df.order_id.nunique()} orders, {len(cust)} customers, "
          f"{(cust > 1).mean():.1%} repeat customers, sales {df.price.sum():,.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
