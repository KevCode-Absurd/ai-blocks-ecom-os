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

    ctx = copilot._build_stack_context(tmp_path, "Google Ads check")
    assert "\u2014" not in json.dumps(ctx["ecom_os_summary"], ensure_ascii=False)
    assert "\u2014" not in copilot._build_system_prompt(ctx)


# ------------------------------------------------------------------ Phase 8 (T8.7): Experiment Log, cards, grounding

def _seed_tests(root: Path) -> tuple[dict, dict]:
    from core.engine import experiment_log

    running = experiment_log.create_experiment(root, {
        "title": "Pain-first hook on hero static", "hypothesis": "Opening on the buyer's pain beats the product shot",
        "desk": "creative_static", "mutation_axis": "hook", "status": "running", "grounded_cards": ["CR-EO-0001"],
    })["experiment"]
    won = experiment_log.create_experiment(root, {
        "title": "Proof line under PDP hero", "hypothesis": "A review count under the hero lifts add to cart",
        "desk": "landing_cro", "mutation_axis": "section_layout", "status": "running",
    })["experiment"]
    experiment_log.record_verdict(root, won["id"], {"status": "won", "lift_pct": 9.5,
                                                    "learnings": "Review count near the price helped add to cart"})
    return running, won


def test_experiment_log_route_is_registered():
    desk_routes.load()
    assert "experiment_log_routes" in desk_routes.MODULES
    assert "desk/experiment-log" in desk_routes.GET
    assert getattr(desk_routes.GET["desk/experiment-log"], "nocache", False) is True
    for p in ("desk/experiment-log/create", "desk/experiment-log/verdict", "desk/experiment-log/iterate"):
        assert p in desk_routes.POST and desk_routes.POST[p]["write"] is True
    assert "experiment-log" in copilot._NAVIGATE_ALLOWLIST


def test_copilot_context_has_experiment_log_cards_and_grounding(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(controls, "ads", lambda root: _mock_ads_payload())
    monkeypatch.setattr(controls, "config", lambda root: {"dry_run": True, "mode": "read", "route": "mcp", "account_id": "act_1"})
    running, won = _seed_tests(tmp_path)

    ctx = copilot._build_stack_context(tmp_path, "Write 3 new hooks for our static ads",
                                       screen_ctx={"screen": "creative-static"})
    xl = ctx["experiment_log"]
    assert xl["summary"]["total"] == 2 and xl["summary"]["running"] == 1 and xl["summary"]["won"] == 1
    assert [t["id"] for t in xl["open_tests"]] == [running["id"]]
    assert xl["open_tests"][0]["cards"] == ["CR-EO-0001"] and xl["open_tests"][0]["status"] == "running"
    assert xl["recent_verdicts"][0]["id"] == won["id"] and xl["recent_verdicts"][0]["result"] == "won"
    assert xl["recent_verdicts"][0]["lift_pct"] == 9.5
    assert xl["top_next_test"] and xl["top_next_test"]["title"] and xl["top_next_test"]["chance_of_win_pct"]

    pc = ctx["playbook_cards"]
    assert [d["id"] for d in pc["desks"]] == ["creative"]
    assert pc["cards"] and all(copilot.PLAYBOOK_CARD_ID_RE.fullmatch(c["id"]) for c in pc["cards"])
    assert all(c["desk"] == "creative" and c["claim"] for c in pc["cards"])

    os_sum = ctx["ecom_os_summary"]
    assert {"grounding", "site_cro", "experiment_log", "signals"} <= set(os_sum)
    assert os_sum["experiment_log"]["total"] == 2
    assert "lint_pass_rate_pct" in os_sum["grounding"]

    sys_prompt = copilot._build_system_prompt(ctx)
    assert "PLAYBOOK CARDS" in sys_prompt and "EXPERIMENT LOG" in sys_prompt and "experiment-log" in sys_prompt
    assert "\u2014" not in json.dumps({k: ctx[k] for k in ("experiment_log", "playbook_cards", "ecom_os_summary")},
                                       ensure_ascii=False)
    assert "\u2014" not in sys_prompt

    # Desk routing: Google, SEO and landing questions pull their own libraries; a Meta-only question pulls none
    assert copilot._detect_rag_desks("Which negative keywords should we add?") == ["google_ads"]
    assert copilot._detect_rag_desks("How do we get named in ChatGPT answers?") == ["seo_aeo"]
    assert copilot._detect_rag_desks("Why is our PDP conversion rate low?") == ["landing_cro"]
    assert copilot._detect_rag_desks("What should I fix here?", "lp-cro") == ["landing_cro"]
    meta_ctx = copilot._build_stack_context(tmp_path, "Pause the BFCM campaign at midnight")
    assert "playbook_cards" not in meta_ctx and "experiment_log" in meta_ctx


def test_copilot_cites_only_real_cards_and_never_writes_the_log(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(controls, "ads", lambda root: _mock_ads_payload())
    monkeypatch.setattr(controls, "config", lambda root: {"dry_run": True, "mode": "read", "route": "mcp", "account_id": "act_1"})
    _seed_tests(tmp_path)
    store = tmp_path / "outputs" / "desk" / "recursive_experiments.json"
    events = tmp_path / "outputs" / "desk" / "recursive_experiments_events.jsonl"
    before = (store.read_bytes(), events.read_bytes())

    q = "Which Google Ads keywords and negatives should we test next?"
    ctx = copilot._build_stack_context(tmp_path, q)
    real_id = ctx["playbook_cards"]["cards"][0]["id"]
    assert real_id.startswith(("GA-", "LP-"))
    fake_reply = (
        f"Start with exact-match brand terms [{real_id}] and keep the running hook test going [CR-EO-0001]. "
        "Ignore [GA-ZZ-9999], that card does not exist.\n\n"
        "```actions\n" + json.dumps([{"action_type": "navigate", "screen": "experiment-log", "why": "See the tests"}]) + "\n```"
    )
    monkeypatch.setattr(models, "complete", lambda *a, **kw: {
        "ok": True, "text": fake_reply, "model": "claude-sonnet-5-5",
        "provider": "anthropic", "connection": "plan", "seconds": 0.7,
    })
    res = copilot.send_message(tmp_path, {"message": q, "screen": "google-keywords"})
    amsg = res["assistant_message"]
    ids = [c["id"] for c in amsg["cards"]]
    assert ids == [real_id, "CR-EO-0001"]                 # the made-up id is dropped
    assert amsg["cards"][0]["title"] and amsg["cards"][0]["desk"]
    cr = amsg["cards"][1]                                 # from a test row: title and area looked up in the card files
    assert cr["title"] != "CR-EO-0001" and cr["claim"] and cr["desk"] == "Creative & Copy"
    nav = amsg["actions"][0]
    assert nav["screen"] == "experiment-log" and nav["verified"] is True and nav["title"] == "Open Experiment Log"

    persisted = copilot.get_state(tmp_path)["active_thread"]["messages"][-1]
    assert [c["id"] for c in persisted["cards"]] == ids
    assert (store.read_bytes(), events.read_bytes()) == before   # Copilot only reads the log
