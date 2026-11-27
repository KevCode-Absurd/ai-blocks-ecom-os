"""Read-only Meta puller against a mocked Graph API (no network, no real token)."""

from __future__ import annotations

import csv
import json
import urllib.parse
from datetime import date
from pathlib import Path

import pytest
import yaml

from core.connect import meta_pull as mp
from core.connect.meta_pull import API_VERSION, GraphClient, MetaPuller, ReadOnlyRefusal, Response

TOKEN = "TEST-TOKEN-NOT-REAL-123"
ACT = "act_1001"
SINCE, UNTIL, TODAY = date(2026, 8, 1), date(2026, 10, 31), date(2026, 11, 1)
REPO = Path(__file__).resolve().parents[2]

# Expected headers: the column names of the files the agent reads (schema only, no brand data).
EXPECTED = {
    "insights_campaign_monthly.csv": "month,date_start,date_stop,campaign_id,campaign_name,objective,attribution_setting,spend,impressions,reach,frequency,clicks_all,link_clicks,outbound_clicks,ctr_all_pct,link_ctr_pct,cpm,cpc_all,cost_per_link_click,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,website_purchases,website_purchase_value,purchase_roas,results,result_value,video_3s_plays,video_plays,thruplays,video_p25,video_p50,video_p75,video_p95,video_p100,video_avg_watch_time_s,result_type",
    "insights_adset_monthly.csv": "month,date_start,date_stop,campaign_id,campaign_name,adset_id,adset_name,attribution_setting,spend,impressions,reach,frequency,clicks_all,link_clicks,outbound_clicks,ctr_all_pct,link_ctr_pct,cpm,cpc_all,cost_per_link_click,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,website_purchases,website_purchase_value,purchase_roas,results,result_value,video_3s_plays,video_plays,thruplays,video_p25,video_p50,video_p75,video_p95,video_p100,video_avg_watch_time_s,result_type",
    "insights_ad_monthly.csv": "month,date_start,date_stop,campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,creative_id,attribution_setting,spend,impressions,reach,frequency,clicks_all,link_clicks,outbound_clicks,ctr_all_pct,link_ctr_pct,cpm,cpc_all,cost_per_link_click,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,website_purchases,website_purchase_value,purchase_roas,results,result_value,video_plays,video_2s_continuous_plays,thruplays,video_p25,video_p50,video_p75,video_p95,video_p100,video_avg_watch_time_s,result_type",
    "insights_account_daily.csv": "date_start,date_stop,month,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays",
    "insights_campaign_daily.csv": "date_start,date_stop,month,campaign_id,campaign_name,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays,attribution_setting,objective",
    "insights_account_monthly_by_age_gender.csv": "date_start,date_stop,month,age,gender,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays",
    "insights_account_monthly_by_placement.csv": "date_start,date_stop,month,publisher_platform,platform_position,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays",
    "insights_account_monthly_by_device.csv": "date_start,date_stop,month,device_platform,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays",
    "insights_account_monthly_by_region.csv": "date_start,date_stop,month,region,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays",
    "insights_campaign_monthly_by_placement.csv": "date_start,date_stop,month,campaign_id,campaign_name,publisher_platform,platform_position,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays,attribution_setting",
    "insights_campaign_monthly_by_age_gender.csv": "date_start,date_stop,month,campaign_id,campaign_name,age,gender,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays,attribution_setting",
    "insights_ad_monthly_by_age_gender.csv": "date_start,date_stop,month,campaign_id,adset_id,ad_id,ad_name,age,gender,spend,impressions,reach,frequency,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,roas,cost_per_purchase,video_3s_plays,thruplays,attribution_setting",
    "insights_ad_lifetime_by_age_gender.csv": "ad_id,ad_name,adset_id,campaign_id,age,gender,spend,impressions,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,thruplays,video_plays,cost_per_3s_play,video_3s_plays_derived,roas,video_2s_continuous_plays",
    "insights_ad_lifetime_by_placement.csv": "ad_id,ad_name,adset_id,campaign_id,publisher_platform,platform_position,spend,impressions,link_clicks,landing_page_views,add_to_cart,initiate_checkout,purchases,purchase_value,thruplays,video_plays,cost_per_3s_play,video_3s_plays_derived,roas,video_2s_continuous_plays",
    "activity_log.csv": "datetime_ist,event_type,actor_id,actor_name,application_name,object_id,object_name,campaign_id,change_type,old_value,new_value,extra_data",
    "audiences.csv": "audience_id,name,subtype,delivery_status,approx_size_lower,approx_size_upper,retention_days,time_created,rule_summary,adsets_including_n,adsets_including_lifetime_spend_inr,adsets_including_active_n,adsets_including,adsets_excluding_n,adsets_excluding",
    "ads.csv": "ad_id,ad_name,adset_id,adset_name,campaign_id,campaign_name,status,effective_status,creative_id,objective,attribution_setting,conversion_domain,bid_amount,image_template_id,created_time,updated_time,spend_2026_08_01_to_2026_10_31",
    "campaigns.csv": "campaign_id,campaign_name,objective,status,effective_status,buying_type,smart_promotion_type,budget_level,daily_budget,lifetime_budget,spend_cap,budget_remaining,bid_strategy,pacing_type,attribution_setting,product_catalog_id,promoted_object,special_ad_category_country,created_time,start_time,stop_time,updated_time,spend_2026_08_01_to_2026_10_31,n_adsets,adset_optimization_goals,adset_conversion_events,adset_attribution_settings,n_ads",
    "creatives.csv": "ad_id,ad_name,adset_id,campaign_id,campaign_name,creative_id,creative_name,creative_found,object_type,format,asset_optimization_type,ad_formats,placement_customized,n_primary_texts,primary_text,n_headlines,headline,description,cta,destination_url,carousel_card_urls,display_link,url_tags,n_images,n_videos,n_carousel_cards,video_ids,video_lengths_s,thumbnail_url,image_url,image_hash,product_set_id,image_template_id,advantage_plus_creative_enhancements,advantage_plus_creative_on,page_id,instagram_user_id,effective_object_story_id,effective_instagram_media_id,source_instagram_media_id,creative_status,child_attachments_json,asset_feed_spec_json",
}
ADSETS_HEADER_START = "adset_id,adset_name,campaign_id,campaign_name,status,effective_status,optimization_goal"
ADSETS_HEADER_END = "targeting_json,n_ads,budget_level,objective"


