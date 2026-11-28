"""Phase 9: versioned packs (stage, replay, promote, roll back), the golden suite, and Loop 1 (rejections -> drafts).
Synthetic brand, no network."""

from __future__ import annotations

import hashlib
import json
import shutil

import pytest
import yaml

from core.eval import golden
from core.memory.episodic_ledger import append_event
from core.memory.warehouse import connect
from core.pack import versions as V
from core.test.test_sim import ws  # noqa: F401  (the synthetic account fixture)

AGENT = "d2c-meta-media-buyer"


@pytest.fixture()
def brand(ws, tmp_path_factory, monkeypatch):  # noqa: F811
    root, con = ws
    con.close()
    (root / "workspace.yaml").write_text(yaml.safe_dump({"agent": AGENT, "brand": "brand-t"}), encoding="utf-8")
    monkeypatch.setattr(V, "PV", tmp_path_factory.mktemp("pv"))
    from core.eval import release_gate      # the gate itself is tested in test_observability.py
    monkeypatch.setattr(release_gate, "check", lambda *a, **k: {"passed": True, "at": "now", "say": "Gate passed.", "version": None})
    return root


def _files(root):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != "workspace.yaml" and p.suffix != ".duckdb" and "outputs" not in p.parts}


# ---------------------------------------------------------------- versions

def test_install_is_read_only_and_promote_needs_a_replay(brand, tmp_path):
    a = V.install(AGENT, "1.0.0", note="baseline")
    assert a["files"] > 10 and (V.vdir(AGENT, "1.0.0") / "manifest.json").exists()
    assert yaml.safe_load((V.vdir(AGENT, "1.0.0") / "agent.yaml").read_text(encoding="utf-8"))["version"] == "1.0.0"
    with pytest.raises(ValueError):
        V.install(AGENT, "1.0.0")                                   # never overwritten
    with pytest.raises(ValueError):
        V.install(AGENT, "one")                                     # not a version
    with pytest.raises(ValueError):
        V.promote(brand, "1.0.0", "owner", "no replay yet")         # needs a scorecard
    with pytest.raises(ValueError):
        V.promote(brand, "1.0.0", "owner", "")                      # needs a reason
    (V.vdir(AGENT, "1.0.0") / "rules.md").write_text("edited", encoding="utf-8")
    assert V.verify(AGENT, "1.0.0") == ["rules.md"]
    with pytest.raises(ValueError):
        V.promote(brand, "1.0.0", "owner", "edited after install", force=True)


def test_replay_promote_and_rollback_touch_only_the_pointer(brand, tmp_path):
    V.install(AGENT, "1.0.0")
    src = tmp_path / "variant"
    shutil.copytree(V.dev_dir(AGENT), src, ignore=shutil.ignore_patterns("__pycache__"))
    sr = src / "sim_rules.yaml"
    sr.write_text(sr.read_text(encoding="utf-8").replace("min_window_cpa: 1.0", "min_window_cpa: 3.0"), encoding="utf-8")
    V.install(AGENT, "1.0.1", src=src)
    V.stage(brand, "1.0.0")
    card = V.replay(brand, last_n=4, horizon=14)
    assert card["verdict"] == "same" and card["active_summary"]["golden_passed"] == 22
    assert (brand / "outputs" / "versions" / "replay_1.0.0.md").exists()
    r = V.promote(brand, "1.0.0", "owner", "baseline")
    assert r["active"] == "1.0.0" and V.resolve(brand) == V.vdir(AGENT, "1.0.0")
    V.stage(brand, "1.0.1")
    card = V.replay(brand, last_n=4, horizon=14)
    assert card["staged"] == "1.0.1" and card["active"] == "1.0.0"
    assert card["staged_summary"]["contract_errors"] == 0
    before = _files(brand)
    V.promote(brand, "1.0.1", "owner", "gate test", force=True)
    assert V.resolve(brand).name == "1.0.1"
    r = V.rollback(brand, "owner", "back")
    assert r["active"] == "1.0.0" and r["ms"] < 1000 and V.resolve(brand).name == "1.0.0"
    assert _files(brand) == before                                   # no brand file but the pointer changed
    hist = yaml.safe_load((brand / "workspace.yaml").read_text(encoding="utf-8"))["pack_history"]
    assert [h["version"] for h in hist] == ["1.0.0", "1.0.1", "1.0.0"] and hist[-1]["rollback"]
    con = connect(brand / "warehouse.duckdb", read_only=True)
    try:
        kinds = [json.loads(p)["kind"] for (p,) in con.execute(
            "SELECT CAST(payload AS VARCHAR) FROM decision_ledger WHERE ticket_id = 'VERSION' ORDER BY seq").fetchall()]
    finally:
        con.close()
    assert kinds.count("version_promoted") == 2 and "version_rolled_back" in kinds


