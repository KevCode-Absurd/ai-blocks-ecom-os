"""Match an owner's product-cost file (SKU + cost, any column names) to the products the store actually sold.

    python -m core.pack costs clients/<brand> path/to/costs.csv [--as-of 2026-11-25] [--activate]

Most cost sheets carry only a SKU and a number. This puts a product name, product group and type next to each cost
by looking the SKU up in the store's order lines, and says how much of the sales the costs cover.

Matching, first that works:
    exact        same SKU (ignoring case and spaces)
    other_size   size variants: "RING-12_13" sold, cost known for "RING-12" or "RING-12_14" (nearest size wins)
    not_sold     a cost with no sale in the order lines (kept; it has no name until a catalogue names it)

Writes, inside the brand folder:
    inputs/sku_cogs_staged.csv     sku, product_title, product_group, product_type, unit_cogs, valid_from, match, ...
    outputs/costs/sku_cost_match.json + unmatched_sold.csv + suspicious.csv
With --activate the staged file becomes inputs/sku_cogs.csv, which moves the brand to exact profit (POAS_EXACT).
A cost sheet priced "as of today" should not be activated for past months while input prices move (metals,
cotton, freight): re-cost it by date first (core/engine/cost_index.py), then activate.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path

import pandas as pd

SKU_COLS = ("sku", "variant_sku", "id", "retailer_id", "product_sku", "item_sku", "code")
COST_COLS = ("unit_cogs", "cogs", "cost", "unit_cost", "cost_price", "landed_cost", "purchase_price")


def _pick(cols, wanted, what):
    low = {c.lower().strip(): c for c in cols}
    for w in wanted:
        if w in low:
            return low[w]
    raise SystemExit(f"Could not find the {what} column. Columns seen: {list(cols)}. Rename one to {wanted[0]!r}.")


def key(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.upper().str.replace(r"\s+", "", regex=True)


def split_size(k: str) -> tuple[str, float | None]:
    """'GHRG-3551_13' -> ('GHRG-3551', 13.0). Only a trailing _<number> counts as a size."""
    m = re.match(r"^(.*)_(\d+(?:\.\d+)?)$", k)
    return (m.group(1), float(m.group(2))) if m else (k, None)


def read_costs(path: Path) -> pd.DataFrame:
    raw = pd.read_excel(path) if path.suffix.lower() in (".xlsx", ".xls") else pd.read_csv(path)
    s, c = _pick(raw.columns, SKU_COLS, "SKU"), _pick(raw.columns, COST_COLS, "cost")
    out = raw.rename(columns={s: "sku_raw", c: "unit_cogs"})
    out["sku"] = key(out.sku_raw)
    out["unit_cogs"] = pd.to_numeric(out.unit_cogs, errors="coerce")
    return out.dropna(subset=["unit_cogs"]).drop_duplicates("sku", keep="last")


def match(costs: pd.DataFrame, lines: pd.DataFrame, as_of: str) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    lines = lines.copy()
    lines["sku_key"] = key(lines.sku)
    lines["price"] = pd.to_numeric(lines.price, errors="coerce").fillna(0)
    lines["quantity"] = pd.to_numeric(lines.quantity, errors="coerce").fillna(0)
    sold = lines[(lines.price > 0) & (lines.quantity > 0)]

    by_key = costs.set_index("sku").unit_cogs
    sizes: dict[str, dict[float | None, float]] = {}
    for k, v in by_key.items():
        b, sz = split_size(k)
        sizes.setdefault(b, {})[sz] = v

    def lookup(k):
        if k in by_key.index:
            return by_key[k], "exact", k
        b, sz = split_size(k)
        fam = sizes.get(b)
        if not fam:
            return None, "unmatched", None
        if None in fam and sz is None:
            return fam[None], "exact", b
        numbered = {s: v for s, v in fam.items() if s is not None}
        if sz is not None and numbered:
            near = min(numbered, key=lambda s: abs(s - sz))
            return numbered[near], "other_size", f"{b}_{near:g}"
        if None in fam:
            return fam[None], "other_size", b
        return float(pd.Series(numbered).median()), "other_size", f"{b}_* (median)"

    look = {k: lookup(k) for k in sold.sku_key.unique()}
    sold = sold.assign(unit_cogs=sold.sku_key.map(lambda k: look[k][0]), match=sold.sku_key.map(lambda k: look[k][1]),
                       cost_sku=sold.sku_key.map(lambda k: look[k][2]))
    sold["unit_price"] = sold.price / sold.quantity

    # one row per cost SKU, named from what the store sold
    last = sold.sort_values("order_ts").groupby("cost_sku").agg(
        product_title=("product_name", "last"), product_group=("product_group", "last"), product_type=("product_type", "last"),
        units_sold=("quantity", "sum"), revenue=("price", "sum"), last_sold=("order_ts", "max"),
        last_unit_price=("unit_price", "last"))
    # the store names the row; a cost file's own title/group/type columns would clash with these, so they give way
    staged = costs.drop(columns=[c for c in last.columns if c in costs.columns]).merge(last, left_on="sku", right_index=True, how="left")
    staged["match"] = staged.product_title.notna().map({True: "sold", False: "not_sold"})
    staged["valid_from"] = as_of
    staged["cogs_source"] = "csv"
    staged["cost_to_last_price"] = staged.unit_cogs / staged.last_unit_price
    # sold sizes with no cost of their own get a row of their own, carrying the nearest size's cost
    alias = sold[sold.match == "other_size"].sort_values("order_ts").groupby("sku_key").agg(
        product_title=("product_name", "last"), product_group=("product_group", "last"), product_type=("product_type", "last"),
        units_sold=("quantity", "sum"), revenue=("price", "sum"), last_sold=("order_ts", "max"),
        last_unit_price=("unit_price", "last"), unit_cogs=("unit_cogs", "last"), cost_from=("cost_sku", "last")).reset_index()
    alias = alias.rename(columns={"sku_key": "sku"}).assign(match="size_alias", valid_from=as_of, cogs_source="csv")
    alias["cost_to_last_price"] = alias.unit_cogs / alias.last_unit_price
    staged = pd.concat([staged, alias], ignore_index=True)
    front =["sku", "product_title", "product_group", "product_type", "unit_cogs", "valid_from", "cogs_source", "match",
             "units_sold", "revenue", "last_sold", "last_unit_price", "cost_to_last_price"]
    staged = staged[front + [c for c in staged.columns if c not in front and c not in ("sku_raw",)]]

    covered = sold.unit_cogs.notna()
    rev = sold.price.sum()
    by_group = sold.groupby("product_group").apply(
        lambda g: pd.Series({"revenue": g.price.sum(), "covered_share": g.price[g.unit_cogs.notna()].sum() / g.price.sum()}),
        include_groups=False)
    yr = sold[pd.to_datetime(sold.order_ts) >= pd.Timestamp(as_of) - pd.Timedelta(days=365)]
    report = {
        "cost_skus": int(len(costs)), "cost_skus_sold": int((staged.match == "sold").sum()),
        "cost_skus_never_sold": int((staged.match == "not_sold").sum()),
        "sold_skus": int(sold.sku_key.nunique()), "sold_skus_with_cost": int(sum(1 for v in look.values() if v[0] is not None)),
        "lines_covered": round(float(covered.mean()), 4), "revenue_covered": round(float(sold.price[covered].sum() / rev), 4),
        "revenue_covered_last_12m": round(float(yr.price[yr.unit_cogs.notna()].sum() / max(yr.price.sum(), 1)), 4),
        "match_kinds_by_line": sold.match.value_counts().to_dict(),
        "by_product_group": by_group.round(4).reset_index().to_dict("records"),
        "as_of": as_of,
    }
    unmatched = (sold[~covered].groupby("sku_key").agg(product_name=("product_name", "last"), product_group=("product_group", "last"),
                                                        lines=("price", "size"), revenue=("price", "sum"), last_sold=("order_ts", "max"))
                 .sort_values("revenue", ascending=False).reset_index())
    return staged, unmatched, report


def cmd_costs(a) -> int:
    root = Path(a.brand)
    as_of = a.as_of or date.today().isoformat()
    lines = pd.read_csv(root / "inputs" / "order_lines.csv", low_memory=False)
    from core.engine.products import normalize
    staged, unmatched, rep = match(read_costs(Path(a.file)), normalize(lines), as_of)
    out = root / "outputs" / "costs"
    out.mkdir(parents=True, exist_ok=True)
    staged.to_csv(root / "inputs" / "sku_cogs_staged.csv", index=False)
    unmatched.to_csv(out / "unmatched_sold.csv", index=False)
    # costs above the last price paid, or under a fifth of it, are worth a look before they drive decisions
    sus = staged[(staged.cost_to_last_price > 1) | (staged.cost_to_last_price < 0.2)].sort_values("cost_to_last_price")
    sus.to_csv(out / "suspicious.csv", index=False)
    rep["suspicious_costs"] = int(len(sus))
    if a.activate:
        staged.to_csv(root / "inputs" / "sku_cogs.csv", index=False)
        rep["activated"] = "inputs/sku_cogs.csv"
    (out / "sku_cost_match.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    print(json.dumps(rep, indent=2, default=str))
    return 0


def add_parser(sub) -> None:
    p = sub.add_parser("costs", help="match a SKU cost file to the products the store sold")
    p.add_argument("brand")
    p.add_argument("file")
    p.add_argument("--as-of", help="date the costs are priced at (default today)")
    p.add_argument("--activate", action="store_true", help="also write inputs/sku_cogs.csv (exact profit)")
    p.set_defaults(fn=cmd_costs)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    add_parser(ap.add_subparsers(dest="cmd", required=True))
    a = ap.parse_args(["costs", *__import__("sys").argv[1:]])
    raise SystemExit(a.fn(a))
