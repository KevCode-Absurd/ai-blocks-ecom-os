"""The one-time backfill of ad x day and campaign x placement x day, then the nightly top-up (core/connect/meta_mcp.py).

Synthetic brand: two campaigns, 1-20 Oct 2026, today 22 Oct. Nothing here touches the network.
"""

from __future__ import annotations

import json
import os
from datetime import date

import pandas as pd

from core.connect import landing, meta_mcp
from core.connect.mcp_capture import auto
from core.test.test_phase1_pipeline import tiny_brand

TODAY = date(2026, 10, 22)


def _ent(day, spend, **kw):
    return {"date_start": day, "date_stop": day, "amount_spent": {"value": str(spend), "unit": "INR"},
            "impressions": "10" if spend else "0", "omni_purchase": "1" if spend else None,
            "omni_purchase_values": {"value": "150", "unit": "INR"} if spend else None, **kw}


def _days(a="2026-10-01", b="2026-10-21"):
    return pd.date_range(a, b).strftime("%Y-%m-%d")


def _save(root, item, part, since, until, ents, **extra):
    inc = root / "meta" / "incoming"
    inc.mkdir(exist_ok=True)
    args = {"time_range": json.dumps({"since": since, "until": until}), **extra}
    (inc / f"{item}_p{part}.json").write_text(json.dumps({"plan_item": item, "input": args,
                                                          "result_raw": json.dumps({"ad_entities": json.dumps(ents)})}))


def _brand(tmp_path):
    root = tiny_brand(tmp_path / "brand-b")
    camp = landing.read(root / "meta" / "insights_campaign_daily.csv")
    extra = camp[camp.date_start == "2026-10-20"].assign(date_start="2026-10-21", date_stop="2026-10-21")
    pd.concat([camp, extra]).to_csv(root / "meta" / "insights_campaign_daily.csv", index=False)
    return root


def test_first_plan_is_one_call_per_month_by_spend_search(tmp_path):
    root = _brand(tmp_path)
    p = meta_mcp.plan(root, "act_1", today=TODAY)
    ads = [i for i in p["items"] if i["item"] == "ad_daily"]
    pl = [i for i in p["items"] if i["item"] == "placement_daily"]
    assert [i["window"] for i in ads] == [["2026-10-01", "2026-10-21"]] and len(pl) == 1
    for i in ads + pl:
        assert i["backfill"] and "object_ids" not in i["args"] and i["args"]["limit"] == meta_mcp.SEARCH_LIMIT
        assert i["args"]["filtering"][0]["field"] == "amount_spent"
    assert pl[0]["args"]["breakdowns"] == meta_mcp.PLACEMENT_BREAKDOWNS and pl[0]["args"]["level"] == "campaign"


def test_complete_month_is_marked_done_then_only_the_last_week_is_asked(tmp_path):
    root = _brand(tmp_path)
    ents = [_ent(d, 50, id=f"a{c}", name="x", campaign_id=c, adset_id=f"s{c}") for d in _days() for c in ("1", "2")]
    ents += [_ent(d, 0, id="pad", name="y", campaign_id="1", adset_id="s1") for d in _days()]  # search padding
    _save(root, "ad_daily", 1, "2026-10-01", "2026-10-21", ents)
    pls = [_ent(d, 25, id=c, name="c", publisher_platform=pp, platform_position="feed")
           for d in _days() for c in ("1", "2") for pp in ("facebook", "instagram")]
    _save(root, "placement_daily", 1, "2026-10-01", "2026-10-21", pls)
    s = meta_mcp.ingest(root)
    assert s["ad_daily"]["backfill_months_done"] == ["2026-10"] and s["placement_daily"]["backfill_months_done"] == ["2026-10"]
    assert "pad" not in set(landing.read(root / "meta" / "insights_ad_daily.csv").ad_id)  # zero padding never lands
    st = meta_mcp.backfill_status(root / "meta", TODAY)
    assert st["ad_daily"]["todo"] == [] and st["placement_daily"]["todo"] == []
    p = meta_mcp.plan(root, "act_1", today=TODAY)
    nightly = [i for i in p["items"] if i["item"] in ("ad_daily", "placement_daily")]
    assert [i["window"] for i in nightly] == [["2026-10-15", "2026-10-21"]] * 2 and not any(i["backfill"] for i in nightly)


def test_a_cut_short_month_is_not_done_and_is_asked_again(tmp_path):
    root = _brand(tmp_path)
    pls = [_ent(d, 50, id="1", name="c", publisher_platform="facebook", platform_position="feed") for d in _days()]
    _save(root, "placement_daily", 1, "2026-10-01", "2026-10-21", pls)  # campaign 2 missing: the answer was cut
    s = meta_mcp.ingest(root)
    assert s["placement_daily"]["backfill_months_done"] == [] and len(s["placement_daily"]["short_days"]) == 21
    p = meta_mcp.plan(root, "act_1", today=TODAY)
    assert [i["window"] for i in p["items"] if i["item"] == "placement_daily"] == [["2026-10-01", "2026-10-21"]]


