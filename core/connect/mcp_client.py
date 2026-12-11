"""Code-driven remote MCP client (Zero-LLM default via official `mcp` Python SDK).

Connects directly to remote Streamable HTTP MCP servers (Meta Ads MCP, Shopify MCP,
Klaviyo MCP, Firecrawl MCP, Apify MCP, and custom servers) using OAuth 2.1 + PKCE
(Dynamic Client Registration or Client ID Metadata Document) or Bearer API keys,
and executes `session.call_tool(...)` deterministically in Python with $0 LLM cost.

Per-brand isolation:
  - OAuth tokens and DCR client credentials live strictly inside
    `clients/<brand>/.mcp_oauth/<server_id>.json` (chmod 0600 on POSIX, gitignored,
    excluded from R2 snapshots and LLM file reads).
  - Never returns token values in status payloads, logs, or error strings.

Modes (`clients/<brand>/mcp_servers.yaml` -> `mode`):
  - `direct` (DEFAULT): Python MCP SDK calls remote MCP tools directly ($0 LLM).
    Falls back gracefully to the Claude CLI connector only when a server is not
    signed in yet (so existing Claude-connected setups continue working seamlessly).
  - `claude`: Explicitly forces the legacy `claude -p` connector path.

CLI:
    python -m core.connect.mcp_client status <brand>
    python -m core.connect.mcp_client login  <brand> <meta|shopify|klaviyo|...> [--write]
    python -m core.connect.mcp_client logout <brand> <server>
    python -m core.connect.mcp_client tools  <brand> <server>
    python -m core.connect.mcp_client mode   <brand> <direct|claude>
"""

from __future__ import annotations

import argparse
import asyncio
import http.server
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal

import httpx
import yaml
from pydantic import AnyUrl

from core import env_util

McpMode = Literal["direct", "claude"]
DEFAULT_MODE: McpMode = "direct"
MODES: tuple[str, ...] = ("direct", "claude")

OAUTH_DIR_NAME = ".mcp_oauth"
CONFIG_FILE_NAME = "mcp_servers.yaml"
DEFAULT_CALLBACK_PORT = 8791
DEFAULT_CIMD_URL = "https://useaiblocks.com/oauth/mcp-client.json"
SERVER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")

# Official remote Streamable HTTP MCP endpoints verified live (Dec 2026).
BUILTIN_SERVERS: dict[str, dict[str, Any]] = {
    "meta": {
        "id": "meta",
        "label": "Meta Ads MCP",
        "group": "Ads",
        "url": "https://mcp.facebook.com/ads",
        "auth": "oauth2",
        "oauth_kind": "dcr",
        "scope_read": "ads_read",
        "scope_write": (
            "ads_read ads_management catalog_management pages_show_list "
            "pages_manage_ads ads_mcp_management"
        ),
        "note": "Official Meta Ads remote MCP. One-click Facebook Business sign-in (no Meta Developer App needed).",
    },
    "shopify": {
        "id": "shopify",
        "label": "Shopify MCP",
        "group": "Store",
        "url": "https://setup.shopify.com/mcp",
        "auth": "oauth2",
        "oauth_kind": "cimd",
        "scope_read": "read_all_orders read_analytics read_products read_inventory",
        "scope_write": "read_all_orders read_analytics read_products read_inventory",
        "note": "Official Shopify Admin remote MCP (or custom hosted Shopify MCP URL with Bearer token).",
    },
    "klaviyo": {
        "id": "klaviyo",
        "label": "Klaviyo MCP",
        "group": "Messages",
        "url": "https://mcp.klaviyo.com/mcp?read-only=true",
        "write_url": "https://mcp.klaviyo.com/mcp",
        "auth": "oauth2",
        "oauth_kind": "dcr",
        "scope_read": "",
        "scope_write": "",
        "note": "Official Klaviyo remote MCP. One-click OAuth sign-in (read-only by default).",
    },
    "firecrawl": {
        "id": "firecrawl",
        "label": "Firecrawl MCP",
        "group": "Search",
        "url": "https://mcp.firecrawl.dev/mcp",
        "auth": "bearer",
        "env_key": "FIRECRAWL_API_KEY",
        "note": "Official Firecrawl remote MCP using FIRECRAWL_API_KEY from .env.",
    },
    "apify": {
        "id": "apify",
        "label": "Apify MCP",
        "group": "Search",
        "url": "https://mcp.apify.com",
        "auth": "bearer",
        "env_key": "APIFY_API_KEY",
        "note": "Official Apify remote MCP using APIFY_API_KEY from .env.",
    },
}

_LOGIN_LOCK = threading.Lock()
_LOGIN_SESSIONS: dict[str, dict[str, Any]] = {}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clean_server_id(server_id: str) -> str:
    sid = str(server_id or "").strip().lower()
    if not SERVER_ID_RE.fullmatch(sid):
        raise ValueError(f"Invalid MCP server id {server_id!r} (lowercase letters, digits, - and _ only)")
    return sid