def months(s: date, e: date):
    out, cur = [], s
    while cur <= e:
        end = min(mp.month_end(cur), e)
        out.append((cur, end))
        cur = date(end.year + (end.month == 12), end.month % 12 + 1, 1)
    return out


class FakeGraph:
    """Answers the Graph endpoints the puller uses. Records every call."""

    CAMPAIGNS = [{"id": f"c{i}", "name": f"Campaign {i}", "objective": "OUTCOME_SALES", "status": "PAUSED",
                  "effective_status": "PAUSED", "daily_budget": "250000"} for i in (1, 2, 3)]
    ADSETS = [{"id": "s1", "name": "Set 1", "campaign_id": "c1", "campaign": {"name": "Campaign 1"}, "status": "ACTIVE",
               "effective_status": "ACTIVE", "optimization_goal": "OFFSITE_CONVERSIONS",
               "attribution_spec": [{"event_type": "CLICK_THROUGH", "window_days": 7}, {"event_type": "VIEW_THROUGH", "window_days": 1}],
               "promoted_object": {"pixel_id": "px9", "custom_event_type": "PURCHASE"},
               "targeting": {"age_min": 25, "custom_audiences": [{"id": "aud1", "name": "Buyers 180d"}],
                             "geo_locations": {"countries": ["IN"]}}},
              {"id": "s2", "name": "Set 2", "campaign_id": "c2", "campaign": {"name": "Campaign 2"}, "status": "PAUSED",
               "effective_status": "PAUSED", "is_dynamic_creative": True, "targeting": {}}]
    ADS = [{"id": "a1", "name": "Ad 1", "adset_id": "s1", "adset": {"name": "Set 1"}, "campaign_id": "c1",
            "campaign": {"name": "Campaign 1", "objective": "OUTCOME_SALES"}, "creative": {"id": "cr1"}, "status": "ACTIVE",
            "effective_status": "ACTIVE"},
           {"id": "a2", "name": "Ad 2", "adset_id": "s2", "adset": {"name": "Set 2"}, "campaign_id": "c2",
            "campaign": {"name": "Campaign 2", "objective": "OUTCOME_SALES"}, "creative": {"id": "cr2"}, "status": "PAUSED",
            "effective_status": "PAUSED"}]

    def __init__(self, scopes=("ads_read",), too_large_over_months: int | None = None, rate_limit_first: bool = False):
        self.scopes = list(scopes)
        self.calls: list[tuple[str, str, dict]] = []
        self.too_large = too_large_over_months
        self.rate_limit_first = rate_limit_first

    def ok(self, body, headers=None):
        return Response(200, headers or {}, body)

    def page(self, path, rows, params, size=2):
        start = int(params.get("after", 0))
        body = {"data": rows[start:start + size]}
        if start + size < len(rows):
            q = {**{k: v for k, v in params.items() if k != "after"}, "after": str(start + size), "access_token": TOKEN}
            body["paging"] = {"next": f"https://graph.facebook.com{path}?{urllib.parse.urlencode(q)}"}
        return self.ok(body)

    def __call__(self, method, url, params, headers):
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        u = urllib.parse.urlparse(url)
        path = u.path
        self.calls.append((method, path, params))
        if self.rate_limit_first and len(self.calls) == 1:
            return Response(400, {}, {"error": {"code": 17, "message": "User request limit reached"}})
        p = path.replace(f"/{API_VERSION}", "", 1)
        if p == "/me/permissions":
            return self.ok({"data": [{"permission": s, "status": "granted"} for s in self.scopes]})
        if p == "/debug_token":
            assert params["input_token"] == TOKEN
            return self.ok({"data": {"is_valid": True, "scopes": self.scopes, "type": "SYSTEM_USER", "expires_at": 0}})
        if p == f"/{ACT}":
            return self.ok({"id": ACT, "name": "Test account", "currency": "INR", "timezone_name": "Asia/Kolkata",
                            "timezone_offset_hours_utc": 5.5})
        if p == f"/{ACT}/campaigns":
            return self.page(path, self.CAMPAIGNS, params)
        if p == f"/{ACT}/adsets":
            return self.page(path, self.ADSETS, params)
        if p == f"/{ACT}/ads":
            return self.page(path, self.ADS, params)
        if p == f"/{ACT}/insights":
            return self.insights(path, params)
        if p == f"/{ACT}/adcreatives":
            return self.page(path, [
                {"id": "cr1", "name": "Video one", "object_type": "VIDEO",
                 "object_story_spec": {"page_id": "pg1", "video_data": {"video_id": "v1", "message": "Hello", "title": "Buy",
                                                                        "call_to_action": {"type": "SHOP_NOW", "value": {"link": "https://x.test/p"}}}}},
                {"id": "cr2", "name": "Image two", "object_type": "SHARE", "image_hash": "h2",
                 "object_story_spec": {"link_data": {"message": "Hi", "name": "Head", "link": "https://x.test/q", "image_hash": "h2"}}}],
                params)
        if p == f"/{ACT}/advideos":
            return self.ok({"data": [{"id": "v1", "length": 15.2}]})
        if p == f"/{ACT}/activities":
            if params.get("since") != str(SINCE):
                return self.ok({"data": []})
            return self.ok({"data": [{"event_time": "2026-08-02T06:30:00+0000", "translated_event_type": "Campaign budget updated",
                                      "actor_id": "u1", "actor_name": "Owner", "object_id": "c1", "object_name": "Campaign 1",
                                      "extra_data": json.dumps({"type": "payment_amount", "old_value": {"type": "payment_amount",
                                                                "old_value": 250000, "currency": "INR"}})}]})
        if p == f"/{ACT}/customaudiences":
            return self.ok({"data": [{"id": "aud1", "name": "Buyers 180d", "subtype": "WEBSITE", "retention_days": 180,
                                      "delivery_status": {"code": 200, "description": "Ready"}, "time_created": 1700000000}]})
        if p == "/px9":
            return self.ok({"id": "px9", "name": "Pixel"})
        if p == "/px9/stats":
            key = "Purchase" if params["aggregation"] == "event" else "SERVER"
            return self.ok({"data": [{"start_time": "x", "data": [{"value": key, "count": 12}]}]})
        if p == "/dataset_quality":
            return self.ok({"web": [{"event_name": "Purchase", "event_match_quality": {"composite_score": 8.1}}]})
        if p == "/":
            return self.ok({})
        raise AssertionError(f"unexpected call {method} {path}")

    def insights(self, path, params):
        tr = json.loads(params["time_range"])
        s, e = date.fromisoformat(tr["since"]), date.fromisoformat(tr["until"])
        inc = params["time_increment"]
        if self.too_large and inc == "monthly" and params["level"] == "ad" and len(months(s, e)) > self.too_large:
            return Response(500, {}, {"error": {"code": 1, "message": "Please reduce the amount of data you're asking for, then retry your request"}})
        level = params["level"]
        fields = params["fields"].split(",")
        ents = {"account": [{}], "campaign": [{"campaign_id": "c1", "campaign_name": "Campaign 1", "objective": "OUTCOME_SALES"},
                                              {"campaign_id": "c2", "campaign_name": "Campaign 2", "objective": "OUTCOME_SALES"}],
                "adset": [{"campaign_id": "c1", "campaign_name": "Campaign 1", "adset_id": "s1", "adset_name": "Set 1"},
                          {"campaign_id": "c2", "campaign_name": "Campaign 2", "adset_id": "s2", "adset_name": "Set 2"}],
                "ad": [{"campaign_id": "c1", "campaign_name": "Campaign 1", "adset_id": "s1", "adset_name": "Set 1", "ad_id": "a1", "ad_name": "Ad 1"},
                       {"campaign_id": "c2", "campaign_name": "Campaign 2", "adset_id": "s2", "adset_name": "Set 2", "ad_id": "a2", "ad_name": "Ad 2"}]}[level]
        if level == "ad" and "filtering" in params:
            want = set(json.loads(params["filtering"])[0]["value"])
            ents = [x for x in ents if x["ad_id"] in want]
        if inc == "monthly":
            buckets = months(s, e)
        elif inc == "1":
            buckets = [(d, d) for d in (date.fromordinal(o) for o in range(s.toordinal(), e.toordinal() + 1))]
        else:
            buckets = [(s, e)]
        per_day = 100.0 if level == "account" else 50.0  # two objects x 50 a day = the account's 100 a day
        bd = params.get("breakdowns", "").split(",") if params.get("breakdowns") else []
        bd_vals = {"age": ["25-34"], "gender": ["female"], "publisher_platform": ["instagram"], "platform_position": ["reels"],
                   "device_platform": ["mobile_app"], "region": ["Delhi"]}
        rows = []
        for (bs, be) in buckets:
            for ent in ents:
                r = {"date_start": str(bs), "date_stop": str(be), **ent}
                for b in bd:
                    r[b] = bd_vals[b][0]
                if "spend" in fields:
                    r.update({"spend": str(per_day * ((be - bs).days + 1)), "impressions": "1000",
                              "actions": [{"action_type": "link_click", "value": "10"}, {"action_type": "omni_purchase", "value": "2"},
                                          {"action_type": "offsite_conversion.fb_pixel_purchase", "value": "2"},
                                          {"action_type": "video_view", "value": "300"}],
                              "action_values": [{"action_type": "omni_purchase", "value": "400"}],
                              "cost_per_action_type": [{"action_type": "video_view", "value": "0.25"}],
                              "attribution_setting": "1d_view_7d_click"})
                if "reach" in fields:
                    r.update({"reach": "800", "frequency": "1.25"})
                rows.append(r)
        return self.page(path, rows, params, size=500)


