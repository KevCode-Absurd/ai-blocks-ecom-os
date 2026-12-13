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


# ---------------------------------------------------------------------------
# Custom MCP paste, secrets isolation, edit/remove, and catalog presets
# ---------------------------------------------------------------------------


def test_paste_custom_mcp_url_and_json_isolates_secrets(tmp_path: Path) -> None:
    brand = tmp_path / "brand-paste"
    brand.mkdir()

    # 1. Paste bare URL
    r1 = mcp_client.import_from_paste(brand, "https://mcp.stripe.com", by="owner")
    assert r1["ok"] is True
    assert r1["count"] == 1
    assert r1["servers"][0]["id"] == "stripe"
    assert r1["servers"][0]["auth"] == "oauth2"

    # 2. Paste Claude Desktop / Cursor JSON with Bearer token and custom header
    snippet = json.dumps(
        {
            "mcpServers": {
                "my_crm": {
                    "url": "https://crm.example.com/mcp",
                    "headers": {
                        "Authorization": "Bearer super_secret_crm_token",
                        "X-Tenant-Key": "tenant_secret_999",
                    },
                }
            }
        }
    )
    r2 = mcp_client.import_from_paste(brand, snippet, by="owner")
    assert r2["ok"] is True
    assert r2["count"] == 1
    assert r2["servers"][0]["id"] == "my_crm"
    assert r2["servers"][0]["auth"] == "bearer"
    assert mcp_client.is_ready(brand, "my_crm") is True

    # Secrets MUST live in .mcp_oauth/ and NEVER in mcp_servers.yaml or status()
    yaml_txt = (brand / "mcp_servers.yaml").read_text(encoding="utf-8")
    assert "super_secret_crm_token" not in yaml_txt
    assert "tenant_secret_999" not in yaml_txt
    st_json = json.dumps(mcp_client.status(brand))
    assert "super_secret_crm_token" not in st_json
    assert "tenant_secret_999" not in st_json
    assert "X-Tenant-Key" in st_json  # header name metadata only

    # 3. Stdio command without URL is rejected with clear guidance
    with pytest.raises(ValueError, match="Streamable HTTP"):
        mcp_client.parse_mcp_paste('{"mcpServers": {"local": {"command": "npx", "args": ["foo"]}}}')

    # 4. Remove custom server deletes config + secret store cleanly
    rm = mcp_client.remove_server(brand, "my_crm")
    assert rm["ok"] is True
    assert rm["removed_config"] is True
    assert rm["removed_tokens"] is True
    assert "my_crm" not in mcp_client.list_server_ids(brand)
    assert not mcp_client.token_path(brand, "my_crm").exists()


def test_rate_limit_backoff_retries_reads_and_never_retries_writes(tmp_path: Path) -> None:
    brand = tmp_path / "brand-rl"
    brand.mkdir()
    sleeps: list[float] = []
    calls = {"read": 0, "write": 0}

    def read_invoker(_srv: str, _tool: str, _args: dict[str, Any]) -> tuple[str, Any, bool]:
        calls["read"] += 1
        if calls["read"] < 3:
            return '{"error_message": "HTTP 429 Too Many Requests (Retry-After: 1)"}', {"error_message": "HTTP 429 Too Many Requests (Retry-After: 1)"}, True
        return '{"data": [{"id": "1"}]}', {"data": [{"id": "1"}]}, False

    res = mcp_client.call_tool(
        brand,
        "meta",
        "ads_get_ad_entities",
        {"ad_account_id": "123"},
        allow_writes=False,
        max_retries=3,
        sleep_fn=sleeps.append,
        invoker=read_invoker,
    )
    assert res["ok"] is True
    assert res["retries"] == 2
    assert res["rate_limited"] is True
    assert len(sleeps) == 2

    # Write calls MUST NEVER auto-retry on rate limit (prevents duplicate creates/edits)
    def write_invoker(_srv: str, _tool: str, _args: dict[str, Any]) -> tuple[str, Any, bool]:
        calls["write"] += 1
        return '{"error_message": "Rate limit reached (code 17)"}', {"error_message": "Rate limit reached (code 17)"}, True

    wres = mcp_client.call_tool(
        brand,
        "meta",
        "ads_update_entity",
        {"ad_account_id": "123"},
        allow_writes=True,
        sleep_fn=sleeps.append,
        invoker=write_invoker,
    )
    assert wres["ok"] is False
    assert calls["write"] == 1
    assert wres["retries"] == 0


