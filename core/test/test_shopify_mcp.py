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


def test_parse_stream_skips_lines_that_are_json_but_not_events():
    """A bare string or number line, or an event whose message is plain text (both seen live 3 Dec), used to crash
    the whole sync."""
    order = sp_order(202, "2026-12-01T08:00:00Z", "cod", [("Starter Safety Kit", 1, 2799)])
    notice = json.dumps({"type": "system", "subtype": "api_retry", "message": "retrying in 2s"})
    noisy = '"starting"\n42\nnull\n' + notice + "\n" + _stream_for("demo-shop.myshopify.com", [order]) + '\n"done"'
    got = shopify_mcp._parse_stream(noisy, "demo-shop.myshopify.com")
    assert got["shop_ok"] is True and len(got["orders"]) == 1


def test_merge_and_land_strips_pii_preserves_history_and_updates_csvs(tmp_path: Path):
    root = make_brand(tmp_path)
    # Two whole-day orders on 2026-11-30 (plus PII that must be stripped) and one partial order on today (2026-12-01)
    o1 = sp_order(201, "2026-11-30T06:00:00Z", "cod", [("Starter Safety Kit", 1, 2799)])
    o1["shippingAddress"] = {"province": "Maharashtra", "zip": "400001"}
    o1["email"] = "secret@example.com"
    o2 = sp_order(202, "2026-11-30T09:30:00Z", "prepaid", [("Starter Safety Kit", 1, 2799)])
    o2["shippingAddress"] = {"province": "Karnataka", "zip": "560001"}
    o3 = sp_order(203, "2026-12-01T07:00:00Z", "prepaid", [("Starter Safety Kit", 1, 2799)])
    o3["shippingAddress"] = {"province": "Delhi", "zip": "110001"}

    res = shopify_mcp.merge_and_land(root, [o1, o2, o3], today=date(2026, 12, 1))
    assert res["ok"] is True and res["added"] == 2 and res["landed_whole"] is True
    assert res["today"] == {"revenue": 2799.0, "orders": 1, "source": "Shopify"}

    raw_text = (root / "inputs" / "source" / "shopify_orders.json").read_text(encoding="utf-8")
    assert "secret@example.com" not in raw_text and "Doeface" not in raw_text
    assert "#203" not in raw_text  # today's partial order stays out of whole-day storage

    orders_csv = {r["order_name"]: r for r in csv.DictReader((root / "inputs" / "orders.csv").open(encoding="utf-8"))}
    assert "#201" in orders_csv and "#202" in orders_csv
    assert "#203" not in orders_csv
    assert "#14" in orders_csv  # older history preserved
    assert orders_csv["#201"]["state"] == "Maharashtra"

    # A second pull with only today's order does not land whole-day tables
    res2 = shopify_mcp.merge_and_land(root, [o3], today=date(2026, 12, 1))
    assert res2["ok"] is True and res2["landed_whole"] is False
    assert res2["today"] == {"revenue": 2799.0, "orders": 1, "source": "Shopify"}


def test_invalidate_all_caches_clears_founder_cache(tmp_path: Path):
    root = make_brand(tmp_path)
    founder_routes.clear_cache()
    rep = founder_routes.build_report(root)
    assert rep["enabled"] is True and len(founder_routes._CACHE) >= 1
    bundle.invalidate_all_caches()
    assert len(founder_routes._CACHE) == 0


# ------------------------------------------------------------------ stock levels through the connector (2 Dec)

def _stock_stream(shop_domain: str, pages: list[list[dict]]) -> str:
    uses = [{"type": "tool_use", "id": "s0", "name": f"{shopify_mcp.SHOPIFY_PREFIX}get-shop-info", "input": {}}]
    results = [{"type": "tool_result", "tool_use_id": "s0", "is_error": False,
                "content": json.dumps({"shop": {"myshopifyDomain": shop_domain}})}]
    for i, nodes in enumerate(pages, 1):
        uses.append({"type": "tool_use", "id": f"s{i}", "name": f"{shopify_mcp.SHOPIFY_PREFIX}graphql_query",
                     "input": {"query": "query Stock"}})
        results.append({"type": "tool_result", "tool_use_id": f"s{i}", "is_error": False, "content": json.dumps(
            {"data": {"productVariants": {"pageInfo": {"hasNextPage": i < len(pages), "endCursor": f"c{i}"},
                                          "nodes": nodes}}})})
    return "\n".join([json.dumps({"type": "assistant", "message": {"content": uses}}),
                      json.dumps({"type": "user", "message": {"content": results}}),
                      json.dumps({"type": "result", "is_error": False, "total_cost_usd": 0.01, "result": '{"ok": true}'})])


