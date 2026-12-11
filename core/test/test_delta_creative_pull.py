"""Delta-only Meta pulls (PRD 21 T6; core/connect/meta_mcp.py, core/connect/meta_api_runner.py, core/alwayson/autosync.py):
the numbers are yesterday + today only, creatives are fetched only for ids never seen, ad days carry 3-second plays for
the hook rate, one model call per pull on the connector route, and new creative ids reach the coherence check.
Synthetic brands in tmp_path, fake runners: no network, no model, no Meta."""

from __future__ import annotations

import json
import sys
import types
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from core.alwayson import autosync
from core.connect import meta_api_runner, meta_mcp, meta_structure
from core.connect.meta_pull import HEADERS
from core.test.test_autosync_window import TODAY, Fake, T, Y, _brand as tiny, apply_quiet


@pytest.fixture
def quiet(monkeypatch):
    apply_quiet(monkeypatch)

D = date(2026, 12, 1)


def _csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{c: r.get(c, "") for c in cols} for r in rows], columns=cols).to_csv(path, index=False)


def _creative_brand(tmp_path: Path, warehouse_ids: tuple[str, ...] = ()) -> Path:
    """Three recent ads: 30 on creative 900 (held in creatives.csv), 31 on 901 and 32 on 902 (not held)."""
    root = tmp_path / "brand-c"
    meta = root / "meta"
    from core.connect.meta_pull import structure_headers
    h = structure_headers(date(2023, 10, 20), date(2026, 11, 19))
    _csv(meta / "ads.csv", h["ads.csv"], [{"ad_id": a, "ad_name": f"A{a}", "adset_id": "20", "campaign_id": "10", "creative_id": c,
                                           "status": "ACTIVE"} for a, c in (("30", "900"), ("31", "901"), ("32", "902"))])
    _csv(meta / "creatives.csv", HEADERS["creatives.csv"], [{"ad_id": "30", "creative_id": "900", "format": "single_image",
                                                             "image_hash": "h900"}])
    _csv(meta / "insights_ad_daily.csv", ["date_start", "date_stop", "month", "campaign_id", "adset_id", "ad_id", "spend"],
         [{"date_start": "2026-11-29", "campaign_id": "10", "adset_id": "20", "ad_id": a, "spend": "10"} for a in ("30", "31", "32")])
    if warehouse_ids:
        con = duckdb.connect(str(root / "warehouse.duckdb"))
        con.execute("CREATE TABLE main.meta_creatives (ad_id VARCHAR, creative_id VARCHAR)")
        for i in warehouse_ids:
            con.execute("INSERT INTO main.meta_creatives VALUES ('x', ?)", [i])
        con.close()
    return root


def _asked_creatives(items: list[dict]) -> set[str]:
    return {str(c) for i in items if i["item"] == "creatives" for c in i["args"]["creative_ids"]}


# ------------------------------------------------------------------ creatives: only ids never seen

def test_known_creative_ids_are_never_fetched_again(tmp_path):
    root = _creative_brand(tmp_path)
    assert _asked_creatives(meta_mcp.media_plan(root, "act_1", D, backfill=False)["items"]) == {"901", "902"}


def test_creative_ids_already_in_the_warehouse_are_skipped_too(tmp_path):
    root = _creative_brand(tmp_path, warehouse_ids=("901",))
    assert meta_mcp.held_creative_ids(root) == {"900", "901"}
    assert _asked_creatives(meta_mcp.media_plan(root, "act_1", D, backfill=False)["items"]) == {"902"}
    root2 = _creative_brand(tmp_path / "all", warehouse_ids=("901", "902"))
    assert not _asked_creatives(meta_mcp.media_plan(root2, "act_1", D, backfill=False)["items"])


def test_drop_known_creatives_trims_a_mixed_call_and_drops_an_all_known_one(tmp_path):
    root = _creative_brand(tmp_path)
    items = [{"item": "creatives", "part": 1, "args": {"creative_ids": ["900", "901"]}, "why": "x"},
             {"item": "creatives", "part": 2, "args": {"creative_ids": ["900"]}, "why": "x"},
             {"item": "media_images", "part": 1, "args": {"hashes": ["h1"]}, "why": "x"}]
    out = meta_mcp.drop_known_creatives(root, items)
    assert [i["item"] for i in out] == ["creatives", "media_images"] and out[0]["args"]["creative_ids"] == ["901"]


def test_ingest_reports_only_the_creative_ids_it_stored_for_the_first_time(tmp_path, monkeypatch):
    root = _creative_brand(tmp_path)
    monkeypatch.setattr(meta_structure, "ingest_creatives", lambda *a, **k: {"creatives": 2})
    inc = root / "meta" / "incoming"
    inc.mkdir(parents=True)
    raw = {"plan_item": "creatives", "input": {"creative_ids": ["900", "901"]},
           "result_raw": json.dumps({"ad_creatives": [{"id": "900", "body": "old"}, {"id": "901", "body": "new"}]})}
    (inc / "creatives_p1.json").write_text(json.dumps(raw), encoding="utf-8")
    stats = meta_mcp.ingest(root, today=D)
    assert stats["new_creative_ids"] == ["901"]


# ------------------------------------------------------------------ numbers: yesterday + today, with 3-second plays

