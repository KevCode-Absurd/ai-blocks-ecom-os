"""The always-on layer: inbox dedupe, restart recovery and bursts; timers (repeat rules, clock changes, missed
occurrences); the outbox (SILENT, idempotency, held while sending is off, retries, dead, no repeats); the worker
(one run per burst, deferral on the plan's limit and the daily AI cap, failures reported). Synthetic data only."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.alwayson import __main__ as cli
from core.alwayson import memory, outbox, store, timers, worker

K = {"send": False, "batch_wait_s": 0, "max_ai": 2, "model": "x"}


@pytest.fixture
def ws(tmp_path):
    return tmp_path, store.connect(tmp_path)


def test_redelivery_is_a_noop_and_restart_recovers(ws):
    root, con = ws
    assert store.add_event(con, "slack", "Ev1", "question", {"text": "hi"})
    assert store.add_event(con, "slack", "Ev1", "question", {"text": "hi"}) is None
    e = store.claim_next(con)
    assert e and store.claim_next(con) is None
    assert store.recover(con) == 1 and store.claim_next(con)["id"] == e["id"]


def test_a_burst_is_one_run(ws):
    root, con = ws
    for i in range(3):
        store.add_event(con, "cli", f"n{i}", "note", {"text": f"note {i}"})
    store.add_event(con, "cli", "q", "question", {"text": "?"})
    seen = []
    r = worker.run_one(con, root, K, wait=False, handlers={"note": lambda root, ev, k, con: seen.append(len(ev)) or "SILENT"})
    assert r["status"] == "done" and r["events"] == 3 and seen == [3] and not r["message"]
    assert con.execute("SELECT COUNT(*) FROM events WHERE status='pending'").fetchone()[0] == 1   # the question waits


def test_repeat_rules_and_clock_changes():
    utc = timezone.utc
    # London: clocks go back on 25 Oct 2026; 09:00 local stays 09:00 local
    a = timers.next_after(datetime(2026, 10, 23, 9, 0, tzinfo=utc), "daily", "09:00", "Europe/London")
    b = timers.next_after(a, "daily", "09:00", "Europe/London")
    assert (a.hour, b.hour) == (8, 9)                        # 09:00 BST = 08:00 UTC, 09:00 GMT = 09:00 UTC
    fri = datetime(2026, 11, 27, 12, 0, tzinfo=utc)          # a Friday
    assert timers.next_after(fri, "weekdays", "07:00", "UTC").weekday() == 0
    assert timers.next_after(fri, "weekly:MON,THU", "08:00", "UTC").day == 30
    assert timers.next_after(fri, "every:5m", None, None) == fri + timedelta(minutes=5)
    assert not timers.valid_repeat("hourly") and not timers.valid_repeat("weekly:XYZ") and timers.valid_repeat("every:2h")


def test_follow_up_fires_once(ws):
    root, con = ws
    tid = timers.add(con, "question", note="check", when=store.now() + timedelta(minutes=1))
    later = store.now() + timedelta(minutes=2)
    assert len(timers.fire_due(con, later)) == 1 and timers.fire_due(con, later) == []
    assert con.execute("SELECT status FROM timers WHERE id=?", (tid,)).fetchone()[0] == "fired"
    with pytest.raises(ValueError):
        timers.add(con, "question", when=store.now() - timedelta(minutes=1))


def test_missed_occurrences(ws):
    root, con = ws
    t0 = datetime(2026, 11, 20, 1, 30, tzinfo=timezone.utc)
    tid = timers.add(con, "job:daily", name="d", repeat="daily", at_time="01:30", tz="UTC", when=t0)
    # off for a week, back 2 h after the 27th's run: one catch-up event, the series moves to the 28th
    ev = timers.fire_due(con, datetime(2026, 11, 27, 3, 30, tzinfo=timezone.utc))
    assert len(ev) == 1
    row = con.execute("SELECT due_at FROM timers WHERE id=?", (tid,)).fetchone()
    assert row[0].startswith("2026-11-28T01:30")
    # back 13 h late: nothing fires, the next one is on time
    timers.add(con, "job:daily", name="d", repeat="daily", at_time="01:30", tz="UTC", when=t0)
    assert timers.fire_due(con, datetime(2026, 11, 20, 14, 31, tzinfo=timezone.utc)) == []


def test_outbox_silent_idempotent_held_and_no_repeats(ws):
    root, con = ws
    assert outbox.queue(con, root, "r1:0", "SILENT") is None and outbox.queue(con, root, "r1:0", "  ") is None
    assert outbox.queue(con, root, "r2:0", "2 changes wait for your yes")
    assert outbox.queue(con, root, "r2:0", "something else") is None          # one reply per run
    n = outbox.dispatch(con, root, send=True, cfg={"channel": None}, env={})
    assert n["held"] == 1                                                     # no channel: written out, not sent
    assert (root / "outputs" / "alwayson" / "outbox").exists()
    assert outbox.queue(con, root, "r3:0", "2 changes wait for your yes") is None   # said this week already


def test_retries_then_dead(ws, monkeypatch):
    root, con = ws
    outbox.queue(con, root, "r9:0", "hello")
    boom = lambda *a: (_ for _ in ()).throw(RuntimeError("down"))
    cfg = {"channel": "slack", "slack_channel_id": "C1"}
    for i in range(5):
        con.execute("UPDATE outbox SET next_at=?", (store.iso(store.now() - timedelta(seconds=1)),))
        outbox.dispatch(con, root, send=True, cfg=cfg, env={"SLACK_BOT_TOKEN": "x"}, post=boom)
    r = con.execute("SELECT status, attempts FROM outbox").fetchone()
    assert (r[0], r[1]) == ("dead", 5) and (root / "outputs" / "alwayson" / "dead.md").exists()


def test_owner_only_message_shape():
    ch, url, body, _ = outbox._owner_message({"channel": "whatsapp"}, {"WHATSAPP_OWNER_NUMBER": "+1", "WHATSAPP_PHONE_NUMBER_ID": "9"}, "hi")
    assert ch == "whatsapp" and body["to"] == "+1" and "/9/messages" in url


def test_plan_limit_defers_and_cap(ws, monkeypatch):
    root, con = ws
    store.add_event(con, "cli", "q1", "question", {"text": "how is spend?"})

    def limited(root, ev, k, con):
        raise worker.Deferred("the Claude plan's limit", store.now() + timedelta(hours=1))
    r = worker.run_one(con, root, K, wait=False, handlers={"question": limited})
    assert r["status"] == "deferred"
    row = con.execute("SELECT status, not_before FROM events").fetchone()
    assert row[0] == "pending" and row[1] and store.claim_next(con) is None   # not ready until the hour is up
    con.execute("UPDATE events SET not_before=NULL")
    con.execute("INSERT INTO runs(session, first_event, kind, status, started_at, ai) VALUES ('o', 98, 'question', 'done', ?, 1),"
                "('o', 99, 'question', 'done', ?, 1)", (store.iso(store.now()), store.iso(store.now())))
    r = worker.run_one(con, root, K, wait=False)                              # real handler: the cap (2) is used up
    assert r["status"] == "deferred" and "used up" in r["why"]


def test_failed_run_is_retried_then_tells_the_owner(ws):
    root, con = ws
    store.add_event(con, "cli", "n", "note", {"text": "x"})
    boom = {"note": lambda *a: 1 / 0}
    seen = []
    for _ in range(len(worker.RETRY_AFTER) + 1):
        con.execute("UPDATE events SET not_before=NULL")               # skip the wait between tries
        seen.append(worker.run_one(con, root, K, wait=False, handlers=boom)["status"])
    assert seen == ["retrying"] * len(worker.RETRY_AFTER) + ["failed"]
    assert con.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 1   # told once, not once per try
    assert "failed 4 times" in con.execute("SELECT text FROM outbox").fetchone()[0]


def test_daily_message_is_quiet_when_nothing_to_do():
    assert worker.daily_message({"steps": {"sync": {"ok": True}}, "tickets": []}) == "SILENT"
    m = worker.daily_message({"day": "2026-11-27", "dry_run": True, "steps": {"sync": {"ok": False}},
                              "tickets": [{"ticket_id": "T1", "route": "ask_owner", "action": "pause", "why": "past the kill line"}]})
    assert "sync failed" in m and "T1 pause" in m and "dry run" in m


def test_memory_notes_and_context(tmp_path):
    memory.remember(tmp_path, "Diwali sale runs 1-5 Nov every year", today=None)
    c = memory.context(tmp_path)
    assert "Standing instructions" in c and "Diwali sale" in c


def test_waiting_cancel_and_outside_kinds(ws):
    root, con = ws
    tid = timers.add(con, "job:daily", repeat="daily", at_time="07:00", tz="UTC")
    assert any(w["id"] == f"t{tid}" for w in cli.waiting(root))
    assert cli.cancel(root, f"t{tid}") and not cli.cancel(root, "x1")
    assert cli.OUTSIDE_KINDS == {"question", "note"}                          # no job or approval from outside


def test_init_sets_the_pack_timers(tmp_path):
    r = cli.init(tmp_path)
    assert {"daily_run", "weekly_review", "approvals_watch"} <= set(r["timers"]) and "email_replies" not in r["timers"]
    assert cli.init(tmp_path)["timers"] == r["timers"]                        # init twice: same timers, no copies
    con = store.connect(tmp_path)
    assert con.execute("SELECT COUNT(*) FROM timers").fetchone()[0] == len(r["timers"])


def test_console_agent_screen_data(tmp_path, monkeypatch):
    from core.console import agent, api
    assert agent.info(tmp_path)["ready"] is False                             # before setup: the screen offers "Set it up"
    agent.setup(tmp_path)
    monkeypatch.setattr(agent, "run_now", lambda root: {"started": False})     # no background process in a test
    assert agent.say(tmp_path, "Diwali sale is 1-5 Nov", "note")["event"]
    with pytest.raises(ValueError):
        agent.say(tmp_path, "   ", "question")
    con = store.connect(tmp_path)
    worker.run_one(con, tmp_path, K, wait=False)
    d = agent.info(tmp_path)
    assert d["ready"] and d["send"] is False and len(d["timers"]) >= 3
    assert any(m["who"] == "owner" and m["kind"] == "note" for m in d["conversation"])
    assert any(x["kind"] == "note" for x in d["learned"])
    assert agent.set_send(tmp_path, True, "owner")["send"] is True             # written to the brand's tuning.yaml
    assert agent.set_send(tmp_path, False, "owner")["send"] is False
    agent.save_instructions(tmp_path, "- Never discount below 10%.", "owner")
    assert "Never discount" in memory.context(tmp_path)
    b = api.brand(tmp_path)                                                    # a new brand: the console still opens
    assert b["no_data"] and b["data_to"] is None
