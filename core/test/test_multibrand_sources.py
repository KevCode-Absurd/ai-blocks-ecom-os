"""Tests for multi-brand in-app creation, write-only .env saving, CSV/logo upload, and Shiprocket read-only pull."""

from __future__ import annotations

import base64
import json
from datetime import date
from pathlib import Path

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
