"""Console API routes for the zero-LLM code-driven remote MCP client (`core/connect/mcp_client.py`)
and agency multi-brand discovery + dynamic import (`core/connect/mcp_agency.py`).

Routes (registered via `desk_routes`):
    GET  /api/desk/mcp/status                Status of all built-in + custom remote MCP servers & active mode (no secrets).
    GET  /api/desk/mcp/catalog               Quick-add remote MCP preset templates.
    POST /api/desk/mcp/connect               (owner) Start 1-click OAuth 2.1 browser sign-in (brand or agency scope, read or read+write).
    POST /api/desk/mcp/disconnect            (owner) Delete stored OAuth/Bearer tokens for one MCP server.
    POST /api/desk/mcp/mode                  (owner) Switch mode between 'direct' (default, $0 LLM) and 'claude' (fallback).
    POST /api/desk/mcp/configure             (owner) Add or edit a remote MCP server URL, auth, headers, or API key.
    POST /api/desk/mcp/paste                 (owner) Paste an MCP URL or JSON snippet (Claude/Cursor/VS Code) to add servers.
    POST /api/desk/mcp/remove                (owner) Delete a custom MCP server or reset a built-in override.
    POST /api/desk/mcp/tools                 (editor) List live tools on a connected MCP server ($0 LLM).
    POST /api/desk/mcp/agency/discover       (owner) Discover all Meta ad accounts & Shopify stores via zero-LLM MCP.
    POST /api/desk/mcp/agency/provision      (owner) Separate selected accounts into isolated brands & start safe dynamic import.
    GET  /api/desk/mcp/agency/import_status  Live progress of the rate-limited multi-brand import queue.
    POST /api/desk/mcp/agency/import_cancel  (owner) Cancel an active multi-brand import queue.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.connect import mcp_agency, mcp_client
from core.console.desk_routes import get as route_get
from core.console.desk_routes import post as route_post


@route_get("desk/mcp/status")
def get_mcp_status(root: Path, _q: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    return mcp_client.status(root)


get_mcp_status.nocache = True


@route_get("desk/mcp/catalog")
def get_mcp_catalog(_root: Path, _q: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "catalog": mcp_client.catalog()}


@route_post("desk/mcp/connect", role="owner")
def post_mcp_connect(root: Path, body: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id (meta, shopify, klaviyo, firecrawl, apify, or custom)")
    allow_writes = bool(body.get("allow_writes"))
    open_browser = bool(body.get("open_browser", True))
    scope = str(body.get("scope") or "brand").strip().lower()
    redirect_origin = str(body.get("origin") or body.get("redirect_origin") or "").strip() or None
    return mcp_client.start_login(
        root,
        server,
        allow_writes=allow_writes,
        open_browser=open_browser,
        scope=scope,
        redirect_origin=redirect_origin,
    )


@route_post("desk/mcp/disconnect", role="owner")
def post_mcp_disconnect(root: Path, body: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id to disconnect")
    scope = str(body.get("scope") or "brand").strip().lower()
    return mcp_client.logout(root, server, scope=scope)


@route_post("desk/mcp/mode", role="owner")
def post_mcp_mode(root: Path, body: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    new_mode = str(body.get("mode") or "").strip().lower()
    return mcp_client.set_mode(root, new_mode, by=str(ctx.get("by") or "owner"))


@route_post("desk/mcp/configure", role="owner")
def post_mcp_configure(root: Path, body: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id")
    headers_raw = body.get("headers")
    headers = headers_raw if isinstance(headers_raw, dict) else None
    spec = mcp_client.configure_server(
        root,
        server,
        url=body.get("url"),
        auth=body.get("auth"),
        env_key=body.get("env_key"),
        client_id=body.get("client_id"),
        client_metadata_url=body.get("client_metadata_url"),
        label=body.get("label"),
        group=body.get("group"),
        write_url=body.get("write_url"),
        scope_read=body.get("scope_read"),
        scope_write=body.get("scope_write"),
        note=body.get("note"),
        use_agency_auth=body.get("use_agency_auth") if "use_agency_auth" in body else None,
        bearer_token=body.get("bearer_token"),
        headers=headers,
        scope=str(body.get("scope") or "brand").strip().lower(),
        by=str(ctx.get("by") or "owner"),
    )
    return {"ok": True, "server": spec}


@route_post("desk/mcp/paste", role="owner")
def post_mcp_paste(root: Path, body: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    raw_text = str(body.get("text") or body.get("config") or body.get("url") or "").strip()
    if not raw_text:
        raise ValueError("Paste an MCP server URL (https://...) or JSON snippet.")
    scope = str(body.get("scope") or "brand").strip().lower()
    return mcp_client.import_from_paste(
        root,
        raw_text,
        scope=scope,
        by=str(ctx.get("by") or "owner"),
        default_id=str(body.get("server") or "").strip().lower() or None,
        default_label=str(body.get("label") or "").strip() or None,
    )


@route_post("desk/mcp/remove", role="owner")
def post_mcp_remove(root: Path, body: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id to remove")
    scope = str(body.get("scope") or "brand").strip().lower()
    return mcp_client.remove_server(root, server, scope=scope)


@route_post("desk/mcp/tools", role="editor")
def post_mcp_tools(root: Path, body: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    server = str(body.get("server") or "").strip().lower()
    if not server:
        raise ValueError("Provide a server id")
    return mcp_client.list_tools(root, server)


@route_post("desk/mcp/agency/discover", role="owner")
def post_mcp_agency_discover(root: Path, _body: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    return mcp_agency.discover_accounts(root)


@route_post("desk/mcp/agency/provision", role="owner", write=True)
def post_mcp_agency_provision(root: Path, body: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    brands = body.get("brands")
    if not isinstance(brands, list) or not brands:
        raise ValueError("Provide a non-empty list of brands to create or connect.")
    start_import = bool(body.get("start_import", True))
    stagger = float(body.get("stagger_seconds", 3.0))
    return mcp_agency.provision_brands(
        root,
        brands,
        start_import=start_import,
        stagger_seconds=stagger,
        by=str(ctx.get("by") or "owner"),
    )


@route_get("desk/mcp/agency/import_status")
def get_mcp_agency_import_status(root: Path, _q: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    return mcp_agency.import_status(root)


get_mcp_agency_import_status.nocache = True


@route_post("desk/mcp/agency/import_cancel", role="owner")
def post_mcp_agency_import_cancel(root: Path, _body: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    return mcp_agency.cancel_import(root)


@route_get("desk/mcp/meta/paste_prompt")
def get_meta_paste_prompt(root: Path, q: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    from core.connect import mcp_capture

    inc_ad = str((q.get("ad_daily") or [""])[-1] if isinstance(q.get("ad_daily"), list) else q.get("ad_daily") or "").lower() in ("1", "true", "yes")
    return mcp_capture.build_paste_prompt(root, include_ad_daily=inc_ad)


get_meta_paste_prompt.nocache = True


@route_post("desk/mcp/meta/paste_ingest", role="editor")
def post_meta_paste_ingest(root: Path, body: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
    from core.connect import mcp_capture

    raw = str(body.get("text") or body.get("json") or "").strip()
    if not raw:
        raise ValueError("Paste the JSON response from Claude's Meta Ads connector first.")
    return mcp_capture.ingest_pasted_meta(root, raw)
