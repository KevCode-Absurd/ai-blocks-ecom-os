"""GP-2 Seeded E2E: Onboarding Intake, Safe Store Map & Warehouse Ledger Preservation."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from core.connect import store_map
from core.pack import intake
from specs.trace_validator import WriteTraceRecorder, check_gp2_sync_trace


def test_gp2_onboarding_intake_store_map_and_ledger_e2e(seeded_brand: Path) -> None:
    rec = WriteTraceRecorder("GP-2", seeded_brand)
    before = rec.snapshot_duckdb_ledger()
    rec.record("ledger_before_sync", rows=len(before))
    assert len(before) >= 1

    # 1. Intake google_sheet writes costs.route = "google_sheet" (not "csv")
    intake.record(
        seeded_brand,
        {
            "cogs_source": "google_sheet",
            "cogs_sheet": "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/edit",
        },
        by="owner",
    )
    applied = intake.apply(seeded_brand)
    assert "connections.yaml" in applied["wrote"] or "connections.yaml" in applied["review"]
    conn_txt = (seeded_brand / "connections.yaml").read_text(encoding="utf-8")
    assert "google_sheet" in conn_txt

    # 2. Safe store_map arithmetic computes price without pandas python eval
    df = pd.DataFrame([{"Order ID": "O1", "Date": "2026-11-15 10:00:00", "Gross": 1490.0, "Discount": 100.0}])
    mapped = store_map.apply(
        df,
        {"columns": {"order_id": "Order ID", "order_ts": "Date"}, "compute": {"price": "Gross - Discount"}},
        brand=seeded_brand.name,
    )
    assert float(mapped["price"].iloc[0]) == 1390.0

    # 3. Decision ledger row count is preserved across sync/intake activity
    after = rec.snapshot_duckdb_ledger()
    rec.record("ledger_after_sync", rows=len(after))
    assert check_gp2_sync_trace(rec) == []
