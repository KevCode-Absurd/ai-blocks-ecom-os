"""The morning brief and the communications agent: the owner's notification settings, the outbox holding notes for
the brief, alerts only when switched on, the rubric and priorities, the number check on what the model writes, and
reading the owner's reply. Synthetic data only; models are injected callables."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from core.alwayson import comms, gate, notifications, outbox, store


@pytest.fixture
def ws(tmp_path):
    return tmp_path, store.connect(tmp_path)


def brief_on(root, **over):
    notifications.save(root, {**notifications.DEFAULTS, **over})


# ------------------------------------------------------------------ settings
def test_settings_default_off_until_init_then_clean(tmp_path):
    assert notifications.load(tmp_path)["brief"]["on"] is False          # an old brand folder keeps its old behaviour
    assert notifications.ensure(tmp_path)["brief"]["on"] is True          # init turns the brief on
    c = notifications.save(tmp_path, {"brief": {"at": "7:5", "channel": "pigeon"}, "max_alerts_per_day": 99,
                                      "quiet_hours": "23-6", "alerts": {"overspend": False, "bogus": True}})
    assert c["brief"]["at"] == "07:05" and c["brief"]["channel"] == "" and c["max_alerts_per_day"] == 10
    assert c["quiet_hours"] == "23:00-06:00" and "bogus" not in c["alerts"] and c["alerts"]["overspend"] is False
    assert notifications.load(tmp_path)["brief"]["at"] == "07:05"


def test_refresh_window_wraps():
    assert notifications.alert_key("spend_jump") == "overspend" and notifications.alert_key("nope") is None


# ------------------------------------------------------------------ outbox
def test_brief_on_notes_wait_alerts_and_replies_go(ws):
    root, con = ws
    brief_on(root)
    outbox.queue(con, root, "n1", "Daily run 2026-12-04\nNeeds a look: sync failed.")
    outbox.queue(con, root, "a1", "Spend is 3x normal today", kind="alert")
    outbox.queue(con, root, "r1", "Here is the answer", kind="reply")
    sent = []
    n = outbox.dispatch(con, root, send=True, cfg={"channel": "email", "brand_name": "Acme", "email_to": "o@x.y"}, env={},
                        smtp=lambda env, cfg, msg: sent.append(msg) or {"ok": True})
    assert n["sent"] == 2 and n["for_brief"] == 1
    subjects = sorted(m["subject"] for m in sent)
    assert subjects == ["Acme alert: Spend is 3x normal today", "Acme: the answer to your question"]
    assert con.execute("SELECT status FROM outbox WHERE idempotency_key='n1'").fetchone()[0] == "for_brief"


def test_brief_email_carries_html(ws):
    root, con = ws
    brief_on(root)
    outbox.queue(con, root, "brief:1", "text", kind="brief", subject="Acme · Thu: sales", html="<b>hi</b>", dedupe=False)
    sent = []
    outbox.dispatch(con, root, send=True, cfg={"channel": "email", "email_to": "o@x.y"}, env={},
                    smtp=lambda env, cfg, msg: sent.append(msg) or {"ok": True})
    assert sent[0]["subject"] == "Acme · Thu: sales" and sent[0]["html"] == "<b>hi</b>"


def test_brief_off_everything_goes_as_before(ws):
    root, con = ws
    outbox.queue(con, root, "n1", "a plain note")
    sent = []
    outbox.dispatch(con, root, send=True, cfg={"channel": "email", "email_to": "o@x.y"}, env={},
                    smtp=lambda env, cfg, msg: sent.append(msg) or {"ok": True})
    assert len(sent) == 1


# ------------------------------------------------------------------ the gate follows the switches
NOON_IST = datetime(2026, 12, 4, 6, 30, tzinfo=timezone.utc)
NIGHT_IST = datetime(2026, 12, 4, 18, 30, tzinfo=timezone.utc)   # midnight IST


def test_gate_alert_switches_quiet_hours_and_cap(ws):
    root, con = ws
    brief_on(root, max_alerts_per_day=1)
    k = gate.knobs(root)
    k["tz"] = "Asia/Kolkata"
    assert gate.decide(con, root, kind="roas_drop", money=99999, urgent=True, at=NOON_IST, k=k)[0] == "digest"  # off
    assert gate.decide(con, root, kind="spend_jump", money=10, urgent=True, at=NIGHT_IST, k=k)[0] == "digest"   # quiet
    assert gate.offer(con, root, "x1", "Spend jumped", kind="spend_jump", urgent=True, at=NOON_IST, k=k)["route"] == "now"
    assert gate.offer(con, root, "x2", "Spend jumped again", kind="spend_jump", urgent=True, at=NOON_IST, k=k)["route"] == "digest"
    assert con.execute("SELECT kind FROM outbox").fetchone()[0] == "alert"
    assert gate.send_digest(con, root, at=NOON_IST)["kept_for_brief"] is True


# ------------------------------------------------------------------ rubric and priority
LOSING_PAUSE = {"ticket_id": "T-1", "action": "pause", "entity_name": "Prospecting", "confidence": "medium",
                "gp_at_stake_per_month": 78981, "revenue_at_stake_per_month": 459672,
                "evidence": {"roas_window": 1.56, "breakeven_roas": 5.82, "spend": 351691, "window_days": 14}}
TEST_IDEA = {"ticket_id": "T-2", "action": "launch_test", "entity_name": "Fewer ads to 5 groups", "confidence": "low",
             "evidence": {}}


def test_rubric_puts_money_leaking_now_first():
    r = comms.media_buyer_rubric(LOSING_PAUSE, {})
    assert r["urgency"] >= 9 and r["revenue"] >= 7 and r["cost"] >= 6
    assert comms.priority(comms.overall(r), r["urgency"]) == "P0"
    t = comms.media_buyer_rubric(TEST_IDEA, {})
    assert comms.priority(comms.overall(t), t["urgency"]) in ("P3", "P4")
    assert comms.money_score(0) == 0 and comms.money_score(500000) == 10


def _write_tickets(root, tickets, routes):
    d = root / "outputs" / "act"
    d.mkdir(parents=True, exist_ok=True)
    (d / "tickets.json").write_text(json.dumps(tickets), encoding="utf-8")
    (d / "daily_run.json").write_text(json.dumps({"day": "2026-12-04", "tickets": [
        {"ticket_id": t["ticket_id"], "route": r} for t, r in zip(tickets, routes)]}), encoding="utf-8")


def test_collect_sorts_by_priority_and_keeps_notices(ws):
    root, con = ws
    _write_tickets(root, [TEST_IDEA, LOSING_PAUSE], ["ask_owner", "ask_owner"])
    con.execute("INSERT INTO digest(key, kind, text, money, created_at) VALUES ('d1','spend_no_sales','Ad X spent with no sale',"
                "2000, '2026-12-04T00:00:00+00:00')")
    items = comms.collect(root, con)
    ids = [i["id"] for i in items]
    assert ids[0] == "T-1" and "T-2" in ids
    assert [i["priority"] for i in items] == sorted(i["priority"] for i in items)
    assert items[0]["priority"] == "P0" and any(i["kind"] == "notice" for i in items)


# ------------------------------------------------------------------ the writer is checked against the facts
def test_writer_numbers_must_be_in_the_facts(ws):
    root, con = ws
    _write_tickets(root, [LOSING_PAUSE, TEST_IDEA], ["ask_owner", "ask_owner"])
    items = comms.collect(root, con)

    def writer(system, prompt):
        if "THE CHECK FLAGGED" in prompt:   # the rewrite still invents a number: the template stays
            return json.dumps({"opening": "", "items": [{"id": "T-2", "headline": "Test it", "summary": "It will save ₹12,345",
                                                         "steps": ["Yes"]}]})
        return json.dumps({"opening": "Yesterday was quiet.", "items": [
            {"id": "T-1", "headline": "Pause Prospecting", "summary": "It returns 1.56 per rupee; break-even is 5.82.",
             "steps": ["Pause it."], "profit": "About ₹78,981 of gross profit a month."},
            {"id": "T-2", "headline": "Test it", "summary": "It will save ₹12,345 a month.", "steps": ["Run a test."]}]})

    w = comms.write(root, items, {"spend": 23060}, caller=writer, checker=lambda s, p: json.dumps({"flags": []}))
    assert w["texts"]["T-1"]["headline"] == "Pause Prospecting" and w["texts"]["T-1"]["written_by"] == "injected"
    assert w["texts"]["T-2"]["written_by"] == "template"                     # ₹12,345 is in no fact
    assert any(f["id"] == "T-2" for f in w["flagged"]) and w["opening"] == "Yesterday was quiet."


def test_no_model_means_template_for_all(ws):
    root, con = ws
    _write_tickets(root, [LOSING_PAUSE], ["ask_owner"])
    items = comms.collect(root, con)
    w = comms.write(root, items, {}, caller=lambda s, p: (_ for _ in ()).throw(RuntimeError("offline")))
    assert w["texts"]["T-1"]["written_by"] == "template" and w["error"]


# ------------------------------------------------------------------ reading the owner's reply
def test_plain_reply_needs_no_model(tmp_path):
    r = comms.read_reply(tmp_path, "YES 1 3\nNO 2", {"1": "T-1", "2": "T-2", "3": "T-3"},
                         caller=lambda s, p: (_ for _ in ()).throw(AssertionError("no model needed")))
    assert r["decisions"] == {1: "approved", 2: "rejected", 3: "approved"} and r["read_by"] == "rules"


def test_reply_with_reasons_is_read_by_the_model(tmp_path):
    seen = {}

    def reader(system, prompt):
        seen["prompt"] = prompt
        return json.dumps({"decisions": [{"n": 1, "decision": "approved"},
                                         {"n": 2, "decision": "rejected", "reason": "it is our best seller in the sale"}],
                           "question": ""})
    r = comms.read_reply(tmp_path, "go ahead with the first one, not 2 because it is our best seller in the sale",
                         {"1": "T-1", "2": "T-2"}, {"T-1": "Pause Prospecting", "T-2": "Cut budget"}, caller=reader)
    assert r["decisions"] == {1: "approved", 2: "rejected"} and "best seller" in r["reasons"][2]
    assert r["read_by"] == "model" and "Pause Prospecting" in seen["prompt"]


# ------------------------------------------------------------------ Settings > Notifications routes
def test_console_routes_save_moves_the_brief_timer(ws):
    root, con = ws
    from core.alwayson import timers
    from core.console import notifications_routes as nr
    brief_on(root)
    timers.add(con, "job:brief", name="morning_brief", repeat="daily", at_time="09:00", tz="Asia/Kolkata")
    v = nr.notifications_view(root, {}, {})
    assert v["saved"] and v["settings"]["brief"]["at"] == "09:00" and len(v["alerts"]) == len(notifications.ALERTS)
    r = nr.notifications_save(root, {**v["settings"], "brief": {**v["settings"]["brief"], "at": "08:15"}}, {})
    assert r["brief_timer_moved"] is True
    assert con.execute("SELECT at_time FROM timers WHERE name='morning_brief'").fetchone()[0] == "08:15"
    assert nr.notifications_save(root, r["settings"], {})["brief_timer_moved"] is False
