"""Store orders from any source (custom orders API, Shopify, WooCommerce) and the live Today read by route. No network."""

from __future__ import annotations

import json
import re
from datetime import date, datetime

import pandas as pd
import pytest

from core.connect import connections, store_api
from core.connect.meta_pull import Response
from core.console import live_today

DAY = date(2026, 11, 29)
NOW = datetime.now().astimezone()
TZ = NOW.strftime("%z")
TZ = TZ[:3] + ":" + TZ[3:]


def brand(tmp_path, store: dict, meta: dict | None = None, env: str = ""):
    root = tmp_path / "brand-x"
    (root / "inputs").mkdir(parents=True)
    (root / "connections.yaml").write_text(json.dumps({"meta": meta or {"route": "mcp", "account_id": "act_1"}, "store": store}),
                                           encoding="utf-8")
    (root / ".env").write_text(env, encoding="utf-8")
    return root


def test_custom_api_pull_maps_fields_pages_and_keeps_the_key_in_a_header(tmp_path):
    root = brand(tmp_path, {"route": "custom_api", "custom_api": {
        "url": "https://shop.example.com/api/orders", "list": "data.orders", "per_page": 2,
        "fields": {"id": "number", "created": "placed", "total": "amount", "lines": "items", "customer": "buyer.id"},
        "line_fields": {"price": "line_total"}}}, env="STORE_API_KEY=secret-1\n")
    seen = []
    pages = {1: [{"number": "A1", "placed": "2026-11-28T10:00:00+05:30", "amount": 500, "status": "paid", "payment_method": "COD",
                  "buyer": {"id": 7}, "items": [{"sku": "S1", "name": "Mug", "quantity": 2, "line_total": 400}]},
                 {"number": "A2", "placed": "2026-11-28T11:00:00+05:30", "amount": 300, "status": "cancelled"}],
             2: [{"number": "A3", "placed": "2026-11-28T12:00:00+05:30", "amount": 100, "status": "paid", "utm_source": "facebook"}]}

    def tr(method, url, headers, body):
        seen.append((method, url, dict(headers)))
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return {"data": {"orders": pages.get(page, [])}}

    conn = connections.load(root)
    out = store_api.pull_custom(root, conn["store"], connections.env(root), transport=tr)
    assert out["orders_read"] == 3
    assert all(m == "GET" for m, _, _ in seen) and all("secret-1" not in u for _, u, _ in seen)
    assert seen[0][2]["Authorization"] == "Bearer secret-1"
    lines = pd.read_csv(root / "inputs" / "order_lines.csv", dtype=str)
    a1 = lines[lines.order_id == "A1"].iloc[0]
    assert a1.sku == "S1" and float(a1.price) == 400 and a1.payment_mode == "cod" and a1.customer_id not in ("", "7")
    assert lines[lines.order_id == "A2"].iloc[0].status == "cancelled"
    assert float(lines[lines.order_id == "A3"].iloc[0].price) == 100   # no lines: one line for the whole order


def test_custom_api_refuses_plain_http_and_another_host_on_next(tmp_path):
    with pytest.raises(ValueError):
        store_api.custom_orders(store_api.custom_cfg({"custom_api": {"url": "http://shop.example.com/o", "key_env": ""}}), {})
    cfg = store_api.custom_cfg({"custom_api": {"url": "https://shop.example.com/o", "key_env": "", "next": "next", "list": "o"}})
    with pytest.raises(RuntimeError, match="another site"):
        store_api.custom_orders(cfg, {}, transport=lambda *a: {"o": [{}], "next": "https://evil.example.net/o?p=2"})