def sdk_available() -> bool:
    """Return True if the official `mcp` Python SDK with Streamable HTTP + OAuth is importable."""
    try:
        from mcp import ClientSession
        from mcp.client.auth import OAuthClientProvider
        from mcp.client.streamable_http import streamable_http_client

        return bool(ClientSession and OAuthClientProvider and streamable_http_client)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Brand config (`clients/<brand>/mcp_servers.yaml`) and mode
# ---------------------------------------------------------------------------


def _config_path(root: Path) -> Path:
    return Path(root) / CONFIG_FILE_NAME


def _load_config(root: Path) -> dict[str, Any]:
    p = _config_path(root)
    if not p.is_file():
        return {}
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _save_config(root: Path, data: dict[str, Any]) -> None:
    p = _config_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".yaml.tmp")
    header = "# Direct code-driven MCP client settings (zero-LLM default). OAuth tokens live in .mcp_oauth/.\n"
    tmp.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    os.replace(tmp, p)


def mode(root: Path | str | None) -> McpMode:
    """Return active MCP execution mode for a brand: 'direct' (default, zero-LLM) or 'claude'."""
    env_override = (os.environ.get("AIB_MCP_MODE") or "").strip().lower()
    if env_override in MODES:
        return "claude" if env_override == "claude" else "direct"
    if not root:
        return DEFAULT_MODE
    cfg = _load_config(Path(root))
    raw = str(cfg.get("mode") or "").strip().lower()
    if raw in MODES:
        return "claude" if raw == "claude" else "direct"
    try:
        from core.engine.tuning import Tuning

        t_mode = str(Tuning(Path(root)).get("mcp.mode", "") or "").strip().lower()
        if t_mode in MODES:
            return "claude" if t_mode == "claude" else "direct"
    except Exception:
        pass
    return DEFAULT_MODE


def set_mode(root: Path | str, new_mode: str, *, by: str = "owner") -> dict[str, Any]:
    """Persist MCP mode ('direct' or 'claude') in `clients/<brand>/mcp_servers.yaml`."""
    m = str(new_mode or "").strip().lower()
    if m not in MODES:
        raise ValueError(f"MCP mode must be one of {list(MODES)}, got {new_mode!r}")
    root_p = Path(root)
    cfg = _load_config(root_p)
    cfg["mode"] = m
    cfg["updated_at"] = _now_iso()
    cfg["updated_by"] = str(by or "owner")[:80]
    _save_config(root_p, cfg)
    return {"ok": True, "mode": m, "updated_at": cfg["updated_at"]}


def configure_server(
    root: Path | str,
    server_id: str,
    *,
    url: str | None = None,
    auth: str | None = None,
    env_key: str | None = None,
    client_metadata_url: str | None = None,
    label: str | None = None,
    by: str = "owner",
) -> dict[str, Any]:
    """Save or override a remote MCP server entry in `clients/<brand>/mcp_servers.yaml`."""
    sid = _clean_server_id(server_id)
    root_p = Path(root)
    cfg = _load_config(root_p)
    servers = cfg.setdefault("servers", {})
    if not isinstance(servers, dict):
        servers = {}
        cfg["servers"] = servers
    entry = dict(servers.get(sid) or {})
    if url is not None:
        u = str(url).strip()
        if u and not re.match(r"^https?://", u, re.I):
            raise ValueError("MCP server URL must start with https:// or http://")
        if u:
            entry["url"] = u
        else:
            entry.pop("url", None)
    if auth is not None:
        a = str(auth).strip().lower()
        if a not in ("oauth2", "bearer", "none"):
            raise ValueError("auth must be 'oauth2', 'bearer', or 'none'")
        entry["auth"] = a
    if env_key is not None:
        ek = str(env_key).strip()
        if ek and not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", ek):
            raise ValueError("env_key must be an uppercase environment variable name")
        if ek:
            entry["env_key"] = ek
        else:
            entry.pop("env_key", None)
    if client_metadata_url is not None:
        cmu = str(client_metadata_url).strip()
        if cmu and not re.match(r"^https://", cmu, re.I):
            raise ValueError("client_metadata_url must start with https://")
        if cmu:
            entry["client_metadata_url"] = cmu
        else:
            entry.pop("client_metadata_url", None)
    if label is not None:
        entry["label"] = str(label).strip()[:80]
    entry["updated_at"] = _now_iso()
    entry["updated_by"] = str(by or "owner")[:80]
    servers[sid] = entry
    _save_config(root_p, cfg)
    return server_spec(root_p, sid)


