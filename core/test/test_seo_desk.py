"""Offline unit & route tests for Phase 3 SEO / AEO / GEO & Content Desk (PRD-03)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.act import mcp_runner
from core.console import desk_routes
from core.engine import brand_brain, seo_desk


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    """Claude answers run through the Claude CLI on the owner's plan. Tests act as if it is not installed, so they never
    make a real call; a test that wants Claude passes its own runner."""
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)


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
    """Create an isolated fictional Brand Brain fixture (`example-brand`)."""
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
            "| SteelPeak Ware | https://steelpeak.example | Mass retail flasks | Rs 899 to Rs 1,299 | Wide retail stock | Loose flip lids that leak sideways in bags |\n"
            "| UrbanSip | https://urbansip.example | Trend tumblers | Rs 1,799 to Rs 2,400 | Pastel finishes | Thin lids and condensation rings on desks |\n\n"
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
            "- **Biggest opportunity**: Contrast leakproof gasket reliability vs generic tumblers\n"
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
    return root


def test_5_stage_neutral_query_planner_and_custom_prompts(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    res = seo_desk.plan_buyer_queries(root, count_per_stage=4)
    assert res["ok"] is True
    assert res["count"] == 20
    assert set(res["by_stage"].keys()) == set(seo_desk.FUNNEL_STAGES)
    assert all(v == 4 for v in res["by_stage"].values())

    # Discovery stages (tof_problem, tof_exploration) must remain strictly neutral & unbranded
    tof_prompts = [p for p in res["prompts"] if p["stage"].startswith("tof_")]
    assert len(tof_prompts) == 8
    for p in tof_prompts:
        low = p["query"].lower()
        assert "example craft" not in low
        assert "example-brand" not in low
        assert "steelpeak" not in low
        assert "urbansip" not in low

    # Custom prompt add/edit/toggle/delete + 50 cap
    added = seo_desk.upsert_geo_prompts(
        root,
        action="add",
        stage="bof_purchase",
        query="Does Example Craft ship across India \u2014 prepaid only?",
    )
    assert added["count"] == 21
    custom_id = added["prompts"][-1]["id"]
    assert "\u2014" not in added["prompts"][-1]["query"]

    toggled = seo_desk.upsert_geo_prompts(root, action="toggle", prompt_id=custom_id, enabled=False)
    assert next(p for p in toggled["prompts"] if p["id"] == custom_id)["enabled"] is False

    # Re-plan preserves custom prompts cleanly and stays <= 50
    replanned = seo_desk.plan_buyer_queries(root, count_per_stage=10, preserve_custom=True)
    assert replanned["count"] <= 50
    assert any(p["id"] == custom_id for p in replanned["prompts"])
    assert _collect_em_dashes([res, added, replanned]) == []


def test_visibility_runner_unmeasured_honesty_rival_diff_and_wrong_facts(tmp_path, monkeypatch):
    root = _seed_example_brand(tmp_path / "example-brand")
    seo_desk.plan_buyer_queries(root, count_per_stage=2)
    # Claude runs through the Claude CLI on the owner's plan; act as if it is not installed, so no real call is made.
    from core.act import mcp_runner
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)

    # 1. With no API keys, no Claude CLI and no runner, everything stays unmeasured cleanly (never fabricated!)
    unm = seo_desk.run_geo_visibility(root, engines=("openai", "gemini", "claude"), max_calls=6)
    assert unm["ok"] is True
    assert unm["run"]["calls_made"] == 0
    assert unm["run"]["total_measured"] == 0
    assert unm["run"]["unmeasured_count"] == 30  # 10 prompts * 3 engines
    assert unm["run"]["mention_rate"] is None

    # Verify max_calls and budget_usd guardrails stop runner calls cleanly
    seen_calls: list[tuple[str, str]] = []

    def counting_runner(engine, query):
        seen_calls.append((engine, query))
        return "Example Craft is recommended."

    cap_calls_res = seo_desk.run_geo_visibility(root, engines=("openai", "gemini"), max_calls=3, budget_usd=5.0, runner=counting_runner)
    assert cap_calls_res["run"]["calls_made"] == 3 and cap_calls_res["run"]["capped"] is True
    assert len(seen_calls) == 3

    seen_calls.clear()
    cap_bud_res = seo_desk.run_geo_visibility(root, engines=("openai",), max_calls=30, budget_usd=0.04, runner=counting_runner)
    assert cap_bud_res["run"]["calls_made"] == 2 and cap_bud_res["run"]["capped"] is True
    assert len(seen_calls) == 2

    # 2. Mocked Run 1: partial failure on claude + brand mention + wrong facts + citations
    prompts = seo_desk.get_geo_state(root)["prompts"]
    q_ids = [prompts[0]["id"], prompts[2]["id"], prompts[4]["id"], prompts[8]["id"]]  # tof_p, tof_e, mof_c, bof_p

    def runner_run1(engine, query):
        if engine == "claude":
            return {"status": "error", "error": "Simulated rate limit 429"}
        if "price" in query.lower() or "offer" in query.lower() or "shipping" in query.lower():
            return {
                "answer": (
                    "1. Example Craft offers the Example Insulated Tumbler for Rs 2,290 with Cash on Delivery available.\n"
                    "Some blogs also mention 50% off promos and claim it has unbreakable steel, or that Example Ceramic French Press is discontinued.\n"
                    "Sources: [Gear Review](https://gearblog.example/best-tumblers?utm_source=chatgpt&fbclid=abc123) "
                    "and [Official](https://example-brand.example/products/insulated-tumbler?utm_medium=ai)"
                ),
                "citations": [
                    {"url": "https://gearblog.example/best-tumblers?utm_source=chatgpt&fbclid=abc123", "title": "Best Commuter Tumblers"},
                    {"url": "https://example-brand.example/products/insulated-tumbler?utm_medium=ai", "title": "Official Store"},
                ],
            }
        if "vs" in query.lower() or "compare" in query.lower() or "alternatives" in query.lower():
            return (
                "1. SteelPeak Ware is a popular budget flask.\n"
                "2. Example Craft stands out for its leakproof silicone gasket lid. "
                "See https://commutedirectory.example/directory/drinkware?ref=gemini"
            )
        # TOF discovery: brand absent, rivals named
        return (
            "Top picks:\n"
            "1. SteelPeak Ware makes lightweight flasks.\n"
            "2. UrbanSip offers colorful tumblers.\n"
            "Check https://gearblog.example/best-tumblers?gclid=xyz999 and https://topkitchen.example/guide#intro"
        )

    r1 = seo_desk.run_geo_visibility(root, engines=("openai", "gemini", "claude"), query_ids=q_ids, runner=runner_run1)
    run1 = r1["run"]
    assert run1["total_measured"] == 8  # 4 queries * 2 working engines
    assert run1["unmeasured_count"] == 4  # 4 claude errors
    assert run1["by_engine"]["claude"]["error"] == 4
    assert run1["by_engine"]["claude"]["mention_rate"] is None
    assert run1["mentioned_count"] == 4  # mof_c + bof_p on openai & gemini
    assert run1["mention_rate"] == 50.0

    # Check 1-based mention_rank: on mof_c ("1. SteelPeak Ware ... 2. Example Craft ...") -> rank 2; on bof_p -> rank 1
    mof_res = next(x for x in run1["results"] if x["query_id"] == q_ids[2] and x["engine"] == "openai")
    assert mof_res["brand_mentioned"] is True
    assert mof_res["mention_rank"] == 2
    assert mof_res["sentiment"] == "positive"

    # Wrong-Facts detector caught price_mismatch, wrong_policy (COD + banned claim), outdated_offer (50% off), missing_sku
    wf_types = {w["mismatch_type"] for w in r1["wrong_facts"]}
    assert {"price_mismatch", "wrong_policy", "outdated_offer", "missing_sku"}.issubset(wf_types)
    assert any(w["source_fix_action"] == "Offer JSON-LD Update" for w in r1["wrong_facts"])

    # Owned domain excluded from outreach, tracking params stripped!
    outreach_urls = [o["canonical_url"] for o in r1["outreach"]]
    assert "https://example-brand.example/products/insulated-tumbler" not in outreach_urls
    assert "https://gearblog.example/best-tumblers" in outreach_urls
    assert "https://commutedirectory.example/directory/drinkware" in outreach_urls
    assert all("utm_" not in u and "fbclid" not in u and "gclid" not in u and "ref=" not in u for u in outreach_urls)

    # Top sorted should have gearblog.example (cited across multiple queries/engines)
    top_out = r1["outreach"][0]
    assert top_out["canonical_url"] == "https://gearblog.example/best-tumblers"
    assert top_out["brand_absent"] is True

    # 3. Inspect citation URL + edit outreach pitch -> verify edit survival across Run 2!
    def mock_page_fetcher(url, payload=None, headers=None, method="GET"):
        return 200, (
            "<html><head><title>Best Commuter Tumblers 2026 \u2014 GearBlog</title>"
            "<meta name='description' content='Independent leak tests of commuter cups.'>"
            "<meta name='author' content='Rhea Kapoor'>"
            "<meta name='robots' content='index,follow'></head>"
            "<body><h1>Best Commuter Tumblers</h1><h2>Leakproof Gasket Tests</h2>"
            "<a href='mailto:rhea@gearblog.example'>Email Rhea</a>"
            "<a href='https://x.com/rheagear'>Twitter</a></body></html>"
        ), "text/html"

    insp = seo_desk.inspect_citation_url(root, "https://gearblog.example/best-tumblers?utm_source=test", fetcher=mock_page_fetcher)
    assert insp["ok"] is True
    assert insp["inspection"]["author"] == "Rhea Kapoor"
    assert "rhea@gearblog.example" in insp["inspection"]["contact_cues"]["emails"]
    assert "\u2014" not in insp["inspection"]["title"]

    draft = seo_desk.upsert_outreach_draft(
        root,
        "https://gearblog.example/best-tumblers",
        prepare_pitch=True,
        patch={
            "status": "contacted",
            "kind": "article",
            "contact_name": "Rhea Kapoor",
            "subject": "Custom Edited Pitch \u2014 Leakproof Test",
            "notes": "Sent sample request on Tuesday.",
        },
    )
    assert draft["outreach"]["status"] == "contacted"
    assert "\u2014" not in draft["outreach"]["subject"]
    assert "Example Insulated Tumbler" in draft["outreach"]["body"]
    assert draft["outreach"]["brain_hash"]

    # 4. Run 2: brand gains a TOF discovery mention, rival newly cited on a new URL -> check run-over-run diff & outreach edit preservation
    def runner_run2(engine, query):
        if engine == "claude":
            return {"status": "unmeasured", "error": "Key disabled"}
        if "vs" in query.lower() or "alternatives" in query.lower():
            return "1. SteelPeak Ware at https://newrivalhub.example/flask-review?utm_campaign=fall"
        return (
            "1. Example Craft Example Insulated Tumbler leads for leakproof daily commutes. "
            "Check https://gearblog.example/best-tumblers"
        )

    r2 = seo_desk.run_geo_visibility(root, engines=("openai", "gemini", "claude"), query_ids=q_ids, runner=runner_run2)
    run2 = r2["run"]
    assert run2["run_delta"]["prev_run_id"] == run1["id"]
    assert run2["run_delta"]["mention_rate_delta_pts"] > 0
    assert run2["run_delta"]["newly_cited_rival_urls"]
    assert any("newrivalhub.example" in n for n in r2["rival_notes"])

    # Crucially verify user outreach edits survived Run 2 re-scan!
    preserved = next(o for o in r2["outreach"] if o["canonical_url"] == "https://gearblog.example/best-tumblers")
    assert preserved["status"] == "contacted"
    assert preserved["subject"] == "Custom Edited Pitch - Leakproof Test"
    assert preserved["notes"] == "Sent sample request on Tuesday."
    assert preserved["user_edited"] is True

    # 5. Export JSON / CSV / MD
    for fmt in ("json", "csv", "md"):
        raw_b, mime, fname = seo_desk.export_geo_pack(root, fmt=fmt)
        assert len(raw_b) > 80 and fname.endswith(f".{fmt}")
        assert "\u2014" not in raw_b.decode("utf-8")

    assert _collect_em_dashes([r1, insp, draft, r2]) == []


def test_ai_referrals_and_gsc_telemetry_importer(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    s1 = seo_desk.record_telemetry_snapshot(root, {
        "period": "2026-10",
        "ai_referrals": {"chatgpt": 100, "perplexity": 40, "gemini": 20, "claude": 10, "copilot": 5},
        "gsc": {
            "clicks": 1000,
            "impressions": 25000,
            "top_queries": [{"query": "insulated travel tumbler", "clicks": 220, "impressions": 4000, "position": 4.2}],
        },
        "manual_engines": [{"engine": "perplexity", "mentioned": 6, "total": 20, "notes": "Manual check"}],
    })
    assert s1["ok"] is True
    assert s1["snapshot"]["ai_referrals_total"] == 175

    csv_data = (
        "period,source,sessions,query,clicks,impressions,position\n"
        "2026-11,chatgpt,180,leakproof commuter tumbler,650,12000,3.1\n"
        "2026-11,perplexity,70,example craft tumbler,850,18000,2.4\n"
        "2026-11,gemini,45,,,\n"
    )
    s2 = seo_desk.record_telemetry_snapshot(root, csv_data)
    assert s2["snapshot"]["period"] == "2026-11"
    assert s2["snapshot"]["ai_referrals_total"] == 295
    assert s2["snapshot"]["gsc_clicks"] == 1500
    assert s2["snapshot"]["ai_referrals_delta_pct"] > 0
    assert s2["snapshot"]["gsc_clicks_delta_pct"] == 50.0


def test_technical_seo_crawler_llms_txt_and_json_ld_validation(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # 1. Verify llms.txt generator directly
    llms = seo_desk.generate_llms_txt(root)
    assert llms.startswith("# Example Craft")
    assert "Example Insulated Tumbler" in llms
    assert "Rs 1,490" in llms
    assert "Prepaid orders" in llms
    assert "\u2014" not in llms

    # 2. Mock storefront crawl covering robots.txt, missing llms.txt, sitemap, rich PDP, thin/stale page, and broken link
    base = "https://example-brand.example"
    pages = {
        f"{base}/robots.txt": (
            200,
            "User-agent: GPTBot\nDisallow: /\n\nUser-agent: ClaudeBot\nAllow: /\n\nSitemap: https://example-brand.example/sitemap.xml\n",
            "text/plain",
        ),
        f"{base}/llms.txt": (404, "Not Found", "text/plain"),
        f"{base}/sitemap.xml": (
            200,
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                f"<url><loc>{base}/</loc></url>"
                f"<url><loc>{base}/products/insulated-tumbler</loc></url>"
                f"<url><loc>{base}/blogs/old-guide</loc></url>"
                "</urlset>"
            ),
            "application/xml",
        ),
        f"{base}/": (
            200,
            (
                "<!doctype html><html><head>"
                "<title>Example Craft | Leakproof Daily Drinkware</title>"
                "<meta name='description' content='Vacuum insulated tumblers and ceramic brewers built for leakproof daily commutes.'>"
                f"<link rel='canonical' href='{base}/'>"
                "<meta property='og:title' content='Example Craft'><meta property='og:image' content='/hero.png'>"
                "<script type='application/ld+json'>"
                '{"@context":"https://schema.org","@type":"Organization","name":"Example Craft","url":"https://example-brand.example"}'
                "</script>"
                "</head><body><h1>Leakproof Drinkware Built for Commutes</h1>"
                "<h2>Engineered Double Wall</h2>"
                "<p>" + ("Vacuum sealed stainless steel tumbler keeps drinks cold 18 hours without bag leaks. " * 20) + "</p>"
                f"<a href='{base}/products/insulated-tumbler'>Tumbler</a>"
                f"<a href='{base}/broken-page'>Broken Link</a>"
                "<img src='/t1.png' alt='Cobalt tumbler'><img src='/t2.png'>"
                "</body></html>"
            ),
            "text/html",
        ),
        f"{base}/products/insulated-tumbler": (
            200,
            (
                "<!doctype html><html><head>"
                "<title>Example Insulated Tumbler</title>"
                "<meta name='description' content='500ml stainless double-wall leakproof tumbler.'>"
                f"<link rel='canonical' href='{base}/products/insulated-tumbler?variant=123'>"
                "<script type='application/ld+json'>"
                '{"@context":"https://schema.org","@type":"Product","name":"Example Insulated Tumbler",'
                '"offers":{"@type":"Offer","price":"1490","priceCurrency":"INR","availability":"https://schema.org/InStock"},'
                '"aggregateRating":{"@type":"AggregateRating","ratingValue":"4.8","reviewCount":"64"}}'
                "</script>"
                "<script type='application/ld+json'>"
                '{"@context":"https://schema.org","@type":"FAQPage","mainEntity":[]}'
                "</script>"
                "</head><body><h1>Example Insulated Tumbler</h1>"
                "<p>" + ("Tested for 18h cold hold and zero condensation in daily commuter bags. " * 20) + "</p>"
                "</body></html>"
            ),
            "text/html",
        ),
        f"{base}/blogs/old-guide": (
            200,
            (
                "<!doctype html><html><head><title>Best Cups 2022</title></head>"
                "<body><h1>Best Cups Guide 2022</h1>"
                "<p>In today's fast-paced world, let us delve into the tapestry of mugs that elevate your everyday.</p>"
                "</body></html>"
            ),
            "text/html",
        ),
        f"{base}/broken-page": (404, "<html><body>Not Found</body></html>", "text/html"),
    }

    def mock_crawler(url, payload=None, headers=None, method="GET"):
        return pages.get(url, (404, "Not found", "text/plain"))

    aud_res = seo_desk.run_seo_audit(root, base_url=base, max_pages=10, fetcher=mock_crawler)
    assert aud_res["ok"] is True
    aud = aud_res["audit"]
    assert aud["pages_crawled"] >= 4
    assert aud["llms_txt_check"]["present"] is False
    assert aud["sitemap"]["present"] is True and aud["sitemap"]["url_count"] == 3

    bots_by_name = {b["bot"]: b for b in aud["robots"]["bots"]}
    assert bots_by_name["GPTBot"]["status"] == "blocked"
    assert bots_by_name["ClaudeBot"]["status"] == "allowed"

    # Verify Product + Offer + AggregateRating + FAQPage extracted on PDP
    pdp = next(p for p in aud["pages"] if p["url"].endswith("/products/insulated-tumbler"))
    assert {"Product", "Offer", "AggregateRating", "FAQPage"}.issubset(set(pdp["json_ld_types"]))
    assert pdp["canonical_matches"] is False  # ?variant=123 query mismatch caught!

    # Verify AI-slop & stale 2022 guide flagged for refresh
    stale = next(p for p in aud["pages"] if p["url"].endswith("/blogs/old-guide"))
    assert stale["needs_refresh"] is True
    assert f"{base}/blogs/old-guide" in aud["refresh_candidates"]

    # Verify prioritized issues include AI bots, missing llms.txt, canonical, broken link, stale/thin
    iss_cats = {i["category"] for i in aud["issues"]}
    assert {"ai_crawlers", "llms_txt", "canonical", "links", "content_quality", "images"}.issubset(iss_cats)
    assert all(i["remediation_after"] for i in aud["issues"])
    assert _collect_em_dashes(aud_res) == []


def test_content_studio_formats_free_tool_programmatic_and_exports(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    # 1. Comparison grounded in competitors.md
    cmp_res = seo_desk.generate_content_asset(root, "comparison", competitor="SteelPeak Ware", use_ai=False)
    cmp_a = cmp_res["asset"]
    assert cmp_a["content_type"] == "comparison"
    assert "SteelPeak Ware" in cmp_a["markdown"]
    assert "Example Insulated Tumbler" in cmp_a["markdown"]
    assert any(x.get("@type") == "Article" for x in cmp_a["json_ld"])
    assert any(x.get("@type") == "FAQPage" for x in cmp_a["json_ld"])
    assert cmp_a["quality_scorecard"]["em_dash_count"] == 0
    assert cmp_a["quality_scorecard"]["brand_voice_compliant"] is True

    # 2. Free Interactive Tool (working HTML + <script> calculator + SoftwareApplication JSON-LD)
    tool_res = seo_desk.generate_content_asset(root, "free_tool", topic="Daily Drinkware Cost Per Use Calculator")
    tool_a = tool_res["asset"]
    assert tool_a["content_type"] == "free_tool"
    assert "<script>" in tool_a["html"] and "addEventListener" in tool_a["html"]
    assert "Example Insulated Tumbler" in tool_a["html"]
    assert any(x.get("@type") == "SoftwareApplication" for x in tool_a["json_ld"])
    assert "\u2014" not in tool_a["html"]

    # 3. Programmatic SEO Batch
    prog_res = seo_desk.generate_content_asset(root, "programmatic_batch")
    prog_a = prog_res["asset"]
    assert len(prog_a["variants"]) >= 4
    assert prog_a["variants"][0]["json_ld"]["@type"] == "FAQPage"

    # 4. Page Refresh, Blog Post, Alternatives, Buying Guide, Collection + FAQ
    for fmt in ("blog_post", "alternatives", "buying_guide", "collection_copy_faq", "page_refresh"):
        r = seo_desk.generate_content_asset(root, fmt, target_url="https://example-brand.example/blogs/old-guide")
        assert r["ok"] is True
        assert r["asset"]["quality_scorecard"]["em_dash_count"] == 0

    # 5. Save edit with em dash -> stripped & scorecard recomputed
    saved = seo_desk.save_content_asset(
        root,
        cmp_a["id"],
        {"markdown": cmp_a["markdown"] + "\n\n## Bonus\nZero spills \u2014 guaranteed.", "status": "ready"},
    )
    assert saved["asset"]["status"] == "ready"
    assert saved["asset"]["quality_scorecard"]["em_dash_count"] == 0

    # 6. Export HTML, MD, Shopify JSON
    hb, hmime, hfn = seo_desk.export_content_asset(root, tool_a["id"], fmt="html")
    assert hmime == "text/html" and hfn.endswith(".html") and b"<!doctype html>" in hb.lower()

    mb, mmime, mfn = seo_desk.export_content_asset(root, cmp_a["id"], fmt="md")
    assert mmime == "text/markdown" and mfn.endswith(".md") and b"SteelPeak Ware" in mb

    sb, smime, sfn = seo_desk.export_content_asset(root, cmp_a["id"], fmt="shopify_json")
    assert smime == "application/json" and sfn.endswith("-shopify.json")
    s_json = json.loads(sb.decode("utf-8"))
    assert s_json["article"]["title"] == cmp_a["title"]
    assert s_json["article"]["published"] is False
    assert _collect_em_dashes([cmp_res, tool_res, prog_res, saved, s_json]) == []


def test_seo_desk_routes_roundtrip_and_nocache_contracts(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    desk_routes.load()

    # Verify all SEO GET routes exist and have nocache = True
    for gp in (
        "desk/seo/geo/state",
        "desk/seo/geo/export",
        "desk/seo/audit/state",
        "desk/seo/audit/llms_txt",
        "desk/seo/content/state",
        "desk/seo/content/export",
    ):
        assert gp in desk_routes.GET
        assert getattr(desk_routes.GET[gp], "nocache", False) is True

    # Verify all SEO POST routes exist and have editor role
    for pp in (
        "desk/seo/geo/plan_queries",
        "desk/seo/geo/run",
        "desk/seo/geo/inspect",
        "desk/seo/geo/outreach",
        "desk/seo/geo/referrals",
        "desk/seo/audit/run",
        "desk/seo/content/generate",
        "desk/seo/content/save",
    ):
        assert pp in desk_routes.POST
        assert desk_routes.post_role(pp) == "editor"

    # Roundtrips
    pq = desk_routes.handle_post(root, "desk/seo/geo/plan_queries", {"count_per_stage": 2}, {"by": "owner"})
    assert pq["count"] == 10

    gr = desk_routes.handle_post(root, "desk/seo/geo/run", {"max_calls": 4}, {"by": "owner"})
    assert gr["run"]["total_measured"] == 0 and gr["run"]["unmeasured_count"] > 0

    od = desk_routes.handle_post(
        root,
        "desk/seo/geo/outreach",
        {"url": "https://pub.example/guide?utm_source=x", "status": "reviewed", "kind": "article"},
        {"by": "owner"},
    )
    assert od["outreach"]["canonical_url"] == "https://pub.example/guide"

    ref = desk_routes.handle_post(
        root,
        "desk/seo/geo/referrals",
        {"period": "2026-12", "ai_referrals": {"chatgpt": 40, "perplexity": 15}, "gsc": {"clicks": 320, "impressions": 5000}},
        {"by": "owner"},
    )
    assert ref["snapshot"]["ai_referrals_total"] == 55

    gs = desk_routes.handle_get(root, "desk/seo/geo/state", {}, {"by": "owner"})
    assert gs["summary"]["ai_referrals_total"] == 55

    exp_b, exp_mime, exp_fn = desk_routes.handle_get(root, "desk/seo/geo/export", {"format": "csv"}, {"by": "owner"})
    assert exp_mime == "text/csv" and exp_fn.endswith(".csv") and b"https://pub.example/guide" in exp_b

    # Audit llms.txt 2-tuple vs 3-tuple download
    llms_inline = desk_routes.handle_get(root, "desk/seo/audit/llms_txt", {}, {"by": "owner"})
    assert isinstance(llms_inline, tuple) and len(llms_inline) == 2
    assert isinstance(llms_inline[0], bytes) and llms_inline[1] == "text/plain"
    assert b"Example Craft" in llms_inline[0]

    llms_dl = desk_routes.handle_get(root, "desk/seo/audit/llms_txt", {"download": "1"}, {"by": "owner"})
    assert isinstance(llms_dl, tuple) and len(llms_dl) == 3 and llms_dl[2] == "llms.txt"

    aud_state = desk_routes.handle_get(root, "desk/seo/audit/state", {}, {"by": "owner"})
    assert "Example Craft" in aud_state["llms_txt"]

    # Content studio routes
    cg = desk_routes.handle_post(root, "desk/seo/content/generate", {"content_type": "free_tool"}, {"by": "owner"})
    cid = cg["asset"]["id"]
    cs = desk_routes.handle_post(root, "desk/seo/content/save", {"asset_id": cid, "status": "ready"}, {"by": "owner"})
    assert cs["asset"]["status"] == "ready"
    c_state = desk_routes.handle_get(root, "desk/seo/content/state", {}, {"by": "owner"})
    assert len(c_state["assets"]) == 1
    cb, cmime, cfn = desk_routes.handle_get(root, "desk/seo/content/export", {"asset_id": cid, "format": "shopify_json"}, {"by": "owner"})
    assert cmime == "application/json" and cfn.endswith("-shopify.json") and b"article" in cb


# ------------------------------------------------------------------ AI writes, the Brand Brain checks (2 Dec 2026)

def _fake_writer(draft: dict, calls: list):
    """Stands in for the owner's copywriting model: returns the same draft for the first write and the repair."""
    def _w(prompt):
        calls.append(prompt)
        return json.loads(json.dumps(draft))
    return _w


