"""Unit, integration, HTTP route & truth-gate tests for Google Ads Media Buying Desk (T7.3).

Uses synthetic `example-brand` / `brand-01` fixtures under `tmp_path` only (Brand Wall clean).
Enforces zero Unicode em dashes (\\u2014) across all generated outputs and routes.
"""

from __future__ import annotations

import csv
import io
import json
import threading
from datetime import date, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

import duckdb
import pandas as pd
import pytest

from core.connect import ad_channels
from core.console import access, desk_routes, google_ads_routes, serve as sv
from core.engine import brand_brain, brand_overview, google_ads_desk

REPO = Path(__file__).resolve().parents[2]


def _assert_no_em_dash(obj, label: str = "payload") -> None:
    if isinstance(obj, (bytes, bytearray)):
        txt = obj.decode("utf-8", errors="replace")
    elif isinstance(obj, str):
        txt = obj
    else:
        txt = json.dumps(obj, ensure_ascii=False, default=str)
    assert "\u2014" not in txt, f"Unicode em dash found in {label}"


def _seed_store_meta_brand(
    tmp_path: Path,
    *,
    slug: str = "example-brand",
    with_ga4: bool = False,
    with_brand_brain: bool = True,
    legacy_brain: bool = False,
    days: int = 10,
) -> Path:
    """Create a synthetic D2C brand with Meta + Store orders (and optional GA4 / Brand Brain)."""
    root = tmp_path / slug
    (root / "inputs").mkdir(parents=True, exist_ok=True)
    (root / "connections.yaml").write_text(
        "# Brand connections\nmeta:\n  route: api\n  account_id: act_1000001\nstore:\n  route: csv_drop\n",
        encoding="utf-8",
    )

    start = date(2026, 10, 1)
    dates_list = [start + timedelta(days=i) for i in range(days)]

    meta_rows = []
    order_rows = []
    ga4_traffic = []
    ga4_funnel = []

    for i, d in enumerate(dates_list):
        # Meta spend 1000/day, attributed revenue 3000/day
        meta_rows.append({
            "date": d,
            "level": "account",
            "spend": 1000.0,
            "impressions": 40000,
            "reach": 32000,
            "clicks": 800,
            "link_clicks": 600,
            "purchases": 8.0,
            "purchase_value": 3000.0,
            "lpv": 450,
            "add_to_cart": 60,
            "initiate_checkout": 24,
            "is_promo_day": False,
            "attribution_setting": "7d_click_1d_view",
        })
        # Store orders: 10 orders/day at 500 = 5,000/day revenue; cogs = 300 -> GP 200 (40% gross margin -> 2.50x b/e)
        for k in range(10):
            oid = f"EX-{i:02d}-{k:02d}"
            order_rows.append({
                "order_id": oid,
                "line_id": f"{oid}-1",
                "order_date": d,
                "order_ts": pd.Timestamp(d),
                "quantity": 1,
                "price": 500.0,
                "discount": 0.0,
                "net_revenue": 500.0,
                "gross_sales": 500.0,
                "returned": False,
                "refund": 0.0,
                "cogs": 300.0,
                "unit_cogs": 300.0,
                "product_gp": 200.0,
                "order_costs": 0.0,
                "returns_loss": 0.0,
                "gross_profit": 200.0,
                "margin_mode": "POAS_EXACT",
                "is_promo_day": False,
                "shipping_cost": 0.0,
                "fee": 0.0,
                "customer_key": f"cust-{i}-{k}",
                "status": "completed",
                "utm_source": "facebook" if k < 6 else "",
                "utm_medium": "paid" if k < 6 else "",
            })

        if with_ga4:
            ga4_traffic.extend([
                {
                    "date": d,
                    "source_medium": "google / organic",
                    "source": "google",
                    "medium": "organic",
                    "campaign": "(organic)",
                    "channel": "organic_search",
                    "sessions": 120,
                    "engaged_sessions": 84,
                    "add_to_carts": 15,
                    "checkouts": 8,
                    "purchases": 3,
                    "revenue": 1500.0,
                },
                {
                    "date": d,
                    "source_medium": "google / cpc",
                    "source": "google",
                    "medium": "cpc",
                    "campaign": "Search - NonBrand",
                    "channel": "paid_search",
                    "sessions": 80,
                    "engaged_sessions": 56,
                    "add_to_carts": 12,
                    "checkouts": 6,
                    "purchases": 2,
                    "revenue": 1000.0,
                },
                {
                    "date": d,
                    "source_medium": "facebook / paid",
                    "source": "facebook",
                    "medium": "paid",
                    "campaign": "Meta Broad",
                    "channel": "meta_paid",
                    "sessions": 400,
                    "engaged_sessions": 220,
                    "add_to_carts": 30,
                    "checkouts": 15,
                    "purchases": 5,
                    "revenue": 2500.0,
                },
            ])
            ga4_funnel.append({
                "date": d,
                "device": "mobile",
                "sessions": 600,
                "engaged_sessions": 360,
                "add_to_cart": 57,
                "begin_checkout": 29,
                "ecommerce_purchases": 10,
                "revenue": 5000.0,
            })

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
                   sum(gross_profit)::DOUBLE AS gross_profit
            FROM ol
            GROUP BY order_date
            ORDER BY order_date
            """
        )
        if with_ga4:
            gt = pd.DataFrame(ga4_traffic)
            gf = pd.DataFrame(ga4_funnel)
            gl = pd.DataFrame([
                {
                    "landing_page": "/products/insulated-tumbler",
                    "source_medium": "google / organic",
                    "channel": "organic_search",
                    "is_meta_paid": "false",
                    "sessions": 950,
                    "engaged_sessions": 720,
                    "engagement_rate": 0.7579,
                    "purchases": 28,
                    "revenue": 14000.0,
                },
                {
                    "landing_page": "/collections/bottles",
                    "source_medium": "google / cpc",
                    "channel": "paid_search",
                    "is_meta_paid": "false",
                    "sessions": 420,
                    "engaged_sessions": 290,
                    "engagement_rate": 0.6905,
                    "purchases": 11,
                    "revenue": 5500.0,
                },
            ])
            con.register("gt", gt)
            con.register("gf", gf)
            con.register("gl", gl)
            con.execute("CREATE TABLE ga4.traffic_daily AS SELECT * FROM gt")
            con.execute("CREATE TABLE ga4.funnel_daily AS SELECT * FROM gf")
            con.execute("CREATE TABLE ga4.landing_pages AS SELECT * FROM gl")
    finally:
        con.close()

    if with_brand_brain:
        brand_brain.ensure_structure(root)
        (root / "brand_brain.json").write_text(
            json.dumps({
                "schema_version": "0.1",
                "brand_id": slug,
                "identity": {
                    "name": "Northpeak Gear",
                    "store_domain": "northpeak.example",
                    "currency": "INR",
                    "category": "insulated drinkware",
                },
                "catalog": {
                    "hero_skus": ["Northpeak Steel Tumbler 500ml"],
                    "gateway_skus": ["Northpeak Silicone Lid Set"],
                },
                "economics": {
                    "category_margins_pct": {"default": 40.0},
                },
            }),
            encoding="utf-8",
        )
        if legacy_brain:
            bb = root / "brand_brain"
            (bb / "01_identity.md").write_text("# Identity\n- **Category**: Insulated Drinkware\n", encoding="utf-8")
            (bb / "03_products_offer.md").write_text(
                "# Products\n### Northpeak Steel Tumbler 500ml\n- Price: 500\n",
                encoding="utf-8",
            )
            (bb / "04_avatars.md").write_text(
                "# Avatars\n- **Pain**: Travel mugs leak inside commuter laptop bags\n",
                encoding="utf-8",
            )
            (bb / "05_competitors.md").write_text(
                "# Competitors\n| Competitor | URL |\n|---|---|\n| PeakFlask | peakflask.example |\n| UrbanSip | urbansip.example |\n",
                encoding="utf-8",
            )
        else:
            brand_brain.write_file(
                root,
                "brand-guidelines.md",
                (
                    "# Brand Guidelines: Northpeak Gear\n\n"
                    "## Brand Overview\n\n"
                    "- **Website**: https://northpeak.example\n"
                    "- **Category**: Insulated drinkware\n\n"
                    "## Unique Selling Propositions\n\n"
                    "1. Leakproof silicone gasket for laptop bags\n"
                    "2. 18 hour cold hold stainless steel 304\n"
                    "3. Dishwasher safe powder coat\n"
                ),
            )
            brand_brain.write_file(
                root,
                "products-and-positioning.md",
                (
                    "# Products & Positioning: Northpeak Gear\n\n"
                    "## Pricing Summary\n\n"
                    "| Metric | Value |\n|---|---|\n| Hero product | Northpeak Steel Tumbler 500ml |\n\n"
                    "## Product Catalog\n\n"
                    "### Northpeak Steel Tumbler 500ml\n"
                    "- **Price**: 500\n"
                    "- **What it is**: 500ml stainless steel leakproof commuter tumbler\n"
                    "- **Key features**: Leakproof gasket, 18h cold hold, Cobalt Blue matte finish\n"
                    "- **Core benefit**: Zero bag spills on daily commute\n"
                ),
            )
            brand_brain.write_file(
                root,
                "customer-avatars.md",
                (
                    "# Customer Avatars: Northpeak Gear\n\n"
                    '## Avatar 1: "Daily Commuters"\n'
                    "*Represents approximately 70% of the customer base | Emotional intensity: high*\n\n"
                    "### Grounded In\n"
                    '- "Never leaked once beside my MacBook." (Rohan K, verified)\n'
                    '- "Ice lasted from morning metro to evening gym." (Meera S, verified)\n\n'
                    "### Why They Buy This Product\n"
                    "- **Primary pain point**: Travel tumblers leak onto laptops\n"
                ),
            )
            brand_brain.write_file(
                root,
                "competitors.md",
                (
                    "# Competitors: Northpeak Gear\n\n"
                    "## Competitive Landscape\n\n"
                    "| Competitor | URL | Positioning |\n"
                    "|---|---|---|\n"
                    "| PeakFlask | peakflask.example | Outdoor adventure bottles |\n"
                    "| UrbanSip | urbansip.example | Budget travel mugs |\n"
                ),
            )
    return root


# ------------------------------------------------------------------ 1. Zero-Confounding Truth Gate & GA4-Only

def test_unconnected_brand_truth_gate_returns_none_and_never_copies_meta(tmp_path):
    root = _seed_store_meta_brand(tmp_path, with_ga4=False)

    st = google_ads_desk.get_connection_status(root)
    assert st["status"] == "not_connected"
    assert st["has_google_ads"] is False
    assert st["has_ga4"] is False
    assert st["api_configured"] is False
    assert len(st["env_slots"]) == 5
    assert all(slot["set"] is False for slot in st["env_slots"])

    ov_plat = google_ads_desk.get_overview(root, frm="2026-10-01", to="2026-10-10", revenue_mode="platform")
    assert ov_plat["status"] == "not_connected"
    assert ov_plat["campaigns"] == []
    assert ov_plat["series"] == []
    assert ov_plat["brand_vs_nonbrand"] is None
    assert ov_plat["retail_stack"] == []
    for k in (
        "spend", "impressions", "clicks", "conversions", "conversion_value",
        "roas", "poas", "cpc", "ctr", "cpa", "margin_adjusted_profit",
        "display_revenue", "display_roas",
    ):
        assert ov_plat["kpis"][k] is None, f"{k} must be None when unconnected"
    # Store context preserves real Store revenue without leaking into Google KPIs
    assert ov_plat["store_context"]["store_revenue"] == 50000.0
    assert ov_plat["empty_state_guide"] is not None

    ov_all = google_ads_desk.get_overview(root, frm="2026-10-01", to="2026-10-10", revenue_mode="overall")
    assert ov_all["kpis"]["spend"] is None
    assert ov_all["kpis"]["conversion_value"] is None
    assert ov_all["kpis"]["display_revenue"] == 50000.0
    assert ov_all["kpis"]["display_roas"] is None
    _assert_no_em_dash(ov_plat)
    _assert_no_em_dash(ov_all)


def test_ga4_only_state_keeps_google_kpis_none_with_real_ga4_bridge(tmp_path):
    root = _seed_store_meta_brand(tmp_path, with_ga4=True)

    ov = google_ads_desk.get_overview(root, frm="2026-10-01", to="2026-10-10")
    assert ov["status"] == "ga4_only"
    assert ov["has_google_ads"] is False
    assert ov["has_ga4"] is True
    assert ov["campaigns"] == []
    for k in ("spend", "impressions", "clicks", "conversions", "conversion_value", "roas", "poas", "cpc", "ctr", "cpa"):
        assert ov["kpis"][k] is None

    gb = ov["ga4_bridge"]
    assert gb["connected"] is True
    assert gb["google_search"]["sessions"] == 2000  # (120 + 80) * 10
    assert gb["google_search"]["purchases"] == 50    # (3 + 2) * 10
    assert gb["google_cpc"]["sessions"] == 800
    assert gb["google_organic"]["sessions"] == 1200
    assert gb["site_baseline"]["sessions"] == 6000
    assert len(gb["top_landing_pages"]) == 2
    assert gb["top_landing_pages"][0]["landing_page"] == "/products/insulated-tumbler"
    _assert_no_em_dash(ov)


# ------------------------------------------------------------------ 2. CSV Import, Normalization & DuckDB / Overview Sync

def test_csv_imports_normalize_google_ui_exports_and_update_warehouse(tmp_path):
    root = _seed_store_meta_brand(tmp_path, with_ga4=True)

    # Campaigns CSV with 2-row Google Ads UI banner header, Total summary row, currency/comma formatting
    campaigns_csv = (
        "Campaign report\n"
        "Oct 1, 2026 - Oct 10, 2026\n"
        "Campaign,Campaign type,Day,Cost,Impr.,Clicks,Conversions,Conv. value\n"
        'Northpeak - Brand Search,Search,2026-10-01,"₹1,000.00","5,000",200,10.00,"₹6,000.00"\n'
        'PMax - Core Catalog,Performance Max,2026-10-02,"₹3,000.00","25,000",400,10.00,"₹9,000.00"\n'
        'Standard Shopping - Margin Hero,Shopping,2026-10-03,"₹1,000.00","10,000",200,5.00,"₹5,000.00"\n'
        'Total: Account,,--,"₹5,000.00","40,000",800,25.00,"₹20,000.00"\n'
    )
    res_c = google_ads_desk.import_google_csv(root, "campaigns", campaigns_csv)
    assert res_c["ok"] is True
    assert res_c["rows"] == 3
    assert res_c["warehouse"]["rebuilt"] is True
    assert (root / "inputs" / "google_ads" / "campaigns.csv").is_file()
    assert (root / ad_channels.GOOGLE_FILE).is_file()

    # Check DuckDB main.channel_spend and Brand Overview parity
    con = duckdb.connect(str(root / "warehouse.duckdb"), read_only=True)
    try:
        db_sum = con.execute("SELECT sum(spend), sum(conversion_value) FROM main.channel_spend WHERE channel='google_ads'").fetchone()
    finally:
        con.close()
    assert db_sum == pytest.approx((5000.0, 20000.0))

    bo = brand_overview.get_brand_overview(root, frm="2026-10-01", to="2026-10-10")
    assert bo["google_state"] == "connected"
    assert bo["google"]["spend"] == pytest.approx(5000.0)
    assert bo["google"]["revenue"] == pytest.approx(20000.0)
    assert bo["google"]["roas"] == pytest.approx(4.0)

    # Check Google Overview KPIs, POAS (40% margin on 20,000 = 8,000 GP -> POAS 1.60x), Retail Stack & Brand Cannibalisation
    ov = google_ads_desk.get_overview(root, frm="2026-10-01", to="2026-10-10", revenue_mode="platform")
    assert ov["status"] == "connected"
    assert ov["kpis"]["spend"] == pytest.approx(5000.0)
    assert ov["kpis"]["impressions"] == 40000
    assert ov["kpis"]["clicks"] == 800
    assert ov["kpis"]["conversions"] == pytest.approx(25.0)
    assert ov["kpis"]["conversion_value"] == pytest.approx(20000.0)
    assert ov["kpis"]["roas"] == pytest.approx(4.0)
    assert ov["kpis"]["poas"] == pytest.approx(1.6)
    assert ov["kpis"]["margin_adjusted_profit"] == pytest.approx(3000.0)
    assert ov["kpis"]["cpc"] == pytest.approx(6.25)
    assert ov["kpis"]["ctr"] == pytest.approx(2.0)
    assert ov["kpis"]["cpa"] == pytest.approx(200.0)
    assert ov["kpis"]["display_revenue"] == pytest.approx(20000.0)

    # Brand search has 10/25 = 40% conversions AND PMax lacks saved brand exclusions -> cannibalization_risk True
    assert ov["brand_vs_nonbrand"]["cannibalization_risk"] is True
    assert ov["brand_vs_nonbrand"]["brand"]["conversion_share_pct"] == pytest.approx(40.0)

    stack_map = {b["bucket"]: b for b in ov["retail_stack"]}
    assert stack_map["search_brand"]["spend"] == pytest.approx(1000.0)
    assert stack_map["pmax"]["spend"] == pytest.approx(3000.0)
    assert stack_map["standard_shopping"]["spend"] == pytest.approx(1000.0)

    # Search terms CSV with banner + "< 10" + "--" + currency symbols
    st_csv = (
        "Search terms report\n"
        "Search term,Match type,Campaign,Ad group,Impr.,Clicks,CTR,Cost,Conversions,Conv. value\n"
        "northpeak tumbler vs peakflask,Phrase,NonBrand Search,Comparison,400,25,6.25%,₹320.00,1,₹500.00\n"
        "free steel tumbler diy,Broad,NonBrand Search,Generic, < 10,12,--,₹250.00,0,--\n"
        "northpeak tumbler official,Exact,Brand Search,Brand,300,30,10%,₹150.00,5,₹2500.00\n"
        "is northpeak worth it,Phrase,NonBrand Search,Objections,220,18,8.18%,₹180.00,0,0\n"
    )
    res_st = google_ads_desk.import_google_csv(root, "search_terms", st_csv)
    assert res_st["ok"] is True and res_st["rows"] == 4

    # Keywords CSV
    kw_csv = (
        "Keyword,Match type,Campaign,Ad group,Status,Quality score,Max. CPC,Impr.,Clicks,Cost,Conversions,Conv. value\n"
        "buy steel tumbler,Exact,NonBrand Search,Core,Enabled,8,₹25.00,600,45,₹450.00,4,₹2000.00\n"
        "peakflask alternative,Phrase,Competitor,Rivals,Enabled,--,₹30.00,150,10,₹120.00,0,0\n"
    )
    res_kw = google_ads_desk.import_google_csv(root, "keywords", kw_csv)
    assert res_kw["ok"] is True and res_kw["rows"] == 2

    # Ads assets CSV with separate Headline 1..4 & Description 1..2 columns
    ads_csv = (
        "Campaign,Ad group,Ad type,Headline 1,Headline 2,Headline 3,Headline 4,Description 1,Description 2,Final URL,Ad strength,Impr.,Clicks,Cost,Conversions,Conv. value\n"
        "NonBrand Search,Core,Responsive search ad,Buy Steel Tumbler Today,Northpeak 18h Cold Hold,Best Quality,This Headline Exceeds Thirty Characters Easily,Leakproof commuter tumbler keeps water cold for 18 hours with silicone gasket.,Shop Northpeak now for free shipping across India.,https://northpeak.example/tumbler,Average,1000,60,₹400.00,3,₹1500.00\n"
    )
    res_ad = google_ads_desk.import_google_csv(root, "ads_assets", ads_csv)
    assert res_ad["ok"] is True and res_ad["rows"] == 1

    # Feed CSV
    feed_csv = (
        "id,title,price,availability,condition,gtin,brand,product_type,status\n"
        "NP-500-CB,Northpeak Steel Tumbler 500ml Cobalt Blue Leakproof,500 INR,in_stock,new,8901234567890,Northpeak Gear,Home > Drinkware > Insulated Tumbler,active\n"
    )
    res_fd = google_ads_desk.import_google_csv(root, "feed", feed_csv)
    assert res_fd["ok"] is True and res_fd["rows"] == 1
    _assert_no_em_dash(ov)


# ------------------------------------------------------------------ 3. API Connect & Mocked Transport Sync

def test_save_connection_and_sync_with_mocked_transport(tmp_path):
    root = _seed_store_meta_brand(tmp_path, with_ga4=False)

    # Without credentials or customer_id, sync fails cleanly without crashing
    missing = google_ads_desk.sync_google_ads(root, today=date(2026, 10, 15))
    assert missing["ok"] is False
    assert "Missing Google Ads API credentials" in missing["reason"]

    # Save connection config (creates .bak and NEVER leaks secrets into connections.yaml)
    conn_res = google_ads_desk.save_google_connection(
        root,
        {
            "customer_id": "123-456-7890",
            "route": "api",
            "history_days": 30,
            "lookback_days": 7,
            "developer_token": "DO_NOT_WRITE_TO_YAML",
            "secrets": {
                "GOOGLE_ADS_DEVELOPER_TOKEN": "dev_tok_secret",
                "GOOGLE_ADS_CLIENT_ID": "cid_secret",
                "GOOGLE_ADS_CLIENT_SECRET": "csec_secret",
                "GOOGLE_ADS_REFRESH_TOKEN": "rtok_secret",
                "GOOGLE_ADS_LOGIN_CUSTOMER_ID": "999-888-7777",
            },
        },
    )
    assert conn_res["ok"] is True
    assert (root / "connections.yaml.bak").is_file()
    yaml_txt = (root / "connections.yaml").read_text(encoding="utf-8")
    assert "meta:" in yaml_txt and "123-456-7890" in yaml_txt
    assert "DO_NOT_WRITE_TO_YAML" not in yaml_txt
    assert "dev_tok_secret" not in yaml_txt

    # Status reports booleans only and never secret values
    status = google_ads_desk.get_connection_status(root)
    assert status["api_configured"] is True
    assert status["has_api_keys"] is True
    status_dump = json.dumps(status)
    for sec in ("dev_tok_secret", "cid_secret", "csec_secret", "rtok_secret"):
        assert sec not in status_dump

    def mock_transport(method, url, headers, body):
        if url == ad_channels.TOKEN_URL:
            return {"access_token": "ya29.mock", "expires_in": 3600}
        q = (body or {}).get("query") or ""
        if "FROM campaign" in q:
            return {
                "results": [
                    {
                        "segments": {"date": "2026-10-08"},
                        "campaign": {"id": "701", "name": "Search - NonBrand Tumbler", "advertisingChannelType": "SEARCH"},
                        "metrics": {"costMicros": "1500000000", "impressions": "12000", "clicks": "300", "conversions": 6.0, "conversionsValue": 3000.0},
                    }
                ]
            }
        if "FROM search_term_view" in q:
            return {
                "results": [
                    {
                        "searchTermView": {"searchTerm": "insulated tumbler vs thermos"},
                        "segments": {"searchTermMatchType": "PHRASE"},
                        "campaign": {"name": "Search - NonBrand Tumbler"},
                        "adGroup": {"name": "Comparison"},
                        "metrics": {"impressions": "500", "clicks": "35", "ctr": 0.07, "costMicros": "250000000", "conversions": 1.0, "conversionsValue": 500.0},
                    }
                ]
            }
        if "FROM ad_group_ad" in q:
            return {
                "results": [
                    {
                        "campaign": {"name": "Search - NonBrand Tumbler"},
                        "adGroup": {"name": "Core"},
                        "adGroupAd": {
                            "adStrength": "GOOD",
                            "ad": {
                                "type": "RESPONSIVE_SEARCH_AD",
                                "finalUrls": ["https://northpeak.example/tumbler"],
                                "responsiveSearchAd": {
                                    "headlines": [{"text": "Northpeak 500ml Tumbler"}, {"text": "18h Cold Hold Steel"}],
                                    "descriptions": [{"text": "Leakproof commuter tumbler backed by 30-day returns."}],
                                },
                            },
                        },
                        "metrics": {"impressions": "500", "clicks": "30", "costMicros": "200000000", "conversions": 2.0, "conversionsValue": 1000.0},
                    }
                ]
            }
        return {"results": []}

    sync_res = google_ads_desk.sync_google_ads(root, transport=mock_transport, today=date(2026, 10, 11))
    assert sync_res["ok"] is True
    assert sync_res["pull"]["rows"] == 1
    assert sync_res["search_terms_rows"] == 1
    assert sync_res["ads_assets_rows"] == 1
    assert sync_res["warehouse"]["rebuilt"] is True
    assert (root / ad_channels.GOOGLE_FILE).is_file()
    assert (root / "inputs" / "google_ads" / "campaigns.csv").is_file()
    assert (root / "inputs" / "google_ads" / "search_terms.csv").is_file()
    assert (root / "inputs" / "google_ads" / "ads_assets.csv").is_file()

    ov = google_ads_desk.get_overview(root, frm="2026-10-01", to="2026-10-10")
    assert ov["status"] == "connected"
    assert ov["kpis"]["spend"] == pytest.approx(1500.0)
    assert ov["kpis"]["impressions"] == 12000
    assert ov["kpis"]["conversion_value"] == pytest.approx(3000.0)


# ------------------------------------------------------------------ 4. 4-Tier Blueprint, Search Term Mining, Negatives & Creative Handoff

def test_unconnected_blueprint_search_term_mining_negatives_and_creative_handoff(tmp_path):
    # Legacy Brand Brain layout also works cleanly when unconnected
    root = _seed_store_meta_brand(tmp_path, with_ga4=False, legacy_brain=True)

    bp = google_ads_desk.generate_keyword_blueprint(root, product="Northpeak Steel Tumbler 500ml", focus="commute")
    assert bp["ok"] is True
    assert bp["source"] == "brand_brain_blueprint"
    for tier_key in ("tier1_transactional", "tier2_comparison", "tier3_problem_aware", "tier4_competitor", "brand_defense"):
        assert len(bp["tiers"][tier_key]) >= 1
    assert len(bp["starter_negatives"]) >= 6
    assert (root / "outputs" / "google_ads_desk" / "keyword_blueprint.json").is_file()
    _assert_no_em_dash(bp)

    # Import search terms covering all 4 intent tiers + brand defense + irrelevant waste + objection queries
    st_csv = (
        "Search term,Match type,Campaign,Ad group,Impressions,Clicks,CTR,Cost,Conversions,Conv. value\n"
        "insulated tumbler vs thermos,Phrase,NonBrand,Comp,500,30,6%,300,1,500\n"
        "free diy insulated bottle tutorial,Broad,NonBrand,Gen,400,20,5%,250,0,0\n"
        "how to keep water cold for travel,Broad,NonBrand,Edu,320,18,5.6%,140,1,500\n"
        "urbansip reviews,Exact,Competitor,Comp,250,15,6%,180,0,0\n"
        "northpeak gear tumbler,Exact,Brand,Brand,350,40,11.4%,120,6,3000\n"
        "buy steel tumbler online,Exact,NonBrand,Trans,300,25,8.3%,200,3,1500\n"
        "northpeak vs peakflask,Phrase,NonBrand,Comp,220,14,6.4%,160,0,0\n"
    )
    google_ads_desk.import_google_csv(root, "search_terms", st_csv)
    kw_state = google_ads_desk.get_keywords_state(root)
    assert kw_state["tier_counts"]["tier2_comparison"] >= 1
    assert kw_state["tier_counts"]["tier3_problem_aware"] >= 1
    assert kw_state["tier_counts"]["irrelevant_waste"] >= 1
    assert kw_state["tier_counts"]["tier4_competitor"] >= 1
    assert kw_state["tier_counts"]["brand_defense"] >= 1
    assert kw_state["tier_counts"]["tier1_transactional"] >= 1
    assert any("vs" in o["query"].lower() for o in kw_state["objection_queries"])
    assert any("northpeak vs peakflask" == o["query"].lower() for o in kw_state["objection_queries"])
    assert any(c["term"] in ("free", "diy") for c in kw_state["negative_candidates"])

    # Save negative keywords + export Google Ads Editor CSV
    neg_res = google_ads_desk.save_negative_keywords(
        root,
        [
            {"term": "free", "match_type": "phrase", "campaign_scope": "Non-Brand Search", "reason": "Waste query", "approved": True},
            {"term": "[diy]", "campaign_scope": "Non-Brand Search", "reason": "DIY tutorials", "approved": True},
            {"term": "northpeak", "match_type": "phrase", "campaign_scope": "PMax", "reason": "Brand exclusion", "approved": True},
        ],
    )
    assert neg_res["ok"] is True and neg_res["count"] == 3
    csv_bytes, ctype, fname = google_ads_desk.export_negatives_csv(root)
    assert ctype == "text/csv; charset=utf-8"
    assert fname == "google_negative_keywords.csv"
    rows = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8"))))
    assert rows[0] == ["Campaign", "Ad Group", "Keyword", "Criterion Type"]
    assert ["Non-Brand Search", "", "free", "Negative Phrase"] in rows
    assert ["Non-Brand Search", "", "diy", "Negative Exact"] in rows
    _assert_no_em_dash(csv_bytes)

    # Send objection query to Creative Desk
    hand = google_ads_desk.send_objection_to_creative(root, query="northpeak vs peakflask", tier="tier2_comparison")
    assert hand["ok"] is True
    assert hand["handoffs_count"] == 1
    assert (root / "outputs" / "google_ads_desk" / "creative_handoff.json").is_file()
    _assert_no_em_dash(hand)


# ------------------------------------------------------------------ 5. Headline Audit, Title Optimizer, Guardrails & 5-Gate Checklist

def test_headline_analyzer_title_optimizer_and_5_gate_guardrails(tmp_path):
    root = _seed_store_meta_brand(tmp_path, with_ga4=True)

    # Headline analyzer: catches >30 char violation, >0.75 duplicate pair, generic weak line, angle gaps
    ha = google_ads_desk.analyze_past_headlines(
        root,
        headlines=[
            "Buy Steel Tumbler Today",
            "Buy Steel Tumbler Online",          # 3/4 word Jaccard vs "Buy Steel Tumbler Today" -> 0.6; let's test an >0.75 pair too:
            "Northpeak Steel Tumbler 500ml",
            "Northpeak Steel Tumbler 500ml",     # deduped by _coerce_lines, so test near-dup:
            "Buy Stainless Steel Tumbler Now",   # >30 chars (31)
            "Best Quality",                      # generic weak
            "18h Cold Hold Leakproof Lid",
            "18h Cold Hold Leakproof Lid!",      # punctuation stripped -> same tokens -> Jaccard 1.0 > 0.75
        ],
        descriptions=[
            "Leakproof commuter tumbler keeps drinks ice cold for 18 hours. Backed by 30-day returns.",
            "This description is intentionally padded far past the ninety character Google Ads limit to ensure the validator flags it cleanly.",
        ],
        bidding_keywords=["steel tumbler", "insulated bottle"],
    )
    assert ha["ok"] is True
    assert ha["over_limit_headlines"] == 1
    assert ha["over_limit_descriptions"] == 1
    assert len(ha["duplicates"]) >= 1
    assert "Best Quality" in ha["generic_weak"]
    assert "social_proof" in ha["missing_angles"]
    assert "offer" in ha["missing_angles"]
    assert 0 <= ha["score"] <= 100
    assert ha["keyword_inclusion_rate"] > 0
    _assert_no_em_dash(ha)

    # Product title optimizer across verticals (feed.csv takes priority + Brand Brain fallback)
    google_ads_desk.import_google_csv(
        root,
        "feed",
        "id,title,price,availability,condition,gtin,brand,product_type,status\n"
        "SKU-1,Northpeak Gear 500ml Cobalt Blue Stainless Steel Insulated Tumbler,500,in_stock,new,1234567890123,Northpeak Gear,Kitchen > Insulated Tumbler,active\n",
    )
    opt_gen = google_ads_desk.optimize_product_titles(root, vertical="general")
    assert opt_gen["ok"] is True and opt_gen["count"] >= 1
    item0 = opt_gen["items"][0]
    assert len(item0["optimized_title"]) <= 150
    assert item0["optimized_title"].startswith("Insulated Tumbler")
    assert item0["optimized_title"].endswith("Northpeak Gear")
    assert item0["first_70_score"] >= 70
    _assert_no_em_dash(opt_gen)

    for vert in ("jewelry_accessories", "fashion_apparel", "electronics", "seasonal"):
        res_v = google_ads_desk.optimize_product_titles(root, vertical=vert)
        assert res_v["vertical"] == vert
        assert all(len(x["optimized_title"]) <= 150 for x in res_v["items"])
        _assert_no_em_dash(res_v)

    # Margin-backed tROAS guardrails & 5-Gate Scaling Checklist
    # Store orders have 40% GM -> breakeven_roas = 2.50x, cold_start = 2.88x
    audit = google_ads_desk.get_audit_state(root)
    bg = audit["bidding_guardrails"]
    assert bg["gross_margin_ratio"] == pytest.approx(0.4, abs=0.01)
    assert bg["breakeven_roas"] == pytest.approx(2.5, abs=0.05)
    assert bg["cold_start_target_roas"] == pytest.approx(2.88, abs=0.05)
    assert len(audit["scaling_gates"]) == 5
    assert audit["scaling_gates"][0]["id"] == "feed_health"
    assert audit["scaling_gates"][0]["status"] == "pass"
    _assert_no_em_dash(audit)


# ------------------------------------------------------------------ 6. Routes, Roles, HTTP Download & Money Scrubber

def test_google_ads_routes_http_roles_and_nomoney_scrub(tmp_path, monkeypatch):
    root = _seed_store_meta_brand(tmp_path, with_ga4=True)
    google_ads_desk.import_google_csv(
        root,
        "campaigns",
        "Campaign,Campaign type,Day,Cost,Impr.,Clicks,Conversions,Conv. value\n"
        "Search - Brand,Search,2026-10-05,500,2500,120,6,3000\n",
    )

    desk_routes.load()
    expected_gets = [
        "desk/google/state",
        "desk/google/overview",
        "desk/google/keywords",
        "desk/google/keywords/negatives.csv",
        "desk/google/audit",
    ]
    for gp in expected_gets:
        assert gp in desk_routes.GET
        assert getattr(desk_routes.GET[gp], "nocache", False) is True

    expected_posts = {
        "desk/google/connect": "owner",
        "desk/google/import_csv": "editor",
        "desk/google/sync": "editor",
        "desk/google/keywords/blueprint": "editor",
        "desk/google/keywords/negatives": "editor",
        "desk/google/keywords/to_creative": "editor",
        "desk/google/audit/optimize_titles": "editor",
        "desk/google/audit/headlines": "editor",
    }
    for pp, role in expected_posts.items():
        assert pp in desk_routes.POST
        assert desk_routes.post_role(pp) == role

    # Direct viewer nomoney scrub verification
    ov_scrub = google_ads_routes.get_overview(root, {"from": "2026-10-01", "to": "2026-10-10"}, {"nomoney": True})
    assert ov_scrub["money_hidden"] is True
    assert "poas" not in ov_scrub["kpis"]
    assert "margin_adjusted_profit" not in ov_scrub["kpis"]
    assert "store_gross_profit" not in ov_scrub["store_context"]
    assert "breakeven_roas" not in ov_scrub["store_context"]
    assert "gross_margin_ratio" not in ov_scrub["store_context"]
    assert ov_scrub["kpis"]["spend"] == pytest.approx(500.0)
    assert ov_scrub["kpis"]["roas"] == pytest.approx(6.0)

    au_scrub = google_ads_routes.get_audit(root, {}, {"nomoney": True})
    assert au_scrub["money_hidden"] is True
    for k in ("gross_margin_ratio", "gross_margin_pct", "breakeven_roas", "cold_start_target_roas", "recommended_target_roas"):
        assert k not in au_scrub["bidding_guardrails"]

    # Real HTTP server roundtrip
    class _Srv(sv.ThreadingHTTPServer):
        pass

    _Srv.allow_reuse_address = True
    monkeypatch.setattr(sv, "ThreadingHTTPServer", _Srv)

    srv = sv.make_server(root, 0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        def _req(path: str, payload: dict | None = None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if payload is not None else {}
            req = Request(base + path, data=data, headers=headers, method="POST" if payload is not None else "GET")
            with urlopen(req) as resp:
                return resp.status, dict(resp.headers), resp.read()

        st, _, raw = _req("/api/desk/google/state")
        assert st == 200 and json.loads(raw)["status"] == "connected"

        st, _, raw = _req("/api/desk/google/overview?from=2026-10-01&to=2026-10-10&revenue_mode=platform")
        assert st == 200
        _assert_no_em_dash(raw)
        assert json.loads(raw)["kpis"]["spend"] == pytest.approx(500.0)

        st, _, raw = _req("/api/desk/google/overview?from=2026-10-01&to=2026-10-10&revenue_mode=overall")
        assert st == 200
        _assert_no_em_dash(raw)
        ov_all_http = json.loads(raw)
        assert ov_all_http["revenue_mode"] == "overall"
        assert ov_all_http["kpis"]["display_revenue"] == pytest.approx(50000.0)

        st, _, raw = _req(
            "/api/desk/google/import_csv",
            {"kind": "keywords", "csv_text": "Keyword,Match type,Campaign,Cost,Conversions\nbuy tumbler,Exact,NonBrand,120,2\n"},
        )
        assert st == 200 and json.loads(raw)["rows"] == 1

        st, _, raw = _req("/api/desk/google/sync", {})
        assert st == 200 and json.loads(raw)["ok"] is False

        st, _, raw = _req("/api/desk/google/connect", {"customer_id": "222-333-4444", "route": "csv"})
        assert st == 200 and json.loads(raw)["config"]["customer_id"] == "222-333-4444"

        st, _, raw = _req("/api/desk/google/keywords/blueprint", {"product": "Northpeak Steel Tumbler 500ml"})
        assert st == 200 and json.loads(raw)["ok"] is True

        st, _, raw = _req("/api/desk/google/keywords/negatives", {"items": [{"term": "free", "match_type": "phrase"}]})
        assert st == 200 and json.loads(raw)["count"] == 1

        st, hdrs, raw = _req("/api/desk/google/keywords/negatives.csv")
        assert st == 200
        assert "google_negative_keywords.csv" in hdrs.get("Content-Disposition", "")
        assert b"Negative Phrase" in raw
        _assert_no_em_dash(raw)

        st, _, raw = _req("/api/desk/google/keywords/to_creative", {"query": "northpeak vs peakflask", "tier": "tier2_comparison"})
        assert st == 200 and json.loads(raw)["ok"] is True

        st, _, raw = _req("/api/desk/google/keywords")
        assert st == 200 and len(json.loads(raw)["saved_negatives"]) == 1

        st, _, raw = _req("/api/desk/google/audit/optimize_titles", {"vertical": "general"})
        assert st == 200 and json.loads(raw)["count"] >= 1

        st, _, raw = _req("/api/desk/google/audit/headlines", {"headlines": ["Northpeak Steel Tumbler", "18h Cold Hold Leakproof"], "descriptions": ["Leakproof commuter tumbler."]})
        assert st == 200 and json.loads(raw)["ok"] is True

        st, _, raw = _req("/api/desk/google/audit")
        assert st == 200 and json.loads(raw)["total_gates"] == 5

        # HTTP viewer with see_money=False cannot see profit/margin/breakeven on overview or audit
        viewer = access.manage(root, "add", {"email": "viewer@example.com", "role": "viewer"}, "owner@example.com", port)
        access.manage(root, "money", {"email": "viewer@example.com", "see_money": False}, "owner@example.com", port)
        vkey = viewer["link"].split("?k=", 1)[1]
        with urlopen(Request(base + "/api/desk/google/overview?from=2026-10-01&to=2026-10-10", headers={"X-Console-Key": vkey})) as resp:
            v_ov = json.loads(resp.read().decode("utf-8"))
        assert v_ov["money_hidden"] is True
        assert "poas" not in v_ov["kpis"]
        assert "breakeven_roas" not in v_ov["store_context"]
        with urlopen(Request(base + "/api/desk/google/audit", headers={"X-Console-Key": vkey})) as resp:
            v_au = json.loads(resp.read().decode("utf-8"))
        assert v_au["money_hidden"] is True
        assert "breakeven_roas" not in v_au["bidding_guardrails"]
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)