def server_spec(root: Path | str | None, server_id: str, *, allow_writes: bool = False) -> dict[str, Any]:
    """Resolve effective spec for a built-in or brand-configured remote MCP server."""
    sid = _clean_server_id(server_id)
    base = dict(BUILTIN_SERVERS.get(sid) or {"id": sid, "label": sid, "group": "Custom", "url": "", "auth": "oauth2"})
    if root:
        cfg = _load_config(Path(root))
        servers = cfg.get("servers")
        if isinstance(servers, dict) and isinstance(servers.get(sid), dict):
            base.update({k: v for k, v in servers[sid].items() if v is not None})
    if allow_writes and base.get("write_url"):
        base["url"] = base["write_url"]
    if base.get("oauth_kind") == "cimd" and not base.get("client_metadata_url"):
        base["client_metadata_url"] = (os.environ.get("AIB_MCP_CLIENT_METADATA_URL") or DEFAULT_CIMD_URL).strip()
    return base


def list_server_ids(root: Path | str | None) -> list[str]:
    ids = list(BUILTIN_SERVERS.keys())
    if root:
        cfg = _load_config(Path(root))
        servers = cfg.get("servers")
        if isinstance(servers, dict):
            for k in servers:
                ks = str(k).strip().lower()
                if SERVER_ID_RE.fullmatch(ks) and ks not in ids:
                    ids.append(ks)
    return ids


# ---------------------------------------------------------------------------
# Brand-isolated OAuth token storage (`clients/<brand>/.mcp_oauth/<id>.json`)
# ---------------------------------------------------------------------------


def oauth_dir(root: Path | str) -> Path:
    return Path(root) / OAUTH_DIR_NAME


def token_path(root: Path | str, server_id: str) -> Path:
    sid = _clean_server_id(server_id)
    return oauth_dir(root) / f"{sid}.json"


