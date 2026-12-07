"""The money rules hold for every way a budget changes. Owner buttons, Atlas AI actions and schedules (all through
core/console/controls.create) run validators.py's money rules before anything is approved or sent; and the budget
numbers come from the brand's own data (core/act/spend_facts.py), never from the ticket. No network: Meta is a fake."""

from __future__ import annotations

import json

import pytest

from core.act import deploy, spend_facts
from core.console import controls
from core.memory.episodic_ledger import append_event
from core.memory.warehouse import connect
from core.test.test_console_actions import Meta, _done
from core.test.test_console_controls import _brand, _live, money_ready, no_real_claude as no_real_claude

BRAIN = {"guardrails": {"max_daily_spend": 100000, "max_scale_pct_48h": 20}}


def ledger(root, tid=None):
    con = connect(root / "warehouse.duckdb", read_only=True)
    try:
        sql = "SELECT ticket_id, event_type, actor FROM decision_ledger" + (" WHERE ticket_id = ?" if tid else "")
        return con.execute(sql + " ORDER BY seq", [tid] if tid else []).fetchall()
    finally:
        con.close()


def validators():
    return deploy._validators()


# ------------------------------------------------------------------ owner controls (task: no skipped validators)

def test_owner_raise_over_20_percent_is_blocked_with_the_rule_in_plain_words(tmp_path):
    root = _brand(tmp_path)
    with pytest.raises(ValueError, match=r"\+50% plus \+0% in the last 48h exceeds 20%"):
        controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": "7500"})
    rows = ledger(root)
    assert [r[1] for r in rows] == ["blocked"] and rows[0][2] == "validators.py"     # never approved, never sent
    last = controls.controls(root)[0]
    assert last["status"] == "blocked" and "exceeds 20%" in last["result"]
    ok = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": "6000"})
    assert ok["status"] == "dry_run"                                                    # +20% is within the rule


def test_owner_raise_needs_passing_tracking_and_a_spend_cap(tmp_path):
    root = money_ready(_brand(tmp_path), signal="FAIL")
    with pytest.raises(ValueError, match="no scaling until tracking passes"):
        controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": "5500"})
    (tmp_path / "b2").mkdir()
    root2 = money_ready(_brand(tmp_path / "b2"), cap=5200)
    with pytest.raises(ValueError, match=r"above the ₹5,200 cap"):
        controls.create(root2, {"level": "campaign", "entity_id": "111", "action": "budget", "value": "5500"})


def test_cuts_and_pauses_are_never_held_back_by_money_rules(tmp_path):
    root = money_ready(_brand(tmp_path), signal="FAIL", cap=1)
    assert controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": "4000"})["status"] == "dry_run"
    assert controls.create(root, {"level": "campaign", "entity_id": "111", "action": "pause"})["status"] == "dry_run"


def test_launch_needs_passing_tracking(tmp_path):
    root = money_ready(_brand(tmp_path), signal="WARN")
    with pytest.raises(ValueError, match="no scaling until tracking passes"):
        controls.create(root, {"level": "ad", "entity_id": "311", "action": "launch"})


