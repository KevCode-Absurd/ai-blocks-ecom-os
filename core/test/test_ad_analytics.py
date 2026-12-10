"""Ad Analytics (core/engine/ad_analytics.py, core/console/ad_analytics_routes.py; PRD 21 T4): creative tiles, the
drawer, the Combine grid and "Make a brief from this", on a small synthetic warehouse. No network, no model, no Meta."""

from __future__ import annotations

import json
import sys
import types
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from core.engine import ad_analytics as aa

BE = 4.0
TO = "2026-12-09"
FROM = "2026-12-03"


def _days(n_back: int, to: str = TO) -> list[str]:
    t = date.fromisoformat(to)
    return [str(t - timedelta(days=i)) for i in range(n_back)][::-1]


def _warehouse(root: Path) -> None:
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("CREATE SCHEMA raw")
    con.execute("""CREATE TABLE main.meta_daily_insights (date DATE, level VARCHAR, entity_id VARCHAR, entity_name VARCHAR,
        campaign_id VARCHAR, adset_id VARCHAR, ad_id VARCHAR, attribution_setting VARCHAR, spend DECIMAL(18,2), impressions BIGINT,
        reach BIGINT, frequency DOUBLE, link_clicks BIGINT, landing_page_views BIGINT, add_to_cart BIGINT, initiate_checkout BIGINT,
        purchases DOUBLE, purchase_value DECIMAL(18,2), video_3s_plays BIGINT, thruplays BIGINT, is_promo_day BOOLEAN,
        promo_event VARCHAR, confounder_type VARCHAR, discount_pct DOUBLE)""")

    def day(d, ad, camp, adset, spend, imp, clicks, buys, value, v3=None, thru=None, freq=1.2, name=None):
        con.execute("INSERT INTO main.meta_daily_insights VALUES (?, 'ad', ?, ?, ?, ?, ?, 'x', ?, ?, ?, ?, ?, 0, 0, 0, ?, ?, ?, ?, false, NULL, NULL, NULL)",
                    [d, ad, name or f"Ad {ad}", camp, adset, ad, spend, imp, imp, freq, clicks, buys, value, v3, thru])
    # creative 900 (video, gifting): two ads in two campaigns, 7 days, 3-second plays in the window
    for d in _days(7):
        day(d, "1", "c1", "s1", 1000, 20000, 400, 1, 6000, v3=4000, thru=1000, name="Diwali gift reel")
        day(d, "2", "c2", "s2", 500, 10000, 150, 0, 0, v3=2000, thru=400, name="Diwali gift reel copy")
    # creative 901 (image, offer): spent in the window; launched 40 days ago with a far better click rate (fatigue)
    for d in _days(40, str(date.fromisoformat(TO) - timedelta(days=7))):
        day(d, "3", "c1", "s1", 100, 10000, 300, 0, 0, name="Flat 20% off necklaces")
    for d in _days(7):
        day(d, "3", "c1", "s1", 300, 10000, 100, 1, 900, name="Flat 20% off necklaces", freq=4.5)
    # creative 902 (video): no 3-second plays in its day rows: hook and hold come from lifetime rows
    for d in _days(7):
        day(d, "4", "c3", "s3", 200, 5000, 50, 0, 0, thru=100, name="Founder story")
    # ad 5 spent only before the window: never a tile
    day("2026-11-01", "5", "c3", "s3", 999, 1000, 10, 0, 0, name="Old")
    con.execute("""CREATE TABLE main.meta_creatives (ad_id VARCHAR, creative_id VARCHAR, ad_name VARCHAR, adset_id VARCHAR,
        campaign_id VARCHAR, campaign_name VARCHAR, format VARCHAR, object_type VARCHAR, primary_text VARCHAR, headline VARCHAR,
        description VARCHAR, cta VARCHAR, destination_url VARCHAR, n_images INTEGER, n_videos INTEGER, n_carousel_cards INTEGER,
        video_ids VARCHAR, video_lengths_s VARCHAR, image_url VARCHAR, thumbnail_url VARCHAR)""")
    for ad, cid, fmt, text, camp, vids in (("1", "900", "video", "Gift her something golden this Diwali", "BL - TOF - Diwali", "v1"),
                                           ("2", "900", "video", "Gift her something golden this Diwali", "BL - TOF - Diwali 2", "v1"),
                                           ("3", "901", "single_image", "Flat 20% off every necklace", "BL - BOF - Sale", ""),
                                           ("4", "902", "video", "Our founder on why we make it by hand", "BL - TOF - Story", "v4"),
                                           ("5", "905", "single_image", "Old", "Old", "")):
        con.execute("INSERT INTO main.meta_creatives VALUES (?, ?, ?, NULL, NULL, ?, ?, NULL, ?, 'Shop now', NULL, 'SHOP_NOW', "
                    "'https://shop.test/p', 1, ?, 0, ?, NULL, NULL, 'https://cdn.test/t.jpg')",
                    [ad, cid, f"Ad {ad}", camp, fmt, text, 1 if vids else 0, vids])
    con.execute("CREATE TABLE raw.meta_creatives (ad_id VARCHAR, page_id VARCHAR, effective_object_story_id VARCHAR)")
    con.execute("INSERT INTO raw.meta_creatives VALUES ('1', '555', '555_777'), ('3', '555', NULL)")
    con.execute("""CREATE TABLE raw.meta_ads (ad_id VARCHAR, ad_name VARCHAR, adset_id VARCHAR, adset_name VARCHAR, campaign_id VARCHAR,
        campaign_name VARCHAR, effective_status VARCHAR, creative_id VARCHAR)""")
    for ad, s, c, cid in (("1", "s1", "c1", "900"), ("2", "s2", "c2", "900"), ("3", "s1", "c1", "901"), ("4", "s3", "c3", "902")):
        con.execute("INSERT INTO raw.meta_ads VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', ?)", [ad, f"Ad {ad}", s, f"Set {s}", c, f"Camp {c}", cid])
    con.execute("CREATE TABLE main.ad_elements (ad_id VARCHAR, asset_id VARCHAR, el_hook_type VARCHAR, el_offer_type VARCHAR, "
                "el_angle VARCHAR, el_talent VARCHAR, el_production VARCHAR, el_occasion VARCHAR, el_price_shown BOOLEAN)")
    con.execute("INSERT INTO main.ad_elements VALUES ('1', 'v1', 'text_question', 'none', 'gift', 'model', 'studio_video', 'diwali_dhanteras', false)")
    con.execute("CREATE TABLE main.adset_audiences (adset_id VARCHAR, audience_type VARCHAR)")
    con.execute("INSERT INTO main.adset_audiences VALUES ('s1', 'broad'), ('s2', 'retargeting'), ('s3', 'broad')")
    con.execute("""CREATE TABLE raw.meta_ad_monthly_by_age_gender (month VARCHAR, ad_id VARCHAR, campaign_id VARCHAR, age VARCHAR,
        gender VARCHAR, spend VARCHAR, purchases VARCHAR, purchase_value VARCHAR)""")
    for ad, c in (("1", "c1"), ("3", "c1")):
        con.execute("INSERT INTO raw.meta_ad_monthly_by_age_gender VALUES ('2026-12', ?, ?, '25-34', 'female', '600', '2', '9000'), "
                    "('2026-12', ?, ?, '35-44', 'male', '200', '0', '0')", [ad, c, ad, c])
    con.execute("""CREATE TABLE raw.meta_ad_lifetime_by_age_gender (ad_id VARCHAR, age VARCHAR, gender VARCHAR, spend VARCHAR,
        impressions VARCHAR, purchases VARCHAR, purchase_value VARCHAR, thruplays VARCHAR, video_3s_plays_derived VARCHAR)""")
    con.execute("INSERT INTO raw.meta_ad_lifetime_by_age_gender VALUES ('4', '25-34', 'female', '1400', '40000', '0', '0', '500', '8000')")
    con.execute("""CREATE TABLE raw.meta_ad_lifetime_by_placement (ad_id VARCHAR, campaign_id VARCHAR, publisher_platform VARCHAR,
        platform_position VARCHAR, spend VARCHAR, purchases VARCHAR, purchase_value VARCHAR)""")
    con.execute("INSERT INTO raw.meta_ad_lifetime_by_placement VALUES ('1', 'c1', 'instagram', 'instagram_reels', '5000', '5', '30000'), "
                "('1', 'c1', 'facebook', 'feed', '2000', '2', '12000'), ('3', 'c1', 'instagram', 'feed', '2000', '1', '900')")
    con.execute("""CREATE TABLE raw.meta_campaign_monthly_by_region (month VARCHAR, campaign_id VARCHAR, region VARCHAR, spend VARCHAR,
        purchases VARCHAR, purchase_value VARCHAR)""")
    con.execute("INSERT INTO raw.meta_campaign_monthly_by_region VALUES ('2026-12', 'c1', 'Karnataka', '3000', NULL, NULL), "
                "('2026-12', 'c2', 'Karnataka', '1000', NULL, NULL), ('2026-12', 'c3', 'Kerala', '500', NULL, NULL)")
    con.close()


