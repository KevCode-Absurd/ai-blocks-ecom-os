"""Tests for the Overall Brand Executive Hub (T7.2):
  - core/engine/brand_overview.py (canonical Meta+Store parity, main.channel_spend, GA4, Founder, OS Pulse)
  - core/console/brand_overview_routes.py (GET /api/desk/brand/overview + nomoney viewer scrub)
  - core/console/ui navigation & screens/today.js revenue mode toggle contracts
  - Brand Wall compliance (synthetic fixtures only) & Zero Unicode em dashes
"""

from __future__ import annotations

import json
import threading
from datetime import date, timedelta
from pathlib import Path
from urllib.request import urlopen

import duckdb
import pandas as pd
import pytest

from core.console import api, brand_overview_routes, serve as sv
from core.engine import brand_overview

REPO = Path(__file__).resolve().parents[2]
UI_DIR = REPO / "core" / "console" / "ui"


def _seed_brand(
    tmp_path: Path,
    *,
    with_google: bool = True,
    with_other: bool = True,
    with_ga4: bool = True,
    days: int = 10,
) -> Path:
    """Create a synthetic example-brand workspace with DuckDB warehouse tables."""
    root = tmp_path / "example-brand"
    (root / "inputs").mkdir(parents=True, exist_ok=True)

    start = date(2026, 10, 1)
    dates_list = [start + timedelta(days=i) for i in range(days)]

    meta_rows = []
    order_rows = []
    cs_rows = []
    ga4_traffic_rows = []
    ga4_funnel_rows = []

    for i, d in enumerate(dates_list):
        # Meta: spend 1,000/day, attributed revenue 3,000/day, purchases 10/day
        meta_rows.append(
            {
                "date": d,
                "level": "account",
                "spend": 1000.0,
                "impressions": 50000,
                "reach": 40000,
                "clicks": 1000,
                "link_clicks": 800,
                "purchases": 10.0,
                "purchase_value": 3000.0,
                "lpv": 600,
                "add_to_cart": 80,
                "initiate_checkout": 30,
                "is_promo_day": False,
                "attribution_setting": "7d_click_1d_view",
            }
        )
        # Store orders: 20 orders/day at 400.0 price = 8,000/day store revenue; cogs = 2400 -> GP 5600/day
        for k in range(20):
            oid = f"ORD-{i:02d}-{k:02d}"
            order_rows.append(
                {
                    "order_id": oid,
                    "line_id": f"{oid}-1",
                    "order_date": d,
                    "order_ts": pd.Timestamp(d),
                    "quantity": 1,
                    "price": 400.0,
                    "discount": 0.0,
                    "net_revenue": 400.0,
                    "gross_sales": 400.0,
                    "returned": False,
                    "refund": 0.0,
                    "cogs": 120.0,
                    "unit_cogs": 120.0,
                    "product_gp": 280.0,
                    "order_costs": 0.0,
                    "returns_loss": 0.0,
                    "gross_profit": 280.0,
                    "margin_mode": "POAS_EXACT",
                    "is_promo_day": False,
                    "shipping_cost": 0.0,
                    "fee": 0.0,
                    "customer_key": f"cust-{i}-{k}",
                    "status": "completed",
                    "utm_source": "facebook" if k < 7 else ("google" if (with_google and k < 12) else ""),
                    "utm_medium": "paid" if k < 12 else "",
                }
            )
        if with_google:
            cs_rows.append(
                {
                    "date": d,
                    "channel": "google_ads",
                    "campaign_id": "g-camp-1",
                    "campaign_name": "Search Brand",
                    "spend": 500.0,
                    "clicks": 250,
                    "conversions": 4.0,
                    "conversion_value": 1800.0,
                }
            )
        if with_other:
            cs_rows.append(
                {
                    "date": d,
                    "channel": "tiktok",
                    "campaign_id": "t-camp-1",
                    "campaign_name": "TikTok Spark",
                    "spend": 200.0,
                    "clicks": 100,
                    "conversions": 1.0,
                    "conversion_value": 400.0,
                }
            )
        if with_ga4:
            ga4_traffic_rows.extend(
                [
                    {
                        "date": d,
                        "channel": "paid_search",
                        "source": "google",
                        "source_medium": "google / cpc",
                        "sessions": 200,
                        "engaged_sessions": 140,
                        "purchases": 6,
                        "revenue": 2400.0,
                    },
                    {
                        "date": d,
                        "channel": "organic_search",
                        "source": "google",
                        "source_medium": "google / organic",
                        "sessions": 100,
                        "engaged_sessions": 70,
                        "purchases": 4,
                        "revenue": 1600.0,
                    },
                    {
                        "date": d,
                        "channel": "paid_social",
                        "source": "facebook",
                        "source_medium": "facebook / paid",
                        "sessions": 500,
                        "engaged_sessions": 290,
                        "purchases": 10,
                        "revenue": 4000.0,
                    },
                ]
            )
            ga4_funnel_rows.append(
                {
                    "date": d,
                    "sessions": 800,
                    "engaged_sessions": 500,
                    "add_to_cart": 120,
                    "begin_checkout": 50,
                    "ecommerce_purchases": 20,
                    "revenue": 8000.0,
                }
            )

    con = duckdb.connect(str(root / "warehouse.duckdb"))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS safe")
        con.execute("CREATE SCHEMA IF NOT EXISTS ga4")

        md = pd.DataFrame(meta_rows)
        ol = pd.DataFrame(order_rows)
        con.register("md", md)
        con.register("ol", ol)
        con.execute("CREATE TABLE main.meta_daily_insights AS SELECT * FROM md")
        con.execute("CREATE TABLE main.orders_enriched AS SELECT * FROM ol")
        con.execute(
            """
            CREATE TABLE safe.orders_daily AS
            SELECT order_date AS date,
                   count(*)::BIGINT AS orders,
                   sum(price)::DOUBLE AS revenue,
                   sum(net_revenue)::DOUBLE AS net_revenue,
                   sum(gross_sales)::DOUBLE AS gross_sales,
                   sum(cogs)::DOUBLE AS cogs,
                   sum(price - cogs)::DOUBLE AS gross_profit
            FROM ol
            GROUP BY order_date
            ORDER BY order_date
            """
        )

        if cs_rows:
            cs_df = pd.DataFrame(cs_rows)
            con.register("cs_df", cs_df)
            con.execute("CREATE TABLE main.channel_spend AS SELECT * FROM cs_df")

        if with_ga4:
            gt_df = pd.DataFrame(ga4_traffic_rows)
            gf_df = pd.DataFrame(ga4_funnel_rows)
            con.register("gt_df", gt_df)
            con.register("gf_df", gf_df)
            con.execute("CREATE TABLE ga4.traffic_daily AS SELECT * FROM gt_df")
            con.execute("CREATE TABLE ga4.funnel_daily AS SELECT * FROM gf_df")
    finally:
        con.close()

    return root


