"""Record real database & ledger writes in tests and validate traces against Golden Path specs (ADR-005).

Provides deterministic conformance checking tying real DuckDB (`warehouse.duckdb`),
SQLite (`memory.db`, `alwayson.db`, `crm.sqlite`), and JSONL (`access_log.jsonl`,
`expert/inputs.jsonl`, `push_log.jsonl`) writes directly to each GP1..GP8 state machine.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import duckdb
from core.common import safe_float
from core.memory.episodic_ledger import verify_chain


def _as_int(val: object, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    try:
        return int(str(val))
    except ValueError:
        return default


@dataclass(frozen=True)
class TraceViolation:
    path_id: str
    invariant: str
    detail: str
    fix: str


def _empty_events() -> list[dict[str, object]]:
    return []


@dataclass
class WriteTraceRecorder:
    """Captures real state snapshots & writes for a brand workspace during an E2E test."""

    path_id: str
    brand_root: Path
    events: list[dict[str, object]] = field(default_factory=_empty_events)

    def record(self, action: str, **fields: object) -> None:
        self.events.append({"action": action, **fields})

    def snapshot_duckdb_ledger(self) -> list[dict[str, object]]:
        wh = self.brand_root / "warehouse.duckdb"
        if not wh.is_file():
            return []
        con = duckdb.connect(str(wh), read_only=True)
        try:
            tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
            if "decision_ledger" not in tables:
                return []
            broken_seqs = verify_chain(con)
            ok = len(broken_seqs) == 0
            reason = f"broken seqs: {broken_seqs}" if broken_seqs else "ok"
            rows = con.execute(
                "SELECT seq, ticket_id, event_type, actor, payload FROM decision_ledger ORDER BY seq"
            ).fetchall()
            out: list[dict[str, object]] = [
                {
                    "seq": int(r[0]),
                    "ticket_id": str(r[1]),
                    "event_type": str(r[2]),
                    "actor": str(r[3]),
                    "payload": str(r[4]),
                    "chain_ok": ok,
                    "chain_reason": reason,
                }
                for r in rows
            ]
            self.record("duckdb_ledger_snapshot", rows=len(out), chain_ok=ok, chain_reason=reason)
            return out
        finally:
            con.close()

    def snapshot_memory_facts(self) -> list[dict[str, object]]:
        db = self.brand_root / "memory" / "memory.db"
        if not db.is_file():
            return []
        con = sqlite3.connect(str(db))
        try:
            cur = con.execute("SELECT id, status, source, statement FROM facts")
            rows: list[dict[str, object]] = [
                {"id": str(r[0]), "status": str(r[1]), "source": str(r[2]), "statement": str(r[3])}
                for r in cur.fetchall()
            ]
            self.record("sqlite_memory_snapshot", count=len(rows))
            return rows
        finally:
            con.close()

    def snapshot_jsonl(self, rel_path: str) -> list[dict[str, object]]:
        p = self.brand_root / rel_path
        if not p.is_file():
            return []
        rows: list[dict[str, object]] = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            parsed: object = json.loads(line)
            if isinstance(parsed, dict):
                rows.append({str(k): v for k, v in cast(dict[object, object], parsed).items()})
        self.record("jsonl_snapshot", file=rel_path, count=len(rows))
        return rows


def check_gp1_auth_trace(recorder: WriteTraceRecorder) -> list[TraceViolation]:
    """Check GP1_AuthBrandWall invariants against recorded HTTP & access_log writes."""
    violations: list[TraceViolation] = []
    for ev in recorder.events:
        if (
            ev.get("action") == "money_endpoint_check"
            and ev.get("see_money") is False
            and ev.get("status") == 200
            and ev.get("leaked_money") is True
        ):
            violations.append(
                TraceViolation(
                    "GP-1",
                    "NoMoneyLeak",
                    f"User without money visibility received money fields on {ev.get('path')}",
                    "Enforce ctx['nomoney'] check and access.scrub() before returning response.",
                )
            )
        if ev.get("action") == "brand_wall_check" and ev.get("cross_brand_leaked") is True:
            violations.append(
                TraceViolation(
                    "GP-1",
                    "NoBrandWallBreach",
                    f"Non-owner saw sibling brand data on {ev.get('path')}",
                    "Confine route to active BrandScope for non-owner roles.",
                )
            )
    return violations


def check_gp2_sync_trace(recorder: WriteTraceRecorder) -> list[TraceViolation]:
    """Check GP2_OnboardingSync invariants against real DuckDB warehouse writes."""
    violations: list[TraceViolation] = []
    before_ledger = next((_as_int(e.get("rows")) for e in recorder.events if e.get("action") == "ledger_before_sync"), 0)
    after_ledger = next(
        (_as_int(e.get("rows")) for e in recorder.events if e.get("action") == "ledger_after_sync"),
        before_ledger,
    )
    if after_ledger < before_ledger:
        violations.append(
            TraceViolation(
                "GP-2",
                "LedgerPreserved",
                f"Sync reduced decision_ledger rows from {before_ledger} to {after_ledger}",
                "Ensure models.build() never drops or truncates main.decision_ledger.",
            )
        )
    return violations


def check_gp3_ledger_trace(recorder: WriteTraceRecorder, ledger_rows: list[dict[str, object]]) -> list[TraceViolation]:
    """Check GP3_DecisionLedger invariants against real DuckDB decision_ledger writes."""
    violations: list[TraceViolation] = []
    for row in ledger_rows:
        if row.get("chain_ok") is False:
            violations.append(
                TraceViolation(
                    "GP-3",
                    "ChainAlwaysIntact",
                    f"decision_ledger hash chain broken: {row.get('chain_reason')}",
                    "Never mutate decision_ledger directly; append only via episodic_ledger.append_event().",
                )
            )
            break
    by_ticket: dict[str, list[str]] = {}
    for row in ledger_rows:
        tid = str(row["ticket_id"])
        by_ticket.setdefault(tid, []).append(str(row["event_type"]))
    for tid, evs in by_ticket.items():
        if "executed" in evs and "approved" not in evs:
            violations.append(
                TraceViolation(
                    "GP-3",
                    "BlockedNeverExecuted",
                    f"Ticket {tid} reached executed without approved event: {evs}",
                    "Require an approved ledger row before deploy.execute() runs live.",
                )
            )
    return violations


def check_gp4_memory_trace(facts: list[dict[str, object]]) -> list[TraceViolation]:
    """Check GP4_AlwaysOnMemory invariants against real SQLite memory.db writes."""
    violations: list[TraceViolation] = []
    for f in facts:
        if f.get("source") in ("run", "reflect") and f.get("status") == "active":
            violations.append(
                TraceViolation(
                    "GP-4",
                    "OwnerFactsProtected",
                    f"Agent-sourced fact {f.get('id')} bypassed candidate status into active",
                    "Force status='candidate' for source in ('run', 'reflect') in agent_memory.py.",
                )
            )
    return violations


def check_gp5_launch_capi_trace(recorder: WriteTraceRecorder) -> list[TraceViolation]:
    """Check GP5_LaunchCapiSim invariants against recorded launch & CAPI checks."""
    violations: list[TraceViolation] = []
    for ev in recorder.events:
        if ev.get("action") == "publish_attempt" and ev.get("mode") != "publish" and ev.get("succeeded") is True:
            violations.append(
                TraceViolation(
                    "GP-5",
                    "PublishRequiresPublishMode",
                    f"Publish succeeded while mode={ev.get('mode')}",
                    "Reject publish_campaign() unless mode == 'publish' and autonomy != 'draft_only'.",
                )
            )
        if ev.get("action") == "capi_switch_attempt" and _as_int(ev.get("gates_passed")) < 4 and ev.get("on") is True:
            violations.append(
                TraceViolation(
                    "GP-5",
                    "CapiRequiresAllFourGates",
                    "CAPI switch turned ON with fewer than 4 gates passing",
                    "Require all 4 fresh gates in core/capi/send.py:set_switch().",
                )
            )
    return violations


def check_gp6_claim_trace(recorder: WriteTraceRecorder) -> list[TraceViolation]:
    """Check GP6_BrandBrainClaim invariants."""
    violations: list[TraceViolation] = []
    for ev in recorder.events:
        if ev.get("action") == "claim_check" and _as_int(ev.get("repair_rounds")) > 1:
            violations.append(
                TraceViolation(
                    "GP-6",
                    "MaxOneRepairRound",
                    f"ai_writer exceeded 1 repair round ({ev.get('repair_rounds')})",
                    "Cap repair loop to 1 pass and flag remaining open_issues.",
                )
            )
    return violations


def check_gp7_draft_trace(recorder: WriteTraceRecorder) -> list[TraceViolation]:
    """Check GP7_GrowthDraftSafety invariants."""
    violations: list[TraceViolation] = []
    for ev in recorder.events:
        if ev.get("action") == "retention_push" and ev.get("sent_to_customers") is True:
            violations.append(
                TraceViolation(
                    "GP-7",
                    "NeverSendsToCustomers",
                    "Retention push attempted live customer send instead of draft creation",
                    "Restrict messaging_platforms.py strictly to template/draft endpoints.",
                )
            )
        if ev.get("action") == "retention_push" and ev.get("pushed") is True and ev.get("confirmed") is not True:
            violations.append(
                TraceViolation(
                    "GP-7",
                    "PushRequiresAllGates",
                    "Retention draft pushed without confirm=True",
                    "Require confirm=True, lint_ok, and writes_enabled before pushing draft.",
                )
            )
    return violations


def check_gp8_founder_trace(recorder: WriteTraceRecorder) -> list[TraceViolation]:
    """Check GP8_FounderInventory invariants."""
    violations: list[TraceViolation] = []
    for ev in recorder.events:
        if ev.get("action") == "balance_sheet":
            delta = abs(safe_float(ev.get("delta"), default=0.0))
            if delta > 0.05:
                violations.append(
                    TraceViolation(
                        "GP-8",
                        "BalanceSheetBalances",
                        f"Balance sheet out of balance by {delta}",
                        "Tie Assets - (Liabilities + Equity) within 0.05 in core/engine/founder.py.",
                    )
                )
    return violations
