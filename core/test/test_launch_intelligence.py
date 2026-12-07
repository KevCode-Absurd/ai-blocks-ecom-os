"""Autonomous Launch Intelligence & Inline Editability tests (see docs/SPEC.md).

Covers:
1) 1 Story (9:16) + 1 Feed (4:5) -> NEVER Carousel (even if mocked LLM hallucinates 'carousel'),
   routes to 2 disjoint placement-matched ad sets with zero overlap warning.
2) 5 Stories (9:16) + 5 Feed (1:1) -> 'split' mode: 5 individual Story/Reels ads + 1 5-card Feed Carousel.
3) Active sale / BFCM detection from running campaigns + website + creative filenames -> pulls sale name,
   forces launch_mode = 'new_campaign', and suggests schedule end date.
4) Funnel stage <-> audience consistency: TOF NEVER gets retargeting ad sets even after LLM stage override.
5) Schedule validation in launch.check() + auto-pause job creation via scheduler on live create.
6) Value Rules context surfaced from brand's proposals & actions.
7) Strict multi-brand isolation: Brand Alpha's playbooks & sale context never leak into Brand Beta.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from core.console import launch, launch_studio, playbooks, scheduler
from core.memory.warehouse import connect, init_schema


def _png_bytes(width: int, height: int) -> bytes:
    """Minimal valid PNG header with exact (width, height) for pure-Python _image_dims."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    return sig + ihdr


