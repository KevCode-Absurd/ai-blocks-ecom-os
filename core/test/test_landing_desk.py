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
        assert landing_desk._validate_liquid_and_schema(liq_txt, liq_name) == []  # noqa: SLF001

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
