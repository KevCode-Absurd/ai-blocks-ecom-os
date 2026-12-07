"""Intraday refresh of today's numbers (core/console/sync_desk.py): between the 00:05 close and the 06:15 settle,
today's numbers refresh on a timer while the console runs, and the top bar says how old they are.
Made-up brand folders in tmp, a fake refresher, fixed clocks. No network, no model."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from core.console import controls, live_today, sync_desk

NOW = datetime(2026, 12, 1, 11, 0)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(sync_desk, "_INTRADAY_LAST_TRY", {})
    monkeypatch.setattr(sync_desk, "_RECONCILE_RUNNING", False)
    monkeypatch.setattr(controls, "REFRESH", {"state": "idle"})


def _snap(root: Path, day: str = "2026-12-01", as_of: str = "2026-12-01T09:00") -> None:
    p = root / "outputs" / "live" / "today.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"date": day, "as_of": as_of, "meta": {"spend": 10}}), encoding="utf-8")


def _route(monkeypatch, route="api"):
    monkeypatch.setattr(live_today, "meta_route", lambda root, has_claude: {"route": route, "label": "test"}
                        if route else {"route": None, "why": "no token"})


def test_the_pack_default_is_every_two_hours_and_a_brand_can_change_or_stop_it(tmp_path: Path):
    assert sync_desk.intraday_every_min(tmp_path) == 120
    (tmp_path / "tuning.yaml").write_text("sync:\n  intraday_refresh_min: 30\n", encoding="utf-8")
    assert sync_desk.intraday_every_min(tmp_path) == 30
    (tmp_path / "tuning.yaml").write_text("sync:\n  intraday_refresh_min: 0\n", encoding="utf-8")
    assert sync_desk.intraday_every_min(tmp_path) == 0
    assert sync_desk.intraday_needed(tmp_path, now=NOW) == (False, "off")
    (tmp_path / "tuning.yaml").write_text("sync:\n  intraday_refresh_min: -5\n", encoding="utf-8")
    assert sync_desk.intraday_every_min(tmp_path) == 120          # out of range: the pack default holds


def test_due_when_today_is_missing_or_one_interval_old(tmp_path: Path):
    assert sync_desk.intraday_needed(tmp_path, now=NOW) == (True, "no_today_yet")
    _snap(tmp_path, day="2026-11-30", as_of="2026-11-30T22:00")                # yesterday's snapshot is not today's
    assert sync_desk.intraday_needed(tmp_path, now=NOW) == (True, "no_today_yet")
    _snap(tmp_path, as_of="2026-12-01T09:30")
    assert sync_desk.intraday_needed(tmp_path, now=NOW) == (False, "fresh")
    _snap(tmp_path, as_of="2026-12-01T09:00")
    assert sync_desk.intraday_needed(tmp_path, now=NOW) == (True, "old")


def test_never_while_another_sync_runs(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(controls, "REFRESH", {"state": "running"})
    assert sync_desk.intraday_needed(tmp_path, now=NOW) == (False, "busy")
    monkeypatch.setattr(controls, "REFRESH", {"state": "idle"})
    monkeypatch.setattr(sync_desk, "_RECONCILE_RUNNING", True)
    assert sync_desk.intraday_needed(tmp_path, now=NOW) == (False, "busy")
    monkeypatch.setattr(sync_desk, "_RECONCILE_RUNNING", False)
    monkeypatch.setattr(live_today, "brand_state", lambda root: {"state": "running"})
    assert sync_desk.intraday_needed(tmp_path, now=NOW) == (False, "busy")


def test_the_timer_starts_one_read_only_refresh_and_waits_an_interval_after_a_try(tmp_path: Path, monkeypatch):
    _route(monkeypatch, "api")
    calls = []
    fake = lambda root, **kw: calls.append((Path(root), kw))
    r = sync_desk.refresh_intraday_if_due(tmp_path, now=NOW, refresher=fake)
    assert r == {"started": True, "reason": "no_today_yet"}
    assert calls == [(tmp_path, {"include_live_status": True})]
    # the refresh failed (no snapshot written): the next minute's tick does not ask again
    r = sync_desk.refresh_intraday_if_due(tmp_path, now=datetime(2026, 12, 1, 11, 1), refresher=fake)
    assert r == {"started": False, "reason": "tried_recently"} and len(calls) == 1
    # one interval later it tries again
    r = sync_desk.refresh_intraday_if_due(tmp_path, now=datetime(2026, 12, 1, 13, 0), refresher=fake)
    assert r["started"] is True and len(calls) == 2


def test_no_route_or_test_suite_starts_nothing(tmp_path: Path, monkeypatch):
    _route(monkeypatch, None)
    calls = []
    fake = lambda root, **kw: calls.append(root)
    assert sync_desk.refresh_intraday_if_due(tmp_path, now=NOW, refresher=fake) == {"started": False, "reason": "no_route"}
    _route(monkeypatch, "api")
    monkeypatch.setattr(sync_desk, "_INTRADAY_LAST_TRY", {})
    monkeypatch.setenv("ECOMOS_AI_OFF", "1")
    # with no refresher given, the real refresh never starts under the test suite
    assert sync_desk.refresh_intraday_if_due(tmp_path, now=NOW) == {"started": False, "reason": "ai_off"}
    assert calls == []


def test_status_says_when_todays_numbers_are_from_and_when_they_are_stale(tmp_path: Path):
    info = sync_desk._intraday_info(tmp_path, now=NOW)
    assert info["on"] is True and info["every_min"] == 120
    assert info["today_as_of"] is None and info["stale"] is True and info["next_at"] is None
    _snap(tmp_path, as_of="2026-12-01T10:00")
    info = sync_desk._intraday_info(tmp_path, now=NOW)
    assert info["today_as_of"] == "2026-12-01T10:00" and info["age_min"] == 60
    assert info["stale"] is False and info["next_at"] == "2026-12-01T12:00"
    _snap(tmp_path, as_of="2026-12-01T08:30")                          # 150 minutes: past 120 + 15 grace
    info = sync_desk._intraday_info(tmp_path, now=NOW)
    assert info["stale"] is True and info["age_min"] == 150 and info["next_at"] == "2026-12-01T11:00"
    st = sync_desk.status(tmp_path)
    assert {"on", "every_min", "today_as_of", "stale", "next_at"} <= set(st["intraday"])