def _seed_brand(
    tmp_path: Path,
    name: str,
    *,
    running_campaign: str = "AB - TOF - Evergreen Broad - 01/11",
    website_offers: list[str] | None = None,
    with_value_rules: bool = False,
) -> Path:
    root = tmp_path / name
    (root / "outputs" / "act").mkdir(parents=True)
    (root / "outputs" / "launch" / "uploads").mkdir(parents=True)
    (root / "playbooks").mkdir(parents=True)
    (root / "outputs" / "act" / "mode.json").write_text(json.dumps({"mode": "read"}), encoding="utf-8")
    (root / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_555000\n", encoding="utf-8")

    site = {
        "url": f"https://{name}.example.com",
        "title": f"{name.title()} Store",
        "offers": website_offers if website_offers is not None else ["Free insured shipping"],
        "trust_signals": ["Certified quality", "Easy 7-day returns"],
        "pages": [{"title": "All Products", "url": f"https://{name}.example.com/collections/all"}],
    }
    (root / "playbooks" / "website_context.json").write_text(json.dumps(site), encoding="utf-8")

    if with_value_rules:
        (root / "outputs" / "value_rules").mkdir(parents=True, exist_ok=True)
        (root / "outputs" / "value_rules" / "proposals.json").write_text(json.dumps({
            "adsets": [{
                "adset_id": "a1",
                "status": "PROPOSE",
                "rules": [
                    {"action": "increase", "pct": 15, "segment": "Women 35-44"},
                    {"action": "decrease", "pct": 20, "segment": "Ages 18-24"},
                ],
            }],
        }), encoding="utf-8")
        (root / "outputs" / "value_rules" / "actions.jsonl").write_text(
            json.dumps({"ticket_id": "VR-1", "adset_id": "a1", "step": "attach", "status": "applied", "rule_set_id": "99887766"}) + "\n",
            encoding="utf-8",
        )

    con = connect(root / "warehouse.duckdb")
    init_schema(con)
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute(
        "CREATE TABLE raw.meta_campaigns (campaign_id VARCHAR, campaign_name VARCHAR, objective VARCHAR, "
        "budget_level VARCHAR, daily_budget DOUBLE, created_time VARCHAR, effective_status VARCHAR)"
    )
    con.execute(
        "INSERT INTO raw.meta_campaigns VALUES ('c1', ?, 'OUTCOME_SALES', 'CBO', 5000, '2026-10-01', 'ACTIVE')",
        [running_campaign],
    )
    con.execute(
        "CREATE TABLE raw.meta_adsets (adset_id VARCHAR, campaign_id VARCHAR, objective VARCHAR, optimization_goal VARCHAR, "
        "conversion_event VARCHAR, attribution_setting VARCHAR, pixel_id VARCHAR, geo_countries VARCHAR, created_time VARCHAR)"
    )
    con.execute(
        "INSERT INTO raw.meta_adsets VALUES ('a1', 'c1', 'OUTCOME_SALES', 'VALUE', 'PURCHASE', '1d_view_7d_click', '999', 'IN', '2026-10-01')"
    )
    con.execute("CREATE TABLE main.adset_audiences (adset_id VARCHAR, audience_type VARCHAR)")
    con.execute("INSERT INTO main.adset_audiences VALUES ('a1', 'broad')")
    con.execute("CREATE TABLE raw.meta_creatives (ad_id VARCHAR, page_id VARCHAR, instagram_user_id VARCHAR)")
    con.execute("INSERT INTO raw.meta_creatives VALUES ('ad1', '555', '777')")
    con.execute("CREATE TABLE raw.meta_ads (ad_id VARCHAR, adset_id VARCHAR, effective_status VARCHAR, created_time VARCHAR)")
    con.execute("INSERT INTO raw.meta_ads VALUES ('ad1', 'a1', 'ACTIVE', '2026-10-01')")
    con.execute("DROP TABLE IF EXISTS main.meta_creatives")
    con.execute(
        "CREATE TABLE main.meta_creatives (ad_id VARCHAR, creative_id VARCHAR, ad_name VARCHAR, format VARCHAR, primary_text VARCHAR, "
        "headline VARCHAR, cta VARCHAR, destination_url VARCHAR, thumbnail_url VARCHAR, image_url VARCHAR, video_lengths_s VARCHAR)"
    )
    con.execute(
        "INSERT INTO main.meta_creatives VALUES ('ad1', 'cr1', 'Hero', 'single_image', 'Handcrafted daily wear', 'Shop now', 'SHOP_NOW', ?, NULL, NULL, NULL)",
        [f"https://{name}.example.com"],
    )
    con.execute(
        "CREATE TABLE raw.meta_audiences (audience_id VARCHAR, name VARCHAR, subtype VARCHAR, delivery_status VARCHAR, "
        "approx_size_lower BIGINT, adsets_including_lifetime_spend_inr DOUBLE, adsets_excluding_n BIGINT, time_created VARCHAR)"
    )
    con.execute("""INSERT INTO raw.meta_audiences VALUES
        ('1001', 'Lookalike 1% Purchasers', 'LOOKALIKE', 'ACTIVE', 800000, 40000, 0, '2026-01-01'),
        ('1002', 'Website Visitors 30d', 'WEBSITE', 'ACTIVE', 25000, 20000, 0, '2026-01-01'),
        ('1003', 'Purchasers 180d', 'WEBSITE', 'ACTIVE', 8000, 0, 5, '2026-01-01')""")
    for day in ("2026-11-20", "2026-11-25", "2026-11-30"):
        for level, eid in (("campaign", "c1"), ("adset", "a1"), ("ad", "ad1")):
            con.execute(
                "INSERT INTO main.meta_daily_insights (date, level, entity_id, entity_name, spend, purchases, purchase_value, attribution_setting) "
                "VALUES (?, ?, ?, ?, 2000, 3, 12000, '7d_click_1d_view')",
                [day, level, eid, eid],
            )
    con.close()
    return root


def _add_upload(root: Path, filename: str, w: int, h: int) -> str:
    p = root / "outputs" / "launch" / "uploads" / filename
    p.write_bytes(_png_bytes(w, h))
    return filename


@pytest.fixture(autouse=True)
def _clean_caches(monkeypatch):
    launch._cache.clear()
    playbooks._LP_STATS_CACHE.clear()
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda root: None)


