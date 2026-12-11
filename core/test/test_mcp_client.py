"""Offline unit tests for the zero-LLM code-driven remote MCP client (`core/connect/mcp_client.py`)
and its integrations across Meta, Shopify, Klaviyo, scrapers, security boundaries, and console routes.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from core.act import mcp_runner
from core.cloud import r2_sync
from core.connect import mcp_client, messaging_platforms, scrapers, shopify_mcp
from core.console import desk_routes, mcp_routes
from core.runtime import subscription


def _seed_oauth_token(root: Path, server_id: str, token: str = "tok_secret_value_12345") -> Path:
    p = mcp_client.token_path(root, server_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(
            {
                "tokens": {
                    "access_token": token,
                    "token_type": "Bearer",
                    "refresh_token": "ref_secret_value_67890",
                },
                "tools": ["ads_get_ad_entities", "ads_get_insights"],
                "connected_at": "2026-12-11T10:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    return p


class _FakeToolResult:
    def __init__(self, payload: Any, *, is_error: bool = False) -> None:
        self.isError = is_error
        self.structuredContent = payload if isinstance(payload, dict) else None
        text = json.dumps(payload) if not isinstance(payload, str) else payload

        class _Block:
            def __init__(self, t: str) -> None:
                self.text = t

        self.content = [_Block(text)]


# ---------------------------------------------------------------------------
# Config, mode default, brand isolation, and secret hygiene
# ---------------------------------------------------------------------------


def test_default_mode_is_direct_and_persists_switch(tmp_path: Path) -> None:
    brand = tmp_path / "brand-a"
    brand.mkdir()
    assert mcp_client.mode(brand) == "direct"

    res = mcp_client.set_mode(brand, "claude", by="owner")
    assert res["ok"] is True
    assert res["mode"] == "claude"
    assert mcp_client.mode(brand) == "claude"

    res2 = mcp_client.set_mode(brand, "direct", by="owner")
    assert res2["mode"] == "direct"
    assert mcp_client.mode(brand) == "direct"

    with pytest.raises(ValueError, match="mode must be"):
        mcp_client.set_mode(brand, "invalid")


def test_token_storage_is_brand_isolated_and_status_never_leaks_tokens(tmp_path: Path) -> None:
    brand_a = tmp_path / "brand-a"
    brand_b = tmp_path / "brand-b"
    brand_a.mkdir()
    brand_b.mkdir()

    _seed_oauth_token(brand_a, "meta", token="super_secret_meta_token_abc")
    assert mcp_client.has_credentials(brand_a, "meta") is True
    assert mcp_client.is_ready(brand_a, "meta") is True
    assert mcp_client.has_credentials(brand_b, "meta") is False
    assert mcp_client.is_ready(brand_b, "meta") is False

    st = mcp_client.status(brand_a)
    dumped = json.dumps(st)
    assert "super_secret_meta_token_abc" not in dumped
    assert "ref_secret_value_67890" not in dumped
    assert st["mode"] == "direct"
    meta_entry = next(s for s in st["servers"] if s["id"] == "meta")
    assert meta_entry["connected"] is True
    assert meta_entry["ready"] is True
    assert meta_entry["tools_count"] == 2

    # Switching to claude mode keeps tokens saved but disables direct readiness
    mcp_client.set_mode(brand_a, "claude")
    assert mcp_client.has_credentials(brand_a, "meta") is True
    assert mcp_client.is_ready(brand_a, "meta") is False

    # Logout deletes the token file cleanly
    mcp_client.set_mode(brand_a, "direct")
    out = mcp_client.logout(brand_a, "meta")
    assert out["ok"] is True
    assert out["removed"] is True
    assert mcp_client.has_credentials(brand_a, "meta") is False


def test_file_token_storage_roundtrip(tmp_path: Path) -> None:
    from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

    brand = tmp_path / "brand-store"
    brand.mkdir()
    storage = mcp_client.FileTokenStorage(brand, "meta")

    async def _exercise() -> None:
        assert await storage.get_tokens() is None
        assert await storage.get_client_info() is None

        tok = OAuthToken(access_token="acc_1", token_type="Bearer", refresh_token="ref_1")
        await storage.set_tokens(tok)
        loaded_tok = await storage.get_tokens()
        assert loaded_tok is not None
        assert loaded_tok.access_token == "acc_1"
        assert loaded_tok.refresh_token == "ref_1"

        info = OAuthClientInformationFull(
            client_id="cid_123",
            redirect_uris=["http://127.0.0.1:8791/oauth/callback"],
        )
        await storage.set_client_info(info)
        loaded_info = await storage.get_client_info()
        assert loaded_info is not None
        assert loaded_info.client_id == "cid_123"

    asyncio.run(_exercise())


def test_configure_custom_server_and_bearer_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    brand = tmp_path / "brand-cfg"
    brand.mkdir()
    monkeypatch.setenv("CUSTOM_MCP_KEY", "bearer_key_xyz")

    spec = mcp_client.configure_server(
        brand,
        "custom_crm",
        url="https://crm.example.com/mcp",
        auth="bearer",
        env_key="CUSTOM_MCP_KEY",
        label="Custom CRM MCP",
    )
    assert spec["url"] == "https://crm.example.com/mcp"
    assert "custom_crm" in mcp_client.list_server_ids(brand)
    assert mcp_client.is_ready(brand, "custom_crm") is True

    with pytest.raises(ValueError, match="https://"):
        mcp_client.configure_server(brand, "bad_srv", url="ftp://bad.example.com")


def test_oauth_folder_excluded_from_r2_sync_and_llm_guard(tmp_path: Path) -> None:
    assert ".mcp_oauth" in r2_sync.EXCLUDED_BASENAMES
    assert ".mcp_oauth" in subscription.SECRET_NAMES
    tok_file = _seed_oauth_token(tmp_path, "meta")

    class _FakePaths:
        ws = tmp_path.resolve()
        agent = tmp_path.resolve()
        out = (tmp_path / "outputs" / "agent").resolve()

        def inside(self, p: str, root: Path) -> bool:
            try:
                Path(p).resolve().relative_to(root)
                return True
            except ValueError:
                return False

    denied = subscription.guard(_FakePaths(), "Read", {"file_path": str(tok_file)})
    assert denied is not None
    assert "Secrets" in denied


# ---------------------------------------------------------------------------
# Meta mcp_runner integration: zero-LLM default + fail-closed safety + fallback
# ---------------------------------------------------------------------------


def test_meta_mcp_runner_uses_direct_mcp_with_zero_cost_and_enforces_whitelist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    brand = tmp_path / "brand-meta"
    brand.mkdir()
    _seed_oauth_token(brand, "meta")

    # Even with NO Claude CLI installed, can_run() is True via direct MCP
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)
    assert mcp_runner.uses_direct_mcp(brand) is True
    assert mcp_runner.can_run(brand) is True

    called: list[tuple[str, dict]] = []

    def fake_call_tool(root: Path | str, server: str, tool: str, args: dict, **kw: Any) -> dict[str, Any]:
        called.append((tool, dict(args)))
        return {
            "ok": True,
            "tool": tool,
            "via": "direct_mcp",
            "response": json.dumps({"ad_entities": [{"id": "999", "status": "ACTIVE"}]}),
            "parsed": {"ad_entities": [{"id": "999", "status": "ACTIVE"}]},
            "seconds": 0.4,
            "cost_usd": 0.0,
            "error": None,
        }

    monkeypatch.setattr(mcp_client, "call_tool", fake_call_tool)

    # Whitelisted call goes straight to Python MCP with $0 cost
    r = mcp_runner.run_call(
        "ads_get_ad_entities",
        {"ad_account_id": "12345", "level": "campaign", "object_ids": ["999"]},
        cwd=brand,
    )
    assert r["ok"] is True
    assert r["cost_usd"] == 0.0
    assert r["via"] == "direct_mcp"
    assert len(called) == 1

    # Disallowed tool MUST still raise Refused BEFORE reaching mcp_client
    with pytest.raises(mcp_runner.Refused):
        mcp_runner.run_call("ads_delete_everything", {"ad_account_id": "12345"}, cwd=brand)
    assert len(called) == 1


def test_meta_run_pull_direct_mcp_and_read_only_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    brand = tmp_path / "brand-pull"
    brand.mkdir()
    _seed_oauth_token(brand, "meta")

    def fake_batch(root: Path | str, server: str, items: list[dict], **kw: Any) -> dict[str, Any]:
        assert server == "meta"
        assert kw.get("paginate_meta") is True
        return {
            "ok": True,
            "via": "direct_mcp",
            "results": [{"index": 0, "item": "account_daily", "part": 1, "page": 1, "tool": "ads_get_ad_entities", "text": '{"data":[]}', "is_error": False}],
            "unmatched": [],
            "refused_tools": [],
            "seconds": 1.1,
            "cost_usd": 0.0,
            "error": None,
        }

    monkeypatch.setattr(mcp_client, "call_batch", fake_batch)
    items = [{"item": "account_daily", "part": 1, "tool": "ads_get_ad_entities", "args": {"ad_account_id": "123"}}]
    res = mcp_runner.run_pull(items, cwd=brand)
    assert res["ok"] is True
    assert res["cost_usd"] == 0.0
    assert res["via"] == "direct_mcp"
    assert len(res["results"]) == 1

    # Non-read-only tool in run_pull MUST be refused before direct MCP
    bad_items = [{"item": "mutate", "tool": "ads_update_entity", "args": {"ad_account_id": "123"}}]
    with pytest.raises(mcp_runner.Refused):
        mcp_runner.run_pull(bad_items, cwd=brand)


def test_call_batch_meta_pagination_follows_cursors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    brand = tmp_path / "brand-page"
    brand.mkdir()
    _seed_oauth_token(brand, "meta")

    pages = [
        {"ad_entities": [{"id": "1"}], "pagination": {"has_next_page": True, "next_cursor": "CUR_2"}},
        {"ad_entities": [{"id": "2"}], "pagination": {"has_next_page": False}},
    ]
    seen_args: list[dict] = []

    class _FakeSession:
        async def __aenter__(self) -> _FakeSession:
            return self

        async def __aexit__(self, *a: Any) -> None:
            return None

        async def initialize(self) -> None:
            return None

        async def call_tool(self, tool: str, arguments: dict | None = None) -> _FakeToolResult:
            args = dict(arguments or {})
            seen_args.append(args)
            idx = 0 if "cursor" not in args else 1
            return _FakeToolResult(pages[idx])

    class _FakeStream:
        async def __aenter__(self) -> tuple[None, None, None]:
            return (None, None, None)

        async def __aexit__(self, *a: Any) -> None:
            return None

    class _FakeHttp:
        async def __aenter__(self) -> _FakeHttp:
            return self

        async def __aexit__(self, *a: Any) -> None:
            return None

    import mcp as mcp_mod
    import mcp.client.streamable_http as sh_mod

    monkeypatch.setattr(mcp_client, "_build_http_client", lambda *a, **k: _FakeHttp())
    monkeypatch.setattr(sh_mod, "streamable_http_client", lambda *a, **k: _FakeStream())
    monkeypatch.setattr(mcp_mod, "ClientSession", lambda *a, **k: _FakeSession())

    res = mcp_client.call_batch(
        brand,
        "meta",
        [{"item": "ad_daily", "part": 1, "tool": "ads_get_ad_entities", "args": {"ad_account_id": "123"}}],
        paginate_meta=True,
    )
    assert res["ok"] is True
    assert res["cost_usd"] == 0.0
    assert len(res["results"]) == 2
    assert res["results"][0]["page"] == 1
    assert res["results"][1]["page"] == 2
    assert seen_args[1]["cursor"] == "CUR_2"


# ---------------------------------------------------------------------------
# Shopify direct MCP integration (orders + stock + shop verification)
# ---------------------------------------------------------------------------


def test_shopify_direct_mcp_pull_and_stock_zero_llm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    brand = tmp_path / "brand-shop"
    brand.mkdir()
    (brand / "connections.yaml").write_text("store:\n  domain: acme-test.myshopify.com\n", encoding="utf-8")
    _seed_oauth_token(brand, "shopify")

    # can_pull succeeds even when Claude CLI is absent
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)
    ok, domain = shopify_mcp.can_pull(brand)
    assert ok is True
    assert domain == "acme-test.myshopify.com"

    def fake_shopify_call(root: Path | str, server: str, tool: str, args: dict, **kw: Any) -> dict[str, Any]:
        assert server == "shopify"
        if tool == "get-shop-info":
            info = {"shop": {"myshopifyDomain": "acme-test.myshopify.com"}}
            return {"ok": True, "via": "direct_mcp", "raw_text": json.dumps(info), "response": info, "seconds": 0.1, "cost_usd": 0.0, "error": None}
        assert tool == "graphql_query"
        q = args.get("query") or ""
        if "orders(" in q:
            payload = {
                "data": {
                    "orders": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
                                "id": "gid://shopify/Order/101",
                                "name": "#1001",
                                "createdAt": "2026-12-10T10:00:00Z",
                                "cancelledAt": None,
                                "displayFinancialStatus": "PAID",
                                "displayFulfillmentStatus": "FULFILLED",
                                "subtotalPriceSet": {"shopMoney": {"amount": "100.00", "currencyCode": "USD"}},
                                "totalDiscountsSet": {"shopMoney": {"amount": "0.00"}},
                                "totalTaxSet": {"shopMoney": {"amount": "0.00"}},
                                "totalShippingPriceSet": {"shopMoney": {"amount": "0.00"}},
                                "totalPriceSet": {"shopMoney": {"amount": "100.00"}},
                                "totalRefundedSet": {"shopMoney": {"amount": "0.00"}},
                                "shippingAddress": {"province": "CA", "zip": "90001"},
                                "lineItems": {
                                    "nodes": [
                                        {
                                            "sku": "SKU-1",
                                            "title": "Widget",
                                            "variantTitle": "Default",
                                            "quantity": 1,
                                            "originalUnitPriceSet": {"shopMoney": {"amount": "100.00"}},
                                            "totalDiscountSet": {"shopMoney": {"amount": "0.00"}},
                                        }
                                    ]
                                },
                            }
                        ],
                    },
                }
            }
            return {"ok": True, "via": "direct_mcp", "raw_text": json.dumps(payload), "response": payload, "seconds": 0.3, "cost_usd": 0.0, "error": None}
        stock_payload = {
            "data": {
                "productVariants": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [
                        {
                            "id": "gid://shopify/ProductVariant/1",
                            "sku": "SKU-1",
                            "title": "Default Title",
                            "inventoryQuantity": 12,
                            "inventoryPolicy": "DENY",
                            "inventoryItem": {
                                "tracked": True,
                                "inventoryLevels": {
                                    "nodes": [
                                        {
                                            "location": {"name": "Main Warehouse"},
                                            "quantities": [{"name": "available", "quantity": 12}],
                                        }
                                    ]
                                },
                            },
                            "product": {"id": "gid://shopify/Product/1", "title": "Widget", "handle": "widget", "status": "ACTIVE"},
                        }
                    ],
                },
            }
        }
        return {"ok": True, "via": "direct_mcp", "raw_text": json.dumps(stock_payload), "response": stock_payload, "seconds": 0.2, "cost_usd": 0.0, "error": None}

    monkeypatch.setattr(mcp_client, "call_tool", fake_shopify_call)

    res = shopify_mcp.pull(brand, "acme-test.myshopify.com", today=date(2026, 12, 11))
    assert res["ok"] is True
    assert res["via"] == "direct_mcp"
    assert res["cost_usd"] == 0.0
    assert res["fetched"] == 1

    st_res = shopify_mcp.pull_stock(brand, "acme-test.myshopify.com")
    assert st_res["ok"] is True
    assert st_res["via"] == "direct_mcp"
    assert st_res["cost_usd"] == 0.0
    assert len(st_res["rows"]) == 1
    assert st_res["rows"][0]["sku"] == "SKU-1"


# ---------------------------------------------------------------------------
# Scrapers (Firecrawl / Apify) and Klaviyo direct MCP integrations
# ---------------------------------------------------------------------------


def test_scrapers_mcp_provider_uses_direct_firecrawl_without_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    brand = tmp_path / "brand-scrape"
    brand.mkdir()
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc_test_key_123")
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)

    prov = scrapers.McpProvider(brand, "mcp__firecrawl__")
    ok_ready, reason = prov.ready()
    assert ok_ready is True
    assert reason == ""

    def fake_fc(root: Path | str, server: str, tool: str, args: dict, **kw: Any) -> dict[str, Any]:
        assert server == "firecrawl"
        if tool == "firecrawl_search":
            data = {"data": [{"url": "https://example.com/p", "title": "Example", "description": "Snippet"}]}
            return {"ok": True, "via": "direct_mcp", "raw_text": json.dumps(data), "response": data, "seconds": 0.3, "cost_usd": 0.0, "error": None}
        data = {"markdown": "# Hello World\nGreat product", "metadata": {"title": "Hello"}}
        return {"ok": True, "via": "direct_mcp", "raw_text": json.dumps(data), "response": data, "seconds": 0.2, "cost_usd": 0.0, "error": None}

    monkeypatch.setattr(mcp_client, "call_tool", fake_fc)

    hits = prov.search("test query", limit=3)
    assert hits["ok"] is True
    assert hits["via"] == "direct_mcp"
    assert len(hits["results"]) == 1
    assert hits["results"][0]["url"] == "https://example.com/p"

    page = prov.scrape("https://example.com/p")
    assert page["ok"] is True
    assert page["via"] == "direct_mcp"
    assert "Hello World" in page["markdown"]


def test_klaviyo_pull_routes_to_direct_mcp_when_no_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    brand = tmp_path / "brand-klav"
    brand.mkdir()
    monkeypatch.delenv("KLAVIYO_PRIVATE_API_KEY", raising=False)
    _seed_oauth_token(brand, "klaviyo")

    def fake_klav(root: Path | str, server: str, tool: str, args: dict, **kw: Any) -> dict[str, Any]:
        assert server == "klaviyo"
        if tool == "klaviyo_get_flows":
            payload = {"data": [{"id": "fl_1", "attributes": {"name": "Welcome", "status": "live"}}]}
        elif tool == "klaviyo_get_campaigns":
            payload = {"data": [{"id": "cp_1", "attributes": {"name": "Launch", "status": "sent"}}]}
        elif tool == "klaviyo_get_lists":
            payload = {"data": [{"id": "ls_1", "attributes": {"name": "Main List"}}]}
        else:
            payload = {"data": []}
        return {"ok": True, "via": "direct_mcp", "raw_text": json.dumps(payload), "response": payload, "seconds": 0.2, "cost_usd": 0.0, "error": None}

    monkeypatch.setattr(mcp_client, "call_tool", fake_klav)

    res = messaging_platforms.pull_klaviyo(brand)
    assert res["source"] == "direct_mcp"
    assert res["via"] == "direct_mcp"
    assert res["flows"] == 1
    assert res["campaigns"] == 2
    assert res["lists"] == 1


# ---------------------------------------------------------------------------
# Console routes and RBAC registration
# ---------------------------------------------------------------------------


def test_mcp_routes_registered_with_expected_rbac(tmp_path: Path) -> None:
    brand = tmp_path / "brand-routes"
    brand.mkdir()

    assert "mcp_routes" in desk_routes.MODULES
    desk_routes.load()
    assert "desk/mcp/status" in desk_routes.GET
    assert "desk/mcp/connect" in desk_routes.POST
    assert desk_routes.POST["desk/mcp/connect"]["role"] == "owner"
    assert desk_routes.POST["desk/mcp/disconnect"]["role"] == "owner"
    assert desk_routes.POST["desk/mcp/mode"]["role"] == "owner"
    assert desk_routes.POST["desk/mcp/configure"]["role"] == "owner"
    assert desk_routes.POST["desk/mcp/tools"]["role"] == "editor"

    st = mcp_routes.get_mcp_status(brand, {}, {})
    assert st["mode"] == "direct"
    ids = {s["id"] for s in st["servers"]}
    assert {"meta", "shopify", "klaviyo", "firecrawl", "apify"} <= ids

    switched = mcp_routes.post_mcp_mode(brand, {"mode": "claude"}, {"by": "owner"})
    assert switched["mode"] == "claude"
    mcp_routes.post_mcp_mode(brand, {"mode": "direct"}, {"by": "owner"})

    cfg = mcp_routes.post_mcp_configure(
        brand,
        {"server": "custom_hub", "url": "https://hub.example.com/mcp", "auth": "bearer", "env_key": "HUB_KEY"},
        {"by": "owner"},
    )
    assert cfg["ok"] is True
    assert cfg["server"]["url"] == "https://hub.example.com/mcp"


def test_autosync_and_controls_recognize_direct_mcp_without_claude_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.alwayson import autosync
    from core.console import controls

    brand = tmp_path / "brand-zero-cli"
    brand.mkdir()
    (brand / "connections.yaml").write_text("meta:\n  route: mcp\n  account_id: act_12345\n", encoding="utf-8")
    monkeypatch.setattr(mcp_runner, "find_claude", lambda *a, **k: None)

    assert autosync.uses_model(mcp_runner, brand) is True
    assert controls.refresh_status(brand)["pulls_meta"] is False

    _seed_oauth_token(brand, "meta")
    assert autosync.uses_model(mcp_runner, brand) is False
    st = controls.refresh_status(brand)
    assert st["pulls_meta"] is True
    assert "no AI cost" in st["note"]