@pytest.fixture
def brand(tmp_path, monkeypatch):
    root = tmp_path / "brand-aa"
    root.mkdir()
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_42\n", encoding="utf-8")
    tags = root / "creative_library" / "tags"
    tags.mkdir(parents=True)
    (tags / "v1.json").write_text(json.dumps({"transcript": "Gift her gold this Diwali", "summary": "A reel"}), encoding="utf-8")
    _warehouse(root)
    monkeypatch.setattr(aa, "breakeven", lambda r: BE)
    aa.clear_cache()
    return root


# ------------------------------------------------------------------ creatives

def test_one_tile_per_creative_that_spent_in_the_dates(brand):
    d = aa.creatives(brand, FROM, TO)
    keys = [t["key"] for t in d["creatives"]]
    assert keys == ["900", "901", "902"]                     # by spend; ad 5 spent before the window: no tile
    t = d["creatives"][0]
    assert t["n_ads"] == 2 and t["n_campaigns"] == 2
    assert t["spend"] == 10500 and t["orders"] == 7 and t["roas"] == round(42000 / 10500, 2)
    assert t["profit"] == round(42000 / BE - 10500)            # Meta sales / break-even ROAS - spend
    assert t["hook_rate"] == round(42000 / 210000, 4) and t["hold_rate"] == round(9800 / 42000, 4) and t["video_basis"] == "window"
    assert "Gifting" in t["tags"] and "Festive" in t["tags"]   # text rules + Gemini labels
    assert t["hook"] == "Text question" and t["transcript"] == "Gift her gold this Diwali"
    assert t["format"] == "Video" and len(t["d"]) == 7 and sum(t["d"]) == 10500
    assert d["totals"]["creatives"] == 3 and d["breakeven_roas"] == BE
    assert d["links"]["ad_library"].endswith("view_all_page_id=555")


