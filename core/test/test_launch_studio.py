"""Tests for Speak-to-Launch Studio, multi-source sync status, Plan next blueprints, and desktop agents bundling."""

from __future__ import annotations

import json
import os
import struct
import zlib
from pathlib import Path

import pytest

from core.act import launch_defaults, mcp_runner
from core.console import launch, launch_studio, sync_desk
from core.desktop import build as desktop_build


def _make_png(w: int, h: int) -> bytes:
    """Create a minimal valid PNG of exact dimensions (w, h)."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    raw = b"\x00" + (b"\x00\x00\x00" * min(w, 2))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def test_parse_drive_urls():
    assert launch_studio.parse_drive_url("https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrSt") == ("folder", "1AbCdEfGhIjKlMnOpQrSt")
    assert launch_studio.parse_drive_url("https://drive.google.com/file/d/1XyZ9876543210AbCdEf/view?usp=sharing") == ("file", "1XyZ9876543210AbCdEf")
    assert launch_studio.parse_drive_url("https://docs.google.com/document/d/1DocId1234567890AbCd/edit") == ("doc", "1DocId1234567890AbCd")
    assert launch_studio.parse_drive_url("https://example.com/nope") == (None, None)


def test_inspect_media_aspect_routing(tmp_path: Path):
    reel = tmp_path / "reel_cut.png"
    reel.write_bytes(_make_png(1080, 1920))
    feed = tmp_path / "feed_cut.png"
    feed.write_bytes(_make_png(1080, 1350))
    sq = tmp_path / "square_cut.png"
    sq.write_bytes(_make_png(1080, 1080))

    r1 = launch_studio.inspect_media(reel)
    r2 = launch_studio.inspect_media(feed)
    r3 = launch_studio.inspect_media(sq)
    assert r1["aspect"] == "9:16" and r1["placement_family"] == "reels_stories"
    assert "instagram:reels" in r1["recommended_positions"]
    assert r2["aspect"] == "4:5" and r2["placement_family"] == "feeds"
    assert "instagram:stream" in r2["recommended_positions"]
    assert r3["aspect"] == "1:1" and r3["placement_family"] == "feeds"


def test_scan_and_ideate_mixed_aspect_routing_and_enhancements_off(tmp_path: Path, monkeypatch):
    up = tmp_path / "outputs" / "launch" / "uploads"
    up.mkdir(parents=True)
    (up / "vertical_ring.png").write_bytes(_make_png(1080, 1920))
    (up / "square_ring.png").write_bytes(_make_png(1080, 1080))

    # Offline deterministic mode (no external network call in unit test)
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda root: None)
    monkeypatch.setattr(launch, "defaults", lambda root: {
        "mode": "publish", "dry_run": False, "account_id": "577226564072364",
        "naming": {"prefix": "BL", "stages": ["TOF", "MOF", "BOF"], "dated": True, "template": "{prefix} - {stage} - {name} - {dd/mm}"},
        "campaign": {"objective": "OUTCOME_SALES", "budget_level": "CBO", "daily_budget": 5000, "stage": "TOF", "name": "", "bid_strategy": "LOWEST_COST_WITHOUT_CAP"},
        "adset": {"name": "", "preset": "broad", "age_min": 25, "age_max": 65, "gender": "women", "placements": "manual",
                  "positions": ["facebook:feed", "instagram:stream", "instagram:reels"], "include": [], "exclusions": ["111"]},
        "ad": {"cta": "SHOP_NOW", "link_url": "https://example.com"},
        "setup": {"optimization_goal": "VALUE", "event": "PURCHASE", "pixel_id": "999", "countries": ["IN"], "page_id": "888", "advantage_audience": 0},
        "why": {"audience": "Broad wins"}, "data": {"placements_losing": []}, "audiences": {"retargeting": [], "lookalike": [], "buyers": []},
    })

    scanned = launch_studio.scan_creatives(tmp_path, {"uploads": ["vertical_ring.png", "square_ring.png"]})
    assert len(scanned["scans"]) == 2
    assert scanned["routing"]["split_by_aspect"] is True

    # Re-scan hits SHA-256 cache cleanly
    scanned2 = launch_studio.scan_creatives(tmp_path, {"uploads": ["vertical_ring.png"]})
    assert scanned2["scans"][0]["cached"] is True

    res = launch_studio.ideate(tmp_path, {
        "prompt": "Launch festive diamond rings at ₹7,000",
        "scans": scanned["scans"],
        "copy_bank": "Handcrafted 18k diamond rings made to wear every single day.\nCertified natural diamonds delivered insured.",
    })
    draft = res["draft"]
    assert draft["campaign"]["daily_budget"] == 7000
    assert len(draft["adsets"]) == 2
    assert "9:16" in draft["adsets"][0]["name"]
    assert "Feeds" in draft["adsets"][1]["name"]
    assert len(res["copy_variants"]) == 3
    assert "text_translation" in res["enhancements_off"]
    assert "standard_enhancements" in res["enhancements_off"]

    # Build plan respects multi-variant copy, per-adset routing, and OPT_OUT enhancements
    plan = launch.build_plan(draft, launch.defaults(tmp_path), "LA-TEST-01", launch_defaults.load())
    create_ads = [c for c in plan["mcp"] if c["tool"] == "ads_create_ad"]
    assert len(create_ads) == 2   # 1 vertical ad -> ad_set:1, 1 square ad -> ad_set:2 (not 4!)
    creatives = [c for c in plan["mcp"] if c["tool"] == "ads_create_creative"]
    assert len(creatives[0]["args"]["primary_texts"]) == 3
    dof = json.loads(creatives[0]["args"]["degrees_of_freedom_spec"])
    assert dof["creative_features_spec"]["text_translation"]["enroll_status"] == "OPT_OUT"
    assert dof["creative_features_spec"]["standard_enhancements"]["enroll_status"] == "OPT_OUT"


def test_claude_subscription_strips_anthropic_api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-should-strip")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-keep-gemini")
    env = mcp_runner.child_env()
    assert "ANTHROPIC_API_KEY" not in env
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env.get("GEMINI_API_KEY") == "AIza-keep-gemini"


def test_autonomy_and_publish_live(tmp_path: Path):
    au0 = launch_studio.get_autonomy(tmp_path)
    assert au0["level"] == "human_review"
    au1 = launch_studio.set_autonomy(tmp_path, {"level": "autonomous_guardrailed", "max_daily_budget": 15000})
    assert au1["level"] == "autonomous_guardrailed" and au1["max_daily_budget"] == 15000

    # Set publish mode + connections.yaml
    (tmp_path / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_577226564072364\n", encoding="utf-8")
    act = tmp_path / "outputs" / "act"
    act.mkdir(parents=True, exist_ok=True)
    (act / "mode.json").write_text(json.dumps({"mode": "publish"}), encoding="utf-8")

    called = []

    class FakeRunner:
        def run_call(self, tool, args, cwd=None):
            called.append((tool, args))
            return {"ok": True, "response": {"id": args["entity_id"], "status": "ACTIVE"}}

    out = launch_studio.publish_campaign(tmp_path, {"campaign_id": "1202999888777"}, runner=FakeRunner())
    assert out["ok"] is True and out["status"] == "published"
    assert called[0][0] == "ads_activate_entity"
    assert called[0][1]["publish_as_active"] is True


def test_desktop_build_stages_agents_cleanly(tmp_path: Path):
    staged = desktop_build.stage_agents(tmp_path / "agents")
    assert any(p.endswith("d2c-meta-media-buyer/launch_defaults.yaml") for p in staged)
    assert any(p.endswith("d2c-meta-media-buyer/agent.yaml") for p in staged)
    assert not any(".env" in p or ".duckdb" in p for p in staged)


def test_upload_all_image_video_formats_and_catalog_batch(tmp_path: Path):
    import base64
    import pytest

    payload = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode()
    cases = [
        ("hero.jpg", "image/jpeg", "image", ".jpg"),
        ("story.png", "image/png", "image", ".png"),
        ("packshot.webp", "image/webp", "image", ".webp"),
        ("promo.gif", "image/gif", "image", ".gif"),
        ("lookbook.avif", "image/avif", "image", ".avif"),
        ("iphone_shot.heic", "", "image", ".heic"),
        ("reel.mp4", "video/mp4", "video", ".mp4"),
        ("cut.mov", "video/quicktime", "video", ".mov"),
        ("clip.webm", "video/webm", "video", ".webm"),
        ("master.mkv", "video/x-matroska", "video", ".mkv"),
        ("legacy.avi", "", "video", ".avi"),
        ("mobile.m4v", "video/x-m4v", "video", ".m4v"),
        ("raw_cam.3gp", "video/3gpp", "video", ".3gp"),
    ]
    uploaded_names = []
    for fname, mime, expected_kind, expected_ext in cases:
        res = launch.save_upload(tmp_path, {"name": fname, "type": mime, "data": f"data:{mime or 'application/octet-stream'};base64,{payload}"})
        assert res["kind"] == expected_kind
        assert res["upload"].endswith(expected_ext)
        raw, served_mime, _ = launch.read_upload(tmp_path, {"name": res["upload"]})
        assert len(raw) > 0 and served_mime.startswith(expected_kind + "/")
        uploaded_names.append(res["upload"])

    # Unsafe non-media & SVG must still be rejected
    with pytest.raises(ValueError):
        launch.save_upload(tmp_path, {"name": "bad.svg", "type": "image/svg+xml", "data": payload})
    with pytest.raises(ValueError):
        launch.save_upload(tmp_path, {"name": "bad.exe", "type": "application/octet-stream", "data": payload})

    # Multiple catalog images scanned together (up to 24 files, well above old 6/12 caps)
    scans = launch_studio.scan_creatives(tmp_path, {"uploads": uploaded_names})
    assert len(scans["scans"]) == len(cases)
    assert any(s["kind"] == "video" and s["upload"].endswith(".mkv") for s in scans["scans"])
    assert any(s["kind"] == "image" and s["upload"].endswith(".webp") for s in scans["scans"])


def test_organize_creatives_detects_carousel_sequence_and_builds_carousel_plan(tmp_path: Path, monkeypatch):
    import base64
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda root: None)

    # Create 3 square (1080x1080) PNG headers uploaded OUT OF ORDER: Slide 3, Slide 1, Slide 2
    sq_png = _make_png(1080, 1080)
    b64 = base64.b64encode(sq_png).decode()
    u3 = launch.save_upload(tmp_path, {"name": "Slide_3_Offer.png", "type": "image/png", "data": b64})["upload"]
    u1 = launch.save_upload(tmp_path, {"name": "Slide_1_Hook.png", "type": "image/png", "data": b64})["upload"]
    u2 = launch.save_upload(tmp_path, {"name": "Slide_2_Detail.png", "type": "image/png", "data": b64})["upload"]

    org = launch_studio.organize_creatives(tmp_path, {
        "uploads": [u3, u1, u2],
        "names": {u3: "Slide_3_Offer.png", u1: "Slide_1_Hook.png", u2: "Slide_2_Detail.png"},
    })
    assert org["ok"] is True
    assert org["recommended_format"] == "carousel"
    assert org["has_defined_order"] is True
    ordered_uploads = [it["upload"] for it in org["items"]]
    assert ordered_uploads == [u1, u2, u3]
    for it in org["items"]:
        assert it["headline"] and len(it["headline"]) <= 40
        assert it["subheadline"] and len(it["subheadline"]) <= 30

    # Verify launch.check, launch.build_plan, and launch.pending_uploads for Carousel ad
    d_unit = {
        "account_id": "123456",
        "naming": {"prefix": "TST", "stages": ["TOF"]},
        "setup": {"pixel_id": "999", "page_id": "555", "countries": ["IN"], "optimization_goal": "OFFSITE_CONVERSIONS", "event": "PURCHASE"},
        "audiences": {"buyers": []},
        "data": {"account": {"cpa": 1000}},
    }
    draft = {
        "campaign": {"name": "Festive Carousel", "stage": "TOF", "objective": "OUTCOME_SALES", "budget_level": "CBO", "daily_budget": 5000, "date": "30/11"},
        "adsets": [{"preset": "broad", "age_min": 25, "age_max": 54, "gender": "women", "placements": "manual", "positions": ["instagram:stream", "facebook:feed"], "exclusions": []}],
        "ads": [{
            "source": "upload",
            "format": "carousel",
            "upload": u1,
            "name": "Festive Carousel (3 cards)",
            "primary_text": "Discover our handcrafted festive collection.",
            "cta": "SHOP_NOW",
            "link_url": "https://example.com/collections/festive",
            "cards": [
                {"upload": u1, "kind": "image", "headline": "Card 1 Hook", "description": "Sub 1", "link_url": "https://example.com/p1"},
                {"upload": u2, "kind": "image", "headline": "Card 2 Detail", "description": "Sub 2", "link_url": "https://example.com/p2"},
                {"upload": u3, "kind": "image", "headline": "Card 3 Offer", "description": "Sub 3", "link_url": "https://example.com/p3"},
            ],
        }],
    }
    chk = launch.check(draft, d_unit)
    assert chk["ok"] is True, chk["errors"]
    plan = launch.build_plan(draft, d_unit, "LA-20261130-193000-car1")
    assert plan["status_after"] == "PAUSED"
    creatives = [c for c in plan["mcp"] if c["tool"] == "ads_create_creative"]
    assert len(creatives) == 1
    c_args = creatives[0]["args"]
    assert c_args["multi_share_optimized"] is False and c_args["multi_share_end_card"] is False
    child_att = json.loads(c_args["child_attachments"])
    assert [a["name"] for a in child_att] == ["Card 1 Hook", "Card 2 Detail", "Card 3 Offer"]
    assert [a["description"] for a in child_att] == ["Sub 1", "Sub 2", "Sub 3"]
    assert [a["link"] for a in child_att] == ["https://example.com/p1", "https://example.com/p2", "https://example.com/p3"]
    pend = launch.pending_uploads(plan["mcp"])
    assert [p["upload"] for p in pend] == [u1, u2, u3]
