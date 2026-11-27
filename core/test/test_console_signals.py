"""Console Signals and Log: tracking health and its fixes, what Meta rewards checked against the brand, ad checks over
live ads, and the agent's log. Small synthetic brands in tmp folders; nothing here reads a real brand."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd

from core.console import signals as sg
from core.memory.episodic_ledger import append_event
from core.memory.warehouse import connect, init_schema

LAST = date(2026, 11, 20)


def _quality(name, emq, dedupe=None, coverage=None, keys=None):
    e = {"event_name": name, "event_match_quality": {"composite_score": emq, "match_key_feedback": [
        {"identifier": k, "coverage": {"percentage": v}} for k, v in (keys or {"email": 80, "phone": 80, "fbp": 100, "fbc": 60}).items()]}}
    if dedupe is not None:
        e["dedupe_key_feedback"] = [{"dedupe_key": "event_id", "overall_browser_coverage_from_dedupe_key": {"percentage": dedupe}}]
    if coverage is not None:
        e["event_coverage"] = {"percentage": coverage}
    return e


def _signal_json(root, *, emq=8.5, dedupe=100, twice=False, test_host=False, active=True):
    days = [str(date(2026, 10, 24) + timedelta(days=i)) for i in range(28)]
    by_source = [{"day": d, "browser": 5, "server": (10 if twice and i >= 10 else 5)} for i, d in enumerate(days)]
    hosts = [{"day": d, "host": "shop.example.com", "count": 5} for d in days]
    if test_host:
        hosts += [{"day": days[3], "host": "staging.shop.example.com", "count": 20}]
    raw = {"dataset_id": "111222333", "pulled_at": "2026-11-21", "source": "Meta Ads connector (read-only)",
           "details": {"metadata": {"dataset_id": "111222333", "name": "Shop pixel", "is_active": active,
                                    "last_fired_time": "2026-11-21T05:00:00-0800", "enable_automatic_matching": True}},
           "quality": {"web": [_quality("Purchase", emq, dedupe, 100), _quality("InitiateCheckout", 7.0),
                               _quality("AddToCart", 6.5), _quality("ViewContent", 4.0, keys={"email": 1, "fbp": 30})]},
           "purchase_daily_by_source": by_source, "purchase_daily_by_host": hosts}
    (root / "meta").mkdir(parents=True, exist_ok=True)
    (root / "meta" / "signal.json").write_text(json.dumps(raw), encoding="utf-8")


def _outputs(root, *, over_claim=False, gap=False):
    qa = root / "outputs" / "signal-qa"
    qa.mkdir(parents=True, exist_ok=True)
    findings = [{"level": "WARN", "text": "Meta's share of store orders swung by more than 15 points", "months": ["2026-09"]},
                {"level": "INFO", "kind": "purchase_events_vs_orders", "text": "x", "start": "2026-10-24", "end": "2026-11-20",
                 "server_events": 300, "browser_events": 140, "orders": 200, "server_vs_orders": 1.5, "meta_purchases": 90}]
    (qa / "signal.json").write_text(json.dumps({"status": "WARN", "findings": findings}), encoding="utf-8")
    pd.DataFrame({"month": ["2026-09", "2026-10"], "spend": [1e5, 1e5], "purchases": [40, 60 if over_claim else 30],
                  "purchase_value": [2e5, 5e5 if over_claim else 2.5e5], "sales": [4e5, 4.5e5], "orders": [80, 50],
                  "meta_order_share_pct": [50, 120 if over_claim else 60]}).to_csv(qa / "meta_vs_store_monthly.csv", index=False)
    sync = root / "outputs" / "sync"
    sync.mkdir(parents=True, exist_ok=True)
    win = {"since": "2026-11-09", "until": "2026-11-15", "checked": "2026-11-20", "ok": not gap,
           "gaps": {"spend": {"gap_pct": 3.0 if gap else 0.0}}, "missing_days": 0}
    (sync / "reconcile.json").write_text(json.dumps({"windows": {"week_2026-11-09": win}}), encoding="utf-8")
    (sync / "last_sync.json").write_text(json.dumps({"mode": "incremental", "finished": "2026-11-21T08:00:00",
                                                     "checks": {"freshness": {"meta": str(LAST), "orders": "2026-11-19", "meta_days_behind": 1}},
                                                     "waiting_on_owner": ["2 sales calendar rows are drafts."]}), encoding="utf-8")
    (sync / "sync_log.jsonl").write_text(json.dumps({"finished": "2026-11-21T08:00:00", "mode": "incremental", "loaded": 120,
                                                     "checks_ok": True}) + "\n", encoding="utf-8")
    act = root / "outputs" / "act"
    act.mkdir(parents=True, exist_ok=True)
    (act / "daily_run.json").write_text(json.dumps({"started": "2026-11-21T07:00:00", "dry_run": True,
                                                    "tickets": [{"ticket_id": "T-1", "action": "pause"}],
                                                    "approval_email": {"sent": False}, "steps": {}}), encoding="utf-8")


def _warehouse(root):
    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    rows = []
    for i in range(14):
        d = LAST - timedelta(days=i)
        rows.append({"date": d, "level": "account", "entity_id": "act", "spend": 10000.0, "purchases": 7.0, "purchase_value": 70000.0})
        for ad, spend in (("A1", 4000.0), ("A2", 3000.0), ("A3", 3000.0 if i > 9 else 0.0)):   # A3 stopped 10 days ago
            for attr in ("1d_view_7d_click", "7d_click"):       # one day appears once per attribution setting
                rows.append({"date": d, "level": "ad", "entity_id": ad, "ad_id": ad, "adset_id": "S1", "entity_name": ad,
                             "attribution_setting": attr, "spend": spend, "purchases": 2.0, "purchase_value": 20000.0})
        rows.append({"date": d, "level": "adset", "entity_id": "S1", "adset_id": "S1", "entity_name": "Broad",
                     "spend": 10000.0, "purchases": 7.0, "purchase_value": 70000.0})
    df = pd.DataFrame(rows)
    df["attribution_setting"] = df.attribution_setting.fillna("default")
    df["is_promo_day"] = False
    con.register("df", df)
    con.execute("INSERT INTO meta_daily_insights BY NAME SELECT * FROM df")
    cr = pd.DataFrame([
        {"ad_id": "A1", "ad_name": "Sale static", "campaign_name": "C1", "format": "single_image",
         "primary_text": "𝗙𝗹𝗮𝘁 50% off everything today", "headline": "Shop now", "destination_url": "http://shop.example.com/"},
        {"ad_id": "A2", "ad_name": "Story video", "campaign_name": "C1", "format": "video",
         "primary_text": "Handmade in small batches.", "headline": "Our story", "destination_url": "https://shop.example.com/products/ring"},
        {"ad_id": "A3", "ad_name": "Old ad", "campaign_name": "C1", "format": "video",
         "primary_text": "Flat 70% off", "headline": "x", "destination_url": "http://shop.example.com/"},
    ])
    con.register("cr", cr)
    con.execute("INSERT INTO meta_creatives BY NAME SELECT * FROM cr")
    append_event(con, ticket_id="T-1", event_type="proposed", actor="deep-agent", skill="decision-planner",
                 payload={"action": "pause", "entity_name": "Weak ad set", "gp_at_stake_per_month": 42000})
    append_event(con, ticket_id="T-1", event_type="validated", actor="validators.py", skill="decision-planner",
                 payload={"checks": [{"rule": "R5 kill floor", "status": "PASS", "reason": "ok"}], "verdict": "PASS"})
    append_event(con, ticket_id="T-1", event_type="approved", actor="owner", payload={"why": "agreed", "channel": "console"})
    append_event(con, ticket_id="T-2", event_type="proposed", actor="deep-agent", payload={"action": "scale", "entity_name": "Winner"})
    append_event(con, ticket_id="T-2", event_type="blocked", actor="validators.py",
                 payload={"checks": [{"rule": "R4 max scale step", "status": "BLOCK", "reason": "+30% exceeds 20%"}], "verdict": "BLOCK"})
    append_event(con, ticket_id="T-3", event_type="rejected", actor="owner", payload={"why": "sale starts Friday", "channel": "email"})
    append_event(con, ticket_id="AUTONOMY", event_type="note", actor="owner", payload={"kind": "control_mode_set", "control_mode": "approve", "why": "ready"})
    append_event(con, ticket_id="AUTONOMY", event_type="note", actor="owner",
                 payload={"kind": "autonomy_set", "action": "pause", "mode": "auto", "limits": {}, "why": "fine"})
    append_event(con, ticket_id="SIM", event_type="note", actor="owner", payload={"kind": "rule_tuning_adopted", "rule": "no purchase at 3x CPA", "why": "yes"})
    for skill in ("signal-qa", "data-analyst"):
        append_event(con, ticket_id="history_review-20261120T000000Z", event_type="note", actor="orchestrator", skill=skill, payload={"job": "x"})
    con.close()


def _brand(tmp_path, **kw):
    root = tmp_path / "brand-z"
    (root / "inputs").mkdir(parents=True)
    _signal_json(root, **{k: v for k, v in kw.items() if k in ("emq", "dedupe", "twice", "test_host", "active")})
    _outputs(root, **{k: v for k, v in kw.items() if k in ("over_claim", "gap")})
    _warehouse(root)
    (root / "brand_brain.json").write_text(json.dumps({"identity": {"store_domain": "shop.example.com"}, "creative": {}}), encoding="utf-8")
    pd.DataFrame({"event_name": ["Diwali"], "start_date": ["2026-10-15"], "end_date": ["2026-10-25"], "discount_pct": [20],
                  "status": ["confirmed"]}).to_csv(root / "inputs" / "sales_calendar.csv", index=False)
    (root / "inputs" / "cost_edits.jsonl").write_text(
        json.dumps({"at": "2026-11-21T09:30:00", "by": "owner", "what": "sku_cost", "sku": "S1", "old": 6000, "new": 6500,
                    "from": "2026-11-21", "restate": False, "why": ""}) + "\n", encoding="utf-8")
    return root


# ------------------------------------------------------------------ signals

def test_healthy_tracking_scores_high_with_few_problems(tmp_path):
    r = sg.signals(_brand(tmp_path), today="2026-11-21")
    assert r["score"] >= 80 and r["dataset"]["active"] is True
    assert {p["id"] for p in r["parts"]} >= {"pixel", "server", "dedupe", "emq", "reconcile", "freshness"}
    assert sum(p["max"] for p in r["parts"]) == 100
    ids = [p["id"] for p in r["problems"]]
    assert "emq_ViewContent" in ids and "server_sends_twice" not in ids and "meta_over_claims" not in ids
    vc = next(e for e in r["events"] if e["event"] == "ViewContent")
    assert vc["band"] == "Weak" and vc["emq"] == 4.0
    assert r["sources"]["server"] == r["sources"]["browser"] == 140
    assert r["money"]["spend_30d"] == 140000           # 14 days of ₹10,000 at account level
    tools = [c["tool"] for c in r["refresh"]]
    assert "ads_get_dataset_quality" in tools and all(c["args"]["dataset_id"] == "111222333" for c in r["refresh"] if "dataset" in c["tool"])


def test_broken_tracking_lists_fixes_by_severity_with_money_only_when_direct(tmp_path):
    r = sg.signals(_brand(tmp_path, emq=5.0, dedupe=70, twice=True, test_host=True, over_claim=True, gap=True), today="2026-11-21")
    ids = [p["id"] for p in r["problems"]]
    for want in ("server_sends_twice", "dedupe_Purchase", "emq_Purchase", "test_site_purchases", "meta_over_claims",
                 "reconcile_gap", "server_fires_unpaid", "share_swing"):
        assert want in ids, want
    sev = [sg.SEV_RANK[p["severity"]] for p in r["problems"]]
    assert sev == sorted(sev)
    over = next(p for p in r["problems"] if p["id"] == "meta_over_claims")
    assert over["money"] == 50000                        # Meta ₹5L vs store ₹4.5L in Oct: a direct figure
    assert next(p for p in r["problems"] if p["id"] == "emq_Purchase")["money"] is None    # never an estimate
    for p in r["problems"]:
        assert len(p["title"].split()) <= 6 and p["fix"]["who"] in ("agent", "owner", "developer") and p["fix"]["how"]
    assert r["score"] < 60


def test_signals_without_any_data_asks_for_a_pull(tmp_path):
    r = sg.signals(tmp_path / "empty", today="2026-11-21")
    assert r["score"] == 0 and r["problems"][0]["id"] == "no_tracking_data"
    assert all(p["status"] == "missing" or p["score"] == 0 for p in r["parts"])


# ------------------------------------------------------------------ knowledge

def test_knowledge_checks_each_fact_against_the_brand(tmp_path, monkeypatch):
    cards = tmp_path / "cards.jsonl"
    cards.write_text("\n".join(json.dumps(c) for c in [
        {"id": "MB-BS-0254", "title": "Near-identical ads collapse", "authority_tier": 3, "published": "2026-11-01", "source": {"kind": "youtube", "title": "Video"}},
        {"id": "MB-MD-0001", "title": "API version window", "authority_tier": 1, "checked": "2026-11-20", "source": {"kind": "platform_doc", "title": "Versions"}},
    ]), encoding="utf-8")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "sync_report.json").write_text(json.dumps({"date": "2026-11-20", "pin": {"status": "WARN", "pinned": "v24.0", "newest": "v25.0"},
                                                       "rules": 9, "rules_needing_review": ["R1"]}), encoding="utf-8")
    monkeypatch.setattr(sg, "CARD_FILES", [cards])
    monkeypatch.setattr(sg, "META_DOCS", docs)
    k = sg.knowledge(_brand(tmp_path), today="2026-11-21")
    by = {f["id"]: f for f in k["facts"]}
    assert by["api_version"]["status"] == "watch" and "v24.0" in by["api_version"]["brand_check"]
    assert by["policy_current"]["status"] == "act"
    assert by["creative_diversity"]["card"] == "MB-BS-0254" and by["creative_diversity"]["freshness_days"] == 20
    assert "2 live ads" in by["creative_diversity"]["brand_check"]
    assert by["landing_match"]["brand_value"] == {"home": 1, "ads": 2}          # A1 lands on the home page
    assert by["consolidation"]["brand_check"].startswith("1 ad sets spent this week")
    assert by["signal_quality"]["status"] == "watch"                           # Purchase fine, ViewContent weak
    for f in k["facts"]:
        assert len(f["fact"].rstrip("…").split()) <= 12 and f["status"] in ("ok", "watch", "act", "missing")
    assert sum(k["counts"].values()) == len(k["facts"])
    order = [{"act": 0, "watch": 1, "missing": 2, "ok": 3}[f["status"]] for f in k["facts"]]
    assert order == sorted(order)


# ------------------------------------------------------------------ compliance

def test_compliance_checks_only_live_ads_and_reads_styled_text(tmp_path):
    c = sg.compliance(_brand(tmp_path))
    assert c["live_ads"] == 2 and c["checked"] == 2                             # A3 stopped spending 10 days ago
    assert c["counts"] == {"PASS": 1, "WARN": 0, "BLOCK": 1}
    bad = c["flagged"][0]
    assert bad["ad_id"] == "A1" and bad["verdict"] == "BLOCK" and bad["spend_7d"] == 28000
    checks = {f["check"] for f in bad["findings"]}
    assert "brand offer is live" in checks and "landing https" in checks       # 𝗙𝗹𝗮𝘁 50% read as "Flat 50%"
    assert all(f["rewrite"] for f in bad["findings"])
    assert c["money"]["spend_7d_block"] == 28000 and c["passed"][0]["ad_id"] == "A2"


# ------------------------------------------------------------------ log

def test_log_is_one_timeline_newest_first_with_filters(tmp_path):
    root = _brand(tmp_path)
    lg = sg.log(root)
    kinds = {x["kind"] for x in lg["items"]}
    assert {"proposal", "check", "approval", "rejection", "autonomy", "rule", "run", "cost_edit", "sync", "daily_run"} <= kinds
    ats = [x["at"] for x in lg["items"]]
    assert ats == sorted(ats, reverse=True)
    appr = next(x for x in lg["items"] if x["kind"] == "approval")
    assert appr["who"] == "owner" and appr["money"] == 42000 and appr["detail"] == "agreed"
    rej = next(x for x in lg["items"] if x["kind"] == "rejection")
    assert rej["detail"] == "sale starts Friday"
    blk = next(x for x in lg["items"] if x["kind"] == "check" and x["status"] == "BLOCK")
    assert "R4" in blk["title"] and "exceeds" in blk["detail"]
    run = [x for x in lg["items"] if x["kind"] == "run"]
    assert len(run) == 1 and run[0]["skills"] == ["data-analyst", "signal-qa"]  # one run, not one row per skill
    assert all(len(x["title"].rstrip("…").split()) <= 8 for x in lg["items"])
    only = sg.log(root, kind="approval,rejection", limit="1")
    assert len(only["items"]) == 1 and only["total"] == 2 and only["items"][0]["kind"] in ("approval", "rejection")
    assert lg["money"]["approved_per_month"] == 42000