def run_pull(tmp_path, fake, **kw):
    logs = []
    p = MetaPuller(tmp_path, ACT, SINCE, UNTIL, transport=fake, sleep=lambda s: None, log=logs.append, token=TOKEN, today=TODAY, **kw)
    return p, p.run(), logs


def header(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as f:
        return ",".join(next(csv.reader(f)))


# ------------------------------------------------------------------------------------------------ tests

def test_refuses_token_with_ads_management(tmp_path):
    fake = FakeGraph(scopes=["ads_read", "ads_management"])
    with pytest.raises(ReadOnlyRefusal) as e:
        run_pull(tmp_path, fake)
    assert "ads_management" in str(e.value) and "ads_read" in str(e.value)
    assert not [c for c in fake.calls if ACT in c[1]], "no account data may be read with a write token"


@pytest.mark.parametrize("scope", ["business_management", "pages_manage_ads", "pages_manage_posts", "catalog_management"])
def test_refuses_other_write_scopes(tmp_path, scope):
    with pytest.raises(ReadOnlyRefusal):
        run_pull(tmp_path, FakeGraph(scopes=["ads_read", scope]))


def test_refuses_token_without_ads_read_and_unreadable_scopes(tmp_path):
    with pytest.raises(ReadOnlyRefusal, match="ads_read"):
        run_pull(tmp_path, FakeGraph(scopes=["read_insights"]))

    def broken(method, url, params, headers):
        return Response(400, {}, {"error": {"code": 190, "message": "Invalid OAuth access token"}})
    with pytest.raises(ReadOnlyRefusal, match="fails closed"):
        MetaPuller(tmp_path, ACT, SINCE, UNTIL, transport=broken, sleep=lambda s: None, log=lambda m: None, token=TOKEN, today=TODAY).run()


def test_client_guard_blocks_writes_and_other_hosts():
    c = GraphClient(TOKEN, transport=lambda *a: Response(200, {}, {}), sleep=lambda s: None)
    with pytest.raises(PermissionError):
        c._send("POST", f"{mp.BASE_URL}/{ACT}/campaigns", {})
    with pytest.raises(PermissionError):
        c._send("POST", f"{mp.BASE_URL}/{ACT}/insights", {})  # async POST only when --async is on
    with pytest.raises(PermissionError):
        c.get(f"{ACT}/campaigns", {"method": "post", "name": "x"})
    with pytest.raises(PermissionError):
        c._send("GET", "https://evil.example.com/v24.0/me", {})
    c2 = GraphClient(TOKEN, transport=lambda *a: Response(200, {}, {"report_run_id": "r1"}), sleep=lambda s: None, allow_async_post=True)
    assert c2.post_async_insights(ACT, {"level": "ad"})["report_run_id"] == "r1"
    with pytest.raises(PermissionError):
        c2._send("POST", f"{mp.BASE_URL}/{ACT}/ads", {})


def test_pages_through_results_and_redacts_token(tmp_path):
    fake = FakeGraph()
    c = GraphClient(TOKEN, transport=fake, sleep=lambda s: None, raw_dir=tmp_path / "raw")
    c.step = "objects"
    rows = list(c.paged(f"{ACT}/campaigns", {"fields": "id"}))
    assert [r["id"] for r in rows] == ["c1", "c2", "c3"]
    assert len([x for x in fake.calls if x[1].endswith("/campaigns")]) == 2
    assert all("access_token" not in x[2] for x in fake.calls), "token must travel in the header, not the query"
    raw = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "raw").rglob("*.json"))
    assert TOKEN not in raw and "[REDACTED]" in raw


