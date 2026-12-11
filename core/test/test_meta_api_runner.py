"""The token route answers the connector's own plan items from the Graph API (core/connect/meta_api_runner.py), in the
connector's own format, so ingest and every parser downstream run unchanged. A fake Graph server; no network."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from core.alwayson import autosync
from core.connect import meta_api_runner as R
from core.connect import meta_mcp
from core.connect import meta_pull as mp
from core.test.test_autosync_window import TODAY, T, Y, _brand, _meta_days, apply_quiet
from core.connect.dlt_sources import load
from core.memory import models


@pytest.fixture
def quiet(monkeypatch):
    apply_quiet(monkeypatch)

READ_ONLY = {"data": [{"permission": "ads_read", "status": "granted"}]}


class Graph:
    """A tiny graph.facebook.com: each route is (path suffix, test on params) -> body. Records every call."""

    def __init__(self, routes=None, scopes=READ_ONLY):
        self.routes = list(routes or [])
        self.calls: list[tuple[str, str, dict]] = []
        self.scopes = scopes

    def __call__(self, method, url, params, headers):
        assert method == "GET" and headers["Authorization"].startswith("Bearer ")
        path = urllib.parse.urlparse(url).path.split("/", 2)[-1]
        self.calls.append((method, path, dict(params)))
        if path == "me/permissions":
            return mp.Response(200, {}, self.scopes)
        if path == "debug_token":
            return mp.Response(200, {}, {"data": {"is_valid": True, "scopes": [p["permission"] for p in self.scopes["data"]],
                                                  "expires_at": 0}})
        if path.startswith("act_") and "/" not in path:
            return mp.Response(200, {}, {"currency": "INR", "timezone_name": "Asia/Kolkata", "timezone_offset_hours_utc": 5.5})
        for suffix, test, body in self.routes:
            if path.endswith(suffix) and test(params):
                return mp.Response(200, {}, body(params) if callable(body) else body)
        return mp.Response(200, {}, {"data": []})

    def asked(self, suffix):
        return [p for _, path, p in self.calls if path.endswith(suffix)]


def _runner(graph):
    return R.GraphRunner("tok", "act_1", transport=graph, sleep=lambda s: None)


def _raw(item, args, text):
    return {"plan_item": item, "input": args, "result_raw": text}


# ------------------------------------------------------------------ insights, field for field

AD_ROW = {"date_start": "2026-12-09", "date_stop": "2026-12-09", "spend": "10859.2", "impressions": "595179", "reach": "403551",
          "frequency": "1.474854", "inline_link_clicks": "8700",
          "actions": [{"action_type": "link_click", "value": "8689"}, {"action_type": "omni_landing_page_view", "value": "2041"},
                      {"action_type": "omni_add_to_cart", "value": "9"}, {"action_type": "omni_initiated_checkout", "value": "2"}],
          "video_play_actions": [{"action_type": "video_view", "value": "69"}],
          "video_avg_time_watched_actions": [{"action_type": "video_view", "value": "2"}],
          "attribution_setting": "1d_view_7d_click_1d_ev", "ad_id": "120247685368870138", "ad_name": "Nosepin",
          "campaign_id": "120246857048750138", "adset_id": "120246857048870138"}
# what the Meta connector returned for the same ad and day (clients/<brand>/meta/raw/mcp_sync/latest/ad_daily_p1.json)
AD_MCP = {"date_start": "2026-12-09", "date_stop": "2026-12-09", "amount_spent": {"value": "10859.2", "unit": "INR"},
          "impressions": "595179", "reach": "403551", "frequency": "1.474854", "link_click": "8689",
          "omni_landing_page_view": "2041", "omni_add_to_cart": "9", "omni_initiated_checkout": "2", "omni_purchase": None,
          "omni_purchase_values": None, "video_thruplay_watched_actions": None, "video_play_actions": "69",
          "video_avg_time_watched_actions": "2", "attribution_setting": "1d_view_7d_click_1d_ev", "id": "120247685368870138",
          "name": "Nosepin", "campaign_id": "120246857048750138", "adset_id": "120246857048870138"}


def test_an_ad_day_comes_back_exactly_as_the_connector_sends_it():
    fields = ["amount_spent", "impressions", "reach", "frequency", "link_click", "omni_landing_page_view", "omni_add_to_cart",
              "omni_initiated_checkout", "omni_purchase", "omni_purchase_values", "video_thruplay_watched_actions",
              "video_play_actions", "video_avg_time_watched_actions", "id", "name", "campaign_id", "adset_id", "attribution_setting"]
    args = {"ad_account_id": "1", "level": "ad", "time_increment": "1",
            "time_range": json.dumps({"since": "2026-12-09", "until": "2026-12-09"}), "fields": fields,
            "filtering": [{"field": "amount_spent", "operator": "GREATER_THAN", "value": ["0"]}], "limit": 20000}
    g = Graph([("insights", lambda p: True, {"data": [AD_ROW]})])
    r = _runner(g).run_pull([{"item": "ad_daily", "part": 1, "tool": "ads_get_ad_entities", "args": args}])
    assert r["ok"] and r["cost_usd"] == 0 and not r["error"], r
    body = json.loads(r["results"][0]["text"])
    assert body["ad_entities"] == [AD_MCP]
    asked = g.asked("insights")[0]
    assert asked["level"] == "ad" and json.loads(asked["filtering"]) == [{"field": "spend", "operator": "GREATER_THAN", "value": ["0"]}]
    assert {"spend", "actions", "action_values", "ad_id", "ad_name"} <= set(asked["fields"].split(","))
    # and the landing rows are the ones the connector's answer gives
    mine = meta_mcp.insight_rows("ad_daily", _raw("ad_daily", args, r["results"][0]["text"]))
    theirs = meta_mcp.insight_rows("ad_daily", _raw("ad_daily", args, json.dumps({"ad_entities": json.dumps([AD_MCP])})))
    assert mine == theirs and mine[0]["spend"] == "10859.2"


def test_video_depth_lands_on_both_routes_and_stays_blank_when_meta_sends_none():
    """Plays that reached 25/50/75/100% of the video: asked on every ad-day pull, read from Graph's action lists or the
    connector's flat numbers into the same landing columns. An ad Meta sent none for keeps them blank, never 0."""
    fields = meta_mcp.FIELDS_BY_LEVEL["ad"]
    assert set(meta_mcp.VIDEO_DEPTH_FIELDS) <= set(fields)
    assert set(meta_mcp.VIDEO_DEPTH_FIELDS) <= set(R.insight_fields("ad", fields))
    args = {"ad_account_id": "1", "level": "ad", "time_increment": "1",
            "time_range": json.dumps({"since": "2026-12-09", "until": "2026-12-09"}), "fields": fields, "limit": 20000}
    video = {**AD_ROW, **{f"video_p{p}_watched_actions": [{"action_type": "video_view", "value": str(v)}]
                          for p, v in ((25, 40), (50, 22), (75, 11), (100, 5))}}
    still = {**AD_ROW, "ad_id": "2", "ad_name": "Still image"}
    g = Graph([("insights", lambda p: True, {"data": [video, still]})])
    r = _runner(g).run_pull([{"item": "ad_daily", "part": 1, "tool": "ads_get_ad_entities", "args": args}])
    assert r["ok"], r
    assert {"video_p25_watched_actions", "video_p75_watched_actions"} <= set(g.asked("insights")[0]["fields"].split(","))
    ents = json.loads(r["results"][0]["text"])["ad_entities"]
    assert ents[0]["video_p75_watched_actions"] == "11" and ents[1]["video_p75_watched_actions"] is None
    rows = meta_mcp.insight_rows("ad_daily", _raw("ad_daily", args, r["results"][0]["text"]))
    assert [rows[0][c] for c in meta_mcp.VIDEO_DEPTH_COLS] == ["40", "22", "11", "5"]
    assert [rows[1][c] for c in meta_mcp.VIDEO_DEPTH_COLS] == ["", "", "", ""]
    # the connector's own answer (flat numbers, a missing field) lands the same way
    mcp = {**AD_MCP, "video_p25_watched_actions": "40", "video_p50_watched_actions": "22", "video_p75_watched_actions": "11",
           "video_p100_watched_actions": "5"}
    theirs = meta_mcp.insight_rows("ad_daily", _raw("ad_daily", args, json.dumps({"ad_entities": [mcp, AD_MCP]})))
    assert [theirs[0][c] for c in meta_mcp.VIDEO_DEPTH_COLS] == ["40", "22", "11", "5"]
    assert [theirs[1][c] for c in meta_mcp.VIDEO_DEPTH_COLS] == ["", "", "", ""]