def test_agency_shared_auth_and_write_scope_detection(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    brand_a = repo / "clients" / "brand-alpha"
    brand_b = repo / "clients" / "brand-beta"
    agency = repo / "agency"
    brand_a.mkdir(parents=True)
    brand_b.mkdir(parents=True)
    agency.mkdir(parents=True)

    # Brand A's own token MUST NOT leak to Brand B
    _seed_oauth_token(brand_a, "meta", token="brand_a_only_tok")
    assert mcp_client.has_credentials(brand_a, "meta") is True
    assert mcp_client.has_credentials(brand_b, "meta") is False

    # Agency-level shared token covers Brand B (while Brand A keeps its own brand token)
    ag_tok_path = mcp_client.token_path(brand_b, "meta", scope="agency")
    ag_tok_path.parent.mkdir(parents=True, exist_ok=True)
    ag_tok_path.write_text(
        json.dumps(
            {
                "tokens": {"access_token": "agency_shared_tok", "token_type": "Bearer"},
                "scope": "ads_read ads_management ads_mcp_management",
                "connected_at": "2026-12-11T12:00:00",
            }
        ),
        encoding="utf-8",
    )
    assert mcp_client.has_credentials(brand_b, "meta") is True
    assert mcp_client.has_write_scope(brand_b, "meta") is True
    assert mcp_client.has_write_scope(brand_a, "meta") is False

    st_b = mcp_client.status(brand_b)
    assert st_b["agency_available"] is True
    meta_b = next(s for s in st_b["servers"] if s["id"] == "meta")
    assert meta_b["auth_source"] == "agency"
    assert meta_b["agency_connected"] is True
    assert meta_b["has_write_scope"] is True
    assert "agency_shared_tok" not in json.dumps(st_b)


def test_shopify_direct_mcp_switches_shop_for_multi_store_agency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    brand = tmp_path / "brand-shop-switch"
    brand.mkdir()
    _seed_oauth_token(brand, "shopify")

    state = {"active_shop": "other-brand.myshopify.com", "switched": False}

    def fake_shopify(root: Path, server: str, tool: str, args: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        if tool == "get-shop-info":
            raw = json.dumps({"shop": {"myshopifyDomain": state["active_shop"]}})
            return {"ok": True, "raw_text": raw, "response": json.loads(raw), "cost_usd": 0.0}
        if tool == "switch-shop":
            state["active_shop"] = str(args.get("shop") or "")
            state["switched"] = True
            return {"ok": True, "raw_text": '{"ok": true}', "response": {"ok": True}, "cost_usd": 0.0}
        if tool == "graphql_query":
            payload = {"data": {"orders": {"nodes": []}}}
            return {"ok": True, "raw_text": json.dumps(payload), "response": payload, "cost_usd": 0.0}
        raise AssertionError(f"Unexpected tool {tool}")

    monkeypatch.setattr(mcp_client, "call_tool", fake_shopify)
    res = shopify_mcp.pull(brand, "target-brand.myshopify.com", days=3)
    assert res["ok"] is True
    assert state["switched"] is True
    assert state["active_shop"] == "target-brand.myshopify.com"


def test_agency_discover_provision_and_rate_limited_dynamic_import(tmp_path: Path) -> None:
    from core.connect import mcp_agency

    repo = tmp_path / "agency-repo"
    seed_brand = repo / "clients" / "seed-brand"
    seed_brand.mkdir(parents=True)
    (repo / "agency").mkdir(parents=True)

    # Seed agency-level Meta + Shopify OAuth logins
    for srv in ("meta", "shopify"):
        p = mcp_client.token_path(seed_brand, srv, scope="agency")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"tokens": {"access_token": f"ag_{srv}_tok", "token_type": "Bearer"}}), encoding="utf-8")

    def fake_tools(_r: Path, srv: str) -> dict[str, Any]:
        if srv == "meta":
            return {"ok": True, "tools": ["ads_get_ad_accounts", "ads_get_ad_entities"]}
        return {"ok": True, "tools": ["list-shops", "get-shop-info", "graphql_query"]}

    def fake_call(_r: Path, srv: str, tool: str, _args: dict[str, Any]) -> dict[str, Any]:
        if srv == "meta" and tool == "ads_get_ad_accounts":
            return {
                "ok": True,
                "response": {
                    "data": [
                        {"id": "act_111222333", "name": "Lumen Skin India", "currency": "INR", "account_status": 1},
                        {"id": "act_444555666", "name": "Peak Coffee US", "currency": "USD", "account_status": 1},
                    ]
                },
            }
        if srv == "shopify" and tool == "list-shops":
            return {
                "ok": True,
                "response": {
                    "shops": [
                        {"name": "Lumen Skin", "myshopifyDomain": "lumen-skin.myshopify.com", "currencyCode": "INR"},
                        {"name": "Peak Coffee", "myshopifyDomain": "peak-coffee.myshopify.com", "currencyCode": "USD"},
                    ]
                },
            }
        return {"ok": False, "error": "unexpected"}

    disc = mcp_agency.discover_accounts(seed_brand, tools_fn=fake_tools, call_fn=fake_call)
    assert disc["ok"] is True
    assert len(disc["suggestions"]) == 2
    by_acct = {s["meta_account_id"]: s for s in disc["suggestions"]}
    assert by_acct["act_111222333"]["shopify_domain"] == "lumen-skin.myshopify.com"
    assert by_acct["act_444555666"]["shopify_domain"] == "peak-coffee.myshopify.com"

    # Provision isolated brands & run staggered sequential dynamic import
    synced: list[str] = []

    def fake_sync(b_root: Path) -> dict[str, Any]:
        synced.append(b_root.name)
        return {"ok": True, "message": f"Synced {b_root.name}"}

    prov = mcp_agency.provision_brands(
        seed_brand,
        disc["suggestions"],
        start_import=True,
        stagger_seconds=0.0,
        sync_runner=fake_sync,
    )
    assert prov["ok"] is True
    assert len(prov["created"]) == 2
    assert not prov["errors"]

    final_job = mcp_agency.wait_import(repo, timeout=10.0)
    assert final_job["state"] == "done"
    assert final_job["completed"] == 2
    assert len(synced) == 2

    # Each created brand has isolated folder, connections.yaml, and direct MCP mode
    for binfo in prov["created"]:
        ws = repo / "clients" / binfo["brand_id"]
        assert ws.is_dir()
        conn = (ws / "connections.yaml").read_text(encoding="utf-8")
        assert binfo["meta_account_id"] in conn
        assert binfo["shopify_domain"] in conn
        assert mcp_client.mode(ws) == "direct"
        assert mcp_client.is_ready(ws, "meta") is True


