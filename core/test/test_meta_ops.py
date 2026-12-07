"""Unit, invariant, RBAC, and dead-link regression tests for the 5-Job Meta Ads Ops Hub."""

from __future__ import annotations

import csv
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest

from core.console import desk_routes
from core.engine import meta_ops


def _seed_meta_ops_brand(tmp_path: Path) -> Path:
    root = tmp_path / "test-brand"
    root.mkdir(parents=True, exist_ok=True)
    (root / "workspace.yaml").write_text(
        "brand_name: Test Brand\ncurrency: INR\ntimezone: Asia/Kolkata\nmarket: IN\nstore_domain: testbrand.example\n",
        encoding="utf-8",
    )
    (root / "inputs").mkdir(parents=True, exist_ok=True)

    # Seed stock.csv with a broken size curve (S, M, L out of stock; XL in stock)
    with (root / "inputs" / "stock.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sku", "name", "on_hand", "incoming"])
        w.writerow(["KURTA-RED-S", "Red Kurta S", 0, 0])
        w.writerow(["KURTA-RED-M", "Red Kurta M", 0, 0])
        w.writerow(["KURTA-RED-L", "Red Kurta L", 0, 0])
        w.writerow(["KURTA-RED-XL", "Red Kurta XL", 14, 0])

    today = date.today()
    yest = today - timedelta(days=1)
    now_iso = datetime.now(timezone.utc).isoformat()
    old_iso = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()

    con = duckdb.connect(str(root / "warehouse.duckdb"))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS raw")
        con.execute("CREATE SCHEMA IF NOT EXISTS safe")

        con.execute("""
            CREATE TABLE raw.meta_campaigns (
                campaign_id VARCHAR, campaign_name VARCHAR, objective VARCHAR,
                status VARCHAR, effective_status VARCHAR, budget_level VARCHAR,
                daily_budget DOUBLE, attribution_setting VARCHAR, stop_time VARCHAR
            )
        """)
        con.execute(
            "INSERT INTO raw.meta_campaigns VALUES "
            "('c1', 'IN_SALES_Broad_DiwaliSALE_2026', 'OUTCOME_SALES', 'ACTIVE', 'ACTIVE', 'CBO', 5000, '7d_click', NULL),"
            "('c2', 'IN_SALES_Broad_Evergreen_2026', 'OUTCOME_SALES', 'ACTIVE', 'ACTIVE', 'CBO', 4000, '7d_click', NULL)"
        )

        con.execute("""
            CREATE TABLE raw.meta_adsets (
                adset_id VARCHAR, adset_name VARCHAR, campaign_id VARCHAR,
                status VARCHAR, effective_status VARCHAR, attribution_setting VARCHAR,
                end_time VARCHAR, detailed_targeting VARCHAR, excluded_custom_audiences VARCHAR,
                geo_countries VARCHAR, placements_mode VARCHAR
            )
        """)
        con.execute(
            "INSERT INTO raw.meta_adsets VALUES "
            "('as1', 'IN_Cold_Broad_01', 'c1', 'ACTIVE', 'ACTIVE', '7d_click', NULL, '[{\"id\":\"1\"}]', '', 'IN', 'manual'),"
            "('as2', 'IN_Cold_Broad_02', 'c2', 'ACTIVE', 'ACTIVE', '7d_click', NULL, '', '[\"buyers_180d\"]', 'IN', 'manual')"
        )

        con.execute("""
            CREATE TABLE raw.meta_ads (
                ad_id VARCHAR, ad_name VARCHAR, adset_id VARCHAR, campaign_id VARCHAR,
                campaign_name VARCHAR, status VARCHAR, effective_status VARCHAR,
                creative_id VARCHAR, created_time VARCHAR
            )
        """)
        con.execute(
            "INSERT INTO raw.meta_ads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?), (?, ?, ?, ?, ?, ?, ?, ?, ?), (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                "ad_new", "IN_NewTest_HookA", "as2", "c2", "IN_SALES_Broad_Evergreen_2026", "ACTIVE", "ACTIVE", "cr1", now_iso,
                "ad_win", "IN_FounderStory_Winner", "as2", "c2", "IN_SALES_Broad_Evergreen_2026", "ACTIVE", "ACTIVE", "cr2", old_iso,
                "ad_bad", "IN_Promo_Copy_OldSale", "as1", "c1", "IN_SALES_Broad_DiwaliSALE_2026", "ACTIVE", "ACTIVE", "cr3", old_iso,
            ],
        )

        con.execute("""
            CREATE TABLE raw.meta_creatives (
                ad_id VARCHAR, creative_id VARCHAR, destination_url VARCHAR, url_tags VARCHAR,
                primary_text VARCHAR, headline VARCHAR, advantage_plus_creative_on VARCHAR,
                effective_object_story_id VARCHAR, format VARCHAR
            )
        """)
        con.execute(
            "INSERT INTO raw.meta_creatives VALUES "
            "('ad_new', 'cr1', 'https://testbrand.example/products/kurta', 'utm_source=meta&utm_content={{ad.id}}', 'Handcrafted daily kurta.', 'Everyday Craft', 'false', 'story_1', 'VIDEO'),"
            "('ad_win', 'cr2', 'https://testbrand.example/products/hero', 'utm_source=meta&utm_content={{ad.id}}', 'Why our founder started crafting heirloom pieces.', 'Founder Story', 'false', 'story_2', 'VIDEO'),"
            "('ad_bad', 'cr3', 'https://wrongdomain.example/', '', 'Shop Summer Clearance 50% off today!', 'Summer Clearance', 'true', 'story_3', 'IMAGE')"
        )

        con.execute("""
            CREATE TABLE main.meta_creatives AS
            SELECT ad_id, creative_id, format, primary_text, headline, destination_url, 'IN_SALES_Broad_Evergreen_2026' AS campaign_name
            FROM raw.meta_creatives
        """)

        con.execute("""
            CREATE TABLE main.sales_calendar (
                event_name VARCHAR, start_date DATE, end_date DATE, discount_pct DOUBLE
            )
        """)
        con.execute(
            "INSERT INTO main.sales_calendar VALUES ('Summer Clearance', ?, ?, 30.0)",
            [(today - timedelta(days=30)).isoformat(), (today - timedelta(days=15)).isoformat()],
        )

        con.execute("""
            CREATE TABLE main.meta_daily_insights (
                date DATE, level VARCHAR, entity_id VARCHAR, entity_name VARCHAR,
                campaign_id VARCHAR, attribution_setting VARCHAR,
                spend DOUBLE, impressions DOUBLE, link_clicks DOUBLE,
                landing_page_views DOUBLE, add_to_cart DOUBLE, initiate_checkout DOUBLE,
                purchases DOUBLE, purchase_value DOUBLE, video_3s_plays DOUBLE
            )
        """)

        # Account & ad daily rows across 35 days
        for i in range(1, 36):
            d_iso = (today - timedelta(days=i)).isoformat()
            is_recent = i <= 7
            # Account level: deliberate drop in last 7 days vs prior 7 days
            acc_spend = 2000.0 if is_recent else 3500.0
            acc_clicks = 180.0 if is_recent else 420.0
            acc_pur = 6.0 if is_recent else 18.0
            acc_rev = 18000.0 if is_recent else 54000.0
            con.execute(
                "INSERT INTO main.meta_daily_insights VALUES (?, 'account', 'acc', 'Test Brand', NULL, '7d_click', ?, 20000, ?, ?, 30, 15, ?, ?, 5000)",
                [d_iso, acc_spend, acc_clicks, acc_clicks, acc_pur, acc_rev],
            )
            # Winner ad
            con.execute(
                "INSERT INTO main.meta_daily_insights VALUES (?, 'ad', 'ad_win', 'IN_FounderStory_Winner', 'c2', '7d_click', 1200, 10000, 220, 190, 20, 10, 4, 14000, 3200)",
                [d_iso],
            )
            # Bad ad (> 72h old, spends >= 2x target CPA with 0 conversions)
            con.execute(
                "INSERT INTO main.meta_daily_insights VALUES (?, 'ad', 'ad_bad', 'IN_Promo_Copy_OldSale', 'c1', '7d_click', 600, 8000, 30, 25, 1, 0, 0, 0, 900)",
                [d_iso],
            )

        # Newly launched ad (only 1 day old, heavy spend, 0 conversions -> MUST be protected by 72h shield!)
        con.execute(
            "INSERT INTO main.meta_daily_insights VALUES (?, 'ad', 'ad_new', 'IN_NewTest_HookA', 'c2', '7d_click', 3500, 15000, 200, 180, 12, 5, 0, 0, 4500)",
            [yest.isoformat()],
        )

        con.execute("""
            CREATE TABLE safe.orders_daily (
                date DATE, orders DOUBLE, revenue DOUBLE, discount DOUBLE, gross_profit DOUBLE
            )
        """)
        for i in range(1, 20):
            d_iso = (today - timedelta(days=i)).isoformat()
            if i <= 7:
                con.execute("INSERT INTO safe.orders_daily VALUES (?, 8, 22000, 1200, 11000)", [d_iso])
            else:
                con.execute("INSERT INTO safe.orders_daily VALUES (?, 20, 60000, 2000, 30000)", [d_iso])
    finally:
        con.close()

    return root


