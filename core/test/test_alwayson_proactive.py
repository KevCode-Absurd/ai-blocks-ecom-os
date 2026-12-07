"""The proactive layer: watchers (code checks on a synthetic warehouse), the interrupt gate (value vs cost, quiet
hours, the daily cap, urgent, learning from feedback, the digest), the observer (checked JSON, progress files that the
next look reads, one follow-up per task with a cap, a plain reply kept as fyi), the wake catch-up and the install
script. Synthetic data only; Claude is never called."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import duckdb
import pytest

from core.alwayson import __main__ as cli
from core.alwayson import gate, observer, store, timers, watchers, worker

K = {"send": False, "batch_wait_s": 0, "max_ai": 5, "model": "x"}
GK = {"max": 2, "quiet": "22:00-08:00", "cost": 500.0, "tz": "Asia/Kolkata"}
NOON_IST = datetime(2026, 12, 3, 6, 30, tzinfo=timezone.utc)      # 12:00 in Kolkata
NIGHT_IST = datetime(2026, 12, 3, 18, 30, tzinfo=timezone.utc)    # 00:00 in Kolkata


@pytest.fixture
def ws(tmp_path):
    return tmp_path, store.connect(tmp_path)


def warehouse(path, *, last_spend=10000.0, last_value=30000.0, last_orders=50, campaign_burn=0.0, last_day=None):
    """15 days of account data (spend 10k, value 30k, 50 orders a day), then a chosen latest day."""
    w = duckdb.connect(str(path))
    w.execute("CREATE TABLE meta_daily_insights(date DATE, level VARCHAR, entity_id VARCHAR, entity_name VARCHAR, "
              "spend DOUBLE, purchases DOUBLE, purchase_value DOUBLE)")
    w.execute("CREATE TABLE orders_enriched(order_id VARCHAR, order_date DATE, net_revenue DOUBLE)")
    end = last_day or date(2026, 12, 2)
    for i in range(14, 0, -1):
        d = end - timedelta(days=i)
        w.execute("INSERT INTO meta_daily_insights VALUES (?, 'account', 'act', 'acct', 10000, 20, 30000)", [d])
        for o in range(50):
            w.execute("INSERT INTO orders_enriched VALUES (?, ?, 600)", [f"{d}-{o}", d])
    w.execute("INSERT INTO meta_daily_insights VALUES (?, 'account', 'act', 'acct', ?, 20, ?)", [end, last_spend, last_value])
    for o in range(last_orders):
        w.execute("INSERT INTO orders_enriched VALUES (?, ?, 600)", [f"{end}-{o}", end])
    if campaign_burn:
        w.execute("INSERT INTO meta_daily_insights VALUES (?, 'campaign', '120000000001', 'Winter Gold', ?, 0, 0)",
                  [end, campaign_burn])
    return w


# ------------------------------------------------------------------ watchers
def test_a_normal_day_raises_nothing(tmp_path):
    w = warehouse(tmp_path / "w.duckdb")
    assert watchers.detect(tmp_path, today=date(2026, 12, 3), w=w) == []


def test_watchers_see_spend_jump_roas_drop_orders_drop_and_a_burning_campaign(tmp_path):
    w = warehouse(tmp_path / "w.duckdb", last_spend=20000, last_value=20000, last_orders=20, campaign_burn=3000)
    s = {x["type"]: x for x in watchers.detect(tmp_path, today=date(2026, 12, 3), w=w)}
    assert {"spend_jump", "roas_drop", "orders_drop", "spend_no_sales"} <= set(s)
    assert s["spend_jump"]["severity"] == "urgent" and s["spend_jump"]["money"] == 10000
    assert s["orders_drop"]["severity"] == "urgent" and s["orders_drop"]["money"] == 18000
    assert s["spend_no_sales"]["entity"] == "120000000001"


def test_stale_data_is_flagged_and_each_signal_wakes_once_a_day(ws, tmp_path):
    root, con = ws
    w = warehouse(tmp_path / "w.duckdb", last_day=date(2026, 11, 28))
    sigs = watchers.detect(root, today=date(2026, 12, 3), w=w)
    assert {s["type"] for s in sigs} == {"data_stale"} and sigs[0]["severity"] == "urgent"
    assert len(watchers.to_events(con, sigs)) == 2              # Meta and store
    assert watchers.to_events(con, sigs) == []                  # the next tick, same day: nothing new


def test_a_day_whose_purchases_have_not_landed_is_not_a_roas_crash(tmp_path):
    w = warehouse(tmp_path / "w.duckdb", campaign_burn=3000)
    w.execute("UPDATE meta_daily_insights SET purchases = NULL, purchase_value = NULL WHERE date = '2026-12-02'")
    s = watchers.detect(tmp_path, today=date(2026, 12, 3), w=w)
    assert [x["type"] for x in s] == ["conversions_pending"] and s[0]["severity"] == "notable"


def test_a_missing_warehouse_is_quiet(tmp_path):
    assert watchers.detect(tmp_path) == []


# ------------------------------------------------------------------ the gate
def test_gate_pings_only_when_value_beats_cost(ws):
    root, con = ws
    assert gate.decide(con, root, kind="k", money=5000, at=NOON_IST, k=GK)[0] == "now"      # 0.5 x 5000 > 0.5 x 500
    assert gate.decide(con, root, kind="k", money=200, at=NOON_IST, k=GK)[0] == "digest"
    assert gate.decide(con, root, kind="k", money=5000, at=NIGHT_IST, k=GK) == ("digest", "quiet hours (22:00-08:00)")
    assert gate.decide(con, root, kind="k", money=0, urgent=True, at=NIGHT_IST, k=GK)[0] == "now"


def test_gate_learns_from_feedback(ws):
    root, con = ws
    for _ in range(8):
        gate.record_feedback(con, "signal:roas_drop", useful=False)
    assert gate.usefulness(con, "signal:roas_drop") == pytest.approx(0.1)
    assert gate.decide(con, root, kind="signal:roas_drop", money=3000, at=NOON_IST, k=GK)[0] == "digest"  # 300 < 450
    assert gate.decide(con, root, kind="signal:other", money=3000, at=NOON_IST, k=GK)[0] == "now"


def test_daily_cap_then_digest_then_one_message(ws):
    root, con = ws
    routes = [gate.offer(con, root, f"k{i}", f"finding {i}", kind="k", money=9000, at=NOON_IST, k=GK)["route"]
              for i in range(4)]
    assert routes == ["now", "now", "digest", "digest"]
    assert con.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 2
    assert gate.send_digest(con, root, at=NOON_IST) == {"items": 2}
    text = con.execute("SELECT text FROM outbox ORDER BY id DESC").fetchone()[0]
    assert "finding 2" in text and "finding 3" in text
    assert gate.send_digest(con, root, at=NOON_IST) == {"items": 0}


def test_quiet_hours_wrap_midnight():
    t = lambda h, m=0: datetime(2026, 1, 1, h, m)
    assert gate.in_quiet_hours("22:00-08:00", t(23)) and gate.in_quiet_hours("22:00-08:00", t(7, 59))
    assert not gate.in_quiet_hours("22:00-08:00", t(8)) and not gate.in_quiet_hours("", t(23))
    assert gate.in_quiet_hours("13:00-14:00", t(13, 30)) and not gate.in_quiet_hours("13:00-14:00", t(15))


# ------------------------------------------------------------------ the observer
GOOD = {"observation": "Winter Gold spent Rs 3,000 with no sale; the ad set's frequency is 4.1.",
        "why_now": "It will spend the same today.", "severity": "act_now", "money_at_stake": 3000,
        "proposals": [{"action": "pause", "entity": "120000000001", "why": "no sale in 2 days at 2x CPA",
                       "expected": "save Rs 3,000/day", "how_to_check": "spend stops by 14:00"}],
        "follow_up": {"in_days": 3, "check": "did the account CPA recover after the pause?"},
        "task": {"slug": "Winter Gold burn", "goal": "stop the waste", "done": "found it", "next": "check CPA",
                 "status": "open"}}


def test_observer_reply_is_checked_and_a_plain_reply_is_kept():
    r = observer.parse("I looked.\n```json\n" + json.dumps(GOOD) + "\n```")
    assert r["severity"] == "act_now" and "parse_problems" not in r
    bad = observer.parse("Everything looks fine today, nothing to do.")
    assert bad["severity"] == "fyi" and bad["observation"].startswith("Everything") and bad["parse_problems"]
    four = {**GOOD, "proposals": GOOD["proposals"] * 4}
    assert "proposals" in " ".join(observer.problems(four))


def test_observer_result_builds_the_next_look(ws):
    root, con = ws
    r = observer.parse("```json\n" + json.dumps(GOOD) + "\n```")
    done = observer.apply(con, root, 7, r, [{"type": "spend_no_sales", "entity": "120000000001"}], reason="watchers",
                          today="2026-12-03")
    assert done["progress"].endswith("winter-gold-burn.md")
    assert done["follow_up"]["name"] == "followup:winter-gold-burn"
    assert done["delivery"]["route"] == "now"                                   # act_now is urgent
    assert (root / "outputs" / "alwayson" / "proposals.jsonl").read_text(encoding="utf-8").count("\n") == 1
    # the next look sees the open task in its prompt, as data
    p = observer.build_prompt(root, "the scheduled look", [], "")
    assert "winter-gold-burn" in p and "Next: check CPA" in p and '<data source="open tasks' in p
    (root / "memory" / "progress" / "_instructions_log.md").write_text("- sending turned on", encoding="utf-8")
    assert "sending turned on" not in observer.open_tasks(root)                  # logs are not tasks
    # a second look on the same task moves the one follow-up, it does not add another
    observer.apply(con, root, 8, r, [], reason="follow-up", today="2026-12-06")
    assert observer.pending_followups(con) == 1
    closed = {**GOOD, "task": {**GOOD["task"], "status": "closed"}, "follow_up": None}
    observer.apply(con, root, 9, observer.parse("```json\n" + json.dumps(closed) + "\n```"), [], reason="r",
                   today="2026-12-09")
    assert "winter-gold-burn" not in observer.open_tasks(root)


def test_follow_ups_are_capped(ws):
    root, con = ws
    for i in range(4):
        r = {**GOOD, "task": {**GOOD["task"], "slug": f"task {i}"}}
        d = observer.apply(con, root, i, observer.parse("```json\n" + json.dumps(r) + "\n```"), [], reason="r",
                           max_followups=3)
    assert observer.pending_followups(con) == 3 and "skipped" in d["follow_up"]


def test_signal_burst_starts_one_look_and_the_look_is_silent_to_the_outbox(ws, monkeypatch):
    root, con = ws
    monkeypatch.setattr(worker, "observer_on", lambda r: True)
    urgent = {"type": "orders_drop", "entity": "store", "day": "2026-12-02", "severity": "urgent", "money": 18000,
              "text": "The store took 20 orders"}
    small = {"type": "spend_no_sales", "entity": "1", "day": "2026-12-02", "severity": "notable", "money": 100,
             "text": "Campaign x spent Rs 100"}
    watchers.to_events(con, [urgent, small])
    r = worker.run_one(con, root, K, wait=False)
    assert r["status"] == "done" and r["events"] == 2
    look = con.execute("SELECT kind, payload FROM events WHERE kind='investigate'").fetchone()
    assert look and json.loads(look["payload"])["signals"][0]["type"] == "orders_drop"
    assert con.execute("SELECT COUNT(*) FROM digest").fetchone()[0] == 1                  # the small one waits
    calls = []
    monkeypatch.setattr(worker, "_claude", lambda root, prompt, k, con, **kw: calls.append(prompt)
                        or "```json\n" + json.dumps({**GOOD, "severity": "this_week", "money_at_stake": 100}) + "\n```")
    r = worker.run_one(con, root, K, wait=False)
    assert r["kind"] == "investigate" and r["status"] == "done" and not r["message"]
    assert "orders_drop" in calls[0] and "<data source=\"watchers" in calls[0]


# ------------------------------------------------------------------ waking up after sleep
def test_wake_after_hours_away_queues_one_catch_up_and_the_missed_daily_run(ws):
    root, con = ws
    timers.add(con, "job:daily", name="daily_run", repeat="daily", at_time="07:00")
    t0 = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)
    assert cli.heartbeat(con, root, at=t0) is None                                     # first tick ever
    assert cli.heartbeat(con, root, at=t0 + timedelta(minutes=15)) is None
    away = cli.heartbeat(con, root, at=t0 + timedelta(hours=14))
    assert away and away["gap"].startswith("13 h")
    kinds = [r["kind"] for r in con.execute("SELECT kind FROM events ORDER BY id")]
    assert kinds == ["job:catchup", "job:daily"]
    cli.heartbeat(con, root, at=t0 + timedelta(hours=14, minutes=1))                    # the next tick adds nothing
    assert con.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2


def test_install_script_runs_at_logon_and_on_battery(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "REPO", tmp_path)
    brand = tmp_path / "clients" / "demo"
    brand.mkdir(parents=True)
    vbs = brand / "run_tick_hidden.vbs"
    vbs.write_text("x", encoding="utf-8")
    ps1 = cli._install_ps1(brand, vbs, 15).read_text(encoding="utf-8")
    for need in ("-AtLogOn", "-RepetitionInterval (New-TimeSpan -Minutes 15)", "-AllowStartIfOnBatteries",
                 "-DontStopIfGoingOnBatteries", "-StartWhenAvailable", "-MultipleInstances IgnoreNew"):
        assert need in ps1
    assert "WakeToRun" not in ps1


def test_a_follow_up_brings_its_own_question_and_a_scheduled_look_does_not(ws, monkeypatch):
    root, con = ws
    monkeypatch.setattr(worker, "observer_on", lambda r: True)
    seen = []
    monkeypatch.setattr(worker, "_claude", lambda root, prompt, k, con, **kw: seen.append(prompt) or "nothing new")
    store.add_event(con, "timer", "t1", "investigate", {"note": "did CPA recover after the pause?"})
    worker.run_one(con, root, K, wait=False)
    store.add_event(con, "timer", "t2", "job:observe", {"note": "A look on its own after the morning data lands."})
    worker.run_one(con, root, K, wait=False)
    assert "did CPA recover" in seen[0] and "follow-up you set" in seen[0]
    assert "morning data lands" not in seen[1] and "scheduled look" in seen[1]