def test_hook_and_hold_fall_back_to_lifetime_and_say_so(brand):
    t = {x["key"]: x for x in aa.creatives(brand, FROM, TO)["creatives"]}
    assert t["902"]["video_basis"] == "lifetime"
    assert t["902"]["hook_rate"] == round(8000 / 40000, 4) and t["902"]["hold_rate"] == round(500 / 8000, 4)
    assert t["901"]["hook_rate"] is None and t["901"]["video_basis"] is None      # an image has no hook rate


def test_fatigue_flags_a_creative_whose_click_rate_fell(brand):
    t = {x["key"]: x for x in aa.creatives(brand, FROM, TO)["creatives"]}
    f = t["901"]["fatigue"]
    assert f["flag"] and f["ctr_launch"] == 0.03 and f["ctr_now"] == 0.01 and "below its first two weeks" in f["why"]
    assert not t["900"]["fatigue"]["flag"]                    # too young to judge
    assert "Offer" in t["901"]["tags"] and t["901"]["offer"] == "% off"


def test_default_window_is_the_last_7_days_with_data(brand):
    d = aa.creatives(brand)
    assert (d["from"], d["to"]) == (FROM, TO) and d["as_of"] == TO


# ------------------------------------------------------------------ the drawer

def test_drawer_has_trend_splits_ads_and_links(brand):
    d = aa.creative_detail(brand, "900", FROM, TO)
    assert len(d["trend"]) == 7 and d["trend"][0]["spend"] == 1500     # the 4-week trend holds only days with rows
    assert d["age_gender_basis"] == "month 2026-12"
    assert d["age_gender"][0] == {"label": "Female 25-34", "spend": 600, "orders": 2, "roas": 15.0, "profit": round(9000 / BE - 600)}
    assert [p["label"] for p in d["placement"]] == ["Instagram reels", "Facebook feed"] and d["placement_basis"] == "lifetime"
    assert d["placement_cover"] == round(7000 / 10500, 3)
    assert [a["id"] for a in d["ads"]] == ["1", "2"]
    assert d["links"]["ads_manager"] == "https://adsmanager.facebook.com/adsmanager/manage/ads?act=42&selected_ad_ids=1"
    assert d["links"]["post"] == "https://www.facebook.com/555_777"
    with pytest.raises(ValueError):
        aa.creative_detail(brand, "drop table", FROM, TO)