def test_house_rules_roundtrip(tmp_path: Path):
    root = _seed_meta_ops_brand(tmp_path)
    init = meta_ops.get_house_rules(root)
    assert init["rules"]["new_ad_grace_hours"] == 72
    assert init["receipt"]["read_only"] is True

    saved = meta_ops.save_house_rules(
        root,
        {
            "target_cpa": 800,
            "markets_destinations": [{"market": "IN", "domain": "testbrand.example"}],
            "broad_only": True,
            "promo_requires_end_date": True,
        },
    )
    assert saved["saved"] is True
    assert saved["rules"]["target_cpa"] == 800.0
    assert saved["configured"] is True


def test_job1_setup_sweep_catches_red_flags_and_surfaces_blindspots(tmp_path: Path):
    root = _seed_meta_ops_brand(tmp_path)
    meta_ops.save_house_rules(root, {"target_cpa": 800})
    sweep = meta_ops.run_setup_sweep(root, live_url_check=False)

    assert len(sweep["could_not_check"]) >= 1
    red_issues = [f["issue"] for f in sweep["red_flags"]]
    flag_issues = [f["issue"] for f in sweep["flags"]]

    assert any("no end date" in s.lower() for s in red_issues)
    assert any("expired promo copy" in s.lower() for s in red_issues)
    assert any("domain does not match" in s.lower() for s in red_issues)
    assert any("advantage+ creative enhancements" in s.lower() for s in flag_issues)
    assert any(f.get("meta_default") is True for f in sweep["flags"])
    assert any("broken size curve" in s.lower() for s in flag_issues)
    assert any("interest targeting" in s.lower() for s in flag_issues)
    assert any("missing purchaser" in s.lower() for s in flag_issues)


