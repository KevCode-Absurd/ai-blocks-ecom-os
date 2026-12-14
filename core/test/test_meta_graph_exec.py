"""Unit tests for core.act.meta_graph_exec and mcp_runner fallback on transient Meta MCP outages."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from core.act import mcp_runner, meta_graph_exec


@pytest.fixture(autouse=True)
def _reset_circuit():
    meta_graph_exec.reset_mcp_circuit()
    yield
    meta_graph_exec.reset_mcp_circuit()


def _mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_graph_exec_pause_activate_budget_and_readback(tmp_path: Path):
    seen: list[tuple[str, str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = req.content.decode("utf-8", "replace")
        seen.append((req.method, req.url.path, body))
        if req.method == "GET" and req.url.path.endswith("/12345"):
            return httpx.Response(200, json={"id": "12345", "status": "PAUSED", "effective_status": "PAUSED", "daily_budget": "60000"})
        return httpx.Response(200, json={"success": True})

    with _mock_client(handler) as hc:
        r1 = meta_graph_exec.call_tool(
            tmp_path,
            "ads_update_entity",
            {"ad_account_id": "999", "entity_id": "12345", "entity_type": "campaign", "fields": json.dumps({"status": "PAUSED"})},
            client=hc,
            token="FAKE_TEST_TOKEN",
        )
        assert r1["ok"] is True and r1["via"] == "graph_api"
        assert "status=PAUSED" in seen[-1][2]

        r2 = meta_graph_exec.call_tool(
            tmp_path,
            "ads_activate_entity",
            {"ad_account_id": "999", "entity_id": "12345", "entity_type": "campaign", "publish_as_active": True},
            client=hc,
            token="FAKE_TEST_TOKEN",
        )
        assert r2["ok"] is True and r2["response"]["status"] == "ACTIVE"
        assert "status=ACTIVE" in seen[-1][2]

        r3 = meta_graph_exec.call_tool(
            tmp_path,
            "ads_get_ad_entities",
            {"ad_account_id": "999", "level": "campaign", "object_ids": ["12345"], "fields": ["id", "status", "effective_status", "daily_budget"]},
            client=hc,
            token="FAKE_TEST_TOKEN",
        )
        assert r3["ok"] is True
        st = mcp_runner.find_status(r3["response"], "12345", ("daily_budget",))
        assert st == {"status": "PAUSED", "effective_status": "PAUSED", "daily_budget": "60000"}


def test_graph_exec_create_and_duplicate(tmp_path: Path):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/act_999/campaigns"):
            assert "status=PAUSED" in req.content.decode()
            return httpx.Response(200, json={"id": "777001"})
        if req.url.path.endswith("/555/copies"):
            return httpx.Response(200, json={"copied_ad_id": "555999"})
        return httpx.Response(404, json={"error": {"message": "not found", "code": 100}})

    with _mock_client(handler) as hc:
        rc = meta_graph_exec.call_tool(
            tmp_path,
            "ads_create_campaign",
            {
                "ad_account_id": "999",
                "campaign_name": "TestCamp",
                "objective": "OUTCOME_SALES",
                "buying_type": "AUCTION",
                "campaign_daily_budget": 50000,
            },
            client=hc,
            token="FAKE_TEST_TOKEN",
        )
        assert rc["ok"] is True and rc["response"]["campaign_id"] == "777001"

        rd = meta_graph_exec.call_tool(
            tmp_path,
            "ads_duplicate_entity",
            {"ad_account_id": "999", "entity_type": "ad", "copy_requests": [{"entity_id": "555", "copy_count": 1}]},
            client=hc,
            token="FAKE_TEST_TOKEN",
        )
        assert rd["ok"] is True and mcp_runner.copy_id(rd["response"], "555") == "555999"


def test_mcp_runner_falls_back_on_transient_503_and_opens_circuit(tmp_path: Path, monkeypatch):
    from core.connect import mcp_client

    mcp_calls = {"n": 0}
    graph_calls = {"n": 0}

    monkeypatch.setattr(mcp_client, "is_ready", lambda root, srv: True)

    def fake_mcp(root, srv, tool, args, **kw):
        mcp_calls["n"] += 1
        return {"ok": False, "tool": tool, "args": args, "response": None, "error": "MCPError: Server returned an error response", "seconds": 1.0}

    def fake_graph(root, tool, args, **kw):
        graph_calls["n"] += 1
        return {"ok": True, "tool": tool, "args": args, "response": {"success": True, "entity_id": "12345"}, "error": None, "seconds": 0.3, "cost_usd": 0.0, "via": "graph_api"}

    monkeypatch.setattr(mcp_client, "call_tool", fake_mcp)
    monkeypatch.setattr(meta_graph_exec, "call_tool", fake_graph)
    monkeypatch.setattr(meta_graph_exec, "get_oauth_token", lambda root: "FAKE_TEST_TOKEN")

    r1 = mcp_runner.run_call(
        "ads_update_entity",
        {"ad_account_id": "999", "entity_id": "12345", "entity_type": "campaign", "fields": json.dumps({"status": "PAUSED"})},
        cwd=tmp_path,
    )
    assert r1["ok"] is True and r1["via"] == "graph_api" and mcp_calls["n"] == 1 and graph_calls["n"] == 1
    assert meta_graph_exec.mcp_circuit_open() is True

    # Second call within cooldown skips broken MCP proxy immediately
    r2 = mcp_runner.run_call(
        "ads_activate_entity",
        {"ad_account_id": "999", "entity_id": "12345", "entity_type": "campaign", "publish_as_active": True},
        cwd=tmp_path,
    )
    assert r2["ok"] is True and r2["via"] == "graph_api" and mcp_calls["n"] == 1 and graph_calls["n"] == 2
