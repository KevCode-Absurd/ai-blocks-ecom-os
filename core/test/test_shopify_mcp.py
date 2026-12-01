"""Unit tests for read-only Shopify MCP order pulling, unified live refresh overlays, and cache invalidation."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

from core.connect import shopify_mcp
from core.console import bundle, founder_routes
from core.test.test_founder import make_brand, sp_order


def _stream_for(shop_domain: str, orders: list[dict], *, extra_tool: str | None = None) -> str:
    lines = [
        json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "u1", "name": f"{shopify_mcp.SHOPIFY_PREFIX}get-shop-info", "input": {}},
            {"type": "tool_use", "id": "u2", "name": f"{shopify_mcp.SHOPIFY_PREFIX}graphql_query", "input": {"query": "query { orders }"}},
            *([{"type": "tool_use", "id": "u3", "name": extra_tool, "input": {}}] if extra_tool else []),
        ]}}),
        json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "u1", "is_error": False,
             "content": json.dumps({"shop": {"myshopifyDomain": shop_domain}})},
            {"type": "tool_result", "tool_use_id": "u2", "is_error": False,
             "content": json.dumps({"data": {"orders": {"nodes": orders}}})},
            *([{"type": "tool_result", "tool_use_id": "u3", "is_error": False, "content": "{}"}] if extra_tool else []),
        ]}}),
        json.dumps({"type": "result", "is_error": False, "total_cost_usd": 0.01, "result": '{"ok": true}'}),
    ]
    return "\n".join(lines)


def test_parse_stream_verifies_shop_domain_and_refuses_other_tools():
    order = sp_order(201, "2026-12-01T08:00:00Z", "cod", [("Starter Safety Kit", 1, 2799)])
    ok = shopify_mcp._parse_stream(_stream_for("demo-shop.myshopify.com", [order]), "demo-shop.myshopify.com")
    assert ok["shop_ok"] is True and len(ok["orders"]) == 1 and not ok["other_tools_ran"]

    wrong = shopify_mcp._parse_stream(_stream_for("other-shop.myshopify.com", [order]), "demo-shop.myshopify.com")
    assert wrong["shop_ok"] is False

    bad_tool = shopify_mcp._parse_stream(
        _stream_for("demo-shop.myshopify.com", [order], extra_tool="Bash"),
        "demo-shop.myshopify.com",
    )
    assert bad_tool["other_tools_ran"] == ["Bash"]


def test_merge_and_land_strips_pii_preserves_history_and_updates_csvs(tmp_path: Path):
    root = make_brand(tmp_path)
    # Add two new orders on 2026-12-01 (plus PII fields that must be stripped)
    o1 = sp_order(201, "2026-12-01T06:00:00Z", "cod", [("Starter Safety Kit", 1, 2799)])
    o1["shippingAddress"] = {"province": "Maharashtra", "zip": "400001"}
    o1["email"] = "secret@example.com"
    o2 = sp_order(202, "2026-12-01T09:30:00Z", "prepaid", [("Starter Safety Kit", 1, 2799)])
    o2["shippingAddress"] = {"province": "Karnataka", "zip": "560001"}

    res = shopify_mcp.merge_and_land(root, [o1, o2], today=date(2026, 12, 1))
    assert res["ok"] is True and res["added"] == 2
    assert res["today"] == {"revenue": 5598.0, "orders": 2, "source": "Shopify"}

    raw_text = (root / "inputs" / "source" / "shopify_orders.json").read_text(encoding="utf-8")
    assert "secret@example.com" not in raw_text and "Doeface" not in raw_text

    orders_csv = {r["order_name"]: r for r in csv.DictReader((root / "inputs" / "orders.csv").open(encoding="utf-8"))}
    assert "#201" in orders_csv and "#202" in orders_csv
    assert "#14" in orders_csv  # older history preserved
    assert orders_csv["#201"]["state"] == "Maharashtra"


def test_invalidate_all_caches_clears_founder_cache(tmp_path: Path):
    root = make_brand(tmp_path)
    founder_routes.clear_cache()
    rep = founder_routes.build_report(root)
    assert rep["enabled"] is True and len(founder_routes._CACHE) >= 1
    bundle.invalidate_all_caches()
    assert len(founder_routes._CACHE) == 0
