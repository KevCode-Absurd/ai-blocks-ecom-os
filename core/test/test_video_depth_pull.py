"""How far video plays got (plays that reached 25/50/75/100% of the video) at ad-day level: the full Graph puller asks
for them and writes them, the warehouse keeps them in meta_daily_insights, and an older warehouse or landing file
without them keeps working (blank / NULL, never 0)."""

from __future__ import annotations

import csv
import re
from datetime import date

import duckdb

from core.connect import meta_pull as mp
from core.memory import models, warehouse

DEPTH = ["video_p25", "video_p50", "video_p75", "video_p100"]


def _graph_row(**over):
    row = {"date_start": "2026-12-01", "date_stop": "2026-12-01", "spend": "100", "impressions": "1000",
           "campaign_id": "1", "campaign_name": "C", "adset_id": "s1", "adset_name": "S", "ad_id": "a1", "ad_name": "A",
           "actions": [{"action_type": "video_view", "value": "300"}],
           "video_play_actions": [{"action_type": "video_view", "value": "500"}]}
    return {**row, **over}


def test_the_graph_puller_asks_for_depth_on_ad_days_and_writes_it(tmp_path):
    asked = {}
    rows = [_graph_row(**{f"video_p{p}_watched_actions": [{"action_type": "video_view", "value": str(v)}]
                          for p, v in ((25, 200), (50, 120), (75, 60), (100, 30))}),
            _graph_row(ad_id="a2", ad_name="Still")]        # an image ad: Meta sends no depth lists

    puller = object.__new__(mp.MetaPuller)
    puller.meta, puller.since, puller.until = tmp_path, date(2026, 12, 1), date(2026, 12, 1)

    def fake(level, fields, *a, **k):
        asked[level] = list(fields)
        return rows
    puller._insights = fake
    assert puller._step_daily("ad") == 2
    assert {f"video_p{p}_watched_actions" for p in (25, 50, 75, 100)} <= set(asked["ad"])
    head = mp.HEADERS["insights_ad_daily.csv"]
    assert all(c in head for c in DEPTH)
    with (tmp_path / "insights_ad_daily.csv").open(encoding="utf-8", newline="") as f:
        got = {r["ad_id"]: r for r in csv.DictReader(f)}
    assert [got["a1"][c] for c in DEPTH] == ["200", "120", "60", "30"]
    assert [got["a2"][c] for c in DEPTH] == ["", "", "", ""]
    # campaign days are untouched
    puller._step_daily("campaign")
    assert not any("_watched_actions" in f and f.startswith("video_p") for f in asked["campaign"])


def _old_daily_ddl() -> str:
    """meta_daily_insights as it was before the depth columns."""
    return re.sub(r"\s*-- how far.*?video_p100\s+BIGINT,", "", warehouse.DDL["meta_daily_insights"], flags=re.S)


def test_an_existing_warehouse_gains_the_columns_in_place():
    con = duckdb.connect()
    con.execute(_old_daily_ddl())
    con.execute("INSERT INTO meta_daily_insights (date, level, entity_id, spend) VALUES ('2026-12-01', 'ad', 'a1', 10)")
    assert "video_p75" not in warehouse._cols(con, "meta_daily_insights")
    warehouse.init_schema(con)
    assert warehouse._cols(con, "meta_daily_insights")[-4:] == DEPTH
    # the history is kept (a hands-free build only rewrites its own days), the new columns are empty, not 0
    assert con.execute("SELECT count(*), count(video_p75) FROM meta_daily_insights").fetchone() == (1, 0)
    warehouse.init_schema(con)       # again: nothing to do
    assert con.execute("SELECT count(*) FROM meta_daily_insights").fetchone()[0] == 1


def _raw(con, depth: bool):
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("DROP TABLE IF EXISTS raw.meta_ad_daily")
    extra = ", video_p25, video_p50, video_p75, video_p100" if depth else ""
    vals = [("'2026-12-01','1','s1','a1','10','100'", "'40','20','10','5'"),
            ("'2026-12-01','1','s1','a2','5','50'", "'10','6','3','1'"),
            ("'2026-12-01','1','s1','a3','5','50'", "'','','',''")]   # a row from before depth was asked for
    body = ", ".join(f"({v}{', ' + d if depth else ''})" for v, d in vals)
    con.execute(f"""CREATE TABLE raw.meta_ad_daily AS SELECT * FROM (VALUES {body})
                    t(date_start, campaign_id, adset_id, ad_id, spend, impressions{extra})""")


def test_the_loader_carries_depth_and_old_files_load_as_null():
    con = warehouse.connect()
    warehouse.init_schema(con)
    _raw(con, depth=False)
    models.build_meta(con, {"meta_ad_daily"})
    assert con.execute("SELECT count(*), count(video_p25), count(video_p100) FROM meta_daily_insights").fetchone() == (4, 0, 0)

    _raw(con, depth=True)
    models.build_meta(con, {"meta_ad_daily"})
    ads = dict(con.execute("SELECT entity_id, video_p75 FROM meta_daily_insights WHERE level='ad'").fetchall())
    assert ads == {"a1": 10, "a2": 3, "a3": None}
    # ad sets are the sum of their ads' days; depth counts add up like plays do
    assert con.execute("SELECT video_p25, video_p100 FROM meta_daily_insights WHERE level='adset'").fetchone() == (50, 6)
    # and a hands-free build of a few days writes the same columns
    n = models.build_meta_days(con, {"meta_ad_daily"}, "2026-12-01", "2026-12-01")
    assert n == 4 and con.execute("SELECT sum(video_p50) FROM meta_daily_insights WHERE level='ad'").fetchone()[0] == 26
