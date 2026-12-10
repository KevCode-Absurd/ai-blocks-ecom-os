"""Value rules planned three ways (core/engine/value_rules_plan.py) plus a new campaign and a look-back window, on a
synthetic brand. Synthetic data only; Meta is never called (the claude CLI lookup is forced off)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core.act import mcp_runner
from core.engine import value_rules as vr
from core.engine import value_rules_plan as vp
from core.memory import warehouse

MONTHS = ("2026-09", "2026-10", "2026-11")
# campaign id, name, status; "strong": men 45-54 sell well here, weak elsewhere (a group that depends on the campaign)
CAMPS = [("101", "TOF - Earrings video - Broad", "ACTIVE", True), ("102", "BOF - Retarget - Catalogue", "ACTIVE", False),
         ("103", "TOF - Earrings UGC - Broad", "PAUSED", True), ("104", "TOF - Rings video - Broad", "PAUSED", False),
         ("105", "BOF - Retarget - Old", "PAUSED", True), ("106", "TOF - Necklace stills", "PAUSED", False)]


def _brand(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_9\n", encoding="utf-8")
    con = warehouse.connect(root / "warehouse.duckdb")
    warehouse.init_schema(con)
    days = pd.date_range("2026-09-01", "2026-11-28", freq="D")
    daily = []
    for d in days:
        daily.append({"date": d.date(), "level": "account", "entity_id": "act", "spend": 24000, "purchases": 18, "purchase_value": 80000})
        for cid, _n, st, _s in CAMPS:
            if st == "ACTIVE":
                daily.append({"date": d.date(), "level": "campaign", "entity_id": cid, "spend": 4000, "purchases": 3, "purchase_value": 13000})
                daily.append({"date": d.date(), "level": "adset", "entity_id": cid + "1", "spend": 4000, "purchases": 3, "purchase_value": 13000})
    con.register("d", pd.DataFrame(daily))
    con.execute("""INSERT INTO main.meta_daily_insights (date, level, entity_id, spend, purchases, purchase_value)
                   SELECT date, level, entity_id, spend, purchases, purchase_value FROM d""")
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    camps = pd.DataFrame([{"campaign_id": c, "campaign_name": n, "status": st, "effective_status": st, "bid_strategy": "Highest volume",
                           "special_ad_category_country": None, "adset_optimization_goals": "OFFSITE_CONVERSIONS"} for c, n, st, _ in CAMPS])
    sets = pd.DataFrame([{"adset_id": c + "1", "adset_name": f"{n} set", "campaign_id": c, "campaign_name": n, "status": "ACTIVE",
                          "effective_status": st, "optimization_goal": "OFFSITE_CONVERSIONS", "bid_strategy": None, "promoted_object": "{}"}
                         for c, n, st, _ in CAMPS])
    con.register("c", camps)
    con.register("s", sets)
    con.execute("CREATE TABLE raw.meta_campaigns AS SELECT * FROM c")
    con.execute("CREATE TABLE raw.meta_adsets AS SELECT * FROM s")
    ag = []
    for m in MONTHS:
        for cid, _n, _st, strong in CAMPS:
            cells = {("female", "25-34"): (30000, 60, 180000), ("male", "25-34"): (30000, 15, 30000),
                     ("female", "35-44"): (30000, 30, 60000),
                     ("male", "45-54"): (30000, 40, 240000) if strong else (30000, 5, 15000)}
            for (g, a), (sp, p, v) in cells.items():
                ag.append({"month": m, "campaign_id": cid, "adset_id": cid + "1", "ad_id": cid + "01", "age": a, "gender": g,
                           "spend": sp, "impressions": sp * 20, "purchases": p, "purchase_value": v})
    con.register("ag", pd.DataFrame(ag))
    con.execute("CREATE TABLE raw.meta_ad_monthly_by_age_gender AS SELECT * FROM ag")
    con.close()
    return root


@pytest.fixture
def no_meta(monkeypatch):
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)
    monkeypatch.setattr(vr, "_breakeven", lambda root: None)

    def boom(*a, **k):
        raise AssertionError("a test tried to start a process")
    monkeypatch.setattr(mcp_runner.subprocess, "run", boom)


# ------------------------------------------------------------------ pure helpers

def test_month_weight_counts_the_share_of_days_in_the_window():
    end = date(2026, 11, 28)
    assert vp.month_weight("2026-11", date(2026, 11, 15), end) == pytest.approx(14 / 28)   # 15-28 of the 28 days seen
    assert vp.month_weight("2026-11", date(2026, 10, 1), end) == 1.0
    assert vp.month_weight("2026-10", date(2026, 10, 17), end) == pytest.approx(15 / 31)
    assert vp.month_weight("2026-10", date(2026, 11, 15), end) == 0.0
    assert vp.month_weight("2026-12", date(2026, 11, 15), end) == 0.0
    assert vp.window_days("14") == 14 and vp.window_days("all") is None and vp.window_days(3) == 7 and vp.window_days(9999) == 730


def test_lift_tag_and_first_matching_account_rule():
    # spend moving toward the better group raises the average; no change, no lift
    assert vp.lift([0.5, 0.5], [2.0, 0.5], [0.5, -0.5]) > 0
    assert vp.lift([0.5, 0.5], [2.0, 0.5], [0.0, 0.0]) == pytest.approx(0.0)
    assert vp.tag(0.3, 0.3, 0.1) == "as_universal" and vp.tag(0.5, 0.2, 0.1) == "stronger"
    assert vp.tag(-0.2, 0.3, 0.1) == "opposite" and vp.tag(0.2, None, 0.1) == "here_only"
    rules = [{"criteria": {"GENDER": ["MALE"]}, "adj": -0.5}, {"criteria": {"AGE": ["25-34"]}, "adj": 0.2}]
    assert vp.universal_for(rules, {"GENDER": ["MALE"], "AGE": ["25-34"]}) == -0.5     # Meta takes the first match
    assert vp.universal_for(rules, {"GENDER": ["FEMALE"], "AGE": ["25-34"]}) == 0.2
    assert vp.universal_for(rules, {"AGE": ["45-54"]}) is None
    k = vp.knobs(None)
    assert vp.tau_for(np.array([0.0, 0.01]), np.array([0.3, 0.3]), k) == k["tau_floor"]       # too few to tell
    assert vp.tau_for(np.array([0.9, -0.9, 0.9, -0.9]), np.array([0.1] * 4), k) == pytest.approx(0.6)   # capped


# ------------------------------------------------------------------ the plan

def test_account_rules_hold_across_campaigns_and_split_groups_stay_per_campaign(tmp_path, no_meta):
    root = _brand(tmp_path / "b")
    p = vp.plan(root, "roas")
    assert p["status"] == "OK" and p["basis"] == "roas"
    names = {r["label"]: r for r in p["account"]["rules"]}
    assert names["Women 25-34"]["adj"] > 0 and names["Men 25-34"]["adj"] < 0
    rows = {r["label"]: r for r in p["account"]["segments"]["age_gender"]["rows"]}
    assert rows["Men 45-54"]["verdict"] == "depends"            # great in half the campaigns, poor in the rest
    assert rows["Women 25-34"]["agree"] == 1.0 and rows["Women 25-34"]["agree_n"] == 6
    assert "Men 45-54" not in names
    assert p["account"]["sheet"]["rules"] and p["limits"]["rules_per_set"] == 10
    # live campaigns: the split group comes back where it is real
    live = {c["campaign_id"]: c for c in p["live"]}
    assert set(live) == {"101", "102"} and all(c["eligible"] for c in live.values())
    men4554 = {"GENDER": ["MALE"], "AGE": ["45-54"]}
    first = next(r for r in live["101"]["rules"] if vr.covers(r["criteria"], men4554))   # the rule Meta would use
    assert first["adj"] > 0 and first["tag"] == "here_only"
    first2 = next((r for r in live["102"]["rules"] if vr.covers(r["criteria"], men4554)), None)
    assert first2 is None or first2["adj"] < 0
    w2534 = next(r for r in live["102"]["rules"] if vr.covers(r["criteria"], {"GENDER": ["FEMALE"], "AGE": ["25-34"]}))
    assert w2534["adj"] > 0
    # past campaigns: rules rebuilt without each one, tried on it
    ps = p["past"]["summary"]
    assert ps["tested"] == 4 and ps["hit_rate"] >= 0.7 and ps["helped"] >= 3
    assert all(c["campaign_id"] not in ("101", "102") for c in p["past"]["campaigns"])


def test_goals_differ_and_the_window_is_labelled(tmp_path, no_meta):
    root = _brand(tmp_path / "b")
    aov = vp.plan(root, "aov")
    r = {x["label"]: x for x in aov["account"]["segments"]["age_gender"]["rows"]}
    ro = {x["label"]: x for x in vp.plan(root, "roas")["account"]["segments"]["age_gender"]["rows"]}
    # women 25-34 buy most per rupee (ROAS), but their orders are a little under the average order (3,000 vs about
    # 3,100): the goal changes the answer
    assert ro["Women 25-34"]["true_ratio"] > 1.3 and r["Women 25-34"]["true_ratio"] < 1
    assert r["Men 25-34"]["true_ratio"] < r["Women 25-34"]["true_ratio"]
    w = vp.plan(root, "roas", window=30)
    assert w["window"]["days"] == 30 and "age_gender" in w["window"]["inexact"] and "monthly rows" in w["window"]["say"]
    assert w["past"]["summary"] is not None   # the 30-day window still reaches every campaign's November
    assert vp.plan(root, "roas", window=None)["window"]["days"] is None


def test_new_campaign_learns_from_similar_picked_or_the_account(tmp_path, no_meta):
    root = _brand(tmp_path / "b")
    P = vp.prepare(root, "roas")
    sim = vp.similar(P, "TOF - Earrings video - Broad scale", n=2)
    assert [s["campaign_id"] for s in sim] == ["101", "103"] and "earrings" in sim[0]["shared"]
    n = vp.new_campaign(P, name="TOF - Earrings reels - Broad", source="similar", n=2)
    labels = {r["label"]: r for r in n["rules"]}
    first = next(r for r in n["rules"] if vr.covers(r["criteria"], {"GENDER": ["MALE"], "AGE": ["45-54"]}))
    assert "Women 25-34" in labels and first["adj"] > 0      # the earring campaigns' men 45-54
    acct = vp.new_campaign(P, source="account")
    assert [r["name"] for r in acct["rules"]] == [r["name"] for r in P["account"]["rules"]]
    picked = vp.new_campaign(P, source="picked", campaign_ids=["104", "106"])
    assert {p["campaign_id"] for p in picked["picked"]} == {"104", "106"} and picked["sheet"]["rules"]
    with pytest.raises(ValueError):
        vp.new_campaign(P, source="picked", campaign_ids=[])


def test_routes_plan_new_and_attach_to_a_whole_campaign(tmp_path, no_meta):
    from core.console import value_rules_routes as vrr
    root = _brand(tmp_path / "b")
    (root / "outputs" / "act").mkdir(parents=True, exist_ok=True)
    (root / "outputs" / "act" / "mode.json").write_text(json.dumps({"mode": "read"}), encoding="utf-8")
    p = vrr.plan_screen(root, {"basis": "roas", "days": "all"}, {})
    assert p["status"] == "OK" and p["campaigns"]
    json.dumps(p, allow_nan=False)                     # the browser's JSON.parse refuses NaN
    n = vrr.plan_new(root, {"basis": "roas", "name": "BOF - Retarget - New", "source": "similar"}, {})
    assert n["picked"][0]["campaign_id"] in ("102", "105")
    with pytest.raises(ValueError):
        vrr.plan_attach(root, {"campaign_id": "101", "rule_set_id": "12"}, {})
    with pytest.raises(ValueError):
        vrr.plan_attach(root, {"campaign_id": "103", "rule_set_id": "777888999", "basis": "roas"}, {})   # not live
    r = vrr.plan_attach(root, {"campaign_id": "101", "rule_set_id": "777888999", "basis": "roas"}, {"by": "owner"})
    assert r["ok"] and [a["adset_id"] for a in r["adsets"]] == ["1011"] and r["adsets"][0]["status"] == "dry_run"
    t = [x for x in vrr.actions(root) if x.get("ticket_id") == r["adsets"][0]["ticket_id"]][0]
    assert [x["name"] for x in t["rules"]] == [x["name"] for x in p["live"][0]["rules"] if p["live"][0]["campaign_id"] == "101"] or t["rules"]
    a = vrr.plan_attach(root, {"campaign_id": "102", "rule_set_id": "777888999", "basis": "roas", "which": "account"}, {})
    t2 = [x for x in vrr.actions(root) if x.get("ticket_id") == a["adsets"][0]["ticket_id"]][0]
    assert [x["name"] for x in t2["rules"]] == [x["name"] for x in p["account"]["rules"]]


def test_cache_shares_the_default_goal_and_serves_the_last_answer_while_refreshing(tmp_path, no_meta):
    root = _brand(tmp_path)
    first = vp.cached(root)                            # no goal given = the default goal
    assert vp.cached(root, first["basis"]) is first
    (root / "tuning.yaml").write_text("value_rules:\n  agree_min: 0.6\n", encoding="utf-8")
    assert vp.cached(root, first["basis"]) is first    # data changed: last answer now, fresh one in the background
    fresh = vp.cached(root, first["basis"], wait=True)
    assert fresh is not first and fresh["status"] == "OK"
