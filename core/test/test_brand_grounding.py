"""Tests for Phase 8 Brand Grounding Engine, Copy Blacklist Linter & Console Routes (T8.3)."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import duckdb
import pytest

from core.console import access, desk_routes
from core.engine import brand_brain, brand_grounding
from core.test.test_brand_brain import _seed_full_brand


def _seed_grounding_corpus(root: Path) -> Path:
    """Extend a fictional brand workspace with rich historical corpus, creative tags, snapshot & experiments."""
    _seed_full_brand(root, grounded=True, include_em_dash=False)

    # Extra banned_words + theme
    bb_cfg = json.loads((root / "brand_brain.json").read_text(encoding="utf-8"))
    bb_cfg["creative"]["banned_words"] = ["cheap", "plastic"]
    (root / "brand_brain.json").write_text(json.dumps(bb_cfg, indent=2), encoding="utf-8")
    (root / "brand_theme.json").write_text(json.dumps({
        "name": "Solis Craft",
        "accent": "#C65D3B",
        "deep": "#2A1F1A",
        "ink": "#181512",
        "page": "#F6F1EA",
        "paper": "#FFFDF9",
        "heading_font": "Fraunces",
        "body_font": "Inter",
    }, indent=2), encoding="utf-8")

    # Playbooks corpus
    pdir = root / "playbooks"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "ad_copy_repo.json").write_text(json.dumps({
        "scraped_at": "2026-12-01T10:00:00",
        "total": 2,
        "recent_60d_count": 2,
        "items": [
            {
                "ad_id": "ad_101",
                "ad_name": "Morning Pour Stoneware Set",
                "campaign_name": "TOF Mug Set",
                "format": "video",
                "headline": "Still warm on your last sip",
                "primary_text": "Most thin porcelain mugs lose heat in six minutes.\nOur kiln-fired stoneware walls hold morning warmth longer.",
                "cta": "SHOP_NOW",
                "spend": 24000,
                "purchases": 28,
                "roas": 4.6,
            },
            {
                "ad_id": "ad_102",
                "ad_name": "Gifter Unboxing Static",
                "campaign_name": "Gifting Espresso",
                "format": "single_image",
                "headline": "Gift-ready stoneware in linen wrap",
                "primary_text": "Double-walled transit box plus free replacement guarantee.",
                "cta": "LEARN_MORE",
                "spend": 9000,
                "purchases": 9,
                "roas": 3.1,
            },
        ],
    }, indent=2), encoding="utf-8")

    (pdir / "ad_copy.md").write_text(
        "# Ad Copy Playbook\n\n"
        "## Winning Copy Insights\n"
        "- From your data: Offer + craft detail yields 4.2x ROAS.\n\n"
        "## Top-ROAS Proven Examples\n"
        "- **4.60x ROAS** (`video`, Rs 24,000): *Still warm on your last sip* - Hand-glazed stoneware built for slow mornings.\n",
        encoding="utf-8",
    )
    (pdir / "ad_copy_doc.md").write_text(
        "Solis Craft Master Copy Doc\n\n"
        "Pour-Over Ritual Headline\n"
        "Kiln-fired at 1220C with a thick comfortable handle. Shop Now.\n",
        encoding="utf-8",
    )
    (pdir / "creative_analysis.json").write_text(json.dumps({
        "analyzed_at": "2026-12-01",
        "lookback_days": 90,
        "stats": {"baseline_roas": 2.9, "total_ads_analyzed": 18},
        "synthesis": {
            "executive_summary": "Tactile morning pour shots outperform plain studio packshots.",
            "must_include_elements": [{"element": "Visible steam over matte stoneware rim"}],
            "avoid_elements": [{"element": "Cluttered neon discount badges"}],
        },
    }, indent=2), encoding="utf-8")
    (pdir / "creative_archetypes.md").write_text(
        "# Creative Visuals\n- Hands pouring coffee into stoneware outperforms static shots.\n",
        encoding="utf-8",
    )
    (pdir / "creative_formats.md").write_text(
        "# Formats\n- Video 10-20s: 3.9x ROAS\n",
        encoding="utf-8",
    )
    (pdir / "demographics.md").write_text(
        "# Demographics\n- Ages 27 to 44 drive 72% of purchases.\n",
        encoding="utf-8",
    )
    (pdir / "website_context.json").write_text(json.dumps({
        "url": "https://soliscraft.example",
        "title": "Solis Craft Stoneware",
        "description": "Small-batch ceramic mugs built for slow mornings.",
        "offers": ["Free transit replacement guarantee"],
        "trust_signals": ["Lead-free mineral glazes", "Double-walled packaging"],
        "categories": ["Mug Sets", "Pour-Over Drippers"],
    }, indent=2), encoding="utf-8")
    (pdir / "site_catalog.json").write_text(json.dumps({
        "url": "https://soliscraft.example",
        "total": 2,
        "pages": [
            {"title": "Solis Stoneware Mug Set", "url": "https://soliscraft.example/products/stoneware-mug-set"},
            {"title": "Solis Pour-Over Dripper", "url": "https://soliscraft.example/products/pour-over-dripper"},
        ],
    }, indent=2), encoding="utf-8")

    # Creative tags v2
    t2_dir = root / "creative_library" / "tags_v2"
    t2_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(3):
        (t2_dir / f"asset_{idx}.json").write_text(json.dumps({
            "shot_type": "close_up_pour",
            "shoot_style": "natural_morning",
            "setting": "kitchen_counter",
            "lighting": "warm_window",
            "colour_mood": "earthy_terracotta",
        }), encoding="utf-8")

    # Landing desk site snapshot
    snap_dir = root / "outputs" / "landing_desk" / "site_snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    (snap_dir / "2026-12-01_home.json").write_text(json.dumps({
        "url": "https://soliscraft.example",
        "title": "Solis Craft \u2014 Home",
        "headlines": ["Built for slow mornings", "Kiln-fired stoneware that stays warm"],
        "offers": ["Free replacement on transit damage"],
    }), encoding="utf-8")

    # Recursive experiments winners & losers
    exp_dir = root / "outputs" / "desk"
    exp_dir.mkdir(parents=True, exist_ok=True)
    (exp_dir / "recursive_experiments.json").write_text(json.dumps({
        "experiments": [
            {"id": "exp_1", "title": "Thermal Steam Hook", "status": "won", "takeaway": "+28% thumbstop rate"},
            {"id": "exp_2", "title": "Generic Discount Banner", "status": "lost", "takeaway": "Higher CPA, weaker retention"},
        ],
    }, indent=2), encoding="utf-8")

    # Warehouse DuckDB ad copy row
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("""
        CREATE TABLE main.meta_creatives (
            ad_id VARCHAR, ad_name VARCHAR, campaign_name VARCHAR,
            format VARCHAR, headline VARCHAR, primary_text VARCHAR, cta VARCHAR
        )
    """)
    con.execute("""
        CREATE TABLE main.meta_daily_insights (
            date VARCHAR, level VARCHAR, ad_id VARCHAR,
            spend DOUBLE, purchases DOUBLE, purchase_value DOUBLE
        )
    """)
    con.execute("""
        INSERT INTO main.meta_creatives VALUES
        ('db_ad_1', 'Dripper Studio Cut', 'Pour-Over TOF', 'video', 'Brew cleaner mornings', 'Thick stoneware rim keeps heat steady.', 'ORDER_NOW')
    """)
    con.execute("""
        INSERT INTO main.meta_daily_insights VALUES
        ('2026-12-01', 'ad', 'db_ad_1', 6000, 10, 30000)
    """)
    con.close()

    # Reference script
    brand_grounding.upsert_reference_script(root, {
        "title": "Founder Kiln Shoot",
        "kind": "video_script",
        "product": "Solis Stoneware Mug Set",
        "platform": "meta",
        "hook": "Watch how long a 320ml stoneware mug stays hot \u2014 side by side.",
        "cta": "Build Your Mug Set",
        "script_text": "Most thin mugs drop temperature before you finish answering two emails.",
        "source_url": "https://soliscraft.example/shoot-notes",
        "performance_note": "4.8x ROAS",
    })
    return root


def test_reference_scripts_crud_and_validation(tmp_path):
    root = tmp_path / "brand"
    assert brand_grounding.list_reference_scripts(root) == []

    saved = brand_grounding.upsert_reference_script(root, {
        "title": "UGC Unboxing \u2014 Batch 1",
        "kind": "influencer_script",
        "product": "Solis Stoneware Mug Set",
        "platform": "instagram",
        "hook": "Why I retired my thin porcelain mugs \u2014 honest test",
        "cta": "Shop Mug Sets",
        "script_text": "Line one \u2014 feels hefty in hand.\nLine two keeps coffee hot.",
        "source_url": "https://soliscraft.example/reels/1",
        "performance_note": "3.9x ROAS",
    })
    assert saved["ok"] is True
    assert saved["kind"] == "influencer_script"
    assert "\u2014" not in json.dumps(saved, ensure_ascii=False)
    assert "Line one - feels hefty in hand." in saved["script_text"]

    # Upsert update preserves id and created_at
    updated = brand_grounding.upsert_reference_script(root, {
        "id": saved["id"],
        "title": "UGC Unboxing Batch 1 Updated",
        "kind": "shoot_notes",
        "performance_note": "4.5x ROAS",
    })
    assert updated["id"] == saved["id"]
    assert updated["created_at"] == saved["created_at"]
    assert updated["kind"] == "shoot_notes"
    assert updated["performance_note"] == "4.5x ROAS"
    assert len(brand_grounding.list_reference_scripts(root)) == 1

    # Add remaining allowed kinds
    for k in ("video_script", "ad_copy", "url_sample"):
        res = brand_grounding.upsert_reference_script(root, {"title": f"Sample {k}", "kind": k})
        assert res["kind"] == k
    assert len(brand_grounding.list_reference_scripts(root)) == 4

    with pytest.raises(ValueError):
        brand_grounding.upsert_reference_script(root, {"title": "Bad", "kind": "unknown_kind"})
    with pytest.raises(ValueError):
        brand_grounding.upsert_reference_script(root, {"kind": "video_script"})


def test_build_grounding_packet_unifies_all_sources_and_zero_em_dashes(tmp_path):
    root = _seed_grounding_corpus(tmp_path / "solis")
    pkt = brand_grounding.build_grounding_packet(
        root,
        product_name="Solis Stoneware Mug Set",
        avatar_name="The Morning Ritualist",
    )

    assert pkt["brand_name"] == "Solis Craft"
    assert "\u2014" not in json.dumps(pkt, ensure_ascii=False)

    # Historical ad copy, DuckDB, snapshots, scripts, quotes
    assert any("Still warm on your last sip" in h for h in pkt["winning_headlines"])
    assert any("Brew cleaner mornings" in h for h in pkt["winning_headlines"])
    assert any("320ml stoneware mug" in hk for hk in pkt["winning_hooks"])
    assert len(pkt["winning_bodies"]) >= 3
    assert "Shop Now" in pkt["real_cta_verbs"]
    assert "Build Your Mug Set" in pkt["real_cta_verbs"]

    # Customer quotes + pains + objections
    quote_texts = " ".join(q["text"] for q in pkt["customer_quotes"])
    assert "thin porcelain mugs" in quote_texts
    assert "double-walled" in quote_texts.lower() or "arrived" in quote_texts.lower() or "broken" in quote_texts.lower()

    # Visual identity & voice fingerprint
    assert "#C65D3B" in pkt["visual_identity"]["hexes"]
    assert pkt["visual_identity"]["typography"].get("Headings") == "Fraunces"
    vf = pkt["voice_fingerprint"]
    assert vf["personality"]
    assert vf["dos"] and vf["donts"]
    assert "cheap" in vf["banned_words"]
    assert "unbreakable" in vf["banned_claims"]
    assert isinstance(vf["avg_sentence_words"], float) and vf["avg_sentence_words"] > 0
    assert vf["tone_markers"]

    # Experiments & creative intelligence
    assert len(pkt["experiment_winners"]) == 1
    assert len(pkt["experiment_losers"]) == 1
    assert pkt["creative_intelligence"]["tags_v2"]["total_files"] == 3
    assert pkt["storefront"]["site_snapshot"]["title"] == "Solis Craft - Home"

    # Coverage metrics
    cov = pkt["coverage"]
    assert cov["brand_brain_files"] == 9
    assert cov["ad_copy_samples"] >= 4
    assert cov["creative_tags"] == 3
    assert cov["reference_scripts"] == 1
    assert cov["site_snapshot"] >= 1
    assert cov["meta_winners"] >= 2
    assert cov["experiment_winners"] == 1
    assert cov["grounding_readiness_pct"] >= 80

    # Empty workspace degrades gracefully
    empty_pkt = brand_grounding.build_grounding_packet(tmp_path / "empty_brand")
    assert empty_pkt["coverage"]["grounding_readiness_pct"] == 0
    assert empty_pkt["reference_scripts"] == []


@pytest.mark.parametrize(("sample", "expected_rule"), [
    ("Built for mornings \u2014 no compromises.", "em_dash"),
    ("Built for mornings -- no compromises.", "em_dash"),
    ("It's not about speed. It's not about price. It's about craft.", "false_contrast_stack"),
    ("Not hype. Not fluff. Just stoneware.", "false_contrast_stack"),
    ("More mugs. More warmth. More calm.", "parallel_repetition_stack"),
    ("Same clay. Same glaze. Same studio.", "parallel_repetition_stack"),
    ("No cracks. No leaks. No fuss.", "parallel_repetition_stack"),
    ("People with taste. People with rituals. People with standards.", "parallel_repetition_stack"),
    ("Clay works. Glaze holds. Coffee stays.", "triple_short_sentence_stack"),
    ("But what does that actually mean? Thick walls hold heat.", "rhetorical_section_opener"),
    ("So, how does it work? Our kiln reaches 1220C.", "rhetorical_section_opener"),
    ("Here's the truth: thin mugs cool down fast.", "rhetorical_section_opener"),
    ("Imagine waking up to a calm kitchen counter.", "imagine_opener"),
    ("Let's dive in to what makes stoneware hold heat.", "ai_slop_cliche"),
    ("Here's the thing: at the end of the day this is a game-changer.", "ai_slop_cliche"),
    ("In today's fast-paced digital world, elevate your morning and unleash calm.", "ai_slop_cliche"),
    ("Revolutionary craft to unlock the secret and seamlessly delve into a tapestry, a testament! More on that later.", "ai_slop_cliche"),
    ("Stoneware might help and could potentially keep drinks hot in many cases.", "over_hedging"),
    ("Drink hot coffee every morning! \U0001f525\u2728\U0001f680\U0001f389", "emoji_overload"),
    ("Order your set right now!!! Limited stock!!", "exclamation_overload"),
])
def test_lint_copy_quality_enforces_all_blacklist_rules(sample, expected_rule):
    report = brand_grounding.lint_copy_quality(sample)
    assert "\u2014" not in json.dumps(report, ensure_ascii=False)
    rules = {v["rule"] for v in report["violations"]}
    assert expected_rule in rules, f"Expected {expected_rule} in {rules} for: {sample}"
    assert report["passed"] is False
    assert report["score"] < 90


def test_lint_copy_quality_brand_guardrails_and_clean_copy(tmp_path):
    root = _seed_grounding_corpus(tmp_path / "guard")
    pkt = brand_grounding.build_grounding_packet(root)

    # Clean, grounded copy passes with zero violations and hits brand grounding tokens
    good_copy = (
        "Solis Craft fires the Solis Stoneware Mug Set at 1220C so your morning coffee stays warm on your last sip. "
        "Every set ships in a double-walled transit box with a free replacement guarantee."
    )
    ok_res = brand_grounding.lint_copy_quality(good_copy, grounding=pkt)
    assert ok_res["passed"] is True
    assert ok_res["score"] == 100
    assert ok_res["violations"] == []
    assert any("Solis" in h for h in ok_res["grounding_hits"])

    # Normal two-sentence copy without trigger openers must not false-positive parallel repetition
    normal_two = "We fire every batch in small studio runs. We pack each mug inside recycled pulp inserts."
    assert brand_grounding.lint_copy_quality(normal_two)["passed"] is True

    # Brand-banned words & claims caught
    bad_brand = "Our cheap plastic-free mug is completely unbreakable for life."
    bad_res = brand_grounding.lint_copy_quality(bad_brand, grounding=pkt)
    rules = {v["rule"] for v in bad_res["violations"]}
    assert "brand_banned_word" in rules
    assert "brand_banned_claim" in rules
    assert bad_res["passed"] is False


def test_clean_slop_copy_rewrites_and_improves_score(tmp_path):
    root = _seed_grounding_corpus(tmp_path / "cleaner")
    pkt = brand_grounding.build_grounding_packet(root)

    slop = (
        "Let's dive in! Imagine waking up to a game-changer \u2014 the Solis Stoneware Mug Set.\n\n"
        "Here's the thing: it's not about hype. It's not about luck. It's about kiln-fired stoneware.\n\n"
        "More warmth. More comfort. More mornings! This might help and could potentially upgrade your coffee in many cases!!! \U0001f525\u2728\U0001f680"
    )
    before = brand_grounding.lint_copy_quality(slop, grounding=pkt)
    cleaned, after = brand_grounding.clean_slop_copy(slop, grounding=pkt)

    assert "\u2014" not in cleaned
    assert "\u2014" not in json.dumps(after, ensure_ascii=False)
    assert after["score"] > before["score"]
    assert after["passed"] is True
    assert after["violations"] == []
    assert "Solis Stoneware Mug Set" in cleaned


def test_brand_grounding_and_knowledge_routes(tmp_path, monkeypatch):
    root = _seed_grounding_corpus(tmp_path / "routes_brand")
    desk_routes.load()

    # Existing routes still intact
    for old_get in ("desk/brandbrain/state", "desk/brandbrain/file", "desk/brandbrain/asset"):
        assert old_get in desk_routes.GET
    for old_post in ("desk/brandbrain/file", "desk/brandbrain/review", "desk/brandbrain/learn"):
        assert old_post in desk_routes.POST

    # New routes registered
    for new_get in (
        "desk/brand-brain/grounding",
        "desk/brand-brain/reference-scripts",
        "desk/knowledge/search",
        "desk/knowledge/summary",
    ):
        assert new_get in desk_routes.GET
        assert getattr(desk_routes.GET[new_get], "nocache", False) is True
    assert "desk/brand-brain/reference-scripts" in desk_routes.POST
    assert "desk/brand-brain/lint-copy" in desk_routes.POST
    assert access.needed("desk/brand-brain/reference-scripts", {}) == "editor"
    assert access.needed("desk/brand-brain/lint-copy", {}) == "viewer"

    # Grounding GET
    g_res = desk_routes.handle_get(root, "desk/brand-brain/grounding", {"product": "Solis Stoneware Mug Set"}, {})
    assert g_res["brand_name"] == "Solis Craft"
    assert g_res["coverage"]["reference_scripts"] == 1
    assert "\u2014" not in json.dumps(g_res, ensure_ascii=False)

    # Reference scripts GET + POST
    s_before = desk_routes.handle_get(root, "desk/brand-brain/reference-scripts", {}, {})
    assert len(s_before["items"]) == 1
    s_post = desk_routes.handle_post(
        root,
        "desk/brand-brain/reference-scripts",
        {"title": "Studio Reel V2", "kind": "ad_copy", "hook": "Stop drinking lukewarm coffee \u2014 switch to stoneware"},
        {"by": "owner"},
    )
    assert s_post["ok"] is True
    assert "\u2014" not in s_post["hook"]
    assert len(desk_routes.handle_get(root, "desk/brand-brain/reference-scripts", {}, {})["items"]) == 2

    # Lint copy POST (lint + clean)
    l_res = desk_routes.handle_post(
        root,
        "desk/brand-brain/lint-copy",
        {"text": "Let's dive in! Solis Craft mug \u2014 game-changer.", "clean": False},
        {"by": "viewer"},
    )
    assert l_res["ok"] is True and l_res["passed"] is False and l_res["cleaned"] is False
    c_res = desk_routes.handle_post(
        root,
        "desk/brand-brain/lint-copy",
        {"text": "Let's dive in! Solis Craft mug \u2014 game-changer.", "clean": True},
        {"by": "viewer"},
    )
    assert c_res["ok"] is True and c_res["cleaned"] is True and c_res["passed"] is True
    assert "\u2014" not in c_res["cleaned_text"]

    # Knowledge routes gracefully handle missing core.knowledge.desk_rag
    monkeypatch.setitem(sys.modules, "core.knowledge.desk_rag", None)
    k_search_off = desk_routes.handle_get(root, "desk/knowledge/search", {"q": "hooks"}, {})
    k_sum_off = desk_routes.handle_get(root, "desk/knowledge/summary", {}, {})
    assert k_search_off["ok"] is False and k_search_off["cards"] == []
    assert k_sum_off["ok"] is False

    # Knowledge routes delegate cleanly when desk_rag is available
    fake_rag = types.ModuleType("core.knowledge.desk_rag")
    fake_rag.retrieve_for_desk = lambda root, query, domain=None, skill=None, k=8: {
        "cards": [{"id": "c1", "title": "Lead with thermal proof \u2014 3s", "domain": domain or "creative", "claim": "Show steam early."}],
        "domain": domain,
    }
    fake_rag.library_summary = lambda root=None: {
        "total_cards": 14,
        "domains": {"creative": 9, "cro": 5},
    }
    monkeypatch.setitem(sys.modules, "core.knowledge.desk_rag", fake_rag)

    k_search_on = desk_routes.handle_get(root, "desk/knowledge/search", {"q": "steam", "domain": "creative", "k": "5"}, {})
    k_sum_on = desk_routes.handle_get(root, "desk/knowledge/summary", {}, {})
    assert k_search_on["ok"] is True
    assert len(k_search_on["cards"]) == 1
    assert "\u2014" not in k_search_on["cards"][0]["title"]
    assert k_sum_on["ok"] is True and k_sum_on["total_cards"] == 14
    assert k_sum_on["domains"]["creative"] == 9


def test_knowledge_routes_with_real_desk_rag(tmp_path):
    root = _seed_grounding_corpus(tmp_path / "real_rag_brand")
    desk_routes.load()

    sum_res = desk_routes.handle_get(root, "desk/knowledge/summary", {}, {})
    assert sum_res["ok"] is True
    assert isinstance(sum_res.get("domains"), dict)
    assert "total_cards" in sum_res

    search_res = desk_routes.handle_get(
        root,
        "desk/knowledge/search",
        {"q": "creative hook", "domain": "creative", "k": "4"},
        {},
    )
    assert search_res["ok"] is True
    assert isinstance(search_res.get("cards"), list)
    assert search_res.get("desk") == "creative"
    assert "\u2014" not in json.dumps(search_res, ensure_ascii=False)


def test_packet_and_parses_are_reused_until_a_source_changes(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(brand_brain, "_RACY_NS", 0)          # trust files written a moment ago
    monkeypatch.setattr(brand_brain, "_CACHE", {})
    root = _seed_grounding_corpus(tmp_path / "brand")
    calls = []
    real = brand_grounding._build_grounding_packet
    monkeypatch.setattr(brand_grounding, "_build_grounding_packet", lambda *a, **k: calls.append(1) or real(*a, **k))

    first = brand_grounding.build_grounding_packet(root)
    first["brand_name"] = "changed by a caller"
    first["winning_hooks"].append("changed by a caller")
    second = brand_grounding.build_grounding_packet(root)
    assert len(calls) == 1 and second["brand_name"] != "changed by a caller"
    assert "changed by a caller" not in second["winning_hooks"]
    brand_grounding.build_grounding_packet(root, product_name="anything")       # another key builds again
    assert len(calls) == 2

    ctx = brand_brain.compile_context(root)
    ctx["avatars"].clear()
    assert brand_brain.compile_context(root)["avatars"]                    # callers get their own copy

    gl = root / "brand_brain" / "brand-guidelines.md"
    gl.write_text(gl.read_text(encoding="utf-8") + "\n- Never say cheap twice.\n", encoding="utf-8")
    st = gl.stat()
    os.utime(gl, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    third = brand_grounding.build_grounding_packet(root)
    assert len(calls) == 3 and third["brain_hash"] != second["brain_hash"]

    other = _seed_grounding_corpus(tmp_path / "other")                      # never shared across brand folders
    brand_grounding.build_grounding_packet(other)
    assert len(calls) == 4


def test_fresh_files_are_never_served_from_the_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(brand_brain, "_CACHE", {})
    root = _seed_grounding_corpus(tmp_path / "brand")                        # written just now
    assert brand_brain.files_signature(root / "brand_brain") is None
    brand_grounding.build_grounding_packet(root)
    assert brand_brain._CACHE == {}
