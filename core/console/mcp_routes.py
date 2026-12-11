"""Console API routes for the zero-LLM code-driven remote MCP client (`core/connect/mcp_client.py`).

Routes (registered via `desk_routes`):
    GET  /api/desk/mcp/status      Status of all built-in + custom remote MCP servers and active mode (no secrets).
    POST /api/desk/mcp/connect     (owner) Start 1-click OAuth 2.1 browser sign-in or verify a Bearer MCP server.
    POST /api/desk/mcp/disconnect  (owner) Delete stored OAuth tokens for one MCP server on this brand.
    POST /api/desk/mcp/mode        (owner) Switch mode between 'direct' (default, $0 LLM) and 'claude' (fallback).
    POST /api/desk/mcp/configure   (owner) Save a custom remote MCP server URL / auth settings.
    POST /api/desk/mcp/tools       (editor) List live tools on a connected MCP server ($0 LLM).
"""

from __future__ import annotations

from pathlib import Path

from core.connect import mcp_client
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post


@route_get("desk/mcp/status")
def get_mcp_status(root: Path, _q: dict, _ctx: dict) -> dict:
    return mcp_client.status(root)


@route_post("desk/mcp/connect", role="owner")
def post_mcp_connect(root: Path, body: dict, _ctx: dict) -> dict:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id (meta, shopify, klaviyo, firecrawl, apify, or custom)")
    allow_writes = bool(body.get("allow_writes"))
    open_browser = bool(body.get("open_browser", True))
    return mcp_client.start_login(root, server, allow_writes=allow_writes, open_browser=open_browser)


@route_post("desk/mcp/disconnect", role="owner")
def post_mcp_disconnect(root: Path, body: dict, _ctx: dict) -> dict:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id to disconnect")
    return mcp_client.logout(root, server)


@route_post("desk/mcp/mode", role="owner")
def post_mcp_mode(root: Path, body: dict, ctx: dict) -> dict:
    new_mode = str(body.get("mode") or "").strip().lower()
    return mcp_client.set_mode(root, new_mode, by=str(ctx.get("by") or "owner"))


@route_post("desk/mcp/configure", role="owner")
def post_mcp_configure(root: Path, body: dict, ctx: dict) -> dict:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id")
    spec = mcp_client.configure_server(
        root,
        server,
        url=body.get("url"),
        auth=body.get("auth"),
        env_key=body.get("env_key"),
        client_metadata_url=body.get("client_metadata_url"),
        label=body.get("label"),
        by=str(ctx.get("by") or "owner"),
    )
    return {"ok": True, "server": spec}


@route_post("desk/mcp/tools", role="editor")
def post_mcp_tools(root: Path, body: dict, _ctx: dict) -> dict:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id")
    return mcp_client.list_tools(root, server)
