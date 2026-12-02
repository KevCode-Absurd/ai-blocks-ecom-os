"""End-to-end tests for Full-Stack Claude Copilot (core/console/copilot.py) and Scheduled Actions (core/console/scheduler.py)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from core import models
from core.console import controls, copilot, desk_routes, scheduler


def _mock_ads_payload():
    return {
        "rows": [
            {
                "id": "120210001", "level": "campaign", "name": "BL - TOF - BFCM Sale - 27/11",
                "status": "ACTIVE", "effective": "ACTIVE", "budget": 15000, "y_spend": 14200,
                "spend": 98000, "purchases": 18, "revenue": 340000, "roas": 3.47, "poas": 1.18,
            },
            {
                "id": "120210002", "level": "campaign", "name": "BL - TOF - Evergreen Bestsellers",
                "status": "PAUSED", "effective": "PAUSED", "budget": 8000, "y_spend": 0,
                "spend": 45000, "purchases": 10, "revenue": 190000, "roas": 4.22, "poas": 1.45,
            },
        ],
        "mode": "read",
        "dry_run": True,
    }


def test_scheduler_lifecycle_and_midnight_tick(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(controls, "config", lambda root: {"dry_run": True, "mode": "read", "route": "mcp", "account_id": "act_1"})
    executed_calls = []

    def fake_controls_create(root, body, by="owner", executor=None):
        executed_calls.append((body, by))
        return {
            "ticket_id": f"OC-TEST-{len(executed_calls)}",
            "status": "dry_run",
            "dry_run": True,
            "result": f"dry run: would {body['action']} {body['entity_id']}",
        }

    monkeypatch.setattr(controls, "create", fake_controls_create)

    now = datetime(2026, 11, 30, 23, 30, 0)
    midnight = "2026-12-01T00:00:00"
    morning = "2026-12-01T06:00:00"

    j_pause = scheduler.add_job(tmp_path, {
        "action": "pause", "level": "campaign", "entity_id": "120210001",
        "entity_name": "BL - TOF - BFCM Sale - 27/11", "run_at": midnight,
        "why": "Turn off BFCM at midnight",
    })
    assert j_pause["id"].startswith("SA-") and j_pause["status"] == "scheduled"

    j_on = scheduler.add_job(tmp_path, {
        "action": "turn_on", "level": "campaign", "entity_id": "120210002",
        "entity_name": "BL - TOF - Evergreen Bestsellers", "run_at": morning,
        "why": "Enable Evergreen at 6 AM",
    })
    assert j_on["action"] == "restart" and j_on["status"] == "scheduled"

    j_rem = scheduler.add_job(tmp_path, {
        "action": "reminder", "title": "Check Tuesday ROAS", "note": "Review early Tuesday pacing",
        "run_at": midnight,
    })
    assert j_rem["action"] == "reminder"

    # Validation guards
    with pytest.raises(ValueError):
        scheduler.add_job(tmp_path, {"action": "pause", "run_at": midnight})
    with pytest.raises(ValueError):
        scheduler.add_job(tmp_path, {"action": "budget", "entity_id": "120210001", "value": -100, "run_at": midnight})

    # Before midnight -> nothing executes
    assert scheduler.tick_once(tmp_path, now=now) == []
    assert len(executed_calls) == 0

    # At midnight -> pause + reminder fire; 6 AM job stays scheduled!
    fired = scheduler.tick_once(tmp_path, now=datetime(2026, 12, 1, 0, 0, 5))
    assert len(fired) == 2
    assert len(executed_calls) == 1
    assert executed_calls[0][0]["action"] == "pause" and executed_calls[0][0]["entity_id"] == "120210001"
    assert (tmp_path / "outputs" / "console" / "reminders.jsonl").exists()

    jobs = {j["id"]: j for j in scheduler.list_jobs(tmp_path)}
    assert jobs[j_pause["id"]]["status"] == "executed" and jobs[j_pause["id"]]["ticket_id"] == "OC-TEST-1"
    assert jobs[j_rem["id"]]["status"] == "executed"
    assert jobs[j_on["id"]]["status"] == "scheduled"

    # Reschedule & cancel
    rs = scheduler.reschedule_job(tmp_path, j_on["id"], "2026-12-01T07:30:00")
    assert rs["run_at"].startswith("2026-12-01T07:30") and rs["status"] == "scheduled"
    cn = scheduler.cancel_job(tmp_path, j_on["id"])
    assert cn["status"] == "cancelled"
    assert scheduler.delete_job(tmp_path, j_on["id"]) is True


def test_copilot_chat_action_validation_and_execution(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(controls, "ads", lambda root: _mock_ads_payload())
    monkeypatch.setattr(controls, "config", lambda root: {"dry_run": True, "mode": "read", "route": "mcp", "account_id": "act_1"})

    future_iso = (datetime.now() + timedelta(hours=3)).replace(second=0, microsecond=0).isoformat()
    fake_reply = (
        "Got it — I found your active **BFCM Sale** campaign (`120210001`). "
        "Click **Confirm & Schedule** below to pause it at midnight via Claude + Meta MCP.\n\n"
        "```actions\n"
        + json.dumps([
            {
                "action_type": "pause", "title": "Pause BFCM Sale at midnight",
                "level": "campaign", "entity_id": "120210001", "entity_name": "BL - TOF - BFCM Sale - 27/11",
                "run_at": future_iso, "why": "End BFCM at midnight",
            },
            {
                "action_type": "pause", "title": "Hallucinated ID should be dropped",
                "level": "campaign", "entity_id": "999999999", "entity_name": "Fake Campaign",
                "run_at": future_iso, "why": "Invalid",
            },
            {
                "action_type": "launch_draft", "title": "Launch Evergreen High-ROAS Draft",
                "note": "Launch Evergreen category draft targeting women 35-54", "optimize_for": "roas",
                "why": "Keep Tuesday momentum",
            },
        ])
        + "\n```"
    )
    monkeypatch.setattr(models, "complete", lambda *a, **kw: {
        "ok": True, "text": fake_reply, "model": "claude-sonnet-5-5",
        "provider": "anthropic", "connection": "plan", "seconds": 1.4,
    })

    # Verify routes registered in desk_routes
    desk_routes.load()
    assert "desk/copilot/state" in desk_routes.GET
    assert "desk/copilot/send" in desk_routes.POST
    assert "desk/copilot/execute" in desk_routes.POST

    # 1. Send message -> hallucinated ID dropped, real ID enriched + launch_draft preserved
    res = copilot.send_message(tmp_path, {"message": "Turn off BFCM campaigns at midnight tonight", "screen": "profit"})
    assert res["ok"] is True
    amsg = res["assistant_message"]
    assert "```actions" not in amsg["text"]
    acts = amsg["actions"]
    assert len(acts) == 2
    pause_act = next(a for a in acts if a["action_type"] == "pause")
    assert pause_act["entity_id"] == "120210001" and pause_act["roas_7d"] == 3.47 and pause_act["state"] == "proposed"

    # 2. Confirm & schedule the pause card -> arms persistent scheduler job + updates card state!
    ex = copilot.execute_action(tmp_path, {
        **pause_act, "thread_id": res["thread"]["id"], "action_id": pause_act["action_id"],
    })
    assert ex["ok"] is True and ex["mode"] == "scheduled"
    assert ex["job"]["entity_id"] == "120210001" and ex["job"]["status"] == "scheduled"

    st = copilot.get_state(tmp_path)
    assert len(st["schedules"]) == 1 and st["schedules"][0]["id"] == ex["job"]["id"]
    persisted_act = next(a for a in st["active_thread"]["messages"][-1]["actions"] if a["action_id"] == pause_act["action_id"])
    assert persisted_act["state"] == "scheduled" and persisted_act["job_id"] == ex["job"]["id"]

    # 3. Launch draft handoff
    ld = next(a for a in acts if a["action_type"] == "launch_draft")
    ex_ld = copilot.execute_action(tmp_path, {**ld, "thread_id": res["thread"]["id"], "action_id": ld["action_id"]})
    assert ex_ld["ok"] is True and ex_ld["mode"] == "open_launch" and "Evergreen" in ex_ld["draft_seed"]["note"]

    # 4. Thread management
    t2 = copilot.manage_thread(tmp_path, {"action": "new"})
    assert t2["ok"] and len(t2["threads"]) == 2
    t_del = copilot.manage_thread(tmp_path, {"action": "delete", "thread_id": t2["active_thread"]["id"]})
    assert t_del["ok"] and len(t_del["threads"]) == 1


def test_copilot_navigate_new_hub_and_google_screens(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(controls, "ads", lambda root: _mock_ads_payload())
    monkeypatch.setattr(controls, "config", lambda root: {"dry_run": True, "mode": "read", "route": "mcp", "account_id": "act_1"})

    screens = ["brand-overview", "google-overview", "google-keywords", "google-audit", "creative-google"]
    fake_reply = (
        "You can inspect your Google Ads readiness and Overall Brand Hub across these screens.\n\n"
        "```actions\n"
        + json.dumps([{"action_type": "navigate", "screen": scr, "why": f"Open #{scr}"} for scr in screens])
        + "\n```"
    )
    monkeypatch.setattr(models, "complete", lambda *a, **kw: {
        "ok": True, "text": fake_reply, "model": "claude-sonnet-5-5",
        "provider": "anthropic", "connection": "plan", "seconds": 0.9,
    })

    res = copilot.send_message(tmp_path, {"message": "Open the new brand and Google screens", "screen": "brand-overview"})
    assert res["ok"] is True
    acts = res["assistant_message"]["actions"]
    assert [a["screen"] for a in acts] == screens
    assert all(a["verified"] is True for a in acts)
    assert acts[0]["title"] == "Open Overall Brand"
    assert acts[1]["title"] == "Open Google Overview"

    nav_res = copilot.execute_action(
        tmp_path,
        {**acts[1], "thread_id": res["thread"]["id"], "action_id": acts[1]["action_id"]},
    )
    assert nav_res["ok"] is True and nav_res["mode"] == "navigate" and nav_res["screen"] == "google-overview"

    ctx = copilot._build_stack_context(tmp_path, "Google Ads check")  # noqa: SLF001
    assert "\u2014" not in json.dumps(ctx["ecom_os_summary"], ensure_ascii=False)
    assert "\u2014" not in copilot._build_system_prompt(ctx)  # noqa: SLF001
