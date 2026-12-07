"""Turn any store's order export (CSV or Excel) into standard order lines, with a mapping file instead of code.

    python -m core.connect.store_map clients/<brand>              newest file in inputs/drop/ -> inputs/order_lines.csv
    python -m core.connect.store_map clients/<brand> --check      show what the mapping would write, change nothing

The mapping lives in clients/<brand>/inputs/store_mapping.yaml. Start from a preset (`preset: shopify_orders_export`)
or write one for any platform: Shopify, WooCommerce, Magento, BigCommerce, a custom store, a Metabase export.

    source: inputs/drop/*.xlsx        # newest matching file is used
    sheet: Purchases                  # Excel only
    columns:                          # standard name: the store's column
      order_id: Order Ref
      order_ts: Purchase Date
    compute:                          # arithmetic on the store's columns, in {braces}
      price: "{Lineitem price} * {Lineitem quantity} - {Lineitem discount}"
    constants: {payment_mode: unknown, returned: false, refund: 0}
    derive:                           # a standard column from text rules, first match wins
      product_type: {from: product_name, default: Other, rules: [[Bracelets, "bracelet"], [Chain, "chain"]]}
    overrides:                        # change a derived value when another column matches
      - {field: product_type, when: {product_name: "lab[- ]?grown"}, map: {Earrings: "Earrings - LGD"}}
    lowercase: [status]
    hash: [customer_id]               # one-way hash with the brand id; the raw value never lands
    line_id: per_order                # number lines 1..n inside each order when the store has no line id

Personal data (names, emails, phones, addresses) can never be mapped to a standard column except through `hash`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import pandas as pd
import yaml

from core.connect.landing import ORDER_COLUMNS, merge_rows

PRESETS: dict[str, dict] = {
    # Shopify admin > Orders > Export (one row per line item; order-level fields only on the first row).
    "shopify_orders_export": {
        "source": "inputs/drop/orders_export*.csv",
        "columns": {"order_id": "Name", "order_ts": "Created at", "sku": "Lineitem sku", "product_name": "Lineitem name",
                    "quantity": "Lineitem quantity", "discount": "Lineitem discount", "status": "Financial Status",
                    "payment_mode": "Payment Method", "customer_id": "Email", "utm_source": "Source"},
        "compute": {"price": "{Lineitem price} * {Lineitem quantity} - {Lineitem discount}"},
        "fill_down": ["order_ts", "status", "payment_mode", "customer_id", "utm_source"],
        "derive": {"payment_mode": {"from": "payment_mode", "default": "prepaid", "rules": [["cod", "cash on delivery|\\bcod\\b"]]},
                   "product_type": {"from": "product_name", "default": "Other", "rules": []},
                   "product_group": {"from": "product_name", "default": "All", "rules": []}},
        "constants": {"returned": False, "refund": 0},
        "lowercase": ["status"],
        "hash": ["customer_id"],
        "line_id": "per_order",
    },
}
MONEY = ("price", "discount", "refund")


def _ref(expr: str) -> str:
    return re.sub(r"\{([^}]+)\}", lambda m: f"`{m.group(1)}`", expr)


def load_mapping(brand_root: Path) -> dict:
    p = Path(brand_root) / "inputs" / "store_mapping.yaml"
    if not p.exists():
        raise FileNotFoundError(f"no {p}: copy a preset (e.g. `preset: shopify_orders_export`) or write one")
    m = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if m.get("preset"):
        m = {**PRESETS[m["preset"]], **{k: v for k, v in m.items() if k != "preset"}}
    return m


def newest_source(brand_root: Path, m: dict) -> Path:
    files = sorted(Path(brand_root).glob(m["source"]), key=lambda p: p.stat().st_mtime)
    if not files:
        raise FileNotFoundError(f"no file matches {m['source']} in {brand_root}")
    return files[-1]


def apply(df: pd.DataFrame, m: dict, brand: str) -> pd.DataFrame:
    src = df.copy()
    out = pd.DataFrame(index=src.index)
    for std, col in (m.get("columns") or {}).items():
        if not isinstance(col, str):
            raise ValueError(f"store_mapping.yaml: put the column for {std} in quotes (YAML reads Yes/No/On/Off as true/false)")
        if col not in src.columns:
            raise KeyError(f"mapping says {std} comes from column {col!r}, which the file does not have")
        out[std] = src[col]
    for std, expr in (m.get("compute") or {}).items():
        from core.common import safe_eval_arithmetic
        num = src.apply(pd.to_numeric, errors="coerce").fillna(0.0)
        # Map column names to safe identifier placeholders for AST evaluation
        col_names = sorted(num.columns, key=len, reverse=True)
        ident_map: dict[str, str] = {}
        rewritten = str(expr)
        for idx_c, col_name in enumerate(col_names):
            ident = f"__c{idx_c}"
            ident_map[ident] = col_name
            rewritten = rewritten.replace(f"{{{col_name}}}", ident).replace(f"`{col_name}`", ident).replace(col_name, ident)
        vals = [
            safe_eval_arithmetic(rewritten, {k: float(row[v]) for k, v in ident_map.items()})
            for _, row in num.iterrows()
        ]
        out[std] = [int(v) if float(v).is_integer() else v for v in vals]
    for c in m.get("fill_down") or []:
        out[c] = out[c].replace("", pd.NA).groupby(out["order_id"]).ffill()
    for std, rule in (m.get("derive") or {}).items():
        text = out.get(rule["from"], src.get(rule["from"])).astype(str).str.lower()
        val = pd.Series(rule.get("default", ""), index=out.index, dtype=object)
        done = pd.Series(False, index=out.index)
        for value, rx in rule.get("rules") or []:
            hit = ~done & text.str.contains(rx, regex=True, na=False)
            if rule.get("unless"):
                hit &= ~text.str.contains(rule["unless"], regex=True, na=False)
            val[hit], done = value, done | hit
        out[std] = val
    for ov in m.get("overrides") or []:
        cond = pd.Series(True, index=out.index)
        for col, rx in ov["when"].items():
            cond &= out[col].astype(str).str.lower().str.contains(rx, regex=True, na=False)
        cond &= out[ov["field"]].isin(list(ov["map"]))
        out.loc[cond, ov["field"]] = out.loc[cond, ov["field"]].map(ov["map"])
    for c, v in (m.get("constants") or {}).items():
        out[c] = v
    for c in m.get("lowercase") or []:
        out[c] = out[c].astype(str).str.lower()
    for c in m.get("hash") or []:
        out[c] = out[c].map(lambda x: "" if pd.isna(x) or x == "" else hashlib.sha256(f"{brand}:{x}".encode()).hexdigest()[:20])
    from core.engine.products import normalize  # a mapping may still derive the old name "metal"
    out = normalize(out)
    if m.get("line_id") == "per_order" or "line_id" not in out:
        out["line_id"] = out.groupby("order_id").cumcount() + 1
    out["order_ts"] = pd.to_datetime(out["order_ts"])
    for c in ORDER_COLUMNS:
        if c not in out:
            out[c] = ""
    return out[ORDER_COLUMNS]


def run(brand_root: Path, check: bool = False) -> dict:
    brand_root = Path(brand_root)
    m = load_mapping(brand_root)
    src = newest_source(brand_root, m)
    raw = pd.read_excel(src, sheet_name=m.get("sheet", 0)) if src.suffix.lower() in (".xlsx", ".xls") else pd.read_csv(src)
    out = apply(raw, m, brand_root.name).sort_values(["order_ts", "order_id", "line_id"], kind="stable")
    rep = {"source": src.name, "rows": len(out), "orders": int(out.order_id.nunique()),
           "period": [str(out.order_ts.min().date()), str(out.order_ts.max().date())],
           "value": round(float(pd.to_numeric(out.price, errors="coerce").sum()))}
    if not check:
        rep["merge"] = merge_rows(brand_root / "inputs" / "order_lines.csv", out.astype(str), ["order_id", "line_id"])
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m core.connect.store_map")
    ap.add_argument("brand_folder")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(run(Path(a.brand_folder), a.check), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
