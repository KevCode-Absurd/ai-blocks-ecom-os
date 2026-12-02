"""Tests for Living Brand Playbooks, TF-IDF Ad Copy RAG, Autonomous Launch (v4), and Launch History vs Baseline."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

from core.console import creative_studio, launch, launch_studio, playbooks


def _png(w: int, h: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    raw = b"\x00" + (b"\x00\x00\x00" * min(w, 2))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _mock_defaults():
    return {
        "mode": "publish", "dry_run": False, "account_id": "577226564072364",
        "naming": {"prefix": "BL", "stages": ["TOF", "MOF", "BOF"], "dated": True, "template": "{prefix} - {stage} - {name} - {dd/mm}"},
        "campaign": {"objective": "OUTCOME_SALES", "budget_level": "CBO", "daily_budget": 5000, "stage": "TOF", "name": "", "bid_strategy": "LOWEST_COST_WITHOUT_CAP"},
        "adset": {"name": "", "preset": "broad", "age_min": 25, "age_max": 65, "gender": "women", "placements": "manual",
                  "positions": ["facebook:feed", "instagram:stream", "instagram:reels"], "include": [], "exclusions": ["111", "222"]},
        "ad": {"cta": "SHOP_NOW", "link_url": "https://example.com"},
        "setup": {"optimization_goal": "VALUE", "event": "PURCHASE", "pixel_id": "999", "countries": ["IN"], "page_id": "888", "advantage_audience": 0},
        "why": {"audience": "Broad leads scale", "budget": "Median surviving launch budget", "age_gender": "Women 25-65 lead ROAS"},
        "insight": {"copy": {"text": "Offer-led copy wins"}, "placements": {"text": "Instagram feed wins"}},
        "data": {"placements_losing": [], "account": {"roas": 3.3}, "breakeven_roas": 5.8},
        "audiences": {"retargeting": [{"id": "333", "name": "ATC 180d"}], "lookalike": [], "buyers": []},
    }


def test_playbooks_build_edit_and_rag(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(launch, "defaults", lambda root: _mock_defaults())
    monkeypatch.setattr(playbooks, "sync_website_context", lambda root, url=None: {
        "url": "https://example.com", "offers": ["Black Friday Up to 15% Off"], "trust_signals": ["Certified purity", "7-day returns"],
    })
    pdir = tmp_path / "playbooks"
    pdir.mkdir(parents=True)
    (pdir / "ad_copy_doc.md").write_text(
        "# Earrings\n\nUp to 15% OFF on handcrafted 18K gold earrings. Certified hallmarked purity with 7-day returns.\n\n"
        "# Bracelets\n\nEveryday lightweight gold bracelets crafted for modern wear. Lifetime exchange guaranteed.",
        encoding="utf-8",
    )
    (pdir / "ad_copy_repo.json").write_text(json.dumps({
        "total": 2, "recent_60d_count": 2, "items": [
            {"ad_id": "1", "format": "video", "headline": "Gold Earrings 15% Off", "primary_text": "Black Friday Live! Handcrafted gold earrings with hallmarked purity.", "roas": 5.4, "spend": 50000, "recent_60d": True},
            {"ad_id": "2", "format": "single_image", "headline": "Everyday Bracelets", "primary_text": "Lightweight bracelets for daily wear with easy exchange.", "roas": 3.2, "spend": 25000, "recent_60d": True},
        ]
    }), encoding="utf-8")
    monkeypatch.setattr(playbooks, "scrape_ad_copy_repo", lambda root, days_recent=60: json.loads((pdir / "ad_copy_repo.json").read_text(encoding="utf-8")))

    res = playbooks.refresh_all(tmp_path, {"use_claude": False})
    assert res["ok"] is True
    assert len(res["written"]) == 13
    assert {"ad_copy", "creative_archetypes", "creative_formats", "campaign_structure", "optimization_goal", "launch_placement",
            "audiences", "demographics", "placements", "enhancements", "landing_pages", "learnings", "live_context"} == set(res["written"])

    # Owner edit persists across non-forced refresh
    playbooks.save_playbook(tmp_path, {"id": "ad_copy", "content": "# Custom Rule\nAlways lead with trust."})
    res2 = playbooks.refresh_all(tmp_path, {"use_claude": False, "force": False})
    assert "ad_copy" not in res2["written"]
    assert "Always lead with trust." in (pdir / "ad_copy.md").read_text(encoding="utf-8")

    # Archetype-aware TF-IDF similarity RAG retrieves matching earrings winners + doc chunks
    hits = playbooks.retrieve_similar_copies(
        tmp_path, "gold earrings black friday", fmt="video", k=4,
        archetype_hints={"face_visible": True, "talent": "model"},
    )
    assert len(hits) >= 2
    assert any("earrings" in (h.get("primary_text") or "").lower() for h in hits)


def test_spoken_directives_and_gp_per_order(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(launch, "defaults", lambda root: _mock_defaults())
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda root: None)
    monkeypatch.setattr(playbooks, "sync_website_context", lambda root, url=None: {
        "url": "https://example.com", "offers": ["BFCM Up to 15% Off"], "trust_signals": ["7-day returns"],
    })
    up = tmp_path / "outputs" / "launch" / "uploads"
    up.mkdir(parents=True)
    (up / "model_face.png").write_bytes(_png(1080, 1350))

    r = launch_studio.autonomous_plan(tmp_path, {
        "uploads": ["model_face.png"],
        "n_primary": 4,
        "n_headlines": 4,
        "note": "This is a BFCM ad, use ABO, exclude 18-24, maximize gross profit per order",
    })
    assert r["draft"]["campaign"]["budget_level"] == "ABO"
    assert r["draft"]["adsets"][0]["age_min"] == 25
    assert r["draft"]["autonomous"]["optimize_for"] == "gp_per_order"
    assert any("BFCM" in t for t in r["directives_applied"])
    assert any("ABO" in t for t in r["directives_applied"])
    assert "visual_archetype" in r["rationale"]
    assert "demographics" in r["rationale"]


def test_autonomous_launch_mixed_formats_and_profit_mode(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(launch, "defaults", lambda root: _mock_defaults())
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda root: None)
    monkeypatch.setattr(playbooks, "sync_website_context", lambda root, url=None: {
        "url": "https://example.com", "offers": ["Black Friday 15% Off"], "trust_signals": ["7-day returns"],
    })
    up = tmp_path / "outputs" / "launch" / "uploads"
    up.mkdir(parents=True)
    (up / "bfcm_reel.png").write_bytes(_png(1080, 1920))
    (up / "bfcm_feed.png").write_bytes(_png(1080, 1080))

    # ROAS-first autonomous build
    r_roas = launch_studio.autonomous_plan(tmp_path, {
        "uploads": ["bfcm_reel.png", "bfcm_feed.png"], "n_primary": 5, "n_headlines": 5, "optimize_for": "roas",
    })
    # Since faa1b7e, mixed 9:16 + feed creatives share 1 Broad ad set by default (learning stays in one place)
    assert len(r_roas["draft"]["adsets"]) == 1
    assert sorted(r_roas["draft"]["adsets"][0]["creative_indexes"]) == [0, 1]
    # ...and the buyer can still ask for the 2 placement ad sets
    r_split = launch_studio.autonomous_plan(tmp_path, {
        "uploads": ["bfcm_reel.png", "bfcm_feed.png"], "n_primary": 2, "n_headlines": 2, "optimize_for": "roas",
        "adset_structure": "split",
    })
    assert len(r_split["draft"]["adsets"]) == 2
    assert len(r_roas["primary_texts"]) == 5
    assert len(r_roas["headlines"]) == 5
    assert r_roas["draft"]["campaign"]["daily_budget"] == 5000
    assert "text_translation" in r_roas["enhancements_off"]

    # Profit-first (POAS) starts more disciplined (80% of median -> 4000)
    r_poas = launch_studio.autonomous_plan(tmp_path, {
        "uploads": ["bfcm_reel.png"], "n_primary": 3, "n_headlines": 3, "optimize_for": "poas",
    })
    assert r_poas["draft"]["campaign"]["daily_budget"] == 4000
    assert len(r_poas["primary_texts"]) == 3
    assert len(r_poas["headlines"]) == 3


def test_percentage_budget_and_creative_studio_closed_loop(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(launch, "defaults", lambda root: _mock_defaults())
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda root: None)
    monkeypatch.setattr(playbooks, "sync_website_context", lambda root, url=None: {
        "url": "https://example.com", "offers": ["BFCM 15% Off"], "trust_signals": ["7-day returns"],
    })
    monkeypatch.setattr(playbooks, "existing_vs_new_summary", lambda root: {
        "existing_starvation_pct": 76.6, "existing_median_spend": 224, "new_median_spend": 5194,
        "existing_sustained_scale_pct": 20.0, "default_mode": "new_campaign",
        "running_campaigns": [{"campaign_id": "123", "name": "BL - TOF - BFCM - 27/11", "daily_spend": 40000, "spend_7d": 280000, "roas_7d": 3.5}],
    })
    up = tmp_path / "outputs" / "launch" / "uploads"
    up.mkdir(parents=True)
    (up / "studio_asset.png").write_bytes(_png(1080, 1920))

    # 1. % budget directive: 5% of ₹40,000 active daily spend = ₹2,000 + conversion goal override
    r_pct = launch_studio.autonomous_plan(tmp_path, {
        "uploads": ["studio_asset.png"],
        "note": "start with a budget of 5%, add to existing campaign, maximise number of conversions",
    })
    assert r_pct["draft"]["campaign"]["daily_budget"] == 2000
    assert r_pct["placement_recommendation"]["mode"] == "existing_campaign"
    assert r_pct["placement_recommendation"]["target_campaign_id"] == "123"
    assert r_pct["draft"]["setup"]["optimization_goal"] == "OFFSITE_CONVERSIONS"
    assert r_pct["optimization_recommendation"]["goal"] == "OFFSITE_CONVERSIONS"

    # 2. Creative Studio: 2yr analysis -> 18 test campaigns -> designer brief -> closed-loop creative attach!
    from core import models as core_models
    monkeypatch.setattr(core_models, "complete", lambda *a, **kw: {"ok": False, "error": "mocked offline"})
    an = creative_studio.analyze_historical_creatives(tmp_path)
    assert "synthesis" in an and "customer_avatars" in an["synthesis"]

    gen = creative_studio.generate_test_campaigns(tmp_path, {"objective": "gp_per_order", "note": "BFCM gifting"})
    assert len(gen["campaigns"]) == 18
    cid = gen["campaigns"][0]["id"]

    br = creative_studio.build_designer_brief(tmp_path, {"campaign_id": cid})
    assert br["ok"] is True
    assert "## 1. The Idea & Why" in br["brief_md"] or "# Creative" in br["brief_md"]
    assert br["campaign"]["status"] == "brief_sent"

    att = creative_studio.attach_and_plan(tmp_path, {"campaign_id": cid, "uploads": ["studio_asset.png"]})
    assert att["ok"] is True
    assert att["campaign"]["status"] == "creative_ready"
    assert att["proposal"]["draft"]["autonomous"]["studio_campaign_id"] == cid

    # 3. Sample copy variations + emoji toggle (tasteful vs none)
    v_em = launch_studio.generate_copy_from_sample(tmp_path, {
        "sample_copy": "Flat 15% off 18K gold bracelets this Black Friday.",
        "n_primary": 4, "n_headlines": 3, "emoji_style": "tasteful",
    })
    assert v_em["ok"] is True and len(v_em["primary_texts"]) == 4
    assert "Flat 15% off" in v_em["primary_texts"][0]["text"]
    assert "✨" in v_em["primary_texts"][0]["text"]

    v_no = launch_studio.generate_copy_from_sample(tmp_path, {
        "sample_copy": "Flat 15% off 18K gold bracelets this Black Friday.",
        "n_primary": 3, "n_headlines": 2, "emoji_style": "none",
    })
    assert "✨" not in v_no["primary_texts"][0]["text"]

    # 4. Site-map auto-URL + UTM resolution vs explicit per-creative override
    (tmp_path / "playbooks" / "website_context.json").write_text(json.dumps({
        "url": "https://shop.example.com",
        "utm_template": "utm_source=Facebook&utm_medium=Ads&utm_campaign={{campaign.name}}&utm_content={{ad.name}}",
        "pages": [
            {"url": "https://shop.example.com", "title": "Homepage", "source": "homepage", "spend": 0, "roas": 0},
            {"url": "https://shop.example.com/m/bracelets", "title": "Bracelets", "source": "site_nav", "spend": 500000, "roas": 3.2},
            {"url": "https://shop.example.com/m/earrings", "title": "Earrings", "source": "site_nav", "spend": 400000, "roas": 3.6},
        ],
    }), encoding="utf-8")
    auto_u = playbooks.resolve_destination_url(tmp_path, "18K Gold Bracelet everyday wear")
    assert auto_u["base_url"] == "https://shop.example.com/m/bracelets"
    assert "utm_source=Facebook" in auto_u["final_url"] and "{{campaign.name}}" in auto_u["final_url"]
    custom_u = playbooks.resolve_destination_url(tmp_path, "anything", override_url="https://shop.example.com/m/special-drop")
    assert custom_u["source"] == "user_override"
    assert custom_u["final_url"].startswith("https://shop.example.com/m/special-drop?utm_source=Facebook")


def test_launch_history_reads_jsonl(tmp_path: Path):
    lp = tmp_path / "outputs" / "launch"
    lp.mkdir(parents=True)
    (lp / "launches.jsonl").write_text(
        json.dumps({"ticket_id": "LA-1", "at": "2026-11-30T10:00:00", "campaign_name": "BL - TOF - BFCM - 30/11", "status": "created_draft"}) + "\n",
        encoding="utf-8",
    )
    h = launch_studio.launch_history(tmp_path)
    assert len(h["items"]) == 1
    assert h["items"][0]["campaign_name"] == "BL - TOF - BFCM - 30/11"


def test_landing_page_playbook_and_studio_v6_lifecycle(tmp_path: Path, monkeypatch):
    from core import models as core_models

    # 1. Generic landing page classifier
    assert playbooks.classify_landing_page_type("https://store.example.com/")[0] == "homepage_general"
    assert playbooks.classify_landing_page_type("https://store.example.com/collections/bracelets")[0] == "category_collection"
    assert playbooks.classify_landing_page_type("https://store.example.com/products/gold-hoop-101")[0] == "product_pdp"
    assert playbooks.classify_landing_page_type("https://store.example.com/m/diwali-flash-sale")[0] == "sale_event_lp"
    assert playbooks.classify_landing_page_type("https://store.example.com/tsearch/rings")[0] == "search_or_other"

    monkeypatch.setattr(launch, "defaults", lambda root: _mock_defaults())
    monkeypatch.setattr(launch_studio, "_gemini_key", lambda root: None)
    monkeypatch.setattr(playbooks, "sync_website_context", lambda root, url=None: {
        "url": "https://shop.example.com",
        "offers": ["Festive 15% Off"],
        "trust_signals": ["Certified purity"],
        "pages": [
            {"url": "https://shop.example.com/", "title": "Homepage", "source": "homepage", "spend": 100000, "roas": 3.8},
            {"url": "https://shop.example.com/collections/earrings", "title": "Earrings", "source": "site_nav", "spend": 60000, "roas": 3.1},
            {"url": "https://shop.example.com/products/everyday-stud-1024", "title": "Everyday Stud", "source": "product", "spend": 0, "roas": 0},
        ],
    })

    # 2. 18 diverse Creative Studio ideas with suggested landing pages
    gen = creative_studio.generate_test_campaigns(tmp_path, {"objective": "roas", "count": 18})
    camps = gen["campaigns"]
    assert len(camps) == 18
    assert {"video", "static", "carousel"} <= {c["format_kind"] for c in camps}
    assert all(c.get("suggested_landing_page", {}).get("url") for c in camps)
    assert len({c["strategy_track"] for c in camps}) >= 4

    # 3. On-demand AI brief via configured creative_briefs model (Opus 5.5) + 0ms cache on 2nd call
    calls = []
    def fake_complete(root, task, system, prompt, **kw):
        calls.append(task)
        return {
            "ok": True,
            "text": (
                "# Creative & Campaign Brief — Test\n\n"
                "## 1. The Idea & Why We're Launching This (Hypothesis)\n"
                "Strong data-backed thesis grounded in account ROAS, visual elements, and landing page routing proof.\n\n"
                "## 2. Media Buyer Setup Sheet\n- Broad Women 35-54, CBO, Value optimization."
            ),
            "model": "claude-opus-5-5",
            "provider": "anthropic",
            "connection": "plan",
            "seconds": 1.2,
        }
    monkeypatch.setattr(core_models, "complete", fake_complete)
    cid = camps[0]["id"]
    br1 = creative_studio.build_designer_brief(tmp_path, {"campaign_id": cid})
    assert br1["ok"] and br1["ai"] is True and br1["model"] == "claude-opus-5-5"
    assert calls == ["creative_briefs"]
    br2 = creative_studio.build_designer_brief(tmp_path, {"campaign_id": cid})
    assert br2["ok"] and len(calls) == 1  # cached, zero extra model call

    # 4. 1-Click Google Docs export fallback when gdrive is absent
    monkeypatch.setattr("shutil.which", lambda name: None)
    exp = creative_studio.export_brief_gdoc(tmp_path, {"campaign_id": cid})
    assert exp["ok"] is True and exp["mode"] == "clipboard_and_docs_new"
    assert exp["url"] == "https://docs.new" and "<h1" in exp["html"]

    # 5. Mark launched & auto-replenish keeps active queue at 18 and archives launched item
    st_res = creative_studio.update_campaign_status(tmp_path, {"campaign_id": cid, "status": "launched", "auto_replenish": True})
    assert st_res["ok"] is True
    assert st_res["replacement"] is not None
    assert len(st_res["campaigns"]) == 18
    assert any(a["id"] == cid and a["status"] == "launched" for a in st_res["archived_campaigns"])
    assert not any(c["id"] == cid for c in st_res["campaigns"])

