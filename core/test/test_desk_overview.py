"""The Overview's data (core/console/desk.py) on the small synthetic brand of test_desk_insights: the one-call payload
(live rows with metric, target, 14-day trend, stance and lever; on but not delivering; not sales), the goal metric with
and without money, the stance rules, muting and non-sales reasons, the lever warm-up, the routes, and a read-only smoke
run on the safe test brand when this computer has it (C:/aib/brand-test, dry run; nothing here writes to it)."""

from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path

import pytest

from core.console import desk, desk_routes, goal_prefs, insights
from core.test.test_desk_insights import LAST, _brand, _live

CTX = {"by": "owner", "nomoney": False}


@pytest.fixture(autouse=True)
def fresh_cache():
    insights.clear_cache()
    goal_prefs._defaults_cache.clear()  # noqa: SLF001
    desk._warm.clear()  # noqa: SLF001
    yield
    insights.clear_cache()
    desk._warm.clear()  # noqa: SLF001


def _ids(rows):
    return [r["id"] for r in rows]


def test_overview_shape_and_numbers(tmp_path):
    root = _brand(tmp_path)
    o = desk.overview(root, warm=False)
    assert set(o) == {"goal", "window", "metric", "metric_label", "effect_unit", "target", "target_label", "trend_days",
                      "campaigns", "status_source", "status_as_of", "waiting", "has", "as_of"}
    assert o["as_of"] == str(LAST) and o["window"] == {"from": "2026-06-01", "to": str(LAST)}
    assert o["goal"]["first"] == "gp_after_ads" and o["goal"]["mode_line"]
    assert o["metric"] == "poas" and o["target"] == 1.0 and o["target_label"] == "break-even"   # margins known: POAS
    assert len(o["trend_days"]) == 14 and o["trend_days"][-1] == str(LAST)
    c = o["campaigns"]
    assert _ids(c["live"]) == ["101", "105"] and _ids(c["not_delivering"]) == ["102"] and _ids(c["non_sales"]) == ["103"]
    rings = c["live"][0]
    assert rings["spend"] == 60000 and rings["revenue"] == 375000 and rings["roas"] == 6.25   # 30 days of 2000 / 12500
    assert rings["value"] == 1.88 and rings["metric"] == "poas"                               # 12500 x 0.3 margin / 2000
    assert len(rings["trend"]) == 14 and rings["trend"][-1] == 1.88
    assert rings["budget_level"] == "CBO" and rings["daily_budget"] == 5000
    new = c["live"][1]
    assert new["trend"][:12] == [None] * 12 and new["trend"][-1] is not None                   # spent only the last 2 days
    assert new["stance"]["text"] == "Learning: new"
    assert all(set(r["stance"]) >= {"text", "tone", "detail"} for r in c["live"])
    assert c["not_delivering"][0]["last_spend_date"] < str(LAST) and c["muted"] == 0
    assert len(json.dumps(o, ensure_ascii=False)) < 15000


def test_window_follows_the_dates_and_money(tmp_path):
    root = _brand(tmp_path)
    o = desk.overview(root, "2026-06-24", "2026-07-15", money=False, warm=False)   # to is clipped to the newest day
    assert o["window"] == {"from": "2026-06-24", "to": str(LAST)}
    assert o["metric"] == "roas" and o["target"] == goal_prefs.get(root)["floors"]["min_roas"] and o["target_label"] == "floor"
    assert o["campaigns"]["live"][0]["spend"] == 14000 and o["campaigns"]["live"][0]["value"] == 6.25


