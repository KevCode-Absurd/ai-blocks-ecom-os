"""The Ads Manager's data (core/console/manager.py) on a tiny brand: rows per level and per parent, Meta-style columns,
breakdowns that never break, the owner's reject (memory + mute), and the read / draft / publish permission."""

from __future__ import annotations

import pytest

from core.console import controls, manager
from core.test.test_console_controls import DAYS, _brand, no_real_claude as no_real_claude

FRM, TO = DAYS[0], DAYS[-1]


def test_rows_have_meta_columns_children_and_totals(tmp_path):
    root = _brand(tmp_path)
    d = manager.rows(root, FRM, TO, "campaign")
    ids = [r["id"] for r in d["rows"]]
    assert ids == ["111"]                                   # the paused one with no delivery is left off
    r = d["rows"][0]
    n = len(DAYS)
    assert r["spend"] == 1000 * n and r["purchases"] == n and r["roas"] == 4.0 and r["children"] == 1 and r["children_live"] == 1
    assert d["totals"]["spend"] == 1000 * n and d["mode"] == "read"
    assert [x["id"] for x in manager.rows(root, FRM, TO, "campaign", show="all")["rows"]] == ["111", "112"]
    kids = manager.rows(root, FRM, TO, "adset", parent="111")
    assert [x["id"] for x in kids["rows"]] == ["211"] and kids["rows"][0]["children"] == 1
    with pytest.raises(ValueError):
        manager.rows(root, FRM, TO, "campaign", parent="1; drop table x")


def test_breakdowns_answer_even_without_the_tables_and_refuse_unknown_kinds(tmp_path):
    root = _brand(tmp_path)
    for by in manager.BREAKDOWNS:
        out = manager.breakdown(root, FRM, TO, "account", by)
        if by == "format":   # ads with no creative on file fall under "unknown", with their real numbers
            assert [g["key"] for g in out["groups"]["account"]] == ["unknown"] and out["groups"]["account"][0]["spend"] == 1000 * len(DAYS)
        else:
            assert out["groups"] == {} and out["by"] == by
    assert "per campaign" in manager.breakdown(root, FRM, TO, "adset", "placement", ["211"])["note"]
    with pytest.raises(ValueError):
        manager.breakdown(root, FRM, TO, "campaign", "zodiac")


def test_derive_matches_meta_columns():
    m = manager.derive({"spend": 1000, "impressions": 50000, "link_clicks": 500, "landing_page_views": 400, "purchases": 4,
                        "purchase_value": 6000, "gross_profit": 1500})
    assert (m["cpm"], m["ctr"], m["cpc"], m["cost_lpv"], m["cpa"], m["roas"], m["poas"]) == (20.0, 1.0, 2.0, 2.5, 250, 6.0, 1.5)


def test_scale_recommendation_includes_actual_prior_window_roas():
    evidence = {"verdict": "scale", "roas_window": 4.0, "roas_prev_window": 3.56}
    scale = manager._rec("campaign", evidence, 1000, {"scale_step_pct": 20})
    assert scale["verdict"] == "scale"
    assert scale["roas_window"] == 4.0 and scale["roas_prev_window"] == 3.56
    assert scale["action"] == "budget" and scale["value"] == 1200


def test_a_rejected_recommendation_is_remembered_and_muted(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    rec = {"verdict": "pause", "label": "Pause", "action": "pause", "tone": "bad", "why": "losing", "means": "x"}
    monkeypatch.setattr(manager, "recommendations", lambda r, con=None: {("campaign", "111"): rec})
    saved = {}
    from core.memory import agent_memory as mem
    monkeypatch.setattr(mem, "record_episode", lambda root, **k: saved.setdefault("episode", k))
    monkeypatch.setattr(mem, "remember_fact", lambda root, text, **k: saved.setdefault("fact", text) and {"id": "F1"})
    assert manager.rows(root, FRM, TO, "campaign")["rows"][0]["rec"]["label"] == "Pause"
    out = manager.reject(root, {"level": "campaign", "id": "111", "name": "Gold rings - TOF", "verdict": "pause",
                                "label": "Pause", "kind": "timing", "note": "Sale starts Friday"})
    assert out["saved"] and "Bad timing" in out["why"] and "Sale starts Friday" in saved["fact"]
    assert saved["episode"]["what"] == "Owner rejected: Pause on Gold rings - TOF"
    assert "rec" not in manager.rows(root, FRM, TO, "campaign")["rows"][0]
    with pytest.raises(ValueError):
        manager.reject(root, {"level": "campaign", "id": "111", "kind": "because"})


def test_permission_levels(tmp_path):
    root = _brand(tmp_path)
    assert manager.mode(root) == "read" and controls.config(root)["dry_run"] is True
    manager.set_mode(root, "draft")
    assert controls.config(root)["mode"] == "draft" and controls.config(root)["dry_run"] is False
    with pytest.raises(ValueError, match="Draft permission"):
        controls.create(root, {"level": "campaign", "entity_id": "111", "action": "pause"})
    manager.set_mode(root, "read")
    t = controls.create(root, {"level": "campaign", "entity_id": "111", "action": "pause"})
    assert t["status"] == "dry_run"
    with pytest.raises(ValueError):
        manager.set_mode(root, "god")
