"""Business goals (core/sim/goals.py) and the regression bench (core/sim/bench.py). Synthetic data, no network."""

from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd
import pytest
import yaml

from core.engine.drivers import Driver, analyse
from core.memory.warehouse import connect
from core.sim import bench, goals
from core.sim.run import Sim
from core.test.test_sim import ws as ws


# ---------------------------------------------------------------- goals: the rubric

def test_rank_weights_normalise_and_bad_goals_are_refused():
    g = goals.make(["revenue", "gross_profit", "roas"])
    assert g["weights"] == {"revenue": 0.6, "gross_profit": 0.3, "roas": 0.1}
    assert goals.make(["roas"], [5])["weights"] == {"roas": 1.0}
    assert goals.make(["revenue", "revenue", "orders"])["priority"] == ["revenue", "orders"]
    with pytest.raises(ValueError):
        goals.make(["clicks"])
    with pytest.raises(ValueError):
        goals.make(["revenue", "roas"], [1, -1])
    with pytest.raises(ValueError):
        goals.make(["revenue"], freed_budget="burn")


def test_moved_money_moves_revenue_and_profit_by_the_same_percent():
    base = {"spend": 1000.0, "revenue": 3000.0, "orders": 10.0}
    o = goals.outcome(base, 0, 300, 1, be=3.0)              # same spend, 10% more revenue
    assert o["pct"]["revenue"] == pytest.approx(10) and o["pct"]["gross_profit"] == pytest.approx(10)
    assert o["pct"]["roas"] == pytest.approx(10)
    cut = goals.outcome(base, -200, -300, -1, be=3.0)      # spend less, lose some revenue
    assert cut["pct"]["revenue"] < 0 < cut["pct"]["roas"]


def test_a_floor_rules_an_outcome_out_whatever_it_gains():
    base = {"spend": 1000.0, "revenue": 3000.0, "orders": 10.0}
    g = goals.make(["roas"], floors={"max_revenue_drop_pct": 5, "max_gross_profit_drop_pct": None})
    o = goals.outcome(base, -500, -600, -2, be=3.0)          # ROAS up a lot, revenue down 20%
    assert goals.breaks(g, o, 3.0) and goals.score(g, o, 3.0) == float("-inf")
    loose = goals.make(["roas"], floors={"max_revenue_drop_pct": None, "max_gross_profit_drop_pct": None})
    assert goals.score(loose, o, 3.0) > 0


# ---------------------------------------------------------------- goals on a replayed account

def test_each_goal_picks_what_it_rewards(ws):
    root, con = ws
    con.close()
    s = Sim(root)
    sp = goals.Space(s)
    rev = goals.evaluate(s, goals.make(["revenue"], floors={"max_gross_profit_drop_pct": None}), "2025-08-01", space=sp)
    roas = goals.evaluate(s, goals.make(["roas"], floors={"max_revenue_drop_pct": None, "max_gross_profit_drop_pct": None}),
                          "2025-08-01", space=sp)
    assert rev["now"]["freed_budget"] == "move"              # revenue keeps the money working
    assert roas["now"]["freed_budget"] == "cut"              # ROAS does not re-spend it
    assert roas["goal_line"]["roas"] > rev["goal_line"]["roas"]
    assert rev["goal_line"]["pct"]["revenue"] >= roas["goal_line"]["pct"]["revenue"]
    assert any(d["campaign"] == "Bad evergreen" for d in rev["decisions"])
    again = goals.evaluate(s, goals.make(["revenue"], floors={"max_gross_profit_drop_pct": None}), "2025-08-01")
    strip = lambda r: {k: v for k, v in r.items() if k != "ran_at"}
    assert strip(again) == strip(rev)                        # deterministic
    c = goals.compare(s, [goals.preset("revenue"), goals.preset("roas")], "2025-08-01", space=sp)
    assert [x["name"] for x in c["goals"]] == ["revenue", "roas"]
    assert "Goal test" in goals.report_md(rev, c) and "<table>" in goals.report_html(rev, c)