def test_job2_weekly_creative_read_enforces_72h_shield_and_stress_test(tmp_path: Path):
    root = _seed_meta_ops_brand(tmp_path)
    meta_ops.save_house_rules(root, {"target_cpa": 800, "new_ad_grace_hours": 72})

    read = meta_ops.run_weekly_creative_read(root)
    buckets = read["buckets"]

    too_new_ids = {a["ad_id"] for a in buckets["too_new"]}
    not_working_ids = {a["ad_id"] for a in buckets["not_working"]}
    carrying_ids = {a["ad_id"] for a in buckets["carrying"]}

    # Hard 72-hour invariant: ad_new spent 3500 with 0 conv, MUST be in too_new and NEVER in not_working
    assert "ad_new" in too_new_ids
    assert "ad_new" not in not_working_ids
    assert "ad_bad" in not_working_ids
    assert "ad_win" in carrying_ids
    assert len(read["top_actions"]) <= 3
    for bname in ("carrying", "fading", "not_working"):
        assert len(buckets[bname]) <= 5

    st = meta_ops.stress_test_creative_read(root)
    assert st["checked"] >= 1


def test_job3_concept_sort_and_save(tmp_path: Path):
    root = _seed_meta_ops_brand(tmp_path)
    res = meta_ops.run_concept_sort(root, days=28)
    assert res["total_ads_sorted"] >= 2
    assert len(res["concepts"]) >= 1
    assert all(c["evidence_mode"] in ("visual_tags", "copy_and_name", "unsure") for c in res["concepts"])

    saved = meta_ops.save_concept_map(root, days=28)
    assert saved["saved"] is True
    assert "receipt" in saved
    assert "missing_dimensions" in res
    assert (root / "brand_brain" / "concept-map.md").exists()


def test_job4_drop_diagnosis_guided_and_hypothesis_killer(tmp_path: Path):
    root = _seed_meta_ops_brand(tmp_path)
    guided = meta_ops.run_drop_diagnosis(root, mode="guided", days=7)
    assert guided["deltas"]["revenue_pct"] < 0
    assert any(c["category"].startswith("non_media") for c in guided["competing_explanations"])
    assert len(guided["questions_for_operator"]) >= 3

    killer = meta_ops.run_drop_diagnosis(
        root,
        mode="hypotheses",
        days=7,
        hypotheses=[
            "Broken size curve on core kurta SKUs",
            "Budget cut reduced paid traffic",
        ],
    )
    assert len(killer["hypothesis_results"]) == 2
    assert all(h["status"] in ("survived", "killed", "inconclusive") for h in killer["hypothesis_results"])
    assert killer["hypothesis_results"][0]["status"] == "survived"
    assert isinstance(killer.get("unlisted_signals"), list)