def test_purchases_and_value_come_from_the_omni_action():
    row = {"date_start": T, "date_stop": T, "spend": "100", "account_id": "1", "account_name": "A",
           "actions": [{"action_type": "omni_purchase", "value": "3"}, {"action_type": "offsite_conversion.fb_pixel_purchase", "value": "2"}],
           "action_values": [{"action_type": "omni_purchase", "value": "4500.5"}]}
    e = R.insight_entity("ad_account", ["amount_spent", "omni_purchase", "omni_purchase_values", "3_second_video_plays"], [], row, "INR")
    assert e == {"date_start": T, "date_stop": T, "amount_spent": {"value": "100", "unit": "INR"}, "omni_purchase": "3",
                 "omni_purchase_values": "4500.5", "3_second_video_plays": None}


def test_breakdowns_rankings_and_retries_by_id():
    g = Graph([("insights", lambda p: True, {"data": [{"spend": "5", "publisher_platform": "instagram",
                                                       "platform_position": "reels", "ad_id": "9", "ad_name": "x",
                                                       "quality_ranking": "ABOVE_AVERAGE"}]})])
    run = _runner(g)
    body = run.answer("ads_get_ad_entities", {"ad_account_id": "1", "level": "ad", "time_range": {"since": Y, "until": Y},
                                              "breakdowns": ["publisher_platform", "platform_position"], "object_ids": ["9", "10"],
                                              "sort": "amount_spent_descending",
                                              "fields": ["amount_spent", "id", "name", "quality_ranking"]})
    e = body["ad_entities"][0]
    assert e["publisher_platform"] == "instagram" and e["platform_position"] == "reels" and e["id"] == "9"
    assert e["quality_ranking"] == "ABOVE_AVERAGE"
    p = g.asked("insights")[0]
    assert p["breakdowns"] == "publisher_platform,platform_position" and p["sort"] == "spend_descending"
    assert json.loads(p["filtering"]) == [{"field": "ad.id", "operator": "IN", "value": ["9", "10"]}]