def test_setting_a_goal_writes_its_files_inside_the_ranges_and_logs_it(ws):
    root, con = ws
    con.close()
    s = Sim(root)
    g = goals.preset("revenue")
    ev = goals.evaluate(s, g, "2025-08-01")
    res = goals.adopt(root, g, ev, by="owner", why="growth quarter")
    doc = yaml.safe_load((root / "goal.yaml").read_text(encoding="utf-8"))
    assert doc["goal"]["priority"] == ["revenue", "gross_profit"] and doc["why"] == "growth quarter"
    t = yaml.safe_load((root / "tuning.yaml").read_text(encoding="utf-8"))
    assert 1.0 <= t["decisions"]["scale_headroom"] <= 2.0
    assert yaml.safe_load((root / "sim_rules.yaml").read_text(encoding="utf-8"))["money"]["count"] == res["freed_budget"]
    assert "Revenue" in (root / "knowledge" / "goal.md").read_text(encoding="utf-8")
    assert goals.load(root)["adopted"] and goals.load(root)["priority"][0] == "revenue"
    c = connect(root / "warehouse.duckdb", read_only=True)
    try:
        n = c.execute("SELECT count(*) FROM decision_ledger WHERE ticket_id = 'GOAL'").fetchone()[0]
    finally:
        c.close()
    assert n == 1


def test_tickets_rank_by_the_goal():
    month = {"revenue": 1_000_000, "gross_profit": 50_000}
    a = {"gp_at_stake_per_month": 20_000, "revenue_at_stake_per_month": 10_000}     # profit-heavy
    b = {"gp_at_stake_per_month": 2_000, "revenue_at_stake_per_month": 200_000}     # revenue-heavy
    rv, gp = goals.make(["revenue"]), goals.make(["gross_profit"])
    assert goals.ticket_points(b, rv, month) > goals.ticket_points(a, rv, month)
    assert goals.ticket_points(a, gp, month) > goals.ticket_points(b, gp, month)


# ---------------------------------------------------------------- the regression bench

def _synthetic(n=400, seed=3):
    rng = np.random.default_rng(seed)
    d = pd.DataFrame({"x1": rng.normal(0, 1, n), "noise": rng.normal(0, 1, n), "unit": np.arange(n) % 40,
                      "w": rng.uniform(1, 3, n)})
    d["gp"] = 5000 * d.x1 - 1000 + rng.normal(0, 2000, n)              # crosses zero: needs the linear scale
    d["roas"] = np.exp(0.3 * d.x1 + rng.normal(0, 0.2, n))
    return d


def test_linear_and_log_outcomes_report_r2_adjusted_and_held_out():
    d = _synthetic()
    lin = analyse(d, "gp", [Driver("x1", "num", "x1", step=1.0), Driver("noise", "num", "noise", step=1.0)],
                  weight="w", cluster="unit", reps=100, scale="linear")
    assert lin["status"] == "OK" and lin["rows"] == len(d)               # negative profit rows kept
    assert lin["r2_adj"] <= lin["r2"] and lin["r2_holdout"] is not None and lin["r2_holdout"] > 0.5
    m = {r["col"]: r for r in lin["multiple"]}
    assert m["x1"]["change"] == pytest.approx(5000, rel=0.1) and m["x1"]["firm"] and not m["noise"]["firm"]
    assert lin["share_of_explained"]["x1"] > 0.9
    lg = analyse(d, "roas", [Driver("x1", "num", "x1", step=1.0)], cluster="unit", reps=100)
    assert lg["multiple"][0]["times"] == pytest.approx(np.exp(0.3), rel=0.05) and "change" not in lg["multiple"][0]
    with pytest.raises(ValueError):
        analyse(d, "gp", [Driver("x1", "num")], scale="cube")


