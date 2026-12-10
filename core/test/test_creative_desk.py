"""Unit & route tests for Phase 2 Creative Desk (Static Ads, 6-Stage Video Pipeline & Influencers)."""

from __future__ import annotations

import base64
import csv
import io
import json
import re
from pathlib import Path

import pytest

from core.console import desk_routes
from core.engine import brand_brain, coherence, creative_desk, google_ads_desk


def _collect_em_dashes(obj, prefix: str = "root") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, str):
        if "\u2014" in obj:
            hits.append(f"{prefix}: {obj[:80]}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_collect_em_dashes(v, f"{prefix}[{i}]"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            hits.extend(_collect_em_dashes(v, f"{prefix}.{k}"))
    return hits


def _seed_example_brand(root: Path) -> Path:
    """Create a generic offline Brand Brain fixture (`example-brand`) with assets and guardrails."""
    brand_brain.ensure_structure(root)
    (root / "brand_brain.json").write_text(json.dumps({
        "schema_version": "0.1",
        "brand_id": "example-brand",
        "identity": {
            "name": "Example Craft",
            "store_domain": "example-brand.example",
            "store_platform": "shopify",
            "currency": "INR",
            "market": "india_prepaid",
            "category": "home kitchenware",
        },
        "catalog": {"hero_skus": ["Example Insulated Tumbler"], "gateway_skus": ["Example Travel Carafe"]},
    }), encoding="utf-8")

    files = {
        "README.md": "# Example Craft Brand Brain\n\n> Last updated: 2026-12-01\n\nRead `recent-changes.md` and `brain.md` first.\n",
        "brand-guidelines.md": (
            "# Brand Guidelines: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Brand Overview\n\n"
            "- **Brand Story**: Example Craft builds durable daily drinkware for busy mornings.\n"
            "- **Website**: https://example-brand.example\n"
            "- **Category**: Home kitchenware\n\n"
            "## Brand Voice & Tone\n\n"
            "- **Personality**: Candid, grounded, specific\n"
            "- **Writes like**: A practical product designer\n\n"
            "### Voice Don'ts\n"
            "- Never claim unbreakable\n"
            "- Never use em dashes\n\n"
            "## Visual Identity\n\n"
            "### Color Palette\n"
            "| Color | Hex | Role |\n"
            "|-------|-----|------|\n"
            "| Cobalt Ink | #2541B2 | Primary accent |\n"
            "| Oat Canvas | #F7F5F0 | Background |\n\n"
            "### Typography\n"
            "- **Headings**: Geometric Sans Bold\n"
            "- **Body**: Clean Modern Sans\n\n"
            "## Unique Selling Propositions\n\n"
            "1. Vacuum-sealed double wall keeps drinks cold 18 hours\n"
            "2. Leakproof silicone gasket lid built for commutes\n"
            "3. Matte powder coat that resists daily scuffs\n\n"
            "## Brand Guardrails\n\n"
            "- **Never say**: unbreakable or miracle insulation\n"
            "- **Never use em dashes** in any copy.\n\n"
            "## Key Phrases & Taglines\n\n"
            '- "Built for real commutes"\n'
            '- "Cold on your last sip"\n'
        ),
        "products-and-positioning.md": (
            "# Products & Positioning: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Pricing Summary\n\n"
            "| Metric | Value |\n"
            "|--------|-------|\n"
            "| Price range | Rs 990 to Rs 2,990 |\n"
            "| Hero product | Example Insulated Tumbler |\n\n"
            "## Product Catalog\n\n"
            "### Example Insulated Tumbler\n"
            "- **Price**: Rs 1,490\n"
            "- **URL**: https://example-brand.example/products/insulated-tumbler\n"
            "- **What it is**: 500ml stainless double-wall insulated travel tumbler.\n"
            "- **Key features**: 18h cold hold, leakproof twist gasket, cupholder base\n"
            "- **Who buys it**: Daily commuters and desk workers\n"
            "- **Core benefit**: Zero condensation and icy water through late afternoon\n"
            "- **Positioning angle**: The leakproof commuter tumbler built for long days\n\n"
            "### Example Ceramic French Press\n"
            "- **Price**: Rs 2,490\n"
            "- **URL**: https://example-brand.example/products/french-press\n"
            "- **What it is**: Double-walled ceramic countertop coffee brewer.\n"
            "- **Key features**: Coarse mesh steel filter, heat-retaining ceramic body\n"
            "- **Who buys it**: Slow morning home coffee brewers\n"
            "- **Core benefit**: Full-bodied coffee that stays hot on the table\n"
            "- **Positioning angle**: Cafe-grade brew without plastic contact\n"
        ),
        "customer-avatars.md": (
            "# Customer Avatars: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            '## Avatar 1: "The Daily Commuter"\n'
            "*Carries coffee and water between home, transit, and desk*\n"
            "*Represents approximately 70% of the customer base | Emotional intensity: high*\n\n"
            "### Grounded In\n"
            '- "Survived an hour subway bag toss without a single drop leaking." (Dev P, verified review)\n'
            '- "Ice from 8 AM is still clinking at 5 PM." (Neha T, verified review)\n\n'
            "### Who They Are\n"
            "- **Age**: 25 to 38\n\n"
            "### Why They Buy This Product\n"
            "- **Primary pain point**: Cheap travel cups sweat on laptops and leak in bags\n"
            "- **Emotional driver**: Hassle-free morning commute\n\n"
            "### What Almost Stops Them\n"
            "| Objection | What overcomes it |\n"
            "|-----------|------------------|\n"
            '| "Will the lid leak sideways?" | Pressure-tested silicone lock with 30-day return guarantee |\n\n'
            "### How to Talk to This Person\n"
            "- **Tone**: Direct, practical, zero fluff\n"
            '- **Hooks that work**: "Still icy at 5 PM", "Zero bag leaks"\n'
        ),
        "competitors.md": "# Competitors: Example Craft\n\n> Last updated: 2026-12-01\n\n- Generic Flasks: thin seals and rattling lids.\n",
        "brain.md": (
            "# Example Craft Brain\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## About This Brand\n\nPractical insulated drinkware studio.\n\n"
            "## Brand Diagnosis\n\n"
            "Example Craft converts best with leakproof bag-toss proof and morning commute demos.\n\n"
            "- **Market awareness level**: Problem Aware\n"
            "- **Highest-intensity persona**: The Daily Commuter (70%, high)\n"
            "- **Biggest opportunity**: Contrast leakproof gasket reliability vs generic tumblers\n"
        ),
        "recent-changes.md": (
            "# Recent Changes: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Change Log\n\n"
            "| Date | Type | Description |\n"
            "|------|------|-------------|\n"
            "| 2026-12-01 | Setup | Initialized example-brand |\n"
        ),
        "winning-ads.md": (
            "# Winning Ads: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Ad 1: Bag Shake Leak Test\n\n"
            "- **Format**: Static\n"
            '- **Hook / Headline**: "No more coffee leaks on your notebook"\n'
            "- **Visual**: Split frame wet laptop bag vs dry desk tumbler\n"
            "- **Why it worked**: Concrete daily pain point in 1 second\n"
            "- **Takeaway**: Lead with tangible leakproof contrast\n"
        ),
        ".claude/CLAUDE.md": "# Example Craft Rules\n\nNever use em dashes.\n",
    }
    for fname, content in files.items():
        brand_brain.write_file(root, fname, content, auto_strip_em_dash=True, log_change=False)

    asset_dir = root / "brand_brain" / "assets" / "Example Insulated Tumbler"
    asset_dir.mkdir(parents=True, exist_ok=True)
    (asset_dir / "01_tumbler_cobalt.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"TUMBLER" * 8)
    return root


def test_static_modes_render_and_launch_handoff(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # 1. All 4 static modes
    b_sprint = creative_desk.generate_static_batch(
        root, mode="static_sprint", count=6, angle="Commute leak test \u2014 zero mess", use_ai=False,
    )
    assert b_sprint["ok"] is True
    assert len(b_sprint["items"]) == 6
    stages = {it["awareness_stage"] for it in b_sprint["items"]}
    assert stages == set(creative_desk.AWARENESS_STAGES)
    assert "#2541B2" in b_sprint["items"][0]["prompt_nano_banana"]

    b_winner = creative_desk.generate_static_batch(root, mode="recreate_winner", count=4, use_ai=False)
    assert b_winner["ok"] is True
    assert "Bag Shake Leak Test" in b_winner["items"][0]["visual_dna"]["source_ad"]

    b_pdp = creative_desk.generate_static_batch(root, mode="pdp_factory", use_ai=False)
    assert len(b_pdp["items"]) == 12
    assert b_pdp["items"][0]["layout_type"].startswith("PDP 01:")
    assert b_pdp["items"][11]["layout_type"].startswith("PDP 12:")

    b_photo = creative_desk.generate_static_batch(root, mode="photoshoot", count=5, use_ai=False)
    assert len(b_photo["items"]) == 5
    assert b_photo["items"][0]["layout_type"].startswith("Shoot:")

    # 2. Offline render returns prompt_only cleanly when no API key exists
    first_id = b_sprint["items"][0]["id"]
    off_res = creative_desk.render_static_asset(root, first_id)
    assert off_res["ok"] is False and off_res["status"] == "prompt_only"

    # 3. Mocked Gemini PNG render writes file & updates item
    (root / ".env").write_text("GEMINI_API_KEY=fake-gemini-key\n", encoding="utf-8")
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"RENDERED" * 10
    seen_urls: list[str] = []

    def mock_img_fetcher(url, payload=None, headers=None, method="POST"):
        seen_urls.append(url)
        return 200, json.dumps({"predictions": [{"bytesBase64Encoded": base64.b64encode(png_bytes).decode()}]}).encode(), "application/json"

    ren_res = creative_desk.render_static_asset(root, first_id, provider="gemini", fetcher=mock_img_fetcher)
    assert ren_res["ok"] is True
    assert ren_res["status"] == "rendered"
    assert ren_res["provider"] == "gemini"
    assert seen_urls and "generativelanguage.googleapis.com" in seen_urls[0]
    saved_media = creative_desk.resolve_safe_media_path(root, ren_res["path"])
    assert saved_media.read_bytes() == png_bytes

    # 4. Send static to launch
    handoff = creative_desk.send_static_to_launch(root, [first_id])
    assert handoff["ok"] is True
    assert handoff["draft_id"].startswith("d")
    assert len(handoff["staged_uploads"]) == 1
    assert (root / "outputs" / "launch" / "drafts" / f"{handoff['draft_id']}.json").is_file()
    assert (root / "outputs" / "launch" / "uploads" / handoff["staged_uploads"][0]).is_file()
    assert "Creative Handoff" in brand_brain.read_file(root, "recent-changes.md")["content"]

    assert _collect_em_dashes([b_sprint, b_winner, b_pdp, b_photo, ren_res, handoff]) == []


def test_media_and_avatar_path_traversal_guards(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    (root / "secret.txt").write_text("PRIVATE_DATA", encoding="utf-8")
    (root / "outputs" / "creative_desk" / "media").mkdir(parents=True, exist_ok=True)
    (root / "outputs" / "creative_desk" / "media" / "ok.png").write_bytes(b"\x89PNG\r\n\x1a\n123")

    assert creative_desk.resolve_safe_media_path(root, "media/ok.png").name == "ok.png"

    for bad in (
        "",
        "../secret.txt",
        "../../secret.txt",
        "media/../../../secret.txt",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "media/missing.png",
        "static_studio.json",
    ):
        with pytest.raises(ValueError):
            creative_desk.resolve_safe_media_path(root, bad)

    # Avatar upload valid & traversal guard
    png = b"\x89PNG\r\n\x1a\n" + b"AVATAR" * 8
    av = creative_desk.upload_avatar(root, "creator_headshot.png", png, display_name="Maya Test")
    assert av["image_path"].startswith("avatars/")
    assert creative_desk.resolve_safe_media_path(root, av["image_path"]).read_bytes() == png

    for bad_fn in ("../evil.png", "../../secret.png", "sub/avatar.png", "C:\\evil.png", "bad.exe"):
        with pytest.raises(ValueError):
            creative_desk.upload_avatar(root, bad_fn, png)


def test_video_6_stage_pipeline_5s_beats_and_render(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # Verify exact contiguous 5s beat slicing for 15s, 30s, 45s
    for dur, exp_beats in ((15, 3), (30, 6), (45, 9)):
        p = creative_desk.create_video_project(
            root, source_mode="scratch", title=f"Tumbler {dur}s \u2014 Test", duration_sec=dur, style="ugc",
        )
        sb = p["stages"]["storyboard"]
        assert len(sb) == exp_beats
        for i, beat in enumerate(sb):
            assert beat["start_sec"] == i * 5
            assert beat["end_sec"] == (i + 1) * 5
            assert beat["time_range"] == f"{i * 5}-{(i + 1) * 5}s"
        assert _collect_em_dashes(p) == []

    # Full 6-stage progression on a pasted script with em dashes
    proj = creative_desk.create_video_project(
        root,
        source_mode="paste",
        title="Paste Commute Test \u2014 V1",
        duration_sec=30,
        style="ugc",
        raw_script=(
            "Wait \u2014 stop carrying cups that leak on your laptop.\n"
            "My old travel mug soaked my bag twice last month.\n"
            "Then I switched to Example Insulated Tumbler with a twist silicone gasket.\n"
            "Zero spills on the train and still cold at 5 PM.\n"
            "Grab yours on the site today."
        ),
    )
    pid = proj["id"]
    assert proj["current_stage"] == 1
    # UGC banned word enforcement ("cinematic" must not appear)
    assert "cinematic" not in proj["stages"]["prompts_and_render"]["full_seedance_package"].lower()

    # Stage 1 edit
    proj = creative_desk.advance_video_stage(root, pid, 1, {"spoken_script": "Line 1 \u2014 hook.\nLine 2 setup.\nLine 3 demo.\nLine 4 turn.\nLine 5 CTA."})
    assert "\u2014" not in proj["stages"]["script"]["spoken_script"]

    # Stage 2 custom avatar upload & select
    av = creative_desk.upload_avatar(root, "creator.png", b"\x89PNG\r\n\x1a\n" + b"1" * 16, display_name="Studio Host")
    proj = creative_desk.advance_video_stage(root, pid, 2, {"avatar_id": av["id"]})
    assert proj["stages"]["avatar"]["selected_avatar_id"] == av["id"]

    # Stage 3 style switch (podcast -> two hosts in stage 4 character sheets)
    proj = creative_desk.advance_video_stage(root, pid, 3, {"style": "podcast"})
    assert proj["style"] == "podcast"
    assert len(proj["stages"]["character_sheets"]) >= 3

    # Stage 4 regenerate character sheets
    proj = creative_desk.advance_video_stage(root, pid, 4, {"regenerate": True})
    assert proj["current_stage"] == 4

    # Stage 5 storyboard update
    sb_edit = list(proj["stages"]["storyboard"])
    sb_edit[0]["dialogue_vo"] = "Wait \u2014 did your cup leak again?"
    proj = creative_desk.advance_video_stage(root, pid, 5, {"storyboard": sb_edit})
    assert proj["current_stage"] == 5
    assert "\u2014" not in proj["stages"]["storyboard"][0]["dialogue_vo"]

    # Stage 6 prompts check across all 4 video models
    proj = creative_desk.advance_video_stage(root, pid, 6, {"regenerate": True})
    assert proj["current_stage"] == 6
    b0_prompts = proj["stages"]["prompts_and_render"]["per_beat"][0]
    for model_key in ("seedance", "higgsfield", "veo3", "kling"):
        assert model_key in b0_prompts and len(b0_prompts[model_key]) > 40

    # Render clip: missing API key returns clean prompt fallback
    miss = creative_desk.render_video_clip(root, pid, beat_index=0, provider="seedance")
    assert miss["ok"] is False and miss["status"] == "missing_api_key"

    # Mocked Seedance MP4 render
    (root / ".env").write_text(
        "SEEDANCE_API_KEY=sd-test\nHIGGSFIELD_API_KEY=hf-test\nVEO_API_KEY=veo-test\nKLING_API_KEY=kl-test\n",
        encoding="utf-8",
    )
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32

    def mock_video_fetcher(url, payload=None, headers=None, method="POST"):
        if "seedance" in url:
            return 200, fake_mp4, "video/mp4"
        if "higgsfield" in url:
            return 200, json.dumps({"video_url": "https://cdn.example-brand.example/clip1.mp4"}).encode(), "application/json"
        if "generativelanguage" in url:
            return 200, json.dumps({"name": "operations/veo-job-123"}).encode(), "application/json"
        return 200, json.dumps({"task_id": "kling-job-99"}).encode(), "application/json"

    r_sd = creative_desk.render_video_clip(root, pid, beat_index=0, provider="seedance", fetcher=mock_video_fetcher)
    assert r_sd["ok"] is True and r_sd["status"] == "rendered"
    assert creative_desk.resolve_safe_media_path(root, r_sd["clip_path"]).read_bytes() == fake_mp4

    r_hf = creative_desk.render_video_clip(root, pid, beat_index=1, provider="higgsfield", fetcher=mock_video_fetcher)
    assert r_hf["ok"] is True and r_hf["clip_url"].endswith("clip1.mp4")

    r_veo = creative_desk.render_video_clip(root, pid, beat_index=2, provider="veo", fetcher=mock_video_fetcher)
    assert r_veo["ok"] is True and r_veo["status"] == "queued" and r_veo["job_id"] == "operations/veo-job-123"

    r_kl = creative_desk.render_video_clip(root, pid, beat_index=3, provider="kling", fetcher=mock_video_fetcher)
    assert r_kl["ok"] is True and r_kl["status"] == "queued" and r_kl["job_id"] == "kling-job-99"

    # Send video to launch
    vh = creative_desk.send_video_to_launch(root, pid)
    assert vh["ok"] is True
    assert len(vh["staged_uploads"]) == 1
    assert _collect_em_dashes([proj, r_sd, vh]) == []


def test_influencer_discovery_analysis_deals_and_contracts(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # 1. No scraper connected: nothing is made up, the run says so
    disc = creative_desk.discover_creators(root, niche="commute coffee", platform="instagram", min_followers=10000, max_followers=80000, limit=5)
    assert disc["ok"] is False and disc["status"] == "no_scraper" and disc["creators"] == []
    assert "Connect a scraper" in disc["message"]
    assert creative_desk.get_influencers_state(root)["creators"] == []

    # 2. Mocked Apify discovery: the creator comes from the actor's answer, with its source URL and read time
    (root / ".env").write_text("APIFY_API_KEY=apify-test-key\n", encoding="utf-8")
    from core.connect import scrapers
    scrapers.save_settings(root, provider="apify")

    def mock_apify(url, payload=None, headers=None, method="POST"):
        assert "apify-test-key" not in url and headers["Authorization"] == "Bearer apify-test-key"
        return 200, json.dumps([
            {"username": "daily_brew_tester", "fullName": "Aarav Tester", "followersCount": 32000, "biography": "Honest coffee tumbler reviews — daily gear",
             "url": "https://www.instagram.com/daily_brew_tester/"}
        ]).encode(), "application/json"

    disc_live = creative_desk.discover_creators(root, niche="tumbler", fetcher=mock_apify, post_to_board=False)
    assert disc_live["source"] == "apify"
    c0 = disc_live["creators"][0]
    assert c0["handle"] == "@daily_brew_tester" and c0["followers"] == 32000
    assert c0["source_url"] == "https://www.instagram.com/daily_brew_tester/" and c0["fetched_at"]
    assert "engagement_rate" not in c0   # no posts were returned, so no engagement figure
    (root / ".env").unlink()
    scrapers.save_settings(root, provider="firecrawl")

    # 3. Handle analysis & SKU matching (French press vs Tumbler)
    an = creative_desk.analyze_creator_and_script(
        root,
        handle_or_url="https://instagram.com/slow_coffee_home",
        platform="instagram",
        sample_notes="Morning ceramic coffee french press pours, calm unboxings, dry humor \u2014 no hype",
    )
    assert an["ok"] is True
    assert an["analysis"]["handle"] == "@slow_coffee_home"
    assert an["analysis"]["matched_product"] == "Example Ceramic French Press"
    assert len(an["analysis"]["hooks"]) == 3
    assert "Example Ceramic French Press" in an["analysis"]["custom_script"]

    # 4. Deal CRUD + CPM/CPA/ROAS math + status validation
    with pytest.raises(ValueError):
        creative_desk.upsert_deal(root, {"handle": "@bad", "status": "unknown_status"})

    deal_res = creative_desk.upsert_deal(root, {
        "handle": "@slow_coffee_home",
        "creator_name": "Riya Home",
        "product": "Example Ceramic French Press",
        "status": "contracted",
        "fee": 8000,
        "product_cost": 2000,
        "expected_views": 50000,
        "projected_revenue": 40000,
        "usage_rights_days": 90,
        "whitelisting": True,
    })
    d = deal_res["deal"]
    assert d["total_cost"] == 10000.0
    assert d["effective_cpm"] == 200.0
    assert d["projected_roas"] == 4.0
    assert d["projected_cpa"] > 0

    # Empty string fields do not crash numeric parsing
    upd = creative_desk.upsert_deal(root, {"id": d["id"], "status": "filmed", "fee": ""})
    assert upd["deal"]["status"] == "filmed"
    assert upd["deal"]["fee"] == 8000.0

    # 5. Contract generation (HTML & MD)
    ctr = creative_desk.generate_contract(root, d["id"])
    assert ctr["ok"] is True
    assert "Creator Collaboration & Usage Rights Agreement" in ctr["contract_md"]
    assert "<!doctype html>" in ctr["contract_html"].lower()
    assert "Example Craft" in ctr["contract_md"]
    assert _collect_em_dashes([disc, disc_live, an, deal_res, upd, ctr]) == []


def test_import_media_buyer_idea_and_desk_routes_roundtrip(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    desk_routes.load()

    # Verify all creative GET routes have nocache=True
    for gp in (
        "desk/creative/static/state",
        "desk/creative/media",
        "desk/creative/video/state",
        "desk/creative/influencers/state",
        "desk/creative/influencers/contract",
    ):
        assert gp in desk_routes.GET
        assert getattr(desk_routes.GET[gp], "nocache", False) is True

    # 1. import_media_buyer_idea auto-routing via route
    vid_idea = {
        "id": "idea_vid_1",
        "title": "UGC Bag Toss Reel \u2014 Commuter",
        "format": "UGC Video Reel (9:16)",
        "category_or_product": "Example Insulated Tumbler",
        "one_line_hook": "Zero coffee spills on your laptop bag \u2014 even upside down.",
        "angle": "Leakproof commuter seal proof",
        "avatar": {"name": "The Daily Commuter"},
    }
    r_vid = desk_routes.handle_post(root, "desk/creative/from_idea", {"idea": vid_idea}, {"by": "owner"})
    assert r_vid["ok"] is True
    assert r_vid["target"] == "video"
    assert r_vid["redirect_hash"] == "#creative-video"
    assert _collect_em_dashes(r_vid) == []

    st_idea = {
        "id": "idea_st_1",
        "title": "Us vs Generic Tumbler Card",
        "format": "Static Image (4:5)",
        "category_or_product": "Example Insulated Tumbler",
        "one_line_hook": "18h cold hold vs sweaty plastic cups.",
    }
    r_st = desk_routes.handle_post(root, "desk/creative/from_idea", {"idea": st_idea}, {"by": "owner"})
    assert r_st["ok"] is True
    assert r_st["target"] == "static"
    assert r_st["redirect_hash"] == "#creative-static"

    inf_idea = {
        "id": "idea_inf_1",
        "title": "Creator Whitelisting Seed",
        "format": "Influencer Creator Collab",
        "category_or_product": "Example Ceramic French Press",
        "one_line_hook": "Morning French press ritual review.",
    }
    r_inf = desk_routes.handle_post(root, "desk/creative/from_idea", {"idea": inf_idea}, {"by": "owner"})
    assert r_inf["ok"] is True
    assert r_inf["target"] == "influencer"
    assert r_inf["redirect_hash"] == "#creative-influencers"

    # 2. Static route round-trips
    s_gen = desk_routes.handle_post(root, "desk/creative/static/generate", {"mode": "static_sprint", "count": 5}, {"by": "owner"})
    assert len(s_gen["items"]) == 5
    s_state = desk_routes.handle_get(root, "desk/creative/static/state", {}, {"by": "owner"})
    assert len(s_state["palette"]) >= 2
    assert len(s_state["items"]) >= 10
    s_ren = desk_routes.handle_post(root, "desk/creative/static/render", {"item_id": s_gen["items"][0]["id"]}, {"by": "owner"})
    assert s_ren["status"] == "prompt_only"
    s_ln = desk_routes.handle_post(root, "desk/creative/static/to_launch", {"item_ids": [s_gen["items"][0]["id"]]}, {"by": "owner"})
    assert s_ln["ok"] is True

    # 3. Video route round-trips + avatar base64 upload + media 2-tuple serve
    v_state = desk_routes.handle_get(root, "desk/creative/video/state", {}, {"by": "owner"})
    assert v_state["active_project"]["id"] == r_vid["created_id"]
    v_cr = desk_routes.handle_post(root, "desk/creative/video/create", {"source_mode": "scratch", "title": "Route Video", "duration_sec": 15}, {"by": "owner"})
    assert v_cr["ok"] is True and len(v_cr["project"]["stages"]["storyboard"]) == 3

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"ROUTEAV" * 6
    av_up = desk_routes.handle_post(
        root,
        "desk/creative/video/avatar_upload",
        {"filename": "route_avatar.png", "data_base64": "data:image/png;base64," + base64.b64encode(png_bytes).decode(), "display_name": "Route Avatar"},
        {"by": "owner"},
    )
    assert av_up["ok"] is True
    media_bytes, media_mime = desk_routes.handle_get(root, "desk/creative/media", {"path": av_up["avatar"]["image_path"]}, {"by": "owner"})
    assert media_bytes == png_bytes and media_mime == "image/png"
    with pytest.raises(ValueError):
        desk_routes.handle_get(root, "desk/creative/media", {"path": "../../secret.txt"}, {"by": "owner"})

    v_stg = desk_routes.handle_post(root, "desk/creative/video/stage", {"project_id": v_cr["project"]["id"], "stage": 3, "style": "claymation"}, {"by": "owner"})
    assert v_stg["project"]["style"] == "claymation"
    v_rc = desk_routes.handle_post(root, "desk/creative/video/render_clip", {"project_id": v_cr["project"]["id"], "beat_index": 0, "provider": "seedance"}, {"by": "owner"})
    assert v_rc["status"] == "missing_api_key"
    v_ln = desk_routes.handle_post(root, "desk/creative/video/to_launch", {"project_id": v_cr["project"]["id"]}, {"by": "owner"})
    assert v_ln["ok"] is True

    # 4. Influencers route round-trips + contract 3-tuple download
    i_disc = desk_routes.handle_post(root, "desk/creative/influencers/discover", {"niche": "coffee", "limit": 3}, {"by": "owner"})
    assert i_disc["creators"] == [] and i_disc["status"] == "no_scraper"
    i_an = desk_routes.handle_post(root, "desk/creative/influencers/analyze", {"handle_or_url": "@coffee_route"}, {"by": "owner"})
    assert i_an["ok"] is True
    i_dl = desk_routes.handle_post(root, "desk/creative/influencers/deal", {"handle": "@coffee_route", "fee": 6000, "status": "contracted"}, {"by": "owner"})
    deal_id = i_dl["deal"]["id"]
    i_ctr = desk_routes.handle_post(root, "desk/creative/influencers/contract", {"deal_id": deal_id, "download": "html"}, {"by": "owner"})
    assert i_ctr["download_format"] == "html" and "download_url" in i_ctr

    html_bytes, html_mime, html_fname = desk_routes.handle_get(root, "desk/creative/influencers/contract", {"deal_id": deal_id, "format": "html"}, {"by": "owner"})
    assert html_mime == "text/html" and html_fname.endswith(".html") and b"Example Craft" in html_bytes
    md_bytes, md_mime, md_fname = desk_routes.handle_get(root, "desk/creative/influencers/contract", {"deal_id": deal_id, "format": "md"}, {"by": "owner"})
    assert md_mime == "text/markdown" and md_fname.endswith(".md") and b"Example Craft" in md_bytes
    assert "\u2014" not in md_bytes.decode("utf-8") and "\u2014" not in html_bytes.decode("utf-8")

    i_state = desk_routes.handle_get(root, "desk/creative/influencers/state", {}, {"by": "owner"})
    # the idea made a creator brief, not a deal with a made-up handle: only the owner's deal is in the CRM
    assert [d["handle"] for d in i_state["deals"]] == ["@coffee_route"]
    assert any(a.get("source") == "idea_brief" and a.get("handle") == "" for a in i_state["analyses"])


def test_cross_platform_static_and_video_google_and_both(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # Static default ("meta") preserves backwards compatibility
    b_meta = creative_desk.generate_static_batch(root, mode="static_sprint", count=2, use_ai=False)
    assert b_meta["batch"]["platform"] == "meta"
    assert b_meta["batch"]["platform_specs"] == ["4:5 feed", "9:16 stories/reels"]
    assert all(it["platform"] == "meta" for it in b_meta["items"])

    # Static "google"
    b_google = creative_desk.generate_static_batch(
        root, mode="static_sprint", count=3, platform="google", angle="Safe-zone PMax test \u2014 clean", use_ai=False,
    )
    assert b_google["batch"]["platform"] == "google"
    assert b_google["batch"]["platform_specs"] == [
        "1.91:1 landscape (1200x628)",
        "1:1 square (1200x1200)",
        "4:5 portrait (960x1200)",
    ]
    for it in b_google["items"]:
        assert it["platform"] == "google"
        assert "1.91:1 landscape (1200x628)" in it["platform_specs"]
        assert "safe-zone" in it["prompt_nano_banana"].lower()
        assert "safe-zone" in it["prompt_gpt_image"].lower()

    # Static "both"
    b_both = creative_desk.generate_static_batch(root, mode="recreate_winner", count=2, platform="both", use_ai=False)
    assert b_both["batch"]["platform"] == "both"
    assert set(b_both["batch"]["platform_specs"]) == {
        "4:5 feed",
        "9:16 stories/reels",
        "1.91:1 landscape (1200x628)",
        "1:1 square (1200x1200)",
        "4:5 portrait (960x1200)",
    }
    assert "Google PMax" in b_both["items"][0]["prompt_nano_banana"]

    # Video "google" and "both"
    v_google = creative_desk.create_video_project(
        root, source_mode="scratch", title="YouTube Skip-Proof \u2014 Test", duration_sec=30, style="ugc", platform="google",
    )
    assert v_google["platform"] == "google"
    assert "5s skip-proof" in v_google["hook_pacing_cue"]
    assert "16:9" in v_google["orientation_hint"] and "Shorts" in v_google["orientation_hint"]
    assert "5s skip-proof" in v_google["stages"]["storyboard"][0]["subject_action"]
    assert "16:9" in v_google["stages"]["prompts_and_render"]["aspect_ratio"]

    v_both = creative_desk.create_video_project(
        root, source_mode="scratch", title="Cross-Platform Video", duration_sec=15, style="photorealistic", platform="both",
    )
    assert v_both["platform"] == "both"
    assert "Meta 3s" in v_both["hook_pacing_cue"] and "5s skip-proof" in v_both["hook_pacing_cue"]

    # Stage update preserves platform
    v_upd = creative_desk.advance_video_stage(root, v_google["id"], 3, {"style": "cgi_doc"})
    assert v_upd["platform"] == "google"
    assert "5s skip-proof" in v_upd["stages"]["storyboard"][0]["subject_action"]
    assert _collect_em_dashes([b_meta, b_google, b_both, v_google, v_both, v_upd]) == []


def test_google_copy_pack_all_modes_limits_past_audit_and_csv(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # Seed Google Ads context + imported past RSA & keywords
    google_ads_desk.import_google_csv(
        root,
        "keywords",
        "Keyword,Match type,Campaign,Cost,Conversions\nbuy steel tumbler,Exact,NonBrand,200,4\nleakproof commuter cup,Phrase,NonBrand,120,2\n",
    )
    google_ads_desk.import_google_csv(
        root,
        "ads_assets",
        "Campaign,Ad group,Ad type,Headline 1,Headline 2,Description 1\nNonBrand,Core,Responsive search ad,Best Quality,This Headline Is Definitely Way Longer Than Thirty Chars \u2014 Trim,Standard travel mug description.\n",
    )
    google_ads_desk.generate_keyword_blueprint(root, product="Example Insulated Tumbler")
    google_ads_desk.send_objection_to_creative(root, query="insulated tumbler vs generic", tier="tier2_comparison")

    # Track coherence loop event recording
    seen_events: list[tuple] = []
    orig_record = coherence.record_cross_desk_event

    def spy_event(*args, **kwargs):
        seen_events.append((args, kwargs))
        return orig_record(*args, **kwargs)

    # Generate across all 4 campaign types
    expected_desc = {
        "rsa_search": 4,
        "pmax_asset_group": 5,
        "brand_defense": 4,
        "competitor_comparison": 4,
    }
    packs = {}
    for ctype, d_cnt in expected_desc.items():
        pack = creative_desk.generate_google_copy_pack(
            root,
            product="Example Insulated Tumbler",
            campaign_type=ctype,
            intent_tier="tier2_comparison" if ctype == "competitor_comparison" else "tier1_transactional",
            keywords=["buy steel tumbler", "leakproof commuter mug \u2014 500ml"],
            past_headlines=[
                "Best Quality",
                "This Overlength Past Headline Clearly Exceeds Thirty Characters \u2014 Fix",
                "Buy Steel Tumbler",
            ],
            angle="18h cold hold \u2014 zero laptop spills",
            use_ai=False,
        )
        packs[ctype] = pack
        assert pack["ok"] is True
        assert pack["validation"]["all_within_limits"] is True
        assert pack["validation"]["em_dashes"] == 0
        assert len(pack["business_name"]) <= 25
        assert len(pack["headlines"]) == 15
        for h in pack["headlines"]:
            assert 1 <= len(h["text"]) <= 30
            assert h["chars"] == len(h["text"])
            assert h["limit"] == 30
        assert len(pack["long_headlines"]) == 5
        for lh in pack["long_headlines"]:
            assert 1 <= len(lh["text"]) <= 90
            assert lh["chars"] == len(lh["text"])
        assert len(pack["descriptions"]) == d_cnt
        for ds in pack["descriptions"]:
            assert 1 <= len(ds["text"]) <= 90
            assert ds["chars"] == len(ds["text"])
        assert 1 <= len(pack["display_paths"]["path1"]) <= 15
        assert 1 <= len(pack["display_paths"]["path2"]) <= 15
        assert re.fullmatch(r"[a-z0-9-]+", pack["display_paths"]["path1"])
        assert re.fullmatch(r"[a-z0-9-]+", pack["display_paths"]["path2"])
        assert len(pack["sitelinks"]) == 4
        for sl in pack["sitelinks"]:
            assert 1 <= len(sl["title"]) <= 25
            assert 1 <= len(sl["desc1"]) <= 35
            assert 1 <= len(sl["desc2"]) <= 35
        assert len(pack["callouts"]) == 4
        for co in pack["callouts"]:
            assert 1 <= len(co) <= 25
        assert len(pack["shopping_titles"]) == 3
        for st in pack["shopping_titles"]:
            assert 1 <= len(st) <= 150
            assert "Tumbler" in st[:70]
        assert pack["past_headline_insights"]["analyzed"] is True
        assert pack["past_headline_insights"]["over_limit_count"] >= 1
        assert "Best Quality" in pack["past_headline_insights"]["generic_weak"]
        assert len(pack["past_headline_insights"]["upgrade_rationale"]) >= 1
        assert _collect_em_dashes(pack) == []
        # Brand guardrail check
        assert "unbreakable" not in json.dumps(pack).lower()

    # Check coherence loop event recorded
    events = coherence.list_loop_events(root, limit=30)
    assert any(ev.get("event_type") == "creative_google_pack_generated" for ev in events)

    # AI enrichment post-validator guarantee: even over-length AI strings with em dashes get strictly trimmed
    ai_pack = creative_desk.generate_google_copy_pack(
        root,
        campaign_type="rsa_search",
        use_ai=True,
        ai_caller=lambda _prompt: {
            "headlines": [
                f"Way Too Long AI Generated Headline Number {i} \u2014 Exceeds Thirty" for i in range(1, 16)
            ],
            "long_headlines": [
                "Long AI headline " + ("word " * 25) + "\u2014 trim cleanly" for _ in range(5)
            ],
            "descriptions": [
                "Overlong AI description " + ("feature " * 20) + "\u2014 trimmed cleanly" for _ in range(4)
            ],
        },
    )
    assert ai_pack["ai_enriched"] is True
    assert ai_pack["validation"]["all_within_limits"] is True
    assert all(len(h["text"]) <= 30 for h in ai_pack["headlines"])
    assert all(len(lh["text"]) <= 90 for lh in ai_pack["long_headlines"])
    assert all(len(d["text"]) <= 90 for d in ai_pack["descriptions"])
    assert _collect_em_dashes(ai_pack) == []

    # State and asset velocity check
    st = creative_desk.get_google_copy_state(root)
    assert len(st["packs"]) == 5
    assert st["latest_pack"]["id"] == ai_pack["id"]
    assert len(st["creative_handoffs"]) >= 1
    assert st["asset_velocity"]["copy_packs_count"] == 5
    assert _collect_em_dashes(st) == []

    # Export Google Ads Editor CSV
    csv_bytes, ctype, fname = creative_desk.export_google_ads_editor_csv(root, pack_id=packs["pmax_asset_group"]["id"])
    assert ctype == "text/csv; charset=utf-8"
    assert fname == "google_ads_copy.csv"
    txt = csv_bytes.decode("utf-8")
    assert "\u2014" not in txt
    rows = list(csv.DictReader(io.StringIO(txt)))
    assert len(rows) >= 1
    row0 = rows[0]
    assert row0["Campaign Type"] == "pmax_asset_group"
    for i in range(1, 16):
        assert 1 <= len(row0[f"Headline {i}"]) <= 30
    for i in range(1, 5):
        assert 1 <= len(row0[f"Description {i}"]) <= 90
    assert 1 <= len(row0["Path 1"]) <= 15
    assert 1 <= len(row0["Path 2"]) <= 15
    assert row0["Sitelink Titles"]
    assert row0["Callouts"]
    assert 1 <= len(row0["Shopping Title"]) <= 150


def test_google_copy_and_platform_routes_roundtrip(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    desk_routes.load()

    for gp in (
        "desk/creative/google/state",
        "desk/creative/google/export.csv",
    ):
        assert gp in desk_routes.GET
        assert getattr(desk_routes.GET[gp], "nocache", False) is True

    assert "desk/creative/google/generate" in desk_routes.POST
    assert desk_routes.post_role("desk/creative/google/generate") == "editor"

    # Platform forwarding on static & video routes
    sg = desk_routes.handle_post(
        root,
        "desk/creative/static/generate",
        {"mode": "static_sprint", "count": 2, "platform": "google"},
        {"by": "owner"},
    )
    assert sg["batch"]["platform"] == "google"
    assert sg["items"][0]["platform"] == "google"

    vc = desk_routes.handle_post(
        root,
        "desk/creative/video/create",
        {"source_mode": "scratch", "title": "Route Both Video", "duration_sec": 15, "platform": "both"},
        {"by": "owner"},
    )
    assert vc["project"]["platform"] == "both"

    # Google Copy generate, state, and export.csv routes
    gen = desk_routes.handle_post(
        root,
        "desk/creative/google/generate",
        {
            "product": "Example Insulated Tumbler",
            "campaign_type": "rsa_search",
            "intent_tier": "tier1_transactional",
            "keywords": ["buy steel tumbler", "commuter tumbler"],
            "past_headlines": ["Best Quality", "Overlong past headline exceeding thirty chars \u2014 fix"],
            "use_ai": False,
        },
        {"by": "owner"},
    )
    assert gen["ok"] is True
    assert len(gen["headlines"]) == 15
    assert gen["validation"]["all_within_limits"] is True

    st = desk_routes.handle_get(root, "desk/creative/google/state", {}, {"by": "owner"})
    assert len(st["packs"]) == 1
    assert st["asset_velocity"]["static_google_count"] == 2
    assert st["asset_velocity"]["video_google_count"] == 1

    csv_bytes, ctype, fname = desk_routes.handle_get(root, "desk/creative/google/export.csv", {}, {"by": "owner"})
    assert ctype == "text/csv; charset=utf-8"
    assert fname == "google_ads_copy.csv"
    assert b"Headline 15" in csv_bytes
    assert "\u2014" not in csv_bytes.decode("utf-8")


# ------------------------------------------------------------------ T8.4 Grounded Creative Engineer (PRD-07)

_UI_DIR = Path(__file__).resolve().parents[1] / "console" / "ui" / "screens"


def _seed_ad_history(root: Path) -> None:
    """Past ads from the brand's own files: ad copy repo + ad library (manifest with hook/hold rates + copy)."""
    pb = root / "playbooks"
    pb.mkdir(parents=True, exist_ok=True)
    (pb / "ad_copy_repo.json").write_text(json.dumps({"items": [
        {"ad_id": "a1", "ad_name": "Offer Static", "headline": "Flat 20% off the commuter tumbler this week",
         "primary_text": "Use code COMMUTE20 at checkout.", "format": "image", "spend": 4000, "roas": 2.1, "purchases": 9},
        {"ad_id": "a2", "ad_name": "Review Static", "headline": "Rated 4.8 stars by daily commuters",
         "primary_text": "Real reviews from people who carry it every day.", "format": "image", "spend": 3000, "roas": 1.7, "purchases": 5},
    ]}), encoding="utf-8")

    lib = root / "creative_library"
    (lib / "copy").mkdir(parents=True, exist_ok=True)
    man_rows = [
        ("v1", "Leak Test Reel", "video", 9000, 2.4, 0.30, 0.20),
        ("v2", "Desk Unboxing Reel", "video", 7000, 1.1, 0.32, 0.08),
        ("v3", "Founder Story Reel", "video", 5000, 1.9, 0.12, 0.25),
        ("v4", "Generic Lifestyle Reel", "video", 3000, 0.6, 0.10, 0.05),
        ("v5", "Commute Morning Reel", "video", 6000, 2.0, 0.25, 0.15),
        ("i1", "Bag Leak Static A", "image", 2000, 1.2, "", ""),
        ("i2", "Bag Leak Static B", "image", 1500, 1.0, "", ""),
    ]
    with (lib / "manifest.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ad_id", "ad_name", "media_type", "format_detail", "spend", "roas", "hook_rate_3s", "hold_rate_3s"])
        for ad_id, name, mt, sp, ro, hk, hd in man_rows:
            w.writerow([ad_id, name, mt, mt, sp, ro, hk, hd])
    copy_rows = [
        ("v1", "Why does your coffee always leak in your bag?", "We shook it upside down on the train."),
        ("v2", "I stopped carrying a towel for my desk", "My old cup sweated on every notebook."),
        ("v3", "The reason we built a better gasket", "Most lids fail at the seal, so we started there."),
        ("v4", "Morning coffee, made calm", "A slow start to a busy day."),
        ("v5", "Example Insulated Tumbler vs the usual travel mug", "Side by side on a 9 hour shift."),
        ("i1", "No more coffee leaks on your laptop bag", "Leakproof twist gasket for real commutes."),
        ("i2", "No more coffee leaks on your laptop bag", "Leakproof twist gasket for real commutes today."),
    ]
    with (lib / "copy" / "meta_ad_copies.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ad_id", "title", "body", "format"])
        for ad_id, title, body in copy_rows:
            w.writerow([ad_id, title, body, "video" if ad_id.startswith("v") else "image"])


def _brand_source_numbers(root: Path) -> set[str]:
    nums: set[str] = set()
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".md", ".json", ".csv") and "outputs" not in p.parts:
            nums.update(re.findall(r"\d+(?:\.\d+)?", p.read_text(encoding="utf-8", errors="replace")))
    return nums


def test_strategic_audit_gaps_hook_hold_diversity_and_briefs(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    _seed_ad_history(root)
    creative_desk.generate_static_batch(root, mode="static_sprint", count=5, use_ai=False)

    audit = creative_desk.run_strategic_creative_audit(root)
    assert audit["ok"] is True
    saved = json.loads((root / "outputs" / "creative_desk" / "strategic_audit.json").read_text(encoding="utf-8"))
    assert saved["created_at"] == audit["created_at"]

    # Reads only the brand's files: 2 repo ads + 7 library ads + 1 winning-ads.md ad, plus 5 desk drafts
    assert audit["ads_read"] == 10
    assert audit["drafts_read"] == 5
    src = {s["key"]: s["count"] for s in audit["sources"]}
    assert src["ad_copy_repo"] == 2 and src["library"] == 7 and src["library_copy"] == 7 and src["drafts"] == 5

    dims = audit["dimensions"]
    assert set(dims) == {"personas", "desires", "awareness", "hook_types", "formats"}
    assert [v["value"] for v in dims["awareness"]["values"]] == list(creative_desk.AWARENESS_STAGES)
    assert [v["value"] for v in dims["hook_types"]["values"]] == list(creative_desk.AUDIT_HOOK_TYPES)
    assert [v["value"] for v in dims["personas"]["values"]] == ["The Daily Commuter"]
    hook_status = {v["value"]: v["status"] for v in dims["hook_types"]["values"]}
    assert hook_status["Offer"] == "covered" and hook_status["Question"] == "covered"
    assert hook_status["Customer voice"] == "covered" and hook_status["Comparison"] == "covered"
    fmt_counts = {v["value"]: v["in_market"] for v in dims["formats"]["values"]}
    assert fmt_counts["Video"] == 5 and fmt_counts["Static image"] >= 4
    assert {v["value"]: v["status"] for v in dims["formats"]["values"]}["Carousel"] == "gap"
    assert any(g["dimension"] == "formats" and g["value"] == "Carousel" for g in audit["gaps"])

    # Hook x Hold: lines are the brand's own medians; every video lands in one quadrant
    hh = audit["hook_hold"]
    assert hh["status"] == "ok" and hh["videos"] == 5
    assert hh["hook_line_pct"] == 25.0 and hh["hold_line_pct"] == 15.0
    quads = {q["id"]: q for q in hh["quadrants"]}
    assert set(quads) == {"keep", "fix_middle", "fix_opening", "drop"}
    assert sum(q["count"] for q in quads.values()) == 5
    assert quads["keep"]["count"] == 2 and quads["fix_middle"]["count"] == 1
    assert quads["fix_opening"]["count"] == 1 and quads["drop"]["count"] == 1
    assert quads["keep"]["spend"] == 15000.0

    # Andromeda diversity score: bounded, explained, and it spots the near-identical pair
    div = audit["diversity"]
    assert isinstance(div["score"], int) and 0 <= div["score"] <= 100
    assert {c["key"] for c in div["components"]} >= {"formats", "hook_types", "awareness", "wording"}
    assert any(g["size"] >= 2 for g in div["near_duplicates"])

    # Next briefs: grounded receipts, actionable params, and no number the brand files do not hold
    briefs = audit["next_briefs"]
    assert 1 <= len(briefs) <= 6
    allowed_nums = _brand_source_numbers(root)
    for b in briefs:
        rc = b["grounding_receipt"]
        assert "brand_brain" in rc["truth_sources"] and isinstance(rc["passed"], bool)
        assert b["generate_params"]
        for n in re.findall(r"\d+(?:\.\d+)?", f"{b['brief']} {b['example']}"):
            assert n in allowed_nums, f"invented number {n} in brief {b}"
    for b in briefs:
        if b["target"] == "Carousel":
            assert b["generate_params"] == {"mode": "pdp_factory"}

    # Deterministic: a second run gives the same read
    again = creative_desk.run_strategic_creative_audit(root)
    for key in ("dimensions", "hook_hold", "diversity", "next_briefs", "gaps"):
        assert again[key] == audit[key]

    # State surfaces it on both creative screens
    assert creative_desk.get_static_state(root)["latest_strategic_audit"]["created_at"] == again["created_at"]
    assert creative_desk.get_video_state(root)["latest_strategic_audit"]["created_at"] == again["created_at"]
    assert _collect_em_dashes(audit) == []


def test_strategic_audit_with_no_ad_history_says_what_is_missing(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    audit = creative_desk.run_strategic_creative_audit(root)
    assert audit["ok"] is True
    assert audit["hook_hold"]["status"] == "not_enough_data"
    assert audit["hook_hold"]["quadrants"] == []
    assert any("ad library" in m.lower() for m in audit["missing"])
    assert _collect_em_dashes(audit) == []


def test_headlines_hook_pack_iterate_winner_and_receipts(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # 5 headline angles
    hl = creative_desk.generate_headline_angles(root, angle="Commute leak test \u2014 zero mess")
    assert [a["id"] for a in hl["headlines"]] == [a["id"] for a in creative_desk.HEADLINE_ANGLE_TYPES]
    for a in hl["headlines"]:
        assert a["headline"] and a["cta"]
        assert "brand_brain" in a["grounding_receipt"]["truth_sources"]
        assert isinstance(a["grounding_receipt"]["passed"], bool)
    assert (root / "outputs" / "creative_desk" / "headline_angles.json").is_file()

    # Hook pack: 12 hooks across all 4 tactics, each with a receipt, no made-up durations
    hp = creative_desk.generate_hook_pack(root, count=12)
    assert hp["count"] == 12
    assert {x["tactic"] for x in hp["hooks"]} == set(creative_desk.HOOK_PACK_TACTICS)
    assert all(x["grounding_receipt"]["truth_sources"] for x in hp["hooks"])
    blob = json.dumps(hp).lower()
    assert "14-day" not in blob and "two weeks" not in blob
    assert creative_desk.get_video_state(root)["latest_hook_pack"]["count"] == 12

    # Tweak a winner: one variable at a time, locked levers respected
    for axis in creative_desk.MUTATION_AXES:
        b = creative_desk.generate_static_batch(
            root, mode="iterate_winner", count=4, mutation_axis=axis,
            design_levers={"mood": "Calm Ritual", "lighting": "auto"}, use_ai=False,
        )
        items = b["items"]
        assert b["batch"]["mode"] == "iterate_winner" and b["batch"]["mutation_axis"] == axis
        assert all(it["mutation_axis"] == axis and it["mutated_variable"] for it in items)
        assert all(it["visual_dna"]["source_ad"] == items[0]["visual_dna"]["source_ad"] for it in items)
        assert all(set(it["design_levers"]) == set(creative_desk.DESIGN_LEVER_KEYS) for it in items)
        if axis != "visual_lever":
            assert all(it["design_levers"]["mood"] == "Calm Ritual" for it in items)
            assert len({it["layout_id"] for it in items}) == 1
        assert all("brand_brain" in it["grounding_receipt"]["truth_sources"] for it in items)
        if axis == "avatar":
            assert all(it["mutated_variable"].startswith("avatar -> ") for it in items)
        assert _collect_em_dashes(b) == []
    with pytest.raises(ValueError):
        creative_desk.generate_static_batch(root, mode="iterate_winner", mutation_axis="colour", use_ai=False)

    # Video format preset + 5-beat UGC spine with plain labels and a spoken-length check
    v = creative_desk.create_video_project(root, source_mode="scratch", duration_sec=30, format_preset="podcast_ad")
    assert v["format_preset"] == "podcast_ad" and v["style"] == "podcast"
    ugc = creative_desk.create_video_project(root, source_mode="scratch", duration_sec=30, format_preset="realistic_ugc")
    s1 = ugc["stages"]["script"]
    spine_labels = ["Hook", "Setup", "Demo", "Turn (honest underclaim)", "Soft CTA"]
    assert [b["label"] for b in s1["five_beat_spine"]] == spine_labels
    assert s1["ugc_spine"] == spine_labels
    for beat in s1["five_beat_spine"]:
        assert beat["spoken_words"] >= 1 and beat["max_words"] >= 3 and isinstance(beat["fits_time"], bool)
    script_blob = json.dumps(s1).lower()
    assert "14 days" not in script_blob and "week 2" not in script_blob
    assert ugc["grounding_receipt"]["truth_sources"]
    assert _collect_em_dashes([hl, hp, v, ugc]) == []


def test_grounded_creative_routes_roundtrip(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    _seed_ad_history(root)
    desk_routes.load()

    for pp in ("desk/creative/headlines", "desk/creative/video/hook_pack", "desk/creative/strategic_audit"):
        assert pp in desk_routes.POST
        assert desk_routes.post_role(pp) == "editor"
    assert "desk/creative/strategic_audit" in desk_routes.GET
    assert getattr(desk_routes.GET["desk/creative/strategic_audit"], "nocache", False) is True

    hl = desk_routes.handle_post(root, "desk/creative/headlines", {"angle": "Leakproof commute"}, {"by": "owner"})
    assert len(hl["headlines"]) == 5
    hp = desk_routes.handle_post(root, "desk/creative/video/hook_pack", {"count": 8}, {"by": "owner"})
    assert hp["count"] == 8

    empty = desk_routes.handle_get(root, "desk/creative/strategic_audit", {}, {"by": "owner"})
    assert empty["ok"] is True and empty["audit"] is None
    au = desk_routes.handle_post(root, "desk/creative/strategic_audit", {}, {"by": "owner"})
    assert au["ok"] is True and au["hook_hold"]["status"] == "ok"
    got = desk_routes.handle_get(root, "desk/creative/strategic_audit", {}, {"by": "owner"})
    assert got["audit"]["created_at"] == au["created_at"]

    # iterate_winner + mutation_axis + levers pass through static/generate ("auto" and unknown keys dropped)
    sg = desk_routes.handle_post(root, "desk/creative/static/generate", {
        "mode": "iterate_winner", "count": 3, "mutation_axis": "offer",
        "design_levers": {"palette": "Monochrome Tonal", "mood": "auto", "bogus": "x"},
    }, {"by": "owner"})
    assert sg["batch"]["mode"] == "iterate_winner" and sg["batch"]["mutation_axis"] == "offer"
    assert sg["batch"]["design_levers"] == {"palette": "Monochrome Tonal"}
    assert all(it["design_levers"]["palette"] == "Monochrome Tonal" for it in sg["items"])

    vc = desk_routes.handle_post(root, "desk/creative/video/create", {
        "source_mode": "scratch", "duration_sec": 15, "format_preset": "talking_object",
    }, {"by": "owner"})
    assert vc["project"]["format_preset"] == "talking_object" and vc["project"]["style"] == "animation_pixar"

    st = desk_routes.handle_get(root, "desk/creative/static/state", {}, {"by": "owner"})
    assert st["latest_headline_angles"]["headlines"] and st["latest_strategic_audit"]["ok"] is True
    assert set(st["design_lever_options"]) == set(creative_desk.DESIGN_LEVER_KEYS)
    vs = desk_routes.handle_get(root, "desk/creative/video/state", {}, {"by": "owner"})
    assert vs["latest_hook_pack"]["count"] == 8
    assert {f["id"] for f in vs["format_presets"]} == set(creative_desk.VIDEO_FORMAT_PRESETS)
    assert _collect_em_dashes([hl, hp, au, sg, vc]) == []


def test_creative_screens_call_new_routes_and_have_no_em_dashes():
    static_js = (_UI_DIR / "creative_static.js").read_text(encoding="utf-8")
    for needle in ("/api/desk/creative/headlines", "/api/desk/creative/strategic_audit", "mutation_axis", "design_levers", "iterate_winner"):
        assert needle in static_js
    from core.console import desk_routes
    desk_routes.load()
    assert "desk/creative/video/hook_pack" in desk_routes.POST
    for p in _UI_DIR.glob("creative_*.*"):
        assert "\u2014" not in p.read_text(encoding="utf-8"), p.name


def test_copy_hygiene_helpers_on_messy_brand_files():
    from core.engine import creative_desk as cd

    # A hero cell with notes still resolves to the clean catalog product
    ctx = {"products": {"hero_product": "Gold Bracelet, Rs 19,520 (53 units, the top SKU)",
                        "catalog": [{"name": "Gold Bracelet", "price": "Rs 19,520"}, {"name": "Gold Chain"}]}}
    assert cd._pick_product(ctx)["name"] == "Gold Bracelet"
    assert cd._product_name_only("Gold Bracelet, Rs 19,520 (53 units)") == "Gold Bracelet"
    # Copy is shortened at a word boundary, never mid-word
    out = cd._cut("new arrivals by gemstone, and the option to modify stone", 46)
    assert len(out) <= 46 and "new arrivals by gemstone, and the option to modify stone".startswith(out)
    assert not out.endswith("mo")
    # Scraped numbers and store menus never become buttons, offers or proof
    assert not cd._is_button_label("UP TO 15") and cd._is_button_label("Shop Now")
    assert cd._looks_like_menu_text("Black Friday picks Earrings Chains Rings Bracelets Nosepins")
    assert not cd._looks_like_menu_text("Free shipping on orders above Rs 999")


# ------------------------------------------------------------------ AI writes, the Brand Brain checks (2 Dec 2026)

def _fake_writer(draft: dict, calls: list):
    """Stands in for the owner's copywriting model: same draft for the first write and the one repair."""
    def _w(prompt):
        calls.append(prompt)
        return json.loads(json.dumps(draft))
    return _w


def test_google_copy_pack_is_ai_written_with_limits_enforced_and_invented_claims_dropped(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    calls: list[str] = []
    hl_texts = [
        "Example Insulated Tumbler", "Cold For 18 Hours", "Leakproof Twist Gasket Lid", "No More Bag Leaks",
        "Stays Dry On Your Laptop", "Fits Your Car Cupholder", "Built For Long Commutes", "Rated #1 By 50,000 Buyers",
        "Ice Still There At 5 PM", "Buy Steel Tumbler Online", "A Desk Tumbler That Holds Up",
        "Matte Coat Resists Scuffs", "Rs 1,490 Commuter Tumbler", "Shop The Official Store", "Sweat-Free Travel Mug",
    ]
    long_cut = ("The Example Insulated Tumbler keeps ice cold for 18 hours, seals with a twist gasket, and fits the "
                "cupholder in your car on long drives")
    draft = {
        "headlines": [{"text": t, "angle": "Benefit", "pin": "H2" if t == "Cold For 18 Hours" else "none"} for t in hl_texts],
        "long_headlines": [{"text": long_cut, "angle": "Benefit"}, *[
            {"text": t, "angle": "Proof"} for t in (
                "A twist gasket lid that keeps coffee in your cup, not your bag",
                "Double wall steel, so your laptop stays dry at your desk",
                "Ice from 8 AM still clinking at 5 PM, in a verified buyer's words",
                "One tumbler for the train, the desk and the drive home",
            )]],
        "descriptions": [{"text": t, "angle": "Benefit", "pin": "none"} for t in (
            "Cold for 18 hours and sealed with a twist gasket. Made for daily commutes.",
            "A double wall keeps the outside dry, so it will not sweat on your laptop.",
            "Fits most car cupholders. Matte coat that resists daily scuffs.",
            "Example Insulated Tumbler, Rs 1,490, from the official store.",
        )],
        "sitelinks": [
            {"title": "The Tumbler", "desc1": "Cold for 18 hours", "desc2": "Twist gasket lid", "page": "product"},
            {"title": "Buyer Reviews", "desc1": "What commuters say", "desc2": "Verified buyer words", "page": "reviews"},
            {"title": "French Press", "desc1": "Coffee that stays hot", "desc2": "Ceramic double wall", "page": "other_product"},
            {"title": "Returns", "desc1": "30-day return guarantee", "desc2": "Pressure-tested lid", "page": "returns"},
        ],
        "callouts": ["Cold For 18 Hours", "Twist Gasket Lid", "Cupholder Base", "Matte Scuff Coat"],
    }
    pack = creative_desk.generate_google_copy_pack(
        root, product="Example Insulated Tumbler", campaign_type="rsa_search", keywords=["buy steel tumbler"],
        ai_caller=_fake_writer(draft, calls),
    )
    texts = [h["text"] for h in pack["headlines"]]
    assert pack["copy_source"] == "ai" and pack["ai_enriched"] is True and pack["copy_model"] == "injected"
    assert "Cold For 18 Hours" in texts
    cold = next(h for h in pack["headlines"] if h["text"] == "Cold For 18 Hours")
    assert cold["source"] == "ai" and cold["pin"] == "H2"
    # The invented rank and number were flagged, kept after the repair, and taken out
    assert len(calls) == 2
    assert not any("50,000" in t or "#1" in t for t in texts)
    assert any("taken out" in n for n in pack["copy_notes"])
    # Platform limits stay hard: the long AI line was cut, and the pack says so
    assert all(len(lh["text"]) <= 90 for lh in pack["long_headlines"])
    assert any("long headline" in n and "cut at a word break" in n for n in pack["copy_notes"])
    assert pack["validation"]["all_within_limits"] is True
    assert len(pack["headlines"]) == 15 and sum(1 for h in pack["headlines"] if h["source"] == "ai") >= 13
    assert pack["sitelinks"][0]["source"] == "ai" and pack["sitelinks"][3]["url_hint"] == "/pages/returns"
    assert pack["callouts"][:2] == ["Cold For 18 Hours", "Twist Gasket Lid"]
    assert _collect_em_dashes(pack) == []


def test_static_headlines_hooks_video_and_creator_copy_written_by_ai(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # Static batch: one AI call for all slots; the offer line with no approved offer is dropped and filled
    calls: list[str] = []
    ads = {"ads": [
        {"slot": 1, "headline": "Your bag stays dry", "subhead": "A twist gasket seals the lid on every commute.",
         "body": "Toss it in your bag and go. It keeps ice cold for 18 hours.", "cta": "Shop Now"},
        {"slot": 2, "headline": "No sweat on your laptop", "subhead": "The double wall keeps the outside dry.",
         "body": "Now 40% off for this week only.", "cta": "See The Tumbler"},
        {"slot": 3, "headline": "Ice at the end of the day", "subhead": "Cold from your first sip to your last.",
         "body": "A verified buyer says the ice from 8 AM is still clinking at 5 PM.", "cta": "Order Direct"},
    ]}
    b = creative_desk.generate_static_batch(root, mode="static_sprint", count=3, ai_caller=_fake_writer(ads, calls))
    items = b["items"]
    assert b["copy_source"] == "ai" and b["batch"]["copy_source"] == "ai"
    assert [it["headline"] for it in items] == ["Your bag stays dry", "No sweat on your laptop", "Ice at the end of the day"]
    assert all(it["copy_source"] == "ai" for it in items)
    assert "40%" not in items[1]["body_copy"] and items[1]["body_copy"]
    assert any("taken out" in n for n in b["copy_notes"])
    # The Brand Brain went in as facts, not as lines or taglines to reuse
    assert "Rs 1,490" in calls[0]
    assert "No more coffee leaks on your notebook" not in calls[0]
    assert "Built for real commutes" not in calls[0] and "Cold on your last sip" not in calls[0]

    # Headline angles: the brand_check model flags one line, the repair keeps it, so that angle falls back
    angles = {"angles": [
        {"id": "problem_first", "headline": "Tired of a wet laptop bag?", "subhead": "The twist gasket keeps every drop inside.",
         "why_it_works": "Names the pain commuters feel.", "cta": "See The Fix"},
        {"id": "specific_proof", "headline": "Ice at 8 AM, still there at 5 PM", "subhead": "In a verified buyer's own words.",
         "why_it_works": "Uses a real review.", "cta": "Read Reviews"},
        {"id": "objection_flip", "headline": "The comfiest lid you will ever sip from", "subhead": "It twists shut and stays shut.",
         "why_it_works": "Answers the leak worry.", "cta": "Shop Now"},
        {"id": "identity_callout", "headline": "For people who commute every day", "subhead": "Fits the cupholder, survives the bag.",
         "why_it_works": "Speaks to commuters.", "cta": "Shop Now"},
        {"id": "direct_benefit", "headline": "Cold for 18 hours", "subhead": "The Example Insulated Tumbler, Rs 1,490.",
         "why_it_works": "Plain outcome and price.", "cta": "Order Direct"},
    ]}

    def checker(_system, _prompt):
        return json.dumps({"issues": [{"field": "angles.2.headline", "kind": "voice", "quote": "comfiest lid",
                                       "why": "Overblown; the brand is plain and practical."}]})

    hl = creative_desk.generate_headline_angles(root, ai_caller=_fake_writer(angles, []), checker=checker)
    by_id = {a["id"]: a for a in hl["headlines"]}
    assert hl["copy_source"] == "ai" and "brand_check" in hl["brand_check"]["checked_by"]
    assert by_id["problem_first"]["headline"] == "Tired of a wet laptop bag?" and by_id["problem_first"]["copy_source"] == "ai"
    assert by_id["objection_flip"]["copy_source"] == "template" and "comfiest" not in by_id["objection_flip"]["headline"]
    assert any("1 of 5 angles" in n for n in hl["copy_notes"])

    # Hook pack
    hooks = {"hooks": [{"slot": i + 1, "tactic": t, "hook_archetype": "Leak test", "awareness_stage": "Problem Aware",
                        "spoken_line": f"Watch this bag toss, take {i + 1}.", "visual_cue": "Bag shaken over a desk",
                        "on_screen_text": "Still dry"} for i, t in enumerate(creative_desk.HOOK_PACK_TACTICS)]}
    hp = creative_desk.generate_hook_pack(root, count=4, ai_caller=_fake_writer(hooks, []))
    assert hp["copy_source"] == "ai" and all(h_["copy_source"] == "ai" for h_ in hp["hooks"])
    assert hp["hooks"][0]["spoken_line"] == "Watch this bag toss, take 1."

    # Video script beats
    script = {"title": "Bag toss test", "beats": {
        "Hook": "I threw this in my bag upside down.", "Setup": "My last cup leaked on my laptop twice.",
        "Demo": "This one has a twist gasket, so nothing gets out.", "Turn": "It is just a cup that does its job.",
        "CTA": "Have a look if your bag keeps getting wet."},
        "hook_variants": [{"tactic": "Skeptic", "awareness": "Solution Aware", "line": "I did not think a lid could matter this much."}]}
    v = creative_desk.create_video_project(root, source_mode="scratch", duration_sec=30, ai_caller=_fake_writer(script, []))
    s1 = v["stages"]["script"]
    assert v["copy_source"] == "ai" and s1["copy_source"] == "ai"
    assert s1["beat_outline"]["Hook"] == "I threw this in my bag upside down."
    assert s1["five_beat_spine"][0]["spoken_line"] == "I threw this in my bag upside down."
    assert any(hv["line"] == "I did not think a lid could matter this much." for hv in s1["hook_variants"])

    # Paid creator script in the creator's voice
    creator = {"beats": {"Hook": "Okay, honest test on my morning train.", "Setup": "My old cup always leaked in my bag.",
                         "Demo": "Twist gasket, cupholder base, cold all day.", "Turn": "Not magic, it just works.",
                         "CTA": "Link is in my bio."},
               "hooks": ["Honest test on my morning train.", "My bag is finally dry.", "This lid surprised me."],
               "talking_points": ["Show the lid twisting shut.", "Shake the bag on camera.", "Say how long it stayed cold."]}
    an = creative_desk.analyze_creator_and_script(root, handle_or_url="@slow_coffee_home", ai_caller=_fake_writer(creator, []))
    assert an["analysis"]["copy_source"] == "ai"
    assert "[0-3s Hook" in an["analysis"]["custom_script"]
    assert "honest test on my morning train" in an["analysis"]["custom_script"].lower()
    assert an["analysis"]["hooks"][0] == "Honest test on my morning train."
    assert _collect_em_dashes([b, hl, hp, v, an]) == []


def test_creative_copy_falls_back_to_labelled_template_without_a_model(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    # The test suite sets ECOMOS_AI_OFF=1, so no model is reachable
    outs = {
        "static": creative_desk.generate_static_batch(root, mode="static_sprint", count=2),
        "angles": creative_desk.generate_headline_angles(root),
        "hooks": creative_desk.generate_hook_pack(root, count=4),
        "video": creative_desk.create_video_project(root, source_mode="scratch")["stages"]["script"],
        "google": creative_desk.generate_google_copy_pack(root, campaign_type="rsa_search"),
        "creator": creative_desk.analyze_creator_and_script(root, handle_or_url="@slow_coffee_home")["analysis"],
    }
    for name, out in outs.items():
        assert out["copy_source"] == "template", name
        assert "fact-only template" in out["copy_notes"][0] and "AI writing is off" in out["copy_notes"][0], name
    assert outs["google"]["ai_enriched"] is False
    assert all(it["copy_source"] == "template" for it in outs["static"]["items"])
    off = creative_desk.generate_static_batch(root, mode="static_sprint", count=1, use_ai=False)
    assert "switched off" in off["copy_notes"][0]
    pdp = creative_desk.generate_static_batch(root, mode="pdp_factory", count=2)
    assert pdp["copy_source"] == "template" and "fixed frame" in pdp["copy_notes"][0]
    pasted = creative_desk.create_video_project(root, source_mode="paste", raw_script="Hook line. Setup. Demo. Turn. CTA.")
    assert pasted["stages"]["script"]["copy_source"] == "owner"


def _fake_designer(calls: list, *, extra: str = "", fix_on_repair: bool = True, hexcode: str = "#2541B2"):
    """Stands in for the design model: quotes the checked words it was given; `extra` is added to the first draft
    (and to the repair too when fix_on_repair is False)."""
    def _d(_system, prompt):
        calls.append(prompt)
        words = dict(re.findall(r'^- (headline|subhead|cta): "(.*)"$', prompt, re.M))
        add = "" if ("YOUR LAST PROMPT" in prompt and fix_on_repair) else extra
        text = (f"Close macro of the steel tumbler on a wet cafe table at dawn, low side light, 50mm lens, a soft wash "
                f"of {hexcode} behind it and an oat linen surface. Headline \"{words.get('headline', '')}\" set large "
                f"in the top left in a bold geometric sans, subhead \"{words.get('subhead', '')}\" under it in a light "
                f"weight, button \"{words.get('cta', '')}\" bottom right. {add} The product fills the right two "
                "thirds with beads of condensation on the steel, calm mood, plenty of clear space around the words.")
        return json.dumps({"concept": "Dawn commute, cold cup", "prompt": text})
    return _d


_STATIC_ADS = {"ads": [
    {"slot": 1, "headline": "Your bag stays dry", "subhead": "A twist gasket seals the lid on every commute.",
     "body": "Toss it in your bag and go.", "cta": "Shop Now"},
    {"slot": 2, "headline": "No sweat on your laptop", "subhead": "The double wall keeps the outside dry.",
     "body": "Cold from your first sip to your last.", "cta": "See The Tumbler"},
]}


def _no_issues(_system, _prompt):
    return json.dumps({"issues": []})


def test_static_images_are_art_directed_by_ai_with_the_checked_words_verbatim(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    calls: list[str] = []
    b = creative_desk.generate_static_batch(root, mode="static_sprint", count=2, ai_caller=_fake_writer(_STATIC_ADS, []),
                                            designer=_fake_designer(calls), design_checker=_no_issues)
    assert b["design_source"] == "ai" and b["batch"]["design_source"] == "ai" and b["design_model"] == "injected"
    assert len(calls) == 2 and creative_desk._ART_WORKERS == 4
    for it in b["items"]:
        assert it["design_source"] == "ai" and it["design_concept"] == "Dawn commute, cold cup"
        for key in ("prompt_nano_banana", "prompt_gpt_image"):
            p = it[key]
            assert "Close macro of the steel tumbler on a wet cafe table" in p, key
            assert f"\"{it['headline']}\"" in p and f"\"{it['subhead']}\"" in p and f"\"{it['cta']}\"" in p
            assert sorted(creative_desk._quoted_spans(p)) == sorted([it["headline"], it["subhead"], it["cta"]])
            assert "solid pill CTA" not in p and it["aspect_ratio"] in p
    # The context: design guide, brand colours, facts and reference photo; the layout library only as an idea
    brief = calls[0]
    assert "#2541B2" in brief and "Rs 1,490" in brief and "01_tumbler_cobalt.png" in brief
    assert "LAYOUT IDEA (optional" in brief and "Visual Identity" in brief and "Cobalt Ink" in brief
    assert '- headline: "Your bag stays dry"' in "\n".join(calls)
    assert _collect_em_dashes(b) == []


def test_art_direction_repairs_or_drops_extra_text_off_brand_colour_and_guide_breaks(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    claim = 'A round badge reads "Rated 5 stars by 10,000 commuters".'

    # An extra quoted claim is caught and the one repair removes it
    calls: list[str] = []
    fixed = creative_desk.generate_static_batch(root, mode="static_sprint", count=1,
                                                ai_caller=_fake_writer(_STATIC_ADS, []),
                                                designer=_fake_designer(calls, extra=claim), design_checker=_no_issues)
    it = fixed["items"][0]
    assert len(calls) == 2 and "YOUR LAST PROMPT" in calls[1] and "Rated 5 stars" in calls[1]
    assert it["design_source"] == "ai" and "Rated 5 stars" not in it["prompt_nano_banana"]
    assert any("fixed them" in n for n in it["design_notes"])

    # The repair keeps the claim: the item falls back to the labelled template prompt
    calls = []
    kept = creative_desk.generate_static_batch(root, mode="static_sprint", count=1,
                                               ai_caller=_fake_writer(_STATIC_ADS, []),
                                               designer=_fake_designer(calls, extra=claim, fix_on_repair=False),
                                               design_checker=_no_issues)
    it = kept["items"][0]
    assert len(calls) == 2 and kept["design_source"] == "template" and it["design_source"] == "template"
    assert "Rated 5 stars" not in it["prompt_nano_banana"] and "Typography system" in it["prompt_nano_banana"]
    assert "not designed by AI" in it["design_notes"][0] and "checked on-image words" in it["design_notes"][0]

    # No brand colour by hex: repaired once, then the template
    off_colour = creative_desk.generate_static_batch(root, mode="static_sprint", count=1,
                                                     ai_caller=_fake_writer(_STATIC_ADS, []),
                                                     designer=_fake_designer([], hexcode="#FF00AA"),
                                                     design_checker=_no_issues)
    assert off_colour["items"][0]["design_source"] == "template"
    assert "brand colour" in off_colour["items"][0]["design_notes"][0]

    # The design guide check flags a rule the guide states: repaired once, then the template
    def guide_checker(_system, prompt):
        assert "DESIGN GUIDE" in prompt and "IMAGE PROMPT" in prompt
        return json.dumps({"issues": [{"rule": "Never use Oat Canvas behind white text", "why": "Unreadable pair."}]})

    ruled = creative_desk.generate_static_batch(root, mode="static_sprint", count=1,
                                                ai_caller=_fake_writer(_STATIC_ADS, []),
                                                designer=_fake_designer([]), design_checker=guide_checker)
    assert ruled["items"][0]["design_source"] == "template"
    assert "Oat Canvas" in ruled["items"][0]["design_notes"][0]


def test_art_direction_falls_back_to_the_labelled_template_without_a_model(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    # The test suite sets ECOMOS_AI_OFF=1, so no design model is reachable
    b = creative_desk.generate_static_batch(root, mode="static_sprint", count=2)
    assert b["design_source"] == "template" and "AI writing is off" in b["design_notes"][0]
    for it in b["items"]:
        assert it["design_source"] == "template" and "not designed by AI" in it["design_notes"][0]
        assert "Typography system" in it["prompt_nano_banana"]
    off = creative_desk.generate_static_batch(root, mode="static_sprint", count=1, use_ai=False)
    assert off["design_source"] == "template" and "switched off" in off["design_notes"][0]
    pdp = creative_desk.generate_static_batch(root, mode="pdp_factory", count=2, designer=_fake_designer([]))
    assert pdp["design_source"] == "template" and "PDP gallery frames" in pdp["design_notes"][0]


_FILLER = ("full warranty", "risk-free", "verified daily performance", "built for everyday performance",
           "30-day return", "direct guarantee", "built to last", "tested daily performance",
           "star rating pill", "transit protection guarantee", "verified reviews", "verified buyer",
           "verified testing", "everyday durability", "proven everyday quality", "reliable everyday performance",
           "fast dispatch", "direct dispatch", "best sellers", "best-sellers", "verified craft", "verified quality",
           "straightforward returns", "numeric proof badges", "durability with")
_CLAIM_RE = re.compile(r"\b(warrant\w*|risk[- ]free|guarantee\w*|returns?|refund\w*|verified|tested|trusted|"
                       r"best[- ]?sell\w*|star ratings?|dispatch|built to last|in stock)\b", re.I)


def test_no_invented_template_filler_left(tmp_path):
    src = Path(creative_desk.__file__).read_text(encoding="utf-8").lower()
    assert [f for f in _FILLER if f in src] == []

    # A brand whose files promise no returns, guarantee or reviews: the template output must not invent them
    root = _seed_example_brand(tmp_path / "example-brand")
    brand_brain.write_file(root, "customer-avatars.md", (
        "# Customer Avatars: Example Craft\n\n> Last updated: 2026-12-01\n\n"
        '## Avatar 1: "The Daily Commuter"\n*Carries coffee between home and desk*\n\n'
        "### Why They Buy This Product\n- **Primary pain point**: Cups that leak in bags\n"
        "- **Emotional driver**: An easy morning commute\n"), auto_strip_em_dash=True, log_change=False)
    outs = [creative_desk.generate_google_copy_pack(root, campaign_type=t)
            for t in ("rsa_search", "brand_defense", "competitor_comparison", "pmax_asset_group")]
    outs.append(creative_desk.generate_static_batch(root, mode="static_sprint", count=5, use_ai=False)["items"])
    outs.append(creative_desk.generate_static_batch(root, mode="pdp_factory", count=12, use_ai=False)["items"])

    skip = {"copy_notes", "design_notes", "upgrade_rationale", "grounding_receipt", "guardrails_applied",
            "brand_check", "past_audit", "past_headline_audit", "csv", "csv_text", "reference_asset", "visual_dna"}

    def ad_text(o):
        if isinstance(o, list):
            return [t for x in o for t in ad_text(x)]
        if isinstance(o, dict):
            return [t for k, v in o.items() if k not in skip for t in ad_text(v)]
        return [o] if isinstance(o, str) else []

    hits = sorted({m.group(0).lower() for t in ad_text(outs) for m in _CLAIM_RE.finditer(t)})
    assert hits == []
