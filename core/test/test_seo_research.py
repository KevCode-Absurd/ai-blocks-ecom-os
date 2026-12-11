"""Unit tests for the D2C Open-SEO Intelligence Engine (core/engine/seo_research.py) and Tonsky icon uniqueness."""

from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb
import pytest

from core.engine import seo_research


def _make_brand(tmp_path: Path, *, with_key: bool = False) -> Path:
    root = tmp_path / "lumen-skin"
    (root / "brand_brain").mkdir(parents=True)
    (root / "outputs" / "seo_desk").mkdir(parents=True)
    (root / "brand.yaml").write_text("name: Lumen Skin\ncurrency: INR\nwebsite: https://lumenskin.example.com\n", encoding="utf-8")
    (root / "brand_brain" / "products.md").write_text("# Vitamin C Serum\n- Barrier Repair Moisturizer\n- Mineral Sunscreen SPF 50\n", encoding="utf-8")
    if with_key:
        (root / ".env").write_text("DATAFORSEO_API_KEY=demo_user:demo_secret_token\n", encoding="utf-8")
    else:
        (root / ".env").write_text("", encoding="utf-8")
    return root


def test_d2c_intent_and_opportunity_scoring():
    assert seo_research.classify_d2c_intent("buy vitamin c serum online")[0] == "pdp_transactional"
    assert seo_research.classify_d2c_intent("minimalist vs ordinary vitamin c")[0] == "comparison"
    assert seo_research.classify_d2c_intent("how to layer retinol")[0] == "informational"
    assert seo_research.classify_d2c_intent("gold mangalsutra", "https://shop.example/collections/mangalsutra")[0] == "collection"
    assert seo_research.classify_url_kind("https://shop.example/collections/serums") == "collection"
    assert seo_research.classify_url_kind("https://shop.example/products/vit-c") == "product"
    high = seo_research.score_d2c_opportunity(3000, 1.8, 18, "pdp_transactional")
    low = seo_research.score_d2c_opportunity(50, 0.0, 85, "informational")
    assert high > low and 1 <= low <= 100 and 1 <= high <= 100


def test_dataforseo_keyword_research_spend_cap_and_no_secret_leak(tmp_path: Path):
    root = _make_brand(tmp_path, with_key=True)
    st = seo_research.get_state(root)
    assert st["dataforseo"]["configured"] is True
    assert "demo_secret_token" not in json.dumps(st)

    def mock_fetcher(endpoint: str, payload: dict, auth_header: str) -> dict:
        assert auth_header.startswith("Basic ")
        assert "keyword_ideas" in endpoint
        return {
            "cost": 0.05,
            "tasks": [{
                "result": [{
                    "items": [
                        {
                            "keyword": "vitamin c serum for oily skin",
                            "keyword_info": {"search_volume": 4400, "cpc": 1.45},
                            "keyword_properties": {"keyword_difficulty": 24},
                        },
                        {
                            "keyword": "face serums",
                            "keyword_info": {"search_volume": 12000, "cpc": 0.90},
                            "keyword_properties": {"keyword_difficulty": 52},
                        },
                    ]
                }]
            }],
        }

    res = seo_research.research_keywords(root, ["vitamin c serum"], fetcher=mock_fetcher)
    assert len(res["keywords"]) == 2
    assert res["dataforseo"]["used_usd"] == pytest.approx(0.05, abs=1e-4)
    assert res["keywords"][0]["source"] == "dataforseo"

    # Hard spend cap enforcement blocks calls before hitting network
    seo_research.save_settings(root, monthly_cap_usd=0.5)
    # Simulate spend already at cap
    raw_path = root / "outputs" / "seo_desk" / "research.json"
    saved = json.loads(raw_path.read_text(encoding="utf-8"))
    saved["spend"]["used_usd"] = 0.49
    raw_path.write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError, match="cap reached"):
        seo_research.research_keywords(root, ["retinol"], fetcher=mock_fetcher)