def test_brand_overview_full_multichannel(tmp_path):
    root = _seed_brand(tmp_path, with_google=True, with_other=True, with_ga4=True, days=10)
    frm, to = "2026-10-01", "2026-10-10"
    t = api.today(root, frm, to)
    ov = brand_overview.get_brand_overview(root, frm=frm, to=to)

    assert ov["from"] == str(t["from"])[:10]
    assert ov["to"] == str(t["to"])[:10]
    assert ov["has_data"] is True

    # Canonical Meta + Store parity against api.today
    assert ov["store"]["revenue"] == t["store"]["revenue"]
    assert ov["store"]["orders"] == t["store"]["orders"]
    assert ov["meta"]["spend"] == t["kpis"]["spend"]
    assert ov["meta"]["revenue"] == t["kpis"]["revenue"]
    assert ov["meta"]["roas"] == t["kpis"]["roas"]

    # Google Ads metrics from main.channel_spend
    assert ov["google_connected"] is True
    assert ov["google_state"] == "connected"
    assert ov["google"] == {
        "spend": 5000.0,
        "revenue": 18000.0,
        "roas": 3.6,
        "clicks": 2500,
        "conversions": 40.0,
    }

    # Blended overall numbers: Meta 10,000 + Google 5,000 + TikTok 2,000 = 17,000
    overall = ov["overall"]
    store_rev = float(ov["store"]["revenue"])
    assert overall["meta_spend"] == pytest.approx(10000.0)
    assert overall["google_spend"] == pytest.approx(5000.0)
    assert overall["google_revenue"] == pytest.approx(18000.0)
    assert overall["google_roas"] == pytest.approx(3.6)
    assert overall["other_spend"] == pytest.approx(2000.0)
    assert overall["total_ad_spend"] == pytest.approx(17000.0)
    assert overall["blended_mer"] == pytest.approx(round(store_rev / 17000.0, 2), abs=0.01)
    assert overall["meta_spend_share"] == pytest.approx(round(10000.0 / 17000.0, 3), abs=0.002)
    assert overall["unclaimed_revenue"] == pytest.approx(max(0.0, store_rev - 48000.0), abs=0.05)

    # Store GP & Profit After All Ads from canonical store margin
    assert overall["store_gross_profit"] == pytest.approx(56000.0)
    assert overall["blended_poas"] == pytest.approx(round(56000.0 / 17000.0, 2), abs=0.01)
    assert overall["profit_after_all_ads"] == pytest.approx(39000.0)

    # GA4 + Search Bridge
    assert ov["ga4"]["connected"] is True
    assert ov["ga4"]["sessions"] == 8000
    assert ov["ga4"]["purchases"] == 200
    assert ov["ga4"]["revenue"] == pytest.approx(80000.0)
    assert ov["ga4"]["search_bridge"]["sessions"] == 3000
    assert ov["ga4"]["search_bridge"]["purchases"] == 100
    assert ov["ga4"]["funnel"]["add_to_cart"] == 1200

    # Daily series & channel comparison matrix
    assert len(ov["series"]) == 10
    assert ov["series"][0]["total_spend"] == pytest.approx(1700.0)
    assert ov["series"][0]["google_spend"] == pytest.approx(500.0)
    assert ov["series"][0]["ga4_sessions"] == 800

    ch_map = {c["id"]: c for c in ov["channels"]}
    assert ch_map["store"]["status"] == "connected"
    assert ch_map["meta"]["status"] == "connected"
    assert ch_map["google_ads"]["status"] == "connected"
    assert ch_map["ga4"]["status"] == "connected"
    assert ch_map["other"]["status"] == "connected"

    # OS Pulse 6 desks
    assert len(ov["os_pulse"]["desks"]) == 6
    assert "\u2014" not in json.dumps(ov, ensure_ascii=False)


