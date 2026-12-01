"""Unit tests for Phase 1 Central Living Brand Brain (engine, desk routes, security, hydration)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from core.console import brand_brain_routes, desk_routes
from core.engine import brand_brain


def _seed_full_brand(root: Path, *, grounded: bool = True, include_em_dash: bool = False) -> Path:
    """Create a complete 9-file canonical Brand Brain for a fictional brand."""
    brand_brain.ensure_structure(root)
    (root / "brand_brain.json").write_text(json.dumps({
        "schema_version": "0.1",
        "brand_id": "solis-craft",
        "identity": {
            "name": "Solis Craft",
            "store_domain": "soliscraft.example",
            "store_platform": "shopify",
            "currency": "INR",
            "market": "india_prepaid",
            "category": "ceramic homeware",
            "spend_tier": "2l_to_10l",
            "conversion_volume": "50_to_200",
            "aov_tier": "1k_to_3k",
        },
        "economics": {"margin_mode": "POAS_ESTIMATED", "avg_gross_margin_pct": 58.0, "target_roas": 2.4},
        "catalog": {"hero_skus": ["Solis Stoneware Mug Set"], "gateway_skus": ["Solis Pour-Over Dripper"]},
        "creative": {
            "voice": "Warm, tactile, grounded",
            "banned_claims": ["unbreakable"],
            "must_use": ["kiln-fired stoneware"],
        },
        "guardrails": {"autonomy_level": 1, "max_daily_spend": 15000, "owner_rules": ["Never discount hero sets"]},
    }), encoding="utf-8")

    dash = " \u2014 " if include_em_dash else " - "

    files = {
        "README.md": (
            "# Solis Craft Brand Brain\n\n"
            "> Last updated: 2026-11-30\n\n"
            "Always read `recent-changes.md` and `brain.md` first.\n"
        ),
        "brand-guidelines.md": (
            "# Brand Guidelines: Solis Craft\n\n"
            "> Last updated: 2026-11-30\n\n"
            "## Brand Overview\n\n"
            f"- **Brand Story**: Solis Craft{dash}hand-thrown stoneware built for daily coffee rituals.\n"
            "- **Website**: https://soliscraft.example\n"
            "- **Category**: Ceramic homeware\n\n"
            "## Brand Voice & Tone\n\n"
            "- **Personality**: Warm, tactile, unhurried\n"
            "- **Writes like**: A thoughtful studio potter\n\n"
            "### Voice Do's\n"
            "- Describe glaze texture, weight in hand, and firing temperature\n"
            "- Reference real morning routines\n\n"
            "### Voice Don'ts\n"
            "- Never claim unbreakable\n"
            "- Never use em dashes\n\n"
            "## Visual Identity\n\n"
            "### Color Palette\n"
            "| Color | Hex | Role |\n"
            "|-------|-----|------|\n"
            "| Terracotta | #C65D3B | Primary accent |\n"
            "| Clay Cream | #F6F1EA | Page background |\n\n"
            "## Unique Selling Propositions\n\n"
            "1. Small-batch kiln-fired stoneware with thick heat-retaining walls\n"
            "2. Lead-free matte mineral glazes tested for dishwasher safety\n"
            "3. Zero-breakage double-walled packaging guarantee\n\n"
            "## Brand Guardrails\n\n"
            "- **Never say**: unbreakable or lifetime chip warranty\n"
            "- **Never use em dashes** in any copy.\n\n"
            "## Key Phrases & Taglines\n\n"
            '- "Built for slow mornings"\n'
            '- "Kiln-fired stoneware"\n'
        ),
        "products-and-positioning.md": (
            "# Products & Positioning: Solis Craft\n\n"
            "> Last updated: 2026-11-30\n\n"
            "## Pricing Summary\n\n"
            "| Metric | Value |\n"
            "|--------|-------|\n"
            "| Price range | Rs 890 to Rs 4,200 |\n"
            "| Entry product | Solis Espresso Cup Pair |\n"
            "| Hero product | Solis Stoneware Mug Set |\n"
            "| Estimated AOV | Rs 2,150 |\n\n"
            "## Product Catalog\n\n"
            "### Solis Stoneware Mug Set\n"
            "- **Price**: Rs 1,890\n"
            "- **URL**: https://soliscraft.example/products/stoneware-mug-set\n"
            "- **What it is**: Set of two 320ml hand-glazed stoneware mugs.\n"
            "- **Key features**: Kiln-fired at 1220C, speckled matte glaze, dishwasher safe\n"
            "- **Who buys it**: Daily pour-over drinkers and housewarming gifters\n"
            "- **Core benefit**: Keeps coffee warm longer without burning fingers\n"
            "- **Positioning angle**: The everyday mug that upgrades your morning cup\n\n"
            "## Best Sellers\n\n"
            "1. **Solis Stoneware Mug Set**: 48% of unit volume\n"
        ),
        "customer-avatars.md": (
            "# Customer Avatars: Solis Craft\n\n"
            "> Last updated: 2026-11-30\n\n"
            '## Avatar 1: "The Morning Ritualist"\n'
            "*Home coffee brewer who values tactile objects*\n"
            "*Represents approximately 65% of the customer base | Emotional intensity: high*\n\n"
            "### Grounded In (customer evidence)\n"
            + (
                '- "Holds heat way better than my thin porcelain mugs and feels solid." (Ananya R, verified review)\n'
                '- "The matte glaze still looks brand new after three months of daily dishwasher cycles." (Rohan K, verified review)\n\n'
                if grounded
                else "> Inferred from site copy and product context. Not yet grounded in customer reviews.\n\n"
            )
            + "### Who They Are\n"
            "- **Age**: 27 to 42\n\n"
            "### Why They Buy This Product\n"
            "- **Primary pain point**: Thin mugs chip easily and lose heat fast\n"
            "- **Emotional driver**: Pride in a calm morning ritual\n\n"
            "### What Almost Stops Them\n"
            "| Objection | What overcomes it |\n"
            "|-----------|------------------|\n"
            '| "Will ceramic arrive broken?" | Double-walled transit box plus free replacement |\n\n'
            "### How to Talk to This Person\n"
            "- **Tone**: Tactile, calm, concrete\n"
            '- **Hooks that work**: "Still warm on your last sip", "Kiln-fired at 1220C"\n'
            "- **Hooks to avoid**: Loud flash-sale countdowns\n\n"
            '## Avatar 2: "The Thoughtful Gifter"\n'
            "*Buys housewarming and wedding gifts*\n"
            "*Represents approximately 35% of the customer base | Emotional intensity: medium*\n\n"
            "### Grounded In (customer evidence)\n"
            + (
                '- "Gifted the mug set at a housewarming and they immediately asked where it was from." (Meera S, verified review)\n'
                '- "Packed like a museum piece, zero bubble-wrap mess." (Vikram D, verified review)\n\n'
                if grounded
                else "> Inferred from site copy and product context. Not yet grounded in customer reviews.\n\n"
            )
            + "### Why They Buy This Product\n"
            "- **Primary pain point**: Generic gift boxes feel forgettable\n\n"
            "### What Almost Stops Them\n"
            "| Objection | What overcomes it |\n"
            "|-----------|------------------|\n"
            '| "Does it look gift-ready?" | Linen ribbon box included |\n\n'
            "### How to Talk to This Person\n"
            "- **Tone**: Warm, appreciative\n"
            '- **Hooks that work**: "A gift they reach for every morning"\n'
        ),
        "competitors.md": (
            "# Competitors: Solis Craft\n\n"
            "> Last updated: 2026-11-30\n\n"
            "## Competitive Landscape\n\n"
            "| Competitor | URL | Positioning | Price Range | What They Do Well | Gap We Can Own |\n"
            "|-----------|-----|-------------|-------------|-------------------|----------------|\n"
            "| Mass Ceramic Co | https://mass.example | Bulk factory mugs | Rs 499 to 999 | Low prices | Thin walls and generic gloss glaze |\n"
        ),
        "brain.md": (
            "# Solis Craft Brain\n\n"
            "> Last updated: 2026-11-30\n\n"
            "## About This Brand\n\n"
            "Small-batch ceramic studio focused on daily coffee ware.\n\n"
            "## Brand Diagnosis\n\n"
            "Solis Craft wins when leading with the Solis Stoneware Mug Set and unboxing proof for morning coffee drinkers rather than broad homeware catalog ads.\n\n"
            "- **Market awareness level**: Solution Aware\n"
            "- **Highest-intensity persona**: The Morning Ritualist (65%, high)\n"
            "- **Biggest opportunity**: Pair heat-retention demos with breakage-free shipping proof for the Solis Stoneware Mug Set\n\n"
            "## Key Decisions\n\n"
            "| Date | Decision | Why |\n"
            "|------|----------|-----|\n"
            "| 2026-11-30 | Lead acquisition with Solis Stoneware Mug Set | Highest repeat satisfaction |\n\n"
            "## What We Know Works\n\n"
            "- Unboxing + heat-retention demonstration videos beat static grid shots\n\n"
            "## Open Questions\n\n"
            "- Test terracotta bundle vs single mug pair AOV\n\n"
            "## Ideas to Explore\n\n"
            "- Pour-over + mug gift box for winter season\n\n"
            "## What to Avoid\n\n"
            "- Never claim unbreakable\n"
        ),
        "recent-changes.md": (
            "# Recent Changes: Solis Craft\n\n"
            "> Last updated: 2026-11-30\n\n"
            "## Change Log\n\n"
            "| Date | Type | Description |\n"
            "|------|------|-------------|\n"
            "| 2026-11-30 | Setup | Initial Brand Brain built |\n"
        ),
        "winning-ads.md": (
            "# Winning Ads: Solis Craft\n\n"
            "> Last updated: 2026-11-30\n\n"
            "## Ad 1: Morning Pour Unboxing\n\n"
            "- **Format**: Video\n"
            '- **Hook / Headline**: "Still warm on your last sip"\n'
            "- **Visual**: Close-up pour into speckled mug\n"
            "- **Why it worked**: Shows thickness and steam retention\n"
            "- **Takeaway**: Lead with tactile steam shot in first 2 seconds\n"
        ),
        ".claude/CLAUDE.md": (
            "# Solis Craft: Claude Instructions\n\n"
            "Always read `recent-changes.md` and `brain.md` first. Never use em dashes.\n"
        ),
    }

    for fname, content in files.items():
        brand_brain.write_file(root, fname, content, auto_strip_em_dash=not include_em_dash, log_change=False)
    return root


def test_em_dash_lint_and_strip(tmp_path):
    sample = "Line one \u2014 split\nClean line\nCell | \u2014 | end"
    warnings = brand_brain.lint_em_dashes(sample)
    assert len(warnings) == 2
    assert warnings[0]["line"] == 1 and warnings[0]["col"] == 10
    assert warnings[1]["line"] == 3 and warnings[1]["col"] == 8

    cleaned = brand_brain.strip_em_dashes(sample)
    assert "\u2014" not in cleaned
    assert brand_brain.lint_em_dashes(cleaned) == []
    assert "Line one - split" in cleaned
    assert "Cell | - | end" in cleaned

    root = tmp_path / "brand"
    res = brand_brain.write_file(root, "README.md", "Hello \u2014 world\n", auto_strip_em_dash=True, log_change=False)
    assert res["em_dash_count"] == 0
    assert res["stripped_em_dashes"] == 1
    assert "\u2014" not in (root / "brand_brain" / "README.md").read_text(encoding="utf-8")


def test_canonical_files_and_path_traversal_guard(tmp_path):
    root = _seed_full_brand(tmp_path / "solis")
    files = brand_brain.list_files(root)
    canon = [f for f in files if f["kind"] == "canonical"]
    assert len(canon) == 9
    assert [f["name"] for f in canon] == list(brand_brain.CANONICAL_FILES)
    assert all(f["status"] == "present" and f["em_dash_count"] == 0 for f in canon)

    for bad_name in ("../warehouse.duckdb", "../../.env", "/etc/passwd", "C:\\Windows\\win.ini", "assets/pic.png", "unknown.md"):
        with pytest.raises(ValueError):
            brand_brain.read_file(root, bad_name)
        with pytest.raises(ValueError):
            brand_brain.write_file(root, bad_name, "x")


def test_grounding_review_flags_missing_emdash_inferred_and_unlabeled(tmp_path):
    # 1. Grounded complete brand passes strongly
    root_ok = _seed_full_brand(tmp_path / "ok", grounded=True, include_em_dash=False)
    rev_ok = brand_brain.grounding_review(root_ok)
    assert rev_ok["score"] >= 95
    assert rev_ok["files_present"] == 9
    assert rev_ok["em_dash_count"] == 0
    assert rev_ok["avatars_grounded"] == 2
    assert rev_ok["avatars_unlabeled"] == 0

    # 2. Em dash flagged if written unstripped
    brand_brain.write_file(root_ok, "competitors.md", "# Competitors\n\nBad \u2014 dash\n", auto_strip_em_dash=False, log_change=False)
    rev_em = brand_brain.grounding_review(root_ok)
    assert rev_em["em_dash_count"] == 1
    assert "competitors.md" in rev_em["em_dash_files"]
    assert any(c["id"] == "zero_em_dashes" and c["status"] == "fail" for c in rev_em["checks"])

    # 3. Honestly labeled Inferred avatars do not fabricate quotes & update Open Questions
    root_inf = _seed_full_brand(tmp_path / "inferred", grounded=False)
    rev_inf = brand_brain.grounding_review(root_inf)
    assert rev_inf["avatars_grounded"] == 0
    assert rev_inf["avatars_inferred"] == 2
    assert rev_inf["avatars_unlabeled"] == 0
    assert any(c["id"] == "avatar_grounding" and c["status"] == "warn" for c in rev_inf["checks"])
    # Ensure no quotes were fabricated
    assert brand_brain.parse_avatars(root_inf)[0]["quotes"] == []
    assert "The Morning Ritualist" in "\n".join(brand_brain.parse_diagnosis(root_inf)["open_questions"])

    # 4. Unlabeled avatar (neither 2 quotes nor Inferred label) fails grounding check
    brand_brain.write_file(
        root_inf,
        "customer-avatars.md",
        '# Customer Avatars: Solis Craft\n\n## Avatar 1: "Mystery Buyer"\n*Represents approximately 100% of the customer base | Emotional intensity: high*\n\n### Grounded In\n\nNo quotes yet.\n',
        log_change=False,
    )
    rev_bad = brand_brain.grounding_review(root_inf)
    assert rev_bad["avatars_unlabeled"] == 1
    assert any(c["id"] == "avatar_grounding" and c["status"] == "fail" for c in rev_bad["checks"])

    # 5. Missing files + unfilled Diagnosis synthesized cleanly without fabricating quotes
    root_partial = tmp_path / "partial"
    brand_brain.ensure_structure(root_partial)
    brand_brain.write_file(root_partial, "brain.md", brand_brain._default_brain_md("Solis Craft"), log_change=False)
    rev_part = brand_brain.grounding_review(root_partial)
    assert rev_part["files_present"] == 1
    assert len(rev_part["missing_files"]) == 8
    assert rev_part["updated_brain"] is True
    assert brand_brain.parse_diagnosis(root_partial)["has_diagnosis"] is True


def test_compile_context_hash_changes_and_freshness_order(tmp_path):
    root = _seed_full_brand(tmp_path / "ctx")
    c1 = brand_brain.compile_context(root, task_kind="creative", max_chars=4000)
    c2 = brand_brain.compile_context(root, task_kind="creative", max_chars=4000)
    assert c1["brain_hash"] == c2["brain_hash"]
    assert len(c1["prompt_context"]) <= 4000
    assert c1["brand_name"] == "Solis Craft"
    assert c1["store_url"] == "https://soliscraft.example"
    assert c1["hero_product"] == "Solis Stoneware Mug Set"
    assert len(c1["colors"]) == 2
    assert len(c1["avatars"]) == 2
    assert len(c1["guardrails"]) >= 1

    # recent-changes.md and brain.md must appear first in prompt_context
    pos_rc = c1["prompt_context"].find("=== recent-changes.md ===")
    pos_br = c1["prompt_context"].find("=== brain.md ===")
    pos_wa = c1["prompt_context"].find("=== winning-ads.md ===")
    assert 0 <= pos_rc < pos_br < pos_wa

    # Editing any canonical file changes brain_hash deterministically
    brand_brain.log_recent_change(root, "Promo", "Winter 15% bundle live \u2014 ends Sunday")
    c3 = brand_brain.compile_context(root, task_kind="creative", max_chars=4000)
    assert c3["brain_hash"] != c1["brain_hash"]
    assert "\u2014" not in c3["prompt_context"]


def test_living_updates_prepend_recent_and_append_brain_and_ads(tmp_path):
    root = _seed_full_brand(tmp_path / "living")

    brand_brain.log_recent_change(root, "Promo", "Diwali Gift Box live \u2014 free coaster", entry_date="2026-12-01")
    brand_brain.log_recent_change(root, "Launch", "Terracotta Kettle launched", entry_date="2026-12-02")
    changes = brand_brain.parse_recent_changes(root)
    assert changes[0]["date"] == "2026-12-02"
    assert changes[0]["type"] == "Launch"
    assert changes[1]["date"] == "2026-12-01"
    assert "\u2014" not in changes[1]["description"]

    brand_brain.append_learning(root, "Key Decisions", "Freeze single-unit discounts", why="Margin floor", entry_date="2026-12-02")
    brand_brain.append_learning(root, "What We Know Works", "Pour-over steam macro shot boosts CTR", why="3.4% CTR")
    brand_brain.append_learning(root, "What to Avoid", "Plain white background static without hand scale")
    diag = brand_brain.parse_diagnosis(root)
    assert any(d["decision"] == "Freeze single-unit discounts" for d in diag["key_decisions"])
    assert any("Pour-over steam macro shot" in w for w in diag["what_works"])
    assert any("Plain white background static" in a for a in diag["what_to_avoid"])

    rec = brand_brain.record_winning_ad(root, {
        "name": "Morning Pour V2",
        "format": "Video",
        "hook": "Why your coffee gets cold in 8 minutes \u2014 fixed",
        "visual": "Studio pour",
        "roas": "4.8x",
        "spend": "Rs 45,000",
        "purchases": 38,
        "why_worked": "Demonstrated thick rim heat hold",
        "takeaway": "Keep thermal angle",
    })
    assert rec["ad_number"] == 2
    wa = brand_brain.read_file(root, "winning-ads.md")
    assert wa["em_dash_count"] == 0
    assert "## Ad 2: Morning Pour V2" in wa["content"]


def test_sync_meta_winners_from_duckdb_and_csv(tmp_path):
    # 1. DuckDB source
    r_db = _seed_full_brand(tmp_path / "db_brand")
    con = duckdb.connect(str(r_db / "warehouse.duckdb"))
    con.execute("""
        CREATE TABLE main.meta_daily_insights (
            date VARCHAR, level VARCHAR, entity_id VARCHAR, entity_name VARCHAR,
            ad_id VARCHAR, spend DOUBLE, purchases DOUBLE, purchase_value DOUBLE,
            impressions DOUBLE, link_clicks DOUBLE
        )
    """)
    con.execute("""
        CREATE TABLE main.meta_creatives (
            ad_id VARCHAR, ad_name VARCHAR, campaign_name VARCHAR,
            format VARCHAR, headline VARCHAR, primary_text VARCHAR
        )
    """)
    con.execute("""
        INSERT INTO main.meta_creatives VALUES
        ('ad_win', 'Steam Pour Reel', 'TOF Mug Set', 'video', 'Still hot on last sip', 'Hand-glazed stoneware mug.'),
        ('ad_lose', 'Generic Catalog Card', 'TOF Broad', 'static', 'Shop mugs', 'Browse all mugs.')
    """)
    con.execute("""
        INSERT INTO main.meta_daily_insights VALUES
        ('2026-11-28', 'ad', 'ad_win', 'Steam Pour Reel', 'ad_win', 10000, 20, 50000, 100000, 2500),
        ('2026-11-28', 'ad', 'ad_lose', 'Generic Catalog Card', 'ad_lose', 12000, 0, 0, 80000, 400)
    """)
    con.close()

    res_db = brand_brain.sync_meta_winners(r_db)
    assert res_db["ok"] is True
    assert res_db["source"] == "duckdb"
    assert res_db["winners"][0]["ad_name"] == "Steam Pour Reel"
    assert res_db["winners"][0]["roas"] == 5.0
    assert res_db["losers"][0]["ad_name"] == "Generic Catalog Card"
    assert "Steam Pour Reel" in brand_brain.read_file(r_db, "winning-ads.md")["content"]

    # 2. CSV fallback source
    r_csv = _seed_full_brand(tmp_path / "csv_brand")
    (r_csv / "meta").mkdir(parents=True)
    (r_csv / "meta" / "insights_ad_daily.csv").write_text(
        "date_start,ad_id,ad_name,spend,purchases,purchase_value,impressions,link_clicks\n"
        "2026-11-29,a1,Ceramic Unboxing,4000,6,18000,40000,900\n"
        "2026-11-29,a2,Plain Studio Shot,5000,0,0,30000,150\n",
        encoding="utf-8",
    )
    res_csv = brand_brain.sync_meta_winners(r_csv)
    assert res_csv["ok"] is True
    assert res_csv["source"].startswith("csv:")
    assert res_csv["winners"][0]["ad_name"] == "Ceramic Unboxing"
    assert res_csv["losers"][0]["ad_name"] == "Plain Studio Shot"


def test_import_from_website_mocked_and_blocked(tmp_path):
    root = tmp_path / "web_brand"
    brand_brain.ensure_structure(root)

    fake_png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    catalog = {
        "products": [
            {
                "title": "\u2728 Matte Travel / Tumbler \U0001f9cb",
                "handle": "matte-travel-tumbler",
                "product_type": "Drinkware",
                "body_html": "<p>Double-wall ceramic tumbler \u2014 built for commutes.</p>",
                "variants": [{"price": "1490.00"}],
                "images": [{"position": 1, "src": "https://soliscraft.example/img/tumbler.png"}],
            },
            {
                "title": "Shipping Protection",
                "handle": "shipping-protection",
                "variants": [{"price": "49.00"}],
                "images": [{"position": 1, "src": "https://soliscraft.example/img/shield.png"}],
            },
        ]
    }
    home_html = (
        "<html><head><title>Solis Craft | Ceramic Studio</title>"
        '<meta name="description" content="Small-batch stoneware \u2014 made daily">'
        '<meta name="theme-color" content="#C65D3B"></head><body>Welcome</body></html>'
    )

    def mock_fetcher(url: str):
        if url.endswith("/products.json?limit=250"):
            return 200, json.dumps(catalog).encode("utf-8"), "application/json"
        if url == "https://soliscraft.example":
            return 200, home_html.encode("utf-8"), "text/html"
        if url.endswith("/img/tumbler.png"):
            return 200, fake_png, "image/png"
        return 404, b"", "text/html"

    res = brand_brain.import_from_website(root, "https://soliscraft.example", fetcher=mock_fetcher)
    assert res["ok"] is True
    assert res["products_found"] == 1  # shipping protection filtered
    assert res["images_downloaded"] == 1
    assert "#C65D3B" in res["colors_found"]

    idx = brand_brain.sync_assets_index(root)
    assert idx["product_count"] == 1
    assert idx["image_count"] == 1
    saved_rel = idx["products"][0]["images"][0]["path"]
    assert "/" in saved_rel and "Matte Travel - Tumbler" in saved_rel

    prod_md = brand_brain.read_file(root, "products-and-positioning.md")
    assert prod_md["em_dash_count"] == 0
    assert "Matte Travel - Tumbler" in prod_md["content"]

    # Blocked website degrades cleanly
    def blocked_fetcher(url: str):
        raise RuntimeError("403 Forbidden")

    res_blk = brand_brain.import_from_website(root, "https://blocked.example", fetcher=blocked_fetcher)
    assert res_blk["ok"] is False
    assert res_blk["blocked"] is True
    assert res_blk["images_downloaded"] == 0


def test_bootstrap_from_legacy_and_external_dir(tmp_path):
    # Legacy workspace with numbered markdown + external source folder
    root = tmp_path / "legacy_ws"
    bb = root / "brand_brain"
    bb.mkdir(parents=True)
    (bb / "01_identity.md").write_text("# 01 Identity\n\n## In one paragraph\n\nVerbena Home sells botanical linen.\n", encoding="utf-8")
    (bb / "02_products.md").write_text("# 02 Products\n\n## Prices\n| Product | Price now |\n|---|---|\n| Linen Throw | Rs 2,400 |\n", encoding="utf-8")
    (bb / "03_customers.md").write_text("# 03 Customers\n\nNone from buyers yet.\n\n## Personas\n### 1. Home Stylist (Urban buyer)\n- **Who:** Apartment dwellers\n- **Wants:** Soft breathable throws\n- **Fears:** Shrinking after wash\n", encoding="utf-8")
    (bb / "09_economics.md").write_text("# 09 Economics\n\nBreak-even ROAS 2.2\n", encoding="utf-8")

    ext = tmp_path / "ext_source"
    (ext / "assets" / "Linen Throw").mkdir(parents=True)
    (ext / "assets" / "Linen Throw" / "01_throw.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 32)
    (ext / "README.md").write_text("# Verbena Home Brand Brain\n\nHello \u2014 world\n", encoding="utf-8")

    out = brand_brain.bootstrap_from_existing(root, extra_source_dir=ext)
    assert out["ok"] is True
    assert out["used_external"] is True
    assert out["assets_total"] == 1
    assert out["grounding_review"]["files_present"] == 9
    assert out["grounding_review"]["em_dash_count"] == 0
    # Legacy numbered files preserved intact
    assert (bb / "01_identity.md").is_file()
    assert (bb / "09_economics.md").is_file()


def test_console_desk_routes_and_asset_traversal_protection(tmp_path, monkeypatch):
    root = _seed_full_brand(tmp_path / "console_brand")
    asset_dir = root / "brand_brain" / "assets" / "Solis Stoneware Mug Set"
    asset_dir.mkdir(parents=True, exist_ok=True)
    png_bytes = b"\x89PNG\r\n\x1a\n" + hashlib.sha256(b"mug").digest()
    (asset_dir / "01_mug.png").write_bytes(png_bytes)
    (root / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")

    desk_routes.load()
    assert "desk/brandbrain/state" in desk_routes.GET
    assert "desk/brandbrain/asset" in desk_routes.GET
    assert getattr(desk_routes.GET["desk/brandbrain/state"], "nocache", False) is True
    assert getattr(desk_routes.GET["desk/brandbrain/file"], "nocache", False) is True
    assert getattr(desk_routes.GET["desk/brandbrain/asset"], "nocache", False) is True

    st = desk_routes.handle_get(root, "desk/brandbrain/state", {}, {"by": "owner", "nomoney": False})
    assert st["metadata"]["brand_name"] == "Solis Craft"
    assert st["grounding_review"]["em_dash_count"] == 0

    # Save file with em dash via POST route
    saved = desk_routes.handle_post(
        root,
        "desk/brandbrain/file",
        {"name": "README.md", "content": "# Solis Craft\n\nUpdated \u2014 via UI\n", "strip_em_dash": True},
        {"by": "owner"},
    )
    assert saved["ok"] is True
    assert saved["file"]["em_dash_count"] == 0
    assert "\u2014" not in desk_routes.handle_get(root, "desk/brandbrain/file", {"name": "README.md"}, {})["content"]

    # Learn route
    lr = desk_routes.handle_post(
        root,
        "desk/brandbrain/learn",
        {"kind": "recent_change", "type": "Launch", "description": "Holiday set live"},
        {"by": "owner"},
    )
    assert lr["ok"] is True

    # Review route
    rv = desk_routes.handle_post(root, "desk/brandbrain/review", {}, {"by": "owner"})
    assert rv["ok"] is True and rv["grounding_review"]["score"] >= 90

    # Valid asset serving returns (bytes, mime_type)
    raw, mime = desk_routes.handle_get(
        root,
        "desk/brandbrain/asset",
        {"path": "Solis Stoneware Mug Set/01_mug.png"},
        {},
    )
    assert raw == png_bytes
    assert mime == "image/png"

    # Path traversal attempts must raise ValueError (mapped to HTTP 400 in serve.py)
    for bad in ("../../secret.txt", "../brain.md", "/etc/passwd", "C:\\secret.txt", "Solis Stoneware Mug Set/../../secret.txt", ""):
        with pytest.raises(ValueError):
            desk_routes.handle_get(root, "desk/brandbrain/asset", {"path": bad}, {})

    # Mocked scrape route
    monkeypatch.setattr(
        brand_brain,
        "_default_fetcher",
        lambda u, timeout=12: (200, b"<html><title>Solis Craft</title></html>", "text/html"),
    )
    sc = desk_routes.handle_post(
        root,
        "desk/brandbrain/scrape",
        {"url": "https://soliscraft.example", "download_images": False},
        {"by": "owner"},
    )
    assert sc["ok"] is True
