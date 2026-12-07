"""Experiments (core/console/experiments.py): the size of a test, suggested tests, drafts and their status, the
pre-registration in main.experiments, drafts from levers (both lever shapes), the ledger's 7-day read with its
verdicts, the memory it writes once, tried_before, the history list and the routes. On the small synthetic brand of
test_desk_insights.py; nothing here can reach Meta."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from core.console import desk_routes, experiments, goal_prefs, insights
from core.memory import agent_memory as mem
from core.memory.warehouse import connect
from core.test.test_desk_insights import DAYS, _brand


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    insights.clear_cache()
    goal_prefs._defaults_cache.clear()
    monkeypatch.setattr("core.knowledge.embed.api_key", lambda *a, **k: None)
    yield
    insights.clear_cache()


def _jsonl(p: Path, rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_test_size():
    assert experiments.purchases_needed() == 433
    assert math.isclose(experiments.detectable_lift(433), 0.2, abs_tol=0.002)
    assert experiments.detectable_lift(100) > experiments.detectable_lift(1000)
    sz = experiments.size({"spend_per_day": 10000, "cpa": 500, "cost_per_atc": 50})
    assert sz["daily_total_inr"] == 2000 and sz["daily_per_arm_inr"] == 1000 and sz["budget_per_arm_inr"] == 433 * 500
    assert sz["days"] == math.ceil(433 * 500 / 1000) and sz["read_on"] == "adds_to_cart"   # 217 days: read adds to cart
    assert sz["read_days"] == sz["atc"]["days"] == math.ceil(433 * 50 / 1000)
    fast = experiments.size({"spend_per_day": 200000, "cpa": 500, "cost_per_atc": 50})
    assert fast["read_on"] == "purchases" and fast["read_days"] == fast["days"] <= experiments.MAX_DAYS
    assert experiments.size({"spend_per_day": 0, "cpa": None})["days"] is None


def test_suggestions(tmp_path):
    root = _brand(tmp_path)
    s = experiments.suggest(root)
    assert 1 <= len(s) <= experiments.MAX_SUGGESTED and len({t["id"] for t in s}) == len(s)
    for t in s:
        assert set(t) >= {"id", "kind", "title", "hypothesis", "metric", "metric_label", "design", "size", "size_line", "why"}
        assert t["design"]["type"] in ("creative_split", "ab_test") and t["design"]["how"]
        assert "20%" in t["hypothesis"]
    assert any(t["kind"] == "format" for t in s)                      # no carousel or catalogue ever ran here
    assert experiments.suggest(root)[0]["id"] == s[0]["id"]            # ids are stable


def test_drafts_status_and_registration(tmp_path):
    root = _brand(tmp_path)
    t = experiments.suggest(root)[0]
    d = experiments.create_draft(root, {"suggestion_id": t["id"]}, by="owner")
    assert d["status"] == "draft" and d["title"] == t["title"] and d["sent_to_meta"] is False
    assert experiments.create_draft(root, {"suggestion_id": t["id"]}, by="owner")["existing"] is True
    with pytest.raises(ValueError):
        experiments.create_draft(root, {"suggestion_id": "t-nope"})
    with pytest.raises(ValueError):
        experiments.set_status(root, d["id"], "finished")             # only a running test can finish
    r = experiments.set_status(root, d["id"], "running", start_date=DAYS[-5])
    assert r["status"] == "running" and r["start_date"] == DAYS[-5] and r["registered"] is True
    con = connect(root / "warehouse.duckdb", read_only=True)
    try:
        row = con.execute("SELECT status, name FROM main.experiments WHERE experiment_id = ?", [d["id"]]).fetchone()
    finally:
        con.close()
    assert row == ("running", t["title"])
    o = experiments.overview(root)
    run = o["running"][0]
    assert run["id"] == d["id"] and run["readout"]["days_in"] == 5
    assert next(x for x in o["suggested"] if x["id"] == t["id"])["draft_id"] == d["id"]
    f = experiments.set_status(root, d["id"], "finished", verdict="worked", note="clear winner")
    assert f["result"] == {"verdict": "worked", "note": "clear winner"}
    hits = mem.search(root, "We tested")
    assert any(t["title"] in h["statement"] for h in hits)
    assert experiments.overview(root)["finished"][0]["id"] == d["id"]
    assert not (root / "outputs" / "act" / "controls.jsonl").exists()   # nothing went near Meta


def test_draft_from_a_lever_both_shapes(tmp_path):
    root = _brand(tmp_path)
    lv = {"id": "lv_abc", "kind": "test", "level": "campaign", "target_id": "101", "target_name": "Campaigns with 1 ad set",
          "proposed": "1 ad set", "why": "Campaigns with 1 ad set earn more", "campaign_id": "101"}
    d = experiments.create_from_lever(root, lv, "owner")
    assert d["title"] == "Test: Campaigns with 1 ad set" and d["target"] == {"level": "campaign", "id": "101"}
    assert d["source"] == "lever" and d["lever"]["id"] == "lv_abc"
    assert experiments.create_from_lever(root, lv, "owner")["existing"] is True
    d2 = experiments.create_from_lever(root, {"kind": "test", "level": "account", "id": None, "name": "Women 35-44",
                                              "value": {"age": "35-44", "gender": "female"}, "why": "x"}, "owner")
    assert d2["target"] is None and d2["id"] != d["id"]
    with pytest.raises(ValueError):
        experiments.create_from_lever(root, {"kind": "pause", "name": "x"}, "owner")


def _ledger_brand(tmp_path) -> Path:
    root = _brand(tmp_path)
    change = DAYS[-20]
    con = connect(root / "warehouse.duckdb")
    try:   # after the raise, campaign 101 spends 50% more at the same ROAS
        con.execute("UPDATE main.meta_daily_insights SET spend = spend * 1.5, purchase_value = purchase_value * 1.5, purchases = purchases * 1.5 "
                    "WHERE level = 'campaign' AND entity_id = '101' AND date > ?", [change])
    finally:
        con.close()
    _jsonl(root / "outputs" / "desk" / "lever_log.jsonl", [
        {"at": change + "T10:00:00", "by": "owner", "kind": "budget", "level": "campaign", "target_id": "101", "target_name": "Rings - broad",
         "current": 5000, "proposed": 7500, "status": "done", "decision": "apply", "ticket_id": "OC-1", "ticket_ids": ["OC-1"]},
        {"at": DAYS[-2] + "T10:00:00", "by": "owner", "kind": "pause", "level": "ad", "target_id": "302", "target_name": "Static 2",
         "current": "on", "proposed": "paused", "status": "done", "decision": "apply", "ticket_id": "OC-2"},
        {"at": DAYS[-3] + "T10:00:00", "by": "owner", "kind": "test", "level": "campaign", "target_id": "101", "status": "test_draft",
         "decision": "apply", "ticket_id": "EX-1"}])
    _jsonl(root / "outputs" / "act" / "controls.jsonl", [
        {"ticket_id": "OC-1", "at": change + "T10:00:00", "action": "budget", "level": "campaign", "entity_id": "101", "status": "done",
         "dry_run": False, "value": 7500, "budget_before": 5000},
        {"ticket_id": "OC-3", "at": DAYS[-30] + "T09:00:00", "by": "owner", "source": "owner_control", "action": "pause", "level": "adset",
         "entity_id": "201", "entity_name": "Broad", "status": "dry_run", "dry_run": True}])
    return root


def test_ledger_reads_and_remembers_once(tmp_path):
    root = _ledger_brand(tmp_path)
    rows = {r["ticket_id"]: r for r in experiments.ledger(root)}
    assert set(rows) == {"OC-1", "OC-2", "OC-3"}                        # the test lever is a draft, not a change
    raise_ = rows["OC-1"]
    assert raise_["verdict"] == "worked" and raise_["why"] == "efficiency held while spend rose"
    assert raise_["spend_after"] > raise_["spend_before"] and raise_["read_on"] == {"level": "campaign", "id": "101"}
    assert rows["OC-2"]["verdict"] == "too_early" and rows["OC-2"]["read_on"] == {"level": "campaign", "id": "101"}   # a pause reads the parent
    assert rows["OC-3"]["verdict"] == "not_applied"
    facts = mem.search(root, "We tried")
    assert len(facts) == 1 and "Rings - broad" in facts[0]["statement"] and "it worked" in facts[0]["statement"]
    experiments.ledger(root)
    assert len(mem.search(root, "We tried")) == 1                       # written once
    con = mem.connect(root)
    try:
        ep = con.execute("SELECT outcome FROM episodes WHERE key = 'desk-ledger:OC-1'").fetchone()
    finally:
        con.close()
    assert json.loads(ep[0])["7"]["status"] == "done"
    tb = experiments.tried_before(root, kind="budget", entity_id="101")
    assert len(tb) == 1 and tb[0]["verdict"] == "worked"
    assert experiments.tried_before(root, kind="pause") == []           # too early is not a result yet


def test_overview_history_and_routes(tmp_path):
    root = _ledger_brand(tmp_path)
    dp = root / "outputs" / "decision-planner"
    dp.mkdir(parents=True)
    (dp / "lessons.json").write_text(json.dumps({"lessons": [{"lesson": "scaling", "events": 10, "held_roas_share": 0.4,
                                                              "median_roas_change_after_scale": -0.12}]}), encoding="utf-8")
    (dp / "budget_summary.json").write_text(json.dumps({"learned": {"step_pct": 20, "firm": False}}), encoding="utf-8")
    o = experiments.overview(root)
    assert set(o) >= {"suggested", "running", "finished", "ledger", "ledger_summary", "history", "account", "power", "drafts"}
    assert o["power"]["purchases_per_arm"] == 433 and o["ledger_summary"]["worked"] == 1
    texts = [h["text"] for h in o["history"]]
    assert texts[0].startswith("Budget raises held ROAS 40% of the time (10 raises)")
    assert any("Safe budget step: 20%" in t for t in texts) and any(t.startswith("Of 1 changes read") for t in texts)
    desk_routes.load()
    assert "desk/experiments" in desk_routes.GET
    assert desk_routes.post_role("desk/experiments/draft") == "editor" and desk_routes.POST["desk/experiments/draft"]["write"]
    g = desk_routes.handle_get(root, "desk/experiments", {}, {"by": "owner"})
    sid = g["suggested"][0]["id"]
    d = desk_routes.handle_post(root, "desk/experiments/draft", {"suggestion_id": sid}, {"by": "editor@x"})
    assert d["created_by"] == "editor@x"
    r = desk_routes.handle_post(root, "desk/experiments/status", {"id": d["id"], "status": "dropped"}, {"by": "editor@x"})
    assert r["status"] == "dropped"
    with pytest.raises(ValueError):
        desk_routes.handle_post(root, "desk/experiments/status", {"id": d["id"], "status": "live"}, {"by": "x"})


def test_lesson_line():
    s = "[by placement x format] text overlay type, social_proof, instagram feed, video: index 1.68 (1.36-1.97), 39 units, ₹6.7L spend, ROAS 5.64"
    assert experiments._lesson_line(s) == ("Text overlay type social proof on instagram feed, video: 1.68 times the usual ROAS "
                                           "(5.64×, ₹6.7L spend)")
    assert experiments._lesson_line("something else") is None
