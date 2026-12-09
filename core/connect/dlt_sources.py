"""dlt sources: landing files -> raw.* tables in the brand's warehouse.duckdb (dlt = Apache 2.0, pure Python).

Four sources, one per kind of data:
    meta_source      every Meta file in meta/ (daily, monthly, breakdowns, structure, creatives, activity log)
    store_source     inputs/order_lines.csv, inputs/store_monthly.csv, inputs/sales_by_category_monthly.csv, and the optional
                     inputs/shipments.csv (contract columns only, one row per order: core/engine/shipping.clean)
    costs_source     inputs/category_margins.csv, inputs/sku_cogs.csv, inputs/cost_assumptions.csv
    calendar_source  inputs/sales_calendar.csv, inputs/business_tracker/*.csv

Only new or changed rows are loaded. Each row carries _row_key (its fixed key) and _row_hash (its content); before a
load the resource reads the hashes already in the warehouse and yields only rows whose hash is new. dlt then merges on
_row_key, so loading the same file twice adds nothing, and a row Meta restated (late purchases) replaces the old one.
Values land as text; core/memory/models.py casts them into the typed core tables.
"""

from __future__ import annotations

import os
from pathlib import Path

import dlt
import pandas as pd

from core.connect.landing import join_cols, read, row_hash
from core.memory.warehouse import open_db

os.environ.setdefault("RUNTIME__DLTHUB_TELEMETRY", "false")

# file in meta/ -> (raw table, key columns). Breakdown files not listed get their key from BREAKDOWN_DIMS.
META_FILES: dict[str, tuple[str, list[str]]] = {
    "insights_account_daily.csv": ("meta_account_daily", ["date_start"]),
    "insights_campaign_daily.csv": ("meta_campaign_daily", ["date_start", "campaign_id"]),
    "insights_adset_daily.csv": ("meta_adset_daily", ["date_start", "adset_id"]),
    "insights_ad_daily.csv": ("meta_ad_daily", ["date_start", "ad_id"]),
    "insights_campaign_monthly.csv": ("meta_campaign_monthly", ["month", "campaign_id"]),
    "insights_adset_monthly.csv": ("meta_adset_monthly", ["month", "adset_id"]),
    "insights_ad_monthly.csv": ("meta_ad_monthly", ["month", "ad_id"]),
    "campaigns.csv": ("meta_campaigns", ["campaign_id"]),
    "adsets.csv": ("meta_adsets", ["adset_id"]),
    "ads.csv": ("meta_ads", ["ad_id"]),
    "creatives.csv": ("meta_creatives", ["ad_id"]),
    "audiences.csv": ("meta_audiences", ["audience_id"]),
    "activity_log.csv": ("meta_activity_log", ["*"]),  # no id from Meta: the whole row is the key
    "ad_rankings.csv": ("meta_ad_rankings", ["snapshot_date", "ad_id"]),  # one snapshot of the last 7 days per day
}
BREAKDOWN_DIMS = ["month", "date_start", "campaign_id", "adset_id", "ad_id", "age", "gender", "publisher_platform",
                  "platform_position", "device_platform", "region", "asset_type", "asset_id"]
STORE_FILES = {
    "order_lines.csv": ("store_order_lines", ["order_id", "line_id"]),
    "store_monthly.csv": ("store_monthly_report", ["month"]),
    "store_daily.csv": ("store_daily_report", ["date"]),                 # daily truth from the store's Metabase
    "sales_by_category_monthly.csv": ("store_sales_by_category_monthly", ["month", "product_group", "product_type"]),
}
# Optional shipping data (core/engine/shipping.py): cleaned to the contract's columns before it lands, so a courier
# export's names, phones and street addresses never reach the warehouse.
SHIPPING_FILES = {"shipments.csv": ("store_shipments", ["order_id"])}
COST_FILES = {
    "category_margins.csv": ("cost_category_margins", ["product_group", "product_type"]),
    "sku_cogs.csv": ("cost_sku_cogs", ["sku", "valid_from"]),
    "cost_assumptions.csv": ("cost_assumptions", ["key", "valid_from"]),   # valid_from optional: blank = from the start
}
CALENDAR_FILES = {
    "sales_calendar.csv": ("sales_calendar", ["event_name", "start_date"]),
    "business_tracker/monthly_tracker.csv": ("biz_monthly_tracker", ["month"]),
    "business_tracker/targets_2026.csv": ("biz_targets", ["month"]),
}


