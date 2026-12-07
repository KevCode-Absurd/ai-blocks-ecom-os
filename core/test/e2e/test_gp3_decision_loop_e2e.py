"""GP-3 Seeded E2E: Decision Loop, Hash-Chained Ledger, Blocked Ticket Guard & MCP Whitelist."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest
from core.act import approvals, mcp_runner, notify
from core.console import api
from core.memory.episodic_ledger import append_event
from specs.trace_validator import WriteTraceRecorder, check_gp3_ledger_trace


def test_gp3_decision_ledger_and_guardrails_e2e(seeded_brand: Path) -> None:
    rec = WriteTraceRecorder("GP-3", seeded_brand)

    # 1. Seed a BLOCKed ticket and a PASS ticket in outputs/act/daily_run.json + tickets.json
    daily_doc = {
        "day": "2026-11-15",
        "dry_run": True,
        "tickets": [
            {"ticket_id": "T-BLK-1", "route": "blocked", "action": "budget_up", "entity": "Camp A", "why": "tracking broken"},
            {"ticket_id": "T-OK-1", "route": "ask_owner", "action": "pause_ad", "entity": "Ad B", "why": "poor ROAS"},
        ],
    }
    (seeded_brand / "outputs" / "act" / "daily_run.json").write_text(json.dumps(daily_doc), encoding="utf-8")
    (seeded_brand / "outputs" / "act" / "tickets.json").write_text(json.dumps(daily_doc["tickets"]), encoding="utf-8")

    # 2. Console decide() refuses approving BLOCKed tickets
    with pytest.raises(ValueError, match="BLOCKED"):
        api.decide(seeded_brand, "T-BLK-1", "approved", "owner", "try anyway")

    # 3. Console decide() records valid approval into real DuckDB hash-chained ledger
    res = api.decide(seeded_brand, "T-OK-1", "approved", "owner", "confirmed poor ROAS")
    assert res["ok"] is True

    # 4. Signed link approval enforces allowed_approvers
    secret = "super-secret-signing-key-32bytes"
    tok = notify.sign_link(secret, "T-LINK-1", "approved")
    con = duckdb.connect(str(seeded_brand / "warehouse.duckdb"))
    try:
        denied = approvals.handle_link(con, tok, secret, "impostor@evil.test", "email", allowed_approvers={"owner@brand.test"})
        assert denied["status"] == 403
        ok = approvals.handle_link(con, tok, secret, "owner@brand.test", "email", allowed_approvers={"owner@brand.test"}, root=seeded_brand)
        assert ok["ok"] is True
        append_event(con, ticket_id="T-OK-1", event_type="executed", actor="deployer", payload={"dry_run": True})
    finally:
        con.close()

    # 5. MCP runner rejects bool True disguised as int daily_budget
    with pytest.raises(mcp_runner.Refused):
        mcp_runner.check_allowed(
            "ads_update_entity",
            {"ad_account_id": "123456", "entity_type": "campaign", "entity_id": "999", "fields": json.dumps({"daily_budget": True})},
        )

    # 6. Validate real DuckDB decision_ledger rows against GP-3 formal invariants
    ledger_rows = rec.snapshot_duckdb_ledger()
    assert len(ledger_rows) >= 3
    assert check_gp3_ledger_trace(rec, ledger_rows) == []