def test_brand_overview_meta_and_store_only_never_fabricates_google(tmp_path):
    root = _seed_brand(tmp_path, with_google=False, with_other=False, with_ga4=False, days=10)
    frm, to = "2026-10-01", "2026-10-10"
    t = api.today(root, frm, to)
    ov = brand_overview.get_brand_overview(root, frm=frm, to=to)

    assert ov["google_connected"] is False
    assert ov["google_state"] == "not_connected"
    assert ov["google"] == {
        "spend": None,
        "revenue": None,
        "roas": None,
        "clicks": None,
        "conversions": None,
    }
    assert ov["overall"]["google_spend"] is None
    assert ov["overall"]["google_revenue"] is None
    assert ov["overall"]["google_roas"] is None
    assert ov["overall"]["other_spend"] == 0.0
    assert ov["overall"]["total_ad_spend"] == pytest.approx(float(ov["meta"]["spend"]))
    assert ov["overall"]["blended_mer"] == pytest.approx(float(t["store"]["mer"]), abs=0.01)

    assert ov["ga4"]["connected"] is False
    assert ov["ga4"]["sessions"] is None
    ch_map = {c["id"]: c for c in ov["channels"]}
    assert ch_map["google_ads"]["status"] == "not_connected"
    assert ch_map["google_ads"]["spend"] is None
    assert ch_map["google_ads"]["attributed_revenue"] is None
    assert ch_map["google_ads"]["roas"] is None
    assert ch_map["other"]["status"] == "not_connected"
    assert "\u2014" not in json.dumps(ov, ensure_ascii=False)