def test_new_mcp_routes_registered_with_rbac() -> None:
    desk_routes.load()
    assert "desk/mcp/catalog" in desk_routes.GET
    assert "desk/mcp/agency/import_status" in desk_routes.GET
    for path in ("desk/mcp/paste", "desk/mcp/remove", "desk/mcp/agency/discover", "desk/mcp/agency/provision", "desk/mcp/agency/import_cancel"):
        assert path in desk_routes.POST
        assert desk_routes.POST[path]["role"] == "owner"


# ---------------------------------------------------------------------------
# Web App HTTPS OAuth callback, onboarding MCP setup & Cloud R2 persistence
# ---------------------------------------------------------------------------


def test_web_app_oauth_callback_and_public_route_bypass(tmp_path: Path) -> None:
    import threading
    import urllib.error
    import urllib.request

    from core.console import access, serve

    # 1. Unit test _WebCallback state matching & expired state handling
    cb = mcp_client._WebCallback("https://app.useaiblocks.com/oauth/mcp/callback")
    cb.start()
    cb.bind_state("state_abc_123")
    try:
        # Unknown state returns 400 expired HTML without consuming active waiter
        status_bad, body_bad, _ = mcp_client.handle_web_oauth_callback({"code": "x", "state": "wrong_state"})
        assert status_bad == 400
        assert b"expired" in body_bad.lower()

        # Matching state wakes waiter with (code, state)
        status_ok, body_ok, ctype_ok = mcp_client.handle_web_oauth_callback({"code": "auth_code_99", "state": "state_abc_123"})
        assert status_ok == 200
        assert ctype_ok == "text/html"
        assert b"Connected to AI Blocks" in body_ok
        code, state = cb.wait(timeout=1.0)
        assert code == "auth_code_99"
        assert state == "state_abc_123"
    finally:
        cb.close()

    # 2. HTTP test: /oauth/mcp/callback works BEFORE console password gate (remote Web App mode)
    clients = tmp_path / "clients"
    brand = clients / "web-brand"
    brand.mkdir(parents=True)
    (brand / "workspace.yaml").write_text("brand_id: web-brand\ndisplay_name: Web Brand\n", encoding="utf-8")
    access.set_password(brand, "super-strong-pass-123", role="owner")

    srv = serve.make_server(brand, port=0, host="127.0.0.1")
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    cb2 = mcp_client._WebCallback(f"http://127.0.0.1:{port}/oauth/mcp/callback")
    cb2.start()
    cb2.bind_state("web_state_77")
    try:
        url = f"http://127.0.0.1:{port}/oauth/mcp/callback?code=code_from_meta&state=web_state_77"
        with urllib.request.urlopen(url, timeout=5) as resp:
            assert resp.status == 200
            assert b"Connected to AI Blocks" in resp.read()
        assert cb2.wait(timeout=1.0) == ("code_from_meta", "web_state_77")
    finally:
        cb2.close()
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


