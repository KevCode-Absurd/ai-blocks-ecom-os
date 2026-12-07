"""Tests for same-day live campaign sync across Overview, Ads Manager, Controls, and Atlas AI.

Covers the real-world edge cases when a media buyer launches a new campaign today in Meta Ads Manager:
- Campaign exists in outputs/console/live_status.json (and optionally outputs/live/today.json) but NOT yet in raw.meta_campaigns
- Must appear in controls.ads(), controls._entity() / controls.create(), insights.campaign_sets(), desk.overview(),
  manager.rows() (including Today's live spend & expanding its adsets/ads), and copilot._build_stack_context()
- A campaign turned ON with 0 active ad sets must stay in not_delivering (not live)
- sync_desk.trigger_live skips when already fresh within max_age_sec unless force=True
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path


from core.console import controls, copilot, desk, insights, manager, sync_desk


def _make_brand(tmp_path: Path) -> Path:
    root = tmp_path / "brand-sync"
    (root / "outputs" / "console").mkdir(parents=True)
    (root / "outputs" / "live").mkdir(parents=True)
    (root / "inputs").mkdir(parents=True)
    (root / "brand.yaml").write_text("name: Test Brand\ncurrency: INR\n", encoding="utf-8")
    (root / "connections.yaml").write_text(
        json.dumps({"meta": {"route": "mcp", "account_id": "act_999"}, "store": {"route": "csv_drop"}}),
        encoding="utf-8",
    )
    from core.memory.warehouse import connect, init_schema
    con = connect(root / "warehouse.duckdb")
    try:
        init_schema(con)
        con.execute("CREATE SCHEMA IF NOT EXISTS raw")
        con.execute("CREATE SCHEMA IF NOT EXISTS safe")
        con.execute("CREATE TABLE safe.orders_daily (date DATE, revenue DOUBLE, gross_profit DOUBLE, orders INTEGER)")
        con.execute("CREATE TABLE IF NOT EXISTS main.orders_enriched (order_id VARCHAR, order_date VARCHAR, net_revenue DOUBLE)")
        con.execute("CREATE TABLE IF NOT EXISTS main.sku_cogs_master (sku VARCHAR)")
        con.execute("""
            CREATE TABLE raw.meta_campaigns (
                campaign_id VARCHAR, campaign_name VARCHAR, objective VARCHAR,
                status VARCHAR, effective_status VARCHAR, daily_budget DOUBLE,
                budget_level VARCHAR, bid_strategy VARCHAR, updated_time VARCHAR
            )
        """)
        con.execute("""
            CREATE TABLE raw.meta_adsets (
                adset_id VARCHAR, adset_name VARCHAR, campaign_id VARCHAR,
                status VARCHAR, effective_status VARCHAR, daily_budget DOUBLE,
                budget_level VARCHAR, bid_strategy VARCHAR, bid_amount DOUBLE, targeting_json VARCHAR
            )
        """)
        con.execute("""
            CREATE TABLE raw.meta_ads (
                ad_id VARCHAR, ad_name VARCHAR, adset_id VARCHAR, campaign_id VARCHAR,
                status VARCHAR, effective_status VARCHAR
            )
        """)
        yday = date.fromordinal(date.today().toordinal() - 1).isoformat()
        con.execute("INSERT INTO safe.orders_daily VALUES (?, 50000.0, 20000.0, 6)", [yday])
        con.execute(
            "INSERT INTO raw.meta_campaigns VALUES ('1001', 'TOF - Sale Broad - 27/11', 'OUTCOME_SALES', 'ACTIVE', 'ACTIVE', 14500, 'CBO', 'LOWEST_COST_WITHOUT_CAP', ?)",
            [yday],
        )
        con.execute(
            "INSERT INTO raw.meta_campaigns VALUES ('1002', 'BOF - All Ads - 11/10', 'OUTCOME_SALES', 'PAUSED', 'PAUSED', 3600, 'CBO', 'LOWEST_COST_WITHOUT_CAP', ?)",
            [yday],
        )
        con.execute(
            "INSERT INTO raw.meta_adsets VALUES ('2001', 'Broad', '1001', 'ACTIVE', 'ACTIVE', NULL, 'CBO', NULL, NULL, NULL)"
        )
        con.execute(
            "INSERT INTO raw.meta_ads VALUES ('3001', 'Ad 1', '2001', '1001', 'ACTIVE', 'ACTIVE')"
        )
        con.execute(
            """INSERT INTO main.meta_daily_insights
               (date, level, entity_id, entity_name, campaign_id, attribution_setting,
                spend, impressions, reach, link_clicks, landing_page_views, add_to_cart, purchases, purchase_value, is_promo_day)
               VALUES (?, 'account', 'act_999', 'Account', NULL, 'default', 10000, 100000, 80000, 1200, 900, 120, 5, 45000, false)""",
            [yday],
        )
        con.execute(
            """INSERT INTO main.meta_daily_insights
               (date, level, entity_id, entity_name, campaign_id, attribution_setting,
                spend, impressions, reach, link_clicks, landing_page_views, add_to_cart, purchases, purchase_value, is_promo_day)
               VALUES (?, 'campaign', '1001', 'TOF - Sale Broad - 27/11', '1001', 'default', 10000, 100000, 80000, 1200, 900, 120, 5, 45000, false)""",
            [yday],
        )
    finally:
        con.close()

    # Live status includes:
    # - 1001: existing campaign (active, 1 adset, 1 ad)
    # - 9001: brand-new same-day campaign (NOT in raw.meta_campaigns!), 1 active adset, 1 active ad
    # - 1002: re-enabled test campaign with 0 active adsets (must stay in not_delivering!)
    now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
    live_status = {
        "as_of": now_iso,
        "source": "meta_live",
        "campaigns": [
            {"id": "1001", "name": "TOF - Sale Broad - 27/11", "status": "ACTIVE", "effective_status": "ACTIVE",
             "daily_budget": 14500.0, "objective": "OUTCOME_SALES", "spend_7d": 50000.0},
            {"id": "9001", "name": "TOF _ Sale - Last Day - Today", "status": "ACTIVE", "effective_status": "ACTIVE",
             "daily_budget": 6000.0, "objective": "OUTCOME_SALES", "spend_7d": 0.0},
            {"id": "1002", "name": "BOF - All Ads - 11/10", "status": "ACTIVE", "effective_status": "ACTIVE",
             "daily_budget": 3600.0, "objective": "OUTCOME_SALES", "spend_7d": 0.0},
        ],
        "adsets": [
            {"id": "2001", "name": "Broad", "status": "ACTIVE", "effective_status": "ACTIVE", "campaign_id": "1001", "spend_7d": 50000.0},
            {"id": "9002", "name": "Last Day Broad", "status": "ACTIVE", "effective_status": "ACTIVE", "campaign_id": "9001", "spend_7d": 0.0},
        ],
        "ads": [
            {"id": "3001", "name": "Ad 1", "status": "ACTIVE", "effective_status": "ACTIVE", "campaign_id": "1001", "adset_id": "2001", "spend_7d": 50000.0},
            {"id": "9003", "name": "Last Day Creative", "status": "ACTIVE", "effective_status": "ACTIVE", "campaign_id": "9001", "adset_id": "9002", "spend_7d": 0.0},
        ],
    }
    (root / "outputs" / "console" / "live_status.json").write_text(json.dumps(live_status, indent=1), encoding="utf-8")

    today_str = date.today().isoformat()
    today_snap = {
        "date": today_str,
        "as_of": datetime.now().isoformat(timespec="minutes"),
        "meta": {"spend": 8500.0, "revenue": 42000.0, "purchases": 4, "impressions": 60000, "link_clicks": 800, "roas": 4.94},
        "campaigns": [
            {"id": "1001", "name": "TOF - Sale Broad - 27/11", "objective": "OUTCOME_SALES",
             "spend": 6000.0, "purchase_value": 27000.0, "revenue": 27000.0, "purchases": 3,
             "impressions": 40000, "reach": 35000, "link_clicks": 550, "landing_page_views": 400, "add_to_cart": 45, "roas": 4.5},
            {"id": "9001", "name": "TOF _ Sale - Last Day - Today", "objective": "OUTCOME_SALES",
             "spend": 2500.0, "purchase_value": 15000.0, "revenue": 15000.0, "purchases": 1,
             "impressions": 20000, "reach": 18000, "link_clicks": 250, "landing_page_views": 180, "add_to_cart": 20, "roas": 6.0},
        ],
        "store": None,
        "store_note": "overnight",
    }
    (root / "outputs" / "live" / "today.json").write_text(json.dumps(today_snap, indent=2), encoding="utf-8")
    insights.clear_cache()
    return root


def test_same_day_campaign_visible_in_controls_overview_manager_and_atlas(tmp_path):
    root = _make_brand(tmp_path)
    today_str = date.today().isoformat()

    # 1. controls.ads() includes net-new campaign 9001 + its adset 9002 + its ad 9003 + today spend
    ad_rows = controls.ads(root)["rows"]
    c9001 = next((r for r in ad_rows if r["level"] == "campaign" and r["id"] == "9001"), None)
    assert c9001 is not None
    assert c9001["status"] == "ACTIVE"
    assert c9001["budget"] == 6000.0
    assert c9001.get("launched_today") is True
    assert c9001.get("today_spend") == 2500.0
    assert any(r["level"] == "adset" and r["id"] == "9002" and r["parent"] == "9001" for r in ad_rows)
    assert any(r["level"] == "ad" and r["id"] == "9003" and r["parent"] == "9002" for r in ad_rows)

    # 3. Overview (insights.campaign_sets + desk.overview): 9001 is LIVE; 1002 (0 active adsets) stays NOT DELIVERING
    sets = insights.campaign_sets(root)
    live_ids = {c["id"] for c in sets["live"]}
    nd_ids = {c["id"] for c in sets["not_delivering"]}
    assert "1001" in live_ids and "9001" in live_ids
    assert "1002" in nd_ids and "9001" not in nd_ids
    ov = desk.overview(root, warm=False)
    ov9001 = next(c for c in ov["campaigns"]["live"] if c["id"] == "9001")
    assert ov9001["launched_today"] is True
    assert ov9001["stance"]["text"] == "Launched today · live"
    assert ov9001["spend"] == 2500 and ov9001["revenue"] == 15000 and ov9001["metrics_source"] == "today_live"

    # 4. Ads Manager for Today shows BOTH 1001 & 9001 with live today spend + expandable adset 9002
    mgr_today = manager.rows(root, today_str, today_str, level="campaign", show="delivery")
    assert mgr_today["includes_today"] is True
    assert mgr_today["today_live_campaigns"] is True
    by_id = {r["id"]: r for r in mgr_today["rows"]}
    assert "9001" in by_id and "1001" in by_id and "1002" in by_id
    assert by_id["9001"]["spend"] == 2500.0 and by_id["9001"]["purchase_value"] == 15000.0 and by_id["9001"]["roas"] == 6.0
    assert by_id["9001"]["children_live"] == 1 and by_id["9001"].get("launched_today") is True
    assert mgr_today["totals"]["spend"] == 8500.0
    mgr_adsets = manager.rows(root, today_str, today_str, level="adset", parent="9001", show="delivery")
    assert [r["id"] for r in mgr_adsets["rows"]] == ["9002"]

    # 5. Atlas AI context includes BOTH active sale campaigns (1001 and 9001) + today_live.campaigns
    ctx = copilot._build_stack_context(root, "Turn off all sale campaigns at midnight")
    camp_ids = {c["id"] for c in ctx["campaigns"] if str(c.get("status")).upper() == "ACTIVE"}
    assert "1001" in camp_ids and "9001" in camp_ids
    assert any(c["id"] == "9001" and c.get("launched_today") for c in ctx["campaigns"])
    assert any(c["id"] == "9001" and c.get("spend") == 2500.0 for c in ctx["today_live"]["campaigns"])

    # 6. controls.create() can pause AND change budget on net-new campaign 9001 without "no campaign in the warehouse"
    ent = controls._entity(root, "campaign", "9001")
    assert ent["name"] == "TOF _ Sale - Last Day - Today" and ent["budget"] == 6000.0
    ticket = controls.create(root, {"level": "campaign", "entity_id": "9001", "action": "pause", "why": "Test pause"})
    assert ticket["entity_id"] == "9001" and ticket["action"] == "pause" and ticket["status"] == "dry_run"
    from core.test.test_console_controls import money_ready
    money_ready(root)   # a raise passes the money rules only with a spend cap and passing tracking
    bud_ticket = controls.create(root, {"level": "campaign", "entity_id": "9001", "action": "budget", "value": 7200, "why": "Scale"})
    assert bud_ticket["entity_id"] == "9001" and bud_ticket["action"] == "budget" and bud_ticket["status"] == "dry_run"


def test_sync_desk_trigger_live_skips_when_already_fresh(tmp_path):
    root = _make_brand(tmp_path)
    res = sync_desk.trigger_live(root, {"force": False, "max_age_sec": 300})
    assert res["skipped"] is True and res["started"] is False
    assert res["today_live_fresh"] is True and res["today_live_has_campaigns"] is True
    assert res["live_campaigns_count"] == 3


def test_overview_and_today_dynamically_follow_today_and_multi_day_ranges(tmp_path):
    from datetime import timedelta
    from core.console import api
    root = _make_brand(tmp_path)
    today_str = date.today().isoformat()
    yest_str = (date.today() - timedelta(days=1)).isoformat()

    # Pure Today pick (from=today, to=today): BOTH api.today AND desk.overview return today's exact live numbers
    td = api.today(root, today_str, today_str)
    assert td["includes_today"] is True and td["today_only"] is True and td["today_live_fresh"] is True
    assert td["kpis"]["spend"] == 8500 and td["kpis"]["revenue"] == 42000 and td["kpis"]["purchases"] == 4
    assert len(td["series"]) == 1 and td["series"][0]["date"] == today_str

    ov_today = desk.overview(root, today_str, today_str, warm=False)
    assert ov_today["window"] == {"from": today_str, "to": today_str}
    by_id = {c["id"]: c for c in ov_today["campaigns"]["live"]}
    assert by_id["1001"]["spend"] == 6000 and by_id["1001"]["revenue"] == 27000 and by_id["1001"]["metrics_source"] == "today_live"
    assert by_id["9001"]["spend"] == 2500 and by_id["9001"]["revenue"] == 15000 and by_id["9001"]["metrics_source"] == "today_live"

    # Today + Yesterday pick: sums warehouse yesterday + live today without dropping either
    td2 = api.today(root, yest_str, today_str)
    assert td2["includes_today"] is True and td2["today_only"] is False
    assert td2["kpis"]["spend"] > 8500 and len(td2["series"]) == 2
    ov2 = desk.overview(root, yest_str, today_str, warm=False)
    by_id2 = {c["id"]: c for c in ov2["campaigns"]["live"]}
    assert by_id2["1001"]["spend"] > 6000 and by_id2["9001"]["spend"] == 2500

    # Historical-only Yesterday pick: excludes today's live numbers
    td_y = api.today(root, yest_str, yest_str)
    assert td_y["includes_today"] is False and len(td_y["series"]) == 1 and td_y["series"][0]["date"] == yest_str
    assert td_y["kpis"]["spend"] != 8500


def test_creative_studio_respects_never_allowed_guardrails(tmp_path):
    from core.console import creative_studio
    bb = tmp_path / "brand_brain"
    bb.mkdir(parents=True)
    (bb / "05_offers_and_calendar.md").write_text(
        "# Offers\n- **Never allowed:** countdowns, fake stock scarcity, deadline urgency.\n",
        encoding="utf-8",
    )
    rules = creative_studio.never_allowed_rules(tmp_path)
    assert "countdowns" in rules.lower() and "deadline urgency" in rules.lower()
    prompt = creative_studio._build_campaigns_prompt(
        5, "Maximize ROAS", "", 3000, {}, {}, {}, {}, prices="- Kit: ₹2,799", never_allowed=rules,
    )
    assert "BRAND GUARDRAILS" in prompt
    assert "Offer / Urgency Static & Reel" not in prompt
    assert "Problem-Solution / Milestone Story Static & Reel" in prompt


def test_refresh_without_meta_route_returns_instead_of_freezing(tmp_path):
    """refresh() holds the state lock while it returns snapshot(), which reads the same lock. A plain Lock froze the
    thread forever (and every later reader, like the sync worker and the Copilot) when a brand had no Meta route."""
    import threading as _th
    from core.console import live_today as _lt
    brand = tmp_path / "no-route-brand"
    (brand / "outputs").mkdir(parents=True)
    box = {}
    t = _th.Thread(target=lambda: box.update(out=_lt.refresh(brand, runner=object())), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive(), "refresh() froze on its own lock"
    assert box["out"]["state"] == "failed" and "account id" in (box["out"]["message"] or "")
    assert _lt.brand_state(brand)["state"] == "failed"