def test_one_story_and_one_feed_never_carousel_and_routes_disjoint_placements(tmp_path, monkeypatch):
    root = _seed_brand(tmp_path, "brand-alpha")
    u_story = _add_upload(root, "20261201-100000-aa11-Countdown_1_Story.png", 1080, 1920)
    u_post = _add_upload(root, "20261201-100001-bb22-Countdown_1_Post.png", 1080, 1350)

    # Even if Gemini hallucinates recommended_format='carousel' while saying mismatched ratios, guard overrides it!
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda r: "fake-key")
    monkeypatch.setattr(
        launch_studio,
        "_gemini_json",
        lambda key, parts, **kw: {
            "recommended_format": "carousel",
            "confidence": "high",
            "format_reason": "Mismatched aspect ratios (9:16 and 4:5) represent placement-specific variations.",
            "has_defined_order": False,
            "order_reason": "Story first then feed.",
            "ordered_items": [
                {"upload": u_story, "role": "Story Hook", "headline": "Save Today", "subheadline": "Limited Time"},
                {"upload": u_post, "role": "Feed Offer", "headline": "Shop Now", "subheadline": "Best Sellers"},
            ],
        },
    )

    org = launch_studio.organize_creatives(root, {
        "uploads": [u_story, u_post],
        "names": {u_story: "Countdown_1_Story.png", u_post: "Countdown_1_Post.png"},
    })
    assert org["recommended_format"] == "individual"
    assert org["has_mixed_aspects"] is True
    assert org["can_single_carousel"] is False
    assert org["can_split"] is False

    # Turn off LLM for autonomous_plan deterministic structure check
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda r: None)
    plan = launch_studio.autonomous_plan(root, {
        "uploads": [u_story, u_post],
        "names": {u_story: "Countdown_1_Story.png", u_post: "Countdown_1_Post.png"},
        "ad_format": "auto",
    })
    assert plan["ad_format"] == "individual"
    adsets = plan["draft"]["adsets"]
    ads = plan["draft"]["ads"]
    # Default: 1 consolidated Broad TOF ad set containing both creatives (never fragmented into 2 ad sets, never retargeting!)
    assert len(adsets) == 1
    assert adsets[0]["preset"] == "broad"
    assert adsets[0]["aspect_group"] == "mixed"
    assert len(ads) == 2
    assert all(a["format"] == "individual" and a["adset_indexes"] == [0] for a in ads)
    assert any("story" in p for p in adsets[0]["positions"])
    assert any("feed" in p or "stream" in p for p in adsets[0]["positions"])

    # Optional explicit adset_structure="split" creates 2 disjoint placement ad sets with zero overlap warning
    plan_split = launch_studio.autonomous_plan(root, {
        "uploads": [u_story, u_post],
        "names": {u_story: "Countdown_1_Story.png", u_post: "Countdown_1_Post.png"},
        "ad_format": "auto",
        "adset_structure": "split",
    })
    assert len(plan_split["draft"]["adsets"]) == 2
    pos_sets = [set(a["positions"]) for a in plan_split["draft"]["adsets"]]
    assert not (pos_sets[0] & pos_sets[1]), "Split Story/Reels and Feeds placements must be strictly disjoint"
    chk = launch.check(plan_split["draft"], launch.defaults(root))
    assert not any("bid against each other" in w["text"] for w in chk["warnings"])


def test_five_stories_and_five_feed_auto_splits_into_stories_plus_feed_carousel(tmp_path):
    root = _seed_brand(tmp_path, "brand-split")
    stories = [_add_upload(root, f"20261201-10000{i}-a{i}a{i}-Story_{i}.png", 1080, 1920) for i in range(1, 6)]
    feeds = [_add_upload(root, f"20261201-10001{i}-b{i}b{i}-Feed_{i}.png", 1080, 1080) for i in range(1, 6)]
    all_ups = stories + feeds

    org = launch_studio.organize_creatives(root, {"uploads": all_ups})
    assert org["recommended_format"] == "split"
    assert org["has_mixed_aspects"] is True
    assert org["can_split"] is True
    assert org["can_single_carousel"] is False
    assert len(org["placement_groups"]) == 2

    plan = launch_studio.autonomous_plan(root, {"uploads": all_ups, "ad_format": "auto"})
    assert plan["ad_format"] == "split"
    adsets = plan["draft"]["adsets"]
    ads = plan["draft"]["ads"]
    # Consolidated into 1 single Broad TOF ad set by default: 5 individual Story ads + 1 5-card Feed Carousel!
    assert len(adsets) == 1
    assert adsets[0]["preset"] == "broad"
    assert adsets[0]["aspect_group"] == "mixed"

    story_ads = [ad for ad in ads if ad["format"] == "individual"]
    feed_ads = [ad for ad in ads if ad["format"] == "carousel"]
    assert len(story_ads) == 5
    assert all(ad["aspect"] == "9:16" and ad["adset_indexes"] == [0] for ad in story_ads)
    assert len(feed_ads) == 1
    assert feed_ads[0]["adset_indexes"] == [0]
    assert len(feed_ads[0]["cards"]) == 5
    assert feed_ads[0]["multi_share_optimized"] is False


