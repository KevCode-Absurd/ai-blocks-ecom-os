"""Cross-desk summary, copilot context and Phase 8 signals (the coherence check itself: test_coherence_v2.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.console import copilot
from core.engine import brand_brain, coherence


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
            "currency": "INR",
            "market": "india_prepaid",
            "category": "home kitchenware",
        },
        "catalog": {"hero_skus": ["Example Insulated Tumbler"]},
        "creative": {
            "voice": "Candid, practical, grounded",
            "banned_claims": ["unbreakable", "miracle insulation"],
        },
    }), encoding="utf-8")

    files = {
        "README.md": "# Example Craft Brand Brain\n\n> Last updated: 2026-12-01\n",
        "brand-guidelines.md": (
            "# Brand Guidelines: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Brand Overview\n\n"
            "- **Website**: https://example-brand.example\n"
            "- **Category**: Home kitchenware\n\n"
            "## Brand Voice & Tone\n\n"
            "- **Personality**: Candid, grounded\n\n"
            "### Voice Don'ts\n"
            "- Never claim unbreakable\n\n"
            "## Visual Identity\n\n"
            "### Color Palette\n"
            "| Color | Hex | Role |\n"
            "|-------|-----|------|\n"
            "| Cobalt Ink | #2541B2 | Primary accent |\n\n"
            "## Unique Selling Propositions\n\n"
            "1. Leakproof silicone gasket built for laptop bags\n"
            "2. Keeps water cold 18 hours\n\n"
            "## Brand Guardrails\n\n"
            "- **Never say**: unbreakable or miracle insulation\n"
        ),
        "products-and-positioning.md": (
            "# Products & Positioning: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Pricing Summary\n\n"
            "| Metric | Value |\n"
            "|--------|-------|\n"
            "| Hero product | Example Insulated Tumbler |\n\n"
            "## Product Catalog\n\n"
            "### Example Insulated Tumbler\n"
            "- **Price**: Rs 2,500\n"
            "- **URL**: https://example-brand.example/products/insulated-tumbler\n"
            "- **What it is**: 500ml stainless leakproof travel tumbler.\n"
            "- **Key features**: 18h cold hold, leakproof gasket\n"
            "- **Who buys it**: Working professionals\n"
            "- **Core benefit**: Zero laptop bag spills\n"
        ),
        "customer-avatars.md": (
            "# Customer Avatars: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            '## Avatar 1: "The Daily Commuter"\n'
            "*Represents approximately 70% of the customer base | Emotional intensity: high*\n\n"
            "### Grounded In\n"
            '- "Survived my subway bag commute without a single leak." (Dev P, verified review)\n'
            '- "Ice stays solid all workday." (Neha T, verified review)\n\n'
            "### Why They Buy This Product\n"
            "- **Primary pain point**: Travel mugs leak onto laptops\n"
            "- **Emotional driver**: Spill-free commute\n\n"
            "### What Almost Stops Them\n"
            "| Objection | What overcomes it |\n"
            "|-----------|------------------|\n"
            '| "Will the lid leak sideways?" | Leakproof silicone lock with 30-day return guarantee |\n'
        ),
        "competitors.md": "# Competitors: Example Craft\n\n## Differentiation Summary\n\n1. Leakproof silicone seal\n",
        "brain.md": (
            "# Example Craft Brain\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## About This Brand\n\nInsulated drinkware brand.\n\n"
            "## Brand Diagnosis\n\n"
            "Example Craft wins on leakproof bag-toss proof for daily commuters.\n\n"
            "- **Market awareness level**: Problem Aware\n"
            "- **Highest-intensity persona**: The Daily Commuter (70%, high)\n"
            "- **Biggest opportunity**: Pair leakproof demos with matching hero LP proof\n\n"
            "## What We Know Works\n\n"
            "- Leakproof commuter proof demos.\n"
        ),
        "recent-changes.md": (
            "# Recent Changes: Example Craft\n\n"
            "> Last updated: 2026-12-01\n\n"
            "## Change Log\n\n"
            "| Date | Type | Description |\n"
            "|------|------|-------------|\n"
            "| 2026-12-01 | Setup | Initialized Brand Brain |\n"
        ),
        "winning-ads.md": (
            "# Winning Ads: Example Craft\n\n"
            "## Ad 1: Leakproof Commuter Test\n\n"
            "- **Format**: UGC Video\n"
            '- **Hook / Headline**: "No more spilled coffee on your laptop"\n'
            "- **Visual**: Laptop bag toss\n"
            "- **Why it worked**: Answers sideways leak objection in 3 seconds\n"
        ),
        ".claude/CLAUDE.md": "# Instructions\n\nZero em dashes.\n",
    }
    for name, txt in files.items():
        brand_brain.write_file(root, name, txt, log_change=False)
    return root


# ------------------------------------------------------------------ Account Audit, Resolution & Event Bus

# ------------------------------------------------------------------ Copilot & Routes Integration

def test_cross_desk_summary_unconnected_google_and_packs(tmp_path: Path):
    root = _seed_example_brand(tmp_path / "example-brand")
    summary = coherence.cross_desk_summary(root)
    assert "google_ads" in summary
    ga = summary["google_ads"]
    assert ga["status"] == "not_connected"
    assert ga["has_google_ads"] is False
    assert ga["has_ga4"] is False
    assert ga["keywords_count"] == 0
    assert ga["negatives_count"] == 0
    assert ga["gates_total"] == 5
    assert summary["creative_google_packs"] == 0
    assert summary["creative_desk"]["creative_google_packs"] == 0

    assert summary["coherence"]["audited"] is False and summary["coherence"]["overall_score"] is None
    assert _collect_em_dashes([summary]) == []


def test_copilot_overall_brand_and_google_ads_truth_gate(tmp_path: Path):
    import duckdb
    import pandas as pd

    root = _seed_example_brand(tmp_path / "example-brand")
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS safe")
        md = pd.DataFrame([{
            "date": "2026-11-28", "level": "account", "spend": 1000.0,
            "impressions": 40000, "reach": 30000, "clicks": 800, "link_clicks": 600,
            "purchases": 2.0, "purchase_value": 4000.0, "lpv": 500,
            "add_to_cart": 60, "initiate_checkout": 20, "is_promo_day": False,
            "attribution_setting": "7d_click_1d_view",
        }])
        ol = pd.DataFrame([{
            "order_id": "ord_1", "line_id": "ord_1-1", "order_date": "2026-11-28",
            "order_ts": pd.Timestamp("2026-11-28"), "quantity": 1, "price": 5000.0,
            "discount": 0.0, "net_revenue": 5000.0, "gross_sales": 5000.0,
            "returned": False, "refund": 0.0, "cogs": 2000.0, "unit_cogs": 2000.0,
            "product_gp": 3000.0, "order_costs": 0.0, "returns_loss": 0.0,
            "gross_profit": 3000.0, "margin_mode": "POAS_EXACT",
            "is_promo_day": False, "shipping_cost": 0.0, "fee": 0.0,
            "customer_key": "cust-1", "status": "completed",
            "product_group": "Drinkware", "utm_source": "facebook", "utm_medium": "paid",
        }])
        con.register("md", md)
        con.register("ol", ol)
        con.execute("CREATE TABLE main.meta_daily_insights AS SELECT * FROM md")
        con.execute("CREATE TABLE main.orders_enriched AS SELECT * FROM ol")
        con.execute("""
            CREATE TABLE safe.orders_daily AS
            SELECT CAST(order_date AS DATE) AS date,
                   count(*)::BIGINT AS orders,
                   sum(price)::DOUBLE AS revenue,
                   sum(net_revenue)::DOUBLE AS net_revenue,
                   sum(gross_sales)::DOUBLE AS gross_sales,
                   sum(cogs)::DOUBLE AS cogs,
                   sum(price - cogs)::DOUBLE AS gross_profit
            FROM ol
            GROUP BY order_date
        """)
    finally:
        con.close()

    ctx = copilot._build_stack_context(root, "How are Overall Brand and Google Ads doing?")
    os_sum = ctx["ecom_os_summary"]
    assert "overall_brand" in os_sum
    ob = os_sum["overall_brand"]
    assert ob["store_revenue"] == pytest.approx(5000.0)
    assert ob["total_ad_spend"] == pytest.approx(1000.0)
    assert ob["blended_mer"] == pytest.approx(5.0)
    assert ob["blended_poas"] == pytest.approx(3.0)
    assert ob["google_state"] == "not_connected"

    ga = os_sum["google_ads"]
    assert ga["status"] == "not_connected"
    assert ga["ga4_search_sessions"] is None

    # Viewer/nomoney scrub omits blended_poas
    ctx_nomoney = copilot._build_stack_context(root, "How is Overall Brand doing?", nomoney=True)
    assert "blended_poas" not in ctx_nomoney["ecom_os_summary"]["overall_brand"]

    # GA4-only state surfaces verified GA4 search sessions without inventing Google Ads spend/ROAS
    ga4_dir = root / "inputs" / "ga4"
    ga4_dir.mkdir(parents=True, exist_ok=True)
    (ga4_dir / "traffic_daily.csv").write_text(
        "date,channel,source,medium,source_medium,sessions,engaged_sessions,add_to_carts,checkouts,purchases,revenue\n"
        "2026-11-28,Organic Search,google,organic,google / organic,420,310,40,18,6,15000\n",
        encoding="utf-8",
    )
    ctx_ga4 = copilot._build_stack_context(root, "What does GA4 Search show for Google?")
    assert ctx_ga4["ecom_os_summary"]["google_ads"]["status"] == "ga4_only"
    assert ctx_ga4["ecom_os_summary"]["google_ads"]["has_ga4"] is True
    assert ctx_ga4["ecom_os_summary"]["google_ads"]["ga4_search_sessions"] == 420
    assert ctx_ga4["ecom_os_summary"]["overall_brand"]["google_state"] == "ga4_only"

    sys_prompt = copilot._build_system_prompt(ctx_ga4)
    for expected in (
        "overall_brand",
        "google_ads",
        "not_connected",
        "ga4_only",
        "#google-overview",
        "#google-keywords",
        "#google-audit",
        "#creative-google",
        "brand-overview",
    ):
        assert expected in sys_prompt
    assert _collect_em_dashes([ctx["ecom_os_summary"], ctx_nomoney["ecom_os_summary"], ctx_ga4["ecom_os_summary"], sys_prompt]) == []


# ------------------------------------------------------------------ Phase 8 signals (T8.7)

def _seed_phase8_outputs(root: Path, *, crawled_at: str = "2026-11-25T10:00:00") -> None:
    """Saved store page copy with a built ladder, Creative Desk copy-check receipts and a test log."""
    snap = root / "outputs" / "landing_desk" / "site_snapshots" / "snap_20261125"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text(json.dumps({
        "snapshot_id": "snap_20261125",
        "store_url": "https://example-brand.example",
        "domain": "example-brand.example",
        "crawled_at": crawled_at,
        "pages_count": 3,
        "pages": [{"page_key": "homepage"}, {"page_key": "collection"}, {"page_key": "pdp"}],
    }), encoding="utf-8")
    (snap / "evolution_homepage.json").write_text(json.dumps({
        "page_key": "homepage",
        "stage_1_quick_wins": [{"id": "s1_a"}, {"id": "s1_b"}],
        "stage_2_section_additions": [{"id": "s2_a"}],
        "stage_3_structural_tests": [{"id": "s3_a"}],
        "tweaks": [
            {"id": "s1_a", "stage": 1, "grounding_score": 100},
            {"id": "s1_b", "stage": 1, "grounding_score": 92},
            {"id": "s2_a", "stage": 2, "grounding_score": 100},
        ],
    }), encoding="utf-8")
    cd = root / "outputs" / "creative_desk"
    cd.mkdir(parents=True, exist_ok=True)
    (cd / "static_studio.json").write_text(json.dumps({
        "batches": [{"id": "b1", "items": [
            {"id": "i1", "grounding_receipt": {"passed": True, "score": 100}},
            {"id": "i2", "grounding_receipt": {"passed": False, "score": 82}},
        ]}],
        "items": [],
    }), encoding="utf-8")


def test_phase8_signals_in_cross_desk_summary(tmp_path: Path):
    from core.engine import experiment_log

    root = _seed_example_brand(tmp_path / "example-brand")
    _seed_phase8_outputs(root, crawled_at=coherence._now_iso())
    run = experiment_log.create_experiment(root, {
        "title": "Homepage hero quick win", "hypothesis": "A proof line under the hero lifts add to cart",
        "desk": "landing_cro", "mutation_axis": "section_layout", "status": "running",
    })["experiment"]
    experiment_log.record_verdict(root, run["id"], {"status": "won", "lift_pct": 12, "learnings": "Proof line helped"})

    summary = coherence.cross_desk_summary(root)
    for key in ("grounding", "site_cro", "experiment_log", "signals"):
        assert key in summary

    g = summary["grounding"]
    assert g["brand_brain_files"] >= 1 and g["corpus_present"] is True
    assert g["lint_checked"] == 5 and g["lint_passed"] == 3 and g["lint_pass_rate_pct"] == 60.0
    assert 0 <= g["score"] <= 100 and g["grade"] in ("strong", "good", "needs_work", "incomplete")
    assert g["fix_hash"] == "#creative-static"    # under 80% of saved copy passed the copy check

    sc = summary["site_cro"]
    assert sc["snapshots_count"] == 1 and sc["latest_snapshot_id"] == "snap_20261125"
    assert sc["latest_age_days"] == 0 and sc["pages_captured"] == 3
    assert sc["ladder_built"] is True and sc["ladder_pages"] == ["homepage"]
    assert sc["stage_counts"] == {"stage_1": 2, "stage_2": 1, "stage_3": 1}
    assert sc["landing_tests_won"] == 1 and sc["ladder_stage"] == 2
    assert sc["ladder_stage_label"] == "Stage 2: new sections"

    xl = summary["experiment_log"]
    assert xl["total"] == 1 and xl["won"] == 1 and xl["decided_count"] == 1
    assert xl["days_since_last_verdict"] == 0 and xl["stale_running"] == 0
    assert xl["winners_without_follow_up"] == 1 and "follow-up" in xl["next_step"]

    assert [r["id"] for r in summary["signals"]] == ["grounding", "site_cro", "experiment_log", "retention"]
    assert all(r["fix_hash"].startswith("#") and r["next_step"] for r in summary["signals"])
    assert _collect_em_dashes(summary) == []


def test_phase8_signals_are_read_only_on_an_empty_brand(tmp_path: Path):
    root = tmp_path / "empty-brand"
    root.mkdir()
    sig = coherence.phase8_signals(root)
    assert sig["grounding"]["score"] == 0 and sig["grounding"]["corpus_present"] is False
    assert sig["grounding"]["lint_pass_rate_pct"] is None
    assert sig["site_cro"]["snapshots_count"] == 0 and sig["site_cro"]["ladder_stage"] == 0
    assert sig["experiment_log"]["total"] == 0 and sig["experiment_log"]["score"] == 0
    assert list(root.iterdir()) == []                 # nothing written, no folder created


def test_phase8_stale_snapshot_and_stale_running_test(tmp_path: Path):
    from core.engine import experiment_log

    root = _seed_example_brand(tmp_path / "example-brand")
    _seed_phase8_outputs(root, crawled_at="2026-01-01T09:00:00")
    run = experiment_log.create_experiment(root, {
        "title": "Old PDP test", "hypothesis": "Shorter PDP copy lifts add to cart",
        "desk": "landing_cro", "mutation_axis": "body_copy", "status": "running",
    })["experiment"]
    store = root / "outputs" / "desk" / "recursive_experiments.json"
    data = json.loads(store.read_text(encoding="utf-8"))
    for e in data["experiments"]:
        if e["id"] == run["id"]:
            e["created_at"] = e["updated_at"] = "2026-01-02T09:00:00"
    store.write_text(json.dumps(data), encoding="utf-8")

    sig = coherence.phase8_signals(root)
    sc = sig["site_cro"]
    assert sc["latest_age_days"] > coherence.SNAPSHOT_FRESH_DAYS and "days old" in sc["next_step"]
    assert sc["ladder_stage"] == 1 and sc["landing_tests_running"] == 1
    xl = sig["experiment_log"]
    assert xl["stale_running"] == 1 and "more than" in xl["next_step"]
    assert xl["score"] < 85


# ------------------------------------------------------------------ Retention signal (PRD-08)

def test_retention_signal_empty_brand_is_read_only(tmp_path: Path):
    root = tmp_path / "brand-r"
    root.mkdir()
    sig = coherence.retention_signal(root)
    assert sig["id"] == "retention" and sig["score"] == 0 and sig["fix_hash"] == "#ret-overview"
    assert not (root / "outputs").exists()


def test_retention_signal_flags_offer_the_brand_does_not_make(tmp_path: Path):
    import json as _json

    root = tmp_path / "brand-r"
    (root / "brand_brain").mkdir(parents=True)
    (root / "brand_brain" / "offers.md").write_text("Our launch offer: 10% off your first order.", encoding="utf-8")
    base = root / "outputs" / "retention_desk"
    (base / "flows").mkdir(parents=True)
    (base / "emails").mkdir(parents=True)
    (base / "platform").mkdir(parents=True)
    (base / "platform" / "klaviyo_snapshot.json").write_text(_json.dumps(
        {"flows": [{"name": "Welcome Series", "status": "live"}, {"name": "Checkout Abandonment", "status": "draft"}]}),
        encoding="utf-8")
    (base / "flows" / "f1.json").write_text(_json.dumps({"id": "f1", "kind": "flow", "flow_key": "abandoned_checkout"}),
                                             encoding="utf-8")
    (base / "emails" / "e1.json").write_text(_json.dumps(
        {"id": "e1", "kind": "email", "subject": "Take 30% off today", "modules": [{"type": "text", "body": "Hi"}]}),
        encoding="utf-8")
    (base / "emails" / "e2.json").write_text(_json.dumps(
        {"id": "e2", "kind": "email", "subject": "Your 10% off is waiting", "modules": []}), encoding="utf-8")
    sig = coherence.retention_signal(root)
    by_key = {r["flow_key"]: r["status"] for r in sig["core_flows"]}
    assert by_key == {"welcome": "live", "abandoned_checkout": "draft", "post_purchase_education": "missing"}
    assert [f["id"] for f in sig["offer_flags"]] == ["e1"] and sig["offer_flags"][0]["discounts_not_found"] == [30]
    assert sig["fix_hash"] == "#ret-email" and 0 < sig["score"] < 100
    assert "\u2014" not in _json.dumps(sig)