def test_onboarding_supports_shopify_mcp_and_custom_mcp_paste(tmp_path: Path) -> None:
    from core.console import os_hub_routes

    repo = tmp_path / "repo"
    seed = repo / "clients" / "seed-brand"
    seed.mkdir(parents=True)
    (seed / "workspace.yaml").write_text("brand_id: seed-brand\ndisplay_name: Seed Brand\n", encoding="utf-8")
    (repo / "agency").mkdir(parents=True)
    (repo / "agency" / "active_brand").write_text("seed-brand\n", encoding="utf-8")

    res = os_hub_routes.os_onboard(
        seed,
        {
            "name": "Nova Glow",
            "slug": "nova-glow",
            "currency": "USD",
            "market": "global_prepaid",
            "meta_route": "mcp",
            "meta_account_id": "act_555666777",
            "store_route": "shopify_mcp",
            "store_domain": "nova-glow.myshopify.com",
            "mcp_paste": "https://mcp.stripe.com",
        },
        {"by": "owner"},
    )
    assert res["ok"] is True
    assert res["brand_id"] == "nova-glow"
    assert res["mcp_imported"] == 1

    ws = repo / "clients" / "nova-glow"
    conn = (ws / "connections.yaml").read_text(encoding="utf-8")
    assert "nova-glow.myshopify.com" in conn
    assert mcp_client.mode(ws) == "direct"
    assert "stripe" in mcp_client.list_server_ids(ws)


