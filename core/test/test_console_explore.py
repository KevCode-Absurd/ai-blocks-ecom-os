"""Console Data, Rules and Channels (core/console/explore.py), the Log's new streams, and the Slack / WhatsApp test
senders in core/act/notify.py. Small synthetic brands in tmp folders; no network (every post is a fake)."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

import pytest

from core.act import notify
from core.alwayson import outbox
from core.console import explore as ex
from core.console import signals as sg
from core.memory.episodic_ledger import append_event
from core.memory.warehouse import connect, init_schema

TODAY = date(2026, 11, 28)


def _brand(tmp_path, *, env: str = "", send: bool | None = None):
    root = tmp_path / "brand-x"
    root.mkdir()
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    for i in range(5):
        d = TODAY - timedelta(days=1 + i)
        con.execute("INSERT INTO meta_daily_insights (date, level, entity_id, spend, purchases, purchase_value) VALUES (?, 'account', 'act', 1000, 2, 4000)", [d])
    con.execute("INSERT INTO meta_activity_log (row_key, event_time, event_type, actor_name, application_name, object_name, change_type, old_value, new_value) "
                "VALUES ('a1', ?, 'Campaign budget updated', 'Asha Rao', 'Ads Manager', 'Spring sale', 'budget', '1000', '1200'), "
                "('a2', ?, 'Ad delivered', 'Meta', NULL, 'Video ad', 'run_status', 'Pending', 'Active')",
                [datetime(2026, 11, 20, 10, 0), datetime(2026, 11, 21, 9, 0)])
    con.execute("CREATE TABLE main.notes_odd (\"we\"\"ird\" VARCHAR, n INTEGER)")
    con.execute("INSERT INTO main.notes_odd VALUES ('it''s here', 1), ('other', 2), (NULL, 3)")
    con.execute("CREATE SCHEMA IF NOT EXISTS safe")
    con.execute("CREATE VIEW safe.spend_by_day AS SELECT date, sum(spend) spend FROM main.meta_daily_insights GROUP BY date")
    append_event(con, ticket_id="T-1", event_type="proposed", actor="agent", skill="decision-planner",
                 payload={"action": "scale", "entity_name": "Spring sale", "gp_at_stake_per_month": 1000})
    append_event(con, ticket_id="T-1", event_type="blocked", actor="validator",
                 payload={"checks": [{"rule": "R4 max scale step", "status": "BLOCK", "reason": "+40% exceeds 20%"},
                                     {"rule": "R10-13 Meta API payload", "status": "PASS", "reason": "ok"},
                                     {"rule": "R5 kill floor", "status": "SKIP", "reason": "not a pause"}]})
    con.close()
    (root / "brand_brain.json").write_text(json.dumps({"guardrails": {"max_daily_spend": 50000, "max_scale_pct_48h": 15,
                                                                      "kill_floor_cpa_multiple": 2.0},
                                                       "economics": {"target_roas": 4.0}}), encoding="utf-8")
    (root / "approvals.yaml").write_text("channel: slack\nbrand_name: Brand X\nemail_to: owner@example.com\n", encoding="utf-8")
    (root / ".env").write_text(env, encoding="utf-8")
    if send is not None:
        (root / "tuning.yaml").write_text(f"alwayson:\n  send: {'true' if send else 'false'}\n", encoding="utf-8")
    return root


# ------------------------------------------------------------------ Data: the whitelist and read-only

def test_catalog_lists_every_table_with_rows_and_freshness(tmp_path):
    root = _brand(tmp_path)
    c = ex.catalog(root, today=TODAY)
    t = {x["id"]: x for x in c["tables"]}
    assert t["main.meta_daily_insights"]["rows"] == 5 and t["main.meta_daily_insights"]["newest"] == "2026-11-27"
    assert t["main.meta_daily_insights"]["stale"] is False and t["main.meta_daily_insights"]["label"] == "to 27 Nov"
    assert t["main.meta_activity_log"]["stale"] is True                    # 21 Nov is older than 2 days
    assert t["safe.spend_by_day"]["type"] == "view" and t["safe.spend_by_day"]["rows"] == 5
    assert [s["schema"] for s in c["schemas"]][:2] == ["main", "safe"]
    pipe = {p["id"]: p for p in c["pipeline"]}
    assert pipe["meta_insights"]["newest"] == "2026-11-27" and pipe["meta_activity"]["stale"] is True
    assert "gold" not in pipe                                               # a brand without a cost index file


def test_table_reads_only_whitelisted_names_and_columns(tmp_path):
    root = _brand(tmp_path)
    r = ex.table(root, "main.meta_daily_insights", sort="date", desc="1", limit=3)
    assert r["total"] == 5 and r["shown"] == 3 and r["rows"][0][r["columns"].index(next(c for c in r["columns"] if c["name"] == "date"))] == "2026-11-27"
    for bad in ("meta_daily_insights", "main.meta_daily_insights; DROP TABLE main.decision_ledger", "main.nope",
                'main"."meta_daily_insights', "information_schema.tables"):
        with pytest.raises(KeyError):
            ex.table(root, bad)
    with pytest.raises(KeyError):
        ex.table(root, "main.meta_daily_insights", sort="spend; DROP TABLE x")
    with pytest.raises(KeyError):
        ex.table(root, "main.meta_daily_insights", col="1=1 OR spend", q="x")
    odd = ex.table(root, "main.notes_odd", col='we"ird', q="it's")            # quotes in names and values are safe
    assert odd["total"] == 1 and odd["rows"][0][0] == "it's here"
    assert ex.table(root, "main.notes_odd", q="'; DROP TABLE main.notes_odd; --")["total"] == 0
    assert ex.table(root, "main.notes_odd")["total"] == 3                    # still there
    assert ex.table(root, "main.notes_odd", limit=10_000)["limit"] == ex.SHOW_ROWS


def test_connections_are_read_only_and_closed_after_each_call(tmp_path):
    root = _brand(tmp_path)
    con = ex._connect(root)
    try:
        with pytest.raises(Exception):
            con.execute("CREATE TABLE main.z (a INTEGER)")
    finally:
        con.close()
    ex.catalog(root, today=TODAY)
    ex.table(root, "main.notes_odd")
    ex.table_csv(root, "main.notes_odd")
    ex.rules(root)
    w = connect(root / "warehouse.duckdb")        # a writer can open the file: no read-only connection was left open
    w.execute("INSERT INTO main.notes_odd VALUES ('new', 4)")
    w.close()
    assert ex.table(root, "main.notes_odd")["total"] == 4


def test_csv_download_has_the_header_and_the_filtered_rows(tmp_path):
    root = _brand(tmp_path)
    body, ctype, name = ex.table_csv(root, "main.notes_odd", q="other")
    text = body.decode("utf-8-sig").splitlines()
    assert ctype == "text/csv" and name == "main.notes_odd.csv"
    assert text[0] == '"we""ird",n' and text[1:] == ["other,2"]
    with pytest.raises(KeyError):
        ex.table_csv(root, "main.notes_odd UNION SELECT * FROM main.decision_ledger")


def test_no_warehouse_says_run_the_first_sync(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    with pytest.raises(FileNotFoundError):
        ex.catalog(root)


# ------------------------------------------------------------------ Rules

def test_rules_show_the_brands_numbers_and_when_each_fired(tmp_path):
    root = _brand(tmp_path)
    r = ex.rules(root)
    by = {x["id"]: x for x in r["rules"]}
    assert {"R3", "R4", "R5", "R24", "R34"} <= set(by)
    assert by["R4"]["hard"] and by["R4"]["numbers"][0]["value"] == "15% in 48 hours"
    assert by["R3"]["numbers"][0]["value"] == "₹50,000 a day"
    assert by["R5"]["numbers"][0]["value"].startswith("2.0x")
    assert by["R4"]["fired"]["last_block"] and by["R4"]["fired"]["how"] == "stopped a change"
    assert all(by[f"R{n}"]["fired"]["times"] == 1 for n in (10, 11, 12, 13))   # "R10-13" fires each of them
    assert by["R5"]["fired"] is None                                           # a SKIP is not a firing
    assert by["R24"]["fired"]["how"] == "proposed a scale"
    assert by["R34"]["state"] == "Sending off" and all(x["rule"] for x in r["rules"])
    assert "account" in r["learned"] and "memory" in r["learned"]


# ------------------------------------------------------------------ Channels: set / not set only, tests only while sending is on

def test_channels_report_keys_as_set_or_not_and_never_their_values(tmp_path):
    secret = "https://hooks.slack.com/services/T000/B000/s3cr3t"
    root = _brand(tmp_path, env=f"SLACK_WEBHOOK_URL={secret}\nWHATSAPP_TOKEN=tok-123\n")
    d = ex.channels(root)
    assert secret not in json.dumps(d) and "tok-123" not in json.dumps(d)
    ch = {c["id"]: c for c in d["channels"]}
    assert ch["slack"]["connected"] and ch["slack"]["in_use"] and not ch["whatsapp"]["connected"]
    assert ch["whatsapp"]["why_not"].startswith("Not connected") and "WHATSAPP_PHONE_NUMBER_ID" in ch["whatsapp"]["why_not"]
    assert d["send"] is False and ch["slack"]["can_test"] is False and "Sending is off" in ch["slack"]["why_not"]
    assert ch["slack"]["env_lines"] == "SLACK_WEBHOOK_URL="


def test_send_test_refuses_while_sending_is_off(tmp_path):
    root = _brand(tmp_path, env="SLACK_WEBHOOK_URL=https://hooks.example/x\n", send=False)
    calls = []
    r = ex.channel_test(root, "slack", post=lambda *a: calls.append(a))
    assert r["sent"] is False and "Sending is off" in r["why"] and calls == []
    r = notify.send_test(root, "slack", {"SLACK_WEBHOOK_URL": "https://hooks.example/x"}, send=False, post=lambda *a: calls.append(a))
    assert r["sent"] is False and calls == []
    with pytest.raises(ValueError):
        ex.channel_test(root, "sms")


def test_send_test_posts_once_through_the_slack_webhook_when_sending_is_on(tmp_path):
    root = _brand(tmp_path, env="SLACK_WEBHOOK_URL=https://hooks.example/x\n", send=True)
    calls = []
    r = ex.channel_test(root, "slack", post=lambda url, body, headers: calls.append((url, body, headers)) or {"text": "ok"})
    assert r["sent"] is True and len(calls) == 1
    url, body, headers = calls[0]
    assert url == "https://hooks.example/x" and "Brand X" in body["text"] and headers == {}


def test_whatsapp_test_uses_the_cloud_api_to_the_owner_only(tmp_path):
    env = {"WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "555", "WHATSAPP_OWNER_NUMBER": "919800000000"}
    root = _brand(tmp_path, env="".join(f"{k}={v}\n" for k, v in env.items()), send=True)
    calls = []
    r = ex.channel_test(root, "whatsapp", post=lambda url, body, headers: calls.append((url, body, headers)) or {"messages": [{"id": "x"}]})
    assert r["sent"] is True
    url, body, headers = calls[0]
    assert url.endswith("/555/messages") and body["to"] == "919800000000" and body["type"] == "text"
    assert headers["Authorization"] == "Bearer t"
    bad = ex.channel_test(root, "whatsapp", post=lambda *a: {"ok": False, "error": "invalid token"})
    assert bad["sent"] is False and "invalid token" in bad["why"]


def test_email_test_uses_smtp_and_needs_an_owner_address(tmp_path):
    root = _brand(tmp_path, env="AGENT_EMAIL=agent@example.com\nAGENT_EMAIL_APP_PASSWORD=pw\n", send=True)
    sent = []
    r = ex.channel_test(root, "email", smtp=lambda env, cfg, msg: sent.append((cfg["email_to"], msg)) or {"ok": True})
    assert r["sent"] is True and sent[0][0] == "owner@example.com" and "Test" in sent[0][1]["subject"]


def test_outbox_uses_the_slack_webhook_when_there_is_no_bot_token():
    ch, url, body, headers = outbox._owner_message({"channel": "slack"}, {"SLACK_WEBHOOK_URL": "https://hooks.example/x"}, "hi")
    assert (ch, url, body, headers) == ("slack", "https://hooks.example/x", {"text": "hi"}, {})
    ch, url, _, headers = outbox._owner_message({"channel": "slack"}, {"SLACK_BOT_TOKEN": "b", "SLACK_WEBHOOK_URL": "w"}, "hi")
    assert url.endswith("chat.postMessage") and headers["Authorization"] == "Bearer b"


# ------------------------------------------------------------------ the Log: ticks and Meta's activity log

def test_log_adds_always_on_ticks_and_the_activity_log_on_ask(tmp_path):
    root = _brand(tmp_path)
    db = sqlite3.connect(root / "alwayson.db")
    db.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, session TEXT, first_event INTEGER, kind TEXT, status TEXT, "
               "started_at TEXT, ended_at TEXT, ai INTEGER, summary TEXT)")
    db.execute("INSERT INTO runs VALUES (1, 'owner', 1, 'job:daily', 'done', '2026-11-27T01:00:00+00:00', '2026-11-27T01:02:00+00:00', 0, '3 actions')")
    db.execute("INSERT INTO runs VALUES (2, 'owner', 2, 'question', 'failed', '2026-11-27T02:00:00+00:00', NULL, 1, 'plan limit')")
    db.commit()
    db.close()
    plain = sg.log(root)
    kinds = {x["kind"] for x in plain["items"]}
    assert "tick" in kinds and "meta_change" not in kinds                  # the tape and Today stay the agent's moves
    ticks = [x for x in plain["items"] if x["kind"] == "tick"]
    assert {t["title"].split(":")[0] for t in ticks} == {"Daily run", "Your question"}
    assert next(t for t in ticks if t["run_id"] == 2)["status"] == "FAIL"
    full = sg.log(root, activity_days="30")
    ch = [x for x in full["items"] if x["kind"] == "meta_change"]
    assert {(x["who"], x["actor"]) for x in ch} == {("brand", "Asha Rao"), ("meta", "Meta")}
    asha = next(x for x in ch if x["who"] == "brand")
    assert "Spring sale" in asha["title"] and "1000 → 1200" in asha["detail"] and "Ads Manager" in asha["detail"]
    assert full["counts"]["meta_change"] == 2
    ats = [x["at"] for x in full["items"]]
    assert ats == sorted(ats, reverse=True)
