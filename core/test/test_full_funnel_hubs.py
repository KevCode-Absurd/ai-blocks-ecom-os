"""Regression tests for PRD-18: Full-Funnel Restoration, Zero-Overlap Hubs & Visual Guide."""

from __future__ import annotations

import re
from pathlib import Path

from core.console import guide

REPO = Path(__file__).resolve().parents[2]
UI_DIR = REPO / "core" / "console" / "ui"
SCREENS_DIR = UI_DIR / "screens"
SHOTS_DIR = REPO / "core" / "sim" / "static" / "guide-shots"

REQUIRED_FULL_FUNNEL_SCREENS = (
    # Creative Studio (Video, Influencers, Google Copy)
    "creative_video.js",
    "creative_influencers.js",
    "creative_google.js",
    # SEO & AEO/GEO
    "seo_geo.js",
    "seo_audit.js",
    "seo_content.js",
    # Landing Pages, CRO & Speed
    "lp_builder.js",
    "lp_cro.js",
    "lp_speed.js",
    # Retention
    "ret_email.js",
    "ret_flows.js",
    "ret_messages.js",
    # Google Ads
    "google_keywords.js",
    "google_audit.js",
    # Meta Ads Full Suite
    "launch.js",
    "plan.js",
    "playbooks.js",
    "pacing.js",
    "budget.js",
    "goals.js",
    "analysis.js",
    "ads.js",
    "valuerules.js",
    "capi.js",
    "signals.js",
    "history.js",
    # Finance, Stock & Operations
    "founder.js",
    "founder_stock.js",
    "stock.js",
    "inputs.js",
    "shipping.js",
    # Intelligence & Testing
    "coherence.js",
    "memory.js",
    "lessons.js",
    "learn.js",
    "experiment_log.js",
    "experiments.js",
    "lift.js",
    # Control Plane, Agent & Agency CRM
    "sources.js",
    "data.js",
    "rules.js",
    "log.js",
    "traces.js",
    "agent.js",
    "approvals.js",
    "setup.js",
    "access.js",
    "crm_common.js",
    "crm_call.js",
    "crm_today.js",
    "crm_pipeline.js",
    "crm_calls.js",
    "crm_reps.js",
    "crm_learning.js",
    "crm_contracts.js",
    "crm_onboarding.js",
    # Interactive Visual Guide
    "guide_hub.js",
)


def test_all_restored_full_funnel_screens_exist_on_disk():
    missing = [name for name in REQUIRED_FULL_FUNNEL_SCREENS if not (SCREENS_DIR / name).is_file()]
    assert missing == [], f"Missing restored screens: {missing}"


def test_hubs_manifest_assets_exist_and_zero_duplicate_tab_ids():
    hubs_js = (UI_DIR / "hubs.js").read_text(encoding="utf-8")
    # Every js/css/dep path in ASSETS exists under core/console/ui/
    asset_paths = re.findall(r'"(screens/[a-z0-9_]+\.(?:js|css))"', hubs_js)
    assert len(asset_paths) >= 90
    missing = sorted({p for p in asset_paths if not (UI_DIR / p).is_file()})
    assert missing == [], f"hubs.js references missing asset files: {missing}"

    # Zero overlap: every leaf screen id inside HUBS appears once
    hubs_block = hubs_js.split("const HUBS = [", 1)[1].split("/* ---", 1)[0]
    leaf_ids = re.findall(r'\{\s*id:\s*"([a-z0-9-]+)",\s*label:[^}]+?hint:', hubs_block)
    assert len(leaf_ids) >= 60
    dupes = sorted({x for x in leaf_ids if leaf_ids.count(x) > 1})
    assert dupes == [], f"Overlapping Hub tab IDs found: {dupes}"

    # No standalone Meta Ops screen; sidebar stays focused and zero-overlap
    lib_js = (UI_DIR / "lib.js").read_text(encoding="utf-8")
    order_block = lib_js.split("const ORDER = [", 1)[1].split("];", 1)[0]
    order_ids = re.findall(r'"([^"]+)"', order_block)
    assert len(order_ids) == len(set(order_ids))
    assert "seo-geo" in order_ids
    assert "lp-builder" in order_ids
    assert "creative-static" in order_ids
    assert "guide" in order_ids
    assert "meta-ops" not in order_ids


def test_interactive_guide_screenshots_and_calculator_present():
    expected_shots = [
        "brand-overview.webp",
        "brand-overview-dark.webp",
        "meta-ads.webp",
        "meta-ads-dark.webp",
        "creative-video.webp",
        "creative-video-dark.webp",
        "seo-geo.webp",
        "seo-geo-dark.webp",
        "lp-builder.webp",
        "lp-builder-dark.webp",
        "retention.webp",
        "retention-dark.webp",
        "profit.webp",
        "profit-dark.webp",
        "simulator.webp",
        "simulator-dark.webp",
        "control-center.webp",
        "control-center-dark.webp",
    ]
    missing = [s for s in expected_shots if not (SHOTS_DIR / s).is_file() or (SHOTS_DIR / s).stat().st_size < 5000]
    assert missing == [], f"Missing or empty guide screenshots: {missing}"

    html = guide.html_page()
    assert 'id="gc-aov"' in html
    assert "/static/guide-shots/creative-video.webp" in html
    assert "/static/guide-shots/seo-geo.webp" in html
    assert "/static/guide-shots/lp-builder.webp" in html

    # Zero Unicode em dashes in all new PRD-18 files
    for rel in (
        "core/console/ui/hubs.js",
        "core/console/ui/hubs.css",
        "core/console/ui/screens/guide_hub.js",
        "core/console/ui/screens/guide_hub.css",
        "docs/prds/18-PRD-FULL-FUNNEL-RESTORATION-AND-UNIFIED-WORKSPACES.md",
    ):
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "\u2014" not in text, f"Unicode em dash found in {rel}"