def test_cloud_r2_preserves_mcp_servers_and_doctor_accepts_direct_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import duckdb

    from core.cloud import r2_sync, runtime
    from core.console import access

    clients = tmp_path / "clients"
    brand = clients / "cloud-mcp-brand"
    brand.mkdir(parents=True)
    (brand / "workspace.yaml").write_text("brand_id: cloud-mcp-brand\ndisplay_name: Cloud MCP\n", encoding="utf-8")
    (brand / "connections.yaml").write_text("meta:\n  route: mcp\nstore:\n  route: csv_drop\n", encoding="utf-8")
    con = duckdb.connect(str(brand / "warehouse.duckdb"))
    con.execute("CREATE TABLE IF NOT EXISTS t (x INT)")
    con.close()

    mcp_client.import_from_paste(brand, "https://mcp.stripe.com", by="owner")
    _seed_oauth_token(brand, "meta")
    access.manage(brand, "add", {"email": "owner@example.com", "role": "owner"}, "owner", 8767, "127.0.0.1")

    # doctor() recognizes connected Direct Meta MCP as cloud_ready (no Claude CLI needed)
    doc = runtime.doctor(clients)
    assert doc["brands"][0]["cloud_ready"] is True
    assert doc["brands"][0]["issues"] == []

    # R2 snapshot preserves mcp_servers.yaml while excluding raw .mcp_oauth tokens
    store = tmp_path / "r2"
    store.mkdir()
    cfg = r2_sync.SnapshotConfig(endpoint_url=store.as_uri(), bucket="bkt", prefix="d2c-os")
    pushed = r2_sync.checkpoint_and_push(brand, cfg)
    assert pushed.ok

    restored = tmp_path / "cold" / "cloud-mcp-brand"
    pulled = r2_sync.pull(restored, cfg)
    assert pulled.ok
    assert (restored / "mcp_servers.yaml").exists()
    assert "stripe" in mcp_client.list_server_ids(restored)
    assert not (restored / ".mcp_oauth").exists()

    # Optional AIB_MCP_OAUTH_JSON hydrates container-local tokens on cold boot
    monkeypatch.setenv(
        "AIB_MCP_OAUTH_JSON",
        json.dumps({"cloud-mcp-brand": {"meta": {"tokens": {"access_token": "hydrated_tok"}}}}),
    )
    hydrated = runtime.hydrate_ephemeral_secrets(tmp_path / "cold")
    assert "cloud-mcp-brand" in hydrated
    assert mcp_client.has_credentials(restored, "meta") is True