def test_stance_waits_for_the_buyer_then_shows_a_recent_change(tmp_path):
    root = _brand(tmp_path)
    act = root / "outputs" / "act"
    act.mkdir(parents=True)
    (act / "daily_run.json").write_text(json.dumps({"tickets": [{"ticket_id": "T-1", "route": "ask_owner"}]}), encoding="utf-8")
    (act / "tickets.json").write_text(json.dumps([{"ticket_id": "T-1", "level": "adset", "entity_id": "201", "action": "pause"}]),
                                      encoding="utf-8")
    o = desk.overview(root, warm=False)
    assert o["waiting"] == 1
    st = o["campaigns"]["live"][0]["stance"]
    assert st["text"] == "Waiting for your yes" and st["href"] == "#actions"
    (act / "daily_run.json").write_text(json.dumps({"tickets": []}), encoding="utf-8")
    (act / "controls.jsonl").write_text(json.dumps({"ticket_id": "OC-1", "at": f"{LAST}T10:00:00", "level": "adset", "entity_id": "201",
                                                    "action": "pause", "entity_name": "Broad", "status": "dry_run",
                                                    "result": "dry run: would pause Broad"}) + "\n", encoding="utf-8")
    o = desk.overview(root, warm=False)
    st = o["campaigns"]["live"][0]["stance"]
    assert o["waiting"] == 0 and st["text"] == "Ad set paused" and "dry run" in st["detail"]


def test_stance_rules():
    row = {"metric": "roas", "value": 2.0, "target": 3.0, "daily_budget": 1000}
    s = lambda rec=None, w=(), ch=None, first=None, r=row: desk._stance("1", r, rec, list(w), ch, first, "2026-06-30", "ROAS")  # noqa: E731, SLF001
    assert s()["text"] == "Watching: ROAS under target"
    assert s(r={**row, "value": 4.0})["text"] == "Holding budget"
    assert s(first="2026-06-28")["text"] == "Learning: new"
    assert s(rec={"action": "pause", "why": "under the bar"})["text"] == "Pause proposed"
    assert s(rec={"action": "budget", "value": 1200})["text"] == "Scaling 20%"
    assert s(rec={"action": "budget", "value": 850})["text"] == "Cutting 15%"
    assert s(ch={"level": "campaign", "action": "budget", "value": 1200, "budget_before": 1000, "at": "2026-06-29"})["text"] == "Budget raised 20%"
    assert s(w=[{"ticket_id": "T"}], rec={"action": "pause"})["text"] == "Waiting for your yes"   # the buyer first
    assert s(r={"metric": "cpa", "value": 900, "target": 500})["text"] == "Watching: cost over target"


def test_lever_words_from_both_shapes():
    row = {"daily_budget": 1000}
    lv = desk._lever({"id": "lv_1", "kind": "budget", "level": "campaign", "target_id": "9", "target_name": "C", "current": 1000,  # noqa: SLF001
                      "proposed": 1200, "effect_week_inr": 5000.4, "confidence": "likely", "verb": "Raise budget"}, "9", row)
    assert lv["text"] == "Raise budget 20%" and lv["value"] == 1200 and lv["effect_week_inr"] == 5000 and lv["lever_id"] == "lv_1"
    lv = desk._lever({"kind": "pause", "level": "adset", "id": "201", "name": "Broad", "effect_week_inr": 100}, "9")  # noqa: SLF001
    assert lv["text"] == "Pause Broad" and lv["id"] == "201"
    assert desk._lever({"kind": "pause", "level": "campaign", "id": "9", "name": "C"}, "9")["text"] == "Pause this campaign"  # noqa: SLF001
    assert desk._lever({"kind": "test", "level": "campaign", "target_id": "9", "target_name": "Women 35-44"}, "9")["text"] == "Test idea: Women 35-44"  # noqa: SLF001
    assert desk._lever(None, "9") is None and desk._lever({"why": "x"}, "9") is None  # noqa: SLF001


def test_levers_warm_up_then_arrive_in_the_overview(tmp_path):
    root = _brand(tmp_path)
    o = desk.overview(root)
    assert all("lever_pending" in r and "top_lever" in r for r in o["campaigns"]["live"])
    got = desk.top_levers(root, ["101", "105"])
    assert set(got) == {"101", "105"}
    assert all(v is None or {"kind", "text", "effect_week_inr"} <= set(v) for v in got.values())
    o2 = desk.overview(root)
    assert not any(r["lever_pending"] for r in o2["campaigns"]["live"])
    assert [r["top_lever"] for r in o2["campaigns"]["live"]] == [got["101"], got["105"]]


