"""Engine tests: profit maths, margin lookup, validators, retrieval filter, readiness. No client data needed."""

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

from core.engine.metrics import CostAssumptions, MarginTable, breakeven_roas, is_roas_trap, order_gross_profit, poas
from core.knowledge.card_retriever import Retriever, passes
from core.orchestrator import readiness
from core.engine.workspace import Workspace

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("validators", REPO / "agents/d2c-meta-media-buyer/validators.py")
V = importlib.util.module_from_spec(spec)
sys.modules["validators"] = V
spec.loader.exec_module(V)

BRAIN = {"guardrails": {"max_daily_spend": 50000, "max_scale_pct_48h": 20, "kill_floor_cpa_multiple": 1.5},
         "identity": {"spend_tier": "10l_to_50l", "conversion_volume": "under_50", "aov_tier": "over_10k", "market": "india_prepaid"}}


def test_order_gross_profit_matches_worked_example():
    c = CostAssumptions(tax_pct=0.03, shipping=350, packaging=250, gateway_pct=0.02)
    r = order_gross_profit(26694, 0.20, is_cod=False, c=c)
    assert round(r["gross_profit"]) == 4049


def test_cod_order_pays_expected_rto_not_gateway():
    c = CostAssumptions(gateway_pct=0.02, rto_rate_of_cod=0.2, rto_cost=700)
    r = order_gross_profit(10000, 0.3, is_cod=True, c=c)
    assert r["gateway_fee"] == 0 and r["expected_rto"] == 140


def test_margin_table_most_specific_row_wins():
    mt = MarginTable(pd.DataFrame({"metal": ["*", "Silver", "Gold"], "product_type": ["*", "*", "Chain"], "gross_margin_pct": [20, 40, 30]}))
    assert mt.margin("Gold", "Chain") == 0.30
    assert mt.margin("Silver", "Rings") == 0.40
    assert mt.margin("Gold", "Rings") == 0.20


def test_poas_breakeven_and_trap():
    assert poas(500, 1000) == 0.5 and poas(1, 0) is None
    assert breakeven_roas(1000, 200) == 5
    assert is_roas_trap(3.2, 0.6, 3.0) and not is_roas_trap(3.2, 1.1, 3.0)


def test_validator_blocks_scale_over_20pct_and_on_warn():
    t = {"ticket_id": "T1", "action": "scale", "current_daily_budget": 10000, "proposed_daily_budget": 13000,
         "evidence": {"margin_mode": "POAS_ESTIMATED"}}
    res = V.run_all(t, BRAIN, signal_status="WARN")
    blocked = {c["rule"] for c in res["checks"] if c["status"] == "BLOCK"}
    assert res["verdict"] == "BLOCK" and {"R4 max scale step", "R6 signal gate"} <= blocked


def test_validator_kill_floor_and_simulated_evidence():
    t = {"ticket_id": "T2", "action": "pause", "evidence": {"margin_mode": "POAS_ESTIMATED", "spend": 9000, "target_cpa": 8000,
                                                            "provenance": {"orders": "simulated"}}}
    res = V.run_all(t, BRAIN, signal_status="PASS")
    blocked = {c["rule"] for c in res["checks"] if c["status"] == "BLOCK"}
    assert {"R5 kill floor", "R16 no simulated evidence"} <= blocked


def test_validator_payload_rules():
    t = {"ticket_id": "T3", "action": "launch", "evidence": {"margin_mode": "ROAS_MER_FALLBACK"},
         "payload": {"op": "create_ad", "method": "POST", "body": {"creative": {"url_tags": "utm_source=facebook"}, "lookalike_spec": {"country": "IN"}}}}
    res = V.run_all(t, BRAIN, signal_status="PASS", approved=set())
    blocked = {c["rule"] for c in res["checks"] if c["status"] == "BLOCK"}
    assert {"R10 explicit opt-in/out", "R11 lookalike spec", "R17 UTMs on every ad", "R2 owner approval"} <= blocked


def card(**aw):
    base = {"spend_tier": ["any"], "conversion_volume": ["any"], "aov_tier": ["any"], "market": ["any"]}
    base.update(aw)
    return {"id": "MB-XX-0001", "title": "kill rule", "claim": "kill ads after spend", "body": "kill " * 50, "skill": "decision-planner",
            "topic": "kill_and_pause", "card_type": "rule", "applies_when": base, "platform_era": "evergreen", "authority_tier": 2,
            "source": {"kind": "founder", "title": "t"}}


def test_retriever_hard_filters_scale_and_market():
    f = {"spend_tier": "10l_to_50l", "conversion_volume": "under_50", "aov_tier": "over_10k", "market": "india_prepaid"}
    assert passes(card(), f)[0]
    assert not passes(card(spend_tier=["over_2cr"]), f)[0]
    assert passes(card(market=["global_prepaid"]), f)[0]          # prepaid advice applies to an Indian prepaid brand
    assert not passes(card(market=["india_cod_heavy"]), f)[0]     # COD/RTO advice does not
    r = Retriever([card(), card(spend_tier=["over_2cr"])], BRAIN)
    assert r.stats()["fit_brand"] == 1 and r.search("kill ads")


def test_readiness_asks_for_missing_inputs(tmp_path):
    (tmp_path / "inputs").mkdir()
    rep = readiness.check(Workspace(tmp_path))
    assert not rep["ready"] and "meta_structure" in rep["blocked_by"]
    assert rep["inputs"]["cogs"]["tier"] == "ROAS_MER_FALLBACK"
    md = readiness.requests_markdown(rep, "x")
    assert "What does each product cost you?" in md
