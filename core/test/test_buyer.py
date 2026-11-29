"""Buying desk reports on a seeded local warehouse. No account writes or network calls."""

from datetime import date, timedelta

import pytest

from core.console import buyer, controls, manager
from core.memory.warehouse import connect
from core.test.test_console_controls import DAYS, _brand


def test_reports_use_actual_window_and_skip_unknown_costs(tmp_path):
    root = _brand(tmp_path)
    start, end = DAYS[0], DAYS[-1]
    diagnosis = buyer.report(root, start, end, "diagnose", "campaign", "111")
    assert diagnosis["current"]["spend"] == 7000
    assert diagnosis["current"]["roas"] == 4
    assert not diagnosis["previous"] and diagnosis["focus"] is None
    assert "profit_after_ads" not in diagnosis["current"]
    assert diagnosis["coverage"]["days"] == 7 and diagnosis["settling"]
    assert buyer.report(root, start, end, "plan")["items"][0]["budget"] == 5000
    assert buyer.report(root, start, end, "creative")["formats"][0]["format"] == "Unknown"
    assert not buyer.report(root, start, end, "commerce")["inventory"]["configured"]
    assert buyer.report(root, start, end, "followup")["items"] == []
    with pytest.raises(ValueError, match="Select a valid"):
        buyer.report(root, start, end, "diagnose", "campaign", "not an ID")


def test_review_deduplicates_children_and_preserves_spend_evidence(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    pause = {"verdict": "pause", "label": "Pause", "action": "pause", "spend_window": 3000, "why": "Private evidence", "pause_bar": 3}
    monkeypatch.setattr(manager, "recommendations", lambda *_: {
        "_basis": {"window_days": 7}, ("campaign", "111"): pause, ("adset", "211"): pause, ("ad", "311"): pause,
    })
    result = buyer.report(root, DAYS[0], DAYS[-1], "review", include_profit=False)
    assert result["grouped"] == 2 and result["total"] == 1
    item = result["items"][0]
    assert item["id"] == "111" and item["sample"] == "limited" and item["purchases"] == 7
    assert item["rec"]["spend_window"] == 3000 and "why" not in item["rec"] and "pause_bar" not in item["rec"]


def test_mixed_attribution_does_not_double_count(tmp_path):
    root = _brand(tmp_path)
    con = connect(root / "warehouse.duckdb")
    try:
        con.execute("""INSERT INTO main.meta_daily_insights
            (date, level, entity_id, attribution_setting, spend, purchases, purchase_value)
            VALUES (?, 'account', 'act', '7d_click', 1000, 100, 400000)""", [DAYS[0]])
    finally:
        con.close()
    data = buyer.report(root, DAYS[0], DAYS[-1], "diagnose")
    assert data["coverage"]["settings"] == ["7d_click", "default"]
    assert data["coverage"]["setting"] == "default" and data["current"]["purchases"] == 7


def test_campaign_keeps_its_attribution_with_an_account_default(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    con = connect(root / "warehouse.duckdb")
    try:
        con.execute("""UPDATE main.meta_daily_insights SET attribution_setting='7d_click', purchase_value=100
            WHERE level='campaign'""")
        con.execute("""INSERT INTO main.meta_daily_insights
            (date, level, entity_id, attribution_setting, spend, purchases, purchase_value)
            VALUES (?, 'campaign', '111', '1d_view', 8000, 100, 400000)""", [DAYS[0]])
    finally:
        con.close()
    monkeypatch.setattr(manager, "_breakeven", lambda _root: 5.0)
    rows = manager.rows(root, DAYS[0], DAYS[-1], "campaign")
    assert rows["rows"][0]["spend"] == 7000 and rows["mixed_attribution"]
    result = buyer.report(root, DAYS[0], DAYS[-1], "diagnose", "campaign", "111")
    assert result["coverage"]["setting"] == "7d_click" and result["current"]["purchases"] == 7
    recs = manager.recommendations(root)
    assert recs[("campaign", "111")]["evidence_attribution"] == "7d_click"


def test_followup_excludes_change_day_and_waits_for_settled_data(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    applied = date.fromisoformat(DAYS[0]) + timedelta(days=3)
    monkeypatch.setattr(controls, "controls", lambda *_a, **_k: [
        {"ticket_id": "preview", "mode": "read", "status": "done", "finished": str(applied)},
        {"ticket_id": "confirmed", "mode": "publish", "status": "done", "finished": str(applied),
         "level": "campaign", "entity_id": "111", "entity_name": "Campaign", "action": "budget",
         "review": {"expected": "Higher spend"}},
    ])
    data = buyer.report(root, DAYS[0], DAYS[-1], "followup")["items"]
    assert [r["id"] for r in data] == ["confirmed"]
    r = data[0]
    assert r["state"] == "waiting" and r["expected"] == "Higher spend"
    assert r["before_to"] == applied - timedelta(days=1) and r["after_from"] == applied + timedelta(days=1)
    assert not r["after"]