def test_tracking_reads_the_direction_from_the_regression(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "_ledger", lambda *a, **k: None)
    res = {"outcome_id": "cpa", "level": "campaign_week", "scale": "log", "r2": 0.3, "r2_holdout": 0.2,
           "period": {"from": "2026-01-01", "to": "2026-06-30"},
           "multiple": [{"col": "cpm", "driver": "CPM", "times": 1.2, "per": "doubling CPM", "share_of_explained": 0.6, "firm": True},
                        {"col": "ctr", "driver": "Click rate", "times": 0.8, "per": "doubling Click rate", "share_of_explained": 0.4, "firm": True}]}
    out = bench.track(tmp_path, res, ["cpm", "ctr"], by="owner")
    t = {x["driver"]: x for x in out["tracked"]}
    assert t["cpm"]["helps_when"] == "down" and t["ctr"]["helps_when"] == "up"    # cost per sale: lower is better
    assert (tmp_path / "knowledge" / "drivers.md").exists()
    bench.track(tmp_path, res, ["cpm"], by="owner", on=False)
    assert [x["driver"] for x in bench.tracked(tmp_path)] == ["ctr"]
    with pytest.raises(ValueError):
        bench.track(tmp_path, res, ["aov"], by="owner")


def test_bench_rows_and_the_identity_flag(ws):
    root, con = ws
    d = bench.rows(con, "campaign_week", 3.0)
    assert {"roas", "cpm", "ctr", "aov", "gross_profit", "role", "age_weeks"} <= set(d.columns)
    assert (d.spend >= bench.LEVELS["campaign_week"]["min_spend"]).all()
    with pytest.raises(ValueError):
        bench.run(root, "clicks", ["cpm"], con=con, be=3.0)
    with pytest.raises(ValueError):
        bench.run(root, "roas", [], con=con, be=3.0)
    assert {p["id"] for p in bench.presets()} >= {"roas_levers", "roas_funnel", "gross_profit"}
    assert all(c["identity"] == (c["id"] in bench.IDENTITY) for c in bench.catalog("campaign_week"))


# ---------------------------------------------------------------- video depth, monthly levels, Meta's rankings

def _monthly_db(tmp_path, n_sets=30, months=8, seed=5):
    """raw.meta_adset_monthly with a video curve where a better hook earns more clicks; half the ad sets are static."""
    import duckdb
    rng = np.random.default_rng(seed)
    rows = []
    for a in range(n_sets):
        video = a % 2 == 0
        for m in range(months):
            imp = 200_000.0
            hook = rng.uniform(0.05, 0.25) if video else 0.0
            ctr = 0.01 + 0.08 * hook + rng.normal(0, 0.002) if video else 0.02 + rng.normal(0, 0.002)
            clicks = imp * max(ctr, 0.002)
            s3 = imp * hook
            p25 = s3 * 0.6
            rows.append({"month": f"2026-{m + 1:02d}", "adset_id": f"as{a}", "adset_name": f"Set {a}", "campaign_id": "c1",
                         "campaign_name": "Prospecting", "spend": "20000", "impressions": str(imp), "frequency": "1.5",
                         "link_clicks": str(clicks), "outbound_clicks": str(clicks * 0.95),
                         "landing_page_views": str(clicks * 0.5), "add_to_cart": str(clicks * 0.05),
                         "initiate_checkout": str(clicks * 0.02), "purchases": str(clicks * 0.01),
                         "purchase_value": str(clicks * 0.01 * 3000), "video_3s_plays": str(s3) if video else "",
                         "video_plays": str(s3 * 2) if video else "", "thruplays": str(s3 * 0.2) if video else "",
                         "video_p25": str(p25) if video else "", "video_p50": str(p25 * 0.5) if video else "",
                         "video_p75": str(p25 * 0.3) if video else "", "video_p100": str(p25 * 0.15) if video else "",
                         "video_avg_watch_time_s": "3.1" if video else ""})
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    con.execute("CREATE SCHEMA raw")
    con.register("df", pd.DataFrame(rows))
    con.execute("CREATE TABLE raw.meta_adset_monthly AS SELECT * FROM df")
    return con