def test_brand_overview_ga4_only_state(tmp_path):
    root = _seed_brand(tmp_path, with_google=False, with_other=False, with_ga4=True, days=5)
    ov = brand_overview.get_brand_overview(root, frm="2026-10-01", to="2026-10-05")

    assert ov["google_connected"] is False
    assert ov["google_state"] == "ga4_only"
    assert ov["google"]["spend"] is None
    assert ov["ga4"]["connected"] is True
    assert ov["ga4"]["search_bridge"]["sessions"] == 1500
    assert "\u2014" not in json.dumps(ov, ensure_ascii=False)


def test_brand_overview_empty_brand_no_crash(tmp_path):
    root = tmp_path / "brand-01"
    (root / "inputs").mkdir(parents=True)
    ov = brand_overview.get_brand_overview(root)

    assert ov["has_data"] is False
    assert ov["google_connected"] is False
    assert ov["google_state"] == "not_connected"
    assert ov["google"]["spend"] is None
    assert ov["ga4"]["connected"] is False
    assert ov["series"] == []
    assert "\u2014" not in json.dumps(ov, ensure_ascii=False)


def test_brand_overview_http_and_viewer_nomoney_scrub(tmp_path, monkeypatch):
    root = _seed_brand(tmp_path, with_google=True, with_other=False, with_ga4=False, days=5)

    class _Srv(sv.ThreadingHTTPServer):
        pass

    _Srv.allow_reuse_address = True
    monkeypatch.setattr(sv, "ThreadingHTTPServer", _Srv)

    srv = sv.make_server(root, 0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    port = srv.server_address[1]
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/desk/brand/overview?from=2026-10-01&to=2026-10-05") as r:
            assert r.status == 200
            raw = r.read().decode("utf-8")
            assert "\u2014" not in raw
            body = json.loads(raw)
        assert body["google_connected"] is True
        assert body["google_state"] == "connected"
        assert body["overall"]["total_ad_spend"] == pytest.approx(7500.0)
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=2)

    # Viewer role / nomoney scrub via route handler
    scrubbed = brand_overview_routes.get_brand_overview(
        root,
        {"from": "2026-10-01", "to": "2026-10-05"},
        {"nomoney": True},
    )
    assert scrubbed["money_hidden"] is True
    assert scrubbed["founder"]["enabled"] is False
    assert "store_gross_profit" not in scrubbed["overall"]
    assert "profit_after_all_ads" not in scrubbed["overall"]
    assert "meta_poas" not in scrubbed["overall"]
    assert "blended_poas" not in scrubbed["overall"]
    assert "gross_profit" not in scrubbed["store"]
    assert "gross_profit" not in scrubbed["meta"]
    assert "profit_after_ads" not in scrubbed["meta"]
    assert "poas" not in scrubbed["meta"]
    assert "\u2014" not in json.dumps(scrubbed, ensure_ascii=False)


def test_overview_can_leave_its_pulse_for_later_and_the_pulse_read_fills_it(tmp_path, monkeypatch):
    """The first screen draws its numbers without the cross-desk summary; the pulse read gives the same pulse."""
    from core.engine import coherence
    root = _seed_brand(tmp_path, days=10)
    frm, to = "2026-10-01", "2026-10-10"
    full = brand_overview.get_brand_overview(root, frm=frm, to=to)

    calls = []
    real = coherence.cross_desk_summary
    monkeypatch.setattr(coherence, "cross_desk_summary", lambda r: calls.append(r) or real(r))
    later = brand_overview_routes.get_brand_overview(root, {"from": frm, "to": to, "pulse": "later"}, {})
    assert calls == []   # the slow part was not read
    assert later["os_pulse"]["pending"] is True and later["overall"] == full["overall"]
    assert [x["id"] for x in later["os_pulse"]["desks"]] == [x["id"] for x in full["os_pulse"]["desks"]]

    pulse = brand_overview_routes.get_brand_overview_pulse(root, {}, {})
    assert len(calls) == 1 and "pending" not in pulse
    assert pulse["brand_brain"] == full["os_pulse"]["brand_brain"] and pulse["coherence"] == full["os_pulse"]["coherence"]
    by_id = {x["id"]: x for x in full["os_pulse"]["desks"]}
    assert [x["id"] for x in pulse["desks"]] == ["brandbrain", "creative", "seo", "landing"]
    assert all(x == by_id[x["id"]] for x in pulse["desks"])
    assert brand_overview_routes.get_brand_overview_pulse.short is True