def test_an_unknown_field_is_dropped_and_the_call_asked_again():
    def answer(p):
        if "quality_ranking" in p["fields"]:
            return {"error": {"code": 100, "message": "(#100) quality_ranking is not valid for fields param"}}
        return {"data": [{"spend": "1", "ad_id": "9"}]}
    g = Graph()
    g.routes = [("insights", lambda p: True, answer)]

    def transport(method, url, params, headers):
        resp = Graph.__call__(g, method, url, params, headers)
        if isinstance(resp.body, dict) and "error" in resp.body:
            return mp.Response(400, {}, resp.body)
        return resp
    run = R.GraphRunner("tok", "1", transport=transport, sleep=lambda s: None)
    body = run.answer("ads_get_ad_entities", {"ad_account_id": "1", "level": "ad", "time_range": {"since": Y, "until": Y},
                                              "fields": ["amount_spent", "id", "quality_ranking"]})
    assert body["ad_entities"][0]["id"] == "9" and body["ad_entities"][0]["quality_ranking"] is None


def test_a_token_that_can_write_is_refused_before_any_read():
    g = Graph(scopes={"data": [{"permission": "ads_read", "status": "granted"},
                               {"permission": "ads_management", "status": "granted"}]})
    r = _runner(g).run_pull([{"item": "account_daily", "tool": "ads_get_ad_entities", "args": {"level": "ad_account"}}])
    assert not r["ok"] and r["error"].startswith("token refused") and not g.asked("insights")


