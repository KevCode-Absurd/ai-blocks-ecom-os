"""Levers (core/console/levers.py): the action plan per campaign, built from findings, the rules and the budget step,
de-duplicated, held to the floors, ranked and capped; applied through controls.py in dry run (nothing reaches Meta),
logged with a check-after date; skipped levers go to memory and stay quiet for 14 days. Synthetic brand from
test_desk_insights; one smoke test reads the safe test brand (C:/aib/brand-test, dry run) and never writes to it."""

from __future__ import annotations

import json
import socket
import subprocess
import urllib.request
from pathlib import Path

import pytest

from core.act import deploy, mcp_runner
from core.console import desk_routes, goal_prefs, insights, levers, manager
from core.memory.warehouse import connect
from core.test.test_console_controls import money_ready
from core.test.test_desk_insights import _brand

CID = "101"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    insights.clear_cache()
    goal_prefs._defaults_cache.clear()
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)
    yield
    insights.clear_cache()


@pytest.fixture
def no_outside(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("an outside call was made")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(deploy, "_http", boom)


def _root(tmp_path, floors=None, first="roas") -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    root = _brand(tmp_path)
    con = connect(root / "warehouse.duckdb")          # the columns controls reads when it plans a change
    con.execute("ALTER TABLE raw.meta_campaigns ADD COLUMN bid_strategy VARCHAR")
    for c in ("bid_strategy", "bid_amount", "targeting_json"):
        con.execute(f"ALTER TABLE raw.meta_adsets ADD COLUMN {c} VARCHAR")
    con.close()
    money_ready(root)
    manager.set_mode(root, "read")
    goal_prefs.save(root, {"first": first, "floors": floors or {}})
    insights.clear_cache()
    return root


def _by_kind(d, kind):
    return [x for x in d["levers"] if x["kind"] == kind]


# ------------------------------------------------------------------ building

def test_placement_names_map_to_what_controls_writes():
    assert levers.to_target("instagram:instagram_stories") == "instagram:story"
    assert levers.to_target("instagram:feed") == "instagram:stream"
    assert levers.to_target("audience_network:an_classic") == "audience_network:classic"
    assert levers.to_target("facebook:facebook_reels") == "facebook:facebook_reels"
    assert levers.to_target("whatsapp:status") is None and levers.to_target("facebook:biz_disco_feed") is None


def test_levers_for_a_campaign(tmp_path):
    root = _root(tmp_path, {"min_roas": 1.5})
    d = levers.for_campaign(root, CID)
    assert set(d) >= {"campaign", "goal", "levers", "as_of", "mode", "window_days", "muted"}
    assert d["campaign"]["id"] == CID and d["mode"] == {"mode": "read", "dry_run": True, "route": "mcp"}
    assert 1 <= len(d["levers"]) <= levers.MAX_LEVERS
    keys = {"id", "kind", "level", "target_id", "target_name", "current", "proposed", "editable", "effect_week_inr", "confidence",
            "why", "rule", "default_on"}
    for x in d["levers"]:
        assert keys <= set(x) and x["id"].startswith("lv_") and x["kind"] in levers.KINDS
        assert not any(k.startswith("_") for k in x)
        assert x["confidence"] in ("strong", "likely", "early") and x["why"]
    # Audience Network loses money next to Instagram reels: exclude it, in the format controls expects
    ex = _by_kind(d, "exclude_placement")
    assert ex and ex[0]["placement"] == "audience_network:classic" and ex[0]["target_name"] == "Audience Network classic"
    # stable ids, ranked by the effect for the goal (+ is better), a floor guard last
    assert [x["id"] for x in levers.for_campaign(root, CID)["levers"]] == [x["id"] for x in d["levers"]]
    eff = [x["effect_week_inr"] or 0 for x in d["levers"] if not x.get("protects")]
    assert eff == sorted(eff, reverse=True)
    assert not any(x["default_on"] and (x["effect_week_inr"] or 0) < 0 and not x.get("protects") for x in d["levers"])
    # one per target and kind
    seen = {(x["kind"], x["level"], x["target_id"], x["id"] if x["kind"] in ("test", "exclude_placement") else "") for x in d["levers"]}
    assert len(seen) == len(d["levers"])
    assert len(json.dumps(d, ensure_ascii=False)) < 12000


def test_the_step_raises_only_above_the_floor(tmp_path):
    # ROAS 6.25 for 60 days, above a 1.5 floor in both halves of the window: one 20% step up, editable within the step
    d = levers.for_campaign(_root(tmp_path, {"min_roas": 1.5}), CID)
    b = [x for x in _by_kind(d, "budget") if x["level"] == "campaign"]
    assert len(b) == 1 and b[0]["current"] == 5000 and b[0]["proposed"] == 6000 and b[0]["verb"] == "Raise budget"
    assert b[0]["editable"] == {"type": "money", "min": 4000, "max": 6000, "step": 100} and b[0]["rule"] == "rule:step"
    assert b[0]["effect_week_inr"] > 0


def test_under_the_floor_it_cuts_and_never_raises(tmp_path):
    d = levers.for_campaign(_root(tmp_path / "a", {"min_roas": 9, "max_budget_step_pct": 10}), CID)
    b = [x for x in _by_kind(d, "budget") if x["level"] == "campaign"]
    assert len(b) == 1 and b[0]["proposed"] == 4500 and b[0]["verb"] == "Cut budget" and b[0]["rule"] == "rule:floor"
    assert b[0]["editable"]["max"] == 5000          # no raise allowed while ROAS is under the floor
    assert "under the 9× ROAS floor" in b[0]["why"] and b[0]["protects"] == "under the 9× ROAS floor"
    assert b[0]["effect_week_inr"] < 0                 # revenue first: a cut loses revenue, said as a minus
    assert b[0]["profit_week_inr"] is not None and b[0] is d["levers"][-1]   # the floor guard comes after the fixes
    inside = any(x["default_on"] and x["kind"] != "test" for x in d["levers"] if x is not b[0])
    assert b[0]["default_on"] is (not inside and b[0]["confidence"] != "early")
    assert not any(x["kind"] == "budget" and x["proposed"] > x["current"] for x in d["levers"])


def _pause_rule(monkeypatch):
    monkeypatch.setattr(manager, "recommendations", lambda r, con=None: {
        ("campaign", CID): {"verdict": "pause", "action": "pause", "roas_window": 6.2, "pause_bar": 9.0, "spend_window": 28000},
        "_basis": {"window_days": 14, "scale_step_pct": 20}})


def test_a_campaign_pause_only_holds_a_floor(tmp_path, monkeypatch):
    _pause_rule(monkeypatch)
    # the pause rule fired, but ROAS 6.25 is over the 1.5 floor: no campaign-wide pause
    d = levers.for_campaign(_root(tmp_path / "a", {"min_roas": 1.5}), CID)
    assert not [x for x in _by_kind(d, "pause") if x["level"] == "campaign"]
    # under a 9x floor: one guard, the pause (never a pause and a cut), its revenue lost as a minus, the profit saved beside it
    d = levers.for_campaign(_root(tmp_path / "b", {"min_roas": 9}), CID)
    p = [x for x in _by_kind(d, "pause") if x["level"] == "campaign"]
    assert len(p) == 1 and p[0]["rule"] == "rule:pause" and "under the 9× ROAS floor" in p[0]["why"]
    assert p[0]["effect_week_inr"] < 0 and p[0]["protects"] and "profit_week_inr" in p[0]
    assert not [x for x in _by_kind(d, "budget") if x["level"] == "campaign"]      # a pause wins over a cut
    assert set(p[0]["covers"]) == {x["id"] for x in d["levers"] if x is not p[0] and x["kind"] != "test"}
    if p[0]["default_on"]:
        assert not any(x["default_on"] for x in d["levers"] if x["id"] in p[0]["covers"])


# ------------------------------------------------------------------ apply and skip

def test_dry_run_apply_writes_the_plan_logs_it_and_queues_nothing(tmp_path, no_outside):
    root = _root(tmp_path, {"min_roas": 1.5})
    d = levers.for_campaign(root, CID)
    bud = next(x for x in _by_kind(d, "budget") if x["level"] == "campaign")
    test = _by_kind(d, "test")
    picks = [{"id": bud["id"], "kind": "budget", "target_id": CID, "level": "campaign", "proposed": 5800}]
    picks += [{"id": x["id"]} for x in test[:1]]
    r = levers.apply(root, {"campaign_id": CID, "levers": picks})
    assert r["mode"] == "read" and r["dry_run"] is True
    res = {x["id"]: x for x in r["results"]}
    rb = res[bud["id"]]
    assert rb["ok"] and rb["status"] == "dry_run" and rb["ticket_id"].startswith("OC-") and "5,800" in rb["message"]
    assert (root / "outputs" / "act" / "dry_run" / f"{rb['ticket_id']}.json").exists()
    assert not (root / "outputs" / "act" / "mcp_queue.json").exists()
    if test:
        assert res[test[0]["id"]]["status"] in ("test_idea", "test_draft")
    log = [json.loads(x) for x in levers.log_path(root).read_text(encoding="utf-8").splitlines()]
    row = next(x for x in log if x["lever_id"] == bud["id"])
    assert row["current"] == 5000 and row["proposed"] == 5800 and row["ticket_id"] == rb["ticket_id"] and row["mode"] == "read"
    assert row["check_after"] > row["at"][:10] and row["effect_week_inr"] == bud["effect_week_inr"]


def test_apply_rechecks_every_lever(tmp_path, no_outside):
    root = _root(tmp_path, {"min_roas": 1.5})
    d = levers.for_campaign(root, CID)
    bud = next(x for x in _by_kind(d, "budget") if x["level"] == "campaign")
    r = levers.apply(root, {"campaign_id": CID, "levers": [
        {"id": bud["id"], "proposed": 9000},                               # past one step
        {"id": "lv_000000000000"},                                         # not proposed
        {"id": bud["id"], "kind": "pause"}]})                              # changed since the list loaded
    msgs = [x["message"] for x in r["results"]]
    assert not any(x["ok"] for x in r["results"])
    assert "outside" in msgs[0] and "no longer proposed" in msgs[1] and "changed" in msgs[2]
    assert not (root / "outputs" / "act" / "dry_run").exists() or not list((root / "outputs" / "act" / "dry_run").iterdir())
    with pytest.raises(ValueError):
        levers.apply(root, {"campaign_id": CID})
    # under the floor a raise is refused even if the editor is bypassed
    root2 = _root(tmp_path / "b", {"min_roas": 9})
    cut = next(x for x in _by_kind(levers.for_campaign(root2, CID), "budget") if x["level"] == "campaign")
    r2 = levers.apply(root2, {"campaign_id": CID, "levers": [{"id": cut["id"], "proposed": 5100}]})
    assert not r2["results"][0]["ok"]


def test_skip_goes_to_memory_and_mutes_for_14_days(tmp_path):
    root = _root(tmp_path, {"min_roas": 1.5})
    d = levers.for_campaign(root, CID)
    one = d["levers"][0]
    r = levers.skip(root, {"campaign_id": CID, "levers": [{"id": one["id"], "reason": "A sale starts on Friday"}]})
    assert r["skipped"][0]["ok"] and r["skipped"][0]["muted_days"] == 14
    rej = [json.loads(x) for x in (root / "outputs" / "console" / "manager_rejects.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rej[-1]["note"] == "A sale starts on Friday" and rej[-1]["verdict"] == f"lever:{one['id']}"
    insights.clear_cache()
    d2 = levers.for_campaign(root, CID)
    assert one["id"] not in {x["id"] for x in d2["levers"]} and d2["muted"] == 1
    # skipped inside an apply: only the ones with a reason are remembered
    two = d2["levers"][0]
    r2 = levers.apply(root, {"campaign_id": CID, "levers": [], "skipped": [{"id": two["id"]}, {"id": d2["levers"][-1]["id"], "reason": "no"}]})
    assert [x["id"] for x in r2["skipped"]] == [d2["levers"][-1]["id"]]


def test_routes_are_registered():
    desk_routes.load()
    assert "desk/levers" in desk_routes.GET
    assert desk_routes.POST["desk/levers/apply"]["role"] == "owner" and desk_routes.POST["desk/levers/apply"]["write"]
    assert desk_routes.POST["desk/levers/skip"]["role"] == "editor"


def test_smoke_on_the_test_brand():
    if not Path("C:/aib/brand-test/warehouse.duckdb").exists():
        return
    root = Path("C:/aib/brand-test")
    sets = insights.campaign_sets(root)
    for c in sets["live"]:
        d = levers.for_campaign(root, c["id"])
        assert d["mode"]["dry_run"] is True and len(d["levers"]) <= levers.MAX_LEVERS
        floor = d["goal"]["floors"]["min_roas"]
        for x in d["levers"]:
            if x["kind"] == "budget" and floor is not None:
                assert not (x["proposed"] > x["current"] and "under" in x["why"])