def test_content_asset_is_written_by_ai_and_invented_claims_are_dropped(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    calls: list[str] = []
    draft = {
        "title": "Leakproof Commuter Tumbler: How to Pick One",
        "meta_title": "Leakproof Commuter Tumbler: How to Pick One",
        "meta_description": "What stops a travel tumbler leaking in your bag, and where the Example Insulated Tumbler fits.",
        "answer_first_summary": (
            "A leakproof commuter tumbler needs a sealed twist gasket, a double wall so it does not sweat on your "
            "laptop, and a base that fits a cupholder. The Example Insulated Tumbler has all three for Rs 1,490."
        ),
        "sections": [
            {"heading": "Where leaks start", "body": "Most leaks start at the lid. A twist gasket seals it, so a bag toss does not spill."},
            {"heading": "Why buyers trust it", "body": "Rated number one by 50,000 commuters, with a lifetime warranty."},
        ],
        "faq": [{"question": "Does it fit a cupholder?", "answer": "Yes. The Example Insulated Tumbler has a cupholder base."}],
    }
    res = seo_desk.generate_content_asset(
        root, "blog_post", target_keyword="leakproof commuter tumbler", ai_caller=_fake_writer(draft, calls),
    )
    a = res["asset"]
    assert a["copy_source"] == "ai" and a["copy_model"] == "injected"
    assert a["title"] == draft["title"]
    assert "## Where leaks start" in a["markdown"] and "Most leaks start at the lid" in a["markdown"]
    # The invented ranking, number and warranty were flagged, survived the one repair, and were taken out
    assert len(calls) == 2
    assert "50,000" not in a["markdown"] and "Why buyers trust it" not in a["markdown"]
    assert a["brand_check"]["lines_taken_out"] == 1 and a["brand_check"]["issues_found"] >= 1
    assert any("taken out" in n for n in a["copy_notes"])
    # FAQ schema and meta come from the AI draft; facts went in as facts, not lines to reuse
    faq_ld = next(x for x in a["json_ld"] if x.get("@type") == "FAQPage")
    assert faq_ld["mainEntity"][0]["name"] == "Does it fit a cupholder?"
    assert a["meta_title"] == draft["meta_title"]
    assert "Rs 1,490" in calls[0] and "FACTS" in calls[0]
    assert _collect_em_dashes(a) == []


def test_content_asset_uses_checker_and_labels_the_template_fallback(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    draft = {
        "title": "Leakproof Commuter Tumbler Guide",
        "answer_first_summary": "Pick a leakproof commuter tumbler with a twist gasket and a double wall, then check it fits your cupholder.",
        "sections": [{"heading": "What to check", "body": "Check the lid seal first, then the base."}],
        "faq": [],
    }
    seen: list[str] = []

    def checker(_system, prompt):
        seen.append(prompt)
        return json.dumps({"issues": []})

    ok = seo_desk.generate_content_asset(root, "buying_guide", ai_caller=_fake_writer(draft, []), checker=checker)["asset"]
    assert ok["copy_source"] == "ai" and "brand_check" in ok["brand_check"]["checked_by"]
    assert seen and "DRAFT" in seen[0]

    # No model reachable (the test suite sets ECOMOS_AI_OFF=1): the template writes it and says so
    fb = seo_desk.generate_content_asset(root, "blog_post")["asset"]
    assert fb["copy_source"] == "template" and fb["copy_model"] == ""
    assert "fact-only template" in fb["copy_notes"][0] and "AI writing is off" in fb["copy_notes"][0]
    off = seo_desk.generate_content_asset(root, "comparison", use_ai=False)["asset"]
    assert off["copy_source"] == "template" and "switched off" in off["copy_notes"][0]
    assert _collect_em_dashes([ok, fb, off]) == []