def test_sale_intelligence_pulls_live_bfcm_forces_new_campaign_and_suggests_schedule(tmp_path, monkeypatch):
    root = _seed_brand(
        tmp_path,
        "brand-sale",
        running_campaign="AB - TOF - BFCM Broad Audiences - 26/11",
        website_offers=["Black Friday Sale Live — Up to ₹10,000 Off"],
    )
    u_story = _add_upload(root, "20261201-100000-aa11-Countdown_1_Story.png", 1080, 1920)

    # Even if Playbook #11 default recommends adding to existing campaign, a sale creative MUST force new_campaign!
    monkeypatch.setattr(
        playbooks,
        "existing_vs_new_summary",
        lambda r: {
            "default_mode": "existing_campaign",
            "running_campaigns": [{"campaign_id": "c1", "name": "AB - TOF - BFCM Broad Audiences - 26/11", "daily_spend": 14500, "roas_7d": 4.2}],
        },
    )

    plan = launch_studio.autonomous_plan(root, {
        "uploads": [u_story],
        "names": {u_story: "Countdown_1_Story.png"},
        "note": "",
    })
    sc = plan["sale_context"]
    assert sc["is_sale"] is True
    assert "Black Friday" in (sc["event_name"] or "")
    assert plan["draft"]["campaign"]["launch_mode"] == "new_campaign"
    assert plan["placement_recommendation"]["sale_enforced_new"] is True
    assert "Black Friday" in plan["draft"]["campaign"]["name"] or "BFCM" in plan["draft"]["campaign"]["name"]
    assert "schedule" in plan["draft"]["campaign"]


def test_tof_never_defaults_to_retargeting_even_after_llm_stage_flip(tmp_path, monkeypatch):
    root = _seed_brand(tmp_path, "brand-stage")
    u1 = _add_upload(root, "20261201-100000-aa11-Product_Hero.png", 1080, 1350)

    # Simulate creative scan returning retargeting + LLM flipping stage to TOF
    orig_scan = launch_studio.scan_creatives

    def _fake_scan(r, body):
        res = orig_scan(r, body)
        for s in res["scans"]:
            s["recommended_stage"] = "BOF"
            s["recommended_audience"] = "retargeting"
        return res

    monkeypatch.setattr(launch_studio, "scan_creatives", _fake_scan)
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda r: "fake-key")
    monkeypatch.setattr(
        launch_studio,
        "_gemini_json",
        lambda key, parts, **kw: {
            "campaign_short_name": "Hero Collection",
            "stage": "TOF",
            "primary_texts": [{"label": "Hook", "text": "Discover timeless pieces crafted for every day.", "angle": "craft", "inspired_by": "Playbook"}],
            "headlines": ["Shop The Collection"],
            "descriptions": ["Free shipping"],
            "strategy_summary": "TOF prospecting launch.",
        },
    )

    plan = launch_studio.autonomous_plan(root, {"uploads": [u1]})
    assert plan["draft"]["campaign"]["stage"] == "TOF"
    assert all(a["preset"] != "retargeting" for a in plan["draft"]["adsets"])
    assert plan["draft"]["adsets"][0]["preset"] in ("broad", "lookalike")


