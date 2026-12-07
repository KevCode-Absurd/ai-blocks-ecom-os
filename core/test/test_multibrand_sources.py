"""Tests for multi-brand in-app creation, write-only .env saving, CSV/logo upload, and Shiprocket read-only pull."""

from __future__ import annotations

import base64
import json
from datetime import date

import pandas as pd
import pytest

from core.connect import connections, shiprocket
from core.console import sources
from core.pack import setup


def test_shiprocket_pull_strips_pii_and_maps_statuses(tmp_path):
    root = tmp_path / "brand-sr"
    (root / "inputs").mkdir(parents=True)
    calls = []

    def tr(method, url, headers, body):
        calls.append((method, url, dict(headers)))
        if url.endswith("/auth/login"):
            assert method == "POST" and body["email"] == "api@example.com"
            return {"token": "tok-123"}
        assert method == "GET" and headers.get("Authorization") == "Bearer tok-123"
        return {
            "data": [
                {
                    "channel_order_id": "#1001",
                    "customer_name": "Secret Person",
                    "customer_phone": "9999999999",
                    "customer_address": "123 Private Street",
                    "customer_pincode": "560001",
                    "customer_city": "Bengaluru",
                    "customer_state": "Karnataka",
                    "customer_country": "IN",
                    "payment_method": "COD",
                    "created_at": "2026-11-20 10:00:00",
                    "shipments": {
                        "status": "RTO DELIVERED",
                        "courier": "Delhivery Surface",
                        "shipped_date": "2026-11-21",
                        "rto_delivered_date": "2026-11-27",
                        "cost": "145.50",
                    },
                },
                {
                    "channel_order_id": "#1002",
                    "customer_pincode": "400001",
                    "customer_city": "Mumbai",
                    "customer_state": "Maharashtra",
                    "payment_method": "Prepaid",
                    "created_at": "2026-11-22 11:00:00",
                    "shipments": {"status": "DELIVERED", "courier": "BlueDart", "delivered_date": "2026-11-25", "cost": "92"},
                },
            ],
            "meta": {"pagination": {"total_pages": 1}},
        }

    res = shiprocket.pull(root, "api@example.com", "secret-pw", transport=tr, today=date(2026, 11, 30))
    assert res["pulled"] == 2 and res["total_rows"] == 2
    csv_text = (root / "inputs" / "shipments.csv").read_text(encoding="utf-8")
    assert "Secret Person" not in csv_text and "9999999999" not in csv_text and "Private Street" not in csv_text
    df = pd.read_csv(root / "inputs" / "shipments.csv", dtype=str)
    by_id = df.set_index("order_id").to_dict("index")
    assert by_id["1001"]["status"] == "rto" and by_id["1001"]["payment_mode"] == "cod" and by_id["1001"]["pincode"] == "560001"
    assert by_id["1002"]["status"] == "delivered" and by_id["1002"]["payment_mode"] == "prepaid"


def test_save_env_and_uploads_keep_secrets_private_and_clean_csvs(tmp_path):
    root = tmp_path / "brand-up"
    (root / "inputs").mkdir(parents=True)
    res = sources.save_env(root, {"secrets": {"SHOPIFY_ACCESS_TOKEN": "shpat_secret_123", "SHIPROCKET_EMAIL": "ops@example.com"}})
    assert res["ok"] is True
    assert set(res["saved"]) == {"SHOPIFY_ACCESS_TOKEN", "SHIPROCKET_EMAIL"}
    assert "shpat_secret_123" not in json.dumps(res)
    env_map = connections.env(root)
    assert env_map["SHOPIFY_ACCESS_TOKEN"] == "shpat_secret_123" and env_map["SHIPROCKET_EMAIL"] == "ops@example.com"

    with pytest.raises(ValueError):
        sources.save_env(root, {"secrets": {"BAD_KEY": "nope"}})

    # COGS CSV upload with flexible column names
    c_res = sources.upload_file(root, {
        "target": "cogs_csv",
        "filename": "my_costs.csv",
        "content_text": "Variant SKU,Landed Cost,Product Group\nSKU-1,420,Bags\nSKU-2,650,Accessories\n",
    })
    assert c_res["rows"] == 2 and (root / "inputs" / "sku_cogs.csv").exists()

    # Shipments CSV upload strips PII
    s_res = sources.upload_file(root, {
        "target": "shipments_csv",
        "filename": "shiprocket_export.csv",
        "content_text": "Order ID,Customer Name,Phone,Delivery Pincode,Status,Payment Method\n#501,Jane Doe,9876543210,110001,Delivered,Prepaid\n",
    })
    assert s_res["rows"] == 1
    stxt = (root / "inputs" / "shipments.csv").read_text(encoding="utf-8")
    assert "Jane Doe" not in stxt and "9876543210" not in stxt and "501" in stxt

    # Brand logo SVG upload
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/></svg>'
    l_res = sources.upload_file(root, {
        "target": "brand_logo",
        "filename": "mark.svg",
        "content_b64": base64.b64encode(svg).decode("ascii"),
    })
    assert l_res["path"] == "logo.svg" and (root / "logo.svg").read_bytes() == svg

    # Arbitrary custom dataset upload (open-ended flexibility)
    cust_res = sources.upload_file(root, {
        "target": "custom_csv",
        "filename": "razorpay_settlements.csv",
        "content_text": "date,gross,fee,net\n2026-11-30,10000,200,9800\n",
    })
    assert cust_res["path"] == "inputs/custom/razorpay_settlements.csv"
    assert (root / "inputs" / "custom" / "razorpay_settlements.csv").exists()