def _read_store(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_store(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class FileTokenStorage:
    """Brand-isolated persistent TokenStorage for `mcp.client.auth.OAuthClientProvider`."""

    def __init__(self, root: Path | str, server_id: str) -> None:
        self.root = Path(root)
        self.server_id = _clean_server_id(server_id)
        self.path = token_path(self.root, self.server_id)

    async def get_tokens(self) -> Any:
        from mcp.shared.auth import OAuthToken

        data = _read_store(self.path).get("tokens")
        if not isinstance(data, dict) or not data.get("access_token"):
            return None
        try:
            return OAuthToken.model_validate(data)
        except Exception:
            return None

    async def set_tokens(self, tokens: Any) -> None:
        cur = _read_store(self.path)
        cur["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        cur["connected_at"] = cur.get("connected_at") or _now_iso()
        cur["refreshed_at"] = _now_iso()
        _write_store(self.path, cur)

    async def get_client_info(self) -> Any:
        from mcp.shared.auth import OAuthClientInformationFull

        data = _read_store(self.path).get("client_info")
        if not isinstance(data, dict) or not data.get("client_id"):
            return None
        try:
            return OAuthClientInformationFull.model_validate(data)
        except Exception:
            return None

    async def set_client_info(self, client_info: Any) -> None:
        cur = _read_store(self.path)
        cur["client_info"] = client_info.model_dump(mode="json", exclude_none=True)
        _write_store(self.path, cur)


def _bearer_for(root: Path | str, spec: dict[str, Any]) -> str:
    """Resolve Bearer API token for bearer-auth MCP servers from brand/shared .env or process env."""
    env_key = str(spec.get("env_key") or "").strip()
    if not env_key:
        return ""
    return env_util.get_key(Path(root), env_key) or (os.environ.get(env_key) or "").strip()


def has_credentials(root: Path | str | None, server_id: str) -> bool:
    """True when this brand has stored OAuth tokens or a configured Bearer key for `server_id`."""
    if not root:
        return False
    root_p = Path(root)
    spec = server_spec(root_p, server_id)
    if not spec.get("url"):
        return False
    auth_kind = str(spec.get("auth") or "oauth2").lower()
    if auth_kind == "none":
        return True
    if auth_kind == "bearer":
        return bool(_bearer_for(root_p, spec))
    store = _read_store(token_path(root_p, server_id))
    tokens = store.get("tokens")
    return isinstance(tokens, dict) and bool(str(tokens.get("access_token") or "").strip())


def is_ready(root: Path | str | None, server_id: str) -> bool:
    """True when direct zero-LLM MCP execution should be used for `(root, server_id)`."""
    if not root or mode(root) != "direct":
        return False
    if not sdk_available():
        return False
    return has_credentials(root, server_id)


def logout(root: Path | str, server_id: str) -> dict[str, Any]:
    """Delete stored OAuth tokens for a server inside this brand's folder."""
    sid = _clean_server_id(server_id)
    p = token_path(Path(root), sid)
    removed = False
    if p.is_file():
        p.unlink()
        removed = True
    return {"ok": True, "server": sid, "removed": removed}


def status(root: Path | str) -> dict[str, Any]:
    """Safe status summary for all direct MCP servers (booleans & metadata only, never token values)."""
    root_p = Path(root)
    cur_mode = mode(root_p)
    sdk_ok = sdk_available()
    servers_out: list[dict[str, Any]] = []
    for sid in list_server_ids(root_p):
        spec = server_spec(root_p, sid)
        auth_kind = str(spec.get("auth") or "oauth2").lower()
        store = _read_store(token_path(root_p, sid)) if auth_kind == "oauth2" else {}
        connected = has_credentials(root_p, sid)
        login_key = f"{root_p.resolve()}::{sid}"
        with _LOGIN_LOCK:
            pending = dict(_LOGIN_SESSIONS.get(login_key) or {})
        tools = store.get("tools") if isinstance(store.get("tools"), list) else []
        servers_out.append(
            {
                "id": sid,
                "label": spec.get("label") or sid,
                "group": spec.get("group") or "Custom",
                "url": spec.get("url") or "",
                "auth": auth_kind,
                "oauth_kind": spec.get("oauth_kind") or "",
                "env_key": spec.get("env_key") or "",
                "connected": connected,
                "ready": bool(cur_mode == "direct" and sdk_ok and connected),
                "connected_at": store.get("connected_at"),
                "refreshed_at": store.get("refreshed_at"),
                "scope": store.get("scope") or "",
                "tools_count": len(tools),
                "tools": tools[:40],
                "note": spec.get("note") or "",
                "login_state": pending.get("state") or "idle",
                "authorize_url": pending.get("authorize_url") if pending.get("state") == "waiting_browser" else None,
                "login_error": pending.get("error") if pending.get("state") == "failed" else None,
            }
        )
    return {
        "mode": cur_mode,
        "sdk_available": sdk_ok,
        "servers": servers_out,
    }


# ---------------------------------------------------------------------------
# Loopback OAuth 2.1 callback server & 1-click login
# ---------------------------------------------------------------------------


def _pick_callback_port(preferred: int = DEFAULT_CALLBACK_PORT) -> int:
    env_port = (os.environ.get("AIB_MCP_OAUTH_PORT") or "").strip()
    if env_port.isdigit():
        preferred = int(env_port)
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
            except OSError:
                continue
    return preferred


_CALLBACK_OK_HTML = (
    "<!doctype html><html><head><meta charset='utf-8'><title>AI Blocks MCP Connected</title>"
    "<style>body{font-family:system-ui,sans-serif;background:#0c1426;color:#eef2ff;display:grid;"
    "place-items:center;height:100vh;margin:0}.card{background:#16213a;border:2px solid #8d6bff;"
    "border-radius:12px;padding:28px 34px;max-width:420px;text-align:center}h1{margin:0 0 10px;"
    "font-size:20px;color:#fff}p{margin:0;color:#b7c2dc;font-size:14px;line-height:1.5}</style>"
    "</head><body><div class='card'><h1>Connected to AI Blocks</h1>"
    "<p>Sign-in finished. You can close this tab and go back to AI Blocks D2C OS.</p></div></body></html>"
)


class _LoopbackCallback:
    """One-shot loopback HTTP receiver for OAuth 2.1 `?code=...&state=...`."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.redirect_uri = f"http://127.0.0.1:{port}/oauth/callback"
        self.event = threading.Event()
        self.code: str | None = None
        self.state: str | None = None
        self.error: str | None = None
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path != "/oauth/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                q = urllib.parse.parse_qs(parsed.query)
                if q.get("error"):
                    parent.error = (q.get("error_description") or q["error"])[0]
                else:
                    parent.code = (q.get("code") or [None])[0]
                    parent.state = (q.get("state") or [None])[0]
                body = _CALLBACK_OK_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                parent.event.set()

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def wait(self, timeout: float = 180.0) -> tuple[str, str | None]:
        if not self.event.wait(timeout=timeout):
            raise TimeoutError(f"OAuth sign-in timed out after {int(timeout)}s")
        if self.error:
            raise RuntimeError(f"OAuth sign-in refused: {self.error}")
        if not self.code:
            raise RuntimeError("OAuth callback arrived without an authorization code")
        return self.code, self.state

    def close(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except OSError:
                pass
            self._server = None


def _build_http_client(
    root: Path,
    server_id: str,
    spec: dict[str, Any],
    *,
    timeout: float,
    redirect_handler: Callable[[str], Any] | None = None,
    callback_handler: Callable[[], Any] | None = None,
    redirect_uri: str | None = None,
    scope: str | None = None,
    bearer_override: str | None = None,
) -> httpx.AsyncClient:
    auth_kind = str(spec.get("auth") or "oauth2").lower()
    headers: dict[str, str] = {}
    auth: httpx.Auth | None = None

    if bearer_override:
        headers["Authorization"] = f"Bearer {bearer_override}"
    elif auth_kind == "bearer":
        tok = _bearer_for(root, spec)
        if not tok:
            ek = spec.get("env_key") or "API_KEY"
            raise RuntimeError(f"Add {ek} to the brand's .env to use {spec.get('label') or server_id}")
        headers["Authorization"] = f"Bearer {tok}"
    elif auth_kind == "oauth2":
        from mcp.client.auth import OAuthClientProvider
        from mcp.shared.auth import OAuthClientMetadata

        cb_uri = redirect_uri or f"http://127.0.0.1:{DEFAULT_CALLBACK_PORT}/oauth/callback"
        eff_scope = scope if scope is not None else str(spec.get("scope_read") or "")
        meta = OAuthClientMetadata(
            client_name="AI Blocks D2C OS",
            client_uri=AnyUrl("https://useaiblocks.com"),
            redirect_uris=[AnyUrl(cb_uri)],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
            scope=eff_scope or None,
        )
        storage = FileTokenStorage(root, server_id)
        cimd = str(spec.get("client_metadata_url") or "").strip() or None

        async def _no_interactive_redirect(_url: str) -> None:
            raise RuntimeError(
                f"{spec.get('label') or server_id} needs sign-in. Run: python -m core.connect.mcp_client login {root.name} {server_id}"
            )

        async def _no_interactive_callback() -> tuple[str, str | None]:
            raise RuntimeError(f"{spec.get('label') or server_id} sign-in required")

        auth = OAuthClientProvider(
            server_url=str(spec["url"]),
            client_metadata=meta,
            storage=storage,
            redirect_handler=redirect_handler or _no_interactive_redirect,
            callback_handler=callback_handler or _no_interactive_callback,
            client_metadata_url=cimd,
        )

    return httpx.AsyncClient(
        auth=auth,
        headers=headers,
        timeout=httpx.Timeout(timeout, read=max(timeout, 120.0)),
        follow_redirects=True,
    )


async def _login_async(
    root: Path,
    server_id: str,
    *,
    allow_writes: bool = False,
    open_browser: bool = True,
    timeout: float = 180.0,
    on_authorize_url: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    spec = server_spec(root, server_id, allow_writes=allow_writes)
    url = str(spec.get("url") or "").strip()
    if not url:
        raise ValueError(f"No MCP server URL configured for {server_id!r}")

    auth_kind = str(spec.get("auth") or "oauth2").lower()
    if auth_kind != "oauth2":
        # Bearer or open MCP server: verify by listing tools directly
        tools = await _list_tools_async(root, server_id, timeout=min(timeout, 45.0))
        return {"ok": True, "server": server_id, "url": url, "tools": tools, "tools_count": len(tools)}

    port = _pick_callback_port()
    cb = _LoopbackCallback(port)
    cb.start()
    auth_urls: list[str] = []

    async def _redirect(auth_url: str) -> None:
        auth_urls.append(auth_url)
        if on_authorize_url:
            on_authorize_url(auth_url)
        if open_browser:
            webbrowser.open(auth_url)

    async def _callback() -> tuple[str, str | None]:
        return await asyncio.to_thread(cb.wait, timeout)

    scope = str(spec.get("scope_write") if allow_writes else spec.get("scope_read") or "")
    try:
        async with _build_http_client(
            root,
            server_id,
            spec,
            timeout=timeout,
            redirect_handler=_redirect,
            callback_handler=_callback,
            redirect_uri=cb.redirect_uri,
            scope=scope,
        ) as http_client:
            async with streamable_http_client(url, http_client=http_client) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    tool_names = [t.name for t in (listed.tools or [])]
    finally:
        cb.close()

    # Persist discovered tool metadata alongside stored OAuth tokens
    p = token_path(root, server_id)
    cur = _read_store(p)
    cur["server_url"] = url
    cur["scope"] = scope or ("write" if allow_writes else "read")
    cur["tools"] = tool_names
    cur["connected_at"] = cur.get("connected_at") or _now_iso()
    _write_store(p, cur)
    return {
        "ok": True,
        "server": server_id,
        "url": url,
        "tools": tool_names,
        "tools_count": len(tool_names),
        "connected_at": cur["connected_at"],
    }


def login(
    root: Path | str,
    server_id: str,
    *,
    allow_writes: bool = False,
    open_browser: bool = True,
    timeout: float = 180.0,
    on_authorize_url: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run the 1-click OAuth 2.1 browser sign-in flow for a remote MCP server."""
    if not sdk_available():
        return {"ok": False, "error": "The mcp Python SDK is not installed in this Python environment."}
    try:
        return asyncio.run(
            _login_async(
                Path(root),
                _clean_server_id(server_id),
                allow_writes=allow_writes,
                open_browser=open_browser,
                timeout=timeout,
                on_authorize_url=on_authorize_url,
            )
        )
    except Exception as exc:
        return {"ok": False, "server": server_id, "error": f"{type(exc).__name__}: {str(exc)[:280]}"}


def start_login(
    root: Path | str,
    server_id: str,
    *,
    allow_writes: bool = False,
    open_browser: bool = True,
    timeout: float = 180.0,
) -> dict[str, Any]:
    """Start non-blocking OAuth 2.1 login for Console UI; returns authorize_url as soon as ready."""
    root_p = Path(root).resolve()
    sid = _clean_server_id(server_id)
    spec = server_spec(root_p, sid, allow_writes=allow_writes)
    if str(spec.get("auth") or "oauth2").lower() != "oauth2":
        return login(root_p, sid, allow_writes=allow_writes, open_browser=False, timeout=45.0)

    key = f"{root_p}::{sid}"
    url_ready = threading.Event()

    with _LOGIN_LOCK:
        _LOGIN_SESSIONS[key] = {
            "state": "starting",
            "authorize_url": None,
            "error": None,
            "started_at": _now_iso(),
        }

    def _on_url(auth_url: str) -> None:
        with _LOGIN_LOCK:
            _LOGIN_SESSIONS[key]["state"] = "waiting_browser"
            _LOGIN_SESSIONS[key]["authorize_url"] = auth_url
        url_ready.set()

    def _worker() -> None:
        res = login(
            root_p,
            sid,
            allow_writes=allow_writes,
            open_browser=open_browser,
            timeout=timeout,
            on_authorize_url=_on_url,
        )
        with _LOGIN_LOCK:
            if res.get("ok"):
                _LOGIN_SESSIONS[key]["state"] = "connected"
                _LOGIN_SESSIONS[key]["tools_count"] = res.get("tools_count", 0)
            else:
                _LOGIN_SESSIONS[key]["state"] = "failed"
                _LOGIN_SESSIONS[key]["error"] = res.get("error") or "Sign-in failed"
        url_ready.set()

    threading.Thread(target=_worker, daemon=True).start()
    url_ready.wait(timeout=12.0)
    with _LOGIN_LOCK:
        snap = dict(_LOGIN_SESSIONS.get(key) or {})
    return {
        "ok": snap.get("state") in ("waiting_browser", "connected", "starting"),
        "server": sid,
        "state": snap.get("state") or "starting",
        "authorize_url": snap.get("authorize_url"),
        "error": snap.get("error"),
    }


# ---------------------------------------------------------------------------
# Zero-LLM tool discovery and execution (`call_tool`, `call_batch`, `list_tools`)
# ---------------------------------------------------------------------------


def _extract_mcp_text(result: Any) -> tuple[str, Any, bool]:
    """Normalize an MCP `CallToolResult` into `(raw_text, parsed_obj, is_error)`."""
    is_err = bool(getattr(result, "isError", False))
    structured = getattr(result, "structuredContent", None)
    parts: list[str] = []
    for item in getattr(result, "content", None) or []:
        txt = getattr(item, "text", None)
        if isinstance(txt, str):
            parts.append(txt)
        elif isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])
    raw_text = "\n".join(parts).strip()
    if not raw_text and structured is not None:
        raw_text = json.dumps(structured, ensure_ascii=False)
    parsed: Any = structured
    if parsed is None and raw_text:
        try:
            parsed = json.loads(raw_text)
        except ValueError:
            parsed = raw_text
    return raw_text, parsed, is_err


def _next_cursor_from(parsed: Any, tool_name: str) -> tuple[str | None, str]:
    """Extract pagination cursor and parameter name from a Meta MCP response if another page exists."""
    if not isinstance(parsed, dict):
        return None, "cursor"
    pag = parsed.get("pagination")
    if isinstance(pag, dict):
        cur = pag.get("next_cursor") or pag.get("cursor")
        if cur and pag.get("has_next_page", True):
            return str(cur), "cursor"
    pinfo = parsed.get("page_info")
    if isinstance(pinfo, dict):
        if pinfo.get("has_next_page") and pinfo.get("after_cursor"):
            key = "cursor" if tool_name == "ads_catalog_list_products" else "after_cursor"
            return str(pinfo["after_cursor"]), key
    return None, "cursor"


async def _list_tools_async(root: Path, server_id: str, *, timeout: float = 45.0) -> list[str]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    spec = server_spec(root, server_id)
    url = str(spec.get("url") or "").strip()
    if not url:
        raise ValueError(f"No URL configured for MCP server {server_id!r}")
    async with _build_http_client(root, server_id, spec, timeout=timeout) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                listed = await session.list_tools()
                return [t.name for t in (listed.tools or [])]


def list_tools(root: Path | str, server_id: str, *, timeout: float = 45.0) -> dict[str, Any]:
    """List remote MCP tools directly via Python SDK ($0 LLM)."""
    if not sdk_available():
        return {"ok": False, "tools": [], "error": "mcp Python SDK not installed"}
    try:
        tools = asyncio.run(_list_tools_async(Path(root), _clean_server_id(server_id), timeout=timeout))
        return {"ok": True, "server": server_id, "tools": tools, "tools_count": len(tools)}
    except Exception as exc:
        return {"ok": False, "server": server_id, "tools": [], "error": f"{type(exc).__name__}: {str(exc)[:260]}"}


async def _call_tool_async(
    root: Path,
    server_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    timeout: float = 120.0,
    allow_writes: bool = False,
) -> tuple[str, Any, bool]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    spec = server_spec(root, server_id, allow_writes=allow_writes)
    url = str(spec.get("url") or "").strip()
    if not url:
        raise ValueError(f"No URL configured for MCP server {server_id!r}")
    async with _build_http_client(root, server_id, spec, timeout=timeout) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                res = await session.call_tool(tool_name, arguments=arguments)
                return _extract_mcp_text(res)


def call_tool(
    root: Path | str,
    server_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    timeout: float = 120.0,
    allow_writes: bool = False,
    invoker: Callable[[str, str, dict[str, Any]], tuple[str, Any, bool]] | None = None,
) -> dict[str, Any]:
    """Execute ONE remote MCP tool call directly via Python SDK with zero LLM tokens."""
    t0 = time.monotonic()
    out: dict[str, Any] = {
        "ok": False,
        "server": server_id,
        "tool": tool_name,
        "args": arguments,
        "response": None,
        "raw_text": "",
        "error": None,
        "seconds": 0.0,
        "cost_usd": 0.0,
        "via": "direct_mcp",
    }
    try:
        if invoker is not None:
            raw_text, parsed, is_err = invoker(server_id, tool_name, arguments)
        else:
            if not sdk_available():
                raise RuntimeError("mcp Python SDK not installed")
            raw_text, parsed, is_err = asyncio.run(
                _call_tool_async(
                    Path(root),
                    _clean_server_id(server_id),
                    tool_name,
                    arguments,
                    timeout=timeout,
                    allow_writes=allow_writes,
                )
            )
    except Exception as exc:
        out["seconds"] = round(time.monotonic() - t0, 2)
        out["error"] = f"{type(exc).__name__}: {str(exc)[:280]}"
        return out

    out["seconds"] = round(time.monotonic() - t0, 2)
    out["raw_text"] = raw_text
    out["response"] = parsed
    if is_err or (isinstance(parsed, dict) and parsed.get("error_message")):
        out["error"] = str(parsed.get("error_message") if isinstance(parsed, dict) else raw_text)[:300] or "MCP tool returned an error"
        return out
    out["ok"] = True
    return out


async def _call_batch_async(
    root: Path,
    server_id: str,
    items: list[dict[str, Any]],
    *,
    paginate_meta: bool = False,
    max_pages: int = 25,
    timeout: float = 300.0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    spec = server_spec(root, server_id)
    url = str(spec.get("url") or "").strip()
    if not url:
        raise ValueError(f"No URL configured for MCP server {server_id!r}")

    results: list[dict[str, Any]] = []
    tool_calls: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []

    async with _build_http_client(root, server_id, spec, timeout=timeout) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                for idx, it in enumerate(items):
                    tool_name = str(it["tool"])
                    base_args = dict(it.get("args") or {})
                    page_num = 1
                    cursor: str | None = None
                    cursor_key = "cursor"
                    while page_num <= max_pages:
                        call_args = dict(base_args)
                        if cursor:
                            call_args[cursor_key] = cursor
                        res = await session.call_tool(tool_name, arguments=call_args)
                        raw_text, parsed, is_err = _extract_mcp_text(res)
                        ok = bool(raw_text) and not is_err
                        tool_calls.append({"tool": tool_name, "ok": ok})
                        if not ok:
                            unmatched.append({"tool": tool_name, "why": raw_text[:200] or "error or empty result"})
                            break
                        results.append(
                            {
                                "index": idx,
                                "item": it.get("item") or tool_name,
                                "part": it.get("part") or 1,
                                "page": page_num,
                                "cursor": bool(cursor),
                                "text": raw_text,
                            }
                        )
                        if not paginate_meta:
                            break
                        next_cur, next_key = _next_cursor_from(parsed, tool_name)
                        if not next_cur or next_cur == cursor:
                            break
                        cursor = next_cur
                        cursor_key = next_key
                        page_num += 1
    return results, tool_calls, unmatched


def call_batch(
    root: Path | str,
    server_id: str,
    items: list[dict[str, Any]],
    *,
    paginate_meta: bool = False,
    max_pages: int = 25,
    timeout: float = 300.0,
    invoker: Callable[[str, str, dict[str, Any]], tuple[str, Any, bool]] | None = None,
) -> dict[str, Any]:
    """Execute a batch of MCP tool calls in ONE session with $0 LLM cost.

    Returns the exact response shape expected by `core.act.mcp_runner.run_pull` and `autosync.py`.
    """
    t0 = time.monotonic()
    out: dict[str, Any] = {
        "ok": False,
        "results": [],
        "unmatched": [],
        "tool_calls": [],
        "error": None,
        "seconds": 0.0,
        "cost_usd": 0.0,
        "via": "direct_mcp",
    }
    try:
        if invoker is not None:
            results: list[dict[str, Any]] = []
            tool_calls: list[dict[str, Any]] = []
            unmatched: list[dict[str, Any]] = []
            for idx, it in enumerate(items):
                tool_name = str(it["tool"])
                base_args = dict(it.get("args") or {})
                page_num = 1
                cursor: str | None = None
                cursor_key = "cursor"
                while page_num <= max_pages:
                    call_args = dict(base_args)
                    if cursor:
                        call_args[cursor_key] = cursor
                    raw_text, parsed, is_err = invoker(server_id, tool_name, call_args)
                    ok = bool(raw_text) and not is_err
                    tool_calls.append({"tool": tool_name, "ok": ok})
                    if not ok:
                        unmatched.append({"tool": tool_name, "why": raw_text[:200] or "error or empty result"})
                        break
                    results.append(
                        {
                            "index": idx,
                            "item": it.get("item") or tool_name,
                            "part": it.get("part") or 1,
                            "page": page_num,
                            "cursor": bool(cursor),
                            "text": raw_text,
                        }
                    )
                    if not paginate_meta:
                        break
                    next_cur, next_key = _next_cursor_from(parsed, tool_name)
                    if not next_cur or next_cur == cursor:
                        break
                    cursor = next_cur
                    cursor_key = next_key
                    page_num += 1
        else:
            if not sdk_available():
                raise RuntimeError("mcp Python SDK not installed")
            results, tool_calls, unmatched = asyncio.run(
                _call_batch_async(
                    Path(root),
                    _clean_server_id(server_id),
                    items,
                    paginate_meta=paginate_meta,
                    max_pages=max_pages,
                    timeout=timeout,
                )
            )
    except Exception as exc:
        out["seconds"] = round(time.monotonic() - t0, 2)
        out["error"] = f"{type(exc).__name__}: {str(exc)[:280]}"
        return out

    out["seconds"] = round(time.monotonic() - t0, 2)
    out["results"] = results
    out["tool_calls"] = tool_calls
    out["unmatched"] = unmatched
    if not results:
        first_why = unmatched[0]["why"] if unmatched else "no MCP tool call returned data"
        out["error"] = first_why
        return out
    out["ok"] = True
    return out


# ---------------------------------------------------------------------------
# CLI entrypoint (`python -m core.connect.mcp_client ...`)
# ---------------------------------------------------------------------------


def _resolve_brand(brand_arg: str) -> Path:
    p = Path(brand_arg)
    if p.is_dir():
        return p
    cand = Path("clients") / brand_arg
    if cand.is_dir():
        return cand
    raise SystemExit(f"Brand folder not found: {brand_arg}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Zero-LLM code-driven remote MCP client for AI Blocks D2C OS.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="Show direct MCP connection status for a brand")
    p_st.add_argument("brand")

    p_in = sub.add_parser("login", help="1-click OAuth 2.1 browser sign-in for a remote MCP server")
    p_in.add_argument("brand")
    p_in.add_argument("server", help="meta | shopify | klaviyo | firecrawl | apify | <custom>")
    p_in.add_argument("--write", action="store_true", help="Request write scopes (Meta Level 2 / Klaviyo drafts)")
    p_in.add_argument("--no-browser", action="store_true", help="Print sign-in URL instead of opening browser")

    p_out = sub.add_parser("logout", help="Remove stored OAuth tokens for a server")
    p_out.add_argument("brand")
    p_out.add_argument("server")

    p_tools = sub.add_parser("tools", help="List available tools on a connected MCP server")
    p_tools.add_argument("brand")
    p_tools.add_argument("server")

    p_mode = sub.add_parser("mode", help="Switch MCP mode: direct (default, $0 LLM) or claude")
    p_mode.add_argument("brand")
    p_mode.add_argument("value", choices=["direct", "claude"])

    args = ap.parse_args(argv)
    root = _resolve_brand(args.brand)

    if args.cmd == "status":
        print(json.dumps(status(root), indent=2))
        return 0
    if args.cmd == "login":
        def _print_url(u: str) -> None:
            print(f"\nOpen this URL to sign in:\n  {u}\n", flush=True)

        res = login(
            root,
            args.server,
            allow_writes=bool(args.write),
            open_browser=not bool(args.no_browser),
            on_authorize_url=_print_url,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "logout":
        print(json.dumps(logout(root, args.server), indent=2))
        return 0
    if args.cmd == "tools":
        print(json.dumps(list_tools(root, args.server), indent=2))
        return 0
    if args.cmd == "mode":
        print(json.dumps(set_mode(root, args.value), indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