def test_full_pull_writes_contract_files_with_exact_headers(tmp_path):
    fake = FakeGraph()
    p, summary, logs = run_pull(tmp_path, fake)
    meta = tmp_path / "meta"
    assert not [k for k, v in summary.items() if v == "failed"], summary
    for name, h in EXPECTED.items():
        assert header(meta / name) == h, name
    ah = header(meta / "adsets.csv")
    assert ah.startswith(ADSETS_HEADER_START) and ah.endswith(ADSETS_HEADER_END) and "spend_2026_08_01_to_2026_10_31" in ah
    # every meta/ file the data contract names (required and optional) is produced
    contract = yaml.safe_load((REPO / "agents" / "d2c-meta-media-buyer" / "data_contract.yaml").read_text(encoding="utf-8"))
    for key, spec in contract["inputs"].items():
        for f in (spec.get("files") or []) + (spec.get("optional_files") or []):
            if f.startswith("meta/"):
                assert (tmp_path / f).exists(), f
    # values: budgets converted from paise, monthly spend summed into the window column, reach merged for breakdowns
    camps = {r["campaign_id"]: r for r in csv.DictReader((meta / "campaigns.csv").open(encoding="utf-8"))}
    assert camps["c1"]["daily_budget"] == "2500" and camps["c1"]["spend_2026_08_01_to_2026_10_31"] == "4600"  # 92 days x 50
    assert camps["c1"]["attribution_setting"] == "1d_view_7d_click"
    ag = list(csv.DictReader((meta / "insights_account_monthly_by_age_gender.csv").open(encoding="utf-8")))
    assert len(ag) == 3 and all(r["reach"] == "800" for r in ag)
    life = list(csv.DictReader((meta / "insights_ad_lifetime_by_placement.csv").open(encoding="utf-8")))
    assert {r["ad_id"] for r in life} == {"a1", "a2"} and life[0]["video_3s_plays_derived"] == "300"
    cr = {r["ad_id"]: r for r in csv.DictReader((meta / "creatives.csv").open(encoding="utf-8"))}
    assert cr["a1"]["format"] == "video" and cr["a1"]["video_lengths_s"] == "15.2" and cr["a2"]["format"] == "dynamic_creative"
    act = list(csv.DictReader((meta / "activity_log.csv").open(encoding="utf-8")))
    assert act[0]["datetime_ist"] == "2026-08-02 12:00" and act[0]["old_value"].startswith("2500.0 INR")
    aud = list(csv.DictReader((meta / "audiences.csv").open(encoding="utf-8")))
    assert aud[0]["adsets_including_n"] == "1" and aud[0]["adsets_including_lifetime_spend_inr"] == "4600"
    sig = json.loads((meta / "signal.json").read_text(encoding="utf-8"))
    assert sig["summary_emq"]["web:Purchase"]["emq"] == 8.1
    readme = (meta / "README.md").read_text(encoding="utf-8")
    assert "2026-08-01 to 2026-10-31" in readme and "ratio 1.0000" in readme and "1d_view_7d_click" in readme
    # GET only, nothing written, token never on disk
    assert {m for m, _, _ in fake.calls} == {"GET"}
    on_disk = "".join(x.read_text(encoding="utf-8", errors="ignore") for x in meta.rglob("*") if x.is_file())
    assert TOKEN not in on_disk