def breakdown_key(cols: list[str]) -> list[str]:
    return [c for c in BREAKDOWN_DIMS if c in cols]


def _existing_hashes(db: Path, table: str) -> dict[str, str]:
    if not db.exists():
        return {}
    con = open_db(str(db), read_only=True)
    try:
        ok = con.execute("SELECT 1 FROM information_schema.tables WHERE table_schema='raw' AND table_name=?", [table]).fetchone()
        return dict(con.execute(f'SELECT _row_key, _row_hash FROM raw."{table}"').fetchall()) if ok else {}
    finally:
        con.close()


def prepare(df: pd.DataFrame, key: list[str]) -> pd.DataFrame:
    df = df.copy()
    if "valid_from" in key and "valid_from" not in df.columns:   # optional date column: blank = from the start
        df["valid_from"] = ""
    key = list(df.columns) if key == ["*"] else key
    missing = [k for k in key if k not in df.columns]
    if missing:
        raise ValueError(f"key columns {missing} not in file")
    df["_row_hash"] = row_hash(df)
    df["_row_key"] = join_cols(df, key) if len(key) > 1 else df[key[0]]
    if key == list(df.columns[:-2]):  # whole-row key: use the hash, it is shorter
        df["_row_key"] = df["_row_hash"]
    dup = df["_row_key"].duplicated(keep=False)
    if dup.any():
        raise ValueError(f"{int(dup.sum())} rows share a key {key}: fix the file before loading")
    return df


# Small files where the file itself is the truth (an owner can delete a row): the table is replaced whenever the file
# changes, so a removed calendar event or cost row also leaves the warehouse. Everything else merges and keeps history.
REPLACE_TABLES = {"sales_calendar", "biz_monthly_tracker", "biz_targets", "cost_category_margins", "cost_sku_cogs",
                  "cost_assumptions", "store_monthly_report", "store_sales_by_category_monthly", "store_shipments"}


def file_resource(path: Path, table: str, key: list[str], db: Path, full: bool = False, clean=None):
    """A dlt resource that yields only the new or changed rows of one landing file (or, for REPLACE_TABLES, the whole
    file when anything in it changed). `clean(df) -> df` reshapes the file first (its columns are then the header)."""

    def read_clean(p):
        df = read(p)
        return clean(df) if clean is not None and df is not None else df

    if not path.exists():
        header = []
    elif clean is not None:
        header = list(read_clean(path).columns)
    else:
        header = list(pd.read_csv(path, nrows=0).columns)
    # Every column lands as text, even one that is empty today (dlt would otherwise leave it out until it has a value).
    hints = {c: {"data_type": "text"} for c in [*header, "_row_key", "_row_hash"]}
    replace = table in REPLACE_TABLES
    if replace and not full and path.exists():
        # dlt empties every replace table that takes part in a run, even if it sends no rows: an unchanged file stays out.
        cur = read_clean(path)
        if cur is not None and not cur.empty:
            cur = prepare(cur, key)
            if dict(zip(cur["_row_key"], cur["_row_hash"])) == _existing_hashes(db, table):
                return None

    @dlt.resource(name=table, primary_key="_row_key", write_disposition="replace" if replace else "merge", columns=hints)
    def rows():
        df = read_clean(path)
        if df is None or df.empty:
            return
        df = prepare(df, key)
        seen = {} if full else _existing_hashes(db, table)
        if replace:
            if full or dict(zip(df["_row_key"], df["_row_hash"])) != seen:
                yield df.replace({"": None}).to_dict("records")
            return
        if seen:
            df = df[[seen.get(k) != h for k, h in zip(df["_row_key"], df["_row_hash"])]]
        if not df.empty:
            yield df.replace({"": None}).to_dict("records")

    return rows


