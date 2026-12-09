"""The Oracle's own database: settings versions, the prediction ledger and its scores (PRD 19, section 8).

Kept in `outputs/oracle/oracle.duckdb`, apart from the warehouse, so a sync never waits on the Oracle and the
Oracle never writes to the warehouse.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from core.memory.warehouse import open_db

SCHEMA = [
    """create table if not exists oracle_versions (
        version varchar primary key, made_at timestamp, champion boolean, params_json varchar, report_json varchar)""",
    """create table if not exists oracle_predictions (
        pred_id varchar primary key, made_at timestamp, as_of date, version varchar, model varchar,
        channel varchar, level varchar, entity_id varchar, entity_name varchar, pool varchar,
        horizon integer, start_date date, end_date date, scenario varchar,
        assumed_spend double, pred_roas double, p10 double, p50 double, p90 double, naive_roas double)""",
    """create table if not exists oracle_scores (
        pred_id varchar primary key, scored_at timestamp, actual_spend double, actual_revenue double,
        pred_revenue_at_actual_spend double, naive_revenue_at_actual_spend double, inside_range boolean)""",
]


def path(root: Path) -> Path:
    p = Path(root) / "outputs" / "oracle"
    p.mkdir(parents=True, exist_ok=True)
    return p / "oracle.duckdb"


def connect(root: Path, tries: int = 10) -> duckdb.DuckDBPyConnection:
    """Open the ledger. Another process (the daily job, or the console) may hold it for a moment, so wait a little."""
    last: Exception | None = None
    for _ in range(tries):
        try:
            con = open_db(str(path(root)))
            for s in SCHEMA:
                con.execute(s)
            return con
        except duckdb.IOException as e:
            last = e
            time.sleep(0.5)
    raise RuntimeError(f"The Oracle ledger is busy: {last}")


def report_path(root: Path) -> Path:
    return path(root).parent / "report.json"


def save_report(root: Path, report: dict[str, Any]) -> None:
    report_path(root).write_text(json.dumps(report, default=str), encoding="utf-8")


def load_report(root: Path) -> dict[str, Any] | None:
    p = report_path(root)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def champion(root: Path) -> dict[str, Any] | None:
    if not path(root).exists():
        return None
    con = connect(root)
    try:
        r = con.execute("select version, params_json from oracle_versions where champion order by made_at desc limit 1").fetchone()
    finally:
        con.close()
    return {"version": r[0], "params": json.loads(r[1])} if r else None


def save_version(root: Path, version: str, params: dict[str, Any], report: dict[str, Any], promote: bool) -> None:
    con = connect(root)
    try:
        if promote:
            con.execute("update oracle_versions set champion = false")
        con.execute("insert or replace into oracle_versions values (?, ?, ?, ?, ?)",
                    [version, datetime.now(), promote, json.dumps(params), json.dumps(report, default=str)])
    finally:
        con.close()