def test_ignore_and_non_sales_reasons(tmp_path):
    root = _brand(tmp_path)
    r = desk.ignore(root, {"id": "102"}, "owner")
    assert r["until"] > date.today().isoformat() and json.loads(desk.ignored_path(root).read_text(encoding="utf-8"))["102"]["by"] == "owner"
    c = desk.overview(root, warm=False)["campaigns"]
    assert c["not_delivering"] == [] and c["muted"] == 1
    desk.ignore(root, {"id": "102", "days": 0})
    assert _ids(desk.overview(root, warm=False)["campaigns"]["not_delivering"]) == ["102"]
    for bad in ({}, {"id": "abc"}, {"id": "102", "days": "x"}, {"id": "102", "days": 400}):
        with pytest.raises(ValueError):
            desk.ignore(root, bad)
    desk.non_sales_reason(root, {"ids": ["103"], "reason": "Blog readers for the email list"}, "owner")
    c = desk.overview(root, warm=False)["campaigns"]
    assert c["non_sales"] == [] and c["non_sales_explained"] == 1
    desk.non_sales_reason(root, {"ids": "103", "reason": ""})
    assert _ids(desk.overview(root, warm=False)["campaigns"]["non_sales"]) == ["103"]


def test_routes(tmp_path):
    desk_routes.load()
    assert "desk/overview" in desk_routes.GET and "desk/overview/levers" in desk_routes.GET
    for p in ("desk/ignore", "desk/non-sales"):
        assert desk_routes.POST[p]["role"] == "editor" and desk_routes.POST[p]["write"] is True
    root = _brand(tmp_path)
    o = desk_routes.handle_get(root, "desk/overview", {"from": "2026-06-20"}, CTX)
    assert o["window"]["from"] == "2026-06-20" and _ids(o["campaigns"]["live"]) == ["101", "105"]
    assert desk_routes.handle_get(root, "desk/overview", {}, {"by": "x", "nomoney": True})["metric"] == "roas"
    lv = desk_routes.handle_get(root, "desk/overview/levers", {"ids": "101"}, CTX)
    assert set(lv["levers"]) == {"101"}
    assert desk_routes.handle_post(root, "desk/ignore", {"id": "102"}, CTX)["ok"]
    assert desk_routes.handle_post(root, "desk/non-sales", {"id": "103", "reason": "brand"}, CTX)["ok"]


def test_a_fresh_status_file_is_named(tmp_path):
    root = _brand(tmp_path)
    _live(root, {"as_of": "2026-06-30T10:00:00+05:30", "campaigns": [
        {"id": "101", "name": "Rings - broad", "effective_status": "ACTIVE", "daily_budget": 6000, "objective": "OUTCOME_SALES", "spend_7d": 14000}],
        "adsets": [{"id": "201", "campaign_id": "101", "effective_status": "ACTIVE"}],
        "ads": [{"id": "301", "campaign_id": "101", "adset_id": "201", "effective_status": "ACTIVE"}]})
    o = desk.overview(root, warm=False)
    assert o["status_source"] == "meta_live" and o["status_as_of"].startswith("2026-06-30")
    assert _ids(o["campaigns"]["live"]) == ["101"] and o["campaigns"]["live"][0]["daily_budget"] == 6000


# ------------------------------------------------------------------ the safe test brand (read only)

TEST_BRAND = Path("C:/aib/brand-test")


@pytest.mark.skipif(not (TEST_BRAND / "warehouse.duckdb").exists(), reason="the safe test brand is not on this computer")
def test_smoke_on_the_test_brand():
    import duckdb
    t = time.perf_counter()
    try:
        o = desk.overview(TEST_BRAND, warm=False)
    except duckdb.IOException:
        pytest.skip("the test brand's warehouse is being written right now (a sync holds the lock)")
    took = time.perf_counter() - t
    live = o["campaigns"]["live"]
    if o["status_source"] == "meta_live":
        assert len(live) == 3 and len(o["campaigns"]["not_delivering"]) + o["campaigns"]["muted"] == 1
    assert all(len(r["trend"]) == 14 and r["stance"]["text"] for r in live)
    assert len(json.dumps(o, ensure_ascii=False).encode("utf-8")) < 15000
    assert took < 2.0, f"overview took {took:.2f} s cold"