def test_schedule_check_and_auto_pause_job_on_live_create(tmp_path):
    root = _seed_brand(tmp_path, "brand-sched", with_value_rules=True)
    u1 = _add_upload(root, "20261201-100000-aa11-Banner.png", 1080, 1080)
    plan = launch_studio.autonomous_plan(root, {"uploads": [u1]})

    # Value rules context surfaced cleanly
    vr = plan["value_rules_context"]
    assert vr["available"] is True
    assert vr["proposal_count"] == 1
    assert vr["known_rule_sets"][0]["rule_set_id"] == "99887766"

    # Invalid schedule (end_date < start_date) blocked by launch.check()
    bad_draft = json.loads(json.dumps(plan["draft"]))
    bad_draft["campaign"]["schedule"] = {
        "start_date": "2026-12-05",
        "end_date": "2026-12-01",
        "end_time": "23:59",
        "auto_pause_on_end": True,
    }
    bad_draft["campaign"]["value_rules"] = {"enabled": True, "mode": "attach_id", "rule_set_id": "not-digits"}
    chk = launch.check(bad_draft, launch.defaults(root))
    assert not chk["ok"]
    assert any("earlier than start date" in e["text"] for e in chk["errors"])
    assert any("numeric" in e["text"] for e in chk["errors"])

    # Live run with end_date + auto_pause_on_end schedules a brand-local pause job via scheduler
    (root / "outputs" / "act" / "mode.json").write_text(json.dumps({"mode": "draft"}), encoding="utf-8")
    calls = [{"ref": "campaign", "tool": "ads_create_campaign", "args": {"ad_account_id": "555000", "campaign_name": "Sale Test", "objective": "OUTCOME_SALES", "buying_type": "AUCTION"}, "status_after": "PAUSED"}]
    (root / "outputs" / "act" / "mcp_queue.json").write_text(json.dumps([{"ticket_id": "LA-20261201-120000-abcd", "calls": calls}]), encoding="utf-8")

    class _FakeRunner:
        def run_call(self, tool, args, cwd=None):
            return {"ok": True, "response": {"campaign_id": "777888999", "is_draft": True}}

    st = launch._run_live_one(
        root,
        "LA-20261201-120000-abcd",
        calls,
        "555000",
        runner=_FakeRunner(),
        name="Sale Test",
        schedule={"start_date": "2026-12-01", "end_date": "2026-12-03", "end_time": "23:59", "auto_pause_on_end": True},
    )
    assert st["status"] == "created"
    assert st["campaign_id"] == "777888999"
    assert st.get("scheduled_auto_pause") is not None
    jobs = scheduler.list_jobs(root)
    assert len(jobs) == 1
    assert jobs[0]["action"] == "pause"
    assert jobs[0]["entity_id"] == "777888999"
    assert jobs[0]["run_at"] == "2026-12-03T23:59:00"


def test_multi_brand_playbook_and_sale_isolation(tmp_path):
    brand_a = _seed_brand(
        tmp_path,
        "brand-one",
        running_campaign="B1 - TOF - Black Friday Sale - 28/11",
        website_offers=["Black Friday Sale — Flat 25% Off"],
    )
    brand_b = _seed_brand(
        tmp_path,
        "brand-two",
        running_campaign="B2 - TOF - Evergreen Core - 10/11",
        website_offers=["Free delivery across India"],
    )
    u_a = _add_upload(brand_a, "20261201-100000-aa11-Countdown_Banner.png", 1080, 1080)
    u_b = _add_upload(brand_b, "20261201-100000-bb22-Evergreen_Product.png", 1080, 1080)

    plan_a = launch_studio.autonomous_plan(brand_a, {"uploads": [u_a], "names": {u_a: "Countdown_Banner.png"}})
    plan_b = launch_studio.autonomous_plan(brand_b, {"uploads": [u_b], "names": {u_b: "Evergreen_Product.png"}})

    assert plan_a["sale_context"]["is_sale"] is True
    assert "Black Friday" in (plan_a["sale_context"]["event_name"] or "")
    assert plan_b["sale_context"]["is_sale"] is False
    assert "Black Friday" not in plan_b["full_name"]
    assert playbooks._dir(brand_a) != playbooks._dir(brand_b)

    # Underscore filename like Countdown_1_Story.png must trigger sale detection even without website sale offers
    sc_u = launch_studio._detect_active_sale_context(
        brand_b, "", [{"upload": "20261201-aa11-Countdown_1_Story.png"}], {"offers": []}, [],
        orig_names={"20261201-aa11-Countdown_1_Story.png": "Countdown_1_Story.png"},
    )
    assert sc_u["is_sale"] is True