def test_today_totals_for_each_store_route(tmp_path):
    t = f"{DAY.isoformat()}T09:00:00{TZ}"
    y = "2026-11-27T09:00:00+00:00"
    shop = brand(tmp_path / "s", {"route": "shopify_api", "domain": "x.myshopify.com"}, env="SHOPIFY_ACCESS_TOKEN=t\n")
    def shopify(method, url, headers, body):
        assert method == "POST" and "created_at:>=" in body["variables"]["q"]
        return {"data": {"orders": {"pageInfo": {"hasNextPage": False}, "nodes": [
            {"createdAt": t, "cancelledAt": None, "test": False, "totalPriceSet": {"shopMoney": {"amount": "1200.50"}}},
            {"createdAt": t, "cancelledAt": t, "test": False, "totalPriceSet": {"shopMoney": {"amount": "999"}}},
            {"createdAt": t, "cancelledAt": None, "test": True, "totalPriceSet": {"shopMoney": {"amount": "5"}}}]}}}
    r = store_api.today_totals(shop, connections.load(shop), DAY, transport=shopify)
    assert r == {"revenue": 1200.5, "orders": 1, "source": "Shopify"}

    woo = brand(tmp_path / "w", {"route": "woocommerce_api", "domain": "shop.example.com"}, env="WOO_CONSUMER_KEY=k\nWOO_CONSUMER_SECRET=s\n")
    def wc(method, url, headers, body):
        assert method == "GET" and f"after={DAY.isoformat()}" in url
        return [{"date_created": f"{DAY.isoformat()}T10:00:00", "total": "300", "status": "processing"},
                {"date_created": f"{DAY.isoformat()}T11:00:00", "total": "50", "status": "failed"}]
    assert store_api.today_totals(woo, connections.load(woo), DAY, transport=wc) == {"revenue": 300.0, "orders": 1, "source": "WooCommerce"}

    own = brand(tmp_path / "c", {"route": "custom_api", "custom_api": {"url": "https://shop.example.com/api/orders", "key_env": "",
                                                                       "since_param": "since"}})
    def custom(method, url, headers, body):
        assert "since=" in url
        return {"orders": [{"created_at": t, "total": 700, "status": "paid"}, {"created_at": y, "total": 9, "status": "paid"}]}
    assert store_api.today_totals(own, connections.load(own), DAY, transport=custom) == {"revenue": 700.0, "orders": 1,
                                                                                         "source": "your store's API"}
    drop = brand(tmp_path / "d", {"route": "csv_drop"})
    assert store_api.today_totals(drop, connections.load(drop), DAY) is None


def _graph(rows):
    def tr(method, url, params, headers):
        assert method == "GET"
        if url.endswith("/me/permissions"):
            return Response(200, {}, {"data": [{"permission": "ads_read", "status": "granted"}]})
        if url.endswith("/debug_token"):
            return Response(200, {}, {"data": {"is_valid": True, "scopes": ["ads_read"]}})
        assert "/act_1/insights" in url and json.loads(params["time_range"])["since"] == date.today().isoformat()
        return Response(200, {}, {"data": rows})
    return tr


def test_live_today_reads_meta_with_a_token_and_no_ai(tmp_path):
    root = brand(tmp_path, {"route": "csv_drop"}, env="META_ACCESS_TOKEN=tok\n")
    tr = _graph([{"spend": "1000", "impressions": "50000", "inline_link_clicks": "400",
                  "actions": [{"action_type": "omni_purchase", "value": "4"}],
                  "action_values": [{"action_type": "omni_purchase", "value": "5000"}]}])
    live_today.STATE.update(state="idle")
    out = live_today.refresh(root, wait=True, transport=tr)
    s = out["snapshot"]
    assert out["state"] == "done" and s["meta_source"].startswith("Meta API")
    assert s["meta"]["spend"] == 1000 and s["meta"]["revenue"] == 5000 and s["meta"]["roas"] == 5.0 and s["meta"]["purchases"] == 4
    assert s["store"] is None and "overnight" in s["store_note"]


def test_live_today_refuses_a_token_that_can_write(tmp_path):
    root = brand(tmp_path, {"route": "csv_drop"}, env="META_ACCESS_TOKEN=tok\n")
    def tr(method, url, params, headers):
        if url.endswith("/me/permissions"):
            return Response(200, {}, {"data": [{"permission": "ads_management", "status": "granted"}]})
        return Response(200, {}, {"data": {"is_valid": True, "scopes": ["ads_management"]}})
    live_today.STATE.update(state="idle")
    out = live_today.refresh(root, wait=True, transport=tr)
    assert out["state"] == "failed" and "ads_management" in out["message"]


def test_live_today_uses_the_claude_connector_without_a_token_and_says_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("META_ACCESS_TOKEN", raising=False)
    root = brand(tmp_path, {"route": "csv_drop"})
    assert live_today.meta_route(root, lambda: True)["route"] == "claude"
    none = live_today.meta_route(root, lambda: False)
    assert none["route"] is None and "META_ACCESS_TOKEN" in none["why"]
    bare = brand(tmp_path / "b", {"route": "csv_drop"}, meta={"route": "mcp", "account_id": ""})
    assert "account id" in live_today.meta_route(bare, lambda: True)["why"]
