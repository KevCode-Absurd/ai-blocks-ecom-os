"""Meta value rules (core/engine/value_rules.py, core/console/value_rules_routes.py) on a synthetic brand.
Synthetic data only; no client data, no network. Meta is never called: the live steps use a fake runner and the
claude CLI lookup is forced off."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from core.act import mcp_runner
from core.engine import value_rules as vr
from core.memory import warehouse

K = dict(vr.DEFAULTS)


# ------------------------------------------------------------------ the synthetic brand

def _brand(root: Path, *, breakdowns: bool = True, bid: str = "Highest volume", goal: str = "OFFSITE_CONVERSIONS") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_9\n", encoding="utf-8")
    con = warehouse.connect(root / "warehouse.duckdb")
    warehouse.init_schema(con)
    days = pd.date_range("2026-09-01", "2026-11-28", freq="D")
    rows = []
    for d in days:
        rows.append({"date": d.date(), "level": "account", "entity_id": "act", "spend": 30000, "purchases": 20, "purchase_value": 60000})
        for aid in ("501", "502"):
            rows.append({"date": d.date(), "level": "adset", "entity_id": aid, "spend": 15000, "purchases": 10, "purchase_value": 30000})
    df = pd.DataFrame(rows)
    con.register("d", df)
    con.execute("""INSERT INTO main.meta_daily_insights (date, level, entity_id, spend, purchases, purchase_value)
                   SELECT date, level, entity_id, spend, purchases, purchase_value FROM d""")
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("""CREATE TABLE raw.meta_campaigns AS SELECT * FROM (VALUES
        ('101', 'Prospecting', 'ACTIVE', 'ACTIVE', ?, NULL),
        ('102', 'Paused one', 'PAUSED', 'PAUSED', 'Highest volume', NULL))
        t(campaign_id, campaign_name, status, effective_status, bid_strategy, special_ad_category_country)""", [bid])
    con.execute("""CREATE TABLE raw.meta_adsets AS SELECT * FROM (VALUES
        ('501', 'Broad', '101', 'Prospecting', 'ACTIVE', 'ACTIVE', ?, NULL, '{}'),
        ('502', 'Old', '102', 'Paused one', 'ACTIVE', 'CAMPAIGN_PAUSED', 'OFFSITE_CONVERSIONS', NULL, '{}'))
        t(adset_id, adset_name, campaign_id, campaign_name, status, effective_status, optimization_goal, bid_strategy, promoted_object)""",
                [goal])
    if breakdowns:
        ag = []
        # women 25-34 earn 3x the average with plenty of sales; men 45-54 earn little; the rest sit near the average
        cells = {("female", "25-34"): (40000, 120, 480000), ("male", "25-34"): (40000, 40, 120000),
                 ("female", "35-44"): (40000, 40, 120000), ("male", "45-54"): (40000, 4, 12000),
                 ("female", "18-24"): (2000, 1, 3000)}
        for m in ("2026-09", "2026-10", "2026-11"):
            for (g, a), (s, p, v) in cells.items():
                ag.append({"month": m, "campaign_id": "101", "adset_id": "501", "ad_id": "9001", "age": a, "gender": g,
                           "spend": s, "impressions": s * 20, "purchases": p, "purchase_value": v})
        con.register("ag", pd.DataFrame(ag))
        con.execute("CREATE TABLE raw.meta_ad_monthly_by_age_gender AS SELECT * FROM ag")
        reg = [{"month": m, "campaign_id": "101", "region": r, "spend": 50000, "impressions": 100000, "purchases": None,
                "purchase_value": None} for m in ("2026-09", "2026-10", "2026-11") for r in ("Alpha Pradesh", "Beta Region")]
        con.register("rg", pd.DataFrame(reg))
        con.execute("CREATE TABLE raw.meta_campaign_monthly_by_region AS SELECT * FROM rg")
    con.close()
    # the founder report: Alpha's COD orders come back half the time (RTO costs money), Beta's are all delivered
    orders = []
    for i in range(60):
        rto = i % 2 == 0
        orders.append({"order": f"#A{i}", "date": f"2026-11-{1 + i % 27:02d}", "mode": "cod", "state": "Alpha Pradesh",
                       "outcome": "cod_rto" if rto else "cod_delivered", "gross": 2000, "contribution": -400 if rto else 900,
                       "excluded": False})
        orders.append({"order": f"#B{i}", "date": f"2026-11-{1 + i % 27:02d}", "mode": "prepaid", "state": "Beta",
                       "outcome": "prepaid_delivered", "gross": 2000, "contribution": 900, "excluded": False})
    (root / "outputs" / "founder").mkdir(parents=True, exist_ok=True)
    (root / "outputs" / "founder" / "report.json").write_text(json.dumps({"orders": orders}), encoding="utf-8")
    return root


# ------------------------------------------------------------------ statistics

def test_shrinkage_pulls_thin_segments_harder():
    d = pd.DataFrame({"segment": ["thin", "thick", "rest"], "spend": [1000.0, 100000.0, 200000.0],
                      "purchases": [2.0, 200.0, 300.0], "value": [6000.0, 600000.0, 450000.0]})
    s = vr.shrink(d, cv=0.6, sd_floor=0.10).set_index("segment")
    # both have the same raw ratio; the thin one keeps much less of it
    assert s.loc["thin", "ratio"] == pytest.approx(s.loc["thick", "ratio"])
    assert 1 < s.loc["thin", "shrunk_ratio"] < s.loc["thick", "shrunk_ratio"] < s.loc["thick", "ratio"]
    assert s.loc["thin", "weight"] < s.loc["thick", "weight"]
    assert vr.confidence(s.loc["thick", "z"]) == "high" and vr.confidence(s.loc["thin", "z"]) == "low"


def test_no_value_degrades_to_the_baseline():
    d = pd.DataFrame({"segment": ["a", "b"], "spend": [100.0, 100.0], "purchases": [0.0, 0.0], "value": [0.0, 0.0]})
    s = vr.shrink(d)
    assert list(s.shrunk_ratio) == [1.0, 1.0]


def test_adjustment_is_rounded_and_clamped():
    assert vr.adjustment(3.0, "age", K) == 0.5                 # the default band: +50%
    assert vr.adjustment(0.2, "age", K) == -0.5
    assert vr.adjustment(1.23, "age", K) == 0.25               # nearest 5%
    wide = {**K, "band_low": -0.9, "band_high": 10.0}
    assert vr.adjustment(20.0, "gender", wide) == 10.0         # Meta's audience limit
    assert vr.adjustment(20.0, "placement", wide) == 3.0       # placements: +300% at most
    assert vr.adjustment(0.05, "placement", wide) == -0.5      # and -50%


# ------------------------------------------------------------------ rule order and overlap

def _r(dim, seg, adj, z, spend=10000):
    return {"dimension": dim, "segment": seg, "label": seg, "criteria": vr.criteria_for(dim, seg), "adj": adj, "z": z, "spend": spend}


def test_narrow_rule_goes_above_the_broad_rule_that_contains_it():
    cands = [_r("age", "25-34", 0.40, 3.0), _r("age_gender", "female 25-34", -0.30, 1.8), _r("device", "DESKTOP", -0.20, 2.0)]
    rules, dropped = vr.order_rules(cands, 6, 0.10)
    order = [r["segment"] for r in rules]
    assert order.index("female 25-34") < order.index("25-34")       # else Meta never reaches it
    assert all(r["shadowed_by"] is None for r in rules)
    assert [r["order"] for r in rules] == [1, 2, 3] and not dropped


def test_narrow_rule_that_adds_nothing_is_dropped_and_max_rules_holds():
    cands = [_r("age", "25-34", 0.40, 3.0), _r("age_gender", "female 25-34", 0.40, 2.0)]
    rules, dropped = vr.order_rules(cands, 6, 0.10)
    assert [r["segment"] for r in rules] == ["25-34"] and dropped[0]["why_dropped"].startswith("same as")
    # the same when the narrow rule has the stronger evidence: the broad rule already gives its people that change
    rules, dropped = vr.order_rules([_r("age_gender", "female 25-34", 0.5, 4.0), _r("gender", "female", 0.5, 3.0)], 6, 0.10)
    assert [r["segment"] for r in rules] == ["female"] and len(dropped) == 1
    many = [_r("placement", p, 0.3, 5 - i) for i, p in enumerate(["FB_FEED", "IG_FEED", "IG_REELS", "FB_REELS"])]
    rules, dropped = vr.order_rules(many, 2, 0.10)
    assert [r["segment"] for r in rules] == ["FB_FEED", "IG_FEED"] and len(dropped) == 2
    assert vr.covers({"AGE": ["25-34"]}, {"AGE": ["25-34"], "GENDER": ["FEMALE"]})
    assert not vr.covers({"AGE": ["25-34"], "GENDER": ["FEMALE"]}, {"AGE": ["25-34"]})


# ------------------------------------------------------------------ eligibility

@pytest.mark.parametrize("adset,campaign,ok,why", [
    ({"effective_status": "ACTIVE", "optimization_goal": "OFFSITE_CONVERSIONS"}, {"bid_strategy": "Highest volume", "effective_status": "ACTIVE"}, True, None),
    ({"effective_status": "ACTIVE", "optimization_goal": "VALUE", "bid_strategy": "COST_CAP"}, {}, True, None),
    ({"effective_status": "ACTIVE", "optimization_goal": "VALUE", "bid_strategy": "LOWEST_COST_WITH_MIN_ROAS"}, {}, False, "ROAS goal"),
    ({"effective_status": "ACTIVE", "optimization_goal": "OFFSITE_CONVERSIONS"}, {"bid_strategy": "Bid cap"}, False, "bid cap"),
    ({"effective_status": "PAUSED", "optimization_goal": "OFFSITE_CONVERSIONS"}, {}, False, "not running"),
    ({"effective_status": "ACTIVE", "optimization_goal": "OFFSITE_CONVERSIONS"}, {"effective_status": "PAUSED"}, False, "not running"),
    ({"effective_status": "ARCHIVED"}, {}, False, "archived"),
    ({"effective_status": "ACTIVE", "optimization_goal": "LINK_CLICKS"}, {}, False, "link clicks"),
    ({"effective_status": "ACTIVE", "optimization_goal": "OFFSITE_CONVERSIONS", "promoted_object": '{"omnichannel_object": {}}'}, {}, False, "in-store"),
])
def test_eligibility(adset, campaign, ok, why):
    e = vr.eligibility(adset, campaign, 50000, 40, K)
    assert e["eligible"] is ok
    if why:
        assert any(why in r for r in e["reasons"])


def test_low_spend_and_special_category():
    assert not vr.eligibility({"effective_status": "ACTIVE"}, {}, 100, 0, K)["eligible"]
    e = vr.eligibility({"effective_status": "ACTIVE"}, {"special_ad_category_country": '["IN"]'}, 50000, 40, K)
    assert e["eligible"] and "special ad category" in e["limited"][0]


# ------------------------------------------------------------------ the whole run on the synthetic brand

def test_run_proposes_rules_and_rto_adjusted_location(tmp_path):
    root = _brand(tmp_path / "b")
    res = vr.run(root)
    assert res["status"] == "OK"
    by = {a["adset_id"]: a for a in res["adsets"]}
    assert by["501"]["eligible"] and not by["502"]["eligible"] and "campaign paused" in by["502"]["reasons"][0]
    rules = by["501"]["rules"]
    names = [r["segment"] for r in rules]
    assert "female 25-34" in names or "female" in names            # the high earners get a raise
    up = next(r for r in rules if r["segment"] in ("female 25-34", "female"))
    assert up["adj"] > 0 and up["confidence"] in ("medium", "high") and up["adj"] <= K["band_high"]
    assert all(r["order"] == i for i, r in enumerate(rules, start=1))
    # Meta has no purchases by region here, so location value comes from the store: Alpha's RTOs make it worth less
    st = pd.DataFrame(res["stats"])
    loc = st[st.dimension == "region"].set_index("segment")
    assert set(loc.level) == {"account"}
    assert loc.loc["Alpha Pradesh", "true_ratio"] < 1 < loc.loc["Beta Region", "true_ratio"]   # "Beta Region" = store "Beta"
    states = {s["state"]: s for s in res["location_economics"]["states"]}
    assert states["Alpha Pradesh"]["rto_rate"] == pytest.approx(0.5) and states["Beta"]["rto_rate"] == 0
    # the files and the tables
    assert (root / "outputs" / "value_rules" / "proposals.json").exists()
    con = warehouse.connect(root / "warehouse.duckdb", read_only=True)
    try:
        n = con.execute("SELECT count(*) FROM value_rules.proposals WHERE adset_id = '501'").fetchone()[0]
        s = con.execute("SELECT count(*) FROM value_rules.segment_stats").fetchone()[0]
    finally:
        con.close()
    assert n == 1 and s > 5
    # spend reconciles with the daily numbers' month totals for the same ad set
    rec = {r["dimension"]: r for r in res["reconcile"]}
    assert rec["age_gender"]["breakdown_spend"] == pytest.approx(162000 * 3)


def test_roas_goal_ad_set_gets_no_proposal(tmp_path):
    root = _brand(tmp_path / "b", bid="ROAS goal")
    a = {x["adset_id"]: x for x in vr.analyse(root)["adsets"]}["501"]
    assert not a["eligible"] and not a["rules"] and "ROAS goal" in a["reasons"][0]


def test_degrades_without_breakdowns_or_warehouse(tmp_path):
    root = _brand(tmp_path / "b", breakdowns=False)
    r = vr.analyse(root)
    assert r["status"] == "DEGRADED" and "breakdown" in r["reason"]
    r = vr.analyse(tmp_path / "empty")
    assert r["status"] == "NO_DATA"


def test_sheet_and_api_body(tmp_path):
    root = _brand(tmp_path / "b")
    a = {x["adset_id"]: x for x in vr.run(root)["adsets"]}["501"]
    sh = a["sheet"]
    assert sh["api_body"]["endpoint"] == "POST /act_9/value_rule_set"
    r0 = sh["api_body"]["rules"][0]
    assert r0["adjust_sign"] in ("INCREASE", "DECREASE") and isinstance(r0["adjust_value"], int) and 1 <= r0["adjust_value"] <= 90 + 910
    assert all(c["operator"] == "CONTAINS" and len(c["criteria_values"]) == len(c["criteria_value_types"]) for c in r0["criterias"])
    assert "selected_adset_ids=501" in sh["links"]["ad_set"]


# ------------------------------------------------------------------ the connector whitelist

def test_whitelist_allows_only_attach_and_detach():
    base = {"ad_account_id": "9", "entity_id": "501", "entity_type": "ad_set"}
    mcp_runner.check_allowed("ads_update_entity", {**base, "fields": json.dumps({"value_rule_set_id": "123456", "value_rules_applied": True})})
    mcp_runner.check_allowed("ads_update_entity", {**base, "fields": json.dumps({"value_rules_applied": False})})
    for bad in ({"value_rules_spec": {"rules": []}}, {"value_rule_set_id": "12ab", "value_rules_applied": True},
                {"value_rule_set_id": "123456", "value_rules_applied": True, "status": "ACTIVE"}, {"value_rules_applied": True}):
        with pytest.raises(mcp_runner.Refused):
            mcp_runner.check_allowed("ads_update_entity", {**base, "fields": json.dumps(bad)})
    with pytest.raises(mcp_runner.Refused):
        mcp_runner.check_allowed("ads_update_entity", {**base, "entity_type": "campaign",
                                                       "fields": json.dumps({"value_rules_applied": False})})


# ------------------------------------------------------------------ the owner's one click, through the approval path

class FakeRunner:
    """Stands in for core.act.mcp_runner: records each call, never starts Claude, never reaches Meta."""

    def __init__(self, is_draft=True):
        self.calls, self.is_draft = [], is_draft

    def run_call(self, tool, args, **kw):
        mcp_runner.check_allowed(tool, args)
        self.calls.append((tool, args))
        return {"ok": True, "tool": tool, "response": {"success": True, "is_draft": self.is_draft if tool == "ads_update_entity" else False}}

    def read_status(self, acct, level, eid, **kw):
        return {"ok": True, "live": {"status": "ACTIVE", "effective_status": "ACTIVE"}}


@pytest.fixture
def no_meta(monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)
    def boom(*a, **k):
        raise AssertionError("a test tried to start a process")
    monkeypatch.setattr(mcp_runner.subprocess, "run", boom)


def _mode(root: Path, m: str):
    (root / "outputs" / "act").mkdir(parents=True, exist_ok=True)
    (root / "outputs" / "act" / "mode.json").write_text(json.dumps({"mode": m}), encoding="utf-8")


def _ledger(root: Path):
    con = warehouse.connect(root / "warehouse.duckdb", read_only=True)
    try:
        return con.execute("SELECT ticket_id, event_type, actor, CAST(payload AS VARCHAR) FROM decision_ledger ORDER BY seq").fetchall()
    finally:
        con.close()


def test_attach_publish_rollback_build_the_right_calls(tmp_path, no_meta):
    from core.console import value_rules_routes as vrr
    root = _brand(tmp_path / "b")
    vr.run(root)
    _mode(root, "publish")
    fake = FakeRunner(is_draft=True)
    sh = vrr.apply(root, {"adset_id": "501", "step": "sheet"}, runner=fake)
    assert sh["sheet"]["rules"] and not fake.calls                         # the sheet never touches Meta
    t = vrr.apply(root, {"adset_id": "501", "step": "attach", "rule_set_id": "777888999"}, runner=fake)
    assert fake.calls[-1] == ("ads_update_entity", {"ad_account_id": "9", "entity_id": "501", "entity_type": "ad_set",
                                                    "fields": json.dumps({"value_rule_set_id": "777888999", "value_rules_applied": True})})
    assert t["status"] == "staged" and "not live yet" in t["result"]
    led = [(tid, e) for tid, e, a, p in _ledger(root) if tid == t["ticket_id"]]
    assert (t["ticket_id"], "approved") in led and (t["ticket_id"], "executed") in led
    p = vrr.apply(root, {"adset_id": "501", "step": "publish"}, runner=fake)
    assert fake.calls[-1] == ("ads_activate_entity", {"ad_account_id": "9", "entity_id": "501", "entity_type": "ad_set",
                                                      "publish_as_active": False})
    assert p["status"] == "applied"
    st = vrr.state_by_adset(root)["501"]
    assert st["status"] == "applied" and st["rule_set_id"] == "777888999" and st.get("applied_at")
    r = vrr.apply(root, {"adset_id": "501", "step": "rollback"}, runner=fake)
    assert fake.calls[-1][1]["fields"] == json.dumps({"value_rules_applied": False}) and r["status"] == "rollback_staged"
    vrr.apply(root, {"adset_id": "501", "step": "publish"}, runner=fake)
    assert vrr.state_by_adset(root)["501"]["status"] == "rolled_back"
    assert json.loads((root / "outputs" / "act" / "mcp_queue.json").read_text(encoding="utf-8")) == []
    screen = vrr.screen(root, {}, {})
    assert {a["adset_id"]: a for a in screen["adsets"]}["501"]["action"]["status"] == "rolled_back"


def test_read_only_permission_is_a_dry_run(tmp_path, no_meta):
    from core.console import value_rules_routes as vrr
    root = _brand(tmp_path / "b")
    vr.run(root)
    _mode(root, "read")
    fake = FakeRunner()
    t = vrr.apply(root, {"adset_id": "501", "step": "attach", "rule_set_id": "777888999"}, runner=fake)
    assert t["status"] == "dry_run" and not fake.calls
    plan = json.loads((root / "outputs" / "act" / "dry_run" / f"{t['ticket_id']}.json").read_text(encoding="utf-8"))
    assert plan["mcp"][0]["tool"] == "ads_update_entity"


def test_draft_permission_never_publishes_and_bad_input_is_refused(tmp_path, no_meta):
    from core.console import value_rules_routes as vrr
    root = _brand(tmp_path / "b")
    vr.run(root)
    _mode(root, "draft")
    fake = FakeRunner(is_draft=True)
    assert vrr.apply(root, {"adset_id": "501", "step": "attach", "rule_set_id": "777888999"}, runner=fake)["status"] == "staged"
    with pytest.raises(ValueError, match="Draft permission"):
        vrr.apply(root, {"adset_id": "501", "step": "publish"}, runner=fake)
    with pytest.raises(ValueError):
        vrr.apply(root, {"adset_id": "501", "step": "attach", "rule_set_id": "abc"}, runner=fake)
    with pytest.raises(ValueError, match="cannot take value rules"):
        vrr.apply(root, {"adset_id": "502", "step": "attach", "rule_set_id": "777888999"}, runner=fake)
    assert [c[0] for c in fake.calls] == ["ads_update_entity"]


def test_readout_calls_too_early_then_judges(tmp_path):
    root = _brand(tmp_path / "b")
    r = vr.readout(root, "501", "2026-11-25", days=14, be=2.0)
    assert r["call"] == "too_early" and r["before"]["roas"] == pytest.approx(2.0)
    r = vr.readout(root, "501", "2026-11-01", days=14, be=2.0)
    assert r["call"] in ("keep", "roll_back") and r["after"]["days"] == 14


def test_site_signal_reads_the_ga4_landers_long_file(tmp_path):
    from core.engine.value_rules import site_signal
    p = tmp_path / "outputs" / "ga4"
    p.mkdir(parents=True)
    head = "scope,window,dimension,segment,sessions,purchases,base_cvr,cvr_shrunk,enough\n"
    rows = ["all_traffic,all,os,android,9000,90,0.005,0.0099,true",       # other scope: ignored when meta_paid exists
            "meta_paid,last_28d,os,android,100,9,0.004,0.02,true",        # other window: ignored
            "meta_paid,all,os,android,4000,20,0.004,0.0049,true",
            "meta_paid,all,os,ios,2000,6,0.004,0.0032,true",
            "meta_paid,all,device,mobile,5800,25,0.004,0.0043,true",
            "meta_paid,all,region,Punjab region,300,1,0.004,0.0037,false"]
    (p / "segment_conversion.csv").write_text(head + "\n".join(rows) + "\n", encoding="utf-8")
    s = site_signal(tmp_path)
    assert s["os"]["android"] == {"sessions": 4000, "purchases": 20.0, "cvr": 0.005, "cvr_ratio": 1.225, "enough": True}
    assert s["os"]["ios"]["cvr_ratio"] == 0.8
    assert set(s["device"]) == {"MOBILE"} and s["region"]["Punjab region"]["enough"] is False
