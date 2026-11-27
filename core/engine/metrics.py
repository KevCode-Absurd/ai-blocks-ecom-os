"""Deterministic profit maths shared by every skill. No model ever computes these.

Gross profit per order (PRD formula, store-agnostic):
    net revenue  = price / (1 + tax included in price)
    product GP   = net revenue - COGS            (POAS_EXACT: SKU cost; POAS_ESTIMATED: net x category margin)
    order GP     = product GP - shipping - packaging - gateway fee (prepaid only) - expected RTO cost (COD only)
    after returns: minus product GP lost on refunds and reverse shipping per returned item

Every function takes plain numbers or DataFrames and returns numbers; nothing reads the network.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

MARGIN_MODES = ("POAS_EXACT", "POAS_ESTIMATED", "ROAS_MER_FALLBACK")


@dataclass(frozen=True)
class CostAssumptions:
    tax_pct: float = 0.0
    shipping: float = 0.0
    packaging: float = 0.0
    gateway_pct: float = 0.0
    rto_rate_of_cod: float = 0.0
    rto_cost: float = 0.0
    reverse_shipping: float = 0.0
    source: str = "default"

    @property
    def per_order_fixed(self) -> float:
        return self.shipping + self.packaging


def load_cost_assumptions(path: str | Path | dict, source: str = "brand") -> CostAssumptions:
    """From a cost_assumptions.csv file, or from its rows already read as {key: value}."""
    if isinstance(path, dict):
        rows = dict(path)
    else:   # a dated file: the values as they stand today (latest valid_from per key)
        recs = sorted(csv.DictReader(open(path, encoding="utf-8")), key=lambda r: str(r.get("valid_from") or ""))
        rows = {r["key"]: r["value"] for r in recs}

    def num(key: str, default: float = 0.0) -> float:
        try:
            return float(rows.get(key, default))
        except (TypeError, ValueError):
            return default

    return CostAssumptions(
        tax_pct=num("tax_pct_included_in_price") / 100,
        shipping=num("shipping_per_order"),
        packaging=num("packaging_per_order"),
        gateway_pct=num("gateway_fee_pct_prepaid") / 100,
        rto_rate_of_cod=num("rto_rate_of_cod_pct") / 100,
        rto_cost=num("rto_cost_per_rto_order"),
        reverse_shipping=num("reverse_shipping_per_return"),
        source=source,
    )


def dated_cost_assumptions(rows: list[dict], source: str = "brand") -> list[tuple[str, CostAssumptions]]:
    """Cost assumptions that change over time. `rows` are key/value rows with an optional `valid_from` (blank = from
    the start). Returns [(valid_from, assumptions)], oldest first; each period carries the earlier values forward and
    overrides the keys set on its own date. An edit made today therefore changes today onwards, never the past."""
    by_date: dict[str, dict] = {}
    for r in rows:
        by_date.setdefault(str(r.get("valid_from") or "").strip()[:10], {})[r["key"]] = r["value"]
    out, cur = [], {}
    for d in sorted(by_date):
        cur = {**cur, **by_date[d]}
        out.append((d, load_cost_assumptions(dict(cur), source)))
    return out or [("", load_cost_assumptions({}, source))]


class MarginTable:
    """Category margin lookup with '*' wildcards; most specific row wins."""

    def __init__(self, df: pd.DataFrame):
        from core.engine.products import normalize  # noqa: PLC0415
        df = normalize(df)
        self.rows = [
            (str(r.product_group), str(r.product_type), float(r.gross_margin_pct) / 100)
            for r in df.itertuples()
        ]

    @classmethod
    def from_csv(cls, path: str | Path) -> "MarginTable":
        return cls(pd.read_csv(path))

    def margin(self, product_group: str, product_type: str) -> float:
        best, score = None, -1
        for m, t, pct in self.rows:
            if m not in ("*", product_group) or t not in ("*", product_type):
                continue
            s = (m != "*") * 2 + (t != "*")
            if s > score:
                best, score = pct, s
        if best is None:
            raise KeyError(f"no margin row for {product_group}/{product_type} and no '*,*' default")
        return best


def net_of_tax(price: float | pd.Series, c: CostAssumptions):
    return price / (1 + c.tax_pct)


def order_gross_profit(price: float, margin: float, is_cod: bool, c: CostAssumptions) -> dict:
    """One order, POAS_ESTIMATED. Returns every component so reports can show the build-up."""
    net = net_of_tax(price, c)
    product_gp = net * margin
    gateway = 0.0 if is_cod else price * c.gateway_pct
    rto = c.rto_rate_of_cod * c.rto_cost if is_cod else 0.0
    gp = product_gp - c.per_order_fixed - gateway - rto
    return {
        "price": price, "net_revenue": net, "product_gp": product_gp, "shipping_packaging": c.per_order_fixed,
        "gateway_fee": gateway, "expected_rto": rto, "gross_profit": gp,
    }


def poas(gross_profit: float, spend: float) -> float | None:
    return None if not spend else gross_profit / spend


def breakeven_roas(sales: float, gross_profit: float) -> float | None:
    """ROAS at which Meta-claimed sales exactly pay for the ads in gross profit."""
    return None if gross_profit <= 0 else sales / gross_profit


def mer(store_sales: float, total_ad_spend: float) -> float | None:
    return None if not total_ad_spend else store_sales / total_ad_spend


def max_cpa_for_payback(gp_ltv: float, target_poas: float = 1.0) -> float:
    """Highest cost per new customer that still returns target_poas on the customer's gross-profit LTV."""
    return gp_ltv / target_poas


def is_roas_trap(meta_roas: float | None, poas_value: float | None, roas_floor: float) -> bool:
    return meta_roas is not None and poas_value is not None and meta_roas >= roas_floor and poas_value < 1.0
