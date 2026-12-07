"""Offline unit, JS-execution, Liquid-lint & route tests for Phase 4 Landing Pages, CRO & Speed Desk (PRD-04)."""

from __future__ import annotations

import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

from core.console import desk_routes
from core.engine import brand_brain, landing_desk


def _collect_em_dashes(obj, prefix: str = "root") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, str):
        if "\u2014" in obj:
            hits.append(f"{prefix}: {obj[:90]}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_collect_em_dashes(v, f"{prefix}[{i}]"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            hits.extend(_collect_em_dashes(v, f"{prefix}.{k}"))
    return hits


def _seed_example_brand(root: Path) -> Path:
    """Create an isolated fictional Brand Brain fixture (`example-brand`) with local assets."""
    brand_brain.ensure_structure(root)
    (root / "brand_brain.json").write_text(json.dumps({
        "schema_version": "0.1",
        "brand_id": "example-brand",
        "identity": {
            "name": "Example Craft",
            "store_domain": "example-brand.example",
            "shopify_domain": "example-brand.myshopify.com",
            "store_platform": "shopify",
            "currency": "INR",
            "market": "india_prepaid",
            "category": "home kitchenware",
        },
        "catalog": {"hero_skus": ["Example Insulated Tumbler"], "gateway_skus": ["Example Ceramic French Press"]},
        "creative": {
            "voice": "Candid, practical, grounded",
            "banned_claims": ["unbreakable", "miracle insulation"],
        },
    }), encoding="utf-8")

    files = {
        "README.md": "# Example Craft Brand Brain\n\n> Last updated: 2026-12-01\n\nRead `recent-changes.md` and `brain.md` first.\n",
        "brand-guidelines.md": (
            "# Brand Guidelines: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Brand Overview\n\n"
            "- **Brand Story**: Example Craft builds durable daily drinkware for busy commutes.\n"
            "- **Elevator Pitch**: Vacuum-sealed travel drinkware built for leakproof daily commutes.\n"
            "- **Website**: https://example-brand.example\n"
            "- **Category**: Home kitchenware\n\n"
            "## Brand Voice & Tone\n\n"
            "- **Personality**: Candid, grounded, specific\n\n"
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
            "- **Headings**: Georgia, serif\n"
            "- **Body**: Inter, sans-serif\n\n"
            "## Unique Selling Propositions\n\n"
            "1. Vacuum-sealed double wall keeps drinks cold 18 hours\n"
            "2. Leakproof silicone gasket lid built for laptop bags\n"
            "3. Matte powder coat resisting daily desk scuffs\n\n"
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
            "| Price range | Rs 1,490 to Rs 2,490 |\n"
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
            "- **Positioning angle**: Cafe-grade brew without plastic contact\n\n"
            "## Bundles & Offers\n\n"
            "- Commuter Duo Pack saves Rs 300 on two tumblers.\n"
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
            "### Why They Buy This Product\n"
            "- **Primary pain point**: Cheap travel cups sweat on laptops and leak in bags\n"
            "- **Emotional driver**: Hassle-free morning commute\n\n"
            "### What Almost Stops Them\n"
            "| Objection | What overcomes it |\n"
            "|-----------|------------------|\n"
            '| "Will the lid leak sideways?" | Pressure-tested silicone lock with 30-day return guarantee |\n'
        ),
        "competitors.md": (
            "# Competitors: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Competitive Landscape\n\n"
            "| Competitor | URL | Positioning | Price Range | What They Do Well | Gap We Can Own |\n"
            "|-----------|-----|-------------|-------------|-------------------|----------------|\n"
            "| SteelPeak Ware | https://steelpeak.example | Mass retail flasks | Rs 899 to Rs 1,299 | Wide retail stock | Loose flip lids that leak sideways in bags |\n\n"
            "## Differentiation Summary\n\n"
            "1. True sideways leakproof silicone gasket verified for laptop bags\n\n"
            "## Gaps Worth Owning\n\n"
            "- Reliable 18h cold hold without bulky wide-body lids\n"
        ),
        "brain.md": (
            "# Example Craft Brain\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## About This Brand\n\nPractical insulated drinkware studio.\n\n"
            "## Brand Diagnosis\n\n"
            "Example Craft converts best with leakproof bag-toss proof and morning commute demos.\n\n"
            "- **Market awareness level**: Problem Aware\n"
            "- **Highest-intensity persona**: The Daily Commuter (70%, high)\n"
            "- **Biggest opportunity**: Contrast leakproof gasket reliability vs generic tumblers\n\n"
            "## What We Know Works\n\n"
            "- Leading with leakproof silicone gasket specs.\n"
        ),
        "recent-changes.md": (
            "# Recent Changes: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Change Log\n\n"
            "| Date | Type | Description |\n"
            "|------|------|-------------|\n"
            "| 2026-12-01 | Launch | Introduced leakproof Commuter Duo Pack |\n"
        ),
        "winning-ads.md": "# Winning Ads: Example Craft\n\n> Last updated: 2026-12-01\n\n",
        ".claude/CLAUDE.md": "# Example Craft Rules\n\nNever use em dashes.\n",
    }
    for fname, content in files.items():
        brand_brain.write_file(root, fname, content, auto_strip_em_dash=True, log_change=False)

    # Seed tiny dummy product image asset in brand_brain/assets/
    img_dir = root / "brand_brain" / "assets" / "Example Insulated Tumbler"
    img_dir.mkdir(parents=True, exist_ok=True)
    (img_dir / "01_tumbler.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01")
    return root


# ------------------------------------------------------------------ Module 1 Tests

def test_speed_benchmark_bloat_shopify_tags_and_lighthouse_import(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    (root / ".env").write_text("SHOPIFY_ACCESS_TOKEN=shpat_test_123\nPAGESPEED_API_KEY=psi_test\n", encoding="utf-8")

    psi_mock = {
        "lighthouseResult": {
            "finalUrl": "https://example-brand.example/",
            "categories": {"performance": {"score": 0.68}},
            "audits": {
                "largest-contentful-paint": {"numericValue": 3420},
                "cumulative-layout-shift": {"numericValue": 0.08},
                "first-contentful-paint": {"numericValue": 1650},
                "server-response-time": {"numericValue": 480},
                "total-blocking-time": {"numericValue": 320},
                "render-blocking-resources": {
                    "score": 0.4,
                    "title": "Eliminate render-blocking resources",
                    "displayValue": "Potential savings of 620 ms",
                    "details": {"type": "opportunity", "overallSavingsMs": 620, "overallSavingsBytes": 92000},
                },
            },
        }
    }
    store_html = (
        "<!doctype html><html><head>"
        "<script src='https://cdn.example.com/loox-widget.js'></script>"
        "<script src='https://static.hotjar.com/c/hotjar-123.js' async></script>"
        "<!-- BEGIN app beeketing -->"
        "</head><body>"
        "<img src='https://cdn.example.com/hero.png' alt='Hero'>"
        "<img src='https://cdn.example.com/detail.jpg' alt='Detail'>"
        "<video src='https://cdn.example.com/demo.mp4' preload='auto'></video>"
        "</body></html>"
    )
    script_tags_mock = {
        "script_tags": [
            {"id": 101, "src": "https://cdn.example.com/loox-widget.js"},
            {"id": 102, "src": "https://legacy.example/old-upsell.js"},
        ]
    }

    def mock_fetcher(url, payload=None, headers=None, method="GET"):
        if "pagespeedonline" in url:
            return 200, psi_mock, "application/json"
        if "script_tags.json" in url:
            assert headers.get("X-Shopify-Access-Token") == "shpat_test_123"
            return 200, script_tags_mock, "application/json"
        if url.startswith("https://example-brand.example"):
            return 200, store_html, "text/html"
        return 404, "Not Found", "text/plain"

    res = landing_desk.run_speed_benchmark(root, strategy="mobile", fetcher=mock_fetcher)
    assert res["ok"] is True
    b = res["benchmark"]
    assert b["performance_score"] == 68.0
    assert b["lcp_ms"] == 3420.0
    assert b["inp_ms"] is None  # Never fabricated when missing from PSI
    assert b["shopify_script_tags_checked"] is True
    assert b["shopify_script_tags_count"] == 2
    assert b["bloat"]["third_party_app_count"] >= 3
    assert b["bloat"]["non_webp_count"] == 2
    assert b["bloat"]["estimated_webp_savings_bytes"] > 200_000
    assert b["bloat"]["unlazy_below_fold_count"] == 1
    assert b["bloat"]["heavy_video_count"] == 1

    # Import raw Lighthouse JSON directly
    imp = landing_desk.import_lighthouse_or_gtmetrix(root, json.dumps({
        "categories": {"performance": {"score": 0.91}},
        "audits": {
            "largest-contentful-paint": {"numericValue": 1850},
            "interaction-to-next-paint": {"numericValue": 95},
            "cumulative-layout-shift": {"numericValue": 0.02},
        },
    }), source="lighthouse")
    assert imp["benchmark"]["performance_score"] == 91.0
    assert imp["benchmark"]["inp_ms"] == 95.0
    assert imp["benchmark"]["source"] == "lighthouse_import"
    assert _collect_em_dashes([res, imp]) == []


def test_codebase_optimizer_regression_tests_apply_and_rollback(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    theme = tmp_path / "local-theme"
    (theme / "sections").mkdir(parents=True)
    (theme / "assets").mkdir(parents=True)

    # Create local dummy images & CSS referenced in section
    (theme / "assets" / "hero.png").write_bytes(b"PNGDATA" * 25000)
    (theme / "assets" / "detail.jpg").write_bytes(b"JPGDATA" * 18000)
    (theme / "assets" / "theme.js").write_text("console.log('ok');", encoding="utf-8")

    orig_liquid = (
        "<section class='pdp'>\n"
        "  {% if product.available %}\n"
        "    <form action='/cart/add' method='post'>\n"
        "      <button type='submit' name='add'>Buy</button>\n"
        "    </form>\n"
        "  {% endif %}\n"
        "  <script src='assets/theme.js'></script>\n"
        "  <script src='https://legacy.example/beeketing.js'></script>\n"
        "  <img src='assets/hero.png' alt='Hero'>\n"
        "  <img src='assets/detail.jpg' alt='Detail'>\n"
        "  <video src='https://cdn.example.com/clip.mp4' preload='auto'></video>\n"
        "</section>\n"
        "{% schema %}\n"
        "{\"name\": \"PDP Hero\", \"settings\": []}\n"
        "{% endschema %}\n"
    )
    sec_fp = theme / "sections" / "main-pdp.liquid"
    sec_fp.write_text(orig_liquid, encoding="utf-8")

    # 1. Traversal protection
    with pytest.raises(ValueError, match="traversal|Path"):
        landing_desk.scan_codebase(root, str(theme / ".." / "local-theme"))

    # 2. Scan detects dead app, blocking script, WebP/lazy images, video preload
    scan = landing_desk.scan_codebase(root, str(theme))
    assert scan["ok"] is True
    assert scan["files_scanned"] == 2  # sections/main-pdp.liquid + assets/theme.js
    assert scan["summary"]["patch_count"] >= 4
    cats = scan["summary"]["categories"]
    assert "dead_app_script" in cats
    assert "render_blocking_js" in cats
    assert "webp_and_lazy_image" in cats
    assert "video_preload" in cats

    # 3. Dry-run preview returns unified diff and passing regression tests without mutating disk
    dry = landing_desk.optimize_codebase(root, str(theme), apply=False)
    assert dry["ok"] is True
    assert dry["applied"] is False
    assert dry["regression"]["passed"] is True
    assert sec_fp.read_text(encoding="utf-8") == orig_liquid
    assert "<picture>" in dry["diffs"][0]["unified_diff"]

    # 4. Regression tests MUST block broken Liquid, invalid schema, stripped ATC form, and broken local asset!
    bad_liquid = orig_liquid.replace("{% endif %}", "")
    bad_reg_1 = landing_desk.run_codebase_regression_tests(theme, {"sections/main-pdp.liquid": bad_liquid})
    assert bad_reg_1["passed"] is False and any("unbalanced Liquid" in f for f in bad_reg_1["failures"])

    bad_atc = orig_liquid.replace("action='/cart/add'", "action='/noop'")
    bad_reg_2 = landing_desk.run_codebase_regression_tests(theme, {"sections/main-pdp.liquid": bad_atc})
    assert bad_reg_2["passed"] is False and any("cart/checkout control removed" in f for f in bad_reg_2["failures"])

    bad_asset = orig_liquid.replace("assets/hero.png", "assets/nonexistent.png")
    bad_reg_3 = landing_desk.run_codebase_regression_tests(theme, {"sections/main-pdp.liquid": bad_asset})
    assert bad_reg_3["passed"] is False and any("broken local asset" in f for f in bad_reg_3["failures"])

    blocked_apply = landing_desk.optimize_codebase(
        root, str(theme), apply=True, file_overrides={"sections/main-pdp.liquid": bad_atc}
    )
    assert blocked_apply["ok"] is False and blocked_apply["applied"] is False
    assert sec_fp.read_text(encoding="utf-8") == orig_liquid

    # 5. Valid apply creates .ecomos_bak & optimizes cleanly, then rollback restores byte-for-byte
    applied = landing_desk.optimize_codebase(root, str(theme), apply=True)
    assert applied["ok"] is True and applied["applied"] is True
    new_disk = sec_fp.read_text(encoding="utf-8")
    assert new_disk != orig_liquid
    assert "loading=\"lazy\"" in new_disk and "<picture>" in new_disk and "preload=\"metadata\"" in new_disk
    assert (theme / ".ecomos_bak" / applied["run_id"] / "sections" / "main-pdp.liquid").is_file()

    rb = landing_desk.rollback_codebase(root, applied["run_id"])
    assert rb["ok"] is True
    assert sec_fp.read_text(encoding="utf-8") == orig_liquid


# ------------------------------------------------------------------ Module 2 Tests

def test_url_cloner_5_templates_quiz_js_and_shopify_os2_export(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # 1. URL Structure Cloner (competitor copy & claims must NEVER leak!)
    comp_html = (
        "<!doctype html><html><body>"
        "<section class='hero'><h1>RivalBrand Miracle Bottle $99</h1><p>Claim 100% unbreakable magic glass</p></section>"
        "<section class='benefits'><div>Best Rival Feature</div></section>"
        "<section class='comparison'><table><tr><th>RivalBrand</th></tr></table></section>"
        "<section class='faq'><details><summary>Rival shipping?</summary></details></section>"
        "</body></html>"
    )
    cloned = landing_desk.clone_url_structure(
        root,
        "https://rivalbrand.example/products/bottle",
        template_hint="pdp",
        fetcher=lambda u: (200, comp_html, "text/html"),
    )
    assert cloned["ok"] is True
    cloned_html = landing_desk.render_page_html(root, cloned["page"]["id"]).decode("utf-8")
    assert "RivalBrand" not in cloned_html
    assert "Miracle Bottle" not in cloned_html
    assert "Example Craft" in cloned_html
    assert "Example Insulated Tumbler" in cloned_html
    assert "\u2014" not in cloned_html

    # 2. Five Reasons (strictly 5 reasons, Design A & B, zero em dashes)
    five_res = landing_desk.generate_funnel_page(root, "five_reasons", design_variant="A")
    reasons_sec = next(s for s in five_res["page"]["sections"] if s["type"] == "five_reasons_list")
    assert len(reasons_sec["reasons"]) == 5
    assert "\u2014" not in landing_desk.render_page_html(root, five_res["page"]["id"]).decode("utf-8")

    # 3. Advertorial & Offer LP
    adv_res = landing_desk.generate_funnel_page(root, "advertorial")
    adv_types = [s["type"] for s in adv_res["page"]["sections"]]
    assert {"problem_story", "tried_everything", "discovery_callout", "offer_stack", "who_for", "reviews", "faq"}.issubset(set(adv_types))
    off_res = landing_desk.generate_funnel_page(root, "offer_lp")
    assert off_res["ok"] is True

    # 4. Interactive Product Finder Quiz + LIVE Node.js Execution of generated Quiz JS!
    quiz_res = landing_desk.generate_funnel_page(root, "quiz")
    quiz_id = quiz_res["page"]["id"]
    quiz_html = landing_desk.render_page_html(root, quiz_id).decode("utf-8")
    assert "ecomos-quiz-root" in quiz_html
    assert "quiz-back" in quiz_html and "quiz-restart" in quiz_html
    assert "\u2014" not in quiz_html

    # Extract quiz script block and evaluate branching, weighted scoring, exclusions, tie-breaking, and No-Match in Node!
    scripts = re.findall(r"(?is)<script>(.*?)</script>", quiz_html)
    quiz_script = next(sc for sc in scripts if "evaluateQuiz" in sc)
    node_runner = quiz_script + """
const api = module.exports;
const rCommute = api.evaluate({ q1_goal: "commute_work", q2_pain: "leaks_spills", q3_budget: "standard_catalog", q4_priority: "best_seller_pick" });
const rHome = api.evaluate({ q1_goal: "home_ritual", q2_home_style: "rich_brew", q3_budget: "standard_catalog", q4_priority: "all_day_perf" });
const rBudgetEntry = api.evaluate({ q1_goal: "home_ritual", q2_home_style: "rich_brew", q3_budget: "entry_only", q4_priority: "all_day_perf" });
const rNoMatch = api.evaluate({ q1_goal: "commute_work", q2_pain: "leaks_spills", q3_budget: "ultra_budget_strict" });
const rTie = api.evaluate({ q1_goal: "gifting", q3_budget: "standard_catalog", q4_priority: "all_day_perf" });
process.stdout.write(JSON.stringify({ rCommute, rHome, rBudgetEntry, rNoMatch, rTie }));
"""
    proc = subprocess.run(["node", "-e", node_runner], capture_output=True, text=True, check=True)
    q_eval = json.loads(proc.stdout)

    assert q_eval["rCommute"]["matched"] is True
    assert q_eval["rCommute"]["winner"]["name"] == "Example Insulated Tumbler"
    assert q_eval["rCommute"]["path"] == ["q1_goal", "q2_pain", "q3_budget", "q4_priority"]

    assert q_eval["rHome"]["matched"] is True
    assert q_eval["rHome"]["winner"]["name"] == "Example Ceramic French Press"
    assert q_eval["rHome"]["path"] == ["q1_goal", "q2_home_style", "q3_budget", "q4_priority"]

    # Entry budget exclusion filters out Rs 2,490 French Press -> selects Rs 1,490 Tumbler!
    assert q_eval["rBudgetEntry"]["matched"] is True
    assert q_eval["rBudgetEntry"]["winner"]["name"] == "Example Insulated Tumbler"

    # Strict bargain cap excludes all SKUs -> honest No-Match fallback linking to Hero Best Seller!
    assert q_eval["rNoMatch"]["matched"] is False
    assert q_eval["rNoMatch"]["winner"] is None
    assert q_eval["rNoMatch"]["fallbackBestSeller"]["name"] == "Example Insulated Tumbler"

    # Tie-breaker resolves deterministically toward Hero SKU
    assert q_eval["rTie"]["matched"] is True
    assert q_eval["rTie"]["winner"]["is_hero"] is True

    # 5. Section edit, toggle, reorder & zero em dash stripping
    upd = landing_desk.update_page_section(
        root,
        five_res["page"]["id"],
        "edit",
        {"section_id": "hero", "heading": "5 Reasons Commuters Love Example Craft \u2014 Updated"},
    )
    assert "\u2014" not in upd["page"]["sections"][0]["heading"]
    reord = landing_desk.update_page_section(root, five_res["page"]["id"], "reorder", {"section_id": "faq", "direction": "up"})
    assert reord["ok"] is True

    # 6. Shopify OS 2.0 .zip Export validation (schema JSON, zero if-parens, zero includes, zero em dashes)
    zbytes, zmime, zname = landing_desk.export_page_package(root, five_res["page"]["id"], fmt="shopify")
    assert zmime == "application/zip" and zname.endswith(".zip")
    with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
        names = zf.namelist()
        liq_name = next(n for n in names if n.startswith("sections/") and n.endswith(".liquid"))
        css_name = next(n for n in names if n.startswith("assets/") and n.endswith(".css"))
        tpl_name = next(n for n in names if n.startswith("templates/") and n.endswith(".json"))
        assert "README-INSTALL.md" in names
        assert any(n.startswith("assets/") and n.endswith(".png") for n in names)

        liq_txt = zf.read(liq_name).decode("utf-8")
        css_txt = zf.read(css_name).decode("utf-8")
        tpl_txt = zf.read(tpl_name).decode("utf-8")
        readme_txt = zf.read("README-INSTALL.md").decode("utf-8")

        for blob in (liq_txt, css_txt, tpl_txt, readme_txt):
            assert "\u2014" not in blob

        # Validate {% schema %} JSON & template JSON
        sch_m = re.search(r"(?is)\{%-?\s*schema\s*-?%\}(.*?)\{%-?\s*endschema\s*-?%\}", liq_txt)
        assert sch_m is not None
        sch_obj = json.loads(sch_m.group(1))
        assert "settings" in sch_obj and "blocks" in sch_obj
        tpl_obj = json.loads(tpl_txt)
        assert "sections" in tpl_obj and "order" in tpl_obj

        # Strict Shopify Liquid lint checks (zero parens inside if, zero include, balanced tags)
        assert landing_desk._validate_liquid_and_schema(liq_txt, liq_name) == []

    # 7. Standalone HTML export
    hbytes, hmime, hname = landing_desk.export_page_package(root, five_res["page"]["id"], fmt="html")
    assert hmime == "text/html" and hname.endswith(".html")
    assert b"data:image/png;base64," in hbytes
    assert "\u2014" not in hbytes.decode("utf-8")


# ------------------------------------------------------------------ Module 3 Tests

def test_cro_audit_heatmaps_ice_moves_and_winning_ab_syncs_to_brand_brain(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    (root / ".env").write_text("CLARITY_API_TOKEN=clarity_tok_xyz\n", encoding="utf-8")

    # 1. Generate a PDP & audit it -> uninspected interactive checkout MUST be marked 'unassessed'
    pdp = landing_desk.generate_funnel_page(root, "pdp")["page"]
    aud = landing_desk.run_cro_audit(root, page_id=pdp["id"])
    assert aud["ok"] is True
    assert aud["audit"]["covered_criteria"] == 9
    assert aud["audit"]["unassessed_count"] == 1
    cart_crit = next(c for c in aud["audit"]["criteria"] if c["id"] == "cart_checkout_friction")
    assert cart_crit["status"] == "unassessed"

    # Also test sparse external page audit -> catches missing proof/FAQ/risk reversal cleanly
    sparse_html = "<!doctype html><html><head><title>Thin</title></head><body><h1>Bottle</h1><p>Buy now.</p></body></html>"
    aud2 = landing_desk.run_cro_audit(root, url="https://example-brand.example/thin", fetcher=lambda u: (200, sparse_html, "text/html"))
    assert aud2["audit"]["needs_work_count"] >= 5
    assert next(c for c in aud2["audit"]["criteria"] if c["id"] == "cart_checkout_friction")["status"] == "unassessed"

    # 2. Import Clarity CSV telemetry -> triggers ICE element-move recommendations
    hm_csv = (
        "section,scroll_depth_pct,click_share_pct,rage_clicks,dead_clicks,mobile_dropoff_pct,desktop_dropoff_pct\n"
        "Hero Above Fold,96,40,4,7,32,12\n"
        "Verified Reviews,38,10,0,1,62,40\n"
        "Guarantee & FAQ,28,8,1,2,72,50\n"
    )
    hm_res = landing_desk.import_heatmap_data(root, hm_csv, provider="clarity")
    assert hm_res["ok"] is True
    assert hm_res["heatmap"]["total_rage_clicks"] == 5
    assert hm_res["heatmap"]["mobile_dropoff_pct"] > hm_res["heatmap"]["desktop_dropoff_pct"]
    recs = hm_res["recommendations"]
    assert len(recs) >= 3
    assert recs[0]["ice_score"] >= recs[-1]["ice_score"]
    assert any("Guarantee" in r["title"] or "ATC" in r["title"] for r in recs)

    # Also verify Clarity API connector path when no raw payload is provided
    clarity_api_mock = [
        {"metricName": "ScrollDepth", "information": [{"averageScrollDepth": 54.2}]},
        {"metricName": "RageClickCount", "information": [{"sessionsCount": 3}]},
        {"metricName": "DeadClickCount", "information": [{"sessionsCount": 6}]},
    ]
    api_hm = landing_desk.import_heatmap_data(
        root,
        raw_payload=None,
        provider="clarity",
        fetcher=lambda url, **kw: (200, clarity_api_mock, "application/json"),
    )
    assert api_hm["heatmap"]["source_mode"] == "clarity_api"
    assert api_hm["heatmap"]["total_rage_clicks"] == 3

    # 3. A/B Experiment Tracker -> marking status="won" auto-syncs to Brand Brain brain.md & recent-changes.md!
    draft_exp = landing_desk.upsert_experiment(root, {
        "title": "Move Guarantee Directly Under ATC",
        "hypothesis": "Showing 30-day guarantee & prepaid fast dispatch under ATC lifts checkout start rate",
        "control_desc": "Guarantee only in footer FAQ",
        "variant_desc": "Guarantee badge directly below ATC button",
        "primary_metric": "ATC to Checkout Rate",
        "target_section": "hero",
        "status": "running",
    })
    assert draft_exp["experiment"]["synced_to_brain"] is False

    won_exp = landing_desk.upsert_experiment(root, {
        "id": draft_exp["experiment"]["id"],
        "status": "won",
        "lift_pct": 16.4,
        "notes": "Verified +16.4% lift across 2,400 mobile sessions.",
    })
    assert won_exp["experiment"]["synced_to_brain"] is True

    brain_md = (root / "brand_brain" / "brain.md").read_text(encoding="utf-8")
    rc_md = (root / "brand_brain" / "recent-changes.md").read_text(encoding="utf-8")
    assert "CRO A/B Win" in brain_md and "+16.4%" in brain_md
    assert "CRO Win" in rc_md
    assert _collect_em_dashes([aud, hm_res, won_exp, brain_md, rc_md]) == []


# ------------------------------------------------------------------ Routes & Contract Tests

def test_landing_desk_routes_roundtrip_and_nocache_contracts(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    desk_routes.load()

    expected_gets = (
        "desk/lp/speed/state",
        "desk/lp/builder/state",
        "desk/lp/preview",
        "desk/lp/export",
        "desk/lp/cro/state",
    )
    for gp in expected_gets:
        assert gp in desk_routes.GET
        assert getattr(desk_routes.GET[gp], "nocache", False) is True

    expected_posts = (
        "desk/lp/speed/benchmark",
        "desk/lp/speed/import",
        "desk/lp/speed/scan_codebase",
        "desk/lp/speed/optimize_codebase",
        "desk/lp/speed/rollback",
        "desk/lp/builder/clone",
        "desk/lp/builder/generate",
        "desk/lp/builder/section",
        "desk/lp/cro/audit",
        "desk/lp/cro/heatmap_import",
        "desk/lp/cro/experiments",
    )
    for pp in expected_posts:
        assert pp in desk_routes.POST
        assert desk_routes.post_role(pp) == "editor"

    # Builder route roundtrips + preview 2-tuple + export 3-tuple
    gen = desk_routes.handle_post(root, "desk/lp/builder/generate", {"template_type": "five_reasons"}, {"by": "owner"})
    pid = gen["page"]["id"]

    prev = desk_routes.handle_get(root, "desk/lp/preview", {"id": pid}, {"by": "owner"})
    assert isinstance(prev, tuple) and len(prev) == 2 and prev[1] == "text/html" and b"Example Craft" in prev[0]

    exp_zip = desk_routes.handle_get(root, "desk/lp/export", {"id": pid, "format": "shopify"}, {"by": "owner"})
    assert isinstance(exp_zip, tuple) and len(exp_zip) == 3 and exp_zip[1] == "application/zip" and exp_zip[2].endswith(".zip")

    # Speed import & codebase optimizer routes
    imp = desk_routes.handle_post(
        root,
        "desk/lp/speed/import",
        {"payload": {"categories": {"performance": {"score": 0.88}}, "audits": {}}},
        {"by": "owner"},
    )
    assert imp["benchmark"]["performance_score"] == 88.0

    theme = tmp_path / "route-theme"
    theme.mkdir()
    (theme / "page.html").write_text("<img src='https://cdn.example.com/a.jpg' alt='A'><img src='https://cdn.example.com/b.jpg' alt='B'>", encoding="utf-8")
    sc = desk_routes.handle_post(root, "desk/lp/speed/scan_codebase", {"target_dir": str(theme)}, {"by": "owner"})
    assert sc["summary"]["patch_count"] >= 2
    opt = desk_routes.handle_post(root, "desk/lp/speed/optimize_codebase", {"target_dir": str(theme), "apply": True}, {"by": "owner"})
    assert opt["applied"] is True
    rb = desk_routes.handle_post(root, "desk/lp/speed/rollback", {"run_id": opt["run_id"]}, {"by": "owner"})
    assert rb["ok"] is True

    # CRO audit & experiment routes
    aud = desk_routes.handle_post(root, "desk/lp/cro/audit", {"page_id": pid}, {"by": "owner"})
    assert aud["audit"]["unassessed_count"] == 1
    hm = desk_routes.handle_post(
        root,
        "desk/lp/cro/heatmap_import",
        {"provider": "hotjar", "raw_payload": "section,scroll_depth_pct,click_share_pct,rage_clicks,dead_clicks\nHero,95,45,0,1\n"},
        {"by": "owner"},
    )
    assert hm["heatmap"]["provider"] == "hotjar"
    ex = desk_routes.handle_post(
        root,
        "desk/lp/cro/experiments",
        {"hypothesis": "Test sticky mobile CTA", "status": "won", "lift_pct": 9.2},
        {"by": "owner"},
    )
    assert ex["experiment"]["synced_to_brain"] is True
    assert desk_routes.handle_get(root, "desk/lp/speed/state", {}, {"by": "owner"})["latest_benchmark"]["performance_score"] == 88.0
    assert len(desk_routes.handle_get(root, "desk/lp/builder/state", {}, {"by": "owner"})["pages"]) == 1
    assert len(desk_routes.handle_get(root, "desk/lp/cro/state", {}, {"by": "owner"})["experiments"]) == 1


# ------------------------------------------------------------------ AI writes, Brand Brain checks (core/engine/ai_writer.py)

def _fake_writer(draft: dict, calls: list[str], repair: dict | None = None):
    """A stand-in copywriting model: returns the draft as JSON (or `repair` when asked to fix flagged lines).

    Designer prompts (they carry a BRAND STYLE block) get the same section JSON, which has no "html", so the designer
    step fails and the page falls back to the section writer these tests cover. Only writer prompts are recorded."""
    def writer(system: str, prompt: str) -> str:
        if "\n\nBRAND STYLE\n" in prompt:
            return json.dumps(draft)
        calls.append(prompt)
        if "THE BRAND BRAIN CHECK FLAGGED THESE LINES" in prompt:
            return json.dumps(repair if repair is not None else draft)
        return json.dumps(draft)
    return writer


def _fake_checker(issues: list[dict] | None = None, calls: list[str] | None = None):
    def checker(system: str, prompt: str) -> str:
        if calls is not None:
            calls.append(prompt)
        return json.dumps({"issues": issues or []})
    return checker


def test_ai_writer_picks_section_order_copy_and_layout(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    draft = {
        "title": "The commuter tumbler that stays dry",
        "layout_note": "Questions first because buyers fear leaks.",
        "sections": [
            {"type": "faq", "heading": "Leak questions, answered", "items": [
                {"q": "Will the lid leak sideways?", "a": "The silicone gasket lid is built for laptop bags."},
                {"q": "How long does it stay cold?", "a": "The double wall keeps drinks cold for 18 hours."},
            ]},
            {"type": "hero", "heading": "Dry bags, cold water, all day",
             "subheading": "A 500ml double-wall tumbler for long commutes \u2014 no sweat on your laptop.",
             "badge": "Made for commuters", "bullets": ["Cold for 18 hours", "Twist gasket lid"],
             "cta_label": "Get the tumbler", "risk_reversal": "Prepaid orders only", "align": "left"},
            {"type": "benefits_grid", "heading": "Why it works", "columns": 2, "background": "tint", "items": [
                {"title": "Cold", "body": "Double wall keeps drinks cold 18 hours."},
                {"title": "Dry", "body": "Silicone gasket lid for laptop bags."},
            ]},
            {"type": "reviews", "heading": "From the commute", "quote_indexes": [1]},
            {"type": "offer_stack", "heading": "Pick yours", "cta_label": "Add to cart", "options": [
                {"product_id": "example-ceramic-french-press", "name": "The press", "sub": "For slow mornings"},
            ]},
            {"type": "made_up_type", "heading": "Ignored"},
        ],
    }
    calls: list[str] = []
    check_calls: list[str] = []
    res = landing_desk.generate_funnel_page(
        root, "pdp", ai_caller=_fake_writer(draft, calls), ai_checker=_fake_checker(calls=check_calls))
    page = res["page"]

    # The AI's structure and words are used, in the AI's order
    assert [s["type"] for s in page["sections"]] == ["faq", "hero", "benefits_grid", "reviews", "offer_stack"]
    hero = next(s for s in page["sections"] if s["type"] == "hero")
    assert hero["heading"] == "Dry bags, cold water, all day"
    assert page["title"] == "The commuter tumbler that stays dry"
    assert page["copy_source"] == "ai" and page["copy_model"] == "injected"
    assert "brand_check" in page["copy_check"]["checked_by"] and check_calls
    assert page["layout_note"].startswith("Questions first")
    assert len(calls) == 1  # nothing flagged, so no repair round

    # Prices and quotes come from the facts, not the model
    offer = next(s for s in page["sections"] if s["type"] == "offer_stack")
    assert offer["options"][0]["price"] == "Rs 2,490"
    html_doc = landing_desk.render_page_html(root, page["id"]).decode("utf-8")
    assert "Ice from 8 AM is still clinking at 5 PM." in html_doc
    assert "Survived an hour subway bag toss" not in html_doc
    # Layout choices reach the renderer
    assert "lp-hero-grid lp-flip" in html_doc
    assert "lp-bento-grid lp-cols-2" in html_doc
    assert 'class="lp-sec lp-tint" id="sec-benefits_grid"' in html_doc
    assert "\u2014" not in html_doc and _collect_em_dashes(page) == []

    # The Brand Brain went in as facts, not as copy lines to reuse
    prompt = calls[0]
    assert "Rs 1,490" in prompt and "Commuter Duo Pack saves Rs 300" in prompt
    assert "Cold on your last sip" not in prompt and "Built for real commutes" not in prompt
    assert "Vacuum-sealed travel drinkware built for leakproof daily commutes" not in prompt


def test_ai_writer_invented_claims_dropped_after_failed_repair(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    draft = {
        "title": "Commute ready",
        "sections": [
            {"type": "hero", "heading": "Join 93,417 happy commuters",
             "subheading": "The lightest tumbler in the country, built for commutes.",
             "cta_label": "Shop the tumbler"},
            {"type": "faq", "heading": "Good to know", "items": [
                {"q": "How fast does it ship?", "a": "Every order ships within 93 minutes."},
                {"q": "Does it fit cup holders?", "a": "Yes, it has a cupholder base."},
            ]},
        ],
    }
    flagged = [{"field": "sections.0.subheading", "kind": "claim", "quote": "lightest tumbler in the country",
                "why": "The facts never compare weight."}]
    calls: list[str] = []
    res = landing_desk.generate_funnel_page(
        root, "pdp", ai_caller=_fake_writer(draft, calls), ai_checker=_fake_checker(flagged))
    page = res["page"]

    assert len(calls) == 2  # first draft, then one repair round that changed nothing
    hero = next(s for s in page["sections"] if s["type"] == "hero")
    assert hero["heading"] == "Example Insulated Tumbler"  # a still-wrong H1 falls back to the product name
    assert hero["subheading"] == ""
    faq = next(s for s in page["sections"] if s["type"] == "faq")
    assert [it["q"] for it in faq["items"]] == ["Does it fit cup holders?"]

    html_doc = landing_desk.render_page_html(root, page["id"]).decode("utf-8")
    for bad in ("93,417", "93 minutes", "lightest"):
        assert bad not in html_doc
    assert page["copy_check"]["lines_dropped"] == 3
    notes = " ".join(page["copy_notes"])
    assert "Hero section" in notes and "Questions and answers section" in notes
    assert "sections." not in notes


def test_ai_writer_off_falls_back_to_labelled_template(tmp_path, monkeypatch):
    monkeypatch.setenv("ECOMOS_AI_OFF", "1")
    root = _seed_example_brand(tmp_path / "example-brand")

    page = landing_desk.generate_funnel_page(root, "pdp")["page"]
    assert page["copy_source"] == "template"
    assert page["copy_notes"] == [landing_desk.AI_TEMPLATE_NOTE]
    assert page["copy_check"] is None and page["copy_error"]
    assert [s["type"] for s in page["sections"]][0] == "hero"

    off = landing_desk.generate_funnel_page(root, "pdp", use_ai=False)["page"]
    assert off["copy_source"] == "template" and off["copy_notes"] == [landing_desk.AI_OFF_NOTE]

    # A rewrite with no model keeps the words and says so, never pastes the owner's note into the page
    before = next(s for s in page["sections"] if s["id"] == "hero")["subheading"]
    upd = landing_desk.update_page_section(root, page["id"], "revise",
                                           {"section_id": "hero", "instruction": "shorter hook"})
    assert upd["rewritten"] is False and upd["notes"] == [landing_desk.AI_SECTION_FAIL_NOTE]
    after = next(s for s in upd["page"]["sections"] if s["id"] == "hero")["subheading"]
    assert after == before and "shorter hook" not in after
    whole = landing_desk.update_page_section(root, page["id"], "regenerate", {})
    assert whole["rewritten"] is False and whole["page"]["copy_source"] == "template"


def test_ai_section_rewrite_maps_legacy_ai_caller(tmp_path, monkeypatch):
    monkeypatch.setenv("ECOMOS_AI_OFF", "1")
    root = _seed_example_brand(tmp_path / "example-brand")
    page = landing_desk.generate_funnel_page(root, "pdp")["page"]
    assert page["copy_source"] == "template"

    prompts: list[str] = []

    def legacy_caller(prompt):  # the old one-argument shape still works
        prompts.append(prompt)
        return {"section": {"type": "faq", "heading": "Before you buy", "items": [
            {"q": "Will it leak in my bag?", "a": "The lid has a leakproof twist gasket."},
            {"q": "Can I pay on delivery?", "a": "No, orders are prepaid only."},
        ]}}

    upd = landing_desk.update_page_section(root, page["id"], "rewrite", {"section_id": "faq"},
                                           ai_caller=legacy_caller, ai_checker=_fake_checker())
    assert upd["rewritten"] is True
    faq = next(s for s in upd["page"]["sections"] if s["id"] == "faq")
    assert faq["heading"] == "Before you buy" and faq["copy_source"] == "ai"
    assert [it["q"] for it in faq["items"]][0] == "Will it leak in my bag?"
    assert upd["page"]["copy_source"] == "mixed"
    assert prompts and "Section type: faq" in prompts[0]


def test_ai_clone_gets_structure_only_and_page_kind_rules_hold(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    comp_html = (
        "<!doctype html><html><body>"
        "<section class='hero'><h1>RivalBrand Miracle Bottle $99</h1></section>"
        "<section class='reviews'><p>Rival review text</p></section>"
        "<section class='faq'><details><summary>Rival shipping?</summary></details></section>"
        "</body></html>"
    )
    calls: list[str] = []
    draft = {"sections": [{"type": "hero", "heading": "Cold water, dry bag"},
                          {"type": "faq", "heading": "Questions", "items": [{"q": "Leaks?", "a": "The lid is leakproof."}]}]}
    cloned = landing_desk.clone_url_structure(
        root, "https://rivalbrand.example/products/bottle", fetcher=lambda u: (200, comp_html, "text/html"),
        ai_caller=_fake_writer(draft, calls), ai_checker=_fake_checker())
    assert cloned["page"]["copy_source"] == "ai"
    assert "RivalBrand" not in calls[0] and "Miracle" not in calls[0] and "Rival review" not in calls[0]
    assert "used this section order: hero" in calls[0]
    html_doc = landing_desk.render_page_html(root, cloned["page"]["id"]).decode("utf-8")
    assert "RivalBrand" not in html_doc and "Cold water, dry bag" in html_doc

    # Five reasons page: an AI list without exactly 5 reasons is swapped for the fact-only list, and said so
    short = {"sections": [{"type": "hero", "heading": "Three reasons"},
                          {"type": "five_reasons_list", "heading": "Why", "reasons": [
                              {"heading": "Cold", "body": "Cold for 18 hours."}]}]}
    five = landing_desk.generate_funnel_page(root, "five_reasons", ai_caller=_fake_writer(short, []),
                                             ai_checker=_fake_checker())["page"]
    reasons = next(s for s in five["sections"] if s["type"] == "five_reasons_list")
    assert len(reasons["reasons"]) == 5 and reasons["copy_source"] == "template"
    assert any("five usable reasons" in n for n in five["copy_notes"])

    # Quiz page: the AI words the steps, the scoring stays fixed
    quiz_draft = {"sections": [
        {"type": "hero", "heading": "Find your match"},
        {"type": "quiz_engine", "heading": "Two minutes, one answer", "quiz": {
            "q1_goal": {"title": "What do you need it for?", "options": {"commute_work": "Getting to work"}}}},
    ]}
    qcalls: list[str] = []
    quiz = landing_desk.generate_funnel_page(root, "quiz", ai_caller=_fake_writer(quiz_draft, qcalls),
                                             ai_checker=_fake_checker())["page"]
    q1 = quiz["quiz_config"]["steps"][0]
    assert q1["title"] == "What do you need it for?"
    assert q1["options"][0]["label"] == "Getting to work" and q1["options"][0]["weights"]
    assert 'option "commute_work"' in qcalls[0]
    quiz_html = landing_desk.render_page_html(root, quiz["id"]).decode("utf-8")
    assert "ecomos-quiz-root" in quiz_html and "Getting to work" in quiz_html


# ------------------------------------------------------------------ AI designs the whole page (core/engine/ai_design.py)

def _fake_designer(design: dict, calls: list[str], repair: dict | None = None):
    """A stand-in design model: returns the design JSON (or `repair` when asked to fix flagged points)."""
    def designer(system: str, prompt: str) -> str:
        calls.append(prompt)
        if "THE BRAND BRAIN CHECK FLAGGED THESE POINTS" in prompt:
            return json.dumps(repair if repair is not None else design)
        return json.dumps(design)
    return designer


def _product_image(root: Path) -> str:
    return landing_desk._brand_truth(root)["catalog"][0]["images"][0]["preview_url"]


def _mosaic_design(img: str) -> dict:
    return {
        "title": "Cold at five, dry all day",
        "html": (
            '<section data-section="mosaic" class="mosaic">'
            f'<div class="tile-a"><img src="{img}" alt="Example Insulated Tumbler on a desk"></div>'
            '<div class="tile-b"><h1>Cold at five, dry all day</h1>'
            "<p>A 500ml double-wall tumbler for long commutes.</p>"
            '<a class="buy" href="https://example-brand.example/products/insulated-tumbler">Buy for Rs 1,490</a></div>'
            '<div class="tile-c"><p>Keeps drinks cold for 18 hours.</p></div>'
            "</section>"
            '<section data-section="extras"><script>alert(1)</script>'
            '<iframe src="https://evil.example/frame"></iframe>'
            '<img src="https://evil.example/pixel.png" alt="pixel">'
            '<p><a href="https://evil.example/buy">See more</a></p></section>'
        ),
        "css": ("/* a layout the old renderer never made */ .mosaic{display:grid;grid-template-areas:'a b' 'c b';"
                "gap:24px;font-family:Georgia,serif;color:#2541B2}.buy{background:#2541B2;color:#fff}"
                "@media (min-width:800px){.mosaic{grid-template-columns:2fr 1fr}}"),
        "fonts": ["https://fonts.googleapis.com/css2?family=Inter", "https://evil.example/font.css"],
        "design_notes": "One mosaic block: photo left, promise right.",
    }


def test_ai_design_markup_used_as_given_and_made_safe(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    img = _product_image(root)
    calls: list[str] = []
    page = landing_desk.generate_funnel_page(root, "pdp", ai_caller=_fake_designer(_mosaic_design(img), calls),
                                             ai_checker=_fake_checker())["page"]

    assert page["copy_source"] == "ai_design" and page["copy_model"] == "injected"
    d = page["design"]
    assert d["sections"] == ["mosaic", "extras"]
    assert [s["type"] for s in page["sections"]] == ["designed", "designed"]
    assert d["design_warnings"] == []
    assert {"rules", "brand_check", "design_check"} <= set(d["checked_by"])
    assert len(calls) == 1  # nothing to repair

    doc = landing_desk.render_page_html(root, page["id"]).decode("utf-8")
    assert "grid-template-areas" in doc and 'data-section="mosaic"' in doc
    assert "<h1>Cold at five, dry all day</h1>" in doc and img in doc
    assert "lp-hero" not in doc  # not the old fixed renderer
    for bad in ("alert(1)", "<script", "<iframe", "evil.example"):
        assert bad not in doc
    assert d["removed"] and "See more" in doc
    assert "fonts.googleapis.com/css2?family=Inter" in doc
    assert "\u2014" not in doc

    prompt = calls[0]
    assert "BRAND STYLE" in prompt and "Rs 1,490" in prompt and img in prompt
    assert "https://example-brand.example/products/insulated-tumbler" in prompt

    # HTML export: the same design with the brand images built in
    hbytes, hmime, _ = landing_desk.export_page_package(root, page["id"], fmt="html")
    html_out = hbytes.decode("utf-8")
    assert hmime == "text/html" and "grid-template-areas" in html_out and "data:image/png;base64," in html_out

    # Shopify: one custom section holding the AI markup and CSS, images shipped as theme assets
    zbytes, _, _ = landing_desk.export_page_package(root, page["id"], fmt="shopify")
    with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
        names = zf.namelist()
        liq_name = next(n for n in names if n.startswith("sections/") and n.endswith(".liquid"))
        liq = zf.read(liq_name).decode("utf-8")
        assert 'data-section="mosaic"' in liq and "grid-template-areas" in liq
        assert "Cold at five, dry all day" in liq and "| asset_url" in liq
        assert "/api/desk/brandbrain/asset" not in liq
        assert any(n.startswith("assets/") and n.endswith(".png") for n in names)
        assert landing_desk._validate_liquid_and_schema(liq, liq_name) == []
        assert "\u2014" not in liq


def test_ai_design_invented_number_taken_out_and_brand_basics_warned(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    design = {
        "title": "Commute ready",
        "html": ('<section data-section="top"><h1>Loved by 93,417 commuters</h1><h1>Two main headings</h1>'
                 "<p>Keeps drinks cold for 18 hours.</p></section>"),
        "css": ".top{color:#000000;font-family:Arial}",
        "fonts": [],
        "design_notes": "Plain.",
    }
    calls: list[str] = []
    page = landing_desk.generate_funnel_page(root, "pdp", ai_caller=_fake_designer(design, calls),
                                             ai_checker=_fake_checker())["page"]
    assert len(calls) == 2  # one repair round that changed nothing
    assert "THE BRAND BRAIN CHECK FLAGGED THESE POINTS" in calls[1]
    d = page["design"]
    doc = landing_desk.render_page_html(root, page["id"]).decode("utf-8")
    assert "93,417" not in doc and "Keeps drinks cold for 18 hours." in doc
    assert any("taken out" in n for n in page["copy_notes"])
    warnings = " ".join(d["design_warnings"])
    assert "brand colours" in warnings and "brand fonts" in warnings and "@media" in warnings and "h1" in warnings


def test_ai_design_clone_gets_no_competitor_words(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    comp_html = (
        "<!doctype html><html><head><style>.hero{background:#FF0055;font-family:Futura}</style></head><body>"
        "<section class='hero'><h1>RivalBrand Miracle Bottle $99</h1><p>Claim 100% unbreakable magic glass</p></section>"
        "<section class='reviews'><p>Rival review text</p></section></body></html>"
    )
    calls: list[str] = []
    cloned = landing_desk.clone_url_structure(
        root, "https://rivalbrand.example/products/bottle", fetcher=lambda u: (200, comp_html, "text/html"),
        ai_caller=_fake_designer(_mosaic_design(_product_image(root)), calls), ai_checker=_fake_checker())
    assert cloned["page"]["copy_source"] == "ai_design"
    prompt = calls[0]
    assert "REFERENCE PAGE" in prompt and "#FF0055" in prompt  # its style is there
    for bad in ("RivalBrand", "rivalbrand", "Miracle", "$99", "unbreakable magic", "Rival review"):
        assert bad not in prompt


def test_ai_design_fallback_chain(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    # the designer returns no html: the section writer fills the standard layout, and the page says so
    section_draft = {"sections": [{"type": "hero", "heading": "Cold water, dry bag"},
                                  {"type": "faq", "heading": "Questions",
                                   "items": [{"q": "Leaks?", "a": "The lid is leakproof."}]}]}
    p1 = landing_desk.generate_funnel_page(root, "pdp", ai_caller=_fake_writer(section_draft, []),
                                           ai_checker=_fake_checker())["page"]
    assert p1["copy_source"] == "ai" and "design" not in p1
    assert p1["copy_notes"][0] == landing_desk.AI_DESIGN_FALLBACK_NOTE

    # nothing usable from any model: the fact-only template, labelled
    def broken(system, prompt):
        raise RuntimeError("model down")

    p2 = landing_desk.generate_funnel_page(root, "pdp", ai_caller=broken)["page"]
    assert p2["copy_source"] == "template" and p2["copy_notes"] == [landing_desk.AI_TEMPLATE_NOTE]


def test_ai_design_change_request_and_quiz_mount(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    img = _product_image(root)
    first = _mosaic_design(img)
    page = landing_desk.generate_funnel_page(root, "pdp", ai_caller=_fake_designer(first, []),
                                             ai_checker=_fake_checker())["page"]

    changed = dict(first, html=first["html"].replace("Cold at five, dry all day</h1>", "Dry bag, cold water</h1>"))
    calls: list[str] = []
    upd = landing_desk.update_page_section(root, page["id"], "revise",
                                           {"section_id": "mosaic", "instruction": "Make the heading shorter"},
                                           ai_caller=_fake_designer(changed, calls), ai_checker=_fake_checker())
    assert upd["rewritten"] is True and upd["page"]["copy_source"] == "ai_design"
    assert "Change only the mosaic section" in calls[0] and "Make the heading shorter" in calls[0]
    assert "THIS PAGE AS IT IS NOW" in calls[0] and "Cold at five, dry all day" in calls[0]
    doc = landing_desk.render_page_html(root, page["id"]).decode("utf-8")
    assert "<h1>Dry bag, cold water</h1>" in doc

    # with no model the design stays as it is and the owner is told
    off = landing_desk.update_page_section(root, page["id"], "revise", {"instruction": "Bigger photo"})
    assert off["rewritten"] is False and off["notes"] == [landing_desk.AI_DESIGN_FAIL_NOTE]
    assert "Dry bag, cold water" in landing_desk.render_page_html(root, page["id"]).decode("utf-8")
    with pytest.raises(ValueError):
        landing_desk.update_page_section(root, page["id"], "reorder", {"section_id": "mosaic", "direction": "up"})

    # quiz page: the designer places the quiz section, the tested quiz engine is mounted inside it
    quiz_design = {
        "title": "Find your match",
        "html": ('<section data-section="intro"><h1>Which one is yours?</h1>'
                 '<a href="#quiz">Start</a></section>'
                 '<section data-section="quiz" id="quiz"><h2>Two minutes, one answer</h2></section>'),
        "css": ".intro{color:#2541B2;font-family:Georgia}@media (min-width:700px){.intro{padding:40px}}",
        "fonts": [],
        "design_notes": "Intro then the finder.",
        "quiz": {"q1_goal": {"title": "What do you need it for?", "options": {"commute_work": "Getting to work"}}},
    }
    qcalls: list[str] = []
    quiz = landing_desk.generate_funnel_page(root, "quiz", ai_caller=_fake_designer(quiz_design, qcalls),
                                             ai_checker=_fake_checker())["page"]
    assert quiz["copy_source"] == "ai_design"
    assert 'option "commute_work"' in qcalls[0] and 'data-section="quiz"' in qcalls[0]
    qdoc = landing_desk.render_page_html(root, quiz["id"]).decode("utf-8")
    start = qdoc.index('data-section="quiz"')
    assert qdoc.index('id="ecomos-quiz-root"') > start
    assert "evaluateQuiz" in qdoc and "Getting to work" in qdoc
    assert quiz["quiz_config"]["steps"][0]["options"][0]["weights"]


def test_ai_voice_reads_owner_banned_words_from_voice_fingerprint():
    """The grounding packet keeps banned words and claims under voice_fingerprint; the landing writer must see them."""
    truth = {"voice": {}, "banned_claims": ["unbreakable"]}
    grounding = {"voice_fingerprint": {"banned_words": ["cheap", "Cheap"], "banned_claims": ["miracle insulation"]}}
    voice, words, claims = landing_desk._ai_voice(truth, grounding)
    assert words == ["cheap"]
    assert claims == ["unbreakable", "miracle insulation"]
    assert voice["banned_words"] == ["cheap"] and voice["banned_claims"] == claims


def test_html_export_never_inlines_a_file_outside_the_assets_folder(tmp_path):
    root = _seed_example_brand(tmp_path / "brand")
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"not for the page")
    url = "/api/desk/brandbrain/asset?path=../../../secret.png"
    page = {"id": "lp_x", "title": "Test", "template_type": "pdp",
            "sections": [{"id": "s1", "type": "discovery_callout", "heading": "Hi", "body": "Body", "image": url}]}
    truth = landing_desk._brand_truth(root)
    html_str = landing_desk._render_sections_html(page, truth, inline_local_assets=True, root=root)
    assert "data:image/png;base64," not in html_str


_LP_FILLER = ("1.85", "duo pack (", "complete routine (", "limited post-purchase", "standard baseline",
              "everyday reliability", "1490.0", "direct support", "generic alternatives", "verified specification",
              "4 min read", "trusted across", "most popular", "best value", "verified best seller",
              "proven best-seller", "outperforms", "pending verification", "engineered for everyday")
_LP_CLAIM_RE = re.compile(r"\b(warrant\w*|risk[- ]free|guarantee\w*|returns?|refund\w*|verified|tested|trusted|"
                          r"best[- ]?sell\w*|star ratings?|dispatch|built to last|in stock|most popular|"
                          r"outperform\w*|save|saves|savings)\b", re.I)


def test_no_invented_template_filler_left(tmp_path):
    src = Path(landing_desk.__file__).read_text(encoding="utf-8").lower()
    assert [f for f in _LP_FILLER if f in src] == []

    # A brand whose files hold products and prices but no reviews, offers or competitors
    root = _seed_example_brand(tmp_path / "example-brand")
    brand_brain.write_file(root, "customer-avatars.md", (
        "# Customer Avatars: Example Craft\n\n> Last updated: 2026-12-01\n\n"
        '## Avatar 1: "The Daily Commuter"\n*Carries coffee between home and desk*\n\n'
        "### Why They Buy This Product\n- **Primary pain point**: Cups that leak in bags\n"
        "- **Emotional driver**: An easy morning commute\n"), auto_strip_em_dash=True, log_change=False)
    brand_brain.write_file(root, "competitors.md", "# Competitors: Example Craft\n\n> Last updated: 2026-12-01\n",
                           auto_strip_em_dash=True, log_change=False)
    prod_md = (root / "brand_brain" / "products-and-positioning.md").read_text(encoding="utf-8")
    brand_brain.write_file(root, "products-and-positioning.md", prod_md.split("## Bundles & Offers")[0],
                           auto_strip_em_dash=True, log_change=False)

    real_prices = {"Rs 1,490", "Rs 2,490", "", "[Add: price]"}
    for ttype in landing_desk.TEMPLATE_TYPES:
        page = landing_desk.generate_funnel_page(root, ttype, use_ai=False)["page"]
        types = [s["type"] for s in page["sections"]]
        assert "comparison_table" not in types, ttype  # no competitor on file, no comparison
        for sec in page["sections"]:
            for opt in sec.get("options") or []:
                if "price" in opt:
                    assert opt["price"] in real_prices, (ttype, opt)
            if sec["type"] == "hero":
                assert sec.get("show_stars") is False
            if sec["type"] == "reviews":
                assert all(not it.get("grounded") and it["quote"].startswith("[Add:") for it in sec["items"])
        words = json.dumps([{k: v for k, v in s.items() if k not in ("quiz_config", "image", "gallery", "cta_url")}
                            for s in page["sections"]], ensure_ascii=False)
        assert sorted({m.group(0).lower() for m in _LP_CLAIM_RE.finditer(words)}) == [], ttype
        html_doc = landing_desk.render_page_html(root, page["id"]).decode("utf-8")
        assert "&#9733;" not in html_doc