def test_a_deleted_ad_is_accepted_after_one_fetch_alone(tmp_path):
    root = _brand(tmp_path)
    ents = [_ent(d, 50, id="a1", name="x", campaign_id="1", adset_id="s1") for d in _days()]
    ents += [_ent(d, 50 if d != "2026-10-07" else 0, id="a2", name="y", campaign_id="2", adset_id="s2") for d in _days()]
    _save(root, "ad_daily", 1, "2026-10-01", "2026-10-21", ents)
    s = meta_mcp.ingest(root)["ad_daily"]
    assert s["backfill_months_done"] == [] and s["ads_to_fetch_alone"] == 1
    st = json.loads((root / "meta" / ".sync_state.json").read_text())
    assert st["ad_daily_retry"] == {"a2": ["2026-10-07", "2026-10-07"]}
    alone = [i for i in meta_mcp.plan(root, "act_1", today=TODAY)["items"] if i["args"].get("object_ids") == ["a2"]]
    assert alone and alone[0]["window"] == ["2026-10-07", "2026-10-07"]
    _save(root, "ad_daily", 2, "2026-10-07", "2026-10-07", [_ent("2026-10-07", 0, id="a2", name="y", campaign_id="2",
                                                                adset_id="s2")], object_ids=["a2"])
    s = meta_mcp.ingest(root)["ad_daily"]
    assert s["accepted_short_days"] == ["2026-10-07"] and s["backfill_months_done"] == ["2026-10"]
    st = json.loads((root / "meta" / ".sync_state.json").read_text())
    assert st["ad_daily_retry"] == {} and "deleted" in st["accepted_short_ad_days"]["2026-10-07"]


def test_auto_capture_matches_saved_results_to_the_plan(tmp_path):
    root = _brand(tmp_path)
    plan = meta_mcp.plan(root, "act_1", today=TODAY)
    (root / "outputs" / "sync").mkdir(parents=True)
    (root / "outputs" / "sync" / "meta_mcp_plan.json").write_text(json.dumps(plan, default=str))
    saved = tmp_path / "tool-results"
    saved.mkdir()

    def put(name, ents, cursor=False, t=0):
        d = {"ad_entities": json.dumps(ents)} | ({"pagination": {"next_cursor": "x"}} if cursor else {})
        f = saved / f"mcp-ads_get_ad_entities-{name}.txt"
        f.write_text(json.dumps(d))
        os.utime(f, (1000 + t, 1000 + t))

    ad = lambda d: _ent(d, 50, id="a1", name="x", campaign_id="1", adset_id="s1")
    put("paged", [ad(d) for d in _days()], cursor=True, t=1)
    put("half1", [ad(d) for d in _days("2026-10-01", "2026-10-10")], t=2)
    put("half2", [ad(d) for d in _days("2026-10-11", "2026-10-21")], t=3)
    put("pl", [_ent(d, 50, id="1", name="c", publisher_platform="facebook", platform_position="feed") for d in _days()], t=4)
    out = {r["file"].split("-")[-1]: r for r in auto(root, saved)}
    assert "skipped" in out["paged.txt"]
    assert out["half1.txt"]["saved"] == "ad_daily_p1_20261001.json" and out["half2.txt"]["saved"] == "ad_daily_p1_20261011.json"
    assert out["pl.txt"]["saved"] == "placement_daily_p1.json"
    rec = json.loads((root / "meta" / "incoming" / "ad_daily_p1_20261011.json").read_text())
    assert json.loads(rec["input"]["time_range"]) == {"since": "2026-10-11", "until": "2026-10-21"}  # the real window


def test_adset_days_are_built_from_ad_days(tmp_path):
    from core.memory import models, warehouse
    con = warehouse.connect()
    warehouse.init_schema(con)
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("""CREATE TABLE raw.meta_ad_daily AS SELECT * FROM (VALUES
        ('2026-10-01','1','s1','a1','10','100','1','300','default'), ('2026-10-01','1','s1','a2','5','50','0',NULL,'default'),
        ('2026-10-01','2','s2','a3','7','70','1','200','default'))
        t(date_start, campaign_id, adset_id, ad_id, spend, impressions, purchases, purchase_value, attribution_setting)""")
    models.build_meta(con, {"meta_ad_daily"})
    got = con.execute("SELECT entity_id, spend, purchases, purchase_value, campaign_id FROM meta_daily_insights "
                      "WHERE level='adset' ORDER BY 1").fetchall()
    assert [(a, float(b), c, float(d)) for a, b, c, d, _ in got] == [("s1", 15.0, 1.0, 300.0), ("s2", 7.0, 1.0, 200.0)]