def test_resume_skips_finished_steps_and_keeps_hand_pulled_files(tmp_path):
    (tmp_path / "meta").mkdir()
    (tmp_path / "meta" / "audiences.csv").write_text("hand,pulled\n1,2\n", encoding="utf-8")
    fake = FakeGraph()
    _, summary, _ = run_pull(tmp_path, fake)
    assert summary["audiences"] == "kept existing"
    assert (tmp_path / "meta" / "audiences.csv").read_text(encoding="utf-8") == "hand,pulled\n1,2\n"
    fake2 = FakeGraph()
    _, summary2, _ = run_pull(tmp_path, fake2)
    assert all(v in ("skipped", "kept existing") for v in summary2.values()), summary2
    assert not [c for c in fake2.calls if c[1].endswith("/insights")], "finished steps must not be pulled again"
    # a step whose file was removed is pulled again; --refresh pulls everything (and overwrites the hand file)
    (tmp_path / "meta" / "insights_account_daily.csv").unlink()
    _, s3, _ = run_pull(tmp_path, FakeGraph())
    assert isinstance(s3["insights_account_daily"], int) and s3["insights_campaign_daily"] == "skipped"
    _, s4, _ = run_pull(tmp_path, FakeGraph(), refresh=True)
    assert all(isinstance(v, int) for v in s4.values())
    assert header(tmp_path / "meta" / "audiences.csv") == EXPECTED["audiences.csv"]