def test_two_quick_raises_add_up_to_the_48_hour_limit(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    meta = Meta(draft=False)
    _live(monkeypatch, meta)
    done = _done(root, controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": 5750}))
    assert done["status"] == "done"                                                     # +15%: made
    with pytest.raises(ValueError, match=r"plus \+15% in the last 48h exceeds 20%"):
        controls.create(root, {"level": "campaign", "entity_id": "111", "action": "budget", "value": 6600})
    assert [c[0] for c in meta.calls].count("ads_update_entity") == 1                  # the second never reached Meta


def test_atlas_and_schedules_go_through_the_same_gate(tmp_path):
    from core.console import copilot

    root = _brand(tmp_path)
    with pytest.raises(ValueError, match="exceeds 20%"):
        copilot.execute_action(root, {"action_type": "budget", "level": "campaign", "entity_id": "111", "value": 9000,
                                      "action_id": "a1", "thread_id": "t1"})
    assert not [r for r in ledger(root) if r[1] == "approved"]


# ------------------------------------------------------------------ numbers from the data (task: no trusted numbers)

def _raise(**kw):
    return {"ticket_id": "T-9", "level": "campaign", "entity_id": "111", "action": "scale",
            "proposed_daily_budget": 5500, "evidence": {"margin_mode": "POAS_EXACT"}, **kw}


def test_spend_facts_from_the_warehouse(tmp_path):
    root = _brand(tmp_path)
    f = spend_facts.recompute(root, _raise())
    assert f["current_daily_budget"] == 5000 and f["account_daily_budget"] == 5000     # the paused campaign is not counted
    assert f["account_daily_spend_after"] == 5500 and f["raised_pct_48h"] == 0
    assert spend_facts.recompute(tmp_path / "nowhere", _raise())["errors"] == ["no warehouse"]


def test_ticket_numbers_far_from_the_data_are_blocked(tmp_path):
    root = _brand(tmp_path)
    t = _raise(current_daily_budget=50000, account_daily_spend_after=5500)       # claims a far bigger base budget
    v = validators().run_all(t, BRAIN, signal_status="PASS", brand_root=root)
    chk = next(c for c in v["checks"] if c["rule"] == "R3-4 budget numbers checked")
    assert chk["status"] == "BLOCK" and "₹50,000" in chk["reason"] and "₹5,000" in chk["reason"]
    step = next(c for c in v["checks"] if c["rule"] == "R4 max scale step")
    assert "+10%" in step["reason"]                                               # sized on the real budget
    near = validators().run_all(_raise(current_daily_budget=5200), BRAIN, signal_status="PASS", brand_root=root)
    assert next(c for c in near["checks"] if c["rule"] == "R3-4 budget numbers checked")["status"] == "PASS"


def test_under_reported_account_spend_cannot_slip_past_the_cap(tmp_path):
    root = _brand(tmp_path)
    con = connect(root / "warehouse.duckdb")
    con.execute("INSERT INTO raw.meta_campaigns VALUES ('113', 'Big one', 'ACTIVE', 'ACTIVE', '98000', NULL)")
    con.close()
    t = _raise(account_daily_spend_after=5500)                    # the ticket leaves out the other campaign
    v = validators().run_all(t, BRAIN, signal_status="PASS", brand_root=root)
    by = {c["rule"]: c for c in v["checks"]}
    assert by["R3 max daily spend"]["status"] == "BLOCK" and "₹103,500" in by["R3 max daily spend"]["reason"]


def test_unchecked_numbers_block_a_write_but_not_a_draft(tmp_path):
    t = _raise(current_daily_budget=5000)
    draft = validators().run_all(t, BRAIN, signal_status="PASS", brand_root=tmp_path / "no-warehouse")
    write = validators().run_all(t, BRAIN, signal_status="PASS", brand_root=tmp_path / "no-warehouse", for_write=True)
    rule = "R3-4 budget numbers checked"
    assert next(c for c in draft["checks"] if c["rule"] == rule)["status"] == "SKIP" and draft["verdict"] == "PASS"
    blk = next(c for c in write["checks"] if c["rule"] == rule)
    assert blk["status"] == "BLOCK" and "could not be checked" in blk["reason"] and write["verdict"] == "BLOCK"


def test_raises_in_the_last_48_hours_come_from_the_ledger(tmp_path):
    root = _brand(tmp_path)
    con = connect(root / "warehouse.duckdb")
    append_event(con, ticket_id="T-1", event_type="executed", actor="deployer",
                 payload={"op": "budget", "entity_id": "111", "before": {"daily_budget": 4000}, "after": {"daily_budget": 4600}})
    append_event(con, ticket_id="OC-1", event_type="approved", actor="owner",
                 payload={"source": "owner_control", "action": "budget", "entity_id": "111", "budget_before": 4600, "value": 5000})
    append_event(con, ticket_id="OC-1", event_type="note", actor="owner_control", payload={"kind": "owner_control", "status": "running"})
    append_event(con, ticket_id="OC-2", event_type="approved", actor="owner",
                 payload={"source": "owner_control", "action": "budget", "entity_id": "111", "budget_before": 1000, "value": 2000})
    append_event(con, ticket_id="OC-2", event_type="note", actor="owner_control", payload={"kind": "owner_control", "status": "dry_run"})
    assert spend_facts.raised_pct_48h(con, "111") == pytest.approx(15 + 8.7, abs=0.01)   # the dry run does not count
    con.close()
    t = _raise(proposed_daily_budget=5100, current_daily_budget=5000, increase_pct_last_48h=0)   # the ticket says none
    v = validators().run_all(t, BRAIN, signal_status="PASS", brand_root=root)
    step = next(c for c in v["checks"] if c["rule"] == "R4 max scale step")
    assert step["status"] == "BLOCK" and "+24% in the last 48h" in step["reason"]


def test_deploy_prepare_checks_numbers_on_its_own_connection(tmp_path):
    from core.act import autonomy

    root = _brand(tmp_path)
    con = connect(root / "warehouse.duckdb")
    try:
        autonomy.set_control_mode(con, "approve", by="owner")
        t = _raise(current_daily_budget=40000)
        prep = deploy.prepare(con, root, t, {"daily_budget": 5000}, "42", brain=BRAIN, today="2026-12-03",
                              signal_status="PASS")
        assert prep["status"] == "blocked" and "₹40,000" in prep["why"]
    finally:
        con.close()


def test_draft_ticket_shows_the_numbers_from_the_data(tmp_path):
    from core.test.test_runtime import make_ctx
    from core.runtime.tools import make_tools

    ctx = make_ctx(tmp_path)
    con = connect(ctx.db)
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE raw.meta_campaigns (campaign_id VARCHAR, status VARCHAR, daily_budget VARCHAR)")
    con.execute("INSERT INTO raw.meta_campaigns VALUES ('111', 'ACTIVE', '5000')")
    con.close()
    out = json.loads(make_tools(ctx)["draft_ticket"].invoke({"ticket": {
        **_raise(current_daily_budget=20000, account_daily_spend_after=20500)}}))
    blk = next(c for c in out["checks"] if c["rule"] == "R3-4 budget numbers checked")
    assert out["verdict"] == "BLOCK" and blk["status"] == "BLOCK"
    saved = json.loads((ctx.ws.outputs / "agent" / "agent_tickets.json").read_text(encoding="utf-8"))[0]
    assert saved["numbers_from_data"]["current_daily_budget"] == 5000