def test_a_write_tool_is_never_answered():
    r = _runner(Graph()).run_pull([{"item": "x", "tool": "ads_update_entity", "args": {}}])
    assert not r["results"] and "not a read" in r["error"]


# ------------------------------------------------------------------ live status, structure, creatives, media, activity

def test_live_status_reads_what_is_on_with_its_7_day_spend(tmp_path):
    items = meta_mcp.live_status_items("act_1")
    rows = {"campaigns": [{"id": "1", "name": "C", "status": "ACTIVE", "effective_status": "ACTIVE",
                           "insights": {"data": [{"spend": "700"}]}}],
            "adsets": [{"id": "2", "name": "S", "status": "ACTIVE", "effective_status": "ACTIVE", "campaign": {"name": "C"},
                        "campaign_id": "1"}],
            "ads": [{"id": "3", "name": "A", "status": "ACTIVE", "effective_status": "IN_PROCESS", "campaign_id": "1",
                     "adset_id": "2", "insights": {"data": [{"spend": "50"}]}}]}
    g = Graph([(k, lambda p: True, {"data": v}) for k, v in rows.items()])
    r = _runner(g).run_pull(items)
    assert r["ok"] and len(r["results"]) == 3, r
    asked = g.asked("campaigns")[0]
    assert json.loads(asked["effective_status"]) == ["ACTIVE", "IN_PROCESS", "WITH_ISSUES"]
    assert "insights.date_preset(last_7d){spend}" in asked["fields"]
    raws = [_raw("live_status", items[x["index"]]["args"], x["text"]) for x in r["results"]]
    meta_mcp.ingest_live_status(tmp_path, raws)
    live = json.loads((tmp_path / "outputs" / "console" / "live_status.json").read_text(encoding="utf-8"))
    assert [c["id"] for c in live["campaigns"]] == ["1"] and live["campaigns"][0]["spend_7d"] == 700.0
    assert [a["id"] for a in live["ads"]] == ["3"]


def test_structure_creatives_and_media_by_id():
    g = Graph([("", lambda p: "ids" in p and "creative{id}" in p["fields"],
                {"5": {"id": "5", "name": "ad", "creative": {"id": "77"}, "campaign": {"name": "C"}}}),
               ("", lambda p: "ids" in p and "object_story_spec" in p["fields"], {"77": {"id": "77", "object_story_spec": {}}}),
               ("", lambda p: "ids" in p and "source" in p["fields"], {"v1": {"id": "v1", "source": "https://video"}}),
               ("adimages", lambda p: True, {"data": [{"hash": "h1", "url": "https://img"}]})])
    run = _runner(g)
    ad = run.answer("ads_get_ad_entities", {"level": "ad", "object_ids": ["5"], "fields": ["id", "name", "creative_id", "campaign_name"]})
    assert ad == {"ad_entities": [{"id": "5", "name": "ad", "creative_id": "77", "campaign_name": "C"}]}
    cr = run.answer("ads_get_creatives", {"creative_ids": ["77"], "fields": ["id", "object_story_spec"]})
    assert cr == {"ad_creatives": [{"id": "77", "object_story_spec": {}}]}
    im = run.answer("ads_get_ad_images", {"ad_account_id": "1", "hashes": ["h1"], "fields": ["hash", "url"]})
    assert im == {"ad_images": [{"hash": "h1", "url": "https://img"}]}
    vd = run.answer("ads_get_ad_videos", {"ad_account_id": "1", "video_ids": ["v1", "v2"], "fields": ["id", "download_hd_url"]})
    assert vd["ad_videos"][0]["download_hd_url"] == "https://video" and vd["unresolved_video_ids"] == ["v2"]


