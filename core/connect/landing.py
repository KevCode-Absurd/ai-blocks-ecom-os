"""The landing zone: canonical CSV files inside clients/<brand>/ that every connector writes and the dlt pipeline reads.

Every source, whatever route it takes (Meta connector, Meta token, store CSV drop, Shopify, WooCommerce, Google Sheet),
ends as the same files with the same columns. That is what lets one warehouse loader serve every platform:

    meta/insights_*_daily.csv, meta/insights_*_monthly.csv, meta/<structure>.csv, meta/activity_log.csv
    inputs/order_lines.csv        one row per order line (ORDER_COLUMNS)
    inputs/store_monthly.csv      the store's own monthly report (the owner's revenue truth)
    inputs/category_margins.csv | inputs/sku_cogs.csv | inputs/cost_assumptions.csv
    inputs/sales_calendar.csv

merge_rows() folds freshly fetched rows into a landing file: rows with the same key are replaced, new keys are added,
and (for a re-fetched date window) rows in that window that the source no longer returns are dropped.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

ORDER_COLUMNS = ["order_id", "line_id", "customer_id", "order_ts", "sku", "product_name", "product_group", "product_type", "quantity",
                 "price", "discount", "payment_mode", "status", "returned", "refund", "utm_source", "utm_medium",
                 "utm_campaign", "utm_content"]
# Never allowed into a landing file, whatever a source sends.
PII_COLUMNS = {"email", "phone", "first_name", "last_name", "name", "customer_name", "address", "address1", "address2",
               "city", "zip", "postcode", "pincode", "billing_address", "shipping_address", "ip", "browser_ip"}


def read(path: Path) -> pd.DataFrame | None:
    """A landing file as text (no type guessing, so values round-trip exactly)."""
    if not path.exists():
        return None
    from core.engine.products import normalize  # older files call product_group "metal"
    return normalize(pd.read_csv(path, dtype=str, keep_default_na=False, low_memory=False))


def join_cols(df: pd.DataFrame, cols: list[str], sep: str = "\x1f") -> pd.Series:
    """Each row's values joined with sep, column by column: the same text as a row-wise join, many times faster on a
    large file (a row-wise join took 150 of 270 seconds of a 900,000-line sync)."""
    if not cols:
        return pd.Series([""] * len(df), index=df.index, dtype=object)
    out = df[cols[0]].fillna("").astype(str)
    for c in cols[1:]:
        out = out + sep + df[c].fillna("").astype(str)
    return out


def row_hash(df: pd.DataFrame) -> pd.Series:
    cols = sorted(c for c in df.columns if not c.startswith("_"))
    joined = join_cols(df, cols)
    return pd.Series([hashlib.sha256(s.encode("utf-8")).hexdigest()[:24] for s in joined], index=df.index, dtype=object)


def merge_rows(path: Path, new: pd.DataFrame, key: list[str], window: tuple[str, str] | None = None,
               window_col: str | None = None) -> dict:
    """Fold `new` into the landing file at `path`. Returns counts: added, changed, dropped, total."""
    bad = PII_COLUMNS & {c.lower() for c in new.columns}
    if bad:
        raise ValueError(f"refused: personal data columns {sorted(bad)} may not land in {path.name}")
    new = new.astype(object).where(new.notna(), "").astype(str).replace({"nan": "", "None": "", "NaT": "", "<NA>": ""})  # pandas 3 keeps NaN through astype(str)
    old = read(path)
    if old is None or old.empty:
        out, stats = new, {"added": len(new), "changed": 0, "dropped": 0}
    else:
        for c in new.columns:
            if c not in old.columns:
                old[c] = ""
        for c in old.columns:
            if c not in new.columns:
                new[c] = ""
        new = new[old.columns]
        k_old = old[key].agg("\x1f".join, axis=1)
        k_new = new[key].agg("\x1f".join, axis=1)
        keep = ~k_old.isin(set(k_new))
        dropped = 0
        if window and window_col:
            lo, hi = window
            in_win = (old[window_col] >= lo) & (old[window_col] <= hi)
            dropped = int((keep & in_win).sum())  # the source no longer returns these rows for the window it re-sent
            keep &= ~in_win
        h_old = dict(zip(k_old, row_hash(old)))
        changed = sum(1 for k, h in zip(k_new, row_hash(new)) if k in h_old and h_old[k] != h)
        added = int((~k_new.isin(set(k_old))).sum())
        out = pd.concat([old[keep], new], ignore_index=True)
        stats = {"added": added, "changed": changed, "dropped": dropped}
    sort_cols = [c for c in (window_col, *key) if c and c in out.columns]
    out = out.drop_duplicates(key, keep="last").sort_values(sort_cols, kind="stable")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    out.to_csv(tmp, index=False)
    tmp.replace(path)
    stats["total"] = len(out)
    return stats