def test_overview_screen_asks_for_the_pulse_after_its_numbers():
    js = (UI_DIR / "screens" / "brand_overview.js").read_text(encoding="utf-8")
    assert "pulse=later" in js and "/api/desk/brand/overview/pulse" in js
    lib = (UI_DIR / "lib.js").read_text(encoding="utf-8")
    assert "pulse=later" in lib


def test_ui_navigation_today_toggle_and_zero_em_dashes():
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    assert 'href="screens/brand_overview.css"' in html
    assert 'src="screens/brand_overview.js"' in html
    assert 'href="#brand-overview"' in html
    assert html.index('src="lib.js"') < html.index('src="kit.js"') < html.index('src="screens/brand_overview.js"')
    for scr in ("screens/google_overview.js", "screens/ret_overview.js", "screens/creative_static.js"):
        assert f'src="{scr}"' in html
        assert html.index('src="kit.js"') < html.index(f'src="{scr}"')

    lib_js = (UI_DIR / "lib.js").read_text(encoding="utf-8")
    assert '"brand-overview", "board", "chat"' in lib_js   # PRD-21 section 7: the Board replaced Actions
    assert '"meta-ops"' not in lib_js
    assert '"Growth Channels", "Intelligence", "Agency", "Workspace"' in lib_js
    assert 'today: "Growth Channels"' in lib_js
    assert '"google-overview": "Growth Channels"' in lib_js
    assert '"brand-overview": "Overall"' in lib_js
    assert 'today: "Meta"' in lib_js

    kit_js = (UI_DIR / "kit.js").read_text(encoding="utf-8")
    assert 'location.hash.slice(1).split("/")[0] || "brand-overview"' in kit_js

    today_js = (UI_DIR / "screens" / "today.js").read_text(encoding="utf-8")
    assert 'aib-meta-rev-mode' in today_js
    assert 'Meta attributed' in today_js
    assert 'Overall store' in today_js
    assert 'Overall Brand ->' in today_js
    assert 'href: "#brand-overview"' in today_js
    assert 'label: "Meta Overview"' in today_js

    # Zero Unicode em dashes in all new files
    for p in (
        REPO / "core" / "engine" / "brand_overview.py",
        REPO / "core" / "console" / "brand_overview_routes.py",
        UI_DIR / "screens" / "brand_overview.js",
        UI_DIR / "screens" / "brand_overview.css",
        REPO / "core" / "test" / "test_brand_overview.py",
    ):
        text = p.read_text(encoding="utf-8")
        assert "\u2014" not in text, f"Em dash found in {p}"


def test_overview_without_dates_asks_the_founder_report_for_its_own_window(tmp_path, monkeypatch):
    """The Town screen reads the overview with no dates. Its founder headline covers the overview's own window (the
    last 30 days of data), never every day since the first order: that report holds every order of a large store."""
    from core.console import founder_routes
    root = _seed_brand(tmp_path, days=10)
    asked = []
    monkeypatch.setattr(founder_routes, "founder_on", lambda r: True)
    monkeypatch.setattr(founder_routes, "build_report", lambda r, start=None, end=None: asked.append((start, end)) or {"enabled": False, "why": "x"})
    ov = brand_overview.get_brand_overview(root, pulse=False)
    assert asked == [(ov["from"], ov["to"])] and asked[0][0] and asked[0][1]
    asked.clear()
    brand_overview.get_brand_overview(root, frm="2026-10-02", to="2026-10-05", pulse=False)
    assert asked == [("2026-10-02", "2026-10-05")]
