"""Tests for Zero-CLI Control Plane & Multi-Agent OS (PRD 17, Wave 1)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.console import agents_os_routes, control_plane_routes, desk_routes
from core.orchestrator import agent_os


@pytest.fixture()
def tmp_brand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ECOMOS_AI_OFF", "1")
    root = tmp_path / "clients" / "demo-brand"
    root.mkdir(parents=True)
    return root


def test_env_vault_crud_masks_secrets(tmp_brand: Path):
    ctx = {"by": "owner", "nomoney": False}
    secret_val = "sk_test_super_secret_token_987654"
    res = control_plane_routes.save_env(tmp_brand, {"key": "GEMINI_API_KEY", "value": secret_val}, ctx)
    assert res["ok"] is True
    assert "GEMINI_API_KEY" in res["changed"]

    view = control_plane_routes.get_env(tmp_brand, {}, ctx)
    g_item = next(x for x in view["items"] if x["name"] == "GEMINI_API_KEY")
    assert g_item["set"] is True
    assert g_item["source"] == "brand"
    assert secret_val not in g_item["preview"]
    assert g_item["preview"].endswith("7654")

    # Custom key round-trip + delete
    control_plane_routes.save_env(tmp_brand, {"key": "CUSTOM_STORE_HOOK", "value": "https://example.invalid/hook"}, ctx)
    view2 = control_plane_routes.get_env(tmp_brand, {}, ctx)
    assert any(x["name"] == "CUSTOM_STORE_HOOK" and x["custom"] for x in view2["items"])

    del_res = control_plane_routes.delete_env(tmp_brand, {"key": "CUSTOM_STORE_HOOK"}, ctx)
    assert del_res["ok"] is True
    assert not any(x["name"] == "CUSTOM_STORE_HOOK" for x in del_res["env"]["items"])
    assert (tmp_brand / ".env.bak").exists()


def test_mcp_server_crud_and_probe(tmp_brand: Path):
    ctx = {"by": "owner", "nomoney": False}
    initial = control_plane_routes.get_mcp(tmp_brand, {}, ctx)
    assert len(initial["servers"]) >= 3

    saved = control_plane_routes.save_mcp(
        tmp_brand,
        {
            "id": "custom-analytics-mcp",
            "name": "Custom Analytics MCP",
            "domain": "store_commerce",
            "transport": "http",
            "url": "https://mcp.example.invalid/stream",
            "enabled": True,
            "env_keys": ["METABASE_API_KEY"],
            "notes": "Test MCP server",
        },
        ctx,
    )
    assert saved["ok"] is True
    assert saved["probe"]["ok"] is True
    assert (tmp_brand / "config" / "mcp_servers.json").exists()

    tested = control_plane_routes.test_mcp(tmp_brand, {"id": "custom-analytics-mcp"}, ctx)
    assert tested["ok"] is True

    deleted = control_plane_routes.delete_mcp(tmp_brand, {"id": "custom-analytics-mcp"}, ctx)
    assert deleted["ok"] is True
    assert not any(s["id"] == "custom-analytics-mcp" for s in deleted["mcp"]["servers"])


def test_flow_graph_and_health_scanner(tmp_brand: Path):
    ctx = {"by": "owner", "nomoney": False}
    health = control_plane_routes.get_health(tmp_brand, {}, ctx)
    assert health["overall"] in ("broken", "warn", "ok")
    assert any(i["id"] == "wh_missing" for i in health["issues"])

    flow = control_plane_routes.get_flow(tmp_brand, {}, ctx)
    assert len(flow["stages"]) == 5

    upd = control_plane_routes.save_flow_node(
        tmp_brand,
        {"id": "src_meta", "enabled": True, "schedule": "Every 1h", "route": "Native MCP"},
        ctx,
    )
    assert upd["ok"] is True
    meta_node = next(n for st in upd["flow"]["stages"] for n in st["nodes"] if n["id"] == "src_meta")
    assert meta_node["config"]["schedule"] == "Every 1h"


def test_multi_agent_os_specialists_orchestrator_comms_and_daily_loop(tmp_brand: Path):
    ctx = {"by": "owner", "nomoney": False}
    ov = agents_os_routes.agents_overview(tmp_brand, {}, ctx)
    agents = ov["config"]["agents"]
    tiers = {a["tier"] for a in agents}
    assert tiers == {"specialist", "orchestrator", "comms"}
    assert len([a for a in agents if a["tier"] == "specialist"]) >= 6

    # Edit a specialist agent
    ed = agents_os_routes.agents_save(
        tmp_brand,
        {"id": "meta_ads", "autonomy": "auto", "max_budget_step_pct": 15, "mandate": "Defend break-even ROAS strictly."},
        ctx,
    )
    assert ed["ok"] is True
    assert ed["agent"]["autonomy"] == "auto"

    # Edit a comms recipient
    rec = agents_os_routes.agents_recipient(
        tmp_brand,
        {"id": "rec_meta", "name": "Lead Meta Buyer", "role": "meta_buyer", "channel": "slack", "address": "#meta-growth", "enabled": True},
        ctx,
    )
    assert rec["ok"] is True
    assert rec["recipient"]["channel"] == "slack"

    # Run cycle & verify role-routed Comms briefs
    cyc = agents_os_routes.agents_run_cycle(tmp_brand, {}, ctx)
    assert cyc["ok"] is True
    briefs = cyc["loop"]["role_briefs"]
    assert set(briefs.keys()) >= {"founder", "meta_buyer", "google_buyer", "creative_ops"}

    # Record EOD feedback
    fb = agents_os_routes.agents_feedback(
        tmp_brand,
        {"kind": "eod", "what_worked": "Static collection ads beat break-even.", "what_didnt": "Broad carousel tapered."},
        ctx,
    )
    assert fb["ok"] is True
    assert len(fb["loop"]["eod_feedback"]) == 1


def test_desk_routes_registered():
    desk_routes.load()
    for path in ("desk/control/health", "desk/control/env", "desk/control/mcp", "desk/control/flow", "desk/agents/overview"):
        assert path in desk_routes.GET
    for path in ("desk/control/env/save", "desk/control/mcp/save", "desk/control/sync", "desk/agents/save", "desk/agents/run-cycle", "desk/agents/feedback"):
        assert path in desk_routes.POST