def test_create_brand_from_ui_supports_minimal_and_flexible_sources(tmp_path):
    # Minimal repo scaffold matching core.pack.init
    repo = tmp_path / "repo"
    (repo / "clients").mkdir(parents=True)
    (repo / "agency").mkdir(parents=True)
    # Minimal brand (only brand_name!)
    r1 = setup.create_brand_from_ui(repo, {"brand_name": "Demo Studio"})
    assert r1["ok"] is True and r1["brand"] == "demo-studio"
    assert (repo / "clients" / "demo-studio" / "workspace.yaml").exists()
    assert (repo / "clients" / "demo-studio" / "connections.yaml").exists()

    # Second brand with Shopify + Shiprocket + COGS Sheet + Margin Estimate + Secrets
    r2 = setup.create_brand_from_ui(repo, {
        "brand_name": "Lumen Goods",
        "website": "https://lumengoods.example",
        "currency": "INR",
        "market": "india_cod_heavy",
        "meta_account_id": "123456789",
        "meta_route": "mcp",
        "store_platform": "shopify",
        "store_route": "shopify_api",
        "store_domain": "lumen-goods.myshopify.com",
        "costs_route": "google_sheet",
        "cogs_sheet": "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/edit",
        "avg_margin_pct": 58,
        "shipping_provider": "shiprocket",
        "shipping_via": "api_key",
        "secrets": {
            "SHOPIFY_ACCESS_TOKEN": "shpat_test_999",
            "SHIPROCKET_EMAIL": "sr@lumengoods.example",
            "SHIPROCKET_PASSWORD": "sr-secret-password",
        },
    })
    assert r2["brand"] == "lumen-goods"
    ws = repo / "clients" / "lumen-goods"
    cn = connections.load(ws)
    assert cn["meta"]["route"] == "mcp" and cn["meta"]["account_id"] == "act_123456789"
    assert cn["store"]["route"] == "shopify_api" and cn["store"]["domain"] == "lumen-goods.myshopify.com"
    assert cn["costs"]["route"] == "google_sheet" and cn["costs"]["google_sheet_id"] == "1AbCdEfGhIjKlMnOpQrStUvWxYz123456"
    assert cn["shipping"]["provider"] == "shiprocket" and cn["shipping"]["via"] == "api_key"
    ev = connections.env(ws)
    assert ev["SHOPIFY_ACCESS_TOKEN"] == "shpat_test_999" and ev["SHIPROCKET_EMAIL"] == "sr@lumengoods.example"
    assert (ws / "inputs" / "category_margins.csv").exists()
    assert (ws / "brand_brain" / "09_economics.md").exists()
    # Both brands listed in setup.brands()
    bl = setup.brands(ws)
    assert {b["id"] for b in bl["brands"]} == {"demo-studio", "lumen-goods"}
    assert bl["mode"] == "agency"


