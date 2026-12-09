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
import os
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


CHUNK_ROWS = 100_000   # rows of an old landing file held at once while merging into it


def merge_rows(path: Path, new: pd.DataFrame, key: list[str], window: tuple[str, str] | None = None,
               window_col: str | None = None) -> dict:
    """Fold `new` into the landing file at `path`. Returns counts: added, changed, dropped, total.

    The old file is read in chunks of CHUNK_ROWS rows, twice: once for the keys (and the hashes of the rows `new`
    replaces), once to write each kept row's CSV text into its sorted place. The file written is byte for byte the one
    the whole-file merge (_merge_in_memory) writes, without holding every value of a large file as text."""
    bad = PII_COLUMNS & {c.lower() for c in new.columns}
    if bad:
        raise ValueError(f"refused: personal data columns {sorted(bad)} may not land in {path.name}")
    new = _clean(new)
    if not path.exists():
        return _merge_in_memory(path, new, key, window, window_col)
    if new.empty and any(len(ch) for ch in _chunks(path)):
        # as always: no rows into a file with rows stops here (the key join of no rows is a frame, and counting the
        # added rows raises), so an empty pull never empties a window
        k_new = new.assign(**{c: "" for c in key if c not in new.columns})[key].agg("\x1f".join, axis=1)
        int((~k_new.isin(set())).sum())
    stamp = _stamp(path)
    res = _merge_chunked(path, new, key, window, window_col)
    if res is None or _stamp(path) != stamp:   # rows that did not cut cleanly, or the file changed between the reads
        return _merge_in_memory(path, new, key, window, window_col)
    out_text, stats = res
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.writelines(out_text)
    tmp.replace(path)
    return stats


def _clean(new: pd.DataFrame) -> pd.DataFrame:
    """Every value as text, missing ones as ""."""
    return new.astype(object).where(new.notna(), "").astype(str).replace({"nan": "", "None": "", "NaT": "", "<NA>": ""})  # pandas 3 keeps NaN through astype(str)


def _stamp(path: Path):
    st = path.stat()
    return st.st_mtime_ns, st.st_size


def _chunks(path: Path):
    from core.engine.products import normalize  # older files call product_group "metal"
    with pd.read_csv(path, dtype=str, keep_default_na=False, chunksize=CHUNK_ROWS) as reader:
        for ch in reader:
            yield normalize(ch)


def _records(text: str, n: int) -> list[str] | None:
    """The CSV text to_csv wrote for n rows, one string per row (its line end kept). A value with a line break inside
    is quoted, so a row ends at a line end with an even count of quote marks before it. None when it is not n rows."""
    term = os.linesep
    parts = text.split(term)
    if parts[-1] != "":
        return None
    parts.pop()
    if '"' not in text:
        recs = [p + term for p in parts]
    else:
        recs, cur, q = [], [], 0
        for p in parts:
            cur.append(p)
            q += p.count('"')
            if q % 2 == 0:
                recs.append(term.join(cur) + term)
                cur, q = [], 0
        if cur:
            return None
    return recs if len(recs) == n else None


def _merge_chunked(path: Path, new: pd.DataFrame, key: list[str], window, window_col) -> tuple[list[str], dict] | None:
    """(the new file's text as a list of strings, counts), or None to let _merge_in_memory do it."""
    import numpy as np
    first = True
    cols: list[str] = []
    extra: list[str] = []
    k_new = set_new = h_new = None
    need: list[str] = []
    h_old: dict = {}
    old_hits: set = set()
    keeps, kept = [], []
    dropped = n_old = 0
    for ch in _chunks(path):
        if first:
            first = False
            cols = list(ch.columns)
            extra = [c for c in new.columns if c not in cols]
            cols += extra
            new = new.copy()
            for c in cols:
                if c not in new.columns:
                    new[c] = ""
            new = new[cols]
            k_new = join_cols(new, key)
            set_new = set(k_new)
            h_new = row_hash(new)
            need = list(dict.fromkeys([*key, *([window_col] if window_col and window_col in cols else [])]))
        for c in extra:
            ch[c] = ""
        n_old += len(ch)
        k = join_cols(ch, key)
        hit = k.isin(set_new)
        keep = ~hit
        if window and window_col:
            lo, hi = window
            in_win = (ch[window_col] >= lo) & (ch[window_col] <= hi)
            dropped += int((keep & in_win).sum())  # the source no longer returns these rows for the window it re-sent
            keep &= ~in_win
        if hit.any():
            h_old.update(zip(k[hit], row_hash(ch[hit])))
            old_hits.update(k[hit])
        keeps.append(keep.to_numpy())
        kept.append(ch.loc[keep, need].reset_index(drop=True))
    if not n_old:
        return None   # a file with a header only: the whole-file merge lands `new` as it is
    changed = sum(1 for k, h in zip(k_new, h_new) if k in h_old and h_old[k] != h)
    added = int((~k_new.isin(old_hits)).sum())
    n_keep = sum(len(x) for x in kept)
    small = pd.concat([*kept, new[need].reset_index(drop=True)], ignore_index=True)
    del kept
    sort_cols = [c for c in (window_col, *key) if c and c in cols]
    order = small.drop_duplicates(key, keep="last").sort_values(sort_cols, kind="stable").index.to_numpy()
    del small
    rank = np.full(n_keep + len(new), -1, dtype=np.int64)
    rank[order] = np.arange(len(order), dtype=np.int64)
    slots: list = [None] * len(order)

    def place(rows: pd.DataFrame, ranks) -> bool:
        if not len(rows):
            return True
        recs = _records(rows.to_csv(index=False, header=False), len(rows))
        if recs is None:
            return False
        for r, t in zip(ranks, recs):
            slots[r] = t
        return True

    pos = 0
    for ch, keep in zip(_chunks(path), keeps):
        if len(ch) != len(keep):
            return None
        for c in extra:
            ch[c] = ""
        rows = ch.loc[keep, cols]
        rk = rank[pos:pos + len(rows)]
        pos += len(rows)
        if not place(rows[rk >= 0], rk[rk >= 0]):
            return None
    rk = rank[n_keep:]
    if pos != n_keep or not place(new[rk >= 0], rk[rk >= 0]) or any(s is None for s in slots):
        return None
    header = pd.DataFrame(columns=cols).to_csv(index=False)
    return [header, *slots], {"added": added, "changed": changed, "dropped": dropped, "total": len(order)}


def _merge_in_memory(path: Path, new: pd.DataFrame, key: list[str], window, window_col) -> dict:
    """The whole-file merge: the old file read at once. For a new file, an empty one, or when the chunked merge cannot
    cut the rows cleanly. `new` is already cleaned by merge_rows."""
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
        k_old = join_cols(old, key)
        k_new = join_cols(new, key)
        hit = k_old.isin(set(k_new))
        keep = ~hit
        dropped = 0
        if window and window_col:
            lo, hi = window
            in_win = (old[window_col] >= lo) & (old[window_col] <= hi)
            dropped = int((keep & in_win).sum())  # the source no longer returns these rows for the window it re-sent
            keep &= ~in_win
        h_old = dict(zip(k_old[hit], row_hash(old[hit])))   # only the rows `new` replaces can count as changed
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