def test_a_brand_pin_picks_the_version_for_the_whole_run(brand, monkeypatch):
    V.install(AGENT, "1.0.0")
    monkeypatch.delenv("AIB_AGENT_DIR", raising=False)
    V.pick_from_argv(["prog", str(brand)])
    import os
    assert "AIB_AGENT_DIR" not in os.environ                         # not pinned: the working copy
    doc = yaml.safe_load((brand / "workspace.yaml").read_text(encoding="utf-8"))
    doc["pack_version"] = "1.0.0"
    (brand / "workspace.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    V.pick_from_argv(["prog", "--flag", str(brand)])
    assert os.environ["AIB_AGENT_DIR"] == str(V.vdir(AGENT, "1.0.0"))
    monkeypatch.delenv("AIB_AGENT_DIR")


# ---------------------------------------------------------------- golden suite

def test_golden_hard_rules_pass_on_the_pack_and_catch_a_loosened_cap(tmp_path, monkeypatch):
    r = golden.run(None)
    assert r["total"] == 22 and r["passed"] == 22 and not r["must_pass_failed"]
    bad = tmp_path / "bad"
    shutil.copytree(V.dev_dir(AGENT), bad, ignore=shutil.ignore_patterns("__pycache__"))
    vp = bad / "validators.py"
    vp.write_text(vp.read_text(encoding="utf-8").replace('cap = min(20, brain["guardrails"].get("max_scale_pct_48h", 20))',
                                                          "cap = 30"), encoding="utf-8")
    import core.engine.workspace as w
    monkeypatch.setattr(w, "AGENT_DIR", bad)
    r = golden.run(None)
    assert "H02" in r["must_pass_failed"]                          # +25% now slips through: the version is held


def test_golden_brand_cases_are_frozen_and_scored(ws):  # noqa: F811
    root, con = ws
    con.close()
    doc = golden.build(root)
    assert {x["metric"] for x in doc["numbers"]} >= {"account_spend", "account_revenue", "breakeven"}
    r = golden.run(root)
    nums = [c for c in r["cases"] if c["group"] == "numbers"]
    assert nums and all(c["passed"] for c in nums)
    assert all(c["expected"] in ("pause", "keep") for c in r["cases"] if c["group"] == "decisions")


# ---------------------------------------------------------------- Loop 1

def test_a_rejection_becomes_a_draft_the_owner_can_accept(brand, monkeypatch):
    from core.learn import rejections as R
    con = connect(brand / "warehouse.duckdb")
    try:
        for tid, action, why in [("T-1", "pause", "Too early, it just launched. Let it learn."),
                                 ("T-2", "pause", "This is our brand awareness campaign; it feeds retargeting."),
                                 ("T-3", "pause", "I just don't like it")]:
            append_event(con, ticket_id=tid, event_type="proposed", actor="agent", skill="decision-planner",
                         payload={"action": action, "entity_name": "Bad evergreen", "level": "campaign"})
            append_event(con, ticket_id=tid, event_type="rejected", actor="owner", payload={"why": why})
    finally:
        con.close()
    r = R.draft(brand)
    by = {d["ticket_id"]: d for d in r["new"]}
    assert by["T-1"]["kind"] == "threshold" and by["T-1"]["knob"] == "decisions.launch_grace_days"
    assert by["T-1"]["proposed"] == by["T-1"]["current"] + 7 and "replay" in by["T-1"]
    assert by["T-2"]["kind"] == "rule" and by["T-3"]["kind"] == "correction"
    assert R.draft(brand)["new"] == []                               # never drafted twice
    R.decide(brand, "T-1", True, "owner", "fair")
    t = yaml.safe_load((brand / "tuning.yaml").read_text(encoding="utf-8"))
    assert t["decisions"]["launch_grace_days"] == by["T-1"]["proposed"]
    R.decide(brand, "T-3", False, "owner", "not a pattern")
    st = {d["ticket_id"]: d["status"] for d in json.loads((brand / R.OUT).read_text(encoding="utf-8"))["drafts"]}
    assert st == {"T-1": "accepted", "T-2": "draft", "T-3": "declined"}
    with pytest.raises(ValueError):
        R.decide(brand, "T-1", True, "owner")                        # already decided


# ---------------------------------------------------------------- the blind bench never scores a plan-limit message

def test_bench_redoes_records_that_hold_no_real_answer():
    from core.eval.ask_bench import spent
    assert spent({"answer": "You've hit your 5-hour limit · resets 5:30pm (Asia/Kolkata)"})
    assert spent({"judge": "opus", "verdict": None, "raw": "not json"})
    assert spent({"error": "TimeoutError: x"})
    assert not spent({"answer": "Pause the Reels placement; it returned 1.1 on 18% of spend.", "tool_calls": []})
    assert not spent({"judge": "opus", "verdict": {"winner": "A"}, "raw": None})
