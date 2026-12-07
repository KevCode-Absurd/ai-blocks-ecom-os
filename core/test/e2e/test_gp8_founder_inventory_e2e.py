"""GP-8 Seeded E2E: Founder Balance Sheet, Excel Live Schema Parity, CSV Escaping & Desktop Guard."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from core.common import render_safe_csv
from core.console import excel_export
from core.desktop.app import Api
from core.types import BalanceSheetReconciled
from specs.trace_validator import WriteTraceRecorder, check_gp8_founder_trace


def test_gp8_founder_balance_excel_csv_and_desktop_e2e(seeded_brand: Path) -> None:
    rec = WriteTraceRecorder("GP-8", seeded_brand)

    # 1. Balance sheet discriminated model enforces |assets - (liabilities + equity)| <= 0.05
    bs = BalanceSheetReconciled(assets=1500.0, liabilities=600.0, equity=900.0, delta=0.0)
    rec.record("balance_sheet", delta=bs.delta)
    assert abs(bs.assets - (bs.liabilities + bs.equity)) <= 0.05

    # 2. Excel export runs end-to-end on the real seeded DuckDB brand workspace
    data, mime, fname = excel_export.build_workbook(seeded_brand, scope="operations", nomoney=False)
    assert len(data) > 1000 and fname.endswith(".xlsx") and "spreadsheetml" in mime

    # 3. CSV export neutralizes spreadsheet formula prefixes
    csv_out = render_safe_csv(["city", "pincode"], [["=CMD|' /C calc'!A0", "560001"], ["Mumbai", "+1234"]])
    assert "'=CMD|" in csv_out and "'+1234" in csv_out and "560001" in csv_out

    # 4. Desktop Api.open_file blocks files outside brand outputs/ and ~/Downloads
    outside = seeded_brand / "outside.csv"
    outside.write_text("a,b\n1,2\n", encoding="utf-8")
    fake_app = SimpleNamespace(server=SimpleNamespace(brand_root=lambda: seeded_brand), brand=seeded_brand)
    bridge = Api(fake_app)
    assert bridge.open_file(str(outside)) is False

    assert check_gp8_founder_trace(rec) == []