def test_competitor_collection_spy_and_rank_tracker_delta(tmp_path: Path):
    root = _make_brand(tmp_path, with_key=True)

    def comp_fetcher(endpoint: str, payload: dict, auth_header: str) -> dict:
        if "ranked_keywords" in endpoint:
            return {
                "cost": 0.06,
                "tasks": [{
                    "result": [{
                        "items": [
                            {
                                "keyword_data": {
                                    "keyword": "vitamin c face serum",
                                    "keyword_info": {"search_volume": 6600, "cpc": 1.2},
                                    "keyword_properties": {"keyword_difficulty": 29},
                                },
                                "ranked_serp_element": {
                                    "serp_item": {
                                        "rank_group": 2,
                                        "etv": 1120.5,
                                        "url": "https://rival.example.com/collections/vitamin-c",
                                    }
                                },
                            }
                        ]
                    }]
                }],
            }
        # SERP organic live rank check
        return {
            "cost": 0.004,
            "tasks": [{
                "result": [{
                    "items": [
                        {"type": "organic", "rank_group": 4, "domain": "lumenskin.example.com", "url": "https://lumenskin.example.com/collections/vitamin-c"}
                    ]
                }]
            }],
        }

    out = seo_research.spy_competitor(root, "https://www.rival.example.com/", fetcher=comp_fetcher)
    assert out["summary"]["competitor_gaps"] == 1
    gap = out["competitor_gaps"][0]
    assert gap["url_kind"] == "collection" and gap["is_gap"] is True and gap["comp_rank"] == 2

    seo_research.manage_tracked(root, action="add", keywords=["vitamin c face serum"])
    ref1 = seo_research.manage_tracked(root, action="refresh", fetcher=comp_fetcher)
    assert ref1["tracked"][0]["rank"] == 4
    assert ref1["summary"]["page1"] == 1


def test_paid_vs_organic_cannibalization_audit(tmp_path: Path):
    root = _make_brand(tmp_path, with_key=False)
    # Seed GSC state
    (root / "outputs" / "seo_desk" / "launch.json").write_text(
        json.dumps({"gsc": {"queries": [{"query": "lumen vitamin c serum", "position": 1.4, "clicks": 320, "impressions": 2400, "page": "https://lumenskin.example.com/products/vit-c"}]}}),
        encoding="utf-8",
    )
    # Seed DuckDB google_search_terms
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    con.execute("CREATE TABLE google_search_terms (search_term VARCHAR, spend DOUBLE, clicks INTEGER, conversions DOUBLE)")
    con.execute("INSERT INTO google_search_terms VALUES ('lumen vitamin c serum', 12000.0, 400, 35.0), ('mineral sunscreen oily skin', 8500.0, 210, 14.0)")
    con.close()

    res = seo_research.analyze_paid_organic_overlap(root)
    ov = res["overlap"]
    assert len(ov["cannibalization"]) == 1
    assert ov["cannibalization"][0]["keyword"] == "lumen vitamin c serum"
    assert ov["est_monthly_savings"] == pytest.approx(4200.0, abs=0.1)
    assert len(ov["missing_organic"]) == 1
    assert ov["missing_organic"][0]["keyword"] == "mineral sunscreen oily skin"


def test_tonsky_sidebar_icon_uniqueness_and_zero_em_dashes():
    ui = Path(__file__).resolve().parents[1] / "console" / "ui"
    assert "\u2014" not in (ui / "screens" / "seo_research.js").read_text(encoding="utf-8")
    assert "\u2014" not in Path(seo_research.__file__).read_text(encoding="utf-8")

    # Verify top-level hub icons are distinct silhouettes (no duplicate 2x2 grid or magnifying glass)
    icon_sources = [
        ("brand_overview", ui / "screens" / "brand_overview.js", r"const ICON = '(<svg[^']+)'"),
        ("meta_ads", ui / "screens" / "today.js", r"const ICON = '(<svg[^']+)'"),
        ("google_ads", ui / "screens" / "google_overview.js", r"const ICON = '(<svg[^']+)'"),
        ("creative", ui / "screens" / "creative_static.js", r"const ICON = '(<svg[^']+)'"),
        ("seo", ui / "hubs.js", r"const ICO_SEO = '(<svg[^']+)'"),
        ("lp", ui / "hubs.js", r"const ICO_LP = '(<svg[^']+)'"),
        ("retention", ui / "screens" / "ret_overview.js", r"const ICON = '(<svg[^']+)'"),
        ("mix", ui / "screens" / "mix.js", r"const ICON = '(<svg[^']+)'"),
        ("agency", ui / "screens" / "os_hubs.js", r"const ICO_MATRIX = '(<svg[^']+)'"),
    ]
    svgs = {}
    for name, path, pat in icon_sources:
        m = re.search(pat, path.read_text(encoding="utf-8"))
        assert m, f"Missing icon for {name}"
        svgs[name] = m.group(1)
    assert len(set(svgs.values())) == len(svgs), f"Duplicate sidebar icon silhouettes found: {svgs}"
