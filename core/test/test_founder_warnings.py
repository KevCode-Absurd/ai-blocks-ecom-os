"""Tests for per-brand founder warning resolution with context and AI memory sync."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.console import founder_routes as fr
from core.console import memory_screen


def _sample_report(warnings: list[str]) -> dict:
    return {"enabled": True, "headline": {}, "warnings": list(warnings)}


def test_resolve_edit_reopen_and_memory_lifecycle(tmp_path: Path):
    root = tmp_path / "brand-alpha"
    root.mkdir()
    w1 = "Cancelled prepaid order(s) still show PAID with no refund in the store: #1012, #1018."
    w2 = "3 order(s) have no courier bill yet; their freight is an estimate."

    # Initially both warnings are unresolved
    rep0 = fr._apply_warning_resolutions(root, _sample_report([w1, w2]))
    assert rep0["warnings"] == [w1, w2]
    assert len(rep0["warning_items"]) == 2
    assert rep0["resolved_warnings"] == []

    # Resolve w1 with context + save_to_memory=True
    res = fr.resolve_warning(root, {
        "text": w1,
        "note": "Checked payment gateway: both refunds settled last Friday.",
        "save_to_memory": True,
    }, by="founder@example.com")
    assert res["ok"] is True
    item = res["item"]
    assert item["saved_to_memory"] is True
    assert item["memory_fact_id"] is not None
    assert item["resolved_by"] == "founder@example.com"

    # Memory screen now contains the fact under subject="brand"
    mem = memory_screen.overview(root)
    active = mem["facts"]["rows"]
    assert any("both refunds settled last Friday" in f["statement"] and f["subject"]["id"] == "brand" for f in active)

    # Filtered report hides w1 and lists it in resolved_warnings
    rep1 = fr._apply_warning_resolutions(root, _sample_report([w1, w2]))
    assert rep1["warnings"] == [w2]
    assert len(rep1["warning_items"]) == 1
    assert len(rep1["resolved_warnings"]) == 1
    assert rep1["resolved_warnings"][0]["active_match"] is True
    assert rep1["resolved_warnings"][0]["note"] == "Checked payment gateway: both refunds settled last Friday."

    # Edit context note in place (should update memory fact instead of duplicating)
    res2 = fr.resolve_warning(root, {
        "key": item["key"],
        "text": w1,
        "note": "Refunds settled via gateway UTR 998877; store status left unchanged.",
        "save_to_memory": False,
    }, by="founder@example.com")
    assert res2["item"]["saved_to_memory"] is True
    mem2 = memory_screen.overview(root)
    assert any("UTR 998877" in f["statement"] for f in mem2["facts"]["rows"])
    assert not any("settled last Friday" in f["statement"] for f in mem2["facts"]["rows"])

    # Reopen restores w1 to active warnings and retires the memory fact
    reop = fr.reopen_warning(root, {"key": item["key"]}, by="founder@example.com")
    assert reop["ok"] is True
    assert reop["resolved_count"] == 0

    rep2 = fr._apply_warning_resolutions(root, _sample_report([w1, w2]))
    assert rep2["warnings"] == [w1, w2]
    assert rep2["resolved_warnings"] == []
    mem3 = memory_screen.overview(root)
    assert not any("UTR 998877" in f["statement"] for f in mem3["facts"]["rows"])


def test_topic_matching_survives_count_and_order_changes(tmp_path: Path):
    root = tmp_path / "brand-beta"
    root.mkdir()
    w_old = "3 order(s) have no courier bill yet; their freight is an estimate."
    w_new = "9 order(s) have no courier bill yet; their freight is an estimate."
    o_old = "11 owner test order(s) excluded: #1001, #1002, #1003."
    o_new = "14 owner test order(s) excluded: #1001, #1002, #1003, #1099."

    # Exact match only: count change brings it back
    fr.resolve_warning(root, {
        "text": w_old,
        "note": "Courier invoices arrive weekly on Mondays.",
        "match_topic": False,
        "save_to_memory": False,
    })
    rep_exact = fr._apply_warning_resolutions(root, _sample_report([w_new]))
    assert rep_exact["warnings"] == [w_new]
    assert rep_exact["resolved_warnings"][0]["active_match"] is False

    # Topic match enabled: stays resolved when counts/order numbers shift
    fr.resolve_warning(root, {
        "text": o_old,
        "note": "Internal QA test orders; safe to ignore.",
        "match_topic": True,
        "save_to_memory": False,
    })
    rep_topic = fr._apply_warning_resolutions(root, _sample_report([o_new]))
    assert rep_topic["warnings"] == []
    assert any(r["active_match"] and r["match_topic"] for r in rep_topic["resolved_warnings"])


def test_validation_and_brand_isolation(tmp_path: Path):
    brand_a = tmp_path / "brand-a"
    brand_b = tmp_path / "brand-b"
    brand_a.mkdir()
    brand_b.mkdir()
    warn = "Store tags say RTO but the courier says delivered: #1066 (counted as delivered)."

    with pytest.raises(ValueError):
        fr.resolve_warning(brand_a, {"text": warn, "note": "   "})
    with pytest.raises(ValueError):
        fr.resolve_warning(brand_a, {"text": "", "note": "Verified."})
    with pytest.raises(ValueError):
        fr.reopen_warning(brand_a, {"key": ""})

    fr.resolve_warning(brand_a, {"text": warn, "note": "Customer confirmed delivery.", "save_to_memory": False})
    assert fr._apply_warning_resolutions(brand_a, _sample_report([warn]))["warnings"] == []
    assert fr._apply_warning_resolutions(brand_b, _sample_report([warn]))["warnings"] == [warn]
