"""Phase 7: autonomy dial, approval channels, write actions with read-back and undo, launch defaults, bid ladder,
structure checks, early read and reconciliation. No network: Meta, Slack and WhatsApp are fakes."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
import pytest

from core.act import approvals, autonomy, bid_ladder, deploy, early_read, launch_defaults, notify, reconcile, structure
from core.memory.warehouse import connect, init_schema

BRAIN = {"guardrails": {"max_daily_spend": 100000, "max_scale_pct_48h": 20, "kill_floor_cpa_multiple": 1.5},
         "identity": {"store_domain": "brand.example"}}
TODAY = "2026-11-25"


@pytest.fixture()
def ws(tmp_path):
    con = connect(tmp_path / "warehouse.duckdb")
    init_schema(con)
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE raw.meta_campaigns (campaign_id VARCHAR, campaign_name VARCHAR, objective VARCHAR, "
                "status VARCHAR, effective_status VARCHAR, daily_budget VARCHAR, bid_strategy VARCHAR)")
    con.execute("CREATE TABLE raw.meta_adsets (adset_id VARCHAR, campaign_id VARCHAR, effective_status VARCHAR, "
                "bid_amount VARCHAR)")
    con.execute("CREATE TABLE raw.meta_ads (ad_id VARCHAR, ad_name VARCHAR, effective_status VARCHAR)")
    con.execute("CREATE OR REPLACE TABLE main.meta_creatives (ad_id VARCHAR, format VARCHAR, image_url VARCHAR, video_ids VARCHAR, "
                "primary_text VARCHAR)")
    con.execute("CREATE TABLE raw.meta_campaign_monthly_by_placement (month VARCHAR, publisher_platform VARCHAR, "
                "platform_position VARCHAR, spend VARCHAR, purchase_value VARCHAR, purchases VARCHAR)")
    yield tmp_path, con
    con.close()


def pause_ticket(rule="baseline_pause_rules", tid="T-1"):
    return {"ticket_id": tid, "level": "campaign", "entity_id": "111", "entity_name": "Losing campaign", "action": "pause",
            "rule": rule, "override_allowed": True, "proposed_daily_budget": 0,
            "evidence": {"margin_mode": "POAS_EXACT", "provenance": {"meta": "real"}, "spend": 50000, "purchases": 2,
                         "target_cpa": 9000, "roas_window": 0.9, "breakeven_roas": 5.8, "window_days": 7},
            "why": "7-day ROAS 0.90 under break-even 5.80.", "gp_at_stake_per_month": 120000}


# ------------------------------------------------------------------ autonomy

def test_new_brand_is_view_only_and_asks(ws):
    _, con = ws
    st = autonomy.current(con)
    assert st["control_mode"] == "view_only"
    assert {v["mode"] for v in st["actions"].values()} == {"ask"}
    assert autonomy.route(con, pause_ticket(), TODAY).decision == "view_only"


def test_dial_limits_and_routes(ws):
    _, con = ws
    with pytest.raises(ValueError):
        autonomy.set_mode(con, "launch", "auto", by="owner")
    with pytest.raises(ValueError):
        autonomy.set_mode(con, "budget", "auto", by="owner", limits={"max_step_pct": 50})
    autonomy.set_control_mode(con, "approve", by="owner")
    assert autonomy.route(con, pause_ticket(), TODAY).decision == "ask_owner"
    autonomy.set_mode(con, "pause", "auto", by="owner", why="baseline pauses are fine", limits={"max_per_day": 1})
    assert autonomy.route(con, pause_ticket(), TODAY).decision == "write_now"
    assert autonomy.route(con, pause_ticket(rule="early_read"), TODAY).decision == "ask_owner"
    # a file edit cannot widen it: only ledger events count
    con.execute("INSERT INTO decision_ledger SELECT * FROM decision_ledger WHERE false")
    autonomy.set_mode(con, "pause", "never", by="owner")
    assert autonomy.route(con, pause_ticket(), TODAY).decision == "blocked"


def test_drafts_paused_mode_only_creates_paused_copies(ws):
    _, con = ws
    autonomy.set_control_mode(con, "drafts_paused", by="owner")
    assert autonomy.route(con, {**pause_ticket(), "action": "launch_test"}, TODAY).decision == "draft_only"
    assert autonomy.route(con, pause_ticket(), TODAY).decision == "view_only"


# ------------------------------------------------------------------ approval channels

def _slack_req(secret, ticket_id, action_id, user, ts=None):
    payload = {"user": {"id": user}, "actions": [{"action_id": action_id, "value": ticket_id}]}
    body = ("payload=" + quote(json.dumps(payload))).encode()
    ts = str(int(ts or time.time()))
    sig = "v0=" + hmac.new(secret.encode(), b"v0:" + ts.encode() + b":" + body, hashlib.sha256).hexdigest()
    return body, {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig}


def test_slack_approval_is_signed_listed_and_once(ws):
    _, con = ws
    body, h = _slack_req("sec", "T-1", "aib_approve", "U1")
    assert approvals.handle_slack(con, body, {**h, "X-Slack-Signature": "v0=00"}, "sec", ["U1"], {})["status"] == 401
    old_body, old_h = _slack_req("sec", "T-1", "aib_approve", "U1", ts=time.time() - 3600)
    assert approvals.handle_slack(con, old_body, old_h, "sec", ["U1"], {})["status"] == 401
    b2, h2 = _slack_req("sec", "T-1", "aib_approve", "U9")
    assert approvals.handle_slack(con, b2, h2, "sec", ["U1"], {})["status"] == 403
    assert approvals.handle_slack(con, body, h, "sec", ["U1"], {})["ok"]
    b3, h3 = _slack_req("sec", "T-1", "aib_reject", "U1")
    assert approvals.handle_slack(con, b3, h3, "sec", ["U1"], {})["status"] == 409
    actor = con.execute("SELECT actor FROM decision_ledger WHERE event_type='approved'").fetchone()[0]
    assert actor == "slack:U1"
    bw, hw = _slack_req("sec", "T-1", "aib_why", "U9")
    assert "Losing campaign" in approvals.handle_slack(con, bw, hw, "sec", [], {"T-1": pause_ticket()})["message"]


def test_whatsapp_reply_needs_app_signature_and_listed_number(ws):
    _, con = ws
    msg = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "919800000000", "interactive": {"button_reply": {"id": "reject:T-2"}}}]}}]}]}
    body = json.dumps(msg).encode()
    sig = "sha256=" + hmac.new(b"app", body, hashlib.sha256).hexdigest()
    assert approvals.handle_whatsapp(con, body, {"X-Hub-Signature-256": "sha256=00"}, "app", [], {})["status"] == 401
    assert approvals.handle_whatsapp(con, body, {"X-Hub-Signature-256": sig}, "app", [], {})["status"] == 403
    r = approvals.handle_whatsapp(con, body, {"X-Hub-Signature-256": sig}, "app", [approvals.hashed("+91 98000 00000")], {})
    assert r["ok"]
    assert con.execute("SELECT event_type FROM decision_ledger WHERE ticket_id='T-2'").fetchone()[0] == "rejected"
    assert "9800000000" not in str(con.execute("SELECT actor FROM decision_ledger").fetchall())


def test_signed_links_for_teams_and_email(ws):
    _, con = ws
    tok = notify.sign_link("s", "T-3", "approved", now=1000)
    assert notify.read_link("s", tok, now=1001) == ("T-3", "approved")
    assert notify.read_link("x", tok, now=1001) is None
    assert notify.read_link("s", tok, now=1000 + notify.LINK_TTL_S + 1) is None
    assert notify.read_link("s", tok[:-2] + "AA", now=1001) is None
    assert approvals.handle_link(con, tok, "s", "owner@brand.com", "teams", now=1001)["ok"]
    assert approvals.handle_link(con, tok, "s", "owner@brand.com", "teams", now=1001)["status"] == 409


def test_cards_fit_every_channel(ws):
    root, _ = ws
    c = notify.card(pause_ticket(), "set to ask every time")
    assert "Pause" in c["title"] and "120,000" in c["money"]
    s = notify.slack(c, "C1")
    assert [e["action_id"] for e in s["blocks"][1]["elements"]] == ["aib_approve", "aib_reject", "aib_why"]
    w = notify.whatsapp(c, "91")
    assert len(w["interactive"]["body"]["text"]) <= 1024
    assert all(len(b["reply"]["title"]) <= 20 for b in w["interactive"]["action"]["buttons"])
    t = notify.teams(c, "https://a.example", "s")
    assert t["attachments"][0]["content"]["actions"][0]["url"].startswith("https://a.example/approve?t=")
    r = notify.send(root, pause_ticket(), "ask", {}, dry_run=True)
    assert r == {"channel": "email", "sent": False, "outbox": True}
    assert (root / "outputs/act/outbox/T-1.email.json").exists()


# ------------------------------------------------------------------ write actions

def test_build_payloads():
    p = deploy.build(pause_ticket(), {"status": "ACTIVE"}, "act_42")
    assert json.loads(p.mcp[0]["args"]["fields"]) == {"status": "PAUSED"} and p.mcp[0]["args"]["ad_account_id"] == "42"
    b = deploy.build({"ticket_id": "T", "level": "campaign", "entity_id": "1", "action": "scale",
                      "current_daily_budget": 10000, "proposed_daily_budget": 12000}, {"daily_budget": 10000}, "42")
    assert json.loads(b.mcp[0]["args"]["fields"]) == {"daily_budget": 1200000}       # paise
    bid = deploy.build({"ticket_id": "T", "level": "campaign", "entity_id": "1", "action": "bid_strategy",
                        "proposed_bid_strategy": "COST_CAP", "proposed_bid_amount": 900, "adset_ids": ["a1", "a2"]},
                       {"bid_strategy": "Highest volume"}, "42")
    assert bid.before["bid_strategy"] == "LOWEST_COST_WITHOUT_CAP"
    assert [c["args"]["entity_id"] for c in bid.mcp] == ["1", "a1", "a2"]
    assert json.loads(bid.mcp[1]["args"]["fields"]) == {"bid_amount": 90000}
    d = deploy.build({"ticket_id": "T", "level": "campaign", "entity_id": "1", "action": "launch_test"}, {}, "42")
    assert d.api[0]["data"]["status_option"] == "PAUSED"
    pl = deploy.build({"ticket_id": "T", "level": "adset", "entity_id": "9", "action": "exclude_placements",
                       "placements": ["facebook:facebook_reels"]},
                      {"targeting": {"geo_locations": {"countries": ["IN"]}, "publisher_platforms": ["facebook", "instagram"],
                                     "facebook_positions": ["feed", "facebook_reels"]}}, "42")
    assert pl.after["targeting"]["facebook_positions"] == ["feed"]
    assert pl.after["targeting"]["geo_locations"] == {"countries": ["IN"]}             # rest of the spec kept


class FakeMeta:
    def __init__(self, status_after="PAUSED"):
        self.calls, self.status_after = [], status_after

    def __call__(self, method, url, data):
        self.calls.append((method, url, {k: v for k, v in data.items() if k != "access_token"}))
        return {"success": True} if method == "POST" else {"id": "111", "status": self.status_after}


def test_gates_dry_run_write_readback_and_undo(ws):
    root, con = ws
    t = pause_ticket()
    prep = deploy.prepare(con, root, t, {"status": "ACTIVE"}, "42", brain=BRAIN, today=TODAY, signal_status="PASS")
    assert prep["status"] == "view_only"
    autonomy.set_control_mode(con, "approve", by="owner")
    prep = deploy.prepare(con, root, t, {"status": "ACTIVE"}, "42", brain=BRAIN, today=TODAY, signal_status="PASS")
    assert prep["status"] == "waiting_for_owner", prep
    assert deploy.execute(con, root, prep, dry_run=False)["done"] is False
    approvals.record(con, "T-1", "approved", "slack:U1", "slack")
    prep = deploy.prepare(con, root, t, {"status": "ACTIVE"}, "42", brain=BRAIN, today=TODAY, signal_status="PASS")
    assert prep["status"] == "ready"
    r = deploy.execute(con, root, prep, dry_run=True)
    assert r["dry_run"] and (root / "outputs/act/dry_run/T-1.json").exists()
    meta = FakeMeta()
    r = deploy.execute(con, root, prep, dry_run=False, executor=deploy.ApiExecutor("tok", http=meta))
    assert r == {"done": True, "verified": True, "mismatches": []}
    assert meta.calls[0][:2] == ("POST", "https://graph.facebook.com/v25.0/111") and meta.calls[0][2] == {"status": "PAUSED"}
    events = con.execute("SELECT event_type, json_extract_string(payload, '$.kind') FROM decision_ledger "
                         "WHERE ticket_id='T-1' ORDER BY seq").fetchall()
    assert events[-2:] == [("executed", None), ("outcome", "verified")]
    rec = deploy.executed_record(con, "T-1")
    assert rec["before"] == {"status": "ACTIVE"}
    assert deploy.undo_ticket(rec)["action"] == "restart"
    again = deploy.execute(con, root, prep, dry_run=False, executor=deploy.ApiExecutor("tok", http=FakeMeta("ACTIVE")))
    assert again["already"] is True and again["done"] is False        # exactly once: no second write
    approvals.record(con, "T-2", "approved", "slack:U1", "slack")
    prep2 = deploy.prepare(con, root, pause_ticket(tid="T-2"), {"status": "ACTIVE"}, "42", brain=BRAIN, today=TODAY,
                           signal_status="PASS")
    bad = deploy.execute(con, root, prep2, dry_run=False, executor=deploy.ApiExecutor("tok", http=FakeMeta("ACTIVE")))
    assert bad["verified"] is False and "status" in bad["mismatches"][0]


def test_standing_approval_writes_auto_approved_and_connector_queue(ws):
    root, con = ws
    autonomy.set_control_mode(con, "approve", by="owner")
    autonomy.set_mode(con, "pause", "auto", by="owner")
    prep = deploy.prepare(con, root, pause_ticket(), {"status": "ACTIVE"}, "42", brain=BRAIN, today=TODAY, signal_status="PASS")
    assert prep["status"] == "ready"
    assert "auto_approved" in deploy.approvals(con, "T-1")
    q = deploy.execute(con, root, prep, dry_run=False)
    assert q["queued"]
    item = json.loads((root / "outputs/act/mcp_queue.json").read_text())[0]
    assert item["calls"][0]["tool"] == "ads_update_entity"
    r = deploy.record_receipt(con, root, "T-1", {"is_draft": False}, {"status": "PAUSED", "_minor_units": False})
    assert r["verified"]
    assert json.loads((root / "outputs/act/mcp_queue.json").read_text()) == []


def test_validator_block_stops_before_route(ws):
    root, con = ws
    autonomy.set_control_mode(con, "approve", by="owner")
    t = {**pause_ticket(), "evidence": {**pause_ticket()["evidence"], "spend": 1000}}   # under the kill floor
    prep = deploy.prepare(con, root, t, {"status": "ACTIVE"}, "42", brain=BRAIN, today=TODAY, signal_status="PASS")
    assert prep["status"] == "blocked" and "1.5x" in prep["why"]


# ------------------------------------------------------------------ launch defaults

def test_launch_defaults_and_drift():
    pre = launch_defaults.load()
    f = launch_defaults.adset_fields(pre, {"geo_locations": {"countries": ["IN"]}})
    assert f["targeting"]["geo_locations"] == {"countries": ["IN"]}
    assert "audience_network" not in f["targeting"]["publisher_platforms"]
    assert f["advantage_audience_off_reason"] == "ADVERTISER_REQUESTED_OFF"
    ad = launch_defaults.ad_fields(pre)
    assert "ad_id={{ad.id}}" in ad["url_tags"] and ad["advantage_plus_creative_defaults"] == "OFF"
    d = launch_defaults.drift(pre, {"placements_mode": "advantage_plus_placements", "advantage_audience": "1.0",
                                    "facebook_positions": "feed,search"}, ["enhance_cta"], "utm_source=meta")
    kinds = {x["setting"] for x in d}
    assert kinds == {"placements", "advantage_audience", "creative_enhancement", "utms"}
    assert launch_defaults.drift(pre, {"placements_mode": "manual", "publisher_platforms": "facebook,instagram",
                                       "facebook_positions": "feed", "advantage_audience": 0}, [],
                                 ad["url_tags"]) == []


def test_placement_review(ws):
    _, con = ws
    rows = [("2026-10", "facebook", "feed", 500000, 3000000, 100), ("2026-10", "facebook", "facebook_reels", 200000, 200000, 8),
            ("2026-10", "whatsapp", "status", 30000, 10000, 1), ("2026-10", "facebook", "search", 500, 0, 0)]
    con.executemany("INSERT INTO raw.meta_campaign_monthly_by_placement VALUES (?,?,?,?,?,?)", rows)
    r = {x["placement"]: x for x in launch_defaults.placement_review(con, launch_defaults.load(), 5.0)}
    assert set(r) == {"facebook:facebook_reels", "whatsapp:status"}
    assert r["facebook:facebook_reels"]["proposal"] == "test" and r["whatsapp:status"]["proposal"] == "exclude"
    assert r["whatsapp:status"]["already_excluded"]


# ------------------------------------------------------------------ reconciliation

def test_reconcile_windows_gap_and_repull(ws):
    root, con = ws
    w = reconcile.windows(date(2026, 11, 25))
    assert w["week_2026-11-16"] == (date(2026, 11, 16), date(2026, 11, 22))
    assert w["month_2026-10"] == (date(2026, 10, 1), date(2026, 10, 31))
    con.execute("CREATE OR REPLACE TABLE main.meta_daily_insights AS SELECT d::DATE AS date, 'account' AS level, "
                "1000.0 AS spend, 2.0 AS purchases, 8000.0 AS purchase_value FROM range(DATE '2026-10-01', DATE '2026-11-23', "
                "INTERVAL 1 DAY) t(d)")
    good = {"spend": 7000, "purchases": 14, "purchase_value": 56000}
    month = {"spend": 31000 * 1.02, "purchases": 62, "purchase_value": 248000}
    r = reconcile.run(root, con, {"week_2026-11-16": good, "month_2026-10": month}, date(2026, 11, 25))
    assert r["status"] == "gap" and r["repull"] == [{"since": "2026-10-01", "until": "2026-10-31", "why": "reconcile month_2026-10"}]
    st = json.loads((root / "meta/.sync_state.json").read_text())
    assert st["repull_windows"][0]["since"] == "2026-10-01"
    r = reconcile.run(root, con, {"month_2026-10": {**month, "spend": 31000}}, date(2026, 11, 25))
    assert r["status"] == "green"
    assert json.loads((root / "meta/.sync_state.json").read_text())["repull_windows"] == []
    items = reconcile.plan_items("act_42", date(2026, 11, 25), done={"week_2026-11-16"})
    assert [i["item"] for i in items] == ["reconcile_month_2026-10"] and items[0]["args"]["level"] == "ad_account"


# ------------------------------------------------------------------ bid ladder

def _daily(con, cid, days, spend, purchases, value, end="2026-11-24"):
    e = pd.Timestamp(end)
    rows = pd.DataFrame({"date": [e - pd.Timedelta(days=i) for i in range(days)], "level": "campaign", "entity_id": cid,
                         "spend": spend, "purchases": purchases, "purchase_value": value, "is_promo_day": False})
    con.register("tmp_rows", rows)
    con.execute("INSERT INTO main.meta_daily_insights SELECT date::DATE, level, entity_id, spend, purchases, purchase_value, "
                "is_promo_day FROM tmp_rows")
    con.unregister("tmp_rows")


def test_bid_ladder_rungs(ws):
    _, con = ws
    con.execute("CREATE OR REPLACE TABLE main.meta_daily_insights (date DATE, level VARCHAR, entity_id VARCHAR, spend DOUBLE, "
                "purchases DOUBLE, purchase_value DOUBLE, is_promo_day BOOLEAN)")
    con.executemany("INSERT INTO raw.meta_campaigns VALUES (?,?,?,?,?,?,?)", [
        ("c1", "Proven", "OUTCOME_SALES", "ACTIVE", "ACTIVE", "10000", "Highest volume"),
        ("c2", "Capped good", "OUTCOME_SALES", "ACTIVE", "ACTIVE", "10000", "COST_CAP"),
        ("c3", "Capped bad", "OUTCOME_SALES", "ACTIVE", "ACTIVE", "10000", "COST_CAP")])
    con.executemany("INSERT INTO raw.meta_adsets VALUES (?,?,?,?)", [("a2", "c2", "ACTIVE", "1500"), ("a3", "c3", "ACTIVE", "1500")])
    _daily(con, "c1", 28, 10000, 2, 70000)     # 56 purchases, ROAS 7
    _daily(con, "c2", 28, 9800, 2, 70000)      # delivering 98%, ROAS 7.1
    _daily(con, "c3", 28, 9800, 1, 20000)      # ROAS 2
    t = {x["entity_id"]: x for x in bid_ladder.tickets(con, 5.0, date(2026, 11, 25), "POAS_EXACT")}
    assert t["c1"]["proposed_bid_strategy"] == "COST_CAP" and t["c1"]["proposed_bid_amount"] == 7000
    assert t["c1"]["switches_strategy"]
    assert t["c2"]["cap_step_pct"] == 10 and t["c2"]["proposed_bid_amount"] == 1650
    assert t["c3"]["cap_step_pct"] == -10 and t["c3"]["proposed_bid_amount"] == 1350
    assert autonomy.action_type(t["c2"]) == "bid_strategy"


# ------------------------------------------------------------------ structure

def test_structure_checks(ws):
    root, con = ws
    con.execute("CREATE OR REPLACE TABLE main.meta_daily_insights (date DATE, level VARCHAR, entity_id VARCHAR, spend DOUBLE, "
                "purchases DOUBLE, purchase_value DOUBLE, is_promo_day BOOLEAN)")
    for i in range(5):
        con.execute("INSERT INTO raw.meta_campaigns VALUES (?,?,?,?,?,?,?)",
                    [f"c{i}", f"Camp {i}", "OUTCOME_SALES", "ACTIVE", "ACTIVE", "5000", "Highest volume"])
        con.execute("INSERT INTO raw.meta_adsets VALUES (?,?,?,?)", [f"a{i}", f"c{i}", "ACTIVE", None])
        _daily(con, f"c{i}", 7, 3000, 1, 9000)
    c = structure.consolidation(con, date(2026, 11, 25))
    assert c["learning_limited"] == 5 and c["findings"][0]["check"] == "consolidate"
    con.executemany("INSERT INTO raw.meta_ads VALUES (?,?,?)", [("1", "A", "ACTIVE"), ("2", "B", "ACTIVE"), ("3", "C", "ACTIVE")])
    con.executemany("INSERT INTO main.meta_creatives VALUES (?,?,?,?,?)",
                    [("1", "single_image", "img1", None, "x"), ("2", "single_image", "img1", None, "y"), ("3", "video", None, "v", "z")])
    (root / "outputs/creative-intel").mkdir(parents=True)
    pd.DataFrame({"ad_id": ["1", "2", "3", "9"], "spend": [1, 1, 1, 100], "purchase_value": [1, 1, 1, 500],
                  "gift": [False, False, False, True], "festive": [True, True, False, False],
                  "retargeting": [True, True, True, True]}).to_csv(root / "outputs/creative-intel/creative_ads.csv", index=False)
    d = structure.diversity(con, root)
    assert d["angles_live"] == {"gift": 0, "festive": 2}           # delivery types are not angles
    assert d["angle_gaps"][0]["angle"] == "gift"
    assert {f["check"] for f in d["findings"]} >= {"formats", "angles", "near_duplicates"}


# ------------------------------------------------------------------ early read

def test_early_read_gate_respects_base_rate_and_winners():
    rng = np.random.default_rng(0)
    n = 120
    won = (rng.random(n) < 0.3).astype(int)
    df = pd.DataFrame({f: rng.normal(size=n) for f in early_read.FEATURES})
    df["roas_early"] = won * 3 + rng.normal(scale=0.3, size=n)      # a clean signal
    df["won"], df["complete"] = won, True
    df["launched"] = [date(2025, 1, 1) + timedelta(days=i) for i in range(n)]
    good = early_read.train(df)
    assert good["usable"] and good["winners_wrongly_called"] <= 0.2
    df["roas_early"] = rng.normal(size=n)                            # no signal
    df["won"] = (rng.random(n) < 0.08).astype(int)                   # almost everything loses
    bad = early_read.train(df)
    assert not bad["usable"]
    assert "already" in bad["why"]
    assert early_read.train(df.head(10))["usable"] is False