def _variant(sku, levels, tracked=True, status="ACTIVE"):
    return {"sku": sku, "inventoryQuantity": sum(a for _l, a, _i in levels), "product": {"title": sku, "status": status},
            "inventoryItem": {"tracked": tracked, "inventoryLevels": {"nodes": [
                {"location": {"name": loc}, "quantities": [{"name": "available", "quantity": a},
                                                           {"name": "incoming", "quantity": inc}]}
                for loc, a, inc in levels]}}}


class _Proc:
    def __init__(self, out):
        self.stdout, self.stderr, self.returncode = out, "", 0


def test_connector_stock_read_keeps_places_skips_untracked_and_pages():
    pages = [[_variant("KIT-1", [("Home", 12, 0), ("Warehouse", 30, 20)]), _variant("GIFT", [("Home", 5, 0)], tracked=False)],
             [_variant("PART-7", [("Home", 0, 0)]), _variant("OLD", [("Home", 9, 0)], status="ARCHIVED")]]
    seen = {}

    def run(argv, **kw):
        seen["argv"] = argv
        return _Proc(_stock_stream("demo-shop.myshopify.com", pages))
    r = shopify_mcp.pull_stock(Path("."), "demo-shop.myshopify.com", run=run, claude_bin="claude")
    assert r["ok"] and r["pages"] == 2 and r["complete"]
    got = {(x["sku"], x["location"]): (x["on_hand"], x["incoming"]) for x in r["rows"]}
    assert got == {("KIT-1", "Home"): (12.0, 0.0), ("KIT-1", "Warehouse"): (30.0, 20.0), ("PART-7", "Home"): (0.0, 0.0)}
    prompt = seen["argv"][seen["argv"].index("-p") + 1]
    assert "mutation" in prompt and "productVariants" in prompt                  # read only, says so
    wrong = shopify_mcp.pull_stock(Path("."), "demo-shop.myshopify.com", claude_bin="claude",
                                   run=lambda a, **k: _Proc(_stock_stream("other.myshopify.com", pages)))
    assert not wrong["ok"] and "did not match" in wrong["error"]


def test_stock_source_finds_the_store_and_pull_lands_file_and_history(tmp_path: Path, monkeypatch):
    from core.engine import reorder, stock
    import yaml
    root = make_brand(tmp_path)
    cp = root / "connections.yaml"
    conn = (yaml.safe_load(cp.read_text(encoding="utf-8")) or {}) if cp.is_file() else {}
    conn.setdefault("store", {})
    conn["store"]["domain"] = "demo-shop.myshopify.com"
    conn.pop("stock", None)
    cp.write_text(yaml.safe_dump(conn), encoding="utf-8")
    (root / "inputs" / "stock.csv").unlink(missing_ok=True)
    monkeypatch.setattr(shopify_mcp.mcp_runner, "find_claude", lambda *a, **k: "claude")
    src = stock.source(root)
    assert src["route"] == "shopify_mcp" and src.get("auto")
    plan0 = reorder.plan(root)
    assert plan0["stock_source"]["can_refresh"] and plan0["stock_source"]["stale"]
    assert "has not been read yet" in plan0["stock_source"]["note"]

    rows = [{"sku": "KIT-1", "on_hand": 4.0, "incoming": 0.0, "incoming_date": "", "lead_time_days": "", "location": "Home"},
            {"sku": "KIT-1", "on_hand": 6.0, "incoming": 2.0, "incoming_date": "", "lead_time_days": "", "location": "Shop"}]
    res = stock.pull(root, mcp_run=lambda r, d: {"ok": True, "rows": rows, "complete": True, "seconds": 1.0})
    assert res["pulled"] and res["route"] == "shopify_mcp" and res["skus"] == 1
    df = stock.read_stock(root / "inputs" / "stock.csv")
    assert float(df.loc[df.sku == "KIT-1", "on_hand"].iloc[0]) == 10.0         # places add up
    assert "location" in (root / "inputs" / "stock.csv").read_text(encoding="utf-8").splitlines()[0]
    hist = (root / stock.HISTORY_FILE).read_text(encoding="utf-8").splitlines()
    assert hist[0] == "date,sku,on_hand" and hist[1].endswith(",KIT-1,10.0")
    stock.pull(root, mcp_run=lambda r, d: {"ok": True, "rows": rows, "complete": True})
    assert len((root / stock.HISTORY_FILE).read_text(encoding="utf-8").splitlines()) == 2   # one row a day
    plan1 = reorder.plan(root)
    assert plan1["stock_source"]["kind"] == "store" and "read from Shopify" in plan1["stock_source"]["note"]
    assert not plan1["stock_source"]["stale"]

    import pytest
    with pytest.raises(RuntimeError):
        stock.pull(root, mcp_run=lambda r, d: {"ok": False, "error": "connector signed out"})