# ------------------------------------------------------------------ combine

def test_ad_level_pairs_come_from_the_dates(brand):
    r = aa.combine(brand, "format", "audience", FROM, TO)
    assert r["ok"] and r["source"] == "ad"
    cell = {(r["cols"][c["x"]], r["rows"][c["y"]]): c for c in r["cells"]}
    assert cell[("Video", "Retargeting")]["spend"] == 3500 and cell[("Video", "Retargeting")]["roas"] == 0
    assert cell[("Video", "Broad")]["spend"] == 7000 + 1400
    assert r["total"]["spend"] == 10500 + 2100 + 1400
    assert cell[("Video", "Retargeting")]["thin"]               # no orders: dimmed


def test_creative_type_rows_overlap_and_say_so(brand):
    r = aa.combine(brand, "tag", "format", FROM, TO)
    assert r["ok"] and r["overlap"] and any("counts once in each" in n for n in r["notes"])
    assert sum(c["spend"] for c in r["cells"]) > r["total"]["spend"]


def test_age_and_gender_come_by_month_and_cross_with_creatives(brand):
    r = aa.combine(brand, "age", "gender", FROM, TO)
    assert r["ok"] and r["source"] == "demo" and "month" in r["basis"]
    r = aa.combine(brand, "gender", "format", FROM, TO)
    cell = {(r["cols"][c["x"]], r["rows"][c["y"]]): c for c in r["cells"]}
    assert cell[("Female", "Video")]["spend"] == 600 and cell[("Female", "Image")]["spend"] == 600


def test_pairs_meta_cannot_answer_are_greyed_with_the_reason(brand):
    for x, y in (("age", "placement"), ("gender", "region"), ("placement", "region")):
        r = aa.combine(brand, x, y, FROM, TO)
        assert not r["ok"] and "Meta can't" in r["why"]
    assert not aa.combine(brand, "region", "tag", FROM, TO)["ok"]
    assert not aa.combine(brand, "format", "format", FROM, TO)["ok"]
    cant = aa.dims()["cant"]
    assert "age|placement" in cant and "format|tag" not in cant