def test_self_hosted_cimd_endpoint_and_zero_external_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    import urllib.request

    from core.console import serve

    brand = tmp_path / "selfhost-brand"
    brand.mkdir()
    (brand / "workspace.yaml").write_text("brand_id: selfhost-brand\ndisplay_name: Selfhost\n", encoding="utf-8")

    # 1. Self-hosted HTTPS deployment auto-resolves CIMD URL to its own domain (no useaiblocks.com dependency)
    monkeypatch.delenv("AIB_MCP_CLIENT_METADATA_URL", raising=False)
    monkeypatch.setenv("AIB_PUBLIC_ORIGIN", "https://d2c.myagency.com")
    spec = mcp_client.server_spec(brand, "shopify")
    assert spec["client_metadata_url"] == "https://d2c.myagency.com/oauth/mcp-client.json"

    # Explicit origin argument also resolves cleanly even without AIB_PUBLIC_ORIGIN
    monkeypatch.delenv("AIB_PUBLIC_ORIGIN", raising=False)
    assert mcp_client.resolve_cimd_url(
        {"oauth_kind": "cimd"}, origin="https://ads.acme.io"
    ) == "https://ads.acme.io/oauth/mcp-client.json"

    # 2. GET /oauth/mcp-client.json works unauthenticated through serve.py
    monkeypatch.setenv("AIB_PUBLIC_ORIGIN", "https://d2c.myagency.com")
    srv = serve.make_server(brand, host="127.0.0.1", port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/oauth/mcp-client.json", timeout=5) as resp:
            assert resp.status == 200
            doc = json.loads(resp.read().decode("utf-8"))
        assert doc["client_id"] == "https://d2c.myagency.com/oauth/mcp-client.json"
        assert doc["client_uri"] == "https://d2c.myagency.com"
        assert "https://d2c.myagency.com/oauth/mcp/callback" in doc["redirect_uris"]
        assert doc["token_endpoint_auth_method"] == "none"
    finally:
        srv.shutdown()
        srv.server_close()


def test_mcp_v2_httpx2_client_and_static_client_id_and_iss(tmp_path: Path) -> None:
    import asyncio

    brand = tmp_path / "clients" / "meta-oauth-brand"
    brand.mkdir(parents=True)

    # 1. Static OAuth Client ID (Meta Developer App ID) persists in mcp_servers.yaml and bypasses DCR
    spec = mcp_client.configure_server(brand, "meta", client_id="123456789012345")
    assert spec["client_id"] == "123456789012345"
    st = mcp_client.status(brand)
    meta_st = next(s for s in st["servers"] if s["id"] == "meta")
    assert meta_st["client_id"] == "123456789012345"

    storage = mcp_client.FileTokenStorage(
        brand,
        "meta",
        static_client_id="123456789012345",
        redirect_uri="http://127.0.0.1:8767/oauth/mcp/callback",
    )
    info = asyncio.run(storage.get_client_info())
    assert info is not None
    assert info.client_id == "123456789012345"
    assert str(info.redirect_uris[0]) == "http://127.0.0.1:8767/oauth/mcp/callback"

    # 2. _build_http_client constructs an httpx2 client compatible with mcp 2.x OAuthClientProvider
    if mcp_client.sdk_available():
        client = mcp_client._build_http_client(
            brand,
            "meta",
            spec,
            timeout=15.0,
            redirect_uri="http://127.0.0.1:8767/oauth/mcp/callback",
        )
        assert client is not None
        assert "User-Agent" in client.headers
        asyncio.run(client.aclose())

    # 3. _WebCallback captures RFC 9207 `iss` and _make_callback_result wraps AuthorizationCodeResult
    cb = mcp_client._WebCallback("http://127.0.0.1:8767/oauth/mcp/callback")
    cb.start()
    cb.bind_state("st_iss_1")
    try:
        code_status, _, _ = mcp_client.handle_web_oauth_callback(
            {"code": "c_123", "state": "st_iss_1", "iss": "https://www.facebook.com/ads"}
        )
        assert code_status == 200
        code, state = cb.wait(timeout=1.0)
        assert (code, state) == ("c_123", "st_iss_1")
        assert cb.iss == "https://www.facebook.com/ads"
        res = mcp_client._make_callback_result(code, state, cb.iss)
        if hasattr(res, "code"):
            assert res.code == "c_123"
            assert res.state == "st_iss_1"
            assert res.iss == "https://www.facebook.com/ads"
    finally:
        cb.close()


def test_meta_paste_fallback_prompt_and_lean_window_plan(tmp_path: Path) -> None:
    from datetime import date
    from core.connect import mcp_capture, meta_api_runner, meta_mcp

    brand = tmp_path / "clients" / "paste-brand"
    (brand / "meta").mkdir(parents=True)
    (brand / "connections.yaml").write_text(
        "meta:\n  route: mcp\n  account_id: act_999888777\nstore:\n  route: csv_drop\n",
        encoding="utf-8",
    )
    (brand / "meta" / "insights_account_daily.csv").write_text(
        "date_start,date_stop,month,spend\n2026-12-09,2026-12-09,2026-12,1000\n",
        encoding="utf-8",
    )

    # 1. Lean Claude quick plan asks ONLY for account_daily + campaign_daily (2 calls, no ad_daily / live_status bloat)
    lean = meta_mcp.window_plan(
        brand,
        "act_999888777",
        date(2026, 12, 13),
        ad_rows="none",
        max_days=2,
        include_structure=False,
        include_live_status=False,
    )
    assert [it["item"] for it in lean["items"]] == ["account_daily", "campaign_daily"]

    # 2. Paste fallback prompt covers full missing gap (Dec 10 -> Dec 13) in 2 minimal calls
    prompt_info = mcp_capture.build_paste_prompt(brand, today=date(2026, 12, 13))
    assert prompt_info["ok"] is True
    assert prompt_info["calls"] == 2
    assert prompt_info["window"] == ["2026-12-10", "2026-12-13"]
    assert "ads_get_ad_entities" in prompt_info["prompt"]

    # 3. fallback_for_brand picks up read-only META_ACCESS_TOKEN even when route is mcp
    assert meta_api_runner.fallback_for_brand(brand) is None
    (brand / ".env").write_text("META_ACCESS_TOKEN=dummy_ro_tok\n", encoding="utf-8")
    runner = meta_api_runner.fallback_for_brand(brand)
    assert runner is not None
    assert runner.account_id == "999888777"






