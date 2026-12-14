"""Unit & integration tests for Predictive Creative Vector Simulator (PRDs 13–16).

Runs completely offline (ECOMOS_AI_OFF=1) against a synthetic brand workspace in tmp_path.
Covers:
- PRD 13: Dual-space vector store (v_sem, v_perf, v_joint), 3D/2D SVD basis, strict cutoff_date isolation,
          strict open-entity rule (spend > 0 on cutoff_date), Ad->AdSet->Campaign roll-up, 30d backtest.
- PRD 14: Live composite forecasting, bottom-up additivity, own-performance overweighting, budget sweep, single-ad isolation.
- PRD 15: Single & batch creative upload simulation, live 3D vector projection, Meta winner-take-most aggregation,
          empirical With vs Without Optimizations split.
- PRD 16: Multi-source proposed campaigns, Proposed vs Account Baseline +% lift, interactive budget/audience tuning.
- Console API routes in `core/console/sim_v2_routes.py` via `desk_routes`.
"""

from __future__ import annotations

import base64
import struct
import zlib
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from core.console import desk_routes
from core.sim import live_forecast, proposed_sim, upload_sim, vector_store


def _make_png(width: int, height: int) -> bytes:
    """Minimal valid RGB PNG bytes of arbitrary dimensions."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x90\x60\xd0" * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")


@pytest.fixture()
def synth_brand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ECOMOS_AI_OFF", "1")
    root = tmp_path / "demo-brand"
    root.mkdir(parents=True)
    (root / "workspace.yaml").write_text("currency: INR\ngross_margin: 0.40\n", encoding="utf-8")

    wh = root / "warehouse.duckdb"
    con = duckdb.connect(str(wh))
    con.execute("""
        CREATE TABLE meta_daily_insights (
            date DATE, level VARCHAR, entity_id VARCHAR, entity_name VARCHAR,
            campaign_id VARCHAR, adset_id VARCHAR, ad_id VARCHAR, attribution_setting VARCHAR,
            spend DOUBLE, impressions DOUBLE, reach DOUBLE, frequency DOUBLE,
            link_clicks DOUBLE, landing_page_views DOUBLE, add_to_cart DOUBLE,
            initiate_checkout DOUBLE, purchases DOUBLE, purchase_value DOUBLE,
            video_3s_plays DOUBLE, thruplays DOUBLE, is_promo_day BOOLEAN,
            promo_event VARCHAR, confounder_type VARCHAR, discount_pct DOUBLE
        )
    """)
    con.execute("""
        CREATE TABLE meta_creatives (
            ad_id VARCHAR, creative_id VARCHAR, ad_name VARCHAR, adset_id VARCHAR,
            campaign_id VARCHAR, campaign_name VARCHAR, format VARCHAR, object_type VARCHAR,
            primary_text VARCHAR, headline VARCHAR, description VARCHAR, cta VARCHAR,
            destination_url VARCHAR, n_images INTEGER, n_videos INTEGER, n_carousel_cards INTEGER,
            video_ids VARCHAR, video_lengths_s DOUBLE, image_url VARCHAR, thumbnail_url VARCHAR
        )
    """)
    con.execute("""
        CREATE TABLE ad_elements (
            ad_id VARCHAR, adset_id VARCHAR, campaign_id VARCHAR, format VARCHAR,
            video_lengths_s DOUBLE, cta_button VARCHAR, asset_id VARCHAR,
            el_angle VARCHAR, el_aspect_ratio VARCHAR, el_brand_fit_score DOUBLE,
            el_thumb_stop_score DOUBLE, el_product_clarity_score DOUBLE,
            el_v2_shoot_style VARCHAR, el_v2_shot_type VARCHAR, el_v2_setting VARCHAR,
            el_v2_styling VARCHAR, el_v2_product_scale VARCHAR, el_v2_talent_gender VARCHAR,
            el_v2_text_overlay_type VARCHAR, el_hook_type VARCHAR, el_offer_type VARCHAR
        )
    """)
    con.execute("""
        CREATE TABLE adset_audiences (
            adset_id VARCHAR, adset_name VARCHAR, campaign_id VARCHAR, campaign_name VARCHAR,
            audience_type VARCHAR, funnel_stage VARCHAR, gender_target VARCHAR,
            advantage_audience BOOLEAN, lookalike_width VARCHAR, lal_stacked BOOLEAN,
            n_custom_audiences INTEGER, n_lookalikes INTEGER, has_interests BOOLEAN,
            lal_seed VARCHAR, lal_width VARCHAR, n_interests INTEGER, interest_stack VARCHAR,
            age_min INTEGER, age_max INTEGER, age_range VARCHAR, placements VARCHAR,
            retarget_window_days INTEGER, excludes_buyers BOOLEAN, optimisation VARCHAR,
            budget_level VARCHAR, catalogue BOOLEAN
        )
    """)
    con.execute("""
        CREATE TABLE meta_activity_log (
            row_key VARCHAR, event_time VARCHAR, event_type VARCHAR, actor_id VARCHAR,
            actor_name VARCHAR, application_name VARCHAR, object_id VARCHAR, object_name VARCHAR,
            campaign_id VARCHAR, change_type VARCHAR, old_value VARCHAR, new_value VARCHAR
        )
    """)

    start = date(2026, 9, 1)
    n_days = 75  # 2026-09-01 .. 2026-11-14 (enough for 30d backtest!)

    # 8 ads across 4 adsets and 3 campaigns:
    # - Camp 1 (OPEN on final day): 2 adsets, 4 ads (2 evergreen, 1 fast burner, 1 sub-breakeven)
    # - Camp 2 (PAUSED 5 days before final day): MUST NOT be marked is_live!
    # - Camp 3 (Historical BOF retargeting winner, paused 10 days before final day)
    ads_spec = [
        ("ad1", "Hero Studio Carousel", "as1", "Broad Women 25-44", "c1", "TOF Evergreen", "carousel", "product_showcase", "4:5", "broad", "TOF", "women only", "25-44", "manual", 3000.0, 4.2, 0.002, 0, n_days),
        ("ad2", "UGC Founder Story Reel", "as1", "Broad Women 25-44", "c1", "TOF Evergreen", "video", "social_proof", "9:16", "broad", "TOF", "women only", "25-44", "manual", 2200.0, 3.8, 0.004, 0, n_days),
        ("ad3", "Flash Offer Static", "as2", "Lookalike 2%", "c1", "TOF Evergreen", "single_image", "offer_promo", "4:5", "lookalike", "TOF", "women only", "25-44", "manual", 1800.0, 4.8, 0.025, 0, n_days),
        ("ad4", "Generic Catalog Card", "as2", "Lookalike 2%", "c1", "TOF Evergreen", "single_image", "product_showcase", "1:1", "lookalike", "TOF", "all genders", "18-65", "auto", 1200.0, 1.4, 0.012, 0, n_days),
        ("ad5", "Ended Promo Video", "as3", "Promo Broad", "c2", "TOF Promo Ended", "video", "offer_promo", "9:16", "broad", "TOF", "all genders", "18-65", "auto", 2500.0, 3.5, 0.015, 0, n_days - 5),
        ("ad6", "Ended Promo Static", "as3", "Promo Broad", "c2", "TOF Promo Ended", "single_image", "offer_promo", "1:1", "broad", "TOF", "all genders", "18-65", "auto", 1500.0, 2.2, 0.010, 0, n_days - 5),
        ("ad7", "Retarget Review Carousel", "as4", "BOF Viewers 30d", "c3", "BOF Retarget", "carousel", "social_proof", "4:5", "retargeting", "BOF", "women only", "25-44", "manual", 1400.0, 5.4, 0.003, 0, n_days - 10),
        ("ad8", "Retarget Bestseller Static", "as4", "BOF Viewers 30d", "c3", "BOF Retarget", "single_image", "social_proof", "4:5", "retargeting", "BOF", "women only", "25-44", "manual", 1300.0, 5.1, 0.004, 0, n_days - 10),
    ]

    daily_rows = []
    seen_adsets = set()
    for (aid, aname, asid, asname, cid, cname, fmt, angle, aspect, aud_t, stage, gen, age_r, plc,
         base_sp, base_roas, decay, d_start, d_end) in ads_spec:
        con.execute(
            "INSERT INTO meta_creatives VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [aid, f"cr_{aid}", aname, asid, cid, cname, fmt, "SHARE",
             f"Shop {aname} crafted for everyday wear", aname, "Fast shipping", "SHOP_NOW",
             "https://example.test", 1, 1 if fmt == "video" else 0, 3 if fmt == "carousel" else 0,
             "", 15.0 if fmt == "video" else 0.0, "", ""],
        )
        con.execute(
            "INSERT INTO ad_elements VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [aid, asid, cid, fmt, 15.0 if fmt == "video" else 0.0, "SHOP_NOW", f"ast_{aid}",
             angle, aspect, 8.0, 7.5, 8.2, "studio", "close_up", "indoor", "minimal",
             "medium", "female", "headline_badge", "question", "percent_off" if "Offer" in aname else "none"],
        )
        if asid not in seen_adsets:
            seen_adsets.add(asid)
            lo_a, hi_a = (int(x) for x in age_r.split("-"))
            con.execute(
                "INSERT INTO adset_audiences VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [asid, asname, cid, cname, aud_t, stage, gen, False, "2%", False, 1, 1, False,
                 "", "2%", 0, "", lo_a, hi_a, age_r, plc, 30 if aud_t == "retargeting" else 0,
                 True, "OFFSITE_CONVERSIONS", "campaign", False],
            )
        for d_off in range(d_start, d_end):
            dt = start + timedelta(days=d_off)
            sp = base_sp * (1.0 + 0.2 * ((d_off % 7) - 3) / 3.0)
            ro = max(0.4, base_roas * (2.718281828 ** (-decay * d_off)))
            rv = sp * ro
            purch = max(1.0, rv / 2500.0)
            impr = sp * 12.0
            clk = impr * 0.018
            freq = 1.1 + 0.03 * d_off
            daily_rows.append((
                dt, "ad", aid, aname, cid, asid, aid, "7d_click",
                sp, impr, impr / freq, freq, clk, clk * 0.8, clk * 0.2, clk * 0.1,
                purch, rv, impr * 0.2, impr * 0.08, False, None, None, 0.0,
            ))

    con.executemany("INSERT INTO meta_daily_insights VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", daily_rows)
    # Roll up adset and campaign daily rows directly from ad rows
    con.execute("""
        INSERT INTO meta_daily_insights
        SELECT date, 'adset', adset_id, ANY_VALUE(adset_id), ANY_VALUE(campaign_id), adset_id, NULL, '7d_click',
               SUM(spend), SUM(impressions), SUM(reach), AVG(frequency), SUM(link_clicks), SUM(landing_page_views),
               SUM(add_to_cart), SUM(initiate_checkout), SUM(purchases), SUM(purchase_value),
               SUM(video_3s_plays), SUM(thruplays), FALSE, NULL, NULL, 0.0
        FROM meta_daily_insights WHERE level='ad' GROUP BY date, adset_id
    """)
    con.execute("""
        INSERT INTO meta_daily_insights
        SELECT date, 'campaign', campaign_id, ANY_VALUE(campaign_id), campaign_id, NULL, NULL, '7d_click',
               SUM(spend), SUM(impressions), SUM(reach), AVG(frequency), SUM(link_clicks), SUM(landing_page_views),
               SUM(add_to_cart), SUM(initiate_checkout), SUM(purchases), SUM(purchase_value),
               SUM(video_3s_plays), SUM(thruplays), FALSE, NULL, NULL, 0.0
        FROM meta_daily_insights WHERE level='ad' GROUP BY date, campaign_id
    """)
    con.execute(
        "INSERT INTO meta_activity_log VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ["rk1", "2026-10-15T10:00:00", "update_ad_set_budget", "u1", "owner", "ads", "as1", "Broad", "c1", "update_budget", "4000", "5200"],
    )
    con.close()
    return root


def test_prd13_vector_store_strict_open_and_cutoff(synth_brand: Path):
    st = vector_store.build_vector_store(synth_brand, refresh=True, allow_api=False)
    m = st["meta"]
    assert m["cutoff_date"] == "2026-11-14"
    assert m["n_ads"] == 8
    assert m["n_adsets"] == 4
    assert m["n_campaigns"] == 3
    # Strict open rule: ONLY c1 (4 ads, 2 adsets) spent money on 2026-11-14; c2 ended 5 days earlier!
    assert m["n_live_campaigns"] == 1
    assert m["n_live_adsets"] == 2
    assert m["n_live_ads"] == 4

    # Companion DuckDB mirror persisted cleanly
    assert (synth_brand / "outputs/sim_v2/vectors.duckdb").exists()

    # Dual-space neighbors return both semantic and performance similarity
    nb = vector_store.query_neighbors(st, entity_id="ad1", level="ad", space="joint", limit=5)
    assert len(nb["neighbors"]) == 5
    assert nb["neighbors"][0]["sem_similarity"] is not None
    assert nb["neighbors"][0]["perf_similarity"] is not None

    # 30-day walk-forward backtest runs strictly pre-cutoff
    bt = vector_store.run_backtest_30d(synth_brand)
    assert bt["available"] is True
    assert bt["cutoff_date"] == "2026-10-15"
    assert bt["n_evaluated_ads"] >= 4


def test_prd14_live_composite_additivity_and_single_ad(synth_brand: Path):
    ov = live_forecast.get_live_overview(synth_brand, horizon_days=30)
    assert ov["summary"]["live_campaigns"] == 1
    assert ov["summary"]["live_adsets"] == 2
    assert ov["summary"]["live_ads"] == 4
    assert len(ov["campaigns"]) == 1

    # Composite campaign forecast equals sum of constituent ads
    fc = live_forecast.forecast_entity(synth_brand, entity_id="c1", level="campaign", daily_budget=10000.0, horizon_days=30)
    assert len(fc["trajectory"]) == 30
    assert len(fc["constituents"]) == 4
    sum_const_rev = sum(c["projected_revenue"] for c in fc["constituents"])
    assert abs(sum_const_rev - fc["totals"]["total_revenue"]) < 2.0
    assert fc["weights"]["own_weight"] > 0.5

    # Single-ad isolation works independently
    ad_fc = live_forecast.forecast_entity(synth_brand, entity_id="ad1", level="ad", budget_mult=1.5, horizon_days=14)
    assert ad_fc["level"] == "ad"
    assert len(ad_fc["trajectory"]) == 14
    assert ad_fc["trajectory"][0]["roas_p20"] <= ad_fc["trajectory"][0]["roas"] <= ad_fc["trajectory"][0]["roas_p80"]


def test_prd15_upload_single_and_batch_with_vs_without_opt(synth_brand: Path):
    post_b64 = base64.b64encode(_make_png(108, 135)).decode("ascii")   # 4:5
    story_b64 = base64.b64encode(_make_png(108, 192)).decode("ascii")  # 9:16
    res = upload_sim.simulate_upload(
        synth_brand,
        files=[
            {"name": "Hero_Post.png", "mime": "image/png", "data_b64": post_b64},
            {"name": "Hero_Story.png", "mime": "image/png", "data_b64": story_b64},
        ],
        daily_budget=6000.0,
        horizon_days=30,
        allow_api=False,
    )
    assert len(res["creatives"]) == 2
    assert res["creatives"][0]["aspect_ratio"] == "4:5"
    assert res["creatives"][1]["aspect_ratio"] == "9:16"
    # Optimization split strictly improves ROAS & GP
    cons = res["consolidated"]
    assert cons["with_opt"]["roas"] > cons["without_opt"]["roas"]
    assert cons["delta"]["extra_gp"] > 0
    assert abs(sum(a["share_pct"] for a in cons["spend_allocation"]) - 100.0) < 0.5
    assert len(res["optimization_plan"]["levers"]) == 5


def test_prd16_proposed_campaigns_vs_baseline(synth_brand: Path):
    pr = proposed_sim.get_proposed_campaigns(synth_brand, horizon_days=30, allow_api=False)
    assert pr["baseline"]["baseline_roas"] > 0
    assert len(pr["proposals"]) >= 1
    p0 = pr["proposals"][0]
    assert len(p0["trajectory"]) == 30
    assert len(p0["budget_tiers"]) == 5
    assert "roas_lift_pct" in p0["summary"]
    assert p0["launch_blueprint"]["enhancements_off"] is True

    # Interactive re-simulation
    re_sim = proposed_sim.simulate_proposed_campaign(
        synth_brand,
        proposal_id=p0["proposal_id"],
        daily_budget=5000.0,
        horizon_days=14,
        audience_type="retargeting",
        allow_api=False,
    )
    assert len(re_sim["proposal"]["trajectory"]) == 14
    assert re_sim["proposal"]["simulated_daily_budget"] == 5000.0


def test_desk_routes_registered(synth_brand: Path):
    desk_routes.load()
    for p in ("desk/sim2/space", "desk/sim2/neighbors", "desk/sim2/live", "desk/sim2/sample_files", "desk/sim2/proposed"):
        assert p in desk_routes.GET
    for p in ("desk/sim2/live/forecast", "desk/sim2/upload/simulate", "desk/sim2/proposed/simulate"):
        assert p in desk_routes.POST

    sp = desk_routes.handle_get(synth_brand, "desk/sim2/space", {"space": "joint", "level": "ad"}, {"by": "test", "nomoney": False})
    assert sp["meta"]["n_ads"] == 8


def test_files_to_test_come_from_the_brands_own_folder(tmp_path):
    from core.sim.upload_sim import list_sample_creatives
    d = tmp_path / "inputs" / "new_creatives"
    d.mkdir(parents=True)
    (d / "fresh_hook.png").write_bytes(b"\x89PNG")
    assert [f["name"] for f in list_sample_creatives(tmp_path)] == ["fresh_hook.png"]