def _resources(folder: Path, files: dict, db: Path, full: bool):
    for rel, (table, key) in files.items():
        p = folder / rel
        if p.exists():
            r = file_resource(p, table, key, db, full)
            if r is not None:
                yield r


@dlt.source(name="meta")
def meta_source(brand_root: Path, db: Path, full: bool = False):
    meta = brand_root / "meta"
    yield from _resources(meta, META_FILES, db, full)
    for p in sorted(meta.glob("insights_*.csv")):
        if p.name in META_FILES:
            continue
        cols = list(read(p).columns)
        yield file_resource(p, "meta_" + p.stem.removeprefix("insights_"), breakdown_key(cols), db, full)


@dlt.source(name="store")
def store_source(brand_root: Path, db: Path, full: bool = False):
    yield from _resources(brand_root / "inputs", STORE_FILES, db, full)
    from core.engine.shipping import clean
    for rel, (table, key) in SHIPPING_FILES.items():
        p = brand_root / "inputs" / rel
        if p.exists():
            r = file_resource(p, table, key, db, full, clean=clean)
            if r is not None:
                yield r


@dlt.source(name="costs")
def costs_source(brand_root: Path, db: Path, full: bool = False):
    yield from _resources(brand_root / "inputs", COST_FILES, db, full)


@dlt.source(name="calendar")
def calendar_source(brand_root: Path, db: Path, full: bool = False):
    yield from _resources(brand_root / "inputs", CALENDAR_FILES, db, full)


SOURCES = {"meta": meta_source, "store": store_source, "costs": costs_source, "calendar": calendar_source}


def load(brand_root: Path, only: list[str] | None = None, full: bool = False) -> dict:
    """Run the dlt pipeline for one brand. State lives in clients/<brand>/.dlt/, the data in its warehouse.duckdb."""
    brand_root = Path(brand_root).resolve()
    db = brand_root / "warehouse.duckdb"
    pipe = dlt.pipeline(pipeline_name="aib_" + brand_root.name.replace("-", "_"),
                        pipelines_dir=str(brand_root / ".dlt"),
                        destination=dlt.destinations.duckdb(str(db)), dataset_name="raw")
    counts: dict[str, int] = {}
    for name in only or list(SOURCES):
        info = pipe.run(SOURCES[name](brand_root, db, full))
        info.raise_on_failed_jobs()
        for table, n in (pipe.last_trace.last_normalize_info.row_counts or {}).items():
            if not table.startswith("_dlt"):
                counts[table] = counts.get(table, 0) + n
        if name == "store":
            counts |= prune(brand_root, db)
    return counts


def prune(brand_root: Path, db: Path) -> dict[str, int]:
    """Store files are the truth for orders: a row that left the file (an order re-pulled under a fixed id, a
    cancelled order the store no longer reports) leaves the warehouse too. merge alone never deletes."""
    out = {}
    if not db.exists():
        return out
    con = open_db(str(db))
    try:
        for rel, (table, key) in STORE_FILES.items():
            path = brand_root / "inputs" / rel
            if table in REPLACE_TABLES or not path.exists():
                continue
            ok = con.execute("SELECT 1 FROM information_schema.tables WHERE table_schema='raw' AND table_name=?", [table]).fetchone()
            df = read(path)
            if not ok or df is None or df.empty:
                continue
            keys = pd.DataFrame({"k": prepare(df, key)["_row_key"]})
            con.register("_keep", keys)
            gone = con.execute(f'SELECT count(*) FROM raw."{table}" WHERE _row_key NOT IN (SELECT k FROM _keep)').fetchone()[0]
            if gone:
                con.execute(f'DELETE FROM raw."{table}" WHERE _row_key NOT IN (SELECT k FROM _keep)')
                out[f"removed:{table}"] = int(gone)
            con.unregister("_keep")
    finally:
        con.close()
    return out