def test_e2e_multibrand_http_lifecycle_and_caching(tmp_path):
    """Full HTTP E2E: create brands (WooCommerce + minimal), upload CSV/logo, save secrets, switch brands, verify warm X-Cache."""
    import threading
    import urllib.request
    from core.console import serve

    repo = tmp_path / "repo"
    (repo / "clients").mkdir(parents=True)
    (repo / "agency").mkdir(parents=True)
    first = setup.create_brand_from_ui(repo, {"brand_name": "Alpha Brand"})
    ws_alpha = repo / "clients" / first["brand"]

    srv = serve.make_server(ws_alpha, port=0, host="127.0.0.1")
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"

    def req(path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        r = urllib.request.Request(base + path, data=data, headers=headers, method="POST" if body is not None else "GET")
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))

    try:
        # 1. Warm cache check on /api/sources, /api/setup, /api/models
        st1, h1, _ = req("/api/sources")
        st2, h2, _ = req("/api/sources")
        assert st1 == 200 and st2 == 200
        assert h2.get("X-Cache") == "hit"

        # 2. Dry-run preview on /api/sources/add must NOT clear warm cache
        st_p, _, pv = req("/api/sources/add", {"kind": "store", "route": "woocommerce", "fields": {"domain": "shop.example"}, "save": False})
        assert st_p == 200 and pv.get("saved") is False
        st3, h3, _ = req("/api/sources")
        assert st3 == 200 and h3.get("X-Cache") == "hit"

        # 3. Create a second brand (WooCommerce + Delhivery) over HTTP and confirm auto-switch
        st_c, _, created = req("/api/brands/create", {
            "brand_name": "Beta Goods",
            "store_platform": "woocommerce",
            "store_route": "woocommerce_api",
            "store_domain": "betagoods.example",
            "shipping_provider": "delhivery",
            "shipping_via": "api_key",
            "secrets": {"WOO_CONSUMER_KEY": "ck_beta_1", "WOO_CONSUMER_SECRET": "cs_beta_2"},
        })
        assert st_c == 200 and created["brand"] == "beta-goods"
        assert created["brands"]["current"] == "beta-goods"

        # 4. Upload custom CSV into Beta Goods over HTTP (isolated from Alpha Brand)
        st_u, _, up = req("/api/sources/upload", {
            "target": "custom_csv",
            "filename": "payouts.csv",
            "content_text": "date,net\n2026-11-30,5000\n",
        })
        assert st_u == 200 and up["path"] == "inputs/custom/payouts.csv"
        assert (repo / "clients" / "beta-goods" / "inputs" / "custom" / "payouts.csv").exists()
        assert not (ws_alpha / "inputs" / "custom" / "payouts.csv").exists()

        # 5. Switch back to Alpha Brand cleanly
        st_sw, _, sw = req("/api/brands/switch", {"brand": "alpha-brand"})
        assert st_sw == 200 and sw["current"] == "alpha-brand"
    finally:
        srv.shutdown()
        srv.server_close()


def test_brand_isolation_header_and_live_today_state(tmp_path):
    """Switching brands updates X-Brand-Id immediately and keeps live_today refresh state isolated per brand."""
    import threading
    from urllib.request import Request, urlopen
    from core.console import live_today
    from core.console.serve import make_server

    setup.create_brand_from_ui(tmp_path, {"brand_name": "Alpha Brand", "currency": "INR"})
    setup.create_brand_from_ui(tmp_path, {"brand_name": "Beta Brand", "currency": "INR"})
    a_root = tmp_path / "clients" / "alpha-brand"
    b_root = tmp_path / "clients" / "beta-brand"

    # Per-brand live_today state never bleeds across brands
    live_today._set_state(a_root, state="running", message="Syncing Alpha")
    assert live_today.snapshot(a_root)["state"] == "running"
    assert live_today.snapshot(b_root)["state"] == "idle"
    assert live_today.snapshot(b_root)["message"] is None

    srv = make_server(a_root, port=0, host="127.0.0.1")
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urlopen(f"{base}/api/brand") as r:
            assert r.headers.get("X-Brand-Id") == "alpha-brand"
        req = Request(
            f"{base}/api/brands/switch",
            data=json.dumps({"brand": "beta-brand"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as r:
            assert r.headers.get("X-Brand-Id") == "beta-brand"
        with urlopen(f"{base}/api/brand") as r:
            assert r.headers.get("X-Brand-Id") == "beta-brand"
    finally:
        srv.shutdown()
        srv.server_close()
