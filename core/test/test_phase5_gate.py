"""Phase 5 gate: case studies become authority-1 cards, the bias audit counts habits against gross profit, sale-only
winners are blocked on everyday days, and the gate reports where the founder-reasoning work stands."""

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd

import core.expert as ex
from core.expert import bias_auditor as ba

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("validators", ROOT / "agents/d2c-meta-media-buyer/validators.py")
v = importlib.util.module_from_spec(_spec)
sys.modules["validators"] = v
_spec.loader.exec_module(v)

CAL = pd.DataFrame([{"event_name": "Diwali sale", "start_date": "2026-10-20", "end_date": "2026-11-05", "status": "confirmed",
                     "discount_pct": 15},
                    {"event_name": "Spring sale", "start_date": "2027-03-10", "end_date": "2027-03-15", "status": "confirmed",
                     "discount_pct": 10},
                    {"event_name": "Maybe sale", "start_date": "2026-12-01", "end_date": "2026-12-03", "status": "draft"}])
SALE_ONLY = {"111": "Countdown sale reel"}


def test_sale_only_winner_blocked_on_everyday_days():
    t = {"action": "relaunch", "entity_id": "111"}
    r = v.sale_mirage(t, SALE_ONLY, CAL, "2026-12-02")      # only a draft sale that day: not a sale window
    assert r.status == "BLOCK" and "Spring sale" in r.reason
    assert v.sale_mirage({"action": "scale", "entity_name": "countdown sale reel "}, SALE_ONLY, CAL, "2026-12-02").status == "BLOCK"
    assert v.sale_mirage({"action": "launch", "ad": {"source_ad_id": "111"}}, SALE_ONLY, CAL, "2026-12-02").status == "BLOCK"


def test_sale_only_winner_allowed_from_ten_days_before_a_confirmed_sale():
    t = {"action": "relaunch", "entity_id": "111"}
    assert v.sale_mirage(t, SALE_ONLY, CAL, "2027-03-01").status == "PASS"    # 9 days before Spring sale
    assert v.sale_mirage(t, SALE_ONLY, CAL, "2027-02-27").status == "BLOCK"   # 11 days before
    assert v.sale_mirage(t, SALE_ONLY, CAL, "2026-11-01").status == "PASS"    # inside Diwali
    assert v.sale_mirage({"action": "pause", "entity_id": "111"}, SALE_ONLY, CAL, "2026-12-02").status == "SKIP"
    assert v.sale_mirage({"action": "scale", "entity_id": "222"}, SALE_ONLY, CAL, "2026-12-02").status == "PASS"


def test_run_all_reads_sale_only_winners_from_the_brand(tmp_path):
    (tmp_path / "outputs/creative-intel").mkdir(parents=True)
    pd.DataFrame([{"ad_id": "111", "ad_name": "Countdown sale reel", "sale_only_winner": True},
                  {"ad_id": "222", "ad_name": "Evergreen", "sale_only_winner": False}]).to_csv(
        tmp_path / "outputs/creative-intel/ad_windows.csv", index=False)
    (tmp_path / "inputs").mkdir()
    CAL.to_csv(tmp_path / "inputs/sales_calendar.csv", index=False)
    brain = {"guardrails": {"max_daily_spend": 10**9}}
    r = v.run_all({"action": "relaunch", "entity_id": "111"}, brain, "PASS", brand_root=tmp_path, today="2026-12-02")
    assert r["verdict"] == "BLOCK" and any(c["rule"] == "R23 sale-only winners" and c["status"] == "BLOCK" for c in r["checks"])


def _replay(tmp_path):
    o = tmp_path / "outputs"
    (o / "decision-planner").mkdir(parents=True)
    (o / "data-analyst").mkdir(parents=True)
    rows = []
    for i in range(10):   # big raises: 2 of 10 paid
        rows.append({"action": "scale_up", "day": f"2026-01-{i + 1:02d}", "change_pct": 60, "verdict": "paid" if i < 2 else "broke",
                     "gp_change_7d": 5000 if i < 2 else -10000, "pre_roas": 4})
    for i in range(6):    # small raises: 3 of 6 paid
        rows.append({"action": "scale_up", "day": f"2026-02-{i + 1:02d}", "change_pct": 15, "verdict": "paid" if i < 3 else "broke",
                     "gp_change_7d": 1000})
    for i in range(6):    # slow kills: rule fired, paused 5 days late
        rows.append({"action": "pause", "day": f"2026-03-{i + 1:02d}", "kill_rule_fired": "2026-02-25", "days_late": 5,
                     "gp_lost_while_late": -20000, "verdict": "right_pause"})
    for i in range(5):
        rows.append({"action": "launch", "day": f"2026-04-{i + 1:02d}", "verdict": "never_paid", "lifetime_gp": -50000,
                     "lifetime_spend": 100000, "first14_roas": 1.2})
    pd.DataFrame(rows).to_csv(o / "decision-planner/replay_events.csv", index=False)
    (o / "decision-planner/replay_summary.json").write_text(json.dumps({"breakeven_roas": 5.0}))
    pd.DataFrame([{"campaign_name": "A", "last_12m_roas_trap": True, "last_12m_spend": 200000, "last_12m_gp_after_ads": -30000},
                  {"campaign_name": "B", "last_12m_roas_trap": False, "last_12m_spend": 100000, "last_12m_gp_after_ads": 9000}]
                 ).to_csv(o / "data-analyst/retro_campaigns.csv", index=False)
    (tmp_path / "brand_brain.json").write_text(json.dumps({"economics": {"target_roas": 3.0}}))
    return tmp_path


