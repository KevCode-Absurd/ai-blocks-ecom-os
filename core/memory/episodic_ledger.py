"""Append-only, hash-chained decision ledger.

Every proposal, validator result, approval, execution and outcome is a new
row. Nothing is updated or deleted. Each row stores the SHA-256 of the row
before it, so verify_chain() catches any edit made outside this module.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

import duckdb

GENESIS = "0" * 64


def _row_hash(seq: int, ticket_id: str, event_type: str, skill: Optional[str], actor: str,
              autonomy_level: Optional[int], payload_json: str, created_at: str, prev_hash: str) -> str:
    material = json.dumps(
        [seq, ticket_id, event_type, skill, actor, autonomy_level, payload_json, created_at, prev_hash],
        separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def append_event(con: duckdb.DuckDBPyConnection, *, ticket_id: str, event_type: str, actor: str,
                 payload: dict[str, Any], skill: Optional[str] = None,
                 autonomy_level: Optional[int] = None) -> str:
    """Append one event and return its row hash."""
    con.execute("BEGIN TRANSACTION")
    try:
        last = con.execute("SELECT seq, row_hash FROM decision_ledger ORDER BY seq DESC LIMIT 1").fetchone()
        seq = (last[0] + 1) if last else 1
        prev_hash = last[1] if last else GENESIS
        created_at = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="microseconds")
        payload_json = _canonical(payload)
        row_hash = _row_hash(seq, ticket_id, event_type, skill, actor, autonomy_level, payload_json, created_at, prev_hash)
        con.execute(
            "INSERT INTO decision_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [seq, ticket_id, event_type, skill, actor, autonomy_level, payload_json, created_at, prev_hash, row_hash],
        )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return row_hash


def verify_chain(con: duckdb.DuckDBPyConnection) -> list[int]:
    """Return the seq numbers of rows whose hash or link is wrong (empty list = intact)."""
    rows = con.execute(
        "SELECT seq, ticket_id, event_type, skill, actor, autonomy_level, CAST(payload AS VARCHAR), "
        "strftime(created_at, '%Y-%m-%dT%H:%M:%S.%f'), prev_hash, row_hash FROM decision_ledger ORDER BY seq"
    ).fetchall()
    bad: list[int] = []
    expected_prev = GENESIS
    for seq, ticket_id, event_type, skill, actor, level, payload_json, created_at, prev_hash, row_hash in rows:
        recomputed = _row_hash(seq, ticket_id, event_type, skill, actor, level, payload_json, created_at, prev_hash)
        if prev_hash != expected_prev or recomputed != row_hash:
            bad.append(seq)
        expected_prev = row_hash
    return bad