def test_region_has_spend_only_and_mixed_campaigns(brand):
    r = aa.combine(brand, "region", "audience", FROM, TO)
    assert r["ok"] and r["no_sales"] and all(c["roas"] is None and c["profit"] is None for c in r["cells"])
    cell = {(r["cols"][c["x"]], r["rows"][c["y"]]): c["spend"] for c in r["cells"]}
    assert cell[("Karnataka", "Broad")] == 3000 and cell[("Karnataka", "Retargeting")] == 1000 and cell[("Kerala", "Broad")] == 500


def test_placement_pairs_use_lifetime_rows_and_report_cover(brand):
    r = aa.combine(brand, "placement", "format", FROM, TO)
    assert r["ok"] and r["source"] == "placement" and "lifetime" in r["basis"]
    assert r["coverage"]["placement"] < 0.9 and any("last pulled" in n for n in r["notes"])


# ------------------------------------------------------------------ brief and routes

def test_brief_needs_the_board_and_posts_a_creative_brief(brand, monkeypatch):
    import core.orchestrator as orch
    monkeypatch.setitem(sys.modules, "core.orchestrator.board", None)
    monkeypatch.delattr(orch, "board", raising=False)   # an earlier test may have imported the real board already
    r = aa.post_brief(brand, "900", FROM, TO)
    assert r["ok"] is False and "Agent Board" in r["error"]
    seen = {}
    fake = types.ModuleType("core.orchestrator.board")
    fake.post_card = lambda root, **kw: seen.update(kw) or {"id": "card-1", **kw}
    monkeypatch.setitem(sys.modules, "core.orchestrator.board", fake)
    monkeypatch.setattr(orch, "board", fake, raising=False)
    r = aa.post_brief(brand, "900", FROM, TO, note="make a Rakhi version")
    assert r["ok"] and seen["agent"] == "creative_strategist" and seen["kind"] == "creative_brief"
    assert seen["payload"]["numbers"]["spend"] == 10500 and seen["payload"]["note"] == "make a Rakhi version"
    assert seen["dedupe_key"] == f"creative_brief:900:{TO}" and "below break-even" not in seen["why"]
    with pytest.raises(ValueError):
        aa.post_brief(brand, "905", FROM, TO)                   # did not spend in the dates


def test_routes_are_registered_and_answer(brand):
    from core.console import desk_routes
    desk_routes.load()
    for p in ("desk/ad_analytics/creatives", "desk/ad_analytics/creative", "desk/ad_analytics/combine", "desk/ad_analytics/dims"):
        assert p in desk_routes.GET
    assert desk_routes.POST["desk/ad_analytics/brief"]["role"] == "editor"
    d = desk_routes.handle_get(brand, "desk/ad_analytics/creatives", {"from": FROM, "to": TO}, {})
    assert len(json.dumps(d)) < 150_000 and len(d["creatives"]) == 3
    c = desk_routes.handle_get(brand, "desk/ad_analytics/combine", {"x": "age", "y": "placement"}, {})
    assert c["ok"] is False


def test_answers_are_cached_until_the_data_changes(brand):
    a = aa.creatives(brand, FROM, TO)
    assert aa.creatives(brand, FROM, TO) is a
    con = duckdb.connect(str(brand / "warehouse.duckdb"))
    con.execute("UPDATE main.meta_daily_insights SET spend = spend + 1 WHERE ad_id = '1' AND date = ?", [TO])
    con.close()
    assert aa.creatives(brand, FROM, TO)["creatives"][0]["spend"] == 10501


def test_text_tags_match_the_creative_intel_skill():
    import importlib.util
    p = Path(__file__).resolve().parents[2] / "agents" / "d2c-meta-media-buyer" / "skills" / "creative-intel" / "scripts" / "creative_stats.py"
    if not p.is_file():
        pytest.skip("creative-intel skill not in this pack")
    keep = list(sys.path)
    try:
        spec = importlib.util.spec_from_file_location("_cs_for_test", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = keep
    for k, rx in aa.TEXT_TAGS.items():
        assert mod.TRAITS[k] == rx, k