def test_bias_audit_counts_habits_against_gross_profit(tmp_path):
    r = ba.audit(_replay(tmp_path))
    f = {x["id"]: x for x in r["findings"]}
    assert f["slow_kills"]["events"] == 6 and f["slow_kills"]["rupees"] == -120000
    assert "median 5.0 days late" in f["slow_kills"]["evidence"]
    assert f["over_scaling"]["events"] == 10 and "20% of them paid" in f["over_scaling"]["evidence"] and "50% of the 6" in f["over_scaling"]["evidence"]
    assert f["over_scaling"]["guardrail"] is None                     # already a hard rule for the agent
    assert f["roas_traps"]["rupees"] == -30000 and f["launches_never_paid"]["rupees"] == -250000
    assert "target_below_breakeven" in f and f["target_below_breakeven"]["guardrail"]["type"] == "fact"
    assert [x["kind"] for x in r["findings"]].index("instinct") > max(i for i, x in enumerate(r["findings"]) if x["kind"] == "bias") \
        if any(x["kind"] == "instinct" for x in r["findings"]) else True
    assert ba.audit(tmp_path / "nothing")["status"] == "NO_DATA"


def test_bias_audit_proposes_guardrails_once_as_drafts(tmp_path, monkeypatch):
    root = _replay(tmp_path)
    monkeypatch.setattr(ex, "store_path", lambda scope, b: (tmp_path / f"{scope}_inputs.jsonl"))
    r = ba.audit(root)
    first = ba.propose(root, r)
    assert first and all(e["status"] == "draft" and e["by"] == "bias_auditor" for e in ex.state(root))
    assert ba.propose(root, r) == []                                  # never proposed twice
    kinds = {e["source"]: e["type"] for e in ex.state(root)}
    assert kinds["bias_audit:slow_kills"] == "rule" and kinds["bias_audit:target_below_breakeven"] == "fact"


def test_case_study_compiles_to_an_authority_one_case_card():
    e = {"id": "EX-0042", "type": "case_study", "by": "owner", "at": "2026-11-25T10:00:00Z",
         "structured": {"title": "Diwali scaling on a tight budget", "context": "Gold jewellery, AOV 25k, Diwali 2025.",
                        "trigger": "Sale-day CPA under half of target for 2 days", "steps": ["Raise 20% a day", "Stop at 3x"],
                        "outcome": "GP up 40% over the sale", "claim": "Raise 20% a day while sale CPA stays under half of target.",
                        "exceptions": ["Not outside a confirmed sale"], "skill": "decision-planner",
                        "preconditions": {"cash": ["normal", "strong", "tight|normal|strong"], "team": []}}}
    c = ex.card_from(e)
    assert c["card_type"] == "case" and c["authority_tier"] == 1 and c["id"] == "MB-EX-0042"
    assert "Trigger: Sale-day CPA" in c["body"] and "Outcome: GP up 40%" in c["body"]
    assert c["steps"] == ["Raise 20% a day", "Stop at 3x"] and c["exceptions"] == ["Not outside a confirmed sale"]
    assert c["preconditions"] == {"cash": ["normal", "strong"]}       # placeholders and empty lists dropped
    assert "case_study" in ex.TYPES and "case_study" in ex.SCHEMAS


def test_gate_reports_rules_calendar_and_anti_mirage(tmp_path, monkeypatch):
    monkeypatch.setattr(ex, "store_path", lambda scope, b: (tmp_path / f"{scope}_inputs.jsonl"))
    (tmp_path / "outputs/creative-intel").mkdir(parents=True)
    pd.DataFrame([{"ad_id": "111", "ad_name": "Countdown sale reel", "sale_only_winner": True}]).to_csv(
        tmp_path / "outputs/creative-intel/ad_windows.csv", index=False)
    (tmp_path / "inputs").mkdir()
    CAL.to_csv(tmp_path / "inputs/sales_calendar.csv", index=False)
    g = ex.gate(tmp_path, today="2026-12-02")
    assert g["anti_mirage"] == {"sale_only_winners": 1, "blocked_on_everyday_day": 1, "day_tested": "2026-12-02", "ok": True}
    assert g["calendar"] == {"confirmed": 2, "draft": 1} and g["rules_needed"] == 30
    assert any("draft calendar" in x for x in g["open"])