def test_nightly_window_asks_yesterday_only_and_ad_days_carry_the_3_second_cost(tmp_path):
    root = tiny(tmp_path)
    p = meta_mcp.window_plan(root, "act_1", TODAY, yesterday=True, ad_rows="yesterday")
    acc = next(i for i in p["items"] if i["item"] == "account_daily")
    assert acc["window"] == [Y, T]
    assert not any(i.get("backfill") for i in p["items"])
    assert "cost_per_video_view" in meta_mcp.FIELDS_BY_LEVEL["ad"]
    for i in p["items"]:
        if i["item"] in ("ad_daily", "placement_daily"):
            assert i["window"][1] <= Y
    q = meta_mcp.window_plan(root, "act_1", TODAY, ad_rows="today", max_days=2, include_structure=False)
    for i in q["items"]:
        if i["item"] in ("account_daily", "campaign_daily", "ad_daily"):
            assert i["window"][0] >= Y, i


def test_ad_days_get_3_second_plays_from_the_cost_per_play():
    raw = {"plan_item": "ad_daily", "input": {"time_range": json.dumps({"since": Y, "until": Y})},
           "result_raw": json.dumps({"ad_entities": [{"date_start": Y, "id": "a1", "name": "Reel", "campaign_id": "1", "adset_id": "2",
                                                      "amount_spent": {"value": "500"}, "impressions": "10000",
                                                      "video_thruplay_watched_actions": "300", "cost_per_video_view": "0.25"}]})}
    row = meta_mcp.insight_rows("ad_daily", raw)[0]
    assert row["video_3s_plays"] == "2000" and row["thruplays"] == "300"
    # the exact count wins when the route has it
    raw2 = json.loads(json.dumps(raw))
    ents = json.loads(raw2["result_raw"])
    ents["ad_entities"][0]["3_second_video_plays"] = "2100"
    raw2["result_raw"] = json.dumps(ents)
    assert meta_mcp.insight_rows("ad_daily", raw2)[0]["video_3s_plays"] == "2100"


def test_token_route_sends_the_exact_3_second_count_on_ad_days():
    row = {"date_start": Y, "date_stop": Y, "ad_id": "a1", "ad_name": "Reel", "spend": "500",
           "actions": [{"action_type": "video_view", "value": "2100"}, {"action_type": "link_click", "value": "40"}],
           "cost_per_action_type": [{"action_type": "video_view", "value": "0.24"}]}
    e = meta_api_runner.insight_entity("ad", meta_mcp.FIELDS_BY_LEVEL["ad"], [], row, "INR")
    assert e["3_second_video_plays"] == "2100" and e["cost_per_video_view"] == "0.24"
    assert "cost_per_action_type" in meta_api_runner.insight_fields("ad", meta_mcp.FIELDS_BY_LEVEL["ad"])
    camp = meta_api_runner.insight_entity("campaign", meta_mcp.FIELDS_BY_LEVEL["campaign"], [], {**row, "campaign_id": "1"}, "INR")
    assert camp["3_second_video_plays"] == "2100"


# ------------------------------------------------------------------ one model call per pull; the coherence hook

def test_nightly_on_the_connector_route_makes_one_model_call(tmp_path, quiet, monkeypatch):
    from core.connect import sync as S
    root = tiny(tmp_path)
    monkeypatch.setattr(meta_structure, "new_structure_ids", lambda *a, **k: {"campaign": [], "adset": [], "ad": ["77"]})
    monkeypatch.setattr(S, "nightly_close", lambda *a, **k: {"days": [Y, Y], "loaded": {}})
    monkeypatch.setattr(autosync, "_value_rules", lambda root: {"skipped": "test"})
    fake = Fake()
    r = autosync.run(root, "nightly", today=TODAY, runner=fake)
    assert len(fake.asked) == 1, [len(x) for x in fake.asked]
    assert r["media"]["deferred"] == "next pull"
    assert autosync.uses_model(fake) and not autosync.uses_model(meta_api_runner.GraphRunner.__new__(meta_api_runner.GraphRunner))


def test_new_creative_ids_reach_the_coherence_check(tmp_path, monkeypatch):
    import core.engine as eng
    seen = {}
    fake = types.ModuleType("core.engine.coherence")
    fake.check_new = lambda root, ids: seen.setdefault("ids", ids) and {"checked": len(ids)}
    monkeypatch.setitem(sys.modules, "core.engine.coherence", fake)
    monkeypatch.setattr(eng, "coherence", fake, raising=False)
    r = autosync.check_new_creatives(tmp_path, ["901", "902", "901"])
    assert seen["ids"] == ["901", "902"] and r["ok"] and r["result"] == {"checked": 2}
    fake.check_new = lambda root, ids: (_ for _ in ()).throw(RuntimeError("model down"))
    r = autosync.check_new_creatives(tmp_path, ["903"])
    assert r["ok"] is False and "model down" in r["error"]                 # a failing check never fails the pull
    del fake.check_new
    assert "not available" in autosync.check_new_creatives(tmp_path, ["903"])["skipped"]
    assert autosync.check_new_creatives(tmp_path, [])["skipped"] == "no new creatives"


def test_a_pull_that_stores_new_creatives_runs_the_check_once(tmp_path, quiet, monkeypatch):
    from core.connect import sync as S
    root = tiny(tmp_path)
    calls = []
    monkeypatch.setattr(autosync, "check_new_creatives", lambda r, ids: calls.append(list(ids)) or {"ok": True})
    real = meta_mcp.ingest

    def ingest(brand_root, **k):
        out = real(brand_root, **k) or {}
        return {**out, "new_creative_ids": ["950"], "touched": out.get("touched", {})}
    monkeypatch.setattr(meta_mcp, "ingest", ingest)
    monkeypatch.setattr(S, "fold_window", lambda *a, **k: {"days": [Y, T]})
    r = autosync.run(root, "quick", today=TODAY, runner=Fake())
    assert calls == [["950"]] and r["coherence_new"] == {"ok": True}
