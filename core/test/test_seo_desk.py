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


def test_neutral_and_branded_question_planner_and_custom_prompts(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")

    res = seo_desk.plan_buyer_queries(root)  # 24 neutral + 5 branded
    assert res["ok"] is True
    assert res["neutral_count"] == 24 and res["branded_count"] == 5 and res["count"] == 29
    for t in seo_desk.QUESTION_TYPES:
        assert res["by_type"][t] >= 1, t
    assert res["by_words"]["category"] >= 6 and res["by_words"]["buyer"] >= 6

    # Neutral questions never name the brand or its site; rival names are fine (alternatives, rival vs rival).
    for p in res["prompts"]:
        assert set(p) >= {"id", "query", "kind", "type", "type_label", "words", "enabled", "custom"}
        low = p["query"].lower()
        if p["kind"] == "neutral":
            assert "example craft" not in low and "example-brand" not in low
            assert p["words"] in ("category", "buyer")
        else:
            assert p["type"] == "branded" and "example craft" in low
    assert any("SteelPeak Ware" in p["query"] for p in res["prompts"] if p["type"] in ("alternatives", "vs"))
    assert any("Rs 2,500" in p["query"] for p in res["prompts"] if p["type"] == "price")
    assert any("in India" in p["query"] for p in res["prompts"])

    # Older callers that ask per funnel stage still work (5 stages x N).
    legacy = seo_desk.plan_buyer_queries(root, count_per_stage=2, include_branded=False)
    assert legacy["neutral_count"] == 10 and legacy["branded_count"] == 0

    # A custom question that names the brand is saved as branded; the old stage name maps to a type.
    added = seo_desk.upsert_geo_prompts(root, action="add", stage="bof_purchase",
                                        query="Does Example Craft ship across India — prepaid only?")
    assert added["count"] == 11
    new = added["prompts"][-1]
    assert new["kind"] == "branded" and "—" not in new["query"]
    custom_id = new["id"]

    typed = seo_desk.upsert_geo_prompts(root, action="add", qtype="price", words="buyer",
                                        query="what should a decent steel bottle cost")
    t = typed["prompts"][-1]
    assert (t["kind"], t["type"], t["words"]) == ("neutral", "price", "buyer")
    with pytest.raises(ValueError):
        seo_desk.upsert_geo_prompts(root, action="add", qtype="funnel", query="anything at all")

    toggled = seo_desk.upsert_geo_prompts(root, action="toggle", prompt_id=custom_id, enabled=False)
    assert next(p for p in toggled["prompts"] if p["id"] == custom_id)["enabled"] is False
    flipped = seo_desk.upsert_geo_prompts(root, action="toggle", prompt_id=custom_id, enabled=None)
    assert next(p for p in flipped["prompts"] if p["id"] == custom_id)["enabled"] is True

    # Re-plan keeps custom questions and stays <= 50
    replanned = seo_desk.plan_buyer_queries(root, count=60, preserve_custom=True)
    assert replanned["count"] <= 50
    assert any(p["id"] == custom_id for p in replanned["prompts"])
    assert _collect_em_dashes([res, added, replanned]) == []


def _q(prompts, needle):
    return next(p for p in prompts if needle in p["query"])


def test_visibility_rates_use_neutral_questions_and_branded_feed_wrong_facts(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    seo_desk.plan_buyer_queries(root, count=7)  # 7 neutral (one per slot) + 5 branded

    # 1. With no API keys, no Claude CLI and no runner, everything stays unmeasured (never made up)
    unm = seo_desk.run_geo_visibility(root, engines=("openai", "gemini", "claude"), max_calls=6)
    assert unm["ok"] is True
    assert unm["run"]["calls_made"] == 0
    assert unm["run"]["total_measured"] == 0
    assert unm["run"]["unmeasured_count"] == 36  # 12 questions * 3 engines
    assert unm["run"]["mention_rate"] is None

    # max_calls and budget_usd stop runner calls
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

    # 2. Run 1: Claude fails, three neutral questions and one branded question
    prompts = seo_desk.get_geo_state(root)["prompts"]
    q_best = _q(prompts, "best tumblers in India")
    q_alt = _q(prompts, "alternatives to SteelPeak Ware")
    q_price = _q(prompts, "under Rs 2,500")
    q_brand = _q(prompts, "how much does Example Craft charge")
    q_ids = [q_best["id"], q_alt["id"], q_price["id"], q_brand["id"]]

    def runner_run1(engine, query):
        if engine == "claude":
            return {"status": "error", "error": "Simulated rate limit 429"}
        if "charge" in query:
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
        if "alternatives" in query:
            return (
                "1. SteelPeak Ware is a popular budget flask.\n"
                "2. Example Craft stands out for its leakproof silicone gasket lid. "
                "See https://commutedirectory.example/directory/drinkware?ref=gemini"
            )
        if "under" in query:
            return (
                "Top picks:\n"
                "1. UrbanSip is the best pick under Rs 2,500.\n"
                "2. SteelPeak Ware is cheaper.\n"
                "Example Craft also sells one, but reviewers say it is not worth the money.\n"
                "Sources: https://example-brand.example/products/insulated-tumbler and https://gearblog.example/best-tumblers?utm_source=chatgpt"
            )
        return (
            "Top picks:\n"
            "1. SteelPeak Ware makes lightweight flasks.\n"
            "2. UrbanSip offers colorful tumblers.\n"
            "Check https://gearblog.example/best-tumblers?gclid=xyz999, https://steelpeak.example/flasks and https://topkitchen.example/guide#intro"
        )

    r1 = seo_desk.run_geo_visibility(root, engines=("openai", "gemini", "claude"), query_ids=q_ids, runner=runner_run1)
    run1 = r1["run"]
    assert run1["total_measured"] == 8 and run1["unmeasured_count"] == 4
    assert run1["by_engine"]["claude"]["error"] == 4 and run1["by_engine"]["claude"]["mention_rate"] is None
    # Rates count the 6 neutral answers only; the branded answer is left out.
    assert run1["rates_basis"] == "neutral"
    assert run1["neutral_measured"] == 6 and run1["branded_measured"] == 2
    assert run1["mentioned_count"] == 4 and run1["mention_rate"] == 66.7
    sc = run1["score"]
    assert sc["recommended"] == 2 and sc["recommended_rate"] == 33.3
    assert sc["cited"] == 2 and sc["first_place"] == 2
    assert sc["positions"] == ["1 of 1", "1 of 1"]
    assert sc["lost_reasons"]["not_in_running"] == 2 and sc["lost_reasons"]["cited_not_picked"] == 2
    assert {s["name"] for s in sc["share_of_voice"]} >= {"SteelPeak Ware", "UrbanSip", "Example Craft"}
    assert set(run1["by_type"]) == {"best", "alternatives", "price"}

    alt_res = next(x for x in run1["results"] if x["query_id"] == q_alt["id"] and x["engine"] == "openai")
    assert alt_res["brand_mentioned"] is True and alt_res["mention_rank"] == 2
    assert alt_res["recommended_guess"] == ["Example Craft"]  # "alternatives to SteelPeak Ware" does not recommend SteelPeak
    assert alt_res["lost_reason"] is None and "sentiment" not in alt_res
    price_res = next(x for x in run1["results"] if x["query_id"] == q_price["id"] and x["engine"] == "openai")
    assert price_res["own_site_cited"] is True and "Example Craft" not in price_res["recommended_guess"]
    assert price_res["lost_reason"] == "cited_not_picked"

    # Wrong facts come from the branded answer
    wf_types = {w["mismatch_type"] for w in r1["wrong_facts"]}
    assert {"price_mismatch", "wrong_policy", "outdated_offer", "missing_sku"}.issubset(wf_types)
    assert all(w["query_id"] == q_brand["id"] for w in r1["wrong_facts"])
    assert any(w["source_fix_action"] == "Offer JSON-LD Update" for w in r1["wrong_facts"])

    # Outreach: owned domain excluded, tracking params stripped
    outreach_urls = [o["canonical_url"] for o in r1["outreach"]]
    assert "https://example-brand.example/products/insulated-tumbler" not in outreach_urls
    assert "https://gearblog.example/best-tumblers" in outreach_urls
    assert "https://commutedirectory.example/directory/drinkware" in outreach_urls
    assert all("utm_" not in u and "fbclid" not in u and "gclid" not in u and "ref=" not in u for u in outreach_urls)
    top_out = r1["outreach"][0]
    assert top_out["canonical_url"] == "https://gearblog.example/best-tumblers"
    assert top_out["brand_absent"] is True

    # Fix list: every card has evidence; a rival's own site is never an outreach target
    cards = r1["action_cards"]
    assert cards and all(c["evidence"] for c in cards)
    assert {c["impact"] for c in cards} <= {"high", "medium", "low"} and cards[0]["impact"] == "high"
    assert not any("steelpeak.example" in s for c in cards if c["type"] == "outreach" for s in c["sources"])
    assert any(c["gap"] == "left off a cited list" and "gearblog.example" in c["sources"][0] for c in cards)
    assert any(c["gap"] == "wrong claim" for c in cards)
    page_card = next(c for c in cards if c["gap"] == "own page read, rival won")
    assert page_card["sources"] == ["https://example-brand.example/products/insulated-tumbler"]
    assert "UrbanSip" in page_card["who_wins"]

    # 3. Inspect citation URL + edit outreach pitch, then check the edit survives run 2
    def mock_page_fetcher(url, payload=None, headers=None, method="GET"):
        return 200, (
            "<html><head><title>Best Commuter Tumblers 2026 — GearBlog</title>"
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
    assert "—" not in insp["inspection"]["title"]

    draft = seo_desk.upsert_outreach_draft(
        root,
        "https://gearblog.example/best-tumblers",
        prepare_pitch=True,
        patch={
            "status": "contacted",
            "kind": "article",
            "contact_name": "Rhea Kapoor",
            "subject": "Custom Edited Pitch — Leakproof Test",
            "notes": "Sent sample request on Tuesday.",
        },
    )
    assert draft["outreach"]["status"] == "contacted"
    assert "—" not in draft["outreach"]["subject"]
    assert "Example Insulated Tumbler" in draft["outreach"]["body"]
    assert draft["outreach"]["brain_hash"]

    # The owner ships the page edit; the rerun log ties it to what changed next
    shipped = seo_desk.update_action_card(root, page_card["id"], status="shipped",
                                          shipped_url="https://example-brand.example/products/insulated-tumbler?utm_source=x")
    assert shipped["card"]["status"] == "shipped"
    assert shipped["card"]["shipped_url"] == "https://example-brand.example/products/insulated-tumbler"
    with pytest.raises(ValueError):
        seo_desk.update_action_card(root, page_card["id"], status="done")

    # 4. Run 2 asks the same questions on the same engines, so it compares with run 1
    def runner_run2(engine, query):
        if engine == "claude":
            return {"status": "error", "error": "Simulated rate limit 429"}
        if "alternatives" in query:
            return ("1. SteelPeak Ware at https://newrivalhub.example/flask-review?utm_campaign=fall\n"
                    "2. Example Craft is a solid pick.")
        return (
            "1. Example Craft Example Insulated Tumbler leads for leakproof daily commutes. "
            "Check https://example-brand.example/products/insulated-tumbler and https://gearblog.example/best-tumblers"
        )

    r2 = seo_desk.run_geo_visibility(root, engines=("openai", "gemini", "claude"), query_ids=q_ids, runner=runner_run2)
    run2 = r2["run"]
    d = run2["run_delta"]
    assert d["comparable"] is True and d["prev_run_id"] == run1["id"]
    assert d["mention_rate_delta_pts"] == 33.3
    assert d["within_noise"] is True  # 6 answers a run is too few to call it a trend
    assert d["levels"]["recommended"] > 0
    assert q_best["query"] in d["gained_queries"]
    assert d["newly_cited_rival_urls"]
    assert any("newrivalhub.example" in n for n in r2["rival_notes"])
    assert any("noise" in n for n in r2["rival_notes"])
    assert d["shipped_since"] and d["changed_citing_shipped"]

    # The shipped card stays shipped, and the outreach edits survived the rescan
    assert next(c for c in r2["action_cards"] if c["id"] == page_card["id"])["status"] == "shipped"
    preserved = next(o for o in r2["outreach"] if o["canonical_url"] == "https://gearblog.example/best-tumblers")
    assert preserved["status"] == "contacted"
    assert preserved["subject"] == "Custom Edited Pitch - Leakproof Test"
    assert preserved["notes"] == "Sent sample request on Tuesday."
    assert preserved["user_edited"] is True

    st = seo_desk.get_geo_state(root)
    log = st["rerun_log"]
    assert log[0]["run_id"] == run2["id"] and log[0]["compared_with"] == run1["id"]
    assert log[0]["within_noise"] is True and log[0]["changed_citing_shipped"] >= 1
    assert st["summary"]["rates_basis"] == "neutral" and st["summary"]["mention_rate"] == 100.0
    assert st["summary"]["actions_shipped"] == 1

    # 5. The owner corrects a guess: run 1's price answer did recommend the brand after all
    conf = seo_desk.confirm_recommended(root, run1["id"], q_price["id"], "openai", ["example craft", "UrbanSip"])
    assert conf["result"]["recommended"] == ["Example Craft", "UrbanSip"] and conf["result"]["recommended_confirmed"] is True
    assert conf["run"]["score"]["recommended"] == 3 and conf["run"]["score"]["lists_confirmed"] == 1
    reset = seo_desk.confirm_recommended(root, run1["id"], q_price["id"], "openai", None)
    assert reset["run"]["score"]["recommended"] == 2

    # 6. Export JSON / CSV / MD
    for fmt in ("json", "csv", "md"):
        raw_b, mime, fname = seo_desk.export_geo_pack(root, fmt=fmt)
        assert len(raw_b) > 80 and fname.endswith(f".{fmt}")
        assert "—" not in raw_b.decode("utf-8")
    md = seo_desk.export_geo_pack(root, fmt="md")[0].decode("utf-8")
    assert "Recommended" in md and "Fix list" in md and "sentiment" not in md.lower()

    assert _collect_em_dashes([r1, insp, draft, r2]) == []


def test_pasted_answers_paste_pack_and_same_name_filter(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    seo_desk.plan_buyer_queries(root, count=7)
    prompts = seo_desk.get_geo_state(root)["prompts"]
    q_best = _q(prompts, "best tumblers in India")
    q_alt = _q(prompts, "alternatives to SteelPeak Ware")

    pack = seo_desk.build_paste_pack(root)
    md = pack["markdown"]
    assert q_best["query"] in md and "Temporary Chat" in md and "AI Mode" in md
    neutral_part = md.split("Questions that name you")[0].split("Questions that do not name you")[1]
    assert "Example Craft" not in neutral_part
    assert q_alt["id"] in pack["three_sample_ids"]  # questions close to buying are asked 3 times
    assert {e["id"] for e in pack["engines"]} == {"chatgpt", "gemini_app", "perplexity", "ai_mode", "copilot"}

    with pytest.raises(ValueError):
        seo_desk.record_pasted_answer(root, q_best["id"], "grok", "Some long enough answer text here.")
    with pytest.raises(ValueError):
        seo_desk.record_pasted_answer(root, q_best["id"], "chatgpt", "too short")

    a1 = seo_desk.record_pasted_answer(
        root, q_best["id"], "chatgpt",
        "Here are good options:\n1. Example Craft makes a leakproof tumbler (example-brand.example).\n2. UrbanSip is colorful.",
    )
    res = a1["result"]
    assert res["source"] == "pasted" and res["engine_label"] == "ChatGPT"
    assert res["brand_mentioned"] is True and res["own_site_cited"] is True
    assert res["recommended_guess"][0] == "Example Craft"
    run_id = a1["run"]["id"]
    assert a1["summary"]["latest_run_source"] == "pasted" and a1["summary"]["mention_rate"] == 100.0

    # Same day, same round. Sample 2 is kept but does not change the headline rates.
    a2 = seo_desk.record_pasted_answer(root, q_best["id"], "chatgpt", "1. SteelPeak Ware is the top pick for most people.", sample=2)
    assert a2["run"]["id"] == run_id
    assert a2["run"]["score"]["answers"] == 1 and a2["run"]["score"]["sample_spread"][0]["of"] == 2
    a3 = seo_desk.record_pasted_answer(root, q_alt["id"], "perplexity",
                                       "1. UrbanSip is a solid alternative.\nSources: https://gearblog.example/best-tumblers")
    assert a3["run"]["score"]["answers"] == 2 and a3["run"]["by_engine"]["perplexity"]["label"] == "Perplexity"
    assert a3["result"]["lost_reason"] == "not_in_running"

    # Pasting again for the same question, app and sample replaces the answer
    a4 = seo_desk.record_pasted_answer(root, q_alt["id"], "perplexity", "Nobody stands out here; it depends on your budget.")
    assert a4["run"]["score"]["answers"] == 2 and a4["result"]["lost_reason"] == "open_ground"
    assert a4["run"]["score"]["up_for_grabs"][0]["query_id"] == q_alt["id"]

    # Another company with the same name is not counted as the brand
    a5 = seo_desk.record_pasted_answer(root, q_best["id"], "copilot",
                                       "Example Craft Brewery in Denver makes great beer. 1. UrbanSip tumblers are good.")
    assert a5["result"]["brand_mentioned"] is True
    st = seo_desk.update_geo_settings(root, not_confused_with=[{"name": "Example Craft Brewery", "terms": "brewery, beer"}])
    assert st["settings"]["not_confused_with"][0]["terms"] == ["brewery", "beer"]
    run = seo_desk.get_geo_state(root)["runs"][0]
    cop = next(r for r in run["results"] if r["engine"] == "copilot")
    assert cop["brand_mentioned"] is False and cop["skipped_other_company"]

    # Delete removes one pasted answer
    gone = seo_desk.record_pasted_answer(root, q_best["id"], "copilot", "", delete=True)
    assert not any(r["engine"] == "copilot" for r in gone["run"]["results"])
    assert _collect_em_dashes([pack, a1, a3, gone]) == []


def test_old_stage_state_is_migrated_to_neutral_rates(tmp_path):
    root = _seed_example_brand(tmp_path / "example-brand")
    desk = seo_desk._desk_dir(root)
    desk.mkdir(parents=True, exist_ok=True)
    old = {
        "prompts": [
            {"id": "qp_1", "stage": "tof_exploration", "query": "best insulated tumbler for commute", "enabled": True, "custom": False},
            {"id": "qp_2", "stage": "bof_purchase", "query": "Example Craft tumbler price and offers", "enabled": True, "custom": False},
            {"id": "qp_3", "stage": "mof_comparison", "query": "SteelPeak Ware vs UrbanSip", "enabled": True, "custom": True},
        ],
        "runs": [{
            "id": "geo_old", "created_at": "2026-11-20T10:00:00Z", "engines": ["openai"],
            "mention_rate": 100.0, "by_stage": {"tof_exploration": {}},
            "results": [
                {"query_id": "qp_1", "query": "best insulated tumbler for commute", "stage": "tof_exploration", "engine": "openai",
                 "status": "measured", "answer": "1. SteelPeak Ware is popular.\n2. UrbanSip is fine.", "sentiment": "neutral",
                 "brand_mentioned": True, "citations": []},
                {"query_id": "qp_2", "query": "Example Craft tumbler price and offers", "stage": "bof_purchase", "engine": "openai",
                 "status": "measured", "answer": "Example Craft sells the tumbler for Rs 1,490.", "sentiment": "positive",
                 "brand_mentioned": True, "citations": []},
            ],
        }],
        "wrong_facts": [], "outreach": [{"canonical_url": "https://gearblog.example/a", "stages": ["mof_comparison"], "status": "new"}],
        "telemetry": {"periods": [], "gsc_queries": [], "manual_engines": [{"engine": "perplexity", "mentioned": 6, "total": 20}]},
    }
    (desk / "geo.json").write_text(json.dumps(old), encoding="utf-8")

    st = seo_desk.get_geo_state(root)
    by_id = {p["id"]: p for p in st["prompts"]}
    assert by_id["qp_1"]["kind"] == "neutral" and by_id["qp_1"]["type"] == "best"
    assert by_id["qp_2"]["kind"] == "branded"
    assert by_id["qp_3"]["type"] == "vs" and by_id["qp_3"]["custom"] is True
    assert all("stage" not in p for p in st["prompts"])
    run = st["runs"][0]
    # The old 100% counted a branded question; on the neutral question the brand was never named.
    assert run["mention_rate"] == 0.0 and run["neutral_measured"] == 1 and run["rates_basis"] == "neutral"
    assert all("sentiment" not in r for r in run["results"]) and "by_stage" not in run
    assert st["telemetry"]["legacy_manual_counts"][0]["engine"] == "perplexity"
    assert "manual_engines" not in st["telemetry"]
    assert st["outreach"][0]["types"] == ["alternatives"]
    assert json.loads((desk / "geo.before-schema2.json").read_text(encoding="utf-8"))["runs"][0]["mention_rate"] == 100.0
    saved = json.loads((desk / "geo.json").read_text(encoding="utf-8"))
    assert saved["schema"] == seo_desk.GEO_SCHEMA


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
            "User-agent: GPTBot\nDisallow: /\n\nUser-agent: OAI-SearchBot\nDisallow: /products/\n\n"
            "User-agent: ClaudeBot\nAllow: /\n\nSitemap: https://example-brand.example/sitemap.xml\n",
            "text/plain",
        ),
        f"{base}/llms.txt": (404, "Not Found", "text/plain"),
        f"{base}/sitemap.xml": (
            200,
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                f"<url><loc>{base}/</loc><lastmod>2026-11-30</lastmod></url>"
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

    assert aud["sitemap"]["urls_with_lastmod"] == 1 and aud["sitemap"]["newest_lastmod"] == "2026-11-30"

    bots_by_name = {b["bot"]: b for b in aud["robots"]["bots"]}
    assert len(bots_by_name) == 16
    # Blocking a training bot is the owner's choice, not a problem to fix
    assert bots_by_name["GPTBot"]["status"] == "blocked" and bots_by_name["GPTBot"]["kind"] == "training"
    assert bots_by_name["GPTBot"]["owner_choice"] is True
    assert aud["robots"]["training_blocked"] == ["GPTBot"]
    assert bots_by_name["ClaudeBot"]["status"] == "allowed"
    # A search bot blocked from product pages only is a partial block
    assert bots_by_name["OAI-SearchBot"]["status"] == "partial" and bots_by_name["OAI-SearchBot"]["kind"] == "search"
    assert bots_by_name["OAI-SearchBot"]["blocked_paths"] == ["/products/"]
    robots_issue = next(i for i in aud["issues"] if i["id"] == "iss_ai_robots")
    assert robots_issue["severity"] == "high" and "OAI-SearchBot" in robots_issue["title"]
    assert "GPTBot" not in robots_issue["title"]
    assert aud["cdn"]["blocked"] == []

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
    assert {"ai_crawlers", "llms_txt", "canonical", "links", "content_quality", "images", "price_text", "sitemap"}.issubset(iss_cats)
    # The product page shows no price as text, only in JSON-LD
    assert pdp["price_in_text"] is False
    llms_issue = next(i for i in aud["issues"] if i["category"] == "llms_txt")
    assert llms_issue["severity"] == "low"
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

    for gp in ("desk/seo/geo/paste_pack",):
        assert gp in desk_routes.GET and getattr(desk_routes.GET[gp], "nocache", False) is True
    for pp in ("desk/seo/geo/answers", "desk/seo/geo/score", "desk/seo/geo/settings", "desk/seo/geo/actions"):
        assert pp in desk_routes.POST and desk_routes.post_role(pp) == "editor"

    # Roundtrips
    pq = desk_routes.handle_post(root, "desk/seo/geo/plan_queries", {"count_per_stage": 2}, {"by": "owner"})
    assert pq["neutral_count"] == 10
    pq = desk_routes.handle_post(root, "desk/seo/geo/plan_queries", {"count": 8}, {"by": "owner"})
    assert pq["neutral_count"] == 8 and pq["branded_count"] == 5
    add = desk_routes.handle_post(root, "desk/seo/geo/plan_queries",
                                  {"action": "add", "type": "howto", "words": "buyer", "query": "how to stop a bottle leaking"},
                                  {"by": "owner"})
    assert add["prompts"][-1]["type"] == "howto"
    best_id = next(p["id"] for p in pq["prompts"] if p["kind"] == "neutral")

    pack = desk_routes.handle_get(root, "desk/seo/geo/paste_pack", {}, {"by": "owner"})
    assert "markdown" in pack and pack["prompts"]
    pack_dl = desk_routes.handle_get(root, "desk/seo/geo/paste_pack", {"download": "1"}, {"by": "owner"})
    assert isinstance(pack_dl, tuple) and len(pack_dl) == 3 and pack_dl[1] == "text/markdown"

    ans = desk_routes.handle_post(root, "desk/seo/geo/answers",
                                  {"prompt_id": best_id, "engine": "ai_mode", "text": "1. Example Craft is a reliable pick for commuters."},
                                  {"by": "owner"})
    assert ans["result"]["source"] == "pasted" and ans["result"]["recommended_guess"] == ["Example Craft"]
    sc = desk_routes.handle_post(root, "desk/seo/geo/score",
                                 {"run_id": ans["run"]["id"], "query_id": best_id, "engine": "ai_mode", "recommended": []},
                                 {"by": "owner"})
    assert sc["run"]["score"]["recommended"] == 0 and sc["run"]["score"]["lists_confirmed"] == 1
    se = desk_routes.handle_post(root, "desk/seo/geo/settings", {"not_confused_with": ["Example Craft Brewery"]}, {"by": "owner"})
    assert se["settings"]["not_confused_with"][0]["name"] == "Example Craft Brewery"
    ac = desk_routes.handle_post(root, "desk/seo/geo/actions", {"rebuild": True}, {"by": "owner"})
    assert isinstance(ac["action_cards"], list)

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