def test_the_activity_log_reads_back_in_the_connectors_format():
    ev = {"event_time": "2026-12-08T12:45:00+0000", "event_type": "update_ad_run_status",
          "translated_event_type": "Ad status updated", "actor_id": "11", "actor_name": "Owner", "object_id": "3",
          "object_name": "A", "application_name": "Ads Manager",
          "extra_data": json.dumps({"campaign_id": 1, "old_value": "Active", "new_value": "Paused", "type": "run_status"})}
    g = Graph([("activities", lambda p: True, {"data": [ev]})])
    args = {"ad_account_id": "1", "start_time": "2026-12-08T00:00:00+05:30", "limit": 1000}
    body = _runner(g).answer("ads_account_get_activity_logs", args)
    rows = meta_mcp.activity_rows(_raw("activity_log", args, json.dumps(body)))
    assert rows[0]["datetime_ist"] == "2026-12-08 18:15" and rows[0]["event_type"] == "Ad status updated"
    assert rows[0]["old_value"] == "Active" and rows[0]["new_value"] == "Paused" and rows[0]["campaign_id"] == "1"


def test_catalogue_products_keep_their_ids():
    g = Graph([("/products", lambda p: True, {"data": [{"id": "900", "retailer_id": "SKU-1", "name": "Ring",
                                                       "product_group": {"retailer_id": "G1"}}]})])
    body = _runner(g).answer("ads_catalog_list_products", {"entity_id": "555", "fields": ["product_id", "retailer_id", "name",
                                                                                           "product_group_id"]})
    assert body["data"] == [{"id": "900", "retailer_id": "SKU-1", "name": "Ring", "product_group_id": "G1", "product_id": "900"}]


# ------------------------------------------------------------------ the hands-free pull on the token route

@pytest.mark.usefixtures("quiet")
def test_quick_pull_on_the_token_route_uses_no_claude(tmp_path, monkeypatch):
    root = _brand(tmp_path)
    (root / "connections.yaml").write_text("meta:\n  route: api\n  account_id: act_1\n", encoding="utf-8")
    load(root)
    models.build(root)

    def day_rows(p):
        tr = json.loads(p.get("time_range") or "{}")
        out = []
        for d, sp in ((Y, 70), (T, 33)):
            if tr.get("since", "9") <= d <= tr.get("until", "0"):
                out.append({"date_start": d, "date_stop": d, "spend": str(sp), "impressions": "10",
                            "actions": [{"action_type": "omni_purchase", "value": "1"}],
                            "action_values": [{"action_type": "omni_purchase", "value": str(sp * 3)}],
                            "campaign_id": "1", "campaign_name": "C", "objective": "OUTCOME_SALES"})
        return {"data": out if p.get("level") in ("account", "campaign") else []}
    g = Graph([("insights", lambda p: True, day_rows)])
    monkeypatch.setattr(R, "token", lambda root: "tok")
    real = R.GraphRunner
    monkeypatch.setattr(R, "GraphRunner", lambda tok, acct, transport=None: real(tok, acct, transport=g, sleep=lambda s: None))
    from core.act import mcp_runner
    monkeypatch.setattr(mcp_runner, "run_pull", lambda *a, **k: pytest.fail("Claude was asked on the token route"))
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)      # no Claude on this computer at all
    r = autosync.run(root, "quick", today=TODAY)
    assert autosync.ok(r), r
    assert r["pull"]["route"] == "api" and r["pull"]["calls"], r["pull"]
    assert _meta_days(root)[Y] == 70.0
    assert g.asked("insights") and not [c for c in g.calls if c[0] != "GET"]