def test_dry_run_calls_nothing(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("META_ACCESS_TOKEN", raising=False)

    def boom(*a, **k):
        raise AssertionError("dry run must not call the API")
    rc = mp.main([str(tmp_path), "--account", ACT, "--since", "2026-08-01", "--until", "2026-10-31", "--dry-run"], transport=boom)
    out = capsys.readouterr().out
    assert rc == 0 and "nothing is called" in out and "insights_ad_lifetime_by_placement" in out and "2026-08-01 to 2026-10-31" in out
    assert "NOT FOUND" in out and not (tmp_path / "meta").exists()


def test_token_from_brand_env_is_never_printed(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("META_ACCESS_TOKEN", raising=False)
    (tmp_path / ".env").write_text(f"GEMINI_API_KEY=x\nMETA_ACCESS_TOKEN={TOKEN}\n", encoding="utf-8")
    assert mp.load_token(tmp_path)[0] == TOKEN
    rc = mp.main([str(tmp_path), "--account", ACT, "--dry-run"], transport=lambda *a: None)
    out = capsys.readouterr().out
    assert rc == 0 and "found (.env in the brand folder)" in out and TOKEN not in out


def test_backoff_on_rate_limit_and_usage_headers():
    slept = []
    calls = {"n": 0}

    def t(method, url, params, headers):
        calls["n"] += 1
        if calls["n"] == 1:
            return Response(400, {}, {"error": {"code": 17, "message": "User request limit reached"}})
        usage = json.dumps({"123": [{"type": "ads_insights", "call_count": 40, "total_cputime": 20, "total_time": 30,
                                     "estimated_time_to_regain_access": 2}]})
        return Response(200, {"x-business-use-case-usage": usage}, {"data": []})
    c = GraphClient(TOKEN, transport=t, sleep=slept.append)
    assert c.get(f"{ACT}/campaigns") == {"data": []}
    assert calls["n"] == 2 and slept[0] >= 30 and slept[-1] == 120  # error backoff, then 2 minutes from the header


def test_splits_time_range_when_meta_asks_for_less_data(tmp_path):
    fake = FakeGraph(too_large_over_months=1)
    p, summary, logs = run_pull(tmp_path, fake, only=["objects", "insights_ad_monthly"])
    rows = list(csv.DictReader((tmp_path / "meta" / "insights_ad_monthly.csv").open(encoding="utf-8")))
    assert summary["insights_ad_monthly"] == 6 and {r["month"] for r in rows} == {"2026-08", "2026-09", "2026-10"}
    assert any("splitting" in m for m in logs)
    assert {r["creative_id"] for r in rows} == {"cr1", "cr2"}


def test_window_defaults_to_37_months():
    p = MetaPuller(Path("."), ACT, transport=lambda *a: None, today=date(2026, 11, 20), log=lambda m: None, token=TOKEN)
    assert (p.since, p.until) == (date(2023, 10, 20), date(2026, 11, 19))
    p2 = MetaPuller(Path("."), ACT, since=date(2020, 1, 1), transport=lambda *a: None, today=date(2026, 11, 20),
                    log=lambda m: None, token=TOKEN)
    assert p2.since == date(2023, 10, 20)
    with pytest.raises(ValueError):
        MetaPuller(Path("."), "1234", today=date(2026, 11, 20), log=lambda m: None)


def test_pack_cli_forwards_pull(tmp_path, monkeypatch, capsys):
    from core.pack import __main__ as pack
    seen = {}
    monkeypatch.setattr(mp, "main", lambda argv: seen.setdefault("argv", argv) and 0)
    pack.main(["pull", "brand-x", "--account", ACT, "--dry-run"])
    assert seen["argv"][0].endswith("brand-x") and seen["argv"][1:] == ["--account", ACT, "--dry-run"]