def test_local_image_upload_flow_and_stream_json_extraction(tmp_path):
    import hashlib
    from types import SimpleNamespace
    from core.act import mcp_runner

    root = _seed_brand(tmp_path, "brand-upload")
    fn = _add_upload(root, "20261201-120000-ab12-Hero.png", 1080, 1350)
    raw = (root / "outputs" / "launch" / "uploads" / fn).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()

    # 1. Whitelist accepts ads_creative_upload_local_image, ads_finalize_local_ad_image_upload, and carousel cards
    mcp_runner.check_allowed("ads_creative_upload_local_image", {
        "ad_account_id": "555000", "image_name": fn, "mime_type": "image/png",
        "file_size": len(raw), "image_sha256": sha, "media_kind": "image",
    })
    mcp_runner.check_allowed("ads_finalize_local_ad_image_upload", {
        "ad_account_id": "555000", "completion_token": "tok_abc123",
    })
    mcp_runner.check_allowed("ads_create_creative", {
        "ad_account_id": "555000", "page_id": "555", "name": "Carousel", "link_url": "https://example.com",
        "message": "Shop now", "call_to_action_type": "SHOP_NOW",
        "cards": [
            {"image_hash": "hash11111111", "link": "https://example.com/1", "headline": "Card 1"},
            {"image_hash": "hash22222222", "link": "https://example.com/2", "headline": "Card 2"},
        ],
    })

    # 2. mcp_runner._once extracts raw unredacted tool_result from stream-json even when Claude prose redacts it
    stream_lines = "\n".join([
        json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tu_1", "name": mcp_runner.PREFIX + "ads_creative_upload_local_image", "input": {"ad_account_id": "555000"}}]}}),
        json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu_1", "is_error": False, "content": [{"type": "text", "text": json.dumps({"upload_url": "https://rupload.facebook.com/ads_mcp_local_image/sess1", "upload_authorization": "OAuth secret_tok_val"})}]}]}}),
        json.dumps({"type": "result", "is_error": False, "result": '{"ok": true, "tool": "ads_creative_upload_local_image", "response": {"upload_authorization": "[REDACTED]"}}'}),
    ])
    fake_bin = tmp_path / "fake-claude"
    fake_bin.write_text("", encoding="utf-8")
    fake_run = lambda argv, **kw: SimpleNamespace(returncode=0, stdout=stream_lines, stderr="")
    res = mcp_runner._once(
        "ads_creative_upload_local_image",
        {"ad_account_id": "555000", "image_name": fn, "mime_type": "image/png", "file_size": len(raw), "image_sha256": sha, "media_kind": "image"},
        cwd=root, claude_bin=str(fake_bin), timeout=10, run=fake_run,
    )
    assert res["ok"] is True
    assert res["response"]["upload_authorization"] == "OAuth secret_tok_val"

    # 3. launch.upload_media uses ads_creative_upload_local_image -> POST with Authorization -> ads_finalize_local_ad_image_upload
    seen_tools = []
    seen_post = {}

    class _LocalUploadRunner:
        def run_call(self, tool, args, cwd=None):
            seen_tools.append(tool)
            if tool == "ads_creative_upload_local_image":
                assert args["image_sha256"] == sha
                return {"ok": True, "response": {"upload_url": "https://rupload.facebook.com/ads_mcp_local_image/sess1", "upload_authorization": "OAuth test_auth_123"}}
            if tool == "ads_finalize_local_ad_image_upload":
                assert args["completion_token"] == "comp_tok_999"
                return {"ok": True, "response": {"image_hash": "abc123456789"}}
            raise AssertionError(f"unexpected tool {tool}")

    def _fake_post(url, data, headers):
        seen_post.update(url=url, size=len(data), headers=headers)
        return 200, json.dumps({"completion_token": "comp_tok_999"})

    calls = [{"ref": "creative:1", "tool": "ads_create_creative", "args": {"image_hash": f"{{{{upload:{fn}}}}}"}}]
    uploaded = launch.upload_media(root, "555000", calls, _LocalUploadRunner(), post=_fake_post)
    assert uploaded == {fn: "abc123456789"}
    assert seen_tools == ["ads_creative_upload_local_image", "ads_finalize_local_ad_image_upload"]
    assert seen_post["headers"]["Authorization"] == "OAuth test_auth_123"
    assert seen_post["headers"]["Offset"] == "0"
    assert seen_post["headers"]["File_size"] == str(len(raw))