def test_job5_draft_builder_enforces_paused_only_and_readback_diff(tmp_path: Path):
    root = _seed_meta_ops_brand(tmp_path)
    sop = meta_ops.learn_account_sop(root, save=True)
    assert sop["saved"] is True
    assert sop["receipt"]["read_only"] is True

    plan_res = meta_ops.plan_draft_campaign(
        root,
        {"market": "IN", "offer": "DiwaliSALE", "daily_budget": 4000, "end_date": None},
    )
    assert plan_res["plan"]["status"] == "PAUSED"
    assert any("end_date" in w for w in plan_res["warnings"])

    with pytest.raises(ValueError):
        meta_ops.build_draft_campaign(root, {"offer": "Evergreen", "daily_budget": 4000, "confirm_build": False})

    built = meta_ops.build_draft_campaign(
        root,
        {"market": "IN", "offer": "Evergreen", "daily_budget": 4000, "confirm_build": True},
        by="tester",
    )
    assert built["status"] == "PAUSED"
    assert built["live_published"] is False
    assert all(r["matches"] is True for r in built["readback_diff"])
    assert "receipt" in plan_res and "receipt" in built
    cached_rules = meta_ops.get_account_build_rules(root)
    assert cached_rules["learned"] is True and "receipt" in cached_rules
    adapt = meta_ops.build_adaptation_brief(root, {"product": "Daily Kurta", "customer": "Office Wear", "references": ["RefA"]})
    assert len(adapt["slots"]) == 5 and "receipt" in adapt


def test_ssrf_probe_blocks_loopback_and_private_hosts():
    r1 = meta_ops._probe_landing_url("http://127.0.0.1:8767/healthz")
    assert r1["ok"] is False and r1["error"] == "blocked_private_host"
    r2 = meta_ops._probe_landing_url("http://169.254.169.254/latest/meta-data/")
    assert r2["ok"] is False and r2["error"] == "blocked_private_host"
    r3 = meta_ops._probe_landing_url("http://localhost/admin")
    assert r3["ok"] is False and r3["error"] == "blocked_private_host"


def test_agency_matrix_brand_wall_blocks_sibling_workspaces_for_non_owners(tmp_path: Path):
    clients = tmp_path / "clients"
    b1 = clients / "brand-alpha"
    b2 = clients / "brand-beta"
    for b, nm in ((b1, "Brand Alpha"), (b2, "Brand Beta")):
        b.mkdir(parents=True)
        (b / "workspace.yaml").write_text(f"brand_name: {nm}\ncurrency: INR\n", encoding="utf-8")
    desk_routes.load()
    owner_res = desk_routes.handle_get(b1, "desk/os/agency-matrix", {}, {"by": "boss", "role": "owner", "nomoney": False})
    viewer_res = desk_routes.handle_get(b1, "desk/os/agency-matrix", {}, {"by": "guest", "role": "viewer", "nomoney": False})
    editor_res = desk_routes.handle_get(b1, "desk/os/agency-matrix", {}, {"by": "ed", "role": "editor", "nomoney": False})
    assert len(owner_res["brands"]) == 2
    assert [x["id"] for x in viewer_res["brands"]] == ["brand-alpha"]
    assert [x["id"] for x in editor_res["brands"]] == ["brand-alpha"]


def test_desk_routes_registered_with_rbac_and_nomoney(tmp_path: Path):
    root = _seed_meta_ops_brand(tmp_path)
    desk_routes.load()
    assert desk_routes.post_role("desk/meta-ops/rules") == "editor"
    assert desk_routes.post_role("desk/meta-ops/draft/build") == "editor"
    res = desk_routes.handle_get(root, "desk/meta-ops/sweep", {}, {"nomoney": True})
    assert "verdict_line" in res


def test_zero_dead_hash_routes_in_console_ui():
    ui_root = Path(__file__).resolve().parents[1] / "console" / "ui"
    dead_pat = re.compile(
        r'["`]#(meta-ops|launch|log|sources|coherence|founder|valuerules|analysis|capi|pacing|lift|google-keywords|google-audit|creative-google|creative-video|ret-flows|experiment-log|seo-geo|lp-builder|agent)(/|["`])'
    )
    hits: list[str] = []
    for js_file in list(ui_root.glob("*.js")) + list((ui_root / "screens").glob("*.js")):
        txt = js_file.read_text(encoding="utf-8", errors="ignore")
        for idx, line in enumerate(txt.splitlines(), start=1):
            if dead_pat.search(line):
                hits.append(f"{js_file.name}:{idx}: {line.strip()}")
    assert hits == [], f"Dead UI hash routes found: {hits}"


def test_all_console_ui_js_files_have_valid_syntax():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        return
    ui_root = Path(__file__).resolve().parents[1] / "console" / "ui"
    bad: list[str] = []
    for js_file in sorted(list(ui_root.glob("*.js")) + list((ui_root / "screens").glob("*.js"))):
        res = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            bad.append(f"{js_file.name}: {(res.stderr or res.stdout).strip()}")
    assert bad == [], f"JS syntax errors found: {bad}"
