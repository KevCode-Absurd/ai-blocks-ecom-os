"""Tests for automatic T-1 daily reconciliation scheduling and core-only fast sync."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from core.console import controls, sync_desk


def _stub_freshness(monkeypatch, *, meta_latest: str, store_latest: str):
    monkeypatch.setattr(
        sync_desk,
        "_source_freshness",
        lambda root: {
            "sources": {
                "meta": {"latest": meta_latest},
                "store": {"latest": store_latest},
            },
            "stale": meta_latest < "2026-11-30" or store_latest < "2026-11-30",
        },
    )


def test_reconcile_schedule_windows(monkeypatch, tmp_path: Path):
    # Before 00:05 local time -> never due yet
    _stub_freshness(monkeypatch, meta_latest="2026-11-29", store_latest="2026-11-29")
    due, phase = sync_desk.reconcile_needed(tmp_path, now=datetime(2026, 12, 1, 0, 4))
    assert (due, phase) == (False, "")

    # At 00:05 with yesterday (2026-11-30) missing -> due immediately
    due, phase = sync_desk.reconcile_needed(tmp_path, now=datetime(2026, 12, 1, 0, 5))
    assert (due, phase) == (True, "missing_yesterday")

    # Once yesterday IS loaded and reconciled at 00:10 -> not due at 03:00
    _stub_freshness(monkeypatch, meta_latest="2026-11-30", store_latest="2026-11-30")
    sync_desk._save_reconcile_state(tmp_path, {
        "last_reconciled_for": "2026-11-30",
        "last_ok_at": "2026-12-01T00:10:00",
        "last_status": "ok",
    })
    due, phase = sync_desk.reconcile_needed(tmp_path, now=datetime(2026, 12, 1, 3, 0))
    assert (due, phase) == (False, "")

    # At 06:15 -> morning attribution settle pass becomes due
    due, phase = sync_desk.reconcile_needed(tmp_path, now=datetime(2026, 12, 1, 6, 15))
    assert (due, phase) == (True, "morning_settle")

    # Once settled after 06:15 -> done for the day
    sync_desk._save_reconcile_state(tmp_path, {
        "last_reconciled_for": "2026-11-30",
        "last_ok_at": "2026-12-01T06:18:00",
        "last_status": "ok",
    })
    due, phase = sync_desk.reconcile_needed(tmp_path, now=datetime(2026, 12, 1, 14, 0))
    assert (due, phase) == (False, "")


def test_reconcile_failure_cooldown(monkeypatch, tmp_path: Path):
    _stub_freshness(monkeypatch, meta_latest="2026-11-29", store_latest="2026-11-29")
    sync_desk._save_reconcile_state(tmp_path, {
        "last_attempt_at": "2026-12-01T08:00:00",
        "last_status": "failed",
    })
    # Within 30-min cooldown -> skip
    due, _ = sync_desk.reconcile_needed(tmp_path, now=datetime(2026, 12, 1, 8, 15))
    assert due is False
    # Past 30-min cooldown -> retry
    due, phase = sync_desk.reconcile_needed(tmp_path, now=datetime(2026, 12, 1, 8, 35))
    assert (due, phase) == (True, "missing_yesterday")


def test_core_daily_items_excludes_heavy_media_batches():
    assert "account_daily" in controls.CORE_DAILY_ITEMS
    assert "campaign_daily" in controls.CORE_DAILY_ITEMS
    assert "ad_daily" in controls.CORE_DAILY_ITEMS
    assert "placement_daily" in controls.CORE_DAILY_ITEMS
    assert "live_status" in controls.CORE_DAILY_ITEMS
    assert "media_images" not in controls.CORE_DAILY_ITEMS
    assert "media_videos" not in controls.CORE_DAILY_ITEMS
