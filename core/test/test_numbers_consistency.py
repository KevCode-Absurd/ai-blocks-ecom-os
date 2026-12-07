"""Logical numerical consistency & cross-screen verification tests.

Verifies that Overview (`api.today`), Profit (`api.profit`), Founder (`founder_routes.build_report`),
and the canonical `numbers_engine` produce mathematically identical, linked numbers across every date
window (Today, Yesterday, 7d, 14d, 30d) and catch stale/mismatched sources immediately.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pandas as pd

from core.console import api, desk_routes, founder_routes, numbers_engine
from core.test.test_founder import make_brand

REPO = Path(__file__).resolve().parents[2]


def _seed_warehouse(root: Path, *, today_d: date) -> None:
    """Create a minimal DuckDB warehouse matching the synthetic brand's Meta + Store tables,
    including a deliberately stale morning row for `today_d` to prove live_today.json wins everywhere."""
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS main;")
        con.execute("CREATE SCHEMA IF NOT EXISTS safe;")
        con.execute("""
            CREATE TABLE main.meta_daily_insights (
                level VARCHAR, entity_id VARCHAR, entity_name VARCHAR, campaign_id VARCHAR, adset_id VARCHAR,
                date DATE, spend DOUBLE, impressions DOUBLE, reach DOUBLE, link_clicks DOUBLE,
                landing_page_views DOUBLE, add_to_cart DOUBLE, initiate_checkout DOUBLE,
                purchases DOUBLE, purchase_value DOUBLE, is_promo_day BOOLEAN
            );
        """)
        con.execute("""
            CREATE TABLE safe.orders_daily (
                date DATE, revenue DOUBLE, gross_profit DOUBLE, orders DOUBLE
            );
        """)
        con.execute("""
            CREATE TABLE main.orders_enriched (
                order_id VARCHAR, order_date DATE, margin_mode VARCHAR, net_revenue DOUBLE, price DOUBLE
            );
        """)
        # Populate 30 closed days up to yesterday (each day: ₹1,000 Meta spend, 1 purchase, ₹2,799 revenue; store ₹5,598 / 2 orders)
        y = today_d - timedelta(days=1)
        for i in range(30):
            d = y - timedelta(days=i)
            con.execute(
                "INSERT INTO main.meta_daily_insights VALUES ('account','act_1','Account',NULL,NULL,?,1000,5000,4000,100,80,20,10,1,2799,false)",
                [d],
            )
            con.execute(
                "INSERT INTO main.meta_daily_insights VALUES ('campaign','c1','Campaign A','c1',NULL,?,1000,5000,4000,100,80,20,10,1,2799,false)",
                [d],
            )
            con.execute("INSERT INTO safe.orders_daily VALUES (?, 5598.0, 3000.0, 2.0)", [d])
            con.execute("INSERT INTO main.orders_enriched VALUES (?, ?, 'POAS_EXACT', 4744.07, 5598.0)", [f"ord_{i}", d])

        # Deliberately insert a STALE morning row for today_d (1 purchase / ₹500 spend / 1 store order)
        con.execute(
            "INSERT INTO main.meta_daily_insights VALUES ('account','act_1','Account',NULL,NULL,?,500,2000,1800,40,30,5,2,1,2799,false)",
            [today_d],
        )
        con.execute(
            "INSERT INTO main.meta_daily_insights VALUES ('campaign','c1','Campaign A','c1',NULL,?,500,2000,1800,40,30,5,2,1,2799,false)",
            [today_d],
        )
        con.execute("INSERT INTO safe.orders_daily VALUES (?, 2799.0, 1500.0, 1.0)", [today_d])
    finally:
        con.close()


def _write_live_today(root: Path, *, today_d: date, spend: float, meta_rev: float, meta_pu: int,
                      store_rev: float | None, store_ord: int | None, store_note: str | None = None) -> None:
    p = root / "outputs" / "live" / "today.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    snap = {
        "date": today_d.isoformat(),
        "as_of": f"{today_d.isoformat()}T21:00",
        "meta": {
            "spend": spend, "revenue": meta_rev, "purchases": meta_pu,
            "impressions": 15000, "link_clicks": 150,
            "roas": round(meta_rev / spend, 2) if spend else None,
        },
        "campaigns": [
            {"id": "c1", "name": "Campaign A", "spend": spend * 0.6, "revenue": meta_rev * 0.6, "purchase_value": meta_rev * 0.6,
             "purchases": meta_pu // 2, "impressions": 9000, "reach": 8000, "link_clicks": 90, "landing_page_views": 70, "add_to_cart": 15},
            {"id": "c2", "name": "Campaign B", "spend": spend * 0.4, "revenue": meta_rev * 0.4, "purchase_value": meta_rev * 0.4,
             "purchases": meta_pu - (meta_pu // 2), "impressions": 6000, "reach": 5500, "link_clicks": 60, "landing_page_views": 50, "add_to_cart": 10},
        ],
        "store": ({"revenue": store_rev, "orders": store_ord, "source": "Shopify"} if store_rev is not None else None),
        "store_note": store_note,
    }
    p.write_text(json.dumps(snap, indent=2), encoding="utf-8")


# ------------------------------------------------------------------ 1. Canonical overlay tests

def test_canonical_overlays_replace_stale_morning_rows():
    today_s = "2026-12-01"
    snap = {
        "date": today_s,
        "meta": {"spend": 2800.0, "revenue": 22392.0, "purchases": 8, "impressions": 16000, "link_clicks": 150},
        "campaigns": [
            {"id": "c1", "name": "C1", "spend": 1800.0, "purchase_value": 16794.0, "purchases": 6},
            {"id": "c2", "name": "C2", "spend": 1000.0, "purchase_value": 5598.0, "purchases": 2},
        ],
        "store": {"revenue": 25191.0, "orders": 9, "source": "Shopify"},
    }
    acct = pd.DataFrame([{"date": today_s, "spend": 500.0, "purchase_value": 2799.0, "purchases": 1.0, "impressions": 2000.0, "link_clicks": 20.0}])
    out_acct = numbers_engine.overlay_meta_account(acct, snap, today_s)
    assert float(out_acct["spend"].sum()) == 2800.0
    assert float(out_acct["purchase_value"].sum()) == 22392.0
    assert float(out_acct["purchases"].sum()) == 8.0

    camps = pd.DataFrame([{"date": today_s, "campaign_id": "c1", "campaign": "C1", "spend": 500.0, "purchase_value": 2799.0, "purchases": 1.0}])
    out_camps = numbers_engine.overlay_meta_campaigns(camps, snap, today_s)
    assert float(out_camps["spend"].sum()) == 2800.0
    assert float(out_camps["purchase_value"].sum()) == 22392.0
    assert len(out_camps) == 2

    store = pd.DataFrame([{"date": today_s, "revenue": 5598.0, "gross_profit": 3000.0, "orders": 2.0}])
    out_store = numbers_engine.overlay_store_daily(store, snap, today_s, gp_rate=0.5)
    assert float(out_store["revenue"].sum()) == 25191.0
    assert float(out_store["orders"].sum()) == 9.0
    assert round(float(out_store["gross_profit"].sum()), 2) == round(25191.0 * 0.5, 2)


# ------------------------------------------------------------------ 2. End-to-end multi-window parity

def test_overview_and_profit_tie_identically_across_today_yesterday_7d_and_30d(tmp_path: Path):
    today_d = date.today()
    root = tmp_path / "sync-brand"
    root.mkdir()
    (root / "workspace.yaml").write_text("brand: sync-brand\ncurrency: INR\n", encoding="utf-8")
    _seed_warehouse(root, today_d=today_d)
    _write_live_today(root, today_d=today_d, spend=2800.0, meta_rev=22392.0, meta_pu=8, store_rev=25191.0, store_ord=9)

    # Today: live snapshot must replace the stale ₹500 / ₹2,799 morning rows in BOTH Overview and Profit
    ov_today = api.today(root, today_d.isoformat(), today_d.isoformat())
    pf_today = api.profit(root, today_d.isoformat(), today_d.isoformat())
    assert ov_today["kpis"]["spend"] == pf_today["totals"]["spend"] == 2800.0
    assert ov_today["kpis"]["revenue"] == pf_today["totals"]["purchase_value"] == 22392.0
    assert ov_today["kpis"]["purchases"] == pf_today["totals"]["purchases"] == 8.0
    assert ov_today["store"]["revenue"] == pf_today["totals"]["store_revenue"] == 25191.0
    assert ov_today["store"]["orders"] == pf_today["totals"]["store_orders"] == 9.0

    # All standard windows (Today, Yesterday, 7d, 30d) must pass 100% of invariants
    rep = numbers_engine.verify_standard_windows(root, today=today_d)
    assert rep["ok"] is True and rep["clean"] is True
    for win_name, w in rep["windows"].items():
        assert w["ok"] is True, f"{win_name} failed: {[c for c in w['checks'] if not c['ok']]}"

    # Verify the registered /api/desk/verify endpoint works and honours nomoney
    desk_routes.load()
    assert "desk/verify" in desk_routes.GET
    api_res = desk_routes.handle_get(root, "desk/verify", {"windows": "standard"}, {"by": "owner", "nomoney": False})
    assert api_res["ok"] is True and set(api_res["windows"]) == {"today", "yesterday", "7d", "30d"}
    hidden = desk_routes.handle_get(root, "desk/verify", {}, {"by": "viewer", "nomoney": True})
    assert hidden["ok"] is False


def test_verifier_catches_stale_store_orders_behind_live_meta(tmp_path: Path):
    today_d = date.today()
    root = make_brand(tmp_path)
    (root / "workspace.yaml").write_text("brand: synthetic-founder\ncurrency: INR\n", encoding="utf-8")
    _seed_warehouse(root, today_d=today_d)
    # Meta shows 8 purchases today, but store failed to pull (store=None) -> verifier MUST raise live_store_freshness warning!
    _write_live_today(root, today_d=today_d, spend=2800.0, meta_rev=22392.0, meta_pu=8,
                      store_rev=None, store_ord=None, store_note="Store connector needs re-auth")

    founder_routes.clear_cache()
    res = numbers_engine.verify_window(root, today_d.isoformat(), today_d.isoformat())
    by_id = {c["id"]: c for c in res["checks"]}
    assert by_id["meta_spend_parity"]["ok"] is True
    assert by_id["founder_meta_spend_parity"]["ok"] is True
    assert by_id["founder_pnl_identity"]["ok"] is True
    assert by_id["balance_sheet_identity"]["ok"] is True
    assert by_id["live_store_freshness"]["ok"] is False
    assert by_id["live_store_freshness"]["severity"] == "warn"
    assert res["clean"] is False


def test_profit_matches_overview_when_account_row_leads_campaign_rows(tmp_path: Path):
    """If DuckDB has an account-level row for yesterday ahead of campaign rows, Overview and Profit must still match 1-to-1."""
    today_d = date.today()
    yest_d = today_d - timedelta(days=1)
    root = tmp_path / "rollover-brand"
    root.mkdir()
    (root / "workspace.yaml").write_text("brand: rollover-brand\ncurrency: INR\n", encoding="utf-8")
    _seed_warehouse(root, today_d=today_d)
    con = duckdb.connect(str(root / "warehouse.duckdb"))
    try:
        con.execute("DELETE FROM main.meta_daily_insights WHERE level='campaign' AND date = ?", [yest_d.isoformat()])
    finally:
        con.close()
    res = numbers_engine.verify_window(root, yest_d.isoformat(), yest_d.isoformat())
    assert res["ok"] is True, [c for c in res["checks"] if not c["ok"]]
    ov = api.today(root, yest_d.isoformat(), yest_d.isoformat())
    pf = api.profit(root, yest_d.isoformat(), yest_d.isoformat())
    assert ov["kpis"]["spend"] == pf["totals"]["spend"] == 1000.0
    assert ov["kpis"]["revenue"] == pf["totals"]["purchase_value"] == 2799.0


def test_live_intraday_tick_up_between_account_and_campaign_reconciles_parity(tmp_path: Path):
    """When Meta intraday spend ticks up between sequential account and campaign calls inside the same
    live/today.json snapshot, Overview and Profit must reconcile cleanly to identical totals."""
    today_d = date.today()
    root = tmp_path / "tick-brand"
    root.mkdir()
    (root / "workspace.yaml").write_text("brand: tick-brand\ncurrency: INR\n", encoding="utf-8")
    _seed_warehouse(root, today_d=today_d)
    live_dir = root / "outputs" / "live"
    live_dir.mkdir(parents=True, exist_ok=True)
    # Simulate account call capturing 11629.63 and campaign calls 2s later summing to 11643.70 (+14.07)
    (live_dir / "today.json").write_text(json.dumps({
        "date": today_d.isoformat(),
        "as_of": f"{today_d.isoformat()}T16:15",
        "meta": {"spend": 11629.63, "revenue": 0.0, "purchases": 0, "impressions": 243205, "link_clicks": 23354},
        "campaigns": [
            {"id": "c1", "name": "Campaign A", "spend": 7735.04, "purchases": 0, "revenue": 0.0, "impressions": 160000, "link_clicks": 15000},
            {"id": "c2", "name": "Campaign B", "spend": 3908.66, "purchases": 0, "revenue": 0.0, "impressions": 83350, "link_clicks": 8370},
        ],
    }), encoding="utf-8")
    res = numbers_engine.verify_window(root, today_d.isoformat(), today_d.isoformat())
    assert res["ok"] is True, [c for c in res["checks"] if not c["ok"]]
    ov = api.today(root, today_d.isoformat(), today_d.isoformat())
    pf = api.profit(root, today_d.isoformat(), today_d.isoformat())
    assert ov["kpis"]["spend"] == pf["totals"]["spend"] == 11644.0


def test_live_campaign_list_short_of_account_keeps_profit_on_the_account_total(tmp_path: Path):
    """The live read lists only campaigns still live. A campaign paused after spending today is in the account
    total but not the list (seen 3 Dec: account 1140.46, two live campaigns 1123.22). Profit totals must still match
    Overview, and no card is made up for the missing campaign."""
    today_d = date.today()
    root = tmp_path / "paused-brand"
    root.mkdir()
    (root / "workspace.yaml").write_text("brand: paused-brand\ncurrency: INR\n", encoding="utf-8")
    _seed_warehouse(root, today_d=today_d)
    live_dir = root / "outputs" / "live"
    live_dir.mkdir(parents=True, exist_ok=True)
    (live_dir / "today.json").write_text(json.dumps({
        "date": today_d.isoformat(),
        "as_of": f"{today_d.isoformat()}T11:54",
        "meta": {"spend": 1140.46, "revenue": 2799.0, "purchases": 1, "impressions": 8223, "link_clicks": 61},
        "campaigns": [
            {"id": "c1", "name": "Campaign A", "spend": 642.81, "purchases": 0, "revenue": 0.0, "impressions": 5000, "link_clicks": 40},
            {"id": "c2", "name": "Campaign B", "spend": 480.41, "purchases": 0, "revenue": 0.0, "impressions": 3000, "link_clicks": 20},
        ],
    }), encoding="utf-8")
    res = numbers_engine.verify_window(root, today_d.isoformat(), today_d.isoformat())
    assert res["ok"] is True, [c for c in res["checks"] if not c["ok"]]
    ov = api.today(root, today_d.isoformat(), today_d.isoformat())
    pf = api.profit(root, today_d.isoformat(), today_d.isoformat())
    assert ov["kpis"]["spend"] == pf["totals"]["spend"] == 1140.0
    assert ov["kpis"]["revenue"] == pf["totals"]["purchase_value"] == 2799.0
    assert sorted(r["campaign_id"] for r in pf["campaigns"]) == ["c1", "c2"]


# ------------------------------------------------------------------ 3. Live audit across all configured brands on disk

def test_all_configured_brands_pass_cross_screen_numerical_invariants():
    """Every real configured brand on this machine must keep Overview, Profit, and Founder
    mathematically consistent across Today, Yesterday, Last 7 days, and Last 30 days."""
    import duckdb
    clients_dir = REPO / "clients"
    brands = []
    for d in sorted(clients_dir.glob("*")):
        if not (d.is_dir() and (d / "workspace.yaml").is_file() and (d / "warehouse.duckdb").is_file()):
            continue
        try:
            con = duckdb.connect(str(d / "warehouse.duckdb"), read_only=True)
            has_safe = bool(con.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_schema='safe' AND table_name='orders_daily'"
            ).fetchone())
            con.close()
        except Exception:
            has_safe = False
        if has_safe:
            brands.append(d)
    if not brands:
        return
    from core.console import live_today
    founder_routes.clear_cache()
    live_today._SNAP_CACHE.clear()
    for b in brands:
        res = numbers_engine.verify_standard_windows(b)
        for win_name, w in res["windows"].items():
            failed_errors = [c for c in w["checks"] if not c["ok"] and c["severity"] == "error"]
            assert not failed_errors, f"{b.name} [{win_name}] numerical mismatch: {failed_errors}"