def test_monthly_video_levels_read_among_video_ads(tmp_path):
    con = _monthly_db(tmp_path)
    d = bench.rows(con, "adset_month", 3.0)
    assert len(d) == 240 and {"hook_rate", "keep50", "finish_rate", "view25_rate", "outbound_ctr", "is_video"} <= set(d.columns)
    vid = d[d.is_video.astype(bool)]
    assert vid.hook_rate.notna().all() and d[~d.is_video.astype(bool)].hook_rate.isna().all()
    assert vid.keep50.round(3).eq(0.5).all() and vid.finish_rate.round(3).eq(0.15).all()
    r = bench.run(tmp_path, "ctr", ["hook_rate", "frequency"], "adset_month", con=con, be=3.0, reps=80)
    assert r["status"] == "OK" and r["subset"]["label"] == "video ads only" and r["subset"]["rows"] == 120
    hk = next(m for m in r["multiple"] if m["col"] == "hook_rate")
    assert hk["times"] > 1 and hk["firm"]                       # a better hook earns more clicks
    assert "unseen" not in r["headline"] or "ad sets" in r["headline"]
    assert {c["id"] for c in bench.catalog("ad_month")} >= {"view25_rate", "keep50", "finish_rate", "avg_watch_s"}
    assert "hook_rate" not in {c["id"] for c in bench.catalog("ad_month")}   # Meta has no 3-second plays per ad
    con.close()


def test_ranking_snapshots_fold_and_read(tmp_path, monkeypatch):
    import duckdb
    from core.connect import meta_mcp
    import core.sim.run as simrun
    ents = [{"id": "a1", "name": "Hero video", "amount_spent": {"value": "9000", "unit": "INR"}, "impressions": "300000",
             "quality_ranking": "AVERAGE", "engagement_rate_ranking": "ABOVE_AVERAGE", "conversion_rate_ranking": "BELOW_AVERAGE_20"},
            {"id": "a2", "name": "Catalogue", "amount_spent": {"value": "11000", "unit": "INR"}, "impressions": "400000",
             "quality_ranking": "ABOVE_AVERAGE", "engagement_rate_ranking": "UNKNOWN", "conversion_rate_ranking": "AVERAGE"}]
    raw = {"plan_item": "ad_rankings", "input": {"time_range": '{"since": "2026-11-19", "until": "2026-11-25"}'},
           "result_raw": json.dumps({"ad_entities": json.dumps(ents)})}
    rows_ = meta_mcp.ranking_rows(raw)
    assert [r["snapshot_date"] for r in rows_] == ["2026-11-25"] * 2 and rows_[0]["spend"] == "9000"
    plan = meta_mcp.plan(tmp_path, "act_1", today=date(2026, 11, 26), include_ad_daily=False)
    it = next(i for i in plan["items"] if i["item"] == "ad_rankings")
    assert json.loads(it["args"]["time_range"]) == {"since": "2026-11-19", "until": "2026-11-25"}
    assert set(it["args"]["fields"]) >= {"quality_ranking", "engagement_rate_ranking", "conversion_rate_ranking"}
    con = duckdb.connect(str(tmp_path / "warehouse.duckdb"))
    con.execute("CREATE SCHEMA raw")
    con.register("r", pd.DataFrame(rows_))
    con.execute("CREATE TABLE raw.meta_ad_rankings AS SELECT * FROM r")
    con.register("m", pd.DataFrame([{"level": "ad", "entity_id": "a1", "date": "2026-11-20", "spend": 9000.0, "impressions": 3e5,
                                     "link_clicks": 3000.0, "landing_page_views": 1500.0, "purchases": 0.0, "purchase_value": None},
                                    {"level": "ad", "entity_id": "a2", "date": "2026-11-21", "spend": 11000.0, "impressions": 4e5,
                                     "link_clicks": 6000.0, "landing_page_views": 4000.0, "purchases": 12.0, "purchase_value": 36000.0}]))
    con.execute("CREATE TABLE main.meta_daily_insights AS SELECT * FROM m")
    con.close()
    monkeypatch.setattr(simrun, "breakeven", lambda root: 3.0)
    rk = bench.rankings(tmp_path)
    assert rk["status"] == "OK" and rk["snapshot"] == "2026-11-25"
    assert [f["ad"] for f in rk["flags"]] == ["Hero video"] and rk["flags"][0]["orders_7d"] == 0
    conv = {b["band"]: b for b in rk["by"]["conversion_rate_ranking"]["bands"]}
    assert conv["AVERAGE"]["roas"] == pytest.approx(36000 / 11000, rel=1e-3) and conv["BELOW_AVERAGE_20"]["roas"] == 0
