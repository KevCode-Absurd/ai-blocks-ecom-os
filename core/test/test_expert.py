"""Expert layer: inputs are logged, confirmed, compiled into the right agent layer, and learned from."""

from __future__ import annotations

import json
import shutil

import pytest

import core.expert as ex
from core.engine.tuning import Tuning
from core.engine.workspace import AGENT_DIR


@pytest.fixture
def env(tmp_path, monkeypatch):
    pack = tmp_path / "pack"
    (pack / "skills" / "decision-planner").mkdir(parents=True)
    shutil.copy(AGENT_DIR / "tuning.yaml", pack / "tuning.yaml")
    monkeypatch.setattr(ex, "AGENT_DIR", pack)
    monkeypatch.setattr(ex, "PACK_CARDS", tmp_path / "library" / "expert.jsonl")
    brand = tmp_path / "brand"
    (brand / "brand_brain").mkdir(parents=True)
    (brand / "brand_brain" / "12_learnings.md").write_text("# 12 Learnings\n\nOwn notes stay.\n", encoding="utf-8")
    return brand, pack, tmp_path


RULE = {"title": "Do not raise budget the day after a sale spike", "claim": "Wait 3 days after a spike before any raise.",
        "body": "Spikes revert.", "skill": "decision-planner", "topic": "scaling", "hard": "false"}
PROC = {"title": "Monday review", "skill": "decision-planner", "when": "Every Monday",
        "steps": [{"step": "Check tracking first", "why": "bad data, bad calls", "check": "Purchases within 10% of orders"}],
        "decision_points": [{"if": "tracking off", "then": "no budget calls"}]}


def add_confirmed(brand, kind, structured, scope="brand", raw="expert words"):
    e = ex.add(brand, kind, raw, scope=scope, structured=structured, auto=False)
    ex.set_status(brand, e["id"], "confirmed")
    return e["id"]


def test_inputs_compile_into_every_layer(env):
    brand, pack, tmp = env
    r1 = add_confirmed(brand, "rule", RULE)
    add_confirmed(brand, "rule", {**RULE, "title": "Shared rule"}, scope="pack")
    add_confirmed(brand, "procedure", PROC)
    add_confirmed(brand, "threshold", {"knob": "decisions.replay_window_days", "value": 14, "why": "jewellery buys slowly"})
    bad = add_confirmed(brand, "threshold", {"knob": "decisions.kill_floor_cpa_multiple", "value": 0.5, "why": "too loose"})
    add_confirmed(brand, "correction", {"lesson": "Never call retargeting ROAS incremental", "wrong": "retargeting earns 1.4x",
                                        "right": "1.4x is an upper bound", "eval": {"question": "Does retargeting work?",
                                                                                     "must_include": ["upper bound"]}})
    add_confirmed(brand, "case_label", {"decision": "+17% on EOSS, 30 Aug", "verdict": "bad", "why": "raised after a spike",
                                        "lesson": "wait three days"})
    add_confirmed(brand, "fact", {"file": "05_offers_and_calendar.md", "text": "Agency needs 10-12 days for new creative"})
    draft = ex.add(brand, "rule", "not confirmed yet", structured=RULE, auto=False)["id"]

    rep = ex.compile_all(brand)
    cards = [json.loads(x) for x in (brand / "knowledge" / "expert_cards.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [c["id"] for c in cards] == ["MB-EX-" + r1.split("-")[1]] and cards[0]["authority_tier"] == 1
    assert "Shared rule" in (tmp / "library" / "expert.jsonl").read_text(encoding="utf-8")
    assert draft not in json.dumps(cards)
    t = Tuning(brand)
    assert t.get("decisions.replay_window_days") == 14 and t.source("decisions.replay_window_days") == "expert input"
    assert any(r["id"] == bad for r in rep["refused"])  # a [hard] floor cannot be loosened by an expert input either
    learn_md = (brand / "brand_brain" / "12_learnings.md").read_text(encoding="utf-8")
    assert "Own notes stay." in learn_md and "upper bound" in learn_md and "wait three days" in learn_md
    assert "10-12 days" in (brand / "brand_brain" / "05_offers_and_calendar.md").read_text(encoding="utf-8")
    assert json.loads((brand / "evals" / "golden.jsonl").read_text(encoding="utf-8"))["must_include"] == ["upper bound"]
    block = "\n".join(ex.expert_block(brand, "decision-planner"))
    assert "Monday review" in block and "Past calls the owner labelled" in block

    ex.compile_all(brand)  # compiling again rebuilds, never duplicates
    assert (brand / "brand_brain" / "12_learnings.md").read_text(encoding="utf-8").count(ex.BEGIN) == 1


def test_retired_inputs_leave_the_agent_and_logs_are_tamper_evident(env):
    brand, pack, tmp = env
    rid = add_confirmed(brand, "rule", RULE)
    ex.compile_all(brand)
    assert (brand / "knowledge" / "expert_cards.jsonl").read_text(encoding="utf-8").strip()
    ex.set_status(brand, rid, "retired", "no longer true")
    ex.compile_all(brand)
    assert not (brand / "knowledge" / "expert_cards.jsonl").read_text(encoding="utf-8").strip()
    log = ex.store_path("brand", brand)
    assert ex.verify(log)
    log.write_text(log.read_text(encoding="utf-8").replace("spike", "dip", 1), encoding="utf-8")
    assert not ex.verify(log)


def test_learn_flags_repeated_corrections_and_tracks_rules(env):
    brand, pack, tmp = env
    rid = add_confirmed(brand, "rule", RULE)
    for _ in range(2):
        add_confirmed(brand, "correction", {"lesson": "Retargeting ROAS is an upper bound, never incremental proof",
                                            "contradicts": ["MB-BS-0001"]})
    (brand / "outputs" / "record-keeper").mkdir(parents=True)
    cid = "MB-EX-" + rid.split("-")[1]
    (brand / "outputs" / "record-keeper" / "card_outcomes.json").write_text(
        json.dumps({"cards": {cid: {"cited": 4, "scored": 4, "right": 0, "wrong": 4}}}), encoding="utf-8")
    out = ex.learn(brand)
    assert out["suggest_new_rule_from_corrections"] and out["cards_you_contradicted"] == {"MB-BS-0001": 2}
    assert out["rules"][0]["flag"].startswith("review")
    assert (brand / "expert" / "learning_report.md").exists()
