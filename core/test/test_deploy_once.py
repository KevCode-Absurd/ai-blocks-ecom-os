"""Exactly-once Meta writes (core/act/deploy.py): no second write for a ticket, an intent before every API write,
and a read-back instead of a blind retry after a crash mid-write. Meta is a fake; nothing leaves the machine."""

from __future__ import annotations

import json
from dataclasses import asdict

import pytest

from core.act import approvals, deploy
from core.memory.episodic_ledger import append_event, verify_chain
from core.memory.warehouse import connect, init_schema


@pytest.fixture()
def ws(tmp_path):
    con = connect(tmp_path / "warehouse.duckdb")
    init_schema(con)
    yield tmp_path, con
    con.close()


class FakeExecutor:
    """Stands in for ApiExecutor: counts writes, keeps the entity's live state, can die mid-write."""

    def __init__(self, live: dict, crash: bool = False):
        self.live, self.crash, self.writes = dict(live), crash, 0

    def run(self, plan: dict) -> list[dict]:
        self.writes += 1
        for c in plan["api"]:
            self.live.update({k: (v / 100 if k == "daily_budget" else v) for k, v in c["data"].items()})
        if self.crash:
            raise RuntimeError("the app stopped mid-write")
        return [{"success": True}]

    def read(self, entity_id: str, fields: list[str]) -> dict:
        return {**self.live, "_minor_units": False}


def ready(con, ticket: dict, live: dict) -> dict:
    approvals.record(con, ticket["ticket_id"], "approved", "owner", "console")
    return {"status": "ready", "why": "", "plan": asdict(deploy.build(ticket, live, "42"))}


def pause(tid="T-1"):
    return {"ticket_id": tid, "level": "campaign", "entity_id": "111", "action": "pause"}


def budget(tid="T-B"):
    return {"ticket_id": tid, "level": "adset", "entity_id": "222", "action": "scale", "proposed_daily_budget": 1200}


def events(con, tid: str) -> list[tuple]:
    return con.execute("SELECT event_type, json_extract_string(payload, '$.kind'), json_extract_string(payload, '$.route') "
                       "FROM decision_ledger WHERE ticket_id = ? ORDER BY seq", [tid]).fetchall()


def test_intent_then_executed_then_verified(ws):
    root, con = ws
    ex = FakeExecutor({"status": "ACTIVE"})
    r = deploy.execute(con, root, ready(con, pause(), {"status": "ACTIVE"}), dry_run=False, executor=ex)
    assert r == {"done": True, "verified": True, "mismatches": []}
    ev = events(con, "T-1")
    assert ev[-3:] == [("note", "intent", None), ("executed", None, "api"), ("outcome", "verified", None)]
    intent = json.loads(con.execute("SELECT CAST(payload AS VARCHAR) FROM decision_ledger WHERE ticket_id='T-1' "
                                    "AND json_extract_string(payload, '$.kind') = 'intent'").fetchone()[0])
    assert intent["before"] == {"status": "ACTIVE"} and intent["after"] == {"status": "PAUSED"} and intent["intent_id"]
    assert deploy.executed_record(con, "T-1")["intent_id"] == intent["intent_id"]
    assert verify_chain(con) == []


def test_second_execute_never_calls_meta(ws):
    root, con = ws
    prep = ready(con, budget(), {"daily_budget": 1000})
    ex = FakeExecutor({"daily_budget": 1000})
    assert deploy.execute(con, root, prep, dry_run=False, executor=ex)["done"] is True
    again = deploy.execute(con, root, prep, dry_run=False, executor=ex)
    assert again["done"] is False and again["already"] is True and again["why"].startswith("already made ")
    assert ex.writes == 1
    assert [e[0] for e in events(con, "T-B")].count("executed") == 1
    # the connector route refuses too: nothing is queued for a ticket already made
    q = deploy.execute(con, root, prep, dry_run=False, executor=None)
    assert q["already"] is True and not (root / "outputs/act/mcp_queue.json").exists()


def test_dry_run_is_unaffected_after_a_write(ws):
    root, con = ws
    prep = ready(con, pause(), {"status": "ACTIVE"})
    deploy.execute(con, root, prep, dry_run=False, executor=FakeExecutor({"status": "ACTIVE"}))
    r = deploy.execute(con, root, prep, dry_run=True)
    assert r["dry_run"] is True and (root / "outputs/act/dry_run/T-1.json").exists()


def test_crash_mid_write_then_retry_reconciles_without_writing(ws):
    root, con = ws
    prep = ready(con, budget(), {"daily_budget": 1000})
    ex = FakeExecutor({"daily_budget": 1000}, crash=True)
    with pytest.raises(RuntimeError):
        deploy.execute(con, root, prep, dry_run=False, executor=ex)
    assert deploy.open_intent(con, "T-B")["after"] == {"daily_budget": 1200.0}
    assert deploy.executed_at(con, "T-B") is None
    ex.crash = False
    r = deploy.execute(con, root, prep, dry_run=False, executor=ex)
    assert r["done"] is True and r["verified"] is True and r["reconciled"] is True
    assert ex.writes == 1                                     # Meta already had the change: no second write
    ev = events(con, "T-B")
    assert ("executed", None, "reconciled") in ev and [e[0] for e in ev].count("executed") == 1
    assert deploy.open_intent(con, "T-B") is None


def test_crash_before_meta_changed_then_retry_writes(ws):
    root, con = ws
    prep = ready(con, budget(), {"daily_budget": 1000})

    class DiesFirst(FakeExecutor):
        def run(self, plan):
            if self.crash:
                self.crash = False
                raise RuntimeError("network down before Meta got it")
            return super().run(plan)

    ex = DiesFirst({"daily_budget": 1000}, crash=True)
    with pytest.raises(RuntimeError):
        deploy.execute(con, root, prep, dry_run=False, executor=ex)
    r = deploy.execute(con, root, prep, dry_run=False, executor=ex)
    assert r["done"] is True and r["verified"] is True and "reconciled" not in r
    assert ex.live["daily_budget"] == 1200.0
    ev = events(con, "T-B")
    assert [e[1] for e in ev if e[0] == "note"].count("intent") == 2 and [e[0] for e in ev].count("executed") == 1


def test_record_receipt_once(ws):
    root, con = ws
    prep = ready(con, pause(), {"status": "ACTIVE"})
    assert deploy.execute(con, root, prep, dry_run=False)["queued"] is True
    r = deploy.record_receipt(con, root, "T-1", {"ok": True}, {"status": "PAUSED", "_minor_units": False})
    assert r["verified"] is True
    # the same receipt again (the queue item put back by hand, or a double click) adds no second executed row
    q = root / "outputs/act/mcp_queue.json"
    q.write_text(json.dumps([{"ticket_id": "T-1", "calls": [], "readback": {"status": "PAUSED"},
                              "record": {"ticket_id": "T-1"}}]), encoding="utf-8")
    again = deploy.record_receipt(con, root, "T-1", {"ok": True}, {"status": "PAUSED", "_minor_units": False})
    assert again["already"] is True
    assert [e[0] for e in events(con, "T-1")].count("executed") == 1
    assert json.loads(q.read_text(encoding="utf-8")) == []


def test_open_intent_ignores_other_notes(ws):
    _, con = ws
    append_event(con, ticket_id="T-9", event_type="note", actor="x", payload={"kind": "queued"})
    assert deploy.open_intent(con, "T-9") is None
